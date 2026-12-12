-- ORACLE_UNRECOVERABLE_DATAFILES (Oracle 10g+): datafiles changed by a NOLOGGING operation since
-- their last backup, and whether the database forces logging. Gap 3 of
-- audits/20261211_audit_metrics_oracle_gap.md (2.1.0).
--
-- A direct-path load, an index rebuild or a CREATE TABLE AS SELECT with NOLOGGING writes no redo for
-- the blocks it makes. A restore of the file from a backup older than that operation, rolled forward
-- through the archived logs, leaves those blocks soft-corrupt (ORA-01578 / ORA-26040 when read) -
-- and on a Data Guard standby they are corrupt at once. Oracle keeps the time of the last such
-- operation per file (v$datafile.unrecoverable_time); RMAN's REPORT UNRECOVERABLE compares it with
-- the file's last backup, and this does the same from v$backup_datafile.
--
--   file:<name>      WARNING - a NOLOGGING change after the file's newest RMAN backup (or a file
--                    with no RMAN backup in a database that has some): back it up again
--                    LOGGING - a NOLOGGING change, and no RMAN datafile backup recorded in the
--                    control file at all: a user-managed or export backup cannot be seen here, so
--                    it is reported and not graded
--   force_logging    WARNING when it is NO and a standby destination is configured (NOLOGGING then
--                    breaks the standby); LOGGING when NO without one; OK when YES
--   datafiles        always one row: the counts, OK
--
-- Files whose newest RMAN backup is after their last NOLOGGING change are fine and get no row of
-- their own. Read-only, no thresholds. In a PDB the views show that container's files and backups.
WITH files AS (
    SELECT
        d.file#,
        d.name,
        d.unrecoverable_time,
        d.unrecoverable_change#,
        (SELECT MAX(b.completion_time) FROM v$backup_datafile b WHERE b.file# = d.file#) AS last_backup
    FROM v$datafile d
    WHERE d.unrecoverable_time IS NOT NULL
),
rman AS (
    SELECT COUNT(*) AS backups FROM v$backup_datafile WHERE file# > 0
)
SELECT
    CAST('file:' || f.name AS varchar2(256)) AS metric_item,
    TO_CHAR(f.unrecoverable_time, 'YYYY-MM-DD HH24:MI:SS') AS metric_value,
    CAST('time' AS varchar2(32)) AS metric_unit,
    CASE
        WHEN r.backups = 0 THEN 'LOGGING'
        ELSE 'WARNING'
    END AS status,
    'file#=' || f.file# ||
        ', unrecoverable_time=' || TO_CHAR(f.unrecoverable_time, 'YYYY-MM-DD HH24:MI:SS') ||
        ', unrecoverable_change#=' || TO_CHAR(f.unrecoverable_change#) ||
        ', last_rman_backup=' || NVL(TO_CHAR(f.last_backup, 'YYYY-MM-DD HH24:MI:SS'), 'none') ||
        CASE
            WHEN r.backups = 0 THEN ', not graded: no RMAN datafile backup is recorded in the control file (a user-managed or export backup is not visible here)'
            ELSE ', a NOLOGGING change after the newest backup of this file: a restore from that backup leaves the blocks corrupt - back the file up again'
        END AS message
FROM files f
CROSS JOIN rman r
WHERE f.last_backup IS NULL OR f.unrecoverable_time > f.last_backup
UNION ALL
SELECT
    CAST('force_logging' AS varchar2(256)),
    d.force_logging,
    CAST('setting' AS varchar2(32)),
    CASE
        WHEN d.force_logging = 'YES' THEN 'OK'
        WHEN s.standby_dests > 0 THEN 'WARNING'
        ELSE 'LOGGING'
    END,
    'force_logging=' || d.force_logging || ', standby_destinations=' || s.standby_dests ||
        CASE
            WHEN d.force_logging <> 'YES' AND s.standby_dests > 0
                THEN ', a NOLOGGING operation on the primary leaves its blocks corrupt on the standby: ALTER DATABASE FORCE LOGGING'
        END
FROM v$database d
CROSS JOIN (SELECT COUNT(*) AS standby_dests FROM v$archive_dest
            WHERE target = 'STANDBY' AND status NOT IN ('INACTIVE', 'DISABLED')) s
UNION ALL
SELECT
    CAST('datafiles' AS varchar2(256)),
    TO_CHAR(COUNT(*)),
    CAST('files' AS varchar2(32)),
    'OK',
    'datafiles=' || COUNT(*) ||
        ', with_nologging_changes=' || SUM(CASE WHEN d.unrecoverable_time IS NOT NULL THEN 1 ELSE 0 END) ||
        ', rman_datafile_backups=' || (SELECT backups FROM rman)
FROM v$datafile d
