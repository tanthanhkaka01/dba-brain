"""A filesystem the kernel turned read-only, or a volume NTFS marked dirty, is found before the database is.

The operator, 2026-12-10: compare dbabrain with the well-known OS metrics and SRE practice and build
what is missing. ext4 and xfs answer an I/O or metadata error by turning the filesystem read-only
(Ubuntu mounts / errors=remount-ro): from then every write fails - the database's data files, its log -
while df shows free space and OS_DISK_USAGE stays green. "Is it mounted ro?" is the first line of every
Linux disk-failure runbook; ext4 also counts the errors it met. On Windows NTFS marks the volume dirty
on the same kind of error, and chkdsk runs at the next boot. OS_FILESYSTEM_HEALTH reads both.

The scripts run here against a fake /proc and /sys (bash) and a fake Win32_Volume read (PowerShell);
a lab Ubuntu, a Windows host of the estate and this PC ran them for real (2026-12-11).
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
LINUX = COLLECTORS / "linux" / "025_os_filesystem_health.sh"
WINDOWS = COLLECTORS / "windows" / "025_os_filesystem_health.ps1"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"
BASH = shutil.which("bash")
POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")

MOUNTS = (
    "/dev/mapper/vg-root / ext4 rw,relatime,errors=remount-ro 0 0\n"
    "/dev/sdb1 /var/lib/postgresql ext4 ro,relatime 0 0\n"
    "/dev/sdc1 /data xfs rw,noatime 0 0\n"
    "/dev/sdd1 /mnt/iso\\040copy ext4 ro 0 0\n"
    "/dev/sde1 /var/log ext4 rw 0 0\n"
    "/dev/sdc1 /data xfs rw,noatime 0 0\n"
    "tmpfs /run tmpfs rw,nosuid 0 0\n"
    "/dev/loop3 /snap/core/1 squashfs ro 0 0\n"
    "overlay /var/lib/docker/overlay2/x/merged overlay rw 0 0\n"
)


def _definition(path: Path = CATALOGUE) -> dict:
    return next(m for m in json.loads(path.read_text(encoding="utf-8"))["metrics"]
                if m["metric_code"] == "OS_FILESYSTEM_HEALTH")


def _linux(tmp_path: Path, mounts: str, errors: dict[str, int] | None = None, **env) -> dict[str, dict]:
    if not BASH:
        pytest.skip("needs bash")
    proc, sys_root = tmp_path / "proc", tmp_path / "sys"
    proc.mkdir()
    (proc / "mounts").write_bytes(mounts.encode("utf-8"))
    for device, count in (errors or {}).items():
        folder = sys_root / "fs" / "ext4" / device
        folder.mkdir(parents=True)
        (folder / "errors_count").write_text(f"{count}\n", encoding="utf-8")
        (folder / "first_error_time").write_text("1765400000\n", encoding="utf-8")
        (folder / "last_error_time").write_text("1765450000\n", encoding="utf-8")
    # An /etc with no fstab unless the test writes one: the machine running the tests has its own.
    etc = tmp_path / "etc"
    etc.mkdir(exist_ok=True)
    environment = {**os.environ, "OS_PROC_ROOT": proc.as_posix(), "OS_SYS_ROOT": sys_root.as_posix(),
                   "OS_ETC_ROOT": etc.as_posix(), **{k: str(v) for k, v in env.items()}}
    done = subprocess.run([BASH, LINUX.as_posix()], capture_output=True, text=True, timeout=60, env=environment)
    return {row["metric_item"]: row for row in json.loads(done.stdout)}


def _windows(tmp_path: Path, volumes: list[dict]) -> dict[str, dict]:
    if not POWERSHELL:
        pytest.skip("needs PowerShell")
    (tmp_path / "volumes.json").write_text(json.dumps(volumes), encoding="utf-8")
    done = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                           str(WINDOWS)], capture_output=True, text=True, timeout=120,
                          env={**os.environ, "OS_VOLUMES": str(tmp_path / "volumes.json")})
    return {row["metric_item"]: row for row in json.loads(done.stdout)}


def test_it_reads_linux_and_windows_hosts_and_each_file_exists():
    variants = {(v["platform"], v.get("method", "")): v["file"] for v in _definition()["variants"]}
    # A Windows 2003 host reached over WMI reads the dirty bit with its own VBScript (2.1.0).
    assert variants == {("linux", ""): "os/linux/025_os_filesystem_health.sh",
                        ("windows", ""): "os/windows/025_os_filesystem_health.ps1",
                        ("windows", "wmi"): "os/windows_wmi/025_os_filesystem_health.vbs"}
    assert LINUX.is_file() and WINDOWS.is_file()
    assert _definition(ROOT / "data" / "metric_definitions.example.json") == _definition()
    for copy in present_copies(ROOT / "data" / "metric_definitions.json"):
        assert _definition(copy) == _definition()


def test_a_block_filesystem_mounted_read_only_is_critical_and_one_meant_so_is_not(tmp_path):
    rows = _linux(tmp_path, MOUNTS, OS_RO_MOUNTS_EXPECTED="/mnt/iso copy")
    assert set(rows) == {"/", "/var/lib/postgresql", "/data", "/mnt/iso copy", "/var/log"}, \
        "block filesystems once each; tmpfs, a snap's squashfs and overlay are not disks"
    pg = rows["/var/lib/postgresql"]
    assert (pg["metric_value"], pg["metric_unit"], pg["status"]) == ("ro", "mode", "CRITICAL")
    assert "every write to it fails" in pg["message"] and "journalctl -k" in pg["message"]
    assert rows["/mnt/iso copy"]["status"] == "OK", "OS_RO_MOUNTS_EXPECTED names it; \\040 is a space"
    assert (rows["/"]["metric_value"], rows["/"]["status"]) == ("rw", "OK"), "errors=remount-ro is not ro"


def test_ext4_errors_on_a_writable_filesystem_are_a_warning_with_their_time(tmp_path):
    rows = _linux(tmp_path, MOUNTS, errors={"sde1": 3, "sdb1": 1})
    log = rows["/var/log"]
    assert log["status"] == "WARNING" and "errors_count=3" in log["message"]
    assert "first_error=2025-12-10T20:53:20Z" in log["message"]
    assert rows["/var/lib/postgresql"]["status"] == "CRITICAL", "read-only outranks its error count"


def test_a_container_with_no_block_filesystem_is_one_ok_row(tmp_path):
    rows = _linux(tmp_path, "overlay / overlay rw 0 0\nproc /proc proc rw 0 0\n")
    assert list(rows) == ["filesystems"] and rows["filesystems"]["status"] == "OK"


def test_a_dirty_ntfs_volume_is_a_warning_and_a_volume_without_a_letter_is_named_by_its_label(tmp_path):
    gb = 1024 ** 3
    rows = _windows(tmp_path, [
        {"DriveLetter": "C:", "Label": "OS", "FileSystem": "NTFS", "Capacity": 100 * gb, "FreeSpace": 40 * gb,
         "DirtyBitSet": False, "DeviceID": "\\\\?\\Volume{1}\\"},
        {"DriveLetter": "E:", "Label": "SQLDATA", "FileSystem": "NTFS", "Capacity": 500 * gb, "FreeSpace": 90 * gb,
         "DirtyBitSet": True, "DeviceID": "\\\\?\\Volume{2}\\"},
        {"DriveLetter": None, "Label": "Recovery", "FileSystem": "NTFS", "Capacity": gb, "FreeSpace": gb // 2,
         "DirtyBitSet": False, "DeviceID": "\\\\?\\Volume{3}\\"},
        {"DriveLetter": None, "Label": None, "FileSystem": None, "Capacity": 0, "FreeSpace": 0,
         "DirtyBitSet": False, "DeviceID": "\\\\?\\Volume{4}\\"}])
    assert set(rows) == {"C:", "E:", "Recovery"}, "a volume with no filesystem is not read"
    e = rows["E:"]
    assert (e["metric_value"], e["metric_unit"], e["status"]) == ("dirty", "state", "WARNING")
    assert "chkdsk runs at the next boot" in e["message"] and "free_gb=90" in e["message"]
    assert rows["C:"]["status"] == "OK"


def test_the_windows_script_runs_on_powershell_3_and_never_exits():
    text = WINDOWS.read_text(encoding="utf-8")
    assert "exit" not in text.lower().split()
    assert "Win32_Volume" in text and "-OperationTimeoutSec" in text and "Get-Volume" not in text, \
        "Win32_Volume answers on 2008 R2; the Storage module's Get-Volume does not"


def test_each_platform_gets_its_own_sentence_and_the_general_one_names_neither():
    policy = _definition()["report_policy"]
    assert "fsck" in policy["action_by_platform"]["linux"] and "chkdsk" in policy["action_by_platform"]["windows"]
    assert not any(word in policy["action"] for word in ("journalctl", "chkdsk", "Event Viewer"))
