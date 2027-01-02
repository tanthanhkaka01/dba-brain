"""``OS_DISK_DAYS_TO_FULL``: one number for a disk, on every host, and the page draws the one that alerts.

Until 2.11 the metric counted what the databases grew and the page what the disk lost, and they said 7,776 days and 31.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from dbabrain.db.metric_store import MetricStore
from dbabrain.metrics import collector
from dbabrain.metrics.collectors.store import os_disk_days_to_full as metric
from dbabrain.metrics.definitions import load_metric_definitions
from dbabrain.reports.server_sections import build_capacity

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
POLICY = {"defaults": {"critical_days_to_full": 7, "warning_days_to_full": 30, "reserve_gb": 0}}


def _reads(free_of_day, *, volume="E:", total=1000, **others):
    """The hand-over of one read a day, newest first: ``free_of_day(days ago)``."""
    reads = []
    for ago in range(15):
        items = {volume: {"result_id": 100 + ago, "free_gb": str(free_of_day(ago)), "total_gb": str(total)}, "disk_iops": {"result_id": 900 + ago, "free_gb": None, "total_gb": None}}
        items.update({name: {"result_id": 500 + ago, "free_gb": "50", "total_gb": "100"} for name in others.get("also", ())})
        reads.append({"collected_at": (NOW - timedelta(days=ago)).strftime("%Y-%m-%dT%H:%M:%SZ"), "items": items})
    return {"state": "ok", "server_id": "S1", "capacity_policy": POLICY, "reads": reads}


def _rows(handover):
    return {row["metric_item"]: row for row in metric.evaluate(handover)}


@pytest.mark.parametrize("free, days, status", [(20, "6.7", "CRITICAL"), (60, "20", "WARNING"), (90, "30", "OK"), (300, "100", "OK")])
def test_a_disk_is_graded_by_the_days_that_are_left(free, days, status):
    row = _rows(_reads(lambda ago: free + 3 * ago))["E:"]
    assert (row["metric_value"], row["metric_unit"], row["status"]) == (days, "days", status)
    assert row["message"].startswith("loses 3.00 GB a day over 15 days since ") and "warning_days=30, critical_days=7" in row["message"]


def test_only_volumes_have_a_row_and_one_that_does_not_fill_has_no_days():
    rows = _rows(_reads(lambda ago: 60 + 3 * ago, also=("C:",)))
    assert sorted(rows) == ["C:", "E:"], "a throughput is no volume"
    assert rows["C:"]["metric_value"] is None and rows["C:"]["status"] == "OK" and "days_to_full=not filling" in rows["C:"]["message"]


def test_a_new_host_is_no_finding_and_no_disk_that_never_fills():
    handover = _reads(lambda ago: 60 + 3 * ago)
    handover["reads"] = handover["reads"][:3]
    row = _rows(handover)["E:"]
    assert (row["status"], row["metric_value"]) == ("LOGGING", None) and "days_to_full=unknown" in row["message"]


def test_a_volume_that_is_there_no_more_has_no_forecast():
    handover = _reads(lambda ago: 60 + 3 * ago)
    del handover["reads"][0]["items"]["E:"]
    assert list(_rows(handover)) == ["volumes"]


def test_a_store_that_could_not_answer_is_said():
    assert _rows({"state": "store_error", "error": "gone"})["volumes"]["status"] == "UNKNOWN"


# -- what it is handed --------------------------------------------------------------------------------------------------- #
@pytest.fixture
def store(tmp_path):
    opened = MetricStore(tmp_path / "store.sqlite")
    opened.initialize()
    with opened.connect() as conn:
        conn.execute("INSERT INTO metric_runs (run_id, started_at, status) VALUES (1, ?, 'DONE')", (NOW.isoformat(),))
        for ago in range(20 * 8):                                  # eight reads a day, twenty days: 3 hours apart
            at = NOW - timedelta(hours=3 * ago)
            conn.execute("INSERT INTO metric_results (run_id, collected_at, target_id, server_id, ip, db_type, db_name, metric_code, metric_item, "
                         "metric_value, metric_unit, status, importance, message) VALUES (1, ?, 'T1', 'S1', '', 'host', '', 'OS_DISK_USAGE', 'E:', '9', "
                         "'percent', 'OK', 1, ?)", (at.strftime("%Y-%m-%dT%H:%M:%SZ"), f"E: usage. total_gb=1000, used_gb=1, free_gb={100 + ago}, free_percent=9"))
    return opened


def _declared():
    catalogue = json.loads((ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json").read_text(encoding="utf-8"))
    return next(one for one in catalogue["metrics"] if one["metric_code"] == "OS_DISK_DAYS_TO_FULL")


def test_a_day_gives_its_newest_read_alone(store):
    """A process is handed fifteen reads in place of the 120 that the two weeks hold: they are the value of one variable."""
    rows = store.fetch_reads(metric_code="OS_DISK_USAGE", target_id="T1", items=None, statuses=["OK"], reads=15, by_day=True,
                             newer_than=(NOW - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    days = [str(row["collected_at"])[:10] for row in rows]
    assert len(rows) == 15 and len(set(days)) == 15 and days == sorted(days, reverse=True)
    assert "free_gb=100," in rows[0]["message"]
    whole = store.fetch_reads(metric_code="OS_DISK_USAGE", target_id="T1", items=None, statuses=["OK"], reads=160,
                              newer_than=(NOW - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    newest = {}
    for row in whole:
        newest.setdefault(str(row["collected_at"])[:10], row["result_id"])
    assert [row["result_id"] for row in rows] == list(newest.values())[:15]


def test_the_engine_hands_it_the_history_and_the_nodes_limits(store, monkeypatch):
    monkeypatch.setattr(collector, "_STORE_READER", [store])
    monkeypatch.setattr(collector.data_sources, "load_capacity_policy", lambda: {**POLICY, "overrides": [{"server_id": "S1", "item": "E:\\", "warning_days_to_full": 10}]})
    text, handed = collector._store_handover(SimpleNamespace(store_reads=_declared()["store_reads"]), SimpleNamespace(target_id="T1", server_id="S1"))
    (row,) = metric.evaluate(json.loads(text))
    assert (row["metric_item"], row["metric_value"], row["status"]) == ("E:", "12.5", "OK"), "12 days are a warning, and this volume's own limit is 10"
    assert "gb_per_day=-8," in row["message"] and "warning_days=10" in row["message"]
    assert set(row["message"].split("source_ids=")[1].split(",")[0].split("|")) <= handed


def _reads_of(store, monkeypatch, other=None):
    monkeypatch.setattr(collector, "_STORE_READER", [store])
    monkeypatch.setattr(collector.data_sources, "load_capacity_policy", lambda: POLICY)
    declared = {**_declared()["store_reads"], "or_metric_code": other}
    text, _handed = collector._store_handover(SimpleNamespace(store_reads=declared), SimpleNamespace(target_id="T1", server_id="S1"))
    return json.loads(text)


def test_where_nobody_may_ask_the_host_the_engine_is_asked(store, monkeypatch):
    """Three SQL Servers of one estate have no login on their hosts: a forecast by the host's own read alone would have left them out."""
    with store.connect() as conn:
        conn.execute("UPDATE metric_results SET metric_code = 'STORAGE_DISK_FREE_SPACE', message = REPLACE(message, 'E: usage. ', 'drive=E:, ')")
    handed = _reads_of(store, monkeypatch, "STORAGE_DISK_FREE_SPACE")
    assert handed["metric_code"] == "STORAGE_DISK_FREE_SPACE" and len(handed["reads"]) == 15
    (row,) = metric.evaluate(handed)
    assert "source_metric=STORAGE_DISK_FREE_SPACE" in row["message"]


def test_a_server_whose_disks_nobody_can_read_is_not_ok():
    """It was a row without an item, OK, *SQL returned no rows*: the word of a server that is well."""
    (row,) = metric.evaluate({"state": "none", "reads": []})
    assert (row["metric_unit"], row["status"]) == ("unreadable", "LOGGING")
    (drawn,) = build_capacity([{**row, "metric_code": "OS_DISK_DAYS_TO_FULL"}])
    assert (drawn["enough"], drawn["daysToFull"]) == (False, None) and drawn["text"].startswith("no forecast: no disk of this server was read")


def test_the_head_of_the_forecast_says_the_nearest_date_whatever_its_grade():
    """*4 volume(s), none projected to fill* stood over a disk that is full in 64 days."""
    page = (ROOT / "dbabrain" / "reports" / "templates" / "server_report.html").read_text(encoding="utf-8")
    block = page[page.index("function capacityBlock("):page.index("function problemList(")]
    assert "none projected to fill" not in block.replace('"none projected to fill"', "") and "`${rows.length} volume(s) — ${next}`" in block
    assert "rows[0].daysToFull == null" in block, "build_capacity hands them over soonest first"


def test_a_target_runs_it_where_one_of_its_sources_runs(monkeypatch):
    monkeypatch.setattr(collector, "_not_run_reason", lambda code, _target, _catalog: "" if code == "B" else f"{code} does not run")
    def reason(first, other):
        return collector._source_reason(SimpleNamespace(collector_type="store", store_reads={
            "source": "metric_results_by_day", "target": "same", "metric_code": first, "or_metric_code": other}), None, {})
    assert reason("A", "B") == "" and reason("A", "C") == "A does not run; C does not run"


def test_the_metric_is_made_of_the_read_of_the_disks_on_every_host():
    declared = _declared()
    assert (declared["collector_type"], declared["category"]) == ("store", "os")
    assert (declared["store_reads"]["metric_code"], declared["store_reads"]["or_metric_code"]) == ("OS_DISK_USAGE", "STORAGE_DISK_FREE_SPACE")
    assert declared["store_reads"]["reads"] == 15 and "WARNING" in declared["store_reads"]["statuses"], "a disk at 93 % is the one to forecast"


@pytest.mark.parametrize("change, said", [({"source": "metric_results"}, "or_metric_code is for a metric_results_by_day read alone"),
                                          ({"reads": 40}, "is of 31 days at most"), ({"or_metric_code": "NO_SUCH"}, "'NO_SUCH' is not a metric")])
def test_a_declaration_that_may_not_be_is_refused(tmp_path, change, said):
    path = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    next(one for one in document["metrics"] if one["metric_code"] == "OS_DISK_DAYS_TO_FULL")["store_reads"].update(change)
    changed = tmp_path / "metric_definitions.json"
    changed.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(Exception, match=said):
        load_metric_definitions(changed)


# -- the page ------------------------------------------------------------------------------------------------------------ #
def test_the_page_draws_the_metrics_own_number():
    rows = [{**row, "metric_code": "OS_DISK_DAYS_TO_FULL"} for row in metric.evaluate(_reads(lambda ago: 60 + 3 * ago, also=("C:",)))]
    drawn = build_capacity(rows)
    assert [(one["item"], one["daysToFull"], one["perDay"], one["status"], one["enough"]) for one in drawn] == [
        ("E:", 20.0, -3.0, "WARNING", True), ("C:", None, 0.0, "OK", True)]
    assert drawn[0]["text"].startswith("loses 3.00 GB a day") and drawn[0]["days"] == 15
