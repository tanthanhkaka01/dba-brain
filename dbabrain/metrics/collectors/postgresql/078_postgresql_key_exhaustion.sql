-- DATABASE_KEY_EXHAUSTION (PostgreSQL): how much of its range each sequence has used, for the
-- connected database (the variant runs per database). A serial or identity column whose sequence
-- reaches the end fails every INSERT at once ("nextval: reached maximum value of sequence"), or -
-- worse - an int4 column fed by a bigint sequence fails at 2,147,483,647 with "integer out of
-- range" while the sequence itself reads 0.00002 % used. That is the normal state of a database
-- created before PostgreSQL 10 (a serial's sequence was always bigint) and carried up by
-- pg_upgrade or a dump, so the limit is the lower of the sequence's MAXVALUE and the range of the
-- column that owns it.
--
-- used_percent: (last_value - start) of (limit - start), towards MINVALUE for a descending one.
-- A sequence never called (last_value NULL, or no privilege to read it) and a CYCLE sequence (it
-- wraps) are left out - those this login may not read are counted, not_readable (2.10.0). WARNING at 80 %, CRITICAL at 95 %, detail from 50 % (params). One summary row "<db> :: keys" (graded)
-- and one LOGGING row per sequence from 50 % up, as DATABASE_CONSTRAINT_HEALTH splits them.
WITH params AS (
    SELECT 80.0 AS warning_percent, 95.0 AS critical_percent, 50.0 AS detail_percent
),
seq AS (
    SELECT s.schemaname || '.' || s.sequencename AS key_name,
           s.data_type::text AS seq_type,
           s.last_value::numeric AS last_value,
           s.start_value::numeric AS start_value,
           s.increment_by,
           CASE WHEN s.increment_by > 0 THEN s.max_value ELSE s.min_value END::numeric AS seq_limit,
           col.typname AS column_type,
           col.column_name
    FROM pg_sequences AS s
    LEFT JOIN LATERAL (
        -- The column the sequence feeds: owned by (serial, OWNED BY) or an identity column.
        SELECT t.typname, a.attrelid::regclass::text || '.' || a.attname AS column_name
        FROM pg_class AS c
        JOIN pg_namespace AS n ON n.oid = c.relnamespace
        JOIN pg_depend AS d ON d.objid = c.oid AND d.classid = 'pg_class'::regclass
                            AND d.refclassid = 'pg_class'::regclass AND d.deptype IN ('a', 'i')
        JOIN pg_attribute AS a ON a.attrelid = d.refobjid AND a.attnum = d.refobjsubid
        JOIN pg_type AS t ON t.oid = a.atttypid
        WHERE n.nspname = s.schemaname AND c.relname = s.sequencename
        LIMIT 1
    ) AS col ON true
    WHERE NOT s.cycle AND s.last_value IS NOT NULL
      AND s.schemaname NOT IN ('pg_catalog', 'information_schema')
),
keyed AS (
    SELECT seq.*,
           CASE WHEN increment_by > 0 THEN
                    LEAST(seq_limit, CASE column_type WHEN 'int2' THEN 32767 WHEN 'int4' THEN 2147483647
                                                      ELSE seq_limit END)
                ELSE
                    GREATEST(seq_limit, CASE column_type WHEN 'int2' THEN -32768 WHEN 'int4' THEN -2147483648
                                                         ELSE seq_limit END)
           END AS limit_value
    FROM seq
),
graded AS (
    SELECT keyed.*,
           round(CASE WHEN limit_value = start_value THEN 100
                      ELSE (last_value - start_value) * 100.0 / (limit_value - start_value) END, 2) AS used_percent
    FROM keyed
),
top_key AS (
    SELECT * FROM graded ORDER BY used_percent DESC LIMIT 1
)
SELECT metric_item, metric_value, metric_unit, status, message
FROM (
    SELECT
        (current_database() || ' :: keys')::varchar(400) AS metric_item,
        COALESCE((SELECT used_percent FROM top_key), 0.00)::text::varchar(64) AS metric_value,
        'percent'::varchar(32) AS metric_unit,
        (CASE WHEN (SELECT used_percent FROM top_key) >= (SELECT critical_percent FROM params) THEN 'CRITICAL'
              WHEN (SELECT used_percent FROM top_key) >= (SELECT warning_percent FROM params) THEN 'WARNING' ELSE 'OK' END)::varchar(16) AS status,
        ('keys=' || (SELECT count(*) FROM graded)::text
         || ' at_80_percent=' || (SELECT count(*) FROM graded WHERE used_percent >= (SELECT warning_percent FROM params))::text
         || COALESCE((SELECT ' highest=' || key_name || ' (' || seq_type
                             || COALESCE(', feeds ' || column_name || ' ' || column_type, '') || ') '
                             || last_value::text || ' of ' || limit_value::text FROM top_key), '')
         || COALESCE((SELECT ' not_readable=' || count(*)::text || ' (this login needs SELECT on them)'
                      FROM pg_class AS c JOIN pg_namespace AS n ON n.oid = c.relnamespace
                      WHERE n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg\_temp\_%'
                        -- CASE keeps the order: asked of a table, the function is an error, and AND promises none.
                        AND CASE WHEN c.relkind = 'S' THEN NOT has_sequence_privilege(c.oid, 'SELECT, USAGE') ELSE false END
                      HAVING count(*) > 0), '')
        )::varchar(1000) AS message,
        CASE WHEN (SELECT used_percent FROM top_key) >= (SELECT warning_percent FROM params) THEN 0 ELSE 2 END AS sort_rank

    UNION ALL

    SELECT
        (current_database() || '\' || key_name)::varchar(400) AS metric_item,
        used_percent::text::varchar(64) AS metric_value,
        'percent'::varchar(32) AS metric_unit,
        'LOGGING'::varchar(16) AS status,
        ('SEQUENCE ' || seq_type || COALESCE(' feeding ' || column_name || ' ' || column_type, '')
         || ' at ' || last_value::text || ' of ' || limit_value::text)::varchar(1000) AS message,
        1 AS sort_rank
    FROM graded
    WHERE used_percent >= (SELECT detail_percent FROM params)
) AS q
ORDER BY q.sort_rank, q.metric_item;
