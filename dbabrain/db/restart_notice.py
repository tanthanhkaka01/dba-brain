"""The restarts the inventory page leads with, and the server page shows for the server picked (1.557, 1.562).

The operator, 2026-12-11: a Windows database host restarted twice for Windows Update in working hours and no page
said so; the pages must show it in a red block at the top, for a period (24 hours or so) stated in
``data/reports_config.json`` ``restart_notice_hours``. The rows are the stored ``HOST_RESTART`` /
``INSTANCE_RESTART`` events (``lib.restart_events``); the block is drawn by ``lib.page_banner``.

Read once per process from the store :func:`dbabrain.db.lockdown_store.watch_for_pages` named - a report
run writes many pages in a minute. A store that cannot be read, or no window stated, shows no block: the
Telegram message is the alert, the block its reminder.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, NamedTuple

from dbabrain.db import lockdown_store
from dbabrain.db.metric_store import MetricStore
from dbabrain.lib import data_sources, page_banner, restart_events, severity_map
from dbabrain.lib.text_format import format_utc

#: One server's restarts for a page: its line and the earlier ones under it (``restart_events.page_line``).
Entry = tuple[str, tuple[str, ...]]


class Restarts(NamedTuple):
    """What a page says of the last ``hours``: the servers of the red block, and the ones a folded line is enough for."""

    hours: float
    loud: tuple[Entry, ...] = ()
    quiet: tuple[Entry, ...] = ()


_CACHE: dict[int, tuple[float, dict[str, tuple[Entry, bool]]]] = {}


def _restarts(now: datetime | None = None) -> tuple[float, dict[str, tuple[Entry, bool]]]:
    """``(hours, {server_id: (entry, quiet)})`` of the servers that restarted in the last ``restart_notice_hours``,
    in the order they came back. ``quiet``: every restart of it was clean and asked for, and its ``environment`` is one of
    ``restart_notice_quiet_environments`` (2.7.0.53: nine servers of a sandbox somebody was restarting stood in red above
    everything the page had to say). Its alert is as it was: every reboot is critical to the chat. Only the events told at CRITICAL: a lab's ``severity_map`` logs its findings and
    alerts none, so its restarts are no red block either (the operator, 2026-12-11: a lab VM's container restart was
    on every page). The block is the alert's reminder, so it reads the alert level - since 2.4.0.3 the store holds the
    grade and the map is applied here, as the alerts apply it (``lib.severity_map.told_rows``)."""
    source: Any = lockdown_store.page_source()
    if source is None:
        return 0.0, {}
    if id(source) in _CACHE:
        return _CACHE[id(source)]
    answer: tuple[float, dict[str, tuple[Entry, bool]]] = (0.0, {})
    try:
        hours = data_sources.restart_notice_hours()
        if hours:
            store = MetricStore.from_config(source) if hasattr(source, "store") else MetricStore(source)
            moment = now or datetime.now(timezone.utc)
            maps = {str(target.target_id): target.metrics_config
                    for target in data_sources.load_config_metric_targets()}
            rows = [row for row in severity_map.told_rows(
                        store.restart_event_rows(since=format_utc(moment - timedelta(hours=hours + 1))), maps)
                    if str(row["status"] or "").upper() == "CRITICAL"]
            grouped = restart_events.group_by_server(restart_events.in_window(rows, hours=hours, now=moment))
            quiet = set(data_sources.restart_notice_quiet_environments())
            environments = {str(record.get("server_id") or ""): str(record.get("environment") or "").strip().lower()
                            for record in data_sources.load_db_instances()}
            answer = (hours, {server: (restart_events.page_line(server, events),
                                       environments.get(server) in quiet and restart_events.clean_and_asked(events))
                              for server, events in grouped.items()})
    except Exception:  # noqa: BLE001 - see the module docstring
        answer = (0.0, {})
    _CACHE.clear()
    _CACHE[id(source)] = answer
    return answer


def page_restarts(now: datetime | None = None) -> Restarts:
    """The inventory page's block, :func:`dbabrain.lib.page_banner.render`'s ``restarts``."""
    hours, by_server = _restarts(now)
    return Restarts(hours, *(tuple(entry for entry, quiet in by_server.values() if quiet is wanted) for wanted in (False, True)))


def server_restart_blocks(now: datetime | None = None) -> dict[str, str]:
    """``{server_id: block HTML}`` for the server page: the block it shows when that server is picked,
    and no other server's."""
    hours, by_server = _restarts(now)
    return {server: page_banner.restart_block(hours, *(([], [entry]) if quiet else ([entry], [])))
            for server, (entry, quiet) in by_server.items()}


def forget() -> None:
    """Read the store again on the next page (a long-running process, and the tests)."""
    _CACHE.clear()
