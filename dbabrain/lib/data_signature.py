"""A signature over a catalog fact, made with the node's data key (2.4.0.1, layer 2) - pure: no I/O, no store.

The operator, 2026-12-18: *every registered node gets its data key*; the facts a restore acts on are signed with it,
so a copy of dbabrain that never registered - or edited the catalog by hand - writes rows a registered node does not
take. The key comes only from dbabrain.dev, wrapped to the node in its registration certificate
(``db.data_keys``); this module only signs and verifies with what it is handed::

    dbbd1.<dkid>.<base64url, no padding, of HMAC-SHA256(data key, message)>
    message = "dbbd1\\n" + kind + "\\n" + node_id + "\\n" + JSON(fields)

``JSON(fields)`` is the fields sorted by name, no spaces (``","`` and ``":"``), UTF-8, every value a string or null -
never a number or a moment the caller leaves to this module to render: two renderings of one value would be two
messages, and the row would not verify where it was written. ``node_id`` is inside the message, so a catalog copied
to another node does not verify there. The kind is inside too, so a signature over one fact is never read as one
over another.

What a reader is told (:func:`verify`), one of :data:`VERDICTS`:

* ``ok`` - signed by a key of the keyring, over exactly these fields.
* ``unsigned`` - no signature: written before the node had a key, or by a copy that has none.
* ``mis_signed`` - a signature that is not one, or one this key did not make over these fields: the row was changed
  after it was signed, or signed for another node.
* ``unknown_key`` - signed by a dkid the keyring does not hold.
* ``refused_at_migration`` - the row was refused when the rows written before layer 2 were signed (the operator,
  2026-12-18, Q3: *refused for ever*): said whatever signature it carries now, since a signature added later is
  exactly what a refusal must not be undone by.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass

from dbabrain.lib import errors

PREFIX = "dbbd1"
#: The facts that are signed (plan ``audits/20261217_plan_premium_features_hard_to_bypass.md`` 2.4) - a kind outside
#: these is refused, never signed under a name no reader knows.
KINDS = ("backup_file", "late_checksum", "offload", "copy_proof", "rman_chain", "correction", "restore_plan")
VERDICTS = ("ok", "unsigned", "mis_signed", "unknown_key", "refused_at_migration")
KEY_BYTES = 32
_DKID = re.compile(r"^[0-9a-f]{16}$")
_MAC = re.compile(r"^[A-Za-z0-9_-]{43}$")


class SignatureRefused(errors.Refused):
    """A signature that cannot be made as asked - the kind, the node, a field or the key is not one; said by name."""


@dataclass(frozen=True)
class Verdict:
    """What :func:`verify` found: one of :data:`VERDICTS`, why in a sentence, and the dkid the signature names."""

    state: str
    reason: str
    dkid: str = ""

    @property
    def ok(self) -> bool:
        return self.state == "ok"


def message(kind: str, node_id: str, fields: Mapping[str, str | None]) -> bytes:
    """The bytes a signature covers - :class:`SignatureRefused` naming what is not one."""
    if kind not in KINDS:
        raise SignatureRefused(f"no signed fact is called {kind!r} (kinds: {', '.join(KINDS)})")
    if not isinstance(node_id, str) or not node_id.strip():
        raise SignatureRefused("a signature names the node it was made on - no node_id given")
    if not isinstance(fields, Mapping) or not fields:
        raise SignatureRefused(f"a {kind} signature covers its fields - none given")
    for name, value in fields.items():
        if not isinstance(name, str) or not name:
            raise SignatureRefused(f"a {kind} field has no name")
        if value is not None and not isinstance(value, str):
            raise SignatureRefused(f"{kind} field {name} is {type(value).__name__}: every value is signed as text or "
                                   "null, rendered by the writer")
    body = json.dumps(dict(fields), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return f"{PREFIX}\n{kind}\n{node_id}\n{body}".encode("utf-8")


def _mac(key: bytes, text: bytes) -> str:
    return base64.urlsafe_b64encode(hmac.new(key, text, hashlib.sha256).digest()).rstrip(b"=").decode("ascii")


def sign(kind: str, node_id: str, fields: Mapping[str, str | None], *, dkid: str, key: bytes) -> str:
    """``dbbd1.<dkid>.<mac>`` over the fact - the key is the one the certificate held now carries."""
    if not isinstance(dkid, str) or not _DKID.match(dkid):
        raise SignatureRefused(f"dkid {dkid!r} is not 16 lower-case hexadecimal characters")
    if not isinstance(key, bytes) or len(key) != KEY_BYTES:
        raise SignatureRefused(f"a data key is {KEY_BYTES} bytes")
    return f"{PREFIX}.{dkid}.{_mac(key, message(kind, node_id, fields))}"


def dkid_of_signature(signature: str | None) -> str:
    """The dkid a signature names - '' when it is not one."""
    parts = str(signature or "").split(".")
    return parts[1] if len(parts) == 3 and parts[0] == PREFIX and _DKID.match(parts[1]) else ""


def verify(signature: str | None, kind: str, node_id: str, fields: Mapping[str, str | None], *,
           keys: Mapping[str, bytes], refused_at_migration: str = "") -> Verdict:
    """The verdict on one signed fact against the keyring ``keys`` (dkid -> key). ``refused_at_migration`` is why the
    row was refused when the rows before layer 2 were signed ('' when it was not): that is said first, always.
    :class:`SignatureRefused` only when the fact itself cannot be put into a message (a kind, node or field that is
    not one) - that is the caller's defect, never a verdict on the row."""
    if refused_at_migration:
        return Verdict("refused_at_migration", f"refused when the rows before signing were signed: "
                                               f"{refused_at_migration}", dkid_of_signature(signature))
    text = message(kind, node_id, fields)
    if signature is None or not str(signature).strip():
        return Verdict("unsigned", f"this {kind} carries no signature")
    parts = str(signature).split(".")
    if len(parts) != 3 or parts[0] != PREFIX or not _DKID.match(parts[1]) or not _MAC.match(parts[2]):
        return Verdict("mis_signed", f"this {kind}'s signature is not a {PREFIX} signature")
    dkid = parts[1]
    key = keys.get(dkid)
    if key is None:
        return Verdict("unknown_key", f"this {kind} is signed with data key {dkid}, which this node's keyring does "
                                      "not hold", dkid)
    if not hmac.compare_digest(_mac(key, text), parts[2]):
        return Verdict("mis_signed", f"this {kind} does not match its signature: changed after it was signed, or "
                                     "signed on another node", dkid)
    return Verdict("ok", f"signed with data key {dkid}", dkid)
