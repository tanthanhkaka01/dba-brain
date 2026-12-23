"""The SQL Server restore planner restores a database idle after its base from the base alone, and says why.

The live case of 2026-12-18 (ACME-192-0-2-53, database RPA): a differential at 20:28Z ending at LSN
76000000527000001, the log of 20:43 ending there too, then a log every 15 minutes beginning and ending there - the
database wrote nothing. No log holds the diff's last LSN, and each log ending at it is "too early to apply" (drill 5,
2.2.0, 1.592); but each shows nothing was written after the diff until it was taken (``chain_coordinates.still``).

So a moment in that span - or the newest, while every log after the base is still - is the full and the diff
WITH RECOVERY, no log applied and no STOPAT, the plan line saying why no log is applied. A moment after the first
log holding the point goes on as before (that log, with STOPAT); a log going past the point while none holds it still
refuses the restore.

A moment after the last log applied but up to the newest still log is in a backup: nothing was written in between,
so no STOPAT and no warning. Since 2.7.0.11 the chain is the one choice's (``position_chain``), the planner applies
it: a moment past the newest still log is outside what the backups restore to and is refused, saying the range.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from conftest import landing_of, listing_of
from dbabrain.backup_restore import restore_by_id

POINT = 76000000527000001
FULL = {"path": "/b/RPA/FULL/RPA_FULL.bak", "finished_at": "2026-12-17 12:00:00", "first_lsn": "76000000500000001",
        "last_lsn": "76000000500200001", "checkpoint_lsn": "76000000500100001"}
DIFF = {"path": "/b/RPA/DIFF/RPA_DIFF.bak", "finished_at": "2026-12-17 20:28:54", "first_lsn": "76000000526800001",
        "last_lsn": str(POINT), "checkpoint_lsn": "76000000526800001", "differential_base_lsn": "76000000500100001"}


def _log(at: str, first: int, last: int) -> dict:
    return {"path": f"/b/RPA/LOG/RPA_LOG_{at[-8:].replace(':', '')}.trn", "finished_at": at,
            "first_lsn": str(first), "last_lsn": str(last)}


STILL = [_log("2026-12-17 20:43:00", 76000000526800001, POINT), _log("2026-12-17 20:58:00", POINT, POINT),
         _log("2026-12-17 23:58:00", POINT, POINT)]
HOLDER = _log("2026-12-18 00:02:00", POINT, POINT + 500000)


def _plan(monkeypatch, files: list[dict], *, point_in_time: str = "") -> list[dict]:
    kinds = {"FULL": "full", "DIFF": "diff", "LOG": "log"}

    by_kind = {kind: [f for f in files if kinds[f["path"].split("/")[3]] == kind] for kind in kinds.values()}
    monkeypatch.setattr(restore_by_id, "_list_backup_files", listing_of(by_kind, database="RPA"))
    monkeypatch.setattr(restore_by_id, "_visible_dir", lambda job: "/b")
    monkeypatch.setattr(restore_by_id, "_sqlserver_port", lambda job, data_dir=None: 1433)
    job = SimpleNamespace(restore_id="RPA_DRILL", env={"MSSQL_USER": "dba"}, landing=landing_of("RPA"),
                          env_secrets={}, overwrite_existing=False, checkdb_timeout_seconds=600, checkdb_jobs=1)
    return restore_by_id._plan_sqlserver(job, {}, point_in_time=point_in_time, host={"host": "192.0.2.40"},
                                         data_dir=None)


def _restores(steps: list[dict]) -> list[tuple[str, bool, str]]:
    return [(step["request"]["backup_path"].rsplit("/", 1)[-1], step["request"]["with_recovery"],
             step["request"].get("stopat", "")) for step in steps
            if step["op"] in ("restore-full", "restore-diff", "restore-log")]


def test_the_newest_of_an_idle_database_is_the_full_and_the_diff_with_recovery_and_no_log(monkeypatch):
    steps = _plan(monkeypatch, [FULL, DIFF, *STILL])

    assert _restores(steps) == [("RPA_FULL.bak", False, ""), ("RPA_DIFF.bak", True, "")]


def test_the_plan_says_why_no_log_is_applied(monkeypatch):
    steps = _plan(monkeypatch, [FULL, DIFF, *STILL])

    assert ("RPA: full RPA_FULL.bak + diff RPA_DIFF.bak (read by LSN - no log applied: the 3 log backup(s) after "
            "RPA_DIFF.bak end at its LSN 76000000527000001 - nothing was written after it until 2026-12-17 23:58:00)"
            ) in restore_by_id._plan_summary(steps)


def test_a_moment_in_the_still_span_is_the_base_alone_though_a_log_holds_the_point_later(monkeypatch):
    steps = _plan(monkeypatch, [FULL, DIFF, *STILL, HOLDER], point_in_time="2026-12-17 22:00:00")

    assert _restores(steps) == [("RPA_FULL.bak", False, ""), ("RPA_DIFF.bak", True, "")]


def test_a_moment_after_the_still_span_applies_the_log_holding_the_point_to_the_moment(monkeypatch):
    steps = _plan(monkeypatch, [FULL, DIFF, *STILL, HOLDER], point_in_time="2026-12-18 00:01:00")

    assert _restores(steps) == [("RPA_FULL.bak", False, ""), ("RPA_DIFF.bak", False, ""),
                                ("RPA_LOG_000200.trn", True, "2026-12-18 00:01:00")]


#: Still logs after the log holding the point: the database wrote at 00:02, then nothing until 00:32.
AFTER = [_log("2026-12-18 00:17:00", POINT + 500000, POINT + 500000),
         _log("2026-12-18 00:32:00", POINT + 500000, POINT + 500000)]


def _warnings(steps: list[dict]) -> list[str]:
    return [step["warning"] for step in steps if step["op"] == "warning"]


def test_a_moment_after_the_last_log_applied_but_inside_the_still_span_is_warned_of_nothing(monkeypatch):
    steps = _plan(monkeypatch, [FULL, DIFF, *STILL, HOLDER, *AFTER], point_in_time="2026-12-18 00:20:00")

    assert _warnings(steps) == []


def test_a_moment_after_the_last_log_applied_but_inside_the_still_span_still_has_no_stopat(monkeypatch):
    steps = _plan(monkeypatch, [FULL, DIFF, *STILL, HOLDER, *AFTER], point_in_time="2026-12-18 00:20:00")

    assert _restores(steps)[-1] == ("RPA_LOG_000200.trn", True, ""), "a STOPAT past the last log applied (Msg 4326)"


def test_a_moment_past_the_newest_still_log_is_refused_saying_the_range(monkeypatch):
    """Until 2.7.0.11 the planner restored such a moment to the newest log's end and warned *what came after it is in
    no backup yet*; the copy refused it, saying the range. The planner now applies the one choice, so the copy's
    answer holds for both - which of the two is right is the operator's open question of 2.7.0.11."""
    with pytest.raises(restore_by_id.RestoreByIdError,
                       match="RPA: 2026-12-18 00:40:00 UTC is outside what the valid backups restore to - from "
                             "2026-12-17 20:28:54 to 2026-12-18 00:32:00 UTC"):
        _plan(monkeypatch, [FULL, DIFF, *STILL, HOLDER, *AFTER], point_in_time="2026-12-18 00:40:00")


def test_a_moment_past_the_newest_still_log_with_no_log_applied_is_refused_saying_the_range(monkeypatch):
    with pytest.raises(restore_by_id.RestoreByIdError,
                       match="RPA: 2026-12-18 01:00:00 UTC is outside what the valid backups restore to - from "
                             "2026-12-17 20:28:54 to 2026-12-17 23:58:00 UTC"):
        _plan(monkeypatch, [FULL, DIFF, *STILL], point_in_time="2026-12-18 01:00:00")


def test_a_log_past_the_point_while_none_holds_it_still_refuses_the_restore(monkeypatch):
    beyond = _log("2026-12-18 00:02:00", POINT + 100000, POINT + 500000)

    # Refused by the one choice (2.7.0.11): to a moment past the still span it is outside what the backups restore to;
    # to the newest, no log holds the point the chain rolls forward from.
    with pytest.raises(restore_by_id.RestoreByIdError, match="RPA: 2026-12-18 00:05:00 UTC is outside what the "
                                                             "valid backups restore to"):
        _plan(monkeypatch, [FULL, DIFF, *STILL, beyond], point_in_time="2026-12-18 00:05:00")
    with pytest.raises(restore_by_id.RestoreByIdError, match=f"RPA: no log holds LSN {POINT}, where the chain's last "
                                                             "base rolls forward from"):
        _plan(monkeypatch, [FULL, DIFF, *STILL, beyond])
