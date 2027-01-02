-- PERFORMANCE_MEMORY_PARTS (Oracle 8i and 9i): the parts of 134, from what these releases have.
--
-- v$sgastat is the same view. The processes' memory is one row, the sum of the sessions' 'session pga memory'
-- (v$sesstat): v$process_memory, which parts it by category, is of 10g R2. 8i has no WITH, so the setting stands in an
-- inline view, and DECODE over SIGN chooses which part is a row of its own and which goes to the rest of its pool.
--
-- It grades nothing (LOGGING). graders/memory_parts.py adds the shares, the order and how much each part grew.
SELECT h.item AS metric_item,
       TO_CHAR(h.bytes / 1048576, 'FM99999999990.0') AS metric_value,
       DECODE(h.item, 'memory', 'summary', 'MB') AS metric_unit,
       'LOGGING' AS status,
       i.said || h.detail AS message
FROM (
    SELECT n.item, SUM(n.bytes) AS bytes, DECODE(MAX(n.small), 1, ', detail=' || TO_CHAR(COUNT(*)) || ' small part(s)', '') AS detail
    FROM (
        SELECT s.area || ': ' || DECODE(SIGN(s.bytes - p.min_part_mb * 1048576), -1, 'the rest', s.name) AS item,
               s.bytes AS bytes,
               DECODE(SIGN(s.bytes - p.min_part_mb * 1048576), -1, 1, 0) AS small
        FROM (
            SELECT area, name, SUM(bytes) AS bytes
            FROM (SELECT NVL(pool, 'SGA') AS area, REPLACE(name, ',', ' ') AS name, bytes FROM v$sgastat WHERE bytes > 0)
            GROUP BY area, name
        ) s, (
            SELECT
                1 AS min_part_mb
            FROM dual
        ) p
    ) n
    GROUP BY n.item
    UNION ALL
    SELECT 'PGA: sessions', NVL(SUM(v.value), 0),
           ', detail=' || TO_CHAR(COUNT(*)) || ' sessions; the largest ' || TO_CHAR(ROUND(MAX(v.value) / 1048576, 1), 'FM99999990.0') || ' MB'
    FROM v$sesstat v, v$statname t
    WHERE t.statistic# = v.statistic#
      AND t.name = 'session pga memory'
    UNION ALL
    SELECT 'memory', SUM(bytes), ', sga_mb=' || TO_CHAR(ROUND(SUM(bytes) / 1048576))
    FROM v$sgastat
) h, (
    SELECT 'started=' || TO_CHAR(startup_time, 'YYYY-MM-DD HH24:MI:SS')
           || ', up_seconds=' || TO_CHAR(ROUND((SYSDATE - startup_time) * 86400)) AS said
    FROM v$instance
) i
