-- ORACLE_DATABASE_LOAD (Oracle 10g+): Average Active Sessions against the CPUs the instance may use.
-- Gap 5 of audits/20261211_audit_metrics_oracle_gap.md (2.1.0).
--
-- Average Active Sessions is DB time over elapsed time: how many sessions were, on average, working
-- or waiting in the database at once - the single best measure of how busy, and how slow, the
-- database is (Beresniewicz, Oracle). Above the CPU count sessions queue for CPU or wait on
-- something else; the message says which share was CPU and which waits. PERFORMANCE_WORKLOAD_COUNTERS
-- keeps the raw counters ungraded; nothing graded the load.
--
-- Read from Oracle's own 60-second figures, kept by the instance for the last hour: v$sysmetric_history
-- group 2, averaged over the last window_minutes (15) so one busy minute does not decide it - the
-- busiest minute is in the message. Not ASH: v$active_session_history is the Diagnostics Pack's
-- (19c licensing guide); v$sysmetric and v$sysmetric_history are not in its list.
--   WARNING  at warning_cpu_multiple x cpu_count (1: sessions start to queue)
--   CRITICAL at critical_cpu_multiple x cpu_count (2: twice as much work as CPUs, the practitioner line)
-- cpu_count is the instance's parameter (what it may use; under an instance cage, less than the host).
--
-- Inside a PDB the history answers no rows: the figure is the instance's, read from the CDB root or
-- a non-CDB - one LOGGING row says so (not there is not a failure).
WITH params AS (
    SELECT
        15 AS window_minutes,
        1 AS warning_cpu_multiple,
        2 AS critical_cpu_multiple
    FROM dual
),
h AS (
    SELECT
        AVG(m.value) AS aas_avg,
        MAX(m.value) AS aas_peak,
        COUNT(*) AS minutes,
        MAX(m.end_time) AS last_end
    FROM v$sysmetric_history m
    CROSS JOIN params p
    WHERE m.metric_name = 'Average Active Sessions'
      AND m.group_id = 2
      AND m.end_time > SYSDATE - p.window_minutes / 1440
),
c AS (
    SELECT MAX(TO_NUMBER(value)) AS cpus FROM v$parameter WHERE name = 'cpu_count'
)
SELECT
    CAST('average_active_sessions' AS varchar2(256)) AS metric_item,
    TO_CHAR(ROUND(h.aas_avg, 2)) AS metric_value,
    CAST('sessions' AS varchar2(32)) AS metric_unit,
    CASE
        WHEN h.aas_avg >= p.critical_cpu_multiple * c.cpus THEN 'CRITICAL'
        WHEN h.aas_avg >= p.warning_cpu_multiple * c.cpus THEN 'WARNING'
        ELSE 'OK'
    END AS status,
    'aas_avg=' || TO_CHAR(ROUND(h.aas_avg, 2))
        || ', aas_peak_minute=' || TO_CHAR(ROUND(h.aas_peak, 2))
        || ', window_minutes=' || TO_CHAR(h.minutes)
        || ', cpu_count=' || NVL(TO_CHAR(c.cpus), 'n/a')
        || ', aas_per_cpu=' || NVL(TO_CHAR(ROUND(h.aas_avg / NULLIF(c.cpus, 0), 2)), 'n/a')
        || ', db_cpu_time_ratio_pct=' || NVL((SELECT TO_CHAR(ROUND(value, 1)) FROM v$sysmetric
                                              WHERE metric_name = 'Database CPU Time Ratio' AND group_id = 2), 'n/a')
        || ', db_wait_time_ratio_pct=' || NVL((SELECT TO_CHAR(ROUND(value, 1)) FROM v$sysmetric
                                               WHERE metric_name = 'Database Wait Time Ratio' AND group_id = 2), 'n/a')
        || ', host_cpu_pct=' || NVL((SELECT TO_CHAR(ROUND(value, 1)) FROM v$sysmetric
                                     WHERE metric_name = 'Host CPU Utilization (%)' AND group_id = 2), 'n/a')
        || ', interval_end=' || TO_CHAR(h.last_end, 'YYYY-MM-DD HH24:MI:SS')
        || ', warning_at=' || TO_CHAR(p.warning_cpu_multiple * c.cpus)
        || ', critical_at=' || TO_CHAR(p.critical_cpu_multiple * c.cpus) AS message
FROM h
CROSS JOIN params p
CROSS JOIN c
WHERE h.minutes > 0
UNION ALL
SELECT
    CAST('average_active_sessions' AS varchar2(256)),
    CAST(NULL AS varchar2(64)),
    CAST('sessions' AS varchar2(32)),
    'LOGGING',
    'not readable in this container (con_id=' || SYS_CONTEXT('USERENV', 'CON_ID')
        || '): v$sysmetric_history holds no Average Active Sessions minute here - an instance-wide figure, '
        || 'measured on a target connected to the CDB root or a non-CDB'
FROM h
WHERE h.minutes = 0
