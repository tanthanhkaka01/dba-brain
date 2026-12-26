"""A report somebody asks for in a chat takes no alert away from the scheduled ones.

The report of every level at once (``/spbot_report_hourly_metrics``, ``create-metrics-reports``) reads the newest collection of
each metric. It then marked every older row of those metrics as told, though none of them stood in its text. The scheduled
critical report reads what is not marked, so a blocking that had ended one collection before was told by nobody: the person who
asked saw *none blocked*, and the chat that is there for alerts got nothing.

What a report told is marked by ``result_id``, here as in the scheduled ones.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from conftest import metric_run

from dbabrain.db import DbaBrainStore, restart_notice
from dbabrain.lib import data_sources
from dbabrain.metrics.models import MetricResult
from dbabrain.metrics.storage import MetricStore
from dbabrain.reports import metrics_reports as mr

SERVER = "ACME-192-0-2-10"
ENDED, NOW = "43 sessions blocked by 77", "no session is blocked"


@pytest.fixture
def path(estate, tmp_path, monkeypatch):
    estate.also_redirect("dbabrain.reports.metrics_reports.DEFAULT_DATA_DIR")
    estate.db_instances(estate.instance(server_id=SERVER, ip="192.0.2.10", metrics={"enabled": True}))
    monkeypatch.setattr(mr, "_collect_only_metric_codes", lambda: set())
    monkeypatch.setattr(mr, "load_metric_targets", lambda **_: [])
    monkeypatch.setattr(data_sources, "restart_notice_hours", lambda data_dir=None: 24.0)
    restart_notice.forget()
    yield tmp_path / "runtime.sqlite"
    restart_notice.forget()


def _store(path, *rows: tuple[str, int, str]) -> None:
    """``(status, minutes ago, message)`` of one metric of one server."""
    def at(minutes: int) -> str:
        return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")

    metrics = MetricStore(path)
    metrics.insert_results(run_id=metric_run(metrics, 1), results=[
        MetricResult(target_id=f"{SERVER}/sqlserver/SALESDB", server_id=SERVER, ip="192.0.2.10", db_type="sqlserver",
                     db_name="SALESDB", metric_code="LOCK_BLOCKING_SESSIONS", metric_item="spid 77", metric_value="1",
                     metric_unit=None, status=status, importance=5, message=message, collected_at=at(minutes))
        for status, minutes, message in rows])


def _scheduled(path, level: str = "critical") -> list[str]:
    """The texts one pass of the scheduled report of ``level`` makes."""
    made = mr.create_metric_report_for_level(sqlite_path=path, report_code=f"rp_metric_hourly_{level}", level=level,
                                             freshness_seconds=900, unreported_only=True)
    return [text for number, text in _texts(path).items() if number in made["report_ids"]]


def _texts(path) -> dict[int, str]:
    return {int(row["report_id"]): str(row["report_text"]) for row in DbaBrainStore(path).fetch_reports_for_push(limit=50)}


def test_a_critical_that_ended_before_the_newest_collection_is_still_told_by_the_schedule(path):
    _store(path, ("CRITICAL", 8, ENDED), ("OK", 3, NOW))

    asked = mr.create_metrics_reports(sqlite_path=path)
    shown = " ".join(_texts(path).values())
    [alert] = _scheduled(path)

    assert asked["created"] == 1 and ENDED not in shown, "the report asked for has only the newest collection"
    assert ENDED in alert


def test_what_the_report_showed_is_not_told_a_second_time(path):
    _store(path, ("CRITICAL", 3, ENDED))

    asked = mr.create_metrics_reports(sqlite_path=path)

    assert asked["marked_daily_report_rows"] == 1 and any(ENDED in text for text in _texts(path).values())
    assert _scheduled(path) == []


def test_asked_again_with_nothing_new_it_marks_nothing_either(path):
    """The second time it has nothing to say, and it swept the older rows away all the same."""
    _store(path, ("CRITICAL", 8, ENDED), ("OK", 3, NOW))
    mr.create_metrics_reports(sqlite_path=path)

    again = mr.create_metrics_reports(sqlite_path=path)

    assert (again["created"], again["marked_daily_report_rows"]) == (0, 0)
    assert len(_scheduled(path)) == 1
