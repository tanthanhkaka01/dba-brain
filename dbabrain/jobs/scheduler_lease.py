"""The daemon's half of the scheduler lease: one node schedules, the other stands by.

The rules are :mod:`dbabrain.lib.scheduler_lease`, the store's statements :mod:`dbabrain.db.scheduler_lease`.
This is what a daemon does with them, kept out of ``daemon.py`` so the scan there reads as scheduling:

* **It reports and renews from the scheduling loop itself** (:meth:`LeaseKeeper.tick`, at most once per
  ``renew_seconds``). A loop that has stalled does not renew, and that is the point: a lease kept alive by
  a thread beside a loop that no longer schedules would hold the other node off for nothing.
* **It believes it holds the lease only by its own monotonic clock** (:meth:`LeaseKeeper.holds`), and every
  run it starts is written under the lease's number (:meth:`LeaseKeeper.token_for`), which the store checks
  again where the row is written. The belief keeps a node that lost the lease from trying; the number is
  what stops it when the belief is wrong.
* **It says which commands this node may start now** (:meth:`LeaseKeeper.plan`): the lease holder runs
  everything, a standby only what every node runs (``on_standby``, the console). Where another node that is
  still reporting has a run of a command open, the holder waits for it unless the command states it may run
  beside one (``beside_another_node``).
* **It says which of this daemon's runs must stop** (:meth:`LeaseKeeper.runs_to_stop`): after the lease is
  lost, the services are asked at once (:meth:`LeaseKeeper.services_to_ask`) - two that both take work are a
  fault the moment they exist - and have ``service_leave_seconds`` to finish what they hold; the rest stop when
  ``handover_wait_seconds`` have passed.
* **It closes this node's own runs whose process has ended** while the node stands by: the apps' own
  reapers only run where the apps run, and a run nobody closes holds its unit on the other node for good.
  Another node's run is never closed here - :mod:`dbabrain.lib.run_claim` says why.

Nothing in here decides by a wall clock. The store's clock dates the lease and the nodes' reports; this
process's monotonic clock paces the renewals and the waits.
"""

from __future__ import annotations

import os
import socket
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from dbabrain.db import scheduler_lease as lease_store
from dbabrain.lib import errors, node_identity, process_liveness, run_claim
from dbabrain.lib import scheduler_lease as rule
from dbabrain.lib.sql_task_catalog import run_words

#: How many of its lines an alert lists before it says how many more there are.
ALERT_LINES = 10
#: The same for the jobs a silent node holds: each is work that stands still, and what a message leaves out nobody looks for.
HELD_LINES = 30


@dataclass
class ScanPlan:
    """What one scan may start on this node, as the keeper sees it."""

    #: The commands this node may consider now, in the order they were given.
    commands: list[Any]
    #: The run each is scheduled by: the newest of all for a command of the lease holder, this node's own
    #: newest for a command every node runs.
    latest_runs: dict[str, Any]
    #: Commands whose newest run is another node's and still open, and does not hold them here.
    open_elsewhere: set[str] = field(default_factory=set)


def _nothing(*_args: Any, **_fields: Any) -> None:
    return None


class LeaseKeeper:
    """One daemon's view of the scheduler lease, and what follows from it."""

    def __init__(self, *, store: Any, settings: rule.LeaseSettings, node: str, host: str | None = None,
                 version: str = "", node_role: str = "", single_pass: bool = False,
                 say: Callable[..., None] | None = None, push: Callable[[str, str], None] | None = None,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 pid: int | None = None, instance: str | None = None, identity_file: str = "") -> None:
        node = str(node or "").strip()
        if not node:
            raise errors.NotConfigured(
                "this node has no identity (runtime/node_identity could be neither read nor written): the "
                "scheduler lease is held by a node identity, so nothing can be scheduled from here. Make "
                "runtime/ writable for the daemon and start it again.")
        self.store = store
        self.settings = settings
        self.node = node
        #: Where this node's identity is kept, for the refusal that says which folder two daemons share.
        self.identity_file = str(identity_file or "runtime/node_identity")
        self.host = host or socket.gethostname()
        self.version = str(version or "")
        self.node_role = str(node_role or "")
        #: ``--once``: a pass, not a daemon. It takes the lease when it may and never reports as a node,
        #: so it cannot be taken for a second daemon of the node it runs on, and never releases the
        #: lease a daemon of this node may be holding.
        self.single_pass = bool(single_pass)
        self.instance = instance or uuid.uuid4().hex
        self.pid = int(os.getpid() if pid is None else pid)
        self._say = say or _nothing
        self._push = push or _nothing
        self._clock = clock
        self._sleep = sleep
        self._view = rule.OwnView(settings)
        self.number: int | None = None
        self._holder = False
        self._registered = False
        self._next_tick: float | None = None
        self._live_nodes: set[str] = set()
        self._node_hosts: dict[str, str] = {}
        self._open_runs: list[dict[str, Any]] = []
        self._others_open: dict[str, list[dict[str, Any]]] = {}
        self._stale_since: dict[str, float] = {}
        self._said: set[tuple[str, str]] = set()
        #: node -> the runs of it that were told of, and when by this process's clock.
        self._orphans_said: dict[str, tuple[frozenset[tuple[str, int]], float]] = {}
        self.holder_node = ""
        self.holder_host = ""

    # ------------------------------------------------------------------ #
    # Built for a daemon
    # ------------------------------------------------------------------ #
    @classmethod
    def for_daemon(cls, *, config: Any, store: Any, node: str, source: str, single_pass: bool = False,
                   say: Callable[..., None] | None = None, push: Callable[[str, str], None] | None = None,
                   version: str = "") -> "LeaseKeeper":
        """The keeper of this node's daemon - refused, naming the block, when the node states no lease.
        ``source`` is the file the block belongs in, for that refusal."""
        settings = rule.require(getattr(config.store, "scheduler_lease", None), source=source)
        runtime_dir = getattr(config, "runtime_dir", None)
        return cls(store=store, settings=settings, node=node, version=version,
                   node_role=str(getattr(config, "node_role", "") or ""), single_pass=single_pass,
                   say=say, push=push,
                   identity_file=str(node_identity.identity_path(runtime_dir)) if runtime_dir else "")

    # ------------------------------------------------------------------ #
    # The node's report
    # ------------------------------------------------------------------ #
    def start(self) -> None:
        """Become the daemon that reports for this node - after making sure no other daemon does.

        Two machines that share one ``runtime/node_identity`` (a tool root copied whole) - or two containers
        on one host that mount one ``runtime/`` folder - would each read the other's runs as its own, left
        under "a host name this node no longer has", and close them at once: the one rule that frees a run
        without asking its process. So a daemon that finds its identity reported by another process waits
        for that report to go quiet, and refuses to start if it moves. A daemon that stopped cleanly said
        so, and costs its successor no wait.

        Quiet is the one age a node's sign of life may have anywhere: ``lease_seconds``, the node's own
        stated number (:func:`rule.node_is_live`) - and the row is looked at once per ``renew_seconds``,
        which is how often a daemon that lives moves it. No number of the wait is this module's.

        And two nodes never report one host name. A run's claim says the host and the pid that hold it, and
        a claim that names no node (a command started by hand) is judged by those two alone: under one
        host name the pid of a process in the other container would be looked up in this one - another
        process, or none - and a live run closed. Two containers get their own names from Docker unless
        a compose file gives both the same ``hostname:``; that is refused here, before anything is judged.
        """
        if self.single_pass:
            return
        first_seen: str | None = None
        quiet_for = self.settings.lease_seconds
        while True:
            row = self.store.scheduler_node(self.node)
            if row is None or row["state"] != rule.NODE_RUNNING or row["daemon_instance"] == self.instance:
                break
            seen = str(row["seen_at"])
            if first_seen is None:
                first_seen = seen
            elif seen != first_seen:
                raise lease_store.NodeIdentityShared(
                    f"node identity {self.node} (read from {self.identity_file}) is being reported by another "
                    f"daemon right now: host {row['host_name']}, pid {row['daemon_pid']}, version "
                    f"{row['app_version']}, last seen {seen}. Either a daemon of this tool root is already "
                    "running, or two daemons share that file: two containers that mount one runtime/ folder, "
                    "or a root copied whole. Each node has its own runtime/ - give this one its own folder "
                    "(or, on a copy, delete that file) and start it again. Nothing was started here.")
            silent = rule.seconds_between(seen, row["store_now"])
            if silent is None or silent > quiet_for:
                break
            self._say_once("twin_wait", seen, "app.daemon.lease.waiting_for_earlier_daemon", status="waiting",
                           host=row["host_name"], pid=row["daemon_pid"], last_seen=seen,
                           wait_seconds=int(quiet_for - silent) + 1)
            self._sleep(float(self.settings.renew_seconds))
        for other in self.store.scheduler_nodes():
            if (other["node_identity"] != self.node and other["host_name"] == self.host
                    and rule.node_is_live(other, store_now=other["store_now"],
                                          lease_seconds=self.settings.lease_seconds)):
                raise lease_store.NodeHostShared(
                    f"node {other['node_identity']} is reporting under the host name {self.host} too, and this "
                    f"node ({self.node}) has the same one: a run's pid on one of them would be looked up on the "
                    "other. Two containers on one host have their own host names unless a compose file states "
                    "the same `hostname:` for both - give each its own and start this one again. Nothing was "
                    "started here.")
        self.store.scheduler_node_register(
            node=self.node, host=self.host, pid=self.pid, instance=self.instance, version=self.version,
            node_role=self.node_role, lease_seconds=self.settings.lease_seconds)
        self._registered = True
        self._say("app.daemon.lease.node", status="running", node=self.node, host=self.host,
                  lease_seconds=self.settings.lease_seconds, renew_seconds=self.settings.renew_seconds,
                  handover_wait_seconds=self.settings.handover_wait_seconds,
                  service_leave_seconds=self.settings.service_leave_seconds)

    def stop(self) -> None:
        """A clean stop, said to the store: the lease ends now, so the other node need not wait it out.

        Only after this daemon's runs were stopped, and only by the daemon that reports for the node.
        Never raises: a daemon that cannot say goodbye must still exit - its lease then ends by itself.
        """
        if self.single_pass or not self._registered:
            return
        try:
            mine = self.store.scheduler_node_stopped(node=self.node, instance=self.instance)
            released = bool(mine) and self.store.scheduler_lease_release(node=self.node)
            self._say("app.daemon.lease.stopped", status="stopped", node=self.node, released=bool(released))
        except Exception as exc:  # noqa: BLE001 - see the docstring
            self._say("app.daemon.lease.stop_failed", status="warning", level="warning", error=str(exc)[:300])
        self._view.lost()
        self._holder = False

    # ------------------------------------------------------------------ #
    # What this node believes
    # ------------------------------------------------------------------ #
    def holds(self) -> bool:
        """Does this node hold the lease, as far as its own clock lets it believe?"""
        return self.number is not None and self._holder and self._view.holds(self._clock())

    def token(self) -> rule.LeaseToken | None:
        """The lease a run started now is written under; ``None`` when this node does not hold one."""
        return rule.LeaseToken(node=self.node, number=int(self.number)) if self.holds() else None

    def token_for(self, app_command: Any) -> rule.LeaseToken | None:
        """The lease this command's run is started under - none for a command every node runs."""
        return None if getattr(app_command, "on_standby", None) is True else self.token()

    def stamp_for(self, app_command: Any, token: rule.LeaseToken | None) -> dict[str, Any]:
        """What the run's row says of the lease, at its start and again at its end (the end rewrites the
        row's metadata whole): the node, and the number - :data:`~dbabrain.db.scheduler_lease.OUTSIDE_THE_LEASE`
        for a command every node runs."""
        number = lease_store.OUTSIDE_THE_LEASE if token is None else token.number
        return lease_store.lease_stamp(node=self.node, number=number)

    def refused(self) -> None:
        """The store refused a run this node tried to start under its lease: the belief was wrong. Nothing
        more is started on it, and the next scan asks the store at once."""
        self._view.lost()
        self._next_tick = None

    # ------------------------------------------------------------------ #
    # Once per renew_seconds: report, renew or take, look around
    # ------------------------------------------------------------------ #
    def tick(self, *, tracked_run_ids: Iterable[int] = ()) -> None:
        """Report this node, renew or take the lease, and read what the other nodes have open.

        Called by every scan and does its work at most once per ``renew_seconds``. Whatever the store raises
        goes to the caller - the daemon's loop waits a store outage out - and costs the belief nothing: it
        ends by itself, by the monotonic clock, ``renew_seconds`` before the lease can be taken.
        """
        now = self._clock()
        if self._next_tick is not None and now < self._next_tick:
            return
        self._next_tick = now + self.settings.renew_seconds
        if self._registered:
            self.store.scheduler_node_report(node=self.node, instance=self.instance)
        self._renew_or_take()
        self._look_around()
        if not self.holds():
            self._close_own_ended_runs(set(int(one) for one in tracked_run_ids))

    def _renew_or_take(self) -> None:
        if not self._holder:
            unleased = self._daemons_without_a_lease()
            if unleased:
                self._view.lost()
                return
        # Read before the statement is sent: the store dates the lease no earlier than this.
        sent = self._clock()
        answer = self.store.scheduler_lease_take(
            node=self.node, host=self.host, version=self.version, lease_seconds=self.settings.lease_seconds)
        self.holder_node = str(answer["holder_node"] or "")
        self.holder_host = str(answer["holder_host"] or "")
        if answer["held"]:
            self._view.granted(sent)
            self.number = int(answer["lease_number"])
            if not self._holder:
                self._holder = True
                self._became_holder(answer)
            return
        self._view.lost()
        if self._holder:
            self._holder = False
            self._say("app.daemon.lease.lost", status="standby", level="warning", node=self.node,
                      holder=self.holder_node, holder_host=self.holder_host, lease_number=answer["lease_number"])
            self._push("warning",
                       f"Scheduler lease: this node ({self.node}) no longer schedules - node {self.holder_node} "
                       f"on {self.holder_host} holds lease {answer['lease_number']}. Its services take nothing new and "
                       f"stop within {self.settings.service_leave_seconds} s; its "
                       f"runs in flight may finish within {self.settings.handover_wait_seconds} s.")
        else:
            self._say_once("standby", f"{self.holder_node}:{answer['lease_number']}", "app.daemon.lease.standby",
                           status="standby", node=self.node, holder=self.holder_node, holder_host=self.holder_host,
                           lease_number=answer["lease_number"], expires_at=answer["expires_at"])

    def _became_holder(self, answer: dict[str, Any]) -> None:
        before = str(answer.get("held_before_by") or "")
        self._say("app.daemon.lease.taken", status="running", node=self.node, lease_number=self.number,
                  from_node=before, handed_over=bool(answer.get("handed_over")))
        if not answer.get("took_over") or not before:
            return   # its own lease again, or the first lease this store ever gave: nothing changed hands
        how = ("handed over on request" if answer.get("handed_over")
               else "that node's lease had ended - it stopped, or stopped reporting")
        self._push("warning",
                   f"Scheduler lease: this node ({self.node}) schedules now, under lease {self.number} - taken "
                   f"from node {before} on {answer.get('held_before_on') or 'an unknown host'} ({how}).")

    def _daemons_without_a_lease(self) -> list[dict[str, Any]]:
        """Daemons of a version from before the lease, still starting runs on this store from another host.

        Such a daemon never looks at the lease, so taking it beside one would start everything twice. This
        node waits until none has started a run for one lease - and says, once, which host it waits for.
        """
        # One lease back on the store's clock: a daemon that has started nothing for that long is taken
        # to have stopped - what a lease's own end means for a daemon that holds one.
        since = rule.expiry(self.store.scheduler_lease_read()["store_now"], -self.settings.lease_seconds)
        found = [one for one in self.store.scheduler_unleased_daemon_hosts(since=since, this_node=self.node)
                 if one["host"] != self.host]
        if found:
            hosts = ", ".join(f"{one['host']} (last run {one['last_run']})" for one in found)
            if self._first_time("unleased", hosts.split(" (")[0]):
                self._say("app.daemon.lease.waiting_for_older_daemon", status="standby", level="warning",
                          node=self.node, hosts=hosts)
                self._push("warning",
                           f"Scheduler lease: this node ({self.node}) does not take the lease - a daemon of a "
                           f"version before 2.7 is starting runs on this store from {hosts}, and it does not "
                           "look at the lease. Upgrade or stop that daemon; this node takes the lease "
                           f"{self.settings.lease_seconds} s after its last run.")
        return found

    def _look_around(self) -> None:
        """Which nodes are reporting, and which runs of other nodes are open."""
        nodes = self.store.scheduler_nodes()
        self._node_hosts = {str(one["node_identity"]): str(one["host_name"] or "") for one in nodes}
        self._live_nodes = {
            one["node_identity"] for one in nodes
            if one["node_identity"] != self.node
            and rule.node_is_live(one, store_now=one["store_now"], lease_seconds=self.settings.lease_seconds)}
        open_runs = self.store.scheduler_open_runs()
        self._open_runs = open_runs
        self._others_open = {}
        for run in open_runs:
            if run["node"] and run["node"] != self.node and run["app_command"]:
                self._others_open.setdefault(run["code"], []).append(run)
        if self.holds():
            self._say_runs_nobody_can_close(open_runs)

    def _say_runs_nobody_can_close(self, open_runs: list[dict[str, Any]]) -> None:
        """Runs of a node that no longer reports: they stay open - nothing here proves their processes ended -
        and what they hold is not started while they are. Told to the people who can free it, and again every
        ``held_runs_again_seconds`` while it is held.

        **What holds is told apart from what does not.** A unit - a backup, an offload, a SQL task on a server - is
        not started again while a run of it is open. An app command is the estate's: this node runs it, and a
        silent node's open run of it holds nothing (:meth:`plan`). On 2026-12-26 the message listed ten of 22 runs,
        nine of them app commands, under *not started here*: the six jobs that did stand were *12 more*, and
        nobody saw that they stood for 29 minutes.
        """
        silent: dict[str, list[dict[str, Any]]] = {}
        for run in open_runs:
            if run["node"] and run["node"] != self.node and run["node"] not in self._live_nodes:
                silent.setdefault(run["node"], []).append(run)
        for node in set(self._orphans_said) - set(silent):
            del self._orphans_said[node]
        for node, runs in sorted(silent.items()):
            keys = frozenset((run["table"], int(run["run_id"])) for run in runs)
            held = [run for run in runs if not run["app_command"]]
            told, told_at = self._orphans_said.get(node, (frozenset(), 0.0))
            again = self.settings.held_runs_again_seconds
            fresh = bool(keys - told)
            due = bool(held) and again is not None and self._clock() - told_at >= again
            if not fresh and not due:
                continue
            self._orphans_said[node] = (keys | told, self._clock())
            self._tell_of_a_silent_node(node, held, commands=len(runs) - len(held), again=not fresh)

    def _tell_of_a_silent_node(self, node: str, held: list[dict[str, Any]], *, commands: int, again: bool) -> None:
        """One message on what a silent node left open. ``error`` where a job stands still; else it is only news."""
        self._say("app.daemon.lease.runs_of_a_silent_node", status="warning", level="warning",
                  silent_node=node, runs=len(held) + commands, held=len(held), again=again)
        host = self._node_hosts.get(node, "")
        name = f"node {node}" + (f" (host {host})" if host else "")
        beside = (f"{commands} open run(s) of app commands hold nothing: this node runs those commands." if commands else "")
        if not held:
            self._push("warning", f"Scheduler lease: {name} is not reporting. No job waits for it. {beside}".rstrip())
            return
        shown = [f"- {run_words(run['code'])}, since {run['started_at']} ({run['table']} {run['run_id']})" for run in held[:HELD_LINES]]
        if len(held) > len(shown):
            shown.append(f"...and {len(held) - len(shown)} more: dbabrain db scheduler-status")
        self._push("error",
                   f"Scheduler lease: {len(held)} job(s) {'still ' if again else ''}stand still. {name[:1].upper()}{name[1:]} is not reporting and left "
                   "them open; nothing proves their processes ended, so they are not started here:\n"
                   + "\n".join(shown)
                   + "\nTo free them:\n"
                     "1. The node was restarted and waits locked: dbabrain control unlock-worker --node <its node_id in config.json>. "
                     "It then closes them itself.\n"
                     "2. It will not come back: dbabrain db scheduler-node-gone "
                     f"'{{\"node\": \"{node}\", \"reason\": \"...\", \"confirm\": \"yes\"}}'"
                   + (f"\n{beside}" if beside else ""))

    def _close_own_ended_runs(self, tracked: set[int]) -> None:
        """While this node stands by: close its own runs whose process is proven gone.

        The reapers that do this belong to the apps (backup / restore, SQL tasks) and run only where those
        apps run - the lease holder. A run this node left open - cut when the hand-over's wait ran out, or
        left by a daemon that died - would hold its unit on the holder for good. Proof only, the rule the
        catalog's runs are closed by (:func:`run_claim.ended_verdict`): this node's own claim, and a pid that
        is gone on this host or a host name this node no longer has. Never a run of another node.

        The catalog's restore / copy / offload runs are among them: an open one refuses the next run of its
        entry. Its writer may refuse to end one (an end before the run's start, on a clock set back): that run
        is said once and left for the next pass, and stops neither the others nor this node's standing by.
        """
        closed: list[str] = []
        for run in self._open_runs:
            if run["node"] != self.node:
                continue
            if run["table"] == "job_runs" and int(run["run_id"]) in tracked:
                continue   # a process this daemon still watches: its end is written where it is collected
            pid = run["pid"]
            here = bool(run["host"]) and run["host"] == self.host and pid is not None
            verdict = run_claim.ended_verdict(
                host=str(run["host"] or ""), pid=pid, node=run["node"], started=str(run["process_started"] or ""),
                this_host=self.host, this_node=self.node,
                pid_alive=process_liveness.is_pid_alive(int(pid)) if here else None,
                started_now=process_liveness.process_start_marker(int(pid)) if here else None)
            if not verdict.reap:
                continue
            message = (f"Closed by its own node while it stands by: {verdict.reason}. Its process ended without "
                       "writing the run's end; the node that holds the scheduler lease retries it by its schedule.")
            try:
                done = self.store.scheduler_close_run(table=run["table"], run_id=int(run["run_id"]),
                                                      message=message)
            except Exception as exc:  # noqa: BLE001 - one run that cannot be closed stops nothing
                if self._first_time("own_run_not_closed", f"{run['table']}:{run['run_id']}"):
                    self._say("app.daemon.lease.own_run_not_closed", status="error", level="error",
                              table=run["table"], run_id=int(run["run_id"]), code=run["code"],
                              reason=f"{type(exc).__name__}: {str(exc)[:300]}")
                continue
            if done:
                closed.append(f"{run['code']} ({run['table']} {run['run_id']}): {verdict.reason}")
        if closed:
            self._say("app.daemon.lease.own_runs_closed", status="standby", level="warning", closed=len(closed))
            shown = closed[:ALERT_LINES]
            self._push("warning",
                       f"Scheduler lease: standby node {self.node} closed {len(closed)} of its own run(s) whose "
                       "process had ended:\n" + "\n".join(shown)
                       + (f"\n...and {len(closed) - len(shown)} more" if len(closed) > len(shown) else ""))

    # ------------------------------------------------------------------ #
    # What this scan may start
    # ------------------------------------------------------------------ #
    def plan(self, commands: list[Any], latest_runs: dict[str, Any]) -> ScanPlan:
        """Which of ``commands`` this node may consider in this scan, and the run each is scheduled by."""
        holder = self.holds()
        plan = ScanPlan(commands=[], latest_runs=dict(latest_runs))
        standing_by = 0
        for command in commands:
            command_id = command.app_command_id
            unstated = command.placement_unstated
            if unstated:
                # No value stands in for a field the record leaves out (rules R50): a command that does not
                # say where it runs is not run, and says which field to state.
                if self._first_time("unstated", command_id):
                    reason = (f"app_commands.json: {command_id} does not state {' or '.join(unstated)} (true or "
                              "false). On an estate of two nodes a command says whether every node runs it and "
                              "whether it may start beside another node's run; it is not scheduled until it "
                              f"does. `dbabrain common upgrade-config` (step {rule.UPGRADE_STEP}) writes both.")
                    self._say("app.daemon.command.placement_unstated", status="error", level="error",
                              app_command_id=command_id, reason=reason)
                    self._push("error", f"Scheduler: {reason}")
                continue
            latest = latest_runs.get(command_id)
            if command.on_standby:
                # Every node runs it, each by its own last run: the newest of all may be the other node's.
                if latest is not None and run_claim.claim_node(run_claim.row_metadata(latest)) != self.node:
                    own = self.store.scheduler_latest_run_of_node(command_id, self.node)
                    if own is None:
                        plan.latest_runs.pop(command_id, None)
                    else:
                        plan.latest_runs[command_id] = own
                plan.commands.append(command)
                continue
            if not holder:
                standing_by += 1
                continue
            waited_for = [run for run in self._others_open.get(command_id, []) if run["node"] in self._live_nodes]
            if waited_for and not command.beside_another_node:
                self._say("app.daemon.command.skip_other_node", status="skipped", app_command_id=command_id,
                          reason="another_node_still_runs_it", node=waited_for[0]["node"],
                          host=waited_for[0]["host"], open_runs=len(waited_for))
                continue
            if latest is not None and str(_field(latest, "status") or "").strip().lower() == "running" \
                    and run_claim.another_node(run_claim.row_metadata(latest), self.node):
                # Open, and another node's, and it does not hold this command (that node is silent, or the
                # command may run beside it): the interval is measured from it, its end is not waited for.
                plan.open_elsewhere.add(command_id)
            plan.commands.append(command)
        if standing_by:
            self._say_once("plan_standby", f"{self.holder_node}:{standing_by}", "app.daemon.lease.standing_by",
                           status="standby", node=self.node, holder=self.holder_node,
                           holder_host=self.holder_host, commands_left_to_the_holder=standing_by)
        return plan

    # ------------------------------------------------------------------ #
    # What this daemon must stop
    # ------------------------------------------------------------------ #
    def runs_to_stop(self, running_commands: dict[str, Any]) -> dict[str, tuple[Any, str]]:
        """This daemon's runs that are outside the lease now and whose time is up, with the reason for each.

        A run is outside the lease when this node does not hold it any more, or holds it again under
        another number - the store refuses every claim made under the old one. A service (no timeout)
        was asked to stop when it was first found outside (:meth:`services_to_ask`) and may answer what it
        holds for ``service_leave_seconds``. Anything else may finish what it is on until
        ``handover_wait_seconds`` have passed since then.
        """
        due: dict[str, tuple[Any, str]] = {}
        for slot, (running, whose, waited) in self._outside(running_commands).items():
            if getattr(running.app_command, "timeout_disabled", False):
                if waited >= self.settings.service_leave_seconds:
                    due[slot] = (running, whose)
            elif waited >= self.settings.handover_wait_seconds:
                due[slot] = (running, f"{whose}; it was given handover_wait_seconds="
                                      f"{self.settings.handover_wait_seconds} to finish")
        return due

    def services_to_ask(self, running_commands: dict[str, Any]) -> dict[str, tuple[Any, str]]:
        """This daemon's services that are outside the lease and were not asked to stop yet, with why.

        Asked, not ended: the link to dbabrain.dev holds people's calls, and until 2.9 a move of the lease cut
        each one in flight. One that cannot be asked is the caller's to stop at once, as every service was."""
        return {slot: (running, whose) for slot, (running, whose, _waited) in self._outside(running_commands).items()
                if getattr(running.app_command, "timeout_disabled", False)
                and not getattr(running, "asked_to_stop", "")}

    def _outside(self, running_commands: dict[str, Any]) -> dict[str, tuple[Any, str, float]]:
        """This daemon's runs outside the lease now: each with why, and how long ago it was first found so."""
        now = self._clock()
        holder = self.holds()
        outside: dict[str, tuple[Any, str, float]] = {}
        for slot, running in running_commands.items():
            command = running.app_command
            if getattr(command, "on_standby", None) is True:
                continue
            stamp = getattr(running, "lease_metadata", None) or {}
            number = stamp.get(lease_store.LEASE_NUMBER_FIELD)
            if number is None or number == lease_store.OUTSIDE_THE_LEASE:
                continue   # not started under a lease: nothing the lease says applies to it
            # Asked to stop, it is leaving, whatever the lease says since: a holder that lost its own belief for a moment
            # and has it back must not keep a service that takes nothing any more.
            asked = getattr(running, "asked_to_stop", "")
            if holder and number == self.number and not asked:
                continue
            since = self._stale_since.setdefault(slot, now)
            whose = asked or (
                f"node {self.holder_node} on {self.holder_host} holds the scheduler lease" if not holder
                else f"this node holds the lease under number {self.number}, the run was started under {number}")
            if getattr(command, "timeout_disabled", False) and not asked:
                whose += "; a service runs on the lease holder only"
            outside[slot] = (running, whose, now - since)
        for slot in list(self._stale_since):
            if slot not in outside:
                self._stale_since.pop(slot, None)
        return outside

    # ------------------------------------------------------------------ #
    # Saying a thing once
    # ------------------------------------------------------------------ #
    def _first_time(self, kind: str, what: str) -> bool:
        if (kind, what) in self._said:
            return False
        # One per kind is remembered: a state that changes and comes back is said again.
        self._said = {one for one in self._said if one[0] != kind or kind == "unstated"}
        self._said.add((kind, what))
        return True

    def _say_once(self, kind: str, what: str, event: str, **fields: Any) -> None:
        if self._first_time(kind, what):
            self._say(event, **fields)


def _field(row: Any, name: str) -> Any:
    try:
        return row[name]
    except (KeyError, IndexError, TypeError):
        return None


__all__ = ["LeaseKeeper", "ScanPlan"]
