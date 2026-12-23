"""One MCP call held to its user, in one order, whichever door it came through (2.7.0.75, ORD 572 N-05).

The review of 2026-12-22 found the AI assistant running any tool that reads, on any server and on the node itself, for
whoever may ask it: the MCP server decided a call by its user's level and grants, and the assistant - which runs the same
tools through ``lib.mcp_calls`` - asked nobody. The operator, 2026-12-23: *the AI assistant runs by the user of the person
asking*. The order the server decided a relayed call in was written inside ``dbabrain.mcp.server``, where another app may
not reach it (rules R01), so it is here, once, and both call it:

1. what the call **resolves to** (:func:`resolved`) and the servers and machines it names (:func:`stated_by`);
2. the decision (``lib.mcp_access.decide_request``): the user is active, calls from an app they may use, their level and
   grants reach the operation on each server named, and nothing of the node's own machine is reached below admin;
3. a restore named by its entry: the servers of that entry, asked for as any server named (N-10);
4. a tool that writes or deletes a file never reaches one of the node's own configuration files (T06);
5. a command that signs in to servers nobody named (``ANSWERED_PER_SERVER``) is asked for the servers the user reaches and
   no other; the target list is cut to them (A6, T11).

:func:`held_to_its_user` is steps 2 to 5. It runs nothing and writes nothing: the caller stores the request's row before
it asks, and the verdict after. The users, the inventory and the levels are handed in as they are **at this call**; the
two files read here - the restore entries and the data manifest - are the node's own.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dbabrain.lib import mcp_access as A
from dbabrain.lib import mcp_calls
from dbabrain.lib import mcp_tools as M
from dbabrain.lib.mcp_calls import McpToolError
from dbabrain.lib.mcp_rights import ToolLevels
from dbabrain.lib.mcp_users import McpUser, McpUsers, records_and_node

#: The verdict words of a refusal that is not the decision's own (``lib.mcp_access`` has those).
REFUSED_REQUEST = "refused_request"
REFUSED_USERS_FILE = "refused_users_file"
REFUSED_CONFIG_FILE = "refused_config_file"
#: The tools that write or delete a file on a host - below admin never a node configuration file (T06).
FILE_WRITING_TOOLS = ("send-file", "delete-files")
#: The command whose answer lists servers - answered per user below admin (A6, T11).
TARGET_LIST = "list-targets"
#: The checks of the configuration that name each server's logins, or sign in with them: below admin they are asked for the
#: servers the user reaches and no other (``server_ids`` of their request, which no MCP request states).
ANSWERED_PER_SERVER = ("check-secret", "check-credentials")


class Gate:
    """The moment between "every check said yes" and "it runs": ``on_pass`` (the request row's ``allowed`` and
    ``running``) is called once; if it raises, nothing runs."""

    def __init__(self, on_pass: Callable[[], None] | None = None) -> None:
        self.on_pass, self.passed = on_pass, False

    def __call__(self) -> None:
        if self.passed:
            return
        if self.on_pass is not None:
            self.on_pass()
        self.passed = True


# --------------------------------------------------------------------------- #
# What a call is
# --------------------------------------------------------------------------- #
def resolved(settings: M.McpSettings, reference: list[dict[str, Any]], tool: str, arguments: dict[str, Any]
             ) -> tuple[dict[str, Any], Any, Exception | None]:
    """``(arguments, (spec, operation, request, server_id) | None, why_not | None)`` - pure: nothing runs here. A request
    that cannot be stored as the tool states it (``store_arguments``) is the call's refusal, never passed over."""
    try:
        arguments = mcp_calls.store_arguments(settings, tool, arguments)
    except Exception as exc:  # noqa: BLE001 - said as the call's refusal
        return arguments, None, exc
    try:
        return arguments, mcp_calls.resolve(settings, M.command_entries(reference), tool, arguments,
                                            tool_entries=M.tool_entries(reference)), None
    except Exception as exc:  # noqa: BLE001 - said as the call's refusal
        return arguments, None, exc


def resolved_names(call: Any) -> dict[str, str | None]:
    """The tool and operation a call runs - its by-object home (T05) - and the command, for the request row."""
    if not call:
        return {"tool": None, "operation": None, "command": None}
    _spec, operation, _request, _server_id = call
    homes = M._by_object_homes(operation)
    tool, value = homes[0] if homes else (None, None)
    return {"tool": tool, "operation": value, "command": operation.command}


def sent_names(settings: M.McpSettings, tool: str, arguments: dict[str, Any]) -> tuple[dict[str, str | None], list[str]]:
    """What a call that resolves to nothing still names, read from what was sent: the tool (one of this node's), the
    operation its choosing field names and that operation's command, and the server its request names.

    The 2026-12-17 trial run: a ``read-instance`` ``status`` sent a field another operation takes, was refused as
    a bad request, and its row said tool NULL and server_ids [] - which call it was had to be read out of
    ``request_json``. A name that is no tool of the node keeps only ``tool_sent``."""
    names: dict[str, str | None] = {"tool": None, "operation": None, "command": None}
    spec = settings.tools.get(tool)
    if spec is None:
        return names, []
    names["tool"] = tool
    sent = arguments if spec.kind == "store" else arguments.get("request")
    sent = sent if isinstance(sent, dict) else {}
    value = sent.get(spec.field) if spec.field else ""
    if isinstance(value, str) and value in spec.operations:
        # Its tool and operation, as a resolved call's row names them (T05).
        names.update(resolved_names((spec, spec.operations[value], sent, "")))
        names["tool"] = names["tool"] or tool
    named = sent.get("server_id") or sent.get("target")
    return names, [named.strip()] if isinstance(named, str) and named.strip() else []


@dataclass(frozen=True)
class Stated:
    """The servers a call names, the fields of it that state a machine themselves, and why neither can be read ("" when
    they can)."""

    server_ids: list[str]
    machines: list[str]
    failure: str = ""


def stated_by(operation: M.Operation, request: Any, *, reference: list[dict[str, Any]], inventory_document: Any,
              server_ids: list[str]) -> Stated:
    """:class:`Stated` of a resolved call. ``server_ids``: what the caller read of the request already, kept for the row
    of a call whose names cannot be read (it is refused, :func:`held_to_its_user`)."""
    try:
        record = records_and_node(inventory_document)[1]
        node_server_id = record.server_id if record is not None else None
        return Stated(A.servers_named(operation.command, request, reference=reference, node_server_id=node_server_id),
                      A.machines_stated(operation.command, request, reference=reference))
    except Exception as exc:  # noqa: BLE001 - what the call names cannot be read: refused, saying why
        return Stated(server_ids, [], f"{type(exc).__name__}: {exc}")


# --------------------------------------------------------------------------- #
# What it reaches on the node
# --------------------------------------------------------------------------- #
def entry_servers(request: dict[str, Any], *, data_dir: Path) -> list[str]:
    """The servers of the entry ``request`` names - the one its backups are of and the one it is restored onto, of every
    entry with that id - or :class:`McpToolError` when they cannot be said: no such entry, one that leaves either out, a
    file that cannot be read. What the caller's rights are read against (the review of 2026-12-22, N-10): the request
    names an entry, so until 2.7.0.77 it named no server, and whoever could read this node's record read every plan."""
    from dbabrain.lib.data_sources import load_restore_entries

    wanted = str(request.get("restore_id") or "").strip()
    try:
        entries = [entry for entry in load_restore_entries(data_dir=data_dir)
                   if str(entry.get("restore_id") or "").strip() == wanted]
    except Exception as exc:  # noqa: BLE001 - which servers it is about cannot be said: refused
        raise McpToolError(f"restore_config.json cannot be read ({type(exc).__name__})") from None
    named = [str(entry.get(side) or "").strip() for entry in entries for side in ("server_id", "target_server_id")]
    if not wanted or not named or not all(named):
        raise McpToolError("no entry of that name states its source and its target server")
    return list(dict.fromkeys(named))


def node_config_paths(request: Any, *, data_dir: Path) -> list[str]:
    """The values of ``request`` that name one of the node's own configuration files - a file of its data manifest,
    its ``config.json``, a secret file - or a path inside its tool root (T06), or a short name that may be one. Read on
    every string of the request: a field added to a command later is covered without a list here."""
    from dbabrain.lib.data_files import known_names

    def spelled(value: Any) -> str:
        # As Windows opens it: `users.json.` and `users.json::$DATA` are users.json there (N-11).
        return M.as_windows_opens(str(value)).rstrip("/").lower()

    root = Path(data_dir).parent
    # A manifest that cannot be read raises: which files are the node's own cannot be said, and the call is refused
    # (until 2.3 the check went on with fewer names - the protection shrank in silence).
    names = {name.lower() for name in known_names(data_dir)}
    names |= {"config.json", "data_files.json"}
    roots = {spelled(path) for path in (root, root.resolve())}
    found: list[str] = []

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, str) and value.strip():
            text = spelled(value.strip())
            inside = any(text == base or text.startswith(base + "/") for base in roots)
            # A short (8.3) name may be any of them, and only the disk it is on can say.
            if inside or text.rsplit("/", 1)[-1] in names or M.is_secret_file(value.strip()) or M.short_name(value.strip()):
                found.append(value)

    walk(request)
    return found


# --------------------------------------------------------------------------- #
# The order
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Held:
    """What one call may do now. ``detail`` is said to the caller and kept on the row; ``logged`` is for the node's own
    log alone (it may say what a refusal must not, T13). ``request`` is the one to run - narrowed where the command
    answers per server; ``reach``: the servers the target list is cut to (None - not cut)."""

    allowed: bool
    verdict: str
    detail: str
    request: dict[str, Any]
    admin: bool = False
    reach: frozenset[str] | None = None
    logged: str = ""


def held_to_its_user(users: McpUsers, user: McpUser | None, *, user_id: str, tool: str, operation: M.Operation,
                     request: dict[str, Any], stated: Stated, reference: list[dict[str, Any]], inventory_document: Any,
                     levels: ToolLevels, tools: dict[str, M.Tool], app: str, data_dir: Path) -> Held:
    """Whether ``user`` may run this call, and as what - the module's steps 2 to 5, each "refused unless"."""

    def refused(verdict: str, rule: str, *, logged: str = "") -> Held:
        return Held(False, verdict, f"{user_id}: {tool} refused - {rule}", request, logged=logged)

    if stated.failure:
        return refused(REFUSED_REQUEST, f"which servers it names cannot be read ({stated.failure}).")
    asked = {"tool": tool, "operation": operation, "request": request, "reference": reference,
             "inventory_document": inventory_document, "levels": levels, "tools": tools, "app": app}
    verdict = A.decide_request(users, user, server_ids=stated.server_ids, machines=stated.machines, **asked)
    if not verdict.allowed or user is None:
        return Held(False, verdict.verdict, verdict.detail, request)
    if user.is_admin:
        return Held(True, verdict.verdict, verdict.detail, request, admin=True)
    if operation.command in M.ENTRY_COMMANDS:
        # An entry names its servers where the caller does not see it (N-10): they are asked for as any server named, on top
        # of what the call was held to above - and the refusal says neither them nor whether there is such an entry (T13).
        logged = ""
        try:
            verdict = A.decide_request(users, user, server_ids=entry_servers(request, data_dir=data_dir), **asked)
        except McpToolError as exc:
            logged = str(exc)
            verdict = A.Verdict(False, A.REFUSED_GRANT, "")
        if not verdict.allowed:
            return refused(verdict.verdict, "no restore entry of that name whose source and target servers are both in "
                                            "this user's grants of this tool.", logged=logged)
    homes = {home for home, _value in M._by_object_homes(operation)}
    if homes & set(FILE_WRITING_TOOLS):
        try:
            touches = node_config_paths(request, data_dir=data_dir)
        except Exception as exc:  # noqa: BLE001 - which files are the node's own cannot be said: refused
            return refused(REFUSED_CONFIG_FILE, f"this node's data manifest cannot be read ({type(exc).__name__}), so "
                                                "which files are its own cannot be said.")
        if touches:
            return refused(REFUSED_CONFIG_FILE, "below the admin level no tool writes, sends or deletes one of this "
                                                "node's own configuration files, nor a file by a short (8.3) name that "
                                                "may stand for one.")
    reach = None
    if operation.command in ANSWERED_PER_SERVER:
        # Asked of the command itself, which signs in to nothing else: an answer cut afterwards would have been made with
        # every other server's login (the review of 2026-12-22, R-09). The request held to its model stays as it was sent.
        its = A.reachable_server_ids(user, inventory_document=inventory_document, levels=levels)
        request = {**request, "server_ids": sorted(its)}
    if operation.command == TARGET_LIST:
        if str(request.get("format") or "json").strip().lower() != "json":
            return refused(REFUSED_REQUEST, "below the admin level list-targets answers JSON, with the servers this "
                                            "user may name.")
        reach = frozenset(A.reachable_server_ids(user, inventory_document=inventory_document, levels=levels))
    return Held(True, verdict.verdict, verdict.detail, request, reach=reach)


def error_of(answer: Any, text: str) -> str:
    """A failed call's ``error_text``: the command's own ``error_kind: error`` - so the row says why it did not succeed
    without reading ``result_json``. An answer with no ``error`` keeps the whole ``text`` it was sent as. The caller
    redacts it, and cuts it. The 2026-12-17 trial run: two ``run-cmd`` calls the confirmation gate stopped were read
    as ``allowed`` beside the calls that ran - their status said ``failed``, and their error_text was the whole answer."""
    error = answer.get("error") if isinstance(answer, dict) else None
    if not isinstance(error, str) or not error.strip():
        return text
    kind = answer.get("error_kind")
    return f"{kind}: {error}" if isinstance(kind, str) and kind.strip() else error


def targets_of(answer: dict[str, Any], reach: frozenset[str] | set[str]) -> dict[str, Any]:
    """``list-targets``' answer with only the servers in ``reach`` - its counts said again from what is left, in the
    command's own sentence (``lib.data_sources.target_resolve.target_count_message``)."""
    from dbabrain.lib.data_sources.target_resolve import target_count_message

    data = answer.get("data") if isinstance(answer, dict) else None
    targets = data.get("targets") if isinstance(data, dict) else None
    if not isinstance(targets, list):
        return answer
    kept = [item for item in targets if isinstance(item, dict) and str(item.get("server_id") or "") in reach]
    active = [item for item in kept if item.get("active", True)]
    shaped = {**answer, "data": {**data, "targets": kept}, "message": target_count_message(len(kept), len(active))}
    if isinstance(answer.get("metrics"), dict):
        shaped["metrics"] = {**answer["metrics"], "target_count": len(kept), "active_count": len(active)}
    return shaped
