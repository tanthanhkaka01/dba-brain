"""A RAC chain reaches what every redo thread reaches, and a run's pieces are one backup, on every page (2.6.0.4).

The operator, 2026-12-19: *where the RMAN backup's break chain is judged does not agree; these places should not be
several functions, but one*. On one catalog the restore planner refused *now*, the restore page painted the day green
to 08:10Z, and the backup page said no log of the level 0 could be placed:

* the calendar took the thread that reached furthest, the planner the one that reached least - with a log missing in
  one thread the page would still be green. A restore replays every thread's redo, so a moment is reached only when
  every thread passes it: each reader now takes a chain's reach from ``chain_coordinates.thread_ends`` and
  ``least_reach``;
* the backup page took one piece of the level 0 - the one with no SCN, a read-only datafile's (2.2, 1.610) - for the
  whole backup, where the planner takes the run's pieces together: each now reads ``chain_coordinates.backup_of``.

The catalog below is made up: a level 0 of two pieces (its seed's carries no SCN and ended last), thread 1's logs to
20:00, thread 2's to 06:00 - open and late.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from dbabrain.lib import chain_coordinates
from dbabrain.reports import backup_catalog_sections as S
from dbabrain.reports import restore_calendar

NOW = datetime(2026, 12, 3, 3, 0, tzinfo=timezone.utc)


def _row(file_id, kind, at, run, **chain):
    return {**dict.fromkeys(chain_coordinates.COLUMNS), "file_id": file_id, "backup_run_id": run, "server_id": "RAC", "database_name": "", "engine": "oracle",
            "file_type": kind, "file_name": f"{kind}_{file_id}", "ended_at": at, "verdict": "ok", "state": "present",
            "on_disk": 1, "source_deleted_at": None, "pruned_by": None, "offload_state": "verified",
            "offload_server_id": "REPO", "offload_verified_at": at,
            **{f"chain_{key}": str(value) for key, value in chain.items()}}


def _log(file_id, at, run, first, last, thread, sequence):
    return _row(file_id, "ARCHIVELOG", at, run, first=first, last=last, base=thread, timeline=1,
                sequence_first=sequence, sequence_last=sequence)


def _catalog(*, missing: int | None = None):
    rows = [_row(1, "RMAN_L0", "2026-12-01T01:00:00Z", 1, checkpoint=1000, timeline=1),
            _row(2, "RMAN_L0", "2026-12-01T01:05:00Z", 1),            # the seed's piece: no SCN, and the last one
            _log(3, "2026-12-01T02:00:00Z", 10, 900, 1500, 1, 1),
            _log(4, "2026-12-01T08:00:00Z", 11, 1600, 2000, 1, 2),
            _log(5, "2026-12-01T20:00:00Z", 12, 2400, 3000, 1, 3),
            _log(6, "2026-12-01T03:00:00Z", 10, 950, 1400, 2, 1),
            _log(7, "2026-12-01T06:00:00Z", 11, 1450, 2100, 2, 2)]
    return [row for row in rows if row["file_id"] != missing]


def _day(rows):
    return restore_calendar.unit_days(rows, engine="oracle", cumulative=False, now=NOW, offset_minutes=0,
                                      since=date(2026, 1, 1))[date(2026, 12, 1)]


def test_the_calendar_reaches_where_the_thread_that_reaches_least_ends():
    day = _day(_catalog())

    assert "point in time: 01:05-06:00" in day["tip"], day["tip"]
    assert "level 0 01:05 + 5 archivelog backup(s) to 01 Dec 06:00" in day["tip"], day["tip"]
    assert day["level"] == 2, "not covered: thread 2's redo stops at 06:00"


def test_a_sequence_missing_in_one_thread_is_red_on_the_calendar_from_there():
    day = _day(_catalog(missing=4))

    assert "point in time: 01:05-02:00" in day["tip"], "thread 1 stops at its sequence 1, though thread 2 goes on"
    assert "archivelog chain broken after 01 Dec 02:00 - no archivelog of redo thread 1 carries sequence 2" in day["tip"]


def test_the_rpo_point_is_where_every_thread_has_reached():
    point = restore_calendar.recovery_point(_catalog(), engine="oracle", cumulative=False)

    assert point["at"] == datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc), point


def test_the_level_0_is_its_runs_pieces_on_the_calendar_not_its_last_piece():
    day = _day(_catalog())

    assert "carries no SCN" not in day["tip"], "read from the seed's piece, it rolled nothing forward"


def test_the_backup_page_reads_the_level_0_as_its_runs_pieces():
    rows = _catalog()

    chain = S.build_chains([rows[4]], rows)[5]

    assert chain["complete"] and chain["broken"] == "", chain
    assert chain["logs"]["count"] == 5, "both threads' logs, from the run's checkpoint: a restore replays each"


def test_every_piece_of_the_level_0_must_be_had_for_the_chain():
    rows = _catalog()
    rows[1].update({"offload_state": None, "on_disk": 0, "state": "pruned"})   # the seed's piece, gone

    chain = S.build_chains([rows[4]], rows)[5]

    assert not chain["complete"] and chain["missing"] == ["RMAN_L0_2"]


def test_the_backup_page_names_the_sequence_missing_in_its_thread():
    rows = _catalog(missing=4)

    chain = S.build_chains([rows[3]], rows)[5]

    assert not chain["complete"]
    assert "a log is missing after ARCHIVELOG_3: none of redo thread 1 carries sequence 2" in chain["broken"], chain
