-- PERFORMANCE_IO_LATENCY (Oracle 10g+): per-datafile read latency over Oracle's own last interval.
-- Gap 9 of audits/20261211_audit_metrics_oracle_gap.md (2.1.0).
--
-- 019_oracle_io_latency.sql (9i, and the 8i file) grades the average since the instance started:
-- after weeks of uptime it cannot move, so a disk that went slow today stays OK, and it mixes
-- single-block reads, multiblock reads and writes. From 10g the instance keeps its own interval
-- figures in memory - not a pack view (19c licensing guide):
--   v$filemetric, group 7: each file's reads and average read time over the last interval (10 min),
--   v$sysmetric, group 2: 'Average Synchronous Single-Block Read Latency' over the last minute (11g+),
-- read here in one collection - nothing is compared with an earlier collection.
--
-- Graded on the interval read time, when the interval had min_reads reads (fewer is not graded: one
-- slow read of an idle file is not a slow disk):
--   WARNING  at warning_read_ms (20)    Oracle: most systems are satisfactory under 10 ms
--   CRITICAL at critical_read_ms (50)   (2 Day + Performance Tuning Guide, Monitoring I/O)
-- metric_value is the interval figure, or empty when the file has none (a PDB may show none). The
-- since-startup totals stay in the message under the names report pages difference across stored
-- rows (reads, writes, io_stall_read_ms, io_stall_write_ms, counters_since - lib.report_windows).
-- average_read_time is in centiseconds (hundredths of a second): x 10 is ms.
WITH params AS (
    SELECT
        20 AS warning_read_ms,
        50 AS critical_read_ms,
        100 AS min_reads
    FROM dual
),
f AS (
    SELECT
        df.name,
        fs.phyrds, fs.phywrts, fs.readtim, fs.writetim,
        fm.physical_reads AS interval_reads,
        ROUND(fm.average_read_time * 10, 2) AS interval_read_ms,
        ROUND(fm.average_write_time * 10, 2) AS interval_write_ms,
        fm.begin_time, fm.end_time
    FROM v$filestat fs
    JOIN v$datafile df ON df.file# = fs.file#
    LEFT JOIN v$filemetric fm ON fm.file_id = fs.file# AND fm.group_id = 7
    WHERE fs.phyrds + fs.phywrts > 0
),
s AS (
    SELECT
        (SELECT MAX(value) FROM v$sysmetric
          WHERE metric_name = 'Average Synchronous Single-Block Read Latency' AND group_id = 2) AS single_block_ms,
        (SELECT MAX(value) FROM v$sysmetric
          WHERE metric_name = 'Physical Read Total IO Requests Per Sec' AND group_id = 2) * 60 AS reads_in_minute,
        (SELECT MAX(end_time) FROM v$sysmetric WHERE group_id = 2) AS end_time
    FROM dual
)
SELECT metric_item, metric_value, metric_unit, status, message
FROM (
    SELECT
        CAST(f.name AS varchar2(256)) AS metric_item,
        TO_CHAR(f.interval_read_ms) AS metric_value,
        CAST('ms' AS varchar2(32)) AS metric_unit,
        CASE
            WHEN f.interval_read_ms IS NULL OR NVL(f.interval_reads, 0) < p.min_reads THEN 'OK'
            WHEN f.interval_read_ms >= p.critical_read_ms THEN 'CRITICAL'
            WHEN f.interval_read_ms >= p.warning_read_ms THEN 'WARNING'
            ELSE 'OK'
        END AS status,
        'file=' || f.name ||
            ', interval_avg_read_ms=' || NVL(TO_CHAR(f.interval_read_ms), 'n/a') ||
            ', interval_avg_write_ms=' || NVL(TO_CHAR(f.interval_write_ms), 'n/a') ||
            ', interval_reads=' || NVL(TO_CHAR(f.interval_reads), 'n/a') ||
            ', interval=' || NVL(TO_CHAR(f.begin_time, 'YYYY-MM-DD HH24:MI:SS') || ' to '
                                 || TO_CHAR(f.end_time, 'YYYY-MM-DD HH24:MI:SS'), 'none') ||
            CASE
                WHEN f.interval_read_ms IS NULL THEN ', not graded: no v$filemetric interval for this file'
                WHEN NVL(f.interval_reads, 0) < p.min_reads THEN ', not graded: under ' || p.min_reads || ' reads in the interval'
            END ||
            ', avg_io_ms_since_startup=' || TO_CHAR(ROUND((f.readtim + f.writetim) * 10 / NULLIF(f.phyrds + f.phywrts, 0), 2)) ||
            ', reads=' || TO_CHAR(f.phyrds) ||
            ', writes=' || TO_CHAR(f.phywrts) ||
            ', io_stall_read_ms=' || TO_CHAR(f.readtim * 10) ||
            ', io_stall_write_ms=' || TO_CHAR(f.writetim * 10) ||
            ', counters_since=' || TO_CHAR(i.startup_time, 'YYYY-MM-DD HH24:MI:SS') AS message,
        NVL(f.interval_read_ms, -1) AS sort_key
    FROM f
    CROSS JOIN params p
    CROSS JOIN v$instance i
    ORDER BY NVL(f.interval_read_ms, -1) DESC
)
WHERE ROWNUM <= 20
UNION ALL
SELECT
    CAST('single_block_read_latency' AS varchar2(256)),
    TO_CHAR(ROUND(s.single_block_ms, 2)),
    CAST('ms' AS varchar2(32)),
    CASE
        WHEN NVL(s.reads_in_minute, 0) < p.min_reads THEN 'OK'
        WHEN s.single_block_ms >= p.critical_read_ms THEN 'CRITICAL'
        WHEN s.single_block_ms >= p.warning_read_ms THEN 'WARNING'
        ELSE 'OK'
    END,
    'single_block_read_ms=' || TO_CHAR(ROUND(s.single_block_ms, 2)) ||
        ', reads_in_minute=' || NVL(TO_CHAR(ROUND(s.reads_in_minute)), 'n/a') ||
        ', interval_end=' || TO_CHAR(s.end_time, 'YYYY-MM-DD HH24:MI:SS') ||
        CASE WHEN NVL(s.reads_in_minute, 0) < p.min_reads
             THEN ', not graded: under ' || p.min_reads || ' reads in the minute' END ||
        ', warning_read_ms=' || p.warning_read_ms || ', critical_read_ms=' || p.critical_read_ms
FROM s
CROSS JOIN params p
WHERE s.single_block_ms IS NOT NULL
