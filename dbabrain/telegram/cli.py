from __future__ import annotations

import argparse
import inspect
import json
import sys
import time
from collections.abc import Callable
from typing import Any
from pathlib import Path

from dbabrain.db import another_pass
from dbabrain.lib.secret_text import add_key_argument, set_key_env
from dbabrain.lib.config import (
    DEFAULT_CONFIG_PATH,
    DbaBrainConfig,
    load_config,
    resolve_config_path,
    resolve_telegram_config_path,
)
from dbabrain.logging_ops import log_command_failure, log_function_call, log_function_error, setup_app_logger
from dbabrain.telegram.command_processor import (
    process_one_command_message,
    process_pending_command_messages,
    process_pending_conversation_messages,
)
from dbabrain.telegram.commands import save_command_messages_from_messages
from dbabrain.lib import app_timeout
from dbabrain.lib.stdout_lines import line_by_line
from dbabrain.telegram.send_queue import (
    PAUSES_FILE_NAME,
    SEND_BUDGET_RATIO,
    send_one_message,
    send_pending_messages,
)
from dbabrain.telegram import bot_info, get_updates, send_message
from dbabrain.telegram.menu import set_menu
from dbabrain.telegram.command_permissions import set_command_level
from dbabrain.telegram.updates import add_group, migrate_group_record, set_group_level, set_user_level
from dbabrain.telegram.updates import fetch_and_save_updates
from dbabrain.telegram.stored_secrets import mask_stored_secrets
from dbabrain.telegram.workflow import run_bot_workflow
from dbabrain.telegram.api import TelegramRateLimited, TelegramUnreachable
from dbabrain.logging_ops.runtime_stdout import patch_stdout

#: The commands the scheduler starts every second or two: one process of them runs pass after pass (db.another_pass).
GO_ON = ("run-workflow", "ai-assist")


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run one Telegram Bot API function.")
    parser.add_argument("--config", default=None, help="Path to config JSON. Defaults to config.telegram.json or config.json.")
    add_key_argument(parser)

    subparsers = parser.add_subparsers(dest="command", required=True)

    send_parser = subparsers.add_parser("send-message", help="Call Telegram sendMessage.")
    send_parser.add_argument("--chat-id", required=True, help="Telegram chat id.")
    send_parser.add_argument("--text", required=True, help="Message text.")
    send_parser.set_defaults(telegram_function=send_message)

    info_parser = subparsers.add_parser(
        "bot-info",
        help="Who this token belongs to (id, username) and whether privacy mode lets "
             "the bot read a group. The two values data/bot_telegram.json asks for.")
    info_parser.set_defaults(telegram_function=bot_info)

    # 0.39.0: the menu was pasted into BotFather by hand, and two commands were never
    # pasted. It is set from the node's own commands instead.
    menu_parser = subparsers.add_parser(
        "set-menu",
        help="Set the bot's command menu (what Telegram offers under /) to the commands this node has: "
             "each command's menu_description in telegram_support_commands.json, in sort_order. "
             "Reads the live menu first and changes it only when it differs.")
    menu_parser.add_argument("--commands-path", default="data/telegram_support_commands.json",
                             help="This node's commands: the menu's only source.")
    menu_parser.add_argument("--dry-run", action="store_true", help="Say what would change; set nothing.")
    menu_parser.set_defaults(telegram_function=set_menu)

    use_bot_parser = subparsers.add_parser(
        "use-bot",
        help="Point THIS node at a bot, by secret ref - the mirror of `db use-store`. The id and "
             "username are read back from Telegram, never typed.")
    use_bot_parser.add_argument("--ref", required=True,
                               help="Secret ref holding the bot token, e.g. "
                                    "TOKEN_TELEGRAM_TEST_BOT.")
    use_bot_parser.add_argument("--dry-run", action="store_true",
                               help="Print what would be written, and write nothing.")

    level_parser = subparsers.add_parser(
        "group-level",
        help="Give a discovered group its notify level. save-updates finds groups but "
             "deliberately leaves them inert; this is the step that decides what each is for.")
    level_parser.add_argument("--group", required=True,
                              help="Group id, or its title (exact, or a substring naming one).")
    level_parser.add_argument("--level", required=True,
                              help="notify_level, e.g. logging|warning|error|critical|sla|"
                                   "backup|restore|sql|control|test. Empty string clears it.")
    level_parser.add_argument("--allow-command", type=int, default=None, dest="allow_command",
                              help="Minimum user level allowed to run commands here. Unset leaves "
                                   "it as it is; 0 means no commands from this group.")
    level_parser.set_defaults(telegram_function=set_group_level)

    add_group_parser = subparsers.add_parser(
        "group-add",
        help="Register a chat the bot has never been spoken to in. `save-updates` only learns a "
             "group somebody has POSTED in, so a new alert chat cannot be configured at all "
             "until then - which is the normal state of a chat created for alerts.")
    add_group_parser.add_argument("--group-id", required=True, dest="group_id",
                                  help="The numeric chat id, e.g. -1001234567890.")
    add_group_parser.add_argument("--level", default="",
                                  help="notify_level, e.g. logging|warning|error|critical|sla|"
                                       "backup|restore|sql|control|test.")
    add_group_parser.add_argument("--title", default="",
                                  help="Only used when the id is not confirmed with Telegram; "
                                       "otherwise getChat's own title wins.")
    add_group_parser.add_argument("--allow-command", type=int, default=None, dest="allow_command",
                                  help="Minimum user level allowed to run commands here. Default 0 "
                                       "- registering a chat says where alerts go, not who may "
                                       "drive the node from it.")
    add_group_parser.add_argument("--no-verify", dest="verify", action="store_false",
                                  help="Write the entry without confirming the id with Telegram. "
                                       "Only where there is no token; the entry is marked so the "
                                       "file says it was never confirmed.")
    add_group_parser.set_defaults(telegram_function=add_group, verify=True)

    migrate_parser = subparsers.add_parser(
        "group-migrate",
        help="Carry a group's settings to the new id Telegram gave it as a supergroup, and retire "
             "the old row (active false). The intake does it on its own when it sees the move; this "
             "is for a move it did not see.")
    migrate_parser.add_argument("--from-id", required=True, dest="from_id", help="The old group id.")
    migrate_parser.add_argument("--to-id", required=True, dest="to_id", help="The supergroup's id.")
    migrate_parser.set_defaults(telegram_function=migrate_group_record)

    user_level_parser = subparsers.add_parser(
        "user-level",
        help="Give a discovered user the level that decides which commands they may run. "
             "Intake records every sender at 0; this is the step that clears them.")
    user_level_parser.add_argument("--user", required=True,
                                   help="Numeric user id, or username (with or without @). "
                                        "No substring match: a level is a permission.")
    user_level_parser.add_argument("--level", required=True, type=int,
                                   help="user_type. A command with command_type N runs in a "
                                        "private chat for a user at N or above; 0 = public only.")
    user_level_parser.add_argument(
        "--pending", action="store_true",
        help="Have the level wait for a @username that has NOT messaged this bot yet. It gives nothing "
             "of itself: the first message from that name is told to the admins, who give the level to "
             "the id that wrote. It ends after pending_level_seconds of telegram_config.json; --level 0 "
             "takes it back. Without this flag an unknown name is refused, because it is usually a typo.")
    user_level_parser.set_defaults(telegram_function=set_user_level, pending=False)

    command_level_parser = subparsers.add_parser(
        "command-level",
        help="Give a bot command the level that decides who may run it (command_type in "
             "telegram_support_commands.json). A node's file is used as written, so a node filled "
             "from another node's bundle keeps that node's levels until this is run.")
    command_level_parser.add_argument("--bot-command", default="", dest="bot_command",
                                      help="The command's name, with or without the leading /, "
                                           "e.g. spbot_add_sql. No substring match: a level is a "
                                           "permission. May be left out with --shipped.")
    command_level_parser.add_argument("--level", type=int, default=None,
                                      help="What the user and the chat must be cleared to. 0 is "
                                           "the public tier; -1 switches the command off.")
    command_level_parser.add_argument("--shipped", action="store_true",
                                      help="Take this version's own level instead of a typed one - "
                                           "only ever upward. Without --bot-command: every command "
                                           "the file holds below the shipped level.")
    command_level_parser.add_argument("--dry-run", action="store_true",
                                      help="Print what would change, and write nothing.")
    command_level_parser.set_defaults(telegram_function=set_command_level)

    updates_parser = subparsers.add_parser("get-updates", help="Call Telegram getUpdates.")
    updates_parser.add_argument("--offset", type=int, default=None, help="Optional update offset.")
    updates_parser.add_argument("--limit", type=int, default=None, help="Optional update limit.")
    updates_parser.add_argument(
        "--allowed-update",
        action="append",
        dest="allowed_updates",
        default=None,
        help="Allowed update type. Can be passed multiple times.",
    )
    updates_parser.set_defaults(telegram_function=get_updates)

    save_updates_parser = subparsers.add_parser("save-updates", help="Call getUpdates and save messages, groups, users.")
    save_updates_parser.add_argument("--offset", type=int, default=None, help="Optional update offset.")
    save_updates_parser.add_argument("--limit", type=int, default=None, help="Optional update limit.")
    save_updates_parser.add_argument(
        "--allowed-update",
        action="append",
        dest="allowed_updates",
        default=None,
        help="Allowed update type. Can be passed multiple times.",
    )
    save_updates_parser.add_argument("--data-dir", default="data", help="Directory for telegram_messages/groups/users JSON.")
    save_updates_parser.set_defaults(telegram_function=fetch_and_save_updates)

    save_commands_parser = subparsers.add_parser("save-commands", help="Copy Telegram messages with command prefix to command table.")
    save_commands_parser.add_argument("--command-prefix", default="/spbot", help="Command prefix. Default: /spbot.")
    save_commands_parser.set_defaults(telegram_function=save_command_messages_from_messages)

    process_commands_parser = subparsers.add_parser("process-commands", help="Process pending Telegram command messages.")
    process_commands_parser.add_argument("--commands-path", default="data/telegram_support_commands.json", help="Path to support command JSON.")
    process_commands_parser.add_argument("--limit", type=int, default=50, help="Maximum pending command messages to process.")
    process_commands_parser.set_defaults(telegram_function=process_pending_command_messages)

    process_one_command_parser = subparsers.add_parser("process-one-command", help="Process one Telegram command message row.")
    process_one_command_parser.add_argument("--telegram-command-message-id", type=int, required=True, help="telegram_command_messages.telegram_command_message_id.")
    process_one_command_parser.add_argument("--commands-path", default="data/telegram_support_commands.json", help="Path to support command JSON.")
    process_one_command_parser.set_defaults(telegram_function=process_one_command_message)

    process_conversations_parser = subparsers.add_parser("process-conversations", help="Process pending Telegram conversation states.")
    process_conversations_parser.add_argument("--commands-path", default="data/telegram_support_commands.json", help="Path to support command JSON.")
    process_conversations_parser.add_argument("--limit", type=int, default=50, help="Maximum waiting conversation states to process.")
    process_conversations_parser.set_defaults(telegram_function=process_pending_conversation_messages)

    mask_parser = subparsers.add_parser(
        "mask-stored-secrets",
        help="Find the passwords typed to the bot that this node's store still holds; --apply masks them.")
    mask_parser.add_argument("--commands-path", default="data/telegram_support_commands.json", help="Path to support command JSON.")
    mask_parser.add_argument("--apply", action="store_true", help="Mask them. Without it the rows are counted and nothing is changed.")
    mask_parser.set_defaults(telegram_function=mask_stored_secrets)

    send_queue_parser = subparsers.add_parser("send-queue", help="Send pending rows from telegram_send_messages.")
    send_queue_parser.add_argument("--limit", type=int, default=50, help="Maximum pending messages to send.")
    send_queue_parser.add_argument("--retry-count", type=int, default=3, help="Retry count per message. Default: 3.")
    send_queue_parser.set_defaults(telegram_function=send_pending_messages)

    send_one_parser = subparsers.add_parser("send-one", help="Send one row from telegram_send_messages by send_tlgmsg_id.")
    send_one_parser.add_argument("--send-tlgmsg-id", type=int, required=True, help="telegram_send_messages.send_tlgmsg_id.")
    send_one_parser.add_argument("--retry-count", type=int, default=3, help="Retry count. Default: 3.")
    send_one_parser.set_defaults(telegram_function=send_one_message)

    # `queue-metrics-reports` was a compatibility alias that ran `reports.cli queue-metrics-reports`:
    # one app driving another's CLI (rules R42), used by no schedule or node. Removed in 0.24.0 -
    # the command is `reports`'.

    # Routing lookups, for the apps that need to know where an alert goes. They answer from
    # config alone - no bot call, no store - so they return before main() sets up logging and
    # patches stdout: an app parses this JSON, and a log line mixed into it would break it.
    route_parser = subparsers.add_parser("route", help="Print {enabled, alert, chat_id} as JSON for a notify level.")
    route_parser.add_argument("level", help="Notify level: logging | warning | error | critical | a configured level.")
    route_parser.set_defaults(telegram_function=None)

    groups_parser = subparsers.add_parser("groups", help="Print the configured level -> chat_id map as JSON.")
    groups_parser.set_defaults(telegram_function=None)

    workflow_parser = subparsers.add_parser("run-workflow", help="Run getUpdates, save messages, process commands, and send replies.")
    workflow_parser.add_argument("--offset", type=int, default=None, help="Optional update offset.")
    workflow_parser.add_argument("--limit", type=int, default=20, help="getUpdates limit.")
    workflow_parser.add_argument("--allowed-update", action="append", dest="allowed_updates", default=None, help="Allowed update type.")
    workflow_parser.add_argument("--data-dir", default="data", help="Data directory for groups/users JSON.")
    workflow_parser.add_argument("--command-prefix", default="/spbot", help="Command prefix. Default: /spbot.")
    workflow_parser.add_argument("--commands-path", default="data/telegram_support_commands.json", help="Path to support command JSON.")
    workflow_parser.add_argument("--command-limit", type=int, default=50, help="Maximum pending commands to process.")
    workflow_parser.add_argument("--send-limit", type=int, default=50, help="Maximum pending send messages to send.")
    workflow_parser.add_argument("--retry-count", type=int, default=3, help="Retry count per send message.")
    workflow_parser.set_defaults(telegram_function=run_bot_workflow)

    # 0.34.0: the AI assistant (data/ai_assist.json). Its own job, beside run-workflow's.
    ai_parser = subparsers.add_parser(
        "ai-assist", help="Answer the AI assistant's chats: read new messages, run each question, queue the answers.")
    ai_parser.set_defaults(telegram_function=None)
    ai_usage_parser = subparsers.add_parser(
        "ai-usage", help="The AI assistant's questions, tokens and money, by day, user or model.")
    ai_usage_parser.add_argument("--days", type=int, default=30, help="How many days back (default 30).")
    ai_usage_parser.add_argument("--by", choices=("day", "user", "model"), default="day", help="Grouping.")
    ai_usage_parser.set_defaults(telegram_function=None)
    ai_show_parser = subparsers.add_parser(
        "ai-show", help="One AI question in full: its messages, every API call and every tool run.")
    ai_show_parser.add_argument("--id", type=int, required=True, dest="ai_request_id", help="ai_request_id.")
    ai_show_parser.set_defaults(telegram_function=None)
    ai_ask_parser = subparsers.add_parser(
        "ai-ask", help="Ask the AI assistant here, at the command line - no Telegram needed (a new install).")
    ai_ask_parser.add_argument("question", nargs="+", help="The question.")
    ai_ask_parser.add_argument("--new", action="store_true", dest="new_conversation",
                               help="Start a new conversation instead of continuing the last hour's.")
    ai_ask_parser.set_defaults(telegram_function=None)

    return parser.parse_args(argv)


def _ai_command(args: argparse.Namespace, config: DbaBrainConfig, config_path: str) -> dict[str, Any]:
    """``ai-assist`` / ``ai-usage`` / ``ai-show`` - the assistant reads the store, not Telegram,
    so these run before the token check (ai-assist downloads an attachment with the token)."""
    if args.command == "ai-ask":
        from dbabrain.telegram.ai_assist import ask_from_cli

        return ask_from_cli(config=config, config_path=config_path, question=" ".join(args.question),
                            new_conversation=bool(args.new_conversation))
    if args.command == "ai-assist":
        from dbabrain.telegram.ai_assist import run_ai_assist

        return run_ai_assist(config=config, config_path=config_path, budget_started_at=app_timeout.PROCESS_STARTED)
    from dbabrain.db.ai_assist_store import AiAssistStore

    store = AiAssistStore.from_config(config)
    if args.command == "ai-show":
        return store.transcript(args.ai_request_id)
    return store.usage_since(days=int(args.days), group_by=args.by)


def call_telegram_function(
    *,
    telegram_function: Callable[..., dict[str, Any]],
    args: argparse.Namespace,
    config: DbaBrainConfig,
    config_path: str,
) -> dict[str, Any]:
    available_values = vars(args) | {
        "config_path": config_path,
        "bot_token": config.telegram.resolved_bot_token,
        "api_url": config.telegram.api_url,
        "timeout_seconds": config.telegram.timeout_seconds,
        # The store declaration, not a path: helpers pass this straight into a store
        # class, so it must follow data/store_config.json rather than pinning SQLite.
        "sqlite_path": config.store,
        "telegram_groups": config.telegram.level_chat_map,
        # The send pass: each chat's oldest rows, and the pauses Telegram imposed kept between
        # passes (each pass is a process of its own).
        "send_per_chat": config.telegram.send_per_chat,
        "send_threads": config.telegram.send_threads,
        "question_timeout_seconds": config.telegram.question_timeout_seconds,
        "pending_level_seconds": config.telegram.pending_level_seconds,
        "pauses_path": Path(config.runtime_dir) / PAUSES_FILE_NAME,
        # Half of the timeout the daemon will kill this process at, so a pass stops on its own
        # before it is cut off mid-row; None (no budget) when nothing will kill it.
        "budget_seconds": app_timeout.budget_seconds(SEND_BUDGET_RATIO),
        "budget_started_at": app_timeout.PROCESS_STARTED,
        # run-workflow saves the update offset as soon as the updates are stored (see workflow).
        "save_offset": lambda next_offset: save_next_update_offset(config_path, next_offset),
    }
    function_params = inspect.signature(telegram_function).parameters
    function_args = {
        name: available_values[name]
        for name in function_params
        if name in available_values
    }
    return telegram_function(**function_args)


def _route_argument_refusal(level: str) -> str:
    """The message for a ``route`` argument that is a JSON request rather than a level, or ``""``.

    The three shapes every ``common.cli`` command accepts — an inline object, ``@file``, ``-`` —
    are the three an operator reaches for here out of habit. None of them is a level, and all
    three used to be *looked up* as one.
    """
    text = str(level or "").strip()
    shape = ""
    if text.startswith("{") or text.startswith("["):
        shape = "a JSON object"
    elif text.startswith("@"):
        shape = "a @file reference"
    elif text == "-":
        shape = "stdin"
    if not shape:
        return ""
    # Plain ASCII: this goes to stderr, and the console it is read on is cp1252.
    return (
        f"telegram route takes a notify level, not {shape}: {text}\n"
        "It is a config lookup, not a JSON-request command - it answers before this app sets up\n"
        "logging, so that a caller can parse its one line of stdout.\n"
        "\n"
        "  python -m dbabrain.telegram.cli route <level>\n"
        f"  levels: {', '.join(routing_levels())}, or one your groups define\n"
        "  python -m dbabrain.telegram.cli groups        # every configured level -> chat_id"
    )


def routing_levels() -> tuple[str, ...]:
    """The standard notify levels, for a message that has to name them."""
    from dbabrain.telegram.routing import STANDARD_LEVELS

    return STANDARD_LEVELS


def main(argv: list[str]) -> int:
    line_by_line()
    args = parse_args(argv)
    set_key_env(args.key, args.key_base64)

    # Before any logging setup or stdout patching: these two read config, print one JSON object
    # and exit. They are called by other apps on the hot path of every notification, so they must
    # be cheap and their stdout must carry nothing but the answer.
    if args.command in ("route", "groups"):
        from dbabrain.telegram import routing

        # `route` is the one command in this family that does NOT take the JSON-request contract,
        # and getting that wrong failed *silently*: `route '{"level":"critical"}'` looked up a
        # level literally named `{"level":"critical"}`, found nothing, and answered `chat_id: ""`
        # — which is exactly what genuinely broken routing looks like. It was written down as a
        # trap before the run of 0.17.0 and still caught nobody during it; a
        # note two screens up does not stop anyone, and a refusal does.
        if args.command == "route":
            refusal = _route_argument_refusal(args.level)
            if refusal:
                print(refusal, file=sys.stderr)
                return 2

        try:
            answer = routing.route_for_level(args.level) if args.command == "route" else routing.groups()
        except Exception as exc:  # noqa: BLE001 - a routing failure must be reported, not guessed at.
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(answer, ensure_ascii=False))
        return 0

    if args.command in GO_ON:
        # Each pass with the arguments as they were given: the update offset is read from the file by every pass.
        return another_pass.run_passes(
            lambda: _run(argparse.Namespace(**vars(args))),
            load_config=lambda: load_config(str(resolve_config_path("telegram", args.config))),
            seconds=lambda config: config.telegram.process_seconds)
    return _run(args)


def _run(args: argparse.Namespace) -> int:
    """One command, whole: its configuration read, its answer printed, its exit code."""
    logger = None
    try:
        config_path = str(resolve_config_path("telegram", args.config))
        config = load_config(config_path)
        patch_stdout(config.log_dir / "telegram_runtime.log", app_name="telegram")
        logger = setup_app_logger(config, app_name="telegram", enable_telegram_alerts=False, enable_console=False)
        if args.command in ("save-updates", "run-workflow") and args.offset is None:
            args.offset = config.telegram.update_offset
        log_function_call(logger, function_name=f"telegram.{args.command}", text=getattr(args, "text", ""))

        # No token is a *state*, not a fault. A fresh tool root has none until somebody creates a
        # bot, and `dbabrain init` schedules this workflow every second — so treating "nothing to
        # deliver with" as an error wrote one to the log per second, on an install where nothing
        # was wrong. It also took `APP-CONTROL` down with it, which reports through the same chat.
        #
        # A token that is *named and missing* still raises: that is a real misconfiguration, and
        # `config.resolve_bot_token` is where it belongs.
        if args.command == "use-bot":
            # Before `_missing_bot_token`, deliberately: this is the command you reach for when
            # the token is missing or points at the wrong bot, and gating it on a working token
            # would make it unusable in exactly the situation it exists for.
            from dbabrain.telegram.use_bot import UseBotError, use_bot

            settings = _telegram_settings_raw(config_path)
            try:
                result = use_bot(
                    args.ref,
                    data_dir=Path(config.telegram.bot_config_file).parent
                    if config.telegram.bot_config_file else Path(config_path).parent / "data",
                    api_url=config.telegram.api_url,
                    timeout_seconds=config.telegram.timeout_seconds,
                    dry_run=bool(args.dry_run),
                    telegram_settings=settings,
                    settings_path=getattr(config, "telegram_config_file", "") or "",
                )
            except UseBotError as exc:
                print(f"ERROR: {exc}", file=sys.stderr)
                return 1
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0

        if args.command == "command-level":
            # Ahead of the token check, as `use-bot` is: who may run a command is decided before a
            # node has a bot at all, and it asks Telegram nothing.
            result = call_telegram_function(telegram_function=args.telegram_function, args=args,
                                            config=config, config_path=config_path)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0

        if args.command in ("ai-assist", "ai-usage", "ai-show", "ai-ask"):
            result = _ai_command(args, config, config_path)
            if args.command == "ai-ask":
                # The answer is already printed; a line after it says which request it was, or why
                # nothing was asked.
                if result.get("skipped"):
                    print(f"Not asked: {result.get('reason')}")
                else:
                    print(f"\n(ai_request_id {result.get('ai_request_id')} - "
                          f"dbabrain telegram ai-show --id {result.get('ai_request_id')})")
                return 0 if result.get("ok") else 1
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
            return 0

        missing = _missing_bot_token(config)
        if missing:
            skipped = {
                "skipped": True,
                "reason": missing,
                # 1.5.0: this said to put the token in secrets/secret_text.json and run
                # `encrypt-secret`, which replaces the whole store - every password instance-add had put
                # there went with it. One secret goes in by secret-set, on stdin.
                "fix": _no_token_fix(config),
            }
            print(json.dumps(skipped, ensure_ascii=False, indent=2))
            return 0

        result = call_telegram_function(telegram_function=args.telegram_function, args=args, config=config, config_path=config_path)
        if args.command in ("save-updates", "run-workflow"):
            save_next_update_offset(config_path, result.get("next_update_offset"))
    except (TelegramUnreachable, TelegramRateLimited) as exc:
        if args.command not in ("save-updates", "run-workflow"):
            if logger:
                log_function_error(logger, function_name=f"telegram.{args.command}", error_text=str(exc))
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        # The polling pass met Telegram's gateway down, the road to it cut, or its rate limit: a state of this
        # second, said and left to the next pass. As an error it cost the bot the daemon's retry interval each
        # time - 835 times in 14 days on the worker - and no row is lost: the queue puts back what it could not
        # send.
        print(json.dumps({"skipped": True, "reason": f"Telegram not reached this pass: {exc}",
                          "next": "the next pass tries again"}, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:  # noqa: BLE001 - command-line failure path.
        if logger:
            log_command_failure(logger, function_name=f"telegram.{args.command}", exc=exc)
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def _telegram_settings_raw(config_path: Any) -> dict:
    """The telegram settings file as written, so `use-bot` can see a pin the parsed config hides.

    `parse_config` merges `telegram_bot_token_ref` from the settings file and the bot file into one
    value, which is exactly the thing `use-bot` has to tell apart: a ref set in the settings file
    WINS, so writing the bot file while one is pinned changes the name and not the token.
    """
    from dbabrain.lib.json_io import load_json_file

    try:
        raw = load_json_file(Path(config_path))
        named = raw.get("telegram_config_file")
        if named:
            settings = load_json_file(Path(config_path).parent / str(named))
            return settings.get("telegram") if isinstance(settings.get("telegram"), dict) else settings
        return raw.get("telegram") if isinstance(raw.get("telegram"), dict) else {}
    except Exception:  # noqa: BLE001 - a settings file we cannot read pins nothing
        return {}


def _no_token_fix(config: Any) -> str:
    """What to do when there is no bot token - the two steps a new node needs, or one when the ref is set.

    1.5.0: this said to put the token in secrets/secret_text.json and run `encrypt-secret`, which
    replaces the whole store; then `secret-set` alone - but `init` leaves `telegram_bot_token_ref` empty, and
    a token stored under a name nothing points at is never read (a new install's walk). `use-bot` points the
    node at it, reading the bot's id and name back from Telegram.
    """
    ref = str(getattr(config, "telegram_bot_token_ref", "") or "").strip()
    store = ("put its token into the store: `dbabrain common secret-set -` with "
             f"{{\"ref\": \"{ref or 'TELEGRAM_BOT_TOKEN'}\", \"value\": \"<the token>\"}} on stdin")
    if ref:
        return f"create a bot with @BotFather, then {store} (the ref this node already names)"
    return (f"create a bot with @BotFather, then {store}, then point this node at it: "
            "`dbabrain telegram --config config.json use-bot --ref TELEGRAM_BOT_TOKEN`")


def _missing_bot_token(config: Any) -> str:
    """Why there is no usable bot token, or "" when there is one.

    Deliberately *not* the `enabled` flag: `enabled` decides routing, this decides whether the
    toolkit holds the one thing without which no Telegram command can do anything. It answers by
    resolving the token exactly as the sender would.

    **A named-but-absent ref counts as "not configured", not as a fault**, and that is the whole
    point. `dbabrain init` writes `telegram_bot_token_ref` as a template — deliberately, because an
    earlier scaffold left it out and a real send failed with "bot token is empty", naming the
    symptom and not the missing field. So the shipped, correct, nothing-is-wrong state of a fresh
    tool root *is* a ref pointing at a secret nobody has added yet. Treating that as an error made
    a new install log one per second, and took `APP-CONTROL` down with it.

    The reason is returned rather than swallowed, so the caller can print what is missing. A
    mistyped ref is therefore still reported by name — it is just reported as "this is not set up"
    rather than as a crash, which is what it looks like from the outside either way.
    """
    try:
        token = str(config.telegram.resolved_bot_token or "").strip()
    except Exception as exc:  # noqa: BLE001 - a missing ref is a state; report it, do not raise.
        return str(exc)
    return "" if token else "no bot token is configured"


def save_next_update_offset(config_path: str, next_update_offset: Any) -> None:
    if next_update_offset is None:
        return

    # Telegram settings (incl. update_offset) live in data/telegram_config.json.
    path = resolve_telegram_config_path(config_path)
    data: dict[str, Any] = {}
    if path.exists():
        with path.open("r", encoding="utf-8-sig") as file:
            data = json.load(file)

    if data.get("update_offset") == next_update_offset:
        return

    data["update_offset"] = next_update_offset
    # Atomically: this file also holds the level -> chat routing, and it is rewritten whenever the
    # offset moves. Truncate-then-write left it empty when the process was killed in between.
    from dbabrain.lib.json_io import atomic_write_text

    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
