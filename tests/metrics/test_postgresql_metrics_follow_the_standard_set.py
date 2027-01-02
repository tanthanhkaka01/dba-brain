"""PostgreSQL's metrics read what the standard monitoring set reads, and grade it the way the sources do.

The audit of 2026-12-11 (audits/20261211_audit_metrics_postgresql_gap.md) held dbabrain's PostgreSQL metrics against the
PostgreSQL documentation, Crunchy pgMonitor, awesome-prometheus-alerts, check_postgres and pgwatch. It found metrics that
read healthy while the thing they watch is broken - a lost replication slot read 0 bytes, a standby whose WAL receiver
was down read 0 lag, the wraparound metric paged where autovacuum merely starts its forced vacuum - and failures the
estate could not see at all: what holds the vacuum horizon, a hung archive_command, autovacuum falling behind. These
tests hold the fixes and the new readings.

No PostgreSQL runs here: the tests read the SQL (comments stripped, whitespace collapsed) and the catalogue. Two rules
are held for every file touched: a column or setting newer than PostgreSQL 12 is read so that an older server parses
the query (through to_jsonb, or current_setting(name, true)), and every number the definition states is the one the
file runs with.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from dbabrain.lib.sql_text import apply_sql_settings
from dbabrain.metrics.definitions import load_metric_definitions
from conftest import present_copies

ROOT = Path(__file__).resolve().parents[2]
PG = ROOT / "dbabrain" / "metrics" / "collectors" / "postgresql"
CATALOGUES = tuple(present_copies(ROOT / "data" / "metric_definitions.json",
              ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"))

TOUCHED = ("003_postgresql_connections.sql", "014_postgresql_wait_stats.sql", "050_postgresql_replication.sql",
           "052_postgresql_replication_slots.sql", "053_postgresql_wal_archive.sql",
           "054_postgresql_transactions.sql", "055_postgresql_vacuum_health.sql", "056_postgresql_xid_wraparound.sql",
           "058_postgresql_invalid_indexes.sql", "062_postgresql_table_bloat.sql",
           "075_postgresql_workload_counters.sql", "083_postgresql_wal_archive_pre_12.sql",
           "084_postgresql_vacuum_horizon.sql", "085_postgresql_autovacuum_activity.sql",
           "086_postgresql_xid_oldest_tables.sql", "087_postgresql_io_latency.sql", "088_postgresql_settings.sql",
           "089_postgresql_invalid_indexes_pre_12.sql")


def _code(name: str) -> str:
    text = (PG / name).read_text(encoding="utf-8")
    return re.sub(r"\s+", " ", " ".join(line.split("--", 1)[0] for line in text.splitlines()))


def _metric(code: str, catalogue: Path = CATALOGUES[0]):
    return next(item for item in load_metric_definitions(catalogue) if item.metric_code == code)


def _pg_variants(code: str, catalogue: Path = CATALOGUES[0]) -> dict:
    return {variant.name: variant for variant in _metric(code, catalogue).variants if variant.db_type == "postgresql"}


# --------------------------------------------------------------------------- slots (D2, gap 1)

def test_a_lost_slot_is_critical_and_its_retained_wal_is_unknown_not_zero():
    code = _code("052_postgresql_replication_slots.sql")
    assert "WHEN sl.wal_status = 'lost' OR sl.invalidation_reason IS NOT NULL OR sl.conflicting THEN 'CRITICAL'" in code
    assert ("CASE WHEN s.restart_lsn IS NOT NULL THEN pg_wal_lsn_diff(pg_current_wal_lsn(), s.restart_lsn)::bigint END "
            "AS retained_bytes") in code
    assert "COALESCE(pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn),0)" not in code.replace(" ", "")
    assert "'unknown (no restart_lsn)'" in code


def test_a_slot_whose_plugin_the_server_refuses_says_so():
    """2.10.0.24: from the minors of 2026-08-13 a plugin that is not in ``output_plugin_libraries`` is refused, and the slot read as inactive."""
    code = _code("052_postgresql_replication_slots.sql")
    assert "s.slot_type = 'logical' AND NOT EXISTS" in code and "current_setting('output_plugin_libraries', true) IS NOT NULL AS plugin_refused" in code
    assert "CASE WHEN g.plugin_refused THEN ', plugin_refused=yes: it is not in output_plugin_libraries ('" in code


def test_an_unreserved_slot_or_little_safe_wal_left_is_a_warning():
    code = _code("052_postgresql_replication_slots.sql")
    assert "WHEN sl.wal_status = 'unreserved' THEN 'WARNING'" in code
    assert "WHEN sl.safe_wal_size IS NOT NULL AND sl.safe_wal_size < p.safe_wal_warning_bytes THEN 'WARNING'" in code


def test_a_slot_inactive_for_a_day_is_critical_where_the_version_says_since_when():
    code = _code("052_postgresql_replication_slots.sql")
    assert ("WHEN NOT sl.active AND sl.inactive_since IS NOT NULL AND sl.inactive_since <= clock_timestamp() - "
            "make_interval(secs => p.inactive_critical_seconds) THEN 'CRITICAL'") in code
    assert "86400 AS inactive_critical_seconds" in code
    assert "WHEN NOT sl.active AND sl.retained_bytes >= p.retained_critical_bytes THEN 'CRITICAL'" in code
    assert "LIMIT 20" in code


# --------------------------------------------------------------------------- vacuum horizon (gap 2)

def test_the_vacuum_horizon_names_all_four_holders_and_grades_the_oldest_by_xid_age():
    code = _code("084_postgresql_vacuum_horizon.sql")
    assert "GREATEST(age(a.backend_xmin), age(a.backend_xid))::bigint AS xid_age" in code
    assert "CASE WHEN a.backend_type = 'walsender' THEN 'standby_feedback' ELSE 'session' END AS kind" in code
    assert "GREATEST(age(s.xmin), age(s.catalog_xmin))::bigint" in code
    assert "age(x.transaction)::bigint" in code and "FROM pg_prepared_xacts AS x" in code
    assert "WHEN COALESCE(o.xid_age, 0) >= f.freeze_max_age * p.critical_pct / 100.0 THEN 'CRITICAL'" in code
    assert "WHEN COALESCE(o.xid_age, 0) >= f.freeze_max_age * p.warning_pct / 100.0 THEN 'WARNING'" in code


def test_a_vacuum_at_work_does_not_hold_the_horizon_and_the_holders_are_logging_detail():
    code = _code("084_postgresql_vacuum_horizon.sql")
    # Known by what it does, not by who runs it: a worker that runs ANALYZE holds the horizon (2.10.0.17).
    assert "'autovacuum worker'" not in code
    assert "NOT EXISTS (SELECT 1 FROM pg_stat_progress_vacuum AS v WHERE v.pid = a.pid OR" in code
    assert "'LOGGING'" in code and "LIMIT 10" in code
    assert "SELECT 'vacuum_horizon' AS metric_item" in code
    assert "LEFT JOIN oldest AS o ON true" in code, "a cluster with no holder still answers, OK"


# --------------------------------------------------------------------------- standby stream (D3, gap 3)

def test_a_standby_without_a_streaming_wal_receiver_is_a_warning_not_zero_lag():
    code = _code("050_postgresql_replication.sql")
    assert "LEFT JOIN pg_stat_wal_receiver AS wr ON true" in code
    assert "WHEN wr.pid IS NULL AND COALESCE(s.streaming_configured, true) THEN 'WARNING'" in code
    assert "WHEN wr.status IS NOT NULL AND wr.status <> 'streaming' THEN 'WARNING'" in code
    assert ("WHEN wr.last_msg_receipt_time < clock_timestamp() - make_interval(secs => "
            "p.receiver_silent_warning_seconds) THEN 'WARNING'") in code
    assert "WHEN wr.pid IS NOT NULL AND wr.status IS NULL THEN 'WARNING'" in code, "hidden details are said"


def test_the_standby_time_lag_is_graded_only_while_received_wal_waits_to_be_replayed():
    code = _code("050_postgresql_replication.sql")
    assert ("CASE WHEN COALESCE(pg_wal_lsn_diff(pg_last_wal_receive_lsn(), pg_last_wal_replay_lsn()), 0) > 0 "
            "THEN GREATEST(0, EXTRACT(EPOCH FROM clock_timestamp() - pg_last_xact_replay_timestamp()))::bigint "
            "ELSE 0 END AS graded_delay_seconds") in code
    assert "WHEN s.graded_delay_seconds >= p.lag_critical_seconds THEN 'CRITICAL'" in code


def test_the_primary_grades_replay_lag_in_seconds_beside_bytes():
    code = _code("050_postgresql_replication.sql")
    assert "EXTRACT(EPOCH FROM replay_lag)::numeric(12, 3) AS replay_lag_seconds" in code
    assert "WHEN r.replay_lag_seconds >= p.lag_warning_seconds THEN 'WARNING'" in code
    assert "'role=primary'" in code, "a primary's rows say so - and carry the replica counts the SQL grades"


def test_primary_conninfo_is_read_for_its_presence_only_and_never_carried():
    code = _code("050_postgresql_replication.sql")
    assert "(SELECT ps.setting <> '' FROM pg_settings AS ps WHERE ps.name = 'primary_conninfo')" in code
    assert "current_setting('primary_conninfo'" not in code


# --------------------------------------------------------------------------- archive backlog (gap 4)

def test_a_hung_archive_command_shows_as_an_old_ready_file():
    code = _code("053_postgresql_wal_archive.sql")
    assert "'SELECT count(*) AS n FROM pg_ls_archive_statusdir() AS f WHERE f.name LIKE ''%.ready'''" in code
    assert ("WHEN r.oldest <= clock_timestamp() - make_interval(secs => p.ready_critical_seconds) THEN 'CRITICAL'"
            in code)
    assert ("WHEN r.oldest <= clock_timestamp() - make_interval(secs => p.ready_warning_seconds) THEN 'WARNING'"
            in code)
    assert "SELECT 'archiver' AS metric_item" in code, "the archiver row is kept"


def test_a_login_without_the_archive_status_right_gets_a_row_saying_so():
    code = _code("053_postgresql_wal_archive.sql")
    assert "has_function_privilege('pg_ls_archive_statusdir()', 'EXECUTE') AS ok" in code
    assert "CASE WHEN rd.ok THEN (xpath('/table/row/n/text()', query_to_xml(" in code
    assert "'archive_backlog=unread: the login may not run pg_ls_archive_statusdir() (grant pg_monitor)'" in code


def test_10_and_11_keep_the_archive_file_without_the_backlog():
    variants = _pg_variants("POSTGRES_WAL_ARCHIVE")
    assert variants["postgresql_12_plus"].min_major_version == 12
    assert variants["postgresql_12_plus"].path.name == "053_postgresql_wal_archive.sql"
    assert variants["postgresql_10_to_11"].max_major_version == 11
    assert "pg_ls_archive_statusdir" not in _code(variants["postgresql_10_to_11"].path.name)


# --------------------------------------------------------------------------- wraparound (D1, gap 5)

def test_the_example_overrides_no_longer_page_where_autovacuum_starts_its_forced_vacuum():
    if not (ROOT / "data" / "postgresql_sla_examples.json").exists():
        pytest.skip("data/postgresql_sla_examples.json is the operator's and does not ship")
    examples = json.loads((ROOT / "data" / "postgresql_sla_examples.json").read_text(encoding="utf-8"))
    xid = examples["metric_overrides"]["POSTGRES_XID_WRAPAROUND"]
    assert xid["warning_threshold"] >= 220_000_000, "110 % of the 200 M default freeze max age"
    assert xid["critical_threshold"] == 1_000_000_000


def test_the_oldest_tables_are_named_per_database_as_detail_never_a_page():
    code = _code("086_postgresql_xid_oldest_tables.sql")
    assert "GREATEST(age(c.relfrozenxid), age(t.relfrozenxid))::bigint AS xid_age" in code
    assert "GREATEST(mxid_age(c.relminmxid), mxid_age(t.relminmxid))::bigint AS mxid_age" in code
    assert "WHERE c.relkind IN ('r', 'm')" in code
    assert "'WARNING'" not in code and "'CRITICAL'" not in code
    assert "LIMIT 5" in code
    variant = _pg_variants("POSTGRES_XID_OLDEST_TABLES")["postgresql_per_database"]
    assert variant.per_database is True


# --------------------------------------------------------------------------- autovacuum keeping up (D5, D6, gap 6)

def test_vacuum_health_grades_a_table_past_its_own_trigger_and_not_vacuumed_for_a_day():
    code = _code("055_postgresql_vacuum_health.sql")
    assert "tb.n_dead_tup > tb.vacuum_trigger AND (tb.last_vacuum IS NULL OR tb.last_vacuum < now() - " \
           "make_interval(hours => p.stale_warning_hours)) AS vacuum_behind" in code
    assert "tb.n_mod_since_analyze > tb.analyze_trigger" in code
    assert "COALESCE(o.vac_base, s.vac_base) + COALESCE(o.vac_scale, s.vac_scale) * o.reltuples" in code
    assert "GREATEST(c.reltuples, 0)::float8 AS reltuples" in code, "-1 (never analysed) read as 0"
    assert "24 AS stale_warning_hours" in code


def test_vacuum_health_leaves_absolute_dead_rows_and_disabled_tables_to_other_metrics():
    code = _code("055_postgresql_vacuum_health.sql")
    assert "1000000" not in code and "100000" not in code
    assert "WHERE NOT COALESCE(o.disabled, false)" in code
    assert "current_database() || ' :: autovacuum_backlog'" in code


def test_the_autovacuum_workers_warn_only_when_all_are_busy_for_an_hour():
    code = _code("085_postgresql_autovacuum_activity.sql")
    assert ("WHEN f.running >= f.max_workers AND f.newest_seconds >= p.saturated_warning_seconds THEN 'WARNING'"
            in code)
    assert "WHERE a.backend_type = 'autovacuum worker'" in code
    assert "position('to prevent wraparound' in COALESCE(a.query, '')) > 0 AS wraparound" in code
    assert "CASE WHEN w.datname = current_database() THEN w.relid::regclass::text END" in code
    assert "'LOGGING'" in code


def test_long_transactions_are_client_transactions_only():
    code = _code("054_postgresql_transactions.sql")
    assert "AND a.backend_type = 'client backend'" in code
    assert "300 AS warn_seconds" in code and "1800 AS critical_seconds" in code
    assert "LIMIT 20" in code


# --------------------------------------------------------------------------- the other readings the audit called wrong

def test_connections_count_client_backends_against_the_slots_an_ordinary_login_can_use():
    code = _code("003_postgresql_connections.sql")
    assert "count(*) FILTER (WHERE COALESCE(backend_type, 'client backend') = 'client backend') AS clients" in code
    assert "COALESCE(current_setting('reserved_connections', true), '0')::int AS reserved" in code
    assert "GREATEST(1, l.max_connections - l.superuser_reserved - l.reserved) AS slots" in code
    assert "WHEN s.clients >= u.slots * p.critical_pct / 100.0 THEN 'CRITICAL'" in code


def test_an_invalid_index_is_a_warning_and_one_being_built_is_left_out():
    code = _code("058_postgresql_invalid_indexes.sql")
    assert "'WARNING' AS status" in code and "'CRITICAL'" not in code
    assert "FROM pg_stat_progress_create_index AS b" in code
    assert "pg_stat_progress_create_index" not in _code("089_postgresql_invalid_indexes_pre_12.sql")
    assert "'CRITICAL'" not in _code("089_postgresql_invalid_indexes_pre_12.sql")
    variants = _pg_variants("POSTGRES_INVALID_INDEXES")
    assert variants["postgresql_12_plus"].min_major_version == 12
    assert variants["postgresql_10_to_11"].per_database and variants["postgresql_12_plus"].per_database


def test_the_dead_tuple_share_says_it_is_a_backlog_not_wasted_space():
    code = _code("062_postgresql_table_bloat.sql")
    assert "dead-tuple backlog, not wasted space" in code
    assert "current_database() || ' :: dead_tuple_backlog' AS metric_item" in code
    assert "'table_bloat :: summary'" not in code
    assert _metric("POSTGRES_TABLE_BLOAT").report_policy["label"] == "Dead-tuple backlog"


def test_postgresql_19s_buffer_wait_type_is_graded_like_bufferpin():
    code = _code("014_postgresql_wait_stats.sql")
    assert "WHEN c.wait_type IN ('BufferPin', 'Buffer') THEN 'a buffer pinned or locked by another session'" in code


# --------------------------------------------------------------------------- pg_stat_io, settings, sessions (gaps 9 - 11)

def test_io_latency_is_read_from_pg_stat_io_in_sql_servers_row_shape_from_16():
    code = _code("087_postgresql_io_latency.sql")
    for key in ("reads=", "writes=", "io_stall_read_ms=", "io_stall_write_ms=", "bytes_read=", "bytes_written=",
                "counters_since=", "avg_read_latency_ms=", "avg_write_latency_ms="):
        assert key in code, key
    assert "GREATEST(pg_postmaster_start_time(), s.stats_reset)" in code
    variants = _pg_variants("PERFORMANCE_IO_LATENCY")
    assert variants["postgresql_16_plus"].min_major_version == 16
    assert variants["postgresql_pre_16_unsupported"].supported is False


def test_io_latency_is_not_written_when_postgresql_does_not_time_its_io():
    code = _code("087_postgresql_io_latency.sql")
    assert "AND CASE WHEN s.object = 'wal' THEN t.wal_io ELSE t.relation_io END" in code
    assert "WHERE NOT t.relation_io" in code
    assert "CAST(NULL AS varchar(32))" in code, "no latency of 0 ms that was never measured"


def test_settings_waiting_for_a_restart_are_a_warning_and_secrets_are_never_carried():
    code = _code("088_postgresql_settings.sql")
    assert "CASE WHEN su.pending > 0 THEN 'WARNING' ELSE 'OK' END AS status" in code
    assert "s.name ~ '(conninfo|command|password|passphrase)' AS secret" in code
    assert "CASE WHEN st.secret THEN 'hidden' ELSE left(st.setting, 200) END" in code
    assert "CASE WHEN secret THEN 'hidden' ELSE setting END" in code, "nor hashed into the digest"
    variant = _pg_variants("SQL_CONFIGURATION")["postgresql_10_plus"]
    assert variant.supported and variant.path.name == "088_postgresql_settings.sql"


def test_session_outcomes_and_rollbacks_are_recorded_where_the_version_has_them():
    code = _code("075_postgresql_workload_counters.sql")
    for column in ("sessions_abandoned", "sessions_fatal", "sessions_killed"):
        assert f"sum((to_jsonb(s) ->> '{column}')::bigint) AS {column}" in code
    assert "UNION ALL SELECT 'transactions_rolled_back', d.rollbacks, 'count', 'pg_stat_database' FROM d" in code


# --------------------------------------------------------------------------- every version, every number, read only

#: Columns and settings newer than PostgreSQL 12, the oldest version the estate runs: named directly, the whole query
#: fails to parse on an older server.
NEWER_THAN_12 = ("wal_status", "safe_wal_size", "inactive_since", "invalidation_reason", "conflicting",
                 "read_bytes", "write_bytes", "op_bytes", "sessions_abandoned", "sessions_fatal", "sessions_killed",
                 "reserved_connections", "vacuum_failsafe_age", "vacuum_multixact_failsafe_age",
                 "autovacuum_vacuum_max_threshold", "track_wal_io_timing")


def _without_literals(code: str) -> str:
    """The SQL with every string literal emptied: a name inside quotes is a key or a label, not a column read."""
    return re.sub(r"'[^']*'", "''", code)


@pytest.mark.parametrize("name", TOUCHED)
def test_a_column_newer_than_12_is_read_so_an_older_server_still_parses(name):
    """Outside quotes - to_jsonb(s) ->> 'name', current_setting('name', true) - a newer name may only be an alias.

    It is either the name a CTE gives a value (AS name) or that CTE's column read back (sl.name, g.name, d.name); a
    view's own alias (s., a.) or a bare name is the column itself, which 10 - 12 do not have.
    """
    code = _without_literals(_code(name))
    for column in NEWER_THAN_12:
        for match in re.finditer(rf"\b{column}\b", code):
            before = code[max(0, match.start() - 4):match.start()]
            assert before.endswith(("AS ", "sl.", "g.", "d.")), (
                f"{name}: {column} read directly: ...{code[max(0, match.start() - 40):match.end() + 10]}...")
    if "to_jsonb" in code:
        assert re.search(r"to_jsonb\((s|s\.\*)\)", code)


@pytest.mark.parametrize("name", TOUCHED)
def test_no_postgresql_collector_changes_the_database(name):
    code = _without_literals(_code(name)).upper()
    for word in ("INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "TRUNCATE", "CREATE", "VACUUM", "ANALYZE",
                 "PG_TERMINATE_BACKEND", "PG_CANCEL_BACKEND", "PG_DROP_REPLICATION_SLOT", "SET_CONFIG"):
        assert not re.search(rf"\b{word}\b", code), f"{name}: {word}"


@pytest.mark.parametrize("catalogue", CATALOGUES, ids=lambda path: "data" if path.parts[-2] == "data" else "shipped")
def test_every_number_the_definition_states_is_the_one_the_file_runs(catalogue):
    for metric in load_metric_definitions(catalogue):
        for variant in metric.variants:
            if variant.db_type != "postgresql" or not variant.supported or not variant.path:
                continue
            settings = {**metric.sql_settings, **variant.sql_settings}
            if not settings:
                continue
            text = variant.path.read_text(encoding="utf-8")
            assert apply_sql_settings(text, settings) == text, f"{metric.metric_code}: a stated number differs"
            moved = apply_sql_settings(text, {name: value + 7 for name, value in settings.items()})
            for name, value in settings.items():
                assert re.search(rf"\b{value + 7} AS {name}\b", moved), f"{metric.metric_code}.{name} not applied"


def test_the_new_metrics_take_ids_from_the_postgresql_block_and_both_catalogues_agree():
    expected = {260: "POSTGRES_VACUUM_HORIZON", 261: "POSTGRES_AUTOVACUUM_ACTIVITY", 262: "POSTGRES_XID_OLDEST_TABLES"}
    copies = []
    for catalogue in CATALOGUES:
        raw = json.loads(catalogue.read_text(encoding="utf-8"))["metrics"]
        found = {m["metric_id"]: m for m in raw if m["metric_id"] in expected}
        assert {key: value["metric_code"] for key, value in found.items()} == expected
        copies.append(found)
    assert all(copy == copies[0] for copy in copies)
    for code in expected.values():
        assert _metric(code).variants[0].path.is_file()
