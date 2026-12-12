-- ORACLE_RESTORE_POINTS (Oracle 11g+): guaranteed restore points left behind, and flashback logs.
-- Gap 8 of audits/20261211_audit_metrics_oracle_gap.md (2.1.0).
--
-- A guaranteed restore point (CREATE RESTORE POINT ... GUARANTEE FLASHBACK DATABASE, taken before an
-- upgrade or a release) never ages out: Oracle keeps every flashback log needed to reach it, in the
-- recovery area, until somebody drops it. Forgotten, it fills the FRA, and a full FRA stops the
-- archiver - the instance hangs. Oracle's guide: monitor the space used to meet the guarantee.
-- LOG_FILE_SPACE grades the FRA; this names what is holding it.
--
--   restore_point:<name>   a guaranteed restore point: WARNING when older than
--                          guaranteed_warning_days (7), LOGGING before (taken, reported)
--   flashback_logs         when flashback database is on: the logs' size and the oldest point they
--                          reach, LOGGING
--   restore_points         always one row: the counts, OK
--
-- Normal (not guaranteed) restore points age out with the control file records and are counted
-- only. v$restore_point is from 10gR2; versions are matched by major number, so 10g has no variant.
WITH params AS (
    SELECT
        7 AS guaranteed_warning_days
    FROM dual
)
SELECT
    CAST('restore_point:' || r.name AS varchar2(256)) AS metric_item,
    TO_CHAR(ROUND(SYSDATE - CAST(r.time AS DATE), 1)) AS metric_value,
    CAST('days' AS varchar2(32)) AS metric_unit,
    CASE
        WHEN SYSDATE - CAST(r.time AS DATE) >= p.guaranteed_warning_days THEN 'WARNING'
        ELSE 'LOGGING'
    END AS status,
    'restore_point=' || r.name
        || ', guaranteed=YES'
        || ', created=' || TO_CHAR(r.time, 'YYYY-MM-DD HH24:MI:SS')
        || ', age_days=' || TO_CHAR(ROUND(SYSDATE - CAST(r.time AS DATE), 1))
        || ', storage_mb=' || TO_CHAR(ROUND(NVL(r.storage_size, 0) / 1048576))
        || ', scn=' || TO_CHAR(r.scn)
        || ', guaranteed_warning_days=' || p.guaranteed_warning_days
        || CASE WHEN SYSDATE - CAST(r.time AS DATE) >= p.guaranteed_warning_days
                THEN ', still kept: its flashback logs stay in the recovery area until DROP RESTORE POINT ' || r.name
           END AS message
FROM v$restore_point r
CROSS JOIN params p
WHERE r.guarantee_flashback_database = 'YES'
UNION ALL
SELECT
    CAST('flashback_logs' AS varchar2(256)),
    TO_CHAR(ROUND(f.flashback_size / 1048576)),
    CAST('MB' AS varchar2(32)),
    'LOGGING',
    'flashback_on=' || d.flashback_on
        || ', flashback_size_mb=' || TO_CHAR(ROUND(f.flashback_size / 1048576))
        || ', estimated_size_mb=' || TO_CHAR(ROUND(f.estimated_flashback_size / 1048576))
        || ', oldest_flashback_time=' || TO_CHAR(f.oldest_flashback_time, 'YYYY-MM-DD HH24:MI:SS')
        || ', retention_target_minutes=' || TO_CHAR(f.retention_target)
FROM v$flashback_database_log f
CROSS JOIN v$database d
WHERE d.flashback_on <> 'NO'
UNION ALL
SELECT
    CAST('restore_points' AS varchar2(256)),
    TO_CHAR(COUNT(*)),
    CAST('restore_points' AS varchar2(32)),
    'OK',
    'restore_points=' || COUNT(*)
        || ', guaranteed=' || SUM(CASE WHEN r.guarantee_flashback_database = 'YES' THEN 1 ELSE 0 END)
        || ', flashback_on=' || (SELECT flashback_on FROM v$database)
FROM v$restore_point r
