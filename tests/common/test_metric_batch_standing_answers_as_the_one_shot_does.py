"""`metric-batch - --standing` answers every batch as `metric-batch -` does, and keeps nothing of one for the next.

A collect pass sends its batches to a few `metric-batch` processes it keeps (2.7.0.34) instead of to a
process each. The metrics app reads the answer the same way either way, so the two forms have to give
the same answer, field for field - and a process that has just asked one server must hold nothing of
it when it is handed the next: not its password, not the fact that it refused, not a variable its
script was given.

These run the real command as a real process. The targets are listeners of the test's own that close
every connection at once and count them: the count is how a test knows whether a server was asked.
"""

from __future__ import annotations

import json
import os
import queue
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
ENV = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(REPO)}
COMMAND = [sys.executable, "-m", "dbabrain.common.cli", "metric-batch"]

#: What differs between two runs of one request by the clock alone.
CLOCK = {"started_at", "duration_seconds", "duration_ms", "sent_at", "received_at", "generated_at", "timestamp"}


class _Refusing:
    """A database address that closes every connection the moment it is made, and counts them."""

    def __init__(self) -> None:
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


@pytest.fixture
def servers():
    made = [_Refusing(), _Refusing()]
    yield made
    for server in made:
        server.close()


class _Standing:
    def __init__(self) -> None:
        self.process = subprocess.Popen([*COMMAND, "-", "--standing"], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=REPO, env=ENV)
        self._lines: queue.Queue[bytes] = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self.process.stderr.read, daemon=True).start()
        self.hello = json.loads(self._lines.get(timeout=120))["standing"]

    def _read(self) -> None:
        for line in self.process.stdout:
            self._lines.put(line)

    def send(self, line: bytes) -> tuple[bytes, dict]:
        self.process.stdin.write(line)
        self.process.stdin.flush()
        return self._lines.get(timeout=120), json.loads(self._lines.get(timeout=120))["standing"]

    def ask(self, request: dict) -> tuple[dict, dict]:
        answer, state = self.send(json.dumps(request).encode("utf-8") + b"\n")
        return json.loads(answer), state


@pytest.fixture
def standing():
    process = _Standing()
    yield process
    process.process.stdin.close()
    try:
        process.process.wait(15)
    except subprocess.TimeoutExpired:
        process.process.kill()


def _one_shot(payload: bytes) -> dict:
    completed = subprocess.run([*COMMAND, "-"], input=payload, capture_output=True, cwd=REPO, env=ENV, timeout=120)
    return json.loads(completed.stdout.decode("utf-8"))


def _without_the_clock(value):
    if isinstance(value, dict):
        return {key: _without_the_clock(item) for key, item in value.items() if key not in CLOCK}
    if isinstance(value, list):
        return [_without_the_clock(item) for item in value]
    return value


def _prints_its_environment(tmp_path: Path) -> dict:
    """A script of this node that prints every variable it was started with."""
    if os.name == "nt":
        script = tmp_path / "environment.cmd"
        script.write_text("@set\r\n", encoding="utf-8")
        argv = ["cmd.exe", "/c", str(script)]
    else:
        script = tmp_path / "environment.sh"
        script.write_text("env\n", encoding="utf-8")
        argv = ["bash", str(script)]
    return {"kind": "local", "path": str(script), "argv": argv, "timeout_seconds": 30}


def _target(server: _Refusing, name: str, password: str) -> dict:
    return {"target_id": name, "db_type": "postgresql", "host": "127.0.0.1", "port": server.port,
            "database": "postgres", "username": "dba_monitor", "password": password}


def _sql(item_id: str) -> dict:
    return {"id": item_id, "kind": "sql", "sql": "select 1", "timeout_seconds": 5}


# --------------------------------------------------------------------------- the same answer
def test_a_batch_is_answered_field_for_field_as_the_one_shot_answers_it(standing, servers, tmp_path):
    request = {"target": _target(servers[0], "LAB-A", "p"),
               "secrets": {"REF_A": "a-secret"},
               "items": [{"id": "ENVIRONMENT", **_prints_its_environment(tmp_path), "env": {"GIVEN": "to the script"}},
                         _sql("STATUS"), _sql("SESSIONS"),
                         {"id": "ODD", "kind": "local", "path": str(tmp_path / "no-command-line")}]}

    kept, state = standing.ask(request)
    alone = _one_shot(json.dumps(request).encode("utf-8"))

    assert kept["success"] is True and state["retire"] == ""
    assert [item["id"] for item in kept["data"]["items"]] == ["ENVIRONMENT", "STATUS", "SESSIONS", "ODD"]
    assert _without_the_clock(kept) == _without_the_clock(alone)
    assert sorted(kept) == sorted(alone) and all(
        sorted(one) == sorted(other) for one, other in zip(kept["data"]["items"], alone["data"]["items"])), (
        "the same fields, the clock's among them")


@pytest.mark.parametrize("payload", [
    b'{"target": {"target_id": "LAB"}}',                    # no items: refused by the request's reference (R49)
    b'{"target": "LAB", "items": []}',                      # a target that is no object
    b'{"target": {"target_id": "LAB"}, "items": [], "undeclared": 1}',
    b"[]",                                                  # not an object
    b"not JSON at all",
    b"",
])
def test_a_request_the_one_shot_refuses_is_refused_in_the_same_words(standing, payload):
    kept, state = standing.send(payload + b"\n")
    alone = _one_shot(payload)

    assert json.loads(kept) == alone
    assert alone["success"] is False
    assert state["retire"] == "", "a refused request is the request's mistake: the process stays"


def test_the_standing_form_takes_its_requests_on_stdin_only():
    """The flag does not open another way in: without ``-`` it is the refusal an inline request gets."""
    completed = subprocess.run([*COMMAND, "--standing"], input=b"", capture_output=True, cwd=REPO, env=ENV,
                               timeout=120)
    answer = json.loads(completed.stdout.decode("utf-8"))

    assert completed.returncode != 0 and answer["success"] is False
    assert "must arrive on stdin" in answer["error"]


# --------------------------------------------------------------------------- nothing of one batch in the next
def test_two_targets_in_a_row_share_one_process_and_nothing_else(standing, servers, tmp_path):
    pytest.importorskip("pg8000")   # the batch must reach the server that refuses it: the core install has no driver
    first_server, second_server = servers
    first = {"target": _target(first_server, "LAB-A", "password-of-a-5c1e"),
             "secrets": {"REF_A": "secret-of-a-9d2b"},
             "items": [_sql("STATUS"), _sql("SESSIONS"),
                       {"id": "ENVIRONMENT", **_prints_its_environment(tmp_path), "env": {"GIVEN_TO_A": "only-a-3e7"}}]}
    second = {"target": _target(second_server, "LAB-B", "password-of-b"),
              "secrets": {},
              "items": [_sql("STATUS"), {"id": "ENVIRONMENT", **_prints_its_environment(tmp_path)}]}

    answer_a, state_a = standing.ask(first)
    answer_b, state_b = standing.ask(second)

    assert state_a["pid"] == state_b["pid"] and (state_a["served"], state_b["served"]) == (1, 2)
    assert state_a["retire"] == state_b["retire"] == "", (
        "a batch that asks a database and starts a script leaves the process as it found it")
    # The first batch asked its server once (its second metric was told the same refusal), the second its own.
    assert (first_server.asked, second_server.asked) == (1, 1)
    status_a, sessions_a, environment_a = answer_a["data"]["items"]
    assert status_a["error"]["kind"] == sessions_a["error"]["kind"] == "connect"
    assert "GIVEN_TO_A=only-a-3e7" in environment_a["stdout"], "the first batch's script did get its variable"
    status_b, environment_b = answer_b["data"]["items"]
    assert answer_b["data"]["target_id"] == "LAB-B" and status_b["error"]["kind"] == "connect"
    said_to_b = json.dumps(answer_b)
    for of_the_first in ("GIVEN_TO_A", "only-a-3e7", "of-a-5c1e", "of-a-9d2b", "LAB-A"):
        assert of_the_first not in said_to_b, f"the second batch's answer holds {of_the_first!r} of the first"
    assert "PATH=" in environment_b["stdout"].upper(), "the second script did print its environment"


def test_a_target_that_refused_one_batch_is_asked_again_by_the_next(standing, servers):
    """Within a batch a refusal is remembered, so thirty metrics do not wait thirty timeouts (1.5.0).
    Kept from batch to batch in a process that stays, a server that was down once would never be
    asked again - and would be reported down for as long as the process lived."""
    pytest.importorskip("pg8000")
    server = servers[0]
    request = {"target": _target(server, "LAB-A", "p"), "items": [_sql("STATUS"), _sql("SESSIONS")]}

    standing.ask(request)
    assert server.asked == 1
    answer, _state = standing.ask(request)

    assert server.asked == 2
    assert [item["error"]["failure_phase"] for item in answer["data"]["items"]] == ["connect", "connect"]


def test_what_is_written_on_the_command_line_of_a_standing_process_names_no_target():
    """The request - a password in it - reaches the process on its stdin. Its argv is four fixed words."""
    from dbabrain.lib.common_cli import build_standing_command

    assert build_standing_command("metric-batch").argv[1:] == ["-m", "dbabrain.common.cli", "metric-batch", "-",
                                                               "--standing"]
