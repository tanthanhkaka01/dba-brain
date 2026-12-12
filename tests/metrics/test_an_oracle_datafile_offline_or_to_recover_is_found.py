"""An Oracle datafile that needs recovery, is offline, or was left in backup mode is found.

INSTANCE_STATUS and DATABASE_STATUS read OPEN while a file of the database is missing from it: a file taken
offline by a media error, or restored and never recovered, is data nobody can reach. And a user-managed hot
backup that died between BEGIN BACKUP and END BACKUP leaves the file in backup mode: whole blocks to redo
for every change, and no clean shutdown. Gap 1 of audits/20261211_audit_metrics_oracle_gap.md:
ORACLE_DATAFILE_STATUS reads `v$datafile`, `v$recover_file` and `v$backup`, in one file from 8i to 26ai.
"""

from __future__ import annotations

import re
from pathlib import Path

from dbabrain.lib.target_profile import TargetProfile, select_variant
from dbabrain.metrics.definitions import load_metric_definitions

ROOT = Path(__file__).resolve().parents[2]
SQL = ROOT / "dbabrain" / "metrics" / "collectors" / "oracle" / "122_oracle_datafile_status.sql"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"


def _code() -> str:
    lines = [line for line in SQL.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("--")]
    return re.sub(r"\s+", " ", " ".join(lines))


def test_one_file_runs_on_every_release_from_8i():
    metric = next(m for m in load_metric_definitions(CATALOGUE) if m.metric_code == "ORACLE_DATAFILE_STATUS")
    for major in (8, 9, 11, 19, 23):
        assert select_variant(metric.variants, TargetProfile(db_type="oracle", major_version=major)).path == SQL


def test_a_file_to_recover_is_critical_and_an_offline_one_too_unless_its_tablespace_was_taken_offline():
    code = _code()
    assert ("DECODE(d.status, 'RECOVER', 'CRITICAL', 'SYSOFF', 'CRITICAL', "
            "'OFFLINE', DECODE(t.status, 'OFFLINE', 'WARNING', 'CRITICAL'), 'WARNING') AS status") in code
    assert "WHERE d.status NOT IN ('ONLINE', 'SYSTEM')" in code


def test_oracle_s_own_recovery_list_is_critical_with_its_error():
    code = _code()
    assert "FROM v$recover_file r, v$datafile d" in code
    assert "'recover:' || NVL(d.name, TO_CHAR(r.file#)), NVL(r.error, 'RECOVER'), 'status', 'CRITICAL'" in code


def test_a_file_left_in_backup_mode_is_a_warning():
    code = _code()
    assert "'backup_mode:' || NVL(d.name, TO_CHAR(b.file#)), 'ACTIVE', 'status', 'WARNING'" in code
    assert "WHERE b.status = 'ACTIVE'" in code


def test_an_answer_with_nothing_wrong_is_still_one_row():
    assert "SELECT 'datafiles', TO_CHAR(a.files), 'files', 'OK'," in _code()


def test_its_counts_come_from_inline_views_8i_accepts():
    """8i refused a scalar subquery beside COUNT(*) with ORA-00937 on the first run (1.235 / 1.236, 2026-12-11)."""
    code = _code()
    assert "(SELECT COUNT(*) FROM v$recover_file) ||" not in code
    assert "(SELECT COUNT(*) AS files FROM v$recover_file) r" in code
