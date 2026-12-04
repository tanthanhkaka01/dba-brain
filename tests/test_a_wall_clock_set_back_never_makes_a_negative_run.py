"""A wall clock set back never makes a run "finish before it started".

On 2026-12-03 at 12:00Z the worker's Hyper-V host set the guest's clock back 57 s (it did the same at
the same hour the day before; chrony stepped it forward again two minutes later). The daemon measured
each run by the wall clock, so a run that straddled the step ended with a negative ``duration_ms``; the
typed store's ``CHECK (duration_ms >= 0)`` refused the row, the error stopped the daemon, the container
restarted, and a sealed worker that restarts waits locked - nothing ran for two hours.

A run's length is measured by the monotonic clock, and the store never writes a length below 0: one
row is never worth a stopped daemon.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from io import StringIO
from pathlib import Path

from dbabrain.db import DbaBrainStore
from dbabrain.db.ai_assist_store import _known
from dbabrain.db.job_runs import JobRun
from dbabrain.jobs import daemon
from dbabrain.lib.time_window import TimeWindow


class _Process:
    pid = 4242
    returncode = 0

    def poll(self):
        return 0


class _Store:
    def __init__(self):
        self.updated = []

    def update_job_run(self, **kwargs):
        self.updated.append(kwargs)


def _running(tmp_path: Path, *, started_at: datetime, started_monotonic: float | None):
    command = daemon.AppCommand(
        app_command_id="APP-METRICS", app_code="APP-METRICS", app_name="metrics", display_name="Metrics",
        log_scope="metrics", working_dir=".", command_text="metrics",
        time_window=TimeWindow(from_day=1, to_day=31, from_hour=0, to_hour=23, repeat_interval=1, timeout=3600),
        active=True)
    return {command.app_command_id: daemon.RunningAppCommand(
        app_command=command, process=_Process(), started_at=started_at, log_id=7, working_dir=Path("."),
        logs_dir=tmp_path / "logs", stdout_file=StringIO(""), stderr_file=StringIO(""),
        started_monotonic=started_monotonic)}


def test_a_run_is_measured_by_the_monotonic_clock_when_the_wall_clock_was_set_back(tmp_path):
    # The wall clock says the run starts a minute from now - what a step back of 60 s looks like.
    running = _running(tmp_path, started_at=datetime.now(timezone.utc) + timedelta(seconds=60),
                       started_monotonic=time.monotonic() - 5)
    store = _Store()

    daemon.collect_running_commands(store=store, logger=None, running_commands=running)

    assert store.updated[0]["status"] == "done"
    assert 4_000 <= store.updated[0]["duration_ms"] < 60_000


def test_a_run_with_no_monotonic_start_reads_zero_not_a_negative_length(tmp_path):
    running = _running(tmp_path, started_at=datetime.now(timezone.utc) + timedelta(seconds=60), started_monotonic=None)
    store = _Store()

    daemon.collect_running_commands(store=store, logger=None, running_commands=running)

    assert store.updated[0]["duration_ms"] == 0


def test_the_store_writes_a_negative_length_as_zero_instead_of_refusing_the_row(tmp_path):
    store = DbaBrainStore(tmp_path / "runtime.sqlite")
    store.initialize()

    inserted = store.insert_job_run(JobRun(job_code="APP-METRICS", level="logging", status="done", message="ran",
                                           duration_ms=-56_000))
    updated = store.insert_job_run(JobRun(job_code="APP-SQL_TASKS", level="logging", status="running", message="runs"))
    store.update_job_run(log_id=updated, level="logging", status="done", message="ran", duration_ms=-57_000)

    with store.connect() as conn:
        lengths = {row["log_id"]: row["duration_ms"] for row in conn.execute(
            "SELECT log_id, duration_ms FROM job_runs WHERE log_id IN (?, ?);", (inserted, updated)).fetchall()}
    assert lengths == {inserted: 0, updated: 0}


def test_the_assistants_call_and_tool_rows_write_a_negative_length_as_zero():
    assert _known("ai_api_calls", {"duration_ms": -57_000})["duration_ms"] == 0
    assert _known("ai_tool_runs", {"duration_ms": -1})["duration_ms"] == 0
    assert _known("ai_tool_runs", {"duration_ms": 1_250})["duration_ms"] == 1_250
    assert "duration_ms" not in _known("ai_requests", {"status": "done"})
