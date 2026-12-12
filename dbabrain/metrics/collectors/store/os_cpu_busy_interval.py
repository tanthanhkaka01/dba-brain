"""OS_CPU_BUSY_INTERVAL - how busy the host's CPUs were between two reads of its own counters (2.1.0).

A ``store`` collector (plan audits/20261211_plan_metrics_read_from_the_store.md): it runs on the dbabrain
node, reaches no host and no database, and reads only what the catalog hands it - ``DBABRAIN_STORE_READS``,
the newest reads of ``OS_CPU_COUNTERS`` (the host's cumulative busy and idle milliseconds since boot,
stored ungraded every 15 minutes) - and its thresholds in its environment. ``OS_CPU_USAGE`` is one second
once an hour; this is the whole interval, every interval.

What makes a pair honest is the counters' own clock, never the worker's (Hyper-V steps the worker back a
minute every day): the interval is the counted CPU time over the logical CPUs, ``counters_since`` (the
boot the totals count from) must be the same in both reads, and a total that went backwards is a reset.

Every outcome is a row, ``host``: graded (``busy 91% over 900s, sustained 2 of 2``), the first read, a
reset, a pair too far apart, a store that could not answer. A graded row names the stored rows it was made
from - ``source_metric``, ``source_ids``, ``source_at`` in its message (``|`` between values, since ``,``
ends a field); the engine refuses an id it did not hand over.

Runs by hand: ``DBABRAIN_STORE_READS='{"state": "ok", "reads": [...]}' python os_cpu_busy_interval.py``.
"""

from __future__ import annotations

import os

from dbabrain.lib import store_reads

ITEM = "host"
BUSY, IDLE = "host_busy_ms", "host_idle_ms"


_number = store_reads.number


def _row(value: object, status: str, message: str) -> dict:
    return {"metric_item": ITEM, "metric_value": value, "metric_unit": "%", "status": status, "message": message}


def _read(entry: dict) -> dict | None:
    """One read's two totals, or ``None`` when either is missing or not a number."""
    items = entry.get("items") or {}
    busy, idle = items.get(BUSY) or {}, items.get(IDLE) or {}
    values = (_number(busy.get("metric_value")), _number(idle.get("metric_value")))
    if None in values:
        return None
    return {"at": str(entry.get("collected_at") or ""), "busy": values[0], "idle": values[1],
            "since": str(busy.get("counters_since") or ""), "cpus": _number(busy.get("logical_cpus")),
            "boot": str(busy.get("boot_id") or "").replace("unknown", ""),
            "ids": [str(busy.get("result_id")), str(idle.get("result_id"))]}


def _interval(newer: dict, older: dict, max_seconds: float) -> dict:
    """The pair differenced - or why it cannot honestly be."""
    # boot_id (Linux) names the boot itself; counters_since is the wall clock less the up time and moves when
    # the clock is set back (the worker's, a minute every day) - it decides only where a read has no boot_id.
    booted = newer["boot"] != older["boot"] if newer["boot"] and older["boot"] else newer["since"] != older["since"]
    if newer["since"] and older["since"] and booted:
        return {"refused": f"counters reset at {newer['since']} (the host restarted between the reads) - "
                           "not graded, the next read pairs with this one"}
    busy, idle = newer["busy"] - older["busy"], newer["idle"] - older["idle"]
    if busy < 0 or idle < 0:
        return {"refused": "counters went backwards between the reads (a reset) - not graded, the next read "
                           "pairs with this one"}
    if newer["cpus"]:
        seconds, clock = (busy + idle) / 1000.0 / newer["cpus"], "counters"
    else:
        # No logical_cpus in the read: the stored moments are what is left to time it by, and it says so.
        start, end = store_reads.epoch(older["at"]), store_reads.epoch(newer["at"])
        seconds, clock = (end - start if start is not None and end is not None else 0.0), "collected_at"
    if seconds > max_seconds:
        return {"refused": f"previous read {seconds:.0f}s ago - not graded (MAX_PAIR_SECONDS {max_seconds:g})"}
    if busy + idle <= 0:
        return {"refused": "no CPU time counted between the reads - not graded"}
    return {"pct": busy * 100.0 / (busy + idle), "seconds": seconds, "clock": clock}


def _sources(reads: list[dict]) -> str:
    oldest_first = list(reversed(reads))
    ids = [value for read in oldest_first for value in read["ids"]]
    return (f"source_metric=OS_CPU_COUNTERS, source_ids={'|'.join(ids)}, "
            f"source_at={'|'.join(read['at'] for read in oldest_first)}")


def evaluate(handover: dict, env: dict | None = None) -> list[dict]:
    """The row for one hand-over - pure, so a test holds each outcome without a process."""
    env = os.environ if env is None else env
    warn = store_reads.setting(env, "CPU_BUSY_WARN_PCT", 85)
    crit = store_reads.setting(env, "CPU_BUSY_CRIT_PCT", 95)
    sustain = max(1, int(store_reads.setting(env, "SUSTAIN_INTERVALS", 2)))
    max_seconds = store_reads.setting(env, "MAX_PAIR_SECONDS", 2700)
    limits = f"warn_pct={warn:g}, crit_pct={crit:g}, sustain_intervals={sustain}"
    state = str(handover.get("state") or "")
    if state == "store_error":
        return [_row(None, "UNKNOWN", f"store could not answer: {handover.get('error') or 'no reason given'} - "
                                      f"nothing graded, {limits}")]
    reads = [read for read in (_read(entry) for entry in handover.get("reads") or []) if read is not None]
    if len(reads) < 2:
        return [_row(None, "OK", f"first read - nothing to pair yet ({len(reads)} usable read(s) of "
                                 f"OS_CPU_COUNTERS handed over), {limits}")]
    first = _interval(reads[0], reads[1], max_seconds)
    if "refused" in first:
        return [_row(None, "OK", f"{first['refused']}, {limits}")]
    intervals = [first]
    for newer, older in zip(reads[1:], reads[2:]):
        if len(intervals) >= sustain:
            break
        found = _interval(newer, older, max_seconds)
        if "refused" in found:
            break
        intervals.append(found)
    used = reads[:len(intervals) + 1]

    def level(pct: float) -> str:
        return "CRITICAL" if pct >= crit else "WARNING" if pct >= warn else "OK"

    order = {"OK": 0, "WARNING": 1, "CRITICAL": 2}
    levels = [level(item["pct"]) for item in intervals]
    # Sustained: the level every one of the newest SUSTAIN_INTERVALS intervals reached; fewer intervals
    # than that grade nothing above OK - one busy quarter is a spike, not a finding.
    status = min(levels, key=order.__getitem__) if len(intervals) >= sustain else "OK"
    above = sum(1 for value in levels if value != "OK")
    pct, seconds = first["pct"], first["seconds"]
    message = (f"busy {pct:.0f}% over {seconds:.0f}s, sustained {above} of {sustain}, "
               f"busy_pct={pct:.1f}, interval_seconds={seconds:.0f}, interval_clock={first['clock']}, "
               f"counters_since={reads[0]['since'] or 'unknown'}, {limits}, {_sources(used)}")
    return [_row(f"{pct:.1f}", status, message)]


if __name__ == "__main__":
    print(store_reads.answer(evaluate, os.environ))
