"""A backup stop says each step it took as a declared JSON line (2.2, 1.624).

The stop scripts (``backup_stop.sh`` / ``.ps1``) printed ``STOP<TAB>pid=...``, ``STOP<TAB>session_killed=...<TAB>db=...``
and ``RESULT=ok`` text, and ``common.backup.stop`` split it back: a database name holding a tab moved the fields,
and ``"RESULT=ok" in stdout`` passed a stop whose ``RESULT=ok`` sat inside another line. The operator, 2026-12-15:
*JSON in, JSON out, declared - every step*, and *JSON in / out tells which step failed*. Each step is now one
``{"stop_step": ...}`` line (``output_receipt_stop_step``), the stop ends with ``{"result": ...}``, and
``lib.script_receipt`` checks every line against ``output_script_line`` - a line that breaks it leaves the run
not stopped, saying which line.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import receipt_result, stop_step

from dbabrain.common.backup import stop
from dbabrain.lib import script_receipt

STOP_DIR = Path(__file__).resolve().parents[2] / "dbabrain" / "common" / "backup_scripts" / "stop"
BASH = shutil.which("bash")
POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")


def _stopped(monkeypatch, stdout: str, stderr: str = "") -> dict:
    monkeypatch.setattr(stop, "run_script", lambda *a, **k: {"exit_code": 0, "stdout": stdout, "stderr": stderr})
    return stop.stop_backup({"run_tag": "T_1", "db_type": "sqlserver", "host": {"runtime": "linux"},
                             "timeout_seconds": 120})


@pytest.mark.parametrize("script", ["backup_stop.sh", "backup_stop.ps1"])
def test_each_stop_script_says_its_steps_as_json_and_never_as_text(script):
    text = (STOP_DIR / script).read_text(encoding="utf-8")
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))

    assert '{"stop_step":{"step":' in code and '{"result":{"status":"ok"}}' in code
    assert '{"result":{"status":"error","reason":' in code
    assert "STOP\\t" not in code and "STOP`t" not in code and "RESULT=" not in code


def test_the_text_stop_lines_from_before_are_no_stop(monkeypatch):
    data = _stopped(monkeypatch, "STOP\tpid_file=missing\nRESULT=ok\n")

    assert data["stopped"] is False and data["error"]


def test_a_step_that_breaks_its_declaration_leaves_the_run_not_stopped_and_names_the_line(monkeypatch):
    broken = '{"stop_step":{"step":"killed","pid":"4242","found":null,"alive":null,"session_id":null,"database":null}}'
    data = _stopped(monkeypatch, broken + "\n" + receipt_result() + "\n")

    assert data["stopped"] is False
    assert data["problems"] and "line 1" in data["problems"][0]
    assert "line 1" in data["error"]


def test_an_ok_inside_another_line_is_not_the_stops_end(monkeypatch):
    data = _stopped(monkeypatch, stop_step("pid_file", found=False) + '\nsqlcmd said {"result":{"status":"ok"}}\n')

    assert data["stopped"] is False


def test_the_reason_a_stop_refused_is_read_from_its_json_error(monkeypatch):
    data = _stopped(monkeypatch, "", receipt_result("error", reason="MSSQL_USER is not set: the run's sessions cannot "
                                                                    "be asked for."))

    assert data["stopped"] is False and data["error"].startswith("MSSQL_USER is not set")


@pytest.mark.skipif(BASH is None, reason="needs bash")
def test_the_linux_stop_with_no_run_to_stop_prints_declared_lines(tmp_path):
    env = {"DBABRAIN_RUN_TAG": "ENTRY_1.full.42", "DB_TYPE": "postgresql", "PATH": "/usr/bin:/bin",
           "TMPDIR": tmp_path.as_posix()}
    script = (STOP_DIR / "backup_stop.sh").read_text(encoding="utf-8")
    out = subprocess.run([BASH, "-s"], input=script.encode(), capture_output=True, timeout=60, env=env)
    text = out.stdout.decode()

    assert out.returncode == 0 and script_receipt.ended_ok(text)
    answer = stop.parse_stop_lines(text)
    assert answer["problems"] == [] and (answer["pid_file"], answer["pid"]) == ("missing", None)


@pytest.mark.skipif(BASH is None, reason="needs bash")
def test_the_linux_stops_refusal_is_a_json_error_on_stderr():
    script = (STOP_DIR / "backup_stop.sh").read_text(encoding="utf-8")
    out = subprocess.run([BASH, "-s"], input=script.encode(), capture_output=True, timeout=60,
                         env={"DBABRAIN_RUN_TAG": "a b", "PATH": "/usr/bin:/bin"})

    assert out.returncode == 2 and out.stdout == b""
    assert "DBABRAIN_RUN_TAG is missing" in script_receipt.error_reason(out.stderr.decode())


@pytest.mark.skipif(POWERSHELL is None or os.name != "nt", reason="needs Windows PowerShell")
@pytest.mark.parametrize("tag, ends_ok", [("T_STOP_1624", True), ("a b", False)])
def test_the_windows_stop_prints_declared_lines_and_a_json_refusal(tmp_path, tag, ends_ok):
    script = tmp_path / "stop.ps1"
    script.write_text((STOP_DIR / "backup_stop.ps1").read_text(encoding="utf-8"), encoding="utf-8-sig")
    env = {**os.environ, "DBABRAIN_RUN_TAG": tag, "DB_TYPE": "postgresql", "TEMP": str(tmp_path), "TMP": str(tmp_path)}
    out = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                         capture_output=True, timeout=120, env=env)
    stdout, stderr = out.stdout.decode("utf-8", "replace"), out.stderr.decode("utf-8", "replace")

    assert script_receipt.ended_ok(stdout) is ends_ok
    if ends_ok:
        answer = stop.parse_stop_lines(stdout)
        assert answer["problems"] == [] and answer["pid_file"] == "missing"
    else:
        assert "DBABRAIN_RUN_TAG is missing" in script_receipt.error_reason(stdout, stderr)
