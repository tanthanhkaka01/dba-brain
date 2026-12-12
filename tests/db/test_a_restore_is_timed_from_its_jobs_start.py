"""A restore is timed from its job's start, with its check and the clearing after it (2.1, 1.568).

The operator, 2026-12-11 (translated): *the last restore of SALES ran close to 7,200s, not 2,700s - count the copy and
the decryption from the repository too*. A restore from the repository fetches and decrypts its files before its run
row is opened: 28 Nov's drill of 100.250 copied for 2,965s first, and a page timing it from the row said 2,620s. The
job's own lines (``restore-by-id`` START, CHECK_START, CHECK_DONE, PLAIN_DONE) are where the real start and the steps
after the restore are; the catalog reads them, never a dry run's, never one START for two restores.
"""

from __future__ import annotations

import json

from dbabrain.db.backup_catalog import BackupCatalogStore


def _job_line(conn, code: str, status: str, *, started: str, created: str, restore_id: str, dry_run: bool = False):
    conn.execute("INSERT INTO job_runs (job_code, status, started_at, created_at, metadata_json) VALUES (?, ?, ?, ?, ?)",
                 (f"backup_restore.restore-by-id.{code}", status, started, created,
                  json.dumps({"restore_id": restore_id, "dry_run": dry_run})))


def _store(tmp_path) -> BackupCatalogStore:
    catalog = BackupCatalogStore(tmp_path / "catalog.sqlite")
    catalog.initialize()
    with catalog.connect() as conn:
        conn.execute("CREATE TABLE job_runs (log_id INTEGER PRIMARY KEY AUTOINCREMENT, job_code TEXT, status TEXT, "
                     "started_at TEXT, created_at TEXT, metadata_json TEXT)")
        _job_line(conn, "start", "START", started="2026-11-28T03:03:03Z", created="2026-11-28T03:03:03Z",
                  restore_id="R1", dry_run=True)
        for code, status, created in (("start", "START", "2026-11-28T03:03:57Z"),
                                      ("check_start", "CHECK_START", "2026-11-28T04:37:03Z"),
                                      ("check_done", "CHECK_DONE", "2026-11-28T04:59:54Z"),
                                      ("plain_done", "PLAIN_DONE", "2026-11-28T05:05:00Z")):
            _job_line(conn, code, status, started="2026-11-28T03:03:57Z", created=created, restore_id="R1")
    run = catalog.start_restore_run(action="restore", restore_id="R1", source_server_id="S1", target_server_id="LAB",
                                    copy_max_retry=3, phase="copying", started_at="2026-11-28T03:53:22Z")
    with catalog.connect() as conn:
        conn.execute("UPDATE restore_runs SET phase = 'done', databases_ok = 1, databases_failed = 0, "
                     "ended_at = '2026-11-28T05:05:00Z' WHERE restore_run_id = ?", (run,))
        conn.execute("INSERT INTO restore_chain_files (restore_run_id, position, source_server_id, target_server_id, "
                     "database_name, step, file_name, file_type, file_path, result, applied_at) "
                     "VALUES (?, 1, 'S1', 'LAB', 'SALES', 'restore-full', 'SALES_FULL.bak', 'FULL', '/x', 'applied', "
                     "'2026-11-28T04:34:52Z')", (run,))
    return catalog


def test_a_restore_from_the_repository_is_timed_from_its_jobs_start_not_its_run_row(tmp_path):
    [row] = _store(tmp_path).restore_online_times()
    assert row["started_at"].startswith("2026-11-28T03:53:22"), "the run row: after the copy"
    assert row["job_started_at"] == "2026-11-28T03:03:57Z", "the job's START, not the dry run's before it"


def test_the_check_and_the_clearing_after_it_are_read_from_the_jobs_lines(tmp_path):
    [row] = _store(tmp_path).restore_online_times()
    assert row["check_seconds"] == 1371.0, "04:37:03 to 04:59:54"
    assert row["clear_seconds"] == 306.0, "04:59:54 to 05:05:00"


def test_a_store_without_the_job_lines_still_answers_with_no_start(tmp_path):
    catalog = BackupCatalogStore(tmp_path / "catalog.sqlite")
    catalog.initialize()
    assert catalog.restore_job_starts() == {}, "no job_runs table here: nothing found, nothing raised"
