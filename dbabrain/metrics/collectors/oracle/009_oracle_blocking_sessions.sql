-- LOCK_BLOCKING_SESSIONS (Oracle 10g - 11g): sessions waiting on another session.
--
-- 12c and later read 009_oracle_blocking_sessions_12c.sql (wait_time_micro, the head of the chain).
-- 10g has neither, so this file keeps seconds_in_wait - deprecated from 11g in favour of
-- wait_time_micro (19c Reference, V$SESSION), and the only wait figure 10g has.
--
-- Until 2.1.0 any blocked session was WARNING at once. blocking_session is filled for every wait
-- that has a holder - a lock, but also 'log file switch' or 'buffer busy waits' (Tanel Poder,
-- session wait chains) - so a one-second wait raised WARNING and INSTANCE_CONNECTIONS reported the
-- same episode a second time. Now a blocked session is a finding only once it has waited
-- min_wait_seconds; a shorter wait is LOGGING, so it is still seen and pages nobody. CRITICAL at
-- critical_wait_seconds. Both are sql_settings of this variant.
--
-- max_wait_seconds is in the message under the name the inventory page reads for every engine.
WITH params AS (
    SELECT
        60 AS min_wait_seconds,
        300 AS critical_wait_seconds
    FROM dual
)
SELECT
    CAST(TO_CHAR(s.sid) || ',' || TO_CHAR(s.serial#) AS varchar2(256)) AS metric_item,
    TO_CHAR(s.seconds_in_wait) AS metric_value,
    CAST('seconds' AS varchar2(32)) AS metric_unit,
    CASE
        WHEN s.seconds_in_wait >= p.critical_wait_seconds THEN 'CRITICAL'
        WHEN s.seconds_in_wait >= p.min_wait_seconds THEN 'WARNING'
        ELSE 'LOGGING'
    END AS status,
    'blocked session sid=' || TO_CHAR(s.sid) ||
        ', blocking_session=' || TO_CHAR(s.blocking_session) ||
        ', event=' || s.event ||
        ', wait_class=' || s.wait_class ||
        ', username=' || NVL(s.username, 'n/a') ||
        ', seconds_in_wait=' || TO_CHAR(s.seconds_in_wait) ||
        ', max_wait_seconds=' || TO_CHAR(s.seconds_in_wait) ||
        ', min_wait_seconds=' || TO_CHAR(p.min_wait_seconds) ||
        ', critical_wait_seconds=' || TO_CHAR(p.critical_wait_seconds) AS message
FROM v$session s
CROSS JOIN params p
WHERE s.blocking_session IS NOT NULL
ORDER BY s.seconds_in_wait DESC;
