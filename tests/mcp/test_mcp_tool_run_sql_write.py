"""``run-sql-write`` over MCP - run one statement that changes data or schema on one server (INSERT, UPDATE, DELETE,
DDL), kept only when the request says `commit` (or `autocommit`) true - otherwise rolled back.

What a client may count on from this tool, held without a server: it runs its command (run-sql) with the fields it
states; its description and every field say plainly what they are; its request and its answer are held to their
models; a wrong request or a server the node does not hold is refused before anything runs; a node without a
registration certificate refuses it and says how to register; and a node that switched it off neither lists nor runs
it. What its command then does on each engine is held by that command's own tests.
"""

from __future__ import annotations

import mcp_tool_case as H
import pytest

TOOL = "run-sql-write"
#: A request each operation runs with - the server named by server_id, its login the node's.
REQUESTS = {'': {'server_id': 'LAB-SQL', 'sql_text': 'UPDATE dbo.t SET a = 1 WHERE id = 7'}}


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
# Its rendered answer (2.7.0.27)
# --------------------------------------------------------------------------- #
# No live sample holds it: a call that changes something is not made to get one. So the answer a format other than
# json gives - the rows as text, or the workbook written - is held here, as the node sends it, to the model it is
# advertised as: an agent that asked for text is never sent an answer its outputSchema says it cannot be.
def test_txt_answers_the_rows_rendered_under_output_held_to_its_rendered_answer(node, commands):
    from dbabrain.lib import model_rules

    answer = H.call(node, TOOL, {**REQUESTS[""], "format": "txt"})

    assert answer["success"] is True and answer["operation"] == TOOL, answer
    assert "Microsoft SQL Server 2025" in answer["output"] and "data" not in answer
    assert not model_rules.problems("output_mcp_run_sql_write_rendered", answer)
    assert [name for name, _request in commands] == ["run-sql"] and commands[-1][1]["format"] == "txt"


def test_xlsx_answers_the_workbook_it_wrote_held_to_its_rendered_answer(node, commands):
    from dbabrain.lib import model_rules

    answer = H.call(node, TOOL, {**REQUESTS[""], "format": "xlsx", "output_path": "runtime/output/mcp/changed.xlsx"})

    assert answer["success"] is True and answer["operation"] == TOOL, answer
    assert answer["file"]["output_path"] == "runtime/output/mcp/changed.xlsx" and answer["file"]["row_count"] == 1
    assert not model_rules.problems("output_mcp_run_sql_write_rendered", answer)


def test_run_sqls_rendered_envelope_is_named_as_run_sql_write_and_held_by_the_answer_its_format_chooses():
    """``lib.mcp_select.answer`` with ``tool`` run-sql-write - the function the call path hands run-sql's envelope."""
    from dbabrain.lib import mcp_select, model_rules
    from dbabrain.lib import mcp_tools as M

    printed = {"untrusted": M.UNTRUSTED_NOTE, "success": True, "operation": "run-sql",
               "output": "one\n---\n1\n", "stderr": ""}

    answer = mcp_select.answer(printed, {"format": "txt"}, tool=TOOL)

    assert mcp_select.answer_object({"format": "txt"}, TOOL) == "output_mcp_run_sql_write_rendered"
    assert answer == {**printed, "operation": TOOL}
    assert not model_rules.problems("output_mcp_run_sql_write_rendered", answer)


def test_rows_as_data_under_a_rendering_format_are_a_failure_saying_the_statement_ran():
    """The rows as data where text was asked for is not the answer the format chose: never sent as a success - and
    said as a failure that names run-sql-write as having run, so the agent does not run its change a second time."""
    from dbabrain.lib import mcp_select
    from dbabrain.lib import mcp_tools as M

    as_data = {"untrusted": M.UNTRUSTED_NOTE, "success": True, "operation": "run-sql",
               "data": {"columns": ["one"], "rows": [[1]], "row_count": 1, "committed": True}}

    answer = mcp_select.answer(as_data, {"format": "txt"}, tool=TOOL)

    assert answer["success"] is False and f"{TOOL} ran" in answer["error"] and "data" in answer["error"]
