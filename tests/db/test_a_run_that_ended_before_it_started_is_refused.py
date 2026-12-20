"""A run row whose end is before its start is refused by name before it reaches the store (2.5.0, 2.2.0.13).

``backup_runs`` 25517 (``ACME_MSSQL_192_0_2_53_LOG``) was stored starting at 2026-12-16T12:00:39Z and ending at
11:59:56Z, and ``backup_runs`` 1378 the same way on 2026-11-02: the worker's clock is set back about a minute every
day at ~12:00Z, and both moments were read off it. Every run table that holds both moments - ``backup_runs``,
``restore_runs`` (a restore, a copy-only, an offload) - now ends a run dbabrain runs on the clock it started on, and
refuses an end before the start from any writer: a run in order is stored; an end before its start is caught.
"""

from __future__ import annotations

import sqlite3

import pytest

from dbabrain.db import backup_catalog
from dbabrain.db.backup_catalog import BackupCatalogError, BackupCatalogStore
from dbabrain.lib import run_clock
from dbabrain.lib.run_clock import RunClock

STARTED, BEFORE, AFTER = "2026-12-16T12:00:39Z", "2026-12-16T11:59:56Z", "2026-12-16T12:01:02Z"
RUN = {"backup_id": "ACME_MSSQL_192_0_2_53_LOG", "server_id": "ACME-192-0-2-53", "engine": "sqlserver",
       "level": "log", "status": "DONE"}


@pytest.fixture
def catalog(tmp_path):
    store = BackupCatalogStore(tmp_path / "catalog.sqlite")
    store.initialize()
    return store


def _count(tmp_path, table):
    with sqlite3.connect(tmp_path / "catalog.sqlite") as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def _restore(catalog, **values):
    return catalog.start_restore_run(action="restore", restore_id="R", source_server_id="S", target_server_id="T",
                                     copy_max_retry=1, **values)


def test_a_backup_run_in_order_is_stored(catalog):
    run_id = catalog.record_backup(run={**RUN, "started_at": STARTED, "ended_at": AFTER}, files=[])

    assert (catalog.backup_run(run_id)["started_at"], catalog.backup_run(run_id)["ended_at"]) == (STARTED, AFTER)


def test_a_backup_run_that_ended_before_it_started_is_caught_and_nothing_is_written(catalog, tmp_path):
    with pytest.raises(BackupCatalogError, match="ended_at 2026-12-16T11:59:56Z is before its started_at"):
        catalog.record_backup(run={**RUN, "started_at": STARTED, "ended_at": BEFORE}, files=[])

    assert _count(tmp_path, "backup_runs") == 0


def test_a_backup_run_the_catalog_started_ends_on_its_clock_and_never_before_its_start(catalog, monkeypatch):
    run_id = catalog.start_backup_run(clock=RunClock(STARTED, 500.0), **{k: v for k, v in RUN.items() if k != "status"})
    # The wall clock was set back meanwhile; the monotonic clock went on 23 s.
    monkeypatch.setattr(run_clock.time, "monotonic", lambda: 523.0)

    catalog.finish_backup_run(run_id, status="DONE")

    assert catalog.backup_run(run_id)["ended_at"] == AFTER


def test_a_backup_runs_end_given_before_its_start_is_refused(catalog):
    run_id = catalog.start_backup_run(started_at=STARTED, **{k: v for k, v in RUN.items() if k != "status"})

    with pytest.raises(BackupCatalogError, match="before its started_at"):
        catalog.finish_backup_run(run_id, status="DONE", ended_at=BEFORE)

    assert catalog.backup_run(run_id)["ended_at"] is None


def test_a_run_this_process_did_not_start_is_not_ended_on_a_clock_it_does_not_hold(catalog):
    run_id = catalog.start_backup_run(started_at=STARTED, **{k: v for k, v in RUN.items() if k != "status"})

    with pytest.raises(BackupCatalogError, match="this process did not start it"):
        catalog.finish_backup_run(run_id, status="DONE")


def test_a_restore_run_ends_on_the_clock_it_started_on(catalog, monkeypatch):
    run_id = _restore(catalog, clock=RunClock(STARTED, 100.0))
    monkeypatch.setattr(run_clock.time, "monotonic", lambda: 123.0)

    catalog.set_restore_run(run_id, phase="done", end=True)

    assert catalog.drill_runs(since="2026-01-01T00:00:00Z")[0]["ended_at"] == AFTER


def test_an_offload_run_keeps_its_microseconds_and_ends_after_them(catalog, tmp_path):
    run_id = catalog.start_restore_run(clock=RunClock.start(microseconds=True), action="offload", restore_id="E",
                                       source_server_id="S", target_server_id="REPO", copy_max_retry=1)

    catalog.set_restore_run(run_id, phase="copied", end=True)

    with sqlite3.connect(tmp_path / "catalog.sqlite") as conn:
        started, ended = conn.execute("SELECT started_at, ended_at FROM restore_runs WHERE restore_run_id = ?",
                                      (run_id,)).fetchone()
    assert "." in started and "." in ended and ended >= started


@pytest.mark.parametrize("how", ["ended_at given", "the sweep's now"])
def test_a_restore_runs_end_before_its_start_is_refused(catalog, monkeypatch, how):
    run_id = _restore(catalog, started_at=STARTED)

    with pytest.raises(BackupCatalogError, match="before its started_at"):
        if how == "ended_at given":
            catalog.set_restore_run(run_id, phase="done", ended_at=BEFORE)
        else:
            # The node's clock set back since the run began: the next sweep closes it.
            monkeypatch.setattr(backup_catalog, "utc_now_text", lambda: BEFORE)
            catalog.close_ended_restore_run(run_id, error_text="closed by the sweep")

    assert [r["restore_run_id"] for r in catalog.open_restore_runs()] == [run_id], "still open, nothing written"


def test_a_run_is_started_once_and_ended_once(catalog):
    with pytest.raises(BackupCatalogError, match="starts once"):
        _restore(catalog, clock=RunClock.start(), started_at=STARTED)
    run_id = _restore(catalog)
    with pytest.raises(BackupCatalogError, match="ends once"):
        catalog.set_restore_run(run_id, end=True, ended_at=AFTER)
