"""A run's end read on the clock it started on: its start plus its length on ``time.monotonic()`` (2.5.0, 2.2.0.13).

``backup_runs`` 25517 (``ACME_MSSQL_192_0_2_53_LOG``) started at 2026-12-16T12:00:39Z and ended at 11:59:56Z;
``backup_runs`` 1378 did the same at 2026-11-02 12:00Z. Both times were the worker's wall clock, read twice, and the
worker host's clock is set back about a minute every day at ~12:00Z (Hyper-V TimeSync; chrony steps it forward
again two minutes later): a run that straddles the step ends, by the wall clock, before it began.

The rule is one, not a fallback: the wall clock is read ONCE, when the run starts - that is the moment the run is
known by - and the end is that moment plus the run's length measured on ``time.monotonic()``, which no clock step
moves. So an end is never before its start, whatever the wall clock did in between; and a writer that is handed an
end before its start refuses it by name (:func:`ended_before_started`) rather than storing it.

Values and rules only, as ``lib`` is: the clock is read here, nothing is written.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from dbabrain.lib.coerce import as_utc_datetime

#: The store's moment, to the second - what ``utc_now_text`` writes.
SECONDS = "%Y-%m-%dT%H:%M:%SZ"
#: To the microsecond - an offload run's start, whose natural key ends in it.
MICROSECONDS = "%Y-%m-%dT%H:%M:%S.%fZ"


@dataclass(frozen=True)
class RunClock:
    """When a run started - ``started_at``, UTC text read off the wall clock once - and ``mark``, the
    ``time.monotonic()`` reading taken at that same moment, which its end is measured from."""

    started_at: str
    mark: float

    @classmethod
    def start(cls, *, microseconds: bool = False) -> "RunClock":
        """A run starting now. ``microseconds``: its start written to the microsecond (an offload run's natural key
        ends in its start, and two passes of one entry can begin in the same second)."""
        mark = time.monotonic()
        return cls(datetime.now(timezone.utc).strftime(MICROSECONDS if microseconds else SECONDS), mark)

    def ended_at(self) -> str:
        """The run's end now: its start plus the monotonic time since, written as its start is."""
        return end_after(self.started_at, time.monotonic() - self.mark)


def moment_text(value: Any) -> str | None:
    """A stored moment as UTC text - to the microsecond when it carries some, else to the second; ``None`` when it is
    not a moment. PostgreSQL answers a datetime, SQLite the text it was written as."""
    moment = as_utc_datetime(value)
    if moment is None:
        return None
    moment = moment.astimezone(timezone.utc)
    return moment.strftime(MICROSECONDS if moment.microsecond else SECONDS)


def end_after(started_at: Any, seconds: float) -> str:
    """``started_at`` plus ``seconds``, written to the precision ``started_at`` is written to - so an end is never
    rounded to before its own start. Raises ``ValueError`` for a start that is no moment, or a length below 0: a
    monotonic length never is, and one that is was not measured on that clock."""
    start = as_utc_datetime(started_at)
    if start is None:
        raise ValueError(f"a run's start must be a UTC moment; got {started_at!r}")
    if seconds < 0:
        raise ValueError(f"a run's length on the monotonic clock is never below 0; got {seconds!r} s")
    end = start.astimezone(timezone.utc) + timedelta(seconds=seconds)
    precise = ("." in started_at) if isinstance(started_at, str) else bool(start.microsecond)
    return end.strftime(MICROSECONDS if precise else SECONDS)


def ended_before_started(started_at: Any, ended_at: Any) -> bool:
    """Whether ``ended_at`` is before ``started_at`` - both read as UTC moments; ``False`` when either is none (an
    open run has no end, and a start that is not a moment is refused where it is written)."""
    start, end = as_utc_datetime(started_at), as_utc_datetime(ended_at)
    return start is not None and end is not None and end < start


def refused_end(table: str, key: str, run_id: Any, started_at: Any, ended_at: Any) -> str:
    """The refusal of a run row whose end is before its start, naming both moments and why it cannot be."""
    return (f"{table} {key} {run_id}: ended_at {moment_text(ended_at) or ended_at} is before its started_at "
            f"{moment_text(started_at) or started_at} - a run's end is its start plus its length on the monotonic "
            "clock (lib.run_clock), never a second reading of a wall clock that can be set back. Nothing was written.")
