"""A run stopped at its deadline takes with it what it had started, and says what it could not end.

A command of `common.cli` waits for others: an `ssh`, a database client, a collector script. At the deadline the command's
own process was killed and those were not. They worked on for an answer nobody would read - and, as they hold the command's
pipes, the call that had just stopped it went on waiting for them on Windows: a deadline of two seconds ended when the
client did.

What runs on another host is that host's process. Nothing here can end it, so the answer says it may still be running, and
nobody starts the same backup again believing the first one is over.

Only the run's own tree is ended, found by who started whom. A name is no reason: the client next to it may be a person's.
"""

from __future__ import annotations

import subprocess
import sys
import time

import pytest

from dbabrain.lib import process_liveness
from dbabrain.lib.common_cli import CommandSpec, past_deadline, was_stopped
from dbabrain.transport import common_cli
from dbabrain.transport import process as transport_process

#: What the command waits for: it does not leave when it is asked to, holds the pipes it was given, and writes who it is.
CLIENT = ("import os, signal, sys, time; signal.signal(signal.SIGTERM, signal.SIG_IGN);"
          "open(sys.argv[1], 'w').write(str(os.getpid())); time.sleep(120)")
#: The command: it starts a helper that starts the client, and waits.
COMMAND = ("import subprocess, sys, time;"
           "helper = 'import subprocess, sys; subprocess.run([sys.executable, \"-c\", sys.argv[1], sys.argv[2]])';"
           "subprocess.Popen([sys.executable, '-c', helper, sys.argv[1], sys.argv[2]]); time.sleep(120)")


def _spec(pid_file, *, seconds: int) -> CommandSpec:
    return CommandSpec(command="run-cmd", executable=sys.executable, args=("-c", COMMAND, CLIENT, str(pid_file)),
                       stdin=b"{}", timeout_seconds=seconds)


def _pid(pid_file, within: float = 30) -> int:
    until = time.monotonic() + within
    while not (pid_file.exists() and pid_file.read_text()):
        assert time.monotonic() < until, "the client never started"
        time.sleep(0.05)
    return int(pid_file.read_text())


def _gone(pid: int, within: float = 10) -> bool:
    until = time.monotonic() + within
    while process_liveness.is_pid_alive(pid):
        if time.monotonic() > until:
            return False
        time.sleep(0.05)
    return True


def test_a_command_past_its_deadline_is_ended_with_the_client_it_waited_for(tmp_path):
    started = time.monotonic()

    result = transport_process.execute(_spec(tmp_path / "client.pid", seconds=5))

    assert time.monotonic() - started < 40, "the call waited for the client, not for its deadline"
    assert _gone(_pid(tmp_path / "client.pid")), "the client worked on for an answer nobody reads"
    assert result.returncode is None and result.process is None
    assert result.error == past_deadline(5)


def test_a_client_started_by_somebody_else_is_left_alone(tmp_path):
    """The same program with the same arguments, started beside the run and not by it."""
    beside = subprocess.Popen([sys.executable, "-c", CLIENT, str(tmp_path / "beside.pid")])
    try:
        beside_pid = _pid(tmp_path / "beside.pid")

        transport_process.execute(_spec(tmp_path / "client.pid", seconds=5))

        assert _gone(_pid(tmp_path / "client.pid"))
        assert process_liveness.is_pid_alive(beside_pid)
    finally:
        process_liveness.stop_started(beside)


def test_a_call_that_is_interrupted_takes_the_command_and_its_client_with_it(tmp_path, monkeypatch):
    """A Ctrl-C at a terminal, or a service told to leave, while a command runs."""
    pid_file = tmp_path / "client.pid"

    class Interrupted(subprocess.Popen):
        def communicate(self, input=None, timeout=None):
            if input is None:
                return super().communicate(timeout=timeout)
            _pid(pid_file)
            raise KeyboardInterrupt

    monkeypatch.setattr(transport_process.subprocess, "Popen", Interrupted)

    with pytest.raises(KeyboardInterrupt):
        transport_process.execute(_spec(pid_file, seconds=60))

    assert _gone(_pid(pid_file))


def test_a_process_already_collected_is_not_looked_for_again(monkeypatch):
    """Its number may be somebody else's by now."""
    ended = subprocess.Popen([sys.executable, "-c", ""])
    ended.wait(30)
    monkeypatch.setattr(process_liveness, "_tree", lambda pid: pytest.fail(f"walked the tree of pid {pid}"))

    assert process_liveness.stop_started(ended) == []


# --------------------------------------------------------------------------- #
# What is said
# --------------------------------------------------------------------------- #
def test_the_answer_says_that_another_host_may_still_be_at_work(tmp_path):
    with pytest.raises(common_cli.CommonCliError) as raised:
        common_cli.run("describe-object", {"object": "db_instance"}, timeout_seconds=0)

    assert str(raised.value) == ("describe-object ran past its deadline of 0s and was stopped, with everything under it on "
                                 "this node; what it started on another host may still be running there")


def test_what_could_not_be_ended_is_said_by_its_number(tmp_path, monkeypatch):
    """A process stuck in a dead mount outlives any signal. It is said, not passed over."""
    real = process_liveness.stop_and_collect
    monkeypatch.setattr(process_liveness, "stop_and_collect", lambda process: [*real(process), 4711, 4712])

    result = transport_process.execute(_spec(tmp_path / "client.pid", seconds=2))

    assert "was stopped, but pid 4711, 4712 of it could not be ended on this node" in result.error
    assert "with everything under it" not in result.error
    assert was_stopped([4711, 4712]) in result.error


def test_the_pids_still_running_are_what_the_stop_answers(tmp_path, monkeypatch):
    process = subprocess.Popen([sys.executable, "-c", COMMAND, CLIENT, str(tmp_path / "client.pid")])
    client = _pid(tmp_path / "client.pid")
    ending = "_windows_terminate" if sys.platform == "win32" else "_end_members"
    with monkeypatch.context() as patched:
        patched.setattr(process_liveness, ending, lambda *_args: False)  # nothing under the head can be ended
        still_running = process_liveness.stop_started(process, grace_seconds=1)
    try:
        assert client in still_running and process.pid not in still_running
    finally:
        for pid in still_running:
            process_liveness.stop_process_and_children(pid, started=process_liveness.process_start_marker(pid))
