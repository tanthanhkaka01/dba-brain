"""Grades that were of the wrong thing, and rights that were looked at one step deep (2.10.0.19, .21, .22, .23).

Each was made on purpose, the old file beside the new one - Oracle 26ai, SQL Server 2022, PostgreSQL 13, 16 and 18 in a lab -
and the SQL Server files were run old and new on 20 servers, two 8i files on two production 8i. What was wrong:

* an expired certificate was CRITICAL for as long as it was kept, though Microsoft states that old backups still restore and
  TDE goes on: two had been red on two servers since 2024;
* tempdb was held to the size its files have now, not to what they may grow to;
* a SHUTDOWN somebody typed read as a crash; an idle Oracle as one with a query of half an hour; a log switch as a broken standby;
* who holds DBA, or may read the server's files, through a role of one's own was in no list;
* a login that sees its own sessions alone made a busy server read as an idle one.

What only a server answers is held here by the words of the files.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from dbabrain.lib.rights_gaps import rights_gap

COLLECTORS = Path(__file__).resolve().parents[2] / "dbabrain" / "metrics" / "collectors"


def _code(name: str) -> str:
    text = (COLLECTORS / name).read_text(encoding="utf-8")
    return re.sub(r"\s+", " ", " ".join(line.split("--", 1)[0] for line in text.splitlines()))


# ------------------------------------------------------------------------------------- a login that sees itself alone

@pytest.mark.parametrize(("name", "right"), [
    ("sqlserver/003_sqlserver_connections.sql", "VIEW SERVER STATE"),
    ("sqlserver/legacy_2008r2/003_sqlserver_connections.sql", "VIEW SERVER STATE"),
    ("postgresql/003_postgresql_connections.sql", "membership in pg_read_all_stats"),
])
def test_a_login_that_sees_its_own_sessions_alone_is_a_warning_that_a_trial_lists_as_a_right_to_grant(name, right):
    code = _code(name)
    [said] = re.findall(r"'((?:VIEW SERVER STATE permission denied|must be superuser)[^']*)'", code)

    assert "'sees_other_sessions'" in code and "'WARNING'" in code
    assert rights_gap(said) == right, "collect --test-run ends with it"


def test_the_row_is_there_only_where_the_right_is_not():
    code = _code("sqlserver/003_sqlserver_connections.sql")
    # 2022 has a narrower right that is enough; before it the name answers NULL.
    assert ("WHERE ISNULL(HAS_PERMS_BY_NAME(NULL, NULL, 'VIEW SERVER STATE'), 0) = 0 "
            "AND ISNULL(HAS_PERMS_BY_NAME(NULL, NULL, 'VIEW SERVER PERFORMANCE STATE'), 0) = 0") in code
    assert "WHERE NOT pg_has_role(current_user, 'pg_read_all_stats', 'usage')" in _code("postgresql/003_postgresql_connections.sql")


# ------------------------------------------------------------------------------------- Oracle

def test_a_job_slave_that_waits_is_no_long_query():
    assert "WHERE s.type = 'USER' AND s.username IS NOT NULL AND s.status = 'ACTIVE'" in _code("oracle/004_oracle_long_running_queries.sql")


def test_a_bigfile_with_no_maxsize_says_that_the_disk_is_its_limit():
    code = _code("oracle/006_oracle_data_file_space.sql")
    assert "df.autoextensible = 'YES' AND df.maxblocks >= 4294967293 THEN 1" in code and "', limit=the disk (a bigfile with no MAXSIZE" in code


@pytest.mark.parametrize("name", ["oracle/007_oracle_archive_log_space.sql", "oracle/110_oracle_archive_dest.sql",
                                  "oracle/legacy_8i/110_oracle_archive_dest.sql"])
def test_a_destination_that_stands_by_or_was_switched_off_is_no_failure_on_any_release(name):
    code = _code(name)
    states = re.search(r"WHEN status IN \(([^)]*'ALTERNATE')\) THEN 'OK'", code)
    assert states and {"'INACTIVE'", "'DEFERRED'"} <= set(re.findall(r"'\w+'", states.group(1)))
    assert "ELSE 'CRITICAL'" in code


def test_a_gap_is_graded_by_who_must_mend_it():
    code = _code("oracle/011_oracle_dataguard_health.sql")
    assert "IN ('NO GAP', 'LOG SWITCH GAP') THEN 'OK'" in code
    assert "ads.gap_status IN ('RESOLVABLE GAP', 'LOCALLY UNRESOLVABLE GAP') THEN 'WARNING'" in code
    assert "'UNRESOLVABLE GAP'" not in code, "it falls to the CRITICAL of every other state"


def test_a_standby_that_knows_no_lag_is_a_warning_and_a_primary_is_not():
    code = _code("oracle/011_oracle_dataguard_health.sql")
    assert "WHEN s.value IS NULL AND s.datum_time IS NULL AND r.database_role LIKE '%STANDBY%' THEN 'WARNING'" in code


@pytest.mark.parametrize("name", ["oracle/061_oracle_user_permissions.sql", "oracle/061_oracle_user_permissions_11g.sql"])
def test_dba_through_a_role_and_what_public_holds_are_findings(name):
    code = _code(name)
    assert "START WITH granted_role = 'DBA' CONNECT BY PRIOR grantee = granted_role" in code
    assert "START WITH granted_role IN (SELECT grantee FROM strong) CONNECT BY PRIOR grantee = granted_role" in code
    assert "CASE WHEN a.dba <> 'no' OR a.strong <> 'no' THEN 'WARNING' ELSE 'OK' END" in code
    assert "WHERE sp.grantee = 'PUBLIC'" in code and "WHERE rp.grantee = 'PUBLIC'" in code
    assert "CONNECT_BY_ROOT" not in code, "9i does not know it"


def test_who_holds_the_database_through_a_role_is_a_row_that_names_the_role():
    new, old = _code("oracle/132_oracle_privileged_access.sql"), _code("oracle/legacy_8i/132_oracle_privileged_access.sql")
    assert "' | through=' || MIN(c.through)" in new and "WHERE c.steps > 1" in new
    assert "AND granted_role NOT IN (SELECT name FROM privileged_role)) c" in new, "not once more under each role DBA holds"
    assert "' | through=' || c.through" in old and "CONNECT BY" not in old, "8i: ORA-01437 over a view that joins"


def test_a_postgresql_role_in_a_role_is_followed_and_a_superuser_stands_under_that_alone():
    code = _code("postgresql/" + next((COLLECTORS / "postgresql").glob("091_*.sql")).name)
    assert "NOT r.rolsuper AND pg_has_role(r.oid, g.oid, 'MEMBER')" in code and "' | through=' || g.through" in code


# ------------------------------------------------------------------------------------- SQL Server

def test_tempdb_is_held_to_what_its_files_may_grow_to():
    code = _code("sqlserver/008_sqlserver_tempdb_space.sql")
    assert "s.used_mb * 100.0 / NULLIF(s.total_mb + g.growable_mb, 0) AS used_pct" in code
    assert "WHEN f.growth = 0 THEN 0" in code and "CROSS APPLY sys.dm_os_volume_stats(2, f.file_id) AS vs" in code
    assert "CASE WHEN v.files_may_take_mb < v.room_mb THEN v.files_may_take_mb ELSE v.room_mb END" in code
    # 2008 R2 before its first service pack has no such function: there CRITICAL is left to files that cannot grow.
    legacy = _code("sqlserver/legacy_2008r2/008_sqlserver_tempdb_space.sql")
    assert "dm_os_volume_stats" not in legacy and "AND x.files_that_grow = 0 THEN 'CRITICAL'" in legacy


def test_a_certificate_is_graded_by_what_its_expiry_stops():
    code = _code("sqlserver/059_sqlserver_certificate_expiry.sql")
    order = [code.index(part) for part in ("WHEN c.expiry >= DATEADD(day, 30, GETDATE()) THEN 'OK'", "WHEN c.stops = 0 THEN 'LOGGING'",
                                           "WHEN c.expiry < GETDATE() THEN 'CRITICAL' ELSE 'WARNING'")]
    assert order == sorted(order)
    assert "SET used_by = N''backup encryption'', stops = 1" in code, "a new encrypted backup is what an expiry refuses"
    assert "CASE WHEN u.used_by <> N'TDE' THEN 1 ELSE 0 END" in code, "TDE goes on"
    assert "expiry < GETDATE() AND stops = 1) THEN 'CRITICAL'" in code, "the summary is of the same"


def test_a_shutdown_somebody_typed_is_no_crash_and_names_who():
    code = _code("sqlserver/116_sqlserver_instance_restart.sql")
    assert "'stop', N'Server shut down by'" in code and "xp_readerrorlog @n, 1, @txt, NULL, @stop_from, @stop_to" in code
    assert code.count("'stop', N'") == 3, "each of the three lines a stop writes"


def test_a_run_that_was_cut_short_is_never_the_plan_another_is_held_to():
    code = _code("sqlserver/023_sqlserver_query_store_query_issues.sql")
    assert "AND rs.last_execution_time >= @base_from_utc AND rs.execution_type = 0" in code
    assert "FROM #qs_raw WHERE execution_type = 0" in code and "FROM finished_agg p2" in code
    recent = code[code.index("recent_agg AS"):code.index("recent_vs_best AS")]
    assert "execution_type" not in recent, "a timeout is a finding still"


def test_a_secondary_that_captures_its_own_queries_is_as_it_should_be():
    assert "NOT IN ('READ_WRITE', 'READ_CAPTURE_SECONDARY') THEN 'WARNING'" in _code(
        "sqlserver/" + next((COLLECTORS / "sqlserver").glob("070_*.sql")).name)


def test_a_key_has_the_end_it_will_meet_first():
    code = _code("sqlserver/112_sqlserver_key_exhaustion.sql")
    assert "c.column_max < q.limit_value" in code, "a bigint sequence that feeds an int column"
    assert "WHEN k.climbs = 1 AND k.last_value < 0 AND k.seed >= 0 THEN 0" in code, "reseeded below zero, it climbs back to 0"
    assert "WHEN k.climbs = 1 AND k.last_value < k.seed THEN k.last_value ELSE k.seed END AS start_value" in code, (
        "a table emptied and reseeded to 0 is at its beginning: read as full it was CRITICAL on a production database")


def test_the_key_file_is_light_on_a_database_of_fifteen_thousand_sequences():
    """The first writing ran past 45 seconds on six ERP servers: the view was read again in every join, and each sequence's
    references asked of a view that cannot be sought by them."""
    code = _code("sqlserver/112_sqlserver_key_exhaustion.sql")
    assert code.count("FROM sys.sequences") == 1
    assert "sys.sql_expression_dependencies" not in code
    assert "JOIN sys.sql_dependencies AS d ON d.referenced_major_id = q.object_id WHERE q.climbs = 1 AND q.current_value <= 2147483647" in code
    # Pieces of N'' alone are joined as nvarchar(4000), and the end of the statement was cut off unsaid.
    assert "SET @sql = CAST(N'' AS nvarchar(max)) + N'" in code
