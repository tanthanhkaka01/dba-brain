"""ORACLE_FILE_READ_LATENCY_INTERVAL - each datafile's read time between two collections, on 8i and 9i (2.1.0).

A ``store`` collector (plan audits/20261211_plan_metrics_read_from_the_store.md): it runs on the dbabrain
node, reaches no host and no database, and reads only what the catalog hands it - ``DBABRAIN_STORE_READS``,
the newest reads of ``PERFORMANCE_IO_LATENCY`` - and its thresholds in its environment.

Why: before 10g an instance keeps no interval figures (``v$filemetric`` is 10g+), so ``PERFORMANCE_IO_LATENCY``
on 8i and 9i can only read ``v$filestat``'s average **since startup** - after weeks of uptime it cannot move, and
a disk that went slow today stays OK (gap 25 of audits/20261211_audit_metrics_oracle_gap.md). Since 2.1.0 it
stores that and grades nothing (every 9i row LOGGING; 8i's never graded); this file grades. Its rows carry the
since-startup totals per datafile (``reads``, ``io_stall_read_ms`` - ``readtim`` x 10 - and ``writes``,
``io_stall_write_ms``, ``counters_since`` = the instance's startup time); the difference of two of them is the
read time of the interval. Reads are graded, as the 10g+ file grades them (Oracle: most systems are
satisfactory under 10 ms; 20 / 50 ms the practitioners' pair); writes are reported - DBWR writes
asynchronously, so a write's time is no session's wait. ``readtim`` counts centiseconds, so the figure is as
coarse as Oracle keeps it, and
none at all while ``timed_statistics`` is off: reads with no time counted are refused, never 0 ms.

On 10g and later the catalog runs no variant of this file (the instance grades its own interval there); a
read whose rows carry ``interval_reads`` - the 10g+ source's - is not graded again, in case a target's
version is not known.

What makes a pair honest: ``counters_since`` the same in both reads (a restart zeroes ``v$filestat``) and no
total gone down; the previous read at most ``MAX_PAIR_SECONDS`` before (timed by the stored moments - a
latency is time over reads and needs no clock, the age check only does); the newest read this pass's
(``FRESH_READ_SECONDS``). A file is graded once its interval held ``IO_MIN_READS`` reads, and above OK only
when ``SUSTAIN_INTERVALS`` intervals in a row reached the line - one slow quarter is a spike.

Every outcome is a row: one per datafile paired (``<file>``, ms per read), or one ``datafiles`` row saying why
nothing was graded (store error UNKNOWN; first read; restart; previous read too old; newest read stale;
graded on the instance's own interval). A graded row names the stored rows it was made from (``source_ids``).

Runs by hand: ``DBABRAIN_STORE_READS='{"state": "ok", "reads": [...]}' python oracle_file_read_latency_interval.py``.
"""

from __future__ import annotations

import os

from dbabrain.lib import store_reads

SOURCE = "PERFORMANCE_IO_LATENCY"
SUMMARY_ITEM = "datafiles"


def _row(item: str, value: object, status: str, message: str) -> dict:
    return {"metric_item": item, "metric_value": value, "metric_unit": "ms_per_read", "status": status,
            "message": message}


def _file(fields: dict) -> dict | None:
    """One datafile's totals in one read, or ``None`` when a total is missing."""
    values = {name: store_reads.number(fields.get(name))
              for name in ("reads", "io_stall_read_ms", "writes", "io_stall_write_ms")}
    if None in values.values():
        return None
    return {**values, "since": str(fields.get("counters_since") or ""), "id": fields.get("result_id")}


def _reads(handover: dict) -> list[dict]:
    reads = []
    for entry in handover.get("reads") or []:
        files = {item: found for item, fields in (entry.get("items") or {}).items()
                 if (found := _file(fields or {})) is not None}
        reads.append({"at": str(entry.get("collected_at") or ""), "files": files,
                      "own_interval": any((fields or {}).get("interval_reads") not in (None, "")
                                          for fields in (entry.get("items") or {}).values())})
    return reads


def _pair(newer: dict, older: dict, newer_at: str, older_at: str, max_seconds: float) -> dict:
    """One file's interval between two reads - or why it cannot honestly be one."""
    if newer["since"] and older["since"] and newer["since"] != older["since"]:
        return {"refused": f"the instance restarted at {newer['since']} between the reads - not graded"}
    start, end = store_reads.epoch(older_at), store_reads.epoch(newer_at)
    if start is None or end is None or end - start > max_seconds:
        seconds = "unknown" if start is None or end is None else f"{end - start:.0f}s"
        return {"refused": f"previous read {seconds} before - not graded (MAX_PAIR_SECONDS {max_seconds:g})"}
    moved = {name: store_reads.counter_delta(newer[name], older[name])
             for name in ("reads", "io_stall_read_ms", "writes", "io_stall_write_ms")}
    if None in moved.values():
        return {"refused": "a total went down between the reads (a reset) - not graded"}
    reads, writes = moved["reads"], moved["writes"]
    if reads and not moved["io_stall_read_ms"] and not moved["io_stall_write_ms"]:
        # readtim and writetim stay 0 while timed_statistics is off (the estate's 8i servers): no time
        # kept is not 0 ms, and a file read thousands of times in 0 ms would read as the fastest disk.
        return {"refused": "no read time was kept between the reads (timed_statistics is off) - not graded"}
    return {"reads": reads, "writes": writes, "seconds": end - start,
            "read_ms": moved["io_stall_read_ms"] / reads if reads else None,
            "write_ms": moved["io_stall_write_ms"] / writes if writes else None}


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
              f"sustain_intervals={sustain}")

    def nothing(status: str, why: str) -> list[dict]:
        return [_row(SUMMARY_ITEM, None, status, f"{why}, {limits}")]

    if str(handover.get("state") or "") == "store_error":
        return nothing("UNKNOWN", f"store could not answer: {handover.get('error') or 'no reason given'} - "
                                  "nothing graded")
    reads = _reads(handover)
    if reads and reads[0]["own_interval"]:
        return nothing("OK", f"graded on the instance's own interval by {SOURCE} (v$filemetric, 10g+) - "
                             "not graded again here")
    if len(reads) < 2 or not reads[0]["files"]:
        return nothing("OK", f"first read - nothing to pair yet ({len(reads)} read(s) of {SOURCE} handed over)")
    age = store_reads.newest_age_seconds(handover)
    if age is not None and age > fresh:
        return nothing("OK", f"the newest read is {age:.0f}s old - this pass's read of {SOURCE} failed; "
                             f"not graded again (FRESH_READ_SECONDS {fresh:g})")

    def level(interval: dict) -> str:
        if interval["read_ms"] is None or interval["reads"] < min_reads:
            return "OK"
        return "CRITICAL" if interval["read_ms"] >= crit else "WARNING" if interval["read_ms"] >= warn else "OK"

    rows, refusals = [], []
    for item, newest in sorted(reads[0]["files"].items()):
        chain, used = [], [(reads[0]["at"], newest)]
        for newer_read, older_read in zip(reads, reads[1:]):
            newer, older = newer_read["files"].get(item), older_read["files"].get(item)
            if newer is None or older is None or len(chain) >= sustain:
                break
            found = _pair(newer, older, newer_read["at"], older_read["at"], max_seconds)
            if "refused" in found:
                if not chain:
                    refusals.append(found["refused"])
                break
            chain.append(found)
            used.append((older_read["at"], older))
        if not chain:
            continue
        levels = [level(interval) for interval in chain]
        status = min(levels, key=store_reads.LEVEL_ORDER.__getitem__) if len(chain) >= sustain else "OK"
        above = sum(1 for value in levels if value != "OK")
        first = chain[0]
        read_ms = "n/a" if first["read_ms"] is None else f"{first['read_ms']:.2f}"
        write_ms = "n/a" if first["write_ms"] is None else f"{first['write_ms']:.2f}"
        graded = ("" if first["reads"] >= min_reads
                  else f", not graded: under {min_reads:g} reads in the interval")
        oldest_first = list(reversed(used))
        rows.append(_row(item, None if first["read_ms"] is None else f"{first['read_ms']:.2f}", status, (
            f"file={item}, read_ms={read_ms}, reads_in_interval={first['reads']:.0f}, write_ms={write_ms}, "
            f"writes_in_interval={first['writes']:.0f}, interval_seconds={first['seconds']:.0f}, "
            f"interval_clock=collected_at, sustained {above} of {sustain}{graded}, "
            f"counters_since={newest['since'] or 'unknown'}, {limits}, "
            + store_reads.cite(SOURCE, [value["id"] for _at, value in oldest_first],
                               [at for at, _value in oldest_first]))))
    if not rows:
        why = refusals[0] if refusals else "no datafile is in both of the two newest reads"
        return nothing("OK", f"{why}, the next read pairs with this one")
    return rows


if __name__ == "__main__":
    print(store_reads.answer(evaluate, os.environ))
