"""A Windows host is read for memory pressure, disk latency and TCP errors, as a Linux host is (1.535).

The operator, 2026-12-10: *compare dbabrain with the well-known DB and OS metrics and SRE practice and build
what is missing.* 1.528 brought the USE method's saturation and errors to Linux; the estate's SQL Servers
run on Windows, where a query waiting on PAGEIOLATCH has a slow disk behind it, a host near its commit
limit fails allocations, and clients' timeouts show first as retransmits - and none of it was read there.
Each script reads the raw performance counters twice, two seconds apart (the raw classes: the cooked
Get-Counter values failed outright on one host), and keeps the Linux script's item names, units and
limits, so a page or a rule reads one metric whatever the platform.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WINDOWS = ROOT / "dbabrain" / "metrics" / "collectors" / "os" / "windows"
POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")
needs_powershell = pytest.mark.skipif(not POWERSHELL, reason="no PowerShell here")


def _run(tmp_path, script: str, before, after, **env) -> dict[str, dict]:
    (tmp_path / "before.json").write_text(json.dumps(before), encoding="utf-8")
    (tmp_path / "after.json").write_text(json.dumps(after), encoding="utf-8")
    environment = {**__import__("os").environ, "OS_PERF_BEFORE": str(tmp_path / "before.json"),
                   "OS_PERF_AFTER": str(tmp_path / "after.json"), **{k: str(v) for k, v in env.items()}}
    out = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                          str(WINDOWS / script)], capture_output=True, text=True, timeout=120, env=environment)
    rows = json.loads(out.stdout)
    return {row["metric_item"]: row for row in rows}


FREQ = 10_000_000          # Frequency_PerfTime: ticks a second


def _disk(name, reads, read_ticks, writes, write_ticks, queue=0):
    return {"Name": name, "Frequency_PerfTime": FREQ, "AvgDisksecPerRead": read_ticks, "AvgDisksecPerRead_Base": reads,
            "AvgDisksecPerWrite": write_ticks, "AvgDisksecPerWrite_Base": writes, "CurrentDiskQueueLength": queue}


@needs_powershell
def test_await_is_the_time_an_io_took_on_each_physical_disk(tmp_path):
    # Disk 0: 40 reads that took 0.8 s (20 ms each) and 60 writes that took 4.2 s (70 ms each): 50 ms an I/O.
    before = [_disk("_Total", 0, 0, 0, 0), _disk("0 C:", 1000, 5_000_000, 2000, 9_000_000),
              _disk("1 D:", 50, 100_000, 0, 0)]
    after = [_disk("_Total", 0, 0, 0, 0), _disk("0 C:", 1040, 13_000_000, 2060, 51_000_000, queue=7),
             _disk("1 D:", 54, 140_000, 0, 0)]
    rows = _run(tmp_path, "022_os_disk_latency.ps1", before, after)
    assert set(rows) == {"0 C:", "1 D:"}, "_Total is the sum of the disks, not a disk"
    c = rows["0 C:"]
    # Reads (20 ms) and writes (70 ms) are graded apart since 2.1.0: the writes are past 50 ms, CRITICAL.
    assert (c["metric_value"], c["metric_unit"], c["status"]) == ("70", "ms", "CRITICAL")
    assert "graded_on=write, r_await_ms=20, w_await_ms=70, await_ms=50" in c["message"] and "queue=7" in c["message"]
    # Four slow reads (1 ms each here) on an idle disk are below OS_DISK_MIN_IOS: not graded.
    assert rows["1 D:"]["status"] == "OK"


@needs_powershell
def test_a_slow_io_on_an_idle_disk_is_not_a_finding_and_the_limits_are_the_targets(tmp_path):
    before = [_disk("0 C:", 0, 0, 0, 0)]
    after = [_disk("0 C:", 3, 6_000_000, 0, 0)]        # 3 reads of 200 ms
    assert _run(tmp_path, "022_os_disk_latency.ps1", before, after)["0 C:"]["status"] == "OK"
    rows = _run(tmp_path, "022_os_disk_latency.ps1", before, after, OS_DISK_MIN_IOS=2)
    assert rows["0 C:"]["status"] == "CRITICAL" and rows["0 C:"]["metric_value"] == "200"


def _memory(at_ticks, pages_in, pages_out, committed_gb, limit_gb, available_mb=4096):
    return [{"Frequency_PerfTime": FREQ, "Timestamp_PerfTime": at_ticks, "PagesInputPersec": pages_in,
             "PagesOutputPersec": pages_out, "CommittedBytes": committed_gb * 2**30, "CommitLimit": limit_gb * 2**30,
             "AvailableMBytes": available_mb}]


@needs_powershell
def test_paging_is_a_rate_over_the_samples_own_clock_and_the_commit_charge_is_graded(tmp_path):
    # 2 s apart by the counters' clock: 1500 pages in and 900 out is 1200 pages a second.
    rows = _run(tmp_path, "021_os_memory_pressure.ps1", _memory(0, 10_000, 500, 30, 48),
                _memory(2 * FREQ, 11_500, 1_400, 46, 48), OS_PAGEFILE_PERCENT=20)
    assert (rows["swapping"]["metric_value"], rows["swapping"]["status"]) == ("1200", "WARNING")
    assert "pagefile_used_pct=20 (yes), pagefile_warn_at=5" in rows["swapping"]["message"]
    assert (rows["commit_charge"]["metric_value"], rows["commit_charge"]["status"]) == ("95.83", "WARNING")
    assert rows["low_memory_events"]["status"] == "OK" and rows["available_mb"]["metric_value"] == "4096"
    calm = _run(tmp_path, "021_os_memory_pressure.ps1", _memory(0, 0, 0, 20, 48), _memory(2 * FREQ, 10, 0, 20, 48))
    assert calm["swapping"]["status"] == "OK" and calm["commit_charge"]["status"] == "OK"


@needs_powershell
def test_fast_file_reads_with_an_empty_page_file_are_not_swapping(tmp_path):
    """2.2 (1.595): Pages/sec counts mapped-file reads too. A 330 GB SQL Server node read 4045 pages/s, all
    in, with 177 GB free and a page file never used since boot - and was warned of swapping."""
    rows = _run(tmp_path, "021_os_memory_pressure.ps1", _memory(0, 0, 0, 20, 48), _memory(2 * FREQ, 8_090, 0, 20, 48),
                OS_PAGEFILE_PERCENT=0)
    assert (rows["swapping"]["metric_value"], rows["swapping"]["status"]) == ("4045", "OK")
    assert "the rate is file reads, not swapping" in rows["swapping"]["message"]
    # Its own limit is a setting, as every other one: at 0 the page file no longer has to hold anything.
    strict = _run(tmp_path, "021_os_memory_pressure.ps1", _memory(0, 0, 0, 20, 48), _memory(2 * FREQ, 8_090, 0, 20, 48),
                  OS_PAGEFILE_PERCENT=0, OS_PAGEFILE_WARN_PERCENT=0)
    assert strict["swapping"]["status"] == "WARNING"


@needs_powershell
def test_a_low_virtual_memory_event_is_a_warning_as_an_oom_kill_is_on_linux(tmp_path):
    rows = _run(tmp_path, "021_os_memory_pressure.ps1", _memory(0, 0, 0, 20, 48), _memory(2 * FREQ, 0, 0, 20, 48),
                OS_LOW_MEMORY_EVENTS=2)
    assert (rows["low_memory_events"]["metric_value"], rows["low_memory_events"]["status"]) == ("2", "WARNING")


def _tcp(sent, resent, failures=0, resets=0, established=10):
    return {"SegmentsSentPersec": sent, "SegmentsRetransmittedPersec": resent, "ConnectionFailures": failures,
            "ConnectionsReset": resets, "ConnectionsEstablished": established}


@needs_powershell
def test_retransmits_are_a_share_of_the_segments_sent_over_ipv4_and_ipv6(tmp_path):
    before = [_tcp(1000, 10), _tcp(100, 0)]
    after = [_tcp(1300, 30, failures=3, resets=1, established=40), _tcp(200, 0, established=2)]
    rows = _run(tmp_path, "023_os_tcp_health.ps1", before, after)
    assert (rows["tcp_retransmit"]["metric_value"], rows["tcp_retransmit"]["status"]) == ("5", "WARNING")
    assert "20 of 400 segments" in rows["tcp_retransmit"]["message"]
    assert rows["tcp_connection_failures"]["metric_value"] == "3" and rows["tcp_resets"]["metric_value"] == "1"
    assert rows["tcp_established"]["metric_value"] == "42"


@needs_powershell
def test_a_few_segments_resent_out_of_a_few_sent_is_not_a_finding(tmp_path):
    rows = _run(tmp_path, "023_os_tcp_health.ps1", [_tcp(0, 0)], [_tcp(20, 5)])
    assert rows["tcp_retransmit"]["metric_value"] == "25" and rows["tcp_retransmit"]["status"] == "OK"


@pytest.mark.parametrize("script", ["021_os_memory_pressure.ps1", "022_os_disk_latency.ps1", "023_os_tcp_health.ps1"])
def test_each_script_is_written_for_powershell_3_and_never_ends_its_session(script):
    code = (WINDOWS / script).read_text(encoding="utf-8")
    assert "::new(" not in code and "??" not in code and "New-TemporaryFile" not in code
    # A remote session's script that calls exit can end the session before its rows are read back.
    assert "\nexit" not in code and " exit " not in code
    # The raw classes, differenced - never Get-Counter's cooked values, which failed on one host.
    assert "Win32_PerfRawData_" in code and "Get-Counter '" not in code
