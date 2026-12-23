-- Oracle 8i / 9i legacy variant - BACKUP_LAST_RESULT: the newest FULL / DIFF / LOG backup RMAN recorded, one row per
-- type, in the contract of ../022_oracle_last_backup_result.sql (database=, recovery_model=, backup_type=,
-- backup_finish_date=, age_minutes=). Why each type is read the way it is, is said there.
--
-- Until 2.7.0.43 these releases had no variant, so two servers dbabrain exports every night had no backup row at all:
-- UNKNOWN on their pages, NO_DATA in the SLA. The views are here - v$backup_datafile and v$backup_set keep RMAN's
-- record in the control file since 8.0. What 8i has not is the spelling: no WITH (9i), no CROSS / LEFT JOIN (9i), and
-- a CASE it does not take everywhere, so inline views, (+) and DECODE.
--
-- An export (exp) leaves nothing in the control file: on a server backed up that way each row says NULL here, and the
-- metric's grader answers from dbabrain's own catalog (graders/backup_last_result.py).
SELECT
    d.name || ' / ' || t.backup_type AS metric_item,
    NVL(TO_CHAR(ROUND((SYSDATE - l.finish_date) * 24)), '-1') AS metric_value,
    'hours_since_last_backup' AS metric_unit,
    'OK' AS status,
    'database=' || d.name
        || ', recovery_model=' || DECODE(d.log_mode, 'ARCHIVELOG', 'FULL', 'SIMPLE')
        || ', backup_type=' || t.backup_type
        || ', backup_finish_date=' || NVL(TO_CHAR(l.finish_date, 'YYYY-MM-DD HH24:MI:SS'), 'NULL')
        || ', age_minutes=' || NVL(TO_CHAR(TRUNC((SYSDATE - l.finish_date) * 1440)), 'NULL') AS message
FROM v$database d,
     (SELECT 'FULL' AS backup_type, 1 AS type_order FROM dual
      UNION ALL SELECT 'DIFF', 2 FROM dual
      UNION ALL SELECT 'LOG', 3 FROM dual) t,
     (SELECT DECODE(NVL(incremental_level, 0), 0, 'FULL', 'DIFF') AS backup_type, MAX(completion_time) AS finish_date
      FROM v$backup_datafile
      WHERE file# > 0
      GROUP BY DECODE(NVL(incremental_level, 0), 0, 'FULL', 'DIFF')
      UNION ALL
      SELECT 'LOG', MAX(completion_time)
      FROM v$backup_set
      WHERE backup_type = 'L') l
WHERE l.backup_type (+) = t.backup_type
ORDER BY t.type_order
