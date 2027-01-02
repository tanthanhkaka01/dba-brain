"""The two blocks named ``refused``: who tried to get in to one server, and which address several servers refused (2.11).

What is counted, and how one attempt is counted once, is :mod:`dbabrain.lib.refusals`; how far back, and from how many
servers on, are the blocks' own settings in the store (:mod:`dbabrain.lib.report_settings`). Both are shown and alert nobody."""

from __future__ import annotations

from typing import Any, Mapping

from dbabrain.lib import refusals, report_settings
from dbabrain.lib.store_reads import UNREADABLE_UNIT

#: What each metric reads, as the page names it.
_LOG_OF = {"SECURITY_FAILED_LOGINS": "the database engine", "SECURITY_HOST_LOGONS": "the host"}
#: The row that says a log of refusals was not read. The host's metric reads a second log, of installed services: not this one.
_NOT_READ_ITEMS = ("failed_logins :: 24h", "source")


def read(store: Any, settings: report_settings.Settings, page: str, *, now: float, as_of: str | None = None) -> dict[str, list[dict[str, Any]]]:
    """``{server_id: who it refused}`` over the period the block ``refused`` of ``page`` looks back."""
    rows: list[dict[str, Any]] = []
    for seconds, codes in settings.by_period(page, "refused", refusals.CODES).items():
        rows += store.fetch_health_metrics(codes=codes, days=seconds / 86400, as_of=as_of, units=refusals.UNITS)
    return refusals.by_server(rows, now=now, period=lambda code: settings.period(page, "refused", code))


def names_by_address(models: list[dict]) -> dict[str, str]:
    """``{address: what the inventory calls the machine there}``."""
    named: dict[str, list[str]] = {}
    for model in models:
        if model.get("ip"):
            named.setdefault(str(model["ip"]), []).append(str(model.get("server_id") or ""))
    return {address: ", ".join(sorted(ids)) for address, ids in named.items()}


def for_server(found: list[dict[str, Any]], *, first: Mapping[str, Mapping[str, Any]], newest: list[dict], names: Mapping[str, str],
               settings: report_settings.Settings, now: float, every: Mapping[str, float]) -> dict[str, Any]:
    """The block of one server. ``first``: by metric, its first read by the hour that is kept; ``newest``: its newest collections;
    ``every``: how many seconds lie between two reads of a metric.
    Nothing (``{}``) for a server whose refusals are read by no metric."""
    not_read = [{"what": _LOG_OF[row["metric_code"]], "why": str(row.get("message") or "")} for row in newest
                if row.get("metric_unit") == UNREADABLE_UNIT and row.get("metric_item") in _NOT_READ_ITEMS]
    if not (found or first or not_read):
        return {}
    # A log that is written over sooner than it is read again: what came between the two reads was seen by neither.
    short = [{"what": _LOG_OF[row["metric_code"]], "holds": report_settings.period_text(held)} for row in newest
             if refusals.BY_HOUR in str(row.get("message") or "") and (held := refusals.covers(row)) < every.get(row["metric_code"], 0)]
    # A period longer than what is kept is told: a quiet month and a month nobody read look the same.
    since = {code: refusals.covered_since(row) for code, row in first.items()}
    return {
        "rows": [{**row, "name": names.get(row["address"]) or row["machine"]} for row in found],
        "addresses": len({row["address"] for row in found}), "times": sum(row["times"] for row in found),
        "since": [{"what": _LOG_OF[code], "at": at} for code, at in sorted(since.items())
                  if at > now - settings.period("server_metrics", "refused", code)],
        "notRead": not_read, "short": short,
    }


def for_fleet(found: Mapping[str, list[dict[str, Any]]], models: list[dict], *, settings: report_settings.Settings) -> list[dict[str, Any]]:
    """The addresses that at least ``least_servers`` servers refused, each with those servers."""
    by_id = {str(model.get("server_id") or ""): model for model in models}
    names = names_by_address(models)
    rows = refusals.from_several(found, machine_of=lambda server_id: str((by_id.get(server_id) or {}).get("ip") or server_id),
                                 least=int(settings.value("inventory", "refused", report_settings.LEAST_SERVERS)))
    return [{**row, "name": names.get(row["address"], ""),
             "servers": [{**one, "reportUrl": (by_id.get(one["server_id"]) or {}).get("reportUrl") or ""} for one in row["servers"]]}
            for row in rows]
