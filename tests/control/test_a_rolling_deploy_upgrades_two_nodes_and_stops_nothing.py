"""A rolling deploy upgrades two nodes one after the other - and stops nothing that runs.

The operator, 2026-12-22: *when code is pushed in HA mode, push one container; the other keeps running
normally; when the new-version container is OK it takes the work, and then the remaining container is
deployed; a dbabrain that is running must not be interrupted.* Before `deploy-code --rolling` that
order was two commands and a sentence, and each of these could happen without a word:

- the node that schedules was deployed first, so the lease went to the node still on the old version;
- the new container never came up - wrong image, locked, its daemon refusing the configuration - and
  the lease was handed to it anyway, or the second container was replaced on top of it;
- a container was stopped with a backup it had started still writing;
- a deploy that was cut half way was run again from the top, switching a node twice.

`control.rolling_deploy` is the order as rules. These tests stand **a world of two nodes** in place of
the host - containers, the lease, runs in flight, services, a clock that moves only when the deploy
waits - and let the real `roll` drive it. The world keeps its own count of what a person would have
lost (`cut`: a container stopped while it held the lease or had a run in flight), so "nothing was
interrupted" is read from the world, not from the deploy's own words.

Happens / must not happen / fails:

- it goes well: standby first, checked, the lease moves once, the old holder last;
- the new container does not come up, runs another image, says another version, stays locked, does
  not report, its console or its command layer does not answer: the deploy stops, the holder was
  never asked for anything, the second container is untouched;
- the new holder's services (the link to dbabrain.dev is one) do not start: the old container is not
  replaced, and the sentence says how to give the lease back;
- the old holder dies during the deploy; the command is cut at every step and run again; a run is
  still in flight past `handover_wait_seconds`.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dbabrain.control import deploy_code, rolling_deploy, scheduler_handover
from dbabrain.control.rolling_deploy import DONE, HAND_OVER, HOLDER, REFUSED, STANDBY, SWITCH, WAIT_FOR_RUNS, Facts

OLD, NEW = "sha256:" + "a" * 64, "sha256:" + "b" * 64
OLD_VERSION, VERSION = "2.6.9", "2.7.0"
SETTINGS = {"lease_seconds": 60, "renew_seconds": 10, "handover_wait_seconds": 1800}
SERVICES = ("APP-MCP-CONNECT", "APP-OWN-LISTENER")
NODES = (SimpleNamespace(node_id="worker-a", container="dbabrain", remote_dir="/opt/dbabrain",
                         web_address="172.30.240.11:8080"),
         SimpleNamespace(node_id="worker-b", container="dbabrain_b", remote_dir="/opt/dbabrain_b",
                         web_address="172.30.240.12:8080"))


class _Cut(Exception):
    """The deploy command was cut here (a closed terminal, a dropped SSH session)."""


class World:
    """Two nodes of one host, as a rolling deploy reads and changes them.

    Time moves only when the deploy sleeps. `cut` is what a person would have lost; `calls` is every
    operation that changed something, in order.
    """

    def __init__(self, *, holder="worker-a"):
        self.now = 0.0
        self.state = {node.node_id: {"running": True, "image": OLD, "version": OLD_VERSION, "lock": "unlocked",
                                     "reports": True, "health": None, "commands": ""} for node in NODES}
        self.holder: str | None = holder
        self.holder_down_since: float | None = None
        self.runs: dict[str, list[tuple[str, float]]] = {node.node_id: [] for node in NODES}   # (code, ends at)
        self.services_on: str | None = holder
        self.services_start_after = 0.0
        self.lease_moved_at: float | None = None
        self.takes_the_lease = True
        self.after_switch: dict[str, dict] = {}     # node -> what its new container is like instead
        self.cut_at: list[str] = []                 # operations at which the command is cut, once each
        self.dies_at_hand_over: str | None = None   # the node whose container dies when it is asked
        self.edits: list[list[str]] = []            # what each reading finds the holder changed since it was taken
        self.config_of = {node.node_id: 0 for node in NODES}    # the configuration each node runs, by its edit
        self.calls: list[str] = []
        self.cut: list[str] = []
        self.said: list[str] = []

    # -- the clock ------------------------------------------------------- #
    def sleep(self, seconds):
        self.now += seconds
        if self.holder is None and self.holder_down_since is not None \
                and self.now - self.holder_down_since >= SETTINGS["lease_seconds"]:
            taker = next((n for n, s in self.state.items() if s["running"] and s["lock"] == "unlocked"), None)
            if taker:   # the lease ended on the store's clock: the node that reports takes it, by itself
                self.holder, self.services_on, self.lease_moved_at = taker, taker, self.now

    def clock(self):
        return self.now

    def _open_runs(self, node_id):
        return [code for code, ends in self.runs[node_id] if ends > self.now]

    def _maybe_cut(self, where):
        if where in self.cut_at:
            self.cut_at.remove(where)
            raise _Cut(where)

    # -- what `roll` asks for -------------------------------------------- #
    def read(self, node) -> Facts:
        state = self.state[node.node_id]
        if not state["running"]:
            return Facts(node.node_id, node.container, status="exited")
        base = dict(running=True, image_id=state["image"], version=f"dbabrain {state['version']}", lock=state["lock"])
        if state["lock"] != "unlocked":
            return Facts(node.node_id, node.container, **base)
        if not state["reports"]:
            return Facts(node.node_id, node.container, **base, why="StoreTableNotAsBuilt: job_runs")
        holds = self.holder == node.node_id
        services_open = (self.services_on == node.node_id and holds and
                         (self.lease_moved_at is None or self.now - self.lease_moved_at >= self.services_start_after))
        report = {
            "this_node": f"id-{node.node_id}", "this_node_holds": holds, "settings": SETTINGS,
            "lease": {"held": self.holder is not None, "holder_node": f"id-{self.holder}"},
            "nodes": [{"node": f"id-{n}", "host": n, "version": s["version"], "live": s["running"] and s["reports"]
                       and s["lock"] == "unlocked", "holds_lease": self.holder == n}
                      for n, s in self.state.items()],
            "open_runs": [{"node": f"id-{n}", "code": code, "lease_number": 4}
                          for n in self.state for code in self._open_runs(n)],
            "services": [{"code": code, "open_here": services_open} for code in SERVICES], "services_error": "",
        }
        return Facts(node.node_id, node.container, **base, report=report)

    def health(self, node, seconds):
        assert seconds == SETTINGS["renew_seconds"], "the ask is bounded by the nodes' own renewal"
        stated = self.state[node.node_id]["health"]
        if stated is not None:
            return stated
        return (200, "holder") if self.holder == node.node_id else (503, "standby")

    def commands(self, node):
        return self.state[node.node_id]["commands"]

    def switch(self, node):
        self._maybe_cut(f"before switch:{node.node_id}")
        state = self.state[node.node_id]
        if state["running"] and self.holder == node.node_id:
            self.cut.append(f"{node.node_id} was stopped while it held the lease")
        if state["running"] and self._open_runs(node.node_id):
            self.cut.append(f"{node.node_id} was stopped with {self._open_runs(node.node_id)} in flight")
        self.calls.append(f"switch:{node.node_id}")
        if self.holder and self.holder != node.node_id:
            self.config_of[node.node_id] = self.config_of[self.holder]
        state.update(running=True, image=NEW, version=VERSION, lock="unlocked", reports=True, health=None, commands="")
        state.update(self.after_switch.get(node.node_id, {}))
        self._maybe_cut(f"after switch:{node.node_id}")

    def changed_since_taken(self, holder, taker):
        assert self.holder == holder.node_id and self.state[taker.node_id]["image"] == NEW
        found = self.edits.pop(0) if self.edits else []
        self.config_of[holder.node_id] += len(found)
        return found

    def hand_over(self, old, new_identity):
        if self.dies_at_hand_over == old.node_id:
            self.state[old.node_id]["running"] = False
            self.holder, self.services_on, self.holder_down_since = None, None, self.now
            raise rolling_deploy.RollingStopped(f"node {old.node_id} was to hand the scheduler lease over, and "
                                                "as it is read now: its container cannot be asked")
        assert self.holder == old.node_id, "only the holder is asked to hand over"
        if not self.takes_the_lease:
            self.sleep(SETTINGS["lease_seconds"] + SETTINGS["renew_seconds"])
            raise scheduler_handover.HandoverFailed("the node did not take the scheduler lease within 60 s; the "
                                                    "ask is withdrawn and this node still schedules")
        new = new_identity.removeprefix("id-")
        self.calls.append(f"hand_over:{old.node_id}->{new}")
        self.sleep(SETTINGS["renew_seconds"])
        self.holder, self.services_on, self.lease_moved_at = new, new, self.now
        self._maybe_cut("after the lease moved")
        moved = self.now
        while self._open_runs(old.node_id) and self.now - moved <= SETTINGS["handover_wait_seconds"] + 10:
            self.sleep(SETTINGS["renew_seconds"])
        return {"left_open": [{"code": code} for code in self._open_runs(old.node_id)]}

    def roll(self):
        return rolling_deploy.roll(self, NODES, image_id=NEW, version=VERSION, say=self.said.append,
                                   sleep=self.sleep, clock=self.clock)

    def images(self):
        return {n: ("new" if s["image"] == NEW else "old") for n, s in self.state.items()}


# --------------------------------------------------------------------------- #
# it goes well
# --------------------------------------------------------------------------- #
def test_the_standby_is_switched_first_then_the_lease_moves_then_the_old_holder():
    world = World(holder="worker-a")

    result = world.roll()

    assert world.calls == ["switch:worker-b", "hand_over:worker-a->worker-b", "switch:worker-a"]
    assert world.images() == {"worker-a": "new", "worker-b": "new"}
    assert world.holder == "worker-b" and result["holder"] == "worker-b"
    assert world.cut == [], "no container was stopped while it scheduled or had a run in flight"


def test_an_edit_made_on_the_holder_meanwhile_is_taken_again_before_the_lease_moves():
    """An entry registered over MCP while the standby was being replaced is in the holder's copy alone: with
    the lease it would have gone out of force without a word (2026-12-22)."""
    world = World()
    world.edits = [["data/restore_config.json.age"]]

    world.roll()

    assert world.calls == ["switch:worker-b", "switch:worker-b", "hand_over:worker-a->worker-b", "switch:worker-a"]
    assert world.config_of == {"worker-a": 1, "worker-b": 1} and world.cut == []
    assert any("data/restore_config.json.age" in line and "taken again" in line for line in world.said)


def test_a_configuration_still_being_edited_keeps_the_lease_where_it_is():
    world = World()
    world.edits = [["data/a.json"], ["data/a.json", "data/b.json"]]

    with pytest.raises(rolling_deploy.RollingStopped, match="is being changed now .data/a.json, data/b.json."):
        world.roll()

    assert world.holder == "worker-a" and world.cut == []
    assert world.calls == ["switch:worker-b", "switch:worker-b"], "nothing was handed over"


def test_whichever_node_holds_the_lease_the_other_one_goes_first():
    world = World(holder="worker-b")

    world.roll()

    assert world.calls == ["switch:worker-a", "hand_over:worker-b->worker-a", "switch:worker-b"] and world.cut == []


def test_the_old_holders_runs_in_flight_end_by_themselves_before_its_container_is_replaced():
    world = World()
    world.runs["worker-a"] = [("APP-BACKUP-RESTORE", 600.0)]

    world.roll()

    switched_a_at = world.calls.index("switch:worker-a")
    assert world.calls[:switched_a_at] == ["switch:worker-b", "hand_over:worker-a->worker-b"]
    assert world.now >= 600 and world.cut == [], "the deploy waited for the backup; it was not stopped under it"


def test_every_wait_is_the_nodes_own_number_and_a_reading_per_renewal():
    """Nothing in the deploy is a number of its own: a new container is given one lease to meet its list,
    and is read once per renewal - never in a tight loop on a host that is already busy."""
    world = World()
    world.after_switch["worker-b"] = {"reports": False}
    reads = []
    real_read = world.read
    world.read = lambda node: (reads.append((node.node_id, world.now)), real_read(node))[1]

    with pytest.raises(rolling_deploy.RollingStopped):
        world.roll()

    after = [at for node, at in reads if node == "worker-b"][1:]    # the readings after its switch
    assert after == [0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0], "one lease, a reading per renewal"


def test_the_second_container_is_held_to_the_standbys_list_too():
    world = World()
    world.after_switch["worker-a"] = {"lock": "locked"}

    with pytest.raises(rolling_deploy.RollingStopped) as stopped:
        world.roll()

    said = str(stopped.value)
    assert "node worker-a (dbabrain)'s daemon is locked, not unlocked" in said
    assert "Node worker-b was not asked for anything and keeps the scheduler lease" in said
    assert world.holder == "worker-b" and world.cut == []


def test_two_nodes_found_on_the_image_are_still_held_to_their_lists():
    """A run that finds nothing to switch is the last word on the deploy: it does not say "done" over a
    container that is locked."""
    world = World()
    for state in world.state.values():
        state.update(image=NEW, version=VERSION)
    world.state["worker-b"]["commands"] = "Traceback: ImportError"

    with pytest.raises(rolling_deploy.RollingStopped, match="command layer did not answer"):
        world.roll()

    assert world.calls == []


def test_both_nodes_already_on_the_image_is_nothing_to_do_and_nothing_is_touched():
    world = World()
    for state in world.state.values():
        state.update(image=NEW, version=VERSION)

    world.roll()

    assert world.calls == [] and world.cut == []


# --------------------------------------------------------------------------- #
# the new container is not OK: the holder keeps the lease, the second container is not touched
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("like, names", [
    ({"running": False}, "is not running"),
    ({"image": OLD}, "not the image being deployed"),
    ({"version": "2.6.9"}, "says its version is 'dbabrain 2.6.9', not 2.7.0"),
    ({"lock": "locked"}, "daemon is locked, not unlocked"),
    ({"reports": False}, "did not answer scheduler-status"),
    ({"health": "connection refused"}, "console did not answer the health path (connection refused)"),
    ({"health": (503, "unknown")}, "answers the health path 503 'unknown', not 503 'standby'"),
    ({"health": (200, "holder")}, "answers the health path 200 'holder', not 503 'standby'"),
    ({"commands": "ModuleNotFoundError: No module named 'pg8000'"}, "command layer did not answer"),
])
def test_a_new_container_that_is_not_ok_stops_the_deploy_before_the_lease_moves(like, names):
    world = World(holder="worker-a")
    world.after_switch["worker-b"] = like

    with pytest.raises(rolling_deploy.RollingStopped) as stopped:
        world.roll()

    said = str(stopped.value)
    assert names in said and "worker-b" in said
    assert "Node worker-a was not asked for anything and keeps the scheduler lease" in said
    assert world.calls == ["switch:worker-b"], "no hand-over was asked, and the second container was not touched"
    assert world.holder == "worker-a" and world.state["worker-a"]["image"] == OLD and world.cut == []


def test_a_new_container_gets_one_lease_to_come_up_and_is_not_failed_for_a_slow_start():
    """Unlocked, a daemon needs a few passes to report and start its console. A list read once, at
    once, would fail every deploy; read for ever, a container that never comes up would hang it."""
    world = World()
    world.after_switch["worker-b"] = {"reports": False}
    real_sleep = world.sleep

    def comes_up_after_thirty_seconds(seconds):
        real_sleep(seconds)
        if world.now >= 30:
            world.state["worker-b"]["reports"] = True

    world.sleep = comes_up_after_thirty_seconds

    world.roll()

    assert world.images() == {"worker-a": "new", "worker-b": "new"} and world.cut == []


def test_the_new_container_is_read_again_just_before_the_lease_moves():
    """Minutes pass between a container's switch and the hand-over in a run that was cut and started
    again: what it was then is not what it is asked to carry now."""
    world = World()
    world.state["worker-b"].update(image=NEW, version=VERSION, lock="locked")   # switched by an earlier run

    with pytest.raises(rolling_deploy.RollingStopped) as stopped:
        world.roll()

    assert "The scheduler lease was not moved: node worker-a keeps it" in str(stopped.value)
    assert world.calls == [] and world.holder == "worker-a"


def test_a_node_that_does_not_take_the_lease_leaves_the_holder_scheduling():
    world = World()
    world.takes_the_lease = False

    with pytest.raises(scheduler_handover.HandoverFailed, match="this node still schedules"):
        world.roll()

    assert world.calls == ["switch:worker-b"] and world.holder == "worker-a" and world.cut == []


# --------------------------------------------------------------------------- #
# after the lease moved
# --------------------------------------------------------------------------- #
def test_the_old_container_is_not_replaced_until_the_new_holder_runs_every_service():
    """The link to dbabrain.dev runs on the lease holder alone, and so does any service an estate added
    with that placement. Replacing the old container while the new holder has not started them takes
    away the one node that could be handed the lease back."""
    world = World()
    world.services_start_after = 10_000     # they never start

    with pytest.raises(rolling_deploy.RollingStopped) as stopped:
        world.roll()

    said = str(stopped.value)
    assert "has not started APP-MCP-CONNECT, APP-OWN-LISTENER" in said
    assert "scheduler-handover --node worker-a --take" in said, "the way back is said, not taken"
    assert world.calls == ["switch:worker-b", "hand_over:worker-a->worker-b"]
    assert world.state["worker-a"]["image"] == OLD and world.cut == []


def test_services_that_start_a_few_passes_later_are_waited_for():
    world = World()
    world.services_start_after = 30

    world.roll()

    assert world.calls[-1] == "switch:worker-a" and world.cut == []


def test_a_run_in_flight_past_handover_wait_seconds_is_not_cut_by_the_deploy():
    """A backup that outlasts the node's own wait. Until 2026-12-22 the deploy stopped the container
    under it. Now it stops itself: the new version schedules, the old container stays, and the run is
    named."""
    world = World()
    world.runs["worker-a"] = [("APP-BACKUP-RESTORE", 10**9)]

    with pytest.raises(rolling_deploy.RollingStopped) as stopped:
        world.roll()

    said = str(stopped.value)
    assert "APP-BACKUP-RESTORE" in said and "handover_wait_seconds (1800 s)" in said
    assert "Its container is not stopped while they run" in said
    assert world.now < 2 * SETTINGS["handover_wait_seconds"], "said after the node's own wait - not waited for twice"
    assert world.calls == ["switch:worker-b", "hand_over:worker-a->worker-b"]
    assert world.state["worker-a"]["image"] == OLD and world.cut == [] and world.holder == "worker-b"


def test_run_again_while_that_run_is_still_in_flight_it_waits_and_stops_again():
    world = World()
    world.runs["worker-a"] = [("APP-BACKUP-RESTORE", 10**9)]
    with pytest.raises(rolling_deploy.RollingStopped):
        world.roll()
    world.calls.clear()

    with pytest.raises(rolling_deploy.RollingStopped, match="APP-BACKUP-RESTORE"):
        world.roll()

    assert world.calls == [] and world.cut == []


def test_run_again_when_the_run_has_ended_it_finishes_with_the_second_container():
    world = World()
    world.runs["worker-a"] = [("APP-BACKUP-RESTORE", 5000.0)]
    with pytest.raises(rolling_deploy.RollingStopped):
        world.roll()
    world.now = 6000.0
    world.calls.clear()

    world.roll()

    assert world.calls == ["switch:worker-a"], "the lease is not moved again; the first container is not switched again"
    assert world.cut == []


# --------------------------------------------------------------------------- #
# the old holder dies; the command is cut
# --------------------------------------------------------------------------- #
def test_the_old_holder_dying_during_the_deploy_stops_it_and_run_again_it_ends():
    """Its container is gone when it is asked to hand over. The deploy forces nothing: the node on the
    new image takes the lease by itself when the old one ends on the store's clock. Run again, the dead
    container - nothing runs in it - is replaced."""
    world = World()
    world.dies_at_hand_over = "worker-a"

    with pytest.raises(rolling_deploy.RollingStopped, match="cannot be asked"):
        world.roll()
    assert world.calls == ["switch:worker-b"] and world.cut == []

    world.sleep(70)     # one lease later
    assert world.holder == "worker-b"
    world.roll()

    assert world.calls == ["switch:worker-b", "switch:worker-a"] and world.cut == []
    assert world.images() == {"worker-a": "new", "worker-b": "new"}


def test_run_again_before_the_lease_was_taken_the_dead_container_is_replaced_and_the_lease_waited_for():
    """The same death, and an impatient second run inside the lease: the node on the new image stands
    by and nobody schedules yet. The dead container may be replaced - nothing runs in it - and the deploy
    then waits, one lease at most, for the store to give the lease to a node. It takes it from nobody."""
    world = World()
    world.dies_at_hand_over = "worker-a"
    with pytest.raises(rolling_deploy.RollingStopped):
        world.roll()
    world.sleep(5)

    result = world.roll()

    assert world.calls == ["switch:worker-b", "switch:worker-a"], "the dead container was replaced: nothing ran in it"
    assert result["holder"] in {"worker-a", "worker-b"} and world.now >= 60 and world.cut == []


def test_two_new_containers_and_no_holder_after_a_whole_lease_is_said_not_passed_over():
    world = World(holder=None)
    for state in world.state.values():
        state.update(image=NEW, version=VERSION)

    with pytest.raises(rolling_deploy.RollingStopped, match="neither holds the scheduler lease"):
        world.roll()

    assert world.calls == [] and world.now >= 60


@pytest.mark.parametrize("where", ["before switch:worker-b", "after switch:worker-b", "after the lease moved",
                                   "before switch:worker-a", "after switch:worker-a"])
def test_a_deploy_cut_anywhere_and_run_again_does_each_thing_once(where):
    world = World()
    world.cut_at = [where]

    with pytest.raises(_Cut):
        world.roll()
    world.roll()

    assert sorted(world.calls) == sorted(["switch:worker-b", "hand_over:worker-a->worker-b", "switch:worker-a"])
    assert world.images() == {"worker-a": "new", "worker-b": "new"} and world.holder == "worker-b"
    assert world.cut == []


# --------------------------------------------------------------------------- #
# the one next step, read from the two containers
# --------------------------------------------------------------------------- #
def _facts(node_id, *, image=OLD, holds=False, running=True, lock="unlocked", runs=(), answers=True):
    if not running:
        return Facts(node_id, node_id, status="exited")
    report = {"this_node": f"id-{node_id}", "this_node_holds": holds, "settings": SETTINGS,
              "open_runs": [{"node": f"id-{node_id}", "code": code, "lease_number": 3} for code in runs]}
    return Facts(node_id, node_id, running=True, image_id=image, version="dbabrain x", lock=lock,
                 report=report if answers and lock == "unlocked" else None)


@pytest.mark.parametrize("first, second, kind, node", [
    (_facts("a", holds=True), _facts("b"), SWITCH, "b"),
    (_facts("a"), _facts("b", holds=True), SWITCH, "a"),
    (_facts("a", holds=True), _facts("b", running=False), SWITCH, "b"),
    (_facts("a", holds=True), _facts("b", lock="locked"), SWITCH, "b"),
    (_facts("a", holds=True), _facts("b", runs=("APP-METRICS",)), WAIT_FOR_RUNS, "b"),
    (_facts("a", holds=True), _facts("b", image=NEW), HAND_OVER, "a"),
    (_facts("a", runs=("APP-BACKUP-RESTORE",)), _facts("b", image=NEW, holds=True), WAIT_FOR_RUNS, "a"),
    (_facts("a"), _facts("b", image=NEW, holds=True), SWITCH, "a"),
    (_facts("a", running=False), _facts("b", image=NEW), SWITCH, "a"),
    (_facts("a", image=NEW, holds=True), _facts("b", image=NEW), DONE, ""),
    (_facts("a"), _facts("b"), REFUSED, ""),
    (_facts("a", running=False), _facts("b", running=False), REFUSED, ""),
    (_facts("a", holds=True), _facts("b", holds=True), REFUSED, ""),
    (_facts("a"), _facts("b", image=NEW), REFUSED, ""),
    # Running, unlocked, and its daemon did not answer: what it runs is not known, so it is not replaced.
    (_facts("a", holds=True), _facts("b", answers=False), REFUSED, ""),
    (_facts("a", answers=False), _facts("b", image=NEW, holds=True), REFUSED, ""),
    (_facts("a", lock=""), _facts("b", image=NEW, holds=True), REFUSED, ""),
])
def test_the_next_step_is_read_from_the_two_containers_as_they_are(first, second, kind, node):
    step = rolling_deploy.next_step(first, second, NEW)

    assert (step.kind, step.node_id) == (kind, node), step.why


def test_a_node_that_holds_the_lease_is_never_the_one_switched():
    """Over every pair of states the table above can make: a step that switches a node never names one
    that answers and holds the lease, nor one with a run in flight."""
    shapes = [dict(holds=h, image=i, running=r, lock=k, runs=u, answers=w)
              for h in (True, False) for i in (OLD, NEW) for r in (True, False)
              for k in ("unlocked", "locked", "") for u in ((), ("APP-BACKUP-RESTORE",)) for w in (True, False)]
    switched_some = 0
    for one in shapes:
        for other in shapes:
            first, second = _facts("a", **one), _facts("b", **other)
            step = rolling_deploy.next_step(first, second, NEW)
            if step.kind != SWITCH:
                continue
            switched_some += 1
            switched = first if step.node_id == "a" else second
            assert not switched.on(NEW), "a node on the image is not switched twice"
            assert not (switched.answers and switched.holds), (one, other)
            assert not (switched.answers and switched.report["open_runs"]), (one, other)
            assert not switched.unread, "a running container that could not be read is not replaced on a guess"
    assert switched_some > 100, "the sweep did reach steps that switch"


# --------------------------------------------------------------------------- #
# the list a new container is held to
# --------------------------------------------------------------------------- #
def _ready(world, node, **over):
    facts = world.read(node)
    given = dict(image_id=NEW, version=VERSION, expect=STANDBY, health=world.health(node, 10), commands="")
    given.update(over)
    return rolling_deploy.not_ready(facts, **given)


def test_a_container_that_meets_every_line_is_ready_and_one_that_was_not_asked_is_not():
    world = World()
    world.switch(NODES[1])

    assert _ready(world, NODES[1]) == []
    assert "console did not answer the health path (not asked)" in _ready(world, NODES[1], health=None)[0]


def test_a_version_is_read_as_a_word_not_as_a_part_of_one():
    """`2.7.0` must not pass for a container that says `2.7.0.1`, nor for `12.7.0`."""
    world = World()
    world.switch(NODES[1])
    world.state["worker-b"]["version"] = "2.7.0.1"

    assert any("says its version" in line for line in _ready(world, NODES[1]))


def test_a_node_the_store_lists_under_another_version_is_not_ready():
    """The container says the new version and the store still lists the node under the old one: the
    daemon that reports is not the one that was started - or has not reported since."""
    world = World()
    world.switch(NODES[1])
    facts = world.read(NODES[1])
    for one in facts.report["nodes"]:
        if one["node"] == "id-worker-b":
            one["version"] = OLD_VERSION

    lines = rolling_deploy.not_ready(facts, image_id=NEW, version=VERSION, expect=STANDBY, health=(503, "standby"),
                                     commands="")

    assert lines == ["node worker-b (dbabrain_b) reports to the store as version '2.6.9', not 2.7.0"]


def test_a_node_the_store_does_not_count_as_reporting_is_not_ready():
    world = World()
    world.switch(NODES[1])
    facts = world.read(NODES[1])
    next(one for one in facts.report["nodes"] if one["node"] == "id-worker-b")["live"] = False

    lines = rolling_deploy.not_ready(facts, image_id=NEW, version=VERSION, expect=STANDBY, health=(503, "standby"),
                                     commands="")

    assert lines == ["node worker-b (dbabrain_b) is not among the nodes reporting to the store: its daemon has not "
                     "passed its start"]


def test_the_lease_is_where_the_step_says_it_is_or_the_node_is_not_ready():
    """Asked as a standby it must not hold the lease already; asked as the holder it must - whatever
    its console says."""
    world = World(holder="worker-b")
    world.state["worker-b"].update(image=NEW, version=VERSION)
    holding = world.read(NODES[1])
    world.holder = "worker-a"
    standing_by = world.read(NODES[1])
    given = dict(image_id=NEW, version=VERSION, commands="")

    assert rolling_deploy.not_ready(holding, expect=STANDBY, health=(503, "standby"), **given) == [
        "node worker-b (dbabrain_b) holds the scheduler lease already - it was to stand by until it was checked"]
    assert rolling_deploy.not_ready(standing_by, expect=HOLDER, health=(200, "holder"), **given)[0] == \
        "node worker-b (dbabrain_b) does not hold the scheduler lease"


def test_a_holder_that_does_not_say_its_services_is_not_taken_to_run_them_all():
    world = World(holder="worker-b")
    world.state["worker-b"].update(image=NEW, version=VERSION)
    facts = world.read(NODES[1])
    del facts.report["services"]

    lines = rolling_deploy.not_ready(facts, image_id=NEW, version=VERSION, expect=HOLDER, health=(200, "holder"),
                                     commands="")

    assert len(lines) == 1 and "does not say which services of the lease holder it runs" in lines[0]


def test_a_holder_whose_services_cannot_be_read_is_not_ready():
    world = World(holder="worker-b")
    world.state["worker-b"].update(image=NEW, version=VERSION)
    facts = world.read(NODES[1])
    facts.report.update(services=[], services_error="InvalidConfig: app_commands.json")

    lines = rolling_deploy.not_ready(facts, image_id=NEW, version=VERSION, expect=HOLDER, health=(200, "holder"),
                                     commands="")

    assert lines == ["node worker-b (dbabrain_b)'s services could not be read from its app_commands.json: "
                     "InvalidConfig: app_commands.json"]


# --------------------------------------------------------------------------- #
# the operations on the host
# --------------------------------------------------------------------------- #
class _Result(SimpleNamespace):
    @property
    def ok(self):
        return self.exit_code == 0


def _host(monkeypatch, *, inspect="running " + NEW, version="dbabrain 2.7.0", lock=None, status=None, health="503 standby"):
    asked = []

    def capture(_client, command):
        asked.append(command)
        if command.startswith("docker inspect"):
            return (0, inspect, "") if inspect else (1, "", "No such object")
        if command.endswith("dbabrain --version"):
            return 0, version + "\n", ""
        if "python -c" in command:
            # As Python says it: the traceback, and the reason on its last line (the first real run, 2026-12-22,
            # stopped with the traceback's carets in its sentence).
            return (0, health, "") if health else (1, "", "Traceback (most recent call last):\n    raise URLError(err)\n"
                                                         "    ^^^^^^^^^^^^^^^^^^^\nURLError: connection refused\n")
        raise AssertionError(command)

    monkeypatch.setattr(deploy_code, "ssh_capture", capture)
    monkeypatch.setattr(deploy_code, "read_state", lambda _c, _container: lock or {"configured": True, "state": "unlocked"})
    envelope = status if status is not None else {"success": True, "data": {"this_node": "id-b", "this_node_holds": False}}
    monkeypatch.setattr(scheduler_handover, "ask_the_node",
                        lambda *_a, **_k: scheduler_handover.Answer(envelope=envelope) if envelope
                        else scheduler_handover.Answer(why="no_answer", detail="exit 1"))
    clients = {node.node_id: object() for node in NODES}
    return deploy_code._RollingHost(clients, NODES, secret_key="k3y", image="dbabrain:2.7.0", version=VERSION), asked


def test_a_container_is_read_from_docker_itself_its_own_words_and_its_lock(monkeypatch):
    host, asked = _host(monkeypatch)

    facts = host.read(NODES[1])

    assert (facts.running, facts.image_id, facts.version, facts.lock) == (True, NEW, "dbabrain 2.7.0", "unlocked")
    assert facts.identity == "id-b" and facts.answers and not facts.holds
    assert asked == ["docker inspect -f '{{.State.Status}} {{.Image}}' dbabrain_b", "docker exec dbabrain_b dbabrain --version"]


@pytest.mark.parametrize("given, running, lock, answers", [
    (dict(inspect=""), False, "", False),
    (dict(inspect="exited " + NEW), False, "", False),
    (dict(lock={"configured": True, "state": "locked"}), True, "locked", False),
    (dict(lock={"configured": None, "error": "no such container"}), True, "", False),
    (dict(lock={"configured": False}), True, "unlocked", True),
    (dict(status={"success": False, "error": "StoreTableNotAsBuilt"}), True, "unlocked", False),
])
def test_a_container_that_cannot_be_asked_is_read_as_what_it_is(monkeypatch, given, running, lock, answers):
    host, _asked = _host(monkeypatch, **given)

    facts = host.read(NODES[1])

    assert (facts.running, facts.lock, facts.answers) == (running, lock, answers)


def test_the_health_path_is_asked_inside_the_container_at_the_nodes_own_address(monkeypatch):
    host, asked = _host(monkeypatch, health="200 holder")

    assert host.health(NODES[1], 10) == (200, "holder")
    assert asked[0].startswith("docker exec dbabrain_b python -c ") and asked[0].endswith(" 172.30.240.12:8080 /health 10")


def test_a_console_that_does_not_answer_is_a_reason_not_a_status(monkeypatch):
    host, _asked = _host(monkeypatch, health="")

    assert host.health(NODES[1], 10) == "URLError: connection refused"


@pytest.mark.parametrize("move, why", [
    (scheduler_handover.Move(scheduler_handover.HAND_OVER, "this node schedules; node id-a takes the lease",
                             to_node="id-a", others=[{"node": "id-a", "host": "a", "version": VERSION}],
                             report={"settings": SETTINGS}), "this node schedules"),
    (scheduler_handover.Move(scheduler_handover.STOP_AS_BEFORE, "this node schedules and no other node is standing by",
                             report={"settings": SETTINGS}), "no other node is standing by"),
    (scheduler_handover.Move(scheduler_handover.SWITCH_AT_ONCE, "this node stands by", report={
        "this_node": "id-b", "open_runs": [{"node": "id-b", "code": "APP-BACKUP-RESTORE", "lease_number": 2}]}),
     "1 run(s) it started under the lease are in flight"),
    (scheduler_handover.Move(scheduler_handover.REFUSED, "the running container did not answer scheduler-status"),
     "did not answer"),
])
def test_a_container_about_to_be_stopped_is_read_once_more_and_left_if_it_works(monkeypatch, move, why):
    """The image took minutes to load. The standby that was decided on may hold the lease by now - the
    holder died meanwhile - or have been handed work. The stop is refused on what is read last."""
    host, _asked = _host(monkeypatch)
    ran = []
    monkeypatch.setattr(scheduler_handover, "read_move", lambda *_a, **_k: move)
    monkeypatch.setattr(deploy_code, "ssh_run", lambda _client, command, **_k: ran.append(command))
    monkeypatch.setattr(deploy_code, "_remote_script", lambda *_a, **_k: pytest.fail("no check runs after a refusal"))

    with pytest.raises(rolling_deploy.RollingStopped) as stopped:
        host._still_free_to_stop(object(), container="dbabrain_b", secret_key="k", remote_dir="/opt/dbabrain_b",
                                 service="dbabrain", sealed=False, version=VERSION,
                                 before_compose="runtime/pre/docker-compose.yml.before")

    assert why in str(stopped.value) and "nothing was stopped" in str(stopped.value)
    assert ran == ["cd /opt/dbabrain_b && cp -p runtime/pre/docker-compose.yml.before docker-compose.yml"]


def test_a_standby_about_to_be_stopped_has_its_configuration_and_the_store_checked_first(monkeypatch):
    """With the other node running on the store, the new image's `upgrade-config` plan and the store's
    steps are read before the stop - a version that takes store steps is not rolled (exit 4)."""
    host, _asked = _host(monkeypatch)
    move = scheduler_handover.Move(scheduler_handover.SWITCH_AT_ONCE, "this node stands by",
                                   others=[{"node": "id-a", "host": "a", "version": OLD_VERSION}],
                                   report={"this_node": "id-b", "open_runs": []})
    scripts = []
    monkeypatch.setattr(scheduler_handover, "read_move", lambda *_a, **_k: move)
    monkeypatch.setattr(deploy_code, "_remote_script", lambda _client, script, what, **_k: scripts.append(script))

    host._still_free_to_stop(object(), container="dbabrain_b", secret_key="k", remote_dir="/opt/dbabrain_b",
                             service="dbabrain", sealed=False, version=VERSION, before_compose="runtime/pre/c.before")

    assert len(scripts) == 1 and "store-steps" in scripts[0] and "store-steps --apply" not in scripts[0]
    assert "exit 4" in scripts[0] and "node id-a on a (version 2.6.9)" in scripts[0]


@pytest.mark.parametrize("holds, answers, root", [(True, True, "/opt/dbabrain"), (False, True, ""), (True, False, "")])
def test_the_real_switch_takes_the_configuration_of_the_other_node_only_when_it_schedules(monkeypatch, holds, answers, root):
    host, _asked = _host(monkeypatch)
    given = {}
    monkeypatch.setattr(host, "read", lambda node: _facts(node.node_id, holds=holds, answers=answers))
    monkeypatch.setattr(deploy_code, "_read_place", lambda *_a, **_k: "place")
    monkeypatch.setattr(deploy_code, "_switch", lambda _c, _p, **kwargs: given.update(kwargs))

    host.switch(NODES[1])

    assert given["remote_dir"] == "/opt/dbabrain_b" and given["holder_root"] == root


def test_what_the_holder_changed_is_read_on_the_host_and_a_reading_that_failed_is_not_nothing(monkeypatch):
    host, _asked = _host(monkeypatch)
    monkeypatch.setattr(deploy_code, "ssh_capture", lambda _c, script: (0, "data/b.json\n\ndata/a.json\n", "")
                        if "/opt/dbabrain_b/runtime/" in script and "cd /opt/dbabrain " in script else (9, "", "wrong script"))
    assert host.changed_since_taken(NODES[0], NODES[1]) == ["data/a.json", "data/b.json"]

    monkeypatch.setattr(deploy_code, "ssh_capture", lambda *_a: (1, "", "Permission denied"))
    with pytest.raises(rolling_deploy.RollingStopped, match="Permission denied.*lease was not moved"):
        host.changed_since_taken(NODES[0], NODES[1])


def test_the_hand_over_is_asked_only_of_a_holder_that_would_give_the_lease_to_the_node_checked(monkeypatch):
    host, _asked = _host(monkeypatch)
    move = scheduler_handover.Move(scheduler_handover.HAND_OVER, "this node schedules; node id-x takes the lease",
                                   to_node="id-x", others=[{"node": "id-x"}], report={"settings": SETTINGS})
    monkeypatch.setattr(scheduler_handover, "read_move", lambda *_a, **_k: move)
    monkeypatch.setattr(scheduler_handover, "hand_over", lambda *_a, **_k: pytest.fail("nothing is asked"))

    with pytest.raises(rolling_deploy.RollingStopped, match="was to hand the scheduler lease to node id-worker-b"):
        host.hand_over(NODES[0], "id-worker-b")


# --------------------------------------------------------------------------- #
# the command
# --------------------------------------------------------------------------- #
def _nodes_of(host, count):
    return [SimpleNamespace(node_id=f"worker-{n}", host=host, container=f"c{n}", remote_dir=f"/opt/d{n}",
                            web_address=f"172.30.240.1{n}:8080") for n in range(count)]


@pytest.mark.parametrize("count", [0, 1, 3])
def test_rolling_is_of_a_host_with_exactly_two_nodes(monkeypatch, count):
    from dbabrain.control import cli

    monkeypatch.setattr(cli, "worker_nodes", lambda: _nodes_of("192.0.2.115", count))
    args = SimpleNamespace(rolling=True, node=None, command="deploy-code")

    with pytest.raises(SystemExit, match=f"config.json names {count} node"):
        cli._node_acted_on(args, "192.0.2.115")


def test_rolling_takes_no_node(monkeypatch):
    from dbabrain.control import cli

    monkeypatch.setattr(cli, "worker_nodes", lambda: _nodes_of("192.0.2.115", 2))

    with pytest.raises(SystemExit, match="takes no --node"):
        cli._node_acted_on(SimpleNamespace(rolling=True, node="worker-0", command="deploy-code"), "192.0.2.115")


def test_rolling_does_not_take_the_stores_steps(monkeypatch):
    """For some minutes the two versions share one store. A step that changes it would change it under
    the node that still schedules on the old version - so a version with store steps is not rolled, and
    the flag that takes them is refused before a host is reached."""
    from dbabrain.control import cli

    monkeypatch.setattr(cli, "worker_nodes", lambda: _nodes_of("192.0.2.115", 2))
    args = SimpleNamespace(rolling=True, node=None, apply_store_steps=True, command="deploy-code")

    with pytest.raises(SystemExit, match="--rolling and --apply-store-steps do not go together"):
        cli._node_acted_on(args, "192.0.2.115")


def test_rolling_refuses_a_node_that_does_not_state_where_its_console_is():
    nodes = _nodes_of("192.0.2.115", 2)
    nodes[1].web_address = ""

    with pytest.raises(deploy_code.DeployCodeError, match="node worker-1 states no web_address"):
        deploy_code.deploy_code_rolling(host="192.0.2.115", user="u", password="p", secret_key="k", nodes=tuple(nodes))


# --------------------------------------------------------------------------- #
# the same rules on a deploy of one node (--node)
# --------------------------------------------------------------------------- #
def _one_node(monkeypatch, move, *, hand_over=None):
    """`_move_the_lease_first` on a recorded host: what it ran, and what it raised."""
    ran = []
    monkeypatch.setattr(scheduler_handover, "read_move", lambda *_a, **_k: move)
    monkeypatch.setattr(deploy_code, "ssh_run", lambda _client, command, **_k: ran.append(command))
    monkeypatch.setattr(deploy_code, "_remote_script", lambda *_a, **_k: ran.append("checks"))
    monkeypatch.setattr(scheduler_handover, "hand_over",
                        lambda *_a, **_k: hand_over if hand_over is not None else pytest.fail("no hand-over"))

    def go():
        return deploy_code._move_the_lease_first(object(), container="dbabrain", secret_key="k", remote_dir="/opt/d",
                                                 service="dbabrain", sealed=False, version=VERSION,
                                                 before_compose="runtime/pre/docker-compose.yml.before")
    return go, ran


def _taker(version):
    return [{"node": "id-b", "host": "b", "version": version, "live": True}]


def test_one_node_the_lease_is_not_handed_to_a_node_on_another_version(monkeypatch):
    """Deployed the wrong way round - the node that schedules first - the lease would go to the node
    still on the old version and come back later: two moves, and the new version working unread."""
    move = scheduler_handover.Move(scheduler_handover.HAND_OVER, "this node schedules", to_node="id-b",
                                   others=_taker(OLD_VERSION), report={"settings": SETTINGS})
    go, ran = _one_node(monkeypatch, move)

    with pytest.raises(deploy_code.DeployCodeError) as refused:
        go()

    said = str(refused.value)
    assert "runs version 2.6.9, not 2.7.0" in said and "deploy-code --rolling" in said
    assert ran == ["cd /opt/d && cp -p runtime/pre/docker-compose.yml.before docker-compose.yml"], \
        "the compose file is put back; no check ran, nothing was asked"


def test_one_node_the_lease_goes_to_a_node_already_on_this_version(monkeypatch):
    move = scheduler_handover.Move(scheduler_handover.HAND_OVER, "this node schedules", to_node="id-b",
                                   others=_taker(VERSION), report={"settings": SETTINGS})
    go, ran = _one_node(monkeypatch, move, hand_over={"to_node": "id-b", "left_open": []})

    assert go()["handover"] == {"to_node": "id-b", "left_open": []}
    assert ran == ["checks"]


def test_one_node_a_run_still_in_flight_after_the_hand_over_is_not_stopped_with_the_container(monkeypatch):
    move = scheduler_handover.Move(scheduler_handover.HAND_OVER, "this node schedules", to_node="id-b",
                                   others=_taker(VERSION), report={"settings": SETTINGS})
    go, ran = _one_node(monkeypatch, move, hand_over={"to_node": "id-b", "left_open": [{"code": "APP-BACKUP-RESTORE"}]})

    with pytest.raises(deploy_code.DeployCodeError, match="APP-BACKUP-RESTORE.*not stopped while they run"):
        go()

    assert ran[-1].endswith("docker-compose.yml"), "the compose file is put back: the container still runs the old image"


def test_one_node_a_standby_still_finishing_its_runs_is_not_stopped(monkeypatch):
    """It gave the lease away a minute ago and its backup still writes: "stands by" is not "idle"."""
    report = {"this_node": "id-a", "settings": SETTINGS,
              "open_runs": [{"node": "id-a", "code": "APP-BACKUP-RESTORE", "lease_number": 3},
                            {"node": "id-a", "code": "APP-WEBHOST", "lease_number": 0},
                            {"node": "id-b", "code": "APP-METRICS", "lease_number": 4}]}
    move = scheduler_handover.Move(scheduler_handover.SWITCH_AT_ONCE, "this node stands by", report=report)
    go, ran = _one_node(monkeypatch, move)

    with pytest.raises(deploy_code.DeployCodeError) as refused:
        go()

    assert "1 run(s) it started under the lease are still in flight (APP-BACKUP-RESTORE)" in str(refused.value)
    assert len(ran) == 1 and ran[0].endswith("docker-compose.yml")


def test_one_node_a_standby_with_nothing_in_flight_is_switched_as_before(monkeypatch):
    report = {"this_node": "id-a", "settings": SETTINGS,
              "open_runs": [{"node": "id-a", "code": "APP-WEBHOST", "lease_number": 0}]}
    move = scheduler_handover.Move(scheduler_handover.SWITCH_AT_ONCE, "this node stands by", report=report)
    go, ran = _one_node(monkeypatch, move)

    assert go() == {"kind": scheduler_handover.SWITCH_AT_ONCE, "handover": None} and ran == []
