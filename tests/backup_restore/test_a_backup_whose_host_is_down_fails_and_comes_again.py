"""A backup whose database host is down ends as a failure that says so, and the job comes again (UC-230-TC18).

The run is whole here but for the address: the app hands the request to ``common backup-database`` in a process of its own, and that one tries
a port of this machine where nothing listens.
"""

from __future__ import annotations

import socket
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from dbabrain.backup_restore import backup as backup_module
from dbabrain.lib.run_clock import RunClock
from dbabrain.lib.time_window import TimeWindow
from tests.backup_restore.test_backup_jobs import _job_and_target, _run_row


def _nobody_listens() -> int:
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        return held.getsockname()[1]


def test_the_run_says_the_host_was_not_reached_records_no_file_and_the_job_is_due_again(monkeypatch):
    job, target = _job_and_target(env={"BACKUP_LEVEL": "full", "BACKUP_FILES_READABLE_BY": "owner"},
                                  time_window=TimeWindow(repeat_interval=86400, retry_interval=3600, timeout=60))
    target = replace(target, host="127.0.0.1", port=_nobody_listens(), password_ref="HOST_LOGIN")
    recorded: list[dict] = []
    monkeypatch.setattr(backup_module, "_adopt_dead_runs", lambda *_a, **_k: None)
    monkeypatch.setattr(backup_module, "require_job_stated", lambda _job: None)
    monkeypatch.setattr(backup_module, "resolve_backup_target", lambda *_a, **_k: target)
    monkeypatch.setattr(backup_module, "_load_secrets", lambda *_a, **_k: {"HOST_LOGIN": "made-up"})
    monkeypatch.setattr(backup_module, "export_for_backup", lambda *_a, **_k: None)
    began = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    outcome = backup_module.run_claimed_backup_job(
        job, log_id=41, clock=RunClock(began, time.monotonic()),
        app_config=SimpleNamespace(sqlite_path=":memory:"), config_path="x", store=SimpleNamespace(fetch_job_run=lambda _id: None),
        catalog=SimpleNamespace(record_backup=lambda **k: recorded.append(k) or 1, last_file_name=lambda **_k: ""))

    assert outcome.result.status != "done" and "127.0.0.1" in outcome.message, outcome.message
    assert not [item for item in recorded if item.get("files")]
    after_a_minute, after_the_retry = (_run_row(status="ERROR", minutes_ago=minutes) for minutes in (1, 61))
    due = lambda row: backup_module.select_due_backup_jobs(jobs=[job], latest_runs={job.job_code: row})  # noqa: E731
    assert due(after_a_minute) == [] and due(after_the_retry) == [job]
    assert timedelta(seconds=job.time_window.retry_interval) < timedelta(seconds=job.time_window.repeat_interval), "sooner than its next round"
