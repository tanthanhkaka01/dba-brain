"""How a report page reads and judges is configuration: the spans, the thresholds, how far back, how many.

The operator, 2026-12-19: *remember, nothing on this report page is hard-coded*, and *nor how much time is taken, counted
from the newest*. A page that graded disk latency at 20 / 50 ms over "the last hour" said so in three modules, a template
and two texts, so changing one of them left the page saying a rule it no longer applied. They are
``reports_config.json`` ``page_rules`` now: these tests change that object alone and read the change on the page.
"""

from __future__ import annotations

import copy
import json
import re

import pytest

from dbabrain.lib import health_model, page_rules as P, report_settings, report_windows
from dbabrain.reports import page_settings, page_texts, server_report
from dbabrain.reports.server_health import build_health
from dbabrain.reports.server_latency import build_probe_latency
from dbabrain.reports.server_series import _downsample, _tier, build_freshness
from dbabrain.reports.workload_attribution import build_log_by_database

SHIPPED = json.loads(page_texts.SHIPPED_REPORTS_CONFIG.read_text(encoding="utf-8"))


@pytest.fixture
def rules(monkeypatch):
    """The node's rules, changeable for one test."""
    own = copy.deepcopy(SHIPPED[P.PAGE_RULES])
    monkeypatch.setattr(page_texts, "_PAGE_RULES", {str(page_texts.REPORTS_CONFIG): own})
    return own


def _io_row(minute, reads, stall):
    return {"server_id": "SRV-1", "metric_code": "PERFORMANCE_IO_LATENCY", "metric_item": "D", "metric_value": "1",
            "metric_unit": "ms", "status": "OK", "collected_at": f"2026-12-19T{8 + minute // 60:02d}:{minute % 60:02d}:00+00:00",
            "message": (f"reads={reads}, writes=0, io_stall_read_ms={stall}, io_stall_write_ms=0, "
                        "counters_since=2026-12-01 00:00:00")}


def _slow_first_hour():
    """Reads of 60 ms in the first of two hours, of 2 ms in the second."""
    rows, reads, stall = [], 1000, 1000
    for minute in range(0, 121, 15):
        rows.append(_io_row(minute, reads, stall))
        reads += 100
        stall += 100 * (60 if minute < 60 else 2)
    return rows


def _entry(*, last):
    return {"code": "PAGE_LIFE_EXPECTANCY", "label": "Page life expectancy", "item": "ple", "unit": "seconds", "status": "OK",
            "last": last, "lastText": f"{last:g}", "lastAt": 1_000_000, "static": False, "numeric": True, "message": "",
            "points": [[1_000_000, last, "OK"]], "tier": "diagnostics", "min": 0, "max": 1, "avg": last}


# --------------------------------------------------------------------- the spans, counted back from the newest sample
def test_a_window_made_longer_is_read_graded_and_named_so(rules):
    hour = report_windows.rejudge("PERFORMANCE_IO_LATENCY", _slow_first_hour(), rules=rules)
    assert hour["value"] == 2.0
    assert hour["summary"].startswith("The slower of read and write over the last hour, with at least 20 I/Os.")

    rules["windows"][1].update(label="last 2 hours", short="2 h", seconds=7200)
    two = report_windows.rejudge("PERFORMANCE_IO_LATENCY", _slow_first_hour(), rules=rules)
    assert two["value"] == 31.0, "the slow hour is inside the window now"
    assert two["summary"].startswith("The slower of read and write over the last 2 hours,")
    assert "2 h 31.0" in two["line"]
    assert "held for half of the last 2 hours" in page_texts.area_text("cpu", "threshold")


def test_the_graded_window_is_the_one_stated(rules):
    rules["graded_window"] = "now"
    judged = report_windows.rejudge("PERFORMANCE_IO_LATENCY", _slow_first_hour(), rules=rules)
    assert judged["summary"].startswith("The slower of read and write over the latest interval,")


def test_a_fourth_window_is_drawn_with_no_code(rules):
    rules["windows"].insert(2, {"key": "half", "label": "last 90 minutes", "short": "90 min", "seconds": 5400, "min_fraction": 0.5})
    line = report_windows.rejudge("PERFORMANCE_IO_LATENCY", _slow_first_hour(), rules=rules)["line"]
    assert "90 min" in line

    rows = [{"metric_code": "PERFORMANCE_LOG_BY_DATABASE", "metric_item": "SALESDB", "status": "OK", "metric_value": "1",
             "collected_at": f"2026-12-19T{8 + m // 60:02d}:{m % 60:02d}:00+00:00",
             "message": f"database=SALESDB, log_bytes_flushed={m * 1048576}, log_flushes={m}, counters_since=2026-12-01"}
            for m in range(0, 121, 15)]
    drawn = [window["label"] for window in build_log_by_database(rows).get("windows", [])]
    assert "last 90 minutes" in drawn


def test_the_probes_heading_says_the_span_it_was_read_over(monkeypatch):
    assert build_probe_latency([])["window"] == "24 h"
    monkeypatch.setattr(page_settings, "_LOADED", report_settings.declared({("server_metrics", "latency", "period_seconds", "INSTANCE_STATUS"): 6 * 3600}))
    assert build_probe_latency([])["window"] == "6 h"


# --------------------------------------------------------------------- the thresholds
def test_a_threshold_changed_grades_by_the_new_one_and_says_it(rules):
    def severity(value):
        return health_model.current_severity(code="PAGE_LIFE_EXPECTANCY", status="OK", value=value, rules=rules)

    assert (severity(250), severity(1500), severity(2500)) == ("CRITICAL", "WARNING", "OK")
    ple = next(metric for metric in rules["judged_metrics"] if metric["code"] == "PAGE_LIFE_EXPECTANCY")
    ple.update(warning=4000, critical=2000)
    assert (severity(250), severity(1500), severity(2500)) == ("CRITICAL", "CRITICAL", "WARNING")
    assert "PLE < 4000 s = pressure" in page_texts.area_text("memory", "threshold", db_type="sqlserver")


def test_no_reading_is_nothing_to_grade(rules):
    for code in P.graded_codes(rules):
        assert health_model.current_severity(code=code, status="OK", value=None, rules=rules) == "OK"


def test_a_metric_taken_off_the_list_is_graded_by_its_own_status(rules):
    rules["judged_metrics"] = [metric for metric in rules["judged_metrics"] if metric["code"] != "PERFORMANCE_IO_LATENCY"]
    assert report_windows.rejudge("PERFORMANCE_IO_LATENCY", _slow_first_hour(), rules=rules) is None
    assert health_model.current_severity(code="PERFORMANCE_IO_LATENCY", status="WARNING", value=900, rules=rules) == "WARNING"


def test_a_share_changed_is_the_one_held_and_said(rules):
    statuses = ["CRITICAL", "CRITICAL", "OK", "OK"]
    assert report_windows.held_severity(statuses, rules["held"]) == "CRITICAL"
    rules["held"]["share"] = 0.75
    assert report_windows.held_severity(statuses, rules["held"]) == "OK"
    assert "held for 75% of the last hour" in page_texts.area_text("cpu", "threshold")


# --------------------------------------------------------------------- stale, late, how much is drawn
def test_stale_late_and_the_score_follow_the_stated_limits(rules):
    series = [{"lastAt": 1_000_000}]
    assert build_health(series, [], now=1_000_000 + 7200)["status"] == "HEALTHY"
    rules["stale_after_seconds"]["server"] = 3600
    health = build_health(series, [], now=1_000_000 + 7200)
    assert (health["status"], health["staleAfterSeconds"], health["score"]) == ("UNKNOWN", 3600, 40)

    row = {"metric_code": "NOT_IN_THE_CATALOGUE", "last_attempt": "2026-12-19T08:00:00Z", "last_success": "2026-12-19T08:00:00Z"}
    now = 1_797_667_200 + 1200  # 2026-12-19T08:20:00Z
    assert not build_freshness([row], now=now, days=7)["late"]
    rules["late_after"]["at_least_seconds"] = 600
    assert build_freshness([row], now=now, days=7)["late"]


def test_the_points_drawn_and_the_tiers_are_the_stated_ones(rules):
    rules["charts"]["max_points"] = 10
    assert len(_downsample([[n, float(n), "OK"] for n in range(100)])) == 10
    assert _tier("OS_CPU_USAGE") == "primary"
    rules["metric_groups"]["primary"].remove("OS_CPU_USAGE")
    assert _tier("OS_CPU_USAGE") == "detail"


def test_the_templates_grade_nothing_themselves(rules):
    """The server page's script had its own copy of the 20 / 50 ms and 2000 / 300 s rules, and seven pairs of colours."""
    templates = page_texts.SHIPPED_REPORTS_CONFIG.parents[1] / "templates"
    for name in ("server_report.html", "inventory_report.html"):
        text = (templates / name).read_text(encoding="utf-8")
        own = [line.strip() for line in text.splitlines()
               if re.search(r"""[<>]=?\s*\d+[^?]*\?\s*(\(?["'](crit|warn|CRITICAL|WARNING|var\(--(crit|warn))|COLOR\.)""", line)]
        own = [line for line in own if not re.search(r"(>|>=)\s*0\b", line)]
        assert own == [], f"{name} grades by a number of its own"
    page = server_report.build_payload([_entry(last=250.0)], [])
    assert page["meters"] == rules["meters"]
    assert [entry["severity"] for entry in page["series"]] == ["CRITICAL"]


# --------------------------------------------------------------------- what is refused, and who writes it
def test_a_file_that_states_none_stops_the_page_naming_the_step(tmp_path):
    path = tmp_path / "reports_config.json"
    path.write_text(json.dumps({"reports": []}), encoding="utf-8")
    with pytest.raises(ValueError, match="page_rules.*upgrade-config.*report-texts"):
        page_texts.page_rules(path)


@pytest.mark.parametrize(("change", "said"), [
    (lambda r: r.pop("held"), "states no held"),
    (lambda r: r.update(colour=1), "colour is not a field"),
    (lambda r: r["windows"][1].pop("min_fraction"), "states no min_fraction"),
    (lambda r: r["windows"][1].update(min_fraction=2), "at most 1"),
    (lambda r: r["windows"][1].update(key="now"), "stated twice"),
    (lambda r: r["windows"][0].pop("newest_only"), "states no min_fraction"),
    (lambda r: (r["windows"][1].update(newest_only=True), r["windows"][1].pop("min_fraction")), "exactly one window"),
    (lambda r: r.update(graded_window="week"), "graded_window must be one of"),
    (lambda r: r["meters"]["query_store_storage"].update(critical=0.1), "critical must be above warning"),
    (lambda r: r["judged_metrics"][0].update(critical=50), "critical is not a field of it"),
    (lambda r: r["judged_metrics"][1].update(critical=9000), "critical must be below warning"),
    (lambda r: r["judged_metrics"][0].update(how="guess"), "how must be one of"),
    (lambda r: r["stale_after_seconds"].update(server=0), "must be a number above 0"),
    (lambda r: r.update(read_back_seconds={"workload": 172800}), "read_back_seconds is stated there no more.*upgrade-config"),
    (lambda r: r["alert_history"].update(shown_seconds={}), "alert_history.shown_seconds is stated there no more.*report-setting"),
    (lambda r: r["charts"].update(max_points=1.5), "must be a whole number"),
    (lambda r: r["held"].update(share=1.5), "at most 1"),
    (lambda r: r["meters"]["cache_hit"].update(critical=99), "cache_hit: critical must be below warning"),
    (lambda r: r["meters"].pop("score"), "states no score"),
    (lambda r: r["metric_groups"].update(primary=[]), "must be a list of texts"),
])
def test_what_is_not_a_rule_is_refused_by_name(change, said):
    document = {P.PAGE_RULES: copy.deepcopy(SHIPPED[P.PAGE_RULES])}
    change(document[P.PAGE_RULES])
    with pytest.raises(ValueError, match=said):
        P.stated_page_rules(document)


def test_upgrade_config_writes_the_settings_not_stated_and_leaves_the_nodes_own():
    document: dict = {"reports": []}
    P.state_page_rules(document, SHIPPED)
    assert P.stated_page_rules(document) == SHIPPED[P.PAGE_RULES]

    own = {P.PAGE_RULES: {"graded_window": "day"}}
    changes = P.state_page_rules(own, SHIPPED)
    assert own[P.PAGE_RULES]["graded_window"] == "day"
    assert len(changes) == len(SHIPPED[P.PAGE_RULES]) - 1
    assert P.state_page_rules(own, SHIPPED) == [], "a second run has nothing to write"


def test_upgrade_config_takes_the_periods_out_and_says_how_to_keep_ones_own():
    """How far back a block looks is in the store since 2.11. A value of the node's own is not carried over by itself: the change names the
    command that sets it, and one that was the shipped one asks for nothing."""
    rules = copy.deepcopy(SHIPPED[P.PAGE_RULES])
    rules["read_back_seconds"] = {"workload": 172800, "latency": 172800, "probe": 21600, "diagnostics": 86400, "query_store_findings": 86400}
    rules["alert_history"]["shown_seconds"] = {"server": {"state": 604800, "event": 604800, "instant": 604800},
                                               "fleet": {"state": 86400, "event": 432000, "instant": 86400}}
    document = {P.PAGE_RULES: rules}

    changes = {change["field"]: change["value"] for change in P.state_page_rules(document, SHIPPED)}

    assert P.stated_page_rules(document) == SHIPPED[P.PAGE_RULES]
    assert changes["read_back_seconds"].endswith("To keep your own: dbabrain db report-setting --page server_metrics --block latency --for INSTANCE_STATUS --value 21600")
    assert changes["alert_history.shown_seconds"].endswith("To keep your own: dbabrain db report-setting --page inventory --block came_and_went --for event --value 432000")
    assert P.state_page_rules(document, SHIPPED) == []
