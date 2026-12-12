-- ORACLE_WAIT_CLASS_TOTALS (Oracle 10g+): the instance's wait time per wait class and its DB time, raw.
-- Gap 26 of audits/20261211_audit_metrics_oracle_gap.md (2.1.0).
--
-- Where the database's time goes - User I/O, Concurrency, Commit, Configuration - is Enterprise
-- Manager's "Database Time Spent Waiting (%)" per class: a class's wait time as a share of DB time.
-- Both are totals since the instance started, so one collection answers nothing about now; the store
-- metric ORACLE_WAIT_CLASS_SHARE differences two of these reads and grades the share over the interval.
-- Nothing here is graded (LOGGING, like OS_CPU_COUNTERS): a total since startup is no finding.
--
--   class:<wait class>   v$system_wait_class time_waited (centiseconds) x 10 = ms, every class but Idle;
--                        total_waits in the message. Background sessions' waits are in it too (the
--                        foreground-only column is 11g+), which is why System I/O is not graded.
--   db_time              v$sys_time_model 'DB time' (microseconds) / 1000 = ms: the time foreground
--                        sessions spent in the database, on CPU or waiting.
--   counters_since       the instance's startup time: a restart zeroes both, and the store metric
--                        refuses a pair across one.
--
-- Both views are in memory and not in the Diagnostics Pack (19c licensing guide). Not before 10g: wait
-- classes and the time model are 10g views (the catalog's 8i / 9i variant says so).
SELECT
    CAST('class:' || w.wait_class AS varchar2(256)) AS metric_item,
    TO_CHAR(w.time_waited * 10) AS metric_value,
    CAST('ms' AS varchar2(32)) AS metric_unit,
    'LOGGING' AS status,
    'wait_class=' || w.wait_class
        || ', time_waited_ms=' || TO_CHAR(w.time_waited * 10)
        || ', total_waits=' || TO_CHAR(w.total_waits)
        || ', counters_since=' || TO_CHAR(i.startup_time, 'YYYY-MM-DD HH24:MI:SS')
        || ', note=cumulative_since_startup_subtract_two_collections' AS message
FROM v$system_wait_class w
CROSS JOIN v$instance i
WHERE w.wait_class <> 'Idle'
UNION ALL
SELECT
    CAST('db_time' AS varchar2(256)),
    TO_CHAR(ROUND(t.value / 1000)),
    CAST('ms' AS varchar2(32)),
    'LOGGING',
    'db_time_ms=' || TO_CHAR(ROUND(t.value / 1000))
        || ', counters_since=' || TO_CHAR(i.startup_time, 'YYYY-MM-DD HH24:MI:SS')
        || ', note=cumulative_since_startup_subtract_two_collections'
FROM v$sys_time_model t
CROSS JOIN v$instance i
WHERE t.stat_name = 'DB time'
