-- SQL_BUILD_SUPPORT (SQL Server, every version): the instance's version past Microsoft's end of
-- extended support, or below the oldest service pack Microsoft still supports for it.
--
-- INSTANCE_STATUS reports the build and nothing compared it. A version out of support gets no security
-- fixes; sp_Blitz check 128 "Unsupported Build", priority 20.
--
-- The dates and builds are configuration, not code: each is a DECLARE stated in metric_definitions.json
-- (sql_settings), so a node corrects or adds one without a new release.
-- * end_of_support_<major> - the end of extended support as yyyymmdd (Microsoft Lifecycle):
--   10 = 2008 / 2008 R2 2019-07-09, 11 = 2012 2022-07-12, 12 = 2014 2024-07-09, 13 = 2016 2026-07-14,
--   14 = 2017 2027-10-12, 15 = 2019 2030-01-08, 16 = 2022 2033-01-11, 17 = 2025 2036-01-06. 0 = not stated
--   (any newer major): the row says so instead of guessing. Extended Security Updates bought for an old
--   version are not visible from the instance; a node that has them moves the date in its own JSON.
-- * min_build_<major> - the build (the third part of ProductVersion) of the oldest service pack still
--   supported: 2012 SP4 7001, 2014 SP3 6024, 2016 SP3 6300. From 2017 there are no service packs and
--   no floor (0).
-- * never updated (2.11): from 2017 there is no service pack to be below, and an instance as it came from the installation media was OK. It
--   says RTM, and names no update (ProductUpdateReference): LOGGING, said with the build. No list of builds is needed for that.
-- Grading: past the end of support, or below the floor, WARNING; within @warning_days_before_end of the
-- end LOGGING. The known-bad builds sp_Blitz lists (checks 129 / 157) need a curated list and are not
-- read here.
--
-- container (SQL Server 2019 and later): the engine's own word on whether it runs inside a container - NONE, or LINUX CONTAINER. It is
-- read where the login may (VIEW SERVER STATE) and left out where it may not. The virtual_machine_type beside it is not read: a
-- physical host with the Hyper-V role answers HYPERVISOR as a virtual machine does.
SET NOCOUNT ON;
DECLARE @end_of_support_10 int = 20190709;
DECLARE @end_of_support_11 int = 20220712;
DECLARE @end_of_support_12 int = 20240709;
DECLARE @end_of_support_13 int = 20260714;
DECLARE @end_of_support_14 int = 20271012;
DECLARE @end_of_support_15 int = 20300108;
DECLARE @end_of_support_16 int = 20330111;
DECLARE @end_of_support_17 int = 20360106;
DECLARE @min_build_11 int = 7001;
DECLARE @min_build_12 int = 6024;
DECLARE @min_build_13 int = 6300;
DECLARE @warning_days_before_end int = 180;

DECLARE @version varchar(32), @major int, @build int, @level varchar(32), @update_level varchar(32), @edition varchar(128);
SET @version = CAST(SERVERPROPERTY('ProductVersion') AS varchar(32));
SET @major = CAST(PARSENAME(@version, 4) AS int);
SET @build = CAST(PARSENAME(@version, 2) AS int);
SET @level = CAST(SERVERPROPERTY('ProductLevel') AS varchar(32));
SET @update_level = CAST(SERVERPROPERTY('ProductUpdateLevel') AS varchar(32));
SET @edition = CAST(SERVERPROPERTY('Edition') AS varchar(128));

DECLARE @never_updated bit = CASE WHEN @major >= 14 AND @level = 'RTM' AND SERVERPROPERTY('ProductUpdateReference') IS NULL
                                       AND @update_level IS NULL THEN 1 ELSE 0 END;

DECLARE @end int, @floor int;
SET @end = CASE @major
    WHEN 10 THEN @end_of_support_10 WHEN 11 THEN @end_of_support_11 WHEN 12 THEN @end_of_support_12
    WHEN 13 THEN @end_of_support_13 WHEN 14 THEN @end_of_support_14 WHEN 15 THEN @end_of_support_15
    WHEN 16 THEN @end_of_support_16 WHEN 17 THEN @end_of_support_17 ELSE 0 END;
SET @floor = CASE @major WHEN 11 THEN @min_build_11 WHEN 12 THEN @min_build_12 WHEN 13 THEN @min_build_13 ELSE 0 END;

DECLARE @end_date datetime, @days_left int;
IF @end > 0
BEGIN
    SET @end_date = CONVERT(datetime, CAST(@end AS char(8)), 112);
    SET @days_left = DATEDIFF(day, GETDATE(), @end_date);
END

DECLARE @container nvarchar(60);
IF EXISTS (SELECT 1 FROM sys.all_columns WHERE object_id = OBJECT_ID('sys.dm_os_sys_info') AND name = 'container_type_desc')
BEGIN
BEGIN TRY
    EXEC sys.sp_executesql N'SELECT @said = container_type_desc FROM sys.dm_os_sys_info', N'@said nvarchar(60) OUTPUT', @said = @container OUTPUT;
END TRY
BEGIN CATCH
    SET @container = NULL;
END CATCH
END

SELECT
    CAST('build' AS varchar(256)) AS metric_item,
    CAST(ISNULL(@version, 'unknown') AS varchar(32)) AS metric_value,
    CAST('version' AS varchar(32)) AS metric_unit,
    CAST(CASE
        WHEN @end > 0 AND @days_left < 0 THEN 'WARNING'
        WHEN @floor > 0 AND @build < @floor THEN 'WARNING'
        WHEN @end > 0 AND @days_left <= @warning_days_before_end THEN 'LOGGING'
        WHEN @never_updated = 1 THEN 'LOGGING'
        ELSE 'OK'
    END AS varchar(16)) AS status,
    CAST('product_version=' + ISNULL(@version, 'unknown')
        + ', major=' + ISNULL(CAST(@major AS varchar(10)), 'unknown')
        + ', product_level=' + ISNULL(@level, 'N/A')
        + ', update_level=' + ISNULL(@update_level, 'N/A')
        + ', edition=' + ISNULL(REPLACE(@edition, ',', ' '), 'N/A')
        + ', end_of_support=' + CASE WHEN @end > 0 THEN CONVERT(varchar(10), @end_date, 120)
                                     ELSE 'not stated (sql_settings end_of_support_' + ISNULL(CAST(@major AS varchar(10)), '?') + ')' END
        + ', days_to_end_of_support=' + ISNULL(CAST(@days_left AS varchar(10)), 'N/A')
        + ', min_supported_build=' + CASE WHEN @floor > 0 THEN CAST(@floor AS varchar(10)) ELSE 'none' END
        + CASE
            WHEN @end > 0 AND @days_left < 0 THEN ', finding=past the end of extended support'
            WHEN @floor > 0 AND @build < @floor THEN ', finding=below the oldest supported service pack'
            WHEN @end > 0 AND @days_left <= @warning_days_before_end THEN ', finding=extended support ends within '
                 + CAST(@warning_days_before_end AS varchar(10)) + ' days'
            WHEN @never_updated = 1 THEN ', finding=never updated: the build of the installation media, without a cumulative update or a security update'
            ELSE '' END
        AS varchar(1000)) AS message
UNION ALL
SELECT 'container', CAST(@container AS varchar(32)), 'text', 'OK', CAST('container=' + @container AS varchar(1000))
WHERE @container IS NOT NULL;
