"""A run row's record is corrected through dbabrain only where the store proves the new value (2.5.0, 2.2.0.11 / 13).

Two kinds of run rows were left wrong after the work they record was right, and the operator's rule is *everything
through dbabrain, never by hand in the store*:

- restore run 21577 (``A1A_PG_115_STORE_NOW_TO_ITDB01_NATIVE``, 2026-12-16 09:47-11:39Z) restored, checked its one
  database ok, deleted its 409 plain files - and keeps ``phase = error``, because its answer was then refused by
  ``output_restore_by_id`` for ``plain_deleted.recorded``, which 1.653 declared since. The pages count a failed drill.
- backup runs 25517 and 1378 ended before they started: the worker's clock was set back at ~12:00Z while they ran.

``catalog-correct-run`` changes the run row - the pages read it there - and keeps the old value, what proves the new
one, who and why in ``run_corrections``. A run that really failed is refused; so is an end the store does not prove.
"""

from __future__ import annotations

import sqlite3

import pytest

from dbabrain.db.backup_catalog import BackupCatalogError, BackupCatalogStore
from dbabrain.db.job_runs import JobRun
from dbabrain.db.store import DbaBrainStore

ENTRY, SOURCE, TARGET = "A1A_PG_115_STORE_NOW_TO_ITDB01_NATIVE", "ACME-192-0-2-115", "ACME-198-51-100-4-PGNATIVE"
REFUSED = ("DeclarationError: dbabrain.backup_restore.workflow._restore_prepared answer: not a output_restore_by_id - "
           "plain_deleted.recorded: Extra inputs are not permitted")
REASON = "its answer was refused by output_restore_by_id before 1.653 declared plain_deleted.recorded"


@pytest.fixture
def stores(tmp_path):
    """The run log and the catalog in one store, as on the worker."""
    store = DbaBrainStore(tmp_path / "store.sqlite")
    store.initialize()
    catalog = BackupCatalogStore(tmp_path / "store.sqlite")
    catalog.initialize()
    return store, catalog


def _row(tmp_path, table, key, run_id):
    with sqlite3.connect(tmp_path / "store.sqlite") as conn:
        conn.row_factory = sqlite3.Row
        return dict(conn.execute(f"SELECT * FROM {table} WHERE {key} = ?", (run_id,)).fetchone())


def _restore_21577(catalog, *, databases_failed=0, chain_result="applied", verdict="match", error_text=REFUSED):
    """A restore whose steps all finished - or one of them not, as asked - closed with ``error_text``."""
    catalog.record_backup_file(
        backup_id="A1A_PG_115_STORE_FULL", server_id=SOURCE, engine="postgresql", database_name="cluster",
        file_name="base.tar", file_type="FULL_BASE", file_path="/backup/base.tar", verdict="ok", size_bytes=10,
        checksum_after_backup="a" * 64)
    file_id = catalog.stored_files(server_id=SOURCE, file_names=["base.tar"])["base.tar"]["file_id"]
    run_id = catalog.start_restore_run(action="restore", restore_id=ENTRY, source_server_id=SOURCE,
                                       target_server_id=TARGET, copy_max_retry=1, started_at="2026-12-16T09:47:00Z")
    catalog.add_run_file(restore_run_id=run_id, file_id=file_id, source_server_id=SOURCE, target_server_id=TARGET,
                         file_name="base.tar", file_type="FULL_BASE", source_path="/backup/base.tar",
                         target_path="/stage/base.tar", copy_max_retry=1, checksum_source_before_copy="a" * 64,
                         checksum_target_after_copy="a" * 64 if verdict == "match" else "b" * 64, verdict=verdict)
    catalog.plan_chain(run_id, [{"source_server_id": SOURCE, "target_server_id": TARGET, "step": "restore-full",
                                 "file_id": file_id, "file_name": "base.tar", "file_path": "/stage/base.tar"}])
    catalog.set_chain_step(run_id, [1], result=chain_result)
    catalog.set_restore_run(run_id, phase="error", ended_at="2026-12-16T11:39:00Z", databases_ok=1,
                            databases_failed=databases_failed, error_text=error_text)
    return run_id, file_id


def _correct_phase(catalog, run_id, *, apply=True, value="done", column="phase", table="restore_runs"):
    return catalog.correct_run(table=table, run_id=run_id, column=column, value=value, reason=REASON,
                               corrected_by="operator", apply=apply, app_version="2.90.04")


# --------------------------------------------------------------------------- #
# restore_runs.phase - 2.2.0.11
# --------------------------------------------------------------------------- #
def test_a_restore_whose_steps_all_finished_and_whose_only_error_is_the_old_refusal_is_corrected(stores, tmp_path):
    _store, catalog = stores
    run_id, file_id = _restore_21577(catalog)

    answer = _correct_phase(catalog, run_id)

    assert (answer["was"], answer["value"], answer["applied"]) == ("error", "done", True)
    assert answer["tables_changed"] == "restore_runs=1,backup_files=1"
    row = _row(tmp_path, "restore_runs", "restore_run_id", run_id)
    assert row["phase"] == "done" and row["error_text"] == REFUSED, "the error it said is kept as it was said"
    [record] = catalog.run_corrections(table="restore_runs", run_id=run_id)
    assert (record["old_value"], record["new_value"], record["column_name"]) == ("error", "done", "phase")
    assert "plain_deleted.recorded" in record["proof"] and "databases_ok 1" in record["proof"]
    assert record["reason"] == REASON and record["corrected_by"] == "operator"
    # What the pages read: the drill counts as done, and the file it used says so.
    assert [r["phase"] for r in catalog.drill_runs(since="2026-12-01T00:00:00Z")] == ["done"]
    assert _row(tmp_path, "backup_files", "file_id", file_id)["last_restore_result"] == "done"


def test_a_dry_run_says_what_it_would_correct_and_writes_nothing(stores, tmp_path):
    _store, catalog = stores
    run_id, _file = _restore_21577(catalog)

    answer = _correct_phase(catalog, run_id, apply=False)

    assert answer["applied"] is False and "correction_id" not in answer
    assert _row(tmp_path, "restore_runs", "restore_run_id", run_id)["phase"] == "error"
    assert catalog.run_corrections() == []


@pytest.mark.parametrize("failed, named", [
    ({"databases_failed": 1}, "databases_failed 1"),
    ({"chain_result": "failed"}, "1 failed"),
    ({"verdict": "source_mismatch"}, "1 source_mismatch"),
    ({"error_text": "RestoreByIdError: RESTORE failed: could not read WAL"}, "not a declaration refusal"),
    ({"error_text": REFUSED.replace("recorded", "never_declared")}, "still makes - plain_deleted.never_declared"),
], ids=["a database failed its check", "a chain file failed", "a copy was not proven", "the restore itself failed",
        "a refusal the reference still makes"])
def test_a_restore_that_really_failed_is_refused_and_nothing_is_written(stores, tmp_path, failed, named):
    _store, catalog = stores
    run_id, _file = _restore_21577(catalog, **failed)

    with pytest.raises(BackupCatalogError, match="Nothing was written") as refused:
        _correct_phase(catalog, run_id)

    assert named in str(refused.value)
    assert _row(tmp_path, "restore_runs", "restore_run_id", run_id)["phase"] == "error"
    assert catalog.run_corrections() == []


@pytest.mark.parametrize("ask, named", [
    ({"value": "copied"}, "corrected only to done"),
    ({"column": "ended_at"}, "restore_runs.ended_at is not corrected"),
    ({"table": "copy_attempts"}, "table must be one of"),
    ({"run_id": 999}, "no restore_runs row has restore_run_id 999"),
], ids=["another phase", "a column it does not correct", "a table it does not correct", "a run that does not exist"])
def test_what_a_run_correction_does_not_correct_is_refused_by_name(stores, ask, named):
    _store, catalog = stores
    run_id, _file = _restore_21577(catalog)

    with pytest.raises(BackupCatalogError, match=named):
        _correct_phase(catalog, ask.pop("run_id", run_id), **ask)


# --------------------------------------------------------------------------- #
# backup_runs.ended_at - 2.2.0.13
# --------------------------------------------------------------------------- #
def _backup_25517(store, tmp_path, *, duration_ms=23_000, ended="2026-12-16T11:59:56Z", job_row=True):
    """The row as the writer before 2.2.0.13 stored it - two readings of a wall clock set back between them."""
    log_id = store.insert_job_run(JobRun(
        job_code="backup:ACME_MSSQL_192_0_2_53_LOG:log", level="logging", status="DONE", message="done",
        started_at="2026-12-16T12:00:39Z", finished_at=ended, duration_ms=duration_ms)) if job_row else 424242
    with sqlite3.connect(tmp_path / "store.sqlite") as conn:
        cursor = conn.execute(
            "INSERT INTO backup_runs (backup_id, job_run_id, server_id, engine, level, started_at, ended_at, status) "
            "VALUES ('ACME_MSSQL_192_0_2_53_LOG', ?, 'ACME-192-0-2-53', 'sqlserver', 'log', "
            "'2026-12-16T12:00:39Z', ?, 'DONE')", (log_id, ended))
        return cursor.lastrowid, log_id


def _correct_end(catalog, run_id, value, *, apply=True):
    return catalog.correct_run(table="backup_runs", run_id=run_id, column="ended_at", value=value,
                               reason="the worker's clock was set back at 12:00Z while it ran",
                               corrected_by="operator", apply=apply)


def test_a_backup_run_that_ended_before_it_started_takes_the_end_its_measured_length_proves(stores, tmp_path):
    store, catalog = stores
    run_id, log_id = _backup_25517(store, tmp_path)

    answer = _correct_end(catalog, run_id, "2026-12-16T12:01:02Z")

    assert (answer["was"], answer["value"]) == ("2026-12-16T11:59:56Z", "2026-12-16T12:01:02Z")
    assert catalog.backup_run(run_id)["ended_at"] == "2026-12-16T12:01:02Z"
    [record] = catalog.run_corrections(table="backup_runs", run_id=run_id)
    assert record["old_value"] == "2026-12-16T11:59:56Z" and record["new_value"] == "2026-12-16T12:01:02Z"
    assert f"job_runs {log_id}.duration_ms 23000" in record["proof"]


def test_a_job_row_moved_to_the_history_still_proves_the_end(stores, tmp_path):
    store, catalog = stores
    run_id, log_id = _backup_25517(store, tmp_path)
    with sqlite3.connect(tmp_path / "store.sqlite") as conn:
        conn.execute("UPDATE job_runs SET created_at = '2026-11-02T12:00:45Z' WHERE log_id = ?", (log_id,))
    assert store.archive_old_job_runs(after_seconds=86400) == 1

    answer = _correct_end(catalog, run_id, "2026-12-16T12:01:02Z", apply=False)

    assert f"job_runs_history {log_id}.duration_ms 23000" in answer["proof"]


@pytest.mark.parametrize("value, named", [
    ("2026-12-16T12:00:00Z", "is before the run's start"),
    ("2026-12-16T12:05:00Z", "is not the end the store proves: 2026-12-16T12:01:02Z"),
    ("12:01:02", "must be a UTC moment ending in Z"),
], ids=["an end before the start", "an end the store does not prove", "no moment"])
def test_an_end_the_store_does_not_prove_is_refused(stores, tmp_path, value, named):
    store, catalog = stores
    run_id, _log = _backup_25517(store, tmp_path)

    with pytest.raises(BackupCatalogError, match=named):
        _correct_end(catalog, run_id, value)

    assert catalog.backup_run(run_id)["ended_at"] == "2026-12-16T11:59:56Z"
    assert catalog.run_corrections() == []


@pytest.mark.parametrize("scene, named", [
    ({"ended": "2026-12-16T12:01:30Z"}, "not before its start"),
    ({"job_row": False}, "is in neither job_runs nor job_runs_history"),
    ({"duration_ms": None}, "holds no duration_ms"),
], ids=["a run already in order", "no job row", "a job row with no length"])
def test_a_backup_run_the_store_cannot_prove_an_end_for_is_refused(stores, tmp_path, scene, named):
    store, catalog = stores
    run_id, _log = _backup_25517(store, tmp_path, **scene)

    with pytest.raises(BackupCatalogError, match=named):
        _correct_end(catalog, run_id, "2026-12-16T12:01:02Z")
