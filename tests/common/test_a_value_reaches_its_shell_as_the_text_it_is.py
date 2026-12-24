"""A variable handed to a script is text to the shell that runs it, and a file with a password is private before it holds one.

`shell_prelude` writes a backup job's `env` - its passwords with it - into a script's text for PowerShell and cmd. The
PowerShell form doubled the plain quote alone, and PowerShell ends a string at four typographic ones too: a password that
held one broke the backup and had its middle run. The cmd form quoted nothing, so `&` ended the value and began a command,
and the space before the next `&&` became a part of it.

The same for a batch `run-sqlcmd` hands to `sqlcmd` on a Windows host: Windows PowerShell starts a program with the double
quotes of an argument bare, so a quoted name lost them, and what followed one became options of `sqlcmd`'s.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

import pytest

from dbabrain.common import remote_exec as rx
from dbabrain.common.docker_db import provisioner

VALUES = ["a\u2019; Write-Output RAN; \u2018b", "it's", "a\u201ab\u201bc", "x & echo RAN", "a|b<c>d^e", "$(Write-Output RAN)", " spaces "]
POWERSHELL = shutil.which("powershell.exe") if sys.platform == "win32" else None


@pytest.mark.skipif(POWERSHELL is None, reason="Windows PowerShell only")
def test_powershell_reads_back_each_value_and_runs_none(tmp_path):
    env = {f"DBB_T{number}": value for number, value in enumerate(VALUES)}
    body = "[Console]::OutputEncoding = [Text.Encoding]::UTF8\n" + "\n".join(f"'<' + $env:{name} + '>'" for name in env)
    script = tmp_path / "s.ps1"
    script.write_bytes(rx.script_file_bytes(rx.shell_prelude(env, shell="powershell") + body, shell="powershell"))
    done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                          capture_output=True, timeout=120)

    assert done.stdout.decode("utf-8").splitlines() == [f"<{value}>" for value in VALUES], done.stderr


@pytest.mark.skipif(sys.platform != "win32", reason="cmd.exe only")
@pytest.mark.parametrize("value", ["plain", "x & echo RAN", "a|b<c>d^e", " spaces ", "it's"])
def test_cmd_reads_back_the_value_and_runs_nothing_of_it(value):
    command = rx._script_to_command(rx.shell_prelude({"DBB_T": value}, shell="cmd") + "set DBB_T", shell="cmd")[0]
    done = subprocess.run(command, capture_output=True, timeout=60)

    assert done.stdout.decode().rstrip("\r\n") == f"DBB_T={value}", command


@pytest.mark.parametrize("value", ['a"b', "50%PATH%", "a\nb", "a\rb"])
def test_a_value_cmd_cannot_carry_is_refused_by_its_name_and_not_shown(value):
    with pytest.raises(rx.RemoteExecError, match="the value of BACKUP_PASSWORD holds") as refused:
        rx.shell_prelude({"BACKUP_PASSWORD": value}, shell="cmd")
    assert value not in str(refused.value)


@pytest.mark.parametrize("shell", ["powershell", "cmd", "bash"])
@pytest.mark.parametrize("name", ["X = 1; Write-Output RAN; $env:Y", "A B", "1A", "A=B", "A\nB", "", "A-B", "AÉ"])
def test_a_name_that_is_no_variables_is_refused_whatever_the_shell(shell, name):
    """The name goes into the script as it is, in front of the value: this one was a line of PowerShell."""
    with pytest.raises(rx.RemoteExecError, match="is not a variable name"):
        rx.shell_prelude({name: "1"}, shell=shell)


#: Stands for sqlcmd: says each argument it was started with, and what is in the file it was given.
FAKE_CS = r'''
using System; using System.IO; public static class Fake { public static int Main(string[] a) {
  Console.OutputEncoding = new System.Text.UTF8Encoding(false); string file = null;
  for (int i = 0; i < a.Length; i++) { if (i > 0 && a[i - 1] == "-i") file = a[i]; else Console.WriteLine("ARG " + a[i]); }
  Console.WriteLine("FILE " + file); if (file != null) Console.Write("BATCH[" + File.ReadAllText(file) + "]\n");
  return Array.IndexOf(a, "broken") >= 0 ? 3 : 0; } }
'''


@pytest.mark.skipif(POWERSHELL is None, reason="Windows PowerShell only")
@pytest.mark.parametrize("instance, ended", [("srv", 0), ("broken", 3)])
@pytest.mark.parametrize("sql", ['SELECT 1 AS "one", 2 AS "a b" -o C:\\x.txt', "SELECT 'C:\\dir\\' --\\", 'x \\"y"\nGO\nSELECT N\'K\u1ebf\''])
def test_a_batch_reaches_sqlcmd_on_a_windows_host_as_it_is_and_is_no_argument_of_it(tmp_path, fake_sqlcmd, sql, instance, ended):
    from dbabrain.common import sqlcmd_run

    text = sqlcmd_run.winrm_script({"sqlcmd_path": str(fake_sqlcmd), "instance": instance, "sql": sql, "username": "u",
                                    "password": "made up"})
    script = tmp_path / "s.ps1"
    script.write_bytes(rx.script_file_bytes(text, shell="powershell"))
    out = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)], capture_output=True,
                         timeout=120).stdout.decode("utf-8").replace("\r\n", "\n")
    code, said = sqlcmd_run._with_exit_code(out)

    assert code == ended and f"BATCH[{sql}]" in said
    arguments = [line[4:] for line in said.splitlines() if line.startswith("ARG ")]
    assert arguments == ["-S", instance, "-C", "-U", "u", "-l", "30", "-t", "0", "-b", "-i"], "a part of the batch is an option"
    [file] = [line[5:] for line in said.splitlines() if line.startswith("FILE ")]
    assert file and not os.path.exists(file), "the batch stayed on the host"


@pytest.fixture(scope="module")
def fake_sqlcmd(tmp_path_factory):
    folder = tmp_path_factory.mktemp("exe")
    (folder / "fake.cs").write_text(FAKE_CS, encoding="utf-8")
    subprocess.run([POWERSHELL, "-NoProfile", "-Command", f"Add-Type -OutputType ConsoleApplication -OutputAssembly "
                    f"'{folder}\\sqlcmd.exe' -TypeDefinition (Get-Content -Raw '{folder}\\fake.cs')"], check=True, timeout=120)
    return folder / "sqlcmd.exe"


def test_a_file_over_ssh_has_its_mode_before_its_first_byte(monkeypatch):
    did: list[str] = []

    class Handle:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            did.append("closed")

        def write(self, data):
            did.append(f"wrote {len(data)}")

    class Sftp:
        def open(self, path, mode):
            did.append("opened")
            return Handle()

        def chmod(self, path, mode):
            did.append(f"mode {mode:o}")

    session = rx.SshSession(rx.RemoteAccess.from_json(
        {"method": "ssh", "host": "192.0.2.10", "username": "u", "auth_type": "password", "password": "p"}))
    monkeypatch.setattr(session, "sftp", lambda: Sftp())
    monkeypatch.setattr(session, "mkdirs", lambda _path: None)
    session.write_text("/opt/lab/.env", "PW=x", mode=0o600)
    session.write_text("/opt/lab/compose.yml", "a", mode=None)

    assert did == ["opened", "mode 600", "wrote 4", "closed", "opened", "wrote 1", "closed"]


def test_so_has_a_file_here_also_one_that_was_there(tmp_path, monkeypatch):
    did: list[str] = []
    real = {"chmod": os.chmod, "fdopen": os.fdopen}

    def fdopen(descriptor, *args, **kwargs):
        handle = real["fdopen"](descriptor, *args, **kwargs)
        write = handle.write
        handle_write = lambda text: (did.append("wrote"), write(text))[1]  # noqa: E731
        return type("H", (), {"__enter__": lambda s: s, "__exit__": lambda s, *e: handle.close(),
                              "write": staticmethod(handle_write)})()

    monkeypatch.setattr(provisioner.os, "fdopen", fdopen)
    monkeypatch.setattr(provisioner.os, "chmod", lambda path, mode: (did.append(f"mode {mode:o}"), real["chmod"](path, mode)))
    env = tmp_path / "lab" / ".env"
    for text in ("PW=first and longer", "PW=second"):
        provisioner.LocalFs().write_text(str(env), text, mode=0o600)
        assert env.read_text(encoding="utf-8") == text
    assert did == ["mode 600", "wrote"] * 2
    if sys.platform != "win32":
        assert env.stat().st_mode & 0o777 == 0o600


def test_a_mode_that_cannot_be_set_is_an_error_and_nothing_is_written(tmp_path, monkeypatch):
    def refused(*_a):
        raise PermissionError("not this file system's")

    monkeypatch.setattr(provisioner.os, "chmod", refused)
    with pytest.raises(PermissionError):
        provisioner.LocalFs().write_text(str(tmp_path / ".env"), "PW=x", mode=0o600)
    assert (tmp_path / ".env").read_text(encoding="utf-8") == ""
