"""A target's severity_map decides the level a row's ALERT is told at; the row keeps the metric's grade (2.4.0.3).

The operator, 2026-12-18 (translated): *the severity map belongs to the report side only; a result the metric grades
CRITICAL stays CRITICAL, and only the alert is lowered to WARNING (or LOGGING)*. Until then the collector applied the
map before writing, so a disk that graded CRITICAL was stored as a calm LOGGING row - on every page, in every SLA.

``lib.severity_map`` is now the one reader of a map. What is pinned here: the target, metric and item maps resolve key
by key as they always did; a row no map moves is handed back as it came; a row a map moves is a copy at its alert
level whose message carries the words ``health_model.downgraded_from`` already reads; and the page's *silenced* mark
is said only for a lowered alert, never a raised one.
"""

from __future__ import annotations

from dbabrain.lib import health_model, metric_status, severity_map

METRICS = {
    "severity_map": {"CRITICAL": "LOGGING", "WARNING": "LOGGING"},
    "metric_overrides": {
        "METRIC_A": {
            "severity_map": {"CRITICAL": "WARNING"},
            "metric_item_overrides": {"item_x": {"severity_map": {"CRITICAL": "OK"}}},
        },
    },
}


def _row(status="CRITICAL", *, code="METRIC_A", item="item_y", target="T1", message="Value is high."):
    return {"target_id": target, "metric_code": code, "metric_item": item, "status": status, "message": message}


def test_the_item_map_beats_the_metric_map_which_beats_the_target_map_key_by_key():
    assert severity_map.alert_level(METRICS, "METRIC_A", "item_x", "CRITICAL") == "OK"
    assert severity_map.alert_level(METRICS, "METRIC_A", "item_y", "CRITICAL") == "WARNING"
    # The metric's map says nothing for WARNING, so the target's word holds.
    assert severity_map.alert_level(METRICS, "METRIC_A", "item_y", "WARNING") == "LOGGING"
    assert severity_map.alert_level(METRICS, "ANOTHER_METRIC", None, "CRITICAL") == "LOGGING"


def test_a_grade_no_map_names_is_told_at_the_grade():
    assert severity_map.alert_level(METRICS, "METRIC_A", None, "ERROR") == "ERROR"
    assert severity_map.alert_level({}, "METRIC_A", None, "CRITICAL") == "CRITICAL"
    assert severity_map.alert_level(None, "METRIC_A", None, "warn") == "WARNING"


def test_a_pair_naming_no_status_is_left_out_of_the_map():
    assert severity_map.coerce({"CRITICAL": "QUIET", "BAD": "OK", "warn": "logging"}) == {"WARNING": "LOGGING"}
    assert severity_map.STATUSES == set(metric_status.RESULT_STATUSES)


def test_a_row_no_map_moves_is_handed_back_as_it_came():
    plain, raised = _row(target="T2"), _row("ERROR")
    told = severity_map.told_rows([plain, raised], {"T1": METRICS})
    assert told[0] is plain and told[1] is raised


def test_a_row_a_map_moves_is_a_copy_at_its_alert_level_saying_its_grade():
    row = _row()
    told = severity_map.told_rows([row], {"T1": METRICS})[0]
    assert told is not row and row["status"] == "CRITICAL"
    assert told["status"] == "WARNING"
    assert told["message"] == "Value is high. Policy: severity remapped CRITICAL->WARNING by metric_overrides."
    assert health_model.downgraded_from(told["message"]) == "CRITICAL"
    bare = severity_map.told_rows([_row(message="")], {"T1": METRICS})[0]
    assert health_model.downgraded_from(bare["message"]) == "CRITICAL" and bare["message"].startswith("Severity")


def test_the_page_marks_a_lowered_alert_in_the_map_s_word_and_never_a_raised_one():
    assert health_model.silenced_to("CRITICAL", "LOGGING") == "LOGGING"
    assert health_model.silenced_to("CRITICAL", "WARNING") == "WARNING"
    assert health_model.silenced_to("WARNING", "CRITICAL") == ""
    assert health_model.silenced_to("CRITICAL", "CRITICAL") == ""
    assert health_model.silenced_to("OK", "LOGGING") == ""
