"""A failed restore is carried on by the next run of its restore_id, started afresh over a newer chain, or refused until
what stopped it is mended (2.5.0, item 2.2.0.5, S4; UC-281 TC01-TC11).

Step 0 reads what the last earlier run of the entry left in ``run_steps`` (the plan's section 5.1 and the operator's
answers, Q11). A step that mends by running again is carried on from: the copy runs again - it only matches the files
already proven, and the steps after it read what it staged - and every other step that run did is carried over, said,
and not repeated; once the rerun is past the step the earlier run stopped at, that run's open rows are ``recovered``
by it. The same chain is the files each apply row's plan names: a newer backup changes it, and the rerun starts afresh,
the earlier run's open rows ``abandoned`` with why. A step no rerun mends - a file that differs from its catalog, a
database the check finds corrupt - would meet the same files again: the next run is refused at step 0, naming the run
and its step, until the chain changes. A run that did every step and whose record was refused (run 21577) blocks the
entry until ``catalog-correct-run`` records it; then a run starts afresh. And two runs of one entry never go at once.
"""

from __future__ import annotations

import json

import pytest

from conftest import restore_entry, run_rows
from dbabrain.backup_restore import restore_by_id as R
from dbabrain.backup_restore import restore_script

pytestmark = pytest.mark.usefixtures("restore_targets_are_lab")

CHECK = {"op": "verify-restore", "request": {}}
FULL = {"op": "restore-full", "source_database": "APPDB",
        "request": {"database_name": "APPDB", "backup_path": "/b/APPDB/FULL/APPDB_FULL_20261218_010000Z.bak"}}
DIFF = {"op": "restore-diff", "source_database": "APPDB",
        "request": {"database_name": "APPDB", "backup_path": "/b/APPDB/DIFF/APPDB_DIFF_20261218_050000Z.bak"}}


def _log(hour: int, minute: int) -> dict:
    return {"op": "restore-log", "source_database": "APPDB",
            "request": {"database_name": "APPDB",
                        "backup_path": f"/b/APPDB/LOG/APPDB_LOG_20261218_{hour:02d}{minute:02d}00Z.trn"}}


LOGS = [_log(6, minute) for minute in (0, 10, 20)]
PLAN = [FULL, DIFF, *LOGS, CHECK]
#: The same entry a backup later: one more log - another chain.
NEWER = [FULL, DIFF, *LOGS, _log(6, 30), CHECK]


@pytest.fixture(autouse=True)
def each_run_starts_a_minute_after_the_last(monkeypatch):
    """A run's row is keyed by its entry, its hosts and its start to the second: the runs of one test, a second apart
    on a real node, start a minute apart here - in the past, so each ends after it starts."""
    import time
    from datetime import datetime, timedelta, timezone

    from dbabrain.lib import run_clock

    first = datetime.now(timezone.utc) - timedelta(hours=1)
    started: list[int] = []

    def start(cls=run_clock.RunClock, *, microseconds=False):
        started.append(len(started))
        moment = first + timedelta(minutes=len(started))
        return cls(moment.strftime(run_clock.MICROSECONDS if microseconds else run_clock.SECONDS), time.monotonic())

    monkeypatch.setattr(run_clock.RunClock, "start", classmethod(lambda cls, *, microseconds=False: start(
        cls, microseconds=microseconds)))


def _fails(run, *, match, exc=Exception, **kwargs):
    with pytest.raises(exc, match=match):
        run(restore_entry(), plan=kwargs.pop("plan", PLAN), **kwargs)
    return _rows(run)


def _rows(run):
    return {row["number"]: row for row in run_rows(run.catalog)}


def _run_ids(run):
    with run.catalog.connect() as conn:
        return [int(row["restore_run_id"]) for row in conn.execute(
            "SELECT restore_run_id FROM restore_runs ORDER BY restore_run_id").fetchall()]


def _rows_of(run, run_id):
    from dbabrain.db import flow_steps as FS

    with run.catalog.connect() as conn:
        return {row["number"]: row for row in FS.run_steps_of(conn, restore_run_id=run_id)}


def _carried(row):
    """The run a row was carried over from - ``None`` for a row this run did itself."""
    result = json.loads(row["result_json"]) if row["result_json"] else None
    return result.get("carried_from") if isinstance(result, dict) else None


def _ops_of_the_rerun(run, before):
    return run.ops[before:]


def test_a_copy_cut_midway_is_copied_again_and_carried_on(restore_from_the_store):
    """UC-281-TC01: the copy cut after 40 of 101 files; the rerun copies again, matching what is proven, and goes on."""
    _fails(restore_from_the_store, match="unreachable",
           copy_fails=RuntimeError("the source is unreachable after 40 of 101 files"))
    first = _run_ids(restore_from_the_store)[-1]

    answer = restore_from_the_store(restore_entry(), plan=PLAN)

    rerun = answer["restore_run_id"]
    assert len(restore_from_the_store.copies) == 2
    assert all(row["state"] in ("done", "off") for row in _rows(restore_from_the_store).values())
    assert not any(_carried(row) is not None for row in _rows(restore_from_the_store).values())
    old = _rows_of(restore_from_the_store, first)
    assert (old[2]["state"], old[2]["recovered_by_restore_run_id"]) == ("recovered", rerun)
    assert "unreachable" in old[2]["error_text"] and f"carried on by run {rerun}" in old[2]["error_text"]
    assert all(old[n]["state"] in ("recovered", "off") for n in range(3, 12))


def test_a_failed_full_is_carried_on_from_its_step_the_copy_again_and_the_steps_before_it_carried(
        restore_from_the_store):
    """UC-281-TC02: the full restore failed; the rerun copies again, carries the key step over, restores from step 5."""
    _fails(restore_from_the_store, match="restore-full failed", fail_op="restore-full")
    first = _run_ids(restore_from_the_store)[-1]
    before = len(restore_from_the_store.ops)

    answer = restore_from_the_store(restore_entry(), plan=PLAN)

    rows = _rows(restore_from_the_store)
    assert len(restore_from_the_store.copies) == 2 and rows[2]["state"] == "done" and _carried(rows[2]) is None
    assert (rows[4]["state"], _carried(rows[4])) == ("done", first)
    assert rows[3]["state"] == "off"
    assert _ops_of_the_rerun(restore_from_the_store, before)[0] == "restore-full"
    assert [title for phase, title in restore_from_the_store.said if phase == "RESTORE_ENCRYPTION_KEY_SKIP"][-1] \
        .endswith(f"4. {rows[4]['name']}: carried over")
    old = _rows_of(restore_from_the_store, first)
    assert old[5]["state"] == "recovered" and old[5]["recovered_by_restore_run_id"] == answer["restore_run_id"]


def test_a_failed_log_is_carried_on_from_the_log_step_where_the_target_holds_the_database(
        restore_from_the_store, monkeypatch):
    """UC-281-TC03: the 2nd log failed; the rerun carries the full and the diff over and plans the logs from where the
    target holds the database (1.372) - the planner skips what is already applied."""
    applied: list[str] = []

    def second_log_fails_once(op, request):
        if op == "restore-log":
            applied.append(request["backup_path"])
            if len(applied) == 2:
                raise R.RestoreByIdError("restore-log failed: the log reader stopped")
        return {"ok": True, "checked": 1, "failed": 0, "databases": []} if op == "verify-restore" else {"ok": True}

    _fails(restore_from_the_store, match="log reader stopped", execute=second_log_fails_once)
    first = _run_ids(restore_from_the_store)[-1]
    held = {"appdb": {"restore_run_id": first, "file_name": LOGS[0]["request"]["backup_path"], "after": "06:00"}}
    monkeypatch.setattr(R, "refuse_before_copy", lambda prep, *, catalog: held)
    asked: list = []
    plan_chain = R.plan_chain
    monkeypatch.setattr(R, "plan_chain", lambda prep, *, resume=None: (asked.append(resume),
                                                                       plan_chain(prep, resume=resume))[1])

    restore_from_the_store(restore_entry(), plan=PLAN, execute=second_log_fails_once)

    rows = _rows(restore_from_the_store)
    assert [_carried(rows[n]) for n in (5, 6)] == [first] * 2
    assert rows[7]["state"] == "done" and _carried(rows[7]) is None
    assert asked == [held]


def test_a_check_that_timed_out_is_carried_on_from_the_check(restore_from_the_store):
    """UC-281-TC04: the check timed out; the rerun copies again, carries steps 3-7 over, and checks."""
    _fails(restore_from_the_store, match="verify-restore failed", fail_op="verify-restore")
    first = _run_ids(restore_from_the_store)[-1]
    before = len(restore_from_the_store.ops)

    restore_from_the_store(restore_entry(), plan=PLAN)

    rows = _rows(restore_from_the_store)
    assert len(restore_from_the_store.copies) == 2
    assert all(_carried(rows[n]) == first for n in (4, 5, 6, 7))
    assert rows[8]["state"] == "done" and _carried(rows[8]) is None
    assert _ops_of_the_rerun(restore_from_the_store, before) == ["verify-restore"]


def test_a_cleanup_that_failed_is_carried_on_from_the_cleanup_after_a_copy_again(restore_from_the_store):
    """UC-281-TC05: the cleanup failed; the rerun copies again - the cleanup clears what the copy staged - and clears."""
    def unreachable(*_a, **_k):
        raise RuntimeError("the target LAB-01 did not answer")

    _fails(restore_from_the_store, match="did not answer", prune=unreachable)
    first = _run_ids(restore_from_the_store)[-1]

    answer = restore_from_the_store(restore_entry(), plan=PLAN)

    rows = _rows(restore_from_the_store)
    assert all(_carried(rows[n]) == first for n in (4, 5, 6, 7, 8))
    assert len(restore_from_the_store.copies) == 2
    assert rows[10]["state"] == "done" and _carried(rows[10]) is None and answer["pruned"] is not None
    assert _rows_of(restore_from_the_store, first)[10]["state"] == "recovered"


def test_a_file_that_differs_from_its_catalog_refuses_the_next_run_on_the_same_chain(restore_from_the_store):
    """UC-281-TC06: the copy found a file that is not its backup's; the same chain would meet it again."""
    _fails(restore_from_the_store, match="not proven", exc=restore_script.CopyNotProvenError,
           copy_fails=restore_script.CopyNotProvenError("the copy SRC-01 -> LAB-01 is not proven - APPDB_FULL.bak: "
                                                        "sha256 differs"))
    first = _run_ids(restore_from_the_store)[-1]

    with pytest.raises(Exception, match=rf"run {first} stopped at step 2 \(Copy to LAB-01\), which no rerun mends"
                                        ".*APPDB_FULL.bak: sha256 differs"):
        restore_from_the_store(restore_entry(), plan=PLAN)

    assert [(n, row["state"]) for n, row in _rows(restore_from_the_store).items()] == [(0, "failed")]
    assert len(restore_from_the_store.copies) == 1
    assert _rows_of(restore_from_the_store, first)[2]["state"] == "failed"


def test_a_corrupt_database_refuses_the_next_run_until_the_chain_changes(restore_from_the_store):
    """UC-281-TC07: the check found the database corrupt; the next run on the same chain is refused at step 0, and
    so is the one after it - a refused run did nothing, and the run that stopped is still the one read."""
    _fails(restore_from_the_store, match="1 of 1 database",
           verify={"ok": False, "checked": 1, "failed": 1, "databases": []})
    first = _run_ids(restore_from_the_store)[-1]

    for _ in range(2):
        with pytest.raises(Exception, match=rf"run {first} stopped at step 8 \(Check\).*until the chain changes"):
            restore_from_the_store(restore_entry(), plan=PLAN)
        assert [row["state"] for row in _rows(restore_from_the_store).values()] == ["failed"]

    answer = restore_from_the_store(restore_entry(), plan=NEWER)

    assert answer["restore_run_id"] > first
    assert _rows_of(restore_from_the_store, first)[8]["state"] == "abandoned"


def test_a_newer_chain_starts_afresh_and_the_earlier_run_is_abandoned_with_why(restore_from_the_store):
    """UC-281-TC08: a run failed at its full; a backup later the chain has one more log - the rerun starts afresh."""
    _fails(restore_from_the_store, match="restore-full failed", fail_op="restore-full")
    first = _run_ids(restore_from_the_store)[-1]

    answer = restore_from_the_store(restore_entry(), plan=NEWER)

    rows = _rows(restore_from_the_store)
    assert not any(_carried(row) is not None for row in rows.values())
    old = _rows_of(restore_from_the_store, first)
    assert old[5]["state"] == "abandoned" and old[5]["recovered_by_restore_run_id"] is None
    assert f"not carried on: run {answer['restore_run_id']} planned another chain" in old[5]["error_text"]
    assert "restore-full failed" in old[5]["error_text"]
    assert all(old[n]["state"] in ("abandoned", "off") for n in range(6, 12))


def test_a_run_whose_record_was_refused_blocks_its_entry_until_it_is_corrected(restore_from_the_store, monkeypatch):
    """UC-281-TC09: every step done and the answer refused after them (run 21577): the next run is refused, naming the
    run and catalog-correct-run - over a newer chain too; once the correction is recorded a run starts afresh."""
    with monkeypatch.context() as patched:
        patched.setattr(R, "_plan_summary", lambda steps: 41)  # the answer's `plan` is text: refused as undeclared
        with pytest.raises(Exception, match="plan"):
            restore_from_the_store(restore_entry(), plan=PLAN)
    first = _run_ids(restore_from_the_store)[-1]

    for plan in (PLAN, NEWER):
        with pytest.raises(Exception, match=rf"run {first} did every step and its record was refused.*"
                                            "catalog-correct-run"):
            restore_from_the_store(restore_entry(), plan=plan)

    restore_from_the_store.catalog.set_restore_run(first, phase="done")  # what catalog-correct-run records
    answer = restore_from_the_store(restore_entry(), plan=PLAN)

    assert answer["restore_run_id"] > first
    assert not any(_carried(row) is not None
                   for row in _rows(restore_from_the_store).values())


def test_a_run_of_an_entry_still_open_refuses_the_next_one(restore_from_the_store):
    """UC-281-TC10: two runs of one entry at once - the later one gives way, naming the one still open."""
    open_run = restore_from_the_store.catalog.start_restore_run(
        action="restore", restore_id="APP_TO_LAB", source_server_id="SRC-01", target_server_id="LAB-01",
        target_folder="/stage/APP", copy_max_retry=3, phase="copying")

    with pytest.raises(Exception, match=rf"run {open_run} \(copying\) of this entry is still open"):
        restore_from_the_store(restore_entry(), plan=PLAN)

    assert [row["state"] for row in _rows(restore_from_the_store).values()] == ["failed"]
    assert restore_from_the_store.copies == []


def test_a_restore_that_ended_done_is_run_again_afresh(restore_from_the_store):
    """UC-281-TC11: the last run of the entry did every step and ended done; the next one carries nothing over, is
    refused by nothing, and copies and restores again in full."""
    first = restore_from_the_store(restore_entry(), plan=PLAN)["restore_run_id"]
    sent = len(restore_from_the_store.ops)

    answer = restore_from_the_store(restore_entry(), plan=PLAN)

    assert answer["restore_run_id"] > first and len(restore_from_the_store.copies) == 2
    assert not any(_carried(row) is not None for row in _rows(restore_from_the_store).values())
    assert restore_from_the_store.ops[sent:] == restore_from_the_store.ops[:sent]
    assert all(row["state"] in ("done", "off") for row in _rows_of(restore_from_the_store, first).values())
