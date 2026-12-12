-- POSTGRES_VACUUM_HEALTH (PostgreSQL 10+, per database): tables autovacuum is not keeping up with.
--
-- It graded absolute dead rows - 100 000 WARNING, 1 000 000 CRITICAL (audit 2026-12-11, D6). A big
-- table carries a million dead rows between two normal autovacuums (the default trigger is 50 rows
-- plus 20 % of the table), and a small one never reaches 100 000 however far behind it is; the
-- dead share is POSTGRES_TABLE_BLOAT's, so one condition had two rules. What is graded now is what
-- autovacuum itself decides by (the PostgreSQL docs' *The Autovacuum Daemon*):
--
--   vacuum   n_dead_tup past the table's own trigger - autovacuum_vacuum_threshold +
--            autovacuum_vacuum_scale_factor x reltuples, capped from 18 by
--            autovacuum_vacuum_max_threshold - **and** no vacuum (manual or auto) for
--            stale_warning_hours: autovacuum should have taken it within a nap and has not.
--   analyze  n_mod_since_analyze past autovacuum_analyze_threshold + autovacuum_analyze_scale_factor
--            x reltuples **and** no analyze for stale_warning_hours: the planner's statistics are old
--            (MAINTENANCE_STATISTICS_AGE's PostgreSQL meaning).
--
-- A table's own reloptions win over the server's settings, as they do for autovacuum. A table with
-- autovacuum_enabled off is POSTGRES_AUTOVACUUM_DISABLED's and left out here. awesome-prometheus-
-- alerts warns after 10 days, check_postgres after 1 - 2; a day is the conservative start.
--
--   "<db> :: <schema.table>"     WARNING, the dead rows the value, the triggers and the last
--                                vacuum / analyze in the message; the 20 furthest behind.
--   "<db> :: autovacuum_backlog" always, OK: how many tables are behind - a count, not a verdict;
--                                the table rows carry it.
--
-- reltuples is -1 for a table never vacuumed or analysed (14+); read as 0, as autovacuum does.
WITH params AS (
    SELECT
        24 AS stale_warning_hours
),
settings AS (
    SELECT current_setting('autovacuum_vacuum_threshold')::float8 AS vac_base,
           current_setting('autovacuum_vacuum_scale_factor')::float8 AS vac_scale,
           NULLIF(COALESCE(current_setting('autovacuum_vacuum_max_threshold', true), '-1')::float8, -1) AS vac_max,
           current_setting('autovacuum_analyze_threshold')::float8 AS an_base,
           current_setting('autovacuum_analyze_scale_factor')::float8 AS an_scale
),
opts AS (
    SELECT c.oid AS relid,
           GREATEST(c.reltuples, 0)::float8 AS reltuples,
           max(CASE WHEN o.option_name = 'autovacuum_vacuum_threshold' THEN o.option_value END)::float8 AS vac_base,
           max(CASE WHEN o.option_name = 'autovacuum_vacuum_scale_factor' THEN o.option_value END)::float8 AS vac_scale,
           max(CASE WHEN o.option_name = 'autovacuum_vacuum_max_threshold' THEN o.option_value END)::float8 AS vac_max,
           max(CASE WHEN o.option_name = 'autovacuum_analyze_threshold' THEN o.option_value END)::float8 AS an_base,
           max(CASE WHEN o.option_name = 'autovacuum_analyze_scale_factor' THEN o.option_value END)::float8 AS an_scale,
           bool_or(o.option_name = 'autovacuum_enabled'
                   AND lower(o.option_value) IN ('false', 'off', 'no', '0', 'f', 'n')) AS disabled
    FROM pg_class AS c
    LEFT JOIN LATERAL pg_options_to_table(c.reloptions) AS o ON true
    WHERE c.relkind IN ('r', 'm')
    GROUP BY c.oid, c.reltuples
),
tables AS (
    SELECT t.schemaname || '.' || t.relname AS table_name,
           t.n_live_tup, t.n_dead_tup, t.n_mod_since_analyze,
           GREATEST(t.last_vacuum, t.last_autovacuum) AS last_vacuum,
           GREATEST(t.last_analyze, t.last_autoanalyze) AS last_analyze,
           CASE WHEN COALESCE(o.vac_max, s.vac_max) IS NOT NULL AND COALESCE(o.vac_max, s.vac_max) >= 0
                THEN LEAST(COALESCE(o.vac_base, s.vac_base) + COALESCE(o.vac_scale, s.vac_scale) * o.reltuples,
                           COALESCE(o.vac_max, s.vac_max))
                ELSE COALESCE(o.vac_base, s.vac_base) + COALESCE(o.vac_scale, s.vac_scale) * o.reltuples
           END AS vacuum_trigger,
           COALESCE(o.an_base, s.an_base) + COALESCE(o.an_scale, s.an_scale) * o.reltuples AS analyze_trigger
    FROM pg_stat_user_tables AS t
    JOIN opts AS o ON o.relid = t.relid
    CROSS JOIN settings AS s
    WHERE NOT COALESCE(o.disabled, false)
),
behind AS (
    SELECT tb.*,
           tb.n_dead_tup > tb.vacuum_trigger
               AND (tb.last_vacuum IS NULL OR tb.last_vacuum < now() - make_interval(hours => p.stale_warning_hours))
               AS vacuum_behind,
           tb.n_mod_since_analyze > tb.analyze_trigger
               AND (tb.last_analyze IS NULL OR tb.last_analyze < now() - make_interval(hours => p.stale_warning_hours))
               AS analyze_behind
    FROM tables AS tb
    CROSS JOIN params AS p
)
SELECT current_database() || ' :: autovacuum_backlog' AS metric_item,
       count(*) FILTER (WHERE b.vacuum_behind OR b.analyze_behind)::text AS metric_value,
       'tables' AS metric_unit,
       'OK' AS status,
       'db=' || current_database() ||
       ', tables_vacuum_behind=' || count(*) FILTER (WHERE b.vacuum_behind) ||
       ', tables_analyze_behind=' || count(*) FILTER (WHERE b.analyze_behind) ||
       ', tables_read=' || count(*) ||
       ', autovacuum=' || current_setting('autovacuum') ||
       ', stale_after_hours=' || max(p.stale_warning_hours) AS message
FROM behind AS b
CROSS JOIN params AS p
UNION ALL
SELECT * FROM (
    SELECT current_database() || ' :: ' || b.table_name,
           b.n_dead_tup::text,
           'count',
           'WARNING',
           'behind=' || CASE WHEN b.vacuum_behind AND b.analyze_behind THEN 'vacuum and analyze'
                             WHEN b.vacuum_behind THEN 'vacuum' ELSE 'analyze' END ||
           ', live_tuples=' || b.n_live_tup || ', dead_tuples=' || b.n_dead_tup ||
           ', vacuum_trigger=' || round(b.vacuum_trigger::numeric) ||
           ', last_vacuum=' || COALESCE(b.last_vacuum::text, 'never') ||
           ', modified_since_analyze=' || b.n_mod_since_analyze ||
           ', analyze_trigger=' || round(b.analyze_trigger::numeric) ||
           ', last_analyze=' || COALESCE(b.last_analyze::text, 'never') ||
           ' | estimates from pg_stat_user_tables'
    FROM behind AS b
    WHERE b.vacuum_behind OR b.analyze_behind
    ORDER BY GREATEST(b.n_dead_tup / NULLIF(b.vacuum_trigger, 0), b.n_mod_since_analyze / NULLIF(b.analyze_trigger, 0)) DESC NULLS LAST
    LIMIT 20
) AS detail;
