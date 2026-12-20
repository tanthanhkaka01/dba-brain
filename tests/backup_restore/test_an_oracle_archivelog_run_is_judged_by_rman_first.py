"""An Oracle archivelog run is judged by RMAN's own verdict before anything its text says (2.2, 1.615).

The script read "no archived logs to backup" off RMAN's output first and printed RESULT=ok: a controlfile or
SPFILE backup of the same RUN block that failed then read as done, and the pieces that run did write were
never catalogued. RMAN's return code and error stack decide now; no new log is only a note.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = (Path(__file__).resolve().parents[2] / "dbabrain" / "common" / "backup_scripts" / "oracle"
          / "oracle_rman_archivelog.sh")
BASH = shutil.which("bash")


def _tail() -> str:
    text = SCRIPT.read_text(encoding="utf-8")
    return text[text.index('rman_out="$(printf'):]


def _helpers() -> str:
    """The script's json_text / json_int / json_bool: its result line is printed through them (2.2, 1.620)."""
    text = SCRIPT.read_text(encoding="utf-8")
    return text[text.index("json_text() {"):text.index("die() {")]


def _run(rman_output: str, rman_rc: int) -> subprocess.CompletedProcess:
    harness = "\n".join([
        _helpers(),
        "run_rman() { cat >/dev/null; printf '%s\\n' \"$RMAN_FAKE_OUT\"; return $RMAN_FAKE_RC; }",
        "emit_pieces() { echo EMITTED; }",
        "run_db() { :; }",
        "RMAN_IN=x; sid_export=''; retention_days=7; backup_dir=/b",
        _tail()])
    env = {"RMAN_FAKE_OUT": rman_output, "RMAN_FAKE_RC": str(rman_rc), "PATH": "/usr/bin:/bin"}
    return subprocess.run([BASH, "-s"], input=harness.encode(), capture_output=True, timeout=60, env=env)


QUIET = "RMAN-06004: no archived log found"  # what the old early exit matched (its `logs?` was literal)


@pytest.mark.skipif(BASH is None, reason="needs bash")
def test_a_failed_controlfile_backup_beside_no_new_log_is_an_error():
    result = _run(QUIET + "\nRMAN-00569: ===== ERROR MESSAGE STACK FOLLOWS =====\nRMAN-03009: failure of backup "
                  "command on c1 channel", 1)

    assert result.returncode == 1
    assert b'{"result":{"status":"error"' in result.stderr and b'"status":"ok"' not in result.stdout
    assert b"EMITTED" not in result.stdout


@pytest.mark.skipif(BASH is None, reason="needs bash")
def test_no_new_log_on_a_run_rman_passed_still_catalogues_its_pieces():
    result = _run(QUIET + "\npiece handle=/b/ctl_X.bkp tag=DBOPS_CTL comment=NONE", 0)

    assert result.returncode == 0
    assert b"EMITTED" in result.stdout and b'{"result":{"status":"ok"' in result.stdout
