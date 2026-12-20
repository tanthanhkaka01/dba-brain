"""This node's data identity, the data keys its certificates handed it, and what dbabrain.dev recorded of its build
(2.4.0.1, store schema 11).

The operator, 2026-12-18: *every registered node gets its data key*, wrapped with ``age``. Layer 2 of item 2.4.0.1:
the catalog facts a restore acts on are signed (``lib.data_signature``) with a key only dbabrain.dev hands out - with
each registration certificate, so a copy of dbabrain that never registers holds none, and what it writes does not
verify on a registered node.

* **The identity** (``mcp_node_data_identity``): an age X25519 key pair, made once - by :func:`recipient`, which
  ``mcp register`` asks before it registers - and shared by the master and the worker through the store; kept across a
  relink. Its private half is sealed with the store's passphrase, as ``db.node_certificate`` seals its row, so a
  passphrase change re-seals it (``db.passphrase_rotation``). One active row per node.
* **The keyring** (``mcp_node_data_keys``): each data key a certificate carried, by its dkid, with that certificate as
  received. :func:`checked_data_key` opens the key before anything is kept - the recipient must be this node's, and the
  key must be the one its dkid names; any failure refuses the whole registration (nothing stored). The key itself is
  never written: it is opened from its certificate into a process's memory (:class:`DataKeys`). Never deleted.
* **The build record** (``mcp_node_builds``): dbabrain.dev's answer about the build this process runs, as received
  at a status ask - a row when it changes. Recorded only (the operator: *record the build only*). ``stated`` until the
  operator's master has compared it with the published release; its ``state`` column holds a verdict only, so a
  stated build is kept there as no verdict, with its why, and the answer whole in ``answer_json``.
"""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass
from typing import Any, Mapping

from dbabrain.lib import errors
from dbabrain.lib import node_registration as nr
from dbabrain.lib import secret_text
from dbabrain.lib import vault_file
from dbabrain.lib.data_signature import KEY_BYTES
from dbabrain.lib.secret_text import resolve_key as resolve_store_key

IDENTITY_TABLE = "mcp_node_data_identity"
#: What a passphrase change re-seals (``db.passphrase_rotation``): the id, the envelope, one active row per node.
ID_COLUMN = "identity_id"
ENVELOPE_COLUMN = "identity_envelope"
KEYS_TABLE = "mcp_node_data_keys"
BUILDS_TABLE = "mcp_node_builds"
#: dbabrain.dev's verdicts on a build (the ``state`` column's CHECK), and the word it says before one is recorded.
BUILD_VERDICTS = ("release", "changed", "unknown_version")
BUILD_STATED = "stated"
#: The label a dkid is hashed under - ``connector/worker/src/data-key.ts`` hashes the same.
DKID_LABEL = b"dbbd1-dkid"


class DataKeyRefused(errors.Refused):
    """A data key this node cannot take, or an identity it cannot open - said by name; nothing was kept."""


def dkid_of(key: bytes) -> str:
    """The first 16 hex of SHA-256("dbbd1-dkid" || key) - what a signature names its key by."""
    return hashlib.sha256(DKID_LABEL + key).hexdigest()[:16]


def _unb64url(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _passphrase(key: str | None) -> str:
    passphrase = resolve_store_key(key) or ""
    if not passphrase:
        raise DataKeyRefused(f"the store's passphrase is needed ({secret_text.SECRET_KEY_ENV_VAR}): this node's data "
                             "identity is sealed with it")
    return passphrase


def _active_identity(conn: Any, node_id: str) -> Any:
    return conn.execute(f"SELECT {ID_COLUMN}, recipient, {ENVELOPE_COLUMN} FROM {IDENTITY_TABLE} "
                        "WHERE node_id = ? AND retired_at IS NULL", (node_id,)).fetchone()


def _opened(row: Any, passphrase: str) -> str:
    try:
        opened = secret_text.decrypt_secret_text(json.loads(row[ENVELOPE_COLUMN]), passphrase)
    except Exception as exc:  # noqa: BLE001 - said: an identity that does not open is not "no identity"
        raise DataKeyRefused(f"this node's data identity does not open with this passphrase ({type(exc).__name__})") from None
    identity = str(opened.get("identity") or "")
    try:
        if vault_file.recipient_of(identity) != str(row["recipient"]):
            raise DataKeyRefused("this node's data identity does not give the recipient kept beside it")
    except vault_file.VaultFileError as exc:
        raise DataKeyRefused(f"this node's data identity is not an age identity ({exc})") from None
    return identity


def recipient(store: Any, *, key: str | None = None, now: Any = None) -> str:
    """This node's data recipient (``age1...``) - its identity made here the first time it is asked, sealed with the
    store's passphrase, then always the same. Two processes asking at once meet the one active row per node: the
    loser reads the winner's."""
    from dbabrain.db import mcp_requests
    from dbabrain.db.backend import is_unique_violation
    from dbabrain.db.store_base import utc_now_text

    passphrase = _passphrase(key)
    node_id = mcp_requests.node_id(store)
    with store.connect() as conn:
        row = _active_identity(conn, node_id)
    if row is None:
        identity, public = vault_file.new_identity()
        sealed = json.dumps(secret_text.encrypt_secret_text({"identity": identity}, passphrase))
        try:
            with store.connect() as conn:
                conn.execute(f"INSERT INTO {IDENTITY_TABLE} (node_id, recipient, {ENVELOPE_COLUMN}, created_at) "
                             "VALUES (?, ?, ?, ?)", (node_id, public, sealed, str(now) if now is not None else utc_now_text()))
        except Exception as exc:
            if not is_unique_violation(exc):
                raise
        with store.connect() as conn:
            row = _active_identity(conn, node_id)
    _opened(row, passphrase)  # read back: an identity that does not open is said now, not at the first signature
    return str(row["recipient"])


def identity(store: Any, *, key: str | None = None) -> tuple[str, str]:
    """``(identity, recipient)`` of this node - :class:`DataKeyRefused` when it has none yet or it does not open."""
    from dbabrain.db import mcp_requests

    passphrase = _passphrase(key)
    node_id = mcp_requests.node_id(store)
    with store.connect() as conn:
        row = _active_identity(conn, node_id)
    if row is None:
        raise DataKeyRefused("this node has no data identity yet - `dbabrain mcp register` makes it")
    return _opened(row, passphrase), str(row["recipient"])


def checked_data_key(payload: Mapping[str, Any], *, identity_text: str, own_recipient: str) -> tuple[str, bytes]:
    """``(dkid, key)`` of the data key a verified certificate's ``payload`` carries - opened with this node's identity
    and held to its own dkid. :class:`DataKeyRefused` naming why: none carried, wrapped to another recipient, not
    opening, not 32 bytes, or not the key its dkid names."""
    data_key = payload.get("data_key")
    if not isinstance(data_key, Mapping):
        raise DataKeyRefused(f"the certificate carries no data key ({payload.get('data_key_why') or 'no reason given'})")
    dkid, wrapped, to = (str(data_key.get(name) or "") for name in ("dkid", "wrapped", "recipient"))
    if to != own_recipient:
        raise DataKeyRefused(f"the certificate's data key is wrapped to {to or 'no recipient'}, not this node's "
                             f"{own_recipient}")
    pyrage, x25519 = vault_file._age()
    try:
        key = pyrage.decrypt(_unb64url(wrapped), [x25519.Identity.from_str(identity_text)])
    except Exception as exc:  # noqa: BLE001 - named: a key this identity cannot open
        raise DataKeyRefused(f"the certificate's data key does not open with this node's identity "
                             f"({type(exc).__name__})") from None
    if len(key) != KEY_BYTES:
        raise DataKeyRefused(f"the certificate's data key is {len(key)} bytes, not {KEY_BYTES}")
    if dkid_of(key) != dkid:
        raise DataKeyRefused(f"the certificate's data key is not the key its dkid {dkid or '(none)'} names")
    return dkid, key


def keep(store: Any, *, certificate: str, payload: Mapping[str, Any], now: Any = None) -> str:
    """The data key a checked certificate carries, kept in the keyring (by dkid, with the certificate) - read back.
    Kept once: the same certificate again is the row already there; another certificate under that dkid is refused."""
    from dbabrain.db.store_base import utc_now_text

    data_key = payload.get("data_key")
    if not isinstance(data_key, Mapping):
        raise DataKeyRefused("the certificate carries no data key - nothing is kept")
    dkid, to = str(data_key.get("dkid") or ""), str(data_key.get("recipient") or "")
    node_id, cert_id = str(payload.get("node_id") or ""), str(payload.get("cert_id") or "")
    with store.connect() as conn:
        found = conn.execute(f"SELECT dkid, cert_id, certificate FROM {KEYS_TABLE} WHERE dkid = ?", (dkid,)).fetchone()
        if found is None:
            conn.execute(f"INSERT INTO {KEYS_TABLE} (dkid, node_id, cert_id, certificate, recipient, received_at) "
                         "VALUES (?, ?, ?, ?, ?, ?)", (dkid, node_id, cert_id, certificate, to,
                                                       str(now) if now is not None else utc_now_text()))
    with store.connect() as conn:
        row = conn.execute(f"SELECT cert_id, certificate FROM {KEYS_TABLE} WHERE dkid = ?", (dkid,)).fetchone()
    if row is None or str(row["certificate"]) != certificate or str(row["cert_id"]) != cert_id:
        raise DataKeyRefused(f"data key {dkid} is kept under another certificate - this one was not kept")
    return dkid


def dkids(store: Any) -> set[str]:
    """The dkids this node's keyring holds - what the gate asks (no key opened)."""
    from dbabrain.db import mcp_requests

    node_id = mcp_requests.node_id(store)
    with store.connect() as conn:
        return {str(r["dkid"]) for r in conn.execute(f"SELECT dkid FROM {KEYS_TABLE} WHERE node_id = ?", (node_id,)).fetchall()}


@dataclass(frozen=True)
class DataKeys:
    """The keyring opened in memory: every key by dkid, and the one the certificate held now signs with (``signing``,
    '' when the held certificate carries none). Never written anywhere."""

    keys: Mapping[str, bytes]
    signing: str = ""

    def key(self, dkid: str) -> bytes | None:
        return self.keys.get(dkid)


def load(store: Any, *, key: str | None = None, signing_certificate: str = "",
         public_keys: Mapping[str, str] | None = None) -> DataKeys:
    """Every key of the keyring, opened: each row's certificate checked again - dbabrain.dev's signature, this node's
    node_id, the recipient this identity's - then its key opened and held to its dkid. Not against the token or the
    term held now: a key from before a relink or a rotation still verifies what it signed. A row that does not check
    is refused by name, never skipped."""
    from dbabrain.db import mcp_requests

    node_id = mcp_requests.node_id(store)
    identity_text, own = identity(store, key=key)
    with store.connect() as conn:
        rows = conn.execute(f"SELECT dkid, cert_id, certificate FROM {KEYS_TABLE} WHERE node_id = ? ORDER BY received_at",
                            (node_id,)).fetchall()
    keys: dict[str, bytes] = {}
    for row in rows:
        try:
            payload = nr.signed_payload(str(row["certificate"]), public_keys=public_keys)
        except nr.RegistrationInvalid as exc:
            raise DataKeyRefused(f"keyring row {row['dkid']}: {exc}") from None
        if str(payload.get("node_id") or "") != node_id or str(payload.get("cert_id") or "") != str(row["cert_id"]):
            raise DataKeyRefused(f"keyring row {row['dkid']}: its certificate is not this node's certificate "
                                 f"{row['cert_id']}")
        dkid, opened = checked_data_key(payload, identity_text=identity_text, own_recipient=own)
        if dkid != str(row["dkid"]):
            raise DataKeyRefused(f"keyring row {row['dkid']}: its certificate names data key {dkid}")
        keys[dkid] = opened
    signing = ""
    if signing_certificate:
        held_key = nr.signed_payload(signing_certificate, public_keys=public_keys).get("data_key")
        signing = str(held_key.get("dkid") or "") if isinstance(held_key, Mapping) else ""
        if signing and signing not in keys:
            raise DataKeyRefused(f"the certificate held carries data key {signing}, which this node's keyring does not hold")
    return DataKeys(keys=keys, signing=signing)


# --------------------------------------------------------------------------- #
# What dbabrain.dev recorded of this node's build
# --------------------------------------------------------------------------- #
def record_build_answer(store: Any, answer: Mapping[str, Any], *, cert_id: str, now: Any = None) -> bool:
    """dbabrain.dev's ``build`` answer at a status ask, kept when it differs from the last one kept for that digest
    (a row per change, not per ask). Answers whether a row was written."""
    from dbabrain.db import mcp_requests
    from dbabrain.db.store_base import utc_now_text

    digest, version = str(answer.get("digest") or ""), str(answer.get("version") or "")
    said = answer.get("state")
    # A state this release does not know is refused, never kept as "no verdict": it may be a word that matters.
    state = said if said in BUILD_VERDICTS else None
    why = answer.get("why")
    if (len(digest) != 64 or not version or (said is not None and said not in (*BUILD_VERDICTS, BUILD_STATED))
            or (state is None and not why)):
        raise DataKeyRefused(f"dbabrain.dev's build answer is not one this release keeps: {json.dumps(answer)[:200]}")
    node_id = mcp_requests.node_id(store)
    text = json.dumps(dict(answer), sort_keys=True)
    with store.connect() as conn:
        last = conn.execute(f"SELECT cert_id, answer_json FROM {BUILDS_TABLE} WHERE node_id = ? AND build_digest = ? "
                            "ORDER BY build_record_id DESC LIMIT 1", (node_id, digest)).fetchone()
        if last is not None and str(last["cert_id"] or "") == cert_id and _same(last["answer_json"], text):
            return False
        conn.execute(f"INSERT INTO {BUILDS_TABLE} (node_id, cert_id, build_digest, stated_version, state, why, "
                     "answer_json, received_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (node_id, cert_id or None, digest, version, state, None if why is None else str(why), text,
                      str(now) if now is not None else utc_now_text()))
    return True


def _same(stored: Any, text: str) -> bool:
    try:
        return json.loads(stored) == json.loads(text) if isinstance(stored, str) else dict(stored) == json.loads(text)
    except (TypeError, ValueError):
        return False


def last_build_answer(store: Any, digest: str) -> dict[str, Any] | None:
    """The last answer kept about ``digest`` - with when it came - or None."""
    from dbabrain.db import mcp_requests

    node_id = mcp_requests.node_id(store)
    with store.connect() as conn:
        row = conn.execute(f"SELECT cert_id, answer_json, received_at FROM {BUILDS_TABLE} WHERE node_id = ? AND "
                           "build_digest = ? ORDER BY build_record_id DESC LIMIT 1", (node_id, digest)).fetchone()
    if row is None:
        return None
    answer = json.loads(row["answer_json"]) if isinstance(row["answer_json"], str) else dict(row["answer_json"])
    return {**answer, "cert_id": row["cert_id"], "received_at": str(row["received_at"])}


def build_report(store: Any, *, key: str | None = None, public_keys: Mapping[str, str] | None = None) -> dict[str, Any]:
    """What ``db.cli node-status`` says of the build (2.4.0.1): the build this process measures, the one the
    certificate held states, and what dbabrain.dev recorded of the measured one - each part, or why it is not known.
    A report: it reads, and refuses nothing."""
    from dbabrain.db import node_certificate
    from dbabrain.lib import build_digest

    out: dict[str, Any] = {}
    try:
        measured = build_digest.running()
        out["measured"] = measured.as_dict()
    except build_digest.BuildDigestError as exc:
        measured = None
        out["measured"], out["measured_why"] = None, str(exc)
    try:
        certificate = node_certificate.held(store, key=key).certificate
        if certificate:
            out["certificate"] = nr.signed_payload(certificate, public_keys=public_keys).get("build")
            if out["certificate"] is None:
                out["certificate_why"] = "the certificate states no build (issued before 2.4.0.1)"
        else:
            out["certificate"], out["certificate_why"] = None, "this node holds no registration certificate"
    except (errors.DbaBrainError, ValueError) as exc:
        out["certificate"], out["certificate_why"] = None, f"the certificate cannot be read ({exc})"
    if measured is not None:
        out["recorded"] = last_build_answer(store, measured.digest)
        if out["recorded"] is None:
            out["recorded_why"] = "dbabrain.dev has said nothing of this build yet - the next status ask states it"
    return out
