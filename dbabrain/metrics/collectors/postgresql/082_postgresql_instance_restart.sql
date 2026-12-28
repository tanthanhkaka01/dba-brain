-- INSTANCE_RESTART for PostgreSQL: the start of the server in the last lookback_hours (24) as an event
-- row - when it came back up - and a summary row with the start and the uptime.
--
-- A restart is one clear CRITICAL message, not metric after metric of Connection failed. Whether it
-- was planned cannot be read, so every start is CRITICAL.
--
-- PostgreSQL keeps only its current start (pg_postmaster_start_time). The starts before it are in the
-- server log, which a pg_monitor login cannot read, so this says the down time is unknown. A run of
-- restarts is seen start by start because the collector reads this every few minutes and stores each
-- start once: only two starts closer together than that interval show as the later one alone.
-- HOST_RESTART says whether the host restarted with it.
--
-- When one server process ends abnormally (killed, out of memory, a crash) PostgreSQL ends every session and
-- recovers, and pg_postmaster_start_time stays as it was, so that was not seen (2.10.0). The checkpointer is
-- started again by it: one that is more than reset_margin_seconds younger than the server is such a reset, an
-- event of its own. From 15 on, where the checkpointer starts with the server - before 15 it starts after a
-- crash recovery, which may last, and its age proves nothing. The summary says when it was not read.
-- No comment here holds a semicolon or a quote, so no client between this file and the server has to
-- read one correctly to find where the statement ends.
WITH params AS (
    SELECT
        10 AS reset_margin_seconds,
        24 AS lookback_hours
),
s AS (
    SELECT pg_postmaster_start_time() AS started,
           now() AS now_,
           p.lookback_hours,
           current_setting('server_version_num')::int >= 150000 AS reset_is_read,
           c.checkpointer_started,
           CASE WHEN current_setting('server_version_num')::int >= 150000
                 AND c.checkpointer_started > pg_postmaster_start_time() + make_interval(secs => p.reset_margin_seconds)
                THEN c.checkpointer_started END AS reset_at
    FROM params p
    CROSS JOIN (SELECT min(a.backend_start) AS checkpointer_started
                FROM pg_stat_activity AS a WHERE a.backend_type = 'checkpointer') AS c
)
SELECT 'start'::varchar(256) AS metric_item,
       EXTRACT(EPOCH FROM (s.now_ - s.started))::bigint::text AS metric_value,
       'summary' AS metric_unit,
       'OK' AS status,
       'started=' || to_char(s.started AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')
           || '; uptime_seconds=' || EXTRACT(EPOCH FROM (s.now_ - s.started))::bigint
           || '; restarts=' || (CASE WHEN s.started >= s.now_ - make_interval(hours => s.lookback_hours) THEN 1 ELSE 0 END
                              + CASE WHEN s.reset_at >= s.now_ - make_interval(hours => s.lookback_hours) THEN 1 ELSE 0 END)
           || '; lookback_hours=' || s.lookback_hours
           || '; last_reset=' || CASE WHEN NOT s.reset_is_read THEN 'not read before 15'
                                      WHEN s.checkpointer_started IS NULL THEN 'not visible to this login (pg_read_all_stats)'
                                      ELSE COALESCE(to_char(s.reset_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'), 'none') END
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
WHERE s.started >= s.now_ - make_interval(hours => s.lookback_hours)
UNION ALL
SELECT ('restart:' || to_char(s.reset_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'))::varchar(256),
       '',
       'event',
       'CRITICAL',
       'kind=instance; engine=PostgreSQL; instance=' || current_setting('port')
           || '; down=unknown; up=' || to_char(s.reset_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')
           || '; role=' || CASE WHEN pg_is_in_recovery() THEN 'standby' ELSE 'primary' END
           || '; shutdown=unexpected (a server process ended abnormally, so PostgreSQL ended every session and recovered - the server log names the process)'
FROM s
WHERE s.reset_at >= s.now_ - make_interval(hours => s.lookback_hours);
