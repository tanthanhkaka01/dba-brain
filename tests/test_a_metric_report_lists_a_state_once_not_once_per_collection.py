"""A severity report lists a server's metric once, at its newest reading - not once per collection.

The critical report covers 900 s and a metric runs every 150 s: on 2026-12-03, the first hour after the deadlock
collector was fixed, the report sent "deadlocks_24h=53" three times over and then 54 three times - six identical-looking
lines the operator asked about. The header keeps the raw row count; the events are the distinct states.
"""

from dbabrain.reports import metrics_reports as R


def _row(target, code, item, value, at):
    return {"target_id": target, "metric_code": code, "metric_item": item, "metric_value": value,
            "metric_unit": "deadlocks_24h", "message": f"deadlocks_24h={value}", "collected_at": at,
            "target_ip": "", "status": "CRITICAL", "db_name": "", "db_type": "sqlserver",
            "server_id": target, "ip": ""}


def _render(rows):
    return R.render_metric_events(rows, severity_label="CRITICAL", section_title="[CRITICAL EVENTS]", labels={})


def test_three_readings_of_one_state_are_one_line_with_the_newest_value():
    lines = _render([_row("S1", "LOCK_DEADLOCK_RECENT", "deadlock", "53", "2026-12-03T01:55:20Z"),
                     _row("S1", "LOCK_DEADLOCK_RECENT", "deadlock", "54", "2026-12-03T02:02:42Z"),
                     _row("S1", "LOCK_DEADLOCK_RECENT", "deadlock", "53", "2026-12-03T01:57:48Z")])
    assert len(lines) == 1
    assert "deadlocks_24h=54" in lines[0] and lines[0].endswith("(3 readings, the latest shown)")


def test_different_servers_or_items_stay_separate_lines():
    lines = _render([_row("S1", "LOCK_BLOCKING_SESSIONS", "SPID=96", "13", "2026-12-03T02:10:00Z"),
                     _row("S1", "LOCK_BLOCKING_SESSIONS", "SPID=97", "4", "2026-12-03T02:10:00Z"),
                     _row("S2", "LOCK_BLOCKING_SESSIONS", "SPID=96", "2", "2026-12-03T02:10:00Z")])
    assert len(lines) == 3 and not any("readings" in line for line in lines)


def test_the_header_still_counts_every_raw_row():
    rows = [_row("S1", "LOCK_DEADLOCK_RECENT", "deadlock", "53", f"2026-12-03T01:5{i}:00Z") for i in range(3)]
    text = R._format_metric_event_report(report_title="Metrics Critical Report", rows=rows, labels={}, run_time="t",
                                         duration_text="900 sec", severity_label="CRITICAL",
                                         section_title="[CRITICAL EVENTS]")
    assert "Raw Critical Rows: 3" in text and "Critical Events: 1" in text
