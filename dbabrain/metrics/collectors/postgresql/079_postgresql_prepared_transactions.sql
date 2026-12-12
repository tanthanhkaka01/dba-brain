-- TRANSACTION_PREPARED_IN_DOUBT (PostgreSQL) - a prepared transaction nobody finished.
--
-- PREPARE TRANSACTION (two-phase commit: a transaction manager, an XA driver, a Java EE server)
-- detaches the transaction from its session: it survives the disconnect and a restart, and holds its
-- locks and the database's xmin horizon until a COMMIT PREPARED or ROLLBACK PREPARED that only the
-- transaction manager - or a person - sends. A manager that crashed between the two phases leaves it
-- for ever: the tables it touched stay locked, vacuum removes nothing newer than it, and the bloat
-- and the xid age grow until wraparound (check_postgres' prepared_txns, every PostgreSQL checklist).
-- POSTGRES_LONG_TRANSACTIONS cannot see it: pg_stat_activity has no session for it.
--
-- A row a prepared transaction, its age since PREPARE: WARNING at warn_seconds (5 minutes - two-phase
-- commit finishes in milliseconds), CRITICAL at critical_seconds (1 hour). One summary row always, so
-- a cluster with none (max_prepared_transactions = 0 by default) answers OK, never NO_DATA.
-- pg_prepared_xacts is cluster-wide: read once, from the target's own database.
--
-- All thresholds are declared in the top-level params CTE so every number appears once.

WITH params AS (
    SELECT
        300 AS warn_seconds,
        3600 AS critical_seconds
),
px AS (
    SELECT gid, database, owner, prepared,
           GREATEST(0, EXTRACT(EPOCH FROM (now() - prepared)))::bigint AS age_seconds,
           age(transaction) AS xid_age
    FROM pg_prepared_xacts
)
SELECT ('prepared :: ' || px.database || ' :: ' || px.gid)::varchar(256) AS metric_item,
       px.age_seconds::text AS metric_value,
       'seconds' AS metric_unit,
       CASE WHEN px.age_seconds >= p.critical_seconds THEN 'CRITICAL'
            WHEN px.age_seconds >= p.warn_seconds THEN 'WARNING'
            ELSE 'OK' END AS status,
       'gid=' || px.gid || ', database=' || px.database || ', owner=' || px.owner
           || ', prepared_at=' || px.prepared::text || ', age_seconds=' || px.age_seconds
           || ', xid_age=' || px.xid_age || ', warn_at=' || p.warn_seconds || ', critical_at=' || p.critical_seconds
           || '. It holds its locks and the xmin horizon until COMMIT PREPARED or ROLLBACK PREPARED.' AS message
FROM px CROSS JOIN params p
UNION ALL
SELECT 'prepared_transactions' AS metric_item,
       (SELECT COUNT(*) FROM pg_prepared_xacts)::text AS metric_value,
       'count' AS metric_unit,
       'OK' AS status,
       'prepared=' || (SELECT COUNT(*) FROM pg_prepared_xacts)
           || ', max_prepared_transactions=' || current_setting('max_prepared_transactions')
           || CASE WHEN current_setting('max_prepared_transactions')::int = 0
                   THEN ': two-phase commit is off, none can exist' ELSE '' END AS message;
