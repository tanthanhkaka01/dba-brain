-- DATABASE_FILE_INVENTORY (SQL Server): every physical file of the instance - the data, log and filestream files of every
-- database, the system ones and tempdb among them - with its size, what of it is used, how it grows and how far.
--
-- A list, and it grades nothing: whether a filegroup or a log is filling is STORAGE_DATA_FILE_SPACE's and LOG_FILE_SPACE's.
-- The server page prints it as one table. No metric said where a file is: those two name it by its logical name.
--
-- The files are read from sys.master_files, which lists them for a database that is offline or that the login may not enter
-- too. What of a file is used is only answered inside its database (FILEPROPERTY), so each database is entered by itself:
-- one that cannot be costs its own files that figure, says why, and takes nothing from the others. Inside, the size is read
-- again: tempdb's in master_files is the one it starts with, not the one it has.
--
-- One line a fact, " | " between them and the path last: a name and a path may hold a comma.
SET NOCOUNT ON;

IF OBJECT_ID('tempdb..#files') IS NOT NULL
    DROP TABLE #files;

CREATE TABLE #files
(
    database_id int NOT NULL,
    file_id int NOT NULL,
    database_name nvarchar(128) COLLATE DATABASE_DEFAULT NOT NULL,
    name nvarchar(128) COLLATE DATABASE_DEFAULT NOT NULL,
    type_desc nvarchar(60) COLLATE DATABASE_DEFAULT NOT NULL,
    filegroup_name nvarchar(128) COLLATE DATABASE_DEFAULT NULL,
    size_pages bigint NULL,
    used_pages bigint NULL,
    growth int NOT NULL,
    is_percent_growth bit NOT NULL,
    max_size int NOT NULL,
    state_desc nvarchar(60) COLLATE DATABASE_DEFAULT NULL,
    is_read_only bit NOT NULL,
    physical_name nvarchar(260) COLLATE DATABASE_DEFAULT NOT NULL,
    unread nvarchar(400) COLLATE DATABASE_DEFAULT NULL
);

INSERT INTO #files (database_id, file_id, database_name, name, type_desc, size_pages, growth, is_percent_growth, max_size,
                    state_desc, is_read_only, physical_name, unread)
SELECT mf.database_id, mf.file_id, d.name, mf.name, mf.type_desc, mf.size, mf.growth, mf.is_percent_growth, mf.max_size,
       mf.state_desc, CASE WHEN d.is_read_only = 1 THEN 1 ELSE mf.is_read_only END, mf.physical_name,
       CASE WHEN d.state <> 0 THEN N'the database is ' + LOWER(d.state_desc)
            WHEN ISNULL(HAS_DBACCESS(d.name), 0) = 0 THEN N'the login may not enter the database'
       END
FROM sys.master_files AS mf
JOIN sys.databases AS d
    ON d.database_id = mf.database_id;

DECLARE @database nvarchar(128), @sql nvarchar(max);
DECLARE databases_to_enter CURSOR LOCAL FAST_FORWARD FOR
    SELECT DISTINCT database_name FROM #files WHERE unread IS NULL;
OPEN databases_to_enter;
FETCH NEXT FROM databases_to_enter INTO @database;
WHILE @@FETCH_STATUS = 0
BEGIN
    SET @sql = N'USE ' + QUOTENAME(@database) + N';
        UPDATE f
        SET size_pages = df.size,
            used_pages = CAST(FILEPROPERTY(df.name, ''SpaceUsed'') AS bigint),
            filegroup_name = fg.name COLLATE DATABASE_DEFAULT
        FROM #files AS f
        JOIN sys.database_files AS df
            ON df.file_id = f.file_id
        LEFT JOIN sys.filegroups AS fg
            ON fg.data_space_id = df.data_space_id
        WHERE f.database_id = DB_ID();';
    BEGIN TRY
        EXEC (@sql);
    END TRY
    BEGIN CATCH
        UPDATE #files SET unread = LEFT(REPLACE(ERROR_MESSAGE(), N' | ', N' '), 400) WHERE database_name = @database;
    END CATCH;
    FETCH NEXT FROM databases_to_enter INTO @database;
END;
CLOSE databases_to_enter;
DEALLOCATE databases_to_enter;

SELECT
    CAST(database_name + N':' + name AS nvarchar(256)) AS metric_item,
    CAST(CAST(size_pages / 128.0 AS decimal(19, 2)) AS varchar(32)) AS metric_value,
    'MB' AS metric_unit,
    'LOGGING' AS status,
    N'kind=' + CASE type_desc WHEN N'ROWS' THEN N'data' ELSE LOWER(type_desc) END
        + N' | database=' + database_name
        + N' | file=' + name
        + ISNULL(N' | group=' + filegroup_name, N'')
        + ISNULL(N' | size_mb=' + CAST(CAST(size_pages / 128.0 AS decimal(19, 2)) AS nvarchar(32)), N'')
        + ISNULL(N' | used_mb=' + CAST(CAST(used_pages / 128.0 AS decimal(19, 2)) AS nvarchar(32)), N'')
        + N' | growth=' + CASE
            WHEN growth = 0 THEN N'none'
            WHEN is_percent_growth = 1 THEN CAST(growth AS nvarchar(12)) + N'%'
            ELSE CAST(CAST(growth / 128.0 AS decimal(19, 2)) AS nvarchar(32)) + N' MB'
        END
        -- 0 is a file that may not grow at all; -1 one that grows until its volume is full.
        + N' | max_mb=' + CASE
            WHEN growth = 0 OR max_size = 0 THEN N'none'
            WHEN max_size = -1 THEN N'unlimited'
            ELSE CAST(CAST(max_size / 128.0 AS decimal(19, 2)) AS nvarchar(32))
        END
        + N' | state=' + LOWER(ISNULL(state_desc, N'?'))
        + N' | read_only=' + CASE WHEN is_read_only = 1 THEN N'yes' ELSE N'no' END
        + ISNULL(N' | used_unread=' + unread, N'')
        + N' | path=' + physical_name AS message
FROM #files
ORDER BY database_name, type_desc DESC, file_id;

DROP TABLE #files;
