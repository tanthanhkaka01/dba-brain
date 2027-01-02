-- MAINTENANCE_INDEX_FRAGMENTATION (SQL Server): significantly fragmented indexes per database.
-- Uses sys.dm_db_index_physical_stats in LIMITED mode (cheap - reads allocation/parent level
-- only) and reports only indexes with > 1000 pages and >= 30% average fragmentation, so tiny
-- indexes (where fragmentation is irrelevant) are ignored. Status: LOGGING at >= 60% (rebuild
-- territory) on the SUMMARY row only - WARNING until 2.1.0, which matched Redgate's default but not
-- Microsoft's current guidance that maintenance "shouldn't be based on fixed fragmentation or page
-- density thresholds alone" ("Maintain indexes optimally"), and LIMITED mode reads no page density; the per-index rows
-- are LOGGING detail. A summary row is always emitted so a clean instance reads OK rather than NO_DATA. Scheduled
-- nightly inside the 01-06 window because it walks every database: on the ERP instance (SALESDB ~1.66 TB) one pass
-- measured 749s, seconds everywhere else.
--
-- ONE ROW PER PARTITION, and the row says which. dm_db_index_physical_stats returns a row per
-- partition, and this collector used to key them all on 'db\table.index'. On a date-partitioned
-- table that published the same index name fourteen times at fourteen different
-- percentages, which reads as a duplicate and is really the whole finding: twelve partitions
-- were at 99% and the maintenance job had never touched one of them. The partition is now part
-- of the identity, but only for indexes that actually have more than one - an unpartitioned
-- index keeps the name it has always had, so its history does not restart.
--
-- LIMITED mode is a deliberate ceiling on what this row can carry. record_count and
-- avg_page_space_used_in_percent (page density) are NULL in LIMITED and need SAMPLED, which on
-- this estate turns a nightly pass into an hours-long scan - one SAMPLED call against a single
-- 13M-row partitioned table measured over two minutes. They are left out rather than bought at
-- that price; STATS_DATE is free and answers the neighbouring question, so it is here.
--
-- A database that could not be read is a row, unit 'unreadable', with why; the summary says how many of how many were
-- read and is OK only where all were (2.11). The statement of each is compiled in the database this runs in (master) and
-- names the other one in three parts: inside a database at compatibility level 80 a function as an argument is a syntax
-- error, and two databases of one server were left out for as long as they were watched, the page saying nothing of it.
-- STATS_DATE answers for the current database alone, so it is asked there, in a statement every level takes.
SET NOCOUNT ON;

IF OBJECT_ID('tempdb..#frag') IS NOT NULL DROP TABLE #frag;
IF OBJECT_ID('tempdb..#db') IS NOT NULL DROP TABLE #db;
CREATE TABLE #db (db_id int, db_name sysname, why nvarchar(400) NULL);
CREATE TABLE #frag (db_id int, object_id int, index_id int, db_name sysname, schema_name sysname NULL, table_name nvarchar(260) NULL,
                    index_name nvarchar(260) NULL, index_type nvarchar(60) NULL,
                    partition_number int NULL, partition_count int NULL,
                    frag float, page_count bigint, stats_updated datetime NULL);

INSERT INTO #db (db_id, db_name, why)
SELECT d.database_id, d.name, CASE WHEN HAS_DBACCESS(d.name) = 1 THEN NULL ELSE N'this login may not use it, or it takes no connection now' END
FROM sys.databases AS d
WHERE d.database_id > 4 AND d.state = 0 AND d.source_database_id IS NULL AND d.is_read_only = 0;

DECLARE @id int, @db sysname, @sql nvarchar(max);
DECLARE db_cursor CURSOR LOCAL STATIC FOR SELECT db_id, db_name FROM #db WHERE why IS NULL ORDER BY db_name;
OPEN db_cursor; FETCH NEXT FROM db_cursor INTO @id, @db;
WHILE @@FETCH_STATUS = 0
BEGIN
    BEGIN TRY
        SET @sql = N'INSERT INTO #frag (db_id, object_id, index_id, db_name, schema_name, table_name, index_name, index_type,
                               partition_number, partition_count, frag, page_count)
            SELECT @id, i.object_id, i.index_id, @db, s.name, o.name, i.name,
                   ips.index_type_desc, ips.partition_number, pc.n,
                   ips.avg_fragmentation_in_percent, ips.page_count
            FROM sys.dm_db_index_physical_stats(@id, NULL, NULL, NULL, ''LIMITED'') AS ips
            JOIN ' + QUOTENAME(@db) + N'.sys.indexes AS i ON i.object_id = ips.object_id AND i.index_id = ips.index_id
            JOIN ' + QUOTENAME(@db) + N'.sys.objects AS o ON o.object_id = ips.object_id
            JOIN ' + QUOTENAME(@db) + N'.sys.schemas AS s ON s.schema_id = o.schema_id
            CROSS APPLY (SELECT COUNT(*) AS n FROM ' + QUOTENAME(@db) + N'.sys.partitions AS p
                         WHERE p.object_id = i.object_id AND p.index_id = i.index_id) AS pc
            WHERE ips.index_id > 0
              AND ips.page_count > 1000
              AND ips.avg_fragmentation_in_percent >= 30
              AND o.type = ''U'';';
        EXEC sys.sp_executesql @sql, N'@id int, @db sysname', @id = @id, @db = @db;
        SET @sql = N'USE ' + QUOTENAME(@db) + N'; UPDATE #frag SET stats_updated = STATS_DATE(object_id, index_id) WHERE db_id = @id;';
        EXEC sys.sp_executesql @sql, N'@id int', @id = @id;
    END TRY
    BEGIN CATCH
        UPDATE #db SET why = N'error ' + CAST(ERROR_NUMBER() AS nvarchar(12)) + N': ' + LEFT(ERROR_MESSAGE(), 300) WHERE db_id = @id;
    END CATCH;
    FETCH NEXT FROM db_cursor INTO @id, @db;
END
CLOSE db_cursor; DEALLOCATE db_cursor;

DECLARE @databases int = (SELECT COUNT(*) FROM #db), @unread int = (SELECT COUNT(*) FROM #db WHERE why IS NOT NULL);

SELECT metric_item, metric_value, metric_unit, status, message
FROM (
    SELECT
        -- The partition suffix only appears on an index that has more than one, so the identity
        -- of every unpartitioned index - and its collected history - is unchanged.
        CAST(f.db_name + N'\' + ISNULL(f.schema_name, N'?') + N'.' + ISNULL(f.table_name, N'?')
             + N'.' + ISNULL(f.index_name, N'?')
             + CASE WHEN ISNULL(f.partition_count, 1) > 1
                    THEN N'#p' + CAST(f.partition_number AS nvarchar(12)) ELSE N'' END
             AS varchar(400)) AS metric_item,
        CAST(CAST(CAST(f.frag AS decimal(5, 1)) AS varchar(16)) AS varchar(64)) AS metric_value,
        CAST('percent' AS varchar(32)) AS metric_unit,
        -- LOGGING, not WARNING: the summary row below already counts the rebuild candidates, and
        -- one warning per index turns a single finding ("31 indexes need a rebuild") into 31 an
        -- operator has to read one by one. 192.0.2.86's neighbour reported 32 of these in a
        -- single pass. The rows stay collected, so "which index" is one query away.
        CAST('LOGGING' AS varchar(16)) AS status,
        -- Read back by dbabrain.reports.index_report._kv, so every field is a k=v pair. size_mb is
        -- derived rather than measured: page_count * 8 KB is what makes "99% fragmented" mean
        -- something, because the cost of the rebuild is the size and nothing else on this row is.
        CAST(N'db=' + f.db_name
             + N' | schema=' + ISNULL(f.schema_name, N'?')
             + N' | table=' + ISNULL(f.table_name, N'?')
             + N' | index=' + ISNULL(f.index_name, N'?')
             + N' | index_type=' + ISNULL(f.index_type, N'?')
             + N' | partition=' + CAST(f.partition_number AS nvarchar(12))
             + N'/' + CAST(ISNULL(f.partition_count, 1) AS nvarchar(12))
             + N' | page_count=' + CAST(f.page_count AS nvarchar(20))
             + N' | size_mb=' + CAST(CAST(f.page_count * 8.0 / 1024 AS decimal(12, 1)) AS nvarchar(24))
             + N' | stats_updated=' + ISNULL(CONVERT(nvarchar(19), f.stats_updated, 126), N'never')
             + N' | action=' + CASE WHEN f.frag >= 60 THEN N'REBUILD' ELSE N'REORGANIZE' END
             AS varchar(1000)) AS message,
        CASE WHEN f.frag >= 60 THEN 1 ELSE 2 END AS sort_rank
    FROM #frag AS f

    UNION ALL

    SELECT CAST('not_read:' + d.db_name AS varchar(400)), 'not read', 'unreadable', 'LOGGING',
           CAST(N'db=' + d.db_name + N' | why=' + REPLACE(d.why, N'|', N' ') AS varchar(1000)), 3
    FROM #db AS d WHERE d.why IS NOT NULL

    UNION ALL

    SELECT
        CAST('index_fragmentation :: summary' AS varchar(400)) AS metric_item,
        CAST(CAST((SELECT COUNT(*) FROM #frag) AS varchar(12)) AS varchar(64)) AS metric_value,
        CAST('count' AS varchar(32)) AS metric_unit,
        CAST(CASE WHEN @unread > 0 OR EXISTS (SELECT 1 FROM #frag WHERE frag >= 60) THEN 'LOGGING' ELSE 'OK' END AS varchar(16)) AS status,
        -- The partitioned count is here because "227 fragmented indexes" and "227 fragmented
        -- partitions of 40 indexes" are different findings and the first one is the wrong one.
        CAST(N'fragmented_indexes(>=30%,>1000pg)=' + CAST((SELECT COUNT(*) FROM #frag) AS nvarchar(12))
             + N' rebuild_candidates(>=60%)=' + CAST((SELECT COUNT(*) FROM #frag WHERE frag >= 60) AS nvarchar(12))
             + N' distinct_indexes=' + CAST((SELECT COUNT(DISTINCT CAST(db_name AS nvarchar(300)) + N'.'
                   + ISNULL(schema_name, N'?') + N'.' + ISNULL(table_name, N'?') + N'.'
                   + ISNULL(index_name, N'?')) FROM #frag) AS nvarchar(12))
             + N' total_mb=' + CAST(CAST((SELECT ISNULL(SUM(page_count), 0) * 8.0 / 1024 FROM #frag) AS decimal(12, 1)) AS nvarchar(24))
             + N' databases_read=' + CAST(@databases - @unread AS nvarchar(12)) + N' of ' + CAST(@databases AS nvarchar(12))
             AS varchar(1000)) AS message,
        0 AS sort_rank
) AS q
ORDER BY q.sort_rank, q.metric_item;

IF OBJECT_ID('tempdb..#frag') IS NOT NULL DROP TABLE #frag;
IF OBJECT_ID('tempdb..#db') IS NOT NULL DROP TABLE #db;
