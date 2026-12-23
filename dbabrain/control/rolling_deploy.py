"""Upgrade the two nodes of one host one after the other, and stop nothing that runs (2.7.0.20).

The operator, 2026-12-22: *when code is pushed in HA mode, push one container; the other keeps running
normally; when the new-version container is OK it takes the work, and then the remaining container is
deployed; a dbabrain that is running must not be interrupted, and MCP must keep running through the
whole deploy.* Until then the order was two commands and a sentence in the docs (*deploy the node that
stands by first, read it, then the other*), and nothing held a person to it: deployed the other way
round, the lease went to the node still on the old version, and a new container that never came up was
found by whoever read `worker-status` next.

This module is the order, as rules that read the two containers and decide **one step at a time**:

1. **The node that stands by is switched first**, while the holder works on. It is switched only when
   nothing it started under the lease is still in flight.
2. **The new container is held to a list before anything moves** (:func:`not_ready`): it runs the image
   being deployed, says that version itself, is unlocked, reports to the store as a running node of
   that version (its daemon accepted the configuration and the store's schema, or it would not
   report), its console answers the health path as a standby, and the shared command layer answers in
   it - `common.cli self-status`, the command MCP's `read-node` runs. One line not met and the deploy
   stops there: the holder was not asked for anything, and the second container is not touched.
3. **What is in force moves with the lease.** The node switched takes the configuration of the node that
   schedules (``control.node_config``): an entry registered on the holder over MCP or its console is in the
   holder's copy alone. A file changed there after that is found here, and the configuration taken again,
   before the lease is asked for.
4. **Then the lease moves**, by the store's own hand-over, and the new holder is held to its list: the
   health path says `holder`, and every service of the lease holder - the link to dbabrain.dev is one,
   by its `app_commands.json` record - has an open run on it.
5. **The old holder's runs in flight end by themselves.** Its container is not stopped while one is
   open: past the node's own `handover_wait_seconds` the deploy stops and names them.
6. **Only then the second container**, held to the standby's list.

**Every stop is a stop, not a way round**: no retry, no hand-back, no step skipped. The command says
what was not met and what state the two nodes are in, and **run again it goes on from what it reads**
(:func:`next_step`): a node already on the image is not switched twice, a lease already moved is not
moved again. That is also what a deploy cut in the middle is: the next run.

Nothing here reaches a host. `roll` is given the operations (``control.deploy_code`` gives the real
ones, a test gives recorded ones); every wait is the nodes' own ``scheduler_lease`` block, as the
running holder answers it - none is a number in this file.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable, Sequence

from dbabrain.control.scheduler_handover import leased_runs
from dbabrain.lib import web_proxy

STANDBY, HOLDER = "standby", "holder"
#: What a console's health path answers for each: the status and the one word (``lib.web_proxy``).
HEALTH = {STANDBY: (503, web_proxy.STANDBY), HOLDER: (200, web_proxy.HOLDER)}

SWITCH, HAND_OVER, WAIT_FOR_RUNS, DONE, REFUSED = "switch", "hand_over", "wait_for_runs", "done", "refused"


class RollingStopped(SystemExit):
    """The deploy stopped where it was. What it says is the whole of what happened and what is left."""

    def __init__(self, message: str) -> None:
        super().__init__(f"STOPPED: {message}")


@dataclass(frozen=True)
class Facts:
    """One node's container, as it was read on the host a moment ago."""

    node_id: str
    container: str
    running: bool = False
    status: str = ""             # Docker's word for a container that is not running; '' when there is none
    image_id: str = ""           # the image the container was made from
    version: str = ""            # what `dbabrain --version` says inside it
    lock: str = ""               # the daemon's lock state as it wrote it: unlocked, locked, stopped ...
    report: dict[str, Any] | None = None   # its own `scheduler-status`, when it answered
    why: str = ""                # why it did not answer

    @property
    def identity(self) -> str:
        return str((self.report or {}).get("this_node") or "")

    @property
    def holds(self) -> bool:
        return bool((self.report or {}).get("this_node_holds"))

    @property
    def answers(self) -> bool:
        """Running, unlocked and read: a node whose word on the lease can be taken."""
        return self.running and self.lock == "unlocked" and self.report is not None

    @property
    def unread(self) -> bool:
        """Running, and what its daemon does could not be read: not locked for certain, not answering.
        Whether it schedules or has a run in flight is not known - and is not guessed."""
        return self.running and (self.lock == "" or (self.lock == "unlocked" and self.report is None))

    def on(self, image_id: str) -> bool:
        return self.running and bool(image_id) and self.image_id == image_id

    def says(self) -> str:
        if not self.running:
            return f"node {self.node_id} ({self.container}) is not running" + (f" ({self.status})" if self.status else "")
        if self.lock != "unlocked":
            return f"node {self.node_id} runs {self.version or self.image_id[:19]} and its daemon is {self.lock or 'not read'}"
        if self.report is None:
            return f"node {self.node_id} runs {self.version or self.image_id[:19]} and did not answer ({self.why})"
        return (f"node {self.node_id} runs {self.version or self.image_id[:19]} and "
                + ("holds the scheduler lease" if self.holds else "stands by"))


@dataclass(frozen=True)
class Step:
    kind: str
    node_id: str = ""            # the node switched, waited for, or left by the lease
    to_node_id: str = ""         # a hand-over's other end
    why: str = ""


def not_ready(facts: Facts, *, image_id: str, version: str, expect: str,
              health: tuple[int, str] | str | None, commands: str | None) -> list[str]:
    """What *facts* does not meet of a new container's list - empty when it is ready. Pure.

    *expect* is :data:`STANDBY` before the lease moves and :data:`HOLDER` after. *health* is the console's
    answer ``(status, word)``, or the reason there was none; *commands* is ``""`` when the shared command
    layer answered in the container, the reason when it did not, ``None`` when it was not asked.
    Every line names the thing itself, so the deploy's last words are what to look at.
    """
    name = f"node {facts.node_id} ({facts.container})"
    if not facts.running:
        return [f"{name} is not running" + (f": Docker says {facts.status}" if facts.status else "")]
    found: list[str] = []
    if facts.image_id != image_id:
        found.append(f"{name} runs image {facts.image_id or '(not read)'}, not the image being deployed {image_id}")
    if version not in facts.version.split():
        found.append(f"{name} says its version is {facts.version!r}, not {version}")
    if facts.lock != "unlocked":
        found.append(f"{name}'s daemon is {facts.lock or 'in a state that was not read'}, not unlocked: it has "
                     "no passphrase and schedules nothing (control unlock-worker)")
        return found
    if facts.report is None:
        found.append(f"{name} did not answer scheduler-status ({facts.why}): a daemon that refused its "
                     "configuration or the store's schema does not answer")
        return found
    report = facts.report
    here = next((one for one in report.get("nodes") or [] if one.get("node") == facts.identity), None)
    if not facts.identity or here is None or not here.get("live"):
        found.append(f"{name} is not among the nodes reporting to the store: its daemon has not passed its start")
    elif str(here.get("version") or "") != version:
        found.append(f"{name} reports to the store as version {here.get('version')!r}, not {version}")
    if report.get("settings") is None:
        found.append(f"{name} states no scheduler_lease block: its daemon starts nothing")
    if expect == STANDBY and facts.holds:
        found.append(f"{name} holds the scheduler lease already - it was to stand by until it was checked")
    if expect == HOLDER and not facts.holds:
        found.append(f"{name} does not hold the scheduler lease")
    wanted = HEALTH[expect]
    if health is None or isinstance(health, str):
        found.append(f"{name}'s console did not answer the health path ({health or 'not asked'})")
    elif tuple(health) != wanted:
        found.append(f"{name}'s console answers the health path {health[0]} {health[1]!r}, not "
                     f"{wanted[0]} {wanted[1]!r}")
    if commands:
        found.append(f"{name}'s command layer did not answer (common.cli self-status - what an MCP read-node "
                     f"call runs): {commands}")
    if expect == HOLDER:
        if "services" not in report:
            found.append(f"{name} does not say which services of the lease holder it runs (scheduler-status "
                         "has no `services`): whether it took over all the work is not known")
        if report.get("services_error"):
            found.append(f"{name}'s services could not be read from its app_commands.json: "
                         f"{report['services_error']}")
        waiting = [str(one.get("code")) for one in report.get("services") or [] if not one.get("open_here")]
        if waiting:
            found.append(f"{name} holds the lease and has not started {', '.join(sorted(waiting))}: every "
                         "service of the lease holder runs on it before the other container is touched")
    return found


def next_step(first: Facts, second: Facts, image_id: str) -> Step:
    """The one thing to do now, from the two containers as they are. Pure.

    It is asked again after every step, and at the start of every run: so a deploy that was cut, or that
    stopped at a check, goes on from where the two nodes are - never from where a previous run thought
    they were.
    """
    old = [one for one in (first, second) if not one.on(image_id)]
    if not old:
        return Step(DONE, why="both nodes run the image being deployed")
    for one in old:
        if one.unread:
            return Step(REFUSED, why=(
                f"{one.says()}: a running container whose daemon cannot be read is not replaced on a guess of "
                "what runs in it. Read it (worker-status --node); to replace it as it is, stop its container by "
                "hand (docker compose stop) and run this again"))
    if len(old) == 2:
        holders = [one for one in old if one.answers and one.holds]
        if len(holders) != 1:
            return Step(REFUSED, why=(
                f"neither node holds the scheduler lease now ({first.says()}; {second.says()}). A rolling deploy "
                "starts from one node that schedules and one that stands by: read both (worker-status --node) "
                "and run this again when one schedules" if not holders else
                "both nodes say they hold the scheduler lease: read scheduler-status on each before anything "
                "is changed"))
        holder = holders[0]
        standby = second if holder is first else first
        in_flight = leased_runs(standby.report or {}) if standby.answers else []
        if in_flight:
            return Step(WAIT_FOR_RUNS, node_id=standby.node_id, why=_runs(standby, in_flight))
        return Step(SWITCH, node_id=standby.node_id,
                    why=f"{standby.says()}; {holder.says()} and goes on working while this one is replaced")
    last = old[0]
    new = second if last is first else first
    if last.answers and last.holds:
        return Step(HAND_OVER, node_id=last.node_id, to_node_id=new.node_id,
                    why=f"{new.says()} on the image being deployed; {last.says()}")
    if last.answers:
        in_flight = leased_runs(last.report or {})
        if in_flight:
            return Step(WAIT_FOR_RUNS, node_id=last.node_id, why=_runs(last, in_flight))
        if not (new.answers and new.holds):
            # It stands by and nothing is in flight - but nobody schedules: replacing it now would stop the
            # one node that could take the lease the moment the other cannot.
            return Step(REFUSED, why=(f"{last.says()}, and the node on the new image does not hold the "
                                      f"scheduler lease ({new.says()}): it is not replaced while nobody "
                                      "schedules. Read both nodes and run this again"))
    return Step(SWITCH, node_id=last.node_id, why=f"{last.says()}; {new.says()}")


def _runs(facts: Facts, runs: Sequence[dict[str, Any]]) -> str:
    codes = ", ".join(sorted(str(run.get("code")) for run in runs))
    return f"node {facts.node_id} stands by with {len(runs)} run(s) it started under the lease still in flight: {codes}"


def roll(host: Any, nodes: Sequence[Any], *, image_id: str, version: str, say: Callable[[str], None] = print,
         sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> dict[str, Any]:
    """Run the order of the module docstring on the two *nodes*, one step at a time, until both run *image_id*.

    *host* gives the operations: ``read(node) -> Facts``; ``health(node, seconds)`` - the console's
    ``(status, word)`` or why it gave none; ``commands(node)`` - ``""`` or why the command layer did not
    answer; ``switch(node)`` - the node's own switch to the new image with the configuration of the node that
    schedules, started and unlocked; ``changed_since_taken(holder, taker)`` - the holder's configuration files
    written after that;
    ``hand_over(old, new_identity)`` - the store's hand-over, followed until the lease has moved and the
    node left has no run in flight, returning what it still had open. Raises :class:`RollingStopped` where
    a line is not met; whatever raised inside an operation is not caught - a switch that refused has said
    why and changed what it says it changed.
    """
    if len(nodes) != 2:
        raise RollingStopped(f"a rolling deploy is of the two nodes of one host; {len(nodes)} were given")
    by_id = {node.node_id: node for node in nodes}
    done: list[str] = []

    def settings_of(facts_by_id: dict[str, Facts]) -> dict[str, Any]:
        for facts in facts_by_id.values():
            block = (facts.report or {}).get("settings")
            if block:
                return block
        raise RollingStopped("neither node answered its scheduler_lease settings (lease_seconds, renew_seconds): "
                             "the waits of a rolling deploy are the nodes' own, and none was read. "
                             + "; ".join(facts.says() for facts in facts_by_id.values()))

    def held_to_its_list(node: Any, expect: str, settings: dict[str, Any], *, before: str) -> Facts:
        """Read *node* until it meets its list, for one lease at most - the age a node's report may have
        before the store itself counts the node as not reporting."""
        renew, lease = int(settings["renew_seconds"]), int(settings["lease_seconds"])
        started = clock()
        while True:
            facts = host.read(node)
            missing = not_ready(facts, image_id=image_id, version=version, expect=expect,
                                health=host.health(node, renew) if facts.answers else None,
                                commands=host.commands(node) if facts.answers else None)
            if not missing:
                say(f"{facts.says()}: ready as {expect} - image, version, unlocked, reporting, health path"
                    + (", command layer" if expect == STANDBY else ", command layer, services"))
                return facts
            if clock() - started >= lease:
                raise RollingStopped(
                    f"node {node.node_id} did not meet its list as {expect} within {lease} s (one lease): "
                    + "; ".join(missing) + f". {before}")
            sleep(renew)

    # Switch, hand over, wait, switch: four steps at most, and one more reading that says DONE.
    for _turn in range(6):
        facts = {node.node_id: host.read(node) for node in nodes}
        step = next_step(facts[nodes[0].node_id], facts[nodes[1].node_id], image_id)
        if step.kind == DONE:
            settings = settings_of(facts)
            holders = [one for one in facts.values() if one.holds]
            started = clock()
            while not holders and clock() - started < int(settings["lease_seconds"]):
                # Both on the image and nobody schedules: the holder went away during the deploy, and its
                # lease has not ended on the store's clock yet. The node that reports takes it within one
                # lease, by itself - that is waited for, and nothing is done about it from here.
                sleep(int(settings["renew_seconds"]))
                facts = {node.node_id: host.read(node) for node in nodes}
                holders = [one for one in facts.values() if one.holds]
            if len(holders) != 1:
                raise RollingStopped("both nodes run the image being deployed and "
                                     + ("neither holds" if not holders else "both say they hold")
                                     + " the scheduler lease: " + "; ".join(one.says() for one in facts.values()))
            for node in nodes:
                held_to_its_list(node, HOLDER if facts[node.node_id].holds else STANDBY, settings,
                                 before="Both containers run the new image; nothing was stopped by this run.")
            say(f"rolling deploy: both nodes run {version}; node {holders[0].node_id} schedules")
            return {"version": version, "image_id": image_id, "steps": done, "holder": holders[0].node_id}
        if step.kind == REFUSED:
            raise RollingStopped(f"{step.why}. Nothing was changed by this step.")
        settings = settings_of(facts)
        node = by_id[step.node_id]
        say(f"rolling deploy: {step.kind.replace('_', ' ')} - {step.why}")
        if step.kind == WAIT_FOR_RUNS:
            # The node's own daemon gives them handover_wait_seconds; a renewal more, for the reading of it.
            wait, renew = int(settings["handover_wait_seconds"]), int(settings["renew_seconds"])
            started = clock()
            left = leased_runs(facts[node.node_id].report or {})
            while left and clock() - started < wait + renew:
                sleep(renew)
                now = host.read(node)
                # A node that stopped answering has no word on its runs: the next reading decides.
                left = leased_runs(now.report or {}) if now.answers else []
            if left:
                raise RollingStopped(_not_stopped(node, left, settings))
        elif step.kind == SWITCH:
            other = next(one for one in nodes if one.node_id != step.node_id)
            host.switch(node)
            held_to_its_list(node, STANDBY, settings, before=(
                f"Node {other.node_id} was not asked for anything and "
                + ("keeps the scheduler lease" if facts[other.node_id].holds else "is as it was")
                + f"; no other container was touched. Read node {node.node_id} (worker-status --node "
                f"{node.node_id}), put right what is named, and run this again."))
        elif step.kind == HAND_OVER:
            new = by_id[step.to_node_id]
            kept = f"The scheduler lease was not moved: node {node.node_id} keeps it and goes on working."
            ready = held_to_its_list(new, STANDBY, settings, before=kept)
            changed = host.changed_since_taken(node, new)
            if changed:
                say(f"node {node.node_id}'s configuration changed after node {new.node_id} took it "
                    f"({_files(changed)}): it is taken again before the lease moves")
                host.switch(new)
                ready = held_to_its_list(new, STANDBY, settings, before=kept)
                changed = host.changed_since_taken(node, new)
                if changed:
                    raise RollingStopped(
                        f"node {node.node_id}'s configuration is being changed now ({_files(changed)}), and "
                        f"node {new.node_id} would schedule without it. {kept} Run this again when the edits "
                        "are done.")
            result = host.hand_over(node, ready.identity)
            held_to_its_list(new, HOLDER, settings, before=(
                f"The scheduler lease has moved to node {new.node_id}; node {node.node_id} stands by on the "
                f"version it ran, untouched. To give the lease back: scheduler-handover --node {node.node_id} "
                "--take. Nothing was stopped."))
            if result.get("left_open"):
                raise RollingStopped(_not_stopped(node, result["left_open"], settings))
        done.append(f"{step.kind}:{step.node_id}")
    raise RollingStopped("the two nodes did not reach the new image in the steps a rolling deploy has: "
                         + ", ".join(done) + ". Read both nodes (worker-status --node) before running this again.")


def _files(names: Sequence[str]) -> str:
    return ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")


def _not_stopped(node: Any, left: Sequence[dict[str, Any]], settings: dict[str, Any]) -> str:
    codes = ", ".join(sorted(str(run.get("code")) for run in left))
    return (f"{len(left)} run(s) node {node.node_id} started under the lease are still in flight after its "
            f"handover_wait_seconds ({settings.get('handover_wait_seconds')} s): {codes}. Its container is not "
            "stopped while they run - a deploy cuts no run. The node that holds the lease schedules; run this "
            "again when they have ended.")


__all__ = ["DONE", "Facts", "HAND_OVER", "HEALTH", "HOLDER", "REFUSED", "RollingStopped", "STANDBY", "SWITCH",
           "Step", "WAIT_FOR_RUNS", "next_step", "not_ready", "roll"]
