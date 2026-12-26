"""Move aged rows of a store table into its history table: every row kept whole, never dropped.

``metric_results``, ``sla_results``, ``target_health`` and ``sql_runs`` each grow for ever and each is read, day to day, for its
newest part. How old a row is before it moves is the node's own, in seconds, in ``data/store_config.json``; which rows may move is
each store's to say. What is the same for all of them stands here: the copy and the removal are one transaction of the
caller's, so a row is in exactly one of the two tables for whoever reads meanwhile.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Sequence

from dbabrain.db.store_base import utc_now_text
from dbabrain.lib.config import ARCHIVED_TABLES


def cutoff_before(seconds: int) -> str:
    """The moment ``seconds`` ago, in the store's text. Worked out here and bound: SQLite's ``strftime`` with an offset does
    not exist on PostgreSQL."""
    return (datetime.now(timezone.utc) - timedelta(seconds=int(seconds))).strftime("%Y-%m-%dT%H:%M:%SZ")


def move_rows(conn: Any, *, table: str, key: str, columns: str, ids: Sequence[int]) -> int:
    """The rows ``ids`` of ``table`` put into its history, with the moment, and taken out. Returns how many were asked for.

    Only a table of ``ARCHIVED_TABLES``, into the one it names: this takes rows away by a name it is given, and there are
    tables no row may leave - a signing key among them."""
    if table not in ARCHIVED_TABLES:
        raise ValueError(f"{table!r} has no history table: only {', '.join(ARCHIVED_TABLES)} are moved.")
    history = ARCHIVED_TABLES[table]
    if not ids:
        return 0
    marks = ", ".join("?" for _ in ids)
    # A row another pass moved first is skipped, not refused by the key.
    conn.execute(f"INSERT INTO {history} ({columns}, archived_at) SELECT {columns}, ? FROM {table} WHERE {key} IN ({marks}) "
                 "ON CONFLICT DO NOTHING", (utc_now_text(), *ids))
    conn.execute(f"DELETE FROM {table} WHERE {key} IN ({marks})", tuple(ids))
    return len(ids)


def move_in_batches(connect: Callable[[], Any], find: Callable[[Any, int], Sequence[int]], *, batch_size: int,
                    max_batches: int | None, table: str, key: str, columns: str) -> int:
    """``find(conn, limit)`` answers the next rows to move; each batch is a transaction of its own, so a pass that breaks off
    leaves its batch where it was and the next one goes on. ``max_batches`` bounds what one pass costs its caller."""
    moved = batches = 0
    while max_batches is None or batches < int(max_batches):
        batches += 1
        with connect() as conn:
            done = move_rows(conn, table=table, key=key, columns=columns, ids=find(conn, int(batch_size)))
        moved += done
        if done < int(batch_size):
            break
    return moved
