"""An alert that is over is still told, on the server's page and on the fleet's.

On 2026-12-28 a production server alerted eight deadlocks in a morning and its page showed none: the list was read from the
chart's points, seventeen samples to a point, the last one's status kept. An item written only while its condition holds - a
blocked session - left with its history the moment it cleared, and a quarter of an hour at 100 % CPU was stored OK, because
its metric alerts on two in a row. The fleet page read each metric's newest collection and could not know of any of it.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

import pytest

from dbabrain.lib import alert_history, page_rules as rule_table, report_settings, report_texts, store_reads
from dbabrain.reports import inventory_health, inventory_report, page_texts, server_health, server_series
from dbabrain.reports.server_report import build_payload

NOW, STEP, WEEK = 1_800_000_000, 150, 4032      # a week of a metric read every 150 s
KINDS = {"state", "event", "instant"}


def _iso(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def _at(index):
    return NOW - (WEEK - 1 - index) * STEP


def _stored(code, item, samples, *, unit="count"):
    """One series as the store hands it; ``samples``: ``(epoch, value, status)``, oldest first."""
    return {"metric_code": code, "metric_item": item, "metric_unit": unit, "message": "", "error_type": "",
            "last_at": _iso(samples[-1][0]), "samples": json.dumps([[at, str(value), status] for at, value, status in samples])}


def _always(code, item, bad, *, status="CRITICAL", unit="count"):
    return _stored(code, item, [(_at(i), 1 if i in bad else 0, status if i in bad else "OK") for i in range(WEEK)], unit=unit)


def _timeline(*stored, peaks=()):
    opened = server_series.open_series(stored)
    series, _omitted = server_series.load_server_series(opened, days=7)
    history = server_series.load_alert_history(opened, days=7, peaks=peaks)
    return build_payload(series, [], now=NOW, history=history)["timeline"]


# -- the server page ----------------------------------------------------------------------------------------------------- #
def test_one_deadlock_alert_in_a_week_of_samples_is_told_and_so_is_each_of_eight():
    for bad in ({3001}, {3001, 3050, 3100, 3203, 3300, 3401, 3500, 3701}):
        (row,) = _timeline(_always("LOCK_DEADLOCK_RECENT", "deadlock", bad))
        assert (row["state"], row["times"], row["last"], row["end"]) == ("happened", len(bad), _at(max(bad)), None)


def test_a_session_that_blocked_for_an_hour_and_is_gone_has_its_beginning_and_its_end():
    held = _stored("LOCK_BLOCKING_SESSIONS", "session 51", [(_at(i), 70, "CRITICAL") for i in range(3000, 3024)])
    quiet = _stored("LOCK_BLOCKING_SESSIONS", "__collector__", [(_at(i), "", "OK") for i in range(WEEK)])

    (row,) = _timeline(held, quiet)

    assert (row["state"], row["item"], row["times"], row["reads"]) == ("cleared", "session 51", 1, 24)
    assert (row["start"], row["end"]) == (_at(3000), _at(3024)), "not the chart's points: the very collections"


def test_a_state_that_comes_back_is_one_row_with_how_many_times():
    (row,) = _timeline(_always("LOCK_SLEEPING_OPEN_TRANSACTION", "any", set(range(100, 104)) | set(range(900, 902))))
    assert (row["times"], row["reads"], row["first"], row["start"]) == (2, 6, _at(100), _at(900))


def test_what_still_stands_is_ongoing_and_an_event_never_is():
    bad = {WEEK - 2, WEEK - 1}
    rows = {row["code"]: row for row in _timeline(_always("LOCK_SLEEPING_OPEN_TRANSACTION", "any", bad),
                                                  _always("LOCK_DEADLOCK_RECENT", "deadlock", bad))}
    assert rows["LOCK_SLEEPING_OPEN_TRANSACTION"]["state"] == "ongoing"
    assert rows["LOCK_DEADLOCK_RECENT"]["state"] == "happened"


def test_a_quarter_of_an_hour_at_full_cpu_is_a_peak_though_it_was_stored_ok():
    busy = _stored("OS_CPU_BUSY_INTERVAL", "cpu_busy", [(NOW - (600 - i) * 900, 100 if i == 500 else 20, "OK") for i in range(601)], unit="%")
    peak = {"metric_code": "OS_CPU_BUSY_INTERVAL", "metric_item": "cpu_busy", "metric_value": "100", "metric_unit": "%",
            "collected_at": _iso(NOW - 100 * 900), "level": "CRITICAL"}

    (row,) = _timeline(busy, peaks=[peak])

    assert (row["state"], row["severity"], row["worst"], row["unit"], row["times"]) == ("peak", "CRITICAL", 100.0, "%", 1)
    assert _timeline(busy) == [], "a week with no interval over the limit has nothing to tell"


def test_page_life_expectancy_that_dipped_is_a_peak_by_the_pages_own_limit():
    dipped = _stored("PAGE_LIFE_EXPECTANCY", "page_life_expectancy",
                     [(NOW - (900 - i) * 600, 40 if i == 700 else 9000, "LOGGING") for i in range(901)], unit="seconds")
    (row,) = _timeline(dipped)
    assert (row["state"], row["severity"], row["worst"]) == ("peak", "CRITICAL", 40.0), "the lowest is the worst"


def test_a_failed_read_is_no_incident_and_an_instance_that_did_not_answer_is():
    def failed(code, status):
        return _stored(code, "__collector__", [(_at(i), "", status if i == 3500 else "OK") for i in range(WEEK)])

    (row,) = _timeline(failed("LOCK_DEADLOCK_RECENT", "WARNING"), failed("INSTANCE_STATUS", "CRITICAL"))
    assert (row["code"], row["item"], row["state"]) == ("INSTANCE_STATUS", "no answer", "cleared")


def test_a_restart_read_all_day_happened_once():
    (row,) = _timeline(_stored("INSTANCE_RESTART", "restart:2027-01-14T01:00:00Z", [(_at(i), 71, "CRITICAL") for i in range(3000, 3500)], unit="event"),
                       _stored("INSTANCE_RESTART", "__collector__", [(_at(i), "", "OK") for i in range(WEEK)]))
    assert (row["state"], row["times"], row["reads"]) == ("happened", 1, 500)


def test_many_sessions_of_one_metric_leave_room_and_say_how_many_they_are():
    sessions = [_stored("LOCK_BLOCKING_SESSIONS", f"session {n}", [(_at(3000 + n), 70, "CRITICAL")]) for n in range(40)]
    rows = _timeline(*sessions, _always("LOCK_BLOCKING_SESSIONS", "none", set()), _always("LOCK_DEADLOCK_RECENT", "deadlock", {10}))
    most = page_texts.page_rules()["alert_history"]["items_per_metric"]
    locks = [row for row in rows if row["code"] == "LOCK_BLOCKING_SESSIONS"]
    assert len(locks) == most and sum(row["more"] for row in locks) == 40 - most
    assert any(row["code"] == "LOCK_DEADLOCK_RECENT" for row in rows)


def test_a_chart_point_keeps_the_worst_status_of_its_samples():
    series, _ = server_series.load_server_series([_always("LOCK_DEADLOCK_RECENT", "deadlock", {3001})], days=7)
    points = series[0]["points"]
    assert len(points) == page_texts.page_rules()["charts"]["max_points"]
    assert [status for *_at, status in points].count("CRITICAL") == 1


# -- how long, by kind and by metric --------------------------------------------------------------------------------------- #
def _settings(**own):
    return report_settings.declared({("inventory", "came_and_went", "period_seconds", subject): seconds for subject, seconds in own.items()})


STATE, EVENT = (_settings().period("inventory", "came_and_went", kind) for kind in ("state", "event"))


def test_how_long_an_alert_is_shown_is_the_kinds_number_or_the_metrics_own():
    assert alert_history.shown_seconds("fleet", "LOCK_DEADLOCK_RECENT", "event", _settings()) == EVENT > STATE
    assert alert_history.shown_seconds("fleet", "LOCK_DEADLOCK_RECENT", "event", _settings(LOCK_DEADLOCK_RECENT=60)) == 60
    assert alert_history.longest_shown("fleet", _settings(LOCK_DEADLOCK_RECENT=60)) == EVENT


def _over(*rows, own=None, now=NOW):
    return alert_history.fleet_rows(rows, now=now, settings=_settings(**(own or {})))


def test_the_worst_of_a_clock_is_the_furthest_from_right():
    """Two reads of one night, -7.6 s and -52.2 s: the greater number was told as the worst."""
    row = alert_history.incident([(1, -7.617, "WARNING", True), (2, -52.241, "WARNING", True)], kind="state")
    assert row["worst"] == -52.241 and alert_history.incident([(1, 91.0, "WARNING", True), (2, 97.5, "WARNING", True)], kind="state")["worst"] == 97.5


def _incident(code, kind, last, **more):
    return {"code": code, "label": code, "item": "x", **alert_history.incident([(last, 5.0, "CRITICAL", True)], kind=kind), **more}


def test_the_fleet_page_drops_a_state_after_its_time_and_keeps_an_event_longer():
    late = NOW - STATE - 1
    assert [row["code"] for row in _over(_incident("A", "state", late), _incident("B", "event", late))] == ["B"]
    assert _over(_incident("B", "event", NOW - EVENT - 1)) == []
    assert _over(_incident("A", "state", late), own={"A": STATE * 2}), "a metric's own time is asked first"


@pytest.mark.parametrize("change, said", [
    (lambda h: h.pop("items_per_metric"), "states no items_per_metric"),
    (lambda h: h["rows"].update(fleet=0), "must be a whole number, 1 or more"),
    (lambda h: h.update(item_limit=3), "is not a field of it"),
])
def test_a_history_setting_that_is_missing_or_wrong_is_refused_by_name(change, said):
    document = json.loads(Path("dbabrain/reports/catalogue/reports_config.json").read_text(encoding="utf-8"))
    change(document["page_rules"]["alert_history"])
    with pytest.raises(ValueError, match=said):
        rule_table.stated_page_rules(document)


def test_a_kind_that_is_no_kind_stops_the_page_by_the_metrics_name(tmp_path):
    path = tmp_path / "metric_definitions.json"
    document = json.loads(Path("dbabrain/metrics/catalogue/metric_definitions.json").read_text(encoding="utf-8"))
    metric = next(one for one in document["metrics"] if one["metric_code"] == "LOCK_DEADLOCK_RECENT")
    metric["report_policy"]["alert_kind"] = "once"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ValueError, match="LOCK_DEADLOCK_RECENT.*alert_kind must be one of"):
        server_series.metric_alerts(path)


# -- the fleet page -------------------------------------------------------------------------------------------------------- #
def _fleet(samples=(), peaks=(), *, standing=(), config=None, judged=None):
    out = inventory_health.alerts_that_are_over(
        {"S1": list(samples)}, {"S1": list(peaks)}, servers={"S1": ("192.0.2.1", {})},
        problem_rows={"S1": [{"metric_code": code, "metric_item": item} for code, item in standing]},
        judged={"S1": judged} if judged else {}, records={"s1": {"metrics": config or {}}}, now=NOW)
    return out.get("S1", [])


def _alert(code, item, *ago, status="CRITICAL", unit="count", value=5):
    return _stored(code, item, [(NOW - seconds, value, status) for seconds in sorted(ago, reverse=True)], unit=unit)


def test_the_fleet_page_says_what_came_and_went_a_row_a_metric():
    rows = {row["code"]: row for row in _fleet([
        _alert("LOCK_DEADLOCK_RECENT", "deadlock", 100, 4000, 9000),
        _alert("LOCK_BLOCKING_SESSIONS", "session 1", 500), _alert("LOCK_BLOCKING_SESSIONS", "session 2", 600, 750, value=90)])}
    assert (rows["LOCK_DEADLOCK_RECENT"]["state"], rows["LOCK_DEADLOCK_RECENT"]["count"]) == ("happened", 3)
    locks = rows["LOCK_BLOCKING_SESSIONS"]
    assert (locks["items"], locks["count"], locks["last"], locks["first"]) == (2, 3, NOW - 500, NOW - 750)


def test_what_still_stands_is_left_to_the_findings_and_an_event_is_told_all_the_same():
    samples = [_alert("STORAGE_DISK_FREE_SPACE", "D:", 100, 400), _alert("LOCK_DEADLOCK_RECENT", "deadlock", 100)]
    standing = [("STORAGE_DISK_FREE_SPACE", "D:"), ("LOCK_DEADLOCK_RECENT", "deadlock")]
    assert [row["code"] for row in _fleet(samples, standing=standing)] == ["LOCK_DEADLOCK_RECENT"]


def test_a_peak_nobody_was_alerted_of_is_on_the_fleet_page():
    peak = {"metric_code": "OS_CPU_BUSY_INTERVAL", "metric_item": "cpu_busy", "metric_value": "100", "metric_unit": "%",
            "collected_at": _iso(NOW - 7200), "level": "CRITICAL"}
    (row,) = _fleet(peaks=[peak])
    assert (row["state"], row["severity"], row["worst"], row["count"]) == ("peak", "CRITICAL", 100.0, 1)


def test_an_alert_a_severity_map_tells_nobody_is_not_brought_back_by_this_list():
    quiet = {"metric_overrides": {"PERFORMANCE_WAIT_STATS": {"severity_map": {"WARNING": "LOGGING", "CRITICAL": "LOGGING"}}}}
    samples = [_alert("PERFORMANCE_WAIT_STATS", "threadpool", 300, status="WARNING")]
    assert _fleet(samples, config=quiet) == [] and len(_fleet(samples)) == 1


def test_the_page_draws_the_worst_first_names_the_server_and_says_how_many_more(monkeypatch):
    rows = [{**_over(_incident(f"M{n}", "event", NOW - n))[0]} for n in range(4)]
    monkeypatch.setitem(page_texts.page_rules()["alert_history"]["rows"], "fleet", 3)
    shown, left = inventory_report.fleet_alerts_over([{"server_id": "S1", "ip": "192.0.2.1", "reportUrl": "s1.html", "alerts_over": rows}])
    assert ([row["code"] for row in shown], left) == (["M0", "M1", "M2"], 1)
    assert {row["server_id"] for row in shown} == {"S1"} and all(re.match(r"\d{4}-\d\d-\d\d ", row["lastText"]) for row in shown)


def test_an_alert_is_counted_over_the_time_it_is_shown():
    (row,) = _fleet([_alert("LOCK_BLOCKING_SESSIONS", "s", 100, 200, STATE + 50, STATE + 200)])
    assert (row["count"], row["first"]) == (2, NOW - 200), "a list of today does not count the day before"


def test_an_upgrade_gives_a_nodes_metric_its_kind_and_leaves_the_one_it_states():
    shipped = json.loads(Path("dbabrain/metrics/catalogue/metric_definitions.json").read_text(encoding="utf-8"))
    node = json.loads(json.dumps(shipped))
    for metric in node["metrics"]:
        metric["report_policy"].pop("alert_kind")
        if metric["metric_code"] == "JOB_FAILED":
            metric["report_policy"]["alert_kind"] = "event"
    changes = report_texts.state_metric_texts(node, shipped)
    kinds = {metric["metric_code"]: metric["report_policy"]["alert_kind"] for metric in node["metrics"]}
    assert (kinds["LOCK_DEADLOCK_RECENT"], kinds["DATABASE_STATUS"], kinds["JOB_FAILED"]) == ("event", "state", "event")
    assert len(changes) == len(shipped["metrics"]) - 1 and report_texts.state_metric_texts(node, shipped) == []


# -- the collectors' word for one interval ---------------------------------------------------------------------------------- #
def test_an_interval_metric_says_the_grade_of_its_newest_interval_alone_and_only_when_it_has_one():
    assert store_reads.sustained_text(1, 2, ["CRITICAL", "OK"]) == "sustained 1 of 2, sample_level=CRITICAL"
    assert store_reads.sustained_text(1, 2, ["OK", "CRITICAL"]) == "sustained 1 of 2"
    assert alert_history.sample_level("busy 100%, sustained 1 of 2, sample_level=CRITICAL, busy_pct=100.0") == "CRITICAL"
    assert alert_history.sample_level("sustained 0 of 2, sample_level=OK") == ""
    for path in Path("dbabrain/metrics/collectors/store").glob("*.py"):
        assert "sustained {" not in path.read_text(encoding="utf-8"), f"{path.name} says it in words of its own"


def test_the_peaks_are_asked_of_the_metrics_that_alert_only_on_what_lasts():
    kinds, lasting = server_series.metric_alerts(Path("dbabrain/metrics/catalogue/metric_definitions.json"))
    assert {"OS_CPU_BUSY_INTERVAL", "OS_DISK_LATENCY_INTERVAL", "MEMORY_GRANTS_PENDING"} <= lasting
    assert {code for code, kind in kinds.items() if kind == "instant"} <= lasting and "DATABASE_STATUS" not in lasting


def test_every_shipped_metric_says_what_its_alert_is():
    """A metric that says nothing is read as a state. The next deadlock-like metric is not to be found out by its absence."""
    for name in ("dbabrain/metrics/catalogue/metric_definitions.json", "data/metric_definitions.example.json",
                 "examples/postgres-quickstart/data/metric_definitions.json", "examples/sqlserver-quickstart/data/metric_definitions.json"):
        metrics = json.loads(Path(name).read_text(encoding="utf-8"))["metrics"]
        assert [m["metric_code"] for m in metrics if (m.get("report_policy") or {}).get("alert_kind") not in KINDS] == [], name


def test_the_server_page_reads_alerts_of_an_entry_the_way_the_fleet_page_does():
    entry = {"item": "x", "points": [[1, 5.0, "OK"], [2, 6.0, "WARNING"], [3, 7.0, "OK"]], "peaks": {3: "CRITICAL"}}
    assert server_health.alerts_of(entry) == [(2, 6.0, "WARNING", True), (3, 7.0, "CRITICAL", False)]
