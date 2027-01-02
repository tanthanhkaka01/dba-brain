-- BACKUP_JOB_STATUS (SQL Server): the last run of each enabled Agent job that writes a backup.
--
-- Which job that is, is read from what its steps do (2.11): BACKUP DATABASE or BACKUP LOG, or a procedure called whose name says
-- backup (Ola Hallengren's DatabaseBackup, a shop's own). It was read from the job's name, and a name with FULL or LOG in it was
-- enough: "UpdateIsFull" stood as the backup job of one server and a job that empties a log of two others. BACKUP LOG ... TO DISK
-- = 'NUL' writes none either. A maintenance plan's step is a package whose content is not here: there the name decides, as before.
WITH job_history AS
(
    SELECT
        h.job_id,
        h.step_id,
        h.run_status,
        run_datetime =
            CONVERT(datetime,
                STUFF(STUFF(CAST(h.run_date AS char(8)), 5, 0, '-'), 8, 0, '-')
                + ' '
                + STUFF(STUFF(RIGHT('000000' + CAST(h.run_time AS varchar(6)), 6), 3, 0, ':'), 6, 0, ':')
            )
    FROM msdb.dbo.sysjobhistory AS h
    WHERE h.run_date > 0
),
backup_steps AS
(
    SELECT
        s.job_id,
        s.subsystem,
        -- One blank for a line end or a tab, and for two blanks: "BACKUP   DATABASE" is one statement however it is written.
        command = REPLACE(REPLACE(REPLACE(REPLACE(UPPER(s.command COLLATE DATABASE_DEFAULT), CHAR(13), ' '), CHAR(10), ' '), CHAR(9), ' '), '  ', ' ')
    FROM msdb.dbo.sysjobsteps AS s
),
backup_jobs AS
(
    SELECT
        j.job_id,
        j.name COLLATE DATABASE_DEFAULT AS job_name
    FROM msdb.dbo.sysjobs AS j
    WHERE j.enabled = 1
      AND EXISTS
      (
          SELECT 1
          FROM backup_steps AS s
          WHERE s.job_id = j.job_id
            AND
            (
                (
                    (s.command LIKE '%BACKUP DATABASE%' OR s.command LIKE '%BACKUP LOG%')
                    AND s.command NOT LIKE '%DISK%=%''NUL''%' AND s.command NOT LIKE '%DISK%=%''NUL:''%'
                )
                OR
                (
                    s.command LIKE '%EXEC%BACKUP%'
                    AND s.command NOT LIKE '%BACKUPHISTORY%' AND s.command NOT LIKE '%BACKUP_HISTORY%'
                    AND s.command NOT LIKE '%BACKUP DATABASE%' AND s.command NOT LIKE '%BACKUP LOG%'
                )
                OR
                (s.subsystem = 'SSIS' AND j.name LIKE '%backup%' AND j.name NOT LIKE '%history%' AND j.name NOT LIKE '%clean%')
            )
      )
),
latest_run AS
(
    SELECT
        bj.job_name,
        h.run_status,
        h.run_datetime,
        ROW_NUMBER() OVER
        (
            PARTITION BY bj.job_id
            ORDER BY h.run_datetime DESC
        ) AS rn
    FROM backup_jobs AS bj
    LEFT JOIN job_history AS h
        ON h.job_id = bj.job_id
       AND h.step_id = 0
)
SELECT
    CAST(job_name AS varchar(256)) AS metric_item,
    CAST(
        CASE run_status
            WHEN 0 THEN 'FAILED'
            WHEN 1 THEN 'SUCCEEDED'
            WHEN 2 THEN 'RETRY'
            WHEN 3 THEN 'CANCELED'
            WHEN 4 THEN 'IN_PROGRESS'
            ELSE 'NO_HISTORY'
        END AS varchar(64)
    ) AS metric_value,
    CAST(NULL AS varchar(32)) AS metric_unit,
    CASE
        WHEN run_status = 1 THEN 'OK'
        WHEN run_status IS NULL THEN 'LOGGING'
        ELSE 'CRITICAL'
    END AS status,
    CONCAT(
        'backup_job=', job_name,
        ', last_status=',
            CASE run_status
                WHEN 0 THEN 'FAILED'
                WHEN 1 THEN 'SUCCEEDED'
                WHEN 2 THEN 'RETRY'
                WHEN 3 THEN 'CANCELED'
                WHEN 4 THEN 'IN_PROGRESS'
                ELSE 'NO_HISTORY'
            END,
        ', last_run_datetime=', COALESCE(CONVERT(varchar(19), run_datetime, 120), 'NULL')
    ) AS message
FROM latest_run
WHERE rn = 1

UNION ALL

SELECT
    CAST('backup_job' AS varchar(256)) AS metric_item,
    CAST('NOT_FOUND' AS varchar(64)) AS metric_value,
    CAST(NULL AS varchar(32)) AS metric_unit,
    'LOGGING' AS status,
    'No enabled SQL Agent job has a step that writes a backup.' AS message
WHERE NOT EXISTS
(
    SELECT 1 FROM backup_jobs
);
