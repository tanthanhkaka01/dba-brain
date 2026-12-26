from __future__ import annotations

from dbabrain.lib import errors
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dbabrain.lib import data_sources
from dbabrain.lib.file_lock import FileLock
from dbabrain.lib.earlier_defaults import PENDING_LEVEL_FIELD
from dbabrain.db import DbaBrainStore
from dbabrain.telegram import pending_levels
from dbabrain.telegram.api import get_updates
from dbabrain.lib.paths import DEFAULT_DATA_DIR  # noqa: F401 - one definition, see that module


GROUPS_PATH = DEFAULT_DATA_DIR / "telegram_groups.json"
USERS_PATH = DEFAULT_DATA_DIR / "telegram_users.json"


def fetch_and_save_updates(
    *,
    bot_token: str,
    api_url: str = "https://api.telegram.org",
    timeout_seconds: int = 20,
    offset: int | None = None,
    limit: int | None = None,
    allowed_updates: list[str] | None = None,
    data_dir: str | Path = DEFAULT_DATA_DIR,
    sqlite_path: str | Path | None = None,
    pending_level_seconds: int | None = None,
) -> dict[str, Any]:
    result = get_updates(
        bot_token=bot_token,
        api_url=api_url,
        timeout_seconds=timeout_seconds,
        offset=offset,
        limit=limit,
        allowed_updates=allowed_updates,
    )
    updates = result.get("result") or []
    next_update_offset = get_next_update_offset(updates)
    paths = TelegramUpdatePaths.from_data_dir(data_dir)
    if sqlite_path is None:
        raise errors.InvalidRequest("sqlite_path is required for saving Telegram messages.")
    store = DbaBrainStore(sqlite_path)
    saved = save_updates(updates, paths=paths, store=store, pending_level_seconds=pending_level_seconds)
    return {
        "ok": True,
        "updates": len(updates),
        "next_update_offset": next_update_offset,
        "saved": saved,
        "paths": {
            "messages": str(store.sqlite_path),
            "groups": str(paths.groups_path),
            "users": str(paths.users_path),
        },
    }


def get_next_update_offset(updates: list[dict[str, Any]]) -> int | None:
    update_ids = [int(item["update_id"]) for item in updates if item.get("update_id") is not None]
    if not update_ids:
        return None
    return max(update_ids) + 1


class TelegramUpdatePaths:
    def __init__(self, *, groups_path: Path, users_path: Path) -> None:
        self.groups_path = groups_path
        self.users_path = users_path

    @classmethod
    def from_data_dir(cls, data_dir: str | Path) -> "TelegramUpdatePaths":
        base_dir = Path(data_dir)
        return cls(
            groups_path=base_dir / "telegram_groups.json",
            users_path=base_dir / "telegram_users.json",
        )


def save_updates(
    updates: list[dict[str, Any]],
    *,
    paths: TelegramUpdatePaths | None = None,
    store: DbaBrainStore,
    pending_level_seconds: int | None = None,
    now: datetime | None = None,
) -> dict[str, int]:
    """``pending_level_seconds`` is the node's own number (``telegram_config.json``); ``None``, it states none."""
    target_paths = paths or TelegramUpdatePaths(
        groups_path=GROUPS_PATH,
        users_path=USERS_PATH,
    )
    # Both routing files are read here and written at the end, every second. An operator's
    # `group-level` or `user-level` landing in between was overwritten by this write, so the
    # read-modify-write holds each file's lock - always groups first, then users, the order
    # every writer takes them in, so two writers never wait on each other.
    with FileLock(target_paths.groups_path), FileLock(target_paths.users_path):
        return _save_updates_unlocked(updates, target_paths=target_paths, store=store,
                                      pending_level_seconds=pending_level_seconds,
                                      now=now or datetime.now(timezone.utc))


def _save_updates_unlocked(
    updates: list[dict[str, Any]],
    *,
    target_paths: TelegramUpdatePaths,
    store: DbaBrainStore,
    pending_level_seconds: int | None,
    now: datetime,
) -> dict[str, int]:
    # One reader for both files (common.data_sources). The writes below stay here:
    # this app owns the file, and owning it is what makes it the only writer.
    # Raw: this is the files' one writer, and a record a reader leaves out is still theirs to keep.
    groups_data = data_sources.load_telegram_groups(target_paths.groups_path, raw=True)
    users_data = data_sources.load_telegram_users(target_paths.users_path, raw=True)

    messages: list[dict[str, Any]] = []
    groups_by_id = {str(item.get("group_id", "")): item for item in groups_data}
    users_by_id = {str(item.get("user_id", "")): item for item in users_data
                   if str(item.get("user_id") or "").strip()}
    pending_users = [item for item in users_data if not str(item.get("user_id") or "").strip()]
    groups_changed = False
    # Every pass, whether anybody wrote or not: a level given to a username ends on its own day.
    notices = pending_levels.end_overdue(pending_users, seconds=pending_level_seconds, now=now)
    users_changed = bool(notices)

    for update in updates:
        message = extract_message(update)
        if not message:
            continue

        saved_message = build_message_record(update, message)
        messages.append(saved_message)

        chat = message.get("chat") or {}
        if is_group_chat(chat):
            group = build_group_record(chat)
            existing_group = groups_by_id.get(group["group_id"], {})
            merged_group = merge_group_record(existing_group, group)
            if merged_group != existing_group:
                groups_by_id[group["group_id"]] = merged_group
                groups_changed = True
            # Telegram made the group a supergroup: the old chat's last message names the new id,
            # the new chat's first names the old one. Either carries the old row's settings over.
            moved = migration_of(message)
            if moved and migrate_group(groups_by_id, old_id=moved[0], new_id=moved[1], chat=chat):
                groups_changed = True

        for user in iter_message_users(message):
            user_record = build_user_record(user)
            existing_user = users_by_id.get(user_record["user_id"], {})
            # A level given to this username before its owner wrote waits with no id. Their first message
            # uses it up and gives them nothing: whoever holds the name today is for an admin to say.
            claimed, notice = pending_levels.claim(
                pending_users, user_record, seconds=pending_level_seconds, now=now,
                known_level=pending_levels.user_type(existing_user) if existing_user else None)
            users_changed = users_changed or claimed
            if notice:
                notices.append(notice)
            merged_user = merge_user_record(existing_user, user_record)
            if merged_user != existing_user:
                users_by_id[user_record["user_id"]] = merged_user
                users_changed = True

    saved_messages = store.upsert_telegram_messages(messages)
    # Before the files: a pass cut between the two tells an admin twice, never not at all.
    pending_levels.tell(store, list(users_by_id.values()), notices)
    if groups_changed:
        write_json_list(target_paths.groups_path, root_key="telegram_groups", items=list(groups_by_id.values()))
    if users_changed:
        write_json_list(target_paths.users_path, root_key="telegram_users",
                        items=list(users_by_id.values()) + pending_users)

    return {
        "messages": saved_messages,
        "groups": len(groups_by_id),
        "users": len(users_by_id),
        "groups_changed": int(groups_changed),
        "users_changed": int(users_changed),
        "level_notices": len(notices),
    }


def extract_message(update: dict[str, Any]) -> dict[str, Any] | None:
    for key in ("message", "edited_message", "channel_post", "edited_channel_post"):
        value = update.get(key)
        if isinstance(value, dict):
            return value
    return None


def iter_message_users(message: dict[str, Any]) -> list[dict[str, Any]]:
    users: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    def add_user(user: Any) -> None:
        if not isinstance(user, dict) or user.get("id") is None:
            return
        user_id = str(user.get("id"))
        if user_id in seen_ids:
            return
        seen_ids.add(user_id)
        users.append(user)

    add_user(message.get("from"))
    for member in message.get("new_chat_members") or []:
        add_user(member)
    return users


def build_message_record(update: dict[str, Any], message: dict[str, Any]) -> dict[str, Any]:
    chat = message.get("chat") or {}
    user = message.get("from") or {}
    return {
        "update_id": update.get("update_id"),
        "message_id": message.get("message_id"),
        "message_date": message.get("date"),
        "chat_id": str(chat.get("id", "")),
        "chat_type": str(chat.get("type", "")),
        "user_id": str(user.get("id", "")) if user.get("id") is not None else "",
        "text": str(message.get("text") or message.get("caption") or ""),
        "raw": message,
    }


def build_group_record(chat: dict[str, Any]) -> dict[str, Any]:
    group_id = str(chat.get("id", ""))
    title = str(chat.get("title") or chat.get("username") or chat.get("first_name") or "")
    return {
        "group_id": group_id,
        "title": title,
        "group_type": str(chat.get("type") or "group"),
        "notify_level": "",
        "source_notify_level": "",
        "allow_command": 0,
        "active": True,
        "note": "Loaded from Telegram getUpdates.",
    }


#: What a group's row says about WHAT IT IS FOR - carried to the new id when Telegram makes the
#: group a supergroup. Identity (id, title, type), the switch and the row's own note are the new chat's.
_IDENTITY_FIELDS = ("group_id", "title", "group_type", "active", "note")


def migration_of(message: dict[str, Any]) -> tuple[str, str] | None:
    """``(old_id, new_id)`` when this message records Telegram turning a group into a supergroup."""
    chat_id = str((message.get("chat") or {}).get("id", ""))
    if message.get("migrate_to_chat_id"):
        return chat_id, str(message["migrate_to_chat_id"])
    if message.get("migrate_from_chat_id"):
        return str(message["migrate_from_chat_id"]), chat_id
    return None


def migrate_group(groups_by_id: dict[str, dict[str, Any]], *, old_id: str, new_id: str,
                  chat: dict[str, Any] | None = None, when: str = "") -> bool:
    """Carry the old row's settings to the new id and retire the old row; True when anything changed.

    When Telegram upgrades a group to a supergroup (an admin change, a history setting) the chat
    gets a new id and every message after it arrives under that id. Discovered as a new chat, the
    row was inert - no level, no commands - so an alert group that moved lost its alerts in
    silence, and on 2026-10-31 a question in *System - AI assists* waited, unread, under its new
    id. The new row takes the old row's level, command level and every other setting; the old row
    is kept, ``active: false``, with a note naming its successor - it is the history of where
    messages went, and an inactive row routes nothing.

    Idempotent: a row already retired by this move changes nothing, so a setting changed on the new
    row since is never overwritten by a second pass.
    """
    old = groups_by_id.get(str(old_id))
    if not old or str(old_id) == str(new_id):
        return False
    if old.get("active") is False and str(new_id) in str(old.get("note", "")):
        return False
    when = when or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    new = groups_by_id.get(str(new_id)) or build_group_record(chat or {"id": new_id, "type": "supergroup"})
    for key, value in old.items():
        if key not in _IDENTITY_FIELDS:
            new[key] = value
    new["group_id"] = str(new_id)
    new["title"] = str((chat or {}).get("title") or new.get("title") or old.get("title") or "")
    new["group_type"] = str((chat or {}).get("type") or "supergroup")
    new["active"] = True
    new["note"] = (f"Telegram made group {old_id} a supergroup with this id ({when}); its settings were carried "
                   f"over. Earlier: {old.get('note', '')}").strip()
    old["active"] = False
    old["note"] = (f"Superseded by {new_id}: Telegram made this group a supergroup ({when}). "
                   f"{old.get('note', '')}").strip()
    groups_by_id[str(new_id)] = new
    return True


def migrate_group_record(*, from_id: str, to_id: str, groups_path: Path | None = None) -> dict[str, Any]:
    """``group-migrate``: the same move by hand - for one the intake did not see (it happened before
    this version) or a groups file restored from before it."""
    path = Path(groups_path) if groups_path else GROUPS_PATH
    with FileLock(path):
        records = load_json_list(path, root_key="telegram_groups")
        by_id = {str(item.get("group_id", "")): item for item in records}
        if str(from_id) not in by_id:
            raise errors.InvalidRequest(f"no group {from_id} in {path}.")
        before = {key: dict(value) for key, value in by_id.items() if key in (str(from_id), str(to_id))}
        known = set(by_id)
        changed = migrate_group(by_id, old_id=str(from_id), new_id=str(to_id))
        if changed:
            ordered = [by_id[str(item.get("group_id", ""))] for item in records]
            if str(to_id) not in known:
                ordered.append(by_id[str(to_id)])
            write_json_list(path, root_key="telegram_groups", items=ordered)
        return {"changed": changed, "before": before,
                "after": {key: by_id[key] for key in (str(from_id), str(to_id)) if key in by_id},
                "path": str(path)}


def merge_group_record(existing_group: dict[str, Any], update_group: dict[str, Any]) -> dict[str, Any]:
    if not existing_group:
        return update_group

    merged = existing_group.copy()
    for key in ("title", "group_type"):
        value = update_group.get(key)
        if value:
            merged[key] = value
    return merged


def build_user_record(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "user_id": str(user.get("id", "")),
        "is_bot": bool(user.get("is_bot", False)),
        "user_type": 0,
        "first_name": str(user.get("first_name") or ""),
        "last_name": str(user.get("last_name") or ""),
        "username": str(user.get("username") or ""),
        "language_code": str(user.get("language_code") or ""),
        "active": True,
        "note": "Loaded from Telegram getUpdates.",
    }


def merge_user_record(existing_user: dict[str, Any], update_user: dict[str, Any]) -> dict[str, Any]:
    if not existing_user:
        return update_user

    merged = existing_user.copy()
    for key in ("is_bot", "first_name", "last_name", "username", "language_code"):
        merged[key] = update_user.get(key, merged.get(key))
    return merged


def is_group_chat(chat: dict[str, Any]) -> bool:
    try:
        chat_id = int(chat.get("id", 0))
    except (TypeError, ValueError):
        chat_id = 0
    return chat_id < 0 and str(chat.get("type", "")).lower() in ("group", "supergroup", "channel")


def load_json_list(path: Path, *, root_key: str) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig") as file:
        data = json.load(file)
    return [item for item in data.get(root_key, []) if isinstance(item, dict)]


def write_json_list(path: Path, *, root_key: str, items: list[dict[str, Any]]) -> None:
    """Rewrite a groups/users file atomically: ``telegram_groups.json`` is the routing table, and a
    write cut off halfway used to leave it empty - every alert without a chat."""
    from dbabrain.lib.json_io import atomic_write_text

    atomic_write_text(path, json.dumps({root_key: items}, ensure_ascii=False, indent=2) + "\n")


#: The notify levels this estate routes on. Not a closed set in the config — `notify_level` is a
#: free string that `telegram_config.json`'s level map and each app's `notify` block agree on — but
#: these are the ones the shipped catalogue uses, and offering them beats leaving a reader to guess
#: which spelling the router expects.
KNOWN_NOTIFY_LEVELS: tuple[str, ...] = (
    "logging", "warning", "error", "critical",
    "sla", "backup", "restore", "sql", "control", "test",
    # 0.34.0: the chat the AI assistant answers in (data/ai_assist.json telegram_chat).
    "ai_assist",
    # A chat of its own for the changes of the MCP users (data/mcp_tools.json notice_level).
    "mcp",
)


def add_group(
    *,
    group_id: str,
    level: str = "",
    title: str = "",
    allow_command: int | None = None,
    bot_token: str = "",
    groups_path: Path | None = None,
    api_url: str = "",
    verify: bool = True,
) -> dict[str, Any]:
    """Edit the groups file under its lock - the workflow writes it every second."""
    with FileLock(Path(groups_path) if groups_path else GROUPS_PATH):
        return _add_group_unlocked(group_id=group_id, level=level, title=title, allow_command=allow_command, bot_token=bot_token, groups_path=groups_path, api_url=api_url, verify=verify)


def _add_group_unlocked(
    *,
    group_id: str,
    level: str = "",
    title: str = "",
    allow_command: int | None = None,
    bot_token: str = "",
    groups_path: Path | None = None,
    api_url: str = "",
    verify: bool = True,
) -> dict[str, Any]:
    """Register a chat the bot has never been spoken to in.

    `save-updates` learns a group from `getUpdates`, which only ever reports a chat somebody has
    **posted in**. So standing a node up meant going to nine chats and typing something in each,
    then hoping the intake had run before `group-level` was reached - and `group-level` refuses
    outright until then, with "no groups in telegram_groups.json". A brand-new alert chat that
    nobody has written in yet cannot be configured at all, which is the normal state of a chat
    created *for* alerts.

    **The chat id is verified with Telegram rather than trusted.** A wrong id is the failure this
    command would otherwise introduce: alerts route to a chat that does not exist, or - worse, and
    entirely possible with a mistyped digit - to somebody else's. `getChat` answers with the title,
    which is written down, so the operator reads back the name of the chat they actually configured
    instead of the number they typed. Pass ``verify=False`` only where there is no token to check
    with; the entry is then marked so the file itself says it was never confirmed.
    """
    path = Path(groups_path) if groups_path else GROUPS_PATH
    wanted = str(group_id or "").strip()
    if not wanted:
        raise errors.InvalidRequest("group_id is required: the numeric chat id, e.g. -1001234567890.")

    confirmed_title, confirmed_type, verified = str(title or "").strip(), "", False
    if verify:
        if not str(bot_token or "").strip():
            raise errors.NotConfigured(
                "no bot token, so the chat id cannot be confirmed. Store one and run "
                "`telegram use-bot --ref <SECRET_REF>` first, or pass verify=False to write the "
                "entry unconfirmed.")
        from dbabrain.telegram.api import DEFAULT_TELEGRAM_API_URL, call_telegram_api

        answer = call_telegram_api(
            bot_token=str(bot_token), method_name="getChat", payload={"chat_id": wanted},
            api_url=api_url or DEFAULT_TELEGRAM_API_URL)
        chat = answer.get("result") or {}
        # Telegram's own title wins over anything typed: the point of asking is to find out.
        confirmed_title = str(chat.get("title") or chat.get("username") or confirmed_title)
        confirmed_type = str(chat.get("type") or "")
        verified = True

    records = load_json_list(path, root_key="telegram_groups")
    existing = next((item for item in records if str(item.get("group_id", "")) == wanted), None)
    if existing is not None:
        # Not an error: re-running a registration is how a node is brought back to a known state,
        # and refusing would make this command unusable in the script that stands a node up.
        before = dict(existing)
        if confirmed_title:
            existing["title"] = confirmed_title
        if level:
            existing["notify_level"] = level
        if allow_command is not None:
            existing["allow_command"] = int(allow_command)
        # `active` since 0.22.0; the string `status` it replaces is taken off, not left to disagree.
        existing.pop("status", None)
        existing["active"] = True
        write_json_list(path, root_key="telegram_groups", items=records)
        return {"group_id": wanted, "title": existing.get("title", ""), "created": False,
                "verified": verified, "before": before, "after": dict(existing), "path": str(path)}

    record = {
        "group_id": wanted,
        "title": confirmed_title,
        "group_type": confirmed_type or "group",
        "notify_level": level,
        "source_notify_level": level,
        # `save-updates` writes a discovered group with no command permission at all, and this
        # keeps that default: registering a chat says where alerts go, not who may drive the node
        # from it.
        "allow_command": int(allow_command) if allow_command is not None else 0,
        "active": True,
        "note": ("Registered with `telegram group-add`."
                 if verified else
                 "Registered with `telegram group-add` WITHOUT confirming the id with Telegram."),
    }
    records.append(record)
    write_json_list(path, root_key="telegram_groups", items=records)
    return {"group_id": wanted, "title": record["title"], "created": True,
            "verified": verified, "before": None, "after": record, "path": str(path)}


def set_group_level(
    *,
    group: str,
    level: str,
    allow_command: int | None = None,
    groups_path: Path | None = None,
) -> dict[str, Any]:
    """Edit the groups file under its lock - the workflow writes it every second."""
    with FileLock(Path(groups_path) if groups_path else GROUPS_PATH):
        return _set_group_level_unlocked(group=group, level=level, allow_command=allow_command, groups_path=groups_path)


def _set_group_level_unlocked(
    *,
    group: str,
    level: str,
    allow_command: int | None = None,
    groups_path: Path | None = None,
) -> dict[str, Any]:
    """Give a discovered group its notify level, without opening the file.

    `save-updates` finds every group the bot is in and writes it with **no level and no command
    permission** — correct, because discovering a chat is not the same as deciding what it is for.
    But the step after it had no command at all: standing a node up on 2026-09-10 meant hand-editing
    `telegram_groups.json` eight times, once per group, in a file whose records the toolkit also
    rewrites. A hand-edit that races a writer is a hand-edit that gets lost.

    ``group`` matches the id exactly, or the title case-insensitively; a substring is accepted only
    when it names exactly one group, because "Errors" matching both "Errors" and "SQL Errors" and
    silently taking the first is how the wrong chat gets the alerts.
    """
    path = Path(groups_path) if groups_path else GROUPS_PATH
    records = load_json_list(path, root_key="telegram_groups")
    if not records:
        raise errors.NotConfigured(
            f"no groups in {path}. Run `save-updates` first: a group has to be discovered "
            "before it can be given a level.")

    wanted = str(group or "").strip()
    exact = [item for item in records
             if str(item.get("group_id", "")) == wanted
             or str(item.get("title", "")).casefold() == wanted.casefold()]
    matches = exact or [item for item in records
                        if wanted.casefold() in str(item.get("title", "")).casefold()]
    # A group Telegram made a supergroup keeps its title on a retired row: the live one is meant.
    live = [item for item in matches if item.get("active") is not False]
    if live and len(live) < len(matches):
        matches = live
    if not matches:
        titles = ", ".join(sorted(str(item.get("title") or item.get("group_id")) for item in records))
        raise errors.InvalidRequest(f"no group matches {wanted!r}. Known: {titles}")
    if len(matches) > 1:
        titles = ", ".join(sorted(str(item.get("title")) for item in matches))
        raise errors.InvalidRequest(
            f"{wanted!r} matches {len(matches)} groups ({titles}). Name one exactly, or use its id.")

    target = matches[0]
    before = {"notify_level": target.get("notify_level"),
              "allow_command": target.get("allow_command")}
    target["notify_level"] = str(level or "")
    if allow_command is not None:
        target["allow_command"] = int(allow_command)
    write_json_list(path, root_key="telegram_groups", items=records)
    return {
        "group_id": str(target.get("group_id")),
        "title": str(target.get("title")),
        "before": before,
        "after": {"notify_level": target["notify_level"],
                  "allow_command": target.get("allow_command")},
        "path": str(path),
        "known_levels": list(KNOWN_NOTIFY_LEVELS),
        "unknown_level": str(level or "") not in KNOWN_NOTIFY_LEVELS,
    }


def set_user_level(
    *,
    user: str,
    level: int,
    users_path: Path | None = None,
    pending: bool = False,
    pending_level_seconds: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Edit the users file under its lock - the workflow writes it every second."""
    with FileLock(Path(users_path) if users_path else USERS_PATH):
        return _set_user_level_unlocked(user=user, level=level, users_path=users_path, pending=pending,
                                        seconds=pending_level_seconds, now=now or datetime.now(timezone.utc))


def _set_user_level_unlocked(
    *,
    user: str,
    level: int,
    users_path: Path | None,
    pending: bool,
    seconds: int | None,
    now: datetime,
) -> dict[str, Any]:
    """Give a discovered Telegram user the level that decides which commands they may run.

    The counterpart of :func:`set_group_level`, and missing until 2026-09-11. Intake records every
    sender at ``user_type: 0``, so the first command anyone sends to a new node answers "Permission
    denied (user_type=0)", and the only way past it was editing ``user_type`` in
    ``telegram_users.json`` by hand - a file the intake itself rewrites every second on a running
    node.

    ``user`` matches the numeric id exactly, or the username with or without ``@``,
    case-insensitively. There is no substring match: a level is a permission, and granting it to
    the wrong person because a fragment matched is not a mistake worth making easy.

    A command with ``command_type`` N runs in a private chat for a user whose level is at least N
    (``commands.can_run_command``); 0 is the public tier, so level 0 runs public commands only.

    A name nobody has written from is refused, far more often a typo than somebody who has not arrived -
    unless ``pending`` says that it is meant: the level then waits for the name's owner and gives nothing
    of itself (:mod:`dbabrain.telegram.pending_levels`).
    """
    if int(level) < 0:
        raise errors.InvalidRequest("a user level is 0 or more; 0 runs public commands only. "
                           "To stop a user, set their status in the file instead.")
    path = Path(users_path) if users_path else USERS_PATH
    records = load_json_list(path, root_key="telegram_users")

    wanted = str(user or "").strip()
    name = wanted.lstrip("@").casefold()
    matches = [item for item in records
               if str(item.get("user_id", "")) == wanted
               or (name and str(item.get("username", "")).casefold() == name)]
    if len(matches) > 1:
        raise errors.InvalidRequest(f"{wanted!r} matches {len(matches)} users. Use the numeric id.")
    target = matches[0] if matches else None

    if target is None or not str(target.get("user_id") or "").strip():
        if not pending:
            raise _nobody_wrote_from(wanted, target, records, path=path, seconds=seconds)
        answer = _give_to_a_username(wanted, name, int(level), records, target, seconds=seconds, now=now)
        write_json_list(path, root_key="telegram_users", items=records)
        return {**answer, "path": str(path)}

    before = target.get("user_type")
    target["user_type"] = int(level)
    write_json_list(path, root_key="telegram_users", items=records)
    return {
        "user_id": str(target.get("user_id")),
        "username": str(target.get("username") or ""),
        # Who the id is, for whoever confirms a person by it.
        "name": f"{target.get('first_name') or ''} {target.get('last_name') or ''}".strip(),
        "before": {"user_type": before},
        "after": {"user_type": target["user_type"]},
        "path": str(path),
    }


def _nobody_wrote_from(wanted: str, waiting: dict[str, Any] | None, records: list[dict[str, Any]], *, path: Path,
                       seconds: int | None) -> errors.DbaBrainError:
    """Why a level is not given to a name with no person behind it - and what already waits for it, or has ended."""
    if waiting is not None:
        return errors.InvalidRequest(
            f"nobody has written to this bot from @{waiting.get('username')}: "
            f"{pending_levels.describe(waiting, seconds=seconds)}. Pass pending to give it a level anew.")
    if not records:
        return errors.NotConfigured(
            f"no users in {path}. A user is recorded when they first message the bot; send it "
            "anything, let the intake run (the daemon does it every second), then run this again.")
    known = ", ".join(sorted(
        f"{item.get('username') or item.get('first_name') or '?'} "
        f"({item.get('user_id') or pending_levels.describe(item, seconds=seconds)})" for item in records))
    return errors.InvalidRequest(
        f"no user matches {wanted!r}. Known: {known}. "
        "Pass pending to have a level wait for somebody who has not messaged this bot yet.")


def _give_to_a_username(wanted: str, name: str, level: int, records: list[dict[str, Any]],
                        waiting: dict[str, Any] | None, *, seconds: int | None, now: datetime) -> dict[str, Any]:
    """Have ``level`` wait for the owner of a username, in place of what waited for it - or, at 0, take that back."""
    if not name or name.isdigit():
        raise errors.InvalidRequest(
            f"{wanted!r} cannot be given a level before its owner writes: it must be a @username. The intake "
            "matches an arriving message to a waiting level by username - an id it has never seen matches nothing.")
    if level and seconds is None:
        raise errors.NotConfigured(
            f"data/telegram_config.json states no {PENDING_LEVEL_FIELD}: how long a level given to a username waits "
            "for its owner, in seconds. A username can change hands, so none waits without an end. `python -m "
            "dbabrain.common.cli upgrade-config '{\"steps\": [\"pending-level-limit\"], \"dry_run\": false}'` writes "
            "the number this version ships.")
    if not level and waiting is None:
        raise errors.InvalidRequest(f"no level waits for @{name}; 0 is what it has already.")
    before = pending_levels.level_of(waiting) if waiting is not None else None
    if waiting is not None:
        records.remove(waiting)
    answer = {"user_id": "", "username": name, "before": {"user_type": before}, "after": {"user_type": level},
              "pending": bool(level)}
    if not level:
        return {**answer, "note": f"No level waits for @{name} any more."}
    records.append(pending_levels.new_record(name, level, now=now))
    told = len(pending_levels.admin_chats(records))
    return {**answer, "waits": pending_levels.describe(records[-1], seconds=seconds),
            "note": (f"@{name} has not messaged this bot yet, and has no level until an admin confirms the person who "
                     f"writes from it. Their first message is told to {told} admin(s) of this node, with the id and the "
                     "command that gives that id the level."
                     + ("" if told else " There is none yet: after that message run user-level for the same name here."))}
