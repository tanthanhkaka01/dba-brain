-- BACKUP_AGE (SQL Server): the newest FULL or DIFF of each database.
--
-- master, model and msdb are aged too (2.1.0, the 2026-12-11 SQL Server audit, gap 4): this read
-- database_id > 4, so master (logins, linked servers, configuration), msdb (Agent jobs and the backup
-- history itself) and model were never aged - and BACKUP_LAST_RESULT, which the SLA's backup_rpo
-- judges, leaves them out the same way, so nothing graded them. sp_Blitz check 1 leaves out only
-- tempdb. They are graded on their own, looser, number: none within @system_warning_hours (7 days,
-- sp_Blitz's) or none at all is WARNING, never CRITICAL - they change seldom, and a weekly backup is
-- the usual plan. @include_system_databases = 0 (sql_settings) leaves them out again on a node whose
-- system databases are deliberately not backed up.
DECLARE @warning_hours int = 24;
DECLARE @critical_hours int = 48;
DECLARE @system_warning_hours int = 168;
DECLARE @include_system_databases int = 1;

;WITH latest_backup AS
(
    SELECT
        database_name COLLATE DATABASE_DEFAULT AS database_name,
        MAX(backup_finish_date) AS last_backup_finish_date
    FROM msdb.dbo.backupset
    WHERE type IN ('D', 'I')
    GROUP BY database_name COLLATE DATABASE_DEFAULT
)
SELECT
    CAST(d.name COLLATE DATABASE_DEFAULT AS varchar(256)) AS metric_item,
    CASE
        WHEN lb.last_backup_finish_date IS NULL THEN NULL
        ELSE CAST(DATEDIFF(hour, lb.last_backup_finish_date, GETDATE()) AS varchar(32))
    END AS metric_value,
    CAST('hours' AS varchar(32)) AS metric_unit,
    CASE
        WHEN lb.last_backup_finish_date IS NULL THEN 'WARNING'
        WHEN d.database_id <= 4
             AND DATEDIFF(hour, lb.last_backup_finish_date, GETDATE()) >= @system_warning_hours THEN 'WARNING'
        WHEN d.database_id <= 4 THEN 'OK'
        WHEN DATEDIFF(hour, lb.last_backup_finish_date, GETDATE()) >= @critical_hours THEN 'CRITICAL'
        WHEN DATEDIFF(hour, lb.last_backup_finish_date, GETDATE()) >= @warning_hours THEN 'WARNING'
        ELSE 'OK'
    END AS status,
    CASE
        WHEN lb.last_backup_finish_date IS NULL THEN
            CONCAT('No full or differential backup found for database ', d.name COLLATE DATABASE_DEFAULT, '.')
        ELSE
            CONCAT(
                'Last full/differential backup ',
                DATEDIFF(hour, lb.last_backup_finish_date, GETDATE()),
                ' hours ago for database ',
                d.name COLLATE DATABASE_DEFAULT,
                '.'
            )
    END AS message
FROM sys.databases AS d
LEFT JOIN latest_backup AS lb
    ON lb.database_name = d.name COLLATE DATABASE_DEFAULT
WHERE (d.database_id > 4
       OR (@include_system_databases = 1 AND d.database_id IN (1, 3, 4)))
  AND d.state = 0
  AND d.is_read_only = 0
ORDER BY d.name COLLATE DATABASE_DEFAULT;