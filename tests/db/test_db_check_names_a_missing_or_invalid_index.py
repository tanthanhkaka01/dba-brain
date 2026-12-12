"""`db.cli check` compares the indexes the code declares with the live store's, and names each gap.

G-08 (2.1): on 2026-12-08 the first new metric in weeks stopped every metric for 15 minutes - a query
scanned all of metric_results because an index two docstrings named had never been declared. A missing
index, or one a stopped CREATE INDEX CONCURRENTLY left INVALID (kept, never used), is found by its cost
unless something compares the two.
"""

import sqlite3

from dbabrain.db import index_check


def test_every_declared_index_names_one_table():
    declared = index_check.declared_indexes()
    assert len(declared) > 50
    assert declared["ix_metric_results_target_metric_time"] == "metric_results"
    # Built by archive-index under a name held in a constant, not a literal CREATE INDEX.
    assert declared["ix_metric_results_archive_server_metric_time"] == "metric_results_archive"


def test_a_missing_and_an_invalid_index_are_named_and_an_unmade_table_is_not_a_fault():
    declared = {"ix_a": "t1", "ix_b": "t1", "ix_c": "t1", "ix_d": "t_later"}
    report = index_check.compare(declared, {"ix_a": True, "ix_c": False}, {"t1"})
    assert report["present"] == 1
    assert report["missing"] == [{"index": "ix_b", "table": "t1"}]
    assert report["invalid"] == [{"index": "ix_c", "table": "t1"}]
    assert report["table_not_made"] == [{"index": "ix_d", "table": "t_later"}]


def test_a_sqlite_store_is_read_for_its_indexes_and_tables(tmp_path):
    conn = sqlite3.connect(tmp_path / "s.sqlite")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE metric_results (target_id TEXT, metric_code TEXT, collected_at TEXT)")
    conn.execute("CREATE INDEX ix_metric_results_target_metric_time ON metric_results (target_id, metric_code)")
    live, tables = index_check.live_indexes(conn, sqlite=True)
    assert live == {"ix_metric_results_target_metric_time": True} and tables == {"metric_results"}
    report = index_check.compare(index_check.declared_indexes(), live, tables)
    assert "ix_metric_results_target_metric_time" not in {entry["index"] for entry in report["missing"]}
    assert {entry["table"] for entry in report["missing"]} == {"metric_results"}
