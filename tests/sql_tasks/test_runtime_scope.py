import pytest

from dbabrain.lib.time_window import TimeWindow
from dbabrain.sql_tasks import runner


def command(sql_id, code):
    return runner.SqlCommand(
        sql_id=sql_id,
        sql_code=code,
        sql_name=code,
        db_type="sqlserver",
        script_type="single",
        script_path="deploy.sql",
        script_paths=(),
        script_files=("deploy.sql",),
        active=True,
    )


def target(sql_id, target_no, database_name, *, service_name="svc"):
    return runner.SqlTarget(
        sql_id=sql_id,
        target_no=target_no,
        server_id="server",
        db_type="sqlserver",
        service_name=service_name,
        instance_name="inst",
        credential_name="cred",
        time_window=TimeWindow(from_day=1, to_day=31, from_hour=0, to_hour=23, repeat_interval=1, timeout=60),
        active=True,
        database_name=database_name,
    )


def due_pairs(commands, targets):
    return runner.due_sql_tasks(
        commands=commands,
        targets=targets,
        latest_runs={},
    )


def test_cross_command_different_scope_can_run_in_parallel():
    commands = {
        21: command(21, "DEPLOY-APPDB"),
        22: command(22, "DEPLOY-FINANCE"),
    }
    targets = [
        target(21, 1, "APPDB"),
        target(22, 1, "FINANCE"),
    ]

    due = due_pairs(commands, targets)

    assert len(due) == 2
    assert {pair[1].database_name for pair in due} == {"APPDB", "FINANCE"}
