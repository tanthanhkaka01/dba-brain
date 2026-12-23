"""An MCP call signed by the caller's own key, in the shape of a NEAR signed intent (2.7.0.31, item 1.598).

The operator, 2026-12-14 (translated): *when a key is issued a private + public pair is made; the node keeps the public
key, the AI's side keeps the private one; a call gets an increasing nonce and is signed; Cloudflare never knows the key;
the node checks the request against the public key and refuses it otherwise, like a blockchain.* And 2026-12-22: *only
the tools that modify*. The frame's pass (``lib.frame_pass``) proves dbabrain.dev sent a call; it is signed with
dbabrain.dev's key, so whoever takes dbabrain.dev can make one. This signature proves the **person's machine** sent it.

What travels is NEAR Intents' ``raw_ed25519`` object, under :data:`META_KEY` of the ``tools/call`` request's ``_meta``::

    {"standard": "raw_ed25519", "payload": "<the JSON text that was signed>",
     "public_key": "ed25519:<base58>", "signature": "ed25519:<base58>"}

and the payload, once read::

    {"signer_id": "<user_id>", "verifying_contract": "<node_id>", "deadline": "2026-12-22T03:00:00Z",
     "nonce": "1766372400000000", "intents": [{"intent": "mcp_call", "tool": "run-cmd", "arguments": {...}}]}

``payload`` is carried as the text that was signed: those bytes are verified and parsed after, so no other writing of
the same JSON can ride a signature. The nonce is a NEAR access key's - one number per key, strictly above the last one
the node took - not Intents' random bytes; it is a decimal string, as NEAR writes a u64.

Pure: no I/O. The clock, the node's keys and the last nonce are the caller's (``db.mcp_signing``, ``mcp.server``).
The signing, the check and base58 are the libraries NEAR's own Python client signs with (``py-near``: PyNaCl, base58),
nothing of them written here; the object is what its ``omni_balance`` publishes, and the operator's ``py-near-ai``.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from dbabrain.lib import errors

STANDARD = "raw_ed25519"
INTENT = "mcp_call"
KEY_PREFIX = "ed25519:"
#: Where a ``tools/call`` request carries its signature: ``params._meta[META_KEY]``.
META_KEY = "dbabrain.dev/signed_intent"
#: The largest nonce a node stores (a signed 64-bit column).
MAX_NONCE = 2**63 - 1
#: The deadline as it is written - seconds, UTC, nothing else.
_DEADLINE_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
#: strptime alone takes ``T3:1:0Z``, a small ``z`` and the digits of other scripts.
_DEADLINE_TEXT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")

# Why a signed call is refused - the verdict words of its ``mcp_requests`` row.
MISSING = "refused_signature_missing"
UNREADABLE = "refused_signature_unreadable"
INVALID = "refused_signature_invalid"
OTHER_CALL = "refused_signature_other_call"
DEADLINE = "refused_signature_deadline"
KEY_UNKNOWN = "refused_signing_key_unknown"
KEY_EXPIRED = "refused_signing_key_expired"
KEY_ROTATED = "refused_signing_key_rotated"
KEY_REVOKED = "refused_signing_key_revoked"
KEY_PERMISSION = "refused_signing_key_permission"
NONCE = "refused_nonce"


class SignatureRefused(errors.Refused):
    """A signed call this node will not run: ``verdict`` the word its row keeps, the text the reason."""

    def __init__(self, verdict: str, reason: str) -> None:
        super().__init__(reason)
        self.verdict = verdict


class SigningKeyError(errors.RequestError):
    """A key that is not an ed25519 key as NEAR writes one (``ed25519:<base58>``)."""


@dataclass(frozen=True)
class SignedCall:
    """A signed call whose signature held against the public key it states. Whose key that is, whether the call is the
    one that arrived and whether its nonce is new are still to be asked."""

    signer_id: str
    node_id: str
    deadline: datetime
    nonce: int
    tool: str
    arguments: dict[str, Any]
    public_key: str
    signature: str
    payload_sha256: str


# --------------------------------------------------------------------------- #
# Keys
# --------------------------------------------------------------------------- #
def b58encode(data: bytes) -> str:
    import base58

    return base58.b58encode(data).decode("ascii")


def b58decode(text: str) -> bytes:
    import base58

    raw = base58.b58decode(text)
    if b58encode(raw) != text:  # the library drops blanks at the end: a key and a signature are written one way
        raise ValueError("not base58")
    return raw


def _raw(text: Any, what: str, sizes: tuple[int, ...]) -> bytes:
    # The value is never repeated in the message: it may be a private key.
    if not isinstance(text, str) or not text.startswith(KEY_PREFIX) or len(text) > 120:
        raise SigningKeyError(f"{what} is written {KEY_PREFIX}<base58>.")
    try:
        raw = b58decode(text[len(KEY_PREFIX):])
    except ValueError:
        raise SigningKeyError(f"{what} is not base58 after {KEY_PREFIX}") from None
    if len(raw) not in sizes:
        raise SigningKeyError(f"{what} is not an ed25519 one: {len(raw)} bytes, not {' or '.join(map(str, sizes))}.")
    return raw


def _private(private_key: str) -> Any:
    from nacl.signing import SigningKey

    # NEAR's 64-byte form only: a bare 32-byte seed looks like a public key, and one pasted as such would be stored and
    # shown. It carries the public half: one that is another key's is a damaged file.
    raw = _raw(private_key, "the private key", (64,))
    held = SigningKey(raw[:32])
    if raw[32:] != bytes(held.verify_key):
        raise SigningKeyError("the private key's public half does not match it.")
    return held


def new_key_pair() -> tuple[str, str]:
    """A fresh ``(private_key, public_key)``, each ``ed25519:<base58>``; the private one in NEAR's 64-byte form."""
    from nacl.signing import SigningKey

    held = SigningKey.generate()
    public = bytes(held.verify_key)
    return KEY_PREFIX + b58encode(bytes(held) + public), KEY_PREFIX + b58encode(public)


def public_key_of(private_key: str) -> str:
    return KEY_PREFIX + b58encode(bytes(_private(private_key).verify_key))


def _needs_a_private_key(raw: bytes) -> bool:
    """Is ``raw`` a point of the curve somebody has to hold a private key for?

    With one of the curve's few points of small order as the public key a signature anybody can write holds - for the
    zero point, for **every** message - so a node holding such a key would run whatever dbabrain.dev sent. Found
    2026-12-22 by the test that tried it. libsodium answers it: a point of the main subgroup, written the one way."""
    from nacl import bindings

    return bool(bindings.crypto_core_ed25519_is_valid_point(raw))


def held_public_key(text: Any) -> str:
    """``text`` as the one way this public key is written; :class:`SigningKeyError` when it is none, or one that needs
    no private key (:func:`_needs_a_private_key`). A private key pasted in its place has 64 bytes and is refused, its
    value never repeated."""
    raw = _raw(text.strip() if isinstance(text, str) else text, "the public key", (32,))
    if not _needs_a_private_key(raw):
        raise SigningKeyError("the public key is not one a private key was made with - anybody could sign for it.")
    return KEY_PREFIX + b58encode(raw)


def fingerprint(public_key: str) -> str:
    """The short code a person compares on both machines when a key is added: 80 bits of its SHA-256."""
    digest = hashlib.sha256(_raw(public_key, "the public key", (32,))).hexdigest()[:20]
    return "-".join(digest[at:at + 4] for at in range(0, 20, 4))


# --------------------------------------------------------------------------- #
# Signing - the person's machine
# --------------------------------------------------------------------------- #
def sign_call(private_key: str, *, signer_id: str, node_id: str, deadline: datetime, nonce: int, tool: str,
              arguments: Mapping[str, Any]) -> dict[str, str]:
    """The signed object for one ``tools/call``. ``deadline`` is an aware datetime, ``nonce`` above every one before."""
    if deadline.tzinfo is None:
        raise ValueError("deadline is an aware datetime")
    if isinstance(nonce, bool) or not isinstance(nonce, int) or not 0 < nonce <= MAX_NONCE:
        raise ValueError(f"nonce is a whole number from 1 to {MAX_NONCE}")
    held = _private(private_key)
    payload = json.dumps(
        {"signer_id": signer_id, "verifying_contract": node_id,
         "deadline": deadline.astimezone(timezone.utc).strftime(_DEADLINE_FORMAT), "nonce": str(nonce),
         "intents": [{"intent": INTENT, "tool": tool, "arguments": dict(arguments)}]},
        separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return {"standard": STANDARD, "payload": payload,
            "public_key": KEY_PREFIX + b58encode(bytes(held.verify_key)),
            "signature": KEY_PREFIX + b58encode(held.sign(payload.encode("utf-8")).signature)}


# --------------------------------------------------------------------------- #
# Checking - the node
# --------------------------------------------------------------------------- #
def _once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    # Two readers of a JSON object with a key twice may each take another one: such a payload is refused.
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("a key is stated twice")
    return found


def _exactly(value: Any, fields: tuple[str, ...], what: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != set(fields):
        raise SignatureRefused(UNREADABLE, f"{what} is an object of exactly {', '.join(fields)}")
    return value


def opened(value: Any) -> SignedCall:
    """The signed call in ``value`` when its signature holds for the public key it states; else
    :class:`SignatureRefused`. Nothing of the payload is read before the signature holds."""
    from nacl.exceptions import BadSignatureError
    from nacl.signing import VerifyKey

    if value is None:
        raise SignatureRefused(MISSING, "the call carries no signature")
    outer = _exactly(value, ("standard", "payload", "public_key", "signature"), "a signed call")
    if outer["standard"] != STANDARD:
        raise SignatureRefused(UNREADABLE, f"its standard is not {STANDARD}")
    if not isinstance(outer["payload"], str):
        raise SignatureRefused(UNREADABLE, "its payload is not the text that was signed")
    try:
        public_key = held_public_key(outer["public_key"])
        signature = _raw(outer["signature"], "the signature", (64,))
        signed_bytes = outer["payload"].encode("utf-8")
    except (SigningKeyError, UnicodeEncodeError) as exc:
        raise SignatureRefused(UNREADABLE, f"{exc}") from None
    try:
        VerifyKey(b58decode(public_key[len(KEY_PREFIX):])).verify(signed_bytes, signature)
    except (BadSignatureError, ValueError):
        raise SignatureRefused(INVALID, "the signature does not match the call") from None
    try:
        payload = json.loads(outer["payload"], object_pairs_hook=_once)
    except (ValueError, RecursionError):
        raise SignatureRefused(UNREADABLE, "its payload is not one JSON object with each key once") from None
    payload = _exactly(payload, ("signer_id", "verifying_contract", "deadline", "nonce", "intents"), "a payload")
    intents = payload["intents"]
    if not isinstance(intents, list) or len(intents) != 1:
        raise SignatureRefused(UNREADABLE, "a signed call carries exactly one intent")
    intent = _exactly(intents[0], ("intent", "tool", "arguments"), "an intent")
    if intent["intent"] != INTENT or not isinstance(intent["tool"], str) or not isinstance(intent["arguments"], dict):
        raise SignatureRefused(UNREADABLE, f"its intent is not one {INTENT} of a tool and its arguments")
    if not all(isinstance(payload[name], str) and payload[name] for name in ("signer_id", "verifying_contract")):
        raise SignatureRefused(UNREADABLE, "it names no signer_id or no verifying_contract")
    nonce = payload["nonce"]
    if not (isinstance(nonce, str) and nonce.isascii() and nonce.isdigit() and len(nonce) <= 19
            and not nonce.startswith("0") and int(nonce) <= MAX_NONCE):
        raise SignatureRefused(UNREADABLE, f"its nonce is not a decimal string from 1 to {MAX_NONCE}")
    try:
        if not _DEADLINE_TEXT.fullmatch(payload["deadline"]):
            raise ValueError("written another way")
        deadline = datetime.strptime(payload["deadline"], _DEADLINE_FORMAT).replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        raise SignatureRefused(UNREADABLE, "its deadline is not YYYY-MM-DDTHH:MM:SSZ") from None
    return SignedCall(signer_id=payload["signer_id"], node_id=payload["verifying_contract"], deadline=deadline,
                      nonce=int(nonce), tool=intent["tool"], arguments=intent["arguments"], public_key=public_key,
                      signature=str(outer["signature"]), payload_sha256=hashlib.sha256(signed_bytes).hexdigest())


def _canonical(value: Any) -> str:
    # Python holds 1 == True == 1.0; their JSON texts differ, and so do the calls.
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def check_call(call: SignedCall, *, user_id: str, node_id: str, tool: str, arguments: Any, now: datetime,
               max_seconds: int, clock_slack_seconds: int) -> None:
    """Refuse unless ``call`` is this very call: signed as ``user_id``, for this node, this tool and these arguments,
    before its deadline - which may be no further off than ``max_seconds``, so a call held back cannot be kept for
    later. The key and the nonce are the store's to answer (``db.mcp_signing``), after this."""
    if call.signer_id != user_id:
        raise SignatureRefused(OTHER_CALL, "it was signed as another user than the one calling")
    if call.node_id != node_id:
        raise SignatureRefused(OTHER_CALL, "it was signed for another node")
    if call.tool != tool:
        raise SignatureRefused(OTHER_CALL, f"it was signed for {call.tool[:100]}, not {tool}")
    if _canonical(call.arguments) != _canonical(arguments):
        raise SignatureRefused(OTHER_CALL, "its arguments are not the ones that were signed")
    left = (call.deadline - now).total_seconds()
    if left < -clock_slack_seconds:
        raise SignatureRefused(DEADLINE, "its deadline has passed (a call held back, or a machine's clock is wrong)")
    if left > max_seconds + clock_slack_seconds:
        raise SignatureRefused(DEADLINE, f"its deadline is further off than the {max_seconds} s this node allows")
