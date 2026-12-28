-- STORAGE_FILE_PLACEMENT: data/log/tempdb file drive locations (for data-vs-log
-- colocation and tempdb placement) plus recent backup destination drives (backup_path)
-- for the inventory disk_health block. Those rows are logging only (status always OK).
--
-- One graded row per database with a backup in the last @recent_days (0.35.0: ransomware takes the backups kept
-- beside the data - same drive CRITICAL, same host WARNING). It is judged by the best copy of each kind of backup,
-- never by the worst: a FULL written both beside the data and elsewhere survives the drive. Until then one file
-- beside the data was enough for CRITICAL, and eight databases whose backup software takes a copy of its own every
-- night read *same drive*, that copy never named.
--   CRITICAL  every copy of the FULL - or of the DIFF, or of the LOG - on a drive that holds that database's data or
--             log files: the drive failing, or being encrypted, takes the data and that backup together;
--   WARNING   *not read* - beside the copy on the data's drive, another went to a virtual device (backup software) or a
--             tape: msdb names the device, never where its files are kept, so nothing here says *off the host*;
--   WARNING   *same host* - a copy on another drive of the database host: it survives a failed disk, not ransomware,
--             which encrypts every drive the host has;
--   OK        a backup off the host (a UNC share or a URL).
-- The kinds are apart because one is no copy of another: log backups on E: do not save a FULL that lies on the data's
-- drive alone. The worst kind decides, and judged_on names it. A kind that went to devices only is not graded (no path
-- was read), and a backup to NUL is kept nowhere: it is a copy of nothing and counts as none.
-- A Linux path cannot be compared by drive letter here: on the host only, it is WARNING and says
-- that the mount points were not compared. SQL Server 2008 R2 has no STRING_AGG: one example path.
-- A backup of another server restored here is no copy of this server's database: a RESTORE copies its header into
-- msdb, and the path is where that file lay for the restore (2.10.0; 005 has the rule).
--
-- These grades are of the paths the backups were first written to. dbabrain's catalog knows where the copies went, so
-- graders/file_placement.py has the last word on a PLACEMENT row; it reads the same days (store_reads
-- max_age_seconds). The rows travel to it, so a destination is one row per database and drive, not one per file: a
-- log backup every 15 minutes was 2,300 rows a day of one server, 490 KB.
DECLARE @recent_days int = 2;

SELECT
    DB_NAME(mf.database_id) COLLATE DATABASE_DEFAULT + ' | ' + mf.type_desc COLLATE DATABASE_DEFAULT AS metric_item,
    UPPER(LEFT(mf.physical_name, 3)) AS metric_value,
    CAST(NULL AS varchar(32)) AS metric_unit,
    CAST('OK' AS varchar(16)) AS status,
    CAST(LEFT(mf.physical_name, 256) AS varchar(256)) AS message
FROM sys.master_files AS mf
UNION ALL
SELECT
    'BACKUP | ' + bs.database_name COLLATE DATABASE_DEFAULT AS metric_item,
    UPPER(LEFT(bmf.physical_device_name, 3)) AS metric_value,
    CAST(NULL AS varchar(32)) AS metric_unit,
    CAST('OK' AS varchar(16)) AS status,
    CAST(LEFT(MAX(bmf.physical_device_name), 256) AS varchar(256)) AS message
FROM msdb.dbo.backupmediafamily AS bmf
JOIN msdb.dbo.backupset AS bs ON bs.media_set_id = bmf.media_set_id
WHERE bs.backup_finish_date >= DATEADD(DAY, -@recent_days, GETDATE())
  AND bmf.physical_device_name IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM msdb.dbo.restorehistory AS rh
                  WHERE rh.backup_set_id = bs.backup_set_id
                    AND bs.server_name COLLATE DATABASE_DEFAULT
                        <> CAST(SERVERPROPERTY('ServerName') AS nvarchar(128)) COLLATE DATABASE_DEFAULT)
GROUP BY bs.database_name COLLATE DATABASE_DEFAULT, UPPER(LEFT(bmf.physical_device_name, 3))
UNION ALL
SELECT
    'PLACEMENT | ' + p.db AS metric_item,
    CASE p.placed WHEN 4 THEN 'off host' WHEN 1 THEN 'not read' WHEN 0 THEN 'same drive'
                  ELSE 'same host' END AS metric_value,
    CAST(NULL AS varchar(32)) AS metric_unit,
    CAST(CASE p.placed WHEN 4 THEN 'OK' WHEN 0 THEN 'CRITICAL' ELSE 'WARNING' END AS varchar(16)) AS status,
    CAST(LEFT(
        'same_drive_as_data=' + CAST(p.same_drive AS varchar(1))
        + ', off_host=' + CASE WHEN p.placed = 4 THEN '1' ELSE '0' END
        + ', judged_on=' + CASE p.kind WHEN 'D' THEN 'FULL' WHEN 'I' THEN 'DIFF' WHEN 'L' THEN 'LOG' ELSE p.kind END
        + ', kept=' + CASE p.placed
              WHEN 4 THEN 'off the host'
              WHEN 3 THEN 'on another drive of the host'
              WHEN 2 THEN 'on the host'
              WHEN 1 THEN 'on the drive of the data and on a device (backup software or tape) - where that copy is kept is not read'
              ELSE 'on the drive of the data only' END
        + CASE WHEN p.placed = 2 THEN ', mount_points_compared=0' ELSE '' END
        + CASE WHEN p.placed = 1 THEN ', device=' + p.best_dev ELSE '' END
        + ', example=' + CASE WHEN p.placed = 1 THEN p.data_dev ELSE p.best_dev END, 1000) AS varchar(1000)) AS message
FROM (
    SELECT t.db, t.kind, t.placed, t.same_drive, t.best_dev, t.data_dev,
           -- The worst kind of backup decides: beside the data only, then not read; then off the host, which a FULL on a
           -- share is whatever drive its logs are on.
           ROW_NUMBER() OVER (PARTITION BY t.db ORDER BY
               CASE t.placed WHEN 0 THEN 0 WHEN 1 THEN 1 WHEN 4 THEN 2 ELSE 3 END, t.kind) AS worst
    FROM (
        SELECT c.db, c.kind,
               MAX(c.placed) AS placed,
               MAX(CASE WHEN c.placed = 0 THEN 1 ELSE 0 END) AS same_drive,
               MAX(CASE WHEN c.best = 1 THEN c.dev ELSE '' END) AS best_dev,
               MAX(CASE WHEN c.placed = 0 THEN c.dev ELSE '' END) AS data_dev
        FROM (
            SELECT k.db, k.kind, k.dev, k.placed,
                   ROW_NUMBER() OVER (PARTITION BY k.db, k.kind ORDER BY k.placed DESC, k.dev DESC) AS best
            FROM (
                -- Compared per path here: an aggregate cannot hold a subquery (Msg 130).
                -- 4 off the host, 3 another drive, 2 a Linux path, 1 a device (where it keeps is not read), 0 the data's drive.
                SELECT d.db, d.kind, d.dev,
                       CASE WHEN d.device_type IN (5, 7) THEN 1      -- tape, virtual device: its name is no path
                            WHEN d.dev LIKE '\\%' OR d.dev LIKE 'http%' OR d.dev LIKE 's3:%' THEN 4
                            WHEN d.dev LIKE '/%' THEN 2
                            WHEN d.dev LIKE '_:\%' AND EXISTS (
                                SELECT 1 FROM sys.master_files AS f
                                WHERE DB_NAME(f.database_id) COLLATE DATABASE_DEFAULT = d.db
                                  AND UPPER(LEFT(f.physical_name, 3)) COLLATE DATABASE_DEFAULT = UPPER(LEFT(d.dev, 3))) THEN 0
                            WHEN d.dev LIKE '_:\%' THEN 3
                            ELSE 1 END AS placed
                FROM (
                    SELECT DISTINCT
                        bs.database_name COLLATE DATABASE_DEFAULT AS db,
                        bs.type COLLATE DATABASE_DEFAULT AS kind,
                        ISNULL(bmf.device_type, 0) AS device_type,
                        CAST(bmf.physical_device_name AS nvarchar(260)) COLLATE DATABASE_DEFAULT AS dev
                    FROM msdb.dbo.backupmediafamily AS bmf
                    JOIN msdb.dbo.backupset AS bs ON bs.media_set_id = bmf.media_set_id
                    WHERE bs.backup_finish_date >= DATEADD(DAY, -@recent_days, GETDATE())
                      AND bmf.physical_device_name IS NOT NULL
                      AND UPPER(bmf.physical_device_name) NOT IN ('NUL', 'NUL:')
                      AND NOT EXISTS (SELECT 1 FROM msdb.dbo.restorehistory AS rh
                                      WHERE rh.backup_set_id = bs.backup_set_id
                                        AND bs.server_name COLLATE DATABASE_DEFAULT
                                            <> CAST(SERVERPROPERTY('ServerName') AS nvarchar(128)) COLLATE DATABASE_DEFAULT)
                ) AS d
            ) AS k
        ) AS c
        GROUP BY c.db, c.kind
        HAVING MAX(CASE WHEN c.placed <> 1 THEN 1 ELSE 0 END) = 1
    ) AS t
) AS p
WHERE p.worst = 1;
