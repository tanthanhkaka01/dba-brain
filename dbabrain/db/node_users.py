"""The users of a node as one decision reads them: the store's users and roles held whole, now (2.3; here since 2.7.0.75).

``lib.mcp_users`` holds the rules of a set and ``db.mcp_requests`` keeps the rows; :class:`UsersOfNode` puts them
together with the node's own files - ``data/mcp_tools.json``'s relay settings, the inventory, the tool-level table - and
answers a :class:`Snapshot`. It was ``dbabrain.mcp.users``' alone until the AI assistant ran as the user of the person who
asks (ORD 572, N-05): the ``telegram`` app may not import the ``mcp`` one (rules R01), so the half both read is here, beside
the rows it reads. The relay's half - the tunnel key's term, the invites, what is told to dbabrain.dev - stays there.

**Read at every call, rebuilt only when it moved**: ``users_version`` - one ``COUNT(*)`` of ``mcp_user_changes`` - and the
three files' (mtime, size). So a user switched off or removed is refused from the very next call (T09), and a server
added to the inventory is in a selector's reach at once (T22). **Fail closed** (T08): a set the rules refuse, or settings
that cannot be read, is a snapshot with ``users`` None, and no call runs on it.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dbabrain.db import mcp_requests as R
from dbabrain.lib import mcp_tools as M
from dbabrain.lib.mcp_users import McpUsers, McpUsersError, RelaySettings, parse_mcp_users, parse_relay_settings

#: The fields of a user the store answers that are not the set's model: the tie's id.
STORE_ONLY_USER_FIELDS = ("binding_id",)
#: What a refusal names when the set does not hold - never the set's own why, which names other users (T13).
SET_REFUSED = "this node's MCP users do not hold together - no relayed call runs until its admin puts them right"


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_size


def relay_document(data_dir: Path) -> Any:
    """The node's own ``mcp_tools.json`` - where the relay settings live. :class:`McpUsersError` naming the file when
    the node has none: never the shipped file in its place (the operator, 2026-12-17: no fallback)."""
    from dbabrain.lib.json_io import load_json_file

    path = Path(data_dir) / M.FILE_NAME
    if not path.is_file():
        raise McpUsersError(f"this node has no {path} - its relay settings are stated there; `dbabrain common "
                            "upgrade-config` writes the shipped file, then the admin states its values.")
    return load_json_file(path)


def inventory_document(data_dir: Path) -> dict[str, Any]:
    """The whole ``db_instances.json`` - the list and the node's own block - each record under both field spellings,
    so a selector on ``environment`` reads a record that still writes ``env``. No file: an inventory of nothing."""
    from dbabrain.lib.data_sources import db_instances_path
    from dbabrain.lib.field_names import with_both_names
    from dbabrain.lib.json_io import load_json_file

    path = db_instances_path(data_dir)
    if not path.is_file():
        return {"db_instances": []}
    document = load_json_file(path)
    if not isinstance(document, dict):
        return document
    records = [with_both_names(item, "db_instance") if isinstance(item, dict) else item
               for item in document.get("db_instances") or []]
    return {**document, "db_instances": records}


def set_document(raw: dict[str, Any]) -> dict[str, Any]:
    """The store's users and roles as the set's model reads them (the tie's id is the store's, not the set's)."""
    return {"roles": [dict(role) for role in raw.get("roles") or []],
            "users": [{k: v for k, v in user.items() if k not in STORE_ONLY_USER_FIELDS}
                      for user in raw.get("users") or []]}


@dataclass
class Snapshot:
    """What one decision is read against. ``users`` None when the set is refused - ``error`` says why."""

    key: tuple[Any, ...]
    raw: dict[str, Any]
    settings: RelaySettings | None
    inventory: dict[str, Any]
    levels: Any
    users: McpUsers | None
    error: str = ""


@dataclass
class UsersOfNode:
    """The users of one node, read. ``node``: what states its ``data_dir``, ``reference`` and ``operations`` (and its
    ``config()``, for the store when ``store_`` is not given - ``DbaBrainStore.from_config`` of it)."""

    node: Any
    store_: Any = None
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    _snapshot: Snapshot | None = field(default=None, repr=False)

    def store(self) -> Any:
        if self.store_ is None:
            from dbabrain.db.store import DbaBrainStore

            self.store_ = DbaBrainStore.from_config(self.node.config())
        return self.store_

    def settings(self) -> RelaySettings:
        return parse_relay_settings(relay_document(self.node.data_dir))

    def levels(self) -> Any:
        from dbabrain.lib.mcp_rights import load_tool_levels

        return load_tool_levels(data_dir=Path(self.node.data_dir))

    def _key(self) -> tuple[Any, ...]:
        from dbabrain.lib.data_sources import db_instances_path
        from dbabrain.lib.mcp_rights import FILE_NAME as LEVELS_FILE

        data = Path(self.node.data_dir)
        return (R.users_version(self.store()), _stamp(db_instances_path(data)), _stamp(data / M.FILE_NAME),
                _stamp(data / LEVELS_FILE))

    def snapshot(self) -> Snapshot:
        """The set as it is now - rebuilt only when the store's changes or one of the files moved. Raises only when
        the store cannot be read at all; a set that breaks a rule is a snapshot with ``users`` None."""
        key = self._key()
        with self._lock:
            if self._snapshot is not None and self._snapshot.key == key:
                return self._snapshot
            raw = R.users_and_roles(self.store())
            inventory: dict[str, Any] = {"db_instances": []}
            settings, levels, users, error = None, None, None, ""
            try:
                settings = self.settings()
                inventory = inventory_document(Path(self.node.data_dir))
                levels = self.levels()
                users = self.proposed(set_document(raw), settings=settings, inventory=inventory, levels=levels)
            except Exception as exc:  # noqa: BLE001 - any way the set fails, no relayed call runs on it (T08)
                users, error = None, f"{type(exc).__name__}: {exc}" if not isinstance(exc, McpUsersError) else str(exc)
            self._snapshot = Snapshot(key=key, raw=raw, settings=settings, inventory=inventory, levels=levels,
                                      users=users, error=error)
            return self._snapshot

    def proposed(self, document: dict[str, Any], *, settings: RelaySettings | None = None,
                 inventory: dict[str, Any] | None = None, levels: Any = None) -> McpUsers:
        """``document`` (``{"roles", "users"}``) held to every rule against this node - what a set would be after a
        change, before the change is written. :class:`McpUsersError` on the first rule it breaks."""
        return parse_mcp_users(
            document, settings=settings or self.settings(),
            inventory_document=inventory if inventory is not None else inventory_document(Path(self.node.data_dir)),
            levels=levels or self.levels(), reference=self.node.reference, operations=set(self.node.operations))

    def current(self) -> McpUsers:
        """The set, or :class:`McpUsersError` saying why none runs."""
        snapshot = self.snapshot()
        if snapshot.users is None:
            raise McpUsersError(snapshot.error or SET_REFUSED)
        return snapshot.users

    def local_user_id(self) -> str:
        """The user a local stdio call runs as (``mcp_tools.json`` ``local_user_id``) - :class:`McpUsersError` naming
        the field when it is null, and the file's own why when the settings cannot be read (the operator, 2026-12-17:
        a local call is checked and stored as a relayed one; until 2.3 it ran as the machine's owner, unrecorded)."""
        stated = self.settings().local_user_id
        if not stated:
            raise McpUsersError(f"{M.FILE_NAME} states local_user_id null - no call from this machine runs until it "
                                "names the admin user it runs as")
        return stated


__all__ = ["SET_REFUSED", "STORE_ONLY_USER_FIELDS", "Snapshot", "UsersOfNode", "inventory_document", "relay_document",
           "set_document"]
