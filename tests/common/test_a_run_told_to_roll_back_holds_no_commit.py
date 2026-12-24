"""`run-sql` that is not told to commit refuses a text with a COMMIT in it, before it connects.

It rolled back at its end and answered `committed: false`, and the COMMIT in the middle had kept what ran before it: an
answer that was not true, on a run people use to try a change. The text is read as its engine reads it, so a column named
for a commit, a comment and a string are none; a script that manages its own transactions says `autocommit`.
"""

from __future__ import annotations

import pytest

from dbabrain.common import sql_run
from dbabrain.lib.sql_reading import commits

HOLDS = [
    ("sqlserver", "UPDATE t SET a = 1; COMMIT; SELECT 1"),
    ("sqlserver", "UPDATE t SET a = 1\nGO\ncommit tran\nGO\nSELECT 1"),
    ("sqlserver", "SELECT 1COMMIT"),
    ("postgresql", "UPDATE t SET a = 1; END; SELECT 1"),
    ("postgresql", "UPDATE t SET a = 1; END"),
    ("oracle", "BEGIN UPDATE t SET a = 1; COMMIT; END;"),
    ("mysql", "UPDATE t SET a = 1; commit"),
    ("sqlserver", "SELECT 'an open string COMMIT"),
    ("an-engine-nobody-knows", "COMMIT"),
]
HOLDS_NONE = [
    ("sqlserver", "SELECT commit_date, [commit], \"commit\" FROM t -- COMMIT\n/* COMMIT */ WHERE a = 'COMMIT'"),
    ("sqlserver", "SELECT 1 AS a INTO #t; SELECT * FROM #t"),
    ("sqlserver", "SELECT CASE WHEN a = 1 THEN 2 END FROM t"),
    ("postgresql", "SELECT CASE WHEN a = 1 THEN 2 END; SELECT 1"),
    ("postgresql", "CREATE FUNCTION f() RETURNS int BEGIN ATOMIC SELECT 1; END; SELECT f()"),
    ("postgresql", "DO $$ BEGIN PERFORM 1; END $$"),
    ("an-engine-nobody-knows", "SELECT 1"),
]


@pytest.mark.parametrize("engine, sql", HOLDS)
def test_a_text_that_commits_is_told(engine, sql):
    assert commits(sql, engine)


@pytest.mark.parametrize("engine, sql", HOLDS_NONE)
def test_a_text_that_only_says_the_word_is_not(engine, sql):
    assert not commits(sql, engine)


def _request(**more):
    return {"connection": {"db_type": "sqlserver", "host": "192.0.2.10", "port": 1433, "username": "u", "password": "p"},
            "target": "MADE-UP", "sql_text": "UPDATE t SET a = 1; COMMIT; SELECT 1", **more}


class _Reached(Exception):
    pass


@pytest.fixture(autouse=True)
def _no_server(monkeypatch):
    def reached(*_args, **_kw):
        raise _Reached

    monkeypatch.setattr(sql_run, "connect_target", reached)


def test_the_run_is_refused_before_it_connects_and_says_what_to_state():
    with pytest.raises(sql_run.SqlRunError, match="holds a COMMIT.*say commit: true.*or autocommit: true"):
        sql_run.run_sql(_request())


@pytest.mark.parametrize("stated", [{"commit": True}, {"autocommit": True}, {"sql_text": "UPDATE t SET a = 1"}])
def test_a_run_that_says_what_it_keeps_goes_on(stated):
    with pytest.raises(_Reached):
        sql_run.run_sql(_request(**stated))
