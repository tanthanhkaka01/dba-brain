"""A host's `cmd_access` says how its session is opened, and every login built from it says the same.

The session read two fields the reference did not declare - ``winrm_auth`` and ``cert_validation``, which the security
page tells a person to state - and the reference declared one the session never read: ``passphrase``, where the session
reads ``key_passphrase``. Three things came of it. A record that followed the security page was called a record with an
unknown field. A backup and a restore, which build their own login from the record, carried ``ssl`` and dropped the
certificate check without a word. And what is shown nowhere was looked for by the name nothing used: the passphrase of a
sealed key went into the evidence file of a host operation, and onto the screen of a dry run.
"""

from __future__ import annotations

import inspect
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import backup, restore_by_id, restore_script, spec_builder
from dbabrain.common import filecopy, host_ops, hostcmd
from dbabrain.common import remote_exec as rx
from dbabrain.lib import cmd_access, data_sources, model_rules
from dbabrain.sre import adhoc_cmd, run_filled

REFERENCE = Path(rx.__file__).parent / "catalogue" / "shared_config_objects.json"
STATED = {"ssl": True, "winrm_auth": "kerberos", "cert_validation": True}
SSH = {"method": "ssh", "host": "192.0.2.10", "username": "u", "key_file": str(Path("/keys/lab").absolute())}


def _declared() -> dict[str, dict]:
    [block] = [item for item in json.loads(REFERENCE.read_text(encoding="utf-8"))["shared_config_objects"]
               if item["object"] == "cmd_access"]
    return {item["field"]: item for item in block["fields"]}


def test_the_session_reads_no_field_the_reference_does_not_declare():
    read = set(re.findall(r"""(?:values|merged)(?:\.get\(|\[)"(\w+)\"""", inspect.getsource(rx.RemoteAccess.from_json)))

    # `platform` is the instance's; `auth` is what a request's own host block may call winrm_auth; `passphrase` is refused.
    assert read - set(_declared()) == {"platform", "auth", "passphrase"}


def test_a_block_that_checks_the_hosts_certificate_is_a_block_of_the_reference():
    model_rules.validated("cmd_access", {"method": "winrm", **STATED})
    access = rx.RemoteAccess.from_json({"method": "winrm", "host": "192.0.2.10", "username": "u", "password": "p", **STATED})

    assert (access.ssl, access.winrm_auth, access.cert_validation) == (True, "kerberos", True)
    with pytest.raises(Exception, match="winrm_auth"):
        model_rules.validated("cmd_access", {"method": "winrm", "winrm_auth": "anything"})


def test_what_opens_a_key_has_one_name_and_the_other_is_refused():
    assert rx.RemoteAccess.from_json({**SSH, "key_passphrase": "opens-it"}).key_passphrase == "opens-it"
    with pytest.raises(rx.RemoteExecError, match="'key_passphrase'"):
        rx.RemoteAccess.from_json({**SSH, "passphrase": "opens-it"})


def test_what_a_file_may_not_hold_is_what_is_shown_nowhere():
    assert set(cmd_access.SECRET_FIELDS) == {name for name, item in _declared().items()
                                             if item["constraint"].get("forbidden_in_config")}


@pytest.mark.parametrize("shown", [
    lambda access: host_ops.resolve_host("LAB", access=access).to_dict(),
    lambda access: adhoc_cmd.masked({"access": access}), lambda access: run_filled.masked({"access": access}),
], ids=["evidence", "run-cmd-adhoc", "run-filled"])
def test_neither_the_password_nor_the_passphrase_of_a_key_is_shown(shown):
    text = json.dumps(shown({**SSH, "platform": "linux", "password": "THE-PASSWORD", "key_passphrase": "OPENS-THE-KEY"}))

    assert "THE-PASSWORD" not in text and "OPENS-THE-KEY" not in text and text.count("***") == 2


@pytest.fixture
def target(monkeypatch):
    """A Windows host of the inventory, reached over WinRM, whose certificate is to be checked."""
    record = {"server_id": "SRV", "ip": "192.0.2.9", "platform": "windows",
              "cmd_access": {"enabled": True, "method": "winrm", "credential_name": "cred", **STATED}}
    monkeypatch.setattr(data_sources, "load_db_instances", lambda *_a, **_k: [record])
    monkeypatch.setattr(data_sources, "load_remote_credentials", lambda *_a, **_k: [
        {"credentials": [{"credential_name": "cred", "username": "CORP\\dba", "password_ref": "REF"}]}])
    monkeypatch.setattr(data_sources, "resolve_ssh_password", lambda **_k: "p")
    return backup.resolve_ssh_target("SRV", label="job")


def _host_of_a_restore(**fields):
    job = SimpleNamespace(restore_id="R", label="R", target_server_id="SRV", target_container="", db_type="sqlserver",
                          restore_from="repository", target_backup_dir="D:/stage", target_visible_dir="D:/stage")
    return restore_by_id._host_block(job, data_dir=None, load_secrets=lambda: {"REF": "p"})


def _staging_login(target):
    return restore_script._ssh_login(target, data_dir=None, key=None, key_base64=None)


@pytest.mark.parametrize("block", [
    lambda target: spec_builder.host_block(target, secrets={"REF": "p"}),
    lambda target: _host_of_a_restore(),
    lambda target: restore_script._ssh_host_block(_staging_login(target)),
    lambda target: restore_by_id._os_login(
        SimpleNamespace(restore_id="R"), SimpleNamespace(credential_name="cred", username="CORP\\dba"), {"REF": "p"},
        host=_host_of_a_restore(), data_dir=None),
], ids=["backup", "restore", "staging checks", "SQL as an OS login"])
def test_every_login_of_a_backup_or_a_restore_opens_the_session_its_record_states(target, block):
    built = block(target)
    model_rules.validated("input_host_block", built)
    access = rx.RemoteAccess.from_json(hostcmd.access_for(hostcmd.parse_host(built)))

    assert (access.method, access.ssl, access.winrm_auth, access.cert_validation) == ("winrm", True, "kerberos", True)


def test_a_staging_copy_opens_the_session_its_record_states(target, monkeypatch):
    opened = []
    monkeypatch.setattr(rx, "open_session", opened.append)
    login = _staging_login(target)
    model_rules.validated("input_file_login", login)
    filecopy._winrm(login, role="target")

    access = rx.RemoteAccess.from_json(opened[0])
    assert (access.ssl, access.winrm_auth, access.cert_validation) == (True, "kerberos", True)


@pytest.mark.parametrize("wrapper", [rx._INVOKE_COMMAND_WRAPPER, rx._INVOKE_COMMAND_AS_CURRENT_USER])
@pytest.mark.parametrize("checked", ["$true", "$false"])
def test_the_powershell_way_checks_the_certificate_when_it_is_told_to(wrapper, checked):
    """Used where pypsrp is not installed. It skipped every check of the certificate, whatever the record said."""
    text = wrapper.format(username="'u'", host="'h'", port=5986, auth="'Default'", use_ssl="$true", check_certificate=checked)

    assert re.search(r"if \(-not " + re.escape(checked) + r"\) \{\s+\$params\.SessionOption = New-PSSessionOption -SkipCACheck", text)
    assert text.count("SkipCACheck") == 1
