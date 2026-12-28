"""One collect process runs pass after pass while there is work, for no longer than its node states - and not one more.

Why it matters: a collect pass on a busy estate ends with the next metrics already due. Its process ended all the same,
its `metric-batch` processes with it, and the scheduler started them all again: 6.9 of them a pass and 118 a minute on
the worker, each an interpreter, the tool and a driver. Now the process begins the next pass itself.

What a reader of the store sees must be what a process a pass gave: every pass its own run row, every due metric
collected and none twice, the node's files read afresh. And the process ends - at the seconds the node states, when
nothing is due, when the scheduler would start no other - taking what it kept with it, also when it is killed.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from tests.metrics.test_a_collect_pass_from_the_nodes_files_to_its_rows_through_kept_processes import (
    HOST, STATED, STATUS, Node)

from dbabrain.db.store import DbaBrainStore
from dbabrain.lib import app_schedule, app_timeout, process_liveness, scheduler_lease
from dbabrain.metrics import batch, cli
from dbabrain.metrics.definitions import BatchWorkers

COMMAND = "APP-METRICS"


# --------------------------------------------------------------------------- the process, whole
class Scheduled(Node):
    """The node of the pass's own test, with the scheduler's side beside it: `app_commands.json`, the lease, and the
    command started as the daemon starts it - a process of its own, told its command and its lease."""

    def __init__(self, estate, monkeypatch, servers: int) -> None:
        super().__init__(estate, monkeypatch, servers)
        estate.write("app_commands.json", {"app_commands": [{
            "app_command_id": COMMAND, "app_code": COMMAND, "app_name": "metrics", "display_name": "Collect",
            "log_scope": "metrics", "working_dir": "tools/dbabrain", "active": True, "node_role": "worker",
            "command_text": "python -m dbabrain.metrics.cli --config config.json collect", "sort_order": 2,
            "run_mode": "async", "max_parallel": 4, "on_standby": False, "beside_another_node": False, "note": "",
            "time_window": {"from_hour": 0, "to_hour": 23, "repeat_interval": 1, "retry_interval": 60, "timeout": 2400}}]})
        (estate.root / "config.json").write_text(json.dumps(
            {"log_dir": "logs", "runtime_dir": "runtime", "sqlite_path": str(self.db), "node_role": "worker"}),
            encoding="utf-8")
        estate.write("store_config.json", {"backend": "sqlite", "sqlite": {"path": str(self.db)}})
        # The host's collector takes a second and a half, so a pass lasts longer than the interval of what it collects:
        # an estate where the next metrics are due when it ends.
        probe = self.scripts / "probe.py"
        probe.write_text("import time\ntime.sleep(1.5)\n" + probe.read_text(encoding="utf-8"), encoding="utf-8")
        self.processes: list[subprocess.Popen] = []
        self.store = DbaBrainStore.from_config(self.config)
        self.lease = self.store.scheduler_lease_take(node="node-a", host="host-a", version="1", lease_seconds=60)

    def due_every(self, seconds: int, *, stays: int) -> None:
        """Every metric due again after ``seconds``; the node's process told to go on for ``stays``."""
        self.catalog({**STATED, "collect_process_seconds": stays})
        path = self.estate.data_dir / "metric_definitions.json"
        catalog = json.loads(path.read_text(encoding="utf-8"))
        for metric in catalog["metrics"]:
            metric["time_window"] = {**metric["time_window"], "repeat_interval": seconds, "retry_interval": seconds}
        path.write_text(json.dumps(catalog), encoding="utf-8")

    def start(self) -> subprocess.Popen:
        environ = {**os.environ, "ACME_MONITOR": "x", "DBABRAIN_NODE_ROLE": "worker", "DBABRAIN_HOME": str(self.estate.root),
                   "PYTHONPATH": os.getcwd(), app_schedule.COMMAND_ID_ENV_VAR: COMMAND,
                   app_timeout.APP_TIMEOUT_ENV_VAR: "2400",
                   scheduler_lease.ENV_VAR: scheduler_lease.LeaseToken("node-a", self.lease["lease_number"]).as_env()}
        environ.pop("DBABRAIN_DATA_DIR", None)
        self.processes.append(subprocess.Popen(
            [sys.executable, "-m", "dbabrain.metrics.cli", "--config", "config.json", "collect"], cwd=self.estate.root,
            env=environ, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8"))
        return self.processes[-1]

    def close(self) -> None:
        for process in self.processes:
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=30)
        super().close()

    def runs(self) -> list[tuple[str, str]]:
        with sqlite3.connect(self.db) as conn:
            return conn.execute("SELECT status, message FROM metric_runs ORDER BY run_id").fetchall()


@pytest.fixture
def node(estate, monkeypatch):
    made = Scheduled(estate, monkeypatch, servers=3)
    yield made
    made.close()


def _until_its_second_pass(node: Scheduled, process: subprocess.Popen) -> None:
    deadline = time.monotonic() + 60
    while len(node.runs()) < 2:
        assert time.monotonic() < deadline and process.poll() is None
        time.sleep(0.1)


def _kept(message: str) -> tuple[int, int]:
    found = re.search(r"metric-batch processes: (\d+) started for (\d+) batch", message)
    return int(found[1]), int(found[2])


def test_one_process_runs_pass_after_pass_with_the_processes_it_keeps_and_ends_on_its_own(node):
    node.due_every(1, stays=6)
    began = time.monotonic()

    process = node.start()
    said, errors = process.communicate(timeout=90)

    assert process.returncode == 0, errors[-800:]
    runs = node.runs()
    assert len(runs) >= 3 and {status for status, _message in runs} == {"DONE"}, runs
    started = [_kept(message)[0] for _status, message in runs]
    assert 1 <= sum(started) <= STATED["batch_workers"], "the processes of the first pass served every other"
    assert started[-1] == 0 and _kept(runs[-1][1])[1] == 4, runs[-1]
    for server in node.servers:
        assert server.asked == len(node.rows(server.server_id, STATUS)) == len(runs), "each pass asked it once"
    assert len(node.rows(HOST, "OS_CPU_USAGE")) == len(runs)
    assert said.count("Metric collect finished") + said.count("run_id") >= len(runs), "each pass is said, as before"
    assert 6 <= time.monotonic() - began < 60, "no pass began after the seconds the node states"


def test_a_process_whose_pass_leaves_nothing_due_ends_with_it(node):
    node.due_every(3600, stays=600)

    process = node.start()
    _said, errors = process.communicate(timeout=60)

    assert process.returncode == 0, errors[-800:]
    assert len(node.runs()) == 1, "the second look found nothing due: no row, and the process went"


def test_a_file_changed_between_two_passes_is_what_the_next_one_reads(node):
    """The catalog says 600 seconds when the process starts and 1 while it runs: it goes by what is there."""
    node.due_every(1, stays=600)
    process = node.start()
    _until_its_second_pass(node, process)

    node.due_every(1, stays=1)
    _said, errors = process.communicate(timeout=60)

    assert process.returncode == 0, errors[-800:]


def test_a_killed_process_leaves_no_kept_process_behind(node):
    node.due_every(1, stays=600)
    process = node.start()
    _until_its_second_pass(node, process)
    tree = process_liveness._windows_tree if os.name == "nt" else process_liveness._posix_tree
    children = [pid for pid in tree(process.pid) if pid != process.pid]
    assert children, "the process keeps some while it runs"

    process.kill()
    process.communicate(timeout=30)

    deadline = time.monotonic() + 30
    while any(process_liveness.is_pid_alive(pid) for pid in children):
        assert time.monotonic() < deadline, "a kept process outlived the process that kept it"
        time.sleep(0.1)


# --------------------------------------------------------------------------- when it goes on, and when not
def _summary(**changes):
    return SimpleNamespace(**{"run_id": 1, "target_count": 1, "longest_timeout": 1800, **changes})


@pytest.fixture
def asked(monkeypatch):
    """The questions of `_goes_on` answered yes; each test takes one back."""
    monkeypatch.setattr(cli, "load_batch_workers", lambda: BatchWorkers(4, 200, 5, 60))
    monkeypatch.setattr(cli.another_pass, "refusal", lambda *_a, **_kw: "")
    monkeypatch.setattr(app_timeout, "PROCESS_STARTED", time.monotonic() - 10)
    monkeypatch.setenv(app_timeout.APP_TIMEOUT_ENV_VAR, "2400")
    return monkeypatch


def _goes_on(**changes) -> bool:
    return cli._goes_on(SimpleNamespace(), _summary(**changes), datetime.now(timezone.utc))


def test_it_goes_on_within_the_nodes_seconds(asked):
    assert _goes_on() is True


def test_it_ends_at_the_nodes_seconds(asked):
    asked.setattr(app_timeout, "PROCESS_STARTED", time.monotonic() - 60)

    assert _goes_on() is False


def test_it_ends_where_the_scheduler_would_start_no_other(asked):
    asked.setattr(cli.another_pass, "refusal", lambda *_a, **_kw: "the lease is the other node's")

    assert _goes_on() is False


def test_it_ends_with_its_pass_done_when_the_store_cannot_be_asked(asked):
    asked.setattr(cli.another_pass, "refusal", lambda *_a, **_kw: (_ for _ in ()).throw(ConnectionError("gone")))

    assert _goes_on() is False


def test_it_begins_no_pass_that_could_not_give_the_slowest_metric_its_time(asked):
    """The scheduler stops the process at its command's timeout, counted from its start. A fragmentation scan of 1800 s
    begun 650 s into a command of 2400 would be cut; a process of its own would have let it finish."""
    asked.setattr(cli, "load_batch_workers", lambda: BatchWorkers(4, 200, 5, 3600))
    asked.setattr(app_timeout, "PROCESS_STARTED", time.monotonic() - 590)
    assert _goes_on() is True

    asked.setattr(app_timeout, "PROCESS_STARTED", time.monotonic() - 650)
    assert _goes_on() is False


def _collect_with(monkeypatch, tmp_path, argv: list[str], summaries: list) -> int:
    """``metrics.cli collect`` over passes that answer ``summaries``; the number of passes it ran."""
    ran: list = []

    def collect_metrics(**kwargs):
        ran.append(kwargs)
        return summaries[len(ran) - 1]

    monkeypatch.setattr(cli, "collect_metrics", collect_metrics)
    monkeypatch.setattr(cli, "_goes_on", lambda *_a: len(ran) < len(summaries))
    monkeypatch.setattr(cli, "log_event", lambda *_a, **_kw: None)
    monkeypatch.setattr(cli, "_print_collect_summary", lambda _summary: None)
    monkeypatch.setattr(cli, "load_config", lambda _path: SimpleNamespace())
    monkeypatch.setattr(cli, "resolve_config_path", lambda *_a: tmp_path / "config.json")
    monkeypatch.setattr(cli, "_resolve_target_id_arg", lambda **kw: kw["target_id"] or kw["target_ip"])
    assert cli._collect(cli.parse_args(["collect", *argv]), config=SimpleNamespace(), logger=None) == 0
    return len(ran)


def _ran(run_id):
    return SimpleNamespace(**{name: 0 for name in (
        "metric_count", "executed_count", "skipped_interval_count", "skipped_claimed_count", "disabled_count",
        "result_count", "ok_count", "error_count", "warning_count", "critical_count", "no_data_count",
        "duration_seconds")}, run_id=run_id, target_count=3, unreachable="")


def test_a_pass_that_ran_nothing_is_the_last(monkeypatch, tmp_path):
    assert _collect_with(monkeypatch, tmp_path, [], [_ran(1), _ran(2), _ran(None), _ran(4)]) == 3


@pytest.mark.parametrize("argv", [["--metric-code", "OS_CPU_USAGE"], ["--target-id", "A"], ["--target-ip", "192.0.2.7"],
                                  ["--force"], ["--dry-run"], ["--test-run", "--target-id", "A"]])
def test_a_collection_somebody_named_is_one_pass(monkeypatch, tmp_path, argv):
    assert _collect_with(monkeypatch, tmp_path, argv, [_ran(1), _ran(2)]) == 1


# --------------------------------------------------------------------------- the processes it keeps
class _Opened:
    """What `transport.standing` would hold open, as far as a pass asks: how often, and whether it was closed."""

    all: list = []

    def __init__(self, workers: BatchWorkers) -> None:
        self.workers, self.closed = workers, False
        self.all.append(self)

    def report(self) -> dict:
        return {"command": "metric-batch", "started": 2, "served": 5, "ended": {}, "detail": {}}

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def opened(monkeypatch):
    monkeypatch.setattr(_Opened, "all", [])
    monkeypatch.setattr(batch, "keep", _Opened)
    return _Opened.all


def test_the_next_pass_is_handed_what_the_one_before_opened(opened):
    processes = batch.Processes()
    processes.for_pass(BatchWorkers(4, 200, 5, 60))
    processes.for_pass(BatchWorkers(4, 200, 5, 90))

    assert len(opened) == 1 and not opened[0].closed, "how long the process goes on is no number of theirs"
    assert processes.report()["served"] == 0, "counted from the pass that asks"


def test_a_number_changed_in_the_nodes_file_closes_them_and_opens_others(opened):
    processes = batch.Processes()
    processes.for_pass(BatchWorkers(16, 200, 5, 60))
    processes.for_pass(BatchWorkers(4, 200, 5, 60))

    assert [one.closed for one in opened] == [True, False] and opened[1].workers.processes == 4


def test_a_pass_that_fails_takes_them_with_it(opened, monkeypatch):
    def collect_metrics(*, processes, **_kwargs):
        processes.for_pass(BatchWorkers(4, 200, 5, 60))
        raise ConnectionError("the store is gone")

    monkeypatch.setattr(cli, "collect_metrics", collect_metrics)

    with pytest.raises(ConnectionError):
        cli._collect(cli.parse_args(["collect"]), config=SimpleNamespace(), logger=None)

    assert [one.closed for one in opened] == [True]
