-- INSTANCE_CONNECTIONS (MySQL, MariaDB): the sessions of the server, and how near they are to max_connections.
--
-- "server"           the sessions and what they do, as before.
-- "max_connections"  the client sessions held to @@max_connections (2.10.0): it was held to nothing, and the first word of a
--                    full server was the application's "Too many connections". 75 / 90 %, as on PostgreSQL. MySQL keeps one
--                    connection more for an administrator. The server's own threads (replication, the event scheduler) take none.
--
-- A login without PROCESS sees its own sessions alone, and no error says so: then the second row is not judged and names
-- the right. PROCESS is looked for among the rights given to this login itself - one that comes by a role reads as missing.
SELECT
    CAST('server' AS CHAR(256)) AS metric_item,
    CAST(COUNT(*) AS CHAR(32)) AS metric_value,
    CAST('sessions' AS CHAR(32)) AS metric_unit,
    CASE
        WHEN SUM(CASE WHEN state LIKE '%lock%' THEN 1 ELSE 0 END) > 0 THEN 'WARNING'
        ELSE 'OK'
    END AS status,
    CONCAT(
        'active_sessions=', COUNT(*),
        ', running_threads=', COALESCE(SUM(CASE WHEN command <> 'Sleep' THEN 1 ELSE 0 END), 0),
        ', lock_wait_sessions=', COALESCE(SUM(CASE WHEN state LIKE '%lock%' THEN 1 ELSE 0 END), 0)
    ) AS message
FROM information_schema.processlist
WHERE id <> CONNECTION_ID()
UNION ALL
SELECT
    CAST('max_connections' AS CHAR(256)),
    CAST(CASE WHEN g.sees_all > 0 THEN ROUND(100.0 * c.clients / @@global.max_connections, 1) END AS CHAR(32)),
    CAST('percent' AS CHAR(32)),
    CASE
        WHEN g.sees_all = 0 THEN 'LOGGING'
        WHEN c.clients >= @@global.max_connections * p.critical_pct / 100.0 THEN 'CRITICAL'
        WHEN c.clients >= @@global.max_connections * p.warning_pct / 100.0 THEN 'WARNING'
        ELSE 'OK'
    END,
    CASE
        WHEN g.sees_all = 0 THEN CONCAT('not judged: this login has no PROCESS, so it sees its own sessions alone, max_connections=',
                                        @@global.max_connections)
        ELSE CONCAT('client_sessions=', c.clients, ', max_connections=', @@global.max_connections,
                    ', warning_at_pct=', p.warning_pct, ', critical_at_pct=', p.critical_pct)
    END
FROM (SELECT 90 AS critical_pct, 75 AS warning_pct) AS p
CROSS JOIN (SELECT COUNT(*) AS clients FROM information_schema.processlist
            WHERE user NOT IN ('system user', 'event_scheduler')) AS c
CROSS JOIN (SELECT COUNT(*) AS sees_all FROM information_schema.user_privileges
            WHERE privilege_type IN ('PROCESS', 'SUPER')
              AND grantee = CONCAT('''', SUBSTRING_INDEX(CURRENT_USER(), '@', 1), '''@''', SUBSTRING_INDEX(CURRENT_USER(), '@', -1), '''')) AS g;
