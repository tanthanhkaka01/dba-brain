"""A host or instance restart, told as one event: read from its row, written for Telegram and for a page.

A Windows database host installed Windows Update and restarted twice between 08:38 and 08:46 +07. Telegram
carried "Connection failed" on metric after metric, and nothing said *the host restarted, from when to when, by
whom*. Every restart is CRITICAL - whether it was planned cannot be read (translated: "every reboot is
critical").

``HOST_RESTART`` (the OS) and ``INSTANCE_RESTART`` (the database engine) write one row per start in
their look-back window: ``metric_unit`` ``event``, ``metric_item`` ``restart:<up, UTC>``, the facts as
``key=value`` pairs in the message (``kind``, ``down``, ``up``, ``down_seconds``, ``shutdown``, ``by``,
``user``, ``reason`` ...). The collector reports every event of its look-back on every pass, each read
stored; the level report tells an event once (``reports.metrics_reports._events_not_told``, 2.1.0: telling
an event once is the report side's job); this module turns those rows into:

* :func:`telegram_text` - one message per server, its own header, each restart on its line, the restarts
  of the window already told, and the reads that failed while it was down (the "Connection failed" rows
  are named as part of the restart, not left as unexplained noise);
* :func:`page_line` - a server's line in the block the inventory leads with (``reports_config.json``
  ``restart_notice_hours``), which is red unless :func:`clean_and_asked` holds outside production.

Pure: rows in, text out. Times are shown in the display zone (``lib.timezone``).
"""

from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping

from dbabrain.lib import timezone as display_tz

EVENT_UNIT = "event"
ITEM_PREFIX = "restart:"
RESTART_METRICS = ("HOST_RESTART", "INSTANCE_RESTART")
#: Reads of the same server this long before the first "down" and after the last "up" are counted
#: as failed because of the restart: the collector's own connect timeout runs past either edge.
FAILURE_MARGIN = timedelta(minutes=5)


def _get(row: Any, key: str) -> Any:
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        return getattr(row, key, None)


def is_restart_row(row: Any) -> bool:
    """A restart event row of either metric."""
    return (str(_get(row, "metric_code") or "").upper() in RESTART_METRICS
            and str(_get(row, "metric_unit") or "") == EVENT_UNIT
            and str(_get(row, "metric_item") or "").startswith(ITEM_PREFIX))


def pairs(message: Any) -> dict[str, str]:
    """The ``key=value`` pairs of an event message, in order. A value may hold ``=`` or ``,``; the
    collectors keep ``;`` out of every value, so ``; `` is the only separator."""
    out: dict[str, str] = {}
    for part in str(message or "").split(";"):
        key, sep, value = part.strip().partition("=")
        if sep and key.strip() and key.strip() not in out:
            out[key.strip()] = value.strip()
    return out


def parse_utc(text: Any) -> datetime | None:
    """``2026-12-11T01:42:17Z`` as an aware UTC datetime, else ``None``."""
    value = str(text or "").strip()
    if not value or value.lower().startswith("unknown"):
        return None
    try:
        moment = datetime.strptime(value.rstrip("Z")[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return None
    return moment.replace(tzinfo=timezone.utc)


def up_time(row: Any) -> datetime | None:
    """When the restart's host or instance came back up: the item's own time."""
    return parse_utc(str(_get(row, "metric_item") or "")[len(ITEM_PREFIX):])


def same_start(one: Any, other: Any) -> bool:
    """Do two event rows of one server and metric tell the same start?

    By the item - the moment it came up - and else by the moment it went down before: between two starts there is a stop, so no
    two starts share one. The item alone is not enough on Linux: a boot's first moment is the first line of the journal that the
    account reading it may see, and the clock of ``/proc/stat`` while the boot is the current one. A host that was read as root
    from one pass to the next had a restart of the morning told again as a new one, and counted three where there were two."""
    if str(_get(one, "metric_item") or "") == str(_get(other, "metric_item") or ""):
        return True
    down = parse_utc(pairs(_get(one, "message")).get("down"))
    return down is not None and down == parse_utc(pairs(_get(other, "message")).get("down"))


def _clock(moment: datetime | None, zone: Any = None) -> str:
    """``2026-12-11 08:40:02 +07``: every time a person reads carries its offset (lib.timezone)."""
    if moment is None:
        return "unknown"
    return display_tz.format_display(moment, zone)


def duration(seconds: Any) -> str:
    """``2m15s``, ``11d 3h``: how long it was down."""
    try:
        total = int(float(str(seconds)))
    except (TypeError, ValueError):
        return ""
    if total < 0:
        return ""
    days, rest = divmod(total, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m{secs:02d}s"
    return f"{secs}s"


def describe(row: Any, zone: Any = None) -> str:
    """One restart on one line - what came back, from when to when, how it went down and who asked."""
    facts = pairs(_get(row, "message"))
    kind = facts.get("kind") or ("host" if str(_get(row, "metric_code") or "").upper() == "HOST_RESTART" else "instance")
    up = up_time(row)
    down = parse_utc(facts.get("down"))
    if kind == "host":
        what = "host"
    else:
        what = " ".join(part for part in (facts.get("engine") or "instance", facts.get("instance") or "") if part)
    span = f"down {_clock(down, zone)} -> up {_clock(up, zone)}" if down else f"up {_clock(up, zone)} (down time not readable)"
    took = duration(facts.get("down_seconds"))
    text = f"{what} {span}" + (f" ({took})" if took else "")
    details = []
    shutdown = facts.get("shutdown")
    if shutdown:
        details.append(f"shutdown {shutdown}")
    last_log = parse_utc(facts.get("last_log"))
    if last_log:
        details.append(f"the log before last written {_clock(last_log, zone)}")
    if facts.get("previous_shutdown"):
        details.append(f"previous shutdown at {facts['previous_shutdown']}")
    if facts.get("evidence"):
        details.append(facts["evidence"])
    by = facts.get("by")
    if by:
        who = f"by {by}" + (f" as {facts['user']}" if facts.get("user") else "")
        details.append(who)
    if facts.get("reason"):
        details.append(f"reason: {facts['reason']}")
    if facts.get("comment"):
        details.append(f"comment: {facts['comment']}")
    if facts.get("asked"):
        details.append(f"asked {_clock(parse_utc(facts['asked']), zone)}")
    host_start = facts.get("with_host_start")
    if host_start == "yes":
        details.append("with the host's own start")
    elif host_start and host_start.startswith("no"):
        details.append("the service alone restarted (the host stayed up)")
    if facts.get("errorlog") and not facts["errorlog"].startswith("read"):
        details.append(f"error log {facts['errorlog']}")
    return text + (": " + ", ".join(details) if details else "")


def _server_key(row: Any) -> str:
    return str(_get(row, "server_id") or _get(row, "target_id") or "")


def group_by_server(rows: Iterable[Any]) -> "OrderedDict[str, list[Any]]":
    """Restart rows by server, each server's in the order they came back up, servers by their first."""
    grouped: OrderedDict[str, list[Any]] = OrderedDict()
    for row in sorted((r for r in rows if is_restart_row(r)),
                      key=lambda r: (up_time(r) or datetime.min.replace(tzinfo=timezone.utc), str(_get(r, "metric_code")))):
        grouped.setdefault(_server_key(row), []).append(row)
    return grouped


def outage_window(rows: Iterable[Any]) -> tuple[datetime | None, datetime | None]:
    """From the first restart's down (its up, when down is unknown) to the last one's up, widened by
    :data:`FAILURE_MARGIN`: the reads of the server inside it failed because of the restarts."""
    starts, ends = [], []
    for row in rows:
        up = up_time(row)
        down = parse_utc(pairs(_get(row, "message")).get("down")) or up
        if down:
            starts.append(down)
        if up:
            ends.append(up)
    if not starts or not ends:
        return None, None
    return min(starts) - FAILURE_MARGIN, max(ends) + FAILURE_MARGIN


def summarize_failures(rows: Iterable[Any], limit: int = 6) -> str:
    """``INSTANCE_STATUS CRITICAL x10, LOG_REUSE_WAIT WARNING x3, ... (+8 metrics)`` - the reads of the
    server that failed while it was down, counted by metric and status."""
    counts: OrderedDict[tuple[str, str], int] = OrderedDict()
    connection = 0
    total = 0
    for row in rows:
        if is_restart_row(row):
            continue
        status = str(_get(row, "status") or "").upper()
        if status in {"OK", "LOGGING", ""}:
            continue
        key = (str(_get(row, "metric_code") or ""), status)
        counts[key] = counts.get(key, 0) + 1
        total += 1
        if "connection failed" in str(_get(row, "message") or "").lower() or "winrm" in str(_get(row, "message") or "").lower():
            connection += 1
    if not counts:
        return ""
    ordered = sorted(counts.items(), key=lambda item: (-(item[0][1] == "CRITICAL"), -item[1], item[0][0]))
    shown = ", ".join(f"{code} {status} x{count}" for (code, status), count in ordered[:limit])
    more = len(ordered) - limit
    tail = f" (+{more} more)" if more > 0 else ""
    reason = f"; {connection} of them could not connect" if connection else ""
    return f"{total} reads failed - {shown}{tail}{reason}"


def telegram_text(
    *,
    server_id: str,
    ip: str,
    new_rows: list[Any],
    window_rows: Iterable[Any] = (),
    failures: Iterable[Any] = (),
    lookback_hours: int | float = 24,
    zone: Any = None,
) -> str:
    """The message for one server's restarts: its own header, CRITICAL whatever the plan behind it was.

    ``new_rows`` are the restart rows this report tells; ``window_rows`` every restart row of the server
    in the look-back window (the new ones among them or not) - so the second of two restarts minutes
    apart says it is the second; ``failures`` the server's rows read during the outage.
    """
    news = sorted(new_rows, key=lambda r: up_time(r) or datetime.min.replace(tzinfo=timezone.utc))
    earlier = [r for r in group_by_server(window_rows).get(server_id, [])
               if not any(str(_get(r, "metric_code")) == str(_get(n, "metric_code")) and same_start(r, n) for n in news)]
    host_rows = [r for r in [*news, *earlier] if str(_get(r, "metric_code") or "").upper() == "HOST_RESTART"]
    count = len({str(_get(r, "metric_item")) for r in host_rows}) if host_rows else len(
        {str(_get(r, "metric_item")) for r in [*news, *earlier]})
    what = "HOST RESTARTED" if any(str(_get(r, "metric_code") or "").upper() == "HOST_RESTART" for r in news) \
        else "INSTANCE RESTARTED"
    times = "time" if count == 1 else "times"
    within = f" in the last {lookback_hours:g}h" if lookback_hours else ""
    lines = [f"CRITICAL {what}: {server_id}" + (f" ({ip})" if ip else "") + f" - {count} {times}{within}"]
    for row in news:
        lines.append(f"- {describe(row, zone)}")
    if earlier:
        lines.append("Told before, in the same window:")
        for row in earlier:
            lines.append(f"- {describe(row, zone)}")
    failed = summarize_failures(failures)
    if failed:
        start, end = outage_window(news)
        span = f"{_clock(start, zone)} to {_clock(end, zone)}" if start and end else ""
        lines.append(f"During it{(' (' + span + ')') if span else ''}: {failed}. Those alerts were this restart.")
    return "\n".join(lines)


def page_line(server: str, events: list[Any], *, zone: Any = None) -> tuple[str, tuple[str, ...]]:
    """One server in the page block: its line - how many restarts, and the newest of them - and the earlier ones, newest
    first, which the page folds under it. Six restarts of one host on one line filled a screen by themselves."""
    ip = next((str(_get(r, "ip") or "") for r in events if _get(r, "ip")), "")
    hosts = [r for r in events if _is_host(r)]
    count = len({str(_get(r, "metric_item")) for r in (hosts or events)})
    noun = "host restarted" if hosts else "instance restarted"
    newest, *earlier = [describe(r, zone) for r in reversed(events)]
    return f"{server}{(' ' + ip) if ip else ''} - {noun} {count}x{', last' if earlier else ''}: {newest}", tuple(earlier)


def _is_host(row: Any) -> bool:
    return str(_get(row, "metric_code") or "").upper() == "HOST_RESTART"


def clean_and_asked(events: Iterable[Any]) -> bool:
    """Did every one of a server's restarts go down cleanly, because somebody or something asked for it?

    A host says who asked (``by``; *not recorded* is nobody); an engine only how it went down, which is the host's restart
    where it came up with it. An event that does not say is not one of these."""
    events = list(events)

    def host(facts: dict[str, str]) -> bool:
        return facts.get("shutdown") == "clean" and bool(facts.get("by")) and not facts["by"].startswith("not ")

    hosts = [host(pairs(_get(row, "message"))) for row in events if _is_host(row)]
    instances = [pairs(_get(row, "message")) for row in events if not _is_host(row)]
    return bool(events) and all(hosts) and all(
        facts.get("shutdown") == "clean" or (bool(hosts) and facts.get("with_host_start") == "yes") for facts in instances)


def in_window(rows: Iterable[Any], *, hours: float, now: datetime | None = None) -> list[Any]:
    """The restart rows whose up time is inside the last ``hours`` - one row per restart.

    An event is stored on every read of its collector's look-back (2.1.0), so the store holds a restart
    several times; it is one restart, kept once, on a page and in a message's count: its first row, or the last
    reading of it where a later one moved the moment it came up (:func:`same_start`)."""
    moment = now or datetime.now(timezone.utc)
    since = moment - timedelta(hours=float(hours))
    kept: list[Any] = []
    seen: set[tuple[str, str, str]] = set()
    starts: dict[tuple[str, str], list[int]] = {}   # where in `kept` the starts of a target's metric are
    for row in rows:
        if not is_restart_row(row) or (up_time(row) or since - timedelta(seconds=1)) < since:
            continue
        key = (str(_get(row, "target_id") or _server_key(row)), str(_get(row, "metric_code") or ""),
               str(_get(row, "metric_item") or ""))
        if key in seen:
            continue
        seen.add(key)
        places = starts.setdefault(key[:2], [])
        again = next((place for place in places if same_start(kept[place], row)), None)
        if again is None:
            places.append(len(kept))
            kept.append(row)
        elif str(_get(row, "collected_at") or "") > str(_get(kept[again], "collected_at") or ""):
            kept[again] = row
    return kept


def stated_notice_hours(raw: Mapping[str, Any] | None) -> float:
    """``reports_config.json`` ``restart_notice_hours``: how far back the page block looks. Nothing
    stated, or not a positive number, is no block - the estate decides, in config."""
    value = (raw or {}).get("restart_notice_hours") if isinstance(raw, Mapping) else None
    try:
        hours = float(value)
    except (TypeError, ValueError):
        return 0.0
    return hours if hours > 0 else 0.0
