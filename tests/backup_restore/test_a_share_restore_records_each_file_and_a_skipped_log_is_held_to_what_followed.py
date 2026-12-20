"""A share-driven restore records each file it applies, and a log it passes over is held to what followed (0.39.0, 1.367).

The operator, 2026-11-13: *dbabrain must keep the full chain of files a restore used, so it can be
shown which file went into which restore*. The restore from the repository has written
``restore_chain_files`` since 1.367; the share-driven SQL Server path - full, diff and each log applied
by ``sqlcmd`` from a share - wrote nothing. It does now, one row per file on the copy's run, each
``planned`` before its database's first RESTORE and then ``applied``, ``skipped`` or ``failed``.

**Skipped**, a result of its own (the operator chose it, 2026-11-14, over recording such a log as
``failed`` - a restore that worked would show a failed file every night and teach its reader to look
past one - or as ``planned``, which reads as never reached). SQL Server refuses two kinds of log the
restore passes over:

- **Msg 4326** - the log ends before the database's restore point (a log taken the same minute as,
  just before, the full). It holds nothing the database needs: ``skipped`` with that reason.
- **Msg 4305** - the log begins AFTER the restore point. Either the file is out of the chain - a later
  log then goes in, and it is ``skipped`` - or a log is MISSING before it.

**The defect read on the way.** Every 4305 was passed over and the database came out SUCCESS as long
as one log had gone in. Behind a real gap every later log is 4305 too: all passed over, the database
recovered at the gap - hours short of what was asked - and the run said done. The chain check before
the restore catches a gap only when it can read the backups' headers; when it cannot it says *not
judged* and the restore goes on. Now a 4305 after which no later log goes in fails the database,
naming the log - and its row, and those after it, say ``failed``.
"""

from __future__ import annotations

import sqlite3

import pytest


from dbabrain.db import backup_catalog
from dbabrain.db.backup_catalog import BackupCatalogStore

TOO_EARLY = ("Msg 4326, Level 16, State 1. The log in this backup set terminates at LSN 90, "
             "which is too early to apply to the database.")


@pytest.fixture
def catalog(tmp_path):
    store = BackupCatalogStore(tmp_path / "catalog.sqlite")
    store.initialize()
    return store


def _run(catalog):
    return catalog.start_restore_run(action="restore", restore_id="SHARE", source_server_id="SRC",
                                     target_server_id="TGT", copy_max_retry=3)


def _row(name, step="restore-log"):
    return {"source_server_id": "SRC", "target_server_id": "TGT", "database_name": "APP", "restored_as": "APP",
            "step": step, "file_name": name, "file_path": f"E:\\SQLBK_IMPORT\\APP\\{name}"}


# --------------------------------------------------------------------------- #
# The catalog: skipped is a result, and a run's chain grows database by database
# --------------------------------------------------------------------------- #
def test_skipped_is_a_result_and_keeps_its_reason_with_no_applied_time(catalog):
    run = _run(catalog)
    catalog.plan_chain(run, [_row("APP_FULL.bak", "restore-full"), _row("APP_LOG_1.trn")])

    catalog.set_chain_step(run, [2], result="skipped", error_text="Msg 4326: ends before the restore point")

    row = catalog.chain_of(run)[1]
    assert (row["result"], row["error_text"], row["applied_at"]) == (
        "skipped", "Msg 4326: ends before the restore point", None)


def test_the_store_itself_refuses_a_result_outside_the_list_by_a_check_of_ours(catalog):
    run = _run(catalog)
    catalog.plan_chain(run, [_row("APP_LOG_1.trn")])

    with sqlite3.connect(catalog.sqlite_path) as conn:
        with pytest.raises(sqlite3.IntegrityError, match="ck_restore_chain_files_result"):
            conn.execute("UPDATE restore_chain_files SET result = 'ignored'")


def test_the_live_stores_column_check_is_replaced_by_the_named_one_listing_skipped():
    """The live store (PostgreSQL) holds the table with version 8's column CHECK, named by PostgreSQL:
    the migration drops it and adds ours with today's list - the way ``offload`` joined the run actions."""
    assert ("restore_chain_files", "result", backup_catalog.CHAIN_RESULTS) in backup_catalog.WIDENED_CHECKS
    assert backup_catalog.CATALOG_SCHEMA_VERSION >= 9, "version 9 brought the named check; a later one keeps it"
    assert "'skipped'" in backup_catalog._named_check("restore_chain_files", "result", backup_catalog.CHAIN_RESULTS)


def test_a_runs_chain_grows_one_database_after_another_in_order(catalog):
    run = _run(catalog)

    first = catalog.append_chain(run, [_row("APP_FULL.bak", "restore-full"), _row("APP_LOG_1.trn")])
    second = catalog.append_chain(run, [{**_row("HR_FULL.bak", "restore-full"), "database_name": "HR"}])

    assert (first, second) == ([1, 2], [3])
    assert [(row["position"], row["file_name"], row["result"]) for row in catalog.chain_of(run)] == [
        (1, "APP_FULL.bak", "planned"), (2, "APP_LOG_1.trn", "planned"), (3, "HR_FULL.bak", "planned")]

