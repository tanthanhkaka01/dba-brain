"""The alerts a page keeps after they are over: what came, how often, and whether it went.

A page of current values answers *what is wrong now*, and a deadlock at 08:02 is no answer to that at 09:00. The server
page had a list for it and lost what it was for: built from the chart's points, seventeen samples to a point and the last
one's status kept, it showed none of the eight deadlock alerts one production server had in a morning; and an item that
is written only while its condition holds - a blocked session - left with its whole history the moment it cleared.

So the list is made here, from the stored samples, once for both pages. What a metric's alert *means* decides how it is
read, and the metric says that itself (``report_policy.alert_kind`` in ``metric_definitions.json``):

* ``state`` - it was so at the read, and is taken to be so until the next one: a full disk, an old backup, a blocked
  session. It has a beginning and an end.
* ``event`` - it happened, once, since the read before: a deadlock, a killed process, a promotion. The next read's OK
  takes nothing back, so it has no *cleared*; it has a count.
* ``instant`` - it was so in the second it was read: one second's CPU, a wait sample. One that did not last is no finding,
  and is still worth knowing: it is a *peak*.

**A peak is also a sample whose own grade its collector withheld.** The interval metrics alert only on what lasts two
intervals, so a quarter of an hour at 100 % CPU is stored OK; the message says the grade of that interval alone
(``sample_level``). So does a collector that reads twice in one run and alerts on what both reads saw. The same goes for a
figure the page grades by its value and not by its row (``page_rules``: page life expectancy). None of them is an alert,
and nobody was told of it: that is why a page has to say it.

How long each is shown is the period of the block that lists it, in the store: by kind where they differ, and by metric
where one has its own (:mod:`dbabrain.lib.report_settings`). Pure: samples in, rows out.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping, Sequence

from dbabrain.lib import health_model, page_rules, report_settings, restart_events

__all__ = ["KINDS", "KIND_KEY", "SAMPLE_LEVEL", "fleet_rows", "incident", "is_a_finding", "kind_of", "longest_shown",
           "sample_level", "server_rows", "shown_seconds", "told_again"]

KINDS = report_settings.ALERT_KINDS
#: The key of a metric's ``report_policy`` that says what its alert is.
KIND_KEY = "alert_kind"
#: The block that lists them, by page.
_LISTED_BY = {"server": ("server_metrics", "incidents"), "fleet": ("inventory", "came_and_went")}
#: What an interval metric's message calls the grade of its newest interval alone.
SAMPLE_LEVEL = "sample_level"
_SAMPLE_LEVEL = re.compile(rf"\b{SAMPLE_LEVEL}=(WARNING|CRITICAL)\b")

_RANK = health_model.SEVERITY_RANK
_FOUND = ("WARNING", "CRITICAL")


def sample_level(message: object) -> str:
    """The grade of a sample alone, where its message says one above OK; else ``""``."""
    found = _SAMPLE_LEVEL.search(str(message or ""))
    return found.group(1) if found else ""


def kind_of(code: str, item: str, kinds: Mapping[str, str], rules: Mapping[str, Any]) -> str:
    """What this ``(code, item)``'s alert is. A page rule that judges it over a window has said that one sample of it is
    a moment; else the metric's own word. A metric that states none - one of the operator's own - is a state."""
    if page_rules.judged_rule(rules, code, item) is not None:
        return "instant"
    return kinds.get(code, "state")


def shown_seconds(page: str, code: str, kind: str, settings: report_settings.Settings) -> float:
    """How long ``page`` shows an alert of this metric after its last sample."""
    return settings.period(*_LISTED_BY[page], code, kind)


def longest_shown(page: str, settings: report_settings.Settings) -> float:
    """How far back ``page`` has to read for its list."""
    return settings.widest(*_LISTED_BY[page])


def is_a_finding(item: object, status: object) -> bool:
    """Whether a not-OK row says something of the server, and not only that nothing was read. A row with no item is the
    collector's own failure: it is told by the metrics that are failing now, and a host that restarts fails every metric
    once. Where that failure is graded CRITICAL it is the finding: the instance did not answer."""
    return str(item or health_model.COLLECTOR_ITEM) != health_model.COLLECTOR_ITEM or str(status or "").upper() == "CRITICAL"


def told_again(item: object, unit: object) -> bool:
    """Whether every read of this event tells the same one: a restart's row names one start, and its collector reads it on
    every pass of its look-back. Any other event is told in the collection that saw it, and a second alert is a second event."""
    return str(unit or "").lower() == restart_events.EVENT_UNIT or str(item or "").startswith(restart_events.ITEM_PREFIX)


def incident(alerts: Sequence[tuple[int, Any, str, bool]], *, kind: str, unit: str = "", once: bool = False, standing: bool = False,
             moments: Sequence[int] | None = None, lowest_is_worst: bool = False) -> dict[str, Any]:
    """One item's alerts as one row: ``alerts`` are ``(epoch, value, severity, graded)``, oldest first, never empty;
    ``graded`` is False for a peak, which its collector stored as OK; ``once`` (:func:`told_again`): the reads of an event are one.

    ``moments`` are the times the metric was collected at all, which is what tells two alerts with an OK between them from
    one that lasted. Without them (the fleet page) the reads are counted and no beginning or end is told."""
    worst = max((level for _at, _value, level, _graded in alerts), key=lambda level: _RANK[level])
    values = [value for _at, value, level, _graded in alerts if level == worst and isinstance(value, (int, float))]
    row = {
        "kind": kind, "severity": worst, "reads": len(alerts), "first": alerts[0][0], "last": alerts[-1][0],
        # A value with a sign - an offset of a clock - is the worse the further it stands from 0: of -7.6 and -52.2 s the first was told.
        "worst": None if not values else min(values) if lowest_is_worst else max(values, key=abs), "unit": unit,
        "start": None, "end": None,
    }
    if kind == "event":
        return {**row, "state": "happened", "times": 1 if once else len(alerts), "start": alerts[0 if once else -1][0],
                "last": alerts[0 if once else -1][0]}
    over = "cleared" if kind == "state" and any(graded for *_rest, graded in alerts) else "peak"
    row.update(state="ongoing" if standing else over, times=None)
    if moments is None:
        return row
    place = {moment: index for index, moment in enumerate(moments)}
    starts = [alerts[0][0]]
    for (before, *_), (after, *_) in zip(alerts, alerts[1:]):
        if place[after] - place[before] > 1:
            starts.append(after)
    last = place[alerts[-1][0]]
    row.update(times=len(starts), start=starts[-1],
               end=None if standing or last + 1 >= len(moments) else moments[last + 1])
    return row


def _order(row: dict[str, Any]) -> tuple:
    return -_RANK[row["severity"]], -row["last"], str(row.get("label") or ""), str(row.get("item") or "")


def server_rows(rows: Iterable[dict[str, Any]], *, now: int, rules: Mapping[str, Any], settings: report_settings.Settings) -> list[dict[str, Any]]:
    """The server page's list: what is recent enough, the newest first, a metric's many items cut to the worst few.

    What still stands and what is over each keep half of the list: sorted together, one server's fourteen standing security
    warnings once pushed out every problem that had come and gone, which is what the list is for."""
    limits = rules["alert_history"]
    kept = [row for row in rows
            if row["state"] == "ongoing" or now - row["last"] <= shown_seconds("server", row["code"], row["kind"], settings)]
    held: dict[tuple[str, bool], list[dict[str, Any]]] = {}
    for row in sorted(kept, key=_order):
        held.setdefault((row["code"], row["state"] == "ongoing"), []).append(row)
    # Sessions are items: a metric of blocked sessions has a row a session, and 200 of them are one line of news.
    most = limits["items_per_metric"]
    shown = [{**row, "more": len(group) - most if at == most - 1 and len(group) > most else 0}
             for group in held.values() for at, row in enumerate(group[:most])]
    standing = sorted((row for row in shown if row["state"] == "ongoing"), key=lambda row: -(row["start"] or 0))
    over = sorted((row for row in shown if row["state"] != "ongoing"), key=lambda row: -row["last"])
    limit = limits["rows"]["server"]
    half = max(1, limit // 2)
    standing = standing[:max(half, limit - len(over))]
    return standing + over[:max(half, limit - len(standing))]


def fleet_rows(rows: Iterable[dict[str, Any]], *, now: int, settings: report_settings.Settings) -> list[dict[str, Any]]:
    """One server's part of the fleet page's list: a row a metric, of what is over and recent enough.

    ``items`` is how many of the metric's items it was, ``item`` the worst of them, ``count`` how many times: the events,
    or the collections that saw it. What still stands is in the server's findings and is not said twice."""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in rows:
        if row["state"] != "ongoing" and now - row["last"] <= shown_seconds("fleet", row["code"], row["kind"], settings):
            groups.setdefault((row["code"], row["state"]), []).append(row)
    out = []
    for (code, state), group in groups.items():
        worst = min(group, key=_order)
        out.append({
            "code": code, "label": worst["label"], "state": state, "severity": worst["severity"], "item": worst["item"],
            "items": len(group), "worst": worst["worst"], "unit": worst["unit"],
            "count": sum(row["times"] if state == "happened" else row["reads"] for row in group),
            "first": min(row["first"] for row in group), "last": max(row["last"] for row in group),
        })
    return sorted(out, key=_order)
