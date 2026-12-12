-- Oracle 8i incident metric - SHARED_POOL_FREE. Free memory per SGA pool (v$sgastat).
-- Low shared-pool free memory precedes ORA-04031. The 8.1.7 profile tuning centred on
-- shared_pool_size, so track free memory here.
--
-- 2.1.0 (audits/20261211_audit_metrics_oracle_gap.md, section 4): never CRITICAL, as on 10g+. A busy
-- shared pool runs near empty by design; the failure is ORA-04031 itself, which ORACLE_ALERT_LOG_FILE
-- reads from the 8i alert log. Under warning_below_mb WARNING (was CRITICAL), under logging_below_mb
-- LOGGING (was WARNING) - sql_settings of this variant, one a line in the params view (no WITH on 8i).
SELECT
    s.pool || ':' || s.name AS metric_item,
    TO_CHAR(ROUND(s.bytes / 1024 / 1024, 2)) AS metric_value,
    'MB' AS metric_unit,
    CASE
        WHEN s.pool = 'shared pool' AND s.bytes / 1024 / 1024 < p.warning_below_mb THEN 'WARNING'
        WHEN s.pool = 'shared pool' AND s.bytes / 1024 / 1024 < p.logging_below_mb THEN 'LOGGING'
        ELSE 'OK'
    END AS status,
    'pool=' || s.pool || ', name=' || s.name || ', free_mb=' || ROUND(s.bytes / 1024 / 1024, 2) AS message
FROM (
    SELECT
        10 AS warning_below_mb,
        25 AS logging_below_mb
    FROM dual
) p, v$sgastat s
WHERE s.name = 'free memory'
ORDER BY s.pool;
