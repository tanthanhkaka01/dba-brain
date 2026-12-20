"""A volume whose disk is failing is never drawn as a healthy 14 %.

2.5.0.6 (the operator, 2026-12-19: *why do these two reports not show that this server's disk F has bad sectors? this is
clearly a very serious error*). The host's System log held hundreds of *has a bad block* a day on the disk F: lies on
and the collector named the volume, while the Volumes table and the fleet page's Disks cell graded a volume by how full
it is and nothing else: F: 14.0 %, green, last in the list. Both pages now read the collector's own storage row, through
one reader (``server_series.failing_disk``).
"""

from __future__ import annotations

import pytest

from dbabrain.reports.inventory_health import build_os_health
from dbabrain.reports.inventory_report import TEMPLATE_HTML as INVENTORY_PAGE
from dbabrain.reports.inventory_report import _build_disks, _disk_text
from dbabrain.reports.server_report import TEMPLATE_HTML as SERVER_PAGE
from dbabrain.reports.server_sections import VOLUME_SECTION_CODES, build_volumes
from dbabrain.reports.server_series import failing_disk

AT = "2026-12-19T01:02:20Z"
#: What each collector prints: Windows with the storm older than the hour, Windows inside it, Linux.
OLDER = ("0 event(s) in the last 3600s. Lasting: 68 event(s) in the last 86400s, ids=Disk/7 x68, newest_at="
         "2026-12-19T00:05:32Z The device; \\Device\\Harddisk2\\DR2; has a bad block. disks: Harddisk2 = F: - CRITICAL "
         "while one is in that window. Next: the disk holds bad blocks and a damaged medium does not heal.")
INSIDE = ("12 event(s) in the last 3600s, critical_from=10, ids=Disk/7 x12, newest=The device has a bad block. disks: "
          "Harddisk2 = F:; Harddisk3 = G: + H:. Next: the storage path is timing out or failing.")
LINUX = ("3 kernel line(s) in the last 3600s, critical_from=10, newest: blk_update_request: I/O error, dev sdb disks: "
         "sdb = /data + /backup. Read the disk path.")


def _signal(message, status="CRITICAL"):
    return {"metric_code": "OS_EVENTLOG_CRITICAL", "metric_item": "signal:storage", "metric_value": "68",
            "metric_unit": "events", "status": status, "message": message, "collected_at": AT}


def _volume(name, used, status="OK"):
    return {"metric_code": "OS_DISK_USAGE", "metric_item": name, "metric_value": str(used), "metric_unit": "percent",
            "status": status, "collected_at": AT,
            "message": f"{name} usage is {used} percent. total_gb=100, used_gb={used}, free_gb={100 - used}, "
                       f"free_percent={100 - used}, filesystem=NTFS, label="}


ROWS = [_volume("C:", 96, "CRITICAL"), _volume("F:", 14)]


@pytest.mark.parametrize("message, volumes", [
    (OLDER, {"F:": "Harddisk2"}),
    (INSIDE, {"F:": "Harddisk2", "G:": "Harddisk3", "H:": "Harddisk3"}),
    (LINUX, {"/data": "sdb", "/backup": "sdb"}),
    ("12 event(s). newest=x disks: not read - Access denied. Next: read it.", {}),
], ids=["older than the hour", "inside the hour", "linux", "not read"])
def test_the_volumes_are_those_the_collector_read_from_the_host(message, volumes):
    assert failing_disk(_signal(message))["volumes"] == volumes


def test_an_emptier_volume_on_a_failing_disk_is_critical_and_first():
    built = build_volumes([*ROWS, _signal(OLDER)])
    first, second = built["volumes"]

    assert (first["name"], first["status"], first["spaceStatus"], first["failingDisk"]) == (
        "F:", "CRITICAL", "OK", "Harddisk2")
    assert (second["name"], second["failingDisk"]) == ("C:", "")
    summary = built["summary"]
    assert (summary["critical"], summary["failing"], summary["fullest"]) == (2, ["F:"], "C:")
    assert "has a bad block" in summary["disk"]["said"] and summary["disk"]["at"] == AT


def test_a_failing_disk_whose_volume_was_not_read_is_still_said():
    summary = build_volumes([*ROWS, _signal("1 event(s). disks: not read - Access denied. Next: read it.")])["summary"]

    assert summary["failing"] == [] and summary["disk"]["status"] == "CRITICAL"


def test_an_ok_signal_changes_nothing():
    built = build_volumes([*ROWS, _signal("No storage signal in the System log over the last 3600s.", "OK")])

    assert [v["name"] for v in built["volumes"]] == ["C:", "F:"] and built["summary"]["disk"] is None


def test_the_section_is_given_the_storage_signal():
    assert "OS_EVENTLOG_CRITICAL" in VOLUME_SECTION_CODES


def test_the_fleet_page_grades_the_volume_by_its_disk_and_keeps_its_room():
    health = build_os_health({(row["metric_code"], row["metric_item"]): row for row in [*ROWS, _signal(OLDER)]})
    disks = {disk["m"]: disk for disk in _build_disks({"os_health": health})}

    assert (disks["F:"]["sev"], disks["F:"]["room"]) == ("crit", "ok")
    assert _disk_text(disks["F:"]).endswith("— disk failing · Harddisk2")
    assert "failing" not in disks["C:"]


def test_both_pages_draw_it():
    server, fleet = SERVER_PAGE.read_text(encoding="utf-8"), INVENTORY_PAGE.read_text(encoding="utf-8")

    assert "r.failingDisk?" in server and "${esc(s.disk.said)}" in server
    assert "${failingDisk(s)}${lowestDisk(s)}" in fleet and 'd.failing ? " — " + d.failing' in fleet
