-- INSTANCE_CLOCK (2.1.0, 1.505), SQL Server 2022 and later: as 083_sqlserver_clock.sql, with the
-- host's time zone by name (CURRENT_TIMEZONE_ID, 2022+).
SELECT
    CONVERT(varchar(27), SYSUTCDATETIME(), 121) AS server_utc,
    DATEPART(TZOFFSET, SYSDATETIMEOFFSET()) AS utc_offset_minutes,
    CAST(CURRENT_TIMEZONE_ID() AS varchar(128)) AS time_zone;
