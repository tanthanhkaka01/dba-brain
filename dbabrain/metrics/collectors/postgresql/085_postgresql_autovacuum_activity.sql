-- POSTGRES_AUTOVACUUM_ACTIVITY (PostgreSQL 10+): the autovacuum workers running now, and whether
-- every one of them has been taken for an hour.
--
-- autovacuum_max_workers (3 by default) is all the cleaning a cluster gets at once. When every worker
-- is held by long vacuums of big tables - an anti-wraparound pass over a large table runs for hours,
-- as it should - nothing else is vacuumed meanwhile, and the other tables fall behind their triggers
-- (POSTGRES_VACUUM_HEALTH sees that a day later). Audit 2026-12-11, gap 6; and the place D5 sent
-- autovacuum to: POSTGRES_LONG_TRANSACTIONS graded a long autovacuum CRITICAL as if it were a client.
--
--   "autovacuum_workers"           one row always: the workers running the value; WARNING when all
--                                  autovacuum_max_workers are running and even the newest has run
--                                  saturated_warning_seconds (an hour): no slot came free in that
--                                  time. A single long vacuum is not graded - it is doing its work.
--   "autovacuum :: <db> :: <table>" LOGGING, each worker: seconds running, the phase and the share of
--                                  the heap scanned (pg_stat_progress_vacuum), and whether it is an
--                                  anti-wraparound vacuum.
--
-- The table is named only in its own database (regclass resolves in the connected one); elsewhere
-- its oid is given. The query text is read for the words "to prevent wraparound" and never carried.
-- A worker runs as the bootstrap superuser: without pg_read_all_stats (pg_monitor) its times and
-- progress are hidden, and the row says so.
WITH params AS (
    SELECT
        3600 AS saturated_warning_seconds
),
workers AS (
    SELECT a.pid, a.datname,
           GREATEST(0, EXTRACT(EPOCH FROM clock_timestamp() - COALESCE(a.xact_start, a.query_start)))::bigint
               AS running_seconds,
           position('to prevent wraparound' in COALESCE(a.query, '')) > 0 AS wraparound,
           a.query = '<insufficient privilege>' AS hidden,
           v.phase, v.relid, v.heap_blks_total, v.heap_blks_scanned
    FROM pg_stat_activity AS a
    LEFT JOIN pg_stat_progress_vacuum AS v ON v.pid = a.pid
    WHERE a.backend_type = 'autovacuum worker'
),
facts AS (
    SELECT current_setting('autovacuum_max_workers')::int AS max_workers,
           current_setting('autovacuum') AS autovacuum,
           (SELECT count(*) FROM workers) AS running,
           (SELECT count(*) FROM workers WHERE wraparound) AS wraparound_running,
           (SELECT count(*) FROM workers WHERE hidden) AS hidden,
           (SELECT min(running_seconds) FROM workers) AS newest_seconds,
           (SELECT max(running_seconds) FROM workers) AS oldest_seconds
)
SELECT 'autovacuum_workers' AS metric_item,
       f.running::text AS metric_value,
       'workers' AS metric_unit,
       CASE WHEN f.running >= f.max_workers AND f.newest_seconds >= p.saturated_warning_seconds THEN 'WARNING'
            ELSE 'OK' END AS status,
       'running=' || f.running || ', autovacuum_max_workers=' || f.max_workers ||
       ', anti_wraparound=' || f.wraparound_running ||
       ', newest_running_seconds=' || COALESCE(f.newest_seconds::text, 'none') ||
       ', oldest_running_seconds=' || COALESCE(f.oldest_seconds::text, 'none') ||
       ', autovacuum=' || f.autovacuum ||
       ', hidden_workers=' || f.hidden ||
       CASE WHEN f.hidden > 0 THEN ' (the login lacks pg_read_all_stats - pg_monitor: times not read)' ELSE '' END ||
       ', warning_when=all workers busy for ' || p.saturated_warning_seconds || ' s' AS message
FROM facts AS f
CROSS JOIN params AS p
UNION ALL
SELECT * FROM (
    SELECT 'autovacuum :: ' || COALESCE(w.datname, '?') || ' :: ' ||
           COALESCE(CASE WHEN w.datname = current_database() THEN w.relid::regclass::text END,
                    w.relid::text, 'pid ' || w.pid),
           w.running_seconds::text,
           'seconds',
           'LOGGING',
           'database=' || COALESCE(w.datname, '') ||
           ', running_seconds=' || COALESCE(w.running_seconds::text, 'unknown') ||
           ', anti_wraparound=' || w.wraparound ||
           ', phase=' || COALESCE(w.phase, 'unknown') ||
           ', heap_scanned_pct=' ||
           COALESCE(round(100.0 * w.heap_blks_scanned / NULLIF(w.heap_blks_total, 0), 1)::text, 'unknown')
    FROM workers AS w
    ORDER BY w.running_seconds DESC NULLS LAST
    LIMIT 20
) AS detail;
