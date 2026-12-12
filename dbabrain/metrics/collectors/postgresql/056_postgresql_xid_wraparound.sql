-- POSTGRES_XID_WRAPAROUND (PostgreSQL 10+): transaction ID and multixact ID wraparound safety.
--
-- PostgreSQL tracks transaction IDs (datfrozenxid) and multixact IDs (datminmxid) separately. Both
-- are 32-bit cyclical spaces: if vacuum cannot freeze either horizon in time the server warns
-- (40 M XIDs from the end before 19, 100 M from 19), then refuses new IDs with 3 M left - the
-- cluster stops taking writes. Each database reports two rows, "<datname> :: xid" and
-- "<datname> :: multixact", so the row names the horizon that is falling behind.
--
-- **Re-graded 2026-12-11 (audit D1).** It went WARNING at 75 % and CRITICAL at 90 % of
-- autovacuum_freeze_max_age (150 M / 180 M by default) and called that "near emergency shutdown".
-- It is not: the freeze max age (200 M; 400 M for multixacts) is where autovacuum *starts* the
-- anti-wraparound vacuum, the normal course of a busy table, and the refusal point is about
-- 2^31 - 3 M, some ten times further (PostgreSQL docs, *Routine Vacuuming*). Now:
--
--   WARNING   past warning_pct_of_freeze_max_age (110 %) of the freeze max age: the forced vacuum
--             has started and has not caught up - autovacuum is behind (Crunchy pgMonitor 110 %).
--   CRITICAL  at critical_age (1 billion, AWS's alarm; about 47 % of the way, Crunchy warns at 50 %),
--             or past vacuum_failsafe_age / vacuum_multixact_failsafe_age (14+, 1.6 billion by
--             default) where vacuum drops everything but freezing.
--
-- percent_consumed stays the share of the freeze max age; percent_to_wraparound and
-- ids_left_before_refusal say how far the end is. The five oldest tables of each database are
-- POSTGRES_XID_OLDEST_TABLES (per database: this metric reads pg_database from one connection).
WITH params AS (
    SELECT
        110 AS warning_pct_of_freeze_max_age,
        1000000000 AS critical_age
),
engine AS (
    -- Where the server refuses new IDs: 2^31 less the 3 million it keeps in reserve. An engine
    -- constant, not a threshold.
    SELECT 2144483647::bigint AS refusal_age
),
raw_ages AS (
    SELECT
        datname,
        'xid' AS age_type,
        age(datfrozenxid)::bigint AS current_age,
        current_setting('autovacuum_freeze_max_age')::bigint AS max_freeze_age,
        current_setting('vacuum_failsafe_age', true)::bigint AS failsafe_age,
        'xid_age' AS age_label
    FROM pg_database
    WHERE datallowconn

    UNION ALL

    SELECT
        datname,
        'multixact' AS age_type,
        mxid_age(datminmxid)::bigint AS current_age,
        current_setting('autovacuum_multixact_freeze_max_age')::bigint AS max_freeze_age,
        current_setting('vacuum_multixact_failsafe_age', true)::bigint AS failsafe_age,
        'mxid_age' AS age_label
    FROM pg_database
    WHERE datallowconn
),
calculated AS (
    SELECT
        r.datname || ' :: ' || r.age_type AS metric_item,
        r.current_age::text AS metric_value,
        CAST('transactions' AS varchar(32)) AS metric_unit,
        CASE
            WHEN r.current_age >= p.critical_age THEN 'CRITICAL'
            WHEN r.failsafe_age IS NOT NULL AND r.current_age >= r.failsafe_age THEN 'CRITICAL'
            WHEN r.current_age >= r.max_freeze_age * p.warning_pct_of_freeze_max_age / 100.0 THEN 'WARNING'
            ELSE 'OK'
        END AS status,
        r.current_age AS sort_age,
        r.age_label || '=' || r.current_age
        || ', freeze_max_age=' || r.max_freeze_age
        || ', percent_consumed=' || round(r.current_age::numeric / r.max_freeze_age::numeric * 100, 2)
        || ', percent_to_wraparound=' || round(r.current_age::numeric / e.refusal_age * 100, 2)
        || ', ids_left_before_refusal=' || (e.refusal_age - r.current_age)
        || ', failsafe_age=' || COALESCE(r.failsafe_age::text, 'none before 14')
        || ', warning_at=' || round(r.max_freeze_age * p.warning_pct_of_freeze_max_age / 100.0)
        || ', critical_at=' || p.critical_age
        AS message
    FROM raw_ages r
    CROSS JOIN params p
    CROSS JOIN engine e
)
SELECT
    metric_item,
    metric_value,
    metric_unit,
    status,
    message
FROM calculated
ORDER BY sort_age DESC, metric_item;
