"""How full each backup repository is, and how full it will be (2.1, 1.564).

The operator, 2026-12-11: *put the size of the repository (100.118) on the backup and restore reports, to know how
much room is left* - then *forecast whether it will still have room after running a while: the growth from the
stored figures, less what retention deletes, the day it is expected full, enough for the next N days or not*;
*count the backups retention already deleted (they take no room; the real growth is what comes in less what
retention removes; an entry that has not run a whole retention cycle still grows until it has)*; and *assume
many repositories - 20 servers on 4 repositories, 5 on each*.

A **repository** is a host and the filesystem its entries' ``offload_folder`` lives on: entries that name the same
``offload_server_id`` and land on the same mount share it. Its size is what the host's ``OS_DISK_USAGE`` read for
that mount (``total_gb``, ``used_gb``, ``free_gb``) - nothing here measures a disk. Its flow is the catalog's: per
entry and file type, the bytes that reached the repository in the window (``offload_verified_at``), the bytes its
retention removed in the window (``offload_state`` expired, ``offload_expired_at``) and the bytes on it now.

The forecast, per entry and file type, from those figures and the entry's ``offload_retention``:

* the daily intake is what came in over the window, divided by its days. A type whose first copy is younger than
  the window is **young**: its rate is not read yet (a weekly full read over two days would be three times its
  rate), so it is named with what it holds and the day its rate will be read, and left out of the forecast;
* a type kept ``window`` seconds settles at about ``intake x window``: what is on the repository now grows until
  it reaches that and then stays (as much leaves each day as comes in); one already there adds nothing more;
* a type kept for good grows by its intake every day, without end;
* the filesystem's other content (what no entry put there) is taken as it is now.

Pure: the catalog's rows, the metric's rows, the entries and the settings come in; nothing is read here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping

from dbabrain.lib import offload as offload_rules

GB = 1024 ** 3
DAY = 86400
#: How far a forecast is followed before it says "not within": ten years.
HORIZON_LIMIT_DAYS = 3650


@dataclass(frozen=True)
class Settings:
    """``reports_config.json`` ``repository_capacity``: every number stated there, none here."""

    warn_used_percent: float
    critical_used_percent: float
    forecast_days: int
    growth_window_days: int


FIELDS = ("warn_used_percent", "critical_used_percent", "forecast_days", "growth_window_days")


def stated_settings(raw: Any) -> tuple[Settings | None, str]:
    """``(settings, "")`` from the ``repository_capacity`` object, or ``(None, why)`` when it is not stated or not
    whole - the page then says the forecast is not configured, never a number of its own."""
    if not isinstance(raw, Mapping):
        return None, "reports_config.json states no repository_capacity"
    values: dict[str, float] = {}
    for name in FIELDS:
        value = raw.get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            return None, f"reports_config.json repository_capacity.{name} is not a positive number"
        values[name] = value
    if not values["warn_used_percent"] < values["critical_used_percent"] <= 100:
        return None, "reports_config.json repository_capacity: warn_used_percent < critical_used_percent <= 100 is not held"
    return Settings(float(values["warn_used_percent"]), float(values["critical_used_percent"]),
                    int(values["forecast_days"]), int(values["growth_window_days"])), ""


# --------------------------------------------------------------------------- the repositories
def repositories(backup_entries: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The repositories the backup entries offload to, by ``offload_server_id`` and ``offload_folder``: each with
    its entries (``backup_id``, the database server, its retention) - one row each on the page, however many."""
    found: dict[tuple[str, str], dict[str, Any]] = {}
    for entry in backup_entries:
        if not isinstance(entry, Mapping) or not str(entry.get("offload_server_id") or "").strip():
            continue
        try:
            parsed = offload_rules.parse_backup_offload(dict(entry), label=str(entry.get("backup_id") or "backup"))
        except Exception as exc:  # noqa: BLE001 - one broken entry is named on its repository, never a failed page
            parsed, problem = None, str(exc)
        else:
            problem = ""
        server = str(entry.get("offload_server_id")).strip()
        folder = str(getattr(parsed, "folder", "") or entry.get("offload_folder") or "").strip()
        repo = found.setdefault((server, folder), {"server_id": server, "folder": folder, "entries": [], "problems": []})
        repo["entries"].append({
            "backup_id": str(entry.get("backup_id") or ""),
            "server_id": str(entry.get("server_id") or ""),
            "active": entry.get("active") is not False,
            "retention": getattr(parsed, "retention", None),
        })
        if problem:
            repo["problems"].append(f"{entry.get('backup_id')}: {problem}")
    return sorted(found.values(), key=lambda repo: (repo["server_id"], repo["folder"]))


_PAIR = re.compile(r"(\w+)=([-\d.]+)")


def usage_of(row: Mapping[str, Any] | None) -> dict[str, float] | None:
    """``total_gb``, ``used_gb``, ``free_gb`` of an ``OS_DISK_USAGE`` mount row's message, or ``None``."""
    if not row:
        return None
    pairs = {key: value for key, value in _PAIR.findall(str(row.get("message") or ""))}
    try:
        return {name: float(pairs[name]) for name in ("total_gb", "used_gb", "free_gb")}
    except (KeyError, ValueError):
        return None


def mount_for(folder: str, mounts: Iterable[str]) -> str:
    """The mount a folder lives on: the longest mount point that is the folder or one of its parents."""
    best = ""
    path = folder.rstrip("/") or "/"
    for mount in mounts:
        point = str(mount or "").rstrip("/") or "/"
        if not point.startswith("/"):
            continue
        if (path == point or point == "/" or path.startswith(point + "/")) and len(point) > len(best):
            best = point
    return best


# --------------------------------------------------------------------------- the forecast
def _parse(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).strip().replace("Z", "+00:00").replace(" ", "T", 1)
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _window_of(repo: Mapping[str, Any], backup_id: str, file_type: str) -> tuple[bool, int | None]:
    """``(known, seconds)``: the entry's repository retention for a type - ``None`` seconds is kept for good."""
    for entry in repo.get("entries") or ():
        if entry["backup_id"] == backup_id:
            retention = entry.get("retention")
            if retention is None:
                return False, None
            return True, retention.window_for(file_type)
    return False, None


def forecast(repo: Mapping[str, Any], *, usage: Mapping[str, float] | None, flows: Iterable[Mapping[str, Any]],
             settings: Settings, now: datetime, history: Iterable[tuple[datetime, float]] = ()) -> dict[str, Any]:
    """The repository's line: its size now, its level, and the forecast - or what could not be computed, and why.

    ``flows``: per ``backup_id`` and ``file_type``, ``on_repo`` (bytes there now), ``in_window`` (bytes that reached
    it since the window began), ``out_window`` (bytes its retention removed since then), ``first_in`` (its first
    copy ever). ``history``: ``(moment, used_gb)`` of the mount over the window, for the growth the filesystem shows."""
    answer: dict[str, Any] = {"server_id": repo.get("server_id"), "folder": repo.get("folder"),
                              "servers": sorted({e["server_id"] for e in repo.get("entries") or () if e["server_id"]}),
                              "entries": len(repo.get("entries") or ()), "not_computed": list(repo.get("problems") or ())}
    if usage is None:
        answer["level"] = "UNKNOWN"
        answer["not_computed"].append("no OS_DISK_USAGE reading of this mount on the repository host - its size is not read")
        return answer
    total, used, free = usage["total_gb"], usage["used_gb"], usage["free_gb"]
    percent = 100.0 * used / total if total > 0 else 0.0
    answer.update(total_gb=total, used_gb=used, free_gb=free, used_percent=round(percent, 1),
                  level=("CRITICAL" if percent >= settings.critical_used_percent
                         else "WARNING" if percent >= settings.warn_used_percent else "OK"))
    since = now - timedelta(days=settings.growth_window_days)

    # The filesystem's own growth over the window, read from the metric (a check on the catalog's figures).
    points = sorted((moment, value) for moment, value in history if moment >= since)
    if len(points) >= 2 and (points[-1][0] - points[0][0]).total_seconds() >= DAY:
        days = (points[-1][0] - points[0][0]).total_seconds() / DAY
        answer["measured_gb_per_day"] = round((points[-1][1] - points[0][1]) / days, 2)

    settling: list[tuple[float, float]] = []   # (GB per day, GB still to grow) per type kept a while
    forever = 0.0                               # GB per day of the types kept for good
    came_in = went_out = 0.0
    unknown: list[str] = []
    young: list[dict[str, Any]] = []
    parts: list[dict[str, Any]] = []
    for flow in flows:
        backup_id, kind = str(flow.get("backup_id") or ""), str(flow.get("file_type") or "").upper()
        first = _parse(flow.get("first_in"))
        on_repo = float(flow.get("on_repo") or 0) / GB
        came_in += float(flow.get("in_window") or 0) / GB
        went_out += float(flow.get("out_window") or 0) / GB
        if first is None:
            continue
        part = {"backup_id": backup_id, "server_id": str(flow.get("server_id") or ""), "file_type": kind,
                "on_gb": round(on_repo, 2), "first_in": first.date().isoformat()}
        parts.append(part)
        known, window = _window_of(repo, backup_id, kind)
        if not known:
            part["state"] = "no retention known"
            unknown.append(f"{backup_id} {kind}")
            continue
        part["kept_days"] = None if window is None else round(window / DAY, 1)
        if first > since:
            # Younger than the window: a weekly full read over two days would be three times its rate. Not
            # guessed - named, with the day its rate is read.
            part["state"] = "young"
            part["read_from"] = (first + timedelta(days=settings.growth_window_days)).date().isoformat()
            young.append(part)
            continue
        per_day = float(flow.get("in_window") or 0) / GB / settings.growth_window_days
        part["gb_per_day"] = round(per_day, 2)
        if window is None:
            part["state"] = "kept for good"
            forever += per_day
            continue
        settled = per_day * window / DAY
        room = max(0.0, settled - on_repo)
        part.update(settled_gb=round(settled, 1), to_grow_gb=round(room, 1),
                    state="growing" if room > 0.05 * max(settled, 1.0) else "steady")
        settling.append((per_day, room))
    answer["parts"] = sorted(parts, key=lambda part: (-part["on_gb"], part["backup_id"], part["file_type"]))
    if young:
        answer["young"] = [f"{part['backup_id']} {part['file_type']}" for part in young]
        answer["young_gb"] = round(sum(part["on_gb"] for part in young), 1)
        answer["not_computed"].append(
            f"{len(young)} file type(s) began less than {settings.growth_window_days} days ago "
            f"({answer['young_gb']} GB on the repository now) - their growth is read from "
            f"{max(part['read_from'] for part in young)}; the forecast leaves them out until then")
    answer.update(in_gb=round(came_in, 2), out_gb=round(went_out, 2), net_gb_per_day=round(
        (came_in - went_out) / settings.growth_window_days, 2))
    if unknown:
        answer["not_computed"].append("no retention known for " + ", ".join(sorted(unknown)[:6])
                                      + (" ..." if len(unknown) > 6 else "") + " (not a backup entry of this repository)")
    if not settling and not forever:
        answer["not_computed"].append(f"no copy reached the repository in the last {settings.growth_window_days} days - "
                                      "its growth is not known, so there is no forecast")
        return answer

    def used_after(day: float) -> float:
        return used + sum(min(rate * day, room) for rate, room in settling) + forever * day

    answer["still_to_grow_gb"] = round(sum(room for _, room in settling), 1)
    answer["settled_used_gb"] = None if forever else round(used_after(HORIZON_LIMIT_DAYS), 1)
    answer["growth_gb_per_day"] = round(sum(rate for rate, room in settling if room > 0) + forever, 2)
    horizon = used_after(settings.forecast_days)
    answer.update(horizon_days=settings.forecast_days, horizon_used_gb=round(horizon, 1),
                  horizon_used_percent=round(100.0 * horizon / total, 1) if total > 0 else None,
                  fits_horizon=horizon < total * settings.critical_used_percent / 100.0)
    # The first day it is full, and the first day it passes the critical level.
    for name, limit in (("full", total), ("critical", total * settings.critical_used_percent / 100.0)):
        if used >= limit:
            answer[f"{name}_on"] = now.date().isoformat()
            continue
        day = next((d for d in range(1, HORIZON_LIMIT_DAYS + 1) if used_after(d) >= limit), None)
        answer[f"{name}_on"] = (now + timedelta(days=day)).date().isoformat() if day else None
        answer[f"{name}_in_days"] = day
    return answer


# --------------------------------------------------------------------------- the page's lines
def lines(backup_entries: Iterable[Mapping[str, Any]], *, flows: Iterable[Mapping[str, Any]],
          readings: Iterable[Mapping[str, Any]], settings: Settings | None, why_no_settings: str = "",
          now: datetime) -> list[dict[str, Any]]:
    """One line per repository - a host and the mount its entries' folders are on - however many there are.

    ``readings``: the repository hosts' ``OS_DISK_USAGE`` mount rows (``server_id``, ``metric_item``, ``message``,
    ``collected_at``), oldest first. Entries of one host whose folders share a mount are one repository: they
    fill the same disk. A host with no reading names its folder and says the size was not read."""
    readings = list(readings)
    flows = list(flows)
    newest: dict[tuple[str, str], Mapping[str, Any]] = {}
    history: dict[tuple[str, str], list[tuple[datetime, float]]] = {}
    for row in readings:
        key = (str(row.get("server_id") or ""), str(row.get("metric_item") or ""))
        usage, moment = usage_of(row), _parse(row.get("collected_at"))
        if usage is None or moment is None:
            continue
        newest[key] = row
        history.setdefault(key, []).append((moment, usage["used_gb"]))
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for repo in repositories(backup_entries):
        mounts = [item for server, item in newest if server == repo["server_id"]]
        mount = mount_for(repo["folder"], mounts)
        key = (repo["server_id"], mount or repo["folder"])
        into = merged.setdefault(key, {"server_id": repo["server_id"], "mount": mount, "folders": [], "entries": [],
                                       "problems": []})
        into["folders"].append(repo["folder"])
        into["entries"].extend(repo["entries"])
        into["problems"].extend(repo["problems"])
    owner = {entry["backup_id"]: key for key, repo in merged.items() for entry in repo["entries"]}
    first_of = {}
    for key in merged:
        first_of.setdefault(key[0], key)
    per_repo: dict[tuple[str, str], list[Mapping[str, Any]]] = {key: [] for key in merged}
    for flow in flows:
        key = owner.get(str(flow.get("backup_id") or "")) or first_of.get(str(flow.get("offload_server_id") or ""))
        if key is not None:
            per_repo[key].append(flow)
    out = []
    for key, repo in sorted(merged.items()):
        reading = newest.get((repo["server_id"], repo["mount"])) if repo["mount"] else None
        if settings is None:
            usage = usage_of(reading)
            line = {"server_id": repo["server_id"], "folder": ", ".join(repo["folders"]), "level": "UNKNOWN",
                    "servers": sorted({e["server_id"] for e in repo["entries"] if e["server_id"]}),
                    "entries": len(repo["entries"]), "not_computed": [why_no_settings or "repository_capacity is not stated"]}
            if usage:
                line.update(total_gb=usage["total_gb"], used_gb=usage["used_gb"], free_gb=usage["free_gb"],
                            used_percent=round(100.0 * usage["used_gb"] / usage["total_gb"], 1) if usage["total_gb"] else None)
        else:
            line = forecast({"server_id": repo["server_id"], "folder": ", ".join(repo["folders"]),
                             "entries": repo["entries"], "problems": repo["problems"]},
                            usage=usage_of(reading), flows=per_repo[key], settings=settings, now=now,
                            history=history.get((repo["server_id"], repo["mount"]), ()))
        line["mount"] = repo["mount"]
        line["read_at"] = str(reading.get("collected_at")) if reading else ""
        out.append(line)
    return out
