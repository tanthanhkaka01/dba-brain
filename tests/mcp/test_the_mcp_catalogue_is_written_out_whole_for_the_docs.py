"""``dbabrain mcp docs`` writes everything the shipped MCP tools are, for the docs that describe them.

dbabrain.dev's ``/mcp/docs/`` page was written by hand from one node's ``mcp tools --json``: a tool, an operation or a
hint changed in dbabrain reached the page only when someone remembered. The site now builds its tool sections from
this document and refuses a page that says otherwise (the operator, 2026-12-09: *the JSON with every piece of
information, nothing missing, the descriptions too*). So the document must be the product's - the same on every
machine, whatever a node switched off - and whole: what a client is sent (description, input schema, annotations),
and what a reader needs beside it (each operation's own line, its command and old names, its own request, the key,
the emergency price), the server's instructions, the shipped settings, and why a name is not a tool.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("mcp.server")

from dbabrain.lib import mcp_tools as M  # noqa: E402
from dbabrain.mcp import server  # noqa: E402

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def document():
    return server.catalogue_document()


def test_every_shipped_tool_is_there_in_the_catalogues_order_with_every_operation(document):
    assert [tool["name"] for tool in document["tools"]] == list(M.TOOLS)
    for tool in document["tools"]:
        assert [op["value"] for op in tool["operations"]] == list(M.TOOLS[tool["name"]].operations), tool["name"]


def test_each_operation_of_a_tool_of_several_has_its_own_line_of_the_description(document):
    for tool in document["tools"]:
        for op in tool["operations"]:
            if op["value"]:
                assert op["description"], f"{tool['name']} {op['value']}: no line of its own in the description"
                assert op["description"] in " ".join(tool["description"].split()), (tool["name"], op["value"])


def test_a_tool_is_what_a_client_is_sent(document, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    shipped = Path(server.__file__).resolve().parent / "catalogue" / M.FILE_NAME
    (data / M.FILE_NAME).write_text(shipped.read_text(encoding="utf-8"), encoding="utf-8")
    sent = server.build_server(server.load_node(tool_root=tmp_path, data_dir=data))
    for tool in document["tools"]:
        registered = sent._tool_manager.get_tool(tool["name"])
        assert tool["description"] == registered.description
        assert tool["input_schema"] == registered.parameters
        assert tool["annotations"]["readOnlyHint"] is registered.annotations.read_only_hint is tool["read_only"]
        assert tool["annotations"]["destructiveHint"] is registered.annotations.destructive_hint


def test_each_operation_says_its_command_names_request_key_and_price(document):
    for tool in document["tools"]:
        for op in tool["operations"]:
            assert op["command"] in op["names"]
            assert set(op["former_names"]) <= set(op["names"])
            assert isinstance(op["read_only"], bool) and isinstance(op["needs_key"], bool)
            assert isinstance(op["emergency"], bool)
            if tool["kind"] == "command":
                assert op["request_schema"]["type"] == "object"
                assert op["required"] == list(op["request_schema"].get("required") or [])
                assert not set(op["states"]) & set(op["request_schema"]["properties"]), (tool["name"], op["value"])
        assert tool["read_only"] is all(op["read_only"] for op in tool["operations"])
        assert tool["emergency"] is any(op["emergency"] for op in tool["operations"])


def test_the_counts_add_up(document):
    tools = document["tools"]
    counts = document["counts"]
    assert counts["tools"] == len(tools) == counts["read_only"] + counts["changing"]
    assert counts["operations"] == sum(len(tool["operations"]) for tool in tools)


def test_the_server_its_settings_and_the_names_that_are_not_tools_are_said(document):
    assert document["server"]["instructions"] == server.INSTRUCTIONS
    shipped = json.loads((REPO / "dbabrain" / "mcp" / "catalogue" / M.FILE_NAME).read_text(encoding="utf-8"))
    assert document["settings"] == {key: value for key, value in shipped.items() if not key.startswith("_")}
    assert set(document["not_tools"]) >= M.OFF_MCP_TOOLS | M.NODE_ONLY_TOOLS | M.TERMINAL_TOOLS
    assert all(reason for reason in document["not_tools"].values())


def test_the_document_is_the_products_not_a_nodes(document, tmp_path, monkeypatch):
    """A node that switched tools off, or chose the grouped set, still writes the shipped catalogue."""
    data = tmp_path / "data"
    data.mkdir()
    (data / M.FILE_NAME).write_text(json.dumps({"disabled_tools": ["run-cmd", "list-objects"], "tool_set": "grouped"}),
                                    encoding="utf-8")
    monkeypatch.setenv("DBABRAIN_HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    again = server.catalogue_document()
    assert again["tool_set"] == "by-object"
    assert [tool["name"] for tool in again["tools"]] == [tool["name"] for tool in document["tools"]]


def test_the_command_writes_it_as_utf8_json(tmp_path):
    out = tmp_path / "mcp.json"
    done = subprocess.run([sys.executable, "-m", "dbabrain.mcp.cli", "docs", "--out", str(out)],
                          capture_output=True, text=True, cwd=REPO)
    assert done.returncode == 0, done.stderr
    raw = out.read_bytes()
    assert b"\r\n" not in raw
    written = json.loads(raw.decode("utf-8"))
    assert written["counts"]["tools"] == len(M.TOOLS)
