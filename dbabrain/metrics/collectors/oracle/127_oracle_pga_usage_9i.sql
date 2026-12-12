-- ORACLE_PGA_USAGE (Oracle 9i - 11g): the PGA against pga_aggregate_target - the 12c+ file's rows
-- without pga_aggregate_limit, which these versions do not have (19c Reference). The target is a
-- goal the instance may exceed, not a ceiling, so nothing here is graded above LOGGING: the
-- allocated share of the target and the over-allocation count are reported. Why it matters, and the
-- 12c+ grading: ../127_oracle_pga_usage.sql.
WITH s AS (
    SELECT
        MAX(CASE WHEN name = 'total PGA allocated' THEN value END) AS allocated,
        MAX(CASE WHEN name = 'total PGA inuse' THEN value END) AS inuse,
        MAX(CASE WHEN name = 'maximum PGA allocated' THEN value END) AS peak,
        MAX(CASE WHEN name = 'aggregate PGA target parameter' THEN value END) AS target,
        MAX(CASE WHEN name = 'over allocation count' THEN value END) AS over_allocations,
        COUNT(*) AS stats
    FROM v$pgastat
)
SELECT
    CAST('pga_allocated' AS varchar2(256)) AS metric_item,
    TO_CHAR(ROUND(s.allocated * 100 / NULLIF(s.target, 0), 1)) AS metric_value,
    CAST('percent_of_target' AS varchar2(32)) AS metric_unit,
    CASE WHEN s.allocated > s.target AND s.target > 0 THEN 'LOGGING' ELSE 'OK' END AS status,
    'allocated_mb=' || TO_CHAR(ROUND(s.allocated / 1048576))
        || ', inuse_mb=' || TO_CHAR(ROUND(s.inuse / 1048576))
        || ', peak_since_startup_mb=' || TO_CHAR(ROUND(s.peak / 1048576))
        || ', pga_aggregate_target_mb=' || TO_CHAR(ROUND(s.target / 1048576))
        || ', pga_aggregate_limit=none before 12c' AS message
FROM s
WHERE s.stats > 0
UNION ALL
SELECT
    CAST('over_allocation_count' AS varchar2(256)),
    TO_CHAR(s.over_allocations),
    CAST('count' AS varchar2(32)),
    CASE WHEN s.over_allocations > 0 THEN 'LOGGING' ELSE 'OK' END,
    'over_allocation_count=' || TO_CHAR(s.over_allocations)
        || ', counters_since=' || (SELECT TO_CHAR(startup_time, 'YYYY-MM-DD HH24:MI:SS') FROM v$instance)
        || ', since startup: times the instance could not keep to pga_aggregate_target - reported here, '
        || 'its rise between two reads graded by ORACLE_PGA_OVER_ALLOCATION'
FROM s
WHERE s.stats > 0
