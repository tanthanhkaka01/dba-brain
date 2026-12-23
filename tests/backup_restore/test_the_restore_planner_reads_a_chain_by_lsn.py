"""The SQL Server restore planner reads a database's chain by its backups' LSNs where every file carries them (2.1.0, 1.571).

The operator, 2026-12-11 (translated): full A 7 days ago, full B 2 days ago, full C 1 day ago, no log backup for 7
days, then log L - *a full never breaks or truncates the log chain, so L applies after A, after B and after C*. The
restore page read it so in 1.570; he then asked that the backup page's file chains and the restore planner itself
read chains by the same numbers. The planner chose by the order the backups finished: the newest full, the newest
diff after it, every log after that - and a diff that names another full, or a log copied twice, was then refused by
the header check as a broken chain although the files held a good one.

What it must do now, and what it must never do:

* read by LSN: the newest full at or before the moment, the diff that names it, the logs walked from it while each
  begins where the one before ended - the same rule as the pages (``lib.chain_coordinates.restore_set``);
* a gap before the moment (or before the newest log, to the latest) refuses the restore naming the file after it -
  never a restore quietly stopped short of what was asked;
* a diff of another full is passed over and said, never applied;
* a listing where a file the chain needs gave no LSN refuses the restore by name (2.2.0, 1.592) - it used to plan
  by the order the backups finished, and the operator ruled that out: *never a fallback in dbabrain* (2026-12-14);
* since 2.5.0.1 the shared reading has no order rule left to fall back to (the operator, 2026-12-18: *read by LSN
  only*): every file handed that carries no number its place needs is named in ``RestoreSet.unplaced``.

Since 2.7.0.11 (restore run 23953; the operator, 2026-12-21: *one procedure chooses the chain and the next file*) the
planner no longer reads a chain at all: it applies the line ``position_chain.choose`` reads from the catalog - the copy's
own choice. Here the catalog holds what each test stages (``conftest._staged_catalog_rows``), so the rules above are
the choice's: a backup with no LSN in the catalog is left out of the line and named, as the copy has always done, and
refused only where nothing can be placed (no full); a moment outside what the backups restore to is refused, saying
the range. A staged header that does not confirm the catalog's LSNs refuses the restore (the planner's own check,
``test_a_sql_server_restore_applies_the_chain_the_copy_chose_by_lsn``).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from conftest import landing_of, listing_of
from dbabrain.backup_restore import restore_by_id
from dbabrain.lib import chain_coordinates as coords

A = {"path": "/b/SALES/FULL/SALES_FULL_A.bak", "finished_at": "2026-12-04 01:00:00",
     "first_lsn": "1000", "last_lsn": "1100", "checkpoint_lsn": "1050"}
B = {"path": "/b/SALES/FULL/SALES_FULL_B.bak", "finished_at": "2026-12-09 01:00:00",
     "first_lsn": "5000", "last_lsn": "5100", "checkpoint_lsn": "5050"}
C = {"path": "/b/SALES/FULL/SALES_FULL_C.bak", "finished_at": "2026-12-10 01:00:00",
     "first_lsn": "7000", "last_lsn": "7100", "checkpoint_lsn": "7050"}
# One log after 7 days without one: it starts before A's end and ends after C's - it holds all three.
L = {"path": "/b/SALES/LOG/SALES_LOG_L.trn", "finished_at": "2026-12-11 01:00:00",
     "first_lsn": "900", "last_lsn": "9000"}


def _log(name: str, at: str, first: int, last: int) -> dict:
    return {"path": f"/b/SALES/LOG/SALES_LOG_{name}.trn", "finished_at": at,
            "first_lsn": str(first), "last_lsn": str(last)}


def _diff(name: str, at: str, *, base: int, first: int, last: int) -> dict:
    return {"path": f"/b/SALES/DIFF/SALES_DIFF_{name}.bak", "finished_at": at, "first_lsn": str(first),
            "last_lsn": str(last), "checkpoint_lsn": str(first + 10), "differential_base_lsn": str(base)}


def _plan(monkeypatch, files: list[dict], *, point_in_time: str = "") -> list[dict]:
    """The plan for SALES over a listing that answers as ``list-backup-files`` does."""
    kinds = {"FULL": "full", "DIFF": "diff", "LOG": "log"}

    by_kind = {kind: [f for f in files if kinds[f["path"].split("/")[3]] == kind] for kind in kinds.values()}
    monkeypatch.setattr(restore_by_id, "_list_backup_files", listing_of(by_kind, database="SALES"))
    monkeypatch.setattr(restore_by_id, "_visible_dir", lambda job: "/b")
    monkeypatch.setattr(restore_by_id, "_sqlserver_port", lambda job, data_dir=None: 1433)
    job = SimpleNamespace(restore_id="SALES_DRILL", env={"MSSQL_USER": "dba"}, landing=landing_of("SALES"),
                          env_secrets={}, overwrite_existing=False, checkdb_timeout_seconds=600, checkdb_jobs=1)
    return restore_by_id._plan_sqlserver(job, {}, point_in_time=point_in_time, host={"host": "192.0.2.40"},
                                         data_dir=None)


def _applied(steps: list[dict]) -> list[str]:
    return [step["request"]["backup_path"].rsplit("/", 1)[-1] for step in steps
            if step["op"] in ("restore-full", "restore-diff", "restore-log")]


def _full_step(steps: list[dict]) -> dict:
    return next(step for step in steps if step["op"] == "restore-full")


def test_one_log_after_three_fulls_restores_from_any_of_them():
    """The shared rule itself: L holds A's, B's and C's last LSN, so each is a full a restore can start from."""
    log = [(L, coords.Coordinates(first=900, last=9000), True)]
    for full in (A, B, C):
        found = coords.restore_set("sqlserver", (full, restore_by_id._lsns(full)), [], log, cumulative=True)
        assert list(found.logs) == [L] and found.why == "" and found.unplaced == ()


def test_a_restore_after_the_log_picks_the_newest_full_and_the_log(monkeypatch):
    # At the end of L itself: the newest moment the backups restore to (a moment after it is refused, saying the range).
    steps = _plan(monkeypatch, [A, B, C, L], point_in_time="2026-12-11 01:00:00")

    assert _applied(steps) == ["SALES_FULL_C.bak", "SALES_LOG_L.trn"]
    assert _full_step(steps)["read_by"] == "LSN"
    assert "SALES: full SALES_FULL_C.bak + log SALES_LOG_L.trn (read by LSN)" in restore_by_id._plan_summary(steps)


def test_a_moment_between_two_fulls_starts_from_the_older_one_and_stops_inside_the_log(monkeypatch):
    steps = _plan(monkeypatch, [A, B, C, L], point_in_time="2026-12-06 12:00:00")

    assert _applied(steps) == ["SALES_FULL_A.bak", "SALES_LOG_L.trn"]
    assert [s["request"].get("stopat") for s in steps if s["op"] == "restore-log"] == ["2026-12-06 12:00:00"]


def test_a_gap_in_the_logs_before_the_moment_refuses_the_restore_and_names_the_file_after_it(monkeypatch):
    files = [C, _log("1", "2026-12-10 02:00:00", 7080, 7200), _log("3", "2026-12-10 04:00:00", 7300, 7400)]

    # The logs stop at the hole: a moment past it is outside what the backups restore to, and the range says so.
    with pytest.raises(restore_by_id.RestoreByIdError,
                       match="SALES: 2026-12-10 05:00:00 UTC is outside what the valid backups restore to - from "
                             "2026-12-10 01:00:00 to 2026-12-10 02:00:00 UTC"):
        _plan(monkeypatch, files, point_in_time="2026-12-10 05:00:00")
    # To the newest, the hole itself is named, with the file after it.
    with pytest.raises(restore_by_id.RestoreByIdError,
                       match=r"SALES: the logs have a hole after SALES_LOG_1.trn - the next one begins later "
                             r"\(SALES_LOG_3.trn\)"):
        _plan(monkeypatch, files)


def test_a_gap_after_the_moment_does_not_matter(monkeypatch):
    files = [C, _log("1", "2026-12-10 02:00:00", 7080, 7200), _log("3", "2026-12-10 04:00:00", 7300, 7400)]

    steps = _plan(monkeypatch, files, point_in_time="2026-12-10 01:30:00")

    assert _applied(steps) == ["SALES_FULL_C.bak", "SALES_LOG_1.trn"]


def test_a_diff_of_another_full_is_passed_over_and_said(monkeypatch):
    # The newest diff names B's checkpoint: onto C it restores nothing. C's own diff is older.
    own = _diff("OWN", "2026-12-10 06:00:00", base=7050, first=7500, last=7600)
    stray = _diff("STRAY", "2026-12-10 08:00:00", base=5050, first=7800, last=7900)
    logs = [_log("1", "2026-12-10 03:00:00", 7080, 7550), _log("2", "2026-12-10 07:00:00", 7550, 7850),
            _log("3", "2026-12-10 09:00:00", 7850, 8000)]

    steps = _plan(monkeypatch, [B, C, own, stray, *logs])

    assert _applied(steps) == ["SALES_FULL_C.bak", "SALES_DIFF_OWN.bak", "SALES_LOG_2.trn", "SALES_LOG_3.trn"]
    warnings = [s["warning"] for s in steps if s["op"] == "warning"]
    assert "SALES: SALES_DIFF_STRAY.bak left out: it names a base (LSN 5050) that is not this chain's (read by LSN)" \
        in warnings


def test_a_log_copied_twice_is_applied_once(monkeypatch):
    once = _log("1", "2026-12-10 02:00:00", 7080, 7200)
    again = {**once, "path": "/b/SALES/LOG/SALES_LOG_1_copy.trn", "finished_at": "2026-12-10 02:00:01"}

    steps = _plan(monkeypatch, [C, once, again, _log("2", "2026-12-10 03:00:00", 7200, 7300)])

    assert _applied(steps) == ["SALES_FULL_C.bak", "SALES_LOG_1.trn", "SALES_LOG_2.trn"]


def test_a_full_without_its_checkpoint_lsn_refuses_the_restore_by_name(monkeypatch):
    bare = [{k: v for k, v in f.items() if not k.endswith("_lsn")} for f in (A, B, C, L)]

    with pytest.raises(restore_by_id.RestoreByIdError) as refused:
        _plan(monkeypatch, bare, point_in_time="2026-12-11 02:00:00")

    said = str(refused.value)
    assert "SALES: no full backup with its LSN in the catalog" in said and "SALES_FULL_C.bak" in said
    assert "catalog-chain-coordinates fills them" in said and "Nothing was copied" in said


def test_one_log_without_its_lsns_in_the_catalog_is_left_out_and_named(monkeypatch):
    # Never placed by the order it finished in: the logs stop where the numbers stop, and the plan names it - the
    # choice's rule, the copy's since 1.605 (whether to refuse instead is the operator's open question, 2.7.0.11).
    files = [C, _log("1", "2026-12-10 02:00:00", 7080, 7200),
             {"path": "/b/SALES/LOG/SALES_LOG_2.trn", "finished_at": "2026-12-10 03:00:00"}]

    steps = _plan(monkeypatch, files)

    assert _applied(steps) == ["SALES_FULL_C.bak", "SALES_LOG_1.trn"]
    assert any("with no position in the catalog left out (SALES_LOG_2.trn)" in s["warning"]
               for s in steps if s["op"] == "warning")


def test_the_newest_full_is_the_newest_checkpoint_not_the_last_to_finish(monkeypatch):
    # A full that finished last but whose checkpoint is older (a long backup started before another): the
    # chain is the newer checkpoint's.
    late = {**A, "path": "/b/SALES/FULL/SALES_FULL_LATE.bak", "finished_at": "2026-12-10 23:00:00"}

    steps = _plan(monkeypatch, [late, C, L])

    assert _applied(steps)[0] == "SALES_FULL_C.bak"


def _refusal(monkeypatch, files, **kwargs) -> str:
    with pytest.raises(restore_by_id.RestoreByIdError) as refused:
        _plan(monkeypatch, files, **kwargs)
    return str(refused.value)


def test_a_full_with_no_last_lsn_refuses_the_restore_by_name(monkeypatch):
    # Its checkpoint chose it, but no log can be placed after a full whose end is not known - never one by its time.
    bare = {k: v for k, v in C.items() if k != "last_lsn"}

    said = _refusal(monkeypatch, [bare, L], point_in_time="2026-12-11 01:00:00")

    assert "SALES: no full backup with its LSN in the catalog - 1 backup(s) with no position in the catalog left out " \
           "(SALES_FULL_C.bak)" in said


def test_a_log_with_no_lsn_after_the_moment_is_left_out_and_named(monkeypatch):
    # The moment is met by LOG_1; the log after it has no LSN in the catalog: never placed by the order it finished
    # in - left out and named on the plan, as the copy says it.
    files = [C, _log("1", "2026-12-10 02:00:00", 7080, 7200), _log("2", "2026-12-10 03:00:00", 7200, 7300),
             {"path": "/b/SALES/LOG/SALES_LOG_3.trn", "finished_at": "2026-12-10 04:00:00"}]

    steps = _plan(monkeypatch, files, point_in_time="2026-12-10 01:30:00")

    assert _applied(steps) == ["SALES_FULL_C.bak", "SALES_LOG_1.trn"]
    assert any("left out (SALES_LOG_3.trn)" in s["warning"] for s in steps if s["op"] == "warning")


def test_a_diff_that_names_no_base_is_left_out_and_named(monkeypatch):
    bare = {k: v for k, v in _diff("BARE", "2026-12-10 06:00:00", base=7050, first=7500, last=7600).items()
            if k != "differential_base_lsn"}

    steps = _plan(monkeypatch, [C, bare, _log("1", "2026-12-10 07:00:00", 7080, 7700)])

    assert _applied(steps) == ["SALES_FULL_C.bak", "SALES_LOG_1.trn"]
    assert any("left out (SALES_DIFF_BARE.bak)" in s["warning"] for s in steps if s["op"] == "warning")
