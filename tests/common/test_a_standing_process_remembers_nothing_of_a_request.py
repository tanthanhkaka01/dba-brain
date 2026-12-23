"""A process that stays must not remember: what one request did is not there for the next.

Until 2.7.0.34 every ``metric-batch`` was a process of its own, and the end of the process cleaned up
after it: a ContextVar, a changed environment, a thread still waiting on a host, a working directory,
all gone with it. A standing process (``common/cli_standing.py``) answers request after request, for
different targets, so each of those has to be given back by hand - or the process has to say it must
not be asked again, and its owner ends it. This file holds that, against a real process over real
pipes, with a stand-in command that does to its process whatever the request names:

* a request runs in a copy of the process's first context;
* the environment, the working directory and the socket default timeout are put back after every
  request, and a request that changed one retires the process - the reason names the variable and
  never its value, which may be a password;
* a thread a request leaves running retires the process;
* a script a request starts reads the end of stdin, never the next request, and what it prints
  never lands in an answer;
* a request is a whole line: one its owner did not finish writing is never run;
* when the owner goes away in the middle of a request, the process ends what it started and itself;
* **a metric does not read the store** (the operator, 2026-12-22): the rows of dbabrain's own store
  that a metric declares (``store_reads``) are read by the engine and handed over in the batch's
  request. The process that stays opens no connection to the store - the real ``metric-batch``, in a
  node's folder whose ``store_config.json`` names one - and the rows handed to one batch are not there
  for the next.
"""

from __future__ import annotations

import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from dbabrain.common import cli_standing
from dbabrain.lib import process_liveness
from dbabrain.lib.store_reads import HANDOVER_ENV

REPO = Path(__file__).resolve().parents[2]

#: A command's standing form around an ``answer`` that does what the request says to its own process.
PROBE = r'''
import contextvars, os, socket, subprocess, sys, threading, time

from dbabrain.common import cli_standing
from dbabrain.lib import response

SEEN = contextvars.ContextVar("seen", default="nothing")


def answer(request):
    do = request.get("do", "")
    data = {"context": SEEN.get(), "left": os.environ.get("PROBE_LEFT", ""),
            "kept": os.environ.get("PROBE_KEPT", ""), "cwd": os.getcwd(),
            "socket_timeout": socket.getdefaulttimeout(), "echo": request.get("echo")}
    SEEN.set("set by the request before")
    if do == "set-env":
        os.environ["PROBE_LEFT"] = request["value"]
    if do == "drop-env":
        del os.environ["PROBE_KEPT"]
    if do == "chdir":
        os.chdir(request["path"])
    if do == "socket-timeout":
        socket.setdefaulttimeout(3.5)
    if do == "leave-a-thread":
        threading.Thread(target=time.sleep, args=(60,), name="left-by-a-request", daemon=True).start()
    if do == "finish-a-thread":
        thread = threading.Thread(target=time.sleep, args=(0.01,))
        thread.start()
        thread.join()
    if do == "start-a-script":
        # Nothing redirected: the script gets this process's descriptors 0, 1 and 2, as a metric's does.
        subprocess.run([sys.executable, "-c",
                        "import sys; read = sys.stdin.read(); print('printed by the script');"
                        f" open({request['path']!r}, 'w').write(repr(read))"], check=True)
    if do == "touch":
        open(request["path"], "w").close()
    if do == "raise":
        raise PermissionError("the driver said no")
    if do == "start-a-script-and-wait":
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        with open(request["path"], "w") as handle:
            handle.write(str(child.pid))
        time.sleep(120)
    return response.ok("probe", message="done", data=data)


sys.exit(cli_standing.serve("probe", answer))
'''


class _Process:
    """One standing process, asked by hand: a line in, the answer and the state line out."""

    def __init__(self, tmp_path: Path, *, source: str = PROBE, args: tuple[str, ...] = (), cwd: Path = REPO,
                 node: dict[str, str] | None = None) -> None:
        script = tmp_path / "probe.py"
        script.write_text(source, encoding="utf-8")
        env = {**os.environ, "PYTHONPATH": str(REPO), "PROBE_KEPT": "from the start", **(node or {})}
        env.pop("PROBE_LEFT", None)
        self.process = subprocess.Popen([sys.executable, str(script), *args], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd, env=env)
        self._lines: queue.Queue[bytes] = queue.Queue()
        self._stderr: list[bytes] = []
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=lambda: self._stderr.append(self.process.stderr.read()), daemon=True).start()
        self.hello = json.loads(self.line())["standing"]

    def _read(self) -> None:
        for line in self.process.stdout:
            self._lines.put(line)
        self._lines.put(b"")

    def line(self, within: float = 60.0) -> bytes:
        return self._lines.get(timeout=within)

    def write(self, data: bytes) -> None:
        self.process.stdin.write(data)
        self.process.stdin.flush()

    def ask(self, request: dict) -> tuple[dict, dict]:
        self.write(json.dumps(request).encode("utf-8") + b"\n")
        return json.loads(self.line()), json.loads(self.line())["standing"]

    def end(self, within: float = 30.0) -> int:
        """Close its stdin - the only way it is ever told to stop - and give its exit code."""
        try:
            self.process.stdin.close()
        except OSError:
            pass
        return self.process.wait(within)

    def stderr(self) -> str:
        deadline = time.monotonic() + 10
        while not self._stderr and time.monotonic() < deadline:
            time.sleep(0.02)
        return b"".join(self._stderr).decode("utf-8", errors="replace")


@pytest.fixture
def standing(tmp_path):
    process = _Process(tmp_path)
    yield process
    if process.process.poll() is None:
        try:
            process.process.stdin.close()
        except OSError:
            pass
        try:
            process.process.wait(10)
        except subprocess.TimeoutExpired:
            process.process.kill()


def _gone(pid: int, within: float = 10.0) -> bool:
    deadline = time.monotonic() + within
    while process_liveness.is_pid_alive(pid):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


# --------------------------------------------------------------------------- the protocol
def test_it_says_it_is_ready_then_answers_each_request_with_a_response_and_a_line_about_itself(standing):
    assert standing.hello["served"] == 0 and standing.hello["retire"] == ""

    first, state_one = standing.ask({"echo": "one"})
    second, state_two = standing.ask({"echo": "two"})

    assert (first["success"], first["operation"], first["data"]["echo"]) == (True, "probe", "one")
    assert second["data"]["echo"] == "two"
    assert (state_one["served"], state_two["served"]) == (1, 2)
    assert state_one["pid"] == state_two["pid"] == standing.hello["pid"], "one process answered both"
    assert state_one["retire"] == state_two["retire"] == ""


def test_an_answer_is_one_line_whatever_it_holds(standing):
    text = "line one\nline two\r\n — an em dash, ü, and a line\u2028separator"

    answer, _state = standing.ask({"echo": text})

    assert answer["data"]["echo"] == text


def test_it_ends_when_its_stdin_ends_and_not_before(standing):
    standing.ask({"echo": "one"})
    time.sleep(0.3)
    assert standing.process.poll() is None, "it waits for the next request for as long as its owner keeps the pipe"

    assert standing.end() == 0
    assert standing.stderr() == ""


# --------------------------------------------------------------------------- nothing carried over
def test_what_a_request_sets_in_its_context_is_not_there_for_the_next(standing):
    first, _ = standing.ask({})
    second, state = standing.ask({})

    assert first["data"]["context"] == "nothing"
    assert second["data"]["context"] == "nothing", "the second request saw what the first one set"
    assert state["retire"] == "", "a ContextVar is dropped with the request's context: nothing to retire for"


def test_a_variable_a_request_sets_is_taken_back_out_and_the_process_retired_without_its_value(standing):
    _answer, state = standing.ask({"do": "set-env", "value": "a-password-7f3a"})
    after, state_after = standing.ask({})

    assert state["retire"] == cli_standing.RETIRE_ENVIRONMENT
    assert state["detail"] == "PROBE_LEFT", "the variable is named"
    assert "a-password-7f3a" not in json.dumps(state), "its value is not: a value may be a password"
    assert after["data"]["left"] == "", "and the next request does not find it"
    assert state_after["retire"] == "", "what was put back is not held against the request after"


def test_a_variable_a_request_removes_is_put_back(standing):
    _answer, state = standing.ask({"do": "drop-env"})
    after, _state = standing.ask({})

    assert (state["retire"], state["detail"]) == (cli_standing.RETIRE_ENVIRONMENT, "PROBE_KEPT")
    assert after["data"]["kept"] == "from the start"


def test_a_request_that_changes_the_working_directory_is_put_back_and_retires_the_process(standing, tmp_path):
    before, _ = standing.ask({})
    _answer, state = standing.ask({"do": "chdir", "path": str(tmp_path)})
    after, _ = standing.ask({})

    assert state["retire"] == cli_standing.RETIRE_DIRECTORY
    assert after["data"]["cwd"] == before["data"]["cwd"] != str(tmp_path)


def test_a_request_that_changes_the_socket_default_timeout_is_put_back_and_retires_the_process(standing):
    _answer, state = standing.ask({"do": "socket-timeout"})
    after, _ = standing.ask({})

    assert state["retire"] == cli_standing.RETIRE_SOCKET_TIMEOUT
    assert after["data"]["socket_timeout"] is None


def test_a_thread_a_request_leaves_running_retires_the_process_and_one_that_finished_does_not(standing):
    _answer, finished = standing.ask({"do": "finish-a-thread"})
    _answer, left = standing.ask({"do": "leave-a-thread"})

    assert finished["retire"] == ""
    assert (left["retire"], left["detail"]) == (cli_standing.RETIRE_THREAD, "left-by-a-request")


# --------------------------------------------------------------------------- what a request starts
def test_a_script_a_request_starts_reads_no_request_and_writes_into_no_answer(standing, tmp_path):
    """The script inherits descriptors 0 and 1. Were they still the pipes, it would read the request
    written behind its own - another target's, with its password - and its output would be taken for
    the answer."""
    read = tmp_path / "what-the-script-read.txt"
    standing.write(json.dumps({"do": "start-a-script", "path": str(read)}).encode() + b"\n"
                   + json.dumps({"echo": "the request behind it"}).encode() + b"\n")

    first, state = json.loads(standing.line()), json.loads(standing.line())["standing"]
    second = json.loads(standing.line())
    json.loads(standing.line())

    assert first["success"] is True and state["retire"] == ""
    assert read.read_text() == "''", "the script's stdin was already at its end"
    assert second["data"]["echo"] == "the request behind it", "which the script did not take"
    assert standing.end() == 0
    assert "printed by the script" in standing.stderr(), "what it printed is on stderr, as a one-shot's was"


# --------------------------------------------------------------------------- a request that is wrong
def test_a_request_that_raises_is_answered_as_a_failure_and_the_process_goes_on(standing):
    failed, state = standing.ask({"do": "raise"})
    after, state_after = standing.ask({"echo": "next"})

    assert failed["success"] is False and failed["operation"] == "probe"
    assert failed["error"] == "PermissionError: the driver said no"
    assert state["retire"] == "" and after["data"]["echo"] == "next" and state_after["served"] == 2


@pytest.mark.parametrize("line", [b"this is not JSON\n", b"[1, 2, 3]\n", b"\n", b"{\"cut\": \n", b"\xff\xfe\n"])
def test_a_line_that_is_no_request_is_answered_as_the_requests_mistake_and_the_process_goes_on(standing, line):
    standing.write(line)
    refused, state = json.loads(standing.line()), json.loads(standing.line())["standing"]
    after, _ = standing.ask({"echo": "next"})

    assert refused["success"] is False and refused["error_kind"] == "request"
    assert state["retire"] == "" and after["data"]["echo"] == "next"


def test_a_request_its_owner_did_not_finish_writing_is_never_run(standing, tmp_path):
    marker = tmp_path / "ran"
    standing.write(json.dumps({"do": "touch", "path": str(marker)}).encode())  # no newline: half a request

    assert standing.end() == 0
    assert not marker.exists()


# --------------------------------------------------------------------------- the owner goes away
def test_when_its_owner_goes_away_mid_request_it_ends_what_it_started_and_itself(standing, tmp_path):
    """Nobody will read the answer. Finishing the batch would be a script left running on a host, or
    a statement on a database, for a pass that no longer exists."""
    child_file = tmp_path / "child.pid"
    standing.write(json.dumps({"do": "start-a-script-and-wait", "path": str(child_file)}).encode() + b"\n")
    deadline = time.monotonic() + 30
    while not (child_file.exists() and child_file.read_text().strip()):
        assert time.monotonic() < deadline, "the request never started its script"
        time.sleep(0.02)
    child = int(child_file.read_text())
    assert process_liveness.is_pid_alive(child)

    code = standing.end(within=30)

    assert code == cli_standing.OWNER_GONE_EXIT, "an end of its own making, told apart from a request that ended it"
    assert _gone(standing.hello["pid"]), "the process did not wait out its request"
    assert _gone(child), "and the script it had started went with it"


# --------------------------------------------------------------------------- the store's rows
#: The real command, standing, in a node's folder. When its owner has closed its stdin it writes down
#: which modules of the store layer it holds - asked from inside, after its batches, because a module
#: imported while a batch ran is exactly what the question is about.
REAL_METRIC_BATCH = r'''
import json, sys

from dbabrain.common import cli

code = cli.main(["metric-batch", "-", "--standing"])
with open(sys.argv[1], "w", encoding="utf-8") as handle:
    json.dump(sorted(name for name in sys.modules if name == "dbabrain.db" or name.startswith("dbabrain.db.")), handle)
sys.exit(code)
'''

#: A collector of this node, as a ``store`` metric's is: it prints what it was handed, and reads nothing.
READS_WHAT_IT_WAS_HANDED = "import os\nprint(os.environ.get(%r, 'nothing was handed over'))\n" % HANDOVER_ENV


class _Store:
    """The address a node's ``store_config.json`` names: it counts who connects, and nobody should."""

    def __init__(self) -> None:
        self._socket = socket.socket()
        self._socket.bind(("127.0.0.1", 0))
        self._socket.listen(8)
        self.port = self._socket.getsockname()[1]
        self.connections = 0
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                connection, _address = self._socket.accept()
            except OSError:
                return
            self.connections += 1
            connection.close()

    def close(self) -> None:
        self._socket.close()


def test_stored_rows_reach_a_batch_in_its_request_and_the_process_opens_no_store_and_keeps_none(tmp_path):
    """Two batches in a row for two servers. The first carries the earlier results the engine read for
    its metric (``store_reads``); the second carries none. Each collector sees exactly what its own
    request handed it, the process is left as it was found, and the store its node's files name was
    never connected to - by a process that holds no module that could."""
    store = _Store()
    root = tmp_path / "node"
    (root / "data").mkdir(parents=True)
    sqlite_file = root / "runtime" / "store.sqlite"
    (root / "data" / "store_config.json").write_text(json.dumps({
        "backend": "postgresql",
        "sqlite": {"path": str(sqlite_file)},
        "postgresql": {"host": "127.0.0.1", "port": store.port, "database_name": "store", "schema": "dbabrain",
                       "username": "dbabrain", "password_ref": ""}}), encoding="utf-8")
    collector = tmp_path / "interval_collector.py"
    collector.write_text(READS_WHAT_IT_WAS_HANDED, encoding="utf-8")
    held = tmp_path / "store-modules.json"
    handed = json.dumps({"state": "ok", "metric_code": "OS_CPU_USAGE", "target": "same_server",
                         "reads": [{"collected_at": "2026-12-22T03:00:00Z",
                                    "items": {"cpu": {"result_id": 4711, "metric_value": "83"}}}]})

    def batch(server_id: str, env: dict[str, str]) -> dict:
        return {"target": {"target_id": f"{server_id}/host", "server_id": server_id},
                "items": [{"id": "OS_CPU_BUSY_INTERVAL", "kind": "local", "path": str(collector),
                           "argv": [sys.executable, str(collector)], "env": env, "timeout_seconds": 60}]}

    process = _Process(tmp_path, source=REAL_METRIC_BATCH, args=(str(held),), cwd=root,
                       node={"DBABRAIN_HOME": str(root), "DBABRAIN_DATA_DIR": str(root / "data"),
                             "PYTHONIOENCODING": "utf-8"})
    try:
        first, state_one = process.ask(batch("ACME-HOST-A", {HANDOVER_ENV: handed}))
        second, state_two = process.ask(batch("ACME-HOST-B", {}))
        assert process.end() == 0
    finally:
        if process.process.poll() is None:
            process.process.kill()
        store.close()

    [item_a], [item_b] = first["data"]["items"], second["data"]["items"]
    assert json.loads(item_a["stdout"]) == json.loads(handed), "the first collector got the rows in its request"
    assert item_b["stdout"].strip() == "nothing was handed over", (
        "the second batch was handed no rows, and found the first batch's")
    assert "4711" not in json.dumps(second), "a row of the first batch is in the second batch's answer"
    assert state_one["pid"] == state_two["pid"] and (state_one["served"], state_two["served"]) == (1, 2)
    assert state_one["retire"] == state_two["retire"] == "", (
        "the rows went into the collector's environment, never the process's own: nothing to put back")
    assert store.connections == 0, "the process connected to the store its node's files name"
    assert not sqlite_file.exists() and not sqlite_file.parent.exists(), "or opened one as a file"
    assert json.loads(held.read_text(encoding="utf-8")) == [], (
        "the process holds a module of the store layer: something in a batch's path reads the store")
