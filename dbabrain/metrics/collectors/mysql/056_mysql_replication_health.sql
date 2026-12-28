-- AVAILABILITY_DATABASE_HEALTH (MySQL 8.0 and later): is replication healthy, on a replica, a source and a group.
--
-- A row for each channel's receiver (does it reach its source), one for its applier (does it apply, and how far behind), one
-- for each member of a replication group, one that counts the replicas fed from here, and NOT_CONFIGURED on a server of its own.
--
--   receiver  ON OK, CONNECTING WARNING (the source does not answer), OFF CRITICAL with an error, WARNING without: a person
--             stopped it.
--   applier   OFF the same way. Behind by lag_warning_seconds WARNING, lag_critical_seconds CRITICAL: the age of the
--             transaction being applied now, from its commit on the server it was first made on. The two servers' clocks are
--             held to each other by it. With nothing being applied there is no lag to state.
--   member    ONLINE OK, RECOVERING WARNING, any other state CRITICAL.
--
-- From performance_schema, which SHOW REPLICA STATUS fills as well: a file of a metric is a SELECT. MariaDB has none of these
-- tables. The error text is the server's own and may quote a row, so it is cut at 200 letters.
WITH params AS (
    SELECT
        3600 AS lag_critical_seconds,
        900 AS lag_warning_seconds
),
receiver AS (
    SELECT s.CHANNEL_NAME AS channel, s.SERVICE_STATE AS state, s.LAST_ERROR_NUMBER AS error_number,
           s.LAST_ERROR_MESSAGE AS error_text, c.HOST AS source_host, c.PORT AS source_port
    FROM performance_schema.replication_connection_status AS s
    JOIN performance_schema.replication_connection_configuration AS c ON c.CHANNEL_NAME = s.CHANNEL_NAME
    WHERE s.CHANNEL_NAME NOT LIKE 'group\_replication%'
),
applier AS (
    SELECT a.CHANNEL_NAME AS channel, a.SERVICE_STATE AS state,
           GREATEST(COALESCE(MAX(w.LAST_ERROR_NUMBER), 0), COALESCE(MAX(k.LAST_ERROR_NUMBER), 0)) AS error_number,
           COALESCE(NULLIF(MAX(w.LAST_ERROR_MESSAGE), ''), MAX(k.LAST_ERROR_MESSAGE)) AS error_text,
           MAX(CASE WHEN w.APPLYING_TRANSACTION <> ''
                    THEN GREATEST(0, TIMESTAMPDIFF(SECOND, w.APPLYING_TRANSACTION_ORIGINAL_COMMIT_TIMESTAMP, NOW(6))) END) AS lag_seconds
    FROM performance_schema.replication_applier_status AS a
    LEFT JOIN performance_schema.replication_applier_status_by_worker AS w ON w.CHANNEL_NAME = a.CHANNEL_NAME
    LEFT JOIN performance_schema.replication_applier_status_by_coordinator AS k ON k.CHANNEL_NAME = a.CHANNEL_NAME
    WHERE a.CHANNEL_NAME NOT LIKE 'group\_replication%'
    GROUP BY a.CHANNEL_NAME, a.SERVICE_STATE
),
fed AS (
    SELECT COUNT(*) AS replicas FROM information_schema.processlist WHERE command LIKE 'Binlog Dump%'
)
SELECT CAST(CONCAT('receiver', CASE WHEN r.channel = '' THEN '' ELSE CONCAT(':', r.channel) END) AS CHAR(256)) AS metric_item,
       CAST(r.state AS CHAR(64)) AS metric_value,
       CAST(NULL AS CHAR(32)) AS metric_unit,
       CASE WHEN r.state = 'ON' THEN 'OK' WHEN r.state = 'OFF' AND r.error_number <> 0 THEN 'CRITICAL' ELSE 'WARNING' END AS status,
       CONCAT('receiver=', r.state, ', source=', r.source_host, ':', r.source_port, ', error=',
              CASE WHEN r.error_number = 0 THEN 'none' ELSE CONCAT(r.error_number, ' ', REPLACE(LEFT(r.error_text, 200), ',', ' ')) END) AS message
FROM receiver AS r
UNION ALL
SELECT CAST(CONCAT('applier', CASE WHEN a.channel = '' THEN '' ELSE CONCAT(':', a.channel) END) AS CHAR(256)),
       CAST(CASE WHEN a.state = 'ON' THEN COALESCE(a.lag_seconds, 0) ELSE a.state END AS CHAR(64)),
       CAST(CASE WHEN a.state = 'ON' THEN 'seconds' END AS CHAR(32)),
       CASE WHEN a.state <> 'ON' AND a.error_number <> 0 THEN 'CRITICAL'
            WHEN a.state <> 'ON' THEN 'WARNING'
            WHEN a.lag_seconds >= p.lag_critical_seconds THEN 'CRITICAL'
            WHEN a.lag_seconds >= p.lag_warning_seconds THEN 'WARNING'
            ELSE 'OK' END,
       CONCAT('applier=', a.state, ', lag_seconds=', COALESCE(a.lag_seconds, 'none being applied'), ', error=',
              CASE WHEN a.error_number = 0 THEN 'none' ELSE CONCAT(a.error_number, ' ', REPLACE(LEFT(a.error_text, 200), ',', ' ')) END,
              ', read_only=', CASE WHEN @@global.read_only = 1 THEN 'ON' ELSE 'OFF (this replica takes writes of its own)' END)
FROM applier AS a
JOIN receiver AS r ON r.channel = a.channel
CROSS JOIN params AS p
UNION ALL
SELECT CAST(CONCAT('member:', m.MEMBER_HOST, ':', m.MEMBER_PORT) AS CHAR(256)),
       CAST(m.MEMBER_STATE AS CHAR(64)),
       CAST(NULL AS CHAR(32)),
       CASE m.MEMBER_STATE WHEN 'ONLINE' THEN 'OK' WHEN 'RECOVERING' THEN 'WARNING' ELSE 'CRITICAL' END,
       CONCAT('group_member=', m.MEMBER_HOST, ':', m.MEMBER_PORT, ', state=', m.MEMBER_STATE, ', role=', m.MEMBER_ROLE)
FROM performance_schema.replication_group_members AS m
WHERE m.MEMBER_ID <> ''
UNION ALL
SELECT CAST('replicas' AS CHAR(256)), CAST(f.replicas AS CHAR(64)), CAST('replicas' AS CHAR(32)), 'LOGGING',
       CONCAT('replicas_connected=', f.replicas, ', note=how many there should be is not known to the server')
FROM fed AS f
WHERE f.replicas > 0
UNION ALL
SELECT CAST('replication' AS CHAR(256)), CAST('NOT_CONFIGURED' AS CHAR(64)), CAST(NULL AS CHAR(32)), 'OK',
       'Replication is not configured: no channel, no group, and no replica reads from this server.'
FROM fed AS f
WHERE f.replicas = 0
  AND NOT EXISTS (SELECT 1 FROM receiver)
  AND NOT EXISTS (SELECT 1 FROM performance_schema.replication_group_members WHERE MEMBER_ID <> '');
