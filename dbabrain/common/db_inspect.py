"""What is *inside* a database and what it is doing now: a table, an object's source, the activity, a plan (1.1.0).

The questions an agent asks next once it knows which database - and, without a command for them,
guessed: at least 8 of 22 failed MCP `run-sql` calls on 2026-11-22 were *Invalid column name*, the
model writing a column it had not read. Four commands, each one SQL of this module's per engine, run
through :mod:`dbabrain.common.sql_run` like every catalog command (:mod:`dbabrain.common.db_catalog`):

* ``table-info`` - one table's columns, its indexes, its rows and its size;
* ``object-source`` - the text of a procedure, function, view or trigger;
* ``db-activity`` - ``requests`` running now, ``blocking``, ``waits`` now, ``top_queries`` since the
  plans were cached;
* ``query-plan`` - the estimated plan of one statement: **compiled, never run** (SQL Server
  ``SHOWPLAN_XML``, PostgreSQL and MySQL ``EXPLAIN`` without ``ANALYZE``, Oracle ``EXPLAIN PLAN``). Oracle's
  writes its rows to ``PLAN_TABLE`` - a global temporary table, private to the session - and the run is rolled
  back, so nothing of it stays (the reason it was left out, re-examined and proven on a lab).

Each runs with the rights of the login the request states (rules R09) - the one the node stores for
the server. A name the request gives is checked to be a name and written in as a literal; nothing
else of the request reaches the SQL, but for ``query-plan``'s statement.
"""

from __future__ import annotations

import json
import re
import uuid
import xml.etree.ElementTree as ET
from typing import Any

from dbabrain.common import db_catalog, sql_run
from dbabrain.lib import errors, mysql_locks
from dbabrain.lib import sql_access as sql_access_rules
from dbabrain.lib import sql_reading
from dbabrain.lib.read_only_sql import ReadOnlyRefusal
from dbabrain.lib.sql_text import split_postgresql_statements, sql_literal


class DbInspectError(errors.RequestError):
    """A request this module cannot answer: no object, an engine it does not cover, a statement it will not compile."""


#: A name as a person writes it: `schema.table`, `[dbo].[Orders]`, `"Sales"."Order Lines"`. No quote of the
#: literal kind, no comment, no separator - it is written into the SQL as a literal.
_NAME = re.compile(r"""^[\w$#@ .\[\]"`-]{1,256}$""", re.UNICODE)
VIEWS = ("requests", "blocking", "waits", "top_queries", "deadlocks", "errorlog")
#: Views only SQL Server answers: its system_health session keeps the deadlocks; PostgreSQL and Oracle write theirs
#: to the server log and the alert log, which this command does not read. The error log is read through
#: sp_readerrorlog, which a read-only run-sql refuses (it is an EXEC) - so an agent had no way to it at all.
#: MySQL answers deadlocks too: InnoDB keeps the latest one in its status. Every engine reads its
#: error log (PostgreSQL's log files, Oracle's alert log, MySQL's performance_schema.error_log).
SQLSERVER_ONLY_VIEWS = ("deadlocks",)
#: The tail of a PostgreSQL log file read: a file of the day can be hundreds of MB, and the lines asked for are its last.
PG_LOG_TAIL_BYTES = 1_048_576
#: SQL Server keeps the current error log and, by default, six before it (up to 99 when the DBA raises it).
MAX_LOG_NUMBER = 99
MAX_SEARCH_CHARS = 200
DEFAULT_MAX_ROWS = 50
MAX_PLAN_CHARS = 200_000


def _literal(value: str) -> str:
    return value.replace("'", "''")


def _object(request: dict[str, Any]) -> tuple[str, str, str]:
    """``(whole, schema, name)`` - each part's brackets or quotes taken off."""
    raw = str(request.get("object") or "").strip()
    if not raw:
        raise DbInspectError('"object" is required: the name, `schema.name` or `name`.')
    if not _NAME.match(raw) or "--" in raw:
        raise DbInspectError(f"object {raw!r} is not a name: letters, digits, _ $ # @ - space, dots, and "
                             "[ ] \" ` around a part.")
    parts = [part.strip().strip('[]"`') for part in _split_name(raw)]
    parts = [part for part in parts if part]
    if not parts or len(parts) > 3:
        raise DbInspectError(f"object {raw!r}: `name`, `schema.name` or `database.schema.name`.")
    name = parts[-1]
    schema = parts[-2] if len(parts) >= 2 else ""
    return raw, schema, name


def _split_name(raw: str) -> list[str]:
    """``raw`` cut at the dots that are not inside ``[...]``, ``"..."`` or a backtick pair."""
    parts, current, closing = [], "", ""
    for char in raw:
        if closing:
            current += char
            if char == closing:
                closing = ""
        elif char in '["`':
            closing = {"[": "]", '"': '"', "`": "`"}[char]
            current += char
        elif char == ".":
            parts.append(current)
            current = ""
        else:
            current += char
    return parts + [current]


def _run(parsed: dict[str, Any], sql: str, *, database: str = "", max_rows: int = 0,
         login_names: bool = False) -> list[list[dict[str, Any]]]:
    """Every result set of ``sql`` (its statements separated by GO lines), as lists of dicts, lower-case keys.
    ``login_names``: it holds a statement a person wrote (``sql_run.run_sql``)."""
    request: dict[str, Any] = {"target": parsed["target"], "connection": parsed["connection"], "sql_text": sql,
                               "sql_access": parsed["sql_access"], "capture": "all", "max_result_sets": 0}
    if parsed.get("secrets"):
        request["secrets"] = parsed["secrets"]
    if database:
        request["database_name"] = database
    if max_rows:
        request["max_rows"] = max_rows
    if parsed["timeout_seconds"]:
        request["timeout_seconds"] = parsed["timeout_seconds"]
    try:
        result = sql_run.json_safe_result(sql_run.run_sql(request, login_names=login_names))
    except sql_run.SqlRunError as exc:
        raise DbInspectError(str(exc)) from exc
    sets = []
    for item in result.get("result_sets") or []:
        columns = [str(name).lower() for name in item.get("columns") or []]
        sets.append([dict(zip(columns, row)) for row in item.get("rows") or []])
    return sets


def _setup(request: Any, command: str) -> tuple[dict[str, Any], dict[str, Any], str]:
    try:
        parsed = db_catalog._parsed_request(request)  # noqa: SLF001 - the one parser of a catalog request
        resolved = db_catalog._resolve(parsed)  # noqa: SLF001
    except db_catalog.DbCatalogError as exc:
        raise DbInspectError(str(exc)) from exc
    return parsed, resolved, str(resolved["db_type"])


def _head(resolved: dict[str, Any], db_type: str, database: str) -> dict[str, Any]:
    return {"server_id": resolved["server_id"], "db_type": db_type,
            "database_name": resolved.get("database_name", "") or database,
            "credential_name": resolved.get("credential_name", ""), "username": resolved.get("username", "")}


# --------------------------------------------------------------------------- #
# table-info
# --------------------------------------------------------------------------- #
def _postgresql_relation(parsed: dict[str, Any], whole: str, database: str) -> str:
    """The oid of the table a person named, as SQL. A bare name is looked for where their login looks, so it is asked on
    the login's own path - in a statement whose own names all say whose they are."""
    rows = (_run(parsed, f"SELECT pg_catalog.to_regclass('{_literal(whole)}')::pg_catalog.oid AS oid", database=database,
                 login_names=True) or [[]])[0]
    oid = rows[0].get("oid") if rows else None
    return f"{int(oid)}::oid" if oid else "NULL::oid"


def _postgresql_schemas(parsed: dict[str, Any], database: str) -> str:
    """The schemas the login looks a bare name up in, as a list of literals - asked as :func:`_postgresql_relation` asks."""
    rows = (_run(parsed, "SELECT pg_catalog.unnest(pg_catalog.current_schemas(false)) AS schema_name", database=database,
                 login_names=True) or [[]])[0]
    return ", ".join(f"'{_literal(str(row['schema_name']))}'" for row in rows) or "NULL"


def _table_sql(db_type: str, whole: str, schema: str, name: str, *, relation: str = "") -> str:
    w, s, n = _literal(whole), _literal(schema), _literal(name)
    if db_type == "sqlserver":
        return f"""
SELECT OBJECT_SCHEMA_NAME(c.object_id) AS schema_name, OBJECT_NAME(c.object_id) AS table_name, c.column_id AS ordinal,
       c.name AS column_name, TYPE_NAME(c.user_type_id) AS data_type,
       CASE WHEN TYPE_NAME(c.user_type_id) IN ('nvarchar', 'nchar') AND c.max_length > 0 THEN c.max_length / 2
            ELSE c.max_length END AS max_length,
       c.precision AS numeric_precision, c.scale AS numeric_scale, CAST(c.is_nullable AS int) AS is_nullable,
       CAST(c.is_identity AS int) AS is_identity, CAST(c.is_computed AS int) AS is_computed, dc.definition AS default_value
FROM sys.columns c LEFT JOIN sys.default_constraints dc ON dc.object_id = c.default_object_id
WHERE c.object_id = OBJECT_ID(N'{w}') ORDER BY c.column_id
GO
SELECT i.name AS index_name, i.type_desc AS index_type, CAST(i.is_unique AS int) AS is_unique,
       CAST(i.is_primary_key AS int) AS is_primary_key, CAST(i.is_disabled AS int) AS is_disabled,
       STUFF((SELECT ', ' + c.name + CASE WHEN ic.is_descending_key = 1 THEN ' DESC' ELSE '' END
              FROM sys.index_columns ic JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
              WHERE ic.object_id = i.object_id AND ic.index_id = i.index_id AND ic.is_included_column = 0
              ORDER BY ic.key_ordinal FOR XML PATH(''), TYPE).value('.', 'nvarchar(max)'), 1, 2, '') AS key_columns,
       STUFF((SELECT ', ' + c.name
              FROM sys.index_columns ic JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
              WHERE ic.object_id = i.object_id AND ic.index_id = i.index_id AND ic.is_included_column = 1
              ORDER BY ic.index_column_id FOR XML PATH(''), TYPE).value('.', 'nvarchar(max)'), 1, 2, '') AS included_columns,
       i.filter_definition AS filter
FROM sys.indexes i WHERE i.object_id = OBJECT_ID(N'{w}') AND i.index_id > 0 ORDER BY i.index_id
GO
SELECT SUM(CASE WHEN ps.index_id IN (0, 1) THEN ps.row_count ELSE 0 END) AS row_count,
       CAST(SUM(ps.reserved_page_count) * 8 / 1024.0 AS decimal(18, 1)) AS reserved_mb
FROM sys.dm_db_partition_stats ps WHERE ps.object_id = OBJECT_ID(N'{w}')
"""
    if db_type == "postgresql":
        rel = relation
        return f"""
SELECT n.nspname AS schema_name, c.relname AS table_name, a.attnum AS ordinal, a.attname AS column_name,
       format_type(a.atttypid, a.atttypmod) AS data_type, NULL AS max_length, NULL AS numeric_precision,
       NULL AS numeric_scale, CASE WHEN a.attnotnull THEN 0 ELSE 1 END AS is_nullable,
       CASE WHEN a.attidentity <> '' THEN 1 ELSE 0 END AS is_identity,
       CASE WHEN a.attgenerated <> '' THEN 1 ELSE 0 END AS is_computed, pg_get_expr(d.adbin, d.adrelid) AS default_value
FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
WHERE a.attrelid = {rel} AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum
GO
SELECT ic.relname AS index_name, am.amname AS index_type, CASE WHEN x.indisunique THEN 1 ELSE 0 END AS is_unique,
       CASE WHEN x.indisprimary THEN 1 ELSE 0 END AS is_primary_key, CASE WHEN x.indisvalid THEN 0 ELSE 1 END AS is_disabled,
       pg_get_indexdef(x.indexrelid) AS key_columns, NULL AS included_columns, pg_get_expr(x.indpred, x.indrelid) AS filter
FROM pg_index x JOIN pg_class ic ON ic.oid = x.indexrelid JOIN pg_am am ON am.oid = ic.relam
WHERE x.indrelid = {rel} ORDER BY ic.relname
GO
-- -1 is a table never analyzed: how many rows it has is not known, and is said as nothing.
SELECT CASE WHEN c.reltuples >= 0 THEN c.reltuples::bigint END AS row_count, round(pg_total_relation_size(c.oid) / 1048576.0, 1) AS reserved_mb
FROM pg_class c WHERE c.oid = {rel}
"""
    if db_type == "oracle":
        owner = f"'{s.upper()}'" if s else "USER"
        tab = f"'{n.upper()}'"
        return f"""
SELECT owner AS schema_name, table_name, column_id AS ordinal, column_name, data_type, char_length AS max_length,
       data_precision AS numeric_precision, data_scale AS numeric_scale,
       CASE nullable WHEN 'Y' THEN 1 ELSE 0 END AS is_nullable, 0 AS is_identity, 0 AS is_computed,
       NULL AS default_value
FROM all_tab_columns WHERE owner = {owner} AND table_name = {tab} ORDER BY column_id
GO
SELECT i.index_name, i.index_type, CASE i.uniqueness WHEN 'UNIQUE' THEN 1 ELSE 0 END AS is_unique, 0 AS is_primary_key,
       CASE i.status WHEN 'UNUSABLE' THEN 1 ELSE 0 END AS is_disabled,
       (SELECT LISTAGG(ic.column_name, ', ') WITHIN GROUP (ORDER BY ic.column_position) FROM all_ind_columns ic
        WHERE ic.index_owner = i.owner AND ic.index_name = i.index_name) AS key_columns,
       NULL AS included_columns, NULL AS filter
FROM all_indexes i WHERE i.table_owner = {owner} AND i.table_name = {tab} ORDER BY i.index_name
GO
SELECT t.num_rows AS row_count,
       -- A login's own segments only: DBA_SEGMENTS needs a grant, and there is no ALL_SEGMENTS.
       (SELECT ROUND(SUM(sg.bytes) / 1048576, 1) FROM user_segments sg WHERE t.owner = USER
        AND sg.segment_name = t.table_name) AS reserved_mb
FROM all_tables t WHERE t.owner = {owner} AND t.table_name = {tab}
"""
    if db_type == "mysql":
        sch = f"'{s}'" if s else "DATABASE()"
        return f"""
SELECT table_schema AS schema_name, table_name, ordinal_position AS ordinal, column_name, column_type AS data_type,
       character_maximum_length AS max_length, numeric_precision, numeric_scale,
       CASE is_nullable WHEN 'YES' THEN 1 ELSE 0 END AS is_nullable,
       CASE WHEN extra LIKE '%auto_increment%' THEN 1 ELSE 0 END AS is_identity,
       CASE WHEN extra LIKE '%GENERATED%' THEN 1 ELSE 0 END AS is_computed, column_default AS default_value
FROM information_schema.columns WHERE table_schema = {sch} AND table_name = '{n}' ORDER BY ordinal_position
GO
SELECT index_name, MAX(index_type) AS index_type, MAX(1 - non_unique) AS is_unique,
       MAX(CASE WHEN index_name = 'PRIMARY' THEN 1 ELSE 0 END) AS is_primary_key, 0 AS is_disabled,
       GROUP_CONCAT(column_name ORDER BY seq_in_index SEPARATOR ', ') AS key_columns, NULL AS included_columns, NULL AS filter
FROM information_schema.statistics WHERE table_schema = {sch} AND table_name = '{n}' GROUP BY index_name ORDER BY index_name
GO
SELECT table_rows AS row_count, ROUND((data_length + index_length) / 1048576, 1) AS reserved_mb
FROM information_schema.tables WHERE table_schema = {sch} AND table_name = '{n}'
"""
    raise DbInspectError(f"table-info does not know engine {db_type!r}; supported: sqlserver, postgresql, oracle, mysql.")


def table_info(request: Any) -> dict[str, Any]:
    """One table's columns, indexes, rows and size - what to read before writing a query against it."""
    parsed, resolved, db_type = _setup(request, "table-info")
    whole, schema, name = _object(request)
    database = parsed["database"]
    relation = _postgresql_relation(parsed, whole, database) if db_type == "postgresql" else ""
    sets = _run(parsed, _table_sql(db_type, whole, schema, name, relation=relation), database=database, max_rows=5000)
    columns, indexes, size = (sets + [[], [], []])[:3]
    if not columns:
        raise DbInspectError(f"no table or view {whole!r} in {database or 'the login default database'} on "
                             f"{resolved['server_id']} that this login can see.")
    first = columns[0]
    return {**_head(resolved, db_type, database),
            "object": f"{first.get('schema_name') or schema}.{first.get('table_name') or name}",
            "columns": columns, "indexes": indexes, "column_count": len(columns), "index_count": len(indexes),
            "row_count": (size[0] if size else {}).get("row_count"),
            # A decimal as the driver hands it (SQL Server's decimal(18, 1), Oracle's NUMBER) is a number, not
            # its text: output_table_info.reserved_mb is one (the live read-object table of 2026-12-21 said '13.5').
            "reserved_mb": _number((size[0] if size else {}).get("reserved_mb"))}


def _number(value: Any) -> float | None:
    """``value`` as a number - None stays None."""
    return None if value is None else float(value)


# --------------------------------------------------------------------------- #
# object-source
# --------------------------------------------------------------------------- #
def _source_sql(db_type: str, whole: str, schema: str, name: str, *, schemas: str = "") -> str:
    w, s, n = _literal(whole), _literal(schema), _literal(name)
    if db_type == "sqlserver":
        return f"""
SELECT OBJECT_SCHEMA_NAME(o.object_id) + '.' + o.name AS object_name, o.type_desc AS object_type,
       OBJECT_DEFINITION(o.object_id) AS definition, o.modify_date AS modified_at
FROM sys.objects o WHERE o.object_id = OBJECT_ID(N'{w}')
"""
    if db_type == "postgresql":
        sch = f"n.nspname = '{s}'" if s else f"n.nspname IN ({schemas})"
        return f"""
SELECT n.nspname || '.' || p.proname AS object_name, CASE p.prokind WHEN 'p' THEN 'PROCEDURE' ELSE 'FUNCTION' END AS object_type,
       pg_get_functiondef(p.oid) AS definition, NULL AS modified_at
FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE p.proname = '{n}' AND {sch} AND p.prokind IN ('f', 'p')
UNION ALL
SELECT n.nspname || '.' || c.relname, CASE c.relkind WHEN 'm' THEN 'MATERIALIZED VIEW' ELSE 'VIEW' END,
       pg_get_viewdef(c.oid, true), NULL
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE c.relname = '{n}' AND {sch} AND c.relkind IN ('v', 'm')
UNION ALL
SELECT n.nspname || '.' || t.tgname, 'TRIGGER', pg_get_triggerdef(t.oid, true), NULL
FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE t.tgname = '{n}' AND {sch} AND NOT t.tgisinternal
"""
    if db_type == "oracle":
        owner = f"'{s.upper()}'" if s else "USER"
        # Line by line from ALL_SOURCE, joined here: a CLOB (DBMS_METADATA) cannot be read once the
        # connection that fetched it is closed, and sql_run closes it before the rows are read.
        return f"""
SELECT s.owner || '.' || s.name AS object_name, s.type AS object_type, s.line, s.text AS definition,
       NULL AS modified_at
FROM all_source s WHERE s.owner = {owner} AND s.name = '{n.upper()}' ORDER BY s.type, s.line
GO
SELECT v.owner || '.' || v.view_name AS object_name, 'VIEW' AS object_type, 1 AS line, v.text_vc AS definition,
       NULL AS modified_at
FROM all_views v WHERE v.owner = {owner} AND v.view_name = '{n.upper()}'
"""
    if db_type == "mysql":
        sch = f"'{s}'" if s else "DATABASE()"
        return f"""
SELECT CONCAT(routine_schema, '.', routine_name) AS object_name, routine_type AS object_type,
       routine_definition AS definition, last_altered AS modified_at
FROM information_schema.routines WHERE routine_schema = {sch} AND routine_name = '{n}'
UNION ALL
SELECT CONCAT(table_schema, '.', table_name), 'VIEW', view_definition, NULL
FROM information_schema.views WHERE table_schema = {sch} AND table_name = '{n}'
UNION ALL
SELECT CONCAT(trigger_schema, '.', trigger_name), 'TRIGGER', action_statement, created
FROM information_schema.triggers WHERE trigger_schema = {sch} AND trigger_name = '{n}'
"""
    raise DbInspectError(f"object-source does not know engine {db_type!r}; supported: sqlserver, postgresql, oracle, mysql.")


def object_source(request: Any) -> dict[str, Any]:
    """The text of one procedure, function, view or trigger (every overload, on PostgreSQL)."""
    parsed, resolved, db_type = _setup(request, "object-source")
    whole, schema, name = _object(request)
    database = parsed["database"]
    schemas = _postgresql_schemas(parsed, database) if db_type == "postgresql" and not schema else ""
    sets = _run(parsed, _source_sql(db_type, whole, schema, name, schemas=schemas), database=database, max_rows=200000)
    if db_type == "oracle":
        joined: dict[tuple[str, str], dict[str, Any]] = {}
        for row in (row for rows in sets for row in rows):
            key = (str(row.get("object_name")), str(row.get("object_type")))
            item = joined.setdefault(key, {"object_name": key[0], "object_type": key[1], "definition": "",
                                           "modified_at": None})
            item["definition"] += str(row.get("definition") or "")
        rows = list(joined.values())
    else:
        rows = (sets or [[]])[0]
    rows = [row for row in rows if row.get("definition") not in (None, "")]
    if not rows:
        raise DbInspectError(f"no procedure, function, view or trigger {whole!r} with a readable definition in "
                             f"{database or 'the login default database'} on {resolved['server_id']} (an encrypted one "
                             "has none, and a login without VIEW DEFINITION sees none).")
    return {**_head(resolved, db_type, database), "object": whole, "objects": rows, "count": len(rows)}


# --------------------------------------------------------------------------- #
# db-activity
# --------------------------------------------------------------------------- #
_ACTIVITY = {
    ("sqlserver", "requests"): """
SELECT TOP ({n}) r.session_id, s.login_name, s.host_name, s.program_name, DB_NAME(r.database_id) AS database_name,
       r.status, r.command, r.wait_type, r.wait_time AS wait_ms, r.blocking_session_id, r.cpu_time AS cpu_ms,
       r.total_elapsed_time AS elapsed_ms, r.logical_reads, r.open_transaction_count AS open_tran,
       LEFT(t.text, 2000) AS sql_text
FROM sys.dm_exec_requests r JOIN sys.dm_exec_sessions s ON s.session_id = r.session_id
OUTER APPLY sys.dm_exec_sql_text(r.sql_handle) t
WHERE s.is_user_process = 1 AND r.session_id <> @@SPID ORDER BY r.total_elapsed_time DESC
""",
    ("sqlserver", "blocking"): """
SELECT TOP ({n}) r.session_id AS waiting_session_id, r.blocking_session_id, r.wait_type, r.wait_time AS wait_ms,
       DB_NAME(r.database_id) AS database_name, s.login_name, s.host_name, s.program_name,
       bs.login_name AS blocker_login, bs.host_name AS blocker_host, bs.program_name AS blocker_program,
       bs.status AS blocker_status, LEFT(t.text, 1000) AS waiting_sql, LEFT(bt.text, 1000) AS blocker_sql
FROM sys.dm_exec_requests r JOIN sys.dm_exec_sessions s ON s.session_id = r.session_id
LEFT JOIN sys.dm_exec_sessions bs ON bs.session_id = r.blocking_session_id
LEFT JOIN sys.dm_exec_connections bc ON bc.session_id = r.blocking_session_id
OUTER APPLY sys.dm_exec_sql_text(r.sql_handle) t OUTER APPLY sys.dm_exec_sql_text(bc.most_recent_sql_handle) bt
WHERE r.blocking_session_id > 0 ORDER BY r.wait_time DESC
""",
    ("sqlserver", "waits"): """
SELECT TOP ({n}) wt.wait_type, COUNT(*) AS waiting_tasks, MAX(wt.wait_duration_ms) AS max_wait_ms,
       SUM(wt.wait_duration_ms) AS total_wait_ms, MIN(wt.resource_description) AS a_resource
FROM sys.dm_os_waiting_tasks wt JOIN sys.dm_exec_sessions s ON s.session_id = wt.session_id
WHERE s.is_user_process = 1 GROUP BY wt.wait_type ORDER BY SUM(wt.wait_duration_ms) DESC
""",
    ("sqlserver", "top_queries"): """
SELECT TOP ({n}) qs.execution_count, qs.total_worker_time / 1000 AS total_cpu_ms,
       qs.total_worker_time / NULLIF(qs.execution_count, 0) / 1000 AS avg_cpu_ms,
       qs.total_elapsed_time / NULLIF(qs.execution_count, 0) / 1000 AS avg_elapsed_ms,
       qs.total_logical_reads / NULLIF(qs.execution_count, 0) AS avg_logical_reads, DB_NAME(t.dbid) AS database_name,
       qs.last_execution_time, LEFT(SUBSTRING(t.text, qs.statement_start_offset / 2 + 1,
         (CASE qs.statement_end_offset WHEN -1 THEN DATALENGTH(t.text) ELSE qs.statement_end_offset END
          - qs.statement_start_offset) / 2 + 1), 2000) AS sql_text
FROM sys.dm_exec_query_stats qs CROSS APPLY sys.dm_exec_sql_text(qs.sql_handle) t
ORDER BY qs.total_worker_time DESC
""",
    # The last {n} deadlocks system_health kept (SQL Server 2017+: timestamp_utc), one row per process: what it ran,
    # what it held and what it waited for. Without it every agent wrote this XQuery by hand.
    ("sqlserver", "deadlocks"): """
WITH d AS (
    SELECT TOP ({n}) CAST(event_data AS xml) AS x, timestamp_utc
    FROM sys.fn_xe_file_target_read_file('system_health*.xel', NULL, NULL, NULL)
    WHERE object_name = 'xml_deadlock_report' ORDER BY timestamp_utc DESC)
SELECT CONVERT(varchar(33), d.timestamp_utc, 126) AS deadlock_utc, p.value('@id', 'varchar(64)') AS process_id,
       CASE WHEN p.value('@id', 'varchar(64)')
                 = d.x.value('(event/data/value/deadlock/victim-list/victimProcess/@id)[1]', 'varchar(64)')
            THEN 1 ELSE 0 END AS victim,
       p.value('@spid', 'int') AS session_id, p.value('@clientapp', 'nvarchar(128)') AS program_name,
       p.value('@hostname', 'nvarchar(128)') AS host_name, p.value('@loginname', 'nvarchar(128)') AS login_name,
       DB_NAME(p.value('@currentdb', 'int')) AS database_name, p.value('@isolationlevel', 'nvarchar(60)') AS isolation,
       p.value('@trancount', 'int') AS trancount, p.value('@logused', 'bigint') AS log_used,
       p.value('@lockMode', 'varchar(16)') AS lock_mode_wanted, p.value('@waitresource', 'nvarchar(256)') AS wait_resource,
       STUFF((SELECT '; ' + r.value('local-name(.)', 'varchar(40)') + ' ' + ISNULL(r.value('@objectname', 'nvarchar(300)'), '')
                     + ISNULL(' ' + r.value('@indexname', 'nvarchar(300)'), '') + ' ' + o.value('@mode', 'varchar(16)')
              FROM d.x.nodes('event/data/value/deadlock/resource-list/*') AS rr(r)
              CROSS APPLY r.nodes('owner-list/owner') AS oo(o)
              WHERE o.value('@id', 'varchar(64)') = p.value('@id', 'varchar(64)') FOR XML PATH('')), 1, 2, '') AS holds,
       STUFF((SELECT '; ' + r.value('local-name(.)', 'varchar(40)') + ' ' + ISNULL(r.value('@objectname', 'nvarchar(300)'), '')
                     + ISNULL(' ' + r.value('@indexname', 'nvarchar(300)'), '') + ' ' + w.value('@mode', 'varchar(16)')
              FROM d.x.nodes('event/data/value/deadlock/resource-list/*') AS rr(r)
              CROSS APPLY r.nodes('waiter-list/waiter') AS ww(w)
              WHERE w.value('@id', 'varchar(64)') = p.value('@id', 'varchar(64)') FOR XML PATH('')), 1, 2, '') AS waits_for,
       LEFT(NULLIF(TRIM(CHAR(13) + CHAR(10) + CHAR(9) + ' ' FROM p.value('(executionStack/frame)[1]', 'nvarchar(max)')),
                   'unknown'), 2000) AS statement,
       LEFT(TRIM(CHAR(13) + CHAR(10) + CHAR(9) + ' ' FROM p.value('(inputbuf)[1]', 'nvarchar(max)')), 2000) AS input_buffer
FROM d CROSS APPLY d.x.nodes('event/data/value/deadlock/process-list/process') AS q(p)
ORDER BY d.timestamp_utc DESC, victim DESC
""",
    # The error log, newest line first: log 0 is the current one, 1 the one before the last restart or cycle.
    # A search is the procedure's own (a substring, case-insensitive). An outage is traced in the log, and an
    # agent on MCP could not read it - run-sql refuses an EXEC. sp_readerrorlog, not xp_readerrorlog: VIEW ANY
    # ERROR LOG (2022+) opens the procedure only - the xp stays refused (229), measured.
    ("sqlserver", "errorlog"): """
SET NOCOUNT ON;
DECLARE @log TABLE (log_date datetime, process_info nvarchar(64), text nvarchar(max));
INSERT INTO @log EXEC master.sys.sp_readerrorlog {log_number}, 1, {search};
SELECT TOP ({n}) CONVERT(varchar(23), log_date, 126) AS log_time, process_info, LEFT(text, 2000) AS text
FROM @log ORDER BY log_date DESC
""",
    ("postgresql", "requests"): """
SELECT pid AS session_id, usename AS login_name, client_addr::text AS host_name, application_name AS program_name,
       datname AS database_name, state AS status, wait_event_type, wait_event,
       pg_blocking_pids(pid) AS blocking_session_ids, round(extract(epoch FROM now() - query_start) * 1000) AS elapsed_ms,
       round(extract(epoch FROM now() - xact_start)) AS open_tran_seconds, left(query, 2000) AS sql_text
FROM pg_stat_activity WHERE pid <> pg_backend_pid() AND backend_type = 'client backend' AND state <> 'idle'
ORDER BY query_start NULLS LAST LIMIT {n}
""",
    ("postgresql", "blocking"): """
SELECT w.pid AS waiting_session_id, b.pid AS blocking_session_id, w.wait_event_type, w.wait_event,
       round(extract(epoch FROM now() - w.query_start) * 1000) AS wait_ms, w.datname AS database_name,
       w.usename AS login_name, b.usename AS blocker_login, b.state AS blocker_status,
       left(w.query, 1000) AS waiting_sql, left(b.query, 1000) AS blocker_sql
FROM pg_stat_activity w JOIN LATERAL unnest(pg_blocking_pids(w.pid)) AS bp(pid) ON true
JOIN pg_stat_activity b ON b.pid = bp.pid ORDER BY w.query_start LIMIT {n}
""",
    ("postgresql", "waits"): """
SELECT wait_event_type || ':' || wait_event AS wait_type, count(*) AS waiting_tasks,
       max(round(extract(epoch FROM now() - query_start) * 1000)) AS max_wait_ms
FROM pg_stat_activity WHERE wait_event IS NOT NULL AND backend_type = 'client backend' AND state <> 'idle'
GROUP BY 1 ORDER BY 2 DESC LIMIT {n}
""",
    ("postgresql", "top_queries"): """
SELECT calls AS execution_count, round(total_exec_time) AS total_elapsed_ms, round(mean_exec_time) AS avg_elapsed_ms,
       rows, shared_blks_hit + shared_blks_read AS blocks, left(query, 2000) AS sql_text
FROM {extension}.pg_stat_statements ORDER BY total_exec_time DESC LIMIT {n}
""",
    ("oracle", "requests"): """
SELECT s.sid AS session_id, s.username AS login_name, s.machine AS host_name, s.program AS program_name,
       s.status, s.event AS wait_type, s.wait_class, s.seconds_in_wait, s.blocking_session, s.last_call_et AS elapsed_seconds,
       SUBSTR(q.sql_text, 1, 1000) AS sql_text
FROM v$session s LEFT JOIN v$sql q ON q.sql_id = s.sql_id AND q.child_number = 0
WHERE s.type = 'USER' AND s.status = 'ACTIVE' AND s.sid <> SYS_CONTEXT('USERENV', 'SID') AND ROWNUM <= {n}
""",
    ("oracle", "blocking"): """
SELECT w.sid AS waiting_session_id, w.blocking_session AS blocking_session_id, w.event AS wait_type,
       w.seconds_in_wait, w.username AS login_name, b.username AS blocker_login, b.machine AS blocker_host,
       b.status AS blocker_status
FROM v$session w JOIN v$session b ON b.sid = w.blocking_session WHERE w.blocking_session IS NOT NULL AND ROWNUM <= {n}
""",
    ("oracle", "waits"): """
SELECT * FROM (SELECT event AS wait_type, wait_class, COUNT(*) AS waiting_tasks, MAX(seconds_in_wait) AS max_wait_seconds
FROM v$session WHERE type = 'USER' AND wait_class <> 'Idle' AND state = 'WAITING' GROUP BY event, wait_class
ORDER BY COUNT(*) DESC) WHERE ROWNUM <= {n}
""",
    ("oracle", "top_queries"): """
SELECT * FROM (SELECT executions AS execution_count, ROUND(cpu_time / 1000) AS total_cpu_ms,
       ROUND(elapsed_time / NULLIF(executions, 0) / 1000) AS avg_elapsed_ms,
       ROUND(buffer_gets / NULLIF(executions, 0)) AS avg_logical_reads, parsing_schema_name AS schema_name,
       sql_id, SUBSTR(sql_text, 1, 1000) AS sql_text
FROM v$sql ORDER BY cpu_time DESC) WHERE ROWNUM <= {n}
""",
    # Proven on PostgreSQL 16, Oracle 23ai Free and MySQL 8.4 labs. PostgreSQL: the newest log file but
    # `log_number` in the log directory, its last PG_LOG_TAIL_BYTES split into lines, newest first; the first
    # line of a cut tail is partial and left out. Needs logging_collector on (checked first) and pg_monitor +
    # pg_read_server_files, or a superuser.
    ("postgresql", "errorlog"): """
WITH f AS (
    SELECT name, size FROM pg_ls_logdir() WHERE name ~ '\\.(log|csv|json)$' ORDER BY modification DESC
    OFFSET {log_number} LIMIT 1),
l AS (
    SELECT f.name, f.size, x.line, x.nr FROM f, regexp_split_to_table(
        pg_read_file(current_setting('log_directory') || '/' || f.name, greatest(f.size - {tail}, 0),
                     least(f.size, {tail})), E'\\n') WITH ORDINALITY AS x(line, nr))
SELECT name AS log_file,
       substring(line FROM '^\\d{{4}}-\\d\\d-\\d\\d \\d\\d:\\d\\d:\\d\\d(?:\\.\\d+)?(?: [A-Za-z0-9+:-]+)?') AS log_time,
       left(line, 2000) AS text
FROM l WHERE line <> '' AND NOT (size > {tail} AND nr = 1)
  AND ({search} IS NULL OR strpos(lower(line), lower({search})) > 0)
ORDER BY nr DESC LIMIT {n}
""",
    # Oracle 12.2+: the alert log as rows. One alert log - log_number is 0 only.
    ("oracle", "errorlog"): """
SELECT TO_CHAR(originating_timestamp, 'YYYY-MM-DD"T"HH24:MI:SS.FF3TZH:TZM') AS log_time,
       message_level, component_id AS process_info, SUBSTR(message_text, 1, 2000) AS text
FROM v$diag_alert_ext WHERE ({search} IS NULL OR INSTR(UPPER(message_text), UPPER({search})) > 0)
ORDER BY originating_timestamp DESC FETCH FIRST {n} ROWS ONLY
""",
    # MySQL 8.0.22+: the error log as rows (what the server keeps in memory of it). log_number is 0 only.
    ("mysql", "errorlog"): """
SELECT DATE_FORMAT(logged, '%Y-%m-%dT%H:%i:%s') AS log_time, prio AS process_info, error_code, subsystem,
       LEFT(data, 2000) AS text
FROM performance_schema.error_log WHERE ({search} IS NULL OR LOCATE(LOWER({search}), LOWER(data)) > 0)
ORDER BY logged DESC LIMIT {n}
""",
    ("mysql", "requests"): """
SELECT id AS session_id, user AS login_name, host AS host_name, db AS database_name, command, state AS status,
       time AS elapsed_seconds, LEFT(info, 2000) AS sql_text
FROM information_schema.processlist WHERE command <> 'Sleep' AND id <> CONNECTION_ID() ORDER BY time DESC LIMIT {n}
""",
    # Proven on a MySQL 8.4.13 lab: InnoDB's row-lock waits, each with the session that holds the lock.
    # sys.innodb_lock_waits is MySQL 5.7+ and MariaDB 10.6+; a metadata lock is not in it - it shows in `waits` as
    # the session's state ("Waiting for table metadata lock"). MySQL 8.0 and later is asked by _MYSQL8_BLOCKING instead.
    ("mysql", "blocking"): """
SELECT waiting_pid AS waiting_session_id, blocking_pid AS blocking_session_id, wait_age_secs AS wait_seconds,
       locked_table, locked_index, locked_type, waiting_lock_mode, blocking_lock_mode,
       LEFT(waiting_query, 1000) AS waiting_sql, LEFT(blocking_query, 1000) AS blocker_sql
FROM sys.innodb_lock_waits ORDER BY wait_age_secs DESC LIMIT {n}
""",
    # What each running session waits on, as MySQL says it - its process-list state, and InnoDB's LOCK WAIT named as
    # such (its state alone reads "updating"). Not performance_schema.events_waits_current: its consumer ships OFF
    # (measured on the lab), so on a default server it answers nothing.
    ("mysql", "waits"): """
SELECT CASE WHEN t.trx_state = 'LOCK WAIT' THEN 'innodb row lock wait' ELSE p.state END AS wait_type,
       COUNT(*) AS waiting_tasks, MAX(p.time) AS max_wait_seconds
FROM information_schema.processlist p LEFT JOIN information_schema.innodb_trx t ON t.trx_mysql_thread_id = p.id
WHERE p.command NOT IN ('Sleep', 'Daemon') AND p.id <> CONNECTION_ID() AND COALESCE(p.state, '') <> ''
GROUP BY 1 ORDER BY 2 DESC LIMIT {n}
""",
    # InnoDB keeps the latest deadlock only, as text (all of them go to the error log with
    # innodb_print_all_deadlocks); `_mysql_deadlocks` reads it into a row per transaction. Needs PROCESS.
    ("mysql", "deadlocks"): "SHOW ENGINE INNODB STATUS",
    ("mysql", "top_queries"): """
SELECT count_star AS execution_count, ROUND(sum_timer_wait / 1000000000) AS total_elapsed_ms,
       ROUND(avg_timer_wait / 1000000000) AS avg_elapsed_ms, sum_rows_examined AS rows_examined, schema_name,
       LEFT(digest_text, 2000) AS sql_text
FROM performance_schema.events_statements_summary_by_digest ORDER BY sum_timer_wait DESC LIMIT {n}
""",
}


#: The same rows on MySQL 8.0 and later, from the transactions that wait and by key: there the view of `sys` reads every row lock of the
#: server, under the mutex each new lock needs (`lib.mysql_locks` says until when, and why this does not).
_MYSQL8_BLOCKING = """
SELECT STRAIGHT_JOIN r.trx_mysql_thread_id AS waiting_session_id, b.trx_mysql_thread_id AS blocking_session_id,
       TIMESTAMPDIFF(SECOND, r.trx_wait_started, CONVERT_TZ(UTC_TIMESTAMP(), '+00:00', 'SYSTEM')) AS wait_seconds,
       CONCAT('`', rl.object_schema, '`.`', rl.object_name, '`') AS locked_table, rl.index_name AS locked_index, rl.lock_type AS locked_type,
       rl.lock_mode AS waiting_lock_mode, bl.lock_mode AS blocking_lock_mode,
       LEFT(r.trx_query, 1000) AS waiting_sql, LEFT(b.trx_query, 1000) AS blocker_sql
FROM information_schema.innodb_trx r
JOIN performance_schema.data_lock_waits w ON w.requesting_engine_transaction_id = r.trx_id
LEFT JOIN information_schema.innodb_trx b ON b.trx_id = w.blocking_engine_transaction_id
LEFT JOIN performance_schema.data_locks rl ON rl.engine_lock_id = w.requesting_engine_lock_id AND rl.engine = w.engine
LEFT JOIN performance_schema.data_locks bl ON bl.engine_lock_id = w.blocking_engine_lock_id AND bl.engine = w.engine
WHERE r.trx_state = 'LOCK WAIT' ORDER BY wait_seconds DESC LIMIT {n}
"""


#: Oracle 8.1.7 behind the legacy bridge (2026-12-09, each read on an 8.1.7 instance): no WAIT_CLASS, no
#: BLOCKING_SESSION, no SQL_ID, no CPU_TIME or ELAPSED_TIME on V$SQL, no ANSI joins, no FETCH FIRST - the views above
#: fail there. The wait is V$SESSION_WAIT's, a blocker is read off V$LOCK, a statement is named by its hash value and
#: ranked by logical reads; idle waits are named, as 8i has no class for them.
_ACTIVITY_ORACLE8I = {
    "requests": """
SELECT s.sid AS session_id, s.username AS login_name, s.machine AS host_name, s.program AS program_name, s.status,
       w.event AS wait_type, w.seconds_in_wait, s.last_call_et AS elapsed_seconds, SUBSTR(q.sql_text, 1, 1000) AS sql_text
FROM v$session s, v$session_wait w, v$sql q
WHERE w.sid = s.sid AND q.address(+) = s.sql_address AND q.hash_value(+) = s.sql_hash_value AND q.child_number(+) = 0
  AND s.type = 'USER' AND s.status = 'ACTIVE' AND s.audsid <> USERENV('SESSIONID') AND ROWNUM <= {n}
""",
    "blocking": """
SELECT w.sid AS waiting_session_id, b.sid AS blocking_session_id, ww.event AS wait_type, ww.seconds_in_wait,
       ws.username AS login_name, bs.username AS blocker_login, bs.machine AS blocker_host, bs.status AS blocker_status
FROM v$lock w, v$lock b, v$session ws, v$session bs, v$session_wait ww
WHERE b.block = 1 AND w.request > 0 AND w.id1 = b.id1 AND w.id2 = b.id2 AND w.type = b.type
  AND ws.sid = w.sid AND bs.sid = b.sid AND ww.sid = w.sid AND ROWNUM <= {n}
""",
    "waits": """
SELECT * FROM (SELECT event AS wait_type, COUNT(*) AS waiting_tasks, MAX(seconds_in_wait) AS max_wait_seconds
FROM v$session_wait WHERE state = 'WAITING' AND event NOT LIKE 'SQL*Net message from %'
  AND event NOT IN ('rdbms ipc message', 'pmon timer', 'smon timer', 'pipe get', 'null event', 'Null event',
                    'client message', 'wakeup time manager', 'dispatcher timer', 'virtual circuit status',
                    'lock manager wait for remote message', 'jobq slave wait', 'queue messages', 'PX Idle Wait',
                    'slave wait')
GROUP BY event ORDER BY COUNT(*) DESC) WHERE ROWNUM <= {n}
""",
    "top_queries": """
SELECT * FROM (SELECT q.executions AS execution_count, q.buffer_gets AS total_logical_reads,
       q.disk_reads AS total_physical_reads, ROUND(q.buffer_gets / DECODE(q.executions, 0, NULL, q.executions))
       AS avg_logical_reads, u.username AS schema_name, q.hash_value AS sql_hash_value,
       SUBSTR(q.sql_text, 1, 1000) AS sql_text
FROM v$sql q, all_users u WHERE u.user_id(+) = q.parsing_schema_id ORDER BY q.buffer_gets DESC) WHERE ROWNUM <= {n}
""",
}
_ORACLE8I_ALERT_DEST = """
SELECT p.value AS background_dump_dest, i.instance_name, i.version FROM v$parameter p, v$instance i
WHERE p.name = 'background_dump_dest'
"""


NO_STATEMENTS = ("top_queries on PostgreSQL reads pg_stat_statements, which this database does not have: it needs "
                 "shared_preload_libraries = 'pg_stat_statements' and CREATE EXTENSION pg_stat_statements - a change the "
                 "DBA makes.")


def _statements_schema(parsed: dict[str, Any]) -> str:
    """The schema ``pg_stat_statements`` was created in - the one view here that is not the catalog's."""
    rows = (_run(parsed, "SELECT quote_ident(n.nspname) AS schema_name FROM pg_extension e JOIN pg_namespace n "
                         "ON n.oid = e.extnamespace WHERE e.extname = 'pg_stat_statements'",
                 database=parsed["database"]) or [[]])[0]
    if not rows:
        raise DbInspectError(NO_STATEMENTS)
    return str(rows[0]["schema_name"])


def _oracle8i_alert_log(parsed: dict[str, Any]) -> None:
    """An 8i instance keeps its alert log as a file only - said, with where it is, rather than a view that fails."""
    try:
        row = ((_run(parsed, _ORACLE8I_ALERT_DEST, max_rows=1) or [[]])[0] or [{}])[0]
    except DbInspectError as exc:
        row = {"error": str(exc)}
    sid = str(row.get("instance_name") or "<SID>")
    where = (f"in {row['background_dump_dest']} - {sid}ALRT.LOG on Windows, alert_{sid}.log on Unix"
             if row.get("background_dump_dest") else f"in its background_dump_dest (not read: {row.get('error', '')})")
    raise DbInspectError(f"errorlog: Oracle {row.get('version') or '8i'} has no view of its alert log (V$DIAG_ALERT_EXT "
                         f"is 11g and later); it is a file {where}. Read it on the host with read-file or fetch-file.")


def db_activity(request: Any) -> dict[str, Any]:
    """What the server is doing now - one ``view`` of it."""
    parsed, resolved, db_type = _setup(request, "db-activity")
    view = str(request.get("view") or "requests").strip().lower()
    if view not in VIEWS:
        raise DbInspectError(f"view must be one of {', '.join(VIEWS)}; got {view!r}.")
    oracle8i = db_type == "oracle" and sql_access_rules.is_legacy(resolved.get("sql_access") or parsed.get("sql_access"))
    if oracle8i and view == "errorlog":
        _oracle8i_alert_log(parsed)
    sql = _ACTIVITY_ORACLE8I.get(view) if oracle8i else _ACTIVITY.get((db_type, view))
    if sql is None and oracle8i:
        raise DbInspectError(f"db-activity has no {view!r} view for Oracle 8i; it has: "
                             f"{', '.join([*_ACTIVITY_ORACLE8I, 'errorlog (where the file is)'])}.")
    if sql is None:
        raise DbInspectError(f"db-activity has no {view!r} view for {db_type}; it has: "
                             f"{', '.join(v for e, v in _ACTIVITY if e == db_type) or 'none'}.")
    if (db_type, view) == ("mysql", "blocking"):
        listed = (_run(parsed, mysql_locks.HAS_DATA_LOCK_WAITS, max_rows=1) or [[]])[0]
        if listed and mysql_locks.has_data_lock_waits(next(iter(listed[0].values()))):
            sql = _MYSQL8_BLOCKING
    limit = _limit(request)
    # deadlocks: max_rows counts deadlocks, and each is a row per process - two or more.
    rows_cap = limit * 8 if view == "deadlocks" else limit
    log_number, search = _errorlog_fields(request, view)
    if view == "errorlog" and db_type in ("oracle", "mysql") and log_number:
        raise DbInspectError(f"{db_type} keeps one error log here; log_number is 0 only, got {log_number}.")
    if (db_type, view) == ("postgresql", "errorlog"):
        _postgresql_log_collected(parsed)
    if (db_type, view) == ("sqlserver", "deadlocks"):
        _deadlocks_kept(parsed)
    extension = _statements_schema(parsed) if (db_type, view) == ("postgresql", "top_queries") else ""
    text = sql.format(n=limit, extension=extension, log_number=log_number, tail=PG_LOG_TAIL_BYTES, search=_search_literal(search, db_type))
    try:
        rows = (_run(parsed, text, database=parsed["database"], max_rows=rows_cap) or [[]])[0]
    except DbInspectError as exc:
        if view == "errorlog" and ("readerrorlog" in str(exc) or "(229)" in str(exc)):
            raise DbInspectError("this login may not read the error log: SQL Server 2022 and later need VIEW ANY "
                                 "ERROR LOG (GRANT VIEW ANY ERROR LOG TO <login>), earlier versions securityadmin - "
                                 "a grant the DBA makes. The server said: " + str(exc)) from exc
        if view == "errorlog" and db_type != "sqlserver":
            _errorlog_refused(db_type, exc)
        if db_type == "mysql" and "PROCESS" in str(exc):
            raise DbInspectError(f"{view} on MySQL needs the PROCESS privilege (GRANT PROCESS ON *.* TO <login>) - a "
                                 "grant the DBA makes. The server said: " + str(exc)) from exc
        if "pg_stat_statements" in str(exc):
            raise DbInspectError(NO_STATEMENTS) from exc
        raise
    if (db_type, view) == ("mysql", "deadlocks"):
        rows = _mysql_deadlocks(rows)
    answer = {**_head(resolved, db_type, parsed["database"]), "view": view, "rows": rows, "count": len(rows)}
    if (db_type, view) == ("mysql", "deadlocks"):
        answer["note"] = ("InnoDB keeps the latest deadlock only; innodb_print_all_deadlocks = ON writes every one "
                          "to the error log.")
    if view == "errorlog":
        answer.update(log_number=log_number, search=search)
    return answer


def _deadlocks_kept(parsed: dict[str, Any]) -> None:
    """Refuse the deadlocks view on a SQL Server whose own functions it is not written in, naming the version: 2008 R2 answered
    with a syntax error, and that server keeps no file of system_health at all."""
    row = (_run(parsed, "SELECT CAST(SERVERPROPERTY('ProductVersion') AS varchar(32)) AS version", max_rows=1) or [[]])[0]
    version = str(next(iter(row[0].values()), "") if row else "")
    major = version.partition(".")[0]
    if major.isdigit() and int(major) < 14:
        raise DbInspectError(f"db-activity reads deadlocks from SQL Server 2017 (14) on; this instance is {version}. What it kept of "
                             "them: LOCK_DEADLOCK_RECENT in the store, and the error log where trace flag 1222 is on.")


_DEADLOCK_PARTS = re.compile(r"^\*\*\* \((\d+)\) (TRANSACTION|HOLDS THE LOCK\(S\)|WAITING FOR THIS LOCK TO BE GRANTED):",
                             re.MULTILINE)
_THREAD = re.compile(r"MySQL thread id (\d+), OS thread handle \d+, query id \d+ (\S+) (\S+)")
_LOCK = re.compile(r"^(RECORD LOCKS .*? index (\S+) of table (\S+) .*?(lock(?:_mode| mode) .*)|TABLE LOCK table (\S+) "
                   r".*?(lock mode .*))$", re.MULTILINE)


def _lock_said(text: str) -> str:
    """``RECORD `db`.`t` PRIMARY lock_mode X locks rec but not gap`` - the lock lines of one part, the bytes left out."""
    said = []
    for match in _LOCK.finditer(text):
        if match.group(2):
            said.append(f"RECORD {match.group(3)} {match.group(2)} {match.group(4).removesuffix(' waiting')}")
        else:
            said.append(f"TABLE {match.group(5)} {match.group(6).removesuffix(' waiting')}")
    return "; ".join(said)


def _mysql_deadlocks(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The latest deadlock of ``SHOW ENGINE INNODB STATUS``, a row per transaction - in SQL Server's ``deadlocks``
    shape where it has the same facts (session, login, host, statement, what it held and waited for, the victim).

    MySQL 5.7 prints no HOLDS part for the first transaction; its ``holds`` is then empty, never guessed."""
    status = str(next(iter(rows[0].values()), "")) if rows else ""
    if rows and "status" in rows[0]:
        status = str(rows[0]["status"] or "")
    section = status.partition("LATEST DETECTED DEADLOCK")[2].partition("\nTRANSACTIONS\n")[0]
    if not section.strip():
        return []
    lines = section.strip("-\n").split("\n")
    when = lines[0].strip()[:19] if lines else ""
    victim = re.search(r"\*\*\* WE ROLL BACK TRANSACTION \((\d+)\)", section)
    parts = list(_DEADLOCK_PARTS.finditer(section))
    found: dict[str, dict[str, Any]] = {}
    for index, match in enumerate(parts):
        end = parts[index + 1].start() if index + 1 < len(parts) else section.find("*** WE ROLL BACK")
        body = section[match.end():end if end > 0 else len(section)]
        row = found.setdefault(match.group(1), {
            "deadlock_time": when, "transaction": int(match.group(1)),
            "victim": 1 if victim and victim.group(1) == match.group(1) else 0,
            "session_id": None, "host_name": "", "login_name": "", "statement": "", "holds": "", "waits_for": ""})
        if match.group(2) == "TRANSACTION":
            thread = _THREAD.search(body)
            if thread:
                row.update(session_id=int(thread.group(1)), host_name=thread.group(2), login_name=thread.group(3))
                row["statement"] = body[thread.end():].split("\n", 1)[-1].strip()[:2000]
        elif match.group(2).startswith("HOLDS"):
            row["holds"] = _lock_said(body)
        else:
            row["waits_for"] = _lock_said(body)
    return sorted(found.values(), key=lambda row: (-row["victim"], row["transaction"]))


def _search_literal(search: str, db_type: str) -> str:
    """A search as the engine's string literal (``lib.sql_text.sql_literal``), or NULL."""
    if not search:
        return "NULL"
    return ("N" if db_type == "sqlserver" else "") + sql_literal(search, db_type)


def _postgresql_log_collected(parsed: dict[str, Any]) -> None:
    """With logging_collector off the server writes its log to stderr - a container's or a service's log, never a
    file this command can read. Said, rather than answering an empty or a stale directory."""
    rows = (_run(parsed, "SELECT current_setting('logging_collector') AS collector, "
                         "current_setting('log_destination') AS destination", database=parsed["database"]) or [[]])[0]
    if rows and str(rows[0].get("collector") or "").lower() != "on":
        raise DbInspectError("errorlog on PostgreSQL reads the files logging_collector writes, and it is off here: "
                             f"the log goes to {rows[0].get('destination') or 'stderr'} (a container's or a service's "
                             "own log). Turning it on (ALTER SYSTEM SET logging_collector = on) takes a restart - "
                             "the DBA's call.")


def _errorlog_refused(db_type: str, exc: Exception) -> None:
    said = str(exc)
    if db_type == "postgresql" and "permission denied" in said:
        raise DbInspectError("errorlog on PostgreSQL lists the log directory (pg_ls_logdir: pg_monitor) and reads a "
                             "file (pg_read_file: pg_read_server_files) - grants the DBA makes. The server said: "
                             + said) from exc
    if db_type == "oracle" and ("ORA-00942" in said or "ORA-01031" in said):
        raise DbInspectError("errorlog on Oracle reads V$DIAG_ALERT_EXT (12.2 and later), which this login may not "
                             "see: GRANT SELECT ON V_$DIAG_ALERT_EXT, or SELECT_CATALOG_ROLE - the DBA's grant. The "
                             "server said: " + said) from exc
    if db_type == "mysql" and ("error_log" in said or "denied" in said):
        raise DbInspectError("errorlog on MySQL reads performance_schema.error_log - MySQL 8.0.22 and later, not "
                             "MariaDB - with SELECT on it (GRANT SELECT ON performance_schema.error_log TO <login>). "
                             "The server said: " + said) from exc


def _errorlog_fields(request: dict[str, Any], view: str) -> tuple[int, str]:
    """``(log_number, search)`` of an errorlog request; refused on any other view, where they would be ignored."""
    log_number, search = request.get("log_number"), request.get("search")
    if view != "errorlog":
        if log_number is not None or search not in (None, ""):
            raise DbInspectError(f"log_number and search belong to view errorlog; this is view {view!r}.")
        return 0, ""
    if log_number is None:
        log_number = 0
    if isinstance(log_number, bool) or not isinstance(log_number, int) or not 0 <= log_number <= MAX_LOG_NUMBER:
        raise DbInspectError(f"log_number is a whole number 0 (the current log) to {MAX_LOG_NUMBER}; got {log_number!r}.")
    search = "" if search is None else search
    if not isinstance(search, str) or len(search) > MAX_SEARCH_CHARS:
        raise DbInspectError(f"search is text of at most {MAX_SEARCH_CHARS} characters; got {search!r}.")
    return log_number, search


def _limit(request: dict[str, Any]) -> int:
    value = request.get("max_rows", DEFAULT_MAX_ROWS)
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 1000:
        raise DbInspectError(f"max_rows is a whole number 1 to 1000; got {value!r}.")
    return value


# --------------------------------------------------------------------------- #
# query-plan
# --------------------------------------------------------------------------- #
_EXPLAINED = re.compile(r"[(\s]*(?:SELECT|WITH|VALUES|INSERT|UPDATE|DELETE|MERGE|REPLACE)\b", re.IGNORECASE)


def _statement(request: dict[str, Any], db_type: str) -> str:
    text = str(request.get("sql_text") or "").strip().rstrip(";").strip()
    if not text:
        raise DbInspectError('"sql_text" is required: the one statement to compile.')
    if db_type == "sqlserver":
        # The plan is asked with SHOWPLAN_XML on, in a batch of its own. A GO line in the statement would
        # make a batch that could switch it off and run what follows.
        # Its lines are cut where run-sql cuts them (lib.sql_reading) - at a line separator too, which the search for a GO
        # line here did not see.
        try:
            text = sql_reading.statement(text, db_type).text
        except ReadOnlyRefusal as exc:
            raise DbInspectError(f"the statement is compiled with SHOWPLAN on, in a batch of its own: {exc}") from None
        if re.search(r"(?i)\b(SHOWPLAN\w*|NOEXEC|PARSEONLY|FMTONLY)\b", text):
            raise DbInspectError("the statement is compiled with SHOWPLAN on: a SHOWPLAN, NOEXEC, "
                                 "PARSEONLY or FMTONLY setting in it is refused.")
    elif db_type in ("postgresql", "mysql", "oracle"):
        # A GO line is a batch of its own to sql_run on every engine, so it would run whatever follows it (until
        # 2.7 only Oracle's was refused: EXPLAIN SELECT 1 / GO / DROP TABLE t / GO / COMMIT ran the DROP).
        # Read by the engine's own quotes (lib.sql_reading): split by PostgreSQL's alone, a DROP stood in what was
        # taken for a string.
        try:
            read = sql_reading.statement(text, db_type)
        except ReadOnlyRefusal as exc:
            raise DbInspectError(f"one statement only: EXPLAIN compiles one, and a second would run - {exc}") from None
        if any(";" in code for code in read.codes):
            raise DbInspectError("one statement only: EXPLAIN compiles one, and a second would run.")
        if not all(_EXPLAINED.match(code) for code in read.codes):
            raise DbInspectError("a plan is of one SELECT, WITH, VALUES, INSERT, UPDATE, DELETE, MERGE or REPLACE.")
        return read.text
    return text


def _sqlserver_plan_summary(plan: str) -> dict[str, Any]:
    """The estimated cost, the operators that cost most, and the indexes the optimizer asks for."""
    try:
        root = ET.fromstring(plan)
    except ET.ParseError:
        return {}
    ns = {"p": root.tag.split("}")[0].strip("{")} if root.tag.startswith("{") else {}
    q = "p:" if ns else ""
    statements = root.findall(f".//{q}StmtSimple", ns)
    cost = sum(float(s.get("StatementSubTreeCost") or 0) for s in statements)
    operators = sorted(({"operator": op.get("PhysicalOp"), "logical": op.get("LogicalOp"),
                         "estimated_rows": float(op.get("EstimateRows") or 0),
                         "subtree_cost": float(op.get("EstimatedTotalSubtreeCost") or 0)}
                        for op in root.findall(f".//{q}RelOp", ns)), key=lambda item: -item["subtree_cost"])
    missing = []
    for group in root.findall(f".//{q}MissingIndexGroup", ns):
        for index in group.findall(f"{q}MissingIndex", ns):
            cols = {usage.get("Usage"): ", ".join(c.get("Name", "").strip("[]") for c in usage.findall(f"{q}Column", ns))
                    for usage in index.findall(f"{q}ColumnGroup", ns)}
            missing.append({"impact_pct": float(group.get("Impact") or 0),
                            "table": f"{index.get('Schema', '').strip('[]')}.{index.get('Table', '').strip('[]')}",
                            "equality": cols.get("EQUALITY", ""), "inequality": cols.get("INEQUALITY", ""),
                            "include": cols.get("INCLUDE", "")})
    return {"estimated_cost": round(cost, 4), "top_operators": operators[:10], "missing_indexes": missing}


def _oracle_plan(parsed: dict[str, Any], text: str, database: str) -> tuple[str, dict[str, Any]]:
    """``EXPLAIN PLAN`` under a statement id of its own, the plan as DBMS_XPLAN prints it, and its rows for the
    summary - three batches of one run, which sql_run rolls back."""
    statement_id = "dbabrain_" + uuid.uuid4().hex[:12]
    sets = _run(parsed, f"EXPLAIN PLAN SET STATEMENT_ID = '{statement_id}' FOR {text}\nGO\n"
                        f"SELECT plan_table_output FROM TABLE(DBMS_XPLAN.DISPLAY('PLAN_TABLE', '{statement_id}', "
                        "'TYPICAL'))\nGO\n"
                        "SELECT id, operation, options, object_name, cost, cardinality FROM plan_table "
                        f"WHERE statement_id = '{statement_id}' ORDER BY id", database=database)
    lines = [str(row.get("plan_table_output") or "") for rows in sets[:-1] for row in rows]
    steps = sets[-1] if sets else []
    top = next((row for row in steps if row.get("id") == 0), {})
    operators = sorted(({"operator": " ".join(str(row.get(k) or "") for k in ("operation", "options")).strip(),
                         "object": row.get("object_name") or "", "estimated_rows": row.get("cardinality"),
                         "subtree_cost": row.get("cost")} for row in steps if row.get("id") != 0),
                       key=lambda item: -(item["subtree_cost"] or 0))
    return "\n".join(lines), {"estimated_cost": top.get("cost"), "estimated_rows": top.get("cardinality"),
                              "top_operators": operators[:10], "missing_indexes": []}


def query_plan(request: Any) -> dict[str, Any]:
    """The estimated plan of one statement, which is compiled and never run."""
    parsed, resolved, db_type = _setup(request, "query-plan")
    text = _statement(request, db_type)
    database = parsed["database"]
    if db_type == "sqlserver":
        sets = _run(parsed, f"SET SHOWPLAN_XML ON\nGO\n{text}\nGO\nSET SHOWPLAN_XML OFF", database=database)
        plans = [str(next(iter(row.values()), "")) for rows in sets for row in rows]
        plan = "\n".join(plan for plan in plans if plan)
        summary = _sqlserver_plan_summary(plans[0]) if plans else {}
        form = "showplan_xml"
    elif db_type == "postgresql":
        rows = (_run(parsed, f"EXPLAIN (FORMAT JSON) {text}", database=database, login_names=True) or [[]])[0]
        value = next(iter(rows[0].values()), "") if rows else ""
        plan = value if isinstance(value, str) else json.dumps(value)
        try:
            top = (json.loads(plan) or [{}])[0].get("Plan", {})
            summary = {"estimated_cost": top.get("Total Cost"), "estimated_rows": top.get("Plan Rows"),
                       "top_operators": [{"operator": top.get("Node Type"), "subtree_cost": top.get("Total Cost")}],
                       "missing_indexes": []}
        except (ValueError, AttributeError, IndexError):
            summary = {}
        form = "explain_json"
    elif db_type == "mysql":
        rows = (_run(parsed, f"EXPLAIN FORMAT=JSON {text}", database=database) or [[]])[0]
        plan = str(next(iter(rows[0].values()), "")) if rows else ""
        summary = {}
        form = "explain_json"
    elif db_type == "oracle":
        plan, summary = _oracle_plan(parsed, text, database)
        form = "dbms_xplan"
    else:
        raise DbInspectError(f"query-plan has no plan for {db_type}.")
    cut = len(plan) > MAX_PLAN_CHARS
    return {**_head(resolved, db_type, database), "format": form, "plan": plan[:MAX_PLAN_CHARS],
            "plan_truncated": cut, **summary}
