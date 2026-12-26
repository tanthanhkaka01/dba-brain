"""The node's link leaves dbabrain.dev, it is not cut: it says so, answers what it holds, and only then closes (2.9).

On an estate of two nodes the link goes with the scheduler's lease, so every deploy ended it. Until 2.9 the process died on the
daemon's SIGTERM with the calls it was running: a person who had asked for a backup read that nothing ran, and asked again.
The operator, 2026-12-24: *it runs HA already, why is it cut? It should not be.*

What is held here is the node's half, on a made-up dbabrain.dev:

- a call that was on its way when the node said ``leaving`` is answered too - dbabrain.dev's ``leaving-ok`` says there is none;
- a dbabrain.dev from before 2.9 never says it: the link serves on until it is replaced, and is gone when its time is over;
- told by dbabrain.dev that a newer link takes the calls, a link of a node that lost the lease does not come back and take them
  again: two links would close each other in turn until the daemon learned of the move.

The daemon's half is tests/jobs/test_a_service_leaves_before_it_is_ended.py; both sides together, with a real dbabrain.dev and
processes that move, are connector/worker/test/link_move_e2e.py.
"""

from __future__ import annotations

import asyncio
import json
import time
from contextlib import asynccontextmanager

import pytest

pytest.importorskip("mcp.server")

from test_a_frame_is_answered_once_across_a_restart import LIST, a_frame, node  # noqa: F401

from dbabrain.lib import scheduler_lease
from dbabrain.mcp import relay

LEAVING, LEAVING_OK = {"type": "leaving"}, {"type": "leaving-ok"}


class Link:
    """One connection as dbabrain.dev holds it: what it hands the node, what the node said, and how it ended."""

    def __init__(self, headers: dict) -> None:
        self.headers, self.sent, self.closed = headers, [], asyncio.Event()
        self.incoming: asyncio.Queue = asyncio.Queue()

    def hand(self, *frames: dict) -> None:
        for frame in frames:
            self.incoming.put_nowait(json.dumps(frame))

    async def send(self, text: str) -> None:
        if self.closed.is_set():
            raise ConnectionError("closed")
        self.sent.append(json.loads(text))

    async def close(self) -> None:
        self.closed.set()

    def __aiter__(self):
        return self

    async def __anext__(self) -> str:
        ended, came = asyncio.ensure_future(self.closed.wait()), asyncio.ensure_future(self.incoming.get())
        done, _ = await asyncio.wait({ended, came}, return_when=asyncio.FIRST_COMPLETED)
        ended.cancel()
        if came in done:
            return came.result()
        came.cancel()
        raise StopAsyncIteration

    async def said(self, wanted: dict, seconds: float = 5) -> None:
        async with asyncio.timeout(seconds):
            while wanted not in self.sent:
                await asyncio.sleep(0.01)

    def answered(self) -> list[str]:
        return [one["id"] for one in self.sent if one.get("status") == 200]


class Service:
    """dbabrain.dev, and the node's process that a test drives: ``links`` in the order they were opened."""

    def __init__(self, made, monkeypatch, *, seconds: float = 0.0) -> None:
        self.node, self.links, self.running, self.finish = made, [], [], asyncio.Event()
        self.stopping = asyncio.Event()
        service = self

        class Answers:
            def __init__(self, _node) -> None:
                pass

            @asynccontextmanager
            async def running(self):
                yield

            async def answer(self, frame: dict) -> dict:
                service.running.append(frame["id"])
                if frame["id"].startswith("slow"):
                    await service.finish.wait()
                return {"id": frame["id"], "status": 200, "headers": {}, "body": "{}"}

        monkeypatch.setattr(relay, "LocalMcp", Answers)
        monkeypatch.setattr(relay, "linked_again", lambda _node, _token: False)

    @asynccontextmanager
    async def connect(self, _url, *, additional_headers, **_options):
        link = Link(additional_headers)
        self.links.append(link)
        try:
            yield link
        finally:
            link.closed.set()

    def serve(self, *, leave_seconds: int | None = 30):
        return asyncio.create_task(relay.serve(
            self.node.node, server="https://relay.example", token="token-1", connect=self.connect, public_keys=self.node.worker.keys,
            accounts_of=list, accounts_answered=lambda _terms: None, clock_slack_seconds=300, state_every=0.02,
            stopping=self.stopping, leave_seconds=leave_seconds))

    async def link(self, number: int = 0, seconds: float = 5) -> Link:
        async with asyncio.timeout(seconds):
            while len(self.links) <= number:
                await asyncio.sleep(0.01)
        return self.links[number]

    async def runs(self, *ids: str) -> None:
        async with asyncio.timeout(5):
            while not set(ids) <= set(self.running):
                await asyncio.sleep(0.01)


def played(node, monkeypatch, scene) -> None:  # noqa: F811
    async def main() -> None:
        await asyncio.wait_for(scene(Service(node, monkeypatch)), 20)

    asyncio.run(main())


def test_told_to_stop_it_answers_what_it_holds_and_what_was_on_its_way_and_then_ends(node, monkeypatch):  # noqa: F811
    async def scene(service: Service) -> None:
        process = service.serve()
        link = await service.link()
        link.hand(a_frame(node, "slow-1", LIST))
        await service.runs("slow-1")

        service.stopping.set()
        await link.said(LEAVING)
        link.hand(a_frame(node, "crossed", LIST), LEAVING_OK)   # sent before dbabrain.dev read that the link leaves
        await service.runs("crossed")
        await asyncio.sleep(0.1)
        assert not link.closed.is_set() and link.answered() == ["crossed"], "one call still runs: the link stays for its answer"

        service.finish.set()
        await process   # it returns: nothing is raised, and its process ends 0
        assert sorted(link.answered()) == ["crossed", "slow-1"] and len(service.links) == 1

    played(node, monkeypatch, scene)


def test_a_link_with_nothing_in_hand_closes_as_soon_as_it_is_told_that_nothing_is_on_its_way(node, monkeypatch):  # noqa: F811
    async def scene(service: Service) -> None:
        process = service.serve()
        link = await service.link()
        service.stopping.set()
        await link.said(LEAVING)
        await asyncio.sleep(0.1)
        assert not link.closed.is_set(), "a call may be on its way: a link that closed on it would lose it"
        link.hand(LEAVING_OK)
        await process
        assert link.sent[-1] == LEAVING

    played(node, monkeypatch, scene)


def test_a_dbabrain_dev_from_before_2_9_is_served_until_the_time_is_over(node, monkeypatch):  # noqa: F811
    """It knows no `leaving`: it answers nothing to it, and goes on sending calls to the only link it has."""
    async def scene(service: Service) -> None:
        process = service.serve(leave_seconds=1)
        link = await service.link()
        service.stopping.set()
        await link.said(LEAVING)
        link.hand(a_frame(node, "after", LIST))
        await service.runs("after")
        began = time.monotonic()
        await process
        assert link.answered() == ["after"] and 0.5 < time.monotonic() - began < 3

    played(node, monkeypatch, scene)


def test_a_call_that_outlasts_the_stated_time_does_not_keep_the_process(node, monkeypatch, capsys):  # noqa: F811
    async def scene(service: Service) -> None:
        process = service.serve(leave_seconds=1)
        link = await service.link()
        link.hand(a_frame(node, "slow-1", LIST))
        await service.runs("slow-1")
        service.stopping.set()
        link.hand(LEAVING_OK)
        await process
        assert link.answered() == []

    played(node, monkeypatch, scene)
    assert "1 request(s) still ran after 1 s - their answers are not sent" in capsys.readouterr().err


def test_a_link_replaced_by_the_new_holders_does_not_take_the_calls_back(node, monkeypatch, capsys):  # noqa: F811
    async def scene(service: Service) -> None:
        moved: list[bool] = []
        monkeypatch.setattr(relay, "lease_moved", lambda _node: bool(moved))
        process = service.serve()
        link = await service.link()
        link.hand(a_frame(node, "slow-1", LIST))
        await service.runs("slow-1")
        moved.append(True)
        link.hand({"type": "leave", "why": "a newer connection of this node takes its calls now"})
        await link.said(LEAVING)
        link.hand(LEAVING_OK)
        service.finish.set()
        await asyncio.wait_for(link.closed.wait(), 5)
        assert link.answered() == ["slow-1"], "a newer link cuts nothing the older one holds"

        await asyncio.sleep(1.5)   # the first wait before it connects again is one second
        assert len(service.links) == 1 and not process.done(), "it waits for its daemon, which learns of the move by itself"
        service.stopping.set()
        await asyncio.wait_for(process, 2)

    played(node, monkeypatch, scene)
    assert "another node holds the scheduler's lease" in capsys.readouterr().err


def test_a_link_replaced_while_the_lease_is_its_own_comes_back(node, monkeypatch):  # noqa: F811
    """Somebody ran `dbabrain mcp connect` by hand beside the service: when theirs ends, the service's is there."""
    async def scene(service: Service) -> None:
        process = service.serve()
        link = await service.link()
        link.hand({"type": "leave", "why": "a newer connection of this node takes its calls now"}, LEAVING_OK)
        again = await service.link(1)
        assert again.headers[relay.PROCESS_HEADER] == link.headers[relay.PROCESS_HEADER], (
            "one process: dbabrain.dev replaces its earlier connection at once, for that one is dead")
        service.stopping.set()
        await again.said(LEAVING)
        again.hand(LEAVING_OK)
        await process

    played(node, monkeypatch, scene)


@pytest.fixture
def chat(monkeypatch):
    """What the node's own chat is told, and the hour in which it is told once begun anew."""
    from dbabrain.mcp import told

    said: list[str] = []
    monkeypatch.setattr(told, "_queued", lambda _node, text, kind: said.append(f"{kind}: {text}") or "")
    monkeypatch.setattr(relay, "_taken_said", [])
    return said


TAKEN = {"type": "leave", "why": "a newer connection of this node takes its calls now", "from": "203.0.113.9 XX"}


def test_a_link_another_connection_took_is_said_on_the_nodes_chat_with_where_it_came_from(node, monkeypatch, chat):  # noqa: F811
    """The token and the node_id are all a connection shows: whoever took them reads every call, and the node said one line in its
    own log (V-03 of the review of 2026-12-25)."""
    async def scene(service: Service) -> None:
        process = service.serve()
        for number in (0, 1):
            link = await service.link(number)
            link.hand(TAKEN, LEAVING_OK)
            await asyncio.wait_for(link.closed.wait(), 5)
        await service.link(2, seconds=8)
        service.stopping.set()
        service.links[2].hand(LEAVING_OK)
        await process

    played(node, monkeypatch, scene)
    (text,) = chat
    assert text.startswith("warning: WARNING|") and "from 203.0.113.9 XX" in text and "--relink" in text


def test_a_link_that_went_with_the_schedulers_lease_is_no_news(node, monkeypatch, chat):  # noqa: F811
    async def scene(service: Service) -> None:
        monkeypatch.setattr(relay, "lease_moved", lambda _node: bool(service.links))
        process = service.serve()
        link = await service.link()
        link.hand(TAKEN, LEAVING_OK)
        await asyncio.wait_for(link.closed.wait(), 5)
        service.stopping.set()
        await asyncio.wait_for(process, 5)

    played(node, monkeypatch, scene)
    assert chat == []


def test_a_link_that_is_told_to_stop_is_no_news_either(node, monkeypatch, chat):  # noqa: F811
    async def scene(service: Service) -> None:
        process = service.serve()
        link = await service.link()
        service.stopping.set()
        await link.said(LEAVING)
        link.hand(TAKEN, LEAVING_OK)
        await process

    played(node, monkeypatch, scene)
    assert chat == []


def test_told_to_stop_between_two_connections_it_ends_and_opens_none(node, monkeypatch):  # noqa: F811
    async def scene(service: Service) -> None:
        process = service.serve()
        link = await service.link()
        await link.close()
        await asyncio.sleep(0.1)
        service.stopping.set()
        await asyncio.wait_for(process, 0.8)
        assert len(service.links) == 1

    played(node, monkeypatch, scene)


class _Lease:
    def __init__(self, answer) -> None:
        self.answer, self.asked = answer, []

    def users(self):
        return self

    store = users

    def scheduler_lease_names(self, token):
        self.asked.append(token)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.mark.parametrize("answer, moved", [(True, False), (False, True), (OSError("the store went away"), False)],
                         ids=["still this node's", "another node's", "a store that cannot be read says nothing"])
def test_the_lease_a_link_was_started_under_is_asked_of_the_store(monkeypatch, answer, moved):
    monkeypatch.setenv(scheduler_lease.ENV_VAR, "7:node-a")
    store = _Lease(answer)

    assert relay.lease_moved(store) is moved
    assert store.asked == [scheduler_lease.LeaseToken(node="node-a", number=7)]


def test_a_link_a_person_started_is_under_no_lease(monkeypatch):
    monkeypatch.delenv(scheduler_lease.ENV_VAR, raising=False)
    store = _Lease(False)

    assert relay.lease_moved(store) is False and store.asked == []
