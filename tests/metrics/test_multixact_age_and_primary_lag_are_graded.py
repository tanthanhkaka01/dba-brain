"""Multixact age is monitored alongside transaction-ID age, and primary replication lag is graded.

Item 1.136 addresses two integrity and replication gaps in PostgreSQL monitoring:

1. POSTGRES_XID_WRAPAROUND (056_postgresql_xid_wraparound.sql):
   PostgreSQL tracks transaction IDs (datfrozenxid) and multixact IDs (datminmxid) in separate
   32-bit cyclical spaces. If autovacuum cannot freeze either horizon in time, the postmaster halts
   the cluster in emergency shutdown to avoid wraparound data corruption. Previously, the collector
   evaluated only datfrozenxid, leaving multixact starvation completely unmonitored.
   Now, each connectable database reports two distinct rows (naming ":: xid" and ":: multixact" in
   metric_item), graded against autovacuum_freeze_max_age and autovacuum_multixact_freeze_max_age
   (re-graded 2026-12-11: WARNING past 110 % of them, CRITICAL at 1 billion or the failsafe age).

2. POSTGRES_REPLICATION (050_postgresql_replication.sql):
   Previously, the primary view only checked whether state = 'streaming' (emitting WARNING if not)
   and printed sent_lag_bytes in the message without grading it. Additionally, a primary without any
   connected standby raised a WARNING, which violated the fundamental house rule that "not
   configured is a state, not a failure".
   Now, the primary evaluates replay lag in bytes (pg_wal_lsn_diff(pg_current_wal_lsn(), replay_lsn))
   against approved thresholds (>= 1 GB CRITICAL, >= 100 MB WARNING, matching the standby's scale),
   reports sent_lsn and sent_lag_bytes alongside replay coordinates, safely guards pg_current_wal_lsn()
   against standby execution (where it throws a fatal recovery error), and reports standalone primaries
   as status OK.

These offline tests read the SQL text directly and hold the query contracts without requiring a live database.
"""

from __future__ import annotations

from pathlib import Path
import re

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
COLLECTORS = REPO_ROOT / "dbabrain" / "metrics" / "collectors"
XID_SQL_PATH = COLLECTORS / "postgresql" / "056_postgresql_xid_wraparound.sql"
REPL_SQL_PATH = COLLECTORS / "postgresql" / "050_postgresql_replication.sql"


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _code(sql: str) -> str:
    """The SQL without comment lines and with collapsed whitespace: the contract, not layout."""
    lines = [
        line.split("--", 1)[0]
        for line in sql.splitlines()
        if not line.lstrip().startswith("--")
    ]
    return re.sub(r"\s+", " ", " ".join(lines))


# --------------------------------------------------------------------------- #
# POSTGRES_XID_WRAPAROUND: 056_postgresql_xid_wraparound.sql
# --------------------------------------------------------------------------- #

def test_xid_wraparound_sql_checks_both_transaction_and_multixact_ages():
    """Both datfrozenxid and datminmxid are evaluated to detect wraparound risk."""
    code = _code(_text(XID_SQL_PATH))
    assert "age(datfrozenxid)" in code
    assert "mxid_age(datminmxid)" in code


def test_xid_wraparound_sql_reads_both_freeze_max_age_settings():
    """Settings autovacuum_freeze_max_age and autovacuum_multixact_freeze_max_age are both read."""
    code = _code(_text(XID_SQL_PATH))
    assert "current_setting('autovacuum_freeze_max_age')" in code
    assert "current_setting('autovacuum_multixact_freeze_max_age')" in code


def test_xid_wraparound_sql_names_age_type_in_metric_item():
    """Metric item names which age is reported so operators can distinguish xid from multixact."""
    code = _code(_text(XID_SQL_PATH))
    assert "::" in code
    assert "'xid'" in code
    assert "'multixact'" in code


def test_xid_wraparound_sql_declares_its_thresholds_once_in_the_params_cte():
    """The thresholds (audit 2026-12-11, D1) are one params line each, so sql_settings can state them."""
    code = _code(_text(XID_SQL_PATH))
    assert re.search(r"WITH\s+params\s+AS\s*\(", code, re.IGNORECASE)
    assert "110 AS warning_pct_of_freeze_max_age" in code
    assert "1000000000 AS critical_age" in code


def test_xid_wraparound_sql_warns_past_the_freeze_max_age_and_pages_far_from_it():
    """Past 110 % of the freeze max age is WARNING; 1 billion, or the failsafe age, is CRITICAL.

    75 % / 90 % of autovacuum_freeze_max_age paged where autovacuum only starts its forced vacuum.
    """
    code = _code(_text(XID_SQL_PATH))
    assert "WHEN r.current_age >= p.critical_age THEN 'CRITICAL'" in code
    assert "WHEN r.failsafe_age IS NOT NULL AND r.current_age >= r.failsafe_age THEN 'CRITICAL'" in code
    assert ("WHEN r.current_age >= r.max_freeze_age * p.warning_pct_of_freeze_max_age / 100.0 THEN 'WARNING'"
            in code)
    assert "ELSE 'OK'" in code
    assert "critical_ratio" not in code and "0.90" not in code


def test_the_failsafe_ages_are_read_where_the_version_has_them():
    """vacuum_failsafe_age is 14+: read with missing_ok, so 12 - 13 parse and grade without it."""
    code = _code(_text(XID_SQL_PATH))
    assert "current_setting('vacuum_failsafe_age', true)::bigint" in code
    assert "current_setting('vacuum_multixact_failsafe_age', true)::bigint" in code


def test_xid_wraparound_sql_message_carries_required_key_value_pairs():
    """The message contract requires age, freeze_max_age, and percent_consumed."""
    code = _code(_text(XID_SQL_PATH))
    for key in ("freeze_max_age=", "percent_consumed="):
        assert key in code, f"message must include {key}"
    # The key is each row's own label (`xid_age` or `mxid_age`) - seen on the .251 lab's 18.6.
    assert "r.age_label || '=' || r.current_age" in code
    assert "'xid_age' AS age_label" in code and "'mxid_age' AS age_label" in code


def test_xid_wraparound_sql_filters_connectable_databases():
    """datallowconn is enforced so template or non-connectable databases are excluded."""
    code = _code(_text(XID_SQL_PATH))
    assert "WHERE datallowconn" in code


# --------------------------------------------------------------------------- #
# POSTGRES_REPLICATION: 050_postgresql_replication.sql
# --------------------------------------------------------------------------- #

def test_primary_replication_grades_replay_lag_with_approved_thresholds():
    """Primary replay lag >= 1 GB is CRITICAL, >= 100 MB is WARNING."""
    code = _code(_text(REPL_SQL_PATH))
    assert "1073741824" in code  # 1 GB in bytes
    assert "104857600" in code   # 100 MB in bytes
    assert "pg_wal_lsn_diff(pg_current_wal_lsn(), replay_lsn)" in code


def test_primary_replication_guards_pg_current_wal_lsn_against_standby_execution():
    """On a standby, pg_current_wal_lsn() raises an error; it must be guarded by NOT pg_is_in_recovery()."""
    code = _code(_text(REPL_SQL_PATH))
    assert "NOT pg_is_in_recovery()" in code
    # Both in WHERE clause and guarded inside CASE
    assert re.search(r"CASE\s+WHEN\s+NOT\s+pg_is_in_recovery\(\)", code, re.IGNORECASE)


def test_primary_replication_message_names_sent_lsn_and_sent_lag_bytes():
    """Message on primary includes sent_lsn, sent_lag_bytes, replay_lsn, and replay_lag_bytes."""
    code = _code(_text(REPL_SQL_PATH))
    for field in ("sent_lsn=", "sent_lag_bytes=", "replay_lsn=", "replay_lag_bytes="):
        assert field in code, f"primary replication message must include {field}"


def test_primary_replication_reports_standalone_primary_as_ok():
    """A primary with no connected standby is a valid configuration, not an alerting failure - where none is
    expected. The count expected is the SQL's setting since 2.1.0 (expected_replica_count, rules R58)."""
    code = _code(_text(REPL_SQL_PATH))
    # OK when NOT pg_is_in_recovery(), no streaming replica exists and none is expected
    standalone_block = re.search(
        r"'replication'\s+AS\s+metric_item.*?NOT\s+EXISTS\s*\(\s*SELECT\s+1\s+FROM\s+pg_stat_replication\s*\)",
        code,
        re.IGNORECASE | re.DOTALL,
    )
    assert standalone_block is not None, "standalone primary block must exist"
    assert ("CASE WHEN p.expected_replica_count > 0 THEN 'CRITICAL' ELSE 'OK' END AS status"
            in standalone_block.group(0)), "standalone primary is OK unless a standby is expected"
    assert "'WARNING'" not in standalone_block.group(0)
    assert ", 0 AS expected_replica_count" in code, "none expected unless the catalog or the target states one"


def test_standby_replication_keeps_paused_replay_critical_and_uses_the_primarys_numbers():
    """Paused replay stays CRITICAL; the standby grades its lag by the same 100 MB / 1 GB as the primary.

    The standby graded 10 MB / 100 MB and the primary 100 MB / 1 GB for the same lag (audit D3).
    """
    code = _code(_text(REPL_SQL_PATH))
    assert "WHEN pg_is_wal_replay_paused() THEN 'CRITICAL'" in code
    assert not re.search(r"\b10485760\b", code)
    assert "WHEN s.replay_lag_bytes >= p.lag_critical_bytes THEN 'CRITICAL'" in code
    assert "WHEN r.replay_lag_bytes >= p.lag_critical_bytes THEN 'CRITICAL'" in code
    assert "WHERE pg_is_in_recovery()" in code


# --------------------------------------------------------------------------- #
# Destructive statement safety
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("path", (XID_SQL_PATH, REPL_SQL_PATH))
def test_neither_collector_contains_destructive_statements(path: Path):
    """Collectors are strictly read-only and must never perform DDL, DML, or session alteration."""
    code = _code(_text(path))
    forbidden = ["DROP", "DELETE", "TRUNCATE", "KILL", "ALTER", "CREATE TABLE", "INSERT INTO"]
    for keyword in forbidden:
        assert not re.search(rf"\b{keyword}\b", code, re.IGNORECASE), f"{keyword} forbidden in {path.name}"
