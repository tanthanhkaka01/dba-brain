-- SQL_AGENT_JOB_OWNER: an enabled SQL Agent job whose owner can no longer run it.
--
-- Agent runs a job as its owner. When that login is dropped, disabled or denied CONNECT SQL - the
-- person who made the job left, the account was cleaned up - the job fails at its next run with
-- "Unable to determine if the owner of job ... has server access", and the backup or maintenance it
-- did stops. sp_Blitz and every SQL Server checklist ask who owns each job; dbabrain printed the
-- owner (SQL_AGENT_JOB_INVENTORY, logging only) and graded nothing.
--
--   job_owner\<job>   WARNING, an enabled job whose owner_sid matches no login (dropped), a
--                     disabled login, or a login denied CONNECT SQL. The job's last outcome in the
--                     message: it may already be failing, or not have run since.
--   job_owners        one summary row, always: enabled jobs, those with a broken owner, and those
--                     owned by a Windows login of a person (type U) - the next to break when that
--                     account goes. Reported, not graded: whether an AD account is still alive is
--                     not something SQL Server can tell.
-- sa disabled (the usual hardening) is not a broken owner: Agent runs sa's jobs all the same.
-- Seeing other logins takes VIEW ANY DEFINITION (or sysadmin): without it every owner but sa and
-- this login is invisible and would read as dropped, so the grading is skipped and the summary
-- says owners=skipped rather than a list of false findings (login health does the same). The last
-- outcome is read from sysjobhistory: a monitoring login is often refused sysjobservers.
-- Disabled jobs are left out: they do not run. One file, 2008 R2 onward (no CONCAT / IIF).
SET NOCOUNT ON;

DECLARE @can_see bit = CASE WHEN IS_SRVROLEMEMBER('sysadmin') = 1
                              OR HAS_PERMS_BY_NAME(NULL, NULL, 'VIEW ANY DEFINITION') = 1 THEN 1 ELSE 0 END;

DECLARE @jobs TABLE (
    job_name sysname NOT NULL,
    owner_name nvarchar(256) NOT NULL,
    problem nvarchar(64) NULL,
    person bit NOT NULL,
    last_outcome nvarchar(16) NOT NULL
);

INSERT INTO @jobs (job_name, owner_name, problem, person, last_outcome)
SELECT j.name,
       ISNULL(p.name, ISNULL(SUSER_SNAME(j.owner_sid), N'(sid ' + CONVERT(nvarchar(200), j.owner_sid, 1) + N')')),
       CASE
           WHEN p.principal_id IS NULL THEN N'login dropped'
           WHEN p.is_disabled = 1 AND p.sid <> 0x01 THEN N'login disabled'
           WHEN EXISTS (SELECT 1 FROM sys.server_permissions AS sp
                        WHERE sp.grantee_principal_id = p.principal_id
                          AND sp.permission_name = N'CONNECT SQL' AND sp.state = 'D')
               THEN N'login denied CONNECT SQL'
       END,
       CASE WHEN p.type = 'U' THEN 1 ELSE 0 END,
       ISNULL((SELECT TOP 1 CASE h.run_status WHEN 0 THEN N'FAILED' WHEN 1 THEN N'SUCCEEDED'
                                              WHEN 2 THEN N'RETRY' WHEN 3 THEN N'CANCELED'
                                              ELSE N'none' END
               FROM msdb.dbo.sysjobhistory AS h
               WHERE h.job_id = j.job_id AND h.step_id = 0
               ORDER BY h.instance_id DESC), N'none')
FROM msdb.dbo.sysjobs AS j
LEFT JOIN sys.server_principals AS p
    ON p.sid = j.owner_sid AND p.type IN ('S', 'U', 'G', 'C', 'K')
WHERE j.enabled = 1
  AND @can_see = 1;

SELECT N'job_owner\' + job_name AS metric_item,
       owner_name AS metric_value,
       'owner' AS metric_unit,
       'WARNING' AS status,
       N'Enabled job ' + job_name + N' is owned by ' + owner_name + N': ' + problem +
       N' - Agent cannot run it as that owner. last_outcome=' + last_outcome AS message
FROM @jobs
WHERE problem IS NOT NULL
UNION ALL
SELECT N'job_owners',
       CASE WHEN @can_see = 1 THEN CAST(COUNT(problem) AS varchar(10)) ELSE 'skipped' END,
       'jobs',
       CASE WHEN COUNT(problem) > 0 THEN 'WARNING' ELSE 'OK' END,
       CASE WHEN @can_see = 1
            THEN N'enabled_jobs=' + CAST(COUNT(*) AS varchar(10)) +
                 N', broken_owner=' + CAST(COUNT(problem) AS varchar(10)) +
                 N', owned_by_a_person=' + CAST(ISNULL(SUM(CASE WHEN problem IS NULL AND person = 1 THEN 1 ELSE 0 END), 0) AS varchar(10)) +
                 N' (Windows logins: the next to break when the account goes; sa or a service login does not)'
            ELSE N'owners=skipped: this login lacks VIEW ANY DEFINITION, so other logins are invisible and every job owner would read as dropped'
       END
FROM @jobs;
