"""One statement to PostgreSQL, so that the server itself refuses a second one (2.7.0.33).

pg8000 sends a statement with no values by the simple protocol, which runs every statement in the text it is given: a
text the checks here took for one SELECT and PostgreSQL for four ran all four, a COMMIT among them. With values it uses
the extended protocol, whose Parse message takes one statement (*cannot insert multiple commands into a prepared
statement*). This sends a text by the extended protocol without values, so the promise *one statement* no longer rests on
this side reading SQL exactly as PostgreSQL does. Found by the review of 2026-12-22.

Pure but for the cursor it is handed. Any other driver's cursor runs its own ``execute``.
"""

from __future__ import annotations

from typing import Any


def execute_one_statement(cursor: Any, sql: str) -> None:
    """``cursor.execute(sql)`` that PostgreSQL refuses when ``sql`` is more than one statement."""
    if type(cursor).__module__.split(".")[0] != "pg8000":
        cursor.execute(sql)
        return
    # pg8000 decides by the number of values and offers no word for this: what follows is its Cursor.execute
    # (legacy.py) with the other of its two ways. Held by tests/lib/test_postgresql_is_sent_one_statement.py.
    connection = cursor._c
    if not connection._in_transaction and not connection.autocommit:
        connection.execute_simple("begin transaction")
    cursor._context = connection.execute_unnamed(sql)
    cursor._row_iter = iter([] if cursor._context.rows is None else cursor._context.rows)
    cursor._input_oids = ()


__all__ = ["execute_one_statement"]
