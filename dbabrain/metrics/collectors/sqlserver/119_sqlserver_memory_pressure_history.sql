-- MEMORY_PRESSURE_HISTORY (SQL Server, every version): a low-memory signal between two samples, and
-- the buffer pool held below its target.
--
-- The 2026-12-11 SQL Server audit, gap 5: SYSTEM_CPU_MEMORY grades the low-memory flags as they are
-- at the instant it runs, every 10 minutes; a pressure event that came and went between two runs was
-- never seen. SQL Server keeps its own history of them: the resource monitor writes a record to
-- RING_BUFFER_RESOURCE_MONITOR at each memory notification, and this reads the last @lookback_hours of
-- it in one collection (sp_Blitz check 270 reads 4 hours of the 2025 memory health history, priority 1).
--
-- Rows:
-- * low_memory_notifications - RESOURCE_MEMPHYSICAL_LOW / RESOURCE_MEMVIRTUAL_LOW records inside the
--   window: any is WARNING (a past event; the flags graded CRITICAL now are SYSTEM_CPU_MEMORY's). The
--   message splits them by who raised it - the OS (IndicatorsSystem, external pressure) or the engine
--   (IndicatorsProcess, internal) - and says how far back the ring buffer reaches, because it is
--   bounded: a window older than the oldest record kept was not seen, and the row says so.
-- * total_vs_target - Memory Manager's Total Server Memory against Target Server Memory. Microsoft:
--   Total significantly below Target after the instance warmed up indicates pressure ("Monitor memory
--   usage"); no source gives a number, so this is LOGGING, not paging, below @total_below_target_pct
--   once the instance has run @warmup_hours, and OK before - a cold buffer pool is always below.
--
-- ms_ticks (sys.dm_os_sys_info) exists from SQL Server 2008; a record's [timestamp] is on that clock.
-- sys.dm_os_memory_health_history (2025) is not read: the ring buffer answers on every version.
SET NOCOUNT ON;
DECLARE @lookback_hours int = 4;
DECLARE @warmup_hours int = 24;
DECLARE @total_below_target_pct int = 80;

DECLARE @now datetime = GETDATE();
DECLARE @offset_minutes int = DATEDIFF(minute, GETDATE(), GETUTCDATE());
DECLARE @ms_ticks bigint, @start datetime;
SELECT @ms_ticks = ms_ticks, @start = sqlserver_start_time FROM sys.dm_os_sys_info;

DECLARE @records TABLE (at_ datetime, notification varchar(64), process_ind int, system_ind int);
INSERT INTO @records (at_, notification, process_ind, system_ind)
SELECT
    DATEADD(second, -CAST((@ms_ticks - x.ts) / 1000 AS int), @now),
    x.record.value('(./Record/ResourceMonitor/Notification)[1]', 'varchar(64)'),
    x.record.value('(./Record/ResourceMonitor/IndicatorsProcess)[1]', 'int'),
    x.record.value('(./Record/ResourceMonitor/IndicatorsSystem)[1]', 'int')
FROM
(
    SELECT rb.[timestamp] AS ts, CAST(rb.record AS xml) AS record
    FROM sys.dm_os_ring_buffers AS rb
    WHERE rb.ring_buffer_type = N'RING_BUFFER_RESOURCE_MONITOR'
) AS x;

DECLARE @since datetime = DATEADD(hour, -@lookback_hours, @now);
DECLARE @kept int, @oldest datetime, @low int, @low_system int, @low_process int, @last_low datetime;
SELECT @kept = COUNT(*), @oldest = MIN(at_) FROM @records;
SELECT @low = COUNT(*),
       @low_system = SUM(CASE WHEN ISNULL(system_ind, 0) > 0 THEN 1 ELSE 0 END),
       @low_process = SUM(CASE WHEN ISNULL(process_ind, 0) > 0 THEN 1 ELSE 0 END),
       @last_low = MAX(at_)
FROM @records
WHERE at_ >= @since
  AND notification IN ('RESOURCE_MEMPHYSICAL_LOW', 'RESOURCE_MEMVIRTUAL_LOW');

DECLARE @total_kb bigint, @target_kb bigint;
SELECT @total_kb = MAX(CASE WHEN counter_name LIKE 'Total Server Memory%' THEN cntr_value END),
       @target_kb = MAX(CASE WHEN counter_name LIKE 'Target Server Memory%' THEN cntr_value END)
FROM sys.dm_os_performance_counters
WHERE object_name LIKE '%Memory Manager%';

DECLARE @uptime_hours int = DATEDIFF(hour, @start, @now);
DECLARE @total_pct decimal(10,2);
SET @total_pct = CAST(@total_kb * 100.0 / NULLIF(@target_kb, 0) AS decimal(10,2));

SELECT
    CAST('low_memory_notifications' AS varchar(256)) AS metric_item,
    CAST(ISNULL(@low, 0) AS varchar(32)) AS metric_value,
    CAST('events' AS varchar(32)) AS metric_unit,
    CAST(CASE WHEN ISNULL(@low, 0) > 0 THEN 'WARNING' ELSE 'OK' END AS varchar(16)) AS status,
    CAST('low_memory_notifications=' + CAST(ISNULL(@low, 0) AS varchar(10))
        + ', raised_by_os=' + CAST(ISNULL(@low_system, 0) AS varchar(10))
        + ', raised_by_engine=' + CAST(ISNULL(@low_process, 0) AS varchar(10))
        + ', last_utc=' + ISNULL(CONVERT(varchar(19), DATEADD(minute, @offset_minutes, @last_low), 120), 'none')
        + ', lookback_hours=' + CAST(@lookback_hours AS varchar(10))
        + ', ring_buffer_records=' + CAST(ISNULL(@kept, 0) AS varchar(10))
        + ', ring_buffer_oldest_utc=' + ISNULL(CONVERT(varchar(19), DATEADD(minute, @offset_minutes, @oldest), 120), 'none')
        + CASE WHEN @oldest > @since
               THEN ', window_seen=partly - the ring buffer keeps nothing older than its oldest record'
               ELSE '' END
        AS varchar(1000)) AS message

UNION ALL

SELECT
    CAST('total_vs_target' AS varchar(256)),
    CAST(ISNULL(CAST(@total_pct AS varchar(32)), '-1') AS varchar(32)),
    CAST('pct' AS varchar(32)),
    CAST(CASE
        WHEN @total_pct IS NULL THEN 'OK'
        WHEN @uptime_hours < @warmup_hours THEN 'OK'
        WHEN @total_pct < @total_below_target_pct THEN 'LOGGING'
        ELSE 'OK'
    END AS varchar(16)),
    CAST('total_server_memory_mb=' + ISNULL(CAST(@total_kb / 1024 AS varchar(20)), 'N/A')
        + ', target_server_memory_mb=' + ISNULL(CAST(@target_kb / 1024 AS varchar(20)), 'N/A')
        + ', total_of_target_pct=' + ISNULL(CAST(@total_pct AS varchar(32)), 'N/A')
        + ', uptime_hours=' + ISNULL(CAST(@uptime_hours AS varchar(10)), 'N/A')
        + ', warmed_up=' + CASE WHEN @uptime_hours >= @warmup_hours THEN 'yes' ELSE 'no' END
        + ', logging_below_pct=' + CAST(@total_below_target_pct AS varchar(10))
        + CASE WHEN @total_pct IS NULL THEN ', reason=Memory Manager counters not read' ELSE '' END
        AS varchar(1000));
