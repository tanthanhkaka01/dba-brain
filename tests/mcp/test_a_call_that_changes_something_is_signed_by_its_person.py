"""A relayed call that changes something runs only when the person's own machine signed it (2.7.0.31, item 1.598).

The pass on each frame proves that dbabrain.dev sent it - and it is signed with dbabrain.dev's key, so whoever takes
dbabrain.dev can make one in anybody's name, the admin's included. The operator, 2026-12-14: *a private + public pair is
made; the node keeps the public key; a call gets an increasing nonce and is signed; the node checks it and refuses it
otherwise, like a blockchain*; 2026-12-22: *only the tools that modify*. ``lib.signed_intent`` reads a signature and
``db.mcp_signing`` keeps the keys and the nonces; this file holds the server between them: which calls need one, that
what was signed is what runs, that a call runs once, and that nothing of a refused one ran.

Each call here goes in as a frame, through the SDK's own server, as the relay hands it - the SDK reads the arguments
again on the way, and a check made on its reading would hold something else than what was sent. Nothing reaches a
server or the live store: the node of ``test_a_relayed_call_runs_as_its_user``, with a stand-in for each process.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

pytest.importorskip("mcp.server")

from test_a_node_checks_each_frame_itself import _Worker
from test_a_relayed_call_runs_as_its_user import APP, OWNER, SELECT_ON, Node, a_pass, grant, node_settings, user

from dbabrain.db import mcp_requests as R
from dbabrain.db import mcp_signing
from dbabrain.lib import signed_intent as SI
from dbabrain.mcp import relay
from dbabrain.mcp import server as S

CMD = {"request": {"server_id": "WIN-HOST", "command": "hostname"}}
OTHER_CMD = {"request": {"server_id": "WIN-HOST", "command": "shutdown /s"}}


class Machine:
    """A person's machine: their key pair, the nonces it counts up, and what it signs."""

    def __init__(self, node: Node, who: str, *, permission="full_access", expires_at=None, added_at=None) -> None:
        self.node, self.who, self.nonce = node, who, int(time.time() * 1_000_000)
        self.private, self.public = SI.new_key_pair()
        self.key_id = mcp_signing.signing_key_add(node.store, user_id=who, public_key=self.public,
                                                  label=f"{who}'s machine", permission=permission,
                                                  expires_at=expires_at, now=added_at, by="test")["signing_key_id"]

    def signs(self, tool: str, arguments: dict, *, seconds: int = 60, **otherwise) -> dict:
        self.nonce += 1
        return SI.sign_call(self.private, **{
            "signer_id": self.who, "node_id": R.node_id(self.node.store), "nonce": self.nonce, "tool": tool,
            "arguments": arguments, "deadline": datetime.now(timezone.utc) + timedelta(seconds=seconds), **otherwise})


def body_of(tool: str, arguments: dict, signed: dict | None = None) -> str:
    params: dict = {"name": tool, "arguments": arguments}
    if signed is not None:
        params["_meta"] = {SI.META_KEY: signed}
    return json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params})


def replies(node: Node, *frames: tuple[str, str]) -> list[dict]:
    """The node's reply to each ``(who, body)``, all at once - each in its own task, as the relay handles them."""
    local = relay.LocalMcp(node.node)

    async def one(who: str, body: str) -> dict:
        token = S.PASS.set(a_pass(who))
        try:
            return await local.answer({"id": str(uuid.uuid4()), "body": body})
        finally:
            S.PASS.reset(token)

    async def every() -> list[dict]:
        async with local.running():
            return await asyncio.gather(*(one(who, body) for who, body in frames))

    return asyncio.run(every())


def said(reply: dict) -> dict:
    return json.loads(json.loads(reply["body"])["result"]["content"][0]["text"])


def call(node: Node, who: str, tool: str, arguments: dict, signed: dict | None = None) -> dict:
    return said(replies(node, (who, body_of(tool, arguments, signed)))[0])


def signatures(node: Node) -> list[dict]:
    return node.rows("mcp_request_signatures")


@pytest.fixture
def node(tmp_path, monkeypatch) -> Node:
    """A node at `account`; :func:`at_signed` raises it."""
    made = Node(tmp_path, monkeypatch)
    made.seed(user("ana", 50, grants=[grant(["run-select", "run-sql-write", "read-instance"], server_id=["SQL-A"])]),
              user("cmd", 80, grants=[grant(["run-cmd", "send-file"], server_id=["WIN-HOST"])]))
    return made


@pytest.fixture
def signed_node(node) -> Node:
    node_settings(node, security_level="signed")
    return node


# --------------------------------------------------------------------------- #
# Which calls need a signature
# --------------------------------------------------------------------------- #
def test_a_tool_that_only_reads_runs_unsigned(signed_node):
    answer = call(signed_node, "ana", "read-instance", {"request": {"server_id": "SQL-A", "view": "status"}})

    assert answer["success"] is True and signed_node.ran.commands == ["db-status"]
    assert signed_node.rows()[-1]["security_level"] == "signed"


def test_run_select_runs_unsigned_until_the_node_states_that_it_is_signed_too(signed_node):
    assert call(signed_node, "ana", "run-select", SELECT_ON("SQL-A"))["success"] is True

    node_settings(signed_node, unsigned_tools=[])
    assert call(signed_node, "ana", "run-select", SELECT_ON("SQL-A"))["refused"] == SI.MISSING
    signed = Machine(signed_node, "ana").signs("run-select", SELECT_ON("SQL-A"))
    assert call(signed_node, "ana", "run-select", SELECT_ON("SQL-A"), signed)["success"] is True
    assert signed_node.ran.commands == ["run-sql", "run-sql"]


@pytest.mark.parametrize("who", ["cmd", "boss"], ids=["a granted user", "the admin"])
def test_a_changing_call_without_a_signature_is_refused_telling_the_person_where_it_runs(signed_node, who):
    """The admin gets no way round it: the pass that says "boss" is the one thing a taken dbabrain.dev can make."""
    answer = call(signed_node, who, "run-cmd", CMD)

    assert answer["refused"] == SI.MISSING and signed_node.ran.commands == [] and signatures(signed_node) == []
    for words in ("it changes something", "your own key", "Claude Code or Claude Desktop", "dbabrain mcp signer-serve",
                  "Nothing ran"):
        assert words in answer["error"], words
    row = signed_node.rows()[-1]
    assert (row["user_id"], row["verdict"], row["status"], row["started_at"]) == (who, SI.MISSING, "refused", None)


@pytest.mark.parametrize("who", ["cmd", "boss"], ids=["a granted user", "the admin"])
def test_a_signed_call_runs_exactly_once(signed_node, who):
    machine = Machine(signed_node, who)
    signed = machine.signs("run-cmd", CMD)

    assert call(signed_node, who, "run-cmd", CMD, signed)["success"] is True
    again = call(signed_node, who, "run-cmd", CMD, signed)

    assert again["refused"] == SI.NONCE, "the same signed call in a new frame, with a new pass"
    assert signed_node.ran.commands == ["run-cmd"]
    ran, refused = signed_node.rows()
    assert (ran["verdict"], ran["status"], refused["verdict"]) == ("allowed", "done", SI.NONCE)
    assert [(kept["request_id"], kept["signing_key_id"], int(kept["nonce"])) for kept in signatures(signed_node)] == [
        (ran["request_id"], machine.key_id, machine.nonce)]


def test_the_same_signed_call_twice_at_the_same_moment_runs_once(signed_node):
    signed = Machine(signed_node, "cmd").signs("run-cmd", CMD)
    signed_node.ran.hold = 0.2

    answers = [said(reply) for reply in replies(signed_node, *[("cmd", body_of("run-cmd", CMD, signed))] * 2)]

    assert sorted(answer.get("refused", "ran") for answer in answers) == ["ran", SI.NONCE]
    assert signed_node.ran.commands == ["run-cmd"]


def test_a_call_that_the_rights_refuse_spends_no_nonce(signed_node):
    machine = Machine(signed_node, "ana")

    assert call(signed_node, "ana", "run-cmd", CMD, machine.signs("run-cmd", CMD))["refused"] == "refused_level"

    assert signatures(signed_node) == [] and signed_node.ran.commands == []


# --------------------------------------------------------------------------- #
# What was signed is what runs
# --------------------------------------------------------------------------- #
def _another_node(machine, now):
    return machine.signs("run-cmd", CMD, node_id="22222222-2222-4222-8222-222222222222")


@pytest.mark.parametrize("make, verdict", [
    (lambda m, now: m.signs("run-cmd", OTHER_CMD), SI.OTHER_CALL),
    (lambda m, now: m.signs("send-file", CMD), SI.OTHER_CALL),
    (lambda m, now: m.signs("run-cmd", {**CMD, "note": "more"}), SI.OTHER_CALL),
    (lambda m, now: m.signs("run-cmd", CMD, signer_id="boss"), SI.OTHER_CALL),
    (_another_node, SI.OTHER_CALL),
    (lambda m, now: m.signs("run-cmd", CMD, deadline=now - timedelta(seconds=302)), SI.DEADLINE),
    (lambda m, now: m.signs("run-cmd", CMD, deadline=now + timedelta(seconds=430)), SI.DEADLINE),
    (lambda m, now: m.signs("run-cmd", CMD, nonce=1), SI.NONCE),
    (lambda m, now: {**m.signs("run-cmd", OTHER_CMD), "payload": m.signs("run-cmd", CMD)["payload"]}, SI.INVALID),
    (lambda m, now: "signed, trust me", SI.UNREADABLE),
], ids=["other arguments", "another tool", "an argument more", "signed as another user", "another node",
        "past its deadline and the clock slack", "a deadline further off than the node allows", "an old nonce",
        "the signature of another call", "no signed object"])
def test_a_signature_that_is_not_of_this_very_call_refuses_it(signed_node, make, verdict):
    machine = Machine(signed_node, "cmd")
    assert call(signed_node, "cmd", "run-cmd", CMD, machine.signs("run-cmd", CMD))["success"] is True

    answer = call(signed_node, "cmd", "run-cmd", CMD, make(machine, datetime.now(timezone.utc)))

    assert answer["refused"] == verdict, answer
    assert signed_node.ran.commands == ["run-cmd"] and len(signatures(signed_node)) == 1
    assert "hostname" not in json.dumps(signed_node.logged[-1]["rule"]), "never the request's values"


def test_an_argument_the_tool_would_drop_is_not_dropped_in_silence_from_a_signed_call(signed_node):
    """The SDK hands a tool only what it declares: signed and sent whole, what ran would still not be what was signed.
    Since 2.7.0.38 such a call reaches the node as it was sent, and is refused naming the argument."""
    more = {**CMD, "note": "only on the test host"}

    answer = call(signed_node, "cmd", "run-cmd", more, Machine(signed_node, "cmd").signs("run-cmd", more))

    assert answer["refused"] == S.REFUSED_REQUEST and "note beside it" in answer["error"]
    assert signed_node.ran.commands == [] and signatures(signed_node) == []


def test_a_request_sent_as_its_json_text_runs_when_that_text_was_signed(signed_node):
    """Claude Desktop sends an object as its JSON text and the SDK reads it: the same request, signed as it was sent."""
    machine, as_text = Machine(signed_node, "cmd"), {"request": json.dumps(CMD["request"])}

    assert call(signed_node, "cmd", "run-cmd", as_text, machine.signs("run-cmd", as_text))["success"] is True
    assert call(signed_node, "cmd", "run-cmd", {"request": json.dumps(OTHER_CMD["request"])},
                machine.signs("run-cmd", as_text))["refused"] == SI.OTHER_CALL
    assert signed_node.ran.commands == ["run-cmd"]


def test_what_the_tool_is_handed_is_held_to_what_the_frame_states(signed_node):
    """The body and its signature agree; the arguments that reach the call do not - as a fault between them would make."""
    signed = Machine(signed_node, "cmd").signs("run-cmd", CMD)
    passing = S.PASS.set(a_pass("cmd"))
    stating = S.FRAME_CALL.set(relay.stated_call(body_of("run-cmd", CMD, signed)))
    try:
        for tool, arguments in (("run-cmd", OTHER_CMD), ("send-file", {"request": {
                "operation": "file", "server_id": "WIN-HOST", "local_path": "runtime/output/a.txt", "remote_path": "D:/a.txt"}})):
            assert json.loads(S.call_tool(signed_node.node, tool, arguments))["refused"] == SI.OTHER_CALL
    finally:
        S.FRAME_CALL.reset(stating)
        S.PASS.reset(passing)
    assert signed_node.ran.commands == [] and signatures(signed_node) == []


def test_read_stores_flat_arguments_are_held_to_what_was_signed(signed_node):
    """The SDK puts in the arguments left out; a signed read-store runs as signed all the same."""
    machine = Machine(signed_node, "boss")
    sent = {"view": "query", "sql": "select 1"}

    assert "refused" not in call(signed_node, "boss", "read-store", sent, machine.signs("read-store", sent))
    assert call(signed_node, "boss", "read-store", sent,
                machine.signs("read-store", {**sent, "sql": "select 2"}))["refused"] == SI.OTHER_CALL
    wrapped = {"view": "query", "request": sent}
    assert call(signed_node, "boss", "read-store", wrapped,
                machine.signs("read-store", wrapped))["refused"] == S.REFUSED_REQUEST
    assert signed_node.ran.commands == ["store-query"]


@pytest.mark.parametrize("body", [
    "[" + body_of("run-cmd", CMD) + "]", "not json", "", "7", '{"jsonrpc":"2.0","id":1,"method":"tools/list"}',
    '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":[]}', "[" * 100_000,
], ids=["a batch", "no JSON", "nothing", "a number", "another method", "params no object", "nested past reading"])
def test_a_body_that_is_not_one_readable_call_states_none(body):
    assert relay.stated_call(body) is None


def test_a_signature_of_null_is_none(signed_node):
    body = json.loads(body_of("run-cmd", CMD))
    body["params"]["_meta"] = {SI.META_KEY: None}

    assert said(replies(signed_node, ("boss", json.dumps(body)))[0])["refused"] == SI.MISSING
    assert signed_node.ran.commands == []


def test_a_batch_with_a_signed_call_in_it_runs_nothing(signed_node):
    signed = Machine(signed_node, "cmd").signs("run-cmd", CMD)

    replies(signed_node, ("cmd", "[" + body_of("run-cmd", CMD, signed) + "]"))

    assert signed_node.ran.commands == [] and signatures(signed_node) == []


# --------------------------------------------------------------------------- #
# Whose key it is, and what it may run
# --------------------------------------------------------------------------- #
def test_another_users_key_signs_no_call_of_this_user(signed_node):
    signed = Machine(signed_node, "boss").signs("run-cmd", CMD, signer_id="cmd")

    assert call(signed_node, "cmd", "run-cmd", CMD, signed)["refused"] == SI.KEY_UNKNOWN
    assert signed_node.ran.commands == []


def test_a_key_the_node_never_took_signs_nothing(signed_node):
    machine = Machine(signed_node, "cmd")
    machine.private, _public = SI.new_key_pair()

    assert call(signed_node, "cmd", "run-cmd", CMD, machine.signs("run-cmd", CMD))["refused"] == SI.KEY_UNKNOWN
    assert signed_node.ran.commands == []


def test_a_revoked_key_signs_nothing_from_the_next_call(signed_node):
    machine = Machine(signed_node, "cmd")
    assert call(signed_node, "cmd", "run-cmd", CMD, machine.signs("run-cmd", CMD))["success"] is True
    mcp_signing.signing_key_revoke(signed_node.store, machine.key_id, by="test")

    assert call(signed_node, "cmd", "run-cmd", CMD, machine.signs("run-cmd", CMD))["refused"] == SI.KEY_REVOKED
    assert signed_node.ran.commands == ["run-cmd"]


def test_a_key_past_its_expiry_signs_nothing(signed_node):
    now = datetime.now(timezone.utc)
    machine = Machine(signed_node, "cmd", added_at=now - timedelta(days=1), expires_at=now - timedelta(minutes=1))

    assert call(signed_node, "cmd", "run-cmd", CMD, machine.signs("run-cmd", CMD))["refused"] == SI.KEY_EXPIRED
    assert signed_node.ran.commands == [] and signatures(signed_node) == []


def test_after_a_rotation_the_old_key_is_refused_and_the_new_one_runs(signed_node):
    machine = Machine(signed_node, "cmd")
    old_private = machine.private
    machine.private, public = SI.new_key_pair()
    mcp_signing.signing_key_rotate(signed_node.store, machine.key_id, public_key=public, expires_at=None, by="test")
    with_the_old = SI.sign_call(old_private, signer_id="cmd", node_id=R.node_id(signed_node.store), tool="run-cmd",
                                arguments=CMD, nonce=machine.nonce + 100,
                                deadline=datetime.now(timezone.utc) + timedelta(seconds=60))

    assert call(signed_node, "cmd", "run-cmd", CMD, with_the_old)["refused"] == SI.KEY_ROTATED
    assert call(signed_node, "cmd", "run-cmd", CMD, machine.signs("run-cmd", CMD))["success"] is True
    assert signed_node.ran.commands == ["run-cmd"]


def test_a_function_call_key_runs_only_the_tools_it_names_under_any_name(signed_node):
    """T05: a key held to run-select must not run SQL that is kept, nor reach a tool by a name it had before."""
    machine = Machine(signed_node, "ana", permission={"function_call": {"method_names": ["run-select"]}})
    write = {"request": {"server_id": "SQL-A", "sql_text": "UPDATE t SET a = 1", "commit": True}}

    assert call(signed_node, "ana", "run-select", SELECT_ON("SQL-A"),
                machine.signs("run-select", SELECT_ON("SQL-A")))["success"] is True
    assert call(signed_node, "ana", "run-sql-write", write,
                machine.signs("run-sql-write", write))["refused"] == SI.KEY_PERMISSION
    # Signed as the tool it may run, sent as the one it may not.
    assert call(signed_node, "ana", "run-sql-write", write,
                machine.signs("run-select", write))["refused"] == SI.OTHER_CALL
    # run-sql is what run-select was called: a former name runs nothing, signed or not.
    assert call(signed_node, "ana", "run-sql", write, machine.signs("run-sql", write))["refused"] == "refused_request"
    assert signed_node.ran.commands == ["run-sql"] and len(signatures(signed_node)) == 1


def test_a_key_is_asked_about_the_tool_that_holds_the_operation(signed_node, monkeypatch):
    asked = []
    taking = mcp_signing.take_nonce
    monkeypatch.setattr(mcp_signing, "take_nonce", lambda *a, **k: (asked.append(k["tool"]), taking(*a, **k))[1])
    machine = Machine(signed_node, "cmd")
    archive = {"request": {"operation": "file", "server_id": "WIN-HOST", "local_path": "runtime/output/a.txt",
                           "remote_path": "D:/drop/a.txt"}}

    call(signed_node, "cmd", "run-cmd", CMD, machine.signs("run-cmd", CMD))
    call(signed_node, "cmd", "send-file", archive, machine.signs("send-file", archive))

    assert asked == ["run-cmd", "send-file"]


def test_every_operation_belongs_to_one_tool_so_a_keys_permission_is_never_read_against_two():
    for name, spec in S.M.TOOLS.items():
        assert {S._home_of(operation) for operation in spec.operations.values()} == {name}


# --------------------------------------------------------------------------- #
# At `account`, and what cannot be checked
# --------------------------------------------------------------------------- #
def test_at_account_an_unsigned_changing_call_runs_and_a_bad_signature_is_never_ignored(node):
    machine = Machine(node, "cmd")

    assert call(node, "cmd", "run-cmd", CMD)["success"] is True
    assert call(node, "cmd", "run-cmd", CMD, machine.signs("run-cmd", OTHER_CMD))["refused"] == SI.OTHER_CALL
    assert call(node, "cmd", "run-cmd", CMD, machine.signs("run-cmd", CMD))["success"] is True
    # A tool that only reads, too.
    status = {"request": {"server_id": "SQL-A", "view": "status"}}
    assert call(node, "ana", "read-instance", status, {"standard": "raw_ed25519"})["refused"] == SI.UNREADABLE
    assert node.ran.commands == ["run-cmd", "run-cmd"] and len(signatures(node)) == 1


@pytest.mark.parametrize("broken", ["take_nonce", "node_id"])
def test_a_store_that_cannot_take_the_nonce_runs_nothing(signed_node, monkeypatch, capsys, broken):
    signed = Machine(signed_node, "cmd").signs("run-cmd", CMD)

    def lost(*_a, **_k):
        raise RuntimeError("disk full at /var/lib/store")

    monkeypatch.setattr(mcp_signing if broken == "take_nonce" else R, broken, lost)
    answer = call(signed_node, "cmd", "run-cmd", CMD, signed)

    assert answer["refused"] == S.REFUSED_NOT_STORED and signed_node.ran.commands == []
    assert "/var/lib" not in answer["error"], "the store's trouble is the admin's to read, not the caller's"
    assert "/var/lib" in capsys.readouterr().err
    assert signed_node.rows()[-1]["status"] == "refused"


def test_a_nonce_is_spent_before_the_run_and_not_given_back_when_the_run_is_refused(signed_node, monkeypatch):
    machine = Machine(signed_node, "cmd")
    signed = machine.signs("run-cmd", CMD)
    running = R.request_running

    def not_now(*_a, **_k):
        raise R.McpRequestNotStored("the store went away")

    monkeypatch.setattr(R, "request_running", not_now)
    assert call(signed_node, "cmd", "run-cmd", CMD, signed)["refused"] == S.REFUSED_NOT_STORED
    monkeypatch.setattr(R, "request_running", running)

    assert call(signed_node, "cmd", "run-cmd", CMD, signed)["refused"] == SI.NONCE
    assert signed_node.ran.commands == []


# --------------------------------------------------------------------------- #
# Two people's frames, over the relay's own socket
# --------------------------------------------------------------------------- #
class _Socket:
    """The relay's socket: hands over every frame at once, closes when each is answered."""

    def __init__(self, frames: list[dict]) -> None:
        self.frames, self.sent = [json.dumps(frame) for frame in frames], []
        self.expected = {frame["id"] for frame in frames}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_a):
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.frames:
            return self.frames.pop(0)
        for _turn in range(600):
            if self.expected <= {reply.get("id") for reply in self.sent}:
                break
            await asyncio.sleep(0.05)
        raise StopAsyncIteration

    async def send(self, text):
        self.sent.append(json.loads(text))


def test_two_frames_at_once_over_the_relay_keep_their_own_signatures(signed_node, monkeypatch):
    """One person's signature must never be found on the other's call: each frame's is read in that frame's own task."""
    node_id, worker = R.node_id(signed_node.store), _Worker()
    monkeypatch.setattr(relay, "node_id_of", lambda _node: node_id)
    monkeypatch.setattr(relay, "registration_why", lambda _node, **_k: "")
    monkeypatch.setattr(relay, "stored_account", lambda _node: OWNER)
    monkeypatch.setattr(relay, "bound_keys", lambda _node, *, public_keys=None: public_keys)
    signed_node.ran.hold = 0.3
    now, frames = int(time.time()), []
    for who, signs in (("cmd", True), ("boss", False), ("boss", True), ("cmd", False)):
        signed = Machine(signed_node, who).signs("run-cmd", CMD) if signs else None
        email = OWNER if who == "boss" else f"{who}@example.org"
        frames.append(worker.frame(
            fid=f"{who}-{'signed' if signs else 'bare'}", user=email, account=OWNER, body=body_of("run-cmd", CMD, signed),
            iat=now, node_id=node_id, client_id="client-1", client_name=APP, redirect_host="claude.ai",
            key_id=f"key-{who}", key_iat=now - 3600, key_exp=now + 86400))
    # A call is one HTTP POST to the SDK, which reads these off each frame.
    for frame in frames:
        frame["headers"]["accept"] = "application/json, text/event-stream"
    socket = _Socket(frames)

    @asynccontextmanager
    async def connect(*_a, **_k):
        yield socket

    asyncio.run(relay.serve(signed_node.node, server="https://relay.example", token="token-1", connect=connect, once=True,
                            public_keys=worker.keys, accounts_of=list, accounts_answered=lambda _terms: None,
                            clock_slack_seconds=300))

    answers = {reply["id"]: said(reply).get("refused", "ran") for reply in socket.sent if reply.get("id")}
    assert answers == {"cmd-signed": "ran", "boss-signed": "ran", "cmd-bare": SI.MISSING, "boss-bare": SI.MISSING}
    assert signed_node.ran.commands == ["run-cmd", "run-cmd"] and len(signatures(signed_node)) == 2


# --------------------------------------------------------------------------- #
# The machine itself, the HTTP origin, the tool list
# --------------------------------------------------------------------------- #
def test_a_local_call_needs_no_signature(signed_node):
    """Whoever runs it holds the machine and the store's passphrase: it never passed dbabrain.dev."""
    node_settings(signed_node, local_user_id="boss")

    assert json.loads(S.call_tool(signed_node.node, "run-cmd", CMD))["success"] is True
    assert signed_node.rows()[-1]["via"] == "local" and signatures(signed_node) == []


def _http(app, token: str) -> tuple[int, str]:
    sent: list[dict] = []

    async def receive() -> dict:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict) -> None:
        sent.append(message)

    asyncio.run(app({"type": "http", "path": "/mcp", "headers": [(b"authorization", f"Bearer {token}".encode())]},
                    receive, send))
    return sent[0]["status"], sent[1]["body"].decode()


def test_the_http_origin_does_not_start_at_signed_and_closes_when_the_node_is_raised_to_it(node, monkeypatch):
    """It carries no pass, so its calls run as local_user_id - the admin, on one bearer token."""
    token = "t" * 40
    app = S.http_app(node.node, token=token)
    reached = []

    async def inner(scope, receive, send):
        reached.append(scope["path"])
        await S._plain(send, 200, b"mcp")

    app.app = inner
    assert _http(app, token) == (200, "mcp")

    node_settings(node, security_level="signed")
    status, why = _http(app, token)
    assert status == 503 and "security_level" in why and reached == ["/mcp"]
    with pytest.raises(S.McpToolError, match="does not start.*security_level.*signed"):
        S.http_app(node.node, token=token)


def test_the_tool_list_says_which_tools_run_only_signed_and_only_where_they_do(node):
    server = S.build_server(node.node)

    def listed(who: str | None) -> dict[str, str]:
        async def ask() -> dict[str, str]:
            token = S.PASS.set(a_pass(who) if who else {})
            try:
                return {tool.name: tool.description for tool in await server.list_tools()}
            finally:
                S.PASS.reset(token)
        return asyncio.run(ask())

    as_shipped = {tool["name"]: tool["description"] for tool in S.tool_list(node.node)}
    assert listed("boss") == as_shipped and listed(None) == as_shipped, "at account not a word changes"

    node_settings(node, security_level="signed")
    signed = {name for name, text in listed("boss").items() if text.endswith(S.SIGNED_ONLY_SAID)}
    assert signed == {tool["name"] for tool in S.tool_list(node.node) if not tool["read_only"]} - {"run-select"}
    assert listed(None) == as_shipped, "a local caller signs nothing"
    assert listed("ana")["run-select"] == as_shipped["run-select"]


def test_the_shipped_reference_and_the_checks_agree_on_the_most_seconds():
    """The field's limit is the reference's; the page a person reads and the model that refuses are one file."""
    text = (Path(S.__file__).resolve().parents[1] / "common" / "catalogue" / "shared_config_objects.json").read_text(
        encoding="utf-8")
    entry = next(item for item in json.loads(text)["shared_config_objects"] if item["object"] == "mcp_tools_settings")
    field = next(item for item in entry["fields"] if item["field"] == "signed_call_seconds")
    assert (field["constraint"]["min"], field["constraint"]["max"], field["default"]) == (1, 3600, "120")
