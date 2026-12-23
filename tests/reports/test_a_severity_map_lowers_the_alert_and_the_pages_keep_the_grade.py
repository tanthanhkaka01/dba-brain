"""The reports tell a row at its alert level; the pages keep its grade and mark the alert silenced (2.4.0.3).

The operator, 2026-12-18 (translated): *a result the metric grades CRITICAL stays CRITICAL; only the alert is lowered
to WARNING (or LOGGING)* - and the fleet page should show which servers carry such maps (Q3). Since the collector stores
the grade, the map is read where an alert is decided: the warning / critical reports and the backup health report tell
each row at its target's level (``metrics_reports._filter_rows_for_reports``), the history of one metric does not, and
the server and fleet pages keep the grade's colour with a *silenced* mark naming the level the alert is told at.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dbabrain.reports import inventory_health
from dbabrain.reports import metrics_reports as mr
from dbabrain.reports.inventory_report import build_models
from dbabrain.reports.server_report import build_areas, build_problems, mark_silenced, metric_label

NOW = 1_800_000_000
MAP = {"metric_overrides": {"OS_CPU_USAGE": {"severity_map": {"CRITICAL": "LOGGING"}}}}
TEMPLATES = Path(__file__).resolve().parents[2] / "dbabrain" / "reports" / "templates"


class _Row(dict):
    """Mapping-like, the shape the store's rows have."""


@pytest.fixture
def inventory(estate, monkeypatch):
    """Writes ``db_instances.json`` for the reports' own loader to read (2.7.0.37): one record per ``(id, metrics)``."""
    estate.also_redirect("dbabrain.reports.metrics_reports.DEFAULT_DATA_DIR")
    monkeypatch.setattr(mr, "_collect_only_metric_codes", lambda: set())

    def write(*targets):
        estate.db_instances(*(estate.instance(server_id=target_id.split("/")[0], target_id=target_id,
                                              metrics={"enabled": True, **metrics}) for target_id, metrics in targets))

    return write


def _stored(target_id="A/host/A", status="CRITICAL"):
    return _Row(target_id=target_id, metric_code="OS_CPU_USAGE", metric_item="cpu_usage", status=status,
                message="Average CPU usage is high.")


def _series(status="CRITICAL"):
    return {"code": "OS_CPU_USAGE", "label": metric_label("OS_CPU_USAGE"), "item": "cpu_usage", "unit": "percent",
            "status": status, "numeric": True, "static": False, "last": 97.0, "lastText": "97.0", "lastAt": NOW - 300,
            "message": "", "min": 97.0, "max": 97.0, "avg": 97.0, "points": [[NOW - 300, 97.0, status]],
            "tier": "primary"}


# ------------------------------------------------------------------------------------------------ the alerts
def test_an_alert_report_tells_a_row_at_its_target_s_level(inventory):
    inventory(("A/host/A", MAP), ("B/host/B", {}))

    told = {row["target_id"]: row for row in mr._filter_rows_for_reports([_stored(), _stored("B/host/B")])}

    assert told["A/host/A"]["status"] == "LOGGING"
    assert "severity remapped CRITICAL->LOGGING" in told["A/host/A"]["message"]
    assert told["B/host/B"]["status"] == "CRITICAL"


def test_the_history_of_a_metric_shows_each_row_at_its_grade(inventory):
    inventory(("A/host/A", MAP))

    [row] = mr._filter_rows_for_reports([_stored()], alert=False)

    assert row["status"] == "CRITICAL" and "severity remapped" not in row["message"]


def test_a_row_stored_lowered_before_2_4_0_3_is_read_as_it_was_stored(inventory):
    # The operator: what is stored stays as it is - no history is rewritten, and an old LOGGING row is not raised.
    inventory(("A/host/A", MAP))
    old = _Row(_stored(status="LOGGING"), message="Policy: severity remapped CRITICAL->LOGGING by metric_overrides.")

    [row] = mr._filter_rows_for_reports([old])

    assert row is old


# ------------------------------------------------------------------------------------------- the server page
def test_a_silenced_entry_keeps_its_grade_on_the_tile_and_says_its_alert_level():
    [entry] = mark_silenced([_series()], MAP)
    area = next(a for a in build_areas([entry]) if a["key"] == "cpu")

    assert entry["status"] == "CRITICAL" and entry["silencedTo"] == "LOGGING"
    assert area["status"] == "CRITICAL" and area["silencedTo"] == "LOGGING"


def test_an_entry_no_map_lowers_carries_no_mark():
    assert "silencedTo" not in mark_silenced([_series()], {})[0]
    assert "silencedTo" not in mark_silenced([_series("OK")], MAP)[0]
    raised = {"metric_overrides": {"OS_CPU_USAGE": {"severity_map": {"WARNING": "CRITICAL"}}}}
    assert "silencedTo" not in mark_silenced([_series("WARNING")], raised)[0]


def test_the_problem_list_keeps_the_grade_and_marks_each_silenced_item():
    [group] = build_problems(mark_silenced([_series()], MAP), now=NOW)

    assert group["severity"] == "CRITICAL"
    assert [item["silencedTo"] for item in group["items"]] == ["LOGGING"]


# -------------------------------------------------------------------------------------------- the fleet page
def test_the_fleet_problems_mark_a_silenced_finding_from_the_server_s_map():
    row = {"metric_code": "OS_CPU_USAGE", "metric_item": "cpu_usage", "metric_value": "97", "metric_unit": "percent",
           "status": "CRITICAL", "message": "", "collected_at": "2027-01-15T08:00:00Z"}

    [marked] = inventory_health.build_metric_problems([row], now=NOW, metrics_config=MAP)
    [plain] = inventory_health.build_metric_problems([row], now=NOW)

    assert marked["severity"] == "CRITICAL" and marked["items"][0]["silencedTo"] == "LOGGING"
    assert plain["items"][0]["silencedTo"] == ""


def test_the_fleet_page_counts_each_server_s_silenced_findings():
    problems = [{"items": [{"silencedTo": "LOGGING"}, {"silencedTo": ""}]}, {"items": [{"silencedTo": "WARNING"}]}]
    server = {"server_id": "S1", "company_code": "ACME", "ip": "10.0.0.1", "databases": [], "inventory_status": {},
              "metric_problems": problems}

    _scope, [model] = build_models({"servers": [server]})

    assert model["silenced"] == 2


def test_both_pages_render_the_silenced_mark():
    assert "silencedTo" in (TEMPLATES / "server_report.html").read_text(encoding="utf-8")
    assert "s.silenced" in (TEMPLATES / "inventory_report.html").read_text(encoding="utf-8")
