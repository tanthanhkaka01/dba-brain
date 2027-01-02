"""When does this disk run out? The free space of the last two weeks, one read a day, turned into a date.

Every report answers "how full is it now". A volume days from full and one that has been flat for a month look the same
there: a number with no direction. The store holds the rest of the answer.

Two forecasts of one disk stood on one page until 2.11, and the one that alerted was the wrong one: it counted what the
databases grew, 27 MB a day, and not what else filled the disk, 3.1 GB a day. The other was made by the page from a week
of samples, told nobody, and began again whenever some gigabytes came free. Now the metric ``OS_DISK_DAYS_TO_FULL`` makes
one, on every host, and the page draws it.

* **One read a day**, the newest of each: a backup that is written and deleted every night is no growth.
* **The median of every pair of days**, not a fitted line: one step of 300 GB would decide a line's direction.
* **A cleanup is no growth backwards.** Free space that rises by a large step once in the period was somebody's doing: the
  pairs that span it are left out, and both sides of it still count. A step that comes twice or more is how the disk is
  used - a job that clears it every week - and then what is left over the whole period is what counts.
* **No guess.** Under :data:`MIN_DAYS` days there is no forecast, and that is said: "never full" of two samples is the
  most dangerous thing this could say.

How near is a finding, and what must stay free, are ``data/capacity_policy.json``. Pure.
"""

from __future__ import annotations

import datetime
import statistics
from typing import Any, Sequence

__all__ = ["CRITICAL_DAYS", "MIN_DAYS", "WARNING_DAYS", "forecast", "horizons", "reserve_gb", "rule_for", "said", "severity_for", "state_horizons"]

#: Fewest days that make a forecast.
MIN_DAYS = 7
#: A rise from one day to the next is a cleanup from this share of the volume on, and this many times what a day usually
#: moves: some gigabytes that come free are no cleanup.
CLEANUP_SHARE, CLEANUP_TIMES = 0.05, 5
#: What a node whose capacity_policy.json states no horizon is held to.
CRITICAL_DAYS, WARNING_DAYS = 7, 30


def rule_for(server_id: str = "", item: str = "", policy: dict | None = None) -> dict[str, Any]:
    """The horizons and reserve that apply to one volume: the first matching override, else the
    defaults. A 4 TB data volume and a 60 GB system volume are not the same problem, so the
    thresholds are addressable per ``(server_id, item)`` without touching code. ``L:\\`` and ``L:`` are one volume."""
    def volume(name: Any) -> str:
        text = str(name or "").strip().lower()
        return text.rstrip("\\/") or text

    policy = policy or {}
    rule: dict[str, Any] = dict(policy.get("defaults") or {})
    for override in policy.get("overrides") or []:
        wanted_server = str(override.get("server_id") or "").strip().lower()
        wanted_item = volume(override.get("item"))
        if wanted_server and wanted_server != str(server_id or "").strip().lower():
            continue
        if wanted_item and wanted_item != volume(item):
            continue
        rule.update({k: v for k, v in override.items() if not k.startswith("_")})
        break
    return rule


def horizons(policy: dict | None = None, *, server_id: str = "", item: str = "") -> tuple[int, int]:
    """``(critical_days, warning_days)`` — how close to full is worth saying out loud."""
    rule = rule_for(server_id, item, policy)
    return (
        int(rule.get("critical_days_to_full") or CRITICAL_DAYS),
        int(rule.get("warning_days_to_full") or WARNING_DAYS),
    )


def reserve_gb(policy: dict | None = None, *, server_id: str = "", item: str = "") -> float:
    """Free space that does not count as usable — "full" is reaching this, not zero."""
    return float(rule_for(server_id, item, policy).get("reserve_gb", 0) or 0)


def _cleanups(free: Sequence[float], total: float) -> list[int]:
    """The places in ``free`` right after a rise that is somebody's cleanup."""
    steps = [after - before for before, after in zip(free, free[1:])]
    usual = statistics.median(abs(step) for step in steps) if steps else 0.0
    return [place + 1 for place, step in enumerate(steps) if step > max(CLEANUP_SHARE * total, CLEANUP_TIMES * usual)]


def forecast(days: Sequence[tuple[str, float]], *, total: float, reserve: float = 0.0) -> dict[str, Any]:
    """``days`` is ``[("2026-12-30", free GB)]``, oldest first, one a day; ``total`` the volume's size, ``reserve`` what must stay free.

    ``{days_read, since, free, per_day, days_to_full, cleaned_on}``: ``per_day`` in GB, below 0 where it fills, ``None``
    under :data:`MIN_DAYS`; ``days_to_full`` is ``None`` for a volume that does not fill."""
    free = [value for _day, value in days]
    out: dict[str, Any] = {"days_read": len(days), "since": days[0][0] if days else "", "free": free[-1] if free else None,
                           "per_day": None, "days_to_full": None, "cleaned_on": ""}
    if len(days) < MIN_DAYS:
        return out
    at = [datetime.date.fromisoformat(day).toordinal() for day, _value in days]
    cleanups = _cleanups(free, total)
    cut = cleanups[0] if len(cleanups) == 1 else 0
    if cut:
        out["cleaned_on"] = days[cut][0]
    per_day = statistics.median((free[later] - free[first]) / (at[later] - at[first])
                                for first in range(len(days)) for later in range(first + 1, len(days))
                                if (first < cut) == (later < cut))
    out["per_day"] = round(per_day, 3)
    if per_day < 0:
        out["days_to_full"] = round(max(0.0, free[-1] - reserve) / -per_day, 1)
    return out


def state_horizons(document: dict[str, Any], shipped: dict[str, Any]) -> list[dict[str, str]]:
    """The horizons a node was given before 2.11, 30 days for CRITICAL and 90 for WARNING, brought to the shipped ones: nobody was
    alerted by them until then, and a disk that is full in 25 days would be CRITICAL. A node's own numbers stay. What
    ``upgrade-config`` (``report-texts``) runs."""
    ours = ((shipped or {}).get("capacity_policy") or {}).get("defaults") or {}
    stated = document.get("capacity_policy") if isinstance(document, dict) else None
    defaults = stated.get("defaults") if isinstance(stated, dict) else None
    names = ("critical_days_to_full", "warning_days_to_full")
    if not isinstance(defaults, dict) or [defaults.get(name) for name in names] != [30, 90] or not all(name in ours for name in names):
        return []
    defaults.update({name: ours[name] for name in names})
    return [{"where": "capacity_policy.defaults", "field": name, "value": f"{ours[name]} (the shipped value)"} for name in names]


def severity_for(days_to_full: float | None, policy: dict | None = None,
                 *, server_id: str = "", item: str = "") -> str:
    """CRITICAL / WARNING / OK for a projected exhaustion date."""
    if days_to_full is None:
        return "OK"
    critical_days, warning_days = horizons(policy, server_id=server_id, item=item)
    if days_to_full < critical_days:
        return "CRITICAL"
    if days_to_full < warning_days:
        return "WARNING"
    return "OK"


def said(result: dict[str, Any]) -> str:
    """The forecast in a sentence, the refusal too. No comma in it: it goes into a metric's message, where one ends a field."""
    if result["per_day"] is None:
        return f"no forecast yet: free space of {result['days_read']} day(s) is stored and it takes {MIN_DAYS}"
    per_day = result["per_day"]
    cleaned = f"; the room that was freed on {result['cleaned_on']} is not counted" if result["cleaned_on"] else ""
    if result["days_to_full"] is None:
        return f"does not fill: {per_day:+.2f} GB a day over {result['days_read']} days{cleaned}"
    return f"loses {-per_day:.2f} GB a day over {result['days_read']} days since {result['since']}{cleaned}"
