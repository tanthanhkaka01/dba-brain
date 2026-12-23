"""The frame pass - the node's own check of each request dbabrain.dev hands it (ORD 535, 2026-12-14).

The operator: *two layers of security - one at Cloudflare, one at the node running dbabrain, which checks by itself
that the call coming from Cloudflare is valid, the token right, the user right*. The first layer is the Worker on
dbabrain.dev: claude.ai's sign-in, one relay per account, the node token. This is the second: every frame carries
a pass the Worker signed with the key that signs dbabrain keys (``connector/worker/src/key-token.ts``,
``signPass``), and a node answers a frame only when, by its own reading:

1. the pass is signed by **the one key this node is bound to** - the key that signed its server record
   (``lib.node_registration.bound_keys``) - and names **the address this node is linked at** (``server``). dbabrain.dev
   answers at two addresses with a key each (ORD 577, the operator 2026-12-22): a request of one that strays to a node
   of the other is refused here for its key, and for its address, whatever else in it is right;
2. it is for this frame (its ``id``) and this body (the SHA-256 of what arrived);
3. it was made for **this node's token** (the SHA-256 of the token this node connected with);
4. the account the socket belongs to (``account``) is the account this node was linked for - a node that does not
   know it relays nothing; the account that asked (``user``) is the one the frame's header names - since 2.3 (A8)
   the Worker routes to a node the accounts its own list names, and signs ``user`` = the email that asked apart from
   ``account`` = the node's owner. Who that user is and what they may do is the node's to decide (``mcp.server``),
   never this check's;
5. it names **this node's node_id** - every pass, the owner's too (the operator, 2026-12-17: *no exceptions*; until
   2.3 a pass that named none was taken from the owner);
6. it is fresh - its term, with ``clock_slack_seconds`` for this machine's clock (``mcp_tools.json``'s
   ``pass_clock_slack_seconds``, stated by the node) - and not seen before;
7. it names **the dbabrain.dev request it was made for** (``request_id``, a uuid: the row of ``DBB_REQUESTS`` on
   dbabrain.dev) - every pass (the operator, 2026-12-17: *store both ids in both places*). The node stores it as
   ``mcp_requests.relay_request_id``, read from what dbabrain.dev signed, never from anything unsigned; a pass of a
   Worker before it names none and is refused.

Anything else is refused before a tool runs. The payload is returned whole: a Worker of 2.3 adds, signed, the app
(``client_id``, ``client_name``), the key (``key_id``, ``key_iat``, ``key_exp``) and the machine (``ip``,
``country``, ``ua``); their absence is refused where they are needed (``mcp.server``). Pure: no I/O, the clock, the
slack and the seen ids are the caller's.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import OrderedDict
from collections.abc import Mapping
from typing import Any

from dbabrain.lib import errors
from dbabrain.lib.dbabrain_key import SIGNING_PUBLIC_KEYS, _unb64, _verify

PREFIX = "dbbf1"
#: dbabrain.dev's request ids are lower-case uuids (``crypto.randomUUID``; ``DBB_REQUESTS_*_UUID`` CHECKs, oracle/0005).
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
#: The ids a node remembers to refuse a frame sent twice - far more than a pass's life brings.
SEEN_KEPT = 20_000


#: Said of a stray between dbabrain.dev's two addresses (ORD 577) - the person's app shows it.
WRONG_KEY = "the pass is signed by another dbabrain.dev key than the one this node is linked by"
WRONG_ADDRESS = "the pass is for another address than the one this node is linked at"


#: A pass is good once.
ANSWERED = "the frame was already answered once"


class PassRefused(errors.Refused):
    """A frame this node will not answer: the reason is said, the tool never runs."""


def sha256_hex(text: str | bytes) -> str:
    return hashlib.sha256(text.encode() if isinstance(text, str) else text).hexdigest()


class SeenIds:
    """The frame ids answered lately, oldest forgotten first: a pass is good once. One process's memory: what the one before
    it answered is asked of the store (``mcp.relay``, ``db.mcp_requests.frame_recorded``)."""

    def __init__(self, kept: int = SEEN_KEPT) -> None:
        self._ids: OrderedDict[str, None] = OrderedDict()
        self._kept = kept

    def first_time(self, frame_id: str) -> bool:
        if frame_id in self._ids:
            return False
        self._ids[frame_id] = None
        while len(self._ids) > self._kept:
            self._ids.popitem(last=False)
        return True


def check_pass(frame: Mapping[str, Any], *, node_token: str, account: str, now: float, seen: SeenIds,
               node_id: str, clock_slack_seconds: int, server: str,
               public_keys: Mapping[str, str]) -> dict[str, Any]:
    """The pass of ``frame`` when every check holds; else :class:`PassRefused` saying which did not.

    ``account`` is the account this node was linked for and ``node_id`` this node's: both required - a node that
    does not know one of them relays nothing (the operator, 2026-12-17). ``clock_slack_seconds`` is the node's stated slack
    for its clock against dbabrain.dev's (the worker's steps back a minute a day, 2.88.19). ``public_keys`` is the key
    this node is bound to and ``server`` the address it is linked at: both the caller's to read from the node's server
    record - neither has a default, because a default would be every key the release ships."""
    if not account:
        raise PassRefused("this node does not know the account it was linked for - run `dbabrain mcp connect "
                          "--relink`")
    if not node_id:
        raise PassRefused("this node's node_id cannot be read - it relays nothing")
    if isinstance(clock_slack_seconds, bool) or not isinstance(clock_slack_seconds, int) or clock_slack_seconds < 0:
        raise PassRefused("this node states no clock slack for a pass (mcp_tools.json pass_clock_slack_seconds)")
    if not server:
        raise PassRefused("this node does not know the address it is linked at - it relays nothing")
    parts = str(frame.get("pass") or "").split(".")
    if len(parts) != 3 or parts[0] != PREFIX:
        raise PassRefused("the frame carries no pass from dbabrain.dev")
    try:
        payload = json.loads(_unb64(parts[1]))
        signature = _unb64(parts[2])
    except (ValueError, TypeError) as exc:
        raise PassRefused("the frame's pass cannot be read") from exc
    if not isinstance(payload, dict):
        raise PassRefused("the frame's pass cannot be read")
    signer = str(payload.get("skid") or "")
    public = public_keys.get(signer)
    if not public:
        raise PassRefused(WRONG_KEY if signer in SIGNING_PUBLIC_KEYS else "the frame's pass is not signed by dbabrain.dev")
    if not _verify(public, signature, f"{parts[0]}.{parts[1]}".encode()):
        raise PassRefused("the frame's pass is not signed by dbabrain.dev")
    if payload.get("server") != server:
        # Not the address it names: that is said to whoever sent it, and one service does not tell of the other.
        raise PassRefused(WRONG_ADDRESS if payload.get("server") else "the pass names no address it came through")
    if str(payload.get("id") or "") != str(frame.get("id") or "") or not payload.get("id"):
        raise PassRefused("the pass is for another frame")
    if payload.get("body") != sha256_hex(str(frame.get("body") or "")):
        raise PassRefused("the frame's body is not the one the pass was signed for")
    if not node_token or payload.get("node") != sha256_hex(node_token):
        raise PassRefused("the pass was made for another node's token")
    user = str(payload.get("user") or "").lower()
    owner = str(payload.get("account") or "").lower()
    header = str({str(k).lower(): v for k, v in (frame.get("headers") or {}).items()}.get("x-dbabrain-user") or "").lower()
    if not user or not owner:
        raise PassRefused("the pass names no account")
    if header != user:
        raise PassRefused("the frame names another account than its pass")
    if owner != account.lower():
        raise PassRefused(f"the frame is from {user} for {owner}'s node, and this node is linked for {account.lower()}")
    named = str(payload.get("node_id") or "")
    if not named:
        raise PassRefused("the pass names no node_id")
    if named != node_id:
        raise PassRefused("the pass is for another node_id than this node's")
    if not _UUID.match(str(payload.get("request_id") or "")):
        raise PassRefused("the pass names no dbabrain.dev request it was made for (request_id) - every relayed call is "
                          "recorded on both sides under both ids")
    try:
        iat, exp = int(payload.get("iat")), int(payload.get("exp"))
    except (TypeError, ValueError) as exc:
        raise PassRefused("the pass states no term") from exc
    if now < iat - clock_slack_seconds or now > exp + clock_slack_seconds:
        raise PassRefused("the pass is out of its term (an old frame, or this machine's clock is wrong)")
    if not seen.first_time(str(payload["id"])):
        raise PassRefused(ANSWERED)
    return payload


def refusal_body(body: str, reason: str) -> str:
    """The JSON-RPC answer to a refused frame - what the person reads in claude.ai, never a bare HTTP error."""
    try:
        message = json.loads(body)
    except ValueError:
        message = None
    ident = message.get("id") if isinstance(message, dict) else None
    text = f"refused by your dbabrain node: {reason}. Nothing ran."
    if isinstance(message, dict) and message.get("method") == "tools/call":
        return json.dumps({"jsonrpc": "2.0", "id": ident, "result": {"content": [{"type": "text", "text": text}],
                                                                     "isError": True}})
    return json.dumps({"jsonrpc": "2.0", "id": ident, "error": {"code": -32001, "message": text}})
