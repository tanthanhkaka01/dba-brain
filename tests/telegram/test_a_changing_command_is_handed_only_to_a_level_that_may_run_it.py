"""A runbook is the asker's level: a command that changes something is handed only to a user whose
Telegram level may run it (0.38.0, 1.328; the assistant's tool gone in 2.6.0.5).

The operator's rule for the assistant's runbook: *a command that changes something - a forced backup on
production by day, a restore, a delete - is given with what it touches and the confirmation it asks;
a user whose Telegram level may not run it is told so, not handed the line.* The bot already holds
its commands to ``telegram_users.json`` levels (``commands.can_run_command``); an assistant that
dictates the same command's CLI line to anyone who asks would be a second door around that rule.

So the level is held where the line is made, not in the prompt:

* the level a step takes is the ``command_type`` of the bot command that does the same thing **on
  this node** - found by what it runs, so a node that raised, renamed or switched off its command
  is held to its own value;
* an asker below it gets the step **without** its lines - the CLI line, the master's form and the
  Telegram line - with why, what it would touch, and the level it takes;
* a dry run, a check and a listing change nothing and stay everyone's;
* the node's operator at its own command line (``telegram ai-ask``) holds the passphrase already
  and has no Telegram level: every line;
* a node with no bot command for a step has no level to hold it to, and gives it at the command
  line only - the strictest reading, as for an operation its configuration forgot.

2.6.0.5 (the operator, 2026-12-19: *drop the separate tools, keep the common MCP*) took the assistant's
``backup_runbook`` tool away: ``lib.backup_runbook`` still builds the runbook and holds it to a level, and is held
here; the assistant is handed no changing line by any tool - its tools are the MCP server's that only read.
"""

from __future__ import annotations

import json

import pytest

from tests.backup_restore.test_the_ai_assistant_says_how_to_run_a_backup_or_a_restore_by_hand import (
    ENVIRONMENTS, ESTATE, SHIPPED_COMMANDS, WORKER, _step)
from tests.common.test_the_ai_assistant_tools_only_read import _context as _tool_context

from dbabrain.lib import backup_runbook as R
from dbabrain.telegram import ai_tools as T
from dbabrain.telegram.commands import can_run_command

#: Every key that hands a step over. A withheld step carries none of them.
LINES = ("cli", "from_master")


def _answer(*, level: int = 100, operator: bool = False, commands: dict = SHIPPED_COMMANDS, **asked) -> dict:
    """The runbook asked for, held to the asker as the bot holds its commands (``can_run_command``)."""
    answer = R.build(ESTATE, node=WORKER, twins=R.bot_twins(commands), environments=ENVIRONMENTS, **asked)
    if "node" not in answer:
        return answer  # the index: ids only, no line to hold back
    if operator:
        R.for_asker(answer, asker_level=None)
    else:
        R.for_asker(answer, asker_level=level, may_run=lambda needed: can_run_command(
            allow_command=level, user_type=level, command_type=needed))
    return answer


def _changing(runbook: dict) -> list[dict]:
    return [step for step in runbook["steps"] if step["changes"]]


def _reading(runbook: dict) -> list[dict]:
    return [step for step in runbook["steps"] if not step["changes"]]


# ACME_APPDB_TO_DRILL is an SMB entry: not run since 2.2.0 (1.596), so its runbook carries no line to withhold.
@pytest.mark.parametrize("asked", [{"backup_id": "ACME_STORE_PG"}, {"restore_id": "ACME_STORE_TO_LAB"}])
def test_a_user_below_the_commands_level_is_told_so_and_not_handed_the_line(asked):
    """The shipped backup and restore commands take level 50; this asker is level 1."""
    answer = _answer(level=1, **asked)
    runbook = (answer["backups"] or answer["restores"])[0]
    assert answer["asker"]["telegram_level"] == 1 and answer["asker"]["withheld_steps"] == len(_changing(runbook))
    for step in _changing(runbook):
        assert not any(key in step for key in LINES), step["step"]
        assert "takes Telegram level 50" in step["withheld"] and "the asker's level is 1" in step["withheld"]
        assert step["touches"], "what it would change is still said"
        assert step["telegram_level_needed"] == 50
    for step in _reading(runbook):
        assert "cli" in step or "cli_not_written" in step, f"{step['step']} changes nothing: it stays"
    blocks = [runbook["telegram"]] if runbook["kind"] == "backup" else list(runbook["telegram"].values())
    for block in blocks:
        assert block["asker_may_run"] is False and "line" not in block and "runs" not in block
        assert block["level"] == 50 and block["command"].startswith("/spbot_"), "which command, and its level"
    # Not one changing command line is anywhere in what the model was given.
    text = json.dumps(answer)
    assert " --force\"" not in text and "--copy-only" not in text and "backup-stop --config" not in text
    assert "LATEST" not in text


@pytest.mark.parametrize("asked", [{"backup_id": "ACME_STORE_PG"}, {"restore_id": "ACME_STORE_TO_LAB"}])
def test_a_user_at_the_commands_level_is_handed_it_with_what_it_touches(asked):
    answer = _answer(level=50, **asked)
    runbook = (answer["backups"] or answer["restores"])[0]
    assert "withheld_steps" not in answer["asker"]
    for step in _changing(runbook):
        assert "withheld" not in step and ("cli" in step or "cli_not_written" in step)
        assert step["touches"] and step["confirmation"].startswith("none"), "given with what it touches"
        assert step["telegram_level_needed"] == 50
    blocks = [runbook["telegram"]] if runbook["kind"] == "backup" else list(runbook["telegram"].values())
    assert all(block["asker_may_run"] is True and block["line"].startswith("/spbot_") for block in blocks)


def test_the_level_compared_is_the_bots_own_rule():
    """One comparison for the bot and the assistant: what `can_run_command` refuses, `for_asker`
    withholds - a command switched off (-1) from everyone, a public one (0) from nobody."""
    for needed, user in ((10, 9), (10, 10), (50, 10), (100, 100), (0, 0), (-1, 100)):
        commands = json.loads(json.dumps(SHIPPED_COMMANDS))
        for record in commands["telegram_support_commands"]:
            if record["command_text"] == "spbot_backup":
                record["command_type"] = needed
        answer = R.build(ESTATE, backup_id="ACME_APPDB_FULL", node=WORKER, twins=R.bot_twins(commands),
                         environments=ENVIRONMENTS)
        R.for_asker(answer, asker_level=user, may_run=lambda level, user=user: can_run_command(
            allow_command=user, user_type=user, command_type=level))
        allowed = can_run_command(allow_command=user, user_type=user, command_type=needed)
        step = _step(answer["backups"][0], "Run job full now")
        assert ("cli" in step) is allowed and ("withheld" in step) is (not allowed), (needed, user)


def test_a_command_switched_off_on_this_node_is_given_in_no_chat():
    commands = json.loads(json.dumps(SHIPPED_COMMANDS))
    for record in commands["telegram_support_commands"]:
        if record["command_text"] == "spbot_restore":
            record["command_type"] = -1
    runbook = _answer(level=100, commands=commands, restore_id="ACME_STORE_TO_LAB")["restores"][0]
    step = _step(runbook, "Restore to the newest backup")
    assert "cli" not in step and "switched off on this node" in step["withheld"]
    assert "ai-ask" in step["withheld"], "where it is still given: the node's own command line"
    assert runbook["telegram"]["restore"]["switched_off"]
    # Copy only is its own command with its own level, still 50 here: a level-100 user keeps it.
    assert "cli" in _step(runbook, "Copy only - nothing restored")


def test_a_node_with_no_bot_command_for_it_gives_it_at_the_command_line_only():
    none = {"telegram_support_commands": []}
    runbook = _answer(level=100, commands=none, backup_id="ACME_APPDB_FULL")["backups"][0]
    assert runbook["telegram"] == {"available": False,
                                   "why": "this node's telegram_support_commands.json has no command that runs it"}
    step = _step(runbook, "Run job full now")
    assert "cli" not in step and "no Telegram level says who may run it" in step["withheld"]
    assert "cli" in _step(runbook, "Dry run of job full")
    at_the_node = _answer(operator=True, commands=none, backup_id="ACME_APPDB_FULL")
    assert "cli" in _step(at_the_node["backups"][0], "Run job full now")


def test_the_nodes_operator_at_its_command_line_is_handed_every_line():
    """`telegram ai-ask`: whoever runs the node's CLI holds its passphrase already."""
    answer = _answer(level=0, operator=True, backup_id="ACME_STORE_PG")
    assert answer["asker"] == {"is": "the node's operator, at its command line", "handed": "every line"}
    runbook = answer["backups"][0]
    assert all("cli" in step and "withheld" not in step for step in runbook["steps"])
    assert runbook["telegram"]["line"] == "/spbot_backup ACME_STORE_PG -"
    assert _step(runbook, "Run job database_full now")["telegram_level_needed"] == 50, "the level is still said"


def test_the_listing_of_ids_holds_nothing_back_because_it_hands_nothing_over():
    assert "asker" not in _answer(level=0)
    assert len(_answer(level=0)["backups"]) == 5


def test_the_assistant_is_handed_no_changing_line_by_any_tool(tmp_path):
    """2.6.0.5: no runbook tool; every tool it is offered is one the MCP server marks read-only."""
    context = _tool_context(tmp_path)
    offered = T.tool_definitions(context.settings, context.mcp)
    assert "backup_runbook" not in [tool["name"] for tool in offered]
    assert T.run_tool(context, "backup_runbook", {"backup_id": "ACME_STORE_PG"}).is_error
    assert all(tool["read_only"] for tool in context.mcp.offered)
