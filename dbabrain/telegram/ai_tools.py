"""The assistant's tools: what the model may read of dbabrain, and how (0.34.0, 1.260).

The operator, 2026-10-31: *give the AI agent the APIs, tools, context and data it needs - read only
for now; it proposes a Telegram command and the user runs it.* petweb's answer was to let the model
call the page's own GET routes as the asker; dbabrain's is to let it call what already exists:

* ``store_schema`` / ``store_query`` - the runtime store: job runs, metrics, SLA, the backup catalog,
  Telegram history, the assistant's own tables. One SELECT, in a read-only transaction that is
  always rolled back.
* ``list_files`` / ``read_file`` / ``grep_files`` - the tool root's configuration, assets, logs,
  results and the package source, inside ``file_roots`` and never a ``file_denied`` path.
* ``run_sql`` - a read-only SELECT on a monitored server, through the path ``/spbot_sql_to_xlsx``
  uses (``telegram.sql_commands.run_sql_to_xlsx`` -> ``common.cli run-sql``, never committed),
  behind its own switch and server list.
* ``bot_commands`` - the bot's commands the asker may run, so an answer proposes one exactly.
* ``backup_runbook`` (0.38.0, 1.327 / 1.328) - how to run one backup or restore entry by hand: the
  lines for this node, the master's ``worker-run`` form and the Telegram command, built by
  ``lib.backup_runbook`` from what the entry states; a step that changes something keeps its line
  only for an asker whose Telegram level may run the bot command that does the same.
* **the MCP server's tools that only read** (2.1, 1.569; the operator, 2026-12-11: *give it the full set
  of tools, read-only*) - ``list-targets``, ``list-objects``, ``list-files``, ``read-instance``,
  ``read-object``, ``read-query-plan``, ``read-file``, ``read-host``, ``read-node``,
  ``read-config-reference``, ``read-guide``, ``check-config``, ``check-instance``: each one the node's
  ``data/mcp_tools.json`` offers and marks read-only, decided and run by ``lib.mcp_calls`` exactly as the
  MCP server runs it (its refusals: no secret in or out, no route stated, a read writes only under its
  output folders). ``read-store`` is left out - ``store_query`` is that read. A tool that changes
  something is never offered, and one called by name anyway is refused before anything runs.

Three rules hold for every tool: **the output is redacted** of every value in the encrypted secret
store before it goes to the model or into the store; **it is cut** to ``tool_result_max_chars`` and
says so; **an error is a result** (``is_error``), never an exception out of the loop.
"""

from __future__ import annotations

import fnmatch
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dbabrain.lib import errors
from dbabrain.lib import ai_assist as A
from dbabrain.lib import sealed_tree as _sealed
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
    # What backup_runbook writes its lines for and holds them to (0.38.0): how this node runs
    # (lib.node_environment.describe), its role, its clock in the configured timezone, and whether
    # the asker is the node's own operator at its command line - who has no Telegram level and
    # holds the passphrase already. Empty, the lines take the general form and say so.
    environment: dict[str, Any] = field(default_factory=dict)
    node_role: str = ""
    now_local: Any = None
    asker_is_operator: bool = False
    #: The MCP server's read-only tools on this node (:func:`mcp_read_tools`); None - not offered.
    mcp: "McpReadTools | None" = None
    #: The node's secret store, for a tool that completes a login from it (an MCP command tool).
    secrets: dict[str, str] = field(default_factory=dict)


@dataclass
class ToolOutput:
    content: str
    is_error: bool = False
    row_count: int | None = None


def _ok(payload: Any, *, rows: int | None = None) -> ToolOutput:
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, default=str)
    return ToolOutput(text, False, rows)


def _error(message: str) -> ToolOutput:
    return ToolOutput(f"ERROR: {message}", True)


# --------------------------------------------------------------------------- #
# The store
# --------------------------------------------------------------------------- #
def _store_schema(context: ToolContext, args: dict[str, Any]) -> ToolOutput:
    from dbabrain.db.read_only_query import StoreReadRefused, store_schema

    try:
        answer = store_schema(context.store_target, table=str(args.get("table") or ""),
                              blocked_tables=context.settings.store_query_blocked_tables)
    except StoreReadRefused as exc:
        return _error(str(exc).replace("is not readable.", "is not readable by the assistant."))
    return _ok(answer, rows=None if "table" in answer else len(answer["tables"]))


def _store_query(context: ToolContext, args: dict[str, Any]) -> ToolOutput:
    from dbabrain.db.read_only_query import store_query

    settings = context.settings
    try:
        answer = store_query(context.store_target, str(args.get("sql") or ""),
                             max_rows=min(int(args.get("max_rows") or settings.store_query_max_rows),
                                          settings.store_query_max_rows),
                             timeout_seconds=settings.store_query_timeout_seconds,
                             blocked_tables=settings.store_query_blocked_tables)
    except ReadOnlyRefusal as exc:
        return _error(str(exc))
    return _ok(answer, rows=answer["row_count"])


# --------------------------------------------------------------------------- #
# Files
# --------------------------------------------------------------------------- #
#: The readable root that is the package's own source. In a source checkout and in the image it is a
#: folder of the tool root; a wheel installs it in site-packages, and the tool root holds no
#: ``dbabrain/`` at all - so on a new install the assistant could not read the guide it is told to
#: follow (``dbabrain/common/agents_guide.md``), and said so (1.267, 2026-11-06).
PACKAGE_ROOT = "dbabrain"


def _package_base(context: ToolContext) -> Path | None:
    """The folder ``dbabrain/...`` paths are read under when the tool root has no package of its own:
    the installed package's parent (site-packages). ``None`` when the tool root has it."""
    if (context.tool_root / PACKAGE_ROOT).is_dir():
        return None
    import dbabrain

    return Path(dbabrain.__file__).resolve().parent.parent


def _relative(context: ToolContext, path: Path) -> str:
    try:
        return path.relative_to(context.tool_root).as_posix()
    except ValueError:
        base = _package_base(context)
        if base is None:
            raise
        return path.relative_to(base).as_posix()


def _denied(context: ToolContext, relative: str) -> bool:
    name = relative.rsplit("/", 1)[-1]
    for pattern in context.settings.file_denied:
        simple = pattern.replace("**/", "")
        if fnmatch.fnmatch(relative, pattern) or fnmatch.fnmatch(relative, simple) or fnmatch.fnmatch(name, simple):
            return True
        if "/" in simple.strip("*/") and f"/{simple.strip('*/')}/" in f"/{relative}/":
            return True
    return False


def _resolve(context: ToolContext, raw: str, *, allow_root: bool = False) -> Path:
    """A path inside one of ``file_roots`` and not denied - else ``PermissionError`` naming why.

    The tool root itself only to ``list_files``, which answers it with the readable roots and
    nothing else: anything that walked it (``grep_files`` on ``.``) would read every folder the
    roots leave out."""
    text = str(raw or "").strip().replace("\\", "/").lstrip("/")
    root = context.tool_root.resolve()
    package = _package_base(context)
    base = package if package is not None and text.split("/", 1)[0] == PACKAGE_ROOT else root
    target = (base / text).resolve() if text else root
    try:
        relative = target.relative_to(base).as_posix()
    except ValueError:
        raise PermissionError(f"{raw!r} is outside the tool root.") from None
    if base is not root and relative != PACKAGE_ROOT and not relative.startswith(PACKAGE_ROOT + "/"):
        # "dbabrain/../x" under site-packages is another package's file, never a readable root.
        raise PermissionError(f"{raw!r} is outside the package.")
    roots = [item.strip("/") for item in context.settings.file_roots]
    if relative in ("", "."):
        if allow_root:
            return target
        raise PermissionError(f"name a path under the readable roots ({', '.join(roots)}).")
    if not any(relative == item or relative.startswith(item + "/") for item in roots):
        raise PermissionError(f"{relative} is not under the readable roots ({', '.join(roots)}).")
    if _denied(context, relative):
        raise PermissionError(f"{relative} is not readable by the assistant.")
    return target


def _list_files(context: ToolContext, args: dict[str, Any]) -> ToolOutput:
    try:
        target = _resolve(context, str(args.get("path") or ""), allow_root=True)
    except PermissionError as exc:
        return _error(str(exc))
    root = context.tool_root.resolve()
    if target == root:
        entries = [{"path": item, "readable_root": True} for item in context.settings.file_roots
                   if (root / item).exists() or (item == PACKAGE_ROOT and _package_base(context) is not None)]
        return _ok({"path": ".", "entries": entries}, rows=len(entries))
    if not target.exists():
        return _error(f"{_relative(context, target)} does not exist on this node.")
    if target.is_file():
        stat = target.stat()
        return _ok({"path": _relative(context, target), "size_bytes": stat.st_size,
                    "modified_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stat.st_mtime))})
    entries = []
    for child in sorted(target.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower())):
        relative = _relative(context, child)
        if _denied(context, relative):
            continue
        stat = child.stat()
        entries.append({"name": child.name + ("/" if child.is_dir() else ""),
                        "size_bytes": None if child.is_dir() else stat.st_size,
                        "modified_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stat.st_mtime))})
        if len(entries) >= 500:
            break
    return _ok({"path": _relative(context, target), "entries": entries}, rows=len(entries))


def _text_of(path: Path) -> str:
    # An archived log or a report page is sealed in place on a sealed worker (plan S7): opened in memory.
    data = _sealed.read_opened(path)
    if b"\x00" in data[:8192]:
        raise ValueError("a binary file is not read.")
    return data.decode("utf-8", errors="replace")


def _read_file(context: ToolContext, args: dict[str, Any]) -> ToolOutput:
    try:
        target = _resolve(context, str(args.get("path") or ""))
    except PermissionError as exc:
        return _error(str(exc))
    if not target.is_file():
        return _error(f"{args.get('path')} is not a file on this node.")
    try:
        lines = _text_of(target).splitlines()
    except ValueError as exc:
        return _error(str(exc))
    find = str(args.get("find") or "")
    if find:
        try:
            pattern = re.compile(find, re.IGNORECASE)
        except re.error:
            pattern = re.compile(re.escape(find), re.IGNORECASE)
        picked = [(number, line) for number, line in enumerate(lines, start=1) if pattern.search(line)]
    else:
        offset = max(int(args.get("offset") or 1), 1)
        limit = max(int(args.get("limit") or 400), 1)
        picked = list(enumerate(lines, start=1))[offset - 1: offset - 1 + limit]
    out, size = [], 0
    for number, line in picked:
        entry = f"{number}: {line}"
        size += len(entry) + 1
        if size > context.settings.file_max_chars:
            out.append(f"... cut at {context.settings.file_max_chars} characters; read on with offset={number}.")
            break
        out.append(entry)
    header = f"{_relative(context, target)} ({len(lines)} lines)"
    return _ok(header + "\n" + "\n".join(out), rows=len(out))


def _grep_files(context: ToolContext, args: dict[str, Any]) -> ToolOutput:
    raw = str(args.get("pattern") or "")
    if not raw:
        return _error("pattern is required.")
    flags = re.IGNORECASE if args.get("ignore_case", True) else 0
    try:
        pattern = re.compile(raw, flags)
    except re.error as exc:
        return _error(f"pattern is not a regular expression: {exc}")
    glob = str(args.get("glob") or "")
    asked = str(args.get("path") or "").strip().strip("/\\.")
    # The tool root ("", ".", "/") is not a place to search: it means every readable root.
    starts = [str(args.get("path"))] if asked else list(context.settings.file_roots)
    matches: list[str] = []
    limit = context.settings.grep_max_matches
    for start in starts:
        try:
            base = _resolve(context, start)
        except PermissionError as exc:
            if asked:
                return _error(str(exc))
            continue
        if not base.exists():
            # Said, not "no match": a guide searched at a path that is not there read as a guide
            # without the command (2026-11-06).
            if asked:
                return _error(f"{_relative(context, base)} does not exist on this node.")
            continue
        files = [base] if base.is_file() else sorted(item for item in base.rglob("*") if item.is_file())
        for path in files:
            relative = _relative(context, path)
            if _denied(context, relative) or (glob and not fnmatch.fnmatch(path.name, glob)):
                continue
            try:
                if path.stat().st_size > context.settings.grep_max_file_bytes:
                    continue
                text = _text_of(path)
            except (OSError, ValueError):
                continue
            for number, line in enumerate(text.splitlines(), start=1):
                if pattern.search(line):
                    matches.append(f"{relative}:{number}: {line[:500]}")
                    if len(matches) >= limit:
                        matches.append(f"... stopped at {limit} matches; narrow the pattern or the path.")
                        return _ok("\n".join(matches), rows=limit)
    return _ok("\n".join(matches) if matches else "no match.", rows=len(matches))


# --------------------------------------------------------------------------- #
# A monitored server
# --------------------------------------------------------------------------- #
def _run_sql(context: ToolContext, args: dict[str, Any]) -> ToolOutput:
    settings = context.settings
    server_id = str(args.get("server_id") or "").strip()
    if not server_id:
        return _error("server_id is required.")
    if settings.run_sql_server_ids and server_id not in settings.run_sql_server_ids:
        return _error(f"run_sql may not reach {server_id}; it may reach {', '.join(settings.run_sql_server_ids)}.")
    try:
        sql = read_only_sql(str(args.get("sql") or ""))
    except ReadOnlyRefusal as exc:
        return _error(str(exc))
    from dbabrain.telegram import sql_commands

    try:
        result = sql_commands.run_sql_to_xlsx(
            target=server_id, sql_text=sql, database=str(args.get("database") or ""),
            credential_name=settings.run_sql_credential_name,
            data_dir=context.data_dir, max_rows=settings.run_sql_max_rows,
            timeout_seconds=settings.run_sql_timeout_seconds)
    except sql_commands.SqlToXlsxError as exc:
        return _error(str(exc))
    if int(result.get("affected_rows") or 0) > 0:
        # Rolled back by run-sql; said, because a read that changed rows is not what was asked.
        result["note"] = "the statement reported affected rows; they were rolled back."
    return _ok({"server_id": result["server_id"], "database": result["database"],
                "login": result.get("username", ""), "columns": result["columns"], "rows": result["rows"],
                "row_count": result["row_count"], "truncated": result["truncated"], **({"note": result["note"]}
                                                                                    if "note" in result else {})},
               rows=int(result["row_count"]))


# --------------------------------------------------------------------------- #
# The bot's commands
# --------------------------------------------------------------------------- #
def _menu_descriptions(commands_path: Path) -> dict[str, str]:
    menu = commands_path.with_suffix(".md")
    descriptions: dict[str, str] = {}
    if menu.is_file():
        for line in menu.read_text(encoding="utf-8", errors="replace").splitlines():
            match = re.match(r"^\s*(spbot_\w+)\s+-\s+(.+)$", line)
            if match:
                descriptions.setdefault(match.group(1), match.group(2).strip())
    return descriptions


def _command_notes(command: Any) -> str:
    """What a command says about itself when the BotFather menu is not on this node: its notes and
    what it answers on start - the worker carries the commands' JSON, not the menu file."""
    config = command.action_config or {}
    notes = [str(value) for key, value in sorted(config.items()) if key.startswith("_note") and value]
    if config.get("start_text"):
        notes.append(str(config["start_text"]))
    return " ".join(notes)[:600]


def _bot_commands(context: ToolContext, args: dict[str, Any]) -> ToolOutput:
    from dbabrain.telegram.command_permissions import load_support_commands, telegram_user_type
    from dbabrain.telegram.commands import can_run_command

    find = str(args.get("find") or "").lower()
    user_type = telegram_user_type(context.users_path, user_id=context.asker_user_id)
    descriptions = _menu_descriptions(context.commands_path)
    entries = []
    for command in load_support_commands(context.commands_path):
        text = command.command_text
        description = descriptions.get(text, "") or _command_notes(command)
        declared = [dict(item) for item in (command.action_config or {}).get("parameters") or []
                    if isinstance(item, dict) and (item.get("name") or item.get("key"))]
        searchable = " ".join([text, description, *(str(item.get("prompt_text") or "") for item in declared)]).lower()
        if find and find not in searchable:
            continue
        # Enough to write the command on ONE line: each argument's position, and which one takes the
        # rest of the line (a consume_rest parameter - everything after it is that one value).
        parameters = [{"name": str(item.get("name") or item.get("key")), "position": item.get("position"),
                       "required": bool(item.get("required")), "takes_rest_of_line": bool(item.get("consume_rest")),
                       "pattern": item.get("pattern"), "asks": str(item.get("prompt_text") or "")[:240]}
                      for item in declared if item.get("source", "arg") == "arg"]
        entries.append({
            "command": "/" + text, "description": description, "level": command.command_type,
            "parameters": parameters, "in_group": bool(command.is_group),
            "in_private_chat": bool(command.is_private),
            "asker_may_run_in_private_chat": bool(command.is_private) and can_run_command(
                allow_command=user_type, user_type=user_type, command_type=command.command_type),
        })
    return _ok({"asker_level": user_type, "commands": entries}, rows=len(entries))


# --------------------------------------------------------------------------- #
# Running a backup or a restore by hand
# --------------------------------------------------------------------------- #
def _has_worker(context: ToolContext) -> bool:
    """Whether this node's ``config.json`` names a worker - then every step also has the master's
    ``worker-run`` form. A node with none is a single node: that form would name nothing."""
    try:
        config = json.loads((context.tool_root / "config.json").read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError):
        return False
    workers = config.get("worker") if isinstance(config, dict) else None
    workers = [workers] if isinstance(workers, dict) else workers or []
    return any(isinstance(item, dict) and str(item.get("host") or "").strip() for item in workers)


def _backup_runbook(context: ToolContext, args: dict[str, Any]) -> ToolOutput:
    """The runbook of the entry asked for, as this asker may have it.

    The telegram app reads the files and knows the asker; ``lib.backup_runbook`` builds the answer.
    The level rule is the bot's own (``can_run_command``, with the asker's level as the chat's -
    what ``bot_commands`` answers ``asker_may_run_in_private_chat`` by), so a line is handed out
    here on exactly the terms the bot would run its command on.
    """
    from dbabrain.lib import backup_runbook as runbook
    from dbabrain.lib import data_sources
    from dbabrain.telegram.command_permissions import telegram_user_type
    from dbabrain.telegram.commands import can_run_command

    data_dir = context.data_dir or context.commands_path.parent
    document = data_sources.load_backup_restore_document(data_dir=data_dir)
    try:
        commands = json.loads(context.commands_path.read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError):
        commands = {}  # no commands file: no bot command does the same, and the answer says so
    environments = {str(item.get("server_id") or ""): str(item.get("environment") or "")
                    for item in data_sources.load_db_instances(data_dir) if isinstance(item, dict)}
    node = runbook.node_form(context.environment, node_role=context.node_role, has_worker=_has_worker(context))
    answer = runbook.build(
        document, backup_id=str(args.get("backup_id") or ""), restore_id=str(args.get("restore_id") or ""),
        server_id=str(args.get("server_id") or ""), node=node, twins=runbook.bot_twins(commands),
        environments=environments, now=context.now_local, report_base=data_sources.report_base_url(data_dir))
    entries = len(answer.get("backups") or []) + len(answer.get("restores") or [])
    if "node" not in answer:
        return _ok(answer, rows=entries)  # the index: ids only, no line to hold back
    if context.asker_is_operator:
        runbook.for_asker(answer, asker_level=None)
    else:
        user_type = telegram_user_type(context.users_path, user_id=context.asker_user_id)
        runbook.for_asker(answer, asker_level=user_type, may_run=lambda level: can_run_command(
            allow_command=user_type, user_type=user_type, command_type=level))
    text = json.dumps(answer, ensure_ascii=False, default=str)
    if entries > 1 and len(text) > int(context.settings.tool_result_max_chars):
        # Cut in the middle, a runbook is a line without its warning. Said by id instead.
        return _ok({"asked": answer["asked"], **runbook.listing(answer),
                    "next": f"{entries} entries are more than one answer holds: name one backup_id or "
                            "restore_id for its runbook."}, rows=entries)
    return _ok(text, rows=entries)


# --------------------------------------------------------------------------- #
# The MCP server's tools that only read (2.1, 1.569)
# --------------------------------------------------------------------------- #
#: The read-only MCP tool the assistant does not take: ``read-store`` is ``store_schema`` / ``store_query``, held to
#: ``store_query_blocked_tables`` - a second door to the same rows under another list would be a hole.
MCP_LEFT_OUT = ("read-store",)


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
        """Each as a tool of the Messages API: the MCP tool's name, description and request, as a client is sent them."""
        tools = []
        for tool in self.offered:
            request = {**tool["request_schema"], "description": "The command's request."}
            tools.append({"name": tool["name"], "description": tool["description"],
                          "input_schema": {"type": "object", "properties": {"request": request},
                                           "required": ["request"], "additionalProperties": False}})
        return tools


def mcp_read_tools(data_dir: Path) -> McpReadTools:
    """The read-only MCP tools ``data/mcp_tools.json`` offers on this node, in the server's order - the same list
    ``dbabrain mcp tools`` prints, kept to those marked read-only (``lib.mcp_calls.offered_tools``)."""
    from dbabrain.lib import mcp_calls
    from dbabrain.lib import mcp_tools as M

    settings, reference, operations = mcp_calls.load_catalog(data_dir=data_dir)
    entries = M.command_entries(reference)
    offered = tuple(tool for tool in mcp_calls.offered_tools(settings, entries, operations)
                    if tool["read_only"] and tool["kind"] == "command" and tool["name"] not in MCP_LEFT_OUT)
    return McpReadTools(settings=settings, entries=entries, operations=frozenset(operations), offered=offered)


def _mcp_tool(context: ToolContext, name: str, args: dict[str, Any]) -> ToolOutput:
    """One read-only MCP tool, decided and run by ``lib.mcp_calls`` as the MCP server runs it."""
    from dbabrain.lib import mcp_calls
    from dbabrain.lib import mcp_tools as M
    from dbabrain.lib import result_format
    from dbabrain.transport import common_cli

    tools = context.mcp
    if tools is None or name not in tools.names:
        return _error(f"no tool {name} is available.")
    request = args.get("request") if isinstance(args.get("request"), dict) else {}
    try:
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
def _schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


TOOLS: dict[str, dict[str, Any]] = {
    "store_schema": {
        "switch": "store_query_enabled", "run": _store_schema,
        "description": "List the tables of dbabrain's runtime store with their columns, or one table's columns "
                       "with types. Read this before writing a store_query.",
        "input_schema": _schema({"table": {"type": "string", "description": "One table; empty = every table."}}, []),
    },
    "store_query": {
        "switch": "store_query_enabled", "run": _store_query,
        "description": "Run ONE read-only SELECT (or WITH ... SELECT) on dbabrain's runtime store (PostgreSQL "
                       "or SQLite, see the context): job_runs, metric results, SLA results, backup_runs / "
                       "backup_files / restore_runs (the backup catalog), telegram_messages, ai_requests. "
                       "Times are UTC text 'YYYY-MM-DDTHH:MM:SSZ'. Rows are capped; aggregate in SQL.",
        "input_schema": _schema({"sql": {"type": "string"},
                                 "max_rows": {"type": "integer", "description": "Fewer rows than the cap."}},
                                ["sql"]),
    },
    "list_files": {
        "switch": "files_enabled", "run": _list_files,
        "description": "List a folder of the tool root (data/, assets/, logs/, runtime/output/, the dbabrain/ "
                       "package source). Empty path = the readable roots.",
        "input_schema": _schema({"path": {"type": "string"}}, []),
    },
    "read_file": {
        "switch": "files_enabled", "run": _read_file,
        "description": "Read a text file of the tool root: lines from offset (1-based) for limit lines, or only "
                       "the lines matching find (a regex, case-insensitive), each with its line number.",
        "input_schema": _schema({"path": {"type": "string"}, "offset": {"type": "integer"},
                                 "limit": {"type": "integer"}, "find": {"type": "string"}}, ["path"]),
    },
    "grep_files": {
        "switch": "files_enabled", "run": _grep_files,
        "description": "Search the tool root's files for a regex: every matching line as path:line: text. "
                       "Narrow with path (a folder or file) and glob (a file name pattern such as '*.log').",
        "input_schema": _schema({"pattern": {"type": "string"}, "path": {"type": "string"},
                                 "glob": {"type": "string"}, "ignore_case": {"type": "boolean"}}, ["pattern"]),
    },
    "run_sql": {
        "switch": "run_sql_enabled", "run": _run_sql,
        "description": "Run ONE read-only SELECT on a monitored database server by its server_id (DMVs, msdb "
                       "history, pg_stat_* views, v$ views, the application's tables). Never committed. "
                       "Find server_ids in data/db_instances.json. Keep it light: this is a production server.",
        "input_schema": _schema({"server_id": {"type": "string"}, "sql": {"type": "string"},
                                 "database": {"type": "string", "description": "Database to run in; empty = "
                                                                               "the instance's own."}},
                                ["server_id", "sql"]),
    },
    "bot_commands": {
        "switch": "bot_commands_enabled", "run": _bot_commands,
        "description": "The bot's /spbot_ commands: what each does, its parameters (position, required, the one "
                       "that takes the rest of the line), its level, and whether the asker may run it. Use it to "
                       "propose the exact command the user can run themselves, on one line, arguments in position "
                       "order; or the bare command, which asks one question at a time.",
        "input_schema": _schema({"find": {"type": "string", "description": "A word to filter by."}}, []),
    },
    # After the seven tools 0.34.0 shipped, in their order: the list is part of the cached prefix.
    "backup_runbook": {
        "switch": "backup_runbook_enabled", "run": _backup_runbook,
        "description": "How to run a backup or a restore BY HAND, built from the entry's own configuration - for "
                       "one backup_id, one restore_id, or every entry of a server_id: the entry's jobs, schedule "
                       "and repository; what each step of its flow does; the exact command line of each step "
                       "for this node, the dry run first; the same from the master (control.cli worker-run); the "
                       "Telegram command that does the same; what a step that changes something touches and "
                       "what stands in its way; and where to watch the run. A step the asker's Telegram level "
                       "may not run comes without its line and says so. With no argument: every entry by id. "
                       "Use it for every question about running, forcing, rehearsing or stopping a backup, a "
                       "repository copy or a restore - never write those lines from memory.",
        "input_schema": _schema({
            "backup_id": {"type": "string", "description": "One backup entry (restore_config.json backups[])."},
            "restore_id": {"type": "string", "description": "One restore entry (restores[])."},
            "server_id": {"type": "string", "description": "Every backup entry of this server, and every "
                                                           "restore entry that reads from it or restores onto it."},
        }, []),
    },
}


def tool_definitions(settings: A.AiAssistSettings, mcp: McpReadTools | None = None) -> list[dict[str, Any]]:
    """The tools the model is offered: none when ``tools_mode`` is off, else every switched-on one,
    in a fixed order - the list is part of the cached prefix, so it never changes between questions.
    The MCP server's read-only tools (``mcp``, the node's) come after the assistant's own (2.1)."""
    if settings.tools_mode == "off":
        return []
    tools = [{"name": name, "description": spec["description"], "input_schema": spec["input_schema"]}
             for name, spec in TOOLS.items() if getattr(settings, spec["switch"])]
    if mcp is not None and settings.mcp_read_tools_enabled:
        tools.extend(mcp.definitions())
    return tools


def run_tool(context: ToolContext, name: str, raw_input: Any) -> ToolOutput:
    """Run one tool by name; anything that goes wrong is a result, and every result is redacted."""
    spec = TOOLS.get(name)
    is_mcp = spec is None and context.mcp is not None and name in context.mcp.names
    if context.settings.tools_mode == "off" or (spec is None and not is_mcp) or (
            spec is not None and not getattr(context.settings, spec["switch"])) or (
            is_mcp and not context.settings.mcp_read_tools_enabled):
        return ToolOutput(f"ERROR: no tool {name} is available.", True)
    args = raw_input if isinstance(raw_input, dict) else {}
    try:
        output = _mcp_tool(context, name, args) if is_mcp else spec["run"](context, args)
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
