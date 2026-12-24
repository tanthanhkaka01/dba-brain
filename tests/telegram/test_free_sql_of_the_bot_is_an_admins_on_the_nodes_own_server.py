"""Below the admin's level, the bot runs no SQL of the sender's own on the servers this node lives on.

`/spbot_sql_to_xlsx` takes any server of the inventory and any text, and the store's server is in the inventory with the
login that owns it. A person of level 50 who sent it an `UPDATE` of the console's accounts and a `COMMIT` was an admin of
the node a minute later. The MCP keeps those servers for its admin; the bot asked nobody. `/spbot_xlsx_to_table` makes a
table there the same way.
"""

from __future__ import annotations

import json
import sqlite3

import pytest
from test_skipping_the_last_step_runs_the_command import USER, _Chat

from dbabrain.telegram.command_base import SupportCommand
from dbabrain.telegram.command_permissions import command_permission

GROUP = "-100200"


def _command(action_type: str, level: int) -> dict:
    return {"command_id": 7, "command_text": "spbot_free", "command_type": level, "is_group": 1, "is_private": 1,
            "need_file": 0, "reply_default": 1, "reply_text": "{status} {error}", "action_type": action_type,
            "action_config": {"max_unpacked_mb": 1, "parameters": [
                {"name": "target", "source": "arg", "position": 1, "required": True, "prompt_text": "Which server?"},
                {"name": "sql_text", "source": "arg", "position": 2, "required": True, "consume_rest": True,
                 "prompt_text": "Which SQL?"}]}}


class _Bot(_Chat):
    def __init__(self, tmp_path, monkeypatch, *, action="sql_to_xlsx", user_level=50, command_level=10):
        super().__init__(tmp_path, monkeypatch)
        self.commands_path.write_text(json.dumps({"telegram_support_commands": [_command(action, command_level)]}), "utf-8")
        (tmp_path / "telegram_users.json").write_text(json.dumps(
            {"telegram_users": [{"user_id": USER, "user_type": user_level, "active": True}]}), "utf-8")

        def record(server_id, ip, port):
            return {"server_id": server_id, "ip": ip, "port": port, "db_type": "postgresql", "active": True, "site": "TEST",
                    "environment": "lab", "system": "made up", "os": "Linux", "platform": "linux", "owner": "nobody"}

        (tmp_path / "db_instances.json").write_text(json.dumps({
            "dbabrain_node": {"server_id": "0", "store_server_id": "STORE", "host_server_id": "NODE-HOST", "note": "this node"},
            "db_instances": [record("STORE", "192.0.2.15", 5433), record("NODE-HOST", "192.0.2.15", 22),
                             record("SALES", "192.0.2.20", 5432)]}), "utf-8")

    def replies(self) -> str:
        with sqlite3.connect(self.sqlite_path) as connection:
            return "\n".join(str(row[0]) for row in connection.execute("SELECT message_text FROM telegram_send_messages"))


@pytest.mark.parametrize("action", ["sql_to_xlsx", "create_table_from_xlsx"])
@pytest.mark.parametrize("target", ["STORE", "NODE-HOST"])
def test_the_nodes_own_servers_are_refused_below_the_admins_level(tmp_path, monkeypatch, action, target):
    bot = _Bot(tmp_path, monkeypatch, action=action, user_level=99)

    bot.start(f"/spbot_free {target} SELECT 1")

    assert bot.ran == []
    assert f"is not run on {target}: this dbabrain keeps its own data there" in bot.replies()


def test_a_server_named_by_its_address_is_the_same_server(tmp_path, monkeypatch):
    """The conversation takes `<db_type> <ip> <port>` for a server, and the last answer is asked again."""
    bot = _Bot(tmp_path, monkeypatch)

    bot.start("/spbot_free")
    bot.say("postgresql 192.0.2.15 5433")
    bot.say("SELECT 1")

    assert bot.ran == [] and "is not run on STORE" in bot.replies()


@pytest.mark.parametrize("target, level", [("SALES", 50), ("STORE", 100)], ids=["any other server", "an admin"])
def test_who_may_still_does(tmp_path, monkeypatch, target, level):
    bot = _Bot(tmp_path, monkeypatch, user_level=level)

    bot.start(f"/spbot_free {target} SELECT 1")

    assert bot.ran == [[target, "SELECT 1"]], bot.replies()


@pytest.mark.parametrize("group_level, level", [(50, 50), (100, 100)])
def test_in_a_group_the_lower_of_the_two_levels_counts(tmp_path, group_level, level):
    """An admin writing in a group cleared for less is held to the group: everybody in it reads the answer."""
    (tmp_path / "telegram_users.json").write_text(json.dumps(
        {"telegram_users": [{"user_id": USER, "user_type": 100, "active": True}]}), "utf-8")
    (tmp_path / "telegram_groups.json").write_text(json.dumps(
        {"telegram_groups": [{"group_id": GROUP, "allow_command": group_level, "active": True}]}), "utf-8")
    command = SupportCommand(command_id=7, command_text="spbot_free", command_type=10, reply_default=0, reply_text="",
                             is_group=1, is_private=1, need_file=0, action_type="sql_to_xlsx")

    said = command_permission(row={"chat_type": "supergroup", "chat_id": GROUP, "user_id": USER}, command=command,
                              data_dir=tmp_path)

    assert said["allowed"] and said["level"] == level
