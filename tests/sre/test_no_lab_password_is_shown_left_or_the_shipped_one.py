"""A lab's passwords stand on no command line, its certificate's key is not left behind, and the shipped passwords build nothing.

The playbooks and the MySQL recovery script gave a password to a tool as an argument, in the text of a shell command or in a
task's ``environment:``. Ansible writes the last before the command, so all three stand in the node's process list for as long as the
step runs, and in quotes that a quote in the password ended. A tool reads its password on stdin; what takes it from its
environment alone is started by a shell that read it there.

The private key of the availability group's certificate stayed in a folder of ``/tmp`` on the machine Ansible runs on. And the
passwords in ``group_vars`` are in the public source of this project: a play that found one still there built a lab with it.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

import dbabrain.sre

AUTOMATION = Path(dbabrain.sre.__file__).parent / "automation"
PLAYBOOKS = sorted((AUTOMATION / "ansible" / "playbooks").glob("*.yml"))
RECOVERY = AUTOMATION / "bash" / "recover-mysql-cluster-after-outage.sh"
REFUSAL = "../tasks/refuse-shipped-passwords.yml"
_PASSWORD = re.compile(r"\b[a-z]+(?:_[a-z]+)*_password\b")


def _plays(path: Path) -> list[dict]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _tasks(tasks: list[dict]):
    for task in tasks:
        if "block" in task:
            yield from _tasks([*task["block"], *task.get("always", []), *task.get("rescue", [])])
        else:
            yield task


def _all_tasks(path: Path) -> list[dict]:
    return [task for play in _plays(path) for task in _tasks([*play.get("pre_tasks", []), *play["tasks"]])]


@pytest.mark.parametrize("playbook", PLAYBOOKS, ids=lambda path: path.stem)
def test_no_password_is_an_argument_or_in_the_environment_a_task_states(playbook):
    for task in _all_tasks(playbook):
        for module in ("ansible.builtin.shell", "ansible.builtin.command"):
            said = task.get(module, "")
            command = said if isinstance(said, str) else " ".join([str(said.get("cmd", "")), *map(str, said.get("argv", []))])
            assert not _PASSWORD.search(command), f"{task['name']}: its command shows one"
        assert not _PASSWORD.search(str(task.get("environment", ""))), f"{task['name']}: Ansible writes it before the command"


@pytest.mark.parametrize("playbook", PLAYBOOKS, ids=lambda path: path.stem)
def test_a_step_that_is_given_a_password_prints_nothing(playbook):
    for task in _all_tasks(playbook):
        said = task.get("ansible.builtin.shell", "")
        if isinstance(said, dict) and _PASSWORD.search(str(said.get("stdin", ""))):
            assert task.get("no_log") is True, task["name"]


@pytest.mark.parametrize("playbook", PLAYBOOKS, ids=lambda path: path.stem)
def test_every_password_a_playbook_uses_is_refused_while_it_is_the_shipped_one(playbook):
    text = playbook.read_text(encoding="utf-8")
    used = set(_PASSWORD.findall("\n".join(line for line in text.splitlines() if "{{" in line)))
    for template in set(re.findall(r"templates/([\w.-]+\.j2)", text)):
        used |= {name for said in re.findall(r"\{\{(.*?)\}\}", (AUTOMATION / "ansible/templates" / template).read_text(encoding="utf-8"))
                 for name in _PASSWORD.findall(said)}
    shipped = {name for path in (AUTOMATION / "ansible/group_vars").glob("*.yml") for name, value in _plays(path).items()
               if str(value).startswith("ChangeMe_")}

    first = _plays(playbook)[0]["pre_tasks"][0]

    assert first["ansible.builtin.include_tasks"] == REFUSAL and used & shipped
    assert set(first["vars"]["passwords"]) == used & shipped


def test_the_refusal_names_the_variable_and_never_its_value():
    [task] = _plays(AUTOMATION / "ansible/tasks/refuse-shipped-passwords.yml")

    asked = task["ansible.builtin.assert"]
    assert asked["that"] == "lookup('ansible.builtin.vars', item) is not match('ChangeMe_')" and task["loop"] == "{{ passwords }}"
    assert re.findall(r"\{\{.*?\}\}", asked["fail_msg"]) == ["{{ item }}"]


def test_the_certificates_private_key_is_removed_from_where_ansible_runs_whatever_happened():
    [playbook] = [path for path in PLAYBOOKS if path.stem == "sqlserver-ag"]
    [block] = [task for play in _plays(playbook) for task in play["tasks"] if "block" in task]
    made, fetched, copied = block["block"]
    [removed] = block["always"]

    assert made["ansible.builtin.tempfile"]["state"] == "directory" and made["delegate_to"] == "localhost"
    folder = "{{ " + made["register"] + ".path }}"
    assert fetched["ansible.builtin.fetch"]["dest"].startswith(folder) and copied["ansible.builtin.copy"]["src"].startswith(folder)
    assert removed["ansible.builtin.file"] == {"path": folder, "state": "absent"} and removed["delegate_to"] == "localhost"
    assert "/tmp/" not in "\n".join(str(task) for task in block["block"])


def test_a_refused_broker_login_is_a_failure():
    """``dgmgrl`` ends with 0 after ORA-01017, and the next step marks the broker as set up."""
    [playbook] = [path for path in PLAYBOOKS if path.stem == "oracle-dg-standby"]
    steps = [task for task in _all_tasks(playbook) if "dgmgrl" in str(task.get("ansible.builtin.shell", ""))]

    assert len(steps) == 2 and all("'ORA-01017' in" in str(step["failed_when"]) for step in steps)


BASH = shutil.which("bash") if os.name != "nt" else r"C:\Program Files\Git\bin\bash.exe"
PASSWORD = "Aa1'x \"w\" $HOME `id` \\ ;# %s"


@pytest.fixture()
def recovery(tmp_path):
    """The script, with an ``ssh`` that writes down what it was started with and does the command here, and a ``mysqlsh`` that
    writes down what it was handed."""
    if not BASH or not Path(BASH).exists():
        pytest.skip("no bash here")
    tools = tmp_path / "bin"
    tools.mkdir()
    seen = tmp_path.as_posix()
    (tools / "ssh").write_bytes(f"""#!/bin/bash
printf '%s\\n' "$*" >> '{seen}/lines'
while [[ "$1" == -o ]]; do shift 2; done
shift
case "$*" in "systemctl is-active mysql") echo active;; *) exec bash -c "$*";; esac
""".encode())
    (tools / "mysqlsh").write_bytes(f"""#!/bin/bash
printf '%s\\n' "$*" >> '{seen}/lines'
printf '%s' "$MYSQL_CLUSTER_ADMIN_PASSWORD" > '{seen}/password'
printf '%s|%s|%s|%s' "$MYSQL_CLUSTER_NAME" "$MYSQL_CLUSTER_ADMIN_USER" "$MYSQL_TARGET_HOST" "$MYSQL_RECOVERY_MODE" >> '{seen}/handed'
""".encode())
    for tool in tools.iterdir():
        tool.chmod(0o755)

    def run(yaml_password: str) -> subprocess.CompletedProcess:
        (tmp_path / "vars.yml").write_text("mysql_cluster_name: it's a lab\nmysql_cluster_admin_user: clusteradmin\n"
                                           f"mysql_cluster_admin_password: {yaml_password}\n", encoding="utf-8")
        env = {key: value for key, value in os.environ.items() if not key.startswith("MYSQL_")}
        return subprocess.run([BASH, "-c", f'PATH="$(cd "{tools.as_posix()}" && pwd):$PATH"; exec bash "{RECOVERY.as_posix()}"'], text=True,
                              env={**env, "MYSQL_VARS_PATH": (tmp_path / "vars.yml").as_posix()}, capture_output=True, timeout=120)
    run.seen = tmp_path
    return run


@pytest.mark.parametrize("written", ["'" + PASSWORD.replace("'", "''") + "'", '"' + PASSWORD.replace("\\", "\\\\").replace('"', '\\"') + '"'],
                         ids=["single quotes", "double quotes"])
def test_the_recovery_script_hands_the_password_over_whole_and_shows_it_nowhere(recovery, written):
    done = recovery(written)

    assert done.returncode == 0, done.stderr
    assert (recovery.seen / "password").read_text(encoding="utf-8") == PASSWORD
    assert "Aa1" not in (recovery.seen / "lines").read_text(encoding="utf-8") + done.stdout + done.stderr
    handed = (recovery.seen / "handed").read_text(encoding="utf-8")
    assert handed == "it's a lab|clusteradmin|192.168.18.11|dry-runit's a lab|clusteradmin|192.168.18.11|recover"


def test_the_recovery_script_refuses_the_shipped_password(recovery):
    done = recovery("ChangeMe_ClusterAdmin_123!")

    assert done.returncode == 1 and "still the one that ships" in done.stderr
    assert not (recovery.seen / "lines").exists(), "no node was asked anything"
