"""POSTGRES_IO_READ_LATENCY_INTERVAL - pg_stat_io's read time per operation between two collections (2.1.0).

A ``store`` collector (plan audits/20261211_plan_metrics_read_from_the_store.md): it runs on the dbabrain
node, reaches no host and no database, and reads only what the catalog hands it - ``DBABRAIN_STORE_READS``,
the newest reads of ``PERFORMANCE_IO_LATENCY`` on PostgreSQL 16+ (087: one row per ``<backend_type> /
<object> / <context>`` of ``pg_stat_io`` with its cumulative ``reads``, ``io_stall_read_ms`` (``read_time``),
``writes``, ``io_stall_write_ms`` (``write_time``) and ``counters_since``, the later of the postmaster's
start and ``stats_reset``; stored every 15 minutes, graded by nobody since 2.1.0) - and its thresholds in its
environment.

Why: 087 divided those totals once - an average since the counters started, which after weeks cannot move:
a disk that went slow today stays OK behind every good hour, and one bad night keeps a row red until the next
reset (audit 20261211 PostgreSQL, gap 9 / row 26). The difference of two reads is the interval's own:
Δ ``read_time`` / Δ ``reads``.

What is graded: **reads**, per row - a backend that misses shared buffers waits for each. The audit found no
published PostgreSQL number for it (row 26: *no fixed number; latency over reads*), so the lines are the ones
dbabrain grades the same disks on elsewhere - ``OS_DISK_LATENCY_INTERVAL``, ``ORACLE_FILE_READ_LATENCY_INTERVAL``
and SQL Server's data-file reads: WARNING at ``IO_READ_WARN_MS`` 20, CRITICAL at ``IO_READ_CRIT_MS`` 50. A read
``pg_stat_io`` counts may be served by the kernel's page cache (the audit's S3), so the figure reads lower than
the disk under it: a line crossed is the disk, never the cache. **Writes are reported, not graded**:
``write_time`` is the ``write()`` into the kernel's cache, mostly by the checkpointer and the background writer,
which nobody waits for - ``PERFORMANCE_IO_LATENCY_INTERVAL``'s reasoning for data writes holds here too.

Times are kept only while ``track_io_timing`` is on: 087 then writes no latency rows, only an ``io_timing``
row saying so - and this file says the same, never 0 ms.

What makes a pair honest: ``counters_since`` the same in both reads (a restart or ``pg_stat_reset_shared('io')``
zeroes them); no total gone down; the previous read at most ``MAX_PAIR_SECONDS`` before, by the stored moments;
the newest read this pass's (``FRESH_READ_SECONDS``). A row is graded once its interval held ``IO_MIN_READS``
reads, and above OK only when ``SUSTAIN_INTERVALS`` intervals in a row reached the line.

Every outcome is a row: one per ``pg_stat_io`` row paired (ms per read), or one ``io`` row saying why nothing
was graded (store error UNKNOWN; first read; timing off; a reset; previous read too old; newest read stale). A
graded row names the stored rows it was made from (``source_metric``, ``source_ids``, ``source_at``).

Runs by hand: ``DBABRAIN_STORE_READS='{"state": "ok", "reads": [...]}' python postgresql_io_read_latency_interval.py``.
"""

from __future__ import annotations

import os

from dbabrain.lib import store_reads

PG_STAT_IO = "PERFORMANCE_IO_LATENCY"
SUMMARY_ITEM = "io"
#: 087's one row when ``track_io_timing`` is off: no time was measured, so no latency row was written.
TIMING_ITEM = "io_timing"


def _read(entry: dict) -> dict:
    """One read: its moment, the counters' start, each row's totals, and whether it said timing is off."""
    rows: dict[str, dict] = {}
    since = ""
    for item, fields in (entry.get("items") or {}).items():
        fields = fields or {}
        since = since or str(fields.get("counters_since") or "")
        values = {name: store_reads.number(fields.get(name)) for name in store_reads.FILE_IO_TOTALS}
        if None in values.values():
            continue
        rows[item] = {**values, "id": fields.get("result_id")}
    return {"at": str(entry.get("collected_at") or ""), "since": since, "rows": rows,
            "untimed": TIMING_ITEM in (entry.get("items") or {})}


def _pair_refusal(newer: dict, older: dict, max_seconds: float) -> str:
    """Why two reads cannot be differenced for any row - or ``''``."""
    if newer["since"] and older["since"] and newer["since"] != older["since"]:
        return (f"the counters restarted between the reads (counters_since {older['since']} -> {newer['since']}: "
                "a restart or pg_stat_reset_shared) - not graded")
    start, end = store_reads.epoch(older["at"]), store_reads.epoch(newer["at"])
    if start is None or end is None:
        return "a read has no moment - not graded"
    if end - start > max_seconds:
        return f"previous read {end - start:.0f}s before - not graded (MAX_PAIR_SECONDS {max_seconds:g})"
    return ""


def _interval(newer: dict, older: dict, item: str) -> dict | None:
    """One row's interval, ``None`` when it is not in both reads, ``{"reset": True}`` when a total went down."""
    after, before = newer["rows"].get(item), older["rows"].get(item)
    if after is None or before is None:
        return None
    moved = {name: store_reads.counter_delta(after[name], before[name]) for name in store_reads.FILE_IO_TOTALS}
    if None in moved.values():
        return {"reset": True}
    reads, writes = moved["reads"], moved["writes"]
    start, end = store_reads.epoch(older["at"]), store_reads.epoch(newer["at"])
    return {"reads": reads, "writes": writes, "seconds": (end or 0) - (start or 0),
            "read_ms": moved["io_stall_read_ms"] / reads if reads else None,
            "write_ms": moved["io_stall_write_ms"] / writes if writes else None,
            "ids": [before["id"], after["id"]], "at": [older["at"], newer["at"]]}


def evaluate(handover: dict, env: dict | None = None) -> list[dict]:
    """The rows for one hand-over - pure, so a test holds each outcome without a process."""
    env = os.environ if env is None else env
    warn = store_reads.setting(env, "IO_READ_WARN_MS", 20)
    crit = store_reads.setting(env, "IO_READ_CRIT_MS", 50)
    min_reads = store_reads.setting(env, "IO_MIN_READS", 100)
    sustain = max(1, int(store_reads.setting(env, "SUSTAIN_INTERVALS", 2)))
    max_seconds = store_reads.setting(env, "MAX_PAIR_SECONDS", 2700)
    fresh = store_reads.setting(env, "FRESH_READ_SECONDS", 600)
    limits = (f"warn_read_ms={warn:g}, crit_read_ms={crit:g}, min_reads={min_reads:g}, "
              f"sustain_intervals={sustain}, interval_clock=collected_at")

    def nothing(status: str, why: str) -> list[dict]:
        return [store_reads.row(SUMMARY_ITEM, None, store_reads.MS_PER_READ_UNIT, status, f"{why}, {limits}")]

    if str(handover.get("state") or "") == "store_error":
        return nothing("UNKNOWN", f"store could not answer: {handover.get('error') or 'no reason given'} - "
                                  "nothing graded")
    reads = [_read(entry) for entry in handover.get("reads") or []]
    if reads and reads[0]["untimed"] and not reads[0]["rows"]:
        return nothing("OK", f"{PG_STAT_IO} says track_io_timing is off: PostgreSQL measured no I/O time, so no "
                             "latency is graded (never 0 ms) - turn track_io_timing on to read it")
    reads = [read for read in reads if read["rows"]]
    if len(reads) < 2:
        return nothing("OK", f"first read - nothing to pair yet ({len(reads)} usable read(s) of {PG_STAT_IO} handed over)")
    age = store_reads.newest_age_seconds(handover)
    if age is not None and age > fresh:
        return nothing("OK", f"the newest read of {PG_STAT_IO} is {age:.0f}s old: this pass's read failed or did not "
                             f"run - not graded again (FRESH_READ_SECONDS {fresh:g})")
    refused = _pair_refusal(reads[0], reads[1], max_seconds)
    if refused:
        return nothing("OK", f"{refused}, the next read pairs with this one")
    pairs = [(reads[0], reads[1])]
    for newer, older in zip(reads[1:], reads[2:]):
        if len(pairs) >= sustain or _pair_refusal(newer, older, max_seconds):
            break
        pairs.append((newer, older))

    def level(found: dict) -> str:
        if found["read_ms"] is None or found["reads"] < min_reads:
            return "OK"
        return "CRITICAL" if found["read_ms"] >= crit else "WARNING" if found["read_ms"] >= warn else "OK"

    rows: list[dict] = []
    for item in sorted(reads[0]["rows"]):
        first = _interval(reads[0], reads[1], item)
        if first is None:
            # A backend type / object / context with no I/O before is absent from 087's earlier read: its
            # whole total is this interval's, but 087 left it out, so nothing honest pairs with it yet.
            rows.append(store_reads.row(item, None, store_reads.MS_PER_READ_UNIT, "OK", f"io={item}, first read of this row - nothing to "
                                                                f"pair yet, {limits}"))
            continue
        if first.get("reset"):
            rows.append(store_reads.row(item, None, store_reads.MS_PER_READ_UNIT, "OK", f"io={item}, a total went down between the reads "
                                                                f"(a reset) - not graded, {limits}"))
            continue
        intervals = [first]
        for newer, older in pairs[1:]:
            found = _interval(newer, older, item)
            if found is None or found.get("reset"):
                break
            intervals.append(found)
        levels = [level(found) for found in intervals]
        status = min(levels, key=store_reads.LEVEL_ORDER.__getitem__) if len(intervals) >= sustain else "OK"
        above = sum(1 for value in levels if value != "OK")
        ids = [value for found in reversed(intervals) for value in found["ids"]]
        moments = sorted({moment for found in intervals for moment in found["at"]})
        read_ms = "n/a" if first["read_ms"] is None else f"{first['read_ms']:.2f}"
        write_ms = "n/a" if first["write_ms"] is None else f"{first['write_ms']:.2f}"
        graded = "" if first["reads"] >= min_reads else f", not graded: under {min_reads:g} reads in the interval"
        rows.append(store_reads.row(item, None if first["read_ms"] is None else read_ms, store_reads.MS_PER_READ_UNIT, status, (
            f"io={item}, read_ms={read_ms}, reads_in_interval={first['reads']:.0f}, write_ms={write_ms}, "
            f"writes_in_interval={first['writes']:.0f} (reported, not graded), "
            f"interval_seconds={first['seconds']:.0f}, sustained {above} of {sustain}{graded}, "
            f"counters_since={reads[0]['since'] or 'unknown'}, {limits}, "
            f"{store_reads.cite(PG_STAT_IO, list(dict.fromkeys(ids)), moments)}")))
    return rows


if __name__ == "__main__":
    print(store_reads.answer(evaluate, os.environ))
