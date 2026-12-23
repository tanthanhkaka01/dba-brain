"""An MCP tool states its request's fields in its input schema, not in prose.

Every command tool takes one ``request`` object, and the SDK advertised it as an object of any shape: the fields
were a list inside the description, which an agent had to read as text before it could build a call, and which
Glama's score of the server (2026-11-26) counted as parameters left undocumented. The schema is now its
model's own - each field's type, allowed values, bounds and purpose, and which are required - and the prose list is gone.

What the node fills from its inventory (the connection, the host login, the policy, the rules, the secrets) is left
out, and ``server_id`` leads: the agent names a server and is never offered a place to put a password.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from dbabrain.lib import mcp_schema, mcp_select
from dbabrain.lib import mcp_tools as M
from dbabrain.lib import shared_objects
from dbabrain.lib.data_sources import request_fill
from dbabrain.mcp import server as S

REPO = Path(__file__).resolve().parents[2]


def _node(tmp_path):
    catalogue = json.loads((REPO / "dbabrain/common/catalogue/emergency_operations.json").read_text(encoding="utf-8"))
    return S.Node(data_dir=tmp_path, config_path=None, settings=M.parse_mcp_tools(dict(M.DEFAULTS)),
                  reference=shared_objects.load(), operations=M.operation_commands(catalogue))


def _requests():
    """Each command operation's own request as an agent is sent it: (its key, its command, its schema)."""
    for tool, spec in M.TOOLS.items():
        if spec.kind != "command":
            continue
        for value, operation in spec.operations.items():
            yield (M.operation_key(tool, value), "run-sql" if operation.command == M.SQL_WRITE_TOOL else operation.command,
                   mcp_schema.request_model(tool, (value,), choosing=False).model_json_schema())


def test_every_field_of_the_reference_becomes_a_property_with_its_purpose():
    schema = mcp_schema.request_model("read-instance", tuple(M.TOOLS["read-instance"].operations)).model_json_schema()
    view = schema["properties"]["view"]
    assert view["type"] == "string" and view["enum"] == list(M.TOOLS["read-instance"].operations)
    rows = schema["properties"]["max_rows"]
    assert rows["type"] == "integer" and rows["minimum"] == 1 and rows["maximum"] == 1000
    assert all(prop.get("description") for prop in schema["properties"].values())


def test_a_field_the_node_fills_is_never_offered_and_server_id_leads():
    seen = 0
    for key, command, schema in _requests():
        fills = request_fill.FILLS.get(command, ())
        hidden = {name for kind in fills for name in M.FILLED_FIELDS.get(kind, ())}
        assert not hidden & set(schema["properties"]), key
        if "server_id" in schema["properties"] and fills:
            seen += 1
            assert next(iter(schema["properties"])) == "server_id", key
    assert seen > 30


def test_a_field_an_mcp_request_is_refused_for_is_never_offered():
    """A secret, or how a server is reached: the call refuses them, so the schema must not invite them."""
    refused = set(M.SECRET_KEYS) | {"sql_access"}
    assert sorted(f"{key}.{name}" for key, _command, schema in _requests() for name in schema["properties"]
                  if name in refused) == []


def test_every_reference_type_is_a_json_schema_type():
    """A type the schema could not carry would leave a field untyped without anyone noticing."""
    entries = M.command_entries(shared_objects.load())
    unknown = sorted({str(f.get("type")) for e in entries.values() for f in e.get("fields") or []}
                     - {"string", "boolean", "object", "integer", "array", "number"})
    assert unknown == []


def test_a_required_field_is_required_in_the_schema():
    own = M.tool_entries(shared_objects.load())
    fields = {M.operation_key(tool, value): spec.field for tool, spec in M.TOOLS.items() for value in spec.operations}
    for key, _command, schema in _requests():
        expected = [f["field"] for f in own[key]["fields"] if f.get("required") and f["field"] != fields[key]]
        assert sorted(schema.get("required", [])) == sorted(expected), key


def test_the_sdk_advertises_the_schema_and_the_description_no_longer_lists_fields(tmp_path):
    pytest.importorskip("mcp.server")
    node = _node(tmp_path)
    server = S.build_server(node)
    tools = {tool.name: tool for tool in asyncio.run(server.list_tools())}
    request = tools["read-object"].input_schema["properties"]["request"]
    assert request["type"] == "object" and "object" in request["properties"] and "connection" not in request["properties"]
    assert request["properties"]["view"]["enum"] == ["table", "source"] and request["required"][0] == "view"
    assert set(tools["read-object"].input_schema["properties"]) == {"request"}
    assert all("Request fields" not in tool.description for tool in tools.values() if tool.name != "read-store")
    store = tools["read-store"].input_schema
    assert store["properties"]["view"]["enum"] == ["schema", "query"] and store["required"] == ["view"]
    # run-select offers its own request (2.7.0.25): the fields of input_mcp_run_select, server_id and the statement
    # leading, nothing that keeps a change - and its answers as outputSchema. run-sql-write keeps commit.
    write = tools[M.SQL_WRITE_TOOL].input_schema["properties"]["request"]["properties"]
    read = tools["run-select"].input_schema["properties"]["request"]
    assert list(read["properties"]) == mcp_select.request_fields() and read["required"] == ["server_id"]
    assert "commit" in write and "commit" not in read["properties"]
    assert [ref["$ref"].rsplit("/", 1)[-1] for ref in tools["run-select"].output_schema["anyOf"]] == [
        "McpRunSelectAnswer", "McpRunSelectRenderedAnswer"]
    # Every tool states its answers (2.7.0.27): the answers of each of its operations, once each.
    from dbabrain.lib import mcp_answers, model_rules

    for name, tool in tools.items():
        stated = [ref["$ref"].rsplit("/", 1)[-1] for ref in tool.output_schema.get("anyOf", [tool.output_schema])
                  if "$ref" in ref] or [tool.output_schema.get("title")]
        assert stated == [model_rules.model_of(answer).__name__ for answer in
                          mcp_answers.tool_answers(name, M.TOOLS)], name
