"""What ``common.cli run-sql`` answers for one SELECT that ran - for a fake ``spawn`` to answer as the command does.

run-select's answer is held to its model before it is sent (``lib.mcp_select``, 2.7.0.25), so a fake that answered
``{"success": true}`` alone is now refused as the half-answer it is. This is the whole one: the envelope
``common.cli_sql`` writes around what ``common.sql_run`` returns (the direct path) - the rows and counts as the live
call of 2026-12-21 answered them (``SELECT 1 AS one, CAST('2026-12-21' AS date) AS d, @@VERSION AS v`` on SQL Server
2025), and what ``lib.result_format.slim_sql_envelope`` leaves out (how the connection was opened) as sql_run writes
it. The server is the request's, as these tests name one.
"""

from __future__ import annotations

import json
from typing import Any

from dbabrain.lib import response, result_format

#: The live call's columns and its one row.
COLUMNS = ["one", "d", "v"]
ROWS = [[1, "2026-12-21", "Microsoft SQL Server 2025"]]


def run_sql_envelope(request: dict[str, Any]) -> dict[str, Any]:
    """The envelope ``common.cli run-sql`` prints for ``request``, as it ran."""
    server_id = str(request.get("server_id") or request.get("target") or "ACME-192-0-2-10-MSSQL")
    database = str(request.get("database_name") or "master")
    result_set = {"columns": COLUMNS, "rows": ROWS, "row_count": len(ROWS), "truncated": False}
    data = {"ok": True, "server_id": server_id, "database_name": database, "credential_name": "SQL_LOGIN",
            "username": "dba", "target_profile": {"engine": "sqlserver", "major_version": 17},
            "tool": {"tool": "pyodbc", "chosen_by": "default", "reason": "the engine's driver"},
            "columns": COLUMNS, "rows": ROWS, "row_count": len(ROWS), "affected_rows": 0, "truncated": False,
            "result_sets": [result_set], "result_sets_truncated": False, "committed": False, "warnings": []}
    return response.ok("run-sql", message=f"{len(ROWS)} row(s) from {server_id}.{database}", data=data,
                       metrics={"row_count": len(ROWS), "affected_rows": 0, "result_sets": 1})


def run_sql_stdout(request: dict[str, Any]) -> str:
    """What the command prints: the envelope for json, the rendering itself for any other format - as
    ``common.cli_sql`` does, through the same renderer (an xlsx's report of the workbook, which is not written)."""
    fmt = str(request.get("format") or "json")
    if fmt == "json":
        return json.dumps(run_sql_envelope(request))
    data = run_sql_envelope(request)["data"]
    if fmt == "xlsx":
        return json.dumps({"ok": True, "format": "xlsx", "output_path": str(request.get("output_path")),
                           "bytes": 4096, "row_count": len(ROWS), "truncated_cells": 0})
    return result_format.render_result(data, fmt=fmt)[0]


def run_select_answer(request: dict[str, Any]) -> dict[str, Any]:
    """What ``lib.mcp_calls.command_call`` answers for run-select when run-sql printed :func:`run_sql_envelope`: the
    rows once, marked as the estate's text, named as the tool - for a fake that stands in for command_call itself."""
    from dbabrain.lib import mcp_select
    from dbabrain.lib import mcp_tools as M

    return mcp_select.answer(M.marked_untrusted("run-sql", result_format.slim_sql_envelope(run_sql_envelope(request))),
                             request)
