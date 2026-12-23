"""What a backup run that died had written is catalogued by its entry's next run - SQL Server, PostgreSQL, Oracle
(2.2, 1.609).

100.250, 2026-12-15 07:47 (+07): the LOG run was running when the worker's container was replaced. SQL Server
finished the five ``.trn`` files and msdb recorded them; the process that would have catalogued them was gone, the
reaper closed its row TIMEOUT, and the 07:52 run catalogued only its own. The catalog's chain had a hole at 07:47:
SALES_BK's 07:33 log ended at LSN 148000006213600001 and no catalogued log began there, so every database's RPO read
from 07:45 on - six hours red, while the files sat on the disk. The operator, the same day: *the next scan must take
in the files already on disk instead of leaving them out - for Oracle, PostgreSQL and SQL Server - with use cases
and test cases that catch it*.

Each test is one situation of the rule in :mod:`dbabrain.backup_restore.adopt`: what a dead run wrote, in its window,
of its types, is catalogued once as its own run with its place in the chain; nothing else is taken, and a folder
another entry was writing to at the time waits or names what it cannot give.
"""
from __future__ import annotations

import base64
import json
import time
from datetime import datetime, timezone

import pytest

from dbabrain.backup_restore import adopt as A
from dbabrain.backup_restore import backup as B
from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.db.job_runs import JobRun
from dbabrain.db.store import DbaBrainStore
from dbabrain.lib import chain_coordinates as coords
from dbabrain.lib.offload import BackupOffload
from dbabrain.lib.run_clock import RunClock
from dbabrain.lib.time_window import TimeWindow
from dbabrain.transport import common_cli

NOW = datetime(2026, 12, 15, 6, 0, tzinfo=timezone.utc)
SQL = "ACME-192-0-2-50"


@pytest.fixture
def world(tmp_path, monkeypatch):
    store = DbaBrainStore(tmp_path / "store.sqlite")
    store.initialize()
    catalog = BackupCatalogStore(tmp_path / "catalog.sqlite")
    catalog.initialize()
    on_disk: dict[str, list[dict]] = {}

    def run(command, request, **_k):
        assert command == "file-checksum", command
        files = on_disk.get(request["folder"], [])
        return {"folder_found": True, "host_folder": request["folder"], "files": files, "truncated": False}

    monkeypatch.setattr(common_cli, "run", run)
    # The source's login, as the inventory would give it: what answers is the run_sql each test hands in.
    from dbabrain.lib.data_sources import request_fill

    monkeypatch.setattr(request_fill, "sql_connection", lambda server_id, **_k: {"server_id": server_id})
    return store, catalog, on_disk


def _job(backup_id, job, *, db_type="sqlserver", script="mssql_backup_database.ps1", folder="D:\\SQLBK_DBOPS",
         level=None, server_id=SQL, offload=None, **env):
    return B.BackupJob(backup_id=backup_id, job=job, db_type=db_type, server_id=server_id, script=script,
                       backup_dir=folder, cleanup_retention=7 * 86400, time_window=TimeWindow(),
                       env={**({"BACKUP_LEVEL": level} if level else {}), **env}, offload=offload)


def _run_row(store, job, status, started, finished=None):
    return store.insert_job_run(JobRun(job_code=job.job_code, level="error" if status == "TIMEOUT" else "logging",
                                       status=status, message=status, started_at=started, finished_at=finished,
                                       metadata={"backup_id": job.backup_id}))


def _file(folder, relative, mtime, size=100, sep="\\"):
    return {"path": folder + sep + relative.replace("/", sep), "sha256": "a" * 64, "size_bytes": size,
            "mtime_utc": mtime}


def _catalogue(catalog, job, job_run_id, started, names_types, *, coordinates=None):
    """A run that reported: its files in the catalog."""
    sep = "\\" if job.db_type == "sqlserver" else "/"
    return catalog.record_backup(
        run={"backup_id": job.backup_id, "job_run_id": job_run_id, "server_id": job.server_id,
             "engine": job.db_type, "started_at": started, "ended_at": started, "status": "DONE"},
        files=[{"backup_id": job.backup_id, "server_id": job.server_id, "engine": job.db_type,
                "file_name": name.rsplit("/", 1)[-1] if job.db_type == "sqlserver" else name, "file_type": kind,
                "file_path": job.backup_dir + sep + name.replace("/", sep), "verdict": "ok", "size_bytes": 9,
                "checksum_after_backup": "b" * 64, **((coordinates or {}).get(name) or {})}
               for name, kind in names_types])


def _adopt(world, item, *, entry_jobs, sharing=(), started_at="2026-12-15T00:52:55Z", now=NOW, run_sql=None,
           read_file=None):
    store, catalog, _disk = world
    return A.adopt_dead_runs(item, entry_jobs=list(entry_jobs), sharing_jobs=list(sharing), store=store,
                             catalog=catalog, host=lambda: {"host": "src"}, container="", started_at=started_at,
                             now=now, secrets=lambda: {}, run_sql=run_sql, read_file=read_file)


def _rows(catalog, backup_run_id):
    return catalog.backup_run_rows(backup_run_id)


# --------------------------------------------------------------------------- #
# SQL Server: the 07:47 log run
# --------------------------------------------------------------------------- #
LOG = _job("ACME_MSSQL_0_2_50_SALES_NONPROD_LOG", "log", level="log",
           offload=BackupOffload(enabled=True, server_id="REPO", folder="/mnt/nas", copy_max_retry=3, scan="new",
                                 delete_source=True, source_share="", source_username="", source_password_ref=""))
FULL = _job("ACME_MSSQL_0_2_50_SALES_NONPROD_FULL", "full", level="full")
DBS = ("SALES_BK", "SALES_UAT")
#: msdb's answer for each log, by its 07:33 / 07:47 / 07:52 stamp: first, last LSN.
LSN = {"003326Z": (147000, 148000), "004726Z": (148000, 149000), "005255Z": (149000, 150000)}


def _msdb(command, request, **_k):
    rows = []
    for path in request["sql_text"].split("IN (", 1)[1].split(")")[0].split(", "):
        path = path.strip()[2:-1]
        stamp = path.rsplit("_", 1)[-1].split(".")[0]
        first, last = LSN[stamp]
        rows.append([path, str(first), str(last), None, None, None])
    return {"rows": rows}


def _log_scene(world, *, placed=False):
    store, catalog, on_disk = world
    before = _run_row(store, LOG, "DONE", "2026-12-15T00:32:53Z", "2026-12-15T00:33:01Z")
    dead = _run_row(store, LOG, "TIMEOUT", "2026-12-15T00:47:24Z", "2026-12-15T00:48:14Z")
    after = _run_row(store, LOG, "DONE", "2026-12-15T00:52:55Z", "2026-12-15T00:53:02Z")
    for run_id, started, stamp in ((before, "2026-12-15T00:32:53Z", "003326Z"),
                                   (after, "2026-12-15T00:52:55Z", "005255Z")):
        names = [f"{db}/LOG/{db}_LOG_20261215_{stamp}.trn" for db in DBS]
        _catalogue(catalog, LOG, run_id, started, [(name, "LOG") for name in names], coordinates={
            name: {"chain_first": str(LSN[stamp][0]), "chain_last": str(LSN[stamp][1])} for name in names}
            if placed else None)
    folder = LOG.backup_dir
    on_disk[folder] = [_file(folder, f"{db}/LOG/{db}_LOG_20261215_{stamp}.trn", f"2026-12-15T00:{minute}Z")
                       for db in DBS for stamp, minute in (("003326Z", "33:30"), ("004726Z", "47:31"),
                                                           ("005255Z", "53:00"))]
    return dead


def test_the_logs_a_dead_run_left_are_catalogued_as_its_run_with_their_lsns(world):
    dead = _log_scene(world)
    answer = _adopt(world, LOG, entry_jobs=[LOG], run_sql=_msdb)

    assert answer["dead"] == 1 and len(answer["adopted"]) == 1
    adopted = answer["adopted"][0]
    assert adopted["job_run_id"] == dead and adopted["files"] == 2
    rows = _rows(world[1], adopted["backup_run_id"])
    assert sorted(r["file_name"] for r in rows) == [f"{db}_LOG_20261215_004726Z.trn" for db in DBS]
    assert {(r["chain_first"], r["chain_last"]) for r in rows} == {("148000", "149000")}
    assert all(r["baseline"] == "backfill" and r["engine_verify"] == "not_run" and r["offload_state"] == "pending"
               and f"job run {dead}" in r["engine_verify_text"] for r in rows)


def test_the_chain_is_whole_again_once_the_dead_runs_logs_are_in(world):
    _log_scene(world, placed=True)
    _adopt(world, LOG, entry_jobs=[LOG], run_sql=_msdb)
    held = sorted(world[1].stored_files(server_id=SQL, file_names=[
        f"SALES_BK_LOG_20261215_{stamp}.trn" for stamp in LSN]).values(), key=lambda r: r["file_name"])
    # 07:33 ends where 07:47 begins, which ends where 07:52 begins: no log missing between them.
    assert [(coords.of(r).first, coords.of(r).last) for r in held] == [LSN[s] for s in sorted(LSN)]


def test_a_dead_run_is_read_once(world):
    _log_scene(world)
    _adopt(world, LOG, entry_jobs=[LOG], run_sql=_msdb)
    again = _adopt(world, LOG, entry_jobs=[LOG], run_sql=_msdb, started_at="2026-12-15T01:07:55Z")
    assert again == {"dead": 0, "adopted": [], "waiting": [], "not_given": []}


def test_a_dead_run_whose_files_are_gone_is_recorded_once_as_nothing_found(world):
    store, catalog, on_disk = world
    dead = _run_row(store, LOG, "TIMEOUT", "2026-12-15T00:47:24Z", "2026-12-15T00:48:14Z")
    on_disk[LOG.backup_dir] = []
    answer = _adopt(world, LOG, entry_jobs=[LOG])
    assert answer["adopted"][0]["files"] == 0 and answer["adopted"][0]["job_run_id"] == dead
    with catalog.connect() as conn:
        run = conn.execute("SELECT status, job_run_id, error_text FROM backup_runs WHERE backup_run_id = ?",
                           (answer["adopted"][0]["backup_run_id"],)).fetchone()
    assert (run["status"], run["job_run_id"]) == ("ERROR", dead)
    assert "nothing it wrote was found" in run["error_text"]
    assert _adopt(world, LOG, entry_jobs=[LOG])["dead"] == 0


def test_only_files_of_its_types_written_in_its_window_and_settled_are_taken(world):
    store, catalog, on_disk = world
    _run_row(store, LOG, "TIMEOUT", "2026-12-15T00:47:24Z", "2026-12-15T00:48:14Z")
    folder = LOG.backup_dir
    on_disk[folder] = [
        _file(folder, "SALES_BK/LOG/SALES_BK_LOG_20261215_004726Z.trn", "2026-12-15T00:47:31Z"),
        # Before its run began: an older file the catalog never held is catalog-backfill's, not this run's.
        _file(folder, "SALES_BK/LOG/SALES_BK_LOG_20261214_120000Z.trn", "2026-12-14T12:00:05Z"),
        # A full in the same folder, in the window: the FULL entry's type, never a log run's.
        _file(folder, "SALES_BK/FULL/SALES_BK_FULL_20261215_004800Z.bak", "2026-12-15T00:48:30Z"),
        # Past its window: the reaping plus the settle time.
        _file(folder, "SALES_BK/LOG/SALES_BK_LOG_20261215_011500Z.trn", "2026-12-15T01:15:00Z")]
    answer = _adopt(world, LOG, entry_jobs=[LOG], started_at="2026-12-15T01:30:00Z",
                    now=datetime(2026, 12, 15, 1, 30, tzinfo=timezone.utc), run_sql=lambda *a, **k: {"rows": []})
    names = [r["file_name"] for r in _rows(catalog, answer["adopted"][0]["backup_run_id"])]
    assert names == ["SALES_BK_LOG_20261215_004726Z.trn"]


def test_a_file_still_settling_is_left_for_a_later_run(world):
    store, catalog, on_disk = world
    _run_row(store, LOG, "TIMEOUT", "2026-12-15T05:55:00Z", "2026-12-15T05:56:00Z")
    on_disk[LOG.backup_dir] = [_file(LOG.backup_dir, "SALES_BK/LOG/SALES_BK_LOG_20261215_055500Z.trn",
                                     "2026-12-15T05:58:00Z")]
    answer = _adopt(world, LOG, entry_jobs=[LOG], started_at="2026-12-15T06:00:00Z")
    # Until 2.7.0.17 the dead run was recorded here as "nothing it wrote was found" - read once, never again: the
    # file it said it left for a later run was lost to every later run.
    assert answer["adopted"] == [] and "1 file(s) of its window written less than" in answer["waiting"][0]
    later = _adopt(world, LOG, entry_jobs=[LOG], started_at="2026-12-15T06:15:00Z",
                   now=datetime(2026, 12, 15, 6, 15, tzinfo=timezone.utc))
    assert later["adopted"][0]["files"] == 1


def test_a_run_that_reported_and_a_dead_run_past_the_retention_are_never_read(world):
    store, catalog, on_disk = world
    _run_row(store, LOG, "DONE", "2026-12-15T00:47:24Z", "2026-12-15T00:48:14Z")
    _run_row(store, LOG, "TIMEOUT", "2026-12-01T00:47:24Z", "2026-12-01T00:48:14Z")
    assert _adopt(world, LOG, entry_jobs=[LOG])["dead"] == 0


def test_another_entry_still_writing_to_the_folder_then_makes_it_wait(world):
    store, catalog, on_disk = world
    diff = _job("ACME_MSSQL_0_2_50_SALES_NONPROD_DIFF", "diff", level="diff")
    full_job = _job("ACME_MSSQL_0_2_50_SALES_NONPROD_FULL2", "full", level="full")
    _run_row(store, full_job, "TIMEOUT", "2026-12-15T00:47:24Z", "2026-12-15T00:48:14Z")
    # The same type (FULL) written by another entry into the same folder, still running over that window.
    other = _job("ACME_MSSQL_0_2_50_SALES_NONPROD_FULL3", "full", level="full")
    _run_row(store, other, "RUNNING", "2026-12-15T00:40:00Z")
    on_disk[full_job.backup_dir] = [_file(full_job.backup_dir, "SALES_BK/FULL/SALES_BK_FULL_20261215_004724Z.bak",
                                          "2026-12-15T00:47:50Z")]
    answer = _adopt(world, full_job, entry_jobs=[full_job], sharing=[diff, other])
    assert answer["adopted"] == [] and "ACME_MSSQL_0_2_50_SALES_NONPROD_FULL3" in answer["waiting"][0]


def test_an_entry_of_other_types_in_the_same_folder_does_not_hold_it_up(world):
    store, catalog, on_disk = world
    dead = _log_scene(world)
    _run_row(store, FULL, "RUNNING", "2026-12-15T00:40:00Z")
    answer = _adopt(world, LOG, entry_jobs=[LOG], sharing=[FULL], run_sql=_msdb)
    assert answer["adopted"][0]["job_run_id"] == dead and answer["adopted"][0]["files"] == 2


# --------------------------------------------------------------------------- #
# PostgreSQL: a base backup and a WAL sweep that died
# --------------------------------------------------------------------------- #
PG_FOLDER = "/var/lib/postgresql/backup/dbops"
PG_DB = _job("PG_DB", "database", db_type="postgresql", script="pg_basebackup_database.sh", folder=PG_FOLDER,
             server_id="PG-5433", level="incr")
PG_WAL = _job("PG_WAL", "wal", db_type="postgresql", script="pg_archive_wal.sh", folder=PG_FOLDER,
              server_id="PG-5433")
MANIFESTS = {"20261214T180000Z_FULL": [{"Timeline": 1, "Start-LSN": "0/2000028", "End-LSN": "0/3000000"}],
             "20261215T004700Z_INCR": [{"Timeline": 1, "Start-LSN": "0/5000028", "End-LSN": "0/6000000"}]}


def _manifest(request):
    directory = request["path"].split("/base/", 1)[1].split("/", 1)[0]
    text = json.dumps({"PostgreSQL-Backup-Manifest-Version": 2, "WAL-Ranges": MANIFESTS[directory]})
    return {"base64": base64.b64encode(text.encode()).decode()}


def test_a_dead_incremental_base_is_catalogued_with_its_manifests_and_its_parents_positions(world):
    store, catalog, on_disk = world
    full_run = _run_row(store, PG_DB, "DONE", "2026-12-14T18:00:00Z", "2026-12-14T18:10:00Z")
    _catalogue(catalog, PG_DB, full_run, "2026-12-14T18:00:00Z",
               [("20261214T180000Z_FULL/base.tar.zst", "FULL_BASE"),
                ("20261214T180000Z_FULL/backup_manifest", "FULL_BASE")])
    dead = _run_row(store, PG_DB, "TIMEOUT", "2026-12-15T00:47:00Z", "2026-12-15T00:49:00Z")
    on_disk[PG_FOLDER] = [_file(PG_FOLDER, f"base/{d}/{f}", t, sep="/") for d, t in (
        ("20261214T180000Z_FULL", "2026-12-14T18:09:00Z"), ("20261215T004700Z_INCR", "2026-12-15T00:48:10Z"))
        for f in ("base.tar.zst", "backup_manifest")]
    answer = _adopt(world, PG_DB, entry_jobs=[PG_DB], read_file=_manifest)
    rows = {r["file_name"]: r for r in _rows(catalog, answer["adopted"][0]["backup_run_id"])}
    assert answer["adopted"][0]["job_run_id"] == dead
    assert set(rows) == {"20261215T004700Z_INCR/base.tar.zst", "20261215T004700Z_INCR/backup_manifest"}
    row = rows["20261215T004700Z_INCR/base.tar.zst"]
    assert row["file_type"] == "INCR_BASE"
    assert (int(row["chain_checkpoint"]), int(row["chain_diff_base"])) == (0x5000028, 0x2000028)


def test_a_base_whose_manifest_cannot_be_read_is_catalogued_with_no_position(world):
    store, catalog, on_disk = world
    _run_row(store, PG_DB, "TIMEOUT", "2026-12-15T00:47:00Z", "2026-12-15T00:49:00Z")
    on_disk[PG_FOLDER] = [_file(PG_FOLDER, f"base/20261215T004700Z_FULL/{f}", "2026-12-15T00:48:10Z", sep="/")
                          for f in ("base.tar.zst", "backup_manifest")]

    def unreadable(_request):
        raise RuntimeError("permission denied")

    answer = _adopt(world, PG_DB, entry_jobs=[PG_DB], read_file=unreadable)
    rows = _rows(catalog, answer["adopted"][0]["backup_run_id"])
    assert len(rows) == 2 and not any(r.get("chain_first") for r in rows)


def test_the_wal_segments_a_dead_sweep_left_are_catalogued_with_their_positions(world):
    store, catalog, on_disk = world
    _run_row(store, PG_WAL, "TIMEOUT", "2026-12-15T00:47:00Z", "2026-12-15T00:48:00Z")
    segment = "000000010000000000000007"
    on_disk[PG_FOLDER] = [_file(PG_FOLDER, f"wal/{segment}", "2026-12-15T00:47:20Z", size=16 << 20, sep="/")]
    answer = _adopt(world, PG_WAL, entry_jobs=[PG_WAL], sharing=[PG_DB])
    rows = _rows(catalog, answer["adopted"][0]["backup_run_id"])
    assert [r["file_name"] for r in rows] == [segment]
    assert int(rows[0]["chain_first"]) == 7 * (16 << 20)


# --------------------------------------------------------------------------- #
# Oracle: an archivelog run that died, and a database and archivelog run that died together
# --------------------------------------------------------------------------- #
ORA_FOLDER = "/u01/app/oracle/dbabrain_backup/PRIDB"
ORA_DB = _job("ORA_DB", "database_full", db_type="oracle", script="oracle_rman_database.sh", folder=ORA_FOLDER,
              server_id="RAC01", level="0", ORACLE_SID="PRIDB")
ORA_ARCH = _job("ORA_ARCH", "archivelog", db_type="oracle", script="oracle_rman_archivelog.sh", folder=ORA_FOLDER,
                server_id="RAC01", ORACLE_SID="PRIDB")


def _rman(command, request, **_k):
    rows = []
    for path in request["sql_text"].split("p.handle IN (", 1)[1].split(")")[0].split(", "):
        path = path.strip()[1:-1]
        if "arch_" in path:
            thread = "2" if path.endswith("t2.bkp") else "1"
            rows.append([path, None, None, None, "900", "1500", "1", "7", thread])
        elif "L0" in path:
            rows.append([path, "1000", None, "7", None, None, None, None, None])
    return {"rows": rows}


def test_a_dead_archivelog_runs_pieces_are_catalogued_with_their_scns_and_threads(world):
    store, catalog, on_disk = world
    _run_row(store, ORA_ARCH, "TIMEOUT", "2026-12-15T00:45:00Z", "2026-12-15T00:46:00Z")
    on_disk[ORA_FOLDER] = [_file(ORA_FOLDER, f"arch_PRIDB_20261215_{t}.bkp", "2026-12-15T00:45:30Z", sep="/")
                           for t in ("t1", "t2")]
    answer = _adopt(world, ORA_ARCH, entry_jobs=[ORA_ARCH], sharing=[ORA_DB], run_sql=_rman)
    rows = _rows(catalog, answer["adopted"][0]["backup_run_id"])
    assert sorted((r["file_type"], r["chain_base"], r["database_name"]) for r in rows) == [
        ("ARCHIVELOG", "1", "PRIDB"), ("ARCHIVELOG", "2", "PRIDB")]


def test_rman_pieces_a_run_wrote_seconds_before_it_died_are_catalogued_by_a_later_run_not_lost(world):
    """RAC01's archivelog run 26064, 2026-12-17 (ORD 531, 2.7.0.17): RMAN wrote thread 2 seq 122 and thread 1 seq 162
    at 03:47:16Z, the container died at 03:48, and the next run began at 03:52 - inside the entry's 600 s settle. It
    recorded "nothing it wrote was found"; RMAN counts the logs backed up, so ``NOT BACKED UP 1 TIMES`` never took
    them again, and the catalog kept a hole from 03:33 to 03:47 for good."""
    store, catalog, on_disk = world
    dead = _run_row(store, ORA_ARCH, "TIMEOUT", "2026-12-17T03:47:05Z", "2026-12-17T03:48:07Z")
    _run_row(store, ORA_ARCH, "DONE", "2026-12-17T03:52:09Z", "2026-12-17T04:05:48Z")
    on_disk[ORA_FOLDER] = [_file(ORA_FOLDER, f"arch_PRIDB_20261217_{t}.bkp", moment, sep="/")
                           for t, moment in (("t2", "2026-12-17T03:47:16Z"), ("t1", "2026-12-17T03:47:17Z"))]

    first = _adopt(world, ORA_ARCH, entry_jobs=[ORA_ARCH], sharing=[ORA_DB], run_sql=_rman,
                   started_at="2026-12-17T03:52:09Z", now=datetime(2026, 12, 17, 3, 52, 9, tzinfo=timezone.utc))
    assert first["adopted"] == [] and f"job run {dead}: 2 file(s)" in first["waiting"][0]
    assert dead not in catalog.job_runs_catalogued([dead]), "left uncatalogued, so a later run reads it"

    later = _adopt(world, ORA_ARCH, entry_jobs=[ORA_ARCH], sharing=[ORA_DB], run_sql=_rman,
                   started_at="2026-12-17T04:06:42Z", now=datetime(2026, 12, 17, 4, 6, 42, tzinfo=timezone.utc))
    adopted = later["adopted"][0]
    assert adopted["job_run_id"] == dead and adopted["files"] == 2
    rows = _rows(catalog, adopted["backup_run_id"])
    assert sorted((r["chain_base"], r["offload_state"]) for r in rows) == [("1", None), ("2", None)]
    assert _adopt(world, ORA_ARCH, entry_jobs=[ORA_ARCH], run_sql=_rman, started_at="2026-12-17T04:21:25Z",
                  now=datetime(2026, 12, 17, 4, 21, 25, tzinfo=timezone.utc))["dead"] == 0


def test_two_entries_dead_in_one_window_give_neither_the_type_both_write(world):
    store, catalog, on_disk = world
    _run_row(store, ORA_DB, "TIMEOUT", "2026-12-15T00:45:00Z", "2026-12-15T00:47:00Z")
    _run_row(store, ORA_ARCH, "TIMEOUT", "2026-12-15T00:45:10Z", "2026-12-15T00:46:00Z")
    on_disk[ORA_FOLDER] = [_file(ORA_FOLDER, "PRIDB_L0_20261215_a.bkp", "2026-12-15T00:46:00Z", sep="/"),
                           _file(ORA_FOLDER, "arch_PRIDB_20261215_t1.bkp", "2026-12-15T00:46:10Z", sep="/")]
    answer = _adopt(world, ORA_DB, entry_jobs=[ORA_DB], sharing=[ORA_ARCH], run_sql=_rman)
    rows = _rows(catalog, answer["adopted"][0]["backup_run_id"])
    assert [r["file_type"] for r in rows] == ["RMAN_L0"]
    assert "ARCHIVELOG" in answer["not_given"][0] and "catalog-backfill" in answer["not_given"][0]


# --------------------------------------------------------------------------- #
# Inside the run
# --------------------------------------------------------------------------- #
def test_each_run_adopts_before_it_backs_up_and_says_it_on_its_row(monkeypatch, tmp_path):
    order = []
    adopted = {**A.nothing_adopted(), "dead": 1}
    monkeypatch.setattr(B, "_adopt_dead_runs", lambda item, **_k: order.append("adopt") or adopted)

    def execute(*_a, **_k):
        order.append("backup")
        raise ValueError("host down")

    monkeypatch.setattr(B, "require_job_stated", lambda _j: None)
    monkeypatch.setattr(B, "resolve_backup_target", lambda *_a, **_k: None)
    monkeypatch.setattr(B, "execute_backup_job", execute)
    outcome = B.run_claimed_backup_job(LOG, log_id=9, clock=RunClock("2026-12-15T00:52:55Z", time.monotonic()),
                                       app_config=None,
                                       config_path=tmp_path / "x.json", store=object(),
                                       catalog=B._UnavailableCatalog("no store"))
    assert order == ["adopt", "backup"]
    assert outcome.metadata["adopted"] == adopted


def test_an_adoption_that_fails_is_said_and_the_backup_runs_as_before(monkeypatch, tmp_path):
    monkeypatch.setattr(B, "load_backup_jobs", lambda _p: (_ for _ in ()).throw(OSError("config unreadable")))
    store = DbaBrainStore(tmp_path / "s.sqlite")
    answer = B._adopt_dead_runs(LOG, config_path=tmp_path / "x.json", store=store, catalog=object(),
                                started_at="2026-12-15T00:52:55Z", data_dir=None, key=None, key_base64=None)
    assert answer == {"dead": 0, "adopted": [], "waiting": [], "not_given": [], "error": "OSError: config unreadable"}


def test_a_dead_run_whose_step_0_opened_its_row_is_written_into_that_row(world):
    """Since 2.5.0 a run's step 0 opens its catalog row ``RUNNING`` before anything reaches the host (item 2.2.0.5).
    A run killed after that is one run with one row: its adoption writes that row whole, never a second beside it."""
    store, catalog, _disk = world
    dead = _log_scene(world)
    opened = catalog.start_backup_run(backup_id=LOG.backup_id, job_run_id=dead, server_id=SQL, engine="sqlserver",
                                      level="log", started_at="2026-12-15T00:47:24Z")
    assert catalog.job_runs_catalogued([dead]) == set(), "an open row is not a written one: the run is still dead"

    answer = _adopt(world, LOG, entry_jobs=[LOG], run_sql=_msdb)

    assert answer["adopted"][0]["backup_run_id"] == opened
    with catalog.connect() as conn:
        rows = conn.execute("SELECT backup_run_id, status, level FROM backup_runs WHERE job_run_id = ?",
                            (dead,)).fetchall()
    assert [(row["backup_run_id"], row["status"], row["level"]) for row in rows] == [(opened, "DONE", "log")]
    assert len(_rows(catalog, opened)) == 2
