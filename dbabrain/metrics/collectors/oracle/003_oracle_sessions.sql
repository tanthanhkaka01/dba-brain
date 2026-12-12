SELECT
    CAST('server' AS varchar2(256)) AS metric_item,
    TO_CHAR(COUNT(*)) AS metric_value,
    CAST('sessions' AS varchar2(32)) AS metric_unit,
    -- OK always (2.1.0): a blocked session is LOCK_BLOCKING_SESSIONS' finding, graded there on how
    -- long it has waited. Graded here too it was every blocking episode reported twice, and on any
    -- one-second wait. The count stays in the message.
    CAST('OK' AS varchar2(16)) AS status,
    'active_sessions=' || TO_CHAR(SUM(CASE WHEN status = 'ACTIVE' THEN 1 ELSE 0 END)) ||
        ', user_sessions=' || TO_CHAR(COUNT(*)) ||
        ', blocked_sessions=' || TO_CHAR(SUM(CASE WHEN blocking_session IS NOT NULL THEN 1 ELSE 0 END)) AS message
FROM v$session
WHERE type = 'USER';
