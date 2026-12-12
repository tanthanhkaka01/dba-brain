-- ORACLE_SERVER_ALERTS (Oracle 10g+): the alerts the database raised itself and has not cleared.
-- Gap 6 of audits/20261211_audit_metrics_oracle_gap.md (2.1.0).
--
-- From 10g Oracle runs its own threshold engine (MMON): tablespace full, recovery area, snapshot too
-- old, a resumable session suspended, a segment that cannot extend, a blocked session or a stuck
-- queue. What is still open is dba_outstanding_alerts - with the reason and the action Oracle
-- suggests. Not a Diagnostics Pack view (19c licensing guide lists DBA_HIST_*, ASH and DBA_ADDM_*).
--
--   alert:<reason_id>:<object>   WARNING - one row per open alert, its message level in the message
--                                (1 is Oracle's critical, 5 its warning). Not CRITICAL: dbabrain's own
--                                metrics grade the same conditions (STORAGE_DATA_FILE_SPACE,
--                                LOG_FILE_SPACE, UNDO_HEALTH) and page on them; this row brings what
--                                Oracle saw that dbabrain does not read.
--   tablespace_alert_thresholds  LOGGING - the database-wide tablespace thresholds are off (NULL).
--                                Oracle sets 85 / 97 in a new database and leaves them NULL after an
--                                upgrade (19c Upgrade Guide): its own tablespace alerts are then off.
--   server_alerts                always one row: how many are open, OK.
--
-- Read-only, no thresholds. In a PDB the views show that container's alerts.
SELECT
    CAST('alert:' || TO_CHAR(a.reason_id) || ':' || NVL(a.object_type, '-') || ':'
         || NVL(a.owner || '.', '') || NVL(a.object_name, '-') AS varchar2(256)) AS metric_item,
    TO_CHAR(a.message_level) AS metric_value,
    CAST('level' AS varchar2(32)) AS metric_unit,
    'WARNING' AS status,
    'reason=' || REPLACE(SUBSTR(a.reason, 1, 300), ',', ';')
        || ', message_level=' || TO_CHAR(a.message_level)
        || ', message_type=' || NVL(a.message_type, 'n/a')
        || ', object_type=' || NVL(a.object_type, 'n/a')
        || ', object=' || NVL(a.owner || '.', '') || NVL(a.object_name, 'n/a')
        || ', since=' || TO_CHAR(a.creation_time, 'YYYY-MM-DD HH24:MI:SS')
        || ', suggested_action=' || NVL(REPLACE(SUBSTR(a.suggested_action, 1, 300), ',', ';'), 'none') AS message
FROM dba_outstanding_alerts a
UNION ALL
SELECT
    CAST('tablespace_alert_thresholds' AS varchar2(256)),
    CAST('OFF' AS varchar2(64)),
    CAST('state' AS varchar2(32)),
    'LOGGING',
    'the database-wide Tablespace Space Usage thresholds are NULL: Oracle''s own tablespace alerts are off '
        || '(as after an upgrade). STORAGE_DATA_FILE_SPACE still grades every tablespace; '
        || 'DBMS_SERVER_ALERT.SET_THRESHOLD turns Oracle''s back on'
FROM dual
WHERE NOT EXISTS (
    SELECT 1 FROM dba_thresholds t
    WHERE t.metrics_name = 'Tablespace Space Usage'
      AND t.object_name IS NULL
      AND (t.warning_value IS NOT NULL OR t.critical_value IS NOT NULL)
)
UNION ALL
SELECT
    CAST('server_alerts' AS varchar2(256)),
    TO_CHAR(COUNT(*)),
    CAST('alerts' AS varchar2(32)),
    'OK',
    'open_server_alerts=' || COUNT(*) || ' (dba_outstanding_alerts)'
FROM dba_outstanding_alerts
