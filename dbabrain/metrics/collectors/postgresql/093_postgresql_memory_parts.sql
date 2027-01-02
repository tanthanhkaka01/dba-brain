-- PERFORMANCE_MEMORY_PARTS (PostgreSQL 10 and later): what the cluster's memory is spent on, one row a part.
--
--   shared: <name>           an area of the shared memory (pg_shmem_allocations, 13+): 'Buffer Blocks' is shared_buffers.
--                            Taken whole at the start; the host counts a page of it once it is used. It does not grow
--   shared: shared_buffers   before 13, from the setting: nothing lists the areas there
--   shared: the rest         the areas under min_part_mb, together
--   processes: <type>        the memory of its own that each kind of process holds, summed: client backends, autovacuum
--                            workers, the checkpointer ... This is what grows: work_mem, a session's cached plans and
--                            relations, an extension that forgets to free
--
-- PostgreSQL tells a session its own memory contexts and nobody else's (pg_backend_memory_contexts), so the processes are
-- read where Linux keeps them: RssAnon of /proc/<pid>/status, the private memory, without the shared pages that VmRSS
-- counts in every process. pg_read_file() reads it: a superuser may, or a login granted EXECUTE on
-- pg_read_file(text, bigint, bigint, boolean) and pg_read_server_files. The path is this file's own and no caller's.
-- A login that may not, or a server that is not on Linux, gets a row that says so, and the shared memory all the same.
--
-- The calls stand inside query_to_xml, as text: PostgreSQL checks EXECUTE on every function of a plan when the plan
-- starts, and a CASE around a plain call is not enough. A process that ended meanwhile is not counted (missing_ok).
--
-- It grades nothing (LOGGING). graders/memory_parts.py adds the shares, the order and how much each part grew.
WITH params AS (
    SELECT
        1 AS min_part_mb
),
head AS (
    SELECT 'started=' || to_char(pg_postmaster_start_time() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')
           || ', up_seconds=' || floor(extract(epoch FROM now() - pg_postmaster_start_time()))::bigint AS said
),
may AS (
    SELECT to_regclass('pg_catalog.pg_shmem_allocations') IS NOT NULL AS listed,
           COALESCE(has_table_privilege(to_regclass('pg_catalog.pg_shmem_allocations')::oid, 'SELECT'), false) AS shared,
           (SELECT r.rolsuper FROM pg_roles AS r WHERE r.rolname = current_user)
           OR (has_function_privilege('pg_read_file(text, bigint, bigint, boolean)', 'EXECUTE')
               AND EXISTS (SELECT 1 FROM pg_roles AS r
                           WHERE r.rolname = 'pg_read_server_files' AND pg_has_role(current_user, r.oid, 'USAGE'))) AS files
),
shared_rows AS (
    SELECT unnest(xpath('/table/row', query_to_xml(
               'SELECT COALESCE(translate(name, ''<>&'', ''''), ''free'') AS name, sum(allocated_size) AS bytes FROM pg_shmem_allocations GROUP BY 1',
               false, false, ''))) AS r
    FROM may WHERE may.listed AND may.shared
),
shared_parts AS (
    SELECT (xpath('/row/name/text()', r))[1]::text AS name, (xpath('/row/bytes/text()', r))[1]::text::numeric AS bytes
    FROM shared_rows
    UNION ALL
    SELECT 'shared_buffers', s.setting::numeric * current_setting('block_size')::numeric
    FROM pg_settings AS s CROSS JOIN may
    WHERE s.name = 'shared_buffers' AND NOT (may.listed AND may.shared)
),
process_rows AS (
    SELECT unnest(xpath('/table/row', query_to_xml(
               'SELECT COALESCE(a.backend_type, ''not named'') AS kind, count(m.kb) AS n, sum(m.kb) AS kb, max(m.kb) AS top_kb '
               || 'FROM pg_stat_activity AS a CROSS JOIN LATERAL (SELECT substring(pg_read_file(''/proc/'' || a.pid || ''/status'', '
               || '0, 16384, true) FROM ''RssAnon:[[:space:]]+([0-9]+)'')::bigint AS kb) AS m GROUP BY 1 HAVING count(m.kb) > 0',
               false, false, ''))) AS r
    FROM may WHERE may.files
),
process_parts AS (
    SELECT (xpath('/row/kind/text()', r))[1]::text AS kind, (xpath('/row/n/text()', r))[1]::text::bigint AS n,
           (xpath('/row/kb/text()', r))[1]::text::numeric AS kb, (xpath('/row/top_kb/text()', r))[1]::text::numeric AS top_kb
    FROM process_rows
),
held AS (
    SELECT 'shared: ' || translate(s.name, ',', ' ') AS item, s.bytes / 1048576 AS mb, NULL::text AS detail
    FROM shared_parts AS s CROSS JOIN params AS p
    WHERE s.bytes >= p.min_part_mb * 1048576
    UNION ALL
    SELECT 'shared: the rest', sum(s.bytes) / 1048576, count(*) || ' part(s) under ' || max(p.min_part_mb) || ' MB each'
    FROM shared_parts AS s CROSS JOIN params AS p
    WHERE s.bytes > 0 AND s.bytes < p.min_part_mb * 1048576
    HAVING count(*) > 0
    UNION ALL
    SELECT 'processes: ' || q.kind, q.kb / 1024, q.n || ' process(es); the largest ' || round(q.top_kb / 1024, 1) || ' MB'
    FROM process_parts AS q
)
SELECT CAST(h.item AS varchar(256)) AS metric_item,
       CAST(round(h.mb, 1) AS varchar(32)) AS metric_value,
       CAST('MB' AS varchar(32)) AS metric_unit,
       CAST('LOGGING' AS varchar(16)) AS status,
       CAST(head.said || COALESCE(', detail=' || h.detail, '') AS varchar(1000)) AS message
FROM held AS h CROSS JOIN head
UNION ALL
SELECT 'memory', CAST(round(sum(h.mb), 1) AS varchar(32)), 'summary', 'LOGGING',
       max(head.said) || ', shared_buffers=' || current_setting('shared_buffers') || ', work_mem=' || current_setting('work_mem')
FROM held AS h CROSS JOIN head
UNION ALL
SELECT 'shared memory', NULL, 'unreadable', 'LOGGING',
       'the login may not read pg_shmem_allocations (grant pg_monitor): shared_buffers alone is listed; from its setting'
FROM may WHERE may.listed AND NOT may.shared
UNION ALL
SELECT 'processes', NULL, 'unreadable', 'LOGGING',
       CASE WHEN NOT may.files
            THEN 'the login may not read /proc through pg_read_file() (a superuser; or EXECUTE on it with pg_read_server_files): '
                 || 'the page of the host lists the memory of all postgres processes together'
            ELSE 'this server has no /proc: the memory of the processes is read on Linux alone' END
FROM may WHERE NOT may.files OR NOT EXISTS (SELECT 1 FROM process_parts)
