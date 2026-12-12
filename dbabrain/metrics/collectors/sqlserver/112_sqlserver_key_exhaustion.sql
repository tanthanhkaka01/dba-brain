-- DATABASE_KEY_EXHAUSTION (SQL Server): how much of its range each IDENTITY column - and, from
-- SQL Server 2012, each SEQUENCE - has used. An int identity that reaches 2,147,483,647 fails
-- every INSERT into its table (error 8115, arithmetic overflow) at once, with the disk half empty
-- and every other metric green; the only warning is the slow climb this reads.
--
-- used_percent: for an ascending key, (last value - seed) of (type maximum - seed); a descending
-- one the same towards the type minimum. A key never used yet (last_value NULL) and a cycling
-- sequence (it wraps instead of failing) are left out. WARNING at 80 %, CRITICAL at 95 %, detail
-- from 50 % - the DECLAREs below.
--
-- One summary row per database "<db> :: keys" (its highest used_percent, graded), and one LOGGING
-- row per key from 50 % up, for watching it climb - the same summary / detail split as
-- DATABASE_CONSTRAINT_HEALTH, so a database with many tight keys is one finding. Runs from master
-- (as every SQL Server metric does); a cursor walks each ONLINE user database the login can open.
-- A database it cannot read is one ERROR summary row, never a failed metric.
SET NOCOUNT ON;

IF OBJECT_ID('tempdb..#keys') IS NOT NULL DROP TABLE #keys;
IF OBJECT_ID('tempdb..#key_db') IS NOT NULL DROP TABLE #key_db;
CREATE TABLE #keys (
    db_name      sysname,
    key_kind     nvarchar(16),
    key_name     nvarchar(520),
    type_name    nvarchar(64),
    last_value   decimal(38, 0),
    limit_value  decimal(38, 0),
    used_percent decimal(9, 2)
);
CREATE TABLE #key_db (db_name sysname, keys int, readable bit);

-- sys.sequences is 2012 (11.x) on; on 2008 R2 the sequence half is not even compiled.
DECLARE @major int = CAST(PARSENAME(CAST(SERVERPROPERTY('ProductVersion') AS nvarchar(128)), 4) AS int);
DECLARE @warning_percent decimal(9, 2) = 80, @critical_percent decimal(9, 2) = 95, @detail_percent decimal(9, 2) = 50;
DECLARE @db sysname, @sql nvarchar(max);

DECLARE db_cursor CURSOR LOCAL FAST_FORWARD FOR
    SELECT d.name
    FROM sys.databases AS d
    WHERE d.database_id > 4
      AND d.state = 0
      AND d.source_database_id IS NULL
      AND HAS_DBACCESS(d.name) = 1
    ORDER BY d.name;

OPEN db_cursor;
FETCH NEXT FROM db_cursor INTO @db;
WHILE @@FETCH_STATUS = 0
BEGIN
    -- The type's range: tinyint/smallint/int/bigint, and decimal/numeric(p, 0) as p nines (10^38
    -- itself does not fit a decimal(38, 0)). Percentages in float: a 38-digit range times 100 overflows.
    -- A sequence never used reads its start value, 0 %; an exhausted one reads 100 %.
    SET @sql = N'
        USE ' + QUOTENAME(@db) + N';
        INSERT INTO #keys (db_name, key_kind, key_name, type_name, last_value, limit_value, used_percent)
        SELECT DB_NAME(), N''IDENTITY'',
               OBJECT_SCHEMA_NAME(ic.object_id) + N''.'' + OBJECT_NAME(ic.object_id) + N''.'' + ic.name,
               t.name, k.last_value, k.limit_value,
               CAST(CASE WHEN k.limit_value = k.seed THEN 100
                         ELSE CAST(k.last_value - k.seed AS float) * 100 / CAST(k.limit_value - k.seed AS float) END AS decimal(9, 2))
        FROM sys.identity_columns AS ic
        JOIN sys.types AS t ON t.user_type_id = ic.system_type_id
        JOIN sys.objects AS o ON o.object_id = ic.object_id AND o.is_ms_shipped = 0
        CROSS APPLY (
            SELECT CAST(ic.last_value AS decimal(38, 0)) AS last_value,
                   CAST(ic.seed_value AS decimal(38, 0)) AS seed,
                   CAST(CASE WHEN CAST(ic.increment_value AS decimal(38, 0)) > 0 THEN
                            CASE t.name WHEN ''tinyint'' THEN 255 WHEN ''smallint'' THEN 32767
                                        WHEN ''int'' THEN 2147483647 WHEN ''bigint'' THEN 9223372036854775807
                                        ELSE CAST(REPLICATE(''9'', ic.precision) AS decimal(38, 0)) END
                        ELSE
                            CASE t.name WHEN ''tinyint'' THEN 0 WHEN ''smallint'' THEN -32768
                                        WHEN ''int'' THEN -2147483648 WHEN ''bigint'' THEN -9223372036854775808
                                        ELSE -CAST(REPLICATE(''9'', ic.precision) AS decimal(38, 0)) END
                        END AS decimal(38, 0)) AS limit_value
        ) AS k
        WHERE ic.last_value IS NOT NULL;'
    + CASE WHEN @major >= 11 THEN N'
        INSERT INTO #keys (db_name, key_kind, key_name, type_name, last_value, limit_value, used_percent)
        SELECT DB_NAME(), N''SEQUENCE'', SCHEMA_NAME(s.schema_id) + N''.'' + s.name, TYPE_NAME(s.user_type_id),
               k.current_value, k.limit_value,
               CAST(CASE WHEN k.limit_value = k.start_value THEN 100
                         ELSE CAST(k.current_value - k.start_value AS float) * 100 / CAST(k.limit_value - k.start_value AS float) END AS decimal(9, 2))
        FROM sys.sequences AS s
        CROSS APPLY (
            SELECT CAST(s.current_value AS decimal(38, 0)) AS current_value,
                   CAST(s.start_value AS decimal(38, 0)) AS start_value,
                   CAST(CASE WHEN CAST(s.increment AS decimal(38, 0)) > 0 THEN s.maximum_value ELSE s.minimum_value END
                        AS decimal(38, 0)) AS limit_value
        ) AS k
        WHERE s.is_cycling = 0;' ELSE N'' END
    + N'
        INSERT INTO #key_db (db_name, keys, readable)
        SELECT DB_NAME(), COUNT(*), 1 FROM #keys WHERE db_name = DB_NAME();';

    BEGIN TRY
        EXEC sys.sp_executesql @sql;
    END TRY
    BEGIN CATCH
        INSERT INTO #key_db (db_name, keys, readable) VALUES (@db, 0, 0);
    END CATCH;

    FETCH NEXT FROM db_cursor INTO @db;
END
CLOSE db_cursor;
DEALLOCATE db_cursor;

SELECT metric_item, metric_value, metric_unit, status, message
FROM (
    SELECT
        CAST(d.db_name + N' :: keys' AS varchar(400)) AS metric_item,
        CAST(CAST(ISNULL(top_key.used_percent, 0) AS varchar(16)) AS varchar(64)) AS metric_value,
        CAST('percent' AS varchar(32)) AS metric_unit,
        CAST(CASE WHEN d.readable = 0 THEN 'ERROR'
                  WHEN top_key.used_percent >= @critical_percent THEN 'CRITICAL'
                  WHEN top_key.used_percent >= @warning_percent THEN 'WARNING' ELSE 'OK' END AS varchar(16)) AS status,
        CAST(CASE WHEN d.readable = 0 THEN N'identity columns and sequences not readable by the monitor login'
                  ELSE N'keys=' + CAST(d.keys AS nvarchar(12))
                       + N' at_80_percent=' + CAST((SELECT COUNT(*) FROM #keys AS k WHERE k.db_name = d.db_name AND k.used_percent >= @warning_percent) AS nvarchar(12))
                       + ISNULL(N' highest=' + top_key.key_kind + N' ' + top_key.key_name + N' (' + top_key.type_name + N') '
                                + CAST(top_key.last_value AS nvarchar(40)) + N' of ' + CAST(top_key.limit_value AS nvarchar(40)), N'')
             END AS varchar(1000)) AS message,
        CASE WHEN d.readable = 0 OR top_key.used_percent >= @warning_percent THEN 0 ELSE 2 END AS sort_rank
    FROM #key_db AS d
    OUTER APPLY (SELECT TOP (1) k.* FROM #keys AS k WHERE k.db_name = d.db_name ORDER BY k.used_percent DESC) AS top_key

    UNION ALL

    SELECT
        CAST(k.db_name + N'\' + k.key_name AS varchar(400)) AS metric_item,
        CAST(CAST(k.used_percent AS varchar(16)) AS varchar(64)) AS metric_value,
        CAST('percent' AS varchar(32)) AS metric_unit,
        CAST('LOGGING' AS varchar(16)) AS status,
        CAST(k.key_kind + N' ' + k.type_name + N' at ' + CAST(k.last_value AS nvarchar(40))
             + N' of ' + CAST(k.limit_value AS nvarchar(40)) AS varchar(1000)) AS message,
        1 AS sort_rank
    FROM #keys AS k
    WHERE k.used_percent >= @detail_percent
) AS q
ORDER BY q.sort_rank, q.metric_item;

IF OBJECT_ID('tempdb..#keys') IS NOT NULL DROP TABLE #keys;
IF OBJECT_ID('tempdb..#key_db') IS NOT NULL DROP TABLE #key_db;
