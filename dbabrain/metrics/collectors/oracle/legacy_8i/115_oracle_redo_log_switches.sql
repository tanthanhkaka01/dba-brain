-- REDO_LOG_SWITCHES (Oracle 8i) - the 9i+ file's rows and limits without a WITH clause (9i).
-- Redo logs that switch every few minutes are too small for the load: each switch checkpoints and
-- the sessions wait on "checkpoint not complete". One row a redo thread, the last hour graded:
-- WARNING at 6 switches (every 10 minutes), CRITICAL at 12 (every 5; 12 and 30 until 2.1.0, as the
-- 9i+ file); the busiest hour of the last
-- 24 reported only. The two numbers are the params view below, one a line, so sql_settings states
-- them (warn_per_hour, critical_per_hour) for this variant as for the 9i+ file.
SELECT
    'thread_' || TO_CHAR(th.thread_no) AS metric_item,
    TO_CHAR(th.last_hour) AS metric_value,
    'per_hour' AS metric_unit,
    DECODE(SIGN(th.last_hour - p.critical_per_hour), -1, DECODE(SIGN(th.last_hour - p.warn_per_hour), -1, 'OK', 'WARNING'), 'CRITICAL') AS status,
    'switches_last_hour=' || TO_CHAR(th.last_hour)
        || ', minutes_between=' || DECODE(th.last_hour, 0, 'none', TO_CHAR(ROUND(60 / th.last_hour, 1)))
        || ', peak_hour_24h=' || NVL(TO_CHAR(th.peak_hour), '0')
        || ', groups=' || TO_CHAR(th.log_groups)
        || ', size_mb=' || DECODE(th.min_mb, th.max_mb, TO_CHAR(th.min_mb), TO_CHAR(th.min_mb) || '-' || TO_CHAR(th.max_mb))
        || ', warn_at=' || TO_CHAR(p.warn_per_hour) || ', critical_at=' || TO_CHAR(p.critical_per_hour) AS message
FROM (
    SELECT
        6 AS warn_per_hour,
        12 AS critical_per_hour
    FROM dual
) p, (
    SELECT
        t.thread# AS thread_no,
        (SELECT COUNT(*) FROM v$log_history h
          WHERE h.thread# = t.thread# AND h.first_time >= SYSDATE - 1 / 24) AS last_hour,
        (SELECT MAX(COUNT(*)) FROM v$log_history h
          WHERE h.thread# = t.thread# AND h.first_time >= SYSDATE - 1
          GROUP BY TRUNC(h.first_time, 'HH24')) AS peak_hour,
        (SELECT COUNT(*) FROM v$log l WHERE l.thread# = t.thread#) AS log_groups,
        (SELECT ROUND(MIN(l.bytes) / 1048576) FROM v$log l WHERE l.thread# = t.thread#) AS min_mb,
        (SELECT ROUND(MAX(l.bytes) / 1048576) FROM v$log l WHERE l.thread# = t.thread#) AS max_mb
    FROM v$thread t
    WHERE t.enabled <> 'DISABLED'
) th
ORDER BY th.thread_no;
