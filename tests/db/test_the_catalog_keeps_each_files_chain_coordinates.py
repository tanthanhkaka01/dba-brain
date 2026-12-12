"""The backup catalog keeps each file's chain coordinates - its LSN, WAL position or SCN range (2.1.0, 1.570).

The operator, 2026-12-11: *store first_lsn, last_lsn, checkpoint_lsn, database_backup_lsn, differential_base_lsn
when a backup file is catalogued*. The restore page reads a chain by them, so they must come back exactly as the
engine gave them - a SQL Server LSN has more digits than a float keeps - and a coordinate, once known, is never
rewritten: it is what the engine said. A catalog made before them gains the columns, and its rows stay valid.
"""

from __future__ import annotations

import pytest

from dbabrain.db.backup_catalog import BackupCatalogStore, _migrate
from dbabrain.lib import chain_coordinates as coords

LSN = "41000000012345600001"


@pytest.fixture
def catalog(tmp_path):
    store = BackupCatalogStore(tmp_path / "catalog.sqlite")
    store.initialize()
    return store


def _record(catalog, name, file_type, *, ended="2026-12-01T01:00:00Z", **chain):
    catalog.record_backup(
        run={"backup_id": "SQL_DB", "server_id": "SRC", "engine": "sqlserver", "level": "full",
             "started_at": ended, "ended_at": ended, "status": "DONE"},
        files=[{"backup_id": "SQL_DB", "server_id": "SRC", "engine": "sqlserver", "file_name": name,
                "file_type": file_type, "file_path": f"/backup/{name}", "verdict": "ok", "database_name": "APP",
                "size_bytes": 9, "checksum_after_backup": "0" * 64, "backup_ended_at": ended, **chain}])


def test_a_files_coordinates_are_kept_and_read_back_digit_for_digit(catalog):
    _record(catalog, "APP_FULL.bak", "FULL", chain_first="41000000012345600000", chain_last=LSN,
            chain_checkpoint="41000000012345600000")
    row = catalog.chain_rows("SRC", levels=("full",))[0]
    assert row["chain_last"] == LSN and coords.of(row).last == int(LSN)
    assert row["chain_diff_base"] is None, "unknown is NULL, never 0"


def test_coordinates_are_filled_where_none_is_known_and_never_rewritten(catalog):
    _record(catalog, "APP_LOG.trn", "LOG", chain_first="100")
    (row,) = catalog.files_without_coordinates(backup_id="SQL_DB") or [None]
    assert row is None, "a row with one coordinate is not asked again"
    _record(catalog, "APP_LOG2.trn", "LOG", ended="2026-12-01T02:00:00Z")
    (row,) = catalog.files_without_coordinates(backup_id="SQL_DB")
    assert row["file_name"] == "APP_LOG2.trn"
    assert catalog.fill_chain_coordinates(row["file_id"], {"chain_first": 200, "chain_last": "300"}) == [
        "chain_first", "chain_last"]
    assert catalog.fill_chain_coordinates(row["file_id"], {"chain_first": 999, "chain_last": 300}) == []
    stored = [r for r in catalog.chain_rows("SRC", levels=("log",)) if r["file_name"] == "APP_LOG2.trn"][0]
    assert (stored["chain_first"], stored["chain_last"]) == ("200", "300")


def test_filling_a_rows_coordinates_leaves_its_hash_chain_whole(catalog):
    _record(catalog, "APP_FULL.bak", "FULL")
    (row,) = catalog.files_without_coordinates(backup_id="SQL_DB")
    catalog.fill_chain_coordinates(row["file_id"], {"chain_last": LSN})
    assert catalog.verify_row_chain(backup_id="SQL_DB")["broken"] == 0


def test_a_catalog_made_before_the_coordinates_gains_them(catalog):
    with catalog.connect() as conn:
        for name in coords.COLUMNS:
            conn.execute(f"ALTER TABLE backup_files DROP COLUMN {name}")
    with catalog.connect() as conn:
        _migrate(conn, catalog.backend)
        present = {str(row["name"]) for row in conn.execute("PRAGMA table_info(backup_files)").fetchall()}
    assert set(coords.COLUMNS) <= present
