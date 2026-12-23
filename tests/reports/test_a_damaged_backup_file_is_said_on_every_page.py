"""A backup file its server can no longer read is said on the backup page, its chains and the restore calendar (2.4.0.2).

The operator, 2026-12-18 (translated): *this DB, this OS, disk E or something has a serious error but the report is not
showing it?* A server's data disk is a USB disk that went bad; a LOG backup on it failed its hash with a CRC error and
the catalog marked it ``damaged`` (2.3). The backup's Telegram message said the chain was broken - and the backup page
showed the same file *still there*, because "on its server" was read from ``on_disk`` alone, and the chain cards and the
restore calendar, asking the same question, counted it restorable.

``damaged`` is decided in one place (``backup_catalog_sections._on_server``) and every page reads it from there: the file
reads DAMAGED with when and the host's words, a chain needing it is broken at it, and a calendar day that needs it is not
a restore point - unless a verified repository copy still carries it. The catalog is one for SQL Server, PostgreSQL and
Oracle, so each engine's log kind is held here.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from dbabrain.lib import chain_coordinates, integrity
from dbabrain.reports import backup_catalog_sections as S
from dbabrain.reports import restore_calendar

WHY = 'Exception calling "ComputeHash" with "1" argument(s): "Data error (cyclic redundancy check). "'
AT = "2026-12-18T01:50:46Z"

#: Each engine's full and log file kinds, as the catalog writes them.
ENGINES = [("sqlserver", "FULL", "LOG"), ("postgresql", "FULL_BASE", "WAL"), ("oracle", "RMAN_L0", "ARCHIVELOG")]


#: Each file's place in its log by file id - a chain is read by these numbers only (2.5.0.1): the full 1, the logs 2
#: and 3 after it, each beginning where the one before ends, and the next full 4.
CHAIN = {1: {"first": 100, "last": 200, "checkpoint": 150}, 2: {"first": 90, "last": 300},
         3: {"first": 300, "last": 400}, 4: {"first": 500, "last": 600, "checkpoint": 550}}


def _row(file_id: int, kind: str, at: str, *, engine: str = "sqlserver", repo: bool = False, damaged: bool = False,
         verdict: str = "ok") -> dict:
    """A catalog row as ``chain_rows`` answers it: on its server, verified on the repository only when ``repo``,
    with its coordinates (:data:`CHAIN`). A PostgreSQL WAL file is named as a segment - nothing else has a place in
    the log."""
    name = f"0000000100000000000000{file_id:02X}" if kind == "WAL" else f"SALES_{kind}_{file_id}"
    return {**dict.fromkeys(chain_coordinates.COLUMNS), "file_id": file_id, "server_id": "S1", "database_name": "SALES", "engine": engine, "file_type": kind,
            "file_name": name, "ended_at": at, "verdict": verdict,
            "state": integrity.DAMAGED_STATE if damaged else "present", "on_disk": 1,
            "damaged_at": AT if damaged else None, "damaged_why": WHY if damaged else None,
            "source_deleted_at": None, "pruned_by": None,
            "offload_state": "verified" if repo else None, "offload_server_id": "REPO" if repo else None,
            **{f"chain_{key}": str(value) for key, value in CHAIN.get(file_id, {}).items()}}


def test_a_damaged_file_reads_damaged_with_when_and_the_hosts_words_not_still_there():
    on_server = S._on_server(_row(1, "LOG", "2026-12-17T12:41:38Z", damaged=True))

    assert on_server == {"state": "damaged", "at": AT, "why": WHY}
    assert S._on_server(_row(2, "LOG", "2026-12-17T12:56:00Z"))["state"] == "present"


@pytest.mark.parametrize(("engine", "full", "log"), ENGINES)
def test_a_chain_needing_a_damaged_log_is_broken_at_it_and_names_the_window_on_every_engine(engine, full, log):
    """The window in the backup message's own words (``lib.integrity.chain_gap_said``): from the last moment reached
    without it - here the full's, taken inside its range - to the next full (2.5.0.4)."""
    rows = [_row(1, full, "2026-12-17T01:00:00Z", engine=engine, repo=True),
            _row(2, log, "2026-12-17T12:41:38Z", engine=engine, damaged=True),
            _row(3, log, "2026-12-17T12:56:00Z", engine=engine, repo=True),
            _row(4, full, "2026-12-17T20:28:54Z", engine=engine, repo=True)]
    from conftest import sequenced

    sequenced(rows)

    chain = S.build_chains([rows[2]], rows)[3]

    bad = rows[1]["file_name"]
    assert not chain["complete"] and chain["broken"] == ""
    assert chain["missing"] == [bad]
    assert chain["damaged"] == [{
        "name": bad, "at": AT, "why": WHY,
        "gap": (f"the {log} chain of SALES is BROKEN at {bad}: no point in time from 2026-12-17T01:00:00Z to "
                f"2026-12-17T20:28:54Z can be restored - SALES_{full}_4, the next full or differential, starts it again")}]


def test_with_no_full_since_the_chain_says_it_stays_broken_until_one_is_taken():
    rows = [_row(1, "FULL", "2026-12-17T01:00:00Z", repo=True),
            _row(2, "LOG", "2026-12-17T12:41:38Z", damaged=True), _row(3, "LOG", "2026-12-17T12:56:00Z", repo=True)]

    gap = S.build_chains([rows[2]], rows)[3]["damaged"][0]["gap"]

    assert gap.endswith("stays broken until a full or differential of SALES is taken")


def test_a_damaged_file_whose_repository_copy_is_verified_still_carries_its_chain():
    rows = [_row(1, "FULL", "2026-12-17T01:00:00Z", repo=True),
            _row(2, "LOG", "2026-12-17T12:41:38Z", repo=True, damaged=True),
            _row(3, "LOG", "2026-12-17T12:56:00Z", repo=True)]

    chain = S.build_chains([rows[-1]], rows)[3]

    assert chain["complete"] and chain["damaged"] == []
    assert S._can_be_had(rows[1])


def test_the_files_table_counts_damaged_files():
    files = [{"kind": "backup", "type": "LOG", "verdict": "ok", "checksumMatches": True, "usedCount": 0, "restoredOk": 0,
              "lastRestore": None, "virus": None, "onServer": S._on_server(_row(n, "LOG", "2026-12-17T12:41:38Z",
                                                                               damaged=n == 1))}
             for n in (1, 2)]

    summary = S.summarize(files, total=2)

    assert summary["damaged"] == 1 and summary["missing"] == 0


NOW = datetime(2026, 12, 19, 3, 0, tzinfo=timezone.utc)


def _cal(kind: str, at: str, **extra) -> dict:
    """A calendar row: verified on the repository unless ``extra`` says otherwise."""
    return {**dict.fromkeys(chain_coordinates.COLUMNS), "file_type": kind, "ended_at": at, "verdict": "ok", "offload_state": "verified", "state": "present",
            "on_disk": 1, **extra}


def _day(rows, day):
    return restore_calendar.unit_days(rows, engine="sqlserver", cumulative=True, now=NOW, offset_minutes=0,
                                      since=date(2026, 12, 1)).get(date.fromisoformat(day), {"level": 0, "tip": ""})


def test_a_file_proven_when_written_and_damaged_later_uncolours_its_day_and_says_why():
    """The case that failed: verdict ``ok`` when written, unreadable since - the day kept its colour."""
    damaged = {"offload_state": None, "state": integrity.DAMAGED_STATE, "damaged_at": AT, "damaged_why": WHY}

    day = _day([_cal("FULL", "2026-12-17T01:00:00Z", **damaged)], "2026-12-17")

    assert day["level"] == 0
    assert S._can_be_had({**_cal("FULL", "2026-12-17T01:00:00Z"), **damaged}) is False
    assert restore_calendar._why_not({**_cal("FULL", "2026-12-17T01:00:00Z"), **damaged}) == (
        f"damaged on its server ({WHY})")


def test_a_damaged_file_with_a_verified_repository_copy_is_still_a_restore_point():
    row = _cal("FULL", "2026-12-17T01:00:00Z", state=integrity.DAMAGED_STATE, damaged_at=AT, damaged_why=WHY)

    assert restore_calendar._why_not(row) == ""
    assert _day([row], "2026-12-17")["level"] == 2
