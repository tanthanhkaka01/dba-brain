"""A backup file's restore column says what happened to THAT file, and how many restores were done and failed (0.39.0).

The operator, 2026-11-14, reading the backup page: a LOG of 100.197 showed ``error`` beside its last
restore. That run had stopped at its first file - a lockdown refused the full's REPLACE - and never
reached the log, whose copy was proven; the page printed the run's bare phase as the file's. Asked
what to show instead: *restore done, fail with its reason ...* - and *how many done, how many failed*.

So the column reads the file's own line of its last restore's chain (``restore_chain_files``) and the
run's reason: ``restore done``; ``restore fail`` saying whether the file failed itself, went in before
the run failed, or was never reached; ``skipped`` with the engine's reason - and under it
``copied N× · restore done D · fail F``.

2.7.0.12 (ORD 531, expected result 7 of every drill): the mark and the counts are a RESTORE's, so only a run that
applied the file moves them. Run 23677 failed before its first RESTORE and its 239 copied files read *restore fail*
and *used 2×*; PostgreSQL run 20869's lines failed and its 535 files read the same; run 23953 marked eight DIFFs
outside its line. A file a run copied and did not apply - never reached, passed over, its own line failed, no line
at all - is said as what it is: ``copied, not restored``, with why; ``copied N×`` counts every copy.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.reports import backup_catalog_sections as sections

SHA = "a" * 64
SERVER, TARGET = "ACME-192-0-2-197", "LAB-192-0-2-136"
LOCKDOWN = ("step 1 of 80 failed - APP: full APP_FULL_1.bak: restore-full failed: [APP] exists on this server "
            "(state ONLINE); a full restore would replace it. Nothing was restored.")
SHARED_JS = Path(__file__).resolve().parents[2] / "dbabrain" / "reports" / "templates" / "backup_files.js"
NODE = shutil.which("node")


@pytest.fixture
def catalog(tmp_path):
    store = BackupCatalogStore(tmp_path / "catalog.sqlite")
    store.initialize()
    return store


def _backup(catalog, name, file_type="LOG"):
    return catalog.record_backup_file(
        server_id=SERVER, database_name="SALESDB_STG", engine="sqlserver", file_name=name, file_type=file_type,
        file_path=f"/b/{name}", checksum_after_backup=SHA, size_bytes=40960, verdict="ok",
        backup_ended_at="2026-11-14T02:42:10Z")


def _restore(catalog, file_id, name, *, phase, chain=None, error_text="", started):
    """One restore that used the file: its copy proven, its chain line (``chain`` = the file's result,
    or None for a run with no chain), and how the run ended."""
    run = catalog.start_restore_run(action="restore", restore_id="SALES_TO_LAB", source_server_id=SERVER,
                                    target_server_id=TARGET, copy_max_retry=3, started_at=started)
    catalog.add_run_file(restore_run_id=run, file_id=file_id, source_server_id=SERVER, target_server_id=TARGET,
                         file_name=name, file_type="LOG", source_path=f"/b/{name}", target_path=f"/t/{name}",
                         copy_max_retry=3, checksum_after_backup=SHA, checksum_source_before_copy=SHA,
                         checksum_target_after_copy=SHA, size_source_bytes=40960, size_target_bytes=40960,
                         verdict="match")
    if chain is not None:
        catalog.plan_chain(run, [
            {"source_server_id": SERVER, "target_server_id": TARGET, "database_name": "APP", "restored_as": "APP",
             "step": "restore-full", "file_name": "APP_FULL_1.bak", "file_path": "/t/APP_FULL_1.bak"},
            {"source_server_id": SERVER, "target_server_id": TARGET, "database_name": "SALESDB_STG",
             "restored_as": "SALESDB_STG", "step": "restore-log", "file_id": file_id, "file_name": name,
             "file_path": f"/t/{name}"}])
        if chain == "not reached":
            catalog.set_chain_step(run, [1], result="failed", error_text=LOCKDOWN)
        elif chain in ("applied", "skipped", "failed"):
            catalog.set_chain_step(run, [1], result="applied")
            catalog.set_chain_step(run, [2], result=chain,
                                   error_text={"skipped": "Msg 4326: the log ends before the restore point",
                                               "failed": "Msg 3013: RESTORE LOG is terminating abnormally"}.get(chain, ""))
    catalog.set_restore_run(run, phase=phase, ended_at=started, **({"error_text": error_text} if error_text else {}))
    return run


def _file(catalog, name="SALESDB_STG_LOG_1.trn"):
    rows = sections.build_files(catalog.server_backup_files(SERVER), catalog.server_restore_files(SERVER),
                                server_id=SERVER)["files"]
    return next(f for f in rows if f["name"] == name)


# --------------------------------------------------------------------------- the case of the page
def test_a_file_a_failed_run_never_reached_keeps_the_mark_of_the_restore_that_applied_it(catalog):
    file_id = _backup(catalog, "SALESDB_STG_LOG_1.trn")
    for started in ("2026-11-14T04:51:49Z", "2026-11-14T05:01:17Z", "2026-11-14T05:10:21Z"):
        _restore(catalog, file_id, "SALESDB_STG_LOG_1.trn", phase="done", chain="applied", started=started)
    _restore(catalog, file_id, "SALESDB_STG_LOG_1.trn", phase="error", chain="not reached",
             error_text=f"RestoreByIdError: SALES_TO_LAB: {LOCKDOWN}", started="2026-11-14T05:13:36Z")

    f = _file(catalog)

    assert f["mark"]["outcome"] == {"state": "done", "label": "restore done", "reason": ""}
    assert f["mark"]["at"] == "2026-11-14T05:10:21Z", "the run that never reached it does not move its mark"
    assert (f["usedCount"], f["restoreDone"], f["restoreFail"]) == (4, 3, 0), "copied 4x, restored by 3, failed by none"
    assert f["lastRestore"]["phase"] == "error", "its newest copy is still shown, as a copy"


def test_the_next_restore_that_worked_says_restore_done_and_counts_it(catalog):
    file_id = _backup(catalog, "SALESDB_STG_LOG_1.trn")
    _restore(catalog, file_id, "SALESDB_STG_LOG_1.trn", phase="error", chain="not reached",
             error_text=LOCKDOWN, started="2026-11-14T05:13:36Z")
    _restore(catalog, file_id, "SALESDB_STG_LOG_1.trn", phase="done", chain="applied", started="2026-11-14T06:46:24Z")

    f = _file(catalog)

    assert f["mark"]["outcome"] == {"state": "done", "label": "restore done", "reason": ""}
    assert (f["usedCount"], f["restoreDone"], f["restoreFail"]) == (2, 1, 0)


@pytest.mark.parametrize("chain, phase", [
    ("not reached", "error"),   # run 23677: failed before its first RESTORE
    ("failed", "error"),        # run 20869: its own line failed
    ("skipped", "done"),        # drill 5: a log holding nothing past its differential, passed over
    (None, "error"),            # copied, and the run has no line for it
    (None, "done"),             # run 23953: a DIFF outside the line it applied
])
def test_a_file_its_run_copied_and_did_not_apply_is_not_marked_nor_counted_as_restored(catalog, chain, phase):
    file_id = _backup(catalog, "SALESDB_STG_LOG_1.trn")
    _restore(catalog, file_id, "SALESDB_STG_LOG_1.trn", phase=phase, chain=chain,
             error_text="RestoreByIdError: the run's own reason" if phase == "error" else "",
             started="2026-11-14T05:13:36Z")

    row = next(r for r in catalog.server_backup_files(SERVER) if r["file_name"] == "SALESDB_STG_LOG_1.trn")
    f = _file(catalog)

    assert row["last_restore_run_id"] is None and f["mark"] is None
    assert (f["usedCount"], f["restoreDone"], f["restoreFail"], f["restoredOk"]) == (1, 0, 0, 0)


def test_a_folder_applied_marks_the_files_of_its_line_under_it_and_no_other(catalog):
    """A PostgreSQL WAL folder and an RMAN folder are one line of the chain (no file of their own): the files the
    line chose (``chain_position``) under it are applied with it; one the line left out is copied, not restored."""
    chosen = catalog.record_backup_file(
        server_id=SERVER, database_name="", engine="postgresql", file_name="000000010000011200000074", file_type="WAL",
        file_path="/b/wal/000000010000011200000074", checksum_after_backup=SHA, size_bytes=16, verdict="ok",
        backup_ended_at="2026-11-14T02:42:10Z")
    left = catalog.record_backup_file(
        server_id=SERVER, database_name="", engine="postgresql", file_name="000000010000011200000075", file_type="WAL",
        file_path="/b/wal/000000010000011200000075", checksum_after_backup=SHA, size_bytes=16, verdict="ok",
        backup_ended_at="2026-11-14T02:43:10Z")
    run = catalog.start_restore_run(action="restore", restore_id="PG_TO_LAB", source_server_id=SERVER,
                                    target_server_id=TARGET, copy_max_retry=3, started_at="2026-11-14T05:13:36Z")
    for file_id, name, position in ((chosen, "000000010000011200000074", 1), (left, "000000010000011200000075", None)):
        catalog.add_run_file(restore_run_id=run, file_id=file_id, source_server_id=SERVER, target_server_id=TARGET,
                             file_name=name, file_type="WAL", source_path=f"/b/wal/{name}",
                             target_path=f"/r/ORD531_PG/wal/{name}",
                             copy_max_retry=3, checksum_source_before_copy=SHA, checksum_target_after_copy=SHA,
                             verdict="copied", chain_position=position)
    catalog.plan_chain(run, [{"source_server_id": SERVER, "target_server_id": TARGET, "step": "restore-log",
                              "file_name": "wal", "file_path": "/r/ORD531_PG/wal/"}])
    catalog.set_chain_step(run, [1], result="applied")
    catalog.set_restore_run(run, phase="done", ended_at="2026-11-14T05:13:36Z")

    rows = {r["file_name"]: r for r in catalog.server_backup_files(SERVER)}

    assert rows["000000010000011200000074"]["last_restore_run_id"] == run
    assert rows["000000010000011200000074"]["restored_ok_count"] == 1
    assert rows["000000010000011200000075"]["last_restore_run_id"] is None
    assert rows["000000010000011200000075"]["restored_ok_count"] == 0


def test_a_folder_is_matched_by_its_path_not_by_a_like_pattern(catalog):
    """A run's paths are full of ``_``, which LIKE reads as any character: ``/r/A_B/`` must not cover ``/r/AXB/``."""
    file_id = _backup(catalog, "SALESDB_STG_LOG_1.trn")
    run = catalog.start_restore_run(action="restore", restore_id="X", source_server_id=SERVER,
                                    target_server_id=TARGET, copy_max_retry=3, started_at="2026-11-14T05:13:36Z")
    catalog.add_run_file(restore_run_id=run, file_id=file_id, source_server_id=SERVER, target_server_id=TARGET,
                         file_name="SALESDB_STG_LOG_1.trn", file_type="LOG", source_path="/b/x",
                         target_path="/r/AXB/SALESDB_STG_LOG_1.trn", copy_max_retry=3,
                         checksum_source_before_copy=SHA, checksum_target_after_copy=SHA, verdict="copied",
                         chain_position=1)
    catalog.plan_chain(run, [{"source_server_id": SERVER, "target_server_id": TARGET, "step": "restore-full",
                              "file_name": "A_B", "file_path": "/r/A_B/"}])
    catalog.set_chain_step(run, [1], result="applied")

    assert _file(catalog)["mark"] is None


def test_a_mark_written_before_the_rule_that_names_a_run_that_only_copied_it_says_copied(catalog):
    """A mark the store holds from before 2.7.0.12 is not rewritten; the page reads whether its run applied the
    file, and says a copy as a copy."""
    file_id = _backup(catalog, "SALESDB_STG_LOG_1.trn")
    run = _restore(catalog, file_id, "SALESDB_STG_LOG_1.trn", phase="error", chain="not reached",
                   error_text=LOCKDOWN, started="2026-11-14T05:13:36Z")
    with catalog.connect() as conn:
        conn.execute("UPDATE backup_files SET last_restore_run_id = ?, last_restore_at = ?, last_restore_action = "
                     "'restore', last_restore_result = 'error', last_restore_verdict = 'match' WHERE file_id = ?",
                     (run, "2026-11-14T05:13:36Z", file_id))
        conn.commit()

    outcome = _file(catalog)["mark"]["outcome"]

    assert (outcome["state"], outcome["label"]) == ("copied", "copied, not restored")
    assert outcome["reason"].startswith("the restore stopped before this file - ")


@pytest.mark.parametrize("chain, phase, state, label, reason_starts", [
    ("applied", "error", "fail", "restore fail", "this file went in; the restore failed after it"),
    ("applied", "done", "done", "restore done", ""),
])
def test_where_the_file_stood_in_its_last_restore_is_the_reason(catalog, chain, phase, state, label, reason_starts):
    file_id = _backup(catalog, "SALESDB_STG_LOG_1.trn")
    _restore(catalog, file_id, "SALESDB_STG_LOG_1.trn", phase=phase, chain=chain,
             error_text="RestoreByIdError: the run's own reason" if phase == "error" else "",
             started="2026-11-14T05:13:36Z")

    outcome = _file(catalog)["mark"]["outcome"]

    assert (outcome["state"], outcome["label"]) == (state, label)
    assert outcome["reason"].startswith(reason_starts)


@pytest.mark.parametrize("action, phase, label", [
    ("copy_only", "copied", "copy done"), ("copy_only", "error", "copy fail"),
    ("restore", "restoring", "restore running"), ("restore", "refused", "restore fail")])
def test_a_copy_and_a_run_still_going_are_said_as_such(action, phase, label):
    assert sections.restore_outcome(action=action, phase=phase)["label"] == label


@pytest.mark.parametrize("chain, phase, reason_starts", [
    ("planned", "error", "the restore stopped before this file - why"),
    ("failed", "error", "its own restore failed - Msg 3013"),
    ("skipped", "done", "passed over (Msg 4326)"),
    (None, "done", "no line of the restore's chain carried it"),
])
def test_a_copy_its_restore_did_not_apply_is_said_as_copied_with_why(chain, phase, reason_starts):
    outcome = sections.restore_outcome(action="restore", phase=phase, chain_result=chain, applied=False,
                                       chain_error={"failed": "Msg 3013", "skipped": "Msg 4326"}.get(chain, ""),
                                       run_error="why" if phase == "error" else "")
    assert (outcome["state"], outcome["label"]) == ("copied", "copied, not restored")
    assert outcome["reason"].startswith(reason_starts)


def test_a_fail_with_no_recorded_reason_says_so_and_a_long_one_is_cut():
    assert sections.restore_outcome(action="restore", phase="error")["reason"] == "no reason was recorded"
    long = sections.restore_outcome(action="restore", phase="error", run_error="x " * 1000)["reason"]
    assert len(long) == sections.REASON_LIMIT and long.endswith("...")


def test_a_restore_onto_this_server_is_said_the_same_way(catalog):
    file_id = _backup(catalog, "SALESDB_STG_LOG_1.trn")
    _restore(catalog, file_id, "SALESDB_STG_LOG_1.trn", phase="error", chain="not reached",
             error_text=LOCKDOWN, started="2026-11-14T05:13:36Z")

    rows = sections.build_files(catalog.server_backup_files(TARGET), catalog.server_restore_files(TARGET),
                                server_id=TARGET)["files"]

    [here] = [f for f in rows if f["kind"] == "restored_here"]
    assert here["mark"]["outcome"]["label"] == "copied, not restored"
    assert here["mark"]["outcome"]["reason"].startswith("the restore stopped before this file")
    assert (here["restoreDone"], here["restoreFail"]) == (0, 0)


# --------------------------------------------------------------------------- as the browser draws it
@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_page_says_restore_fail_its_reason_and_the_tally_never_the_bare_phase(catalog):
    file_id = _backup(catalog, "SALESDB_STG_LOG_1.trn")
    _restore(catalog, file_id, "SALESDB_STG_LOG_1.trn", phase="done", chain="applied", started="2026-11-14T04:51:49Z")
    _restore(catalog, file_id, "SALESDB_STG_LOG_1.trn", phase="error", chain="applied",
             error_text=LOCKDOWN, started="2026-11-14T05:13:36Z")
    never = _backup(catalog, "SALESDB_STG_LOG_2.trn")
    _restore(catalog, never, "SALESDB_STG_LOG_2.trn", phase="error", chain="not reached",
             error_text=LOCKDOWN, started="2026-11-14T05:20:00Z")
    section = sections.build_files(catalog.server_backup_files(SERVER), catalog.server_restore_files(SERVER),
                                   server_id=SERVER)
    script = (
        'const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",\'"\':"&quot;"}[c]));\n'
        'const when = v => v ? String(v) : "";\n'
        + SHARED_JS.read_text(encoding="utf-8")
        + f"\nprocess.stdout.write(backupFilesBlock({json.dumps(section)}, {{fleet: false}}));\n")
    done = subprocess.run([NODE, "-"], input=script, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    page = done.stdout

    assert '<span class="sev crit">restore fail</span>' in page
    assert "this file went in; the restore failed after it" in page
    assert "copied 2× · restore done 1 · fail 1" in page
    # 2.7.0.12: a file the failed run copied and never reached is a copy, not a failed restore.
    assert "copied, not restored" in page and "copied 1× · restore done 0 · fail 0" in page
    assert ">error<" not in page, "the run's bare phase is not the file's word"
