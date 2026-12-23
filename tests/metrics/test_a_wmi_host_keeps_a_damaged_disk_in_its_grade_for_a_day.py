"""A Windows 2003 host reached over WMI keeps a bad block or a corrupt NTFS in its grade for a day.

A damaged medium does not heal (2.5.0.2). ACME-192-0-2-53 logged 492 disk 7 "has a bad block" in
a day and SQL Server could not read a backup on F: (OS error 23), while every hourly OS_EVENTLOG_CRITICAL
read OK: signals were read over the last hour only, and the storm was older. The PowerShell variant
now reads disk 7 and Ntfs 55 / 98 again over OS_EVENT_LASTING_WINDOW_SECONDS (86400) and one is CRITICAL
in every run while it is in that window; the VBScript run on a host with no PowerShell must grade the
same, or the oldest hosts are the ones whose disks fail unseen. Each test runs the shipped VBScript
under cscript against an OS_EVENT_FIXTURE file that stands for the System log's signals and an
OS_DISK_VOLUMES_FIXTURE that stands for the host's disks; the script still reads this PC's clock over WMI,
and its per-log count is pointed at a log that does not exist.

A storage event names the disk as Windows does (\\Device\\Harddisk2\\DR2), and the reader had to guess that
was F:; the row now names each such disk's lettered volumes, read from the host at run time.
"""

from __future__ import annotations

import json
import re
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "dbabrain" / "metrics" / "collectors" / "os" / "windows_wmi" / "012_os_eventlog_critical.vbs"
CSCRIPT = shutil.which("cscript")

pytestmark = pytest.mark.skipif(not CSCRIPT or sys.platform != "win32",
                                reason="the script is VBScript, run by cscript on Windows")

BAD_BLOCK = ("disk", 7, 1, "The device, \\Device\\Harddisk2\\DR2, has a bad block.")


def _events(tmp_path: Path, events: list[tuple], volumes: dict[str, list[str]] | None = None,
            **env: str) -> dict[str, dict]:
    """Each event is (age in seconds, source, event code, event type, message); volumes the host's
    lettered volumes by disk index (none listed when not given - never this PC's own disks)."""
    disks = tmp_path / "volumes.json"
    disks.write_text(json.dumps(volumes or {}), encoding="utf-8")
    fixture = tmp_path / "events.tsv"
    fixture.write_text("".join("\t".join(str(field) for field in event) + "\n" for event in events),
                       encoding="ascii")
    # The engine's facts come from the test alone, never from the shell that runs it.
    inherited = {k: v for k, v in os.environ.items() if not k.startswith(("DBABRAIN_DB_", "OS_"))}
    done = subprocess.run([CSCRIPT, "//nologo", "//E:vbscript", str(SCRIPT)], capture_output=True, text=True,
                          timeout=120, env={**inherited, "OS_EVENT_FIXTURE": str(fixture), "OS_DISK_VOLUMES_FIXTURE": str(disks),
                                            "OS_EVENTLOG_NAMES": "dbabrain_test_no_such_log", **env})
    return {row["metric_item"]: row for row in json.loads(done.stdout)}


def test_a_bad_block_logged_hours_ago_is_still_critical_and_names_the_newest(tmp_path):
    rows = _events(tmp_path, [(5 * 3600, *BAD_BLOCK),
                              (2 * 3600, "disk", 7, 1, "The device, \\Device\\Harddisk3\\DR3, has a bad block.")],
                   volumes={"2": ["F:"], "3": ["G:", "H:"]})
    row = rows["signal:storage"]

    assert (row["metric_value"], row["status"]) == ("2", "CRITICAL")
    assert row["message"].startswith("0 event(s) in the last 3600s. Lasting: 2 event(s) in the last 86400s, "
                                     "ids=disk/7 x2, newest_at=")
    # The newest is told, and every disk the events named, after it (several letters joined by " + ").
    assert ("Z The device; \\Device\\Harddisk3\\DR3; has a bad block. disks: Harddisk2 = F:; Harddisk3 = G: + H:"
            " - CRITICAL while one is in that window.") in row["message"]
    assert row["message"].endswith("- CRITICAL while one is in that window. Next: the disk holds bad blocks and a damaged "
                                   "medium does not heal - move the data off it (SQL Server: DBCC CHECKDB the databases "
                                   "on it) and have the disk replaced.")
    assert rows["signal:filesystem"]["status"] == "OK"


def test_bad_blocks_in_the_hour_and_before_it_are_counted_once_each_and_critical_from_one(tmp_path):
    row = _events(tmp_path, [(0, *BAD_BLOCK)] + [(7200, *BAD_BLOCK)] * 3)["signal:storage"]

    assert (row["metric_value"], row["status"]) == ("4", "CRITICAL")
    assert row["message"].startswith("1 event(s) in the last 3600s, critical_from=10, ids=disk/7 x1")
    assert " Lasting: 4 event(s) in the last 86400s, ids=disk/7 x4" in row["message"]


def test_a_bad_block_older_than_the_lasting_window_is_no_signal_until_the_window_is_widened(tmp_path):
    events = [(86400 + 600, *BAD_BLOCK)]
    row = _events(tmp_path, events)["signal:storage"]
    assert (row["metric_value"], row["status"]) == ("0", "OK")

    wider = _events(tmp_path, events, OS_EVENT_LASTING_WINDOW_SECONDS="100000")["signal:storage"]
    assert (wider["metric_value"], wider["status"]) == ("1", "CRITICAL")
    assert "Lasting: 1 event(s) in the last 100000s" in wider["message"]


def test_an_ntfs_structure_found_corrupt_hours_ago_is_critical_and_a_healthy_volume_is_not(tmp_path):
    corrupt = _events(tmp_path, [(3 * 3600, "Ntfs", 55, 1,
                                  "A corruption was discovered in the file system structure on volume F:.")])
    assert (corrupt["signal:filesystem"]["metric_value"], corrupt["signal:filesystem"]["status"]) == ("1", "CRITICAL")
    assert "until chkdsk repairs it" in corrupt["signal:filesystem"]["message"]
    assert corrupt["signal:storage"]["status"] == "OK"

    # Ntfs 98 is also written at Information level as "the volume is healthy": no signal at any age.
    healthy = _events(tmp_path, [(3 * 3600, "Microsoft-Windows-Ntfs", 98, 3, "Volume C: is healthy."),
                                 (60, "Microsoft-Windows-Ntfs", 98, 3, "Volume C: is healthy.")])
    assert (healthy["signal:filesystem"]["metric_value"], healthy["signal:filesystem"]["status"]) == ("0", "OK")


def test_a_storport_reset_hours_ago_is_told_only_in_its_hour(tmp_path):
    # A path that timed out may have recovered; only what cannot heal is held for the day.
    row = _events(tmp_path, [(3 * 3600, "storport", 129, 2, "Reset to device \\Device\\RaidPort0 was issued.")])
    assert (row["signal:storage"]["metric_value"], row["signal:storage"]["status"]) == ("0", "OK")


def test_the_disks_are_named_once_after_the_hours_excerpt_when_the_hour_has_one(tmp_path):
    row = _events(tmp_path, [(0, *BAD_BLOCK), (7200, "disk", 7, 1, "The device, \\Device\\Harddisk3\\DR3, has a bad block.")],
                  volumes={"2": ["F:"], "3": []})["signal:storage"]

    assert ("newest=The device; \\Device\\Harddisk2\\DR2; has a bad block. disks: Harddisk2 = F:; "
            "Harddisk3 = no lettered volume. Next: the storage path") in row["message"]
    assert row["message"].count(" disks: ") == 1


def test_a_disk_the_host_does_not_list_is_said_to_be_gone(tmp_path):
    row = _events(tmp_path, [(5 * 3600, *BAD_BLOCK)], volumes={"0": ["C:"]})["signal:storage"]
    assert " disks: Harddisk2 = not on this host now - CRITICAL while" in row["message"]


def test_disks_that_cannot_be_read_are_said_to_be_not_read_never_left_out(tmp_path):
    row = _events(tmp_path, [(5 * 3600, *BAD_BLOCK)],
                  OS_DISK_VOLUMES_FIXTURE=str(tmp_path / "no_such_folder" / "volumes.json"))["signal:storage"]
    message = row["message"]
    assert " disks: not read - Error " in message and " - CRITICAL while" in message
    # The message is comma-separated key=value pairs: the disks part holds no comma.
    assert "," not in message[message.index(" disks: "):message.index(" - CRITICAL while")]


def test_a_storage_event_naming_no_disk_names_no_disks(tmp_path):
    row = _events(tmp_path, [(0, "storport", 129, 2, "Reset to device, \\Device\\RaidPort0, was issued.")])
    assert row["signal:storage"]["status"] == "WARNING" and " disks:" not in row["signal:storage"]["message"]


def test_a_capped_lasting_read_says_how_far_back_it_goes(tmp_path):
    events = [(hours * 3600, *BAD_BLOCK) for hours in (2, 3, 5)]
    message = _events(tmp_path, events, OS_EVENTLOG_MAX_EVENTS="2")["signal:storage"]["message"]

    assert re.search(r"\(at least: the newest 2 read, back to \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\) in the last", message)


# A program that is no service can crash all day unseen (2.7.0.35). Windows 2003 writes five insertion strings - the
# program, its version, the module, its version, the fault's address - and later Windows nine or more, code at 6.
def test_ten_crashes_of_a_program_are_critical_and_named_in_both_layouts_windows_writes(tmp_path):
    old = (0, "Application Error", 1000, 1, "Faulting application", "app.exe|1.0|ntdll.dll|5.2|0001888f")
    new = (0, "Application Error", 1000, 1, "Faulting application",
           "new.exe|1.0|69e94f6e|ucrtbase.dll|10.0|eb78ec60|c0000409|7caee|240c")
    rows = _events(tmp_path, [old] * 9 + [new])

    assert (rows["signal:app_crash"]["metric_value"], rows["signal:app_crash"]["status"]) == ("10", "CRITICAL")
    assert ("crashed=app.exe in ntdll.dll at 0001888f x9; new.exe in ucrtbase.dll c0000409 x1, newest="
            in rows["signal:app_crash"]["message"])
    assert rows["signal:service_crash"]["status"] == "OK"


def test_one_crash_is_a_warning_and_one_older_than_the_hour_is_not_told(tmp_path):
    crash = ("Application Error", 1000, 1, "Faulting application", "app.exe|1.0|ntdll.dll|5.2|0001888f")

    one = _events(tmp_path, [(0, *crash)])["signal:app_crash"]
    assert (one["metric_value"], one["status"]) == ("1", "WARNING")
    old = _events(tmp_path, [(7200, *crash)])["signal:app_crash"]
    assert (old["metric_value"], old["status"]) == ("0", "OK") and "Application log" in old["message"]
