"""The public keys people sign their changing MCP calls with, and the nonce each signed call spends (2.7.0.31).

The operator, 2026-12-14 (translated): *a private + public pair is made; the node keeps the public key, the AI's side
the private one; a call gets an increasing nonce and is signed; a nonce below the stored one is refused, like a
blockchain*. ``lib.signed_intent`` reads a signed call and holds its signature; this module answers what only the store
knows: whose key that is, whether it still runs anything, whether it may run this tool, and whether its nonce is new.
The contract is ``audits/plan_mcp_signed_calls_and_users.md`` section 7; the tables are ``mcp_signing_keys`` and
``mcp_request_signatures`` of ``store_schema.MCP_SCHEMA_SQL`` (store schema 14).

* :func:`signing_key_add`, :func:`signing_key_rotate`, :func:`signing_key_revoke`, :func:`signing_keys_listed` - the
  admin's, at the node only (``dbabrain mcp signing-key-*``): a key dbabrain.dev could hand over would be its own. Each
  change is one transaction with its ``mcp_user_changes`` row and its Telegram notice, as in ``db.mcp_requests``.
* :func:`take_nonce` - the server's, once per signed call and before it runs. A nonce taken is never given back, so a
  crash between here and the run loses the call and never runs it twice.
* :func:`revoke_keys_of_user` - ``mcp_requests.user_remove``'s, in the transaction that removes the user.

**No row is ever deleted** (the operator, 2026-12-22, translated: *these tables are never deleted from, only updated - a
key expired or rotated: update its status and insert the new key*). An ended key keeps its row and never goes live again:
every UPDATE here that ends a key or spends a nonce carries ``status = 'live'``. And a public key this node ever held is
never taken again, because added anew it would start at nonce 0 and every call it once signed would pass. A key is the
user's, not the email's: an untie or a new tie leaves it.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from dbabrain.db.mcp_requests import (McpUsersRefused, Notice, _by, _changed, _new_id, _notify, _text, _unique_lost,
                                      _utc)
from dbabrain.lib import signed_intent

#: A key that runs whatever its user may run - NEAR's word for it.
FULL_ACCESS = "full_access"
#: The other permission: ``{"function_call": {"method_names": [tool, ...]}}`` - only the tools it names.
FUNCTION_CALL = "function_call"
#: What a key is (the CHECK on ``mcp_signing_keys.status`` holds the same words): one that runs calls, or how it ended.
LIVE, EXPIRED, ROTATED, REVOKED = STATUSES = ("live", "expired", "rotated", "revoked")
#: Who ended a key that ran out: nobody asked for it, a call or a rotation met it.
EXPIRED_BY = "node: its expires_at passed"
_ADDED_AT_ONCE = "this public key was added by another change at the same moment - nothing was written."

#: The verdict and the sentence of a call signed with an ended key, by the key's status.
_ENDED_CALL = {EXPIRED: (signed_intent.KEY_EXPIRED, "the key it is signed with has expired"),
               ROTATED: (signed_intent.KEY_ROTATED, "the key it is signed with was rotated - a newer one took its place"),
               REVOKED: (signed_intent.KEY_REVOKED, "the key it is signed with was revoked")}


def method_names(permission: Any) -> list[str] | None:
    """The tools a ``function_call`` permission names, or None for ``full_access``; :class:`McpUsersRefused`
    (``invalid``) for anything else. Whether each is a tool of the catalogue is the command's to ask: the store does not
    know the tools."""
    if permission == FULL_ACCESS:
        return None
    call = permission.get(FUNCTION_CALL) if isinstance(permission, dict) and set(permission) == {FUNCTION_CALL} else None
    names = call.get("method_names") if isinstance(call, dict) and set(call) == {"method_names"} else None
    if not isinstance(names, list) or not names or not all(isinstance(name, str) and name.strip() for name in names):
        raise McpUsersRefused("invalid", f'permission is "{FULL_ACCESS}" or {{"{FUNCTION_CALL}": {{"method_names": '
                                         "[<tool>, ...]}} naming one tool or more.")
    return names


def _public_key(text: Any) -> str:
    try:
        return signed_intent.held_public_key(text)
    except signed_intent.SigningKeyError as exc:
        # Its text never repeats the value: what was given may be the private key.
        raise McpUsersRefused("invalid", str(exc)) from None


def _expiry(expires_at: Any, now: datetime) -> str | None:
    """``expires_at`` as the store keeps it, None for a key that does not expire. A time with no zone is refused, not
    read as UTC: the admin who typed it meant the clock on the wall."""
    if expires_at is None:
        return None
    try:
        if isinstance(expires_at, str) and not expires_at.endswith("Z"):
            raise ValueError("no Z")
        if not isinstance(expires_at, str) and not (isinstance(expires_at, datetime) and expires_at.tzinfo):
            raise ValueError("no moment")
        ends = _utc(expires_at)
    except ValueError:
        raise McpUsersRefused("invalid", "expires_at is null (the key does not expire) or a UTC time, "
                                         "YYYY-MM-DDTHH:MM:SSZ.") from None
    if ends <= now:
        raise McpUsersRefused("invalid", "expires_at has passed already - a key is added to run calls.")
    return _text(ends)


def _insert(conn: Any, *, user_id: str, public_key: str, label: str, permission: Any, expires_at: str | None, at: str,
            by: str) -> dict[str, Any]:
    """A new live key of ``user_id`` on the caller's transaction, its nonce at 0; answers it."""
    # Written, not only read: it holds the user's row, so a removal at the same moment waits and then revokes this key
    # too, or was first and leaves no row here - never a live key of a removed user.
    held = conn.execute("UPDATE mcp_users SET updated_at = updated_at WHERE user_id = ? AND deleted_at IS NULL",
                        (user_id,))
    if int(held.rowcount or 0) != 1:
        removed = conn.execute("SELECT 1 AS found FROM mcp_users WHERE user_id = ?", (user_id,)).fetchone()
        raise McpUsersRefused("unknown" if removed is None else "user_deleted",
                              f"no user {user_id}." if removed is None else f"user {user_id} was removed.")
    before = conn.execute("SELECT signing_key_id FROM mcp_signing_keys WHERE public_key = ?", (public_key,)).fetchone()
    if before is not None:
        raise McpUsersRefused("key_held", f"this node held this public key before (signing key "
                                          f"{before['signing_key_id']}) - a key is taken once, whatever its status; make "
                                          "a new pair.")
    key = {"signing_key_id": _new_id(), "user_id": user_id, "public_key": public_key,
           "fingerprint": signed_intent.fingerprint(public_key), "label": label, "permission": permission,
           "expires_at": expires_at}
    conn.execute("INSERT INTO mcp_signing_keys (signing_key_id, user_id, public_key, label, permission_json, last_nonce, "
                 "added_at, added_by, expires_at, status) VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?, ?)",
                 (key["signing_key_id"], user_id, public_key, label, json.dumps(permission, ensure_ascii=False), at, by,
                  expires_at, LIVE))
    return key


def _end(conn: Any, key: Any, status: str, *, why: str, at: str, by: str, replaced_by: str | None = None) -> bool:
    """``key`` (its row) ended as ``status``; False when it was no longer live - another change ended it first."""
    cursor = conn.execute("UPDATE mcp_signing_keys SET status = ?, ended_at = ?, ended_by = ?, ended_why = ?, "
                          "replaced_by = ? WHERE signing_key_id = ? AND status = 'live'",
                          (status, at, by, why, replaced_by, key["signing_key_id"]))
    return int(cursor.rowcount or 0) == 1


def _said(key: Any) -> dict[str, Any]:
    return {"signing_key_id": key["signing_key_id"], "public_key": key["public_key"], "label": key["label"]}


def _record(conn: Any, action: str, user_id: str, *, at: str, by: str, before: Any = None, after: Any = None) -> None:
    # Recorded as a change of the user: mcp_user_changes.object is held by a CHECK to user / role / tie / invite, and
    # schema 14 adds tables only - it rewrites no constraint of a live store.
    _changed(conn, at=at, by=by, object="user", object_id=user_id, action=action, before=before, after=after)


def _expire(conn: Any, key: Any, *, at: str) -> bool:
    if not _end(conn, key, EXPIRED, why=f"its expires_at, {key['expires_at']}, passed", at=at, by=EXPIRED_BY):
        return False
    _record(conn, "signing-key-expire", key["user_id"], at=at, by=EXPIRED_BY, before=_said(key))
    return True


def _past(key: Any, now: datetime) -> bool:
    return key["expires_at"] is not None and now >= _utc(key["expires_at"])


def _key(conn: Any, signing_key_id: Any) -> Any:
    key = conn.execute("SELECT * FROM mcp_signing_keys WHERE signing_key_id = ?", (str(signing_key_id),)).fetchone()
    if key is None:
        raise McpUsersRefused("unknown", f"no signing key {signing_key_id}.")
    return key


def _ended(conn: Any, signing_key_id: Any) -> McpUsersRefused:
    key = _key(conn, signing_key_id)
    return McpUsersRefused(key["status"], f"signing key {signing_key_id} is {key['status']} since {key['ended_at']} - an "
                                          "ended key stays ended.")


def signing_key_add(store: Any, *, user_id: str, public_key: str, label: str, permission: Any, expires_at: Any, by: str,
                    now: Any = None, notice: Notice | None = None) -> dict[str, Any]:
    """Keep ``public_key`` as a key ``user_id`` signs with. ``label`` says which machine it is of; ``expires_at`` a moment
    to come, None when it does not expire. Answers ``{signing_key_id, user_id, public_key, fingerprint, label,
    permission, expires_at}``; refused (:class:`McpUsersRefused`): ``invalid`` (no ed25519 public key, no label, no such
    permission or expiry), ``unknown`` / ``user_deleted``, ``key_held`` (this node held the key before - whatever its
    status, whoever's)."""
    who, at = _by(by), _text(now)
    if not isinstance(label, str) or not label.strip():
        raise McpUsersRefused("invalid", "a signing key has a label - which machine or person's app it is of.")
    method_names(permission)
    held, ends = _public_key(public_key), _expiry(expires_at, _utc(at))
    store.initialize()
    try:
        with store.connect() as conn:
            key = _insert(conn, user_id=str(user_id), public_key=held, label=label.strip(), permission=permission,
                          expires_at=ends, at=at, by=who)
            _record(conn, "signing-key-add", key["user_id"], at=at, by=who, after=key)
            _notify(conn, notice, key)
    except McpUsersRefused:
        raise
    except Exception as exc:
        if _unique_lost(exc):
            raise McpUsersRefused("key_held", _ADDED_AT_ONCE) from exc
        raise
    return key


def signing_key_rotate(store: Any, signing_key_id: str, *, public_key: str, expires_at: Any, by: str, now: Any = None,
                       notice: Notice | None = None) -> dict[str, Any]:
    """A new pair in the place of a live key: the new key kept - same user, label and permission, its nonce at 0 - and the
    old one ended ``rotated``, ``replaced_by`` the new, in one transaction. Answers the new key as :func:`signing_key_add`
    does, with ``replaces`` and ``replaces_fingerprint``. Refused as there, and with the old key's status as the reason
    when it is not live; one past its ``expires_at`` is ``expired`` (and is so on its row from then on)."""
    who, at = _by(by), _text(now)
    held, ends = _public_key(public_key), _expiry(expires_at, _utc(at))
    store.initialize()
    ran_out = None
    try:
        with store.connect() as conn:
            old = _key(conn, signing_key_id)
            if old["status"] != LIVE:
                raise _ended(conn, signing_key_id)
            if _past(old, _utc(at)):
                # Said after this transaction is kept: a refusal raised in here would take the row's new status back.
                _expire(conn, old, at=at)
                ran_out = _ended(conn, signing_key_id)
            else:
                key = _insert(conn, user_id=old["user_id"], public_key=held, label=old["label"],
                              permission=json.loads(old["permission_json"]), expires_at=ends, at=at, by=who)
                if not _end(conn, old, ROTATED, why=f"rotated - signing key {key['signing_key_id']} took its place",
                            at=at, by=who, replaced_by=key["signing_key_id"]):
                    raise _ended(conn, signing_key_id)
                _record(conn, "signing-key-rotate", key["user_id"], at=at, by=who, before=_said(old), after=key)
                key = {**key, "replaces": old["signing_key_id"],
                       "replaces_fingerprint": signed_intent.fingerprint(old["public_key"])}
                _notify(conn, notice, key)
    except McpUsersRefused:
        raise
    except Exception as exc:
        if _unique_lost(exc):
            raise McpUsersRefused("key_held", _ADDED_AT_ONCE) from exc
        raise
    if ran_out is not None:
        raise ran_out
    return key


def signing_key_revoke(store: Any, signing_key_id: str, *, by: str, now: Any = None,
                       notice: Notice | None = None) -> dict[str, Any]:
    """End a signing key for good: no call it signs runs from here on. Answers ``{signing_key_id, user_id, public_key,
    fingerprint, label}``; refused ``unknown``, or with its status as the reason when it is not live."""
    who, at = _by(by), _text(now)
    store.initialize()
    with store.connect() as conn:
        key = _key(conn, signing_key_id)
        if not _end(conn, key, REVOKED, why="revoked by the admin's command", at=at, by=who):
            raise _ended(conn, signing_key_id)
        _record(conn, "signing-key-revoke", key["user_id"], at=at, by=who, before=_said(key))
        answer = {**_said(key), "user_id": key["user_id"], "fingerprint": signed_intent.fingerprint(key["public_key"])}
        _notify(conn, notice, answer)
    return answer


def revoke_keys_of_user(conn: Any, user_id: str, *, at: str, by: str) -> int:
    """Every live signing key of ``user_id`` revoked, on the caller's own transaction; answers how many. Without it a user
    removed and brought back would find every machine's key opening the node again, and nobody told."""
    keys = conn.execute("SELECT * FROM mcp_signing_keys WHERE user_id = ? AND status = 'live' "
                        "ORDER BY added_at, signing_key_id", (user_id,)).fetchall()
    ended = 0
    for key in keys:
        if _end(conn, key, REVOKED, why=f"user {user_id} was removed", at=at, by=by):
            _record(conn, "signing-key-revoke", user_id, at=at, by=by, before=_said(key))
            ended += 1
    return ended


def signing_keys_listed(store: Any, *, user_id: str | None = None) -> list[dict[str, Any]]:
    """Every signing key this node ever held - of one user when named - by user and moment added: ``signing_key_id,
    user_id, public_key, fingerprint, label, permission, status, last_nonce, last_used_at, added_at, added_by,
    expires_at, ended_at, ended_by, ended_why, replaced_by``. The row as it is: a key past its ``expires_at`` reads
    ``live`` until a call or a rotation meets it."""
    store.initialize()
    with store.connect() as conn:
        rows = [dict(row) for row in conn.execute(
            "SELECT signing_key_id, user_id, public_key, label, permission_json, status, last_nonce, last_used_at, "
            "added_at, added_by, expires_at, ended_at, ended_by, ended_why, replaced_by FROM mcp_signing_keys"
            + (" WHERE user_id = ?" if user_id is not None else "") + " ORDER BY user_id, added_at, signing_key_id",
            (str(user_id),) if user_id is not None else ()).fetchall()]
    for row in rows:
        row["permission"] = json.loads(row.pop("permission_json"))
        row["fingerprint"] = signed_intent.fingerprint(row["public_key"])
    return rows


def take_nonce(store: Any, *, request_id: str, user_id: str, tool: str, call: signed_intent.SignedCall,
               now: Any = None) -> dict[str, Any]:
    """Spend ``call``'s nonce for the stored request ``request_id``, before it runs - the store's half of the check,
    after ``signed_intent.opened`` and ``check_call``. Answers ``{signing_key_id, label, nonce}``.

    Raises :class:`signed_intent.SignatureRefused` - ``KEY_UNKNOWN``, ``KEY_EXPIRED``, ``KEY_ROTATED``, ``KEY_REVOKED``,
    ``KEY_PERMISSION`` or ``NONCE`` - with nothing written, but for a live key past its ``expires_at``: its row is set to
    ``expired`` and kept so, though the call is refused. Any other error is the store's and is left to propagate: the
    caller refuses the call, for a nonce not known to be spent could be spent twice."""
    at = _text(now)
    store.initialize()
    with store.connect() as conn:
        key = conn.execute("SELECT * FROM mcp_signing_keys WHERE public_key = ?", (call.public_key,)).fetchone()
        if key is None or key["user_id"] != str(user_id):
            # One sentence for both: a caller is never told that a key is somebody else's.
            raise signed_intent.SignatureRefused(signed_intent.KEY_UNKNOWN,
                                                 "it is signed with a key this node does not hold for this user")
        status = key["status"]
        if status == LIVE and _past(key, _utc(at)):
            # No raise in here: it would take the row's new status back with it.
            status = EXPIRED if _expire(conn, key, at=at) else _key(conn, key["signing_key_id"])["status"]
        if status == LIVE:
            allowed = method_names(json.loads(key["permission_json"]))
            if allowed is not None and tool not in allowed:
                raise signed_intent.SignatureRefused(signed_intent.KEY_PERMISSION,
                                                     f"the key it is signed with may not run {tool}")
            # This one statement decides, not the read above: of two calls with one nonce the second finds it moved.
            taken = conn.execute("UPDATE mcp_signing_keys SET last_nonce = ?, last_used_at = ? WHERE signing_key_id = ? "
                                 "AND status = 'live' AND last_nonce < ?",
                                 (call.nonce, at, key["signing_key_id"], call.nonce))
            if int(taken.rowcount or 0) == 1:
                conn.execute("INSERT INTO mcp_request_signatures (request_id, signing_key_id, nonce, deadline, "
                             "payload_sha256, signature) VALUES (?, ?, ?, ?, ?, ?)",
                             (str(request_id), key["signing_key_id"], call.nonce, _text(call.deadline),
                              call.payload_sha256, call.signature))
            else:
                status = _key(conn, key["signing_key_id"])["status"]
                if status == LIVE:
                    raise signed_intent.SignatureRefused(signed_intent.NONCE,
                                                         "the call's nonce is not above the last one taken for its key "
                                                         "(a call sent again, or one that arrived after a later one)")
    if status != LIVE:
        raise signed_intent.SignatureRefused(*_ENDED_CALL[status])
    return {"signing_key_id": key["signing_key_id"], "label": key["label"], "nonce": call.nonce}


__all__ = ["EXPIRED", "FULL_ACCESS", "FUNCTION_CALL", "LIVE", "REVOKED", "ROTATED", "STATUSES", "method_names",
           "revoke_keys_of_user", "signing_key_add", "signing_key_revoke", "signing_key_rotate", "signing_keys_listed",
           "take_nonce"]
