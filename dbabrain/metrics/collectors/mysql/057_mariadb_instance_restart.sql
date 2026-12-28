-- INSTANCE_RESTART for MariaDB: the start of the server in the last lookback_hours (24) as an event row - when it came back
-- up - and a summary row with the start and the uptime.
--
-- A restart is one clear CRITICAL message, not metric after metric of Connection failed. Whether it was planned cannot be
-- read, so every start is CRITICAL. The server keeps only its current start, as its uptime in seconds. Both the uptime and
-- UNIX_TIMESTAMP() are taken at the start of this statement, so their difference is the same second at every read, also after
-- the clock was set: the item names one start, and is told once. MySQL keeps it in
-- performance_schema: 057_mysql_instance_restart.sql.
WITH params AS (
    SELECT
        24 AS lookback_hours
),
s AS (
    SELECT CAST(g.VARIABLE_VALUE AS SIGNED) AS uptime,
           TIMESTAMPADD(SECOND, UNIX_TIMESTAMP() - CAST(g.VARIABLE_VALUE AS SIGNED), '1970-01-01 00:00:00') AS started_utc,
           p.lookback_hours
    FROM information_schema.GLOBAL_STATUS AS g
    CROSS JOIN params AS p
    WHERE g.VARIABLE_NAME = 'Uptime'
)
SELECT CAST('start' AS CHAR(256)) AS metric_item,
       CAST(s.uptime AS CHAR(64)) AS metric_value,
       CAST('summary' AS CHAR(32)) AS metric_unit,
       'OK' AS status,
       CONCAT('started=', DATE_FORMAT(s.started_utc, '%Y-%m-%dT%H:%i:%sZ'), '; uptime_seconds=', s.uptime,
              '; restarts=', CASE WHEN s.uptime <= s.lookback_hours * 3600 THEN 1 ELSE 0 END,
              '; lookback_hours=', s.lookback_hours, '; earlier_starts=not kept by the server') AS message
FROM s
UNION ALL
SELECT CAST(CONCAT('restart:', DATE_FORMAT(s.started_utc, '%Y-%m-%dT%H:%i:%sZ')) AS CHAR(256)),
       '',
       'event',
       'CRITICAL',
       CONCAT('kind=instance; engine=MariaDB; instance=', @@port, '; down=unknown; up=', DATE_FORMAT(s.started_utc, '%Y-%m-%dT%H:%i:%sZ'),
              '; shutdown=unknown (the server keeps no record of how it last stopped that a monitoring login can read)')
FROM s
WHERE s.uptime <= s.lookback_hours * 3600;
