"""A frame dbabrain.dev signed runs once, also when the node's process was restarted in between (2.7.0.79, ORD 572 P-08).

The node refuses a frame it has answered by the ids it remembers - and it remembered them in its process alone. A pass is good
for two minutes and the clock's slack, seven in all, so for that long after a restart a frame taken off the wire ran a second
time: a job started twice, a session ended that was not the one meant. Every call has its row in the store before it runs,
with its frame's id, so what the process forgot the store is asked. The relay runs whole here, twice over one store.
"""

from __future__ import annotations

import asyncio
import json
import time
from contextlib import asynccontextmanager

import pytest

pytest.importorskip("mcp.server")

from test_a_call_that_changes_something_is_signed_by_its_person import _Socket, body_of, said
from test_a_node_checks_each_frame_itself import _Worker
from test_a_relayed_call_runs_as_its_user import APP, OWNER, SELECT_ON, Node, grant, user

from dbabrain.db import mcp_requests as R
from dbabrain.lib import frame_pass
from dbabrain.mcp import relay


@pytest.fixture
def node(tmp_path, monkeypatch) -> Node:
    made = Node(tmp_path, monkeypatch)
    made.seed(user("ana", 50, grants=[grant(["run-select"], server_id=["SQL-A"])]))
    made.worker, made.node_id = _Worker(), R.node_id(made.store)
    monkeypatch.setattr(relay, "node_id_of", lambda _node: made.node_id)
    monkeypatch.setattr(relay, "registration_why", lambda _node, **_k: "")
    monkeypatch.setattr(relay, "stored_account", lambda _node: OWNER)
    monkeypatch.setattr(relay, "bound_keys", lambda _node, *, public_keys=None: public_keys)
    return made


def a_frame(node: Node, fid: str, body: str, *, signed_at: float | None = None) -> dict:
    now = int(time.time() if signed_at is None else signed_at)
    frame = node.worker.frame(fid=fid, user="ana@example.org", account=OWNER, body=body, iat=now, node_id=node.node_id,
                              client_id="client-1", client_name=APP, redirect_host="claude.ai", key_id="key-ana",
                              key_iat=now - 3600, key_exp=now + 86400)
    frame["headers"]["accept"] = "application/json, text/event-stream"
    return frame


def relayed_by_a_new_process(node: Node, *frames: dict) -> dict[str, dict]:
    """A relay started now - it remembers nothing - handed ``frames``: its reply to each."""
    socket = _Socket(list(frames))

    @asynccontextmanager
    async def connect(*_a, **_k):
        yield socket

    asyncio.run(relay.serve(node.node, server="https://relay.example", token="token-1", connect=connect, once=True,
                            public_keys=node.worker.keys, accounts_of=list, accounts_answered=lambda _terms: None,
                            clock_slack_seconds=300))
    return {reply["id"]: reply for reply in socket.sent if reply.get("id")}


CALL = body_of("run-select", SELECT_ON("SQL-A"))
LIST = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})


def refusal(reply: dict) -> str:
    return json.loads(reply["body"])["result"]["content"][0]["text"]


def test_a_call_sent_again_after_a_restart_does_not_run_again(node):
    frame = a_frame(node, "f-1", CALL)

    assert said(relayed_by_a_new_process(node, frame)["f-1"])["success"] is True
    again = relayed_by_a_new_process(node, frame)["f-1"]

    assert frame_pass.ANSWERED in refusal(again) and "Nothing ran" in refusal(again)
    assert node.ran.commands == ["run-sql"] and len(node.rows()) == 1


def test_a_new_call_after_a_restart_runs(node):
    relayed_by_a_new_process(node, a_frame(node, "f-1", CALL))

    assert said(relayed_by_a_new_process(node, a_frame(node, "f-2", CALL))["f-2"])["success"] is True
    assert node.ran.commands == ["run-sql", "run-sql"]


def test_a_call_that_was_refused_the_first_time_is_not_tried_again_either(node):
    frame = a_frame(node, "f-1", body_of("run-select", SELECT_ON("SQL-B")))

    assert said(relayed_by_a_new_process(node, frame)["f-1"])["refused"] == "refused_grant"
    assert frame_pass.ANSWERED in refusal(relayed_by_a_new_process(node, frame)["f-1"])


def test_whether_it_ran_cannot_be_read_so_it_does_not_run(node, monkeypatch):
    def gone(*_a, **_k):
        raise OSError("the store went away")

    monkeypatch.setattr(R, "frame_recorded", gone)
    reply = relayed_by_a_new_process(node, a_frame(node, "f-1", CALL))["f-1"]

    assert "cannot be read" in refusal(reply) and node.ran.commands == [] and node.rows() == []


def test_a_list_of_tools_asked_again_is_answered_again(node):
    """It has no row, and nothing it does is done twice."""
    frame = a_frame(node, "l-1", LIST)
    for _process in range(2):
        assert "tools" in json.loads(relayed_by_a_new_process(node, frame)["l-1"]["body"])["result"]


def test_the_store_is_asked_only_of_a_pass_that_may_be_older_than_the_process(node, monkeypatch):
    """Past the window the process' own memory holds every frame there can be: no read a call, for days."""
    asked = []
    monkeypatch.setattr(R, "frame_recorded", lambda _store, frame_id: asked.append(frame_id) or False)
    monkeypatch.setattr(frame_pass, "check_pass", lambda frame, **_k: {"user": "ana@example.org", "id": frame["id"],
                                                                       "iat": int(frame["id"].split("@")[1])})
    now = int(time.time())
    relayed_by_a_new_process(node, *(a_frame(node, f"{name}@{at}", LIST) for name, at in (
        ("before", now - 100), ("within the slack", now + 290), ("after", now + 400))))

    assert [name.split("@")[0] for name in sorted(asked)] == ["before", "within the slack"]
