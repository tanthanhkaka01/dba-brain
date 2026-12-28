"""A daemon schedules only while its node holds the scheduler lease - and a node that stands by starts
nothing but what every node runs.

Until 2.7.0.20 "one node schedules" was a sentence in the release procedure. Two daemons on one store
each started every backup; a deploy stopped the only scheduler there was. Now every daemon keeps the
lease (`jobs.scheduler_lease.LeaseKeeper`), and these are the places where such a keeper fails without
anybody noticing, each held here on a temporary SQLite store with a clock the test moves:

- **One node, as before.** A single-node estate upgrades into this: its daemon takes the lease on its
  first pass and schedules every command it scheduled yesterday.
- **A standby starts no work of its own.** The worker's 8 CPUs are ~93% busy already (2026-12-22): a
  second container that ran its own metric batch or its own scan would be the outage it was built to
  prevent. It starts the commands that state `on_standby: true` - the console - and nothing else.
- **A holder that cannot reach the store stops believing before anybody can take its lease.** By its
  own monotonic clock, a whole renewal early; the wall clock (set back a minute a day on the worker)
  is never asked.
- **Services are asked to stop the moment the lease is gone**, the store answering or not: they take nothing
  new and have `service_leave_seconds` to finish what they hold
  (test_a_service_leaves_before_it_is_ended.py). Anything else in flight may finish, up to
  `handover_wait_seconds`.
- **A start the store refuses is not a run.** The child was spawned before its row could be written;
  when the row is refused, the child is the duplicate and it is stopped.
- **Two daemons, one identity.** Two containers on one host that mount one `runtime/` folder read one
  `node_identity`: each would close the other's runs as "left by an earlier host of this node". The
  second is refused at its start, and told which file they share.
- **Two nodes, one host name.** A pid is judged on the host its claim names; two containers given one
  `hostname:` would look each other's pids up in the wrong process table. Refused at the start.
- **A daemon from before the lease** does not look at it. A node that knows the lease does not take it
  beside one.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import whole
from dbabrain.db import DbaBrainStore
from dbabrain.db import scheduler_lease as lease_store
from dbabrain.db.job_runs import JobRun
from dbabrain.jobs import daemon
from dbabrain.jobs.scheduler_lease import LeaseKeeper
from dbabrain.lib import errors, run_claim
from dbabrain.lib import scheduler_lease as rule
from dbabrain.lib.config import DbaBrainConfig

SETTINGS = rule.LeaseSettings(lease_seconds=60, renew_seconds=10, handover_wait_seconds=1800,
                              service_leave_seconds=120)
T0 = "2026-12-22T03:00:00Z"


class World:
    """One store with the clock of the store, and one monotonic clock for every daemon in the test."""

    def __init__(self, tmp_path: Path) -> None:
        self.path = tmp_path / "dbabrain.sqlite"
        self.store = DbaBrainStore(self.path)
        self.seconds = 0
        self.mono = 1000.0
        self.said: list[tuple[str, dict]] = []
        self.pushed: list[tuple[str, str]] = []
        self.on_sleep = lambda: None
        self._stamp()

    def _stamp(self) -> None:
        minutes, seconds = divmod(self.seconds, 60)
        hours, minutes = divmod(minutes, 60)
        self.store.scheduler_now_sql = f"'2026-12-22T{3 + hours:02d}:{minutes:02d}:{seconds:02d}Z'"

    def pass_time(self, seconds: int) -> None:
        """Both clocks move together - except where a test moves one alone, which is the case it is about."""
        self.seconds += seconds
        self.mono += seconds
        self._stamp()

    def sleep(self, seconds: float) -> None:
        self.pass_time(max(1, int(seconds)))
        self.on_sleep()

    def keeper(self, node: str, *, host: str | None = None, **more) -> LeaseKeeper:
        return LeaseKeeper(store=self.store, settings=more.pop("settings", SETTINGS), node=node, host=host or f"host-of-{node}",
                           version="2.7.0", node_role="worker", clock=lambda: self.mono, sleep=self.sleep,
                           say=lambda event, **fields: self.said.append((event, fields)),
                           push=lambda level, text: self.pushed.append((level, text)), pid=4321, **more)

    def events(self, name: str) -> list[dict]:
        return [fields for event, fields in self.said if event == name]


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def _command(command_id, *, on_standby=False, beside=False, service=False, **more):
    return SimpleNamespace(app_command_id=command_id, on_standby=on_standby, beside_another_node=beside,
                           placement_unstated=(), timeout_disabled=service, **more)


COMMANDS = [_command("APP-METRICS"), _command("APP-BACKUP-RESTORE", beside=True),
            _command("APP-TELEGRAM", service=True), _command("APP-WEBHOST", on_standby=True, service=True)]


def _planned(keeper, commands=COMMANDS, latest=None):
    return [command.app_command_id for command in keeper.plan(list(commands), dict(latest or {})).commands]


# --------------------------------------------------------------------------- #
# One node
# --------------------------------------------------------------------------- #
def test_a_single_node_takes_the_lease_on_its_first_pass_and_schedules_everything(world):
    alone = world.keeper("node-a")
    alone.start()

    alone.tick()

    assert alone.holds() and alone.token() == rule.LeaseToken(node="node-a", number=1)
    assert _planned(alone) == ["APP-METRICS", "APP-BACKUP-RESTORE", "APP-TELEGRAM", "APP-WEBHOST"]
    assert world.pushed == [], "the first lease a store ever gave changed no hands: nobody is alerted"


def test_a_restarted_single_node_takes_its_own_lease_back_at_once_under_the_same_number(world):
    first = world.keeper("node-a")
    first.start()
    first.tick()
    first.stop()                      # a clean stop ends the lease and says the daemon stopped

    world.pass_time(2)
    again = world.keeper("node-a")
    again.start()                     # no wait: the daemon before said it stopped
    again.tick()

    assert again.holds() and again.number == 1
    assert world.events("app.daemon.lease.waiting_for_earlier_daemon") == []


def test_the_keeper_reports_once_per_renewal_however_often_the_loop_passes(world):
    alone = world.keeper("node-a")
    alone.start()
    alone.tick()
    renewed = world.store.scheduler_lease_read()["renewed_at"]

    world.pass_time(9)
    alone.tick()
    assert world.store.scheduler_lease_read()["renewed_at"] == renewed

    world.pass_time(1)
    alone.tick()
    assert world.store.scheduler_lease_read()["renewed_at"] == "2026-12-22T03:00:10Z"


# --------------------------------------------------------------------------- #
# Two nodes
# --------------------------------------------------------------------------- #
def _two(world):
    holder, standby = world.keeper("node-a"), world.keeper("node-b")
    holder.start()
    holder.tick()
    standby.start()
    standby.tick()
    return holder, standby


def test_a_standby_starts_only_what_every_node_runs(world):
    holder, standby = _two(world)

    assert holder.holds() and not standby.holds()
    assert standby.token() is None
    assert _planned(standby) == ["APP-WEBHOST"], "no metric batch, no backup pass, no poller on a standby"
    assert world.events("app.daemon.lease.standing_by")[0]["commands_left_to_the_holder"] == 3


def test_a_standby_takes_the_lease_when_the_holder_goes_silent_and_says_so(world):
    holder, standby = _two(world)

    world.pass_time(61)               # the holder renewed nothing for a whole lease
    standby.tick()

    assert standby.holds() and standby.number == 2
    assert _planned(standby) == ["APP-METRICS", "APP-BACKUP-RESTORE", "APP-TELEGRAM", "APP-WEBHOST"]
    level, text = world.pushed[-1]
    assert level == "warning" and "node-b" in text and "taken from node node-a" in text
    assert "had ended" in text


def test_a_holder_that_cannot_renew_stops_believing_a_renewal_before_its_lease_can_be_taken(world):
    holder, _standby = _two(world)

    world.mono += 49.9                # the holder's own clock only: no store answer reached it
    assert holder.holds()
    world.mono += 0.2
    assert not holder.holds(), "50 s after its last renewal was SENT; the store keeps the lease 10 s longer"
    assert holder.token() is None
    assert _planned(holder) == ["APP-WEBHOST"]


def test_a_holder_whose_wall_clock_stepped_is_not_fooled(world):
    """The store's clock ran on while the node's monotonic clock did too: no wall clock is ever read."""
    holder, standby = _two(world)

    world.pass_time(61)
    standby.tick()                    # the lease is the other node's now
    holder.tick()                     # the old holder is told by the store

    assert not holder.holds()
    level, text = [pushed for pushed in world.pushed if "no longer schedules" in pushed[1]][0]
    assert level == "warning" and "node-b" in text


def test_a_service_outside_the_lease_is_asked_at_once_and_each_kind_of_run_gets_its_stated_wait(world):
    holder, standby = _two(world)
    running = {
        "telegram": SimpleNamespace(app_command=COMMANDS[2], lease_metadata=holder.stamp_for(COMMANDS[2], holder.token())),
        "backup": SimpleNamespace(app_command=COMMANDS[1], lease_metadata=holder.stamp_for(COMMANDS[1], holder.token())),
        "console": SimpleNamespace(app_command=COMMANDS[3], lease_metadata=holder.stamp_for(COMMANDS[3], None)),
    }
    assert holder.runs_to_stop(running) == {}, "while it holds the lease, nothing is outside it"

    world.pass_time(61)
    standby.tick()
    holder.tick()

    assert holder.runs_to_stop(running) == {}, "nothing is ended the moment the lease has gone"
    at_once = holder.services_to_ask(running)
    assert set(at_once) == {"telegram"} and "a service runs on the lease holder only" in at_once["telegram"][1]

    world.pass_time(119)
    assert holder.runs_to_stop(running) == {}
    world.pass_time(1)
    assert set(holder.runs_to_stop(running)) == {"telegram"}, "its service_leave_seconds are over"

    world.pass_time(1679)
    assert set(holder.runs_to_stop(running)) == {"telegram"}, "the backup pass still has a second of its wait"
    world.pass_time(1)
    late = holder.runs_to_stop(running)
    assert set(late) == {"telegram", "backup"} and "handover_wait_seconds=1800" in late["backup"][1]
    assert "console" not in late, "the console is every node's: the lease never stops it"


def test_a_service_is_asked_to_stop_though_the_store_does_not_answer(world, monkeypatch):
    """Cut off from the store is exactly when the other node takes the lease: it must take nothing new by then."""
    holder, _standby = _two(world)
    running = {"telegram": SimpleNamespace(app_command=COMMANDS[2], log_id=1,
                                           lease_metadata=holder.stamp_for(COMMANDS[2], holder.token()))}
    asked = []
    monkeypatch.setattr(daemon, "stop_runs_outside_the_lease",
                        lambda **kwargs: asked.append(sorted(kwargs["lease"].services_to_ask(kwargs["running_commands"]))))
    monkeypatch.setattr(world.store, "scheduler_node_report",
                        lambda **_kwargs: (_ for _ in ()).throw(ConnectionError("the store is unreachable")))

    world.mono += 51                  # its own view has run out; no renewal got through
    with pytest.raises(ConnectionError):
        daemon.keep_the_lease(holder, store=world.store, logger=None, running_commands=running)

    assert asked == [["telegram"]]


def test_runs_started_under_an_earlier_lease_of_this_node_are_outside_the_one_it_holds_now(world):
    """Lost and taken back: the store refuses every claim under the old number, so its children are done for."""
    holder, standby = _two(world)
    old = holder.stamp_for(COMMANDS[2], holder.token())
    world.pass_time(61)
    standby.tick()
    world.pass_time(61)
    holder.tick()                     # node-b went silent in turn: node-a holds lease 3

    assert holder.holds() and holder.number == 3
    due = holder.services_to_ask({"telegram": SimpleNamespace(app_command=COMMANDS[2], lease_metadata=old)})
    assert "started under 1" in due["telegram"][1]


def test_the_holder_waits_for_a_live_nodes_open_run_unless_the_command_may_run_beside_it(world):
    holder, standby = _two(world)
    for code in ("APP-METRICS", "APP-BACKUP-RESTORE"):
        world.store.insert_job_run(JobRun(job_code=code, level="logging", status="running", message="m",
                                          host_name="host-of-node-a", metadata={"app_command_id": code, "pid": 9}),
                                   lease=holder.token())
    world.pass_time(10)
    holder.tick()                     # node-a still reports: it is draining after a hand-over
    world.store.scheduler_handover_ask(to_node="node-b", asked_by="test", lease_seconds=60)
    standby.tick()

    assert standby.holds()
    latest = world.store.fetch_latest_job_runs_by_job_code()
    plan = standby.plan(list(COMMANDS), latest)

    planned = [command.app_command_id for command in plan.commands]
    assert "APP-METRICS" not in planned, "a batch is claimed by a file on its node: two at once would double it"
    assert "APP-BACKUP-RESTORE" in planned, "its entries are claimed in the store, one by one"
    assert plan.open_elsewhere == {"APP-BACKUP-RESTORE"}
    assert world.events("app.daemon.command.skip_other_node")[0]["node"] == "node-a"


def test_a_silent_nodes_open_runs_stay_open_and_the_people_who_can_close_them_are_told_once(world):
    holder, standby = _two(world)
    world.store.insert_job_run(JobRun(job_code="APP-METRICS", level="logging", status="running", message="m",
                                      host_name="host-of-node-a", metadata={"app_command_id": "APP-METRICS", "pid": 9}),
                               lease=holder.token())
    world.pass_time(61)
    standby.tick()
    world.pass_time(10)
    standby.tick()

    told = [(level, text) for level, text in world.pushed if "is not reporting" in text]
    assert len(told) == 1 and told[0][0] == "warning"
    assert "No job waits for it" in told[0][1] and "1 open run(s) of app commands hold nothing" in told[0][1], (
        "it said that the command was not started here, and the next line of this test is that it is")
    assert len(world.store.fetch_running_job_runs()) == 1, "a lost lease is not proof its process ended"
    assert "APP-METRICS" in _planned(standby, latest=world.store.fetch_latest_job_runs_by_job_code()), (
        "the command is the estate's: a node that died mid-run must not keep it from its successor")


def _left_open(world, holder, *, commands=9):
    """What a node that hung left behind on 2026-12-26: its app commands' runs, a backup's and a SQL task's."""
    for n in range(commands):
        world.store.insert_job_run(JobRun(job_code=f"APP-{n}", level="logging", status="running", message="m", host_name="host-of-node-a",
                                          metadata={"app_command_id": f"APP-{n}", "pid": 9}), lease=holder.token())
    world.store.insert_job_run(JobRun(
        job_code="backup_restore.backup_job.SRV_LOG.log", level="logging", status="RUNNING", message="m", host_name="host-of-node-a",
        claim_key="backup_restore.backup_job.SRV_LOG.log", metadata=run_claim.claim_fields(pid=77, host="host-of-node-a", node="node-a", started="s1")))


def test_the_jobs_a_silent_node_holds_are_what_the_alert_names_with_how_to_free_them(world, monkeypatch):
    """The case that failed: ten of 22 runs were listed, nine of them app commands that held nothing, and the jobs were *12 more*."""
    monkeypatch.setenv("DBABRAIN_NODE_IDENTITY", "node-a")
    holder, standby = _two(world)
    _left_open(world, holder, commands=12)
    world.pass_time(61)
    standby.tick()

    [(level, text)] = [(level, text) for level, text in world.pushed if "is not reporting" in text]
    assert level == "error" and "1 job(s) stand still" in text and "backup_restore.backup_job.SRV_LOG.log" in text
    assert "APP-" not in text and "12 open run(s) of app commands hold nothing" in text
    assert text.index("unlock-worker") < text.index("scheduler-node-gone"), "a node that was restarted waits locked: that first"
    assert "host-of-node-a" in text, "the node by its host too: an identity is 32 letters nobody knows"


def test_they_are_named_again_while_they_are_held_and_no_more_once_they_are_not(world, monkeypatch):
    monkeypatch.setenv("DBABRAIN_NODE_IDENTITY", "node-a")
    holder, _ = _two(world)
    standby = world.keeper("node-c", settings=rule.LeaseSettings(60, 10, 1800, 120, held_runs_again_seconds=900))
    standby.start()
    _left_open(world, holder)
    told = lambda: [text for _level, text in world.pushed if "stand still" in text]
    world.pass_time(61)
    standby.tick()
    for _ in range(8):
        world.pass_time(100)
        standby.tick()
    assert len(told()) == 1, "800 seconds later: not yet"
    world.pass_time(110)
    standby.tick()
    assert len(told()) == 2 and "1 job(s) still stand still" in told()[1]

    world.store.scheduler_node_gone(node="node-a", by="the test", reason="gone")
    world.pass_time(2000)
    standby.tick()
    assert len(told()) == 2, "closed: nothing stands"


def test_a_node_that_states_no_repeat_is_told_once(world, monkeypatch):
    monkeypatch.setenv("DBABRAIN_NODE_IDENTITY", "node-a")
    holder, standby = _two(world)
    _left_open(world, holder)
    for _ in range(4):
        world.pass_time(2000)
        standby.tick()
    assert len([text for _level, text in world.pushed if "stand still" in text]) == 1


def test_a_sql_task_is_named_by_its_number_and_server_and_never_by_its_login(world):
    from dbabrain.lib.sql_task_catalog import run_words

    assert run_words("36|1|ACME-192-0-2-250|sqlserver|HR-PROD|HR|HR_Main|sqlserver_2.250_dba") == "SQL task 36 on ACME-192-0-2-250, database HR_Main"
    assert run_words("7|1|ACME-ORA|oracle|ORCL|||login") == "SQL task 7 on ACME-ORA"
    assert run_words("offload ACME_PG_WAL") == "offload ACME_PG_WAL"


def test_a_standby_closes_its_own_run_whose_process_is_proven_gone(world, monkeypatch):
    holder, standby = _two(world)
    monkeypatch.setenv("DBABRAIN_NODE_IDENTITY", "node-a")
    log_id = world.store.insert_job_run(JobRun(
        job_code="backup_restore.backup_job.SRV_FULL.full", level="logging", status="RUNNING", message="m",
        host_name="host-of-node-a", claim_key="backup_restore.backup_job.SRV_FULL.full",
        metadata=run_claim.claim_fields(pid=77, host="host-of-node-a", node="node-a", started="s1")))
    from dbabrain.jobs import scheduler_lease as keeper_module
    monkeypatch.setattr(keeper_module.process_liveness, "is_pid_alive", lambda _pid: False)
    monkeypatch.setattr(keeper_module.process_liveness, "process_start_marker", lambda _pid: None)

    world.pass_time(61)
    standby.tick()                    # node-b holds the lease
    holder.tick()                     # node-a stands by now, and looks at its own open runs

    with world.store.connect() as conn:
        row = conn.execute("SELECT status, message FROM job_runs WHERE log_id = ?", (log_id,)).fetchone()
    # Closed in the row's own spelling: a backup entry's row says its status in capitals.
    assert row["status"] == "TIMEOUT" and "Closed by its own node while it stands by" in row["message"]
    assert any("closed 1 of its own run(s)" in text for _level, text in world.pushed)


def _own_catalog_run_left_open(world):
    """An offload node-a's process (pid 77) started and never ended. The catalog dates its rows by the wall
    clock, so its start is a day the wall clock has long passed."""
    from dbabrain.db.backup_catalog import BackupCatalogStore

    catalog = BackupCatalogStore(world.store.target)
    run_id = catalog.start_restore_run(
        started_at="2026-12-20T03:00:30Z", action="offload", restore_id="ACME_PG_WAL", source_server_id="S",
        target_server_id="R", copy_max_retry=3, phase="copying", node_host="host-of-node-a",
        point_in_time="2026-12-20T03:00:00Z", claim_pid=77, claim_node="node-a", claim_started="s1")
    return catalog, run_id


def test_a_standby_closes_its_own_catalog_run_whose_process_is_proven_gone(world, monkeypatch):
    # An open run of an entry refuses the next run of it: left open on the node that lost the lease, the
    # new holder would never offload that entry again.
    holder, standby = _two(world)
    catalog, run_id = _own_catalog_run_left_open(world)
    from dbabrain.jobs import scheduler_lease as keeper_module
    monkeypatch.setattr(keeper_module.process_liveness, "is_pid_alive", lambda _pid: False)
    monkeypatch.setattr(keeper_module.process_liveness, "process_start_marker", lambda _pid: None)

    world.pass_time(61)
    standby.tick()                    # node-b holds the lease
    holder.tick()                     # node-a stands by, and looks at its own open runs

    assert catalog.open_restore_runs() == []
    with catalog.connect() as conn:
        row = conn.execute("SELECT phase, error_text FROM restore_runs WHERE restore_run_id = ?",
                           (run_id,)).fetchone()
    assert row["phase"] == "error" and "Closed by its own node while it stands by" in row["error_text"]


def test_a_holder_leaves_another_nodes_catalog_run_open_and_says_so_once(world, monkeypatch):
    holder, standby = _two(world)
    catalog, run_id = _own_catalog_run_left_open(world)
    from dbabrain.jobs import scheduler_lease as keeper_module
    monkeypatch.setattr(keeper_module.process_liveness, "is_pid_alive", lambda _pid: False)

    world.pass_time(61)
    standby.tick()                    # node-b holds the lease; node-a is silent
    world.pass_time(10)
    standby.tick()

    assert [row["restore_run_id"] for row in catalog.open_restore_runs()] == [run_id]
    said = [text for _level, text in world.pushed if "Node node-a (host host-of-node-a) is not reporting" in text]
    assert len(said) == 1 and f"offload ACME_PG_WAL, since 2026-12-20T03:00:30Z (restore_runs {run_id})" in said[0] and "scheduler-node-gone" in said[0]


def test_a_catalog_run_that_cannot_be_closed_does_not_stop_the_node_standing_by(world, monkeypatch):
    holder, standby = _two(world)
    catalog, run_id = _own_catalog_run_left_open(world)
    from dbabrain.db.backup_catalog import BackupCatalogStore
    from dbabrain.jobs import scheduler_lease as keeper_module
    monkeypatch.setattr(keeper_module.process_liveness, "is_pid_alive", lambda _pid: False)
    monkeypatch.setattr(keeper_module.process_liveness, "process_start_marker", lambda _pid: None)

    def refused(_self, _run_id, *, error_text):
        raise RuntimeError("an end before the run's start")

    monkeypatch.setattr(BackupCatalogStore, "close_ended_restore_run", refused)

    world.pass_time(61)
    standby.tick()
    holder.tick()                     # must not raise: the pass of a standby goes on
    world.pass_time(10)
    holder.tick()

    assert _planned(holder) == ["APP-WEBHOST"]
    assert [row["restore_run_id"] for row in catalog.open_restore_runs()] == [run_id]
    not_closed = world.events("app.daemon.lease.own_run_not_closed")
    assert len(not_closed) == 1 and "an end before the run's start" in not_closed[0]["reason"]


def test_a_standby_never_closes_a_run_its_daemon_still_watches_or_one_that_is_alive(world, monkeypatch):
    holder, standby = _two(world)
    log_id = world.store.insert_job_run(JobRun(
        job_code="APP-BACKUP-RESTORE", level="logging", status="running", message="m", host_name="host-of-node-a",
        metadata={"app_command_id": "APP-BACKUP-RESTORE", "pid": 77,
                  **run_claim.claim_fields(pid=77, host="host-of-node-a", node="node-a", started="s1")}),
        lease=holder.token())
    from dbabrain.jobs import scheduler_lease as keeper_module
    monkeypatch.setattr(keeper_module.process_liveness, "is_pid_alive", lambda _pid: False)
    monkeypatch.setattr(keeper_module.process_liveness, "process_start_marker", lambda _pid: None)

    world.pass_time(61)
    standby.tick()
    holder.tick(tracked_run_ids=[log_id])

    assert [int(run["log_id"]) for run in world.store.fetch_running_job_runs()] == [log_id]


# --------------------------------------------------------------------------- #
# A record that does not say where it runs
# --------------------------------------------------------------------------- #
def test_a_command_that_leaves_its_placement_out_is_not_scheduled_and_says_which_field(world):
    alone = world.keeper("node-a")
    alone.start()
    alone.tick()
    unstated = SimpleNamespace(app_command_id="APP-MINE", on_standby=None, beside_another_node=False,
                               placement_unstated=("on_standby",), timeout_disabled=False)

    assert _planned(alone, [unstated, COMMANDS[0]]) == ["APP-METRICS"]
    assert _planned(alone, [unstated, COMMANDS[0]]) == ["APP-METRICS"]

    refused = world.events("app.daemon.command.placement_unstated")
    assert len(refused) == 1, "said once, not every pass"
    assert "APP-MINE does not state on_standby" in refused[0]["reason"]
    assert "upgrade-config" in refused[0]["reason"]
    assert any(level == "error" and "APP-MINE" in text for level, text in world.pushed)


# --------------------------------------------------------------------------- #
# Two daemons that must not both report
# --------------------------------------------------------------------------- #
def test_a_second_daemon_on_one_runtime_folder_is_refused_and_told_which_file_is_shared(world, tmp_path):
    """Two containers that mount one runtime/ read one node_identity: the second is refused, naming it."""
    shared = str(tmp_path / "tool_root" / "runtime" / "node_identity")
    first = world.keeper("node-a", host="container-1", identity_file=shared)
    first.start()
    first.tick()
    second = world.keeper("node-a", host="container-2", identity_file=shared)
    world.on_sleep = lambda: world.store.scheduler_node_report(node="node-a", instance=first.instance)

    with pytest.raises(lease_store.NodeIdentityShared) as refusal:
        second.start()

    text = str(refusal.value)
    assert shared in text, "the operator is told which file the two daemons read"
    assert "two containers that mount one runtime/ folder" in text
    assert "host container-1" in text and "Nothing was started here" in text
    assert world.store.scheduler_node("node-a")["daemon_instance"] == first.instance, "the first daemon's report stands"
    assert isinstance(refusal.value, errors.Refused)


def test_the_first_daemon_stops_too_when_a_twin_took_its_report(world):
    """Started within the same second, neither saw the other at its start: the report itself catches it."""
    first = world.keeper("node-a", host="container-1")
    first.start()
    first.tick()
    world.store.scheduler_node_register(node="node-a", host="container-2", pid=1, instance="the-twin",
                                        version="2.7.0", node_role="worker", lease_seconds=60)
    world.pass_time(10)

    with pytest.raises(daemon._DaemonStopped):
        daemon.keep_the_lease(first, store=world.store, logger=None, running_commands={})


def test_a_daemon_that_died_without_a_word_costs_its_successor_one_lease_and_no_more(world):
    dead = world.keeper("node-a")
    dead.start()
    dead.tick()                       # ...and is killed: no stop, no release

    successor = world.keeper("node-a")
    successor.start()

    # Quiet for more than the node's own lease_seconds (60), looked at once per renew_seconds (10): the
    # one age a sign of life may have anywhere, and no number of the keeper's own.
    assert world.seconds == 70
    assert world.events("app.daemon.lease.waiting_for_earlier_daemon")
    successor.tick()
    assert successor.holds() and successor.number == 1, "its own lease, taken back - no other node was involved"


def test_two_nodes_under_one_host_name_are_refused(world):
    """A copied compose file gave both containers one `hostname:` - a pid would be judged across them."""
    first = world.keeper("node-a", host="dbabrain")
    first.start()
    first.tick()
    second = world.keeper("node-b", host="dbabrain")

    with pytest.raises(lease_store.NodeHostShared) as refusal:
        second.start()

    assert "node-a is reporting under the host name dbabrain too" in str(refusal.value)
    assert "hostname:" in str(refusal.value)
    assert world.store.scheduler_node("node-b") is None, "refused before it reported anything"


def test_a_host_name_left_by_a_node_that_no_longer_reports_is_free(world):
    first = world.keeper("node-a", host="dbabrain")
    first.start()
    first.tick()
    world.pass_time(61)               # node-a is silent for a lease

    second = world.keeper("node-b", host="dbabrain")
    second.start()

    assert world.store.scheduler_node("node-b")["host_name"] == "dbabrain"


# --------------------------------------------------------------------------- #
# A daemon from before the lease
# --------------------------------------------------------------------------- #
def _old_daemons_run(world, *, at: str) -> None:
    world.store.insert_job_run(JobRun(job_code="APP-METRICS", level="logging", status="done", message="m",
                                      host_name="old-container", metadata={"app_command_id": "APP-METRICS", "pid": 5}))
    with world.store.connect() as conn:
        conn.execute("UPDATE job_runs SET created_at = ? WHERE host_name = 'old-container'", (at,))


def test_a_node_does_not_take_the_lease_beside_a_daemon_that_knows_none(world):
    _old_daemons_run(world, at="2026-12-22T02:59:30Z")
    new = world.keeper("node-b")
    new.start()

    new.tick()

    assert not new.holds() and world.store.scheduler_lease_read()["holder_node"] == ""
    assert _planned(new) == ["APP-WEBHOST"]
    level, text = world.pushed[-1]
    assert level == "warning" and "old-container" in text and "version before 2.7" in text

    world.pass_time(10)
    new.tick()
    assert len(world.pushed) == 1, "said once for that host, not at every renewal"


def test_it_takes_the_lease_one_lease_after_that_daemons_last_run(world):
    _old_daemons_run(world, at="2026-12-22T02:59:30Z")
    new = world.keeper("node-b")
    new.start()
    new.tick()

    world.pass_time(40)               # 03:00:40 - 70 s after the old daemon's last run
    new.tick()

    assert new.holds() and new.number == 1


def test_a_run_by_an_older_daemon_on_this_nodes_own_host_does_not_hold_it_back(world):
    """The first upgrade of the one node there is: yesterday's rows carry no lease number, on this host."""
    world.store.insert_job_run(JobRun(job_code="APP-METRICS", level="logging", status="done", message="m",
                                      host_name="host-of-node-a", metadata={"app_command_id": "APP-METRICS", "pid": 5}))
    with world.store.connect() as conn:
        conn.execute("UPDATE job_runs SET created_at = '2026-12-22T02:59:59Z'")
    upgraded = world.keeper("node-a")
    upgraded.start()

    upgraded.tick()

    assert upgraded.holds()


# --------------------------------------------------------------------------- #
# A pass by hand, and a node that states nothing
# --------------------------------------------------------------------------- #
def test_a_single_pass_takes_a_free_lease_but_never_reports_as_a_node_nor_ends_a_lease(world):
    once = world.keeper("node-a", single_pass=True)
    once.start()
    once.tick()

    assert once.holds()
    assert world.store.scheduler_node("node-a") is None, "`--once` is a pass, not the daemon of its node"

    once.stop()
    assert world.store.scheduler_lease_read()["expires_at"] == "2026-12-22T03:01:00Z", (
        "a daemon of this node may be holding that lease: a pass by hand does not end it")


def test_a_single_pass_beside_the_holder_starts_only_what_every_node_runs(world):
    holder = world.keeper("node-a")
    holder.start()
    holder.tick()
    once = world.keeper("node-b", single_pass=True)
    once.start()

    once.tick()

    assert not once.holds() and _planned(once) == ["APP-WEBHOST"]


def test_a_daemon_whose_node_states_no_lease_refuses_to_start_naming_the_block(tmp_path):
    config = DbaBrainConfig(sqlite_path=tmp_path / "dbabrain.sqlite", log_dir=tmp_path / "logs",
                            runtime_dir=tmp_path / "runtime", node_role="worker")
    assert config.store.scheduler_lease is None

    with pytest.raises(rule.LeaseNotConfigured, match="store_config.json states no scheduler_lease block"):
        LeaseKeeper.for_daemon(config=config, store=DbaBrainStore(tmp_path / "dbabrain.sqlite"), node="node-a",
                               source="data/store_config.json")


def test_a_daemon_without_a_node_identity_refuses_to_start(world):
    with pytest.raises(errors.NotConfigured, match="this node has no identity"):
        world.keeper("")


# --------------------------------------------------------------------------- #
# The scan itself
# --------------------------------------------------------------------------- #
class _Child:
    """A started process that never ends by itself."""

    next_pid = 7000

    def __init__(self, *_args, **kwargs) -> None:
        _Child.next_pid += 1
        self.pid = _Child.next_pid
        self.returncode = None
        self.env = kwargs.get("env") or {}

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def terminate(self):
        self.returncode = -15

    kill = terminate


def _record(command_id, *, on_standby, beside=False, timeout=600):
    return whole("app_command", {
        "app_command_id": command_id, "app_code": command_id, "app_name": command_id.lower(),
        "display_name": command_id, "command_text": "python -c \"print('ok')\"", "working_dir": ".",
        "active": True, "node_role": "all", "log_scope": "app", "run_mode": "sync", "max_parallel": 1,
        "on_standby": on_standby, "beside_another_node": beside,
        "time_window": {"repeat_interval": 60, "retry_interval": 30, "timeout": timeout}})


@pytest.fixture
def estate(world, tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (data / "app_commands.json").write_text(json.dumps({"app_commands": [
        _record("APP-METRICS", on_standby=False), _record("APP-BACKUP-RESTORE", on_standby=False, beside=True),
        _record("APP-WEBHOST", on_standby=True, timeout=0)]}), encoding="utf-8")
    started: list[_Child] = []
    stopped: list[int] = []

    def spawn(*args, **kwargs):
        child = _Child(*args, **kwargs)
        started.append(child)
        return child

    monkeypatch.setattr(daemon.subprocess, "Popen", spawn)
    monkeypatch.setattr(daemon, "child_start_marker", lambda _pid: "marker")
    monkeypatch.setattr(daemon, "stop_process_tree", lambda pid, **_kwargs: stopped.append(pid))
    config = DbaBrainConfig(sqlite_path=world.path, log_dir=tmp_path / "logs", runtime_dir=tmp_path / "runtime",
                            node_role="worker")

    def scan(keeper, running):
        daemon.run_scheduler_scan(config=config, store=world.store, data_dir=data, logger=None,
                                  running_commands=running, lease=keeper)
        return {one.app_command.app_command_id for one in running.values()}

    return SimpleNamespace(scan=scan, started=started, stopped=stopped, data=data)


def _rows(world):
    with world.store.connect() as conn:
        return [(row["job_code"], row["status"], json.loads(row["metadata_json"] or "{}"))
                for row in conn.execute("SELECT job_code, status, metadata_json FROM job_runs ORDER BY log_id")]


def test_the_scan_of_a_single_node_starts_every_command_under_its_lease(world, estate):
    alone = world.keeper("node-a")
    alone.start()

    assert estate.scan(alone, {}) == {"APP-METRICS", "APP-BACKUP-RESTORE", "APP-WEBHOST"}

    numbers = {code: metadata["lease_number"] for code, _status, metadata in _rows(world)}
    assert numbers == {"APP-METRICS": 1, "APP-BACKUP-RESTORE": 1, "APP-WEBHOST": 0}, (
        "0 is a command every node runs: the lease never stops it")
    leased = [child.env.get(rule.ENV_VAR) for child in estate.started]
    assert leased.count("1:node-a") == 2 and leased.count(None) == 1, (
        "a child of the lease holder is told its lease; the console is told none")


def test_the_scan_of_a_standby_starts_the_console_and_no_work(world, estate):
    holder, standby = world.keeper("node-a"), world.keeper("node-b")
    holder.start()
    holder.tick()
    standby.start()

    running: dict = {}
    assert estate.scan(standby, running) == {"APP-WEBHOST"}
    world.pass_time(120)              # every interval has passed again; the holder renewed meanwhile
    holder._next_tick = None
    holder.tick()
    assert estate.scan(standby, running) == {"APP-WEBHOST"}

    assert [code for code, _status, _metadata in _rows(world)] == ["APP-WEBHOST"]
    assert len(estate.started) == 1, "one process on the standby: its console - no batch, no scan, no poller"


def test_a_start_the_store_refuses_is_not_a_run_and_its_child_is_stopped(world, estate):
    """The frozen holder, end to end: its pass believed the lease, the store did not."""
    holder, standby = world.keeper("node-a"), world.keeper("node-b")
    holder.start()
    holder.tick()
    standby.start()
    world.seconds += 61               # the store's clock alone: the holder was frozen and its own clock stood
    world._stamp()
    standby.tick()
    assert standby.holds() and holder.holds(), "the old holder has not learned it yet - this is the window"

    holder._next_tick = world.mono + 999   # its renewal is not due: the pass goes straight to starting
    started = estate.scan(holder, {})

    assert started == {"APP-WEBHOST"}, "only the command every node runs was started"
    assert len(estate.stopped) == 1, "the child spawned for the refused run was stopped"
    assert len(estate.started) == 2, (
        "one refusal is enough: the second command of the holder was not even spawned - the console was")
    assert not holder.holds(), "it asks the store before it starts anything else"
    not_started = [(code, status) for code, status, _metadata in _rows(world) if code != "APP-WEBHOST"]
    assert all(status != "running" for _code, status in not_started)
    assert world.store.scheduler_lease_read()["holder_node"] == "node-b"
