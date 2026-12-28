-- LOCK_BLOCKING_SESSIONS (MySQL 8.0 and later): who waits for an InnoDB row lock, behind whom, and for how long.
--
-- 8.0 took information_schema.innodb_lock_waits away, so the file of 5.x failed on every server from 8.0 on (2.10.0).
-- performance_schema.data_lock_waits holds the same. It is asked by the transactions that wait and by nothing else: read
-- whole - as sys.innodb_lock_waits does, with data_locks beside it - it holds up the server's other row locks while it
-- lists them. STRAIGHT_JOIN keeps that order: no transaction in LOCK WAIT, no read of it.
--
-- trx_wait_started is in the server's own time zone and NOW() in the session's: now is asked in the server's zone.
-- blocking_thread 0 is a transaction with no session, an XA one prepared or found again after a restart: XA RECOVER names it.
SELECT
    CAST(CONCAT(x.waiting_thread, ' waiting for ', x.blocking_thread) AS CHAR(256)) AS metric_item,
    CAST(x.wait_seconds AS CHAR(32)) AS metric_value,
    CAST('seconds' AS CHAR(32)) AS metric_unit,
    CASE WHEN x.wait_seconds >= 300 THEN 'CRITICAL' ELSE 'WARNING' END AS status,
    CONCAT(
        'waiting_thread=', x.waiting_thread,
        ', blocking_thread=', x.blocking_thread,
        CASE WHEN x.blocking_thread = 0 THEN ' (no session: an XA transaction)' ELSE '' END,
        ', wait_seconds=', x.wait_seconds,
        ', blocker_transaction_seconds=', COALESCE(x.blocker_seconds, 'unknown')
    ) AS message
FROM
(
    SELECT STRAIGHT_JOIN DISTINCT
        r.trx_mysql_thread_id AS waiting_thread,
        COALESCE(b.trx_mysql_thread_id, 0) AS blocking_thread,
        TIMESTAMPDIFF(SECOND, r.trx_wait_started, CONVERT_TZ(UTC_TIMESTAMP(), '+00:00', 'SYSTEM')) AS wait_seconds,
        TIMESTAMPDIFF(SECOND, b.trx_started, CONVERT_TZ(UTC_TIMESTAMP(), '+00:00', 'SYSTEM')) AS blocker_seconds
    FROM information_schema.innodb_trx AS r
    JOIN performance_schema.data_lock_waits AS w
        ON w.requesting_engine_transaction_id = r.trx_id
    LEFT JOIN information_schema.innodb_trx AS b
        ON b.trx_id = w.blocking_engine_transaction_id
    WHERE r.trx_state = 'LOCK WAIT'
) AS x
ORDER BY x.wait_seconds DESC, x.waiting_thread;
