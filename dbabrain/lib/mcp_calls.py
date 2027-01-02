"""One MCP tool call's decided half: which tools a node offers, what a call runs, and what its answer is (2.1).

The rule: *give it the full set of tools, read-only* (the assistant). The tools that read are the MCP server's
(``list-targets``, ``read-instance``, ``check-config`` ...), and the assistant lives in another app (``telegram``) - an
app never imports another (R01) nor runs its CLI (R42), and no two apps implement one operation (R11). So what the MCP
server decided inside ``dbabrain.mcp.server`` - the offered list, the choice of an operation, the refusals before
anything runs, the shaping of the envelope after - is here, pure, and both apps call it: the MCP server for every tool,
the assistant for the read-only ones.

What is not here is the one thing ``lib`` may not do (R07): start the process. The caller hands its ``spawn`` (the
transport's ``common_cli.spawn``) to :func:`command_call`; the store tools (``read-store``) are the caller's too.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Callable

from dbabrain.lib import errors
from dbabrain.lib import mcp_requests
from dbabrain.lib import mcp_schema
from dbabrain.lib import mcp_select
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


def secret_file_refusal(path: str, *, on_node: Path | None = None, folder: bool = False, windows: bool = False) -> str:
    """Why the secret-file rule refuses ``path`` - "" when it does not: it is a secret file, or which file it is cannot
    be said.

    ``on_node``: the folder a relative ``path`` is read from when this machine is the one that opens it - then the name is
    resolved first, through its links and short names, so a file is judged by what it is and not by how it was spelled.
    A path of another machine is judged by its text; there an 8.3 short name stands for a name only that machine's disk
    knows, and is refused saying so. ``folder``: everything under ``path`` is asked for; ``windows``: it is a path of a share,
    whatever its slashes."""
    asked = M.is_secret_folder if folder else M.is_secret_file
    if asked(path):
        return "it is a secret file" if not folder else "it is a folder of secret files"
    real = str(path)
    if on_node is not None:
        try:
            base = os.path.realpath(on_node)
            real = os.path.realpath(os.path.join(base, real))
        except (OSError, ValueError) as exc:
            return f"its name cannot be resolved ({type(exc).__name__})"
        # Within the root its own folders are what is judged, not where the root happens to stand.
        inside = os.path.normcase(real).startswith(os.path.normcase(base).rstrip("/\\") + os.sep)
        if asked(real[len(base):] if inside else real):
            return "it is a secret file" if not folder else "it is a folder of secret files"
    short = M.short_name(real, windows=windows or (on_node is not None and os.name == "nt"))
    return (f"{short} is a short (8.3) name, and which file it stands for cannot be said here - write its full name"
            if short else "")


def load_catalog(*, data_dir: Path) -> tuple[M.McpSettings, list[dict[str, Any]], set[str]]:
    """The node's settings (its own ``data/mcp_tools.json``), the reference and the emergency-operations catalogue -
    what every call is decided against. A node with no ``mcp_tools.json`` is :class:`McpToolError` naming the file and
    how to get it: until 2.3 the shipped file was read in its place, so a node served on settings nobody stated (*no
    exceptions, no fallback*)."""
    from dbabrain.lib import shared_objects
    from dbabrain.lib.json_io import load_json_file
    from dbabrain.lib.paths import reference_file

    path = Path(data_dir) / M.FILE_NAME
    if not path.is_file():
        raise McpToolError(f"this node has no {path} - its MCP settings are its own, never the shipped file's: "
                           "`dbabrain init` (a new root) or `dbabrain common upgrade-config` writes it, then state "
                           "its values.")
    # A retired field named for what it is, before the file's model calls it an extra input (tool_set).
    M.refuse_retired(json.loads(path.read_text(encoding="utf-8-sig")))
    settings = M.parse_mcp_tools(load_json_file(path))
    operations = M.operation_commands(load_json_file(reference_file("emergency_operations.json", Path(data_dir))))
    return settings, shared_objects.load(Path(data_dir)), operations


# --------------------------------------------------------------------------- #
# What a node offers
# --------------------------------------------------------------------------- #
def offered_tools(settings: M.McpSettings, entries: dict[str, dict[str, Any]], operations: set[str]
                  ) -> list[dict[str, Any]]:
    """Every tool the node offers (``lib.mcp_tools.TOOLS``): its name, its description, the hints the client shows,
    and its arguments' schema - only the operations the node offers in its enum. ``input_schema`` is the
    pydantic model's own (``lib.mcp_schema``), ``request_schema`` a command tool's request within it."""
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
        # One model of its operations' own, and its schema: what is offered is what holds the call. A
        # statement may run as long as the node lets it, and no longer.
        capped = {field for operation in chosen for field in M.SQL_TIME_LIMITS.get(
            "run-sql" if operation.command == M.SQL_WRITE_TOOL else operation.command, ())}
        request = mcp_schema.request_model(name, tuple(offered), tools=catalogue, limits=tuple(
            (field, settings.timeout_seconds) for field in sorted(capped)))
        tool["request_schema"] = request.model_json_schema() if spec.kind == "command" else None
        tool["input_schema"] = mcp_schema.input_model(name, request, catalogue).model_json_schema()
        tools.append(tool)
    return tools


def takes_a_secret_only_here(entries: dict[str, dict[str, Any]], command: str) -> bool:
    from dbabrain.lib.data_sources import request_fill

    entry = entries.get(command)
    return entry is not None and M.takes_a_secret_only(command, entry, filled=request_fill.FILLS.get(command, ()))


def own_fields(settings: M.McpSettings, tool_entries: dict[str, dict[str, Any]], tool: str) -> dict[str, set[str]]:
    """Each operation's own field names - what its own entry declares, the choosing field aside."""
    spec = settings.tools[tool]
    return {value: {str(field.get("field")) for field in
                    tool_entries[M.operation_key(tool, value, settings.tools)].get("fields") or []} - {spec.field}
            for value in spec.operations}


def refuse_what_it_carries(command: str, request: dict[str, Any]) -> None:
    """:class:`McpToolError` for a request carrying what never enters through MCP - a secret, the login of the host a
    server runs on, how a server is reached - said as what it is, before the operation's model refuses the same field
    as one it does not declare (and without echoing what was sent, 0.39.0)."""
    carried = M.secrets_carried(command, request)
    if carried:
        raise McpToolError(f"no secret enters through MCP - this request carries {', '.join(carried)}. "
                           f"{TYPE_IT_AT_THE_NODE}")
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


def refuse_beside_its_request(spec: M.Tool, tool: str, arguments: dict[str, Any]) -> None:
    """:class:`McpToolError` for an argument beside a command tool's ``request``: ``{"request": {...},
    "server_id": "X"}`` ran without the server it named - the SDK drops an argument a tool does not take and says
    nothing. A store tool's own fields are its arguments: its model refuses one it does not declare (:func:`hold`)."""
    beside = [] if spec.kind == "store" else sorted(set(arguments) - {mcp_schema.REQUEST})
    if beside:
        raise McpToolError(f"{tool} takes one argument, `{mcp_schema.REQUEST}` - this call states "
                           f"{', '.join(beside)} beside it. Put every field inside `{mcp_schema.REQUEST}`. Nothing ran.")


def store_arguments(settings: M.McpSettings, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """A store tool's arguments, also when wrapped as a command tool's are (``{"request": {...}}``). A client sends
    them flat, as the tool's schema has them; a person at ``mcp call`` wraps them as the help shows for every other
    tool - and read-store answered `got None` for a `view` it had been given (a first-install run).
    Both now mean the same; a call naming the field flat is left as it is."""
    spec = settings.tools.get(tool)
    wrapped = arguments.get("request")
    if spec is None or spec.kind != "store" or spec.field in arguments or not isinstance(wrapped, dict):
        return arguments
    return {**{k: v for k, v in arguments.items() if k != "request"}, **wrapped}


def resolve(settings: M.McpSettings, entries: dict[str, dict[str, Any]], tool: str,
            arguments: dict[str, Any], *,
            tool_entries: dict[str, dict[str, Any]]) -> tuple[M.Tool, M.Operation, dict[str, Any], str]:
    """The operation a call runs - ``(tool spec, operation, request, server_id)`` - or :class:`McpToolError` saying
    why nothing runs: a name that is not a tool, a tool or a value switched off, a secret only it takes. Its own
    model holds it right before it runs (:func:`hold`)."""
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
    refuse_beside_its_request(spec, tool, arguments)
    server_id = ""
    if spec.kind == "store":
        value, operation, request = M.choose(tool, {spec.field: arguments.get(spec.field)}, {}, tools)
    else:
        sent = arguments.get("request") or {}
        if not isinstance(sent, dict):
            raise McpToolError("`request` is the command's JSON request - an object.")
        server_id = str(sent.get("server_id") or sent.get("target") or "")
        value, operation, request = M.choose(tool, sent, own_fields(settings, tool_entries, tool), tools)
        refuse_what_it_carries(operation.command, sent)
    if not settings.offers_operation(tool, value):
        raise McpToolError(f"{tool} {spec.field} {value!r} is switched off in {M.FILE_NAME} - {operation.command} "
                           "or a name it had is in disabled_tools.")
    return spec, operation, request, server_id


def hold(settings: M.McpSettings, tool_entries: dict[str, dict[str, Any]], tool: str,
         arguments: dict[str, Any]) -> None:
    """:class:`lib.mcp_tools.McpCallRefused` for a call its operation's own model does not hold (``lib.mcp_requests``):
    a field it does not declare, a value of the wrong type, a field it requires left out. Run on a call
    :func:`resolve` passed, right before anything runs - after the node's own refusals (switched off, no registration
    certificate), which say what to do first; the request as the agent sent it, its choosing field in."""
    spec = settings.tools[tool]
    if spec.kind == "store":
        # The SDK sends every parameter, an empty one included: only a value given counts as sent.
        sent = {name: given for name, given in arguments.items() if name == spec.field or given not in (None, "", 0)}
    else:
        sent = arguments.get("request") or {}
    value = str(sent.get(spec.field) or "") if spec.field else ""
    try:
        mcp_requests.checked(M.operation_key(tool, value, settings.tools), sent)
    except mcp_requests.McpRequestRefused as exc:
        raise M.McpCallRefused(str(exc)) from None


# --------------------------------------------------------------------------- #
# A command tool, before and after its process
# --------------------------------------------------------------------------- #
def engine_of(request: dict[str, Any], *, data_dir: Path) -> str:
    """The engine of the server a request names, as the inventory states it - the one its connection is filled in with
    after. Each engine reads quotes and comments its own way (``lib.sql_reading``)."""
    from dbabrain.lib.data_sources.target_resolve import normalize_db_type, resolve_target_instance

    return normalize_db_type(resolve_target_instance(str(request["server_id"]), data_dir=data_dir).get("db_type"))


def read_only_sql_request(request: dict[str, Any], *, db_type: str, reads_files: bool = False) -> dict[str, Any]:
    """``run-sql``'s checked half - ``lib.mcp_tools.read_only_request``. A ``sql_file`` is read here and its text
    checked as ``sql_text`` would be: refused unread, an agent with a report file to read (measured) wrote a
    script to put the file into a JSON string, or ran it through run-sql-write.

    Only on a node that offers ``read-file`` (``reads_files``): one whose caller may read its files anyway. A node
    that switches read-file off - a public connector, a demo - keeps refusing a file, unread."""
    path = str(request.get("sql_file") or "")
    if path and reads_files and not request.get("sql_text"):
        why = secret_file_refusal(path, on_node=Path.cwd())
        if why:
            raise McpToolError(f"no secret leaves through MCP - sql_file: {why}.")
        file = Path(path)
        try:
            if file.stat().st_size > MAX_SQL_FILE_BYTES:
                raise McpToolError(f"sql_file {path} is over {MAX_SQL_FILE_BYTES:,} bytes - run-sql reads one query.")
            text = file.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            raise McpToolError(f"sql_file {path} cannot be read ({type(exc).__name__}): give an absolute path on "
                               "this machine, or the statement as `sql_text`.") from exc
        request = {**{k: v for k, v in request.items() if k != "sql_file"}, "sql_text": text}
    return M.read_only_request(request, db_type)


def answers_a_secret(envelope: dict[str, Any], secrets: dict[str, str]) -> bool:
    """``read-file``'s bytes travel as base64, where the redactor matches nothing: read them. A file that holds the
    passphrase of the store, as typed or as the base64 a command line takes, holds every one of its values."""
    import base64
    import binascii

    from dbabrain.lib.redaction import encodings
    from dbabrain.lib.secret_text import passphrase_in_process

    own = passphrase_in_process()
    secrets = {**secrets, **{f"(passphrase {n})": spelled for n, spelled in enumerate((own, *encodings(own)))}}
    data = envelope.get("data")
    try:
        content = base64.b64decode(str((data or {}).get("base64") or "") if isinstance(data, dict) else "")
    except (binascii.Error, ValueError):
        return True
    return M.holds_a_secret(content, secrets) or M.holds_a_private_key(content)


#: ``spawn(command, request, timeout_seconds=...) -> (result | None, why)`` - the transport's ``common_cli.spawn``.
Spawn = Callable[..., Any]


def command_call(settings: M.McpSettings, entries: dict[str, dict[str, Any]], operations: set[str], command: str,
                 request: dict[str, Any], *, data_dir: Path, secrets: Callable[[], dict[str, str]],
                 spawn: Spawn, admin: bool = False) -> tuple[dict[str, Any], bool]:
    """Run one command tool's operation: its refusals, its request completed from the node, the process the caller's
    ``spawn`` starts, and the envelope as a model reads it. ``(envelope, ok)``; a refusal raises :class:`McpToolError`.

    ``admin``: who asks is this node's admin. Below that a secret file is not hashed and not named in a listing
    either; a caller that does not say is held as below it."""
    # run-sql writes its result file where a tool that only reads would: its own output folders.
    tool_reads_only = M.is_read_only(command, operations) or command == "run-sql"
    # Held already where the call was resolved (:func:`resolve`); said again here for a caller that runs a command
    # it resolved itself, so nothing that never enters through MCP reaches a process.
    refuse_what_it_carries(command, request)
    keep_plan = False
    if command == "query-plan":
        # The plan document only when asked for (lib.result_format.slim_plan_envelope); the command never sees it.
        request = dict(request)
        keep_plan = bool(request.pop("plan_xml", False))
    selecting = command == "run-sql"
    if selecting:
        # run-select's own model first (lib.mcp_select): a field it does not declare is refused by name.
        try:
            request = mcp_select.checked_request(request)
        except mcp_select.RunSelectRefused as exc:
            raise McpToolError(str(exc)) from None
        request = read_only_sql_request(request, db_type=engine_of(request, data_dir=data_dir),
                                        reads_files=settings.offers_command("read-file"))
    writing = command == M.SQL_WRITE_TOOL
    if writing:
        command = "run-sql"
    over = M.over_the_limit(command, request, settings.timeout_seconds)
    if over:
        raise McpToolError(f"{', '.join(over)} is over this node's MCP limit of {settings.timeout_seconds} seconds "
                           f"(timeout_seconds of {M.FILE_NAME}): a call past it is stopped whole, and its answer "
                           "cannot say what the statement had done. 300 or less is advised.")
    root = Path(data_dir).parent
    if command == "read-file":
        why = secret_file_refusal(str(request.get("path") or ""), on_node=_opened_here(request, root))
        if why:
            raise McpToolError(f"no secret leaves through MCP - path: {why}.")
    # Whoever asks, an admin too: a secret file read into a table or a statement leaves as rows.
    secret = {name: why for name, value in M.node_files_named(entries.get(command), request)
              if (why := secret_file_refusal(value, on_node=root))}
    if secret:
        raise McpToolError("no secret file of the node is read or written through MCP - "
                           + "; ".join(f"{name}: {why}" for name, why in sorted(secret.items())) + ".")
    if not admin:
        refuse_a_secret_listed(command, request, root)
    moved = M.secret_files_moved(command, request)
    if moved:
        raise McpToolError(f"no secret file is moved through MCP - {', '.join(moved)[:200]} is one (a private key, a password "
                           "file): read under another name it would leave as an ordinary file.")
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

    # run-select and run-sql-write answer run-sql's envelope as their own (run-sql-write too).
    sql_tool = "run-select" if selecting else M.SQL_WRITE_TOOL if writing else ""
    needs = request_fill.FILLS.get(command, ())
    filled = request_fill.fill_request(command, request, data_dir=data_dir, secrets=secrets() if needs else None)
    filled = mcp_requests.for_its_command(filled, request, entries[command])
    # The command reads the tool root the caller was started for (DBABRAIN_HOME), not its own guess.
    margin = M.SQL_CALL_MARGIN_SECONDS if command in M.SQL_TIME_LIMITS else 0
    result, why = spawn(command, filled, timeout_seconds=settings.timeout_seconds + margin)
    if result is None:
        failed = M.marked_untrusted(command, {"success": False, "operation": command, "error": why})
        return (mcp_select.answer(failed, request, tool=sql_tool) if sql_tool else failed), False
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
        return M.marked_untrusted(command, {"success": False, "operation": command, "error":
                "no secret leaves through MCP - the file holds a value of this node's secret store, or a private key."}), False
    # The error once - not again in `message`, not twice as a driver printed it.
    envelope = result_format.said_once(envelope)
    if not admin:
        envelope = M.without_secret_files(command, envelope)
    disabled = disabled_target(request, data_dir=data_dir)
    if disabled:
        envelope["warning"] = " ".join(said for said in (envelope.get("warning"), disabled) if said)
    envelope = M.marked_untrusted(command, envelope)
    if sql_tool:
        # Named as the tool that was called, and held to its model before it is sent (lib.mcp_select) - marked again,
        # because an answer that breaks its model is replaced by a failure that quotes it.
        envelope = M.marked_untrusted(command, mcp_select.answer(envelope, request, tool=sql_tool))
    return envelope, bool(envelope.get("success"))


def _opened_here(request: dict[str, Any], root: Path) -> Path | None:
    """``root`` when the request names no machine - its files are then this node's - else None."""
    return None if any(request.get(name) for name in ("server_id", "target", "host")) else root


def refuse_a_secret_listed(command: str, request: dict[str, Any], root: Path) -> None:
    """:class:`McpToolError` for a hash of a secret file, or a listing of a folder that holds nothing else, asked below the
    admin level: a hash says whether a guess is right, and a name says what to go for."""
    here = _opened_here(request, root)
    if command == "file-checksum":
        for path in request.get("paths") or []:
            why = secret_file_refusal(str(path), on_node=here)
            if why:
                raise McpToolError(f"no secret file is hashed below the admin level - paths: {why}.")
    asked = "/".join(str(request[name]) for name in M.LISTING_COMMANDS.get(command, ()) if request.get(name))
    why = secret_file_refusal(asked, on_node=here, folder=True, windows=command == "smb-list") if asked else ""
    if why:
        raise McpToolError("no secret file is named below the admin level - "
                           f"{' / '.join(M.LISTING_COMMANDS[command])}: {why}.")


def disabled_target(request: dict[str, Any], *, data_dir: Path) -> str:
    """A sentence when the request names a server the inventory has switched off - else empty.

    Not a refusal (*still run it, with a warning*): a switched-off server is still one to look at by hand. But
    an agent reading an answer from one should know the inventory has switched it off - scheduled work does not
    run there."""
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
            "list-targets marks it so and nothing scheduled runs on it, except a backup or restore entry that is active itself. "
            "This call ran on it anyway.")
