-- DATABASE_SAFETY_SETTINGS (PostgreSQL): the settings that trade a committed transaction, or the
-- detection of a damaged page, for speed. Every PostgreSQL checklist reads them first after a crash
-- that lost data; dbabrain read none of them.
--
--   fsync off                    CRITICAL - a crash or power cut can leave the cluster corrupt, not
--                                 just behind ("unrecoverable data corruption", the manual's words).
--   full_page_writes off         CRITICAL - a page torn by a crash mid-write is replayed onto
--                                 garbage; WAL recovery cannot repair it.
--   zero_damaged_pages on        CRITICAL - a damaged page is zeroed and the read goes on: its rows
--                                 are lost without an error. For a recovery by hand, never left on.
--   ignore_checksum_failure on   WARNING - a page whose checksum fails is read as good.
--   synchronous_commit off       WARNING - the last commits before a crash (up to 3 x
--                                 wal_writer_delay) are lost after the client was told they were
--                                 saved; the cluster stays consistent. local / remote_write / on /
--                                 remote_apply are all durable on this server.
--   data_checksums               reported, not graded: off is how initdb made the cluster (the
--                                 default before 18); DATABASE_SUSPECT_PAGES says so at LOGGING.
--
-- One row per setting from pg_settings. synchronous_commit is also counted where a database or role
-- turns it off for itself (pg_db_role_setting, readable by any login): those sessions lose commits
-- as well, so the row is WARNING then too, with the count. A setting this version does not have is
-- simply absent. No thresholds: each value is right or not.
WITH overrides AS (
    SELECT count(*) AS turned_off
    FROM pg_db_role_setting AS r
    WHERE array_to_string(r.setconfig, ',') LIKE '%synchronous_commit=off%'
)
SELECT
    s.name AS metric_item,
    s.setting AS metric_value,
    'setting' AS metric_unit,
    CASE
        WHEN s.name IN ('fsync', 'full_page_writes') AND s.setting = 'off' THEN 'CRITICAL'
        WHEN s.name = 'zero_damaged_pages' AND s.setting = 'on' THEN 'CRITICAL'
        WHEN s.name = 'ignore_checksum_failure' AND s.setting = 'on' THEN 'WARNING'
        WHEN s.name = 'synchronous_commit' AND (s.setting = 'off' OR o.turned_off > 0) THEN 'WARNING'
        ELSE 'OK'
    END AS status,
    s.name || '=' || s.setting || ', source=' || s.source ||
    CASE WHEN s.name = 'synchronous_commit'
         THEN ', databases_or_roles_turning_it_off=' || o.turned_off::text ELSE '' END AS message
FROM pg_settings AS s
CROSS JOIN overrides AS o
WHERE s.name IN ('fsync', 'full_page_writes', 'zero_damaged_pages', 'ignore_checksum_failure',
                 'synchronous_commit', 'data_checksums')
ORDER BY s.name;
