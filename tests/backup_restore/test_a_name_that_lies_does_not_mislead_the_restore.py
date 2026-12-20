"""A backup whose name lies does not mislead the restore - PostgreSQL, Oracle and SQL Server (2.2.0, 1.592).

The operator, 2026-12-14: *the chain runs by LSN, never by the time of the backup*, *remove the rule by name*, and
then: *there must be test cases where the names differ from the LSN chain in the database, to see whether dbabrain
works right - names that deceive*. A name is written by whoever made the file: a clock set back gives a newer
backup an older stamp, a folder renamed by hand says ``_FULL`` over an incremental, an RMAN format string says
``L0`` over a level 1, a script copied from another server writes ``_FULL_`` over a differential. What a restore
applies must come from what the backup IS - its LSN / SCN in the catalog or its own header - and each case below
gives a name that points the other way.

What would go wrong unseen: ``pg_combinebackup`` refuses an incremental of another chain only when it is handed one
- handed the wrong full it builds what that full allows; RMAN DUPLICATE restores to whatever point the pieces
present allow and says it succeeded; SQL Server's header check refuses a chain it was given, but a restore given
an older full by its name restores an older database.
"""

from __future__ import annotations

import posixpath
from datetime import datetime
from types import SimpleNamespace

import pytest

from conftest import restore_target, sequenced

from dbabrain.backup_restore import restore_by_id as rbi
from dbabrain.backup_restore import restore_script
from dbabrain.lib import chain_coordinates as coords
from dbabrain.lib.restore import position_chain as pc

SEGMENT = 16 << 20


def _lsn(segment: int) -> int:
    return segment * SEGMENT + 0x28


def _wal_name(segment: int) -> str:
    return f"{1:08X}{0:08X}{segment:08X}"


def _row(name: str, file_type: str, run: int, *, ended: str = "", **chain) -> dict:
    row = {"file_name": name, "file_type": file_type, "backup_run_id": run, "verdict": "ok",
           "offload_state": "verified", "state": "present", "backup_started_at": "", "backup_ended_at": ended}
    row.update({column: (str(value) if value is not None else None) for column, value in chain.items()})
    return row


def _run(run: int, backup_id: str, started: str, ended: str = "") -> dict:
    return {"backup_run_id": run, "backup_id": backup_id, "started_at": started, "ended_at": ended or started,
            "status": "DONE"}


# --------------------------------------------------------------------------- #
# PostgreSQL: the folder's name against the catalog's LSNs
# --------------------------------------------------------------------------- #
def _base(folder: str, file_type: str, run: int, *, start: int, parent: int | None = None) -> list[dict]:
    chain = {"chain_first": _lsn(start), "chain_last": _lsn(start) + SEGMENT, "chain_checkpoint": _lsn(start),
             "chain_timeline": 1, "chain_diff_base": _lsn(parent) if parent is not None else None}
    return [_row(f"{folder}/{part}", file_type, run, **chain) for part in ("base.tar.zst", "pg_wal.tar")] \
        + [_row(f"{folder}/backup_manifest", "MANIFEST", run, **chain)]


def _wal(segments, run: int) -> list[dict]:
    return [_row(_wal_name(s), "WAL", run, **coords.postgresql_wal(_wal_name(s), SEGMENT)) for s in segments]


def _postgresql(bases: list[tuple[str, str, int, int | None]], *, wal_to: int = 12) -> tuple[list, list]:
    """``bases`` as (folder, catalog file_type, start segment, parent start segment), run by run in that order; the
    WAL from segment 1 to ``wal_to`` copied by one sweep after the last of them."""
    rows, runs = [], []
    for number, (folder, file_type, start, parent) in enumerate(bases, start=1):
        rows += _base(folder, file_type, number, start=start, parent=parent)
        runs.append(_run(number, "PG_DB", f"2026-12-01T0{number}:00:00", f"2026-12-01T0{number}:30:00"))
    rows += _wal(range(1, wal_to + 1), 100)
    runs.append(_run(100, "PG_WAL", "2026-12-01T10:00:00"))
    return rows, runs


def test_a_folder_named_full_that_the_catalog_says_is_an_incremental_is_joined_to_its_chain():
    # The names say: a new full at 03:00 - restore it alone. The LSNs say: an incremental of the 02:00 one.
    rows, runs = _postgresql([("20261201T010000Z_FULL", "FULL_BASE", 2, None),
                              ("20261201T020000Z_INCR", "INCR_BASE", 5, 2),
                              ("20261201T030000Z_FULL", "INCR_BASE", 8, 5)])
    chosen = pc.choose_postgresql(rows, runs)
    assert chosen.members == ("20261201T010000Z_FULL", "20261201T020000Z_INCR", "20261201T030000Z_FULL")
    assert chosen.first_log == _wal_name(8)


def test_a_folder_named_incremental_that_the_catalog_says_is_a_full_starts_its_own_chain():
    # The names say: the 03:00 incremental joins the 01:00 full. The LSNs say: it is a full, the newest.
    rows, runs = _postgresql([("20261201T010000Z_FULL", "FULL_BASE", 2, None),
                              ("20261201T020000Z_INCR", "INCR_BASE", 5, 2),
                              ("20261201T030000Z_INCR", "FULL_BASE", 8, None)])
    chosen = pc.choose_postgresql(rows, runs)
    assert chosen.members == ("20261201T030000Z_INCR",)


def test_stamps_out_of_order_combine_in_the_order_of_the_lsns():
    # A clock set back: the second incremental carries an EARLIER stamp than the first. By name the order would
    # be full, 01:30, 02:00 - pg_combinebackup refuses that, or worse, is handed a chain with its middle missing.
    rows, runs = _postgresql([("20261201T010000Z_FULL", "FULL_BASE", 2, None),
                              ("20261201T020000Z_INCR", "INCR_BASE", 5, 2),
                              ("20261201T013000Z_INCR", "INCR_BASE", 8, 5)])
    chosen = pc.choose_postgresql(rows, runs)
    assert chosen.members == ("20261201T010000Z_FULL", "20261201T020000Z_INCR", "20261201T013000Z_INCR")


def test_the_newest_stamp_is_not_the_newest_full():
    # The 09:00 "full" was taken first (segment 1) under a clock set forward; the 01:00 one is newer in the log.
    rows, runs = _postgresql([("20261201T090000Z_FULL", "FULL_BASE", 1, None),
                              ("20261201T010000Z_FULL", "FULL_BASE", 6, None)])
    assert pc.choose_postgresql(rows, runs).members == ("20261201T010000Z_FULL",)


def test_an_incremental_named_after_the_newest_full_but_taken_from_an_older_one_is_not_joined():
    # By name the 04:00 incremental follows the 03:00 full. Its INCREMENTAL FROM LSN is the 01:00 full's start.
    rows, runs = _postgresql([("20261201T010000Z_FULL", "FULL_BASE", 2, None),
                              ("20261201T030000Z_FULL", "FULL_BASE", 6, None),
                              ("20261201T040000Z_INCR", "INCR_BASE", 9, 2)])
    chosen = pc.choose_postgresql(rows, runs)
    assert chosen.members == ("20261201T030000Z_FULL",)
    assert "20261201T040000Z_INCR" not in " ".join(chosen.include)


def test_the_copy_and_the_planner_follow_the_lsns_through_the_app(monkeypatch, tmp_path):
    """The whole way: the catalog's rows, the copy's include, and the folders the combine is handed, in order."""
    rows, runs = _postgresql([("20261201T010000Z_FULL", "FULL_BASE", 2, None),
                              ("20261201T020000Z_INCR", "INCR_BASE", 5, 2),
                              ("20261201T013000Z_INCR", "INCR_BASE", 8, 5),
                              ("20261201T040000Z_INCR", "INCR_BASE", 9, 1)])
    catalog = SimpleNamespace(position_rows=lambda **_k: (rows, runs))
    job = SimpleNamespace(label="PG_DRILL", restore_id="PG_DRILL", server_id="PG-SRC", db_type="postgresql",
                          restore_from="server", oracle_restore_method="",
                          restore_timeout_seconds=7200, listing_timeout_seconds=300, recovery_timeout_seconds=1800,
                          verify_timeout_seconds=300, checkdb_timeout_seconds=3600, checkdb_jobs=1,
                          target_server_id="TGT", env={"PG_STAGING": "/var/lib/postgresql/stage"})
    # The data directory is the target instance's (1.604).
    restore_target(tmp_path, db_type="postgresql", container_name="c", pg_data_dir="/var/lib/postgresql/18/docker")

    chosen = restore_script._position_chain(job, catalog=catalog, point_in_time="", from_repository=False)
    assert [p for p in chosen.include if p.startswith("base/")] == [
        "base/20261201T010000Z_FULL/", "base/20261201T020000Z_INCR/", "base/20261201T013000Z_INCR/"]

    # Every folder staged, the lying one too: the combine is handed the LSN order, and never the 04:00 folder.
    staged = "".join(f"/s/base/{name}|1|1764550000|{name[:8]}\n" for name in (
        "20261201T010000Z_FULL", "20261201T013000Z_INCR", "20261201T020000Z_INCR", "20261201T040000Z_INCR"))
    monkeypatch.setattr(rbi, "_list_backup_files", lambda request: _staged(request, staged))
    monkeypatch.setattr(rbi, "_visible_dir", lambda _job: "/s")
    step = rbi._plan_postgresql(job, {}, point_in_time="", host={"runtime": "docker", "container": "c"},
                                data_dir=tmp_path, catalog=catalog)[0]
    assert [posixpath.basename(p) for p in step["request"]["backup_paths"]] == [
        "20261201T010000Z_FULL", "20261201T020000Z_INCR", "20261201T013000Z_INCR"]


def _staged(request: dict, _listing: str) -> dict:
    """What ``list-backup-files`` answers over the staging: every base folder, whatever its suffix; the WAL whole."""
    if request["kinds"] == ["log"]:
        return {"files": [{"path": "/s/wal", "wal_segments": [_wal_name(s) for s in range(1, 13)],
                           "finished_at": "2026-12-01 10:00:00"}], "newest_finished_at": "2026-12-01 10:00:00"}
    names = ("20261201T010000Z_FULL", "20261201T013000Z_INCR", "20261201T020000Z_INCR", "20261201T040000Z_INCR")
    starts = {"20261201T010000Z_FULL": 2, "20261201T020000Z_INCR": 5, "20261201T013000Z_INCR": 8,
              "20261201T040000Z_INCR": 9}
    return {"files": [{"path": f"/s/base/{name}", "start_wal": _wal_name(starts[name]),
                       "finished_at": "2026-12-01 05:00:00"} for name in names],
            "newest_finished_at": "2026-12-01 05:00:00"}


# --------------------------------------------------------------------------- #
# Oracle: an RMAN piece's name against the catalog's SCNs
# --------------------------------------------------------------------------- #
def _oracle(pieces: list[tuple[str, str, int, dict]]) -> tuple[list, list]:
    """``pieces`` as (name, catalog file_type, run, coordinates); runs 1.. are backups, 100.. archivelog sweeps."""
    rows = [_row(name, file_type, run, ended=f"2026-12-01T{run % 100:02d}:30:00", chain_timeline=1, **chain)
            for name, file_type, run, chain in pieces]
    runs = sorted({(run, "ORA_ARCH" if run >= 100 else "ORA_DB") for _n, _t, run, _c in pieces})
    # Every RMAN run writes its controlfile autobackup (2.2.0.9: a duplicate starts from one).
    rows += [_row(f"c-{run}.ctl", "CONTROLFILE", run, ended=f"2026-12-01T{run % 100:02d}:30:00") for run, _b in runs]
    return sequenced(rows), [_run(run, bid, f"2026-12-01T{run % 100:02d}:00:00", f"2026-12-01T{run % 100:02d}:30:00")
                  for run, bid in runs]


def test_an_rman_piece_named_level_0_that_the_catalog_says_is_a_level_1_does_not_start_a_chain():
    rows, runs = _oracle([("FREE_L0_20261201_a.bkp", "RMAN_L0", 1, {"chain_checkpoint": 1000}),
                          ("FREE_L0_20261201_b.bkp", "RMAN_L1", 3, {"chain_checkpoint": 2100, "chain_diff_base": 1000}),
                          ("arch_1.bkp", "ARCHIVELOG", 102, {"chain_first": 900, "chain_last": 2000}),
                          ("arch_2.bkp", "ARCHIVELOG", 104, {"chain_first": 2000, "chain_last": 3000})])
    chosen = pc.choose_oracle(rows, runs)
    assert {"FREE_L0_20261201_a.bkp", "FREE_L0_20261201_b.bkp"} <= set(chosen.include)
    assert "1 level 1 joined by SCN" in chosen.said
    assert "checkpoint SCN 1000" in chosen.said, "the level 0 is the one whose SCN says so"


def test_an_rman_piece_named_level_1_that_the_catalog_says_is_a_newer_level_0_starts_the_chain():
    rows, runs = _oracle([("FREE_L0_20261201_a.bkp", "RMAN_L0", 1, {"chain_checkpoint": 1000}),
                          ("FREE_L1_20261201_b.bkp", "RMAN_L0", 3, {"chain_checkpoint": 2100}),
                          ("arch_1.bkp", "ARCHIVELOG", 102, {"chain_first": 900, "chain_last": 2000}),
                          ("arch_2.bkp", "ARCHIVELOG", 104, {"chain_first": 2000, "chain_last": 3000})])
    chosen = pc.choose_oracle(rows, runs)
    assert "FREE_L0_20261201_a.bkp" not in chosen.include
    assert "FREE_L1_20261201_b.bkp" in chosen.include and "checkpoint SCN 2100" in chosen.said


def test_an_archivelog_whose_name_sorts_first_is_walked_where_its_scn_puts_it():
    # By name arch_A would be the first log; by SCN it is the third, and the walk to 02:15 ends there: the first
    # log copied by a sweep whose previous sweep (03:00) had begun after the moment. arch_B, after it, is left.
    rows, runs = _oracle([("L0.bkp", "RMAN_L0", 1, {"chain_checkpoint": 1000}),
                          ("arch_Z.bkp", "ARCHIVELOG", 102, {"chain_first": 900, "chain_last": 1500}),
                          ("arch_M.bkp", "ARCHIVELOG", 103, {"chain_first": 1500, "chain_last": 2000}),
                          ("arch_A.bkp", "ARCHIVELOG", 105, {"chain_first": 2000, "chain_last": 2500}),
                          ("arch_B.bkp", "ARCHIVELOG", 106, {"chain_first": 2500, "chain_last": 3000})])
    chosen = pc.choose_oracle(rows, runs, moment=datetime(2026, 12, 1, 2, 15))
    assert [p for p in chosen.include if p.startswith("arch_")] == ["arch_Z.bkp", "arch_M.bkp", "arch_A.bkp"]
    assert "arch_B.bkp" not in chosen.include


# --------------------------------------------------------------------------- #
# SQL Server: the file's name against its header
# --------------------------------------------------------------------------- #
def _sql_plan(monkeypatch, files: list[dict], *, point_in_time: str = "") -> list[str]:
    """The planner over a listing that answers as ``list-backup-files`` does: each file's kind, time and LSNs
    from its own header (``RESTORE HEADERONLY``), whatever its folder or name says."""
    from conftest import landing_of

    def listed(request):
        found = [f for f in files if f["kind"] == request["kinds"][0]]
        if request.get("after"):
            found = [f for f in found if f["finished_at"] > request["after"]]
        if request.get("before"):
            found = [f for f in found if f["finished_at"] <= request["before"]]
        found.sort(key=lambda f: f["finished_at"])
        if request.get("latest"):
            found = found[-1:]
        return {"files": found, "newest_finished_at": found[-1]["finished_at"] if found else None}

    monkeypatch.setattr(rbi, "_list_backup_files", listed)
    monkeypatch.setattr(rbi, "_visible_dir", lambda job: "/b")
    monkeypatch.setattr(rbi, "_sqlserver_port", lambda job, data_dir=None: 1433)
    job = SimpleNamespace(restore_id="SALES_DRILL", env={"MSSQL_USER": "dba"}, landing=landing_of("SALES"),
                          env_secrets={}, overwrite_existing=False, checkdb_timeout_seconds=600, checkdb_jobs=1)
    steps = rbi._plan_sqlserver(job, {}, point_in_time=point_in_time, host={"host": "192.0.2.40"}, data_dir=None)
    return [step["request"]["backup_path"].rsplit("/", 1)[-1] for step in steps
            if step["op"] in ("restore-full", "restore-diff", "restore-log")]


def _sql(path: str, kind: str, at: str, first: int, last: int, **lsns) -> dict:
    return {"path": f"/b/SALES/{path}", "kind": kind, "finished_at": at, "first_lsn": str(first),
            "last_lsn": str(last), **{key: str(value) for key, value in lsns.items()}}


def test_a_sql_server_file_named_full_whose_header_says_log_is_applied_as_a_log(monkeypatch):
    files = [_sql("FULL/SALES_FULL_20261210_010000Z.bak", "full", "2026-12-10 01:00:00", 7000, 7100,
                  checkpoint_lsn=7050),
             _sql("FULL/SALES_FULL_20261210_020000Z.bak", "log", "2026-12-10 02:00:00", 7080, 7200)]
    assert _sql_plan(monkeypatch, files) == ["SALES_FULL_20261210_010000Z.bak", "SALES_FULL_20261210_020000Z.bak"]


def test_a_sql_server_full_stamped_newest_but_finished_first_is_not_the_newest(monkeypatch):
    # The name says 2026-12-31; the header says it finished on the 4th, before the full of the 10th.
    files = [_sql("FULL/SALES_FULL_20261231_000000Z.bak", "full", "2026-12-04 01:00:00", 1000, 1100,
                  checkpoint_lsn=1050),
             _sql("FULL/SALES_FULL_20261201_000000Z.bak", "full", "2026-12-10 01:00:00", 7000, 7100,
                  checkpoint_lsn=7050),
             _sql("LOG/SALES_LOG_20261201_000000Z.trn", "log", "2026-12-11 01:00:00", 900, 9000)]
    assert _sql_plan(monkeypatch, files) == ["SALES_FULL_20261201_000000Z.bak", "SALES_LOG_20261201_000000Z.trn"]


def test_a_sql_server_diff_named_after_the_full_but_based_on_another_is_never_applied(monkeypatch):
    files = [_sql("FULL/SALES_FULL_A.bak", "full", "2026-12-04 01:00:00", 1000, 1100, checkpoint_lsn=1050),
             _sql("FULL/SALES_FULL_C.bak", "full", "2026-12-10 01:00:00", 7000, 7100, checkpoint_lsn=7050),
             # Named as C's diff and finished after C; its header names A's checkpoint.
             _sql("DIFF/SALES_DIFF_C_1.bak", "diff", "2026-12-10 06:00:00", 7300, 7400, checkpoint_lsn=7310,
                  differential_base_lsn=1050),
             _sql("LOG/SALES_LOG_1.trn", "log", "2026-12-10 02:00:00", 7080, 7500)]
    assert _sql_plan(monkeypatch, files) == ["SALES_FULL_C.bak", "SALES_LOG_1.trn"]


def test_sql_server_logs_named_out_of_order_are_applied_in_the_order_of_their_lsns(monkeypatch):
    # LOG_2 finished first and starts where the full ends; LOG_1 follows it.
    files = [_sql("FULL/SALES_FULL_C.bak", "full", "2026-12-10 01:00:00", 7000, 7100, checkpoint_lsn=7050),
             _sql("LOG/SALES_LOG_2.trn", "log", "2026-12-10 02:00:00", 7080, 7200),
             _sql("LOG/SALES_LOG_1.trn", "log", "2026-12-10 03:00:00", 7200, 7300)]
    assert _sql_plan(monkeypatch, files) == ["SALES_FULL_C.bak", "SALES_LOG_2.trn", "SALES_LOG_1.trn"]


def _catalogued(item: dict, database: str = "SALES") -> dict:
    """A listed SQL Server backup as the catalog holds it: its header's LSNs as chain coordinates, its host path on
    the source (a Windows drive), its end in UTC - what the copy to another machine chooses from (2.2.0)."""
    rest = item["path"].split("/b/SALES/", 1)[1]
    return {"file_name": posixpath.basename(rest), "file_type": item["kind"].upper(), "database_name": database,
            "host_path": "C:\\SQLBK\\" + database + "\\" + rest.replace("/", "\\"), "state": "present",
            "verdict": "ok", "backup_ended_at": item["finished_at"].replace(" ", "T") + "Z",
            "chain_first": item.get("first_lsn"), "chain_last": item.get("last_lsn"),
            "chain_checkpoint": item.get("checkpoint_lsn"), "chain_diff_base": item.get("differential_base_lsn")}


def _sql_copy(items: list[dict], *, database: str = "SALES", moment: datetime | None = None) -> list[str]:
    chosen = pc.choose_sqlserver([_catalogued(item, database) for item in items], [], moment=moment,
                                 where=pc.SERVER, server_id="SRC", root="c:/sqlbk")
    return list(chosen.include)


def test_the_sql_server_copy_takes_the_newest_full_by_its_checkpoint_not_by_its_name():
    """The copy to another machine read the layout ``<db>/FULL|DIFF|LOG/<name>_<stamp>Z.bak`` and took the newest
    stamp. A full whose name carries a stamp later than the true newest one is now never copied in its place: the
    full is the newest by the checkpoint LSN the catalog holds."""
    files = [_sql("FULL/SALES_FULL_20261231_000000Z.bak", "full", "2026-12-04 01:00:00", 6000, 6100,
                  checkpoint_lsn=6050),
             _sql("FULL/SALES_FULL_20261201_000000Z.bak", "full", "2026-12-10 01:00:00", 7000, 7100,
                  checkpoint_lsn=7050),
             _sql("LOG/SALES_LOG_20261211_010000Z.trn", "log", "2026-12-11 01:00:00", 7080, 7200)]

    assert _sql_copy(files) == ["SALES/FULL/SALES_FULL_20261201_000000Z.bak", "SALES/LOG/SALES_LOG_20261211_010000Z.trn"]


def test_common_never_chooses_a_sql_server_chain_from_the_names():
    """The rule by name is gone from ``common`` (2.2.0): asked for a SQL Server chain it refuses, and reads nothing."""
    from dbabrain.common import backup_copy

    read = []
    session = SimpleNamespace(open_stream=lambda *a, **k: read.append(a) or pytest.fail("nothing is read"))
    for spelling in ("sqlserver", "mssql"):
        with pytest.raises(backup_copy.ChainUnknownError, match="read by LSN from the backup catalog"):
            backup_copy.chain_include(spelling, session, source_dir="/b", point_in_time="2026-12-10 01:00:00")
    assert read == []


# --------------------------------------------------------------------------- #
# Drill 5 (ORD 531, 100.197 APP, 2026-12-13): a log named after the diff whose LSNs end where the diff ends
# --------------------------------------------------------------------------- #
# The numbers are the catalog's: DIFF 82484 (APP_DIFF_20261129_200031Z) ends at LSN 58000004909600001; LOG 82519
# (APP_LOG_20261129_200649Z), finished six minutes AFTER it and named after it, ends at the very same LSN - every
# record in it is already in the diff. SQL Server does not apply it ("too early"), and the planner read by LSN
# leaves it out; the copy took it by its name and the run counted it as restored (+1), so the drill's expected 7
# held only in part (runs 19280 and 19289; 136494 the same in 19284 and 19286).
DRILL5_FULL = _sql("FULL/APP_FULL_20261125_180000Z.bak", "full", "2026-11-25 18:00:00",
                   58000001520000001, 58000001540000001, checkpoint_lsn=58000001529600001)
DRILL5_DIFF = _sql("DIFF/APP_DIFF_20261129_200031Z.bak", "diff", "2026-11-29 20:00:32",
                   58000004907200001, 58000004909600001, checkpoint_lsn=58000004907200001,
                   differential_base_lsn=58000001529600001)
DRILL5_LOGS = [_sql("LOG/APP_LOG_20261129_195216Z.trn", "log", "2026-11-29 19:52:17",
                    58000004897600001, 58000004900000001),
               _sql("LOG/APP_LOG_20261129_200649Z.trn", "log", "2026-11-29 20:06:50",
                    58000004900000001, 58000004909600001),
               _sql("LOG/APP_LOG_20261129_202122Z.trn", "log", "2026-11-29 20:21:23",
                    58000004909600001, 58000004912000001),
               _sql("LOG/APP_LOG_20261129_203553Z.trn", "log", "2026-11-29 20:35:54",
                    58000004912000001, 58000004914400001)]


@pytest.mark.parametrize("moment", ["", "2026-11-29 20:30:00"])
def test_drill5_the_planner_never_applies_the_log_that_ends_where_the_diff_ends(monkeypatch, moment):
    applied = _sql_plan(monkeypatch, [DRILL5_FULL, DRILL5_DIFF, *DRILL5_LOGS], point_in_time=moment)
    assert applied == ["APP_FULL_20261125_180000Z.bak", "APP_DIFF_20261129_200031Z.bak",
                       "APP_LOG_20261129_202122Z.trn", "APP_LOG_20261129_203553Z.trn"]


@pytest.mark.parametrize("moment", [None, datetime(2026, 11, 29, 20, 30)])
def test_drill5_the_copy_does_not_take_the_log_that_ends_where_the_diff_ends(moment):
    """What the copy takes is what the run counted as restored. Named after the diff, the log was copied by the
    rule by name; read by LSN from the catalog, it holds nothing past the diff and is not taken."""
    copied = _sql_copy([DRILL5_FULL, DRILL5_DIFF, *DRILL5_LOGS], database="APP", moment=moment)

    assert copied == ["APP/FULL/APP_FULL_20261125_180000Z.bak", "APP/DIFF/APP_DIFF_20261129_200031Z.bak",
                      "APP/LOG/APP_LOG_20261129_202122Z.trn", "APP/LOG/APP_LOG_20261129_203553Z.trn"]


def test_drill5_a_window_copies_the_log_and_the_run_does_not_count_it_restored():
    """A ``window`` copy takes every file of its hours, the log 82519 too - copied, never applied. Its run file
    carries no chain position, and the backup pages count as restored only files that carry one."""
    chain = tuple(_sql_copy([DRILL5_FULL, DRILL5_DIFF, *DRILL5_LOGS], database="APP"))
    window = ["APP/FULL/APP_FULL_20261125_180000Z.bak", "APP/DIFF/APP_DIFF_20261129_200031Z.bak",
              "APP/LOG/APP_LOG_20261129_195216Z.trn", "APP/LOG/APP_LOG_20261129_200649Z.trn",
              "APP/LOG/APP_LOG_20261129_202122Z.trn.age", "APP/LOG/APP_LOG_20261129_203553Z.trn"]

    assert restore_script.chain_positions(window, chain) == [1, 2, None, None, 3, 4]
