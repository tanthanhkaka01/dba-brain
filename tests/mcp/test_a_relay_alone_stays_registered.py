"""A node that runs only its relay stays registered for as long as it runs - no scheduler has to ask for it.

A request is answered only while dbabrain.dev's last signed word on the node's certificate is younger than the contact
window the certificate carries (six hours on the live service). The scheduler's watch asks again every quarter of it;
``dbabrain mcp connect`` asked once, before it connected. So a node with a relay and no scheduler - the test node of the
public address, or a machine where somebody only ran ``dbabrain mcp connect`` - answered for six hours and then refused
every request while its connection stood (2026-12-22 22:24Z, found by asking it).

- happens: the relay asks again in time, by itself, and a request long after the window is answered;
- must not happen: an ask while the kept answer is fresh, or a second one within the same quarter after one that failed;
- fails: dbabrain.dev out of reach - said, tried again, and the old answer is never made younger.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from dbabrain.db import node_certificate as nc
from dbabrain.lib import node_registration as nr
from dbabrain.mcp import relay
from tests.lib.test_a_node_certificate_opens_the_premium_features import (
    ADMIN, CONTACT_SECONDS, NODE_ID, NOW, TOKEN, CertSigner)

START = NOW.timestamp()
QUARTER = CONTACT_SECONDS // 4


class _Node:
    """A node as its store holds it: the row is read and written whole, by the relay's own reader and writer."""

    def __init__(self, signer: CertSigner, tmp_path) -> None:
        self.data_dir = tmp_path
        self.row = nc.Held(node_id=NODE_ID, node_token=TOKEN, account=ADMIN, server_record=signer.record(),
                           certificate=signer.certificate(), status=signer.status(checked=NOW))

    def registration(self) -> nc.Held:
        return self.row

    def hold(self, **changes) -> nc.Held:
        self.row = replace(self.row, **changes)
        return self.row

    def record_build(self, _answer, *, cert_id: str) -> bool:
        return False


@pytest.fixture
def signer(monkeypatch) -> CertSigner:
    made = CertSigner()
    monkeypatch.setattr(nr, "SIGNING_PUBLIC_KEYS", made.keys)
    monkeypatch.setattr(relay, "node_id_of", lambda _node: NODE_ID)
    return made


@pytest.fixture
def node(signer, tmp_path) -> _Node:
    return _Node(signer, tmp_path)


def _due(node, *, after: float, tried: float | None = None) -> int:
    return relay.contact_due(node, tried_at=None if tried is None else START + tried, now=START + after)


# --------------------------------------------------------------------------- #
# when it asks
# --------------------------------------------------------------------------- #
def test_it_is_due_once_the_kept_answer_is_a_quarter_of_the_window_old(node):
    assert _due(node, after=QUARTER - 1) == 0
    assert _due(node, after=QUARTER) == QUARTER


def test_a_try_that_failed_is_not_made_again_within_the_same_quarter(node):
    assert _due(node, after=QUARTER + 60, tried=QUARTER) == 0
    assert _due(node, after=2 * QUARTER, tried=QUARTER) == QUARTER


def test_an_answer_the_scheduler_kept_leaves_the_relay_nothing_to_ask(node, signer):
    later = datetime.fromtimestamp(START + 2 * QUARTER, timezone.utc)
    node.hold(status=signer.status(checked=later))
    assert _due(node, after=2 * QUARTER + 60) == 0


def test_a_node_that_keeps_no_answer_yet_asks(node):
    node.hold(status="")
    assert _due(node, after=1) == QUARTER


def test_a_clock_set_back_does_not_put_the_next_ask_off(node):
    """The worker's clock is stepped back a minute each day: an answer *from the future* is not a fresh one."""
    assert _due(node, after=-60) == QUARTER
    assert _due(node, after=2 * QUARTER, tried=2 * QUARTER + 60) == QUARTER


@pytest.mark.parametrize("changes", [{"certificate": ""}, {"server_record": ""}])
def test_a_node_with_nothing_to_ask_about_asks_nothing(node, changes):
    node.hold(**changes)
    assert _due(node, after=10 * CONTACT_SECONDS) == 0


def test_a_store_that_cannot_be_read_asks_nothing(signer):
    broken = type("N", (), {"registration": lambda self: (_ for _ in ()).throw(OSError("the store went away"))})()
    assert _due(broken, after=10 * CONTACT_SECONDS) == 0


def test_the_scheduler_and_the_relay_ask_by_one_number():
    from dbabrain.jobs import key_watch

    assert key_watch.CONTACT_TRIES is nr.CONTACT_TRIES


# --------------------------------------------------------------------------- #
# the relay itself, past the window
# --------------------------------------------------------------------------- #
class _Clock:
    """A day in a second: each look is a quarter of an hour later while the relay runs - but not while dbabrain.dev is being
    asked. That ask runs on a thread of its own, and on a loaded machine the made-up hours passed before it had begun."""

    def __init__(self) -> None:
        self.now, self.asking = START, False

    def __call__(self) -> float:
        if not self.asking:
            self.now += QUARTER / 10
        return self.now


class _Socket:
    """Open and quiet until ``until`` says so, then one request, then closed."""

    def __init__(self, until, frame: str) -> None:
        self.until, self.frame, self.sent = until, frame, []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    def __aiter__(self):
        return self._frames()

    async def _frames(self):
        for _ in range(2000):
            if self.until():
                break
            await asyncio.sleep(0.005)
        yield self.frame
        for _ in range(400):
            if any(sent.get("id") for sent in self.sent):
                return
            await asyncio.sleep(0.005)

    async def send(self, text: str) -> None:
        self.sent.append(json.loads(text))

    async def close(self) -> None:
        return None


def _run(monkeypatch, node, *, get, past: float) -> tuple[dict, _Clock]:
    """The relay run whole on ``node`` until its clock is ``past`` seconds on, then asked one thing: its answer."""
    clock, ran = _Clock(), []

    class _Local:
        def __init__(self, _node) -> None:
            pass

        @asynccontextmanager
        async def running(self):
            yield

        async def answer(self, frame):
            ran.append(frame["id"])
            return {"id": frame["id"], "status": 200, "headers": {}, "body": "ran"}

    monkeypatch.setattr(relay, "LocalMcp", _Local)
    monkeypatch.setattr(relay, "accepts", lambda _node, _account: True)
    monkeypatch.setattr(relay.frame_pass, "check_pass", lambda *_a, **_k: {"user": ADMIN, "id": "f-1", "iat": int(clock.now)})
    monkeypatch.setattr(nc, "_get", get(clock))
    due, keep = relay.contact_due, relay.keep_status

    def due_held(*given, **named):
        # From the moment an ask is due, on the loop's side of the thread, to its end.
        every = due(*given, **named)
        clock.asking = bool(every)
        return every

    def keep_held(*given, **named):
        try:
            return keep(*given, **named)
        finally:
            clock.asking = False

    monkeypatch.setattr(relay, "contact_due", due_held)
    monkeypatch.setattr(relay, "keep_status", keep_held)
    # A frame's own check reads the wall clock: here the relay's.
    checked_at = relay.registration_of
    monkeypatch.setattr(relay, "registration_of", lambda n, **k: checked_at(n, **{**k, "now": clock.now}))
    socket = _Socket(lambda: clock.now >= START + past, json.dumps({"id": "f-1", "headers": {}, "body": "{}"}))
    asyncio.run(relay.serve(node, server="https://relay.example", token=TOKEN, connect=lambda *_a, **_k: socket,
                            once=True, accounts_of=list, accounts_answered=lambda _t: None, clock_slack_seconds=0,
                            clock=clock, state_every=0.002))
    return next(sent for sent in socket.sent if sent.get("id") == "f-1"), clock


def test_a_request_long_after_the_window_is_answered_with_no_scheduler(monkeypatch, node, signer):
    asked = []

    def get(clock):
        def answer(url, headers):
            asked.append(clock.now - START)
            assert url == "https://relay.example/node/status" and headers["authorization"] == f"Bearer {TOKEN}"
            return 200, {"signed": signer.status(checked=datetime.fromtimestamp(clock.now, timezone.utc))}
        return answer

    said, clock = _run(monkeypatch, node, get=get, past=5 * CONTACT_SECONDS)

    assert said["body"] == "ran"
    assert clock.now - START >= 5 * CONTACT_SECONDS
    gaps = [later - before for before, later in zip(asked, asked[1:], strict=False)]
    assert len(asked) >= 5 and min(gaps) >= QUARTER, "asked again in time, and never twice in one quarter"


def test_dbabrain_dev_out_of_reach_is_said_and_the_old_answer_ages_out(monkeypatch, node, capsys):
    kept = node.row.status

    def get(_clock):
        def answer(_url, _headers):
            raise OSError("no route to host")
        return answer

    said, _clock = _run(monkeypatch, node, get=get, past=2 * CONTACT_SECONDS)

    assert "does not hold" in said["body"] and "without contact" in said["body"]
    assert node.row.status == kept
    err = capsys.readouterr().err
    assert "was not refreshed" in err and f"asked again in {QUARTER} s" in err
