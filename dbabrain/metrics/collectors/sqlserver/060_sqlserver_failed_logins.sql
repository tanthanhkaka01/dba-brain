-- SECURITY_FAILED_LOGINS (SQL Server): failed login attempts in the last 24 hours, and every address that was refused in the last @window_hours.
-- Reads the SQL error log, the lines that name a client. Requires the monitor login to have securityadmin, or VIEW ANY
-- ERROR LOG from 2022, or EXECUTE on xp_readerrorlog. The first two open sp_readerrorlog and not the extended procedure
-- beneath it, which alone was called until 2.11: a login with the very role the message asked for was told to be granted it,
-- and nobody watched the failed logins of its server. Emits a per-login count plus a 24h summary.
-- WARNING when the total in the window is high (possible brute-force / misconfigured app).
--
-- And from where (2.11): a row from:<login>:<address>, LOGGING, with how often, the last time (the server's clock) and the reason the log
-- gives. An address that asks every few minutes is a program that kept an old password. It is the same read of the log: on a server with a long
-- one that read takes most of a minute, so nothing may ask for it twice. The 50 busiest are rows, the others are one row that counts them.
-- A name that no login has is counted and not shown: it may be a password, typed in the wrong field.
--
-- Who was refused (2.11): a row refused:<address>:<kind>, LOGGING, unit 'refusals', the value how often. A line of the process Logon that names a
-- client and is no successful login is a refusal, whatever its error number: a 'failed login', or a 'refused connection' - a packet that is no
-- login, a handshake that failed, an instance that is starting - with the log's own first sentence as its reason. An address that sent 41 broken
-- packets and tried no login was said nowhere. first, last and by_hour are UTC. by_hour is how many in each hour (<hour>x<times>): two reads
-- overlap, and a page that adds up counts each hour once. The 200 busiest addresses; the row 'refusals' says how many there were.
--
-- The window is longer than the time between two reads, which are one a night between 01 and 06 h; covers_seconds says how much of it the logs still hold. The logs before the current one are read where
-- they reach into it: a restart began a new log, and what came before it was lost. xp_readerrorlog is given both ends of the window: with one of
-- them left out, 2008 R2 answers the whole log. On a log of 286 MB the read with a window takes a second and the one without 40.
-- An instance that writes successful logins down as well may have millions of them, and the procedure leaves nothing out: there the lines that
-- say 'failed' or 'closed' are read and no others, and the row 'refusals' says so.
--
-- Two answers are not zero, and neither is OK (LOGGING, metric_unit 'unreadable'):
--   * 'unknown'     - the login may not read the error log: whether somebody is guessing passwords was not seen. It
--                     was an OK row, and stood on four servers of one estate as "no failed logins";
--   * 'not audited' - the instance writes no failed login down (login auditing 'None' or 'Successful logins only'),
--                     so an empty log says nothing. The setting is the registry value AuditLevel: 0 none,
--                     1 successful, 2 failed, 3 both; the summary names it, or says that it was not read.
SET NOCOUNT ON;

DECLARE @audit int = NULL;
BEGIN TRY
    EXEC master.dbo.xp_instance_regread N'HKEY_LOCAL_MACHINE', N'Software\Microsoft\MSSQLServer\MSSQLServer',
         N'AuditLevel', @audit OUTPUT, N'no_output';
END TRY
BEGIN CATCH
    SET @audit = NULL;
END CATCH;
DECLARE @audited nvarchar(60) = CASE @audit WHEN 0 THEN N'none' WHEN 1 THEN N'successful logins only'
    WHEN 2 THEN N'failed logins' WHEN 3 THEN N'failed and successful logins' ELSE N'not read' END;

IF OBJECT_ID('tempdb..#el') IS NOT NULL DROP TABLE #el;
CREATE TABLE #el (LogDate datetime, ProcessInfo nvarchar(100), LogText nvarchar(4000), place_ int NULL);

-- Settings of the metric (sql_settings): how far back the refusals are read, and how many addresses are rows.
DECLARE @window_hours int = 48;
DECLARE @most_addresses int = 200;
DECLARE @now datetime = GETDATE(), @utc_minutes int = DATEDIFF(minute, GETDATE(), GETUTCDATE());
DECLARE @since datetime = DATEADD(hour, -@window_hours, @now), @until datetime = DATEADD(hour, 1, @now);
DECLARE @ok bit = 1, @err nvarchar(2000) = NULL, @log int = 0, @oldest int = 0, @older nvarchar(300) = N'', @second nvarchar(20);
DECLARE @logs TABLE (archive int PRIMARY KEY, last_write datetime, size_bytes bigint);
DECLARE @searches TABLE (place int PRIMARY KEY, second nvarchar(20) NULL);
IF @audit IN (0, 2) INSERT INTO @searches (place, second) SELECT 1, NULL;
ELSE INSERT INTO @searches (place, second) SELECT 1, N'failed' UNION ALL SELECT 2, N'closed';
DECLARE @place int, @places int = (SELECT COUNT(*) FROM @searches);

BEGIN TRY
    IF HAS_PERMS_BY_NAME(N'master.sys.xp_enumerrorlogs', N'OBJECT', N'EXECUTE') = 1
        INSERT INTO @logs (archive, last_write, size_bytes) EXEC master.sys.xp_enumerrorlogs;
    ELSE
        INSERT INTO @logs (archive, last_write, size_bytes) EXEC master.sys.sp_enumerrorlogs;
    SELECT @oldest = ISNULL(MAX(archive), 0) FROM @logs WHERE last_write >= @since;
END TRY
BEGIN CATCH
    SET @older = N', the logs before the current one are not read: ' + LEFT(ERROR_MESSAGE(), 200);
END CATCH;

BEGIN TRY
    WHILE @log <= @oldest
    BEGIN
        SET @place = 1;
        WHILE @place <= @places
        BEGIN
            SELECT @second = second FROM @searches WHERE place = @place;
            IF HAS_PERMS_BY_NAME(N'master.sys.xp_readerrorlog', N'OBJECT', N'EXECUTE') = 1
                INSERT INTO #el (LogDate, ProcessInfo, LogText) EXEC sys.xp_readerrorlog @log, 1, N'CLIENT:', @second, @since, @until;
            ELSE
                INSERT INTO #el (LogDate, ProcessInfo, LogText) EXEC master.sys.sp_readerrorlog @log, 1, N'CLIENT:', @second;
            -- A line that says both words came twice; one outside the window came where the procedure takes none.
            DELETE FROM #el WHERE LogDate < @since OR (@place = 2 AND LogText LIKE '%failed%' AND LogText LIKE '%closed%' AND place_ IS NULL);
            UPDATE #el SET place_ = @place WHERE place_ IS NULL;
            SET @place = @place + 1;
        END;
        SET @log = @log + 1;
    END;
END TRY
BEGIN CATCH
    SET @ok = 0;
    SET @err = ERROR_MESSAGE();
END CATCH;

-- Who was refused: one row a line that is no successful login.
IF OBJECT_ID('tempdb..#refused') IS NOT NULL DROP TABLE #refused;
CREATE TABLE #refused (at_utc datetime, client nvarchar(200), kind varchar(20), who nvarchar(200) NULL, nobody bit, why nvarchar(200));
INSERT INTO #refused (at_utc, client, kind, who, nobody, why)
SELECT DATEADD(minute, @utc_minutes, s.LogDate), s.client, s.kind,
       CASE WHEN s.kind = 'failed login' THEN s.who END,
       CASE WHEN s.kind = 'failed login' AND s.why LIKE 'Could not find a login matching the name%' AND s.who NOT LIKE '%\%' THEN 1 ELSE 0 END,
       REPLACE(REPLACE(s.why, N'|', N' '), N';', N',')
FROM (
    SELECT e.LogDate,
           LEFT(LTRIM(RTRIM(SUBSTRING(e.LogText, c.at_ + 9, CHARINDEX(']', e.LogText + ']', c.at_) - c.at_ - 9))), 200) AS client,
           CASE WHEN e.LogText LIKE '%Login failed%' OR e.LogText LIKE '%Logon failed%' THEN 'failed login' ELSE 'refused connection' END AS kind,
           LEFT(ISNULL(REPLACE(REPLACE(LTRIM(RTRIM(SUBSTRING(e.LogText, CHARINDEX('''', e.LogText) + 1,
               NULLIF(CHARINDEX('''', e.LogText, CHARINDEX('''', e.LogText) + 1), 0) - CHARINDEX('''', e.LogText) - 1))), N'|', N' '), N';', N' '), N''), 200) AS who,
           LEFT(LTRIM(RTRIM(CASE WHEN CHARINDEX('Reason: ', e.LogText) BETWEEN 1 AND c.at_
                                      THEN SUBSTRING(e.LogText, CHARINDEX('Reason: ', e.LogText) + 8, c.at_ - CHARINDEX('Reason: ', e.LogText) - 8)
                                 WHEN CHARINDEX('. ', e.LogText) BETWEEN 1 AND c.at_ THEN LEFT(e.LogText, CHARINDEX('. ', e.LogText))
                                 ELSE LEFT(e.LogText, c.at_ - 1) END)), 200) AS why
    FROM #el AS e
    CROSS APPLY (SELECT CHARINDEX('[CLIENT: ', e.LogText) AS at_) AS c
    WHERE c.at_ > 0 AND e.ProcessInfo = N'Logon' AND e.LogText NOT LIKE '%Login succeeded%'
) AS s;

-- Since when the log is whole. Where even the oldest log there is reaches into the window, what came before it is gone: from the end of that one on
-- it is sure. Where the older logs were not read, from the first line that was.
DECLARE @whole_since datetime = @since;
IF @older <> N'' SELECT @whole_since = ISNULL(MIN(LogDate), @now) FROM #el;
ELSE SELECT @whole_since = last_write FROM @logs WHERE archive = @oldest AND archive > 0 AND archive = (SELECT MAX(archive) FROM @logs);

IF OBJECT_ID('tempdb..#who_was_refused') IS NOT NULL DROP TABLE #who_was_refused;
CREATE TABLE #who_was_refused (metric_item varchar(400), metric_value varchar(64), metric_unit varchar(32), status varchar(16), message nvarchar(max), sort_rank int);
INSERT INTO #who_was_refused (metric_item, metric_value, metric_unit, status, message, sort_rank)
SELECT 'refused:' + g.client + ':' + g.kind, CAST(g.times AS varchar(12)), 'refusals', 'LOGGING',
       CAST(N'kind=' AS nvarchar(max)) + g.kind + N' | source=' + g.client
       + N' | account=' + ISNULL(STUFF((SELECT TOP 10 N'; ' + w.who FROM #refused AS w WHERE w.client = g.client AND w.kind = g.kind AND w.nobody = 0 AND w.who <> N''
                                        GROUP BY w.who ORDER BY COUNT(*) DESC, w.who FOR XML PATH(''), TYPE).value('.', 'nvarchar(max)'), 1, 2, N''), N'')
       + N' | names_no_account_has=' + CAST(g.names AS nvarchar(12))
       + N' | reason=' + ISNULL(STUFF((SELECT TOP 3 N'; ' + w.why FROM #refused AS w WHERE w.client = g.client AND w.kind = g.kind
                                       GROUP BY w.why ORDER BY COUNT(*) DESC, w.why FOR XML PATH(''), TYPE).value('.', 'nvarchar(max)'), 1, 2, N''), N'')
       + N' | way=SQL Server | first=' + CONVERT(nvarchar(19), g.first_at, 126) + N'Z | last=' + CONVERT(nvarchar(19), g.last_at, 126) + N'Z | by_hour='
       + ISNULL(STUFF((SELECT N';' + CONVERT(nvarchar(13), w.at_utc, 126) + N'x' + CAST(COUNT(*) AS nvarchar(12)) FROM #refused AS w
                       WHERE w.client = g.client AND w.kind = g.kind GROUP BY CONVERT(nvarchar(13), w.at_utc, 126)
                       ORDER BY CONVERT(nvarchar(13), w.at_utc, 126) FOR XML PATH(''), TYPE).value('.', 'nvarchar(max)'), 1, 1, N''), N''), 5
FROM (
    SELECT r.client, r.kind, COUNT(*) AS times, MIN(r.at_utc) AS first_at, MAX(r.at_utc) AS last_at, COUNT(DISTINCT CASE WHEN r.nobody = 1 THEN r.who END) AS names,
           ROW_NUMBER() OVER (ORDER BY COUNT(*) DESC, r.client, r.kind) AS place
    FROM #refused AS r GROUP BY r.client, r.kind
) AS g
WHERE g.place <= @most_addresses;
IF @ok = 1
    INSERT INTO #who_was_refused (metric_item, metric_value, metric_unit, status, message, sort_rank)
    SELECT 'refusals', CAST((SELECT COUNT(*) FROM #refused) AS varchar(12)), 'summary', 'LOGGING',
           LEFT(N'refusals=' + CAST((SELECT COUNT(*) FROM #refused) AS nvarchar(12)) + N' | window_seconds=' + CAST(@window_hours * 3600 AS nvarchar(12))
           + N' | covers_seconds=' + CAST(DATEDIFF(second, @whole_since, @now) AS nvarchar(12)) + N' | by_hour=yes | addresses=' + CAST((SELECT COUNT(DISTINCT client) FROM #refused) AS nvarchar(12)) + N' | rows_at_most=' + CAST(@most_addresses AS nvarchar(12))
           + N' | logs_read=' + CAST(@oldest + 1 AS nvarchar(12)) + REPLACE(@older, N'|', N' ')
           + CASE WHEN @places = 1 THEN N'' ELSE N' | lines_read=those that say failed or closed: login auditing is ' + @audited END, 1000), 6;

IF @ok = 0
BEGIN
    SELECT
        CAST('failed_logins :: 24h' AS varchar(400)) AS metric_item,
        CAST('unknown' AS varchar(64)) AS metric_value,
        CAST('unreadable' AS varchar(32)) AS metric_unit,
        CAST('LOGGING' AS varchar(16)) AS status,
        -- The advice is for a right the login lacks: one that has it is told that it is not that.
        CAST(LEFT(N'error log not readable by the monitor login'
             + CASE WHEN IS_SRVROLEMEMBER('securityadmin') = 1 OR IS_SRVROLEMEMBER('sysadmin') = 1 THEN N', which has the right to read it: '
                    ELSE N' (grant securityadmin; from SQL Server 2022 VIEW ANY ERROR LOG is enough): ' END
             + ISNULL(@err, N''), 1000) AS varchar(1000)) AS message;
END
ELSE IF @audit IN (0, 1) AND NOT EXISTS (SELECT 1 FROM #el WHERE LogDate >= DATEADD(hour, -24, GETDATE()) AND LogText LIKE '%Login failed%')
BEGIN
    SELECT
        CAST('failed_logins :: 24h' AS varchar(400)) AS metric_item,
        CAST('not audited' AS varchar(64)) AS metric_value,
        CAST('unreadable' AS varchar(32)) AS metric_unit,
        CAST('LOGGING' AS varchar(16)) AS status,
        CAST(N'login auditing is set to: ' + @audited + N' - a failed login is written nowhere, so none can be counted '
             + N'(Server Properties, Security, Login auditing)' AS varchar(1000)) AS message
    UNION ALL
    SELECT metric_item, metric_value, metric_unit, status, message FROM #who_was_refused;
END
ELSE
BEGIN
    ;WITH parsed AS (
        SELECT
            LogDate,
            LTRIM(RTRIM(SUBSTRING(
                LogText,
                CHARINDEX('''', LogText) + 1,
                NULLIF(CHARINDEX('''', LogText, CHARINDEX('''', LogText) + 1), 0) - CHARINDEX('''', LogText) - 1
            ))) AS said_name,
            CASE WHEN CHARINDEX('[CLIENT: ', LogText) > 0 THEN SUBSTRING(LogText, CHARINDEX('[CLIENT: ', LogText) + 9,
                CHARINDEX(']', LogText + ']', CHARINDEX('[CLIENT: ', LogText)) - CHARINDEX('[CLIENT: ', LogText) - 9) ELSE 'not in the log' END AS client,
            CASE WHEN CHARINDEX('Reason: ', LogText) > 0 THEN LTRIM(RTRIM(SUBSTRING(LogText, CHARINDEX('Reason: ', LogText) + 8,
                CASE WHEN CHARINDEX('[CLIENT: ', LogText) > CHARINDEX('Reason: ', LogText)
                     THEN CHARINDEX('[CLIENT: ', LogText) - CHARINDEX('Reason: ', LogText) - 8 ELSE 200 END))) ELSE 'not in the log' END AS reason
        FROM #el
        WHERE LogDate >= DATEADD(hour, -24, GETDATE())
          AND LogText LIKE '%Login failed%'
    ),
    recent AS (
        SELECT LogDate, client, reason, said_name,
               CASE WHEN reason LIKE 'Could not find a login matching the name%' AND said_name NOT LIKE '%\%' THEN 1 ELSE 0 END AS nobody,
               CASE WHEN reason LIKE 'Could not find a login matching the name%' AND said_name NOT LIKE '%\%' THEN '(a name no login has)'
                    ELSE ISNULL(NULLIF(said_name, ''), '<unparsed>') END AS login_name
        FROM parsed
    ),
    agg AS (
        SELECT login_name, COUNT(*) AS cnt, MAX(nobody) AS nobody
        FROM recent GROUP BY login_name
    ),
    newest AS (
        SELECT login_name, client, reason, ROW_NUMBER() OVER (PARTITION BY login_name, client ORDER BY LogDate DESC) AS place
        FROM recent
    ),
    sources AS (
        SELECT login_name, client, COUNT(*) AS cnt, MAX(LogDate) AS last_at, COUNT(DISTINCT CASE WHEN nobody = 1 THEN said_name END) AS names
        FROM recent GROUP BY login_name, client
    ),
    ranked AS (
        SELECT s.*, n.reason, ROW_NUMBER() OVER (ORDER BY s.cnt DESC, s.login_name, s.client) AS place
        FROM sources AS s JOIN newest AS n ON n.login_name = s.login_name AND n.client = s.client AND n.place = 1
    )
    SELECT metric_item, metric_value, metric_unit, status, message
    FROM (
        SELECT
            CAST('failed_login\' + a.login_name AS varchar(400)) AS metric_item,
            CAST(CAST(a.cnt AS varchar(12)) AS varchar(64)) AS metric_value,
            CAST('count' AS varchar(32)) AS metric_unit,
            CAST(CASE WHEN a.cnt >= 20 AND a.nobody = 0 THEN 'WARNING' ELSE 'OK' END AS varchar(16)) AS status,
            CAST(N'failed login attempts for this principal in the last 24h' AS varchar(1000)) AS message,
            CASE WHEN a.cnt >= 20 THEN 0 ELSE 1 END AS sort_rank
        FROM agg AS a

        UNION ALL

        SELECT
            CAST('failed_logins :: 24h' AS varchar(400)) AS metric_item,
            CAST(CAST((SELECT ISNULL(SUM(cnt), 0) FROM agg) AS varchar(12)) AS varchar(64)) AS metric_value,
            CAST('count' AS varchar(32)) AS metric_unit,
            CAST(CASE WHEN (SELECT ISNULL(SUM(cnt), 0) FROM agg) >= 20 THEN 'WARNING' ELSE 'OK' END AS varchar(16)) AS status,
            CAST(N'distinct_logins=' + CAST((SELECT COUNT(*) FROM agg) AS nvarchar(12))
                 + N', total_failed_24h=' + CAST((SELECT ISNULL(SUM(cnt), 0) FROM agg) AS nvarchar(12))
                 + N', login_auditing=' + @audited AS varchar(1000)) AS message,
            2 AS sort_rank

        UNION ALL

        SELECT
            CAST('from:' + r.login_name + ':' + r.client AS varchar(400)) AS metric_item,
            CAST(r.client AS varchar(64)) AS metric_value,
            CAST('address' AS varchar(32)) AS metric_unit,
            CAST('LOGGING' AS varchar(16)) AS status,
            CAST(N'login=' + REPLACE(r.login_name, N',', N' ') + N', address=' + r.client + N', times=' + CAST(r.cnt AS nvarchar(12))
                 + N', unknown_names=' + CASE WHEN r.names > 0 THEN CAST(r.names AS nvarchar(12)) ELSE N'' END
                 + N', last=' + CONVERT(nvarchar(16), r.last_at, 120) + N', reason=' + r.reason AS varchar(1000)) AS message,
            3 AS sort_rank
        FROM ranked AS r WHERE r.place <= 50

        UNION ALL

        SELECT
            CAST('from:(the others)' AS varchar(400)), CAST(CAST(COUNT(*) AS varchar(12)) + ' more' AS varchar(64)), CAST('address' AS varchar(32)),
            CAST('LOGGING' AS varchar(16)),
            CAST(N'login=(the others), address=' + CAST(COUNT(*) AS nvarchar(12)) + N' more logins and addresses, times=' + CAST(SUM(r.cnt) AS nvarchar(12))
                 + N', unknown_names=, last=' + CONVERT(nvarchar(16), MAX(r.last_at), 120) + N', reason=the 50 busiest are listed' AS varchar(1000)),
            4
        FROM ranked AS r WHERE r.place > 50 HAVING COUNT(*) > 0

        UNION ALL

        SELECT metric_item, metric_value, metric_unit, status, message, sort_rank FROM #who_was_refused
    ) AS q
    ORDER BY q.sort_rank, q.metric_item;
END

IF OBJECT_ID('tempdb..#el') IS NOT NULL DROP TABLE #el;
IF OBJECT_ID('tempdb..#refused') IS NOT NULL DROP TABLE #refused;
IF OBJECT_ID('tempdb..#who_was_refused') IS NOT NULL DROP TABLE #who_was_refused;
