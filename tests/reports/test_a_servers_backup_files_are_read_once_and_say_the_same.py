"""A server's backup files, their copies and their chains are read once - and say what they said before.

2.7.0.40: the pass that builds the server pages took 20 - 24 minutes on the worker. Measured on 2026-12-22, the
largest part a fix could take whole was the backup catalog's: ``server_backup_files`` counted each file's copies
and restores in six subqueries of its own, each reading every run file its server had ever sourced (500 files over
33,000 run files: 8 - 21 seconds a call, 58 calls a build), and a log's chain compared its moment with every file of
its database (18 million comparisons for one server's page). Both are now one pass over the same rows.

A faster reading that counts differently is a wrong page, so these hold the figures, from the catalog's rows to the
section a page embeds: a copy made before its file was catalogued is still the file's (by server and name), another
server's file of the same name is not, each use is counted once, and a log's chain holds exactly the files between
its full and itself. And one answer that was never stable is: two logs that begin at the same LSN after a gap were
told apart by the row's address in memory, so two builds of the same catalog named different files.
"""

from __future__ import annotations

import time

import pytest

from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.lib import chain_coordinates as coords
from dbabrain.lib.run_clock import RunClock
from dbabrain.reports import backup_catalog_sections as sections

SHA = "a" * 64
SERVER, OTHER, TARGET = "ACME-192-0-2-250", "ACME-192-0-2-251", "LAB-192-0-2-40"


@pytest.fixture
def catalog(tmp_path):
    store = BackupCatalogStore(tmp_path / "catalog.sqlite")
    store.initialize()
    return store


def _backup(catalog, name, *, server=SERVER, file_type="FULL", ended="2026-10-29T01:00:00Z"):
    return catalog.record_backup_file(
        server_id=server, database_name="APPDB", engine="sqlserver", file_name=name, file_type=file_type,
        file_path=f"/b/APPDB/{file_type}/{name}", host_path=f"/opt/b/APPDB/{file_type}/{name}",
        checksum_after_backup=SHA, size_bytes=4096, verdict="ok", engine_verify="passed", backup_ended_at=ended)


def _use(catalog, file_id, name, *, source=SERVER, action="restore", phase="done", verdict="copied", applied=True,
         started=None):
    """One run that carried the file: copied, its chain line applied (a restore), the run ended ``phase``.
    ``file_id`` None is a copy made before its backup was catalogued - it names the file by server and name."""
    run = catalog.start_restore_run(action=action, source_server_id=source, target_server_id=TARGET,
                                    copy_max_retry=3, restore_id="APPDB_TO_LAB",
                                    **({"clock": RunClock(started, time.monotonic())} if started else {}))
    catalog.add_run_file(restore_run_id=run, file_id=file_id, source_server_id=source, target_server_id=TARGET,
                         file_name=name, file_type="FULL", source_path=f"/b/{name}", target_path=f"/t/{name}",
                         copy_max_retry=3, checksum_after_backup=SHA, checksum_source_before_copy=SHA,
                         size_source_bytes=4096, verdict="copying", chain_position=1 if applied else None)
    if applied and action == "restore":
        catalog.plan_chain(run, [{"source_server_id": source, "target_server_id": TARGET, "database_name": "APPDB",
                                  "restored_as": "APPDB", "step": "restore-full", "file_id": file_id,
                                  "file_name": name, "file_path": f"/t/{name}"}])
        catalog.set_chain_step(run, [1], result="applied")
    catalog.set_run_file(catalog.run_files(run)[0]["run_file_id"], verdict=verdict, copy_attempts=1,
                         checksum_target_after_copy=SHA)
    catalog.set_restore_run(run, phase=phase, end=True)
    return run


def _counts(row: dict) -> tuple[int, int, int, int]:
    return (row["used_count"], row["restored_ok_count"], row["restore_done_count"], row["restore_fail_count"])


# --------------------------------------------------------------------------- #
# The files and their copies - from the catalog's rows to the section a page embeds
# --------------------------------------------------------------------------- #
def test_a_copy_made_before_its_file_was_catalogued_is_counted_with_the_files_own(catalog):
    """UC-081-TC99: two restores carried the file - one naming it by ``file_id``, one (older) by server and name.
    Both are the file's, each once: used twice, restored OK twice."""
    file_id = _backup(catalog, "APPDB_FULL_1.bak")
    _use(catalog, None, "APPDB_FULL_1.bak", started="2026-10-29T02:00:00Z")
    _use(catalog, file_id, "APPDB_FULL_1.bak", started="2026-10-29T03:00:00Z")

    [row] = catalog.server_backup_files(SERVER)

    assert _counts(row) == (2, 2, 2, 0)
    assert row["last_restored_to"] == TARGET and row["last_restored_ok_at"]
    section = sections.build_files([row], catalog.server_restore_files(SERVER), server_id=SERVER)
    [shown] = [f for f in section["files"] if f["kind"] == "backup"]
    assert shown["name"] == "APPDB_FULL_1.bak" and shown["restoredOk"] == 2, shown


def test_another_servers_file_of_the_same_name_is_not_this_files_copy(catalog):
    """UC-081-TC100: a copy that names no ``file_id`` belongs to the file of ITS source server and name - never to
    a file of the same name another server wrote."""
    _backup(catalog, "APPDB_FULL_1.bak")
    _backup(catalog, "APPDB_FULL_1.bak", server=OTHER)
    _use(catalog, None, "APPDB_FULL_1.bak", source=OTHER)

    [mine] = catalog.server_backup_files(SERVER)
    [theirs] = catalog.server_backup_files(OTHER)

    assert _counts(mine) == (0, 0, 0, 0) and mine["last_restored_to"] is None and mine["last_restored_ok_at"] is None
    assert _counts(theirs) == (1, 1, 1, 0)


def test_each_kind_of_use_is_counted_where_it_was_and_a_file_never_used_reads_zero(catalog):
    """UC-081-TC101: an offload is no use; a copy-only run is a use that restores nothing; a restore that failed is
    a fail; a file no run carried reads 0 everywhere - a number, never an empty cell."""
    used = _backup(catalog, "APPDB_FULL_1.bak", ended="2026-10-29T01:00:00Z")
    _backup(catalog, "APPDB_FULL_2.bak", ended="2026-10-30T01:00:00Z")
    _use(catalog, used, "APPDB_FULL_1.bak", action="offload", applied=False, started="2026-10-29T02:00:00Z")
    _use(catalog, used, "APPDB_FULL_1.bak", action="copy_only", applied=False, started="2026-10-29T03:00:00Z")
    _use(catalog, used, "APPDB_FULL_1.bak", phase="error", started="2026-10-29T04:00:00Z")
    _use(catalog, used, "APPDB_FULL_1.bak", started="2026-10-29T05:00:00Z")

    newest, older = catalog.server_backup_files(SERVER)

    assert (newest["file_name"], _counts(newest)) == ("APPDB_FULL_2.bak", (0, 0, 0, 0))
    assert (older["file_name"], _counts(older)) == ("APPDB_FULL_1.bak", (3, 1, 1, 1))
    assert [r["file_name"] for r in catalog.server_backup_files(SERVER, limit=1)] == ["APPDB_FULL_2.bak"]


# --------------------------------------------------------------------------- #
# A log's chain - the files between its full and itself
# --------------------------------------------------------------------------- #
def _row(file_id: int, kind: str, at: str, *, database: str = "SALES", name: str | None = None, **chain) -> dict:
    return {"file_id": file_id, "server_id": "S1", "database_name": database, "engine": "sqlserver",
            "file_type": kind, "file_name": name or f"{database}_{kind}_{file_id}", "ended_at": at, "verdict": "ok",
            "state": "present", "on_disk": 1, "source_deleted_at": None, "pruned_by": None,
            "offload_state": "verified", "offload_server_id": "REPO", "offload_verified_at": at,
            **{f"chain_{key}": str(value) for key, value in chain.items()}}


def _week() -> list[dict]:
    """Two fulls of one database a day apart, a log every hour chained by LSN across both, and another database's
    files at the same moments - the rows ``chain_rows`` answers for a server."""
    rows = [_row(1, "FULL", "2026-12-09T00:30:00Z", first=1000, last=1010, checkpoint=1005),
            _row(2, "FULL", "2026-12-10T00:30:00Z", first=3400, last=3410, checkpoint=3405)]
    for hour in range(48):
        day, clock = divmod(hour, 24)
        at = f"2026-12-{9 + day:02d}T{clock:02d}:45:00Z"
        rows.append(_row(100 + hour, "LOG", at, first=1000 + hour * 100, last=1100 + hour * 100))
        rows.append(_row(500 + hour, "LOG", at, database="HR", first=1, last=2))
    return sorted(rows, key=lambda r: (r["ended_at"], r["file_id"]))


def test_a_logs_chain_is_its_newest_full_and_the_logs_after_it_up_to_itself():
    """UC-081-TC102: the last log of the second day - its chain starts at the second full, holds the logs from the
    one carrying that full's LSN to itself, none of the first day's, none of another database's."""
    rows = _week()
    last = next(r for r in rows if r["file_id"] == 147)

    chain = sections.build_chains([last], rows)[147]

    assert chain["full"]["name"] == "SALES_FULL_2" and chain["complete"] and chain["broken"] == ""
    assert chain["logs"] == {"count": 24, "from": "2026-12-10T00:45:00Z", "to": "2026-12-10T23:45:00Z",
                             "onRepository": 24, "onServer": 24}


def test_every_log_of_a_page_reads_the_chain_it_would_read_alone():
    """UC-081-TC103: a page of many logs works the database's candidates out once; each log's chain is the one it
    has when it is the only row asked for - the first of a day, the last, and one before any full (no chain)."""
    rows = _week()
    logs = [r for r in rows if r["file_type"] == "LOG" and r["database_name"] == "SALES"]

    together = sections.build_chains(logs, rows)

    assert len(together) == 48
    for log in logs:
        assert together[log["file_id"]] == sections.build_chains([log], rows)[log["file_id"]], log["file_name"]
    assert together[100]["full"]["name"] == "SALES_FULL_1" and together[100]["logs"]["count"] == 1
    assert together[123]["logs"]["count"] == 24 and together[124]["full"]["name"] == "SALES_FULL_2"


def test_a_page_row_that_is_not_among_the_chain_rows_is_still_the_end_of_its_own_chain():
    """UC-081-TC104: the page's row is the catalog's newest, read after the chain rows were - it is added to its
    candidates once, and ends its chain."""
    rows = _week()
    newest = _row(900, "LOG", "2026-12-11T00:45:00Z", first=5800, last=5900)

    chain = sections.build_chains([newest], rows)[900]

    assert chain["complete"] and chain["logs"]["count"] == 25 and chain["logs"]["to"] == "2026-12-11T00:45:00Z"


# --------------------------------------------------------------------------- #
# The file named after a gap is the same on every build
# --------------------------------------------------------------------------- #
def test_two_logs_beginning_at_the_same_lsn_after_a_gap_are_named_the_same_on_every_build():
    """UC-081-TC105 (the case that failed, seen on a production catalog on 2026-12-22: 47 chains of one server
    named another file from one build to the next): the first of them as the logs are listed, whatever rows the
    process holds where in memory."""
    full = ({"name": "FULL"}, coords.Coordinates(first=1000, last=1010, checkpoint=1005))
    early = {"name": "LOG_183041"}
    late = {"name": "LOG_184521"}
    asked = {"name": "LOG_190000"}

    def named(first: dict, second: dict) -> str:
        logs = [(first, coords.Coordinates(first=2000, last=2100), True),
                (second, coords.Coordinates(first=2000, last=2200), True),
                (asked, coords.Coordinates(first=2200, last=2300), True)]
        found = coords.restore_set("sqlserver", full, [], logs, cumulative=True, through=lambda item: item is asked)
        assert not found.reached and found.why == "none", found
        return found.stopped["name"]

    # The two rows change places in memory between the builds; the list's order is what stays.
    assert named(early, late) == "LOG_183041"
    assert named(dict(early), dict(late)) == "LOG_183041"
    assert named(late, early) == "LOG_184521"
