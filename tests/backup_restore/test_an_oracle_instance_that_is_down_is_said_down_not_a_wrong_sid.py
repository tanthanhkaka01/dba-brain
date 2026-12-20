"""An Oracle backup that finds its instance down says so, with Oracle's own error, never "a wrong SID" (2.2, 1.651).

Both RMAN scripts ask v$instance which instance answers, and hold it to the entry's ORACLE_SID. When RAC01 was
rebooting after an eviction (2026-12-16 14:50 +07) sqlplus answered no name but its error, and the script squeezed
the whole output into one word: "ORACLE_SID pridb1 is not the instance that answers here: v$instance says
'selectinstance_namefromv$instance*ERRORatline1:ORA-01034:...'" - read as a wrong SID, the SELECT copied in.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "dbabrain" / "common" / "backup_scripts" / "oracle"
BASH = shutil.which("bash")

DOWN = ("select instance_name from v$instance\n*\nERROR at line 1:\n"
        "ORA-01034: The Oracle instance is not available for use. Start the instance.\n"
        "Process ID: 0\nSession ID: 0 Serial number: 0")


def _check(name: str, sqlplus_says: str, sid: str = "pridb1") -> subprocess.CompletedProcess:
    text = (SCRIPTS / name).read_text(encoding="utf-8")
    helpers = text[text.index("json_text() {"):text.index("die() {")]
    die = text[text.index("die() {"):].split("\n", 1)[0]
    check = text[text.index('instance_said="$(printf'):text.index('rman_out="$(printf')]
    harness = "\n".join([helpers, die, "run_rman() { cat >/dev/null; printf '%s\\n' \"$FAKE\"; }",
                         f"oracle_sid='{sid}'; sid_export=''", check, "echo CHECKED"])
    return subprocess.run([BASH, "-s"], input=harness.encode(), capture_output=True, timeout=60,
                          env={"FAKE": sqlplus_says, "PATH": "/usr/bin:/bin"})


@pytest.mark.skipif(BASH is None, reason="needs bash")
@pytest.mark.parametrize("name", ["oracle_rman_archivelog.sh", "oracle_rman_database.sh"])
def test_a_down_instance_is_said_down_with_its_ora_error(name):
    done = _check(name, DOWN)

    assert done.returncode == 1 and b"CHECKED" not in done.stdout
    said = done.stderr.decode()
    assert "the instance pridb1 did not answer - it is down or not open: ORA-01034: The Oracle instance is not " \
           "available for use. Start the instance." in said
    assert "not the instance that answers here" not in said and "selectinstance_name" not in said


@pytest.mark.skipif(BASH is None, reason="needs bash")
@pytest.mark.parametrize("name", ["oracle_rman_archivelog.sh", "oracle_rman_database.sh"])
def test_another_instance_answering_is_still_a_wrong_sid(name):
    done = _check(name, "pridb2")

    assert done.returncode == 1
    assert "ORACLE_SID pridb1 is not the instance that answers here: v$instance says 'pridb2'" in done.stderr.decode()


@pytest.mark.skipif(BASH is None, reason="needs bash")
@pytest.mark.parametrize("name", ["oracle_rman_archivelog.sh", "oracle_rman_database.sh"])
def test_its_own_instance_answering_goes_on(name):
    assert b"CHECKED" in _check(name, "PRIDB1").stdout
