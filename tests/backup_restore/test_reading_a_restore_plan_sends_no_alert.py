"""Reading a restore plan sends no alert (2.7.0.13, ORD 531).

On 2026-12-19 08:21Z the MCP's ``check-instance`` view ``restore`` - a read-only plan, which the node runs as
``backup_restore restore-workflow --restore-id <id> --dry-run`` - was asked for a ``restore_id`` not yet registered.
The plan could not be made, and the command's failure path sent a CRITICAL *Restore workflow FAILED ... No
backup_restore entry found* to Telegram: an alert for a read in which nothing ran. A plan that cannot be made answers
so to its caller only. And the dry run's pass closes nothing and reports nothing either: the reaper of runs past their
timeout (which alerts) and the sweep of ended runs (which writes) belong to the next pass that runs.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import cli, schedule
from dbabrain.backup_restore import workflow as workflow_module
from dbabrain.lib.config import DbaBrainConfig


@pytest.fixture
def node(tmp_path, monkeypatch):
    """An empty tool root, with what `main` does around a command stubbed: no log, no store; the events it emits."""
    (tmp_path / "data").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "load_config", lambda _path: DbaBrainConfig(
        log_dir=tmp_path / "logs", runtime_dir=tmp_path / "runtime",
        sqlite_path=tmp_path / "runtime" / "dbabrain.sqlite"))
    monkeypatch.setattr(cli, "patch_stdout", lambda *a, **k: None)
    monkeypatch.setattr(cli, "setup_app_logger", lambda *a, **k: None)
    emitted: list[dict] = []
    monkeypatch.setattr(cli, "emit_backup_restore_event", lambda **k: emitted.append(k))
    return emitted


def test_a_plan_asked_for_an_entry_not_registered_answers_its_caller_and_alerts_no_one(node, capsys):
    code = cli.main(["restore-workflow", "--config", "config.json", "--restore-id", "NOT_YET_REGISTERED",
                     "--dry-run"])

    assert code == 1
    assert node == [], "no event, so no Telegram message and no job_runs row: nothing ran"
    assert "ERROR:" in capsys.readouterr().err, "the caller is told why the plan could not be made"


def test_the_same_entry_asked_for_a_real_restore_is_still_said(node, capsys):
    """Scope, not an exception: a restore that was asked to run and could not start is the run's own failure."""
    assert cli.main(["restore-workflow", "--config", "config.json", "--restore-id", "NOT_YET_REGISTERED"]) == 1

    [error] = node
    assert (error["phase"], error["level"]) == ("ERROR", "critical")
    capsys.readouterr()


def test_a_dry_run_pass_closes_no_run_and_reports_no_timeout(monkeypatch, tmp_path):
    entry = SimpleNamespace(restore_id="PG_DRILL", db_type="postgresql", job_code="backup_restore.restore_job.PG_DRILL",
                            active=True, notify=None, time_window=SimpleNamespace(timeout=60))
    monkeypatch.setattr(workflow_module, "retired_smb_entries", lambda _path: {})
    monkeypatch.setattr(workflow_module, "load_script_restores", lambda _path: [entry])
    monkeypatch.setattr(workflow_module, "unusable_reason", lambda *a: "")
    store = SimpleNamespace(fetch_latest_job_runs_by_job_code=lambda: {})
    monkeypatch.setattr(workflow_module.DbaBrainStore, "from_config", classmethod(lambda cls, config, **_: store))
    touched: list[str] = []
    monkeypatch.setattr(schedule, "reap_stale_runs", lambda **k: touched.append("reap") or [])
    monkeypatch.setattr(schedule, "close_ended_restore_runs", lambda **k: touched.append("sweep") or [])
    monkeypatch.setattr(workflow_module, "_dry_run_plan", lambda job, **k: {"restore_id": job.restore_id,
                                                                            "status": "dry-run", "said": "planned"})

    summary = workflow_module.run_scheduled_restores(app_config=SimpleNamespace(), config_path="x", dry_run=True,
                                                     restore_id="PG_DRILL", force=True, on_demand=True)

    assert touched == [], "a plan reads: the reaper (which alerts) and the sweep (which writes) wait for a real pass"
    assert summary["timed_out"] == [] and summary["restores"][0]["said"] == "planned"
