"""How often a restore drill is meant to run - its tier (0.35.0, 1.248).

Gap G8 (2026-10-30): the scenario drills daily, weekly and monthly, and dbabrain had no word for which a drill was. A
schedule alone does not say it: a monthly drill is ``from_day: 1, to_day: 1``, the first Sunday is ``from_day: 1,
to_day: 7, weekdays: [7]`` - ``time_window`` already holds both. So a restore entry states its ``tier``, the run records
it (``restore_runs.tier``) and the restore page shows it beside the drill.

It judges nothing (2.7.0.44). The deadlines this module held - 26 hours, 7.5 days, 32 days - were a second rule beside
the SLA's, for the same databases: how old a proof may be is :mod:`dbabrain.db.restore_drill`'s to say, once.
"""

from __future__ import annotations

from typing import Any

from dbabrain.lib import errors

__all__ = ["TIERS", "TierError", "parse_tier"]

TIERS = ("daily", "weekly", "monthly")


class TierError(errors.ConfigError):
    """A ``tier`` that is not one of :data:`TIERS`."""


def parse_tier(value: Any, *, where: str = "tier") -> str | None:
    """The entry's ``tier``, lower-cased; ``None`` when it states none (a drill nobody tiered)."""
    if value is None or value == "":
        return None
    text = str(value).strip().lower()
    if text not in TIERS:
        raise TierError(f"{where} must be one of {', '.join(TIERS)} (or absent); got {value!r}.")
    return text
