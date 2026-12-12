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
* a listing where a file the chain needs gave no LSN plans exactly as before, and the plan line says so.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from conftest import landing_of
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
    """The plan for SALES over a listing that answers as ``list-backup-files`` does: by kind, after / before the
    moments given, the newest of each kind when ``latest``."""
    kinds = {"FULL": "full", "DIFF": "diff", "LOG": "log"}

    def listed(request):
        found = [f for f in files if kinds[f["path"].split("/")[3]] == request["kinds"][0]]
        if request.get("after"):
            found = [f for f in found if f["finished_at"] > request["after"]]
        if request.get("before"):
            found = [f for f in found if f["finished_at"] <= request["before"]]
        found.sort(key=lambda f: f["finished_at"])
        if request.get("latest"):
            found = found[-1:]
        return {"files": found, "newest_finished_at": found[-1]["finished_at"] if found else None}

    monkeypatch.setattr(restore_by_id, "_list_backup_files", listed)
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
        assert found is not None and list(found.logs) == [L] and found.why == ""


def test_a_restore_after_the_log_picks_the_newest_full_and_the_log(monkeypatch):
    steps = _plan(monkeypatch, [A, B, C, L], point_in_time="2026-12-11 02:00:00")

    assert _applied(steps) == ["SALES_FULL_C.bak", "SALES_LOG_L.trn"]
    assert _full_step(steps)["read_by"] == "LSN"
    assert "SALES: full SALES_FULL_C.bak + log SALES_LOG_L.trn (read by LSN)" in restore_by_id._plan_summary(steps)


def test_a_moment_between_two_fulls_starts_from_the_older_one_and_stops_inside_the_log(monkeypatch):
    steps = _plan(monkeypatch, [A, B, C, L], point_in_time="2026-12-06 12:00:00")

    assert _applied(steps) == ["SALES_FULL_A.bak", "SALES_LOG_L.trn"]
    assert [s["request"].get("stopat") for s in steps if s["op"] == "restore-log"] == ["2026-12-06 12:00:00"]


def test_a_gap_in_the_logs_before_the_moment_refuses_the_restore_and_names_the_file_after_it(monkeypatch):
    files = [C, _log("1", "2026-12-10 02:00:00", 7080, 7200), _log("3", "2026-12-10 04:00:00", 7300, 7400)]

    with pytest.raises(restore_by_id.RestoreByIdError,
                       match="SALES: the backup chain is broken - a log backup is missing before SALES_LOG_3.trn: "
                             "it starts at LSN 7300, the chain read by LSN ends at LSN 7200"):
        _plan(monkeypatch, files, point_in_time="2026-12-10 05:00:00")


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
    assert any("the DIFF SALES_DIFF_STRAY.bak is not restored" in w and "LSN 5050" in w for w in warnings)


def test_a_log_copied_twice_is_applied_once(monkeypatch):
    once = _log("1", "2026-12-10 02:00:00", 7080, 7200)
    again = {**once, "path": "/b/SALES/LOG/SALES_LOG_1_copy.trn", "finished_at": "2026-12-10 02:00:01"}

    steps = _plan(monkeypatch, [C, once, again, _log("2", "2026-12-10 03:00:00", 7200, 7300)])

    assert _applied(steps) == ["SALES_FULL_C.bak", "SALES_LOG_1.trn", "SALES_LOG_2.trn"]


def test_a_listing_without_lsns_plans_exactly_as_before(monkeypatch):
    bare = [{k: v for k, v in f.items() if not k.endswith("_lsn")} for f in (A, B, C, L)]

    steps = _plan(monkeypatch, bare, point_in_time="2026-12-11 02:00:00")

    assert _applied(steps) == ["SALES_FULL_C.bak", "SALES_LOG_L.trn"]
    assert _full_step(steps)["read_by"] == "catalog order"
    assert restore_by_id._plan_summary(steps).endswith("(read by catalog order)")


def test_one_log_without_its_lsns_sends_the_whole_chain_back_to_the_order(monkeypatch):
    # By LSN this would be a gap; one file without numbers and the planner reads as before - the header check
    # then judges the chain, as it always did.
    files = [C, _log("1", "2026-12-10 02:00:00", 7080, 7200),
             {"path": "/b/SALES/LOG/SALES_LOG_2.trn", "finished_at": "2026-12-10 03:00:00"}]

    steps = _plan(monkeypatch, files)

    assert _applied(steps) == ["SALES_FULL_C.bak", "SALES_LOG_1.trn", "SALES_LOG_2.trn"]
    assert _full_step(steps)["read_by"] == "catalog order"
