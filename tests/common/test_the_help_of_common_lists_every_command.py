"""`dbabrain common --help` lists every command, as the bare command does.

Two commands of `common` still have an argument parser. `--help` reached it, and answered with those two as if they were
all there is: whoever asked a tool of a hundred and forty commands what it can do was told `add-sql` and
`metric-toggle`. A name `common` does not have was answered from the same two.
"""

from __future__ import annotations

import json

import pytest

from dbabrain.common import cli
from tests.common.test_common_cli_json_contract import ALL_COMMANDS, STDIN_ONLY_COMMANDS


@pytest.mark.parametrize("flag", ["--help", "-h"])
def test_help_lists_every_command_and_is_an_answer_not_an_error(capsys, flag):
    assert cli.main([flag]) == 0

    out, err = capsys.readouterr()
    listed = {line.split()[0] for line in out.splitlines() if line.startswith("  ") and line.split()}
    assert not (set(ALL_COMMANDS) | set(STDIN_ONLY_COMMANDS)) - listed, "listed by the bare command, so by this one"
    assert err == ""


def test_the_bare_command_still_lists_them_as_a_mistake(capsys):
    assert cli.main([]) == 2
    assert capsys.readouterr().err.strip() == cli.USAGE.strip()


def test_a_name_common_does_not_have_is_pointed_at_the_list(capsys):
    assert cli.main(["no-such-command", "{}"]) != 0

    answer = json.loads(capsys.readouterr().out)
    assert answer["success"] is False and "'no-such-command'" in answer["error"] and "common --help" in answer["error"]
    assert "add-sql, metric-toggle" not in answer["error"]


@pytest.mark.parametrize("command", ["add-sql", "metric-toggle"])
def test_the_two_commands_with_a_parser_keep_their_own_help(capsys, command):
    with pytest.raises(SystemExit) as ended:
        cli.main([command, "--help"])
    assert ended.value.code == 0 and command in capsys.readouterr().out
