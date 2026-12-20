"""A Linux host is read for saturation and errors, not only for how much it is used.

The operator, 2026-12-10: compare dbabrain with the well-known OS metrics and SRE practice and build
what is missing. Brendan Gregg's USE method asks three questions of every resource - utilization,
saturation, errors - and dbabrain's Linux collectors answered only the first: CPU %, memory %, disk
space and throughput, interface error counters. A database host whose CPU reads 60 % can still have
tasks queued for it or a hypervisor taking it; one whose disk is half empty can be out of inodes or
answering every I/O in 200 ms. Five metrics hold the rest of his Linux checklist: OS_CPU_SATURATION
(run queue, steal), OS_MEMORY_PRESSURE (swapping, the OOM killer), OS_DISK_LATENCY (await),
OS_TCP_HEALTH (retransmits, listen overflows) and OS_FILE_LIMITS (inodes, file handles).

Each script reads /proc twice; OS_PROC_ROOT and OS_PROC_ROOT_AFTER point the two reads at a fake
/proc here, so every figure below is worked out by hand from the counters written.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import present_copies
from conftest import shipped_config

ROOT = Path(__file__).resolve().parents[2]
LINUX = ROOT / "dbabrain" / "metrics" / "collectors" / "os" / "linux"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"
BASH = shutil.which("bash")

SCRIPTS = {
    "OS_CPU_SATURATION": "020_os_cpu_saturation.sh",
    "OS_MEMORY_PRESSURE": "021_os_memory_pressure.sh",
    "OS_DISK_LATENCY": "022_os_disk_latency.sh",
    "OS_TCP_HEALTH": "023_os_tcp_health.sh",
    "OS_FILE_LIMITS": "024_os_file_limits.sh",
}


def _definitions(path: Path = CATALOGUE) -> dict[str, dict]:
    metrics = json.loads(path.read_text(encoding="utf-8"))["metrics"]
    return {m["metric_code"]: m for m in metrics if m["metric_code"] in SCRIPTS}


def _write(root: Path, files: dict[str, str]) -> Path:
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8", newline="\n")
    return root


def _fake(tmp_path: Path, name: str, body: str) -> None:
    fake = tmp_path / "bin" / name
    fake.parent.mkdir(parents=True, exist_ok=True)
    fake.write_bytes(("#!/bin/bash\n" + body).encode("utf-8"))
    fake.chmod(0o755)


def _run(tmp_path: Path, code: str, before: dict[str, str], after: dict[str, str] | None = None,
         **env_extra: str) -> dict[str, dict]:
    if BASH is None:
        pytest.skip("needs bash")
    first = _write(tmp_path / "before", before)
    second = _write(tmp_path / "after", after if after is not None else before)
    work = tmp_path / "cwd"
    work.mkdir()
    env = {**os.environ, "OS_PROC_ROOT": first.as_posix(), "OS_PROC_ROOT_AFTER": second.as_posix(),
           "OS_SAMPLE_SECONDS": "0", **env_extra,
           "PATH": str(tmp_path / "bin") + os.pathsep + os.environ.get("PATH", "")}
    done = subprocess.run([BASH, (LINUX / SCRIPTS[code]).as_posix()], capture_output=True, text=True,
                          env=env, cwd=work, timeout=60)
    assert done.returncode == 0, done.stderr
    # awk reads `print x > y` as a write to a file named y: a first draft left a file named 0 in
    # the SSH login's home directory on a real host. Nothing may be written where the script runs.
    assert list(work.iterdir()) == [], "the script wrote a file in its working directory"
    return {row["metric_item"]: row for row in json.loads(done.stdout)}


# ---------------------------------------------------------------- definitions


#: The three that read Windows' own counters too (1.535); the other two have no Windows counterpart.
WINDOWS_TOO = {"OS_MEMORY_PRESSURE", "OS_DISK_LATENCY", "OS_TCP_HEALTH"}


#: An instant reading an interval metric replaced, marked unused where the successor runs (the operator, 2026-12-11;
#: test_an_instant_metric_an_interval_metric_replaces_is_marked_unused.py).
SUPERSEDED = {"OS_DISK_LATENCY": "Superseded by OS_DISK_LATENCY_INTERVAL"}


def test_each_metric_reads_linux_hosts_and_its_file_exists():
    definitions = _definitions()
    assert set(definitions) == set(SCRIPTS)
    for code, metric in definitions.items():
        assert metric["category"] == "os" and metric["collector_type"] == "cmd"
        linux = [v for v in metric["variants"] if v["platform"] == "linux"]
        # OS_DISK_LATENCY's Linux variant is superseded by OS_DISK_LATENCY_INTERVAL (2026-12-11): marked, not removed.
        assert [{k: v[k] for k in ("platform", "name", "file")} for v in linux] == [
            {"platform": "linux", "name": "linux_bash", "file": f"os/linux/{SCRIPTS[code]}"}]
        assert all(v.get("supported", True) for v in linux) == (code not in SUPERSEDED)
        assert {v["platform"] for v in metric["variants"]} == ({"linux", "windows"} if code in WINDOWS_TOO else {"linux"})
        assert (LINUX / SCRIPTS[code]).is_file()
        assert b"\r\n" not in (LINUX / SCRIPTS[code]).read_bytes()


def test_the_examples_and_the_data_ship_the_same_definitions_as_the_catalogue():
    catalogue = _definitions()
    assert _definitions(ROOT / "data" / "metric_definitions.example.json") == catalogue
    for copy in present_copies(ROOT / "data" / "metric_definitions.json"):
        assert _definitions(copy) == catalogue


def test_a_finding_is_a_warning_in_prod_and_logging_off_it():
    for metric in _definitions().values():
        severity = metric["report_policy"]["severity"]
        assert severity["prod"] == "WARNING" and severity["lab"] == "LOGGING" and severity["dev"] == "LOGGING"
        assert metric["report_policy"]["action"]


def test_a_windows_host_is_not_applicable_rather_than_failing_every_cycle():
    from dbabrain.metrics.collector import _metric_unsupported_reason
    from dbabrain.metrics.definitions import load_metric_definitions
    from dbabrain.metrics.models import MetricTarget

    metrics = {m.metric_code: m for m in load_metric_definitions(shipped_config("metric_definitions.json"))}

    def target(platform: str) -> MetricTarget:
        return MetricTarget(
            target_id="ACME-192-0-2-40-HOST", server_id="ACME-192-0-2-40-HOST", ip="192.0.2.40",
            db_type="host", db_name="", credential_name="c", platform=platform,
            cmd_access={"enabled": True, "method": "winrm" if platform == "windows" else "ssh",
                        "host": "192.0.2.40"},
        )

    for code in SCRIPTS:
        if code in SUPERSEDED:
            for platform in ("windows", "linux"):
                assert _metric_unsupported_reason(metrics[code], target(platform)).startswith(SUPERSEDED[code])
            continue
        if code in WINDOWS_TOO:
            assert _metric_unsupported_reason(metrics[code], target("windows")) == ""
        else:
            assert _metric_unsupported_reason(metrics[code], target("windows")) == (
                "no windows variant: this metric reads linux hosts only")
        assert _metric_unsupported_reason(metrics[code], target("linux")) == ""
    # A metric with both variants is untouched by the rule.
    assert _metric_unsupported_reason(metrics["OS_NETWORK"], target("windows")) == ""


# ---------------------------------------------------------------- OS_CPU_SATURATION


def _stat(user: int, idle: int, iowait: int, steal: int, running: int, cpus: int = 2) -> str:
    lines = [f"cpu  {user} 0 0 {idle} {iowait} 0 0 {steal} 0 0"]
    lines += [f"cpu{i} 0 0 0 0 0 0 0 0 0 0" for i in range(cpus)]
    lines += ["intr 0", f"procs_running {running}", "procs_blocked 0"]
    return "\n".join(lines) + "\n"


def test_steal_and_iowait_are_shares_of_the_cpu_time_between_the_two_reads(tmp_path):
    # Between the reads: 800 user + 100 idle + 0 iowait + 100 steal = 1000 ticks -> 10 % steal.
    rows = _run(tmp_path, "OS_CPU_SATURATION", {"stat": _stat(1000, 5000, 200, 0, 2)},
                {"stat": _stat(1800, 5100, 200, 100, 2)})
    assert rows["cpu_steal"]["metric_value"] == "10.00" and rows["cpu_steal"]["status"] == "WARNING"
    assert rows["cpu_iowait"]["metric_value"] == "0.00" and rows["cpu_iowait"]["status"] == "OK"


def test_a_run_queue_beyond_two_tasks_a_cpu_is_saturation(tmp_path):
    # procs_running counts the reader itself: 6 running is 5 waiting or running others, on 2 CPUs.
    rows = _run(tmp_path, "OS_CPU_SATURATION", {"stat": _stat(0, 100, 0, 0, 6)}, {"stat": _stat(0, 200, 0, 0, 6)})
    queue = rows["run_queue"]
    assert queue["metric_value"] == "5.00" and queue["status"] == "WARNING"
    assert "per_cpu=2.50" in queue["message"] and "logical_cpus=2" in queue["message"]


def test_an_idle_host_reads_ok_and_its_cpu_pressure_is_reported_when_the_kernel_has_it(tmp_path):
    pressure = "some avg10=1.00 avg60=3.25 avg300=2.00 total=1\nfull avg10=0.00 avg60=0.00 avg300=0.00 total=0\n"
    rows = _run(tmp_path, "OS_CPU_SATURATION", {"stat": _stat(0, 100, 0, 0, 1), "pressure/cpu": pressure},
                {"stat": _stat(10, 200, 0, 0, 1), "pressure/cpu": pressure})
    assert rows["run_queue"]["status"] == "OK" and rows["cpu_steal"]["status"] == "OK"
    assert rows["cpu_pressure"]["metric_value"] == "3.25"


def test_a_cpu_threshold_is_taken_from_the_targets_collector_env(tmp_path):
    rows = _run(tmp_path, "OS_CPU_SATURATION", {"stat": _stat(1000, 5000, 0, 0, 1)},
                {"stat": _stat(1980, 5000, 0, 20, 1)}, OS_STEAL_WARN_PERCENT="1")
    assert rows["cpu_steal"]["metric_value"] == "2.00" and rows["cpu_steal"]["status"] == "WARNING"


# ---------------------------------------------------------------- OS_MEMORY_PRESSURE


def _vmstat(swap_in: int, swap_out: int, faults: int, oom: int | None = 3) -> str:
    text = f"nr_free_pages 1\npswpin {swap_in}\npswpout {swap_out}\npgmajfault {faults}\n"
    return text + (f"oom_kill {oom}\n" if oom is not None else "")


def test_swapping_is_pages_in_and_out_between_the_reads(tmp_path):
    rows = _run(tmp_path, "OS_MEMORY_PRESSURE", {"vmstat": _vmstat(100, 100, 10)}, {"vmstat": _vmstat(160, 200, 15)})
    assert rows["swapping"]["metric_value"] == "160.00" and rows["swapping"]["status"] == "WARNING"
    assert "in=60.00, out=100.00" in rows["swapping"]["message"]
    assert rows["major_faults"]["metric_value"] == "5.00" and rows["major_faults"]["status"] == "OK"


def test_an_oom_kill_in_the_kernel_log_is_a_warning_with_its_victim(tmp_path):
    _fake(tmp_path, "journalctl", 'case "$*" in\n'
          '  *"-n 1"*) echo "Linux version 6.8.0" ;;\n'
          '  *) echo "Out of memory: Killed process 4242 (postgres) total-vm:1kB"\n'
          '     echo "Killed process 4243 (java) total-vm:1kB" ;;\nesac\n')
    rows = _run(tmp_path, "OS_MEMORY_PRESSURE", {"vmstat": _vmstat(0, 0, 0)})
    oom = rows["oom_kills"]
    assert oom["metric_value"] == "2" and oom["status"] == "WARNING"
    assert "4242 (postgres), 4243 (java)" in oom["message"] and "since_boot=3" in oom["message"]
    assert rows["swapping"]["status"] == "OK"


def test_a_kernel_log_the_login_cannot_read_is_said_to_be_and_not_read_as_no_kill(tmp_path):
    # journalctl answers nothing and exit 0 to a login outside systemd-journal / adm.
    _fake(tmp_path, "journalctl", "exit 0\n")
    oom = _run(tmp_path, "OS_MEMORY_PRESSURE", {"vmstat": _vmstat(0, 0, 0, oom=None)})["oom_kills"]
    # Not read is LOGGING, never OK (2.1.0): an unreadable log is not a log without a kill.
    assert oom["metric_value"] == "n/a" and oom["status"] == "LOGGING"
    assert "cannot be read" in oom["message"] and "since_boot=n/a" in oom["message"]


# ---------------------------------------------------------------- OS_DISK_LATENCY


def _diskstats(*disks: tuple[str, int, int, int, int, int, int]) -> str:
    # major minor name reads merged sectors ms_read writes merged sectors ms_write in_flight io_ms weighted
    return "".join(f"   8 0 {name} {r} 0 0 {rms} {w} 0 0 {wms} 0 {io} {wt}\n" for name, r, rms, w, wms, io, wt in disks)


def test_await_is_the_time_an_io_took_on_each_whole_disk(tmp_path):
    before = _diskstats(("sda", 100, 1000, 100, 1000, 500, 2000), ("sda1", 100, 1000, 100, 1000, 500, 2000),
                        ("dm-0", 100, 1000, 100, 1000, 500, 2000), ("nvme0n1", 10, 10, 10, 10, 10, 10))
    # sda: 10 reads in 300 ms (30 ms each) and 10 writes in 1100 ms (110 ms each); nvme0n1: 20 I/Os in 20 ms.
    # Reads and writes are graded apart since 2.1.0: the writes are CRITICAL, and they are the value.
    after = _diskstats(("sda", 110, 1300, 110, 2100, 1000, 3400), ("sda1", 110, 1300, 110, 2100, 1000, 3400),
                       ("dm-0", 110, 1300, 110, 2100, 1000, 3400), ("nvme0n1", 20, 20, 20, 20, 30, 30))
    rows = _run(tmp_path, "OS_DISK_LATENCY", {"diskstats": before}, {"diskstats": after})
    assert set(rows) == {"sda", "nvme0n1"}, "a partition or a device-mapper device counts its disk's I/O twice"
    sda = rows["sda"]
    assert sda["metric_value"] == "110.00" and sda["status"] == "CRITICAL" and sda["metric_unit"] == "ms"
    assert "graded_on=write, r_await_ms=30.00, w_await_ms=110.00, await_ms=70.00" in sda["message"]
    assert "util_percent=50.0" in sda["message"]
    assert rows["nvme0n1"]["metric_value"] == "1.00" and rows["nvme0n1"]["status"] == "OK"


def test_a_slow_io_on_an_idle_disk_is_not_a_finding(tmp_path):
    rows = _run(tmp_path, "OS_DISK_LATENCY", {"diskstats": _diskstats(("vda", 0, 0, 0, 0, 0, 0))},
                {"diskstats": _diskstats(("vda", 1, 900, 0, 0, 900, 900))})
    assert rows["vda"]["metric_value"] == "900.00" and rows["vda"]["status"] == "OK"
    assert "ios_in_sample=1" in rows["vda"]["message"]


# ---------------------------------------------------------------- OS_TCP_HEALTH


def _snmp(out_segs: int, retrans: int, established: int = 7) -> str:
    return ("Ip: Forwarding DefaultTTL\nIp: 1 64\n"
            "Tcp: RtoAlgorithm ActiveOpens CurrEstab InSegs OutSegs RetransSegs InErrs\n"
            f"Tcp: 1 5 {established} 100 {out_segs} {retrans} 0\n")


def _netstat(overflows: int) -> str:
    return f"TcpExt: SyncookiesSent ListenOverflows ListenDrops\nTcpExt: 0 {overflows} {overflows}\n"


def test_retransmits_are_a_share_of_the_segments_sent_between_the_reads(tmp_path):
    sockstat = "sockets: used 40\nTCP: inuse 12 orphan 1 tw 30 alloc 15 mem 2\n"
    rows = _run(tmp_path, "OS_TCP_HEALTH",
                {"net/snmp": _snmp(1000, 10), "net/netstat": _netstat(4), "net/sockstat": sockstat},
                {"net/snmp": _snmp(2000, 70), "net/netstat": _netstat(4), "net/sockstat": sockstat})
    assert rows["tcp_retransmit"]["metric_value"] == "6.00" and rows["tcp_retransmit"]["status"] == "WARNING"
    assert rows["tcp_listen_overflows"]["metric_value"] == "0" and "since_boot=4" in rows["tcp_listen_overflows"]["message"]
    assert rows["tcp_established"]["metric_value"] == "7"
    assert rows["tcp_sockets"]["message"] == "tcp_sockets in_use=12, time_wait=30, orphaned=1 (not graded)"


def test_a_few_segments_resent_out_of_a_few_sent_is_not_a_finding(tmp_path):
    rows = _run(tmp_path, "OS_TCP_HEALTH", {"net/snmp": _snmp(100, 0), "net/netstat": _netstat(0)},
                {"net/snmp": _snmp(150, 10), "net/netstat": _netstat(0)})
    assert rows["tcp_retransmit"]["metric_value"] == "20.00" and rows["tcp_retransmit"]["status"] == "OK"


def test_a_connection_dropped_on_a_full_accept_queue_is_a_warning(tmp_path):
    rows = _run(tmp_path, "OS_TCP_HEALTH", {"net/snmp": _snmp(0, 0), "net/netstat": _netstat(10)},
                {"net/snmp": _snmp(0, 0), "net/netstat": _netstat(13)})
    assert rows["tcp_listen_overflows"]["metric_value"] == "3" and rows["tcp_listen_overflows"]["status"] == "WARNING"
    assert rows["tcp_retransmit"]["metric_value"] == "0.00"


def _conntrack(count: int, maximum: int, drops_per_cpu: tuple[int, ...] = (0, 0)) -> dict[str, str]:
    """The netfilter files: the count and its limit, and the per-CPU statistics - hexadecimal, as
    the kernel writes them, with the drop column among the others."""
    header = "entries  clashres found invalid insert insert_failed drop early_drop error search_restart\n"
    lines = "".join(f"{count:08x}  00000000 00000000 00000000 00000000 00000000 {d:08x} 00000000 00000000 00000000\n"
                    for d in drops_per_cpu)
    return {"sys/net/netfilter/nf_conntrack_count": f"{count}\n",
            "sys/net/netfilter/nf_conntrack_max": f"{maximum}\n",
            "net/stat/nf_conntrack": header + lines}


def _tcp(**extra: str) -> dict[str, str]:
    return {"net/snmp": _snmp(0, 0), "net/netstat": _netstat(0), **extra}


def test_a_conntrack_table_filling_up_is_graded_at_80_and_95_percent(tmp_path):
    """1.544: full, the kernel drops every new connection's first packet - only timeouts show it."""
    for maximum, status in ((1000, "OK"), (110, "WARNING"), (100, "CRITICAL")):
        where = tmp_path / str(maximum)
        rows = _run(where, "OS_TCP_HEALTH", _tcp(**_conntrack(96, maximum)))
        assert rows["conntrack_table"]["status"] == status, maximum
    assert rows["conntrack_table"]["metric_value"] == "96.00"
    assert "conntrack_table=96 of 100" in rows["conntrack_table"]["message"]


def test_packets_conntrack_dropped_between_the_reads_are_a_warning_and_old_drops_are_not(tmp_path):
    before = _tcp(**_conntrack(10, 1000, (0x10, 0x5)))
    rows = _run(tmp_path / "new", "OS_TCP_HEALTH", before, _tcp(**_conntrack(10, 1000, (0x12, 0x5))))
    table = rows["conntrack_table"]
    assert table["status"] == "WARNING"
    assert "dropped_in_sample=2, dropped_since_boot=23" in table["message"], "hex summed over the CPUs"
    still = _run(tmp_path / "old", "OS_TCP_HEALTH", before)["conntrack_table"]
    assert still["status"] == "OK" and "dropped_since_boot=21" in still["message"]


def test_a_kernel_without_the_conntrack_statistics_file_still_grades_the_table_and_says_the_drops_were_not_read(tmp_path):
    """Ubuntu's 6.x kernels have no /proc/net/stat/nf_conntrack (read on the 187.141 lab, 2026-12-11)."""
    files = _conntrack(900, 1000)
    del files["net/stat/nf_conntrack"]
    table = _run(tmp_path, "OS_TCP_HEALTH", _tcp(**files))["conntrack_table"]
    assert table["status"] == "WARNING" and "drops not read" in table["message"]


def test_a_host_without_connection_tracking_has_no_conntrack_row(tmp_path):
    assert "conntrack_table" not in _run(tmp_path, "OS_TCP_HEALTH", _tcp())


# ---------------------------------------------------------------- OS_FILE_LIMITS


def test_inodes_are_graded_as_space_is_and_file_handles_against_file_max(tmp_path):
    _fake(tmp_path, "df", "cat <<'OUT'\n"
          "Filesystem Inodes IUsed IFree IUse% Mounted on\n"
          "/dev/sda1 1000 960 40 96% /\n"
          "/dev/sdb1 1000 860 140 86% /data\n"
          "/dev/sdc1 1000 10 990 1% /backup\n"
          "/dev/sdd1 0 0 0 - /btrfs\n"
          "OUT\n")
    rows = _run(tmp_path, "OS_FILE_LIMITS", {"sys/fs/file-nr": "850\t0\t1000\n"})
    assert rows["/ inodes"]["status"] == "CRITICAL" and rows["/ inodes"]["metric_value"] == "96"
    assert rows["/data inodes"]["status"] == "WARNING" and rows["/backup inodes"]["status"] == "OK"
    assert "/btrfs inodes" not in rows, "a filesystem that allocates inodes as it goes has no limit"
    handles = rows["file_handles"]
    assert handles["metric_value"] == "85.00" and handles["status"] == "WARNING"
    assert "allocated=850 of fs.file-max=1000" in handles["message"]


def test_a_metric_whose_sql_differs_by_version_is_not_guessed_for_a_target_that_states_none():
    """ORD 535 P17 (the tanthanhkaka02 run): a PostgreSQL 18.6 target registered without major_version was handed the
    pre-17 checkpoint query - every variant matched an unknown version and the last listed answered - and graded
    WARNING for `column "checkpoints_timed" does not exist`, as if the server had the problem. Now it is not
    applicable, saying what to state; with the version stated the right file runs."""
    from dbabrain.metrics.collector import _metric_unsupported_reason, _resolve_metric_file_path
    from dbabrain.metrics.definitions import load_metric_definitions
    from dbabrain.metrics.models import MetricTarget

    metrics = {m.metric_code: m for m in load_metric_definitions(shipped_config("metric_definitions.json"))}

    def target(**info) -> MetricTarget:
        return MetricTarget(target_id="LAB-PG", server_id="LAB-PG", ip="192.0.2.20", db_type="postgresql",
                            db_name="postgres", credential_name="c", connection_info=info)

    checkpoint = metrics["POSTGRES_CHECKPOINT_PRESSURE"]
    assert "major_version is not stated for LAB-PG" in _metric_unsupported_reason(checkpoint, target())
    assert _metric_unsupported_reason(checkpoint, target(major_version=18)) == ""
    assert str(_resolve_metric_file_path(checkpoint, target(major_version=18))).endswith("_17_plus.sql")
    # A metric with one SQL for every version still runs on a target that states none.
    def on_pg(m):
        return [v for v in m.variants if v.db_type in ("postgresql", "all", "multi", "*", "") and v.supported]

    unsplit = next(m for m in metrics.values() if on_pg(m) and m.collector_type == "sql"
                   and all(v.min_major_version is None and v.max_major_version is None for v in on_pg(m)))
    assert _metric_unsupported_reason(unsplit, target()) == ""
