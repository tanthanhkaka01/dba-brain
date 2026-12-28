-- AVAILABILITY_DATABASE_HEALTH (Oracle variant) - Data Guard health.
--
-- Oracle counterpart of the SQL Server Always On query (011_sqlserver_ag_database_health.sql)
-- and of the PostgreSQL replication query (050_postgresql_replication.sql), so one engine-neutral
-- metric code answers "is replication healthy?" on all three engines.
--
-- Role-aware, in one query:
--   * always: one row for this database's role / open mode / protection mode.
--   * transport + apply lag from v$dataguard_stats, when Data Guard is configured.
--   * one row per remote redo destination, so a broken or gapped destination is visible.
--   * NOT_CONFIGURED when no standby destination exists, mirroring the SQL Server variant
--     rather than reporting nothing on a standalone instance.
--
-- v$dataguard_stats reports lag as an interval string ('+00 00:00:05'). It is converted only when
-- it matches that shape, so an unexpected value degrades to "unparsed"/OK instead of failing the
-- whole collection with ORA-01867.
--
-- Staleness (2.1.0): a lag figure is only as new as the redo it was computed from. DATUM_TIME
-- (11g+) is when the standby last received data for it; Oracle's reference: a DATUM_TIME that
-- stops moving means the standby receives nothing, and the lag figure is then stale - it can read
-- 0 while the standby falls hours behind. A lag row whose datum is datum_stale_warning_seconds old
-- is WARNING whatever its value (900 s: MAA's advice is to set the lag thresholds to at least 15
-- minutes). SYSDATE and DATUM_TIME are both the standby's local time. A value in another shape is
-- left unparsed, never an error.
--
-- A standby whose lag row holds neither a value nor a DATUM_TIME knows no lag at all - it never received redo, or nothing
-- applies it - and was OK (2.10.0): WARNING there. On a primary the rows are empty by design and stay OK.
--
-- gap_status (2.10.0): every state but NO GAP was CRITICAL. LOG SWITCH GAP is the moment after a log switch, before the last
-- log has arrived: OK, and said. RESOLVABLE GAP and LOCALLY UNRESOLVABLE GAP are fetched by the databases themselves, from
-- here or from another standby: WARNING. UNRESOLVABLE GAP needs a person: CRITICAL.
--
-- All thresholds are declared in the top-level params CTE so every number appears once.

WITH params AS (
    SELECT
        3600 AS apply_lag_critical_seconds,
        900  AS apply_lag_warning_seconds,
        1800 AS transport_lag_critical_seconds,
        300  AS transport_lag_warning_seconds,
        900  AS datum_stale_warning_seconds
    FROM dual
)
SELECT
    CAST('database_role' AS varchar2(256)) AS metric_item,
    CAST(d.database_role AS varchar2(64)) AS metric_value,
    CAST(NULL AS varchar2(32)) AS metric_unit,
    CASE
        WHEN d.database_role = 'PRIMARY' AND d.open_mode = 'READ WRITE' THEN 'OK'
        WHEN d.database_role LIKE '%STANDBY%' AND d.open_mode IN ('MOUNTED', 'READ ONLY', 'READ ONLY WITH APPLY') THEN 'OK'
        ELSE 'WARNING'
    END AS status,
    'role=' || d.database_role
        || ', db_unique_name=' || d.db_unique_name
        || ', open_mode=' || d.open_mode
        || ', protection_mode=' || d.protection_mode
        || ', switchover_status=' || d.switchover_status
        || ', force_logging=' || d.force_logging AS message
FROM v$database d

UNION ALL

-- Transport/apply lag. On a standby, apply lag >= 3600s CRITICAL, >= 900s WARNING;
-- transport lag >= 1800s CRITICAL, >= 300s WARNING.
SELECT
    CAST(s.name AS varchar2(256)) AS metric_item,
    CAST(NVL(TO_CHAR(s.lag_seconds), s.value) AS varchar2(64)) AS metric_value,
    CAST(CASE WHEN s.lag_seconds IS NULL THEN NULL ELSE 'seconds' END AS varchar2(32)) AS metric_unit,
    CASE
        WHEN s.name = 'apply lag' AND s.lag_seconds >= p.apply_lag_critical_seconds THEN 'CRITICAL'
        WHEN s.name = 'transport lag' AND s.lag_seconds >= p.transport_lag_critical_seconds THEN 'CRITICAL'
        WHEN s.datum_age_seconds >= p.datum_stale_warning_seconds THEN 'WARNING'
        WHEN s.name = 'apply lag' AND s.lag_seconds >= p.apply_lag_warning_seconds THEN 'WARNING'
        WHEN s.name = 'transport lag' AND s.lag_seconds >= p.transport_lag_warning_seconds THEN 'WARNING'
        WHEN s.value IS NULL AND s.datum_time IS NULL AND r.database_role LIKE '%STANDBY%' THEN 'WARNING'
        ELSE 'OK'
    END AS status,
    'name=' || s.name
        || ', value=' || NVL(s.value, 'NULL')
        || ', lag_seconds=' || NVL(TO_CHAR(s.lag_seconds), 'unparsed')
        || ', unit=' || NVL(s.unit, '')
        || ', time_computed=' || NVL(s.time_computed, '')
        || ', datum_time=' || NVL(s.datum_time, 'NULL')
        || ', datum_age_seconds=' || NVL(TO_CHAR(s.datum_age_seconds), 'unparsed')
        || CASE WHEN s.datum_age_seconds >= p.datum_stale_warning_seconds
                THEN ', stale: no redo received for ' || TO_CHAR(s.datum_age_seconds) || ' s - the lag figure is old'
                WHEN s.value IS NULL AND s.datum_time IS NULL AND r.database_role LIKE '%STANDBY%'
                THEN ', no lag known: this standby has received no redo, or applies none'
           END AS message
FROM
(
    SELECT
        ds.name,
        ds.value,
        ds.unit,
        ds.time_computed,
        ds.datum_time,
        CASE
            WHEN REGEXP_LIKE(ds.datum_time, '^[0-9]{2}/[0-9]{2}/[0-9]{4} [0-9]{2}:[0-9]{2}:[0-9]{2}$')
                THEN ROUND((SYSDATE - TO_DATE(ds.datum_time, 'MM/DD/YYYY HH24:MI:SS')) * 86400)
        END AS datum_age_seconds,
        CASE
            WHEN REGEXP_LIKE(ds.value, '^[+-]?[0-9]+ [0-9]{1,2}:[0-9]{2}:[0-9]{2}')
                THEN EXTRACT(DAY    FROM TO_DSINTERVAL(ds.value)) * 86400
                   + EXTRACT(HOUR   FROM TO_DSINTERVAL(ds.value)) * 3600
                   + EXTRACT(MINUTE FROM TO_DSINTERVAL(ds.value)) * 60
                   + EXTRACT(SECOND FROM TO_DSINTERVAL(ds.value))
        END AS lag_seconds
    FROM v$dataguard_stats ds
    WHERE ds.name IN ('transport lag', 'apply lag')
) s
CROSS JOIN params p
CROSS JOIN v$database r

UNION ALL

-- Remote redo destinations: a destination in ERROR on the primary is CRITICAL.
SELECT
    CAST(ads.dest_name AS varchar2(256)) AS metric_item,
    CAST(ads.status AS varchar2(64)) AS metric_value,
    CAST(NULL AS varchar2(32)) AS metric_unit,
    CASE
        WHEN ads.status = 'VALID' AND NVL(TRIM(ads.gap_status), 'NO GAP') IN ('NO GAP', 'LOG SWITCH GAP') THEN 'OK'
        WHEN ads.status = 'VALID' AND ads.gap_status IN ('RESOLVABLE GAP', 'LOCALLY UNRESOLVABLE GAP') THEN 'WARNING'
        WHEN ads.status = 'ERROR' THEN 'CRITICAL'
        WHEN ads.status IN ('DEFERRED', 'DISABLED') THEN 'WARNING'
        ELSE 'CRITICAL'
    END AS status,
    'dest=' || ads.dest_name
        || ', status=' || ads.status
        || ', type=' || ads.type
        || ', db_unique_name=' || NVL(ads.db_unique_name, '')
        || ', destination=' || NVL(ads.destination, '')
        || ', database_mode=' || NVL(ads.database_mode, '')
        || ', synchronization_status=' || NVL(ads.synchronization_status, '')
        || ', synchronized=' || NVL(ads.synchronized, '')
        || ', gap_status=' || NVL(ads.gap_status, '')
        || ', recovery_mode=' || NVL(ads.recovery_mode, '')
        || ', archived_seq=' || TO_CHAR(ads."ARCHIVED_SEQ#")
        || ', applied_seq=' || TO_CHAR(ads."APPLIED_SEQ#")
        || ', error=' || NVL(ads.error, 'none') AS message
FROM v$archive_dest_status ads
WHERE ads.type <> 'LOCAL'
  AND ads.status <> 'INACTIVE'

UNION ALL

-- Standalone instance: say so explicitly instead of returning nothing.
SELECT
    CAST('data_guard' AS varchar2(256)) AS metric_item,
    CAST('NOT_CONFIGURED' AS varchar2(64)) AS metric_value,
    CAST(NULL AS varchar2(32)) AS metric_unit,
    'OK' AS status,
    'Data Guard is not configured: no remote redo destination is active on this instance.' AS message
FROM dual
WHERE NOT EXISTS
(
    SELECT 1
    FROM v$archive_dest_status
    WHERE type <> 'LOCAL'
      AND status <> 'INACTIVE'
);
