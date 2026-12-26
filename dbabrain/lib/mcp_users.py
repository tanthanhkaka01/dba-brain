"""Who may call this node's MCP tools through the relay - its users and roles, held whole (2.3).

The rule: *MCP runs per user; each user has a level; for one user, which instances (by server_id) and which tools*;
*an admin needs no grant*; and two kinds of user beside the admin - one that runs any SQL on every SQL Server, one
that runs any command on every OS, both reading the store. So a user takes **roles** (named sets of grants, one role
for many users) beside grants of their own, and a grant names its servers by ``server_id`` or by a **selector** over
the inventory's own fields (``{"db_type": ["sqlserver"]}``), read against the inventory as it is at every call -
*every SQL Server* means the one added tomorrow too.

Users and roles live in the node's **store**; the runtime assembles them as one set, ``{"roles": [...], "users":
[...]}`` - each user's ``account`` their live tie, or null - and the set is held here, **refused whole on the first
rule it breaks**, naming the record and the rule: at every load, and before a change is written (the CLI checks the set
as it would be after the change). A set that half-loads would run some users on rules nobody wrote. Nothing is skipped
and nothing is "ignored" - a typo in a tool or a server would grant nothing today and, later, whatever is added under
that name. How a relayed call's user is proved - ``security_level``, the tunnel key's and an invite's lifetimes, the
local user - is the node's ``mcp_tools.json`` (:func:`parse_relay_settings`).

What is held, each a way a set of users could give more than its admin meant:

* the set's declared model, strict (``lib.models``: an undeclared key, a wrong type, a missing field);
* ``security_level`` one this build runs; ``unsigned_tools`` naming only tools of the catalogue - a typo there would
  leave a tool signed that its admin believed open, or the other way round after a rename;
* one user per ``user_id`` and one per email after one normalisation, strip and lower-case;
* a level from 0 to the tool-level table's ``admin_level`` - the file has no admin line of its own;
* every tool of a grant a tool (or ``tool:operation``) of the tool-level table, every server a record of the
  inventory or the node's own;
* a tool above its user's level, in a grant or a role of theirs, gives them nothing - each call is held to the level
  (``lib.mcp_access.decide``) - and is **named** in the set (:attr:`McpUsers.beyond_level`), which a change may not add to.
  It does not break the set: a version that raises the level of one tool would leave every user of the node, its
  admin too, with no call answered, because one of them holds that tool;
* below admin, a grant names the node's own record, the host the node runs on and the store's own database by
  ``server_id`` alone, and what does not only read there is the admin's while the node states ``store_admin_only`` true:
  it rewrites the node or the users themselves, which is admin in effect (``run-sql-write`` on the store would write
  the users tables). Such a grant is **named** like a tool above its level, and refused to a change that adds one. It
  does not break the set: a node that states true again after false would otherwise answer nobody, its admin too;
* an admin is tied to its account, takes no role and no grant, and every user was given by an admin of the set (what the
  store alone can say; :func:`check_admins` is the half that needs the node's linked account).

A user is tied to the email the tunnel proves when the person answers the admin's **invite**: they sign in with their
own email and the store keeps the tie. Until then ``account`` is null and the user runs nothing; an admin is always
tied, so nobody becomes admin by answering an invite.

Pure: the caller hands the documents. No user, role, app, email or selector value is named in this module - they exist
only in the operator's store.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from dbabrain.lib import errors
from dbabrain.lib import mcp_tools as M
from dbabrain.lib.mcp_rights import ToolLevels
from dbabrain.lib.node_record import NodeRecord

#: The reference's objects the set and the relay's settings are held to.
SET_OBJECT = "mcp_users_settings"
RELAY_OBJECT = "mcp_tools_settings"
SELECTOR_OBJECT = "mcp_server_selector"
INSTANCE_OBJECT = "db_instance"
#: The selector field that names records one by one - the only way to reach the node's own record and its host.
BY_ID = "server_id"
#: ``security_level`` where a relayed call that changes something runs only signed by its person's own key
#: (``lib.signed_intent``); at ``account`` the signed-in email and the user's rights decide alone.
SIGNED = "signed"
#: ``security_level`` values this build runs - one the reference declares and no build runs yet is refused by name.
BUILT_SECURITY_LEVELS = ("account", SIGNED)
#: How the refusals name what was read.
THE_SET = "this node's MCP users"
#: The field of ``mcp_tools.json`` that says whether the node's own servers (:func:`protected_ids`) are the admin's alone
#: for every tool that does not only read.
OWN_SERVERS_FIELD = "store_admin_only"


class McpUsersError(errors.ConfigError):
    """The users and roles, or the relay's settings, break one of their rules - no relayed call runs on them."""


def normalise_account(text: Any) -> str:
    """An email as it is compared everywhere: stripped and lower-cased, one ``@`` with text on both sides, no space
    (``Thanh@...`` and `` thanh@...`` are one account, and a second record of it is refused, not matched)."""
    if not isinstance(text, str):
        raise McpUsersError(f"an account is an email address, text; got {type(text).__name__}.")
    account = text.strip().lower()
    local, at, domain = account.partition("@")
    if not at or not local or not domain or "@" in domain or any(ch.isspace() for ch in account):
        raise McpUsersError(f"{text!r} is not an email address: one @ with text on both sides, no space.")
    return account


def protected_ids(node: NodeRecord | None) -> frozenset[str]:
    """The node's own servers: its own record, the host the node runs on and the store's own database - a write on any
    of them can rewrite the node or its users. Below admin they are reached only by ``server_id``, and only to read
    unless the node states :data:`OWN_SERVERS_FIELD` false."""
    if node is None:
        return frozenset()
    return frozenset({node.server_id, node.host_server_id, node.store_server_id})


@dataclass(frozen=True)
class Grant:
    """Tools on servers. ``server_ids`` the records named by id (None: not narrowed by id); ``fields`` the other
    selector fields, each with its values lower-cased (a record is reached when it has one value of every field
    stated); ``tools`` each ``(by-object tool, operation)`` - operation None for every operation of the tool;
    ``origin`` where it was written - ``own grant`` or ``role <role_id>`` - for a refusal to name."""

    server_ids: frozenset[str] | None
    fields: tuple[tuple[str, frozenset[str]], ...]
    tools: frozenset[tuple[str, str | None]]
    origin: str

    def names_any(self, homes: list[tuple[str, str]]) -> bool:
        """Whether this grant names one of ``homes`` - the by-object ``(tool, operation)`` a call runs."""
        return any((tool, None) in self.tools or (tool, value) in self.tools for tool, value in homes)

    def reaches(self, server_id: str, *, records: dict[str, dict[str, Any]], node: NodeRecord | None) -> bool:
        """Whether ``server_id`` is in this grant's reach, the inventory being ``records`` as it is now. The
        node's own record, its host and its store are reached only by id, never by a field."""
        if server_id in protected_ids(node):
            if self.server_ids is None or server_id not in self.server_ids:
                return False
            record: dict[str, Any] = records.get(server_id, {})
        else:
            if server_id not in records or (self.server_ids is not None and server_id not in self.server_ids):
                return False
            record = records[server_id]
        return all(_value(record.get(name)) in values for name, values in self.fields)


@dataclass(frozen=True)
class McpUser:
    """One user as the node runs them: ``grants`` their own and their roles', resolved; ``tunnel_key_seconds`` their
    own or the node's. ``account`` the normalised email of their live tie, or None while they are tied to none."""

    user_id: str
    account: str | None
    active: bool
    level: int
    roles: tuple[str, ...]
    grants: tuple[Grant, ...]
    allowed_apps: tuple[str, ...]
    tunnel_key_seconds: int
    added_by: str
    note: str
    is_admin: bool


@dataclass(frozen=True)
class RelaySettings:
    """How a relayed call's user is proved - the relay's fields of the node's ``mcp_tools.json``."""

    security_level: str
    tunnel_key_seconds: int
    invite_seconds: int
    local_user_id: str | None
    #: 2.3: days before the node's registration certificate ends that its admin is warned, once a day (``jobs.key_watch``).
    certificate_warn_days: int
    #: 2.3: how far this machine's clock may be from dbabrain.dev's when a frame's pass is read (``lib.frame_pass``).
    pass_clock_slack_seconds: int
    #: The tools marked as changing something that need no signature at ``signed``, and how far off a signed
    #: call's deadline may be. No default here: a settings object made without them would answer who must sign by guess.
    unsigned_tools: tuple[str, ...]
    signed_call_seconds: int
    #: The notify level whose Telegram chat hears every change of the users and the registration. No default
    #: here: a chat guessed is a change said where nobody looks for it.
    notice_level: str
    #: The tools whose calls that chat is told of once they ran (``mcp.told``); a file that names none tells of none.
    notice_tools: tuple[str, ...]
    #: Whether the node's own servers are the admin's alone for what does not only read. ``None`` - the file does not say:
    #: such a call is refused by the field's name (``lib.mcp_access``), and everything else goes on. No default here: a
    #: value made up would open the store, or close it, with nothing in the file saying so.
    store_admin_only: bool | None
    #: The hosts a tunnel key's sign-in may have sent its code to (``redirect_host`` of the pass), lower
    #: case, and whether a pass naming none is refused.
    redirect_hosts: tuple[str, ...] = ("claude.ai", "claude.com")
    redirect_host_required: bool = True
    #: The only accounts this node answers, whatever their level here; None - no such list. An
    #: empty list is a list: nobody.
    accepted_accounts: tuple[str, ...] | None = None
    #: The id of the one dbabrain.dev signing key this node may be linked by; None - whichever
    #: signed its link.
    service_skid: str | None = None
    #: What ``tools/list`` shows a user of this node: ``callable`` - the tools they may call somewhere; ``all`` -
    #: every tool the node offers. It shows; what they may run is decided at each call, the same either way.
    tools_listed: str = "callable"

    def accepts(self, account: Any) -> bool:
        if self.accepted_accounts is None:
            return True
        return str(account or "").strip().lower() in self.accepted_accounts


@dataclass(frozen=True)
class BeyondLevel:
    """One tool a user's grant or role names and that gives them nothing: their level does not reach it, or it does not
    only read on one of the node's own servers (``user_id`` "" - a role's, whoever holds it)."""

    user_id: str
    origin: str
    tool: str
    #: The sentence that refuses it at a change; it names the record by its place, so two are compared without it.
    said: str = field(compare=False, default="")


@dataclass(frozen=True)
class McpUsers:
    """The whole set as the node runs it, with the relay's settings it was held to."""

    security_level: str
    tunnel_key_seconds: int
    invite_seconds: int
    local_user_id: str | None
    users: tuple[McpUser, ...]
    admin_level: int
    #: ``RelaySettings.store_admin_only``: what a call on the node's own servers is held to.
    store_admin_only: bool | None
    #: The commands the emergency-operations catalogue prices - what decides, with the catalogue's names, whether an
    #: operation only reads (``lib.mcp_tools.operation_read_only``).
    operations: frozenset[str] = field(default_factory=frozenset)
    #: What a grant or a role names and does not give: above its user's level, or the admin's on the node's own servers.
    beyond_level: tuple["BeyondLevel", ...] = ()

    def user_of(self, account: Any) -> McpUser | None:
        """The user tied to ``account`` (normalised as at load); None for an account of no user - or one that is no
        email."""
        try:
            wanted = normalise_account(account)
        except McpUsersError:
            return None
        return next((user for user in self.users if user.account == wanted), None)

    def user_by_id(self, user_id: str) -> McpUser | None:
        return next((user for user in self.users if user.user_id == user_id), None)

    def routed_accounts(self) -> list[dict[str, Any]]:
        """What the Worker routes to this node: each active user tied to an account - the account, their tunnel
        key's lifetime and the apps they may use. A user tied to none is not routed: nobody can call as them."""
        return [{"account": user.account, "tunnel_key_seconds": user.tunnel_key_seconds,
                 "allowed_apps": list(user.allowed_apps)}
                for user in self.users if user.active and user.account is not None]


# --------------------------------------------------------------------------- #
# Reading the set
# --------------------------------------------------------------------------- #
def _value(value: Any) -> str:
    # A selector compares without case: the reference's enums are case-insensitive (db_type, platform).
    return str(value if value is not None else "").strip().lower()


def records_and_node(inventory_document: Any) -> tuple[dict[str, dict[str, Any]], NodeRecord | None]:
    """The inventory's records by ``server_id`` and the node's own record - what a grant is read against."""
    from dbabrain.lib.node_record import NodeRecordError, parse_node_record

    if not isinstance(inventory_document, dict):
        raise McpUsersError("db_instances.json: one JSON object with db_instances; got "
                            f"{type(inventory_document).__name__}.")
    try:
        node = parse_node_record(inventory_document)
    except NodeRecordError as exc:
        raise McpUsersError(str(exc)) from None
    records = {str(item.get("server_id")): item for item in inventory_document.get("db_instances") or []
               if isinstance(item, dict) and str(item.get("server_id") or "").strip()}
    return records, node


def parse_relay_settings(document: Any, *, source: str = M.FILE_NAME) -> RelaySettings:
    """The relay's fields of the node's ``mcp_tools.json`` (the whole document, held to its declared model): every
    one stated - their values live in that file."""
    from dbabrain.lib import model_rules

    try:
        model = model_rules.validated(RELAY_OBJECT, document, where=source, side="input")
    except model_rules.DeclarationError as exc:
        raise McpUsersError(str(exc)) from None
    if model.security_level not in BUILT_SECURITY_LEVELS:
        raise McpUsersError(f"{source}: security_level {model.security_level!r} is not one this build runs - "
                            f"{' or '.join(BUILT_SECURITY_LEVELS)}.")
    return RelaySettings(security_level=model.security_level, tunnel_key_seconds=model.tunnel_key_seconds,
                         invite_seconds=model.invite_seconds, local_user_id=model.local_user_id,
                         certificate_warn_days=model.certificate_warn_days,
                         pass_clock_slack_seconds=model.pass_clock_slack_seconds,
                         unsigned_tools=_named_tools("unsigned_tools", model.unsigned_tools, source),
                         signed_call_seconds=model.signed_call_seconds,
                         notice_level=model.notice_level.strip().lower(),
                         notice_tools=_named_tools("notice_tools", model.notice_tools or (), source),
                         store_admin_only=model.store_admin_only,
                         redirect_hosts=_redirect_hosts(model.redirect_hosts, source),
                         redirect_host_required=model.redirect_host_required,
                         accepted_accounts=_accepted_accounts(model.accepted_accounts, source),
                         service_skid=_service_skid(model.service_skid, source),
                         tools_listed=model.tools_listed)


def _service_skid(stated: Any, source: str) -> str | None:
    """``service_skid`` as a key's id is written: 16 hexadecimal characters (``lib.dbabrain_key.skid_of``)."""
    if stated is None:
        return None
    if not re.fullmatch(r"[0-9a-f]{16}", stated):
        raise McpUsersError(f"{source}: service_skid is {stated!r} - the id of a dbabrain.dev signing key is 16 characters 0-9 a-f, "
                            "or null for whichever signed this node's link.")
    return stated


def _accepted_accounts(stated: Any, source: str) -> tuple[str, ...] | None:
    """``accepted_accounts`` as emails, each once - a wildcard or a domain is refused: the list names people."""
    if stated is None:
        return None
    accounts = []
    for item in stated:
        try:
            account = normalise_account(item)
        except McpUsersError as exc:
            raise McpUsersError(f"{source}: accepted_accounts names {item!r}, which is no email ({exc})") from None
        if account in accounts:
            raise McpUsersError(f"{source}: accepted_accounts names {account} twice")
        accounts.append(account)
    return tuple(accounts)


def _named_tools(field: str, names: Any, source: str) -> tuple[str, ...]:
    """``unsigned_tools`` or ``notice_tools``: each a tool of the catalogue by its own name, once."""
    strangers = [name for name in names if name not in M.TOOLS]
    if strangers:
        raise McpUsersError(f"{source}: {field} names {', '.join(map(repr, strangers))} - no tool of this node's "
                            "catalogue (`dbabrain mcp tools` lists them).")
    if len(set(names)) != len(names):
        raise McpUsersError(f"{source}: {field} names one tool twice.")
    return tuple(names)


def _redirect_hosts(hosts: Any, source: str) -> tuple[str, ...]:
    """``redirect_hosts`` as the node compares them: a bare host each, lower case, no scheme, path or port."""
    held = []
    for host in hosts:
        name = str(host).strip().lower().rstrip(".")
        if not name or any(mark in name for mark in ("/", ":", "@", " ")) and name not in ("::1", "[::1]"):
            raise McpUsersError(f"{source}: redirect_hosts holds {host!r} - a bare host each (claude.ai), no scheme, "
                                "path or port.")
        held.append(name.strip("[]"))
    if len(set(held)) != len(held):
        raise McpUsersError(f"{source}: redirect_hosts names one host twice.")
    return tuple(held)


def load_relay_settings(*, data_dir: Any) -> RelaySettings:
    """:func:`parse_relay_settings` of the node's own ``mcp_tools.json`` - :class:`McpUsersError` naming the file when
    the node has none (no fallback - until 2.3 the shipped file was read in its place, and a node ran on values nobody
    had stated for it; ``dbabrain common upgrade-config`` writes it). What the scheduler reads for the certificate's
    warning (2.3) and the node for its users."""
    from pathlib import Path

    from dbabrain.lib.json_io import load_json_file

    path = Path(data_dir) / M.FILE_NAME
    if not path.is_file():
        raise McpUsersError(f"this node has no {path} - its relay settings are stated there; `dbabrain common "
                            "upgrade-config` writes the shipped file, then the admin states its values.")
    try:
        document = load_json_file(path)
    except Exception as exc:  # noqa: BLE001 - said naming the file
        raise McpUsersError(f"{path} cannot be read ({type(exc).__name__}: {exc}).") from None
    return parse_relay_settings(document, source=str(path))


def _entry(reference: list[dict[str, Any]], name: str) -> dict[str, Any]:
    found = next((item for item in reference if item.get("object") == name), None)
    if found is None:
        raise McpUsersError(f"the reference describes no {name} - {THE_SET} cannot be read against it.")
    return found


def _selector_values(reference: list[dict[str, Any]]) -> dict[str, tuple[str, ...] | None]:
    """Each selector field but ``server_id``, and the values the reference declares for the ``db_instance`` field of
    the same name (None: no declared values - a value some record has). The fields are the reference's, never a list
    here: adding one is a reference change and its guard."""
    instance = {str(item.get("field")): item for item in _entry(reference, INSTANCE_OBJECT).get("fields") or []}
    found: dict[str, tuple[str, ...] | None] = {}
    for item in _entry(reference, SELECTOR_OBJECT).get("fields") or []:
        name = str(item.get("field"))
        if name == BY_ID:
            continue
        if name not in instance:
            raise McpUsersError(f"the reference's {SELECTOR_OBJECT}.{name} is no field of {INSTANCE_OBJECT}.")
        enum = (instance[name].get("constraint") or {}).get("enum")
        found[name] = tuple(_value(value) for value in enum) if enum else None
    return found


def _tool_names(levels: ToolLevels) -> dict[str, tuple[str, ...]]:
    named: dict[str, list[str]] = {}
    for tool, value in levels.levels:
        named.setdefault(tool, []).append(value)
    return {tool: tuple(values) for tool, values in named.items()}


@dataclass
class _Context:
    levels: ToolLevels
    tools: dict[str, M.Tool]
    operations: frozenset[str]
    records: dict[str, dict[str, Any]]
    node: NodeRecord | None
    selectors: dict[str, tuple[str, ...] | None]
    store_admin_only: bool | None
    names: dict[str, tuple[str, ...]] = field(default_factory=dict)
    #: Filled while the grants are read: ``(origin, tool, said)`` of each that names what is the admin's there.
    admins_there: list[tuple[str, str, str]] = field(default_factory=list)

    def read_only(self, tool: str, value: str) -> bool:
        spec = self.tools.get(tool)
        held = spec.operations.get(value) if spec is not None else None
        return held is not None and M.operation_read_only(held, set(self.operations))


def _grant(model: Any, where: str, origin: str, context: _Context) -> Grant:
    selector = model.servers
    stated = {name: getattr(selector, name) for name in (BY_ID, *context.selectors)
              if getattr(selector, name, None) is not None}
    if not stated:
        raise McpUsersError(f"{where}: servers states no field - name the servers by {BY_ID} or by "
                            f"{', '.join(context.selectors)}.")
    for name, values in stated.items():
        if not values:
            raise McpUsersError(f"{where}: servers.{name} is empty - a list of one or more values.")
    protected = protected_ids(context.node)
    ids = stated.get(BY_ID)
    if ids is not None:
        for server_id in ids:
            if server_id not in context.records and server_id not in protected:
                raise McpUsersError(f"{where}: servers.{BY_ID} {server_id!r} is no record of db_instances.json "
                                    "nor the node's own.")
        if protected & set(ids) and len(stated) > 1:
            # The node record states none of these fields: a field beside its id would quietly grant nothing.
            raise McpUsersError(f"{where}: the node's own record, its host and its store are named by {BY_ID} "
                                "alone - no other selector field beside them.")
    fields: list[tuple[str, frozenset[str]]] = []
    for name, declared in context.selectors.items():
        if name not in stated:
            continue
        held = declared if declared is not None else tuple(
            _value(record.get(name)) for record in context.records.values() if _value(record.get(name)))
        for value in stated[name]:
            if _value(value) not in held:
                said = "a value the reference declares" if declared is not None else "a value some record has"
                raise McpUsersError(f"{where}: servers.{name} {value!r} is not {said} for {INSTANCE_OBJECT}.{name}.")
        fields.append((name, frozenset(_value(value) for value in stated[name])))
    if not model.tools:
        raise McpUsersError(f"{where}: tools is empty - a grant names one or more tools.")
    tools: set[tuple[str, str | None]] = set()
    for text in model.tools:
        tool, colon, value = text.partition(":")
        if tool not in context.names:
            raise McpUsersError(f"{where}: {text!r} - {tool!r} is no tool of the tool-level table (by-object names).")
        if colon and value not in context.names[tool]:
            raise McpUsersError(f"{where}: {text!r} - {value!r} is no operation of {tool}.")
        key = (tool, value if colon else None)
        if key in tools or (tool, None) in tools or (key[1] is None and any(t == tool for t, _v in tools)):
            raise McpUsersError(f"{where}: {tool} is named twice in one grant.")
        tools.add(key)
    if ids is not None and protected & set(ids) and context.store_admin_only is not False:
        # Anything that runs, writes or deletes on the node's machine or in its store can rewrite the
        # node or its users - admin's, unless the node says otherwise.
        for tool, value in sorted(tools, key=lambda item: (item[0], item[1] or "")):
            values = [value] if value is not None else list(context.names[tool])
            changing = [item for item in values if not context.read_only(tool, item)]
            if changing:
                said = f"{tool}:{changing[0]}" if changing[0] else tool
                stated = "true" if context.store_admin_only else "not stated"
                context.admins_there.append((origin, said, (
                    f"{where}: {said} does not only read - below the admin level a grant on the "
                    "node's own record, the host it runs on or its store holds only operations that "
                    f"only read, while {OWN_SERVERS_FIELD} of {M.FILE_NAME} is {stated}.")))
    return Grant(server_ids=frozenset(ids) if ids is not None else None, fields=tuple(fields),
                 tools=frozenset(tools), origin=origin)


def _grants(models: list[Any], where: str, origin: str, context: _Context) -> tuple[Grant, ...]:
    grants = tuple(_grant(model, f"{where}.grants[{index}]", origin, context) for index, model in enumerate(models))
    seen: set[str] = set()
    for grant in grants:
        for server_id in sorted(grant.server_ids or ()):
            if server_id in seen:
                raise McpUsersError(f"{where}: {BY_ID} {server_id!r} is in two grants - one grant per server.")
            seen.add(server_id)
    return grants


def needed_level(tool: str, value: str | None, levels: ToolLevels) -> int:
    if value is not None:
        return levels.levels[(tool, value)]
    return min(level for (name, _value), level in levels.levels.items() if name == tool)


def parse_mcp_users(document: Any, *, settings: RelaySettings, inventory_document: Any, levels: ToolLevels,
                    tools: dict[str, M.Tool] | None = None, reference: list[dict[str, Any]] | None = None,
                    operations: set[str] | frozenset[str] | None = None, source: str = THE_SET) -> McpUsers:
    """``document`` - the set ``{"roles": [...], "users": [...]}`` the node assembles from its store, each user's
    ``account`` their live tie or null - held to every rule against the relay's ``settings``
    (:func:`parse_relay_settings`), the inventory (``inventory_document``, the whole ``db_instances.json``), the
    tool-level table and the reference; :class:`McpUsersError` on the first rule broken.

    ``tools``: the by-object catalogue an operation is read in (``lib.mcp_tools.TOOLS``); ``reference``: the
    reference's objects (the node's, read by ``lib.shared_objects``, when None); ``operations``: the emergency
    catalogue's commands (read the same way when None)."""
    from dbabrain.lib import model_rules

    if reference is None:
        from dbabrain.lib import shared_objects

        reference = shared_objects.load()
    if operations is None:
        from dbabrain.lib.json_io import load_json_file
        from dbabrain.lib.paths import reference_file

        operations = M.operation_commands(load_json_file(reference_file("emergency_operations.json")))
    try:
        model = model_rules.validated(SET_OBJECT, document, where=source, side="input")
    except model_rules.DeclarationError as exc:
        raise McpUsersError(str(exc)) from None
    records, node = records_and_node(inventory_document)
    context = _Context(levels=levels, tools=M.TOOLS if tools is None else tools, operations=frozenset(operations),
                       records=records, node=node, selectors=_selector_values(reference),
                       store_admin_only=settings.store_admin_only)
    context.names = _tool_names(levels)

    roles: dict[str, tuple[Grant, ...]] = {}
    for index, role in enumerate(model.roles):
        where = f"{source}: roles[{index}] ({role.role_id})"
        if role.role_id in roles:
            raise McpUsersError(f"{where}: role_id {role.role_id!r} is used twice.")
        if not role.grants:
            raise McpUsersError(f"{where}: grants is empty - a role is a set of grants.")
        roles[role.role_id] = _grants(role.grants, where, f"role {role.role_id}", context)
    beyond = [BeyondLevel("", origin, tool, said) for origin, tool, said in context.admins_there]

    admin_level = levels.admin_level
    stated = list(model.users)
    admins = {user.user_id for user in stated if user.level >= admin_level}
    users: list[McpUser] = []
    accounts: dict[str, str] = {}
    for index, user in enumerate(stated):
        where = f"{source}: users[{index}] ({user.user_id})"
        if any(other.user_id == user.user_id for other in users):
            raise McpUsersError(f"{where}: user_id {user.user_id!r} is used twice.")
        account = None
        if user.account is not None:
            try:
                account = normalise_account(user.account)
            except McpUsersError as exc:
                raise McpUsersError(f"{where}: account - {exc}") from None
            if account in accounts:
                raise McpUsersError(f"{where}: account is also {accounts[account]}'s (after strip and lower-case) - "
                                    "one email, one user.")
            accounts[account] = user.user_id
        if user.level > admin_level:
            raise McpUsersError(f"{where}: level {user.level} is above the admin level {admin_level} of the "
                                "tool-level table.")
        is_admin = user.user_id in admins
        if is_admin and account is None:
            raise McpUsersError(f"{where}: an admin is tied to its account - nobody becomes admin by an invite.")
        if is_admin and (user.roles or user.grants):
            raise McpUsersError(f"{where}: an admin takes no role and no grant - it runs every tool on every server; "
                                "a grant written for it would read as a limit that does not hold.")
        if user.added_by not in admins:
            raise McpUsersError(f"{where}: added_by {user.added_by!r} is no admin user of {THE_SET} - every user "
                                "is given by an admin.")
        apps = [app.strip() for app in user.allowed_apps]
        if any(not app for app in apps):
            raise McpUsersError(f"{where}: allowed_apps holds a blank name.")
        if len(set(apps)) != len(apps):
            raise McpUsersError(f"{where}: allowed_apps names one app twice.")
        for role_id in user.roles:
            if role_id not in roles:
                raise McpUsersError(f"{where}: role {role_id!r} is no role_id of {THE_SET}.")
        context.admins_there.clear()
        own = _grants(user.grants, where, "own grant", context)
        beyond += [BeyondLevel(user.user_id, origin, tool, said) for origin, tool, said in context.admins_there]
        grants = own + tuple(grant for role_id in user.roles for grant in roles[role_id])
        for grant in grants:
            for tool, value in sorted(grant.tools, key=lambda item: (item[0], item[1] or "")):
                needed = needed_level(tool, value, levels)
                if user.level < needed:
                    said = f"{tool}:{value}" if value is not None else tool
                    beyond.append(BeyondLevel(
                        user.user_id, grant.origin, said, f"{where}: {grant.origin} names {said}, which needs level "
                        f"{needed}; the user's level is {user.level} - a grant never lifts a level."))
        users.append(McpUser(
            user_id=user.user_id, account=account, active=user.active, level=user.level, roles=tuple(user.roles),
            grants=grants, allowed_apps=tuple(apps),
            tunnel_key_seconds=user.tunnel_key_seconds if user.tunnel_key_seconds is not None
            else settings.tunnel_key_seconds,
            added_by=user.added_by, note=user.note, is_admin=is_admin))
    if settings.local_user_id is not None and settings.local_user_id not in admins:
        raise McpUsersError(f"{M.FILE_NAME}: local_user_id {settings.local_user_id!r} is no admin user of "
                            f"{THE_SET} - a call on the node's own machine is its owner's.")
    return McpUsers(security_level=settings.security_level, tunnel_key_seconds=settings.tunnel_key_seconds,
                    invite_seconds=settings.invite_seconds, local_user_id=settings.local_user_id, users=tuple(users),
                    admin_level=admin_level, store_admin_only=settings.store_admin_only,
                    operations=frozenset(operations), beyond_level=tuple(beyond))


def check_admins(users: McpUsers, linked_account: Any) -> None:
    """The node's linked account (kept in its store beside the node token - the account its dbabrain key was issued
    for) is an admin of the set, and every other admin was added by that one. Called where the relay
    starts: someone who can change the users still cannot make their own email admin without the key's account."""
    try:
        linked = normalise_account(linked_account)
    except McpUsersError as exc:
        raise McpUsersError(f"the node's linked account: {exc}") from None
    admins = [user for user in users.users if user.is_admin]
    first = next((user for user in admins if user.account == linked), None)
    if first is None:
        raise McpUsersError(f"no admin user of {THE_SET} is tied to the node's linked account - the relay does not "
                            "start: the account the node's dbabrain key was issued for is its first admin.")
    for user in admins:
        if user is not first and user.added_by != first.user_id:
            raise McpUsersError(f"{THE_SET}: admin {user.user_id} is added_by {user.added_by!r}, not by "
                                f"{first.user_id}, the admin of the node's linked account - only that admin "
                                "gives another.")
