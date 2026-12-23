"""Who a relayed MCP call runs as, on this node - the users and roles of the store, held whole (2.3, item 2.3.0.1).

The operator, 2026-12-17: *users and roles live in the store*, each tied to an email by an admin or by an invite the
person redeems; *nothing hard-coded*. ``lib.mcp_users`` holds the rules of a set and ``db.mcp_requests`` keeps the
rows; this module is the node's runtime view of them (plan ``audits/20261217_plan_mcp_users_levels_grants.md``, 0b, 3):

* **The set as the node runs it** (``db.node_users.UsersOfNode.snapshot``, which the AI assistant reads too): the store's users and roles, ``data/mcp_tools.json``'s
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

Every change is said on the operator's Telegram (:meth:`NodeUsers.notice`) - the chat of the level ``notice_level`` of
``mcp_tools.json`` names (2.7.0.84; ``critical`` was fixed here until then) - **in the change's own store transaction**: the change and its message are written together or not at all, and a node with no
route for that level refuses the change, naming the setting (the operator, 2026-12-17: no fallback - until 2.3 a
change stood when its message could not be queued).
"""

from __future__ import annotations

import socket
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dbabrain.db import mcp_requests as R
# The half the AI assistant reads too (2.7.0.75): the names stay importable from here.
from dbabrain.db.node_users import (  # noqa: F401 - re-exported
    SET_REFUSED, Snapshot, UsersOfNode, inventory_document, relay_document, set_document)
from dbabrain.lib import mcp_tools as M
from dbabrain.lib.mcp_users import McpUsersError, RelaySettings, check_admins, normalise_account


def notice_setting(level: str) -> str:
    """Where the notice route is set - named when a change is refused for want of it."""
    return (f"telegram.enabled and a chat for the {level} level (telegram's level_chat_map in the tool root's "
            f"config.json), or another level as notice_level in data/{M.FILE_NAME}")


class NoticeRouteMissing(McpUsersError):
    """A change of the users refused because it could not be said on Telegram - the setting is named."""


class KeyTermNotHeld(McpUsersError):
    """A tunnel key refused because dbabrain.dev has not stated its term for the account to this node yet."""


def _unix(value: Any) -> int:
    """A moment the store answers (UTC text or a ``datetime``) as Unix seconds."""
    if isinstance(value, datetime):
        moment = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    else:
        text = str(value).strip()
        moment = datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text)
        moment = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    return int(moment.timestamp())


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


def _operator_chat(level: str) -> tuple[str, str]:
    """``(chat_id, why_none)`` - the chat of ``level``, or why there is none (Telegram off, no chat): a change of the
    users is refused then (:meth:`NodeUsers.notice`)."""
    try:
        from dbabrain.lib.notify_route import chat_from_route
        from dbabrain.lib.telegram_route import telegram_route

        route = telegram_route(level)
    except Exception as exc:  # noqa: BLE001 - routing that cannot be read is "not configured", said
        return "", f"Telegram routing cannot be read ({type(exc).__name__})"
    chat = chat_from_route(route)
    if chat:
        return chat, ""
    if not route.get("enabled"):
        return "", "Telegram is not configured on this node (telegram.enabled is false)"
    return "", f"no Telegram chat is set for the {level} level"


@dataclass
class NodeUsers(UsersOfNode):
    """The users of one node, as its server and its admin commands read them: ``db.node_users.UsersOfNode`` and the
    relay's half."""

    _started: bool = field(default=False, repr=False)
    #: account -> the tunnel key seconds dbabrain.dev last answered it routes (``accounts-ok``), in this process.
    effective: dict[str, int] = field(default_factory=dict)
    #: How many rows :meth:`server_started` closed ``interrupted``.
    interrupted_closed: int = 0

    # ----------------------------------------------------------------------- #
    # Reading
    # ----------------------------------------------------------------------- #
    def server_started(self) -> int:
        """Close what a crash of this host left open (``received`` / ``running`` -> ``interrupted``), once per server
        process and before its first request row - never from an admin command, which may run beside a live server on
        the same host."""
        with self._lock:
            if not self._started:
                self.interrupted_closed = R.close_interrupted(self.store())
                self._started = True
        return self.interrupted_closed

    def raw_user_of(self, account: Any) -> dict[str, Any] | None:
        """The store's user tied to ``account`` now - read even when the set is refused, so the refusal is stored
        under its user."""
        try:
            wanted = normalise_account(account)
        except McpUsersError:
            return None
        return next((user for user in self.snapshot().raw.get("users") or [] if user.get("account") == wanted), None)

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
        A set that does not hold raises: the relay says it and states nothing (never a guess). Where the node states
        its own list (``accepted_accounts``), an account outside it is not stated: no way to this node is opened for it."""
        settings = self.settings()
        return [entry for entry in self.current().routed_accounts() if settings.accepts(entry["account"])]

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
        """The Telegram notice a change is written with (``db.mcp_requests.Notice``), to the chat of the node's
        ``notice_level``. :class:`NoticeRouteMissing`, naming the setting, when there is no such chat: the change is
        then not made (the operator, 2026-12-17: no fallback) - never said in another level's chat instead."""
        level = self.settings().notice_level
        chat, why = _operator_chat(level)
        if not chat:
            raise NoticeRouteMissing(f"{why} - every change of this node's MCP users is said on Telegram, and this one "
                                     f"cannot be: nothing is written. Set {notice_setting(level)}.")
        host = socket.gethostname()

        def said(result: Any) -> str | None:
            text = text_of(result)
            return f"MCP users|{host}|{text}" if text else None

        return R.Notice(chat_id=chat, text_of=said)


__all__ = ["KeyTermNotHeld", "NodeUsers", "NoticeRouteMissing", "SET_REFUSED", "Snapshot", "by_whom",
           "inventory_document", "notice_setting", "relay_document", "set_document"]
