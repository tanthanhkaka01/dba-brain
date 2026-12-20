"""A restore records every moment in UTC, and *latest* as a flag of its own (2.0.0, 1.504).

The operator, 2026-12-03 (translated): *change them all to +0 for consistency ... when it is latest, put
the now() of that moment in, with a column that says plainly it is latest (true/false)*. Read that day,
the store held three columns in other clocks: ``restore_runs.point_in_time`` was the word ``LATEST`` on
13,030 runs and a moment with whatever offset it was asked in on the rest, and a restore's chain held
each backup's end and its STOPAT in the SOURCE server's clock, with no offset at all - a column nobody
could compare with another, or move to ``timestamptz``.

So a run stores the moment it was asked to reach in UTC, or - asked for the newest - the moment it was
asked, with ``latest``; a chain file's end is the catalogued backup's own (UTC), or the header's by the
source's offset; a moment that states no offset is refused by the store rather than kept in an unknown
clock; and a store written before is moved once, by the same rules.
"""

from __future__ import annotations

import pytest

from dbabrain.backup_restore import restore_by_id
from dbabrain.db.backup_catalog import BackupCatalogError, BackupCatalogStore, restore_moments_to_utc
from dbabrain.lib.restore.moment import source_moment_to_utc, stored_moment


@pytest.fixture
def catalog(tmp_path):
    store = BackupCatalogStore(tmp_path / "catalog.sqlite")
    store.initialize()
    return store


def _start(catalog, **values):
    return catalog.start_restore_run(action="restore", restore_id="R", source_server_id="SRC",
                                     target_server_id="TGT", copy_max_retry=3, **values)


def _run_row(catalog, run_id):
    with catalog.connect() as conn:
        return dict(conn.execute("SELECT point_in_time, latest, started_at FROM restore_runs WHERE restore_run_id = ?",
                                 (run_id,)).fetchone())


# --------------------------------------------------------------------------- #
# The run's moment
# --------------------------------------------------------------------------- #
def test_a_latest_restore_records_the_moment_it_was_asked_and_says_latest(catalog):
    for second, asked in enumerate(({}, {"point_in_time": "LATEST"}, {"point_in_time": ""}), start=20):
        run = _run_row(catalog, _start(catalog, started_at=f"2026-12-03T03:42:{second}Z", **asked))
        assert run["point_in_time"] == f"2026-12-03T03:42:{second}Z" and run["latest"] == 1


def test_a_moment_asked_with_its_offset_is_stored_in_utc_and_is_not_latest(catalog):
    run = _run_row(catalog, _start(catalog, started_at="2026-12-03T03:42:22Z", point_in_time="2026-11-13 13:10:00 +07:00"))

    assert run["point_in_time"] == "2026-11-13T06:10:00Z" and run["latest"] == 0


def test_a_moment_that_states_no_offset_is_refused_not_taken_for_utc(catalog):
    with pytest.raises(BackupCatalogError, match="offset"):
        _start(catalog, started_at="2026-12-03T03:42:22Z", point_in_time="2026-11-13 13:10:00")


def test_set_latest_keeps_the_moment_the_run_was_asked_and_a_moment_clears_latest(catalog):
    run_id = _start(catalog, started_at="2026-12-03T03:42:22Z", point_in_time="2026-11-13T06:10:00Z")
    catalog.set_restore_run(run_id, point_in_time="LATEST")
    assert _run_row(catalog, run_id) == {"point_in_time": "2026-11-13T06:10:00Z", "latest": 1,
                                         "started_at": "2026-12-03T03:42:22Z"}
    catalog.set_restore_run(run_id, point_in_time="2026-11-13T07:00:00+07:00")
    assert _run_row(catalog, run_id)["point_in_time"] == "2026-11-13T00:00:00Z"
    assert _run_row(catalog, run_id)["latest"] == 0


def test_a_moment_in_the_sources_clock_waits_for_the_chain_that_shows_the_clock():
    # Null, not the word LATEST (2.2, 1.617): the store records the newest as latest, at the moment it was asked.
    assert restore_by_id.storable_moment("") == {"point_in_time": None}
    assert restore_by_id.storable_moment("2026-11-13 13:10:00 +07:00") == {"point_in_time": "2026-11-13 13:10:00 +07:00"}
    assert restore_by_id.storable_moment("2026-11-13 13:10:00") == {}, "SQL Server's STOPAT clock: recorded later"


# --------------------------------------------------------------------------- #
# The chain's moments
# --------------------------------------------------------------------------- #
def test_a_chain_file_takes_its_catalogued_backups_end_and_the_rest_the_sources_offset():
    rows = [{"file_name": "APP_FULL.bak", "file_path": "/s/APP_FULL.bak", "backup_ended_at": "2026-11-12 11:35:49"},
            {"file_name": "APP_LOG.trn", "file_path": "/s/APP_LOG.trn", "backup_ended_at": "2026-11-12 12:00:03",
             "stopat": "2026-11-12 11:50:00"}]
    facts = [{"file_id": 1, "backup_ended_at": "2026-11-12T04:35:47Z"}, None]

    offset = restore_by_id._chain_in_utc(rows, facts, clock=None)

    assert offset == 420, "header end against the catalog's end of the same backup, to the quarter hour"
    assert rows[0]["backup_ended_at"] == "2026-11-12T04:35:47Z", "the catalog's own end"
    assert rows[1]["backup_ended_at"] == "2026-11-12T05:00:03Z" and rows[1]["stopat"] == "2026-11-12T04:50:00Z"


def test_a_chain_whose_clock_is_not_known_records_no_moment_rather_than_a_guess():
    rows = [{"file_name": "x.trn", "file_path": "/s/x.trn", "backup_ended_at": "2026-11-12 12:00:03",
             "stopat": "2026-11-12 11:50:00"}]

    assert restore_by_id._chain_in_utc(rows, [None], clock=None) is None
    assert rows[0]["backup_ended_at"] is None and rows[0]["stopat"] is None
    rows = [{"file_name": "x", "file_path": "/s/x", "backup_ended_at": None, "stopat": "2026-11-12 04:50:00 +00:00"}]
    restore_by_id._chain_in_utc(rows, [None], clock=None)
    assert rows[0]["stopat"] == "2026-11-12T04:50:00Z", "a STOPAT stating its offset (PostgreSQL) needs no clock"


def test_the_store_refuses_a_chain_moment_without_an_offset(catalog):
    run_id = _start(catalog, started_at="2026-12-03T03:42:22Z")
    row = dict(source_server_id="SRC", target_server_id="TGT", step="restore-full", file_name="a.bak",
               file_path="/s/a.bak", backup_ended_at="2026-11-12 11:35:49")

    with pytest.raises(BackupCatalogError, match="backup_ended_at"):
        catalog.plan_chain(run_id, [row])


# --------------------------------------------------------------------------- #
# A store written before 2.0.0
# --------------------------------------------------------------------------- #
def test_a_store_written_before_is_moved_once_by_the_same_rules(catalog):
    with catalog.connect() as conn:
        # A file the catalog could not hash is the one its CHECKs let stand without a checksum or a size.
        conn.execute("INSERT INTO backup_files (backup_id, server_id, engine, file_name, file_type, file_path, "
                     "backup_ended_at, verdict) VALUES ('B', 'SRC', 'sqlserver', 'APP_FULL.bak', 'FULL', "
                     "'/s/APP_FULL.bak', '2026-11-12T04:35:47Z', 'hash_failed')")
        file_id = conn.execute("SELECT file_id FROM backup_files").fetchone()[0]
        for pit, started in (("LATEST", "2026-11-13T04:00:00.514536Z"), ("2026-11-13 13:10:00 +07:00", "2026-11-13T05:00:00Z"),
                             ("2026-11-17T07:30:00+07:00", "2026-11-17T02:00:00Z")):
            conn.execute("INSERT INTO restore_runs (action, source_server_id, target_server_id, point_in_time, "
                         "started_at, copy_max_retry) VALUES ('restore', 'SRC', 'TGT', ?, ?, 3)", (pit, started))
        conn.execute("INSERT INTO restore_chain_files (restore_run_id, position, source_server_id, target_server_id, "
                     "step, file_id, file_name, file_path, backup_ended_at) VALUES (2, 1, 'SRC', 'TGT', 'restore-full', "
                     "?, 'APP_FULL.bak', '/s/APP_FULL.bak', '2026-11-12 11:35:49')", (file_id,))
        conn.execute("INSERT INTO restore_chain_files (restore_run_id, position, source_server_id, target_server_id, "
                     "step, file_name, file_path, backup_ended_at, stopat) VALUES (2, 2, 'SRC', 'TGT', 'restore-log', "
                     "'APP_LOG.trn', '/s/APP_LOG.trn', '2026-11-12 12:00:03', '2026-11-12 11:50:00')")
        conn.execute("INSERT INTO restore_chain_files (restore_run_id, position, source_server_id, target_server_id, "
                     "step, file_name, file_path, backup_ended_at) VALUES (3, 1, 'SRC', 'TGT', 'restore-log', "
                     "'LONE.trn', '/s/LONE.trn', '2026-11-12 12:00:03')")

        counts = restore_moments_to_utc(conn)
        again = restore_moments_to_utc(conn)
        runs = [dict(r) for r in conn.execute("SELECT point_in_time, latest FROM restore_runs ORDER BY restore_run_id")]
        chain = [dict(r) for r in conn.execute(
            "SELECT backup_ended_at, stopat FROM restore_chain_files ORDER BY restore_run_id, position")]

    assert runs == [{"point_in_time": "2026-11-13T04:00:00Z", "latest": 1},
                    {"point_in_time": "2026-11-13T06:10:00Z", "latest": 0},
                    {"point_in_time": "2026-11-17T00:30:00Z", "latest": 0}]
    assert chain == [{"backup_ended_at": "2026-11-12T04:35:47Z", "stopat": None},
                     {"backup_ended_at": "2026-11-12T05:00:03Z", "stopat": "2026-11-12T04:50:00Z"},
                     {"backup_ended_at": None, "stopat": None}], "a run with no tied file has no clock: NULL, said"
    assert counts == {"runs_latest": 1, "runs_moved": 2, "runs_unread": 0, "chain_moved": 3, "chain_unknown": 1}
    assert again == {"runs_latest": 0, "runs_moved": 0, "runs_unread": 0, "chain_moved": 0, "chain_unknown": 0}


def test_the_moment_helpers_keep_one_form():
    assert stored_moment("2026-12-03T03:42:22.514536Z") == "2026-12-03T03:42:22Z"
    assert source_moment_to_utc("2026-11-11 11:17:06", None) is None
    assert source_moment_to_utc("2026-11-11 11:17:06", -180) == "2026-11-11T14:17:06Z"


@pytest.mark.parametrize("asked, answer", [
    ("", {"point_in_time": None, "latest": True}),
    (None, {"point_in_time": None, "latest": True}),
    ("2026-11-13 13:10:00 +07:00", {"point_in_time": "2026-11-13 13:10:00 +07:00", "latest": False}),
])
def test_a_dry_run_says_the_moment_or_null_and_whether_it_is_the_newest(asked, answer):
    # 2.2, 1.617: a dry run answered "point_in_time": "LATEST" - a word in the moment's place.
    assert restore_by_id.asked_moment(asked) == answer
