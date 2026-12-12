-- ORACLE_UNRECOVERABLE_DATAFILES (Oracle 8i and 9i): datafiles changed by a NOLOGGING operation
-- since their last RMAN backup - the 10g+ file's rows without force_logging (9.2 on) and without
-- WITH or CASE (8i). See ../124_oracle_unrecoverable_datafiles.sql for why it matters.
--
-- The 8i estate is backed up by export, which this cannot see: there every file with a NOLOGGING
-- change is LOGGING ("no RMAN datafile backup recorded"), reported and not graded. A database with
-- RMAN backups gets WARNING for a file changed after its newest backup.
SELECT
    'file:' || d.name AS metric_item,
    TO_CHAR(d.unrecoverable_time, 'YYYY-MM-DD HH24:MI:SS') AS metric_value,
    'time' AS metric_unit,
    DECODE(r.backups, 0, 'LOGGING', 'WARNING') AS status,
    'file#=' || d.file# ||
        ', unrecoverable_time=' || TO_CHAR(d.unrecoverable_time, 'YYYY-MM-DD HH24:MI:SS') ||
        ', unrecoverable_change#=' || TO_CHAR(d.unrecoverable_change#) ||
        ', last_rman_backup=' || NVL(TO_CHAR(b.last_backup, 'YYYY-MM-DD HH24:MI:SS'), 'none') ||
        DECODE(r.backups, 0,
            ', not graded: no RMAN datafile backup is recorded in the control file (a user-managed or export backup is not visible here)',
            ', a NOLOGGING change after the newest backup of this file: back the file up again') AS message
FROM v$datafile d,
     (SELECT file#, MAX(completion_time) AS last_backup FROM v$backup_datafile GROUP BY file#) b,
     (SELECT COUNT(*) AS backups FROM v$backup_datafile WHERE file# > 0) r
WHERE d.unrecoverable_time IS NOT NULL
  AND b.file# (+) = d.file#
  AND (b.last_backup IS NULL OR d.unrecoverable_time > b.last_backup)
UNION ALL
SELECT
    'datafiles',
    TO_CHAR(a.files),
    'files',
    'OK',
    'datafiles=' || a.files ||
        ', with_nologging_changes=' || a.nologging ||
        ', rman_datafile_backups=' || r.backups
-- Counts in inline views: 8i refuses a scalar subquery beside an aggregate (ORA-00937, 2026-12-11).
FROM (SELECT COUNT(*) AS files, SUM(DECODE(unrecoverable_time, NULL, 0, 1)) AS nologging FROM v$datafile) a,
     (SELECT COUNT(*) AS backups FROM v$backup_datafile WHERE file# > 0) r
