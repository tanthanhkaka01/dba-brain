"""A process the scheduler started begins another pass only where the scheduler would start one now.

Why it matters: a process that goes on from pass to pass saves the start of the next one, and may cost nothing else. What
ends a command on a node is read by the scheduler before each start - the command switched off, its hours over, its
interval not elapsed, the lease handed to the other node, somebody's "Run now" - and a process that asked none of it
would go on collecting on a node that was told to stop, or beside the node that took over. So each is asked here with the
node's own files and store, and each alone ends it.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from dbabrain.db import another_pass
from dbabrain.db.job_runs import JobRun
from dbabrain.db.run_requests import RunRequestStore
from dbabrain.db.store import DbaBrainStore, utc_now_text
from dbabrain.lib import app_schedule, scheduler_lease
from dbabrain.lib.config import DbaBrainConfig

COMMAND, NODE, OTHER = "APP-METRICS", "node-a", "node-b"


class Node:
    def __init__(self, estate) -> None:
        self.estate = estate
        self.config = DbaBrainConfig(log_dir=estate.root / "logs", runtime_dir=estate.root / "runtime",
                                     sqlite_path=estate.root / "store.sqlite3", node_role="worker")
        self.store = DbaBrainStore.from_config(self.config)
        lease = self.store.scheduler_lease_take(node=NODE, host="host-a", version="1", lease_seconds=60)
        self.environ = {app_schedule.COMMAND_ID_ENV_VAR: COMMAND,
                        scheduler_lease.ENV_VAR: scheduler_lease.LeaseToken(NODE, lease["lease_number"]).as_env()}
        self.command()

    def command(self, **changes) -> None:
        window = {"from_hour": 0, "to_hour": 23, "repeat_interval": 1, "retry_interval": 60, "timeout": 2400,
                  **changes.pop("time_window", {})}
        record = {"app_command_id": COMMAND, "app_code": COMMAND, "app_name": "metrics", "display_name": "Collect",
                  "log_scope": "metrics", "working_dir": "tools/dbabrain", "active": True, "node_role": "worker",
                  "command_text": "python -m dbabrain.metrics.cli --config config.json collect", "sort_order": 2,
                  "run_mode": "async", "max_parallel": 4, "on_standby": False, "beside_another_node": False,
                  "note": "", "time_window": window, **changes}
        self.estate.write("app_commands.json", {"app_commands": [record]})

    def refusal(self, *, began_seconds_ago: float = 9, environ=None) -> str:
        return another_pass.refusal(self.config, data_dir=self.estate.data_dir,
                                    environ=self.environ if environ is None else environ,
                                    pass_started=datetime.now(timezone.utc) - timedelta(seconds=began_seconds_ago))


@pytest.fixture
def node(estate):
    return Node(estate)


def test_a_command_that_is_due_again_on_the_node_that_schedules_goes_on(node):
    assert node.refusal() == ""


@pytest.mark.parametrize(("changes", "why"), [
    ({"active": False}, "is switched off"),
    ({"node_role": "master"}, "is not this node's to run"),
    ({"time_window": {"repeat_interval": 120}}, "is not due again yet: interval not elapsed"),
    ({"time_window": {"repeat_interval": 0}}, "is not due again yet: run-once"),
])
def test_what_would_keep_the_scheduler_from_starting_it_ends_it(node, changes, why):
    node.command(**changes)

    assert why in node.refusal()


def test_a_command_outside_its_hours_ends(node, monkeypatch):
    node.command(time_window={"from_hour": 1, "to_hour": 5})
    monkeypatch.setattr(another_pass, "display_now", lambda: datetime(2026, 12, 23, 5, 30))
    assert node.refusal() == ""

    monkeypatch.setattr(another_pass, "display_now", lambda: datetime(2026, 12, 23, 6, 0))
    assert "outside its allowed hours" in node.refusal()


def test_a_command_taken_out_of_the_file_ends(node):
    node.estate.write("app_commands.json", {"app_commands": []})

    assert node.refusal() == f"app_commands.json holds no {COMMAND}"


def test_a_lease_the_other_node_took_ends_it(node):
    assert node.store.scheduler_lease_release(node=NODE)
    node.store.scheduler_lease_take(node=OTHER, host="host-b", version="1", lease_seconds=60)

    assert "no longer names this node" in node.refusal()


def test_a_lease_this_node_holds_again_under_another_number_ends_it(node):
    """Lost and taken back: the store refuses every claim made under the old number, so must this process."""
    for name in (OTHER, NODE):
        holder = node.store.scheduler_lease_read()["holder_node"]
        assert node.store.scheduler_lease_release(node=holder)
        node.store.scheduler_lease_take(node=name, host="h", version="1", lease_seconds=60)

    assert "under the number this process was started with" in node.refusal()


def test_a_run_somebody_asks_for_ends_it_so_that_the_scheduler_has_a_place_for_it(node):
    RunRequestStore.from_config(node.config).request_run(app_command_id=COMMAND, requested_by="an operator")

    assert "is asked for" in node.refusal()


def test_the_interval_is_counted_from_the_newest_start_of_the_command_whoever_made_it(node):
    """Another process of an async command started a moment ago: the scheduler would start none for the interval."""
    node.command(time_window={"repeat_interval": 30})
    assert node.refusal(began_seconds_ago=40) == ""

    node.store.insert_job_run(JobRun(job_code=COMMAND, level="logging", status="running", message="started",
                                     started_at=utc_now_text(), host_name="host-a", metadata={"claim_node": NODE}))

    assert "is not due again yet" in node.refusal(began_seconds_ago=40)


@pytest.mark.parametrize("missing", [app_schedule.COMMAND_ID_ENV_VAR, scheduler_lease.ENV_VAR])
def test_a_process_the_scheduler_did_not_start_under_its_lease_is_one_pass(node, missing):
    environ = {name: value for name, value in node.environ.items() if name != missing}

    assert "the scheduler did not start this process" in node.refusal(environ=environ)


def test_the_daemon_tells_each_child_which_command_it_is(monkeypatch, tmp_path):
    from dbabrain.jobs import daemon

    handed: dict = {}

    def popen(_text, **kwargs):
        handed.update(kwargs["env"])
        raise OSError("not started: the environment is what is read here")

    monkeypatch.setenv(app_schedule.COMMAND_ID_ENV_VAR, "APP-OF-ANOTHER-DAEMON")
    monkeypatch.setattr(daemon.subprocess, "Popen", popen)
    command, _warnings = app_schedule.parse_app_command(
        {"app_command_id": COMMAND, "command_text": "python -V", "working_dir": "", "active": True}, log_scope="metrics")

    with pytest.raises(OSError):
        daemon.start_app_command(config=SimpleNamespace(log_dir=tmp_path, sqlite_path=None), store=None, data_dir=tmp_path,
                                 logger=None, running_commands={}, app_command=command)

    assert handed[app_schedule.COMMAND_ID_ENV_VAR] == COMMAND
