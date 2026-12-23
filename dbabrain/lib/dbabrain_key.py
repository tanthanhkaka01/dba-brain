"""A dbabrain key, read offline - what links a node to dbabrain.dev the first time (1.0.0, plan K2; 2.3).

**Since 2.3 the key opens no premium feature** (the operator, 2026-12-17, plan
``audits/20261217_plan_mcp_users_levels_grants.md`` 0b item 10: *the node's key, with the admin email, is the key
that runs the premium features*; *a node not registered does not run them at all*). Reports, backup / restore, SRE,
the MCP tools that change something and the assistant are decided by the node's registration certificate
(``lib.node_registration.may_run``, read by ``db.node_certificate.gate_here``) - whatever key the node holds. The key
stays what links a node to dbabrain.dev (``dbabrain mcp connect``, :func:`link_gate_here`, :data:`LINK_FEATURE`):
the node must be linked before its admin can register it. What follows is the key's rule as 1.0.0 wrote it; where it
says "a gated feature", read "linking" since 2.3.

The operator, 2026-11-21 (translated): *dbabrain needs the email verified through dbabrain.dev and a
key issued for a term; when it ends a new key is fetched* - and *without a key dbabrain still does
the metrics and the instant alerts, but no reports, no backup / restore*. The plan is
``audits/20261121_plan_dbabrain_key_and_ai_relay.md``.

A key is a token dbabrain.dev signs (``connector/worker/src/key-token.ts`` - the same format; both
sides are tested against ``tests/fixtures/dbabrain_key_vector.json``)::

    dbbk1.<payload, base64url JSON>.<Ed25519 signature of "dbbk1.<payload>", base64url>

dbabrain ships the public half of the signing key (:data:`SIGNING_PUBLIC_KEYS`), so the signature
and the term are checked here with no network: a node off the internet still knows its key.

Since 2.3 the payload carries ``srv`` - the https origin of the dbabrain.dev that signed it (the operator,
2026-12-17: *dbabrain.dev's address is a signed record, not a constant*). Linking goes there and nowhere else
(:func:`link_server`); a key without it was issued before and links nothing - a new key is asked for.

The rules, pure:

* **no key, or not one dbabrain.dev signed** - a gated feature (:data:`FEATURES`) does not run; it
  says once what is missing and how to get it. Everything else (metrics, instant alerts, SLA, SQL
  tasks, the scheduler) runs with no key at all;
* **the term** (14 days; the operator's own account 365): warnings 14, 7, 3 and 1 day(s) before its
  end (:data:`WARN_DAYS`, the last day CRITICAL) - only the steps shorter than the key's own term, so a
  14-day key is not warned on the day it is issued (the operator, 2026-11-21, after the worker's first
  hour on 1.0.0: its new key warned at once);
* **no grace** (the operator, 2026-12-17: *everything must be exact: no exceptions, no fallback*): from the end of
  its term the link is refused - until 2.3 a key had three more days, and an asked-for run went on after them;
* **revoked**, learnt at the daily online check: refused as an ended key. A check that failed (no network,
  dbabrain.dev down) is not a revocation.

dbabrain is open source: a check here can be removed by whoever runs a modified copy. The signature
stops forged keys, not patched code; what cannot be patched away is dbabrain.dev's own check of the
key (the AI relay, the public connector).

``cryptography`` is imported where the signature is checked, as ``secret_text`` does.
"""

from __future__ import annotations

from dbabrain.lib.secret_text import resolve_key as resolve_store_key

import base64
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from dbabrain.lib import errors

PREFIX = "dbbk1"
#: The secret-store ref the node keeps its key under - a bearer credential for the AI relay, so
#: never a file in clear, never in an image, never on an argv.
KEY_REF = "DBABRAIN_KEY"
#: Days before the end a warning is said - once each; the last one CRITICAL (D1).
WARN_DAYS = (14, 7, 3, 1)

#: What a key unlocks (plan §2, D2/D3) - the names are the Worker's (``FREE_FEATURES``).
FEATURES: dict[str, str] = {
    "reports": "the reports and the console's report pages",
    "backup_restore": "backups and restores",
    "sre": "the SRE commands",
    # 2.2.0 (ORD 535 B6): said "the MCP server (local and the dbabrain.dev connector)", read as every MCP tool -
    # yet the read-only tools of `mcp serve` answer with no key (1.1.0); the gate holds only these two.
    # 2.3: the connector's link is the key's own (LINK_FEATURE); this name is the MCP tools that change something,
    # decided by the node's registration certificate like the rest.
    "mcp": "the MCP tools that change something",
    "assistant": "the assistant (with your own Anthropic key)",
    "ai_relay": "the AI through dbabrain.dev",
}

#: The features named in the singular, for the verb beside them (1.5.0, 1.471: "the AI through
#: dbabrain.dev need a dbabrain key", a new install's walk).
SINGULAR_FEATURES = frozenset({"assistant", "ai_relay", "mcp_link"})

#: What the key still decides (2.3): linking this node to dbabrain.dev - ``dbabrain mcp connect``, the scheduled
#: ``mcp connect --wait-for-link`` and, after it, ``mcp register``. A node must be linked before it can register, so
#: linking cannot wait for the certificate. Checked against the key's plan feature ``mcp`` (the Worker's name).
LINK_FEATURE = "mcp_link"
LINK_WHAT = "linking this node to dbabrain.dev (`dbabrain mcp connect`)"
_LINK_PLAN_FEATURE = "mcp"
#: Said where a premium feature is asked of the key: since 2.3 the certificate decides it, never the key.
NOT_THE_KEYS = ("this node's registration certificate, not a dbabrain key - the node's admin runs "
                "`dbabrain mcp register`")


def _verb(feature: str, plural: str, singular: str) -> str:
    return singular if feature in SINGULAR_FEATURES else plural

#: The signing keys whose keys this release accepts: skid -> the raw Ed25519 public key (base64url,
#: a JWK's ``x``). The skid is the first 16 hex of the SHA-256 of the raw key, so it cannot name
#: another key. A new signing key is added here - an old one is kept while its keys can be live.
SIGNING_PUBLIC_KEYS: dict[str, str] = {
    # The first, made 2026-11-21 for the Worker at mcp.dbabrain.dev. Its private half is the Worker's
    # secret KEY_SIGNING_JWK and an offline copy in the master's gitignored .secret/ - never a node's
    # secret store, which a deploy copies to the worker (the operator: dbabrain.dev's keys stay there).
    "787d82afaa9608f3": "FNLvesDgRbOtCxSG57RiNuylcRsYxawsW41DKRCOTCY",
    # The second, made 2026-12-22 (2.7.0.62, ORD 577) for a service apart from the first, with nodes of its own. A node is
    # bound to the one that signed its link and takes nothing signed by the other (``node_registration.bound_keys``).
    "b4a2be9754195e65": "j_R5mlp8fNbtBzjDJVA7dn2lhUnNZCkPZWgzm49kNog",
}

#: dbabrain.dev's address is never a constant here (plan 0b.15, the operator 2026-12-17): it is what a record
#: dbabrain.dev signed says - a key's ``srv`` (:attr:`DbabrainKey.server`, where the node links) and, once linked, the
#: node's server record (``dbbu1``, ``lib.node_registration.verify_server_record``) for every later call. A key with
#: no ``srv`` links nothing (:func:`link_server`); ``dbabrain key-request`` is told the address in its request.

#: How to get one, said wherever a gated feature is refused.
HOW_TO_GET = ("run `dbabrain key-request` with dbabrain.dev's https address as its \"server\" (an email sign-in on "
              "dbabrain.dev, free)")


class KeyInvalid(errors.RequestError):
    """The text is not a dbabrain key dbabrain.dev signed."""


@dataclass(frozen=True)
class DbabrainKey:
    kid: str
    email: str
    plan: str
    features: tuple[str, ...]
    issued_at: datetime
    expires_at: datetime
    node: str
    skid: str
    #: ``srv``: the https origin of the dbabrain.dev that signed it - where this key links a node. '' on a key issued
    #: before 2.3, which therefore links nothing (:func:`link_server`).
    server: str = ""

    def describe(self) -> dict[str, Any]:
        return {
            "kid": self.kid, "email": self.email, "plan": self.plan, "features": list(self.features),
            "issued_at": iso_utc(self.issued_at), "expires_at": iso_utc(self.expires_at),
            "node": self.node, "srv": self.server,
        }


def iso_utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def skid_of(public_x: str) -> str:
    return hashlib.sha256(_unb64(public_x)).hexdigest()[:16]


def https_origin(text: Any) -> str:
    """``text`` as an https origin - ``https://host[:port]``, lower case, nothing after it - or :class:`ValueError`
    saying why. dbabrain.dev's address is only ever what a signed record says, and a record naming a path, a query, a
    user or plain http is refused rather than cut down to an origin: an address read in two ways is two addresses."""
    from urllib.parse import urlsplit

    said = str(text if text is not None else "").strip()
    if not said:
        raise ValueError("no address")
    try:
        parts = urlsplit(said)
        port = parts.port
    except ValueError as exc:
        raise ValueError(f"{said[:80]!r} is not an address ({exc})") from None
    if parts.scheme.lower() != "https":
        raise ValueError(f"{said[:80]!r} is not https")
    if not parts.hostname or parts.username is not None or parts.password is not None:
        raise ValueError(f"{said[:80]!r} names no host, or a user")
    if parts.path not in ("", "/") or parts.query or parts.fragment or said.endswith(("?", "#")):
        raise ValueError(f"{said[:80]!r} is more than an origin")
    host = parts.hostname.lower()
    return f"https://{host}" + (f":{port}" if port is not None else "")


def _verify(public_x: str, signature: bytes, message: bytes) -> bool:
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError as exc:  # pragma: no cover - cryptography is a core dependency
        raise errors.NotConfigured("The 'cryptography' package is required to read a dbabrain key.") from exc
    try:
        Ed25519PublicKey.from_public_bytes(_unb64(public_x)).verify(signature, message)
    except (InvalidSignature, ValueError):
        return False
    return True


def parse_key(token: str, *, public_keys: Mapping[str, str] | None = None) -> DbabrainKey:
    """The key in ``token`` when dbabrain.dev signed it; else :class:`KeyInvalid` saying why.

    The term is not judged here - :func:`standing` does that, with a clock.
    """
    keys = SIGNING_PUBLIC_KEYS if public_keys is None else public_keys
    parts = str(token or "").strip().split(".")
    if len(parts) != 3 or parts[0] != PREFIX:
        raise KeyInvalid("not a dbabrain key")
    try:
        payload = json.loads(_unb64(parts[1]))
        signature = _unb64(parts[2])
    except (ValueError, TypeError) as exc:
        raise KeyInvalid("not a dbabrain key") from exc
    if not isinstance(payload, dict) or payload.get("v") != 1:
        raise KeyInvalid("not a dbabrain key this release reads")
    skid = str(payload.get("skid") or "")
    public_x = keys.get(skid)
    if not public_x or skid_of(public_x) != skid:
        raise KeyInvalid("signed by a key this release does not know - a newer dbabrain may read it")
    if not _verify(public_x, signature, f"{parts[0]}.{parts[1]}".encode("ascii")):
        raise KeyInvalid("the signature does not match - the key was changed")
    server = ""
    if "srv" in payload:
        # Signed, so dbabrain.dev's own word - but one this release cannot read as an origin is no address at all.
        try:
            server = https_origin(payload["srv"])
        except ValueError as exc:
            raise KeyInvalid(f"a signed key whose dbabrain.dev address (srv) is not an https origin: {exc}") from None
    try:
        return DbabrainKey(
            kid=str(payload["kid"]), email=str(payload["sub"]), plan=str(payload["plan"]),
            features=tuple(str(f) for f in payload.get("features") or ()),
            issued_at=datetime.fromtimestamp(int(payload["iat"]), timezone.utc),
            expires_at=datetime.fromtimestamp(int(payload["exp"]), timezone.utc),
            node=str(payload.get("node") or ""), skid=skid, server=server,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise KeyInvalid("a signed key without the fields of one") from exc


#: Said of a key with no ``srv`` wherever it is asked to link.
NO_SERVER = ("this dbabrain key names no dbabrain.dev address (srv) - it was issued before 2.3 and links nothing; "
             "run `dbabrain key-request` for a new key")


def link_server(key: DbabrainKey) -> str:
    """Where ``key`` links a node: its signed ``srv``. :class:`KeyInvalid` for a key that names none - never a
    default address in its place (the operator, 2026-12-17: dbabrain.dev's address is a signed record)."""
    if not key.server:
        raise KeyInvalid(NO_SERVER)
    return key.server


#: An online answer that ends a key now, whatever its term says (``GET /key/status``).
REVOKING_STATES = frozenset({"revoked", "replaced"})


@dataclass(frozen=True)
class KeyStanding:
    """Where a node's key stands at one moment."""

    #: none, invalid, active, ended, revoked
    state: str
    key: DbabrainKey | None
    reason: str
    #: Days to the end of the term (negative once past) - None without a key.
    days_left: float | None = None

    @property
    def warning_due(self) -> int | None:
        """The warning step reached (14, 7, 3, 1) while active - each is said once; None before the first.

        A step as long as the key's whole term or longer is not one: it would be reached the moment the
        key is issued (a 14-day key's first warning is at 7).
        """
        if self.state != "active" or self.days_left is None or self.key is None:
            return None
        term = (self.key.expires_at - self.key.issued_at).total_seconds() / 86400
        reached = [days for days in WARN_DAYS if self.days_left <= days < term]
        return min(reached) if reached else None

    def describe(self) -> dict[str, Any]:
        out: dict[str, Any] = {"state": self.state, "reason": self.reason}
        if self.days_left is not None:
            out["days_left"] = round(self.days_left, 2)
        if self.key is not None:
            out["key"] = self.key.describe()
        return out


def standing(
    token: str | None,
    *,
    now: datetime,
    online: Mapping[str, Any] | None = None,
    public_keys: Mapping[str, str] | None = None,
) -> KeyStanding:
    """The key's standing: its signature and term offline, then the last online answer if one came.

    ``online`` is the last ``GET /key/status`` answer *for this key* (its ``kid``); a failed check is
    passed as None and changes nothing.
    """
    if not str(token or "").strip():
        return KeyStanding("none", None, "no dbabrain key on this node")
    try:
        key = parse_key(str(token), public_keys=public_keys)
    except KeyInvalid as exc:
        return KeyStanding("invalid", None, str(exc))
    days_left = (key.expires_at - now).total_seconds() / 86400
    if online and str(online.get("kid") or "") == key.kid and str(online.get("state") or "") in REVOKING_STATES:
        said = str(online.get("state"))
        reason = "dbabrain.dev revoked this key" if said == "revoked" else "a newer key of this account replaced it"
        return KeyStanding("revoked", key, reason, days_left)
    if now < key.expires_at:
        return KeyStanding("active", key, f"valid until {iso_utc(key.expires_at)}", days_left)
    return KeyStanding("ended", key, f"ended {iso_utc(key.expires_at)}", days_left)


@dataclass(frozen=True)
class Decision:
    allowed: bool
    #: ok, warning, critical - how loudly :attr:`sentence` should be said
    level: str
    sentence: str
    #: The standing it was decided from (``KeyStanding.state``) - empty for a feature not gated.
    state: str = ""


def may_run(standing_: KeyStanding, feature: str) -> Decision:
    """May ``feature`` run now on this key - since 2.3 only :data:`LINK_FEATURE` is the key's to answer.

    A premium feature (:data:`FEATURES`) is refused here whatever the key: the node's registration certificate
    decides it (``lib.node_registration.may_run``), and a valid key alone opens nothing. Any other name is not
    gated and always runs. No grace and no asked-for exception: a key past its term or revoked links nothing."""
    if feature in FEATURES:
        return Decision(False, "warning", f"{FEATURES[feature]} {_verb(feature, 'need', 'needs')} {NOT_THE_KEYS}")
    if feature != LINK_FEATURE:
        return Decision(True, "ok", "")
    what = LINK_WHAT
    state = standing_.state
    if state in ("none", "invalid"):
        why = standing_.reason if state == "invalid" else "no dbabrain key on this node"
        return Decision(False, "warning", f"{what} {_verb(feature, 'need', 'needs')} a dbabrain key ({why}) - "
                        f"{HOW_TO_GET}", state=state)
    key = standing_.key
    if key is None:
        return Decision(False, "critical", f"{what} stopped: the key's standing {state} carries no key", state=state)
    if _LINK_PLAN_FEATURE not in key.features:
        return Decision(False, "warning", f"{what} {_verb(feature, 'are', 'is')} not in this key's plan ({key.plan})",
                        state=state)
    renew = "run `dbabrain key-renew`"
    if state != "active":
        return Decision(False, "critical", f"{what} stopped: the dbabrain key {standing_.reason} - {renew}", state=state)
    if not key.server:
        return Decision(False, "critical", f"{what} stopped: {NO_SERVER}", state=state)
    due = standing_.warning_due
    if due is not None:
        level = "critical" if due == 1 else "warning"
        days = max(0, int(standing_.days_left or 0))
        return Decision(True, level, f"the dbabrain key ends in {days} day(s) ({iso_utc(key.expires_at)}) - {renew}",
                        state=state)
    return Decision(True, "ok", "", state=state)


# --------------------------------------------------------------------------- #
# A node's key: where its pieces are kept, and which scheduled command needs it (K4)
# --------------------------------------------------------------------------- #
#: A scheduled command's module -> the feature it needs. The assistant's queue is not here: it
#: answers a question without a key by saying so, one question at a time (plan A2); the console
#: (webhost) is free (D2) - the report pages it serves are built by `reports`, which is gated.
#: 2.3: the scheduled ``mcp connect --wait-for-link`` is the link - the key's, not the certificate's.
COMMAND_FEATURES: dict[str, str] = {
    "dbabrain.reports.cli": "reports",
    "dbabrain.backup_restore.cli": "backup_restore",
    "dbabrain.sre.cli": "sre",
    "dbabrain.mcp.cli": LINK_FEATURE,
}

def feature_of_command(command_text: str) -> str | None:
    """The gated feature a scheduled command needs, read from the module it runs; None when free."""
    words = str(command_text or "").split()
    for index, word in enumerate(words[:-1]):
        if word == "-m" and words[index + 1] in COMMAND_FEATURES:
            return COMMAND_FEATURES[words[index + 1]]
    return None


def node_standing(data_dir: str | Path, *, key: str | None, now: datetime,
                  public_keys: Mapping[str, str] | None = None) -> KeyStanding:
    """This node's standing: the key from its encrypted store, read offline (signature, term). No online answer is
    kept beside it since 2.3 (the operator, 2026-12-17: *no fallback*) - the key only links the node, and linking asks
    dbabrain.dev itself (``POST /node/link/key`` reads the key's row every time), so an answer kept from before would
    only ever be an old one standing in for a new one.

    A store that does not open is said as the reason (``invalid``) - never raised: the gate's
    caller is a scheduler, and one unreadable store must not stop the metrics that need no key.
    """
    from dbabrain.lib import secret_text

    try:
        token = secret_text.load_secret_text(data_dir, key=key).get(KEY_REF)
    except Exception as exc:  # noqa: BLE001 - the reason is the answer
        return KeyStanding("invalid", None, f"the secret store did not open ({type(exc).__name__})")
    return standing(token, now=now, public_keys=public_keys)


#: The exit code of a hand run refused because its key ENDED (or was revoked, or is not one) - not
#: 1, which is a failure of the work. A node that never had a key exits 0: not configured is a
#: state, not a failure (the house rule), and a metrics-only install is a correct one.
EXIT_NEEDS_KEY = 3


def link_gate_here(*, data_dir: str | Path | None = None, now: datetime | None = None) -> Decision:
    """May this node be linked to dbabrain.dev now (``dbabrain mcp connect``) - the one door the key still holds.

    2.3: ``gate_here`` was the door of every gated feature; it moved to ``db.node_certificate.gate_here``, which reads
    the node's registration certificate (its node_id and users are in the store, which ``lib`` does not reach). The
    link stays on the key, since a node is linked before it can register."""
    from dbabrain.lib.paths import resolve_data_dir

    here = node_standing(data_dir if data_dir is not None else resolve_data_dir(),
                         key=resolve_store_key() or None,
                         now=now or datetime.now(timezone.utc))
    return may_run(here, LINK_FEATURE)


def said_at_the_door(decision: Decision, *, app: str, stream: Any = None) -> int | None:
    """What a gated CLI does with a gate's answer (``db.node_certificate.gate_here``, :func:`link_gate_here`): refused
    -> the sentence and
    :data:`EXIT_NEEDS_KEY`; allowed with a warning -> the sentence, and None (go on)."""
    import sys

    out = stream if stream is not None else sys.stderr
    if not decision.allowed:
        print(f"{app}: {decision.sentence}", file=out)
        return 0 if decision.state == "none" else EXIT_NEEDS_KEY
    if decision.level != "ok" and decision.sentence:
        print(f"{app}: {decision.level.upper()}: {decision.sentence}", file=out)
    return None
