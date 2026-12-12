"""OS_DISK_LATENCY_INTERVAL - how long each disk took per read and per write between two reads of its totals (2.1.0).

A ``store`` collector (plan audits/20261211_plan_metrics_read_from_the_store.md): it runs on the dbabrain
node, reaches no host and no database, and reads only what the catalog hands it - ``DBABRAIN_STORE_READS``,
the newest reads of ``OS_DISK_COUNTERS`` (each disk's reads, writes and the milliseconds they took since boot,
stored ungraded every 15 minutes) - and its thresholds in its environment. ``OS_DISK_LATENCY`` is two
seconds once an hour; this is the whole interval, every interval, reads and writes apart: a log volume's
slow writes hide in a read-heavy average.

What makes a pair honest is the host's own clock and the counters' own boot, never the node's: the
interval is ``counter_clock_s`` (the host's up time when it read the totals), ``counters_since`` (the boot
the totals count from) must be the same in both reads, and a total that went down is a reset - unless the
source states the count as ``count_bits`` wide (Windows' 32-bit I/O counts), where a lower count with the
same boot is one turn of the counter.

Graded per disk and kind (``<disk> read``, ``<disk> write``), value the milliseconds per I/O over the newest
interval: WARNING at ``DISK_AWAIT_WARN_MS`` (20 - Zabbix's line; Microsoft calls 10-15 ms sustained a SQL
Server I/O bottleneck), CRITICAL at ``DISK_AWAIT_CRIT_MS`` (50), once the interval held ``DISK_MIN_IOS`` I/Os
of that kind - a few slow I/Os on an idle disk are not a finding - and only when ``SUSTAIN_INTERVALS``
intervals in a row reached it. Every other outcome is a row too: the first read, a reset, a pair too far
apart, the newest read not this pass's, a store that could not answer. A graded row names the stored rows
it was made from (``source_metric``, ``source_ids``, ``source_at``); the engine refuses an id it did not
hand over.

Runs by hand: ``DBABRAIN_STORE_READS='{"state": "ok", "reads": [...]}' python os_disk_latency_interval.py``.
"""

from __future__ import annotations

import os

from dbabrain.lib import store_reads

SOURCE = "OS_DISK_COUNTERS"
KINDS = (("read", "reads_total", "read_ms_total"), ("write", "writes_total", "write_ms_total"))


def _disks(entry: dict) -> dict[str, dict]:
    """One read's disks: ``{disk: {at, id, since, clock, bits, reads_total, ...}}`` - a disk missing a total is left out."""
    found: dict[str, dict] = {}
    for disk, fields in (entry.get("items") or {}).items():
        totals = {name: store_reads.number(fields.get(name))
                  for _kind, count, ms in KINDS for name in (count, ms)}
        if None in totals.values():
            continue
        bits = store_reads.number(fields.get("count_bits"))
        found[disk] = {"at": str(entry.get("collected_at") or ""), "id": str(fields.get("result_id")),
                       "since": str(fields.get("counters_since") or ""), "boot": str(fields.get("boot_id") or "").replace("unknown", ""),
                       "clock": store_reads.number(fields.get("counter_clock_s")),
                       "bits": int(bits) if bits else None, **totals}
    return found


def _interval(newer: dict, older: dict, max_seconds: float) -> dict:
    """One disk's pair differenced - or why it cannot honestly be."""
    known = "" not in (newer["since"], older["since"]) and "unknown" not in (newer["since"], older["since"])
    # boot_id (Linux) names the boot itself; counters_since is the wall clock less the up time and moves when
    # the clock is set back (the worker's, a minute every day) - it decides only where a read has no boot_id.
    booted = newer["boot"] != older["boot"] if newer["boot"] and older["boot"] else newer["since"] != older["since"]
    if known and booted:
        return {"refused": f"counters reset (the host booted at {newer['since']} between the reads) - not graded, "
                           "the next read pairs with this one"}
    if newer["clock"] is not None and older["clock"] is not None:
        seconds, clock = newer["clock"] - older["clock"], "counters"
    else:
        # No host clock in a read: the stored moments are what is left to time it by, and it says so.
        start, end = store_reads.epoch(older["at"]), store_reads.epoch(newer["at"])
        seconds, clock = (end - start if start is not None and end is not None else 0.0), "collected_at"
    if seconds <= 0:
        return {"refused": "the host's clock did not move between the reads - not graded"}
    if seconds > max_seconds:
        return {"refused": f"previous read {seconds:.0f}s ago - not graded (MAX_PAIR_SECONDS {max_seconds:g})"}
    moved: dict[str, float] = {}
    for _kind, count, ms in KINDS:
        # A wrap is one turn of the counter only when the same boot is known; else a lower count is a reset.
        ios = store_reads.counter_delta(newer[count], older[count], bits=newer["bits"] if known else None)
        spent = store_reads.counter_delta(newer[ms], older[ms])
        if ios is None or spent is None:
            return {"refused": "a total went down between the reads (the device was reset or attached again) - "
                               "not graded, the next read pairs with this one"}
        moved[count], moved[ms] = ios, spent
    return {"seconds": seconds, "clock": clock, **moved}


def evaluate(handover: dict, env: dict | None = None) -> list[dict]:
    """The rows for one hand-over - pure, so a test holds each outcome without a process."""
    env = os.environ if env is None else env
    warn = store_reads.setting(env, "DISK_AWAIT_WARN_MS", 20)
    crit = store_reads.setting(env, "DISK_AWAIT_CRIT_MS", 50)
    min_ios = store_reads.setting(env, "DISK_MIN_IOS", 100)
    sustain = max(1, int(store_reads.setting(env, "SUSTAIN_INTERVALS", 2)))
    max_seconds = store_reads.setting(env, "MAX_PAIR_SECONDS", 2700)
    fresh = store_reads.setting(env, "FRESH_READ_SECONDS", 600)
    limits = f"warn_ms={warn:g}, crit_ms={crit:g}, min_ios={min_ios:g}, sustain_intervals={sustain}"
    if str(handover.get("state") or "") == "store_error":
        return [store_reads.row("disks", None, "ms", "UNKNOWN", f"store could not answer: {handover.get('error') or 'no reason given'} - "
                                               f"nothing graded, {limits}")]
    reads = [_disks(entry) for entry in handover.get("reads") or []]
    reads = [read for read in reads if read]
    if len(reads) < 2:
        return [store_reads.row("disks", None, "ms", "OK", f"first read - nothing to pair yet ({len(reads)} usable read(s) of "
                                          f"{SOURCE} handed over), {limits}")]
    age = store_reads.newest_age_seconds(handover)
    if age is not None and age > fresh:
        return [store_reads.row("disks", None, "ms", "OK", f"the newest read of {SOURCE} is {age:.0f}s old - this pass's read is not "
                                          f"in the store, so the last interval is not graded again "
                                          f"(FRESH_READ_SECONDS {fresh:g}), {limits}")]

    def level(ms: float) -> str:
        return "CRITICAL" if ms >= crit else "WARNING" if ms >= warn else "OK"

    rows: list[dict] = []
    for disk in sorted(reads[0]):
        chain = [reads[0][disk]]
        for older in reads[1:]:
            if disk not in older:
                break
            chain.append(older[disk])
        if len(chain) < 2:
            rows += [store_reads.row(f"{disk} {kind}", None, "ms", "OK", f"first read of {disk} - nothing to pair yet, {limits}")
                     for kind, _count, _ms in KINDS]
            continue
        first = _interval(chain[0], chain[1], max_seconds)
        if "refused" in first:
            rows += [store_reads.row(f"{disk} {kind}", None, "ms", "OK", f"{first['refused']}, {limits}") for kind, _count, _ms in KINDS]
            continue
        intervals = [first]
        for newer, older in zip(chain[1:], chain[2:]):
            if len(intervals) >= sustain:
                break
            found = _interval(newer, older, max_seconds)
            if "refused" in found:
                break
            intervals.append(found)
        used = list(reversed(chain[:len(intervals) + 1]))
        sources = store_reads.cite(SOURCE, [read["id"] for read in used], [read["at"] for read in used])
        for kind, count, ms in KINDS:
            levels = [level(item[ms] / item[count]) if item[count] >= min_ios else "OK" for item in intervals]
            # Sustained: the level every one of the newest SUSTAIN_INTERVALS intervals reached; fewer
            # intervals than that grade nothing above OK - one slow quarter is a spike, not a finding.
            status = min(levels, key=store_reads.LEVEL_ORDER.__getitem__) if len(intervals) >= sustain else "OK"
            above = sum(1 for value in levels if value != "OK")
            ios, spent, seconds = first[count], first[ms], first["seconds"]
            if ios <= 0:
                rows.append(store_reads.row(f"{disk} {kind}", None, "ms", "OK",
                                 f"no {kind}s in {seconds:.0f}s - nothing to time, interval_seconds={seconds:.0f}, "
                                 f"{limits}, {sources}"))
                continue
            per_io = spent / ios
            graded = "" if ios >= min_ios else f" (fewer than {min_ios:g} {kind}s - not graded)"
            rows.append(store_reads.row(
                f"{disk} {kind}", f"{per_io:.2f}", "ms", status,
                f"{kind} {per_io:.1f} ms per I/O over {seconds:.0f}s{graded}, sustained {above} of {sustain}, "
                f"ms_per_io={per_io:.2f}, ios_in_interval={ios:.0f}, ms_in_interval={spent:.0f}, "
                f"iops={ios / seconds:.1f}, interval_seconds={seconds:.0f}, interval_clock={first['clock']}, "
                f"counters_since={chain[0]['since']}, {limits}, {sources}"))
    return rows


if __name__ == "__main__":
    print(store_reads.answer(evaluate, os.environ))
