"""Move the scheduler lease off a node before its container is replaced (2.7.0.20).

Until this version a deploy stopped the worker's container and every job in it: on 2026-12-19 a store
step met after the switch left the estate without a backup for 13 minutes, and on every other deploy
the runs in flight were cut and found open afterwards. With two nodes on one store, one holds the
scheduler lease and the other stands by; this module is what a deploy does first on the node it is
about to stop:

* it reads ``db.cli scheduler-status`` **in the running container** - the node's own word on who
  schedules, which is the only place "this node" is known;
* a node that stands by is switched at once: it schedules nothing;
* a node that holds the lease, with one other node reporting, asks that node to take it
  (``db.cli scheduler-handover``, naming it), waits until it has, then waits for this node's runs
  in flight to end - up to the node's own ``handover_wait_seconds``. A run still open then is named, and
  the deploy does not stop the node's container while it runs (the operator, 2026-12-22: a dbabrain
  that is running is not interrupted by a deploy);
* a node that holds the lease with nobody standing by is stopped as before, and that is said.

The same command is ``control.cli scheduler-handover``, for moving the lease by hand.

Everything it knows it reads from the node's answer: the wait is the node's ``scheduler_lease`` block,
never a number here. ``control`` runs ``db.cli`` (the shared layer) and no other app's CLI (rules R42).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from dbabrain.control.worker_unlock import key_stdin, keyed_exec_script, read_state
from dbabrain.lib import common_cli
from dbabrain.lib.errors import KIND_REFUSED as REFUSED

#: What a deploy does about the lease before it stops a node's container - or ``REFUSED``: it cannot be decided
#: here, and nothing may be changed.
SWITCH_AT_ONCE = "switch_at_once"       # nothing is scheduled from this container
STOP_AS_BEFORE = "stop_as_before"       # it schedules, and nobody stands by
HAND_OVER = "hand_over"                 # it schedules, and one other node takes the lease first


class HandoverFailed(SystemExit):
    def __init__(self, message: str) -> None:
        super().__init__(f"ERROR: {message}")


@dataclass(frozen=True)
class Answer:
    """What a ``db.cli`` command in the running container said - or why it said nothing."""

    envelope: dict[str, Any] | None = None
    #: ``no_command`` - the running version has no such command (it is older than the lease);
    #: ``no_answer`` - the command ran and printed no envelope. Empty when ``envelope`` is set.
    why: str = ""
    detail: str = ""


@dataclass(frozen=True)
class Move:
    """What a deploy does about the lease on one node, and the sentence that says why."""

    kind: str
    why: str
    to_node: str = ""
    #: The nodes other than this one that are reporting to the store, as ``scheduler-status`` lists them.
    others: list[dict[str, Any]] = field(default_factory=list)
    report: dict[str, Any] | None = None


def ask_the_node(client: Any, container: str, secret_key: str, command: str, request: dict[str, Any], *,
                 module: str = common_cli.DB_MODULE) -> Answer:
    """Run one command of *module* in *container* - the store's scheduler commands unless it is named - and read its
    envelope.

    The passphrase goes on the script's stdin (``keyed_exec_script``); with the daemon's broker
    listening it is not used at all. The request is one argv token of plain JSON."""
    argv = ["python", "-m", module, command, json.dumps(request, ensure_ascii=True)]
    result = client.run_script(keyed_exec_script(container, argv, header=f"dbabrain: {command}"),
                               stdin=key_stdin(secret_key))
    out, err = result.stdout or "", result.stderr or ""
    if f"invalid choice: '{command}'" in err or "No module named" in err:
        return Answer(why="no_command", detail=err.strip()[-300:])
    start = out.find("{")
    if start >= 0:
        try:
            envelope = json.loads(out[start:])
        except ValueError:
            envelope = None
        if isinstance(envelope, dict) and "success" in envelope:
            return Answer(envelope=envelope)
    return Answer(why="no_answer", detail=(err.strip() or out.strip() or f"exit {result.exit_code}")[-300:])


def _others(report: dict[str, Any]) -> list[dict[str, Any]]:
    here = report.get("this_node") or ""
    return [one for one in report.get("nodes") or [] if one.get("live") and one.get("node") != here]


def decide(answer: Answer) -> Move:
    """What a deploy does first, from the running container's ``scheduler-status``. Pure."""
    if answer.envelope is None:
        if answer.why == "no_command":
            return Move(STOP_AS_BEFORE, "the running version has no scheduler lease: it is stopped for the switch "
                                        "as every deploy before it was - the last one that is")
        return Move(REFUSED, f"the running container did not answer scheduler-status ({answer.detail})")
    envelope = answer.envelope
    if not envelope.get("success"):
        return Move(REFUSED, f"the running container could not read the scheduler lease: {envelope.get('error')}")
    report = envelope.get("data") or {}
    others = _others(report)
    names = ", ".join(f"{one['node']} on {one['host']} ({one['version']})" for one in others)
    if report.get("settings") is None:
        return Move(SWITCH_AT_ONCE, "this node states no scheduler_lease block, so its daemon schedules nothing",
                    others=others, report=report)
    if not report.get("this_node_holds"):
        lease = report.get("lease") or {}
        who = (f"node {lease.get('holder_node')} on {lease.get('holder_host')} schedules" if lease.get("held")
               else "nobody holds the scheduler lease")
        return Move(SWITCH_AT_ONCE, f"this node stands by - {who}: nothing scheduled is stopped by the switch",
                    others=others, report=report)
    if not others:
        return Move(STOP_AS_BEFORE, "this node schedules and no other node is standing by: the schedule stops for "
                                    "the switch, as before", report=report)
    if len(others) > 1:
        return Move(REFUSED, f"this node schedules and {len(others)} other nodes are reporting ({names}): say which "
                             "takes the lease with `scheduler-handover --to-node <identity>`, then deploy",
                    others=others, report=report)
    return Move(HAND_OVER, f"this node schedules; node {names} takes the scheduler lease before the switch",
                to_node=str(others[0]["node"]), others=others, report=report)


def read_move(client: Any, container: str, secret_key: str) -> Move:
    """:func:`decide`, for the container as it runs now. A container that is not there, or whose daemon is
    locked, schedules nothing - said, and switched as before."""
    lock = read_state(client, container)
    if lock.get("configured") is None:
        return Move(SWITCH_AT_ONCE, f"container {container} cannot be asked ({lock.get('error', '')}): nothing "
                                    "runs in it")
    if lock.get("state") in {"locked", "stopped"}:
        return Move(SWITCH_AT_ONCE, f"the daemon in {container} is {lock['state']}: it schedules nothing")
    return decide(ask_the_node(client, container, secret_key, "scheduler-status", {}))


def leased_runs(report: dict[str, Any]) -> list[dict[str, Any]]:
    """This node's open runs that were started under the lease - what a hand-over waits for. A run of a
    command every node runs (lease number 0: the console) is not one; a run that says no number is."""
    here = report.get("this_node") or ""
    return [run for run in report.get("open_runs") or []
            if run.get("node") == here and run.get("lease_number") != 0]


def hand_over(ask: Callable[[str, dict[str, Any]], Answer], move: Move, *, asked_by: str,
              sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
              say: Callable[[str], None] = print) -> dict[str, Any]:
    """Ask the other node to take the lease, wait until it has, then wait for this node's runs to end.

    *ask(command, request)* runs a store command on the node being left. Raises :class:`HandoverFailed`,
    with the ask withdrawn, when the other node does not take the lease within one lease - the node being
    left then still schedules, and nothing has changed. Runs still open after the node's
    ``handover_wait_seconds`` are named in the answer: the caller does not stop the node while they run.
    """
    settings = (move.report or {}).get("settings") or {}
    lease_seconds, renew_seconds = int(settings["lease_seconds"]), int(settings["renew_seconds"])
    wait_seconds = int(settings["handover_wait_seconds"])
    asked = ask("scheduler-handover", {"to_node": move.to_node, "asked_by": asked_by})
    if asked.envelope is None or not asked.envelope.get("success"):
        raise HandoverFailed("the hand-over was not accepted: "
                             + str((asked.envelope or {}).get("error") or asked.detail))
    say(f"hand-over: {asked.envelope.get('message')}")

    started = clock()
    report: dict[str, Any] = {}
    while True:
        sleep(renew_seconds)
        status = ask("scheduler-status", {})
        answered = status.envelope is not None and bool(status.envelope.get("success"))
        report = (status.envelope.get("data") or {}) if answered else {}
        lease = report.get("lease") or {}
        if lease.get("held") and lease.get("holder_node") == move.to_node:
            break
        # One lease is how long the ask stands in the store; a renew more, for the reading of it.
        if clock() - started > lease_seconds + renew_seconds:
            ask("scheduler-handover", {"cancel": True, "asked_by": asked_by})
            raise HandoverFailed(f"node {move.to_node} did not take the scheduler lease within {lease_seconds} s; "
                                 "the ask is withdrawn and this node still schedules. Nothing was stopped. Read "
                                 "that node (worker-status --node <its node_id>) before trying again.")
    say(f"hand-over: node {move.to_node} holds the scheduler lease (number {lease.get('number')}); this node "
        "starts nothing more")

    moved = clock()
    seen = None
    while True:
        left = leased_runs(report)
        if not left:
            break
        if len(left) != seen:
            seen = len(left)
            say(f"hand-over: waiting for {seen} run(s) in flight on this node: "
                + ", ".join(sorted(str(run.get("code")) for run in left))
                + f" (up to {wait_seconds} s from the hand-over)")
        # A renew more than the node's own wait: its daemon stops what is left at the wait, and says so.
        if clock() - moved > wait_seconds + renew_seconds:
            break
        sleep(renew_seconds)
        status = ask("scheduler-status", {})
        if status.envelope and status.envelope.get("success"):
            report = status.envelope.get("data") or {}
    left = leased_runs(report)
    if left:
        # Until 2.7.0.20's rolling deploy these were "stopped with the container". The operator, 2026-12-22:
        # a dbabrain that is running is not interrupted by a deploy - the caller stops there instead.
        say(f"hand-over: {len(left)} run(s) still open after {wait_seconds} s - this node's container is not "
            "stopped while they run: "
            + ", ".join(sorted(str(run.get("code")) for run in left)))
    else:
        say("hand-over: no run of this node is in flight")
    return {"to_node": move.to_node, "lease_number": lease.get("number"),
            "waited_seconds": int(clock() - started), "left_open": left}


def run_handover(*, client: Any, container: str, secret_key: str, to_node: str = "", away: bool = False,
                 take: bool = False, cancel: bool = False, wait: bool = False, asked_by: str = "control") -> int:
    """``control.cli scheduler-handover``: one of the four asks, on the node reached; with *wait*, the
    lease is followed until it has moved and the node left has no run in flight."""
    def ask(command: str, request: dict[str, Any]) -> Answer:
        return ask_the_node(client, container, secret_key, command, request)

    chosen = [bool(to_node), away, take, cancel]
    if sum(chosen) != 1:
        raise HandoverFailed("say one of --away (this node gives the lease to the other one), --take (this node "
                             "takes it), --to-node <identity>, or --cancel.")
    if away and wait:
        move = decide(ask("scheduler-status", {}))
        if move.kind != HAND_OVER:
            raise HandoverFailed(f"nothing to hand over: {move.why}")
        print(f"scheduler: {move.why}")
        hand_over(ask, move, asked_by=asked_by)
        return 0
    if wait:
        raise HandoverFailed("--wait goes with --away: it follows the lease off the node reached, and that node's "
                             "runs to their end.")
    request: dict[str, Any] = {"asked_by": asked_by}
    if cancel:
        request["cancel"] = True
    elif take:
        request["to"] = "this"
    elif away:
        request["away"] = True
    else:
        request["to_node"] = to_node
    answer = ask("scheduler-handover", request)
    if answer.envelope is None:
        raise HandoverFailed("the node's version has no scheduler lease (no scheduler-handover command)"
                             if answer.why == "no_command" else f"the node did not answer: {answer.detail}")
    print(answer.envelope.get("message") or answer.envelope.get("error") or "")
    return 0 if answer.envelope.get("success") else 1


__all__ = ["Answer", "HAND_OVER", "HandoverFailed", "Move", "REFUSED", "STOP_AS_BEFORE", "SWITCH_AT_ONCE",
           "ask_the_node", "decide", "hand_over", "leased_runs", "read_move", "run_handover"]
