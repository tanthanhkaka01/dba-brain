"""The grouped MCP tool set (ORD 516, Phase 3) carries the same operations as the by-object set, and an agent can tell
them apart.

The operator, 2026-12-08: *grouping under 20 is reasonable, but watch that an AI agent may not know how to run it
right.* A node chooses the set in ``mcp_tools.json`` (``tool_set``); the by-object 49 stay the default until the
Claude bench has run both. What must hold whichever set a node offers:

* every operation is in exactly one tool - none lost, none added, none run by a second name;
* a tool never mixes a read with a write - the client asks the person per tool, from its hint;
* every value has its own line in the tool's text, and a text names only tools the agent can call;
* ``run-sql`` takes no default operation, so a call that meant to change nothing never changes anything;
* a node's ``disabled_tools`` keeps exactly what it switched off, and every older name answers its new place.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from conftest import run_locally_as_an_admin

from dbabrain.lib import mcp_tools as M
from dbabrain.lib import shared_objects
from dbabrain.lib.data_sources import request_fill

ROOT = Path(__file__).resolve().parents[2]
GROUPED = M.TOOLS_GROUPED
#: ``delete`` since the 22 (2026-12-09): the deletes are a tool of their own, and the word is the warning.
VERBS = ("list", "read", "run", "manage", "copy", "delete")


def _operations():
    catalogue = json.loads((ROOT / "dbabrain/common/catalogue/emergency_operations.json").read_text(encoding="utf-8"))
    return M.operation_commands(catalogue)


def _node(tmp_path, **settings):
    from dbabrain.mcp import server as S

    node = S.Node(data_dir=tmp_path, config_path=None,
                  settings=M.parse_mcp_tools({**M.DEFAULTS, "tool_set": "grouped", **settings}),
                  reference=shared_objects.load(), operations=_operations())
    run_locally_as_an_admin(node)
    return S, node


@pytest.fixture
def ran(monkeypatch):
    from dbabrain.mcp import server as S

    calls: list[tuple[str, dict]] = []

    def spawn(command, request, **_k):
        calls.append((command, request))
        return type("R", (), {"stdout": json.dumps({"success": True, "operation": command}), "stderr": "",
                              "returncode": 0})(), ""
    monkeypatch.setattr(S.common_cli, "spawn", spawn)
    monkeypatch.setattr(S, "_log", lambda node, **row: None)
    monkeypatch.setattr(request_fill, "fill_request", lambda _c, request, **_k: request)
    return calls


def _allowed(monkeypatch, node):
    monkeypatch.setattr(node, "key_decision", lambda: type("D", (), {"allowed": True})())


def _call(S, node, tool, request):
    return json.loads(S.call_tool(node, tool, {"request": request}))


# --------------------------------------------------------------------------- #
# The same operations, each once
# --------------------------------------------------------------------------- #
def test_every_operation_of_the_by_object_set_is_in_exactly_one_grouped_tool():
    by_object = [operation for spec in M.TOOLS.values() for operation in spec.operations.values()]
    grouped = [operation for spec in GROUPED.values() for operation in spec.operations.values()]

    assert len(GROUPED) == 22
    assert sorted(map(repr, grouped)) == sorted(map(repr, by_object))


def test_no_grouped_tool_mixes_a_read_with_a_write():
    operations = _operations()
    for name, spec in GROUPED.items():
        kinds = {M.operation_read_only(operation, operations) for operation in spec.operations.values()}
        assert len(kinds) == 1, name


def test_every_grouped_tool_is_named_verb_then_object_and_chooses_by_view_or_operation():
    operations = _operations()
    for name, spec in GROUPED.items():
        assert re.fullmatch(r"[a-z]+(-[a-z]+)+", name) and name.split("-", 1)[0] in VERBS, name
        if spec.field:
            reads = all(M.operation_read_only(operation, operations) for operation in spec.operations.values())
            assert spec.field == ("view" if reads else "operation"), name


# --------------------------------------------------------------------------- #
# What the agent reads
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("tool", [name for name, spec in GROUPED.items() if spec.field])
def test_every_value_has_its_own_line_that_starts_with_it(tool):
    lines = M.describe(tool, GROUPED).splitlines()
    for value in GROUPED[tool].operations:
        assert any(re.match(rf"- (?:[a-z-]+ / )*{re.escape(value)}(?: / [a-z-]+)*:", line) for line in lines), value


@pytest.mark.parametrize("tool", list(GROUPED))
def test_a_text_names_only_tools_the_agent_can_call(tool):
    """A by-object name in a grouped text sends the agent to a tool this node does not offer."""
    words = set(re.findall(r"\b[a-z]+(?:-[a-z]+)+\b", M.describe(tool, GROUPED)))
    # A value may share a by-object tool's name (kill-session, apply-patch): its line says which tool it is under.
    values = {value for spec in GROUPED.values() for value in spec.operations}
    assert not (words & set(M.TOOLS)) - set(GROUPED) - values, tool


def test_run_sql_states_that_it_has_no_default_and_whose_rights_it_runs_with():
    text = M.describe(M.SQL_WRITE_TOOL, GROUPED)
    assert "no default" in text and "rights of the login" in text and "rolled back" in text
    read = M.describe("run-select", GROUPED)
    assert "rights of the login" in read and "rolled back" in read and "SELECT" in read


def test_a_value_an_allow_always_would_carry_past_its_risk_is_a_tool_of_its_own():
    """Table C (2026-12-09): a client approves per tool, so the SELECT, the shell command, the restore and the
    deletes are not values beside something milder."""
    assert GROUPED["run-select"].operations[""].command == "run-sql"
    assert set(GROUPED[M.SQL_WRITE_TOOL].operations) == {"write", "script"}
    assert "run-command" not in GROUPED["manage-host"].operations and "run-cmd" in GROUPED
    assert set(GROUPED["manage-backup"].operations) == {"start", "stop", "pack"}
    # 2.2 (1.593): a restore is its entry, run whole; the steps one by one are not offered.
    assert set(GROUPED["run-restore"].operations) == {"prepare-staging", "entry", "finish-staging"}
    assert set(GROUPED["manage-files"].operations) == {"pack", "encrypt"}
    assert set(GROUPED["delete-files"].operations) == {"stray-file", "verified", "empty-folders", "share-file"}


# --------------------------------------------------------------------------- #
# The node offers what it chose
# --------------------------------------------------------------------------- #
def test_a_node_that_chose_grouped_lists_the_22(tmp_path):
    S, node = _node(tmp_path)
    tools = {tool["name"]: tool for tool in S.tool_list(node)}

    assert set(tools) == set(GROUPED)
    schema = tools[M.SQL_WRITE_TOOL]["request_schema"]
    assert schema["properties"]["operation"]["enum"] == ["write", "script"]
    assert "operation" in schema["required"] and "access" not in schema["properties"]


def test_the_default_stays_by_object():
    assert M.parse_mcp_tools(dict(M.DEFAULTS)).tools is M.TOOLS


def test_an_unknown_set_is_refused():
    with pytest.raises(M.McpToolsError, match="tool_set"):
        M.parse_mcp_tools({**M.DEFAULTS, "tool_set": "18"})


# --------------------------------------------------------------------------- #
# A call
# --------------------------------------------------------------------------- #
def test_run_sql_without_an_operation_runs_nothing(tmp_path, ran, monkeypatch):
    S, node = _node(tmp_path)
    _allowed(monkeypatch, node)
    answer = _call(S, node, M.SQL_WRITE_TOOL, {"server_id": "SRV", "sql_text": "UPDATE t SET a = 1"})

    assert answer["success"] is False and "write, script" in answer["error"]
    assert ran == []


def test_run_sql_write_runs_the_statement_kept_only_by_commit(tmp_path, ran, monkeypatch):
    S, node = _node(tmp_path)
    _allowed(monkeypatch, node)
    _call(S, node, M.SQL_WRITE_TOOL, {"operation": "write", "server_id": "SRV", "sql_text": "UPDATE t SET a = 1",
                                      "commit": True})

    assert ran == [("run-sql", {"server_id": "SRV", "sql_text": "UPDATE t SET a = 1", "commit": True})]


def test_a_by_object_name_answers_its_grouped_tool_and_runs_nothing(tmp_path, ran):
    S, node = _node(tmp_path)
    for old in set(M.TOOLS) - set(GROUPED):
        answer = _call(S, node, old, {})
        assert answer["success"] is False and "the MCP tool " in answer["error"], old
    for name in {name for spec in M.TOOLS.values() for operation in spec.operations.values()
                 for name in (operation.command, *operation.former)} - set(GROUPED):
        assert M.operations_named(name, GROUPED), name
    assert "the MCP tool run-select" in _call(S, node, "run-sql", {})["error"]
    assert ran == []


def test_the_generic_remover_points_at_the_inventory_tool(tmp_path, ran, monkeypatch):
    S, node = _node(tmp_path)
    _allowed(monkeypatch, node)
    answer = _call(S, node, "manage-config", {"operation": "remove-entry", "file": "data/db_instances.json"})

    assert answer["success"] is False and "manage-inventory with operation 'remove-instance'" in answer["error"]
    assert ran == []


# --------------------------------------------------------------------------- #
# Switched off (D12)
# --------------------------------------------------------------------------- #
def test_a_command_switched_off_keeps_exactly_its_value_off():
    settings = M.parse_mcp_tools({**M.DEFAULTS, "tool_set": "grouped",
                                  "disabled_tools": ["restore-entry", "run-sql-write", "pull-file"]})

    assert not settings.offers_operation("run-restore", "entry")
    assert settings.offers_operation("run-restore", "prepare-staging")
    assert not settings.offers_operation(M.SQL_WRITE_TOOL, "write") and settings.offers_operation(M.SQL_WRITE_TOOL, "script")
    assert settings.offers("run-select")
    assert not settings.offers_operation("copy-files", "fetch-archive") and settings.offers_operation("copy-files", "fetch")


def test_a_by_object_tool_name_switches_off_what_it_held_unless_the_grouped_set_uses_the_name():
    settings = M.parse_mcp_tools({**M.DEFAULTS, "tool_set": "grouped", "disabled_tools": ["manage-staging"]})
    assert not any(settings.offers_operation("run-restore", value) for value in ("prepare-staging", "finish-staging"))
    assert settings.offers_operation("run-restore", "entry")

    # run-restore is a grouped tool's name since the 22: it switches the whole tool off, staging included.
    settings = M.parse_mcp_tools({**M.DEFAULTS, "tool_set": "grouped", "disabled_tools": ["run-restore"]})
    assert not settings.offers("run-restore") and settings.offers_operation("manage-backup", "start")

    # manage-instance is the engine in the grouped set: its own name switches its own tool off.
    settings = M.parse_mcp_tools({**M.DEFAULTS, "tool_set": "grouped", "disabled_tools": ["manage-instance"]})
    assert not settings.offers("manage-instance")
    assert settings.offers_operation("manage-inventory", "add-instance")


def test_the_server_asks_for_a_command_wherever_the_set_holds_it():
    settings = M.parse_mcp_tools({**M.DEFAULTS, "tool_set": "grouped", "disabled_tools": ["run-cmd"]})
    assert not settings.offers_command("run-cmd")
    assert settings.offers_command("read-file") and settings.offers_command(M.SQL_WRITE_TOOL)
