"""ORACLE_PGA_OVER_ALLOCATION - did the instance overrun pga_aggregate_target since the last read (2.1.0).

A ``store`` collector (plan audits/20261211_plan_metrics_read_from_the_store.md): it runs on the dbabrain
node, reaches no host and no database, and reads only ``DBABRAIN_STORE_READS`` - the two newest reads of
``ORACLE_PGA_USAGE``'s ``over_allocation_count`` row (``v$pgastat`` 'over allocation count', 9i+, with the
instance's startup time as ``counters_since``) - and its thresholds in its environment.

Why: the count is times since startup the instance could not keep to ``pga_aggregate_target`` - Oracle's
Tuning Guide says it should be 0 (gap 27 of audits/20261211_audit_metrics_oracle_gap.md). Graded as it
stands, one overrun months ago would warn until the next restart, so ``ORACLE_PGA_USAGE`` only reports it.
What somebody has to look at is the count **rising**: this file tells that, from the difference of two
reads - WARNING from ``PGA_OVER_ALLOCATION_WARN_COUNT`` (1) overruns since the last read.

What makes a pair honest: ``counters_since`` the same in both reads (a restart zeroes the count) and a count
that did not go down; the newest read this pass's (``FRESH_READ_SECONDS`` - else this pass's read failed, and
the same rise would be told twice). An overrun is an event, not a rate: how far apart the two reads are does
not make it less true, so a pair is not refused for its age - the reads the catalog hands over are bounded by
``max_age_seconds`` - and the message names the span.

Every outcome is one row, ``over_allocation_count``: the rise (value: overruns since the last read), the
first read, a restart, a stale newest read, a store that could not answer (UNKNOWN). A graded row names the
stored rows it was made from (``source_ids``).

Runs by hand: ``DBABRAIN_STORE_READS='{"state": "ok", "reads": [...]}' python oracle_pga_over_allocation.py``.
"""

from __future__ import annotations

import os

from dbabrain.lib import store_reads

SOURCE = "ORACLE_PGA_USAGE"
ITEM = "over_allocation_count"


def _row(value: object, status: str, message: str) -> dict:
    return {"metric_item": ITEM, "metric_value": value, "metric_unit": "count", "status": status,
            "message": message}


def _read(entry: dict) -> dict | None:
    fields = (entry.get("items") or {}).get(ITEM) or {}
    count = store_reads.number(fields.get("metric_value"))
    if count is None:
        return None
    return {"at": str(entry.get("collected_at") or ""), "count": count,
            "since": str(fields.get("counters_since") or ""), "id": fields.get("result_id")}


def evaluate(handover: dict, env: dict | None = None) -> list[dict]:
    """The row for one hand-over - pure, so a test holds each outcome without a process."""
    env = os.environ if env is None else env
    warn = store_reads.setting(env, "PGA_OVER_ALLOCATION_WARN_COUNT", 1)
    fresh = store_reads.setting(env, "FRESH_READ_SECONDS", 600)
    limits = f"warn_from={warn:g}"
    if str(handover.get("state") or "") == "store_error":
        return [_row(None, "UNKNOWN", f"store could not answer: {handover.get('error') or 'no reason given'} - "
                                      f"nothing graded, {limits}")]
    reads = [read for read in (_read(entry) for entry in handover.get("reads") or []) if read is not None]
    if len(reads) < 2:
        return [_row(None, "OK", f"first read - nothing to pair yet ({len(reads)} read(s) of {SOURCE} "
                                 f"{ITEM} handed over; none in a container that does not show v$pgastat), {limits}")]
    age = store_reads.newest_age_seconds(handover)
    if age is not None and age > fresh:
        return [_row(None, "OK", f"the newest read is {age:.0f}s old - this pass's read of {SOURCE} failed; "
                                 f"not graded again (FRESH_READ_SECONDS {fresh:g}), {limits}")]
    newer, older = reads[0], reads[1]
    if newer["since"] and older["since"] and newer["since"] != older["since"]:
        return [_row(None, "OK", f"the instance restarted at {newer['since']} between the reads (the count starts "
                                 "again from 0) - not graded, the next read pairs with this one, " + limits)]
    rise = store_reads.counter_delta(newer["count"], older["count"])
    if rise is None:
        return [_row(None, "OK", "the count went down between the reads (a reset) - not graded, the next read "
                                 f"pairs with this one, {limits}")]
    start, end = store_reads.epoch(older["at"]), store_reads.epoch(newer["at"])
    span = "unknown" if start is None or end is None else f"{end - start:.0f}"
    status = "WARNING" if rise >= warn else "OK"
    said = (f"the instance overran pga_aggregate_target {rise:.0f} time(s) since the last read"
            if rise else "no overrun of pga_aggregate_target since the last read")
    return [_row(f"{rise:.0f}", status, (
        f"{said}, over_allocations_since_last_read={rise:.0f}, over_allocation_count={newer['count']:.0f}, "
        f"previous_count={older['count']:.0f}, span_seconds={span}, counters_since={newer['since'] or 'unknown'}, "
        f"{limits}, " + store_reads.cite(SOURCE, [older["id"], newer["id"]], [older["at"], newer["at"]])))]


if __name__ == "__main__":
    print(store_reads.answer(evaluate, os.environ))
