"""Each plain copy a restore staged is recorded with what its delete checked, file by file (1.510, G-04).

After ORD 504 (2026-12-05) the decrypted copies of SALESDB_STG sat on three machines until the operator asked,
and nothing said which were gone. The operator (translated): *once it has run successfully, clean the plain
files - file by file, fully verified before each is cleaned.* The delete itself was already verified
(``delete-verified-files``: size and sha256 held where the file lies, removed, its absence read back). What
holds the record of it, each test one job:

* a copy the delete removed is recorded deleted - ``target_deleted_at``, matched, gone;
* a copy already gone is recorded gone, and not as deleted by dbabrain;
* a copy whose bytes no longer match is recorded there and not matching - by the hash the host read,
  never by the reason's words; one the host did not read is not recorded at all;
* a row the store would not take, or a copy with no row, is said - never swallowed;
* the store itself refuses ``target_deleted_at`` on a row that is not gone and matching;
* every copy left behind is named, with why.
"""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import restore_script
from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.lib import verified_cleanup

SHA = "a" * 64
OTHER = "b" * 64
FACTS = {"/stage/APP_FULL.bak": {"size_bytes": 100, "sha256": SHA},
         "/stage/APP_LOG_07.trn": {"size_bytes": 20, "sha256": SHA}}


def _outcomes(**kwargs):
    return restore_script.staged_delete_outcomes(
        FACTS, deleted=kwargs.get("deleted", []), already_gone=kwargs.get("already_gone", []),
        not_deleted=kwargs.get("not_deleted", []))


def test_a_copy_the_delete_removed_is_recorded_deleted_matched_and_gone():
    values = _outcomes(deleted=["/stage/APP_FULL.bak"])["/stage/APP_FULL.bak"]

    assert values["target_on_disk"] is False and values["target_checksum_matches"] is True
    assert values["target_deleted_at"] == values["target_checked_at"]


def test_a_copy_already_gone_is_recorded_gone_and_not_as_deleted_by_dbabrain():
    values = _outcomes(already_gone=["/stage/APP_FULL.bak"])["/stage/APP_FULL.bak"]

    assert values["target_on_disk"] is False and "target_deleted_at" not in values
    assert "target_checksum_matches" not in values


def test_a_copy_whose_bytes_differ_is_recorded_there_and_not_matching_by_its_hash():
    values = _outcomes(not_deleted=[{"path": "/stage/APP_LOG_07.trn", "status": "refused", "reason": "",
                                     "sha256_found": OTHER, "size_bytes_found": 20}])["/stage/APP_LOG_07.trn"]

    assert values["target_on_disk"] is True and values["target_checksum_matches"] is False


def test_a_copy_the_host_did_not_read_is_not_recorded():
    assert _outcomes(not_deleted=[{"path": "/stage/APP_LOG_07.trn", "status": "not answered", "reason": "timeout"}]) == {}


def test_the_found_facts_reach_the_caller_from_the_hosts_answer():
    item = {"path": "/stage/APP_LOG_07.trn"}
    answer = {"files": [{"path": item["path"], "status": "refused", "reason": "sha256 differs",
                         "sha256_found": OTHER, "size_bytes_found": 20}]}

    kept = verified_cleanup.read_answer(answer, [item])["not_deleted"][0]

    assert (kept["sha256_found"], kept["size_bytes_found"]) == (OTHER, 20)


def test_each_outcome_lands_on_this_runs_row_and_an_earlier_runs_row():
    written = []
    catalog = SimpleNamespace(run_files=lambda run_id: [{"run_file_id": 11, "target_host_path": "/stage/APP_FULL.bak"}],
                              set_run_file=lambda run_file_id, **values: written.append((run_file_id, values)))
    outcomes = _outcomes(deleted=["/stage/APP_FULL.bak", "/stage/APP_LOG_07.trn"])

    answer = restore_script.record_staged_deletes(catalog, outcomes, restore_run_id=5,
                                                  earlier={"/stage/APP_LOG_07.trn": 7})

    assert answer == {"recorded": 2} and sorted(run_file_id for run_file_id, _ in written) == [7, 11]


def test_a_store_that_refuses_the_record_is_said_not_swallowed():
    def broken(_run_id):
        raise OSError("the store is down")

    answer = restore_script.record_staged_deletes(SimpleNamespace(run_files=broken),
                                                  _outcomes(deleted=["/stage/APP_FULL.bak"]), restore_run_id=5,
                                                  earlier={})

    assert "the store is down" in answer["record_error"]


def test_a_copy_with_no_row_to_record_on_is_said():
    catalog = SimpleNamespace(run_files=lambda run_id: [], set_run_file=lambda *a, **k: None)

    answer = restore_script.record_staged_deletes(catalog, _outcomes(deleted=["/stage/APP_FULL.bak"]),
                                                  restore_run_id=5, earlier={})

    assert answer["recorded"] == 0 and "no row in the catalog" in answer["record_error"]


def test_every_copy_left_behind_is_named_with_why():
    left = [{"path": f"/stage/APP_LOG_{n:02d}.trn", "status": "refused", "reason": "sha256 differs"} for n in range(7)]

    said = restore_script.kept_said(left)

    assert said.count("sha256 differs") == 5 and said.endswith("; and 2 more")
    assert said.startswith("APP_LOG_00.trn: refused (sha256 differs)")


@pytest.fixture
def run_file(tmp_path):
    catalog = BackupCatalogStore(tmp_path / "catalog.sqlite")
    catalog.initialize()
    run = catalog.start_restore_run(action="restore", source_server_id="S", target_server_id="T", copy_max_retry=3)
    row = catalog.add_run_file(restore_run_id=run, source_server_id="S", target_server_id="T", file_name="a.bak",
                               file_type="FULL", source_path="/s/a.bak", target_path="/t/a.bak", copy_max_retry=3,
                               checksum_after_backup=SHA, checksum_source_before_copy=SHA, verdict="copying")
    return catalog, run, row


def test_the_store_takes_a_deleted_copy_that_is_gone_and_matched(run_file):
    catalog, run, row = run_file

    catalog.set_run_file(row, **_outcomes(deleted=["/stage/APP_FULL.bak"])["/stage/APP_FULL.bak"])

    assert catalog.run_files(run)[0]["target_deleted_at"]


def test_the_store_refuses_a_deleted_copy_that_is_still_on_disk(run_file):
    catalog, _run, row = run_file

    with pytest.raises(sqlite3.IntegrityError, match="ck_restore_run_files_target_deleted"):
        catalog.set_run_file(row, target_on_disk=True, target_checksum_matches=True,
                             target_deleted_at="2026-12-08T03:00:00Z")
