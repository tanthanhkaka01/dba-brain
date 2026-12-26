"""A level given to a Telegram username before its owner has written to the bot.

There is no Bot API call that turns a username into a user id, so a level may be given to a name alone
(``user-level --pending``) and has to wait for the person. But a Telegram username can be given up and taken by
somebody else, and the bot sees only who holds it the day the first message comes. Until 2.9 that person had the level
at once, however long it had waited. So a waiting level is a word to the admins and never a right:

- it **ends** after ``pending_level_seconds`` of ``data/telegram_config.json``, counted from the moment its record
  states (``level_given_at``, UTC). A record of an earlier version states no moment: nobody can say that it has not
  ended, so it has, on the first pass that finds it;
- the **first message** from the name uses it up. The person is recorded at level 0 with their own id, and the admins are
  told the id, the name and the command that gives *that id* the level - they confirm a person, not a name;
- a node that states no ``pending_level_seconds`` gives none (``user-level`` refuses it by the field's name), and one
  already in the file gives nothing.

The admins are the people of ``telegram_users.json`` at the admin level, each told in their private chat - where a
person's chat id is their user id. A person is told of once: the record that waited is gone with their first message.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from typing import Any

from dbabrain.lib.earlier_defaults import PENDING_LEVEL_FIELD
from dbabrain.lib.mcp_rights import shipped_admin_level
from dbabrain.lib.target_flags import is_record_active

#: When the level was given, on a record that has no ``user_id`` yet. UTC.
GIVEN_AT = "level_given_at"
_MOMENT = "%Y-%m-%dT%H:%M:%SZ"
_UNSTATED = f"data/telegram_config.json states no {PENDING_LEVEL_FIELD}"


def moment(at: datetime) -> str:
    return at.astimezone(timezone.utc).strftime(_MOMENT)


def _given(record: dict[str, Any]) -> datetime | None:
    try:
        return datetime.strptime(str(record.get(GIVEN_AT) or ""), _MOMENT).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def user_type(record: dict[str, Any]) -> int:
    """A record's level; 0 for one that is no number - the file is read as it is here, and one bad record must not stop
    the bot from hearing everybody else."""
    try:
        return int(record.get("user_type") or 0)
    except (TypeError, ValueError):
        return 0


def level_of(record: dict[str, Any]) -> int:
    """The level that waits on a record - 0 on one that belongs to a person, or whose level has ended."""
    return 0 if str(record.get("user_id") or "").strip() else user_type(record)


def new_record(name: str, level: int, *, now: datetime) -> dict[str, Any]:
    return {
        "user_id": "", "is_bot": False, "user_type": int(level), GIVEN_AT: moment(now),
        "first_name": "", "last_name": "", "username": name, "language_code": "", "active": True,
        "note": "A level given by user-level to a username nobody has written from yet. It gives nothing until an admin "
                "confirms the person who writes.",
    }


def describe(record: dict[str, Any], *, seconds: int | None) -> str:
    """What stands on a record with no id, for the listing and the refusals of ``user-level``."""
    if not level_of(record):
        return str(record.get("note") or "no level waits for it")
    given = _given(record)
    if seconds is None:
        return f"level {level_of(record)} was given to it and gives nothing: {_UNSTATED}"
    if given is None:
        return f"level {level_of(record)} was given to it by an earlier version, at a moment nobody recorded: it has ended"
    return (f"level {level_of(record)} waits for it since {moment(given)}, until "
            f"{moment(given + timedelta(seconds=seconds))}")


def end_overdue(records: list[dict[str, Any]], *, seconds: int | None, now: datetime) -> list[str]:
    """End each waiting level whose time is over, in place, and what to tell the admins of each - once: a record that has
    ended states level 0 and is kept, its note saying what became of it."""
    told = []
    for record in records if seconds is not None else ():
        level, given, name = level_of(record), _given(record), record.get("username")
        if not level or (given is not None and now < given + timedelta(seconds=seconds)):
            continue
        why = (f"Level {level}, given to @{name} on {moment(given)}, has ended: nobody wrote to the bot from that username "
               f"in {seconds} seconds ({PENDING_LEVEL_FIELD} of data/telegram_config.json)." if given is not None else
               f"Level {level} was given to @{name} by an earlier version, which kept no record of when. Nobody can say "
               "that it still holds, so it has ended.")
        record.update(user_type=0, note=why)
        record.pop(GIVEN_AT, None)
        told.append(f"[Telegram] A level given to a username has ended\n{why}\nTo give it again:\n"
                    f"dbabrain telegram user-level --user {name} --level {level} --pending")
    return told


def claim(records: list[dict[str, Any]], person: dict[str, Any], *, known_level: int | None,
          seconds: int | None, now: datetime) -> tuple[bool, str]:
    """Take what waits for the username of somebody who wrote off ``records``: ``(was there one, what to tell the admins)``.

    ``person`` keeps the level they have - ``known_level``, or 0 for somebody seen for the first time (``None``), whose
    record then says why they were expected. Nothing is told of a level that ended (that was said when it did) or that is
    no more than they have."""
    name = str(person.get("username") or "").casefold()
    found = next((item for item in records if name and str(item.get("username") or "").casefold() == name), None)
    if found is None:
        return False, ""
    records.remove(found)
    level = level_of(found)
    if known_level is None:
        person["note"] = (f"First seen {moment(now)}. Level {level} had been given to this username; an admin decides."
                          if level else str(found.get("note") or ""))
    if level <= (known_level or 0):
        return True, ""
    given = _given(found)
    # Telegram's own words for a person, typed by them: one line each, so that none of it reads as this message's.
    called = " ".join("".join(char if char.isprintable() else " " for char in
                              f"{person.get('first_name') or ''} {person.get('last_name') or ''}").split())
    return True, "\n".join([
        "[Telegram] A level waits for your word",
        f"The bot heard from @{person['username']}: id {person['user_id']}, name \"{called}\", "
        + ("for the first time." if known_level is None else f"known here at level {known_level}."),
        f"Level {level} had been given to that username{f' on {moment(given)}' if given else ''}, before its owner wrote."
        + (f" It gives nothing of itself: {_UNSTATED}." if seconds is None else ""),
        "A username can change hands. The level is theirs only when an admin says that this is the person; until then "
        f"theirs is {known_level or 0}.",
        "This is the person - on the node that schedules:",
        f"dbabrain telegram user-level --user {person['user_id']} --level {level}",
        "It is not: nothing to do. The level no longer waits for the username.",
    ])


def admin_chats(users: list[dict[str, Any]]) -> list[str]:
    """The private chats of the node's admins on Telegram."""
    return [str(user["user_id"]) for user in users
            if str(user.get("user_id") or "").strip() and not user.get("is_bot") and is_record_active(user)
            and user_type(user) >= shipped_admin_level()]


def tell(store: Any, users: list[dict[str, Any]], notices: list[str]) -> None:
    """Queue each notice to every admin; said on stderr too, which is all there is on a node with no admin yet."""
    from dbabrain.db.queue_message import queue_message, store_block_from

    for text in notices:
        print(text, file=sys.stderr)
        for chat_id in admin_chats(users):
            queue_message({"store": store_block_from(store), "message_type": "warning", "chat_id": chat_id, "text": text,
                           "note": "A level given to a Telegram username", "source_type": "telegram_users"},
                          fallback_store=store)


__all__ = ["GIVEN_AT", "admin_chats", "claim", "describe", "end_overdue", "level_of", "moment", "new_record", "tell",
           "user_type"]
