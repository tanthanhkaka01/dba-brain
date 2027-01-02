"""Two databases side by side: rows per table, and the tables only one of them has - read only (2.1).

What an incident had lost was shown by a hand-written row-count comparison of the restored copy against the live
database - the answer an incident restore owes its requester ("these tables differ by this many rows"). This is
that comparison as an operation, on any engine dbabrain reads, on one instance (two databases of it) or two.

**Input is a JSON object**, like every ``common`` operation::

    {"source": {"target": "ACME-192-0-2-197", "database_name": "Sales"},
     "destination": {"database_name": "Sales_restored"},          // no connection: the source's instance
     "tables": ["dbo.Order*"],                                      // globs on schema.table; default every table
     "exact": false}                                                // true: COUNT(*) per table

Each side carries its ``connection`` - an app fills it from ``target`` (rules R09: this reads no configuration);
a destination without one is the source's instance. **Nothing is written** and no lock is taken beyond what a
read takes.

**Rows come from the engine's catalog unless ``exact``**: SQL Server's ``sys.partitions`` (kept current by the
engine), PostgreSQL's ``reltuples``, MySQL's ``table_rows`` and Oracle's ``num_rows`` (the last three as of the
statistics - estimates, and said so in ``rows_from``). ``exact`` counts each table with ``COUNT(*)``: true numbers,
at the cost of reading every table on both sides - on a production database, a by-hand choice. **A table that runs its owner's
code when it is counted is not counted** and is named in ``not_counted`` with what it runs - a policy that filters rows, a function an
index of PostgreSQL calls - since it would run with this login's rights, commonly an administrator's; ``run_source_code: true``
counts it.
"""

from __future__ import annotations

import fnmatch
from typing import Any, Mapping

from dbabrain.common import schema_catalog, schema_copy_engines, sql_run
from dbabrain.lib import errors


class CompareError(errors.OperationFailed):
    """A request that cannot be compared: a side missing, two engines, a connection that failed."""


_CATALOG_ROWS = {
    "sqlserver": ("SELECT s.name AS schema_name, t.name AS table_name, SUM(p.rows) AS row_count "
                  "FROM sys.tables t JOIN sys.schemas s ON s.schema_id = t.schema_id "
                  "JOIN sys.partitions p ON p.object_id = t.object_id AND p.index_id IN (0, 1) "
                  "WHERE t.is_ms_shipped = 0 GROUP BY s.name, t.name"),
    "postgresql": ("SELECT n.nspname AS schema_name, c.relname AS table_name, "
                   "CASE WHEN c.reltuples < 0 THEN NULL ELSE c.reltuples::bigint END AS row_count "
                   "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                   "WHERE c.relkind IN ('r', 'p') AND NOT c.relispartition "
                   "AND n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg_toast%'"),
    "mysql": ("SELECT table_schema AS schema_name, table_name AS table_name, table_rows AS row_count "
              "FROM information_schema.tables WHERE table_type = 'BASE TABLE' AND table_schema = DATABASE()"),
    "oracle": ("SELECT owner AS schema_name, table_name AS table_name, num_rows AS row_count FROM all_tables "
               "WHERE owner = SYS_CONTEXT('USERENV', 'CURRENT_SCHEMA') AND nested = 'NO' AND secondary = 'N'"),
}

#: How each engine's catalog count is to be read: exact, or as of the statistics.
_ROWS_FROM = {"sqlserver": "sys.partitions (kept by the engine)", "postgresql": "pg_class.reltuples (estimate)",
              "mysql": "information_schema.tables.table_rows (estimate)", "oracle": "all_tables.num_rows (statistics)"}


def _quoted(db_type: str, name: str) -> str:
    if db_type == "sqlserver":
        return "[" + name.replace("]", "]]") + "]"
    if db_type == "mysql":
        return "`" + name.replace("`", "``") + "`"
    return '"' + name.replace('"', '""') + '"'


def _side(payload: Any, *, side: str, fallback: Mapping[str, Any] | None = None) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise CompareError(f'"{side}" must be an object: {{target, connection, database_name}}.')
    stated = dict(payload)
    if "connection" not in stated and fallback is not None:
        stated["connection"] = dict(fallback)
    try:
        connection = sql_run.stated_connection(stated, what=f'"{side}"')
    except sql_run.SqlRunError as exc:
        raise CompareError(str(exc)) from exc
    database = str(stated.get("database_name") or stated.get("database") or "").strip()
    target = str(stated.get("target") or connection.get("server_id") or connection.get("host") or "").strip()
    return {"target": target, "database": database, "connection": connection}


def _matches(patterns: list[str], schema: str, table: str) -> bool:
    if not patterns:
        return True
    names = (f"{schema}.{table}".lower(), table.lower())
    return any(fnmatch.fnmatchcase(name, pattern.lower()) for pattern in patterns for name in names)


def _runs_when_counted(cursor: Any, db_type: str, schema: str) -> dict[str, str]:
    """Each table of ``schema`` that runs code of its owner's when its rows are counted, and what: a policy that filters it, and on PostgreSQL
    what an index, a partition key or statistics call as the statement is planned. It would run with this login's rights."""
    if db_type == "sqlserver":
        return {table: f"the security policy {policy} filters it" for table, policy in schema_catalog.filtered_tables(cursor, schema).items()}
    if db_type != "postgresql":
        return {}
    engine = schema_copy_engines.PostgreSQL()
    found = {str(row["name"]): "its row level security policies filter it" for row in sql_run.query_rows(
        cursor, "SELECT c.relname::text AS name FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                f"WHERE n.nspname = {engine.literal(schema)} AND c.relkind IN ('r', 'p') AND row_security_active(c.oid)", db_type=db_type)}
    for (kind, table, name), what in engine.source_code(cursor, schema).items():
        if what["on_read"]:
            found.setdefault(table, f"its {' '.join(filter(None, (kind, name)))} calls {what['calls']}")
    # A partitioned table is counted through its partitions: what one of them runs, it runs.
    parents = {str(row["child"]): str(row["parent"]) for row in sql_run.query_rows(
        cursor, "SELECT c.relname::text AS child, p.relname::text AS parent FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid "
                "JOIN pg_class p ON p.oid = i.inhparent JOIN pg_namespace n ON n.oid = p.relnamespace "
                f"WHERE n.nspname = {engine.literal(schema)}", db_type=db_type)}
    for child in list(found):
        parent = parents.get(child)
        while parent:
            found.setdefault(parent, f"its partition {child}: {found[child]}")
            parent = parents.get(parent)
    return found


def _read(side: dict[str, Any], *, patterns: list[str], exact: bool, timeout: int, run_code: bool = False) -> tuple[str, dict[str, Any], dict[str, str]]:
    try:
        resolved = sql_run.resolve_stated_connection({"connection": dict(side["connection"])},
                                                     database=side["database"], what=f"compare-databases {side['target']}")
        db_type = str(resolved.get("db_type") or "")
        if db_type not in _CATALOG_ROWS:
            raise CompareError(f"{side['target']} is {db_type or 'an unknown engine'}: compare-databases reads "
                               f"{', '.join(sorted(_CATALOG_ROWS))}")
        connection = sql_run.connect_target(resolved, timeout_seconds=timeout, autocommit=True)
    except sql_run.SqlRunError as exc:
        raise CompareError(f"{side['target']}: {exc}") from exc
    try:
        cursor = connection.cursor()
        rows = {}
        for raw in sql_run.query_rows(cursor, _CATALOG_ROWS[db_type], db_type=db_type):
            # Oracle answers its column names upper case.
            row = {str(key).lower(): value for key, value in raw.items()}
            schema, table = str(row.get("schema_name") or ""), str(row.get("table_name") or "")
            if _matches(patterns, schema, table):
                count = row.get("row_count")
                rows[f"{schema}.{table}"] = None if count is None else int(count)
        not_counted: dict[str, str] = {}
        if exact and not run_code:
            for schema in sorted({name.split(".", 1)[0] for name in rows}):
                not_counted |= {f"{schema}.{table}": why for table, why in _runs_when_counted(cursor, db_type, schema).items() if f"{schema}.{table}" in rows}
        if exact:
            for name in sorted(rows):
                if name in not_counted:
                    rows[name] = None
                    continue
                schema, table = name.split(".", 1)
                rows[name] = int(sql_run.query_value(
                    cursor, f"SELECT COUNT(*) FROM {_quoted(db_type, schema)}.{_quoted(db_type, table)}",
                    db_type=db_type) or 0)
        return db_type, rows, not_counted
    finally:
        connection.close()


def compare_databases(request: Any) -> dict[str, Any]:
    """``{engine, source, destination, rows_from, tables, only_in_source, only_in_destination, ...}``."""
    if not isinstance(request, Mapping):
        raise CompareError("the request is a JSON object with source and destination.")
    source = _side(request.get("source"), side="source")
    destination = _side(request.get("destination") or request.get("dest") or {}, side="destination",
                        fallback=source["connection"])
    if not source["database"] or not destination["database"]:
        raise CompareError('each side names its database: "database_name".')
    if (source["connection"] == destination["connection"] and source["database"] == destination["database"]):
        raise CompareError("source and destination are the same database: nothing to compare.")
    patterns = [str(item) for item in (request.get("tables") or []) if str(item).strip()]
    exact = bool(request.get("exact", False))
    timeout = int(request.get("timeout_seconds") or 300)
    run_code = bool(request.get("run_source_code", False))
    engine, left, left_out = _read(source, patterns=patterns, exact=exact, timeout=timeout, run_code=run_code)
    other, right, right_out = _read(destination, patterns=patterns, exact=exact, timeout=timeout, run_code=run_code)
    if other != engine:
        raise CompareError(f"source is {engine}, destination {other}: one engine on both sides")
    # Case aside: a restored copy keeps its names, but an engine folding case would show every table twice.
    by_key_right = {name.lower(): name for name in right}
    tables, only_left = [], []
    for name in sorted(left, key=str.lower):
        match = by_key_right.pop(name.lower(), None)
        if match is None:
            only_left.append({"table": name, "rows": left[name]})
            continue
        a, b = left[name], right[match]
        tables.append({"table": name, "source_rows": a, "destination_rows": b,
                       "difference": None if a is None or b is None else b - a})
    only_right = [{"table": by_key_right[key], "rows": right[by_key_right[key]]} for key in sorted(by_key_right)]
    differing = [item for item in tables if item["difference"]]
    return {
        "engine": engine,
        "source": {"target": source["target"], "database": source["database"]},
        "destination": {"target": destination["target"], "database": destination["database"]},
        "exact": exact,
        "rows_from": "COUNT(*) per table" if exact else _ROWS_FROM[engine],
        "tables": tables,
        "not_counted": [{"side": side, "table": name, "why": why} for side, found in (("source", left_out), ("destination", right_out))
                        for name, why in sorted(found.items())],
        "only_in_source": only_left,
        "only_in_destination": only_right,
        "same_count": len(tables) - len(differing),
        "differing_count": len(differing),
    }


__all__ = ["CompareError", "compare_databases"]
