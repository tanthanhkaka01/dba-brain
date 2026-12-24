"""An Oracle backup that finds its instance down says so, with Oracle's own error, never "a wrong SID" (2.2, 1.651).

Both RMAN scripts ask v$instance which instance answers, and hold it to the entry's ORACLE_SID. When RAC01 was
rebooting after an eviction (2026-12-16 14:50 +07) sqlplus answered no name but its error, and the script squeezed
the whole output into one word: "ORACLE_SID pridb1 is not the instance that answers here: v$instance says
'selectinstance_namefromv$instance*ERRORatline1:ORA-01034:...'" - read as a wrong SID, the SELECT copied in.
"""
from __future__ import annotations

import json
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


@pytest.mark.skipif(BASH is None, reason="needs bash")
@pytest.mark.parametrize("name", ["oracle_rman_archivelog.sh", "oracle_rman_database.sh"])
@pytest.mark.parametrize("nothing", ["", "  \n\n"])
def test_an_instance_that_answers_nothing_is_not_called_a_wrong_sid(name, nothing):
    """A host going down answered neither a name nor an error, and the run said: v$instance says ''."""
    done = _check(name, nothing)

    assert done.returncode == 1 and b"CHECKED" not in done.stdout
    said = done.stderr.decode()
    assert "the instance pridb1 did not answer" in said and "is not the instance that answers here" not in said


#: What RMAN printed on a host whose instance ended under it.
CUT = """Recovery Manager: Release 23.26.1.0.0 - Production
RMAN-08120: warning: archived log not deleted, not yet applied by standby
RMAN-00571: ===========================================================
RMAN-00569: =============== ERROR MESSAGE STACK FOLLOWS ===============
RMAN-00571: ===========================================================
RMAN-00554: initialization of internal recovery manager package failed
RMAN-04005: error from target database:\x20
ORA-03113: end-of-file on communication "channel"
RMAN-04015: error setting target database character set to AL32UTF8"""


@pytest.mark.skipif(BASH is None, reason="needs bash")
@pytest.mark.parametrize("name", ["oracle_rman_archivelog.sh", "oracle_rman_database.sh"])
@pytest.mark.parametrize("printed, why", [
    (CUT, 'RMAN failed: RMAN-00554: initialization of internal recovery manager package failed RMAN-04005: error from target '
          'database: ORA-03113: end-of-file on communication "channel"'),
    ("ORA-19809: limit exceeded for recovery files", "RMAN failed: ORA-19809: limit exceeded for recovery files"),
    ("Killed", "RMAN failed: it named no error, and ended with 137"),
], ids=["its first stack", "no stack", "no error"])
def test_a_failed_rman_run_says_rmans_own_error(name, printed, why):
    """"RMAN failed" was the whole of it, in the run's row and in the chat, with the reason in the output beside it."""
    text = (SCRIPTS / name).read_text(encoding="utf-8")
    helpers = text[text.index("json_text() {"):text.index("die() {")]
    judged = text[text.index('rman_out="$(printf'):text.index('emit_pieces "$rman_out"')]
    harness = "\n".join([helpers, "run_rman() { cat >/dev/null; printf '%s\\n' \"$FAKE\"; return 137; }",
                         "RMAN_IN=x; sid_export=''; level=1", judged])
    done = subprocess.run([BASH, "-s"], input=harness.encode(), capture_output=True, timeout=60,
                          env={"FAKE": printed, "PATH": "/usr/bin:/bin"})

    assert done.returncode == 1
    result = json.loads(done.stderr.decode())["result"]
    assert (result["status"], result["reason"], result["rman_rc"]) == ("error", why, 137)
