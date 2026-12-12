"""Oracle undo that failed a query (ORA-01555) or a write (ORA-30036), or is about to, is found.

The operator, 2026-12-10: compare dbabrain with the well-known DB metrics and SRE practice and build
what is missing. "Snapshot too old" and "unable to extend segment in undo tablespace" are the two
errors automatic undo exists to prevent; v$undostat records both, and the margin between the longest
query and the undo kept, every 10 minutes. Every Oracle health check reads it; dbabrain read nothing.

UNDO_HEALTH reads the last 24 hours. Checked on the 23ai lab (2026-12-11) with v$undostat replaced by
made-up intervals from dual (read only): ORA-01555s WARNING, an ORA-30036 CRITICAL, a query outrunning
the retention WARNING, and errors 30 hours old left out; the lab itself clean.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from conftest import present_copies

ROOT = Path(__file__).resolve().parents[2]
SQL = ROOT / "dbabrain" / "metrics" / "collectors" / "oracle" / "120_oracle_undo_health.sql"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"


def _definition(path: Path = CATALOGUE) -> dict:
    return next(m for m in json.loads(path.read_text(encoding="utf-8"))["metrics"]
                if m["metric_code"] == "UNDO_HEALTH")


def _sql() -> str:
    statement = "\n".join(line for line in SQL.read_text(encoding="utf-8").splitlines()
                          if not line.lstrip().startswith("--"))
    return re.sub(r"\s+", " ", statement)


def test_it_reads_oracle_10g_and_later_and_leaves_8i_rollback_segments_alone():
    assert _definition()["variants"] == [
        {"db_type": "oracle", "min_major_version": 10, "name": "oracle_10g_plus",
         "file": "oracle/120_oracle_undo_health.sql",
         "sql_settings": {"window_hours": 24}}]
    assert SQL.is_file()
    assert _definition(ROOT / "data" / "metric_definitions.example.json") == _definition()
    for copy in present_copies(ROOT / "data" / "metric_definitions.json"):
        assert _definition(copy) == _definition()


def test_a_failed_write_is_critical_and_a_failed_query_a_warning():
    sql = _sql()
    assert "CASE WHEN c.no_space > 0 THEN 'CRITICAL' ELSE 'OK' END" in sql, "ORA-30036: writes failing"
    assert "CASE WHEN c.snapshot_too_old > 0 THEN 'WARNING' ELSE 'OK' END" in sql, "ORA-01555"


def test_a_query_outrunning_the_undo_kept_is_a_warning_before_it_fails():
    sql = _sql()
    assert "SUM(CASE WHEN u.maxquerylen > u.tuned_undoretention THEN 1 ELSE 0 END)" in sql
    assert "CASE WHEN c.short_intervals > 0 THEN 'WARNING' ELSE 'OK' END" in sql


def test_only_the_last_24_hours_count_and_the_window_is_a_param():
    sql = _sql()
    assert "WITH params AS ( SELECT 24 AS window_hours FROM dual )" in sql, "one a line in the file: sql_settings window_hours"
    assert "WHERE u.end_time > SYSDATE - p.window_hours / 24" in sql


def test_manual_undo_says_there_is_nothing_to_read():
    sql = _sql()
    assert sql.count("WHERE c.undo_management = 'AUTO'") == 3
    assert "WHERE NVL(c.undo_management, 'MANUAL') <> 'AUTO'" in sql
