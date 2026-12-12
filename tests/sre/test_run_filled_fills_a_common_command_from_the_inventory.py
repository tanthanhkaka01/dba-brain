"""`sre run-filled` - a common.cli command run from a terminal with only a server_id in its request.

A `common.cli` command works from its request alone (rules R09): `host-restart` wants the host's
`access`, `shrink-log` the `connection`, both the `rules`. The MCP fills them from a server_id; a
terminal had no door that did, so on 2026-12-11 a session wrote `fill_and_run.py` to restart
a SQL Server host after its Windows updates. A script the work needed is a missing command.

What is held here, with no database and no host: the request reaches the command filled and
otherwise as written - its own confirm / reason are its gate, passed through, never added; a
command with its own door (run-cmd, run-sql) and one this node fills nothing for are refused and
nothing runs; a request with no target is refused; dry-run masks every password and runs nothing;
the command's answer and exit code are the answer.
"""

from __future__ import annotations

import json

import pytest

from dbabrain.lib.data_sources import request_fill
from dbabrain.sre import run_filled
from dbabrain.transport import common_cli
from dbabrain.transport.process import ProcessResult

SERVER = "LAB-192-0-2-10-HOST"
PASSWORD = "s3cret-not-for-stdout"


@pytest.fixture
def calls(monkeypatch, tmp_path):
    """`request_fill` and the transport faked: the fill adds a login, the spawn records and answers."""
    seen: dict = {"spawn": [], "returncode": 0}

    def fill(command, request, **_kwargs):
        filled = dict(request)
        filled["access"] = {"method": "winrm", "host": "192.0.2.10", "username": "svc",
                            "password": PASSWORD}
        filled["rules"] = {"level": 100, "confirmations": 2}
        return filled

    def spawn(command, request, **_kwargs):
        seen["spawn"].append((command, request))
        answer = {"success": seen["returncode"] == 0, "operation": command, "data": {"ok": True}}
        return ProcessResult(returncode=seen["returncode"], stderr="",
                             stdout=json.dumps(answer) + "\n"), ""

    monkeypatch.setattr(request_fill, "fill_request", fill)
    monkeypatch.setattr(common_cli, "spawn", spawn)
    seen["data_dir"] = tmp_path
    return seen


def run(calls, command: str, request: dict, **kwargs) -> int:
    return run_filled.main(command, json.dumps(request), data_dir=calls["data_dir"], **kwargs)


def test_the_command_runs_with_the_login_filled_and_its_own_gate_as_written(calls, capsys) -> None:
    code = run(calls, "host-restart", {"target": SERVER, "confirm": True, "reason": "after updates"})

    assert code == 0
    [(command, request)] = calls["spawn"]
    assert command == "host-restart"
    assert request["access"]["host"] == "192.0.2.10"
    assert request["confirm"] is True and request["reason"] == "after updates"
    assert "assume_yes" not in request, "the door never answers the command's own question"
    assert json.loads(capsys.readouterr().out)["operation"] == "host-restart"


def test_the_commands_failure_is_the_answer_and_its_exit_code(calls, capsys) -> None:
    calls["returncode"] = 3
    assert run(calls, "host-restart", {"target": SERVER}) == 3
    assert json.loads(capsys.readouterr().out)["success"] is False


@pytest.mark.parametrize("command", ["run-cmd", "run-sql", "authorize"])
def test_a_command_with_its_own_door_is_refused_and_nothing_runs(calls, capsys, command) -> None:
    assert run(calls, command, {"target": SERVER}) != 0
    assert calls["spawn"] == []
    assert "own door" in json.loads(capsys.readouterr().out)["message"]


def test_a_command_this_node_fills_nothing_for_is_refused(calls, capsys) -> None:
    assert run(calls, "no-such-command", {"target": SERVER}) != 0
    assert calls["spawn"] == []
    assert "host-restart" in json.loads(capsys.readouterr().out)["message"], "it says what it runs"


def test_a_request_with_no_target_is_refused(calls, capsys) -> None:
    assert run(calls, "host-facts", {"confirm": True}) != 0
    assert calls["spawn"] == []
    assert "no target" in json.loads(capsys.readouterr().out)["message"]


def test_a_dry_run_masks_the_password_and_runs_nothing(calls, capsys) -> None:
    assert run(calls, "host-restart", {"target": SERVER}, dry_run=True) == 0
    out = capsys.readouterr().out
    assert calls["spawn"] == []
    assert PASSWORD not in out
    assert json.loads(out)["request"]["access"]["password"] == "***"


def test_the_commands_it_runs_are_what_the_node_fills_less_the_own_doors() -> None:
    runs = set(run_filled.fillable())
    assert {"host-restart", "host-service", "host-facts", "shrink-log"} <= runs
    assert not runs & set(run_filled.OWN_DOOR)
