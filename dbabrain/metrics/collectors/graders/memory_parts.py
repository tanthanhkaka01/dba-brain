"""What each part of an instance's memory is, how much of the whole it holds, and how it grew.

``PERFORMANCE_MEMORY_PARTS`` reads who holds the memory: a SQL Server's memory clerks, an Oracle's pools and processes, a
PostgreSQL's shared memory and processes. One read says who is large, and a cache is large by design. What tells memory
that is kept from memory that is used is time: a cache fills in its first hours and then stands or gives way, while a
part that never frees takes the same again every day. One object of a SQL Server took 680 MB a day for 57 days and
nothing dbabrain showed moved, because the total was full on the first day.

A **grader** (docs/04): the SQL's rows come in ``DBABRAIN_READING`` and this metric's own earlier reads in
``DBABRAIN_STORE_READS``, as its ``store_reads`` declare. It adds to the message of each part, and grades nothing:

* ``rank`` - its place, the largest first - and ``share_pct`` of the sum of the parts;
* ``holds`` - what the part is, in words, where this file knows it. One it does not know says nothing;
* ``a_day_mb`` - what it holds over the days the instance is up. All of it was taken since the restart, so this is how
  fast it was taken on the average. Not said in the first ``MIN_UP_SECONDS``, when a day is not over, nor of what is
  taken whole and not by use: the cache of data pages, what is free, the memory an engine takes at its start;
* ``last_day_mb`` - what it holds more than ``RECENT_SECONDS`` ago, from the read nearest to that moment and not farther
  from it than ``RECENT_TOLERANCE_SECONDS``, of the same start of the instance. ``new``: that read did not list it.

A part where the two last figures are about the same, week after week, grew all the time and gave nothing back.

The three settings are the metric's (``collector_env``). One not stated is refused by its name.
"""

from __future__ import annotations

import os
import sys
from typing import Any

from dbabrain.lib import store_reads
from dbabrain.lib.interval_rates import message_fields

RECENT_ENV, TOLERANCE_ENV, MIN_UP_ENV = "RECENT_SECONDS", "RECENT_TOLERANCE_SECONDS", "MIN_UP_SECONDS"
PART_UNIT = "MB"
_DAY = 86400.0

#: What a part is, by its item. SQL Server's words are of Microsoft's page of sys.dm_os_memory_clerks.
HOLDS = {
    "data pages": "tables and indexes read from disk (the buffer pool)",
    "free": "held by the engine and used by nothing now",
    "the rest": "the small parts together",
    "outside the memory clerks": "thread stacks; DLLs; drivers of linked servers",
    "CACHESTORE_COLUMNSTOREOBJECTPOOL": "columnstore segments",
    "CACHESTORE_OBJCP": "plans of procedures; functions and triggers",
    "CACHESTORE_PHDR": "parsed views; constraints and defaults",
    "CACHESTORE_SQLCP": "plans of ad hoc and prepared statements",
    "CACHESTORE_SYSTEMROWSET": "rows of the system tables",
    "CACHESTORE_TEMPTABLES": "temporary tables kept for the next call",
    "MEMORYCLERK_FULLTEXT": "full-text search",
    "MEMORYCLERK_HADR": "availability groups",
    "MEMORYCLERK_QUERYDISKSTORE": "Query Store",
    "MEMORYCLERK_QUERYDISKSTORE_HASHMAP": "Query Store",
    "MEMORYCLERK_SOSNODE": "the engine's own operating layer (SQLOS)",
    "MEMORYCLERK_SQLBUFFERPOOL": "bookkeeping of the buffer pool; without its data pages",
    "MEMORYCLERK_SQLCLR": ".NET code run in the server",
    "MEMORYCLERK_SQLCONNECTIONPOOL": "what clients keep open on their connections; prepared statements among it",
    "MEMORYCLERK_SQLGENERAL": "several users inside the engine",
    "MEMORYCLERK_SQLLOGPOOL": "log records kept for readers of the log",
    "MEMORYCLERK_SQLOPTIMIZER": "compiling statements; the index statistics manager",
    "MEMORYCLERK_SQLQERESERVATIONS": "memory granted to running queries for sorts and hashes",
    "MEMORYCLERK_SQLQUERYEXEC": "running queries",
    "MEMORYCLERK_SQLSTORENG": "the storage engine",
    "MEMORYCLERK_SQLTRACE": "server-side traces",
    "MEMORYCLERK_SQLUTILITIES": "backup; restore; DBCC; parallel queries",
    "MEMORYCLERK_XE": "Extended Events",
    "MEMORYCLERK_XE_BUFFER": "Extended Events",
    "MEMORYCLERK_XTP": "In-Memory OLTP tables",
    "OBJECTSTORE_LOCK_MANAGER": "locks",
    "OBJECTSTORE_SNI_PACKET": "network packets",
    "USERSTORE_DBMETADATA": "metadata of the databases",
    "USERSTORE_SCHEMAMGR": "definitions of tables and columns",
    "USERSTORE_TOKENPERM": "security tokens and checked permissions",
    "SGA: buffer_cache": "blocks of tables and indexes",
    "SGA: db_block_buffers": "blocks of tables and indexes",
    "SGA: fixed_sga": "the instance's fixed area",
    "SGA: log_buffer": "redo waiting to be written",
    "SGA: shared_io_pool": "large objects read past the buffer cache",
    "shared pool: SQLA": "statements and their plans",
    "shared pool: sql area": "statements and their plans",
    "shared pool: library cache": "parsed objects and cursors",
    "shared pool: dictionary cache": "definitions of objects and rights",
    "shared pool: row cache": "definitions of objects and rights",
    "PGA: SQL": "sorts; hash joins; open cursors",
    "PGA: PL/SQL": "variables and collections of the sessions' code",
    "PGA: Other": "the processes' own work",
    "PGA: Freeable": "free inside the processes; not yet given back to the host",
    "PGA: sessions": "all sessions' own memory",
    "shared: anonymous": "shared memory its owner gave no name",
    "shared: Buffer Blocks": "pages of tables and indexes (shared_buffers)",
    "shared: shared_buffers": "pages of tables and indexes",
    "processes: client backend": "sessions: sorts; cached plans and definitions",
    "processes: autovacuum worker": "vacuum (maintenance_work_mem)",
    "processes: parallel worker": "helpers of parallel queries",
}

#: What is as large as the setting lets it be, or taken at the start: its size over the days says nothing.
TAKEN_WHOLE = frozenset({"data pages", "MEMORYCLERK_SQLBUFFERPOOL"})
AT_THE_START = ("SGA: ", "shared: ")


def _holds(item: str) -> str | None:
    """What a part is, or ``None``: a pool's own free memory and rest are said by their last words."""
    if item in HOLDS:
        return HOLDS[item]
    ending = item.rpartition(": ")[2]
    return HOLDS["free"] if ending in ("free memory", "free") else HOLDS["the rest"] if ending == "the rest" else None


def _by_use(item: str) -> bool:
    """Whether a part grows as it is used - not the cache of data, what is free, or what an engine takes at its start."""
    return not (item in TAKEN_WHOLE or item.startswith(AT_THE_START) or HOLDS["free"] == _holds(item))


def _settings(environ: dict[str, str]) -> tuple[float, float, float]:
    values = []
    for name in (RECENT_ENV, TOLERANCE_ENV, MIN_UP_ENV):
        value = store_reads.number(environ.get(name))
        if value is None or value <= 0:
            raise ValueError(f"{name} is not stated in the metric's collector_env as a number of seconds")
        values.append(value)
    return values[0], values[1], values[2]


def _a_day_ago(handover: dict[str, Any], started: str, *, recent: float, tolerance: float) -> dict[str, Any] | None:
    """The read nearest to ``recent`` seconds ago, of the same start of the instance; ``None`` where there is none."""
    now = store_reads.epoch(handover.get("as_of"))
    found: tuple[float, dict[str, Any]] | None = None
    for read in handover.get("reads") or []:
        at, items = store_reads.epoch(read.get("collected_at")), read.get("items") or {}
        if now is None or at is None or not any((row or {}).get("started") == started for row in items.values()):
            continue
        off = abs(now - at - recent)
        if off <= tolerance and (found is None or off < found[0]):
            found = (off, read)
    return found[1] if found else None


def grade(reading: dict[str, Any], handover: dict[str, Any], environ: dict[str, str]) -> list[dict[str, Any]]:
    recent, tolerance, min_up = _settings(environ)
    rows = [dict(row) for row in reading.get("rows") or [] if isinstance(row, dict)]
    sizes = [(row, store_reads.number(row.get("metric_value"))) for row in rows if row.get("metric_unit") == PART_UNIT]
    parts = sorted(((row, mb) for row, mb in sizes if mb is not None), key=lambda one: (-one[1], str(one[0].get("metric_item"))))
    total = sum(mb for _row, mb in parts)
    said = message_fields(parts[0][0].get("message")) if parts else {}
    started, up = str(said.get("started") or ""), store_reads.number(said.get("up_seconds"))
    before = _a_day_ago(handover, started, recent=recent, tolerance=tolerance) if started else None
    earlier = (before or {}).get("items") or {}
    for place, (row, mb) in enumerate(parts, start=1):
        item = str(row.get("metric_item") or "")
        then = store_reads.number((earlier.get(item) or {}).get("metric_value"))
        row["message"] = store_reads.set_pairs(str(row.get("message") or ""), {
            "rank": place,
            "share_pct": f"{mb * 100 / total:.1f}" if total else None,
            "holds": _holds(item),
            "a_day_mb": f"{mb / (up / _DAY):.1f}" if up is not None and up >= min_up and _by_use(item) else None,
            "last_day_mb": None if before is None else "new" if then is None else f"{mb - then:.1f}"})
        if before is not None and then is not None:
            row["message"] += ", " + store_reads.cite(str(handover.get("metric_code") or ""), [earlier[item].get("result_id")],
                                                      [str(before.get("collected_at") or "")])
    unread = "" if handover.get("state") in ("ok", "none") else str(handover.get("error") or "no reason given")
    for row in rows:
        if row.get("metric_unit") == store_reads.SUMMARY_UNIT:
            row["message"] = store_reads.set_pairs(str(row.get("message") or ""), {
                "parts_mb": f"{total:.0f}", "last_day_since": before.get("collected_at") if before else None,
                "store_state": f"store_error: {unread}".replace(",", ";")[:300] if unread else None})
    return rows


def main() -> int:
    try:
        said, code = store_reads.graded(grade, os.environ)
    except ValueError as exc:
        said, code = str(exc), 2
    print(said, file=sys.stderr if code else sys.stdout)
    return code


if __name__ == "__main__":
    sys.exit(main())
