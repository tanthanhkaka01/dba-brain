-- SECURITY_LOGIN_HEALTH (SQL Server): login / account hygiene. Never CRITICAL - these are review signals, not
-- outages - and WARNING for one of them alone, FAILED_LOGIN: somebody has to act on it today. The others are true for
-- months on a correct server (an application pool stays connected, a password is old by decision, a named DBA is a
-- sysadmin): graded, they held every instance of an estate at WARNING every night, and a failed login was one more line
-- of a warning nobody read. They are counted and named, at LOGGING; who holds sysadmin, and each change of it, is
-- SECURITY_PRIVILEGED_ACCESS. Signals, all per principal:
--   * FAILED_LOGIN  : many failed login attempts in the last 24h (SQL error log) - possible
--                     brute-force or a stale/misconfigured application credential.
--   * LONG_SESSION  : a login whose connection has stayed open a very long time (login_time
--                     older than @long_session_hours) - a login that held a session far too
--                     long, or a leaked/stale connection. Threshold set high so normal app
--                     connection pools do not trip it.
--   * PASSWORD_OLD  : a SQL login whose password has not changed in > @password_max_days
--                     (LOGINPROPERTY 'PasswordLastSetTime'). Windows/AD logins have no local
--                     password age and are skipped (property is NULL).
--   * DORMANT       : a login whose last SUCCESSFUL login (from the error log) is older than
--                     @dormant_days. Best-effort: it only fires when "successful login"
--                     auditing is enabled (Server > Security > Login auditing = "Both ...") and
--                     the event is still within the retained error log; otherwise it stays
--                     silent (no false positives). For reliable dormancy tracking use a SQL
--                     Server Audit that persists login events.
--   * SYSADMIN      : an enabled login in the sysadmin role that nobody expects there.
--                     Expected: the login this check runs as - dbabrain's own, expected to be a
--                     sysadmin - and what SQL Server puts there itself: sa (principal_id 1, whatever it
--                     is renamed to), NT SERVICE\*, NT AUTHORITY\SYSTEM (sysadmin by default up to 2008
--                     R2), ##certificate logins##. The same exclusions sp_Blitz's long-standing
--                     "Sysadmins" check makes; a disabled login cannot connect and is left out as it
--                     does. Only a sysadmin sees every member of the role, so the signal runs only when
--                     this login is one, and is skipped otherwise (run it with sysadmin, skip it
--                     without) - the summary says sysadmin=skipped rather than an undercount that reads
--                     as clean.
-- Requires VIEW SERVER STATE (sessions), securityadmin, VIEW ANY ERROR LOG (2022) or EXECUTE on xp_readerrorlog (error log),
-- and VIEW ANY DEFINITION (principals). A missing right drops only that signal (TRY/CATCH), and the summary says
-- "not read" of it, never 0; the metric never fails and never returns CRITICAL.
SET NOCOUNT ON;

DECLARE @failed_threshold  int = 10;   -- >= this many failed logins in 24h => WARNING
DECLARE @long_session_hours int = 72;  -- a login connected longer than this => WARNING
DECLARE @password_max_days int = 180;  -- SQL login password older than this (~6 months) => WARNING
DECLARE @dormant_days      int = 90;   -- no successful login in this many days => WARNING
DECLARE @sysadmin_checked  bit = 0;    -- set when this login could see the whole sysadmin role
DECLARE @unread            nvarchar(200) = N'';  -- the signals whose source this login could not read

IF OBJECT_ID('tempdb..#login') IS NOT NULL DROP TABLE #login;
CREATE TABLE #login (kind nvarchar(20), principal nvarchar(300), metric_val nvarchar(64), unit nvarchar(16), detail nvarchar(1000));

-- LONG_SESSION: logins whose oldest open connection exceeds the threshold.
BEGIN TRY
    INSERT INTO #login (kind, principal, metric_val, unit, detail)
    SELECT 'LONG_SESSION',
           ISNULL(NULLIF(s.login_name, N''), N'<none>'),
           CAST(MAX(DATEDIFF(hour, s.login_time, GETDATE())) AS nvarchar(12)), 'hours',
           N'sessions=' + CAST(COUNT(*) AS nvarchar(12))
           + N' max_connected_hours=' + CAST(MAX(DATEDIFF(hour, s.login_time, GETDATE())) AS nvarchar(12))
           + N' (threshold=' + CAST(@long_session_hours AS nvarchar(12)) + N'h)'
    FROM sys.dm_exec_sessions AS s
    WHERE s.is_user_process = 1
      AND s.login_time < DATEADD(hour, -@long_session_hours, GETDATE())
    GROUP BY ISNULL(NULLIF(s.login_name, N''), N'<none>');
END TRY BEGIN CATCH SET @unread = @unread + N'|long_session|'; END CATCH;

-- PASSWORD_OLD: SQL logins whose password has not changed in > @password_max_days.
BEGIN TRY
    INSERT INTO #login (kind, principal, metric_val, unit, detail)
    SELECT 'PASSWORD_OLD', sp.name,
           CAST(DATEDIFF(day, CONVERT(datetime, LOGINPROPERTY(sp.name, 'PasswordLastSetTime')), GETDATE()) AS nvarchar(12)), 'days',
           N'password_age_days=' + CAST(DATEDIFF(day, CONVERT(datetime, LOGINPROPERTY(sp.name, 'PasswordLastSetTime')), GETDATE()) AS nvarchar(12))
           + N' last_set=' + CONVERT(varchar(10), CONVERT(datetime, LOGINPROPERTY(sp.name, 'PasswordLastSetTime')), 120)
           + N' (threshold=' + CAST(@password_max_days AS nvarchar(12)) + N'd)'
    FROM sys.server_principals AS sp
    WHERE sp.type = 'S'              -- SQL logins only
      AND sp.is_disabled = 0
      AND sp.name NOT LIKE '##%'
      AND LOGINPROPERTY(sp.name, 'PasswordLastSetTime') IS NOT NULL
      AND DATEDIFF(day, CONVERT(datetime, LOGINPROPERTY(sp.name, 'PasswordLastSetTime')), GETDATE()) > @password_max_days;
END TRY BEGIN CATCH SET @unread = @unread + N'|password_old|'; END CATCH;

-- FAILED_LOGIN: principals with many failed attempts in the last 24h.
BEGIN TRY
    IF OBJECT_ID('tempdb..#elf') IS NOT NULL DROP TABLE #elf;
    CREATE TABLE #elf (LogDate datetime, ProcessInfo nvarchar(100), LogText nvarchar(4000));
    -- The role opens sp_readerrorlog, not the extended procedure beneath it (060 says the same).
    IF HAS_PERMS_BY_NAME(N'master.sys.xp_readerrorlog', N'OBJECT', N'EXECUTE') = 1
        INSERT INTO #elf (LogDate, ProcessInfo, LogText) EXEC sys.xp_readerrorlog 0, 1, N'Login failed';
    ELSE
        INSERT INTO #elf (LogDate, ProcessInfo, LogText) EXEC master.sys.sp_readerrorlog 0, 1, N'Login failed';

    INSERT INTO #login (kind, principal, metric_val, unit, detail)
    SELECT 'FAILED_LOGIN', g.login_name, CAST(g.cnt AS nvarchar(12)), 'count',
           N'failed_attempts_24h=' + CAST(g.cnt AS nvarchar(12))
           + N' (threshold=' + CAST(@failed_threshold AS nvarchar(12)) + N')'
    FROM (
        SELECT x.login_name, COUNT(*) AS cnt
        FROM (
            SELECT ISNULL(NULLIF(LTRIM(RTRIM(SUBSTRING(
                       LogText, CHARINDEX('''', LogText) + 1,
                       NULLIF(CHARINDEX('''', LogText, CHARINDEX('''', LogText) + 1), 0) - CHARINDEX('''', LogText) - 1
                   ))), N''), N'<unparsed>') AS login_name
            FROM #elf
            WHERE LogDate >= DATEADD(hour, -24, GETDATE()) AND LogText LIKE '%Login failed%'
        ) AS x
        GROUP BY x.login_name
    ) AS g
    WHERE g.cnt >= @failed_threshold;
END TRY BEGIN CATCH SET @unread = @unread + N'|failed|'; END CATCH;

-- DORMANT: last successful login older than @dormant_days (needs successful-login auditing).
BEGIN TRY
    IF OBJECT_ID('tempdb..#els') IS NOT NULL DROP TABLE #els;
    CREATE TABLE #els (LogDate datetime, ProcessInfo nvarchar(100), LogText nvarchar(4000));
    IF HAS_PERMS_BY_NAME(N'master.sys.xp_readerrorlog', N'OBJECT', N'EXECUTE') = 1
        INSERT INTO #els (LogDate, ProcessInfo, LogText) EXEC sys.xp_readerrorlog 0, 1, N'Login succeeded';
    ELSE
        INSERT INTO #els (LogDate, ProcessInfo, LogText) EXEC master.sys.sp_readerrorlog 0, 1, N'Login succeeded';

    INSERT INTO #login (kind, principal, metric_val, unit, detail)
    SELECT 'DORMANT', g.login_name,
           CAST(DATEDIFF(day, g.last_success, GETDATE()) AS nvarchar(12)), 'days',
           N'last_login=' + CONVERT(varchar(19), g.last_success, 120)
           + N' days_since=' + CAST(DATEDIFF(day, g.last_success, GETDATE()) AS nvarchar(12))
           + N' (threshold=' + CAST(@dormant_days AS nvarchar(12)) + N'd; needs successful-login audit)'
    FROM (
        SELECT x.login_name, MAX(x.LogDate) AS last_success
        FROM (
            SELECT LogDate, ISNULL(NULLIF(LTRIM(RTRIM(SUBSTRING(
                       LogText, CHARINDEX('''', LogText) + 1,
                       NULLIF(CHARINDEX('''', LogText, CHARINDEX('''', LogText) + 1), 0) - CHARINDEX('''', LogText) - 1
                   ))), N''), N'<unparsed>') AS login_name
            FROM #els
            WHERE LogText LIKE '%Login succeeded%'
        ) AS x
        GROUP BY x.login_name
    ) AS g
    WHERE g.last_success < DATEADD(day, -@dormant_days, GETDATE());
END TRY BEGIN CATCH SET @unread = @unread + N'|dormant|'; END CATCH;

-- SYSADMIN: members of the sysadmin role other than this login and the engine's own accounts.
BEGIN TRY
    IF IS_SRVROLEMEMBER('sysadmin') = 1
    BEGIN
        SET @sysadmin_checked = 1;
        INSERT INTO #login (kind, principal, metric_val, unit, detail)
        SELECT 'SYSADMIN', m.name, m.type_desc, 'type',
               N'type=' + m.type_desc
               + N' created=' + CONVERT(varchar(10), m.create_date, 120)
               + N' (expected: this login ' + SUSER_SNAME() + N', sa, NT SERVICE\*, NT AUTHORITY\SYSTEM)'
        FROM sys.server_role_members AS rm
        JOIN sys.server_principals AS r
            ON r.principal_id = rm.role_principal_id AND r.name = 'sysadmin'
        JOIN sys.server_principals AS m
            ON m.principal_id = rm.member_principal_id
        WHERE m.principal_id <> 1                   -- sa, by id: a renamed sa is still sa
          AND m.is_disabled = 0
          AND m.name <> SUSER_SNAME()
          AND m.name NOT LIKE 'NT SERVICE\%'
          AND m.name <> 'NT AUTHORITY\SYSTEM'
          AND m.name NOT LIKE '##%'
          -- On Linux the Windows principals setup puts in the role (BUILTIN\Administrators,
          -- NT AUTHORITY\*) map to no account that can log in: what the OS does not have is not a
          -- finding. An AD group added on purpose is still listed.
          AND NOT (@@VERSION LIKE '%on Linux%'
                   AND (m.name LIKE 'BUILTIN\%' OR m.name LIKE 'NT AUTHORITY\%'));
    END
END TRY BEGIN CATCH SET @sysadmin_checked = 0; END CATCH;

-- Output: the always-present summary carries the alert; the per-login rows are LOGGING detail. Its parts are parted by
-- commas, as the server page reads them: with spaces it took the whole line for one value, and printed the
-- default of the password's age for the one this file uses.
-- One warning per login made a single finding ("26 SQL logins have a password older than 180
-- days") arrive as 26 separate warnings, which is 26 things to read and one thing to do.
-- The detail rows are still collected, so naming the logins is one query away.
-- Summary sorts FIRST: it is the row that warns, so it is the row that must survive the cap.
SELECT metric_item, metric_value, metric_unit, status, message
FROM (
    SELECT
        CAST(LOWER(l.kind) + N'\' + l.principal AS varchar(400)) AS metric_item,
        CAST(l.metric_val AS varchar(64)) AS metric_value,
        CAST(l.unit AS varchar(32)) AS metric_unit,
        CAST('LOGGING' AS varchar(16)) AS status,
        CAST(l.detail AS varchar(1000)) AS message,
        1 AS sort_rank
    FROM #login AS l

    UNION ALL

    SELECT
        CAST('login_health :: summary' AS varchar(400)) AS metric_item,
        CAST(CAST((SELECT COUNT(*) FROM #login) AS varchar(12)) AS varchar(64)) AS metric_value,
        CAST('count' AS varchar(32)) AS metric_unit,
        CAST(CASE WHEN EXISTS (SELECT 1 FROM #login WHERE kind = 'FAILED_LOGIN') THEN 'WARNING'
                  WHEN EXISTS (SELECT 1 FROM #login) OR @unread <> N'' THEN 'LOGGING' ELSE 'OK' END AS varchar(16)) AS status,
        CAST(N'failed=' + CASE WHEN @unread LIKE N'%|failed|%' THEN N'not read' ELSE CAST((SELECT COUNT(*) FROM #login WHERE kind = 'FAILED_LOGIN') AS nvarchar(12)) END
             + N', long_session=' + CASE WHEN @unread LIKE N'%|long_session|%' THEN N'not read' ELSE CAST((SELECT COUNT(*) FROM #login WHERE kind = 'LONG_SESSION') AS nvarchar(12)) END
             + N', password_old=' + CASE WHEN @unread LIKE N'%|password_old|%' THEN N'not read' ELSE CAST((SELECT COUNT(*) FROM #login WHERE kind = 'PASSWORD_OLD') AS nvarchar(12)) END
             + N', threshold=' + CAST(@password_max_days AS nvarchar(12))
             + N', dormant=' + CASE WHEN @unread LIKE N'%|dormant|%' THEN N'not read' ELSE CAST((SELECT COUNT(*) FROM #login WHERE kind = 'DORMANT') AS nvarchar(12)) END
             + N', sysadmin=' + CASE WHEN @sysadmin_checked = 1
                                    THEN CAST((SELECT COUNT(*) FROM #login WHERE kind = 'SYSADMIN') AS nvarchar(12))
                                    ELSE N'skipped (this login is not sysadmin)' END AS varchar(1000)) AS message,
        0 AS sort_rank
) AS q
ORDER BY q.sort_rank, q.metric_item;

IF OBJECT_ID('tempdb..#login') IS NOT NULL DROP TABLE #login;
IF OBJECT_ID('tempdb..#elf')   IS NOT NULL DROP TABLE #elf;
IF OBJECT_ID('tempdb..#els')   IS NOT NULL DROP TABLE #els;
