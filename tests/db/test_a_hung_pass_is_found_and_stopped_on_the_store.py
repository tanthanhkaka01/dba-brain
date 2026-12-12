"""Each store session says which dbabrain process it is, and one of them can be stopped with a typed yes.

G-11 (2.1): on 2026-12-08 four metrics passes hung on the store and were stopped by PID on the worker, by hand -
store-query refuses pg_cancel_backend (read-only, rightly), and every process connected under one
application_name, so nothing on the store said which backend was which pass. The estate's store database is
shared with other applications: theirs are listed, never stopped.
"""

from __future__ import annotations

import pytest

from dbabrain.db import store_sessions as S


def test_a_session_is_named_by_its_app_and_process_within_postgresqls_63_bytes():
    assert S.session_name("dbabrain", app="metrics", pid=2646429) == "dbabrain:metrics:2646429"
    assert len(S.session_name("x" * 80, app="metrics", pid=1).encode()) == 63


def test_the_name_reads_back_and_a_prefix_match_still_finds_every_session():
    named = S.parse_session_name("dbabrain:metrics:2646429", "dbabrain")
    assert named == {"ours": True, "app": "metrics", "process_pid": 2646429}
    assert S.parse_session_name("dbabrain", "dbabrain") == {"ours": True, "app": "", "process_pid": None}
    assert S.parse_session_name("daily-assists", "dbabrain")["ours"] is False


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


class _Conn:
    """pg_stat_activity with one metrics pass and one other application's session."""

    def __init__(self):
        self.signalled = []
        self.activity = {
            11: {"pid": 11, "application_name": "dbabrain:metrics:500", "state": "active",
                 "query": "UPDATE metric_results SET ..."},
            12: {"pid": 12, "application_name": "daily-assists", "state": "idle", "query": "COMMIT"},
        }

    def execute(self, sql, params=()):
        if "pg_cancel_backend" in sql or "pg_terminate_backend" in sql:
            self.signalled.append((sql.split("(")[0].split()[-1], params[0]))
            return _Rows([{"done": True}])
        if "WHERE pid = ?" in sql:
            return _Rows([self.activity[params[0]]] if params[0] in self.activity else [])
        if "FROM pg_stat_activity" in sql:
            return _Rows([{**row, "client": "10.0.0.5", "wait_type": "", "wait_event": "", "xact_start": None,
                           "query_start": None, "query_seconds": 900} for row in self.activity.values()])
        raise AssertionError(sql)


def test_sessions_are_listed_with_the_running_job_their_process_belongs_to():
    sessions = S.store_sessions(_Conn(), base="dbabrain", running_jobs=[
        {"log_id": 7, "job_code": "APP-METRICS", "started_at": "2026-12-08T04:41:00Z", "pid": 500}])
    metrics = next(item for item in sessions if item["pid"] == 11)
    assert metrics["app"] == "metrics" and metrics["job"]["job_code"] == "APP-METRICS"
    assert next(item for item in sessions if item["pid"] == 12)["ours"] is False


def test_only_dbabrains_own_session_is_stopped():
    conn = _Conn()
    result = S.stop_session(conn, 11, base="dbabrain")
    assert result["signalled"] and result["action"] == "pg_cancel_backend" and conn.signalled == [("pg_cancel_backend", 11)]
    with pytest.raises(S.SessionRefused, match="not a dbabrain session"):
        S.stop_session(conn, 12, base="dbabrain")
    with pytest.raises(S.SessionRefused, match="no session"):
        S.stop_session(conn, 99, base="dbabrain")
    S.stop_session(conn, 11, base="dbabrain", terminate=True)
    assert conn.signalled[-1] == ("pg_terminate_backend", 11)
