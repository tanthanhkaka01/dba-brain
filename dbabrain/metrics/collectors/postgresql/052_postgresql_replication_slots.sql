-- POSTGRES_REPLICATION_SLOTS (PostgreSQL 10+, primary): each replication slot - the WAL it holds,
-- whether it can still be used, and how long it has been idle.
--
-- It graded the retained WAL and `active` only, with COALESCE(..., 0) on restart_lsn: a slot
-- invalidated by max_slot_wal_keep_size (wal_status 'lost', 13+) has no restart_lsn, so it read
-- 0 bytes - a WARNING at most while the replica behind it was already broken for good. Now,
-- from pg_replication_slots (the PostgreSQL docs' own reading of it):
--
--   CRITICAL  wal_status 'lost', or an invalidation_reason (17+), or conflicting (16+, a logical
--             slot invalidated on a standby's primary): its consumer cannot go on - rebuild it.
--   CRITICAL  inactive for inactive_critical_seconds (inactive_since, 17+), or inactive and holding
--             retained_critical_bytes: nobody reads it and pg_wal grows until the disk is full
--             (Crunchy pgMonitor: an inactive slot is CRITICAL; here after a day, which is the
--             conservative choice - the operator may shorten it).
--   WARNING   wal_status 'unreserved' (the next checkpoint may remove WAL it needs), safe_wal_size
--             under safe_wal_warning_bytes, inactive, or retained_warning_bytes held.
--
-- The retained WAL of a slot without restart_lsn is NULL - unknown, never 0. Columns newer than the
-- server (wal_status / safe_wal_size 13, conflicting 16, inactive_since / invalidation_reason 17)
-- are read through to_jsonb, so 10 - 16 parse and simply lack them. A logical slot whose output plugin the server does not
-- allow - output_plugin_libraries, of the minors of 2026-08-13 on, 'pgoutput, test_decoding' as shipped - read as inactive and no
-- more: its consumer is refused at every try and only the server's log says why. plugin_refused= says it here. The xid ages the slot holds
-- (xmin, catalog_xmin) are in the message; POSTGRES_VACUUM_HORIZON grades them.
WITH params AS (
    SELECT
        1073741824 AS retained_warning_bytes,
        10737418240 AS retained_critical_bytes,
        86400 AS inactive_critical_seconds,
        1073741824 AS safe_wal_warning_bytes
),
slots AS (
    SELECT s.slot_name, s.slot_type, s.database, s.active, s.plugin,
           -- NULL where the server has no such setting: then every plugin is allowed.
           s.slot_type = 'logical' AND NOT EXISTS (
               SELECT 1 FROM regexp_split_to_table(current_setting('output_plugin_libraries', true), '\s*,\s*') AS allowed(name)
               WHERE regexp_replace(trim(both ' "' FROM allowed.name), '^(.*)/', '') = regexp_replace(s.plugin::text, '^(.*)/', ''))
           AND current_setting('output_plugin_libraries', true) IS NOT NULL AS plugin_refused,
           CASE WHEN s.restart_lsn IS NOT NULL
                THEN pg_wal_lsn_diff(pg_current_wal_lsn(), s.restart_lsn)::bigint END AS retained_bytes,
           r.j ->> 'wal_status' AS wal_status,
           (r.j ->> 'safe_wal_size')::bigint AS safe_wal_size,
           (r.j ->> 'inactive_since')::timestamptz AS inactive_since,
           r.j ->> 'invalidation_reason' AS invalidation_reason,
           COALESCE((r.j ->> 'conflicting')::boolean, false) AS conflicting,
           age(s.xmin) AS xmin_age,
           age(s.catalog_xmin) AS catalog_xmin_age
    FROM pg_replication_slots AS s
    CROSS JOIN LATERAL (SELECT to_jsonb(s) AS j) AS r
    WHERE NOT pg_is_in_recovery()
),
graded AS (
    SELECT sl.*,
           GREATEST(0, EXTRACT(EPOCH FROM clock_timestamp() - sl.inactive_since))::bigint AS inactive_seconds,
           CASE
               WHEN sl.wal_status = 'lost' OR sl.invalidation_reason IS NOT NULL OR sl.conflicting THEN 'CRITICAL'
               WHEN NOT sl.active AND sl.inactive_since IS NOT NULL
                    AND sl.inactive_since <= clock_timestamp() - make_interval(secs => p.inactive_critical_seconds)
                   THEN 'CRITICAL'
               WHEN NOT sl.active AND sl.retained_bytes >= p.retained_critical_bytes THEN 'CRITICAL'
               WHEN sl.wal_status = 'unreserved' THEN 'WARNING'
               WHEN sl.safe_wal_size IS NOT NULL AND sl.safe_wal_size < p.safe_wal_warning_bytes THEN 'WARNING'
               WHEN NOT sl.active OR sl.retained_bytes >= p.retained_warning_bytes THEN 'WARNING'
               ELSE 'OK'
           END AS status
    FROM slots AS sl
    CROSS JOIN params AS p
)
SELECT g.slot_name AS metric_item,
       g.retained_bytes::text AS metric_value,
       'bytes' AS metric_unit,
       g.status,
       'slot_type=' || g.slot_type || ', active=' || g.active || ', database=' || COALESCE(g.database, '') ||
       COALESCE(', plugin=' || g.plugin, '') ||
       CASE WHEN g.plugin_refused THEN ', plugin_refused=yes: it is not in output_plugin_libraries ('
            || replace(current_setting('output_plugin_libraries', true), ',', ' ') || '); no consumer can read this slot until it is' ELSE '' END ||
       ', retained_wal_bytes=' || COALESCE(g.retained_bytes::text, 'unknown (no restart_lsn)') ||
       ', wal_status=' || COALESCE(g.wal_status, 'not read before 13') ||
       ', safe_wal_size=' || COALESCE(g.safe_wal_size::text, 'unlimited or not read') ||
       ', inactive_since=' || COALESCE(g.inactive_since::text, CASE WHEN g.active THEN 'active' ELSE 'not read before 17' END) ||
       COALESCE(', inactive_seconds=' || g.inactive_seconds, '') ||
       ', invalidation_reason=' || COALESCE(g.invalidation_reason, 'none') ||
       ', conflicting=' || g.conflicting ||
       ', xmin_age=' || COALESCE(g.xmin_age::text, 'none') ||
       ', catalog_xmin_age=' || COALESCE(g.catalog_xmin_age::text, 'none') AS message
FROM graded AS g
ORDER BY CASE g.status WHEN 'CRITICAL' THEN 0 WHEN 'WARNING' THEN 1 ELSE 2 END,
         g.retained_bytes DESC NULLS FIRST
LIMIT 20;
