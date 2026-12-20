"""SLA counts its minutes from one index, without reading metric_results itself.

``SlaStore.minute_counts`` and ``minute_details`` read target_id, status, error_type and the minute of each sample in
a policy's window. Through ``ix_metric_results_server_metric_time`` PostgreSQL found the rows in the index and then
fetched every one of them from the table: 280 thousand rows over 23 GB for one 30-day policy, 22.6 s, and the SLA
pass, every five minutes, took 211 s on average (ORD 559, 2026-12-16). ``ix_metric_results_server_metric_time_status``
holds those columns too, so the plan never touches the table - SQLite's planner says so as "COVERING INDEX".
"""

import sqlite3

from dbabrain.db.sla_store import SlaStore
from dbabrain.metrics.storage import MetricStore


class _Recording:
    def __init__(self, conn, seen):
        self._conn, self._seen = conn, seen

    def __enter__(self):
        self._inner = self._conn.__enter__()
        return self

    def __exit__(self, *exc):
        return self._conn.__exit__(*exc)

    def execute(self, sql, params=()):
        self._seen.append((sql, list(params)))
        return self._inner.execute(sql, params)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def _plans(tmp_path, call) -> list[str]:
    path = tmp_path / "runtime.sqlite"
    MetricStore(path).initialize()
    store = SlaStore(path)
    seen: list[tuple[str, list]] = []
    real = store.connect
    store.connect = lambda: _Recording(real(), seen)
    call(store)
    minutes = [(sql, params) for sql, params in seen if "FROM metric_results" in sql and "collected_at" in sql]
    assert minutes, "no read of metric_results was seen"
    with sqlite3.connect(path) as conn:
        return [" | ".join(str(row[-1]) for row in conn.execute("EXPLAIN QUERY PLAN " + sql, params))
                for sql, params in minutes]


SCOPE = {"server_ids": ("srv-a", "srv-b"), "metric_codes": ("INSTANCE_STATUS",), "good_statuses": ("OK",),
         "excluded_error_types": ("CONNECTION",)}


def test_minute_counts_reads_the_covering_index_only(tmp_path):
    plans = _plans(tmp_path, lambda store: store.minute_counts(
        **SCOPE, window_end="2026-12-16T07:00:00Z", window_starts={"policy": "2026-11-16T07:00:00Z"}))

    assert all("COVERING INDEX ix_metric_results_server_metric_time_status" in plan for plan in plans), plans


def test_minute_details_reads_the_covering_index_only(tmp_path):
    plans = _plans(tmp_path, lambda store: store.minute_details(
        **SCOPE, window_start="2026-11-16T07:00:00Z", window_end="2026-12-16T07:00:00Z"))

    assert all("COVERING INDEX ix_metric_results_server_metric_time_status" in plan for plan in plans), plans
