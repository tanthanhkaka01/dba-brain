-- LOCK_BLOCKING_SESSIONS (PostgreSQL 10+): who waits for a lock, behind whom, and for how long.
--
-- The time is the wait's own, pg_locks.waitstart (14+). It was the age of the waiter's query (2.10.0): an UPDATE that had
-- worked for ten minutes and then waited for one second was CRITICAL. Before 14 the server keeps no start of a wait, so
-- the query's age stands there still - the longest the wait can be - and wait_measured_by says so.
-- waitstart is NULL for a moment after a wait begins: that is a wait of 0 seconds.
--
-- pg_blocking_pids() is asked only of the sessions that wait: it takes the lock manager's locks, all of them, for each pid.
-- It answers 0 for a prepared transaction, which has no session to end - COMMIT PREPARED or ROLLBACK PREPARED does.
--
-- head_of_queue is who holds everyone up: the direct blocker often waits itself, and ending it ends nothing. It is found by
-- following the blockers to those that wait for nobody. A deadlock not yet detected has no head, and says so.
WITH RECURSIVE params AS (
    SELECT 300 AS critical_seconds
),
waiting AS (
    SELECT l.pid, min((to_jsonb(l) ->> 'waitstart')::timestamptz) AS wait_start
    FROM pg_locks AS l
    WHERE NOT l.granted AND l.pid IS NOT NULL AND l.pid <> pg_backend_pid()
    GROUP BY l.pid
),
pairs AS (
    SELECT DISTINCT w.pid AS blocked_pid, b.blocking_pid
    FROM waiting AS w
    CROSS JOIN LATERAL unnest(pg_blocking_pids(w.pid)) AS b(blocking_pid)
),
-- UNION, not UNION ALL: a cycle ends by itself.
chain AS (
    SELECT p.blocked_pid, p.blocking_pid FROM pairs AS p
    UNION
    SELECT c.blocked_pid, p.blocking_pid
    FROM chain AS c
    JOIN pairs AS p ON p.blocked_pid = c.blocking_pid
),
heads AS (
    SELECT c.blocked_pid,
           string_agg(CASE WHEN c.blocking_pid = 0 THEN 'prepared transaction' ELSE c.blocking_pid::text END, ' '
                      ORDER BY c.blocking_pid) AS head_of_queue
    FROM chain AS c
    WHERE NOT EXISTS (SELECT 1 FROM pairs AS p WHERE p.blocked_pid = c.blocking_pid)
    GROUP BY c.blocked_pid
),
timed AS (
    SELECT p.blocked_pid, p.blocking_pid, a.usename, a.wait_event_type,
           current_setting('server_version_num')::int >= 140000 AS has_wait_start,
           GREATEST(0, EXTRACT(EPOCH FROM clock_timestamp() -
               CASE WHEN current_setting('server_version_num')::int >= 140000 THEN COALESCE(w.wait_start, clock_timestamp())
                    ELSE a.query_start END))::bigint AS wait_seconds,
           GREATEST(0, EXTRACT(EPOCH FROM clock_timestamp() - a.query_start))::bigint AS query_seconds
    FROM pairs AS p
    JOIN waiting AS w ON w.pid = p.blocked_pid
    JOIN pg_stat_activity AS a ON a.pid = p.blocked_pid
)
SELECT
    (t.blocked_pid || ' blocked by ' || t.blocking_pid)::text AS metric_item,
    t.wait_seconds::text AS metric_value,
    'seconds' AS metric_unit,
    CASE WHEN t.wait_seconds >= params.critical_seconds THEN 'CRITICAL' ELSE 'WARNING' END AS status,
    'blocked_pid=' || t.blocked_pid
        || ', blocking_pid=' || t.blocking_pid
        || CASE WHEN t.blocking_pid = 0 THEN ' (a prepared transaction)' ELSE '' END
        || ', head_of_queue=' || COALESCE(h.head_of_queue, 'none (they wait for each other)')
        || ', blocked_user=' || COALESCE(t.usename, '')
        || ', wait_seconds=' || COALESCE(t.wait_seconds::text, 'unknown')
        || ', wait_measured_by=' || CASE WHEN t.has_wait_start THEN 'the wait itself' ELSE 'the age of the query (before 14)' END
        || ', query_seconds=' || COALESCE(t.query_seconds::text, 'unknown')
        || ', wait_event=' || COALESCE(t.wait_event_type, '') AS message
FROM timed AS t
CROSS JOIN params
LEFT JOIN heads AS h ON h.blocked_pid = t.blocked_pid
ORDER BY t.wait_seconds DESC NULLS LAST, t.blocked_pid, t.blocking_pid;
