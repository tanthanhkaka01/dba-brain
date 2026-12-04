"""Every metric sample, live or archived, reads as one relation - and the archive is indexed for that read.

Rows older than the archive window move from metric_results to metric_results_archive. A question about a day
months back - what blocked the server on 7 October - is answered only there, and in the Claude bench's round 2
every agent UNIONed the two tables by hand; one such SELECT took 44 s on a 50 M-row archive indexed only by
collected_at. metric_results_all is the union, and the archive gets the (server_id, metric_code, collected_at)
index the live table has. On a store made before, `db archive-index --apply` builds both without holding writes.
"""

from __future__ import annotations

import sqlite3

from dbabrain.db import cli as db_cli
from dbabrain.db import metric_store as M


def _row(conn, table, result_id, collected_at, extra=""):
    columns = "result_id, run_id, server_id, metric_code, status, collected_at" + (", archived_at" if extra else "")
    values = (result_id, 1, "S1", "LOCK_BLOCKING_SESSIONS", "CRITICAL", collected_at) + ((extra,) if extra else ())
    conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({', '.join('?' * len(values))})", values)


def test_a_new_store_reads_live_and_archived_samples_as_one(tmp_path):
    path = tmp_path / "store.sqlite"
    M.MetricStore(path).initialize()
    with sqlite3.connect(path) as conn:
        _row(conn, "metric_results", 2, "2026-12-03T01:00:00Z")
        _row(conn, "metric_results_archive", 1, "2026-10-07T08:40:00Z", extra="2026-11-07T00:00:00Z")
        rows = conn.execute(f"SELECT result_id, archived_at FROM {M.HISTORY_VIEW} ORDER BY collected_at").fetchall()
    assert rows == [(1, "2026-11-07T00:00:00Z"), (2, None)]


def test_a_new_store_indexes_the_archive_by_server_metric_and_time(tmp_path):
    path = tmp_path / "store.sqlite"
    M.MetricStore(path).initialize()
    with sqlite3.connect(path) as conn:
        columns = [row[2] for row in conn.execute(f'PRAGMA index_info("{M.ARCHIVE_HISTORY_INDEX}")')]
    assert columns == ["server_id", "metric_code", "collected_at"]


def test_archive_index_reports_first_and_builds_only_with_apply(tmp_path, monkeypatch, capsys):
    path = tmp_path / "store.sqlite"
    M.MetricStore(path).initialize()
    with sqlite3.connect(path) as conn:
        conn.execute(f"DROP INDEX {M.ARCHIVE_HISTORY_INDEX}")
        conn.execute(f"DROP VIEW {M.HISTORY_VIEW}")
    target = M.MetricStore(path).target
    monkeypatch.setattr(db_cli, "_active_target", lambda args: (None, target))

    assert db_cli.main(["archive-index"]) == 0
    assert "missing" in capsys.readouterr().out
    with sqlite3.connect(path) as conn:
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (M.HISTORY_VIEW,)).fetchall()

    assert db_cli.main(["archive-index", "--apply"]) == 0
    assert "built" in capsys.readouterr().out
    with sqlite3.connect(path) as conn:
        names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('index', 'view')")}
    assert {M.ARCHIVE_HISTORY_INDEX, M.HISTORY_VIEW} <= names

    assert db_cli.main(["archive-index"]) == 0
    assert "present" in capsys.readouterr().out


def test_the_postgresql_view_replaces_itself_and_the_sqlite_one_is_created_once():
    assert M.history_view_sql(sqlite=False).startswith(f"CREATE OR REPLACE VIEW {M.HISTORY_VIEW} AS")
    assert M.history_view_sql(sqlite=True).startswith(f"CREATE VIEW IF NOT EXISTS {M.HISTORY_VIEW} AS")
