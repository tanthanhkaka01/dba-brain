-- POSTGRES_AUTOVACUUM_DISABLED (PostgreSQL): autovacuum turned off - for the cluster, for this
-- database's statistics, or table by table - for the connected database (the variant runs per
-- database). Every PostgreSQL checklist asks it first when a table bloats, a plan goes bad or the
-- xid age climbs: with autovacuum off nothing removes dead rows or refreshes the statistics, and only
-- the forced anti-wraparound vacuum still runs - late, all at once, on the biggest tables. A table
-- set autovacuum_enabled = false (often to "speed up a load", then forgotten) is the same, quietly.
-- POSTGRES_VACUUM_HEALTH reads the dead rows that result; nothing read the switch itself.
--
--   "<db> :: autovacuum"  one row a database, always: WARNING when autovacuum is off, track_counts
--                         is off (autovacuum then sees nothing to do), or any table here has it off;
--                         the count of such tables, and the oldest xid age among them, in the message.
--   "<db> :: <table>"     one WARNING row a table (or its TOAST table) with autovacuum_enabled off,
--                         its dead rows as the value, the last vacuum and its xid age in the message;
--                         the 50 oldest by xid age.
-- The option is read with pg_options_to_table, whatever spelling it was set with (false, off, no,
-- 0). 9.4 and later; no thresholds: off is off.
WITH disabled AS (
    SELECT n.nspname || '.' || c.relname AS table_name,
           CASE WHEN own.off THEN 'table' ELSE 'toast' END AS which,
           age(c.relfrozenxid) AS xid_age,
           s.n_dead_tup,
           GREATEST(s.last_vacuum, s.last_autovacuum) AS last_vacuum
    FROM pg_class AS c
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    LEFT JOIN pg_stat_user_tables AS s ON s.relid = c.oid
    LEFT JOIN pg_class AS t ON t.oid = c.reltoastrelid
    CROSS JOIN LATERAL (
        SELECT EXISTS (SELECT 1 FROM pg_options_to_table(c.reloptions) AS o
                       WHERE o.option_name = 'autovacuum_enabled'
                         AND lower(o.option_value) IN ('false', 'off', 'no', '0', 'f', 'n')) AS off
    ) AS own
    CROSS JOIN LATERAL (
        SELECT EXISTS (SELECT 1 FROM pg_options_to_table(t.reloptions) AS o
                       WHERE o.option_name = 'autovacuum_enabled'
                         AND lower(o.option_value) IN ('false', 'off', 'no', '0', 'f', 'n')) AS off
    ) AS toast
    WHERE c.relkind IN ('r', 'm', 'p')
      AND n.nspname NOT IN ('pg_catalog', 'information_schema')
      AND (own.off OR toast.off)
),
settings AS (
    SELECT current_setting('autovacuum') AS autovacuum,
           current_setting('track_counts') AS track_counts
)
SELECT current_database() || ' :: autovacuum' AS metric_item,
       (SELECT count(*) FROM disabled)::text AS metric_value,
       'tables' AS metric_unit,
       CASE WHEN st.autovacuum = 'off' OR st.track_counts = 'off' OR (SELECT count(*) FROM disabled) > 0
            THEN 'WARNING' ELSE 'OK' END AS status,
       'db=' || current_database() || ', autovacuum=' || st.autovacuum || ', track_counts=' || st.track_counts ||
       ', tables_with_autovacuum_off=' || (SELECT count(*) FROM disabled) ||
       ', oldest_xid_age_among_them=' || COALESCE((SELECT max(xid_age) FROM disabled)::text, 'none') AS message
FROM settings AS st
UNION ALL
SELECT * FROM (
    SELECT current_database() || ' :: ' || d.table_name,
           COALESCE(d.n_dead_tup, 0)::text,
           'dead_rows',
           'WARNING',
           'db=' || current_database() || ', autovacuum_enabled=off on the ' || d.which ||
           ', xid_age=' || d.xid_age || ', last_vacuum=' || COALESCE(d.last_vacuum::text, 'never')
    FROM disabled AS d
    ORDER BY d.xid_age DESC
    LIMIT 50
) AS detail;
