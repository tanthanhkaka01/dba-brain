"""The level reports' sweep marks the rows that fell out of the window, not every unmarked row ever stored.

The warning and critical reports run every three minutes over a fifteen-minute window, and after each one the
rows of its scope older than the window were marked "reported" so a later fetch would not bring them back. That
UPDATE had no lower bound: on the worker it read every unmarked row of the store - 8.9 million over 30 days, most
of codes no report takes, so never marked and read again - for ~50 s a pass (ORD 559, 2026-12-16). A row older
than the window is never fetched again anyway; the sweep is bounded to one window below the cutoff.
"""

from conftest import metric_run

from dbabrain.db import DbaBrainStore
from dbabrain.metrics.models import MetricResult
from dbabrain.metrics.storage import MetricStore


def _seed(tmp_path, *moments: str):
    path = tmp_path / "runtime.sqlite"
    store = MetricStore(path)
    store.insert_results(run_id=metric_run(store, 1), results=[
        MetricResult(target_id="server/sqlserver/db", server_id="server", ip="127.0.0.1", db_type="sqlserver",
                     db_name="db", metric_code="INSTANCE_STATUS", metric_item=f"item{n}", metric_value="1",
                     metric_unit=None, status="OK", importance=1, message="m", collected_at=moment)
        for n, moment in enumerate(moments)])
    return path


def _marked(path) -> dict[str, bool]:
    store = DbaBrainStore(path)
    with store.connect() as conn:
        rows = conn.execute("SELECT collected_at, daily_report_created FROM metric_results").fetchall()
    return {str(row["collected_at"]): bool(row["daily_report_created"]) for row in rows}


def test_the_sweep_marks_only_the_rows_between_its_lower_and_upper_bound(tmp_path):
    path = _seed(tmp_path, "2026-12-01T00:00:00Z", "2026-12-16T06:50:00Z", "2026-12-16T07:10:00Z")

    marked = DbaBrainStore(path).mark_metric_daily_report_created_for_scope(
        metric_codes={"INSTANCE_STATUS"}, target_ids={"server/sqlserver/db"},
        collected_at_lte="2026-12-16T07:00:00Z", collected_at_gte="2026-12-16T06:45:00Z")

    assert marked == 1
    assert _marked(path) == {"2026-12-01T00:00:00Z": False, "2026-12-16T06:50:00Z": True,
                             "2026-12-16T07:10:00Z": False}


def test_a_sweep_without_a_lower_bound_marks_nothing(tmp_path):
    """It reached back to the first row ever stored, and the report a person asks for used it so: every finding it had not
    shown was marked as told."""
    path = _seed(tmp_path, "2026-12-01T00:00:00Z", "2026-12-16T06:50:00Z")

    marked = DbaBrainStore(path).mark_metric_daily_report_created_for_scope(
        metric_codes={"INSTANCE_STATUS"}, target_ids={"server/sqlserver/db"},
        collected_at_lte="2026-12-16T07:00:00Z", collected_at_gte="")

    assert marked == 0 and not any(_marked(path).values())
