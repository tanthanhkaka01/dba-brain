"""Who a relayed MCP call runs as, on this node - the users and roles of the store, held whole (2.3, item 2.3.0.1).

The operator, 2026-12-17: *users and roles live in the store*, each tied to an email by an admin or by an invite the
person redeems; *nothing hard-coded*. ``lib.mcp_users`` holds the rules of a set and ``db.mcp_requests`` keeps the
rows; this module is the node's runtime view of them (plan ``audits/20261217_plan_mcp_users_levels_grants.md``, 0b, 3):

* **The set as the node runs it** (:meth:`NodeUsers.snapshot`): the store's users and roles, ``data/mcp_tools.json``'s
  relay settings, the inventory and the tool-level table, read through ``parse_mcp_users``. Kept, and built again only
  when something it was read from moved: ``users_version`` - **one** ``COUNT(*)`` of ``mcp_user_changes`` per relayed
  call, the only query a call costs here - and the three files' (mtime, size). So a user switched off or removed is
  refused from the very next call, with no restart (T09), and a SQL Server added to the inventory is in a selector's
  reach at once (T22).
* **Fail closed** (T08): a set the store holds that the rules refuse, or relay settings that cannot be read, refuses
  every relayed call naming why (``refused_users_file``) - nothing falls back to "the linked account is admin". A local
  stdio call is the machine owner's and still runs (plan 1.3).
* **The relay's three callables** (A8): :meth:`NodeUsers.accounts_of` (each active user tied to an email, with their
  tunnel key's lifetime and apps), :meth:`NodeUsers.redeem_invite` (the store ties the email, then Telegram says so) and
  :meth:`NodeUsers.pending_invites` (the open invites by their token's SHA-256). :meth:`NodeUsers.check_linked_admin`
  is A7's gate: the relay does not start while the node's linked account is not an admin of the set.
* **The tunnel key's lifetime** is the shorter of what the node states for the user and what dbabrain.dev last
  answered it routes for that account (the operator, 2026-12-17: dbabrain.dev caps every key at its policy maximum):
  :meth:`NodeUsers.accounts_answered` keeps that answer in the relay process; a key never lives longer than either
  side says, and **no key is accepted before dbabrain.dev's term for that account is held** - until 2.3 the node's
  own word stood alone until dbabrain.dev answered.

Every change is said on the operator's Telegram (:meth:`NodeUsers.notice`) - the critical level's chat - **in the
change's own store transaction**: the change and its message are written together or not at all, and a node with no
route for that level refuses the change, naming the setting (the operator, 2026-12-17: no fallback - until 2.3 a
change stood when its message could not be queued).
"""

from __future__ import annotations

import socket
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dbabrain.db import mcp_requests as R
from dbabrain.lib import mcp_tools as M
from dbabrain.lib.mcp_users import McpUsers, McpUsersError, RelaySettings, check_admins, normalise_account, \
    parse_mcp_users, parse_relay_settings

#: The level whose chat hears who may run what - the operator's (plan 1.4).
NOTICE_LEVEL = "critical"
#: The fields of a user the store answers that are not the set's model: the tie's id.
STORE_ONLY_USER_FIELDS = ("binding_id",)
#: What a refusal names when the set does not hold - never the set's own why, which names other users (T13).
SET_REFUSED = "this node's MCP users do not hold together - no relayed call runs until its admin puts them right"
#: Where the notice route is set - named when a change is refused for want of it.
NOTICE_SETTING = (f"telegram.enabled and a chat for the {NOTICE_LEVEL} level (telegram's level_chat_map in the tool "
                  "root's config.json)")


class NoticeRouteMissing(McpUsersError):
    """A change of the users refused because it could not be said on Telegram - the setting is named."""


class KeyTermNotHeld(McpUsersError):
    """A tunnel key refused because dbabrain.dev has not stated its term for the account to this node yet."""


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_size


def _unix(value: Any) -> int:
    """A moment the store answers (UTC text or a ``datetime``) as Unix seconds."""
    if isinstance(value, datetime):
        moment = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    else:
        text = str(value).strip()
        moment = datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text)
        moment = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    return int(moment.timestamp())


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


def by_whom() -> str:
    """Who made a change on this machine - the OS user and the host (``mcp_user_changes.changed_by``)."""
    import getpass

    try:
        user = getpass.getuser()
    except Exception as exc:  # noqa: BLE001 - said: a change is recorded by whom, or not made
        raise McpUsersError(f"the OS user making this change cannot be read ({type(exc).__name__}) - every change "
                            "of the users states who made it; nothing is written.") from None
    if not str(user or "").strip():
        raise McpUsersError("the OS user making this change has no name - every change of the users states who made "
                            "it; nothing is written.")
    return f"{user}@{socket.gethostname()}"


def _operator_chat() -> tuple[str, str]:
    """``(chat_id, why_none)`` - the critical level's chat, or why there is none (Telegram off, no chat): a change of
    the users is refused then (:meth:`NodeUsers.notice`)."""
    try:
        from dbabrain.lib.notify_route import chat_from_route
        from dbabrain.lib.telegram_route import telegram_route

        route = telegram_route(NOTICE_LEVEL)
    except Exception as exc:  # noqa: BLE001 - routing that cannot be read is "not configured", said
        return "", f"Telegram routing cannot be read ({type(exc).__name__})"
    chat = chat_from_route(route)
    if chat:
        return chat, ""
    if not route.get("enabled"):
        return "", "Telegram is not configured on this node (telegram.enabled is false)"
    return "", f"no Telegram chat is set for the {NOTICE_LEVEL} level"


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
class NodeUsers:
    """The users of one node, as its server and its admin commands read them. ``store``: the node's runtime store
    (``DbaBrainStore.from_config`` of the node's config when not given)."""

    node: Any
    store_: Any = None
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    _snapshot: Snapshot | None = field(default=None, repr=False)
    _started: bool = field(default=False, repr=False)
    #: account -> the tunnel key seconds dbabrain.dev last answered it routes (``accounts-ok``), in this process.
    effective: dict[str, int] = field(default_factory=dict)
    #: How many rows :meth:`server_started` closed ``interrupted``.
    interrupted_closed: int = 0

    # ----------------------------------------------------------------------- #
    # Reading
    # ----------------------------------------------------------------------- #
    def store(self) -> Any:
        if self.store_ is None:
            from dbabrain.db.store import DbaBrainStore

            self.store_ = DbaBrainStore.from_config(self.node.config())
        return self.store_

    def server_started(self) -> int:
        """Close what a crash of this host left open (``received`` / ``running`` -> ``interrupted``), once per server
        process and before its first request row - never from an admin command, which may run beside a live server on
        the same host."""
        with self._lock:
            if not self._started:
                self.interrupted_closed = R.close_interrupted(self.store())
                self._started = True
        return self.interrupted_closed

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

    def raw_user_of(self, account: Any) -> dict[str, Any] | None:
        """The store's user tied to ``account`` now - read even when the set is refused, so the refusal is stored
        under its user."""
        try:
            wanted = normalise_account(account)
        except McpUsersError:
            return None
        return next((user for user in self.snapshot().raw.get("users") or [] if user.get("account") == wanted), None)

    def local_user_id(self) -> str:
        """The user a local stdio call runs as (``mcp_tools.json`` ``local_user_id``) - :class:`McpUsersError` naming
        the field when it is null, and the file's own why when the settings cannot be read (the operator, 2026-12-17:
        a local call is checked and stored as a relayed one; until 2.3 it ran as the machine's owner, unrecorded)."""
        stated = self.settings().local_user_id
        if not stated:
            raise McpUsersError(f"{M.FILE_NAME} states local_user_id null - no call from this machine runs until it "
                                "names the admin user it runs as")
        return stated

    # ----------------------------------------------------------------------- #
    # The tunnel key's lifetime
    # ----------------------------------------------------------------------- #
    def accounts_answered(self, routed: Any) -> None:
        """dbabrain.dev's ``accounts-ok`` ``routed`` list - ``[{account, tunnel_key_seconds_stated,
        tunnel_key_seconds}]`` - kept in this process: the lifetime it gives each account. An item the node cannot
        read raises :class:`McpUsersError` and nothing of the list is kept (2.3: until then it was passed over, and that
        account's keys held to the node's word alone); the relay stops on it."""
        terms: dict[str, int] = {}
        for item in routed or []:
            if not isinstance(item, dict):
                raise McpUsersError(f"dbabrain.dev's key terms hold an item that is no object ({type(item).__name__})")
            account = normalise_account(item.get("account"))
            seconds = item.get("tunnel_key_seconds")
            if not isinstance(seconds, int) or isinstance(seconds, bool) or seconds < 1:
                raise McpUsersError(f"dbabrain.dev's key term for {account} is no whole number of seconds: {seconds!r}")
            terms[account] = seconds
        with self._lock:
            self.effective.update(terms)

    def effective_seconds(self, account: Any) -> int | None:
        try:
            return self.effective.get(normalise_account(account))
        except McpUsersError:
            return None

    def stated_seconds(self, raw_user: dict[str, Any], settings: RelaySettings | None) -> int | None:
        own = raw_user.get("tunnel_key_seconds")
        if isinstance(own, int) and not isinstance(own, bool) and own >= 1:
            return own
        return settings.tunnel_key_seconds if settings is not None else None

    def clock_slack(self) -> int:
        """How far this node's clock may be from dbabrain.dev's - ``pass_clock_slack_seconds`` (2.6.0.3: a key's issue,
        on dbabrain.dev's clock, against its tie, on this node's). Raises :class:`McpUsersError` when the settings
        cannot be read: never a number of its own."""
        settings = self.snapshot().settings
        if settings is None:
            raise McpUsersError(SET_REFUSED)
        return int(settings.pass_clock_slack_seconds)

    def lifetime_of(self, raw_user: dict[str, Any]) -> int:
        """The seconds a key of ``raw_user`` may live: the shorter of the node's word and dbabrain.dev's. Raises
        :class:`McpUsersError` when the node's own word cannot be read (the settings broken and the user states none),
        and :class:`KeyTermNotHeld` while dbabrain.dev has not stated its term for the account to this relay - no key is
        accepted on the node's word alone."""
        stated = self.stated_seconds(raw_user, self.snapshot().settings)
        if stated is None:
            raise McpUsersError(SET_REFUSED)
        effective = self.effective_seconds(raw_user.get("account"))
        if effective is None:
            raise KeyTermNotHeld("dbabrain.dev has not stated this account's key term to this node yet - the relay "
                                 "takes no key before it holds it")
        return min(stated, effective)

    # ----------------------------------------------------------------------- #
    # The relay's callables (A7, A8)
    # ----------------------------------------------------------------------- #
    def accounts_of(self) -> list[dict[str, Any]]:
        """Every active user tied to an email, with their key's lifetime and apps - what dbabrain.dev routes here.
        A set that does not hold raises: the relay says it and states nothing (never a guess)."""
        return self.current().routed_accounts()

    def check_linked_admin(self, linked_account: Any) -> None:
        """A7: the relay starts only when the node's linked account is an admin of the set and every other admin was
        added by that one (``lib.mcp_users.check_admins``) - :class:`McpUsersError` saying why not."""
        check_admins(self.current(), linked_account)

    def pending_invites(self) -> list[dict[str, Any]]:
        """The open invites - ``[{token_sha256, expires_at}]``, ``expires_at`` in Unix seconds - for the relay to
        state to dbabrain.dev. Never the token: the store keeps only its SHA-256."""
        now = int(datetime.now(timezone.utc).timestamp())
        found = []
        for invite in R.open_invites(self.store()):
            expires = _unix(invite["expires_at"])
            if expires > now:
                found.append({"token_sha256": invite["token_sha256"], "expires_at": expires})
        return found

    def redeem_invite(self, token_sha256: str, email: str, pass_: dict[str, Any] | None = None) -> dict[str, Any]:
        """Tie ``email`` (the one the person signed in with, from the signed pass) to the user of the invite holding
        ``token_sha256`` - once. The set as it would be after the tie is held first. An admin's invite ties nobody
        (T21): it is taken only from the email that admin is tied to, its tie stays as it is, and dbabrain.dev makes
        the route a redeemed invite gives. Answers ``{ok, why, user?, tunnel_key_seconds?, allowed_apps?}`` and never
        raises."""
        try:
            account = normalise_account(email)
            invite = R.invite_by_token(self.store(), token_sha256)
            if invite is None:
                return {"ok": False, "why": "no invite has this token."}
            snapshot = self.snapshot()
            raw = snapshot.raw
            user = next((item for item in raw.get("users") or [] if item.get("user_id") == invite["user_id"]), None)
            if user is None:
                return {"ok": False, "why": "the invite's user is no user of this node."}
            levels = snapshot.levels or self.levels()
            is_admin = user["level"] >= levels.admin_level
            if is_admin and user.get("account") != account:
                return {"ok": False, "why": "this invite is an admin's: it opens only for the email that admin is tied "
                                            "to, and you signed in with another - sign in with that email."}
            after = set_document(raw)
            for item in after["users"]:
                if item.get("account") == account and item["user_id"] != user["user_id"]:
                    return {"ok": False, "why": "this email is tied to another user of this node."}
                if item["user_id"] == user["user_id"]:
                    item["account"] = account
            held = self.proposed(after, settings=snapshot.settings, levels=levels).user_by_id(user["user_id"])
            notice = self.notice(lambda tied: (
                f"MCP admin {tied['user_id']} opened invite {tied['invite_id']} with its own email {account} - its tie is "
                "unchanged." if is_admin else
                f"MCP user {tied['user_id']} is now tied to {account} - invite {tied['invite_id']} redeemed"
                + (f"; it was tied to {tied['previous_account']}" if tied.get("previous_account") else "") + "."))
            tied = R.invite_redeem(self.store(), token_sha256=token_sha256, account=account, notice=notice,
                                   keep_tie=is_admin)
        except (R.McpUsersRefused, McpUsersError, ValueError) as exc:
            return {"ok": False, "why": str(exc)[:300]}
        except Exception as exc:  # noqa: BLE001 - the person reads that it failed, the node's log says why
            return {"ok": False, "why": f"the node could not take the invite ({type(exc).__name__})."}
        return {"ok": True, "why": "", "user": tied["user_id"], "tunnel_key_seconds": held.tunnel_key_seconds,
                "allowed_apps": list(held.allowed_apps)}

    # ----------------------------------------------------------------------- #
    # Telegram
    # ----------------------------------------------------------------------- #
    def notice(self, text_of: Any) -> R.Notice:
        """The Telegram notice a change is written with (``db.mcp_requests.Notice``), to the operator's chat - the
        critical level's. :class:`NoticeRouteMissing`, naming the setting, when there is no such chat: the change is
        then not made (the operator, 2026-12-17: no fallback)."""
        chat, why = _operator_chat()
        if not chat:
            raise NoticeRouteMissing(f"{why} - every change of this node's MCP users is said on Telegram, and this one "
                                     f"cannot be: nothing is written. Set {NOTICE_SETTING}.")
        host = socket.gethostname()

        def said(result: Any) -> str | None:
            text = text_of(result)
            return f"MCP users|{host}|{text}" if text else None

        return R.Notice(chat_id=chat, text_of=said)


__all__ = ["KeyTermNotHeld", "NOTICE_LEVEL", "NOTICE_SETTING", "NodeUsers", "NoticeRouteMissing", "SET_REFUSED",
           "Snapshot", "by_whom", "inventory_document", "relay_document", "set_document"]
