"""A command's open question is answered by whoever may run the command at that moment, not by whoever could once.

The bot asked for the right when the command arrived and never again. A question waits as long as nobody answers it, so
a person taken off the bot, or put on a lower level, could still answer the last question of a command they had begun -
months later, from their own Telegram account - and it ran, with an answer theirs to choose. The same for a command
raised to a higher level, or turned off, and for a group whose level was lowered.
"""

from __future__ import annotations

import json
import sqlite3

import pytest

from test_skipping_the_last_step_runs_the_command import COMMAND, USER, _Chat

GROUP = "-100200"


class _In(_Chat):
    """The same chat, in a group or in private, whose person, group and command can be changed while it waits."""

    def __init__(self, tmp_path, monkeypatch, *, group: bool):
        super().__init__(tmp_path, monkeypatch)
        self.root, self.group = tmp_path, group
        self.set_group(allow=2)

    def _post(self, text):
        super()._post(text)
        if self.group:
            with sqlite3.connect(self.sqlite_path) as connection:
                connection.execute("UPDATE telegram_messages SET chat_id = ?, chat_type = 'supergroup' WHERE message_id = ?",
                                   (GROUP, self.next_id))

    def set_user(self, **fields):
        self._write("telegram_users", {"user_id": USER, "user_type": 2, "active": True, **fields})

    def set_group(self, *, allow: int):
        self._write("telegram_groups", {"group_id": GROUP, "allow_command": allow, "active": True})

    def set_command(self, *, level: int):
        self._write("telegram_support_commands", {**COMMAND, "command_type": level})

    def _write(self, name, record):
        (self.root / f"{name}.json").write_text(json.dumps({name: [record]}), encoding="utf-8")

    def rows(self, sql):
        with sqlite3.connect(self.sqlite_path) as connection:
            return connection.execute(sql).fetchall()


CHANGES = {
    "the person is taken off": (False, lambda chat: chat.set_user(active=False)),
    "the person's level is lowered": (False, lambda chat: chat.set_user(user_type=0)),
    "the command is raised": (False, lambda chat: chat.set_command(level=3)),
    "the command is turned off": (False, lambda chat: chat.set_command(level=-1)),
    "the group's level is lowered": (True, lambda chat: chat.set_group(allow=0)),
}


@pytest.mark.parametrize("group, change", CHANGES.values(), ids=CHANGES)
def test_the_last_answer_of_somebody_without_the_right_runs_nothing(tmp_path, monkeypatch, group, change):
    chat = _In(tmp_path, monkeypatch, group=group)
    chat.start("/spbot_backup LAB251_PG_WAL")
    assert chat.asked("Level?") == 1

    change(chat)
    chat.say("full")

    assert chat.ran == [], "the open question's answer ran the command"
    assert chat.asked("Permission denied for /spbot_backup") == 1, "the refusal was not said"
    [(status, note)] = chat.rows("SELECT status, note FROM telegram_conversation_states")
    assert status == "error" and "permission" in note
    [(metadata,)] = chat.rows("SELECT metadata_json FROM telegram_send_messages WHERE message_text LIKE 'Permission denied%'")
    assert json.loads(metadata)["reply_markup"]["remove_keyboard"] is True, "the keyboard of a closed question stayed"

    chat.say("diff")
    assert chat.ran == [] and chat.asked("Permission denied") == 1, "the refused question still waits for an answer"


@pytest.mark.parametrize("group", [False, True])
def test_the_last_answer_of_somebody_who_still_may_runs_it(tmp_path, monkeypatch, group):
    chat = _In(tmp_path, monkeypatch, group=group)
    chat.start("/spbot_backup LAB251_PG_WAL")
    chat.say("full")

    assert chat.ran and chat.ran[-1][:2] == ["LAB251_PG_WAL", "full"]
    assert chat.asked("Permission denied") == 0
