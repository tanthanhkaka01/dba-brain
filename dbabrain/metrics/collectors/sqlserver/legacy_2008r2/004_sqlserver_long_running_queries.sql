-- QUERY_LONG_RUNNING: user requests running 300 s and longer, one row per database.
--
-- The engine's own maintenance - DBCC, BACKUP, RESTORE - is reported on an item of its own,
-- 'maintenance | <database>', at LOGGING. Counted with the queries, a nightly DBCC on a production
-- server was the only long-running query of a day and put its SLO at risk, and every FULL backup
-- longer than five minutes did the same; neither is a query that is stuck. The command names are
-- SQL Server's own, which is why they are written here and not in configuration.
;WITH long_requests AS
(
    SELECT
        r.session_id,
        COALESCE(DB_NAME(r.database_id), 'server') COLLATE DATABASE_DEFAULT AS database_name,
        r.status AS request_status,
        r.command,
        CAST(r.total_elapsed_time AS bigint) / 1000 AS elapsed_seconds,
        CAST(r.cpu_time AS bigint) / 1000 AS cpu_seconds,
        r.reads,
        r.writes,
        r.logical_reads,
        r.wait_type,
        r.blocking_session_id,
        s.login_name,
        s.host_name,
        c.client_net_address AS client_ip,
        s.program_name,
        CASE WHEN r.command LIKE 'DBCC%' OR r.command LIKE 'BACKUP%' OR r.command LIKE 'RESTORE%'
             THEN 1 ELSE 0 END AS is_maintenance
    FROM sys.dm_exec_requests AS r
    JOIN sys.dm_exec_sessions AS s
        ON r.session_id = s.session_id
    -- The request's own connection (one row per request, MARS included), for client_ip: host_name
    -- is whatever the client says it is; client_net_address is where SQL Server saw it come from.
    -- 0.25.0 added it to every collector that already joined this view and missed these, whose
    -- join was only in a commented-out draft (0.26.0).
    LEFT JOIN sys.dm_exec_connections AS c
        ON c.connection_id = r.connection_id
    WHERE r.session_id <> @@SPID
      AND s.is_user_process = 1
      AND r.total_elapsed_time >= 300000
      -- sp_server_diagnostics: the health check a failover cluster or an availability group keeps running for as
      -- long as the instance is up. It sleeps in the first wait and works in the second. With the first alone here it
      -- was a CRITICAL of 2147483 seconds - the most total_elapsed_time can hold - each time it was read at work.
      AND NOT (
          COALESCE(DB_NAME(r.database_id), 'server') = 'master'
          AND r.command = 'EXECUTE'
          AND ISNULL(r.wait_type, '') IN ('SP_SERVER_DIAGNOSTICS_SLEEP', 'PREEMPTIVE_SP_SERVER_DIAGNOSTICS')
      )
),
ranked AS
(
    SELECT
        *,
        ROW_NUMBER() OVER
        (
            PARTITION BY database_name, is_maintenance
            ORDER BY elapsed_seconds DESC, cpu_seconds DESC, logical_reads DESC
        ) AS rn
    FROM long_requests
)
SELECT
    CAST(CASE WHEN is_maintenance = 1 THEN 'maintenance | ' + database_name ELSE database_name END
         AS varchar(256)) AS metric_item,
    CAST(MAX(elapsed_seconds) AS varchar(32)) AS metric_value,
    CAST('seconds' AS varchar(32)) AS metric_unit,
    CASE
        WHEN is_maintenance = 1 THEN 'LOGGING'
        WHEN MAX(elapsed_seconds) >= 3600 THEN 'CRITICAL'
        WHEN MAX(elapsed_seconds) >= 900 THEN 'WARNING'
        ELSE 'OK'
    END AS status,
    'running_requests=' + CAST(COUNT(*) AS varchar(32))
        + ', max_elapsed_seconds=' + CAST(MAX(elapsed_seconds) AS varchar(32))
        + ', top_session_id=' + ISNULL(CAST(MAX(CASE WHEN rn = 1 THEN session_id END) AS varchar(32)), '')
        + ', top_status=' + ISNULL(MAX(CASE WHEN rn = 1 THEN request_status END), '')
        + ', command=' + ISNULL(MAX(CASE WHEN rn = 1 THEN command END), '')
        + ', wait_type=' + ISNULL(MAX(CASE WHEN rn = 1 THEN wait_type END), '')
        + ', blocking_session_id=' + ISNULL(CAST(MAX(CASE WHEN rn = 1 THEN blocking_session_id END) AS varchar(32)), '')
        + ', cpu_seconds=' + ISNULL(CAST(MAX(CASE WHEN rn = 1 THEN cpu_seconds END) AS varchar(32)), '')
        + ', reads=' + ISNULL(CAST(MAX(CASE WHEN rn = 1 THEN reads END) AS varchar(32)), '')
        + ', writes=' + ISNULL(CAST(MAX(CASE WHEN rn = 1 THEN writes END) AS varchar(32)), '')
        + ', logical_reads=' + ISNULL(CAST(MAX(CASE WHEN rn = 1 THEN logical_reads END) AS varchar(32)), '')
        + ', login=' + ISNULL(MAX(CASE WHEN rn = 1 THEN login_name END), '')
        + ', host=' + ISNULL(MAX(CASE WHEN rn = 1 THEN host_name END), '')
        + ', client_ip=' + ISNULL(CAST(MAX(CASE WHEN rn = 1 THEN client_ip END) AS varchar(48)), '')
        + ', app=' + ISNULL(MAX(CASE WHEN rn = 1 THEN program_name END), '') AS message
FROM ranked
GROUP BY database_name, is_maintenance

UNION ALL

SELECT
    CAST('server' AS varchar(256)) AS metric_item,
    CAST('0' AS varchar(32)) AS metric_value,
    CAST('seconds' AS varchar(32)) AS metric_unit,
    'OK' AS status,
    'No user request running longer than 300 seconds.' AS message
WHERE NOT EXISTS
(
    SELECT 1
    FROM long_requests
    WHERE is_maintenance = 0
);

-- -- if have critical then check detail
-- SELECT
--     r.session_id,
--     s.login_name,
--     s.host_name,
--     s.program_name,
--     c.client_net_address AS client_ip,
--     c.local_net_address AS server_ip,
--     s.status AS session_status,
--     r.status AS request_status,
--     r.command,
--     r.start_time,
--     DATEDIFF(SECOND, r.start_time, GETDATE()) AS elapsed_seconds,
--     r.cpu_time / 1000 AS cpu_seconds,
--     r.reads,
--     r.writes,
--     r.logical_reads,
--     r.wait_type,
--     r.blocking_session_id,
--     DB_NAME(r.database_id) AS database_name,
--     OBJECT_NAME(t.objectid, t.dbid) AS object_name_from_sql_text,
--     t.text AS full_sql_text,
--     SUBSTRING(
--         t.text,
--         (r.statement_start_offset / 2) + 1,
--         (
--             CASE r.statement_end_offset
--                 WHEN -1 THEN DATALENGTH(t.text)
--                 ELSE r.statement_end_offset
--             END - r.statement_start_offset
--         ) / 2 + 1
--     ) AS running_statement,
--     qp.query_plan
-- FROM sys.dm_exec_requests AS r
-- JOIN sys.dm_exec_sessions AS s
--     ON r.session_id = s.session_id
-- LEFT JOIN sys.dm_exec_connections c
--     ON r.connection_id = c.connection_id
-- OUTER APPLY sys.dm_exec_sql_text(r.sql_handle) t
-- OUTER APPLY sys.dm_exec_query_plan(r.plan_handle) qp
-- WHERE r.session_id <> @@SPID
--   AND s.is_user_process = 1
--   AND r.total_elapsed_time >= 300000
--   AND NOT (
--       COALESCE(DB_NAME(r.database_id), 'server') = 'master'
--       AND r.command = 'EXECUTE'
--       AND ISNULL(r.wait_type, '') IN ('SP_SERVER_DIAGNOSTICS_SLEEP', 'PREEMPTIVE_SP_SERVER_DIAGNOSTICS')
--   );