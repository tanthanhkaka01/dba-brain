-- SQL_MEMORY_CONFIG (SQL Server): is max server memory set so the operating system keeps some? The
-- first line of every SQL Server checklist (Glenn Berry's, sp_Blitz's): left at its default
-- 2147483647 MB, or set close to the RAM, the buffer pool grows until Windows (or Linux) pages - the
-- OS, the agent, backups and the antivirus starve, the server crawls and SQL Server reads it as
-- memory pressure. The inventory report printed "uncapped"; nothing graded it.
--
--   max_server_memory      WARNING when the RAM left to everything else (total physical memory
--                          less max server memory) is under the larger of 2 GB and 10 % of the RAM
--                          (the DECLAREs below); uncapped reads as none left. Its value is the
--                          setting in MB; the RAM, what is left and the memory state in the message.
--   memory_model           LOCK_PAGES / LARGE_PAGES / CONVENTIONAL (2016 SP1 and later): reported -
--                          locked pages keep the buffer pool from being paged out.
--   instant_file_init      Y / N (2012 SP4 / 2016 SP1 and later): reported - without it every data
--                          file growth and restore writes zeros first. The engine's service is
--                          "SQL Server (<instance>)" on Windows, "MSSQLSERVER" on Linux.
-- The rule is an alarm for a dangerous setting, not a tuning target, and the message says which rule it
-- applied (2.1.0): Microsoft's starting point for max server memory is the RAM less the thread stacks
-- less about 25 % ("Server memory configuration options") - looser settings than that pass here,
-- settings that starve the OS do not. One instance's view: two instances on one host each read the
-- whole RAM, and their sum is the operator's to add. sys.dm_os_sys_memory is 2008 and later; the newer
-- columns are read through dynamic SQL in TRY / CATCH, so one file runs on every version: 207 (no such column) and 208 (no
-- such view) are the version's, and any other error is said as what it is.
SET NOCOUNT ON;

DECLARE @min_os_mb int = 2048;           -- the OS keeps at least this much ...
DECLARE @min_os_percent int = 10;        -- ... or this share of the RAM, whichever is larger
DECLARE @physical_mb bigint, @available_mb bigint, @state nvarchar(256);
DECLARE @max_mb bigint, @min_mb bigint, @needed_mb bigint, @left_mb bigint;
DECLARE @model nvarchar(64) = NULL, @ifi nvarchar(64) = NULL;   -- not nvarchar(1): ISNULL takes the first argument's type, and cut "n/a" to "n"
DECLARE @model_why nvarchar(400) = N'not reported before 2016 SP1', @ifi_why nvarchar(400) = N'not reported before 2012 SP4 / 2016 SP1';

SELECT @physical_mb = total_physical_memory_kb / 1024,
       @available_mb = available_physical_memory_kb / 1024,
       @state = system_memory_state_desc
FROM sys.dm_os_sys_memory;
SELECT @max_mb = CAST(value_in_use AS bigint) FROM sys.configurations WHERE name = 'max server memory (MB)';
SELECT @min_mb = CAST(value_in_use AS bigint) FROM sys.configurations WHERE name = 'min server memory (MB)';

SET @needed_mb = CASE WHEN @physical_mb * @min_os_percent / 100 > @min_os_mb
                      THEN @physical_mb * @min_os_percent / 100 ELSE @min_os_mb END;
SET @left_mb = CASE WHEN @max_mb >= @physical_mb THEN 0 ELSE @physical_mb - @max_mb END;

BEGIN TRY
    EXEC sp_executesql N'SELECT @m = sql_memory_model_desc FROM sys.dm_os_sys_info;',
                       N'@m nvarchar(60) OUTPUT', @m = @model OUTPUT;
END TRY
BEGIN CATCH
    IF ERROR_NUMBER() NOT IN (207, 208) SET @model_why = N'not read: ' + LEFT(ERROR_MESSAGE(), 300);
END CATCH;
BEGIN TRY
    EXEC sp_executesql N'SELECT TOP (1) @f = instant_file_initialization_enabled FROM sys.dm_server_services
                         WHERE servicename LIKE N''SQL Server (%'' OR servicename = N''MSSQLSERVER'';',
                       N'@f nvarchar(1) OUTPUT', @f = @ifi OUTPUT;
END TRY
BEGIN CATCH
    IF ERROR_NUMBER() NOT IN (207, 208) SET @ifi_why = N'not read: ' + LEFT(ERROR_MESSAGE(), 300);
END CATCH;

SELECT
    CAST('max_server_memory' AS varchar(64)) AS metric_item,
    CAST(@max_mb AS varchar(32)) AS metric_value,
    CAST('MB' AS varchar(16)) AS metric_unit,
    CAST(CASE WHEN @left_mb < @needed_mb THEN 'WARNING' ELSE 'OK' END AS varchar(16)) AS status,
    CAST('max_server_memory_mb=' + CASE WHEN @max_mb >= 2147483647 THEN 'uncapped' ELSE CAST(@max_mb AS varchar(20)) END +
         ', physical_memory_mb=' + CAST(@physical_mb AS varchar(20)) +
         ', left_to_the_os_mb=' + CAST(@left_mb AS varchar(20)) +
         ', os_needs_at_least_mb=' + CAST(@needed_mb AS varchar(20)) +
         ', min_server_memory_mb=' + CAST(@min_mb AS varchar(20)) +
         ', available_now_mb=' + CAST(@available_mb AS varchar(20)) +
         ', memory_state=' + ISNULL(@state, 'unknown') +
         ', rule=the OS keeps the larger of ' + CAST(@min_os_mb AS varchar(20)) + ' MB and ' +
         CAST(@min_os_percent AS varchar(10)) + ' pct of the RAM - an alarm for a dangerous setting; ' +
         'Microsoft''s tuning start leaves about 25 pct plus thread stacks' AS varchar(1000)) AS message
UNION ALL
SELECT 'memory_model', ISNULL(@model, 'n/a'), 'model', 'OK',
       'sql_memory_model=' + ISNULL(@model, @model_why) + ' (reported, not graded)'
UNION ALL
SELECT 'instant_file_init', ISNULL(@ifi, 'n/a'), 'flag', 'OK',
       'instant_file_initialization=' + ISNULL(@ifi, @ifi_why) + ' (reported, not graded)';
