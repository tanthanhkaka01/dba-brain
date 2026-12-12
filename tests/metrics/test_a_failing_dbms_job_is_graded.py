"""A DBMS_JOB job that keeps failing is graded, on 8i as from 10g; one switched off by hand is not.

JOB_FAILED read DBMS_SCHEDULER only, from 10g: on the 8i instances it had no variant, and a DBMS_JOB failing
every night paged nobody - SQL_AGENT_JOB_INVENTORY listed its failure count at OK. Gap 4 of
audits/20261211_audit_metrics_oracle_gap.md. `dba_jobs.failures` is the consecutive failures since the last
success; after 16 Oracle marks the job broken and stops running it.

* failures above 0 - WARNING, broken or not (Enterprise Manager's Failed / Broken Job Count, W > 0);
* broken with no failures - LOGGING: DBMS_JOB.BROKEN is how a DBMS_JOB is switched off by hand, and a
  warning nobody can clear but by deleting the job would teach its reader to ignore it.
"""

from __future__ import annotations

import re
from pathlib import Path

from dbabrain.lib.target_profile import TargetProfile, select_variant
from dbabrain.metrics.definitions import load_metric_definitions

ROOT = Path(__file__).resolve().parents[2]
ORACLE = ROOT / "dbabrain" / "metrics" / "collectors" / "oracle"
LEGACY = ORACLE / "legacy_8i" / "010_oracle_dbms_job_failed.sql"
MODERN = ORACLE / "010_oracle_scheduler_failed_jobs.sql"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"


def _code(path: Path) -> str:
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("--")]
    return re.sub(r"\s+", " ", " ".join(lines))


def test_8i_and_9i_run_the_dbms_job_file():
    metric = next(m for m in load_metric_definitions(CATALOGUE) if m.metric_code == "JOB_FAILED")
    oracle = [v for v in metric.variants if v.db_type == "oracle"]
    for major in (8, 9):
        assert select_variant(oracle, TargetProfile(db_type="oracle", major_version=major)).path == LEGACY
    assert select_variant(oracle, TargetProfile(db_type="oracle", major_version=19)).path == MODERN


def test_a_failing_job_warns_and_one_broken_by_hand_is_only_reported():
    legacy, modern = _code(LEGACY), _code(MODERN)
    assert "DECODE(SIGN(NVL(j.failures, 0)), 1, 'WARNING', 'LOGGING') AS status" in legacy
    assert "CASE WHEN NVL(j.failures, 0) > 0 THEN 'WARNING' ELSE 'LOGGING' END" in modern
    for code in (legacy, modern):
        assert "WHERE (NVL(j.failures, 0) > 0 OR j.broken = 'Y')" in code
        assert "broken by hand: switched off" in code


def test_the_8i_file_answers_when_nothing_fails():
    assert "SELECT 'dbms_job', '0', 'consecutive_failures', 'OK'," in _code(LEGACY)
