-- POSTGRES_WAL_ARCHIVE (PostgreSQL 12+): the archiver's failures, and the WAL waiting to be archived.
--
--   "archiver"        pg_stat_archiver, as before: the last failure newer than the last success
--                     CRITICAL; archiving on and nothing ever archived WARNING.
--   "archive_backlog" the segments waiting for archive_command - the .ready files in
--                     pg_wal/archive_status (pg_ls_archive_statusdir, 12+) - their count the value,
--                     graded on the age of the oldest: ready_warning_seconds WARNING,
--                     ready_critical_seconds CRITICAL (audit 2026-12-11, gap 4). A hung
--                     archive_command neither fails nor succeeds: pg_stat_archiver stays quiet while
--                     the segments pile up in pg_wal and point-in-time recovery falls behind; the
--                     oldest .ready file is what shows it (check_postgres archive_ready, pgwatch
--                     archiver_pending_count). A load that writes WAL faster than it is archived
--                     shows here too, and is behind all the same.
--
-- pg_ls_archive_statusdir() is granted to pg_monitor; a login without it gets an OK row saying the
-- backlog was not read, never an error that loses the archiver row. 10 - 11 run 083 instead.
-- The call is made inside query_to_xml, from its text: PostgreSQL checks EXECUTE on every function
-- of a plan when the plan starts, a sub-select in a CASE branch that never runs included, so the
-- CASE alone failed the whole statement with 42501 (ORD 535 FIX-01, 2026-12-14, a login without
-- pg_monitor on 18.6). A query in a string is planned only when the branch calls it.
WITH params AS (
    SELECT
        900 AS ready_warning_seconds,
        3600 AS ready_critical_seconds
),
readable AS (
    SELECT has_function_privilege('pg_ls_archive_statusdir()', 'EXECUTE') AS ok
),
ready AS (
    SELECT rd.ok,
           CASE WHEN rd.ok THEN (xpath('/table/row/n/text()', query_to_xml(
                'SELECT count(*) AS n FROM pg_ls_archive_statusdir() AS f WHERE f.name LIKE ''%.ready''',
                false, false, '')))[1]::text::bigint END AS files,
           CASE WHEN rd.ok THEN (xpath('/table/row/t/text()', query_to_xml(
                'SELECT min(f.modification) AS t FROM pg_ls_archive_statusdir() AS f WHERE f.name LIKE ''%.ready''',
                false, false, '')))[1]::text::timestamptz END AS oldest
    FROM readable AS rd
)
SELECT 'archiver' AS metric_item, a.failed_count::text AS metric_value, 'count' AS metric_unit,
       CASE WHEN a.failed_count > 0 AND a.last_failed_time > COALESCE(a.last_archived_time, 'epoch'::timestamptz) THEN 'CRITICAL'
            WHEN current_setting('archive_mode') <> 'off' AND a.last_archived_time IS NULL THEN 'WARNING' ELSE 'OK' END AS status,
       'archive_mode=' || current_setting('archive_mode') || ', archived_count=' || a.archived_count ||
       ', failed_count=' || a.failed_count || ', last_archived_time=' || COALESCE(a.last_archived_time::text, 'NULL') ||
       ', last_failed_time=' || COALESCE(a.last_failed_time::text, 'NULL') AS message
FROM pg_stat_archiver AS a
UNION ALL
SELECT 'archive_backlog' AS metric_item,
       r.files::text AS metric_value,
       'files' AS metric_unit,
       CASE WHEN NOT r.ok OR r.oldest IS NULL THEN 'OK'
            WHEN r.oldest <= clock_timestamp() - make_interval(secs => p.ready_critical_seconds) THEN 'CRITICAL'
            WHEN r.oldest <= clock_timestamp() - make_interval(secs => p.ready_warning_seconds) THEN 'WARNING'
            ELSE 'OK' END AS status,
       CASE WHEN NOT r.ok
            THEN 'archive_backlog=unread: the login may not run pg_ls_archive_statusdir() (grant pg_monitor)'
            ELSE 'archive_mode=' || current_setting('archive_mode') ||
                 ', ready_files=' || r.files ||
                 ', oldest_ready_age_seconds=' ||
                 -- GREATEST ignores a NULL: GREATEST(0, NULL) is 0, which said "0 s" for no file at all.
                 COALESCE((CASE WHEN r.oldest IS NOT NULL
                                THEN GREATEST(0, EXTRACT(EPOCH FROM clock_timestamp() - r.oldest)) END)::bigint::text,
                          'none') ||
                 ', last_archived_age_seconds=' ||
                 COALESCE((SELECT (CASE WHEN last_archived_time IS NOT NULL
                                        THEN GREATEST(0, EXTRACT(EPOCH FROM clock_timestamp() - last_archived_time))
                                   END)::bigint
                           FROM pg_stat_archiver)::text, 'never') ||
                 ', warning_at_seconds=' || p.ready_warning_seconds ||
                 ', critical_at_seconds=' || p.ready_critical_seconds
       END AS message
FROM ready AS r
CROSS JOIN params AS p;
