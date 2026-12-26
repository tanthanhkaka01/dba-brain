"""A store table that only ever holds an id of another table says so by a foreign key (1.531).

The operator, 2026-12-10: every table of the store has a primary key, and a foreign key between the
tables that belong together. Sixteen links had no key: a result's run, a backup file's restore, a
repository copy's key and file, a report's Telegram message ... - a writer that wrote a wrong id was
never stopped and a reader could not tell. ``dbabrain.db.store_keys`` adds them to a PostgreSQL store
``NOT VALID`` from each store's ``initialize``, and gives up rather than wait on a busy table: the
store's schema version then stays where it was, so the next process tries again.
"""

from __future__ import annotations

import re

import pytest

from dbabrain.db import (ai_assist_store, backup_catalog, certificate_vault, metric_store, repository_encryption_store,
                         store_keys, store_schema)


def _create_table(sql: str, table: str) -> str:
    match = re.search(rf"CREATE TABLE IF NOT EXISTS {table}\s*\((.*?)\n\);", sql, re.S)
    return match.group(1) if match else ""


_SCRIPTS = (metric_store.SCHEMA_SQL, backup_catalog.SCHEMA_SQL, repository_encryption_store.SCHEMA_SQL,
            ai_assist_store.SCHEMA_SQL, store_schema.SCHEMA_SQL, certificate_vault.SCHEMA_SQL)


@pytest.mark.parametrize("key", store_keys.FOREIGN_KEYS, ids=lambda key: key.name)
def test_each_key_names_a_column_its_table_has_and_the_parents_key(key):
    child = next((body for sql in _SCRIPTS if (body := _create_table(sql, key.table))), "")
    parent = next((body for sql in _SCRIPTS if (body := _create_table(sql, key.parent))), "")
    assert re.search(rf"^\s*{key.column}\s", child, re.M), f"{key.table} has no column {key.column}"
    assert re.search(rf"^\s*{key.parent_column}\s+\w+.*PRIMARY KEY", parent, re.M), \
        f"{key.parent}.{key.parent_column} is not its primary key"


@pytest.mark.parametrize("key", store_keys.FOREIGN_KEYS, ids=lambda key: key.name)
def test_each_key_is_added_by_the_store_that_builds_its_table_and_by_the_one_that_builds_its_parent(key):
    lists = (store_keys.METRIC_TABLES, store_keys.CATALOG_TABLES, store_keys.REPOSITORY_TABLES,
             store_keys.MAIN_TABLES, store_keys.AI_TABLES, store_keys.CERTIFICATE_TABLES)
    assert any(key.table in tables for tables in lists), f"no store passes {key.table}"
    assert any(key.parent in tables for tables in lists), f"no store passes {key.parent}"


def test_every_key_has_its_own_name():
    names = [key.name for key in store_keys.FOREIGN_KEYS]
    assert len(names) == len(set(names))


class _FakePostgres:
    """Answers the catalog reads from sets, and records what it runs."""

    def __init__(self, tables, present=(), lock_fails=()):
        self.tables, self.present, self.lock_fails = set(tables), set(present), set(lock_fails)
        self.ran: list[str] = []

    def execute(self, sql, params=()):
        self.ran.append(sql)
        if "information_schema.tables" in sql:
            return _Rows([{"table_name": name} for name in self.tables])
        if "pg_constraint" in sql:
            return _Rows([{"conname": name} for name in self.present])
        if sql.startswith("ALTER TABLE") and any(f"CONSTRAINT {name} " in sql for name in self.lock_fails):
            raise RuntimeError("canceling statement due to lock timeout")
        return _Rows([])


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows


def _added(conn):
    return [sql.split("ADD CONSTRAINT ")[1].split(" ")[0] for sql in conn.ran if "ADD CONSTRAINT" in sql]


def test_the_keys_touching_a_stores_tables_are_added_not_valid_each_in_its_own_savepoint():
    conn = _FakePostgres(store_keys.METRIC_TABLES)
    assert store_keys.hold_foreign_keys(conn, store_keys.METRIC_TABLES) is True
    assert _added(conn) == ["fk_metric_results_run", "fk_metric_results_archive_run", "fk_target_health_run",
                            "fk_target_health_history_run"]
    adds = [sql for sql in conn.ran if "ADD CONSTRAINT" in sql]
    assert all(sql.endswith("NOT VALID") for sql in adds), "the rows already there are not read at the upgrade"
    assert conn.ran.count("SAVEPOINT store_foreign_key") == 4
    assert conn.ran.count("SET LOCAL lock_timeout = '5s'") == 4


def test_a_key_already_there_is_not_added_again():
    conn = _FakePostgres(store_keys.METRIC_TABLES, present={"fk_metric_results_run"})
    assert store_keys.hold_foreign_keys(conn, store_keys.METRIC_TABLES) is True
    assert "fk_metric_results_run" not in _added(conn)


def test_a_key_whose_other_table_is_not_built_yet_is_left_to_that_tables_store():
    conn = _FakePostgres(store_keys.REPOSITORY_TABLES)  # the catalog not built yet
    assert store_keys.hold_foreign_keys(conn, store_keys.REPOSITORY_TABLES) is True
    added = _added(conn)
    assert "fk_repository_encrypted_files_file" not in added and "fk_repository_encrypted_files_key" in added
    later = _FakePostgres(set(store_keys.REPOSITORY_TABLES) | set(store_keys.CATALOG_TABLES), present=set(added))
    assert store_keys.hold_foreign_keys(later, store_keys.CATALOG_TABLES) is True
    assert {"fk_repository_encrypted_files_file", "fk_repository_encrypted_rows_file"} <= set(_added(later))


def test_a_key_not_had_within_its_lock_wait_is_rolled_back_and_answers_not_held():
    conn = _FakePostgres(store_keys.METRIC_TABLES, lock_fails={"fk_metric_results_run"})
    assert store_keys.hold_foreign_keys(conn, store_keys.METRIC_TABLES) is False
    assert "ROLLBACK TO SAVEPOINT store_foreign_key" in conn.ran
    assert "fk_target_health_run" in _added(conn), "one busy table does not stop the others"
