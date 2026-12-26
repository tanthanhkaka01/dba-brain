"""A SQL task run past the node's age moves from ``sql_runs`` to ``sql_runs_history``, whole: nothing of it is dropped.

Nothing ever took a run out of ``sql_runs``. A few tasks that run every few seconds made it two million rows and 12 GB, while
``job_runs`` next to it had been swept for months. The move is that one's - every row kept, the age the node's own, in seconds -
and differs in what else the table is read for:

* the schedule is read off a task's newest run. Moved, a task that runs once a quarter would be due at once - on production;
* a running row is a claim. Moved, a second copy of the task starts on top of the first;
* an SLA is graded from these rows. If its window ended where the age does, the grade would quietly be that of fewer days;
* the age is the node's to state. Until it does, no run moves.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from tests.db.test_sql_task_claims import sql_command, sql_target

from dbabrain.db import DbaBrainStore, store_sql_runs
from dbabrain.db.sla_store import SlaStore
from dbabrain.jobs import daemon
from dbabrain.sla import sql_run_sli
from dbabrain.sql_tasks import runner

DAY = 86400
AGE = 90 * DAY
NOW = datetime.now(timezone.utc)

#: What a run's metadata carries, from the versions that wrote the most: the inventory record, the rows, the claim.
HEAVY = {"trigger": "forced", "claim_node": "worker-1", "claim_pid": 41, "claim_host": "host-1", "claim_started": "17",
         "connected_to": {"host": "192.0.2.10", "port": 1433}, "output_note": "output=xlsx failed to write: disk full",
         "database": {"ip": "192.0.2.10", "metrics": {"x": "y" * 500}}, "credential": {"password_ref": "REF"},
         "sql_files": ["/app/a.sql"], "input": {"stderr_tail": "progress"},
         "file_results": [{"file_name": "a.sql", "result_sets": [{"columns": ["n"], "rows": [["a-returned-value"]]}]}],
         "result": {"rows": 1, "bytes": 90, "truncated": False, "kept_rows": 1, "max_bytes": 131072,
                    "file": {"path": "/app/runtime/output/a.csv"}}}


def _stamp(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def store(tmp_path):
    store = DbaBrainStore(tmp_path / "store.sqlite")
    store.initialize()
    return store


def _run(store, days_ago, *, status="done", key="9|1", sql_id=9, code="SQLSERVER-009", metadata=None, message="finished"):
    """One run as the store holds it, ``days_ago`` old. Written past the store's own insert, which stamps the time itself
    and refuses a second running row of one key."""
    with store.connect() as conn:
        return int(conn.execute(
            "INSERT INTO sql_runs (created_at, run_key, sql_id, sql_code, target_no, server_id, db_type, service_name, "
            "instance_name, database_name, credential_name, status, level, message, started_at, finished_at, duration_ms, "
            "row_count, result_json, error_text, host_name, metadata_json) VALUES (?, ?, ?, ?, 1, 'ACME-192-0-2-10', "
            "'sqlserver', 'svc', 'inst', 'APPDB', 'cred', ?, 'logging', ?, ?, ?, 7000, 1, ?, ?, 'host-1', ?)",
            (_stamp(days_ago), key, sql_id, code, status, message, _stamp(days_ago), _stamp(days_ago - 0.0001),
             json.dumps({"files": [{"result_sets": [{"columns": ["n"], "rows": [["a-returned-value"]]}]}]}),
             "boom" if status == "error" else None, json.dumps({"trigger": "scheduled"} if metadata is None else metadata)),
        ).lastrowid)


def _ids(store, table):
    with store.connect() as conn:
        return [row["sql_run_id"] for row in conn.execute(f"SELECT sql_run_id FROM {table} ORDER BY sql_run_id")]


# --------------------------------------------------------------------------- #
# What moves
# --------------------------------------------------------------------------- #
def test_an_aged_run_is_in_the_history_as_it_was_its_result_with_it(store) -> None:
    old = _run(store, 200, status="error", metadata=HEAVY, message="SQL task SQLSERVER-009 failed at a.sql.")
    recent, newest = _run(store, 10), _run(store, 1)
    with store.connect() as conn:
        before = dict(conn.execute("SELECT * FROM sql_runs WHERE sql_run_id = ?", (old,)).fetchone())

    assert store.archive_old_sql_runs(after_seconds=AGE) == 1

    assert _ids(store, "sql_runs") == [recent, newest] and _ids(store, "sql_runs_history") == [old]
    with store.connect() as conn:
        after = dict(conn.execute("SELECT * FROM sql_runs_history").fetchone())
    assert after.pop("archived_at") and after == before
    assert "a-returned-value" in after["result_json"] and json.loads(after["metadata_json"]) == HEAVY


def test_the_history_has_every_column_of_a_run(store) -> None:
    """A column added to ``sql_runs`` later fails here, or it would go missing from old runs with nobody the wiser."""
    with store.connect() as conn:
        live, moved = ({row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
                       for table in ("sql_runs", "sql_runs_history"))
    taken = {name.strip() for name in store_sql_runs._SQL_RUN_ARCHIVE_COLUMNS.split(",")}
    assert taken == live and moved == live | {"archived_at"}


# --------------------------------------------------------------------------- #
# What never moves
# --------------------------------------------------------------------------- #
def test_the_newest_run_of_each_task_stays_and_so_does_the_one_that_last_succeeded(store) -> None:
    _run(store, 500)
    succeeded = _run(store, 400)
    _run(store, 300, status="error")
    newest = _run(store, 200, status="error")
    other_task = _run(store, 500, key="12|1", sql_id=12)

    assert store.archive_old_sql_runs(after_seconds=AGE) == 2

    assert _ids(store, "sql_runs") == [succeeded, newest, other_task]
    assert store.fetch_latest_sql_run_for_sql_id(sql_id=9)["sql_run_id"] == succeeded, "its result is still there to be read"


def test_a_running_row_stays_whatever_its_age(store) -> None:
    """It is the claim: gone, the next scan starts a second copy. The sweep that closes dead runs reads it here too."""
    running = _run(store, 400, status="running")
    _run(store, 300)
    newest = _run(store, 1)

    store.archive_old_sql_runs(after_seconds=AGE)

    assert _ids(store, "sql_runs") == [running, newest]


def test_a_task_that_never_succeeded_is_swept_like_any_other(store) -> None:
    """It has no newest ``done`` run, and SQL's NOT IN is true of no row when one of the values is NULL."""
    for days in (500, 400, 300):
        _run(store, days, status="error")
    assert store.archive_old_sql_runs(after_seconds=AGE) == 2


def test_a_task_that_runs_once_a_year_is_not_due_because_its_last_run_aged(store) -> None:
    target = sql_target(repeat_interval=365 * DAY)
    for days in (930, 565, 200):
        _run(store, days, key=target.run_key)

    store.archive_old_sql_runs(after_seconds=AGE)

    assert runner.due_sql_tasks(
        commands={9: sql_command()}, targets=[target],
        latest_runs=store.fetch_latest_done_or_running_sql_runs_by_run_key(),
        latest_any_runs=store.fetch_latest_sql_runs_by_run_key()) == []


# --------------------------------------------------------------------------- #
# Whoever reads further back than the age
# --------------------------------------------------------------------------- #
def test_an_sla_window_longer_than_the_age_reads_the_same_runs_and_the_same_verdicts(store) -> None:
    for days, status, metadata in [
            (29, "done", {"trigger": "scheduled"}), (28, "error", {"trigger": "scheduled"}), (27, "done", {"trigger": "forced"}),
            (26, "error", {"stale_running": True}), (25, "error", {"stale_running": True, "timed_out": True}),
            (24, "done", {}), (1, "done", {"trigger": "scheduled"})]:
        _run(store, days, status=status, metadata=metadata)
    sla = SlaStore(store.sqlite_path)

    def read():
        return [(row["sql_run_id"], row["started_at"], sql_run_sli.verdict_of(row))
                for row in sla.fetch_sql_runs(sql_codes=("SQLSERVER-009",), since=_stamp(30), until=_stamp(0))]

    before = read()
    assert store.archive_old_sql_runs(after_seconds=7 * DAY) == 6

    assert read() == before
    assert [verdict for _id, _at, verdict in before] == ["good", "bad", "forced", "collection", "bad", "good", "good"]


def test_the_history_of_runs_is_one_list_whichever_table_a_run_is_in(store) -> None:
    kept = _run(store, 400, key="12|1", sql_id=12)
    old = [_run(store, days) for days in (300, 200)]
    new = [_run(store, days) for days in (2, 1)]
    store.archive_old_sql_runs(after_seconds=AGE)

    def listed(**asked):
        return [row["sql_run_id"] for row in store.fetch_recent_sql_runs(**asked)]

    assert listed(limit=10) == [*reversed(new), *reversed(old), kept]
    assert listed(limit=3) == [*reversed(new), old[1]], "the newest first, and no more than were asked for"
    assert listed(limit=10, sql_id=9) == [*reversed(new), *reversed(old)]


# --------------------------------------------------------------------------- #
# One pass is short, and whole
# --------------------------------------------------------------------------- #
def test_one_pass_moves_one_batch_and_the_backlog_drains_over_the_next(store) -> None:
    """It runs in the loop that starts due commands: the first pass over months of runs must not hold it."""
    for number in range(4):
        for key in ("9|1", "9|2"):
            _run(store, 200 - number, key=key)

    passes = [store.archive_old_sql_runs(after_seconds=AGE, batch_size=4, max_batches=1) for _ in range(3)]

    assert passes == [4, 2, 0]
    assert len(_ids(store, "sql_runs")) == 2, "the newest of each"


def test_a_pass_that_breaks_off_leaves_every_run_where_it_was(store) -> None:
    for days in (400, 300, 200, 1):
        _run(store, days)
    before = _ids(store, "sql_runs")
    with store.connect() as conn:
        conn.execute("CREATE TRIGGER gone_midway BEFORE DELETE ON sql_runs BEGIN SELECT RAISE(ABORT, 'the store went away'); END")

    with pytest.raises(sqlite3.Error, match="the store went away"):
        store.archive_old_sql_runs(after_seconds=AGE)

    assert _ids(store, "sql_runs") == before and _ids(store, "sql_runs_history") == [], "copied and not taken out is twice there"


def test_a_run_already_in_the_history_is_taken_out_and_not_refused(store) -> None:
    """Two sweeps at once, as the lease moves: the second must not stop at a key the first has written."""
    old = _run(store, 200)
    _run(store, 1)
    with store.connect() as conn:
        columns = store_sql_runs._SQL_RUN_ARCHIVE_COLUMNS
        conn.execute(f"INSERT INTO sql_runs_history ({columns}, archived_at) "
                     f"SELECT {columns}, ? FROM sql_runs WHERE sql_run_id = ?", (_stamp(0), old))

    assert store.archive_old_sql_runs(after_seconds=AGE) == 1
    assert old not in _ids(store, "sql_runs") and _ids(store, "sql_runs_history") == [old]


def test_the_aged_runs_are_found_on_the_keys_index_and_not_by_reading_the_table(store) -> None:
    """Once the backlog is gone each pass finds a hundred rows or none. Found by age alone that is a read of the whole table,
    every five minutes, for nothing."""
    _run(store, 200)
    _run(store, 1)
    asked: list[str] = []
    with store.connect() as conn:
        conn.set_trace_callback(asked.append)
        store_sql_runs._aged_sql_run_ids(conn, cutoff=_stamp(90), limit=10)
        conn.set_trace_callback(None)
        plans = [str(tuple(step)) for sql in asked for step in conn.execute(f"EXPLAIN QUERY PLAN {sql}")]
    touching = [plan for plan in plans if "sql_runs" in plan]
    assert touching and not [plan for plan in touching if "SCAN" in plan and "INDEX" not in plan], touching
    assert any("ix_sql_runs_run_key" in plan and "created_at<" in plan for plan in touching), touching


# --------------------------------------------------------------------------- #
# The daemon and the node's own number
# --------------------------------------------------------------------------- #
@pytest.fixture(autouse=True)
def _a_daemon_that_has_not_swept():
    fresh = {"last_swept_at": float("-inf"), "said_not_configured": 0.0}
    daemon._SQL_RUNS_SWEEP_STATE.update(fresh)
    yield
    daemon._SQL_RUNS_SWEEP_STATE.update(fresh)


@pytest.fixture
def heard():
    said: list[str] = []
    handler = logging.Handler()
    handler.emit = lambda record: said.append(record.getMessage())
    logger = logging.getLogger("test.sql_runs_sweep")
    logger.setLevel(logging.DEBUG)
    logger.addHandler(handler)
    yield logger, said
    logger.removeHandler(handler)


def test_a_node_that_states_no_age_keeps_every_run_whole_and_hears_the_field_once(store, heard) -> None:
    logger, said = heard
    for days in (400, 300, 1):
        _run(store, days)

    for now in (1000.0, 9000.0):
        assert daemon.sweep_sql_runs_history(store=store, after_seconds=None, logger=logger, now=now) == 0

    assert len(_ids(store, "sql_runs")) == 3 and _ids(store, "sql_runs_history") == []
    assert len([line for line in said if "sql_runs_archive_after_seconds" in line and "not_configured" in line]) == 1, said


def test_the_daemon_sweeps_once_an_interval_and_says_how_many_moved(store, heard) -> None:
    logger, said = heard
    for days in (400, 300, 1):
        _run(store, days)

    # The first pass comes at once, on a machine that has been up for a second too.
    moved = [daemon.sweep_sql_runs_history(store=store, after_seconds=AGE, logger=logger, now=now)
             for now in (1.0, 100.0, 1000.0)]

    assert moved == [2, 0, 0]
    assert [line for line in said if "sql_runs_sweep" in line and "moved=2" in line], said


def test_a_sweep_that_fails_is_said_and_does_not_reach_the_scheduler(heard) -> None:
    logger, said = heard

    class Broken:
        def archive_old_sql_runs(self, **_):
            raise RuntimeError("store unreachable")

    assert daemon.sweep_sql_runs_history(store=Broken(), after_seconds=AGE, logger=logger, now=1000.0) == 0
    assert [line for line in said if "store unreachable" in line], said


def test_the_age_is_the_store_files_in_seconds_and_absent_is_none(tmp_path) -> None:
    from dbabrain.lib.config import parse_config
    from dbabrain.lib.errors import InvalidConfig

    def read(**fields):
        path = tmp_path / "store_config.json"
        path.write_text(json.dumps({"backend": "sqlite", **fields}), encoding="utf-8")
        return parse_config({"store_config_file": str(path)}, base_dir=tmp_path).store

    assert read(sql_runs_archive_after_seconds=AGE).sql_runs_archive_after_seconds == AGE
    assert read(job_runs_archive_after_seconds=DAY).sql_runs_archive_after_seconds is None, "one table's age is not the other's"
    for wrong in (0, -1, "90d", True, 1.5, None):
        with pytest.raises((ValueError, InvalidConfig), match="sql_runs_archive_after_seconds"):
            read(sql_runs_archive_after_seconds=wrong)
