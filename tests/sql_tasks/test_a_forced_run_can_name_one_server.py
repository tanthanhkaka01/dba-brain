"""A forced run of a task that runs on several servers can be told which one (2.2.0).

``run-sql-id`` needs ``--force``, and ``--force`` skips the active flag - so a hand run meant for one host of a task
reached every host it names. SQL task 42 KILLs sessions on two Oracle 8i servers; its first hand run, meant for .236
only, could not be started without also killing on .235 (2026-12-12; the operator: *add a specific server_id to
run-sql-id*). ``--server-id`` runs that server's target alone, and a server the task does not run on is refused with
the ones it does - never "nothing matched, nothing ran" said as a success.
"""

from __future__ import annotations

import json

import pytest

from dbabrain.lib import errors
from dbabrain.sql_tasks.runner import parse_args, run_sql_id_tasks


def _target(no: int, server: str) -> dict:
    return {"sql_id": 9, "target_no": no, "server_id": server, "db_type": "sqlserver", "service_name": "svc",
            "instance_name": "inst", "credential_name": "cred", "active": False,
            "output": {"format": "plain", "telegram_chat": "sql", "chat_id": ""},
            "notify": {"logging_on_run": {"enabled": True, "telegram_chat": "sql"},
                       "alert_on_warning": {"enabled": True, "telegram_chat": "sql"}, "alert_on_error": {"enabled": True, "telegram_chat": "sql"}},
            "time_window": {"from_day": 1, "to_day": 1, "from_hour": 0, "to_hour": 0, "repeat_interval": 999999}}


@pytest.fixture
def data_dir(tmp_path):
    folder = tmp_path / "data"
    folder.mkdir()
    (folder / "sql_commands.json").write_text(json.dumps({"sql_commands": [{
        "sql_id": 9, "sql_code": "SQLSERVER-009", "display_name": "two servers", "db_type": "sqlserver",
        "script_type": "single", "script_path": "sql/tasks/sqlserver/test.sql", "active": True}]}), encoding="utf-8")
    (folder / "sql_targets.json").write_text(json.dumps({"stored_result": {"max_bytes": 100_000}, "sql_targets": [_target(1, "SRV-A"), _target(2, "SRV-B")]}),
                                             encoding="utf-8")
    return folder


def _run(data_dir, **kwargs):
    return run_sql_id_tasks(store=object(), data_dir=data_dir, sql_id=9, force=True, dry_run=True,
                            telegram_groups={}, logger=None, **kwargs)


def test_without_a_server_every_target_of_the_task_runs(data_dir, capsys):
    assert _run(data_dir).due_count == 2


def test_a_named_server_runs_that_target_alone(data_dir, capsys):
    result = _run(data_dir, server_id="SRV-B")

    output = capsys.readouterr().out
    assert result.due_count == 1
    assert "server=SRV-B" in output and "server=SRV-A" not in output


def test_a_server_the_task_does_not_run_on_is_refused_with_the_ones_it_does(data_dir):
    with pytest.raises(errors.InvalidRequest, match=r"no target on SRV-C.*SRV-A.*SRV-B"):
        _run(data_dir, server_id="SRV-C")


def test_the_command_line_takes_it():
    args = parse_args(["run-sql-id", "--sql-id", "42", "--force", "--server-id", "ACME-198-51-100-236"])

    assert args.server_id == "ACME-198-51-100-236"
