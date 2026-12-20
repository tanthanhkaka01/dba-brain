"""``db migrate-types`` - a PostgreSQL store made before 2.0.0 moved onto typed columns (1.504).

The operator, 2026-12-03 (translated): *PostgreSQL must not store text for a datetime column ... every
column with its type and a clear limit, done in the DB backend*. Until 2.0.0 the store's DDL was
SQLite's - 588 bare ``TEXT``, 247 ``INTEGER``, 11 ``REAL`` - and a PostgreSQL store took it as written:
a moment was text, a flag an integer, a JSON document text. 2.0.0 declares each column once with its
type (``TIMESTAMPTZ``, ``BOOLEAN``, ``NUMERIC(p, s)``, ``VARCHAR(n)``, ``JSON``); a new store is made
typed, and an older one is refused by every store (:data:`dbabrain.db.backend.UNTYPED_STORE`) until
this command has moved it.

**What it compares against is what the code makes.** Every store builds its schema into a scratch
schema beside the live one (``<schema>_typed_probe``), and the live columns are read against it - one
source of truth, the same DDL a new store gets, never a second list kept here. The scratch schema is
dropped when the command ends.

**Without ``--apply`` it only reads** (and builds and drops that scratch schema): per table, the
columns that change and from what to what, and one scan of the table counting the values that would
not convert - a moment that does not read as one, JSON that is not, a text longer than its new limit,
a number beyond its precision. A store holding one is named, and ``--apply`` refuses it.

**With ``--apply``**, writers stopped first (refused while another ``dbabrain`` session is connected):

1. the restore moments written in other clocks are moved to UTC
   (:func:`dbabrain.db.backup_catalog.restore_moments_to_utc`), on the text they still are;
2. the views are dropped (a column a view reads cannot change type);
3. table by table, one transaction and one rewrite each: the partial indexes and CHECKs on a changing
   column are dropped (``is_active = 1`` and ``x IN (0, 1)`` cannot be read against a boolean), every
   column changed in one ``ALTER TABLE`` - ``''`` becomes ``NULL``, ``0/1`` false/true, Telegram's Unix
   time a moment - and the scratch schema's CHECKs put back (``NOT VALID``, then validated);
   ``schema_meta`` last, because a store whose ``schema_meta`` is typed reads as migrated;
4. every store's ``initialize`` puts back the views, the indexes and the compatibility functions.

A table that fails rolls back alone and is named; what went before it stays done, and the command run
again goes on from there (a column already of its type is not touched). Measured on a copy first: the
estate's store is ~80 GB, and every changed table is rewritten whole.
"""

from __future__ import annotations

import dataclasses
import inspect
import sys
import time
from typing import Any, Callable, Iterable

PROBE_SUFFIX = "_typed_probe"

#: information_schema's type names, as an ALTER TABLE writes them.
_TYPE_WORDS = {"timestamp with time zone": "timestamptz", "character varying": "varchar",
               "double precision": "double precision", "boolean": "boolean", "json": "json",
               "jsonb": "jsonb", "text": "text", "bigint": "bigint", "integer": "integer",
               "smallint": "smallint", "date": "date", "real": "real", "numeric": "numeric"}

#: A moment as the store wrote one: ISO date and time, an optional fraction and offset.
_MOMENT = r"^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?)? ?(Z|[+-]\d{2}(:?\d{2})?)?$"


def _say(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


def type_text(row: dict[str, Any]) -> str:
    """A column's type as ``information_schema.columns`` states it, in DDL form."""
    word = _TYPE_WORDS.get(str(row["data_type"]), str(row["data_type"]))
    if word == "varchar" and row.get("character_maximum_length"):
        return f"varchar({int(row['character_maximum_length'])})"
    if word == "numeric" and row.get("numeric_precision") is not None and row.get("numeric_scale") is not None:
        return f"numeric({int(row['numeric_precision'])},{int(row['numeric_scale'])})"
    return word


def converted(column: str, old: str, new: str) -> str:
    """The ``USING`` expression that moves one column's values from ``old`` to ``new`` - never a cast
    that cuts: a text too long for its ``varchar(n)`` stops the statement rather than lose its end."""
    quoted = f'"{column}"'
    text_like = old in ("text",) or old.startswith("varchar")
    if new == "timestamptz":
        if old in ("bigint", "integer"):
            return f"to_timestamp({quoted})"               # Telegram's message_date was its Unix time
        return f"NULLIF(btrim({quoted}::text), '')::timestamptz" if text_like else f"{quoted}::timestamptz"
    if new == "date":
        return f"NULLIF(btrim({quoted}::text), '')::date" if text_like else f"{quoted}::date"
    if new == "boolean":
        return f"(NULLIF(btrim({quoted}::text), '')::integer <> 0)" if text_like else f"({quoted} <> 0)"
    if new in ("json", "jsonb"):
        return f"NULLIF({quoted}::text, '')::{new}"
    if new.startswith("numeric"):
        return f"NULLIF(btrim({quoted}::text), '')::numeric" if text_like else f"{quoted}::numeric"
    return quoted                                        # varchar(n) / text: assigned, so never cut


def _columns(conn: Any, schema: str) -> dict[str, dict[str, dict[str, Any]]]:
    tables: dict[str, dict[str, dict[str, Any]]] = {}
    for row in conn.execute(
            "SELECT c.table_name, c.column_name, c.data_type, c.character_maximum_length, c.numeric_precision, "
            "c.numeric_scale, c.column_default, c.is_nullable, c.ordinal_position FROM information_schema.columns c "
            "JOIN information_schema.tables t ON t.table_schema = c.table_schema AND t.table_name = c.table_name "
            "WHERE c.table_schema = ? AND t.table_type = 'BASE TABLE' ORDER BY c.table_name, c.ordinal_position",
            (schema,)).fetchall():
        tables.setdefault(str(row["table_name"]), {})[str(row["column_name"])] = dict(row)
    return tables


def _unqualified(text: str, probe: str) -> str:
    return str(text).replace(f'"{probe}".', "").replace(f"{probe}.", "")


def plan(live: dict, probe: dict, *, probe_schema: str) -> list[dict[str, Any]]:
    """Per live table that the code also makes: the columns to change and the columns to add."""
    out = []
    for table in sorted(set(live) & set(probe)):
        changes, adds = [], []
        for column, want in probe[table].items():
            have = live[table].get(column)
            if have is None:
                adds.append({"column": column, "type": type_text(want), "nullable": want["is_nullable"] == "YES",
                             "default": _unqualified(want["column_default"], probe_schema)
                             if want["column_default"] is not None else None})
                continue
            old, new = type_text(have), type_text(want)
            if old != new and not (old == "bigint" and new == "bigint"):
                changes.append({"column": column, "from": old, "to": new,
                                "default": _unqualified(want["column_default"], probe_schema)
                                if want["column_default"] is not None else None})
        if changes or adds:
            out.append({"table": table, "changes": changes, "adds": adds})
    # schema_meta last: a typed schema_meta is what says the store is migrated.
    out.sort(key=lambda item: item["table"] == "schema_meta")
    return out


def blockers(conn: Any, table: str, changes: list[dict[str, Any]]) -> dict[str, int]:
    """One scan of ``table``: per changing column, how many values would not convert."""
    checks, params = [], []
    for change in changes:
        quoted, old, new = f'"{change["column"]}"', change["from"], change["to"]
        text_like = old == "text" or old.startswith("varchar")
        if new in ("timestamptz", "date") and text_like:
            # The pattern a parameter: its '?' would read as a placeholder in the statement.
            # LATEST is a restore's asked moment before 2.0.0: the data step moves it before the type.
            checks.append((change["column"], f"count(*) FILTER (WHERE btrim({quoted}) <> '' "
                                             f"AND upper(btrim({quoted})) <> 'LATEST' AND {quoted} !~ ?)"))
            params.append(_MOMENT)
        elif new in ("json", "jsonb"):
            checks.append((change["column"], f"count(*) FILTER (WHERE {quoted} <> '' AND NOT json_valid({quoted}::text))"))
        elif new.startswith("varchar("):
            limit = int(new[len("varchar("):-1])
            checks.append((change["column"], f"count(*) FILTER (WHERE length({quoted}) > {limit})"))
        elif new.startswith("numeric(") and not text_like:
            precision, scale = (int(part) for part in new[len("numeric("):-1].split(","))
            checks.append((change["column"], f"count(*) FILTER (WHERE abs({quoted}) >= 1e{precision - scale})"))
        elif new == "boolean" and not text_like:
            checks.append((change["column"], f"count(*) FILTER (WHERE {quoted} NOT IN (0, 1))"))
    if not checks:
        return {}
    row = conn.execute(f'SELECT {", ".join(sql for _, sql in checks)} FROM "{table}"', tuple(params)).fetchone()
    return {column: int(row[index]) for index, (column, _) in enumerate(checks) if int(row[index])}


def _writers(conn: Any, application_name: str) -> list[str]:
    rows = conn.execute(
        "SELECT pid, application_name, coalesce(client_addr::text, 'local') AS addr, state FROM pg_stat_activity "
        "WHERE datname = current_database() AND pid <> pg_backend_pid() AND application_name LIKE ?",
        (f"{application_name or 'dbabrain'}%",)).fetchall()
    return [f"pid {row['pid']} {row['application_name']} from {row['addr']} ({row['state']})" for row in rows]


def _probe_target(target: Any) -> tuple[Any, str]:
    store = target.store
    schema = f"{store.postgresql.schema or 'public'}{PROBE_SUFFIX}"
    probe_store = dataclasses.replace(store, postgresql=dataclasses.replace(store.postgresql, schema=schema))
    return type(target)(probe_store, key=target.key, password=target.password), schema


def initialize_all(target: Any, store_classes: Iterable[type]) -> None:
    """Every store's schema built on ``target``, whatever it recorded before. The per-process memo is
    keyed by the connection string, which the scratch schema shares with the live one when the store
    states its string whole - so it is forgotten first."""
    from dbabrain.db import backend as backend_mod

    backend_mod.reset_schema_ready()
    for store_class in store_classes:
        store = store_class(target)
        if "force" in inspect.signature(store.initialize).parameters:
            store.initialize(force=True)
        else:
            store.initialize()


def _build_probe(target: Any, store_classes: Iterable[type]) -> tuple[Any, str]:
    probe, schema = _probe_target(target)
    with target.connect() as conn:
        conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        conn.execute(f'CREATE SCHEMA "{schema}"')
        conn.commit()
    initialize_all(probe, store_classes)
    return probe, schema


def _drop_probe(target: Any, schema: str) -> None:
    with target.connect() as conn:
        conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        conn.commit()


def _checks(conn: Any, schema: str, table: str) -> dict[str, tuple[str, set[str]]]:
    """A table's CHECK constraints: name -> (definition, the columns it reads)."""
    found: dict[str, tuple[str, set[str]]] = {}
    for row in conn.execute(
            "SELECT con.conname, pg_get_constraintdef(con.oid) AS definition, "
            "array_to_string(ARRAY(SELECT a.attname FROM pg_attribute a WHERE a.attrelid = con.conrelid "
            "AND a.attnum = ANY (con.conkey)), ',') AS columns "
            "FROM pg_constraint con JOIN pg_class c ON c.oid = con.conrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = ? AND c.relname = ? AND con.contype = 'c'", (schema, table)).fetchall():
        found[str(row["conname"])] = (str(row["definition"]), set(filter(None, str(row["columns"]).split(","))))
    return found


def _partial_indexes(conn: Any, schema: str, table: str) -> dict[str, str]:
    """A table's partial indexes: name -> definition."""
    return {str(row["indexname"]): str(row["indexdef"]) for row in conn.execute(
        "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = ? AND tablename = ? "
        "AND indexdef LIKE '% WHERE %'", (schema, table)).fetchall()}


def _views(conn: Any, schema: str) -> dict[str, str]:
    return {str(row["viewname"]): str(row["definition"]) for row in conn.execute(
        "SELECT viewname, definition FROM pg_views WHERE schemaname = ?", (schema,)).fetchall()}


def migrate_table(conn: Any, item: dict[str, Any], *, live_schema: str, probe_schema: str) -> dict[str, Any]:
    """One table moved, in one transaction and one rewrite; answers what it did."""
    table = item["table"]
    changing = {change["column"] for change in item["changes"]}
    conn.execute("SET lock_timeout = '30s'")
    # A partial index's predicate is read again against the new type, and `is_active = 1` cannot be
    # read against a boolean: dropped, and made again below as the scratch schema has it.
    dropped_indexes = _partial_indexes(conn, live_schema, table) if changing else {}
    for name in dropped_indexes:
        conn.execute(f'DROP INDEX "{name}"')
    live_checks = _checks(conn, live_schema, table)
    dropped_checks = [name for name, (_, columns) in live_checks.items() if columns & changing]
    for name in dropped_checks:
        conn.execute(f'ALTER TABLE "{table}" DROP CONSTRAINT "{name}"')
    parts = []
    for add in item["adds"]:
        default = f" DEFAULT {add['default']}" if add["default"] is not None else ""
        parts.append(f'ADD COLUMN IF NOT EXISTS "{add["column"]}" {add["type"]}{default}'
                     + ("" if add["nullable"] else " NOT NULL"))
    for change in item["changes"]:
        column = f'"{change["column"]}"'
        parts.append(f"ALTER COLUMN {column} DROP DEFAULT")
        parts.append(f"ALTER COLUMN {column} TYPE {change['to']} USING "
                     f"{converted(change['column'], change['from'], change['to'])}")
        if change["default"] is not None:
            parts.append(f"ALTER COLUMN {column} SET DEFAULT {change['default']}")
    started = time.monotonic()
    if parts:
        conn.execute(f'ALTER TABLE "{table}" ' + ", ".join(parts))
    made = _partial_indexes(conn, probe_schema, table)
    for name, definition in dropped_indexes.items():
        again = made.get(name, definition)
        conn.execute(again.replace(f" ON {probe_schema}.", " ON ").replace(f' ON "{probe_schema}".', " ON ")
                     .replace(f" ON {live_schema}.", " ON ").replace(f' ON "{live_schema}".', " ON "))
    wanted = _checks(conn, probe_schema, table)
    added = []
    for name, (definition, columns) in wanted.items():
        if columns & changing and name not in _checks(conn, live_schema, table):
            conn.execute(f'ALTER TABLE "{table}" ADD CONSTRAINT "{name}" '
                         f"{_unqualified(definition, probe_schema)} NOT VALID")
            added.append(name)
    conn.commit()
    unvalidated = []
    for name in added:
        try:
            conn.execute(f'ALTER TABLE "{table}" VALIDATE CONSTRAINT "{name}"')
            conn.commit()
        except Exception:  # noqa: BLE001 - kept NOT VALID and named: it holds every new row.
            conn.rollback()
            unvalidated.append(name)
    return {"table": table, "changed": sorted(changing), "added": [add["column"] for add in item["adds"]],
            "indexes_made_again": sorted(dropped_indexes), "checks_put_back": added, "not_validated": unvalidated,
            "seconds": round(time.monotonic() - started, 1)}


def run(target: Any, store_classes: Iterable[type], *, apply: bool,
        restore_moments: Callable[[Any], dict[str, int]]) -> dict[str, Any]:
    """The command: the plan (and its scan), and with ``apply`` the migration. Answers one report."""
    if target.is_sqlite:
        return {"backend": "sqlite", "applied": False, "tables": [],
                "message": "A SQLite store has no column types to move: its DDL is rendered as SQLite's own."}
    classes = tuple(store_classes)
    live_schema = target.store.postgresql.schema or "public"
    _say(f"building what this version makes in {live_schema}{PROBE_SUFFIX} ...")
    probe, probe_schema = _build_probe(target, classes)
    try:
        with target.connect() as conn:
            items = plan(_columns(conn, live_schema), _columns(conn, probe_schema), probe_schema=probe_schema)
            sizes = {str(row["relname"]): int(row["bytes"]) for row in conn.execute(
                "SELECT c.relname, pg_total_relation_size(c.oid) AS bytes FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = ? AND c.relkind = 'r'",
                (live_schema,)).fetchall()}
            for item in items:
                item["bytes"] = sizes.get(item["table"], 0)
                _say(f"scanning {item['table']} ({item['bytes'] / 1e9:.2f} GB, {len(item['changes'])} column(s)) ...")
                item["blocked"] = blockers(conn, item["table"], item["changes"])
            writers = _writers(conn, target.store.postgresql.application_name)
            # Every table has its primary key (2.0.0, the operator): the archives that had none are
            # keyed here too, an id held twice by the same row kept once in the table - the extra copies
            # MOVED into <table>_same_rows_<stamp>, named in the plan's keys and kept (2.3, F3: nothing is deleted).
            from dbabrain.db import archive_keys

            keys_stamp = archive_keys.stamp_now()
            keys = archive_keys.plan(conn, backend="postgresql", stamp=keys_stamp)
        blocked = {item["table"]: item["blocked"] for item in items if item["blocked"]}
        blocked.update({entry["table"]: {entry["key"]: f"{entry.get('missing_ids', 0)} missing, "
                                                       f"{entry.get('ids_that_differ', 0)} held by rows that differ"}
                        for entry in keys if entry["state"] == "blocked"})
        report: dict[str, Any] = {"backend": "postgresql", "schema": live_schema, "applied": False,
                                  "tables": items, "keys": keys, "blocked": blocked, "writers": writers}
        if not apply:
            return report
        if blocked:
            report["message"] = "refused: values that would not convert - named under blocked; nothing was changed"
            return report
        if writers:
            report["message"] = ("refused: other dbabrain sessions are connected - stop every dbabrain process "
                                 "that writes this store first; nothing was changed")
            return report
        done = []
        with target.connect() as conn:
            # The CHECKs put back read json_valid(json), and the code cuts a moment with substr(): the
            # functions this version adds, in the store's schema before the first table moves - made
            # as every initialize makes them (an empty script runs only them, untranslated).
            conn.executescript("")
            # The columns this version adds first: the data step writes restore_runs.latest.
            for item in items:
                for add in item["adds"]:
                    default = f" DEFAULT {add['default']}" if add["default"] is not None else ""
                    conn.execute(f'ALTER TABLE "{item["table"]}" ADD COLUMN IF NOT EXISTS "{add["column"]}" '
                                 f'{add["type"]}{default}' + ("" if add["nullable"] else " NOT NULL"))
            conn.commit()
            if any(item["table"] == "restore_runs" and any(c["column"] == "point_in_time" for c in item["changes"])
                   for item in items):
                report["restore_moments"] = restore_moments(conn)
                conn.commit()
            # A column a view reads cannot change type: the views go, and come back as the scratch
            # schema has them once every table is moved.
            views = _views(conn, live_schema)
            for view in views:
                conn.execute(f'DROP VIEW IF EXISTS "{view}"')
            conn.commit()
            for item in items:
                _say(f"moving {item['table']} ...")
                try:
                    done.append(migrate_table(conn, item, live_schema=live_schema, probe_schema=probe_schema))
                except Exception as exc:  # noqa: BLE001 - this table rolled back alone, and is named.
                    conn.rollback()
                    done.append({"table": item["table"], "error": f"{type(exc).__name__}: {exc}"[:600]})
            if not any(entry.get("error") for entry in done):
                _say("keying the archives that have no primary key ...")
                try:
                    report["keys"] = archive_keys.apply(conn, backend="postgresql", schema_sql={}, stamp=keys_stamp)
                    conn.commit()
                except Exception as exc:  # noqa: BLE001 - named; the types are moved already.
                    conn.rollback()
                    done.append({"table": "archive keys", "error": f"{type(exc).__name__}: {exc}"[:600]})
            made = _views(conn, probe_schema)
            for view, definition in views.items():
                body = _unqualified(made.get(view, definition), probe_schema)
                try:
                    conn.execute(f'CREATE OR REPLACE VIEW "{view}" AS {body}')
                    conn.commit()
                except Exception as exc:  # noqa: BLE001 - named; the store's initialize makes it too.
                    conn.rollback()
                    done.append({"table": f"view {view}", "error": f"{type(exc).__name__}: {exc}"[:600]})
            report["views_made_again"] = sorted(views)
        report["done"] = done
        failed = [entry["table"] for entry in done if entry.get("error")]
        if not failed:
            # The compatibility functions (substr on a moment, json_valid on json) and whatever else the
            # code makes that the store did not have yet.
            initialize_all(target, classes)
        report["applied"] = not failed
        report["message"] = (f"{len(done)} table(s) moved; views, indexes and functions put back" if not failed else
                             f"failed: {', '.join(failed)} - rolled back alone; run it again once the cause is fixed")
        return report
    finally:
        _drop_probe(target, probe_schema)


# --------------------------------------------------------------------------- #
# --into: a typed copy beside the old store, which is left as it was
# --------------------------------------------------------------------------- #
#: The restore tables whose moments are moved in Python (offsets read per row) before they are typed.
_RESTORE_TABLES = ("restore_runs", "restore_chain_files")


def _into_target(target: Any, schema: str) -> Any:
    store = target.store
    into_store = dataclasses.replace(store, postgresql=dataclasses.replace(store.postgresql, schema=schema))
    return type(target)(into_store, key=target.key, password=target.password)


def _plain_indexes(conn: Any, schema: str, table: str) -> dict[str, str]:
    """A table's indexes that no constraint owns: name -> definition (dropped for the load, made after)."""
    return {str(row["indexname"]): str(row["indexdef"]) for row in conn.execute(
        "SELECT i.indexname, i.indexdef FROM pg_indexes i WHERE i.schemaname = ? AND i.tablename = ? "
        "AND NOT EXISTS (SELECT 1 FROM pg_constraint con JOIN pg_class ic ON ic.oid = con.conindid "
        "JOIN pg_namespace n ON n.oid = ic.relnamespace WHERE n.nspname = i.schemaname AND ic.relname = i.indexname)",
        (schema, table)).fetchall()}


def _identity_columns(conn: Any, schema: str, table: str) -> list[str]:
    return [str(row["column_name"]) for row in conn.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = ? AND table_name = ? "
        "AND (is_identity = 'YES' OR column_default LIKE 'nextval(%')", (schema, table)).fetchall()]


def _primary_key(conn: Any, schema: str, table: str) -> tuple[str, list[str]]:
    row = conn.execute(
        "SELECT con.conname, array_to_string(ARRAY(SELECT a.attname FROM unnest(con.conkey) WITH ORDINALITY k(n, i) "
        "JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.n ORDER BY k.i), ',') AS columns "
        "FROM pg_constraint con JOIN pg_class c ON c.oid = con.conrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = ? AND c.relname = ? AND con.contype = 'p'", (schema, table)).fetchone()
    return (str(row["conname"]), str(row["columns"]).split(",")) if row else ("", [])


def duplicated_keys(conn: Any, schema: str, table: str, key: list[str]) -> dict[str, int]:
    """In a source table that has no primary key, the ids held more than once: how many ids, how many
    extra rows, and how many ids whose rows are not the same (those a copy must not choose between)."""
    columns = ", ".join(f'"{column}"' for column in key)
    row = conn.execute(
        f"SELECT count(*) AS ids, coalesce(sum(n - 1), 0) AS extra, count(*) FILTER (WHERE kinds > 1) AS differ "
        f'FROM (SELECT count(*) AS n, count(DISTINCT t::text) AS kinds FROM "{schema}"."{table}" t '
        # Only the ids held twice are turned into text: the archive is tens of GB.
        f'WHERE ({columns}) IN (SELECT {columns} FROM "{schema}"."{table}" GROUP BY {columns} HAVING count(*) > 1) '
        f"GROUP BY {columns}) d").fetchone()
    return {"ids": int(row["ids"]), "extra_rows": int(row["extra"]), "ids_that_differ": int(row["differ"])}


def copy_table(conn: Any, table: str, *, source: str, into: str, have: dict[str, dict[str, Any]],
               want: dict[str, dict[str, Any]], from_temp: bool) -> dict[str, Any]:
    """One table copied into its typed twin, in one transaction: its plain indexes and CHECKs set aside
    for the load and made again after (the CHECKs NOT VALID, then validated), every value converted as
    ``--apply`` converts it in place, the identity carried on from the highest id copied."""
    started = time.monotonic()
    columns = [column for column in want if column in have]
    expressions = []
    for column in columns:
        old, new = type_text(have[column]), type_text(want[column])
        expressions.append(f'"{column}"' if old == new else converted(column, old, new))
    indexes = _plain_indexes(conn, into, table)
    checks = _checks(conn, into, table)
    for name in indexes:
        conn.execute(f'DROP INDEX "{into}"."{name}"')
    for name in checks:
        conn.execute(f'ALTER TABLE "{into}"."{table}" DROP CONSTRAINT "{name}"')
    origin = f'pg_temp."{table}"' if from_temp else f'"{source}"."{table}"'
    names = ", ".join(f'"{column}"' for column in columns)
    # A table that had no key before 0.24.0 (the archives) can hold an id twice - an archive pass
    # that ran again. Rows that are the same are kept once; an id whose rows differ stops the table.
    on_conflict, duplicates = "", None
    key_name, key = _primary_key(conn, into, table)
    if key and not from_temp and not _primary_key(conn, source, table)[1]:
        duplicates = duplicated_keys(conn, source, table, key)
        if duplicates["ids_that_differ"]:
            raise ValueError(f"{duplicates['ids_that_differ']} id(s) held by rows that differ in {source}.{table}: "
                             "nothing chosen between them")
        if duplicates["ids"]:
            on_conflict = f' ON CONFLICT ON CONSTRAINT "{key_name}" DO NOTHING'
    cursor = conn.execute(f'INSERT INTO "{into}"."{table}" ({names}) OVERRIDING SYSTEM VALUE '
                          f'SELECT {", ".join(expressions)} FROM {origin}{on_conflict}')
    rows = getattr(cursor, "rowcount", -1)
    for definition in indexes.values():
        conn.execute(definition)
    for column in _identity_columns(conn, into, table):
        conn.execute(f"SELECT setval(pg_get_serial_sequence(?, ?), m, true) FROM "
                     f'(SELECT max("{column}") AS m FROM "{into}"."{table}") x WHERE m IS NOT NULL',
                     (f'"{into}"."{table}"', column))
    for name, (definition, _) in checks.items():
        conn.execute(f'ALTER TABLE "{into}"."{table}" ADD CONSTRAINT "{name}" {definition} NOT VALID')
    conn.commit()
    unvalidated = []
    for name in checks:
        try:
            conn.execute(f'ALTER TABLE "{into}"."{table}" VALIDATE CONSTRAINT "{name}"')
            conn.commit()
        except Exception:  # noqa: BLE001 - kept NOT VALID and named: it holds every new row.
            conn.rollback()
            unvalidated.append(name)
    conn.execute(f'ANALYZE "{into}"."{table}"')
    conn.commit()
    return {"table": table, "rows": rows, "converted": sum(1 for c in columns if type_text(have[c]) != type_text(want[c])),
            "not_in_source": [c for c in want if c not in have], "not_validated": unvalidated,
            "same_rows_kept_once": duplicates,
            "seconds": round(time.monotonic() - started, 1)}


def copy_into(target: Any, into: str, store_classes: Iterable[type], *, apply: bool, replace: bool,
              restore_moments: Callable[[Any], dict[str, int]]) -> dict[str, Any]:
    """``migrate-types --into SCHEMA``: the store copied into a new schema made typed by this version,
    the old one left untouched as the way back. Without ``apply`` it only reads (as the in-place plan
    does); with it the target schema is made by every store's ``initialize`` and each table copied."""
    if target.is_sqlite:
        return {"backend": "sqlite", "applied": False, "tables": [],
                "message": "A SQLite store has no column types to move: its DDL is rendered as SQLite's own."}
    classes = tuple(store_classes)
    source = target.store.postgresql.schema or "public"
    if not into or into == source:
        return {"backend": "postgresql", "applied": False, "tables": [],
                "message": f"refused: --into names the schema to make, other than the store's own ({source})"}
    with target.connect() as conn:
        existing = int(conn.execute(
            "SELECT count(*) AS n FROM information_schema.tables WHERE table_schema = ?", (into,)).fetchone()["n"])
    if not apply:
        # The read is the in-place plan's: what changes and what would not convert.
        report = run(target, classes, apply=False, restore_moments=restore_moments)
        report.update({"into": into, "source": source, "into_tables_before": existing})
        return report
    # No scan before the copy: the source is never written, and a value that would not convert stops
    # its own table's INSERT, which is named and rolled back alone.
    report = {"backend": "postgresql", "schema": source, "into": into, "source": source,
              "into_tables_before": existing, "applied": False}
    if existing and not replace:
        report["message"] = (f"refused: schema {into} already holds {existing} table(s) - --replace drops it "
                             "first; nothing was changed")
        return report
    into_target = _into_target(target, into)
    with target.connect() as conn:
        conn.execute(f'DROP SCHEMA IF EXISTS "{into}" CASCADE')
        conn.execute(f'CREATE SCHEMA "{into}"')
        conn.commit()
    _say(f"making the typed store in {into} ...")
    initialize_all(into_target, classes)
    done = []
    with target.connect() as conn:
        have_all, want_all = _columns(conn, source), _columns(conn, into)
        # schema_meta stays as this version wrote it: the copy is of this version's shape.
        tables = [table for table in sorted(want_all) if table in have_all and table != "schema_meta"]
        # What the stores seeded goes first, in one statement: a table a foreign key reads cannot be
        # emptied alone.
        conn.execute("TRUNCATE " + ", ".join(f'"{into}"."{table}"' for table in tables))
        conn.commit()
        # The restore moments are moved on a session copy of the two tables, the source untouched:
        # unqualified names find pg_temp first.
        for table in _RESTORE_TABLES:
            conn.execute(f'CREATE TEMP TABLE "{table}" AS SELECT * FROM "{source}"."{table}"')
        conn.execute('ALTER TABLE pg_temp."restore_runs" ADD COLUMN IF NOT EXISTS latest BOOLEAN NOT NULL DEFAULT FALSE')
        report["restore_moments"] = restore_moments(conn)
        conn.commit()
        have_all["restore_runs"] = dict(have_all["restore_runs"],
                                        latest={"data_type": "boolean", "column_default": None, "is_nullable": "NO"})
        # The load does not fire the foreign keys' triggers: the rows come whole from a store that held them.
        conn.execute("SET session_replication_role = replica")
        for table in tables:
            _say(f"copying {table} ...")
            started = time.monotonic()
            try:
                done.append(copy_table(conn, table, source=source, into=into, have=have_all[table],
                                       want=want_all[table], from_temp=table in _RESTORE_TABLES))
            except Exception as exc:  # noqa: BLE001 - this table rolled back alone, and is named.
                conn.rollback()
                conn.execute("SET session_replication_role = replica")
                done.append({"table": table, "error": f"{type(exc).__name__}: {exc}"[:600]})
            _say(f"  {done[-1].get('rows', '-')} row(s), {time.monotonic() - started:.0f} s"
                 + (f" - {done[-1]['error'][:200]}" if done[-1].get("error") else ""))
        conn.execute("SET session_replication_role = origin")
        conn.commit()
    report["done"] = done
    report["only_in_source"] = sorted(set(have_all) - set(want_all))
    failed = [entry["table"] for entry in done if entry.get("error")]
    if not failed:
        initialize_all(into_target, classes)
    report["applied"] = not failed
    report["message"] = (f"{len(done)} table(s) copied into {into}; {source} left as it was" if not failed else
                         f"failed: {', '.join(failed)} - rolled back alone; run it again with --replace")
    return report
