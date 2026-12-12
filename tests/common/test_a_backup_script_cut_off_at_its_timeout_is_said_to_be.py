"""``backup-database`` says when its script was cut off at its timeout, apart from a host it never reached.

The two need different answers from whoever owns the run. A host that refused the connection ran
nothing; a script cut off at its deadline may still be running there, writing files whose FILE lines
will never come back - 50.253's first LOG backup (2026-12-10) did exactly that beside the next run.
So the transport's command timeout reaches the answer as ``timed_out: true``, and nothing else does.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dbabrain.common import backup as backup_runner
from dbabrain.common import hostcmd, remote_exec


class _Session:
    def __init__(self, error):
        self.error = error

    def run_script(self, *_a, **_k):
        raise self.error

    def close(self):
        pass


def test_a_command_cut_off_at_its_deadline_is_a_host_command_timeout():
    error = remote_exec.RemoteCommandTimeoutError(
        "WinRM command timed out after 1800 seconds on 192.0.2.10.", method="winrm", host="192.0.2.10")

    with pytest.raises(hostcmd.HostCommandTimeout):
        hostcmd._through_remote_exec(hostcmd.Host(), _Session(error), lambda live: live.run_script())


def test_a_connection_that_failed_is_not_a_timeout():
    error = remote_exec.RemoteExecError("connection refused", method="winrm", host="192.0.2.10")

    with pytest.raises(hostcmd.HostCommandError) as raised:
        hostcmd._through_remote_exec(hostcmd.Host(), _Session(error), lambda live: live.run_script())
    assert not isinstance(raised.value, hostcmd.HostCommandTimeout)


def _answer(monkeypatch, error):
    def run_script(*_a, **_k):
        raise error

    monkeypatch.setattr(backup_runner, "run_script", run_script)
    monkeypatch.setattr(backup_runner, "plan_backup", lambda spec: {"label": "SRV_LOG/log"})
    spec = SimpleNamespace(host=hostcmd.Host(host="192.0.2.10"), script="Write-Output x", env={}, timeout=1800)
    return backup_runner.run_backup(spec)


def test_the_answer_of_a_script_cut_off_at_its_timeout_says_timed_out(monkeypatch):
    answer = _answer(monkeypatch, hostcmd.HostCommandTimeout("WinRM command timed out after 1800 seconds"))

    assert answer["status"] == "error"
    assert answer["timed_out"] is True
    assert answer["files"] == []
    assert "timed out after 1800 seconds" in answer["error"]


def test_the_answer_of_a_host_never_reached_does_not(monkeypatch):
    answer = _answer(monkeypatch, hostcmd.HostCommandError("could not connect to dbabrain@192.0.2.10"))

    assert answer["status"] == "error"
    assert "timed_out" not in answer
