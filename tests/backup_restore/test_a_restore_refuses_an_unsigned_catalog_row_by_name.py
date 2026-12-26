"""A restore, a copy, a prune and a release act only on catalog rows this node signed (2.4.0.1, phase 2.5).

The operator, 2026-12-18: *this is only to stop others changing the code and using it without registering with
dbabrain.dev*. Since phase 2.3 every catalog fact a restore acts on is signed with the node's data key; here the
readers refuse one that does not verify - a copy that removed the gate's ``if`` still cannot make a registered node
restore, copy to its repository, prune or release from a catalog it did not sign:

* the copy gate (every restore's and every offload's) refuses the whole run before anything is hashed or copied,
  naming each file and why - its row, its late checksum, its repository copy when it is read from there, each
  correction; the file itself is untouched and restorable with the engine's own tools;
* an unfinished run is gone on from only when its plan verifies;
* prune and the source release never delete a file whose row does not verify - not even forced; said as kept;
* ``catalog-verify-chain`` counts each entry's verdicts.
"""

from __future__ import annotations

import pytest

from tests.conftest import suite_signer

from dbabrain.backup_restore import copy_gate, prune, restore_by_id
from dbabrain.backup_restore import verified_cleanup
from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.lib import integrity as I
from dbabrain.lib.data_signature import Verdict

from tests.backup_restore.test_a_failed_restore_is_continued import FULL, DIFF, LOGS, _job, _recorded, _target_says

SHA = "a" * 64


@pytest.fixture
def catalog(tmp_path):
    store = BackupCatalogStore(tmp_path / "catalog.sqlite")
    store.initialize()
    return store


def _file(catalog, name="APPDB_LOG_1.trn"):
    catalog.record_backup(run={"backup_id": "BK1", "server_id": "S1", "engine": "sqlserver", "level": "log",
                               "started_at": f"2026-12-19T01:{len(name):02d}:00Z", "status": "DONE"},
                          files=[dict(backup_id="BK1", server_id="S1", database_name="APPDB", engine="sqlserver",
                                      file_name=name, file_type="LOG", file_path=f"/bk/{name}",
                                      checksum_after_backup=SHA, verdict="ok", size_bytes=10)])
    with catalog.connect() as conn:
        return int(conn.execute("SELECT MAX(file_id) AS n FROM backup_files").fetchone()["n"])


def _item(file_id, name="APPDB_LOG_1.trn", source="S1"):
    return copy_gate.FileToCopy(source_server_id=source, target_server_id="T1", file_name=name, file_type="LOG",
                                source_path=f"/bk/{name}", target_path=f"/t/{name}", checksum_after_backup=SHA,
                                size_after_backup=10, file_id=file_id)


def _copy(catalog, items):
    touched = []

    def hashes(paths):
        touched.append(list(paths))
        return {path: (SHA, 10) for path in paths}

    outcomes = copy_gate.copy_verified_batch(
        items, integrity=I.RestoreIntegrity(algorithm="sha256", copy_max_retry=0, copy_retry_interval_seconds=0,
                                            verify_source_before_copy=True, uncatalogued="refuse"),
        hash_sources=hashes, hash_targets=hashes, copy=lambda item: touched.append(item) or 10, catalog=catalog,
        sleep=lambda _s: None)
    return outcomes, touched


def _edit(catalog, sql, *params):
    with catalog.connect() as conn:
        conn.execute(sql, params)


# --------------------------------------------------------------------------- #
# The copy gate
# --------------------------------------------------------------------------- #
def test_a_signed_file_is_copied(catalog):
    file_id = _file(catalog)

    outcomes, touched = _copy(catalog, [_item(file_id)])

    assert outcomes[0].proven and touched


def test_a_file_whose_row_was_changed_is_refused_by_name_before_anything_is_touched(catalog):
    file_id = _file(catalog)
    _edit(catalog, "UPDATE backup_files SET database_name = 'OTHER' WHERE file_id = ?", file_id)

    with pytest.raises(copy_gate.CatalogRowRefused) as refused:
        _copy(catalog, [_item(file_id)])

    said = str(refused.value)
    assert f"file_id {file_id} (APPDB_LOG_1.trn): mis_signed" in said
    assert "Nothing was copied" in said and "restorable with the engine's own tools" in said


def test_an_unsigned_row_is_refused_and_nothing_of_the_run_is_hashed(catalog):
    signed, unsigned = _file(catalog), _file(catalog, "APPDB_LOG_22.trn")
    _edit(catalog, "UPDATE backup_files SET row_sig = NULL WHERE file_id = ?", unsigned)
    touched = []

    with pytest.raises(copy_gate.CatalogRowRefused, match="unsigned"):
        copy_gate.copy_verified_batch(
            [_item(signed), _item(unsigned, "APPDB_LOG_22.trn")],
            integrity=I.RestoreIntegrity(algorithm="sha256", copy_max_retry=0, copy_retry_interval_seconds=0,
                                         verify_source_before_copy=True, uncatalogued="refuse"),
            hash_sources=lambda paths: touched.append(paths) or {}, hash_targets=lambda paths: {},
            copy=lambda item: touched.append(item), catalog=catalog)

    assert touched == [], "refused for the whole run, before the first file was asked"


def test_a_row_refused_when_the_old_rows_were_signed_is_refused_for_ever(catalog):
    file_id = _file(catalog)
    _edit(catalog, "UPDATE backup_files SET row_sig = NULL")
    _edit(catalog, "UPDATE backup_files SET file_path = '/elsewhere' WHERE file_id = ?", file_id)
    catalog.sign_existing(signer=suite_signer(), apply=True, by="operator")

    with pytest.raises(copy_gate.CatalogRowRefused, match="refused_at_migration"):
        _copy(catalog, [_item(file_id)])


def test_a_changed_correction_refuses_its_file(catalog):
    _file(catalog, "APPDB_DIFF_1.bak")
    with catalog.connect() as conn:
        file_id = int(conn.execute("SELECT MAX(file_id) AS n FROM backup_files").fetchone()["n"])
    catalog.correct_file(file_id=file_id, column="file_type", value="DIFF", was="LOG", reason="header",
                         corrected_by="operator", apply=True)
    _edit(catalog, "UPDATE catalog_corrections SET reason = 'other'")

    with pytest.raises(copy_gate.CatalogRowRefused, match="correction"):
        _copy(catalog, [_item(file_id, "APPDB_DIFF_1.bak")])


def test_a_file_read_from_its_repository_needs_its_copys_place_signed_too(catalog):
    file_id = _file(catalog)
    offload_run = catalog.start_restore_run(action="copy_only", source_server_id="S1", target_server_id="REPO",
                                            copy_max_retry=3)
    catalog.set_backup_file(file_id, offload_state="verified", offload_server_id="REPO", offload_path="/repo/a.trn",
                            offload_run_id=offload_run, offload_verified_at="2026-12-19T03:00:00Z")
    _edit(catalog, "UPDATE backup_files SET offload_path = '/repo/other.trn' WHERE file_id = ?", file_id)

    assert _copy(catalog, [_item(file_id)])[0][0].proven, "read from its server: the repository is not read"
    with pytest.raises(copy_gate.CatalogRowRefused, match="offload"):
        _copy(catalog, [_item(file_id, source="REPO")])


def test_a_file_the_catalog_does_not_hold_keeps_its_own_rule(catalog):
    item = copy_gate.FileToCopy(source_server_id="S1", target_server_id="T1", file_name="x.trn", file_type="LOG",
                                source_path="/bk/x.trn", target_path="/t/x.trn")

    outcomes, _touched = _copy(catalog, [item])

    assert outcomes[0].verdict == "uncatalogued_refused"


# --------------------------------------------------------------------------- #
# An unfinished run's plan
# --------------------------------------------------------------------------- #
def test_a_plan_this_node_signed_verifies_and_a_changed_one_does_not(catalog):
    run = catalog.start_restore_run(action="restore", source_server_id="S1", target_server_id="T1", copy_max_retry=3)
    catalog.plan_chain(run, [dict(source_server_id="S1", target_server_id="T1", step="restore-full",
                                  file_name="a.bak", file_path="/t/a.bak")])
    assert catalog.plan_verdicts([run])[run].ok

    _edit(catalog, "UPDATE restore_chain_files SET file_path = '/t/b.bak'")

    assert catalog.plan_verdicts([run])[run].state == "mis_signed"


class _UnsignedPlan:
    def __init__(self, rows):
        self.rows = rows

    def unfinished_chain(self, **_who):
        return self.rows

    def plan_verdicts(self, ids, **_kwargs):
        return {int(i): Verdict("mis_signed", "this restore_plan does not match its signature") for i in ids}


def test_an_unfinished_run_whose_plan_does_not_verify_is_not_gone_on_from(monkeypatch):
    _target_says(monkeypatch, APP=("RESTORING", "2026-11-12 06:00:00"))
    record = _UnsignedPlan([{**row, "restored_as": "APP"} for row in _recorded(FULL, DIFF, *LOGS, result="failed")])

    with pytest.raises(restore_by_id.RestoreByIdError) as refused:
        restore_by_id._refuse_a_name_already_held(_job(), {}, host={"host": "h"}, data_dir=None, catalog=record)

    said = str(refused.value)
    assert "APP exists on the target (RESTORING)" in said
    assert "run 7's plan is not signed by this node's data key (mis_signed" in said


# --------------------------------------------------------------------------- #
# Prune and release never delete it
# --------------------------------------------------------------------------- #
def test_prune_names_a_file_whose_row_does_not_verify_and_never_deletes_it(catalog, monkeypatch):
    file_id = _file(catalog)
    _edit(catalog, "UPDATE backup_files SET row_sig = NULL WHERE file_id = ?", file_id)
    facts = prune.catalog_facts(prune.catalog_rows(catalog, server_id="S1", paths=["/bk/APPDB_LOG_1.trn"]))
    sent = []
    monkeypatch.setattr(verified_cleanup.common_cli, "run_allowing_failure",
                        lambda command, request, **_k: sent.append((command, request)) or (True, {}, ""))

    withheld = prune.unsigned_paths(catalog, facts)
    answer = verified_cleanup.delete_files(host={"host": "h"}, paths=["/bk/APPDB_LOG_1.trn"], facts=facts,
                                           must_be_under="/bk", timeout_seconds=60, force=True, withheld=withheld)

    assert sent == [], "not even forced"
    assert answer["kept"] == [{"path": "/bk/APPDB_LOG_1.trn",
                               "reason": "signature: unsigned - this backup_file carries no signature"}]


def test_a_signed_file_past_retention_goes_to_its_verified_delete(catalog):
    _file(catalog)

    facts = prune.catalog_facts(prune.catalog_rows(catalog, server_id="S1", paths=["/bk/APPDB_LOG_1.trn"]))

    assert prune.unsigned_paths(catalog, facts) == {}


# --------------------------------------------------------------------------- #
# The chain's own check counts them
# --------------------------------------------------------------------------- #
def test_verify_chain_counts_each_entrys_signature_verdicts(catalog):
    _file(catalog)
    unsigned = _file(catalog, "APPDB_LOG_22.trn")
    _edit(catalog, "UPDATE backup_files SET row_sig = NULL WHERE file_id = ?", unsigned)

    answer = catalog.verify_row_chain()

    (entry,) = answer["entries"]
    assert entry["signatures"]["ok"] == 1 and entry["signatures"]["unsigned"] == 1
    assert answer["signatures_unread"] is None
