"""``telegram mask-stored-secrets``: the secret answers a node kept before a closed run kept none.

A password typed to the bot was taken out of the chat and out of two tables, and stayed in the run's state, in the row of
a command sent in one line, and in every listing of a person's commands sent back to them. What is typed from now on is not
kept (``lib.workflow_steps.without_secrets``); this finds what is there, by the steps the command file marks ``secret``.

It masks the store and nothing else: a backup of the store holds what the store held, and a message of the bot older
than 48 hours cannot be deleted from its chat. A password that was typed is a password to change.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from dbabrain.db import DbaBrainStore
from dbabrain.lib import workflow_steps as ws
from dbabrain.lib.telegram_command_text import parse_command_message
from dbabrain.telegram.command_base import DEFAULT_COMMANDS_PATH
from dbabrain.telegram.command_conversation import masked_command_line, secret_positions
from dbabrain.telegram.command_processor import command_args_from_text, load_support_commands


def mask_stored_secrets(*, sqlite_path: Any, commands_path: str | Path = DEFAULT_COMMANDS_PATH, apply: bool = False
                        ) -> dict[str, Any]:
    """Count the rows that hold a secret answer, and with ``apply`` mask them. No value is in the answer."""
    asking = [command for command in load_support_commands(commands_path) if secret_positions(command)]

    def line_of(command: Any) -> Any:
        def masked(text: str) -> tuple[str, list[str]]:
            args = command_args_from_text(text, command, list(parse_command_message(text)["args"]))
            line, secrets = masked_command_line(command, args)
            return line, [value for value in secrets if value != ws.SECRET_MASK]
        return masked

    found = DbaBrainStore(sqlite_path).mask_stored_secret_answers(
        positions={command.command_id: secret_positions(command) for command in asking},
        lines={f"/{command.command_text}": line_of(command) for command in asking}, apply=bool(apply))
    return {"applied": bool(apply), "commands": [command.command_text for command in asking], **found}
