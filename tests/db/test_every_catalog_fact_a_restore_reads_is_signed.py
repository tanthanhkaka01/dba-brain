"""Every catalog fact a restore, a prune or a release acts on is signed with the node's data key (2.4.0.1, layer 2).

The operator, 2026-12-18: *this is only to stop others changing the code and using it without registering with
dbabrain.dev*. A registered node holds a data key only dbabrain.dev hands out; the catalog's writers sign each fact
with it in the transaction that writes it - a backup file's row and its hash, a late checksum, where its repository
copy is, a proven copy, an RMAN chain, a correction, a restore's plan - so a copy that removes the gate's ``if`` still
writes rows a registered node does not take. A node that cannot sign writes nothing: the key is asked before the
transaction opens, and the backup/restore door asks it before a file is written on any server.
"""

from __future__ import annotations

import json

import pytest

from tests.conftest import TEST_NODE_ID, suite_signer

from dbabrain.db import backup_catalog, data_signing
from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.lib import data_signature as ds

SHA_A = "a" * 64
SHA_B = "b" * 64


@pytest.fixture
def catalog(tmp_path):
    store = BackupCatalogStore(tmp_path / "catalog.sqlite")
    store.initialize()
    return store


def _backup(catalog, **over):
    item = dict(server_id="S1", database_name="APPDB", engine="sqlserver", file_name="APPDB_FULL.bak",
                file_type="FULL", file_path=r"D:\BK\APPDB_FULL.bak", checksum_after_backup=SHA_A, verdict="ok",
                size_bytes=1024, backup_started_at="2026-12-19T01:00:00Z", backup_ended_at="2026-12-19T01:05:00Z")
    item.update(over)
    catalog.record_backup(run={"backup_id": "BK1", "server_id": "S1", "engine": "sqlserver", "level": "full",
                               "started_at": "2026-12-19T01:00:00Z", "ended_at": "2026-12-19T01:06:00Z",
                               "status": "DONE"}, files=[item])
    with catalog.connect() as conn:
        return int(conn.execute("SELECT MAX(file_id) AS n FROM backup_files").fetchone()["n"])


def _row(catalog, table, id_column, row_id):
    with catalog.connect() as conn:
        return dict(conn.execute(f"SELECT * FROM {table} WHERE {id_column} = ?", (row_id,)).fetchone())


def _verdict(catalog, kind, table, id_column, row_id, signer=None):
    row = _row(catalog, table, id_column, row_id)
    _table, column = data_signing.COLUMN_OF[kind]
    return (signer or suite_signer()).verdict(kind, data_signing.fields_of(kind, row), row[column])


def _restore_run(catalog):
    return catalog.start_restore_run(action="restore", source_server_id="S1", target_server_id="T1", copy_max_retry=3)


# --------------------------------------------------------------------------- #
# Each fact verifies
# --------------------------------------------------------------------------- #
def test_the_signed_fields_of_a_backup_file_are_the_row_hashs():
    assert data_signing.CHAIN_FIELDS == backup_catalog.CHAIN_FIELDS


def test_a_backup_files_row_and_its_hash_are_signed_when_written(catalog):
    file_id = _backup(catalog)

    verdict = _verdict(catalog, "backup_file", "backup_files", "file_id", file_id)

    assert verdict.ok, verdict.reason
    assert _row(catalog, "backup_files", "file_id", file_id)["row_sig"].startswith("dbbd1.")


def test_a_late_checksum_is_signed_when_taken(catalog):
    file_id = _backup(catalog, checksum_after_backup=None, verdict="hash_failed")

    answer = catalog.take_late_checksum(file_id, sha256=SHA_B, size_bytes=1024, mtime_utc="2026-12-19T01:04:00Z",
                                        window_seconds=86400, now="2026-12-19T02:00:00Z")

    assert answer["taken"]
    assert _verdict(catalog, "late_checksum", "backup_files", "file_id", file_id).ok


def test_where_the_repository_copy_is_is_signed_with_each_change(catalog):
    file_id = _backup(catalog)
    offload_run = catalog.start_restore_run(action="copy_only", source_server_id="S1", target_server_id="REPO",
                                            copy_max_retry=3)

    catalog.set_backup_file(file_id, offload_state="verified", offload_server_id="REPO", offload_path="/repo/a.bak",
                            offload_run_id=offload_run, offload_verified_at="2026-12-19T03:00:00Z")
    first = _row(catalog, "backup_files", "file_id", file_id)["offload_sig"]
    catalog.set_backup_file(file_id, source_deleted_at="2026-12-19T04:00:00Z", state="pruned")

    assert _verdict(catalog, "offload", "backup_files", "file_id", file_id).ok
    assert _row(catalog, "backup_files", "file_id", file_id)["offload_sig"] != first, "the release is signed too"


def test_a_change_that_is_no_offload_signs_nothing(catalog):
    file_id = _backup(catalog)

    catalog.set_backup_file(file_id, av_scan_status="clean")

    assert _row(catalog, "backup_files", "file_id", file_id)["offload_sig"] is None


def test_a_proven_copy_is_signed_and_one_still_copying_is_not(catalog):
    run = _restore_run(catalog)
    base = dict(restore_run_id=run, source_server_id="S1", target_server_id="T1", file_name="a.trn", file_type="LOG",
                target_path="/t/a.trn", copy_max_retry=3, checksum_source_before_copy=SHA_A)
    proven = catalog.add_run_file(**base, source_path="/s/a.trn", checksum_target_after_copy=SHA_A, verdict="copied")
    copying = catalog.add_run_file(**base, source_path="/s/b.trn", verdict="copying")

    assert _verdict(catalog, "copy_proof", "restore_run_files", "run_file_id", proven).ok
    assert _row(catalog, "restore_run_files", "run_file_id", copying)["proof_sig"] is None

    catalog.set_run_file(copying, checksum_target_after_copy=SHA_A, verdict="copied")
    assert _verdict(catalog, "copy_proof", "restore_run_files", "run_file_id", copying).ok


def test_an_rman_chain_is_signed_when_recorded(catalog):
    _backup(catalog)
    with catalog.connect() as conn:
        run_id = int(conn.execute("SELECT MAX(backup_run_id) AS n FROM backup_runs").fetchone()["n"])

    catalog.record_rman_chain(run_id, pieces=["L0_a.bkp", "c-1.ctl"], clock_offset_minutes=420)

    assert _verdict(catalog, "rman_chain", "backup_runs", "backup_run_id", run_id).ok


def test_a_correction_is_signed_whole(catalog):
    file_id = _backup(catalog, file_type="DIFF", file_name="APPDB_DIFF.bak")

    answer = catalog.correct_file(file_id=file_id, column="file_type", value="FULL", was="DIFF",
                                  reason="the header says full", corrected_by="operator", apply=True)

    assert _verdict(catalog, "correction", "catalog_corrections", "correction_id", answer["correction_id"]).ok


def test_a_restores_plan_is_signed_whole_and_again_when_it_grows(catalog):
    run = _restore_run(catalog)
    item = dict(source_server_id="S1", target_server_id="T1", step="restore-full", file_name="a.bak",
                file_path="/t/a.bak", database_name="APPDB")
    catalog.plan_chain(run, [item])
    first = _row(catalog, "restore_runs", "restore_run_id", run)["plan_sig"]
    catalog.append_chain(run, [{**item, "step": "restore-log", "file_name": "b.trn", "file_path": "/t/b.trn"}])

    with catalog.connect() as conn:
        chain = [dict(r) for r in conn.execute(
            f"SELECT {', '.join(data_signing.PLAN_FIELDS)} FROM restore_chain_files WHERE restore_run_id = ?",
            (run,)).fetchall()]
    signature = _row(catalog, "restore_runs", "restore_run_id", run)["plan_sig"]
    assert suite_signer().verdict("restore_plan", data_signing.plan_fields(run, chain), signature).ok
    assert signature != first


# --------------------------------------------------------------------------- #
# What does not verify
# --------------------------------------------------------------------------- #
def test_a_signed_row_changed_by_hand_no_longer_verifies(catalog):
    file_id = _backup(catalog)
    with catalog.connect() as conn:
        conn.execute("UPDATE backup_files SET file_path = ? WHERE file_id = ?", (r"D:\OTHER\x.bak", file_id))

    assert _verdict(catalog, "backup_file", "backup_files", "file_id", file_id).state == "mis_signed"


def test_a_catalog_copied_to_another_node_does_not_verify_there(catalog):
    file_id = _backup(catalog)
    there = data_signing.Signer(node_id="00000000-0000-4000-8000-000000000002", keys=suite_signer().keys,
                                signing=suite_signer().signing)

    assert there.node_id != TEST_NODE_ID
    assert _verdict(catalog, "backup_file", "backup_files", "file_id", file_id, signer=there).state == "mis_signed"


def test_a_key_the_keyring_does_not_hold_is_named(catalog):
    file_id = _backup(catalog)
    other = data_signing.Signer(node_id=TEST_NODE_ID, keys={"0123456789abcdef": bytes(32)}, signing="0123456789abcdef")

    verdict = _verdict(catalog, "backup_file", "backup_files", "file_id", file_id, signer=other)

    assert verdict.state == "unknown_key" and suite_signer().signing in verdict.reason


# --------------------------------------------------------------------------- #
# A node that cannot sign writes nothing
# --------------------------------------------------------------------------- #
def _no_key(monkeypatch):
    def refuse(data_dir=None, *, key=None):
        raise data_signing.NoDataKey(data_signing.no_key_sentence("this node holds no registration certificate"))

    monkeypatch.setattr(data_signing, "signer_here", refuse)


def test_a_write_with_no_key_is_refused_before_anything_is_written(catalog, monkeypatch):
    _no_key(monkeypatch)

    with pytest.raises(data_signing.NoDataKey, match="dbabrain mcp register"):
        _backup(catalog)

    with catalog.connect() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM backup_runs").fetchone()["n"] == 0
        assert conn.execute("SELECT COUNT(*) AS n FROM backup_files").fetchone()["n"] == 0


def test_a_plan_with_no_key_is_refused_before_a_step_is_planned(catalog, monkeypatch):
    run = _restore_run(catalog)
    _no_key(monkeypatch)

    with pytest.raises(data_signing.NoDataKey):
        catalog.plan_chain(run, [dict(source_server_id="S1", target_server_id="T1", step="restore-full",
                                      file_name="a.bak", file_path="/t/a.bak")])

    with catalog.connect() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM restore_chain_files").fetchone()["n"] == 0


def test_the_backup_restore_door_refuses_before_any_work_when_the_node_cannot_sign(monkeypatch, capsys):
    from dbabrain.backup_restore import cli
    from dbabrain.db import node_certificate
    from dbabrain.lib import dbabrain_key
    from dbabrain.lib.dbabrain_key import Decision

    monkeypatch.setattr(node_certificate, "gate_here", lambda feature, **_k: Decision(True, "ok", ""))
    _no_key(monkeypatch)

    code = cli.main(["entry-active", json.dumps({"backup_ids": ["BK1"], "active": False})])

    assert code == dbabrain_key.EXIT_NEEDS_KEY
    assert "data key" in capsys.readouterr().err


@pytest.mark.real_data_key
def test_a_node_with_no_store_to_open_has_no_key_and_says_why(tmp_path):
    data_signing._HELD.clear()

    with pytest.raises(data_signing.NoDataKey, match="did not open"):
        data_signing.signer_here(tmp_path)


def test_the_signature_is_made_over_text_whatever_the_backend_hands_back():
    from datetime import datetime, timezone

    assert data_signing.text(datetime(2026, 12, 19, 1, 0, tzinfo=timezone.utc)) == "2026-12-19T01:00:00Z"
    assert data_signing.text(True) == "1" and data_signing.text(0) == "0" and data_signing.text(None) is None
    assert set(data_signing.COLUMN_OF) == set(ds.KINDS)
