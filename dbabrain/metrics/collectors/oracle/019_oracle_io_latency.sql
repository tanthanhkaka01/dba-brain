-- PERFORMANCE_IO_LATENCY (Oracle 9i): per-datafile I/O totals from v$filestat, stored, graded by nobody.
--
-- The value is the average since the instance started - all a single query can see, and after weeks of
-- uptime it neither clears nor catches today. So every row is LOGGING (2.1.0; until then >= 50 ms was a
-- WARNING here): ORACLE_FILE_READ_LATENCY_INTERVAL grades each datafile's reads between two stored reads
-- of this file. The raw totals ride in the message (reads, writes, the stall in ms, counters_since) for
-- it and for the report pages, which difference stored collections into the last hour and the last day
-- (dbabrain.lib.report_windows). readtim and writetim are centiseconds, kept only while
-- timed_statistics is on.
SELECT *
FROM (
    SELECT
        CAST(df.name AS varchar2(256)) AS metric_item,
        TO_CHAR(ROUND((fs.readtim + fs.writetim) * 10 / NULLIF(fs.phyrds + fs.phywrts, 0), 2)) AS metric_value,
        CAST('ms' AS varchar2(32)) AS metric_unit,
        'LOGGING' AS status,
        'file=' || df.name ||
            ', avg_io_ms=' || TO_CHAR(ROUND((fs.readtim + fs.writetim) * 10 / NULLIF(fs.phyrds + fs.phywrts, 0), 2)) ||
            ', reads=' || TO_CHAR(fs.phyrds) ||
            ', writes=' || TO_CHAR(fs.phywrts) ||
            ', io_stall_read_ms=' || TO_CHAR(fs.readtim * 10) ||
            ', io_stall_write_ms=' || TO_CHAR(fs.writetim * 10) ||
            ', counters_since=' || TO_CHAR(i.startup_time, 'YYYY-MM-DD HH24:MI:SS') AS message
    FROM v$filestat fs
    JOIN v$datafile df
        ON df.file# = fs.file#
    CROSS JOIN v$instance i
    WHERE fs.phyrds + fs.phywrts > 0
    ORDER BY (fs.readtim + fs.writetim) / NULLIF(fs.phyrds + fs.phywrts, 0) DESC
)
WHERE ROWNUM <= 20;
