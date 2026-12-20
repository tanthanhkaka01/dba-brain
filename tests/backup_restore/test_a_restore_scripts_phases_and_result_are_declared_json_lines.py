"""A restore script says each phase and its end as declared JSON lines (2.2, 1.625).

The three engine restore scripts (``oracle_rman_restore.sh``, ``pg_restore_basebackup.sh``, ``mssql_restore.sh``)
printed ``PHASE=<name> <note>``, ``RESULT=ok restore_id=... <what verify read>`` and ``RESULT=error phase=...
reason=...`` text, and ``restore_script.run_script_restore`` passed a restore when ``"RESULT=ok"`` was anywhere in
the output - our own prefix lines included. The operator, 2026-12-15: *JSON in, JSON out, declared - every step*,
and *JSON in / out tells which step failed*. Each phase is now ``{"restore_phase": ...}``
(``output_receipt_restore_phase``), the end ``{"result": ...}`` (``output_script_result``: ``phase``,
``restore_id``, ``target`` and ``restored``, an ``output_restore_script_verified``), a refusal the same with
``status`` error and the phase it failed in; ``lib.script_receipt`` checks every line.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import receipt_result

from dbabrain.backup_restore import restore_script
from dbabrain.backup_restore.backup import BackupTarget
from dbabrain.lib import script_receipt
from tests.backup_restore.test_backup_restore_workflow import _script_config

RESTORE_SCRIPTS = Path(__file__).resolve().parents[2] / "dbabrain" / "common" / "restore_scripts"
SCRIPTS = ["oracle/oracle_rman_restore.sh", "postgresql/pg_restore_basebackup.sh", "sqlserver/mssql_restore.sh"]
BASH = shutil.which("bash")


def _text(script: str) -> str:
    return (RESTORE_SCRIPTS / script).read_text(encoding="utf-8")


def _helpers(script: str) -> str:
    text = _text(script)
    start = text.index("json_text() {")
    end = text.index("\n}\n", text.index("phase() {")) + 3
    return text[start:end]


def _ok_block(script: str) -> str:
    """The script's end: from where it reads its verify answers into fields to its result line."""
    text = _text(script)
    start = text.index("IFS='|' read -r db_open_mode") if "db_open_mode" in text else text.index(
        """printf '{"result":{"status":"ok\"""")
    return text[start:]


def _bash(harness: str) -> subprocess.CompletedProcess:
    return subprocess.run([BASH, "-s"], input=harness.encode("utf-8"), capture_output=True, timeout=60)


@pytest.mark.parametrize("script", SCRIPTS)
def test_each_restore_script_says_its_phases_and_its_end_as_json_never_as_text(script):
    code = "\n".join(line for line in _text(script).splitlines() if not line.lstrip().startswith("#"))

    assert '{"restore_phase":{"phase":' in code and '{"result":{"status":"ok","phase":"verify"' in code
    assert '{"result":{"status":"error","phase":' in code
    assert "RESULT=" not in code and "PHASE=%s" not in code


@pytest.mark.skipif(BASH is None, reason="needs bash")
@pytest.mark.parametrize("script", SCRIPTS)
def test_a_phase_and_a_refusal_are_declared_lines_and_the_refusal_names_its_phase(script):
    out = _bash("\n".join([_helpers(script), 'phase restore-data "RMAN DUPLICATE into \\"target\\""',
                           'die "RESTORE LOG failed for Sales DB at x.trn"']))
    stdout, stderr = out.stdout.decode(), out.stderr.decode()

    assert out.returncode == 1
    found = script_receipt.read(stdout, where="test")
    assert found["problems"] == []
    assert found["restore_phases"] == [{"phase": "restore-data", "note": 'RMAN DUPLICATE into "target"'}]
    [failed] = script_receipt.read(stderr, where="test")["results"]
    assert failed == {"status": "error", "phase": "restore-data", "reason": "RESTORE LOG failed for Sales DB at x.trn"}


@pytest.mark.skipif(BASH is None, reason="needs bash")
@pytest.mark.parametrize("script, given, restored", [
    ("oracle/oracle_rman_restore.sh",
     ["open_mode='READ WRITE|PRIDB|3301234567'", "count='objects=72311'",
      "fresh='FRESH|age_minutes=4|allowed_minutes=31'"],
     {"open_mode": "READ WRITE", "database_name": "PRIDB", "dbid": "3301234567", "object_count": 72311, "fresh": True,
      "age_minutes": 4, "allowed_minutes": 31}),
    ("postgresql/pg_restore_basebackup.sh",
     ["version='16.4'", "databases=3", "relations=415", "target_sysid=7301234567890123456",
      "checkpoint_text='Mon 16 Dec 2026 01:02:03 AM UTC'"],
     {"server_version": "16.4", "database_count": 3, "relation_count": 415, "system_identifier": "7301234567890123456",
      "checkpoint": "Mon 16 Dec 2026 01:02:03 AM UTC", "fresh": True}),
    ("sqlserver/mssql_restore.sh", ["restored=2"], {"database_count": 2}),
])
def test_the_end_of_a_restore_is_one_declared_result_with_what_verify_read(script, given, restored):
    out = _bash("\n".join([_helpers(script), "restore_id='DRILL_1'", "target_container='restore_c'", *given,
                           _ok_block(script)]))
    stdout = out.stdout.decode()

    assert out.returncode == 0, out.stderr.decode()
    assert script_receipt.ended_ok(stdout)
    [result] = script_receipt.read(stdout, where="test")["results"]
    assert result == {"status": "ok", "phase": "verify", "restore_id": "DRILL_1", "target": "restore_c",
                      "restored": restored}


def _run(monkeypatch, tmp_path, stdout: str, stderr: str = "", exit_code: int = 0):
    job = restore_script.load_script_restores(_script_config(tmp_path), strict=True)[0]
    monkeypatch.setattr(restore_script, "resolve_ssh_target", lambda *a, **k: BackupTarget(
        server_id="SRC", host="h", port=22, username="u", container_name="source_c", key_file=None, password_ref=None))
    monkeypatch.setattr(restore_script, "_script_path", lambda *a, **k: Path(__file__))
    monkeypatch.setattr(restore_script, "execute_over_ssh", lambda **_: (stdout, stderr, exit_code))
    return restore_script.run_script_restore(job)


@pytest.mark.parametrize("stdout", [
    "PHASE=verify\nRESULT=ok restore_id=R1\n",                                  # the text from before 1.625
    'psql said {"result":{"status":"ok","phase":"verify"}}\n',                  # an ok inside another line
    receipt_result(phase="verifying") + "\n",                                   # a phase it does not declare
    receipt_result(phase="verify") + "\n" + receipt_result("error", phase="verify", reason="late") + "\n",
])
def test_a_restore_that_did_not_end_in_one_declared_ok_is_an_error(monkeypatch, tmp_path, stdout):
    status, exit_code, _out, _err = _run(monkeypatch, tmp_path, stdout)

    assert status == "error" and exit_code == 0


def test_a_failed_restore_names_the_phase_it_stopped_in(monkeypatch, tmp_path):
    stderr = receipt_result("error", phase="copy-backup", reason="no FULL backup for APPDB under /b/APPDB/FULL.")
    status, _code, _out, err = _run(monkeypatch, tmp_path, '{"restore_phase":{"phase":"copy-backup","note":"x"}}\n',
                                    stderr, exit_code=1)

    assert status == "error"
    assert err.startswith("phase copy-backup: no FULL backup for APPDB under /b/APPDB/FULL.")
