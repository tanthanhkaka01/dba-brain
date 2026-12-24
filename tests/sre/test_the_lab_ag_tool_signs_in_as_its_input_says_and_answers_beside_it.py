"""The Always On lab tool signs in on the nodes as its input says, and writes its answer beside that input.

Its input names the login of the nodes (``ssh.sudo_user``). The key went onto them for that user, and the inventory it
then wrote for Ansible said ``tuser`` whatever the input was: on any lab but the one it was written on, the playbook had
no way in. And its answer's name was made by replacing ``_install_`` in the input's - with the shipped example, or any
input named otherwise, nothing was replaced and the answer was written over the input.

Two passwords go with it. The sudo one stood between two quotes on a command of the bastion, so one with a quote in it ended
there and its rest was run. The SA one of the last step was fixed in the code, whatever the playbook had installed the lab with.
"""

from __future__ import annotations

import importlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from dbabrain.lib import errors

tool = importlib.import_module("dbabrain.sre.data_folder.deploy_sqlserver_ag")
EXAMPLE = Path(tool._DEFAULT_INSTALL_JSON)


@pytest.fixture
def written(tmp_path, monkeypatch):
    """The two files of the tree the tool rewrites, as copies of its own."""
    for name in ("HOSTS_YML", "GROUP_VARS"):
        copy = tmp_path / getattr(tool, name).name
        copy.write_text(getattr(tool, name).read_text(encoding="utf-8"), encoding="utf-8")
        monkeypatch.setattr(tool, name, copy)
    return tool


def test_the_inventory_names_the_user_the_input_states(written):
    install = json.loads(EXAMPLE.read_text(encoding="utf-8"))

    tool.preflight_update_configs(install)

    hosts = written.HOSTS_YML.read_text(encoding="utf-8")
    assert 'ansible_user: "labuser"' in hosts and "tuser" not in hosts


def test_an_input_with_no_user_is_refused_and_nothing_is_rewritten(written):
    install = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    install["ssh"].pop("sudo_user")
    before = written.HOSTS_YML.read_text(encoding="utf-8")

    with pytest.raises(errors.NotConfigured, match="ssh.sudo_user"):
        tool.preflight_update_configs(install)
    assert written.HOSTS_YML.read_text(encoding="utf-8") == before


@pytest.mark.parametrize("name, answer", [
    ("20261223_install_sql_server.json", "20261223_result_install_sql_server.json"),
    (EXAMPLE.name, f"result_{EXAMPLE.name}"),
    ("my_lab.json", "result_my_lab.json"),
])
def test_the_answer_never_takes_the_inputs_own_name(tmp_path, name, answer):
    assert tool.result_path(tmp_path / name) == tmp_path / answer


BASH = shutil.which("bash")
#: A password is any text: this one ends a quote, starts a command and expands a variable where it is not text.
PASSWORD = """a'b"c; touch PWNED #$HOME `id`"""
needs_bash = pytest.mark.skipif(BASH is None, reason="no bash on this machine")


def _run(command: str, where: Path, **tools: str) -> subprocess.CompletedProcess:
    """``command`` as the bastion's shell runs it, each of ``tools`` a made-up program found first."""
    for name, body in tools.items():
        program = where / name
        program.write_bytes(f"#!/bin/bash\n{body}\n".encode())
        program.chmod(0o755)
    return subprocess.run([BASH, "-c", command], cwd=where, capture_output=True, text=True, timeout=60,
                          env={**os.environ, "PATH": f"{where}{os.pathsep}{os.environ['PATH']}"})


@needs_bash
def test_the_sudo_password_reaches_sudo_as_the_text_it_is(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(tool, "remote", lambda host, command, *, timeout: (sent.append(command), (0, "", ""))[1])
    monkeypatch.setattr(tool, "bastion_ip", lambda: "192.0.2.3")
    monkeypatch.setattr(tool, "ssh_key", lambda: tmp_path / "id")
    monkeypatch.setattr(tool, "sudo_password", lambda install: PASSWORD)
    monkeypatch.setattr(tool, "_SRE_ROOT", tmp_path / "nothing")
    from dbabrain.transport import common_cli

    monkeypatch.setattr(common_cli, "run_allowing_failure", lambda *a, **k: (True, {}, ""))
    assert tool.step_repo_sync({"ssh": {"sudo_user": "lab user"}}).ok

    # sudo writes down what it was given: the password on its input, the script as its last argument.
    _run(sent[0], tmp_path, sudo='head -n 1 > password; printf %s "${@: -1}" > script', find="true")

    assert (tmp_path / "password").read_text(encoding="utf-8") == PASSWORD + "\n"
    assert not (tmp_path / "PWNED").exists()
    script = (tmp_path / "script").read_text(encoding="utf-8")
    assert script.endswith("chown -R 'lab user':'lab user' /opt/db-sre")
    assert subprocess.run([BASH, "-n", "-c", script], capture_output=True).returncode == 0


@needs_bash
def test_the_last_step_signs_in_with_the_password_the_playbook_installed(written, tmp_path, monkeypatch):
    text = written.GROUP_VARS.read_text(encoding="utf-8")
    shipped = next(line for line in text.splitlines() if line.startswith("mssql_sa_password:"))
    written.GROUP_VARS.write_text(text.replace(shipped, f"mssql_sa_password: {json.dumps(PASSWORD)}"), encoding="utf-8")
    sent = []
    monkeypatch.setattr(tool, "remote", lambda host, command, *, timeout: (sent.append(command), (0, "", ""))[1])

    assert tool.step_verify({"availability_group": {"primary_node": "192.0.2.31"}}).ok

    command = sent[0].replace("/opt/mssql-tools18/bin/sqlcmd", "made-up-sqlcmd")
    _run(command, tmp_path, **{"made-up-sqlcmd": 'printf %s "$SQLCMDPASSWORD" > password; printf %s "${@: -1}" > query'})
    assert (tmp_path / "password").read_text(encoding="utf-8") == PASSWORD and not (tmp_path / "PWNED").exists()
    assert (tmp_path / "query").read_text(encoding="utf-8").startswith("SELECT ag.name")


def test_a_lab_whose_sa_password_is_not_stated_is_not_verified_with_another(written, monkeypatch):
    text = written.GROUP_VARS.read_text(encoding="utf-8")
    written.GROUP_VARS.write_text("\n".join(line for line in text.splitlines() if not line.startswith("mssql_sa_password:")),
                                  encoding="utf-8")
    monkeypatch.setattr(tool, "remote", lambda *a, **k: pytest.fail("signed in with a password nobody stated"))

    with pytest.raises(errors.NotConfigured, match="mssql_sa_password"):
        tool.step_verify({"availability_group": {"primary_node": "192.0.2.31"}})


def test_the_playbook_hands_the_sa_password_to_its_shell_as_text():
    """Between two double quotes the shell still reads it: tried with Ansible, a password's `"; command` was run. It is read
    from stdin, where nothing of it is anything but text."""
    playbook = (Path(tool._SRE_ROOT) / "automation/ansible/playbooks/sqlserver-ag.yml").read_text(encoding="utf-8")

    step = playbook[playbook.index("- name: Run initial mssql-conf setup"):].split("- name: Write SA setup marker")[0]
    assert "IFS= read -r MSSQL_SA_PASSWORD; export MSSQL_SA_PASSWORD;" in step and 'stdin: "{{ mssql_sa_password }}"' in step
