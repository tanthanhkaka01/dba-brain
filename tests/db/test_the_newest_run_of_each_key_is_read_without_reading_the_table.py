"""The newest run of every job and every SQL task is found key by key, not by reading the whole table.

The daemon asks for the newest ``job_runs`` row of every job_code on each cycle, and the SQL task scan for
the newest ``sql_runs`` row of every task-and-target every second. Both were ``max(id) ... GROUP BY key``,
which reads the whole table each time: 1.2 M and 1.8 M rows (10 GB) on the worker's store, 4.2 M and
1.56 M sequential scans by 2026-12-16, with the host's 8 CPUs at 94-98% (ORD 559). There are only tens of
keys, so the read now steps from key to key on an index. It must answer exactly what the old read did -
including which status counts - or a task would run twice or never.
"""

from __future__ import annotations

import json

from dbabrain.db.store import DbaBrainStore
from dbabrain.db.store_base import latest_row_per_key_sql


def _store(tmp_path):
    store = DbaBrainStore(tmp_path / "store.sqlite")
    store.initialize()
    return store


def _job(conn, code, status):
    conn.execute("INSERT INTO job_runs (job_code, level, status, message) VALUES (?, 'logging', ?, 'm')",
                 (code, status))


def _sql(conn, key, status):
    conn.execute("INSERT INTO sql_runs (run_key, sql_id, sql_code, target_no, server_id, db_type, service_name, "
                 "instance_name, database_name, credential_name, status, level, message) "
                 "VALUES (?, 1, 'c', 1, 's', 'sqlserver', '', '', '', '', ?, 'logging', 'm')", (key, status))


def test_the_newest_job_of_every_code_is_the_one_the_group_by_read_found(tmp_path):
    store = _store(tmp_path)
    with store.connect() as conn:
        for code, status in [("a", "done"), ("b", "done"), ("a", "error"), ("c", "running"), ("b", "running"),
                             ("a", "done")]:
            _job(conn, code, status)
        conn.commit()
        old = {row["job_code"]: row["log_id"] for row in conn.execute(
            "SELECT job_code, log_id FROM job_runs WHERE log_id IN (SELECT max(log_id) FROM job_runs GROUP BY job_code)")}

    latest = store.fetch_latest_job_runs_by_job_code()

    assert {code: row["log_id"] for code, row in latest.items()} == old == {"a": 6, "b": 5, "c": 4}
    assert latest["b"]["status"] == "running" and latest["a"]["message"] == "m"


def test_the_newest_sql_run_of_every_key_by_status_matches_the_old_reads(tmp_path):
    store = _store(tmp_path)
    with store.connect() as conn:
        for key, status in [("k1", "done"), ("k2", "error"), ("k1", "error"), ("k3", "running"), ("k2", "done"),
                            ("k2", "error"), ("k4", "error")]:
            _sql(conn, key, status)
        conn.commit()

    any_status = {key: row["sql_run_id"] for key, row in store.fetch_latest_sql_runs_by_run_key().items()}
    done_or_running = {key: row["sql_run_id"]
                       for key, row in store.fetch_latest_done_or_running_sql_runs_by_run_key().items()}

    assert any_status == {"k1": 3, "k2": 6, "k3": 4, "k4": 7}
    assert done_or_running == {"k1": 1, "k2": 5, "k3": 4}, "a key with no done or running row has no entry"


def test_a_scan_reads_when_a_task_ran_and_how_it_ended_and_not_its_result(tmp_path):
    """A row's ``metadata_json`` is the task's whole result - megabytes. Read with the newest row of every task it was
    31 MB a time, twice a scan, a scan every three seconds: a tenth of a CPU here and as much in the store."""
    store = _store(tmp_path)
    with store.connect() as conn:
        _sql(conn, "k1", "done")
        conn.execute("UPDATE sql_runs SET started_at = '2026-12-23T09:00:00Z', finished_at = '2026-12-23T09:00:07Z', "
                     "metadata_json = ?", (json.dumps({"rows": ["x" * 1000] * 50}),))
        conn.commit()

    for rows in (store.fetch_latest_sql_runs_by_run_key(), store.fetch_latest_done_or_running_sql_runs_by_run_key()):
        assert dict(rows["k1"]) == {"sql_run_id": 1, "run_key": "k1", "status": "done",
                                    "started_at": "2026-12-23T09:00:00Z", "finished_at": "2026-12-23T09:00:07Z"}


def test_an_empty_table_answers_nothing(tmp_path):
    store = _store(tmp_path)
    assert store.fetch_latest_job_runs_by_job_code() == {}
    assert store.fetch_latest_sql_runs_by_run_key() == {}


def test_the_read_walks_the_key_index_instead_of_grouping_the_table(tmp_path):
    store = _store(tmp_path)
    sql = latest_row_per_key_sql(table="sql_runs", key="run_key", row_id="sql_run_id", columns="r.sql_run_id")
    assert "GROUP BY" not in sql.upper() and "WITH RECURSIVE" in sql.upper()
    with store.connect() as conn:
        plan = " ".join(str(tuple(row)) for row in conn.execute("EXPLAIN QUERY PLAN " + sql))
    assert "ix_sql_runs_run_key_run_id" in plan, plan
