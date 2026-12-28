-- LOCK_BLOCKING_SESSIONS (MySQL 5.x, MariaDB): who waits for an InnoDB row lock, behind whom, and for how long.
--
-- MySQL 8.0 took information_schema.innodb_lock_waits away: 009_mysql_blocking_sessions_8.sql reads it there.
--
-- trx_wait_started is in the server's own time zone and NOW() in the session's, so a login whose time_zone is another read
-- a wait hours too long or below zero (2.10.0). Now is asked in the server's zone: UTC turned to SYSTEM, which needs no
-- time zone tables. A metadata lock is not in here: it shows as a session's state.
SELECT
    CAST(CONCAT(r.trx_mysql_thread_id, ' waiting for ', b.trx_mysql_thread_id) AS CHAR(256)) AS metric_item,
    CAST(TIMESTAMPDIFF(SECOND, r.trx_wait_started, CONVERT_TZ(UTC_TIMESTAMP(), '+00:00', 'SYSTEM')) AS CHAR(32)) AS metric_value,
    CAST('seconds' AS CHAR(32)) AS metric_unit,
    CASE
        WHEN TIMESTAMPDIFF(SECOND, r.trx_wait_started, CONVERT_TZ(UTC_TIMESTAMP(), '+00:00', 'SYSTEM')) >= 300 THEN 'CRITICAL'
        ELSE 'WARNING'
    END AS status,
    CONCAT(
        'waiting_thread=', r.trx_mysql_thread_id,
        ', blocking_thread=', b.trx_mysql_thread_id,
        ', wait_seconds=', TIMESTAMPDIFF(SECOND, r.trx_wait_started, CONVERT_TZ(UTC_TIMESTAMP(), '+00:00', 'SYSTEM'))
    ) AS message
FROM information_schema.innodb_lock_waits w
JOIN information_schema.innodb_trx b
    ON b.trx_id = w.blocking_trx_id
JOIN information_schema.innodb_trx r
    ON r.trx_id = w.requesting_trx_id
ORDER BY r.trx_wait_started;
