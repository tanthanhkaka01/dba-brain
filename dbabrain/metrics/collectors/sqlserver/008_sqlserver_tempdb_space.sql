-- STORAGE_TEMP_SPACE (SQL Server 2012+): how full tempdb is, held to what it may grow to.
--
-- It was held to the size its files have now (2.10.0): files that start small and grow read as full, CRITICAL, with the disk
-- half empty. What they may still take is, a volume at a time, the lesser of the room left on it (sys.dm_os_volume_stats) and
-- of what their MAXSIZE leaves; a file with no growth takes none. The percentage and the grades are of used and free with
-- that room counted; tempdb_used_pct_now is of the files as they are.
SELECT
    CAST('tempdb' AS varchar(256)) AS metric_item,
    CAST(CAST(x.used_pct AS decimal(10,2)) AS varchar(32)) AS metric_value,
    CAST('pct' AS varchar(32)) AS metric_unit,
    CASE
        WHEN x.used_pct >= 95 AND x.free_mb < 1024 THEN 'CRITICAL'
        WHEN x.used_pct >= 85 AND x.free_mb < 2048 THEN 'WARNING'
        WHEN x.used_pct >= 95 THEN 'WARNING'
        ELSE 'OK'
    END AS status,
    CONCAT(
        'tempdb_used_pct=', CAST(CAST(x.used_pct AS decimal(10,2)) AS varchar(32)),
        ', tempdb_used_pct_now=', CAST(CAST(x.used_pct_now AS decimal(10,2)) AS varchar(32)),
        ', can_grow_mb=', CAST(CAST(x.growable_mb AS decimal(19,2)) AS varchar(32)),
        ', total_mb=', CAST(CAST(x.total_mb AS decimal(19,2)) AS varchar(32)),
        ', used_mb=', CAST(CAST(x.used_mb AS decimal(19,2)) AS varchar(32)),
        ', free_mb=', CAST(CAST(x.free_mb AS decimal(19,2)) AS varchar(32)),
        ', user_object_mb=', CAST(CAST(x.user_object_mb AS decimal(19,2)) AS varchar(32)),
        ', internal_object_mb=', CAST(CAST(x.internal_object_mb AS decimal(19,2)) AS varchar(32)),
        ', version_store_mb=', CAST(CAST(x.version_store_mb AS decimal(19,2)) AS varchar(32))
    ) AS message
FROM
(
    SELECT
        s.total_mb, s.free_now_mb + g.growable_mb AS free_mb, s.used_mb, s.user_object_mb, s.internal_object_mb, s.version_store_mb,
        g.growable_mb,
        s.used_mb * 100.0 / NULLIF(s.total_mb, 0) AS used_pct_now,
        s.used_mb * 100.0 / NULLIF(s.total_mb + g.growable_mb, 0) AS used_pct
    FROM
    (
        SELECT
            SUM(total_page_count) * 8.0 / 1024.0 AS total_mb,
            SUM(unallocated_extent_page_count) * 8.0 / 1024.0 AS free_now_mb,
            SUM(user_object_reserved_page_count) * 8.0 / 1024.0 AS user_object_mb,
            SUM(internal_object_reserved_page_count) * 8.0 / 1024.0 AS internal_object_mb,
            SUM(version_store_reserved_page_count) * 8.0 / 1024.0 AS version_store_mb,
            SUM(user_object_reserved_page_count + internal_object_reserved_page_count + version_store_reserved_page_count)
                * 8.0 / 1024.0 AS used_mb
        FROM tempdb.sys.dm_db_file_space_usage
    ) AS s
    CROSS JOIN
    (
        SELECT ISNULL(SUM(CASE WHEN v.files_may_take_mb < v.room_mb THEN v.files_may_take_mb ELSE v.room_mb END), 0) AS growable_mb
        FROM
        (
            SELECT MIN(vs.available_bytes) / 1048576.0 AS room_mb,
                   SUM(CASE WHEN f.growth = 0 THEN 0
                            WHEN f.max_size = -1 THEN 1000000000.0
                            WHEN f.max_size > f.size THEN (CAST(f.max_size AS bigint) - f.size) * 8.0 / 1024.0
                            ELSE 0 END) AS files_may_take_mb
            FROM tempdb.sys.database_files AS f
            CROSS APPLY sys.dm_os_volume_stats(2, f.file_id) AS vs
            WHERE f.type = 0
            -- On Linux the volume has no name: its size tells one from another.
            GROUP BY ISNULL(NULLIF(vs.volume_mount_point, N''), N'?'), vs.total_bytes
        ) AS v
    ) AS g
) AS x;
