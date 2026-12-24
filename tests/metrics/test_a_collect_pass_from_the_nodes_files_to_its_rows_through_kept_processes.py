"""A collect pass, from the node's files to the rows it stores - through the `metric-batch` processes it keeps.

Since 2.7.0.34 a pass no longer starts a process for every batch: it keeps a few and hands them its
batches. Every step of that has its own test - the catalog's three numbers, the pass's width, the
processes over their pipes, the command that stays. This file is the path through all of them at
once, because a fault between two steps passes every test of each: the pass could read its numbers
from a file the upgrade never wrote, or keep processes no batch is sent to.

So a node runs here as it does on its schedule. The test writes the node's files
(``metric_definitions.json`` with its ``collection`` block, ``db_instances.json``, ``users.json``)
and runs the collect pass - the real one, which opens real ``metric-batch`` processes and sends them
its batches over their pipes. Only the outermost edge is played:

* **a database server** is a listener of the test's own that refuses every connection and counts
  them - a server that is down, which is one statement's worth of work and the estate's commonest
  batch (``INSTANCE_STATUS``);
* **a host** is this machine, and its collector a script of the test's that answers one row - or,
  told to, never returns.

What is asserted is what a person sees afterwards: the rows in the store, the run's message, how
often each server was asked, and that no process of the pass is still running.
"""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import sys
import threading
import time
from pathlib import Path

import pytest

from dbabrain.common import config_upgrade
from dbabrain.lib import errors, process_liveness
from dbabrain.lib.config import DbaBrainConfig
from dbabrain.metrics import batch, collector, definitions
from dbabrain.metrics.collector import collect_metrics
from dbabrain.transport import standing

pytest.importorskip("pg8000")   # each batch must reach the server that refuses it: the core install has no driver

STATUS, PROBE = "INSTANCE_STATUS", "OS_CPU_USAGE"
HOST = "ACME-127-0-0-1-HOST"
SHIPPED = Path(collector.__file__).parent / "catalogue" / "metric_definitions.json"
STATED = {"max_parallel_servers": 16, "batch_workers": 2, "batch_worker_max_batches": 200,
          "batch_worker_leave_seconds": 5, "collect_process_seconds": 60}

#: The host's collector: one row, as a cmd metric answers - or, while the file beside it says so, a
#: script that never returns (its pid written first, so the test can see what became of it).
COLLECTOR = r'''
import json, os, pathlib, sys, time

here = pathlib.Path(__file__).parent
if (here / "hang").exists():
    (here / "collector.pid").write_text(str(os.getpid()))
    time.sleep(300)
print(json.dumps([{"metric_item": "cpu", "metric_value": "7", "metric_unit": "%", "status": "OK",
                   "message": "CPU 7% busy."}]))
'''


class Server:
    """A database address that refuses every connection the moment it is made, and counts them."""

    def __init__(self, number: int) -> None:
        self.server_id = f"ACME-PG-{number:02d}"
        self._socket = socket.socket()
        self._socket.bind(("127.0.0.1", 0))
        self._socket.listen(16)
        self.port = self._socket.getsockname()[1]
        self.asked = 0
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                connection, _address = self._socket.accept()
            except OSError:
                return
            self.asked += 1
            connection.close()

    def close(self) -> None:
        self._socket.close()


class Node:
    """A node with ``servers`` PostgreSQL servers that are down and one host that answers."""

    def __init__(self, estate, monkeypatch, servers: int) -> None:
        self.estate, self.monkeypatch = estate, monkeypatch
        self.db = estate.root / "store.sqlite3"
        self.config = DbaBrainConfig(log_dir=estate.root / "logs", runtime_dir=estate.root / "runtime",
                                     sqlite_path=self.db)
        self.servers = [Server(number) for number in range(1, servers + 1)]
        self.scripts = estate.root / "collectors"
        self.scripts.mkdir()
        (self.scripts / "probe.py").write_text(COLLECTOR, encoding="utf-8")
        self.started: list[int] = []        # every process the pass started for its batches

        self.catalog(STATED)
        platform = "windows" if os.name == "nt" else "linux"
        estate.db_instances(
            *[estate.instance(server_id=server.server_id, db_instance_name=f"postgresql_{server.server_id}",
                              ip="127.0.0.1", port=server.port, db_type="postgresql", instance_name="",
                              service_name="postgres", database_name="postgres", major_version=16,
                              default_credential_name="monitor",
                              metrics={"enabled": True}) for server in self.servers],
            estate.instance(server_id=HOST, db_instance_name="host_127.0.0.1", ip="127.0.0.1", port=None,
                            db_type="host", instance_name="", service_name="", platform=platform,
                            cmd_access={"enabled": True, "method": "local", "host": "127.0.0.1"},
                            metrics={"enabled": True}))
        estate.write("users.json", {"database_credentials": [
            {"server_id": server.server_id, "db_type": "postgresql", "credentials": [
                {"credential_name": "monitor", "username": "monitor", "password_ref": "ACME_MONITOR",
                 "role": "MONITOR"}]} for server in self.servers]})
        monkeypatch.setenv("ACME_MONITOR", "x")

        # The suite answers `metric-batch` in the test's own process (conftest); here the real
        # processes are the subject, so the real call is put back - and every start is noted.
        monkeypatch.setattr(standing, "run", lambda command, request, **kwargs:
                            standing.kept(command).run(request, **kwargs))
        started, real = self.started, standing.execute

        def execute(spec, *, stay=False):
            result = real(spec, stay=stay)
            if result.process is not None:
                started.append(result.process.pid)
            return result

        monkeypatch.setattr(standing, "execute", execute)

    # -- the node's files --------------------------------------------------------------------- #
    def catalog(self, collection: dict) -> None:
        """``metric_definitions.json``: this ``collection`` block, the shipped ``INSTANCE_STATUS`` and
        a host metric whose collector is the test's script."""
        shipped = json.loads(SHIPPED.read_text(encoding="utf-8"))
        status = next(item for item in shipped["metrics"] if item["metric_code"] == STATUS)
        probe = dict(next(item for item in shipped["metrics"] if item["metric_code"] == PROBE))
        probe["variants"] = [{"platform": platform, "name": f"{platform}_probe",
                              "file": str(self.scripts / "probe.py")} for platform in ("linux", "windows")]
        self.estate.write("metric_definitions.json", {"collection": collection, "metrics": [status, probe]})

    def hangs(self, hangs: bool) -> None:
        """From now on the host's collector never returns - or returns again."""
        marker = self.scripts / "hang"
        marker.touch() if hangs else marker.unlink()

    # -- the job ------------------------------------------------------------------------------ #
    def collect(self):
        return collect_metrics(config=self.config, force=True)

    # -- what a person sees ------------------------------------------------------------------- #
    def rows(self, server_id: str, code: str) -> list[tuple[str, str]]:
        """``(status, message)`` of each stored row of that server's metric, oldest first."""
        with sqlite3.connect(self.db) as conn:
            return [(row[0], row[1] or "") for row in conn.execute(
                "SELECT status, message FROM metric_results WHERE server_id = ? AND metric_code = ? "
                "ORDER BY result_id", (server_id, code))]

    def stored(self) -> int:
        if not self.db.exists():
            return 0
        with sqlite3.connect(self.db) as conn:
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            return sum(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608 - two fixed names
                       for table in ("metric_results", "metric_runs") if table in tables)

    def processes_said(self, summary) -> tuple[int, int]:
        """``(started, batches)`` from the last line of the run's message."""
        line = summary.message.splitlines()[-1]
        assert line.startswith("metric-batch processes: "), summary.message
        words = line.split()
        return int(words[2]), int(words[5])

    def nothing_is_left_running(self) -> bool:
        deadline = time.monotonic() + 20
        while any(process_liveness.is_pid_alive(pid) for pid in self.started):
            if time.monotonic() > deadline:
                return False
            time.sleep(0.05)
        return True

    def close(self) -> None:
        for server in self.servers:
            server.close()


@pytest.fixture
def node(estate, monkeypatch, request):
    path = estate.data_dir / "metric_definitions.json"
    monkeypatch.setattr(collector, "DEFAULT_DATA_DIR", estate.data_dir)
    monkeypatch.setattr(collector, "DEFAULT_DEFINITIONS_PATH", path)
    monkeypatch.setattr(collector, "DEFAULT_OVERRIDES_PATH", estate.data_dir / "metric_importance_overrides.json")
    # Their default path is bound when they are defined: unset, they would read this checkout's data/.
    monkeypatch.setattr(collector, "load_max_parallel_servers", lambda: definitions.load_max_parallel_servers(path))
    monkeypatch.setattr(collector, "load_batch_workers", lambda: definitions.load_batch_workers(path))
    made = Node(estate, monkeypatch, servers=getattr(request, "param", 6))
    yield made
    made.close()


# -- it happens ---------------------------------------------------------------------------------------- #
def test_every_server_is_asked_once_and_its_row_stored_by_fewer_processes_than_batches(node):
    summary = node.collect()

    for server in node.servers:
        [(status, message)] = node.rows(server.server_id, STATUS)
        assert status == "CRITICAL" and message.startswith("Connection failed:"), (server.server_id, message)
        assert server.asked == 1
    assert node.rows(HOST, PROBE) == [("OK", "CPU 7% busy.")]
    started, batches = node.processes_said(summary)
    assert batches == 7, "six servers and a host: seven batches, each answered"
    assert 1 <= started <= 2, "the node states two: no pass has more"
    assert len(node.started) == started, "and what the message says is what was started"
    assert node.nothing_is_left_running()


@pytest.mark.parametrize("node", [4], indirect=True)
def test_a_node_that_states_one_process_gets_every_batch_through_that_one(node):
    node.catalog({**STATED, "batch_workers": 1})

    summary = node.collect()

    assert node.processes_said(summary) == (1, 5)
    assert [server.asked for server in node.servers] == [1, 1, 1, 1]
    assert node.rows(HOST, PROBE) == [("OK", "CPU 7% busy.")]
    assert len(node.started) == 1 and node.nothing_is_left_running()


# -- the next pass ------------------------------------------------------------------------------------- #
@pytest.mark.parametrize("node", [3], indirect=True)
def test_the_next_pass_asks_every_server_again_with_processes_of_its_own(node):
    node.collect()
    first = list(node.started)
    assert node.nothing_is_left_running(), "the first pass took its processes with it"

    summary = node.collect()

    assert [server.asked for server in node.servers] == [2, 2, 2]
    assert [len(node.rows(server.server_id, STATUS)) for server in node.servers] == [2, 2, 2]
    assert node.rows(HOST, PROBE) == [("OK", "CPU 7% busy."), ("OK", "CPU 7% busy.")]
    started, batches = node.processes_said(summary)
    assert batches == 4 and len(node.started) == len(first) + started, "nothing was kept from the pass before"
    assert node.nothing_is_left_running()


# -- it must not happen -------------------------------------------------------------------------------- #
@pytest.mark.parametrize("node", [3], indirect=True)
def test_a_node_whose_catalog_states_no_number_collects_nothing_until_the_upgrade_step_wrote_them(node):
    """The file of a node from before 2.7.0.34. The pass does not pick a number for it and does not
    go back to a process a batch: it says which field, and nothing is asked, started or stored.
    ``upgrade-config`` step ``batch-workers`` writes them, and the next pass collects."""
    node.catalog({"max_parallel_servers": 16})

    with pytest.raises(errors.NotConfigured) as refused:
        node.collect()

    assert ("collection.batch_workers or collection.batch_worker_max_batches or "
            "collection.batch_worker_leave_seconds") in str(refused.value)
    assert '"steps": ["batch-workers"]' in str(refused.value), "the message names the step that writes them"
    assert [server.asked for server in node.servers] == [0, 0, 0], "no server was asked"
    assert node.started == [], "no process was started - not a kept one, not one a batch"
    assert node.stored() == 0, "no row and no run"

    config_upgrade.upgrade({"data_dir": str(node.estate.data_dir), "steps": ["batch-workers"], "dry_run": False})
    summary = node.collect()

    shipped = json.loads(SHIPPED.read_text(encoding="utf-8"))["collection"]
    assert definitions.load_batch_workers(node.estate.data_dir / "metric_definitions.json") == (
        16, shipped["batch_worker_max_batches"], shipped["batch_worker_leave_seconds"],
        shipped["collect_process_seconds"]), (
        "as many as the pass ran batches at once before the upgrade; the others as the shipped catalog states")
    assert node.processes_said(summary)[1] == 4
    assert [server.asked for server in node.servers] == [1, 1, 1]
    assert node.rows(HOST, PROBE) == [("OK", "CPU 7% busy.")]


# -- it fails ------------------------------------------------------------------------------------------ #
@pytest.mark.parametrize("node", [3], indirect=True)
def test_a_host_whose_batch_stops_answering_costs_its_own_row_and_the_rest_are_stored(node, monkeypatch):
    """The collector never returns, and the pass's bound on a batch - shortened here to seconds, the
    one clock this file plays - passes. That batch's metric is a failure that says so; the process
    it hung in and the script are ended; every other server's row is stored; and the next pass,
    the host answering again, is as if nothing had happened."""
    node.hangs(True)
    monkeypatch.setattr(batch, "_batch_timeout", lambda items: 4)

    summary = node.collect()

    [(status, message)] = node.rows(HOST, PROBE)
    assert status != "OK"
    assert "metric-batch did not answer: metric-batch ran past its deadline of 4s and was stopped" in message
    for server in node.servers:
        [(status, message)] = node.rows(server.server_id, STATUS)
        assert status == "CRITICAL" and message.startswith("Connection failed:")
        assert server.asked == 1, "no batch was sent twice for the one that hung"
    assert summary.message.splitlines()[-1].endswith(
        f"ended before the pass closed: 1 - {standing.ENDED_DEADLINE}"), summary.message
    hung = int((node.scripts / "collector.pid").read_text())
    assert node.nothing_is_left_running(), "the process the batch hung in outlived the pass"
    deadline = time.monotonic() + 20
    while process_liveness.is_pid_alive(hung):
        assert time.monotonic() < deadline, "the collector script it had started was left running"
        time.sleep(0.05)

    node.hangs(False)
    node.collect()

    assert node.rows(HOST, PROBE)[-1] == ("OK", "CPU 7% busy.")
    assert [server.asked for server in node.servers] == [2, 2, 2]
    assert node.nothing_is_left_running()
