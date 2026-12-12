-- INSTANCE_RESTART for PostgreSQL: the start of the server in the last lookback_hours (24) as an event
-- row - when it came back up - and a summary row with the start and the uptime.
--
-- The operator, 2026-12-11: a restart must be one clear CRITICAL message, not metric after metric of
-- Connection failed. Whether it was planned cannot be read, so every start is CRITICAL.
--
-- PostgreSQL keeps only its current start (pg_postmaster_start_time). The starts before it are in the
-- server log, which a pg_monitor login cannot read, so this says the down time is unknown. A run of
-- restarts is seen start by start because the collector reads this every few minutes and stores each
-- start once: only two starts closer together than that interval show as the later one alone.
-- HOST_RESTART says whether the host restarted with it.
-- No comment here holds a semicolon or a quote, so no client between this file and the server has to
-- read one correctly to find where the statement ends.
WITH params AS (
    SELECT
        24 AS lookback_hours
),
s AS (
    SELECT pg_postmaster_start_time() AS started,
           now() AS now_,
           p.lookback_hours
    FROM params p
)
SELECT 'start'::varchar(256) AS metric_item,
       EXTRACT(EPOCH FROM (s.now_ - s.started))::bigint::text AS metric_value,
       'summary' AS metric_unit,
       'OK' AS status,
       'started=' || to_char(s.started AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')
           || '; uptime_seconds=' || EXTRACT(EPOCH FROM (s.now_ - s.started))::bigint
           || '; restarts=' || CASE WHEN s.started >= s.now_ - make_interval(hours => s.lookback_hours) THEN 1 ELSE 0 END
           || '; lookback_hours=' || s.lookback_hours
           || '; earlier_starts=not kept by PostgreSQL' AS message
FROM s
UNION ALL
SELECT ('restart:' || to_char(s.started AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'))::varchar(256),
       '',
       'event',
       'CRITICAL',
       'kind=instance; engine=PostgreSQL; instance=' || current_setting('port')
           || '; down=unknown; up=' || to_char(s.started AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')
           || '; role=' || CASE WHEN pg_is_in_recovery() THEN 'standby' ELSE 'primary' END
           || '; shutdown=unknown (PostgreSQL keeps no record of how it last stopped that a monitoring login can read)'
FROM s
WHERE s.started >= s.now_ - make_interval(hours => s.lookback_hours);
