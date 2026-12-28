-- INSTANCE_CONNECTIONS (PostgreSQL 10+): client sessions against the slots an ordinary login can use.
--
-- It counted every pg_stat_activity row against max_connections. Since 10 that view lists the
-- background processes too - checkpointer, WAL writer, autovacuum launcher and workers, WAL senders,
-- parallel and logical workers - which have slots of their own and never take one of max_connections;
-- and the reserved slots (superuser_reserved_connections, and from 16 reserved_connections for
-- pg_use_reserved_connections) are not usable by an ordinary login: the application is refused
-- "remaining connection slots are reserved" before the count reaches max_connections. So the count is
-- the client backends, and the limit is what is left to them (awesome-prometheus-alerts subtracts the
-- reserved slots the same way). 75 / 90 % (Crunchy pgMonitor).
--
-- reserved_connections is read with current_setting(name, true): NULL before 16, read as 0.
-- A session of another role is hidden from a login without pg_read_all_stats (pg_monitor): such a
-- row with no backend_type is counted as a client and the message says how many there were.
WITH params AS (
    SELECT
        90 AS critical_pct,
        75 AS warning_pct
),
limits AS (
    SELECT current_setting('max_connections')::int AS max_connections,
           current_setting('superuser_reserved_connections')::int AS superuser_reserved,
           COALESCE(current_setting('reserved_connections', true), '0')::int AS reserved
),
sessions AS (
    SELECT count(*) FILTER (WHERE COALESCE(backend_type, 'client backend') = 'client backend') AS clients,
           count(*) FILTER (WHERE backend_type = 'client backend' AND state = 'active') AS running,
           count(*) FILTER (WHERE backend_type = 'client backend'
                              AND state IN ('idle in transaction', 'idle in transaction (aborted)')) AS idle_in_transaction,
           count(*) FILTER (WHERE backend_type IS NOT NULL AND backend_type <> 'client backend') AS background,
           count(*) FILTER (WHERE backend_type IS NULL) AS hidden
    FROM pg_stat_activity
),
usable AS (
    SELECT GREATEST(1, l.max_connections - l.superuser_reserved - l.reserved) AS slots
    FROM limits AS l
)
SELECT
    'server' AS metric_item,
    s.clients::text AS metric_value,
    'sessions' AS metric_unit,
    CASE
        WHEN s.clients >= u.slots * p.critical_pct / 100.0 THEN 'CRITICAL'
        WHEN s.clients >= u.slots * p.warning_pct / 100.0 THEN 'WARNING'
        ELSE 'OK'
    END AS status,
    'active_connections=' || s.clients
        || ', usable_connections=' || u.slots
        || ', percent_of_usable=' || round(100.0 * s.clients / u.slots, 1)
        || ', max_connections=' || l.max_connections
        || ', superuser_reserved_connections=' || l.superuser_reserved
        || ', reserved_connections=' || l.reserved
        || ', running_queries=' || s.running
        || ', idle_in_transaction=' || s.idle_in_transaction
        || ', background_processes=' || s.background
        || ', hidden_sessions=' || s.hidden
        || ', warning_at_pct=' || p.warning_pct
        || ', critical_at_pct=' || p.critical_pct AS message
FROM sessions AS s, limits AS l, usable AS u, params AS p
UNION ALL
-- Without pg_read_all_stats the sessions of other roles are there with empty columns, and no error: every metric that looks
-- for a long query or an open transaction found none (2.10.0). Said once, here; no row where the right is there.
SELECT 'sees_other_sessions', 'no', 'right', 'WARNING',
       'must be superuser or a member of pg_read_all_stats to see the sessions of other roles: sessions, blocking, long and waiting queries, open transactions and lock holders of others are read as none. GRANT pg_monitor to it.'
WHERE NOT pg_has_role(current_user, 'pg_read_all_stats', 'usage');
