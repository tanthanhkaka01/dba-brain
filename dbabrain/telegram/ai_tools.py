"""The assistant's tools: the MCP server's tools that only read, and nothing else (0.34.0, 1.260; 2.6.0.5).

The operator, 2026-10-31: *give the AI agent the APIs, tools, context and data it needs - read only
for now; it proposes a Telegram command and the user runs it.* 0.34.0 gave it tools of its own; 2.1
(1.569; the operator, 2026-12-11: *give it the full set of tools, read-only*) gave it the MCP server's
that only read, beside them. **2.6.0.5** (the operator, 2026-12-19, on two doors to the store under
two lists: *drop the separate tools, keep the common MCP*) took its own away - ``store_schema``,
``store_query``, ``list_files``, ``read_file``, ``grep_files``, ``run_sql``, ``bot_commands``,
``backup_runbook`` - with their fields in ``ai_assist.json``. What it is offered now is exactly what the
node's ``data/mcp_tools.json`` offers and marks read-only - ``list-targets``, ``list-objects``,
``list-files``, ``read-instance``, ``read-object``, ``read-query-plan``, ``read-file``, ``read-host``,
``read-node``, ``read-store``, ``read-config-reference``, ``read-guide``, ``check-config``,
``check-instance`` - decided and run by ``lib.mcp_calls`` as the MCP server runs it (its refusals: no
secret in or out, no route stated, a read writes only under its output folders). ``read-store`` reads
the store as it does over MCP, held to ``mcp_tools.json``'s lists: below ``store_admin_level`` only the
open tables, without the MCP calls' rows (2.6.0.2). A tool that changes something is never offered, and
one called by name anyway is refused before anything runs.

Three rules hold for every tool: **the output is redacted** of every value in the encrypted secret
store before it goes to the model or into the store; **it is cut** to ``tool_result_max_chars`` and
says so; **an error is a result** (``is_error``), never an exception out of the loop.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dbabrain.lib import errors
from dbabrain.lib import ai_assist as A
# Every value of the secret store taken out of an answer - one class, lib's, since the MCP server
# needed it too (0.38.0); this module carried a second copy of it.
from dbabrain.lib.redaction import Redactor

# The read-only check is ``lib.read_only_sql`` since 0.38.0 (1.312) - the MCP server runs SQL a model
# wrote too; the names stay importable from here.
from dbabrain.lib.read_only_sql import (  # noqa: E402,F401 - re-exported
    WRITE_FUNCTIONS, WRITE_WORDS, ReadOnlyRefusal, read_only_sql)


# --------------------------------------------------------------------------- #
# The context every tool runs in
# --------------------------------------------------------------------------- #
@dataclass
class ToolContext:
    settings: A.AiAssistSettings
    store_target: Any  # dbabrain.db.backend.StoreTarget
    tool_root: Path
    commands_path: Path
    users_path: Path
    asker_user_id: str
    redact: Redactor = field(default_factory=Redactor)
    data_dir: Path | None = None
    #: The node's own operator at its command line - who has no Telegram level.
    asker_is_operator: bool = False
    #: The MCP server's read-only tools on this node (:func:`mcp_read_tools`); None - not offered.
    mcp: "McpReadTools | None" = None
    #: The node's secret store, for a tool that completes a login from it (an MCP command tool).
    secrets: dict[str, str] = field(default_factory=dict)
    #: Whether read-store reads as an admin's for this asker (2.6.0.2): the operator at the command line, or an
    #: asker from ``store_admin_level`` up - decided by the caller, which knows the asker's level.
    store_admin: bool = False


@dataclass
class ToolOutput:
    content: str
    is_error: bool = False
    row_count: int | None = None


def _error(message: str) -> ToolOutput:
    return ToolOutput(f"ERROR: {message}", True)


# --------------------------------------------------------------------------- #
# The MCP server's tools that only read (2.1, 1.569; the only ones since 2.6.0.5)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class McpReadTools:
    """What the node's MCP server offers that only reads, and what a call is decided against."""

    settings: Any  # lib.mcp_tools.McpSettings
    entries: dict[str, dict[str, Any]]
    operations: frozenset[str]
    offered: tuple[dict[str, Any], ...]

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(tool["name"] for tool in self.offered)

    def definitions(self) -> list[dict[str, Any]]:
        """Each as a tool of the Messages API: the MCP tool's name, description and arguments, as a client is sent
        them - a command tool's ``request``, the store tool's own fields."""
        tools = []
        for tool in self.offered:
            if tool["kind"] == "store":
                spec = self.settings.tools[tool["name"]]
                schema = {"type": "object", "properties": {
                    spec.field: {"type": "string", "enum": list(tool["operations"])},
                    "table": {"type": "string", "description": "schema: one table; empty = every table you may read."},
                    "sql": {"type": "string", "description": "query: one read-only SELECT (or WITH ... SELECT)."},
                    "max_rows": {"type": "integer", "description": "query: fewer rows than the node's cap."}},
                    "required": [spec.field], "additionalProperties": False}
            else:
                request = {**tool["request_schema"], "description": "The command's request."}
                schema = {"type": "object", "properties": {"request": request}, "required": ["request"],
                          "additionalProperties": False}
            tools.append({"name": tool["name"], "description": tool["description"], "input_schema": schema})
        return tools


def mcp_read_tools(data_dir: Path) -> McpReadTools:
    """The read-only MCP tools ``data/mcp_tools.json`` offers on this node, in the server's order - the same list
    ``dbabrain mcp tools`` prints, kept to those marked read-only (``lib.mcp_calls.offered_tools``)."""
    from dbabrain.lib import mcp_calls
    from dbabrain.lib import mcp_tools as M

    settings, reference, operations = mcp_calls.load_catalog(data_dir=data_dir)
    # 2.2 (1.593): a restore's plan by its entry runs on the MCP server, which starts backup_restore itself; the
    # assistant reaches common.cli only, so check-instance is offered here without its `restore` check.
    entries = {command: entry for command, entry in M.command_entries(reference).items()
               if command not in M.ENTRY_COMMANDS}
    offered = tuple(tool for tool in mcp_calls.offered_tools(settings, entries, operations)
                    if tool["read_only"] and tool["kind"] in ("command", "store"))
    return McpReadTools(settings=settings, entries=entries, operations=frozenset(operations), offered=offered)


def _rooted(request: dict[str, Any], data_dir: Path) -> dict[str, Any]:
    """A relative ``path`` / ``folder`` on this node read from the tool root.

    ORD 535 P05 (the tanthanhkaka02 run): asked about this install, the model called read-file with
    `data/db_instances.json` four times and met "path must be absolute" each time. A request that names a server or a
    host is that machine's, and stays as given; '.' and '..' stay too, for read-file to refuse."""
    if request.get("server_id") or request.get("host") or request.get("target"):
        return request
    root = Path(data_dir).parent
    out = dict(request)
    for key in ("path", "folder"):
        value = out.get(key)
        if isinstance(value, str) and value.strip() and not (value.startswith(("/", "\\")) or value[1:3] in (":\\", ":/")):
            out[key] = str(root) + ("\\" if "\\" in str(root) else "/") + value
    return out


def _store_read(context: ToolContext, command: str, arguments: dict[str, Any]) -> ToolOutput:
    """``read-store`` as the MCP server's ``_store_tool`` runs it: the node's limits and lists, the asker's level."""
    from dbabrain.db.read_only_query import store_query, store_schema
    from dbabrain.lib import mcp_tools as M
    from dbabrain.lib import result_format

    settings = context.mcp.settings
    reading = settings.store_reading(admin=context.store_admin)
    if command == "store-schema":
        answer = store_schema(context.store_target, table=str(arguments.get("table") or ""),
                              blocked_tables=settings.store_blocked_tables, reading=reading)
        return ToolOutput(result_format.compact_json(answer), False,
                          None if "table" in answer else len(answer["tables"]))
    asked = arguments.get("max_rows") or settings.store_query_max_rows
    answer = store_query(context.store_target, str(arguments.get("sql") or ""),
                         max_rows=min(int(asked), settings.store_query_max_rows),
                         timeout_seconds=settings.store_query_timeout_seconds,
                         blocked_tables=settings.store_blocked_tables, reading=reading)
    # The store keeps what servers said - a job's message, a remote error_text: the estate's text (ORD 526, I1).
    return ToolOutput(result_format.compact_json(M.marked_untrusted("store-query", answer)), False,
                      int(answer["row_count"]))


def _mcp_tool(context: ToolContext, name: str, args: dict[str, Any]) -> ToolOutput:
    """One read-only MCP tool, decided and run by ``lib.mcp_calls`` as the MCP server runs it."""
    from dbabrain.lib import mcp_calls
    from dbabrain.lib import mcp_tools as M
    from dbabrain.lib import result_format
    from dbabrain.transport import common_cli

    tools = context.mcp
    if tools is None or name not in tools.names:
        return _error(f"no tool {name} is available.")
    spec = tools.settings.tools.get(name)
    try:
        if spec is not None and spec.kind == "store":
            arguments = mcp_calls.store_arguments(tools.settings, name, args)
            _spec, operation, _request, _server = mcp_calls.resolve(tools.settings, tools.entries, name, arguments)
            return _store_read(context, operation.command, arguments)
        request = args.get("request") if isinstance(args.get("request"), dict) else {}
        request = _rooted(request, context.data_dir or context.commands_path.parent)
        _spec, operation, request, _server = mcp_calls.resolve(tools.settings, tools.entries, name,
                                                                {"request": request})
        if not M.operation_read_only(operation, set(tools.operations)):
            # The offered list holds only tools that read; held here as well, per operation, whatever is asked.
            return _error(f"{name} {operation.command} changes something - the assistant only reads.")
        envelope, ok = mcp_calls.command_call(
            tools.settings, tools.entries, set(tools.operations), operation.command, request,
            data_dir=context.data_dir or context.commands_path.parent, secrets=lambda: context.secrets,
            spawn=common_cli.spawn)
    except (mcp_calls.McpToolError, errors.DbaBrainError) as exc:
        return _error(str(exc))
    text = result_format.compact_json(envelope)
    return ToolOutput(text if ok else f"ERROR: {text}", not ok, None)


# --------------------------------------------------------------------------- #
# Definitions and dispatch
# --------------------------------------------------------------------------- #
def tool_definitions(settings: A.AiAssistSettings, mcp: McpReadTools | None = None) -> list[dict[str, Any]]:
    """The tools the model is offered: none when ``tools_mode`` is off or ``mcp_read_tools_enabled`` is false, else
    the node's read-only MCP tools in the server's order - the list is part of the cached prefix, so it never changes
    between questions."""
    if settings.tools_mode == "off" or mcp is None or not settings.mcp_read_tools_enabled:
        return []
    return mcp.definitions()


def run_tool(context: ToolContext, name: str, raw_input: Any) -> ToolOutput:
    """Run one tool by name; anything that goes wrong is a result, and every result is redacted."""
    if (context.settings.tools_mode == "off" or not context.settings.mcp_read_tools_enabled
            or context.mcp is None or name not in context.mcp.names):
        return ToolOutput(f"ERROR: no tool {name} is available.", True)
    args = raw_input if isinstance(raw_input, dict) else {}
    try:
        output = _mcp_tool(context, name, args)
    except Exception as exc:  # noqa: BLE001 - a tool's failure is the model's to read, not the loop's to die of.
        output = _error(f"{type(exc).__name__}: {exc}")
    output.content = context.redact(output.content)
    return output


def for_the_model(output: ToolOutput, max_chars: int) -> str:
    """What the model reads: the result, cut to ``max_chars`` with the cut said."""
    if len(output.content) <= max_chars:
        return output.content
    return (output.content[:max_chars]
            + f"\n... cut: {len(output.content) - max_chars} more characters. Narrow the query or read in parts.")
