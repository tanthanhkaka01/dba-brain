"""A PostgreSQL promotion, a new timeline, another cluster at the address, a setting changed: each is an event (2.1.0).

POSTGRES_IDENTITY_ROLE has read primary or standby every five minutes since 0.x, and nothing held one read to
the one before: a failover that worked read OK on both sides of it, and a cluster re-created at the same
address read like the old one. SQL_CONFIGURATION reads every setting off its default and nothing said when
one changed. The audit of 2026-12-11 (PostgreSQL gaps 8 and 10) asked for both - a promotion or a demotion
is an incident even when it worked, and a configuration change nobody announced is an event.

Since 2.1.0 the identity read carries the timeline (``pg_control_checkpoint``) and the cluster's
``system_identifier`` (``pg_control_system``) beside the role, and two ``store`` metrics hold each read to
the one before through the inventory change file (``store/inventory_change.py``, the rules of 1.324): the
first read is the baseline; a change is reported at the level the catalog states; a row that only appears
(the upgrade that adds the timeline row) is not a change; a section the login may not read is skipped,
never "changed to n/a"; the settings' summary row is not itself a setting; a newest read that is not this
pass's is not compared again.
"""
from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

from dbabrain.lib.interval_rates import message_fields

REPO = Path(__file__).resolve().parents[2]
CATALOG = REPO / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"
PG = REPO / "dbabrain" / "metrics" / "collectors" / "postgresql"
_spec = importlib.util.spec_from_file_location(
    "inventory_change", REPO / "dbabrain" / "metrics" / "collectors" / "store" / "inventory_change.py")
inventory_change = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(inventory_change)

T1, T2 = "2026-12-11T08:00:00Z", "2026-12-11T08:05:00Z"


def _env(code: str) -> dict[str, str]:
    metric = next(item for item in json.loads(CATALOG.read_text(encoding="utf-8"))["metrics"]
                  if item["metric_code"] == code)
    return {name: str(value) for name, value in metric["collector_env"].items()}


def _read(at: str, source: str, rows: list[tuple[str, str, str | None]], first_id: int) -> dict:
    return {"collected_at": at, "items": {
        item: {"result_id": first_id + offset, "metric_code": source, "metric_value": value, "metric_unit": unit}
        for offset, (item, value, unit) in enumerate(rows)}}


def _handover(source: str, *reads: dict, as_of: str = T2) -> dict:
    return {"state": "ok", "metric_code": source, "target": "same", "as_of": as_of, "reads": list(reads)}


def _identity(at, role="primary", timeline="1", system="7301", first_id=1, unreadable=()):
    rows = [("role", role, None)]
    for item, value in (("timeline", timeline), ("system_identifier", system)):
        if value is None:
            continue
        rows.append((item, "n/a", "unreadable") if item in unreadable else (item, value, None))
    return _read(at, "POSTGRES_IDENTITY_ROLE", rows, first_id)


def _changes(rows):
    return [(row["metric_item"], row["status"]) for row in rows if row["metric_unit"] == "change"]


# --------------------------------------------------------------------------- the identity read
def test_the_identity_read_carries_timeline_and_system_identifier_only_where_the_login_may_read_them():
    text = (PG / "051_postgresql_identity_role.sql").read_text(encoding="utf-8")
    for function, item in (("pg_control_checkpoint()", "timeline"), ("pg_control_system()", "system_identifier")):
        assert f"SELECT '{item}'," in text
        assert text.count(f"has_function_privilege('{function}', 'EXECUTE')") == 3, function
    assert "ELSE 'unreadable' END" in text


def test_a_promotion_is_a_critical_change_naming_both_reads_and_their_rows():
    env = _env("POSTGRES_IDENTITY_CHANGE")
    rows = inventory_change.evaluate(_handover("POSTGRES_IDENTITY_ROLE", _identity(T2, role="primary", timeline="2", first_id=4),
                                               _identity(T1, role="standby", timeline="1")), env)
    assert _changes(rows) == [("change:changed:role", "CRITICAL"), ("change:changed:timeline", "CRITICAL")]
    role = next(row for row in rows if row["metric_item"] == "change:changed:role")
    assert "standby -> primary" in role["message"]
    fields = message_fields(role["message"])
    assert fields["source_metric"] == "POSTGRES_IDENTITY_ROLE" and fields["source_ids"] == "1|4"


def test_another_cluster_at_the_address_is_a_critical_change():
    env = _env("POSTGRES_IDENTITY_CHANGE")
    rows = inventory_change.evaluate(_handover("POSTGRES_IDENTITY_ROLE", _identity(T2, system="9999", first_id=4),
                                               _identity(T1)), env)
    assert _changes(rows) == [("change:changed:system_identifier", "CRITICAL")]


def test_the_upgrade_that_adds_the_timeline_row_is_not_a_change():
    env = _env("POSTGRES_IDENTITY_CHANGE")
    rows = inventory_change.evaluate(_handover("POSTGRES_IDENTITY_ROLE", _identity(T2, first_id=4),
                                               _identity(T1, timeline=None, system=None)), env)
    assert _changes(rows) == []


def test_a_timeline_the_login_may_not_read_is_skipped_not_changed_to_n_a():
    env = _env("POSTGRES_IDENTITY_CHANGE")
    rows = inventory_change.evaluate(_handover("POSTGRES_IDENTITY_ROLE", _identity(T2, first_id=4, unreadable=("timeline",)),
                                               _identity(T1)), env)
    assert _changes(rows) == []


def test_the_first_identity_read_is_the_baseline_and_a_stale_one_is_not_compared_again():
    env = _env("POSTGRES_IDENTITY_CHANGE")
    first = inventory_change.evaluate(_handover("POSTGRES_IDENTITY_ROLE", _identity(T2)), env)
    assert _changes(first) == [] and "baseline" in first[-1]["message"]
    # A newest read older than FRESH_READ_SECONDS (600) is not this pass's: nothing is compared.
    stale = inventory_change.evaluate(_handover("POSTGRES_IDENTITY_ROLE", _identity(T2, role="standby", first_id=4),
                                                _identity(T1), as_of="2026-12-11T08:15:01Z"), env)
    assert _changes(stale) == [] and "not read in this pass" in stale[-1]["message"]


def test_a_store_that_could_not_answer_compares_nothing_and_says_so():
    rows = inventory_change.evaluate({"state": "store_error", "error": "down", "metric_code": "POSTGRES_IDENTITY_ROLE",
                                      "reads": []}, _env("POSTGRES_IDENTITY_CHANGE"))
    assert [(row["metric_item"], row["status"]) for row in rows] == [("changes", "UNKNOWN")]


# --------------------------------------------------------------------------- settings
def _settings(at, settings: dict[str, str], first_id=1):
    rows = [("settings", str(len(settings)), "summary")] + [(name, value, None) for name, value in settings.items()]
    return _read(at, "SQL_CONFIGURATION", rows, first_id)


def test_the_settings_summary_row_is_a_summary_not_a_setting():
    text = (PG / "088_postgresql_settings.sql").read_text(encoding="utf-8")
    assert re.search(r"SELECT 'settings' AS metric_item,\s+su\.changed::text AS metric_value,\s+'summary' AS metric_unit",
                     text)


def test_a_setting_set_changed_or_back_to_its_default_is_a_warning_each():
    env = _env("POSTGRES_SETTINGS_CHANGE")
    before = _settings(T1, {"work_mem": "4096", "max_connections": "100", "jit": "off"})
    after = _settings(T2, {"work_mem": "65536", "max_connections": "100", "shared_buffers": "16384"}, first_id=10)
    rows = inventory_change.evaluate(_handover("SQL_CONFIGURATION", after, before), env)
    assert _changes(rows) == [("change:removed:jit", "WARNING"), ("change:added:shared_buffers", "WARNING"),
                              ("change:changed:work_mem", "WARNING")]
    assert not any(row["metric_item"].endswith(":settings") for row in rows), "the count row is not compared"


def test_settings_that_did_not_change_report_nothing_but_the_summary():
    env = _env("POSTGRES_SETTINGS_CHANGE")
    same = {"work_mem": "4096", "primary_conninfo": "hidden"}
    rows = inventory_change.evaluate(_handover("SQL_CONFIGURATION", _settings(T2, same, first_id=10),
                                               _settings(T1, same)), env)
    assert _changes(rows) == [] and [row["metric_item"] for row in rows] == ["changes"]
