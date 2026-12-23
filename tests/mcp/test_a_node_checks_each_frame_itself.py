"""A node checks each request dbabrain.dev hands it, itself, before a tool runs - the second layer.

ORD 535 (2026-12-14), the operator: *two layers of security - one at Cloudflare, one at the node running dbabrain,
which checks by itself that the call coming from Cloudflare is valid, the token right, the user right*. The Worker
routes each account's requests to that account's node; if it ever routed one wrong, or anything put a frame on the
socket that the Worker did not sign, the node itself must say no. So each frame carries a pass the Worker signed for
this node's token, the account that asked, the body and the time; a pass that fails any check is refused with the
reason, the tool never runs, and the person reads why. The Worker's half: `connector/worker/src/node-relay.ts`.

2.3 (the operator, 2026-12-17: no exceptions, no fallback): a pass names the node_id, the node knows its account and
its node_id, and the clock slack is the node's stated ``pass_clock_slack_seconds`` - a pass of a Worker that names no
node_id, or a node that does not know who it is, is refused, never let through as before.
"""

from __future__ import annotations

import asyncio
import base64
import json
import time
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from dbabrain.lib import dbabrain_key
from dbabrain.lib import frame_pass as fp

NOW = 1_800_000_000
USER1, USER2 = "user1@example.com", "user2@example.com"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


NODE_ID = "11111111-1111-4111-8111-111111111111"
#: The address this node is linked at - every pass names the one it came through (ORD 577).
SERVER = "https://relay.example"
#: dbabrain.dev's DBB_REQUESTS.request_id the frame was made for (oracle/0005) - every pass names one.
RELAY_REQUEST = "0f0f0f0f-0f0f-4f0f-8f0f-0f0f0f0f0f0f"


class _Worker:
    """dbabrain.dev's signing of a pass, done here - any field can be set to what a fault or a forger would."""

    def __init__(self) -> None:
        self.private = Ed25519PrivateKey.generate()
        x = _b64(self.private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))
        self.skid = dbabrain_key.skid_of(x)
        self.keys = {self.skid: x}

    def frame(self, *, fid="f-1", user=USER1, token="token-1", body='{"jsonrpc":"2.0","id":7,"method":"tools/list"}',
              header_user=None, iat=NOW, prefix="dbbf1", **override) -> dict:
        payload = {"v": 1, "id": fid, "user": user, "account": user, "node": fp.sha256_hex(token),
                   "body": fp.sha256_hex(body), "iat": iat, "exp": iat + 120, "skid": self.skid, "node_id": NODE_ID,
                   "request_id": RELAY_REQUEST, "server": SERVER, **override}
        payload = {key: value for key, value in payload.items() if value is not None}
        head = f"{prefix}.{_b64(json.dumps(payload).encode())}"
        return {"id": fid, "headers": {"x-dbabrain-user": header_user if header_user is not None else user},
                "body": body, "pass": f"{head}.{_b64(self.private.sign(head.encode()))}"}

    def record(self, *, token="token-1", server=SERVER) -> str:
        """The server record this dbabrain.dev answered the node's link with (``dbbu1``)."""
        payload = {"v": 1, "skid": self.skid, "server": server, "node": fp.sha256_hex(token), "issued_at": NOW}
        head = f"dbbu1.{_b64(json.dumps(payload).encode())}"
        return f"{head}.{_b64(self.private.sign(head.encode()))}"


@pytest.fixture
def worker() -> _Worker:
    return _Worker()


def _check(worker, frame, *, token="token-1", account=USER1, now=NOW, seen=None, node_id=NODE_ID, slack=300,
           server=SERVER):
    return fp.check_pass(frame, node_token=token, account=account, now=now, seen=seen or fp.SeenIds(),
                         public_keys=worker.keys, node_id=node_id, clock_slack_seconds=slack, server=server)


def test_a_frame_signed_for_this_node_and_its_account_is_answered(worker):
    assert _check(worker, worker.frame())["user"] == USER1


@pytest.mark.parametrize("change, reason", [
    (lambda w, f: f.pop("pass"), "carries no pass"),
    (lambda w, f: f.update({"pass": "dbbf1.e30.AA"}), "not signed by dbabrain.dev"),
    (lambda w, f: f.update({"body": '{"jsonrpc":"2.0","id":7,"method":"tools/call"}'}), "body is not the one"),
    (lambda w, f: f.update({"id": "f-2"}), "for another frame"),
    (lambda w, f: f["headers"].update({"x-dbabrain-user": USER2}), "names another account than its pass"),
])
def test_a_frame_changed_after_it_was_signed_is_refused(worker, change, reason):
    frame = worker.frame()
    change(worker, frame)

    with pytest.raises(fp.PassRefused, match=reason):
        _check(worker, frame)


def test_a_pass_signed_by_a_key_dbabrain_does_not_ship_is_refused(worker):
    forger = _Worker()
    forger.skid = worker.skid  # it even names the right signing key

    with pytest.raises(fp.PassRefused, match="not signed by dbabrain.dev"):
        _check(worker, forger.frame())


def test_a_key_is_never_taken_for_a_pass(worker):
    with pytest.raises(fp.PassRefused, match="carries no pass"):
        _check(worker, worker.frame(prefix="dbbk1"))


def test_a_frame_for_another_nodes_token_is_refused(worker):
    with pytest.raises(fp.PassRefused, match="another node's token"):
        _check(worker, worker.frame(token="token-of-node-2"))


def test_a_request_of_user2_never_runs_on_user1s_node(worker):
    """Even signed by dbabrain.dev, for this node's token: the node was linked for user1."""
    with pytest.raises(fp.PassRefused, match="from user2@example.com for user2@example.com's node, and this node is "
                                             "linked for user1@example.com"):
        _check(worker, worker.frame(user=USER2))


def test_a_pass_whose_socket_account_is_not_the_linked_one_is_refused(worker):
    """2.3 A8: `account` is the node's owner as the Worker knows it - it must be the account this node was linked for."""
    with pytest.raises(fp.PassRefused, match="for user2@example.com's node, and this node is linked for user1"):
        _check(worker, worker.frame(account=USER2))


def test_a_routed_users_frame_is_answered_by_the_node_it_was_routed_to(worker):
    """2.3 A8: user2 redeemed this node's invitation - `user` is who asked, `account` this node's owner, `node_id`
    this registered node's."""
    passed = _check(worker, worker.frame(user=USER2, account=USER1, node_id=NODE_ID), node_id=NODE_ID)

    assert (passed["user"], passed["account"], passed["node_id"]) == (USER2, USER1, NODE_ID)


def test_a_routed_users_frame_must_name_that_user_in_its_header(worker):
    with pytest.raises(fp.PassRefused, match="names another account than its pass"):
        _check(worker, worker.frame(user=USER2, account=USER1, header_user=USER1, node_id=NODE_ID), node_id=NODE_ID)


def test_a_pass_that_names_no_node_id_is_refused_the_owners_too(worker):
    """Until 2.3 the owner's frame from a Worker that named no node_id still held; now no pass is let through on
    what it leaves out."""
    for user in (USER1, USER2):
        with pytest.raises(fp.PassRefused, match="names no node_id"):
            _check(worker, worker.frame(user=user, account=USER1, node_id=None))


def test_a_pass_for_another_node_id_is_refused(worker):
    with pytest.raises(fp.PassRefused, match="another node_id"):
        _check(worker, worker.frame(node_id="22222222-2222-4222-8222-222222222222"))


def test_a_pass_names_the_dbabrain_dev_request_it_was_made_for_and_the_node_keeps_it(worker):
    """The operator, 2026-12-17: *store both ids in both places* - the node records dbabrain.dev's request id from what
    dbabrain.dev signed, so the check hands it on with the pass."""
    assert _check(worker, worker.frame())["request_id"] == RELAY_REQUEST


@pytest.mark.parametrize("said", [None, "", "r-1", RELAY_REQUEST.upper(), 7])
def test_a_pass_without_a_dbabrain_dev_request_id_is_refused_naming_why(worker, said):
    """No exception: a Worker before 2.3's both-ids step signs none, and its frames are refused, the owner's too."""
    for user in (USER1, USER2):
        with pytest.raises(fp.PassRefused, match=r"names no dbabrain.dev request it was made for \(request_id\)"):
            _check(worker, worker.frame(user=user, account=USER1, request_id=said))


def test_a_node_that_cannot_read_its_node_id_answers_no_frame(worker):
    with pytest.raises(fp.PassRefused, match="node_id cannot be read"):
        _check(worker, worker.frame(), node_id="")


def test_a_node_that_does_not_know_its_account_answers_no_frame(worker):
    """Until 2.3 a node linked before it knew its account still answered its token's frames."""
    for user in (USER1, USER2):
        with pytest.raises(fp.PassRefused, match="does not know the account it was linked for"):
            _check(worker, worker.frame(user=user, account=USER1), account="")


def test_the_app_the_key_and_the_machine_are_handed_on(worker):
    facts = {"client_id": "c-1", "client_name": "claude.ai", "key_id": "ab" * 32, "key_iat": NOW - 60,
             "key_exp": NOW + 1_209_540, "ip": "203.0.113.7", "country": "VN", "ua": "Claude-User"}

    passed = _check(worker, worker.frame(fid="new", user=USER2, account=USER1, **facts))

    assert {k: passed[k] for k in facts} == facts


@pytest.mark.parametrize("now", [NOW - 301, NOW + 120 + 301])
def test_a_pass_out_of_its_term_is_refused(worker, now):
    with pytest.raises(fp.PassRefused, match="out of its term"):
        _check(worker, worker.frame(), now=now)


def test_the_stated_clock_slack_either_way_is_allowed(worker):
    assert _check(worker, worker.frame(fid="a"), now=NOW - 299)
    assert _check(worker, worker.frame(fid="b"), now=NOW + 120 + 299)
    with pytest.raises(fp.PassRefused, match="out of its term"):
        _check(worker, worker.frame(fid="c"), now=NOW - 61, slack=60)


@pytest.mark.parametrize("slack", [None, -1, True, "300"])
def test_a_node_that_states_no_clock_slack_answers_no_frame(worker, slack):
    with pytest.raises(fp.PassRefused, match="pass_clock_slack_seconds"):
        _check(worker, worker.frame(), slack=slack)


def test_a_frame_sent_twice_is_answered_once(worker):
    seen = fp.SeenIds()
    frame = worker.frame()
    _check(worker, frame, seen=seen)

    with pytest.raises(fp.PassRefused, match="already answered once"):
        _check(worker, frame, seen=seen)


class _Socket:
    def __init__(self, frames: list[str]) -> None:
        self.frames, self.sent = list(frames), []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_a):
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.frames:
            await asyncio.sleep(0.2)
            raise StopAsyncIteration
        return self.frames.pop(0)

    async def send(self, text):
        self.sent.append(json.loads(text))


def test_a_refused_frame_runs_no_tool_and_the_person_reads_why(worker, monkeypatch, tmp_path, capsys):
    pytest.importorskip("mcp.server")
    from dbabrain.mcp import relay

    ran = []

    class _Local:
        def __init__(self, _node):
            pass

        def running(self):
            from contextlib import asynccontextmanager

            @asynccontextmanager
            async def nothing():
                yield
            return nothing()

        async def answer(self, frame):
            ran.append(frame["id"])
            return {"id": frame["id"], "status": 200, "headers": {}, "body": "{}"}

    monkeypatch.setattr(relay, "LocalMcp", _Local)
    monkeypatch.setattr(relay, "node_id_of", lambda node: NODE_ID)
    monkeypatch.setattr(relay, "registration_why", lambda node, **_k: "")
    from dbabrain.db.node_certificate import Held

    node = type("N", (), {"secrets": lambda self: {}, "data_dir": Path(tmp_path),
                          "registration": lambda self: Held(node_id=NODE_ID, account=USER1, node_token="token-1",
                                                            server_record=worker.record())})()
    monkeypatch.setattr(relay, "accepts", lambda _node, _account: True)
    monkeypatch.setattr(relay, "frame_answered", lambda _node, _frame_id: False)
    now = int(time.time())
    call = '{"jsonrpc":"2.0","id":9,"method":"tools/call","params":{"name":"run-select","arguments":{}}}'
    socket = _Socket([json.dumps(worker.frame(fid="ok", iat=now)),
                      json.dumps(worker.frame(fid="u2", user=USER2, body=call, iat=now)),
                      json.dumps(worker.frame(fid="u2b", user=USER2, body=call, iat=now))])

    asyncio.run(relay.serve(node, server="https://relay.example", token="token-1", connect=lambda *_a, **_k: socket,
                            once=True, public_keys=worker.keys, accounts_of=list, accounts_answered=lambda _t: None,
                            clock_slack_seconds=300))

    # What the node states on connecting (its accounts) is no reply to a frame.
    replies = {r["id"]: r for r in socket.sent if "id" in r}
    assert ran == ["ok"]
    refused = json.loads(replies["u2"]["body"])
    assert refused["id"] == 9 and refused["result"]["isError"]
    assert "refused by your dbabrain node" in refused["result"]["content"][0]["text"] and "Nothing ran" in \
        refused["result"]["content"][0]["text"]
    assert capsys.readouterr().err.count("refused a frame") == 1, "a reason is said once, not once per frame"
