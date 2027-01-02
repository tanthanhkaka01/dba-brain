"""What a ``store`` collector and the code that reads its rows share (2.1.0).

A ``store`` collector (``dbabrain/metrics/collectors/store/``) is a Python file the node runs with its own
interpreter: it is handed earlier results of dbabrain's store in ``DBABRAIN_STORE_READS`` and prints its rows
(docs/04, *Store reads*). Each file keeps
what it compares and grades; what every one of them needs - reading the hand-over, a number from its
environment, a stored moment - is here once (R11), and so are the units an inventory's rows are written in,
which the reports read back (``reports.protection``).

Values and rules only (R06/R07): the file reads its own environment and prints.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

#: The variable the engine hands the reads over in - ``metrics.collector.STORE_READS_ENV`` says the same.
HANDOVER_ENV = "DBABRAIN_STORE_READS"
#: The variable a grader reads its hand-over from (one JSON value) - the collector sets it, each grader reads it;
#: defined once here, where both already import from (tests/tree/test_no_duplicate_definitions.py).
GRADER_READING_ENV = "DBABRAIN_READING"

#: The units an inventory's rows are written in beside its items - the words of its output contract.
UNREADABLE_UNIT = "unreadable"   # a section that could not be read; its item names the section
SUMMARY_UNIT = "summary"         # what the read was made with, or what a store metric compared
SECTIONS_ITEM = "sections"       # the summary row that says what a read is made of: for the comparison, not for a reader
CHANGE_UNIT = "change"           # a change between two reads (the _CHANGE store metrics)
#: What a read-latency store metric's rows are in: the interval's I/O time over its reads.
MS_PER_READ_UNIT = "ms_per_read"

#: The cumulative totals every engine's file-statistics rows carry in their message, in SQL Server's names
#: (``sys.dm_io_virtual_file_stats``; Oracle's ``v$filestat`` and PostgreSQL's ``pg_stat_io`` are written in the
#: same words, the stall in milliseconds) - what a read-latency store metric differences between two reads.
FILE_IO_TOTALS = ("reads", "io_stall_read_ms", "writes", "io_stall_write_ms")


def handover(environ: Mapping[str, str]) -> dict[str, Any]:
    """The hand-over in ``environ``; a missing or broken one is ``store_error`` with its reason, never empty."""
    raw = environ.get(HANDOVER_ENV, "")
    if not raw:
        return {"state": "store_error", "error": f"{HANDOVER_ENV} is not set"}
    try:
        value = json.loads(raw)
    except ValueError as exc:
        return {"state": "store_error", "error": f"{HANDOVER_ENV} is not JSON: {exc}"}
    return value if isinstance(value, dict) else {"state": "store_error", "error": f"{HANDOVER_ENV} is not an object"}


def answer(evaluate: Callable[[dict[str, Any]], list[dict[str, Any]]], environ: Mapping[str, str]) -> str:
    """What a store collector prints: its rows for the hand-over in ``environ``, as JSON."""
    return json.dumps(evaluate(handover(environ)))


def graded(grade: Callable[[dict[str, Any], dict[str, Any], dict[str, str]], list[dict[str, Any]]],
           environ: Mapping[str, str]) -> tuple[str, int]:
    """What a grader of the backup catalog prints and its exit code: its rows as JSON and 0, or why the reading in
    ``environ`` cannot be read and 2 - a broken reading is never graded as an empty one."""
    try:
        reading = json.loads(environ.get(GRADER_READING_ENV, "") or "{}")
    except ValueError as exc:
        return f"{GRADER_READING_ENV} is not JSON: {exc}", 2
    return json.dumps(grade(reading if isinstance(reading, dict) else {}, handover(environ), dict(environ))), 0


def setting(env: Mapping[str, str], name: str, fallback: float) -> float:
    """A number from the collector's environment, else the file's own ``fallback``.

    The catalog states the same number in ``collector_env``
    (tests/metrics/test_a_metrics_thresholds_are_stated_in_its_definition.py), so a run by hand grades alike.
    """
    try:
        return float(env.get(name, "") or fallback)
    except (TypeError, ValueError):
        return float(fallback)


def epoch(text: object) -> float | None:
    """A stored moment (``...Z``) in seconds, or ``None``."""
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def number(value: object) -> float | None:
    """A handed-over value as a number, or ``None`` when it is missing or no number (never 0)."""
    try:
        return None if value in (None, "") else float(str(value))
    except ValueError:
        return None


def counter_delta(newer: float, older: float, *, bits: int | None = None) -> float | None:
    """How far a cumulative counter moved between two reads, or ``None`` when it went down.

    A total that went down is a reset - the caller refuses the pair rather than reading the new total as
    a burst of work. A counter its source states as ``bits`` wide (Windows' 32-bit perf counts) wraps
    instead: a lower value is one turn of the counter, so the pair is ``newer + 2**bits - older`` - honest
    only when the caller has already held the counters' own clock (``counters_since``) the same.
    """
    moved = newer - older
    if moved >= 0:
        return moved
    if bits:
        return newer + float(2 ** bits) - older
    return None


def newest_age_seconds(handover: Mapping[str, Any]) -> float | None:
    """How old the newest handed read is at ``as_of`` - ``None`` when either moment is not there.

    A store metric runs in the pass its source ran; when the source's read of this pass failed (a failed
    read is never handed over) the newest read is the previous pass's, and grading it again would tell the
    same interval twice.
    """
    reads = handover.get("reads") or []
    newest = epoch(reads[0].get("collected_at")) if reads else None
    now = epoch(handover.get("as_of"))
    return None if newest is None or now is None else now - newest


def cite(metric_code: str, ids: list[object], moments: list[str]) -> str:
    """The pairs a row made from stored results names its sources by.

    ``source_metric=<CODE>, source_ids=<id>|<id>, source_at=<t>|<t>`` - ``|`` between values, because
    ``,`` ends a field in the parser the pages and the engine read them back with.
    """
    return (f"source_metric={metric_code}, source_ids={'|'.join(str(value) for value in ids)}, "
            f"source_at={'|'.join(moments)}")


#: The graded levels an interval reaches, lowest first: a sustained level is the lowest of the intervals held.
LEVEL_ORDER = {"OK": 0, "WARNING": 1, "CRITICAL": 2}


def row(item: str, value: object, unit: str, status: str, message: str) -> dict[str, Any]:
    """One row in the five columns every collector answers (``NORMALIZED_RESULT_FIELDS``)."""
    return {"metric_item": item, "metric_value": value, "metric_unit": unit, "status": status, "message": message}


def sustained_text(above: int, sustain: int, levels: list[str]) -> str:
    """``sustained 1 of 2, sample_level=CRITICAL``: how many of the intervals held reached a limit, and the grade of the newest
    (``levels``, newest first) by itself where that is above OK.

    A metric that alerts only on what lasts stores one interval at 100 % CPU as OK, and its row then said nowhere that the
    figure was over a limit. The pages read it from here (:mod:`dbabrain.lib.alert_history`)."""
    newest = levels[0] if levels else "OK"
    return f"sustained {above} of {sustain}" + (f", sample_level={newest}" if newest != "OK" else "")


_PAIR_RE = r"(,\s*)?\b{name}=[^,]*"


def set_pair(message: str, name: str, value: object) -> str:
    """``message`` with ``name=value`` in place of its own, or added at the end."""
    stripped = re.sub(_PAIR_RE.format(name=re.escape(name)), "", message, flags=re.IGNORECASE).strip().lstrip(",").strip()
    return f"{stripped}, {name}={value}" if stripped else f"{name}={value}"


def set_pairs(message: str, pairs: Mapping[str, object]) -> str:
    """:func:`set_pair` for each of ``pairs`` that has a value; one that is ``None`` is not written."""
    for name, value in pairs.items():
        if value is not None:
            message = set_pair(message, name, value)
    return message


#: The status words a store metric's ``collector_env`` may report an event at (a change, a broken job); any
#: other word is no level - the file does not report that kind (``NONE`` says so on purpose).
EVENT_STATUSES = frozenset({"LOGGING", "WARNING", "ERROR", "CRITICAL"})
