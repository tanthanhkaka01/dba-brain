-- TRANSACTION_PREPARED_IN_DOUBT (Oracle, 8i to 26ai) - a distributed transaction left in doubt.
--
-- A transaction over a database link (or XA) commits in two phases. When the link, the other
-- database or the coordinator fails between them, the transaction is "in doubt": the rows it
-- changed stay locked (ORA-01591 "lock held by in-doubt distributed transaction" for anyone who
-- touches them) until the RECO process reaches the other side, or a DBA decides with COMMIT FORCE /
-- ROLLBACK FORCE. dba_2pc_pending lists them; every Oracle checklist reads it.
--
-- A row an in-doubt transaction, its age since it failed (fail_time): one still holding its locks
-- (collecting, prepared) is WARNING from 300 seconds - RECO retries on its own and usually wins in
-- seconds - and CRITICAL from 3600. One already forced (forced commit / forced rollback) holds nothing
-- and is OK, named so it is purged (DBMS_TRANSACTION.PURGE_LOST_DB_ENTRY). One summary row always.
--
-- No WITH clause and DECODE rather than CASE, so the same file runs on 8i. The two limits are the
-- numbers 300 and 3600 below; change both places together.
SELECT
    'in_doubt :: ' || p.local_tran_id AS metric_item,
    TO_CHAR(ROUND((SYSDATE - NVL(p.fail_time, SYSDATE)) * 86400)) AS metric_value,
    'seconds' AS metric_unit,
    DECODE(LOWER(p.state), 'forced commit', 'OK', 'forced rollback', 'OK',
        DECODE(SIGN(ROUND((SYSDATE - NVL(p.fail_time, SYSDATE)) * 86400) - 3600), -1,
            DECODE(SIGN(ROUND((SYSDATE - NVL(p.fail_time, SYSDATE)) * 86400) - 300), -1, 'OK', 'WARNING'),
            'CRITICAL')) AS status,
    'local_tran_id=' || p.local_tran_id
        || ', global_tran_id=' || SUBSTR(p.global_tran_id, 1, 120)
        || ', state=' || p.state
        || ', mixed=' || p.mixed
        || ', fail_time=' || TO_CHAR(p.fail_time, 'YYYY-MM-DD HH24:MI:SS')
        || ', retry_time=' || TO_CHAR(p.retry_time, 'YYYY-MM-DD HH24:MI:SS')
        || ', host=' || p.host || ', db_user=' || p.db_user
        || ', warn_at=300, critical_at=3600'
        || DECODE(LOWER(p.state), 'forced commit', '. Forced already: purge the entry.',
                  'forced rollback', '. Forced already: purge the entry.',
                  '. Its rows stay locked (ORA-01591) until RECO resolves it or a DBA forces it.') AS message
FROM dba_2pc_pending p
UNION ALL
SELECT
    'in_doubt_transactions' AS metric_item,
    TO_CHAR(COUNT(*)) AS metric_value,
    'count' AS metric_unit,
    'OK' AS status,
    'in_doubt=' || TO_CHAR(COUNT(*)) AS message
FROM dba_2pc_pending;
