"""The Telegram workflow and the assistant run pass after pass in one process; backup and restore never do (2.9.0.2).

They run every second or two and mostly find nothing, and each pass was a process: an interpreter and the tool, 33 of
them a minute on the worker. Now the process waits out the interval and begins the next pass itself, as long as the
node states (``process_seconds`` of ``telegram_config.json``) - and where the scheduler would start nothing, it ends. What must stay:
a pass begun late is not cut by the timeout, an error is the scheduler's to try again, and the backup's process is what
it was.
"""

import inspect
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from tests.db.test_a_process_goes_on_only_where_the_scheduler_would_start_another import NODE, OTHER, Node

from dbabrain.db import another_pass
from dbabrain.lib import app_schedule, app_timeout


class Clock:
    """This process's clock: a pass takes ``takes`` seconds, a wait what was asked for."""

    def __init__(self, monkeypatch) -> None:
        self.now, self.waited, self.passes = datetime.now(timezone.utc), [], 0
        clock = self

        class Time(datetime):
            @classmethod
            def now(cls, tz=None):
                return clock.now

        began = self.now
        monkeypatch.setattr(another_pass, "datetime", Time)
        monkeypatch.setattr(another_pass, "time", SimpleNamespace(monotonic=lambda: (clock.now - began).total_seconds()))
        monkeypatch.setattr(app_timeout, "PROCESS_STARTED", 0.0)

    def wait(self, seconds: float) -> None:
        self.waited.append(seconds)
        self.now += timedelta(seconds=seconds)


@pytest.fixture
def node(estate):
    node = Node(estate)
    node.sync = lambda **changes: node.command(**{"run_mode": "sync", "max_parallel": 1, **changes})
    node.sync()
    return node


def _run(node, clock, *, seconds=30, takes=0.4, codes=None, environ=None, between=None):
    def one_pass():
        clock.passes += 1
        clock.now += timedelta(seconds=takes)
        if between:
            between(clock.passes)
        return (codes or {}).get(clock.passes, 0)

    return another_pass.run_passes(one_pass, load_config=lambda: node.config, seconds=lambda _config: seconds,
                                   data_dir=node.estate.data_dir,
                                   environ={**node.environ, app_timeout.APP_TIMEOUT_ENV_VAR: "300"}
                                   if environ is None else environ, sleep=clock.wait)


def test_one_process_runs_a_pass_an_interval_for_the_seconds_its_node_states(node, monkeypatch):
    clock = Clock(monkeypatch)

    assert _run(node, clock) == 0

    assert clock.passes == 30, "a pass a second, as the interval says, for 30 seconds"
    assert clock.waited == [pytest.approx(0.6)] * 29


def test_a_pass_longer_than_its_interval_is_followed_at_once(node, monkeypatch):
    clock = Clock(monkeypatch)
    _run(node, clock, takes=4)

    assert set(clock.waited) == {0.0} and clock.passes == 8


@pytest.mark.parametrize("seconds, changes", [(None, {}), (0, {}), (30, {"run_mode": "async", "max_parallel": 4})])
def test_a_node_that_states_none_and_an_async_command_are_a_process_a_pass(node, monkeypatch, seconds, changes):
    """Beside a waiting process of an async command the scheduler would start the next, and the next."""
    node.sync(**changes)
    clock = Clock(monkeypatch)

    assert _run(node, clock, seconds=seconds) == 0 and clock.passes == 1 and clock.waited == []


def test_a_persons_run_is_one_pass_and_reads_nothing(node, monkeypatch):
    monkeypatch.setattr(another_pass, "load_json_file", lambda *_a: pytest.fail("read the node's commands"))
    clock = Clock(monkeypatch)

    assert _run(node, clock, environ={}) == 0 and clock.passes == 1


def test_an_error_ends_the_process_with_its_code(node, monkeypatch):
    """What follows an error is the scheduler's to decide: it waits the command's retry_interval."""
    clock = Clock(monkeypatch)

    assert _run(node, clock, codes={3: 1}) == 1 and clock.passes == 3


def test_no_pass_is_begun_once_a_tenth_of_the_timeout_is_gone(node, monkeypatch):
    """The scheduler stops the process at the timeout, counted from its start. The assistant's 900 s leave a pass 810
    at the least, the Telegram workflow's 300 leave 270; a node that states more is not given it."""
    node.sync(time_window={"timeout": 100})
    clock = Clock(monkeypatch)
    _run(node, clock, seconds=60, environ={**node.environ, app_timeout.APP_TIMEOUT_ENV_VAR: "100"})

    assert clock.passes == 10


def test_a_command_switched_off_meanwhile_ends(node, monkeypatch):
    clock = Clock(monkeypatch)
    _run(node, clock, between=lambda n: node.sync(active=False) if n == 2 else None)

    assert clock.passes == 2


def test_the_lease_handed_to_the_other_node_ends_it_with_the_pass_it_is_on(node, monkeypatch):
    def hand_over(n):
        if n == 2:
            assert node.store.scheduler_lease_release(node=NODE)
            node.store.scheduler_lease_take(node=OTHER, host="host-b", version="1", lease_seconds=60)

    clock = Clock(monkeypatch)
    _run(node, clock, between=hand_over)

    assert clock.passes == 2


def test_a_store_that_does_not_answer_ends_it_with_its_pass_done(node, monkeypatch):
    clock = Clock(monkeypatch)
    monkeypatch.setattr(another_pass, "refusal", lambda *_a, **_k: (_ for _ in ()).throw(ConnectionError("gone")))

    assert _run(node, clock) == 0 and clock.passes == 1


# --------------------------------------------------------------------------- who runs this way
def test_the_two_commands_of_telegram_do_and_each_pass_reads_its_own_offset(monkeypatch):
    from dbabrain.telegram import cli

    seen = []

    def run(args):
        seen.append((args.command, getattr(args, "offset", None)))
        args.offset = 41     # what one pass read from the file must not be the next one's argument
        return 0

    monkeypatch.setattr(cli, "_run", run)
    monkeypatch.setattr(another_pass, "run_passes", lambda one_pass, **_k: [one_pass(), one_pass()][-1])

    assert cli.main(["run-workflow"]) == 0 and cli.main(["ai-assist"]) == 0
    assert seen == [("run-workflow", None)] * 2 + [("ai-assist", None)] * 2


def test_backup_and_restore_and_the_sql_tasks_start_a_process_a_pass():
    from dbabrain.backup_restore import cli as backup_cli
    from dbabrain.backup_restore import workflow
    from dbabrain.sql_tasks import runner

    for module in (backup_cli, workflow, runner):
        assert "another_pass" not in inspect.getsource(module)


def test_what_is_shipped_goes_on_and_is_given_the_seconds_it_states():
    """The two commands are ``sync`` in the shipped schedule, and their timeouts leave room for the shipped seconds."""
    from pathlib import Path

    import dbabrain
    from dbabrain.common import scaffold

    seconds = scaffold.TELEGRAM_CONFIG["process_seconds"]
    shipped = json.loads((Path(dbabrain.__file__).parent / "jobs" / "catalogue" / "app_commands.json").read_text("utf-8"))
    commands = [app_schedule.parse_app_command(item, log_scope="x")[0] for item in shipped["app_commands"]]
    ours = [command for command in commands if any(word in command.command_text for word in ("run-workflow", "ai-assist"))]

    assert len(ours) == 2
    assert all(not command.run_mode.is_async and seconds <= command.timeout_seconds / 10 for command in ours)


def test_the_assistants_budget_counts_from_the_start_of_its_process(monkeypatch):
    """Its 840 s are inside a timeout of 900 that is counted from there: a pass begun 25 s in has 815."""
    from dbabrain.telegram import ai_assist, cli

    given = {}
    monkeypatch.setattr(ai_assist, "run_ai_assist", lambda **kwargs: given.update(kwargs) or {"ok": True})
    cli._ai_command(SimpleNamespace(command="ai-assist"), None, "config.json")

    assert given["budget_started_at"] == app_timeout.PROCESS_STARTED


def test_a_real_process_of_the_workflow_runs_several_passes_and_ends_by_itself(node):
    """Started as the scheduler starts it, on a node with no bot: every pass says so, and the process says it more than
    once before its seconds are over."""
    import os
    import subprocess
    import sys

    root = node.estate.root
    node.sync(node_role="all")
    (root / "config.json").write_text(json.dumps(
        {"log_dir": "logs", "runtime_dir": "runtime", "sqlite_path": str(root / "store.sqlite3"),
         "telegram": {"enabled": True, "process_seconds": 6}}), encoding="utf-8")
    node.estate.write("store_config.json", {"backend": "sqlite", "sqlite": {"path": str(root / "store.sqlite3")}})

    done = subprocess.run([sys.executable, "-m", "dbabrain.telegram.cli", "--config", "config.json", "run-workflow"],
                          cwd=root, capture_output=True, text=True, timeout=60, env={
                              **os.environ, **node.environ, app_timeout.APP_TIMEOUT_ENV_VAR: "300",
                              "DBABRAIN_DATA_DIR": str(node.estate.data_dir), "PYTHONPATH": os.getcwd()})

    assert done.returncode == 0, done.stderr
    assert 3 <= done.stdout.count('"skipped": true') <= 7, done.stdout
