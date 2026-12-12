"""A database setting that hides a damaged page, or loses committed transactions, is found.

The operator, 2026-12-10: compare dbabrain with the well-known DB metrics and SRE practice and build
what is missing. sp_Blitz grades page verify, AUTO_CLOSE, AUTO_SHRINK and TRUSTWORTHY on every SQL
Server; every PostgreSQL checklist reads fsync, full_page_writes and synchronous_commit after a crash
that lost data; Oracle's own health checks read db_block_checksum. dbabrain printed page_verify and
auto_shrink at OK in DATABASE_STATUS's message and compared them with nothing.

DATABASE_SAFETY_SETTINGS grades them. Its first runs (2026-12-11) found five production databases
still on TORN_PAGE_DETECTION - a SQL Server 2000 upgrade nobody finished - one with AUTO_CLOSE on,
and both Oracle 8i databases without block checksums.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from conftest import present_copies

ROOT = Path(__file__).resolve().parents[2]
COLLECTORS = ROOT / "dbabrain" / "metrics" / "collectors"
SQLSERVER = COLLECTORS / "sqlserver" / "113_sqlserver_database_safety_settings.sql"
POSTGRESQL = COLLECTORS / "postgresql" / "080_postgresql_durability_settings.sql"
ORACLE = COLLECTORS / "oracle" / "117_oracle_durability_settings.sql"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"


def _definition(path: Path = CATALOGUE) -> dict:
    return next(m for m in json.loads(path.read_text(encoding="utf-8"))["metrics"]
                if m["metric_code"] == "DATABASE_SAFETY_SETTINGS")


def _sql(path: Path) -> str:
    """The statement without its comments, which name the very words the checks look for."""
    return "\n".join(line for line in path.read_text(encoding="utf-8").splitlines()
                     if not line.lstrip().startswith("--"))


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def test_it_reads_sql_server_postgresql_and_oracle_and_each_file_exists():
    variants = {v["db_type"]: v["file"] for v in _definition()["variants"]}
    assert variants == {
        "sqlserver": "sqlserver/113_sqlserver_database_safety_settings.sql",
        "postgresql": "postgresql/080_postgresql_durability_settings.sql",
        "oracle": "oracle/117_oracle_durability_settings.sql",
    }
    assert all((COLLECTORS / f).is_file() for f in variants.values())
    assert _definition(ROOT / "data" / "metric_definitions.example.json") == _definition()
    for copy in present_copies(ROOT / "data" / "metric_definitions.json"):
        assert _definition(copy) == _definition()
    assert set(_definition()["report_policy"]["action_by_db_type"]) == set(variants)


def test_sql_server_grades_no_page_verify_critical_and_the_other_options_warning():
    sql = _flat(_sql(SQLSERVER))
    assert "WHEN d.page_verify_option_desc = 'NONE' THEN 2" in sql, "NONE: damage is read back as data"
    assert "d.page_verify_option_desc <> 'CHECKSUM'" in sql, "TORN_PAGE_DETECTION sees a torn write only"
    for option in ("is_auto_close_on = 1", "is_auto_shrink_on = 1", "is_trustworthy_on = 1 AND d.name <> 'msdb'"):
        assert sql.count(option) >= 2, f"{option} is both counted and graded"


def test_sql_server_says_it_read_a_clean_instance_and_leaves_snapshots_out():
    sql = _flat(_sql(SQLSERVER))
    assert "N'databases' AS nvarchar(256)) AS metric_item" in sql, "one summary row always"
    assert "WHERE findings > 0" in sql, "a database is listed only for a finding"
    assert "d.source_database_id IS NULL" in sql, "a snapshot inherits its source's options"
    assert "SUSER_SNAME(d.owner_sid)" in sql, "a TRUSTWORTHY database's owner is named"


def test_the_sql_server_file_runs_on_2008_r2():
    sql = _sql(SQLSERVER).upper()
    assert "CONCAT(" not in sql and "IIF(" not in sql and "STRING_AGG" not in sql


def test_postgresql_grades_what_loses_data_critical_and_what_loses_commits_warning():
    sql = _flat(_sql(POSTGRESQL))
    assert "WHEN s.name IN ('fsync', 'full_page_writes') AND s.setting = 'off' THEN 'CRITICAL'" in sql
    assert "WHEN s.name = 'zero_damaged_pages' AND s.setting = 'on' THEN 'CRITICAL'" in sql
    assert "WHEN s.name = 'ignore_checksum_failure' AND s.setting = 'on' THEN 'WARNING'" in sql
    assert "WHEN s.name = 'synchronous_commit' AND (s.setting = 'off' OR o.turned_off > 0) THEN 'WARNING'" in sql
    assert "pg_db_role_setting" in sql, "a database or role that turns synchronous_commit off loses commits too"
    assert "'data_checksums'" in sql and "data_checksums' AND" not in sql, "how initdb made it: reported only"


def test_oracle_grades_no_block_checksum_and_a_commit_that_does_not_wait_in_one_file_from_8i():
    sql = _flat(_sql(ORACLE))
    assert "'db_block_checksum', DECODE(UPPER(p.value), 'FALSE', 'WARNING', 'OFF', 'WARNING', 'OK')" in sql
    assert "'commit_wait', DECODE(UPPER(p.value), 'NOWAIT', 'WARNING', 'OK')" in sql
    assert "'commit_write', DECODE(INSTR(UPPER(NVL(p.value, ' ')), 'NOWAIT'), 0, 'OK', 'WARNING')" in sql
    upper = sql.upper()
    assert " CASE " not in upper and not upper.lstrip().startswith("WITH"), "8i: DECODE, no CASE or WITH"
    variant = next(v for v in _definition()["variants"] if v["db_type"] == "oracle")
    assert variant["min_major_version"] == 0 and "max_major_version" not in variant
