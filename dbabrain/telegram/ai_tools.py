"""The assistant's tools: the MCP server's tools that only read, and nothing else (0.34.0).

The rule: *give the AI agent the APIs, tools, context and data it needs - read only for now; it proposes a Telegram
command and the user runs it.* 0.34.0 gave it tools of its own; 2.1 (*give it the full set of tools, read-only*) gave
it the MCP server's that only read, beside them. **2.6** (on two doors to the store under two lists: *drop the
separate tools, keep the common MCP*) took its own away - ``store_schema``, ``store_query``, ``list_files``,
``read_file``, ``grep_files``, ``run_sql``, ``bot_commands``, ``backup_runbook`` - with their fields in
``ai_assist.json``. What it is offered now is exactly what the node's ``data/mcp_tools.json`` offers and marks
read-only - ``list-targets``, ``list-objects``, ``list-files``, ``read-instance``, ``read-object``,
``read-query-plan``, ``read-file``, ``read-host``, ``read-node``, ``read-store``, ``read-config-reference``,
``read-guide``, ``check-config``, ``check-instance`` - run by ``lib.mcp_calls`` as the MCP server runs it (its
refusals: no secret in or out, no route stated, a read writes only under its output folders). A tool that changes
something is never offered, and one called by name anyway is refused before anything runs.

**Since 2.7 as the person who asks** (*by the user of the person asking*). Each call is read, stored, decided and run as
the MCP user the asker is (``telegram.ai_asker``), in the order a call over MCP is (``lib.mcp_held``) and with that user
read **now**: one switched off between two calls of one question is refused at the second. What is offered is what that
user reaches (``lib.mcp_access.tools_reachable``); every call, refused ones too, is a row of ``mcp_requests`` under
them. So a text a tool read from a server, which asks for more, reaches what the person does and nothing else.

Three rules hold for every tool: **the output is redacted** of every value in the encrypted secret
store before it goes to the model or into the store; **it is cut** to ``tool_result_max_chars`` and
says so; **an error is a result** (``is_error``), never an exception out of the loop.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from dbabrain.lib import ai_assist as A
from dbabrain.lib import mcp_access
from dbabrain.lib import mcp_tools as M
from dbabrain.lib import result_format
# Every value of the secret store taken out of an answer - one class, lib's, since the MCP server
# needed it too (0.38.0); this module carried a second copy of it.
from dbabrain.lib.redaction import Redactor

# The read-only check is ``lib.read_only_sql`` since 0.38.0 - the MCP server runs SQL a model
# wrote too; the names stay importable from here.
from dbabrain.lib.read_only_sql import (  # noqa: E402,F401 - re-exported
    WRITE_FUNCTIONS, WRITE_WORDS, ReadOnlyRefusal, read_only_sql)
from dbabrain.telegram.ai_asker import Asker, NoMcpUser, as_the_assistants


# --------------------------------------------------------------------------- #
# The context every tool runs in
# --------------------------------------------------------------------------- #
@dataclass
class ToolContext:
    settings: A.AiAssistSettings
    store_target: Any  # dbabrain.db.backend.StoreTarget
    data_dir: Path
    #: The node's MCP tools that only read (:func:`mcp_read_tools`); None - no tool runs for this question.
    mcp: "McpReadTools | None" = None
    #: Who asks, as an MCP user of the node. None with ``mcp`` None only: a tool never runs as nobody.
    asker: Asker | None = None
    redact: Redactor = field(default_factory=Redactor)
    #: The node's secret store, for a tool that completes a login from it (an MCP command tool).
    secrets: dict[str, str] = field(default_factory=dict)
    #: How many calls of this question ran - what the answer says of one that was stopped after some did.
    ran: int = 0


@dataclass
class ToolOutput:
    content: str
    is_error: bool = False
    row_count: int | None = None
    #: Redacted where it was made, string by string (``Redactor.json_text``). Read once more as one text, a shape runs over
    #: the quote that ends a string: ``"password: no"}`` lost its quote and its brace, and the answer was no JSON.
    redacted: bool = False


def _error(message: str, *, redacted: bool = False) -> ToolOutput:
    return ToolOutput(f"ERROR: {message}", True, redacted=redacted)


def _as_read(context: ToolContext, output: ToolOutput) -> ToolOutput:
    """``output`` as the model reads it and the store keeps it: redacted, once, with what draws nothing written out."""
    output.content = result_format.shown(output.content if output.redacted else context.redact(output.content))
    output.redacted = True
    return output


# --------------------------------------------------------------------------- #
# The MCP server's tools that only read (2.1; the only ones since 2.6)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class McpReadTools:
    """What the node's MCP server offers that only reads, and what a call is decided against."""

    settings: Any  # lib.mcp_tools.McpSettings
    entries: dict[str, dict[str, Any]]
    operations: frozenset[str]
    offered: tuple[dict[str, Any], ...]
    #: Each operation's own request entry (lib.mcp_tools.tool_entries): a call is held to it.
    tool_entries: dict[str, dict[str, Any]]
    #: The node's reference: which field of a request names a server, a file of the node (lib.mcp_access).
    reference: list[dict[str, Any]]

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(tool["name"] for tool in self.offered)

    def reached_by(self, asker: Asker) -> "McpReadTools":
        """Those of these tools the asker's user may call somewhere, so the model does not try what would be refused.
        A convenience, as over MCP: the check at the call is what holds. :class:`NoMcpUser` when nobody may."""
        user, snapshot = asker.standing()
        reached = mcp_access.tools_reachable(user, levels=snapshot.levels, tools=self.settings.tools)
        return replace(self, offered=tuple(tool for tool in self.offered if tool["name"] in reached))

    def definitions(self) -> list[dict[str, Any]]:
        """Each as a tool of the Messages API: the MCP tool's name, description and arguments, as a client is sent
        them - a command tool's ``request``, the store tool's own fields."""
        tools = []
        for tool in self.offered:
            tools.append({"name": tool["name"], "description": tool["description"],
                          "input_schema": tool["input_schema"]})
        return tools


def mcp_read_tools(data_dir: Path) -> McpReadTools:
    """The read-only MCP tools ``data/mcp_tools.json`` offers on this node, in the server's order - the same list
    ``dbabrain mcp tools`` prints, kept to those marked read-only (``lib.mcp_calls.offered_tools``)."""
    from dbabrain.lib import mcp_calls

    settings, reference, operations = mcp_calls.load_catalog(data_dir=data_dir)
    # 2.2: a restore's plan by its entry runs on the MCP server, which starts backup_restore itself; the
    # assistant reaches common.cli only, so check-instance is offered here without its `restore` check.
    entries = {command: entry for command, entry in M.command_entries(reference).items()
               if command not in M.ENTRY_COMMANDS}
    own = M.tool_entries(reference)
    offered = tuple(tool for tool in mcp_calls.offered_tools(settings, entries, operations)
                    if tool["read_only"] and tool["kind"] in ("command", "store"))
    return McpReadTools(settings=settings, entries=entries, operations=frozenset(operations), offered=offered,
                        tool_entries=own, reference=reference)


def _rooted(request: dict[str, Any], data_dir: Path) -> dict[str, Any]:
    """A relative ``path`` / ``folder`` on this node read from the tool root.

    In a first-install run, asked about this install, the model called read-file with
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


def _store_read(context: ToolContext, command: str, arguments: dict[str, Any], *, admin: bool) -> ToolOutput:
    """``read-store`` as the MCP server's ``_store_tool`` runs it: the node's limits and lists, and below the admin level
    its open tables only."""
    from dbabrain.db.read_only_query import store_query, store_schema

    settings = context.mcp.settings
    reading = settings.store_reading(admin=admin)
    if command == "store-schema":
        answer = store_schema(context.store_target, table=str(arguments.get("table") or ""),
                              blocked_tables=settings.store_blocked_tables, reading=reading)
        return ToolOutput(context.redact.json_text(M.marked_untrusted(command, answer)), False,
                          None if "table" in answer else len(answer["tables"]), redacted=True)
    asked = arguments.get("max_rows") or settings.store_query_max_rows
    answer = store_query(context.store_target, str(arguments.get("sql") or ""),
                         max_rows=min(int(asked), settings.store_query_max_rows),
                         timeout_seconds=settings.store_query_timeout_seconds,
                         blocked_tables=settings.store_blocked_tables, reading=reading)
    # The store keeps what servers said - a job's message, a remote error_text: the estate's text.
    return ToolOutput(context.redact.json_text(M.marked_untrusted("store-query", answer)), False,
                      int(answer["row_count"]), redacted=True)


def _mcp_tool(context: ToolContext, name: str, args: dict[str, Any]) -> ToolOutput:
    """One call of the model's, as the MCP user of the person who asked: its row written, held to that user now, run -
    the order of ``mcp.server``'s calls, each step "refused unless". Nothing runs unrecorded."""
    from dbabrain.db import mcp_requests as R
    from dbabrain.lib import mcp_held as H

    tools, asker = context.mcp, context.asker
    # Who they are, read at this call: a user switched off since the question began is off now.
    try:
        user_id, snapshot = asker.user_id(), asker.snapshot()
    except NoMcpUser as exc:
        asker.stopped = str(exc)
        return _error(f"{name} did not run - {exc}")
    why = asker.why_none(snapshot, user_id)
    asker.stopped = why or asker.stopped

    request = args.get("request")
    arguments = {**args, "request": _rooted(request, context.data_dir)} if isinstance(request, dict) else dict(args)
    arguments, resolved, failure = H.resolved(tools.settings, tools.reference, name, arguments)
    if resolved is None:
        names, servers = H.sent_names(tools.settings, name, arguments)
        stated = H.Stated(servers, [])
    else:
        names = H.resolved_names(resolved)
        stated = H.stated_by(resolved[1], resolved[2], reference=tools.reference, inventory_document=snapshot.inventory,
                             server_ids=[resolved[3]] if resolved[3] else [])
    try:
        store = asker.users.store()
        tie = R.live_binding(store, user_id)
        if tie is None or snapshot.settings is None:
            # No row can hold it: no such user, one tied to no email, or settings that do not say what it is stored under.
            return _error(f"{name} did not run - {why or 'its request could not be stored.'}")
        request_id = R.request_received(
            store, user_id=user_id, account=tie["account"], via="local", security_level=snapshot.settings.security_level,
            tool_sent=name, request_json=context.redact.json_text(arguments),
            oauth_client_id=asker.asker_id, oauth_client_name=A.MCP_APP, server_ids=stated.server_ids, **names)
    except Exception as exc:  # noqa: BLE001 - whatever stops the row, the call does not run
        return _not_stored(asker, name, exc)

    def refused(verdict: str, detail: str) -> ToolOutput:
        detail = context.redact(detail)
        try:
            R.request_verdict(store, request_id, verdict=verdict, detail=detail)
        except Exception as exc:  # noqa: BLE001 - refused either way; the failure is the answer
            return _not_stored(asker, name, exc)
        return _error(detail)

    if why and snapshot.users is None:
        return refused(H.REFUSED_USERS_FILE, f"{user_id}: {name} refused - {why}")
    if name not in tools.names or (resolved is not None
                                   and not M.operation_read_only(resolved[1], set(tools.operations))):
        # Whoever asks: what an admin's own MCP client may run, the assistant still does not.
        return refused(H.REFUSED_REQUEST, f"no tool {name} is available - the assistant has this node's MCP tools that "
                                          "only read, and no other.")
    if resolved is None:
        return refused(H.REFUSED_REQUEST, f"{type(failure).__name__}: {failure}")
    user = snapshot.users.user_by_id(user_id)
    held = H.held_to_its_user(
        snapshot.users, as_the_assistants(user) if user is not None else None, user_id=user_id, tool=name,
        operation=resolved[1], request=resolved[2], stated=stated, reference=tools.reference,
        inventory_document=snapshot.inventory, levels=snapshot.levels, tools=tools.settings.tools, app=A.MCP_APP,
        data_dir=context.data_dir)
    if held.logged:
        print(f"dbabrain assistant: request {request_id} ({name}) refused - {held.logged}", file=sys.stderr)
    if not held.allowed:
        return refused(held.verdict, held.detail)

    def allowed() -> None:
        R.request_verdict(store, request_id, verdict=R.ALLOWED, detail=held.detail)
        R.request_running(store, request_id)

    gate = H.Gate(allowed)
    try:
        output, said = _run(context, name, resolved, arguments, held, gate)
    except R.McpRequestNotStored as exc:
        return _not_stored(asker, name, exc)
    if not gate.passed:
        return refused(H.REFUSED_REQUEST, said)
    context.ran += 1
    # Kept as the model is sent it: redacted, and cut where it is.
    output = _as_read(context, output)
    sent = for_the_model(output, int(context.settings.tool_result_max_chars))
    try:
        R.request_finished(store, request_id, status="failed" if output.is_error else "done", result_json=sent,
                           error_text=context.redact(said)[:4000] if output.is_error else None)
    except Exception as exc:  # noqa: BLE001 - answered: a result that is not recorded is not sent
        print(f"dbabrain assistant: request {request_id} ({name}) ran, and its result was not recorded ({exc})",
              file=sys.stderr)
        return _error(f"{name} ran, and its result could not be recorded ({type(exc).__name__}) - every call is stored "
                      "with its result, and its answer is not sent unrecorded.")
    return output


def _not_stored(asker: Asker, name: str, exc: Exception) -> ToolOutput:
    print(f"dbabrain assistant: {name} refused, not stored - {type(exc).__name__}: {str(exc)[:300]}", file=sys.stderr)
    asker.stopped = (f"every call is stored before it runs, and {name} could not be - this node's store is the reason; an "
                     "administrator sees why in the assistant's log.")
    return _error(f"{name} did not run - {asker.stopped}")


def _run(context: ToolContext, name: str, resolved: Any, arguments: dict[str, Any], held: Any, gate: Any
         ) -> tuple[ToolOutput, str]:
    """The call itself, the gate passed right before anything starts - ``(output, why it failed)``. Raises only
    ``McpRequestNotStored`` (from the gate): then nothing ran."""
    from dbabrain.db.mcp_requests import McpRequestNotStored
    from dbabrain.lib import mcp_calls
    from dbabrain.lib import mcp_held as H
    from dbabrain.transport import common_cli

    tools, (spec, operation, _request, _server_id) = context.mcp, resolved

    def spawn(*spawn_args: Any, **kwargs: Any) -> Any:
        gate()
        return common_cli.spawn(*spawn_args, **kwargs)

    try:
        mcp_calls.hold(tools.settings, tools.tool_entries, name, arguments)
        if spec.kind == "store":
            gate()
            return _store_read(context, operation.command, arguments, admin=held.admin), ""
        envelope, ok = mcp_calls.command_call(
            tools.settings, tools.entries, set(tools.operations), operation.command, held.request,
            data_dir=context.data_dir, secrets=lambda: context.secrets, spawn=spawn, admin=held.admin)
        if held.reach is not None:
            envelope = H.targets_of(envelope, held.reach)
    except McpRequestNotStored:
        raise
    except Exception as exc:  # noqa: BLE001 - the model reads why, and the row keeps it
        why = f"{type(exc).__name__}: {exc}"
        if not gate.passed:
            return _error(why), why
        # What failed while it ran may speak in a server's words - the store's driver among them.
        return _error(context.redact.json_text(M.marked_untrusted(
            operation.command, {"success": False, "error": why})), redacted=True), why
    text = context.redact.json_text(envelope)
    return ToolOutput(text if ok else f"ERROR: {text}", not ok, redacted=True), "" if ok else H.error_of(envelope, text)


# --------------------------------------------------------------------------- #
# Definitions and dispatch
# --------------------------------------------------------------------------- #
def tool_definitions(settings: A.AiAssistSettings, mcp: McpReadTools | None = None) -> list[dict[str, Any]]:
    """The tools the model is offered: none when ``tools_mode`` is off or ``mcp_read_tools_enabled`` is false, or for a
    person who is no MCP user (``mcp`` None); else those of :meth:`McpReadTools.reached_by`, in the server's order - the
    list is part of the cached prefix, so one person's never changes between questions while their rights do not."""
    if settings.tools_mode == "off" or mcp is None or not settings.mcp_read_tools_enabled:
        return []
    return mcp.definitions()


def run_tool(context: ToolContext, name: str, raw_input: Any) -> ToolOutput:
    """Run one tool by name; anything that goes wrong is a result, and every result is redacted."""
    if (context.settings.tools_mode == "off" or not context.settings.mcp_read_tools_enabled
            or context.mcp is None or context.asker is None):
        return ToolOutput(f"ERROR: no tool {name} is available.", True)
    args = raw_input if isinstance(raw_input, dict) else {}
    try:
        output = _mcp_tool(context, name, args)
    except Exception as exc:  # noqa: BLE001 - a tool's failure is the model's to read, not the loop's to die of.
        output = _error(f"{type(exc).__name__}: {exc}")
    return _as_read(context, output)


def for_the_model(output: ToolOutput, max_chars: int) -> str:
    """What the model reads: the result, cut to ``max_chars`` with the cut said."""
    if len(output.content) <= max_chars:
        return output.content
    return (output.content[:max_chars]
            + f"\n... cut: {len(output.content) - max_chars} more characters. Narrow the query or read in parts.")
