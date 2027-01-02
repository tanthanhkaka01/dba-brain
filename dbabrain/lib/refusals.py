"""Who was refused, and how often: one attempt counted once, over as many days as a page looks back (2.11).

An address that tries the accounts products ship with is on a page for as long as the collector looks back, a day; the
morning after, nothing said it had been there. The rows are kept for weeks, and cannot be added up: a host is read every
hour over the last 24, so one attempt is in 24 of them - seven reads that each said 12 were 12 and not 84.

So each row says how many there were **in each hour** (``by_hour=2026-12-30T09x12;2026-12-30T10x3``, UTC). An hour is read
several times and says the same each time, but for the reads that saw only a part of it: the most any read saw is what it was.

Three metrics' worth of logs write the same fields (``SECURITY_FAILED_LOGINS`` of the engine, ``SECURITY_HOST_LOGONS`` of
sshd and of Windows): ``kind``, ``source``, ``account``, ``names_no_account_has``, ``reason``, ``way``, ``first``, ``last``.
Pure: stored rows in, rows out. Nobody is alerted of any of it.
"""

from __future__ import annotations

import datetime
import ipaddress
import re
from typing import Any, Callable, Iterable, Mapping

from dbabrain.lib.coerce import as_epoch

__all__ = ["BY_HOUR", "CODES", "UNITS", "by_server", "covered_since", "covers", "from_several", "is_address"]

CODES = ("SECURITY_FAILED_LOGINS", "SECURITY_HOST_LOGONS")
#: The ``metric_unit`` of a row of one address, of the engine and of the host.
UNITS = ("refusals", "attempts")
#: What a collection's own row says when its rows are by the hour: from then on the count is whole.
BY_HOUR = "by_hour=yes"

_ENGINE, _SSH, _WINDOWS = "SQL Server", "SSH", "Windows"
_HOUR = re.compile(r"(\d{4}-\d\d-\d\dT\d\d)x(\d+)")
#: "sa (12)": how often in that read, which is not how often in the period.
_TIMES = re.compile(r"\s*\(\d+\)$")
_NOBODY = "none that exists"


def _fields(message: Any) -> dict[str, str]:
    found = {}
    for part in str(message or "").split(" | "):
        name, sign, value = part.partition("=")
        if sign:
            found[name.strip()] = value.strip()
    return found


def _way(said: str) -> str:
    """The door that was tried: the engine and sshd name themselves, Windows says its logon types."""
    return next((door for door in (_ENGINE, _SSH) if said.startswith(door)), _WINDOWS)


def _named(said: str) -> list[str]:
    names = [_TIMES.sub("", one).strip() for one in str(said or "").split(";")]
    return [name for name in names if name and name != _NOBODY]


def _hour(text: str) -> int:
    return int(datetime.datetime.strptime(text, "%Y-%m-%dT%H").replace(tzinfo=datetime.timezone.utc).timestamp())


def is_address(source: str) -> bool:
    """Whether ``source`` is an address another machine can have: not *this host*, not a pipe, not the loopback."""
    try:
        return not ipaddress.ip_address(source.split("%")[0]).is_loopback
    except ValueError:
        return False


def by_server(rows: Iterable[Mapping[str, Any]], *, now: float, period: Callable[[str], float]) -> dict[str, list[dict[str, Any]]]:
    """``{server_id: a row an address, way and kind}``, the busiest first. ``period(metric_code)`` is how far back to count.

    A row of before the hours were written has no ``by_hour`` and is not counted: it cannot be told from the next one."""
    held: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for row in rows:
        code, fields = str(row.get("metric_code") or ""), _fields(row.get("message"))
        since = now - period(code)
        hours = {at: int(times) for text, times in _HOUR.findall(fields.get("by_hour", "")) if (at := _hour(text)) + 3600 > since}
        if code not in CODES or not hours or not fields.get("source"):
            continue
        key = (str(row.get("server_id") or ""), fields["source"], _way(fields.get("way", "")), fields.get("kind", ""))
        one = held.setdefault(key, {"hours": {}, "accounts": {}, "reasons": {}, "machines": {}, "names": 0, "moments": []})
        for at, times in hours.items():
            one["hours"][at] = max(times, one["hours"].get(at, 0))
        for name, into in (("account", "accounts"), ("reason", "reasons"), ("machine", "machines")):
            one[into].update(dict.fromkeys(_named(fields.get(name, ""))))
        one["names"] = max(one["names"], int(fields.get("names_no_account_has") or 0))
        one["moments"] += [at for name in ("first", "last") if (at := as_epoch(fields.get(name))) is not None and at >= since]
    out: dict[str, list[dict[str, Any]]] = {}
    for (server_id, source, way, kind), one in held.items():
        moments = one["moments"] or [min(one["hours"]), max(one["hours"])]
        out.setdefault(server_id, []).append({
            "address": source, "way": way, "kind": kind, "times": sum(one["hours"].values()), "accounts": list(one["accounts"]),
            "unknownNames": one["names"], "reasons": list(one["reasons"]), "machine": "; ".join(one["machines"]),
            "first": int(min(moments)), "last": int(max(moments))})
    for found in out.values():
        found.sort(key=lambda row: (-row["times"], row["address"], row["way"], row["kind"]))
    return out


def covered_since(first: Mapping[str, Any]) -> int:
    """From when a server's refusals are whole: the first read by the hour, less what its log still held of the time it looked back.
    ``first`` is the collection's own row (``MetricStore.fetch_first_reads``)."""
    return int(as_epoch(first["collected_at"]) or 0) - covers(first)


def covers(read: Mapping[str, Any]) -> int:
    """How many seconds back a read's log went (``covers_seconds``): less than it was asked for where the log is written over, and none
    where nobody writes a failed logon down."""
    fields = _fields(read.get("message"))
    return int(fields.get("covers_seconds") or 0) if (fields.get("failed_logons") or fields.get("refusals") or "").isdigit() else 0


def from_several(found: Mapping[str, list[dict[str, Any]]], *, machine_of: Callable[[str], str], least: int) -> list[dict[str, Any]]:
    """The addresses that at least ``least`` servers refused, those of the most servers first. ``machine_of(server_id)`` is the
    machine an entry stands on: an instance and its host are two entries of the inventory and one server."""
    addresses: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for server_id, rows in found.items():
        for row in rows:
            if is_address(row["address"]):
                addresses.setdefault(row["address"], []).append((server_id, row))
    out = []
    for address, held in addresses.items():
        servers: dict[str, dict[str, Any]] = {}
        for server_id, row in held:
            at = servers.setdefault(machine_of(server_id), {"server_id": server_id, "times": 0, "ways": {}})
            at["times"] += row["times"]
            name = f"{row['way']}, {row['kind']}"
            at["ways"][name] = at["ways"].get(name, 0) + row["times"]
        if len(servers) >= least:
            out.append({"address": address, "servers": sorted(servers.values(), key=lambda one: (-one["times"], one["server_id"])),
                        "times": sum(one["times"] for one in servers.values()),
                        "first": min(row["first"] for _server, row in held), "last": max(row["last"] for _server, row in held)})
    return sorted(out, key=lambda row: (-len(row["servers"]), -row["times"], row["address"]))
