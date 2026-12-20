"""An Oracle installed on its host has its RMAN chain recorded there, with its own home and SID (2.2, 1.608).

rac01's level 0 of 2026-12-15 was backed up (1.606 let a host engine run), and then step 3 sent a WARNING to the
errors group: *ChainUnknownError: the Oracle source names no container to ask RMAN in*. The chain a restore from
the repository copies is asked of the source's RMAN right after the backup, and that question knew only
``docker exec``. It is now asked on the host itself when the instance has no container: under the login shell, with
the instance's ``oracle_home`` first on ``PATH`` and the entry's SID - as the backup scripts export them. Neither a
container nor a home is still refused: the chain is unknown, and copying the whole folder instead is no answer.
"""
from __future__ import annotations

import io
import os
import shlex
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import workflow
from dbabrain.backup_restore import backup as B
from dbabrain.backup_restore import restore_script as R
from dbabrain.common import backup_copy as BC

BASH = shutil.which("bash")

HOME = "/u01/app/oracle/product/19.0.0/dbhome_1"


class _Session:
    def __init__(self, out=b"") -> None:
        self.commands: list[str] = []
        self.out = out
        self.timeouts: list = []

    def open_stream(self, command, timeout_seconds=None):
        self.commands.append(command)
        self.timeouts.append(timeout_seconds)
        return io.BytesIO(), io.BytesIO(self.out), io.BytesIO()


class _Bash:
    """Runs the command in a real bash, a fake ``sqlplus`` and ``rman`` first on the home's PATH: each prints
    what reached its stdin - the 2.89.83 command piped the script into ``export`` and the real ones hung."""

    def __init__(self) -> None:
        self.home = f"/tmp/dbb_fake_oracle_home_{os.getpid()}"

    def open_stream(self, command, timeout_seconds=None):
        fake = 'printf "%s got:" "$(basename "$0")"; cat; echo; echo "sid=$ORACLE_SID"'
        setup = (f"mkdir -p {self.home}/bin && for t in sqlplus rman; do printf '#!/bin/sh\\n%s\\n' "
                 f"{shlex.quote(fake)} > {self.home}/bin/$t; chmod +x {self.home}/bin/$t; done; ")
        done = subprocess.run([BASH, "-s"], input=(setup + command).encode(), capture_output=True,
                              timeout=timeout_seconds or 60)
        return io.BytesIO(), io.BytesIO(done.stdout), io.BytesIO(done.stderr)


class _Silent:
    def open_stream(self, command, timeout_seconds=None):
        class _Out:
            def read(self):
                raise TimeoutError("timed out")
        return io.BytesIO(), _Out(), io.BytesIO()


@pytest.fixture
def asked(monkeypatch):
    calls = []

    def chain(session, *, backup_dir, container, prefix="", log=None):
        calls.append({"container": container, "prefix": prefix, "backup_dir": backup_dir})
        return ("l0a",)

    monkeypatch.setattr(BC, "oracle_chain_include", chain)
    return calls


def test_with_no_container_rman_is_asked_on_the_host_with_the_instances_home_and_sid(asked):
    assert BC.chain_include("oracle", None, source_dir="/b", oracle_home=HOME, oracle_sid="pridb1") == ("l0a",)
    assert asked[0]["container"] == ""
    assert asked[0]["prefix"] == f"export ORACLE_HOME={HOME} PATH={HOME}/bin:$PATH; export ORACLE_SID=pridb1; "


def test_in_a_container_the_containers_own_home_stands(asked):
    BC.chain_include("oracle", None, source_dir="/b", container="ORA_C", oracle_home=HOME, oracle_sid="FREE")
    assert asked[0] == {"container": "ORA_C", "prefix": "export ORACLE_SID=FREE; ", "backup_dir": "/b"}


def test_neither_a_container_nor_a_home_leaves_the_chain_unknown(asked):
    with pytest.raises(BC.ChainUnknownError, match="no container to ask RMAN in, and no oracle_home"):
        BC.chain_include("oracle", None, source_dir="/b")
    assert asked == []


@pytest.mark.parametrize("home, sid, words", [
    ("u01/app/oracle", "", "absolute path"), ("/u01/app;rm -rf /", "", "absolute path"),
    (HOME, "pri db", "Oracle SID")])
def test_a_home_or_sid_that_is_no_path_or_name_is_refused_before_anything_runs(asked, home, sid, words):
    with pytest.raises(BC.ChainUnknownError, match=words):
        BC.chain_include("oracle", None, source_dir="/b", oracle_home=home, oracle_sid=sid)
    assert asked == []


def test_on_the_host_the_query_runs_in_the_login_shell_without_docker():
    session = _Session(b"SCN 42\n")
    out = BC._run_in_container(session, "", "export ORACLE_SID=pridb1; sqlplus -s / as sysdba")
    assert out == "SCN 42\n"
    assert session.commands[0].startswith("bash -lc ") and "docker" not in session.commands[0]


def test_after_a_backup_of_a_host_oracle_its_home_and_sid_go_with_the_question(monkeypatch):
    calls = []
    monkeypatch.setattr(B, "resolve_ssh_target",
                        lambda *a, **k: SimpleNamespace(container_name="", oracle_home=HOME))
    monkeypatch.setattr(R, "_ssh_login", lambda target, **_k: {"host": "rac01"})
    from dbabrain.backup_restore import source_clock
    from dbabrain.transport import common_cli

    monkeypatch.setattr(common_cli, "run", lambda command, request, **_k: calls.append(request) or {"include": ["l0a"]})
    monkeypatch.setattr(source_clock, "ask", lambda server_id, **_k: (420, ""))
    catalog = SimpleNamespace(backup_run_rows=lambda _r: [{"host_path": "/u01/bk/l0a"}],
                              record_rman_chain=lambda *_a, **_k: None)
    item = SimpleNamespace(db_type="oracle", record_chain=True, server_id="RAC01", backup_dir="/u01/bk",
                           label="RAC01_DB.database", backup_id="RAC01_DB", env={"ORACLE_SID": "pridb1"})
    answer = workflow._record_rman_chain(item, run_id=7, ctx=SimpleNamespace(catalog=catalog, data_dir=None,
                                                                            key=None, key_base64=None))
    assert answer == {"piece_count": 1, "clock_offset_minutes": 420, "error": None}
    assert calls[0]["chain"] == {"db_type": "oracle", "backup_dir": "/u01/bk", "container": "",
                                 "oracle_home": HOME, "oracle_sid": "pridb1"}
    from dbabrain.lib import shared_objects

    assert not shared_objects.check_record("input_staging_chain", calls[0]["chain"], where="chain", in_config=False)


@pytest.mark.skipif(BASH is None, reason="needs bash")
@pytest.mark.parametrize("ask, tool", [
    (lambda s, prefix: BC._oracle_sql(s, "", "SELECT 1 FROM dual;\nEXIT;\n", prefix=prefix), "sqlplus"),
    (lambda s, prefix: "\n".join(BC._oracle_preview_handles(s, "", prefix=prefix)) or s.last, "rman")])
def test_on_the_host_the_script_reaches_sqlplus_and_rman_not_the_export(ask, tool):
    session = _Bash()
    session.last = ""
    prefix = BC._oracle_prefix(session.home, "pridb1")
    original = session.open_stream

    def keep(command, timeout_seconds=None):
        stdin, out, err = original(command, timeout_seconds)
        session.last = out.getvalue().decode()
        return stdin, io.BytesIO(out.getvalue()), err

    session.open_stream = keep
    answer = ask(session, prefix)
    text = answer if isinstance(answer, str) else "\n".join(answer)
    assert f"{tool} got:" in text and ("SELECT 1 FROM dual" in text or "PREVIEW" in text)
    assert "sid=pridb1" in text


def test_every_query_on_the_source_is_bounded_and_its_stdin_closed():
    session = _Session(b"42\n")
    BC._oracle_sql(session, "", "SELECT 1;\n", prefix="export ORACLE_SID=pridb1; ")
    assert session.timeouts == [BC.ORACLE_QUERY_TIMEOUT_SECONDS]
    assert "| sqlplus" in session.commands[0] and "| export" not in session.commands[0]


def test_a_query_that_stays_silent_leaves_the_chain_unknown_instead_of_holding_the_run():
    with pytest.raises(BC.ChainUnknownError, match="gave no answer within"):
        BC._oracle_preview_handles(_Silent(), "", prefix="export ORACLE_SID=pridb1; ")
