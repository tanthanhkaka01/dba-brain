-- ORACLE_PGA_USAGE (Oracle 12c+): PGA allocated against pga_aggregate_limit.
-- Gap 7 of audits/20261211_audit_metrics_oracle_gap.md (2.1.0).
--
-- From 12c the instance has a hard PGA ceiling: past pga_aggregate_limit Oracle terminates the
-- sessions using the most untunable PGA (ORA-04036) - a parallel query, a large sort or a PL/SQL
-- collection can take the application's sessions down with it. Its default is the largest of 2 GB,
-- twice pga_aggregate_target and 3 MB per process (19c Reference), so it is near on a busy instance
-- with a small target. Nothing dbabrain read showed the PGA.
--
--   pga_allocated            'total PGA allocated' as a percent of pga_aggregate_limit:
--                            WARNING at warning_limit_pct (80), CRITICAL at critical_limit_pct (90).
--                            A limit of 0 is no limit: reported, OK.
--   over_allocation_count    'over allocation count': times since startup the instance could not keep
--                            to pga_aggregate_target (Tuning Guide: it should be 0). A counter since
--                            startup, so LOGGING when above 0 - reported, not graded here: one event
--                            months ago would otherwise warn until the next restart. The startup time
--                            rides as counters_since, and the store metric ORACLE_PGA_OVER_ALLOCATION
--                            grades the count's rise between two reads (2.1.0).
--
-- v$pgastat is in-memory, not a pack view. In a PDB it may answer nothing: one LOGGING row says so.
WITH params AS (
    SELECT
        80 AS warning_limit_pct,
        90 AS critical_limit_pct
    FROM dual
),
s AS (
    SELECT
        MAX(CASE WHEN name = 'total PGA allocated' THEN value END) AS allocated,
        MAX(CASE WHEN name = 'total PGA inuse' THEN value END) AS inuse,
        MAX(CASE WHEN name = 'maximum PGA allocated' THEN value END) AS peak,
        MAX(CASE WHEN name = 'aggregate PGA target parameter' THEN value END) AS target,
        MAX(CASE WHEN name = 'over allocation count' THEN value END) AS over_allocations,
        MAX(CASE WHEN name = 'cache hit percentage' THEN value END) AS cache_hit_pct,
        COUNT(*) AS stats
    FROM v$pgastat
),
l AS (
    SELECT MAX(TO_NUMBER(value)) AS limit_bytes FROM v$parameter WHERE name = 'pga_aggregate_limit'
)
SELECT
    CAST('pga_allocated' AS varchar2(256)) AS metric_item,
    TO_CHAR(ROUND(s.allocated * 100 / NULLIF(l.limit_bytes, 0), 1)) AS metric_value,
    CAST('percent_of_limit' AS varchar2(32)) AS metric_unit,
    CASE
        WHEN NVL(l.limit_bytes, 0) = 0 THEN 'OK'
        WHEN s.allocated * 100 / l.limit_bytes >= p.critical_limit_pct THEN 'CRITICAL'
        WHEN s.allocated * 100 / l.limit_bytes >= p.warning_limit_pct THEN 'WARNING'
        ELSE 'OK'
    END AS status,
    'allocated_mb=' || TO_CHAR(ROUND(s.allocated / 1048576))
        || ', inuse_mb=' || TO_CHAR(ROUND(s.inuse / 1048576))
        || ', peak_since_startup_mb=' || TO_CHAR(ROUND(s.peak / 1048576))
        || ', pga_aggregate_target_mb=' || TO_CHAR(ROUND(s.target / 1048576))
        || ', pga_aggregate_limit_mb=' || CASE WHEN NVL(l.limit_bytes, 0) = 0 THEN 'none (0: no limit)'
                                               ELSE TO_CHAR(ROUND(l.limit_bytes / 1048576)) END
        || ', cache_hit_pct=' || NVL(TO_CHAR(s.cache_hit_pct), 'n/a')
        || ', warning_limit_pct=' || p.warning_limit_pct || ', critical_limit_pct=' || p.critical_limit_pct AS message
FROM s CROSS JOIN l CROSS JOIN params p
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
UNION ALL
SELECT
    CAST('pga_allocated' AS varchar2(256)),
    CAST(NULL AS varchar2(64)),
    CAST('percent_of_limit' AS varchar2(32)),
    'LOGGING',
    'not readable in this container (con_id=' || SYS_CONTEXT('USERENV', 'CON_ID')
        || '): v$pgastat answers no rows here - measured on a target connected to the CDB root or a non-CDB'
FROM s
WHERE s.stats = 0
