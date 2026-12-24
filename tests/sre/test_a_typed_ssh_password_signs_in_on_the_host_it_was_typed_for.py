"""An SSH password typed in the chat for a new lab host is the password dbabrain signs in with.

`/spbot_create_db_docker` offers two ways onto a remote host; one is a password typed for the occasion, which is what a
fresh VM has. The bot hands it over in an environment variable, so it is on no command line, and names the variable with
`--remote-password-env`. The login read that name as a ref of the encrypted secret store - no environment is read for a
password a request names - and no store holds a ref called `DBABRAIN_REMOTE_SSH_PASSWORD`: a typed password signed in
nowhere, with a message about a secret nobody had named.
"""

from __future__ import annotations

import json

import pytest
from conftest import shipped_config

from dbabrain.lib.docker_db_registry import DockerDbRequestError
from dbabrain.sre import cli
from dbabrain.telegram import command_cli
from dbabrain.telegram import command_processor as bot

TYPED = "typed-for-this-vm"
#: name, engine, version, mode, port, ref and value of the database's own password, where, as whom, how, ref, value,
#: recreate, install docker, backup
ANSWERS = ["lab01", "mssql", "2025-latest", "single", "-", "-", "-", "203.0.113.5", "root", "password", "-", TYPED,
           "no", "yes", "no"]


@pytest.fixture
def from_the_chat(monkeypatch):
    """What the bot starts for those answers: its arguments, with its environment as this process's own."""
    commands = json.loads(shipped_config("telegram_support_commands.json").read_text(encoding="utf-8"))
    raw = next(item for item in commands["telegram_support_commands"] if item["command_text"] == "spbot_create_db_docker")

    class Command:
        action_config, command_id = raw["action_config"], raw["command_id"]
        command_text, action_type = raw["command_text"], raw["action_type"]

    values = bot.cli_action_values(command=Command, args=ANSWERS, config_path="config.json", chat_id="1", user_id="1")
    argv = bot.build_cli_argv(Command.action_config, values)
    for name, value in command_cli.command_env(Command.action_config, values).items():
        monkeypatch.setenv(name, value)
    return argv


def _args(argv):
    return cli.build_parser().parse_args(argv[argv.index("dbabrain.sre.cli") + 1:])


def test_a_password_typed_in_the_chat_is_the_one_the_host_is_signed_in_with(from_the_chat, tmp_path):
    login = cli._remote_login(_args(from_the_chat), data_dir=str(tmp_path))

    assert (login["host"], login["username"], login["password"]) == ("203.0.113.5", "root", TYPED)
    assert TYPED not in " ".join(from_the_chat), "a command line is readable by every process of the host"


def _by_hand(*flags):
    return cli.build_parser().parse_args(["create-db-docker", "--name", "lab01", "--engine", "postgres", "--version", "18",
                                          "--remote-host", "203.0.113.5", "--remote-user", "root", *flags])


@pytest.mark.parametrize("flags, value, why", [
    (("--remote-password-env", "SSH_PW"), "", "names an environment variable that is empty"),
    (("--remote-password-env", "SSH_PW", "--remote-password-ref", "REMOTE_LAB"), TYPED, "state one"),
    (("--remote-password-env", "DBABRAIN_SECRET_KEY"), TYPED, "one of this node's own keys"),
])
def test_a_variable_that_is_empty_doubled_or_the_nodes_own_key_is_refused_by_name(monkeypatch, tmp_path, flags, value, why):
    monkeypatch.setenv(flags[1], value)

    with pytest.raises(DockerDbRequestError, match=why):
        cli._remote_login(_by_hand(*flags), data_dir=str(tmp_path))
