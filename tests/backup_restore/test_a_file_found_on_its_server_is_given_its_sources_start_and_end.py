"""A backup file found on its server is given its start and end from its source's own record (2.5.0.3).

On ACME-192-0-2-50 two LOG runs were cut by deploys (2026-12-17 03:47Z and 15:35Z). Their ten ``.trn`` files
stayed on disk uncatalogued; ``catalog-backfill`` took them in and ``catalog-chain-coordinates`` filled their LSNs,
but their ``backup_started_at`` / ``backup_ended_at`` stayed NULL and every page placed them on the day they were
catalogued. msdb knew - ``backup_start_date`` / ``backup_finish_date`` in local time and ``time_zone``, that backup's
own offset (28 there: 10:47:04 local = 03:47:04Z).

So a file catalogued from what was found on its server - by ``catalog-backfill``, or adopted from a dead run by the
entry's next run - is asked of its source first and written whole, hashed with its moments. A row already written
without them is given them by ``catalog-chain-coordinates`` as a recorded correction, and the chain still holds. A file
the source does not know, a ``time_zone`` of 127 and an Oracle piece (no offset recorded) keep NULL, and the answer
says how many and why - never a guessed moment.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import backup as backup_module
from dbabrain.backup_restore import chain_coordinates as reader
from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.lib import shared_objects
from dbabrain.lib.data_sources import request_fill
from tests.backup_restore.test_a_run_that_died_has_what_it_wrote_catalogued_by_the_next_run import (  # noqa: F401
    LOG, _adopt, _log_scene, world)
from tests.db.test_a_backup_moment_given_later_is_a_recorded_correction import as_made_by_version_20

SERVER = "ACME-192-0-2-50"
ENTRY = "ACME_MSSQL_0_2_50_SALES_NONPROD_LOG"
FOLDER = "D:\\SQLBK_DBOPS"
NOW = dt.datetime(2026, 12, 18, 6, 0, tzinfo=dt.timezone.utc)

#: msdb's rows by file name: first and last LSN, local start and finish, time_zone.
MSDB = {
    "SALES_BK_LOG_20261217_104700.trn": ("148000", "149000", "2026-12-17T10:46:58", "2026-12-17T10:47:04", 28),
    "HRMS_UAT_LOG_20261217_104700.trn": ("248000", "249000", "2026-12-17T10:46:59", "2026-12-17T10:47:05.007", 28),
    "SALES_BK_LOG_20261217_223500.trn": ("149000", "150000", "2026-12-17T22:35:01", "2026-12-17T22:35:10", 127),
}


def _problems(record):
    return shared_objects.check_record("output_chain_coordinates_fill", record, where="test", in_config=False)


class _Msdb:
    """``run-sql`` against msdb: a row for each asked path it holds - nine columns, as ``source_sql`` reads them."""

    def __init__(self, held=MSDB):
        self.held, self.asked = dict(held), []

    def __call__(self, command, request, **_kw):
        assert command == "run-sql", command
        self.asked.append(request["sql_text"])
        rows = []
        for quoted in request["sql_text"].split("IN (", 1)[1].rsplit(")", 1)[0].split(", "):
            path = quoted.strip()[2:-1]
            name = path.rsplit("\\", 1)[-1]
            if name in self.held:
                first, last, start, finish, zone = self.held[name]
                rows.append([path, first, last, None, None, None, start, finish, zone])
        return {"rows": rows}


@pytest.fixture
def catalog(tmp_path):
    store = BackupCatalogStore(tmp_path / "catalog.sqlite")
    store.initialize()
    return store


def _listed(name, mtime="2026-12-17T11:00:00Z"):
    database = name.split("_LOG_", 1)[0]
    return {"path": f"{FOLDER}\\{database}\\LOG\\{name}", "sha256": "a" * 64, "size_bytes": 100, "mtime_utc": mtime}


def _backfill(monkeypatch, catalog, names, *, apply, msdb=None, engine="sqlserver", folder=FOLDER, files=None,
              env=None):
    from dbabrain.backup_restore import spec_builder

    msdb = msdb if msdb is not None else _Msdb()
    job = SimpleNamespace(backup_id=ENTRY, job="log", db_type=engine, hash_timeout_seconds=3600, server_id=SERVER,
                          backup_dir=folder, env=env or {}, backfill_settle_seconds=600)
    monkeypatch.setattr(backup_module, "load_backup_jobs", lambda _p: [job])
    monkeypatch.setattr(backup_module.BackupCatalogStore, "from_config", classmethod(lambda cls, c: catalog))
    monkeypatch.setattr(backup_module, "resolve_backup_target", lambda *a, **k: SimpleNamespace(
        key_file="", password_ref="", container_name=""))
    monkeypatch.setattr(spec_builder, "host_block", lambda *a, **k: {"runtime": "windows", "host": "src"})
    monkeypatch.setattr(backup_module, "_load_secrets", lambda **_k: {})
    monkeypatch.setattr(request_fill, "sql_connection", lambda server_id, **_k: {"server_id": server_id})
    listing = files if files is not None else [_listed(name) for name in names]

    def run(command, request, **kw):
        if command == "file-checksum":
            return {"host_folder": folder, "folder_found": True, "files": listing, "truncated": False}
        return msdb(command, request, **kw)

    monkeypatch.setattr(backup_module.common_cli, "run", run)
    return backup_module.catalog_backfill(app_config=None, config_path="x", backup_id=ENTRY, apply=apply, now=NOW)


def _rows(catalog, names):
    return catalog.stored_files(server_id=SERVER, file_names=list(names))


# --------------------------------------------------------------------------- catalog-backfill: written whole
def test_a_backfilled_log_is_recorded_with_its_msdb_start_and_end_in_utc_and_hashed_with_them(
        monkeypatch, catalog, tmp_path):
    names = ["SALES_BK_LOG_20261217_104700.trn", "HRMS_UAT_LOG_20261217_104700.trn"]

    summary = _backfill(monkeypatch, catalog, names, apply=True)

    rows = _rows(catalog, names)
    assert (rows[names[0]]["backup_started_at"], rows[names[0]]["backup_ended_at"]) == (
        "2026-12-17T03:46:58Z", "2026-12-17T03:47:04Z"), "local time less 28 x 15 minutes"
    assert rows[names[1]]["backup_ended_at"] == "2026-12-17T03:47:05.007Z"
    assert (rows[names[0]]["chain_first"], rows[names[0]]["chain_last"]) == ("148000", "149000")
    filled = summary["chain_coordinates"]
    assert (filled["written"], filled["times_found"], filled["times_written"], filled["times_not_known"]) == (2, 2, 2, 0)
    assert _problems(filled) == []
    assert catalog.corrections() == [], "written whole: nothing to correct"
    assert catalog.verify_row_chain()["broken"] == 0
    with sqlite3.connect(tmp_path / "catalog.sqlite") as conn:
        conn.execute("UPDATE backup_files SET backup_ended_at = '2026-12-18T00:00:00Z' WHERE file_name = ?",
                     (names[0],))
    assert catalog.verify_row_chain()["broken"] == 1, "the moments are under the row's hash"


def test_a_dry_run_asks_the_source_lists_each_files_moments_and_writes_nothing(monkeypatch, catalog):
    msdb = _Msdb()
    summary = _backfill(monkeypatch, catalog, ["SALES_BK_LOG_20261217_104700.trn"], apply=False, msdb=msdb)

    assert msdb.asked, "read only, asked on a dry run too"
    assert summary["files"][0]["backup_ended_at"] == "2026-12-17T03:47:04Z"
    filled = summary["chain_coordinates"]
    assert (filled["would_write"], filled["times_would_write"], filled["written"], filled["times_written"]) == (
        1, 1, 0, 0)
    assert summary["written"] == 0 and _rows(catalog, ["SALES_BK_LOG_20261217_104700.trn"]) == {}


def test_a_file_msdb_does_not_hold_is_recorded_with_no_moments_and_the_answer_says_how_many_and_why(
        monkeypatch, catalog):
    names = ["SALES_BK_LOG_20261217_104700.trn", "SALES_BK_LOG_20261201_010000.trn"]

    summary = _backfill(monkeypatch, catalog, names, apply=True)

    gone = _rows(catalog, names)[names[1]]
    assert (gone["backup_started_at"], gone["backup_ended_at"], gone["chain_first"]) == (None, None, None)
    filled = summary["chain_coordinates"]
    assert (filled["times_found"], filled["times_not_known"], filled["not_known"]) == (1, 1, 1)
    assert any(note.startswith("1 file(s) msdb.dbo.backupset does not hold") for note in filled["notes"])


def test_a_backup_msdb_states_no_offset_for_keeps_no_moments_and_says_so(monkeypatch, catalog):
    name = "SALES_BK_LOG_20261217_223500.trn"

    summary = _backfill(monkeypatch, catalog, [name], apply=True)

    row = _rows(catalog, [name])[name]
    assert (row["backup_started_at"], row["backup_ended_at"]) == (None, None), "time_zone 127 is never guessed"
    assert row["chain_first"] == "149000", "its LSNs are exact all the same"
    filled = summary["chain_coordinates"]
    assert (filled["times_found"], filled["times_not_known"]) == (0, 1)
    assert any("time_zone 127" in note and "never guessed" in note for note in filled["notes"])


def test_an_oracle_piece_is_given_its_scns_and_no_moments_and_the_answer_says_there_is_no_exact_utc(
        monkeypatch, catalog):
    piece = "/u01/backup/FREE_L0_20261217_0a1b2c3d_1_1.bkp"

    def rman(command, request, **_kw):
        assert command == "run-sql"
        return {"rows": [[piece, "5000", None, "1", None, None, 0, None, None]]}

    summary = _backfill(monkeypatch, catalog, [], apply=True, msdb=rman, engine="oracle", folder="/u01/backup",
                        files=[{"path": piece, "sha256": "b" * 64, "size_bytes": 10,
                                "mtime_utc": "2026-12-17T11:00:00Z"}], env={"ORACLE_SID": "FREE"})

    row = _rows(catalog, [piece.rsplit("/", 1)[-1]])[piece.rsplit("/", 1)[-1]]
    assert row["chain_checkpoint"] == "5000" and (row["backup_started_at"], row["backup_ended_at"]) == (None, None)
    filled = summary["chain_coordinates"]
    assert (filled["written"], filled["times_not_known"]) == (1, 1)
    assert any("no exact UTC" in note for note in filled["notes"])


# --------------------------------------------------------------------------- a dead run's files, adopted
def _msdb_for_adopted(command, request, **_k):
    rows = []
    for quoted in request["sql_text"].split("IN (", 1)[1].rsplit(")", 1)[0].split(", "):
        path = quoted.strip()[2:-1]
        rows.append([path, "148000", "149000", None, None, None, "2026-12-15T07:47:26", "2026-12-15T07:47:29", 28])
    return {"rows": rows}


def test_a_dead_runs_log_is_adopted_with_its_msdb_moments_never_its_files_time(world):  # noqa: F811
    _log_scene(world)

    answer = _adopt(world, LOG, entry_jobs=[LOG], run_sql=_msdb_for_adopted)

    adopted = answer["adopted"][0]
    rows = world[1].backup_run_rows(adopted["backup_run_id"])
    assert {(r["backup_started_at"], r["backup_ended_at"]) for r in rows} == {
        ("2026-12-15T00:47:26Z", "2026-12-15T00:47:29Z")}, "msdb's end, never the file's 00:47:31 on its host"
    filled = adopted["chain_coordinates"]
    assert (filled["written"], filled["times_written"], filled["times_not_known"]) == (2, 2, 0)
    assert world[1].corrections() == [] and world[1].verify_row_chain()["broken"] == 0


def test_a_dead_runs_log_msdb_does_not_hold_is_adopted_with_no_moments_and_said(world):  # noqa: F811
    _log_scene(world)

    answer = _adopt(world, LOG, entry_jobs=[LOG], run_sql=lambda *_a, **_k: {"rows": []})

    rows = world[1].backup_run_rows(answer["adopted"][0]["backup_run_id"])
    assert {(r["backup_started_at"], r["backup_ended_at"]) for r in rows} == {(None, None)}, \
        "never the file's time on its host in place of the record"
    filled = answer["adopted"][0]["chain_coordinates"]
    assert filled["times_not_known"] == 2 and any("does not hold" in note for note in filled["notes"])


# --------------------------------------------------------------------------- catalog-chain-coordinates: corrected
def _written_without_moments(catalog, names, *, ended=None):
    """The ten rows of 2026-12-18: catalogued by a backfill with no moments, their LSNs filled since."""
    for name in names:
        database = name.split("_LOG_", 1)[0]
        catalog.record_backup_file(
            backup_id=ENTRY, server_id=SERVER, engine="sqlserver", database_name=database, file_name=name,
            file_type="LOG", file_path=f"{FOLDER}\\{database}\\LOG\\{name}", verdict="ok", size_bytes=100,
            checksum_after_backup="a" * 64, baseline="backfill", chain_first=MSDB[name][0],
            chain_last=MSDB[name][1], backup_ended_at=ended)
    return SimpleNamespace(backup_id=ENTRY, server_id=SERVER, db_type="sqlserver")


def test_catalog_chain_coordinates_gives_a_null_moment_as_a_recorded_correction_and_the_chain_holds(catalog):
    names = ["SALES_BK_LOG_20261217_104700.trn", "HRMS_UAT_LOG_20261217_104700.trn"]
    job = _written_without_moments(catalog, names)

    dry = reader.backfill(catalog=catalog, job=job, apply=False, run=_Msdb(), connection={"db_type": "sqlserver"})
    assert (dry["asked"], dry["would_write"], dry["times_would_write"]) == (2, 0, 2), "the LSNs are there already"
    assert catalog.corrections() == []

    done = reader.backfill(catalog=catalog, job=job, apply=True, run=_Msdb(), connection={"db_type": "sqlserver"})

    assert (done["times_written"], done["written"], done["failed"]) == (2, 0, [])
    assert _problems({k: v for k, v in done.items()
                      if k not in ("backup_id", "server_id", "engine", "apply", "limit", "truncated", "left")}) == []
    row = _rows(catalog, names)[names[0]]
    assert (row["backup_started_at"], row["backup_ended_at"]) == ("2026-12-17T03:46:58Z", "2026-12-17T03:47:04Z")
    records = catalog.corrections(file_id=row["file_id"])
    assert [(r["column_name"], r["old_value"], r["how"], r["corrected_by"]) for r in records] == [
        ("backup_started_at", None, "applied", "catalog-chain-coordinates"),
        ("backup_ended_at", None, "applied", "catalog-chain-coordinates")]
    assert records[0]["reason"] == "read from msdb.dbo.backupset (time_zone 28) by catalog-chain-coordinates"
    entry = catalog.verify_row_chain(backup_id=ENTRY)["entries"][0]
    assert (entry["broken_at"], entry["corrected"]) == (None, 2)
    again = reader.backfill(catalog=catalog, job=job, apply=True, run=_Msdb(), connection={"db_type": "sqlserver"})
    assert again["asked"] == 0, "a second pass finds nothing left to give"


def test_a_moment_already_written_is_never_rewritten_by_what_the_source_says_now(catalog):
    name = "SALES_BK_LOG_20261217_104700.trn"
    job = _written_without_moments(catalog, [name], ended="2026-12-17T03:50:00Z")

    done = reader.backfill(catalog=catalog, job=job, apply=True, run=_Msdb(), connection={"db_type": "sqlserver"})

    row = _rows(catalog, [name])[name]
    assert row["backup_ended_at"] == "2026-12-17T03:50:00Z", "msdb says 03:47:04; the row keeps what it was written"
    assert row["backup_started_at"] == "2026-12-17T03:46:58Z"
    assert (done["times_written"], done["times_kept"]) == (1, 1)
    assert [r["column_name"] for r in catalog.corrections()] == ["backup_started_at"]
    assert catalog.verify_row_chain()["broken"] == 0


def test_a_row_whose_source_states_no_offset_is_not_corrected_and_said(catalog):
    name = "SALES_BK_LOG_20261217_223500.trn"
    job = _written_without_moments(catalog, [name])

    done = reader.backfill(catalog=catalog, job=job, apply=True, run=_Msdb(), connection={"db_type": "sqlserver"})

    assert (done["times_found"], done["times_not_known"], done["times_written"]) == (0, 1, 0)
    assert catalog.corrections() == [] and any("time_zone 127" in note for note in done["notes"])


def test_on_a_catalog_made_before_schema_21_no_moment_is_written_and_each_row_says_why(catalog, tmp_path):
    name = "SALES_BK_LOG_20261217_104700.trn"
    job = _written_without_moments(catalog, [name])
    as_made_by_version_20(tmp_path / "catalog.sqlite")
    old = BackupCatalogStore(tmp_path / "catalog.sqlite")

    done = reader.backfill(catalog=old, job=job, apply=True, run=_Msdb(), connection={"db_type": "sqlserver"})

    assert done["times_written"] == 0 and "made before catalog schema 21" in done["failed"][0]["why"]
    assert _rows(old, [name])[name]["backup_ended_at"] is None


def test_after_a_run_a_start_its_receipt_did_not_give_is_corrected_by_the_backup(monkeypatch, catalog):
    monkeypatch.setattr(request_fill, "sql_connection", lambda server_id, **_k: {"server_id": server_id})
    name = "SALES_BK_LOG_20261217_104700.trn"
    backup_run_id = catalog.record_backup(
        run={"backup_id": ENTRY, "server_id": SERVER, "engine": "sqlserver", "level": "log",
             "started_at": "2026-12-17T03:46:50Z", "status": "DONE"},
        files=[{"backup_id": ENTRY, "server_id": SERVER, "engine": "sqlserver", "database_name": "SALES_BK",
                "file_name": name, "file_type": "LOG", "file_path": f"{FOLDER}\\SALES_BK\\LOG\\{name}",
                "verdict": "ok", "size_bytes": 100, "checksum_after_backup": "a" * 64, "chain_first": "148000",
                "chain_last": "149000", "backup_ended_at": "2026-12-17T03:47:10Z"}])

    filled = reader.after_run(catalog, backup_run_id=backup_run_id, engine="sqlserver", server_id=SERVER,
                              run=_Msdb(), secrets={})

    assert (filled["times_written"], filled["times_kept"]) == (1, 1) and _problems(filled) == []
    [record] = catalog.corrections()
    assert (record["column_name"], record["corrected_by"]) == ("backup_started_at", "backup")
