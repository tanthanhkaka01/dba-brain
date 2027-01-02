"""``dbabrain mcp connect`` - this machine's dbabrain as a node of dbabrain.dev (0.38.0, way 2).

Every user connects their own databases. claude.ai reaches dbabrain.dev's ``/mcp``; the Worker there
signs the person in and hands each of their MCP requests to **their** node - this process, on their
machine - over one WebSocket this process opened outbound. Nothing is opened on the machine (no
port, no tunnel program), and one person's requests reach only their own node: the Worker keeps one
relay per account.

* **Linking** is done with the node's own dbabrain key: ``connect`` already needs the key, which the person approved
  once at ``key-request`` - so it sends that key to the Worker, which answers a node token for **the key's signed
  account** and no other. No browser, no second approval (a person was asked for both once, on pages alike). The
  token is kept in the node's runtime store, sealed with the store's passphrase (``db.node_certificate``) - never a
  plain file; the Worker keeps only its hash. There is no other way: the device sign-in of 0.38.0 was taken out in
  2.3 (no fallback) - a service without ``/node/link/key`` links nothing, and says so.
* **dbabrain.dev's address** (since 2.3 a signed record, not a constant): linking goes to the key's signed ``srv``
  (``lib.dbabrain_key.link_server``); dbabrain.dev answers the token with a **server record** (``dbbu1``,
  ``lib.node_registration.verify_server_record``) - its address, signed, for that token - which the node keeps
  beside the token only when it names the address called. Every later call (the relay's socket, register, the node's
  status, an invitation's link) goes to the stored record's address, verified again on each read; a node with none,
  or one that does not hold, is told to relink - never given a default address.
* **Each request is checked here first** (the second layer, after dbabrain.dev's own): a frame carries a
  pass dbabrain.dev signed for this node's token, the account that asked, the body and the time
  (``lib.frame_pass``). A frame whose pass does not hold - not signed by dbabrain.dev, another node's
  token, another account than the one this node was linked for, a changed body, an old or repeated frame -
  is answered with the reason and no tool runs.
* **Each request** arrives as one frame ``{id, headers, body, pass}`` and is answered by the SDK's own MCP
  server, run in this process (the app ``serve --http`` serves, called directly) - so the protocol
  is the SDK's, not a copy of it. Every answer passes ``server.call_tool``: redacted, capped, logged
  with the signed-in email as ``asked_by``.
* **Registration** (since 2.3: a node registers with dbabrain.dev before anyone's MCP account is added to it, the
  admin's first): ``dbabrain mcp register`` registers the node's node_id (one for the master and the worker: a one-row
  table in the store they share, ``db.mcp_requests.node_id``) with its admin (the linked account) and the node token
  (``register_node``); the signed certificate is kept beside the token (``store_registration``) and checked whole
  (``registration_of``, ``lib.node_registration.check_registration``): offline, then dbabrain.dev's signed status about
  it within the contact window the certificate carries (dbabrain.dev's, signed into it). A relink makes it another
  token's until the node registers again. **No registration, no relay**: the node connects only once registered, sends
  its node_id with every connection, and answers a frame only while its registration holds - checked again for each
  frame.
* **The node_id stays the node's** (2.9): a link is made with the account's dbabrain key, so whoever holds that key
  can link another machine - which must not thereby become the node and read its calls. dbabrain.dev moves a node_id
  to a new token only for a registration that names the token it knows the node by; the node keeps that token, sealed,
  from its relink until its next registration is stored (``store_token``, ``register_node``). A machine that cannot
  name it is refused (:class:`NodeIdHeld`) and takes the node's place only by the admin's own yes on dbabrain.dev's
  page (``ask_replacement``, ``dbabrain mcp register`` with ``replaces_node``); the node it happened to asks, while
  it waits for a link, and says it on its chat (``replaced_told``).
* **Several accounts, one node**: another person reaches this node only by redeeming one of its invitations. The
  node states each live invitation by its token's SHA-256 (``pending_invites``, or ``RelayControl.send_control`` in
  this process); the person opens ``<dbabrain.dev>/invite/<node_id>/<token>`` (``invite_url``) and signs
  in, and dbabrain.dev asks this node, in a signed frame, whether to take it (``redeem_invite``) - one-time is the
  node's to hold. The yes can be lost with the connection: the same person is told it again, and until dbabrain.dev has
  heard it the node does not withdraw the invitation it took. A node given ``accounts_of`` states its accounts
  (``{"type": "accounts", ...}``) at connect, when they change and at least daily: that sets each routed email's key
  term and apps and drops the emails it no longer lists - it never routes one. ``accounts_of`` and ``accounts_answered`` are required: dbabrain.dev's term for each
  account is what a key is held to, and a term the node cannot keep stops the relay. Each frame's pass names who
  asked (``user``) apart from whose node it is (``account``) and the node_id; the verified pass is the frame's
  ``server.PASS`` and what each user may do is the server's to decide.
* **The connection** is kept: a dropped one is opened again after a back-off (1 s doubling to 60 s);
  a token the Worker refuses ends the process with the sentence that says so.
* **It leaves, it is not cut** (2.9): told to stop by its daemon (SIGTERM), or by dbabrain.dev that a newer link of this
  node takes the calls now, a connection says ``leaving``, answers what it holds and closes (:class:`_Departure`). On an estate
  of two nodes the link moves with the scheduler's lease, and until then each move cut every call in flight.
* **As a service** (``--wait-for-link``, 0.40.0): the daemon keeps it running, so it never starts a
  device link itself - a code nobody is looking at expires every ten minutes and is asked for again.
  With no token it says once that the node is not linked and reads the store again every
  minute; a token the Worker refuses is set aside the same way, until a new one is stored by a
  ``dbabrain mcp connect`` run by hand.
"""

from __future__ import annotations

import asyncio
import functools
import json
import re
import signal
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections import deque
from collections.abc import Callable, Coroutine, Mapping
from datetime import datetime, timezone
from contextlib import asynccontextmanager
from typing import Any

from dbabrain.lib import app_timeout, dbabrain_key, errors, frame_pass, node_registration, scheduler_lease

#: The frames a node takes at once - more wait their turn, so one person cannot flood their own node.
MAX_IN_FLIGHT = 8
#: How often a node waiting for its link reads the store again (``--wait-for-link``).
LINK_WAIT_SECONDS = 60
#: How often a connected node looks whether its accounts or its invitations changed (2.3).
STATE_EVERY_SECONDS = 15.0
#: The longest wait between two tries of a connection that keeps ending (each try doubles it, from 1 s).
BACKOFF_MOST_SECONDS = 60.0
#: How long a connection must have stayed open for the next try to start from 1 s again. One that ends sooner - a
#: socket replaced by another relay of the same node at once, a close right after the accept - keeps the wait growing:
#: until 2.3 any accepted socket set it back to 1 s, so two such ends in turn tried again every second, for ever.
BACKOFF_KEPT_SECONDS = 60.0
#: A node states its accounts again at least this often, changed or not: dbabrain.dev lets a route it is not told
#: again end after a week (connector/worker/src/routes.ts), so a node that went away does not hold an email for ever.
ACCOUNTS_RESEND_SECONDS = 86_400
#: After an invitation is taken here, how long the accounts are stated again each turn until dbabrain.dev routes it.
ROUTE_AWAITED_SECONDS = 300
#: The header that says which process opened a connection, and so that it can leave: dbabrain.dev lets the older link of another
#: process answer what it holds; one of the same process, or of a version that says nothing, it replaces at once.
PROCESS_HEADER = "x-dbabrain-link-process"
_HASH = re.compile(r"^[0-9a-f]{64}$")


class RelayError(errors.OperationFailed):
    """The Worker refused the node, or the link was not approved."""


def _say(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def _post(url: str, body: dict[str, Any], headers: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
    request = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"content-type": "application/json", "user-agent": "dbabrain-node",
                                              **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read() or b"{}")
        except ValueError:
            return exc.code, {}


def machine_name() -> str:
    """What this machine calls itself - shown on dbabrain.dev's pages, never trusted there."""
    return socket.gethostname()


def link_that_ended(ended: Any, *, here: str = "") -> str:
    """Whose link a new one replaced (``ended`` of the answer to ``/node/link/key``): an account has one, so its other machine is cut
    off at this moment, and nothing on this one said which that was. The name is what that machine called itself."""
    if ended is None:
        return "No other machine was linked with this account."
    if not isinstance(ended, Mapping):
        return "A machine this account linked before is unlinked."
    name = "".join(one for one in str(ended.get("node") or "") if one.isprintable())[:120]
    since = ended.get("linked_at")
    when = (f", linked {datetime.fromtimestamp(since, timezone.utc):%Y-%m-%d %H:%M} UTC"
            if isinstance(since, int) and not isinstance(since, bool) and since > 0 else "")
    node_id = f", node {ended['node_id']}" if ended.get("node_id") else ""
    if name and name == here:
        return f"It replaced the earlier link of {name}{when}{node_id} - this machine's own, unless another is called the same."
    return (f"This ENDED the account's link of {name or 'a machine that gave no name'}{when}{node_id}: Claude reaches that machine no more. "
            "If it was to stay linked, run `dbabrain mcp connect --relink` there, which ends this one.")


def link_by_key(node: Any, *, post=_post, public_keys: Any = None, name: str = "") -> dict[str, Any]:
    """The node token for this node's own key's account, asked with the key - no browser - at the address the
    key itself names (its signed ``srv``; a key without one links nothing).

    The key is read here first (its signature, offline) for the account it is; the Worker's answer is kept only
    when it names that account and carries a server record (``dbbu1``) dbabrain.dev signed for that token and that
    very address. A key the Worker refuses is a sentence naming ``key-request`` - never a browser link in its place,
    which would ask the person a second time what the key already says. Answers the Worker's answer with ``server``.
    """
    key = str(node.secrets().get(dbabrain_key.KEY_REF) or "").strip()
    if not key:
        raise RelayError("this node holds no dbabrain key - run `dbabrain key-request` first, then connect again.")
    try:
        mine = dbabrain_key.parse_key(key, public_keys=public_keys)
    except dbabrain_key.KeyInvalid as exc:
        raise RelayError(f"this node's dbabrain key cannot be read ({exc}) - run `dbabrain key-request`, then "
                         "connect again.") from exc
    try:
        server = dbabrain_key.link_server(mine)
    except dbabrain_key.KeyInvalid as exc:
        raise RelayError(f"this node's dbabrain key cannot be used to link ({exc}) - nothing was sent.") from exc
    not_ours = _other_service(node, mine.skid, "this node's dbabrain key")
    if not_ours:
        raise RelayError(f"{not_ours} Nothing was sent.")
    status, answer = post(f"{server}/node/link/key", {"node": name or machine_name()},
                          {"authorization": f"Bearer {key}"})
    if status in (404, 405):
        raise RelayError(f"{server} has no /node/link/key ({status}) - this node links only with its dbabrain key; "
                         "nothing was stored.")
    if status != 200:
        raise RelayError(f"dbabrain.dev did not link this node with its key ({status}: "
                         f"{answer.get('error') or answer.get('state') or answer}) - run `dbabrain key-request` "
                         "for a new key, then `dbabrain mcp connect` again. Nothing was stored.")
    token = str(answer.get("node_token") or "")
    if not token or str(answer.get("email") or "").lower() != mine.email.lower():
        raise RelayError(f"dbabrain.dev answered a link for {answer.get('email') or 'no account'}, not for this "
                         f"node's key's {mine.email} - refused; nothing was stored.")
    try:
        # By the key that signed this node's own key, at the address that key names: another dbabrain.dev key of the
        # release is another service's, and its word on this link is refused as anybody's would be.
        node_registration.verify_server_record(str(answer.get("server_record") or ""), node_token=token,
                                               server=server, public_keys=_the_keys_signer(mine, public_keys))
    except node_registration.RegistrationInvalid as exc:
        raise RelayError(f"dbabrain.dev's link carries no server record this node can keep ({exc}) - refused; "
                         "nothing was stored.") from None
    return {**answer, "server": server}


def _the_keys_signer(key: dbabrain_key.DbabrainKey, public_keys: Any) -> dict[str, str]:
    keys = dbabrain_key.SIGNING_PUBLIC_KEYS if public_keys is None else public_keys
    return {key.skid: keys[key.skid]}


def _other_service(node: Any, skid: str, what: str) -> str:
    """Why ``skid`` is not the signing key this node may be linked by ('' when it may) - ``service_skid`` of its
    ``mcp_tools.json``, read now.

    The link itself is a row of the store, and binds the node to whichever key signed it. A store restored from before a
    move, or another service's key left in the secret store, would so bind it to the other service without a word. The
    configuration is no part of that restore: it says which one it has to be."""
    from dbabrain.lib.mcp_users import McpUsersError, load_relay_settings

    try:
        stated = load_relay_settings(data_dir=node.data_dir).service_skid
    except McpUsersError as exc:
        return f"which dbabrain.dev service this node belongs to cannot be read ({exc})."
    if stated is None or stated == skid:
        return ""
    return (f"{what} is signed by the key {skid}, and this node belongs to the service that signs with {stated} "
            "(service_skid of mcp_tools.json) - refused.")


def service_why(node: Any, *, public_keys: Any = None) -> str:
    """Why this node's link is not of the service it belongs to ('' when it is, or none is stated)."""
    from dbabrain.lib import node_registration as nr

    try:
        (skid,) = bound_keys(node, public_keys=public_keys)
    except nr.RegistrationInvalid as exc:
        return f"{exc}."
    return _other_service(node, skid, "this node's link")


def bound_keys(node: Any, *, public_keys: Any = None) -> dict[str, str]:
    """The one signing key this node is bound to by its server record (``db.node_certificate.bound_keys``)."""
    from dbabrain.db import node_certificate

    return node_certificate.bound_keys(held(node), public_keys=public_keys)


def held(node: Any) -> Any:
    """What this node holds from dbabrain.dev now (``db.node_certificate.Held``) - read from the store every time."""
    return node.registration()


def stored_token(node: Any) -> str:
    return held(node).node_token


def stored_account(node: Any) -> str:
    return held(node).account


def store_token(node: Any, token: str, account: str, server_record: str) -> None:
    """A link kept: the token, the account it is for and dbabrain.dev's server record, in one write of the node's row
    (read back and compared) - never one of them without the others.

    A node linked again keeps, in that same write, the token it held before: dbabrain.dev knows the node's id by that
    token, and moves the id to the new one only for a registration that names it (:func:`register_node`). Linked twice
    before it registers, it keeps the first of them - the one dbabrain.dev still knows it by."""
    if not token or not account or not server_record:
        raise RelayError("a link is kept whole - its token, its account and its server record; nothing was stored.")
    before = held(node)
    previous = before.previous_node_token or before.node_token
    kept = {"previous_node_token": previous} if previous and previous != token else {}
    node.hold(node_token=token, account=account.lower(), server_record=server_record, **kept)


def server_of(node: Any, *, public_keys: Any = None) -> str:
    """dbabrain.dev's address for this node - its stored server record verified now against its token
    (``db.node_certificate.server_of``); :class:`RelayError` naming the relink when there is none or it does not
    hold. Never a default address."""
    from dbabrain.db import node_certificate

    try:
        return node_certificate.server_of(held(node), public_keys=public_keys)
    except node_registration.RegistrationInvalid as exc:
        raise RelayError(str(exc)) from None
    except Exception as exc:  # noqa: BLE001 - the store: said
        raise RelayError(f"this node's registration cannot be read from its store ({type(exc).__name__}: {exc}) - "
                         "nothing was sent.") from exc


def server_why(node: Any, *, public_keys: Any = None) -> str:
    """Why this node has no address of dbabrain.dev to call ('' when it has one) - :func:`server_of`'s reason."""
    try:
        server_of(node, public_keys=public_keys)
    except RelayError as exc:
        return str(exc)
    return ""


# --------------------------------------------------------------------------- #
# One frame through the SDK's own server, in this process
# --------------------------------------------------------------------------- #
def stated_call(body: str) -> dict[str, Any] | None:
    """The ``params`` of the one ``tools/call`` a frame's body states - ``name``, ``arguments``, ``_meta`` - as they
    arrived, before the SDK reads them; None for any other request, a JSON-RPC batch, or a body that cannot be read:
    such a frame carries no signature, and a call that needs one is refused."""
    try:
        message = json.loads(body)
    except (ValueError, RecursionError):
        return None
    if not isinstance(message, dict) or message.get("method") != "tools/call":
        return None
    params = message.get("params")
    return params if isinstance(params, dict) else None


class LocalMcp:
    """The MCP server ``serve --http`` serves, called directly: a frame in, a frame out."""

    #: Why a frame whose answer streams is answered with a refusal (2.3): a frame is one request and one answer.
    STREAM_REFUSED = ("its relay carries one answer per frame, and this request's answer is a stream "
                      "(text/event-stream) - the stream was ended")

    def __init__(self, node: Any) -> None:
        from mcp.server.transport_security import TransportSecuritySettings

        from dbabrain.mcp.server import build_server

        # From here on this node object answers frames: a call with no caller runs nothing (server.call_tool).
        node.frames_alone = True
        self.server = build_server(node)
        # Called in this process, never over a network: the Host-header check (DNS rebinding) has
        # nothing to protect here, and on it every frame was refused 421.
        self.app = self.server.streamable_http_app(
            stateless_http=True, json_response=True,
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
        self._said_stream = False

    def running(self) -> Any:
        """The context the SDK's session manager needs while frames are answered."""
        return self.server.session_manager.run()

    async def answer(self, frame: dict[str, Any]) -> dict[str, Any]:
        from dbabrain.mcp.server import ASKED_BY, FRAME_CALL

        headers = {str(k).lower(): str(v) for k, v in (frame.get("headers") or {}).items()}
        headers.setdefault("content-type", "application/json")
        headers.setdefault("accept", "application/json, text/event-stream")
        body = str(frame.get("body") or "").encode()
        token = ASKED_BY.set(headers.get("x-dbabrain-user", ""))
        # Read from the very text the SDK is handed below, in this frame's own task: the signature a call is checked
        # against can be no other frame's, and no other body's.
        stating = FRAME_CALL.set(stated_call(str(frame.get("body") or "")))
        sent: list[dict[str, Any]] = []
        read: list[bool] = []
        decided = asyncio.Event()
        streamed: list[bool] = []

        async def receive() -> dict[str, Any]:
            # ASGI's contract: the body once, then receive() WAITS until the client goes away. This client is the
            # frame, and it goes once its one answer is decided - whole, or a stream the relay cannot carry. Until
            # 2.3 the body was handed back again at once on every call: the SDK's watch on a stream's client
            # (`while (await receive()).get("type") != "http.disconnect"`, the 2026-07-28 protocol's
            # subscriptions/listen) then never yielded, and the worker's relay spun at full CPU with its loop held -
            # no frame answered, no ping, no reconnect - until it was killed.
            if not read:
                read.append(True)
                return {"type": "http.request", "body": body, "more_body": False}
            await decided.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict[str, Any]) -> None:
            sent.append(message)
            if message.get("type") == "http.response.body":
                if message.get("more_body"):
                    streamed.append(True)
                decided.set()

        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
                 "scheme": "http", "path": "/mcp", "raw_path": b"/mcp", "query_string": b"", "root_path": "",
                 "headers": [(k.encode(), v.encode()) for k, v in headers.items()],
                 "client": ("127.0.0.1", 0), "server": ("127.0.0.1", 80)}
        try:
            await self.app(scope, receive, send)
        finally:
            decided.set()
            FRAME_CALL.reset(stating)
            ASKED_BY.reset(token)
        if streamed:
            # One frame in, one answer out: a stream has no frame to ride on. Its first part is not passed on as if
            # it were the answer - the person reads why instead.
            if not self._said_stream:
                self._said_stream = True
                _say(f"dbabrain node: a frame asked for an answer that streams - {self.STREAM_REFUSED}")
            return {"id": frame.get("id"), "status": 200, "headers": {"content-type": "application/json"},
                    "body": frame_pass.refusal_body(str(frame.get("body") or ""), self.STREAM_REFUSED)}
        start = next((m for m in sent if m["type"] == "http.response.start"), {"status": 500, "headers": []})
        out = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
        return {"id": frame.get("id"), "status": int(start["status"]),
                "headers": {k.decode(): v.decode() for k, v in start.get("headers") or []
                            if k.decode().lower() in ("content-type", "mcp-session-id")},
                "body": out.decode("utf-8", "replace")}


# --------------------------------------------------------------------------- #
# The connection
# --------------------------------------------------------------------------- #
class RelayControl:
    """What another part of this process puts onto the live socket (2.3) - an invitation made or withdrawn here.

    Thread-safe; held until the socket is open, then sent in order. An invitation made by another process reaches
    the socket through ``pending_invites`` instead, read again every ``STATE_EVERY_SECONDS``.
    """

    TYPES = ("invite", "invite-revoke")

    def __init__(self) -> None:
        self._queue: deque[dict[str, Any]] = deque()
        self._lock = threading.Lock()

    def send_control(self, message: dict[str, Any]) -> None:
        if not isinstance(message, dict) or message.get("type") not in self.TYPES:
            raise ValueError(f"a control message is one of {', '.join(self.TYPES)}")
        if not _HASH.match(str(message.get("token_sha256") or "")):
            raise ValueError("token_sha256 must be the token's SHA-256, 64 lower-case hex")
        with self._lock:
            self._queue.append(dict(message))

    def drain(self) -> list[dict[str, Any]]:
        with self._lock:
            out = list(self._queue)
            self._queue.clear()
        return out


class Statements:
    """What the node tells dbabrain.dev of itself, and when (2.3): its accounts and its live invitations.

    ``due(connected=True)`` - just connected: everything again. Otherwise only what changed, and the accounts at least
    every ``ACCOUNTS_RESEND_SECONDS``. An invitation that is no longer live is withdrawn - but not one that was ``taken``:
    dbabrain.dev closes it by itself once it has heard the node's yes, and until 2.9 a yes lost with the connection was
    followed by that withdrawal, so the person who opened the link again was told that it was not valid. A callable that
    fails is said once and sends nothing - never a guess.
    """

    def __init__(self, accounts_of: Callable[[], list[dict]] | None = None,
                 pending_invites: Callable[[], list[dict]] | None = None, *, clock: Any = time.time) -> None:
        self.accounts_of, self.pending_invites, self.clock = accounts_of, pending_invites, clock
        self._accounts: list[dict] | None = None
        self._accounts_at = 0.0
        self._invites: dict[str, int] = {}
        self._awaited: dict[str, float] = {}
        self._said: set[str] = set()

    def await_route(self, account: str) -> None:
        """``account`` has just taken an invitation of this node: the accounts are stated each turn until
        dbabrain.dev answers that it routes it (:meth:`routed`).

        Its key's term comes only in the answer to that statement, and the node's own list need not change by an
        invitation - a user tied before opens one to be routed again. Nothing was stated then until the next connection
        or the next day, and every call was refused: *has not stated this account's key term*."""
        self._awaited[account.lower()] = self.clock() + ROUTE_AWAITED_SECONDS

    def awaits(self, account: Any) -> bool:
        return str(account or "").lower() in self._awaited

    def routed(self, accounts: Any) -> None:
        for account in accounts if isinstance(accounts, list) else []:
            self._awaited.pop(str(account).lower(), None)

    def _once(self, text: str) -> None:
        if text not in self._said:
            self._said.add(text)
            _say(text)

    def due(self, *, connected: bool = False) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        now = self.clock()
        for account in [name for name, until in self._awaited.items() if now >= until]:
            del self._awaited[account]
            self._once(f"dbabrain node: dbabrain.dev did not route {account} within {ROUTE_AWAITED_SECONDS} s of its "
                       "invitation - its calls are refused until it does")
        if self.accounts_of is not None:
            try:
                accounts = [dict(a) for a in (self.accounts_of() or [])]
            except Exception as exc:  # noqa: BLE001 - the node's own list failed: said, nothing sent
                self._once(f"dbabrain node: its accounts could not be read ({type(exc).__name__}: {exc}); none stated")
            else:
                if (connected or self._awaited or accounts != self._accounts
                        or now - self._accounts_at >= ACCOUNTS_RESEND_SECONDS):
                    out.append({"type": "accounts", "accounts": accounts})
                    self._accounts, self._accounts_at = accounts, now
        if self.pending_invites is not None:
            try:
                stated = [i for i in (self.pending_invites() or [])
                          if _HASH.match(str(i.get("token_sha256") or "")) and int(i.get("expires_at") or 0) > now]
                live = {str(i.get("token_sha256")): int(i.get("expires_at")) for i in stated}
                taken = {str(i.get("token_sha256")) for i in stated if i.get("taken") is True}
            except Exception as exc:  # noqa: BLE001
                self._once(f"dbabrain node: its invitations could not be read ({type(exc).__name__}: {exc}); none stated")
            else:
                for digest, expires in live.items():
                    if digest not in taken and (connected or self._invites.get(digest) != expires):
                        out.append({"type": "invite", "token_sha256": digest, "expires_at": expires})
                for digest, expires in self._invites.items():
                    if digest not in live and expires > now:
                        out.append({"type": "invite-revoke", "token_sha256": digest})
                self._invites = live
        return out


def invite_body(email: str, token_sha256: str) -> str:
    """The text an invite-redeem pass is signed over - the Worker's ``inviteBody`` (sorted keys, no spaces)."""
    return json.dumps({"email": email.strip().lower(), "token_sha256": token_sha256, "type": "invite-redeem"},
                      separators=(",", ":"), sort_keys=True)


async def redeem(frame: dict[str, Any], *, redeem_invite: Callable[[str, str, dict], dict] | None,
                 check: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    """The node's answer to an invitation dbabrain.dev hands it: the pass checked as an MCP frame's, the body its own
    text, then ``redeem_invite(token_sha256, email, pass)`` - which alone decides, and holds the invitation to once."""
    answer: dict[str, Any] = {"type": "invite-result", "id": frame.get("id"), "ok": False, "why": ""}
    try:
        payload = check(frame)
        digest, email = str(frame.get("token_sha256") or ""), str(payload.get("user") or "").lower()
        if (not _HASH.match(digest) or str(frame.get("email") or "").lower() != email
                or str(frame.get("body") or "") != invite_body(email, digest)):
            raise frame_pass.PassRefused("the invitation does not match its pass")
        if redeem_invite is None:
            answer["why"] = "this node takes no invites"
            return answer
        result = await asyncio.to_thread(redeem_invite, digest, email, dict(payload))
    except frame_pass.PassRefused as exc:
        answer["why"] = str(exc)
        return answer
    except Exception as exc:  # noqa: BLE001 - the person reads that it failed, never a trace
        answer["why"] = f"the node could not take the invitation ({type(exc).__name__})"
        return answer
    result = result if isinstance(result, dict) else {}
    answer["ok"] = result.get("ok") is True
    answer["why"] = str(result.get("why") or "")[:300]
    for field in ("user", "tunnel_key_seconds", "allowed_apps"):
        if answer["ok"] and result.get(field) is not None:
            answer[field] = result[field]
    return answer


def node_id_of(node: Any) -> str:
    """This dbabrain's node_id (shared by every node on one store): a one-row table in the store both read
    (``db.mcp_requests.node_id``), made once - never a secret or a file of one machine. :class:`RelayError` when the
    store cannot be reached: a node that cannot name itself relays nothing and registers nothing (until 2.3 it
    connected as an unregistered node)."""
    try:
        from dbabrain.db import mcp_requests
        from dbabrain.db.store import DbaBrainStore

        found = mcp_requests.node_id(DbaBrainStore.from_config(node.config()))
    except Exception as exc:  # noqa: BLE001 - any store failure means "no node_id", said
        raise RelayError(f"this node's node_id cannot be read from its store ({type(exc).__name__}: {exc}) - "
                         "nothing was sent.") from exc
    if not found:
        raise RelayError("this node's store holds no node_id - nothing was sent.")
    return found


def registration_of(node: Any, *, now: float | None = None, public_keys: Any = None,
                    node_id: str | None = None) -> dict[str, Any]:
    """The stored certificate checked whole, now (``lib.node_registration.check_registration``): signature, node_id,
    linked account, current token, ``valid_until`` still ahead - and dbabrain.dev's signed status about this very
    certificate, ``active``, within the contact window the certificate carries. Its payload, or
    :class:`lib.node_registration.RegistrationInvalid` saying why (a node_id that cannot be read too).

    What anything that adds a person to this node asks first (a user tie, an invitation), what a relay asks before it
    connects and before each frame, and the key to the node's premium features - revoked, superseded, no contact
    within N, no N in the certificate: each refuses, naming why."""
    try:
        record = held(node)
    except Exception as exc:  # noqa: BLE001 - the registration lives there: unreadable is not registered
        raise node_registration.RegistrationInvalid(f"this node's registration cannot be read from its store "
                                                    f"({type(exc).__name__}: {exc})") from None
    if node_id is None:
        try:
            node_id = node_id_of(node)
        except RelayError as exc:
            raise node_registration.RegistrationInvalid(str(exc)) from None
    return node_registration.check_registration(
        record.certificate, node_id=node_id, account=record.account, node_token=record.node_token,
        now=time.time() if now is None else now, status=record.status,
        public_keys=node_registration.bound_keys(record.server_record, node_token=record.node_token,
                                                 public_keys=public_keys))


def certificate_of(node: Any, *, now: float | None = None, public_keys: Any = None) -> dict[str, Any]:
    """The stored certificate checked **offline only** (``lib.node_registration.check_certificate``) - for what must
    run before the contact can hold: ``register`` (whose node is registered, and for whom).
    :class:`lib.node_registration.RegistrationInvalid` with the reason."""
    try:
        record = held(node)
        node_id = node_id_of(node)
    except Exception as exc:  # noqa: BLE001 - unreadable is not registered
        raise node_registration.RegistrationInvalid(f"this node's registration cannot be read ({exc})") from None
    return node_registration.check_certificate(
        record.certificate, node_id=node_id, account=record.account, node_token=record.node_token,
        now=time.time() if now is None else now,
        public_keys=node_registration.bound_keys(record.server_record, node_token=record.node_token,
                                                 public_keys=public_keys))


def registration_why(node: Any, *, now: float | None = None, public_keys: Any = None,
                     node_id: str | None = None) -> str:
    """Why this node holds no valid registration now ('' when it does) - :func:`registration_of`'s reason."""
    try:
        registration_of(node, now=now, public_keys=public_keys, node_id=node_id)
    except node_registration.RegistrationInvalid as exc:
        return str(exc)
    return ""


def keep_status(node: Any, *, get: Any = None, public_keys: Any = None) -> dict[str, Any]:
    """Ask dbabrain.dev - at the stored server record's address - for its word on this node's certificate
    (``GET /node/status``) and keep its **signed** answer in the node's row of the store
    (``db.node_certificate.keep_status``). Its payload, or :class:`RelayError` saying why nothing was kept - the proof
    of the node's last contact with dbabrain.dev (``registration_of``)."""
    from dbabrain.db import node_certificate

    try:
        return node_certificate.keep_status(lambda: held(node), node.hold, record_build=node.record_build, get=get,
                                            public_keys=public_keys)
    except (node_registration.RegistrationInvalid, node_certificate.RegistrationNotKept) as exc:
        raise RelayError(str(exc)) from None


def contact_due(node: Any, *, tried_at: float | None, now: float, public_keys: Any = None) -> int:
    """How many seconds a running relay waits between two asks (``N // CONTACT_TRIES``) when dbabrain.dev is to be asked
    now for its word on this node's certificate; 0 when it is not.

    ``connect`` asked once, before it connected, and left the rest to the scheduler's watch. A node that runs only its
    relay has no scheduler: the test node of the public address answered for six hours and then refused every request,
    still connected. Due when the kept answer is that old and this process has not tried since - where a scheduler
    keeps the answer fresh, the relay asks next to nothing. A node whose certificate cannot be read is not asked
    about: each frame is refused with that reason."""
    try:
        record = held(node)
        keys = node_registration.bound_keys(record.server_record, node_token=record.node_token, public_keys=public_keys)
        window = node_registration.contact_seconds_of(
            node_registration.signed_payload(record.certificate, public_keys=keys))
    except Exception:  # noqa: BLE001 - no certificate to ask about, or a store that cannot be read: a frame says so
        return 0
    every = max(1, window // node_registration.CONTACT_TRIES)
    if tried_at is not None and 0 <= now - tried_at < every:
        return 0
    try:
        checked = node_registration.signed_status(record.status, public_keys=keys).get("checked_at")
    except node_registration.RegistrationInvalid:
        return every
    fresh = isinstance(checked, int) and not isinstance(checked, bool) and 0 <= now - checked < every
    return 0 if fresh else every


@asynccontextmanager
async def _beside(work: Coroutine[Any, Any, None]) -> Any:
    """``work`` runs while the body does, and ends with it."""
    task = asyncio.create_task(work)
    try:
        yield
    finally:
        task.cancel()


def register_node(node: Any, admin_account: str, *, post: Any = _post, public_keys: Any = None,
                  cert_seconds: int | None = None, now: float | None = None) -> dict[str, Any]:
    """Register this node's node_id and its admin with dbabrain.dev, in one step (first the admin registers the
    node, and the admin's email with it; only after that can other emails register to it), at the address the
    node's server record names. The admin is the account this node was linked for - one email - so any other is
    refused here before anything is sent. Answers the certificate's payload with ``certificate`` and
    ``server_record`` - both checked as ``registration_of`` and :func:`server_of` will; it writes nothing - the
    caller stores them (``store_registration``).

    The body states the build this process runs, with its files (``lib.build_digest``) - dbabrain.dev records it as
    stated (its operator compares it with the published release) and refuses nothing for it - and the node's data
    recipient (``db.data_keys``, made the first time it is asked). The certificate must sign the build as stated and
    carry a data key wrapped to this node's recipient, which its identity opens to the key its dkid names; anything else
    refuses the whole registration, and nothing is stored.

    A node linked again since it last registered names the token it held before (``previous``, kept by
    :func:`store_token`): that is how dbabrain.dev knows the request comes from the node its id belongs to, and not from
    another machine linked with the account's key. Refused for want of it: :class:`NodeIdHeld`."""
    from dbabrain.db import data_keys
    from dbabrain.lib import build_digest

    record = held(node)
    token, account = record.node_token, record.account
    if not token:
        raise RelayError("this node is not linked - run `dbabrain mcp connect` first, then register.")
    if not account:
        raise RelayError("this node does not know the account it was linked for - run `dbabrain mcp connect "
                         "--relink`, then register.")
    server = server_of(node, public_keys=public_keys)
    not_ours = service_why(node, public_keys=public_keys)
    if not_ours:
        raise RelayError(f"{not_ours} Nothing was sent.")
    # Registering again renews what this node holds and never moves it: certificate and server record by the key it is
    # bound to. Another address, or another key, is a relink.
    public_keys = bound_keys(node, public_keys=public_keys)
    node_id = node_id_of(node)
    admin = str(admin_account or "").strip().lower()
    if admin != account.lower():
        raise RelayError(f"the admin to register is {admin or 'nobody'}, and this node is linked for {account.lower()} "
                         "- a node's admin is the account it was linked for. Nothing was sent.")
    # Registering again is the certificate's rotation (a new one, the one before superseded); `cert_seconds` asks a
    # term - dbabrain.dev answers at most its policy's.
    try:
        build = build_digest.running()
    except build_digest.BuildDigestError as exc:
        raise RelayError(f"the build this process runs cannot be measured ({exc}) - nothing was sent.") from None
    try:
        recipient = node.data_recipient()
    except errors.DbaBrainError as exc:  # DataKeyRefused, VaultFileError (no pyrage): said
        raise RelayError(f"this node's data identity cannot be read or made ({exc}) - nothing was sent.") from None
    asked = {"node_id": node_id, "admin_account": admin, **({"cert_seconds": cert_seconds} if cert_seconds else {}),
             "build": build.as_dict(with_files=True), "data_recipient": recipient}
    if record.previous_node_token and record.previous_node_token != token:
        # Under the one name dbabrain.dev's request log has always kept as a SHA-256 only, at any depth - so also the log
        # of a dbabrain.dev older than this field, which would have written any other name as it came.
        asked["previous"] = {"node_token": record.previous_node_token}
    status, answer = post(f"{server}/node/register", asked, {"authorization": f"Bearer {token}"})
    if status == 409 and answer.get("state") == "held":
        raise NodeIdHeld(f"dbabrain.dev did not register this node (409: {answer.get('error') or 'held'}). Nothing was "
                         "stored.")
    if status != 200:
        raise RelayError(f"dbabrain.dev did not register this node ({status}: {answer.get('error') or answer}). "
                         "Nothing was stored.")
    certificate = str(answer.get("certificate") or "")
    try:
        payload = node_registration.check_certificate(certificate, node_id=node_id, account=account, node_token=token,
                                                      now=time.time() if now is None else now, public_keys=public_keys)
    except node_registration.RegistrationInvalid as exc:
        raise RelayError(f"dbabrain.dev's registration does not hold for this node ({exc}) - refused; nothing was "
                         "stored.") from exc
    signed_build = payload.get("build")
    if signed_build != {"digest": build.digest, "version": build.version}:
        raise RelayError(f"dbabrain.dev's certificate signs build {json.dumps(signed_build)[:120]}, not the one this node "
                         f"stated ({build.digest[:12]}..., {build.version}) - refused; nothing was stored.")
    try:
        identity, own = node.data_identity()
        data_keys.checked_data_key(payload, identity_text=identity, own_recipient=own)
    except errors.DbaBrainError as exc:  # DataKeyRefused, VaultFileError (no pyrage): said
        raise RelayError(f"dbabrain.dev's registration carries no data key this node can keep ({exc}) - refused; "
                         "nothing was stored.") from None
    server_record = str(answer.get("server_record") or "")
    try:
        node_registration.verify_server_record(server_record, node_token=token, server=server, public_keys=public_keys)
    except node_registration.RegistrationInvalid as exc:
        raise RelayError(f"dbabrain.dev's registration carries no server record this node can keep ({exc}) - "
                         "refused; nothing was stored.") from None
    return {**payload, "certificate": certificate, "server_record": server_record}


def store_registration(node: Any, certificate: str, server_record: str) -> None:
    """The checked certificate and the server record it came with, kept in one write of the node's row (read back and
    compared), where ``registration_of`` and :func:`server_of` read them - after its data key went into the node's
    keyring: a certificate held with its key missing would close the gate (``no_data_key``), and a key kept with no
    certificate held is only a key that signs nothing.

    The token from before a relink is held no longer after the same write: dbabrain.dev knows the node by its present
    token now, and the one before proves nothing any more."""
    if not certificate or not server_record:
        raise RelayError("a registration is kept whole - its certificate and its server record; run `dbabrain mcp "
                         "register` again.")
    node.keep_data_key(certificate)
    node.hold(certificate=certificate, server_record=server_record, previous_node_token="")


def ask_replacement(node: Any, *, post: Any = _post, public_keys: Any = None, name: str = "") -> dict[str, Any]:
    """Ask dbabrain.dev for the page on which this node's admin says that this machine takes the node's place - for a
    node that cannot name the token dbabrain.dev knows it by (:class:`NodeIdHeld`): its store restored from a backup
    older than its last registration, or linked again by a dbabrain that kept none. Answers ``{user_code,
    verification_uri, expires_in}``; nothing is changed by the ask, here or there - the admin's yes on that page lets
    this token register as the node once, and ``dbabrain mcp register`` run again is that registration.

    The page is opened only at the address this node's server record names: an answer that sends the admin anywhere
    else is refused, for it is where they sign in."""
    record = held(node)
    if not record.node_token:
        raise RelayError("this node is not linked - run `dbabrain mcp connect` first, then register.")
    server = server_of(node, public_keys=public_keys)
    not_ours = service_why(node, public_keys=public_keys)
    if not_ours:
        raise RelayError(f"{not_ours} Nothing was sent.")
    status, answer = post(f"{server}/node/replace", {"node_id": node_id_of(node), "node": name or machine_name()},
                          {"authorization": f"Bearer {record.node_token}"})
    if status in (404, 405):
        raise RelayError(f"{server} has no /node/replace ({status}) - a machine is put in a node's place only on "
                         "dbabrain.dev's own page; nothing was changed.")
    if status != 200:
        raise RelayError(f"dbabrain.dev did not take this machine's ask to replace the node ({status}: "
                         f"{answer.get('error') or answer}). Nothing was changed.")
    code, page = str(answer.get("user_code") or ""), str(answer.get("verification_uri") or "")
    if not code or page != f"{server}/link/replace?code={code}":
        raise RelayError(f"dbabrain.dev's answer names no page of its own for the admin's yes ({page[:120] or 'none'}) "
                         "- refused; nothing was changed.")
    return {"user_code": code, "verification_uri": page, "expires_in": answer.get("expires_in")}


def invite_url(server: str, node_id: str, token: str) -> str:
    """The link an admin sends a person: it names this node's node_id, and dbabrain.dev opens it only for that node."""
    return f"{server.rstrip('/')}/invite/{node_id}/{token}"


def socket_url(server: str) -> str:
    return server.replace("https://", "wss://", 1).replace("http://", "ws://", 1).rstrip("/") + "/node/connect"


class TokenRefused(RelayError):
    """dbabrain.dev refused the node token (401): the node was unlinked - set aside until a new link."""


class RegistrationRefused(RelayError):
    """dbabrain.dev refused the node's connection for its registration (403: this node_id is not registered for this
    token; 409: not the account's current node - its certificate revoked, ended, or another one live). Trying again
    changes nothing until the node holds another certificate or another token, so the service waits for one in its
    store (:func:`wait_for_new_registration`) and never asks dbabrain.dev meanwhile."""


class NodeIdHeld(RelayError):
    """dbabrain.dev knows this node_id by another node token, and the registration did not name it (409 ``held``): a
    machine linked with the account's key is not thereby the node. The node itself names it (:func:`register_node`);
    one that cannot is put in the node's place by its admin's own yes (:func:`ask_replacement`) - never by trying
    again."""


def refused_why(exc: BaseException) -> str:
    """What dbabrain.dev said with a refusal at connect - the body of the HTTP answer the WebSocket handshake got
    (index.ts answers its why as plain text), at most 300 characters; '' when it said nothing."""
    body = getattr(getattr(exc, "response", None), "body", None) or b""
    text = body.decode("utf-8", "replace") if isinstance(body, (bytes, bytearray)) else str(body)
    return " ".join(text.split())[:300]


def node_request_id(rows: list[str]) -> str | None:
    """The node's own id of the request a frame ran - ``mcp_requests.request_id`` - for its answer frame, beside the
    MCP answer and never inside it: dbabrain.dev writes it on its row of the call (``DBB_REQUESTS.node_request_id``,
    oracle/0005). None for a frame that made no request row (``initialize``, ``tools/list``, an account of no user) -
    and for one that made more than one, which one frame cannot name in one field."""
    return rows[0] if len(rows) == 1 else None


def pass_clock_slack(node: Any) -> int:
    """``pass_clock_slack_seconds`` of the node's own ``mcp_tools.json`` - :class:`RelayError` naming the file when it
    cannot be read: a node that cannot read how far its clock may be off reads no pass."""
    from dbabrain.lib.mcp_users import load_relay_settings

    try:
        return load_relay_settings(data_dir=node.data_dir).pass_clock_slack_seconds
    except Exception as exc:  # noqa: BLE001 - said, and the relay does not start
        raise RelayError(f"the relay does not start - {exc}") from None


#: Said when the node was linked anew while this process still held the link before.
LINKED_AGAIN = ("this node was linked again, and this connection ran on the link before - it ends; the relay goes on with "
                "the link the node holds now")


def linked_again(node: Any, token: str) -> bool:
    """Does the node hold another token than the one a connection runs on?

    dbabrain.dev ends the token of a node linked again - its own. A node moved to **another** service of dbabrain.dev
    leaves the first with a token that service still takes: the process went on answering it, by the old key and the
    old address, for as long as it ran. So the store is asked, for every frame and while none comes. A store that
    cannot be read is not a new link: the registration, asked beside this, refuses then."""
    now, _unreadable = _token_or_why(node)
    return bool(now) and now != token


#: Said to an account outside the node's own list (``accepted_accounts``) - whoever dbabrain.dev let through.
NOT_ACCEPTED = "this node answers only the accounts its administrator listed (accepted_accounts)"


def accepts(node: Any, account: str) -> bool:
    """May ``account`` be answered by this node at all - before who they are here is even asked (only the emails
    named beforehand; everybody else is refused, even a user or an admin of the set).

    ``accepted_accounts`` of the node's ``mcp_tools.json``, read for every request, so a name taken out is refused at
    once. A file that cannot be read accepts nobody: a list that was stated must not turn into no list."""
    from dbabrain.lib.mcp_users import load_relay_settings

    try:
        return load_relay_settings(data_dir=node.data_dir).accepts(account)
    except Exception:  # noqa: BLE001 - unreadable is nobody
        return False


def frame_answered(node: Any, frame_id: str) -> bool:
    """Does the node's store hold a call of this frame (``db.mcp_requests.frame_recorded``)? Raises when it cannot be read."""
    from dbabrain.db import mcp_requests

    return mcp_requests.frame_recorded(node.users().store(), frame_id)


def lease_moved(node: Any) -> bool:
    """Does the scheduler's lease name another node than the one this process was started under?

    A link that dbabrain.dev gave up for a newer one would connect again within a second and take the calls back from the
    node that holds the lease now - each closing the other until this node's daemon learned of the move, up to
    ``renew_seconds`` later. A process a person started is under no lease, and a store that cannot be read says nothing: no."""
    token = scheduler_lease.token_from_env()
    if token is None:
        return False
    try:
        return not node.users().store().scheduler_lease_names(token)
    except Exception:  # noqa: BLE001 - see the docstring
        return False


#: How long after it was said that the link was taken it is not said again: two connections with one token close each other
#: in turn, and the chat would hear of each.
TAKEN_SAID_AGAIN_SECONDS = 3600
_taken_said: list[float] = []


def link_taken(node: Any, where: str) -> None:
    """A newer link of this node takes its calls: said on the node's chat, unless this node handed them over itself - the
    scheduler's lease went to another node, and its link with it.

    The node token and the node_id are all a connection shows dbabrain.dev, so whoever took them connects as this node, reads
    every call and answers it. Until 2.9 the node said one line in its own log."""
    from dbabrain.mcp import told

    if lease_moved(node) or (_taken_said and time.monotonic() - _taken_said[-1] < TAKEN_SAID_AGAIN_SECONDS):
        return
    _taken_said[:] = [time.monotonic()]
    told.link_taken(node, where)


def _leave_on_sigterm(stopping: asyncio.Event, leave_seconds: int | None) -> None:
    """SIGTERM sets ``stopping`` where a daemon said how long this process may go on - for as long as this loop runs.

    A process nobody gave a time ends on the signal, as it always did. So does one on Windows, which knows no such signal."""
    if leave_seconds is None:
        return
    try:
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stopping.set)
    except (NotImplementedError, RuntimeError, ValueError):  # Windows; a loop outside the main thread
        return


async def _until_set(event: asyncio.Event, seconds: float) -> bool:
    """Whether ``event`` was set within ``seconds`` - a wait that ends the moment it is."""
    try:
        await asyncio.wait_for(event.wait(), seconds)
    except (asyncio.TimeoutError, TimeoutError):
        return False
    return True


class _Departure:
    """One connection that leaves: it says so, is told that nothing more is on its way, answers what it holds, and closes.

    ``stopping`` - this process was asked to stop: at most ``leave_seconds`` from then. ``superseded`` - dbabrain.dev said that a
    newer link of this node takes its calls: as long as the answers take, unless the process is asked to stop meanwhile.

    The word ``leaving-ok`` matters: a call may be on its way here when ``leaving`` is said, and a connection closed on it would
    lose it. A dbabrain.dev from before 2.9 never says it and goes on sending: each of those calls is answered too, until
    the newer link replaces this one or the time is over - no worse than a link that was cut."""

    def __init__(self, socket: Any, tasks: set[asyncio.Task], *, stopping: asyncio.Event,
                 leave_seconds: int | None, taken: Callable[[str], Any] = lambda _where: None) -> None:
        self.socket, self.tasks, self.stopping, self.leave_seconds = socket, tasks, stopping, leave_seconds
        #: Asked, off the loop, when a newer link takes over: given where dbabrain.dev says it came from.
        self.taken, self.newer_from = taken, ""
        self.superseded = asyncio.Event()
        self.nothing_more = asyncio.Event()

    async def run(self, on_begin: Callable[[], Any]) -> None:
        asked = [asyncio.create_task(event.wait()) for event in (self.stopping, self.superseded)]
        try:
            await asyncio.wait(asked, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for one in asked:
                one.cancel()
        on_begin()
        _say("dbabrain node: " + ("told to stop" if self.stopping.is_set() else "a newer link of this node takes its calls")
             + f" - this connection takes nothing new and answers the {len(self.tasks)} request(s) it holds.")
        saying = None if self.stopping.is_set() else asyncio.create_task(asyncio.to_thread(self.taken, self.newer_from))
        answered = asyncio.create_task(self._answered())
        over = asyncio.create_task(self._time_over())
        try:
            await asyncio.wait({answered, over}, return_when=asyncio.FIRST_COMPLETED)
            if not answered.done() and self.tasks:
                _say(f"dbabrain node: {len(self.tasks)} request(s) still ran after {self.leave_seconds} s - their answers are "
                     "not sent; what they did is in the node's store.")
        finally:
            answered.cancel()
            over.cancel()
        if saying is not None:
            await saying
        await self.socket.close()

    async def _answered(self) -> None:
        try:
            await self.socket.send(json.dumps({"type": "leaving"}))
        except Exception:  # noqa: BLE001 - closed from the other side: nothing can be answered on it any more
            return
        await self.nothing_more.wait()
        while self.tasks:
            await asyncio.wait(set(self.tasks))

    async def _time_over(self) -> None:
        await self.stopping.wait()
        await asyncio.sleep(float(self.leave_seconds or 0))

    def told(self, frame: dict[str, Any]) -> bool:
        """dbabrain.dev's two words about a connection that leaves - never taken for a request."""
        if frame.get("type") == "leaving-ok":
            self.nothing_more.set()
        elif frame.get("type") == "leave":
            self.newer_from = str(frame.get("from") or "")[:80]
            self.superseded.set()
        else:
            return False
        return True


async def serve(node: Any, *, server: str, token: str, accounts_of: Callable[[], list[dict]],
                accounts_answered: Callable[[list], None], connect: Any = None, once: bool = False,
                clock: Any = time.time, public_keys: Any = None,
                redeem_invite: Callable[[str, str, dict], dict] | None = None,
                pending_invites: Callable[[], list[dict]] | None = None,
                control: RelayControl | None = None, state_every: float = STATE_EVERY_SECONDS,
                clock_slack_seconds: int | None = None, stopping: asyncio.Event | None = None,
                leave_seconds: int | None = None) -> None:
    """Answer frames until the Worker refuses the node; a dropped connection is opened again.

    Refused at connect: 401 - the token (:class:`TokenRefused`); 403 / 409 - the registration, said with dbabrain.dev's
    own why (:class:`RegistrationRefused`); either ends this loop, never tried again here. Any other end (503, a network
    fault) is tried again after a wait doubling from 1 s to ``BACKOFF_MOST_SECONDS``, back to 1 s only after a
    connection that stayed open ``BACKOFF_KEPT_SECONDS``.

    ``accounts_of`` (2.3) - the accounts that may reach this node, ``[{"account", "tunnel_key_seconds",
    "allowed_apps"}]``. ``accounts_answered`` - given dbabrain.dev's ``accounts-ok`` terms (``[{account,
    tunnel_key_seconds_stated, tunnel_key_seconds}]``), so the node holds each key to the shorter of the two words; a
    term it cannot keep **stops the relay** with the reason (:class:`RelayError`) - until 2.3 it was said and the socket
    went on. ``redeem_invite(token_sha256, email, pass)`` answers ``{"ok", "why", "user"?}``; None takes no invitation.
    ``pending_invites`` - the live invitations, ``[{"token_sha256", "expires_at", "taken"?}]``, stated at connect and when
    they change (``taken``: one this node took already - not stated, and not withdrawn); ``control`` - messages put on the
    socket from this process. ``clock_slack_seconds`` - the pass's clock slack, read from the node's ``mcp_tools.json``
    when not given. ``stopping`` - set when this process is to stop: it leaves (:class:`_Departure`) within ``leave_seconds`` and returns; both the daemon's when not given (SIGTERM, and
    ``lib.app_timeout.leave_seconds``).

    A process under the scheduler's lease does not connect again once the lease names another node (:func:`lease_moved`): it
    waits for its daemon to end it.

    Every frame - a call or an invitation - is answered only while the node's registration holds
    (:func:`registration_of`, read again for each): a registration that lapses mid-run refuses each frame with why.
    dbabrain.dev is asked for its word on it again in time, connected or not (:func:`contact_due`): a node that runs its
    relay alone has nobody else to ask.
    """
    if connect is None:
        from websockets.asyncio.client import connect
    from dbabrain.mcp.server import FRAME_REQUESTS, PASS

    account = stored_account(node)
    node_id = node_id_of(node)
    slack = pass_clock_slack(node) if clock_slack_seconds is None else clock_slack_seconds
    seen = frame_pass.SeenIds()
    #: Passes signed before this may have been answered by the process before this one: its clock's lead allowed for.
    ours_from = clock() + slack
    refusals_said: set[str] = set()
    statements = Statements(accounts_of, pending_invites, clock=clock)
    heard: set[str] = set()
    stopped: list[RelayError] = []
    stopping = asyncio.Event() if stopping is None else stopping
    leave_seconds = app_timeout.leave_seconds() if leave_seconds is None else leave_seconds
    process = str(uuid.uuid4())

    # The key and the address of the link this connection runs on; `linked_again` ends the loop with that link.
    bound = bound_keys(node, public_keys=public_keys)

    def check(frame: dict[str, Any]) -> dict[str, Any]:
        passed = frame_pass.check_pass(frame, node_token=token, account=account, now=clock(), seen=seen,
                                       public_keys=bound, server=server, node_id=node_id, clock_slack_seconds=slack)
        if not accepts(node, str(passed.get("user") or "")):
            raise frame_pass.PassRefused(NOT_ACCEPTED)
        return passed

    async def answered_before(passed: Mapping[str, Any]) -> bool:
        """Was this frame answered before this process ran?

        ``seen`` is this process's own memory, and a pass outlives a restart by its term and the clock's slack - seven minutes
        as shipped: in them a frame taken off the wire ran a second time. Every call has its row before it runs, with its
        frame's id, so the store remembers what the process forgot. Asked only for a pass old enough to be one of those."""
        if int(passed["iat"]) >= ours_from:
            return False
        try:
            return await asyncio.to_thread(frame_answered, node, str(passed["id"]))
        except Exception as exc:  # noqa: BLE001 - whether it ran cannot be said: it does not run
            raise frame_pass.PassRefused("whether this frame was answered before this node started cannot be read "
                                         f"({type(exc).__name__})") from None

    def hear(text: str) -> None:
        if text not in heard:
            heard.add(text)
            _say(text)

    def told(frame: dict[str, Any]) -> bool:
        """dbabrain.dev's answers to what the node stated: said once each, never taken for a request. A term that
        cannot be kept raises :class:`RelayError` - the relay stops."""
        if frame.get("type") == "accounts-ok":
            hear(f"dbabrain node: dbabrain.dev routes {len(frame.get('routed') or [])} account(s) to this node")
            statements.routed(frame.get("routed"))
            for refused in frame.get("refused") or []:
                if statements.awaits(refused.get("account")):
                    continue  # its route is being made: stated again next turn
                hear(f"dbabrain node: dbabrain.dev did not route {refused.get('account') or '(the list)'} - "
                     f"{refused.get('why')}")
            try:
                accounts_answered(list(frame.get("accounts") or []))
            except Exception as exc:  # noqa: BLE001 - a key held to a term the node does not know: it stops
                raise RelayError(f"dbabrain.dev's key terms could not be kept ({type(exc).__name__}: {exc}) - the "
                                 "relay stops: no key is held to a term this node does not know.") from exc
            # dbabrain.dev's policy caps every key (the admin's too): a longer stated term is kept, and said here.
            for term in frame.get("accounts") or []:
                stated, issued = term.get("tunnel_key_seconds_stated"), term.get("tunnel_key_seconds")
                if isinstance(stated, int) and isinstance(issued, int) and stated > issued:
                    hear(f"dbabrain node: {term.get('account')}'s key lives {issued} s, dbabrain.dev's most - not the "
                         f"{stated} s stated")
            return True
        if frame.get("type") == "invite-ok":
            if not frame.get("ok"):
                hear(f"dbabrain node: dbabrain.dev did not take {frame.get('of') or 'an invitation'} "
                     f"{str(frame.get('token_sha256') or '')[:12]}... - {frame.get('why')}")
            return True
        return False

    async def registered() -> str:
        """'' while this node's registration holds; else why - asked for every frame."""
        return await asyncio.to_thread(registration_why, node, public_keys=public_keys, node_id=node_id)

    async def keep_contact() -> None:
        tried: float | None = None
        while True:
            await asyncio.sleep(state_every)
            every = await asyncio.to_thread(contact_due, node, tried_at=tried, now=clock(), public_keys=public_keys)
            if not every:
                continue
            tried = clock()
            try:
                await asyncio.to_thread(keep_status, node, public_keys=public_keys)
            except Exception as exc:  # noqa: BLE001 - said; the answer kept before is judged by its age, as it is
                _say(f"dbabrain node: dbabrain.dev's word on this node's registration was not refreshed "
                     f"({str(exc)[:200]}); asked again in {every} s")

    local = LocalMcp(node)
    gate = asyncio.Semaphore(MAX_IN_FLIGHT)
    backoff = 1.0
    refused: RelayError | None = None
    _leave_on_sigterm(stopping, leave_seconds)
    async with local.running(), _beside(keep_contact()):
        while refused is None and not stopping.is_set():
            if await asyncio.to_thread(lease_moved, node):
                hear("dbabrain node: another node holds the scheduler's lease, and its link takes the calls - this one stays "
                     "closed until its daemon ends it.")
                await _until_set(stopping, state_every)
                continue
            try:
                # The node_id goes with every connection; dbabrain.dev counts it only when registered for this token.
                headers = {"authorization": f"Bearer {token}", "x-dbabrain-node-id": node_id, PROCESS_HEADER: process}
                async with connect(socket_url(server), additional_headers=headers,
                                   ping_interval=20, ping_timeout=20, max_size=8 * 1024 * 1024) as socket:
                    if stopping.is_set():
                        break   # asked to stop while it connected: it states nothing, so no call is given to it
                    _say(f"dbabrain node connected to {server} - Claude can reach this machine's dbabrain now.")
                    opened = time.monotonic()

                    async def state(connected: bool = False) -> None:
                        for message in statements.due(connected=connected) + (control.drain() if control else []):
                            await socket.send(json.dumps(message))

                    async def keep_stating() -> None:
                        try:
                            while True:
                                await asyncio.sleep(state_every)
                                if await asyncio.to_thread(linked_again, node, token):
                                    stopped.append(TokenRefused(LINKED_AGAIN))
                                    await socket.close()
                                    return
                                await state()
                        except Exception:  # noqa: BLE001 - the socket closed: the next connection states it all
                            return

                    await state(connected=True)

                    async def refuse_frame(frame: dict[str, Any], why: str) -> None:
                        # The second layer said no: the reason to the person, the tool never run.
                        if why not in refusals_said:
                            refusals_said.add(why)
                            _say(f"dbabrain node: refused a frame - {why}")
                        await socket.send(json.dumps({
                            "id": frame.get("id"), "status": 200, "headers": {"content-type": "application/json"},
                            "body": frame_pass.refusal_body(str(frame.get("body") or ""), why)}))

                    async def handle(raw: str) -> None:
                        try:
                            frame = json.loads(raw)
                        except ValueError:
                            return
                        # Before the turn: these two words are about the requests that may be holding every place in it.
                        if departure.told(frame):
                            return
                        async with gate:
                            if frame.get("type") == "ping":
                                await socket.send(json.dumps({"type": "pong"}))
                                return
                            try:
                                if told(frame):
                                    return
                            except RelayError as exc:
                                stopped.append(exc)
                                await socket.close()
                                return
                            if await asyncio.to_thread(linked_again, node, token):
                                # Not answered at all: who sent it is not whom this node belongs to any more.
                                stopped.append(TokenRefused(LINKED_AGAIN))
                                await socket.close()
                                return
                            why = await registered()
                            if frame.get("type") == "invite-redeem":
                                if why:
                                    await socket.send(json.dumps({"type": "invite-result", "id": frame.get("id"),
                                                                  "ok": False, "why": why[:300]}))
                                    return
                                answer = await redeem(frame, redeem_invite=redeem_invite, check=check)
                                await socket.send(json.dumps(answer))
                                if answer["ok"]:
                                    # dbabrain.dev makes the route from this answer; the accounts, stated after it,
                                    # bring the account's key term - without it the person's first call is refused.
                                    statements.await_route(str(frame.get("email") or ""))
                                    await asyncio.sleep(min(1.0, state_every))
                                    await state()
                                return
                            if why:
                                await refuse_frame(frame, f"this node's registration does not hold - {why}")
                                return
                            try:
                                passed = check(frame)
                                if await answered_before(passed):
                                    raise frame_pass.PassRefused(frame_pass.ANSWERED)
                            except frame_pass.PassRefused as exc:
                                await refuse_frame(frame, str(exc))
                                return
                            # This frame's task alone sees its pass (two people's frames never mix).
                            passing = PASS.set(dict(passed))
                            rows: list[str] = []
                            noting = FRAME_REQUESTS.set(rows)
                            try:
                                reply = await local.answer(frame)
                            finally:
                                FRAME_REQUESTS.reset(noting)
                                PASS.reset(passing)
                            await socket.send(json.dumps({**reply, "node_request_id": node_request_id(rows)}))

                    tasks: set[asyncio.Task] = set()
                    departure = _Departure(socket, tasks, stopping=stopping, leave_seconds=leave_seconds,
                                           taken=functools.partial(link_taken, node))
                    stating = asyncio.create_task(keep_stating())
                    departing = asyncio.create_task(departure.run(stating.cancel))
                    try:
                        async for raw in socket:
                            task = asyncio.create_task(handle(raw))
                            tasks.add(task)
                            task.add_done_callback(tasks.discard)
                    finally:
                        stating.cancel()
                        departing.cancel()
                        # A frame's task ends with its socket: its answer has nowhere to go, and the next connection
                        # must not share the loop with what the last one left. Only the waiting ends - a tool
                        # already running in a thread finishes there and is recorded as it ends.
                        for task in list(tasks):
                            task.cancel()
                        if time.monotonic() - opened >= BACKOFF_KEPT_SECONDS:
                            backoff = 1.0
                if stopped:
                    refused = stopped[0]
                    break
            except Exception as exc:  # noqa: BLE001 - every way a connection ends, said once
                if stopped:
                    refused = stopped[0]
                    break
                status = getattr(getattr(exc, "response", None), "status_code", None)
                # Raised once out of the SDK's context: inside it a task group wraps it in a group.
                if status == 401:
                    refused = TokenRefused(f"dbabrain.dev refused this node's token ({status}) - it was unlinked; "
                                           "run `dbabrain mcp connect --relink`.")
                    break
                if status in (403, 409):
                    # Not the token: the registration. Until 2.3 a 403 set the token aside and a 409 was tried again
                    # each minute, for ever - each try a request row on dbabrain.dev, and none could pass before the
                    # node held another certificate.
                    refused = RegistrationRefused(
                        f"dbabrain.dev refused this node's connection ({status}): "
                        f"{refused_why(exc) or 'no reason given'}. Its admin registers it again - `dbabrain mcp "
                        "register \"@admin.json\"` on this node (after `dbabrain mcp connect --relink` when the node token "
                        "itself is no longer live); until then it does not try again.")
                    break
                # Anything else is taken for passing - 503 (dbabrain.dev's registry not read, or the connection not
                # recorded), a network fault: tried again after a wait that doubles to a minute, never in a loop.
                _say(f"dbabrain node: the connection ended ({type(exc).__name__}: {str(exc)[:160]}); "
                     f"again in {int(backoff)} s")
            if once:
                break
            await _until_set(stopping, backoff)
            backoff = min(backoff * 2, BACKOFF_MOST_SECONDS)
    if refused is not None:
        raise refused


def _token_or_why(node: Any) -> tuple[str, str]:
    """``(token, '')``, or ``('', why)`` when the store the token is kept in cannot be read."""
    try:
        return stored_token(node), ""
    except Exception as exc:  # noqa: BLE001 - said: the token lives there
        return "", (f"this node's registration cannot be read from its store ({type(exc).__name__}: {exc}) - the "
                    "store's passphrase is DBABRAIN_SECRET_KEY")


#: How often a node waiting on a token dbabrain.dev takes no more asks it whether another machine was put in its place
#: (:func:`replaced_told`). Each ask is a request on dbabrain.dev, and the answer changes once, if ever.
REPLACED_ASK_SECONDS = 3600


def replaced_told(node: Any, record: Any, *, get: Any = None, public_keys: Any = None) -> bool:
    """Was another machine put in this node's place? Asked of dbabrain.dev with the token it takes no more - ``record``,
    what the node held when it was refused - and said on the node's chat when it was (``told.node_replaced``): True
    then, and the asking is over.

    dbabrain.dev ends a node's token when another machine is linked with its account, and that machine takes the
    node's id only by the admin's yes on dbabrain.dev's page - minutes later, or days. The node it happened to holds
    nothing dbabrain.dev still takes, so nobody can tell it: it asks. Anything but that answer is not one - a token
    that merely ended, dbabrain.dev out of reach, a server record that does not hold - and is asked again later, the
    reason said here; nothing is raised, for the wait for a new link goes on beside this."""
    from dbabrain.db import node_certificate
    from dbabrain.mcp import told

    try:
        server = node_certificate.server_of(record, public_keys=public_keys)
        status, answer = (get or node_certificate._get)(f"{server}/node/status",
                                                        {"authorization": f"Bearer {record.node_token}"})
    except Exception as exc:  # noqa: BLE001 - said; not an answer, so asked again
        _say(f"dbabrain node: dbabrain.dev was not asked whether another machine took this node's place "
             f"({type(exc).__name__}: {exc}) - asked again in {REPLACED_ASK_SECONDS} s.")
        return False
    if status != 401 or not isinstance(answer, Mapping) or answer.get("state") != "replaced":
        return False
    told.node_replaced(node, str(answer.get("node_id") or ""), answer.get("approved_at"), answer.get("replaced_at"))
    return True


def wait_for_token(node: Any, *, refused: str = "", sleep: Any = time.sleep,
                   wait: int = LINK_WAIT_SECONDS, replaced: Callable[[], bool] | None = None) -> str:
    """The node token, waited for rather than asked for: the store is read again on every turn (the
    token arrives from another process), and a token the Worker refused is not one to connect with.

    ``replaced`` - a refused token's :func:`replaced_told` - is asked on the first turn and then once in every
    :data:`REPLACED_ASK_SECONDS` of the wait, until it answers that it was said: the one thing dbabrain.dev is asked
    while a node waits for its link."""
    said = False
    waited = 0
    while True:
        token, unreadable = _token_or_why(node)
        if token and token != refused:
            return token
        if not said:
            if unreadable:
                why = unreadable
            elif refused:
                why = "its token was refused - link it again by hand: `dbabrain mcp connect --relink`"
            else:
                why = "it is not linked - link it once by hand: `dbabrain mcp connect`"
            _say(f"dbabrain node: {why}; waiting for a token (read again every {wait} s).")
            said = True
        if replaced is not None and waited % REPLACED_ASK_SECONDS < wait and replaced():
            replaced = None
        sleep(wait)
        waited += wait


def _held_now(node: Any) -> Any:
    """What the store holds for this node now (:func:`held`); None when it cannot be read."""
    try:
        return held(node)
    except Exception:  # noqa: BLE001 - the caller says it
        return None


def _registration_held(node: Any) -> tuple[str, str] | None:
    """``(node token, certificate)`` as the store holds them now; None when it cannot be read."""
    record = _held_now(node)
    return None if record is None else (record.node_token, record.certificate)


def wait_for_new_registration(node: Any, *, refused: tuple[str, str] | None, sleep: Any = time.sleep,
                              wait: int = LINK_WAIT_SECONDS) -> None:
    """After dbabrain.dev refused this node's registration at connect (:class:`RegistrationRefused`): the store read
    again every ``wait`` seconds - never dbabrain.dev - until it holds another certificate or another token than the
    ``refused`` pair, which a ``dbabrain mcp register`` (or a relink) by hand writes there. Said once."""
    said = False
    while True:
        now = _registration_held(node)
        if now is not None and now != refused:
            return
        if not said:
            unreadable = " (the store cannot be read now - its passphrase is DBABRAIN_SECRET_KEY)" if now is None else ""
            _say(f"dbabrain node: waiting for a new registration certificate in the store{unreadable}; read again "
                 f"every {wait} s - dbabrain.dev is not asked meanwhile.")
            said = True
        sleep(wait)


def wait_until_ready(ready: Callable[[], str], *, sleep: Any = time.sleep, wait: int = LINK_WAIT_SECONDS) -> None:
    """As a service: ``ready()`` asked again every ``wait`` seconds until it answers '' - its why said once."""
    said = ""
    while True:
        why = ready()
        if not why:
            return
        if why != said:
            _say(f"dbabrain mcp connect: the relay does not start - {why} Waiting (read again every {wait} s).")
            said = why
        sleep(wait)


def connect_node(node: Any, *, accounts_of: Callable[[], list[dict]], accounts_answered: Callable[[list], None],
                 ready: Callable[[], str], relink: bool = False,
                 wait_for_link: bool = False, sleep: Any = time.sleep, run: Any = None,
                 post: Any = _post, public_keys: Any = None,
                 redeem_invite: Callable[[str, str, dict], dict] | None = None,
                 pending_invites: Callable[[], list[dict]] | None = None,
                 control: RelayControl | None = None, get: Any = None) -> None:
    """``dbabrain mcp connect``: link this machine once (with its dbabrain key, at the address the key names - there
    is no other way), then - only once it holds a server record that holds and ``ready()`` answers '' (its linked
    account an admin of its users, its registration holding) - keep its node connected to the record's address
    (``serve`` says the rest). Linking needs nothing of ``ready``: a node is linked before it registers. By hand a node
    not ready ends saying why; as a service (``wait_for_link``) it waits, saying why once - and while it waits on a
    token dbabrain.dev takes no more, it asks now and then whether another machine was put in its place
    (:func:`replaced_told`, with ``get``)."""
    run = run or (lambda token: asyncio.run(serve(node, server=server_of(node, public_keys=public_keys), token=token,
                                                  accounts_of=accounts_of, redeem_invite=redeem_invite,
                                                  pending_invites=pending_invites, control=control,
                                                  accounts_answered=accounts_answered, public_keys=public_keys)))

    def ready_here() -> str:
        # The address first: a node linked before 2.3 holds no server record and is told to relink - never connected
        # to an address nobody signed.
        return server_why(node, public_keys=public_keys) or service_why(node, public_keys=public_keys) or ready()

    if wait_for_link:
        refused = ""
        replaced = None
        while True:
            token = wait_for_token(node, refused=refused, sleep=sleep, replaced=replaced)
            wait_until_ready(ready_here, sleep=sleep)
            record = _held_now(node)
            connected_with = None if record is None else (record.node_token, record.certificate)
            try:
                run(token)
                return
            except TokenRefused as exc:
                _say(str(exc))
                refused = token
                replaced = None
                if not linked_again(node, token):
                    # Not this node's own new link: somebody linked another machine with its account or key, or it was unlinked.
                    from dbabrain.mcp import told

                    told.link_ended(node)
                    if record is not None and record.node_token == token:
                        # Whether that machine then took this node's id is asked with what the node held when it was
                        # refused: nothing more is read of the store for it.
                        replaced = functools.partial(replaced_told, node, record, get=get, public_keys=public_keys)
            except RegistrationRefused as exc:
                # Said once; then only the store is read until it holds another certificate (or token) - trying the
                # same one again cannot pass, and each try is a request on dbabrain.dev.
                _say(str(exc))
                wait_for_new_registration(node, refused=connected_with, sleep=sleep)
            except RelayError as exc:
                # Not the token's fault (a term not kept, a registration that lapsed): said, then - after a wait, never
                # in a loop against dbabrain.dev - ready is asked again.
                _say(str(exc))
                sleep(LINK_WAIT_SECONDS)
    token, unreadable = ("", "") if relink else _token_or_why(node)
    if unreadable:
        raise RelayError(f"{unreadable} - the node token is kept there.")
    if not token:
        answer = link_by_key(node, post=post, public_keys=public_keys, name=machine_name())
        token = str(answer["node_token"])
        store_token(node, token, str(answer.get("email") or ""), str(answer.get("server_record") or ""))
        _say(f"linked this machine to Claude for {answer.get('email')} at {answer['server']} with this node's dbabrain "
             f"key; the token is sealed in the node's store. {link_that_ended(answer.get('ended', ''), here=machine_name())}")
    why = ready_here()
    if why:
        raise RelayError(f"the relay does not start - {why}")
    run(token)
