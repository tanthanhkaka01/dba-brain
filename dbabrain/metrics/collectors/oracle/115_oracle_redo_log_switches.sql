-- REDO_LOG_SWITCHES (Oracle 9i+) - how often each redo thread switches log, against how big its logs are.
--
-- The sizing rule of Oracle's own documentation and every Oracle DBA checklist: a redo log group
-- should fill in about 15 to 20 minutes. Logs that switch every few minutes are too small for the
-- load: each switch forces a checkpoint, and when the next group is still being checkpointed or
-- archived the session waits ("checkpoint not complete", "log file switch (archiving needed)") -
-- every commit of the database stalls - while the archive destination fills with small files.
-- Nothing else dbabrain reads shows it: LOG_REUSE_WAIT says a group cannot be reused now, not that
-- the groups are too small to keep up.
--
-- One row a redo thread (a RAC database has one an instance): the switches in the last hour, the
-- busiest clock hour of the last 24 (reported, not graded - one nightly load must not keep the
-- metric WARNING all day), the groups and their size. Graded on the last hour only:
--   WARNING  at warn_per_hour (6: a switch every 10 minutes - already faster than the 15 to 20 the
--            rule sizes for; Oracle's published guidance is 3 to 6 an hour at most),
--   CRITICAL at critical_per_hour (12: every 5 minutes, three to four times the rule).
-- 2.1.0 (audits/20261211_audit_metrics_oracle_gap.md, section 4): until then 12 and 30, which
-- flagged only severe undersizing.
-- A thread with no switch in the hour is OK: an idle database does not switch at all.
--
-- All thresholds are declared in the top-level params CTE so every number appears once.

WITH params AS (
    SELECT
        6 AS warn_per_hour,
        12 AS critical_per_hour
    FROM dual
),
threads AS (
    SELECT
        t."THREAD#" AS thread_no,
        (SELECT COUNT(*) FROM v$log_history h
          WHERE h."THREAD#" = t."THREAD#" AND h.first_time >= SYSDATE - 1 / 24) AS last_hour,
        (SELECT MAX(COUNT(*)) FROM v$log_history h
          WHERE h."THREAD#" = t."THREAD#" AND h.first_time >= SYSDATE - 1
          GROUP BY TRUNC(h.first_time, 'HH24')) AS peak_hour,
        (SELECT COUNT(*) FROM v$log l WHERE l."THREAD#" = t."THREAD#") AS log_groups,
        (SELECT ROUND(MIN(l.bytes) / 1048576) FROM v$log l WHERE l."THREAD#" = t."THREAD#") AS min_mb,
        (SELECT ROUND(MAX(l.bytes) / 1048576) FROM v$log l WHERE l."THREAD#" = t."THREAD#") AS max_mb
    FROM v$thread t
    WHERE t.enabled <> 'DISABLED'
)
SELECT
    CAST('thread_' || TO_CHAR(th.thread_no) AS varchar2(256)) AS metric_item,
    CAST(TO_CHAR(th.last_hour) AS varchar2(32)) AS metric_value,
    CAST('per_hour' AS varchar2(32)) AS metric_unit,
    CASE
        WHEN th.last_hour >= p.critical_per_hour THEN 'CRITICAL'
        WHEN th.last_hour >= p.warn_per_hour THEN 'WARNING'
        ELSE 'OK'
    END AS status,
    'switches_last_hour=' || TO_CHAR(th.last_hour)
        || ', minutes_between=' || CASE WHEN th.last_hour > 0 THEN TO_CHAR(ROUND(60 / th.last_hour, 1)) ELSE 'none' END
        || ', peak_hour_24h=' || NVL(TO_CHAR(th.peak_hour), '0')
        || ', groups=' || TO_CHAR(th.log_groups)
        || ', size_mb=' || CASE WHEN th.min_mb = th.max_mb THEN TO_CHAR(th.min_mb)
                                ELSE TO_CHAR(th.min_mb) || '-' || TO_CHAR(th.max_mb) END
        || ', warn_at=' || TO_CHAR(p.warn_per_hour)
        || ', critical_at=' || TO_CHAR(p.critical_per_hour) AS message
FROM threads th
CROSS JOIN params p
ORDER BY th.thread_no;
