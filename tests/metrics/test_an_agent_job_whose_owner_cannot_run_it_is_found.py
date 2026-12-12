"""An enabled SQL Agent job whose owner login was dropped, disabled or denied is found before it fails.

The operator, 2026-12-10: compare dbabrain with the well-known DB metrics and SRE practice and build
what is missing. Agent runs a job as its owner; when the person who made it leaves and the login is
cleaned up, the job fails at its next run ("Unable to determine if the owner ... has server access")
and the backup or maintenance it did stops. sp_Blitz asks who owns every job; dbabrain printed the
owner in SQL_AGENT_JOB_INVENTORY (logging only) and graded nothing.

Checked on the lab 100.118 (2026-12-11) with msdb's job table replaced by made-up jobs (read only): a
dropped owner's SID and a disabled login named WARNING; sa and a disabled job left out. On the 17
instances that answered: no broken owner; four read owners=skipped, their login lacking VIEW ANY
DEFINITION.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from conftest import present_copies

ROOT = Path(__file__).resolve().parents[2]
SQL = ROOT / "dbabrain" / "metrics" / "collectors" / "sqlserver" / "115_sqlserver_agent_job_owner.sql"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"


def _definition(path: Path = CATALOGUE) -> dict:
    return next(m for m in json.loads(path.read_text(encoding="utf-8"))["metrics"]
                if m["metric_code"] == "SQL_AGENT_JOB_OWNER")


def _sql() -> str:
    statement = "\n".join(line for line in SQL.read_text(encoding="utf-8").splitlines()
                          if not line.lstrip().startswith("--"))
    return re.sub(r"\s+", " ", statement)


def test_one_file_reads_every_sql_server_and_the_three_copies_agree():
    assert _definition()["variants"] == [
        {"db_type": "sqlserver", "min_major_version": 0, "name": "sqlserver_all",
         "file": "sqlserver/115_sqlserver_agent_job_owner.sql"}]
    assert _definition(ROOT / "data" / "metric_definitions.example.json") == _definition()
    for copy in present_copies(ROOT / "data" / "metric_definitions.json"):
        assert _definition(copy) == _definition()
    assert not re.search(r"\b(CONCAT|IIF)\s*\(", _sql()), "2008 R2 has neither"


def test_a_dropped_disabled_or_denied_owner_of_an_enabled_job_is_a_warning():
    sql = _sql()
    assert "WHEN p.principal_id IS NULL THEN N'login dropped'" in sql
    assert "sp.permission_name = N'CONNECT SQL' AND sp.state = 'D'" in sql
    assert "WHERE problem IS NOT NULL" in sql and "'WARNING' AS status" in sql
    assert "WHERE j.enabled = 1" in sql, "a disabled job does not run: left out"


def test_sa_disabled_is_not_a_broken_owner():
    assert "WHEN p.is_disabled = 1 AND p.sid <> 0x01 THEN N'login disabled'" in _sql()


def test_without_view_any_definition_the_grading_is_skipped_not_guessed():
    sql = _sql()
    assert "HAS_PERMS_BY_NAME(NULL, NULL, 'VIEW ANY DEFINITION') = 1" in sql
    assert "AND @can_see = 1" in sql
    assert "ELSE 'skipped' END" in sql


def test_the_summary_row_is_always_there_and_counts_jobs_owned_by_a_person_without_grading_them():
    sql = _sql()
    assert "SELECT N'job_owners'" in sql and "CASE WHEN COUNT(problem) > 0 THEN 'WARNING' ELSE 'OK' END" in sql
    assert "owned_by_a_person=" in sql and "ISNULL(SUM(CASE WHEN problem IS NULL AND person = 1" in sql
    assert "sysjobservers" not in sql, "a monitoring login is often refused it; the history is readable"
