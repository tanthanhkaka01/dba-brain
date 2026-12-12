-- LOCK_BLOCKING_SESSIONS (Oracle 12c+): sessions waiting on another session, with the head of the
-- chain.
--
-- 2.1.0 (audits/20261211_audit_metrics_oracle_gap.md, section 4):
--   * the wait is wait_time_micro of a session in state WAITING - its current wait. seconds_in_wait
--     is deprecated from 11g (19c Reference, V$SESSION);
--   * final_blocking_session names the session at the head of the chain (11.2+), which is the one to
--     act on: blocking_session is only the next link;
--   * a blocked session is a finding only once it has waited min_wait_seconds. blocking_session is
--     filled for every wait with a holder - a lock, but also 'log file switch' or 'buffer busy waits'
--     (Tanel Poder, session wait chains) - and a one-second wait was WARNING. A shorter wait is
--     LOGGING: seen, and paging nobody. CRITICAL at critical_wait_seconds. Both are sql_settings.
--
-- max_wait_seconds is in the message under the name the inventory page reads for every engine.
-- v$session is this instance's (on RAC, blocking_instance / final_blocking_instance say where the
-- holder is). In a PDB it shows that container's sessions.
WITH params AS (
    SELECT
        60 AS min_wait_seconds,
        300 AS critical_wait_seconds
    FROM dual
),
w AS (
    SELECT
        s.sid, s.serial#, s.blocking_session, s.blocking_instance,
        s.final_blocking_session, s.final_blocking_instance,
        s.event, s.wait_class, s.username, s.sql_id,
        ROUND(s.wait_time_micro / 1000000) AS wait_seconds
    FROM v$session s
    WHERE s.blocking_session IS NOT NULL
      AND s.state = 'WAITING'
)
SELECT
    CAST(TO_CHAR(w.sid) || ',' || TO_CHAR(w.serial#) AS varchar2(256)) AS metric_item,
    TO_CHAR(w.wait_seconds) AS metric_value,
    CAST('seconds' AS varchar2(32)) AS metric_unit,
    CASE
        WHEN w.wait_seconds >= p.critical_wait_seconds THEN 'CRITICAL'
        WHEN w.wait_seconds >= p.min_wait_seconds THEN 'WARNING'
        ELSE 'LOGGING'
    END AS status,
    'blocked session sid=' || TO_CHAR(w.sid) ||
        ', blocking_session=' || TO_CHAR(w.blocking_session) ||
        ', blocking_instance=' || NVL(TO_CHAR(w.blocking_instance), 'n/a') ||
        ', final_blocking_session=' || NVL(TO_CHAR(w.final_blocking_session), 'n/a') ||
        ', final_blocking_instance=' || NVL(TO_CHAR(w.final_blocking_instance), 'n/a') ||
        ', event=' || w.event ||
        ', wait_class=' || w.wait_class ||
        ', username=' || NVL(w.username, 'n/a') ||
        ', sql_id=' || NVL(w.sql_id, 'n/a') ||
        ', wait_seconds=' || TO_CHAR(w.wait_seconds) ||
        ', max_wait_seconds=' || TO_CHAR(w.wait_seconds) ||
        ', min_wait_seconds=' || TO_CHAR(p.min_wait_seconds) ||
        ', critical_wait_seconds=' || TO_CHAR(p.critical_wait_seconds) AS message
FROM w
CROSS JOIN params p
ORDER BY w.wait_seconds DESC;
