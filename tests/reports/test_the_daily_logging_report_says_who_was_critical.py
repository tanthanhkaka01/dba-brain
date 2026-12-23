"""The daily logging report says which server and metric made the day's critical samples, and what is new (2.7.0.54, T-5).

On 2026-12-21 it ended *CRITICAL: 15,376*, after two messages listing 250 metric cadences that are the same every day.
Nothing in it said where one of the 15,376 came from, or that anything had changed since the morning before.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from conftest import metric_run

from dbabrain.db import DbaBrainStore
from dbabrain.db.metric_store import MetricStore
from dbabrain.metrics.models import MetricResult
from dbabrain.reports import metrics_reports

CODE = "rp_metric_daily_logging"


class Day:
    def __init__(self, tmp_path, monkeypatch) -> None:
        self.path, self.runs = tmp_path / "store.sqlite", 0
        DbaBrainStore(self.path).initialize()
        self.store = MetricStore(self.path)
        monkeypatch.setattr(metrics_reports, "load_metric_targets", lambda **_: [])

    def samples(self, server: str, code: str, count: int, *, status: str = "CRITICAL", hours_ago: float = 1) -> None:
        at = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
        self.runs += 1
        self.store.insert_results(run_id=metric_run(self.store, self.runs), results=[MetricResult(
            target_id=f"{server}/sqlserver/APP", server_id=server, ip="192.0.2.1", db_type="sqlserver", db_name="APP", metric_code=code,
            metric_item="x", metric_value="1", metric_unit="", status=status, importance=5, message="",
            collected_at=(at - timedelta(seconds=n)).strftime("%Y-%m-%dT%H:%M:%SZ")) for n in range(count)])

    def forget(self) -> None:
        with self.store.connect() as conn:
            conn.execute("DELETE FROM metric_results")

    def report(self) -> str:
        """The morning's report over a day in which something was fine too, as on any node."""
        self.samples("S1", "UPTIME", 1, status="OK")
        answer = metrics_reports.create_metric_report_for_level(sqlite_path=self.path, report_code=CODE, level="logging",
                                                                freshness_seconds=86400)
        with self.store.connect() as conn:
            return str(conn.execute("SELECT report_text FROM reports WHERE report_id = ?", (answer["report_ids"][-1],)).fetchone()[0])


@pytest.fixture
def day(tmp_path, monkeypatch):
    return Day(tmp_path, monkeypatch)


def test_the_metrics_that_made_the_critical_samples_are_named_most_first(day):
    day.samples("S1", "LOCKS", 3)
    day.samples("S2", "DISK", 7)
    day.samples("S1", "CPU", 50, status="OK")
    text = day.report()
    assert "CRITICAL: 10" in text and "[MOST CRITICAL SAMPLES]\n- S2 / DISK: 7\n- S1 / LOCKS: 3" in text
    assert text.index("[RESULT SUMMARY]") < text.index("[MOST CRITICAL SAMPLES]") < text.index("[TRACKING TARGETS]")
    assert "new" not in text and "No longer" not in text, "nothing to compare the first one with"


def test_the_next_report_says_what_is_new_and_what_is_gone(day):
    day.samples("S1", "LOCKS", 3)
    day.samples("S2", "DISK", 7)
    day.report()
    day.forget()
    day.samples("S2", "DISK", 6)
    day.samples("S3", "JOB_FAILED", 1)
    text = day.report()
    assert "- S2 / DISK: 6\n- S3 / JOB_FAILED: 1 - new" in text
    assert "New since the report before (1): S3 / JOB_FAILED" in text and "No longer critical (1): S1 / LOCKS" in text


def test_the_rest_of_a_long_list_is_counted(day):
    for n in range(12):
        day.samples("S1", f"M{n:02d}", 20 - n)
    text = day.report()
    assert "- S1 / M09: 11" in text and "S1 / M10" not in text and "... 19 more of 2 other metrics" in text


def test_a_day_with_nothing_critical_has_no_such_list(day):
    day.samples("S1", "CPU", 5, status="OK")
    text = day.report()
    assert "CRITICAL: 0" in text and "[MOST CRITICAL SAMPLES]" not in text


def test_the_cadences_are_a_line_an_engine_and_not_one_a_metric(day):
    day.samples("S1", "INSTANCE_STATUS", 5, status="OK")
    day.samples("S1", "DATABASE_STATUS", 5, status="OK")
    text = day.report()
    [line] = [line for line in text.split("[TRACKING METRICS]")[1].splitlines() if line.strip()]
    assert line.startswith("SQLServer: 3 metrics - ") and "every" in line and "INSTANCE_STATUS" not in line
