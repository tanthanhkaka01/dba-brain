"""``dbabrain mcp register | user-* | role-* | tie | untie | invite* | requests`` - the admin's commands for who may
run this node's MCP tools through dbabrain.dev (2.3).

Users and roles live in the **store**, written only by these commands on the node. A node registers with
dbabrain.dev before anyone's MCP account is added to it: first the admin registers the node, and the admin's email
with it; only after that can other emails register to that node. So:

    dbabrain mcp register REQUEST        the node's admin (its linked account) - registers the node with dbabrain.dev
                                         and, only when that succeeds, writes the admin and its tie
    dbabrain mcp user-set REQUEST        add or change one user          dbabrain mcp user-remove --user ID
    dbabrain mcp role-set REQUEST        add or change one role          dbabrain mcp role-remove --role ID
    dbabrain mcp tie REQUEST             tie a user to an email directly dbabrain mcp untie --user ID
    dbabrain mcp invite --user ID        a one-time URL the person signs in with (their own email is tied)
    dbabrain mcp invite-revoke --invite ID
    dbabrain mcp client-allow --user ID --client CLIENT_ID     an app (OAuth client_id) the user's tie may call from
    dbabrain mcp client-revoke --user ID --client CLIENT_ID    take it off, ending its live keys
    dbabrain mcp signing-key-add REQUEST       the public key a user's machine signs its changing calls with
    dbabrain mcp signing-key-rotate REQUEST    a new pair in a key's place (same user, label and permission)
    dbabrain mcp signing-key-revoke --key ID   end one for good
    dbabrain mcp user-list | role-list | invite-list | client-list --user ID | signing-key-list [--user ID]
                 | requests [--user ID] [--day YYYY-MM-DD]

A tie calls only from the apps it lists: an app's name is the app's own word, so the node holds each tie to the
client_ids dbabrain.dev signed - the first app a tie's keys come from is listed by the node itself, any other (a
connector added again, an app nobody allowed) is refused until the admin runs ``client-allow``; ``client-list`` shows
the client_ids refused lately.

A signing key is added here, on the node, and nowhere else - no MCP tool and no ``common.cli`` command does it: the
signature is what proves a call to a node that does not trust dbabrain.dev, so a key that came by way of dbabrain.dev
would prove nothing. A key is never deleted: one expired, rotated or revoked keeps its row with its status, and never
runs again. The answer shows the key's fingerprint, which the admin compares with what the person's own machine shows
(``dbabrain mcp signer-show``).

REQUEST is one JSON object - inline, ``@file`` or ``-`` (stdin): every field stated, nothing defaulted. Every command
that writes:

1. refuses unless the node's registration with dbabrain.dev holds **whole** (``relay.registration_of``: offline, then
   dbabrain.dev's signed status about it within the contact window the certificate carries) and its account is an
   **active admin** user of the store - ``register`` is the one that makes it. The contact window is dbabrain.dev's,
   signed into the certificate: no command here states it (``contact-set`` was removed);
2. holds the **whole set** as it would be after the change (``lib.mcp_users.parse_mcp_users`` and ``check_admins``)
   before one store write - a change the rules refuse writes nothing, and says which rule;
3. writes ``by`` = this machine's OS user and host (refused when it has no name), and says the change in one Telegram
   message to the operator - the chat of ``mcp_tools.json``'s ``notice_level`` - **in the change's own store
   transaction**: a node with no such chat refuses the change, naming the setting (no fallback).

Every answer is one JSON object; the exit code is 0 for done, 1 refused, 2 a request that cannot be read.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from dbabrain.db import mcp_requests as R
from dbabrain.db import mcp_signing
from dbabrain.lib import errors
from dbabrain.lib import mcp_tools as M
from dbabrain.lib.mcp_users import McpUsersError, check_admins, normalise_account
from dbabrain.mcp.users import NodeUsers, NoticeRouteMissing, by_whom, set_document

#: The fields each request states - all of them, none defaulted (R50's habit).
REGISTER_FIELDS = ("user_id", "account", "allowed_apps", "tunnel_key_seconds", "note")
#: What a registration that hands the node to another account states besides: the admin it takes the place of.
REPLACES = "replaces_admin"
#: What the registration of a machine that dbabrain.dev does not know as this node states besides, ``true``: that its
#: admin is to be asked, on dbabrain.dev's page, whether this machine takes the node's place.
REPLACES_NODE = "replaces_node"
USER_FIELDS = ("user_id", "level", "roles", "grants", "allowed_apps", "tunnel_key_seconds", "active", "note")
ROLE_FIELDS = ("role_id", "grants", "note")
TIE_FIELDS = ("user_id", "account")
SIGNING_KEY_FIELDS = ("user_id", "public_key", "label", "permission", "expires_at")
SIGNING_KEY_ROTATE_FIELDS = ("signing_key_id", "public_key", "expires_at")
#: The commands, in the order ``--help`` lists them.
COMMANDS = ("register", "user-set", "user-remove", "user-list", "role-set", "role-remove", "role-list", "tie",
            "untie", "invite", "invite-revoke", "invite-list", "client-allow", "client-revoke", "client-list",
            "signing-key-add", "signing-key-rotate", "signing-key-revoke", "signing-key-list", "requests")
WRITING = frozenset({"register", "user-set", "user-remove", "role-set", "role-remove", "tie", "untie", "invite",
                     "invite-revoke", "client-allow", "client-revoke", "signing-key-add", "signing-key-rotate",
                     "signing-key-revoke"})
#: What an answer says of a lifetime dbabrain.dev has not answered in this process (the relay's process keeps it).
NOT_YET_ANSWERED = "not yet answered by dbabrain.dev (the relay's process holds its answer)"
#: The path an invite is opened at on the connector, after its node_id and its token.
INVITE_PATH = "invite"
INVITE_TOKEN_BYTES = 32


class Refused(errors.Refused):
    """A command that changes nothing; ``reason`` one word, the message the sentence."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


class Unreadable(errors.RequestError):
    """A request that is not one JSON object."""


# --------------------------------------------------------------------------- #
# What the relay module answers - looked up per call, so a test stands its own in on this module
# --------------------------------------------------------------------------- #
def _registration_of(node: Any) -> dict[str, Any]:
    """The registration checked whole - ``relay.registration_of`` (raises ``RegistrationInvalid`` with why)."""
    from dbabrain.mcp import relay

    return relay.registration_of(node)


def _certificate_of(node: Any) -> dict[str, Any] | None:
    """The stored certificate checked offline only, or None when the node holds none that holds offline."""
    from dbabrain.lib.node_registration import RegistrationInvalid
    from dbabrain.mcp import relay

    try:
        return relay.certificate_of(node)
    except RegistrationInvalid:
        return None


def _keep_status(node: Any) -> dict[str, Any]:
    """dbabrain.dev's signed status, asked at the stored server record's address and kept (``relay.keep_status``)."""
    from dbabrain.mcp import relay

    return relay.keep_status(node)


def _register_node(node: Any, admin_account: str) -> dict[str, Any]:
    from dbabrain.mcp import relay

    return relay.register_node(node, admin_account=admin_account)


def _ask_replacement(node: Any) -> dict[str, Any]:
    """The page on which the node's admin says that this machine takes the node's place (``relay.ask_replacement``)."""
    from dbabrain.mcp import relay

    return relay.ask_replacement(node)


def _store_registration(node: Any, certificate: dict[str, Any]) -> None:
    """The certificate dbabrain.dev answered and its server record, kept where ``registration_of`` reads them -
    before the admin is written, so a node never holds an admin that its registration does not name."""
    from dbabrain.mcp import relay

    text = str(certificate.get("certificate") or "")
    record = str(certificate.get("server_record") or "")
    if not text or not record:
        # Never a registration answered and nothing kept (until 2.3 an answer with no certificate stored nothing, and
        # the admin was written on it).
        raise Refused("registration_refused", "dbabrain.dev's answer carries no certificate or no server record - "
                                              "nothing is written.")
    relay.store_registration(node, text, record)


def _linked_account(node: Any) -> str:
    from dbabrain.mcp import relay

    return relay.stored_account(node)


def _server_of(node: Any) -> str:
    """dbabrain.dev's address for this node - its stored server record, verified now (``relay.server_of``); refused,
    naming the relink, when there is none. Never a default address."""
    from dbabrain.mcp import relay

    try:
        return relay.server_of(node)
    except relay.RelayError as exc:
        raise Refused("no_server_record", f"{exc} - nothing is written.") from None


# --------------------------------------------------------------------------- #
# The command line
# --------------------------------------------------------------------------- #
def add_arguments(subparsers: Any) -> None:
    """Add every command to ``dbabrain mcp``'s subparsers; each parsed namespace carries ``users_command``."""
    helps = {
        "register": "register this node with dbabrain.dev with its admin (the linked account) - first of all; linked "
                    "again for another account, the request names the admin before as replaces_admin; a machine that "
                    "dbabrain.dev does not know as this node states replaces_node true, and its admin says yes on "
                    "the page the answer names",
        "user-set": "add or change one MCP user (a JSON request, every field stated)",
        "user-remove": "take one MCP user away (soft delete; its requests stay)",
        "user-list": "the MCP users, their ties and their tunnel key lifetimes",
        "role-set": "add or change one role (a JSON request)",
        "role-remove": "take one role away",
        "role-list": "the roles",
        "tie": "tie a user to an email directly (a JSON request: user_id, account)",
        "untie": "end a user's tie to its email",
        "invite": "a one-time URL that ties the email its opener signs in with to a user",
        "invite-revoke": "end an invite nobody redeemed",
        "invite-list": "the invites and their state",
        "client-allow": "allow an app (OAuth client_id) for a user's tie - a connector added again, or another app",
        "client-revoke": "take an app off a user's tie and end its live keys",
        "client-list": "the apps a user's tie may call from, and the client_ids refused lately",
        "signing-key-add": "keep the public key a user's machine signs its changing calls with (a JSON request)",
        "signing-key-rotate": "put a new public key in a live key's place, which ends (a JSON request)",
        "signing-key-revoke": "end a signing key for good - no call it signs runs again",
        "signing-key-list": "every signing key ever held: its status, end, expiry, fingerprint and last nonce",
        "requests": "the MCP requests this node stored, by user and day",
    }
    for name in COMMANDS:
        command = subparsers.add_parser(name, help=helps[name])
        command.set_defaults(users_command=name)
        command.add_argument("--home", help="the tool root (DBABRAIN_HOME); default: the usual resolution")
        if name in ("register", "user-set", "role-set", "tie", "signing-key-add", "signing-key-rotate"):
            command.add_argument("request", help="one JSON object: inline, @file or - (stdin)")
        if name in ("user-remove", "untie", "invite"):
            command.add_argument("--user", required=True, help="the user_id")
        if name == "invite":
            command.add_argument("--email", help="the one email that may open it, when you know it (without it: whoever "
                                                 "opens the URL first)")
        if name == "role-remove":
            command.add_argument("--role", required=True, help="the role_id")
        if name == "invite-revoke":
            command.add_argument("--invite", required=True, help="the invite_id")
        if name in ("client-allow", "client-revoke", "client-list"):
            command.add_argument("--user", required=True, help="the user_id")
        if name in ("client-allow", "client-revoke"):
            command.add_argument("--client", required=True, help="the app's OAuth client_id (client-list shows it)")
        if name == "signing-key-revoke":
            command.add_argument("--key", required=True, help="the signing_key_id (signing-key-list shows it)")
        if name in ("requests", "signing-key-list"):
            command.add_argument("--user", help="only this user_id")
        if name == "requests":
            command.add_argument("--day", help="only this UTC day, YYYY-MM-DD")
            command.add_argument("--limit", type=int, default=100, help="the most rows (default 100)")
        if name == "invite-list":
            command.add_argument("--limit", type=int, default=200, help="the most rows (default 200)")


def read_request(text: str) -> dict[str, Any]:
    """One JSON object from ``text`` - inline, ``@file`` or ``-`` (stdin)."""
    try:
        raw = sys.stdin.read() if text == "-" else Path(text[1:]).read_text(encoding="utf-8-sig") \
            if text.startswith("@") else text
        value = json.loads(raw)
    except (OSError, ValueError) as exc:
        raise Unreadable(f"the request cannot be read as JSON ({type(exc).__name__}: {exc}).") from exc
    if not isinstance(value, dict):
        raise Unreadable("the request is one JSON object.")
    return value


def run(args: argparse.Namespace, node: Any, *, out: Any = None) -> int:
    """Run the command ``args.users_command`` on ``node`` and print its JSON answer; answers the exit code."""
    out = out or sys.stdout
    name = args.users_command
    try:
        answer = handle(name, args, node)
        code = 0
    except Unreadable as exc:
        answer, code = {"success": False, "command": name, "error": str(exc)}, 2
    except Refused as exc:
        answer, code = {"success": False, "command": name, "refused": exc.reason, "error": str(exc),
                        "written": False}, 1
    except NoticeRouteMissing as exc:
        answer, code = {"success": False, "command": name, "refused": "no_notice_route", "error": str(exc),
                        "written": False}, 1
    except R.McpUsersRefused as exc:
        answer, code = {"success": False, "command": name, "refused": exc.reason, "error": str(exc),
                        "written": False}, 1
    except McpUsersError as exc:
        answer, code = {"success": False, "command": name, "refused": "invalid", "error": str(exc),
                        "written": False}, 1
    except Exception as exc:  # noqa: BLE001 - the store or the network failed: a JSON answer, never a traceback (2.3)
        # Every change runs in one store transaction (its message with it), so what was not committed is not written;
        # what is on record is read with `user-list` / `requests`, never assumed here.
        answer, code = {"success": False, "command": name, "failed": "error",
                        "error": f"{type(exc).__name__}: {str(exc)[:500]}",
                        "written": "what was committed before the failure - read it with `dbabrain mcp user-list`"}, 1
    out.write(json.dumps(answer, ensure_ascii=False, default=str) + "\n")
    return code


def handle(name: str, args: argparse.Namespace, node: Any) -> dict[str, Any]:
    users: NodeUsers = node.users()
    if name == "register":
        return register(node, users, read_request(args.request))
    if name == "user-list":
        return user_list(users)
    if name == "role-list":
        return {"success": True, "command": name, "roles": R.users_and_roles(users.store())["roles"]}
    if name == "invite-list":
        return {"success": True, "command": name, "invites": R.invites_listed(users.store(), limit=args.limit)}
    if name == "client-list":
        return {"success": True, "command": name, **R.clients_of(users.store(), args.user)}
    if name == "signing-key-list":
        return {"success": True, "command": name,
                "signing_keys": mcp_signing.signing_keys_listed(users.store(), user_id=args.user)}
    if name == "requests":
        if args.day:
            try:
                datetime.strptime(args.day, "%Y-%m-%d")
            except ValueError as exc:
                raise Unreadable(f"--day is a UTC day, YYYY-MM-DD; got {args.day!r}.") from exc
        return {"success": True, "command": name,
                "requests": R.requests_of(users.store(), user_id=args.user, day=args.day, limit=args.limit)}
    admin = registered_admin(node, users)
    if name == "user-set":
        return user_set(users, admin, read_request(args.request))
    if name == "user-remove":
        return user_remove(users, admin, args.user)
    if name == "role-set":
        return role_set(users, admin, read_request(args.request))
    if name == "role-remove":
        return role_remove(users, admin, args.role)
    if name == "tie":
        return tie(users, admin, read_request(args.request))
    if name == "untie":
        return untie(users, admin, args.user)
    if name == "invite":
        return invite(users, admin, args.user, server=_server_of(node), email=args.email)
    if name == "invite-revoke":
        return invite_revoke(users, admin, args.invite)
    if name == "client-allow":
        return client_allow(users, admin, args.user, args.client)
    if name == "client-revoke":
        return client_revoke(users, admin, args.user, args.client)
    if name == "signing-key-add":
        return signing_key_add(users, admin, read_request(args.request))
    if name == "signing-key-rotate":
        return signing_key_rotate(users, admin, read_request(args.request))
    if name == "signing-key-revoke":
        return signing_key_revoke(users, admin, args.key)
    raise Unreadable(f"no command {name}.")


# --------------------------------------------------------------------------- #
# The rules every writing command keeps
# --------------------------------------------------------------------------- #
def _stated(request: dict[str, Any], fields: tuple[str, ...], what: str) -> dict[str, Any]:
    missing = [name for name in fields if name not in request]
    unknown = sorted(set(request) - set(fields))
    if missing:
        raise Refused("invalid", f"{what} states every field - missing {', '.join(missing)}.")
    if unknown:
        raise Refused("invalid", f"{what} takes {', '.join(fields)} - not {', '.join(unknown)}.")
    return {name: request[name] for name in fields}


class Admin(dict):
    """The registration's admin: ``user_id``, ``account`` (the linked one), ``node_id``."""


def registered_admin(node: Any, users: NodeUsers) -> Admin:
    """The node's registration with dbabrain.dev and its admin - an active admin user of the store tied to the
    registration's account - or :class:`Refused` (a node registers before anyone's MCP account is added to it).
    The registration is checked whole - revoked, superseded or not confirmed by dbabrain.dev within the contact
    window the certificate carries refuses (until 2.3 only the certificate's own term was read here)."""
    from dbabrain.lib.node_registration import RegistrationInvalid

    try:
        registration = _registration_of(node)
    except RegistrationInvalid as exc:
        raise Refused("not_registered", f"this node's registration with dbabrain.dev does not hold - {exc}; nothing "
                                        "is written.") from None
    except Exception as exc:  # noqa: BLE001 - a registration that cannot be read is no registration
        raise Refused("not_registered", f"this node's registration with dbabrain.dev cannot be read "
                                        f"({type(exc).__name__}: {exc}) - nothing is written.") from exc
    if not registration:
        raise Refused("not_registered", "this node is not registered with dbabrain.dev - run `dbabrain mcp register` "
                                        "with its admin first; no MCP user is added to an unregistered node.")
    try:
        account = normalise_account(registration.get("admin_account"))
    except McpUsersError as exc:
        raise Refused("not_registered", f"this node's registration names no account ({exc}).") from exc
    raw = R.users_and_roles(users.store())
    admin_level = users.levels().admin_level
    found = next((user for user in raw["users"] if user.get("account") == account), None)
    if found is None or not found["active"] or found["level"] < admin_level:
        raise Refused("no_admin", "the account this node is registered with dbabrain.dev for is not an active admin "
                                  "user of its store - run `dbabrain mcp register` with it again; nothing is written.")
    node_id = str(registration.get("node_id") or "")
    if not node_id:
        raise Refused("not_registered", "this node's registration names no node_id - run `dbabrain mcp register`.")
    return Admin(user_id=found["user_id"], account=account, node_id=node_id)


def _hold(users: NodeUsers, document: dict[str, Any], linked: str) -> Any:
    """The whole set as it would be after a change, held to every rule - :class:`McpUsersError` naming the first one
    broken. Nothing is written before this answers."""
    held = users.proposed(document)
    check_admins(held, linked)
    if held.beyond_level:
        # What a grant named and did not give before this change is not this change's to refuse; what it adds is.
        try:
            before = set(users.proposed(_after(users)).beyond_level)
        except McpUsersError:
            before = set()
        added = [item for item in held.beyond_level if item not in before]
        if added:
            raise McpUsersError(added[0].said)
    return held


def _after(users: NodeUsers) -> dict[str, Any]:
    return set_document(R.users_and_roles(users.store()))


def _seconds(users: NodeUsers, user_id: str, held: Any) -> dict[str, Any]:
    """A user's tunnel key lifetime as this node states it, and as dbabrain.dev answered it (in this process)."""
    user = held.user_by_id(user_id) if held is not None else None
    stated = user.tunnel_key_seconds if user is not None else None
    effective = users.effective_seconds(user.account) if user is not None and user.account else None
    return {"stated": stated, "effective": effective if effective is not None else NOT_YET_ANSWERED}


def _told(notice: Any) -> dict[str, Any]:
    """What the answer says of the Telegram message the change was written with."""
    if notice.sent:
        return {"sent": True, "why": "", "send_tlgmsg_id": notice.sent[-1]}
    return {"sent": False, "why": "nothing changed"}


# --------------------------------------------------------------------------- #
# The commands
# --------------------------------------------------------------------------- #
def register(node: Any, users: NodeUsers, request: dict[str, Any]) -> dict[str, Any]:
    """The node's admin, registered with dbabrain.dev before anything is written: ``request`` is the admin's record
    (``user_id, account, allowed_apps, tunnel_key_seconds, note``) - its level is the tool table's ``admin_level``,
    ``added_by`` itself. The account must be the node's linked account. Again on a node registered for that admin:
    the certificate rotated with dbabrain.dev and the admin record left as it is; for another account: refused.

    After dbabrain.dev registers the node its signed status is asked and kept (``relay.keep_status``) - the first proof
    of contact; a status that cannot be kept writes no user. The admin and its tie are one transaction with their
    Telegram notice (``db.mcp_requests.user_upsert_tied``).

    **A node handed to another account**: linked again with that account's key, its set still holds the admin of the
    account before, whom the relay's own rule (``check_admins``) does not let beside the new one - so no command could
    write anything. The request then names that admin as ``replaces_admin``: it is taken away as ``user-remove`` does
    (its tie, its keys and its invitations end, its requests stay), and everybody it had added is the new one's - a user
    is always one an admin of the set gives. Named, never taken for granted: without it the registration is refused as
    before.

    **A machine dbabrain.dev does not know as this node**: a node linked again names, by itself, the token it registered
    with, and keeps its node_id. One that cannot - its store restored from a backup older than its last registration,
    or linked again by a dbabrain that kept no such token - is refused: a link made with the account's key is not
    enough to take a node's id. The request then states ``"replaces_node": true``, and the answer names a page of
    dbabrain.dev and a code: the node's admin signs in there, reads which node is replaced and what that does, and
    says yes; this command run again within ten minutes is then registered. The field only lets the command ask -
    what moves the id is the admin's yes, recorded by dbabrain.dev and said to the node that held it."""
    replaced = str(request.get(REPLACES) or "").strip() if isinstance(request, dict) else ""
    replaces_node = request.get(REPLACES_NODE, False) if isinstance(request, dict) else False
    if not isinstance(replaces_node, bool):
        raise Refused("invalid", f"{REPLACES_NODE} is true or false - nothing is written.")
    stated = _stated({key: value for key, value in request.items() if key not in (REPLACES, REPLACES_NODE)},
                     REGISTER_FIELDS, "register")
    linked_text = _linked_account(node)
    if not linked_text:
        raise Refused("not_linked", "this node is not linked to dbabrain.dev - run `dbabrain mcp connect` first; the "
                                    "admin is the account it is linked for.")
    linked = normalise_account(linked_text)
    account = normalise_account(stated["account"])
    if account != linked:
        raise Refused("not_linked_account", "the admin's account must be the account this node is linked for "
                                            "(its dbabrain key's) - nobody else registers it as admin.")
    store = users.store()
    raw = R.users_and_roles(store)
    record = {"user_id": stated["user_id"], "level": users.levels().admin_level, "roles": [], "grants": [],
              "allowed_apps": stated["allowed_apps"], "tunnel_key_seconds": stated["tunnel_key_seconds"],
              "active": True, "added_by": stated["user_id"], "note": stated["note"]}
    holder = next((user for user in raw["users"] if user.get("account") == account), None)
    if holder is not None and holder["user_id"] != record["user_id"]:
        raise Refused("account_taken", f"{account} is tied to user {holder['user_id']} - register with that user_id.")
    # Only the certificate's own word is read here: `register` is what renews it, so a lapsed contact must not stop it.
    registration = _certificate_of(node)
    if registration:
        try:
            registered_for = normalise_account(registration.get("admin_account"))
        except McpUsersError:
            registered_for = ""
        if registered_for != account:
            raise Refused("registered_for_another", "this node is registered with dbabrain.dev for another account "
                                                    "- nothing is written.")
    current = {k: v for k, v in (holder or {}).items() if k in record}
    # A hand-over cut half way left the new admin written and the one before still there: it is not done yet.
    unchanged = holder is not None and current == record and not replaced
    document = _after(users)
    document["users"] = [user for user in document["users"] if user["user_id"] != record["user_id"]]
    document["users"].append({**record, "account": account})
    inherited = _without_the_former_admin(document, replaced, record, users) if replaced else []
    held = _hold(users, document, linked)
    who = by_whom()
    # The route is read before dbabrain.dev is asked: a change that cannot be said is not made (NoticeRouteMissing).
    if unchanged:
        notice = users.notice(lambda certificate: f"node {certificate.get('node_id')}: certificate rotated with "
                                                  f"dbabrain.dev by {who}, valid until {certificate.get('valid_until')}.")
    else:
        notice = users.notice(lambda changed: f"node registered with dbabrain.dev; admin {record['user_id']} ({account}) "
                                              f"{changed['action']} by {who}.")
    # Every run asks dbabrain.dev: running `register` again is how the admin rotates the certificate (14 days, rotated
    # by the admin, nothing renews it by itself) - so a registered node is never answered from what it already holds.
    try:
        certificate = _register_node(node, account)
    except Exception as exc:  # noqa: BLE001 - dbabrain.dev said no, or could not be reached: nothing is written
        if replaces_node and _node_id_held(exc):
            raise _replacement_asked(node) from exc
        raise Refused("registration_refused", f"dbabrain.dev did not register this node ({type(exc).__name__}: "
                                              f"{exc}) - nothing is written.") from exc
    _store_registration(node, certificate)
    try:
        status = _keep_status(node)
    except Exception as exc:  # noqa: BLE001 - no proof of contact: no user is written on it
        raise Refused("status_not_kept", f"the node was registered, and dbabrain.dev's signed status about it could "
                                         f"not be kept ({type(exc).__name__}: {exc}) - no user is written; run "
                                         "`dbabrain mcp register` again.") from exc
    rotated = bool(registration)
    # What dbabrain.dev recorded of the build that registered (recorded only - a changed build registers as any
    # other), and the data key the certificate handed the node: said, so the admin sees both at the register.
    told = {"data_key": (certificate.get("data_key") or {}).get("dkid"), "build": status.get("build")}
    if unchanged:
        R.said_with(store, notice, certificate)
        return {"success": True, "command": "register", "unchanged": True, "rotated": rotated,
                "node_id": certificate.get("node_id"), "valid_until": certificate.get("valid_until"),
                "status": status.get("state"), "user_id": record["user_id"], "account": account,
                "tunnel_key_seconds": _seconds(users, record["user_id"], users.proposed(_after(users))),
                **told, "telegram": _told(notice)}
    changed = R.user_upsert_tied(store, record, account, by=who, notice=notice)
    changed.pop("tie")
    told.update(_hand_over(users, store, replaced, inherited, record, by=who) if replaced else {})
    effective = certificate.get("tunnel_key_seconds")
    seconds = _seconds(users, record["user_id"], held)
    if isinstance(effective, int):
        seconds["effective"] = effective
    return {"success": True, "command": "register", "node_id": certificate.get("node_id"),
            "registered_at": certificate.get("registered_at"), "status": status.get("state"),
            "user_id": record["user_id"], "account": account, "action": changed["action"],
            "tunnel_key_seconds": seconds, **told, "telegram": _told(notice)}


def _node_id_held(exc: BaseException) -> bool:
    """Did dbabrain.dev refuse the registration because it knows the node_id by another token (``relay.NodeIdHeld``)?"""
    from dbabrain.mcp import relay

    return isinstance(exc, relay.NodeIdHeld)


def _replacement_asked(node: Any) -> Refused:
    """The refusal of a registration that asked for its admin's yes instead: where to say it, and what to run after.
    Nothing was written and nothing is changed at dbabrain.dev - a page that could not be asked for is said as that."""
    try:
        asked = _ask_replacement(node)
    except Exception as exc:  # noqa: BLE001 - dbabrain.dev said no, or could not be reached: said, nothing is written
        return Refused("registration_refused", f"dbabrain.dev knows this node_id by another node token, and the page for "
                                               f"its admin's yes could not be asked for ({type(exc).__name__}: {exc}) - "
                                               "nothing is written.")
    return Refused("replacement_asked",
                   f"dbabrain.dev knows this node_id by another node token: this machine is not the node to it. Its admin "
                   f"opens {asked['verification_uri']} (code {asked['user_code']}), signs in as the account the node is "
                   f"linked for, reads what the page says is replaced, and says yes - within {asked['expires_in']} s. "
                   "Then run this command again. The machine that was the node is the node no longer after that, and is "
                   "told. Nothing is written.")


def _without_the_former_admin(document: dict[str, Any], replaced: str, record: dict[str, Any],
                              users: NodeUsers) -> list[dict[str, Any]]:
    """*document* as it will be once *replaced* is gone, and whoever it had added, now the new one's."""
    level = users.levels().admin_level
    former = next((user for user in document["users"] if user["user_id"] == replaced), None)
    if replaced == record["user_id"] or former is None or former["level"] < level:
        raise Refused("unknown", f"{REPLACES} names the admin the node had before, and {replaced} is not one - nothing "
                                 "is written.")
    document["users"] = [user for user in document["users"] if user["user_id"] != replaced]
    inherited = [user for user in document["users"]
                 if user["user_id"] != record["user_id"] and user["added_by"] == replaced]
    for user in inherited:
        user["added_by"] = record["user_id"]
    return inherited


def _hand_over(users: NodeUsers, store: Any, replaced: str, inherited: list[dict[str, Any]], record: dict[str, Any], *,
               by: str) -> dict[str, Any]:
    """Write what :func:`_without_the_former_admin` judged - the new admin is written already. Stopped half way, the same
    registration run again goes on: each step is of a set the rules hold."""
    for user in inherited:
        fields = {name: user[name] for name in (*USER_FIELDS, "added_by")}
        notice = users.notice(lambda changed, name=user["user_id"]: None if changed["action"] == "unchanged"
                              else f"user {name} is given by {record['user_id']} from now on - the node changed hands, by {by}.")
        if user["level"] >= users.levels().admin_level:
            R.user_upsert_tied(store, fields, user["account"], by=by, notice=notice)
        else:
            R.user_upsert(store, fields, by=by, notice=notice)
    removed = R.user_remove(store, replaced, by=by, notice=users.notice(
        lambda gone: f"user {replaced} removed by {by}: the node is {record['user_id']}'s now"
                     + (f"; its tie to {gone['account_untied']} ended" if gone["account_untied"] else "") + "."))
    return {"replaced_admin": removed}


def user_set(users: NodeUsers, admin: Admin, request: dict[str, Any]) -> dict[str, Any]:
    """Add or change one user. A user at the admin level states its ``account`` too, and is written with its tie in
    one store transaction (``db.mcp_requests.user_upsert_tied``): an admin is always tied - nobody becomes admin by
    answering an invite - and it is added by the registration's admin (``check_admins`` holds every other admin to
    be added by the admin of the node's linked account). Any other user states no account: it is tied by ``tie`` or
    an invite. The change and its Telegram notice are one transaction."""
    level = request.get("level")
    is_admin = isinstance(level, int) and not isinstance(level, bool) and level >= users.levels().admin_level
    stated = _stated(request, USER_FIELDS + (("account",) if is_admin else ()),
                     "user-set of an admin" if is_admin else "user-set")
    account = normalise_account(stated.pop("account")) if is_admin else None
    document = _after(users)
    existing = next((user for user in document["users"] if user["user_id"] == stated["user_id"]), None)
    if is_admin and existing is not None and existing["account"] not in (None, account):
        raise Refused("already_tied", f"user {stated['user_id']} is tied to {existing['account']} - an admin keeps "
                                      "its account; untie it first while it is not an admin.")
    # An admin is given by the registration's admin; the registration's own record keeps its own added_by.
    added_by = (existing["added_by"] if existing is not None and (not is_admin or stated["user_id"] == admin["user_id"])
                else admin["user_id"])
    record = {**stated, "added_by": added_by}
    document["users"] = [user for user in document["users"] if user["user_id"] != stated["user_id"]]
    document["users"].append({**record, "account": account if is_admin else existing["account"] if existing else None})
    held = _hold(users, document, admin["account"])
    who = by_whom()

    def said(changed: dict[str, Any]) -> str | None:
        tied = changed.get("tie")
        if changed["action"] == "unchanged" and not tied:
            return None
        fields = ", ".join(f"{item['field']} {item['before']!r} -> {item['after']!r}" for item in changed["changes"])
        return (f"{'admin' if is_admin else 'user'} {record['user_id']} {changed['action']} by {who}"
                + (f": {fields}" if fields else f" (level {record['level']})")
                + (f"; tied to {tied['account']}" if tied else "") + ".")

    notice = users.notice(said)
    if is_admin:
        changed = R.user_upsert_tied(users.store(), record, account, by=who, notice=notice)
        tied = changed.pop("tie")
    else:
        changed, tied = R.user_upsert(users.store(), record, by=who, notice=notice), None
    return {"success": True, "command": "user-set", "user_id": record["user_id"], **changed,
            **({"tie": tied} if is_admin else {}),
            "tunnel_key_seconds": _seconds(users, record["user_id"], held), "telegram": _told(notice)}


def user_remove(users: NodeUsers, admin: Admin, user_id: str) -> dict[str, Any]:
    document = _after(users)
    if not any(user["user_id"] == user_id for user in document["users"]):
        raise Refused("unknown", f"no user {user_id}.")
    document["users"] = [user for user in document["users"] if user["user_id"] != user_id]
    _hold(users, document, admin["account"])
    who = by_whom()
    notice = users.notice(lambda removed: f"user {user_id} removed by {who}" + (
        f"; its tie to {removed['account_untied']} ended" if removed["account_untied"] else "") + (
        f"; {removed['signing_keys_revoked']} signing key(s) revoked" if removed["signing_keys_revoked"] else "") + ".")
    removed = R.user_remove(users.store(), user_id, by=who, notice=notice)
    return {"success": True, "command": "user-remove", **removed, "telegram": _told(notice)}


def role_set(users: NodeUsers, admin: Admin, request: dict[str, Any]) -> dict[str, Any]:
    record = _stated(request, ROLE_FIELDS, "role-set")
    document = _after(users)
    document["roles"] = [role for role in document["roles"] if role["role_id"] != record["role_id"]] + [record]
    _hold(users, document, admin["account"])
    who = by_whom()
    notice = users.notice(lambda changed: None if changed["action"] == "unchanged"
                          else f"role {record['role_id']} {changed['action']} by {who}.")
    changed = R.role_upsert(users.store(), record, by=who, notice=notice)
    return {"success": True, "command": "role-set", "role_id": record["role_id"], **changed,
            "telegram": _told(notice)}


def role_remove(users: NodeUsers, admin: Admin, role_id: str) -> dict[str, Any]:
    document = _after(users)
    if not any(role["role_id"] == role_id for role in document["roles"]):
        raise Refused("unknown", f"no role {role_id}.")
    document["roles"] = [role for role in document["roles"] if role["role_id"] != role_id]
    _hold(users, document, admin["account"])
    who = by_whom()
    notice = users.notice(lambda _result: f"role {role_id} removed by {who}.")
    R.role_remove(users.store(), role_id, by=who, notice=notice)
    return {"success": True, "command": "role-remove", "role_id": role_id, "telegram": _told(notice)}


def tie(users: NodeUsers, admin: Admin, request: dict[str, Any]) -> dict[str, Any]:
    stated = _stated(request, TIE_FIELDS, "tie")
    account = normalise_account(stated["account"])
    document = _after(users)
    user = next((item for item in document["users"] if item["user_id"] == stated["user_id"]), None)
    if user is None:
        raise Refused("unknown", f"no user {stated['user_id']}.")
    user["account"] = account
    held = _hold(users, document, admin["account"])
    who = by_whom()
    notice = users.notice(lambda _tied: f"user {stated['user_id']} tied to {account} by {who}.")
    tied = R.tie_account(users.store(), stated["user_id"], account, by=who, notice=notice)
    return {"success": True, "command": "tie", **tied, "tunnel_key_seconds": _seconds(users, stated["user_id"], held),
            "telegram": _told(notice)}


def untie(users: NodeUsers, admin: Admin, user_id: str) -> dict[str, Any]:
    document = _after(users)
    user = next((item for item in document["users"] if item["user_id"] == user_id), None)
    if user is None:
        raise Refused("unknown", f"no user {user_id}.")
    user["account"] = None
    _hold(users, document, admin["account"])
    who = by_whom()
    notice = users.notice(lambda untied: f"user {user_id} untied from {untied['account']} by {who}"
                                         f" ({untied['keys_revoked']} tunnel key(s) revoked).")
    untied = R.account_untie(users.store(), user_id, by=who, notice=notice)
    return {"success": True, "command": "untie", **untied, "telegram": _told(notice)}


def invite(users: NodeUsers, admin: Admin, user_id: str, *, server: str, email: str | None = None) -> dict[str, Any]:
    """A one-time URL for ``user_id``: whoever opens it and signs in at dbabrain.dev has their own email tied to that
    user. The token is random and only its SHA-256 is stored; it lives ``invite_seconds`` (``mcp_tools.json``). An
    admin's invite ties nobody: it is made only once the admin is tied to its email (``user-set``), and opens only for
    that email - dbabrain.dev makes an email's route from a redeemed invite alone, so without one a second admin reached
    no tool. ``email`` (``--email``): the one email that may open it, held to the whole set as a tie is, so one another
    user has is refused now and not at the opening."""
    document = _after(users)
    user = next((item for item in document["users"] if item["user_id"] == user_id), None)
    if user is None:
        raise Refused("unknown", f"no user {user_id}.")
    is_admin = user["level"] >= users.levels().admin_level
    if is_admin and not user.get("account"):
        raise Refused("admin_not_tied", f"{user_id} is an admin tied to no email - an invite never ties an admin: state "
                                        "its account with `user-set` first.")
    expected = None if email is None else normalise_account(email)
    if is_admin and expected not in (None, user["account"]):
        raise Refused("admin_other_email", f"{user_id} is an admin tied to another email - its invite opens only for the "
                                           "email it is tied to.")
    if expected is not None:
        user["account"] = expected
    settings = users.settings()
    # A node with a list of its own answers nobody outside it: said now, not to the person who opens it.
    opens_for = expected or user.get("account")
    if settings.accepted_accounts is not None and not settings.accepts(opens_for):
        raise Refused("not_accepted", f"{opens_for or 'whoever opens it'} is not on this node's accepted_accounts "
                                      "(mcp_tools.json): name the email with --email, one the list has.")
    _hold(users, document, admin["account"])
    token = secrets.token_urlsafe(INVITE_TOKEN_BYTES)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(seconds=settings.invite_seconds)
    who = by_whom()
    for_whom = f" and the email {expected}" if expected else ""
    notice = users.notice(lambda invite_id: f"invite {invite_id} for user {user_id}{for_whom} made by {who}, open until "
                                            f"{expires.strftime('%Y-%m-%dT%H:%M:%SZ')}.")
    invite_id = R.invite_created(users.store(), user_id=user_id, token_sha256=hashlib.sha256(token.encode()).hexdigest(),
                                 created_by=who, expires_at=expires, expected_account=expected, now=now, notice=notice)
    return {"success": True, "command": "invite", "invite_id": invite_id, "user_id": user_id, "email": expected,
            "url": f"{server.rstrip('/')}/{INVITE_PATH}/{admin['node_id']}/{token}",
            "expires_at": expires.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "note": "the URL is shown once and the node keeps only its SHA-256; a running relay states the invite to "
                    "dbabrain.dev within its next turn."
                    + (f" It opens only for {user['account']}, the email this admin is tied to." if is_admin else
                       f" It opens only for {expected}." if expected else
                       " Whoever opens it first is tied to the user - with --email it opens for that email only."),
            "telegram": _told(notice)}


def invite_revoke(users: NodeUsers, admin: Admin, invite_id: str) -> dict[str, Any]:
    _hold(users, _after(users), admin["account"])
    who = by_whom()
    notice = users.notice(lambda _result: f"invite {invite_id} revoked by {who}.")
    R.invite_revoke(users.store(), invite_id, by=who, notice=notice)
    return {"success": True, "command": "invite-revoke", "invite_id": invite_id, "telegram": _told(notice)}


def client_allow(users: NodeUsers, admin: Admin, user_id: str, client: str) -> dict[str, Any]:
    """An app (OAuth client_id) ``user_id``'s tie may call from - said on Telegram like every change."""
    _hold(users, _after(users), admin["account"])
    who = by_whom()
    notice = users.notice(lambda allowed: f"app {allowed['oauth_client_id']} allowed for user {user_id} "
                                          f"({allowed['account']}) by {who}.")
    allowed = R.client_allow(users.store(), user_id, client, by=who, notice=notice)
    return {"success": True, "command": "client-allow", **allowed, "telegram": _told(notice)}


def client_revoke(users: NodeUsers, admin: Admin, user_id: str, client: str) -> dict[str, Any]:
    """Take an app off ``user_id``'s tie and end its live keys."""
    _hold(users, _after(users), admin["account"])
    who = by_whom()
    notice = users.notice(lambda revoked: f"app {revoked['oauth_client_id']} taken off user {user_id} "
                                          f"({revoked['account']}) by {who} ({revoked['keys_revoked']} tunnel key(s) "
                                          "revoked).")
    revoked = R.client_revoke(users.store(), user_id, client, by=who, notice=notice)
    return {"success": True, "command": "client-revoke", **revoked, "telegram": _told(notice)}


def signing_key_add(users: NodeUsers, admin: Admin, request: dict[str, Any]) -> dict[str, Any]:
    """The public key ``user_id``'s machine signs its changing calls with. A tool its permission names must be one of
    the catalogue: a name misspelt would be a key that runs nothing, found out at the first call."""
    stated = _stated(request, SIGNING_KEY_FIELDS, "signing-key-add")
    unknown = sorted(set(mcp_signing.method_names(stated["permission"]) or ()) - set(M.TOOLS))
    if unknown:
        raise Refused("invalid", f"permission names no tool of this version: {', '.join(unknown)} (`dbabrain mcp tools` "
                                 "lists them).")
    _hold(users, _after(users), admin["account"])
    who = by_whom()
    notice = users.notice(lambda added: f"signing key '{added['label']}' ({added['fingerprint']}) added for user "
                                        f"{added['user_id']} by {who}, {_until(added)}.")
    added = mcp_signing.signing_key_add(users.store(), **stated, by=who, notice=notice)
    return {"success": True, "command": "signing-key-add", **added, "note": _compare(added), "telegram": _told(notice)}


def _until(key: dict[str, Any]) -> str:
    return f"until {key['expires_at']}" if key["expires_at"] else "with no expiry"


def _compare(key: dict[str, Any]) -> str:
    return (f"compare the fingerprint {key['fingerprint']} with the one `dbabrain mcp signer-show` shows on the person's "
            "machine - one that differs is not their key: end it with `dbabrain mcp signing-key-revoke --key "
            f"{key['signing_key_id']}`.")


def signing_key_rotate(users: NodeUsers, admin: Admin, request: dict[str, Any]) -> dict[str, Any]:
    """A new pair in the place of a live key: the new one is kept and the old one ends in one change, so the person's
    machine is never left with no key, nor with two."""
    stated = _stated(request, SIGNING_KEY_ROTATE_FIELDS, "signing-key-rotate")
    _hold(users, _after(users), admin["account"])
    who = by_whom()
    notice = users.notice(lambda key: f"signing key '{key['label']}' of user {key['user_id']} rotated by {who}: "
                                      f"{key['replaces_fingerprint']} ended, {key['fingerprint']} added, {_until(key)}.")
    key = mcp_signing.signing_key_rotate(users.store(), stated.pop("signing_key_id"), **stated, by=who, notice=notice)
    return {"success": True, "command": "signing-key-rotate", **key, "note": _compare(key), "telegram": _told(notice)}


def signing_key_revoke(users: NodeUsers, admin: Admin, signing_key_id: str) -> dict[str, Any]:
    """End a signing key for good - a machine lost, or a key somebody else may hold."""
    _hold(users, _after(users), admin["account"])
    who = by_whom()
    notice = users.notice(lambda ended: f"signing key '{ended['label']}' ({ended['fingerprint']}) of user "
                                        f"{ended['user_id']} revoked by {who}.")
    ended = mcp_signing.signing_key_revoke(users.store(), signing_key_id, by=who, notice=notice)
    return {"success": True, "command": "signing-key-revoke", **ended, "telegram": _told(notice)}


def user_list(users: NodeUsers) -> dict[str, Any]:
    """Every user with their tie and their tunnel key lifetime - and whether the set holds (a set that does not runs
    no relayed call: its why is said here, to the admin, never to a caller)."""
    raw = R.users_and_roles(users.store())
    try:
        held = users.proposed(set_document(raw))
        # The set runs; what gives its user nothing is said to the admin all the same.
        why = " ".join(item.said for item in held.beyond_level)
    except Exception as exc:  # noqa: BLE001 - said, so the admin can put it right
        held, why = None, str(exc)
    try:
        settings = users.settings()
    except Exception:  # noqa: BLE001 - the why above says it
        settings = None
    listed = []
    for user in raw["users"]:
        seconds = _seconds(users, user["user_id"], held) if held is not None else {
            "stated": users.stated_seconds(user, settings), "effective": NOT_YET_ANSWERED}
        listed.append({**{k: v for k, v in user.items() if k != "binding_id"},
                       "is_admin": bool(held and held.user_by_id(user["user_id"]).is_admin),
                       "tunnel_key_seconds": seconds})
    return {"success": True, "command": "user-list", "holds": held is not None, "why": why, "users": listed,
            "roles": [role["role_id"] for role in raw["roles"]]}


__all__ = ["COMMANDS", "NOT_YET_ANSWERED", "Refused", "WRITING", "add_arguments", "handle", "read_request",
           "registered_admin", "run"]
