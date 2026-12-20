"""Which metric is on which health tile is ``reports_config.json`` ``health_areas``, and a tile names all that is not OK.

A server's data disk was logging bad blocks. The finding was on the page - as *500 events* under **Disk latency**, because
a table in the code put it there, and seventh of ten criticals, because the list ranked a metric with many items above one
with a single item. On the disk's own tile it would have been hidden again by a C: drive that is 96 % full: a tile shows one
value and said *(+3 more not OK)* of the rest. The operator, 2026-12-19: *move the table out of the code; there is already a
disk card, put it there; no hard-coded order - critical before warning, then alphabetical is fine*.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from dbabrain.lib import health_areas
from dbabrain.lib.health_model import group_findings
from dbabrain.reports import page_texts
from dbabrain.reports import server_health as H
from dbabrain.reports.server_series import OS_DISK_ACTIVITY_ITEMS, OS_DISK_NOT_A_VOLUME_ITEMS

NOW = 1_797_000_000
BAD_BLOCK = "Lasting: 500 event(s) in the last 604800s has a bad block. disks: Harddisk2 = F: - CRITICAL while one is in that window"
SHIPPED = json.loads(page_texts.SHIPPED_REPORTS_CONFIG.read_text(encoding="utf-8"))


def _series(code, item, value, *, status="OK", unit="", message=""):
    return {"code": code, "label": H.metric_label(code), "item": item, "unit": unit, "last": value, "numeric": True,
            "lastText": str(value), "status": status, "lastAt": NOW, "message": message, "points": []}


def _tile(key, series, db_type="sqlserver", **kwargs):
    return next(area for area in H.build_areas(series, db_type=db_type, **kwargs) if area["key"] == key)


FULL_C = _series("OS_DISK_USAGE", "C:", 96.2, status="CRITICAL", unit="percent")
F_ROOM = _series("OS_DISK_USAGE", "F:", 14.0, unit="percent")
SIGNAL = _series("OS_EVENTLOG_CRITICAL", "signal:storage", 500, status="CRITICAL", unit="events", message=BAD_BLOCK)
CALM = _series("SQLSERVER_DATA_FILE_READ_LATENCY_INTERVAL", "SALES:ROWS", 3.0, unit="ms")


# --------------------------------------------------------------------------- #
# The disk's tile
# --------------------------------------------------------------------------- #
def test_a_failing_disk_is_read_on_the_disk_tile_beside_a_full_volume():
    tile = _tile("disk_space", [FULL_C, F_ROOM, SIGNAL])

    assert (tile["status"], tile["value"]) == ("CRITICAL", "96.2%")
    [line] = tile["notOk"]
    assert (line["severity"], line["item"], line["value"]) == ("CRITICAL", "signal:storage", "500 events")
    assert "bad block" in line["message"] and "Harddisk2 = F:" in line["message"]


def test_a_failing_disk_is_the_disk_tile_when_every_volume_has_room_and_its_finding_is_read_whole():
    tile = _tile("disk_space", [F_ROOM, SIGNAL])

    assert (tile["status"], tile["sourceItem"]) == ("CRITICAL", "signal:storage")
    assert [line["message"] for line in tile["notOk"]] == [BAD_BLOCK]


def test_the_latency_tile_no_longer_takes_the_storage_signal():
    assert _tile("disk_latency", [CALM, SIGNAL])["status"] == "OK"
    assert _tile("disk_latency", [SIGNAL])["value"] == "not collected"


def test_a_calm_or_late_storage_signal_says_nothing_on_the_disk_tile():
    calm = _series("OS_EVENTLOG_CRITICAL", "signal:storage", 0, unit="events")
    freshness = {"metrics": [{"code": "OS_EVENTLOG_CRITICAL", "state": "LATE"}, {"code": "OS_DISK_USAGE", "state": "OK"}]}

    tile = _tile("disk_space", [F_ROOM, calm], freshness=freshness)

    assert (tile["status"], tile["value"], tile["notOk"], tile["stale"]) == ("OK", "14%", [], False)
    assert _tile("disk_space", [calm])["value"] == "not collected"


def test_what_else_is_not_ok_is_one_line_a_metric_critical_first_then_by_name():
    series = [_series("INSTANCE_STATUS", "up", 0, status="CRITICAL"),
              _series("DATABASE_SUSPECT_PAGES", "a", 1, status="WARNING"),
              _series("DATABASE_STATUS", "b", 1, status="CRITICAL"), _series("DATABASE_STATUS", "c", 1, status="WARNING")]

    tile = _tile("availability", series)

    assert tile["sourceCode"] == "INSTANCE_STATUS"
    assert [(line["severity"], line["item"], line["more"]) for line in tile["notOk"]] == [
        ("CRITICAL", "b", 1), ("WARNING", "a", 0)]


# --------------------------------------------------------------------------- #
# The problem list
# --------------------------------------------------------------------------- #
def test_a_metric_with_many_items_is_not_ranked_above_one_with_a_single_item():
    def finding(label, severity, item="x"):
        return {"code": label, "label": label, "item": item, "value": "1", "severity": severity}

    groups = group_findings([finding("Zeta", "CRITICAL", "1"), finding("Zeta", "CRITICAL", "2"),
                             finding("alpha", "CRITICAL"), finding("Aaa", "WARNING")], now=NOW)

    assert [group["label"] for group in groups] == ["alpha", "Zeta", "Aaa"]


# --------------------------------------------------------------------------- #
# The table is the node's file
# --------------------------------------------------------------------------- #
def test_a_metric_moved_in_the_file_moves_on_the_page(tmp_path, monkeypatch):
    document = copy.deepcopy(SHIPPED)
    areas = {area["key"]: area for area in document["health_areas"]}
    areas["disk_latency"]["selectors"].append(areas["disk_space"]["selectors"].pop())
    path = tmp_path / "reports_config.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    monkeypatch.setattr(page_texts, "REPORTS_CONFIG", path)

    assert _tile("disk_latency", [CALM, SIGNAL])["status"] == "CRITICAL"
    assert _tile("disk_space", [F_ROOM, SIGNAL])["status"] == "OK"


def _page_of(tmp_path, monkeypatch, document, series):
    path = tmp_path / "reports_config.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    monkeypatch.setattr(page_texts, "REPORTS_CONFIG", path)
    monkeypatch.setattr(page_texts, "_PAGE_TEXTS", None)
    return H.build_areas(series, db_type="sqlserver")


def test_a_card_is_added_changed_and_removed_in_the_file_alone(tmp_path, monkeypatch):
    document = copy.deepcopy(SHIPPED)
    texts = document["page_texts"]["areas"]
    document["health_areas"] = [area for area in document["health_areas"] if area["key"] != "tempdb"]
    document["health_areas"].insert(0, {"key": "my_disks", "figures": "volumes", "selectors": [{"code": "OS_DISK_USAGE", "items": ["C:"]}]})
    texts["my_disks"] = {"label": "System drive", "threshold": "mine", "note": "why it matters"}
    texts["cpu"] = {**texts["cpu"], "label": "Processor"}
    room = {**FULL_C, "message": "used_gb=199, total_gb=207, free_gb=8"}

    areas = _page_of(tmp_path, monkeypatch, document, [room])

    keys = [area["key"] for area in areas]
    assert keys[0] == "my_disks" and "tempdb" not in keys and len(keys) == 13
    assert (areas[0]["label"], areas[0]["threshold"], areas[0]["note"]) == ("System drive", "mine", "why it matters")
    assert areas[0]["status"] == "CRITICAL" and areas[0]["capacity"] == _tile("disk_space", [room])["capacity"] != ""
    assert next(area for area in areas if area["key"] == "cpu")["label"] == "Processor"


def test_a_card_added_without_its_texts_is_called_by_its_key(tmp_path, monkeypatch):
    document = copy.deepcopy(SHIPPED)
    document["health_areas"] = [{"key": "failed_logins", "selectors": [{"code": "SECURITY_FAILED_LOGINS"}]}]

    [card] = _page_of(tmp_path, monkeypatch, document, [])

    assert (card["label"], card["value"]) == ("Failed logins", "not collected")
    assert "SECURITY_FAILED_LOGINS" in card["detail"]


def test_the_code_knows_no_card_by_its_key():
    source = Path(H.__file__).read_text(encoding="utf-8")
    assert 'spec["key"] ==' not in source and 'spec["key"] !=' not in source


def test_a_file_that_states_no_table_is_refused_naming_the_step_that_writes_it():
    with pytest.raises(ValueError, match="states no health_areas.*upgrade-config"):
        health_areas.stated_health_areas({"reports": []})


@pytest.mark.parametrize("area, said", [
    ({"key": "a", "selectors": [{"code": "X", "item": ["b"]}]}, r"selectors\[0\]\.item is not a field"),
    ({"key": "a", "selectors": [{"items": ["b"]}]}, r"selectors\[0\] states no code"),
    ({"key": "a", "selectors": [{"code": "X", "items": "b"}]}, r"items must be a list of texts"),
    ({"key": "a", "selectors": [{"code": "X", "units": "bytes"}]}, r"units must be one of: percent"),
    ({"key": "a", "selectors": [{"code": "X", "only_not_ok": "yes"}]}, r"only_not_ok must be true or false"),
    ({"key": "a", "figures": "disk", "selectors": [{"code": "X"}]}, r"figures must be one of: cpu, memory, volumes, window"),
    ({"key": "a", "selectors": []}, "must state either selectors or a policy"),
    ({"key": "a", "policy": "backup", "selectors": [{"code": "X"}]}, "must state either selectors or a policy"),
    ({"key": "a"}, "selectors must be a list"),
    ({"selectors": [{"code": "X"}]}, "states no key"),
    ("a", "is not an object"),
])
def test_a_wrong_field_is_refused_by_name_and_never_skipped(area, said):
    with pytest.raises(ValueError, match=said):
        health_areas.stated_health_areas({"health_areas": [area]})


def test_an_area_stated_twice_or_an_empty_table_is_refused():
    area = {"key": "a", "selectors": [{"code": "X"}]}
    with pytest.raises(ValueError, match="stated twice"):
        health_areas.stated_health_areas({"health_areas": [area, dict(area)]})
    with pytest.raises(ValueError, match="at least one area"):
        health_areas.stated_health_areas({"health_areas": []})


def test_upgrade_config_writes_the_table_only_where_the_file_states_none():
    node = {"reports": []}

    assert [change["where"] for change in health_areas.state_health_areas(node, SHIPPED)] == ["health_areas"]
    assert node["health_areas"] == SHIPPED["health_areas"]
    mine = {"health_areas": [{"key": "mine", "selectors": [{"code": "X"}]}]}
    assert health_areas.state_health_areas(mine, SHIPPED) == [] and len(mine["health_areas"]) == 1


def test_the_shipped_table_names_metrics_that_exist_and_the_rows_that_are_not_volumes():
    known = {entry["code"] for entry in H.metric_catalog()}
    areas = {area["key"]: area for area in health_areas.stated_health_areas(SHIPPED)}

    assert not {s["code"] for area in areas.values() for s in area["selectors"]} - known
    # The same two lists the Volumes section and the fleet page leave out of their drives.
    assert areas["disk_space"]["selectors"][0]["exclude"] == list(OS_DISK_NOT_A_VOLUME_ITEMS)
    assert areas["storage_activity"]["selectors"][0]["items"] == list(OS_DISK_ACTIVITY_ITEMS)
