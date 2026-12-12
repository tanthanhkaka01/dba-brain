"""OS_NETWORK_INTERVAL - each interface's errors, drops and load between two reads of its totals (2.1.0).

A ``store`` collector (plan audits/20261211_plan_metrics_read_from_the_store.md): it runs on the dbabrain
node, reaches no host and no database, and reads only what the catalog hands it - ``DBABRAIN_STORE_READS``,
the newest reads of ``OS_NETWORK_COUNTERS`` (each interface's packet, error, drop and byte totals and its
link speed, stored ungraded every 15 minutes) - and its thresholds in its environment. ``OS_NETWORK`` grades
a one-second sample once an hour; this is the whole interval, every interval.

What makes a pair honest is the host's own clock and the counters' own boot, never the node's: the
interval is ``counter_clock_s`` (the host's up time when it read the totals), ``counters_since`` must be the
same in both reads, and a total that went down is a reset (an interface re-created starts from zero).

Four rows per interface, each graded on its own:

* ``<if> errors`` - receive + send errors as % of the packets the interval moved: WARNING at
  ``NET_ERROR_WARN_PCT`` (1 - awesome-prometheus-alerts and the node_exporter mixin), once the interval
  moved ``NET_MIN_PACKETS``, held ``SUSTAIN_INTERVALS`` intervals in a row;
* ``<if> drops`` - packets dropped (discarded) as % of the packets moved, ``NET_DROP_WARN_PCT``, the same way;
* ``<if> utilisation`` - the busier direction's bits per second as % of the link speed: WARNING at
  ``NET_UTIL_WARN_PCT`` (90), sustained; a link that reports no speed (a virtual NIC) is said, not graded;
* ``<if> speed`` - the link speed against the previous read's: lower is ``NET_SPEED_LOWER_STATUS``
  (WARNING) - a link that renegotiated down (a bad cable, a port forced to 100 Mb/s) halves what the
  database can send, with no error counted anywhere. Two reads, no sustain: the drop itself is the news.

Every other outcome is a row too: the first read, a reset, a pair too far apart, the newest read not this
pass's, a store that could not answer. A graded row names the stored rows it was made from.

Runs by hand: ``DBABRAIN_STORE_READS='{"state": "ok", "reads": [...]}' python os_network_interval.py``.
"""

from __future__ import annotations

import os

from dbabrain.lib import store_reads

SOURCE = "OS_NETWORK_COUNTERS"
TOTALS = ("rx_packets_total", "tx_packets_total", "rx_errors_total", "tx_errors_total", "rx_dropped_total",
          "tx_dropped_total", "rx_bytes_total", "tx_bytes_total")
SPEED_STATUSES = ("LOGGING", "WARNING", "ERROR", "CRITICAL")


def _interfaces(entry: dict) -> dict[str, dict]:
    """One read's interfaces - one missing a total is left out."""
    found: dict[str, dict] = {}
    for name, fields in (entry.get("items") or {}).items():
        totals = {total: store_reads.number(fields.get(total)) for total in TOTALS}
        if None in totals.values():
            continue
        found[name] = {"at": str(entry.get("collected_at") or ""), "id": str(fields.get("result_id")),
                       "since": str(fields.get("counters_since") or ""), "boot": str(fields.get("boot_id") or "").replace("unknown", ""),
                       "clock": store_reads.number(fields.get("counter_clock_s")),
                       "speed": store_reads.number(fields.get("speed_mbps")), **totals}
    return found


def _interval(newer: dict, older: dict, max_seconds: float) -> dict:
    """One interface's pair differenced - or why it cannot honestly be."""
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
        start, end = store_reads.epoch(older["at"]), store_reads.epoch(newer["at"])
        seconds, clock = (end - start if start is not None and end is not None else 0.0), "collected_at"
    if seconds <= 0:
        return {"refused": "the host's clock did not move between the reads - not graded"}
    if seconds > max_seconds:
        return {"refused": f"previous read {seconds:.0f}s ago - not graded (MAX_PAIR_SECONDS {max_seconds:g})"}
    moved = {total: store_reads.counter_delta(newer[total], older[total]) for total in TOTALS}
    if None in moved.values():
        return {"refused": "a total went down between the reads (the interface was reset or re-created) - "
                           "not graded, the next read pairs with this one"}
    packets = moved["rx_packets_total"] + moved["tx_packets_total"]
    return {"seconds": seconds, "clock": clock, "packets": packets,
            "errors": moved["rx_errors_total"] + moved["tx_errors_total"],
            "drops": moved["rx_dropped_total"] + moved["tx_dropped_total"],
            "mbps": max(moved["rx_bytes_total"], moved["tx_bytes_total"]) * 8 / 1_000_000 / seconds,
            "speed": newer["speed"] if newer["speed"] and newer["speed"] > 0 else None}


def evaluate(handover: dict, env: dict | None = None) -> list[dict]:
    """The rows for one hand-over - pure, so a test holds each outcome without a process."""
    env = os.environ if env is None else env
    error_warn = store_reads.setting(env, "NET_ERROR_WARN_PCT", 1)
    drop_warn = store_reads.setting(env, "NET_DROP_WARN_PCT", 1)
    min_packets = store_reads.setting(env, "NET_MIN_PACKETS", 1000)
    util_warn = store_reads.setting(env, "NET_UTIL_WARN_PCT", 90)
    sustain = max(1, int(store_reads.setting(env, "SUSTAIN_INTERVALS", 2)))
    max_seconds = store_reads.setting(env, "MAX_PAIR_SECONDS", 2700)
    fresh = store_reads.setting(env, "FRESH_READ_SECONDS", 600)
    word = str(env.get("NET_SPEED_LOWER_STATUS", "") or "").strip().upper()
    speed_lower = word if word in SPEED_STATUSES else "WARNING"
    limits = (f"error_warn_pct={error_warn:g}, drop_warn_pct={drop_warn:g}, min_packets={min_packets:g}, "
              f"util_warn_pct={util_warn:g}, sustain_intervals={sustain}")
    if str(handover.get("state") or "") == "store_error":
        return [store_reads.row("network", None, "%", "UNKNOWN", f"store could not answer: "
                     f"{handover.get('error') or 'no reason given'} - nothing graded, {limits}")]
    reads = [read for read in (_interfaces(entry) for entry in handover.get("reads") or []) if read]
    if len(reads) < 2:
        return [store_reads.row("network", None, "%", "OK", f"first read - nothing to pair yet ({len(reads)} usable read(s) "
                                                 f"of {SOURCE} handed over), {limits}")]
    age = store_reads.newest_age_seconds(handover)
    if age is not None and age > fresh:
        return [store_reads.row("network", None, "%", "OK", f"the newest read of {SOURCE} is {age:.0f}s old - this pass's read "
                                                 f"is not in the store, so the last interval is not graded again "
                                                 f"(FRESH_READ_SECONDS {fresh:g}), {limits}")]
    rows: list[dict] = []
    for name in sorted(reads[0]):
        chain = [reads[0][name]]
        for older in reads[1:]:
            if name not in older:
                break
            chain.append(older[name])
        if len(chain) < 2:
            rows.append(store_reads.row(f"{name} errors", None, "%", "OK", f"first read of {name} - nothing to pair yet, {limits}"))
            continue
        rows.append(_speed_row(name, chain[0], chain[1], speed_lower))
        first = _interval(chain[0], chain[1], max_seconds)
        if "refused" in first:
            rows += [store_reads.row(f"{name} {kind}", None, "%", "OK", f"{first['refused']}, {limits}")
                     for kind in ("errors", "drops", "utilisation")]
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
        span = (f"interval_seconds={first['seconds']:.0f}, interval_clock={first['clock']}, "
                f"counters_since={chain[0]['since']}")

        def share(item: dict, what: str) -> float:
            return item[what] * 100 / item["packets"] if item["packets"] > 0 else 0.0

        def sustained(levels: list[str]) -> tuple[str, int]:
            # The level every one of the newest SUSTAIN_INTERVALS intervals reached; fewer intervals than that
            # grade nothing above OK - one bad quarter is a spike, not a finding.
            status = min(levels, key=store_reads.LEVEL_ORDER.__getitem__) if len(intervals) >= sustain else "OK"
            return status, sum(1 for value in levels if value != "OK")

        for what, warn in (("errors", error_warn), ("drops", drop_warn)):
            levels = ["WARNING" if item["packets"] >= min_packets and share(item, what) >= warn else "OK"
                      for item in intervals]
            status, above = sustained(levels)
            pct = share(first, what)
            graded = "" if first["packets"] >= min_packets else f" (fewer than {min_packets:g} packets - not graded)"
            rows.append(store_reads.row(f"{name} {what}", f"{pct:.3f}", "%", status,
                             f"{what} {first[what]:.0f} of {first['packets']:.0f} packets ({pct:.2f}%){graded}, "
                             f"sustained {above} of {sustain}, {what}_in_interval={first[what]:.0f}, "
                             f"packets_in_interval={first['packets']:.0f}, {span}, {limits}, {sources}"))
        if first["speed"] is None:
            rows.append(store_reads.row(f"{name} utilisation", None, "%", "OK",
                             f"the link reports no speed (a virtual NIC) - utilisation not graded, busier direction "
                             f"{first['mbps']:.1f} Mbps, mbps={first['mbps']:.2f}, {span}, {limits}, {sources}"))
            continue
        levels = ["WARNING" if item["speed"] and item["mbps"] * 100 / item["speed"] >= util_warn else "OK"
                  for item in intervals]
        status, above = sustained(levels)
        pct = first["mbps"] * 100 / first["speed"]
        rows.append(store_reads.row(f"{name} utilisation", f"{pct:.1f}", "%", status,
                         f"busier direction {first['mbps']:.1f} of {first['speed']:g} Mbps ({pct:.1f}%), "
                         f"sustained {above} of {sustain}, mbps={first['mbps']:.2f}, speed_mbps={first['speed']:g}, "
                         f"{span}, {limits}, {sources}"))
    return rows


def _speed_row(name: str, newer: dict, older: dict, lower_status: str) -> dict:
    """The link speed against the previous read's: lower is news, whatever the counters did."""
    sources = store_reads.cite(SOURCE, [older["id"], newer["id"]], [older["at"], newer["at"]])
    now, before = newer["speed"], older["speed"]
    if not now or now <= 0 or not before or before <= 0:
        return store_reads.row(f"{name} speed", None, "Mbps", "OK",
                    f"link speed not reported on both reads (now {now if now and now > 0 else 'unknown'}, before "
                    f"{before if before and before > 0 else 'unknown'}) - not compared, {sources}")
    if now < before:
        return store_reads.row(f"{name} speed", f"{now:g}", "Mbps", lower_status,
                    f"link speed fell from {before:g} to {now:g} Mbps since the last read, speed_mbps={now:g}, "
                    f"previous_speed_mbps={before:g}, {sources}")
    return store_reads.row(f"{name} speed", f"{now:g}", "Mbps", "OK",
                f"link speed {now:g} Mbps (last read {before:g}), speed_mbps={now:g}, previous_speed_mbps={before:g}, "
                f"{sources}")


if __name__ == "__main__":
    print(store_reads.answer(evaluate, os.environ))
