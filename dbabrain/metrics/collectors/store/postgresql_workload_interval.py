"""POSTGRES_WORKLOAD_INTERVAL - what the cluster's counters say about the interval between two reads (2.1.0).

A ``store`` collector (plan audits/20261211_plan_metrics_read_from_the_store.md): it runs on the dbabrain
node, reaches no host and no database, and reads only what the catalog hands it - ``DBABRAIN_STORE_READS``,
the newest reads of ``PERFORMANCE_WORKLOAD_COUNTERS`` on PostgreSQL (075: ``pg_stat_database`` summed over
the cluster, one item per total, with ``counters_since`` - the later of the postmaster's start and the newest
``stats_reset``; stored ungraded every 15 minutes) - and its thresholds in its environment.

The audit of 2026-12-11 (PostgreSQL gap 7, 11 and finding D10): 075 records these totals and nothing grades
them, because a total read once is an average over the whole uptime. Between two reads they are the
interval's (pgwatch's lines, S9 of the audit):

* ``cache_hit`` - 100 - Δ``page_reads`` / Δ``page_lookups`` %, WARNING below ``CACHE_HIT_WARN_PCT`` (98) once the
  interval asked for ``CACHE_MIN_LOOKUPS`` blocks, sustained. ``blks_hit`` is PostgreSQL's shared buffers only:
  a block read from the OS page cache counts as a read (the message says so);
* ``rollback_share`` - Δ``transactions_rolled_back`` / Δ``transactions`` %, WARNING at ``ROLLBACK_WARN_PCT`` (10)
  from ``ROLLBACK_MIN_TRANSACTIONS``, sustained - an application failing shows as rollbacks;
* ``deadlocks`` and ``sessions_fatal`` (14+) - counts in the newest interval, WARNING from
  ``DEADLOCKS_WARN_COUNT`` / ``SESSIONS_FATAL_WARN_COUNT`` (1): an event, not a level, so not sustained;
* ``temp_files`` (with the bytes), ``sessions_killed``, ``sessions_abandoned`` (14+) - counts in the newest
  interval, LOGGING: no source states a line for them.

What makes a pair honest: ``counters_since`` the same in both reads (a restart or a ``pg_stat_reset``
between them is a reset), no total that went down, the reads no further apart than ``MAX_PAIR_SECONDS`` by
their stored moments, and the newest read this pass's (``FRESH_READ_SECONDS``). Sustained: a rate is graded
at the lowest level of the newest ``SUSTAIN_INTERVALS`` intervals; fewer intervals grade nothing above OK.

Every outcome is a row; one ``workload`` row says why nothing was graded when nothing could be. A graded
row names the stored rows it was made from - ``source_metric``, ``source_ids``, ``source_at``. A total the
server's version does not have (the session outcomes before 14) gives no row.

Runs by hand: ``DBABRAIN_STORE_READS='{"state": "ok", "reads": [...]}' python postgresql_workload_interval.py``.
"""

from __future__ import annotations

import os

from dbabrain.lib import store_reads

SOURCE = "PERFORMANCE_WORKLOAD_COUNTERS"
#: The counts told for the newest interval, each with the setting of its WARNING line, or ``None``: LOGGING.
COUNTS = (("deadlocks", "DEADLOCKS_WARN_COUNT"), ("sessions_fatal", "SESSIONS_FATAL_WARN_COUNT"),
          ("temp_files", None), ("sessions_killed", None), ("sessions_abandoned", None))


def _read(entry: dict) -> dict:
    totals: dict[str, float] = {}
    ids: dict[str, str] = {}
    since = ""
    for item, fields in (entry.get("items") or {}).items():
        value = store_reads.number(fields.get("metric_value"))
        since = since or str(fields.get("counters_since") or "")
        if value is not None:
            totals[item], ids[item] = value, str(fields.get("result_id"))
    return {"at": str(entry.get("collected_at") or ""), "since": since, "totals": totals, "ids": ids}


def _interval(newer: dict, older: dict, max_seconds: float) -> dict:
    """The pair differenced, every total both reads carry - or why it cannot honestly be."""
    if newer["since"] and older["since"] and newer["since"] != older["since"]:
        return {"refused": f"counters reset at {newer['since']} (a restart or pg_stat_reset between the reads) - "
                           "not graded, the next read pairs with this one"}
    start, end = store_reads.epoch(older["at"]), store_reads.epoch(newer["at"])
    if start is None or end is None:
        return {"refused": "a read has no moment - not graded"}
    if end - start > max_seconds:
        return {"refused": f"previous read {end - start:.0f}s ago - not graded (MAX_PAIR_SECONDS {max_seconds:g})"}
    moved: dict[str, float] = {}
    for item in set(newer["totals"]) & set(older["totals"]):
        delta = store_reads.counter_delta(newer["totals"][item], older["totals"][item])
        if delta is None:
            return {"refused": f"{item} went down between the reads (a reset) - not graded, the next read pairs "
                               "with this one"}
        moved[item] = delta
    return {"moved": moved, "seconds": end - start, "pair": (older, newer)}


def _share(moved: dict, part: str, whole: str) -> tuple[float, float] | None:
    """``(part / whole %, whole)`` over an interval, ``None`` when either total is not in both reads."""
    if part not in moved or whole not in moved:
        return None
    return (moved[part] * 100.0 / moved[whole] if moved[whole] > 0 else 0.0), moved[whole]


def _cited(intervals: list[dict], items: tuple[str, ...]) -> str:
    ids: list[str] = []
    moments: set[str] = set()
    for found in reversed(intervals):
        for read in found["pair"]:
            moments.add(read["at"])
            ids += [read["ids"][item] for item in items if item in read["ids"]]
    return store_reads.cite(SOURCE, list(dict.fromkeys(ids)), sorted(moments))


def evaluate(handover: dict, env: dict | None = None) -> list[dict]:
    """The rows for one hand-over - pure, so a test holds each outcome without a process."""
    env = os.environ if env is None else env
    hit_warn = store_reads.setting(env, "CACHE_HIT_WARN_PCT", 98)
    min_lookups = store_reads.setting(env, "CACHE_MIN_LOOKUPS", 10000)
    rollback_warn = store_reads.setting(env, "ROLLBACK_WARN_PCT", 10)
    min_transactions = store_reads.setting(env, "ROLLBACK_MIN_TRANSACTIONS", 100)
    lines = {"DEADLOCKS_WARN_COUNT": store_reads.setting(env, "DEADLOCKS_WARN_COUNT", 1),
             "SESSIONS_FATAL_WARN_COUNT": store_reads.setting(env, "SESSIONS_FATAL_WARN_COUNT", 1)}
    sustain = max(1, int(store_reads.setting(env, "SUSTAIN_INTERVALS", 2)))
    max_seconds = store_reads.setting(env, "MAX_PAIR_SECONDS", 2700)
    fresh = store_reads.setting(env, "FRESH_READ_SECONDS", 600)
    limits = f"sustain_intervals={sustain}, interval_clock=collected_at"
    if str(handover.get("state") or "") == "store_error":
        return [store_reads.row("workload", None, "text", "UNKNOWN", f"store could not answer: "
                     f"{handover.get('error') or 'no reason given'} - nothing graded, {limits}")]
    reads = [read for read in (_read(entry) for entry in handover.get("reads") or []) if read["totals"]]
    if len(reads) < 2:
        return [store_reads.row("workload", None, "text", "OK", f"first read - nothing to pair yet ({len(reads)} usable read(s) "
                                                     f"of {SOURCE} handed over), {limits}")]
    age = store_reads.newest_age_seconds(handover)
    if age is not None and age > fresh:
        return [store_reads.row("workload", None, "text", "OK", f"the newest read of {SOURCE} is {age:.0f}s old: this pass's "
                                                     f"read failed or did not run - not graded again "
                                                     f"(FRESH_READ_SECONDS {fresh:g}), {limits}")]
    first = _interval(reads[0], reads[1], max_seconds)
    if "refused" in first:
        return [store_reads.row("workload", None, "text", "OK", f"{first['refused']}, {limits}")]
    intervals = [first]
    for newer, older in zip(reads[1:], reads[2:]):
        if len(intervals) >= sustain:
            break
        found = _interval(newer, older, max_seconds)
        if "refused" in found:
            break
        intervals.append(found)
    seconds = f"interval_seconds={first['seconds']:.0f}, counters_since={reads[0]['since'] or 'unknown'}"
    rows: list[dict] = []

    def rate(item: str, part: str, whole: str, below: bool, line: float, floor: float, words: str) -> None:
        shares = [_share(found["moved"], part, whole) for found in intervals]
        if shares[0] is None:
            return
        value, base = shares[0]
        shown = (100.0 - value) if below else value
        levels = []
        for found in shares:
            if found is None:
                break
            figure = (100.0 - found[0]) if below else found[0]
            reached = found[1] >= floor and (figure < line if below else figure >= line)
            levels.append("WARNING" if reached else "OK")
        status = min(levels, key=store_reads.LEVEL_ORDER.__getitem__) if len(levels) >= sustain else "OK"
        above = sum(1 for level in levels if level != "OK")
        rows.append(store_reads.row(item, f"{shown:.2f}", "%", status, (
            f"{words} {shown:.2f}% over the interval, sustained {above} of {sustain}, {item}_pct={shown:.2f}, "
            f"{whole}_in_interval={base:.0f}, warn_pct={line:g}, min_{whole}={floor:g}, {seconds}, {limits}, "
            f"{_cited(intervals[:len(levels)], (part, whole))}")))

    rate("cache_hit", "page_reads", "page_lookups", True, hit_warn, min_lookups,
         "shared-buffer hits (a block the OS page cache served counts as a read)")
    rate("rollback_share", "transactions_rolled_back", "transactions", False, rollback_warn, min_transactions,
         "transactions rolled back")
    moved = first["moved"]
    for item, setting in COUNTS:
        if item not in moved:
            continue
        count = moved[item]
        line = lines.get(setting) if setting else None
        status = "WARNING" if line is not None and count >= line else ("OK" if line is not None else "LOGGING")
        extra = f", temp_bytes_in_interval={moved['temp_bytes']:.0f}" if item == "temp_files" and "temp_bytes" in moved \
            else ""
        said = f"warn_count={line:g}" if line is not None else "not graded (no published line)"
        cited_items = (item, "temp_bytes") if extra else (item,)
        rows.append(store_reads.row(item, f"{count:.0f}", "count", status, (
            f"{count:.0f} {item.replace('_', ' ')} in the interval{extra}, {said}, {seconds}, "
            f"{_cited([first], cited_items)}")))
    return rows or [store_reads.row("workload", None, "text", "OK", f"no total both reads carry - nothing graded, {limits}")]


if __name__ == "__main__":
    print(store_reads.answer(evaluate, os.environ))
