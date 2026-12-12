"""A host whose clock is set back has not booted: its interval metrics keep pairing their reads (2.1.0).

A host's boot time - Linux's btime, Windows' LastBootUpTime - is its wall clock less its up time, so a clock set back
moves it. The worker 100.115 is set back about a minute at 12:00Z every day (Hyper-V), and on 2026-12-11 at 12:02Z -
12:11Z OS_CPU_BUSY_INTERVAL, OS_DISK_LATENCY_INTERVAL and OS_NETWORK_INTERVAL there all said *the host booted at
2026-08-10T02:21:27Z between the reads* - it had not - and dropped the interval. OS_OOM_KILLS_INTERVAL would have
done worse: a boot counts the whole total as new kills, a WARNING for kills that happened long ago. The operator,
2026-12-12: *fix it - the metric files only, no code*.

So the Linux counter scripts send what does not move with the clock - ``boot_id``, one per boot - and each store
metric compares it where it compared ``counters_since``: the same ``boot_id`` is one boot, two different ones are
two. A read without one (Windows has none; a read stored before 2.1.0's fix) is told by ``counters_since`` as
before - a rule from the up time would be shared by four files, and shared code lives in ``lib``, which this fix
was not to touch. A real boot is still a reset.
"""
from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from conftest import present_copies

REPO = Path(__file__).resolve().parents[2]
COLLECTORS = REPO / "dbabrain" / "metrics" / "collectors"
CATALOGS = list(present_copies(REPO / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json",
            REPO / "data" / "metric_definitions.json", REPO / "data" / "metric_definitions.example.json"))


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, COLLECTORS / "store" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


disk = _load("os_disk_latency_interval")
network = _load("os_network_interval")
oom = _load("os_oom_kills_interval")
cpu = _load("os_cpu_busy_interval")

NOW = datetime(2026, 12, 11, 12, 11, 0, tzinfo=timezone.utc)
BOOT = "2026-08-10T02:21:27Z"
STEPPED = "2026-08-10T02:20:27Z"      # the same boot, read after the clock was set back 60 s
REBOOT = "2026-12-11T12:05:00Z"       # a real boot between the reads
UP = 10_663_000.0                     # the host's up time at the older read, seconds (about 123 days)
ID, OTHER_ID = "8f1c2a8e-0000-4000-8000-000000000001", "8f1c2a8e-0000-4000-8000-000000000002"


def _at(minutes_ago: float) -> str:
    return (NOW - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _handover(code: str, reads):
    """``reads``: ``[(minutes_ago, {item: fields})]`` newest first."""
    ids = iter(range(1, 1000))
    body = [{"collected_at": _at(m), "items": {item: {"result_id": next(ids), **fields} for item, fields in items.items()}}
            for m, items in reads]
    return {"state": "ok", "metric_code": code, "as_of": _at(0), "reads": body}


def _boot(since: str, clock: float, boot_id: str | None) -> dict:
    fields = {"counters_since": since, "counter_clock_s": str(clock)}
    if boot_id:
        fields["boot_id"] = boot_id
    return fields


# --------------------------------------------------------------------------- disk
DISK_ENV = {"DISK_AWAIT_WARN_MS": "20", "DISK_AWAIT_CRIT_MS": "50", "DISK_MIN_IOS": "100", "SUSTAIN_INTERVALS": "1",
            "MAX_PAIR_SECONDS": "2700", "FRESH_READ_SECONDS": "600"}


def _disk(newer_boot: dict, older_boot: dict):
    totals = lambda n: {"reads_total": str(n), "read_ms_total": str(n * 2), "writes_total": "0", "write_ms_total": "0"}
    return _handover("OS_DISK_COUNTERS", [(0, {"sda": {**totals(2000), **newer_boot}}),
                                          (15, {"sda": {**totals(1000), **older_boot}})])


def _disk_read(rows):
    return {row["metric_item"]: row for row in rows}["sda read"]


def test_a_linux_disk_whose_boot_time_moved_with_the_clock_is_graded_by_its_boot_id():
    row = _disk_read(disk.evaluate(_disk(_boot(STEPPED, UP + 900, ID), _boot(BOOT, UP, ID)), DISK_ENV))
    assert (row["metric_value"], row["status"]) == ("2.00", "OK")
    assert "counters reset" not in row["message"]


def test_two_boot_ids_are_two_boots_even_when_the_boot_time_did_not_move():
    row = _disk_read(disk.evaluate(_disk(_boot(BOOT, 300, OTHER_ID), _boot(BOOT, UP, ID)), DISK_ENV))
    assert row["metric_value"] is None and "counters reset" in row["message"]


def test_without_a_boot_id_a_moved_boot_time_is_still_told_as_a_boot():
    row = _disk_read(disk.evaluate(_disk(_boot(STEPPED, UP + 900, None), _boot(BOOT, UP, None)), DISK_ENV))
    assert row["metric_value"] is None and "counters reset" in row["message"]


def test_one_read_with_a_boot_id_and_one_without_are_told_by_the_boot_time():
    same = _disk_read(disk.evaluate(_disk(_boot(BOOT, UP + 900, ID), _boot(BOOT, UP, None)), DISK_ENV))
    assert same["metric_value"] == "2.00"
    moved = _disk_read(disk.evaluate(_disk(_boot(STEPPED, UP + 900, ID), _boot(BOOT, UP, None)), DISK_ENV))
    assert moved["metric_value"] is None and "counters reset" in moved["message"]


def test_without_a_boot_id_a_real_boot_between_the_reads_is_still_a_reset():
    row = _disk_read(disk.evaluate(_disk(_boot(REBOOT, 360, None), _boot(BOOT, UP, None)), DISK_ENV))
    assert row["metric_value"] is None and "counters reset" in row["message"]


def test_an_unknown_boot_id_is_no_boot_id():
    row = _disk_read(disk.evaluate(_disk(_boot(STEPPED, UP + 900, "unknown"), _boot(BOOT, UP, "unknown")), DISK_ENV))
    assert row["metric_value"] is None and "counters reset" in row["message"]


# --------------------------------------------------------------------------- network
NET_ENV = {"NET_ERROR_WARN_PCT": "1", "NET_DROP_WARN_PCT": "1", "NET_MIN_PACKETS": "1000", "NET_UTIL_WARN_PCT": "90",
           "SUSTAIN_INTERVALS": "1", "MAX_PAIR_SECONDS": "2700", "FRESH_READ_SECONDS": "600"}


def _nic(packets: int, boot: dict) -> dict:
    return {"rx_packets_total": str(packets), "tx_packets_total": "0", "rx_errors_total": "0", "tx_errors_total": "0",
            "rx_dropped_total": "0", "tx_dropped_total": "0", "rx_bytes_total": "0", "tx_bytes_total": "0",
            "speed_mbps": "1000", **boot}


def test_a_linux_interface_whose_boot_time_moved_with_the_clock_is_still_graded():
    handover = _handover("OS_NETWORK_COUNTERS", [(0, {"eth0": _nic(50_000, _boot(STEPPED, UP + 900, ID))}),
                                                 (15, {"eth0": _nic(10_000, _boot(BOOT, UP, ID))})])
    rows = network.evaluate(handover, NET_ENV)
    assert not any("counters reset" in row["message"] for row in rows)
    assert any(row["metric_value"] is not None for row in rows)


# --------------------------------------------------------------------------- OOM kills
OOM_ENV = {"OOM_KILLS_WARN_COUNT": "1", "FRESH_READ_SECONDS": "600"}


def _oom(newer_total: str, newer_boot: dict, older_total: str, older_boot: dict):
    return _handover("OS_MEMORY_COUNTERS", [(0, {"oom_kill": {"metric_value": newer_total, **newer_boot}}),
                                            (15, {"oom_kill": {"metric_value": older_total, **older_boot}})])


def test_a_clock_set_back_does_not_tell_old_oom_kills_as_new():
    row = oom.evaluate(_oom("7", _boot(STEPPED, UP + 900, ID), "7", _boot(BOOT, UP, ID)), OOM_ENV)[0]
    assert (row["metric_value"], row["status"]) == ("0", "OK")
    assert "since the host booted" not in row["message"]


def test_kills_after_a_real_boot_are_still_counted_from_the_boot():
    row = oom.evaluate(_oom("1", _boot(REBOOT, 360, OTHER_ID), "7", _boot(BOOT, UP, ID)), OOM_ENV)[0]
    assert (row["metric_value"], row["status"]) == ("1", "WARNING") and "since the host booted" in row["message"]


# --------------------------------------------------------------------------- CPU busy
CPU_ENV = {"CPU_BUSY_WARN_PCT": "85", "CPU_BUSY_CRIT_PCT": "95", "SUSTAIN_INTERVALS": "1", "MAX_PAIR_SECONDS": "2700"}


def _cpu(newer_since: str, newer_clock: float, older_since: str, older_clock: float, boot_id: str | None):
    def read(busy: int, idle: int, since: str, clock: float) -> dict:
        common = {"counters_since": since.replace("T", " ").rstrip("Z"), "logical_cpus": "2"}
        if boot_id:
            common["boot_id"] = boot_id
        return {"host_busy_ms": {"metric_value": str(busy), **common}, "host_idle_ms": {"metric_value": str(idle), **common}}
    return _handover("OS_CPU_COUNTERS", [(0, read(900_000, 2_700_000, newer_since, newer_clock)),
                                         (15, read(450_000, 1_350_000, older_since, older_clock))])


def test_cpu_busy_is_graded_across_a_clock_set_back():
    rows = cpu.evaluate(_cpu(STEPPED, UP + 900, BOOT, UP, ID), CPU_ENV)
    assert rows[0]["metric_value"] is not None and float(rows[0]["metric_value"]) == pytest.approx(25.0)
    assert "restarted" not in rows[0]["message"]


def test_cpu_busy_across_a_real_boot_is_still_a_reset():
    handover = _cpu(REBOOT, 360, BOOT, UP, None)
    handover["reads"][0]["items"]["host_busy_ms"]["boot_id"] = OTHER_ID
    handover["reads"][1]["items"]["host_busy_ms"]["boot_id"] = ID
    rows = cpu.evaluate(handover, CPU_ENV)
    assert rows[0]["metric_value"] is None and "restarted" in rows[0]["message"]


# --------------------------------------------------------------------------- what the scripts send
@pytest.mark.parametrize("script", ["015_os_cpu_counters.sh", "029_os_disk_counters.sh", "030_os_network_counters.sh",
                                    "031_os_memory_counters.sh"])
def test_every_linux_counter_script_sends_its_boot_id(script):
    text = (COLLECTORS / "os" / "linux" / script).read_text(encoding="utf-8")
    assert "kernel/random/boot_id" in text and "boot_id=$boot_id" in text


@pytest.mark.parametrize("catalog", CATALOGS, ids=lambda path: path.parent.name + "/" + path.name)
def test_each_store_metric_is_handed_the_boot_id(catalog):
    items = json.loads(catalog.read_text(encoding="utf-8"))
    items = items if isinstance(items, list) else next(v for v in items.values() if isinstance(v, list))
    fields = {m["metric_code"]: m["store_reads"]["fields"] for m in items
              if m.get("metric_code") in ("OS_CPU_BUSY_INTERVAL", "OS_DISK_LATENCY_INTERVAL", "OS_NETWORK_INTERVAL",
                                          "OS_OOM_KILLS_INTERVAL")}
    assert len(fields) == 4
    for code, names in fields.items():
        assert "boot_id" in names, code
