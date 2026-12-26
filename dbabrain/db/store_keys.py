"""The foreign keys a PostgreSQL store's tables carry beyond the ones each ``CREATE TABLE`` was born with.

The rule: *every table of the store has a primary key, and a foreign key between the tables that belong
together (run -> result, job -> run ...); see whether that is so.* Every table had its primary key
already (2.0.0, ``archive_keys``); these sixteen links did not, though each column only ever held an id
of its parent. On 2026-12-10 the thirteen outside the metric tables were counted on the live store -
from 8 to 102,254 ids each, none pointing at nothing - and the metric results of the last 14,164 runs
all had their run. Without the key the store did not say so: a reader could not tell a result's run was
its run, and a writer that wrote a wrong id was never stopped.

A seventeenth, read again on 2026-12-11 over every ``*_id`` column with neither key: a backup
certificate sealed again under a new passphrase names the row that replaced it (``replaced_by``), as a
repository key does. The rest of those columns are left without a key on purpose: an id of the
configuration (``server_id``, ``backup_id``, ``sql_id``, ``policy_id``), of Telegram or Anthropic, one
read as more than one kind (``source_id``, ``by_run_id``), or a ``job_run_id`` - ``job_runs`` ages out
into its archive, and a key there would stop the sweep.

Each key is added to a PostgreSQL store by :func:`hold_foreign_keys`, which every store that owns one
of the two tables calls from its ``initialize``: a key whose other table belongs to a store not built
yet is left to that store, which adds it when it is. A SQLite store does not carry them - SQLite
cannot add a constraint to a table once made, and the SQLite store is the alternative backend, not
the estate's.

Each is added ``NOT VALID``: every insert and update from then on is checked, and the rows already
there are not read - ``metric_results`` is 27 million rows and its archive 56 million, and proving
them reads the whole child. ``ALTER TABLE <table> VALIDATE CONSTRAINT <name>`` does that later, in a
quiet hour; it lets reads and writes go on while it reads.

**Left without a key, on purpose:**

* ``*.job_run_id`` (``backup_runs``, ``restore_runs``, ``backup_files``,
  ``app_command_requests_history``): a run's ``log_id`` is in ``job_runs`` while it is recent and in
  ``job_runs_history`` after (``store_job_runs`` moves the row), so no one table holds every id.
* ``server_id``, ``target_id``, ``sql_id``, ``policy_id``, ``command_id``: their parent is the
  configuration (``data/*.json``), not a table.
* Telegram's ``chat_id``, ``user_id``, ``message_id``, ``update_id`` and ``backup_file_checks.by_run_id``:
  ids in another system, or text naming one of several kinds of run.

Nothing in the code deletes a row of a parent here (``metric_runs``, ``restore_runs``, ``backup_files``,
``repository_keys``, ``telegram_*``); only ``metric_results`` and ``target_health`` - children - are
taken out, by the move into their history, which names the same run. **So ``metric_runs`` has no history of its own**: a run
that moved would leave the archive's rows naming nothing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable


@dataclass(frozen=True)
class ForeignKey:
    name: str
    table: str
    column: str
    parent: str
    parent_column: str

    def table_constraint(self) -> str:
        """The clause a SQLite ``CREATE TABLE`` carries it as (:func:`with_sqlite_keys`)."""
        return (f"CONSTRAINT {self.name} FOREIGN KEY ({self.column}) "
                f"REFERENCES {self.parent} ({self.parent_column})")

    def add_sql(self) -> str:
        return (f"ALTER TABLE {self.table} ADD CONSTRAINT {self.name} FOREIGN KEY ({self.column}) "
                f"REFERENCES {self.parent} ({self.parent_column}) NOT VALID")


FOREIGN_KEYS: tuple[ForeignKey, ...] = (
    # A metric run and what it wrote. The runs are never deleted; the results move to the archive.
    ForeignKey("fk_metric_results_run", "metric_results", "run_id", "metric_runs", "run_id"),
    ForeignKey("fk_metric_results_archive_run", "metric_results_archive", "run_id", "metric_runs", "run_id"),
    ForeignKey("fk_target_health_run", "target_health", "run_id", "metric_runs", "run_id"),
    ForeignKey("fk_target_health_history_run", "target_health_history", "run_id", "metric_runs", "run_id"),
    # A backup file and the restore that last used it / the offload run that put it in the repository.
    ForeignKey("fk_backup_files_last_restore_run", "backup_files", "last_restore_run_id",
               "restore_runs", "restore_run_id"),
    ForeignKey("fk_backup_files_offload_run", "backup_files", "offload_run_id", "restore_runs", "restore_run_id"),
    # A repository key, what it encrypted, and the key that replaced it.
    ForeignKey("fk_repository_keys_replaced_by", "repository_keys", "replaced_by", "repository_keys", "key_id"),
    ForeignKey("fk_repository_encrypted_files_key", "repository_encrypted_files", "key_id",
               "repository_keys", "key_id"),
    ForeignKey("fk_repository_encrypted_rows_key", "repository_encrypted_rows", "key_id", "repository_keys", "key_id"),
    ForeignKey("fk_repository_encrypted_files_file", "repository_encrypted_files", "file_id",
               "backup_files", "file_id"),
    ForeignKey("fk_repository_encrypted_rows_file", "repository_encrypted_rows", "file_id",
               "backup_files", "file_id"),
    # A report and the Telegram message that sent it.
    ForeignKey("fk_reports_send_message", "reports", "telegram_send_message_id",
               "telegram_send_messages", "send_tlgmsg_id"),
    # A conversation, the command that opened it and the message that answered it.
    ForeignKey("fk_telegram_conversation_states_source", "telegram_conversation_states",
               "source_telegram_command_message_id", "telegram_command_messages", "telegram_command_message_id"),
    ForeignKey("fk_telegram_conversation_states_consumed", "telegram_conversation_states",
               "consumed_telegram_message_id", "telegram_messages", "telegram_message_id"),
    ForeignKey("fk_telegram_workflow_steps_prompt", "telegram_workflow_steps", "prompt_send_tlgmsg_id",
               "telegram_send_messages", "send_tlgmsg_id"),
    ForeignKey("fk_telegram_workflow_steps_answer", "telegram_workflow_steps", "answer_telegram_message_id",
               "telegram_messages", "telegram_message_id"),
    # A backup certificate sealed again under a new passphrase and the row that replaced it.
    ForeignKey("fk_backup_certificates_replaced_by", "backup_certificates", "replaced_by",
               "backup_certificates", "certificate_id"),
    # An assistant request and the Telegram message it answers.
    ForeignKey("fk_ai_requests_telegram_message", "ai_requests", "telegram_message_id",
               "telegram_messages", "telegram_message_id"),
)

#: The tables each store builds, as it passes them to :func:`hold_foreign_keys`.
METRIC_TABLES = ("metric_runs", "metric_results", "metric_results_archive", "target_health", "target_health_history")
CATALOG_TABLES = ("backup_files", "restore_runs")
REPOSITORY_TABLES = ("repository_keys", "repository_encrypted_files", "repository_encrypted_rows")
MAIN_TABLES = ("reports", "telegram_send_messages", "telegram_conversation_states", "telegram_command_messages",
               "telegram_messages", "telegram_workflow_steps", "metric_results")
AI_TABLES = ("ai_requests",)
CERTIFICATE_TABLES = ("backup_certificates",)


def _tables(conn: Any) -> set[str]:
    return {row["table_name"] for row in conn.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()").fetchall()}


def _present(conn: Any) -> set[str]:
    return {row["conname"] for row in conn.execute(
        "SELECT k.conname FROM pg_constraint k JOIN pg_namespace n ON n.oid = k.connamespace "
        "WHERE k.contype = 'f' AND n.nspname = current_schema()").fetchall()}


def hold_foreign_keys(conn: Any, tables: Iterable[str]) -> bool:
    """Add to a PostgreSQL store each key touching ``tables`` that it lacks; True when none is left to add.

    A key whose other table is not made yet is skipped: that table's store calls this too, when it
    is built. The ``ALTER`` needs a lock on both tables for an instant, and they are written all the
    time - behind a long read, every insert would queue behind it. So each waits at most five
    seconds, in its own savepoint, and gives up rather than stall the estate: answering False, so
    the caller leaves its schema version where it was and the next process tries again.
    """
    wanted = set(tables)
    exists = _tables(conn)
    present = _present(conn)
    held = True
    for key in FOREIGN_KEYS:
        if key.name in present or not ({key.table, key.parent} & wanted):
            continue
        if key.table not in exists or key.parent not in exists:
            continue
        conn.execute("SAVEPOINT store_foreign_key")
        try:
            conn.execute("SET LOCAL lock_timeout = '5s'")
            conn.execute(key.add_sql())
        except Exception:  # noqa: BLE001 - a lock not had in 5 s; the next process tries again
            conn.execute("ROLLBACK TO SAVEPOINT store_foreign_key")
            held = False
            continue
        conn.execute("RELEASE SAVEPOINT store_foreign_key")
    return held


def not_valid(conn: Any) -> list[dict[str, str]]:
    """Every constraint of the store's schema still ``NOT VALID`` - its name, table, the table's size and its
    definition, smallest table first: what ``db validate-constraints`` offers to prove."""
    rows = conn.execute(
        "SELECT k.conname AS name, c.relname AS table_name, pg_get_constraintdef(k.oid) AS definition, "
        "pg_size_pretty(pg_total_relation_size(c.oid)) AS size FROM pg_constraint k "
        "JOIN pg_class c ON c.oid = k.conrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE NOT k.convalidated AND n.nspname = current_schema() "
        "ORDER BY pg_total_relation_size(c.oid), k.conname").fetchall()
    return [{"name": str(row["name"]), "table": str(row["table_name"]), "size": str(row["size"] or ""),
             "definition": str(row["definition"] or "")} for row in rows]


_CREATE_TABLE = re.compile(r"\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"\[]?(\w+)[\"\]]?\s*\(", re.IGNORECASE)


def _closing_paren(sql: str, start: int) -> int:
    """The index of the ``)`` that closes the ``(`` at ``start - 1``; -1 when there is none. Quotes and
    ``--`` comments are skipped: a CHECK's list holds ``'('`` no more than a comment does."""
    depth, index, quote = 1, start, None
    while index < len(sql):
        char = sql[index]
        if quote:
            if char == quote:
                quote = None
        elif char in ("'", '"'):
            quote = char
        elif sql.startswith("--", index):
            newline = sql.find("\n", index)
            index = len(sql) if newline < 0 else newline
            continue
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return -1


def with_sqlite_keys(sql: str, existing_tables: Iterable[str] = ()) -> str:
    """Each ``CREATE TABLE`` of a child table in ``sql`` with its keys as table constraints.

    SQLite cannot add a constraint to a table once made, so a SQLite store carries a key only from the
    statement that makes the table - and that statement is shared with PostgreSQL, which refuses a
    reference to a table not made yet (``backup_files`` is made before ``restore_runs``, the assistant's
    tables in another store's script). SQLite takes the reference whatever the order, so the keys are
    added here, as the store's SQLite connection renders its DDL (``backend.render_sqlite_ddl``), from
    this one list: a new SQLite store holds every key a PostgreSQL store does, and a table rebuilt by a
    migration keeps them. A table made before 2.1.0 keeps its shape. A statement that already names a
    key (a copy of this rendering) is left as it is.

    As on PostgreSQL, a key is added only where its parent is there - made by the same script or already
    in ``existing_tables``: SQLite takes a reference to a missing table at ``CREATE`` and then refuses
    every insert into the child (*no such table*), so the assistant's store opened before the Telegram
    tables would write nothing. ``db init`` makes the Telegram and catalog tables first.
    """
    if not sql or "CREATE" not in sql.upper():
        return sql
    matches = list(_CREATE_TABLE.finditer(sql))
    present = {name.lower() for name in existing_tables} | {match.group(1).lower() for match in matches}
    for match in reversed(matches):
        keys = [key for key in FOREIGN_KEYS if key.table == match.group(1).lower() and key.parent in present]
        if not keys:
            continue
        end = _closing_paren(sql, match.end())
        if end < 0:
            continue
        body = sql[match.end():end]
        added = [key.table_constraint() for key in keys if key.name not in body]
        if added:
            sql = sql[:end].rstrip() + ",\n    " + ",\n    ".join(added) + "\n" + sql[end:]
    return sql
