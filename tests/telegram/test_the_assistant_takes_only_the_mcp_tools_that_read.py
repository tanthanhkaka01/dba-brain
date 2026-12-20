"""The assistant is given the MCP server's tools that only read, and nothing else (2.1, 1.569; 2.6.0.5).

The operator, 2026-12-11: *give it the full set of tools (read-only)*. The MCP server already says, tool by
tool, which ones only read - its ``read_only`` hint, the one a client is shown. The assistant takes exactly
those, decided and run by the same code the MCP server runs (``lib.mcp_calls``), so a tool can neither be
read-only for one and not the other nor be refused by one and run by the other. What has to hold:

* every tool offered is one the MCP server marks read-only - none of the ones that change something
  (``run-select``, ``run-sql-write``, ``manage-*``, ``run-backup`` ...);
* ``read-store`` is among them (2.6.0.5 - the operator, 2026-12-19: *drop the separate tools, keep the common
  MCP*): the assistant has no tools of its own, so switching them off leaves it none;
* a tool not offered is refused by name before anything starts, whatever the model asks for;
* a tool offered runs through the transport as the MCP server runs it, and its result is redacted.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from tests.common.test_the_ai_assistant_tools_only_read import _context

from dbabrain.lib import ai_assist as A
from dbabrain.lib import mcp_calls
from dbabrain.lib import mcp_tools as M
from dbabrain.telegram import ai_tools as T
from dbabrain.transport import common_cli

CHANGERS = ("run-select", "run-sql-write", "run-sql-script", "run-cmd", "run-backup", "run-restore",
            "manage-instance", "manage-credential", "manage-config", "kill-session", "delete-files", "send-file")


#: The shipped settings - a node states its own (2.3: none is refused, never read from the shipped file in its place).
SHIPPED = Path(M.__file__).resolve().parents[1] / "mcp" / "catalogue" / M.FILE_NAME


def _stated(data: Path) -> Path:
    data.mkdir(exist_ok=True)
    if not (data / M.FILE_NAME).is_file():
        (data / M.FILE_NAME).write_text(SHIPPED.read_text(encoding="utf-8"), encoding="utf-8")
    return data


def _tools(tmp_path: Path) -> T.McpReadTools:
    return T.mcp_read_tools(_stated(tmp_path / "data"))


def test_a_node_without_its_own_mcp_tools_json_is_refused_naming_it(tmp_path):
    import pytest

    (tmp_path / "data").mkdir()
    with pytest.raises(mcp_calls.McpToolError, match="mcp_tools.json"):
        T.mcp_read_tools(tmp_path / "data")


def test_every_tool_offered_is_one_the_mcp_server_marks_read_only(tmp_path):
    (tmp_path / "data").mkdir()
    tools = _tools(tmp_path)
    settings, reference, operations = mcp_calls.load_catalog(data_dir=tmp_path / "data")
    served = {tool["name"]: tool for tool in mcp_calls.offered_tools(settings, M.command_entries(reference), operations)}
    assert tools.names, "the node's MCP server offers tools that read"
    for name in tools.names:
        assert served[name]["read_only"] is True, name
    assert not set(CHANGERS) & set(tools.names)
    assert "read-store" in tools.names
    # Every read-only tool the server offers, in its order.
    assert list(tools.names) == [name for name, tool in served.items() if tool["read_only"]]


def test_they_are_the_only_tools_and_go_with_their_switch(tmp_path):
    (tmp_path / "data").mkdir()
    tools = _tools(tmp_path)
    on = A.parse_ai_assist(A.shipped_document())
    assert [tool["name"] for tool in T.tool_definitions(on, tools)] == list(tools.names)
    assert T.tool_definitions(on) == [], "no MCP tools on the node: no tool at all"
    off = A.parse_ai_assist({**A.shipped_document(), "mcp_read_tools_enabled": False})
    assert T.tool_definitions(off, tools) == []
    for tool in T.tool_definitions(on, tools):
        wanted = ["view"] if tool["name"] == "read-store" else ["request"]
        assert tool["input_schema"]["required"] == wanted, tool["name"]


def test_a_tool_that_changes_something_is_refused_before_anything_starts(tmp_path, monkeypatch):
    context = _context(tmp_path)
    context = _with_mcp(context, tmp_path)
    started = []
    monkeypatch.setattr(common_cli, "spawn", lambda *a, **k: started.append(a) or (None, "not here"))
    for name in ("run-select", "manage-instance", "run-sql-write"):
        output = T.run_tool(context, name, {"request": {"server_id": "X", "sql": "DELETE FROM t"}})
        assert output.is_error and f"no tool {name} is available" in output.content
    assert started == []


def test_a_read_only_tool_runs_as_the_mcp_server_runs_it_and_its_answer_is_redacted(tmp_path, monkeypatch):
    context = _with_mcp(_context(tmp_path), tmp_path)
    ran = []

    def spawn(command, request, *, timeout_seconds=None):
        ran.append((command, request))
        answer = {"success": True, "operation": command, "data": {"text": "guide - stored-value-kept-out-41"}}
        return SimpleNamespace(returncode=0, stdout=json.dumps(answer), stderr=""), ""

    monkeypatch.setattr(common_cli, "spawn", spawn)
    output = T.run_tool(context, "read-guide", {"request": {}})
    assert not output.is_error, output.content
    assert ran and "stored-value-kept-out-41" not in output.content
    # Off by its switch: the same call is refused.
    context.settings = A.parse_ai_assist({**A.shipped_document(), "mcp_read_tools_enabled": False})
    assert T.run_tool(context, "read-guide", {"request": {}}).is_error


def _with_mcp(context: T.ToolContext, tmp_path: Path) -> T.ToolContext:
    context.mcp = T.mcp_read_tools(_stated(tmp_path / "data"))
    context.data_dir = tmp_path / "data"
    return context
