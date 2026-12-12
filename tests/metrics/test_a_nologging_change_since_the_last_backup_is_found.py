"""A datafile changed by a NOLOGGING operation after its newest backup is found.

A direct-path load or a rebuild with NOLOGGING writes no redo for its blocks: restored from a backup older
than that, and rolled forward, those blocks are corrupt (ORA-01578 / ORA-26040), and on a standby they are
corrupt at once. Oracle keeps the time per file (`v$datafile.unrecoverable_time`); RMAN's REPORT
UNRECOVERABLE compares it with the file's last backup. Gap 3 of audits/20261211_audit_metrics_oracle_gap.md.

The 8i estate is backed up by export, which the control file does not record: there the finding is
LOGGING (reported, not graded) rather than a warning nobody can clear. From 10g `force_logging` is read too,
WARNING only where a standby destination makes NOLOGGING break it.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from dbabrain.lib.target_profile import TargetProfile, select_variant
from dbabrain.metrics.definitions import load_metric_definitions

ROOT = Path(__file__).resolve().parents[2]
ORACLE = ROOT / "dbabrain" / "metrics" / "collectors" / "oracle"
MODERN = ORACLE / "124_oracle_unrecoverable_datafiles.sql"
LEGACY = ORACLE / "legacy_8i" / "124_oracle_unrecoverable_datafiles.sql"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"


def _code(path: Path) -> str:
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("--")]
    return re.sub(r"\s+", " ", " ".join(lines))


@pytest.mark.parametrize("major, path", [(8, LEGACY), (9, LEGACY), (10, MODERN), (19, MODERN)])
def test_each_release_runs_the_file_its_views_allow(major, path):
    metric = next(m for m in load_metric_definitions(CATALOGUE) if m.metric_code == "ORACLE_UNRECOVERABLE_DATAFILES")
    assert select_variant(metric.variants, TargetProfile(db_type="oracle", major_version=major)).path == path


def test_a_change_after_the_newest_backup_warns_and_with_no_rman_backup_at_all_is_only_reported():
    modern, legacy = _code(MODERN), _code(LEGACY)
    assert "WHERE f.last_backup IS NULL OR f.unrecoverable_time > f.last_backup" in modern
    assert "CASE WHEN r.backups = 0 THEN 'LOGGING' ELSE 'WARNING' END AS status" in modern
    assert "AND (b.last_backup IS NULL OR d.unrecoverable_time > b.last_backup)" in legacy
    assert "DECODE(r.backups, 0, 'LOGGING', 'WARNING') AS status" in legacy


def test_force_logging_off_warns_only_where_a_standby_needs_it():
    modern = _code(MODERN)
    assert ("CASE WHEN d.force_logging = 'YES' THEN 'OK' WHEN s.standby_dests > 0 THEN 'WARNING' "
            "ELSE 'LOGGING' END") in modern
    assert "force_logging" not in _code(LEGACY)  # 9.2 on: not read on 8i and 9i


def test_the_8i_count_row_takes_its_counts_from_inline_views():
    """8i refused a scalar subquery beside COUNT(*) (ORA-00937) on the first run on 1.235 / 1.236, 2026-12-11."""
    code = (ORACLE / "legacy_8i" / "124_oracle_unrecoverable_datafiles.sql").read_text(encoding="utf-8")
    assert "|| (SELECT COUNT(*) FROM v$backup_datafile" not in code
    assert "(SELECT COUNT(*) AS backups FROM v$backup_datafile WHERE file# > 0) r" in code
