"""A node states its invitations and its accounts' terms; dbabrain.dev routes only redeemed invitations (2.3 A8, UC-440).

The operator, 2026-12-17: other people, each signed in with their own email, reach his worker's node, which then
decides each person's rights - and an admin may invite a person without knowing their email. dbabrain.dev learns
both only from the node, over the node's own socket: the accounts at connect, again when they change (a user added
to the node's file must not wait for a restart), and the live invitations by their token's SHA-256 alone. An
invitation dbabrain.dev hands back is checked like any frame - signed for this node, for the email that signed in,
over the invitation's own text - and only the node's ``redeem_invite`` decides. Each relayed call sees its own
verified pass (``server.PASS``) and no other. The Worker's half: ``connector/worker/src/routes.ts`` and
``node-relay.ts``.

2.3 (the operator, 2026-12-17: *no registration, no relay*; no exceptions): the accounts and dbabrain.dev's terms are
required of every relay, a term the node cannot keep stops it, a node with no node_id does not connect, and every
frame - a call or an invitation - is answered only while the registration holds, checked for each one.
"""

from __future__ import annotations

import asyncio
import base64
import json
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from dbabrain.lib import dbabrain_key
from dbabrain.lib import frame_pass as fp

pytest.importorskip("mcp.server")
from dbabrain.mcp import relay  # noqa: E402

OWNER, ALICE = "owner@example.com", "alice@example.com"
TOKEN = "token-1"
HASH = "c" * 64
NODE_ID = "11111111-1111-4111-8111-111111111111"
SERVER = "https://relay.example"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class _Worker:
    def __init__(self) -> None:
        self.private = Ed25519PrivateKey.generate()
        x = _b64(self.private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))
        self.skid = dbabrain_key.skid_of(x)
        self.keys = {self.skid: x}

    def sign(self, payload: dict) -> str:
        head = f"dbbf1.{_b64(json.dumps(payload).encode())}"
        return f"{head}.{_b64(self.private.sign(head.encode()))}"

    def frame(self, *, fid: str, user: str, body: str, **extra) -> dict:
        now = int(time.time())
        payload = {"v": 1, "id": fid, "user": user, "account": OWNER, "node": fp.sha256_hex(TOKEN),
                   "body": fp.sha256_hex(body), "iat": now, "exp": now + 120, "skid": self.skid, "node_id": NODE_ID,
                   "request_id": str(uuid.uuid4()), "server": SERVER}
        return {"id": fid, "headers": {"x-dbabrain-user": user}, "body": body, "pass": self.sign(payload), **extra}

    def record(self) -> str:
        payload = {"v": 1, "skid": self.skid, "server": SERVER, "node": fp.sha256_hex(TOKEN), "issued_at": 1797494400}
        head = f"dbbu1.{_b64(json.dumps(payload).encode())}"
        return f"{head}.{_b64(self.private.sign(head.encode()))}"

    def invitation(self, *, fid="inv-1", email=ALICE, digest=HASH, body=None) -> dict:
        text = body if body is not None else relay.invite_body(email, digest)
        return self.frame(fid=fid, user=email, body=text, type="invite-redeem", email=email, token_sha256=digest)


class _Socket:
    """The Worker's end: frames to hand the node (each after a pause), and what the node sent back."""

    def __init__(self, frames: list[str], *, last_wait: float = 0.2, pause: float = 0.0) -> None:
        self.frames, self.sent, self.last_wait, self.pause = list(frames), [], last_wait, pause

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_a):
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.frames:
            await asyncio.sleep(self.last_wait)
            raise StopAsyncIteration
        await asyncio.sleep(self.pause)
        return self.frames.pop(0)

    async def send(self, text):
        self.sent.append(json.loads(text))

    async def close(self):
        # The relay closes its socket when it stops (a term it cannot keep): nothing to close here.
        self.frames = []

    def of_type(self, kind: str) -> list[dict]:
        return [m for m in self.sent if m.get("type") == kind]


@pytest.fixture
def worker() -> _Worker:
    LINKED["worker"] = _Worker()
    return LINKED["worker"]


@pytest.fixture
def local(monkeypatch):
    """The node's MCP server stood in for: what each frame saw as its pass is kept."""
    seen: list[dict] = []

    class _Local:
        def __init__(self, _node):
            pass

        def running(self):
            @asynccontextmanager
            async def nothing():
                yield
            return nothing()

        async def answer(self, frame):
            from dbabrain.mcp.server import PASS

            await asyncio.sleep(0.01)
            seen.append(dict(PASS.get()))
            return {"id": frame["id"], "status": 200, "headers": {}, "body": "{}"}

    monkeypatch.setattr(relay, "LocalMcp", _Local)
    return seen


#: The Worker of the test that runs now: the node it is linked to holds its server record.
LINKED: dict[str, _Worker] = {}


def _node(tmp_path, node_id=NODE_ID):
    from dbabrain.db.node_certificate import Held

    record = LINKED["worker"].record() if LINKED.get("worker") else ""

    return type("N", (), {"secrets": lambda self: {}, "data_dir": Path(tmp_path), "node_id": node_id,
                          "registration": lambda self: Held(node_id=node_id, account=OWNER, node_token=TOKEN,
                                                            server_record=record)})()


#: Why the node's registration does not hold ('' while it does) - the test's word; the relay's own tests hold the check.
REGISTRATION = {"why": ""}


@pytest.fixture(autouse=True)
def _shared_node_id(monkeypatch):
    """The node_id is the shared store's (db.mcp_requests.node_id); here the fake node's field - and its registration
    holds unless a test says why not."""
    def node_id_of(node):
        if not getattr(node, "node_id", ""):
            raise relay.RelayError("this node's store holds no node_id - nothing was sent.")
        return node.node_id

    REGISTRATION["why"] = ""
    monkeypatch.setattr(relay, "node_id_of", node_id_of)
    monkeypatch.setattr(relay, "registration_why", lambda _node, **_k: REGISTRATION["why"])
    monkeypatch.setattr(relay, "accepts", lambda _node, _account: True)
    monkeypatch.setattr(relay, "frame_answered", lambda _node, _frame_id: False)


#: What every relay is given (2.3: required) - a test states its own where it is about them.
STATED = {"accounts_of": list, "accounts_answered": lambda _terms: None, "clock_slack_seconds": 300}


def _serve(worker, tmp_path, socket, *, node_id=NODE_ID, connected=None, **kwargs):
    def connect(*_a, **k):
        if connected is not None:
            connected.append(k.get("additional_headers") or {})
        return socket

    asyncio.run(relay.serve(_node(tmp_path, node_id), server="https://relay.example", token=TOKEN,
                            connect=connect, once=True, public_keys=worker.keys, **{**STATED, **kwargs}))


ACCOUNTS = [{"account": OWNER, "tunnel_key_seconds": 31_536_000, "allowed_apps": ["claude.ai"]},
            {"account": ALICE, "tunnel_key_seconds": 259_200, "allowed_apps": ["claude.ai"]}]


def test_the_accounts_are_stated_first_thing_after_connecting(worker, local, tmp_path):
    socket = _Socket([])

    _serve(worker, tmp_path, socket, accounts_of=lambda: ACCOUNTS)

    assert socket.sent[0] == {"type": "accounts", "accounts": ACCOUNTS}


def test_a_node_with_no_accounts_states_an_empty_list_once(worker, local, tmp_path):
    socket = _Socket([], last_wait=0.1)

    _serve(worker, tmp_path, socket, state_every=0.02)

    assert socket.sent == [{"type": "accounts", "accounts": []}]


def test_the_accounts_are_stated_again_when_they_change_and_not_while_they_do_not(worker, local, tmp_path):
    lists = [ACCOUNTS[:1]]
    socket = _Socket([], last_wait=0.3)

    async def run():
        asyncio.get_running_loop().call_later(0.1, lists.append, ACCOUNTS)
        await relay.serve(_node(tmp_path), server="https://relay.example", token=TOKEN,
                          connect=lambda *_a, **_k: socket, once=True, public_keys=worker.keys,
                          **{**STATED, "accounts_of": lambda: lists[-1]}, state_every=0.02)

    asyncio.run(run())

    assert [m["accounts"] for m in socket.of_type("accounts")] == [ACCOUNTS[:1], ACCOUNTS]


def test_a_route_dbabrain_dev_refused_is_said_once(worker, local, tmp_path, capsys):
    answer = json.dumps({"type": "accounts-ok", "routed": [OWNER],
                         "refused": [{"account": ALICE, "why": "already routed to another node"}]})
    socket = _Socket([answer, answer])

    _serve(worker, tmp_path, socket, accounts_of=lambda: ACCOUNTS)

    err = capsys.readouterr().err
    assert err.count("did not route alice@example.com - already routed to another node") == 1
    assert local == [], "an answer to the node's own statement is never taken for a request"


def test_a_key_term_above_dbabrain_devs_most_is_said_at_the_most_it_is_issued_for(worker, local, tmp_path, capsys):
    """The operator, 2026-12-17: a node stating more than 14 days is accepted, and the answer says 14 days."""
    answer = json.dumps({"type": "accounts-ok", "routed": [OWNER, ALICE], "refused": [], "accounts": [
        {"account": OWNER, "tunnel_key_seconds_stated": 31_536_000, "tunnel_key_seconds": 1_209_600},
        {"account": ALICE, "tunnel_key_seconds_stated": 259_200, "tunnel_key_seconds": 259_200}]})

    _serve(worker, tmp_path, _Socket([answer, answer]), accounts_of=lambda: ACCOUNTS)

    err = capsys.readouterr().err
    assert err.count(f"{OWNER}'s key lives 1209600 s, dbabrain.dev's most - not the 31536000 s stated") == 1
    assert ALICE + "'s key" not in err, "a term within the policy is not worth a line"


def test_dbabrain_devs_terms_reach_the_nodes_users_so_each_key_is_held_to_the_shorter(worker, local, tmp_path):
    """Plan 0b.9: the node holds each key to the shorter of its word and dbabrain.dev's - so the terms dbabrain.dev
    answered must reach the node's users (``NodeUsers.accounts_answered``), not only a line on stderr."""
    terms = [{"account": OWNER, "tunnel_key_seconds_stated": 31_536_000, "tunnel_key_seconds": 1_209_600}]
    answer = json.dumps({"type": "accounts-ok", "routed": [OWNER], "refused": [], "accounts": terms})
    heard = []

    _serve(worker, tmp_path, _Socket([answer]), accounts_of=lambda: ACCOUNTS[:1], accounts_answered=heard.append)

    assert heard == [terms]


def test_a_term_the_node_cannot_keep_stops_the_relay(worker, local, tmp_path):
    # Until 2.3 it was said and the socket went on - and that account's keys were held to the node's word alone.
    answer = json.dumps({"type": "accounts-ok", "routed": [OWNER], "refused": [], "accounts": [
        {"account": OWNER, "tunnel_key_seconds": "two weeks"}]})

    def kept(terms):
        raise ValueError(f"no whole number of seconds: {terms[0]['tunnel_key_seconds']!r}")

    with pytest.raises(relay.RelayError, match="could not be kept .*the relay stops"):
        _serve(worker, tmp_path, _Socket([answer]), accounts_answered=kept)


def test_a_relay_is_given_its_accounts_and_dbabrain_devs_terms_or_does_not_start(worker, tmp_path):
    import inspect

    required = {name for name, item in inspect.signature(relay.serve).parameters.items()
                if item.kind is item.KEYWORD_ONLY and item.default is inspect.Parameter.empty}
    assert {"accounts_of", "accounts_answered"} <= required


def test_a_frame_is_refused_while_the_registration_does_not_hold(worker, local, tmp_path, capsys):
    REGISTRATION["why"] = "the registration certificate was revoked (dbabrain.dev, 2026-12-17T08:00:00Z)"
    call = '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"list-targets","arguments":{}}}'
    socket = _Socket([json.dumps(worker.frame(fid="a", user=OWNER, body=call)), json.dumps(worker.invitation())])

    _serve(worker, tmp_path, socket, redeem_invite=lambda *_a: pytest.fail("the node decided an invitation"))

    assert local == [], "no tool ran"
    replies = {reply.get("id"): reply for reply in socket.sent if reply.get("id")}
    assert "was revoked" in json.loads(replies["a"]["body"])["result"]["content"][0]["text"]
    assert replies["inv-1"]["ok"] is False and "was revoked" in replies["inv-1"]["why"]


def test_a_broken_list_is_said_and_nothing_is_stated(worker, local, tmp_path, capsys):
    socket = _Socket([])

    _serve(worker, tmp_path, socket, accounts_of=lambda: 1 / 0)

    assert socket.of_type("accounts") == []
    assert "its accounts could not be read" in capsys.readouterr().err


def test_live_invitations_are_stated_by_hash_and_a_withdrawn_one_is_revoked(worker, local, tmp_path):
    later = int(time.time()) + 3600
    invites = [[{"token_sha256": HASH, "expires_at": later}, {"token_sha256": "d" * 64, "expires_at": later},
                {"token_sha256": "e" * 64, "expires_at": int(time.time()) - 1}, {"token_sha256": "not-a-hash",
                                                                                   "expires_at": later}]]
    socket = _Socket([], last_wait=0.3)

    async def run():
        asyncio.get_running_loop().call_later(0.1, invites.append, invites[0][:1])
        await relay.serve(_node(tmp_path), server="https://relay.example", token=TOKEN,
                          connect=lambda *_a, **_k: socket, once=True, public_keys=worker.keys,
                          pending_invites=lambda: invites[-1], state_every=0.02, **STATED)

    asyncio.run(run())

    assert socket.of_type("invite") == [{"type": "invite", "token_sha256": HASH, "expires_at": later},
                                        {"type": "invite", "token_sha256": "d" * 64, "expires_at": later}]
    assert socket.of_type("invite-revoke") == [{"type": "invite-revoke", "token_sha256": "d" * 64}]


def test_an_invitation_taken_here_is_not_withdrawn_there_until_its_yes_stands_no_more():
    """dbabrain.dev may not have heard the yes. Withdrawn there, the link of the person who has to open it again is dead."""
    later = int(time.time()) + 3600
    live = [{"token_sha256": HASH, "expires_at": later}]
    statements = relay.Statements(pending_invites=lambda: live)
    assert statements.due(connected=True) == [{"type": "invite", "token_sha256": HASH, "expires_at": later}]

    live[0]["taken"] = True
    assert statements.due() == [], "taken: dbabrain.dev is not told that it ended"
    assert statements.due(connected=True) == [], "nor on the next connection, nor is it stated as a new one"
    live.clear()
    assert statements.due() == [{"type": "invite-revoke", "token_sha256": HASH}], "the tie it made has ended"


def test_a_node_started_again_withdraws_a_taken_invitation_too_once_its_yes_stands_no_more():
    live = [{"token_sha256": HASH, "expires_at": int(time.time()) + 3600, "taken": True}]
    statements = relay.Statements(pending_invites=lambda: live)
    assert statements.due(connected=True) == []

    live.clear()

    assert statements.due() == [{"type": "invite-revoke", "token_sha256": HASH}]


def test_an_invitation_made_in_this_process_goes_onto_the_socket(worker, local, tmp_path):
    control = relay.RelayControl()
    control.send_control({"type": "invite", "token_sha256": HASH, "expires_at": 1})
    with pytest.raises(ValueError):
        control.send_control({"type": "accounts", "accounts": []})
    socket = _Socket([])

    _serve(worker, tmp_path, socket, control=control)

    assert socket.of_type("invite") == [{"type": "invite", "token_sha256": HASH, "expires_at": 1}]


def _redeemed(worker, tmp_path, frame, **kwargs) -> dict:
    socket = _Socket([json.dumps(frame)])
    _serve(worker, tmp_path, socket, **kwargs)
    [answer] = socket.of_type("invite-result")
    return answer


class _RoutingSocket(_Socket):
    """dbabrain.dev's end as it is: an email is routed only ``after`` that many statements since its invitation was
    answered, and each statement is answered with the terms of those routed."""

    def __init__(self, frames, *, routed, after: int = 1, **kwargs) -> None:
        super().__init__(frames, **kwargs)
        self.routed, self.after, self.taken = set(routed), after, None

    async def __anext__(self):
        if not self.frames:
            deadline = time.monotonic() + self.last_wait
            while not self.frames and time.monotonic() < deadline:
                await asyncio.sleep(0.005)
        if not self.frames:
            raise StopAsyncIteration
        return self.frames.pop(0)

    async def send(self, text):
        await super().send(text)
        message = self.sent[-1]
        if message.get("type") == "invite-result" and message["ok"]:
            self.taken = 0
        if message.get("type") == "accounts":
            if self.taken is not None:
                self.taken += 1
                if self.taken >= self.after:
                    self.routed.add(ALICE)
            here = [entry["account"] for entry in message["accounts"] if entry["account"] in self.routed]
            self.frames.append(json.dumps({
                "type": "accounts-ok", "routed": here,
                "accounts": [{"account": a, "tunnel_key_seconds": 1_209_600, "tunnel_key_seconds_stated": 1_209_600} for a in here],
                "refused": [{"account": entry["account"], "why": "not routed to this node"} for entry in message["accounts"]
                            if entry["account"] not in self.routed]}))


@pytest.mark.parametrize("after", [1, 3])
def test_whoever_takes_an_invitation_has_their_key_term_at_once(worker, local, tmp_path, capsys, after):
    """2026-12-23: a user tied to the node before opened a new invitation. The node's list had not changed, so nothing
    was stated, dbabrain.dev's term for the account never came, and each of the person's calls was refused."""
    terms = []
    socket = _RoutingSocket([json.dumps(worker.invitation())], routed=[OWNER], after=after, last_wait=0.5)

    _serve(worker, tmp_path, socket, accounts_of=lambda: ACCOUNTS, state_every=0.02,
           redeem_invite=lambda *_a: {"ok": True, "why": "", "user": "alice"},
           accounts_answered=lambda said: terms.append([term["account"] for term in said]))

    assert terms[0] == [OWNER] and terms[-1] == [OWNER, ALICE]
    stated = len(socket.of_type("accounts"))
    assert stated - (1 + after) in (0, 1), "stated until it is routed; one turn may pass before the answer is read"
    assert capsys.readouterr().err.count("did not route alice@example.com") == 1, "said of the first connection alone"


def test_an_invitation_dbabrain_dev_never_routes_is_said_and_given_up(monkeypatch, worker, local, tmp_path, capsys):
    monkeypatch.setattr(relay, "ROUTE_AWAITED_SECONDS", 0.1)
    socket = _RoutingSocket([json.dumps(worker.invitation())], routed=[OWNER], after=10_000, last_wait=0.5)

    _serve(worker, tmp_path, socket, accounts_of=lambda: ACCOUNTS, state_every=0.02,
           redeem_invite=lambda *_a: {"ok": True, "why": "", "user": "alice"})

    assert 2 < len(socket.of_type("accounts")) < 12, "a few turns, not for ever"
    assert "did not route alice@example.com within" in capsys.readouterr().err


def test_a_refused_invitation_states_nothing_again(worker, local, tmp_path):
    socket = _RoutingSocket([json.dumps(worker.invitation())], routed=[OWNER], last_wait=0.2)

    _serve(worker, tmp_path, socket, accounts_of=lambda: ACCOUNTS, state_every=0.02,
           redeem_invite=lambda *_a: {"ok": False, "why": "the invitation ended"})

    assert len(socket.of_type("accounts")) == 1


def test_an_invitation_the_node_takes_is_answered_ok_with_its_user(worker, local, tmp_path):
    asked = []

    def redeem_invite(digest, email, passed):
        asked.append((digest, email, passed["user"], passed["account"]))
        return {"ok": True, "why": "", "user": "alice"}

    answer = _redeemed(worker, tmp_path, worker.invitation(), redeem_invite=redeem_invite)

    assert answer == {"type": "invite-result", "id": "inv-1", "ok": True, "why": "", "user": "alice"}
    assert asked == [(HASH, ALICE, ALICE, OWNER)]


@pytest.mark.parametrize("why", ["no such invitation", "the invitation ended", "the invitation was used"])
def test_an_unknown_ended_or_used_invitation_is_answered_with_the_nodes_why(worker, local, tmp_path, why):
    answer = _redeemed(worker, tmp_path, worker.invitation(), redeem_invite=lambda *_a: {"ok": False, "why": why})

    assert (answer["ok"], answer["why"]) == (False, why)
    assert "user" not in answer


def test_a_node_without_invitations_takes_none(worker, local, tmp_path):
    answer = _redeemed(worker, tmp_path, worker.invitation())

    assert (answer["ok"], answer["why"]) == (False, "this node takes no invites")


def test_an_invitation_whose_text_is_not_its_pass_is_refused_before_the_node_decides(worker, local, tmp_path):
    asked = []
    forged = worker.invitation(body=relay.invite_body("mallory@example.com", HASH))

    answer = _redeemed(worker, tmp_path, forged, redeem_invite=lambda *a: asked.append(a) or {"ok": True})

    assert (answer["ok"], answer["why"]) == (False, "the invitation does not match its pass")
    assert asked == []


def test_an_invitation_not_signed_for_this_node_is_refused(worker, local, tmp_path):
    frame = _Worker().invitation()

    answer = _redeemed(worker, tmp_path, frame, redeem_invite=lambda *_a: {"ok": True})

    assert answer["ok"] is False and "not signed by dbabrain.dev" in answer["why"]


def test_the_node_id_goes_with_the_connection_and_a_node_without_one_does_not_connect(worker, local, tmp_path):
    seen: list[dict] = []
    _serve(worker, tmp_path, _Socket([]), connected=seen)

    assert seen[0]["x-dbabrain-node-id"] == NODE_ID
    # Until 2.3 a node with no node_id connected as before 2.3 did; now it relays nothing.
    with pytest.raises(relay.RelayError, match="holds no node_id"):
        _serve(worker, tmp_path, _Socket([]), node_id="", connected=seen)
    assert len(seen) == 1


def test_the_invitation_link_names_the_node_id():
    assert relay.invite_url("https://mcp.dbabrain.dev/", NODE_ID, "tok") == f"https://mcp.dbabrain.dev/invite/{NODE_ID}/tok"


def test_each_answer_frame_names_the_node_request_its_frame_made_or_none(worker, monkeypatch, tmp_path):
    """oracle/0005: beside the MCP answer, never inside it, a frame's answer names the node's own request id - the one
    ``mcp_requests`` row the frame made - so dbabrain.dev can write it on its row; a frame that made none names none."""
    made = {"a": ["2d2d2d2d-2d2d-4d2d-8d2d-2d2d2d2d2d2d"], "o": []}

    class _Local:
        def __init__(self, _node):
            pass

        def running(self):
            @asynccontextmanager
            async def nothing():
                yield
            return nothing()

        async def answer(self, frame):
            from dbabrain.mcp.server import FRAME_REQUESTS

            FRAME_REQUESTS.get().extend(made[frame["id"]])
            return {"id": frame["id"], "status": 200, "headers": {}, "body": "{\"result\":{}}"}

    monkeypatch.setattr(relay, "LocalMcp", _Local)
    call = '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
    socket = _Socket([json.dumps(worker.frame(fid="a", user=ALICE, body=call)),
                      json.dumps(worker.frame(fid="o", user=OWNER, body=call))])

    _serve(worker, tmp_path, socket, accounts_of=lambda: ACCOUNTS)

    replies = {m["id"]: m for m in socket.sent if m.get("id") in made}
    assert replies["a"]["node_request_id"] == made["a"][0]
    assert replies["o"]["node_request_id"] is None
    assert replies["a"]["body"] == "{\"result\":{}}", "the MCP answer itself is as the server gave it"
    assert relay.node_request_id(["x", "y"]) is None, "two rows cannot be named in one field"


def test_each_relayed_call_sees_its_own_pass(worker, local, tmp_path):
    call = '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
    socket = _Socket([json.dumps(worker.frame(fid="a", user=ALICE, body=call)),
                      json.dumps(worker.frame(fid="o", user=OWNER, body=call))])

    _serve(worker, tmp_path, socket, accounts_of=lambda: ACCOUNTS)

    assert sorted((p["id"], p["user"], p["account"], p["node_id"]) for p in local) == [
        ("a", ALICE, OWNER, NODE_ID), ("o", OWNER, OWNER, NODE_ID)]
