-- INSTANCE_RESTART for SQL Server: every start of the instance in the last @lookback_hours (24), each
-- one an event row - when it went down, when it came back, how it went down and whether the host's own
-- start took it there.
--
-- A Windows database host once restarted twice for Windows Update in working hours, and Telegram carried
-- only "Connection failed" metric after metric. Every restart is CRITICAL: whether it was planned cannot be
-- read. A run of 3 or 4 restarts is each one, not the last one only.
--
-- What is read, and only that:
-- * sqlserver_start_time is the current start, readable by every monitoring login. The starts are in
--   order, so a current start older than the window means no start at all in it - and then nothing
--   else is read.
-- * Earlier starts in the window, and how each went down, are in the error logs: each start opens a
--   log with "SQL Server is starting at normal priority", and the log before it ends with "terminating"
--   or "shutdown" when the service was stopped, or with nothing when it died (then the log's last write
--   is the last sign of life, to the minute xp_enumerrorlogs gives). xp_enumerrorlogs and xp_readerrorlog need securityadmin or sysadmin: a
--   login without them gets the current start only, and the summary row says the logs were not read.
--   The logs are read only in the first @errorlog_read_minutes (30) after the newest start: every start
--   of a run of restarts is in them then, and each event is stored the first time it is read, so an
--   instance up for longer costs a row and no read of a log that may hold a million lines. The stop line
--   is looked for only in the last minutes of the log before, the window xp_readerrorlog is given. A login that has the role and
--   not the EXECUTE of the xp_ procedures reads by sp_enumerrorlogs and sp_readerrorlog, which take no window: the lines are
--   then held to it here (2.11).
-- * with_host_start: the host started within 10 minutes before the instance (ms_ticks is the time since
--   the host's own start).
-- One row per start: metric_item restart:<up, UTC>, metric_unit event, status CRITICAL. The collector
-- stores an event once, so a start is reported once however often this runs.
SET NOCOUNT ON;
DECLARE @lookback_hours int = 24;
DECLARE @errorlog_read_minutes int = 30;

DECLARE @now datetime = GETDATE();
DECLARE @offset_minutes int = DATEDIFF(minute, GETDATE(), GETUTCDATE());
DECLARE @since datetime = DATEADD(hour, -@lookback_hours, @now);
DECLARE @start datetime, @host_start datetime;
SELECT @start = sqlserver_start_time,
       @host_start = DATEADD(second, -CAST(ms_ticks / 1000 AS int), @now)
FROM sys.dm_os_sys_info;

DECLARE @logs TABLE (archive int PRIMARY KEY, last_write datetime, size_bytes bigint);
DECLARE @lines TABLE (archive int NULL, at_ datetime, process_info nvarchar(64), txt nvarchar(4000), kind varchar(8) NULL);
DECLARE @events TABLE (up datetime, down datetime NULL, how nvarchar(600));
DECLARE @errorlog nvarchar(600) = N'not needed (no start in the window)';
DECLARE @n int, @oldest int, @stop_from datetime, @stop_to datetime;
DECLARE @direct bit = CASE WHEN HAS_PERMS_BY_NAME(N'master.sys.xp_readerrorlog', N'OBJECT', N'EXECUTE') = 1
                            AND HAS_PERMS_BY_NAME(N'master.sys.xp_enumerrorlogs', N'OBJECT', N'EXECUTE') = 1 THEN 1 ELSE 0 END;
-- What is looked for in each log. A SHUTDOWN typed in T-SQL, WITH NOWAIT too, is "Server shut down by request from login sa."
-- (2.10.0): it names who.
DECLARE @searches TABLE (place int PRIMARY KEY, kind varchar(8), txt nvarchar(60));
INSERT INTO @searches (place, kind, txt)
SELECT 1, 'start', N'starting at normal priority' UNION ALL SELECT 2, 'stop', N'terminating'
UNION ALL SELECT 3, 'stop', N'shutdown has been initiated' UNION ALL SELECT 4, 'stop', N'Server shut down by';
DECLARE @place int, @kind varchar(8), @txt nvarchar(60);

IF @start >= @since
BEGIN
    SET @errorlog = CASE WHEN DATEDIFF(minute, @start, @now) <= @errorlog_read_minutes THEN N'read'
                         ELSE N'not read (the start is older than ' + CONVERT(nvarchar(10), @errorlog_read_minutes)
                              + N' minutes - its events were stored while it was new)' END;
    IF @errorlog = N'read'
    BEGIN TRY
        IF @direct = 1 INSERT INTO @logs (archive, last_write, size_bytes) EXEC master.dbo.xp_enumerrorlogs;
        ELSE INSERT INTO @logs (archive, last_write, size_bytes) EXEC master.sys.sp_enumerrorlogs;
        -- The logs written to in the window, and the one before the oldest of them (its end says how
        -- the first start in the window came about).
        SELECT @oldest = ISNULL(MAX(archive), 0) + 1 FROM @logs WHERE last_write >= @since;
        SET @n = 0;
        WHILE @n <= @oldest AND EXISTS (SELECT 1 FROM @logs WHERE archive = @n)
        BEGIN
            SET @place = 1;
            WHILE @place <= 4
            BEGIN
                SELECT @kind = kind, @txt = txt FROM @searches WHERE place = @place;
                SELECT @stop_from = CASE WHEN @kind = 'stop' THEN DATEADD(minute, -15, last_write) END,
                       @stop_to = CASE WHEN @kind = 'stop' THEN DATEADD(minute, 1, last_write) END
                FROM @logs WHERE archive = @n;
                IF @direct = 1
                    INSERT INTO @lines (at_, process_info, txt) EXEC master.dbo.xp_readerrorlog @n, 1, @txt, NULL, @stop_from, @stop_to;
                ELSE
                    INSERT INTO @lines (at_, process_info, txt) EXEC master.sys.sp_readerrorlog @n, 1, @txt;
                -- A line outside the window is no stop of this log's end: it is kept under a kind nothing reads.
                UPDATE @lines SET archive = @n, kind = CASE WHEN at_ < @stop_from OR at_ > @stop_to THEN 'other' ELSE @kind END WHERE archive IS NULL;
                SET @place = @place + 1;
            END;
            SET @n = @n + 1;
        END;
    END TRY
    BEGIN CATCH
        SET @errorlog = N'not readable: ' + LEFT(ERROR_MESSAGE(), 300);
    END CATCH;

    IF @errorlog = N'read'
        INSERT INTO @events (up, down, how)
        SELECT
            -- The current start is sqlserver_start_time, so one start keeps one item on every read. The newest line alone: a
            -- start three minutes before it is another restart, and under one name the second of the two was never stored.
            CASE WHEN ABS(DATEDIFF(second, s.at_, @start)) <= 300 AND s.at_ = (SELECT MAX(l.at_) FROM @lines AS l WHERE l.kind = 'start')
                 THEN @start ELSE s.at_ END,
            -- Only a shutdown line says when it went down. The log's last write is no down time: a quiet
            -- instance writes nothing for days (on a lab a container restart read as down 13 days), so
            -- without the line the down time is not known and the last write is told as such.
            stop_line.at_,
            CASE
                WHEN stop_line.at_ IS NOT NULL THEN N'shutdown=clean' + N'; reason=' + REPLACE(REPLACE(LEFT(stop_line.txt, 240), N';', N','), CHAR(10), N' ')
                WHEN before_log.last_write IS NOT NULL THEN N'shutdown=unexpected (the log before ends without a shutdown line - power off, crash or a killed process - down after its last write, not to be read closer)'
                    + N'; last_log=' + CONVERT(nvarchar(19), DATEADD(minute, @offset_minutes, before_log.last_write), 126) + N'Z'
                ELSE N'shutdown=unknown (the log before this start is no longer kept)'
            END
        FROM @lines s
        LEFT JOIN @logs before_log ON before_log.archive = s.archive + 1
        OUTER APPLY (SELECT TOP (1) l.at_, l.txt FROM @lines l
                     WHERE l.archive = s.archive + 1 AND l.kind = 'stop'
                     ORDER BY l.at_ DESC) stop_line
        WHERE s.kind = 'start' AND s.at_ >= DATEADD(minute, -5, @since);

    -- The current start, when the logs did not show it (not readable, or cycled away).
    IF NOT EXISTS (SELECT 1 FROM @events WHERE up = @start)
        INSERT INTO @events (up, down, how)
        VALUES (@start, NULL, N'shutdown=unknown; errorlog=' + @errorlog);
END;

SELECT
    'start' AS metric_item,
    CONVERT(varchar(20), DATEDIFF(second, @start, @now)) AS metric_value,
    'summary' AS metric_unit,
    'OK' AS status,
    'started=' + CONVERT(varchar(19), DATEADD(minute, @offset_minutes, @start), 126) + 'Z'
        + '; uptime_seconds=' + CONVERT(varchar(20), DATEDIFF(second, @start, @now))
        + '; host_started=' + CONVERT(varchar(19), DATEADD(minute, @offset_minutes, @host_start), 126) + 'Z'
        + '; restarts=' + CONVERT(varchar(10), (SELECT COUNT(*) FROM @events WHERE up >= @since))
        + '; lookback_hours=' + CONVERT(varchar(10), @lookback_hours)
        + '; errorlog=' + REPLACE(@errorlog, ';', ',') AS message
UNION ALL
SELECT
    'restart:' + CONVERT(varchar(19), DATEADD(minute, @offset_minutes, e.up), 126) + 'Z',
    CASE WHEN e.down IS NULL THEN '' ELSE CONVERT(varchar(20), DATEDIFF(second, e.down, e.up)) END,
    'event',
    'CRITICAL',
    'kind=instance; engine=SQL Server; instance=' + COALESCE(CONVERT(varchar(128), SERVERPROPERTY('InstanceName')), 'MSSQLSERVER')
        + '; down=' + CASE WHEN e.down IS NULL THEN 'unknown' ELSE CONVERT(varchar(19), DATEADD(minute, @offset_minutes, e.down), 126) + 'Z' END
        + '; up=' + CONVERT(varchar(19), DATEADD(minute, @offset_minutes, e.up), 126) + 'Z'
        + CASE WHEN e.down IS NULL THEN '' ELSE '; down_seconds=' + CONVERT(varchar(20), DATEDIFF(second, e.down, e.up)) END
        + '; with_host_start=' + CASE WHEN e.up = @start AND DATEDIFF(second, @host_start, e.up) BETWEEN 0 AND 600 THEN 'yes'
                                      WHEN e.up = @start THEN 'no (the host was up before it: the service alone restarted)'
                                      ELSE 'not read (an earlier start: HOST_RESTART says whether the host restarted)' END
        + '; ' + CONVERT(nvarchar(600), e.how)
FROM @events e
WHERE e.up >= @since;
