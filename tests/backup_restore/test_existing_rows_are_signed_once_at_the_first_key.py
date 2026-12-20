"""The rows written before the catalog signed are signed once, on the admin's word; a broken one is refused for ever.

Since 2.4.0.1 phase 2.3 every writer signs the fact it writes with the node's data key, and a restore refuses a row
that does not verify - so the estate's 166,960 file rows, written before, would all be refused. ``catalog-sign-existing``
signs them once per node: each entry walked as ``catalog-verify-chain`` walks it - a row whose hash holds signed, a row
from before the chain signed as found and counted apart, a row whose hash does not hold and every row of its entry
after it refused and named (the operator, 2026-12-18, Q3: *refused for ever*). Late checksums, repository copies, proven
copies, RMAN chains, corrections and plans follow, each held to its own check. Until it has run the ``backup_restore``
door refuses every changing command, naming it.
"""

from __future__ import annotations

import json

import pytest

from tests.conftest import suite_signer

from dbabrain.backup_restore import catalog_sign_existing
from dbabrain.db import data_signing
from dbabrain.db.backup_catalog import BackupCatalogError, BackupCatalogStore

SHA = "a" * 64
UNSIGN = ("UPDATE backup_files SET row_sig = NULL, late_sig = NULL, offload_sig = NULL",
          "UPDATE restore_run_files SET proof_sig = NULL", "UPDATE backup_runs SET chain_sig = NULL",
          "UPDATE catalog_corrections SET sig = NULL", "UPDATE restore_runs SET plan_sig = NULL")


@pytest.fixture
def catalog(tmp_path):
    store = BackupCatalogStore(tmp_path / "catalog.sqlite")
    store.initialize()
    return store


_RUNS = iter(range(10, 60))


def _run(catalog, backup_id, names, **over):
    files = [{**dict(backup_id=backup_id, server_id="S1", database_name="APPDB", engine="sqlserver", file_name=name,
                     file_type="LOG", file_path=f"/bk/{name}", checksum_after_backup=SHA, verdict="ok", size_bytes=10),
              **over} for name in names]
    minute = next(_RUNS)
    catalog.record_backup(run={"backup_id": backup_id, "server_id": "S1", "engine": "sqlserver", "level": "log",
                               "started_at": f"2026-12-19T01:{minute}:00Z", "ended_at": f"2026-12-19T01:{minute}:30Z",
                               "status": "DONE"}, files=files)


def _ids(catalog, backup_id):
    with catalog.connect() as conn:
        return [int(r["file_id"]) for r in conn.execute(
            "SELECT file_id FROM backup_files WHERE backup_id = ? ORDER BY file_id", (backup_id,)).fetchall()]


def _as_before_signing(catalog):
    """The rows as a catalog of before phase 2.3 holds them: no signature anywhere."""
    with catalog.connect() as conn:
        for statement in UNSIGN:
            conn.execute(statement)


def _sign(catalog, apply=True):
    return catalog.sign_existing(signer=suite_signer(), apply=apply, by="operator")


# --------------------------------------------------------------------------- #
# What is signed
# --------------------------------------------------------------------------- #
def test_rows_whose_hash_holds_are_signed_and_then_verify(catalog):
    _run(catalog, "BK1", ["a.trn", "b.trn"])
    _as_before_signing(catalog)

    answer = _sign(catalog)

    assert answer["applied"] and answer["counts"]["backup_file"]["signed"] == 2
    verdicts = catalog.file_verdicts(_ids(catalog, "BK1"), signer=suite_signer())
    assert all(v.ok for v in verdicts.values())


def test_rows_from_before_the_chain_are_signed_as_found_and_counted_apart(catalog):
    _run(catalog, "BK1", ["old.trn"])
    _run(catalog, "BK1", ["new.trn"])
    old, new = _ids(catalog, "BK1")
    _as_before_signing(catalog)
    with catalog.connect() as conn:
        conn.execute("UPDATE backup_files SET row_hash = NULL WHERE file_id = ?", (old,))
        # The first hashed row of an entry chains from nothing: re-hash it as the first.
        from dbabrain.db.backup_catalog import CHAIN_FIELDS, row_hash
        row = dict(conn.execute(f"SELECT {', '.join(CHAIN_FIELDS)} FROM backup_files WHERE file_id = ?",
                                (new,)).fetchone())
        conn.execute("UPDATE backup_files SET row_hash = ? WHERE file_id = ?", (row_hash(row, None), new))

    counts = _sign(catalog)["counts"]["backup_file"]

    assert counts["as_found"] == 1 and counts["signed"] == 1 and counts["refused"] == 0
    assert all(v.ok for v in catalog.file_verdicts([old, new], signer=suite_signer()).values())


def test_a_broken_row_and_every_row_of_its_entry_after_it_are_refused_and_named(catalog):
    _run(catalog, "BK1", ["a.trn", "b.trn", "c.trn"])
    _run(catalog, "BK2", ["x.trn"])
    a, b, c = _ids(catalog, "BK1")
    _as_before_signing(catalog)
    with catalog.connect() as conn:
        conn.execute("UPDATE backup_files SET file_path = '/elsewhere/b.trn' WHERE file_id = ?", (b,))

    answer = _sign(catalog)

    assert answer["counts"]["backup_file"] == {"signed": 2, "as_found": 0, "refused": 2, "already": 0}
    refused = catalog.signing_refusals("backup_files")
    assert set(refused) == {b, c} and "not what was written" in refused[b] and "after the break" in refused[c]
    verdicts = catalog.file_verdicts([a, b, c, *_ids(catalog, "BK2")], signer=suite_signer())
    assert verdicts[a].ok and verdicts[_ids(catalog, "BK2")[0]].ok, "the break is its entry's alone"
    assert verdicts[b].state == "refused_at_migration" and verdicts[c].state == "refused_at_migration"


def test_a_refused_row_stays_refused_whatever_it_is_signed_with_later(catalog):
    _run(catalog, "BK1", ["a.trn"])
    (a,) = _ids(catalog, "BK1")
    _as_before_signing(catalog)
    with catalog.connect() as conn:
        conn.execute("UPDATE backup_files SET file_path = '/elsewhere/a.trn' WHERE file_id = ?", (a,))
    _sign(catalog)
    with catalog.connect() as conn:
        data_signing.sign_row(conn, suite_signer(), "backup_file", "backup_files", "file_id", a)

    assert catalog.file_verdicts([a], signer=suite_signer())[a].state == "refused_at_migration"


def test_the_other_facts_are_signed_each_by_its_own_check(catalog):
    _run(catalog, "BK1", ["a.trn"])
    _run(catalog, "BK1", ["late.trn"], checksum_after_backup=None, verdict="hash_failed",
         backup_ended_at="2026-12-19T01:00:00Z")
    a, late = _ids(catalog, "BK1")
    catalog.take_late_checksum(late, sha256=SHA, size_bytes=10, mtime_utc="2026-12-19T00:59:00Z",
                               window_seconds=86400, now="2026-12-19T02:00:00Z")
    offload_run = catalog.start_restore_run(action="copy_only", source_server_id="S1", target_server_id="R",
                                            copy_max_retry=3)
    catalog.set_backup_file(a, offload_state="verified", offload_server_id="R", offload_path="/repo/a.trn",
                            offload_run_id=offload_run, offload_verified_at="2026-12-19T03:00:00Z")
    restore = catalog.start_restore_run(action="restore", source_server_id="S1", target_server_id="T",
                                        copy_max_retry=3)
    catalog.add_run_file(restore_run_id=restore, file_id=a, source_server_id="S1", target_server_id="T",
                         file_name="a.trn", file_type="LOG", source_path="/bk/a.trn", target_path="/t/a.trn",
                         copy_max_retry=3, checksum_source_before_copy=SHA, checksum_target_after_copy=SHA,
                         verdict="copied")
    catalog.plan_chain(restore, [dict(source_server_id="S1", target_server_id="T", step="restore-log",
                                      file_name="a.trn", file_path="/t/a.trn", file_id=a)])
    with catalog.connect() as conn:
        run_id = int(conn.execute("SELECT MIN(backup_run_id) AS n FROM backup_runs").fetchone()["n"])
    catalog.record_rman_chain(run_id, pieces=["p1"])
    _as_before_signing(catalog)

    counts = _sign(catalog)["counts"]

    for kind in ("late_checksum", "offload", "copy_proof", "restore_plan", "rman_chain"):
        assert counts[kind]["signed"] == 1, (kind, counts[kind])
    assert all(v.ok for v in catalog.file_verdicts([a, late], signer=suite_signer(), repository=False).values())
    assert catalog.file_verdicts([a], signer=suite_signer(), repository=True)[a].ok


def test_what_names_a_refused_file_is_refused_with_it(catalog):
    _run(catalog, "BK1", ["a.trn"])
    (a,) = _ids(catalog, "BK1")
    restore = catalog.start_restore_run(action="restore", source_server_id="S1", target_server_id="T",
                                        copy_max_retry=3)
    catalog.plan_chain(restore, [dict(source_server_id="S1", target_server_id="T", step="restore-log",
                                      file_name="a.trn", file_path="/t/a.trn", file_id=a)])
    _as_before_signing(catalog)
    with catalog.connect() as conn:
        conn.execute("UPDATE backup_files SET file_name = 'z.trn' WHERE file_id = ?", (a,))

    counts = _sign(catalog)["counts"]

    assert counts["restore_plan"]["refused"] == 1
    assert f"file_id {a}" in catalog.signing_refusals("restore_runs")[restore]


def test_an_rman_chain_that_does_not_read_as_one_is_refused(catalog):
    _run(catalog, "BK1", ["a.trn"])
    with catalog.connect() as conn:
        run_id = int(conn.execute("SELECT MIN(backup_run_id) AS n FROM backup_runs").fetchone()["n"])
        conn.execute("UPDATE backup_runs SET rman_chain_json = ? WHERE backup_run_id = ?", ('["p1"]', run_id))
    _as_before_signing(catalog)

    assert _sign(catalog)["counts"]["rman_chain"]["refused"] == 1


def test_an_rman_chain_recorded_as_why_rman_could_not_be_asked_is_signed_as_it_is(catalog):
    # record_rman_chain writes and signs this shape itself; two of them on the estate were refused by the first dry run.
    _run(catalog, "BK1", ["a.trn"])
    with catalog.connect() as conn:
        run_id = int(conn.execute("SELECT MIN(backup_run_id) AS n FROM backup_runs").fetchone()["n"])
        conn.execute("UPDATE backup_runs SET rman_chain_json = ? WHERE backup_run_id = ?",
                     ('{"error": "RMAN preview named no backup pieces", "recorded_at": "2026-12-15T07:48:53Z"}', run_id))
    _as_before_signing(catalog)

    counts = _sign(catalog)["counts"]["rman_chain"]

    assert counts["refused"] == 0 and counts["signed"] == 1


# --------------------------------------------------------------------------- #
# Once, and only when asked
# --------------------------------------------------------------------------- #
def test_a_dry_run_says_what_it_would_sign_and_writes_nothing(catalog):
    _run(catalog, "BK1", ["a.trn"])
    _as_before_signing(catalog)

    answer = _sign(catalog, apply=False)

    assert not answer["applied"] and answer["counts"]["backup_file"]["signed"] == 1
    assert catalog.signing_run() is None
    with catalog.connect() as conn:
        assert conn.execute("SELECT row_sig FROM backup_files").fetchone()["row_sig"] is None


def test_rows_already_signed_by_their_writer_are_counted_and_left_alone(catalog):
    _run(catalog, "BK1", ["a.trn"])
    (a,) = _ids(catalog, "BK1")
    with catalog.connect() as conn:
        before = conn.execute("SELECT row_sig FROM backup_files WHERE file_id = ?", (a,)).fetchone()["row_sig"]

    assert _sign(catalog)["counts"]["backup_file"]["already"] == 1
    with catalog.connect() as conn:
        assert conn.execute("SELECT row_sig FROM backup_files WHERE file_id = ?", (a,)).fetchone()["row_sig"] == before


def test_a_second_run_is_refused_naming_the_first(catalog):
    first = _sign(catalog)

    with pytest.raises(BackupCatalogError, match=f"signing run {first['signing_run_id']}"):
        _sign(catalog)
    run = catalog.signing_run()
    assert run["by_whom"] == "operator" and json.loads(run["counts_json"])["backup_file"]["signed"] == 0


def test_the_request_says_who_asked_before_the_store_is_opened():
    answer = catalog_sign_existing.run({"apply": True}, None, app_version="x")

    assert answer["success"] is False and "by" in answer["message"] and "Nothing was written" in answer["message"]


def test_the_command_answers_its_counts_in_the_envelope(catalog):
    _run(catalog, "BK1", ["a.trn"])
    _as_before_signing(catalog)

    answer = catalog_sign_existing.run({"by": "operator", "apply": True}, catalog, app_version="x",
                                       signer=suite_signer())

    assert answer["success"] and "signed 1 row(s)" in answer["message"] and answer["data"]["signing_run_id"]


# --------------------------------------------------------------------------- #
# The door
# --------------------------------------------------------------------------- #
@pytest.mark.real_data_key
def test_until_the_rows_are_signed_the_door_refuses_every_changing_command_naming_the_one_to_run(
        catalog, monkeypatch, capsys):
    from dbabrain.backup_restore import cli
    from dbabrain.db import node_certificate
    from dbabrain.lib import dbabrain_key
    from dbabrain.lib.dbabrain_key import Decision

    signer = suite_signer()
    monkeypatch.setattr(data_signing, "signer_here", lambda data_dir=None, *, key=None: signer)
    monkeypatch.setattr(node_certificate, "gate_here", lambda feature, **_k: Decision(True, "ok", ""))
    monkeypatch.setattr(cli, "_catalog_for_the_door", lambda args: catalog)

    code = cli.main(["entry-active", json.dumps({"backup_ids": ["BK1"], "active": False})])

    assert code == dbabrain_key.EXIT_NEEDS_KEY
    assert "catalog-sign-existing" in capsys.readouterr().err
    _sign(catalog)
    data_signing.require_signed(lambda: catalog)  # signed once: the door lets it through
