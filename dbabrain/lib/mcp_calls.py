"""One MCP tool call's decided half: which tools a node offers, what a call runs, and what its answer is (2.1, 1.569).

The operator, 2026-12-11, on the report pages' corner box: *give it the full set of tools, read-only* (the assistant). The
tools that read are the MCP server's (``list-targets``, ``read-instance``, ``check-config`` ...), and the assistant
lives in another app (``telegram``) - an app never imports another (R01) nor runs its CLI (R42), and no two apps
implement one operation (R11). So what the MCP server decided inside ``dbabrain.mcp.server`` - the offered list, the
choice of an operation, the refusals before anything runs, the shaping of the envelope after - is here, pure, and
both apps call it: the MCP server for every tool, the assistant for the read-only ones.

What is not here is the one thing ``lib`` may not do (R07): start the process. The caller hands its ``spawn`` (the
transport's ``common_cli.spawn``) to :func:`command_call`; the store tools (``read-store``) are the caller's too.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from dbabrain.lib import errors
from dbabrain.lib import mcp_tools as M
from dbabrain.lib import result_format
from dbabrain.lib.redaction import mask_sensitive_text


class McpToolError(errors.RequestError):
    """A call the server refuses before running anything."""


#: Where a secret goes instead of an MCP request (0.39.0).
TYPE_IT_AT_THE_NODE = (
    "Type it on the node itself, where it is stored encrypted and never echoed - `dbabrain common secret-set -` (the "
    "request on stdin), or `dbabrain ai-key` for the assistant's key - then name it here by its reference "
    "(`password_ref`). A login the node completes from its own store needs nothing: name the server_id.")

#: The most of a ``sql_file`` run-sql reads: a report, not a dump.
MAX_SQL_FILE_BYTES = 1_000_000


def load_catalog(*, data_dir: Path) -> tuple[M.McpSettings, list[dict[str, Any]], set[str]]:
    """The node's settings (its own ``data/mcp_tools.json``), the reference and the emergency-operations catalogue -
    what every call is decided against. A node with no ``mcp_tools.json`` is :class:`McpToolError` naming the file and
    how to get it: until 2.3 the shipped file was read in its place, so a node served on settings nobody stated (the
    operator, 2026-12-17: *no exceptions, no fallback*)."""
    from dbabrain.lib import shared_objects
    from dbabrain.lib.json_io import load_json_file
    from dbabrain.lib.paths import reference_file

    path = Path(data_dir) / M.FILE_NAME
    if not path.is_file():
        raise McpToolError(f"this node has no {path} - its MCP settings are its own, never the shipped file's: "
                           "`dbabrain init` (a new root) or `dbabrain common upgrade-config` writes it, then state "
                           "its values.")
    settings = M.parse_mcp_tools(load_json_file(path))
    operations = M.operation_commands(load_json_file(reference_file("emergency_operations.json", Path(data_dir))))
    return settings, shared_objects.load(Path(data_dir)), operations


# --------------------------------------------------------------------------- #
# What a node offers
# --------------------------------------------------------------------------- #
def offered_tools(settings: M.McpSettings, entries: dict[str, dict[str, Any]], operations: set[str]) -> list[dict[str, Any]]:
    """Every tool the node offers (``lib.mcp_tools.TOOLS``): its name, its description, the hints the client shows,
    and its request's schema - only the operations the node offers in its enum (D12, ORD 516)."""
    from dbabrain.lib.data_sources import request_fill

    tools = []
    catalogue = settings.tools
    for name, spec in catalogue.items():
        offered = [value for value in spec.operations if settings.offers_operation(name, value)]
        if spec.kind == "command":
            # A command the reference does not offer (refused) or could only refuse (a secret it alone is given).
            offered = [value for value in offered if spec.operations[value].command in entries
                       or spec.operations[value].command == M.SQL_WRITE_TOOL]
            offered = [value for value in offered if not M.takes_a_secret_only(
                spec.operations[value].command, entries.get(spec.operations[value].command, {}),
                filled=request_fill.FILLS.get(spec.operations[value].command, ()))]
        if not offered:
            continue
        chosen = [spec.operations[value] for value in offered]
        # One of the two hints on every tool (the directory's rule): what does not only read, changes.
        read_only = all(M.operation_read_only(operation, operations) for operation in chosen)
        tool: dict[str, Any] = {"name": name, "kind": spec.kind, "destructive": not read_only, "read_only": read_only,
                                "needs_key": any(M.operation_needs_key(operation, operations) for operation in chosen),
                                "description": M.describe(name, catalogue), "operations": offered}
        if spec.kind == "command":
            schemas = {}
            for value in offered:
                command = spec.operations[value].command
                command = "run-sql" if command == M.SQL_WRITE_TOOL else command
                schemas[value] = M.operation_schema(spec.operations[value], entries.get(command, {}),
                                                    fills=request_fill.FILLS.get(command, ()))
            tool["request_schema"] = M.tool_schema(name, schemas, catalogue)
            for value in offered:
                command = spec.operations[value].command
                for field in M.SQL_TIME_LIMITS.get("run-sql" if command == M.SQL_WRITE_TOOL else command, ()):
                    prop = tool["request_schema"]["properties"].get(field)
                    if isinstance(prop, dict):
                        prop["maximum"] = settings.timeout_seconds
        tools.append(tool)
    return tools


def takes_a_secret_only_here(entries: dict[str, dict[str, Any]], command: str) -> bool:
    from dbabrain.lib.data_sources import request_fill

    entry = entries.get(command)
    return entry is not None and M.takes_a_secret_only(command, entry, filled=request_fill.FILLS.get(command, ()))


def own_fields(settings: M.McpSettings, entries: dict[str, dict[str, Any]], tool: str) -> dict[str, set[str]]:
    """Each operation's own field names - what its command's request entry takes (a field of an entry several
    commands share only where it is that command's), and the server it is named by."""

    def entry_of(command: str) -> str:
        # run-sql-write is run-sql kept by commit: its fields are run-sql's.
        return "run-sql" if command == M.SQL_WRITE_TOOL else command

    return {value: {str(field.get("field")) for field in M.fields_for(
                entry_of(operation.command), entries.get(entry_of(operation.command), {})).get("fields") or []}
            | {"server_id", "target"} for value, operation in settings.tools[tool].operations.items()}


def store_arguments(settings: M.McpSettings, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """A store tool's arguments, also when wrapped as a command tool's are (``{"request": {...}}``). A client sends
    them flat, as the tool's schema has them; a person at ``mcp call`` wraps them as the help shows for every other
    tool - and read-store answered `got None` for a `view` it had been given (ORD 535 P09, the tanthanhkaka02 run).
    Both now mean the same; a call naming the field flat is left as it is."""
    spec = settings.tools.get(tool)
    wrapped = arguments.get("request")
    if spec is None or spec.kind != "store" or spec.field in arguments or not isinstance(wrapped, dict):
        return arguments
    return {**{k: v for k, v in arguments.items() if k != "request"}, **wrapped}


def resolve(settings: M.McpSettings, entries: dict[str, dict[str, Any]], tool: str,
            arguments: dict[str, Any]) -> tuple[M.Tool, M.Operation, dict[str, Any], str]:
    """The operation a call runs - ``(tool spec, operation, request, server_id)`` - or :class:`McpToolError` saying
    why nothing runs: a name that is not a tool, a tool or a value switched off, a secret only it takes."""
    tools = settings.tools
    if tool not in tools and takes_a_secret_only_here(entries, tool):
        # Not offered - and called by name anyway it is the secret it takes that is refused (0.39.0).
        raise McpToolError(f"no secret enters through MCP - {tool} takes a secret value. {TYPE_IT_AT_THE_NODE}")
    if M.not_an_mcp_tool(tool, tools):
        raise McpToolError(M.not_an_mcp_tool(tool, tools))
    if not settings.offers(tool):
        raise McpToolError(f"the tool {tool} is switched off in {M.FILE_NAME}"
                           + ("" if settings.enabled else " (enabled is false)") + ".")
    spec = tools[tool]
    server_id = ""
    if spec.kind == "store":
        value, operation, request = M.choose(tool, {spec.field: arguments.get(spec.field)}, {}, tools)
    else:
        request = arguments.get("request") or {}
        if not isinstance(request, dict):
            raise McpToolError("`request` is the command's JSON request - an object.")
        server_id = str(request.get("server_id") or request.get("target") or "")
        value, operation, request = M.choose(tool, request, own_fields(settings, entries, tool), tools)
    if not settings.offers_operation(tool, value):
        raise McpToolError(f"{tool} {spec.field} {value!r} is switched off in {M.FILE_NAME} - {operation.command} "
                           "or a name it had is in disabled_tools.")
    return spec, operation, request, server_id


# --------------------------------------------------------------------------- #
# A command tool, before and after its process
# --------------------------------------------------------------------------- #
def read_only_sql_request(request: dict[str, Any], *, reads_files: bool = False) -> dict[str, Any]:
    """``run-sql``'s checked half - ``lib.mcp_tools.read_only_request``. A ``sql_file`` is read here and its text
    checked as ``sql_text`` would be: refused unread, an agent with a report file to read (Claude bench S08,
    2026-12-03) wrote a script to put the file into a JSON string, or ran it through run-sql-write.

    Only on a node that offers ``read-file`` (``reads_files``): one whose caller may read its files anyway. A node
    that switches read-file off - a public connector, a demo - keeps refusing a file, unread."""
    path = str(request.get("sql_file") or "")
    if path and reads_files and not request.get("sql_text"):
        if M.is_secret_file(path):
            raise McpToolError("no secret leaves through MCP - this path is one of a node's own secret files.")
        file = Path(path)
        try:
            if file.stat().st_size > MAX_SQL_FILE_BYTES:
                raise McpToolError(f"sql_file {path} is over {MAX_SQL_FILE_BYTES:,} bytes - run-sql reads one query.")
            text = file.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            raise McpToolError(f"sql_file {path} cannot be read ({type(exc).__name__}): give an absolute path on "
                               "this machine, or the statement as `sql_text`.") from exc
        request = {**{k: v for k, v in request.items() if k != "sql_file"}, "sql_text": text}
    return M.read_only_request(request)


def metric_batch_request(settings: M.McpSettings, request: dict[str, Any]) -> dict[str, Any]:
    """``metric-batch`` on the node's own terms (1.1.0, 1.415): **what is switched off by name stays off whatever
    tool asks for it**. Its items run a program here or a script on a host - what ``run-cmd`` is - and SQL that is
    committed as it runs - what ``run-sql-write`` is. With those tools on, nothing is held back."""
    from dbabrain.lib.read_only_sql import read_only_sql

    items = request.get("items")
    for index, item in enumerate(items if isinstance(items, list) else []):
        kind = str(item.get("kind") or "") if isinstance(item, dict) else ""
        if kind in ("local", "script") and not settings.offers_command("run-cmd"):
            raise McpToolError(f"items[{index}] is a {kind} item: it runs a command, and run-cmd is switched off in "
                               f"{M.FILE_NAME}.")
        if kind == "sql" and not settings.offers_command(M.SQL_WRITE_TOOL):
            read_only_sql(str(item.get("sql") or ""))
    return request


def answers_a_secret(envelope: dict[str, Any], secrets: dict[str, str]) -> bool:
    """``read-file``'s bytes travel as base64, where the redactor matches nothing: read them."""
    import base64
    import binascii

    data = envelope.get("data")
    try:
        content = base64.b64decode(str((data or {}).get("base64") or "") if isinstance(data, dict) else "")
    except (binascii.Error, ValueError):
        return True
    return M.holds_a_secret(content, secrets)


#: ``spawn(command, request, timeout_seconds=...) -> (result | None, why)`` - the transport's ``common_cli.spawn``.
Spawn = Callable[..., Any]


def command_call(settings: M.McpSettings, entries: dict[str, dict[str, Any]], operations: set[str], command: str,
                 request: dict[str, Any], *, data_dir: Path, secrets: Callable[[], dict[str, str]],
                 spawn: Spawn) -> tuple[dict[str, Any], bool]:
    """Run one command tool's operation: its refusals, its request completed from the node, the process the caller's
    ``spawn`` starts, and the envelope as a model reads it. ``(envelope, ok)``; a refusal raises :class:`McpToolError`."""
    # run-sql writes its result file where a tool that only reads would: its own output folders.
    tool_reads_only = M.is_read_only(command, operations) or command == "run-sql"
    carried = M.secrets_carried(command, request)
    if carried:
        # Refused before anything runs, and without echoing what was sent (0.39.0).
        raise McpToolError(f"no secret enters through MCP - this request carries {', '.join(carried)}. "
                           f"{TYPE_IT_AT_THE_NODE}")
    unstated = M.unstated(command, request)
    if unstated:
        raise McpToolError(f"{command} takes {', '.join(unstated)} stated over MCP - true answers what it would do and "
                           "changes nothing, false does it. There is no default.")
    stated = M.route_filled_stated(command, request)
    if stated:
        raise McpToolError(
            f"{', '.join(stated)} is this node's to fill - the login of the host a server runs on comes from its "
            "inventory's cmd_access. Name the server_id.")
    routes = M.routes_stated(request)
    if routes:
        raise McpToolError(
            f"how a server is reached is this node's inventory's to say - this request states {', '.join(routes)}. "
            "Name the server_id: a server the inventory reaches through a bridge is still reached that way.")
    keep_plan = False
    if command == "query-plan":
        # The plan document only when asked for (lib.result_format.slim_plan_envelope); the command never sees it.
        request = dict(request)
        keep_plan = bool(request.pop("plan_xml", False))
    if command == "run-sql":
        request = read_only_sql_request(request, reads_files=settings.offers_command("read-file"))
    elif command == M.SQL_WRITE_TOOL:
        command = "run-sql"
    over = M.over_the_limit(command, request, settings.timeout_seconds)
    if over:
        raise McpToolError(f"{', '.join(over)} is over this node's MCP limit of {settings.timeout_seconds} seconds "
                           f"(timeout_seconds of {M.FILE_NAME}): a call past it is stopped whole, and its answer "
                           "cannot say what the statement had done. 300 or less is advised.")
    elif command == "metric-batch":
        request = metric_batch_request(settings, request)
    elif command == "read-file" and M.is_secret_file(str(request.get("path") or "")):
        raise McpToolError("no secret leaves through MCP - this path is one of a node's own secret files.")
    if tool_reads_only and M.written_outside(request):
        raise McpToolError(f"{', '.join(M.written_outside(request))}: a tool that only reads writes its file under "
                           f"{' or '.join(M.OUTPUT_FOLDERS)} of the node's root - a relative path there.")
    if command in M.ENTRY_COMMANDS:
        # Not a common.cli command: the node's MCP server starts it (dbabrain.mcp.entry_restore) - never a process
        # here, so the assistant's read-only list cannot run a restore's plan behind the node's back.
        raise McpToolError(f"{command} runs on the node's MCP server (check-instance restore, run-restore entry).")
    if command not in entries:
        raise McpToolError(f"{command} is not a common.cli command (list-targets, run-sql, db-status, ...).")
    from dbabrain.lib.data_sources import request_fill

    needs = request_fill.FILLS.get(command, ())
    filled = request_fill.fill_request(command, request, data_dir=data_dir, secrets=secrets() if needs else None)
    # The command reads the tool root the caller was started for (DBABRAIN_HOME), not its own guess.
    margin = M.SQL_CALL_MARGIN_SECONDS if command in M.SQL_TIME_LIMITS else 0
    result, why = spawn(command, filled, timeout_seconds=settings.timeout_seconds + margin)
    if result is None:
        return {"success": False, "operation": command, "error": why}, False
    try:
        envelope = json.loads(result.stdout)
        if not isinstance(envelope, dict):
            raise ValueError("not an object")
    except ValueError:
        envelope = {"success": result.returncode == 0, "operation": command,
                    "output": str(result.stdout or "")[-20000:], "stderr": mask_sensitive_text(str(result.stderr or ""))[-4000:]}
    # The request it ran is never handed back: it holds the password it was completed with.
    envelope.pop("request", None)
    if command == "run-sql":
        # The rows once and the counts - not how the connection was opened (lib.result_format.slim_sql_envelope).
        envelope = result_format.slim_sql_envelope(envelope)
    if command == "query-plan":
        envelope = result_format.slim_plan_envelope(envelope, keep_plan=keep_plan)
    if command == "read-file" and answers_a_secret(envelope, secrets()):
        return {"success": False, "operation": command, "error":
                "no secret leaves through MCP - the file holds a value of this node's secret store."}, False
    # The error once - not again in `message`, not twice as a driver printed it (ORD 526).
    envelope = result_format.said_once(envelope)
    disabled = disabled_target(request, data_dir=data_dir)
    if disabled:
        envelope["warning"] = disabled
    return M.marked_untrusted(command, envelope), bool(envelope.get("success"))


def disabled_target(request: dict[str, Any], *, data_dir: Path) -> str:
    """A sentence when the request names a server the inventory has switched off - else empty.

    Not a refusal (ORD 526, the operator 2026-12-12: *still run it, with a warning*): a switched-off server is still one
    to look at by hand. But an agent reading an answer from one should know the inventory has switched it off -
    scheduled work does not run there."""
    name = str(request.get("server_id") or request.get("target") or "").strip()
    if not name:
        return ""
    from dbabrain.lib.data_sources.target_resolve import resolve_target_instance

    try:
        instance = resolve_target_instance(name, data_dir=data_dir)
    except Exception:  # noqa: BLE001 - a name the inventory does not know was answered by the command itself
        return ""
    if bool(instance.get("enabled", True)):
        return ""
    return (f"{instance.get('server_id') or name} is switched off in this node's inventory (enabled: false): "
            "list-targets marks it so and nothing scheduled runs on it. This call ran on it anyway.")
