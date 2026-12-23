"""PostgreSQL is sent one statement, and refuses a second one itself (2.7.0.33).

Why it matters: pg8000 sends a text with no values by the simple protocol, which runs every statement in it, a COMMIT too.
The review of 2026-12-22 wrote texts the checks here read as one SELECT and PostgreSQL as four. The checks were mended,
and this holds when the next such text is found: the extended protocol's Parse takes one statement.

pg8000 has no word for it, so ``execute_one_statement`` uses its two inner calls: a release that renames them fails here.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dbabrain.lib.pg_one_statement import execute_one_statement

TEXT = "SELECT 1; DROP TABLE t"


def _pg_cursor(*, in_transaction, autocommit):
    legacy = pytest.importorskip("pg8000.legacy")
    sent = []
    connection = SimpleNamespace(
        _in_transaction=in_transaction, autocommit=autocommit,
        execute_simple=lambda text: sent.append(("simple", text)),
        execute_unnamed=lambda text: sent.append(("one", text)) or SimpleNamespace(rows=[[1], [2]], columns=[{"name": "n"}]))
    cursor = legacy.Cursor(connection)
    return cursor, sent


def test_a_text_goes_by_the_protocol_that_takes_one_statement():
    cursor, sent = _pg_cursor(in_transaction=True, autocommit=False)
    execute_one_statement(cursor, TEXT)
    assert sent == [("one", TEXT)]
    assert [list(row) for row in cursor.fetchall()] == [[1], [2]]


def test_the_transaction_is_opened_as_pg8000_opens_it():
    cursor, sent = _pg_cursor(in_transaction=False, autocommit=False)
    execute_one_statement(cursor, TEXT)
    assert sent == [("simple", "begin transaction"), ("one", TEXT)]
    cursor, sent = _pg_cursor(in_transaction=False, autocommit=True)
    execute_one_statement(cursor, TEXT)
    assert sent == [("one", TEXT)]


def test_the_driver_still_has_the_calls_this_uses():
    core = pytest.importorskip("pg8000.core")
    assert callable(core.CoreConnection.execute_unnamed) and callable(core.CoreConnection.execute_simple)


def test_another_engines_cursor_runs_its_own_execute():
    ran = []

    class Cursor:
        def execute(self, text):
            ran.append(text)

    execute_one_statement(Cursor(), TEXT)
    assert ran == [TEXT]
