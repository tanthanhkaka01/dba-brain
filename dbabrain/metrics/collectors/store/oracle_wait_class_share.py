"""ORACLE_WAIT_CLASS_SHARE - where the database's time went between two collections, by wait class (2.1.0).

A ``store`` collector (plan audits/20261211_plan_metrics_read_from_the_store.md): it runs on the dbabrain
node, reaches no host and no database, and reads only ``DBABRAIN_STORE_READS`` - the newest reads of
``ORACLE_WAIT_CLASS_TOTALS`` (10g+: each wait class's time waited and the instance's DB time, totals since
startup, with the startup time as ``counters_since``) - and its thresholds in its environment.

Why: ``PERFORMANCE_WAIT_STATS`` lists the top events since startup, which after weeks of uptime says what the
instance did last month. Enterprise Manager's "Database Time Spent Waiting (%)" asks the question that
matters now - which share of DB time each class took over the interval (gap 26 of
audits/20261211_audit_metrics_oracle_gap.md). Each non-idle class is a row, its value that share. Only the
classes ``WAIT_CLASSES_GRADED`` names are graded (shipped: Application - row locks; Commit - log file sync;
Concurrency - latches, buffer busy; Configuration - log switches, free buffers: each a share that points at
one fix). User I/O and System I/O are reported: a read-heavy database spends most of its DB time on User I/O
by design, and System I/O is background work the time model does not count. WARNING at
``WAIT_CLASS_WARN_PCT`` (30), CRITICAL at ``WAIT_CLASS_CRIT_PCT`` (50) of DB time, once the interval held
``WAIT_MIN_DB_TIME_SECONDS`` (60) of DB time - an idle instance's two seconds of commits are no finding -
and above OK only when ``SUSTAIN_INTERVALS`` intervals in a row reached the line. EM ships no default line:
these are this metric's, stated in its ``collector_env``.

What makes a pair honest: ``counters_since`` the same in both reads (a restart zeroes both totals) and no
total gone down; the previous read at most ``MAX_PAIR_SECONDS`` before (a share is time over time and needs
no clock, the age check only does - by the stored moments); the newest read this pass's
(``FRESH_READ_SECONDS``). A graded class whose wait time exceeds the DB time of the interval is refused: the
two views did not count the same sessions (a PDB's scope, background waits), and a share above 100 % is no
figure.

Every outcome is a row: one per class paired (``class:<wait class>``, % of DB time), or one
``wait_classes`` row saying why nothing was (store error UNKNOWN; first read; restart; previous read too old;
newest read stale). A class row names the stored rows it was made from (``source_ids``).

Runs by hand: ``DBABRAIN_STORE_READS='{"state": "ok", "reads": [...]}' python oracle_wait_class_share.py``.
"""

from __future__ import annotations

import os

from dbabrain.lib import store_reads

SOURCE = "ORACLE_WAIT_CLASS_TOTALS"
SUMMARY_ITEM = "wait_classes"
DB_TIME = "db_time"
PREFIX = "class:"


def _row(item: str, value: object, status: str, message: str) -> dict:
    return {"metric_item": item, "metric_value": value, "metric_unit": "percent_of_db_time", "status": status,
            "message": message}


def _read(entry: dict) -> dict | None:
    """One read's totals - ``None`` without its DB time, which every share is of."""
    items = entry.get("items") or {}
    db_time = items.get(DB_TIME) or {}
    total = store_reads.number(db_time.get("metric_value"))
    if total is None:
        return None
    classes = {}
    for item, fields in items.items():
        value = store_reads.number((fields or {}).get("metric_value"))
        if str(item).startswith(PREFIX) and value is not None:
            classes[str(item)] = {"ms": value, "id": (fields or {}).get("result_id")}
    return {"at": str(entry.get("collected_at") or ""), "db_ms": total, "db_id": db_time.get("result_id"),
            "since": str(db_time.get("counters_since") or ""), "classes": classes}


def _interval(newer: dict, older: dict, max_seconds: float) -> dict:
    """The pair differenced - or why it cannot honestly be."""
    if newer["since"] and older["since"] and newer["since"] != older["since"]:
        return {"refused": f"the instance restarted at {newer['since']} between the reads - not graded"}
    start, end = store_reads.epoch(older["at"]), store_reads.epoch(newer["at"])
    if start is None or end is None or end - start > max_seconds:
        seconds = "unknown" if start is None or end is None else f"{end - start:.0f}s"
        return {"refused": f"previous read {seconds} before - not graded (MAX_PAIR_SECONDS {max_seconds:g})"}
    db_ms = store_reads.counter_delta(newer["db_ms"], older["db_ms"])
    classes = {}
    for item, now in newer["classes"].items():
        was = older["classes"].get(item)
        if was is not None:
            classes[item] = store_reads.counter_delta(now["ms"], was["ms"])
    if db_ms is None or None in classes.values():
        return {"refused": "a total went down between the reads (a reset) - not graded"}
    return {"db_ms": db_ms, "seconds": end - start, "classes": classes}


def _graded_classes(env) -> set[str]:
    # A word, the metric's to state - no fallback of the file's own: unstated, every class is reported only.
    return {PREFIX + name.strip() for name in str(env.get("WAIT_CLASSES_GRADED", "") or "").split("|")
            if name.strip()}


def evaluate(handover: dict, env: dict | None = None) -> list[dict]:
    """The rows for one hand-over - pure, so a test holds each outcome without a process."""
    env = os.environ if env is None else env
    warn = store_reads.setting(env, "WAIT_CLASS_WARN_PCT", 30)
    crit = store_reads.setting(env, "WAIT_CLASS_CRIT_PCT", 50)
    min_db_seconds = store_reads.setting(env, "WAIT_MIN_DB_TIME_SECONDS", 60)
    sustain = max(1, int(store_reads.setting(env, "SUSTAIN_INTERVALS", 2)))
    max_seconds = store_reads.setting(env, "MAX_PAIR_SECONDS", 2700)
    fresh = store_reads.setting(env, "FRESH_READ_SECONDS", 600)
    graded = _graded_classes(env)
    limits = (f"warn_pct={warn:g}, crit_pct={crit:g}, min_db_time_seconds={min_db_seconds:g}, "
              f"sustain_intervals={sustain}, graded_classes={'|'.join(sorted(n[len(PREFIX):] for n in graded)) or 'none'}")

    def nothing(status: str, why: str) -> list[dict]:
        return [_row(SUMMARY_ITEM, None, status, f"{why}, {limits}")]

    if str(handover.get("state") or "") == "store_error":
        return nothing("UNKNOWN", f"store could not answer: {handover.get('error') or 'no reason given'} - "
                                  "nothing graded")
    reads = [read for read in (_read(entry) for entry in handover.get("reads") or []) if read is not None]
    if len(reads) < 2:
        return nothing("OK", f"first read - nothing to pair yet ({len(reads)} usable read(s) of {SOURCE} "
                             "handed over)")
    age = store_reads.newest_age_seconds(handover)
    if age is not None and age > fresh:
        return nothing("OK", f"the newest read is {age:.0f}s old - this pass's read of {SOURCE} failed; "
                             f"not graded again (FRESH_READ_SECONDS {fresh:g})")
    first = _interval(reads[0], reads[1], max_seconds)
    if "refused" in first:
        return nothing("OK", f"{first['refused']}, the next read pairs with this one")
    intervals = [first]
    for newer, older in zip(reads[1:], reads[2:]):
        if len(intervals) >= sustain:
            break
        found = _interval(newer, older, max_seconds)
        if "refused" in found:
            break
        intervals.append(found)

    def share(interval: dict, item: str) -> float | None:
        moved = interval["classes"].get(item)
        return None if moved is None or interval["db_ms"] <= 0 else moved * 100.0 / interval["db_ms"]

    def level(interval: dict, item: str) -> str:
        pct = share(interval, item)
        if item not in graded or pct is None or pct > 100 or interval["db_ms"] < min_db_seconds * 1000:
            return "OK"
        return "CRITICAL" if pct >= crit else "WARNING" if pct >= warn else "OK"

    rows = []
    for item in sorted(first["classes"]):
        pct = share(first, item)
        chain = [interval for interval in intervals if item in interval["classes"]]
        levels = [level(interval, item) for interval in chain]
        status = min(levels, key=store_reads.LEVEL_ORDER.__getitem__) if len(chain) >= sustain else "OK"
        above = sum(1 for value in levels if value != "OK")
        if item not in graded:
            note = "reported, not graded"
        elif pct is not None and pct > 100:
            note = "not graded: the class waited longer than the DB time of the interval (the views count other sessions)"
        elif first["db_ms"] < min_db_seconds * 1000:
            note = f"not graded: under {min_db_seconds:g}s of DB time in the interval"
        else:
            note = f"sustained {above} of {sustain}"
        used = reads[:len(chain) + 1]
        oldest_first = list(reversed(used))
        ids = [value for read in oldest_first for value in (read["classes"].get(item, {}).get("id"), read["db_id"])
               if value is not None]
        rows.append(_row(item, None if pct is None else f"{pct:.1f}", status, (
            f"wait_class={item[len(PREFIX):]}, share_of_db_time_pct={'n/a' if pct is None else f'{pct:.1f}'}, "
            f"waited_ms={first['classes'][item]:.0f}, db_time_ms={first['db_ms']:.0f}, "
            f"interval_seconds={first['seconds']:.0f}, interval_clock=collected_at, {note}, "
            f"counters_since={reads[0]['since'] or 'unknown'}, {limits}, "
            + store_reads.cite(SOURCE, ids, [read["at"] for read in oldest_first]))))
    return rows or nothing("OK", "no wait class is in both of the two newest reads")


if __name__ == "__main__":
    print(store_reads.answer(evaluate, os.environ))
