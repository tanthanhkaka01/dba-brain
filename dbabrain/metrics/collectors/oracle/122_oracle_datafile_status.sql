-- ORACLE_DATAFILE_STATUS (Oracle, 8i to 26ai): a datafile that needs recovery, is offline, or was
-- left in backup mode. Gap 1 of audits/20261211_audit_metrics_oracle_gap.md (2.1.0).
--
-- INSTANCE_STATUS and DATABASE_STATUS read OPEN while a file of the database is missing from it: a
-- file taken offline by a media error, or one restored and never recovered, is data the users
-- cannot reach, and nothing dbabrain read said so. And `ALTER TABLESPACE ... BEGIN BACKUP` (a
-- user-managed hot backup) left on writes whole blocks to redo for every change and keeps the
-- instance from a clean shutdown - a backup script that died between BEGIN and END leaves it on.
--
--   v$datafile status RECOVER, SYSOFF            CRITICAL - the file needs media recovery
--   v$datafile status OFFLINE                    CRITICAL when its tablespace is ONLINE (the file
--                                                went offline by itself, or was offlined alone);
--                                                WARNING when the whole tablespace was taken
--                                                OFFLINE - a DBA's act, still data nobody reaches
--   v$recover_file                               CRITICAL - Oracle's own list of files to recover,
--                                                with the error that put them there
--   v$backup status ACTIVE                       WARNING - the file is in backup mode
--   'datafiles'                                  always one row: the counts, OK - so an answer with
--                                                nothing wrong is still an answer
--
-- Read-only, no thresholds. One file from 8i to 26ai: DECODE and (+) joins, no CASE, WITH or ANSI
-- joins (8i). In a PDB the views show that container's files; in the root, every container's.
SELECT
    'file:' || d.name AS metric_item,
    d.status AS metric_value,
    'status' AS metric_unit,
    DECODE(d.status,
        'RECOVER', 'CRITICAL',
        'SYSOFF', 'CRITICAL',
        'OFFLINE', DECODE(t.status, 'OFFLINE', 'WARNING', 'CRITICAL'),
        'WARNING') AS status,
    'file#=' || d.file# || ', tablespace=' || NVL(v.name, 'n/a') || ', file_status=' || d.status ||
        ', tablespace_status=' || NVL(t.status, 'n/a') || ', enabled=' || d.enabled ||
        DECODE(d.status, 'OFFLINE', DECODE(t.status, 'OFFLINE',
            ', the tablespace was taken offline: its data is not reachable until it is brought online',
            ', offline while its tablespace is online: recover the file and bring it online'),
            ', the file needs media recovery') AS message
FROM v$datafile d, v$tablespace v, dba_tablespaces t
WHERE d.status NOT IN ('ONLINE', 'SYSTEM')
  AND v.ts# (+) = d.ts#
  AND t.tablespace_name (+) = v.name
UNION ALL
SELECT
    'recover:' || NVL(d.name, TO_CHAR(r.file#)),
    NVL(r.error, 'RECOVER'),
    'status',
    'CRITICAL',
    'file#=' || r.file# || ', error=' || NVL(r.error, 'none') ||
        ', change#=' || TO_CHAR(r.change#) ||
        ', since=' || NVL(TO_CHAR(r.time, 'YYYY-MM-DD HH24:MI:SS'), 'n/a') ||
        ', the file is in v$recover_file: it needs media recovery'
FROM v$recover_file r, v$datafile d
WHERE d.file# (+) = r.file#
UNION ALL
SELECT
    'backup_mode:' || NVL(d.name, TO_CHAR(b.file#)),
    'ACTIVE',
    'status',
    'WARNING',
    'file#=' || b.file# ||
        ', in backup mode since=' || NVL(TO_CHAR(b.time, 'YYYY-MM-DD HH24:MI:SS'), 'n/a') ||
        ', BEGIN BACKUP without END BACKUP: every change writes whole blocks to redo; end it with ' ||
        'ALTER TABLESPACE ... END BACKUP once the copy is done'
FROM v$backup b, v$datafile d
WHERE b.status = 'ACTIVE'
  AND d.file# (+) = b.file#
UNION ALL
SELECT
    'datafiles',
    TO_CHAR(a.files),
    'files',
    'OK',
    'datafiles=' || a.files ||
        ', not_online=' || a.not_online ||
        ', to_recover=' || r.files ||
        ', in_backup_mode=' || b.files
-- Each count in its own inline view: 8i refuses a scalar subquery beside an aggregate (ORA-00937,
-- the first run on 1.235 / 1.236, 2026-12-11).
FROM (SELECT COUNT(*) AS files, SUM(DECODE(status, 'ONLINE', 0, 'SYSTEM', 0, 1)) AS not_online FROM v$datafile) a,
     (SELECT COUNT(*) AS files FROM v$recover_file) r,
     (SELECT COUNT(*) AS files FROM v$backup WHERE status = 'ACTIVE') b
