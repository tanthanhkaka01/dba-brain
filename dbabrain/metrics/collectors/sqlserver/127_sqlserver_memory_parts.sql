-- PERFORMANCE_MEMORY_PARTS (SQL Server 2012 and later): what the instance's memory is spent on, one row a part.
--
-- PERFORMANCE_MEMORY_GAUGES says how large the pool is and how much of it is stolen, and stops there. On one server
-- 38 GB of 64 were held by a single object of the optimizer until the next restart, and every page read "at target,
-- nothing waits": the total never moved, while the cache of data pages was pressed from half an hour of page life to
-- seconds. Who holds the memory is what tells that case from a server that is simply busy.
--
--   data pages                       the buffer pool's pages: tables and indexes read from disk
--   free                             held by SQL Server and used by nothing now
--   <a memory clerk's type>          what sys.dm_os_memory_clerks says of it: its pages and the virtual memory it committed;
--                                    MEMORYCLERK_SQLBUFFERPOOL here is the bookkeeping of the pool, its data pages stand above
--   the rest                         the parts under min_part_mb, together
--   outside the memory clerks        what the process holds in RAM beyond all of them: thread stacks, DLLs, a linked
--                                    server's driver. Windows alone: on Linux the process figure is not the process's (012)
--
-- They sum to Total Server Memory: 114,699 of 114,687 MB on one instance, 28,994 of 28,998 on another (2026-12-28).
-- detail is the largest kind of memory object inside a clerk, where one is min_part_mb or more: the name a search finds.
-- The two views do not always agree: an object that counts more than its clerk holds is named all the same, and the count
-- is said to be its own.
--
-- It grades nothing (LOGGING). graders/memory_parts.py adds the shares, the order and how much each part grew.
SET NOCOUNT ON;

DECLARE @min_part_mb int = 1;

DECLARE @started datetime, @head varchar(200), @process_kb bigint, @parts_kb bigint;
SELECT @started = sqlserver_start_time FROM sys.dm_os_sys_info;
SELECT @process_kb = physical_memory_in_use_kb FROM sys.dm_os_process_memory;
SET @head = 'started=' + CONVERT(varchar(19), @started, 120)
          + ', up_seconds=' + CAST(DATEDIFF(second, @started, GETDATE()) AS varchar(12));

DECLARE @parts TABLE (item varchar(128) NOT NULL PRIMARY KEY, kb bigint NOT NULL, detail varchar(200) NULL);

INSERT INTO @parts (item, kb)
SELECT c.type,
       SUM(c.virtual_memory_committed_kb + c.shared_memory_committed_kb
           + CASE WHEN c.type = 'MEMORYCLERK_SQLBUFFERPOOL' THEN 0 ELSE c.pages_kb END)
FROM sys.dm_os_memory_clerks AS c
GROUP BY c.type;

INSERT INTO @parts (item, kb)
SELECT 'data pages', SUM(c.pages_kb)
FROM sys.dm_os_memory_clerks AS c
WHERE c.type = 'MEMORYCLERK_SQLBUFFERPOOL'
HAVING SUM(c.pages_kb) IS NOT NULL;

INSERT INTO @parts (item, kb)
SELECT 'free', MAX(p.cntr_value)
FROM sys.dm_os_performance_counters AS p
WHERE RTRIM(p.object_name) LIKE '%:Memory Manager' AND RTRIM(p.counter_name) = 'Free Memory (KB)'
HAVING MAX(p.cntr_value) IS NOT NULL;

UPDATE p
SET detail = t.object_type + ' ' + CAST(t.mb AS varchar(20)) + ' MB'
           + CASE WHEN t.mb * 1024 > p.kb THEN ' by its own count - more than the part holds' ELSE '' END
FROM @parts AS p
JOIN (
    SELECT s.clerk, s.object_type, s.mb, ROW_NUMBER() OVER (PARTITION BY s.clerk ORDER BY s.mb DESC, s.object_type) AS place
    FROM (
        SELECT c.type AS clerk, o.type AS object_type, SUM(o.pages_in_bytes) / 1048576 AS mb
        FROM sys.dm_os_memory_objects AS o
        JOIN sys.dm_os_memory_clerks AS c
            ON c.page_allocator_address = o.page_allocator_address
        GROUP BY c.type, o.type
    ) AS s
) AS t
    ON t.clerk = p.item AND t.place = 1 AND t.mb >= @min_part_mb;

SELECT @parts_kb = SUM(kb) FROM @parts;
IF @@VERSION NOT LIKE '% on Linux%' AND @process_kb > @parts_kb
    INSERT INTO @parts (item, kb) VALUES ('outside the memory clerks', @process_kb - @parts_kb);

SELECT CAST(r.item AS varchar(256)) AS metric_item,
       CAST(CAST(r.kb / 1024.0 AS decimal(18, 1)) AS varchar(32)) AS metric_value,
       CAST('MB' AS varchar(32)) AS metric_unit,
       CAST('LOGGING' AS varchar(16)) AS status,
       CAST(@head + ISNULL(', detail=' + r.detail, '') AS varchar(1000)) AS message
FROM (
    SELECT item, kb, detail FROM @parts WHERE kb >= @min_part_mb * 1024
    UNION ALL
    SELECT 'the rest', SUM(kb), CAST(COUNT(*) AS varchar(12)) + ' part(s) under ' + CAST(@min_part_mb AS varchar(12)) + ' MB each'
    FROM @parts WHERE kb > 0 AND kb < @min_part_mb * 1024
    HAVING COUNT(*) > 0
) AS r
UNION ALL
SELECT 'memory', CAST(CAST(MAX(p.cntr_value) / 1024.0 AS decimal(18, 1)) AS varchar(32)), 'summary', 'LOGGING',
       @head + ', total_server_memory_mb=' + CAST(MAX(p.cntr_value) / 1024 AS varchar(20))
             + ', process_in_ram_mb=' + CASE WHEN @@VERSION LIKE '% on Linux%' THEN 'not read on Linux'
                                             ELSE ISNULL(CAST(@process_kb / 1024 AS varchar(20)), 'not read') END
             + ', max_server_memory_mb=' + ISNULL((SELECT CAST(value_in_use AS varchar(20)) FROM sys.configurations
                                                  WHERE name = 'max server memory (MB)'), 'not read')
FROM sys.dm_os_performance_counters AS p
WHERE RTRIM(p.object_name) LIKE '%:Memory Manager' AND RTRIM(p.counter_name) = 'Total Server Memory (KB)';
