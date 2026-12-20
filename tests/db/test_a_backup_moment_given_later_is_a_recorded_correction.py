"""A backup moment given to a row after it was written is a recorded correction, never a silent fill (2.5.0.3).

On 100.250 ten ``.trn`` files of two LOG runs cut by deploys (2026-12-17) were taken in by ``catalog-backfill`` with
no ``backup_started_at`` / ``backup_ended_at``. msdb holds both, exactly. But the two are in the row hash
(``CHAIN_FIELDS``, checked by ``catalog-verify-chain``): written later without a record, every such row would read as
tampered. The catalog's one sanctioned way to change a hashed column is G-25's correction - so from catalog schema 21
``catalog_corrections`` takes the two moments, with ``old_value`` NULL (the row was written with none), and the chain
is hashed with that NULL. A moment already written is never changed; the type correction is what it was.

The schema change is held on both backends without the start ever dropping or changing a stored rule (2.3): a
PostgreSQL store still holding the old column CHECK or ``old_value`` NOT NULL stops the start naming
``widen-catalog-check``, and a SQLite catalog made before keeps its table and says why no moment is written there.
"""

from __future__ import annotations

import re
import sqlite3

import pytest

from dbabrain.db import backend as backend_mod
from dbabrain.db import backup_catalog
from dbabrain.db.backup_catalog import CATALOG_SCHEMA_VERSION, BackupCatalogError, BackupCatalogStore
from dbabrain.db.store_schema import StoreTableNotAsBuilt
from dbabrain.lib import integrity as I

ENDED = "2026-12-17T03:47:04Z"
STARTED = "2026-12-17T03:46:58Z"
REASON = "read from msdb.dbo.backupset (time_zone 28) by catalog-chain-coordinates"


@pytest.fixture
def catalog(tmp_path):
    store = BackupCatalogStore(tmp_path / "catalog.sqlite")
    store.initialize()
    return store


def _record(catalog, name, *, started=None, ended=None, file_type="LOG", backup_id="ACME_MSSQL_0_2_50_SALES_LOG"):
    catalog.record_backup_file(
        backup_id=backup_id, server_id="ACME-192-0-2-50", engine="sqlserver", database_name="SALES_BK",
        file_name=name, file_type=file_type, file_path=f"D:\\SQLBK_DBOPS\\SALES_BK\\LOG\\{name}", verdict="ok",
        size_bytes=100, checksum_after_backup="a" * 64, baseline="backfill", backup_started_at=started,
        backup_ended_at=ended)
    return catalog.stored_files(server_id="ACME-192-0-2-50", file_names=[name])[name]["file_id"]


def _scene(catalog):
    """Three logs of one entry: written whole, written with no moments (the backfilled one), written whole."""
    return (_record(catalog, "SALES_BK_LOG_20261217_034000Z.trn", started="2026-12-17T03:40:00Z",
                    ended="2026-12-17T03:40:05Z"),
            _record(catalog, "SALES_BK_LOG_20261217_034700Z.trn"),
            _record(catalog, "SALES_BK_LOG_20261217_035200Z.trn", started="2026-12-17T03:52:00Z",
                    ended="2026-12-17T03:52:04Z"))


def _row(tmp_path, file_id):
    with sqlite3.connect(tmp_path / "catalog.sqlite") as conn:
        conn.row_factory = sqlite3.Row
        return dict(conn.execute("SELECT * FROM backup_files WHERE file_id = ?", (file_id,)).fetchone())


def test_the_catalog_version_takes_the_two_moments_as_corrected_columns():
    assert CATALOG_SCHEMA_VERSION >= 21
    assert backup_catalog.CORRECTED_COLUMNS == ("file_type", "backup_started_at", "backup_ended_at")
    assert set(backup_catalog.TIME_CORRECTABLE_COLUMNS) <= set(backup_catalog.CHAIN_FIELDS), "both are hashed"


def test_a_moment_a_row_was_written_without_is_given_as_a_correction_and_the_chain_holds(catalog, tmp_path):
    _before, file_id, _after = _scene(catalog)

    written = catalog.correct_backup_times(file_id, {"backup_started_at": STARTED, "backup_ended_at": ENDED},
                                           reason=REASON, corrected_by="catalog-chain-coordinates",
                                           app_version="2.90.03")

    assert written == ["backup_started_at", "backup_ended_at"]
    row = _row(tmp_path, file_id)
    assert (row["backup_started_at"], row["backup_ended_at"]) == (STARTED, ENDED)
    records = catalog.corrections(file_id=file_id)
    assert [(r["column_name"], r["old_value"], r["new_value"], r["how"]) for r in records] == [
        ("backup_started_at", None, STARTED, "applied"), ("backup_ended_at", None, ENDED, "applied")]
    assert {(r["reason"], r["corrected_by"], r["tables_changed"]) for r in records} == {
        (REASON, "catalog-chain-coordinates", "backup_files=1")}
    entry = catalog.verify_row_chain()["entries"][0]
    assert (entry["broken_at"], entry["chained"], entry["corrected"]) == (None, 3, 1)


def test_the_same_moment_written_without_its_record_breaks_the_chain(catalog, tmp_path):
    """Why the record is needed: the row hash covers the moments."""
    _before, file_id, _after = _scene(catalog)
    with sqlite3.connect(tmp_path / "catalog.sqlite") as conn:
        conn.execute("UPDATE backup_files SET backup_ended_at = ? WHERE file_id = ?", (ENDED, file_id))

    assert catalog.verify_row_chain()["entries"][0]["broken_at"]["file_id"] == file_id


def test_a_moment_the_row_holds_is_never_changed(catalog, tmp_path):
    file_id = _record(catalog, "SALES_BK_LOG_20261217_153500Z.trn", ended="2026-12-17T15:36:00Z")

    written = catalog.correct_backup_times(file_id, {"backup_started_at": "2026-12-17T15:35:00Z",
                                                     "backup_ended_at": "2026-12-17T15:35:10Z"},
                                           reason=REASON, corrected_by="catalog-chain-coordinates")

    assert written == ["backup_started_at"], "only the moment it lacked"
    assert _row(tmp_path, file_id)["backup_ended_at"] == "2026-12-17T15:36:00Z"
    assert [r["column_name"] for r in catalog.corrections(file_id=file_id)] == ["backup_started_at"]
    assert catalog.correct_backup_times(file_id, {"backup_started_at": "2026-12-17T15:00:00Z"}, reason=REASON,
                                        corrected_by="o") == [], "once given, never given again"
    assert _row(tmp_path, file_id)["backup_started_at"] == "2026-12-17T15:35:00Z"
    assert catalog.verify_row_chain()["broken"] == 0


@pytest.mark.parametrize("moments, match", [
    ({"backup_ended_at": "2026-12-17T10:47:04"}, "UTC moment ending in Z"),
    ({"backup_ended_at": "yesterday Z"}, "UTC moment ending in Z"),
    ({"file_type": "FULL"}, "only backup_started_at, backup_ended_at"),
])
def test_a_moment_not_in_utc_or_another_column_is_refused_and_nothing_written(catalog, moments, match):
    _before, file_id, _after = _scene(catalog)

    with pytest.raises(BackupCatalogError, match=match):
        catalog.correct_backup_times(file_id, moments, reason=REASON, corrected_by="o")
    assert catalog.corrections() == []


def test_a_moment_without_who_and_why_is_refused(catalog):
    _before, file_id, _after = _scene(catalog)

    with pytest.raises(BackupCatalogError, match="who made it and why"):
        catalog.correct_backup_times(file_id, {"backup_ended_at": ENDED}, reason=" ", corrected_by="o")


def test_a_row_changed_elsewhere_is_not_given_a_moment_over_it(catalog, tmp_path):
    _before, file_id, _after = _scene(catalog)
    with sqlite3.connect(tmp_path / "catalog.sqlite") as conn:
        conn.execute("UPDATE backup_files SET file_path = 'E:\\elsewhere.trn' WHERE file_id = ?", (file_id,))

    with pytest.raises(BackupCatalogError, match="does not hold as it stands"):
        catalog.correct_backup_times(file_id, {"backup_ended_at": ENDED}, reason=REASON, corrected_by="o")
    assert _row(tmp_path, file_id)["backup_ended_at"] is None and catalog.corrections() == []


def test_the_type_correction_is_unchanged_and_never_names_a_moment(catalog, tmp_path):
    _before, file_id, _after = _scene(catalog)
    catalog.correct_backup_times(file_id, {"backup_ended_at": ENDED}, reason=REASON, corrected_by="o")

    with pytest.raises(BackupCatalogError, match="column must be one of file_type"):
        catalog.correct_file(file_id=file_id, column="backup_ended_at", value="FULL", was="LOG", reason="r",
                             corrected_by="o")
    answer = catalog.correct_file(file_id=file_id, column="file_type", value="DIFF", was="LOG", reason="r",
                                  corrected_by="o", apply=True)

    assert (answer["how"], answer["rows"]["backup_files"]) == ("applied", 1)
    assert [(r["column_name"], r["old_value"]) for r in catalog.corrections(file_id=file_id)] == [
        ("backup_ended_at", None), ("file_type", "LOG")]
    assert catalog.verify_row_chain()["broken"] == 0, "the row is hashed with both values it was written with"


def test_files_without_their_moments_are_asked_for_only_when_the_engine_records_them(catalog):
    _before, file_id, _after = _scene(catalog)
    with catalog.connect() as conn:
        conn.execute("UPDATE backup_files SET chain_first = '1', chain_last = '2'")

    assert catalog.files_without_coordinates(backup_id="ACME_MSSQL_0_2_50_SALES_LOG") == []
    [row] = catalog.files_without_coordinates(backup_id="ACME_MSSQL_0_2_50_SALES_LOG", missing_times=True)
    assert row["file_id"] == file_id and row["backup_ended_at"] is None and row["chain_first"] == "1"


# --------------------------------------------------------------------------- the schema 21 migration: SQLite
#: catalog_corrections as catalog schemas 15 - 20 made it.
_VERSION_20_TABLE = f"""
CREATE TABLE catalog_corrections
(
    correction_id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id INTEGER NOT NULL,
    column_name VARCHAR(4000) NOT NULL CHECK ({I.check_list('column_name', ('file_type',))}),
    old_value VARCHAR(4000) NOT NULL,
    new_value VARCHAR(4000) NOT NULL,
    how VARCHAR(4000) NOT NULL CHECK ({I.check_list('how', backup_catalog.CORRECTION_HOW)}),
    tables_changed VARCHAR(4000) NOT NULL DEFAULT '',
    reason TEXT NOT NULL,
    corrected_by VARCHAR(4000) NOT NULL,
    app_version VARCHAR(4000) NOT NULL DEFAULT '',
    corrected_at TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    CONSTRAINT ck_catalog_corrections_changes CHECK (old_value <> new_value),
    CONSTRAINT fk_catalog_corrections_file FOREIGN KEY (file_id) REFERENCES backup_files (file_id)
);
"""


def as_made_by_version_20(path) -> None:
    """Put a SQLite catalog back to catalog schema 20: its catalog_corrections and its recorded version."""
    with sqlite3.connect(path) as conn:
        conn.execute("DROP TABLE catalog_corrections")
        conn.executescript(_VERSION_20_TABLE)
        conn.execute("UPDATE schema_meta SET schema_version = 20 WHERE schema_name = 'BackupCatalogStore'")
    backend_mod.reset_schema_ready()


def test_a_version_20_sqlite_catalog_opens_at_21_keeps_its_table_and_says_why_no_moment_is_written(tmp_path):
    old = BackupCatalogStore(tmp_path / "catalog.sqlite")
    old.initialize()
    _before, file_id, _after = _scene(old)
    as_made_by_version_20(tmp_path / "catalog.sqlite")

    catalog = BackupCatalogStore(tmp_path / "catalog.sqlite")
    catalog.initialize()

    with sqlite3.connect(tmp_path / "catalog.sqlite") as conn:
        version = conn.execute("SELECT schema_version FROM schema_meta WHERE schema_name = 'BackupCatalogStore'"
                               ).fetchone()[0]
        made = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'catalog_corrections'").fetchone()[0]
    # The version this code writes: 21 or later (22 added run_corrections, a table of its own, 2.2.0.11).
    assert version == CATALOG_SCHEMA_VERSION >= 21
    assert "old_value VARCHAR(4000) NOT NULL" in made, "the start never rebuilds or changes the table"
    why = catalog.time_corrections_refused()
    assert "made before catalog schema 21" in why and "not written" in why
    with pytest.raises(BackupCatalogError, match="made before catalog schema 21"):
        catalog.correct_backup_times(file_id, {"backup_ended_at": ENDED}, reason=REASON, corrected_by="o")
    assert _row(tmp_path, file_id)["backup_ended_at"] is None, "nothing written without its record"
    catalog.correct_file(file_id=file_id, column="file_type", value="DIFF", was="LOG", reason="r",
                         corrected_by="o", apply=True)
    assert catalog.verify_row_chain()["broken"] == 0, "the type is corrected there as before"


def test_a_sqlite_catalog_made_at_21_takes_a_moment():
    assert "ck_catalog_corrections_column_name" in backup_catalog.SCHEMA_SQL
    assert re.search(r"old_value VARCHAR\(4000\) NULL,", backup_catalog.SCHEMA_SQL)


# --------------------------------------------------------------------------- the schema 21 migration: PostgreSQL
class _Postgres:
    """A PostgreSQL catalog: its named constraints ``(table, name) -> definition`` and the columns that take NULL.
    The probe of a CHECK reads back the text it was given; a change lasts only once committed."""

    def __init__(self, constraints, *, old_value_nullable=True) -> None:
        self.constraints = dict(constraints)
        self.nullable = {("catalog_corrections", "old_value"): old_value_nullable}
        self.committed = (dict(self.constraints), dict(self.nullable))
        self.sent: list[str] = []
        self._probe = ""

    def execute(self, sql, params=()):
        self.sent.append(sql)
        row = None
        if "FROM pg_constraint" in sql:
            name, table = params
            if table == "pg_temp.catalog_check_probe":
                row = {"definition": f"CHECK ({self._probe})"}
            elif (table, name) in self.constraints:
                row = {"definition": self.constraints[(table, name)]}
        elif "FROM information_schema.columns" in sql:
            key = tuple(params)
            if key in self.nullable:
                row = {"is_nullable": "YES" if self.nullable[key] else "NO"}
        probe = re.match(r"ALTER TABLE catalog_check_probe ADD CONSTRAINT catalog_check_probe CHECK \((.*)\) NOT VALID$",
                         sql, re.DOTALL)
        drop = re.match(r"ALTER TABLE (\w+) DROP CONSTRAINT (\w+)$", sql)
        relax = re.match(r"ALTER TABLE (\w+) ALTER COLUMN (\w+) DROP NOT NULL$", sql)
        add = re.match(r"ALTER TABLE (\w+) ADD CONSTRAINT (\w+) CHECK \((.*)\)$", sql, re.DOTALL)
        if probe:
            self._probe = probe.group(1)
        elif drop:
            del self.constraints[(drop.group(1), drop.group(2))]
        elif relax:
            self.nullable[(relax.group(1), relax.group(2))] = True
        elif add:
            self.constraints[(add.group(1), add.group(2))] = f"CHECK ({add.group(3)})"
        return _Answer(row)

    def commit(self):
        self.committed = (dict(self.constraints), dict(self.nullable))

    def rollback(self):
        self.constraints, self.nullable = dict(self.committed[0]), dict(self.committed[1])

    def dropped(self):
        return [sql for sql in self.sent if re.search(r"\bDROP\b", sql)]


class _Answer:
    def __init__(self, row) -> None:
        self.row = row

    def fetchone(self):
        return self.row

    def fetchall(self):
        return [] if self.row is None else [self.row]


def _every_check_as_this_version_writes_it():
    held = {(table, f"ck_{table}_{column}"): f"CHECK ({I.check_list(column, allowed)})"
            for table, column, allowed in backup_catalog.WIDENED_CHECKS}
    held.update({(table, name): f"CHECK ({check})" + ("" if validate else " NOT VALID")
                 for table, name, check, validate in backup_catalog.ADDED_CONSTRAINTS})
    return held


def _version_20(held):
    """catalog_corrections as schema 15 - 20 made it on PostgreSQL: the column CHECK PostgreSQL named."""
    held = dict(held)
    del held[("catalog_corrections", "ck_catalog_corrections_column_name")]
    held[("catalog_corrections", "catalog_corrections_column_name_check")] = "CHECK (column_name IN ('file_type'))"
    return held


def test_a_postgresql_store_of_version_20_stops_the_start_naming_the_check_to_widen():
    conn = _Postgres(_version_20(_every_check_as_this_version_writes_it()), old_value_nullable=False)

    with pytest.raises(StoreTableNotAsBuilt, match="widen-catalog-check --name catalog_corrections_column_name_check"):
        backup_catalog._migrate(conn, "postgresql")

    assert conn.dropped() == [], "the start never drops a rule"


def test_once_the_check_is_widened_the_start_stops_at_the_not_null_and_names_its_command():
    conn = _Postgres(_every_check_as_this_version_writes_it(), old_value_nullable=False)

    with pytest.raises(StoreTableNotAsBuilt) as refused:
        backup_catalog._migrate(conn, "postgresql")

    assert "catalog_corrections still holds old_value NOT NULL" in str(refused.value)
    assert "widen-catalog-check --name catalog_corrections_old_value_not_null" in str(refused.value)
    assert conn.dropped() == []


def test_a_postgresql_store_as_this_version_writes_it_starts_and_nothing_is_changed():
    conn = _Postgres(_every_check_as_this_version_writes_it())

    backup_catalog._migrate(conn, "postgresql")

    assert conn.dropped() == [] and not any("ADD CONSTRAINT ck_" in sql for sql in conn.sent)


def test_the_operators_command_widens_the_column_list_in_one_transaction():
    conn = _Postgres(_version_20(_every_check_as_this_version_writes_it()), old_value_nullable=False)

    plan = backup_catalog.check_change_plan(conn, "catalog_corrections_column_name_check")
    assert [d["constraint"] for d in plan["drops"]] == ["catalog_corrections_column_name_check"]
    assert plan["add"]["constraint"] == "ck_catalog_corrections_column_name"
    assert "backup_ended_at" in plan["add"]["definition"]
    done = backup_catalog.change_check(conn, plan)

    assert done["applied"] and "backup_started_at" in done["after"]
    assert ("catalog_corrections", "catalog_corrections_column_name_check") not in conn.committed[0]


def test_the_operators_command_drops_the_not_null_on_its_column_and_adds_nothing():
    conn = _Postgres(_every_check_as_this_version_writes_it(), old_value_nullable=False)

    plan = backup_catalog.check_change_plan(conn, "catalog_corrections_old_value_not_null")
    assert (plan["drops"], plan["add"], plan["state"]) == (
        [{"constraint": "catalog_corrections_old_value_not_null", "definition": "old_value NOT NULL"}], None,
        "differs")
    done = backup_catalog.change_check(conn, plan)

    assert "ALTER TABLE catalog_corrections ALTER COLUMN old_value DROP NOT NULL" in conn.sent
    assert done["after"] is None and conn.committed[1][("catalog_corrections", "old_value")] is True
    again = backup_catalog.check_change_plan(conn, "catalog_corrections_old_value_not_null")
    assert (again["drops"], again["state"]) == ([], "as this version writes it")
    backup_catalog._migrate(conn, "postgresql")      # and the start goes on


def test_the_operators_command_names_no_other_column():
    with pytest.raises(ValueError, match="catalog_corrections_old_value_not_null"):
        backup_catalog.check_change_plan(_Postgres({}), "catalog_corrections_new_value_not_null")
