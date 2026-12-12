"""ORACLE_BACKUP_HEALTH ages the database backup by its datafiles and grades the FRA on what Oracle cannot free.

Two findings of audits/20261211_audit_metrics_oracle_gap.md, section 4, in `201_oracle_backup_health.sh`:

* `db_backup_age` read `v$backup_set` types D and I. Controlfile and spfile autobackups are type D, and with
  CONTROLFILE AUTOBACKUP ON one follows every archivelog backup, so the "database backup" read minutes old
  for ever while no datafile had been backed up. It reads `v$backup_datafile` with `file# > 0`, as BACKUP_AGE
  (005) has since it learnt the same thing.
* the FRA was graded on space used, reclaimable files included. The recovery area is meant to fill: Oracle
  deletes reclaimable files when it needs the room, so a healthy FRA keeping obsolete backups read CRITICAL.
  It is graded on used - reclaimable, at 85 / 95 like LOG_FILE_SPACE's 007, numbers stated in the metric's
  collector_env.

The script runs here for real, under bash, against a fake ``docker`` that answers as sqlplus and rman would.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "dbabrain" / "metrics" / "collectors" / "oracle" / "201_oracle_backup_health.sh"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"
BASH = shutil.which("bash")

FAKE_DOCKER = """docker() {
    case "$1" in
        info|inspect) return 0 ;;
        exec)
            if printf '%s' "$*" | grep -q rman; then
                cat >/dev/null
                printf 'CONFIGURE RETENTION POLICY TO REDUNDANCY 1;\\nCONFIGURE CONTROLFILE AUTOBACKUP ON;\\nno obsolete backups found\\n'
            else
                cat >/dev/null
                printf 'DBROW|READ WRITE|PRIMARY|ARCHIVELOG|YES|LAB\\n'
                printf 'FRA|%s|10240|%s\\n' "$FAKE_FRA_UNRECLAIMABLE" "$FAKE_FRA_GROSS"
                printf 'DBBK|2026-12-01 01:00|%s\\n' "$FAKE_DB_AGE"
                printf 'ARCHBK|2026-12-11 01:00|1\\nCTLBK|2026-12-11 01:00|1\\nEXPBK|0\\nEXPARCH|0\\n'
            fi ;;
    esac
}
"""


def _run(tmp_path: Path, **env) -> dict[str, dict]:
    environment = {**os.environ, "DOCKER_CONTAINER": "oracle_lab", **env}
    # A file per run: one test runs the script three times.
    runnable = tmp_path / f"collector_{len(list(tmp_path.glob('collector_*.sh')))}.sh"
    runnable.write_bytes(FAKE_DOCKER.encode() + SCRIPT.read_bytes().replace(b"\r\n", b"\n"))
    out = subprocess.run([BASH, str(runnable)], capture_output=True, env=environment, timeout=60)
    return {row["metric_item"]: row for row in json.loads(out.stdout.decode("utf-8"))}


def test_the_database_backup_is_the_newest_datafile_backup_not_an_autobackup():
    text = SCRIPT.read_text(encoding="utf-8")
    assert "from v$backup_datafile where file# > 0;" in text
    assert "from v$backup_set where backup_type in ('D','I')" not in text


def test_the_fra_query_reads_what_oracle_cannot_free():
    assert "round((space_used-space_reclaimable)/nullif(space_limit,0)*100,1)" in SCRIPT.read_text(encoding="utf-8")


def test_its_fra_numbers_are_stated_in_the_definition():
    metric = next(m for m in json.loads(CATALOGUE.read_text(encoding="utf-8"))["metrics"]
                  if m["metric_code"] == "ORACLE_BACKUP_HEALTH")
    assert metric["collector_env"] == {"ORACLE_FRA_WARN_PCT": 85, "ORACLE_FRA_CRIT_PCT": 95}


@pytest.mark.skipif(BASH is None, reason="needs bash")
def test_a_full_but_reclaimable_fra_is_ok_and_says_both_figures(tmp_path):
    rows = _run(tmp_path, FAKE_FRA_UNRECLAIMABLE="40", FAKE_FRA_GROSS="99", FAKE_DB_AGE="10")

    assert rows["fra_pct"]["status"] == "OK"
    assert "40% unreclaimable (99% used" in rows["fra_pct"]["message"]


@pytest.mark.skipif(BASH is None, reason="needs bash")
def test_an_fra_oracle_cannot_free_is_graded_at_the_stated_numbers(tmp_path):
    assert _run(tmp_path, FAKE_FRA_UNRECLAIMABLE="96", FAKE_FRA_GROSS="99", FAKE_DB_AGE="10")["fra_pct"]["status"] == "CRITICAL"
    assert _run(tmp_path, FAKE_FRA_UNRECLAIMABLE="86", FAKE_FRA_GROSS="99", FAKE_DB_AGE="10")["fra_pct"]["status"] == "WARNING"
    stated = _run(tmp_path, FAKE_FRA_UNRECLAIMABLE="86", FAKE_FRA_GROSS="99", FAKE_DB_AGE="10",
                  ORACLE_FRA_WARN_PCT="90", ORACLE_FRA_CRIT_PCT="98")
    assert stated["fra_pct"]["status"] == "OK"


@pytest.mark.skipif(BASH is None, reason="needs bash")
def test_an_old_datafile_backup_is_critical_whatever_the_autobackups_say(tmp_path):
    rows = _run(tmp_path, FAKE_FRA_UNRECLAIMABLE="10", FAKE_FRA_GROSS="20", FAKE_DB_AGE="240")

    assert rows["db_backup_age"]["status"] == "CRITICAL"
    assert rows["controlfile_backup_age"]["status"] == "OK"
