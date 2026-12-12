-- INSTANCE_CLOCK (2.1.0, 1.505): the server's clock - clock_timestamp(), not now(), which is the
-- transaction's start - and the session's zone, which is the server's TimeZone setting.
SELECT
    to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS.US') AS server_utc,
    (EXTRACT(TIMEZONE FROM clock_timestamp()) / 60)::integer AS utc_offset_minutes,
    current_setting('TimeZone') AS time_zone;
