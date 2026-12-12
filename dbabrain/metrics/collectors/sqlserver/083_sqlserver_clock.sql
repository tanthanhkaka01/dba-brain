-- INSTANCE_CLOCK (2.1.0, 1.505): the server's clock, read once - the metrics app compares it with
-- the reference time measured around this statement. SYSUTCDATETIME is the host's clock in UTC.
SELECT
    CONVERT(varchar(27), SYSUTCDATETIME(), 121) AS server_utc,
    DATEPART(TZOFFSET, SYSDATETIMEOFFSET()) AS utc_offset_minutes,
    CAST('' AS varchar(128)) AS time_zone;
