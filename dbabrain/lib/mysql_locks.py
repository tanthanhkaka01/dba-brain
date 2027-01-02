"""Who waits for an InnoDB row lock behind whom, asked so that the question holds nobody up.

``sys.innodb_lock_waits`` answers it on MySQL 5.7 and MariaDB from tables that hold the waits alone. On MySQL 8.0 and later the same view
reads ``performance_schema.data_locks``, every row lock of every transaction, and until 8.0.40 and 8.4.3 InnoDB lists them under
the one mutex that every new lock needs: asked on a server where one transaction has locked ten million rows, it stops the others.

So there the question starts at the transactions that wait (``innodb_trx``, state ``LOCK WAIT``) and goes to
``performance_schema.data_lock_waits`` and ``data_locks`` by their keys, a transaction and a lock at a time. No one waiting, neither is read.
"""

from __future__ import annotations

from typing import Any

__all__ = ["HAS_DATA_LOCK_WAITS", "SYS_VIEW", "WAITS_BY_KEY", "has_data_lock_waits"]

#: One row, ``n`` 1 on a server that has the table (MySQL 8.0.1 and later).
HAS_DATA_LOCK_WAITS = ("SELECT COUNT(*) AS n FROM information_schema.tables "
                       "WHERE table_schema = 'performance_schema' AND table_name = 'data_lock_waits'")


def has_data_lock_waits(value: Any) -> bool:
    """What :data:`HAS_DATA_LOCK_WAITS` answered."""
    return str(value or "0").strip() not in ("0", "")


#: The three things ``trace-session`` asks of one transaction ``t`` of ``innodb_trx``: whom it waits for, who waits for it, and whether any does.
SYS_VIEW = {
    "blocking_session_id": "(SELECT w.blocking_pid FROM sys.innodb_lock_waits w WHERE w.waiting_pid = t.trx_mysql_thread_id\n         LIMIT 1)",
    "blocked_session_ids": "(SELECT GROUP_CONCAT(w.waiting_pid ORDER BY w.waiting_pid) FROM sys.innodb_lock_waits w\n"
                           "         WHERE w.blocking_pid = t.trx_mysql_thread_id)",
    "blocks": "EXISTS (SELECT 1 FROM sys.innodb_lock_waits w WHERE w.blocking_pid = t.trx_mysql_thread_id)",
}
WAITS_BY_KEY = {
    "blocking_session_id": "(SELECT b.trx_mysql_thread_id FROM performance_schema.data_lock_waits w\n"
                           "          JOIN information_schema.innodb_trx b ON b.trx_id = w.blocking_engine_transaction_id\n"
                           "         WHERE w.requesting_engine_transaction_id = t.trx_id LIMIT 1)",
    "blocked_session_ids": "(SELECT GROUP_CONCAT(DISTINCT r.trx_mysql_thread_id ORDER BY r.trx_mysql_thread_id)\n"
                           "          FROM performance_schema.data_lock_waits w\n"
                           "          JOIN information_schema.innodb_trx r ON r.trx_id = w.requesting_engine_transaction_id\n"
                           "         WHERE w.blocking_engine_transaction_id = t.trx_id)",
    "blocks": "EXISTS (SELECT 1 FROM performance_schema.data_lock_waits w WHERE w.blocking_engine_transaction_id = t.trx_id)",
}
