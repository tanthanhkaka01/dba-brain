"""Which tables of the store a reader below the admin level reads, and which rows of them.

The review of the MCP log on 2026-12-19: ``read-store`` took one list for everybody - the tables nobody reads
(``store_blocked_tables``) - and a level 80 user read ``mcp_requests`` (the email, address, country and app of every
caller), ``mcp_user_changes`` and ``ai_web_questions``, all allowed. The operator, that day: the metrics, the SQL tasks,
the SLA and the backups and restores are open; the MCP log and the Telegram, assistant, report, configuration,
feedback, key and node tables are the admin's. So below the admin level the tables read are **stated, by group** - a
table no group names (one a later version adds) is closed until it is named - and an admin reads every table but the
blocked ones. ``job_runs`` holds the runs of the tasks and the SLA **and** a row for each MCP call: a table may be open
with some of its rows held back (``job_code`` starting ``mcp.``), answered below the admin level as if absent.

Pure: the configuration's two lists read and held to their shape, and the text of a statement read against them.
The statement is read **whole** - its literals and comments too: a name hidden in a literal by a quoting trick
(``E'\\''``, ``$a$ $$ $a$``) or spelled by escapes (``U&"..."``) would otherwise pass. A name of a closed table
anywhere in it is refused; a reader who meant a literal rewrites it. The rows held back are answered through a view
of the same name for the one transaction (:mod:`dbabrain.db.read_only_query`), so a join, a subquery, a CTE or a
``UNION`` reads them as the view says; only a name qualified by its schema would reach past it, and that is refused.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from dbabrain.lib import errors

#: A table, column or group name as the configuration states it: a plain lower-case identifier.
_NAME = re.compile(r"^[a-z_][a-z0-9_]*$")
#: A held-back prefix: what the column's value starts with, e.g. ``mcp.`` - no quote, no wildcard of LIKE.
_PREFIX = re.compile(r"^[A-Za-z0-9_.:\-]+$")
#: The store's own catalogs: below the admin level they would show the closed tables' columns and, through PostgreSQL's
#: statistics (``pg_stats``), samples of their values.
_CATALOGS = re.compile(r"(?<![\w$])(pg_\w+|information_schema|sqlite_master|sqlite_schema|sqlite_temp_master|"
                       r"sqlite_temp_schema|sqlite_sequence|sqlite_stat\w*)(?![\w$])", re.IGNORECASE)
#: PostgreSQL's identifier with Unicode escapes - a table named without its letters.
_ESCAPED_NAME = re.compile(r"(?<![\w$])U&\s*\"", re.IGNORECASE)


#: SQLite takes a string for a name where a name belongs: ``main.'job_runs'``. Read as a string, its text is gone.
_STRING_AFTER_A_DOT = re.compile(r"\.\s*'")


class StoreReadingError(errors.ConfigError):
    """A list of open tables or of rows held back that is not of its shape."""


@dataclass(frozen=True)
class HeldRows:
    """Rows of an open ``table`` not answered below the admin level: those whose ``column`` starts with ``prefix``."""

    table: str
    column: str
    prefix: str


@dataclass(frozen=True)
class StoreReading:
    """Who reads the store, for one call: an admin reads every table but the blocked ones; below it, ``open_tables``
    only, without the rows ``held_back`` names."""

    admin: bool
    open_tables: frozenset[str] = frozenset()
    held_back: tuple[HeldRows, ...] = ()

    def held(self) -> tuple[HeldRows, ...]:
        """The rows held back for this reader - none for an admin."""
        return () if self.admin else self.held_back


def _name(value: Any, where: str) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not _NAME.match(text):
        raise StoreReadingError(f"{where} is a lower-case name (letters, digits, _); got {value!r}.")
    return text


def parse_open_tables(value: Any, *, where: str) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """``[{"group": ..., "tables": [...]}, ...]`` as ``((group, tables), ...)`` - every group named once, every table in
    one group only, and no list empty: a group with no table states nothing."""
    if not isinstance(value, list):
        raise StoreReadingError(f"{where} is a list of groups ({{group, tables}}); got {type(value).__name__}.")
    groups: list[tuple[str, tuple[str, ...]]] = []
    seen: dict[str, str] = {}
    for index, item in enumerate(value):
        at = f"{where}[{index}]"
        if not isinstance(item, dict) or set(item) != {"group", "tables"}:
            raise StoreReadingError(f"{at} is an object of exactly group and tables; got {item!r}.")
        group = _name(item["group"], f"{at}.group")
        if any(group == known for known, _tables in groups):
            raise StoreReadingError(f"{at}.group {group} is named twice.")
        tables = item["tables"]
        if not isinstance(tables, list) or not tables:
            raise StoreReadingError(f"{at}.tables is a list of one or more tables; got {tables!r}.")
        names = []
        for position, table in enumerate(tables):
            name = _name(table, f"{at}.tables[{position}]")
            if name in seen:
                raise StoreReadingError(f"{at}: table {name} is in group {seen[name]} already - a table is in one group.")
            seen[name] = group
            names.append(name)
        groups.append((group, tuple(names)))
    return tuple(groups)


def parse_held_back(value: Any, *, where: str) -> tuple[HeldRows, ...]:
    """``[{"table", "column", "prefix"}, ...]`` - one entry per table."""
    if not isinstance(value, list):
        raise StoreReadingError(f"{where} is a list of {{table, column, prefix}}; got {type(value).__name__}.")
    held: list[HeldRows] = []
    for index, item in enumerate(value):
        at = f"{where}[{index}]"
        if not isinstance(item, dict) or set(item) != {"table", "column", "prefix"}:
            raise StoreReadingError(f"{at} is an object of exactly table, column and prefix; got {item!r}.")
        table, column = _name(item["table"], f"{at}.table"), _name(item["column"], f"{at}.column")
        prefix = item["prefix"]
        if not isinstance(prefix, str) or not _PREFIX.match(prefix):
            raise StoreReadingError(f"{at}.prefix is the text a value starts with (letters, digits, . _ : -); "
                                    f"got {prefix!r}.")
        if any(entry.table == table for entry in held):
            raise StoreReadingError(f"{at}: table {table} is held back twice.")
        held.append(HeldRows(table, column, prefix))
    return tuple(held)


def open_names(groups: Iterable[tuple[str, tuple[str, ...]]]) -> frozenset[str]:
    return frozenset(table for _group, tables in groups for table in tables)


def check_held_are_open(groups: Iterable[tuple[str, tuple[str, ...]]], held: Iterable[HeldRows], *, where: str) -> None:
    """A table whose rows are held back is an open one: held back from a closed table says nothing."""
    names = open_names(groups)
    for entry in held:
        if entry.table not in names:
            raise StoreReadingError(f"{where}: rows of {entry.table} are held back, but no group opens {entry.table}.")


def _named(table: str, text: str) -> bool:
    return re.search(rf"(?<![\w$]){re.escape(table)}(?![\w$])", text, re.IGNORECASE) is not None


def refusal(sql: str, store_tables: Iterable[str], reading: StoreReading, *, codes: Iterable[str]) -> str:
    """Why ``sql`` is not read by this reader - ``""`` when it is. A closed table's name is looked for in the whole text (the
    module's docstring). ``codes``: the same text as the store's engine reads it (``lib.sql_reading.statement``) - strings
    empty, comments a space, quoted names in double quotes; what stands before a held-back table's name is asked there."""
    if reading.admin:
        return ""
    text = str(sql or "")
    if _ESCAPED_NAME.search(text):
        return "a name spelled with Unicode escapes (U&\"...\") is not read below the admin level - write it plainly."
    catalog = _CATALOGS.search(text)
    if catalog:
        return (f"{catalog.group(1)} is the store's own catalog, the admin's - below the admin level the tables "
                "read are the open ones; read-store's schema view lists them.")
    for table in sorted(store_tables, key=str.lower):
        if table.lower() not in reading.open_tables and _named(table, text):
            return (f"table {table} is the admin's - below the admin level only the tables this node's configuration opens "
                    "are read.")
    # Asked of the text as its engine reads it. A pattern of our own took the comments out until 2.9, and a string that holds
    # `--` took the rest of the line with it: `SELECT '--', j.* FROM dbabrain.job_runs j` was the table itself, every row of
    # it. A comment between the dot and the name, `[job_runs]` and `job_runs` in backticks are read there too.
    for code in codes:
        if _STRING_AFTER_A_DOT.search(code):
            return "a name in single quotes is not read below the admin level - write it plainly."
        for entry in reading.held_back:
            if re.search(rf"\.\s*\"?{re.escape(entry.table)}(?![\w$])", code, re.IGNORECASE):
                return (f"{entry.table} is read by its name alone below the admin level - not qualified by a schema "
                        "(some of its rows are the admin's).")
    return ""


def view_sql(entry: HeldRows, *, source: str) -> str:
    """The SELECT a held-back table is answered through: ``source`` is the table itself, qualified by its schema."""
    return (f"SELECT * FROM {source} WHERE {entry.column} IS NULL "
            f"OR substr({entry.column}, 1, {len(entry.prefix)}) <> '{entry.prefix}'")


__all__ = ["HeldRows", "StoreReading", "StoreReadingError", "check_held_are_open", "open_names", "parse_held_back",
           "parse_open_tables", "refusal", "view_sql"]
