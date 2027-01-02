-- The 2008 R2 variant of 127: the same parts, from what this release has.
--
-- Until 2012 a clerk's memory is two columns: single_pages_kb, taken from the buffer pool, and multi_pages_kb, taken
-- beside it - max server memory bounds the first alone. The pool's own clerk shows the whole pool as its virtual
-- memory, so the data pages and the free ones are read from Buffer Manager's counters, in pages of 8 KB.
-- "Database Cache Memory (KB)" and "Free Memory (KB)" are counters of 2012.
--
-- On one instance (2026-12-28) 20,191 MB of data pages, 5,673 of single pages and 133 free make the 26,000 MB of
-- Total Server Memory; 1,152 of multi pages stand beside it.
--
-- The object that leaks here, MEMOBJ_INDEXSTATSMGR of RTM, counts more than its clerk holds once it is large: 57 GB in a
-- clerk of 38 on one instance (2026-12-29). It is the name to be found, so it is said with whose count that is.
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
       SUM(c.single_pages_kb + c.multi_pages_kb
           + CASE WHEN c.type = 'MEMORYCLERK_SQLBUFFERPOOL' THEN 0
                  ELSE c.virtual_memory_committed_kb + c.shared_memory_committed_kb END)
FROM sys.dm_os_memory_clerks AS c
GROUP BY c.type;

INSERT INTO @parts (item, kb)
SELECT CASE RTRIM(p.counter_name) WHEN 'Database pages' THEN 'data pages' ELSE 'free' END, MAX(p.cntr_value) * 8
FROM sys.dm_os_performance_counters AS p
WHERE RTRIM(p.object_name) LIKE '%:Buffer Manager' AND RTRIM(p.counter_name) IN ('Database pages', 'Free pages')
GROUP BY RTRIM(p.counter_name);

UPDATE p
SET detail = t.object_type + ' ' + CAST(t.mb AS varchar(20)) + ' MB'
           + CASE WHEN t.mb * 1024 > p.kb THEN ' by its own count - more than the part holds' ELSE '' END
FROM @parts AS p
JOIN (
    SELECT s.clerk, s.object_type, s.mb, ROW_NUMBER() OVER (PARTITION BY s.clerk ORDER BY s.mb DESC, s.object_type) AS place
    FROM (
        SELECT c.type AS clerk, o.type AS object_type,
               SUM(CAST(o.pages_allocated_count AS bigint) * o.page_size_in_bytes) / 1048576 AS mb
        FROM sys.dm_os_memory_objects AS o
        JOIN sys.dm_os_memory_clerks AS c
            ON c.page_allocator_address = o.page_allocator_address
        GROUP BY c.type, o.type
    ) AS s
) AS t
    ON t.clerk = p.item AND t.place = 1 AND t.mb >= @min_part_mb;

SELECT @parts_kb = SUM(kb) FROM @parts;
IF @process_kb > @parts_kb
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
             + ', process_in_ram_mb=' + ISNULL(CAST(@process_kb / 1024 AS varchar(20)), 'not read')
             + ', max_server_memory_mb=' + ISNULL((SELECT CAST(value_in_use AS varchar(20)) FROM sys.configurations
                                                  WHERE name = 'max server memory (MB)'), 'not read')
FROM sys.dm_os_performance_counters AS p
WHERE RTRIM(p.object_name) LIKE '%:Memory Manager' AND RTRIM(p.counter_name) = 'Total Server Memory (KB)';
