"""A restore that fails says the step it failed in, and its row says whether running it again can mend it (2.5.0,
item 2.2.0.5, S3; UC-280 TC07-TC19, TC30, TC31).

The plan's section 5.1 names one failure at each stage of an SQL Server restore and what it leaves: the row of the
step it stopped in ``failed`` with why - or step 0 ``failed`` and the run ``refused`` when nothing was done -, the last
message *FAILED at step N*, and the row's ``recoverable`` as the stage's: a copy cut midway or a check that timed out
mends by running the restore again; a backup that differs from its catalog, or that gives a corrupt database, does
not. And a run whose process was killed mid-step is never left ``running``: the next sweep closes its step.
"""

from __future__ import annotations

import pytest

from conftest import restore_entry, run_rows
from dbabrain.backup_restore import restore_by_id as R
from dbabrain.backup_restore import restore_messages, restore_script

pytestmark = pytest.mark.usefixtures("restore_targets_are_lab")

CHECK = {"op": "verify-restore", "request": {}}
FULL = {"op": "restore-full", "source_database": "APPDB",
        "request": {"database_name": "APPDB", "backup_path": "/b/APPDB/FULL/APPDB_FULL_20261218_010000Z.bak"}}
DIFF = {"op": "restore-diff", "source_database": "APPDB",
        "request": {"database_name": "APPDB", "backup_path": "/b/APPDB/DIFF/APPDB_DIFF_20261218_050000Z.bak"}}
LOGS = [{"op": "restore-log", "source_database": "APPDB",
         "request": {"database_name": "APPDB", "backup_path": f"/b/APPDB/LOG/APPDB_LOG_20261218_06{n}000Z.trn"}}
        for n in range(3)]
PLAN = [FULL, DIFF, *LOGS, CHECK]


def _failed(run, *, at, exc=Exception, match="", **kwargs):
    with pytest.raises(exc, match=match):
        run(restore_entry(**kwargs.pop("entry", {})), plan=kwargs.pop("plan", PLAN), **kwargs)
    rows = run_rows(run.catalog)
    titles = [title for phase, title in run.said if phase == "ERROR"]
    assert titles and titles[-1].endswith(f"FAILED at step {at}"), titles
    return {row["number"]: row for row in rows}


def _run_phase(run):
    with run.catalog.connect() as conn:
        row = conn.execute("SELECT phase, ended_at FROM restore_runs ORDER BY restore_run_id DESC").fetchone()
        return row["phase"], row["ended_at"]


def test_step_0_a_chain_with_no_base_is_refused_and_nothing_is_done(restore_from_the_store):
    rows = _failed(restore_from_the_store, at=0, match="no base to restore", plan=[DIFF, CHECK])

    assert [(n, row["state"], row["recoverable"]) for n, row in rows.items()] == [(0, "failed", "no")]
    assert _run_phase(restore_from_the_store)[0] == "refused"
    assert restore_from_the_store.copies == [] and restore_from_the_store.ops == []


def test_step_1_a_start_that_cannot_be_said_is_not_carried_on(restore_from_the_store, monkeypatch):
    def unwritable(*_a, **_k):
        raise RuntimeError("the run row cannot be written")

    monkeypatch.setattr(restore_messages, "process_started", unwritable)
    rows = _failed(restore_from_the_store, at=1, match="cannot be written")

    assert (rows[1]["state"], rows[1]["recoverable"]) == ("failed", "no")
    assert all(row["state"] in ("planned", "off") for n, row in rows.items() if n > 1)


def test_step_2_a_copy_cut_midway_mends_by_running_again(restore_from_the_store):
    rows = _failed(restore_from_the_store, at=2, match="unreachable",
                   copy_fails=RuntimeError("the source is unreachable after 40 of 101 files"))

    assert (rows[2]["state"], rows[2]["recoverable"]) == ("failed", "yes")
    assert "unreachable" in rows[2]["error_text"] and rows[3]["state"] == "off"


def test_step_2_a_file_that_differs_from_its_catalog_is_not_carried_on(restore_from_the_store):
    rows = _failed(restore_from_the_store, at=2, exc=restore_script.CopyNotProvenError, match="not proven",
                   copy_fails=restore_script.CopyNotProvenError("the copy SRC-01 -> LAB-01 is not proven - "
                                                                "APPDB_FULL.bak: sha256 differs"))

    assert (rows[2]["state"], rows[2]["recoverable"]) == ("failed", "no")


def test_step_3_metadata_that_cannot_be_read_fails_its_own_step(restore_from_the_store):
    def unread(job, *, phase, data_dir=None, on_phase=None, restored=None):
        raise RuntimeError("the bundle could not be read")

    entry = {"server_metadata": restore_entry().server_metadata.__class__(
        enabled=True, phases=("pre-database", "post-database"))}
    rows = _failed(restore_from_the_store, at=3, match="bundle could not be read", entry=entry, replay=unread)

    assert (rows[3]["state"], rows[3]["recoverable"]) == ("failed", "yes")


def test_step_4_a_certificate_not_in_the_vault_fails_the_key_step(restore_from_the_store, monkeypatch):
    from dbabrain.backup_restore import backup

    monkeypatch.setattr(backup, "_load_secrets", lambda **_k: {"BACKUP_ENC_APP": "pw"})
    monkeypatch.setattr(R, "_sqlserver_target", lambda *a, **k: {"host": "h"})

    def not_in_the_vault(*_a, **_k):
        raise R.RestoreByIdError("certificate BackupCert is not in the vault")

    monkeypatch.setattr(R, "_key_from_vault", not_in_the_vault)
    rows = _failed(restore_from_the_store, at=4, match="not in the vault",
                   entry={"env_secrets": {"BACKUP_ENCRYPTION_PASSWORD": "BACKUP_ENC_APP"}})

    assert (rows[4]["name"], rows[4]["state"], rows[4]["recoverable"]) == ("Encryption key", "failed", "yes")


def test_step_5_a_failed_full_restore_mends_by_running_again(restore_from_the_store):
    rows = _failed(restore_from_the_store, at=5, match="restore-full failed", fail_op="restore-full")

    assert (rows[5]["name"], rows[5]["state"], rows[5]["recoverable"]) == ("Restore FULL", "failed", "yes")
    assert restore_from_the_store.ops == ["restore-full"]


def test_step_6_a_failed_differential_stops_before_the_logs(restore_from_the_store):
    rows = _failed(restore_from_the_store, at=6, match="restore-diff failed", fail_op="restore-diff")

    assert (rows[5]["state"], rows[6]["state"], rows[7]["state"]) == ("done", "failed", "planned")


def test_step_7_a_failed_log_names_its_file_and_the_logs_before_it_stand(restore_from_the_store):
    applied = []

    def second_log_refused(op, _request):
        applied.append(op)
        if op == "restore-log" and applied.count("restore-log") == 2:
            raise R.RestoreByIdError("Msg 4305: the log is too recent")
        return {"ok": True}

    rows = _failed(restore_from_the_store, at=7, exc=R.RestoreByIdError, match="APPDB_LOG_20261218_061000Z.trn",
                   execute=second_log_refused)

    assert (rows[7]["state"], rows[7]["recoverable"]) == ("failed", "yes")
    assert [t for p, t in restore_from_the_store.said if p == "RESTORE_LOG_DONE"] == [
        "APP_TO_LAB · 7.1 Restore LOG APPDB_LOG_20261218_060000Z.trn done"]


def test_step_8_a_check_that_timed_out_mends_by_running_again(restore_from_the_store):
    rows = _failed(restore_from_the_store, at=8, match="verify-restore failed", fail_op="verify-restore")

    assert (rows[8]["state"], rows[8]["recoverable"]) == ("failed", "yes")


def test_step_8_a_corrupt_database_is_not_carried_on(restore_from_the_store):
    rows = _failed(restore_from_the_store, at=8, match="1 of 1 database", verify={"ok": False, "checked": 1,
                                                                                    "failed": 1, "databases": []})

    assert (rows[8]["state"], rows[8]["recoverable"]) == ("failed", "no")
    assert rows[9]["state"] == "off" and rows[10]["state"] == "planned"


def test_step_9_metadata_after_the_restore_that_cannot_be_read_fails_its_step(restore_from_the_store, monkeypatch):
    # Which databases the restore landed (2.7.0.9) is another case's: here they are named and the replay itself fails.
    monkeypatch.setattr(R, "landed_names", lambda _prep: [("APP", "APP")])

    def after_fails(job, *, phase, data_dir=None, on_phase=None, restored=None):
        if phase == "post-database":
            raise RuntimeError("the Agent jobs' replay could not start")
        return "", {"ok": True, "target": "LAB-01"}

    entry = {"server_metadata": restore_entry().server_metadata.__class__(
        enabled=True, phases=("pre-database", "post-database"))}
    rows = _failed(restore_from_the_store, at=9, match="replay could not start", entry=entry, replay=after_fails)

    assert (rows[9]["state"], rows[9]["recoverable"]) == ("failed", "yes")
    assert rows[3]["state"] == "done" and rows[8]["state"] == "done"


def test_step_10_a_target_unreachable_for_the_cleanup_fails_its_step(restore_from_the_store):
    def unreachable(*_a, **_k):
        raise RuntimeError("the target LAB-01 did not answer")

    rows = _failed(restore_from_the_store, at=10, match="did not answer", prune=unreachable)

    assert (rows[10]["state"], rows[10]["recoverable"]) == ("failed", "yes")
    assert rows[9]["state"] == "off" and rows[8]["state"] == "done"


def test_step_11_an_answer_refused_after_everything_worked_is_mended_by_correction(restore_from_the_store,
                                                                                   monkeypatch):
    monkeypatch.setattr(R, "_plan_summary", lambda steps: 41)  # the answer's `plan` is text: refused as undeclared
    with pytest.raises(Exception, match="plan"):
        restore_from_the_store(restore_entry(), plan=PLAN)
    rows = {row["number"]: row for row in run_rows(restore_from_the_store.catalog)}

    assert (rows[11]["state"], rows[11]["recoverable"]) == ("done", "by_correction")
    assert all(row["state"] in ("done", "off") for row in rows.values())
    # Every row was done: the refusal came after the last one, as run 21577's did.
    assert [t for p, t in restore_from_the_store.said if p == "ERROR"][-1].endswith("FAILED after step 11")
    assert _run_phase(restore_from_the_store)[0] == "error"


def test_a_restore_killed_mid_step_is_closed_honestly(restore_from_the_store):
    class Killed(BaseException):
        """The daemon's process gone mid-command: nothing of the run's own code runs after it."""

    def killed(op, _request):
        if op == "restore-log":
            raise Killed()
        return {"ok": True}

    with pytest.raises(Killed):
        restore_from_the_store(restore_entry(), plan=PLAN, execute=killed, finish=False)
    rows = {row["number"]: row for row in run_rows(restore_from_the_store.catalog)}
    assert rows[7]["state"] == "running"

    with restore_from_the_store.catalog.connect() as conn:
        run_id = conn.execute("SELECT MAX(restore_run_id) AS id FROM restore_runs").fetchone()["id"]
    closed = restore_from_the_store.catalog.close_ended_restore_run(int(run_id), error_text="its process ended")

    rows = {row["number"]: row for row in run_rows(restore_from_the_store.catalog)}
    assert closed["closed"] is True
    assert (rows[7]["state"], rows[7]["error_text"]) == ("failed", "its process ended")
    assert rows[7]["ended_at"] and all(rows[n]["state"] == "planned" for n in (8, 10, 11))
