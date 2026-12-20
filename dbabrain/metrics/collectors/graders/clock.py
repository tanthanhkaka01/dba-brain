"""INSTANCE_CLOCK and OS_CLOCK graded - how far a server's clock is from the reference time (2.1.0, 1.505).

The operator, 2026-12-04, after Hyper-V set the worker 192.0.2.115 back 58 s every day at 12:00Z:
*from 2.1 dbabrain checks the server time of every instance, and there must be one reference time to
judge which instances run on the wrong time (in dbabrain's time zone).* Decided the same day: once an
hour, stored and on the report, WARNING at 5 s and CRITICAL at 60 s (``collector_env``
``CLOCK_WARNING_SECONDS`` / ``CLOCK_CRITICAL_SECONDS``), a time zone other than dbabrain's is information only.

A **grader** (catalog ``grader``, R58): the clock SQL or OS script reads the server's time, and only after it
answered does this node know the window it was read in. So this file runs on the node once the reading is
back, and is handed in ``DBABRAIN_READING`` what the catalog's ``node_reads`` declare::

    {"rows": [{"server_utc" | "server_local", "utc_offset_minutes", "time_zone"}],
     "window": {"sent_at", "received_at", "around": "statement" | "call"},
     "reference": {"servers": [...], "answer": {"server", "offset_seconds", "round_trip_seconds"} | {"error", "tried"}},
     "display_zone": "Asia/Ho_Chi_Minh"}

**The reference is never this node's clock** - that was the clock that went wrong. ``metric-batch`` times
the item on this node and asks the reference NTP servers this node's offset; then::

    server - reference = (server_utc - midpoint) - node_offset

where ``node_offset`` is what to add to this node's clock to read the reference. Half the window plus half
the NTP round trip is the uncertainty: a difference inside it is "within", never drift. A window around a
whole call (an OS script's remote session, the 8i bridge's login and statement) is seconds wide, and the
host read its clock somewhere inside: what is graded is what is left beyond it.

**Oracle 8i** has SYSDATE only - ``server_local``, no zone. It is read in the zone the host's own OS reported
last: INSTANCE_CLOCK's ``store_reads`` hand this file the newest ``OS_CLOCK`` ``time_zone`` row of the same
server, and the rows made with it name it (``source_metric``, ``source_ids``, ``source_at``). With none, the
row says the zone is not known - never a guess.

Runs by hand: ``DBABRAIN_READING='{"rows": [...], "window": {...}, ...}' python clock.py``.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from typing import Any

from dbabrain.lib import store_reads
from dbabrain.lib import timezone as display_clock

#: The variable the engine hands the reading over in - ``metrics.collector.GRADER_READING_ENV`` says the same.
from dbabrain.lib.store_reads import GRADER_READING_ENV as READING_ENV  # noqa: E402
#: The two items a clock reading writes.
OFFSET_ITEM = "clock_offset"
ZONE_ITEM = "time_zone"


def parse_utc(value: Any) -> datetime | None:
    """A server's UTC time as the clock SQL writes it (``YYYY-MM-DD HH:MM:SS[.ffffff]``, no zone, or ISO
    with one) - ``None`` when it is not a time."""
    if isinstance(value, datetime):
        moment = value
    else:
        text = str(value or "").strip().replace("T", " ")
        if not text:
            return None
        if text.endswith("Z"):
            text = text[:-1]
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            return None
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)


def _offset_text(minutes: int) -> str:
    sign = "+" if minutes >= 0 else "-"
    return f"{sign}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"


def _wall(epoch: float, display_offset_minutes: int) -> str:
    zone = timezone(timedelta(minutes=display_offset_minutes))
    return datetime.fromtimestamp(epoch, tz=zone).strftime("%Y-%m-%d %H:%M:%S") + " " + _offset_text(display_offset_minutes)


def _signed(seconds: float) -> str:
    return f"{seconds:+.3f} s"


def grade(
    *,
    server_utc: Any,
    sent_at: float | None,
    received_at: float | None,
    reference: dict[str, Any] | None,
    reference_named: bool,
    utc_offset_minutes: Any,
    time_zone: str,
    warning_seconds: float,
    critical_seconds: float,
    display_offset_minutes: int,
    display_zone: str,
    beyond_uncertainty: bool = False,
) -> list[dict[str, Any]]:
    """The two rows of one clock reading: its offset from the reference, and its time zone.

    ``beyond_uncertainty`` grades what is left of the difference past the reading's uncertainty: a reading
    timed around a whole remote call (an OS script, the 8i bridge's login and statement) is seconds wide,
    and the moment the host read its clock can be anywhere inside - a host graded WARNING must be 5 s off
    even at the far edge of that window."""
    rows: list[dict[str, Any]] = []
    server = parse_utc(server_utc)
    if server is None or sent_at is None or received_at is None:
        rows.append({"metric_item": OFFSET_ITEM, "metric_value": None, "metric_unit": "seconds", "status": "NO_DATA",
                     "message": f"The server's time could not be read (got {str(server_utc)[:60]!r})."})
    else:
        midpoint = (float(sent_at) + float(received_at)) / 2
        statement_half = max(float(received_at) - float(sent_at), 0.0) / 2
        against_node = server.timestamp() - midpoint
        answered = isinstance(reference, dict) and reference.get("offset_seconds") is not None
        if answered:
            node_offset = float(reference["offset_seconds"])
            uncertainty = statement_half + float(reference.get("round_trip_seconds") or 0.0) / 2
            difference = against_node - node_offset
            size = abs(difference)
            judged = max(size - uncertainty, 0.0) if beyond_uncertainty else size
            status = ("CRITICAL" if judged >= critical_seconds else
                      "WARNING" if judged >= warning_seconds else "OK")
            said = ("within the reading's uncertainty" if size <= uncertainty else
                    f"{size:.3f} s {'ahead of' if difference > 0 else 'behind'} the reference")
            message = (f"reference {_wall(midpoint + node_offset, display_offset_minutes)} ({reference.get('server')}), "
                       f"server {_wall(server.timestamp(), display_offset_minutes)}: {_signed(difference)}, {said} "
                       f"(+/- {uncertainty:.3f} s; WARNING at {warning_seconds:g} s, CRITICAL at {critical_seconds:g} s"
                       f"{' beyond that' if beyond_uncertainty else ''}). "
                       f"This node's own clock is {_node_side(node_offset)} the reference.")
            rows.append({"metric_item": OFFSET_ITEM, "metric_value": f"{difference:.3f}", "metric_unit": "seconds",
                         "status": status, "message": message})
        else:
            # Not configured is a state; a reference that did not answer is said, and neither grades
            # the instance against this node's clock - the clock that went wrong on 2026-12-03.
            why = ("no clock reference configured (config.json clock.reference)" if not reference_named else
                   f"no reference server answered: {_tried(reference)}")
            rows.append({"metric_item": OFFSET_ITEM, "metric_value": f"{against_node:.3f}", "metric_unit": "seconds",
                         "status": "LOGGING",
                         "message": (f"{why} - against this node's own clock the server is {_signed(against_node)} "
                                     f"(+/- {statement_half:.3f} s); not graded: this node's clock is not a reference.")})
    rows.append(_zone_row(utc_offset_minutes, time_zone, display_offset_minutes, display_zone))
    return rows


def _node_side(node_offset: float) -> str:
    """``node_offset`` is what to ADD to this node's clock to read the reference: a negative one is a
    node ahead of it."""
    if abs(node_offset) < 0.0005:
        return "on"
    return f"{abs(node_offset):.3f} s {'ahead of' if node_offset < 0 else 'behind'}"


def _tried(reference: dict[str, Any] | None) -> str:
    tried = (reference or {}).get("tried") or []
    return "; ".join(f"{one.get('server')}: {one.get('error')}" for one in tried[:3]) or str((reference or {}).get("error") or "")


def _zone_row(utc_offset_minutes: Any, time_zone: str, display_offset_minutes: int, display_zone: str) -> dict[str, Any]:
    """Information only (the operator, 2026-12-04: *a wrong time zone is INFO only*): a server kept on
    UTC on purpose is normal. LOGGING, the status that is stored and shown and never alerts."""
    try:
        minutes = int(round(float(utc_offset_minutes)))
    except (TypeError, ValueError):
        return {"metric_item": ZONE_ITEM, "metric_value": None, "metric_unit": "minutes", "status": "LOGGING",
                "message": f"The server's UTC offset could not be read (zone {time_zone or 'unknown'})."}
    same = minutes == int(display_offset_minutes)
    named = f" ({time_zone})" if str(time_zone or "").strip() else ""
    return {"metric_item": ZONE_ITEM, "metric_value": str(minutes), "metric_unit": "minutes",
            "status": "OK" if same else "LOGGING",
            "message": (f"server zone {_offset_text(minutes)}{named}"
                        + ("" if same else f", dbabrain shows {_offset_text(int(display_offset_minutes))} ({display_zone})")
                        + (" - the same zone." if same else " - information only."))}


def local_to_utc(value: Any, utc_offset_minutes: Any) -> str | None:
    """A local time with no zone in it (Oracle 8i's SYSDATE) as UTC text, read in ``utc_offset_minutes``
    - ``None`` when either is missing."""
    moment = parse_utc(value)
    try:
        minutes = int(round(float(utc_offset_minutes)))
    except (TypeError, ValueError):
        return None
    if moment is None:
        return None
    return (moment - timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S.%f")


def _os_zone(handover: dict[str, Any]) -> tuple[Any, str, str]:
    """The zone the host's OS said last, from the store reads handed over - ``(minutes, sources, said)``: the
    newest read's ``time_zone`` row and the pairs naming it, or ``None`` and why there is none."""
    source = str(handover.get("metric_code") or "the host's OS reading")
    if str(handover.get("state") or "") == "store_error":
        return None, "", f"the store could not answer ({handover.get('error') or 'no reason given'})"
    for read in handover.get("reads") or []:
        row = (read.get("items") or {}).get(ZONE_ITEM) or {}
        if row.get("metric_value") not in (None, ""):
            named = str(row.get("metric_code") or source)
            sources = (f"source_metric={named}, source_ids={row.get('result_id')}, "
                       f"source_at={read.get('collected_at')}")
            return row.get("metric_value"), sources, f"the host's OS zone ({named})"
    return None, "", f"no {source} time_zone on this server yet - the host's OS reading gives it"


def evaluate(reading: dict[str, Any], handover: dict[str, Any] | None = None,
             env: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """The rows for one reading - pure, so a test holds each outcome without a process."""
    env = os.environ if env is None else env
    warning = store_reads.setting(env, "CLOCK_WARNING_SECONDS", 5)
    critical = store_reads.setting(env, "CLOCK_CRITICAL_SECONDS", 60)
    declaration = str(reading.get("display_zone") or display_clock.DEFAULT_TIMEZONE)
    display_offset = display_clock.offset_minutes(display_clock.resolve(declaration))
    window = reading.get("window") or {}
    reference = reading.get("reference") or {}
    rows = reading.get("rows") or []
    if not rows:
        return [{"metric_item": OFFSET_ITEM, "metric_value": None, "metric_unit": "seconds", "status": "NO_DATA",
                 "message": "The collector handed over no reading."}]
    row = rows[0]

    def graded(server_utc: Any, utc_offset: Any, zone: str) -> list[dict[str, Any]]:
        return grade(server_utc=server_utc, sent_at=window.get("sent_at"), received_at=window.get("received_at"),
                     reference=reference.get("answer"), reference_named=bool(reference.get("servers")),
                     utc_offset_minutes=utc_offset, time_zone=zone, warning_seconds=warning,
                     critical_seconds=critical, display_offset_minutes=display_offset, display_zone=declaration,
                     # The statement alone is milliseconds wide; a whole call is graded beyond its window.
                     beyond_uncertainty=window.get("around") != "statement")

    if row.get("server_utc") in (None, "") and row.get("server_local") not in (None, ""):
        minutes, sources, said = _os_zone(handover or {"state": "store_error", "error": "no store_reads handed over"})
        server_utc = local_to_utc(row.get("server_local"), minutes)
        if server_utc is None:
            found = graded(None, None, "")
            found[0]["message"] = (f"The server's local time is {row.get('server_local')}, and its zone is not "
                                   f"known yet: {said}.")
            return found
        found = graded(server_utc, minutes, said)
        for one in found:
            one["message"] = f"{one['message']}, {sources}"
        return found
    return graded(row.get("server_utc"), row.get("utc_offset_minutes"), str(row.get("time_zone") or ""))


def reading_of(environ: Any) -> dict[str, Any]:
    """The reading in ``environ``; a missing or broken one is an empty reading, said by the NO_DATA row."""
    try:
        value = json.loads(environ.get(READING_ENV, "") or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


if __name__ == "__main__":
    handed = store_reads.handover(os.environ) if os.environ.get(store_reads.HANDOVER_ENV) else None
    sys.stdout.write(json.dumps(evaluate(reading_of(os.environ), handed)))
