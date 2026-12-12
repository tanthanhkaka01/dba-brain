-- PERFORMANCE_WORKER_THREADS (SQL Server, every version): the worker threads in use against the
-- instance's ceiling, and the runnable queue - read before THREADPOOL starts.
--
-- The 2026-12-11 SQL Server audit, gap 2: PERFORMANCE_WAIT_STATS grades THREADPOOL waits and the
-- schedulers' work queue, which is the failure itself - a login that waits for a worker, or is
-- refused. Nothing read how close the instance was to it. Azure SQL's recommended alert is workers
-- above 60 % of the limit, as the minimum over 5 minutes (Microsoft Learn, "Monitoring Azure SQL
-- Database with metrics and alerts"); Datadog collects the same counters from sys.dm_os_schedulers.
--
-- What is read: SUM(current_workers_count) over the VISIBLE ONLINE schedulers against
-- sys.dm_os_sys_info.max_workers_count (the 'max worker threads' in force), twice, 5 seconds apart
-- inside this one run, and the LOWER of the two reads is graded - a burst that releases its workers
-- within the sample is not saturation, a level held at both ends is. A collector keeps nothing between
-- runs, so the two reads are the whole of the "minimum over time" it can state.
--
-- runnable_queue is recorded, not graded: tasks waiting for a CPU per scheduler. No published source
-- gives a number for it (Paul Randal declines a universal threshold for scheduler waits), and the
-- signal-wait share PERFORMANCE_WAIT_STATS grades is the same pressure measured over an interval.
--
-- Every column read exists from SQL Server 2005: one file for every version the estate runs.
SET NOCOUNT ON;
DECLARE @workers_warning_pct int = 60;
DECLARE @workers_critical_pct int = 90;
DECLARE @sample_delay char(8) = '00:00:05';

DECLARE @max_workers int, @cpu_count int;
SELECT @max_workers = max_workers_count, @cpu_count = cpu_count FROM sys.dm_os_sys_info;

DECLARE @workers_1 int, @active_1 int, @runnable_1 int, @queue_1 int, @schedulers int;
SELECT @workers_1 = SUM(current_workers_count),
       @active_1 = SUM(active_workers_count),
       @runnable_1 = SUM(runnable_tasks_count),
       @queue_1 = SUM(CAST(work_queue_count AS int)),
       @schedulers = COUNT(*)
FROM sys.dm_os_schedulers
WHERE status = 'VISIBLE ONLINE';

WAITFOR DELAY @sample_delay;

DECLARE @workers_2 int, @active_2 int, @runnable_2 int, @queue_2 int;
SELECT @workers_2 = SUM(current_workers_count),
       @active_2 = SUM(active_workers_count),
       @runnable_2 = SUM(runnable_tasks_count),
       @queue_2 = SUM(CAST(work_queue_count AS int))
FROM sys.dm_os_schedulers
WHERE status = 'VISIBLE ONLINE';

DECLARE @workers_low int, @used_pct decimal(10,2);
SET @workers_low = CASE WHEN @workers_2 < @workers_1 THEN @workers_2 ELSE @workers_1 END;
SET @used_pct = CAST(@workers_low * 100.0 / NULLIF(@max_workers, 0) AS decimal(10,2));

SELECT
    CAST('worker_threads' AS varchar(256)) AS metric_item,
    CAST(ISNULL(CAST(@used_pct AS varchar(32)), '-1') AS varchar(32)) AS metric_value,
    CAST('pct' AS varchar(32)) AS metric_unit,
    CAST(CASE
        WHEN @used_pct IS NULL THEN 'OK'
        WHEN @used_pct >= @workers_critical_pct THEN 'CRITICAL'
        WHEN @used_pct >= @workers_warning_pct THEN 'WARNING'
        ELSE 'OK'
    END AS varchar(16)) AS status,
    CAST('workers_used_pct=' + ISNULL(CAST(@used_pct AS varchar(32)), 'N/A')
        + ', current_workers_first=' + ISNULL(CAST(@workers_1 AS varchar(20)), 'N/A')
        + ', current_workers_second=' + ISNULL(CAST(@workers_2 AS varchar(20)), 'N/A')
        + ', active_workers_second=' + ISNULL(CAST(@active_2 AS varchar(20)), 'N/A')
        + ', max_workers=' + ISNULL(CAST(@max_workers AS varchar(20)), 'N/A')
        + ', graded_on=the lower of two reads ' + @sample_delay + ' apart'
        + ', warning_pct=' + CAST(@workers_warning_pct AS varchar(10))
        + ', critical_pct=' + CAST(@workers_critical_pct AS varchar(10))
        + ', schedulers=' + ISNULL(CAST(@schedulers AS varchar(20)), 'N/A')
        + ', cpu_count=' + ISNULL(CAST(@cpu_count AS varchar(20)), 'N/A')
        + CASE WHEN @used_pct IS NULL THEN ', reason=max_workers_count not read' ELSE '' END
        AS varchar(1000)) AS message

UNION ALL

SELECT
    CAST('runnable_queue' AS varchar(256)),
    CAST(ISNULL(CAST(CAST(@runnable_2 * 1.0 / NULLIF(@schedulers, 0) AS decimal(10,2)) AS varchar(32)), '-1') AS varchar(32)),
    CAST('tasks_per_scheduler' AS varchar(32)),
    CAST('OK' AS varchar(16)),
    CAST('runnable_tasks_first=' + ISNULL(CAST(@runnable_1 AS varchar(20)), 'N/A')
        + ', runnable_tasks_second=' + ISNULL(CAST(@runnable_2 AS varchar(20)), 'N/A')
        + ', work_queue_first=' + ISNULL(CAST(@queue_1 AS varchar(20)), 'N/A')
        + ', work_queue_second=' + ISNULL(CAST(@queue_2 AS varchar(20)), 'N/A')
        + ', schedulers=' + ISNULL(CAST(@schedulers AS varchar(20)), 'N/A')
        + ', graded=no - no published threshold; PERFORMANCE_WAIT_STATS grades the work queue and signal waits'
        AS varchar(1000));
