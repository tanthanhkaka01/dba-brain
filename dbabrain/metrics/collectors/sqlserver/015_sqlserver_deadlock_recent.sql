-- LOCK_DEADLOCK_RECENT (SQL Server 2012+): deadlocks in the last 24 hours, from system_health.
--
-- Read from system_health's event_file target, and from its ring_buffer only where the session has no
-- file. The ring buffer alone missed them: on a busy instance its few MB are taken by other events,
-- and a production server once answered deadlocks_24h=0 at every collection of three days while its
-- system_health files held 211 xml_deadlock_report events (and a deadlock traced by hand was never
-- counted). The file is what Management Studio and db-activity's deadlocks view read.
--
-- The event's own timestamp is UTC (event_data, not timestamp_utc: that column is 2017+), compared
-- with SYSUTCDATETIME() - no offset arithmetic, so a server in any zone counts the same 24 hours.
--
-- The STATUS is judged on the deadlocks of the last collection interval, the 24-hour count stays the
-- value and the message. Judged on the 24 hours, one deadlock kept every collection of the next day
-- CRITICAL: a production server's 40 deadlocks of a day were 586 bad samples, and its blocking SLO
-- read 48 % for the 20 samples of real blocking beside them. A deadlock is now bad in the
-- collections that first see it. @deadlock_status_window_seconds is the metric's interval and
-- @deadlock_critical_24h the day's count that makes a new deadlock CRITICAL; both are stated in
-- metric_definitions.json (sql_settings), the numbers here the defaults when this file runs by hand.
SET NOCOUNT ON;

DECLARE @deadlock_status_window_seconds int = 150;
DECLARE @deadlock_critical_24h int = 5;

DECLARE @file nvarchar(4000) = NULL;
DECLARE @source varchar(40) = 'system_health_ring_buffer';
DECLARE @since datetime2 = DATEADD(hour, -24, SYSUTCDATETIME());
DECLARE @count int = 0;
DECLARE @last datetime2 = NULL;
DECLARE @recent int = 0;
DECLARE @recent_since datetime2 = DATEADD(second, -@deadlock_status_window_seconds, SYSUTCDATETIME());

SELECT @file = CAST(t.target_data AS xml).value('(EventFileTarget/File/@name)[1]', 'nvarchar(4000)')
FROM sys.dm_xe_session_targets AS t
JOIN sys.dm_xe_sessions AS s ON s.address = t.event_session_address
WHERE s.name = 'system_health' AND t.target_name = 'event_file';

IF @file IS NOT NULL
BEGIN
    -- Every rollover file of the session: the path of the current one up to its last slash, then
    -- system_health*.xel - the session's own folder, wherever the instance keeps its log. A slash of
    -- either kind: SQL Server on Linux has no backslash in the path, and looking for one alone left the
    -- whole path before the pattern, which matches no file - 0 deadlocks, whatever happened (2.10.0).
    SET @file = LEFT(@file, LEN(@file) - PATINDEX(N'%[/\]%', REVERSE(@file)) + 1) + N'system_health*.xel';
    SET @source = 'system_health_event_file';

    SELECT @count = COUNT(*), @last = MAX(e.event_time),
           @recent = COALESCE(SUM(CASE WHEN e.event_time >= @recent_since THEN 1 ELSE 0 END), 0)
    FROM (
        SELECT CAST(f.event_data AS xml).value('(event/@timestamp)[1]', 'datetime2') AS event_time
        FROM sys.fn_xe_file_target_read_file(@file, NULL, NULL, NULL) AS f
        WHERE f.object_name = N'xml_deadlock_report'
    ) AS e
    WHERE e.event_time >= @since;
END
ELSE
BEGIN
    SELECT @count = COUNT(*), @last = MAX(e.event_time),
           @recent = COALESCE(SUM(CASE WHEN e.event_time >= @recent_since THEN 1 ELSE 0 END), 0)
    FROM (
        SELECT n.value('(@timestamp)[1]', 'datetime2') AS event_time
        FROM (
            SELECT CAST(t.target_data AS xml) AS target_data
            FROM sys.dm_xe_session_targets AS t
            JOIN sys.dm_xe_sessions AS s ON s.address = t.event_session_address
            WHERE s.name = 'system_health' AND t.target_name = 'ring_buffer'
        ) AS r
        CROSS APPLY r.target_data.nodes('//RingBufferTarget/event[@name="xml_deadlock_report"]') AS q(n)
    ) AS e
    WHERE e.event_time >= @since;
END

SELECT
    CAST('deadlock' AS varchar(256)) AS metric_item,
    CAST(deadlock_count_24h AS varchar(32)) AS metric_value,
    CAST('deadlocks_24h' AS varchar(32)) AS metric_unit,
    CASE
        WHEN @recent > 0 AND deadlock_count_24h >= @deadlock_critical_24h THEN 'CRITICAL'
        WHEN @recent > 0 THEN 'WARNING'
        ELSE 'OK'
    END AS status,
    CONCAT(
        'deadlocks_24h=', deadlock_count_24h,
        ', new_in_last_', @deadlock_status_window_seconds, 's=', @recent,
        ', last_deadlock_utc=', COALESCE(CONVERT(varchar(19), @last, 120), 'none'),
        ', source=', @source
    ) AS message
FROM (SELECT @count AS deadlock_count_24h) AS recent;
