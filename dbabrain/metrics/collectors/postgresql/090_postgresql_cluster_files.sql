-- DATABASE_FILE_INVENTORY (PostgreSQL 10 and later): where the cluster keeps its files and what each place comes to - the
-- tablespaces, the databases in them, the write-ahead log and the server's own log.
--
-- A list, and it grades nothing: the write-ahead log is LOG_FILE_SPACE's. The server page prints it as one table.
--
-- PostgreSQL keeps a table in files of its own, thousands of them, cut at 1 GB and named by number: nobody sizes one, and none
-- states a growth or a limit - each grows until its volume is full. So the rows are the folders a person looks after. The
-- volume they grow on is STORAGE_DISK_FREE_SPACE's.
--
-- What the login may not read is listed without its size and says so. pg_ls_waldir() and pg_ls_logdir() are called inside
-- query_to_xml, from their text: PostgreSQL checks EXECUTE on every function of a plan when the plan starts, so a CASE around a
-- plain call is not enough (007_postgresql_wal_space.sql).
--
-- One line a fact, " | " between them and the path last: a path may hold a comma.
WITH place AS (
    SELECT
        (SELECT setting FROM pg_settings WHERE name = 'data_directory') AS data_dir,
        (SELECT setting FROM pg_settings WHERE name = 'log_directory') AS log_dir,
        current_setting('logging_collector') = 'on' AS keeps_log,
        pg_has_role('pg_read_all_stats', 'USAGE') AS reads_sizes,
        has_function_privilege('pg_ls_waldir()', 'EXECUTE') AS reads_wal,
        has_function_privilege('pg_ls_logdir()', 'EXECUTE') AS reads_log
),
listed AS (
    SELECT
        1 AS sort_group,
        'tablespace:' || t.spcname AS metric_item,
        CASE WHEN p.reads_sizes OR has_tablespace_privilege(t.oid, 'CREATE') THEN pg_tablespace_size(t.oid) END AS bytes,
        'kind=tablespace | group=' || t.spcname AS said,
        'growth=as needed | max_mb=unlimited' AS grows,
        COALESCE(NULLIF(pg_tablespace_location(t.oid), ''),
                 p.data_dir || CASE t.spcname WHEN 'pg_global' THEN '/global' ELSE '/base' END) AS path
    FROM pg_tablespace AS t
    CROSS JOIN place AS p
    UNION ALL
    SELECT
        2,
        'database:' || d.datname,
        CASE WHEN p.reads_sizes OR has_database_privilege(d.oid, 'CONNECT') THEN pg_database_size(d.oid) END,
        'kind=database | database=' || d.datname || ' | group=' || t.spcname
            || CASE WHEN d.datallowconn THEN '' ELSE ' | state=takes no connection' END,
        'growth=as needed | max_mb=unlimited',
        -- In a tablespace of its own the folder in between names the server's version.
        CASE WHEN pg_tablespace_location(t.oid) = '' THEN p.data_dir || '/base/' || d.oid
             ELSE pg_tablespace_location(t.oid) || '/PG_' || current_setting('server_version_num')::int / 10000 || '_*' || '/' || d.oid
        END
    FROM pg_database AS d
    JOIN pg_tablespace AS t
        ON t.oid = d.dattablespace
    CROSS JOIN place AS p
    UNION ALL
    SELECT
        3,
        'pg_wal',
        (xpath('/table/row/bytes/text()', w.x))[1]::text::bigint,
        'kind=wal' || COALESCE(' | files=' || (xpath('/table/row/files/text()', w.x))[1]::text, ''),
        'growth=' || current_setting('wal_segment_size') || ' a file | max_mb='
            || pg_size_bytes(current_setting('max_wal_size')) / 1048576 || ' (max_wal_size, a target)',
        w.data_dir || '/pg_wal'
    FROM (
        SELECT p.data_dir, CASE WHEN p.reads_wal THEN query_to_xml(
            'SELECT count(*) AS files, COALESCE(sum(size), 0)::bigint AS bytes FROM pg_ls_waldir()', false, false, '') END AS x
        FROM place AS p
    ) AS w
    UNION ALL
    SELECT
        4,
        'server_log',
        (xpath('/table/row/bytes/text()', l.x))[1]::text::bigint,
        'kind=server log' || COALESCE(' | files=' || (xpath('/table/row/files/text()', l.x))[1]::text, ''),
        'growth=as needed | max_mb=unlimited',
        CASE WHEN l.log_dir LIKE '/%' OR l.log_dir LIKE '_:%' THEN l.log_dir ELSE l.data_dir || '/' || l.log_dir END
    FROM (
        SELECT p.data_dir, p.log_dir, CASE WHEN p.reads_log THEN query_to_xml(
            'SELECT count(*) AS files, COALESCE(sum(size), 0)::bigint AS bytes FROM pg_ls_logdir()', false, false, '') END AS x
        FROM place AS p
        WHERE p.keeps_log
    ) AS l
)
SELECT
    metric_item,
    ROUND(bytes / 1048576.0, 2)::text AS metric_value,
    'MB' AS metric_unit,
    'LOGGING' AS status,
    said
        || COALESCE(' | size_mb=' || ROUND(bytes / 1048576.0, 2), ' | used_unread=the login may not read its size')
        || ' | ' || grows
        || ' | path=' || COALESCE(path, 'not shown to this login') AS message
FROM listed
ORDER BY sort_group, bytes DESC NULLS LAST, metric_item;
