"""A PostgreSQL, Oracle or SQL Server restore copies the chain the catalog's positions name - not the whole log folder,
not the names (2.2.0, 1.592).

Found by the December restore drill: a point-in-time restore of the store from the repository chose the right bases
and then ``wal/`` whole - 17,058 segments, 286 GB, three days past the moment - where about sixty are replayed; the
space check refused it and nothing moved. The operator, 2026-12-14: *it must run by LSN, not by the time of the
backup*. So the full is the newest by its start LSN / checkpoint SCN, its incrementals are joined by position, the
logs are walked from the last base's start one after the other, and they stop at the first log certainly archived
after the moment - an end that errs later, never earlier. A hole refuses the restore before anything is copied, and
so does a file the chain could need that carries no position: never a fallback to names or times (the operator,
2026-12-14). SQL Server joined the same day: drill 5 of ORD 531 copied a log named after its differential whose
LSNs ended where the differential ended - SQL Server never applied it, and the run counted it restored.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from dbabrain.lib import chain_coordinates as coords
from dbabrain.lib.restore import position_chain as pc

SEGMENT = 16 << 20


def _lsn(segment: int, offset: int = 0x28) -> int:
    return segment * SEGMENT + offset


def _wal_name(segment: int, timeline: int = 1) -> str:
    return f"{timeline:08X}{0:08X}{segment:08X}"


def _row(name: str, file_type: str, run: int, *, started: str = "", ended: str = "", **chain) -> dict:
    row = {**dict.fromkeys(coords.COLUMNS), "file_name": name, "file_type": file_type, "backup_run_id": run, "verdict": "ok",
           "offload_state": "verified", "state": "present", "backup_started_at": started, "backup_ended_at": ended}
    row.update({column: (str(value) if value is not None else None) for column, value in chain.items()})
    return row


def _wal(segment: int, run: int, timeline: int = 1) -> dict:
    name = _wal_name(segment, timeline)
    return _row(name, "WAL", run, **coords.postgresql_wal(name, SEGMENT))


def _base(folder: str, kind: str, run: int, *, start: int | None, end: int | None = None,
          parent: int | None = None, began: str, ended: str) -> list[dict]:
    chain = {}
    if start is not None:
        chain = {"chain_first": start, "chain_last": end or start + SEGMENT, "chain_checkpoint": start,
                 "chain_timeline": 1, "chain_diff_base": parent}
    return [_row(f"{folder}/{part}", kind, run, started=began, ended=ended, **chain)
            for part in ("base.tar.zst", "pg_wal.tar")] \
        + [_row(f"{folder}/backup_manifest", "MANIFEST", run, started=began, ended=ended, **chain)]


def _run(run: int, backup_id: str, started: str, ended: str = "") -> dict:
    return {"backup_run_id": run, "backup_id": backup_id, "started_at": started, "ended_at": ended or started,
            "status": "DONE"}


def _postgresql_catalog(*, placed: bool = True, drop: tuple[int, ...] = ()):
    """A full at segment 2, an incremental on it at segment 5, WAL 2..10 copied by four sweeps."""
    rows = _base("20261201T090000Z_FULL", "FULL_BASE", 1, start=_lsn(2) if placed else None,
                 began="2026-12-01T09:00:00", ended="2026-12-01T10:00:00") \
        + _base("20261201T104500Z_INCR", "INCR_BASE", 2, start=_lsn(5) if placed else None,
                parent=_lsn(2) if placed else None, began="2026-12-01T10:45:00", ended="2026-12-01T11:00:00")
    sweeps = {101: (2, 3), 102: (4, 5, 6), 103: (7, 8), 104: (9, 10)}
    for run, segments in sweeps.items():
        rows += [_wal(segment, run) for segment in segments if segment not in drop]
    runs = [_run(1, "PG_DB", "2026-12-01T09:00:00", "2026-12-01T10:00:00"),
            _run(2, "PG_DB", "2026-12-01T10:45:00", "2026-12-01T11:00:00"),
            _run(101, "PG_WAL", "2026-12-01T09:30:00"), _run(102, "PG_WAL", "2026-12-01T10:30:00"),
            _run(103, "PG_WAL", "2026-12-01T11:30:00"), _run(104, "PG_WAL", "2026-12-01T12:30:00")]
    return rows, runs


def test_a_point_in_time_copies_the_bases_and_only_the_wal_from_the_last_bases_start_to_past_the_moment():
    rows, runs = _postgresql_catalog()
    chosen = pc.choose_postgresql(rows, runs, moment=datetime(2026, 12, 1, 11, 20))
    assert chosen.members == ("20261201T090000Z_FULL", "20261201T104500Z_INCR")
    # From the incremental's start (segment 5) to segment 9: the first copied by a sweep whose previous sweep
    # had begun after the moment - it, or one before it, holds the moment.
    assert [p for p in chosen.include if p.startswith("wal/")] == [f"wal/{_wal_name(s)}" for s in (5, 6, 7, 8, 9)]
    assert chosen.include[:2] == ("base/20261201T090000Z_FULL/", "base/20261201T104500Z_INCR/")
    assert chosen.reached and "joined by position" in chosen.said


def test_to_the_newest_the_wal_goes_to_the_end_of_what_the_catalog_holds():
    rows, runs = _postgresql_catalog()
    chosen = pc.choose_postgresql(rows, runs)
    assert chosen.first_log == _wal_name(5) and chosen.last_log == _wal_name(10)
    assert not chosen.reached


def test_a_hole_in_the_wal_refuses_the_restore_before_anything_is_copied():
    rows, runs = _postgresql_catalog(drop=(7,))
    with pytest.raises(pc.ChainRefused, match="hole"):
        pc.choose_postgresql(rows, runs)
    with pytest.raises(pc.ChainRefused, match="hole"):
        pc.choose_postgresql(rows, runs, moment=datetime(2026, 12, 1, 11, 20))


def test_a_base_that_had_not_ended_by_the_moment_is_not_used():
    rows, runs = _postgresql_catalog()
    chosen = pc.choose_postgresql(rows, runs, moment=datetime(2026, 12, 1, 10, 50))
    assert chosen.members == ("20261201T090000Z_FULL",)
    assert chosen.first_log == _wal_name(2)


def test_the_full_is_the_newest_by_its_start_lsn_not_by_its_name():
    rows, runs = _postgresql_catalog()
    # A full whose name sorts last but that starts earlier in the log than the one before it.
    rows += _base("20261201T999999Z_FULL", "FULL_BASE", 3, start=_lsn(1), began="2026-12-01T08:00:00",
                  ended="2026-12-01T08:30:00")
    runs.append(_run(3, "PG_DB", "2026-12-01T08:00:00", "2026-12-01T08:30:00"))
    rows.append(_wal(1, 101))
    chosen = pc.choose_postgresql(rows, runs)
    assert chosen.members[0] == "20261201T090000Z_FULL"


def test_an_incremental_of_another_chain_is_not_joined():
    rows, runs = _postgresql_catalog()
    rows += _base("20261201T110500Z_INCR", "INCR_BASE", 4, start=_lsn(6), parent=_lsn(3),
                  began="2026-12-01T11:05:00", ended="2026-12-01T11:10:00")
    runs.append(_run(4, "PG_DB", "2026-12-01T11:05:00", "2026-12-01T11:10:00"))
    chosen = pc.choose_postgresql(rows, runs)
    assert "20261201T110500Z_INCR" not in chosen.members


def test_a_base_with_no_position_refuses_the_restore_by_name_and_nothing_is_guessed():
    """Never a fallback (the operator, 2026-12-14): not joined by name, not started from a .backup file's name."""
    rows, runs = _postgresql_catalog(placed=False)
    rows.append(_row(f"{_wal_name(5)}.00000028.backup", "WAL", 103))
    with pytest.raises(pc.ChainNotPlaced, match="20261201T090000Z_FULL, 20261201T104500Z_INCR.*catalog-chain-coordinates"):
        pc.choose_postgresql(rows, runs, moment=datetime(2026, 12, 1, 11, 20))


def test_an_unplaced_base_among_placed_ones_is_left_out_and_named():
    """Until 1.605 it refused every restore of the server (the operator, 2026-12-15: *only the backups with their
    position count*): the chain is built from the placed ones, and the plan names the one left out."""
    rows, runs = _postgresql_catalog()
    rows += _base("20261201T110500Z_INCR", "INCR_BASE", 4, start=None, began="2026-12-01T11:05:00",
                  ended="2026-12-01T11:10:00")
    runs.append(_run(4, "PG_DB", "2026-12-01T11:05:00", "2026-12-01T11:10:00"))
    chosen = pc.choose_postgresql(rows, runs)
    assert "20261201T110500Z_INCR" not in chosen.members
    assert "left out (20261201T110500Z_INCR) - catalog-chain-coordinates fills them" in chosen.said


def test_a_catalog_with_no_base_at_all_refuses():
    with pytest.raises(pc.ChainRefused, match="no full base backup"):
        pc.choose_postgresql([_wal(2, 101)], [_run(101, "PG_WAL", "2026-12-01T09:30:00")])


def test_from_the_repository_only_copies_proven_there_are_used():
    rows, runs = _postgresql_catalog()
    for row in rows:
        if row["file_name"].startswith("20261201T104500Z_INCR"):
            row["offload_state"] = "copied"
    chosen = pc.choose_postgresql(rows, runs, where=pc.REPOSITORY)
    assert chosen.members == ("20261201T090000Z_FULL",)
    assert pc.choose_postgresql(rows, runs, where=pc.SERVER).members[-1] == "20261201T104500Z_INCR"


def test_missing_reads_an_encrypted_copy_and_a_folder_by_a_file_under_it():
    rows, runs = _postgresql_catalog()
    chosen = pc.choose_postgresql(rows, runs, moment=datetime(2026, 12, 1, 11, 20))
    listed = [p + ".age" for p in chosen.paths]
    assert pc.missing(chosen, listed) == []
    assert pc.missing(chosen, listed[1:]) == [chosen.paths[0]]


# --------------------------------------------------------------------------- #
# Oracle
# --------------------------------------------------------------------------- #
def _oracle_catalog():
    """A level 0 (checkpoint 1000), a level 1 on it (2100), archivelog sets 900..3000 from four runs."""
    rows = [_row("L0_a.bkp", "RMAN_L0", 201, ended="2026-12-01T10:00:00", chain_checkpoint=1000, chain_timeline=1),
            _row("L0_b.bkp", "RMAN_L0", 201, ended="2026-12-01T10:00:00", chain_checkpoint=1005, chain_timeline=1),
            _row("c-201.ctl", "CONTROLFILE", 201),
            _row("L1_a.bkp", "RMAN_L1", 204, ended="2026-12-01T12:00:00", chain_checkpoint=2100,
                 chain_diff_base=1000, chain_timeline=1),
            _row("c-204.ctl", "CONTROLFILE", 204)]
    for run, first, last in ((202, 900, 1500), (203, 1500, 2000), (205, 2000, 2500), (206, 2500, 3000)):
        rows.append(_row(f"arch_{run}.bkp", "ARCHIVELOG", run, chain_first=first, chain_last=last, chain_timeline=1))
    runs = [_run(201, "ORA_DB", "2026-12-01T09:50:00", "2026-12-01T10:00:00"),
            _run(202, "ORA_ARCH", "2026-12-01T10:30:00"), _run(203, "ORA_ARCH", "2026-12-01T11:30:00"),
            _run(204, "ORA_DB", "2026-12-01T11:50:00", "2026-12-01T12:00:00"),
            _run(205, "ORA_ARCH", "2026-12-01T12:30:00"), _run(206, "ORA_ARCH", "2026-12-01T13:30:00")]
    from conftest import sequenced

    return sequenced(rows), runs


def test_oracle_to_the_newest_takes_the_level_0_its_level_1_and_the_logs_after_the_level_1():
    rows, runs = _oracle_catalog()
    chosen = pc.choose_oracle(rows, runs)
    assert set(chosen.include) == {"L0_a.bkp", "L0_b.bkp", "L1_a.bkp", "arch_205.bkp", "arch_206.bkp", "c-204.ctl"}, (
        "one control file: the newest run of the chain that wrote one (2.2.0.9)")
    assert "1 level 1 joined by SCN" in chosen.said


def test_oracle_to_a_moment_before_the_level_1_walks_the_logs_from_the_level_0():
    rows, runs = _oracle_catalog()
    chosen = pc.choose_oracle(rows, runs, moment=datetime(2026, 12, 1, 11, 0))
    assert "L1_a.bkp" not in chosen.include
    # From SCN 1000: 202, 203, then 205 - the first copied by a run whose previous run began after the moment.
    assert [p for p in chosen.include if p.startswith("arch_")] == ["arch_202.bkp", "arch_203.bkp", "arch_205.bkp"]
    assert chosen.reached


def test_oracle_a_level_1_of_another_chain_is_left_out():
    rows, runs = _oracle_catalog()
    for row in rows:
        if row["file_name"] == "L1_a.bkp":
            row["chain_diff_base"] = "500"
    chosen = pc.choose_oracle(rows, runs)
    assert "L1_a.bkp" not in chosen.include and "left out" in chosen.said


def test_oracle_a_hole_in_the_archivelogs_refuses_the_restore():
    rows, runs = _oracle_catalog()
    rows = [row for row in rows if row["file_name"] != "arch_205.bkp"]
    with pytest.raises(pc.ChainRefused, match="hole|no log"):
        pc.choose_oracle(rows, runs)


def test_oracle_a_backup_with_no_scn_is_left_out_and_named():
    rows, runs = _oracle_catalog()
    rows.append(_row("L1_old.bkp", "RMAN_L1", 207, ended="2026-12-01T14:00:00"))
    runs.append(_run(207, "ORA_DB", "2026-12-01T13:50:00", "2026-12-01T14:00:00"))
    chosen = pc.choose_oracle(rows, runs)
    assert "L1_old.bkp" not in chosen.include
    assert "backup run(s) with no position in the catalog left out (207) - catalog-chain-coordinates" in chosen.said


def test_any_other_engine_is_not_read_by_position():
    with pytest.raises(pc.ChainNotPlaced):
        pc.choose("mysql", [], [])


# --------------------------------------------------------------------------- #
# SQL Server: per database, by LSN, each file by its recorded host path
# --------------------------------------------------------------------------- #
ROOT = "C:\\SQLBK_DBOPS"


def _mssql(database: str, kind: str, name: str, ended: str, first: int, last: int, *, checkpoint: int | None = None,
           base: int | None = None, host: str = "") -> dict:
    return {**_row(name, kind, 0, ended=ended, chain_first=first, chain_last=last, chain_checkpoint=checkpoint,
                   chain_diff_base=base),
            "database_name": database, "state": "present",
            "host_path": host or f"{ROOT}\\{database}\\{kind}\\{name}"}


def _app(*, logs=True):
    rows = [_mssql("APP", "FULL", "APP_FULL_1.bak", "2026-11-25T18:00:00Z", 1000, 1200, checkpoint=1100),
            _mssql("APP", "FULL", "APP_FULL_2.bak", "2026-11-28T18:00:00Z", 3000, 3200, checkpoint=3100),
            _mssql("APP", "DIFF", "APP_DIFF_1.bak", "2026-11-29T20:00:32Z", 4000, 4100, checkpoint=4000, base=3100),
            _mssql("APP", "DIFF", "APP_DIFF_OF_1.bak", "2026-11-29T21:00:00Z", 4500, 4600, checkpoint=4500,
                   base=1100)]
    if logs:
        rows += [_mssql("APP", "LOG", "APP_LOG_a.trn", "2026-11-29T19:52:17Z", 3900, 4000),
                 _mssql("APP", "LOG", "APP_LOG_b.trn", "2026-11-29T20:06:50Z", 4000, 4100),     # ends at the diff
                 _mssql("APP", "LOG", "APP_LOG_c.trn", "2026-11-29T20:21:23Z", 4100, 4100),     # holds nothing
                 _mssql("APP", "LOG", "APP_LOG_d.trn", "2026-11-29T20:35:54Z", 4100, 4300),
                 _mssql("APP", "LOG", "APP_LOG_e.trn", "2026-11-29T20:50:00Z", 4300, 4400)]
    return rows


def _sql_paths(rows, **kw):
    return list(pc.choose("sqlserver", rows, [], where=pc.SERVER, server_id="SRC", root="c:/SQLBK_DBOPS", **kw).include)


def test_sql_server_takes_the_newest_checkpoint_the_diff_naming_it_and_the_logs_walked_by_lsn():
    assert _sql_paths(_app()) == ["APP/FULL/APP_FULL_2.bak", "APP/DIFF/APP_DIFF_1.bak", "APP/LOG/APP_LOG_d.trn",
                                  "APP/LOG/APP_LOG_e.trn"]


def test_sql_server_a_moment_stops_at_the_first_log_that_ended_after_it():
    assert _sql_paths(_app(), moment=datetime(2026, 11, 29, 20, 30)) == [
        "APP/FULL/APP_FULL_2.bak", "APP/DIFF/APP_DIFF_1.bak", "APP/LOG/APP_LOG_d.trn"]


def test_sql_server_a_log_that_ends_where_the_diff_ends_is_never_taken_even_when_it_is_the_newest():
    """Drill 5's case with no log after it: the old rule held a log by both ends, and took it."""
    rows = [row for row in _app() if row["file_name"] in ("APP_FULL_2.bak", "APP_DIFF_1.bak", "APP_LOG_b.trn")]

    assert _sql_paths(rows) == ["APP/FULL/APP_FULL_2.bak", "APP/DIFF/APP_DIFF_1.bak"]


def test_sql_server_a_moment_before_the_newest_full_takes_the_older_chain():
    assert _sql_paths(_app(logs=False), moment=datetime(2026, 11, 27)) == ["APP/FULL/APP_FULL_1.bak"]


def test_sql_server_a_named_database_with_no_full_by_the_moment_is_refused():
    with pytest.raises(pc.ChainRefused, match=r"APP: 2026-11-01 00:00:00 UTC is outside what the valid backups "
                                              r"restore to - from 2026-11-29 20:00:32 to 2026-11-29 20:50:00 UTC"):
        _sql_paths(_app(), moment=datetime(2026, 11, 1), databases=["APP"])


def test_sql_server_a_moment_before_every_full_of_every_database_is_refused_naming_the_earliest():
    """It copied the whole directory instead (198 files, 2026-11-13) and the restore failed on the first database."""
    with pytest.raises(pc.ChainRefused, match="2026-11-01 00:00:00 UTC is outside what the valid backups restore to - "
                                              "APP from 2026-11-29 20:00:32 to 2026-11-29 20:50:00 UTC"):
        _sql_paths(_app(), moment=datetime(2026, 11, 1))


def test_sql_server_every_database_mode_says_one_with_no_full_and_restores_the_rest():
    rows = _app() + [_mssql("HR", "FULL", "HR_FULL_1.bak", "2026-11-30T01:00:00Z", 9000, 9100, checkpoint=9050)]

    chosen = pc.choose("sqlserver", rows, [], where=pc.SERVER, server_id="SRC", root=ROOT,
                       moment=datetime(2026, 11, 29, 20, 30))

    assert not any(path.startswith("HR/") for path in chosen.include)
    assert ("no full backup by 2026-11-29 20:30:00 UTC, not restored: HR (it restores to a moment from "
            "2026-11-30 01:00:00 to 2026-11-30 01:00:00 UTC)") in chosen.said


def test_sql_server_names_the_databases_and_takes_no_other():
    rows = _app() + [_mssql("HR", "FULL", "HR_FULL_1.bak", "2026-11-28T01:00:00Z", 9000, 9100, checkpoint=9050)]

    assert _sql_paths(rows, databases=["hr"]) == ["HR/FULL/HR_FULL_1.bak"]
    with pytest.raises(pc.ChainRefused, match="no backup of PAYROLL"):
        _sql_paths(rows, databases=["PAYROLL"])


def test_sql_server_a_backup_with_no_lsn_is_left_out_named_and_a_needed_one_leaves_a_hole():
    rows = _app()
    rows[4] = {**rows[4], "chain_first": None, "chain_last": None}           # APP_LOG_a: before the chain's logs

    chosen = pc.choose("sqlserver", rows, [], where=pc.SERVER, server_id="SRC", root=ROOT)
    assert "APP/LOG/APP_LOG_a.trn" not in chosen.include and "left out (APP_LOG_a.trn)" in chosen.said

    rows = _app()
    rows[7] = {**rows[7], "chain_first": None, "chain_last": None}           # APP_LOG_d: the chain needs it
    with pytest.raises(pc.ChainRefused, match="hole|no log"):
        _sql_paths(rows)


def test_sql_server_a_file_recorded_outside_the_backup_folder_is_refused():
    rows = _app(logs=False)
    rows[1] = {**rows[1], "host_path": "D:\\ELSEWHERE\\APP_FULL_2.bak"}

    with pytest.raises(pc.ChainRefused, match="not under the entry's backup folder"):
        _sql_paths(rows)


def test_sql_server_from_the_repository_only_proven_copies_count():
    rows = [{**row, "offload_state": "pending"} if row["file_name"] == "APP_FULL_2.bak" else row for row in _app()]

    chosen = pc.choose("sqlserver", rows, [], where=pc.REPOSITORY, server_id="SRC", root=ROOT)

    assert chosen.include[0] == "APP/FULL/APP_FULL_1.bak"


# --------------------------------------------------------------------------- #
# A damaged file (2026-12-18)
# --------------------------------------------------------------------------- #
def _damaged(rows, segment, *, copied: bool):
    [row] = [row for row in rows if row["file_name"] == _wal_name(segment)]
    for number, one in enumerate(rows, 1):
        one.setdefault("file_id", number)
    row.update(state="damaged", damaged_why="Input/output error", offload_state="verified" if copied else "pending")
    return row


def test_a_damaged_log_on_its_server_is_never_used_and_the_refusal_names_it_and_the_window_it_breaks():
    """A file its server could not read is not held: the walk meets a hole there, and says whose hole it is."""
    rows, runs = _postgresql_catalog()
    _damaged(rows, 7, copied=False)

    with pytest.raises(pc.ChainRefused) as refused:
        pc.choose("postgresql", rows, runs, where=pc.SERVER)

    said = str(refused.value)
    assert f"{_wal_name(7)} (?, WAL) is DAMAGED on its server, not used - Input/output error" in said
    assert f"chain of its database is BROKEN at {_wal_name(7)}" in said


def test_a_damaged_file_whose_repository_copy_is_proven_restores_from_the_repository_and_says_nothing():
    rows, runs = _postgresql_catalog()
    _damaged(rows, 7, copied=True)

    chosen = pc.choose("postgresql", rows, runs, where=pc.REPOSITORY)

    assert chosen.last_log == _wal_name(10) and "DAMAGED" not in chosen.said


def test_a_damaged_file_out_of_the_restores_way_is_still_named_in_its_plan():
    rows, runs = _postgresql_catalog()
    for row in rows:
        row["offload_state"] = "pending"
    _damaged(rows, 10, copied=False)

    chosen = pc.choose("postgresql", rows, runs, moment=datetime(2026, 12, 1, 11, 20), where=pc.SERVER)

    assert f"Damaged: {_wal_name(10)} (?, WAL) is DAMAGED on its server, not used" in chosen.said


# --------------------------------------------------------------------------- #
# A file with no numbers is never placed by its time (2.5.0.1)
# --------------------------------------------------------------------------- #
# The operator, 2026-12-18: *read by LSN only, never fall back*. A file that carries none of the numbers its place
# needs is left out and named on the plan line - the chain stops where the numbers stop.
def test_an_incremental_that_names_no_base_is_left_out_and_named_and_the_wal_rolls_on_from_the_full():
    rows, runs = _postgresql_catalog()
    for row in rows:
        if row["file_name"].startswith("20261201T104500Z_INCR/"):
            row["chain_diff_base"] = None

    chosen = pc.choose_postgresql(rows, runs)

    assert chosen.members == ("20261201T090000Z_FULL",) and chosen.first_log == _wal_name(2)
    assert ("1 incremental(s) with no position in the catalog left out (20261201T104500Z_INCR) - "
            "catalog-chain-coordinates fills them") in chosen.said


def test_a_wal_segment_with_no_range_is_never_walked_and_is_named():
    rows, runs = _postgresql_catalog()
    newest = _wal_name(10)
    rows = [{**row, "chain_first": None, "chain_last": None} if row["file_name"] == newest else row for row in rows]

    chosen = pc.choose_postgresql(rows, runs)

    assert chosen.last_log == _wal_name(9) and f"wal/{newest}" not in chosen.include
    assert f"1 WAL segment(s) with no position in the catalog left out ({newest})" in chosen.said


def test_oracle_an_archivelog_piece_with_no_range_is_never_walked_and_is_named():
    rows, runs = _oracle_catalog()
    rows.append(_row("arch_207.bkp", "ARCHIVELOG", 207))
    runs.append(_run(207, "ORA_ARCH", "2026-12-01T14:30:00"))

    chosen = pc.choose_oracle(rows, runs)

    assert "arch_207.bkp" not in chosen.include
    assert "1 archivelog piece(s) with no position in the catalog left out (arch_207.bkp)" in chosen.said


def test_sql_server_a_log_with_an_end_but_no_start_is_left_out_and_named_never_dropped_unsaid():
    # Kept as "with its LSN" for its last LSN alone, it was then passed over by the walk and said nowhere.
    rows = _app()
    rows[8] = {**rows[8], "chain_first": None}                               # APP_LOG_e: the newest

    chosen = pc.choose("sqlserver", rows, [], where=pc.SERVER, server_id="SRC", root=ROOT)

    assert "APP/LOG/APP_LOG_e.trn" not in chosen.include and "left out (APP_LOG_e.trn)" in chosen.said
