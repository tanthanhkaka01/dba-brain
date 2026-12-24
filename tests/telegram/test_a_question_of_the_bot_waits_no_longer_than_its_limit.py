"""A question of a bot command has an end: an answer that comes later runs nothing.

A question waited as long as nobody answered it. A word typed in the chat months afterwards, meant for somebody else, was
the last answer of a command its person had forgotten, and the command ran with it. The limit is the node's
(`question_timeout_seconds` of `telegram_config.json`, 3600 when it states none), and it is counted to the moment the
answer was sent: one given in time while the bot was away is in time.
"""

from __future__ import annotations

import copy
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from test_skipping_the_last_step_runs_the_command import COMMAND, USER, _Chat

from dbabrain.lib.config import load_config
from dbabrain.telegram import workflow
from dbabrain.telegram.command_processor import process_pending_conversation_messages

ASKED = datetime(2026, 1, 10, 8, 0, tzinfo=timezone.utc)


class _Clocked(_Chat):
    """The same chat, in which a question was asked at :data:`ASKED` and an answer has a time of its own."""

    def __init__(self, tmp_path, monkeypatch, command=COMMAND):
        super().__init__(tmp_path, monkeypatch)
        self.deleted: list[tuple] = []
        self.commands_path.write_text(json.dumps({"telegram_support_commands": [command]}), encoding="utf-8")
        self.start("/spbot_backup LAB251_PG_WAL")
        assert self.asked("Level?") == 1
        self._run("UPDATE telegram_conversation_states SET created_at = ?", (ASKED.strftime("%Y-%m-%dT%H:%M:%SZ"),))

    def _run(self, sql, values=()):
        with sqlite3.connect(self.sqlite_path) as connection:
            return connection.execute(sql, values).fetchall()

    def answer(self, text, *, after: timedelta, **limit):
        self.next_id += 1
        self.store.upsert_telegram_messages([{
            "update_id": self.next_id, "message_id": self.next_id, "message_date": int((ASKED + after).timestamp()),
            "chat_id": USER, "chat_type": "private", "user_id": USER, "text": text,
            "raw": {"from": {"id": int(USER), "username": "op"}}}])
        return process_pending_conversation_messages(
            sqlite_path=self.sqlite_path, commands_path=self.commands_path,
            delete_message=lambda *args: self.deleted.append(args), **limit)

    def state(self):
        return self._run("SELECT status, note FROM telegram_conversation_states")[-1]


def test_an_answer_after_the_limit_runs_nothing_and_says_so(tmp_path, monkeypatch):
    chat = _Clocked(tmp_path, monkeypatch)

    chat.answer("full", after=timedelta(hours=1, seconds=1))

    assert chat.ran == []
    assert chat.asked("/spbot_backup: this question waited longer than 3600 seconds and is closed. Nothing was run") == 1
    assert chat.state()[0] == "cancelled" and "after more than 3600 s" in chat.state()[1]
    [(metadata,)] = chat._run("SELECT metadata_json FROM telegram_send_messages WHERE message_text LIKE '%waited longer%'")
    assert json.loads(metadata)["reply_markup"]["remove_keyboard"] is True, "the keyboard of a closed question stayed"
    assert chat._run("SELECT DISTINCT status FROM telegram_workflow_steps WHERE status = 'active'") == []

    chat.answer("diff", after=timedelta(hours=1, seconds=2))
    assert chat.ran == [] and chat.asked("waited longer") == 1, "the closed question still takes an answer"


def test_an_answer_in_time_runs_the_command_however_late_the_bot_reads_it(tmp_path, monkeypatch):
    """The answer is a year old when this test reads it, as after an outage: it was sent in time."""
    chat = _Clocked(tmp_path, monkeypatch)

    chat.answer("full", after=timedelta(hours=1))

    assert chat.ran and chat.ran[-1][:2] == ["LAB251_PG_WAL", "full"]
    assert chat.asked("waited longer") == 0


@pytest.mark.parametrize("limit, after, runs", [(120, 119, True), (120, 121, False), (86400, 7200, True)])
def test_the_limit_is_the_nodes_own(tmp_path, monkeypatch, limit, after, runs):
    chat = _Clocked(tmp_path, monkeypatch)

    chat.answer("full", after=timedelta(seconds=after), question_timeout_seconds=limit)

    assert bool(chat.ran) is runs
    assert chat.asked("waited longer than 120 seconds") == (0 if runs else 1)


def test_a_password_typed_too_late_is_taken_out_of_the_chat_all_the_same(tmp_path, monkeypatch):
    command = copy.deepcopy(COMMAND)
    command["action_config"]["parameters"][1] = {
        "name": "backup_type", "source": "arg", "position": 2, "required": True, "validator": "text",
        "prompt_text": "Level? the password", "input_type": "password", "secret": True}
    chat = _Clocked(tmp_path, monkeypatch, command)

    chat.answer("typed-too-late", after=timedelta(days=30))

    assert chat.ran == [] and len(chat.deleted) == 1
    assert "typed-too-late" not in str(chat._run("SELECT text, raw_json FROM telegram_messages"))


@pytest.mark.parametrize("stated, read", [({}, 3600), ({"question_timeout_seconds": 600}, 600)])
def test_the_setting_reaches_the_pass_from_the_nodes_file(tmp_path, monkeypatch, stated, read):
    from dbabrain.telegram import cli

    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "telegram_config.json").write_text(json.dumps({"enabled": True, **stated}), encoding="utf-8")
    (tmp_path / "config.json").write_text(json.dumps({"timezone": "UTC"}), encoding="utf-8")
    config = load_config(tmp_path / "config.json")
    assert config.telegram.question_timeout_seconds == read

    handed: list[int] = []
    for name in ("fetch_and_save_updates", "save_command_messages_from_messages", "process_pending_command_messages",
                 "check_cli_background_tasks", "send_pending_messages"):
        monkeypatch.setattr(workflow, name, lambda **_kw: {})
    monkeypatch.setattr(workflow, "process_pending_conversation_messages",
                        lambda **kw: handed.append(kw["question_timeout_seconds"]) or {})
    args = cli.parse_args(["--config", str(tmp_path / "config.json"), "run-workflow"])
    cli.call_telegram_function(telegram_function=workflow.run_bot_workflow, args=args, config=config,
                               config_path=str(tmp_path / "config.json"))

    assert handed == [read]
