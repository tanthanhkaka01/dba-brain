"""A node's registration certificate - read and checked offline (2.3 A8).

The operator, 2026-12-17: *a node must register with dbabrain.dev before anyone's MCP account is added to it*, and
*the invite names the node_id - unique, made by dbabrain, never repeated*. A node makes its node_id once (a UUID,
kept in its runtime store, which the master and the worker share - never in ``data/``, which a deploy copies to
another machine) and registers it at ``POST /node/register`` with its node token. dbabrain.dev answers a certificate signed with the key that signs
frame passes (``connector/worker/src/key-token.ts``, ``signRegistration``), under its own prefix ``dbbr1`` - never
read as a key (``dbbk1``) or a pass (``dbbf1``)::

    dbbr1.<payload, base64url JSON>.<Ed25519 signature of "dbbr1.<payload>", base64url>
    payload: {v, node_id, admin_account, node (SHA-256 of the node token), registered_at,
              cert_id, issued_at, valid_until, tunnel_key_seconds, tunnel_key_max_seconds, contact_seconds, skid}

The operator's order (2026-12-17): *first the admin registers the node with dbabrain.dev, registering the admin
email with it; only after that can other emails register to that same node.* The admin is the account the node
token belongs to (one email, plan 1.4). A certificate holds for this node only while all of these hold: the signature
is a key this release ships, its ``node_id`` is this node's, its ``admin_account`` the account this node was linked
for, and its ``node`` the SHA-256 of
the node token this node holds now - a relink (a new token) makes it another token's until the node registers
again - and ``valid_until`` is still ahead. The certificate is the key to the node's premium features (the operator,
2026-12-17): 14 days, rotated by registering again, no automatic renewal. Pure: no I/O, ``now`` is given.

**Contact with dbabrain.dev** (the operator, 2026-12-17: *dbabrain is a tool for DBAs - everything must be exact: no
exceptions, no fallback*): a certificate alone is not enough - revoked or superseded is dbabrain.dev's to say, so the
node must have had a successful contact with dbabrain.dev within ``N`` seconds. The proof is dbabrain.dev's **signed**
answer to ``GET /node/status``, kept as received in the node's runtime store, sealed with the store's passphrase
(``db.node_certificate``) - never a plain file, which anyone on the machine could edit - under its own prefix
``dbbs1``, signed with the same keys::

    dbbs1.<payload, base64url JSON>.<Ed25519 signature of "dbbs1.<payload>", base64url>
    payload: {v: 1, skid, node_id, node (SHA-256 of the node token), cert_id, state, checked_at (Unix seconds)}

``N`` is dbabrain.dev's policy, signed into the certificate as ``contact_seconds`` (a whole number of seconds, 1 or
more - plan 0b item 16, the operator 2026-12-17: *it should be only usable, never changed or set*): until then the
node's admin stated it (``dbabrain mcp contact-set``, removed), and an admin who can set N can set it so large that the
contact check means nothing. The node reads ``N`` from the verified certificate and from nowhere else - no default, no
other source: a certificate that carries none, or one that is not a whole number of seconds, 1 or more, is not valid,
and the refusal names ``dbabrain mcp register`` for a current one. There is no "last answer stands": an answer older
than ``N`` opens nothing, whatever it said.

**dbabrain.dev's address** (the operator, 2026-12-17: *a signed record, not a constant*) is the node's server record,
under its own prefix ``dbbu1`` and signed with the same keys - handed with the node token at the link and again with
each certificate, and read again (:func:`verify_server_record`) before every call the node makes to dbabrain.dev::

    dbbu1.<payload, base64url JSON>.<Ed25519 signature of "dbbu1.<payload>", base64url>
    payload: {v: 1, skid, server (an https origin), node (SHA-256 of the node token), issued_at (Unix seconds)}

**Where they live** (the operator, 2026-12-17: *one place, not two*): the node token, the linked account, the server
record, the certificate (and ``N`` in it) and the signed status are one row of the runtime store beside the node_id, sealed with
the store's passphrase (``db.node_certificate``) - until 2.3 they were five refs of the secret file and the node_id
a row of the store.

**The gate** (plan ``audits/20261217_plan_mcp_users_levels_grants.md`` 0b, item 10; the operator: *a node not
registered does not run them at all*): :func:`certificate_standing` says where the node's certificate stands and
:func:`may_run` whether a premium feature (``lib.dbabrain_key.FEATURES``) may run on it - the only answer to that
question since 2.3. The dbabrain key decides nothing there any more; it only links a node the first time
(``lib.dbabrain_key.link_gate_here``). The node's facts - all in its store - are read above ``lib``
(``db.node_certificate``) and handed in.

**The data key** (2.4.0.1, layer 2 - the operator, 2026-12-18: *every registered node gets its data key*): since then
a certificate carries ``data_key: {dkid, recipient, wrapped}`` - a key wrapped with age to the node's data recipient,
which signs the catalog facts a restore acts on (``lib.data_signature``). A certificate that carries none, or one whose
key the node's keyring does not hold (``db.data_keys``, kept at ``dbabrain mcp register`` after it was opened and held to
its dkid), opens nothing: ``no_data_key``. It also says the build the node stated (``build: {digest, version}``) -
recorded by dbabrain.dev, never a reason to refuse (the operator, 2026-12-18: *record the build only*).
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from dbabrain.lib import errors
from dbabrain.lib.dbabrain_key import FEATURES, SIGNING_PUBLIC_KEYS, Decision, _unb64, _verb, _verify, https_origin, iso_utc
from dbabrain.lib.frame_pass import sha256_hex

PREFIX = "dbbr1"
#: The prefix of a signed status - never read as a certificate (``dbbr1``), a key (``dbbk1``), a pass (``dbbf1``) or a
#: server record (``dbbu1``).
STATUS_PREFIX = "dbbs1"
#: The prefix of dbabrain.dev's signed word on its own address for one node token - never read as any of the others.
SERVER_PREFIX = "dbbu1"
#: What a node with no server record, or one that does not hold, is told to run - never a default address instead.
RELINK = "`dbabrain mcp connect --relink`"
#: The states a signed status may carry; any other is refused, never read as active.
STATUS_STATES = ("active", "expired", "revoked", "none")
#: dbabrain.dev is asked once every ``N // CONTACT_TRIES`` seconds (``N``: the certificate's ``contact_seconds``): an ask
#: that fails has three more tries before the last signed answer is ``N`` old. One number for whoever asks - the
#: scheduler's watch (``jobs.key_watch``) and a running relay (``mcp.relay.contact_due``).
CONTACT_TRIES = 4
#: What renews a certificate - said in every refusal and every warning.
REGISTER = ("the node's admin runs `dbabrain mcp register` (and again before each certificate's term ends - "
            "14 days at most, dbabrain.dev's policy)")


class RegistrationInvalid(errors.Refused):
    """The certificate does not hold for this node now - the reason is said."""


def _signed(text: str, prefix: str, what: str, public_keys: Mapping[str, str] | None) -> dict[str, Any]:
    keys = SIGNING_PUBLIC_KEYS if public_keys is None else public_keys
    parts = str(text or "").strip().split(".")
    if len(parts) != 3 or parts[0] != prefix:
        raise RegistrationInvalid(f"no {what}")
    try:
        payload = json.loads(_unb64(parts[1]))
        signature = _unb64(parts[2])
    except (ValueError, TypeError) as exc:
        raise RegistrationInvalid(f"the {what} cannot be read") from exc
    if not isinstance(payload, dict):
        raise RegistrationInvalid(f"the {what} cannot be read")
    public = keys.get(str(payload.get("skid") or ""))
    if not public or not _verify(public, signature, f"{parts[0]}.{parts[1]}".encode()):
        raise RegistrationInvalid(f"the {what} is not signed by dbabrain.dev")
    return payload


def signed_payload(text: str, *, public_keys: Mapping[str, str] | None = None) -> dict[str, Any]:
    """The payload of a certificate dbabrain.dev signed - nothing about whose it is or its term yet."""
    return _signed(text, PREFIX, "registration certificate", public_keys)


def signed_status(text: str, *, public_keys: Mapping[str, str] | None = None) -> dict[str, Any]:
    """The payload of a ``GET /node/status`` answer dbabrain.dev signed (``dbbs1``) - nothing about whose it is yet."""
    payload = _signed(text, STATUS_PREFIX, "signed status from dbabrain.dev", public_keys)
    if payload.get("v") != 1:
        raise RegistrationInvalid("the signed status from dbabrain.dev is not one this release reads")
    return payload


def verify_server_record(text: str, *, node_token: str, server: str | None = None,
                         public_keys: Mapping[str, str] | None = None) -> dict[str, Any]:
    """The payload of dbabrain.dev's server record when it holds for ``node_token`` - else :class:`RegistrationInvalid`
    saying why, and naming :data:`RELINK`. Holds only while: the prefix is ``dbbu1`` exactly, the signature is a key this
    release ships (by ``skid``), ``v`` is 1, ``node`` is the SHA-256 of the node token held now, ``server`` is an https
    origin and - when ``server`` is given (the address just called, at the link and at a registration) - that very
    origin. Its ``server`` comes back as the origin, the address every later call is made to. Pure."""
    if not str(text or "").strip():
        raise RegistrationInvalid(f"this node holds no server record from dbabrain.dev - link it again with {RELINK}")
    try:
        payload = _signed(text, SERVER_PREFIX, "server record from dbabrain.dev", public_keys)
    except RegistrationInvalid as exc:
        raise RegistrationInvalid(f"{exc} - link this node again with {RELINK}") from None
    if payload.get("v") != 1:
        raise RegistrationInvalid(f"the server record from dbabrain.dev is not one this release reads - link this "
                                  f"node again with {RELINK}")
    issued = payload.get("issued_at")
    if not isinstance(issued, int) or isinstance(issued, bool):
        raise RegistrationInvalid(f"the server record from dbabrain.dev states no moment it was made - link this node "
                                  f"again with {RELINK}")
    if not node_token or payload.get("node") != sha256_hex(node_token):
        raise RegistrationInvalid(f"the server record from dbabrain.dev is for another node token - link this node "
                                  f"again with {RELINK}")
    try:
        origin = https_origin(payload.get("server"))
    except ValueError as exc:
        raise RegistrationInvalid(f"the server record from dbabrain.dev names no https origin ({exc}) - link this "
                                  f"node again with {RELINK}") from None
    if server is not None:
        try:
            called = https_origin(server)
        except ValueError:
            called = str(server)
        if origin != called:
            raise RegistrationInvalid(f"the server record from dbabrain.dev names {origin}, and this node called "
                                      f"{called} - refused")
    return {**payload, "server": origin}


def bound_keys(text: str, *, node_token: str, public_keys: Mapping[str, str] | None = None) -> dict[str, str]:
    """The one signing key this node is bound to: ``{skid: public}`` of the key that signed its server record.

    The operator, 2026-12-22 (ORD 577): *dbabrain MCP has two addresses with at least two private keys; a request of
    one must never be mixed with the other's, and if it strays the node refuses it too - the key and the address are
    wrong*. A release ships the public half of every signing key in use, and until 2.7.0.62 any of them was taken:
    a certificate, a status or a pass of the other service would have held on this node. So whatever a linked node
    reads after its link - its certificate, dbabrain.dev's status, every pass - is read with this one key alone, and
    another key of the release is refused exactly as an unknown one is. Only a relink by the admin gives another."""
    skid = str(verify_server_record(text, node_token=node_token, public_keys=public_keys).get("skid") or "")
    keys = SIGNING_PUBLIC_KEYS if public_keys is None else public_keys
    return {skid: keys[skid]}


def server_of(text: str, *, node_token: str, public_keys: Mapping[str, str] | None = None) -> str:
    """dbabrain.dev's address for this node: the stored server record verified now (:func:`verify_server_record`)."""
    return str(verify_server_record(text, node_token=node_token, public_keys=public_keys)["server"])


def contact_seconds_of(payload: Mapping[str, Any]) -> int:
    """``N`` as dbabrain.dev signed it into the certificate's payload (``contact_seconds``): a JSON integer, 1 or more -
    else :class:`RegistrationInvalid` (its text a predicate of the certificate) naming ``dbabrain mcp register``. The
    one source of ``N``: a certificate made before 2.3 carries none and is not valid, never read with a default."""
    said = payload.get("contact_seconds") if isinstance(payload, Mapping) else None
    if said is None:
        raise RegistrationInvalid("carries no contact window from dbabrain.dev (contact_seconds) - the admin gets a "
                                  "current certificate with `dbabrain mcp register`")
    if not isinstance(said, int) or isinstance(said, bool) or said < 1:
        raise RegistrationInvalid(f"carries a contact window that is not a whole number of seconds, 1 or more "
                                  f"({str(said)[:20]!r}) - the admin gets a current certificate with "
                                  "`dbabrain mcp register`")
    return said


def status_verdict(status_text: str, *, node_id: str, token_sha256: str, cert_id: str, now: float,
                   contact_seconds: int, public_keys: Mapping[str, str] | None = None) -> tuple[str, str]:
    """``(state, reason)`` of the kept signed status for the certificate held (``cert_id``): ``active`` only when it is
    dbabrain.dev's signature, for this node_id and this node token, about this very certificate, says ``active``, and
    was signed no more than ``contact_seconds`` before ``now``. Every other answer is a refusal with its reason - an
    unknown state, another certificate's id, an old answer: never read as active. Pure."""
    if not str(status_text or "").strip():
        return "contact", ("has no signed answer from dbabrain.dev kept on this node - it is asked by the "
                           "scheduler's watch, `dbabrain mcp register` and `dbabrain mcp connect`")
    try:
        status = signed_status(status_text, public_keys=public_keys)
    except RegistrationInvalid as exc:
        return "contact", f"cannot be confirmed - {exc}"
    checked = status.get("checked_at")
    if not isinstance(checked, int) or isinstance(checked, bool):
        return "contact", "cannot be confirmed - dbabrain.dev's signed status states no moment it was made"
    if str(status.get("node_id") or "") != node_id:
        return "contact", f"cannot be confirmed - dbabrain.dev's signed status is for node_id {status.get('node_id') or '(none)'}"
    if not token_sha256 or status.get("node") != token_sha256:
        return "contact", "cannot be confirmed - dbabrain.dev's signed status is for another node token"
    said = str(status.get("state") or "")
    when = datetime.fromtimestamp(checked, timezone.utc)
    at = f" (dbabrain.dev, {iso_utc(when)})"
    if said not in STATUS_STATES:
        return "invalid", f"has a state dbabrain.dev said that this release does not know ({said[:40]!r}){at}"
    live = str(status.get("cert_id") or "")
    if said == "revoked":
        return "revoked", f"was revoked{at}"
    if said == "none":
        return "revoked", f"is not live on dbabrain.dev - it holds no registration of this node{at}"
    if live != cert_id:
        return "superseded", f"was superseded - dbabrain.dev holds {live or 'none'} live, not this one{at}"
    if said == "expired":
        return "expired", f"expired{at}"
    age = now - checked
    if age > contact_seconds:
        return "contact", (f"was last confirmed by dbabrain.dev at {iso_utc(when)}, {int(age)} s ago - more than the "
                           f"{contact_seconds} s the certificate allows without contact (dbabrain.dev's, signed into "
                           "it); dbabrain.dev is asked again by the scheduler's watch, `dbabrain mcp register` and "
                           "`dbabrain mcp connect`")
    return "active", ""


def verify_certificate(text: str, *, node_id: str, token_sha256: str, now: float,
                       public_keys: Mapping[str, str] | None = None) -> dict[str, Any]:
    """The certificate's payload when it is this node's key now; else :class:`RegistrationInvalid` with the reason.

    The operator, 2026-12-17: the registration certificate is THE key to dbabrain's premium features on its node,
    lives 14 days and is rotated by registering again. Holds only while: the signature is a key this release ships,
    the node_id is this node's, the token hash is the node token it holds now (a relink makes it another token's), it
    carries the contact window dbabrain.dev signed (:func:`contact_seconds_of`), and ``now`` is before
    ``valid_until``. Superseded or revoked is dbabrain.dev's to say (``GET /node/status``) - not
    knowable offline. Pure: ``now`` is given."""
    payload = signed_payload(text, public_keys=public_keys)
    if not node_id or str(payload.get("node_id") or "") != node_id:
        raise RegistrationInvalid("the registration is for another node_id")
    if not token_sha256 or payload.get("node") != token_sha256:
        raise RegistrationInvalid("the registration is for another node token (a relink) - run `dbabrain mcp register`")
    valid_until = payload.get("valid_until")
    if not isinstance(valid_until, int | float) or isinstance(valid_until, bool):
        raise RegistrationInvalid("the registration certificate has no term - run `dbabrain mcp register` for a new one")
    try:
        contact_seconds_of(payload)
    except RegistrationInvalid as exc:
        raise RegistrationInvalid(f"the registration certificate {exc}") from None
    if now >= valid_until:
        raise RegistrationInvalid("the registration certificate has expired - the admin renews it with "
                                  "`dbabrain mcp register`")
    return payload


def check_certificate(certificate: str, *, node_id: str, account: str, node_token: str, now: float,
                      public_keys: Mapping[str, str] | None = None) -> dict[str, Any]:
    """:func:`verify_certificate` for the node token itself, and the admin the account this node was linked for."""
    payload = verify_certificate(certificate, node_id=node_id, token_sha256=sha256_hex(node_token) if node_token else "",
                                 now=now, public_keys=public_keys)
    if not account or str(payload.get("admin_account") or "").lower() != account.lower():
        raise RegistrationInvalid(f"the registration's admin is {payload.get('admin_account')}, and this node is linked "
                                  f"for {account.lower() or 'no account'}")
    return payload


def check_registration(certificate: str, *, node_id: str, account: str, node_token: str, now: float, status: str,
                       public_keys: Mapping[str, str] | None = None) -> dict[str, Any]:
    """The full check (the operator, 2026-12-17): :func:`check_certificate` offline, then the contact - the kept signed
    status about this certificate, ``active``, within ``N`` (the certificate's own ``contact_seconds``).
    What a node asks before it adds anyone (``dbabrain mcp`` user commands) or relays a call: the payload, or
    :class:`RegistrationInvalid` with the reason - revoked, superseded, no contact within N, no N in the certificate."""
    payload = check_certificate(certificate, node_id=node_id, account=account, node_token=node_token, now=now,
                                public_keys=public_keys)
    window = contact_seconds_of(payload)  # verify_certificate has refused a certificate without one
    state, reason = status_verdict(status, node_id=node_id, token_sha256=sha256_hex(node_token),
                                   cert_id=str(payload.get("cert_id") or ""), now=now, contact_seconds=window,
                                   public_keys=public_keys)
    if state != "active":
        raise RegistrationInvalid(f"the registration certificate {reason}")
    return payload


# --------------------------------------------------------------------------- #
# The gate: may a premium feature run on this certificate (2.3, plan 0b item 10)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class CertificateStanding:
    """Where the node's registration certificate stands at one moment."""

    #: none, invalid, another_node, expired, admin, contact, revoked, superseded, no_data_key, active
    state: str
    reason: str
    payload: Mapping[str, Any] | None = None
    #: Days to ``valid_until`` (negative once past) - None without a readable certificate.
    days_left: float | None = None

    @property
    def cert_id(self) -> str:
        return str((self.payload or {}).get("cert_id") or "")

    @property
    def admin_account(self) -> str:
        return str((self.payload or {}).get("admin_account") or "")

    @property
    def valid_until(self) -> datetime | None:
        moment = (self.payload or {}).get("valid_until")
        if not isinstance(moment, int | float) or isinstance(moment, bool):
            return None
        return datetime.fromtimestamp(moment, timezone.utc)

    def describe(self) -> dict[str, Any]:
        out: dict[str, Any] = {"state": self.state, "reason": self.reason}
        if self.payload is not None:
            out.update({"cert_id": self.cert_id, "admin_account": self.admin_account, "node_id":
                        str(self.payload.get("node_id") or "")})
            if self.valid_until is not None:
                out["valid_until"] = iso_utc(self.valid_until)
        if self.days_left is not None:
            out["days_left"] = round(self.days_left, 2)
        return out


def admin_why(users: Any, account: str, admin_level: int) -> str:
    """'' when ``account`` is tied to an active admin user of the store's users (``db.mcp_requests.users_and_roles``
    rows: ``account``, ``active``, ``level``); else why not. The certificate names its admin; the store says whether
    that person is still one - a removed or switched-off admin's certificate opens nothing."""
    wanted = str(account or "").strip().lower()
    if not wanted:
        return "the certificate names no admin"
    user = next((item for item in users or [] if isinstance(item, Mapping)
                 and str(item.get("account") or "").strip().lower() == wanted), None)
    if user is None:
        return "no user of the store is tied to that email"
    if not bool(user.get("active")):
        return f"user {user.get('user_id')} is switched off"
    try:
        level = int(user.get("level"))
    except (TypeError, ValueError):
        level = -1
    if level < int(admin_level):
        return f"user {user.get('user_id')} is level {level}, below the admin level {admin_level}"
    return ""


def data_key_why(payload: Mapping[str, Any], data_key_ids: Collection[str]) -> str:
    """'' when the certificate carries a data key and the node's keyring holds it (by dkid); else why not - a
    sentence that follows "this node's registration certificate"."""
    data_key = payload.get("data_key")
    if not isinstance(data_key, Mapping):
        said = str(payload.get("data_key_why") or "").strip()
        return f"carries no data key ({said or 'dbabrain.dev gave no reason'})"
    dkid = str(data_key.get("dkid") or "")
    if not dkid or dkid not in data_key_ids:
        return f"carries data key {dkid or '(no dkid)'}, which this node's keyring does not hold"
    return ""


def certificate_standing(text: str | None, *, node_id: str, token_sha256: str, linked_account: str, admin_why: str,
                         now: datetime, data_key_ids: Collection[str], status: str = "", unreadable: str = "",
                         public_keys: Mapping[str, str] | None = None) -> CertificateStanding:
    """The certificate's standing: offline (signature, this node's node_id and current token, ``valid_until``, the
    contact window ``N`` dbabrain.dev signed into it - none, or not a whole number of seconds, 1 or more: ``invalid``),
    its admin (the node's linked account, an active admin user of the store - ``admin_why`` '' when so), then the
    contact with dbabrain.dev: ``status``, the kept signed ``GET /node/status`` answer, must be about **this**
    certificate, say ``active`` and be no older than ``N`` - :func:`status_verdict`. Last, its data key: one the
    keyring holds, by dkid (``data_key_ids`` - no default: a caller that does not say what the keyring holds is not
    told the gate is open; :func:`data_key_why`). ``unreadable`` is why the node's facts could not be read (the store
    did not open): a certificate is then not judged, and refused."""
    if not str(text or "").strip():
        return CertificateStanding("none", "no registration certificate on this node")
    if unreadable:
        return CertificateStanding("invalid", unreadable)
    try:
        payload = signed_payload(str(text), public_keys=public_keys)
    except RegistrationInvalid as exc:
        said = str(exc)
        return CertificateStanding("invalid", said.removeprefix("the registration certificate ")
                                   if said.startswith("the registration certificate ") else "is not one dbabrain.dev made")
    said_node = str(payload.get("node_id") or "")
    if not node_id or said_node != node_id:
        return CertificateStanding("another_node", f"is for node_id {said_node or '(none)'}, not this node's "
                                   f"{node_id or '(none in its store)'}", payload)
    if not token_sha256 or payload.get("node") != token_sha256:
        return CertificateStanding("another_node", "is for another node token - this node was linked again since",
                                   payload)
    standing = CertificateStanding("active", "", payload)
    until = standing.valid_until
    if until is None:
        return CertificateStanding("invalid", "has no term", payload)
    days_left = (until - now).total_seconds() / 86400
    try:
        window = contact_seconds_of(payload)
    except RegistrationInvalid as exc:
        return CertificateStanding("invalid", str(exc), payload, days_left)
    if now >= until:
        return CertificateStanding("expired", f"expired at {iso_utc(until)}", payload, days_left)
    admin = standing.admin_account.lower()
    linked = str(linked_account or "").strip().lower()
    if not linked or admin != linked:
        return CertificateStanding("admin", f"names admin {admin or '(none)'}, and this node is linked for "
                                   f"{linked or 'no account'}", payload, days_left)
    if admin_why:
        return CertificateStanding("admin", f"names admin {admin}, who is not an active admin of this node "
                                   f"({admin_why})", payload, days_left)
    state, reason = status_verdict(status, node_id=node_id, token_sha256=token_sha256, cert_id=standing.cert_id,
                                   now=now.timestamp(), contact_seconds=window, public_keys=public_keys)
    if state != "active":
        return CertificateStanding(state, reason, payload, days_left)
    missing = data_key_why(payload, data_key_ids)
    if missing:
        return CertificateStanding("no_data_key", missing, payload, days_left)
    return CertificateStanding("active", f"valid until {iso_utc(until)}", payload, days_left)


def may_run(standing: CertificateStanding, feature: str) -> Decision:
    """May ``feature`` run now - the one answer every gated command asks (``db.node_certificate.gate_here``, the
    scheduler's ``jobs.key_gate``). Only an ``active`` certificate opens a premium feature; there is no grace.

    No exception for a restore a person asks for either (the operator, 2026-12-17: *block it too* - the key's 1.0.0
    rule let an asked-for restore go on, said CRITICAL): the admin registers the node, then restores. A feature
    outside ``lib.dbabrain_key.FEATURES`` is not gated and always runs."""
    if feature not in FEATURES:
        return Decision(True, "ok", "")
    if standing.state == "active":
        return Decision(True, "ok", "", state=standing.state)
    what = FEATURES[feature]
    why = f"this node's registration certificate {standing.reason}" if standing.state != "none" else (
        "this node holds no registration certificate from dbabrain.dev")
    if standing.state == "none":
        return Decision(False, "warning", f"{what} {_verb(feature, 'need', 'needs')} this node's registration "
                        f"certificate - {why}; {REGISTER}", state=standing.state)
    return Decision(False, "critical", f"{what} stopped: {why} - {REGISTER}", state=standing.state)


def warning_due(standing: CertificateStanding, warn_days: int | None) -> bool:
    """Inside the window before ``valid_until`` the admin is warned (once a day - the watch keeps the day):
    ``warn_days`` is ``mcp_tools.json``'s ``certificate_warn_days``; None says nothing."""
    return (warn_days is not None and standing.state == "active" and standing.days_left is not None
            and standing.days_left <= warn_days)
