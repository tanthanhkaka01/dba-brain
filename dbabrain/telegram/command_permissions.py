"""The Telegram support commands: who may run what - the commands this node offers, their levels, and the reply a refusal sends.

Split out of ``telegram/command_processor.py`` on 2026-10-03; ``command_processor``
re-exports every name, so no import changes.
"""

from __future__ import annotations
from dbabrain.lib.json_io import load_json_file
import json
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any
from dbabrain.lib import data_sources, errors
from dbabrain.lib.data_sources.target_resolve import TargetResolveError, resolve_target_instance
from dbabrain.lib.earlier_defaults import FREE_SQL_ACTIONS, STORE_ADMIN_ONLY
from dbabrain.lib.mcp_rights import shipped_admin_level
from dbabrain.lib.mcp_users import protected_ids, records_and_node
from dbabrain.lib.file_lock import FileLock
from dbabrain.lib.json_io import atomic_write_text, indent_of
from dbabrain.lib.target_flags import is_record_active
from dbabrain.lib import node_role as node_role_rule
from dbabrain.lib.process_liveness import (  # noqa: F401 - re-exported, see above
    is_pid_alive as _is_pid_alive,
    is_windows_pid_alive as _is_windows_pid_alive,
    is_zombie as _is_zombie,
    process_start_marker,
    stop_process_tree,
)
from dbabrain.lib.telegram_command_text import (  # noqa: F401 - re-exported, see above
    command_key_from_message,
    first_command_token,
    normalize_command_text,
    parse_command_message,
    split_with_verbatim_tail,
    render_command_line,
    split_command_tokens,
    strip_bot_username,
)
from dbabrain.db.queue_message import queue_message, store_block_from
from dbabrain.db import DbaBrainStore
from dbabrain.telegram.commands import can_run_command
from dbabrain.lib.paths import DEFAULT_DATA_DIR, REPO_ROOT, TOOL_ROOT  # noqa: F401 - one definition, see that module
from dbabrain.telegram.command_base import DEFAULT_COMMANDS_PATH, SupportCommand, TelegramCommandError


#: The actions that run free SQL. `add_sql_task` registers SQL the
#: scheduler later runs *with commit* on the target's own credential, and `sql_to_xlsx` runs any text
#: a rollback does not undo (KILL, RECONFIGURE, xp_cmdshell, DDL on Oracle/MySQL) - both sat at level
#: 10, below the commands they can emulate. A node file that states less than the shipped one does for
#: such an action is **used as written** (the file is the truth) and warned about.
WARNED_ACTIONS = frozenset({"add_sql_task", "sql_to_xlsx"})
_WARNED_LEVELS: set[str] = set()


def warn_low_level(command_text: str, action_type: str, configured: int) -> str:
    """The warning for a command of :data:`WARNED_ACTIONS` set below what the shipped file states for it, or ``""``."""
    if action_type not in WARNED_ACTIONS or configured < 0:
        return ""
    recommended = _shipped_action_levels()[action_type]
    if configured >= recommended:
        return ""
    return (f"telegram: /{command_text} is level {configured}; it runs free SQL ({action_type}), "
            f"which can do what level-{recommended} commands do - set command_type to {recommended} "
            "in telegram_support_commands.json: python -m dbabrain.telegram.cli command-level "
            f"--bot-command {command_text} --level {recommended}")


@lru_cache(maxsize=1)
def _shipped_action_levels() -> dict[str, int]:
    """What this version's own commands file states for each of :data:`WARNED_ACTIONS`; the package does not change
    while a process runs."""
    records = load_json_file(SHIPPED_COMMANDS_PATH)["telegram_support_commands"]
    return {action: min(int(record["command_type"]) for record in records if record.get("action_type") == action)
            for action in WARNED_ACTIONS}


def load_support_commands(path: str | Path = DEFAULT_COMMANDS_PATH) -> list[SupportCommand]:
    data = load_json_file(Path(path))

    commands: list[SupportCommand] = []
    for item in data.get("telegram_support_commands", []):
        commands.append(
            SupportCommand(
                command_id=int(item["command_id"]),
                command_text=str(item["command_text"]),
                command_type=int(item.get("command_type", 0)),
                reply_default=int(item.get("reply_default", 0)),
                reply_text=str(item.get("reply_text") or ""),
                is_group=int(item.get("is_group", 0)),
                is_private=int(item.get("is_private", 0)),
                need_file=int(item.get("need_file", 0)),
                action_type=str(item.get("action_type") or ""),
                action_config=dict(item.get("action_config") or {}),
                node_role=(str(item.get("node_role") or "worker").strip().lower() or "worker"),
            )
        )
        warning = warn_low_level(str(item["command_text"]), str(item.get("action_type") or ""),
                                 int(item.get("command_type", 0)))
        if warning and warning not in _WARNED_LEVELS:
            # Once per process: the catalogue is read on every pass.
            _WARNED_LEVELS.add(warning)
            print(warning, file=sys.stderr)

    return commands


#: This version's own copy of the commands - what `init` seeds a new node's file from.
SHIPPED_COMMANDS_PATH = Path(__file__).resolve().parent / "catalogue" / "telegram_support_commands.json"


def set_command_level(
    *,
    bot_command: str = "",
    level: int | None = None,
    shipped: bool = False,
    dry_run: bool = False,
    commands_path: Path | None = None,
    shipped_path: Path | None = None,
) -> dict[str, Any]:
    """Edit the commands file under its lock - the console writes it too."""
    path = Path(commands_path) if commands_path else DEFAULT_COMMANDS_PATH
    with FileLock(path):
        return _set_command_level_unlocked(
            bot_command=bot_command, level=level, shipped=shipped, dry_run=dry_run, path=path,
            shipped_path=Path(shipped_path) if shipped_path else SHIPPED_COMMANDS_PATH)


def _set_command_level_unlocked(*, bot_command: str, level: int | None, shipped: bool,
                                dry_run: bool, path: Path, shipped_path: Path) -> dict[str, Any]:
    """Give a bot command the level that decides who may run it, without opening the file.

    The third `*-level` command, and missing until 2026-10-03. A node's own
    ``telegram_support_commands.json`` is used as written - the file is the truth - so a node filled
    from another node's bundle keeps that node's levels: one node ran ``/spbot_add_sql`` at 10 where
    this version ships 100, and ``upgrade-config`` does not touch the file, because a level is the
    operator's value and not a file format. The log warned once and named a hand-edit; this is the
    edit as a command.

    ``bot_command`` matches the command's name exactly, with or without the leading ``/`` - no
    substring, a level is a permission. ``level`` is what the user and the chat must be cleared to;
    0 is the public tier and -1 switches the command off (``commands.can_run_command``).

    ``shipped`` takes this version's level instead of a typed one, and only ever **raises**: for
    ``bot_command``, or for every command the file holds below the shipped level when none is named.
    A command set above the shipped level, or one this version does not ship, is left as it is.
    """
    if shipped and level is not None:
        raise errors.InvalidRequest("give level or shipped, not both: shipped means this version's "
                                    "own level, whatever it is.")
    if not shipped and level is None:
        raise errors.InvalidRequest("give level (0 is public, -1 switches the command off), or "
                                    "shipped to take this version's level.")
    if level is not None and int(level) < -1:
        raise errors.InvalidRequest("a command level is 0 or more; -1 switches the command off.")
    wanted = str(bot_command or "").strip().lstrip("/")
    if not shipped and not wanted:
        raise errors.InvalidRequest("name the command: bot_command, e.g. spbot_add_sql.")
    if not path.is_file():
        raise errors.NotConfigured(f"no bot commands at {path}; `init` writes this version's.")

    document = json.loads(path.read_bytes().decode("utf-8-sig"))
    records = [item for item in document.get("telegram_support_commands") or []
               if isinstance(item, dict)]
    known = {str(item.get("command_text") or ""): item for item in records}
    if wanted and wanted not in known:
        raise errors.InvalidRequest(
            f"no bot command is named {wanted!r} in {path.name}. Known: {', '.join(sorted(known))}")

    shipped_levels: dict[str, int] = {}
    if shipped:
        if not shipped_path.is_file():
            raise errors.NotConfigured(f"this install carries no shipped commands at {shipped_path}.")
        shipped_document = load_json_file(shipped_path)
        shipped_levels = {str(item.get("command_text") or ""): int(item.get("command_type", 0))
                          for item in shipped_document.get("telegram_support_commands") or []
                          if isinstance(item, dict)}
        if wanted and wanted not in shipped_levels:
            raise errors.InvalidRequest(
                f"this version ships no command named {wanted!r}, so it has no level to take. "
                "Give level instead.")

    changed: list[dict[str, Any]] = []
    for name in ([wanted] if wanted else sorted(known)):
        record = known[name]
        before = int(record.get("command_type", 0))
        if shipped:
            after = shipped_levels.get(name)
            # Only upward, and never a command switched off: a level below the shipped one is
            # what this exists to raise, and anything else is a decision somebody made.
            if after is None or before < 0 or before >= after:
                continue
        else:
            after = int(level)  # type: ignore[arg-type]
            if after == before:
                continue
        record["command_type"] = after
        changed.append({"command_text": name, "before": before, "after": after})

    written = bool(changed) and not dry_run
    if written:
        atomic_write_text(path, json.dumps(document, ensure_ascii=False, indent=indent_of(path)) + "\n")
    return {"changed": changed, "written": written, "dry_run": bool(dry_run), "path": str(path),
            "note": ("" if changed else "nothing to change: "
                     + ("no command is below this version's level." if shipped
                        else f"/{wanted} is already at level {level}."))}


#: Every action a support command can take. One set, read by the dispatcher and held against
#: `telegram_support_command.action_type` in shared_config_objects.json by the suite, so a new action
#: cannot be added to one and not the other.
ACTION_TYPES = frozenset({
    "sql_execute", "cli_execute", "add_sql_task", "sql_to_xlsx", "list_server_id",
    "list_all_command", "list_sql_tasks", "list_metrics", "metric_toggle", "create_table_from_xlsx",
})


def _command_runs_on_node(command_node_role: str, node_role: str) -> bool:
    """Telegram support-command role match, mirroring the app-command daemon. ``all``/``both``/
    ``any`` run on every node; otherwise the command's role must equal the node's role. A
    command with no role defaults to ``worker`` (set at load), so undefined/legacy ``spbot_*``
    commands keep being handled by the worker as before."""
    return node_role_rule.runs_on(command_node_role, node_role, default="worker")


def _resolve_node_role(config_path: str | Path | None = None) -> str:
    """This node's role for telegram command routing: ``DBABRAIN_NODE_ROLE``, unset meaning
    ``master`` as everywhere else (2.0.0; it defaulted to ``worker`` here - one variable, two
    guesses). APP-TELEGRAM runs on the worker, whose compose file declares ``worker``."""
    from dbabrain.lib.node_role import declared_node_role

    return declared_node_role()


def command_permission(*, row: Any, command: SupportCommand, data_dir: Path) -> dict[str, Any]:
    chat_type = str(row["chat_type"] or "")
    chat_id = str(row["chat_id"] or "")
    user_id = str(row["user_id"] or "")
    # Chat type is decided by the command's own is_private/is_group flags, not by the user's
    # level or the group's allow_command — so the reason must say so, or the operator goes off
    # raising a permission that was never the blocker.
    if chat_type == "private" and command.is_private != 1:
        return {"allowed": False,
                "reason": "This command is not available in a private chat (is_private=0); run it in a group."}
    if chat_type != "private" and command.is_group != 1:
        return {"allowed": False,
                "reason": "This command is not available in a group (is_group=0); message the bot in a private chat."}

    user_type = telegram_user_type(data_dir / "telegram_users.json", user_id=user_id)
    allow_command = user_type if chat_type == "private" else telegram_group_allow_command(data_dir / "telegram_groups.json", chat_id=chat_id)
    allowed = can_run_command(
        allow_command=allow_command,
        user_type=user_type,
        command_type=command.command_type,
    )
    if allowed:
        # What this run is entitled to: in a group the lower of the person's level and the group's.
        return {"allowed": True, "reason": "allowed", "level": min(user_type, allow_command)}
    chat_label = "private chat" if chat_type == "private" else "this group"
    return {
        "allowed": False,
        "reason": (
            f"The user or chat permission is not enough to run this command in {chat_label} "
            f"(command_type={command.command_type}, user_type={user_type}, allow_command={allow_command})."
        ),
    }


def refuse_the_nodes_own_server(*, command: SupportCommand, args: list[str], level: int, data_dir: Path) -> None:
    """Refuse a free-SQL command below the admin's level on the node's own store, and on the host the node runs on, where
    its ``action_config`` states ``store_admin_only`` true. False: ``command_type`` alone decides there too. A command that
    states neither is refused there by the field's name - which of the two holds is the node's to say.

    The store holds the console's accounts and everything the daemon runs, and its login owns it: what somebody of level
    50 wrote there made them an admin of the node. Over the MCP the same servers are the admin's
    (``lib.mcp_users.protected_ids``). Asked of the record the text resolves to: a server is also named by its address."""
    stated = (command.action_config or {}).get(STORE_ADMIN_ONLY)
    if command.action_type not in FREE_SQL_ACTIONS or stated is False or level >= shipped_admin_level():
        return
    path = data_sources.db_instances_path(data_dir)
    node = records_and_node(load_json_file(path))[1] if path.exists() else None
    target = str(args[0]).strip() if args else ""
    if node is None or not target:
        return
    try:
        server_id = str(resolve_target_instance(target, data_dir=data_dir).get("server_id") or "")
    except TargetResolveError:
        return  # The command itself says that no server is named so.
    if server_id not in protected_ids(node):
        return
    if stated is not True:
        raise TelegramCommandError(
            f"/{command.command_text} is not run on {server_id}: this dbabrain keeps its own data there, and the command's "
            f"action_config in data/telegram_support_commands.json does not state {STORE_ADMIN_ONLY}, true or false. "
            "`python -m dbabrain.common.cli upgrade-config '{\"steps\": [\"store-admin-only\"], \"dry_run\": false}'` "
            "writes true.", exit_code=2)
    raise TelegramCommandError(
        f"/{command.command_text} is not run on {server_id}: this dbabrain keeps its own data there, and the command states "
        f"{STORE_ADMIN_ONLY}: an admin's alone (level {shipped_admin_level()}).", exit_code=2)


def telegram_group_allow_command(path: Path, *, chat_id: str) -> int:
    # Through the one reader (common.data_sources); this app still owns what the records mean.
    for item in data_sources.load_telegram_groups(path):
        if str(item.get("group_id", "")) == chat_id and is_record_active(item):
            return int(item.get("allow_command", 0))
    return 0


def telegram_user_type(path: Path, *, user_id: str) -> int:
    if not user_id:
        # A channel's own post has no sender, and a level that waits for a username stands on a record with no id.
        return 0
    for item in data_sources.load_telegram_users(path):
        if str(item.get("user_id", "")) == user_id and is_record_active(item):
            return int(item.get("user_type", 0))
    return 0


def queue_permission_denied_reply(
    *,
    store: DbaBrainStore,
    row: Any,
    command: SupportCommand,
    permission: dict[str, Any],
    source_type: str = "telegram_command_messages",
    source_id: str = "",
    reply_markup: dict[str, Any] | None = None,
) -> int:
    """The refusal, as a reply to ``row``: the command's own message, or - with ``source_type`` and ``source_id`` - the
    answer to an open question of it, whose keyboard ``reply_markup`` takes away."""
    chat_type = str(row["chat_type"] or "")
    message_text = permission_denied_reply_text(
        chat_type=chat_type, command=command, reason=str(permission.get("reason") or ""),
    )
    return queue_message({
        "store": store_block_from(store),
        "message_type": "failed",
        "chat_id": str(row["chat_id"]),
        "text": message_text,
        "reply_message_id": int(row["message_id"]) if row["message_id"] is not None else None,
        "note": f"Permission denied for command {command.command_text}",
        "source_type": source_type,
        "source_id": source_id or str(row["telegram_command_message_id"]),
        "metadata": {
            **({"reply_markup": reply_markup} if reply_markup else {}),
            "command_id": command.command_id,
            "command_text": command.command_text,
            "status": "permission_denied",
            "reason": str(permission.get("reason", "")),
        },
    }, fallback_store=store)


def permission_denied_reply_text(*, chat_type: str, command: SupportCommand, reason: str = "") -> str:
    """Say *which* rule refused, not just "permission denied".

    A command restricted to private chat and a command the user's level cannot run are two
    different problems with two different fixes; a single generic sentence sent the operator to
    check group_type when the command was simply not allowed in a group at all."""
    chat_label = "private chat" if chat_type == "private" else "this group"
    detail = reason.strip() or (
        f"The user or chat permission is not enough to run this command in {chat_label}."
    )
    return f"Permission denied for /{command.command_text}. {detail} Please contact the bot admin."
