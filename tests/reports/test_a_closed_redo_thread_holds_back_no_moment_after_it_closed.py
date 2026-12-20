"""A redo thread that is closed holds back no moment after it closed; one that is open and late does (2.6.0.4).

The operator, 2026-12-19: with one RAC node off, its thread is ``CLOSED`` and writes no more redo. The planner wants
every thread to pass the moment asked, so every later moment was refused - for as long as that node stayed off -
though recovery needs nothing more of it. The state is read, never guessed from silence: right after each Oracle
backup run the source's ``V$THREAD`` is asked and kept on the run (``backup_runs.redo_threads_json``). A thread a run
read ``CLOSED``, whose logs the chain walked to its last sequence, passes every moment up to when that was read
(``lib.chain_coordinates.closed_until``); a thread read ``OPEN``, or not read at all, holds the chain back where its
logs stop. The planner, the restore page's calendar and its RPO read it alike.

The catalog is the RAC one of the page test: thread 1's logs to 20:00, thread 2's to 06:00 (sequence 2).
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone

import pytest

from tests.reports.test_a_rac_chain_reaches_what_every_thread_reaches_on_every_page import NOW, _catalog

from dbabrain.backup_restore import chain_coordinates as reader
from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.lib import chain_coordinates as coords
from dbabrain.lib.restore import position_chain as pc
from dbabrain.reports import restore_calendar

UTC = timezone.utc


def _state(thread, status, last_sequence):
    return {"thread": thread, "status": status, "enabled": "PUBLIC", "last_sequence": last_sequence,
            "last_change": None}


def _read_at(hour, *states):
    return (datetime(2026, 12, 1, hour, 0, tzinfo=UTC), list(states))


def _day(redo):
    return restore_calendar.unit_days(_catalog(), engine="oracle", cumulative=False, now=NOW, offset_minutes=0,
                                      since=date(2026, 1, 1), redo=redo)[date(2026, 12, 1)]


# --------------------------------------------------------------------------- #
# The rule
# --------------------------------------------------------------------------- #
def test_the_source_states_each_thread_and_its_last_redo():
    assert "v$thread" in coords.THREAD_STATES_SQL and "last_redo_sequence#" in coords.THREAD_STATES_SQL
    assert coords.thread_states([["1", "OPEN", "PUBLIC", "252", "16617634"], ["2", "closed", "public", "213", None],
                                 [None, "OPEN", "PUBLIC", "1", "1"]]) == [
        {"thread": 1, "status": "OPEN", "enabled": "PUBLIC", "last_sequence": 252, "last_change": "16617634"},
        {"thread": 2, "status": "CLOSED", "enabled": "PUBLIC", "last_sequence": 213, "last_change": None}]


def test_a_closed_thread_walked_to_its_last_sequence_passes_every_moment_up_to_when_it_was_read():
    day = _day([_read_at(18, _state(1, "OPEN", 3), _state(2, "CLOSED", 2))])

    assert "point in time: 01:05-18:00" in day["tip"], day["tip"]


def test_an_open_thread_that_is_late_holds_the_chain_back_where_its_logs_stop():
    day = _day([_read_at(18, _state(1, "OPEN", 3), _state(2, "OPEN", 3))])

    assert "point in time: 01:05-06:00" in day["tip"], day["tip"]


def test_a_thread_no_run_read_is_never_taken_for_closed():
    assert "point in time: 01:05-06:00" in _day([])["tip"]


def test_a_closed_thread_whose_last_sequence_the_catalog_does_not_reach_holds_the_chain_back():
    # Closed at its sequence 3, which no catalogued log holds: recovery still needs it.
    day = _day([_read_at(18, _state(2, "CLOSED", 3))])

    assert "point in time: 01:05-06:00" in day["tip"], day["tip"]


def test_the_rpo_point_moves_with_a_closed_thread():
    point = restore_calendar.recovery_point(_catalog(), engine="oracle", cumulative=False,
                                            redo=[_read_at(18, _state(2, "CLOSED", 2))])

    assert point["at"] == datetime(2026, 12, 1, 8, 0, tzinfo=UTC), "thread 1's last log before 18:00"


# --------------------------------------------------------------------------- #
# The planner
# --------------------------------------------------------------------------- #
def _planner_catalog(recorded):
    rows = [{**row, "backup_started_at": "", "backup_ended_at": row["ended_at"]} for row in _catalog()]
    rows.append({**rows[0], "file_name": "c-1.ctl", "file_type": "CONTROLFILE"})
    runs = [{"backup_run_id": run, "backup_id": "ORA_DB" if run == 1 else "ORA_ARCH", "started_at": started,
             "ended_at": started, "status": "DONE", "redo_threads_json": None}
            for run, started in ((1, "2026-12-01T00:55:00"), (10, "2026-12-01T01:30:00"),
                                 (11, "2026-12-01T09:00:00"), (12, "2026-12-01T21:00:00"),
                                 (13, "2026-12-01T22:00:00"))]
    runs[-1]["redo_threads_json"] = json.dumps({"threads": recorded, "error": None,
                                               "recorded_at": "2026-12-01T22:00:00Z"})
    return rows, runs


def test_the_planner_reaches_a_moment_after_a_closed_thread_stopped():
    # Thread 2's last log was certainly backed up by 01:30; thread 1's to 09:00 (the sweep before the one that took
    # its sequence 3). Read CLOSED at 22:00, thread 2 holds back nothing before then: 08:30 is reached.
    rows, runs = _planner_catalog([_state(1, "OPEN", 3), _state(2, "CLOSED", 2)])

    chosen = pc.choose_oracle(rows, runs, moment=datetime(2026, 12, 1, 8, 30), where=pc.REPOSITORY)

    assert chosen.reached


def test_the_planner_refuses_that_moment_while_the_thread_is_open():
    rows, runs = _planner_catalog([_state(1, "OPEN", 3), _state(2, "OPEN", 3)])

    with pytest.raises(pc.ChainRefused, match="outside what the valid backups restore to"):
        pc.choose_oracle(rows, runs, moment=datetime(2026, 12, 1, 8, 30), where=pc.REPOSITORY)


# --------------------------------------------------------------------------- #
# Where the state comes from
# --------------------------------------------------------------------------- #
@pytest.fixture
def catalog(tmp_path):
    store = BackupCatalogStore(tmp_path / "catalog.sqlite")
    store.initialize()
    store.record_backup(run={"backup_id": "ORA_ARCH", "server_id": "RAC", "engine": "oracle", "level": "log",
                             "started_at": "2026-12-19T08:00:00Z", "ended_at": "2026-12-19T08:05:00Z",
                             "status": "DONE"}, files=[])
    return store


def _run_id(catalog):
    with catalog.connect() as conn:
        return int(conn.execute("SELECT MAX(backup_run_id) AS n FROM backup_runs").fetchone()["n"])


def test_the_threads_are_read_right_after_an_oracle_run_and_kept_on_it(catalog):
    asked = []

    def run(command, request, **_kw):
        asked.append((command, request["sql_text"]))
        return {"rows": [["1", "OPEN", "PUBLIC", "252", "100"], ["2", "CLOSED", "PUBLIC", "213", "90"]]}

    recorded = reader.redo_threads_after_run(catalog, backup_run_id=_run_id(catalog), engine="oracle",
                                             server_id="RAC", run=run, connection={"db_type": "oracle"})

    assert asked == [("run-sql", coords.THREAD_STATES_SQL)]
    assert recorded["error"] is None and [t["status"] for t in recorded["threads"]] == ["OPEN", "CLOSED"]
    ((at, threads),) = catalog.redo_thread_records(server_id="RAC")
    assert at == recorded["recorded_at"] and threads[1]["last_sequence"] == 213
    _files, runs = catalog.position_rows(server_id="RAC", engine="oracle")
    assert json.loads(runs[0]["redo_threads_json"])["threads"] == threads, "the planner reads them with its runs"


def test_a_source_that_cannot_be_asked_leaves_its_reason_and_no_thread(catalog):
    def run(*_a, **_k):
        raise TimeoutError("ORA-12170")

    recorded = reader.redo_threads_after_run(catalog, backup_run_id=_run_id(catalog), engine="oracle",
                                             server_id="RAC", run=run, connection={"db_type": "oracle"})

    assert recorded["threads"] == [] and "ORA-12170" in recorded["error"]
    assert catalog.redo_thread_records(server_id="RAC") == [], "no thread stated: every thread read as open"


def test_another_engine_is_not_asked_its_threads(catalog):
    assert reader.redo_threads_after_run(catalog, backup_run_id=_run_id(catalog), engine="sqlserver",
                                         server_id="SQL", run=lambda *_a, **_k: pytest.fail("asked")) is None
