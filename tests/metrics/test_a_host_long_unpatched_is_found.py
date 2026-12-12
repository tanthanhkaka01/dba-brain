"""A host that has not taken an update for weeks is found, by its age rather than by what waits.

The operator, 2026-12-10: compare dbabrain with the well-known OS metrics and SRE practice and build
what is missing. Patch currency is on every SRE and audit list; dbabrain read the OS's name and a
pending reboot, never how old the host's patches are. OS_PATCH_AGE grades the days since the last
update was installed - WARNING at 45, CRITICAL at 90, both from collector_env - and reports what waits
on Debian / Ubuntu without grading it: updates are published every day, so a graded count would be
WARNING on every host for ever.

Its first runs (2026-12-11): a Windows Server 2019 of the estate at build 17763.3532 - October 2022's
update, 1507 days; this PC 50 days behind once Defender's daily definitions and Store apps were left
out of Windows Update's history (counted, every host read 0 days).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import present_copies

ROOT = Path(__file__).resolve().parents[2]
COLLECTORS = ROOT / "dbabrain" / "metrics" / "collectors" / "os"
LINUX = COLLECTORS / "linux" / "026_os_patch_age.sh"
WINDOWS = COLLECTORS / "windows" / "026_os_patch_age.ps1"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"
BASH = shutil.which("bash")
POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")
NOW = 1_765_450_000          # 2025-12-11T10:46:40Z
DAY = 86_400


def _definition(path: Path = CATALOGUE) -> dict:
    return next(m for m in json.loads(path.read_text(encoding="utf-8"))["metrics"] if m["metric_code"] == "OS_PATCH_AGE")


def _linux(tmp_path: Path, *, newest_days_ago: int, apt_check: str | None = "95;2", **env) -> dict[str, dict]:
    if not BASH:
        pytest.skip("needs bash")
    info, lists = tmp_path / "info", tmp_path / "lists"
    info.mkdir()
    lists.mkdir()
    for name, days in (("openssl.list", newest_days_ago), ("bash.list", newest_days_ago + 30)):
        (info / name).write_text("/usr/bin/x\n", encoding="utf-8")
        os.utime(info / name, (NOW - days * DAY, NOW - days * DAY))
    (lists / "archive_dists_noble_InRelease").write_text("x", encoding="utf-8")
    os.utime(lists / "archive_dists_noble_InRelease", (NOW - 2 * DAY, NOW - 2 * DAY))
    environment = {**os.environ, "OS_NOW_EPOCH": str(NOW), "OS_DPKG_INFO": info.as_posix(),
                   "OS_APT_LISTS": lists.as_posix(), **{k: str(v) for k, v in env.items()}}
    if apt_check is not None:
        fake = tmp_path / "apt-check"
        fake.write_bytes(f"#!/bin/bash\necho '{apt_check}' >&2\n".encode("utf-8"))
        fake.chmod(0o755)
        environment["OS_APT_CHECK"] = fake.as_posix()
    else:
        environment["OS_APT_CHECK"] = (tmp_path / "absent").as_posix()
    done = subprocess.run([BASH, LINUX.as_posix()], capture_output=True, text=True, timeout=60, env=environment)
    return {row["metric_item"]: row for row in json.loads(done.stdout)}


def _windows(tmp_path: Path, history: list[dict], now: str = "2026-12-11T00:00:00Z", **env) -> dict[str, dict]:
    if not POWERSHELL:
        pytest.skip("needs PowerShell")
    (tmp_path / "history.json").write_text(json.dumps(history), encoding="utf-8")
    environment = {**os.environ, "OS_PATCH_HISTORY": str(tmp_path / "history.json"), "OS_NOW": now,
                   **{k: str(v) for k, v in env.items()}}
    done = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                           str(WINDOWS)], capture_output=True, text=True, timeout=120, env=environment)
    return {row["metric_item"]: row for row in json.loads(done.stdout)}


def _entry(date: str, title: str, client: str = "MoUpdateOrchestrator", result: int = 2) -> dict:
    return {"Date": date, "Title": title, "ClientApplicationID": client, "ResultCode": result, "Operation": 1}


def test_it_reads_linux_and_windows_hosts_and_each_file_exists():
    variants = {v["platform"]: v["file"] for v in _definition()["variants"]}
    assert variants == {"linux": "os/linux/026_os_patch_age.sh", "windows": "os/windows/026_os_patch_age.ps1"}
    assert LINUX.is_file() and WINDOWS.is_file()
    assert _definition(ROOT / "data" / "metric_definitions.example.json") == _definition()
    for copy in present_copies(ROOT / "data" / "metric_definitions.json"):
        assert _definition(copy) == _definition()


@pytest.mark.parametrize(("days", "status"), [(10, "OK"), (45, "WARNING"), (90, "CRITICAL")])
def test_the_days_since_the_newest_package_are_graded_at_45_and_90(tmp_path, days, status):
    rows = _linux(tmp_path, newest_days_ago=days)
    patch = rows["last_patch"]
    assert (patch["metric_value"], patch["metric_unit"], patch["status"]) == (str(days), "days", status)
    assert "source=dpkg" in patch["message"], "the newest package list, not the oldest"


def test_the_limits_are_the_targets_own(tmp_path):
    rows = _linux(tmp_path, newest_days_ago=20, OS_PATCH_WARN_DAYS=14, OS_PATCH_CRITICAL_DAYS=30)
    assert rows["last_patch"]["status"] == "WARNING" and "warn_at_days=14" in rows["last_patch"]["message"]


def test_what_waits_is_reported_with_the_age_of_the_package_lists_and_never_graded(tmp_path):
    rows = _linux(tmp_path, newest_days_ago=3)
    waiting = rows["pending_updates"]
    assert (waiting["metric_value"], waiting["status"]) == ("2", "OK")
    assert "security=2, all=95, read_by=apt-check" in waiting["message"]
    assert "(2 days old)" in waiting["message"]


def test_windows_leaves_defender_definitions_and_store_apps_out_of_the_patch_history(tmp_path):
    rows = _windows(tmp_path, [
        _entry("2026-12-10T00:45:00Z", "Security Intelligence Update for Microsoft Defender Antivirus - KB2267602",
               client="Windows Defender"),
        _entry("2026-12-05T13:02:00Z", "9NRZT3Q9R3DL-Microsoft.WindowsAppRuntime.2",
               client="Acquisition;setup-StartProductInstallWithOptionsAsync"),
        _entry("2026-11-20T03:00:00Z", "2026-11 Cumulative Update (KB5130000)", result=4),
        _entry("2026-10-21T03:11:58Z", "2026-10 Security Update (KB5127648)"),
    ])
    patch = rows["last_patch"]
    assert (patch["metric_value"], patch["status"]) == ("50", "WARNING")
    assert "KB5127648" in patch["message"], "a failed install (result 4) is not a patch"
    assert "source=Windows Update history" in patch["message"]


def test_a_windows_host_with_no_patch_recorded_says_it_cannot_be_dated(tmp_path):
    rows = _windows(tmp_path, [_entry("2026-12-10T00:45:00Z", "Security Intelligence Update", client="Windows Defender")])
    assert rows["last_patch"]["status"] == "UNKNOWN"


def test_the_windows_script_never_exits_and_does_not_search_for_updates():
    text = WINDOWS.read_text(encoding="utf-8")
    assert "exit" not in text.lower().split()
    assert "QueryHistory" in text and ".Search(" not in text, "the search fails over WinRM and takes minutes"
