"""A store constraint is never dropped at start - one that is not what this version builds stops the start.

Until 2.3 two start-up migrations dropped constraints on their own: the envelope tables (``repository_keys``,
``backup_certificates``) dropped schema 1's UNIQUE on PostgreSQL and rebuilt the table on SQLite, and the backup
catalog dropped every named CHECK and added it again at each catalog version - and on a new PostgreSQL store it
dropped the column CHECKs its own CREATE TABLE had just made. The operator, 2026-12-17, after a start-up rebuild came
within a foreign key of losing 715 rows: *never drop anything, and the code must never drop or delete on its own.*
These tests hold that each migration adds what a table lacks, leaves alone what already says the same, and refuses -
naming what the operator must change - what says something else, with no DROP sent.
"""
from __future__ import annotations

import re

import pytest

from dbabrain.db import backup_catalog, envelope_generations
from dbabrain.db.store_schema import StoreTableNotAsBuilt
from dbabrain.lib import integrity as I


class _PostgresConn:
    """The statements a migration sends, and the catalog it reads: ``constraints`` maps ``(table, name)`` to the
    definition PostgreSQL would give; ``rendered`` is what a CHECK added to the temporary probe reads back as."""

    def __init__(self, constraints: dict[tuple[str, str], str] | None = None, *, rendered=None) -> None:
        self.constraints = dict(constraints or {})
        self.rendered = rendered or (lambda check: f"CHECK ({check})")
        self.sent: list[str] = []
        self._probe = ""

    def execute(self, sql: str, params=()):
        self.sent.append(sql)
        row = None
        if "FROM pg_constraint" in sql:
            name, table = params
            if table == "pg_temp.catalog_check_probe":
                row = {"definition": self.rendered(self._probe), "n": 1}
            elif (table, name) in self.constraints:
                row = {"definition": self.constraints[(table, name)], "n": 1}
            elif "COUNT(*)" in sql:
                row = {"n": 0}
        probe = re.match(r"ALTER TABLE catalog_check_probe ADD CONSTRAINT catalog_check_probe CHECK \((.*)\) NOT VALID$",
                         sql, re.DOTALL)
        if probe:
            self._probe = probe.group(1)
        return _Answer(row)

    def dropped(self) -> list[str]:
        return [sql for sql in self.sent if re.search(r"\bDROP\b", sql)]


class _Answer:
    def __init__(self, row) -> None:
        self.row = row

    def fetchone(self):
        return self.row

    def fetchall(self):
        return [] if self.row is None else [self.row]


# --------------------------------------------------------------------------- the envelope tables
def test_an_envelope_table_still_holding_schema_ones_unique_is_refused_and_nothing_is_sent():
    conn = _PostgresConn({("repository_keys", "uq_repository_keys_recipient"): "UNIQUE (recipient)"})

    with pytest.raises(StoreTableNotAsBuilt, match="ALTER TABLE repository_keys DROP CONSTRAINT uq_repository_keys"):
        envelope_generations.migrate(conn, "postgresql", table="repository_keys",
                                     old_constraint="uq_repository_keys_recipient",
                                     index="uq_repository_keys_recipient_active", unique_columns=("recipient",))

    assert [sql for sql in conn.sent if not sql.startswith("SELECT")] == [], "refused before anything was changed"


def test_an_envelope_table_built_without_it_gets_its_columns_and_index_and_no_drop():
    conn = _PostgresConn()

    envelope_generations.migrate(conn, "postgresql", table="repository_keys",
                                 old_constraint="uq_repository_keys_recipient",
                                 index="uq_repository_keys_recipient_active", unique_columns=("recipient",))

    assert conn.dropped() == []
    assert any("ADD COLUMN IF NOT EXISTS retired_at" in sql for sql in conn.sent)
    assert any("CREATE UNIQUE INDEX IF NOT EXISTS uq_repository_keys_recipient_active" in sql for sql in conn.sent)


# --------------------------------------------------------------------------- the backup catalog
def _every_named_check() -> dict[tuple[str, str], str]:
    """Every named CHECK the catalog holds, each as this version writes it."""
    held = {(table, f"ck_{table}_{column}"): f"CHECK ({I.check_list(column, allowed)})"
            for table, column, allowed in backup_catalog.WIDENED_CHECKS}
    held.update({(table, name): f"CHECK ({check})" + ("" if validate else " NOT VALID")
                 for table, name, check, validate in backup_catalog.ADDED_CONSTRAINTS})
    return held


def test_a_catalog_holding_every_check_as_this_version_writes_it_is_left_as_it_is():
    conn = _PostgresConn(_every_named_check())

    backup_catalog._migrate(conn, "postgresql")

    assert conn.dropped() == []
    assert not any("ADD CONSTRAINT ck_" in sql for sql in conn.sent), "a CHECK already held is not added again"


def test_a_check_a_catalog_table_lacks_is_added_without_a_drop():
    held = _every_named_check()
    del held[("restore_runs", "ck_restore_runs_action")]
    conn = _PostgresConn(held)

    backup_catalog._migrate(conn, "postgresql")

    assert conn.dropped() == []
    assert [sql for sql in conn.sent if "ADD CONSTRAINT ck_" in sql] == [
        f"ALTER TABLE restore_runs ADD CONSTRAINT ck_restore_runs_action CHECK ({I.check_list('action', I.RUN_ACTIONS)})"]


def test_a_check_that_says_something_else_is_refused_naming_both_texts():
    held = _every_named_check()
    held[("backup_files", "ck_backup_files_file_type")] = "CHECK (file_type IN ('BAK'))"
    conn = _PostgresConn(held)

    with pytest.raises(StoreTableNotAsBuilt) as refused:
        backup_catalog._migrate(conn, "postgresql")

    said = str(refused.value)
    assert "ck_backup_files_file_type as CHECK (file_type IN ('BAK'))" in said
    assert "'EXP_DUMP'" in said and "drop ck_backup_files_file_type by hand" in said
    assert conn.dropped() == [], "the probe is rolled back, never dropped"


def test_a_catalog_table_still_holding_version_ones_column_check_is_refused():
    held = _every_named_check()
    held[("restore_runs", "restore_runs_action_check")] = "CHECK (action IN ('restore', 'copy_only'))"
    conn = _PostgresConn(held)

    with pytest.raises(StoreTableNotAsBuilt, match="restore_runs_action_check of catalog version 1"):
        backup_catalog._migrate(conn, "postgresql")

    assert conn.dropped() == []


def test_a_check_proven_later_is_compared_by_its_rule_not_by_not_valid():
    held = _every_named_check()
    table, name, check, _validate = next(c for c in backup_catalog.ADDED_CONSTRAINTS if not c[3])
    held[(table, name)] = f"CHECK ({check})"        # validated since by hand: PostgreSQL drops the NOT VALID
    conn = _PostgresConn(held, rendered=lambda text: f"CHECK ({text}) NOT VALID")

    backup_catalog._migrate(conn, "postgresql")

    assert conn.dropped() == []


@pytest.mark.parametrize("table,column", [(t, c) for t, c, _allowed in backup_catalog.WIDENED_CHECKS])
def test_a_new_catalog_table_declares_its_list_check_by_name_never_as_a_column_check(table, column):
    """A column CHECK is named by PostgreSQL (``<table>_<column>_check``) and the start used to drop it right after
    the CREATE made it. The CREATE now declares the named one only, so a new table is built whole."""
    body = re.search(rf"CREATE TABLE IF NOT EXISTS {table}\s*\((.*?)\n\);", backup_catalog.SCHEMA_SQL, re.DOTALL)
    assert body is not None, table
    text = body.group(1)
    assert f"CONSTRAINT ck_{table}_{column} CHECK" in text
    assert not re.search(rf"^\s*{column} [^\n]*CHECK \({column} IN", text, re.MULTILINE), \
        f"{table}.{column} still carries a column CHECK"
