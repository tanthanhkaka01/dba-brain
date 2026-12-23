"""A live I/O latency sample is CRITICAL only when the samples before it were too (2.7.0.39).

``080_sqlserver_io_latency_interval.sql`` reads the file stats twice, ten seconds apart, every five minutes, and grades
that sample on as few as 20 I/Os. Ten seconds are a moment: in the week to 2026-12-22 seven servers were CRITICAL sixteen
times, one of them on 29 log writes, and not once twice running. The operator's item: *disk latency is critical only
when it lasts, and on enough I/Os to matter; a single burst is shown, not graded critical*.

A **grader** (docs/04): the SQL's rows come in ``DBABRAIN_READING`` and this metric's own earlier rows in
``DBABRAIN_STORE_READS``, as its ``store_reads`` declare. Each row keeps the grade of its own ten seconds in its message
(``sample_level``) - the next run reads that, never the grade made here from it - and its status is:

* the lowest level of the newest ``SUSTAIN_SAMPLES`` samples of its item, or ``BURST_AT_MOST`` where that is lower than
  the sample's own: a burst is said, and held to that;
* so with fewer samples than that - a first run, a store that did not answer (``sustained_state``) - whether it lasts is
  not known, and it is held to the same.

``SUSTAIN_SAMPLES`` and ``BURST_AT_MOST`` are the metric's (``collector_env``). One not stated is refused by its name.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from dbabrain.lib import store_reads
from dbabrain.lib.store_reads import GRADER_READING_ENV as READING_ENV

SAMPLES_ENV, BURST_ENV = "SUSTAIN_SAMPLES", "BURST_AT_MOST"
_ORDER = store_reads.LEVEL_ORDER


def _settings(environ: dict[str, str]) -> tuple[int, str]:
    samples, burst = store_reads.number(environ.get(SAMPLES_ENV)), str(environ.get(BURST_ENV) or "").upper()
    if samples is None or samples < 1:
        raise ValueError(f"{SAMPLES_ENV} is not stated in the metric's collector_env: how long a latency must last is not known")
    if burst not in _ORDER:
        raise ValueError(f"{BURST_ENV} is not stated in the metric's collector_env as one of {', '.join(_ORDER)}")
    return int(samples), burst


def grade(reading: dict[str, Any], handover: dict[str, Any], environ: dict[str, str]) -> list[dict[str, Any]]:
    samples, burst = _settings(environ)
    earlier = [read.get("items") or {} for read in handover.get("reads") or []][:samples - 1]
    unread = "" if handover.get("state") in ("ok", "none") else str(handover.get("error") or "no reason given")
    rows = [dict(row) for row in reading.get("rows") or [] if isinstance(row, dict)]
    for row in rows:
        level = str(row.get("status") or "").upper()
        if level not in _ORDER:
            continue        # LOGGING, NO_DATA: this sample graded nothing.
        before = [str((items.get(row.get("metric_item")) or {}).get("sample_level") or "").upper() for items in earlier]
        held = [level]
        for value in before:
            if value not in _ORDER:
                break
            held.append(value)
        lasting = min(held, key=_ORDER.__getitem__) if len(held) >= samples else "OK"
        row["status"] = max(lasting, min(level, burst, key=_ORDER.__getitem__), key=_ORDER.__getitem__)
        row["message"] = store_reads.set_pairs(str(row.get("message") or ""), {
            "sample_level": level,
            "sustained": f"{sum(1 for value in held if _ORDER[value] >= max(_ORDER[level], 1))} of {samples}",
            "sustained_state": f"store_error: {unread}".replace(",", ";")[:300] if unread else None})
    return rows


def main() -> int:
    raw = os.environ.get(READING_ENV, "")
    try:
        reading = json.loads(raw) if raw else {}
        rows = grade(reading if isinstance(reading, dict) else {}, store_reads.handover(os.environ), dict(os.environ))
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
