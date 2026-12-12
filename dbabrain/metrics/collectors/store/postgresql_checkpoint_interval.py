"""POSTGRES_CHECKPOINT_INTERVAL - the share of checkpoints that were requested, between two reads (2.1.0).

A ``store`` collector (plan audits/20261211_plan_metrics_read_from_the_store.md): it runs on the dbabrain
node, reaches no host and no database, and reads only what the catalog hands it - ``DBABRAIN_STORE_READS``,
the newest reads of ``POSTGRES_CHECKPOINT_PRESSURE`` (073 from ``pg_stat_checkpointer`` on 17+, 074 from
``pg_stat_bgwriter`` before: ``checkpoints_timed``, ``checkpoints_req`` and ``counters_since``, the newest
``stats_reset`` or the postmaster's start; stored ungraded, LOGGING, every 15 minutes) - and its thresholds.

A requested checkpoint is one ``max_wal_size`` forced before ``checkpoint_timeout``: I/O spikes and more
full-page writes. The rule approved in 1.145 - requested share >= 40 % WARNING, >= 70 % CRITICAL - is of an
interval; read once, the totals are an average since the last reset, where a bulk load months ago keeps the
share high and a storm today is diluted (audit 20261211 PostgreSQL D10, gap 7). So: Δ``checkpoints_req`` /
Δ(``checkpoints_timed`` + ``checkpoints_req``) between two reads, graded once the interval counted
``CHECKPOINT_MIN_COUNT`` checkpoints, at the lowest level of the newest ``SUSTAIN_INTERVALS`` intervals.

What makes a pair honest: ``counters_since`` the same in both reads, no total that went down, the reads no
further apart than ``MAX_PAIR_SECONDS`` by their stored moments, the newest read this pass's
(``FRESH_READ_SECONDS``). Every outcome is one ``checkpoint_requested_share`` row; a graded one names the
stored rows it was made from - ``source_metric``, ``source_ids``, ``source_at``.

Runs by hand: ``DBABRAIN_STORE_READS='{"state": "ok", "reads": [...]}' python postgresql_checkpoint_interval.py``.
"""

from __future__ import annotations

import os

from dbabrain.lib import store_reads

SOURCE = "POSTGRES_CHECKPOINT_PRESSURE"
SOURCE_ITEM = "checkpoint_pressure"
ITEM = "checkpoint_requested_share"


def _read(entry: dict) -> dict | None:
    fields = (entry.get("items") or {}).get(SOURCE_ITEM) or {}
    timed, requested = (store_reads.number(fields.get("checkpoints_timed")),
                        store_reads.number(fields.get("checkpoints_req")))
    if timed is None or requested is None:
        return None
    return {"at": str(entry.get("collected_at") or ""), "timed": timed, "requested": requested,
            "since": str(fields.get("counters_since") or ""), "id": str(fields.get("result_id"))}


def _interval(newer: dict, older: dict, max_seconds: float) -> dict:
    if newer["since"] and older["since"] and newer["since"] != older["since"]:
        return {"refused": f"counters reset at {newer['since']} (a restart or pg_stat_reset between the reads) - "
                           "not graded, the next read pairs with this one"}
    timed = store_reads.counter_delta(newer["timed"], older["timed"])
    requested = store_reads.counter_delta(newer["requested"], older["requested"])
    if timed is None or requested is None:
        return {"refused": "a checkpoint total went down between the reads (a reset) - not graded, the next read "
                           "pairs with this one"}
    start, end = store_reads.epoch(older["at"]), store_reads.epoch(newer["at"])
    if start is None or end is None:
        return {"refused": "a read has no moment - not graded"}
    if end - start > max_seconds:
        return {"refused": f"previous read {end - start:.0f}s ago - not graded (MAX_PAIR_SECONDS {max_seconds:g})"}
    total = timed + requested
    return {"total": total, "requested": requested, "pct": requested * 100.0 / total if total > 0 else 0.0,
            "seconds": end - start}


def evaluate(handover: dict, env: dict | None = None) -> list[dict]:
    """The row for one hand-over - pure, so a test holds each outcome without a process."""
    env = os.environ if env is None else env
    warn = store_reads.setting(env, "CHECKPOINT_REQ_WARN_PCT", 40)
    crit = store_reads.setting(env, "CHECKPOINT_REQ_CRIT_PCT", 70)
    min_count = store_reads.setting(env, "CHECKPOINT_MIN_COUNT", 3)
    sustain = max(1, int(store_reads.setting(env, "SUSTAIN_INTERVALS", 2)))
    max_seconds = store_reads.setting(env, "MAX_PAIR_SECONDS", 2700)
    fresh = store_reads.setting(env, "FRESH_READ_SECONDS", 600)
    limits = (f"warn_pct={warn:g}, crit_pct={crit:g}, min_checkpoints={min_count:g}, sustain_intervals={sustain}, "
              "interval_clock=collected_at")
    if str(handover.get("state") or "") == "store_error":
        return [store_reads.row(ITEM, None, "%", "UNKNOWN", f"store could not answer: {handover.get('error') or 'no reason given'} - "
                                      f"nothing graded, {limits}")]
    reads = [read for read in (_read(entry) for entry in handover.get("reads") or []) if read is not None]
    if len(reads) < 2:
        return [store_reads.row(ITEM, None, "%", "OK", f"first read - nothing to pair yet ({len(reads)} usable read(s) of {SOURCE} "
                                 f"handed over), {limits}")]
    age = store_reads.newest_age_seconds(handover)
    if age is not None and age > fresh:
        return [store_reads.row(ITEM, None, "%", "OK", f"the newest read of {SOURCE} is {age:.0f}s old: this pass's read failed or did "
                                 f"not run - not graded again (FRESH_READ_SECONDS {fresh:g}), {limits}")]
    first = _interval(reads[0], reads[1], max_seconds)
    if "refused" in first:
        return [store_reads.row(ITEM, None, "%", "OK", f"{first['refused']}, {limits}")]
    intervals = [first]
    for newer, older in zip(reads[1:], reads[2:]):
        if len(intervals) >= sustain:
            break
        found = _interval(newer, older, max_seconds)
        if "refused" in found:
            break
        intervals.append(found)

    def level(found: dict) -> str:
        if found["total"] < min_count:
            return "OK"
        return "CRITICAL" if found["pct"] >= crit else "WARNING" if found["pct"] >= warn else "OK"

    levels = [level(found) for found in intervals]
    status = min(levels, key=store_reads.LEVEL_ORDER.__getitem__) if len(intervals) >= sustain else "OK"
    above = sum(1 for value in levels if value != "OK")
    used = list(reversed(reads[:len(intervals) + 1]))
    return [store_reads.row(ITEM, f"{first['pct']:.1f}", "%", status, (
        f"{first['requested']:.0f} of {first['total']:.0f} checkpoints requested over {first['seconds']:.0f}s "
        f"({first['pct']:.1f}%), sustained {above} of {sustain}, requested_pct={first['pct']:.1f}, "
        f"checkpoints_in_interval={first['total']:.0f}, counters_since={reads[0]['since'] or 'unknown'}, {limits}, "
        f"{store_reads.cite(SOURCE, [read['id'] for read in used], [read['at'] for read in used])}"))]


if __name__ == "__main__":
    print(store_reads.answer(evaluate, os.environ))
