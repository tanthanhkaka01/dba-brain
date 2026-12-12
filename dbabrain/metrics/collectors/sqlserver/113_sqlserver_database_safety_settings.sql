-- DATABASE_SAFETY_SETTINGS (SQL Server): the database options every health check grades and dbabrain
-- only printed - DATABASE_STATUS / DATABASE_CONFIG carry page_verify and auto_shrink in their
-- message, at OK, and nothing compared them with what they should be.
--
--   page_verify NONE              CRITICAL - a page damaged on disk is read back as good data; 824
--                                  never fires, suspect_pages stays empty, CHECKDB is the only
--                                  witness. TORN_PAGE_DETECTION (a SQL Server 2000 upgrade left
--                                  behind) WARNING: it sees a torn write, not a damaged page.
--   AUTO_CLOSE ON                 WARNING - the database is shut and opened again around every
--                                  connection: plan cache and buffer pool thrown away, error log
--                                  "Starting up database" all day.
--   AUTO_SHRINK ON                WARNING - shrinks and regrows the files in the background: index
--                                  fragmentation and file growth stalls for nothing.
--   TRUSTWORTHY ON (but msdb)     WARNING - code in the database runs with its owner's server rights
--                                  (the owner named in the message: a sysadmin owner is a way to
--                                  sysadmin for anyone who can create a procedure there).
--
-- The classic sp_Blitz checks of the same names. One row per database with a finding (its worst,
-- every finding in the message) and one summary row "databases" always, so a clean instance says
-- it was read. Snapshots (source_database_id) inherit their source and are left out. sys.databases
-- has these columns from 2005: one file for every version (no CONCAT / IIF, 2012+).
SET NOCOUNT ON;

IF OBJECT_ID('tempdb..#safety') IS NOT NULL DROP TABLE #safety;
CREATE TABLE #safety (
    database_id int,
    database_name sysname,
    findings int,
    worst int,          -- 0 OK, 1 WARNING, 2 CRITICAL
    detail nvarchar(2000)
);

INSERT INTO #safety (database_id, database_name, findings, worst, detail)
SELECT
    d.database_id,
    d.name,
    (CASE WHEN d.page_verify_option_desc <> 'CHECKSUM' THEN 1 ELSE 0 END) +
    (CASE WHEN d.is_auto_close_on = 1 THEN 1 ELSE 0 END) +
    (CASE WHEN d.is_auto_shrink_on = 1 THEN 1 ELSE 0 END) +
    (CASE WHEN d.is_trustworthy_on = 1 AND d.name <> 'msdb' THEN 1 ELSE 0 END),
    CASE
        WHEN d.page_verify_option_desc = 'NONE' THEN 2
        WHEN d.page_verify_option_desc <> 'CHECKSUM' OR d.is_auto_close_on = 1 OR d.is_auto_shrink_on = 1
             OR (d.is_trustworthy_on = 1 AND d.name <> 'msdb') THEN 1
        ELSE 0
    END,
    'page_verify=' + d.page_verify_option_desc COLLATE DATABASE_DEFAULT +
    ', auto_close=' + CASE WHEN d.is_auto_close_on = 1 THEN 'ON' ELSE 'OFF' END +
    ', auto_shrink=' + CASE WHEN d.is_auto_shrink_on = 1 THEN 'ON' ELSE 'OFF' END +
    ', trustworthy=' + CASE WHEN d.is_trustworthy_on = 1 THEN 'ON' ELSE 'OFF' END +
    ', owner=' + COALESCE(SUSER_SNAME(d.owner_sid), '(unknown)') +
    CASE WHEN d.is_trustworthy_on = 1 AND d.name <> 'msdb'
              AND IS_SRVROLEMEMBER('sysadmin', SUSER_SNAME(d.owner_sid)) = 1
         THEN ' (sysadmin)' ELSE '' END
FROM sys.databases AS d
WHERE d.source_database_id IS NULL;

SELECT metric_item, metric_value, metric_unit, status, message
FROM (
    SELECT
        0 AS sort_key,
        CAST(N'databases' AS nvarchar(256)) AS metric_item,
        CAST(SUM(CASE WHEN findings > 0 THEN 1 ELSE 0 END) AS varchar(32)) AS metric_value,
        CAST('databases' AS varchar(32)) AS metric_unit,
        CAST(CASE MAX(worst) WHEN 2 THEN 'CRITICAL' WHEN 1 THEN 'WARNING' ELSE 'OK' END AS varchar(16)) AS status,
        CAST(N'databases_checked=' + CAST(COUNT(*) AS nvarchar(10)) +
             N', with_findings=' + CAST(SUM(CASE WHEN findings > 0 THEN 1 ELSE 0 END) AS nvarchar(10)) +
             N', page_verify_none=' + CAST(SUM(CASE WHEN worst = 2 THEN 1 ELSE 0 END) AS nvarchar(10)) AS nvarchar(2000)) AS message
    FROM #safety
    UNION ALL
    SELECT
        1,
        CAST(database_name AS nvarchar(256)),
        CAST(findings AS varchar(32)),
        CAST('findings' AS varchar(32)),
        CAST(CASE worst WHEN 2 THEN 'CRITICAL' WHEN 1 THEN 'WARNING' ELSE 'OK' END AS varchar(16)),
        CAST(detail AS nvarchar(2000))
    FROM #safety
    WHERE findings > 0
) AS r
ORDER BY sort_key, metric_item;

DROP TABLE #safety;
