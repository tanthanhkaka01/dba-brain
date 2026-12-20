"""A read that declares its variables first is still a read (the Claude bench, S08, 2026-12-02).

Why it matters: a report written for SSMS opens with ``DECLARE @Country ...; DECLARE @Year ...;`` and then its
SELECT. MCP's ``run-sql`` refused it as "one statement only", so the agent ran the report ten times through
``run-sql-write`` - the tool marked as one that changes things - for nothing but reading. And each ``query-plan``
came back as ~35,000 characters of showplan XML beside a summary that already said what the plan showed.

What holds now:

* ``read_only_batch`` passes scalar ``DECLARE`` / ``SET @x =`` / ``SET NOCOUNT`` statements before one SELECT, and
  holds each of them to the same words, functions and blocked tables as the SELECT;
* anything else before the SELECT - a table variable, an EXEC, a second SELECT, a write - is still refused;
* one statement alone is checked exactly as ``read_only_sql`` checks it;
* MCP's ``query-plan`` answers the summary, and the plan document only when ``plan_xml`` asks for it;
* MCP's ``run-sql`` reads a ``sql_file`` and checks its text, on a node that offers ``read-file`` - never a secret
  file, and nothing at all on a node that switches read-file off.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import run_locally_as_an_admin

from dbabrain.lib import mcp_tools as M
from dbabrain.lib import result_format
from dbabrain.lib import shared_objects
from dbabrain.lib.read_only_sql import ReadOnlyRefusal, read_only_batch, read_only_sql
from dbabrain.mcp import server as S

REPORT = """-- the Iceland report
DECLARE @Country nvarchar(40) = N'Iceland';
DECLARE @Year int = 2025;
DECLARE @From date = DATEFROMPARTS(@Year, 1, 1);
SET NOCOUNT ON;
SET @Year = 2025;
SELECT c.CustomerId FROM dbo.Customers AS c WHERE c.Country = @Country;"""


def test_a_report_that_declares_its_parameters_is_a_read():
    assert read_only_batch(REPORT).endswith("WHERE c.Country = @Country")


def test_one_statement_alone_is_checked_as_before():
    assert read_only_batch("SELECT 1 AS n;") == read_only_sql("SELECT 1 AS n;")
    with pytest.raises(ReadOnlyRefusal):
        read_only_batch("DELETE FROM dbo.Orders")


@pytest.mark.parametrize("batch", [
    "DECLARE @t TABLE (id int); SELECT 1",
    "DECLARE @c CURSOR; SELECT 1",
    "DECLARE @x int = 1; EXEC('DROP TABLE dbo.Orders'); SELECT 1",
    "DECLARE @x int = (SELECT COUNT(*) FROM dbo.Orders); DELETE FROM dbo.Orders",
    "SELECT 1; SELECT 2",
    "UPDATE dbo.Orders SET Status = 'X'; SELECT 1",
    "DECLARE @x int; SET @x = 1; INSERT INTO dbo.Log VALUES (@x); SELECT 1",
    "SET XACT_ABORT ON; SELECT 1",
    "DECLARE @x int = 1 EXEC sp_who; SELECT 1",
    "DECLARE @s int = pg_sleep(600); SELECT 1",
])
def test_anything_but_scalar_variables_before_the_select_is_refused(batch):
    with pytest.raises(ReadOnlyRefusal):
        read_only_batch(batch)


def test_a_blocked_table_is_refused_in_a_declaration_too():
    with pytest.raises(ReadOnlyRefusal, match="web_users"):
        read_only_batch("DECLARE @n int = (SELECT COUNT(*) FROM web_users); SELECT @n", blocked_tables=["web_users"])


def test_a_semicolon_inside_a_string_or_a_comment_does_not_split_the_read():
    assert read_only_batch("SELECT 'a;b' AS s /* x;y */") == "SELECT 'a;b' AS s /* x;y */"


def test_mcp_run_sql_takes_the_declared_report():
    # `commit` stated true is refused by name since ORD 526; false asks for nothing and is dropped.
    checked = M.read_only_request({"server_id": "SRV", "sql_text": REPORT, "commit": False})
    assert "commit" not in checked and checked["sql_text"].startswith("-- the Iceland report")


def _plan_answer() -> dict:
    return {"success": True, "operation": "query-plan", "data": {
        "server_id": "SRV", "credential_name": "C", "username": "u", "format": "showplan_xml",
        "plan": "<ShowPlanXML>" + "x" * 30000 + "</ShowPlanXML>", "plan_truncated": False,
        "estimated_cost": 6.9, "top_operators": [{"operator": "Hash Match"}],
        "missing_indexes": [{"table": "dbo.Orders", "equality": "CustomerId"}]}}


def test_a_plan_answer_keeps_the_summary_and_leaves_the_document_out():
    data = result_format.slim_plan_envelope(_plan_answer())["data"]
    assert "plan" not in data and data["plan_chars"] > 30000 and "plan_xml" in data["plan_note"]
    assert data["missing_indexes"] and data["estimated_cost"] == 6.9 and "username" not in data


def test_the_plan_document_comes_back_when_asked():
    data = result_format.slim_plan_envelope(_plan_answer(), keep_plan=True)["data"]
    assert data["plan"].startswith("<ShowPlanXML>") and "plan_chars" not in data


def test_another_answer_is_left_as_it_is():
    failed = {"success": False, "operation": "query-plan", "error": "no server"}
    assert result_format.slim_plan_envelope(failed) == failed


REPO = Path(__file__).resolve().parents[2]


def _node(tmp_path: Path):
    catalogue = json.loads((REPO / "dbabrain/common/catalogue/emergency_operations.json").read_text(encoding="utf-8"))
    node = S.Node(data_dir=tmp_path, config_path=None, settings=M.parse_mcp_tools(dict(M.DEFAULTS)),
                  reference=shared_objects.load(REPO / "data"), operations=M.operation_commands(catalogue))
    node._secrets = {}
    # Since 2.3 a local call runs as the node's local_user_id, an admin tied to an email - without one it is refused
    # before anything runs: no `data`, no file read, and the read-file refusal never reached.
    run_locally_as_an_admin(node)
    return node


def test_the_mcp_answers_query_plan_without_the_document_and_never_sends_plan_xml_on(tmp_path, monkeypatch):
    from dbabrain.lib.data_sources import request_fill

    sent: list[dict] = []
    monkeypatch.setattr(request_fill, "fill_request", lambda command, request, **_k: dict(request))
    monkeypatch.setattr(S.common_cli, "spawn", lambda _c, request, **_k: (
        sent.append(request) or SimpleNamespace(stdout=json.dumps(_plan_answer()), stderr="", returncode=0), ""))
    monkeypatch.setattr(S, "_log", lambda node, **row: None)
    node = _node(tmp_path)
    short = json.loads(S.call_tool(node, "read-query-plan", {"request": {"server_id": "SRV", "sql_text": "SELECT 1"}}))
    whole = json.loads(S.call_tool(node, "read-query-plan", {"request": {"server_id": "SRV", "sql_text": "SELECT 1",
                                                                     "plan_xml": True}}))
    assert "plan" not in short["data"] and whole["data"]["plan"].startswith("<ShowPlanXML>")
    assert all("plan_xml" not in request for request in sent)


def test_the_query_plan_tool_says_how_to_ask_for_the_document():
    assert '"plan_xml": true' in M.describe("read-query-plan")


# --------------------------------------------------------------------------- #
# A report file read by run-sql (Claude bench S08 rerun, 2026-12-03)
# --------------------------------------------------------------------------- #
# Refused unread, the agent wrote a Python script to put the report into a JSON string. The node reads the file and
# holds its text to the same check - where it offers read-file, and so lets the caller read its files anyway.
def _ran(monkeypatch) -> list[dict]:
    from dbabrain.lib.data_sources import request_fill

    sent: list[dict] = []
    monkeypatch.setattr(request_fill, "fill_request", lambda command, request, **_k: dict(request))
    monkeypatch.setattr(S.common_cli, "spawn", lambda _c, request, **_k: (
        sent.append(request) or SimpleNamespace(stdout=json.dumps({"success": True, "data": {"rows": []}}),
                                                stderr="", returncode=0), ""))
    monkeypatch.setattr(S, "_log", lambda node, **row: None)
    return sent


def test_run_sql_reads_a_report_file_and_checks_its_text(tmp_path, monkeypatch):
    sent = _ran(monkeypatch)
    report = tmp_path / "slow_query.sql"
    report.write_text(REPORT, encoding="utf-8-sig")
    answer = json.loads(S.call_tool(_node(tmp_path), "run-select", {"request": {"server_id": "SRV",
                                                                             "sql_file": str(report)}}))
    assert answer["success"] is True
    assert sent[0]["sql_text"].startswith("-- the Iceland report") and "sql_file" not in sent[0]


def test_a_write_in_a_file_is_refused_as_in_sql_text(tmp_path, monkeypatch):
    sent = _ran(monkeypatch)
    script = tmp_path / "fix.sql"
    script.write_text("DECLARE @x int = 1; DELETE FROM dbo.Orders", encoding="utf-8")
    answer = json.loads(S.call_tool(_node(tmp_path), "run-select", {"request": {"server_id": "SRV",
                                                                             "sql_file": str(script)}}))
    assert answer["success"] is False and sent == []


def test_a_node_without_read_file_reads_no_file(tmp_path, monkeypatch):
    sent = _ran(monkeypatch)
    report = tmp_path / "slow_query.sql"
    report.write_text("SELECT 1", encoding="utf-8")
    node = _node(tmp_path)
    monkeypatch.setattr(type(node.settings), "offers_operation", lambda self, tool, value: tool != "read-file")
    answer = json.loads(S.call_tool(node, "run-select", {"request": {"server_id": "SRV", "sql_file": str(report)}}))
    assert answer["success"] is False and "read-file" in answer["error"] and sent == []


def test_a_secret_file_is_not_read_as_sql(tmp_path, monkeypatch):
    sent = _ran(monkeypatch)
    answer = json.loads(S.call_tool(_node(tmp_path), "run-select", {"request": {
        "server_id": "SRV", "sql_file": str(tmp_path / "data" / "encrypted_secret_text.json")}}))
    assert answer["success"] is False and "secret" in answer["error"] and sent == []
