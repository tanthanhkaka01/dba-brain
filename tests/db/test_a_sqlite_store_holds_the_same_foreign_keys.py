"""A new SQLite store holds the same foreign keys a PostgreSQL store does (1.536).

The operator, 2026-12-10: *in dbabrain's store (schema dbabrain on PostgreSQL, and the matching SQLite
DDL) every table has a primary key, and a foreign key between the tables that belong together.* 1.531
added the sixteen keys to PostgreSQL only, by ``ALTER TABLE``: SQLite cannot add a constraint to a table
once made, and the ``CREATE TABLE`` both backends share could not name them - PostgreSQL refuses a
reference to a table not made yet (``backup_files`` before ``restore_runs``, the assistant's table in
another store's script). SQLite takes the reference whatever the order, so its connection adds the keys
as it renders the DDL, from ``store_keys``'s one list; PostgreSQL keeps its ``ALTER``.
"""

from __future__ import annotations

import sqlite3

import pytest

from dbabrain.db import backend, store_keys


def _new_store(tmp_path):
    from dbabrain.db.ai_assist_store import AiAssistStore
    from dbabrain.db.backup_catalog import BackupCatalogStore
    from dbabrain.db.certificate_vault import CertificateVault
    from dbabrain.db.metric_store import MetricStore
    from dbabrain.db.repository_encryption_store import RepositoryEncryptionStore
    from dbabrain.db.store import DbaBrainStore

    path = tmp_path / "store.sqlite"
    # db init's order: the Telegram and catalog tables first, the repository and assistant on first use.
    for store in (DbaBrainStore, MetricStore, BackupCatalogStore, RepositoryEncryptionStore, AiAssistStore,
                  CertificateVault):
        store(path).initialize()
    return path


def test_a_new_sqlite_store_carries_every_key_by_its_name_s_columns(tmp_path):
    path = _new_store(tmp_path)
    with sqlite3.connect(path) as conn:
        tables = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        held = {(table, row[3], row[2], row[4]) for table in tables
                for row in conn.execute(f"PRAGMA foreign_key_list({table})")}
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    for key in store_keys.FOREIGN_KEYS:
        assert (key.table, key.column, key.parent, key.parent_column) in held, key.name


def test_a_result_whose_run_is_not_there_is_refused(tmp_path):
    from dbabrain.db.metric_store import MetricStore

    store = MetricStore(tmp_path / "store.sqlite")
    store.initialize()
    with store.connect() as conn:
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            conn.execute("INSERT INTO metric_results (run_id, metric_code, status, collected_at) "
                         "VALUES (999, 'OS_CPU_USAGE', 'OK', '2026-12-11T00:00:00Z')")
        conn.execute("INSERT INTO metric_runs (run_id, started_at, status) VALUES (999, '2026-12-11T00:00:00Z', 'done')")
        conn.execute("INSERT INTO metric_results (run_id, metric_code, status, collected_at) "
                     "VALUES (999, 'OS_CPU_USAGE', 'OK', '2026-12-11T00:00:00Z')")


def test_the_keys_go_inside_the_right_create_table_and_only_once():
    ddl = ("CREATE TABLE IF NOT EXISTS metric_results\n(\n    result_id INTEGER PRIMARY KEY,\n    run_id INTEGER NOT NULL,\n"
           "    status VARCHAR(4000) CHECK (status IN ('OK', '(odd)')) -- a ( in a comment\n);\n"
           "CREATE INDEX IF NOT EXISTS ix ON metric_results(run_id);\n"
           "CREATE TABLE IF NOT EXISTS metric_runs\n(\n    run_id INTEGER PRIMARY KEY\n);\n")
    rendered = store_keys.with_sqlite_keys(ddl)
    assert rendered.count("fk_metric_results_run") == 1
    table = rendered[:rendered.index("CREATE INDEX")]
    assert table.rstrip().endswith("CONSTRAINT fk_metric_results_run FOREIGN KEY (run_id) REFERENCES metric_runs (run_id)\n);")
    assert store_keys.with_sqlite_keys(rendered) == rendered, "rendering twice adds nothing"
    assert "FOREIGN KEY" not in rendered[rendered.index("CREATE TABLE IF NOT EXISTS metric_runs"):]


def test_postgresql_s_ddl_names_no_key_it_could_not_build_in_order():
    from dbabrain.db import backup_catalog

    statements = [backend.translate_statement(s) for s in backend.split_statements(backup_catalog.SCHEMA_SQL)]
    files = next(s for s in statements if s and "CREATE TABLE IF NOT EXISTS backup_files" in s)
    assert "fk_backup_files_last_restore_run" not in files, "restore_runs is made after backup_files"
    assert "fk_backup_files_last_restore_run" in backend.render_sqlite_ddl(backup_catalog.SCHEMA_SQL)


def test_a_child_made_before_its_parent_carries_no_key_and_still_takes_rows(tmp_path):
    """SQLite takes a reference to a missing table and then refuses every insert into the child, so a
    key whose parent is not there - the assistant's store opened alone - is left out, as on PostgreSQL."""
    from dbabrain.db.ai_assist_store import AiAssistStore

    path = tmp_path / "ai.sqlite"
    AiAssistStore(path).initialize()
    with sqlite3.connect(path) as conn:
        parents = {row[2] for row in conn.execute("PRAGMA foreign_key_list(ai_requests)")}
    assert "telegram_messages" not in parents
    rendered = store_keys.with_sqlite_keys("CREATE TABLE IF NOT EXISTS ai_requests\n(\n    request_id INTEGER PRIMARY KEY,\n"
                                           "    telegram_message_id INTEGER\n);", ["telegram_messages"])
    assert "fk_ai_requests_telegram_message" in rendered, "with its parent in the file, the key is there"


def test_a_sqlite_table_made_before_keeps_its_shape(tmp_path):
    from dbabrain.db.metric_store import MetricStore

    path = tmp_path / "old.sqlite"
    MetricStore(path).initialize()
    with sqlite3.connect(path) as conn:  # metric_results as a store before 1.536 made it: no key
        conn.execute("ALTER TABLE metric_results RENAME TO metric_results_made_now")
        conn.execute("CREATE TABLE metric_results AS SELECT * FROM metric_results_made_now WHERE 0 = 1")
        conn.execute("INSERT INTO metric_results (run_id, metric_code, status, collected_at) VALUES (5, 'X', 'OK', 'now')")
    MetricStore(path).initialize(force=True)
    with sqlite3.connect(path) as conn:
        assert conn.execute("PRAGMA foreign_key_list(metric_results)").fetchall() == []
        assert conn.execute("SELECT COUNT(*) FROM metric_results").fetchone()[0] == 1


def test_an_old_keyless_archive_is_rebuilt_with_its_key_and_keeps_a_row_whose_run_is_gone(tmp_path):
    """db archive-keys rebuilds an old SQLite archive to give it its primary key; the CREATE now
    carries the run's key too, and a row whose run is gone is copied as it was - never lost, never a
    failed rebuild - as PostgreSQL adds a key NOT VALID."""
    from dbabrain.db import archive_keys
    from dbabrain.db.backend import open_sqlite_connection
    from dbabrain.db.metric_store import SCHEMA_SQL, MetricStore

    path = tmp_path / "old.sqlite"
    MetricStore(path).initialize()
    conn = open_sqlite_connection(path)
    conn.execute("ALTER TABLE metric_results_archive RENAME TO metric_results_archive_made_now")
    conn.execute("CREATE TABLE metric_results_archive AS SELECT * FROM metric_results_archive_made_now WHERE 0 = 1")
    conn.execute("INSERT INTO metric_results_archive (result_id, run_id, metric_code, status, collected_at) "
                 "VALUES (1, 77, 'X', 'OK', '2026-01-01T00:00:00Z')")
    conn.commit()

    report = archive_keys.apply(conn, backend="sqlite", schema_sql={"metric_results_archive": SCHEMA_SQL})

    assert {entry["table"]: entry["state"] for entry in report}["metric_results_archive"] == "keyed-now"
    assert conn.execute("SELECT COUNT(*) FROM metric_results_archive").fetchone()[0] == 1
    assert [row[2] for row in conn.execute("PRAGMA foreign_key_list(metric_results_archive)")] == ["metric_runs"]
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1, "the connection checks keys again"
    conn.close()
