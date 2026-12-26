-- STORAGE_DATA_FILE_SPACE (SQL Server): the data files of each database, graded by their FILEGROUP.
--
-- Until 2.1.0 this graded the growth SETTING, not the space - a file with autogrowth off (max_size =
-- 0) was CRITICAL at any fullness, and so was one at its max_size, so a pre-sized file at 10 % used
-- paged. Error 1105 happens only when the FILEGROUP is full: SQL Server fills every file of a
-- filegroup in proportion, and a full file beside one that can grow is no incident (the Oracle variant
-- grades the tablespace, not the file, for the same reason). Now:
-- * a filegroup none of whose files can grow (max_size = 0, growth = 0, or at max_size) is graded on
--   its used share - >= @fg_critical_pct CRITICAL, >= @fg_warning_pct WARNING - as LOG_FILE_SPACE
--   grades a log that cannot grow (85 / 95 %); Azure SQL's recommended alert is data space > 95 %;
-- * a filegroup with a file that can grow keeps the old LOGGING notes (near max_size, nearly full);
--   the volume it grows on is STORAGE_DISK_FREE_SPACE's and STORAGE_DAYS_TO_FULL's.
-- Each file is still one row (its history and the size charts read it); the message names its
-- filegroup, the filegroup's used share, and whether the filegroup and the file can grow.
DECLARE @fg_warning_pct int = 85;
DECLARE @fg_critical_pct int = 95;

IF OBJECT_ID('tempdb..#metrics') IS NOT NULL
    DROP TABLE #metrics;

CREATE TABLE #metrics
(
    metric_item varchar(256),
    metric_value varchar(32),
    metric_unit varchar(32),
    status varchar(32),
    message varchar(max)
);

-- sys.fn_hadr_is_primary_replica does not exist before SQL Server 2012 SP1, and this variant is
-- selected from major_version 11 - which also admits 2012 RTM. A missing scalar function is a
-- BIND error, not a run-time one, so the whole file failed to compile and the metric returned
-- nothing at all on 192.0.2.12 (11.0.2100.60). Resolving the call through dynamic SQL means
-- it is only ever compiled on an instance that has it; everywhere else the set is simply empty,
-- which is the correct answer for an instance that cannot have an Availability Group replica.
--
-- Explicit COLLATE: the table variable takes the *database* collation while sys.databases.name
-- takes the *instance* collation, and on a server where they differ the join raises a collation
-- conflict instead of filtering.
DECLARE @ag_secondary TABLE (db_name nvarchar(128) COLLATE DATABASE_DEFAULT PRIMARY KEY);
IF OBJECT_ID('sys.fn_hadr_is_primary_replica') IS NOT NULL
    INSERT INTO @ag_secondary (db_name)
    EXEC sys.sp_executesql
        N'SELECT name COLLATE DATABASE_DEFAULT FROM sys.databases
          WHERE sys.fn_hadr_is_primary_replica(name) = 0;';

DECLARE @sql nvarchar(max) = N'';

SELECT @sql = @sql + N'
USE ' + QUOTENAME(d.name) + N';

;WITH f AS
(
    SELECT
        mf.name,
        mf.data_space_id,
        mf.size,
        mf.max_size,
        mf.growth,
        mf.is_percent_growth,
        CAST(FILEPROPERTY(mf.name, ''SpaceUsed'') AS decimal(19,2)) AS used_pages,
        CASE
            WHEN mf.max_size = 0 OR mf.growth = 0 THEN 0
            WHEN mf.max_size > 0 AND mf.size >= mf.max_size THEN 0
            ELSE 1
        END AS can_grow
    FROM sys.database_files AS mf
    WHERE mf.type_desc = ''ROWS''
),
fg AS
(
    SELECT
        data_space_id,
        SUM(CAST(size AS decimal(19,2))) AS fg_pages,
        SUM(used_pages) AS fg_used_pages,
        MAX(can_grow) AS fg_can_grow
    FROM f
    GROUP BY data_space_id
)
INSERT INTO #metrics
(
    metric_item,
    metric_value,
    metric_unit,
    status,
    message
)
SELECT
    CAST(CONCAT(DB_NAME() COLLATE DATABASE_DEFAULT, '':'', f.name COLLATE DATABASE_DEFAULT) AS varchar(256)) AS metric_item,

    CAST(CAST(x.used_pct AS decimal(10,2)) AS varchar(32)) AS metric_value,

    ''pct'' AS metric_unit,

    CASE
        -- No file of the filegroup can grow: its used share is what 1105 waits for.
        WHEN g.fg_can_grow = 0 AND x.fg_used_pct >= @fg_critical_pct THEN ''CRITICAL''
        WHEN g.fg_can_grow = 0 AND x.fg_used_pct >= @fg_warning_pct THEN ''WARNING''
        WHEN g.fg_can_grow = 0 THEN ''OK''

        -- The filegroup can grow: notes, not alarms.
        WHEN f.max_size > 0
             AND ((f.max_size - f.size) / 128.0) < 1024
        THEN ''LOGGING''

        WHEN x.used_pct >= 95
             AND x.free_mb < 128
        THEN ''LOGGING''

        WHEN x.used_pct >= 90
             AND x.free_mb < 512
        THEN ''LOGGING''

        ELSE ''OK''
    END AS status,

    CONCAT(
        ''database='', DB_NAME() COLLATE DATABASE_DEFAULT,
        '', file='', f.name COLLATE DATABASE_DEFAULT,
        '', used_pct='', CAST(CAST(x.used_pct AS decimal(10,2)) AS varchar(32)),
        '', size_mb='', CAST(CAST(x.size_mb AS decimal(19,2)) AS varchar(32)),
        '', free_mb='', CAST(CAST(x.free_mb AS decimal(19,2)) AS varchar(32)),
        '', growth_mb='',
            CASE
                WHEN f.is_percent_growth = 1 THEN CONCAT(f.growth, ''%'')
                ELSE CAST(CAST(f.growth / 128.0 AS decimal(19,2)) AS varchar(32))
            END,
        '', is_percent_growth='', f.is_percent_growth,
        '', max_size_mb='',
            CASE
                WHEN f.max_size = -1 THEN ''UNLIMITED''
                WHEN f.max_size = 0 THEN ''NO_GROWTH''
                ELSE CAST(CAST(f.max_size / 128.0 AS decimal(19,2)) AS varchar(32))
            END,
        '', filegroup='', ISNULL(REPLACE(FILEGROUP_NAME(f.data_space_id), '','', '' ''), ''?''),
        '', filegroup_used_pct='', CAST(CAST(x.fg_used_pct AS decimal(10,2)) AS varchar(32)),
        '', filegroup_can_grow='', g.fg_can_grow,
        '', file_can_grow='', f.can_grow
    ) AS message
FROM f
INNER JOIN fg AS g
    ON g.data_space_id = f.data_space_id
CROSS APPLY
(
    SELECT
        f.size / 128.0 AS size_mb,
        (f.size - f.used_pages) / 128.0 AS free_mb,
        (f.used_pages / NULLIF(f.size, 0)) * 100 AS used_pct,
        (g.fg_used_pages / NULLIF(g.fg_pages, 0)) * 100 AS fg_used_pct
) AS x;
'
FROM sys.databases AS d
WHERE d.database_id > 4
  AND d.state = 0
  AND d.is_read_only = 0
  -- Skip Availability Group secondary-replica databases: a non-readable secondary rejects
  -- queries (error 976) and would fail the whole batch. NULL = not in an AG, 1 = local primary
  -- (the primary reports these files); 0 = secondary -> excluded.
  AND HAS_DBACCESS(d.name) = 1
  AND NOT EXISTS (SELECT 1 FROM @ag_secondary AS s
                  WHERE s.db_name = d.name COLLATE DATABASE_DEFAULT);

-- One USE of a database the login may not enter raises error 916 and ends the batch: the metric was empty for every
-- database of the instance. Such a database is left out of the batch and named by a row of its own, with no figure.
INSERT INTO #metrics (metric_item, metric_value, metric_unit, status, message)
SELECT
    CAST(d.name COLLATE DATABASE_DEFAULT AS varchar(256)), NULL, 'pct', 'LOGGING',
    'database=' + CAST(d.name COLLATE DATABASE_DEFAULT AS varchar(256)) + ', not_read=the login may not enter this database'
FROM sys.databases AS d
WHERE d.database_id > 4
  AND d.state = 0
  AND d.is_read_only = 0
  AND ISNULL(HAS_DBACCESS(d.name), 0) = 0
  AND NOT EXISTS (SELECT 1 FROM @ag_secondary AS s
                  WHERE s.db_name = d.name COLLATE DATABASE_DEFAULT);

EXEC sys.sp_executesql @sql, N'@fg_warning_pct int, @fg_critical_pct int',
    @fg_warning_pct = @fg_warning_pct, @fg_critical_pct = @fg_critical_pct;

IF EXISTS (SELECT 1 FROM #metrics)
BEGIN
    SELECT *
    FROM #metrics
    ORDER BY TRY_CAST(metric_value AS decimal(10,2)) DESC;
END
ELSE
BEGIN
    SELECT
        'server' AS metric_item,
        '0' AS metric_value,
        'pct' AS metric_unit,
        'OK' AS status,
        'No online writable user database found.' AS message;
END;