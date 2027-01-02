-- MAINTENANCE_HEAP_FRAGMENTATION (SQL Server): heaps that need attention.
--
-- 061 (index fragmentation) filters `index_id > 0`, which excludes heaps entirely — a table with
-- no clustered index was never measured by anything in this catalog. Heaps are where the two
-- worst shapes hide:
--
--   * **forwarded records** — an UPDATE that grows a row past its page leaves a pointer behind,
--     and every read of that row costs a second IO. The count only ever goes up until the heap is
--     rebuilt; there is no automatic cleanup.
--   * **empty space** — a heap never reclaims deleted pages for other objects, so a table that
--     was purged still occupies what it occupied at its peak.
--
-- Why this is its own metric and not a filter change in 061: forwarded_record_count is NULL in
-- LIMITED mode, which is the cheap mode 061 relies on to walk every database nightly. Getting it
-- needs SAMPLED, which reads 1% of pages — much heavier. Bolting that onto 061 would have made
-- the working scan slow for everyone; a separate metric can carry its own schedule.
--
-- A heap is asked for by its own object_id (2.11). Until then every heap of a database was asked for at once,
-- `(DB_ID(), NULL, 0, NULL, 'SAMPLED')`, which no version takes (2561, "Parameter 3 is incorrect for this statement"),
-- inside a TRY whose CATCH said nothing: 0 heaps and OK on every server, for as long as the metric existed.
-- dm_db_partition_stats says which heaps are worth the read; the names are three-part, so everything is compiled in the
-- database this runs in (master) and one at compatibility level 80 is read as any other.
--
-- The sample's numbers are not all of the whole heap. From 10,000 pages SAMPLED reads one page of a hundred and answers pages and rows
-- times a hundred; the forwarded records it multiplies on SQL Server 2017 and 2022, and not on 2008 R2 - 1,055 where a read of every page
-- finds 91,779, so no large heap there ever came near 10%. A sampled answer is known by its pages and rows, both whole hundreds; one whose
-- forwarded records are not, or of 2008 R2 and before, is multiplied here. The rows are dm_db_partition_stats' own, exact and free.
--
-- A heap may hold no row and still stand on its pages - 36.5 GB of one table: a heap keeps what a DELETE left. It is listed, whatever its size over
-- the 1000 pages. Its share of forwarded records is worked out once, where nothing is divided by its 0 rows: "rows > 0 AND x / rows" keeps no
-- order in a WHERE, and the metric failed whole on three servers that have such a heap (2.11).
--
-- What could not be read is a row, unit 'unreadable': the database (or the heap) and why. The summary says how many
-- databases of how many were read, and is OK only where all were.
--
-- 1% of a heap of 100 GB is 1 GB of reading. The largest are read first, and no new one is started after @budget_seconds
-- (the definition's timeout is above it: past that the whole answer is lost); one whose sample alone is over
-- @max_sample_pages is not started at all. A table held by a lock is given up after 15 seconds.
--
-- Reports heaps over 1000 pages only (below that neither problem is worth an outage window).
-- The rows of the heaps are LOGGING, as 061's of the indexes are: one finding, not a hundred. The summary grades: WARNING
-- when forwarded records exceed 10% of a heap's rows; free space over 30% of a heap larger than 100 MB is listed.
SET NOCOUNT ON;

DECLARE @budget_seconds int = 900;
DECLARE @max_sample_pages bigint = 200000;
DECLARE @started datetime = GETDATE();
DECLARE @major int = CAST(PARSENAME(CAST(SERVERPROPERTY('ProductVersion') AS varchar(32)), 4) AS int);

IF OBJECT_ID('tempdb..#heap') IS NOT NULL DROP TABLE #heap;
IF OBJECT_ID('tempdb..#todo') IS NOT NULL DROP TABLE #todo;
IF OBJECT_ID('tempdb..#db') IS NOT NULL DROP TABLE #db;
CREATE TABLE #db (db_id int, db_name sysname, why nvarchar(400) NULL);
CREATE TABLE #todo (db_id int, db_name sysname, object_id int, schema_name sysname, table_name sysname, pages bigint, all_pages bigint, row_count bigint, why nvarchar(400) NULL);
CREATE TABLE #heap (db_name sysname, schema_name sysname, table_name sysname, page_count bigint, record_count bigint,
                    forwarded bigint, avg_space_used float, forwarded_pct decimal(9, 1) NULL);

INSERT INTO #db (db_id, db_name, why)
SELECT d.database_id, d.name, CASE WHEN HAS_DBACCESS(d.name) = 1 THEN NULL ELSE N'this login may not use it, or it takes no connection now' END
FROM sys.databases AS d
WHERE d.database_id > 4 AND d.state = 0 AND d.source_database_id IS NULL AND d.is_read_only = 0;

SET LOCK_TIMEOUT 15000;   -- it takes a number, not a variable

DECLARE @id int, @db sysname, @object int, @sql nvarchar(max), @pages bigint;
DECLARE db_cursor CURSOR LOCAL STATIC FOR SELECT db_id, db_name FROM #db WHERE why IS NULL ORDER BY db_name;
OPEN db_cursor; FETCH NEXT FROM db_cursor INTO @id, @db;
WHILE @@FETCH_STATUS = 0
BEGIN
    SET @sql = N'INSERT INTO #todo (db_id, db_name, object_id, schema_name, table_name, pages, all_pages, row_count)
        SELECT @id, @db, o.object_id, s.name, o.name, SUM(p.in_row_used_page_count), SUM(p.used_page_count), SUM(p.row_count)
        FROM ' + QUOTENAME(@db) + N'.sys.dm_db_partition_stats AS p
        JOIN ' + QUOTENAME(@db) + N'.sys.objects AS o ON o.object_id = p.object_id
        JOIN ' + QUOTENAME(@db) + N'.sys.schemas AS s ON s.schema_id = o.schema_id
        WHERE p.index_id = 0 AND o.type = ''U''
        GROUP BY o.object_id, s.name, o.name
        HAVING SUM(p.in_row_used_page_count) > 1000;';
    BEGIN TRY
        EXEC sys.sp_executesql @sql, N'@id int, @db sysname', @id = @id, @db = @db;
    END TRY
    BEGIN CATCH
        UPDATE #db SET why = N'error ' + CAST(ERROR_NUMBER() AS nvarchar(12)) + N': ' + LEFT(ERROR_MESSAGE(), 300) WHERE db_id = @id;
    END CATCH;
    FETCH NEXT FROM db_cursor INTO @id, @db;
END
CLOSE db_cursor; DEALLOCATE db_cursor;

-- The heaps, the largest first.
DECLARE heap_cursor CURSOR LOCAL STATIC FOR SELECT db_id, object_id, all_pages FROM #todo ORDER BY pages DESC, db_id, object_id;
OPEN heap_cursor; FETCH NEXT FROM heap_cursor INTO @id, @object, @pages;
WHILE @@FETCH_STATUS = 0
BEGIN
    IF @pages / 100 > @max_sample_pages
        UPDATE #todo SET why = N'its sample alone is over ' + CAST(@max_sample_pages AS nvarchar(20)) + N' pages' WHERE db_id = @id AND object_id = @object;
    ELSE IF DATEDIFF(second, @started, GETDATE()) >= @budget_seconds
        UPDATE #todo SET why = N'the ' + CAST(@budget_seconds AS nvarchar(12)) + N' seconds of one read were over' WHERE db_id = @id AND object_id = @object;
    ELSE
    BEGIN TRY
        -- One row a partition: a heap is one thing to rebuild, so they are added up.
        INSERT INTO #heap (db_name, schema_name, table_name, page_count, record_count, forwarded, avg_space_used)
        SELECT t.db_name, t.schema_name, t.table_name, SUM(ips.page_count), MAX(t.row_count),
               SUM(ISNULL(ips.forwarded_record_count, 0)
                   * CASE WHEN t.all_pages >= 10000 AND ips.page_count % 100 = 0 AND ips.record_count % 100 = 0
                           AND (@major <= 10 OR ips.forwarded_record_count % 100 <> 0) THEN 100 ELSE 1 END),
               SUM(ips.avg_page_space_used_in_percent * ips.page_count) / NULLIF(SUM(ips.page_count), 0)
        FROM sys.dm_db_index_physical_stats(@id, @object, 0, NULL, 'SAMPLED') AS ips
        JOIN #todo AS t ON t.db_id = ips.database_id AND t.object_id = ips.object_id
        WHERE ips.alloc_unit_type_desc = 'IN_ROW_DATA'
        GROUP BY t.db_name, t.schema_name, t.table_name;
    END TRY
    BEGIN CATCH
        UPDATE #todo SET why = N'error ' + CAST(ERROR_NUMBER() AS nvarchar(12)) + N': ' + LEFT(ERROR_MESSAGE(), 300) WHERE db_id = @id AND object_id = @object;
    END CATCH;
    FETCH NEXT FROM heap_cursor INTO @id, @object, @pages;
END
CLOSE heap_cursor; DEALLOCATE heap_cursor;
SET LOCK_TIMEOUT -1;

DECLARE @databases int = (SELECT COUNT(*) FROM #db), @unread int = (SELECT COUNT(*) FROM #db WHERE why IS NOT NULL);
DECLARE @heaps_unread int = (SELECT COUNT(*) FROM #todo WHERE why IS NOT NULL);
UPDATE #heap SET avg_space_used = ISNULL(avg_space_used, 0),
                 forwarded_pct = CASE WHEN record_count > 0 THEN CAST(forwarded * 100.0 / NULLIF(record_count, 0) AS decimal(9, 1)) ELSE 0 END;
DECLARE @forwarded int = (SELECT COUNT(*) FROM #heap WHERE forwarded_pct >= 10);
DECLARE @empty int = (SELECT COUNT(*) FROM #heap WHERE page_count > 12800 AND avg_space_used < 70);
DECLARE @no_rows int = (SELECT COUNT(*) FROM #heap WHERE record_count = 0);

SELECT metric_item, metric_value, metric_unit, status, message
FROM (
    SELECT
        CAST(h.db_name + N'\' + h.schema_name + N'.' + h.table_name AS varchar(400)) AS metric_item,
        CAST(h.forwarded_pct AS varchar(64)) AS metric_value,
        CAST('percent' AS varchar(32)) AS metric_unit,
        CAST('LOGGING' AS varchar(16)) AS status,
        -- Read back by dbabrain.reports.index_report._kv: every field is a k=v pair, with a separator no name is likely to hold.
        CAST(N'db=' + h.db_name + N' | schema=' + h.schema_name + N' | table=' + h.table_name
             + N' | forwarded_records=' + CAST(h.forwarded AS nvarchar(20))
             + N' | rows=' + CAST(h.record_count AS nvarchar(20))
             + N' | page_count=' + CAST(h.page_count AS nvarchar(20))
             + N' | size_mb=' + CAST(CAST(h.page_count * 8.0 / 1024.0 AS decimal(18, 1)) AS nvarchar(20))
             + N' | page_fullness_pct=' + CAST(CAST(h.avg_space_used AS decimal(5, 1)) AS nvarchar(16))
             + CASE WHEN h.record_count = 0 THEN N' | note=it holds no row, and keeps its pages until it is rebuilt' ELSE N'' END
             + N' | action=ALTER TABLE ... REBUILD (or add a clustered index)' AS varchar(1000)) AS message,
        CASE WHEN h.forwarded_pct >= 10 THEN 1 ELSE 2 END AS sort_rank
    FROM #heap AS h
    WHERE h.forwarded_pct >= 10
       OR (h.page_count > 12800 AND h.avg_space_used < 70)
       OR h.record_count = 0

    UNION ALL

    SELECT CAST('not_read:' + d.db_name AS varchar(400)), 'not read', 'unreadable', 'LOGGING',
           CAST(N'db=' + d.db_name + N' | why=' + REPLACE(d.why, N'|', N' ') AS varchar(1000)), 3
    FROM #db AS d WHERE d.why IS NOT NULL

    UNION ALL

    SELECT CAST('not_read:' + t.db_name + N'\' + t.schema_name + N'.' + t.table_name AS varchar(400)), 'not read', 'unreadable', 'LOGGING',
           CAST(N'db=' + t.db_name + N' | schema=' + t.schema_name + N' | table=' + t.table_name
                + N' | size_mb=' + CAST(CAST(t.pages * 8.0 / 1024.0 AS decimal(18, 1)) AS nvarchar(20))
                + N' | why=' + REPLACE(t.why, N'|', N' ') AS varchar(1000)), 4
    FROM #todo AS t WHERE t.why IS NOT NULL

    UNION ALL

    SELECT
        CAST('heap_fragmentation :: summary' AS varchar(400)) AS metric_item,
        CAST(CAST((SELECT COUNT(*) FROM #heap) AS varchar(12)) AS varchar(64)) AS metric_value,
        CAST('count' AS varchar(32)) AS metric_unit,
        CAST(CASE WHEN @forwarded > 0 THEN 'WARNING' WHEN @empty + @no_rows + @unread + @heaps_unread > 0 THEN 'LOGGING' ELSE 'OK' END AS varchar(16)) AS status,
        CAST(N'heaps_scanned(>1000pg)=' + CAST((SELECT COUNT(*) FROM #heap) AS nvarchar(12))
             + N' forwarded_over_10pct=' + CAST(@forwarded AS nvarchar(12))
             + N' over_30pct_empty(>100MB)=' + CAST(@empty AS nvarchar(12))
             + N' without_a_row=' + CAST(@no_rows AS nvarchar(12))
             + N' databases_read=' + CAST(@databases - @unread AS nvarchar(12)) + N' of ' + CAST(@databases AS nvarchar(12))
             + N' heaps_not_read=' + CAST(@heaps_unread AS nvarchar(12))
             + N' | sampled mode (1% of pages)' AS varchar(1000)) AS message,
        0 AS sort_rank
) AS q
ORDER BY q.sort_rank, q.metric_item;

IF OBJECT_ID('tempdb..#heap') IS NOT NULL DROP TABLE #heap;
IF OBJECT_ID('tempdb..#todo') IS NOT NULL DROP TABLE #todo;
IF OBJECT_ID('tempdb..#db') IS NOT NULL DROP TABLE #db;
