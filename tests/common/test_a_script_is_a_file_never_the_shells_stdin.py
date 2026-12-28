"""A script is a file on the machine that runs it - never the shell's stdin.

Until 0.25.0 a bash script went to the remote shell as its **stdin** (``bash -s``). Any command in
it that read stdin read the rest of the script instead: ``docker compose exec`` does (``-i`` is its
default), so does ``cat`` or ``read``. The run then ended early with exit 0, no error, and the tail
never ran. On 2026-09-28 a rehearsal on a lab host lost the end of three scripts that way before
anyone saw why (1.65). A PowerShell script went as ``-EncodedCommand``, which runs out of command
line past ~8 KB of script.

So every script is written to a file first - private to the login, created where no other run can
hold it - run with stdin closed, and removed. One way, in ``remote_exec``, for every caller.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

import pytest

from conftest import shows
from dbabrain.common import remote_exec as rx
from tests.common.test_common_remote_exec import FakeChannel


def _local():
    return rx.open_session({"method": "local"})


def _runs(answer):
    """A ``Popen`` that starts nothing: ``answer(argv, input)`` is what the command would print."""
    class Started:
        returncode = 0

        def __init__(self, argv, **_kwargs):
            self.argv = argv

        def communicate(self, input=None, timeout=None):   # noqa: A002 - its name in subprocess
            return answer(self.argv, input), ""

    return Started


def test_a_local_script_runs_from_a_private_file_with_an_empty_stdin(monkeypatch):
    seen: dict = {}

    def answer(argv, given):
        path = argv[-1]
        seen["argv"], seen["input"] = argv, given
        with open(path, "rb") as file:
            seen["bytes"] = file.read()
        seen["mode"] = os.stat(path).st_mode & 0o777
        return "ok\n"

    monkeypatch.setattr(rx.subprocess, "Popen", _runs(answer))

    with _local() as session:
        result = session.run_script("echo ok", shell="bash", env={"PASSPHRASE": "s3cret"})

    assert seen["argv"][0] == "bash" and seen["argv"][1].endswith(".sh")
    assert os.path.basename(seen["argv"][1]).startswith(rx.SCRIPT_FILE_PREFIX)
    # The value is on the run's stdin, base64, never in the file: the file names it only (2.0.0).
    assert seen["input"] == "PASSPHRASE=czNjcmV0\n\n", "the env block, then nothing - never this process's own"
    assert seen["bytes"] == (rx.ENV_READER + "echo ok").encode("utf-8")
    assert b"s3cret" not in seen["bytes"] and b"czNjcmV0" not in seen["bytes"]
    if os.name == "posix":
        assert seen["mode"] == 0o600, "a PowerShell prelude can still hold a value"
    assert not os.path.exists(seen["argv"][1]), "removed after the run"
    assert result.stdout == "ok\n"


def test_a_local_powershell_script_is_a_file_with_a_bom(monkeypatch):
    seen: dict = {}

    def answer(argv, _given):
        with open(argv[-1], "rb") as file:
            seen["bytes"] = file.read()
        seen["argv"] = argv
        return ""

    monkeypatch.setattr(rx.subprocess, "Popen", _runs(answer))

    with _local() as session:
        session.run_script("Get-Date", shell="powershell")

    assert seen["argv"][-2] == "-File" and seen["argv"][-1].endswith(".ps1")
    assert seen["bytes"] == b"\xef\xbb\xbfGet-Date"


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"),
                    reason="needs a POSIX bash - ci's Linux runners have one")
def test_a_command_that_reads_stdin_no_longer_swallows_the_rest_of_the_script():
    """The failure itself, on a real shell: ``cat`` read the script's remaining lines."""
    with _local() as session:
        result = session.run_script("cat\necho after", shell="bash")

    assert result.exit_code == 0
    assert result.stdout == "after\n"


def test_an_ssh_script_is_removed_even_when_the_run_fails(monkeypatch):
    removed: list[str] = []

    class _Handle:
        def write(self, data):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return None

    class _Sftp:
        def open(self, name, mode):
            return _Handle()

        def chmod(self, name, mode):
            pass

        def normalize(self, name):
            return "/home/u/" + name

        def remove(self, name):
            removed.append(name)

    session = rx.SshSession(rx.RemoteAccess.from_json(
        {"method": "ssh", "host": "192.0.2.10", "username": "u", "auth_type": "password", "password": "p"}))
    monkeypatch.setattr(session, "sftp", lambda: _Sftp())

    def dropped(*_args, **_kwargs):
        raise rx.RemoteExecError("SSH command execution error: connection dropped", method="ssh")

    monkeypatch.setattr(session, "run", dropped)

    with pytest.raises(rx.RemoteExecError):
        session.run_script("echo hi", shell="bash")

    assert len(removed) == 1 and removed[0].startswith(rx.SCRIPT_FILE_PREFIX)


def test_a_cmd_script_is_still_one_command_line():
    """cmd.exe has no script-from-stdin mode and needs no file: its lines are joined."""
    command, stdin = rx._script_to_command("echo a\n\necho b", shell=rx.SHELL_CMD)

    assert command == "cmd.exe /c echo a && echo b" and stdin is None


# --------------------------------------------------------------------------- #
# A secret goes on the script's stdin, never into the file (2.0.0, item 1.501)
# --------------------------------------------------------------------------- #
# The file is on the host's disk while the script runs: 0600 and removed after, but in the disk's
# blocks once deleted, and left behind by a session that drops. The worker's passphrase was written
# into it by every `worker-run`, `worker-status`, `unlock-worker` and `deploy-code` (plan
# 20261202, E7). A caller with a secret now hands it as the script's stdin, which the SSH channel
# carries to the script and nothing writes down.

class _RecordingSftp:
    def __init__(self) -> None:
        self.written = b""

    def open(self, name, mode):
        sftp = self

        class _Handle:
            def write(self, data):
                sftp.written += data

            def __enter__(self):
                return self

            def __exit__(self, *exc_info):
                return None

        return _Handle()

    def chmod(self, name, mode):
        pass

    def normalize(self, name):
        return "/home/u/" + name

    def remove(self, name):
        pass


def _ssh_session(monkeypatch):
    session = rx.SshSession(rx.RemoteAccess.from_json(
        {"method": "ssh", "host": "192.0.2.10", "username": "u", "auth_type": "password", "password": "p"}))
    sftp = _RecordingSftp()
    monkeypatch.setattr(session, "sftp", lambda: sftp)
    ran: dict = {}

    def run(command, **kwargs):
        ran["command"], ran["stdin"] = command, kwargs.get("stdin")
        return rx.RemoteResult(command=command, exit_code=0, stdout="", stderr="", duration_seconds=0.0,
                               method="ssh", host="192.0.2.10")

    monkeypatch.setattr(session, "run", run)
    return session, sftp, ran


def test_a_secret_handed_as_stdin_reaches_the_channel_and_never_the_placed_file(monkeypatch):
    session, sftp, ran = _ssh_session(monkeypatch)

    session.run_script("IFS= read -r k\necho done", shell="bash", stdin="czNjcmV0\n")

    assert not shows(sftp.written, "s3cret") and sftp.written == b"IFS= read -r k\necho done"
    assert not shows(ran["command"], "s3cret")
    assert ran["stdin"] == "czNjcmV0\n"
    assert "< /dev/null" not in ran["command"], "the script's stdin is the channel, which carries the secret"


def test_a_script_given_no_stdin_still_runs_with_it_closed(monkeypatch):
    session, _sftp, ran = _ssh_session(monkeypatch)

    session.run_script("echo hi", shell="bash")

    assert ran["command"].endswith("< /dev/null") and ran["stdin"] is None


def test_an_ssh_script_names_its_env_and_carries_the_values_on_stdin(monkeypatch):
    session, sftp, ran = _ssh_session(monkeypatch)

    session.run_script("run-backup", shell="bash", env={"MSSQL_PASSWORD": "pa$$ 'w'"}, stdin="tail\n")

    assert not shows(sftp.written, "pa$$ 'w'") and b"MSSQL_PASSWORD" not in sftp.written
    assert not shows(ran["command"], "pa$$ 'w'")
    assert ran["stdin"] == "MSSQL_PASSWORD=cGEkJCAndyc=\n\ntail\n", "the env block first, then the caller's"


def test_a_single_ssh_command_keeps_its_env_values_off_the_remote_argv(monkeypatch):
    """A command line over SSH is the remote shell's argv: ``ps`` on that host shows it."""
    session = rx.SshSession(rx.RemoteAccess.from_json(
        {"method": "ssh", "host": "192.0.2.10", "username": "u", "auth_type": "password", "password": "p",
         "shell": "bash"}))
    sent: dict = {}

    class _File:
        def __init__(self, channel):
            self.channel = channel

        def write(self, data):
            sent["stdin"] = sent.get("stdin", b"") + data

    class _Client:
        def exec_command(self, text, **_kwargs):
            sent["command"] = text
            channel = FakeChannel()
            return _File(channel), _File(channel), _File(channel)

    monkeypatch.setattr(session, "_connect", lambda: _Client())
    session.run("sqlcmd -Q 'select 1'", env={"SQLCMDPASSWORD": "s3cret"})

    assert not shows(sent["command"], "s3cret")
    assert sent["stdin"] == b"SQLCMDPASSWORD=czNjcmV0\n\n"


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash") or not shutil.which("base64"),
                    reason="needs a POSIX bash and base64 - ci's Linux runners have them")
def test_the_env_reader_gives_the_script_each_value_byte_for_byte():
    value = "a 'quoted' $value\nwith a newline and a trailing one\n"
    with _local() as session:
        result = session.run_script('printf "[%s]" "$SECRET"; [ -z "${__dbabrain_env:-}" ] && echo clean',
                                    shell="bash", env={"SECRET": value})

    assert result.stdout == f"[{value}]clean\n"


def test_a_name_a_shell_cannot_export_is_refused():
    with pytest.raises(rx.RemoteExecError, match="not a variable name"):
        rx.env_on_stdin({"BAD NAME": "x"}, shell="bash")


def test_winrm_refuses_a_stdin_rather_than_dropping_it_or_writing_it_into_the_script():
    session = rx.WinrmSession(rx.RemoteAccess.from_json(
        {"method": "winrm", "host": "192.0.2.11", "username": "u", "auth_type": "password", "password": "p"}))

    with pytest.raises(rx.RemoteExecError, match="not over WinRM"):
        session.run_script("Get-Date", stdin="s3cret")
