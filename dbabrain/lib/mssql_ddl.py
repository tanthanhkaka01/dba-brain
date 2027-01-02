"""Render SQL Server DDL from catalogue rows. Pure text in, pure text out — no connection.

The counterpart of :mod:`dbabrain.common.schema_catalog`, which reads ``sys.*`` and hands back
plain dicts. Splitting the two is what makes either testable: a renderer that owns a cursor can
only be exercised against a live instance, and a nine-column ``CREATE TABLE`` with a computed
column, a filtered unique index and a partition scheme is exactly the thing you want to assert on
without one.

**Every function here takes dicts and returns a string.** The dict keys are the ``sys.*`` column
names, unchanged, so a reader can go from the rendered statement back to the catalogue view it
came from without a translation table in between:

``column``      ``name, type_name, type_schema, is_user_defined, max_length, precision, scale,
                is_nullable, is_identity, collation_name, computed_definition, is_persisted, seed_value, increment_value,
                default_name, default_definition``
``key``         ``name, type (PK|UQ), type_desc, columns[{name, is_descending_key}]``
``index``       ``name, is_unique, type_desc, filter_definition, key_columns[], included_columns[],
                storage{}``
``storage``     ``data_space, data_space_type_desc, partition_column`` — what an ``ON`` clause needs
``check``       ``name, definition``
``foreign_key`` ``name, table, columns[], referenced_schema, referenced_table,
                referenced_columns[], delete_action, update_action``

**Idempotence is rendered separately from the statement**, as a `guard_*` predicate the caller
puts in front. That is not stylistic: applying it as ``<guard> EXEC(?)`` keeps the statement a
*bound parameter* rather than a string doubled into a literal, which is the difference between a
module body with an apostrophe in a comment working and silently truncating the batch. The plan
output can still show guard and statement side by side, so nothing is hidden from the reader.
"""

from __future__ import annotations

import datetime
import decimal
import re
from typing import Any, Iterable, Mapping, Sequence


#: Types whose declaration carries a length. ``max_length`` is in *bytes*, so the Unicode ones
#: are halved — the classic off-by-two that produces ``nvarchar(200)`` for a ``nvarchar(100)``.
LENGTH_TYPES = frozenset({"char", "varchar", "nchar", "nvarchar", "binary", "varbinary"})
#: Types declared with a scale only.
SCALE_TYPES = frozenset({"datetime2", "time", "datetimeoffset"})
#: Types declared with precision *and* scale.
PRECISION_TYPES = frozenset({"decimal", "numeric"})
#: The engine's other types, declared by their name alone.
PLAIN_TYPES = frozenset({
    "bigint", "bit", "date", "datetime", "float", "geography", "geometry", "hierarchyid", "image", "int", "json",
    "money", "ntext", "real", "smalldatetime", "smallint", "smallmoney", "sql_variant", "sysname", "text",
    "timestamp", "tinyint", "uniqueidentifier", "xml"})
#: Where a COLLATE clause is meaningful. Binary types have `max_length` but no collation.
COLLATABLE_TYPES = frozenset({"char", "varchar", "nchar", "nvarchar", "text", "ntext"})

#: Object types this module can rewrite into `CREATE OR ALTER`. Keyed by the word that appears
#: in the definition; the value is what replaces it.
_MODULE_KEYWORDS = ("procedure", "proc", "view", "function", "trigger")


def quote(name: Any) -> str:
    """``[name]``, with an embedded ``]`` doubled. The only correct way to write an identifier."""
    text = str(name)
    return "[" + text.replace("]", "]]") + "]"


def qualify(schema: str, name: str) -> str:
    """``[schema].[name]``."""
    return f"{quote(schema)}.{quote(name)}"


def quote_string(value: Any) -> str:
    """``N'...'`` — a Unicode string literal with its quotes doubled."""
    return "N'" + str(value).replace("'", "''") + "'"


def literal(value: Any) -> str:
    """One value as a SQL Server literal, for the places a bind parameter cannot go.

    Partition boundary values are the reason this exists: ``CREATE PARTITION FUNCTION ... FOR
    VALUES (...)`` takes no parameters, so the boundaries read out of
    ``sys.partition_range_values`` have to be written into the statement text. Getting a
    ``datetime`` boundary wrong there silently repartitions the table.
    """
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float, decimal.Decimal)):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "0x" + bytes(value).hex().upper()
    if isinstance(value, datetime.datetime):
        # ODBC canonical form, and the one SQL Server parses the same way under every DATEFORMAT
        # / language setting. `21` keeps the fractional seconds a datetime2 boundary may carry.
        return "'" + value.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "'"
    if isinstance(value, datetime.date):
        return "'" + value.isoformat() + "'"
    if isinstance(value, datetime.time):
        return "'" + value.strftime("%H:%M:%S.%f")[:-3] + "'"
    return quote_string(value)


# --------------------------------------------------------------------------- columns and tables


def render_type(column: Mapping[str, Any]) -> str:
    """The type as it must be declared: ``nvarchar(100)``, ``decimal(18,4)``, ``datetime2(3)``.

    **A user's own type is written ``[schema].[name]``, never as it reads.** Its name is whatever whoever made it
    chose, and it may hold a whole statement: written bare it ran on the destination as the login of the copy. It is
    asked first, since a user may call a type ``varchar``.
    """
    if column.get("is_user_defined"):
        return qualify(str(column["type_schema"]), str(column["type_name"]))
    type_name = str(column.get("type_name") or "").lower()
    if type_name in LENGTH_TYPES:
        max_length = int(column.get("max_length") or 0)
        if max_length == -1:
            size = "MAX"
        elif type_name in ("nchar", "nvarchar"):
            size = str(max_length // 2)
        else:
            size = str(max_length)
        return f"{type_name}({size})"
    if type_name in PRECISION_TYPES:
        return f"{type_name}({int(column.get('precision') or 0)},{int(column.get('scale') or 0)})"
    if type_name in SCALE_TYPES:
        return f"{type_name}({int(column.get('scale') or 0)})"
    # A type of the engine this list does not know yet is still a name, so it is quoted as one.
    return type_name if type_name in PLAIN_TYPES else quote(type_name)


def render_column(column: Mapping[str, Any]) -> str:
    """One column's line inside a ``CREATE TABLE``.

    A computed column is *only* its expression: it has a type in ``sys.columns``, and writing
    that type out produces a table whose column is no longer computed — the values silently stop
    tracking the expression and nothing reports it.
    """
    name = quote(column["name"])
    computed = column.get("computed_definition")
    if computed:
        line = f"{name} AS {computed}"
        return line + " PERSISTED" if column.get("is_persisted") else line

    line = f"{name} {render_type(column)}"
    collation = column.get("collation_name")
    if (collation and not column.get("is_user_defined")
            and str(column.get("type_name") or "").lower() in COLLATABLE_TYPES):
        line += f" COLLATE {collation}"
    if column.get("is_identity"):
        seed = int(column.get("seed_value") or 1)
        increment = int(column.get("increment_value") or 1)
        line += f" IDENTITY({seed},{increment})"
    if column.get("is_rowguidcol"):
        line += " ROWGUIDCOL"
    line += " NULL" if column.get("is_nullable") else " NOT NULL"
    if column.get("default_definition"):
        # Named, not anonymous: an auto-named default constraint gets a different name on every
        # instance, and the next comparison between the two tiers reports a difference that is not
        # one.
        if column.get("default_name"):
            line += f" CONSTRAINT {quote(column['default_name'])}"
        line += f" DEFAULT {column['default_definition']}"
    return line


def render_key_constraint(key: Mapping[str, Any]) -> str:
    """A PRIMARY KEY / UNIQUE line inside a ``CREATE TABLE``, clustered as the source has it."""
    columns = ", ".join(
        quote(item["name"]) + (" DESC" if item.get("is_descending_key") else "")
        for item in key.get("columns") or ()
    )
    kind = "PRIMARY KEY" if str(key.get("type") or "").upper() == "PK" else "UNIQUE"
    clustering = str(key.get("type_desc") or "").upper()
    clustering = f" {clustering}" if clustering in ("CLUSTERED", "NONCLUSTERED") else ""
    return f"CONSTRAINT {quote(key['name'])} {kind}{clustering} ({columns})"


def render_storage(storage: Mapping[str, Any] | None) -> str:
    """The ``ON ...`` clause: a partition scheme with its column, or a filegroup.

    Returned empty when there is nothing to say, so a caller can concatenate it unconditionally.
    **This is the clause whose absence cost the 2026-08-14 UAT hop 32 partitioned indexes** — the
    tables were created, every index landed on PRIMARY, and nothing failed.
    """
    if not storage:
        return ""
    name = storage.get("data_space")
    if not name:
        return ""
    if str(storage.get("data_space_type_desc") or "").upper() == "PARTITION_SCHEME":
        column = storage.get("partition_column")
        if not column:
            raise ValueError(
                f"partition scheme {name!r} named with no partitioning column; the ON clause "
                "cannot be written without one."
            )
        return f" ON {quote(name)}({quote(column)})"
    return f" ON {quote(name)}"


def render_create_table(schema: str, table: str, columns: Sequence[Mapping[str, Any]], *,
                        keys: Sequence[Mapping[str, Any]] = (),
                        storage: Mapping[str, Any] | None = None) -> str:
    """The whole ``CREATE TABLE``, with its inline key constraints and storage clause."""
    if not columns:
        raise ValueError(f"{schema}.{table} has no columns to create.")
    body = [render_column(column) for column in columns]
    # PK first, then unique constraints by name — a stable order, so two runs of this against the
    # same source produce byte-identical text and a diff between tiers means something.
    body += [render_key_constraint(key) for key in
             sorted(keys, key=lambda k: (str(k.get("type") or "") != "PK", str(k.get("name"))))]
    lines = ",\n".join("    " + line for line in body)
    return f"CREATE TABLE {qualify(schema, table)} (\n{lines}\n){render_storage(storage)};"


# ------------------------------------------------------------------------------------- indexes


def render_create_index(schema: str, table: str, index: Mapping[str, Any]) -> str:
    """One ``CREATE INDEX``, including the shapes a key-column loop drops on the floor.

    A **clustered columnstore index has no key columns at all**, so the obvious
    ``if not keys: continue`` skips it — and the table is created as a heap that reports as
    "copied". Columnstore, filtered, included and descending are all handled here so that no
    caller has to know which of them it is looking at.
    """
    type_desc = str(index.get("type_desc") or "NONCLUSTERED").upper().replace("_", " ")
    keys = index.get("key_columns") or ()
    included = index.get("included_columns") or ()
    unique = "UNIQUE " if index.get("is_unique") else ""

    if "COLUMNSTORE" in type_desc:
        if type_desc.startswith("CLUSTERED"):
            statement = (f"CREATE CLUSTERED COLUMNSTORE INDEX {quote(index['name'])} "
                         f"ON {qualify(schema, table)}")
        else:
            columns = ", ".join(quote(item["name"]) for item in keys)
            statement = (f"CREATE NONCLUSTERED COLUMNSTORE INDEX {quote(index['name'])} "
                         f"ON {qualify(schema, table)} ({columns})")
    else:
        if not keys:
            raise ValueError(
                f"index {index.get('name')!r} on {schema}.{table} is {type_desc} with no key "
                "columns; it cannot be scripted from sys.index_columns alone."
            )
        columns = ", ".join(
            quote(item["name"]) + (" DESC" if item.get("is_descending_key") else "")
            for item in keys
        )
        statement = (f"CREATE {unique}{type_desc} INDEX {quote(index['name'])} "
                     f"ON {qualify(schema, table)} ({columns})")
        if included:
            statement += " INCLUDE (" + ", ".join(quote(item["name"]) for item in included) + ")"
    if index.get("filter_definition"):
        statement += f" WHERE {index['filter_definition']}"
    return statement + render_storage(index.get("storage")) + ";"


# --------------------------------------------------------------------------------- constraints


def render_check_constraint(schema: str, table: str, check: Mapping[str, Any]) -> str:
    """``ALTER TABLE ... ADD CONSTRAINT ... CHECK (...)``, trusted unless the source was not."""
    keyword = "WITH NOCHECK ADD" if check.get("is_not_trusted") else "WITH CHECK ADD"
    return _as_enabled(schema, table, check, f"ALTER TABLE {qualify(schema, table)} {keyword} CONSTRAINT "
                                             f"{quote(check['name'])} CHECK {check['definition']};")


def _as_enabled(schema: str, table: str, constraint: Mapping[str, Any], statement: str) -> str:
    """``statement`` and, for a constraint that is disabled on the source, the one that disables it: ``ADD CONSTRAINT`` makes an enabled
    one, which refuses rows the source takes. A guard before them holds both (:func:`guarded`)."""
    if not constraint.get("is_disabled"):
        return statement
    return f"{statement}\nALTER TABLE {qualify(schema, table)} NOCHECK CONSTRAINT {quote(constraint['name'])};"


def render_foreign_key(schema: str, foreign_key: Mapping[str, Any]) -> str:
    """One foreign key, with its referential actions and the source's own trust state."""
    parent = ", ".join(quote(name) for name in foreign_key["columns"])
    referenced = ", ".join(quote(name) for name in foreign_key["referenced_columns"])
    keyword = "WITH NOCHECK ADD" if foreign_key.get("is_not_trusted") else "WITH CHECK ADD"
    statement = (
        f"ALTER TABLE {qualify(schema, foreign_key['table'])} {keyword} CONSTRAINT "
        f"{quote(foreign_key['name'])} FOREIGN KEY ({parent}) REFERENCES "
        f"{qualify(foreign_key['referenced_schema'], foreign_key['referenced_table'])} ({referenced})"
    )
    for clause, action in (("ON DELETE", foreign_key.get("delete_action")),
                           ("ON UPDATE", foreign_key.get("update_action"))):
        action = str(action or "NO_ACTION").upper()
        if action != "NO_ACTION":
            statement += f" {clause} {action.replace('_', ' ')}"
    return _as_enabled(schema, foreign_key["table"], foreign_key, statement + ";")


# ---------------------------------------------------------------------------------- partitions


def render_partition_function(name: str, *, parameter_type: str, boundary_right: bool,
                              values: Sequence[Any]) -> str:
    """``CREATE PARTITION FUNCTION``.

    ``boundary_right`` is ``sys.partition_functions.boundary_value_on_right``. Getting it
    backwards puts every row one partition out — a table that still queries correctly and whose
    partition elimination is silently wrong.
    """
    boundaries = ", ".join(literal(value) for value in values)
    direction = "RIGHT" if boundary_right else "LEFT"
    return (f"CREATE PARTITION FUNCTION {quote(name)} ({parameter_type}) "
            f"AS RANGE {direction} FOR VALUES ({boundaries});")


def render_partition_scheme(name: str, *, function_name: str,
                            filegroups: Sequence[str]) -> str:
    """``CREATE PARTITION SCHEME``. ``ALL TO`` when every partition lands on one filegroup."""
    unique = {str(group) for group in filegroups}
    if len(unique) == 1:
        return (f"CREATE PARTITION SCHEME {quote(name)} AS PARTITION {quote(function_name)} "
                f"ALL TO ({quote(next(iter(unique)))});")
    targets = ", ".join(quote(group) for group in filegroups)
    return (f"CREATE PARTITION SCHEME {quote(name)} AS PARTITION {quote(function_name)} "
            f"TO ({targets});")


# ----------------------------------------------------------------------------- change tracking


def render_change_tracking_database(database: str, *, retention: int, retention_units: str,
                                    auto_cleanup: bool) -> str:
    """``ALTER DATABASE ... SET CHANGE_TRACKING = ON``.

    Not cosmetic and not deferrable: a module that calls ``CHANGETABLE()`` fails to *create* with
    Msg 22105 when tracking is off, so this has to run before the modules phase or half the
    schema does not compile. Schema scripting from ``sys.tables`` carries no trace of it.
    """
    return (f"ALTER DATABASE {quote(database)} SET CHANGE_TRACKING = ON "
            f"(CHANGE_RETENTION = {int(retention)} {retention_units}, "
            f"AUTO_CLEANUP = {'ON' if auto_cleanup else 'OFF'});")


def render_change_tracking_table(schema: str, table: str, *,
                                 track_columns_updated: bool) -> str:
    """``ALTER TABLE ... ENABLE CHANGE_TRACKING``. The table must already exist."""
    return (f"ALTER TABLE {qualify(schema, table)} ENABLE CHANGE_TRACKING "
            f"WITH (TRACK_COLUMNS_UPDATED = {'ON' if track_columns_updated else 'OFF'});")


# -------------------------------------------------------------------------------------- modules


def as_create_or_alter(definition: str) -> str:
    """Rewrite a module's ``CREATE`` into ``CREATE OR ALTER``, leaving everything else alone.

    This is what makes the modules phase resumable: re-running it after a failure updates what is
    there instead of failing on all of it. The rewrite is deliberately narrow — the *first*
    ``CREATE <keyword>`` only, whitespace between the two words tolerated (``CREATE   PROCEDURE``
    is what SSMS writes after a rename), and the original text preserved on either side so
    comments, ``SET`` options and the body are untouched.
    """
    text = str(definition)
    # The code alone, each character where it was: a comment above the module may hold its older CREATE, and that one was rewritten.
    lowered = (_code_alone(text) or text).lower()
    best: tuple[int, int, str] | None = None
    for keyword in _MODULE_KEYWORDS:
        index = 0
        while True:
            index = lowered.find(keyword, index)
            if index == -1:
                break
            head = lowered.rfind("create", 0, index)
            # Only the gap between the two words, and only whitespace in it.
            if head != -1 and not lowered[head + len("create"):index].strip():
                span_end = index + len(keyword)
                if best is None or head < best[0]:
                    best = (head, span_end, keyword)
                break
            index += len(keyword)
    if best is None:
        return text
    head, span_end, keyword = best
    word = "PROCEDURE" if keyword in ("procedure", "proc") else keyword.upper()
    return text[:head] + f"CREATE OR ALTER {word}" + text[span_end:]


#: The clause of a module's header that says whose rights it runs with.
_EXECUTE_AS = re.compile(r"(?<![\w$#@])EXEC(?:UTE)?\s+AS\s+(?:(?:CALLER|SELF|OWNER)(?![\w$#@])|N?'[^']*')", re.IGNORECASE)
#: What may end a line, or be a letter of a keyword, to the server and not to :func:`_code_alone` - or the other way round.
_READ_TWO_WAYS = re.compile("\r(?!\n)|[\x0b\x0c\x1c-\x1e\x85\u2028\u2029\uff01-\uff5e]")


def _code_alone(text: str) -> str:
    """``text`` with every comment, string and quoted name blanked, each character where it was. ``""`` when one of them
    is not closed."""
    out, i, n = [], 0, len(text)
    while i < n:
        if text.startswith("--", i):
            end = text.find("\n", i)
            end = n if end < 0 else end
            out.append(" " * (end - i))
        elif text.startswith("/*", i):
            depth, end = 1, i + 2
            while depth and end < n:                       # T-SQL's comments nest
                step = 2 if text[end:end + 2] in ("/*", "*/") else 1
                depth += {"/*": 1, "*/": -1}.get(text[end:end + 2], 0)
                end += step
            if depth:
                return ""
            out.append(" " * (end - i))
        elif text[i] in "'\"[":
            close = "]" if text[i] == "[" else text[i]
            end = i + 1
            while True:
                end = text.find(close, end)
                if end < 0:
                    return ""
                if text[end + 1:end + 2] != close:
                    break
                end += 2
            end += 1
            out.append(text[i] + " " * (end - i - 2) + close)
        else:
            end = i + 1
            out.append(text[i])
        i = end
    return "".join(out)


def with_the_callers_rights(definition: str) -> str:
    """A module's definition with its ``EXECUTE AS`` made ``CALLER``, or ``""`` when the text does not say for certain
    where it stands.

    For a module the catalog says has one. It stands in the header, so it is the first in the code: the body may run
    ``EXECUTE AS CALLER`` as a statement of its own, and a comment or a string may say the words. A text with a character
    the server may read otherwise than this does is taken only when it says them once.
    """
    text = str(definition)
    found = _EXECUTE_AS.search(_code_alone(text))
    if found is None or (_READ_TWO_WAYS.search(text) and len(re.findall(r"EXEC(?:UTE)?\s+AS(?!\w)", text, re.IGNORECASE)) != 1):
        return ""
    return f"{text[:found.start()]}EXECUTE AS CALLER{text[found.end():]}"


_NAME = r"(?:\[[^\]]*(?:\]\][^\]]*)*\]|\"[^\"]*(?:\"\"[^\"]*)*\"|[\w$#@]+)"
_MODULE_HEADER = re.compile(rf"(?<![\w$#@])CREATE(?:\s+OR\s+ALTER)?\s+(?:PROCEDURE|PROC|FUNCTION|VIEW|TRIGGER)\s+({_NAME}(?:\s*\.\s*{_NAME})?)", re.IGNORECASE)


def _bare(name: str) -> str:
    name = name.strip()
    if name[:1] in ('[', '"'):
        close = "]" if name[0] == "[" else '"'
        return name[1:-1].replace(close * 2, close)
    return name


def module_under(definition: str, schema: str, name: str) -> str:
    """A module's definition with ``[schema].[name]`` where its header names it, or ``""`` when the text does not say for certain where.

    ``sys.sql_modules`` keeps the text as it was typed: the schema it was made in - or none, which is the default one of whoever runs it -
    and the name from before an ``sp_rename``. Run as it stands, a copy into another schema wrote the source's schema again, over the
    module there when both are in one database.
    """
    text = str(definition)
    found = _MODULE_HEADER.search(_code_alone(text))
    if found is None or _READ_TWO_WAYS.search(text[:found.end()]):
        return ""
    return text[:found.start(1)] + qualify(schema, name) + text[found.end(1):]


def times_schema_is_named(definition: str, schema: str) -> int:
    """How often a module's code names an object of ``schema`` by it. Dynamic SQL is a string and is not read."""
    text = str(definition)
    code = _code_alone(text)
    return sum(1 for found in re.finditer(rf"({_NAME})\s*\.(?!\s*\.)", code)
               if _bare(text[found.start(1):found.end(1)]).lower() == schema.lower() and not re.search(r"\.\s*$", code[:found.start()]))


#: ``[schema].[function](``: a user's scalar function is called by two names at the least, the server's own by one.
_CALLED = re.compile(r"((?:\[[^\]]*\]|\"[^\"]*\"|[\w$#@]+)\s*\.\s*(?:\[[^\]]*\]|\"[^\"]*\"|[\w$#@]+))\s*\(")


def functions_called(expression: str) -> list[str]:
    """The functions of a user that a constraint's stored expression calls, as it writes them, each once.

    Read from the text, which SQL Server writes itself out of what it parsed, every name in brackets:
    ``sys.sql_expression_dependencies`` says the same to a ``db_owner`` only, and a copy is best run by less. The method of
    a column's own type (``[place].[STIsValid]()``) reads the same and is answered too: an answer too many makes a
    check last, one too few runs it. A text that cannot be read answers with itself.
    """
    text = str(expression or "")
    code = _code_alone(text)
    if not code.strip() and text.strip():
        return [text]
    return list(dict.fromkeys(text[found.start(1):found.end(1)] for found in _CALLED.finditer(code)))


# --------------------------------------------------------------------------------------- guards


def guard_object_absent(schema: str, name: str, *, object_type: str = "") -> str:
    """``IF OBJECT_ID(...) IS NULL`` — put in front of a statement that creates that object."""
    target = quote_string(f"{schema}.{name}")
    kind = f", {quote_string(object_type)}" if object_type else ""
    return f"IF OBJECT_ID({target}{kind}) IS NULL"


def guard_index_absent(schema: str, table: str, index: str) -> str:
    """``IF NOT EXISTS (SELECT 1 FROM sys.indexes ...)``.

    An index is not an object: ``OBJECT_ID`` never finds one, so the object guard would re-run
    every ``CREATE INDEX`` on a second pass and fail on the first one that already exists.
    """
    return (f"IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = {quote_string(index)} "
            f"AND object_id = OBJECT_ID({quote_string(f'{schema}.{table}')}))")


def guard_partition_function_absent(name: str) -> str:
    return f"IF NOT EXISTS (SELECT 1 FROM sys.partition_functions WHERE name = {quote_string(name)})"


def guard_partition_scheme_absent(name: str) -> str:
    return f"IF NOT EXISTS (SELECT 1 FROM sys.partition_schemes WHERE name = {quote_string(name)})"


def guard_table_empty(schema: str, table: str) -> str:
    """``IF NOT EXISTS (SELECT 1 FROM <table>)`` — the guard the data phase needs.

    Read-then-write, and **that is its limit**: two processes both read empty and both load. It
    is the reason the copy runs under an application lock rather than trusting this.
    """
    return f"IF NOT EXISTS (SELECT 1 FROM {qualify(schema, table)})"


def guard_schema_absent(schema: str) -> str:
    return f"IF SCHEMA_ID({quote_string(schema)}) IS NULL"


def guarded(guard: str, statement: str) -> str:
    """Guard and statement as one readable line, for a plan a human is about to approve.

    Not what gets executed — the apply path binds the statement as a parameter instead of
    embedding it. This is the printable form.
    """
    if not guard:
        return statement
    body = statement.rstrip().rstrip(";")
    return f"{guard}\n    EXEC({quote_string(body)});"


def batch_lines(statements: Iterable[str]) -> str:
    """Statements joined into one script with ``GO`` between them, for writing to a file."""
    return "\nGO\n".join(str(statement).rstrip().rstrip(";") for statement in statements) + "\nGO\n"
