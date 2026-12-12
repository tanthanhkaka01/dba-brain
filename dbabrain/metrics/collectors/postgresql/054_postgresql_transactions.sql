-- POSTGRES_LONG_TRANSACTIONS (PostgreSQL 10+): client transactions open for minutes, idle in
-- transaction included and named by their state.
--
-- Client backends only (audit 2026-12-11, D5). It read every pg_stat_activity row, and an autovacuum
-- worker runs inside a transaction: the anti-wraparound vacuum of a big table - the vacuum
-- POSTGRES_XID_WRAPAROUND wants to happen - read CRITICAL after 30 minutes. Autovacuum is reported
-- by POSTGRES_AUTOVACUUM_ACTIVITY; the xid horizon a transaction holds by POSTGRES_VACUUM_HORIZON.
-- WARNING at warn_seconds, CRITICAL at critical_seconds.
WITH params AS (
    SELECT
        300 AS warn_seconds,
        1800 AS critical_seconds
)
SELECT COALESCE(a.datname, '') || ':' || a.pid AS metric_item,
       EXTRACT(EPOCH FROM (clock_timestamp() - a.xact_start))::bigint::text AS metric_value, 'seconds' AS metric_unit,
       CASE WHEN clock_timestamp() - a.xact_start >= make_interval(secs => p.critical_seconds) THEN 'CRITICAL'
            ELSE 'WARNING' END AS status,
       'state=' || COALESCE(a.state, '') || ', user=' || COALESCE(a.usename, '') ||
       ', transaction_seconds=' || EXTRACT(EPOCH FROM (clock_timestamp() - a.xact_start))::bigint ||
       ', state_seconds=' || COALESCE(EXTRACT(EPOCH FROM (clock_timestamp() - a.state_change))::bigint::text, 'unknown') ||
       ', xid_age=' || COALESCE(GREATEST(age(a.backend_xid), age(a.backend_xmin))::text, 'none') AS message
FROM pg_stat_activity AS a
CROSS JOIN params AS p
WHERE a.xact_start IS NOT NULL AND a.pid <> pg_backend_pid()
  AND a.backend_type = 'client backend'
  AND clock_timestamp() - a.xact_start >= make_interval(secs => p.warn_seconds)
ORDER BY a.xact_start LIMIT 20;
