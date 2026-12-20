"""A backup the transport cut off at its timeout is stopped on its host, and the run says so.

A timeout only stops the *waiting*. On 2026-12-10 50.253's first LOG backup was cut at 1800 s; its
script went on, and backed up eight more databases at the same time as the next run of the same
entry. The server then held two runs' files while the catalog held one run's, and every log chain
of the instance had a link no restore would find. So a timed-out run is stopped where it runs - its
process tree, then its sessions, the way the operator's ``backup-stop`` does - and its error says
what was stopped and that the files it wrote before need ``catalog-backfill``. A run that could not
be stopped is CRITICAL: the next run would start beside it.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

from dbabrain.backup_restore import backup as backup_module
from dbabrain.lib.run_clock import RunClock
from tests.backup_restore.test_an_async_run_never_repeats_a_job_another_run_finished import _backup_job


def _run(monkeypatch, *, result, stop_answer=None, stop_raises=None):
    """One claimed run of an entry whose script answered ``result``; ``backup-stop`` answers ``stop_answer``."""
    job = _backup_job("SRV_LOG")
    asked: list[tuple[str, dict]] = []
    monkeypatch.setattr(backup_module, "resolve_backup_target", lambda *a, **k: None)
    monkeypatch.setattr(backup_module, "export_for_backup", lambda *a, **k: None)
    monkeypatch.setattr(backup_module, "_backup_request",
                        lambda *a, **k: {"db_type": "sqlserver", "host": {"host": "192.0.2.10"}, "env": {}})
    monkeypatch.setattr(backup_module, "execute_backup_job", lambda item, **_k: result(item))

    def stop(command, request, **_k):
        asked.append((command, request))
        if stop_raises is not None:
            raise stop_raises
        return bool((stop_answer or {}).get("stopped")), dict(stop_answer or {}), None

    monkeypatch.setattr(backup_module.common_cli, "run_allowing_failure", stop)
    outcome = backup_module.run_claimed_backup_job(
        job, log_id=41, clock=RunClock("2026-12-10T12:19:46Z", time.monotonic()),
        app_config=SimpleNamespace(sqlite_path=":memory:"),
        config_path="x", store=SimpleNamespace(fetch_job_run=lambda _id: None),
        catalog=SimpleNamespace(record_backup=lambda **_k: 1, last_file_name=lambda **_k: ""))
    return outcome, asked


def _timed_out(item):
    return backup_module.BackupRunResult(
        job=item, status="error", exit_code=None, duration_ms=1_800_000, stdout="", stderr="",
        error_text="WinRM command timed out after 1800 seconds on 192.0.2.10.", timed_out=True)


def test_a_run_cut_off_at_its_timeout_is_stopped_on_its_host_by_its_run_tag(monkeypatch):
    outcome, asked = _run(monkeypatch, result=_timed_out,
                          stop_answer={"stopped": True, "killed": [4242, 4243], "sessions_killed": [{"session_id": 77, "database": "APPDB"}]})

    assert [command for command, _ in asked] == ["backup-stop"]
    assert asked[0][1]["run_tag"] == "SRV_LOG_41"
    assert outcome.result.status == "error"
    assert outcome.metadata["timeout_stop"]["stopped"] is True


def test_its_error_says_it_was_stopped_and_names_catalog_backfill(monkeypatch):
    outcome, _ = _run(monkeypatch, result=_timed_out,
                      stop_answer={"stopped": True, "killed": [4242], "sessions_killed": []})

    assert "timed out after 1800 seconds" in outcome.result.error_text
    assert "stopped on the host (1 process(es), 0 session(s) ended)" in outcome.result.error_text
    assert "catalog-backfill --backup-id SRV_LOG" in outcome.result.error_text
    assert outcome.level == "error"


def test_a_run_that_could_not_be_stopped_is_critical(monkeypatch):
    outcome, _ = _run(monkeypatch, result=_timed_out,
                      stop_answer={"stopped": False, "process_alive": True, "error": "pid 4242 still alive"})

    assert "NOT stopped on the host" in outcome.result.error_text
    assert "pid 4242 still alive" in outcome.result.error_text
    assert outcome.level == "critical"


def test_a_stop_that_could_not_run_is_said_on_the_run_and_is_critical(monkeypatch):
    outcome, _ = _run(monkeypatch, result=_timed_out, stop_raises=OSError("host unreachable"))

    assert "NOT stopped on the host" in outcome.result.error_text
    assert "host unreachable" in outcome.result.error_text
    assert outcome.level == "critical"


def test_a_backup_that_failed_without_a_timeout_stops_nothing(monkeypatch):
    def failed(item):
        return backup_module.BackupRunResult(job=item, status="error", exit_code=1, duration_ms=5,
                                             stdout="", stderr="Msg 3013", error_text="Msg 3013")

    outcome, asked = _run(monkeypatch, result=failed)

    assert asked == []
    assert "timeout_stop" not in outcome.metadata
    assert outcome.result.error_text == "Msg 3013"
