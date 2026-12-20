"""The two archive tables' primary keys - on a store made before they had one (rules R22).

``job_runs_history`` and ``metric_results_archive`` are where rows go when they age out of
``job_runs`` and ``metric_results``. Each row keeps the id it had there (``log_id``, ``result_id``),
which is the key it always should have had: without one the migration tool cannot copy the table
row for row, a re-archived row would sit beside itself unnoticed, and nothing can address one row.
A store made from 0.24.0 creates both with the key.

A store made before keeps its tables, because ``CREATE TABLE IF NOT EXISTS`` changes nothing that
exists - and nothing here changes a table at start: a SQLite store's start only reads the plan, and stops
when an archive lacks its key (:func:`require_keyed_sqlite_archives`, 2.3). On the estate's store the archive is
14 million rows and 7 GB: adding the key reads all of it and holds the table while it builds the
index, and one duplicate id would make it fail. So it is a command the operator runs, when the
store can take it (``db.cli archive-keys``): the plan reads and reports - rows, missing ids,
duplicate ids - and ``--apply`` adds the key only to a table the plan found clean.

**Nothing is lost by it** (2.3, audit 2026-12-17 F3; the operator: *the code never drops or deletes by itself*).
Until 2.3 ``--apply`` deleted the extra copies of an id held twice by the same row, and on SQLite dropped the old
copy of the table once the keyed one was filled - neither said by the command's name. Now the extra copies are
MOVED into a kept table, ``<table>_same_rows_<stamp>``, and on SQLite the old copy stays as
``<table>_before_key_<stamp>``; the plan names both before, the answer after, and the operator removes them by
hand when they are no longer wanted. Only the old copy's indexes go - an index holds no row, and its name is the
one the keyed table must take.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from dbabrain.lib import errors

#: table -> the id each row kept from the table it was archived from.
ARCHIVE_KEYS = {"job_runs_history": "log_id", "metric_results_archive": "result_id",
                # 2.0.0: the requests' archive was made keyless on purpose; the operator, 2026-12-03:
                # every table has a primary key, on SQLite and PostgreSQL.
                "app_command_requests_history": "request_id"}


def stamp_now() -> str:
    """The UTC moment a kept table is named by: ``YYYYMMDD_HHMMSS`` - a table name, so letters, digits and ``_``."""
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")


def kept_tables(table: str, *, backend: str, stamp: str, duplicate_ids: int) -> dict[str, str | None]:
    """Where ``apply`` keeps what it takes out of ``table``: the extra copies of an id (when there are any) and, on
    SQLite, the table as it was before its key. ``None`` is "nothing kept there, because nothing is taken"."""
    return {"same_rows_table": f"{table}_same_rows_{stamp}" if duplicate_ids else None,
            "old_copy_table": f"{table}_before_key_{stamp}" if backend == "sqlite" else None}


def plan(conn: Any, *, backend: str, stamp: str | None = None) -> list[dict[str, Any]]:
    """What each archive table holds and whether it can take its key. Reads only.

    With ``stamp`` a table that is ``ready`` also names, under ``keeps``, the tables ``apply`` with the same stamp
    keeps what it takes out in (:func:`kept_tables`)."""
    report = []
    for table, key in ARCHIVE_KEYS.items():
        entry: dict[str, Any] = {"table": table, "key": key}
        if not table_exists(conn, table, backend=backend):
            report.append({**entry, "state": "absent"})
            continue
        if _has_primary_key(conn, table, backend=backend):
            report.append({**entry, "state": "keyed"})
            continue
        # Rows are mappings on both backends - never unpacked by position.
        counts = conn.execute(
            f"SELECT COUNT(*) AS n_rows, SUM(CASE WHEN {key} IS NULL THEN 1 ELSE 0 END) AS n_missing, "
            f"COUNT({key}) - COUNT(DISTINCT {key}) AS n_duplicated FROM {table}").fetchone()
        entry.update(rows=int(counts["n_rows"] or 0), missing_ids=int(counts["n_missing"] or 0),
                     duplicate_ids=int(counts["n_duplicated"] or 0))
        # An id held twice by the same row is an archive pass run again (the estate's: 544 and 9232
        # ids, every pair the same row): kept once. An id whose rows differ is not chosen between.
        entry["ids_that_differ"] = _ids_that_differ(conn, table, key, backend=backend) if entry["duplicate_ids"] else 0
        entry["state"] = "ready" if not entry["missing_ids"] and not entry["ids_that_differ"] else "blocked"
        if stamp and entry["state"] == "ready":
            entry["keeps"] = kept_tables(table, backend=backend, stamp=stamp, duplicate_ids=entry["duplicate_ids"])
        report.append(entry)
    return report


def apply(conn: Any, *, backend: str, schema_sql: dict[str, str], stamp: str | None = None) -> list[dict[str, Any]]:
    """Add the key to every table the plan finds ``ready``; leave the rest, and say why. Nothing is deleted.

    ``schema_sql`` is the ``CREATE TABLE`` script that now declares each table with its key - a
    SQLite table cannot gain a primary key in place, so it is made again from that declaration and
    its rows copied across, the old copy KEPT under :func:`kept_tables`' name; PostgreSQL adds the
    constraint where the table stands. The extra copies of an id held twice by the same row are MOVED
    into their kept table first. Each entry answers ``kept`` - every table kept and how many rows it holds.
    """
    stamp = stamp or stamp_now()
    report = plan(conn, backend=backend, stamp=stamp)
    for entry in report:
        if entry["state"] != "ready":
            continue
        table, key = entry["table"], entry["key"]
        names = entry["keeps"]
        kept: dict[str, Any] = {}
        if entry.get("duplicate_ids"):
            kept["same_rows_table"] = names["same_rows_table"]
            kept["same_rows"] = _move_same_rows(conn, table, key, into=names["same_rows_table"], backend=backend)
        if backend == "postgresql":
            conn.execute(f"ALTER TABLE {table} ADD PRIMARY KEY ({key})")
        else:
            old_copy = names["old_copy_table"]
            # The table's indexes travel with it when it is renamed, and an index name is the schema's: the keyed
            # table could not take them while the old copy holds them. Read before the rename (their text names
            # this table), dropped from the old copy and made on the keyed one - an index holds no row.
            indexes = [(str(row["name"]), str(row["sql"])) for row in conn.execute(
                "SELECT name, sql FROM sqlite_master WHERE type = 'index' AND tbl_name = ? AND sql IS NOT NULL",
                (table,)).fetchall()]
            # A view reading the table (metric_results_all) is rewritten by a rename to read the
            # old copy; in the legacy mode it keeps the table's name, which the new table has again.
            # The new table takes the archive's foreign key too (1.536), and the rows it held are
            # copied as they were - a run they name may be gone - as PostgreSQL adds a key NOT VALID.
            # SQLite reads the pragma only outside a transaction, hence the commit.
            conn.commit()
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute("PRAGMA legacy_alter_table = ON")
            conn.execute(f"ALTER TABLE {table} RENAME TO {old_copy}")
            conn.execute(_create_statement(schema_sql[table], table))
            conn.execute(f"INSERT INTO {table} SELECT * FROM {old_copy}")
            for name, sql in indexes:
                conn.execute(f'DROP INDEX "{name}"')
                conn.execute(sql)
            conn.execute("PRAGMA legacy_alter_table = OFF")
            conn.commit()
            conn.execute("PRAGMA foreign_keys = ON")
            kept["old_copy_table"] = old_copy
            kept["old_copy_rows"] = int(conn.execute(f"SELECT COUNT(*) AS n FROM {old_copy}").fetchone()["n"] or 0)
            kept["indexes_moved"] = [name for name, _sql in indexes]
        entry["kept"] = kept
        entry["state"] = "keyed-now"
    return report


def _move_same_rows(conn: Any, table: str, key: str, *, into: str, backend: str) -> int:
    """Move every extra copy of an id held twice by the same row into ``into`` - made here, never one that exists.
    The first copy of each id stays. Answers how many moved; a count that differs from what was copied stops it."""
    row_id = "ctid" if backend == "postgresql" else "rowid"
    extra = (f"SELECT {row_id} FROM (SELECT {row_id}, ROW_NUMBER() OVER (PARTITION BY {key} ORDER BY {row_id}) AS n "
             f"FROM {table} WHERE {key} IN (SELECT {key} FROM {table} GROUP BY {key} HAVING COUNT(*) > 1)) twice "
             "WHERE n > 1")
    conn.execute(f"CREATE TABLE {into} AS SELECT * FROM {table} WHERE {row_id} IN ({extra})")
    copied = int(conn.execute(f"SELECT COUNT(*) AS n FROM {into}").fetchone()["n"] or 0)
    removed = int(conn.execute(f"DELETE FROM {table} WHERE {row_id} IN ({extra})").rowcount or 0)
    if removed != copied:
        conn.rollback()
        raise errors.OperationFailed(f"{table}: {copied} extra row(s) copied into {into} but {removed} would leave the table - "
                           f"the delete was rolled back, so every row is still in {table}")
    return copied


def _ids_that_differ(conn: Any, table: str, key: str, *, backend: str) -> int:
    """Of the ids held more than once, how many by rows that are not the same - only those rows read."""
    if backend == "postgresql":
        whole = "t::text"
    else:
        columns = [str(row["name"]) for row in conn.execute(f'PRAGMA table_info("{table}")').fetchall()]
        whole = " || '|' || ".join(f'quote("{column}")' for column in columns)
    row = conn.execute(
        f"SELECT COALESCE(SUM(CASE WHEN kinds > 1 THEN 1 ELSE 0 END), 0) AS n FROM (SELECT COUNT(DISTINCT {whole}) "
        f"AS kinds FROM {table} t WHERE {key} IN (SELECT {key} FROM {table} GROUP BY {key} HAVING COUNT(*) > 1) "
        f"GROUP BY {key}) d").fetchone()
    return int(row["n"] or 0)


def schema_scripts() -> dict[str, str]:
    """Each archive's CREATE TABLE, keyed - what a SQLite table is rebuilt from."""
    from dbabrain.db.metric_store import SCHEMA_SQL as METRIC_SCHEMA_SQL
    from dbabrain.db.run_requests import APP_COMMAND_REQUESTS_HISTORY_SQL
    from dbabrain.db.store import SCHEMA_SQL as STORE_SCHEMA_SQL

    return {"job_runs_history": STORE_SCHEMA_SQL, "metric_results_archive": METRIC_SCHEMA_SQL,
            "app_command_requests_history": APP_COMMAND_REQUESTS_HISTORY_SQL}


def require_keyed_sqlite_archives(conn: Any) -> list[dict[str, Any]]:
    """A SQLite store's archives held to their primary key when it is initialized - read, never changed.

    From 2.0.0 to 2.3 a SQLite store's start keyed an archive itself: renamed the table aside, made it again,
    copied the rows, DROPPED the old copy, and deleted the rows an id held twice. The operator, 2026-12-17,
    after a start-up rebuild came within a foreign key of losing 715 rows: *never drop anything, and the code
    must never drop or delete on its own.* So an archive without its key stops the start with
    :class:`StoreTableNotAsBuilt`, naming what the plan found; ``db.cli archive-keys`` (then ``--apply``) is
    the operator's own step. Every SQLite store made from 0.24.0 has the keys (2.0.0 for the requests'
    archive). Answers the plan when every archive is keyed or absent."""
    from dbabrain.db.store_schema import StoreTableNotAsBuilt

    report = plan(conn, backend="sqlite")
    unkeyed = [entry for entry in report if entry["state"] not in ("keyed", "absent")]
    if unkeyed:
        found = "; ".join(f"{e['table']} ({e['rows']} rows, {e['missing_ids']} without {e['key']}, "
                          f"{e['duplicate_ids']} {e['key']} held twice, {e['ids_that_differ']} by rows that differ)"
                          for e in unkeyed)
        raise StoreTableNotAsBuilt(
            f"store archive table(s) without their primary key: {found}; dbabrain does not rebuild a table or "
            "delete a row at start - read `python -m dbabrain.db.cli archive-keys`, run it with --apply when the "
            "operator decides, then start again")
    return report


def _create_statement(script: str, table: str) -> str:
    match = re.search(rf"CREATE TABLE IF NOT EXISTS {table}\s*\(.*?\);", script, re.DOTALL)
    if match is None:
        raise ValueError(f"the schema declares no {table}")
    return match.group(0)


def table_exists(conn: Any, table: str, *, backend: str) -> bool:
    if backend == "postgresql":
        row = conn.execute("SELECT COUNT(*) AS n FROM information_schema.tables "
                           "WHERE table_schema = current_schema() AND table_name = ?", (table,)).fetchone()
    else:
        row = conn.execute("SELECT COUNT(*) AS n FROM sqlite_master WHERE type = 'table' AND name = ?",
                           (table,)).fetchone()
    return bool(row and row["n"])


def _has_primary_key(conn: Any, table: str, *, backend: str) -> bool:
    if backend == "postgresql":
        row = conn.execute("SELECT COUNT(*) AS n FROM information_schema.table_constraints "
                           "WHERE table_schema = current_schema() AND table_name = ? "
                           "AND constraint_type = 'PRIMARY KEY'", (table,)).fetchone()
        return bool(row and row["n"])
    return any(column["pk"] for column in conn.execute(f'PRAGMA table_info("{table}")').fetchall())
