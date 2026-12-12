"""`db.cli build-index` builds one index the code declares, with the code's own statement, and says so.

G-10 (2.1): on 2026-12-08 the index whose absence stopped every metric was built with a Python one-liner
opening the store with its own login - store-query is read-only, rightly, and maintenance DDL had no tool
path. A hand-written statement could differ from the declared one, and the next upgrade's IF NOT EXISTS
would keep the wrong one forever; so only a declared index is built, and with its declared text.
"""

import sqlite3

from dbabrain.db import cli as db_cli
from dbabrain.db import index_check


class _Target:
    is_sqlite = True

    def __init__(self, path):
        self.path = path

    def connect(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn


def _run(monkeypatch, tmp_path, *argv):
    db = tmp_path / "store.sqlite"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS metric_results (target_id TEXT, metric_code TEXT, collected_at TEXT)")
    monkeypatch.setattr(db_cli, "_active_target", lambda args: (None, _Target(str(db))))
    return db_cli.main(["build-index", *argv]), db


def test_without_apply_it_only_reports_and_with_apply_it_builds_the_declared_statement(monkeypatch, tmp_path, capsys):
    code, db = _run(monkeypatch, tmp_path, "--name", "ix_metric_results_target_metric_time")
    assert code == 0 and "missing" in capsys.readouterr().out
    with sqlite3.connect(db) as conn:
        assert not conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'").fetchall()

    code, db = _run(monkeypatch, tmp_path, "--name", "ix_metric_results_target_metric_time", "--apply")
    assert code == 0 and "ix_metric_results_target_metric_time: present" in capsys.readouterr().out
    with sqlite3.connect(db) as conn:
        sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'ix_metric_results_target_metric_time'").fetchone()[0]
    assert "(target_id, metric_code, collected_at)" in sql


def test_an_index_the_code_does_not_declare_is_refused(monkeypatch, tmp_path, capsys):
    code, _ = _run(monkeypatch, tmp_path, "--name", "ix_my_own_idea", "--apply")
    assert code == 2 and "not declared" in capsys.readouterr().out


def test_postgresql_builds_it_concurrently_and_keeps_a_partial_where():
    _table, statement = index_check.declared_statement("ux_app_command_requests_pending")
    assert index_check.concurrently(statement) == (
        "CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS ux_app_command_requests_pending "
        "ON app_command_requests (app_command_id) WHERE status = 'pending'")
