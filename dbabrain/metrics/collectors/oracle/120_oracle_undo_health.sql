-- UNDO_HEALTH (Oracle 10g+): the two errors automatic undo exists to prevent, and the margin before
-- the next one. v$undostat keeps a row a 10 minutes (4 days of them) - Oracle's own record of what
-- undo did, read by every Oracle health check and dbabrain until now by nothing:
--
--   snapshot_too_old    ORA-01555s in the last 24 hours (ssolderrcnt): a query read a block whose
--                       older version undo had already let go - the query failed. WARNING on any.
--   undo_space_errors   ORA-30036s in the last 24 hours (nospaceerrcnt): a transaction could not get
--                       undo space and failed. CRITICAL on any: writes are failing.
--   undo_retention      the 10-minute intervals of the last 24 hours whose longest query ran longer
--                       than the undo retention Oracle could keep then (maxquerylen >
--                       tuned_undoretention): each is an ORA-01555 waiting to happen. WARNING on
--                       any; the longest query and the retention range in the message.
-- Manual undo (rollback segments, undo_management = MANUAL) leaves v$undostat empty: one OK row
-- says so. 10g and later (tuned_undoretention); 8i manages rollback segments by hand and has no
-- variant. The 24-hour window is the params CTE, stated in metric_definitions.json as sql_settings.
WITH params AS (
    SELECT
        24 AS window_hours
    FROM dual
),
settings AS (
    SELECT MAX(DECODE(name, 'undo_management', value)) AS undo_management,
           MAX(DECODE(name, 'undo_retention', value)) AS undo_retention,
           MAX(DECODE(name, 'undo_tablespace', value)) AS undo_tablespace
    FROM v$parameter
    WHERE name IN ('undo_management', 'undo_retention', 'undo_tablespace')
),
stats AS (
    SELECT COUNT(*) AS intervals,
           NVL(SUM(u.ssolderrcnt), 0) AS snapshot_too_old,
           NVL(SUM(u.nospaceerrcnt), 0) AS no_space,
           NVL(MAX(u.maxquerylen), 0) AS longest_query_s,
           NVL(MIN(u.tuned_undoretention), 0) AS tuned_min_s,
           NVL(MAX(u.tuned_undoretention), 0) AS tuned_max_s,
           NVL(SUM(CASE WHEN u.maxquerylen > u.tuned_undoretention THEN 1 ELSE 0 END), 0) AS short_intervals
    FROM v$undostat u, params p
    WHERE u.end_time > SYSDATE - p.window_hours / 24
),
context AS (
    SELECT 'undo_management=' || s.undo_management || ', undo_tablespace=' || NVL(s.undo_tablespace, '-') ||
           ', undo_retention=' || s.undo_retention || ', tuned_undo_retention_s=' || st.tuned_min_s || '..' ||
           st.tuned_max_s || ', longest_query_s=' || st.longest_query_s || ', intervals_read=' || st.intervals ||
           ' (last ' || p.window_hours || 'h)' AS text,
           s.undo_management, st.*
    FROM settings s, stats st, params p
)
SELECT 'snapshot_too_old' AS metric_item,
       TO_CHAR(c.snapshot_too_old) AS metric_value,
       'errors' AS metric_unit,
       CASE WHEN c.snapshot_too_old > 0 THEN 'WARNING' ELSE 'OK' END AS status,
       'ORA-01555 snapshot too old: ' || c.snapshot_too_old || ', ' || c.text AS message
FROM context c
WHERE c.undo_management = 'AUTO'
UNION ALL
SELECT 'undo_space_errors', TO_CHAR(c.no_space), 'errors',
       CASE WHEN c.no_space > 0 THEN 'CRITICAL' ELSE 'OK' END,
       'ORA-30036 unable to extend undo: ' || c.no_space || ', ' || c.text
FROM context c
WHERE c.undo_management = 'AUTO'
UNION ALL
SELECT 'undo_retention', TO_CHAR(c.short_intervals), 'intervals',
       CASE WHEN c.short_intervals > 0 THEN 'WARNING' ELSE 'OK' END,
       'intervals whose longest query outran the undo kept: ' || c.short_intervals || ', ' || c.text
FROM context c
WHERE c.undo_management = 'AUTO'
UNION ALL
SELECT 'undo_management', c.undo_management, 'mode', 'OK',
       'Manual undo (rollback segments): v$undostat holds nothing to read. ' || c.text
FROM context c
WHERE NVL(c.undo_management, 'MANUAL') <> 'AUTO'
