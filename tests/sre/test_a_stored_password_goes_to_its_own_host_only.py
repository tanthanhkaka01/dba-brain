"""The bot's lab command sends a stored password to the host it is the login of, and to no other.

`/spbot_create_db_docker` signs in over SSH to the host it is told, with the secret it is told by its ref. At a shell
that is the operator's own business. In a chat it is asked by anybody at the command's level - and a host of their
own with the ref of the estate's most powerful login had that password sent to them (2.7.0.63, the review of
2026-12-22, N-13). A password typed for the occasion still goes wherever it is meant to.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest
from conftest import present_copies

from dbabrain.sre import cli
from dbabrain.sre.remote import RemoteHostError, require_ref_of_host
from dbabrain.telegram.command_processor import DEFAULT_COMMANDS_PATH

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def data(tmp_path, monkeypatch):
    """An inventory of one Linux host and the login it is reached with."""
    from dbabrain.lib import cmd_access, data_sources

    host = {"server_id": "LAB-1", "ip": "192.0.2.11", "platform": "linux",
            "cmd_access": {"enabled": True, "method": "ssh", "credential_name": "dev"}}

    def resolve(target, *, data_dir=None):
        if target not in ("LAB-1", "192.0.2.11"):
            raise LookupError("no such host")
        return host

    monkeypatch.setattr(data_sources, "resolve_target_instance", resolve)
    monkeypatch.setattr(data_sources, "load_remote_credentials", lambda _data_dir: {})
    monkeypatch.setattr(cmd_access, "resolve_cmd_access", lambda instance, **_k: {**instance["cmd_access"], "host": instance["ip"]})
    monkeypatch.setattr(cmd_access, "resolve_cmd_credential", lambda _block, _known: {"username": "dev", "password_ref": "REMOTE_LAB_1"})
    return tmp_path


def test_the_hosts_own_login_is_sent_to_it(data):
    require_ref_of_host("192.0.2.11", "REMOTE_LAB_1", data_dir=data)


@pytest.mark.parametrize("host, ref, why", [
    ("203.0.113.5", "REMOTE_LAB_1", "only to a host of the inventory"),
    ("192.0.2.11", "MSSQL_PROD_SA", "is not the login of 192.0.2.11"),
    ("evil.example", "MSSQL_PROD_SA", "only to a host of the inventory"),
])
def test_a_stored_password_is_sent_to_no_other_host(data, host, ref, why):
    with pytest.raises(RemoteHostError, match=why):
        require_ref_of_host(host, ref, data_dir=data)


def test_a_typed_password_names_no_stored_one_and_goes_where_it_is_meant(data):
    require_ref_of_host("203.0.113.5", None, data_dir=data)
    require_ref_of_host("203.0.113.5", "", data_dir=data)


def test_a_stored_key_is_not_used_for_a_host_named_in_a_chat(data):
    with pytest.raises(RemoteHostError, match="stored SSH key"):
        require_ref_of_host("192.0.2.11", None, data_dir=data, by_key=True)


def test_the_check_comes_before_the_secret_is_read(data, monkeypatch):
    monkeypatch.setattr("dbabrain.sre.remote.resolve_remote_ssh_password",
                        lambda **_k: pytest.fail("the password was read for a host it is not the login of"))
    args = argparse.Namespace(remote_host="203.0.113.5", remote_user="root", remote_key=None, remote_password=None,
                              remote_password_ref="MSSQL_PROD_SA", remote_password_env=None, remote_port=None, key=None,
                              key_base64=None, stored_login_of_its_host=True)
    with pytest.raises(RemoteHostError):
        cli._remote_login(args, data_dir=str(data))


@pytest.mark.parametrize("path", present_copies(DEFAULT_COMMANDS_PATH, REPO / "data" / "telegram_support_commands.example.json"))
def test_every_catalogue_of_the_bot_runs_it_that_way(path):
    commands = json.loads(Path(path).read_text(encoding="utf-8-sig"))["telegram_support_commands"]
    command = next(item for item in commands if item["command_text"] == "spbot_create_db_docker")

    assert "--stored-login-of-its-host" in command["action_config"]["command_argv"], "always, not on a condition"
