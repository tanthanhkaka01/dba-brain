"""The archive tables get their primary keys - on a new store at once, on an old one by command.

`job_runs_history` and `metric_results_archive` had none (found by rules R22's guard, 0.24.0). A new
store declares them with the id each row kept (`log_id`, `result_id`). An existing store keeps its
tables - `CREATE TABLE IF NOT EXISTS` changes nothing that exists - and on this estate the archive is
14 million rows, so adding the key is not something an app starting may do on its own: it is
`db.cli archive-keys`, which reports first and adds a key only to a table it found clean. These run
it against a store built the old way. 2.0.0 adds the third archive, `app_command_requests_history`,
made keyless on purpose until the operator's word (2026-12-03): every table has a primary key. A SQLite
store's start keyed its archives itself from 2.0.0; from 2.3 it only reads the plan and stops on an archive
without its key - the start never rebuilds a table or deletes a row (the operator, 2026-12-17).
"""

from __future__ import annotations

import sqlite3

import pytest

from dbabrain.db import DbaBrainStore, archive_keys
from dbabrain.db.metric_store import SCHEMA_SQL as METRIC_SCHEMA_SQL, MetricStore
from dbabrain.db.run_requests import APP_COMMAND_REQUESTS_HISTORY_SQL, RunRequestStore
from dbabrain.db.store import SCHEMA_SQL as STORE_SCHEMA_SQL
from dbabrain.db.store_schema import StoreTableNotAsBuilt

SCHEMAS = {"job_runs_history": STORE_SCHEMA_SQL, "metric_results_archive": METRIC_SCHEMA_SQL,
           "app_command_requests_history": APP_COMMAND_REQUESTS_HISTORY_SQL}


@pytest.fixture()
def old_store(tmp_path):
    """A store as 0.23.0 built it: the archives without a key, holding rows."""
    path = tmp_path / "dbabrain.sqlite"
    DbaBrainStore(path).initialize()
    MetricStore(path).initialize()
    RunRequestStore(path).initialize()
    with sqlite3.connect(path) as conn:
        for table, key in archive_keys.ARCHIVE_KEYS.items():
            keyed = archive_keys._create_statement(SCHEMAS[table], table)
            conn.execute(f"DROP TABLE IF EXISTS {table}")
            conn.execute(keyed.replace(f"{key} INTEGER PRIMARY KEY", f"{key} INTEGER")
                         .replace("TIMESTAMPTZ", "TEXT").replace("VARCHAR(4000)", "TEXT"))
            columns = [row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')]
            for value in (1, 2, 3):
                conn.execute(f"INSERT INTO {table} ({key}, archived_at) VALUES (?, ?)",
                             (value, "2026-09-01T00:00:00Z"))
            assert key in columns
    return path


def _plan(path, **kwargs):
    store = DbaBrainStore(path)
    with store.connect() as conn:
        return {entry["table"]: entry for entry in archive_keys.plan(conn, backend="sqlite", **kwargs)}


def _apply(path):
    store = DbaBrainStore(path)
    with store.connect() as conn:
        report = archive_keys.apply(conn, backend="sqlite", schema_sql=SCHEMAS)
    # The start makes the indexes again - only once every archive has its key: one without stops it (2.3).
    if all(entry["state"] in ("keyed", "keyed-now") for entry in report):
        DbaBrainStore(path).initialize(force=True)
        MetricStore(path).initialize(force=True)
    return {entry["table"]: entry for entry in report}


def _keyed(path, table):
    with sqlite3.connect(path) as conn:
        return any(column[5] for column in conn.execute(f'PRAGMA table_info("{table}")'))


def test_a_new_store_declares_both_keys(tmp_path):
    path = tmp_path / "dbabrain.sqlite"
    DbaBrainStore(path).initialize()
    MetricStore(path).initialize()
    RunRequestStore(path).initialize()
    assert all(_keyed(path, table) for table in archive_keys.ARCHIVE_KEYS)
    assert {e["state"] for e in _plan(path).values()} == {"keyed"}


def test_the_plan_only_reads_and_says_what_it_found(old_store):
    before = old_store.read_bytes()
    plan = _plan(old_store)
    assert plan["job_runs_history"] == {"table": "job_runs_history", "key": "log_id", "rows": 3,
                                        "missing_ids": 0, "duplicate_ids": 0, "ids_that_differ": 0,
                                        "state": "ready"}
    assert not _keyed(old_store, "job_runs_history")
    assert old_store.read_bytes() == before, "the plan wrote to the store"


def test_apply_keys_a_clean_table_and_keeps_its_rows_and_its_index(old_store):
    report = _apply(old_store)
    assert {e["state"] for e in report.values()} == {"keyed-now"}
    with sqlite3.connect(old_store) as conn:
        for table, key in archive_keys.ARCHIVE_KEYS.items():
            assert _keyed(old_store, table)
            assert [row[0] for row in conn.execute(f"SELECT {key} FROM {table} ORDER BY 1")] == [1, 2, 3]
        indexes = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert {"ix_job_runs_history_created_at", "ix_metric_results_archive_collected_at"} <= indexes


def test_a_duplicated_id_leaves_that_table_alone_and_names_it(old_store):
    with sqlite3.connect(old_store) as conn:
        conn.execute("INSERT INTO job_runs_history (log_id, archived_at) VALUES (2, 'again')")
    report = _apply(old_store)
    assert report["job_runs_history"]["state"] == "blocked"
    assert report["job_runs_history"]["duplicate_ids"] == 1
    assert not _keyed(old_store, "job_runs_history")
    assert report["metric_results_archive"]["state"] == "keyed-now", "one blocked table stops no other"
    with pytest.raises(StoreTableNotAsBuilt, match="job_runs_history"):
        DbaBrainStore(old_store).initialize(force=True)


def test_an_id_held_twice_by_the_same_row_is_kept_once_and_the_table_keyed(old_store):
    """The estate's archives held 544 and 9232 ids twice, every pair the same row - an archive pass run
    again. Nothing to choose between: one is kept and the key goes on (the operator, 2026-12-03:
    every table has a primary key)."""
    with sqlite3.connect(old_store) as conn:
        conn.execute("INSERT INTO job_runs_history (log_id, archived_at) VALUES (2, '2026-09-01T00:00:00Z')")
    assert _plan(old_store)["job_runs_history"]["state"] == "ready"

    report = _apply(old_store)

    entry = report["job_runs_history"]
    assert entry["state"] == "keyed-now"
    assert entry["kept"]["same_rows"] == 1
    with sqlite3.connect(old_store) as conn:
        assert [row[0] for row in conn.execute("SELECT log_id FROM job_runs_history ORDER BY 1")] == [1, 2, 3]
        assert [row[0] for row in conn.execute(f"SELECT log_id FROM {entry['kept']['same_rows_table']}")] == [2]


def test_apply_deletes_nothing_it_moves_the_extra_copies_and_keeps_the_old_table(old_store):
    """F3 of the 2026-12-17 audit: ``archive-keys --apply`` deleted the extra copies of an id held twice and, on
    SQLite, dropped the table's old copy once the keyed one was filled - and neither is in the command's name. The
    code never deletes by itself (the operator, 2026-12-17): the extra copies move into
    ``<table>_same_rows_<stamp>``, the old copy stays as ``<table>_before_key_<stamp>``, the plan names both before
    and the answer after, and every row read before is still in the store after."""
    with sqlite3.connect(old_store) as conn:
        conn.execute("INSERT INTO job_runs_history (log_id, archived_at) VALUES (2, '2026-09-01T00:00:00Z')")
        conn.execute("CREATE INDEX ix_job_runs_history_by_hand ON job_runs_history (archived_at)")

    planned = _plan(old_store, stamp="20261217_120000")["job_runs_history"]
    assert planned["keeps"] == {"same_rows_table": "job_runs_history_same_rows_20261217_120000",
                                "old_copy_table": "job_runs_history_before_key_20261217_120000"}

    store = DbaBrainStore(old_store)
    with store.connect() as conn:
        report = {e["table"]: e for e in archive_keys.apply(conn, backend="sqlite", schema_sql=SCHEMAS,
                                                             stamp="20261217_120000")}

    kept = report["job_runs_history"]["kept"]
    assert kept == {"same_rows_table": "job_runs_history_same_rows_20261217_120000", "same_rows": 1,
                    "old_copy_table": "job_runs_history_before_key_20261217_120000", "old_copy_rows": 3,
                    "indexes_moved": ["ix_job_runs_history_by_hand"]}
    with sqlite3.connect(old_store) as conn:
        live = conn.execute("SELECT COUNT(*) FROM job_runs_history").fetchone()[0]
        moved = conn.execute("SELECT COUNT(*) FROM job_runs_history_same_rows_20261217_120000").fetchone()[0]
        old_copy = conn.execute("SELECT COUNT(*) FROM job_runs_history_before_key_20261217_120000").fetchone()[0]
        on_keyed = conn.execute("SELECT tbl_name FROM sqlite_master WHERE name = 'ix_job_runs_history_by_hand'"
                                ).fetchone()[0]
    assert (live, moved, old_copy) == (3, 1, 3), "four rows read before: three in the table, the copy kept"
    assert on_keyed == "job_runs_history", "the index is made on the keyed table, not left on the old copy"
    assert _keyed(old_store, "job_runs_history")


def test_a_sqlite_store_made_before_is_refused_at_start_and_never_rebuilt(old_store):
    """From 2.0.0 to 2.3 a SQLite store's start keyed its archives itself - a rename, a copy, a DROP of the old
    copy, and a delete of the rows an id held twice. The operator, 2026-12-17: *never drop anything, and the code
    must never drop or delete on its own.* The start now reads the plan and stops, naming the command that keys
    them; every row stays where it was."""
    from dbabrain.db import backend

    backend.reset_schema_ready()
    with sqlite3.connect(old_store) as conn:
        conn.execute("DELETE FROM schema_meta")
    with pytest.raises(StoreTableNotAsBuilt, match="archive-keys"):
        DbaBrainStore(old_store).initialize()

    assert not any(_keyed(old_store, table) for table in archive_keys.ARCHIVE_KEYS)
    with sqlite3.connect(old_store) as conn:
        for table, key in archive_keys.ARCHIVE_KEYS.items():
            assert [row[0] for row in conn.execute(f"SELECT {key} FROM {table} ORDER BY 1")] == [1, 2, 3]
        assert conn.execute("SELECT name FROM sqlite_master WHERE name LIKE '%before_key'").fetchall() == []


def test_a_sqlite_store_with_its_archives_keyed_starts(old_store):
    _apply(old_store)
    from dbabrain.db import backend

    backend.reset_schema_ready()
    with sqlite3.connect(old_store) as conn:
        conn.execute("DELETE FROM schema_meta")
    DbaBrainStore(old_store).initialize()
    MetricStore(old_store).initialize()
    RunRequestStore(old_store).initialize()
    with sqlite3.connect(old_store) as conn:
        assert conn.execute("SELECT COUNT(*) FROM metric_results_all").fetchone()[0] == 3, "the view reads the keyed archive"


def test_running_it_again_changes_nothing(old_store):
    _apply(old_store)
    assert {e["state"] for e in _apply(old_store).values()} == {"keyed"}


def test_archiving_still_works_into_a_keyed_table(old_store):
    _apply(old_store)
    store = DbaBrainStore(old_store)
    with store.connect() as conn:
        conn.execute("INSERT INTO job_runs_history (log_id, archived_at) VALUES (4, 'later')")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO job_runs_history (log_id, archived_at) VALUES (4, 'twice')")


@pytest.mark.parametrize("keyed", [True, False], ids=["keyed-archive", "archive-before-its-key"])
def test_a_row_another_pass_archived_first_is_skipped_not_refused(tmp_path, keyed):
    """Two metric batches archive at once, so the second finds its rows archived by the first. The
    keyless archive took them twice (9232 ids on the estate); the keyed one refused them and failed
    the second batch's whole collection - the minute the worker moved onto the typed store
    (2026-12-03). Skipped instead, on a store whose archive has its key and on one that has not yet."""
    from dbabrain.db.metric_results import MetricResult

    path = tmp_path / "dbabrain.sqlite"
    store = MetricStore(path)
    run = store.start_run(started_at="2026-01-01T00:00:00Z")
    store.insert_results(run_id=run, results=[MetricResult(
        target_id="T1", server_id="S1", ip="1.2.3.4", db_type="mssql", db_name="master", metric_code="X",
        metric_item=None, metric_value="1", metric_unit=None, status="OK", importance=1, message=None,
        collected_at="2026-01-01T00:00:00Z", execution_time=0.1)])
    with sqlite3.connect(path) as conn:
        if not keyed:
            keyed_ddl = archive_keys._create_statement(METRIC_SCHEMA_SQL, "metric_results_archive")
            conn.execute("DROP VIEW IF EXISTS metric_results_all")
            conn.execute("DROP TABLE metric_results_archive")
            conn.execute(keyed_ddl.replace("result_id INTEGER PRIMARY KEY", "result_id INTEGER")
                         .replace("TIMESTAMPTZ", "TEXT").replace("VARCHAR(4000)", "TEXT"))
        columns = [row[1] for row in conn.execute('PRAGMA table_info("metric_results")')]
        shared = ", ".join(column for column in columns)
        conn.execute(f"INSERT INTO metric_results_archive ({shared}, archived_at) "
                     f"SELECT {shared}, '2026-01-02T00:00:00Z' FROM metric_results")

    assert store.archive_old_results(after_seconds=86400) == 1

    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM metric_results").fetchone()[0] == 0
        archived = conn.execute("SELECT COUNT(*) FROM metric_results_archive").fetchone()[0]
    assert archived == (1 if keyed else 2)
