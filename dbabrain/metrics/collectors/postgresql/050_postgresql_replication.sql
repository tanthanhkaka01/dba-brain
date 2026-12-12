-- POSTGRES_REPLICATION (PostgreSQL 10+): replication health, role-aware in a single query.
--
--   * Primary: one row per connected standby (pg_stat_replication). Replay lag in bytes and, beside
--     it, in time (replay_lag, NULL while the standby has nothing to replay - not graded then);
--     write_lag / flush_lag in the message. A state other than streaming (startup, catchup, backup,
--     stopping) is WARNING. pg_current_wal_lsn() raises on a standby, so it is guarded.
--   * How many standbys a primary is meant to have is expected_replica_count (sql_settings: 0 in the
--     catalog, a target states its own in db_instances.json metrics.metric_overrides.
--     POSTGRES_REPLICATION.sql_settings - the cluster cannot say it). Fewer connected than that is
--     CRITICAL on every row of the primary; none expected and none connected is OK - a standalone
--     primary is a state, not a failure. Both counts are in every primary row (2.1.0: this rule was
--     the metrics engine's, rules R58).
--   * Standby: one row. Paused replay is CRITICAL. The bytes are receive-to-replay - WAL already
--     received and not yet applied - and **that read 0, OK, while the WAL receiver was down** (audit
--     2026-12-11, D3): with nothing received there is nothing to replay. So the WAL receiver is read
--     (pg_stat_wal_receiver): none running while primary_conninfo is set, or not streaming, or
--     silent for receiver_silent_warning_seconds, is WARNING. The time lag
--     (now() - pg_last_xact_replay_timestamp()) is graded only while received WAL waits to be
--     replayed: on a standby whose primary writes nothing the last replayed commit grows old
--     without the standby being behind.
--
-- **One quantity, one set of numbers.** The primary graded lag at 100 MB / 1 GB and the standby at
-- 10 MB / 100 MB; both now use lag_warning_bytes / lag_critical_bytes (the primary's, so no row
-- pages more than before on a primary), and the same seconds. The sources differ (Crunchy pgMonitor
-- 50 / 100 MB, awesome-prometheus-alerts 5 s): which one the estate wants is the operator's to set
-- in sql_settings.
--
-- A login without pg_read_all_stats (pg_monitor) sees a standby's row or the WAL receiver with its
-- details NULL: the row says so instead of reading it as healthy.
WITH params AS (
    SELECT
        104857600 AS lag_warning_bytes,
        1073741824 AS lag_critical_bytes,
        300 AS lag_warning_seconds,
        1800 AS lag_critical_seconds,
        300 AS receiver_silent_warning_seconds,
        0 AS expected_replica_count
),
connected AS (
    SELECT count(*) AS connected_replicas
    FROM pg_stat_replication
    WHERE NOT pg_is_in_recovery()
),
-- 1. Primary: per-connected standby
primary_side AS (
    SELECT
        application_name,
        client_addr,
        state,
        sync_state,
        sent_lsn,
        replay_lsn,
        backend_xmin,
        EXTRACT(EPOCH FROM write_lag)::numeric(12, 3) AS write_lag_seconds,
        EXTRACT(EPOCH FROM flush_lag)::numeric(12, 3) AS flush_lag_seconds,
        EXTRACT(EPOCH FROM replay_lag)::numeric(12, 3) AS replay_lag_seconds,
        CASE
            WHEN NOT pg_is_in_recovery() AND replay_lsn IS NOT NULL
            THEN COALESCE(pg_wal_lsn_diff(pg_current_wal_lsn(), replay_lsn)::bigint, 0)
            ELSE 0
        END AS replay_lag_bytes,
        CASE
            WHEN NOT pg_is_in_recovery() AND sent_lsn IS NOT NULL
            THEN COALESCE(pg_wal_lsn_diff(pg_current_wal_lsn(), sent_lsn)::bigint, 0)
            ELSE 0
        END AS sent_lag_bytes
    FROM pg_stat_replication
    WHERE NOT pg_is_in_recovery()
)
SELECT
    r.application_name AS metric_item,
    r.replay_lag_bytes::text AS metric_value,
    'bytes' AS metric_unit,
    CASE
        WHEN c.connected_replicas < p.expected_replica_count THEN 'CRITICAL'
        WHEN r.state IS NULL THEN 'WARNING'
        WHEN r.replay_lag_bytes >= p.lag_critical_bytes THEN 'CRITICAL'
        WHEN r.replay_lag_seconds >= p.lag_critical_seconds THEN 'CRITICAL'
        WHEN r.replay_lag_bytes >= p.lag_warning_bytes THEN 'WARNING'
        WHEN r.replay_lag_seconds >= p.lag_warning_seconds THEN 'WARNING'
        WHEN r.state <> 'streaming' THEN 'WARNING'
        ELSE 'OK'
    END AS status,
    'role=primary'
    || ', connected_replicas=' || c.connected_replicas
    || ', expected_replicas=' || p.expected_replica_count
    || ', replica=' || COALESCE(r.application_name, '')
    || ', client=' || COALESCE(host(r.client_addr), '')
    || ', state=' || COALESCE(r.state, 'unreadable: the login lacks pg_read_all_stats (pg_monitor)')
    || ', sync=' || COALESCE(r.sync_state, '')
    || ', sent_lsn=' || COALESCE(r.sent_lsn::text, 'NULL')
    || ', sent_lag_bytes=' || r.sent_lag_bytes
    || ', replay_lsn=' || COALESCE(r.replay_lsn::text, 'NULL')
    || ', replay_lag_bytes=' || r.replay_lag_bytes
    || ', write_lag_seconds=' || COALESCE(r.write_lag_seconds::text, 'idle')
    || ', flush_lag_seconds=' || COALESCE(r.flush_lag_seconds::text, 'idle')
    || ', replay_lag_seconds=' || COALESCE(r.replay_lag_seconds::text, 'idle')
    || ', feedback_xmin_age=' || COALESCE(age(r.backend_xmin)::text, 'none')
    || ', warning_at=' || p.lag_warning_bytes || ' bytes or ' || p.lag_warning_seconds || ' s'
    || ', critical_at=' || p.lag_critical_bytes || ' bytes or ' || p.lag_critical_seconds || ' s'
    AS message
FROM primary_side r
CROSS JOIN params p
CROSS JOIN connected c

UNION ALL

-- 2. Primary with no connected standby: standalone is a valid state where none is expected
SELECT
    'replication' AS metric_item,
    '0' AS metric_value,
    'replicas' AS metric_unit,
    CASE WHEN p.expected_replica_count > 0 THEN 'CRITICAL' ELSE 'OK' END AS status,
    'role=primary, connected_replicas=0, expected_replicas=' || p.expected_replica_count
    || CASE
           WHEN p.expected_replica_count > 0
           THEN ', state=no standby connected | ' || p.expected_replica_count || ' expected (expected_replica_count)'
           ELSE ', state=standalone | a standalone primary is healthy'
       END AS message
FROM params p
WHERE NOT pg_is_in_recovery()
  AND NOT EXISTS (
      SELECT 1
      FROM pg_stat_replication
  )

UNION ALL

-- 3. Standby: the WAL receiver, the replay backlog and the time behind
SELECT
    'standby' AS metric_item,
    s.replay_lag_bytes::text AS metric_value,
    'bytes' AS metric_unit,
    CASE
        WHEN pg_is_wal_replay_paused() THEN 'CRITICAL'
        WHEN s.replay_lag_bytes >= p.lag_critical_bytes THEN 'CRITICAL'
        WHEN s.graded_delay_seconds >= p.lag_critical_seconds THEN 'CRITICAL'
        WHEN s.replay_lag_bytes >= p.lag_warning_bytes THEN 'WARNING'
        WHEN s.graded_delay_seconds >= p.lag_warning_seconds THEN 'WARNING'
        WHEN wr.pid IS NULL AND COALESCE(s.streaming_configured, true) THEN 'WARNING'
        WHEN wr.pid IS NOT NULL AND wr.status IS NULL THEN 'WARNING'
        WHEN wr.status IS NOT NULL AND wr.status <> 'streaming' THEN 'WARNING'
        WHEN wr.last_msg_receipt_time < clock_timestamp() - make_interval(secs => p.receiver_silent_warning_seconds)
            THEN 'WARNING'
        ELSE 'OK'
    END AS status,
    'role=standby'
    || ', wal_replay_paused=' || pg_is_wal_replay_paused()
    || ', wal_receiver=' || CASE
           WHEN wr.pid IS NULL AND s.streaming_configured IS FALSE THEN 'none (no primary_conninfo: replays from the archive)'
           WHEN wr.pid IS NULL AND s.streaming_configured IS NULL THEN 'none running (primary_conninfo unreadable)'
           WHEN wr.pid IS NULL THEN 'none running'
           WHEN wr.status IS NULL THEN 'unreadable: the login lacks pg_read_all_stats (pg_monitor)'
           ELSE wr.status END
    || ', last_msg_age_seconds=' || COALESCE(
           GREATEST(0, EXTRACT(EPOCH FROM clock_timestamp() - wr.last_msg_receipt_time))::bigint::text, 'none')
    || ', receive_lsn=' || COALESCE(pg_last_wal_receive_lsn()::text, 'NULL')
    || ', replay_lsn=' || COALESCE(pg_last_wal_replay_lsn()::text, 'NULL')
    || ', replay_lag_bytes=' || s.replay_lag_bytes
    || ', replay_timestamp=' || COALESCE(pg_last_xact_replay_timestamp()::text, 'NULL')
    || ', replay_delay_seconds=' || COALESCE(s.replay_delay_seconds::text, 'none')
    || ', delay_graded=' || CASE WHEN s.backlog THEN 'yes' ELSE 'no (nothing received waits for replay)' END
    || ', hot_standby_feedback=' || current_setting('hot_standby_feedback')
    || ', warning_at=' || p.lag_warning_bytes || ' bytes or ' || p.lag_warning_seconds || ' s'
    || ', critical_at=' || p.lag_critical_bytes || ' bytes or ' || p.lag_critical_seconds || ' s'
    AS message
FROM (
    SELECT
        COALESCE(
            pg_wal_lsn_diff(
                pg_last_wal_receive_lsn(),
                pg_last_wal_replay_lsn()
            )::bigint,
            0
        ) AS replay_lag_bytes,
        COALESCE(pg_wal_lsn_diff(pg_last_wal_receive_lsn(), pg_last_wal_replay_lsn()), 0) > 0 AS backlog,
        GREATEST(0, EXTRACT(EPOCH FROM clock_timestamp() - pg_last_xact_replay_timestamp()))::bigint
            AS replay_delay_seconds,
        CASE
            WHEN COALESCE(pg_wal_lsn_diff(pg_last_wal_receive_lsn(), pg_last_wal_replay_lsn()), 0) > 0
            THEN GREATEST(0, EXTRACT(EPOCH FROM clock_timestamp() - pg_last_xact_replay_timestamp()))::bigint
            ELSE 0
        END AS graded_delay_seconds,
        -- pg_settings, not current_setting(): a login that may not read the setting gets no row
        -- (NULL, unknown) instead of an error, and 10 - 11 keep it in recovery.conf (no row). The
        -- value itself holds a password and is never carried.
        (SELECT ps.setting <> '' FROM pg_settings AS ps WHERE ps.name = 'primary_conninfo') AS streaming_configured
    WHERE pg_is_in_recovery()
) s
CROSS JOIN params p
LEFT JOIN pg_stat_wal_receiver AS wr ON true
WHERE pg_is_in_recovery();
