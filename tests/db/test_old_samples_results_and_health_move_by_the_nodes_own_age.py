"""Metric samples, SLA results and server health older than the node's age move to the table beside them, whole.

``sla_results`` and ``target_health`` only ever grew: 11 million rows each, read for the newest run alone. ``metric_results`` did
move, at 30 days, a number that stood in the code. Each age is the node's own now, in seconds, in ``store_config.json``.

What could go wrong differs by table, and is what these tests are about:

* the next SLA run is compared with the newest one. Moved away, a fleet that broke meanwhile is compared with nothing, and
  nothing is said of it;
* a run asked for by its number is somewhere else after the move;
* a node that states a shorter age has months of samples to move, under the table every collection writes to.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from dbabrain.db import history_move, metric_store, sla_store
from dbabrain.db.metric_store import MetricStore
from dbabrain.db.sla_results import state_key
from dbabrain.db.sla_store import SlaStore
from dbabrain.jobs import daemon

DAY = 86400
AGE = 90 * DAY
NOW = datetime.now(timezone.utc)


def _stamp(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def metrics(tmp_path):
    store = MetricStore(tmp_path / "store.sqlite")
    store.initialize()
    return store


@pytest.fixture
def sla(tmp_path):
    store = SlaStore(tmp_path / "store.sqlite")
    store.initialize()
    return store


def _rows(store, table, columns="*"):
    with store.connect() as conn:
        return [dict(row) for row in conn.execute(f"SELECT {columns} FROM {table} ORDER BY 1")]


def _collected(store, *days):
    """One collection a day: its run, one sample and one health row."""
    for number, ago in enumerate(days, start=1):
        with store.connect() as conn:
            run = conn.execute("INSERT INTO metric_runs (started_at, status) VALUES (?, 'OK')", (_stamp(ago),)).lastrowid
            conn.execute("INSERT INTO metric_results (run_id, target_id, server_id, metric_code, status, importance, message, "
                         "collected_at) VALUES (?, 't', 'ACME-1', 'M', 'OK', 1, ?, ?)", (run, f"sample {number}", _stamp(ago)))
            conn.execute("INSERT INTO target_health (run_id, target_id, server_id, status, score, ok_count, message, collected_at) "
                         "VALUES (?, 't', 'ACME-1', 'OK', 100, 1, ?, ?)", (run, f"health {number}", _stamp(ago)))


def _graded(store, *days, results=2):
    """One SLA run a day, with its results."""
    runs = []
    for ago in days:
        with store.connect() as conn:
            run = conn.execute("INSERT INTO sla_runs (started_at, status) VALUES (?, 'OK')", (_stamp(ago),)).lastrowid
            for number in range(results):
                conn.execute("INSERT INTO sla_results (sla_run_id, policy_id, target_id, status, objective_percent, "
                             "actual_percent, details_json, collected_at) VALUES (?, ?, 't', 'PASSED', 99, 100, ?, ?)",
                             (run, f"P{number}", '{"why": "kept"}', _stamp(ago)))
            runs.append(run)
    return runs


# --------------------------------------------------------------------------- #
# Whole, and only what is old
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("table, history, move", [
    ("metric_results", "metric_results_archive", "archive_old_results"),
    ("target_health", "target_health_history", "archive_old_target_health")])
def test_an_old_row_of_a_collection_moves_whole_and_a_younger_one_stays(metrics, table, history, move) -> None:
    _collected(metrics, 200, 100, 10, 0)
    before = _rows(metrics, table)

    assert getattr(metrics, move)(after_seconds=AGE) == 2

    moved = _rows(metrics, history)
    assert all(row.pop("archived_at") for row in moved)
    assert moved == before[:2] and _rows(metrics, table) == before[2:]


def test_an_old_sla_result_moves_whole_and_its_run_stays(sla) -> None:
    runs = _graded(sla, 200, 100, 10, 0)
    before = _rows(sla, "sla_results")

    assert sla.archive_old_results(after_seconds=AGE) == 4

    moved = _rows(sla, "sla_results_history")
    assert all(row.pop("archived_at") for row in moved)
    assert moved == before[:4] and _rows(sla, "sla_results") == before[4:]
    assert [row["sla_run_id"] for row in _rows(sla, "sla_runs")] == runs


@pytest.mark.parametrize("store, table, history, columns", [
    ("metrics", "metric_results", "metric_results_archive", metric_store._ARCHIVE_COLUMNS),
    ("metrics", "target_health", "target_health_history", metric_store._TARGET_HEALTH_COLUMNS),
    ("sla", "sla_results", "sla_results_history", sla_store._SLA_RESULT_COLUMNS)])
def test_the_history_has_every_column_of_its_table(request, store, table, history, columns) -> None:
    """A column added later fails here, or it would go missing from old rows with nobody the wiser."""
    with request.getfixturevalue(store).connect() as conn:
        live, moved = ({row["name"] for row in conn.execute(f"PRAGMA table_info({name})")} for name in (table, history))
    assert {name.strip() for name in columns.split(",")} == live and moved == live | {"archived_at"}


def test_no_age_or_none_of_it_moves_nothing(metrics, sla) -> None:
    _collected(metrics, 400)
    _graded(sla, 400, 300)
    assert [move(after_seconds=0) for move in (metrics.archive_old_results, metrics.archive_old_target_health,
                                               sla.archive_old_results)] == [0, 0, 0]


@pytest.mark.parametrize("table", ["mcp_signing_keys", "web_users", "metric_runs", "sla_runs"])
def test_no_other_table_can_be_moved(metrics, table) -> None:
    """The move takes rows away by a table's name. A signing key is ended, never removed; a run is named by its results."""
    with metrics.connect() as conn, pytest.raises(ValueError, match="has no history table"):
        history_move.move_rows(conn, table=table, key="id", columns="id", ids=[1])


# --------------------------------------------------------------------------- #
# Who still needs an old row
# --------------------------------------------------------------------------- #
def test_the_newest_sla_run_keeps_its_results_whatever_their_age(sla) -> None:
    """The SLA app stood still for months: its first run is compared with that one, and says what broke."""
    _graded(sla, 400, 300)

    assert sla.archive_old_results(after_seconds=AGE) == 2

    assert sla.fetch_previous_state() == {state_key("P0", "t"): "PASSED", state_key("P1", "t"): "PASSED"}


def test_a_run_asked_for_by_its_number_answers_the_same_after_it_moved(sla) -> None:
    old, _new = _graded(sla, 200, 0)
    before = [dict(row) for row in sla.fetch_run_results(sla_run_id=old)]

    sla.archive_old_results(after_seconds=AGE)

    assert [dict(row) for row in sla.fetch_run_results(sla_run_id=old)] == before and len(before) == 2


# --------------------------------------------------------------------------- #
# A pass is bounded
# --------------------------------------------------------------------------- #
def test_a_collection_moves_one_batch_and_the_rest_waits_for_the_next(metrics) -> None:
    """A node that goes from 30 days to 7 has tens of millions to move: not in one transaction, before one collection."""
    _collected(metrics, *range(200, 193, -1), 0)
    assert [metrics.archive_old_results(after_seconds=AGE, batch_size=3) for _ in range(4)] == [3, 3, 1, 0]


def test_a_pass_that_breaks_off_leaves_every_row_where_it_was(sla) -> None:
    import sqlite3

    _graded(sla, 200, 0)
    before = _rows(sla, "sla_results")
    with sla.connect() as conn:
        conn.execute("CREATE TRIGGER gone BEFORE DELETE ON sla_results BEGIN SELECT RAISE(ABORT, 'the store went away'); END")
    with pytest.raises(sqlite3.Error, match="the store went away"):
        sla.archive_old_results(after_seconds=AGE)
    assert _rows(sla, "sla_results") == before and _rows(sla, "sla_results_history") == []


# --------------------------------------------------------------------------- #
# The daemon, and the node's own numbers
# --------------------------------------------------------------------------- #
@pytest.fixture
def swept(tmp_path):
    """The daemon's sweep over one store, with the ages given; what it logged."""
    from dbabrain.lib.config import SqliteStoreConfig, StoreConfig

    fresh = {"last_swept_at": float("-inf"), "said_not_configured": 0.0}
    said: list[str] = []
    logger = logging.getLogger("test.results_sweep")
    logger.setLevel(logging.DEBUG)
    handler = logging.Handler()
    handler.emit = lambda record: said.append(record.getMessage())
    logger.addHandler(handler)

    def run(now=1.0, **ages):
        store = StoreConfig(sqlite=SqliteStoreConfig(path=tmp_path / "store.sqlite"),
                            **{f"{table}_archive_after_seconds": seconds for table, seconds in ages.items()})
        return daemon.sweep_results_history(config=SimpleNamespace(store=store), logger=logger, now=now)

    for state in daemon._RESULTS_SWEEP_STATE.values():
        state.update(fresh)
    yield run, said
    for state in daemon._RESULTS_SWEEP_STATE.values():
        state.update(fresh)
    logger.removeHandler(handler)


def test_each_table_is_swept_by_its_own_age(metrics, sla, swept, monkeypatch) -> None:
    run, said = swept
    monkeypatch.setattr("dbabrain.db.backend.StoreTarget.from_config",
                        classmethod(lambda cls, config, **_: cls.for_sqlite(config.store.sqlite.path)))
    _collected(metrics, 200, 0)
    _graded(sla, 200, 0)

    assert run(metric_results=30 * DAY, sla_results=AGE, target_health=300 * DAY) == {"sla_results": 2, "target_health": 0}
    assert len(_rows(metrics, "metric_results")) == 2, "a sample is the collection's to move"
    assert run(now=2.0, metric_results=30 * DAY, sla_results=AGE, target_health=AGE) == {"sla_results": 0, "target_health": 0}
    assert run(now=1000.0, metric_results=30 * DAY, sla_results=AGE, target_health=AGE)["target_health"] == 1
    assert not [line for line in said if "not_configured" in line]


def test_a_node_that_states_no_age_moves_nothing_and_hears_each_field_once(metrics, sla, swept) -> None:
    run, said = swept
    _collected(metrics, 400, 0)
    _graded(sla, 400, 0)

    for now in (1.0, 9000.0):
        assert set(run(now=now).values()) == {0}

    for table in ("metric_results", "sla_results", "target_health"):
        assert len([line for line in said if f"{table}_archive_after_seconds" in line and "not_configured" in line]) == 1, said
    assert (len(_rows(sla, "sla_results")), len(_rows(metrics, "target_health"))) == (4, 2)
