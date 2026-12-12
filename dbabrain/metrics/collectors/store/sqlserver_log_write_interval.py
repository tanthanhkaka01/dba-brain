"""PERFORMANCE_LOG_WRITE_INTERVAL - how long each database's log writes took between two reads (2.1.0).

A ``store`` collector (plan audits/20261211_plan_metrics_read_from_the_store.md): it runs on the dbabrain
node, reaches no host and no database, and reads only what the catalog hands it - ``DBABRAIN_STORE_READS``,
the newest reads of ``PERFORMANCE_LOG_BY_DATABASE`` (076: per database, the log files' cumulative
``log_writes`` and ``log_write_stall_ms`` from ``sys.dm_io_virtual_file_stats``, and ``counters_since``,
the engine's ``sqlserver_start_time``; stored ungraded every 15 minutes) - and its thresholds in its
environment.

Why: every commit waits for its log flush (WRITELOG). ``PERFORMANCE_IO_LATENCY_INTERVAL`` (080) reads ten
seconds and pages at 20 ms; Microsoft treats I/O waits consistently above 10 - 15 ms as a bottleneck and
Randal wants log writes within 5 ms (audit 20261211 SQL Server, finding 6: *a 10 - 15 ms log WARNING held
over two consecutive collections would match the sources without paging on one 10-second sample*). This is
that: Δ ``log_write_stall_ms`` / Δ ``log_writes`` over the whole interval, every interval, graded only
when ``SUSTAIN_INTERVALS`` intervals in a row reach a line with at least ``LOG_MIN_WRITES`` writes each.

What makes a pair honest: ``counters_since`` the same in both reads (the engine did not restart between
them); a database whose totals went down (restored, taken offline, AUTO_CLOSE - its own counters reset
without the engine's) is refused for that database alone; a pair further apart than ``MAX_PAIR_SECONDS``
(by the stored moments - the source carries no clock of its own beyond its start) is an average, not a
reading; a newest read older than ``FRESH_READ_SECONDS`` is the previous pass's (this pass's read of 076
failed) and was graded already.

Every outcome is a row: one per database graded (``ms`` per log write over the interval), or one
``instance`` row saying why nothing was (a store that could not answer, the first read, a restart, a pair
too far apart, a stale newest read). A graded row names the stored rows it was made from -
``source_metric``, ``source_ids``, ``source_at``.

Runs by hand: ``DBABRAIN_STORE_READS='{"state": "ok", "reads": [...]}' python sqlserver_log_write_interval.py``.
"""

from __future__ import annotations

import os

from dbabrain.lib import store_reads

SOURCE = "PERFORMANCE_LOG_BY_DATABASE"
WRITES, STALL = "log_writes", "log_write_stall_ms"


def _read(entry: dict) -> dict:
    """One read: its moment, its engine start, and each database's two totals (a database without both is left out)."""
    databases: dict[str, dict] = {}
    since = ""
    for name, fields in (entry.get("items") or {}).items():
        writes, stall = store_reads.number(fields.get(WRITES)), store_reads.number(fields.get(STALL))
        since = since or str(fields.get("counters_since") or "")
        if writes is None or stall is None:
            continue
        databases[name] = {"writes": writes, "stall": stall, "id": str(fields.get("result_id"))}
    return {"at": str(entry.get("collected_at") or ""), "since": since, "databases": databases}


def _pair_refusal(newer: dict, older: dict, max_seconds: float) -> str:
    """Why two reads cannot be differenced for any database - or ``''``."""
    if newer["since"] and older["since"] and newer["since"] != older["since"]:
        return (f"the engine restarted between the reads (counters_since {older['since']} -> {newer['since']}) - "
                "not graded, the next read pairs with this one")
    start, end = store_reads.epoch(older["at"]), store_reads.epoch(newer["at"])
    if start is None or end is None:
        return "a read has no moment - not graded"
    if end - start > max_seconds:
        return f"previous read {end - start:.0f}s ago - not graded (MAX_PAIR_SECONDS {max_seconds:g})"
    return ""


def _interval(newer: dict, older: dict, name: str) -> dict | None:
    """One database's interval, or ``None`` when it is not in both reads; ``reset`` when a total went down."""
    after, before = newer["databases"].get(name), older["databases"].get(name)
    if after is None or before is None:
        return None
    writes = store_reads.counter_delta(after["writes"], before["writes"])
    stall = store_reads.counter_delta(after["stall"], before["stall"])
    if writes is None or stall is None:
        return {"reset": True}
    return {"writes": writes, "ms": (stall / writes) if writes > 0 else None, "ids": [before["id"], after["id"]],
            "at": [older["at"], newer["at"]]}


def evaluate(handover: dict, env: dict | None = None) -> list[dict]:
    """The rows for one hand-over - pure, so a test holds each outcome without a process."""
    env = os.environ if env is None else env
    warn = store_reads.setting(env, "LOG_WRITE_WARN_MS", 10)
    crit = store_reads.setting(env, "LOG_WRITE_CRIT_MS", 50)
    min_writes = store_reads.setting(env, "LOG_MIN_WRITES", 100)
    sustain = max(1, int(store_reads.setting(env, "SUSTAIN_INTERVALS", 2)))
    max_seconds = store_reads.setting(env, "MAX_PAIR_SECONDS", 2700)
    fresh = store_reads.setting(env, "FRESH_READ_SECONDS", 600)
    limits = (f"warn_ms={warn:g}, crit_ms={crit:g}, min_writes={min_writes:g}, sustain_intervals={sustain}, "
              f"interval_clock=collected_at")
    if str(handover.get("state") or "") == "store_error":
        return [store_reads.row("instance", None, "ms", "UNKNOWN", f"store could not answer: {handover.get('error') or 'no reason given'}"
                                                  f" - nothing graded, {limits}")]
    reads = [_read(entry) for entry in handover.get("reads") or []]
    reads = [read for read in reads if read["databases"]]
    if len(reads) < 2:
        return [store_reads.row("instance", None, "ms", "OK", f"first read - nothing to pair yet ({len(reads)} usable read(s) of "
                                             f"{SOURCE} handed over), {limits}")]
    age = store_reads.newest_age_seconds(handover)
    if age is not None and age > fresh:
        return [store_reads.row("instance", None, "ms", "OK", f"the newest read of {SOURCE} is {age:.0f}s old: this pass's read "
                                             f"failed or did not run - not graded again (FRESH_READ_SECONDS "
                                             f"{fresh:g}), {limits}")]
    refused = _pair_refusal(reads[0], reads[1], max_seconds)
    if refused:
        return [store_reads.row("instance", None, "ms", "OK", f"{refused}, {limits}")]
    # The honest pairs behind the newest one, up to SUSTAIN_INTERVALS of them; a refused pair ends the run.
    pairs = [(reads[0], reads[1])]
    for newer, older in zip(reads[1:], reads[2:]):
        if len(pairs) >= sustain or _pair_refusal(newer, older, max_seconds):
            break
        pairs.append((newer, older))

    def level(found: dict) -> str:
        if found["ms"] is None or found["writes"] < min_writes:
            return "OK"
        return "CRITICAL" if found["ms"] >= crit else "WARNING" if found["ms"] >= warn else "OK"

    rows: list[dict] = []
    for name in sorted(reads[0]["databases"]):
        first = _interval(reads[0], reads[1], name)
        if first is None:
            rows.append(store_reads.row(name, None, "ms", "OK", f"database={name}, first read of this database - nothing to pair "
                                               f"yet, {limits}"))
            continue
        if first.get("reset"):
            rows.append(store_reads.row(name, None, "ms", "OK", f"database={name}, its log totals went down between the reads (restored,"
                                               f" taken offline or closed) - not graded, {limits}"))
            continue
        intervals = [first]
        for newer, older in pairs[1:]:
            found = _interval(newer, older, name)
            if found is None or found.get("reset"):
                break
            intervals.append(found)
        levels = [level(found) for found in intervals]
        status = min(levels, key=store_reads.LEVEL_ORDER.__getitem__) if len(intervals) >= sustain else "OK"
        above = sum(1 for value in levels if value != "OK")
        ids = [value for found in reversed(intervals) for value in found["ids"]]
        moments = sorted({moment for found in intervals for moment in found["at"]})
        ms = first["ms"]
        figure = "no log write in the interval" if ms is None else f"{ms:.1f} ms per log write"
        enough = "yes" if first["writes"] >= min_writes else "no"
        rows.append(store_reads.row(name, None if ms is None else f"{ms:.2f}", "ms", status, (
            f"database={name}, {figure} over the interval, sustained {above} of {sustain}, "
            f"log_write_ms={'n/a' if ms is None else f'{ms:.2f}'}, writes_in_interval={first['writes']:.0f}, "
            f"enough_writes={enough}, counters_since={reads[0]['since'] or 'unknown'}, {limits}, "
            f"{store_reads.cite(SOURCE, list(dict.fromkeys(ids)), moments)}")))
    return rows or [store_reads.row("instance", None, "ms", "OK", f"no database carried log totals in the newest read, {limits}")]


if __name__ == "__main__":
    print(store_reads.answer(evaluate, os.environ))
