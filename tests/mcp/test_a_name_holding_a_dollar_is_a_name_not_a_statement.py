"""A name that holds ``$`` or ``#``, or opens with ``@`` or ``#``, is a name - not the statement its last part spells
(2.1, item 1.524).

Read on 2026-12-09 by the operator's MCP session: ``run-select`` refused ``SELECT * FROM v$lock`` with *LOCK is not
allowed*. The read-only check matched its words with ``\b``, which takes the ``$`` of Oracle's ``v$lock`` for the end
of a word, so the dynamic view every DBA reads to find a blocker was refused as the ``LOCK`` statement. Oracle and
MySQL names hold ``$`` and ``#`` (``gv$lock``, ``x$ksppi``); SQL Server's ``@variable`` and ``#temp`` tables open with
them. Those are names; the statements and hints the check exists for are still refused.
"""

from __future__ import annotations

import pytest

from dbabrain.lib.mcp_tools import read_only_request
from dbabrain.lib.read_only_sql import ReadOnlyRefusal, read_only_sql


@pytest.mark.parametrize("sql", [
    "SELECT * FROM v$lock",
    "select sid, type, lmode, request, block from v$lock where block = 1",
    "SELECT s.sid, s.username FROM v$session s JOIN v$lock l ON l.sid = s.sid WHERE l.block > 0",
    "SELECT inst_id, sid FROM gv$lock",
    "SELECT * FROM v$locked_object",
    "SELECT ksppinm FROM x$ksppi WHERE ksppinm LIKE '%lock%'",
    "SELECT * FROM v$tablock_stats",
    "SELECT * FROM #lock",
    "SELECT @lock",
])
def test_an_oracle_view_or_a_sql_server_temp_name_is_read(sql):
    assert read_only_sql(sql) == sql


def test_the_mcp_read_half_runs_it():
    assert read_only_request({"server_id": "ACME-192-0-2-10", "sql_text": "SELECT * FROM v$lock"}, "oracle")


@pytest.mark.parametrize("sql, word", [
    ("SELECT * FROM t LOCK IN SHARE MODE", "LOCK"),
    ("SELECT * FROM t FOR UPDATE", "UPDATE"),
    ("SELECT * FROM t WITH (TABLOCK)", "TABLOCK"),
    ("SELECT * FROM v$lock FOR UPDATE", "UPDATE"),
])
def test_the_statements_and_hints_it_exists_for_are_still_refused(sql, word):
    with pytest.raises(ReadOnlyRefusal, match=f"^{word} is not allowed"):
        read_only_sql(sql)
