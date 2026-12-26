"""``copy-schema`` on PostgreSQL, MySQL and Oracle - the same request, plan and answer as SQL Server's.

:mod:`dbabrain.common.schema_copy` reproduces one SQL Server schema on another instance in nine ordered
phases. This module is the same command for the other engines: the request is parsed by the same
:class:`~dbabrain.common.schema_copy.SchemaCopyRequest`, **a plan is the default and reads only the
source**, and the answer has the same keys. What differs is where each engine keeps the definition of
an object, so each engine has a reader here that turns its catalog into the phases' statements - over
the driver, as SQL Server's does, never a client tool (``pg_dump``, ``mysqldump``, ``expdp``) that would
have to exist, in the right version, wherever dbabrain runs.

**The phases keep their names and their order**, and a phase an engine has no counterpart for is said
in the plan's notes, never silently empty:

* ``partitions`` - PostgreSQL: a partitioned table and its partitions are tables (``PARTITION BY``,
  ``PARTITION OF``), carried in ``tables``. No separate objects to create first.
* ``change_tracking_database`` / ``change_tracking_tables`` - no counterpart: SQL Server's change
  tracking is an engine feature a procedure can depend on at create time; the other engines' logical
  replication and audit triggers are the database's own design, carried (triggers) or not (publications).
* ``tables`` - types the columns need (PostgreSQL enums), standalone sequences, the tables with their
  defaults, identity and generated columns, then primary key, unique and exclusion constraints.
* ``indexes``, ``checks``, ``data``, ``modules`` (views, functions, procedures, triggers), ``foreign_keys``
  - as on SQL Server, foreign keys last so the load order cannot violate one.

**Names land in the destination schema without rewriting definitions.** The source is read with its
schema as the session's ``search_path`` (PostgreSQL), so the catalog renders names of that schema
unqualified, and the destination runs every statement with its own schema as ``search_path``. What
a definition names in *another* schema stays named so - and a function body is text the catalog does not
parse: a schema written inside it is copied as written, which the plan says.

**Re-running resumes.** An object already on the destination is counted as there, not as a failure;
a ``with_data`` table that already has rows is left alone (``skip_nonempty_tables``, default true), and
one table's rows go in as one transaction, so a run that died left it whole or empty.

**The copy runs none of the source's code** unless ``run_source_code`` is true
(:class:`~dbabrain.common.schema_copy.SourceCode`); each reader says what of its engine could.
"""

from __future__ import annotations

import re
import time
from contextlib import contextmanager
from dataclasses import replace
from typing import Any, Callable, Iterator, Mapping, Sequence

from dbabrain.common import db_connect, sql_run, table_load
from dbabrain.common.schema_copy import (PhaseRun, Rights, SchemaCopyError, SchemaCopyRequest, SourceCode, Step,
                                          in_run_order, plan_steps, refuse_rows, rows_said, run_in_order, verified,
                                          whole_or_none, AFTER_MODULES)
from dbabrain.lib import name_filter
from dbabrain.lib.sql_text import sql_literal

ENGINES = ("postgresql", "mysql", "oracle")


def _rows(cursor: Any, sql: str, db_type: str) -> list[Mapping[str, Any]]:
    rows = sql_run.query_rows(cursor, sql, db_type=db_type)
    # Oracle answers an unquoted alias in upper case; the readers name columns in lower case.
    return [{str(k).lower(): v for k, v in row.items()} for row in rows] if db_type == "oracle" else list(rows)


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", "replace")
    if hasattr(value, "read"):
        return str(value.read())
    return str(value)


# ------------------------------------------------------------------------------- PostgreSQL


#: What :func:`called_in` reads of an expression as PostgreSQL stores it: where a node opens and closes - a brace inside
#: a name has a backslash before it - and the function a node calls.
_NODE = re.compile(r"(?<!\\)\{(\w+)|(?<!\\)(\})|:(?:funcid|opfuncid) (\d+)")
#: A generated column's word by ``attgenerated``; neither is in the rows, the server works both out.
GENERATED = {"s": "STORED", "v": "VIRTUAL"}
#: Nodes that call a function they do not name.
_CALLS_UNNAMED = {"COERCETODOMAIN": "a domain's own check", "ROWCOMPAREEXPR": "the operators of a comparison of rows"}


def called_in(tree: str) -> dict[int | str, bool]:
    """The functions a stored expression of PostgreSQL calls, by oid; true for one it calls without naming a column.

    Read from the node tree, not from the text or from ``pg_depend``: a text says a name, not whose, and the catalog
    keeps no dependency on a function of its own - where ``lo_export`` is, which a check may call.
    """
    calls: dict[int | str, bool] = {}
    open_nodes: list[list[Any]] = []                    # [what it calls, whether a column stands below it]
    for node, closes, function in _NODE.findall(tree):
        if node:
            if node == "VAR":
                for above in open_nodes:
                    above[1] = True
            open_nodes.append([_CALLS_UNNAMED.get(node), False])
        elif function:
            if open_nodes and int(function):
                open_nodes[-1][0] = int(function)
        elif open_nodes:
            called, names_a_column = open_nodes.pop()
            if called:
                calls[called] = calls.get(called, False) or not names_a_column
    return calls


class PostgreSQL:
    """The catalog through ``pg_get_*def``: the server's own rendering of each object."""

    db_type = "postgresql"
    #: The three words of :func:`~dbabrain.common.schema_copy.whole_or_none`.
    TRANSACTION = ("BEGIN", "COMMIT", "ROLLBACK")
    #: The tables :meth:`plan` left out with a partition key it does not run.
    left_tables: Sequence[str] = ()
    NO_COUNTERPART = {
        "partitions": "a partitioned table and its partitions are tables on PostgreSQL - carried in tables",
        "change_tracking_database": "no counterpart on PostgreSQL",
        "change_tracking_tables": "no counterpart on PostgreSQL",
    }

    @staticmethod
    def quote(name: str) -> str:
        return '"' + str(name).replace('"', '""') + '"'

    def literal(self, value: Any) -> str:
        return sql_literal(value, self.db_type)

    def qualify(self, schema: str, name: str) -> str:
        return f"{self.quote(schema)}.{self.quote(name)}"

    #: What this reader calls by a bare name is the catalog's and nothing else's. With the source schema in
    #: the path a function of that schema - its owner's code - answered instead, as the login of the copy,
    #: and a plan ran it: ``quote_ident`` of a schema's own made its owner a superuser.
    #: And a table's checks are not worked out to plan a statement that only reads it, which a database's
    #: owner may have switched on (:meth:`source_code` has the rest of what a read runs).
    ON_CONNECT = ("SET search_path = pg_catalog", "SET constraint_exclusion = off")

    def session(self, cursor: Any, schema: str) -> None:
        # The schema alone: PostgreSQL then looks in pg_catalog before it, and still creates in the schema.
        # Written after it, pg_catalog is searched second and the schema's own functions answer for its.
        cursor.execute(f"SET search_path = {self.quote(schema)}")

    def _as_the_schema_reads(self, cursor: Any, schema: str, columns: str, rows: str, order: str = ""
                             ) -> list[Mapping[str, Any]]:
        """``columns`` over ``rows`` (a query, read as ``q``), rendered with ``schema`` as the search_path.

        The catalog writes a name bare when the path finds it, so a definition names this schema nowhere and
        the destination's own path places it. The path is changed inside the statement, where every name of the
        statement is already bound to pg_catalog: ``OFFSET 0`` keeps ``rows`` a step of its own, which sets the
        path before ``columns`` reads a row of it, and ``true`` gives it back when the statement ends.
        """
        return _rows(cursor, f"""
            SELECT {columns}
              FROM (SELECT s.*, set_config('search_path', {self.literal(self.quote(schema))}, true) AS path
                      FROM ({rows}) s OFFSET 0) q{' ORDER BY ' + order if order else ''}""", self.db_type)

    def schema_exists(self, cursor: Any, schema: str) -> bool:
        return bool(_rows(cursor, f"SELECT 1 AS x FROM pg_namespace WHERE nspname = {self.literal(schema)}",
                          self.db_type))

    def create_schema(self, schema: str) -> list[str]:
        return [f"CREATE SCHEMA IF NOT EXISTS {self.quote(schema)}"]

    def _relations(self, cursor: Any, schema: str) -> list[Mapping[str, Any]]:
        return self._as_the_schema_reads(
            cursor, schema, "q.oid::bigint AS oid, q.name, q.kind, q.is_partition, q.persistence, "
                            "pg_get_partkeydef(q.oid) AS partkey, pg_get_expr(q.relpartbound, q.oid) AS bound, "
                            "q.parent, q.options, q.policies_apply", f"""
            SELECT c.oid, c.relname AS name, c.relkind AS kind, c.relispartition AS is_partition,
                   c.relpersistence AS persistence, c.relpartbound, row_security_active(c.oid) AS policies_apply,
                   (SELECT p.relname FROM pg_inherits i JOIN pg_class p ON p.oid = i.inhparent
                     WHERE i.inhrelid = c.oid LIMIT 1) AS parent,
                   array_to_string(c.reloptions, ', ') AS options
              FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = {self.literal(schema)} AND c.relkind IN ('r', 'p')
               AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = c.oid AND d.deptype = 'e')""", "q.name")

    def tables(self, cursor: Any, schema: str) -> list[str]:
        return [str(row["name"]) for row in self._relations(cursor, schema)]

    def modules(self, cursor: Any, schema: str) -> list[dict[str, Any]]:
        rows = _rows(cursor, f"""
            SELECT c.relname AS name, CASE c.relkind WHEN 'v' THEN 'view' ELSE 'materialized view' END AS kind,
                   c.oid::bigint AS oid, false AS definer
              FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = {self.literal(schema)} AND c.relkind IN ('v', 'm')
               AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = c.oid AND d.deptype = 'e')
            UNION ALL
            SELECT p.proname, CASE p.prokind WHEN 'p' THEN 'procedure' ELSE 'function' END, p.oid::bigint,
                   p.prosecdef
              FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
             WHERE n.nspname = {self.literal(schema)} AND p.prokind IN ('f', 'p', 'w')
               AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e')
             ORDER BY 3""", self.db_type)
        return [{"name": str(r["name"]), "kind": str(r["kind"]), "oid": int(r["oid"]),
                 "definer": bool(r.get("definer"))} for r in rows]

    # -- code of the source -------------------------------------------------------------------------

    def source_code(self, cursor: Any, schema: str) -> dict[tuple[str, str, str], dict[str, Any]]:
        """The objects of ``schema`` whose expression calls what is not the server's own, by kind, table and name: what
        each ``calls``, and whether the server may run it ``on_read``.

        PostgreSQL runs such a function as whoever writes the row, and for an index as the table's owner, when it is
        built too: at both, the login of a copy. **It also runs one when the table is only named in a statement**: an
        index's expression, a partition key and statistics are worked out as far as they go while the statement is
        planned - a call on constants, and the calls inside a SQL function, whose body is put in its place.

        A function is the server's own when it is the catalog's, or an extension's and a superuser's - an extension's
        owner may add a function of theirs to it - and is not volatile: ``lo_export`` writes a file, and a check may call
        it. ``table_to_xml`` and its like read a table or a view they are given the name of and are called stable: they
        are known by the xml they answer.
        """
        in_schema = self.literal(schema)
        rows = _rows(cursor, f"""
            SELECT 'check' AS kind, c.relname::text AS table_name, k.conname::text AS name, k.conbin::text AS tree
              FROM pg_constraint k JOIN pg_class c ON c.oid = k.conrelid
              JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = {in_schema} AND k.contype = 'c'
            UNION ALL
            SELECT 'index', c.relname::text, i.relname::text, concat_ws(' ', x.indexprs::text, x.indpred::text)
              FROM pg_index x JOIN pg_class i ON i.oid = x.indexrelid JOIN pg_class c ON c.oid = x.indrelid
              JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = {in_schema}
            UNION ALL
            SELECT 'column', c.relname::text, a.attname::text, d.adbin::text
              FROM pg_attrdef d JOIN pg_class c ON c.oid = d.adrelid
              JOIN pg_attribute a ON a.attrelid = d.adrelid AND a.attnum = d.adnum
              JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = {in_schema} AND a.attgenerated IN ('s', 'v')
            UNION ALL
            SELECT 'partition key', c.relname::text, '', p.partexprs::text
              FROM pg_partitioned_table p JOIN pg_class c ON c.oid = p.partrelid
              JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = {in_schema}
            UNION ALL
            SELECT 'statistics', c.relname::text, s.stxname::text, to_jsonb(s) ->> 'stxexprs'
              FROM pg_statistic_ext s JOIN pg_class c ON c.oid = s.stxrelid
              JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = {in_schema}""", self.db_type)
        called = {(str(row["kind"]), str(row["table_name"]), str(row["name"])): called_in(_text(row.get("tree")))
                  for row in rows}
        oids = sorted({oid for calls in called.values() for oid in calls if isinstance(oid, int)})
        foreign = {int(row["oid"]): row for row in (_rows(cursor, f"""
            SELECT p.oid::bigint AS oid, n.nspname || '.' || p.proname AS name, l.lanname = 'sql' AS opened
              FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace JOIN pg_language l ON l.oid = p.prolang
             WHERE p.oid IN ({', '.join(map(str, oids))})
               AND NOT ((n.nspname = 'pg_catalog'
                         OR (EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_proc'::regclass AND d.objid = p.oid
                                       AND d.deptype = 'e')
                             AND EXISTS (SELECT 1 FROM pg_roles r WHERE r.oid = p.proowner AND r.rolsuper)))
                        AND (p.provolatile = 'i' OR (p.provolatile = 's' AND p.prorettype <> 'xml'::regtype)))""",
                                                          self.db_type) if oids else [])}
        found: dict[tuple[str, str, str], dict[str, Any]] = {}
        for key, calls in called.items():
            names = [str(foreign[oid]["name"]) if isinstance(oid, int) else oid
                     for oid in calls if not isinstance(oid, int) or oid in foreign]
            if names:
                on_read = key[0] in ("index", "partition key", "statistics") and any(
                    bare or bool(foreign[oid].get("opened"))
                    for oid, bare in calls.items() if isinstance(oid, int) and oid in foreign)
                found[key] = {"calls": ", ".join(dict.fromkeys(names)), "on_read": on_read}
        return found

    def code_on_write(self, cursor: Any, request: SchemaCopyRequest) -> dict[str, list[str]]:
        """What stands on the destination and calls code of its schema when a row is written, by table."""
        schema = request.dest.schema
        standing: dict[str, list[str]] = {}
        for (kind, table, name) in self.source_code(cursor, schema):
            if kind != "statistics":
                standing.setdefault(table, []).append(f"{kind} {name}".strip())
        # A partition's rows are held to its parents' keys. A foreign key's own triggers call the catalog.
        for row in _rows(cursor, f"""
                WITH RECURSIVE up AS (
                    SELECT c.oid AS leaf, i.inhparent AS above FROM pg_class c JOIN pg_inherits i ON i.inhrelid = c.oid
                      JOIN pg_namespace n ON n.oid = c.relnamespace
                     WHERE c.relispartition AND n.nspname = {self.literal(schema)}
                    UNION SELECT up.leaf, i.inhparent FROM up JOIN pg_inherits i ON i.inhrelid = up.above)
                SELECT l.relname::text AS table_name, p.relname::text AS name, 'parent' AS kind
                  FROM up JOIN pg_class l ON l.oid = up.leaf JOIN pg_class p ON p.oid = up.above
                UNION ALL
                SELECT c.relname::text, t.tgname::text, 'trigger'
                  FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_proc f ON f.oid = t.tgfoid
                  JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_namespace m ON m.oid = f.pronamespace
                 WHERE n.nspname = {self.literal(schema)} AND m.nspname <> 'pg_catalog'
                   AND t.tgenabled IN ('O', 'A') AND (t.tgtype & 4) <> 0""", self.db_type):
            table, name = str(row["table_name"]), str(row["name"])
            if row["kind"] == "trigger":
                standing.setdefault(table, []).append(f"trigger {name}")
            elif "partition key" in standing.get(name, []):
                standing.setdefault(table, []).append(f"partition key of {name}")
        return standing

    # -- the plan ---------------------------------------------------------------------------------

    def on_dest(self, definition: str, source_as_written: str, dest: str) -> str:
        """``ON [ONLY] <schema>.<table>`` of an index or trigger, made the destination's. pg_get_indexdef and
        pg_get_triggerdef qualify the table whatever the search_path (the lab, 2026-12-08: ``schema "shop" does
        not exist`` for every index and trigger on the destination)."""
        return re.sub(r" ON (ONLY )?" + re.escape(source_as_written) + r"\.",
                      lambda m: f" ON {m.group(1) or ''}{self.quote(dest)}.", definition, count=1)

    def _columns(self, cursor: Any, schema: str, oid: int) -> list[Mapping[str, Any]]:
        return self._as_the_schema_reads(
            cursor, schema, "q.name, format_type(q.atttypid, q.atttypmod) AS type, q.not_null, q.identity, "
                            "q.generated, pg_get_expr(q.adbin, q.adrelid) AS default_expr, q.collation", f"""
            SELECT a.attnum, a.attname AS name, a.atttypid, a.atttypmod, a.attnotnull AS not_null,
                   a.attidentity AS identity, a.attgenerated AS generated, d.adbin, d.adrelid,
                   CASE WHEN a.attcollation <> t.typcollation AND a.attcollation <> 0
                        THEN quote_ident(cn.nspname) || '.' || quote_ident(co.collname) END AS collation
              FROM pg_attribute a JOIN pg_type t ON t.oid = a.atttypid
              LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
              LEFT JOIN pg_collation co ON co.oid = a.attcollation
              LEFT JOIN pg_namespace cn ON cn.oid = co.collnamespace
             WHERE a.attrelid = {int(oid)} AND a.attnum > 0 AND NOT a.attisdropped""", "q.attnum")

    def _column_sql(self, column: Mapping[str, Any]) -> str:
        parts = [self.quote(str(column["name"])), str(column["type"])]
        if column.get("collation"):
            parts.append(f"COLLATE {column['collation']}")
        generated, identity = _text(column.get("generated")), _text(column.get("identity"))
        if generated in GENERATED:
            parts.append(f"GENERATED ALWAYS AS ({column['default_expr']}) {GENERATED[generated]}")
        elif identity in ("a", "d"):
            parts.append(f"GENERATED {'ALWAYS' if identity == 'a' else 'BY DEFAULT'} AS IDENTITY")
        elif column.get("default_expr"):
            parts.append(f"DEFAULT {column['default_expr']}")
        if column.get("not_null"):
            parts.append("NOT NULL")
        return " ".join(parts)

    def plan(self, cursor: Any, request: SchemaCopyRequest, tables: Sequence[str], modules: Sequence[Mapping[str, Any]],
             notes: list[str]) -> list[Step]:
        source, dest = request.source.schema, request.dest.schema
        in_schema = self.literal(source)
        source_as_written = str(_rows(cursor, f"SELECT quote_ident({in_schema}) AS q", self.db_type)[0]["q"])
        steps: list[Step] = []
        keep = set(tables)
        code, calling = SourceCode(request, notes), self.source_code(cursor, source)

        # Enum types the columns may name - created first. Other user types are reported, not carried.
        for row in _rows(cursor, f"""
                SELECT t.typname AS name, string_agg(quote_literal(e.enumlabel), ', ' ORDER BY e.enumsortorder) AS labels
                  FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace JOIN pg_enum e ON e.enumtypid = t.oid
                 WHERE n.nspname = {in_schema}
                   AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = t.oid AND d.deptype = 'e')
                 GROUP BY t.typname ORDER BY t.typname""", self.db_type):
            steps.append(Step("tables", f"type {row['name']}",
                              f"CREATE TYPE {self.quote(str(row['name']))} AS ENUM ({row['labels']})"))

        # Standalone sequences (a serial column's included); an identity column's own is made with it.
        sequences = _rows(cursor, f"""
            SELECT c.relname AS name, format_type(s.seqtypid, NULL) AS type, s.seqstart AS start,
                   s.seqincrement AS inc, s.seqmin AS min, s.seqmax AS max, s.seqcache AS cache, s.seqcycle AS cycle,
                   (SELECT t.relname || '|' || a.attname FROM pg_depend d
                      JOIN pg_class t ON t.oid = d.refobjid
                      JOIN pg_attribute a ON a.attrelid = d.refobjid AND a.attnum = d.refobjsubid
                     WHERE d.objid = c.oid AND d.deptype = 'a' AND d.classid = 'pg_class'::regclass LIMIT 1) AS owned_by
              FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_sequence s ON s.seqrelid = c.oid
             WHERE n.nspname = {in_schema} AND c.relkind = 'S'
               AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = c.oid AND d.deptype IN ('i', 'e'))
             ORDER BY c.relname""", self.db_type)
        for seq in sequences:
            steps.append(Step("tables", f"sequence {seq['name']}",
                              f"CREATE SEQUENCE IF NOT EXISTS {self.quote(str(seq['name']))} AS {seq['type']} "
                              f"INCREMENT BY {seq['inc']} MINVALUE {seq['min']} MAXVALUE {seq['max']} "
                              f"START WITH {seq['start']} CACHE {seq['cache']}"
                              + (" CYCLE" if seq.get("cycle") else "")))

        relations = [r for r in self._relations(cursor, source) if str(r["name"]) in keep]
        keyed = {table: found["calls"] for (kind, table, _), found in calling.items()
                 if kind == "partition key" and table in keep}
        if not code.run:
            # A partition key is worked out for each row, and already as the table is made. A partition is nothing
            # without its table, and holds each of its rows to that key.
            left = set(keyed)
            while more := {str(r["name"]) for r in relations if str(r.get("parent") or "") in left} - left:
                left |= more
            keep -= left
            self.left_tables = sorted(left)
            relations = [r for r in relations if str(r["name"]) in keep]
        for table, calls in keyed.items():
            if code.run:
                code.say("tables", f"table {table}", f"its partition key runs {calls}")
            else:
                code.left_out("tables", f"table {table}, with its partitions", f"its partition key calls {calls}")
        # A partitioned parent before its partitions, whatever their names.
        relations.sort(key=lambda r: (bool(r.get("is_partition")), str(r["name"])))
        identity_tables: dict[str, list[str]] = {}
        filtered = {str(r["name"]) for r in relations if r.get("policies_apply")}
        for rel in relations:
            name = str(rel["name"])
            columns = [dict(c) for c in self._columns(cursor, source, int(rel["oid"]))]
            for column in columns:
                found = calling.get(("column", name, str(column["name"])))
                if not found:
                    continue
                label = f"column {name}.{column['name']}"
                if code.run:
                    code.say("tables", label, f"its expression runs {found['calls']}")
                else:
                    # Worked out for each row written, and already as the table is made when it can be. What it
                    # held on the source is stored there: it is read and copied like any other value.
                    column["generated"], column["default_expr"] = "", None
                    code.say("tables", label, "an ordinary column here, with the values it has on the source - "
                                              f"its expression calls {found['calls']}")
            unlogged = "UNLOGGED " if _text(rel.get("persistence")) == "u" else ""
            if rel.get("is_partition") and rel.get("parent"):
                body = f"PARTITION OF {self.quote(str(rel['parent']))} {rel['bound']}"
            else:
                body = "(\n    " + ",\n    ".join(self._column_sql(c) for c in columns) + "\n)"
            if _text(rel.get("kind")) == "p" and rel.get("partkey"):
                body += f" PARTITION BY {rel['partkey']}"
            if rel.get("options"):
                body += f" WITH ({rel['options']})"
            insertable = [str(c["name"]) for c in columns if _text(c.get("generated")) not in GENERATED]
            identity_tables[name] = [str(c["name"]) for c in columns if _text(c.get("identity")) in ("a", "d")]
            steps.append(Step("tables", f"table {name}", f"CREATE {unlogged}TABLE IF NOT EXISTS {self.quote(name)} {body}",
                              detail={"table": name, "columns": insertable,
                                      "always_identity": any(_text(c.get("identity")) == "a" for c in columns),
                                      "partitioned": _text(rel.get("kind")) == "p"}))
        for seq in sequences:
            if seq.get("owned_by"):
                table, column = str(seq["owned_by"]).split("|", 1)
                if table in keep:
                    steps.append(Step("tables", f"sequence {seq['name']} owned by {table}.{column}",
                                      f"ALTER SEQUENCE {self.quote(str(seq['name']))} OWNED BY "
                                      f"{self.quote(table)}.{self.quote(column)}"))

        constraints = self._as_the_schema_reads(
            cursor, source, "q.table_name, q.name, q.kind, pg_get_constraintdef(q.oid) AS def", f"""
            SELECT t.relname AS table_name, c.conname AS name, c.contype AS kind, c.oid,
                   CASE c.contype WHEN 'p' THEN 0 WHEN 'u' THEN 1 WHEN 'x' THEN 2 ELSE 3 END AS place
              FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace
             WHERE n.nspname = {in_schema} AND c.contype IN ('p', 'u', 'x', 'c', 'f') AND c.conparentid = 0
               AND c.conislocal""", "q.place, q.table_name, q.name")
        phase_of = {"p": "tables", "u": "tables", "x": "tables", "c": "checks", "f": "foreign_keys"}
        for con in constraints:
            table, name = str(con["table_name"]), str(con["name"])
            if table not in keep:
                continue
            phase, label, definition = phase_of[_text(con["kind"])], f"constraint {table}.{name}", str(con["def"])
            found = calling.get(({"c": "check", "x": "index"}.get(_text(con["kind"]), ""), table, name))
            detail = {}
            if found and code.run:
                code.say(phase, label, f"runs {found['calls']}")
            elif found and phase != "checks":
                code.left_out(phase, label, f"building its index runs {found['calls']}")
                continue
            elif found:
                detail = {AFTER_MODULES: True}
                definition = definition if definition.endswith(" NOT VALID") else f"{definition} NOT VALID"
                code.say(phase, label, f"made after the rows, NOT VALID - it calls {found['calls']}, so it has "
                                       "checked no row that is there (VALIDATE CONSTRAINT does)")
            steps.append(Step(phase, label, f"ALTER TABLE {self.quote(table)} ADD CONSTRAINT {self.quote(name)} {definition}",
                              detail=detail))

        # A partitioned table's index is made as pg_dump makes it: the parent ON ONLY, each partition's own index,
        # then ATTACH PARTITION. ON ONLY alone builds the parent's index and none of its partitions' (the lab: 8
        # indexes on the source, 6 on the destination).
        attach: list[Step] = []
        indexes = self._as_the_schema_reads(
            cursor, source, "q.table_name, q.name, pg_get_indexdef(q.oid) AS def, q.parent_index", f"""
                SELECT t.relname AS table_name, i.relname AS name, i.oid,
                       (SELECT p.relname FROM pg_inherits h JOIN pg_class p ON p.oid = h.inhparent
                         WHERE h.inhrelid = i.oid LIMIT 1) AS parent_index
                  FROM pg_index x JOIN pg_class i ON i.oid = x.indexrelid JOIN pg_class t ON t.oid = x.indrelid
                  JOIN pg_namespace n ON n.oid = t.relnamespace
                 WHERE n.nspname = {in_schema} AND t.relkind IN ('r', 'p')
                   AND NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.conindid = i.oid AND c.contype IN ('p','u','x'))""",
            "q.table_name, q.name")
        indexes.sort(key=lambda row: (bool(row.get("parent_index")), str(row["table_name"]), str(row["name"])))
        for idx in indexes:
            if str(idx["table_name"]) not in keep:
                continue
            found = calling.get(("index", str(idx["table_name"]), str(idx["name"])))
            if found and not code.run:
                # Built over rows or over none, it runs: loading them first would only move the moment.
                code.left_out("indexes", f"index {idx['name']}", f"building it runs {found['calls']}")
                continue
            if found:
                code.say("indexes", f"index {idx['name']}", f"building it runs {found['calls']}")
            definition = self.on_dest(_text(idx["def"]), source_as_written, dest)
            definition = definition.replace("CREATE INDEX ", "CREATE INDEX IF NOT EXISTS ", 1).replace(
                "CREATE UNIQUE INDEX ", "CREATE UNIQUE INDEX IF NOT EXISTS ", 1)
            steps.append(Step("indexes", f"index {idx['name']}", definition))
            if idx.get("parent_index"):
                attach.append(Step("indexes", f"index {idx['name']} attached to {idx['parent_index']}",
                                   f"ALTER INDEX {self.quote(str(idx['parent_index']))} ATTACH PARTITION "
                                   f"{self.quote(str(idx['name']))}"))
        steps.extend(attach)

        data = set(name_filter.split(list(keep), include=request.with_data, exclude=())[0]) if request.with_data else set()
        for step in [s for s in steps if s.phase == "tables" and s.name.startswith("table ")]:
            table = str(step.detail["table"])
            if table in data and not step.detail.get("partitioned"):
                policies = table in filtered
                on_read = [found["calls"] for (_, owner, _), found in calling.items() if owner == table and found["on_read"]]
                if not code.run and (policies or on_read):
                    code.left_out("data", f"rows of {table}", "its row level security policies run to read them, and hide rows"
                                  if policies else f"PostgreSQL runs {', '.join(on_read)} when the table is only read")
                    continue
                if policies:
                    code.say("data", f"rows of {table}", "read through its row level security policies: the rows they hide "
                                                         "are not copied")
                rows = _rows(cursor, f"SELECT count(*) AS n FROM {self.qualify(source, table)}", self.db_type)
                steps.append(Step("data", table, kind="data",
                                  detail={"table": table, "columns": list(step.detail["columns"]),
                                          "source_rows": int(rows[0]["n"]) if rows else 0,
                                          "always_identity": bool(step.detail.get("always_identity")),
                                          "identity": identity_tables.get(table) or [],
                                          "sequences": [str(s["owned_by"]).split("|")[1] for s in sequences
                                                        if s.get("owned_by") and str(s["owned_by"]).split("|")[0] == table]}))

        rights = Rights(request, notes)
        for module in modules:
            oid, name = int(module["oid"]), str(module["name"])
            if module["kind"] == "view":
                row = self._as_the_schema_reads(
                    cursor, source, "pg_get_viewdef(q.oid, true) AS def, q.options",
                    f"SELECT c.oid, array_to_string(c.reloptions, ', ') AS options FROM pg_class c WHERE c.oid = {oid}")[0]
                options = f" WITH ({row['options']})" if row.get("options") else ""
                steps.append(Step("modules", f"view {name}",
                                  f"CREATE OR REPLACE VIEW {self.quote(name)}{options} AS\n{_text(row['def']).rstrip(';')}"))
            elif module["kind"] == "materialized view":
                row = self._as_the_schema_reads(cursor, source, "pg_get_viewdef(q.oid, true) AS def",
                                                f"SELECT {oid}::oid AS oid")[0]
                steps.append(Step("modules", f"materialized view {name}",
                                  f"CREATE MATERIALIZED VIEW IF NOT EXISTS {self.quote(name)} AS\n"
                                  f"{_text(row['def']).rstrip(';')}\nWITH NO DATA"))
                notes.append(f"materialized view {name} is created WITH NO DATA - REFRESH it on the destination")
            else:
                row = self._as_the_schema_reads(
                    cursor, source, "pg_get_functiondef(q.oid) AS def, pg_get_function_identity_arguments(q.oid) AS args",
                    f"SELECT {oid}::oid AS oid")[0]
                header, _, body = _text(row["def"]).partition("\n")
                # pg_get_functiondef names the function with its schema always, quoted as quote_ident
                # quotes it: that one name becomes the destination's; the body is text, kept as written.
                header = header.replace(f" {source_as_written}.", f" {self.quote(dest)}.", 1)
                definition = f"{header}\n{body}"
                if module.get("definer"):
                    rights.say(f"{module['kind']} {name}")
                if module.get("definer") and not rights.keep:
                    # Both statements in one execution, which PostgreSQL runs as one transaction: at no moment
                    # may anybody call it as the login of the copy.
                    definition = (f"{definition.rstrip()};\nALTER ROUTINE {self.qualify(dest, name)}"
                                  f"({_text(row['args'])}) SECURITY INVOKER")
                steps.append(Step("modules", f"{module['kind']} {name}", definition))
                if source != dest and (f"{source_as_written}." in body or f"{self.quote(source)}." in body):
                    notes.append(f"{module['kind']} {name}: its body names schema {source} - copied as written")
        for trig in self._as_the_schema_reads(
                cursor, source, "q.table_name, q.name, pg_get_triggerdef(q.oid) AS def", f"""
                SELECT c.relname AS table_name, t.tgname AS name, t.oid
                  FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_namespace n ON n.oid = c.relnamespace
                 WHERE n.nspname = {in_schema} AND NOT t.tgisinternal AND t.tgparentid = 0""",
                "q.table_name, q.name"):
            if str(trig["table_name"]) in keep:
                steps.append(Step("modules", f"trigger {trig['table_name']}.{trig['name']}",
                                  self.on_dest(_text(trig["def"]), source_as_written, dest)))
        return steps

    def unsupported(self, cursor: Any, schema: str) -> list[dict[str, Any]]:
        in_schema = self.literal(schema)
        checks = {
            "row level security policies": f"SELECT count(*) AS n FROM pg_policy p JOIN pg_class c ON c.oid = p.polrelid "
                                           f"JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = {in_schema}",
            "rules": f"SELECT count(*) AS n FROM pg_rewrite r JOIN pg_class c ON c.oid = r.ev_class JOIN pg_namespace n "
                     f"ON n.oid = c.relnamespace WHERE n.nspname = {in_schema} AND r.rulename <> '_RETURN'",
            "types other than enums": f"SELECT count(*) AS n FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace "
                                      f"WHERE n.nspname = {in_schema} AND t.typtype IN ('c', 'd', 'r', 'm') "
                                      f"AND NOT EXISTS (SELECT 1 FROM pg_class c WHERE c.reltype = t.oid)",
            "aggregates": f"SELECT count(*) AS n FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                          f"WHERE n.nspname = {in_schema} AND p.prokind = 'a'",
            "indexes of materialized views": f"SELECT count(*) AS n FROM pg_index x JOIN pg_class t ON t.oid = x.indrelid "
                                             f"JOIN pg_namespace n ON n.oid = t.relnamespace "
                                             f"WHERE n.nspname = {in_schema} AND t.relkind = 'm'",
        }
        notes = {"row level security policies": "CREATE POLICY and ENABLE ROW LEVEL SECURITY are not carried",
                 "rules": "rewrite rules are not carried",
                 "types other than enums": "composite, domain and range types are not carried - create them first",
                 "aggregates": "aggregates are not carried",
                 "indexes of materialized views": "created after the view is refreshed, by hand"}
        out = []
        for feature, sql in checks.items():
            count = int(_rows(cursor, sql, self.db_type)[0]["n"])
            if count:
                out.append({"feature": feature, "count": count, "status": "present", "note": notes[feature]})
        out.append({"feature": "grants, owners and comments", "count": 0, "status": "unknown",
                    "note": "objects belong to the login that ran the copy; grants follow copy-instance-metadata"})
        return out

    def fingerprint(self, cursor: Any, schema: str) -> dict[str, int]:
        in_schema = self.literal(schema)
        row = _rows(cursor, f"""
            SELECT (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                     WHERE n.nspname = {in_schema} AND c.relkind IN ('r', 'p')) AS tables,
                   (SELECT count(*) FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
                      JOIN pg_namespace n ON n.oid = c.relnamespace
                     WHERE n.nspname = {in_schema} AND c.relkind IN ('r', 'p') AND a.attnum > 0
                       AND NOT a.attisdropped) AS columns,
                   (SELECT count(*) FROM pg_index x JOIN pg_class c ON c.oid = x.indrelid
                      JOIN pg_namespace n ON n.oid = c.relnamespace
                     WHERE n.nspname = {in_schema} AND c.relkind IN ('r', 'p')) AS indexes,
                   (SELECT count(*) FROM pg_constraint k JOIN pg_namespace n ON n.oid = k.connamespace
                     WHERE n.nspname = {in_schema} AND k.contype = 'c') AS check_constraints,
                   (SELECT count(*) FROM pg_constraint k JOIN pg_namespace n ON n.oid = k.connamespace
                     WHERE n.nspname = {in_schema} AND k.contype = 'f') AS foreign_keys,
                   (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                     WHERE n.nspname = {in_schema} AND c.relkind IN ('v', 'm')) AS views,
                   (SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                     WHERE n.nspname = {in_schema} AND p.prokind = 'f') AS functions,
                   (SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                     WHERE n.nspname = {in_schema} AND p.prokind = 'p') AS procedures,
                   (SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
                      JOIN pg_namespace n ON n.oid = c.relnamespace
                     WHERE n.nspname = {in_schema} AND NOT t.tgisinternal) AS triggers,
                   (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                     WHERE n.nspname = {in_schema} AND c.relkind = 'S') AS sequences""", self.db_type)[0]
        return {key: int(value or 0) for key, value in dict(row).items()}

    def row_count(self, cursor: Any, schema: str, table: str) -> int:
        rows = _rows(cursor, f"SELECT count(*) AS n FROM {self.qualify(schema, table)}", self.db_type)
        return int(rows[0]["n"]) if rows else 0

    def identity(self, cursor: Any) -> dict[str, Any]:
        row = _rows(cursor, "SELECT current_database() AS database_name, coalesce(nullif(current_setting('cluster_name'),"
                            " ''), host(inet_server_addr()) || ':' || current_setting('port'), 'local socket') "
                            "AS server_name, version() AS version", self.db_type)[0]
        return {"database_name": str(row["database_name"]), "server_name": str(row["server_name"]),
                "version": _text(row["version"])[:120]}

    @contextmanager
    def lock(self, cursor: Any, resource: str, timeout_seconds: int) -> Iterator[None]:
        key = self.literal(resource)
        deadline = time.monotonic() + timeout_seconds
        while not _rows(cursor, f"SELECT pg_try_advisory_lock(hashtext({key})) AS got", self.db_type)[0]["got"]:
            if time.monotonic() > deadline:
                raise SchemaCopyError(f"another copy holds the lock {resource} - waited {timeout_seconds}s.")
            time.sleep(1)
        try:
            yield
        finally:
            try:
                cursor.execute(f"SELECT pg_advisory_unlock(hashtext({key}))")
            except Exception:  # noqa: BLE001 - the session ends with the connection anyway.
                pass

    @staticmethod
    def already_there(exc: Exception) -> bool:
        text = str(exc)
        return "already exists" in text or "42P07" in text or "42710" in text or "42P16" in text and "multiple primary" in text

    def insert_sql(self, schema: str, table: str, columns: Sequence[str], placeholders: str,
                   detail: Mapping[str, Any]) -> str:
        overriding = " OVERRIDING SYSTEM VALUE" if detail.get("always_identity") else ""
        return (f"INSERT INTO {self.qualify(schema, table)} ({', '.join(self.quote(c) for c in columns)})"
                f"{overriding} VALUES ({placeholders})")

    def after_data(self, cursor: Any, schema: str, detail: Mapping[str, Any]) -> list[str]:
        """An identity or serial column's sequence moved past the rows copied - or the next insert collides."""
        said = []
        table = str(detail["table"])
        for column in list(detail.get("identity") or []) + list(detail.get("sequences") or []):
            target = self.literal(self.qualify(schema, table))
            # Named to the catalog: this runs with the copy's own path, where the functions of the copied
            # schema are, and one of them taking these very types would be the closer match.
            cursor.execute(f"SELECT pg_catalog.setval(pg_catalog.pg_get_serial_sequence({target}, "
                           f"{self.literal(column)})::pg_catalog.regclass, "
                           f"pg_catalog.max({self.quote(column)})) FROM {self.qualify(schema, table)} "
                           f"HAVING pg_catalog.max({self.quote(column)}) IS NOT NULL")
            said.append(f"{table}.{column}: its sequence set past the rows copied")
        return said


# ------------------------------------------------------------------------------- MySQL


class MySQL:
    """The catalog through ``SHOW CREATE``: MySQL renders each object's whole definition itself.

    **A schema is a database.** The request's ``schema`` names the database copied (and created), and
    ``database_name`` the one the login connects to - it must exist, the copy's own may not yet; a request
    that names no ``schema`` copies ``database_name`` itself.
    """

    db_type = "mysql"
    TRANSACTION = ("START TRANSACTION", "COMMIT", "ROLLBACK")
    NO_COUNTERPART = {
        "partitions": "a table's PARTITION BY is part of its CREATE TABLE on MySQL - carried in tables",
        "change_tracking_database": "no counterpart on MySQL",
        "change_tracking_tables": "no counterpart on MySQL",
        "indexes": "a table's indexes are part of its CREATE TABLE on MySQL - carried in tables",
        "checks": "a table's CHECK constraints are part of its CREATE TABLE on MySQL - carried in tables",
    }
    _FOREIGN_KEY = re.compile(r",\n\s*(CONSTRAINT `(?:[^`]|``)+` FOREIGN KEY .+?)(?=,\n|\n\))")
    _DEFINER = re.compile(r"\s+DEFINER\s*=\s*(?:`(?:[^`]|``)*`|'[^']*'|\S+?)@(?:`(?:[^`]|``)*`|'[^']*'|\S+)")

    #: The clause as SHOW CREATE VIEW writes it, before the view's name.
    _VIEW_SECURITY = re.compile(r"^(CREATE ALGORITHM=\w+ SQL SECURITY )DEFINER VIEW ")
    #: SHOW CREATE VIEW leaves the database's name out of the text only when it is the session's own.
    READS_IN_SCHEMA = True

    def __init__(self) -> None:
        self.options = ""

    @staticmethod
    def quote(name: str) -> str:
        return "`" + str(name).replace("`", "``") + "`"

    def literal(self, value: Any) -> str:
        return sql_literal(value, self.db_type)

    def qualify(self, schema: str, name: str) -> str:
        return f"{self.quote(schema)}.{self.quote(name)}"

    @staticmethod
    def schema_of(endpoint: Any) -> str:
        return endpoint.database if endpoint.schema in ("", "dbo") else endpoint.schema

    def session(self, cursor: Any, schema: str) -> None:
        cursor.execute(f"USE {self.quote(schema)}")

    def schema_exists(self, cursor: Any, schema: str) -> bool:
        return bool(_rows(cursor, "SELECT 1 AS x FROM information_schema.schemata WHERE schema_name = "
                                  f"{self.literal(schema)}", self.db_type))

    def create_schema(self, schema: str) -> list[str]:
        return [f"CREATE DATABASE IF NOT EXISTS {self.quote(schema)}{self.options}"]

    def tables(self, cursor: Any, schema: str) -> list[str]:
        return [str(r["name"]) for r in _rows(cursor, f"""
            SELECT table_name AS name FROM information_schema.tables
             WHERE table_schema = {self.literal(schema)} AND table_type = 'BASE TABLE' ORDER BY table_name""",
                                              self.db_type)]

    def modules(self, cursor: Any, schema: str) -> list[dict[str, Any]]:
        rows = _rows(cursor, f"""
            SELECT table_name AS name, 'view' AS kind, security_type AS security, NULL AS body
              FROM information_schema.views WHERE table_schema = {self.literal(schema)}
            UNION ALL
            SELECT routine_name, lower(routine_type), security_type, routine_definition
              FROM information_schema.routines WHERE routine_schema = {self.literal(schema)}
             ORDER BY 2 DESC, 1""", self.db_type)
        return [{"name": str(r["name"]), "kind": str(r["kind"]), "body": _text(r.get("body")),
                 "definer": _text(r.get("security")).upper() == "DEFINER"} for r in rows]

    def code_on_write(self, cursor: Any, request: SchemaCopyRequest) -> dict[str, list[str]]:
        """The triggers of the destination that fire for a row written, by table.

        Nothing else: MySQL and MariaDB take no stored function in a check, a default, a generated column, an index or a
        partition key. A trigger is made after the rows and never fires for them - on the first run.
        """
        standing: dict[str, list[str]] = {}
        for row in _rows(cursor, f"""
                SELECT trigger_name AS name, event_object_table AS table_name FROM information_schema.triggers
                 WHERE trigger_schema = {self.literal(request.dest.schema)} AND event_manipulation = 'INSERT'
                 ORDER BY event_object_table, action_order""", self.db_type):
            standing.setdefault(str(row["table_name"]), []).append(f"trigger {row['name']}")
        return standing

    def strip_definer(self, sql: str) -> str:
        return self._DEFINER.sub("", sql, count=1)

    def _with_the_callers_rights(self, kind: str, text: str, body: str) -> str:
        """A view's or routine's definition with ``SQL SECURITY INVOKER``, or ``""`` when its text does not say
        where the clause goes. ``SHOW CREATE`` always writes a view's clause; it writes a routine's only when it
        is INVOKER, and the clause stands before the body, which the catalog holds word for word."""
        if kind == "view":
            changed, found = self._VIEW_SECURITY.subn(r"\1INVOKER VIEW ", text, count=1)
            return changed if found else ""
        if not body or not text.endswith(body):
            return ""
        return f"{text[:-len(body)]}SQL SECURITY INVOKER\n{body}"

    def split_foreign_keys(self, create: str) -> tuple[str, list[tuple[str, str]]]:
        """``CREATE TABLE`` without its foreign keys, and each as ``(name, clause)`` for the last phase."""
        keys = []
        for match in self._FOREIGN_KEY.finditer(create):
            clause = match.group(1)
            keys.append((clause.split("`")[1], clause))
        return self._FOREIGN_KEY.sub("", create), keys

    def plan(self, cursor: Any, request: SchemaCopyRequest, tables: Sequence[str], modules: Sequence[Mapping[str, Any]],
             notes: list[str]) -> list[Step]:
        source, dest = request.source.schema, request.dest.schema
        options = _rows(cursor, f"SELECT default_character_set_name AS cs, default_collation_name AS co "
                                f"FROM information_schema.schemata WHERE schema_name = {self.literal(source)}",
                        self.db_type)
        if options:
            self.options = f" CHARACTER SET {options[0]['cs']} COLLATE {options[0]['co']}"
        steps: list[Step] = []
        keys: list[Step] = []
        data = set(name_filter.split(list(tables), include=request.with_data, exclude=())[0]) if request.with_data else set()
        for table in tables:
            row = _rows(cursor, f"SHOW CREATE TABLE {self.qualify(source, table)}", self.db_type)[0]
            create = _text(row.get("Create Table") or list(dict(row).values())[1])
            create, foreign = self.split_foreign_keys(create)
            create = create.replace("CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", 1)
            # Not `%GENERATED%`: DEFAULT_GENERATED is a column with an expression for a default, CURRENT_TIMESTAMP among
            # them. Left out of the rows, every created_at of the copy was the moment of the copy.
            columns = [str(r["name"]) for r in _rows(cursor, f"""
                SELECT column_name AS name FROM information_schema.columns
                 WHERE table_schema = {self.literal(source)} AND table_name = {self.literal(table)}
                   AND extra NOT LIKE '%STORED GENERATED%' AND extra NOT LIKE '%VIRTUAL GENERATED%'
                 ORDER BY ordinal_position""", self.db_type)]
            steps.append(Step("tables", f"table {table}", create, detail={"table": table, "columns": columns}))
            for name, clause in foreign:
                keys.append(Step("foreign_keys", f"constraint {table}.{name}",
                                 f"ALTER TABLE {self.quote(table)} ADD {clause}"))
            if table in data:
                count = _rows(cursor, f"SELECT COUNT(*) AS n FROM {self.qualify(source, table)}", self.db_type)
                steps.append(Step("data", table, kind="data", detail={"table": table, "columns": columns,
                                                                      "source_rows": int(count[0]["n"])}))
        # MySQL's canonical view text names every column with its database: that one name becomes the
        # destination's. A routine or trigger body is as written - a database named in it stays named.
        named = self.quote(source) + "."
        rights = Rights(request, notes)
        for module in modules:
            name, kind = str(module["name"]), str(module["kind"])
            show = {"view": "VIEW", "procedure": "PROCEDURE", "function": "FUNCTION"}[kind]
            row = dict(_rows(cursor, f"SHOW CREATE {show} {self.qualify(source, name)}", self.db_type)[0])
            text = _text(row.get(f"Create {show.title()}") or list(row.values())[1])
            text = self.strip_definer(text)
            if module.get("definer"):
                if not rights.keep:
                    text = self._with_the_callers_rights(kind, text, str(module.get("body") or ""))
                if not text:
                    rights.left_out(f"{kind} {name}", "its definition does not say where SQL SECURITY INVOKER goes")
                    continue
                rights.say(f"{kind} {name}")
            if kind == "view":
                text = text.replace(named, self.quote(dest) + ".").replace("CREATE ", "CREATE OR REPLACE ", 1)
            elif named in text and source != dest:
                notes.append(f"{kind} {name}: its body names database {source} - copied as written")
            steps.append(Step("modules", f"{kind} {name}", text))
        for trig in _rows(cursor, f"""
                SELECT trigger_name AS name, event_object_table AS table_name FROM information_schema.triggers
                 WHERE trigger_schema = {self.literal(source)} ORDER BY event_object_table, action_order""", self.db_type):
            if str(trig["table_name"]) not in tables:
                continue
            row = dict(_rows(cursor, f"SHOW CREATE TRIGGER {self.qualify(source, str(trig['name']))}", self.db_type)[0])
            text = _text(row.get("SQL Original Statement") or list(row.values())[2])
            label = f"trigger {trig['table_name']}.{trig['name']}"
            if not rights.keep:
                rights.left_out(label, "a MySQL trigger runs with its definer's rights and has no other form")
                continue
            rights.say(label)
            steps.append(Step("modules", label, self.strip_definer(text)))
        return steps + keys

    def unsupported(self, cursor: Any, schema: str) -> list[dict[str, Any]]:
        out = []
        events = int(_rows(cursor, "SELECT COUNT(*) AS n FROM information_schema.events WHERE event_schema = "
                                   f"{self.literal(schema)}", self.db_type)[0]["n"])
        if events:
            out.append({"feature": "events", "count": events, "status": "present",
                        "note": "scheduled events are jobs - not copied, so none runs twice"})
        out.append({"feature": "grants and definers", "count": 0, "status": "unknown",
                    "note": "objects belong to the copying login; grants follow copy-instance-metadata"})
        return out

    def fingerprint(self, cursor: Any, schema: str) -> dict[str, int]:
        s = self.literal(schema)
        row = _rows(cursor, f"""
            SELECT (SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = {s}
                     AND table_type = 'BASE TABLE') AS tables,
                   (SELECT COUNT(*) FROM information_schema.columns c JOIN information_schema.tables t
                       ON t.table_schema = c.table_schema AND t.table_name = c.table_name
                     WHERE c.table_schema = {s} AND t.table_type = 'BASE TABLE') AS columns,
                   (SELECT COUNT(DISTINCT table_name, index_name) FROM information_schema.statistics
                     WHERE table_schema = {s}) AS indexes,
                   (SELECT COUNT(*) FROM information_schema.check_constraints WHERE constraint_schema = {s})
                     AS check_constraints,
                   (SELECT COUNT(*) FROM information_schema.referential_constraints WHERE constraint_schema = {s})
                     AS foreign_keys,
                   (SELECT COUNT(*) FROM information_schema.views WHERE table_schema = {s}) AS views,
                   (SELECT COUNT(*) FROM information_schema.routines WHERE routine_schema = {s}
                     AND routine_type = 'FUNCTION') AS functions,
                   (SELECT COUNT(*) FROM information_schema.routines WHERE routine_schema = {s}
                     AND routine_type = 'PROCEDURE') AS procedures,
                   (SELECT COUNT(*) FROM information_schema.triggers WHERE trigger_schema = {s}) AS triggers,
                   (SELECT COUNT(*) FROM information_schema.partitions WHERE table_schema = {s}
                     AND partition_name IS NOT NULL) AS partitions""", self.db_type)[0]
        return {key: int(value or 0) for key, value in dict(row).items()}

    def row_count(self, cursor: Any, schema: str, table: str) -> int:
        rows = _rows(cursor, f"SELECT COUNT(*) AS n FROM {self.qualify(schema, table)}", self.db_type)
        return int(rows[0]["n"]) if rows else 0

    def identity(self, cursor: Any) -> dict[str, Any]:
        row = _rows(cursor, "SELECT DATABASE() AS database_name, @@hostname AS server_name, VERSION() AS version",
                    self.db_type)[0]
        return {"database_name": _text(row["database_name"]), "server_name": _text(row["server_name"]),
                "version": _text(row["version"])}

    @contextmanager
    def lock(self, cursor: Any, resource: str, timeout_seconds: int) -> Iterator[None]:
        # GET_LOCK names are 64 characters at most; the resource is this destination's.
        name = self.literal(resource[-64:])
        got = _rows(cursor, f"SELECT GET_LOCK({name}, {int(timeout_seconds)}) AS got", self.db_type)[0]["got"]
        if not got:
            raise SchemaCopyError(f"another copy holds the lock {resource} - waited {timeout_seconds}s.")
        try:
            yield
        finally:
            try:
                cursor.execute(f"SELECT RELEASE_LOCK({name})")
                cursor.fetchall()
            except Exception:  # noqa: BLE001 - the session ends with the connection anyway.
                pass

    @staticmethod
    def already_there(exc: Exception) -> bool:
        text = str(exc)
        return "already exists" in text or any(f"({code}," in text for code in (1050, 1061, 1304, 1359, 1826))

    def insert_sql(self, schema: str, table: str, columns: Sequence[str], placeholders: str,
                   detail: Mapping[str, Any]) -> str:
        return (f"INSERT INTO {self.qualify(schema, table)} ({', '.join(self.quote(c) for c in columns)}) "
                f"VALUES ({placeholders})")

    def after_data(self, cursor: Any, schema: str, detail: Mapping[str, Any]) -> list[str]:
        return []         # an AUTO_INCREMENT moves past an inserted value by itself


# ------------------------------------------------------------------------------- Oracle


#: A function an expression stored by Oracle calls, ``"SHOP"."F"(``: every name that is not the server's own is written
#: in quotes. A string is matched first, and whole, so that nothing inside one is read.
_ORACLE_CALL = re.compile(r"""'(?:[^']|'')*'|((?:"[^"]+"\s*\.\s*)*"[^"]+")\s*\(|"[^"]+\"""")


class Oracle:
    """The catalog through ``DBMS_METADATA.GET_DDL``, with ``EMIT_SCHEMA`` off.

    **A schema is a user.** The request's ``schema`` names it (upper case, as Oracle stores an unquoted
    name); a destination that does not exist is created ``NO AUTHENTICATION`` - a schema-only account,
    which owns objects and never logs in - with a quota on the database's default tablespace. The
    copying login creates objects in another user's schema: it needs the ``CREATE ANY`` privileges a DBA
    has. ``database_name`` is the service the login connects to.

    **What this reader calls is written with its owner, ``SYS``**, and the source's session keeps the login's own
    schema: under ``CURRENT_SCHEMA`` a package ``DBMS_METADATA`` of the schema copied stands before the public
    synonym, and is run as the login of the copy.

    With ``EMIT_SCHEMA`` off the definitions name no schema, and the destination runs them under
    ``ALTER SESSION SET CURRENT_SCHEMA``; segment attributes are left out, so each object lands in the
    destination user's default tablespace.
    """

    db_type = "oracle"
    #: No word begins a transaction, so the connection does not commit by itself: the rows are all that waits for it.
    AUTOCOMMIT = False
    TRANSACTION = ("", "COMMIT", "ROLLBACK")
    NO_COUNTERPART = {
        "partitions": "a table's partitioning is part of its CREATE TABLE on Oracle - carried in tables",
        "change_tracking_database": "no counterpart on Oracle",
        "change_tracking_tables": "no counterpart on Oracle",
        "checks": "a table's primary key, unique and check constraints are part of its CREATE TABLE on Oracle "
                  "- carried in tables",
    }
    _TRANSFORMS = ("SQLTERMINATOR", "SEGMENT_ATTRIBUTES", "STORAGE", "TABLESPACE", "REF_CONSTRAINTS", "EMIT_SCHEMA")

    @staticmethod
    def quote(name: str) -> str:
        return '"' + str(name).replace('"', '""') + '"'

    def literal(self, value: Any) -> str:
        return sql_literal(value, self.db_type)

    def qualify(self, schema: str, name: str) -> str:
        return f"{self.quote(schema)}.{self.quote(name)}"

    @staticmethod
    def schema_of(endpoint: Any) -> str:
        return endpoint.schema.strip('"') if endpoint.schema.startswith('"') else endpoint.schema.upper()

    def session(self, cursor: Any, schema: str) -> None:
        cursor.execute(f"ALTER SESSION SET CURRENT_SCHEMA = {self.quote(schema)}")

    def schema_exists(self, cursor: Any, schema: str) -> bool:
        return bool(_rows(cursor, f"SELECT 1 AS x FROM SYS.all_users WHERE username = {self.literal(schema)}", self.db_type))

    def create_schema(self, schema: str) -> list[str]:
        name = schema.replace('"', '""')
        return [f"""DECLARE n NUMBER; ts VARCHAR2(128); BEGIN
  SELECT COUNT(*) INTO n FROM SYS.all_users WHERE username = {self.literal(schema)};
  IF n = 0 THEN
    SELECT property_value INTO ts FROM SYS.database_properties WHERE property_name = 'DEFAULT_PERMANENT_TABLESPACE';
    EXECUTE IMMEDIATE 'CREATE USER "{name}" NO AUTHENTICATION';
    EXECUTE IMMEDIATE 'ALTER USER "{name}" QUOTA UNLIMITED ON "' || ts || '"';
  END IF;
END;"""]

    def tables(self, cursor: Any, schema: str) -> list[str]:
        return [str(r["name"]) for r in _rows(cursor, f"""
            SELECT t.table_name AS name FROM SYS.all_tables t
             WHERE t.owner = {self.literal(schema)} AND t.nested = 'NO' AND t.secondary = 'N' AND t.iot_name IS NULL
               AND t.dropped = 'NO'
               AND NOT EXISTS (SELECT 1 FROM SYS.all_mviews m WHERE m.owner = t.owner AND m.container_name = t.table_name)
             ORDER BY t.table_name""", self.db_type)]

    def modules(self, cursor: Any, schema: str) -> list[dict[str, Any]]:
        rows = _rows(cursor, f"""
            SELECT object_name AS name, object_type AS kind FROM SYS.all_objects
             WHERE owner = {self.literal(schema)} AND object_type IN ('VIEW', 'FUNCTION', 'PROCEDURE', 'PACKAGE', 'SYNONYM')
             ORDER BY DECODE(object_type, 'SYNONYM', 0, 'PACKAGE', 1, 'FUNCTION', 2, 'PROCEDURE', 3, 4), object_name""",
                     self.db_type)
        return [{"name": str(r["name"]), "kind": str(r["kind"]).lower()} for r in rows]

    @staticmethod
    def _builds_as_itself(request: SchemaCopyRequest) -> bool:
        """The destination's schema is the login's own: what runs as its owner runs as the login of the copy."""
        login = str(request.dest.connection.get("username") or "")
        return request.dest.schema == (login.strip('"') if login.startswith('"') else login.upper())

    def source_code(self, cursor: Any, schema: str, request: SchemaCopyRequest) -> dict[tuple[str, str, str], str]:
        """What of ``schema`` calls a function that would run as the login of the copy, by kind, table and name.

        Little: Oracle takes no function of a user in a check or a default, and runs an index's with the credentials of
        the index's owner, as it does a trigger - the destination's schema, which is not the login of the copy unless it
        copies into its own. What is left is a virtual column whose function is made with its caller's rights
        (``AUTHID CURRENT_USER``): the manual does not say who that is there. Oracle 23 ran it as the table's owner; no
        other version was tried, so it is taken for the login.
        """
        s, own = self.literal(schema), self._builds_as_itself(request)
        callers = {str(row["name"]) for row in _rows(cursor, f"SELECT DISTINCT object_name AS name FROM SYS.all_procedures "
                                                             f"WHERE owner = {s} AND authid = 'CURRENT_USER'", self.db_type)}
        found: dict[tuple[str, str, str], str] = {}
        if not (own or callers):
            return found
        # The expression is a LONG: it is selected alone, never compared, sorted or joined by UNION.
        reads = {"column": f"SELECT table_name, column_name AS name, data_default AS expression FROM SYS.all_tab_cols "
                           f"WHERE owner = {s} AND virtual_column = 'YES' AND hidden_column = 'NO'"}
        if own:
            reads["index"] = ("SELECT table_name, index_name AS name, column_expression AS expression "
                              f"FROM SYS.all_ind_expressions WHERE table_owner = {s}")
        for kind, sql in reads.items():
            for row in _rows(cursor, sql, self.db_type):
                calls = [call for call in _ORACLE_CALL.findall(_text(row.get("expression")))
                         if call and (own or callers & set(re.findall(r'"([^"]+)"', call)))]
                if calls:
                    found[(kind, str(row["table_name"]), str(row["name"]))] = ", ".join(dict.fromkeys(calls))
        return found

    def code_on_write(self, cursor: Any, request: SchemaCopyRequest) -> dict[str, list[str]]:
        """What stands on the destination and would run as the login of the copy when a row is written, by table."""
        schema = request.dest.schema
        standing: dict[str, list[str]] = {}
        for kind, table, name in self.source_code(cursor, schema, request):
            standing.setdefault(table, []).append(f"{kind} {name}")
        if self._builds_as_itself(request):
            for row in _rows(cursor, f"SELECT table_name, trigger_name AS name FROM SYS.all_triggers WHERE owner = "
                                     f"{self.literal(schema)} AND table_owner = {self.literal(schema)} AND status = 'ENABLED' "
                                     "AND triggering_event LIKE '%INSERT%'", self.db_type):
                standing.setdefault(str(row["table_name"]), []).append(f"trigger {row['name']}")
        return standing

    def _ddl(self, cursor: Any, kind: str, name: str, schema: str) -> str:
        rows = _rows(cursor, f"SELECT SYS.DBMS_METADATA.GET_DDL({self.literal(kind)}, {self.literal(name)}, "
                             f"{self.literal(schema)}) AS ddl FROM SYS.dual", self.db_type)
        return _text(rows[0]["ddl"]).strip() if rows else ""

    def on_dest(self, definition: str, source: str, dest: str) -> str:
        """A table's or an index's definition with the functions of its own schema called from the destination's.

        ``EMIT_SCHEMA`` off takes the schema from the object's name and leaves it in an expression: an index on
        ``"SHOP"."MARK"("ID")`` asked the copy's server for a function of the source's schema (ORA-00942), or used it
        where that schema stands too. A string is left as it is."""
        own = re.escape(self.quote(source))
        return re.sub(rf"'(?:[^']|'')*'|(?<!\.){own}\.",
                      lambda found: found[0] if found[0].startswith("'") else self.quote(dest) + ".", definition)

    def plan(self, cursor: Any, request: SchemaCopyRequest, tables: Sequence[str], modules: Sequence[Mapping[str, Any]],
             notes: list[str]) -> list[Step]:
        source, dest = request.source.schema, request.dest.schema
        s = self.literal(source)
        cursor.execute("BEGIN\n" + "".join(
            f"  SYS.DBMS_METADATA.SET_TRANSFORM_PARAM(SYS.DBMS_METADATA.SESSION_TRANSFORM, '{param}', "
            "FALSE);\n" for param in self._TRANSFORMS) + "END;")
        steps: list[Step] = []
        keep = set(tables)
        code, calling = SourceCode(request, notes), self.source_code(cursor, source, request)
        for seq in _rows(cursor, f"SELECT sequence_name AS name FROM SYS.all_sequences WHERE sequence_owner = {s} "
                                 "AND sequence_name NOT LIKE 'ISEQ$$%' ORDER BY sequence_name", self.db_type):
            steps.append(Step("tables", f"sequence {seq['name']}", self._ddl(cursor, "SEQUENCE", str(seq["name"]), source)))
        data = set(name_filter.split(list(tables), include=request.with_data, exclude=())[0]) if request.with_data else set()
        identity = {(str(r["table_name"]), str(r["column_name"])): str(r["generation_type"]) for r in _rows(
            cursor, f"SELECT table_name, column_name, generation_type FROM SYS.all_tab_identity_cols WHERE owner = {s}",
            self.db_type)}
        for table in tables:
            steps.append(Step("tables", f"table {table}", self.on_dest(self._ddl(cursor, "TABLE", table, source), source, dest),
                              detail={"table": table}))
            if table in data:
                virtual = [f"its virtual column {name} runs {calls}" for (kind, owner, name), calls in calling.items()
                           if kind == "column" and owner == table]
                if virtual and not code.run:
                    code.left_out("data", f"rows of {table}", f"written, {', '.join(virtual)}")
                    continue
                if virtual:
                    code.say("data", f"rows of {table}", ", ".join(virtual))
                columns = [str(r["name"]) for r in _rows(cursor, f"""
                    SELECT column_name AS name FROM SYS.all_tab_cols WHERE owner = {s} AND table_name = {self.literal(table)}
                       AND hidden_column = 'NO' AND virtual_column = 'NO' ORDER BY column_id""", self.db_type)]
                count = _rows(cursor, f"SELECT COUNT(*) AS n FROM {self.qualify(source, table)}", self.db_type)
                steps.append(Step("data", table, kind="data", detail={
                    "table": table, "columns": columns, "source_rows": int(count[0]["n"]),
                    "identity": {column: kind for (t, column), kind in identity.items() if t == table}}))
        for idx in _rows(cursor, f"""
                SELECT index_name AS name, table_name FROM SYS.all_indexes
                 WHERE owner = {s} AND table_owner = {s} AND constraint_index = 'NO' AND generated = 'N'
                   AND index_type NOT IN ('LOB', 'IOT - TOP') ORDER BY table_name, index_name""", self.db_type):
            if str(idx["table_name"]) not in keep:
                continue
            calls = calling.get(("index", str(idx["table_name"]), str(idx["name"])))
            if calls and not code.run:
                code.left_out("indexes", f"index {idx['name']}", f"building it runs {calls}")
                continue
            if calls:
                code.say("indexes", f"index {idx['name']}", f"building it runs {calls}")
            steps.append(Step("indexes", f"index {idx['name']}",
                              self.on_dest(self._ddl(cursor, "INDEX", str(idx["name"]), source), source, dest)))
        quoted = self.quote(source) + "."
        for module in modules:
            name, kind = str(module["name"]), str(module["kind"])
            parts = [("PACKAGE_SPEC", "package"), ("PACKAGE_BODY", "package body")] if kind == "package" \
                else [(kind.upper(), kind)]
            for ddl_kind, label in parts:
                text = self._ddl(cursor, ddl_kind, name, source)
                if text and kind == "synonym":
                    # A synonym names its target's schema whatever EMIT_SCHEMA says: one into the source
                    # schema is one into the copy, or the copy's synonym would read the source's table.
                    steps.append(Step("modules", f"{label} {name}",
                                      text.replace(quoted, self.quote(request.dest.schema) + ".")))
                elif text:
                    steps.append(Step("modules", f"{label} {name}", text))
                    if quoted in text and request.dest.schema != source:
                        notes.append(f"{label} {name}: its text names schema {source} - copied as written")
        for trig in _rows(cursor, f"SELECT trigger_name AS name, table_name, status FROM SYS.all_triggers "
                                  f"WHERE owner = {s} AND table_owner = {s} ORDER BY table_name, trigger_name",
                          self.db_type):
            if str(trig["table_name"]) not in keep:
                continue
            # GET_DDL answers the trigger and an ALTER TRIGGER ... ENABLE/DISABLE after it: two statements.
            text = self._ddl(cursor, "TRIGGER", str(trig["name"]), source)
            create = re.split(r"\n\s*ALTER TRIGGER ", text, maxsplit=1)[0].strip()
            steps.append(Step("modules", f"trigger {trig['table_name']}.{trig['name']}", create))
            if str(trig.get("status") or "").upper() == "DISABLED":
                steps.append(Step("modules", f"trigger {trig['name']} disabled",
                                  f"ALTER TRIGGER {self.quote(str(trig['name']))} DISABLE"))
        for fk in _rows(cursor, f"SELECT constraint_name AS name, table_name FROM SYS.all_constraints WHERE owner = {s} "
                                "AND constraint_type = 'R' ORDER BY table_name, constraint_name", self.db_type):
            if str(fk["table_name"]) in keep:
                steps.append(Step("foreign_keys", f"constraint {fk['table_name']}.{fk['name']}",
                                  self._ddl(cursor, "REF_CONSTRAINT", str(fk["name"]), source)))
        return steps

    def unsupported(self, cursor: Any, schema: str) -> list[dict[str, Any]]:
        s = self.literal(schema)
        checks = {
            "types": ("SELECT COUNT(*) AS n FROM SYS.all_types WHERE owner = " + s,
                      "object types are not carried - a table using one fails; create them first"),
            "materialized views": ("SELECT COUNT(*) AS n FROM SYS.all_mviews WHERE owner = " + s,
                                   "materialized views are not carried"),
            "scheduler jobs": ("SELECT COUNT(*) AS n FROM SYS.all_scheduler_jobs WHERE owner = " + s,
                               "jobs are not copied, so none runs twice"),
            "database links": ("SELECT COUNT(*) AS n FROM SYS.all_db_links WHERE owner = " + s,
                               "database links carry a password - not copied"),
            "row level security policies": ("SELECT COUNT(*) AS n FROM SYS.all_policies WHERE object_owner = " + s,
                                            "DBMS_RLS policies are not carried, and the rows they hide from the login "
                                            "that reads are not copied"),
        }
        out = []
        for feature, (sql, note) in checks.items():
            count = int(_rows(cursor, sql, self.db_type)[0]["n"])
            if count:
                out.append({"feature": feature, "count": count, "status": "present", "note": note})
        out.append({"feature": "grants", "count": 0, "status": "unknown",
                    "note": "object grants to other users are not carried; copy-instance-metadata carries them"})
        return out

    def fingerprint(self, cursor: Any, schema: str) -> dict[str, int]:
        s = self.literal(schema)
        row = _rows(cursor, f"""
            SELECT (SELECT COUNT(*) FROM SYS.all_tables WHERE owner = {s} AND nested = 'NO' AND secondary = 'N'
                     AND iot_name IS NULL AND dropped = 'NO') AS tables,
                   (SELECT COUNT(*) FROM SYS.all_tab_cols c JOIN SYS.all_tables t ON t.owner = c.owner
                       AND t.table_name = c.table_name WHERE c.owner = {s} AND c.hidden_column = 'NO') AS columns,
                   (SELECT COUNT(*) FROM SYS.all_indexes WHERE owner = {s} AND index_type NOT IN ('LOB')) AS indexes,
                   (SELECT COUNT(*) FROM SYS.all_constraints WHERE owner = {s} AND constraint_type = 'C'
                     AND generated = 'USER NAME') AS check_constraints,
                   (SELECT COUNT(*) FROM SYS.all_constraints WHERE owner = {s} AND constraint_type = 'R') AS foreign_keys,
                   (SELECT COUNT(*) FROM SYS.all_views WHERE owner = {s}) AS views,
                   (SELECT COUNT(*) FROM SYS.all_objects WHERE owner = {s} AND object_type = 'FUNCTION') AS functions,
                   (SELECT COUNT(*) FROM SYS.all_objects WHERE owner = {s} AND object_type = 'PROCEDURE') AS procedures,
                   (SELECT COUNT(*) FROM SYS.all_objects WHERE owner = {s} AND object_type = 'PACKAGE') AS packages,
                   (SELECT COUNT(*) FROM SYS.all_triggers WHERE owner = {s}) AS triggers,
                   (SELECT COUNT(*) FROM SYS.all_sequences WHERE sequence_owner = {s}
                     AND sequence_name NOT LIKE 'ISEQ$$%') AS sequences,
                   (SELECT COUNT(*) FROM SYS.all_objects WHERE owner = {s} AND status = 'INVALID') AS invalid_objects
              FROM SYS.dual""", self.db_type)[0]
        return {key: int(value or 0) for key, value in dict(row).items()}

    def row_count(self, cursor: Any, schema: str, table: str) -> int:
        rows = _rows(cursor, f"SELECT COUNT(*) AS n FROM {self.qualify(schema, table)}", self.db_type)
        return int(rows[0]["n"]) if rows else 0

    def identity(self, cursor: Any) -> dict[str, Any]:
        row = _rows(cursor, "SELECT SYS_CONTEXT('USERENV', 'SERVICE_NAME') AS database_name, "
                            "SYS_CONTEXT('USERENV', 'SERVER_HOST') || '/' || SYS_CONTEXT('USERENV', 'INSTANCE_NAME') "
                            "|| '/' || SYS_CONTEXT('USERENV', 'CON_NAME') AS server_name FROM SYS.dual", self.db_type)[0]
        return {"database_name": _text(row["database_name"]), "server_name": _text(row["server_name"])}

    @contextmanager
    def lock(self, cursor: Any, resource: str, timeout_seconds: int) -> Iterator[str]:
        # DBMS_LOCK needs EXECUTE on it; without that the copy says so and runs unlocked rather than not at all.
        handle, unlocked = False, ""
        try:
            cursor.execute(f"""DECLARE h VARCHAR2(128); r INTEGER; BEGIN
  SYS.DBMS_LOCK.ALLOCATE_UNIQUE({self.literal(resource[:128])}, h);
  r := SYS.DBMS_LOCK.REQUEST(h, SYS.DBMS_LOCK.X_MODE, {int(timeout_seconds)}, FALSE);
  IF r NOT IN (0, 4) THEN RAISE_APPLICATION_ERROR(-20516, 'lock busy: ' || r); END IF;
END;""")
            handle = True
        except Exception as exc:  # noqa: BLE001
            if "ORA-20516" in str(exc):
                raise SchemaCopyError(f"another copy holds the lock {resource} - waited {timeout_seconds}s.") from exc
            unlocked = f"no lock is held, so nothing keeps a second copy out: DBMS_LOCK answered {str(exc)[:200]}"
        try:
            yield unlocked
        finally:
            if handle:
                try:
                    cursor.execute(f"""DECLARE h VARCHAR2(128); r INTEGER; BEGIN
  SYS.DBMS_LOCK.ALLOCATE_UNIQUE({self.literal(resource[:128])}, h); r := SYS.DBMS_LOCK.RELEASE(h); END;""")
                except Exception:  # noqa: BLE001 - the session ends with the connection anyway.
                    pass

    @staticmethod
    def already_there(exc: Exception) -> bool:
        text = str(exc)
        return any(code in text for code in ("ORA-00955", "ORA-02260", "ORA-02261", "ORA-02275", "ORA-01408",
                                             "ORA-01920"))

    def insert_sql(self, schema: str, table: str, columns: Sequence[str], placeholders: str,
                   detail: Mapping[str, Any]) -> str:
        return (f"INSERT INTO {self.qualify(schema, table)} ({', '.join(self.quote(c) for c in columns)}) "
                f"VALUES ({placeholders})")

    def after_modules(self, cursor: Any, schema: str) -> str:
        """Views and PL/SQL compile against what exists when they are made: what is invalid is recompiled
        once every module is there, as a schema import ends.

        And an index whose function was made again by a second run is enabled: Oracle disables it as the function is
        replaced, and refuses every row written to its table from then on (ORA-30554)."""
        cursor.execute(f"BEGIN SYS.DBMS_UTILITY.COMPILE_SCHEMA({self.literal(schema)}, compile_all => FALSE); END;")
        said = ["invalid objects recompiled"]
        for row in _rows(cursor, f"SELECT index_name AS name FROM SYS.all_indexes WHERE owner = {self.literal(schema)} "
                                 "AND funcidx_status = 'DISABLED' ORDER BY index_name", self.db_type):
            cursor.execute(f"ALTER INDEX {self.qualify(schema, str(row['name']))} ENABLE")
            said.append(f"index {row['name']} enabled")
        return "; ".join(said)

    def before_data(self, cursor: Any, schema: str, detail: Mapping[str, Any]) -> None:
        """An ALWAYS identity refuses a value (ORA-32795): it is BY DEFAULT while the rows go in."""
        for column, kind in (detail.get("identity") or {}).items():
            if kind == "ALWAYS":
                cursor.execute(f"ALTER TABLE {self.qualify(schema, str(detail['table']))} "
                               f"MODIFY ({self.quote(column)} GENERATED BY DEFAULT AS IDENTITY)")

    def after_data(self, cursor: Any, schema: str, detail: Mapping[str, Any]) -> list[str]:
        """Each identity column restarted past the rows copied, and an ALWAYS one made ALWAYS again."""
        said = []
        for column, kind in (detail.get("identity") or {}).items():
            cursor.execute(f"ALTER TABLE {self.qualify(schema, str(detail['table']))} MODIFY ({self.quote(column)} "
                           f"GENERATED {'ALWAYS' if kind == 'ALWAYS' else 'BY DEFAULT'} AS IDENTITY "
                           f"(START WITH LIMIT VALUE))")
            said.append(f"{detail['table']}.{column}: identity restarted past the rows copied")
        return said


ENGINE = {"postgresql": PostgreSQL, "mysql": MySQL, "oracle": Oracle}


# ------------------------------------------------------------------------------- the runner


def engine_for(request: SchemaCopyRequest) -> Any:
    source = str(request.source.connection.get("db_type") or "").strip().lower()
    dest = str(request.dest.connection.get("db_type") or source).strip().lower()
    source = "postgresql" if source == "postgres" else source
    dest = "postgresql" if dest == "postgres" else dest
    if source != dest:
        raise SchemaCopyError(f"source is {source} and destination is {dest}: copy-schema copies within one engine.")
    if source not in ENGINE:
        raise SchemaCopyError(f"copy-schema serves sqlserver, {', '.join(ENGINES)}; not {source}.")
    return ENGINE[source]()


def _catalog_names(engine: Any, cursor: Any) -> None:
    """The session's bare names are the engine's own, whatever the schemas of this database hold."""
    for sql in getattr(engine, "ON_CONNECT", ()):
        cursor.execute(sql)


def _connect(engine: Any, endpoint: Any, request: SchemaCopyRequest) -> Any:
    try:
        resolved = sql_run.resolve_stated_connection({"connection": dict(endpoint.connection)},
                                                     database=endpoint.database,
                                                     what=f"copy-schema {endpoint.label()}")
        return sql_run.connect_target(resolved, timeout_seconds=request.timeout_seconds,
                                      autocommit=getattr(engine, "AUTOCOMMIT", True))
    except sql_run.SqlRunError as exc:
        raise SchemaCopyError(f"{endpoint.target}: {exc}") from exc


def build_plan(engine: Any, cursor: Any, request: SchemaCopyRequest) -> dict[str, Any]:
    """Read the source and produce the whole plan. **Reads only.**"""
    notes: list[str] = [f"{phase}: {why}" for phase, why in engine.NO_COUNTERPART.items() if phase in request.phases]
    ignored = [name for name, value in (("partition_boundaries", request.partition_boundaries != "all"),
                                        ("map_filegroups", bool(request.map_filegroups))) if value]
    notes += [f"{name} is SQL Server's and is not read on {engine.db_type}" for name in ignored]
    available = engine.tables(cursor, request.source.schema)
    tables, skipped = name_filter.split(available, include=request.include_tables, exclude=request.exclude_tables)
    every_module = engine.modules(cursor, request.source.schema)
    names = sorted({m["name"] for m in every_module})
    kept_names, skipped_modules = name_filter.split(names, include=request.include_modules,
                                                    exclude=request.exclude_modules)
    modules = [m for m in every_module if m["name"] in set(kept_names)]
    for pattern in name_filter.unused_patterns(available, tuple(request.include_tables) + tuple(request.exclude_tables)):
        notes.append(f"table pattern {pattern!r} matched nothing in {request.source.label()}.")
    for pattern in name_filter.unused_patterns(names, tuple(request.include_modules) + tuple(request.exclude_modules)):
        notes.append(f"module pattern {pattern!r} matched nothing in {request.source.label()}.")
    steps = in_run_order(s for s in engine.plan(cursor, request, tables, modules, notes) if s.phase in request.phases)
    left = list(getattr(engine, "left_tables", ()))
    tables, skipped = [t for t in tables if t not in left], [*skipped, *left]
    counts = {phase: sum(1 for s in steps if s.phase == phase) for phase in request.phases}
    counts["rows_to_copy"] = sum(int(s.detail.get("source_rows") or 0) for s in steps if s.kind == "data")
    return {"source": request.source.label(), "destination": request.dest.label(), "db_type": engine.db_type,
            "phases": list(request.phases), "tables": tables, "skipped_tables": skipped,
            "modules": kept_names, "skipped_modules": skipped_modules,
            "steps": [s.to_json() for s in steps], "counts": counts,
            "unsupported": engine.unsupported(cursor, request.source.schema) if request.report_unsupported else [],
            "notes": notes}


def _copy_rows(engine: Any, source_cursor: Any, dest_cursor: Any, request: SchemaCopyRequest, step: Step,
               style: str, standing: Mapping[str, Sequence[str]]) -> dict[str, Any]:
    table = str(step.detail.get("table") or step.name)
    columns = list(step.detail.get("columns") or ())
    if request.skip_nonempty_tables:
        existing = engine.row_count(dest_cursor, request.dest.schema, table)
        if existing:
            return {"table": table, "rows": 0, "skipped": True, "existing_rows": existing}
    refuse_rows(standing.get(table, ()))
    insert = engine.insert_sql(request.dest.schema, table, columns,
                               table_load.build_placeholders(style, len(columns)), step.detail)
    alters = hasattr(engine, "before_data")
    if alters:
        engine.before_data(dest_cursor, request.dest.schema, step.detail)
    source_cursor.execute(f"SELECT {', '.join(engine.quote(c) for c in columns)} "
                          f"FROM {engine.qualify(request.source.schema, table)}")
    copied = 0
    try:
        with whole_or_none(dest_cursor, *engine.TRANSACTION):
            while True:
                batch = source_cursor.fetchmany(request.batch_size)
                if not batch:
                    break
                # A LOB the source driver hands over is a locator of the source's session: its value goes across.
                dest_cursor.executemany(insert, [[v.read() if hasattr(v, "read") else v for v in row] for row in batch])
                copied += len(batch)
            # With the rows, not after them: committed without it, their sequence stood where it was, and a second run
            # passes over a table that has rows.
            said = engine.after_data(dest_cursor, request.dest.schema, step.detail)
    except Exception:
        if alters:
            try:                                        # what before_data changed is given back with no row in
                engine.after_data(dest_cursor, request.dest.schema, step.detail)
            except Exception:  # noqa: BLE001 - the load's error is the one to say.
                pass
        raise
    return {"table": table, "rows": copied, "skipped": False, "existing_rows": 0, "notes": said}


def apply_plan(engine: Any, plan: Mapping[str, Any], *, source_cursor: Any, dest_cursor: Any,
               request: SchemaCopyRequest, dest_connection: Any,
               say: Callable[[str], None]) -> dict[str, Any]:
    """Run the plan on the destination, phase by phase; modules in passes, as SQL Server's."""
    style = db_connect.parameter_style(engine.db_type, dest_connection)
    if request.create_schema:
        for sql in engine.create_schema(request.dest.schema):
            dest_cursor.execute(sql)
    engine.session(dest_cursor, request.dest.schema)

    def load(steps: list[Step]) -> PhaseRun:
        tables: list[dict[str, Any]] = []
        failed: list[tuple[Step, str]] = []
        try:
            standing: Mapping[str, Sequence[str]] = {}
            if not request.run_source_code:
                # Asked by the catalog's names and not by the session's, where the schema's own functions are.
                _catalog_names(engine, dest_cursor)
                standing = engine.code_on_write(dest_cursor, request)
                engine.session(dest_cursor, request.dest.schema)
        except Exception as exc:  # noqa: BLE001 - what a row would run is not known, so no row goes in.
            return {"tables": tables}, [(step, f"what a row written would run is not known: {exc}") for step in steps]
        for step in steps:
            try:
                tables.append(_copy_rows(engine, source_cursor, dest_cursor, request, step, style, standing))
                say(rows_said(tables[-1]))
            except Exception as exc:  # noqa: BLE001 - one table's failure is not the phase's.
                failed.append((step, str(exc)))
        return {"tables": tables}, failed

    def make(phase: str, steps: list[Step]) -> PhaseRun:
        pending, passes, there = list(steps), 0, 0
        failed: list[tuple[Step, str]] = []
        while pending and passes < (request.module_passes if phase == "modules" else 1):
            passes += 1
            failed = []
            for step in pending:
                try:
                    dest_cursor.execute(step.sql)
                except Exception as exc:  # noqa: BLE001 - retried (modules) or reported.
                    if engine.already_there(exc):
                        there += 1
                        continue
                    failed.append((step, str(exc)[:500]))
            if len(failed) == len(pending):
                break
            pending = [step for step, _ in failed]
        facts: dict[str, Any] = {"already_there": there, "passes": passes}
        if phase == "modules" and hasattr(engine, "after_modules"):
            try:
                facts["after"] = engine.after_modules(dest_cursor, request.dest.schema)
            except Exception as exc:  # noqa: BLE001 - said, not fatal: the objects are there.
                facts["after"] = f"not done: {str(exc)[:200]}"
        return facts, failed

    def run(phase: str, steps: list[Step]) -> PhaseRun:
        facts, failed = load(steps) if phase == "data" else make(phase, steps)
        for step, error in failed:
            say(f"   FAILED {step.name}: {error}")
        return facts, failed

    return run_in_order(plan, run, say)


def verify_copy(engine: Any, source_cursor: Any, dest_cursor: Any, request: SchemaCopyRequest,
                plan: Mapping[str, Any]) -> dict[str, Any]:
    from dbabrain.common.schema_catalog import compare_fingerprints

    expect: set[str] = set()
    if not plan.get("skipped_tables"):
        expect |= {"tables", "columns", "indexes", "check_constraints", "foreign_keys", "sequences", "triggers"}
    if not plan.get("skipped_modules"):
        expect |= {"views", "functions", "procedures"}
    row_counts = []
    for step in plan_steps(plan):
        if step.kind == "data":
            table = str(step.detail.get("table") or step.name)
            left = int(step.detail.get("source_rows") or 0)
            right = engine.row_count(dest_cursor, request.dest.schema, table)
            row_counts.append({"table": table, "source": left, "destination": right, "match": left == right})
    comparison = compare_fingerprints(engine.fingerprint(source_cursor, request.source.schema),
                                      engine.fingerprint(dest_cursor, request.dest.schema), expect_equal=expect)
    return {"counts": comparison, "row_counts": row_counts,
            "mismatches": ([c["count"] for c in comparison if c["status"] == "MISMATCH"]
                           + [r["table"] for r in row_counts if not r["match"]])}


def copy_schema(parsed: SchemaCopyRequest, *, progress: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Plan - and, when asked, apply - one schema copy on PostgreSQL, MySQL or Oracle."""
    engine = engine_for(parsed)
    if hasattr(engine, "schema_of"):
        parsed = replace(parsed, source=replace(parsed.source, schema=engine.schema_of(parsed.source)),
                         dest=replace(parsed.dest, schema=engine.schema_of(parsed.dest)))
    say = progress or (lambda _message: None)
    started = time.monotonic()
    source_connection = _connect(engine, parsed.source, parsed)
    result: dict[str, Any] = {"mode": "plan" if parsed.plan_only else "apply"}
    dest_connection = None
    try:
        source_cursor = source_connection.cursor()
        _catalog_names(engine, source_cursor)
        if not engine.schema_exists(source_cursor, parsed.source.schema):
            raise SchemaCopyError(f"schema {parsed.source.schema!r} does not exist in {parsed.source.label()}.")
        if getattr(engine, "READS_IN_SCHEMA", False):
            engine.session(source_cursor, parsed.source.schema)
        say(f"[src ] {parsed.source.label()} ({engine.db_type})")
        plan = build_plan(engine, source_cursor, parsed)
        result["plan"] = plan
        if parsed.plan_only:
            result["applied"] = None
            result["message"] = "plan only - nothing was written."
            return result

        dest_connection = _connect(engine, parsed.dest, parsed)
        dest_cursor = dest_connection.cursor()
        _catalog_names(engine, dest_cursor)
        identity = engine.identity(dest_cursor)
        if identity["database_name"].lower() != parsed.dest.database.lower():
            raise SchemaCopyError(f"ABORT: connected to database {identity['database_name']!r}, expected "
                                  f"{parsed.dest.database!r}.")
        if parsed.assert_dest_instance and parsed.assert_dest_instance.lower() not in identity["server_name"].lower():
            raise SchemaCopyError(f"ABORT: connected to {identity['server_name']!r}, which does not match the required "
                                  f"{parsed.assert_dest_instance!r} - refusing to write to the wrong one.")
        if not parsed.assert_dest_instance:
            identity["warning"] = ("no assert_dest_instance was given, so only the database name was checked. The "
                                   "same database name commonly exists on several instances.")
        result["destination"] = identity
        say(f"[dest] {identity['server_name']} / {identity['database_name']}")
        with engine.lock(dest_cursor, parsed.resource_name(), parsed.lock_timeout_seconds) as unlocked:
            if unlocked:
                identity["warning"] = " ".join(filter(None, (identity.get("warning"), unlocked)))
                say(f"   {unlocked}")
            result["applied"] = apply_plan(engine, plan, source_cursor=source_cursor, dest_cursor=dest_cursor,
                                           request=parsed, dest_connection=dest_connection, say=say)
            if parsed.verify:
                def compare() -> dict[str, Any]:
                    _catalog_names(engine, dest_cursor)
                    return verify_copy(engine, source_cursor, dest_cursor, parsed, plan)

                result["verification"] = verified(result["applied"], compare)
        errors = result["applied"]["errors"]
        result["message"] = (f"{len(plan['steps'])} step(s) applied to {parsed.dest.label()}"
                             + (f"; {len(errors)} failed." if errors else "."))
        return result
    finally:
        result["duration_ms"] = int((time.monotonic() - started) * 1000)
        db_connect.close_quietly(source_connection)
        if dest_connection is not None:
            db_connect.close_quietly(dest_connection)
