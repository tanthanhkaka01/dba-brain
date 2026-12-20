"""The SMB restore copies only the databases it restores, and one dropped SSH session is not a failed database.

Found on 2026-09-27, restoring two of a production server's databases into a lab VM - the first real run of this
path on 0.24.0:

* **the copy read the whole share.** The Linux node's copy (``smbclient``) reads only the mapped
  database folders; the Windows node's two read every recent file, so an entry mapping two databases
  would have staged the third's 30 G full and a day of its logs into a VM with 17 G free;
* **a dead share said only "selected no files".** The server's Agent share had had no new file for
  eight days - dbabrain's own backup job writes that server's backups elsewhere now - and nothing in
  the message pointed there;
* **the chain was checked one SSH session per file**, and one session the lab dropped
  (``WinError 10054``) failed the whole database after 2 min 46 s of checking;
* **the target needed sqlcmd on the host.** The lab VM has only Docker; ``run-sqlcmd`` now takes a
  ``container`` and runs that container's own ``sqlcmd``.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest


from dbabrain.common import sqlcmd_run
from dbabrain.lib.remote_host import RemoteError, RemoteHost


def _backup(share: Path, relative: str, *, age_hours: float = 1.0) -> Path:
    path = share / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    stamp = time.time() - age_hours * 3600
    os.utime(path, (stamp, stamp))
    return path


def _answers(*answers):
    calls = list(answers)
    made: list[str] = []

    def call(command, request, timeout_seconds=None):
        made.append(command)
        return calls.pop(0)

    return call, made


def test_a_session_that_never_opened_is_asked_again(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    call, made = _answers(
        (False, {}, "SSH connection to 192.0.2.251:22 failed. Detail: [WinError 10054] reset"),
        (False, {}, "SSH connect to tuser@192.0.2.251:22 timed out after 30 seconds."),
        (True, {"exit_code": 0, "stdout": "yes", "stderr": ""}, ""))
    result = RemoteHost(host="192.0.2.251", username="tuser", password="pw", call=call).run("true")
    assert result.ok and len(made) == 3


def test_it_gives_up_after_the_last_try_and_says_why(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    refused = (False, {}, "SSH connection to 192.0.2.251:22 failed. Detail: refused")
    call, made = _answers(refused, refused, refused)
    with pytest.raises(RemoteError, match="refused"):
        RemoteHost(host="192.0.2.251", username="tuser", password="pw", call=call).run("true")
    assert len(made) == 3


def test_a_wrong_password_is_not_asked_again(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    call, made = _answers((False, {}, "SSH authentication failed for tuser@192.0.2.251:22: bad"))
    with pytest.raises(RemoteError):
        RemoteHost(host="192.0.2.251", username="tuser", password="pw", call=call).run("true")
    assert len(made) == 1


# --------------------------------------------------------------------------- #
# sqlcmd inside the target's container
# --------------------------------------------------------------------------- #
def test_a_container_runs_its_own_sqlcmd():
    request = {"instance": "localhost,1433", "sql": "SELECT 1", "container": "MSSQL_1433",
               "username": "sa", "password": "pw"}
    argv = sqlcmd_run.local_argv(request)
    # `-e SQLCMDPASSWORD` names the variable only; the value comes from docker's environment (F11.2).
    assert argv[:6] == ["docker", "exec", "-e", "SQLCMDPASSWORD", "MSSQL_1433", sqlcmd_run.CONTAINER_SQLCMD]
    assert argv[6:8] == ["-S", "localhost,1433"]
    assert "pw" not in argv


def test_a_named_sqlcmd_path_is_used_inside_the_container_as_given():
    assert sqlcmd_run.sqlcmd_words({"container": "c", "sqlcmd_path": "/opt/mssql-tools/bin/sqlcmd"}) == [
        "docker", "exec", "c", "/opt/mssql-tools/bin/sqlcmd"]
    assert sqlcmd_run.sqlcmd_words({"sqlcmd_path": "sqlcmd"}) == ["sqlcmd"]


def test_a_windows_host_with_a_container_is_refused_with_the_reason():
    with pytest.raises(sqlcmd_run.SqlcmdRunError, match="a Windows host runs its own sqlcmd"):
        sqlcmd_run.run_sqlcmd({"instance": "localhost", "sql": "SELECT 1", "via": "winrm",
                               "container": "c", "host": {"host": "192.0.2.10"}})

