"""The command line reads the runtime store the way MCP does: one SELECT, rolled back, capped, refused otherwise.

Claude bench round 2 (2026-12-03) asked agents history questions - what blocked the server on a day in October -
whose answers are only in the store. The MCP agent had store-query; the CLI agent had no way to the rows but the
ready-made reports. Both now go through dbabrain.db.read_only_query with the limits of data/mcp_tools.json.
"""

import json
import sqlite3

from dbabrain.db import cli as db_cli


class _Noop:
    """The store a second call in one test finds already built."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, *args):
        return None

    def executemany(self, *args):
        return None


class _Target:
    is_sqlite = True

    def __init__(self, path):
        self.path = path

    def connect(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn


def _run(monkeypatch, capsys, tmp_path, command, request, *, max_rows=500):
    db = tmp_path / "store.sqlite"
    with sqlite3.connect(db) if not db.exists() else _Noop() as conn:
        conn.execute("CREATE TABLE metric_results (server_id TEXT, status TEXT)")
        conn.executemany("INSERT INTO metric_results VALUES (?, ?)", [("S1", "CRITICAL")] * 5)
        conn.execute("CREATE TABLE web_users (name TEXT)")
    monkeypatch.setattr(db_cli, "_active_target", lambda args: (None, _Target(str(db))))
    monkeypatch.setattr(db_cli, "_store_read_settings", lambda: (max_rows, 30, ("web_users",)))
    code = db_cli.main([command, json.dumps(request)])
    return code, json.loads(capsys.readouterr().out)


def test_a_select_answers_its_rows_and_says_when_it_was_cut(monkeypatch, capsys, tmp_path):
    code, answer = _run(monkeypatch, capsys, tmp_path, "store-query",
                        {"sql": "SELECT server_id, status FROM metric_results", "max_rows": 3})
    assert code == 0 and answer["success"]
    assert answer["data"]["row_count"] == 3 and answer["data"]["truncated"] is True


def test_the_row_cap_of_the_settings_wins_over_a_larger_ask(monkeypatch, capsys, tmp_path):
    _, answer = _run(monkeypatch, capsys, tmp_path, "store-query",
                     {"sql": "SELECT * FROM metric_results", "max_rows": 1000}, max_rows=2)
    assert answer["data"]["row_count"] == 2


def test_a_write_and_a_blocked_table_are_refused(monkeypatch, capsys, tmp_path):
    _, answer = _run(monkeypatch, capsys, tmp_path, "store-query", {"sql": "DELETE FROM metric_results"})
    assert not answer["success"] and "SELECT" in answer["error"]
    _, answer = _run(monkeypatch, capsys, tmp_path, "store-query", {"sql": "SELECT * FROM web_users"})
    assert not answer["success"] and "web_users" in answer["error"]


def test_the_schema_lists_the_tables_without_the_blocked_one(monkeypatch, capsys, tmp_path):
    _, answer = _run(monkeypatch, capsys, tmp_path, "store-schema", {})
    assert answer["success"] and "metric_results" in answer["data"]["tables"]
    assert "web_users" not in answer["data"]["tables"]


def test_a_guessed_column_is_answered_with_the_columns_the_table_has(monkeypatch, capsys, tmp_path):
    """G-23 (2.1): an agent guessed backup_type and id on backup_files twice; the answer now names the real ones."""
    _, answer = _run(monkeypatch, capsys, tmp_path, "store-query",
                     {"sql": "SELECT backup_type FROM metric_results m JOIN metric_results n ON 1 = 1"})
    assert not answer["success"]
    assert "no such column" in answer["error"] and "metric_results: server_id, status" in answer["error"]


def test_a_guessed_column_names_only_the_tables_the_statement_reads(monkeypatch, capsys, tmp_path):
    """A blocked table never gets this far (read_only_sql refuses it first), and no other table is listed."""
    _, answer = _run(monkeypatch, capsys, tmp_path, "store-query", {"sql": "SELECT nope FROM metric_results"})
    assert "metric_results: server_id, status" in answer["error"] and "web_users" not in answer["error"]
