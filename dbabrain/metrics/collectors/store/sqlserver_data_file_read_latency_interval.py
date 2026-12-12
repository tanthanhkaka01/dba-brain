"""SQLSERVER_DATA_FILE_READ_LATENCY_INTERVAL - each data file's read time between two collections (2.1.0).

A ``store`` collector (plan audits/20261211_plan_metrics_read_from_the_store.md): it runs on the dbabrain
node, reaches no host and no database, and reads only what the catalog hands it - ``DBABRAIN_STORE_READS``,
the newest reads of ``PERFORMANCE_IO_LATENCY`` (019: per file, ``sys.dm_io_virtual_file_stats``' cumulative
``reads``, ``io_stall_read_ms``, ``writes``, ``io_stall_write_ms``, its ``file_type`` and ``counters_since``,
the engine's ``sqlserver_start_time``; stored every 15 minutes, graded by nobody since 2.1.0) - and its
thresholds in its environment.

Why: 019 divided those totals once - an average **since the engine started**. On a production instance a
data file read 72.95 ms on that average eight days after a restart, while the same counters differenced read
2.3 ms over the last hour (lib/report_windows.py); on another the average sat at 12.84 ms while single
15-minute intervals reached 269 and 1736 ms. A figure months deep can neither clear nor catch today. The
difference of two reads is the interval's own: Δ ``io_stall_read_ms`` / Δ ``reads``.

What is graded, and why only that:

- **Data files' reads** (``file_type=ROWS``): a query that misses the buffer pool waits for each one
  (PAGEIOLATCH). Microsoft treats I/O waits consistently above 10 - 15 ms as a bottleneck, Paul Randal calls
  20 - 100 ms "bad", Redgate's disk read alert is 50 ms (audit 20261211 SQL Server, [S8] [S1] [S3]): WARNING
  at ``IO_READ_WARN_MS`` 20, CRITICAL at ``IO_READ_CRIT_MS`` 50 - the lines ``OS_DISK_LATENCY_INTERVAL`` and
  ``ORACLE_FILE_READ_LATENCY_INTERVAL`` grade the same disks on.
- **Data files' writes are reported, not graded** - ``PERFORMANCE_IO_LATENCY_INTERVAL`` (080)'s reasoning:
  the checkpoint and the lazy writer issue them in bursts of thousands of pages, nobody waits for them, and
  the stall of a write at the back of that queue measures how deep the queue was.
- **Log files are left out**: ``PERFORMANCE_LOG_WRITE_INTERVAL`` (348) grades their writes over the same
  interval from ``PERFORMANCE_LOG_BY_DATABASE``, and a log's reads are backups and replication readers, not a
  user. Grading them here would tell one slow log twice. FILESTREAM and full-text files are not read through
  the buffer pool, so they are left out too; the summary row counts what was.

What makes a pair honest: ``counters_since`` the same in both reads (an engine restart zeroes every file); a
file whose totals went down (its database restored, taken offline, AUTO_CLOSE) refused alone; the previous
read at most ``MAX_PAIR_SECONDS`` before, by the stored moments; the newest read this pass's
(``FRESH_READ_SECONDS``). A file is graded once its interval held ``IO_MIN_READS`` reads, and above OK only
when ``SUSTAIN_INTERVALS`` intervals in a row reached the line - one slow quarter is a spike.

Every outcome is a row: one per data file paired (``<database> / ROWS / <path>``, ms per read), or one
``data_files`` row saying why nothing was graded (store error UNKNOWN; first read; restart; previous read
too old; newest read stale; no data file in the read). A graded row names the stored rows it was made from
(``source_metric``, ``source_ids``, ``source_at``).

Runs by hand: ``DBABRAIN_STORE_READS='{"state": "ok", "reads": [...]}' python sqlserver_data_file_read_latency_interval.py``.
"""

from __future__ import annotations

import os

from dbabrain.lib import store_reads

FILE_STATS = "PERFORMANCE_IO_LATENCY"
SUMMARY_ITEM = "data_files"
#: ``sys.master_files.type_desc`` of a data file - the only kind a buffer-pool miss reads.
DATA_FILE_TYPE = "ROWS"


def _read(entry: dict) -> dict:
    """One read: its moment, the engine's start, its data files' totals, and how many other files it held."""
    files: dict[str, dict] = {}
    since, other = "", 0
    for item, fields in (entry.get("items") or {}).items():
        fields = fields or {}
        since = since or str(fields.get("counters_since") or "")
        if str(fields.get("file_type") or "").upper() != DATA_FILE_TYPE:
            other += 1
            continue
        values = {name: store_reads.number(fields.get(name)) for name in store_reads.FILE_IO_TOTALS}
        if None in values.values():
            continue
        files[item] = {**values, "id": fields.get("result_id")}
    return {"at": str(entry.get("collected_at") or ""), "since": since, "files": files, "other": other}


def _pair_refusal(newer: dict, older: dict, max_seconds: float) -> str:
    """Why two reads cannot be differenced for any file - or ``''``."""
    if newer["since"] and older["since"] and newer["since"] != older["since"]:
        return (f"the engine restarted between the reads (counters_since {older['since']} -> {newer['since']}) - "
                "not graded")
    start, end = store_reads.epoch(older["at"]), store_reads.epoch(newer["at"])
    if start is None or end is None:
        return "a read has no moment - not graded"
    if end - start > max_seconds:
        return f"previous read {end - start:.0f}s before - not graded (MAX_PAIR_SECONDS {max_seconds:g})"
    return ""


def _interval(newer: dict, older: dict, item: str) -> dict | None:
    """One file's interval, ``None`` when it is not in both reads, ``{"reset": True}`` when a total went down."""
    after, before = newer["files"].get(item), older["files"].get(item)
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
    if reads and not reads[0]["files"]:
        return nothing("OK", f"no data file ({DATA_FILE_TYPE}) with its totals in the newest read of {FILE_STATS} "
                             f"({reads[0]['other']} other file(s): log files are PERFORMANCE_LOG_WRITE_INTERVAL's) "
                             "- nothing graded")
    reads = [read for read in reads if read["files"]]
    if len(reads) < 2:
        return nothing("OK", f"first read - nothing to pair yet ({len(reads)} usable read(s) of {FILE_STATS} handed over)")
    age = store_reads.newest_age_seconds(handover)
    if age is not None and age > fresh:
        return nothing("OK", f"the newest read of {FILE_STATS} is {age:.0f}s old: this pass's read failed or did not "
                             f"run - not graded again (FRESH_READ_SECONDS {fresh:g})")
    refused = _pair_refusal(reads[0], reads[1], max_seconds)
    if refused:
        return nothing("OK", f"{refused}, the next read pairs with this one")
    # The honest pairs behind the newest one, up to SUSTAIN_INTERVALS of them; a refused pair ends the run.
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
    for item in sorted(reads[0]["files"]):
        first = _interval(reads[0], reads[1], item)
        if first is None:
            rows.append(store_reads.row(item, None, store_reads.MS_PER_READ_UNIT, "OK", f"file={item}, first read of this file - nothing "
                                                                f"to pair yet, {limits}"))
            continue
        if first.get("reset"):
            rows.append(store_reads.row(item, None, store_reads.MS_PER_READ_UNIT, "OK", (
                f"file={item}, its totals went down between the reads (the database restored, taken offline or "
                f"closed) - not graded, {limits}")))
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
            f"file={item}, read_ms={read_ms}, reads_in_interval={first['reads']:.0f}, write_ms={write_ms}, "
            f"writes_in_interval={first['writes']:.0f} (reported, not graded), "
            f"interval_seconds={first['seconds']:.0f}, sustained {above} of {sustain}{graded}, "
            f"counters_since={reads[0]['since'] or 'unknown'}, {limits}, "
            f"{store_reads.cite(FILE_STATS, list(dict.fromkeys(ids)), moments)}")))
    return rows


if __name__ == "__main__":
    print(store_reads.answer(evaluate, os.environ))
