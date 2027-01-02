-- LOCK_DEADLOCK_RECENT (SQL Server 2012+): deadlocks in the last 24 hours, from system_health.
--
-- Read from system_health's event_file target, and from its ring_buffer only where the session has no
-- file. The ring buffer alone missed them: on a busy instance its few MB are taken by other events,
-- and a production server once answered deadlocks_24h=0 at every collection of three days while its
-- system_health files held 211 xml_deadlock_report events (and a deadlock traced by hand was never
-- counted). The file is what Management Studio and db-activity's deadlocks view read.
--
-- Only the files that can hold an event of those 24 hours are read (2.11). The session keeps ten files of 100 MB, a week or a month
-- of them, and all were read whole each 150 seconds: 8 s a run on a quiet instance whose current file held the week, 14 s on a busy
-- one where the day was in three of ten. The count is the same; the message says which were read (files_read):
--   the current one   its name says when it was begun (system_health_0_<FILETIME>.xel): before the day, so it holds all of it
--   n of m            else those written to since the day began, by sys.dm_os_enumerate_filesystem (2017+, in UTC)
--   all               before 2017; where the login may not ask it; and where the folder holds @folder_files_max files or more, for the
--                     function walks through every one of them: 59,000 text files beside the logs made it 25 s, for a read of 2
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
DECLARE @folder_files_max int = 2000;

DECLARE @file nvarchar(4000) = NULL;
DECLARE @source varchar(40) = 'system_health_ring_buffer';
DECLARE @files_read varchar(40) = NULL;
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
    DECLARE @folder nvarchar(4000) = LEFT(@file, LEN(@file) - PATINDEX(N'%[/\]%', REVERSE(@file)) + 1);
    DECLARE @files TABLE (path nvarchar(4000) NOT NULL);
    DECLARE @begun_filetime bigint = TRY_CONVERT(bigint, REPLACE(RIGHT(@file, CHARINDEX(N'_', REVERSE(@file)) - 1), N'.xel', N''));
    SET @source = 'system_health_event_file';

    -- A FILETIME counts 100 ns from 1601-01-01 UTC: whole days of 864,000,000,000 of them, then the seconds of the last one.
    IF DATEADD(second, @begun_filetime % 864000000000 / 10000000, DATEADD(day, @begun_filetime / 864000000000, CAST('1601-01-01' AS datetime2))) < @since
    BEGIN
        INSERT INTO @files (path) VALUES (@file);
        SET @files_read = 'the current one';
    END
    ELSE IF OBJECT_ID(N'sys.dm_os_enumerate_filesystem') IS NOT NULL
    BEGIN TRY
        DECLARE @beside int;
        DECLARE @listed TABLE (path nvarchar(4000) NOT NULL, last_write_time datetime2 NULL);
        EXEC sys.sp_executesql
            N'SELECT @beside = COUNT(*) FROM (SELECT TOP (@most) is_directory FROM sys.dm_os_enumerate_filesystem(@folder, N''*'')) AS f',
            N'@folder nvarchar(4000), @most int, @beside int OUTPUT', @folder = @folder, @most = @folder_files_max, @beside = @beside OUTPUT;
        IF @beside < @folder_files_max
        BEGIN
            INSERT INTO @listed (path, last_write_time)
            EXEC sys.sp_executesql
                N'SELECT full_filesystem_path, last_write_time FROM sys.dm_os_enumerate_filesystem(@folder, N''system_health*.xel'')',
                N'@folder nvarchar(4000)', @folder = @folder;
            -- The one being written to is always read: Windows may be late to state its time.
            INSERT INTO @files (path)
            SELECT path FROM @listed WHERE last_write_time >= @since OR last_write_time IS NULL OR path = @file;
            SET @files_read = CONCAT((SELECT COUNT(*) FROM @files), ' of ', (SELECT COUNT(*) FROM @listed));
        END;
    END TRY
    BEGIN CATCH
        DELETE FROM @files;
    END CATCH;
    IF NOT EXISTS (SELECT 1 FROM @files)
    BEGIN
        INSERT INTO @files (path) VALUES (@folder + N'system_health*.xel');
        SET @files_read = 'all';
    END;

    -- One file at a time, its path in a variable: so the reader itself leaves out every other event. Joined to the list of files by
    -- CROSS APPLY it hands over all of them first, 26,000 a file on a busy instance: 21 s a file where this takes 0.4.
    DECLARE @reports TABLE (event_data nvarchar(max) NULL);
    DECLARE @path nvarchar(4000);
    DECLARE file_cursor CURSOR LOCAL FAST_FORWARD FOR SELECT path FROM @files;
    OPEN file_cursor;
    FETCH NEXT FROM file_cursor INTO @path;
    WHILE @@FETCH_STATUS = 0
    BEGIN
        INSERT INTO @reports (event_data)
        SELECT f.event_data
        FROM sys.fn_xe_file_target_read_file(@path, NULL, NULL, NULL) AS f
        WHERE f.object_name = N'xml_deadlock_report';
        FETCH NEXT FROM file_cursor INTO @path;
    END;
    CLOSE file_cursor;
    DEALLOCATE file_cursor;

    SELECT @count = COUNT(*), @last = MAX(e.event_time),
           @recent = COALESCE(SUM(CASE WHEN e.event_time >= @recent_since THEN 1 ELSE 0 END), 0)
    FROM (SELECT CAST(event_data AS xml).value('(event/@timestamp)[1]', 'datetime2') AS event_time FROM @reports) AS e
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
        ', source=', @source, ', files_read=' + @files_read
    ) AS message
FROM (SELECT @count AS deadlock_count_24h) AS recent;
