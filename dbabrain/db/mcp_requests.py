"""The MCP users and roles, their emails, their tunnel keys and every MCP request - kept for ever in the store.

The rule: *each time dbabrain receives an MCP request it must store the whole request: the user calling, the
moment, from which app, which client ...; after it runs, store its result too; each request with a primary key
entirely its own, a foreign key to the users table* - and *never delete: these requests are much needed*. The same
day: the users and roles live in the store, not in a file - written only by the admin's commands, the whole set
checked by ``lib`` before a write, each write here one transaction with its ``mcp_user_changes`` row. The tables
are ``store_schema.MCP_SCHEMA_SQL`` (store schema 8), made by ``DbaBrainStore.initialize`` on SQLite and
PostgreSQL.

What the node's commands and runtime call, each on a store with ``connect()`` and ``initialize()`` (a
``DbaBrainStore``):

* users and roles - :func:`role_upsert`, :func:`role_remove`, :func:`user_upsert`, :func:`user_remove`, and
  :func:`user_upsert_tied` - a user and its tie in one transaction, how an admin is written; read back
  whole by :func:`users_and_roles`, re-read only when :func:`users_version` moves; every change by
  :func:`user_changes`.
* a user's email (one live tie per user and per email) - :func:`tie_account` (the admin's direct tie),
  :func:`invite_created` / :func:`invite_redeem` / :func:`invite_revoke` (the person ties their own sign-in),
  :func:`account_untie`; read by :func:`live_tie_of_account`, :func:`live_ties`, :func:`live_binding`. A live tie
  ends only by a redeemed invite of that user or the explicit untie - and with the user, when it is removed.
  :func:`tie_account` ties only a user tied to no email.
* :func:`key_seen` - a tunnel key recorded at its first sight, the app's key before it ended ``rotated``.
* :func:`request_received` **before** a verdict, then :func:`request_verdict`, :func:`request_running`,
  :func:`request_finished`. A row that cannot be written raises :class:`McpRequestNotStored`: the caller refuses
  the call (*every request must be stored*).
* reads for the admin's commands and the relay - :func:`open_invites`, :func:`taken_invites`, :func:`invite_by_token`,
  :func:`invites_listed`, :func:`requests_of`.
* :func:`unknown_account_frame` - a frame whose email is no user's, kept apart (no user, so no foreign key).
* :func:`close_interrupted` - rows a crash left ``received`` / ``running`` on this host closed ``interrupted``;
  :func:`close_stale` - the AI assistant's, by their age.

Nothing here deletes a row, and nothing in dbabrain may (``tests/db/test_the_mcp_users_table.py``). Moments are
written as UTC text with microseconds - one shape, so SQLite's text compares as the moments do - and read back from
either backend as that text.
"""

from __future__ import annotations

import copy
import json
import re
import socket
import uuid
from collections.abc import Callable
import dataclasses
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from dbabrain.lib import errors

#: The states a request row passes through (the CHECK on ``mcp_requests.status`` holds the same words).
STATUSES = ("received", "running", "done", "failed", "refused", "interrupted")
#: The verdict a row carries from :func:`request_received` until :func:`request_verdict` gives it one.
PENDING = "pending"
#: The verdict that lets a request run - the word lib.mcp_access decides it with, defined there once.
from dbabrain.lib.mcp_access import ALLOWED  # noqa: E402
#: What :func:`key_seen` answers.
KEY_OK = "ok"
KEY_EXPIRED = "refused_key_expired"
KEY_ENDED = "refused_key_ended"
KEY_TOO_LONG = "refused_key_too_long"
KEY_UNKNOWN = "refused_key_unknown"
#: A key issued before the tie it would open - recorded ended ``before_tie`` at its first sight.
KEY_BEFORE_TIE = "refused_key_before_tie"
#: A key refused because dbabrain.dev has not stated its term for the account to this node yet (2.3: no key is held
#: to the node's word alone).
KEY_TERM_NOT_HELD = "refused_key_term_not_held"
#: A key from an app (OAuth client_id) its tie does not list in ``mcp_user_clients``, or one the admin
#: revoked: the app's name is the app's own word, so the node holds each tie to the client_ids it allowed.
KEY_CLIENT_NOT_ALLOWED = "refused_key_client_not_allowed"
#: The pass says the key's sign-in sent its code to a host this node does not allow
#: (``mcp_tools.json`` redirect_hosts), or names none while redirect_host_required - kept apart, no key recorded.
REDIRECT_HOST_REFUSED = "refused_redirect_host"
#: Who listed a tie's first app: the node, at the first key it saw for the tie - or, for a tie whose keys came before
#: the table, from those keys' apps.
FIRST_APP_BY = "node: first app of the tie"
EARLIER_KEYS_BY = "node: an app its keys came from before 2.90.07"
#: What a stored value of a secret-shaped field becomes (a secret never enters over MCP - refused, 0.39.0 - and none
#: is stored, even when a caller forgot to redact).
REDACTED = "[redacted]"

#: A user as the store holds it: the field, its column, and whether it is a JSON document.
_USER_COLUMNS = (("level", "level", False), ("roles", "roles_json", True), ("grants", "grants_json", True),
                 ("allowed_apps", "allowed_apps_json", True), ("tunnel_key_seconds", "tunnel_key_seconds", False),
                 ("active", "active", False), ("added_by", "added_by", False), ("note", "note", False))
_ROLE_COLUMNS = (("grants", "grants_json", True), ("note", "note", False))


class McpRequestNotStored(errors.OperationFailed):
    """A request row could not be written: the call it records is refused, nothing runs."""


class McpUsersRefused(errors.Refused):
    """A change of the users, roles or ties the store will not make - nothing of it is written. ``reason`` is one
    word: ``unknown``, ``invalid``, ``role_in_use``, ``user_deleted``, ``account_taken``, ``already_tied``,
    ``not_tied`` - and of a signing key (``db.mcp_signing``) ``key_held``, or the
    status it ended with: ``expired``, ``rotated``, ``revoked``."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


class McpInviteRefused(McpUsersRefused):
    """An invite that cannot be made, redeemed or revoked; ``reason`` adds ``expired``, ``redeemed``, ``revoked``,
    ``other_email`` and ``user_off``."""


@dataclass(frozen=True)
class Notice:
    """The Telegram message a change of the users is said in - written in **the change's own transaction** (no
    fallback - until 2.3 a change stood when its message could not be queued, and nobody heard of it). ``text_of``
    is given what the change answers and says the message, or None for nothing (a record left unchanged); ``sent``
    collects each message's ``send_tlgmsg_id``. A write given no notice says nothing - ``mcp.users`` gives one to
    every change an admin or an invite makes."""

    chat_id: str
    text_of: Callable[[Any], str | None]
    note: str = "MCP users change"
    source_type: str = "mcp_users"
    message_type: str = "plain"
    sent: list[int] = dataclasses.field(default_factory=list)


def said_with(store: Any, notice: Notice, result: Any, write: Callable[[], Any] | None = None) -> None:
    """``notice``'s message for ``result`` queued, and ``write`` (a change kept outside this store - the node's secret
    store) made inside the same transaction: ``write`` raising rolls the message back; a message that cannot be queued
    raises before ``write`` runs. For a change that is not a row of the users."""
    store.initialize()
    with store.connect() as conn:
        _notify(conn, notice, result)
        if write is not None:
            write()


def _notify(conn: Any, notice: Notice | None, result: Any) -> None:
    """Queue ``notice``'s message for ``result`` on ``conn`` - a failure raises, and the change rolls back with it."""
    if notice is None:
        return
    text = notice.text_of(result)
    if not text:
        return
    from dbabrain.db.store_telegram import insert_send_message

    notice.sent.append(insert_send_message(conn, tlgchat_id=notice.chat_id, message_text=text[:3900], note=notice.note,
                                           source_type=notice.source_type, message_type=notice.message_type))


# --------------------------------------------------------------------------- #
# Moments and values
# --------------------------------------------------------------------------- #
def _utc(value: Any = None) -> datetime:
    """A moment as an aware UTC ``datetime``: now for ``None``; a ``datetime`` (naive is UTC), UTC text as the store
    answers it (``...Z``), or a Unix time in seconds."""
    if value is None:
        return datetime.now(timezone.utc)
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(value, tz=timezone.utc)
    text = str(value).strip()
    if not text:
        raise ValueError("a moment is empty")
    moment = datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text)
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)


def _text(value: Any = None) -> str:
    return _utc(value).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _optional_text(value: Any) -> str | None:
    return None if value in (None, "") else _text(value)


def _json_text(value: Any) -> str:
    """A document as JSON text: a ``str`` that is JSON already is kept as written, any other ``str`` (an answer that
    is not JSON) is stored as a JSON string, everything else is dumped."""
    if isinstance(value, str):
        try:
            json.loads(value)
            return value
        except ValueError:
            return json.dumps(value, ensure_ascii=False)
    return json.dumps(value, ensure_ascii=False, default=str)


def _clip(value: Any) -> str | None:
    return None if value in (None, "") else str(value)[:4000]


_PATH_PART = re.compile(r"([^.\[\]]+)|\[(\d+)\]")


def _masked(command: str, request: Any) -> Any:
    """``request`` with every value :func:`dbabrain.lib.mcp_tools.secrets_carried` names replaced by
    :data:`REDACTED`. The node's own redactor (its secret store's values) runs before; this holds the shape.

    Raises ``ValueError`` when that cannot be done whole - a request that is not JSON, or a secret's path that does not
    lead to it: the row is then not written (``McpRequestNotStored``) and the call it records does not run. Until 2.3 a
    path that led nowhere was skipped, and what it named was stored as sent (no fallback)."""
    from dbabrain.lib import mcp_tools

    if isinstance(request, str):
        try:
            request = json.loads(request)
        except ValueError as exc:
            raise ValueError("the request is not JSON - which of its values are secrets cannot be read") from exc
    paths = mcp_tools.secrets_carried(str(command or ""), request)
    if not paths:
        return request
    masked = copy.deepcopy(request)
    for path in paths:
        parts = [int(index) if index else name for name, index in _PATH_PART.findall(path)]
        holder = masked
        try:
            for part in parts[:-1]:
                holder = holder[part]
            holder[parts[-1]] = REDACTED
        except (KeyError, IndexError, TypeError) as exc:
            raise ValueError(f"the secret at {path} cannot be masked - nothing of the request is stored") from exc
    return masked


def _host(host_name: str | None) -> str:
    return str(host_name or socket.gethostname())


def _new_id() -> str:
    return str(uuid.uuid4())


def _normal_account(account: Any) -> str:
    """The email as it is compared and tied: stripped, lower-case."""
    return str(account or "").strip().lower()


def _by(by: Any) -> str:
    who = str(by or "").strip()
    if not who:
        raise ValueError("a change states who made it (by)")
    return who


# --------------------------------------------------------------------------- #
# The record of every change
# --------------------------------------------------------------------------- #
def _changed(conn: Any, *, at: str, by: str, object: str, object_id: str, action: str, before: Any = None,
             after: Any = None) -> None:
    conn.execute("INSERT INTO mcp_user_changes (change_id, changed_at, changed_by, object, object_id, action, "
                 "before_json, after_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (_new_id(), at, by, object, str(object_id), action,
                  None if before is None else json.dumps(before, ensure_ascii=False, default=str),
                  None if after is None else json.dumps(after, ensure_ascii=False, default=str)))


def node_id(store: Any, *, now: Any = None, host_name: str | None = None) -> str:
    """This dbabrain's node_id - made once, then always the same (*one node_id, shared by the master and the worker*).
    Both read this store, so whichever asks first makes it and the other reads it; two asking at the same moment meet
    the one-row key, and the loser reads the winner's id. A random UUID4, never derived from a machine, so no two
    installations repeat one; dbabrain.dev binds it to the node token at registration."""
    store.initialize()
    with store.connect() as conn:
        row = conn.execute("SELECT node_id FROM mcp_node_identity WHERE one_row = 1").fetchone()
        if row is not None:
            return str(row["node_id"])
    try:
        with store.connect() as conn:
            conn.execute("INSERT INTO mcp_node_identity (one_row, node_id, created_at, created_on_host) "
                         "VALUES (1, ?, ?, ?)", (_new_id(), _text(now), _host(host_name)))
    except Exception as exc:
        if not _unique_lost(exc):
            raise
    with store.connect() as conn:
        return str(conn.execute("SELECT node_id FROM mcp_node_identity WHERE one_row = 1").fetchone()["node_id"])


def users_version(store: Any) -> int:
    """How many changes the users, roles, ties and invites have had - it only grows (nothing is deleted from
    ``mcp_user_changes``), so a node re-reads :func:`users_and_roles` only when it moves. Not a clock: the worker's
    is set back a minute a day, and a moment would read as no change."""
    store.initialize()
    with store.connect() as conn:
        return int(conn.execute("SELECT COUNT(*) AS n FROM mcp_user_changes").fetchone()["n"])


def user_changes(store: Any, *, object: str | None = None, object_id: str | None = None,
                 limit: int = 200) -> list[dict[str, Any]]:
    """The newest changes first - of one object (``user``, ``role``, ``tie``, ``invite``) and id when named."""
    where, params = [], []
    if object:
        where.append("object = ?")
        params.append(object)
    if object_id:
        where.append("object_id = ?")
        params.append(str(object_id))
    sql = "SELECT * FROM mcp_user_changes" + (" WHERE " + " AND ".join(where) if where else "")
    store.initialize()
    with store.connect() as conn:
        rows = conn.execute(sql + " ORDER BY changed_at DESC, change_id LIMIT ?", (*params, max(1, int(limit)))).fetchall()
    return [{**dict(row), "before": json.loads(row["before_json"]) if row["before_json"] else None,
             "after": json.loads(row["after_json"]) if row["after_json"] else None} for row in rows]


# --------------------------------------------------------------------------- #
# Roles and users
# --------------------------------------------------------------------------- #
def _shape(record: Any, columns: tuple[tuple[str, str, bool], ...], key: str) -> dict[str, Any]:
    """The fields the store keeps of ``record``, each stated - the store's own invariants; the whole set's rules
    (levels, grants naming what exists, admins) are ``lib``'s, checked before a write."""
    if not isinstance(record, dict):
        raise McpUsersRefused("invalid", f"a {key[:-3]} is an object.")
    record_id = record.get(key)
    if not isinstance(record_id, str) or not record_id.strip() or record_id != record_id.strip():
        raise McpUsersRefused("invalid", f"{key} is text without spaces around it.")
    missing = [field for field, _column, _doc in columns if field not in record]
    if missing:
        raise McpUsersRefused("invalid", f"{key[:-3]} {record_id} states no {', '.join(missing)}.")
    shaped = {key: record_id, **{field: record[field] for field, _column, _doc in columns}}
    for field, _column, doc in columns:
        value = shaped[field]
        if doc and not isinstance(value, list):
            raise McpUsersRefused("invalid", f"{key[:-3]} {record_id}: {field} is a list.")
    if "level" in shaped and (isinstance(shaped["level"], bool) or not isinstance(shaped["level"], int)
                              or shaped["level"] < 0):
        raise McpUsersRefused("invalid", f"user {record_id}: level is a whole number of 0 or more.")
    seconds = shaped.get("tunnel_key_seconds")
    if seconds is not None and (isinstance(seconds, bool) or not isinstance(seconds, int) or seconds < 1):
        raise McpUsersRefused("invalid", f"user {record_id}: tunnel_key_seconds is a whole number of seconds, 1 or "
                                         "more, or null for the node's.")
    if "active" in shaped and not isinstance(shaped["active"], bool):
        raise McpUsersRefused("invalid", f"user {record_id}: active is true or false.")
    for field in ("added_by", "note"):
        if field in shaped and not isinstance(shaped[field], str):
            raise McpUsersRefused("invalid", f"{key[:-3]} {record_id}: {field} is text.")
    return shaped


def _read(row: Any, columns: tuple[tuple[str, str, bool], ...], key: str) -> dict[str, Any]:
    record = {key: row[key]}
    for field, column, doc in columns:
        value = row[column]
        record[field] = json.loads(value) if doc else (bool(value) if field == "active" else value)
    return record


def _upsert(conn: Any, *, table: str, key: str, columns: tuple[tuple[str, str, bool], ...], record: dict[str, Any],
            at: str, by: str, object: str) -> dict[str, Any]:
    record_id = record[key]
    row = conn.execute(f"SELECT * FROM {table} WHERE {key} = ?", (record_id,)).fetchone()
    values = tuple(json.dumps(record[field], ensure_ascii=False) if doc else record[field]
                   for field, _column, doc in columns)
    names = [column for _field, column, _doc in columns]
    if row is None:
        conn.execute(f"INSERT INTO {table} ({key}, {', '.join(names)}, created_at, updated_at, deleted_at) "
                     f"VALUES (?, {', '.join('?' for _ in names)}, ?, ?, NULL)", (record_id, *values, at, at))
        _changed(conn, at=at, by=by, object=object, object_id=record_id, action="add", after=record)
        return {"action": "added", "changes": []}
    before = _read(row, columns, key)
    changes = [{"field": field, "before": before[field], "after": record[field]}
               for field, _column, _doc in columns if before[field] != record[field]]
    restored = row["deleted_at"] is not None
    if not changes and not restored:
        return {"action": "unchanged", "changes": []}
    conn.execute(f"UPDATE {table} SET {', '.join(f'{name} = ?' for name in names)}, updated_at = ?, "
                 f"deleted_at = NULL WHERE {key} = ?", (*values, at, record_id))
    action = "restored" if restored else "changed"
    _changed(conn, at=at, by=by, object=object, object_id=record_id, action=action[:-1] if restored else "change",
             before=before, after=record)
    return {"action": action, "changes": changes}


def _live_role_ids(conn: Any) -> set[str]:
    return {row["role_id"] for row in conn.execute("SELECT role_id FROM mcp_roles WHERE deleted_at IS NULL")}


def role_upsert(store: Any, role: dict[str, Any], *, by: str, now: Any = None,
                notice: Notice | None = None) -> dict[str, Any]:
    """Add a role (``role_id, grants, note``), change it, or bring a removed one back. Answers ``{action:
    added|changed|restored|unchanged, changes: [{field, before, after}]}``."""
    shaped, who, at = _shape(role, _ROLE_COLUMNS, "role_id"), _by(by), _text(now)
    store.initialize()
    with store.connect() as conn:
        changed = _upsert(conn, table="mcp_roles", key="role_id", columns=_ROLE_COLUMNS, record=shaped, at=at, by=who,
                          object="role")
        _notify(conn, notice, changed)
    return changed


def role_remove(store: Any, role_id: str, *, by: str, now: Any = None, notice: Notice | None = None) -> None:
    """Take a role away (soft delete) - refused while a user not removed still takes it."""
    who, at = _by(by), _text(now)
    store.initialize()
    with store.connect() as conn:
        row = conn.execute("SELECT * FROM mcp_roles WHERE role_id = ? AND deleted_at IS NULL", (str(role_id),)).fetchone()
        if row is None:
            raise McpUsersRefused("unknown", f"no role {role_id}.")
        takers = sorted(user["user_id"] for user in conn.execute(
            "SELECT user_id, roles_json FROM mcp_users WHERE deleted_at IS NULL").fetchall()
            if str(role_id) in json.loads(user["roles_json"]))
        if takers:
            raise McpUsersRefused("role_in_use", f"role {role_id} is taken by {', '.join(takers)} - take it from them "
                                                 "first.")
        conn.execute("UPDATE mcp_roles SET deleted_at = ?, updated_at = ? WHERE role_id = ?", (at, at, str(role_id)))
        _changed(conn, at=at, by=who, object="role", object_id=role_id, action="remove",
                 before=_read(row, _ROLE_COLUMNS, "role_id"))
        _notify(conn, notice, {"role_id": str(role_id)})


def user_upsert(store: Any, user: dict[str, Any], *, by: str, now: Any = None,
                notice: Notice | None = None) -> dict[str, Any]:
    """Add a user (``user_id, level, roles, grants, allowed_apps, tunnel_key_seconds, active, added_by, note``),
    change it, or bring a removed one back (with no email: a tie is made by :func:`tie_account` or an invite).
    Every role it takes must be a role not removed. Answers as :func:`role_upsert`."""
    shaped, who, at = _shape(user, _USER_COLUMNS, "user_id"), _by(by), _text(now)
    store.initialize()
    with store.connect() as conn:
        unknown = sorted(set(map(str, shaped["roles"])) - _live_role_ids(conn))
        if unknown:
            raise McpUsersRefused("unknown", f"user {shaped['user_id']} takes no role of this node: "
                                             f"{', '.join(unknown)}.")
        changed = _upsert(conn, table="mcp_users", key="user_id", columns=_USER_COLUMNS, record=shaped, at=at, by=who,
                          object="user")
        _notify(conn, notice, changed)
    return changed


def user_upsert_tied(store: Any, user: dict[str, Any], account: str, *, by: str, now: Any = None,
                     notice: Notice | None = None) -> dict[str, Any]:
    """Add or change a user **and** tie it to ``account`` in one transaction - how an admin is written: an admin is
    always tied (nobody becomes admin by an invite), so the record and its tie are one change or none. A user already
    tied to ``account`` keeps that tie; one tied to another email is refused (``already_tied``) - a live tie ends only
    by the untie command or a redeemed invite. Answers ``{action, changes, tie}`` - ``tie`` as :func:`tie_account`
    answers, or ``None`` when the tie held already. Refused (:class:`McpUsersRefused`) as :func:`user_upsert` and
    :func:`tie_account` are; then neither is written."""
    shaped, email, who, at = _shape(user, _USER_COLUMNS, "user_id"), _normal_account(account), _by(by), _text(now)
    if not email:
        raise ValueError("a tie names the email")
    store.initialize()
    try:
        with store.connect() as conn:
            unknown = sorted(set(map(str, shaped["roles"])) - _live_role_ids(conn))
            if unknown:
                raise McpUsersRefused("unknown", f"user {shaped['user_id']} takes no role of this node: "
                                                 f"{', '.join(unknown)}.")
            live = conn.execute("SELECT account FROM mcp_user_accounts WHERE user_id = ? AND unbound_at IS NULL",
                                (shaped["user_id"],)).fetchone()
            if live is not None and live["account"] != email:
                raise McpUsersRefused("already_tied", f"user {shaped['user_id']} is tied to {live['account']} - a live "
                                                      "tie ends only by the untie command or a redeemed invite.")
            changed = _upsert(conn, table="mcp_users", key="user_id", columns=_USER_COLUMNS, record=shaped, at=at,
                              by=who, object="user")
            tie = None if live is not None else _tie(conn, shaped["user_id"], email, at=at, by=who, replace=False)
            _notify(conn, notice, {**changed, "tie": tie})
    except McpUsersRefused:
        raise
    except Exception as exc:
        if _unique_lost(exc):
            raise McpUsersRefused("account_taken", "the email or the user was tied by another change at the same "
                                                   "moment - nothing was written.") from exc
        raise
    return {**changed, "tie": tie}


def user_remove(store: Any, user_id: str, *, by: str, now: Any = None, notice: Notice | None = None) -> dict[str, Any]:
    """Take a user away: soft-deleted, its live tie ended (its live keys ``revoked``), its open invites and its
    live signing keys revoked - for good, so a user brought back later signs with a new pair. Its requests keep pointing at
    it. Answers ``{user_id, account_untied, keys_revoked, invites_revoked, signing_keys_revoked}``."""
    from dbabrain.db.mcp_signing import revoke_keys_of_user

    who, at = _by(by), _text(now)
    store.initialize()
    with store.connect() as conn:
        row = conn.execute("SELECT * FROM mcp_users WHERE user_id = ? AND deleted_at IS NULL", (str(user_id),)).fetchone()
        if row is None:
            raise McpUsersRefused("unknown", f"no user {user_id}.")
        conn.execute("UPDATE mcp_users SET deleted_at = ?, updated_at = ? WHERE user_id = ?", (at, at, str(user_id)))
        _changed(conn, at=at, by=who, object="user", object_id=user_id, action="remove",
                 before=_read(row, _USER_COLUMNS, "user_id"))
        untied = _end_live_tie(conn, str(user_id), at=at, by=who)
        invites = [r["invite_id"] for r in conn.execute(
            "SELECT invite_id FROM mcp_user_invites WHERE user_id = ? AND redeemed_at IS NULL AND revoked_at IS NULL",
            (str(user_id),)).fetchall()]
        for invite_id in invites:
            conn.execute("UPDATE mcp_user_invites SET revoked_at = ?, revoked_by = ? WHERE invite_id = ?",
                         (at, who, invite_id))
            _changed(conn, at=at, by=who, object="invite", object_id=invite_id, action="revoke")
        signing_keys = revoke_keys_of_user(conn, str(user_id), at=at, by=who)
        removed = {"user_id": str(user_id), "account_untied": untied["account"] if untied else None,
                   "keys_revoked": untied["keys_revoked"] if untied else 0, "invites_revoked": len(invites),
                   "signing_keys_revoked": signing_keys}
        _notify(conn, notice, removed)
    return removed


def users_and_roles(store: Any) -> dict[str, Any]:
    """Every role and user not removed, each user with its live ``account`` and ``binding_id`` (``None`` when it is
    tied to no email): what the node checks as a whole and keeps until :func:`users_version` moves."""
    store.initialize()
    with store.connect() as conn:
        roles = [_read(row, _ROLE_COLUMNS, "role_id") for row in conn.execute(
            "SELECT * FROM mcp_roles WHERE deleted_at IS NULL ORDER BY role_id").fetchall()]
        ties = {row["user_id"]: row for row in conn.execute(
            "SELECT user_id, account, binding_id FROM mcp_user_accounts WHERE unbound_at IS NULL").fetchall()}
        users = []
        for row in conn.execute("SELECT * FROM mcp_users WHERE deleted_at IS NULL ORDER BY user_id").fetchall():
            tie = ties.get(row["user_id"])
            users.append({**_read(row, _USER_COLUMNS, "user_id"), "account": tie["account"] if tie else None,
                          "binding_id": tie["binding_id"] if tie else None})
    return {"roles": roles, "users": users}


# --------------------------------------------------------------------------- #
# Ties - a user's email, one at a time
# --------------------------------------------------------------------------- #
def _end_keys_of(conn: Any, binding_id: str, *, why: str, at: str) -> int:
    cursor = conn.execute("UPDATE mcp_user_keys SET ended_at = ?, ended_why = ? "
                          "WHERE binding_id = ? AND ended_at IS NULL", (at, why, binding_id))
    return max(int(cursor.rowcount or 0), 0)


def _end_live_tie(conn: Any, user_id: str, *, at: str, by: str) -> dict[str, Any] | None:
    """End ``user_id``'s live tie and its live keys (``revoked``), recording it; ``None`` when there is none.

    It ends at ``at`` - or at its own ``bound_at`` when the clock reads earlier: the worker's clock is set back about
    a minute every day, and a tie made just before would otherwise refuse to end."""
    tie = conn.execute("SELECT binding_id, account, bound_at FROM mcp_user_accounts WHERE user_id = ? "
                       "AND unbound_at IS NULL", (user_id,)).fetchone()
    if tie is None:
        return None
    end = _text(max(_utc(at), _utc(tie["bound_at"])))
    conn.execute("UPDATE mcp_user_accounts SET unbound_at = ?, unbound_by = ? WHERE binding_id = ? "
                 "AND unbound_at IS NULL", (end, by, tie["binding_id"]))
    revoked = _end_keys_of(conn, tie["binding_id"], why="revoked", at=at)
    _changed(conn, at=at, by=by, object="tie", object_id=tie["binding_id"], action="untie",
             before={"user_id": user_id, "account": tie["account"]})
    return {"user_id": user_id, "account": tie["account"], "binding_id": tie["binding_id"], "keys_revoked": revoked}


def _tie(conn: Any, user_id: str, account: str, *, at: str, by: str, replace: bool) -> dict[str, Any]:
    """Tie ``account`` to ``user_id`` (a user not removed) - refused when the email is tied to another user. The
    user's live tie ends first only when ``replace`` (a redeemed invite); otherwise a user already tied is refused.
    Answers ``{user_id, account, binding_id, previous_account}``."""
    user = conn.execute("SELECT deleted_at FROM mcp_users WHERE user_id = ?", (user_id,)).fetchone()
    if user is None:
        raise McpUsersRefused("unknown", f"no user {user_id}.")
    if user["deleted_at"] is not None:
        raise McpUsersRefused("user_deleted", f"user {user_id} was removed.")
    holder = conn.execute("SELECT user_id FROM mcp_user_accounts WHERE account = ? AND unbound_at IS NULL",
                          (account,)).fetchone()
    if holder is not None and holder["user_id"] != user_id:
        raise McpUsersRefused("account_taken", "this email is tied to another user - untie it there first.")
    if not replace:
        live = conn.execute("SELECT account FROM mcp_user_accounts WHERE user_id = ? AND unbound_at IS NULL",
                            (user_id,)).fetchone()
        if live is not None:
            raise McpUsersRefused("already_tied", f"user {user_id} is tied to {live['account']} - a live tie ends "
                                                  "only by the untie command or a redeemed invite; untie it first.")
    previous = _end_live_tie(conn, user_id, at=at, by=by)
    binding_id = _new_id()
    conn.execute("INSERT INTO mcp_user_accounts (binding_id, user_id, account, bound_at, bound_by) "
                 "VALUES (?, ?, ?, ?, ?)", (binding_id, user_id, account, at, by))
    _changed(conn, at=at, by=by, object="tie", object_id=binding_id, action="tie",
             before={"user_id": user_id, "account": previous["account"]} if previous else None,
             after={"user_id": user_id, "account": account})
    return {"user_id": user_id, "account": account, "binding_id": binding_id,
            "previous_account": previous["account"] if previous else None}


def _unique_lost(exc: Exception) -> bool:
    from dbabrain.db.backend import is_unique_violation

    return is_unique_violation(exc)


def tie_account(store: Any, user_id: str, account: str, *, by: str, now: Any = None,
                notice: Notice | None = None) -> dict[str, Any]:
    """The admin ties an email to a user tied to no email (an admin's own, typically): one live tie per user and
    per email. Answers ``{user_id, account, binding_id, previous_account}`` (``previous_account`` is always ``None``);
    refused (:class:`McpUsersRefused`) for a user removed or unknown, an email tied to another user, or a user already
    tied (``already_tied``) - a live tie ends only by :func:`account_untie` or a redeemed invite."""
    email, who, at = _normal_account(account), _by(by), _text(now)
    if not email:
        raise ValueError("a tie names the email")
    store.initialize()
    try:
        with store.connect() as conn:
            tied = _tie(conn, str(user_id), email, at=at, by=who, replace=False)
            _notify(conn, notice, tied)
            return tied
    except McpUsersRefused:
        raise
    except Exception as exc:
        if _unique_lost(exc):
            raise McpUsersRefused("account_taken", "the email or the user was tied by another change at the same "
                                                   "moment - nothing was written.") from exc
        raise


def account_untie(store: Any, user_id: str, *, by: str, now: Any = None,
                  notice: Notice | None = None) -> dict[str, Any]:
    """End ``user_id``'s live tie by an explicit command (``unbound_by`` = ``by``) and its live tunnel keys
    (``revoked``); answers ``{user_id, account, binding_id, keys_revoked}``. Refused (``not_tied``) when there is
    none. Making, revoking or letting an invite end, or a refused redemption, never ends a tie."""
    who, at = _by(by), _text(now)
    store.initialize()
    with store.connect() as conn:
        untied = _end_live_tie(conn, str(user_id), at=at, by=who)
        if untied is None:
            raise McpUsersRefused("not_tied", f"user {user_id} is tied to no email - nothing to untie.")
        _notify(conn, notice, untied)
    return untied


# --------------------------------------------------------------------------- #
# The apps a tie may call from
# --------------------------------------------------------------------------- #
def _live_tie(conn: Any, user_id: str) -> Any:
    tie = conn.execute("SELECT binding_id, account FROM mcp_user_accounts WHERE user_id = ? AND unbound_at IS NULL",
                       (user_id,)).fetchone()
    if tie is None:
        raise McpUsersRefused("not_tied", f"user {user_id} is tied to no email - its apps are a tie's.")
    return tie


def clients_of(store: Any, user_id: str, *, refused_limit: int = 20) -> dict[str, Any]:
    """The apps ``user_id``'s live tie may call from (``mcp_user_clients``), and the newest frames refused because their
    app was not one of them - where the admin reads the client_id a new connector came with. Refused (``not_tied``)
    for a user tied to no email."""
    store.initialize()
    with store.connect() as conn:
        tie = _live_tie(conn, str(user_id))
        apps = [dict(row) for row in conn.execute(
            "SELECT oauth_client_id, oauth_client_name, allowed_at, allowed_by, revoked_at, revoked_by "
            "FROM mcp_user_clients WHERE binding_id = ? ORDER BY allowed_at, oauth_client_id",
            (tie["binding_id"],)).fetchall()]
        refused = [dict(row) for row in conn.execute(
            "SELECT received_at, oauth_client_id, oauth_client_name, client_ip, verdict_detail "
            "FROM mcp_unknown_account_frames WHERE account = ? AND verdict = ? ORDER BY received_at DESC LIMIT ?",
            (tie["account"], KEY_CLIENT_NOT_ALLOWED, int(refused_limit))).fetchall()]
    return {"user_id": str(user_id), "account": tie["account"], "binding_id": tie["binding_id"], "apps": apps,
            "refused_lately": refused}


def client_allow(store: Any, user_id: str, oauth_client_id: str, *, by: str, now: Any = None,
                 notice: Notice | None = None) -> dict[str, Any]:
    """The admin lists ``oauth_client_id`` as an app ``user_id``'s live tie may call from - or allows again one it
    revoked. Answers ``{user_id, account, binding_id, oauth_client_id, was}`` (``was``: ``new``, ``revoked`` or
    ``allowed`` - nothing written for the last)."""
    client, who, at = str(oauth_client_id or "").strip(), _by(by), _text(now)
    if not client:
        raise McpUsersRefused("invalid", "client-allow names the app's oauth_client_id.")
    store.initialize()
    with store.connect() as conn:
        tie = _live_tie(conn, str(user_id))
        row = conn.execute("SELECT revoked_at FROM mcp_user_clients WHERE binding_id = ? AND oauth_client_id = ?",
                           (tie["binding_id"], client)).fetchone()
        was = "new" if row is None else ("revoked" if row["revoked_at"] is not None else "allowed")
        if was == "new":
            conn.execute("INSERT INTO mcp_user_clients (binding_id, oauth_client_id, allowed_at, allowed_by) "
                         "VALUES (?, ?, ?, ?)", (tie["binding_id"], client, at, who))
        elif was == "revoked":
            conn.execute("UPDATE mcp_user_clients SET allowed_at = ?, allowed_by = ?, revoked_at = NULL, "
                         "revoked_by = NULL WHERE binding_id = ? AND oauth_client_id = ?",
                         (at, who, tie["binding_id"], client))
        answer = {"user_id": str(user_id), "account": tie["account"], "binding_id": tie["binding_id"],
                  "oauth_client_id": client, "was": was}
        if was != "allowed":
            _changed(conn, at=at, by=who, object="tie", object_id=tie["binding_id"], action="client-allow",
                     after={"oauth_client_id": client})
            _notify(conn, notice, answer)
    return answer


def client_revoke(store: Any, user_id: str, oauth_client_id: str, *, by: str, now: Any = None,
                  notice: Notice | None = None) -> dict[str, Any]:
    """The admin takes ``oauth_client_id`` off the apps ``user_id``'s live tie may call from, and ends that app's live
    keys (``revoked``). Answers ``{user_id, account, binding_id, oauth_client_id, keys_revoked}``; refused
    (``unknown``) for an app the tie does not list, or lists revoked already."""
    client, who, at = str(oauth_client_id or "").strip(), _by(by), _text(now)
    store.initialize()
    with store.connect() as conn:
        tie = _live_tie(conn, str(user_id))
        cursor = conn.execute("UPDATE mcp_user_clients SET revoked_at = ?, revoked_by = ? WHERE binding_id = ? "
                              "AND oauth_client_id = ? AND revoked_at IS NULL", (at, who, tie["binding_id"], client))
        if not int(cursor.rowcount or 0):
            raise McpUsersRefused("unknown", f"user {user_id}'s tie lists no live app {client}.")
        ended = conn.execute("UPDATE mcp_user_keys SET ended_at = ?, ended_why = 'revoked' WHERE binding_id = ? "
                             "AND oauth_client_id = ? AND ended_at IS NULL", (at, tie["binding_id"], client))
        answer = {"user_id": str(user_id), "account": tie["account"], "binding_id": tie["binding_id"],
                  "oauth_client_id": client, "keys_revoked": max(int(ended.rowcount or 0), 0)}
        _changed(conn, at=at, by=who, object="tie", object_id=tie["binding_id"], action="client-revoke",
                 before={"oauth_client_id": client})
        _notify(conn, notice, answer)
    return answer


def live_binding(store: Any, user_id: str) -> dict[str, Any] | None:
    """The tie that holds now for ``user_id`` - ``{binding_id, user_id, account, bound_at}`` - or ``None``."""
    store.initialize()
    with store.connect() as conn:
        row = conn.execute("SELECT binding_id, user_id, account, bound_at FROM mcp_user_accounts "
                           "WHERE user_id = ? AND unbound_at IS NULL", (str(user_id),)).fetchone()
    return dict(row) if row is not None else None


def live_tie_of_account(store: Any, account: str) -> dict[str, Any] | None:
    """The user an email is tied to now - ``{user_id, binding_id}`` - or ``None``; the email is normalised here."""
    store.initialize()
    with store.connect() as conn:
        row = conn.execute("SELECT user_id, binding_id FROM mcp_user_accounts WHERE account = ? AND unbound_at IS NULL",
                           (_normal_account(account),)).fetchone()
    return {"user_id": row["user_id"], "binding_id": row["binding_id"]} if row is not None else None


def live_ties(store: Any) -> list[dict[str, Any]]:
    """Every tie that holds now - ``{user_id, account, binding_id, bound_at, bound_by}`` - by user: the accounts the
    node routes."""
    store.initialize()
    with store.connect() as conn:
        rows = conn.execute("SELECT user_id, account, binding_id, bound_at, bound_by FROM mcp_user_accounts "
                            "WHERE unbound_at IS NULL ORDER BY user_id").fetchall()
    return [dict(row) for row in rows]


# --------------------------------------------------------------------------- #
# Invites - an email tied by the person who has it
# --------------------------------------------------------------------------- #
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _token_hash(token_sha256: Any) -> str:
    text = str(token_sha256 or "").strip().lower()
    if not _SHA256.match(text):
        raise ValueError("an invite is kept by its token's SHA-256 (64 hex characters) - never the token itself")
    return text


def invite_created(store: Any, *, user_id: str, token_sha256: str, created_by: str, expires_at: Any,
                   expected_account: str | None = None, now: Any = None, notice: Notice | None = None) -> str:
    """Record an invite for ``user_id`` (a user not removed); answers its ``invite_id``. Only the token's SHA-256 is
    kept: whoever reads the store cannot redeem an invite. The user's live tie is not touched. ``expected_account``:
    the one email that may redeem it; ``None`` - the first person who opens it."""
    token, who = _token_hash(token_sha256), _by(created_by)
    expected = None if expected_account is None else _normal_account(expected_account)
    if expected == "":
        raise ValueError("an invite made for one email states that email")
    created, ends = _utc(now), _utc(expires_at)
    if ends <= created:
        raise ValueError("an invite ends after it is made")
    at = _text(created)
    store.initialize()
    invite_id = _new_id()
    with store.connect() as conn:
        user = conn.execute("SELECT deleted_at FROM mcp_users WHERE user_id = ?", (str(user_id),)).fetchone()
        if user is None or user["deleted_at"] is not None:
            raise McpInviteRefused("user_deleted" if user is not None else "unknown",
                                   f"no invite for user {user_id}: it is not a user of this node.")
        conn.execute("INSERT INTO mcp_user_invites (invite_id, user_id, token_sha256, created_by, created_at, "
                     "expires_at, expected_account) VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (invite_id, str(user_id), token, who, at, _text(ends), expected))
        _changed(conn, at=at, by=who, object="invite", object_id=invite_id, action="create",
                 after={"user_id": str(user_id), "expires_at": _text(ends), "expected_account": expected})
        _notify(conn, notice, {"invite_id": invite_id, "user_id": str(user_id), "expires_at": _text(ends)})
    return invite_id


def _tie_as_it_is(conn: Any, user_id: str, account: str) -> dict[str, Any]:
    """The user's live tie when it is to ``account`` - an admin's invite confirms a tie and never makes one."""
    live = conn.execute("SELECT binding_id, account FROM mcp_user_accounts WHERE user_id = ? AND unbound_at IS NULL",
                        (user_id,)).fetchone()
    if live is None or live["account"] != account:
        raise McpUsersRefused("other_account", "it opens only for the email this admin is tied to.")
    return {"user_id": user_id, "account": account, "binding_id": live["binding_id"], "previous_account": None}


def _redeemed_before(conn: Any, invite: Any, email: str, *, moment: datetime) -> dict[str, Any]:
    """The yes of an invite redeemed already, said again to the person who redeemed it - or :class:`McpInviteRefused`.

    The yes can be lost: the node ties the email, the link to dbabrain.dev closes, and no route is made. Until 2.9 the
    person's second try was then refused as a used invite, and the admin had to make another. It is said to that email
    alone and only while what it said still holds: within the invite's term, the very tie it made (or, an admin's,
    confirmed) live, its user there and switched on. Nothing is written: nothing changes."""
    invite_id = invite["invite_id"]
    if invite["redeemed_account"] != email:
        raise McpInviteRefused("redeemed", f"invite {invite_id} was redeemed already - an invite ties once.")
    if moment >= _utc(invite["expires_at"]):
        raise McpInviteRefused("expired", f"invite {invite_id} ended at {invite['expires_at']}.")
    held = conn.execute("SELECT a.unbound_at, u.active, u.deleted_at FROM mcp_user_accounts a "
                        "JOIN mcp_users u ON u.user_id = a.user_id WHERE a.binding_id = ?",
                        (invite["binding_id"],)).fetchone()
    if held["unbound_at"] is not None or held["deleted_at"] is not None:
        raise McpInviteRefused("redeemed", f"invite {invite_id} was redeemed already, and the tie it made has ended - "
                                           "ask for a new one.")
    if not held["active"]:
        raise McpInviteRefused("user_off", f"invite {invite_id} was redeemed already, and its user is switched off.")
    return {"user_id": invite["user_id"], "account": email, "binding_id": invite["binding_id"], "previous_account": None}


def invite_redeem(store: Any, *, token_sha256: str, account: str, now: Any = None,
                  notice: Notice | None = None, keep_tie: bool = False) -> dict[str, Any]:
    """Tie the email a person signed in with to the user of the invite whose token they hold - once.

    Redeemed again by the same email it answers the same and writes nothing (:func:`_redeemed_before`): the person may
    not have heard the first yes. Refused (:class:`McpInviteRefused`, nothing written, the live tie as it was) when no
    invite has that token, it has ended, it was revoked or redeemed by another email, it was made for another email
    (``other_email``: it stays open for that one), its user is removed, or the email is tied to another user. Otherwise the
    user's tie before it (and its live keys, ``revoked``) ends and the new one is made, both by ``invite <id>``.
    ``keep_tie`` (an admin's invite): refused unless the email is the one the user is tied to already, and that tie
    and its keys stay as they are - the invite is marked redeemed and nothing else changes.
    Answers ``{invite_id, user_id, binding_id, account, previous_account}``."""
    token, email, moment = _token_hash(token_sha256), _normal_account(account), _utc(now)
    if not email:
        raise ValueError("an invite is redeemed with the email the person signed in with")
    store.initialize()
    at = _text(moment)
    try:
        with store.connect() as conn:
            invite = conn.execute("SELECT * FROM mcp_user_invites WHERE token_sha256 = ?", (token,)).fetchone()
            if invite is None:
                raise McpInviteRefused("unknown", "no invite has this token.")
            invite_id, user_id = invite["invite_id"], invite["user_id"]
            if invite["revoked_at"] is not None:
                raise McpInviteRefused("revoked", f"invite {invite_id} was revoked.")
            if invite["redeemed_at"] is not None:
                return {"invite_id": invite_id, **_redeemed_before(conn, invite, email, moment=moment)}
            if moment >= _utc(invite["expires_at"]):
                raise McpInviteRefused("expired", f"invite {invite_id} ended at {invite['expires_at']}.")
            if invite["expected_account"] is not None and invite["expected_account"] != email:
                # Never which email: whoever holds the link is not told whom it was made for.
                raise McpInviteRefused("other_email", "this invite was made for another email than the one you signed "
                                                      "in with - it is still open for that one.")
            try:
                tied = (_tie_as_it_is(conn, user_id, email) if keep_tie
                        else _tie(conn, user_id, email, at=at, by=f"invite {invite_id}", replace=True))
            except McpInviteRefused:
                raise
            except McpUsersRefused as exc:
                raise McpInviteRefused(exc.reason, f"invite {invite_id}: {exc}") from exc
            cursor = conn.execute("UPDATE mcp_user_invites SET redeemed_at = ?, redeemed_account = ?, binding_id = ? "
                                  "WHERE invite_id = ? AND redeemed_at IS NULL AND revoked_at IS NULL",
                                  (at, email, tied["binding_id"], invite_id))
            if int(cursor.rowcount or 0) != 1:
                raise McpInviteRefused("redeemed", f"invite {invite_id} was redeemed or revoked at the same moment.")
            _changed(conn, at=at, by=f"invite {invite_id}", object="invite", object_id=invite_id, action="redeem",
                     after={"user_id": user_id, "account": email, "binding_id": tied["binding_id"]})
            _notify(conn, notice, {"invite_id": invite_id, **tied})
    except McpUsersRefused:
        raise
    except Exception as exc:
        if _unique_lost(exc):
            # Another redemption tied this user or this email between the reads above and the write.
            raise McpInviteRefused("account_taken", "the email or the user was tied by another invite at the same "
                                                    "moment - nothing was written.") from exc
        raise
    return {"invite_id": invite_id, **tied}


def invite_revoke(store: Any, invite_id: str, *, by: str, now: Any = None, notice: Notice | None = None) -> None:
    """End an invite nobody redeemed yet. A redeemed one is refused: the tie it made ends only by another invite of
    that user, :func:`account_untie` or the user's removal - never by the invite."""
    who, at = _by(by), _text(now)
    store.initialize()
    with store.connect() as conn:
        invite = conn.execute("SELECT redeemed_at, revoked_at FROM mcp_user_invites WHERE invite_id = ?",
                              (str(invite_id),)).fetchone()
        if invite is None:
            raise McpInviteRefused("unknown", f"no invite {invite_id}.")
        if invite["redeemed_at"] is not None:
            raise McpInviteRefused("redeemed", f"invite {invite_id} was redeemed - it cannot be revoked.")
        if invite["revoked_at"] is not None:
            raise McpInviteRefused("revoked", f"invite {invite_id} was revoked already.")
        conn.execute("UPDATE mcp_user_invites SET revoked_at = ?, revoked_by = ? WHERE invite_id = ? "
                     "AND redeemed_at IS NULL AND revoked_at IS NULL", (at, who, str(invite_id)))
        _changed(conn, at=at, by=who, object="invite", object_id=invite_id, action="revoke")
        _notify(conn, notice, {"invite_id": str(invite_id)})


def open_invites(store: Any) -> list[dict[str, Any]]:
    """The invites nobody redeemed or revoked - ``{invite_id, user_id, token_sha256, expires_at}`` - whether or not
    their moment has passed (the caller holds the clock). What a node states to dbabrain.dev, by the token's SHA-256."""
    store.initialize()
    with store.connect() as conn:
        rows = conn.execute("SELECT invite_id, user_id, token_sha256, expires_at FROM mcp_user_invites "
                            "WHERE redeemed_at IS NULL AND revoked_at IS NULL ORDER BY created_at").fetchall()
    return [dict(row) for row in rows]


def taken_invites(store: Any) -> list[dict[str, Any]]:
    """The redeemed invites whose yes would be said again (:func:`_redeemed_before`) - ``{invite_id, user_id, token_sha256,
    expires_at}``, whether or not their moment has passed (the caller holds the clock). What a node does not withdraw at
    dbabrain.dev, though it is no longer open here."""
    store.initialize()
    with store.connect() as conn:
        rows = conn.execute("SELECT i.invite_id, i.user_id, i.token_sha256, i.expires_at FROM mcp_user_invites i "
                            "JOIN mcp_user_accounts a ON a.binding_id = i.binding_id "
                            "JOIN mcp_users u ON u.user_id = i.user_id WHERE i.redeemed_at IS NOT NULL "
                            "AND a.unbound_at IS NULL AND u.deleted_at IS NULL AND u.active = TRUE "
                            "ORDER BY i.created_at").fetchall()
    return [dict(row) for row in rows]


def invite_by_token(store: Any, token_sha256: str) -> dict[str, Any] | None:
    """The invite holding a token - ``{invite_id, user_id, expires_at, redeemed_at, revoked_at}`` - or ``None``; read
    by the token's SHA-256, never the token."""
    store.initialize()
    with store.connect() as conn:
        row = conn.execute("SELECT invite_id, user_id, expires_at, redeemed_at, revoked_at FROM mcp_user_invites "
                           "WHERE token_sha256 = ?", (str(token_sha256 or "").strip().lower(),)).fetchone()
    return dict(row) if row is not None else None


def invites_listed(store: Any, *, limit: int = 200, now: Any = None) -> list[dict[str, Any]]:
    """Every invite, newest first, each with its ``state`` - ``open``, ``redeemed``, ``revoked`` or ``expired`` at
    ``now`` - and never its token's hash: a listing is read by people."""
    moment = _utc(now)
    store.initialize()
    with store.connect() as conn:
        rows = [dict(row) for row in conn.execute(
            "SELECT invite_id, user_id, expected_account, created_by, created_at, expires_at, redeemed_at, redeemed_account, revoked_at, "
            "revoked_by FROM mcp_user_invites ORDER BY created_at DESC LIMIT ?", (max(1, int(limit)),)).fetchall()]
    for row in rows:
        row["state"] = ("redeemed" if row["redeemed_at"] is not None else "revoked" if row["revoked_at"] is not None
                        else "expired" if _utc(row["expires_at"]) <= moment else "open")
    return rows



# --------------------------------------------------------------------------- #
# Tunnel keys
# --------------------------------------------------------------------------- #
def key_seen(store: Any, *, user_id: str, account: str, key_id: str, oauth_client_id: str, issued_at: Any,
             expires_at: Any, lifetime_seconds: int, clock_slack_seconds: int, now: Any = None,
             oauth_client_name: str | None = None) -> str:
    """The verdict on the tunnel key a frame came with, the key recorded at its first sight.

    ``lifetime_seconds`` is the user's ``tunnel_key_seconds``. Answers :data:`KEY_OK`, :data:`KEY_EXPIRED` (now past
    the key's stated end or past issue + the lifetime - the stricter of the one it was first seen with and the one
    given now), :data:`KEY_ENDED` (rotated or revoked), :data:`KEY_TOO_LONG` (its stated end lies beyond issue + the
    lifetime: a Worker set longer does not lengthen a key on the node), :data:`KEY_BEFORE_TIE` (issued before
    the tie it would open, by more than ``clock_slack_seconds`` - the node's ``pass_clock_slack_seconds``, how far its
    clock may be from dbabrain.dev's, which issued the key), :data:`KEY_UNKNOWN` (the key is another
    user's or another app's, or the user has no tie to ``account``) or :data:`KEY_CLIENT_NOT_ALLOWED` (the app is not
    one the tie lists in ``mcp_user_clients``, or the admin revoked it - the first app a tie's keys come from is listed
    by the node; ``oauth_client_name`` is kept beside it, to be read). A new live key ends the one before it of the
    same tie and app as ``rotated``; an older key first seen after a newer one is recorded ended. Every key the
    answer names is in ``mcp_user_keys``, except a ``refused_key_unknown`` one, so a request can name it.
    """
    if isinstance(lifetime_seconds, bool) or not isinstance(lifetime_seconds, int) or lifetime_seconds < 1:
        raise ValueError(f"lifetime_seconds is a whole number of 1 or more, not {lifetime_seconds!r}")
    if isinstance(clock_slack_seconds, bool) or not isinstance(clock_slack_seconds, int) or clock_slack_seconds < 0:
        raise ValueError(f"clock_slack_seconds is a whole number of 0 or more, not {clock_slack_seconds!r}")
    key_id, client = str(key_id or "").strip(), str(oauth_client_id or "").strip()
    if not key_id or not client:
        raise ValueError("a key is seen with its key_id and the app (oauth_client_id) it was issued to")
    issued, ends, moment = _utc(issued_at), _utc(expires_at), _utc(now)
    store.initialize()
    for attempt in (1, 2):
        try:
            with store.connect() as conn:
                return _key_seen(conn, user_id=str(user_id), account=str(account or "").strip().lower(),
                                 key_id=key_id, client=client, issued=issued, ends=ends, moment=moment,
                                 lifetime=lifetime_seconds, slack=clock_slack_seconds,
                                 client_name=oauth_client_name)
        except Exception as exc:
            from dbabrain.db.backend import is_unique_violation

            # Two frames with one new key at once: the second insert loses the race and reads the first one's row.
            if attempt == 1 and is_unique_violation(exc):
                continue
            raise
    raise AssertionError("unreachable")


def _client_allowed(conn: Any, binding_id: str, client: str, *, client_name: str | None, at: str) -> bool:
    """Whether ``client`` is an app the tie ``binding_id`` may call from - listing the tie's first app when it lists
    none yet: the apps of the keys it already has (a tie older than that list), else ``client`` itself."""
    rows = conn.execute("SELECT oauth_client_id, revoked_at FROM mcp_user_clients WHERE binding_id = ?",
                        (binding_id,)).fetchall()
    if not rows:
        earlier = sorted({row["oauth_client_id"] for row in conn.execute(
            "SELECT oauth_client_id FROM mcp_user_keys WHERE binding_id = ?", (binding_id,)).fetchall()})
        firsts, by = (earlier, EARLIER_KEYS_BY) if earlier else ([client], FIRST_APP_BY)
        for first in firsts:
            name = client_name if first == client else None
            conn.execute("INSERT INTO mcp_user_clients (binding_id, oauth_client_id, oauth_client_name, allowed_at, "
                         "allowed_by) VALUES (?, ?, ?, ?, ?)", (binding_id, first, name, at, by))
            _changed(conn, at=at, by=by, object="tie", object_id=binding_id, action="client-allow",
                     after={"oauth_client_id": first, "oauth_client_name": name})
        rows = conn.execute("SELECT oauth_client_id, revoked_at FROM mcp_user_clients WHERE binding_id = ?",
                            (binding_id,)).fetchall()
    held = next((row for row in rows if row["oauth_client_id"] == client), None)
    return held is not None and held["revoked_at"] is None


def _key_seen(conn: Any, *, user_id: str, account: str, key_id: str, client: str, issued: datetime,
              ends: datetime, moment: datetime, lifetime: int, slack: int, client_name: str | None = None) -> str:
    at = _text(moment)
    tie = conn.execute("SELECT binding_id, account, bound_at FROM mcp_user_accounts WHERE user_id = ? "
                       "AND unbound_at IS NULL", (user_id,)).fetchone()
    row = conn.execute("SELECT * FROM mcp_user_keys WHERE key_id = ?", (key_id,)).fetchone()
    if tie is None or tie["account"] != account:
        return KEY_UNKNOWN
    if row is not None and (row["binding_id"] != tie["binding_id"] or row["oauth_client_id"] != client):
        return KEY_UNKNOWN
    if not _client_allowed(conn, tie["binding_id"], client, client_name=client_name, at=at):
        return KEY_CLIENT_NOT_ALLOWED
    if row is not None:
        if row["ended_why"] == "too_long":
            return KEY_TOO_LONG
        if row["ended_why"] == "before_tie":
            return KEY_BEFORE_TIE
        if row["ended_at"] is not None:
            return KEY_EXPIRED if row["ended_why"] == "expired" else KEY_ENDED
        first_issued = _utc(row["issued_at"])
        end = min(_utc(row["expires_at"]), first_issued + timedelta(seconds=min(int(row["lifetime_seconds"]), lifetime)))
        if moment >= end:
            conn.execute("UPDATE mcp_user_keys SET ended_at = ?, ended_why = 'expired' WHERE key_id = ? "
                         "AND ended_at IS NULL", (at, key_id))
            return KEY_EXPIRED
        return KEY_OK
    insert = ("INSERT INTO mcp_user_keys (key_id, binding_id, oauth_client_id, issued_at, lifetime_seconds, expires_at, "
              "first_seen_at, ended_at, ended_why) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)")
    base = (key_id, tie["binding_id"], client, _text(issued), lifetime, _text(ends), at)
    if ends > issued + timedelta(seconds=lifetime):
        conn.execute(insert, (*base, at, "too_long"))
        return KEY_TOO_LONG
    if moment >= ends:
        conn.execute(insert, (*base, at, "expired"))
        return KEY_EXPIRED
    if issued < _utc(tie["bound_at"]) - timedelta(seconds=slack):
        # Issued before this tie was made: untying ends only the keys the node has seen, so one it had not
        # seen yet would come alive when the same email is tied again - to this user or to another. Only at its first
        # sight: a key already live is never ended by this rule, so an upgrade ends none.
        conn.execute(insert, (*base, at, "before_tie"))
        return KEY_BEFORE_TIE
    live = conn.execute("SELECT key_id, issued_at FROM mcp_user_keys WHERE binding_id = ? AND oauth_client_id = ? "
                        "AND ended_at IS NULL", (tie["binding_id"], client)).fetchone()
    if live is not None and _utc(live["issued_at"]) > issued:
        # A newer key of this app is live: this one was rotated before the node ever saw it.
        conn.execute(insert, (*base, at, "rotated"))
        return KEY_ENDED
    if live is not None:
        conn.execute("UPDATE mcp_user_keys SET ended_at = ?, ended_why = 'rotated' WHERE key_id = ?",
                     (at, live["key_id"]))
    conn.execute(insert, (*base, None, None))
    return KEY_OK


# --------------------------------------------------------------------------- #
# Requests
# --------------------------------------------------------------------------- #
def request_received(store: Any, *, user_id: str, account: str, via: str, security_level: str, tool_sent: str,
                     request_json: Any, received_at: Any = None, pass_issued_at: Any = None,
                     frame_id: str | None = None, relay_request_id: str | None = None,
                     oauth_client_id: str | None = None,
                     oauth_client_name: str | None = None, client_ip: str | None = None,
                     client_country: str | None = None, client_user_agent: str | None = None,
                     key_id: str | None = None, tool: str | None = None, operation: str | None = None,
                     command: str | None = None, server_ids: Iterable[str] = (),
                     host_name: str | None = None) -> str:
    """Write a request **before** its verdict (status ``received``, verdict ``pending``); answers its new
    ``request_id`` (a random uuid, never reused).

    The tie is the one that holds now for ``user_id`` (``binding_id``): a later untie or re-tie never moves this row.
    A relayed request (``via = 'relay'``) names the account its pass named - it must be the tie's, after
    normalisation - and its tunnel key (``key_id``, recorded by :func:`key_seen` first). ``frame_id`` and
    ``relay_request_id`` are the frame's id and dbabrain.dev's request id (``DBB_REQUESTS.request_id``) as the verified
    pass names them - both ids of the call, kept on both sides (oracle/0005); a local call has neither (NULL). A call of the
    AI assistant's is ``local`` with ``oauth_client_name`` its app and ``oauth_client_id`` who asked; one over
    stdio has neither. ``request_json`` is the
    request as received after the node's redactor; a value of a secret-shaped field is stored :data:`REDACTED`.
    ``tool`` / ``operation`` / ``command`` are as resolved, ``None`` when the name sent resolves to nothing.

    Raises :class:`McpRequestNotStored` when the row cannot be written, for any reason: the caller refuses the call.
    """
    try:
        store.initialize()
        request_id = _new_id()
        stored_request = _json_text(_masked(command or tool or tool_sent, request_json))
        with store.connect() as conn:
            tie = conn.execute("SELECT binding_id, account FROM mcp_user_accounts WHERE user_id = ? "
                               "AND unbound_at IS NULL", (str(user_id),)).fetchone()
            if tie is None:
                raise McpRequestNotStored(f"user {user_id} has no live tie to an email - no request can be stored "
                                          "under it.")
            if via == "relay" and str(account or "").strip().lower() != tie["account"]:
                raise McpRequestNotStored(f"the pass names an account that is not the one user {user_id} is tied to.")
            conn.execute(
                "INSERT INTO mcp_requests (request_id, user_id, account, binding_id, host_name, received_at, "
                "pass_issued_at, frame_id, relay_request_id, oauth_client_id, oauth_client_name, client_ip, "
                "client_country, client_user_agent, via, security_level, key_id, tool_sent, tool, operation, command, "
                "server_ids, request_json, verdict, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
                "?, ?, ?, ?, ?, ?, ?, ?)",
                (request_id, str(user_id), str(account or ""), tie["binding_id"], _host(host_name),
                 _text(received_at), _optional_text(pass_issued_at), _clip(frame_id), _clip(relay_request_id),
                 _clip(oauth_client_id),
                 _clip(oauth_client_name), _clip(client_ip), _clip(client_country), _clip(client_user_agent),
                 str(via), str(security_level), _clip(key_id), str(tool_sent), _clip(tool), _clip(operation),
                 _clip(command), json.dumps([str(item) for item in server_ids]), stored_request, PENDING,
                 "received"))
        return request_id
    except McpRequestNotStored:
        raise
    except Exception as exc:  # noqa: BLE001 - whatever stops the write, the call does not run
        raise McpRequestNotStored(f"the MCP request could not be stored ({type(exc).__name__}: {exc}) - it is "
                                  "refused: every MCP request is stored before it runs.") from exc


def frame_recorded(store: Any, frame_id: str) -> bool:
    """Whether a call that came in frame ``frame_id`` has its row: the frame was answered once already - by this process, the
    one before it, or the other node on this store. Raises when the store cannot be read."""
    store.initialize()
    with store.connect() as conn:
        return conn.execute("SELECT 1 FROM mcp_requests WHERE frame_id = ? LIMIT 1", (str(frame_id),)).fetchone() is not None


def _update_one(store: Any, request_id: str, sql: str, params: tuple[Any, ...], *, what: str) -> None:
    try:
        store.initialize()
        with store.connect() as conn:
            cursor = conn.execute(sql, params)
            if int(cursor.rowcount or 0) != 1:
                raise McpRequestNotStored(f"request {request_id} is not one that can be {what} now.")
    except McpRequestNotStored:
        raise
    except Exception as exc:  # noqa: BLE001 - see request_received
        raise McpRequestNotStored(f"request {request_id} could not be {what} ({type(exc).__name__}: {exc}).") from exc


def request_verdict(store: Any, request_id: str, *, verdict: str, detail: str | None = None) -> None:
    """Give a ``received`` request its verdict, once: ``allowed`` (it stays ``received`` until it runs) or a
    ``refused_*`` word, which ends the row ``refused`` - never started, no result. Raises
    :class:`McpRequestNotStored` when it cannot be written: an allowed call that is not recorded as such does not run."""
    verdict = str(verdict or "")
    if verdict != ALLOWED and not verdict.startswith("refused_"):
        raise ValueError(f"a verdict is {ALLOWED!r} or refused_<rule>, not {verdict!r}")
    status = "received" if verdict == ALLOWED else "refused"
    _update_one(store, request_id,
                "UPDATE mcp_requests SET verdict = ?, verdict_detail = ?, status = ? "
                "WHERE request_id = ? AND verdict = ? AND status = 'received'",
                (verdict, _clip(detail), status, str(request_id), PENDING), what="given a verdict")


def request_running(store: Any, request_id: str, *, now: Any = None) -> None:
    """An allowed request starts: ``running``, ``started_at``."""
    _update_one(store, request_id,
                "UPDATE mcp_requests SET status = 'running', started_at = ? "
                "WHERE request_id = ? AND verdict = ? AND status = 'received'",
                (_text(now), str(request_id), ALLOWED), what="started")


def request_finished(store: Any, request_id: str, *, status: str, result_json: Any, error_text: str | None = None,
                     job_run_id: int | None = None, now: Any = None) -> None:
    """A request that ran ends ``done`` or ``failed`` with the whole answer the caller was sent (as sent: redacted
    and capped), its length, ``finished_at`` and ``duration_ms`` from ``started_at``."""
    if status not in ("done", "failed"):
        raise ValueError(f"a request that ran ends done or failed, not {status!r}")
    finished = _utc(now)
    result = None if result_json is None else _json_text(result_json)
    try:
        store.initialize()
        with store.connect() as conn:
            row = conn.execute("SELECT started_at FROM mcp_requests WHERE request_id = ?", (str(request_id),)).fetchone()
        started = _utc(row["started_at"]) if row is not None and row["started_at"] else None
    except Exception as exc:  # noqa: BLE001 - see request_received
        raise McpRequestNotStored(f"request {request_id} could not be read ({type(exc).__name__}: {exc}).") from exc
    duration = None if started is None else max(int((finished - started).total_seconds() * 1000), 0)
    _update_one(store, request_id,
                "UPDATE mcp_requests SET status = ?, finished_at = ?, duration_ms = ?, result_json = ?, "
                "result_chars = ?, error_text = ?, job_run_id = ? "
                "WHERE request_id = ? AND verdict = ? AND status = 'running'",
                (status, _text(finished), duration, result, None if result is None else len(result),
                 None if error_text is None else str(error_text), job_run_id, str(request_id), ALLOWED),
                what="finished")


def unknown_account_frame(store: Any, *, account: str, request_json: Any, verdict: str, received_at: Any = None,
                          frame_id: str | None = None, relay_request_id: str | None = None,
                          pass_issued_at: Any = None, oauth_client_id: str | None = None,
                          oauth_client_name: str | None = None, client_ip: str | None = None,
                          client_country: str | None = None, client_user_agent: str | None = None,
                          detail: str | None = None, command: str | None = None,
                          host_name: str | None = None) -> str:
    """Record a frame whose email is no user's (refused before a request exists); answers its ``frame_key``.
    Raises :class:`McpRequestNotStored` when it cannot be written."""
    verdict = str(verdict or "")
    if not verdict.startswith("refused_"):
        raise ValueError(f"a frame of no user is refused, its verdict refused_<rule>, not {verdict!r}")
    try:
        store.initialize()
        frame_key = _new_id()
        with store.connect() as conn:
            conn.execute(
                "INSERT INTO mcp_unknown_account_frames (frame_key, account, host_name, received_at, pass_issued_at, "
                "frame_id, relay_request_id, oauth_client_id, oauth_client_name, client_ip, client_country, "
                "client_user_agent, request_json, verdict, verdict_detail) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
                "?, ?, ?)",
                (frame_key, str(account or ""), _host(host_name), _text(received_at), _optional_text(pass_issued_at),
                 _clip(frame_id), _clip(relay_request_id), _clip(oauth_client_id), _clip(oauth_client_name), _clip(client_ip),
                 _clip(client_country), _clip(client_user_agent), _json_text(_masked(command or "", request_json)),
                 verdict, _clip(detail)))
        return frame_key
    except Exception as exc:  # noqa: BLE001 - see request_received
        raise McpRequestNotStored(f"a frame of an unknown account could not be stored ({type(exc).__name__}: "
                                  f"{exc}).") from exc

def requests_of(store: Any, *, user_id: str | None = None, day: str | None = None,
                limit: int = 100) -> list[dict[str, Any]]:
    """The stored requests, newest first - of one user and one UTC day (``YYYY-MM-DD``) when named. The request and
    the answer are counted (``result_chars``), not returned: ``read-store`` reads them whole. ``server_ids`` as a
    list."""
    where, params = [], []
    if user_id:
        where.append("user_id = ?")
        params.append(str(user_id))
    if day:
        start = datetime.strptime(str(day), "%Y-%m-%d").replace(tzinfo=timezone.utc)
        where.append("received_at >= ? AND received_at < ?")
        params += [_text(start), _text(start + timedelta(days=1))]
    sql = ("SELECT request_id, user_id, account, received_at, via, security_level, oauth_client_name, client_ip, "
           "client_country, key_id, tool_sent, tool, operation, command, server_ids, verdict, verdict_detail, status, "
           "started_at, finished_at, duration_ms, result_chars, error_text, job_run_id FROM mcp_requests"
           + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY received_at DESC LIMIT ?")
    store.initialize()
    with store.connect() as conn:
        rows = [dict(row) for row in conn.execute(sql, (*params, max(1, int(limit)))).fetchall()]
    for row in rows:
        if isinstance(row["server_ids"], str):
            try:
                row["server_ids"] = json.loads(row["server_ids"])
            except ValueError:
                pass
    return rows



def close_interrupted(store: Any, *, host_name: str | None = None, now: Any = None) -> int:
    """Close every request this host left ``received`` or ``running`` - a crash or a restart cut it - as
    ``interrupted``; answers how many. Only this host's: the master and the worker share one store, and a node
    starting must not close a call the other is running."""
    store.initialize()
    with store.connect() as conn:
        cursor = conn.execute("UPDATE mcp_requests SET status = 'interrupted', finished_at = ? "
                              "WHERE host_name = ? AND status IN ('received', 'running')", (_text(now), _host(host_name)))
        return max(int(cursor.rowcount or 0), 0)


def close_stale(store: Any, *, client_name: str, received_before: Any, now: Any = None) -> int:
    """Close the calls one app of the node itself (``via = 'local'``, ``oauth_client_name``) left ``received`` or
    ``running`` since before ``received_before`` - the run that made them ended in between - as ``interrupted``; answers
    how many. By age and not by host: the AI assistant's job runs beside a live server, and in another
    container after a deploy."""
    store.initialize()
    with store.connect() as conn:
        cursor = conn.execute("UPDATE mcp_requests SET status = 'interrupted', finished_at = ? WHERE via = 'local' "
                              "AND oauth_client_name = ? AND received_at < ? AND status IN ('received', 'running')",
                              (_text(now), str(client_name), _text(received_before)))
        return max(int(cursor.rowcount or 0), 0)


__all__ = ["ALLOWED", "KEY_BEFORE_TIE", "KEY_ENDED", "KEY_EXPIRED", "KEY_OK", "KEY_TOO_LONG", "KEY_UNKNOWN", "PENDING", "REDACTED",
           "STATUSES", "McpInviteRefused", "McpRequestNotStored", "McpUsersRefused", "account_untie",
           "close_interrupted", "close_stale", "invite_by_token", "invite_created", "invite_redeem", "invite_revoke", "invites_listed",
           "frame_recorded", "key_seen", "live_binding",
           "live_tie_of_account", "live_ties", "open_invites", "request_finished", "request_received", "request_running",
           "request_verdict", "requests_of", "role_remove", "role_upsert", "tie_account", "unknown_account_frame", "user_changes",
           "user_remove", "user_upsert", "user_upsert_tied", "users_and_roles", "users_version"]
