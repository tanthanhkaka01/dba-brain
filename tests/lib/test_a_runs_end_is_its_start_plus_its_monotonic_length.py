"""A run's end is its start plus its length on the monotonic clock, so it is never before its start (2.5.0, 2.2.0.13).

``backup_runs`` 25517 started at 2026-12-16T12:00:39Z and was stored ending at 11:59:56Z: both moments were the
worker's wall clock, read twice, and the worker host's clock is set back about a minute every day at ~12:00Z. The
wall clock is now read once, at the start; the end is that start plus ``time.monotonic()``'s length, which no clock
step moves. What a writer is handed out of order is named and refused, never stored.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from dbabrain.lib import run_clock
from dbabrain.lib.run_clock import RunClock


def test_an_end_is_the_start_plus_the_monotonic_length_whatever_the_wall_clock_did(monkeypatch):
    clock = RunClock("2026-12-16T12:00:39Z", 1000.0)
    # The wall clock stepped back 67 s while the run went on; the monotonic clock went on 23.5 s.
    monkeypatch.setattr(run_clock.time, "monotonic", lambda: 1023.5)

    assert clock.ended_at() == "2026-12-16T12:01:02Z"
    assert not run_clock.ended_before_started(clock.started_at, clock.ended_at())


def test_a_clock_started_now_ends_at_or_after_its_own_start():
    clock = RunClock.start()

    assert clock.started_at.endswith("Z") and "." not in clock.started_at
    assert not run_clock.ended_before_started(clock.started_at, clock.ended_at())


def test_an_offload_clock_keeps_its_microseconds_in_its_end(monkeypatch):
    clock = RunClock.start(microseconds=True)
    monkeypatch.setattr(run_clock.time, "monotonic", lambda: clock.mark + 0.25)

    assert "." in clock.started_at and "." in clock.ended_at()
    assert clock.ended_at() > clock.started_at


def test_an_end_is_written_to_the_precision_of_its_start_and_never_rounded_before_it():
    assert run_clock.end_after("2026-12-16T12:00:39Z", 0.4) == "2026-12-16T12:00:39Z"
    assert run_clock.end_after("2026-12-16T12:00:39.500000Z", 0.6) == "2026-12-16T12:00:40.100000Z"
    assert run_clock.end_after(datetime(2026, 12, 16, 12, 0, 39, tzinfo=timezone.utc), 23.5) == "2026-12-16T12:01:02Z"


@pytest.mark.parametrize("start, seconds", [("not a moment", 1.0), ("2026-12-16T12:00:39Z", -1.0)],
                         ids=["a start that is no moment", "a length below zero"])
def test_an_end_that_cannot_be_measured_is_refused(start, seconds):
    with pytest.raises(ValueError):
        run_clock.end_after(start, seconds)


def test_an_end_before_its_start_is_named_with_both_moments():
    assert run_clock.ended_before_started("2026-12-16T12:00:39Z", "2026-12-16T11:59:56Z")
    assert not run_clock.ended_before_started("2026-12-16T12:00:39Z", "2026-12-16T12:00:39Z")
    assert not run_clock.ended_before_started("2026-12-16T12:00:39Z", None), "an open run has no end to judge"

    said = run_clock.refused_end("backup_runs", "backup_run_id", 25517, "2026-12-16T12:00:39Z",
                                 "2026-12-16T11:59:56Z")

    assert "backup_runs backup_run_id 25517" in said and "11:59:56Z" in said and "12:00:39Z" in said
    assert "Nothing was written" in said
