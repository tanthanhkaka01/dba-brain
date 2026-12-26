"""A password typed to the bot is used once and kept nowhere: not in the chat, not in the store, not in a later answer.

The answer to a question marked ``secret`` was deleted from the chat and masked in two tables, and its value stayed in a
third: the state of the run, kept when it ended. ``/spbot_list_my_commands`` builds a person's last lines from it, so it
sent the password back into the chat, and that message was stored too. A password given in the command's one line was not
looked at at all: it stayed in the chat, where every member reads it, and in the store three times.
"""

from __future__ import annotations

import copy
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from test_skipping_the_last_step_runs_the_command import COMMAND, USER, _Chat

from dbabrain.db import telegram_command_history
from dbabrain.db.store_telegram import insert_send_message
from dbabrain.telegram.command_processor import process_pending_command_messages, process_pending_conversation_messages
from dbabrain.telegram.stored_secrets import mask_stored_secrets

PASSWORD = "Typed-Passw0rd"

LAB = copy.deepcopy(COMMAND)
LAB.update(command_id=19, command_text="spbot_make_lab")
LAB["action_config"]["conditional_args"] = []
LAB["action_config"]["parameters"] = [
    {"name": "name", "source": "arg", "position": 1, "required": True, "prompt_text": "Name?"},
    {"name": "auth", "source": "arg", "position": 2, "required": True, "prompt_text": "Auth? ref / password"},
    {"name": "ref", "source": "arg", "position": 3, "required": True, "prompt_text": "Which ref?",
     "ask_when": {"parameter": "auth", "equals": "ref"}},
    {"name": "password", "source": "arg", "position": 4, "required": True, "secret": True, "prompt_text": "Password?",
     "ask_when": {"parameter": "auth", "equals": "password"}},
    {"name": "level", "source": "arg", "position": 5, "required": True, "prompt_text": "Level?"},
]


class _Lab(_Chat):
    def __init__(self, tmp_path, monkeypatch):
        super().__init__(tmp_path, monkeypatch)
        self.commands_path.write_text(json.dumps({"telegram_support_commands": [LAB]}), encoding="utf-8")
        self.deleted: list[tuple] = []

    def _pass(self, function, **options):
        return function(sqlite_path=self.sqlite_path, commands_path=self.commands_path,
                        delete_message=lambda *args: self.deleted.append(args), **options)

    def command(self, text):
        self._post(text)
        self.store.sync_telegram_command_messages(command_prefix="/spbot")
        return self._pass(process_pending_command_messages)

    def say(self, text):
        self._post(text)
        return self._pass(process_pending_conversation_messages, question_timeout_seconds=10**9)

    def rows(self, sql, values=()):
        with sqlite3.connect(self.sqlite_path) as connection:
            return connection.execute(sql, values).fetchall()

    def holders(self, value=PASSWORD) -> dict[str, int]:
        """Every table of the store, and how many of its rows hold ``value`` in any column."""
        tables = [name for (name,) in self.rows("SELECT name FROM sqlite_master WHERE type = 'table'")]
        return {table: count for table in tables
                if (count := sum(value in str(row) for row in self.rows(f'SELECT * FROM "{table}"')))}

    def listing(self) -> str:
        return telegram_command_history.render(telegram_command_history.collect(self.store, user_id=USER))


@pytest.fixture
def lab(tmp_path, monkeypatch):
    return _Lab(tmp_path, monkeypatch)


def _asked_up_to_the_level(lab):
    for text in ("/spbot_make_lab", "mine", "password", PASSWORD):
        lab.command(text) if text.startswith("/") else lab.say(text)
    assert lab.asked("Level?") == 1


# --------------------------------------------------------------------------------------- answered a question at a time


def test_a_run_answered_question_by_question_leaves_no_password_when_it_ends(lab):
    _asked_up_to_the_level(lab)
    lab.say("full")

    assert lab.ran == [["mine", "password", "", PASSWORD, "full"]], "the command itself still gets it"
    assert lab.holders() == {} and len(lab.deleted) == 1


def test_while_a_run_goes_on_only_the_state_that_waits_holds_it(lab):
    _asked_up_to_the_level(lab)
    assert lab.holders() == {"telegram_conversation_states": 1}
    assert [status for status, state in lab.rows("SELECT status, state_json FROM telegram_conversation_states")
            if PASSWORD in state] == ["waiting"]


@pytest.mark.parametrize("last, status", [("cancel", "cancelled"), ("back", "waiting")])
def test_a_run_cancelled_or_taken_back_leaves_none(lab, last, status):
    _asked_up_to_the_level(lab)
    lab.say(last)

    assert lab.ran == [] and lab.holders() == {}
    assert lab.rows("SELECT status FROM telegram_conversation_states ORDER BY state_id")[-1] == (status,)


def test_a_run_its_person_leaves_for_another_command_leaves_none(lab):
    _asked_up_to_the_level(lab)
    lab.command("/spbot_make_lab other")

    assert lab.holders() == {}
    assert ("replaced",) in lab.rows("SELECT status FROM telegram_conversation_states")


def test_a_run_whose_command_is_gone_from_the_file_leaves_none(lab):
    """Nobody can say any more which answer was the secret, so none is kept."""
    _asked_up_to_the_level(lab)
    lab.commands_path.write_text(json.dumps({"telegram_support_commands": [COMMAND]}), encoding="utf-8")
    lab.say("full")

    assert lab.holders() == {}
    assert lab.rows("SELECT status FROM telegram_conversation_states ORDER BY state_id")[-1] == ("error",)


def test_a_run_that_fails_leaves_none(lab, monkeypatch):
    from conftest import patch_telegram

    def refused(**_kw):
        raise RuntimeError("the host is down")
    patch_telegram(monkeypatch, "execute_command_action", refused)
    _asked_up_to_the_level(lab)
    lab.say("full")

    assert lab.holders() == {}
    assert ("error", "the host is down") in lab.rows("SELECT status, note FROM telegram_conversation_states")


def test_a_question_nobody_goes_on_with_gives_up_the_password_before_it_and_asks_again_if_answered(lab):
    _asked_up_to_the_level(lab)
    long_ago = (datetime.now(timezone.utc) - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with sqlite3.connect(lab.sqlite_path) as connection:
        connection.execute("UPDATE telegram_conversation_states SET created_at = ?", (long_ago,))

    lab._pass(process_pending_conversation_messages, question_timeout_seconds=3600)
    assert lab.holders() == {}
    assert lab.rows("SELECT COUNT(*) FROM telegram_conversation_states WHERE status = 'waiting'") == [(1,)]

    lab.say("full")          # sent in time, read late
    assert lab.ran == [] and lab.asked("Password?") == 2


# ------------------------------------------------------------------------------------------- given in one line


@pytest.mark.parametrize("line, kept", [
    (f"/spbot_make_lab mine password - {PASSWORD} full", "/spbot_make_lab mine password - *** full"),
    (f"/spbot_make_lab mine password {PASSWORD}", "/spbot_make_lab mine password ***"),
])
def test_a_password_in_the_commands_line_is_masked_in_the_store_and_deleted_from_the_chat(lab, line, kept):
    """The second line puts it one place too early, where this run reads nothing: it is a password there too."""
    lab.command(line)

    assert lab.holders() == {} and len(lab.deleted) == 1
    assert lab.rows("SELECT text FROM telegram_command_messages") == [(kept,)]
    assert lab.rows("SELECT command_payload FROM telegram_command_messages") == [(kept.removeprefix("/spbot"),)]


def test_the_command_still_runs_with_the_password_of_its_line(lab):
    lab.command(f"/spbot_make_lab mine password - {PASSWORD} full")
    assert lab.ran == [["mine", "password", "", PASSWORD, "full"]]


def test_a_command_refused_to_its_sender_leaves_no_password_either(lab, tmp_path):
    (tmp_path / "telegram_users.json").write_text(json.dumps({"telegram_users": []}), encoding="utf-8")
    lab.command(f"/spbot_make_lab mine password - {PASSWORD} full")

    assert lab.ran == [] and lab.holders() == {} and len(lab.deleted) == 1


def test_a_line_said_back_after_an_interruption_has_no_password_in_it(lab):
    lab._post(f"/spbot_make_lab mine password - {PASSWORD} full")
    lab.store.sync_telegram_command_messages(command_prefix="/spbot")
    with sqlite3.connect(lab.sqlite_path) as connection:
        connection.execute("UPDATE telegram_command_messages SET claimed_at = '2020-01-01T00:00:00Z'")

    lab._pass(process_pending_command_messages)

    assert lab.asked("/spbot_make_lab mine password - *** full\nwas interrupted") == 1 and lab.holders() == {}


def test_a_line_with_no_secret_in_it_is_left_as_it_was_typed(lab):
    line = "/spbot_make_lab  mine ref  LAB_REF - full"
    lab.command(line)
    assert lab.rows("SELECT text FROM telegram_messages") == [(line,)] and lab.deleted == []


# -------------------------------------------------------------------------------------------- what is said later


@pytest.mark.parametrize("one_line", [True, False])
def test_the_listing_of_a_persons_commands_shows_that_there_was_one_and_not_which(lab, one_line):
    if one_line:
        lab.command(f"/spbot_make_lab mine password - {PASSWORD} full")
    else:
        _asked_up_to_the_level(lab)
        lab.say("full")
    said = lab.listing()
    assert PASSWORD not in said and "***" in said and "/spbot_make_lab mine password" in said


# --------------------------------------------------------------------------- what a store kept before this was so


@pytest.fixture
def old(lab):
    """A store as an earlier version left it: the password in a closed state, in a command's line, in a listing sent."""
    lab._post(f"/spbot_make_lab mine password - {PASSWORD} full")
    lab.store.sync_telegram_command_messages(command_prefix="/spbot")
    state = json.dumps({"args": ["mine", "password", "", PASSWORD, "full"], "parameter_position": 5})
    with sqlite3.connect(lab.sqlite_path) as connection:
        connection.execute("UPDATE telegram_command_messages SET command_status = 1")
        connection.execute("INSERT INTO telegram_conversation_states (chat_id, user_id, command_id, command_text, state_key, status, "
                           "wait_after_message_id, state_json) VALUES (?, ?, 19, 'spbot_make_lab', 'level', 'done', 1, ?)",
                           (USER, USER, state))
    with lab.store.connect() as conn:
        for chat_id in (USER, "another chat"):
            insert_send_message(conn, tlgchat_id=chat_id, message_text=f"1. /spbot_make_lab mine password '' {PASSWORD} full",
                                metadata={"action_result": {"stdout": f"x {PASSWORD}"}})
    return lab


def test_the_rows_an_earlier_version_left_are_counted_first_and_nothing_is_changed(old):
    before = old.holders()
    found = mask_stored_secrets(sqlite_path=old.sqlite_path, commands_path=old.commands_path)

    assert found == {"applied": False, "commands": ["spbot_make_lab"], "states": 1, "command_messages": 1, "sent_messages": 1}
    assert old.holders() == before and PASSWORD not in str(found)


def test_applied_they_hold_no_password_and_a_second_run_finds_nothing(old):
    mask_stored_secrets(sqlite_path=old.sqlite_path, commands_path=old.commands_path, apply=True)

    # What was sent to another chat is no listing of this person's commands: the same word there is somebody else's.
    assert old.holders() == {"telegram_send_messages": 1}
    assert old.rows("SELECT state_json FROM telegram_conversation_states") == [(json.dumps(
        {"args": ["mine", "password", "", "***", "full"], "parameter_position": 5, "secret_positions": [4]}, sort_keys=True),)]
    again = mask_stored_secrets(sqlite_path=old.sqlite_path, commands_path=old.commands_path, apply=True)
    assert [again[name] for name in ("states", "command_messages", "sent_messages")] == [0, 0, 0]


def test_a_run_that_still_waits_is_not_touched(lab):
    """It needs the answer to go on; it gives it up by itself when it ends."""
    _asked_up_to_the_level(lab)
    mask_stored_secrets(sqlite_path=lab.sqlite_path, commands_path=lab.commands_path, apply=True)
    lab.say("full")
    assert lab.ran == [["mine", "password", "", PASSWORD, "full"]]


def test_the_command_is_run_from_the_apps_own_line(old, monkeypatch):
    from types import SimpleNamespace

    from dbabrain.telegram import cli

    args = cli.parse_args(["mask-stored-secrets", "--commands-path", str(old.commands_path), "--apply"])
    config = SimpleNamespace(store=old.sqlite_path, runtime_dir=str(old.sqlite_path.parent), telegram=SimpleNamespace(
        resolved_bot_token="", api_url="", timeout_seconds=1, level_chat_map={}, send_per_chat=1, send_threads=1,
        question_timeout_seconds=1, pending_level_seconds=None))
    done = cli.call_telegram_function(telegram_function=args.telegram_function, args=args, config=config, config_path="x")
    assert done["applied"] is True and done["states"] == 1


def test_a_pass_hands_the_deletion_to_both_halves(monkeypatch):
    """The workflow gave it to the answers only, so a command's own line could not be deleted."""
    from dbabrain.telegram import workflow

    handed: dict[str, object] = {}
    for name in ("fetch_and_save_updates", "save_command_messages_from_messages", "check_cli_background_tasks", "send_pending_messages"):
        monkeypatch.setattr(workflow, name, lambda **_kw: {})
    for name in ("process_pending_command_messages", "process_pending_conversation_messages"):
        monkeypatch.setattr(workflow, name, lambda _name=name, **kw: handed.__setitem__(_name, kw.get("delete_message")) or {})
    workflow.run_bot_workflow(bot_token="t", sqlite_path="x", config_path="x")
    assert len(handed) == 2 and all(callable(one) for one in handed.values())

