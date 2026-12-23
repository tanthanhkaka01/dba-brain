"""An agent reads a SQL answer without the padding around it (the Claude bench, 2026-12-02).

Why it matters: in the bench's first scenario (S01, one SELECT), the MCP and the CLI arms cost more tokens than an
agent with a bare driver, and the CLI arm took longer. One answer of 62 rows was 2,195 characters as a table and
14,602 as the MCP handed it to the model: indented JSON with every cell on its own line, wrapped as a string in
{"result": ...} so every quote was escaped again, the rows twice (``rows`` and ``result_sets[0]``), and how the
connection was opened - login, driver, the engine's profile - on every call. A model re-reads each answer on
every turn after it, so the padding is paid many times over.

What holds now:

* ``run-sql``'s answer to an agent carries the rows once, the counts, whether it committed - not how it connected;
* the MCP answers on one line, and as text only (no structured wrapper);
* ``run-sql-adhoc`` answers the same on one line to a program, indented to a terminal, all of it with ``verbose``;
* a rendering the request asked for (``format``) and a failure are left as they are.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import run_locally_as_an_admin

from dbabrain.lib import mcp_tools as M
from dbabrain.lib import result_format
from dbabrain.lib import shared_objects
from dbabrain.mcp import server as S
from dbabrain.sql_tasks import adhoc

REPO = Path(__file__).resolve().parents[2]


def _answer(*, sets: int = 1) -> dict:
    result_sets = [{"columns": ["n"], "rows": [[index]], "row_count": 1, "truncated": False} for index in range(sets)]
    return {"success": True, "operation": "run-sql", "message": "1 row(s) from SRV.DB", "error": None,
            "data": {"ok": True, "server_id": "SRV", "database_name": "DB", "credential_name": "SRV_LOGIN",
                     "username": "reader", "target_profile": {"db_type": "sqlserver", "observed_version": "17.00"},
                     "tool": {"tool": "auto", "attempts": [{"driver": "ODBC Driver 18", "ok": True}]},
                     "columns": ["n"], "rows": [[0]], "row_count": 1, "affected_rows": 0, "truncated": False,
                     "result_sets": result_sets, "result_sets_truncated": False, "committed": False, "warnings": []},
            "metrics": {"row_count": 1, "affected_rows": 0, "result_sets": sets}}


def test_a_sql_answer_keeps_the_rows_once_and_drops_how_the_connection_was_opened():
    slim = result_format.slim_sql_envelope(_answer())["data"]
    assert slim["rows"] == [[0]] and slim["columns"] == ["n"] and slim["row_count"] == 1
    assert slim["committed"] is False and slim["server_id"] == "SRV" and slim["database_name"] == "DB"
    for gone in ("credential_name", "username", "target_profile", "tool", "ok", "result_sets", "warnings"):
        assert gone not in slim, gone


def test_several_result_sets_are_kept_as_sets_and_not_repeated_on_top():
    slim = result_format.slim_sql_envelope(_answer(sets=3))["data"]
    assert len(slim["result_sets"]) == 3
    assert "rows" not in slim and "columns" not in slim


def test_a_warning_or_a_cut_off_list_of_sets_stays_where_the_reader_sees_it():
    answer = _answer()
    answer["data"]["warnings"] = ["nothing after the first could be read"]
    answer["data"]["result_sets_truncated"] = True
    slim = result_format.slim_sql_envelope(answer)["data"]
    assert slim["warnings"] and slim["result_sets_truncated"] is True


def test_a_failure_or_another_commands_answer_is_left_as_it_is():
    failure = {"success": False, "operation": "run-sql", "error": "login failed", "data": {}}
    assert result_format.slim_sql_envelope(failure) == failure
    listing = {"success": True, "operation": "list-targets", "data": {"targets": []}}
    assert result_format.slim_sql_envelope(listing) == listing


# --------------------------------------------------------------------------- #
# run-sql-adhoc (the CLI)
# --------------------------------------------------------------------------- #
def test_the_cli_answers_a_program_on_one_line_and_a_terminal_indented():
    stdout = json.dumps(_answer(), indent=1)
    to_program = adhoc.answer_text(stdout, {"server_id": "SRV"}, terminal=False)
    assert to_program.count("\n") == 1 and "target_profile" not in to_program
    assert json.loads(to_program)["data"]["rows"] == [[0]]
    to_person = adhoc.answer_text(stdout, {"server_id": "SRV"}, terminal=True)
    assert to_person.count("\n") > 5 and "target_profile" not in to_person


def test_verbose_keeps_everything_run_sql_said():
    text = adhoc.answer_text(json.dumps(_answer()), {"server_id": "SRV", "verbose": True}, terminal=False)
    data = json.loads(text)["data"]
    assert data["target_profile"]["observed_version"] == "17.00" and data["tool"]["tool"] == "auto"
    assert adhoc.checked({"server_id": "SRV", "sql_text": "SELECT 1", "verbose": True})["verbose"] is True


def test_a_rendering_the_request_asked_for_is_printed_as_it_came():
    table = "n\n-\n0\n"
    assert adhoc.answer_text(table, {"server_id": "SRV", "format": "txt"}, terminal=False) == table


# --------------------------------------------------------------------------- #
# The MCP
# --------------------------------------------------------------------------- #
def _node(tmp_path):
    catalogue = json.loads((REPO / "dbabrain/common/catalogue/emergency_operations.json").read_text(encoding="utf-8"))
    node = S.Node(data_dir=tmp_path, config_path=None, settings=M.parse_mcp_tools(dict(M.DEFAULTS)),
                  reference=shared_objects.load(REPO / "data"), operations=M.operation_commands(catalogue))
    node._secrets = {}
    # Since 2.3 a local call runs as the node's local_user_id, an admin tied to an email - without one it is refused
    # before anything runs, and this answer was a refusal with no `data`.
    run_locally_as_an_admin(node)
    return node


def test_the_mcp_answers_run_sql_on_one_line_with_the_rows_once(tmp_path, monkeypatch):
    from dbabrain.lib.data_sources import request_fill

    monkeypatch.setattr(request_fill, "fill_request", lambda command, request, **_k: dict(request))
    # These servers are in no inventory: the engine is stated as the connection is.
    monkeypatch.setattr("dbabrain.lib.mcp_calls.engine_of", lambda _request, **_k: "sqlserver")
    monkeypatch.setattr(S.common_cli, "spawn", lambda *_a, **_k: (
        SimpleNamespace(stdout=json.dumps(_answer(), indent=1), stderr="", returncode=0), ""))
    monkeypatch.setattr(S, "_log", lambda node, **row: None)
    text = S.call_tool(_node(tmp_path), "run-select", {"request": {"server_id": "SRV", "sql_text": "SELECT 0 AS n"}})
    assert "\n" not in text
    data = json.loads(text)["data"]
    assert data["rows"] == [[0]] and "result_sets" not in data and "target_profile" not in data


def test_the_mcp_tools_answer_as_text_with_no_structured_wrapper(tmp_path):
    pytest.importorskip("mcp.server")
    server = S.build_server(_node(tmp_path))
    tools = {tool.name: tool for tool in asyncio.run(server.list_tools())}
    # No `{"result": "<the JSON as a string>"}` wrapper: every tool's outputSchema (2.7.0.27) is its answers' objects
    # themselves - never a string to unescape.
    assert all("result" not in (tool.output_schema or {}).get("properties", {}) for tool in tools.values()), \
        "a structured wrapper sends the JSON again as an escaped string"
    assert all(tool.output_schema for tool in tools.values())
    assert len(tools["run-select"].output_schema["anyOf"]) == 2
