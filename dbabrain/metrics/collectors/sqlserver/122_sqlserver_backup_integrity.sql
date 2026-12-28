-- BACKUP_INTEGRITY (SQL Server, every version): a backup SQL Server itself marked damaged, the newest
-- FULL taken without page checksums, and a certificate protecting encrypted data or backups whose
-- private key was never backed up.
--
-- The backup metrics read when the last backup was taken, and nothing read whether it is usable.
-- * damaged :: <database> - msdb.dbo.backupset.is_damaged = 1 on any backup in @lookback_days: CRITICAL.
--   SQL Server sets it when it detected damage while writing the backup (BACKUP ... CONTINUE_AFTER_ERROR).
-- * no_checksum :: <database> - the database's newest FULL in @lookback_days has has_backup_checksums = 0:
--   its pages were not verified as they were read, and RESTORE ... WITH CHECKSUM cannot verify them.
--   LOGGING: sp_Blitz names the server default (check 1070) at priority 200, informational - a finding
--   for the report, not a page. The operator decides whether it pages (see docs/04_metrics_engine.md).
-- * certificate :: <name> - a certificate in master that protects a database encryption key (TDE) or
--   encrypted a backup in @lookback_days, whose pvt_key_last_backup_date is NULL: WARNING. Without its
--   private key the database or the backup restores nowhere else (sp_Blitz checks 119 / 202, priority 1).
--   pvt_key_last_backup_date exists from SQL Server 2012 and backupset.encryptor_thumbprint from 2014:
--   both are looked for in sys.all_columns and read through dynamic SQL, so the file compiles on 2008 R2;
--   a version without the column says so on the summary row.
-- * summary - always: the counts, so a clean instance reads OK rather than NO_DATA.
-- Every database but tempdb, system databases included.
-- damaged and no_checksum read this server's own backups (2.10.0): not a row a RESTORE copied from another
-- server, and no snapshot of the VM as the newest FULL, which never carries checksums (005 has the rule).
SET NOCOUNT ON;
DECLARE @lookback_days int = 30;

DECLARE @since datetime = DATEADD(day, -@lookback_days, GETDATE());
DECLARE @results TABLE (
    metric_item varchar(256) NOT NULL,
    metric_value varchar(64) NULL,
    metric_unit varchar(32) NULL,
    status varchar(16) NOT NULL,
    message varchar(2000) NOT NULL
);

INSERT INTO @results (metric_item, metric_value, metric_unit, status, message)
SELECT
    CAST('damaged :: ' + bs.database_name COLLATE DATABASE_DEFAULT AS varchar(256)),
    CAST(COUNT(*) AS varchar(64)),
    'backups',
    'CRITICAL',
    CAST('database=' + bs.database_name COLLATE DATABASE_DEFAULT
        + ', damaged_backups=' + CAST(COUNT(*) AS varchar(10))
        + ', newest_damaged=' + CONVERT(varchar(19), MAX(bs.backup_finish_date), 120)
        + ', lookback_days=' + CAST(@lookback_days AS varchar(10))
        + ', action=take a new FULL WITH CHECKSUM and run DBCC CHECKDB' AS varchar(2000))
FROM msdb.dbo.backupset AS bs
WHERE bs.backup_finish_date >= @since
  AND bs.is_damaged = 1
  AND bs.database_name <> 'tempdb'
  AND NOT EXISTS (SELECT 1 FROM msdb.dbo.restorehistory AS rh
                      WHERE rh.backup_set_id = bs.backup_set_id
                        AND bs.server_name COLLATE DATABASE_DEFAULT
                            <> CAST(SERVERPROPERTY('ServerName') AS nvarchar(128)) COLLATE DATABASE_DEFAULT)
GROUP BY bs.database_name COLLATE DATABASE_DEFAULT;

;WITH newest_full AS
(
    SELECT
        bs.database_name COLLATE DATABASE_DEFAULT AS database_name,
        bs.backup_finish_date,
        bs.has_backup_checksums,
        ROW_NUMBER() OVER (PARTITION BY bs.database_name ORDER BY bs.backup_finish_date DESC) AS rn
    FROM msdb.dbo.backupset AS bs
    WHERE bs.type = 'D'
      AND bs.backup_finish_date >= @since
      AND bs.database_name <> 'tempdb'
      AND bs.is_snapshot = 0
      AND NOT EXISTS (SELECT 1 FROM msdb.dbo.restorehistory AS rh
                      WHERE rh.backup_set_id = bs.backup_set_id
                        AND bs.server_name COLLATE DATABASE_DEFAULT
                            <> CAST(SERVERPROPERTY('ServerName') AS nvarchar(128)) COLLATE DATABASE_DEFAULT)
)
INSERT INTO @results (metric_item, metric_value, metric_unit, status, message)
SELECT
    CAST('no_checksum :: ' + n.database_name AS varchar(256)),
    '0',
    'has_backup_checksums',
    'LOGGING',
    CAST('database=' + n.database_name
        + ', newest_full=' + CONVERT(varchar(19), n.backup_finish_date, 120)
        + ', has_backup_checksums=0'
        + ', action=BACKUP DATABASE ... WITH CHECKSUM or sp_configure ''backup checksum default'' 1' AS varchar(2000))
FROM newest_full AS n
JOIN sys.databases AS d
    ON d.name COLLATE DATABASE_DEFAULT = n.database_name
WHERE n.rn = 1
  AND n.has_backup_checksums = 0;

DECLARE @certificates_read varchar(200);
DECLARE @has_key_date bit, @has_backup_encryptor bit;
SET @has_key_date = CASE WHEN EXISTS (SELECT 1 FROM sys.all_columns
                                      WHERE object_id = OBJECT_ID('sys.certificates')
                                        AND name = 'pvt_key_last_backup_date') THEN 1 ELSE 0 END;
SET @has_backup_encryptor = CASE WHEN EXISTS (SELECT 1 FROM msdb.sys.all_columns
                                              WHERE object_id = OBJECT_ID('msdb.dbo.backupset')
                                                AND name = 'encryptor_thumbprint') THEN 1 ELSE 0 END;

IF @has_key_date = 1
BEGIN
    DECLARE @sql nvarchar(max);
    SET @sql = N'
        SELECT
            CAST(''certificate :: '' + c.name COLLATE DATABASE_DEFAULT AS varchar(256)),
            ''never'',
            ''private_key_backup'',
            ''WARNING'',
            CAST(''certificate='' + c.name COLLATE DATABASE_DEFAULT
                + '', thumbprint='' + CONVERT(varchar(100), c.thumbprint, 2)
                + '', expiry='' + ISNULL(CONVERT(varchar(19), c.expiry_date, 120), ''none'')
                + '', private_key_backed_up=never''
                + '', protects='' + CASE WHEN EXISTS (SELECT 1 FROM sys.dm_database_encryption_keys AS k
                                                     WHERE k.encryptor_thumbprint = c.thumbprint)
                                      THEN ''database encryption key'' ELSE ''backups'' END
                + '', action=BACKUP CERTIFICATE ... WITH PRIVATE KEY to a place off this server'' AS varchar(2000))
        FROM master.sys.certificates AS c
        WHERE c.pvt_key_last_backup_date IS NULL
          AND (EXISTS (SELECT 1 FROM sys.dm_database_encryption_keys AS k
                       WHERE k.encryptor_thumbprint = c.thumbprint)'
        + CASE WHEN @has_backup_encryptor = 1 THEN N'
               OR EXISTS (SELECT 1 FROM msdb.dbo.backupset AS bs
                          WHERE bs.encryptor_thumbprint = c.thumbprint
                            AND bs.backup_finish_date >= @since)' ELSE N'' END
        + N');';
    BEGIN TRY
        INSERT INTO @results (metric_item, metric_value, metric_unit, status, message)
        EXEC sys.sp_executesql @sql, N'@since datetime', @since = @since;
        SET @certificates_read = CASE WHEN @has_backup_encryptor = 1
                                      THEN 'read (database encryption keys and encrypted backups)'
                                      ELSE 'read (database encryption keys; backup encryption exists from 2014)' END;
    END TRY
    BEGIN CATCH
        SET @certificates_read = 'not read: ' + LEFT(REPLACE(ERROR_MESSAGE(), ',', ' '), 150);
    END CATCH
END
ELSE
    SET @certificates_read = 'not read: sys.certificates has no pvt_key_last_backup_date before SQL Server 2012';

INSERT INTO @results (metric_item, metric_value, metric_unit, status, message)
SELECT
    'summary',
    CAST((SELECT COUNT(*) FROM @results WHERE status <> 'OK') AS varchar(64)),
    'findings',
    'OK',
    CAST('damaged=' + CAST((SELECT COUNT(*) FROM @results WHERE metric_item LIKE 'damaged :: %') AS varchar(10))
        + ', no_checksum=' + CAST((SELECT COUNT(*) FROM @results WHERE metric_item LIKE 'no[_]checksum :: %') AS varchar(10))
        + ', certificates_without_key_backup=' + CAST((SELECT COUNT(*) FROM @results WHERE metric_item LIKE 'certificate :: %') AS varchar(10))
        + ', certificates=' + ISNULL(@certificates_read, 'not read')
        + ', lookback_days=' + CAST(@lookback_days AS varchar(10)) AS varchar(2000));

SELECT metric_item, metric_value, metric_unit, status, message
FROM @results;
