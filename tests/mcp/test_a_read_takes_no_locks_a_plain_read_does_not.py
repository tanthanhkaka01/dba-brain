"""A read a model writes takes no lock a plain read does not (2.1, 2026-12-09).

``run-sql``'s read half, the Telegram assistant and the store query all hold a statement to
``lib.read_only_sql``: one SELECT, no word or function that writes, and a rollback at the end. Read that day,
``SELECT * FROM t WITH (UPDLOCK, HOLDLOCK)`` passed - it writes nothing, so nothing stopped it - and it holds
update locks until the run's rollback. A long read like that on production blocks the application behind it,
the way a by-hand job once blocked 53 sessions on a production engine. The lock hints are refused, in the SELECT and in a
variable's declaration before it; the hints that take no more than a read does still run, and the words in a
string or inside a longer name are no refusal.
"""

from __future__ import annotations

import pytest

from dbabrain.lib.mcp_tools import read_only_request
from dbabrain.lib.read_only_sql import ReadOnlyRefusal, read_only_sql


@pytest.mark.parametrize("sql, hint", [
    ("SELECT * FROM dbo.orders WITH (UPDLOCK, HOLDLOCK) WHERE id = 1", "UPDLOCK"),
    ("SELECT * FROM dbo.orders WITH (HOLDLOCK)", "HOLDLOCK"),
    ("SELECT * FROM dbo.orders WITH (XLOCK, ROWLOCK)", "XLOCK"),
    ("SELECT COUNT(*) FROM dbo.orders WITH (TABLOCK)", "TABLOCK"),
    ("SELECT * FROM dbo.orders (TABLOCKX)", "TABLOCKX"),
    ("SELECT * FROM dbo.orders WITH (SERIALIZABLE)", "SERIALIZABLE"),
    ("SELECT * FROM dbo.orders WITH (REPEATABLEREAD)", "REPEATABLEREAD"),
    ("SELECT * FROM orders FOR SHARE", "FOR SHARE"),
    ("SELECT * FROM orders FOR KEY SHARE NOWAIT", "FOR KEY SHARE"),
    ("select * from orders for   share", "FOR SHARE"),
])
def test_a_lock_hint_is_refused_by_name(sql, hint):
    with pytest.raises(ReadOnlyRefusal, match=f"^{hint} is not allowed - it takes locks"):
        read_only_sql(sql)


def test_a_lock_hint_in_a_declaration_before_the_select_is_refused_too():
    with pytest.raises(ReadOnlyRefusal, match="XLOCK is not allowed"):
        read_only_request({"sql_text": "DECLARE @n int = (SELECT COUNT(*) FROM t WITH (XLOCK)); SELECT @n"})


@pytest.mark.parametrize("sql", [
    "SELECT * FROM dbo.orders WITH (NOLOCK)",
    "SELECT * FROM dbo.orders WITH (READPAST)",
    "SELECT * FROM dbo.orders WITH (ROWLOCK)",
    "SELECT request_mode FROM sys.dm_tran_locks WHERE request_mode IN ('U', 'X') AND resource_type <> 'UPDLOCK'",
    "SELECT is_serializable, holdlock_count, tablock_wait FROM ops.lock_stats",
    "SELECT CASE transaction_isolation_level WHEN 4 THEN 'SERIALIZABLE' END FROM sys.dm_exec_sessions",
    "SELECT * FROM orders -- WITH (UPDLOCK) was tried here",
    "SELECT shared, share_count FROM orders",
])
def test_a_plain_read_still_runs(sql):
    assert read_only_sql(sql) == sql


def test_the_mcp_read_half_refuses_it_before_anything_runs():
    with pytest.raises(ReadOnlyRefusal, match="UPDLOCK"):
        read_only_request({"server_id": "ACME-192-0-2-10", "sql_text": "SELECT * FROM t WITH (UPDLOCK)"})
