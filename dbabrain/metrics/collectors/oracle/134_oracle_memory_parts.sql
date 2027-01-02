-- PERFORMANCE_MEMORY_PARTS (Oracle 10g R2 and later): what the instance's memory is spent on, one row a part.
--
--   SGA: <name>              what belongs to no pool: the buffer cache, the log buffer, the fixed area (v$sgastat)
--   <pool>: <name>           a component of the shared, large, java or streams pool; its free memory is one of them
--   <pool>: the rest         the components under min_part_mb, together: a shared pool has several hundred
--   PGA: <category>          the processes' own memory: SQL, PL/SQL, Other, Freeable (v$process_memory)
--
-- SHARED_POOL_FREE says how much of a pool is left and ORACLE_PGA_USAGE how near the PGA is to its limit; neither says
-- who took it. A component of the shared pool that grows and is never aged out is ORA-04031 some weeks later, and
-- PL/SQL that grows is a session that keeps its collections.
--
-- v$process_memory and v$sgastat are in-memory and no pack's. In a pluggable database they answer what it may see.
-- It grades nothing (LOGGING). graders/memory_parts.py adds the shares, the order and how much each part grew.
WITH params AS (
    SELECT
        1 AS min_part_mb
    FROM dual
),
head AS (
    SELECT 'started=' || TO_CHAR(startup_time, 'YYYY-MM-DD HH24:MI:SS')
           || ', up_seconds=' || TO_CHAR(ROUND((SYSDATE - startup_time) * 86400)) AS said
    FROM v$instance
),
parts AS (
    SELECT NVL(s.pool, 'SGA') AS area, REPLACE(s.name, ',', ' ') AS name, SUM(s.bytes) AS bytes
    FROM v$sgastat s
    GROUP BY NVL(s.pool, 'SGA'), REPLACE(s.name, ',', ' ')
    UNION ALL
    SELECT 'PGA', m.category, SUM(m.allocated)
    FROM v$process_memory m
    GROUP BY m.category
),
held AS (
    SELECT area || ': ' || name AS item, bytes, CAST(NULL AS varchar2(200)) AS detail
    FROM parts CROSS JOIN params
    WHERE bytes >= min_part_mb * 1048576
    UNION ALL
    SELECT area || ': the rest', SUM(bytes), TO_CHAR(COUNT(*)) || ' part(s) under ' || TO_CHAR(MAX(min_part_mb)) || ' MB each'
    FROM parts CROSS JOIN params
    WHERE bytes > 0 AND bytes < min_part_mb * 1048576
    GROUP BY area
)
SELECT
    CAST(h.item AS varchar2(256)) AS metric_item,
    CAST(TO_CHAR(h.bytes / 1048576, 'FM99999999990.0') AS varchar2(32)) AS metric_value,
    CAST('MB' AS varchar2(32)) AS metric_unit,
    CAST('LOGGING' AS varchar2(16)) AS status,
    CAST(head.said || CASE WHEN h.detail IS NOT NULL THEN ', detail=' || h.detail END AS varchar2(1000)) AS message
FROM held h CROSS JOIN head
UNION ALL
SELECT 'memory', TO_CHAR(SUM(p.bytes) / 1048576, 'FM99999999990.0'), 'summary', 'LOGGING',
       MAX(head.said)
       || ', sga_mb=' || TO_CHAR(ROUND(SUM(CASE WHEN p.area <> 'PGA' THEN p.bytes ELSE 0 END) / 1048576))
       || ', pga_mb=' || TO_CHAR(ROUND(SUM(CASE WHEN p.area = 'PGA' THEN p.bytes ELSE 0 END) / 1048576))
FROM parts p CROSS JOIN head
