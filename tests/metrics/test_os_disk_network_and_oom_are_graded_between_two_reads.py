"""A host's disks, network and OOM kills are graded over the interval between two reads, not on a sample (2.1.0).

OS_DISK_LATENCY reads two seconds once an hour and OS_NETWORK one second: a disk that is slow for the
other 3,598 seconds of the hour, or an interface that drops one packet in fifty all afternoon, was never
seen, and a single slow second read as a finding. The kernel and Windows keep totals since boot; the
operator, 2026-12-11: *after standardizing this, fix the metrics that need the previous result*. So three
counter metrics store those totals raw every 15 minutes, ungraded (OS_DISK_COUNTERS, OS_NETWORK_COUNTERS,
OS_MEMORY_COUNTERS - read once, never sleeping on the host), and three ``store`` metrics grade two reads
of them on the node (plan audits/20261211_plan_metrics_read_from_the_store.md).

What makes such a figure honest is held here: the interval is timed by the host's own clock; a pair across
a boot, or a total that went down, is refused - except Windows' 32-bit I/O count, whose lower value with
the same boot is one turn; a pair too far apart is refused; a pass whose own read failed does not grade the
last interval again; one bad interval alone is a spike, not a finding (sustain); a store that cannot answer
is UNKNOWN; and every graded row names the stored rows it was made from.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from conftest import metric_run

from dbabrain.lib import store_reads
from dbabrain.lib.interval_rates import message_fields
from dbabrain.metrics import collector
from dbabrain.metrics.definitions import load_metric_definitions
from dbabrain.metrics.models import MetricResult, MetricTarget
from dbabrain.metrics.storage import MetricStore

REPO = Path(__file__).resolve().parents[2]
SHIPPED = REPO / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"
COLLECTORS = REPO / "dbabrain" / "metrics" / "collectors"
BASH = shutil.which("bash")
POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")
TARGET = MetricTarget(target_id="ACME-192-0-2-10/host", server_id="ACME-192-0-2-10", ip="192.0.2.10",
                      db_type="host", db_name="", credential_name="", platform="linux",
                      cmd_access={"enabled": True, "method": "ssh"})


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, COLLECTORS / "store" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


disk = _load("os_disk_latency_interval")
network = _load("os_network_interval")
oom = _load("os_oom_kills_interval")

_BASE = datetime(2026, 12, 11, 3, 0, 0, tzinfo=timezone.utc)
BOOT = "2026-12-01T00:00:00Z"


def _at(minutes_ago: float) -> str:
    return (_BASE - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _handover(reads, *, as_of_minutes=0.0, code="OS_DISK_COUNTERS"):
    """``reads``: ``[(minutes_ago, {item: fields})]`` newest first; result ids numbered in order."""
    ids = iter(range(1, 1000))
    body = []
    for minutes, items in reads:
        body.append({"collected_at": _at(minutes), "items": {
            item: {"result_id": next(ids), "metric_code": code, **fields} for item, fields in items.items()}})
    return {"state": "ok" if body else "none", "metric_code": code, "as_of": _at(as_of_minutes), "reads": body}


def _rows(rows) -> dict[str, dict]:
    return {row["metric_item"]: row for row in rows}


# --------------------------------------------------------------------------- the shared helpers
def test_a_counter_that_went_down_is_a_reset_unless_it_is_a_stated_width_that_wrapped():
    assert store_reads.counter_delta(10, 4) == 6
    assert store_reads.counter_delta(4, 10) is None
    assert store_reads.counter_delta(4, 2 ** 32 - 6, bits=32) == 10


def test_a_row_cites_its_sources_in_pairs_the_page_parser_reads_back():
    fields = message_fields("x 1, " + store_reads.cite("OS_DISK_COUNTERS", [3, 7], ["a", "b"]))
    assert (fields["source_metric"], fields["source_ids"], fields["source_at"]) == ("OS_DISK_COUNTERS", "3|7", "a|b")


def test_the_newest_read_s_age_is_measured_at_the_hand_over_s_moment():
    assert store_reads.newest_age_seconds(_handover([(15, {})], as_of_minutes=0)) == 900
    assert store_reads.newest_age_seconds({"reads": []}) is None
    assert store_reads.number("") is None and store_reads.number("n/a") is None and store_reads.number("3") == 3


# --------------------------------------------------------------------------- the catalog
def _shipped() -> dict:
    return {item["metric_code"]: item for item in json.loads(SHIPPED.read_text(encoding="utf-8"))["metrics"]}


@pytest.mark.parametrize("code, metric_id, source", [
    ("OS_DISK_LATENCY_INTERVAL", 341, "OS_DISK_COUNTERS"),
    ("OS_NETWORK_INTERVAL", 343, "OS_NETWORK_COUNTERS"),
    ("OS_OOM_KILLS_INTERVAL", 345, "OS_MEMORY_COUNTERS"),
])
def test_each_interval_metric_is_a_store_metric_reading_its_ungraded_counters(code, metric_id, source):
    shipped = _shipped()
    entry, counters = shipped[code], shipped[source]
    assert entry["metric_id"] == metric_id and entry["collector_type"] == "store"
    assert entry["store_reads"]["metric_code"] == source and entry["store_reads"]["statuses"] == ["LOGGING"]
    assert counters["metric_id"] == metric_id - 1 and counters["report_policy"]["collect_only"] is True
    assert counters["time_window"]["repeat_interval"] == entry["time_window"]["repeat_interval"] == 900
    loaded = {metric.metric_code: metric for metric in load_metric_definitions(SHIPPED)}
    assert loaded[code].store_reads == entry["store_reads"]


def test_no_counter_script_sleeps_on_the_host():
    for path in ("os/linux/029_os_disk_counters.sh", "os/linux/030_os_network_counters.sh",
                 "os/linux/031_os_memory_counters.sh", "os/windows/030_os_disk_counters.ps1",
                 "os/windows/031_os_network_counters.ps1"):
        text = (COLLECTORS / path).read_text(encoding="utf-8")
        assert "sleep" not in text.lower().replace("never sleeping", ""), path
        assert '"status":"LOGGING"' in text or "'LOGGING'" in text, path


# --------------------------------------------------------------------------- the Linux counter scripts
def _bash(script: str, files: dict[str, str], tmp_path: Path, **env) -> dict[str, dict]:
    if BASH is None:
        pytest.skip("needs bash")
    root = tmp_path / "root"
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8", newline="\n")
    out = subprocess.run([BASH, (COLLECTORS / "os" / "linux" / script).as_posix()], capture_output=True, text=True,
                         env={**os.environ, "OS_PROC_ROOT": (root / "proc").as_posix(),
                              "OS_SYS_ROOT": (root / "sys").as_posix(), **env}, timeout=60, check=True)
    return _rows(json.loads(out.stdout))


PROC = {"proc/stat": "cpu  1 2 3 4 5 6 7 0 0 0\nbtime 1796083200\n", "proc/uptime": "86400.50 1000.00\n"}


def test_the_disk_counters_are_read_once_per_whole_disk_raw_and_logging(tmp_path):
    rows = _bash("029_os_disk_counters.sh", {**PROC, "proc/diskstats": (
        "   8       0 sda 3000000000 0 0 45000 200 0 0 6000 0 0 0\n"
        "   8       1 sda1 10 0 0 5 2 0 0 6 0 0 0\n"
        " 253       0 dm-0 10 0 0 5 2 0 0 6 0 0 0\n")}, tmp_path)
    assert set(rows) == {"sda"}
    row = rows["sda"]
    assert (row["metric_value"], row["status"], row["metric_unit"]) == ("3000000200", "LOGGING", "ios")
    fields = message_fields(row["message"])
    assert (fields["reads_total"], fields["read_ms_total"], fields["writes_total"], fields["write_ms_total"]) == (
        "3000000000", "45000", "200", "6000")
    assert fields["counters_since"] == BOOT and fields["counter_clock_s"] == "86400.50"


def test_the_oom_counter_is_read_and_a_kernel_without_it_says_n_a_not_zero(tmp_path):
    rows = _bash("031_os_memory_counters.sh", {**PROC, "proc/vmstat": "pswpin 5\npswpout 6\npgmajfault 7\noom_kill 2\n"},
                 tmp_path)
    assert (rows["oom_kill"]["metric_value"], rows["oom_kill"]["status"]) == ("2", "LOGGING")
    assert message_fields(rows["oom_kill"]["message"])["counters_since"] == BOOT
    old = _bash("031_os_memory_counters.sh", {**PROC, "proc/vmstat": "pswpin 5\n"}, tmp_path / "old")
    assert old["oom_kill"]["metric_value"] == "n/a" and "4.13" in old["oom_kill"]["message"]


def test_the_network_counters_carry_every_total_and_an_unknown_speed_is_not_zero(tmp_path):
    stats = {"rx_packets": "1000", "tx_packets": "500", "rx_errors": "3", "tx_errors": "1", "rx_dropped": "2",
             "tx_dropped": "0", "rx_bytes": "900000", "tx_bytes": "400000"}
    files = {**PROC, "sys/class/net/eth0/device/.keep": "", "sys/class/net/eth0/speed": "-1\n",
             "sys/class/net/eth0/operstate": "up\n", "sys/class/net/lo/statistics/rx_packets": "9\n",
             **{f"sys/class/net/eth0/statistics/{name}": f"{value}\n" for name, value in stats.items()}}
    rows = _bash("030_os_network_counters.sh", files, tmp_path)
    assert set(rows) == {"eth0"} and rows["eth0"]["metric_value"] == "1500" and rows["eth0"]["status"] == "LOGGING"
    fields = message_fields(rows["eth0"]["message"])
    assert fields["speed_mbps"] == "unknown" and fields["rx_errors_total"] == "3" and fields["tx_bytes_total"] == "400000"


# --------------------------------------------------------------------------- the Windows counter scripts
def _powershell(script: str, tmp_path: Path, **fixtures) -> dict[str, dict]:
    if POWERSHELL is None:
        pytest.skip("no PowerShell here")
    env = dict(os.environ)
    for name, value in fixtures.items():
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps(value), encoding="utf-8")
        env[name] = str(path)
    out = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                          str(COLLECTORS / "os" / "windows" / script)], capture_output=True, text=True, env=env,
                         timeout=120, check=True)
    return _rows(json.loads(out.stdout))


SYSTEM = [{"since": BOOT, "uptime_s": "86400"}]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell's own number handling, on Windows")
def test_windows_disk_counters_take_the_64_bit_time_sums_not_the_32_bit_timer(tmp_path):
    volumes = [{"Name": "C:", "DiskReadsPersec": 4000, "DiskWritesPersec": 1000,
                "AvgDiskReadQueueLength": 120000000, "AvgDiskWriteQueueLength": 50000000},
               {"Name": "_Total", "DiskReadsPersec": 1, "DiskWritesPersec": 1, "AvgDiskReadQueueLength": 1,
                "AvgDiskWriteQueueLength": 1},
               {"Name": "HarddiskVolume1", "DiskReadsPersec": 1, "DiskWritesPersec": 1, "AvgDiskReadQueueLength": 1,
                "AvgDiskWriteQueueLength": 1}]
    rows = _powershell("030_os_disk_counters.ps1", tmp_path, OS_PERF_DISKS=volumes, OS_PERF_SYSTEM=SYSTEM)
    assert set(rows) == {"C:"} and rows["C:"]["status"] == "LOGGING" and rows["C:"]["metric_value"] == "5000"
    fields = message_fields(rows["C:"]["message"])
    # 100 ns sums: 120,000,000 x 100 ns = 12,000 ms of reading.
    assert (fields["read_ms_total"], fields["write_ms_total"], fields["count_bits"]) == ("12000", "5000", "32")
    assert fields["counters_since"] == BOOT and fields["counter_clock_s"] == "86400"


def test_windows_network_counters_sum_every_packet_kind(tmp_path):
    adapter = {"Name": "Ethernet0", "Speed": 10_000_000_000, "Status": "Up", "ReceivedUnicastPackets": 100,
               "ReceivedMulticastPackets": 10, "ReceivedBroadcastPackets": 1, "SentUnicastPackets": 50,
               "SentMulticastPackets": 5, "SentBroadcastPackets": 0, "ReceivedPacketErrors": 2,
               "OutboundPacketErrors": 0, "ReceivedDiscardedPackets": 4, "OutboundDiscardedPackets": 1,
               "ReceivedBytes": 7000, "SentBytes": 3000}
    rows = _powershell("031_os_network_counters.ps1", tmp_path, OS_NET_STATS=[adapter], OS_PERF_SYSTEM=SYSTEM)
    fields = message_fields(rows["Ethernet0"]["message"])
    assert rows["Ethernet0"]["metric_value"] == "166" and fields["speed_mbps"] == "10000"
    assert (fields["rx_packets_total"], fields["tx_packets_total"], fields["rx_dropped_total"]) == ("111", "55", "4")


# --------------------------------------------------------------------------- disk latency over the interval
DISK_ENV = {"DISK_AWAIT_WARN_MS": "20", "DISK_AWAIT_CRIT_MS": "50", "DISK_MIN_IOS": "100", "SUSTAIN_INTERVALS": "2",
            "MAX_PAIR_SECONDS": "2700", "FRESH_READ_SECONDS": "600"}


def _disk(reads, read_ms, writes, write_ms, *, clock, since=BOOT, bits=None):
    fields = {"reads_total": str(reads), "read_ms_total": str(read_ms), "writes_total": str(writes),
              "write_ms_total": str(write_ms), "counters_since": since, "counter_clock_s": str(clock)}
    if bits:
        fields["count_bits"] = str(bits)
    return fields


def _disk_reads(*entries):
    """``entries``: ``(minutes_ago, reads, read_ms, writes, write_ms)`` newest first, clocked by the minutes."""
    return _handover([(m, {"sda": _disk(r, rms, w, wms, clock=100000 - m * 60)}) for m, r, rms, w, wms in entries])


def test_a_disk_s_first_read_has_nothing_to_pair():
    rows = disk.evaluate(_disk_reads((0, 10, 10, 10, 10)), DISK_ENV)
    assert [(row["metric_item"], row["status"], row["metric_value"]) for row in rows] == [("disks", "OK", None)]
    assert "first read" in rows[0]["message"]


def test_slow_reads_sustained_over_two_intervals_are_critical_and_writes_are_graded_apart():
    # Reads: 1,000 per interval at 60 ms; writes: 1,000 per interval at 5 ms.
    rows = _rows(disk.evaluate(_disk_reads((0, 2000, 120000, 2000, 10000), (15, 1000, 60000, 1000, 5000),
                                           (30, 0, 0, 0, 0)), DISK_ENV))
    assert (rows["sda read"]["metric_value"], rows["sda read"]["status"]) == ("60.00", "CRITICAL")
    assert (rows["sda write"]["metric_value"], rows["sda write"]["status"]) == ("5.00", "OK")
    fields = message_fields(rows["sda read"]["message"])
    assert fields["interval_seconds"] == "900" and fields["interval_clock"] == "counters"
    assert fields["source_metric"] == "OS_DISK_COUNTERS" and fields["source_ids"] == "3|2|1"
    assert "sustained 2 of 2" in rows["sda read"]["message"]


def test_one_slow_interval_alone_is_a_spike_and_stays_ok():
    rows = _rows(disk.evaluate(_disk_reads((0, 2000, 65000, 0, 0), (15, 1000, 5000, 0, 0), (30, 0, 0, 0, 0)),
                               DISK_ENV))
    assert (rows["sda read"]["metric_value"], rows["sda read"]["status"]) == ("60.00", "OK")
    assert "sustained 1 of 2" in rows["sda read"]["message"]


def test_a_few_slow_ios_on_an_idle_disk_are_not_graded():
    rows = _rows(disk.evaluate(_disk_reads((0, 20, 2000, 0, 0), (15, 10, 1000, 0, 0), (30, 0, 0, 0, 0)), DISK_ENV))
    assert rows["sda read"]["status"] == "OK" and "not graded" in rows["sda read"]["message"]


def test_a_boot_between_the_reads_is_a_reset_not_a_figure():
    handover = _handover([(0, {"sda": _disk(5, 5, 5, 5, clock=60, since="2026-12-11T02:50:00Z")}),
                          (15, {"sda": _disk(9000, 9000, 9000, 9000, clock=99000)})])
    rows = _rows(disk.evaluate(handover, DISK_ENV))
    assert rows["sda read"]["metric_value"] is None and "counters reset" in rows["sda read"]["message"]


def test_a_total_that_went_down_with_the_same_boot_is_refused():
    rows = _rows(disk.evaluate(_disk_reads((0, 5, 5, 5, 5), (15, 9000, 9000, 9000, 9000)), DISK_ENV))
    assert rows["sda write"]["metric_value"] is None and "went down" in rows["sda write"]["message"]


def test_a_windows_32_bit_count_that_wrapped_with_the_same_boot_is_one_turn():
    newer = _disk(500, 66000, 0, 0, clock=100900, bits=32)
    older = _disk(2 ** 32 - 600, 0, 0, 0, clock=100000, bits=32)
    rows = _rows(disk.evaluate(_handover([(0, {"C:": newer}), (15, {"C:": older})]), {**DISK_ENV, "SUSTAIN_INTERVALS": "1"}))
    assert (rows["C: read"]["metric_value"], rows["C: read"]["status"]) == ("60.00", "CRITICAL")
    assert message_fields(rows["C: read"]["message"])["ios_in_interval"] == "1100"


def test_a_previous_read_too_long_ago_is_not_graded():
    rows = _rows(disk.evaluate(_disk_reads((0, 2000, 120000, 0, 0), (60, 0, 0, 0, 0)), DISK_ENV))
    assert rows["sda read"]["metric_value"] is None and "MAX_PAIR_SECONDS" in rows["sda read"]["message"]


def test_a_pass_whose_own_read_failed_does_not_grade_the_last_interval_again():
    handover = _disk_reads((15, 2000, 120000, 0, 0), (30, 1000, 60000, 0, 0))
    rows = disk.evaluate(handover, DISK_ENV)
    assert [(row["metric_item"], row["metric_value"]) for row in rows] == [("disks", None)]
    assert "not graded again" in rows[0]["message"]


def test_a_store_that_could_not_answer_is_unknown_for_every_interval_metric():
    for module in (disk, network, oom):
        rows = module.evaluate({"state": "store_error", "error": "store is down", "reads": []}, {})
        assert len(rows) == 1 and rows[0]["status"] == "UNKNOWN" and "store is down" in rows[0]["message"]


# --------------------------------------------------------------------------- network over the interval
NET_ENV = {"NET_ERROR_WARN_PCT": "1", "NET_DROP_WARN_PCT": "1", "NET_MIN_PACKETS": "1000", "NET_UTIL_WARN_PCT": "90",
           "NET_SPEED_LOWER_STATUS": "WARNING", "SUSTAIN_INTERVALS": "2", "MAX_PAIR_SECONDS": "2700",
           "FRESH_READ_SECONDS": "600"}


def _nic(packets, errors, drops, sent_bytes, *, clock, speed="1000", since=BOOT):
    return {"rx_packets_total": str(packets), "tx_packets_total": "0", "rx_errors_total": str(errors),
            "tx_errors_total": "0", "rx_dropped_total": str(drops), "tx_dropped_total": "0", "rx_bytes_total": "0",
            "tx_bytes_total": str(sent_bytes), "speed_mbps": speed, "counters_since": since,
            "counter_clock_s": str(clock)}


def _nic_reads(*entries, code="OS_NETWORK_COUNTERS"):
    """``entries``: ``(minutes_ago, packets, errors, drops, sent_bytes, speed)`` newest first."""
    return _handover([(m, {"eth0": _nic(p, e, d, b, clock=100000 - m * 60, speed=s)})
                      for m, p, e, d, b, s in entries], code=code)


def test_errors_as_a_share_of_the_packets_sustained_are_a_warning_and_drops_are_graded_apart():
    rows = _rows(network.evaluate(_nic_reads((0, 20000, 400, 10, 0, "1000"), (15, 10000, 200, 5, 0, "1000"),
                                             (30, 0, 0, 0, 0, "1000")), NET_ENV))
    assert (rows["eth0 errors"]["metric_value"], rows["eth0 errors"]["status"]) == ("2.000", "WARNING")
    assert (rows["eth0 drops"]["metric_value"], rows["eth0 drops"]["status"]) == ("0.050", "OK")
    assert message_fields(rows["eth0 errors"]["message"])["source_ids"] == "3|2|1"


def test_a_link_near_its_speed_for_two_intervals_is_a_warning():
    # 900 s at 950 Mbps = 106,875,000,000 bytes per interval on a 1,000 Mbps link.
    step = 106_875_000_000
    rows = _rows(network.evaluate(_nic_reads((0, 0, 0, 0, 2 * step, "1000"), (15, 0, 0, 0, step, "1000"),
                                             (30, 0, 0, 0, 0, "1000")), NET_ENV))
    assert (rows["eth0 utilisation"]["metric_value"], rows["eth0 utilisation"]["status"]) == ("95.0", "WARNING")


def test_a_link_that_renegotiated_down_is_told_and_one_with_no_speed_is_said_not_graded():
    rows = _rows(network.evaluate(_nic_reads((0, 0, 0, 0, 0, "100"), (15, 0, 0, 0, 0, "1000")), NET_ENV))
    assert (rows["eth0 speed"]["metric_value"], rows["eth0 speed"]["status"]) == ("100", "WARNING")
    assert "fell from 1000 to 100" in rows["eth0 speed"]["message"]
    virtual = _rows(network.evaluate(_nic_reads((0, 0, 0, 0, 0, "unknown"), (15, 0, 0, 0, 0, "unknown")), NET_ENV))
    assert virtual["eth0 utilisation"]["metric_value"] is None and "no speed" in virtual["eth0 utilisation"]["message"]
    assert virtual["eth0 speed"]["status"] == "OK"


def test_a_network_reset_or_a_too_old_pair_is_refused_and_the_first_read_waits():
    assert "first read" in network.evaluate(_nic_reads((0, 1, 0, 0, 0, "1000")), NET_ENV)[0]["message"]
    reset = _rows(network.evaluate(_nic_reads((0, 5, 0, 0, 0, "1000"), (15, 900, 0, 0, 0, "1000")), NET_ENV))
    assert reset["eth0 errors"]["metric_value"] is None and "went down" in reset["eth0 errors"]["message"]
    old = _rows(network.evaluate(_nic_reads((0, 5000, 0, 0, 0, "1000"), (60, 0, 0, 0, 0, "1000")), NET_ENV))
    assert old["eth0 errors"]["metric_value"] is None and "MAX_PAIR_SECONDS" in old["eth0 errors"]["message"]


# --------------------------------------------------------------------------- OOM kills since the last read
OOM_ENV = {"OOM_KILLS_WARN_COUNT": "1", "FRESH_READ_SECONDS": "600"}


def _oom(*entries):
    """``entries``: ``(minutes_ago, total, since)`` newest first."""
    return _handover([(m, {"oom_kill": {"metric_value": total, "counters_since": since}}) for m, total, since in entries],
                     code="OS_MEMORY_COUNTERS")


def test_a_kill_since_the_last_read_is_a_warning_and_names_both_reads():
    row = oom.evaluate(_oom((0, "3", BOOT), (15, "2", BOOT)), OOM_ENV)[0]
    assert (row["metric_value"], row["status"]) == ("1", "WARNING")
    assert message_fields(row["message"])["source_ids"] == "2|1"
    assert oom.evaluate(_oom((0, "2", BOOT), (15, "2", BOOT)), OOM_ENV)[0]["status"] == "OK"


def test_kills_after_a_boot_are_counted_from_the_boot_and_an_old_pair_still_counts():
    row = oom.evaluate(_oom((0, "1", "2026-12-11T02:50:00Z"), (15, "7", BOOT)), OOM_ENV)[0]
    assert (row["metric_value"], row["status"]) == ("1", "WARNING") and "since the host booted" in row["message"]
    old = oom.evaluate(_oom((0, "4", BOOT), (600, "2", BOOT)), OOM_ENV)[0]
    assert old["metric_value"] == "2" and "36000s ago" in old["message"]


def test_a_first_read_a_kernel_without_the_counter_and_a_stale_read_count_nothing():
    assert "first read" in oom.evaluate(_oom((0, "3", BOOT)), OOM_ENV)[0]["message"]
    assert "4.13" in oom.evaluate(_oom((0, "n/a", BOOT), (15, "n/a", BOOT)), OOM_ENV)[0]["message"]
    stale = oom.evaluate(_oom((20, "9", BOOT), (35, "2", BOOT)), OOM_ENV)[0]
    assert stale["metric_value"] is None and "not counted again" in stale["message"]


# --------------------------------------------------------------------------- end to end
def test_disk_latency_runs_end_to_end_from_stored_counters_through_metric_batch(tmp_path):
    definitions = {metric.metric_code: metric for metric in load_metric_definitions(SHIPPED)}
    store = MetricStore(tmp_path / "store.sqlite")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    rows = []
    for minutes, reads, read_ms in ((31, 0, 0), (16, 1000, 30000), (1, 2000, 60000)):
        at = (now - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
        message = (f"device=sda, reads_total={reads}, read_ms_total={read_ms}, writes_total=0, write_ms_total=0, "
                   f"counters_since={BOOT}, counter_clock_s={100000 - minutes * 60}")
        rows.append(MetricResult(target_id=TARGET.target_id, server_id=TARGET.server_id, ip=TARGET.ip,
                                 db_type=TARGET.db_type, db_name="", metric_code="OS_DISK_COUNTERS", metric_item="sda",
                                 metric_value=str(reads), metric_unit="ios", status="LOGGING", importance=1,
                                 message=message, collected_at=at))
    store.insert_results(run_id=metric_run(store, 1), results=rows)
    collector._STORE_READER[0] = store
    try:
        found = collector._collect_metric_batch(target=TARGET, planned=[(definitions["OS_DISK_LATENCY_INTERVAL"], 4)],
                                                secrets={})[0]
    finally:
        collector._STORE_READER[0] = None
    by_item = {row.metric_item: row for row in found}
    assert (by_item["sda read"].metric_value, by_item["sda read"].status) == ("30.00", "WARNING")
    assert "source_ids=" in by_item["sda read"].message


def test_windows_disk_counters_a_class_wmi_does_not_know_is_a_monitoring_gap_not_unknown(tmp_path):
    """A Windows host answered "Invalid class" for PerfDisk on the first run (2026-12-11): 022 logs that as a gap,
    so 030 does too. The fixture path that does not exist carries WMI's words into the exception."""
    if POWERSHELL is None:
        pytest.skip("no PowerShell here")
    env = dict(os.environ, OS_PERF_DISKS=str(tmp_path / "Invalid class.json"))
    out = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                          str(COLLECTORS / "os" / "windows" / "030_os_disk_counters.ps1")], capture_output=True,
                         text=True, env=env, timeout=120, check=True)
    rows = _rows(json.loads(out.stdout))
    assert set(rows) == {"disk_perf_counters"}
    assert (rows["disk_perf_counters"]["status"], rows["disk_perf_counters"]["metric_value"]) == ("LOGGING", "NOT_REGISTERED")
    assert "MONITORING gap" in rows["disk_perf_counters"]["message"]
