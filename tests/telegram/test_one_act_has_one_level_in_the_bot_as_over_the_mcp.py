"""One act has one level, and the bot's shipped file states the MCP's.

Switching a server's metrics off took level 10 in a chat, 50 in the console and 100 over the MCP; a restore 10 and 50. A
chat has no grants, so what a level opens there it opens on every server, and whoever was refused at one door did it at
another. The level is a number in each door's own file and the file is what holds - nothing in the code raises it. So
what keeps the numbers together is here: the shipped files are held to the MCP's table, command by command, and a
command added to them says which act it is, or why it is none.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dbabrain.lib.mcp_rights import load_tool_levels
from dbabrain.telegram.command_permissions import SHIPPED_COMMANDS_PATH, command_permission, load_support_commands

REPO_ROOT = Path(__file__).resolve().parents[2]
COPIES = [SHIPPED_COMMANDS_PATH, REPO_ROOT / "data" / "telegram_support_commands.example.json"]

#: The tool and operation of the MCP that does what the command does; of several, the highest level counts.
ACTS = {
    "spbot_self_status": [("read-node", "status")],
    "spbot_list_server_id": [("list-targets", "")],
    "spbot_restore_plan": [("check-instance", "restore")],
    "spbot_backup": [("run-backup", "start")],
    "spbot_offload": [("copy-files", "direct"), ("delete-files", "verified")],
    "spbot_restore": [("run-restore", "entry")],
    "spbot_copy_backup": [("manage-staging", "prepare"), ("copy-files", "direct")],
    "spbot_sql_to_xlsx": [("run-select", "")],
    "spbot_sql_export": [("run-select", "")],
    "spbot_xlsx_to_table": [("run-sql-write", "")],
    "spbot_shrink_log": [("shrink-log", "")],
    "spbot_kill_spid": [("kill-session", "")],
    "spbot_start_job": [("manage-job", "start")],
    "spbot_disable_job": [("manage-job", "disable")],
    "spbot_trace_session": [("read-instance", "transactions")],
    "spbot_metric_toggle": [("manage-metric", "switch")],
    "spbot_add_sql": [("manage-sql-task", "add-command"), ("manage-sql-task", "add-target")],
    "spbot_create_db_docker": [("manage-lab-database", "create")],
    "spbot_restart_server": [("manage-host", "restart-host")],
}
#: The commands the MCP has no tool for, each with why.
NO_ACT = {
    "spbot_status": "answers a text of the file",
    "spbot_list_all_command": "says what the sender may run here",
    "spbot_list_my_commands": "the sender's own last commands",
    "spbot_list_metrics": "names the metrics this node defines",
    "spbot_list_backup_id": "names the backup entries",
    "spbot_list_restore_id": "names the restore entries",
    "spbot_list_sql_tasks": "names the SQL tasks",
    "spbot_list_sql_runs": "one fixed question to the store",
    "spbot_report_inventory": "builds the node's own page again",
    "spbot_report_hourly_metrics": "takes the metrics of a server now, as the schedule does",
    "spbot_report_metric_history": "one fixed question to the store",
    "spbot_run_sql_task": "runs a task an admin registered; the sender gives values, never SQL",
    "spbot_lockdown": "the MCP has no tool that turns the lockdown on or off; it is kept in the store",
}


def _records(path: Path) -> dict[str, dict]:
    document = json.loads(path.read_text(encoding="utf-8-sig"))
    return {record["command_text"]: record for record in document["telegram_support_commands"]}


def _mcp_level(command: str) -> int:
    """Read from the MCP's own table: no level is written in this file."""
    table = load_tool_levels(data_dir=REPO_ROOT / "no such folder")
    return max(table.level(tool, operation) for tool, operation in ACTS[command])


@pytest.mark.parametrize("path", COPIES, ids=lambda path: path.name)
def test_every_shipped_command_is_an_act_of_the_mcp_or_says_why_it_is_none(path):
    assert not set(ACTS) & set(NO_ACT)
    assert set(_records(path)) == set(ACTS) | set(NO_ACT)


@pytest.mark.parametrize("path", COPIES, ids=lambda path: path.name)
@pytest.mark.parametrize("command", ACTS)
def test_a_shipped_command_states_the_level_the_mcp_gives_its_act(path, command):
    assert _records(path)[command]["command_type"] == _mcp_level(command)


@pytest.mark.parametrize("command", ACTS)
def test_a_person_one_level_below_the_act_is_refused_and_at_it_is_not(tmp_path, command):
    [shipped] = [item for item in load_support_commands(SHIPPED_COMMANDS_PATH) if item.command_text == command]
    needed = _mcp_level(command)

    def allowed(level: int) -> bool:
        (tmp_path / "telegram_users.json").write_text(json.dumps(
            {"telegram_users": [{"user_id": "7", "user_type": level, "active": True}]}), encoding="utf-8")
        row = {"chat_type": "private", "chat_id": "7", "user_id": "7"}
        return command_permission(row=row, command=shipped, data_dir=tmp_path)["allowed"]

    assert not allowed(needed - 1) and allowed(needed)
