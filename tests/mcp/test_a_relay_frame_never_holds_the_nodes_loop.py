"""A relayed frame never holds the node's loop, and a dropped socket takes its frames with it.

Why it matters - the incident of 2026-12-17 on the worker (2.89.98): ``dbabrain mcp connect --wait-for-link`` stayed
alive for hours at full CPU in user space, answering no frame, sending no ping, never reconnecting, saying nothing -
until it was killed. The cause: ``LocalMcp.answer`` gave the SDK a ``receive()`` that handed back the request body again
at once on every call, where ASGI's contract is to wait until the client goes away. The SDK's 2026-07-28 transport
watches a streamed answer's client with ``while (await receive()).get("type") != "http.disconnect": pass`` - so one
``subscriptions/listen`` frame looped for ever without once yielding, and the whole relay was held with it.

A frame is one request and one answer: an answer that streams is ended and answered with why. A connection that ends
takes its frames' tasks with it, so nothing of the old socket shares the loop with the next one. And ``kill -USR1``
writes every thread's stack to stderr, so the next hang is read without tools.
"""

from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
from types import SimpleNamespace

import pytest
from answer_samples import command_answer
from test_claude_reaches_dbabrain_through_mcp import REPO, RELAY_NODE_ID, _frame, _relayed_node

pytest.importorskip("mcp.server")

from dbabrain.lib import mcp_tools as M  # noqa: E402
from dbabrain.mcp import relay  # noqa: E402
from dbabrain.mcp import server as S  # noqa: E402

#: A node's MCP settings as shipped: the command reads them before it links.
SETTINGS = M.parse_mcp_tools(M.DEFAULTS)

LISTEN = {"jsonrpc": "2.0", "id": 7, "method": "subscriptions/listen",
          "params": {"notifications": {"toolsListChanged": True},
                     "_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                               "io.modelcontextprotocol/clientInfo": {"name": "claude.ai", "version": "1"},
                               "io.modelcontextprotocol/clientCapabilities": {}}}}
#: What the Worker forwards of a 2026-07-28 client's request (connector/worker/src/node-answer.ts).
MODERN = {"mcp-protocol-version": "2026-07-28", "mcp-method": "subscriptions/listen"}


def _with_headers(text: str, extra: dict[str, str]) -> str:
    frame = json.loads(text)
    frame["headers"] = {**frame["headers"], **extra}
    return json.dumps(frame)


def _within(seconds: float, work):
    """``work()`` on a thread of its own, given ``seconds``: a loop that spins never comes back, and the test says so
    instead of hanging the suite with it."""
    out: dict[str, object] = {}

    def run() -> None:
        try:
            out["value"] = work()
        except BaseException as exc:  # noqa: BLE001 - handed to the test
            out["error"] = exc

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    assert not thread.is_alive(), f"the relay's loop did not come back within {seconds} s - it is held"
    if "error" in out:
        raise out["error"]  # type: ignore[misc]
    return out.get("value")


@pytest.fixture
def node(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.json").write_bytes((REPO / "config.example.json").read_bytes())
    monkeypatch.chdir(home)
    monkeypatch.setattr(S, "_log", lambda _node, **_row: None)
    monkeypatch.setattr(relay, "node_id_of", lambda _node: RELAY_NODE_ID)
    monkeypatch.setattr(relay, "registration_why", lambda _node, **_k: "")
    monkeypatch.setattr(relay, "stored_account", lambda _node: "person@example.com")
    monkeypatch.setattr(relay, "bound_keys", lambda _node, *, public_keys=None: public_keys)
    found = _relayed_node(tmp_path)
    found.users().accounts_answered([{"account": "person@example.com", "tunnel_key_seconds": 1209600}])
    return found


def test_a_frame_asking_for_a_stream_is_answered_at_once_with_why(node):
    local = relay.LocalMcp(node)
    frame = json.loads(_with_headers(_frame("listen", LISTEN), MODERN))

    async def answer():
        async with local.running():
            return await local.answer(frame)

    reply = _within(20, lambda: asyncio.run(answer()))
    body = json.loads(reply["body"])
    assert reply["status"] == 200 and reply["headers"] == {"content-type": "application/json"}
    assert body["id"] == 7 and "one answer per frame" in body["error"]["message"]
    assert body["error"]["message"].startswith("refused by your dbabrain node")


class _Socket:
    """The Worker's socket as the node sees it. ``drop`` ends it as a lost TCP connection does; a send after that
    fails as websockets' does."""

    def __init__(self, frames, *, drop_after: float | None = None, first_after: float = 0.0):
        self.frames, self.sent = list(frames), []
        self.drop_after, self.first_after, self.dropped = drop_after, first_after, False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        from websockets.exceptions import ConnectionClosedError

        if self.first_after:
            await asyncio.sleep(self.first_after)
            self.first_after = 0.0
        if self.frames:
            return self.frames.pop(0)
        if self.drop_after is not None:
            await asyncio.sleep(self.drop_after)
            self.dropped = True
            raise ConnectionClosedError(None, None)
        await asyncio.sleep(3600)

    async def send(self, text):
        from websockets.exceptions import ConnectionClosedError

        if self.dropped:
            raise ConnectionClosedError(None, None)
        self.sent.append(json.loads(text))

    async def close(self):
        self.dropped = True


def _answers(socket) -> dict:
    return {reply.get("id"): reply for reply in socket.sent if reply.get("id")}


def test_a_stream_asked_on_a_live_socket_leaves_the_next_frame_answered(node):
    socket = _Socket([_with_headers(_frame("listen", LISTEN), MODERN),
                      _frame("listed", {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})])

    async def run():
        serving = asyncio.create_task(relay.serve(node, server="https://relay.example", token="t",
                                                  connect=lambda *_a, **_k: socket, public_keys=_keys(),
                                                  accounts_of=list, accounts_answered=lambda _t: None))
        for _ in range(100):
            if {"listen", "listed"} <= set(_answers(socket)):
                break
            await asyncio.sleep(0.05)
        serving.cancel()
        return _answers(socket)

    answers = _within(20, lambda: asyncio.run(run()))
    assert "one answer per frame" in answers["listen"]["body"]
    assert '"tools"' in answers["listed"]["body"], "the frame after the stream was answered"


def _keys():
    from test_claude_reaches_dbabrain_through_mcp import PASSES

    return PASSES.keys


def test_the_frames_of_a_dropped_socket_end_with_it_and_the_next_connection_answers(node, monkeypatch):
    """The link dropped while a call ran (the worker's stderr: *the connection ended (ConnectionClosedError: no close
    frame received or sent); again in 1 s*): the call's task ends with its socket - its answer had nowhere to go - and
    the tool already running in its thread still finishes and is recorded; the next connection answers."""
    finished: list[float] = []

    def spawn(command, request, *, timeout_seconds=None, **_k):
        time.sleep(2.0)
        finished.append(time.monotonic())
        return SimpleNamespace(stdout=json.dumps(command_answer(command)), stderr="", returncode=0), ""

    monkeypatch.setattr(S.common_cli, "spawn", spawn)
    call = {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
            "params": {"name": "list-targets", "arguments": {"request": {}}}}
    first = _Socket([_frame("slow", call)], drop_after=0.2)
    # The next connection's frame comes after the old call's thread has finished: the SDK's own task group, which
    # the cancelled call's server task belongs to, must still serve it.
    second = _Socket([_frame("after", {"jsonrpc": "2.0", "id": 3, "method": "tools/list"})], first_after=2.0)
    sockets = [first, second]
    seen: dict[str, object] = {}

    def frame_tasks() -> list[asyncio.Task]:
        return [task for task in asyncio.all_tasks() if not task.done()
                and getattr(task.get_coro(), "__qualname__", "").endswith("serve.<locals>.handle")]

    async def run():
        serving = asyncio.create_task(relay.serve(node, server="https://relay.example", token="t",
                                                  connect=lambda *_a, **_k: sockets.pop(0), public_keys=_keys(),
                                                  accounts_of=list, accounts_answered=lambda _t: None))
        while not first.dropped:
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.3)
        seen["tasks_after_drop"] = len(frame_tasks())
        seen["tool_still_running"] = not finished
        for _ in range(200):
            if "after" in _answers(second):
                break
            await asyncio.sleep(0.05)
        seen["serving"] = not serving.done()
        serving.cancel()

    _within(30, lambda: asyncio.run(run()))
    assert seen["tool_still_running"], "the check ran while the old socket's call was still in its thread"
    assert seen["tasks_after_drop"] == 0, "a frame's task outlived its socket"
    assert seen["serving"] and '"tools"' in _answers(second)["after"]["body"]
    assert finished, "the tool already running finished in its thread"
    with node.users().store().connect() as conn:
        rows = [dict(row) for row in conn.execute("SELECT frame_id, status FROM mcp_requests")]
    assert rows == [{"frame_id": "slow", "status": "done"}], "the call that ran is recorded as it ended"


def test_kill_usr1_writes_every_threads_stack_to_stderr(monkeypatch):
    import faulthandler
    import signal

    from dbabrain.mcp import cli

    registered = []
    monkeypatch.setattr(signal, "SIGUSR1", 10, raising=False)
    monkeypatch.setattr(faulthandler, "register", lambda *a, **k: registered.append((a, k)), raising=False)
    assert cli.stacks_on_signal() is True
    assert registered == [((10,), {"file": sys.stderr, "all_threads": True})]

    monkeypatch.delattr(signal, "SIGUSR1")
    assert cli.stacks_on_signal() is False, "a system with no SIGUSR1 has nothing to register"


def test_the_connect_service_registers_the_stack_dump_before_it_connects(monkeypatch):
    from dbabrain.lib import dbabrain_key
    from dbabrain.mcp import cli

    order = []
    users = SimpleNamespace(accounts_of=list, redeem_invite=None, pending_invites=list, accounts_answered=list)
    monkeypatch.setattr(cli, "_node", lambda _home: SimpleNamespace(data_dir=None, users=lambda: users, settings=SETTINGS))
    monkeypatch.setattr(dbabrain_key, "link_gate_here", lambda **_k: None)
    monkeypatch.setattr(dbabrain_key, "said_at_the_door", lambda *_a, **_k: None)
    monkeypatch.setattr(cli, "stacks_on_signal", lambda: order.append("stacks") or True)
    monkeypatch.setattr(relay, "connect_node", lambda *_a, **_k: order.append("connect"))
    assert cli.main(["connect", "--wait-for-link"]) == 0
    assert order == ["stacks", "connect"]
