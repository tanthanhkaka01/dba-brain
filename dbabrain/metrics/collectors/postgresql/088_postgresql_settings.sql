-- SQL_CONFIGURATION (PostgreSQL 10+): the settings changed from their defaults, and those waiting
-- for a restart (audit 2026-12-11, gap 10).
--
-- The SQL Server variant lists sp_configure's values, OK, as an inventory. Here the same from
-- pg_settings: one row per setting whose value does not come from its built-in default (the
-- configuration file, ALTER SYSTEM, the command line, the environment), the value as the server
-- holds it. A setting whose new value is written but not in effect until a restart
-- (pending_restart, 9.5+) is WARNING (Crunchy pgMonitor grades it CRITICAL; nothing is broken yet,
-- and the restart is planned work): somebody changed it and the server is not running what the
-- file says. One summary row "settings" always.
--
-- Change detection (S9: a configuration change is an event) holds this read against the one before:
-- POSTGRES_SETTINGS_CHANGE (2.1.0, a store metric - store/inventory_change.py) compares the setting
-- rows of two reads, by name. The summary row's unit is 'summary' (what the read was made with -
-- lib.store_reads.SUMMARY_UNIT), so it is not itself a setting; its digest of the changed values says
-- at a glance whether two reads differ.
--
-- **Never carried**: a setting that can hold a password or a command line - primary_conninfo,
-- archive_command, restore_command, ssl_passphrase_command ... (any name with conninfo, command,
-- password or passphrase) reads "hidden"; its digest is not taken either. A setting the login may
-- not read (without pg_read_all_settings - pg_monitor) is not in pg_settings at all: the summary
-- says whether the login has it.
WITH settings AS (
    SELECT s.name, s.setting, s.unit, s.source, s.pending_restart, s.context,
           s.name ~ '(conninfo|command|password|passphrase)' AS secret
    FROM pg_settings AS s
    WHERE s.source NOT IN ('default', 'override', 'client', 'session')
       OR s.pending_restart
),
summary AS (
    SELECT count(*) AS changed,
           count(*) FILTER (WHERE pending_restart) AS pending,
           md5(COALESCE(string_agg(name || '=' || CASE WHEN secret THEN 'hidden' ELSE setting END, ';' ORDER BY name), ''))
               AS digest
    FROM settings
)
SELECT 'settings' AS metric_item,
       su.changed::text AS metric_value,
       'summary' AS metric_unit,
       CASE WHEN su.pending > 0 THEN 'WARNING' ELSE 'OK' END AS status,
       'changed_from_default=' || su.changed ||
       ', pending_restart=' || su.pending ||
       ', settings_digest=' || su.digest ||
       ', read_all_settings=' || pg_has_role(current_user, 'pg_read_all_settings', 'USAGE') ||
       ', server_version=' || current_setting('server_version') AS message
FROM summary AS su
UNION ALL
SELECT * FROM (
    SELECT st.name,
           CAST(CASE WHEN st.secret THEN 'hidden' ELSE left(st.setting, 200) END AS text),
           st.unit,
           CASE WHEN st.pending_restart THEN 'WARNING' ELSE 'OK' END,
           'source=' || st.source || ', context=' || st.context ||
           CASE WHEN st.pending_restart
                THEN ', pending_restart=true: changed in the configuration and not in effect until a restart'
                ELSE '' END
    FROM settings AS st
    ORDER BY st.pending_restart DESC, st.name
    LIMIT 300
) AS detail;
