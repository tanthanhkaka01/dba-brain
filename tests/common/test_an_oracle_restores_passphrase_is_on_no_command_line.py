"""An Oracle restore's scripts are read on stdin into a folder only their login can open, and are gone when the step ends.

The RMAN script of a restore holds the backup's passphrase. It went out as base64 on the command line - the argument of
the remote shell, and of `docker exec`, for as long as RMAN ran - into `/tmp/dbabrain_restore.rman`, made with the
login's umask and removed by nothing. Every login of the host could read it in either place, base64 is not encryption,
and that passphrase opens every backup of the entry. The keystore's password took the same way.
"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import shows
from dbabrain.common import hostcmd, restorekey_oracle
from dbabrain.common.restorestep import oracle, oracle_import, restore_step

SECRET = "Made-Up Pass/phrase+1"
REQUEST = {"db_type": "oracle", "backup_location": "/b", "oracle_sid": "LAB", "oracle_home": "/u01/home",
           "encryption_password": SECRET}
CASES = [("full", "duplicate", {}), ("full", "duplicate", {"stopat": "2026-09-25 07:13:40 +08:00"}), ("full", "restore", {}),
         ("diff", "restore", {}), ("log", "restore", {"with_recovery": True})]
HOSTS = [hostcmd.Host(runtime="docker", host="h", container="ora", sudo=True), hostcmd.Host(runtime="linux", host="h"),
         hostcmd.Host(runtime="k8s", host="h", pod="ora-0")]


def test_what_shows_a_secret_sees_it_plain_and_inside_base64():
    import base64

    for text in (SECRET, base64.b64encode(f"x{SECRET}".encode()).decode(), "echo " + base64.b64encode(
            f"SET DECRYPTION IDENTIFIED BY '{SECRET}';".encode("utf-16-le")).decode() + " | base64 -d"):
        assert shows(text, SECRET), text
    assert not shows("rman auxiliary / cmdfile=\"$work/step.rman\"", SECRET)


@pytest.mark.parametrize("level, mode, extra", CASES)
def test_no_command_line_of_a_restore_holds_the_passphrase(level, mode, extra):
    steps = oracle.build_steps(level, {**REQUEST, "mode": mode, **extra}, ["/b/a.bkp"])

    rman = [step["run"] for step in steps if "rman" in step["run"].command]
    assert len(rman) == 1 and f"SET DECRYPTION IDENTIFIED BY '{SECRET}';" in rman[0].stdin
    for step in steps:
        for host in HOSTS:
            assert not shows(hostcmd.wrap(host, step["run"].command), SECRET), step["name"]


@pytest.mark.parametrize("level, mode, extra", CASES)
def test_no_dry_run_answers_it(level, mode, extra):
    answer = restore_step(level, {**REQUEST, "mode": mode, "dry_run": True, "backup_path": "/b/a.bkp", **extra})

    assert not shows(json.dumps(answer), SECRET)
    assert "SET DECRYPTION IDENTIFIED BY: encryption_password, not shown" in "".join(answer["scripts"].values())


def test_a_run_hands_each_script_to_the_host_on_stdin(monkeypatch):
    sent = []
    monkeypatch.setattr(oracle, "run", lambda host, command, **kw: sent.append((command, kw["stdin"])) or {
        "exit_code": 3, "stdout": "RMAN-03002: failure of restore command\nORA-19913: unable to decrypt backup\n", "stderr": ""})
    monkeypatch.setattr(oracle, "_target_holds", lambda *a, **k: None)
    with pytest.raises(Exception, match="mount failed"):
        oracle.apply("full", {**REQUEST, "mode": "restore", "timeout_seconds": 600, "host": {"runtime": "linux"}}, ["/b/a.bkp"])
    with pytest.raises(Exception, match="ORA-19913") as failed:
        oracle.apply("log", {**REQUEST, "mode": "restore", "timeout_seconds": 600, "host": {"runtime": "linux"}}, ["/b/a.bkp"])

    assert [SECRET in stdin for _command, stdin in sent] == [False, True]
    assert not any(shows(command, SECRET) for command, _stdin in sent) and not shows(str(failed.value), SECRET)


def test_the_keystores_password_is_on_no_command_line_either(monkeypatch):
    sent = []
    monkeypatch.setattr(restorekey_oracle, "run", lambda host, command, timeout=0, stdin=None: sent.append(
        (command, stdin or "")) or {"exit_code": 0, "stdout": "", "stderr": ""})
    script = f'ADMINISTER KEY MANAGEMENT SET KEYSTORE OPEN IDENTIFIED BY "{SECRET}";'
    restorekey_oracle._sqlplus_run(HOSTS[0], "LAB", script, timeout=60)

    assert sent[0][1] == script and not shows(sent[0][0], SECRET)


def test_no_module_of_common_puts_a_script_on_a_command_line_as_base64():
    """`printf %s <base64> | base64 -d > file` is how the passphrase was written. The one decoder left reads its values
    off stdin (`remote_exec.ENV_READER`)."""
    package = Path(oracle.__file__).resolve().parents[1]
    found = {path.relative_to(package).as_posix() for path in package.rglob("*.py")
             for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
             if isinstance(node, ast.Constant) and isinstance(node.value, str) and "| base64 -d" in node.value}
    assert found == {"remote_exec.py"}


# --------------------------------------------------------------------------- #
# The commands as a shell runs them
# --------------------------------------------------------------------------- #
BASH = shutil.which("bash")
needs_bash = pytest.mark.skipif(BASH is None, reason="no bash on this machine")

#: Stands for rman, sqlplus and imp: says the file it was given, what is in it and who may open its folder.
FAKE = r'''#!/bin/bash
for a in "$@"; do case "$a" in cmdfile=*|parfile=*) f="${a#*=}";; @*) f="${a#@}";; log=*) log="${a#log=}";; esac; done
echo "FILE=$f"; echo "MODE=$(stat -c %a "$(dirname "$f")")"; echo "READ=$(cat "$f")"
[ -n "$log" ] && echo "the log" > "$log" && echo "LOGMODE=$(stat -c %a "$(dirname "$log")")"
[ "$FAKE_SIGNAL" = 1 ] && kill -TERM $PPID
exit "${FAKE_EXIT:-0}"
'''


def _shell(tmp_path, monkeypatch, step, **env):
    tools = tmp_path / "bin"
    tools.mkdir(exist_ok=True)
    for name in ("rman", "sqlplus", "imp"):
        (tools / name).write_bytes(FAKE.encode())
        (tools / name).chmod(0o755)
    return subprocess.run([BASH, "-c", step.command], input=step.stdin.encode(), capture_output=True, timeout=60,
                          env={**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}", **env})


@needs_bash
@pytest.mark.parametrize("tool", ["rman", "sqlplus"])
@pytest.mark.parametrize("env, ended", [({}, 0), ({"FAKE_EXIT": "3"}, 3), ({"FAKE_SIGNAL": "1"}, 143)],
                         ids=["done", "failed", "stopped by a signal"])
def test_the_script_is_a_file_nobody_else_can_open_and_is_gone_when_the_step_ends(tmp_path, monkeypatch, tool, env, ended):
    monkeypatch.setattr(oracle, "_WORK", (tmp_path / "dbabrain_restore").as_posix())
    script = f"SET DECRYPTION IDENTIFIED BY '{SECRET}';\nselect * from v$database;\nEXIT;\n"
    step = oracle._rman(script, auxiliary=False) if tool == "rman" else oracle._sqlplus(script)

    done = _shell(tmp_path, monkeypatch, step, **env)
    said = done.stdout.decode()

    assert done.returncode == ended, done.stderr
    if not (tool == "rman" and ended == 143):  # rman's words are printed after it, and a stopped step prints nothing more
        assert f"READ={script.rstrip()}" in said, "every character of the script reaches the tool, a $ too"
        assert re.search(r"FILE=\S*dbabrain_restore\.\w{10}/step\.\w+", said), "a name somebody could make first"
        if sys.platform != "win32":
            assert "MODE=700" in said
    assert [path.name for path in tmp_path.iterdir()] == ["bin"], "the script stayed on the host"


@needs_bash
def test_an_imports_log_is_in_a_folder_of_its_own_and_its_parameters_are_gone(tmp_path, monkeypatch):
    """The log is kept for a failed import, so it has a name nobody could have taken before: `/tmp/dbabrain_import.log`
    could be a link somebody else put there, and imp writes through it."""
    monkeypatch.setattr(oracle, "_WORK", (tmp_path / "dbabrain_restore").as_posix())
    monkeypatch.setattr(oracle_import, "_LOG", (tmp_path / "dbabrain_import").as_posix())
    plan = oracle_import.plan({"pdb": "P", "nls_lang": "AMERICAN_AMERICA.WE8ISO8859P1", "schemas": ["APP"],
                               "length_semantics": "BYTE", "default_tablespace": "USERS"}, ["/b/app.dmp"])

    done = _shell(tmp_path, monkeypatch, oracle_import.import_command(plan), FAKE_EXIT="5")
    logs, said = oracle_import.imp_output(done.stdout.decode())

    assert done.returncode == 5 and "file=/b/app.dmp" in said and "DBABRAIN_IMP_LOG" not in said
    left = [path.name for path in tmp_path.iterdir() if path.name != "bin"]
    assert left == [logs.rsplit("/", 1)[-1]] and re.fullmatch(r"dbabrain_import\.\w{10}", left[0])
    assert (tmp_path / left[0] / "imp.log").read_text() == "the log\n"
    if sys.platform != "win32":
        assert "LOGMODE=700" in said


@pytest.mark.parametrize("first", ["", "/", "/tmp", "/tmp/dbabrain_import.Xb12 /etc", "relative.Xb12Cd34Ef"])
def test_only_a_folder_mktemp_named_is_taken_for_the_logs(first):
    """That folder is removed whole once the import is done, and its name is read off the target's own output."""
    assert oracle_import.imp_output(f"DBABRAIN_IMP_LOG_IN={first}\nimp's words")[0] == ""
    assert oracle_import.imp_output("imp's words\nDBABRAIN_IMP_LOG_IN=/tmp/dbabrain_import.Xb12Cd34Ef")[0] == ""
