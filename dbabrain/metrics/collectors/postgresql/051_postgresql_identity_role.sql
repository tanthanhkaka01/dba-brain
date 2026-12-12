-- POSTGRES_IDENTITY_ROLE (PostgreSQL 10+): which cluster this is and what it is doing - one row each.
--
--   role               primary / standby (pg_is_in_recovery())
--   timeline           the timeline of the newest checkpoint (pg_control_checkpoint().timeline_id, 9.6+):
--                      a promotion starts a new one
--   system_identifier  the cluster's identity from initdb (pg_control_system(), 9.6+): a different one
--                      is a different cluster answering at this address (re-created, or restored from
--                      another cluster's backup)
--
-- An inventory, OK, read every 5 minutes; nothing here compares. A change of any of the three against
-- the read before is POSTGRES_IDENTITY_CHANGE's (2.1.0, a store metric - store/inventory_change.py; audit
-- 20261211 PostgreSQL gap 8: a promotion or demotion is an incident even when it worked).
-- The pg_control functions may be granted away from a login: has_function_privilege decides first, and a
-- login that may not run one gets that row as unit 'unreadable' (the section skipped by the change
-- metric, never "changed to n/a"). The CASE runs the function's sub-query only in its own branch.
SELECT 'role' AS metric_item,
       CASE WHEN pg_is_in_recovery() THEN 'standby' ELSE 'primary' END AS metric_value,
       NULL::text AS metric_unit, 'OK' AS status,
       'version_num=' || current_setting('server_version_num') || ', database=' || current_database() ||
       ', read_only=' || current_setting('transaction_read_only') ||
       ', uptime_seconds=' || EXTRACT(EPOCH FROM (clock_timestamp()-pg_postmaster_start_time()))::bigint AS message
UNION ALL
SELECT 'timeline',
       CASE WHEN has_function_privilege('pg_control_checkpoint()', 'EXECUTE')
            THEN (SELECT c.timeline_id::text FROM pg_control_checkpoint() AS c) ELSE 'n/a' END,
       CASE WHEN has_function_privilege('pg_control_checkpoint()', 'EXECUTE') THEN NULL ELSE 'unreadable' END,
       'OK',
       CASE WHEN has_function_privilege('pg_control_checkpoint()', 'EXECUTE')
            THEN 'source=pg_control_checkpoint, note=timeline_of_the_newest_checkpoint'
            ELSE 'not read: this login may not execute pg_control_checkpoint()' END
UNION ALL
SELECT 'system_identifier',
       CASE WHEN has_function_privilege('pg_control_system()', 'EXECUTE')
            THEN (SELECT s.system_identifier::text FROM pg_control_system() AS s) ELSE 'n/a' END,
       CASE WHEN has_function_privilege('pg_control_system()', 'EXECUTE') THEN NULL ELSE 'unreadable' END,
       'OK',
       CASE WHEN has_function_privilege('pg_control_system()', 'EXECUTE')
            THEN 'source=pg_control_system, note=the_cluster_s_identity_from_initdb'
            ELSE 'not read: this login may not execute pg_control_system()' END;
