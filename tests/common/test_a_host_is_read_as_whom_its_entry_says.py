"""As whom a host's metrics are read is said in its entry, held to by the host, and never quietly something less.

The Linux collectors tried ``sudo -n`` and nothing else, so on a host whose ``sudo`` wants a password seven rows said *not read*:
the keys that open root, who failed to log on, the program behind a port. The operator, 2026-12-26: *let the collectors read as root;
add one field - as root, as administrator, or as the current account*.

The lines that reach a host are run here by a real shell, with a made-up ``sudo`` that asks, lets through or refuses, and counts
what it is offered: a wrong password tried again by every collector of a pass is how an account gets locked.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from dbabrain.common import metric_batch, remote_exec, run_as
from dbabrain.lib import cmd_access, earlier_defaults
from dbabrain.lib.data_sources import collection_targets

BASH = shutil.which("bash")
PASSWORD = "it's a $made-up one"
SUDO = r"""#!/bin/bash
printf '%s\n' "$*" >> "$FAKE/argv"
quiet=no
while :; do case "$1" in -n) quiet=yes; shift ;; -k|-S) shift ;; -p) shift 2 ;; *) break ;; esac; done
[ "$FAKE_SUDO" = free ] && { FAKE_ID=0 exec "$@"; }
[ "$quiet" = yes ] && { echo 'sudo: a password is required' >&2; exit 1; }
for try in 1 2 3; do
  IFS= read -r given || { echo 'sudo: no password was provided' >&2; exit 1; }
  printf 'x' >> "$FAKE/tries"
  [ "$given" = "$FAKE_PASSWORD" ] && { FAKE_ID=0 exec "$@"; }
done
echo 'sudo: 3 incorrect password attempts' >&2; exit 1
"""
WHO = """printf '{"who":"%s","value":"%s","left":"%s"}' "$(id -u)" "$OS_VALUE" "$(cat | wc -c | tr -d ' ')" """


class Host(remote_exec.SshSession):
    """An SSH session whose host is this machine's own shell, with the made-up ``sudo`` first on its path."""

    folder = None
    sudo = "asks"
    uid = "1000"

    def _connect(self):
        raise AssertionError("no connection is opened in a test")

    def _place_script(self, text, *, shell):
        path = self.folder / f"script_{len(list(self.folder.glob('script_*')))}.sh"
        path.write_bytes(text.encode())
        return path.name, path.as_posix()

    def sftp(self):
        return SimpleNamespace(remove=lambda name: None)

    def run(self, command, *, timeout_seconds=None, stdin=None, **_):
        env = {**os.environ, "FAKE": self.folder.as_posix(), "FAKE_SUDO": self.sudo, "FAKE_PASSWORD": PASSWORD, "FAKE_ID": self.uid,
               "PATH": str(self.folder / "bin") + os.pathsep + os.environ.get("PATH", "")}
        (self.folder / "commands").open("a", encoding="utf-8").write(command + "\n")
        done = subprocess.run([BASH, "-c", command], input=str(stdin or "").encode(), capture_output=True, env=env, timeout=60)
        return remote_exec.RemoteResult(method="ssh", host=self.access.host, command=command, exit_code=done.returncode,
                                        stdout=done.stdout.decode(), stderr=done.stderr.decode(), duration_seconds=0.1)


@pytest.fixture()
def host(tmp_path, monkeypatch):
    if BASH is None:
        pytest.skip("needs bash")
    (tmp_path / "bin").mkdir()
    for name, body in (("sudo", SUDO), ("id", "#!/bin/bash\necho \"${FAKE_ID}\"\n"), ("timeout", '#!/bin/bash\nshift 3; exec "$@"\n')):
        (tmp_path / "bin" / name).write_bytes(body.encode())
        (tmp_path / "bin" / name).chmod(0o755)
    monkeypatch.setattr(Host, "folder", tmp_path)
    monkeypatch.setattr(remote_exec, "open_session", lambda access, **kwargs: Host(remote_exec.RemoteAccess.from_json(access, **kwargs)))

    def read(*scripts, sudo="asks", uid="1000", run_as_="root", stored=PASSWORD, auth_type="password"):
        monkeypatch.setattr(Host, "sudo", sudo)
        monkeypatch.setattr(Host, "uid", uid)
        access = {"method": "ssh", "host": "192.0.2.10", "auth_type": auth_type, "platform": "linux", **({"run_as": run_as_} if run_as_ else {})}
        credential = {"username": "dev", "password_ref": "DEV"}
        items = [{"id": str(n), "kind": "script", "script": script, "shell": "bash", "access": access, "credential": credential,
                  "env": {"OS_VALUE": "a'b $x"}, "timeout_seconds": 20} for n, script in enumerate(scripts)]
        return metric_batch.run({"target": {"target_id": "t"}, "secrets": {"DEV": stored} if stored else {}, "items": items})["items"]

    read.tries = lambda: len((tmp_path / "tries").read_text()) if (tmp_path / "tries").exists() else 0
    read.commands = lambda: (tmp_path / "commands").read_text(encoding="utf-8") + ((tmp_path / "argv").read_text() if (tmp_path / "argv").exists() else "")
    return read


def test_a_script_runs_as_root_with_its_environment_and_the_password_in_no_command_line(host):
    [answer] = host(WHO)
    assert json.loads(answer["stdout"]) == {"who": "0", "value": "a'b $x", "left": "0"}, "nothing of stdin is left for the script"
    assert "made-up" not in host.commands() and host.tries() == 2, "once to ask, once for the script"


def test_a_login_that_signs_in_by_key_is_root_by_its_stored_password(host):
    [answer] = host(WHO, auth_type="key")
    assert json.loads(answer["stdout"])["who"] == "0"


def test_a_sudo_that_asks_nothing_is_offered_no_password(host):
    [answer] = host(WHO, sudo="free")
    assert json.loads(answer["stdout"]) == {"who": "0", "value": "a'b $x", "left": "0"} and host.tries() == 0


def test_a_login_that_is_root_already_needs_no_sudo(host):
    [answer] = host(WHO, uid="0")
    assert json.loads(answer["stdout"])["who"] == "0" and "bash" not in "".join(line for line in host.commands().splitlines() if line.startswith("sudo"))
    assert host.tries() == 0


def test_a_refusal_fails_every_script_of_the_batch_after_one_try_and_reads_nothing_as_the_login(host):
    answers = host(WHO, WHO, WHO, stored="another one")
    assert host.tries() == 1, "a wrong password a collector is how an account gets locked"
    for answer in answers:
        error = answer["error"]
        assert (error["failure_phase"], error["kind"]) == ("connect", "remote") and "stdout" not in answer
        assert "run_as is root" in error["message"] and "does not let dev be it" in error["message"] and "Nothing was read" in error["message"]
        assert "another one" not in json.dumps(answer)


def test_a_login_with_no_stored_password_says_so(host):
    [answer] = host(WHO, stored="", auth_type="key")
    assert "no password is stored for this login" in answer["error"]["message"] and host.tries() == 0


def test_an_entry_that_says_login_or_nothing_is_read_as_before(host, monkeypatch):
    ran = []
    monkeypatch.setattr(remote_exec, "run_script", lambda *a, **k: ran.append(k) or remote_exec.RemoteResult(
        method="ssh", host="h", command="", exit_code=0, stdout="[]", stderr="", duration_seconds=0))
    monkeypatch.setattr(run_as, "ask", lambda *a, **k: pytest.fail("nobody is asked"))
    for said in ("login", ""):
        assert host(WHO, run_as_=said)[0]["stdout"] == "[]"
    assert len(ran) == 2


@pytest.mark.parametrize("said, whom", [("itself", True), ("no", False)])
def test_a_windows_login_is_held_to_being_an_administrator(monkeypatch, said, whom):
    asked = []

    class Windows:
        access = SimpleNamespace(method="winrm", username="CORP\\svc", host="192.0.2.20")
        def __enter__(self): return self
        def __exit__(self, *_): return None
        def run_script(self, script, **_):
            asked.append(script)
            return SimpleNamespace(stdout=f"dbabrain-run-as:{said}\r\n", stderr="", exit_code=0)

    monkeypatch.setattr(remote_exec, "open_session", lambda *a, **k: Windows())
    monkeypatch.setattr(remote_exec, "run_script", lambda *a, **k: remote_exec.RemoteResult(
        method="winrm", host="h", command="", exit_code=0, stdout="[]", stderr="", duration_seconds=0))
    item = {"id": "1", "kind": "script", "script": "x", "shell": "powershell", "credential": {"username": "CORP\\svc"},
            "access": {"method": "winrm", "host": "192.0.2.20", "run_as": "administrator"}}
    answers = metric_batch.run({"target": {}, "secrets": {}, "items": [item, item]})["items"]
    assert len(asked) == 1 and "WindowsBuiltInRole" in asked[0]
    assert [("stdout" in answer, "is no administrator there" in str(answer.get("error"))) for answer in answers] == [(whom, not whom)] * 2


# -- what may be said ------------------------------------------------------------------------------------------------------ #
@pytest.mark.parametrize("block, platform, said", [
    ({"method": "ssh", "run_as": "root"}, "linux", ""), ({"method": "ssh"}, "linux", ""), ({}, "", ""),
    ({"method": "winrm", "run_as": "administrator"}, "windows", ""), ({"method": "wmi", "run_as": "administrator"}, "windows", ""),
    ({"method": "winrm", "run_as": "root"}, "windows", "administrator is Windows' word"),
    ({"method": "ssh", "run_as": "administrator"}, "linux", "root is Linux' word"),
    ({"method": "local", "run_as": "root"}, "linux", "over ssh"),
    ({"method": "ssh", "run_as": "Root"}, "linux", "must be one of: login, root, administrator"),
])
def test_a_word_that_cannot_be_on_that_host_is_refused_by_name(block, platform, said):
    refused = cmd_access.run_as_refusal(block, platform=platform)
    assert said in refused and bool(refused) == bool(said)


def test_a_wrong_word_costs_its_own_host_alone_and_no_backup(tmp_path):
    def host_(name, run_as_):
        return {"server_id": name, "ip": "192.0.2.10", "db_type": "host", "platform": "linux", "environment": "lab", "site": "ACME", "active": True, "metrics": {"enabled": True},
                "cmd_access": {"enabled": True, "method": "ssh", "auth_type": "key", "run_as": run_as_}}

    (tmp_path / "db_instances.json").write_text(json.dumps({"db_instances": [host_("ACME-A", "administrator"), host_("ACME-B", "root")]}), "utf-8")
    (tmp_path / "users.json").write_text(json.dumps({"remote_credentials": [], "db_credentials": []}), "utf-8")
    targets = {target.server_id: target.cmd_access for target in collection_targets.load_metric_targets(data_dir=tmp_path)}
    assert "root is Linux' word" in targets["ACME-A"]["error"] and targets["ACME-B"]["run_as"] == "root"
    # What a backup reads the same block with knows nothing of the field.
    assert cmd_access.resolve_cmd_access(host_("ACME-A", "administrator"), platform="linux", host="192.0.2.10")["method"] == "ssh"


def test_an_upgrade_says_login_where_nothing_was_said_and_leaves_what_was():
    document = {"db_instances": [{"server_id": "A", "cmd_access": {"method": "ssh"}}, {"server_id": "B", "cmd_access": {"method": "ssh", "run_as": "root"}},
                                 {"server_id": "C", "cmd_access": {"method": "local"}}, {"server_id": "D"}]}
    assert [change["where"] for change in earlier_defaults.state_run_as(document)] == ["db_instances[A].cmd_access"]
    assert [item.get("cmd_access", {}).get("run_as") for item in document["db_instances"]] == ["login", "root", None, None]
    assert earlier_defaults.state_run_as(document) == []
