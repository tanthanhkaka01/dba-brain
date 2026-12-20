"""What this version's start would refuse in the store, read before anything is stopped (2.5.0.8).

The start never changes a stored rule itself: it raises :class:`~dbabrain.db.store_schema.StoreTableNotAsBuilt`, naming the
operator's step. On 2026-12-19 a deploy switched the container first and met two such steps after: every backup of the
estate was refused for 13 minutes. :func:`pending` answers the same questions read only, so ``deploy-code`` asks them in the
new image beside the running container.

A step is ``{"table", "found", "command", "by"}``: ``command`` is what takes it, ``by`` is ``command`` (:func:`apply` runs
it) or ``hand`` (a table this tool never rebuilds). What a start *adds* - a table, a column, a missing CHECK - is no step.
"""

from __future__ import annotations

from typing import Any

from dbabrain.db import archive_keys, backend as backend_mod, backup_catalog, envelope_generations, metric_store, store_schema

#: The modules of ``dbabrain.db`` whose start refuses a table (``StoreTableNotAsBuilt``), each asked by :func:`pending`.
#: A test holds it to the code: a refusal added elsewhere is asked here too, or a deploy meets it after the stop.
ASKED = ("archive_keys", "backup_catalog", "envelope_generations", "metric_store", "store_schema")


def pending(conn: Any, *, backend: str) -> list[dict[str, Any]]:
    """Every step this version's start would stop for, in the order to take them. Reads only."""
    if backend == backend_mod.POSTGRESQL_BACKEND:
        return [*_catalog(conn), *_statuses(conn), *_envelopes(conn, backend)]
    return [*_archives(conn), *_envelopes(conn, backend), *_sqlite_tables(conn)]


def apply(conn: Any, steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Take the steps a command takes, each in its own transaction, as that command does. Refuses before the first change
    when one of them is for a hand."""
    by_hand = [step for step in steps if step["by"] != "command"]
    if by_hand:
        raise ValueError("nothing changed - " + "; ".join(step["found"] for step in by_hand))
    for step in steps:
        if step["change"] is not None:
            backup_catalog.change_check(conn, step["change"])
            continue
        try:
            metric_store.rewrite_statuses(conn, metric_store.status_rewrites(conn))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return steps


def _catalog(conn: Any) -> list[dict[str, Any]]:
    names = [f"{table}_{column}_check" for table, column, _allowed in backup_catalog.widened_rules()]
    names += [*backup_catalog.catalog_checks(), *backup_catalog.relaxed_names()]
    steps, taken = [], set()
    for name in names:
        table = backup_catalog.table_of_rule(name)
        # A table or rule the store has not got yet is added by the start; only one that stands can differ.
        if not backup_catalog.holds_rule(conn, table, name):
            continue
        change = backup_catalog.check_change_plan(conn, name)
        if change["state"] != "differs" or change["catalog_constraint"] in taken:
            continue
        taken.add(change["catalog_constraint"])
        held = ", ".join(f"{drop['constraint']} ({drop['definition']})" for drop in change["drops"])
        steps.append({"table": table, "by": "command", "change": change,
                      "found": f"{table} holds {held}, which this version does not",
                      "command": f"db widen-catalog-check --name {name} --apply"})
    return steps


def _statuses(conn: Any) -> list[dict[str, Any]]:
    if not archive_keys.table_exists(conn, "metric_results", backend=backend_mod.POSTGRESQL_BACKEND) \
            or backup_catalog.holds_rule(conn, "metric_results", metric_store.STATUS_CHECK):
        return []
    rewrites = metric_store.status_rewrites(conn)
    if not rewrites:
        return []
    said = "; ".join(f"{item['rows']} row(s) {item['from'] if item['from'] is not None else 'with no status'} -> "
                     f"{item['to']}" for item in rewrites)
    return [{"table": "metric_results", "by": "command", "change": None, "command": "db metric-statuses --apply",
             "found": f"metric_results holds status words this version does not store: {said}"}]


def _envelopes(conn: Any, backend: str) -> list[dict[str, Any]]:
    return [{"table": table, "by": "hand", "change": None, "command": "by hand",
             "found": envelope_generations.still_holds(backend, table, constraint)}
            for table, constraint in envelope_generations.SCHEMA_ONE_UNIQUES
            if envelope_generations.holds_constraint(conn, backend, table, constraint)]


def _archives(conn: Any) -> list[dict[str, Any]]:
    return [{"table": entry["table"], "by": "hand", "change": None, "command": "db archive-keys --apply",
             "found": f"{entry['table']} has no primary key on {entry['key']} ({entry['rows']} rows) - read "
                      "`db archive-keys` first"}
            for entry in archive_keys.plan(conn, backend="sqlite") if entry["state"] not in ("keyed", "absent")]


def _sqlite_tables(conn: Any) -> list[dict[str, Any]]:
    steps = []
    for table, check in (("reports", store_schema.rebuild_reports_table_if_needed),
                         ("telegram_send_messages", store_schema.migrate_telegram_send_messages_table),
                         ("telegram_command_messages", store_schema.migrate_telegram_command_messages_table)):
        if not archive_keys.table_exists(conn, table, backend="sqlite"):
            continue
        try:
            check(conn)
        except store_schema.StoreTableNotAsBuilt as exc:
            steps.append({"table": table, "by": "hand", "change": None, "command": "by hand", "found": str(exc)})
    return steps
