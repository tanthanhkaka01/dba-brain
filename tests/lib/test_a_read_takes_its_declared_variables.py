"""run-select takes no declared variables, and a query plan answers its summary (the Claude bench, S08, 2026-12-02).

Why it matters: a report written for SSMS opens with ``DECLARE @Country ...;`` and then its SELECT. From 2026-12-02
such a batch passed; the operator closed it on 2026-12-22 (2.7.0.33): *no DECLARE, no WITH - ban it, it must run as a
select*. The refusal has to say what to write instead, or an agent tries the same text again. And each ``query-plan``
came back as ~35,000 characters of showplan XML beside a summary that already said what the plan showed.

What holds now:

* a batch that declares or sets a variable before its SELECT is refused, the refusal saying to write the value itself;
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
from dbabrain.lib.read_only_sql import ReadOnlyRefusal
from dbabrain.mcp import server as S

REPORT = """-- the Iceland report
DECLARE @Country nvarchar(40) = N'Iceland';
DECLARE @Year int = 2025;
DECLARE @From date = DATEFROMPARTS(@Year, 1, 1);
SET NOCOUNT ON;
SET @Year = 2025;
SELECT c.CustomerId FROM dbo.Customers AS c WHERE c.Country = @Country;"""


def test_a_report_that_declares_its_parameters_is_refused_saying_what_to_write():
    with pytest.raises(ReadOnlyRefusal, match="starts with DECLARE.*the value itself"):
        M.read_only_request({"server_id": "SRV", "sql_text": REPORT}, "sqlserver")


@pytest.mark.parametrize("batch", [
    "DECLARE @t TABLE (id int); SELECT 1",
    "DECLARE @c CURSOR; SELECT 1",
    "DECLARE @x int = 1; EXEC('DROP TABLE dbo.Orders'); SELECT 1",
    "SELECT 1; SELECT 2",
    "UPDATE dbo.Orders SET Status = 'X'; SELECT 1",
    "SET XACT_ABORT ON; SELECT 1",
    "SET NOCOUNT ON; SELECT 1",
    "SELECT 1 DECLARE @x int",
])
def test_nothing_stands_before_or_after_the_one_select(batch):
    with pytest.raises(ReadOnlyRefusal):
        M.read_only_request({"server_id": "SRV", "sql_text": batch}, "sqlserver")


def test_a_semicolon_inside_a_string_or_a_comment_does_not_split_the_read():
    read = M.read_only_request({"server_id": "SRV", "sql_text": "SELECT 'a;b' AS s /* x;y */", "commit": False}, "sqlserver")
    assert read == {"server_id": "SRV", "sql_text": "SELECT 'a;b' AS s /* x;y */", "read_only": True}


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
    # These servers are in no inventory: the engine is stated as the connection is.
    monkeypatch.setattr("dbabrain.lib.mcp_calls.engine_of", lambda _request, **_k: "sqlserver")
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
    # run-sql's whole answer: run-select's is held to its model before it is sent (2.7.0.25).
    answer = {"success": True, "operation": "run-sql", "message": "0 row(s) from SRV", "error": None, "error_kind": None, "data": {"server_id": "SRV", "database_name": "", "columns": [], "rows": [], "row_count": 0, "affected_rows": 0, "truncated": False, "committed": False}, "metrics": {"row_count": 0, "affected_rows": 0, "result_sets": 1}}
    monkeypatch.setattr(request_fill, "fill_request", lambda command, request, **_k: dict(request))
    # These servers are in no inventory: the engine is stated as the connection is.
    monkeypatch.setattr("dbabrain.lib.mcp_calls.engine_of", lambda _request, **_k: "sqlserver")
    monkeypatch.setattr(S.common_cli, "spawn", lambda _c, request, **_k: (
        sent.append(request) or SimpleNamespace(stdout=json.dumps(answer), stderr="", returncode=0), ""))
    monkeypatch.setattr(S, "_log", lambda node, **row: None)
    return sent


def test_run_sql_reads_a_report_file_and_checks_its_text(tmp_path, monkeypatch):
    sent = _ran(monkeypatch)
    report = tmp_path / "slow_query.sql"
    report.write_text("-- the Iceland report\nSELECT c.CustomerId FROM dbo.Customers AS c;", encoding="utf-8-sig")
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
