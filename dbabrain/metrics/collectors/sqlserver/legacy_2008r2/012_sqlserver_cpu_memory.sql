-- The 2008 R2 variant of 012: the same CPU window and the same memory grading as the current file
-- (its header says why: the average of the scheduler monitor's last @cpu_window_minutes records is
-- graded, and SQL Server's share of the RAM is LOGGING, not a warning). What differs: no Linux
-- branch (SQL Server on Linux begins with 2017), no committed_kb basis, and no scheduler counts in
-- the message - the inventory reads them from the current file's instances.
DECLARE @cpu_window_minutes int = 10;
DECLARE @cpu_warning_pct int = 90;
DECLARE @cpu_critical_pct int = 95;
DECLARE @sql_memory_logging_pct int = 75;

;WITH rb AS
(
  SELECT TOP (@cpu_window_minutes)
    record_id = record.value('(./Record/@id)[1]', 'bigint'),
    SQLProcessUtilization =
      record.value(
        '(./Record/SchedulerMonitorEvent/SystemHealth/ProcessUtilization)[1]',
        'int'
      ),
    SystemIdle =
      record.value(
        '(./Record/SchedulerMonitorEvent/SystemHealth/SystemIdle)[1]',
        'int'
      )
  FROM
  (
    SELECT CAST(record AS xml) AS record
    FROM sys.dm_os_ring_buffers
    WHERE ring_buffer_type = 'RING_BUFFER_SCHEDULER_MONITOR'
      AND record LIKE '%<SystemHealth>%'
  ) AS src
  ORDER BY
    record.value('(./Record/@id)[1]', 'bigint') DESC
),
rbv AS
(
  SELECT
    rb.record_id,
    rb.SQLProcessUtilization,
    rb.SystemIdle,
    is_newest = CASE WHEN rb.record_id = MAX(rb.record_id) OVER () THEN 1 ELSE 0 END,
    is_valid =
      CASE
        WHEN rb.SystemIdle IS NULL THEN 0
        WHEN rb.SQLProcessUtilization IS NULL THEN 0
        WHEN rb.SystemIdle = 0
          AND rb.SQLProcessUtilization = 0 THEN 0
        WHEN rb.SystemIdle < 0 OR rb.SystemIdle > 100 THEN 0
        WHEN rb.SQLProcessUtilization < 0
          OR rb.SQLProcessUtilization > 100 THEN 0
        ELSE 1
      END,
    sql_valid = CASE WHEN rb.SQLProcessUtilization BETWEEN 0 AND 100 THEN 1 ELSE 0 END
  FROM rb
),
cpu AS
(
  SELECT
    -- The newest minute, kept for the message.
    SQLProcessUtilization = (SELECT TOP (1) v.SQLProcessUtilization FROM rbv AS v WHERE v.is_newest = 1),
    SystemIdle = (SELECT TOP (1) v.SystemIdle FROM rbv AS v WHERE v.is_newest = 1),
    -- The window the row is graded on.
    cpu_samples = (SELECT COUNT(*) FROM rbv AS v WHERE v.is_valid = 1),
    system_cpu_avg = (SELECT CAST(AVG(100.0 - v.SystemIdle) AS decimal(10,2)) FROM rbv AS v WHERE v.is_valid = 1),
    system_cpu_min = (SELECT MIN(100 - v.SystemIdle) FROM rbv AS v WHERE v.is_valid = 1),
    system_cpu_max = (SELECT MAX(100 - v.SystemIdle) FROM rbv AS v WHERE v.is_valid = 1),
    sql_samples = (SELECT COUNT(*) FROM rbv AS v WHERE v.sql_valid = 1),
    sql_cpu_avg = (SELECT CAST(AVG(1.0 * v.SQLProcessUtilization) AS decimal(10,2)) FROM rbv AS v WHERE v.sql_valid = 1),
    sql_cpu_min = (SELECT MIN(v.SQLProcessUtilization) FROM rbv AS v WHERE v.sql_valid = 1),
    sql_cpu_max = (SELECT MAX(v.SQLProcessUtilization) FROM rbv AS v WHERE v.sql_valid = 1),
    IsCpuDataValid = CASE WHEN EXISTS (SELECT 1 FROM rbv AS v WHERE v.is_valid = 1) THEN 1 ELSE 0 END
  FROM (VALUES (1)) AS base(dummy)
),
mem AS
(
  SELECT
    sql_memory_mb =
      pm.physical_memory_in_use_kb / 1024.0,
    total_memory_mb =
      sm.total_physical_memory_kb / 1024.0,
    available_memory_mb =
      sm.available_physical_memory_kb / 1024.0,
    sql_memory_pct =
      pm.physical_memory_in_use_kb * 100.0
      / NULLIF(sm.total_physical_memory_kb, 0),
    system_memory_used_pct =
      (
        sm.total_physical_memory_kb
        - sm.available_physical_memory_kb
      ) * 100.0
      / NULLIF(sm.total_physical_memory_kb, 0),
    sm.system_low_memory_signal_state,
    pm.process_physical_memory_low
  FROM sys.dm_os_process_memory AS pm
  CROSS JOIN sys.dm_os_sys_memory AS sm
)
SELECT
  CAST('cpu' AS varchar(256)) AS metric_item,

  CAST(
    CASE
      WHEN cpu.IsCpuDataValid = 0 THEN -1
      ELSE cpu.system_cpu_avg
    END
    AS varchar(32)
  ) AS metric_value,

  CAST('pct' AS varchar(32)) AS metric_unit,

  CAST(
    CASE
      WHEN cpu.IsCpuDataValid = 0 THEN 'OK'
      WHEN cpu.system_cpu_avg >= @cpu_critical_pct THEN 'CRITICAL'
      WHEN cpu.system_cpu_avg >= @cpu_warning_pct THEN 'WARNING'
      ELSE 'OK'
    END
    AS varchar(32)
  ) AS status,

  CAST(
    CASE
      WHEN cpu.IsCpuDataValid = 0 THEN
        'system_cpu_used_pct=N/A'
        + ', sql_process_cpu_pct='
        + COALESCE(
            CAST(
              CAST(cpu.SQLProcessUtilization AS decimal(10,2))
              AS varchar(32)
            ),
            'N/A'
          )
        + ', system_idle_pct='
        + COALESCE(
            CAST(
              CAST(cpu.SystemIdle AS decimal(10,2))
              AS varchar(32)
            ),
            'N/A'
          )
        + ', reason=cpu_data_not_available_or_invalid_in_container'
      ELSE
        'system_cpu_used_pct='
        + COALESCE(CAST(CAST(100 - cpu.SystemIdle AS decimal(10,2)) AS varchar(32)), 'N/A')
        + ', sql_process_cpu_pct='
        + COALESCE(CAST(CAST(cpu.SQLProcessUtilization AS decimal(10,2)) AS varchar(32)), 'N/A')
        + ', system_idle_pct='
        + COALESCE(CAST(CAST(cpu.SystemIdle AS decimal(10,2)) AS varchar(32)), 'N/A')
    END
    + ', system_cpu_avg_pct=' + COALESCE(CAST(cpu.system_cpu_avg AS varchar(32)), 'N/A')
    + ', system_cpu_min_pct=' + COALESCE(CAST(cpu.system_cpu_min AS varchar(32)), 'N/A')
    + ', system_cpu_max_pct=' + COALESCE(CAST(cpu.system_cpu_max AS varchar(32)), 'N/A')
    + ', sql_process_cpu_avg_pct=' + COALESCE(CAST(cpu.sql_cpu_avg AS varchar(32)), 'N/A')
    + ', cpu_window_minutes=' + CAST(@cpu_window_minutes AS varchar(10))
    + ', cpu_samples=' + CAST(cpu.cpu_samples AS varchar(10))
    + ', cpu_graded_on=average of the window'
    AS varchar(1024)
  ) AS message
FROM cpu

UNION ALL

SELECT
  CAST('sql_memory' AS varchar(256)) AS metric_item,

  CAST(
    CAST(mem.sql_memory_pct AS decimal(10,2))
    AS varchar(32)
  ) AS metric_value,

  CAST('pct' AS varchar(32)) AS metric_unit,

  CAST(
    CASE
      -- A share above 100 is a reading that cannot be true (two counters read at different moments):
      -- WARNING, said in the message - this file's rule since 2.1.0, the engine's until then.
      WHEN mem.sql_memory_pct > 100 THEN 'WARNING'
      WHEN mem.process_physical_memory_low = 1 THEN 'CRITICAL'
      WHEN mem.sql_memory_pct >= @sql_memory_logging_pct THEN 'LOGGING'
      ELSE 'OK'
    END
    AS varchar(32)
  ) AS status,

  CAST(
    'sql_physical_memory_in_use_mb='
    + CAST(
        CAST(mem.sql_memory_mb AS decimal(19,2))
        AS varchar(32)
      )
    + ', total_physical_memory_mb='
    + CAST(
        CAST(mem.total_memory_mb AS decimal(19,2))
        AS varchar(32)
      )
    + ', sql_memory_pct='
    + CAST(
        CAST(mem.sql_memory_pct AS decimal(10,2))
        AS varchar(32)
      )
    + ', process_physical_memory_low='
    + CAST(mem.process_physical_memory_low AS varchar(10))
    + CASE WHEN mem.sql_memory_pct > 100
        THEN ', data_invalid=METRIC_DATA_INVALID: physical memory percent is '
             + CAST(CAST(mem.sql_memory_pct AS decimal(10,2)) AS varchar(32)) + ' - expected 100 or less'
        ELSE '' END
    AS varchar(1024)
  ) AS message
FROM mem

UNION ALL

SELECT
  CAST('system_memory' AS varchar(256)) AS metric_item,

  CAST(
    CAST(mem.system_memory_used_pct AS decimal(10,2))
    AS varchar(32)
  ) AS metric_value,

  CAST('pct' AS varchar(32)) AS metric_unit,

  CAST(
    CASE
      WHEN mem.system_memory_used_pct > 100 THEN 'WARNING'
      WHEN mem.system_low_memory_signal_state = 1 THEN 'CRITICAL'
      WHEN mem.available_memory_mb < 1024 THEN 'CRITICAL'
      WHEN mem.system_memory_used_pct >= 95 THEN 'CRITICAL'
      WHEN mem.available_memory_mb < 2048 THEN 'WARNING'
      WHEN mem.system_memory_used_pct >= 90 THEN 'WARNING'
      ELSE 'OK'
    END
    AS varchar(32)
  ) AS status,

  CAST(
    'system_memory_used_pct='
    + CAST(
        CAST(mem.system_memory_used_pct AS decimal(10,2))
        AS varchar(32)
      )
    + ', total_physical_memory_mb='
    + CAST(
        CAST(mem.total_memory_mb AS decimal(19,2))
        AS varchar(32)
      )
    + ', available_physical_memory_mb='
    + CAST(
        CAST(mem.available_memory_mb AS decimal(19,2))
        AS varchar(32)
      )
    + ', system_low_memory_signal_state='
    + CAST(mem.system_low_memory_signal_state AS varchar(10))
    + CASE WHEN mem.system_memory_used_pct > 100
        THEN ', data_invalid=METRIC_DATA_INVALID: physical memory percent is '
             + CAST(CAST(mem.system_memory_used_pct AS decimal(10,2)) AS varchar(32)) + ' - expected 100 or less'
        ELSE '' END
    AS varchar(1024)
  ) AS message
FROM mem;
