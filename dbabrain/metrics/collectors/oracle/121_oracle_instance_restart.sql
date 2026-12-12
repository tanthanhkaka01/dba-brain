-- INSTANCE_RESTART for Oracle (9i and later): the start of the instance in the last lookback_hours (24)
-- as an event row - when it came back up - and a summary row with the start and the uptime.
--
-- The operator, 2026-12-11: a restart must be one clear CRITICAL message, not metric after metric of
-- Connection failed. Whether it was planned cannot be read, so every start is CRITICAL.
--
-- v$instance keeps only the current start. Earlier starts and how the instance went down are in the
-- alert log, which the monitoring login is not asked to read, so the down time is said to be unknown.
-- A run of restarts is seen start by start because the collector reads this every few minutes and
-- stores each start once. startup_time is in the clock of the database host, turned to UTC by that
-- clock own offset (SYSTIMESTAMP against SYSDATE). HOST_RESTART says whether the host restarted.
-- No comment here holds a semicolon or a quote, so no client between this file and the server has to
-- read one correctly to find where the statement ends.
WITH params AS (
    SELECT
        24 AS lookback_hours
    FROM dual
),
s AS (
    SELECT i.instance_name,
           i.startup_time + (CAST(SYS_EXTRACT_UTC(SYSTIMESTAMP) AS DATE) - SYSDATE) AS started_utc,
           ROUND((SYSDATE - i.startup_time) * 86400) AS uptime_seconds,
           CASE WHEN i.startup_time >= SYSDATE - p.lookback_hours / 24 THEN 1 ELSE 0 END AS in_window,
           p.lookback_hours
    FROM v$instance i
    CROSS JOIN params p
)
SELECT CAST('start' AS varchar2(256)) AS metric_item,
       TO_CHAR(s.uptime_seconds) AS metric_value,
       'summary' AS metric_unit,
       'OK' AS status,
       'started=' || TO_CHAR(s.started_utc, 'YYYY-MM-DD"T"HH24:MI:SS') || 'Z'
           || '; uptime_seconds=' || s.uptime_seconds
           || '; restarts=' || s.in_window
           || '; lookback_hours=' || s.lookback_hours
           || '; earlier_starts=in the alert log, not read' AS message
FROM s
UNION ALL
SELECT CAST('restart:' || TO_CHAR(s.started_utc, 'YYYY-MM-DD"T"HH24:MI:SS') || 'Z' AS varchar2(256)),
       NULL,
       'event',
       'CRITICAL',
       'kind=instance; engine=Oracle; instance=' || s.instance_name
           || '; down=unknown; up=' || TO_CHAR(s.started_utc, 'YYYY-MM-DD"T"HH24:MI:SS') || 'Z'
           || '; shutdown=unknown (how the instance went down is in its alert log, not read)'
FROM s
WHERE s.in_window = 1;
