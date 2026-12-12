"""A Windows host is graded by what its events and settings say, not by counts or a share that is normal.

The operator, 2026-12-11: do all of the 2.1.0 OS audit (audits/20261211_audit_metrics_os_windows_gap.md).
On Windows it found the event log graded by how many errors it held rather than which ones (a
storport 129 or an Ntfs 55 is the warning before SQL Server's 823 / 833; a hundred DCOM errors are
nothing), SQL Server's memory share graded as a leak, automatic services that stopped never seen,
a time service last synchronised days ago reading OK, the low-memory signal SQL Server itself obeys
never read, and a server certificate expiring under SQL Server's encryption unnoticed. Each test runs
the shipped PowerShell against a fixture file that stands for the host; nothing reads this PC.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WINDOWS = ROOT / "dbabrain" / "metrics" / "collectors" / "os" / "windows"
POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")

pytestmark = pytest.mark.skipif(not POWERSHELL or sys.platform != "win32",
                                reason="the scripts read Windows' own services and w32tm: Windows PowerShell on Windows")


def _fixture(tmp_path: Path, name: str, data) -> str:
    path = tmp_path / name
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return str(path)


def _run(script: str, **env: str) -> dict[str, dict]:
    # The engine's facts come from the test alone, never from the shell that runs it.
    inherited = {k: v for k, v in os.environ.items() if not k.startswith(("DBABRAIN_DB_", "OS_"))}
    done = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                           str(WINDOWS / script)], capture_output=True, text=True, timeout=120,
                          env={**inherited, **env})
    return {row["metric_item"]: row for row in json.loads(done.stdout)}


# --------------------------------------------------------------------------- #
# OS_EVENTLOG_CRITICAL: by event id
# --------------------------------------------------------------------------- #
def _events(tmp_path: Path, events: list[dict]) -> dict[str, dict]:
    return _run("012_os_eventlog_critical.ps1", OS_EVENT_FIXTURE=_fixture(tmp_path, "events.json", events))


def test_one_storport_timeout_is_a_storage_signal_and_nothing_else_is_raised(tmp_path):
    rows = _events(tmp_path, [{"ProviderName": "storport", "Id": 129, "Level": 3,
                               "Message": "Reset to device \\Device\\RaidPort0 was issued."}])

    assert (rows["signal:storage"]["metric_value"], rows["signal:storage"]["status"]) == ("1", "WARNING")
    for quiet in ("signal:filesystem", "signal:hardware", "signal:service_crash"):
        assert (rows[quiet]["metric_value"], rows[quiet]["status"]) == ("0", "OK")


def test_an_event_of_a_signal_provider_with_another_id_or_at_information_level_is_no_signal(tmp_path):
    rows = _events(tmp_path, [{"ProviderName": "disk", "Id": 158, "Level": 3, "Message": "duplicate id"},
                              {"ProviderName": "Ntfs", "Id": 98, "Level": 4, "Message": "Volume C: is healthy."}])
    assert rows["signal:storage"]["status"] == "OK" and rows["signal:filesystem"]["status"] == "OK"


def test_ten_disk_errors_in_the_window_are_critical(tmp_path):
    rows = _events(tmp_path, [{"ProviderName": "disk", "Id": 153, "Level": 3, "Message": "retried"}] * 10)
    assert (rows["signal:storage"]["metric_value"], rows["signal:storage"]["status"]) == ("10", "CRITICAL")


def test_an_uncorrected_hardware_error_is_critical_at_once_and_a_corrected_one_a_warning(tmp_path):
    corrected = _events(tmp_path, [{"ProviderName": "Microsoft-Windows-WHEA-Logger", "Id": 19, "Level": 3,
                                    "Message": "A corrected hardware error has occurred."}])
    uncorrected = _events(tmp_path, [{"ProviderName": "Microsoft-Windows-WHEA-Logger", "Id": 18, "Level": 2,
                                      "Message": "A fatal hardware error has occurred."}])
    assert corrected["signal:hardware"]["status"] == "WARNING"
    assert uncorrected["signal:hardware"]["status"] == "CRITICAL"


def test_a_database_service_that_crashed_is_critical_and_another_service_a_warning(tmp_path):
    other = _events(tmp_path, [{"ProviderName": "Service Control Manager", "Id": 7031, "Level": 2,
                                "Message": "The Print Spooler service terminated unexpectedly."}])
    sql = _events(tmp_path, [{"ProviderName": "Service Control Manager", "Id": 7034, "Level": 2,
                              "Message": "The SQL Server (MSSQLSERVER) service terminated unexpectedly."}])
    assert other["signal:service_crash"]["status"] == "WARNING"
    assert sql["signal:service_crash"]["status"] == "CRITICAL"


# --------------------------------------------------------------------------- #
# OS_SERVICE_STATUS: automatic services that are not running
# --------------------------------------------------------------------------- #
def _services(tmp_path: Path, stopped: list[dict], uptime: int) -> dict[str, dict]:
    return _run("005_os_service_status.ps1", OS_SERVICE_NAMES="",
                OS_SERVICES_FIXTURE=_fixture(tmp_path, "services.json", stopped), OS_UPTIME_SECONDS=str(uptime))


STOPPED = [
    {"Name": "SQLSERVERAGENT", "DisplayName": "SQL Server Agent (MSSQLSERVER)", "State": "Stopped"},
    {"Name": "sppsvc", "DisplayName": "Software Protection", "State": "Stopped", "Delayed": True},
    {"Name": "WpnService", "DisplayName": "Windows Push", "State": "Stopped", "Trigger": True},
    {"Name": "RemoteRegistry", "DisplayName": "Remote Registry", "State": "Stopped"},
]


def test_an_automatic_service_that_is_not_running_is_a_warning_once_the_host_is_up(tmp_path):
    rows = _services(tmp_path, STOPPED, uptime=86_400)

    auto = rows["auto_services"]
    assert (auto["metric_value"], auto["status"]) == ("1", "WARNING")
    # Delayed and trigger start stop by design; the ignore list is Zabbix's own.
    assert "SQLSERVERAGENT" in auto["message"]
    assert "sppsvc" not in auto["message"] and "WpnService" not in auto["message"]


def test_services_still_starting_after_a_boot_are_logged_not_raised(tmp_path):
    assert _services(tmp_path, STOPPED, uptime=120)["auto_services"]["status"] == "LOGGING"


def test_every_automatic_service_running_is_one_ok_row(tmp_path):
    assert _services(tmp_path, [], uptime=86_400)["auto_services"]["status"] == "OK"


# --------------------------------------------------------------------------- #
# OS_TIME_SYNC: when the clock last heard from its source
# --------------------------------------------------------------------------- #
def _w32tm(tmp_path: Path, last_sync: datetime, source: str = "dc01.example.local") -> dict[str, dict]:
    # w32tm writes the time in the host's culture; the script parses it in the same culture, so the
    # fixture is written in this machine's own format.
    culture = subprocess.run([POWERSHELL, "-NoProfile", "-Command",
                              f"[datetime]::ParseExact('{last_sync:%Y-%m-%d %H:%M:%S}', 'yyyy-MM-dd HH:mm:ss', $null)"
                              ".ToString()"], capture_output=True, text=True, timeout=60).stdout.strip()
    output = (f"Leap Indicator: 0(no warning)\nStratum: 4 (secondary reference - syncd by (S)NTP)\n"
              f"Last Successful Sync Time: {culture}\nSource: {source}\nPoll Interval: 10 (1024s)\n")
    return _run("008_os_time_sync.ps1", OS_W32TM_OUTPUT=_fixture(tmp_path, "w32tm.txt", output), OS_TIME_EVENTS="0")


def test_a_clock_synchronised_an_hour_ago_is_ok_and_carries_its_stratum(tmp_path):
    rows = _w32tm(tmp_path, datetime.now() - timedelta(hours=1))
    assert rows["last_sync_age"]["status"] == "OK"
    assert "stratum=4" in rows["time_sync"]["message"]


def test_a_clock_that_last_synchronised_two_days_ago_is_a_warning_though_its_source_is_set(tmp_path):
    rows = _w32tm(tmp_path, datetime.now() - timedelta(hours=48))
    assert rows["time_sync"]["status"] == "OK"
    assert rows["last_sync_age"]["status"] == "WARNING"


# --------------------------------------------------------------------------- #
# OS_MEMORY_USAGE and OS_MEMORY_PRESSURE: SQL Server's share and Windows' own signal
# --------------------------------------------------------------------------- #
def test_memory_used_on_a_sql_server_host_is_logged_and_on_any_other_host_graded(tmp_path):
    memory = _fixture(tmp_path, "memory.json", {"TotalVisibleMemorySize": 16 * 2**20, "FreePhysicalMemory": 2**19})
    sql = _run("002_os_memory_usage.ps1", OS_MEMORY_FIXTURE=memory, DBABRAIN_DB_TYPE="sqlserver")
    other = _run("002_os_memory_usage.ps1", OS_MEMORY_FIXTURE=memory, OS_SQLSERVR_RUNNING="0")

    assert sql["memory_usage"]["status"] == "LOGGING" and "sql_server_host=yes" in sql["memory_usage"]["message"]
    assert other["memory_usage"]["status"] == "CRITICAL"


def _pressure(tmp_path: Path, *, available_mb: int, ptes: int | None, signal: str) -> dict[str, dict]:
    def read(at):
        row = {"Frequency_PerfTime": 10_000_000, "Timestamp_PerfTime": at, "PagesInputPersec": 0,
               "PagesOutputPersec": 0, "CommittedBytes": 2**30, "CommitLimit": 8 * 2**30,
               "AvailableMBytes": available_mb, "PoolNonpagedBytes": 200 * 2**20, "PoolPagedBytes": 300 * 2**20}
        if ptes is not None:
            row["FreeSystemPageTableEntries"] = ptes
        return [row]
    return _run("021_os_memory_pressure.ps1", OS_PERF_BEFORE=_fixture(tmp_path, "b.json", read(0)),
                OS_PERF_AFTER=_fixture(tmp_path, "a.json", read(20_000_000)), OS_LOW_MEMORY_EVENTS="0",
                OS_LOW_MEMORY_SIGNAL=signal)


def test_windows_signalling_low_memory_is_critical_and_little_memory_left_a_warning(tmp_path):
    rows = _pressure(tmp_path, available_mb=100, ptes=100_000, signal="1")
    assert rows["low_memory"]["status"] == "CRITICAL"
    assert rows["available_mb"]["status"] == "WARNING"


def test_free_system_page_table_entries_running_out_is_a_warning(tmp_path):
    rows = _pressure(tmp_path, available_mb=4096, ptes=1000, signal="0")
    assert rows["free_system_ptes"]["status"] == "WARNING" and "pool_nonpaged_mb=200" in rows["free_system_ptes"]["message"]
    assert rows["low_memory"]["status"] == "OK" and rows["available_mb"]["status"] == "OK"


def test_a_host_whose_counters_have_no_page_table_entries_has_no_such_row(tmp_path):
    assert "free_system_ptes" not in _pressure(tmp_path, available_mb=4096, ptes=None, signal="0")


# --------------------------------------------------------------------------- #
# OS_CERTIFICATE_EXPIRY
# --------------------------------------------------------------------------- #
def _certs(tmp_path: Path, certs: list[dict], sql: dict[str, str]) -> dict[str, dict]:
    return _run("029_os_certificate_expiry.ps1", OS_CERT_FIXTURE=_fixture(tmp_path, "certs.json", certs),
                OS_SQL_CERT_FIXTURE=_fixture(tmp_path, "sql.json", sql))


def _cert(thumbprint: str, days: int, subject: str = "CN=db01.example.local", **extra) -> dict:
    return {"Thumbprint": thumbprint, "Subject": subject, "HasPrivateKey": True, "ServerAuth": True,
            "NotAfter": (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S"), **extra}


def test_the_certificate_sql_server_uses_is_critical_once_expired_and_a_warning_within_the_window(tmp_path):
    rows = _certs(tmp_path, [_cert("AAA", -3), _cert("BBB", 10, subject="CN=other")],
                  {"MSSQLSERVER": "aaa", "REPORTS": "BBB"})

    assert rows["sql:MSSQLSERVER"]["status"] == "CRITICAL"
    assert rows["sql:REPORTS"]["status"] == "WARNING"
    assert rows["cert:AAA"]["status"] == "WARNING" and "sql_server=MSSQLSERVER" in rows["cert:AAA"]["message"]


def test_an_old_certificate_already_renewed_is_logged_and_a_far_one_ok(tmp_path):
    rows = _certs(tmp_path, [_cert("OLD", 5), _cert("NEW", 400)], {})
    assert rows["cert:OLD"]["status"] == "LOGGING" and "renewed by NEW" in rows["cert:OLD"]["message"]
    assert rows["cert:NEW"]["status"] == "OK" and rows["cert:NEW"]["metric_unit"] == "days"


def test_sql_server_named_a_certificate_the_store_does_not_hold_is_a_warning(tmp_path):
    rows = _certs(tmp_path, [], {"MSSQLSERVER": "GONE"})
    assert (rows["sql:MSSQLSERVER"]["metric_value"], rows["sql:MSSQLSERVER"]["status"]) == ("not_in_store", "WARNING")


def test_a_certificate_without_a_private_key_or_server_use_is_not_listed(tmp_path):
    rows = _certs(tmp_path, [_cert("CA", 5, HasPrivateKey=False), _cert("SIGN", 5, ServerAuth=False)], {})
    assert list(rows) == ["certificates"] and rows["certificates"]["status"] == "OK"
