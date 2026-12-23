"""A deploy moves the scheduler lease off a node before it stops that node's container.

The operator, 2026-12-19: *every deploy interrupts the worker's jobs* - and that day a store step met
after the switch left the estate without a backup for 13 minutes. With two nodes on one store
(2.7.0.20) a deploy of one need stop nothing: the other schedules meanwhile. What `control` does about
the lease first is decided in `control/scheduler_handover.py`, from the node's own
`db.cli scheduler-status` - and each way it could go wrong is a test here, with a made-up node that
answers as the store command does and a clock the test moves:

- **A standby is switched at once.** It schedules nothing; stopping it stops nothing.
- **The holder hands the lease over first**, to the one other node that reports - and the deploy waits
  until that node *has* it. Then it waits for the runs in flight on the node being left, for as long as
  that node's own `handover_wait_seconds` says; what is left after that is cut, as every deploy before.
- **A hand-over nobody takes changes nothing.** The ask is withdrawn, nothing was stopped, the deploy
  fails with the node to look at - the holder still schedules.
- **The holder alone is stopped as before**, and that is said: one node cannot upgrade without a stop.
- **Nothing is guessed.** A running container that does not answer refuses the deploy; two standbys
  ask the operator which; the waits are the node's stated numbers - none is in this module.
- **The first rolling upgrade** meets a version that has no lease command: that node is stopped for the
  switch as every deploy before it was - the last one that is.
"""

from __future__ import annotations

import base64
import json
from types import SimpleNamespace

import pytest

from dbabrain.control import scheduler_handover as handover
from dbabrain.control.scheduler_handover import Answer

SETTINGS = {"lease_seconds": 60, "renew_seconds": 10, "handover_wait_seconds": 1800}


def _node(name, *, live=True, version="2.7.0"):
    return {"node": name, "host": f"host-of-{name}", "version": version, "state": "running", "live": live,
            "holds_lease": False, "open_runs": 0}


def _status(*, this="node-a", holder="node-a", held=True, nodes=("node-a", "node-b"), runs=(), settings=SETTINGS,
            number=4):
    return Answer(envelope={"success": True, "operation": "scheduler-status", "data": {
        "this_node": this, "this_node_holds": held and holder == this, "settings": settings,
        "lease": {"held": held, "holder_node": holder, "holder_host": f"host-of-{holder}", "number": number},
        "nodes": [_node(name) for name in nodes],
        "open_runs": [{"node": node, "code": code, "lease_number": lease} for node, code, lease in runs]}})


# --------------------------------------------------------------------------- #
# What a deploy does first
# --------------------------------------------------------------------------- #
def test_a_standby_is_switched_at_once():
    move = handover.decide(_status(this="node-b", holder="node-a"))

    assert move.kind == handover.SWITCH_AT_ONCE
    assert "this node stands by - node node-a on host-of-node-a schedules" in move.why
    assert [one["node"] for one in move.others] == ["node-a"], "the other node is known: its image is kept"


def test_the_holder_with_one_node_standing_by_hands_over_to_it():
    move = handover.decide(_status())

    assert (move.kind, move.to_node) == (handover.HAND_OVER, "node-b")
    assert "node-b on host-of-node-b (2.7.0) takes the scheduler lease before the switch" in move.why


def test_the_holder_alone_is_stopped_as_before_and_that_is_said():
    move = handover.decide(_status(nodes=("node-a",)))

    assert move.kind == handover.STOP_AS_BEFORE
    assert "no other node is standing by: the schedule stops for the switch, as before" in move.why


def test_a_node_that_does_not_report_does_not_count_as_standing_by():
    answer = _status()
    answer.envelope["data"]["nodes"][1]["live"] = False

    assert handover.decide(answer).kind == handover.STOP_AS_BEFORE


def test_two_nodes_standing_by_are_not_chosen_between():
    move = handover.decide(_status(nodes=("node-a", "node-b", "node-c")))

    assert move.kind == handover.REFUSED
    assert "2 other nodes are reporting" in move.why and "--to-node" in move.why


def test_nobody_holding_the_lease_is_a_node_that_schedules_nothing_right_now():
    move = handover.decide(_status(held=False))

    assert move.kind == handover.SWITCH_AT_ONCE and "nobody holds the scheduler lease" in move.why


def test_a_node_that_states_no_lease_schedules_nothing():
    move = handover.decide(_status(settings=None, held=False))

    assert move.kind == handover.SWITCH_AT_ONCE and "states no scheduler_lease block" in move.why


def test_a_version_from_before_the_lease_is_stopped_as_every_deploy_before_it_was():
    move = handover.decide(Answer(why="no_command", detail="invalid choice: 'scheduler-status'"))

    assert move.kind == handover.STOP_AS_BEFORE
    assert "the running version has no scheduler lease" in move.why and "the last one that is" in move.why


def test_a_running_container_that_does_not_answer_refuses_the_deploy():
    silent = handover.decide(Answer(why="no_answer", detail="exit 137"))
    failed = handover.decide(Answer(envelope={"success": False, "error": "PostgresStoreError: no route to host"}))

    assert silent.kind == handover.REFUSED and "did not answer scheduler-status (exit 137)" in silent.why
    assert failed.kind == handover.REFUSED and "no route to host" in failed.why


# --------------------------------------------------------------------------- #
# The container is asked - or is not there to ask
# --------------------------------------------------------------------------- #
class _Client:
    """Answers what a container would: the lock state on `run`, a db.cli command on `run_script`."""

    def __init__(self, *, state=None, exit_code=0, script=None, state_error=""):
        self.state, self.exit_code, self.state_error = state, exit_code, state_error
        self.script = script or (lambda _text: SimpleNamespace(stdout="", stderr="", exit_code=0))
        self.scripts: list[tuple[str, str]] = []

    def run(self, _command):
        if self.state_error:
            return SimpleNamespace(exit_code=1, ok=False, stdout="", stderr=self.state_error)
        if self.exit_code == 3:
            return SimpleNamespace(exit_code=3, ok=False, stdout="", stderr="")
        lines = ["/run/dbabrain/unlock", "none", json.dumps(self.state or {})]
        return SimpleNamespace(exit_code=0, ok=True, stdout="\n".join(lines) + "\n", stderr="")

    def run_script(self, text, *, stdin=""):
        self.scripts.append((text, stdin))
        return self.script(text)


def _answers(envelope):
    return lambda _text: SimpleNamespace(stdout=json.dumps(envelope) + "\n", stderr="", exit_code=0)


def test_a_locked_daemon_schedules_nothing_and_is_not_asked():
    client = _Client(state={"state": "locked", "at": "2026-12-22T03:00:00Z"})

    move = handover.read_move(client, "dbabrain", "k3y")

    assert move.kind == handover.SWITCH_AT_ONCE and "the daemon in dbabrain is locked" in move.why
    assert client.scripts == [], "no command was run in it: there was nothing to ask"


def test_a_container_that_is_not_there_is_switched_as_before():
    client = _Client(state_error="Error: No such container: dbabrain_b")

    move = handover.read_move(client, "dbabrain_b", "k3y")

    assert move.kind == handover.SWITCH_AT_ONCE and "No such container" in move.why


def test_an_unlocked_daemon_is_asked_in_its_own_container_with_the_key_on_stdin_only():
    client = _Client(state={"state": "unlocked"}, script=_answers(_status(this="node-b").envelope))

    move = handover.read_move(client, "dbabrain_b", "k3y with $ and 'quotes'")

    assert move.kind == handover.SWITCH_AT_ONCE
    (script, stdin), = client.scripts
    assert "docker exec -i dbabrain_b" in script and "dbabrain.db.cli scheduler-status" in script
    assert "k3y" not in script, "the passphrase is never part of a command line"
    assert base64.b64decode(stdin.strip()).decode() == "k3y with $ and 'quotes'"


def test_an_answer_with_a_banner_in_front_is_still_read():
    envelope = _status().envelope
    client = _Client(script=lambda _text: SimpleNamespace(
        stdout="[dbabrain.config] store=postgresql\n" + json.dumps(envelope), stderr="", exit_code=0))

    answer = handover.ask_the_node(client, "dbabrain", "k", "scheduler-status", {})

    assert answer.envelope == envelope


def test_an_older_versions_argparse_error_is_read_as_no_such_command():
    client = _Client(script=lambda _text: SimpleNamespace(
        stdout="", exit_code=2,
        stderr="usage: cli.py ...\ncli.py: error: argument command: invalid choice: 'scheduler-status' (choose from ...)"))

    answer = handover.ask_the_node(client, "dbabrain", "k", "scheduler-status", {})

    assert answer.envelope is None and answer.why == "no_command"


def test_a_command_that_printed_nothing_readable_is_no_answer_with_what_it_said():
    client = _Client(script=lambda _text: SimpleNamespace(stdout="", stderr="Killed", exit_code=137))

    answer = handover.ask_the_node(client, "dbabrain", "k", "scheduler-status", {})

    assert (answer.why, answer.detail) == ("no_answer", "Killed")


# --------------------------------------------------------------------------- #
# The hand-over itself
# --------------------------------------------------------------------------- #
class _Node:
    """The node being left, as its store commands answer - and a clock."""

    def __init__(self, *, takes_after=10, runs_end_after=None, accepts=True, runs=(("node-a", "APP-BACKUP-RESTORE", 4),)):
        self.now = 0.0
        self.takes_after, self.runs_end_after, self.accepts = takes_after, runs_end_after, accepts
        self.runs = list(runs)
        self.asked: list[tuple[str, dict]] = []
        self.said: list[str] = []
        self.moved_at: float | None = None

    def sleep(self, seconds):
        self.now += seconds

    def clock(self):
        return self.now

    def ask(self, command, request):
        self.asked.append((command, dict(request)))
        if command == "scheduler-handover":
            if request.get("cancel"):
                return Answer(envelope={"success": True, "data": {"cancelled": True}, "message": "withdrawn"})
            if not self.accepts:
                return Answer(envelope={"success": False, "error": "node node-b is not reporting to the store"})
            return Answer(envelope={"success": True, "message": "node node-b was asked", "data": {}})
        moved = self.takes_after is not None and self.now >= self.takes_after
        if moved and self.moved_at is None:
            self.moved_at = self.now
        ended = (self.runs_end_after is not None and self.moved_at is not None
                 and self.now - self.moved_at >= self.runs_end_after)
        return _status(holder="node-b" if moved else "node-a", number=5 if moved else 4,
                       runs=() if ended else tuple(self.runs))

    def hand_over(self):
        move = handover.decide(_status())
        return handover.hand_over(self.ask, move, asked_by="deploy-code 2.7.1", sleep=self.sleep,
                                  clock=self.clock, say=self.said.append)


def test_the_lease_moves_then_the_runs_in_flight_are_waited_for():
    node = _Node(takes_after=10, runs_end_after=300)

    done = node.hand_over()

    assert node.asked[0] == ("scheduler-handover", {"to_node": "node-b", "asked_by": "deploy-code 2.7.1"})
    assert done["to_node"] == "node-b" and done["lease_number"] == 5 and done["left_open"] == []
    assert done["waited_seconds"] == 310
    assert any("node node-b holds the scheduler lease (number 5)" in line for line in node.said)
    assert any("waiting for 1 run(s) in flight on this node: APP-BACKUP-RESTORE (up to 1800 s" in line
               for line in node.said)
    assert node.said[-1] == "hand-over: no run of this node is in flight"


def test_the_node_is_asked_once_per_renewal_never_in_a_tight_loop():
    node = _Node(takes_after=30, runs_end_after=0)

    node.hand_over()

    asks = [command for command, _request in node.asked if command == "scheduler-status"]
    assert len(asks) == 3 and node.now == 30, "one read each renew_seconds - the node's number, not this module's"


def test_runs_still_open_after_the_nodes_own_wait_are_named_and_the_node_is_not_stopped_over_them():
    node = _Node(takes_after=10, runs_end_after=None)

    done = node.hand_over()

    assert [run["code"] for run in done["left_open"]] == ["APP-BACKUP-RESTORE"]
    assert 1810 < node.now - 10 <= 1830, "the node's handover_wait_seconds, and one renewal for its own stop"
    # Until the operator's word of 2026-12-22 the sentence ended "they are stopped with the container".
    assert "1 run(s) still open after 1800 s - this node's container is not stopped while they run" in node.said[-1]


def test_the_console_and_another_nodes_runs_are_not_waited_for():
    """Lease number 0 is a command every node runs; node-b's runs are node-b's."""
    node = _Node(takes_after=10, runs=(("node-a", "APP-WEBHOST", 0), ("node-b", "APP-METRICS", 5)))

    done = node.hand_over()

    assert done["left_open"] == [] and node.now == 10


def test_a_run_that_names_no_lease_number_is_waited_for():
    """A run started by a version from before the lease, on this node: not knowing is not 'outside'."""
    report = _status(runs=(("node-a", "APP-METRICS", None), ("node-a", "APP-WEBHOST", 0))).envelope["data"]

    assert [run["code"] for run in handover.leased_runs(report)] == ["APP-METRICS"]


def test_a_hand_over_nobody_takes_is_withdrawn_and_nothing_was_stopped():
    node = _Node(takes_after=None)

    with pytest.raises(handover.HandoverFailed) as failure:
        node.hand_over()

    assert "node node-b did not take the scheduler lease within 60 s" in str(failure.value)
    assert "the ask is withdrawn and this node still schedules. Nothing was stopped" in str(failure.value)
    assert node.asked[-1] == ("scheduler-handover", {"cancel": True, "asked_by": "deploy-code 2.7.1"})
    assert node.now == 80, "one lease, and a renewal for the reading of it - then it gives up"


def test_a_hand_over_the_store_refuses_fails_with_the_stores_own_reason():
    node = _Node(accepts=False)

    with pytest.raises(handover.HandoverFailed, match="not accepted: node node-b is not reporting"):
        node.hand_over()

    assert [command for command, _request in node.asked] == ["scheduler-handover"], "nothing was waited for"


def test_a_status_read_that_fails_once_does_not_end_the_wait():
    node = _Node(takes_after=20, runs_end_after=0)
    real, calls = node.ask, []

    def flaky(command, request):
        calls.append(command)
        if command == "scheduler-status" and calls.count("scheduler-status") == 1:
            return Answer(why="no_answer", detail="ssh: connection reset")
        return real(command, request)

    move = handover.decide(_status())
    done = handover.hand_over(flaky, move, asked_by="x", sleep=node.sleep, clock=node.clock, say=node.said.append)

    assert done["to_node"] == "node-b"


# --------------------------------------------------------------------------- #
# By hand: control.cli scheduler-handover
# --------------------------------------------------------------------------- #
def _by_hand(client, **flags):
    return handover.run_handover(client=client, container="dbabrain", secret_key="k", asked_by="thanh", **flags)


def test_by_hand_each_flag_is_one_request_to_the_node_reached(capsys):
    sent = []

    def script(text):
        sent.append(json.loads(text[text.rindex("{"):text.rindex("}") + 1].replace("'\"'\"'", "'")))
        return SimpleNamespace(stdout=json.dumps({"success": True, "message": "asked"}), stderr="", exit_code=0)

    client = _Client(script=script)

    assert _by_hand(client, away=True) == 0
    assert _by_hand(client, take=True) == 0
    assert _by_hand(client, to_node="node-c") == 0
    assert _by_hand(client, cancel=True) == 0

    assert sent == [{"asked_by": "thanh", "away": True}, {"asked_by": "thanh", "to": "this"},
                    {"asked_by": "thanh", "to_node": "node-c"}, {"asked_by": "thanh", "cancel": True}]
    assert capsys.readouterr().out.count("asked") == 4


def test_by_hand_a_refusal_is_printed_and_exits_one(capsys):
    client = _Client(script=_answers({"success": False, "error": "node node-b is not reporting to the store"}))

    assert _by_hand(client, away=True) == 1
    assert "node node-b is not reporting" in capsys.readouterr().out


def test_by_hand_exactly_one_ask_is_taken():
    with pytest.raises(handover.HandoverFailed, match="say one of --away"):
        _by_hand(_Client())
    with pytest.raises(handover.HandoverFailed, match="say one of --away"):
        _by_hand(_Client(), away=True, take=True)


def test_by_hand_wait_goes_with_away_only():
    with pytest.raises(handover.HandoverFailed, match="--wait goes with --away"):
        _by_hand(_Client(), take=True, wait=True)


def test_by_hand_on_a_version_without_the_lease_says_so():
    client = _Client(script=lambda _text: SimpleNamespace(
        stdout="", stderr="error: argument command: invalid choice: 'scheduler-handover'", exit_code=2))

    with pytest.raises(handover.HandoverFailed, match="has no scheduler lease"):
        _by_hand(client, away=True)
