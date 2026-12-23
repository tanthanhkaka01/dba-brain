"""``run-select`` over MCP - run one SELECT on one server and return its rows - checked to be a single SELECT,
always rolled back.

What a client may count on from this tool, held without a server: it runs its command (run-sql) with the fields it
states; its description and every field say plainly what they are; its request and its answer are held to their
models; a wrong request or a server the node does not hold is refused before anything runs; a node without a
registration certificate refuses it and says how to register; and a node that switched it off neither lists nor runs
it. What its command then does on each engine is held by that command's own tests.
"""

from __future__ import annotations

import mcp_tool_case as H
import pytest

TOOL = "run-select"
#: A request each operation runs with - the server named by server_id, its login the node's.
REQUESTS = {'': {'server_id': 'LAB-SQL', 'sql_text': 'SELECT name FROM sys.databases'}}


@pytest.fixture
def node(tmp_path):
    return H.make_node(tmp_path / "data")


@pytest.fixture
def commands(monkeypatch):
    return H.record_commands(monkeypatch)


def test_it_runs_its_command_and_answers_success(node, commands):
    H.runs_each_operation(node, commands, TOOL, REQUESTS)


def test_it_says_plainly_what_it_does_and_what_each_field_is():
    H.says_plainly(TOOL)


def test_its_request_and_its_answer_are_each_held_to_a_model():
    H.held_to_models(TOOL, list(REQUESTS))


def test_an_answer_that_breaks_its_model_is_a_failure_and_not_sent_on():
    H.a_broken_answer_fails(TOOL, list(REQUESTS))


def test_a_field_it_does_not_take_is_refused_naming_it(node, commands):
    H.refuses_an_unknown_field(node, commands, TOOL, REQUESTS)


def test_a_server_the_node_does_not_hold_is_refused_pointing_at_list_targets(node, commands):
    H.refuses_an_unknown_server(node, commands, TOOL, REQUESTS)


@pytest.mark.real_key_gate
def test_without_a_registration_certificate_it_is_refused_saying_how_to_register(node, commands):
    H.refused_without_a_certificate(node, commands, TOOL, REQUESTS)


def test_switched_off_on_the_node_it_is_neither_listed_nor_run(tmp_path, monkeypatch):
    H.refused_when_switched_off(tmp_path, monkeypatch, TOOL, REQUESTS)


# --------------------------------------------------------------------------- #
# Its own request and answer (2.7.0.25)
# --------------------------------------------------------------------------- #
# The live call of 2026-12-21, as an agent sent it and as the node answered it (the version sheet keeps it verbatim):
# here with the server as these tests name one, and the version text shortened.
LIVE_REQUEST = {"server_id": "LAB-SQL",
                "sql_text": "SELECT 1 AS one, CAST('2026-12-21' AS date) AS d, @@VERSION AS v",
                "timeout_seconds": 30}
LIVE_ANSWER = {"untrusted": "", "success": True, "operation": "run-select",
               "message": "1 row(s) from LAB-SQL.master", "error": None, "error_kind": None,
               "data": {"server_id": "LAB-SQL", "database_name": "master", "columns": ["one", "d", "v"],
                        "rows": [[1, "2026-12-21", "Microsoft SQL Server 2025"]], "row_count": 1, "affected_rows": 0,
                        "truncated": False, "committed": False},
               "metrics": {"row_count": 1, "affected_rows": 0, "result_sets": 1}}


def _live_answer():
    from dbabrain.lib import mcp_tools as M

    return {**LIVE_ANSWER, "untrusted": M.UNTRUSTED_NOTE}


def test_the_live_calls_request_is_what_its_model_holds():
    from dbabrain.lib import mcp_select

    assert mcp_select.checked_request(LIVE_REQUEST) == LIVE_REQUEST


def test_the_live_calls_answer_is_what_the_node_sends_and_its_model_holds(node, commands):
    from dbabrain.lib import model_rules

    answer = H.call(node, TOOL, LIVE_REQUEST)

    assert answer == _live_answer()
    assert not model_rules.problems("output_mcp_run_select", answer)


@pytest.mark.parametrize("request_, field", [
    ({"server_id": "LAB-SQL", "sql_text": "SELECT 1", "sql_file": "/q.sql"}, "sql_text, sql_file"),
    ({"server_id": "LAB-SQL"}, "sql_text, sql_file"),
    ({"sql_text": "SELECT 1"}, "server_id"),
    ({**LIVE_REQUEST, "commit": False}, "commit"),
    ({**LIVE_REQUEST, "autocommit": True}, "autocommit"),
    ({**LIVE_REQUEST, "driver": "ODBC Driver 18 for SQL Server"}, "driver"),
    ({**LIVE_REQUEST, "profile": {"major_version": "16"}}, "profile"),
    ({**LIVE_REQUEST, "oracle_client_mode": "thick"}, "oracle_client_mode"),
    ({**LIVE_REQUEST, "defines": {"A": "1"}}, "defines"),
    ({**LIVE_REQUEST, "target": "LAB-SQL"}, "target"),
    ({**LIVE_REQUEST, "max_rows": "5"}, "max_rows"),
    ({**LIVE_REQUEST, "format": "html"}, "format"),
    ({**LIVE_REQUEST, "format": "xlsx"}, "output_path"),
    ({**LIVE_REQUEST, "output_path": "runtime/output/a.xlsx"}, "output_path"),
])
def test_a_request_its_model_does_not_hold_is_refused_naming_the_field(request_, field):
    from dbabrain.lib import mcp_select

    with pytest.raises(mcp_select.RunSelectRefused) as refused:
        mcp_select.checked_request(request_)
    assert field in str(refused.value) and "run-sql-write" in str(refused.value)


def test_txt_answers_the_rows_as_an_aligned_table_held_to_the_other_answer(node, commands):
    from dbabrain.lib import model_rules

    answer = H.call(node, TOOL, {**LIVE_REQUEST, "format": "txt"})

    assert answer["success"] is True and answer["operation"] == TOOL and "Microsoft SQL Server 2025" in answer["output"]
    assert "data" not in answer and not model_rules.problems("output_mcp_run_select_rendered", answer)


def test_xlsx_answers_the_workbook_it_wrote_and_is_no_longer_read_as_a_failure(node, commands):
    answer = H.call(node, TOOL, {**LIVE_REQUEST, "format": "xlsx", "output_path": "runtime/output/mcp/rows.xlsx"})

    assert answer["success"] is True and answer["file"]["output_path"] == "runtime/output/mcp/rows.xlsx"
    assert answer["file"]["row_count"] == 1


def test_it_offers_its_own_request_and_both_answers_as_its_schemas():
    from dbabrain.lib import mcp_select, models
    from dbabrain.mcp import server as S

    schema = H.schema_of(TOOL)["request_schema"]
    _model, output = S.output_contract(models.MCP_ANSWERS[TOOL])

    assert list(schema["properties"]) == mcp_select.request_fields() and schema["required"] == ["server_id"]
    assert output["type"] == "object" and len(output["anyOf"]) == 2


@pytest.mark.parametrize("text, structured", [
    ("live", True),
    ('{"success": false, "operation": "run-select", "error": "x"}', False),
    ('{"success": true, "operation": "run-select", "data": {"rows": [[1]]}}', False),
    ('{"untrusted": "u", "success": true, "operation": "run-se\n[cut: 9 more character(s)]', False),
])
def test_only_an_answer_its_model_holds_is_sent_as_structured_content(text, structured):
    pytest.importorskip("mcp.types")
    import json

    from dbabrain.mcp import server as S

    from dbabrain.lib import models

    sent = S.structured_answer(models.MCP_ANSWERS[TOOL], json.dumps(_live_answer()) if text == "live" else text)

    assert (sent.structured_content is not None) is structured and sent.is_error is (not structured)
    assert sent.content[0].text
