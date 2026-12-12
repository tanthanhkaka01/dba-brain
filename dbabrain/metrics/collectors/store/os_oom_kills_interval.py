"""OS_OOM_KILLS_INTERVAL - processes the Linux OOM killer ended since the last read of its counter (2.1.0).

A ``store`` collector (plan audits/20261211_plan_metrics_read_from_the_store.md): it runs on the dbabrain
node, reaches no host and no database, and reads only what the catalog hands it - ``DBABRAIN_STORE_READS``,
the two newest reads of ``OS_MEMORY_COUNTERS`` ``oom_kill`` (the kernel's count since boot,
``/proc/vmstat``, stored ungraded every 15 minutes) - and its thresholds in its environment.
``OS_MEMORY_PRESSURE`` counts the kills in the kernel log, which a login without the right to read it
cannot see; the counter is readable by any login, so this tells every kill.

A kill is an event, not a rate: the count between two reads is right however far apart they are, so a
pair is never refused for its age - the message says how long the interval was. Across a boot
(``counters_since`` moved) every kill the new total holds happened after the previous read, so the new
total is the kills since that boot - said as such. A total that went down with the same boot cannot
happen and is refused.

One row, ``oom_kills``, value the kills since the last read: WARNING from ``OOM_KILLS_WARN_COUNT`` (1) -
the database or its host lost a process to a memory shortage. Every other outcome is a row too: the first
read, a kernel that does not count (before 4.13), the newest read not this pass's, a store that could not
answer. A graded row names the stored rows it was made from.

Runs by hand: ``DBABRAIN_STORE_READS='{"state": "ok", "reads": [...]}' python os_oom_kills_interval.py``.
"""

from __future__ import annotations

import os

from dbabrain.lib import store_reads

SOURCE = "OS_MEMORY_COUNTERS"
ITEM = "oom_kill"


def _row(value: object, status: str, message: str) -> dict:
    return {"metric_item": "oom_kills", "metric_value": value, "metric_unit": "processes", "status": status,
            "message": message}


def _read(entry: dict) -> dict | None:
    fields = (entry.get("items") or {}).get(ITEM)
    if fields is None:
        return None
    return {"at": str(entry.get("collected_at") or ""), "id": str(fields.get("result_id")),
            "value": store_reads.number(fields.get("metric_value")), "raw": fields.get("metric_value"),
            "since": str(fields.get("counters_since") or ""), "boot": str(fields.get("boot_id") or "").replace("unknown", "")}


def evaluate(handover: dict, env: dict | None = None) -> list[dict]:
    """The row for one hand-over - pure, so a test holds each outcome without a process."""
    env = os.environ if env is None else env
    warn = store_reads.setting(env, "OOM_KILLS_WARN_COUNT", 1)
    fresh = store_reads.setting(env, "FRESH_READ_SECONDS", 600)
    limits = f"warn_count={warn:g}"
    if str(handover.get("state") or "") == "store_error":
        return [_row(None, "UNKNOWN", f"store could not answer: {handover.get('error') or 'no reason given'} - "
                                      f"nothing counted, {limits}")]
    reads = [read for read in (_read(entry) for entry in handover.get("reads") or []) if read is not None]
    if reads and reads[0]["value"] is None:
        return [_row(None, "OK", f"this kernel does not count OOM kills (/proc/vmstat oom_kill is "
                                 f"{reads[0]['raw'] or 'absent'}; 4.13+) - OS_MEMORY_PRESSURE reads them from the "
                                 f"kernel log, {limits}")]
    if len(reads) < 2 or reads[1]["value"] is None:
        return [_row(None, "OK", f"first read - nothing to pair yet ({len(reads)} usable read(s) of {SOURCE} "
                                 f"{ITEM} handed over), {limits}")]
    age = store_reads.newest_age_seconds(handover)
    if age is not None and age > fresh:
        return [_row(None, "OK", f"the newest read of {SOURCE} is {age:.0f}s old - this pass's read is not in the "
                                 f"store, so the last interval is not counted again (FRESH_READ_SECONDS "
                                 f"{fresh:g}), {limits}")]
    newer, older = reads[0], reads[1]
    sources = store_reads.cite(SOURCE, [older["id"], newer["id"]], [older["at"], newer["at"]])
    start, end = store_reads.epoch(older["at"]), store_reads.epoch(newer["at"])
    gap = f"{end - start:.0f}s" if start is not None and end is not None else "unknown"
    known = not {newer["since"], older["since"]} & {"", "unknown"}
    # boot_id (Linux) names the boot itself; counters_since is the wall clock less the up time and moves when
    # the clock is set back (the worker's, a minute every day) - it decides only where a read has no boot_id.
    # Read as a boot, a clock set back told the whole total as new kills.
    moved = newer["boot"] != older["boot"] if newer["boot"] and older["boot"] else newer["since"] != older["since"]
    booted = known and moved
    if booted:
        kills, how = newer["value"], f"since the host booted at {newer['since']} (after the previous read)"
    else:
        kills = store_reads.counter_delta(newer["value"], older["value"])
        if kills is None:
            return [_row(None, "OK", f"the counter went down with the same boot ({older['value']:.0f} -> "
                                     f"{newer['value']:.0f}) - not counted, {limits}, {sources}")]
        how = f"since the last read {gap} ago"
    status = "WARNING" if kills >= warn else "OK"
    return [_row(f"{kills:.0f}", status,
                 f"{kills:.0f} process(es) killed for memory {how}, oom_kills={kills:.0f}, "
                 f"oom_kill_total={newer['value']:.0f}, interval={gap}, counters_since={newer['since'] or 'unknown'}, "
                 f"{limits}, {sources}")]


if __name__ == "__main__":
    print(store_reads.answer(evaluate, os.environ))
