-- INSTANCE_CLOCK (2.1.0, 1.505): the server's clock in UTC and its offset from UTC.
SELECT
    DATE_FORMAT(UTC_TIMESTAMP(6), '%Y-%m-%d %H:%i:%s.%f') AS server_utc,
    TIMESTAMPDIFF(MINUTE, UTC_TIMESTAMP(), NOW()) AS utc_offset_minutes,
    CONCAT(@@system_time_zone, ' / ', @@time_zone) AS time_zone;
