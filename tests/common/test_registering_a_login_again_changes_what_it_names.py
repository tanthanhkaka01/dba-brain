"""Registering a host's login again changes what the request names, keeps the rest, and says what it replaced.

`remote-credential-add` with `replace` is how a changed password or account reaches a host's record. It wrote the whole
`cmd_access` anew from what a first registration needs: `cert_validation` went, so the next session took any certificate; so
did how WinRM signs in, the oldest SMB dialect of the shares, the time limits, the address the certificate is for and a port of
the host's own - and the answer said *replaced* and nothing more. The login's own record lost its owner and its note, and, where
the request gave no password, the reference to the one it had.

What does go is what the change itself makes untrue: the fields of a method the host is no longer reached by, the version of a
shell that is another one now, a login written in the block where a registered one takes its place. Each is said.
"""

from __future__ import annotations

import json

import pytest

from dbabrain.common import remote_credential_admin
from dbabrain.lib import cmd_access, shared_objects

KEY = "a made-up passphrase"
SERVER = "ACME-192-0-2-60"
NAME = "remote_2.60_admin"
WINRM = {"enabled": True, "method": "winrm", "host": "db60.example.com", "port": 5986, "shell": "powershell",
         "shell_version": "5.1", "ssl": True, "winrm_auth": "kerberos", "cert_validation": True, "smb_min_protocol": "SMB3",
         "timeout_seconds": 45, "command_timeout_seconds": 900, "output_after_exit_seconds": 20, "credential_name": NAME}
SSH = {"enabled": True, "method": "ssh", "host": "192.0.2.60", "port": 2222, "shell": "sh", "auth_type": "password",
       "key_file": "node.key", "timeout_seconds": 45, "credential_name": NAME}
LOGIN = {"credential_name": NAME, "username": "admin", "password_ref": "SHARED_ADMIN", "role": "SERVICE",
         "account_owner": "the platform team", "note": "expires in May", "_comment": "asked for by the platform team"}


@pytest.fixture()
def node(tmp_path):
    """A node with one host; `node(block)` writes it and returns the function that registers its login again."""
    def make(block, *, platform="windows"):
        (tmp_path / "db_instances.json").write_text(json.dumps({"db_instances": [
            {"server_id": SERVER, "ip": "192.0.2.60", "db_type": "host", "platform": platform, "cmd_access": block}]}), "utf-8")
        (tmp_path / "users.json").write_text(json.dumps({"remote_credentials": [
            {"server_id": SERVER, "host": block.get("host", ""), "server_description": "the reporting host",
             "credentials": [dict(LOGIN), {"credential_name": "other", "username": "svc", "password_ref": "OTHER"}]}]}), "utf-8")

        def again(**request):
            return remote_credential_admin.add_remote_credential(
                {"server_id": SERVER, "username": "admin", "credential_name": NAME, "replace": True, **request},
                data_dir=tmp_path, key=KEY)
        return again

    make.block = lambda: json.loads((tmp_path / "db_instances.json").read_text("utf-8"))["db_instances"][0]["cmd_access"]
    make.group = lambda: json.loads((tmp_path / "users.json").read_text("utf-8"))["remote_credentials"][0]
    make.login = lambda: next(c for c in make.group()["credentials"] if c["credential_name"] == NAME)
    return make


def _said(answer):
    return {(item["record"], item["field"]): (item["was"], item["now"]) for item in answer["replaced_fields"]}


def test_a_new_password_changes_the_login_and_leaves_the_way_to_the_host_as_it_was(node):
    again = node(dict(WINRM))

    answer = again(password="new", password_ref="", method="winrm")

    assert node.block() == WINRM
    assert not [key for key in _said(answer) if key[0] == "cmd_access"], answer["replaced_fields"]


def test_as_whom_a_host_is_read_is_stated_from_the_first_time_kept_and_gone_with_its_method(node):
    first = node({}, platform="linux")
    first(password="new", auth_type="password", method="ssh")
    assert node.block()["run_as"] == "login"

    again = node({**SSH, "run_as": "root"}, platform="linux")
    again(password="new", method="ssh")
    assert node.block()["run_as"] == "root", "not named, so it stays"

    moved = node({**SSH, "run_as": "root"}, platform="windows")
    moved(password="new", method="winrm")
    assert node.block()["run_as"] == "login", "root is ssh's word"
    moved(password="new", method="winrm", run_as="administrator")
    assert node.block()["run_as"] == "administrator"


def test_a_word_for_another_platform_is_refused_and_nothing_is_written(node):
    again = node(dict(WINRM))
    with pytest.raises(remote_credential_admin.InstanceAdminError, match="administrator is Windows' word.*Nothing was written"):
        again(password="new", method="winrm", run_as="root")
    assert node.block() == WINRM and node.login()["password_ref"] == "SHARED_ADMIN"


def test_an_ssh_host_keeps_its_port_its_shell_and_how_it_signs_in(node):
    again = node(dict(SSH), platform="linux")

    again(password="new", method="ssh")

    assert node.block() == SSH, "a stated auth_type password is not asked for again"


def test_what_the_request_names_replaces_what_was_there_and_is_said(node):
    again = node(dict(WINRM))

    answer = again(method="winrm", port=5985, ssl=False, host="192.0.2.60", enabled=False)

    assert node.block() == {**WINRM, "port": 5985, "ssl": False, "host": "192.0.2.60", "enabled": False}
    said = _said(answer)
    assert said[("cmd_access", "port")] == ("5986", "5985") and said[("cmd_access", "ssl")] == ("true", "false")
    assert said[("cmd_access", "host")] == ("db60.example.com", "192.0.2.60") and said[("cmd_access", "enabled")] == ("true", "false")
    assert len([key for key in said if key[0] == "cmd_access"]) == 4


def test_another_method_takes_its_own_port_and_shell_and_drops_only_what_the_old_one_read(node):
    again = node(dict(WINRM))

    answer = again(password="p", method="ssh", auth_type="password", shell="bash")

    assert node.block() == {"enabled": True, "method": "ssh", "host": "db60.example.com", "port": 22, "shell": "bash",
                            "auth_type": "password", "smb_min_protocol": "SMB3", "timeout_seconds": 45,
                            "command_timeout_seconds": 900, "output_after_exit_seconds": 20, "credential_name": NAME}
    said = _said(answer)
    assert said[("cmd_access", "cert_validation")] == ("true", None) and said[("cmd_access", "winrm_auth")] == ("kerberos", None)
    assert said[("cmd_access", "shell_version")] == ("5.1", None), "5.1 was PowerShell's"
    assert said[("cmd_access", "method")] == ("winrm", "ssh") and said[("cmd_access", "port")] == ("5986", "22")


def test_a_login_written_in_the_block_gives_way_to_the_registered_one_and_its_password_is_not_shown(node):
    block = {key: value for key, value in WINRM.items() if key != "credential_name"}
    again = node({**block, "username": "typed", "password": "made-up-secret"})

    answer = again(method="winrm")

    assert node.block() == WINRM
    assert _said(answer)[("cmd_access", "username")] == ("typed", None)
    assert _said(answer)[("cmd_access", "password")] == ("***", None) and "made-up-secret" not in json.dumps(answer)


def test_the_logins_own_record_keeps_what_the_request_does_not_name(node):
    again = node(dict(WINRM))

    answer = again(username="ACME\\admin", note="moved to the domain")

    assert node.login() == {**LOGIN, "username": "ACME\\admin", "note": "moved to the domain"}, \
        "the password it had is still the one it is reached with"
    assert _said(answer) == {("credential", "username"): ("admin", "ACME\\admin"),
                             ("credential", "note"): ("expires in May", "moved to the domain")}
    assert answer["password_ref"] == "SHARED_ADMIN"


def test_the_group_keeps_the_address_the_block_names_so_the_login_is_found(node):
    """A login is looked up under the group whose host is the block's: the two are one address."""
    again = node(dict(WINRM))

    again(password="new", method="winrm")

    assert node.group()["host"] == "db60.example.com" and node.group()["server_description"] == "the reporting host"
    assert cmd_access.resolve_cmd_credential(node.block(), [node.group()])["username"] == "admin"


def test_the_blocks_address_wins_over_the_groups_and_the_logins_name_is_still_made_from_the_inventorys(node, tmp_path):
    """The block is what the host is reached by. A login's name is made from the inventory's address, as it was the first
    time - from the block's it would be another login's name, and a second record beside the first."""
    node(dict(WINRM))
    users = json.loads((tmp_path / "users.json").read_text("utf-8"))
    users["remote_credentials"][0]["host"] = "192.0.2.60"
    (tmp_path / "users.json").write_text(json.dumps(users), "utf-8")

    answer = remote_credential_admin.add_remote_credential(
        {"server_id": SERVER, "username": "admin", "password": "new", "method": "winrm", "replace": True},
        data_dir=tmp_path, key=KEY)

    assert node.block() == WINRM and node.group()["host"] == "db60.example.com"
    assert answer["credential_name"] == NAME and answer["replaced"] is True
    assert _said(answer)[("remote_credentials", "host")] == ("192.0.2.60", "db60.example.com")


def test_an_address_without_a_method_is_refused_where_it_would_lose_the_hosts_logins(node):
    again = node(dict(WINRM))
    before = node.group()

    with pytest.raises(remote_credential_admin.InstanceAdminError, match="no longer be found"):
        again(password="new", host="192.0.2.61")

    assert node.group() == before and node.block() == WINRM


def test_a_host_not_yet_wired_keeps_the_address_its_logins_stand_under(node, tmp_path):
    again = node({"host": "db60.example.com"})
    instances = json.loads((tmp_path / "db_instances.json").read_text("utf-8"))
    del instances["db_instances"][0]["cmd_access"]
    (tmp_path / "db_instances.json").write_text(json.dumps(instances), "utf-8")

    again(password="new", method="winrm")

    assert node.block()["host"] == node.group()["host"] == "db60.example.com"


def test_a_new_password_under_a_reference_of_its_own_says_the_reference_it_leaves(node):
    again = node(dict(WINRM))

    answer = again(password="new", method="winrm")

    assert _said(answer)[("credential", "password_ref")] == ("SHARED_ADMIN", node.login()["password_ref"])


def test_a_first_registration_replaces_nothing_and_says_so(node, tmp_path):
    node(dict(WINRM))
    (tmp_path / "users.json").unlink()
    instances = json.loads((tmp_path / "db_instances.json").read_text("utf-8"))
    del instances["db_instances"][0]["cmd_access"]
    (tmp_path / "db_instances.json").write_text(json.dumps(instances), "utf-8")

    answer = remote_credential_admin.add_remote_credential(
        {"server_id": SERVER, "username": "admin", "password": "p", "method": "winrm"}, data_dir=tmp_path, key=KEY)

    assert answer["replaced"] is False and answer["replaced_fields"] == []
    assert node.block() == {"enabled": True, "method": "winrm", "host": "192.0.2.60", "shell": "powershell", "port": 5985,
                            "credential_name": answer["credential_name"], "ssl": False, "run_as": "login"}


def test_the_next_steps_it_names_are_requests_those_commands_take(node):
    """Both were given a ``server_id``, which neither takes: whoever did as told was refused twice."""
    import re

    from dbabrain.lib import cli_types

    steps = node(dict(WINRM))(password="p", method="winrm")["next"]
    assert [step.split(" '")[0] for step in steps] == ["dbabrain common check-secret", "dbabrain sre run-filled host-facts"]
    requests = [json.loads(re.search(r"'(.*)'", step).group(1)) for step in steps]
    assert requests == [{"server_ids": [SERVER]}, {"target": SERVER}]
    assert "server_ids" in cli_types.CheckSecretRequest.__annotations__


def test_the_answer_is_the_declared_one(node):
    answer = node(dict(WINRM))(password="p", method="ssh", auth_type="password", shell="bash")

    assert shared_objects.check_record("output_registration", answer, where="the answer") == []
    assert answer["replaced_fields"] and all(
        shared_objects.check_record("output_replaced_field", item, where="a value") == [] for item in answer["replaced_fields"])
