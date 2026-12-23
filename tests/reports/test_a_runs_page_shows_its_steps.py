"""A run's page shows its steps: which one failed, and whether it is recovered (2.5.0, item 2.2.0.5 S7).

Since 2.5.0 every backup and every restore runs its kind's list of steps from the store, each a ``run_steps`` row
marked recoverable or not. A failed restore's page said only the run's error - not at which step it stopped, nor
whether running the same ``restore_id`` again would carry it on. So the Restores table (the fleet's and a server's)
says the step a run failed at and how it is recovered, and folds the run's steps as they ran; a run from before 2.5.0
holds none, and none are invented. The backup section says which backup steps failed and still wait for the next
backup of their kind to carry them on - a step a later backup carried on is no longer listed.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from dbabrain.db import flow_steps as FS
from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.reports import backup_catalog_sections as sections
from dbabrain.reports import restores_table

SERVER, TARGET = "ACME-192-0-2-197", "LAB-192-0-2-136"
NOW = "2026-12-19T01:00:00Z"
SHARED_JS = Path(__file__).resolve().parents[2] / "dbabrain" / "reports" / "templates" / "backup_files.js"
NODE = shutil.which("node")


@pytest.fixture
def catalog(tmp_path):
    store = BackupCatalogStore(tmp_path / "catalog.sqlite")
    store.initialize()
    return store


def _restore_failed_at(catalog, step_code, *, error="RESTORE LOG is terminating abnormally"):
    run = catalog.start_restore_run(action="restore", restore_id="SALES_TO_LAB", source_server_id=SERVER,
                                    target_server_id=TARGET, copy_max_retry=3, started_at=NOW)
    with catalog.connect() as conn:
        kind = FS.live_kinds(conn)["restore.sqlserver"]
        names = {step["code"]: step["name"] for step in FS.live_steps(conn).values()}
        failed_at = next(item["number"] for item in kind["steps"] if item["step"] == step_code)
        FS.write_run_steps(conn, kind=kind, restore_run_id=run, now=NOW, rows=[
            {"number": item["number"], "step": item["step"], "name": names[item["step"]],
             "state": "done" if item["number"] < failed_at else "failed" if item["number"] == failed_at else "planned",
             "error_text": error if item["number"] == failed_at else ""} for item in kind["steps"]])
        recoverable = FS.live_steps(conn)[step_code]["recoverable"]
    catalog.set_restore_run(run, phase="error", ended_at=NOW, error_text=error)
    return run, failed_at, names[step_code], recoverable


def _restores(catalog):
    return sections.build_restores(catalog.restore_history(server_id=SERVER))


def test_a_failed_restore_names_the_step_it_failed_at_and_whether_a_rerun_recovers_it(catalog):
    run, number, name, recoverable = _restore_failed_at(catalog, "restore_log")

    (item,) = _restores(catalog)

    assert item["failedStep"]["number"] == number and item["failedStep"]["name"] == name
    assert item["failedStep"]["recoverable"] == recoverable
    html = restores_table.restores_table([item], empty="none")
    assert f"at step {number} {name}" in html
    assert restores_table.RECOVERS[recoverable] in html


def test_the_run_folds_its_steps_as_they_ran(catalog):
    _run, number, _name, _r = _restore_failed_at(catalog, "restore_log")

    (item,) = _restores(catalog)

    states = [step["state"] for step in item["runSteps"]]
    assert states[:number] == ["done"] * number and states[number] == "failed"
    assert set(states[number + 1:]) == {"planned"}
    html = restores_table.restores_table([item], empty="none")
    assert "the steps of its list, as they ran" in html
    assert "<td class='st-failed'>failed - RESTORE LOG is terminating abnormally</td>" in html


def test_a_restore_from_before_its_steps_were_kept_shows_none_and_invents_none(catalog):
    run = catalog.start_restore_run(action="restore", restore_id="OLD", source_server_id=SERVER,
                                    target_server_id=TARGET, copy_max_retry=3, started_at=NOW)
    catalog.set_restore_run(run, phase="error", ended_at=NOW, error_text="it failed")

    (item,) = _restores(catalog)

    assert item["runSteps"] == [] and item["failedStep"] is None
    html = restores_table.restores_table([item], empty="none")
    assert "at step" not in html and "the steps of its list" not in html


def _backup_failed_at_its_copy(catalog):
    run_id = catalog.start_backup_run(backup_id="SRC_LOG", job_run_id=900, server_id=SERVER, engine="sqlserver",
                                      level="log", started_at=NOW)
    with catalog.connect() as conn:
        kind = FS.live_kinds(conn)["backup.sqlserver.log"]
        names = {step["code"]: step["name"] for step in FS.live_steps(conn).values()}
        failed_at = next(item["number"] for item in kind["steps"] if item["step"] == "copy_done")
        FS.write_run_steps(conn, kind=kind, backup_run_id=run_id, now=NOW, rows=[
            {"number": item["number"], "step": item["step"], "name": names[item["step"]],
             "state": "failed" if item["step"] == "copy_done" else "done" if item["number"] < failed_at else "planned",
             "error_text": "the repository did not answer" if item["step"] == "copy_done" else ""}
            for item in kind["steps"]])
    return run_id, failed_at, names["copy_done"]


def test_a_backup_step_left_open_is_listed_for_its_server(catalog):
    run_id, number, name = _backup_failed_at_its_copy(catalog)

    (step,) = sections.build_open_steps(catalog.open_backup_steps(server_id=SERVER))

    assert (step["run"], step["backupId"], step["number"], step["name"]) == (run_id, "SRC_LOG", number, name)
    assert step["error"] == "the repository did not answer"
    assert catalog.open_backup_steps(server_id="ANOTHER-SERVER") == []


def test_a_backup_step_a_later_backup_carried_on_is_no_longer_listed(catalog):
    _backup_failed_at_its_copy(catalog)
    (open_step,) = catalog.open_backup_steps(server_id=SERVER)
    with catalog.connect() as conn:
        FS.close_backup_steps(conn, [int(open_step["run_step_id"])], state="recovered", now=NOW,
                              why="carried on by a later backup", by_backup_run_id=None)

    assert catalog.open_backup_steps(server_id=SERVER) == []


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_backup_section_says_the_steps_left_open(catalog):
    run_id, number, name = _backup_failed_at_its_copy(catalog)
    block = {"files": [{"kind": "backup", "at": NOW, "database": "SALESDB", "type": "LOG", "name": "a.trn",
                        "sizeBytes": 1, "verdict": "ok", "engineVerify": "not_run", "engineVerifyText": "",
                        "checksumMatches": None, "onDisk": True, "usedCount": 0, "restoredOk": 0, "virus": None,
                        "repo": None, "onServer": None, "lastRestore": None, "path": "", "signature": None}],
             "shown": 1, "notOk": 0, "changed": 0, "missing": 0, "damaged": 0, "notProven": 0, "infected": 0,
             "used": 0, "restoredOk": 0, "unsigned": 0, "types": ["LOG"], "servers": [], "retention": [],
             "openSteps": sections.build_open_steps(catalog.open_backup_steps(server_id=SERVER))}
    script = (
        'const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",\'"\':"&quot;"}[c]));\n'
        'const when = v => v ? String(v) : "";\n'
        + SHARED_JS.read_text(encoding="utf-8")
        + f"\nprocess.stdout.write(openStepsLine({json.dumps(block['openSteps'], default=str)}));\n")
    done = subprocess.run([NODE, "-"], input=script, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr

    assert '<span class="sev warn">OPEN</span> 1 backup step(s) failed' in done.stdout
    assert f"run {run_id} of SRC_LOG: step {number} {name} - the repository did not answer" in done.stdout
