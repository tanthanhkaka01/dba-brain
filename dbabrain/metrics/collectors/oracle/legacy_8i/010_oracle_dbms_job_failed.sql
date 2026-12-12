-- JOB_FAILED (Oracle 8i and 9i): DBMS_JOB jobs that fail, and jobs Oracle broke after failing.
-- Gap 4 of audits/20261211_audit_metrics_oracle_gap.md (2.1.0).
--
-- Before 10g there is no DBMS_SCHEDULER, so 010_oracle_scheduler_failed_jobs.sql has nothing to read
-- and JOB_FAILED had no variant: a DBMS_JOB failing every run (a nightly load, a refresh) paged
-- nobody, and SQL_AGENT_JOB_INVENTORY only listed its failure count at OK. dba_jobs keeps, per job,
-- the consecutive failures since its last success; after 16 Oracle marks the job broken and stops
-- running it.
--
--   failures > 0                  WARNING - the job is failing (and, broken with failures, Oracle
--                                 stopped it); Enterprise Manager's Failed / Broken Job Count are
--                                 WARNING at > 0
--   broken, no failures           LOGGING - broken by hand (DBMS_JOB.BROKEN), the way a DBMS_JOB is
--                                 switched off: reported, not graded
--   dbms_job                      one OK row when no job fails, so an answer with nothing wrong is
--                                 still an answer
--
-- Jobs of the accounts Oracle maintains are left out, as in the 10g+ file. 8i: no WITH or CASE.
SELECT
    'dbms_job:' || TO_CHAR(j.job) AS metric_item,
    TO_CHAR(NVL(j.failures, 0)) AS metric_value,
    'consecutive_failures' AS metric_unit,
    DECODE(SIGN(NVL(j.failures, 0)), 1, 'WARNING', 'LOGGING') AS status,
    'job=' || TO_CHAR(j.job) ||
        ', broken=' || j.broken ||
        ', consecutive_failures=' || TO_CHAR(NVL(j.failures, 0)) ||
        ', owner=' || j.log_user ||
        ', schema=' || j.schema_user ||
        ', last_run=' || NVL(TO_CHAR(j.last_date, 'YYYY-MM-DD HH24:MI:SS'), 'never') ||
        ', next_run=' || NVL(TO_CHAR(j.next_date, 'YYYY-MM-DD HH24:MI:SS'), 'none') ||
        DECODE(j.broken, 'Y', DECODE(SIGN(NVL(j.failures, 0)), 1,
            ', broken after failing: Oracle no longer runs it', ', broken by hand: switched off'), '') ||
        -- the command last: PL/SQL is full of commas, and a reader parses the keys before it
        ', command=' || SUBSTR(j.what, 1, 200) AS message
FROM dba_jobs j
WHERE (NVL(j.failures, 0) > 0 OR j.broken = 'Y')
  AND j.log_user NOT IN ('SYS', 'SYSTEM', 'DBSNMP', 'CTXSYS', 'WMSYS', 'EXFSYS', 'ORACLE_OCM', 'APPQOSSYS')
UNION ALL
SELECT
    'dbms_job',
    '0',
    'consecutive_failures',
    'OK',
    'No DBMS_JOB job is failing (owners Oracle maintains left out).'
FROM dual
WHERE NOT EXISTS (
    SELECT 1 FROM dba_jobs j
    WHERE NVL(j.failures, 0) > 0
      AND j.log_user NOT IN ('SYS', 'SYSTEM', 'DBSNMP', 'CTXSYS', 'WMSYS', 'EXFSYS', 'ORACLE_OCM', 'APPQOSSYS')
)
