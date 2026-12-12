-- Oracle 9i variant - PERFORMANCE_WAIT_STATS. v$system_event has no wait_class before 10g (the 9i_plus file read it
-- and failed on every 9i target), so idle waits are left out by name, as the 8i file does; 9i already keeps
-- time_waited_micro.
SELECT *
FROM (
    SELECT
        CAST(event AS varchar2(256)) AS metric_item,
        TO_CHAR(ROUND(time_waited_micro / 1000000, 2)) AS metric_value,
        CAST('seconds' AS varchar2(32)) AS metric_unit,
        'OK' AS status,
        'wait_event=' || event ||
            ', total_waits=' || TO_CHAR(total_waits) ||
            ', time_waited_seconds=' || TO_CHAR(ROUND(time_waited_micro / 1000000, 2)) AS message
    FROM v$system_event
    WHERE event NOT LIKE 'SQL*Net%'
      AND event NOT LIKE '%timer%'
      AND event NOT LIKE 'rdbms ipc%'
      AND event NOT LIKE 'pmon%'
      AND event NOT LIKE 'smon%'
      AND event NOT LIKE 'PX Idle%'
      AND event NOT LIKE 'jobq slave wait%'
      AND event NOT LIKE 'wakeup time manager%'
      AND event NOT LIKE 'Queue Monitor%'
      AND event NOT IN ('dispatcher timer', 'virtual circuit status', 'pipe get', 'class slave wait')
    ORDER BY time_waited_micro DESC
)
WHERE ROWNUM <= 20;
