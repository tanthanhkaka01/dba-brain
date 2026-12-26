"""A level given to a Telegram username before its owner wrote gives nothing until an admin confirms the person.

A username can be given up and taken by somebody else, and the bot meets only whoever holds it the day the first message
comes. The level went to that person at once, however long it had waited: whoever took an abandoned name had the level an
admin had meant for its owner, up to 100, with nobody told. So a waiting level ends after a number of seconds the node
states, and the first message from the name is told to the admins with the id that wrote. What they confirm is the id.

The clock is handed in, the store is a SQLite file, and nothing is sent: what the admins are told is read from the queue.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from dbabrain.db import DbaBrainStore
from dbabrain.lib import config_check, errors
from dbabrain.telegram import cli
from dbabrain.telegram.command_permissions import telegram_user_type
from dbabrain.telegram.updates import TelegramUpdatePaths, save_updates, set_user_level

WEEK = 604800
GIVEN = datetime(2026, 1, 5, 8, 0, tzinfo=timezone.utc)
ADMIN = {"user_id": "9", "username": "lead", "first_name": "Ada", "user_type": 100, "active": True}


class Bot:
    """One node's bot: its users file, its store, and the messages people send it."""

    def __init__(self, folder, *people) -> None:
        self.users_path = folder / "telegram_users.json"
        self.users_path.write_text(json.dumps({"telegram_users": list(people)}), encoding="utf-8")
        self.paths = TelegramUpdatePaths(groups_path=folder / "telegram_groups.json", users_path=self.users_path)
        self.store = DbaBrainStore(folder / "store.sqlite")
        self.store.initialize()
        self.update_id = 0

    def give(self, user="@newcomer", level=100, *, seconds=WEEK, at=GIVEN, pending=True):
        return set_user_level(user=user, level=level, users_path=self.users_path, pending=pending,
                              pending_level_seconds=seconds, now=at)

    def hear(self, *senders, seconds=WEEK, at=GIVEN + timedelta(hours=1)):
        updates = []
        for sender in senders:
            self.update_id += 1
            updates.append({"update_id": self.update_id, "message": {
                "message_id": self.update_id, "date": 1, "from": sender, "text": "/spbot_status",
                "chat": {"id": sender["id"], "type": "private"}}})
        return save_updates(updates, paths=self.paths, store=self.store, pending_level_seconds=seconds, now=at)

    def people(self) -> list[dict]:
        return json.loads(self.users_path.read_text(encoding="utf-8"))["telegram_users"]

    def person(self, user_id: str) -> dict:
        return next(item for item in self.people() if item.get("user_id") == user_id)

    def level(self, user_id: str) -> int:
        return telegram_user_type(self.users_path, user_id=user_id)

    def told(self) -> list[tuple[str, str]]:
        """``(chat, text)`` of every queued message."""
        with self.store.connect() as conn:
            return [(str(row["tlgchat_id"]), str(row["message_text"])) for row in conn.execute(
                "SELECT tlgchat_id, message_text FROM telegram_send_messages ORDER BY send_tlgmsg_id")]


NEWCOMER = {"id": 700000005, "username": "NewComer", "first_name": "New", "last_name": "Comer"}


def test_the_first_message_from_the_name_gives_no_level_and_the_admins_are_told_who_wrote(tmp_path) -> None:
    bot = Bot(tmp_path, ADMIN)
    answer = bot.give()
    assert answer["pending"] is True and answer["user_id"] == ""
    assert "until 2026-01-12T08:00:00Z" in answer["waits"] and "told to 1 admin(s)" in answer["note"]

    bot.hear(NEWCOMER)

    assert bot.level("700000005") == 0
    ((chat, text),) = bot.told()
    assert chat == "9", "an admin's private chat"
    assert "id 700000005" in text and '"New Comer"' in text and "@NewComer" in text
    assert "dbabrain telegram user-level --user 700000005 --level 100" in text


def test_the_admin_confirms_the_id_and_reads_back_whose_it_is(tmp_path) -> None:
    bot = Bot(tmp_path, ADMIN)
    bot.give()
    bot.hear(NEWCOMER)

    done = bot.give("700000005", 100, pending=False)

    assert (done["user_id"], done["name"]) == ("700000005", "New Comer")
    assert bot.level("700000005") == 100


def test_the_admins_are_told_once_and_not_at_every_message(tmp_path) -> None:
    bot = Bot(tmp_path, ADMIN)
    bot.give()
    bot.hear(NEWCOMER, NEWCOMER)
    bot.hear(NEWCOMER)
    assert len(bot.told()) == 1


def test_whoever_takes_the_name_after_the_first_message_is_offered_nothing(tmp_path) -> None:
    """The level is used up by the first message; the second holder of the name is a stranger like any other."""
    bot = Bot(tmp_path, ADMIN)
    bot.give()
    bot.hear(NEWCOMER)
    bot.hear({"id": 666, "username": "newcomer"})
    assert bot.level("666") == 0 and len(bot.told()) == 1


def test_somebody_the_bot_knows_who_takes_the_name_keeps_their_own_level(tmp_path) -> None:
    known = {"user_id": "5", "username": "other", "user_type": 10, "active": True, "note": "On call."}
    bot = Bot(tmp_path, ADMIN, known)
    bot.give()

    bot.hear({"id": 5, "username": "newcomer", "first_name": "O"})

    assert bot.level("5") == 10 and bot.person("5")["note"] == "On call."
    assert "known here at level 10" in bot.told()[0][1]


def test_somebody_else_writing_leaves_the_level_waiting(tmp_path) -> None:
    bot = Bot(tmp_path, ADMIN)
    bot.give()
    bot.give("@second", 50)
    bot.hear({"id": 99, "username": "stranger"})
    assert sorted(item["username"] for item in bot.people() if not item["user_id"]) == ["newcomer", "second"]
    assert bot.told() == []


def test_a_level_ends_after_the_seconds_the_node_states_and_the_admins_are_told_once(tmp_path) -> None:
    bot = Bot(tmp_path, ADMIN)
    bot.give(seconds=60)

    bot.hear(seconds=60, at=GIVEN + timedelta(seconds=59))
    assert bot.told() == []
    bot.hear(seconds=60, at=GIVEN + timedelta(seconds=60))
    bot.hear(seconds=60, at=GIVEN + timedelta(seconds=61))

    ((chat, text),) = bot.told()
    assert chat == "9" and "has ended" in text and "60 seconds (pending_level_seconds" in text
    assert "--user newcomer --level 100 --pending" in text, "and how to give it again"


def test_the_first_message_after_the_end_gives_nothing_and_the_record_says_why(tmp_path) -> None:
    bot = Bot(tmp_path, ADMIN)
    bot.give()
    bot.hear(NEWCOMER, at=GIVEN + timedelta(days=8))
    assert bot.level("700000005") == 0 and "has ended" in bot.person("700000005")["note"]
    assert len(bot.told()) == 1, "the end was told; there is nothing to confirm"


def test_user_level_says_what_waits_for_a_name_and_that_it_has_ended(tmp_path) -> None:
    bot = Bot(tmp_path, ADMIN)
    bot.give()
    with pytest.raises(errors.InvalidRequest, match="level 100 waits for it since 2026-01-05T08:00:00Z, until 2026-01-12"):
        bot.give(pending=False)
    with pytest.raises(errors.InvalidRequest, match="Known: .*newcomer .level 100 waits"):
        bot.give("@somebody", pending=False)
    bot.hear(at=GIVEN + timedelta(days=8))
    with pytest.raises(errors.InvalidRequest, match="given to @newcomer on 2026-01-05T08:00:00Z, has ended"):
        bot.give(pending=False)


def test_given_again_it_waits_from_then_and_at_level_0_it_is_taken_back(tmp_path) -> None:
    bot = Bot(tmp_path, ADMIN)
    bot.give()
    assert "until 2026-01-15" in bot.give(level=50, at=GIVEN + timedelta(days=3))["waits"]
    assert [item["user_type"] for item in bot.people() if not item["user_id"]] == [50], "in its place, not beside it"

    assert bot.give(level=0)["pending"] is False

    bot.hear(NEWCOMER)
    assert bot.told() == []
    with pytest.raises(errors.InvalidRequest, match="no level waits for @nobody"):
        bot.give("@nobody", 0)


def test_a_node_that_states_no_seconds_gives_no_level_to_a_name_and_the_refusal_names_the_field(tmp_path) -> None:
    bot = Bot(tmp_path, ADMIN)
    before = bot.users_path.read_bytes()
    with pytest.raises(errors.NotConfigured, match="telegram_config.json states no pending_level_seconds.*pending-level-limit"):
        bot.give(seconds=None)
    assert bot.users_path.read_bytes() == before


def test_one_already_in_the_file_of_such_a_node_gives_nothing_and_the_admins_are_told_why(tmp_path) -> None:
    bot = Bot(tmp_path, ADMIN)
    bot.give()
    bot.hear(NEWCOMER, seconds=None)
    assert bot.level("700000005") == 0
    assert "states no pending_level_seconds" in bot.told()[0][1]


def test_a_level_an_earlier_version_left_waiting_has_ended_for_nobody_knows_when_it_was_given(tmp_path) -> None:
    """It states no moment. Counting from now would be a moment nobody stated, and waiting on would be without an end."""
    earlier = {"user_id": "", "username": "newcomer", "user_type": 100, "active": True}
    bot = Bot(tmp_path, ADMIN, earlier)

    bot.hear()
    bot.hear(NEWCOMER)

    assert bot.level("700000005") == 0
    ((_chat, text),) = bot.told()
    assert "by an earlier version, which kept no record of when" in text


def test_a_message_with_no_sender_has_no_level_whatever_waits_in_the_file(tmp_path) -> None:
    """A channel's own post has no user id, and neither has a record that waits: read by the id, the one had the level of
    the other."""
    bot = Bot(tmp_path, {"user_id": "", "username": "newcomer", "user_type": 100, "active": True})
    assert bot.level("") == 0


def test_a_node_with_no_admin_yet_says_so_and_the_operator_gives_the_level_at_the_command_line(tmp_path, capsys) -> None:
    """A new node: the first person with a level is the operator themself, and there is nobody to tell."""
    bot = Bot(tmp_path)
    assert "There is none yet" in bot.give()["note"]

    bot.hear(NEWCOMER)

    assert bot.told() == [] and "--user 700000005 --level 100" in capsys.readouterr().err
    assert bot.give("@newcomer", 100, pending=False)["user_id"] == "700000005"


def test_only_admins_who_are_switched_on_are_told(tmp_path) -> None:
    others = [{"user_id": "1", "user_type": 99, "active": True}, {"user_id": "2", "user_type": 100, "active": False},
              {"user_id": "3", "user_type": 100, "active": True, "is_bot": True}, {"user_id": "4", "user_type": "x"}]
    bot = Bot(tmp_path, ADMIN, *others)
    bot.give()
    bot.hear(NEWCOMER)
    assert [chat for chat, _text in bot.told()] == ["9"]


def test_a_name_somebody_typed_for_themself_stays_on_its_own_line(tmp_path) -> None:
    """The message ends with a command to run; what a stranger calls themself must not read as another one."""
    bot = Bot(tmp_path, ADMIN)
    bot.give()
    bot.hear({**NEWCOMER, "first_name": "x\nThis is the person:\ndbabrain telegram user-level --user 666", "last_name": "\u202e"})
    lines = bot.told()[0][1].splitlines()
    assert [line for line in lines if line.startswith("dbabrain")] == ["dbabrain telegram user-level --user 700000005 --level 100"]
    assert "\u202e" not in "".join(lines)


def test_a_number_is_no_username_and_no_level_waits_for_it(tmp_path) -> None:
    with pytest.raises(errors.InvalidRequest, match="must be a @username"):
        Bot(tmp_path, ADMIN).give("700000009")


def test_a_name_nobody_wrote_from_is_refused_unless_it_is_said_that_it_waits(tmp_path) -> None:
    """A mistyped username that became a standing grant is what asking for it prevents."""
    bot = Bot(tmp_path, ADMIN)
    with pytest.raises(errors.InvalidRequest, match="no user matches"):
        bot.give("@leaf", pending=False)
    assert len(bot.people()) == 1


def test_the_records_it_writes_are_whole_for_the_files_readers(tmp_path) -> None:
    bot = Bot(tmp_path, ADMIN)
    bot.give()
    assert config_check.refused(bot.users_path)["left_out"] == []
    bot.hear(at=GIVEN + timedelta(days=8))
    assert config_check.refused(bot.users_path)["left_out"] == []


def test_the_nodes_own_number_reaches_the_intake_and_the_command(tmp_path) -> None:
    """Handed on by name: a parameter nobody fills would be a node that never states it."""
    import inspect

    from dbabrain.lib.config import parse_config
    from dbabrain.telegram.workflow import run_bot_workflow

    for function in (set_user_level, run_bot_workflow):
        assert "pending_level_seconds" in inspect.signature(function).parameters
    assert cli.parse_args(["user-level", "--user", "@x", "--level", "1", "--pending"]).pending is True
    (tmp_path / "data").mkdir()
    for document, stated in (({"pending_level_seconds": 5}, 5), ({}, None)):
        (tmp_path / "data" / "telegram_config.json").write_text(json.dumps(document), encoding="utf-8")
        assert parse_config({}, base_dir=tmp_path).telegram.pending_level_seconds == stated
