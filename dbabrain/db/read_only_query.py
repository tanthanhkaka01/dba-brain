"""Reading the runtime store for a model: its tables, and one SELECT that is always rolled back.

0.34.0 (1.260) for the Telegram assistant; moved down in 0.38.0 (1.312) when the MCP server needed
the same two reads. A SELECT passes :func:`dbabrain.lib.read_only_sql.read_only_sql` first, then runs
in a read-only transaction (``SET TRANSACTION READ ONLY`` on PostgreSQL, ``PRAGMA query_only`` on
SQLite) with a statement timeout, and is rolled back whatever happens. A blocked table is neither
listed nor readable.

**Below the admin level** (2.6.0.2, ``reading``: :class:`dbabrain.lib.store_reading.StoreReading`) only the tables the
configuration opens are listed and read; a statement naming any other table of the store, or a catalog, is refused
(:func:`dbabrain.lib.store_reading.refusal`). A table with rows held back is answered, for that one transaction, through
a temporary view of its own name that leaves them out: an unqualified name finds the temporary one first, on PostgreSQL
(``pg_temp`` is searched before every schema) and on SQLite (``temp`` before ``main``) alike, and the rollback takes it
away again.
"""

from __future__ import annotations

import re
from typing import Any

from dbabrain.lib import errors
from dbabrain.lib.coerce import json_safe
from dbabrain.lib.read_only_sql import ReadOnlyRefusal, read_only_sql, refuse_unseen_reads
from dbabrain.lib.sql_reading import POSTGRESQL, SQLITE, statement
from dbabrain.lib.store_reading import StoreReading, refusal, view_sql


class StoreReadRefused(errors.RequestError):
    """A table that is blocked or not there."""


def store_schema(store_target: Any, *, table: str = "", blocked_tables: list[str] | tuple[str, ...] = (),
                 reading: StoreReading | None = None) -> dict[str, Any]:
    """Every table and its columns - or one table's columns with their types. Below the admin level the open ones
    only: a closed table is refused by name, and the admin's to read."""
    table = str(table or "").strip()
    blocked = {name.lower() for name in blocked_tables}
    if table and table.lower() in blocked:
        raise StoreReadRefused(f"table {table} is not readable.")
    below = reading is not None and not reading.admin
    if below and table and table.lower() not in reading.open_tables:
        raise StoreReadRefused(f"table {table} is the admin's - below the admin level only the tables the "
                               "configuration opens are read.")
    with store_target.connect() as conn:
        if store_target.is_sqlite:
            names = [row["name"] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view') ORDER BY name").fetchall()]
            columns = {name: [(row["name"], row["type"]) for row in conn.execute(f'PRAGMA table_info("{name}")')]
                       for name in names if not table or name == table}
        else:
            binds: tuple[Any, ...] = ()
            sql = ("SELECT table_name, column_name, data_type FROM information_schema.columns "
                   "WHERE table_schema = current_schema()")
            if table:
                sql += " AND table_name = ?"
                binds = (table,)
            columns = {}
            for row in conn.execute(sql + " ORDER BY table_name, ordinal_position", binds).fetchall():
                columns.setdefault(row["table_name"], []).append((row["column_name"], row["data_type"]))
        conn.rollback()
    columns = {name: cols for name, cols in columns.items() if name.lower() not in blocked
               and (not below or name.lower() in reading.open_tables)}
    if table:
        if table not in columns:
            raise StoreReadRefused(f"no table {table} in the store.")
        return {"table": table, "columns": [{"name": name, "type": kind} for name, kind in columns[table]]}
    return {"tables": {name: ", ".join(col for col, _kind in cols) for name, cols in sorted(columns.items())}}


def store_query(store_target: Any, sql: str, *, max_rows: int, timeout_seconds: int,
                blocked_tables: list[str] | tuple[str, ...] = (), reading: StoreReading | None = None
                ) -> dict[str, Any]:
    """``{columns, rows, row_count, truncated}`` of one read-only SELECT; :class:`ReadOnlyRefusal` else."""
    # Read as the store's own engine reads it (2.7.0.33): after ``E'\\''`` the rest of the statement stood in what the
    # check took for a string, and a closed table named there was read.
    read = statement(str(sql or ""), SQLITE if store_target.is_sqlite else POSTGRESQL)
    text = read.text
    for code in read.codes:
        read_only_sql(code, blocked_tables=blocked_tables)
        refuse_unseen_reads(code)
    if reading is not None and not reading.admin:
        why = refusal(text, _table_names(store_target), reading)
        if why:
            raise ReadOnlyRefusal(why)
    limit = max(1, int(max_rows))
    try:
        return _run_query(store_target, text, limit=limit, timeout_seconds=timeout_seconds,
                          held=reading.held() if reading is not None else ())
    except Exception as exc:  # noqa: BLE001 - re-raised as it came unless a column was guessed
        if not _names_an_unknown_column(exc):
            raise
        raise StoreReadRefused(f"{exc}".strip() + _columns_hint(store_target, text, blocked_tables, reading)) from exc


def _table_names(store_target: Any) -> list[str]:
    """Every table and view of the store as it is now - a closed table is any of them no group opens."""
    with store_target.connect() as conn:
        try:
            if store_target.is_sqlite:
                rows = conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')").fetchall()
                return [str(row["name"]) for row in rows]
            rows = conn.execute("SELECT table_name FROM information_schema.tables "
                                "WHERE table_schema = current_schema()").fetchall()
            return [str(row["table_name"]) for row in rows]
        finally:
            conn.rollback()


#: What PostgreSQL (42703, undefined_column) and SQLite say for a column a table does not have.
_UNKNOWN_COLUMN = re.compile(r"42703|column .{1,200} does not exist|no such column", re.IGNORECASE)
_TABLES_NAMED = re.compile(r'\b(?:from|join)\s+"?(?:[A-Za-z_][A-Za-z0-9_]*"?\.)?"?([A-Za-z_][A-Za-z0-9_]*)',
                           re.IGNORECASE)


def _names_an_unknown_column(exc: Exception) -> bool:
    return bool(_UNKNOWN_COLUMN.search(str(exc)))


def _columns_hint(store_target: Any, text: str, blocked_tables: list[str] | tuple[str, ...],
                  reading: StoreReading | None = None) -> str:
    """The columns of each table the statement names - G-23 (2.1): an agent guessed ``backup_type`` and ``id`` on
    ``backup_files`` twice (they are ``file_type``, ``file_id``) and had to ask for the schema before a third try."""
    said = []
    for table in dict.fromkeys(_TABLES_NAMED.findall(text)):
        try:
            columns = store_schema(store_target, table=table, blocked_tables=blocked_tables,
                                   reading=reading)["columns"]
        except Exception:  # noqa: BLE001 - a hint, never a second failure
            continue
        said.append(f"{table}: {', '.join(column['name'] for column in columns)}")
    return (" - the columns there are " + "; ".join(said) + ".") if said else ""


def _run_query(store_target: Any, text: str, *, limit: int, timeout_seconds: int, held: tuple = ()) -> dict[str, Any]:
    with store_target.connect() as conn:
        try:
            if store_target.is_sqlite:
                for entry in held:
                    conn.execute(f"CREATE TEMP VIEW {entry.table} AS {view_sql(entry, source='main.' + entry.table)}")
                conn.execute("PRAGMA query_only = ON")
            else:
                if held:
                    schema = conn.execute("SELECT current_schema() AS name").fetchone()["name"]
                    for entry in held:
                        source = '"' + str(schema).replace('"', '""') + '".' + entry.table
                        conn.execute(f"CREATE TEMP VIEW {entry.table} AS {view_sql(entry, source=source)}")
                # Read only from here: a transaction may turn read only after its first statement, never back.
                conn.execute("SET TRANSACTION READ ONLY")
                conn.execute(f"SET LOCAL statement_timeout = {int(timeout_seconds) * 1000}")
            # One statement, held by the server: a second one, after a COMMIT, would leave the read-only transaction.
            cursor = conn.execute(text) if store_target.is_sqlite else conn.execute_one(text)
            names = [item[0] for item in (cursor.description or [])]
            rows = cursor.fetchmany(limit + 1) if hasattr(cursor, "fetchmany") else cursor.fetchall()[: limit + 1]
        finally:
            conn.rollback()
            if store_target.is_sqlite:
                conn.execute("PRAGMA query_only = OFF")
                # SQLite runs a CREATE outside any transaction: the rollback leaves the view, so it goes here.
                for entry in held:
                    conn.execute(f"DROP VIEW IF EXISTS temp.{entry.table}")
    truncated = len(rows) > limit
    rows = rows[:limit]
    # As JSON holds them, like every other command's rows (2.7.0.61): PostgreSQL answers an INTERVAL as a timedelta.
    values = [[json_safe(row[index]) for index in range(len(names))] for row in rows]
    return {"columns": names, "rows": values, "row_count": len(values), "truncated": truncated}


__all__ = ["ReadOnlyRefusal", "StoreReadRefused", "store_query", "store_schema"]
