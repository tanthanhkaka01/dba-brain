-- INSTANCE_CLOCK (2.1.0, 1.505): the host's clock as the database reads it (SYSTIMESTAMP), in UTC,
-- and the host's offset from UTC (DBTIMEZONE is the database's, often +00:00 whatever the host is).
-- TIMEZONE_MINUTE carries the offset's sign, so -03:30 is -3 * 60 + -30.
SELECT
    TO_CHAR(SYS_EXTRACT_UTC(SYSTIMESTAMP), 'YYYY-MM-DD HH24:MI:SS.FF6') AS server_utc,
    EXTRACT(TIMEZONE_HOUR FROM SYSTIMESTAMP) * 60 + EXTRACT(TIMEZONE_MINUTE FROM SYSTIMESTAMP) AS utc_offset_minutes,
    TO_CHAR(SYSTIMESTAMP, 'TZH:TZM') || ' (database ' || DBTIMEZONE || ')' AS time_zone
FROM dual
