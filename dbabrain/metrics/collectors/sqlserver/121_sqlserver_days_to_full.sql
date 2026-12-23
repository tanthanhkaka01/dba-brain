-- STORAGE_DAYS_TO_FULL (SQL Server 2012+): days until a volume holding data files is full, at the rate
-- the databases on it grew over the last @history_days.
--
-- The 2026-12-11 SQL Server audit, gap 8: STORAGE_DISK_FREE_SPACE grades what is free now (5 / 10 GB or
-- %), which warns in the last hours; DATABASE_DATA_SIZE records sizes and nothing forecasts. Redgate
-- Monitor's default alert is a disk "less than 14 days until full".
--
-- What is read, all of it from the instance in this one run (nothing from dbabrain's store):
-- * each database's growth: the used data its FULL backups carried (msdb.dbo.backupset.backup_size,
--   before compression), the first and the newest FULL inside @history_days, as MB a day. msdb keeps
--   this history whatever dbabrain stored. Only backups of the database that is there now count
--   (database_guid of sys.database_recovery_status): a database restored over keeps no old history.
--   A database with fewer than @min_history_days between those two backups has no rate, and is named.
-- * each volume's free bytes (sys.dm_os_volume_stats), and which databases have data files on it - a
--   database's growth is split over its volumes by the share of its data-file size on each.
-- days_to_full = the volume's free MB / the MB a day of the databases on it. Free space inside the data
-- files is not counted (it needs a read in every database), so the figure errs early, and says so.
-- Grading: < @critical_days CRITICAL, < @warning_days WARNING. A volume whose databases do not grow, or
-- have no rate, is OK and its message says which.
--
-- On Linux SQL Server names no volume (volume_mount_point is NULL there, always), and a NULL joined nothing below: the metric
-- answered no row at all and read as a check that failed (2.7.0.74). Such a volume is named by the folder of its files, as
-- STORAGE_DISK_FREE_SPACE names it (013, where the rule is written).
SET NOCOUNT ON;
DECLARE @history_days int = 30;
DECLARE @min_history_days int = 7;
DECLARE @warning_days int = 14;
DECLARE @critical_days int = 7;

DECLARE @since datetime = DATEADD(day, -@history_days, GETDATE());

DECLARE @full TABLE (database_name nvarchar(128) COLLATE DATABASE_DEFAULT, finished datetime, size_bytes decimal(38,0),
                     rn_first int, rn_last int);
INSERT INTO @full (database_name, finished, size_bytes, rn_first, rn_last)
SELECT
    -- The database's own name and id, not backupset's: history written under another letter case
    -- of the same name is the same database, and must not make it two.
    d.name COLLATE DATABASE_DEFAULT,
    bs.backup_finish_date,
    bs.backup_size,
    ROW_NUMBER() OVER (PARTITION BY d.database_id ORDER BY bs.backup_finish_date ASC),
    ROW_NUMBER() OVER (PARTITION BY d.database_id ORDER BY bs.backup_finish_date DESC)
FROM msdb.dbo.backupset AS bs
JOIN sys.databases AS d
    ON d.name COLLATE DATABASE_DEFAULT = bs.database_name COLLATE DATABASE_DEFAULT
JOIN sys.database_recovery_status AS rs
    ON rs.database_id = d.database_id
WHERE bs.type = 'D'
  AND bs.backup_finish_date >= @since
  AND bs.database_guid = rs.database_guid
  AND d.database_id <> 2;

DECLARE @rate TABLE (database_name nvarchar(128) COLLATE DATABASE_DEFAULT PRIMARY KEY, mb_per_day decimal(19,2) NULL,
                     history_days decimal(10,2) NULL);
INSERT INTO @rate (database_name, mb_per_day, history_days)
SELECT
    f1.database_name,
    CASE WHEN DATEDIFF(hour, f1.finished, f2.finished) >= @min_history_days * 24
         THEN CAST((f2.size_bytes - f1.size_bytes) / 1048576.0
                   / (DATEDIFF(hour, f1.finished, f2.finished) / 24.0) AS decimal(19,2))
         ELSE NULL END,
    CAST(DATEDIFF(hour, f1.finished, f2.finished) / 24.0 AS decimal(10,2))
FROM @full AS f1
JOIN @full AS f2
    ON f2.database_name = f1.database_name AND f2.rn_last = 1
WHERE f1.rn_first = 1;

DECLARE @read TABLE (database_name nvarchar(128) COLLATE DATABASE_DEFAULT, volume nvarchar(512) COLLATE DATABASE_DEFAULT NULL,
                     folder nvarchar(260) COLLATE DATABASE_DEFAULT,
                     size_mb decimal(19,2), available_mb decimal(19,2), total_mb decimal(19,2));
INSERT INTO @read (database_name, volume, folder, size_mb, available_mb, total_mb)
SELECT
    DB_NAME(mf.database_id) COLLATE DATABASE_DEFAULT,
    NULLIF(v.volume_mount_point, '') COLLATE DATABASE_DEFAULT,
    LEFT(mf.physical_name, LEN(mf.physical_name) - PATINDEX('%[/\]%', REVERSE(mf.physical_name))) COLLATE DATABASE_DEFAULT,
    CAST(mf.size AS bigint) * 8.0 / 1024.0,
    v.available_bytes / 1048576.0,
    v.total_bytes / 1048576.0
FROM sys.master_files AS mf
CROSS APPLY sys.dm_os_volume_stats(mf.database_id, mf.file_id) AS v
WHERE mf.type = 0
  AND mf.database_id <> 2;

DECLARE @files TABLE (database_name nvarchar(128) COLLATE DATABASE_DEFAULT, volume nvarchar(512) COLLATE DATABASE_DEFAULT,
                      size_mb decimal(19,2), available_mb decimal(19,2), total_mb decimal(19,2));
INSERT INTO @files (database_name, volume, size_mb, available_mb, total_mb)
SELECT
    f.database_name,
    CASE WHEN f.volume IS NOT NULL THEN f.volume
         ELSE (SELECT MIN(o.folder) FROM @read AS o
               WHERE o.volume IS NULL AND o.total_mb = f.total_mb
                 AND ABS(o.available_mb - f.available_mb) <= f.total_mb / 100) END,
    f.size_mb,
    f.available_mb,
    f.total_mb
FROM @read AS f;

;WITH db_total AS
(
    SELECT database_name, SUM(size_mb) AS db_mb FROM @files GROUP BY database_name
),
share AS
(
    SELECT f.volume, f.database_name, SUM(f.size_mb) / NULLIF(MAX(t.db_mb), 0) AS fraction
    FROM @files AS f
    JOIN db_total AS t ON t.database_name = f.database_name
    GROUP BY f.volume, f.database_name
),
volume AS
(
    SELECT volume, MIN(available_mb) AS available_mb, MIN(total_mb) AS total_mb
    FROM @files GROUP BY volume
),
forecast AS
(
    SELECT
        v.volume,
        v.available_mb,
        v.total_mb,
        SUM(CASE WHEN r.mb_per_day IS NOT NULL THEN r.mb_per_day * s.fraction ELSE 0 END) AS mb_per_day,
        SUM(CASE WHEN r.mb_per_day IS NOT NULL THEN 1 ELSE 0 END) AS databases_with_rate,
        SUM(CASE WHEN r.mb_per_day IS NULL THEN 1 ELSE 0 END) AS databases_without_rate,
        COUNT(*) AS databases
    FROM volume AS v
    JOIN share AS s ON s.volume = v.volume
    LEFT JOIN @rate AS r ON r.database_name = s.database_name
    GROUP BY v.volume, v.available_mb, v.total_mb
)
SELECT
    CAST(f.volume AS varchar(256)) AS metric_item,
    CAST(CASE WHEN f.mb_per_day > 0 THEN CAST(CAST(f.available_mb / f.mb_per_day AS decimal(19,1)) AS varchar(32))
              ELSE '-1' END AS varchar(32)) AS metric_value,
    CAST('days' AS varchar(32)) AS metric_unit,
    CAST(CASE
        WHEN f.mb_per_day > 0 AND f.available_mb / f.mb_per_day < @critical_days THEN 'CRITICAL'
        WHEN f.mb_per_day > 0 AND f.available_mb / f.mb_per_day < @warning_days THEN 'WARNING'
        ELSE 'OK'
    END AS varchar(16)) AS status,
    CAST('drive=' + CAST(f.volume AS varchar(256))
        + ', days_to_full=' + CASE WHEN f.mb_per_day > 0
                                   THEN CAST(CAST(f.available_mb / f.mb_per_day AS decimal(19,1)) AS varchar(32))
                                   ELSE 'not growing' END
        + ', free_mb=' + CAST(CAST(f.available_mb AS decimal(19,0)) AS varchar(32))
        + ', total_mb=' + CAST(CAST(f.total_mb AS decimal(19,0)) AS varchar(32))
        + ', growth_mb_per_day=' + CAST(CAST(f.mb_per_day AS decimal(19,2)) AS varchar(32))
        + ', databases=' + CAST(f.databases AS varchar(10))
        + ', databases_with_rate=' + CAST(f.databases_with_rate AS varchar(10))
        + ', databases_without_rate=' + CAST(f.databases_without_rate AS varchar(10))
        + CASE WHEN f.databases_without_rate > 0
               THEN ', without_rate=' + ISNULL(STUFF((
                        SELECT ' ' + CAST(s2.database_name AS varchar(128))
                        FROM share AS s2
                        LEFT JOIN @rate AS r2 ON r2.database_name = s2.database_name
                        WHERE s2.volume = f.volume AND r2.mb_per_day IS NULL
                        ORDER BY s2.database_name
                        FOR XML PATH('')), 1, 1, ''), '')
                    + ' (fewer than ' + CAST(@min_history_days AS varchar(10)) + ' days between two FULL backups in '
                    + CAST(@history_days AS varchar(10)) + ' days)'
               ELSE '' END
        + ', basis=growth of the used data FULL backups carried; free space inside the files not counted'
        + ', warning_days=' + CAST(@warning_days AS varchar(10))
        + ', critical_days=' + CAST(@critical_days AS varchar(10))
        AS varchar(2000)) AS message
FROM forecast AS f

UNION ALL

SELECT
    CAST('volumes' AS varchar(256)),
    CAST('-1' AS varchar(32)),
    CAST('days' AS varchar(32)),
    CAST('WARNING' AS varchar(16)),
    CAST('No volume holding a data file is visible: sys.dm_os_volume_stats answered nothing (VIEW SERVER STATE).' AS varchar(2000))
WHERE NOT EXISTS (SELECT 1 FROM @files);
