-- POSTGRES_XID_OLDEST_TABLES (PostgreSQL 10+, per database): the tables that hold this database's
-- frozen-XID age, oldest first.
--
-- POSTGRES_XID_WRAPAROUND grades a database by age(datfrozenxid), which is the age of its oldest
-- table; the table is what one vacuums. So this names them (audit 2026-12-11, gap 5): the five
-- oldest by greatest(age(relfrozenxid)) of the table and its TOAST table, with the multixact age,
-- the size and the last vacuum. Temporary tables count - autovacuum cannot vacuum another
-- session's temporary table, and an old one left by a long-lived session holds the database back.
-- Partitioned parents keep no XID of their own and are left out.
--
--   "<db> :: <schema.table>"  LOGGING, the xid age the value: detail, never a page -
--                             POSTGRES_XID_WRAPAROUND grades the database.
--   "<db> :: oldest_tables"   one row always, OK: how many tables are past autovacuum_freeze_max_age
--                             (autovacuum must freeze them now) and the database's own age.
--
-- No thresholds: the grading is 056's.
WITH ages AS (
    SELECT n.nspname || '.' || c.relname AS table_name,
           c.relpersistence = 't' AS temporary,
           GREATEST(age(c.relfrozenxid), age(t.relfrozenxid))::bigint AS xid_age,
           GREATEST(mxid_age(c.relminmxid), mxid_age(t.relminmxid))::bigint AS mxid_age,
           c.oid AS relid
    FROM pg_class AS c
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    LEFT JOIN pg_class AS t ON t.oid = c.reltoastrelid
    WHERE c.relkind IN ('r', 'm')
),
facts AS (
    SELECT current_setting('autovacuum_freeze_max_age')::bigint AS freeze_max_age,
           (SELECT age(datfrozenxid) FROM pg_database WHERE datname = current_database())::bigint AS database_age
)
SELECT current_database() || ' :: oldest_tables' AS metric_item,
       (SELECT count(*) FROM ages AS a WHERE a.xid_age >= f.freeze_max_age)::text AS metric_value,
       'tables' AS metric_unit,
       'OK' AS status,
       'db=' || current_database() ||
       ', database_xid_age=' || COALESCE(f.database_age::text, 'unknown') ||
       ', tables_past_freeze_max_age=' || (SELECT count(*) FROM ages AS a WHERE a.xid_age >= f.freeze_max_age) ||
       ', freeze_max_age=' || f.freeze_max_age ||
       ', tables_read=' || (SELECT count(*) FROM ages) AS message
FROM facts AS f
UNION ALL
SELECT * FROM (
    SELECT current_database() || ' :: ' || a.table_name,
           a.xid_age::text,
           'transactions',
           'LOGGING',
           'xid_age=' || a.xid_age ||
           ', mxid_age=' || COALESCE(a.mxid_age::text, 'unknown') ||
           ', percent_of_freeze_max_age=' || round(100.0 * a.xid_age / f.freeze_max_age, 1) ||
           ', temporary=' || a.temporary ||
           -- Another session's temporary table is not sized: its files are that session's.
           ', size=' || CASE WHEN a.temporary THEN 'not read (temporary)'
                             ELSE COALESCE(pg_size_pretty(pg_total_relation_size(a.relid)), 'unknown') END ||
           ', last_vacuum=' || COALESCE(GREATEST(s.last_vacuum, s.last_autovacuum)::text, 'never or not tracked')
    FROM ages AS a
    CROSS JOIN facts AS f
    LEFT JOIN pg_stat_all_tables AS s ON s.relid = a.relid
    ORDER BY a.xid_age DESC
    LIMIT 5
) AS detail;
