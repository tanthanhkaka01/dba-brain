"""Do the indexes the store's queries rely on exist on the live store, and are they valid? (G-08, 2.1)

2026-12-08 04:41-04:56Z: the first new metric in weeks (INSTANCE_CLOCK) stopped every metric for 15
minutes - ``latest_result_times`` scanned all of ``metric_results`` for each pair with no row, because the
``(target_id, metric_code, collected_at)`` index two docstrings named had never been declared. Nothing
compared what the code declares with what the store has, so a missing index - or one a stopped
``CREATE INDEX CONCURRENTLY`` left INVALID, which PostgreSQL keeps and never uses - was found only by its
cost. ``db.cli check`` now names each.

What is declared is read from the ``CREATE INDEX`` statements in this package's source - every store's
DDL lives here - so a new index is checked the moment it is written, with no list to keep in step.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

_CREATE = re.compile(r'CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:CONCURRENTLY\s+)?(?:IF\s+NOT\s+EXISTS\s+)?"?(\w+)"?\s+ON\s+"?(\w+)',
                     re.IGNORECASE)
#: The whole statement: columns (one level of parentheses inside, for an expression) and a partial WHERE.
_STATEMENT = re.compile(r"CREATE\s+(UNIQUE\s+)?INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)\s+ON\s+(\w+)\s*"
                        r"(\((?:[^()]|\([^()]*\))*\))(\s+WHERE\s+[^;\"\n]+)?", re.IGNORECASE)


#: Indexes the code once declared and no longer does - ``{index: (table, why)}`` (2.2, ORD 559). The schema's
#: ``IF NOT EXISTS`` no longer makes them, but a store made before keeps them, and each costs every write to its
#: table: ``db.cli retire-index`` drops one (CONCURRENTLY on PostgreSQL), ``check`` names one still there. Read
#: on the worker's store, 2026-12-16: none had been scanned once since the schema was made (03/12).
RETIRED: dict[str, tuple[str, str]] = {
    "ix_metric_results_importance": (
        "metric_results", "281 MB on the most written table; the one query on importance is "
        "`importance >= ? OR status IN (...)`, an OR no plan reads it for"),
    # The operator, 2026-12-16: no read uses it (every one that filters the flag bounds collected_at first), and
    # an indexed column is never a HOT update - the reports marking it rewrote all ten indexes of the table, 0
    # HOT updates of 8 million.
    "ix_metric_results_daily_report_created": (
        "metric_results", "295 MB, read once since 2026-10-22; while it stands every marking of a reported row "
        "rewrites all ten indexes of the table (0 HOT updates of 8 million)"),
    "ix_sla_results_policy_id": ("sla_results", "63 MB; sla_results is read by sla_run_id only"),
    "ix_sla_results_status": ("sla_results", "61 MB; sla_results is read by sla_run_id only"),
}


class IndexNotDeclared(LookupError):
    """``build-index`` builds only an index the code declares: anything else is a hand-made schema."""


def declared_statement(name: str, folder: Path | None = None) -> tuple[str, str]:
    """``(table, CREATE ... INDEX IF NOT EXISTS ...)`` as the code declares *name* (G-10, 2.1).

    One statement per name: the same index written in two modules is the same text (checked when this was
    written: 112 statements, 89 names, no two texts for one), and two different ones are refused rather
    than one of them picked."""
    folder = folder or Path(__file__).resolve().parent
    texts: dict[str, str] = {}
    for path in sorted(folder.glob("*.py")):
        for match in _STATEMENT.finditer(path.read_text(encoding="utf-8")):
            if match.group(2).lower() != name.lower():
                continue
            columns = re.sub(r"\s+", " ", match.group(4)).replace("( ", "(").replace(" )", ")")
            where = " ".join((match.group(5) or "").split())
            text = (f"CREATE {'UNIQUE ' if match.group(1) else ''}INDEX IF NOT EXISTS {match.group(2)} "
                    f"ON {match.group(3)} {columns}{' ' + where if where else ''}")
            texts[text] = match.group(3).lower()
    if not texts:
        raise IndexNotDeclared(f"{name} is not declared in dbabrain/db: build-index builds only an index the "
                               "code declares (db.cli check lists them)")
    if len(texts) > 1:
        raise IndexNotDeclared(f"{name} is declared {len(texts)} different ways - not built: " + " | ".join(texts))
    (text, table), = texts.items()
    return table, text


def concurrently(statement: str) -> str:
    """The statement built without holding the table's writes (PostgreSQL; outside a transaction)."""
    return re.sub(r"^CREATE (UNIQUE )?INDEX ", lambda m: f"CREATE {m.group(1) or ''}INDEX CONCURRENTLY ", statement)


def index_state(conn: Any, name: str, *, sqlite: bool) -> str:
    """``present`` | ``missing`` | ``invalid`` (a stopped CONCURRENTLY build, kept and never used)."""
    if sqlite:
        row = conn.execute("SELECT COUNT(*) AS n FROM sqlite_master WHERE type = 'index' AND name = ?",
                           (name,)).fetchone()
        return "present" if row["n"] else "missing"
    row = conn.execute("SELECT i.indisvalid AS valid FROM pg_class c JOIN pg_index i ON i.indexrelid = c.oid "
                       "JOIN pg_namespace n ON n.oid = c.relnamespace "
                       "WHERE c.relname = ? AND n.nspname = current_schema()", (name,)).fetchone()
    return "missing" if row is None else ("present" if row["valid"] else "invalid")


def declared_indexes(folder: Path | None = None) -> dict[str, str]:
    """``{index: table}`` for every ``CREATE INDEX`` with a literal name in the store's modules."""
    from dbabrain.db import metric_store

    folder = folder or Path(__file__).resolve().parent
    declared: dict[str, str] = {}
    for path in sorted(folder.glob("*.py")):
        for name, table in _CREATE.findall(path.read_text(encoding="utf-8")):
            declared.setdefault(name.lower(), table.lower())
    # Built by its own command (archive-index, 2.88.13) under a name held in a constant.
    declared.setdefault(metric_store.ARCHIVE_HISTORY_INDEX, "metric_results_archive")
    return declared


def live_indexes(conn: Any, *, sqlite: bool) -> tuple[dict[str, bool], set[str]]:
    """``({index: valid}, {table})`` of the live store's current schema."""
    if sqlite:
        rows = conn.execute("SELECT type, name FROM sqlite_master WHERE type IN ('index', 'table')").fetchall()
        return ({str(row["name"]).lower(): True for row in rows if row["type"] == "index"},
                {str(row["name"]).lower() for row in rows if row["type"] == "table"})
    indexes = {str(row["name"]).lower(): bool(row["valid"]) for row in conn.execute(
        "SELECT c.relname AS name, i.indisvalid AS valid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
        "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = current_schema()").fetchall()}
    tables = {str(row["name"]).lower() for row in conn.execute(
        "SELECT table_name AS name FROM information_schema.tables WHERE table_schema = current_schema()").fetchall()}
    return indexes, tables


def compare(declared: dict[str, str], live: dict[str, bool], tables: set[str]) -> dict[str, Any]:
    """What is there, what is missing, what is INVALID - and whose table is not made yet (a store made on
    first use: nothing to index, so not a fault)."""
    report: dict[str, Any] = {"present": 0, "missing": [], "invalid": [], "table_not_made": [], "retired": []}
    report["retired"] = [{"index": name, "table": table, "why": why}
                         for name, (table, why) in sorted(RETIRED.items()) if name in live]
    for name, table in sorted(declared.items()):
        if table not in tables:
            report["table_not_made"].append({"index": name, "table": table})
        elif name not in live:
            report["missing"].append({"index": name, "table": table})
        elif not live[name]:
            report["invalid"].append({"index": name, "table": table})
        else:
            report["present"] += 1
    return report


__all__ = ["IndexNotDeclared", "RETIRED", "compare", "concurrently", "declared_indexes", "declared_statement", "index_state",
           "live_indexes"]
