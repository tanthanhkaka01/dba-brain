"""A backup run ends on the clock it was claimed on, so its record never ends before it began (2.5.0, 2.2.0.13).

``backup_runs`` 25517 started at 2026-12-16T12:00:39Z and was stored ending at 11:59:56Z: the claim read the
worker's wall clock, the run read it again at its end, and between the two the worker host's clock was set back
~67 s (Hyper-V TimeSync, daily at ~12:00Z). The claim now hands the run its clock; the run's end - the catalog's
``ended_at``, every file's ``backup_ended_at``, the job's ``finished_at`` - is its start plus its length on the
monotonic clock.
"""

from __future__ import annotations

from types import SimpleNamespace

from dbabrain.backup_restore import backup as backup_module
from dbabrain.lib import run_clock
from dbabrain.lib.run_clock import RunClock
from tests.backup_restore.test_an_async_run_never_repeats_a_job_another_run_finished import _backup_job

STARTED = "2026-12-16T12:00:39Z"


def _run(monkeypatch, *, stepped_back_to: str):
    """One LOG run whose wall clock reads ``stepped_back_to`` at its end, 23 s after its claim by the monotonic
    clock; what the catalog was handed."""
    job = _backup_job("ACME_MSSQL_192_0_2_53_LOG")
    recorded: list[dict] = []
    monkeypatch.setattr(backup_module, "_adopt_dead_runs", lambda *_a, **_k: None)
    monkeypatch.setattr(backup_module, "require_job_stated", lambda _j: None)
    monkeypatch.setattr(backup_module, "resolve_backup_target", lambda *_a, **_k: None)
    monkeypatch.setattr(backup_module, "export_for_backup", lambda *a, **k: None)
    monkeypatch.setattr(backup_module, "execute_backup_job", lambda item, **_k: backup_module.BackupRunResult(
        job=item, status="done", exit_code=0, duration_ms=21_000, stdout="", stderr="", error_text=None, files=[]))
    monkeypatch.setattr(backup_module, "utc_now_text", lambda: stepped_back_to)
    monkeypatch.setattr(run_clock.time, "monotonic", lambda: 1023.0)
    outcome = backup_module.run_claimed_backup_job(
        job, log_id=41, clock=RunClock(STARTED, 1000.0), app_config=SimpleNamespace(sqlite_path=":memory:"),
        config_path="x", store=SimpleNamespace(fetch_job_run=lambda _id: None),
        catalog=SimpleNamespace(record_backup=lambda **k: recorded.append(k["run"]) or 1,
                                last_file_name=lambda **_k: ""), dry_run=True)
    return outcome, recorded


def test_a_run_that_straddles_the_daily_step_back_ends_after_it_started(monkeypatch):
    outcome, recorded = _run(monkeypatch, stepped_back_to="2026-12-16T11:59:56Z")

    assert outcome.started_at == STARTED and outcome.finished_at == "2026-12-16T12:01:02Z"
    assert (recorded[0]["started_at"], recorded[0]["ended_at"]) == (STARTED, "2026-12-16T12:01:02Z")
    assert not run_clock.ended_before_started(recorded[0]["started_at"], recorded[0]["ended_at"])


def test_the_claim_hands_the_run_the_clock_its_start_was_read_on(monkeypatch):
    claimed: list = []
    store = SimpleNamespace(insert_job_run=lambda row: claimed.append(row) or 7)
    monkeypatch.setattr(backup_module.schedule, "taken_since", lambda *_a: False)

    log_id, clock, skipped = backup_module.claim_backup_job(_backup_job("E"), store=store, listed_at=STARTED,
                                                            force=False)

    assert (log_id, skipped) == (7, {})
    assert isinstance(clock, RunClock) and claimed[0].started_at == clock.started_at
