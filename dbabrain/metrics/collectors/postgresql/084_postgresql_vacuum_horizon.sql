-- POSTGRES_VACUUM_HORIZON (PostgreSQL 10+): what holds the vacuum horizon back, and how far.
--
-- Vacuum removes a dead row, and freezes an old one, only behind the oldest transaction anything
-- may still need. While one holder keeps that horizon old, autovacuum runs and removes nothing:
-- the tables bloat, and the anti-wraparound vacuum cannot advance datfrozenxid past it however
-- often it runs. The PostgreSQL docs (*Routine Vacuuming*) name four holders, and this reads all
-- four - the actionable cause behind POSTGRES_TABLE_BLOAT and POSTGRES_XID_WRAPAROUND:
--
--   session           a backend's backend_xmin / backend_xid (pg_stat_activity): a long or idle-in-
--                     transaction session, a long query on a REPEATABLE READ snapshot
--   standby_feedback  a WAL sender's xmin: a standby with hot_standby_feedback on keeps the
--                     primary's horizon at its oldest query
--   slot              a replication slot's xmin / catalog_xmin (pg_replication_slots): a consumer
--                     that stopped reading
--   prepared          a prepared transaction nobody finished (pg_prepared_xacts)
--
-- A VACUUM at work is left out, by hand or by autovacuum: its own snapshot does not hold back other vacuums. It is known by
-- pg_stat_progress_vacuum, and its parallel workers by their leader, not by who runs it (2.10.0): an autovacuum worker that
-- runs ANALYZE holds the horizon as any session does, and every worker was left out - while a VACUUM by hand was named.
-- An invalidated slot (wal_status lost, 13+ - conflicting, 16+ - invalidation_reason, 17+) is left out too: it keeps its
-- catalog_xmin on show and vacuum passes over it. POSTGRES_REPLICATION_SLOTS is the one that says it is lost.
--
-- holds= says whose dead rows a holder keeps, for the age is graded for wraparound and is not always the cause of a table's
-- bloat: a slot's catalog_xmin keeps the system catalogs alone, a session or a prepared transaction the tables of its own
-- database and the shared catalogs.
--
--   "vacuum_horizon"                one row always: the oldest holder's xid age the value, graded
--                                   against autovacuum_freeze_max_age - warning_pct (25 %, 50 M by
--                                   default) WARNING, critical_pct (75 %) CRITICAL: past the freeze
--                                   max age the forced vacuums cannot freeze past the holder.
--   "horizon :: <kind> :: <holder>" LOGGING, the ten oldest holders, for the reader.
--
-- Time is not graded here: POSTGRES_LONG_TRANSACTIONS and TRANSACTION_PREPARED_IN_DOUBT grade the
-- age in seconds; this is the age in transactions, which is what vacuum measures. A session of
-- another role is hidden from a login without pg_read_all_stats (pg_monitor): the message counts them.
WITH params AS (
    SELECT
        25 AS warning_pct,
        75 AS critical_pct
),
holders AS (
    SELECT CASE WHEN a.backend_type = 'walsender' THEN 'standby_feedback' ELSE 'session' END AS kind,
           COALESCE(a.datname, a.application_name, '') || ':' || a.pid AS holder,
           GREATEST(age(a.backend_xmin), age(a.backend_xid))::bigint AS xid_age,
           'backend_type=' || COALESCE(a.backend_type, '') || ', user=' || COALESCE(a.usename, '') ||
           ', application=' || COALESCE(a.application_name, '') || ', state=' || COALESCE(a.state, '') ||
           ', transaction_seconds=' ||
           COALESCE(GREATEST(0, EXTRACT(EPOCH FROM clock_timestamp() - a.xact_start))::bigint::text, 'none') ||
           ', holds=' || CASE WHEN a.backend_type = 'walsender' OR a.datname IS NULL THEN 'every table'
                              ELSE 'the tables of ' || a.datname || ' and the shared catalogs' END AS detail
    FROM pg_stat_activity AS a
    WHERE a.pid <> pg_backend_pid()
      AND NOT EXISTS (SELECT 1 FROM pg_stat_progress_vacuum AS v
                      WHERE v.pid = a.pid OR v.pid::text = to_jsonb(a) ->> 'leader_pid')
      AND (a.backend_xmin IS NOT NULL OR a.backend_xid IS NOT NULL)
    UNION ALL
    SELECT 'slot', s.slot_name,
           GREATEST(age(s.xmin), age(s.catalog_xmin))::bigint,
           'slot_type=' || s.slot_type || ', active=' || s.active || ', database=' || COALESCE(s.database, '') ||
           ', xmin_age=' || COALESCE(age(s.xmin)::text, 'none') ||
           ', catalog_xmin_age=' || COALESCE(age(s.catalog_xmin)::text, 'none') ||
           ', holds=' || CASE WHEN s.xmin IS NULL THEN 'the system catalogs alone' ELSE 'every table' END
    FROM pg_replication_slots AS s
    CROSS JOIN LATERAL (SELECT to_jsonb(s) AS j) AS r
    WHERE (s.xmin IS NOT NULL OR s.catalog_xmin IS NOT NULL)
      AND COALESCE(r.j ->> 'wal_status', '') <> 'lost'
      AND COALESCE(r.j ->> 'conflicting', 'false') <> 'true'
      AND r.j ->> 'invalidation_reason' IS NULL
    UNION ALL
    SELECT 'prepared', x.database || ':' || x.gid,
           age(x.transaction)::bigint,
           'owner=' || x.owner || ', prepared_at=' || x.prepared::text ||
           ', holds=the tables of ' || x.database || ' and the shared catalogs'
    FROM pg_prepared_xacts AS x
),
oldest AS (
    SELECT h.* FROM holders AS h ORDER BY h.xid_age DESC NULLS LAST LIMIT 1
),
facts AS (
    SELECT current_setting('autovacuum_freeze_max_age')::bigint AS freeze_max_age,
           (SELECT count(*) FROM holders) AS holder_count,
           (SELECT count(*) FROM pg_stat_activity WHERE query = '<insufficient privilege>') AS hidden_sessions,
           (SELECT max(age(datfrozenxid)) FROM pg_database WHERE datallowconn) AS oldest_datfrozenxid_age
)
SELECT 'vacuum_horizon' AS metric_item,
       COALESCE(o.xid_age, 0)::text AS metric_value,
       'transactions' AS metric_unit,
       CASE WHEN COALESCE(o.xid_age, 0) >= f.freeze_max_age * p.critical_pct / 100.0 THEN 'CRITICAL'
            WHEN COALESCE(o.xid_age, 0) >= f.freeze_max_age * p.warning_pct / 100.0 THEN 'WARNING'
            ELSE 'OK' END AS status,
       'oldest_holder_kind=' || COALESCE(o.kind, 'none') ||
       ', oldest_holder=' || COALESCE(o.holder, 'none') ||
       ', oldest_xid_age=' || COALESCE(o.xid_age, 0) ||
       ', holders=' || f.holder_count ||
       ', hidden_sessions=' || f.hidden_sessions ||
       ', oldest_datfrozenxid_age=' || COALESCE(f.oldest_datfrozenxid_age::text, 'none') ||
       ', freeze_max_age=' || f.freeze_max_age ||
       ', warning_at=' || round(f.freeze_max_age * p.warning_pct / 100.0) ||
       ', critical_at=' || round(f.freeze_max_age * p.critical_pct / 100.0) ||
       COALESCE(', ' || o.detail, '') AS message
FROM facts AS f
CROSS JOIN params AS p
LEFT JOIN oldest AS o ON true
UNION ALL
SELECT * FROM (
    SELECT 'horizon :: ' || h.kind || ' :: ' || h.holder,
           h.xid_age::text,
           'transactions',
           'LOGGING',
           'kind=' || h.kind || ', xid_age=' || COALESCE(h.xid_age::text, 'unknown') || ', ' || h.detail
    FROM holders AS h
    ORDER BY h.xid_age DESC NULLS LAST
    LIMIT 10
) AS detail;
