-- STORAGE_DISK_FREE_SPACE (SQL Server 2012+): the free space of each volume that holds a database file.
--
-- A volume SQL Server cannot name: on Linux sys.dm_os_volume_stats returns volume_mount_point NULL, always (Microsoft
-- Learn, sys.dm_os_volume_stats), and so do volume_id and the logical name. The row then had no item, the pages printed
-- `__collector__` - the name of a collector that failed - over a true reading of 83 GB free, and two volumes would have been
-- one row (2.7.0.74). Such a volume is named by what is read: the folder of the files on it, and the message says
-- named_by=folder. Two folders whose volumes have the same size, and free space within 1 % of that size, are taken for one
-- volume and one row, named by the first of them: nothing read here tells two equal disks, equally full, apart, and the
-- row keeps the smaller free space. A volume with a name reads as it did.
SET NOCOUNT ON;
DECLARE @files TABLE (volume nvarchar(512) COLLATE DATABASE_DEFAULT NULL, folder nvarchar(260) COLLATE DATABASE_DEFAULT,
                      available_bytes bigint, total_bytes bigint);
INSERT INTO @files (volume, folder, available_bytes, total_bytes)
SELECT
    NULLIF(v.volume_mount_point, ''),
    LEFT(mf.physical_name, LEN(mf.physical_name) - PATINDEX('%[/\]%', REVERSE(mf.physical_name))),
    v.available_bytes,
    v.total_bytes
FROM sys.master_files AS mf
CROSS APPLY sys.dm_os_volume_stats(mf.database_id, mf.file_id) AS v;

WITH named AS (
    SELECT
        CASE WHEN f.volume IS NOT NULL THEN f.volume
             ELSE (SELECT MIN(o.folder) FROM @files AS o
                   WHERE o.volume IS NULL AND o.total_bytes = f.total_bytes
                     AND ABS(o.available_bytes - f.available_bytes) <= f.total_bytes / 100) END AS volume,
        CASE WHEN f.volume IS NOT NULL THEN '' ELSE 'folder' END AS named_by,
        f.available_bytes,
        f.total_bytes
    FROM @files AS f
),
disk AS (
    SELECT
        volume AS volume_mount_point,
        MAX(named_by) AS named_by,
        MIN(available_bytes) AS available_bytes,
        MIN(total_bytes) AS total_bytes
    FROM named
    GROUP BY volume
)
SELECT
    CAST(volume_mount_point AS varchar(256)) AS metric_item,
    CAST(CAST(available_bytes / 1024.0 / 1024.0 / 1024.0 AS decimal(19,2)) AS varchar(32)) AS metric_value,
    CAST('GB' AS varchar(32)) AS metric_unit,
    CASE
        WHEN available_bytes / 1024.0 / 1024.0 / 1024.0 < 5
          OR available_bytes * 100.0 / NULLIF(total_bytes, 0) < 5
            THEN 'CRITICAL'
        WHEN available_bytes / 1024.0 / 1024.0 / 1024.0 < 10
          OR available_bytes * 100.0 / NULLIF(total_bytes, 0) < 10
            THEN 'WARNING'
        ELSE 'OK'
    END AS status,
    CONCAT(
        'drive=', volume_mount_point,
        ', free_gb=', CAST(CAST(available_bytes / 1024.0 / 1024.0 / 1024.0 AS decimal(19,2)) AS varchar(32)),
        ', total_gb=', CAST(CAST(total_bytes / 1024.0 / 1024.0 / 1024.0 AS decimal(19,2)) AS varchar(32)),
        ', free_pct=', CAST(CAST(available_bytes * 100.0 / NULLIF(total_bytes, 0) AS decimal(10,2)) AS varchar(32)),
        ', used_pct=', CAST(CAST((total_bytes - available_bytes) * 100.0 / NULLIF(total_bytes, 0) AS decimal(10,2)) AS varchar(32)),
        CASE WHEN named_by = 'folder' THEN ', named_by=folder' ELSE '' END
    ) AS message
FROM disk

UNION ALL

SELECT
    CAST('disk' AS varchar(256)),
    CAST('0' AS varchar(32)),
    CAST('GB' AS varchar(32)),
    'WARNING',
    'No disk volume information visible. Check permission for sys.dm_os_volume_stats.'
WHERE NOT EXISTS (SELECT 1 FROM disk);

-- -- next step check if critical
-- SELECT
--     v.volume_mount_point,
--     MIN(v.available_bytes) AS free_bytes,
--     CAST(MIN(v.available_bytes) / 1024.0 / 1024.0 AS decimal(19,2)) AS free_mb,
--     CAST(MIN(v.available_bytes) / 1024.0 / 1024.0 / 1024.0 AS decimal(19,4)) AS free_gb,
--     CAST(MIN(v.total_bytes) / 1024.0 / 1024.0 / 1024.0 AS decimal(19,2)) AS total_gb
-- FROM sys.master_files AS mf
-- CROSS APPLY sys.dm_os_volume_stats(mf.database_id, mf.file_id) AS v
-- GROUP BY v.volume_mount_point;

-- -- get free space all disk
-- EXEC master.dbo.xp_fixeddrives;