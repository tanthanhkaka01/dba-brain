-- SECURITY_CERTIFICATE_EXPIRY (SQL Server): certificate inventory + expiry across the instance.
-- Covers the master store (server/TDE/backup-encryption certificates) and each user database's
-- certificates. Internal (##...##) certificates are excluded.
--
-- What an expiry stops, as Microsoft states it (CREATE CERTIFICATE, Transparent data encryption): a NEW backup encrypted by
-- the certificate is refused, and Service Broker checks the date. A restore of an old backup is allowed, TDE goes on, and an
-- encrypted column is the application's to judge. Until 2.10.0 every expired one was CRITICAL for as long as it was kept, one
-- held on purpose to restore old backups too. So the grade is of what uses it, used_by:
--   backup encryption (a backup of the last 30 days), an Always On / mirroring or a Service Broker endpoint, a Service Broker
--   remote binding: CRITICAL when expired, WARNING within 30 days of it;
--   TDE, or nothing seen: LOGGING, listed with its date.
-- What an endpoint does with an expired one Microsoft's pages do not say, so it stays as strict as it was.
--
-- What could not be read is a row, unit 'unreadable', with why, and the summary is OK only where all of it was (2.11).
SET NOCOUNT ON;

IF OBJECT_ID('tempdb..#certs') IS NOT NULL DROP TABLE #certs;
CREATE TABLE #certs (scope sysname, cert_name sysname, start_date datetime NULL, expiry datetime NULL,
                     used_by nvarchar(60) NULL, stops bit NOT NULL DEFAULT 0, thumbprint varbinary(32) NULL);

IF OBJECT_ID('tempdb..#db') IS NOT NULL DROP TABLE #db;
CREATE TABLE #db (db_id int, db_name sysname, why nvarchar(400) NULL);
INSERT INTO #db (db_id, db_name) VALUES (1, N'master'), (0, N'the certificates that encrypt a backup');

-- master store (server-level + TDE + backup-encryption certificates)
BEGIN TRY
    INSERT INTO #certs (scope, cert_name, start_date, expiry, used_by, stops, thumbprint)
    SELECT N'master', c.name, c.start_date, c.expiry_date, u.used_by, CASE WHEN u.used_by <> N'TDE' THEN 1 ELSE 0 END, c.thumbprint
    FROM master.sys.certificates AS c
    CROSS APPLY (SELECT CASE
        WHEN EXISTS (SELECT 1 FROM sys.database_mirroring_endpoints AS e WHERE e.certificate_id = c.certificate_id) THEN N'an Always On / mirroring endpoint'
        WHEN EXISTS (SELECT 1 FROM sys.service_broker_endpoints AS e WHERE e.certificate_id = c.certificate_id) THEN N'the Service Broker endpoint'
        WHEN EXISTS (SELECT 1 FROM sys.dm_database_encryption_keys AS k WHERE k.encryptor_thumbprint = c.thumbprint) THEN N'TDE' END) AS u(used_by)
    WHERE c.name NOT LIKE '##%';
END TRY
BEGIN CATCH
    UPDATE #db SET why = N'error ' + CAST(ERROR_NUMBER() AS nvarchar(12)) + N': ' + LEFT(ERROR_MESSAGE(), 300) WHERE db_id = 1;
END CATCH;

-- Backup encryption is 2014 on: the column is looked for, or the file would not compile before it.
IF EXISTS (SELECT 1 FROM msdb.sys.all_columns WHERE object_id = OBJECT_ID('msdb.dbo.backupset') AND name = 'encryptor_thumbprint')
BEGIN TRY
    EXEC sys.sp_executesql N'
        UPDATE k SET used_by = N''backup encryption'', stops = 1
        FROM #certs AS k
        WHERE k.scope = N''master''
          AND EXISTS (SELECT 1 FROM msdb.dbo.backupset AS b
                      WHERE b.encryptor_thumbprint = k.thumbprint AND b.backup_finish_date >= DATEADD(day, -30, GETDATE()));';
END TRY
BEGIN CATCH
    UPDATE #db SET why = N'error ' + CAST(ERROR_NUMBER() AS nvarchar(12)) + N': ' + LEFT(ERROR_MESSAGE(), 300) WHERE db_id = 0;
END CATCH;

INSERT INTO #db (db_id, db_name, why)
SELECT d.database_id, d.name, CASE WHEN HAS_DBACCESS(d.name) = 1 THEN NULL ELSE N'this login may not use it, or it takes no connection now' END
FROM sys.databases AS d
WHERE d.database_id > 4 AND d.state = 0 AND d.source_database_id IS NULL;

DECLARE @id int, @db sysname, @sql nvarchar(max);
DECLARE db_cursor CURSOR LOCAL STATIC FOR SELECT db_id, db_name FROM #db WHERE why IS NULL AND db_id > 4 ORDER BY db_name;
OPEN db_cursor; FETCH NEXT FROM db_cursor INTO @id, @db;
WHILE @@FETCH_STATUS = 0
BEGIN
    SET @sql = N'USE ' + QUOTENAME(@db) + N';
        INSERT INTO #certs (scope, cert_name, start_date, expiry, used_by, stops)
        SELECT DB_NAME(), c.name, c.start_date, c.expiry_date, b.used_by, CASE WHEN b.used_by IS NULL THEN 0 ELSE 1 END
        FROM sys.certificates AS c
        OUTER APPLY (SELECT TOP (1) N''a Service Broker remote binding'' AS used_by FROM sys.remote_service_bindings AS r
                     WHERE r.remote_principal_id = c.principal_id) AS b
        WHERE c.name NOT LIKE ''##%'';';
    BEGIN TRY
        EXEC sys.sp_executesql @sql;
    END TRY
    BEGIN CATCH
        UPDATE #db SET why = N'error ' + CAST(ERROR_NUMBER() AS nvarchar(12)) + N': ' + LEFT(ERROR_MESSAGE(), 300) WHERE db_id = @id;
    END CATCH;
    FETCH NEXT FROM db_cursor INTO @id, @db;
END
CLOSE db_cursor; DEALLOCATE db_cursor;

DECLARE @databases int = (SELECT COUNT(*) FROM #db WHERE db_id > 0), @unread int = (SELECT COUNT(*) FROM #db WHERE why IS NOT NULL AND db_id > 0);

SELECT metric_item, metric_value, metric_unit, status, message
FROM (
    SELECT
        CAST(c.scope + N'\' + c.cert_name AS varchar(400)) AS metric_item,
        CAST(CASE WHEN c.expiry IS NULL THEN 'no-expiry' ELSE CONVERT(varchar(10), c.expiry, 120) END AS varchar(64)) AS metric_value,
        CAST('date' AS varchar(32)) AS metric_unit,
        CAST(CASE WHEN c.expiry IS NULL THEN 'OK'
                  WHEN c.expiry >= DATEADD(day, 30, GETDATE()) THEN 'OK'
                  WHEN c.stops = 0 THEN 'LOGGING'
                  WHEN c.expiry < GETDATE() THEN 'CRITICAL'
                  ELSE 'WARNING' END AS varchar(16)) AS status,
        CAST(N'days_to_expiry=' + ISNULL(CAST(DATEDIFF(day, GETDATE(), c.expiry) AS nvarchar(12)), N'n/a')
             + N' start=' + ISNULL(CONVERT(varchar(10), c.start_date, 120), N'?')
             + N' used_by=' + ISNULL(c.used_by, N'nothing seen')
             + CASE WHEN c.expiry < GETDATE() AND c.stops = 0
                    THEN N' note=expired, and nothing seen stops by it: TDE goes on and old backups still restore - keep it for them' ELSE N'' END
             AS varchar(1000)) AS message,
        CASE WHEN c.expiry < GETDATE() AND c.stops = 1 THEN 0
             WHEN c.expiry < DATEADD(day, 30, GETDATE()) THEN 1 ELSE 2 END AS sort_rank
    FROM #certs AS c

    UNION ALL

    SELECT CAST('not_read:' + d.db_name AS varchar(400)), 'not read', 'unreadable', 'LOGGING',
           CAST(N'db=' + d.db_name + N' | why=' + REPLACE(d.why, N'|', N' ') AS varchar(1000)), 3
    FROM #db AS d WHERE d.why IS NOT NULL

    UNION ALL

    SELECT
        CAST('certificates :: summary' AS varchar(400)) AS metric_item,
        CAST(CAST((SELECT COUNT(*) FROM #certs) AS varchar(12)) AS varchar(64)) AS metric_value,
        CAST('count' AS varchar(32)) AS metric_unit,
        CAST(CASE WHEN EXISTS (SELECT 1 FROM #certs WHERE expiry < GETDATE() AND stops = 1) THEN 'CRITICAL'
                  WHEN EXISTS (SELECT 1 FROM #certs WHERE expiry < DATEADD(day, 30, GETDATE()) AND stops = 1) THEN 'WARNING'
                  WHEN EXISTS (SELECT 1 FROM #db WHERE why IS NOT NULL) THEN 'LOGGING'
                  ELSE 'OK' END AS varchar(16)) AS status,
        CAST(N'expired=' + CAST((SELECT COUNT(*) FROM #certs WHERE expiry < GETDATE()) AS nvarchar(12))
             + N' expiring_30d=' + CAST((SELECT COUNT(*) FROM #certs WHERE expiry >= GETDATE() AND expiry < DATEADD(day, 30, GETDATE())) AS nvarchar(12))
             + N' expired_in_use=' + CAST((SELECT COUNT(*) FROM #certs WHERE expiry < GETDATE() AND stops = 1) AS nvarchar(12))
             + N' databases_read=' + CAST(@databases - @unread AS nvarchar(12)) + N' of ' + CAST(@databases AS nvarchar(12)) AS varchar(1000)) AS message,
        4 AS sort_rank
) AS q
ORDER BY q.sort_rank, q.metric_item;

IF OBJECT_ID('tempdb..#certs') IS NOT NULL DROP TABLE #certs;
