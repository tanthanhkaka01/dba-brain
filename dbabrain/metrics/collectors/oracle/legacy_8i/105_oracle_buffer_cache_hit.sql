-- Oracle 8i incident metric - BUFFER_CACHE_HIT. Buffer cache hit ratio from v$sysstat.
-- Low ratio with rising physical reads points to undersized db_block_buffers / heavy full
-- scans (the PI_WIP_DETAIL disk-read hotspot from the incident).
--
-- The ratio is since instance startup (8i has no v$sysmetric), so it moves over weeks, not minutes.
-- 2.1.0 (audits/20261211_audit_metrics_oracle_gap.md, section 4): a hit ratio is a trend and is
-- never CRITICAL, as on 10g+. Until 2.1.0 this CASE had a `< 80` branch that could not change the
-- result (both branches said WARNING); it is gone. WARNING below warning_below_pct, a sql_setting
-- of this variant, stated one a line in the params view (8i has no WITH).
SELECT
    'buffer_cache_hit_ratio' AS metric_item,
    TO_CHAR(ROUND((1 - (phy.value / (cur.value + con.value))) * 100, 2)) AS metric_value,
    'percent' AS metric_unit,
    CASE
        WHEN (1 - (phy.value / (cur.value + con.value))) * 100 < p.warning_below_pct THEN 'WARNING'
        ELSE 'OK'
    END AS status,
    'db_block_gets=' || cur.value || ', consistent_gets=' || con.value ||
        ', physical_reads=' || phy.value || ', warning_below_pct=' || p.warning_below_pct AS message
FROM (
    SELECT
        90 AS warning_below_pct
    FROM dual
) p, v$sysstat cur, v$sysstat con, v$sysstat phy
WHERE cur.name = 'db block gets'
  AND con.name = 'consistent gets'
  AND phy.name = 'physical reads';
