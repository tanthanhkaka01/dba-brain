"""The newest row of each (target, metric) is read through an index of its own - never a table scan.

Which metric is due is decided from the newest row of every (target, metric) pair
(``MetricStore.latest_result_times``). Its docstring, and ``rebuild_target_health``'s comment, both
said ``metric_results`` had an index on ``(target_id, metric_code, collected_at)``; none was ever
declared. PostgreSQL answered each pair by walking ``ix_metric_results_collected_at`` backwards,
which is instant while every pair has a recent row - and a scan of the whole table (~15 million
rows) for a pair that has none. On 2026-12-05 the first new metric in weeks (INSTANCE_CLOCK) held
all four metrics passes on the worker for 13 minutes on that query, and no metric was collected.
"""

from __future__ import annotations

from dbabrain.db import metric_store, store_schema
from dbabrain.db.metric_store import MetricStore

COLUMNS = ("target_id", "metric_code", "collected_at")


def _declared(sql: str) -> bool:
    flat = " ".join(sql.split())
    return "ix_metric_results_target_metric_time ON metric_results(target_id, metric_code, collected_at)" in flat


def test_both_schemas_declare_the_index_the_due_check_reads():
    assert _declared(metric_store.SCHEMA_SQL)
    import inspect

    assert _declared(inspect.getsource(store_schema))


def test_a_new_store_has_it(tmp_path):
    store = MetricStore(tmp_path / "metrics.sqlite")
    store.initialize()
    with store.connect() as conn:
        names = {row["name"] for row in conn.execute("PRAGMA index_list('metric_results')")}
        assert "ix_metric_results_target_metric_time" in names
        columns = tuple(row["name"] for row in conn.execute("PRAGMA index_info('ix_metric_results_target_metric_time')"))
    assert columns == COLUMNS


def test_the_schema_version_moves_so_an_existing_store_gets_it():
    """A PostgreSQL store runs the DDL only when the version it recorded is older."""
    assert metric_store.METRIC_SCHEMA_VERSION >= 4
