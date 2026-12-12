-- POSTGRES_WAL_ARCHIVE (PostgreSQL 10 - 11): the archiver's successes and failures, read once.
--
-- 053 is the 12+ file and also reads the archive backlog (pg_ls_archive_statusdir, 12+); before 12
-- that function does not exist, so 10 and 11 keep the file 053 was until 2026-12-11, unchanged.
SELECT 'archiver' AS metric_item, failed_count::text AS metric_value, 'count' AS metric_unit,
       CASE WHEN failed_count > 0 AND last_failed_time > COALESCE(last_archived_time,'epoch'::timestamptz) THEN 'CRITICAL'
            WHEN current_setting('archive_mode') <> 'off' AND last_archived_time IS NULL THEN 'WARNING' ELSE 'OK' END AS status,
       'archive_mode=' || current_setting('archive_mode') || ', archived_count=' || archived_count ||
       ', failed_count=' || failed_count || ', last_archived_time=' || COALESCE(last_archived_time::text,'NULL') ||
       ', last_failed_time=' || COALESCE(last_failed_time::text,'NULL') AS message FROM pg_stat_archiver;
