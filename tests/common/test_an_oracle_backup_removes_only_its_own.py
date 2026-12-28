"""What an Oracle backup removes is its own: another job's backups of the same database stay, whatever their age.

RMAN knows every backup of a database, whoever took it. `DELETE NOPROMPT OBSOLETE`, `DELETE BACKUP COMPLETED BEFORE` and `DELETE EXPIRED
BACKUP` named no tag, so the first run on a database that another job backed up removed that job's backups past the window. RMAN's
judgement stays - what a restore still needs - and of what it calls obsolete, only the sets this tool wrote are removed.

The scripts' own lines run here in a real shell; RMAN and sqlplus are made up, and RMAN's report is a real one, of Oracle 23ai.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

from dbabrain import common

SCRIPTS = Path(common.__file__).parent / "backup_scripts" / "oracle"
GIT_BASH = Path(r"C:\Program Files\Git\bin\bash.exe")
BASH = str(GIT_BASH) if GIT_BASH.is_file() else shutil.which("bash")
pytestmark = pytest.mark.skipif(not BASH, reason="the scripts are shell")

REPORT = """RMAN retention policy is set to redundancy 1
Report of obsolete backups and copies
Type                 Key    Completion Time    Filename/Handle
-------------------- ------ ------------------ --------------------
Archive Log          41     26-DEC-26          /u01/arch/1_10.dbf
Datafile Copy        7      26-DEC-26          /u02/copy/users01.dbf
Control File Copy    8      26-DEC-26          /u02/copy/control.bak
Backup Set           1      26-DEC-26
  Backup Piece       1      26-DEC-26          /other/n_01rvc2br_1_1_1.bkp
Backup Set           2      26-DEC-26
  Backup Piece       2      26-DEC-26          /u01/dbs/c-1521642671-20261226-00
Backup Set           3      26-DEC-26
  Backup Piece       3      26-DEC-26          /bk/a_03uvc2bu_3_1_1.bkp
Backup Set           6      26-DEC-26
  Backup Piece       6      26-DEC-26          /bk/autobackup_c-1521642671-20261226-02
"""


def _between(text: str, start: str, end: str) -> str:
    at = text.index(start)
    return text[at:text.index(end, at)]


def _run(tmp_path, script: str, own: str, *, start="# --- What this tool wrote, told from what others did", end="\n# --- Who may read what lies there", **variables):
    """The script's lines between two of its headings, with an RMAN that answers REPORT and writes down what it is told, and a sqlplus
    that answers ``own`` - set numbers a line, for whatever it is asked."""
    text = (SCRIPTS / script).read_text(encoding="utf-8")
    told, asked, report, mine = (tmp_path / name for name in ("told", "asked", "report", "mine"))
    report.write_text(REPORT, encoding="utf-8", newline="\n"), mine.write_text(own, encoding="utf-8", newline="\n")
    values = {"backup_dir": "/bk", "sid_export": "", "retention_seconds": "", "retention_days": "14", "level": "1", "run_started": "0", **variables}
    lines = [f"{name}={shlex.quote(value)}" for name, value in values.items()]
    lines += ["run_rman() { said=$(cat); case \"$1\" in *sqlplus*) printf '%s\\n' \"$said\" >> asked; cat mine ;; "
              "*) printf '%s\\n' \"$said\" >> told; case \"$said\" in *'REPORT OBSOLETE'*) cat report ;; esac ;; esac; }",
              _between(text, start, end)]
    run = tmp_path / "run.sh"
    run.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    done = subprocess.run([BASH, "run.sh"], capture_output=True, text=True, timeout=60, cwd=tmp_path, env=dict(os.environ))
    assert done.returncode == 0 and not done.stderr, done.stderr
    return told.read_text(encoding="utf-8") if told.exists() else "", asked.read_text(encoding="utf-8"), done.stdout


def _deleted(told: str) -> list[str]:
    return [line for line in told.splitlines() if line.startswith("DELETE")]


def test_of_what_rman_calls_obsolete_only_this_tools_sets_and_the_archived_logs_go(tmp_path):
    told, asked, _said = _run(tmp_path, "oracle_rman_database.sh", "OWN 3\nOWN 6\nOWN 9\n")
    assert [line for line in _deleted(told) if "EXPIRED" not in line] == ["DELETE NOPROMPT BACKUPSET 3,6;", "DELETE NOPROMPT ARCHIVELOG 41;"], (
        "sets 1 and 2 are another job's, the copies too; 9 is this tool's and still needed")
    assert "substr(p.tag, 1, 6) = 'DBOPS_'" in asked and "instr(p.handle, '/bk/autobackup_') = 1" in asked


def test_a_database_where_nothing_is_this_tools_yet_loses_nothing(tmp_path):
    told, _asked, said = _run(tmp_path, "oracle_rman_database.sh", "")
    assert _deleted(told) == ["DELETE NOPROMPT ARCHIVELOG 41;"] and "obsolete by the recovery window: nothing" in said


def test_a_window_under_a_day_and_the_controlfiles_ask_for_this_tools_sets_alone(tmp_path):
    told, asked, _said = _run(tmp_path, "oracle_rman_database.sh", "OWN 3\n", level="0", retention_seconds="7200",
                              RETENTION_CONTROLFILE_SECONDS="3600", RETENTION_SPFILE_SECONDS="keep")
    assert "s.completion_time < sysdate - 7200/86400" in asked
    assert "(p.tag = 'DBOPS_CTL' or instr(p.handle, '/bk/autobackup_') = 1) and s.completion_time < sysdate - 3600/86400" in asked
    assert "DBOPS_SPFILE" not in asked and not [line for line in told.splitlines() if "COMPLETED BEFORE" in line]


def test_the_archived_logs_job_removes_its_own_backups_of_them(tmp_path):
    told, asked, _said = _run(tmp_path, "oracle_rman_archivelog.sh", "OWN 12\n")
    assert _deleted(told) == ["DELETE NOPROMPT BACKUPSET 12;"] and "p.tag = 'DBOPS_ARCH' and s.completion_time < sysdate - 14" in asked


def test_a_set_is_looked_at_before_it_is_removed_and_a_hundred_go_in_a_command(tmp_path):
    """One whose piece somebody took off the disk is then a record to remove; RMAN refuses to delete it otherwise."""
    told, _asked, _said = _run(tmp_path, "oracle_rman_archivelog.sh", "".join(f"OWN {n}\n" for n in range(1, 251)))
    lines = [line for line in told.splitlines() if "BACKUPSET" in line]
    assert [line.split(" BACKUPSET")[0] for line in lines] == ["CROSSCHECK"] * 3 + ["DELETE NOPROMPT"] * 3
    assert [line.count(",") + 1 for line in lines] == [100, 100, 50] * 2


@pytest.mark.parametrize("script", ["oracle_rman_database.sh", "oracle_rman_archivelog.sh"])
@pytest.mark.parametrize("policy, how, refused", [("TO APPLIED ON ALL STANDBY", "apply", True), ("TO BACKED UP 1 TIMES TO DISK", "apply", False),
                                                   ("", "apply", False), ("TO APPLIED ON ALL STANDBY", "skip", False)])
def test_apply_never_replaces_a_policy_that_keeps_logs_for_a_standby(tmp_path, script, policy, how, refused):
    text = (SCRIPTS / script).read_text(encoding="utf-8")
    block = _between(text, "# What a standby still needs is kept", "\nrman_out=")
    run = "\n".join(["die() { echo \"DIE $*\"; exit 3; }", f"run_rman() {{ cat >/dev/null; echo {shlex.quote(policy)}; }}", "sid_export=''; oracle_sid=ORCL",
                     f"rman_configure={how}", block, "echo went on"])
    path = tmp_path / "policy.sh"
    path.write_text(run + "\n", encoding="utf-8", newline="\n")
    done = subprocess.run([BASH, path.as_posix()], capture_output=True, text=True, timeout=60)
    assert ("State skip on this entry. Nothing was backed up." in done.stdout) is refused and ("went on" in done.stdout) is not refused


@pytest.mark.parametrize("script", ["oracle_rman_database.sh", "oracle_rman_archivelog.sh"])
def test_no_removal_of_backups_is_left_that_names_nobody(script):
    text = "\n".join(line for line in (SCRIPTS / script).read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("#"))
    for sweeping in ("DELETE NOPROMPT OBSOLETE", "DELETE NOPROMPT BACKUP ", "EXPIRED BACKUP;", "CROSSCHECK BACKUP;"):
        assert sweeping not in text, sweeping
