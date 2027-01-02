-- SQL_AGENT_JOB_RUNTIME:
-- Running jobs + next scheduled run.
-- Always returns at least one row.
-- Logging only, status always OK.

--
-- What runs now is read from sysjobactivity and syssessions, which SQLAgentReaderRole does not open: over the second of them the whole metric was
-- refused on two servers, at every read (2.11). Such a login asks sp_help_jobactivity, which that role runs. What neither answers is a row, unit
-- 'unreadable', and the next runs are listed all the same.
--
-- When a job runs next is asked there too: sysjobschedules is brought up to date every 20 minutes, and of a job that runs every 10 it said a moment that
-- had passed (2.11). It is read for a job the activity says nothing of. One row a job, its nearest run.
SET NOCOUNT ON;

IF OBJECT_ID('tempdb..#running') IS NOT NULL DROP TABLE #running;
IF OBJECT_ID('tempdb..#asked') IS NOT NULL DROP TABLE #asked;
IF OBJECT_ID('tempdb..#next') IS NOT NULL DROP TABLE #next;
CREATE TABLE #running (job_name sysname COLLATE DATABASE_DEFAULT, started datetime);
CREATE TABLE #next (job_id uniqueidentifier PRIMARY KEY, next_run datetime);
DECLARE @why nvarchar(400) = NULL;
BEGIN TRY
  IF HAS_PERMS_BY_NAME(N'msdb.dbo.syssessions', N'OBJECT', N'SELECT') = 1 AND HAS_PERMS_BY_NAME(N'msdb.dbo.sysjobactivity', N'OBJECT', N'SELECT') = 1
  BEGIN
    INSERT INTO #running (job_name, started)
    SELECT j.name, ja.start_execution_date
    FROM msdb.dbo.sysjobactivity AS ja
    INNER JOIN msdb.dbo.sysjobs AS j
      ON j.job_id = ja.job_id
    WHERE ja.start_execution_date IS NOT NULL
      AND ja.stop_execution_date IS NULL
      AND ja.session_id = (SELECT MAX(sa.session_id) FROM msdb.dbo.syssessions AS sa);
    INSERT INTO #next (job_id, next_run)
    SELECT ja.job_id, MIN(ja.next_scheduled_run_date)
    FROM msdb.dbo.sysjobactivity AS ja
    WHERE ja.next_scheduled_run_date >= GETDATE() AND ja.session_id = (SELECT MAX(sa.session_id) FROM msdb.dbo.syssessions AS sa)
    GROUP BY ja.job_id;
  END
  ELSE
  BEGIN
    CREATE TABLE #asked (session_id int NULL, job_id uniqueidentifier NULL, job_name sysname NULL, run_requested_date datetime NULL,
                         run_requested_source sysname NULL, queued_date datetime NULL, start_execution_date datetime NULL, last_executed_step_id int NULL,
                         last_executed_step_date datetime NULL, stop_execution_date datetime NULL, next_scheduled_run_date datetime NULL,
                         job_history_id int NULL, message nvarchar(4000) NULL, run_status int NULL, operator_id_emailed int NULL,
                         operator_id_netsent int NULL, operator_id_paged int NULL);
    INSERT INTO #asked EXEC msdb.dbo.sp_help_jobactivity;
    INSERT INTO #running (job_name, started)
    SELECT job_name, start_execution_date FROM #asked WHERE start_execution_date IS NOT NULL AND stop_execution_date IS NULL;
    INSERT INTO #next (job_id, next_run)
    SELECT job_id, MIN(next_scheduled_run_date) FROM #asked WHERE next_scheduled_run_date >= GETDATE() GROUP BY job_id;
  END;
END TRY
BEGIN CATCH
  SET @why = N'error ' + CAST(ERROR_NUMBER() AS nvarchar(12)) + N': ' + LEFT(ERROR_MESSAGE(), 300);
END CATCH;

;WITH metric_data AS
(
  SELECT
    r.job_name AS metric_item,
    CAST(
      'RUNNING '
      + CAST(DATEDIFF(SECOND, r.started, GETDATE()) AS varchar(16))
      + 's'
      AS varchar(64)
    ) AS metric_value,
    CAST('seconds' AS varchar(32)) AS metric_unit,
    CAST('OK' AS varchar(16)) AS status,
    CAST(
      'Currently executing; elapsed seconds since start'
      AS varchar(400)
    ) AS message
  FROM #running AS r

  UNION ALL

  SELECT 'running jobs', 'not read', 'unreadable', 'LOGGING', CAST('which jobs run now is not read: ' + @why AS varchar(400))
  WHERE @why IS NOT NULL

  UNION ALL

  SELECT
    n.job_name AS metric_item,
    CAST('NEXT ' + CONVERT(varchar(19), MIN(n.next_run), 120) AS varchar(64)) AS metric_value,
    CAST(NULL AS varchar(32)) AS metric_unit,
    CAST('OK' AS varchar(16)) AS status,
    CAST(
      'Next scheduled run for an enabled job'
      AS varchar(400)
    ) AS message
  FROM
  (
    SELECT j.name COLLATE DATABASE_DEFAULT AS job_name, a.next_run
    FROM msdb.dbo.sysjobs AS j
    INNER JOIN #next AS a
      ON a.job_id = j.job_id
    WHERE j.enabled = 1

    UNION ALL

    SELECT
      j.name COLLATE DATABASE_DEFAULT,
      DATEADD(
        SECOND,
        (sjs.next_run_time / 10000) * 3600
          + ((sjs.next_run_time / 100) % 100) * 60
          + (sjs.next_run_time % 100),
        CONVERT(datetime, CAST(sjs.next_run_date AS varchar(8)), 112)
      )
    FROM msdb.dbo.sysjobs AS j
    INNER JOIN msdb.dbo.sysjobschedules AS sjs
      ON sjs.job_id = j.job_id
    WHERE j.enabled = 1
      AND sjs.next_run_date > 0
      AND NOT EXISTS (SELECT 1 FROM #next AS a WHERE a.job_id = j.job_id)
  ) AS n
  GROUP BY n.job_name
)
SELECT
  metric_item,
  metric_value,
  metric_unit,
  status,
  message
FROM metric_data

UNION ALL

SELECT
  CAST('SQL Agent Jobs' AS nvarchar(128)) COLLATE DATABASE_DEFAULT AS metric_item,
  CAST('NO RUNNING OR SCHEDULED JOBS' AS varchar(64)) AS metric_value,
  CAST(NULL AS varchar(32)) AS metric_unit,
  CAST('OK' AS varchar(16)) AS status,
  CAST(
    'No currently running jobs and no enabled jobs with a next scheduled run'
    AS varchar(128)
  ) AS message
WHERE NOT EXISTS
(
  SELECT 1
  FROM metric_data
);

IF OBJECT_ID('tempdb..#running') IS NOT NULL DROP TABLE #running;
IF OBJECT_ID('tempdb..#asked') IS NOT NULL DROP TABLE #asked;
IF OBJECT_ID('tempdb..#next') IS NOT NULL DROP TABLE #next;
