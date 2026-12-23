"""An MCP operation that names one server says ``server_id`` to an agent as the server list-targets names.

2.7.0.27 gave each operation its own request, its fields taken from its command's entry - and with them the purposes
written for a person at the CLI. dbabrain.dev's catalogue then read ``server_id`` as *"The machine by its key, when not
in target."* on 31 operations: a step back for an agent, which needs to know where the name comes from (list-targets)
and that it never sends the login. Where the node completes the login from the server's record, the field is said
that way; where it does not - an instance being added, a login being removed - the command's own words stay.
"""

from __future__ import annotations

from dbabrain.lib import mcp_schema
from dbabrain.lib import mcp_tools as M
from dbabrain.lib.data_sources import request_fill

#: What the field says wherever the node completes the login from the server's record - each such operation's own
#: entry in the reference says it (2.7.0.38; put in by the schema's second builder until then).
SAID = ("The server, as list-targets names it; its login is completed from this node's inventory and encrypted "
        "secret store.")
#: Commands of two servers, each named inside its side (``source`` / ``destination``).
TWO_SIDED = frozenset({"relay-file", "copy-schema", "compare-databases"})


def _names_a_server(command: str) -> bool:
    return bool(request_fill.FILLS.get(command)) and command not in TWO_SIDED


def _operations():
    for tool, spec in M.TOOLS.items():
        if spec.kind != "command":
            continue
        for value, operation in spec.operations.items():
            command = "run-sql" if operation.command == M.SQL_WRITE_TOOL else operation.command
            schema = mcp_schema.request_model(tool, (value,), choosing=False).model_json_schema()
            yield M.operation_key(tool, value), command, schema


def test_every_operation_the_node_fills_says_server_id_as_the_server_list_targets_names():
    said = {key: schema["properties"]["server_id"].get("description")
            for key, command, schema in _operations()
            if _names_a_server(command) and "server_id" in schema["properties"]}

    assert len(said) > 30, "the operations that name one server are the most of them"
    assert {key: text for key, text in said.items() if text != SAID} == {}


def test_an_operation_the_node_does_not_fill_keeps_its_commands_words():
    """``manage-instance add`` names an instance that is not in the inventory yet: list-targets cannot name it."""
    kept = {key: schema["properties"]["server_id"].get("description")
            for key, command, schema in _operations()
            if not _names_a_server(command) and "server_id" in schema["properties"]}

    assert kept, "some operations name a server the node does not complete"
    assert all(text != SAID for text in kept.values())
