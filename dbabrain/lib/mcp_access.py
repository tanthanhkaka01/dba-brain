"""What a relayed MCP call may reach: the servers its request names, and whether its user may run it there (2.3).

**The servers a request names.** A user granted ``run-cmd`` on X must not reach Y by writing Y somewhere
other than ``server_id`` - a ``target``, one side of a copy, an item of a list. Which fields name a server is the
reference's word, not a list here: each field of an input object that reaches a server carries ``names_server``
(``shared_config_objects.json``):

* ``server_id`` - the value names an inventory record by its server_id; a list names each item; an object of
  connection facts states the machine itself;
* ``endpoint`` - one side of a two-server request (an object, or a list of them): its ``target`` / ``server_id`` name
  the record, and a login or connection stated in it states the machine;
* ``machine`` - the value states a machine itself (an address, a login), naming no record.

A request's top-level ``server_id`` names a server whatever its command declares: *server_id is the only key for a
machine* (rules R21), and the MCP schema offers it on every command the node completes from its inventory.

**The decision.** Refused unless: the user is active, calls from an app they may use, and is an admin - or their level
reaches the operation's level **and** a grant names that operation on **each** server the call names, and on the
node's own record, its host or its store the operation only reads - unless the node states ``store_admin_only`` false
(``mcp_tools.json``), when a grant by ``server_id`` decides there too. The operation is the one the call **runs** - its by-object
home - never the name it was sent under. A refusal names the user, the tool, the server_ids the call sent and
the rule, and nothing else: never the servers or grants the user has.

**What a request reaches on the node itself.** The node holds every server's login, so below the admin
level nothing runs there and its own host is only read. That rule asked which *server* a request names, and a
request reaches the node without naming it: ``run-sql-write`` reads its ``sql_file`` there and writes its ``output_path``
there. So each input field that does carries ``on_node`` in the reference (``file`` / ``program`` / ``secret_store``), and
:func:`decide_request` refuses, below admin, a program, a secret store and a file outside the node's output folders.

Pure: the caller hands the users (``lib.mcp_users``), the inventory document, the tool-level table and the reference.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from dbabrain.lib import errors
from dbabrain.lib import mcp_tools as M
from dbabrain.lib.mcp_rights import ToolLevels
from dbabrain.lib.mcp_users import (OWN_SERVERS_FIELD, McpUser, McpUsers, needed_level, protected_ids,
                                    records_and_node)

#: The reference's field key, and its values.
MARKER = "names_server"
NAMES_BY_ID = "server_id"
NAMES_AN_ENDPOINT = "endpoint"
STATES_A_MACHINE = "machine"
MARKER_VALUES = (NAMES_BY_ID, NAMES_AN_ENDPOINT, STATES_A_MACHINE)
#: The key a request names a machine by, whatever its command declares (rules R21).
TOP_LEVEL_ID = "server_id"
#: How an endpoint names its record - the keys ``lib.data_sources.request_fill`` completes a side from.
ENDPOINT_IDS = ("target", "server_id")
#: In an endpoint, a key the node fills from the record (``lib.mcp_tools.FILLED_FIELDS``): stated by the caller, it
#: reaches whatever it says, not the record.
ENDPOINT_FILLED = tuple(M.FILLED_FIELDS)

ALLOWED = "allowed"
REFUSED_UNKNOWN_ACCOUNT = "refused_unknown_account"
REFUSED_INACTIVE = "refused_inactive"
REFUSED_APP = "refused_app"
REFUSED_LEVEL = "refused_level"
REFUSED_GRANT = "refused_grant"
REFUSED_NODE_HOST = "refused_node_host"


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    verdict: str
    detail: str


@dataclass(frozen=True)
class Named:
    """What a request names: ``server_ids`` (in order, once each) and ``machines`` - the dotted paths of the fields
    that state a machine itself."""

    server_ids: tuple[str, ...]
    machines: tuple[str, ...]


def _empty(value: Any) -> bool:
    return value is None or isinstance(value, bool) or value in ("", [], {})


def _walk(kind: str, value: Any, path: str, ids: list[str], machines: list[str]) -> None:
    if _empty(value):
        return
    if kind == STATES_A_MACHINE:
        machines.append(path)
    elif kind == NAMES_BY_ID:
        if isinstance(value, str):
            if value.strip():
                ids.append(value.strip())
        elif isinstance(value, int):
            ids.append(str(value))
        elif isinstance(value, list):
            for index, item in enumerate(value):
                _walk(NAMES_BY_ID, item, f"{path}[{index}]", ids, machines)
        else:
            # metric-batch's target as its connection facts: a machine, not a record.
            machines.append(path)
    elif kind == NAMES_AN_ENDPOINT:
        if isinstance(value, list):
            for index, item in enumerate(value):
                _walk(NAMES_AN_ENDPOINT, item, f"{path}[{index}]", ids, machines)
        elif isinstance(value, dict):
            for key in ENDPOINT_IDS:
                _walk(NAMES_BY_ID, value.get(key), f"{path}.{key}", ids, machines)
            machines.extend(f"{path}.{key}" for key in ENDPOINT_FILLED if not _empty(value.get(key)))
        else:
            machines.append(path)
    else:
        # A marker this module does not know refuses, it never passes (a guard holds the values).
        machines.append(path)


class McpAccessError(errors.RequestError):
    """What a call names cannot be read - the call is refused, never read as naming no server."""


def _entry(command: str, reference: list[dict[str, Any]]) -> dict[str, Any]:
    """The command's input entry in the reference - :class:`McpAccessError` when it has none: which fields name a
    server is the reference's word, and a command it does not describe would otherwise name no server at all (no
    fallback - until 2.3 such a command read as naming none)."""
    command = "run-sql" if command == M.SQL_WRITE_TOOL else command
    entry = M.command_entries(reference).get(command)
    if not isinstance(entry, dict):
        raise McpAccessError(f"{command} is not described by the reference - which servers its request names cannot "
                             "be read")
    return entry


def named(command: str, request: Any, *, reference: list[dict[str, Any]]) -> Named:
    """Every server ``request`` names for ``command``, and every field that states a machine itself, read from the
    command's input entry in ``reference``."""
    ids: list[str] = []
    machines: list[str] = []
    request = request if isinstance(request, dict) else {}
    marked = {str(item.get("field")): str(item.get(MARKER)) for item in _entry(command, reference).get("fields") or []
              if item.get(MARKER)}
    marked.setdefault(TOP_LEVEL_ID, NAMES_BY_ID)
    # In the request's own order: the first server it names is named first.
    for name, value in request.items():
        if str(name) in marked:
            _walk(marked[str(name)], value, str(name), ids, machines)
    return Named(server_ids=tuple(dict.fromkeys(ids)), machines=tuple(machines))


def runs_on_a_server(command: str, *, reference: list[dict[str, Any]]) -> bool:
    """Whether ``command``'s request names a server by id at all (a field marked ``server_id`` or ``endpoint``)."""
    return any(item.get(MARKER) in (NAMES_BY_ID, NAMES_AN_ENDPOINT)
               for item in _entry(command, reference).get("fields") or [])


def servers_named(command: str, request: Any, *, reference: list[dict[str, Any]],
                  node_server_id: str | None) -> list[str]:
    """Every server id ``request`` names, once each, in order. A command that names servers but whose request names
    none: ``[]`` - said so, and refused below admin by :func:`decide`. A command that names no server at all (the
    store, the target list, the guide): the node's own record, ``node_server_id`` - the ``server_id`` of the
    inventory's ``dbabrain_node`` block - or ``[]`` where the inventory states none. The store's own commands
    (``lib.mcp_tools.STORE_TOOLS``) are stated as naming none: they read the node's store and take no server field."""
    if command in M.STORE_TOOLS:
        return [node_server_id] if node_server_id else []
    found = named(command, request, reference=reference)
    if found.server_ids or found.machines or runs_on_a_server(command, reference=reference):
        return list(found.server_ids)
    return [node_server_id] if node_server_id else []


def machines_stated(command: str, request: Any, *, reference: list[dict[str, Any]]) -> list[str]:
    """The fields of ``request`` that state a machine itself (dotted paths) - refused below admin by :func:`decide`."""
    if command in M.STORE_TOOLS:
        return []
    return list(named(command, request, reference=reference).machines)


# --------------------------------------------------------------------------- #
# The decision
# --------------------------------------------------------------------------- #
def _operation(tool: str, operation: M.Operation | str, tools: dict[str, M.Tool] | None) -> M.Operation | None:
    if isinstance(operation, M.Operation):
        return operation
    spec = (M.TOOLS if tools is None else tools).get(tool)
    return spec.operations.get(operation) if spec is not None else None


def _level(homes: list[tuple[str, str]], levels: ToolLevels) -> int | None:
    found = [levels.levels[home] for home in homes if home in levels.levels]
    # Two homes of one operation: the higher level holds, never the lower (as lib.mcp_rights).
    return max(found) if found else None


def _node_host_rule(node: Any, tool: str, operation: M.Operation, server_ids: Sequence[str], *, stated: bool) -> str:
    """Why a call on the node's own record, its host or its store is refused below admin, in a plain sentence: which
    of the three each server named is, that only the tools that only read run there, and that this one is not one.

    A trial run read "below the admin level, on the node's own record, the host it runs on or its store only what
    only reads runs" - true, and the reader had to work out which of the three it was and why run-select, whose name
    says select, does not count as reading.

    ``stated`` - whether ``mcp_tools.json`` says so (``store_admin_only`` true) or says nothing: then nobody decided, and
    the refusal names the field and what writes it."""
    what = {node.store_server_id: "this node's store", node.host_server_id: "the host this node runs on",
            node.server_id: "this node's own record"}
    named = [server_id for server_id in server_ids if server_id in what]
    said = (f"it is {what[named[0]]}" if len(server_ids) == 1
            else "; ".join(f"{server_id} is {what[server_id]}" for server_id in named))
    # run-select is checked for one SELECT and rolled back, and still runs with the stored login's rights - which is
    # why it is not marked as only reading (its catalogue's readOnlyHint is false).
    why = " (it runs with the login's rights, and those decide what it does)" if operation.command == "run-sql" else ""
    if not stated:
        return (f"{said}, and {M.FILE_NAME} does not state {OWN_SERVERS_FIELD}, true or false: whether a user below the admin "
                f"level may run {tool} there is this node's admin's to say (`upgrade-config`, step stated-mcp-tools, "
                "writes true: the admin's alone).")
    return (f"{said}; below the admin level only tools that only read run there, and {tool} is not one{why}.")


def _refused(verdict: str, user_id: str, tool: str, server_ids: Sequence[str], rule: str) -> Verdict:
    sent = ", ".join(server_ids) if server_ids else "no server"
    return Verdict(False, verdict, f"{user_id}: {tool} on {sent} refused - {rule}")


def decide(users: McpUsers, user: McpUser | None, *, tool: str, operation: M.Operation | str,
           server_ids: Sequence[str], inventory_document: Any, levels: ToolLevels,
           tools: dict[str, M.Tool] | None = None, app: str, machines: Sequence[str] = ()) -> Verdict:
    """Whether ``user`` may run ``operation`` of ``tool`` on ``server_ids``.

    ``operation``: the :class:`lib.mcp_tools.Operation` the call resolved to (``lib.mcp_calls.resolve``), or the value
    of ``tool`` in ``tools`` (the catalogue the tool is in - by-object when None). ``server_ids``: from
    :func:`servers_named`; ``machines``: from :func:`machines_stated`. ``app``: the app the pass names - a call that
    names none is refused, and ``allowed_apps`` is read for every call."""
    if user is None:
        return Verdict(False, REFUSED_UNKNOWN_ACCOUNT, f"{tool} refused - the account is no user of this node.")
    if not user.active:
        return _refused(REFUSED_INACTIVE, user.user_id, tool, server_ids, "the user is switched off (active false).")
    if not app:
        return _refused(REFUSED_APP, user.user_id, tool, server_ids, "the call names no app.")
    if app not in user.allowed_apps:
        return _refused(REFUSED_APP, user.user_id, tool, server_ids, f"the app {app!r} is not one this user may use.")
    if user.level >= levels.admin_level:
        return Verdict(True, ALLOWED, f"{user.user_id}: admin - every tool on every server.")
    held = _operation(tool, operation, tools)
    homes = M._by_object_homes(held) if held is not None else []
    needed = _level(homes, levels)
    if held is None or needed is None:
        return _refused(REFUSED_GRANT, user.user_id, tool, server_ids, "not an operation of the by-object tools.")
    if machines:
        return _refused(REFUSED_GRANT, user.user_id, tool, server_ids,
                        f"{', '.join(machines)} states the machine itself - below the admin level a server is named "
                        "by its server_id.")
    if not server_ids:
        return _refused(REFUSED_GRANT, user.user_id, tool, server_ids, "the request names no server.")
    if user.level < needed:
        return _refused(REFUSED_LEVEL, user.user_id, tool, server_ids,
                        f"it needs level {needed}; the user's level is {user.level}.")
    records, node = records_and_node(inventory_document)
    if (users.store_admin_only is not False and protected_ids(node) & set(server_ids)
            and not M.operation_read_only(held, set(users.operations))):
        return _refused(REFUSED_NODE_HOST, user.user_id, tool, server_ids,
                        _node_host_rule(node, tool, held, server_ids, stated=users.store_admin_only is not None))
    missing = [server_id for server_id in server_ids
               if not any(grant.names_any(homes) and grant.reaches(server_id, records=records, node=node)
                          for grant in user.grants)]
    if missing:
        return _refused(REFUSED_GRANT, user.user_id, tool, server_ids,
                        f"no grant of this tool on {', '.join(missing)}.")
    return Verdict(True, ALLOWED, f"{user.user_id}: {tool} on {', '.join(server_ids)} granted.")


@dataclass(frozen=True)
class OnNode:
    """What a request reaches on the machine the node runs on: ``files`` - (dotted path of the field, its value) -,
    ``programs``, the dotted paths of the fields that say what is started, and ``stores``, of those that name a secret
    store to open."""

    files: tuple[tuple[str, str], ...]
    programs: tuple[str, ...]
    stores: tuple[str, ...] = ()


def on_the_node(command: str, request: Any, *, reference: list[dict[str, Any]]) -> OnNode:
    """Every field of ``request``, at every depth, that the reference marks ``on_node``."""
    if command in M.STORE_TOOLS:
        return OnNode((), ())
    objects = {str(item.get("object") or ""): item for item in reference}
    files: list[tuple[str, str]] = []
    programs: list[str] = []
    stores: list[str] = []

    def walk(entry: dict[str, Any], value: Any, at: str) -> None:
        if not isinstance(value, dict):
            return
        fields = {str(field.get("field")): field for field in entry.get("fields") or []}
        for name, held in value.items():
            field = fields.get(str(name))
            if field is None or _empty(held):
                continue
            path, mark = f"{at}{name}", field.get(M.ON_NODE)
            if mark == M.NODE_FILE:
                files.extend((path, str(one)) for one in (held if isinstance(held, list) else [held]))
            elif mark == M.NODE_SECRET_STORE:
                stores.append(path)
            elif mark is not None:
                # A mark this module does not know refuses, it never passes (a guard holds the values).
                programs.append(path)
            constraint = field.get("constraint") or {}
            child = objects.get(str(constraint.get("object") or constraint.get("item_object") or ""))
            if child is not None:
                many = isinstance(held, list)
                for index, item in enumerate(held if many else [held]):
                    walk(child, item, f"{path}[{index}]." if many else f"{path}.")

    walk(_entry(command, reference), request, "")
    return OnNode(files=tuple(files), programs=tuple(programs), stores=tuple(stores))


def decide_request(users: McpUsers, user: McpUser | None, *, tool: str, operation: M.Operation, request: Any,
                   reference: list[dict[str, Any]], server_ids: Sequence[str], inventory_document: Any,
                   levels: ToolLevels, app: str, tools: dict[str, M.Tool] | None = None,
                   machines: Sequence[str] = ()) -> Verdict:
    """:func:`decide`, and then - below the admin level - what the request reaches on the node's own machine."""
    said = decide(users, user, tool=tool, operation=operation, server_ids=server_ids, machines=machines,
                  inventory_document=inventory_document, levels=levels, tools=tools, app=app)
    if not said.allowed or user is None or user.level >= levels.admin_level:
        return said
    here = on_the_node(operation.command, request, reference=reference)
    if here.programs:
        return _refused(REFUSED_NODE_HOST, user.user_id, tool, server_ids,
                        f"{', '.join(here.programs)} names a program of the machine this node runs on, which is the "
                        "admin's.")
    if here.stores:
        return _refused(REFUSED_NODE_HOST, user.user_id, tool, server_ids,
                        f"{', '.join(here.stores)} names a secret store of the machine this node runs on, which is the admin's.")
    outside = sorted({path for path, value in here.files if not M.in_output_folder(value)})
    if outside:
        return _refused(REFUSED_NODE_HOST, user.user_id, tool, server_ids,
                        f"{', '.join(outside)} names a file of the machine this node runs on; below the admin level that is "
                        f"a relative path under {' or '.join(M.OUTPUT_FOLDERS)}.")
    anothers = sorted({path for path, value in here.files if M.anothers_bundle(value, server_ids)})
    if anothers:
        return _refused(REFUSED_NODE_HOST, user.user_id, tool, server_ids,
                        f"{', '.join(anothers)} names the bundle folder of a server this call does not name; below the admin "
                        f"level a server's bundle is {M.BUNDLE_FOLDER}<its server_id>.")
    return said


def reachable_server_ids(user: McpUser, *, inventory_document: Any, levels: ToolLevels,
                         tools: dict[str, M.Tool] | None = None) -> set[str]:
    """The server ids ``user`` may name with some tool - what ``list-targets`` answers them. An admin: every
    record and the node's own; a switched-off user: none."""
    records, node = records_and_node(inventory_document)
    every = set(records) | ({node.server_id} if node is not None else set())
    if not user.active:
        return set()
    if user.level >= levels.admin_level:
        return every
    # A grant of nothing but tools above the user's level opens no server to them, by name neither.
    grants = [grant for grant in user.grants if any(needed_level(tool, value, levels) <= user.level
                                                    for tool, value in grant.tools)]
    return {server_id for server_id in every
            if any(grant.reaches(server_id, records=records, node=node) for grant in grants)}


def tools_reachable(user: McpUser, *, levels: ToolLevels, tools: dict[str, M.Tool] | None = None) -> set[str]:
    """The tools of ``tools`` (the catalogue the node offers - by-object when None) ``user`` may call somewhere: an
    operation of the tool within their level and named by one of their grants. An admin: every tool."""
    catalogue = M.TOOLS if tools is None else tools
    if not user.active:
        return set()
    if user.level >= levels.admin_level:
        return set(catalogue)
    found = set()
    for name, spec in catalogue.items():
        for held in spec.operations.values():
            homes = M._by_object_homes(held)
            needed = _level(homes, levels)
            if needed is not None and user.level >= needed and any(grant.names_any(homes) for grant in user.grants):
                found.add(name)
                break
    return found
