-- SQL_SCHEDULERS_OFFLINE (SQL Server, every version): CPU schedulers and memory nodes the engine
-- does not use.
--
-- The 2026-12-11 SQL Server audit, gap 3: SYSTEM_CPU_MEMORY counts the online schedulers and prints
-- cpu_count beside them, and compares nothing. A scheduler reads VISIBLE OFFLINE when the engine was
-- told not to use that CPU - most often an edition's core limit on a virtual machine given more cores
-- (Standard edition uses at most 4 sockets or 24 cores, and a VM presented as many single-core
-- sockets loses the rest), or an affinity mask left behind. A memory node OFFLINE takes its memory
-- with it. sp_Blitz checks 101 and 110, priority 10 (Brent Ozar Unlimited, First Responder Kit).
--
-- Read only from sys.dm_os_schedulers and sys.dm_os_nodes (both from SQL Server 2005/2008), so one
-- file serves every version. The dedicated admin connection's node (ONLINE DAC) is the engine's own
-- and is left out. WARNING, not CRITICAL: the instance runs, on less than it was given.
SET NOCOUNT ON;

DECLARE @cpu_count int, @online int, @offline int, @nodes int, @nodes_offline int;
SELECT @cpu_count = cpu_count FROM sys.dm_os_sys_info;
SELECT @online = SUM(CASE WHEN status = 'VISIBLE ONLINE' THEN 1 ELSE 0 END),
       @offline = SUM(CASE WHEN status = 'VISIBLE OFFLINE' THEN 1 ELSE 0 END)
FROM sys.dm_os_schedulers;
SELECT @nodes = COUNT(*),
       @nodes_offline = SUM(CASE WHEN node_state_desc LIKE '%OFFLINE%' THEN 1 ELSE 0 END)
FROM sys.dm_os_nodes
WHERE node_state_desc <> 'ONLINE DAC';

DECLARE @edition varchar(128);
SET @edition = CAST(SERVERPROPERTY('Edition') AS varchar(128));

SELECT
    CAST('cpu_schedulers' AS varchar(256)) AS metric_item,
    CAST(ISNULL(@offline, 0) AS varchar(32)) AS metric_value,
    CAST('offline_schedulers' AS varchar(32)) AS metric_unit,
    CAST(CASE WHEN ISNULL(@offline, 0) > 0 THEN 'WARNING' ELSE 'OK' END AS varchar(16)) AS status,
    CAST('visible_offline=' + CAST(ISNULL(@offline, 0) AS varchar(10))
        + ', visible_online=' + CAST(ISNULL(@online, 0) AS varchar(10))
        + ', cpu_count=' + ISNULL(CAST(@cpu_count AS varchar(10)), 'N/A')
        + ', edition=' + ISNULL(REPLACE(@edition, ',', ' '), 'N/A')
        + CASE WHEN ISNULL(@offline, 0) > 0
               THEN ', action=check the edition core limit against the VM sockets and cores and any affinity mask'
               ELSE '' END
        AS varchar(1000)) AS message

UNION ALL

SELECT
    CAST('memory_nodes' AS varchar(256)),
    CAST(ISNULL(@nodes_offline, 0) AS varchar(32)),
    CAST('offline_nodes' AS varchar(32)),
    CAST(CASE WHEN ISNULL(@nodes_offline, 0) > 0 THEN 'WARNING' ELSE 'OK' END AS varchar(16)),
    CAST('nodes_offline=' + CAST(ISNULL(@nodes_offline, 0) AS varchar(10))
        + ', nodes=' + CAST(ISNULL(@nodes, 0) AS varchar(10))
        + ', node_states=' + ISNULL(STUFF((
              SELECT ' ' + CAST(n.node_id AS varchar(10)) + ':' + REPLACE(n.node_state_desc, ' ', '_')
              FROM sys.dm_os_nodes AS n
              WHERE n.node_state_desc <> 'ONLINE DAC'
              ORDER BY n.node_id
              FOR XML PATH('')), 1, 1, ''), 'N/A')
        AS varchar(1000));
