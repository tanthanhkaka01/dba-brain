"""A catalogued file's chain coordinates are read from its source - after each backup, and once for the old rows
(2.1.0, 1.570).

The operator, 2026-12-11: *store the LSNs when a backup file is catalogued*. What a backup script's receipt does
not give - SQL Server's msdb LSNs, Oracle's SCNs - is asked of the source through ``run-sql`` right after the run,
and ``catalog-chain-coordinates`` asks the same for the rows catalogued before 2.1.0. Neither may ever change a
backup's verdict, rewrite a coordinate already known, or write anything on a dry run; a PostgreSQL WAL segment's
coordinates are its name, and nothing is asked for them.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import chain_coordinates as reader
from dbabrain.db.backup_catalog import BackupCatalogStore


@pytest.fixture
def catalog(tmp_path):
    store = BackupCatalogStore(tmp_path / "catalog.sqlite")
    store.initialize()
    return store


def _record(catalog, engine, rows, *, backup_id="E1", server_id="SRC"):
    return catalog.record_backup(
        run={"backup_id": backup_id, "server_id": server_id, "engine": engine, "level": "full",
             "started_at": "2026-12-01T01:00:00Z", "ended_at": "2026-12-01T01:00:00Z", "status": "DONE"},
        files=[{"backup_id": backup_id, "server_id": server_id, "engine": engine, "verdict": "ok", "size_bytes": 16 << 20,
                "checksum_after_backup": "0" * 64, "database_name": "APP", **row} for row in rows])


class _Source:
    """``run-sql`` as the source answers it: the rows for the paths asked, and every request kept."""

    def __init__(self, rows):
        self.rows, self.asked = rows, []

    def __call__(self, command, request, **_kw):
        assert command == "run-sql"
        self.asked.append(request)
        return {"ok": True, "rows": [row for row in self.rows if f"'{row[0]}'" in request["sql_text"]]}


CONNECTION = {"db_type": "sqlserver", "host": "h"}


def test_sql_server_lsns_come_from_msdb_by_the_path_the_engine_wrote(catalog):
    _record(catalog, "sqlserver", [{"file_name": "a.bak", "file_type": "FULL", "file_path": "D:\\B\\a.bak"},
                                   {"file_name": "b.trn", "file_type": "LOG", "file_path": "D:\\B\\b.trn"}])
    source = _Source([["d:\\b\\A.BAK", "41000000000000001", "41000000000000900", "41000000000000500", "0", None]])
    files = catalog.files_without_coordinates(backup_id="E1")
    summary = reader.fill(catalog, files, engine="sqlserver", server_id="SRC", apply=True, run=source,
                          connection=CONNECTION)
    assert (summary["found"], summary["written"], summary["not_known"]) == (0, 0, 2), "matched without its case only"
    source.rows[0][0] = "D:\\B\\a.bak"
    summary = reader.fill(catalog, files, engine="sqlserver", server_id="SRC", apply=True, run=source,
                          connection=CONNECTION)
    assert (summary["found"], summary["written"]) == (1, 1)
    full = catalog.chain_rows("SRC", levels=("full",))[0]
    assert (full["chain_first"], full["chain_last"], full["chain_checkpoint"]) == (
        "41000000000000001", "41000000000000900", "41000000000000500")
    assert all(request["connection"] is CONNECTION and "max_rows" in request for request in source.asked)


def test_a_dry_run_says_what_it_would_write_and_writes_nothing(catalog):
    _record(catalog, "oracle", [{"file_name": "l0", "file_type": "RMAN_L0", "file_path": "/u01/l0"}])
    job = SimpleNamespace(backup_id="E1", server_id="SRC", db_type="oracle")
    source = _Source([["/u01/l0", "1000", None, "1", None, None, 0, None]])
    summary = reader.backfill(catalog=catalog, job=job, apply=False, run=source,
                              connection={"db_type": "oracle"})
    assert (summary["would_write"], summary["written"]) == (1, 0)
    assert catalog.chain_rows("SRC", levels=("full",))[0]["chain_checkpoint"] is None


def test_a_postgresql_wal_segment_is_read_from_its_name_and_the_cluster_is_not_asked(catalog):
    _record(catalog, "postgresql", [{"file_name": "000000010000000000000005", "file_type": "WAL",
                                     "file_path": "/w/000000010000000000000005"}])
    job = SimpleNamespace(backup_id="E1", server_id="SRC", db_type="postgresql")

    def never(*_a, **_kw):
        raise AssertionError("nothing is asked of the cluster for a WAL segment")

    summary = reader.backfill(catalog=catalog, job=job, apply=True, run=never)
    assert summary["written"] == 1
    assert catalog.chain_rows("SRC", levels=("log",))[0]["chain_first"] == str(5 * (16 << 20))


def test_a_source_that_cannot_be_read_leaves_the_rows_unknown_and_says_why(catalog):
    _record(catalog, "sqlserver", [{"file_name": "a.bak", "file_type": "FULL", "file_path": "/b/a.bak"}])

    def down(*_a, **_kw):
        raise RuntimeError("login failed")

    files = catalog.files_without_coordinates(backup_id="E1")
    summary = reader.fill(catalog, files, engine="sqlserver", server_id="SRC", apply=True, run=down,
                          connection=CONNECTION)
    assert summary["written"] == 0 and "login failed" in summary["notes"][0]


def test_after_a_run_the_answer_never_raises_whatever_the_catalog_does():
    class Broken:
        def files_without_coordinates(self, **_kw):
            raise RuntimeError("store down")

    answer = reader.after_run(Broken(), backup_run_id=1, engine="sqlserver", server_id="SRC")
    assert "store down" in answer["error"]


def _many(catalog, count):
    _record(catalog, "sqlserver", [{"file_name": f"f{n}.trn", "file_type": "LOG", "file_path": f"/b/f{n}.trn"}
                                   for n in range(count)])


def test_every_file_of_the_entry_is_asked_and_a_cap_of_the_caller_says_how_many_it_left(catalog):
    _many(catalog, 450)
    job = SimpleNamespace(backup_id="E1", server_id="SRC", db_type="sqlserver")
    newest = _Source([["/b/f449.trn", "41000000000000001", "41000000000000900", "0", "0", None]])

    whole = reader.backfill(catalog=catalog, job=job, apply=False, run=newest, connection=CONNECTION)
    assert (whole["asked"], whole["found"], whole["truncated"], whole["left"], whole["limit"]) == (450, 1, False, 0, None)

    capped = reader.backfill(catalog=catalog, job=job, apply=False, limit=100, run=newest, connection=CONNECTION)
    assert (capped["asked"], capped["found"], capped["truncated"], capped["left"]) == (100, 0, True, 350)


def test_a_catalog_of_more_than_5000_unplaced_files_is_read_whole(catalog):
    """The first 5000 were read, oldest first, and nothing said so after a run."""
    _many(catalog, 5001)
    assert len(catalog.files_without_coordinates(backup_id="E1")) == 5001
