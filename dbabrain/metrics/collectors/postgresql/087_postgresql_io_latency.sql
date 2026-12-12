-- PERFORMANCE_IO_LATENCY (PostgreSQL 16+): I/O time per operation, from pg_stat_io (audit
-- 2026-12-11, gap 9). The SQL Server variant reads sys.dm_io_virtual_file_stats per file; PostgreSQL
-- has no per-file counters, and pg_stat_io is its nearest: reads, writes and fsyncs with their time,
-- per backend type (client backend, checkpointer, background writer, autovacuum ...), object
-- (relation, temp relation; wal from 18) and context (normal, vacuum, bulkread, bulkwrite).
--
-- **The same row contract as SQL Server's**, so the pages read it alike: one row per
-- "<backend_type> / <object> / <context>" with any I/O, the slower average of read and write the
-- value; reads=, writes=, io_stall_read_ms=, io_stall_write_ms=, bytes_read=, bytes_written=,
-- counters_since= in the message. **Graded by nobody here (2.1.0)**, as SQL Server's: the value is an
-- average since the counters started (the later of the start and stats_reset), which after weeks
-- neither clears nor catches today, so every row is LOGGING. POSTGRES_IO_READ_LATENCY_INTERVAL grades
-- the reads between two stored reads of this file; until 2.1.0 a 200 / 500 ms average over 1000
-- operations was graded here.
--
-- Also here, recorded not graded: client backends' writes and fsyncs - a client backend writing or
-- fsyncing its own dirty buffers means shared_buffers or the background writer is too small
-- (pg_stat_io's own documentation).
--
-- **Times need track_io_timing** (track_wal_io_timing for the WAL rows): off, every time is a flat 0
-- and a 0 ms latency would be printed that was never measured. Then one LOGGING row, "io_timing",
-- says so and nothing else is written. Bytes: read_bytes / write_bytes from 18, op_bytes x the count on
-- 16 - 17, both read through to_jsonb. Before 16 there is no pg_stat_io: unsupported variant.
WITH timing AS (
    SELECT current_setting('track_io_timing') = 'on' AS relation_io,
           COALESCE(current_setting('track_wal_io_timing', true), 'off') = 'on' AS wal_io
),
io AS (
    SELECT s.backend_type, s.object, s.context,
           COALESCE(s.reads, 0)::bigint AS reads,
           COALESCE(s.writes, 0)::bigint AS writes,
           COALESCE(s.fsyncs, 0)::bigint AS fsyncs,
           round(COALESCE(s.read_time, 0)::numeric, 3) AS read_ms,
           round(COALESCE(s.write_time, 0)::numeric, 3) AS write_ms,
           round(COALESCE(s.fsync_time, 0)::numeric, 3) AS fsync_ms,
           COALESCE((r.j ->> 'read_bytes')::numeric, COALESCE(s.reads, 0) * (r.j ->> 'op_bytes')::numeric) AS bytes_read,
           COALESCE((r.j ->> 'write_bytes')::numeric, COALESCE(s.writes, 0) * (r.j ->> 'op_bytes')::numeric) AS bytes_written,
           to_char(GREATEST(pg_postmaster_start_time(), s.stats_reset), 'YYYY-MM-DD HH24:MI:SS') AS counters_since
    FROM pg_stat_io AS s
    CROSS JOIN LATERAL (SELECT to_jsonb(s) AS j) AS r
    CROSS JOIN timing AS t
    WHERE COALESCE(s.reads, 0) + COALESCE(s.writes, 0) > 0
      AND CASE WHEN s.object = 'wal' THEN t.wal_io ELSE t.relation_io END
),
averaged AS (
    SELECT io.*,
           round(io.read_ms / NULLIF(io.reads, 0), 2) AS avg_read_ms,
           round(io.write_ms / NULLIF(io.writes, 0), 2) AS avg_write_ms
    FROM io
)
SELECT CAST(a.backend_type || ' / ' || a.object || ' / ' || a.context AS varchar(512)) AS metric_item,
       CAST(GREATEST(COALESCE(a.avg_read_ms, 0), COALESCE(a.avg_write_ms, 0)) AS varchar(32)) AS metric_value,
       CAST('ms' AS varchar(32)) AS metric_unit,
       CAST('LOGGING' AS varchar(16)) AS status,
       CAST('backend_type=' || a.backend_type
           || ', object=' || a.object
           || ', context=' || a.context
           || ', avg_read_latency_ms=' || COALESCE(a.avg_read_ms::text, '0')
           || ', avg_write_latency_ms=' || COALESCE(a.avg_write_ms::text, '0')
           || ', reads=' || a.reads
           || ', writes=' || a.writes
           || ', io_stall_read_ms=' || a.read_ms
           || ', io_stall_write_ms=' || a.write_ms
           || ', fsyncs=' || a.fsyncs
           || ', fsync_ms=' || a.fsync_ms
           || ', bytes_read=' || COALESCE(a.bytes_read::text, 'unknown')
           || ', bytes_written=' || COALESCE(a.bytes_written::text, 'unknown')
           || ', counters_since=' || a.counters_since
           || CASE WHEN a.backend_type = 'client backend' AND (a.writes > 0 OR a.fsyncs > 0)
                   THEN ', note=client backends write their own buffers: shared_buffers or the background writer may be small'
                   ELSE '' END AS varchar(1000)) AS message
FROM averaged AS a
UNION ALL
SELECT CAST('io_timing' AS varchar(512)),
       CAST(NULL AS varchar(32)),
       CAST('ms' AS varchar(32)),
       CAST('LOGGING' AS varchar(16)),
       CAST('track_io_timing=' || current_setting('track_io_timing')
           || ', track_wal_io_timing=' || COALESCE(current_setting('track_wal_io_timing', true), 'none')
           || ': I/O time is not measured, so no latency is written. Turn track_io_timing on to read it.'
           AS varchar(1000))
FROM timing AS t
WHERE NOT t.relation_io;
