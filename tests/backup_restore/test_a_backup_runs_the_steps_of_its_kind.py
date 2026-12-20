"""A backup runs the list of steps its kind keeps in the store: step 0 plans every step, step 1 is said from the plans,
and every step is a row of the run (2.5.0, item 2.2.0.5, S5; UC-239).

Why it matters: until 2.5.0 a backup's ten steps were written in the code - ``plan_line`` listed ``2-3 backup, 4-5
copy, ... 10 done`` for every level, and each message started with its number. A DIFF or a LOG, whose kind holds two
or three recover steps more, could not have been said by them, and nothing recorded which step a run reached: the
deploys of 2026-12-17 cut two LOG runs, and their files were never offloaded because no row said where they stopped.
The operator, 2026-12-17: *each backup and each restore has its list of steps, kept in the DB*. Each case below runs
the real workflow on a real catalog, the hosts stood in (``test_a_backups_messages_follow_the_steps_of_its_flow``'s
world), and reads the run's rows back.
"""

from __future__ import annotations

import dataclasses
import json

import pytest

from test_a_backups_messages_follow_the_steps_of_its_flow import REPO, SRC, _offload, _World

from dbabrain.backup_restore import backup_flow as BF
from dbabrain.backup_restore import steps as S
from dbabrain.db import flow_steps as FS


@pytest.fixture
def world(monkeypatch, tmp_path):
    return lambda **kwargs: _World(monkeypatch, tmp_path, **{"offload": _offload(enabled=False), **kwargs})


def _rows(w) -> list[dict]:
    """Every row of the world's one backup run."""
    [run_id] = [row["backup_run_id"] for row in w.catalog.connect().execute("SELECT backup_run_id FROM backup_runs")]
    with w.catalog.connect() as conn:
        return FS.run_steps_of(conn, backup_run_id=int(run_id))


def _states(w) -> dict[int, str]:
    return {int(row["number"]): row["state"] for row in _rows(w)}


# --------------------------------------------------------------------------- #
# The kind's list, run row by row
# --------------------------------------------------------------------------- #
def test_a_full_backup_runs_and_records_each_step_of_its_kind(world):
    w = world(offload=_offload())
    w.backup()
    rows = _rows(w)
    assert [row["number"] for row in rows] == list(range(11))
    assert {row["kind_code"] for row in rows} == {"backup.sqlserver.full"}
    assert all(row["state"] == "done" for row in rows), [(row["number"], row["state"]) for row in rows]
    assert [row["name"] for row in rows][1:6] == ["Backup process started", f"Backup on {SRC} started",
                                                  f"Backup on {SRC} done", f"Copy to {REPO} started",
                                                  f"Copy to {REPO} done"]
    # Step 1 lists each later step by the name step 0 gave its row.
    assert w.lines_of("1")[1] == "steps: " + " · ".join(f"{row['number']} {row['name']}" for row in rows[2:])


FULL_KINDS = {"backup.sqlserver.full": dict(db_type="sqlserver"),
              "backup.postgresql.base": dict(db_type="postgresql"),
              "backup.oracle.rman_l0": dict(db_type="oracle", oracle_backup_method="rman"),
              "backup.oracle.exp": dict(db_type="oracle", oracle_backup_method="exp")}


@pytest.mark.parametrize("kind", sorted(FULL_KINDS))
def test_each_kind_runs_its_own_list(world, kind):
    """Read from the store, row for row: the numbers and names are the kind's, never the code's."""
    w = world(offload=_offload())
    w.job = dataclasses.replace(w.job, **FULL_KINDS[kind])
    w.backup()
    rows = _rows(w)
    with w.catalog.connect() as conn:
        listed = FS.live_kinds(conn)[kind]["steps"]
    assert {row["kind_code"] for row in rows} == {kind}
    assert [(row["number"], row["step_code"]) for row in rows] == [(item["number"], item["step"]) for item in listed]
    assert all(row["state"] == "done" for row in rows)


@pytest.mark.parametrize("db_type, level, method, kind", [
    ("sqlserver", "full", "", "backup.sqlserver.full"), ("sqlserver", "diff", "", "backup.sqlserver.diff"),
    ("sqlserver", "log", "", "backup.sqlserver.log"), ("postgresql", "full", "", "backup.postgresql.base"),
    ("postgres", "diff", "", "backup.postgresql.incremental"), ("postgresql", "log", "", "backup.postgresql.wal"),
    ("oracle", "full", "rman", "backup.oracle.rman_l0"), ("oracle", "diff", "rman", "backup.oracle.rman_l1"),
    ("oracle", "log", "rman", "backup.oracle.archivelog"), ("oracle", "full", "exp", "backup.oracle.exp"),
])
def test_a_kind_is_matched_on_the_engine_the_level_and_the_method_never_on_the_jobs_name(world, db_type, level,
                                                                                       method, kind):
    w = world()
    job = dataclasses.replace(w.job, job="nightly", db_type=db_type, level=level, oracle_backup_method=method)
    matched, _live = BF.kind_of(job, w.catalog)
    assert matched["code"] == kind


def test_steps_the_config_switches_off_are_never_said_as_to_come(world):
    w = world(offload=_offload(enabled=False))
    w.backup()
    rows = _rows(w)
    off = [row for row in rows if row["state"] == "off"]
    assert [row["number"] for row in off] == [4, 5, 6, 7, 8, 9]
    assert {(row["off_field"], row["off_value"]) for row in off} == {("offload_enabled", "false")}
    assert w.steps == ["1", "2", "3", "10"], "an off step sends no message of its own"
    listed = w.lines_of("1")[1]
    assert all(f"{row['number']} {row['name']} (off: offload_enabled is false)" in listed for row in off)


def test_step_1_lists_the_steps_off_by_the_config(world):
    w = world(offload=_offload(delete_source=False, encrypt=False))
    w.backup()
    listed = w.lines_of("1")[1]
    assert "6 Encrypt started (off: offload_encrypt is false)" in listed
    assert "7 Encrypt done (off: offload_encrypt is false)" in listed
    assert "8 Plain files cleared (off: offload_delete_source is false)" in listed


def test_a_step_the_config_switches_off_is_off_and_says_why(world):
    w = world(offload=_offload(encrypt=False))
    w.backup()
    rows = {row["number"]: row for row in _rows(w)}
    assert [(rows[n]["state"], rows[n]["off_field"], rows[n]["off_value"]) for n in (6, 7)] == \
        [("off", "offload_encrypt", "false")] * 2
    assert rows[5]["state"] == "done" and rows[10]["state"] == "done"


def _earlier_log_run_failed_at_its_copy(w) -> int:
    """An earlier LOG run of the same server whose copy failed - a step a later run may carry on (``yes``)."""
    run_id = w.catalog.start_backup_run(backup_id=w.job.backup_id, job_run_id=900, server_id=w.job.server_id,
                                        engine="sqlserver", level="log", started_at="2026-12-17T01:00:00Z")
    with w.catalog.connect() as conn:
        kind = FS.live_kinds(conn)["backup.sqlserver.log"]
        names = {step["code"]: step["name"] for step in FS.live_steps(conn).values()}
        FS.write_run_steps(conn, kind=kind, backup_run_id=run_id, now="2026-12-17T01:00:00Z", rows=[
            {"number": item["number"], "step": item["step"], "name": f"Copy to {REPO} done", "state": "failed",
             "error_text": "the repository did not answer"} if item["step"] == "copy_done" else
            {"number": item["number"], "step": item["step"], "name": names[item["step"]],
             "state": "done" if item["number"] < 8 else "planned"} for item in kind["steps"]])
    return run_id


def test_a_log_backup_runs_its_recover_steps_first_and_each_names_what_earlier_runs_left_open(world):
    """A DIFF or a LOG kind lists a recover step per level before its backup (the seed, Q4). Each says the open steps of
    the earlier runs of its level on the server and what became of each run - here still open, for the entry has no
    repository to carry them to: on its row, in no message - and tonight's backup goes on after them."""
    w = world()
    w.job = dataclasses.replace(w.job, job="log", level="log")
    earlier = _earlier_log_run_failed_at_its_copy(w)
    w.backup()
    rows = {int(row["number"]): row for row in _rows_of(w, exclude=earlier)}
    assert [rows[n]["step_code"] for n in (2, 3, 4)] == ["backup_recover_full", "backup_recover_diff",
                                                         "backup_recover_log"]
    assert all(row["state"] in ("done", "off") for row in rows.values()), {n: r["state"] for n, r in rows.items()}
    result = json.loads(rows[4]["result_json"])
    assert (result["runs"], result["left"], result["recovered"]) == ([earlier], [earlier], []), result
    # Only the step that found something says it; a run with nothing open behind it sends nothing more.
    assert w.steps[:2] == ["1", "5"], "nothing was done for it, so nothing is said: step 1 names it"


def _rows_of(w, *, exclude: int) -> list[dict]:
    with w.catalog.connect() as conn:
        [run_id] = [int(row["backup_run_id"]) for row in conn.execute(
            "SELECT backup_run_id FROM backup_runs WHERE backup_run_id <> ?", (exclude,))]
        return FS.run_steps_of(conn, backup_run_id=run_id)


# --------------------------------------------------------------------------- #
# Refused at step 0, by name
# --------------------------------------------------------------------------- #
def test_an_entry_of_no_kind_is_refused_by_name(world):
    w = world()
    w.job = dataclasses.replace(w.job, db_type="mysql")
    w.backup()
    assert w.titles == ["0. Plan: FAILED"]
    said = w.lines_of("0")[0]
    assert "backup SRV_FULL/full" in said and "db_type" in said and "level" in said
    assert w.catalog.connect().execute("SELECT COUNT(*) AS n FROM run_steps").fetchone()["n"] == 0
    assert [run["status"] for run in w.store.runs.values()] == ["ERROR"]


def test_an_entry_of_two_kinds_is_refused_by_name(world):
    w = world()
    with w.catalog.connect() as conn:
        kind = dict(FS.live_kinds(conn)["backup.sqlserver.full"])
        FS.write_kind(conn, {**kind, "code": "backup.sqlserver.full_twin", "description": "a second kind, same match"},
                      written_by="test", reason="two kinds match one entry", now="2026-12-18T00:00:00Z")
    w.backup()
    said = w.lines_of("0")[0]
    assert "backup.sqlserver.full" in said and "backup.sqlserver.full_twin" in said
    assert w.titles == ["0. Plan: FAILED"]


def test_a_step_function_the_code_does_not_hold_refuses_the_run(world, monkeypatch):
    w = world()
    held = dict(S.STEP_FUNCTIONS)
    held.pop("backup_done")
    monkeypatch.setattr(S, "STEP_FUNCTIONS", held)
    w.backup()
    assert w.titles == ["0. Plan: FAILED"]
    assert "the step function backup_done is not one the code holds" in w.lines_of("0")[0]
    assert w.ran_on_host == 0


def test_a_step_that_cannot_run_and_is_not_stated_off_refuses_the_run(world, monkeypatch):
    """A plan that finds its step cannot run refuses the run at step 0 - naming the step and the field that would
    switch it off - and nothing runs on the host."""
    w = world(offload=_offload())
    monkeypatch.setitem(S.STEP_FUNCTIONS, "copy_started", S.StepFunction(
        "copy_started", lambda context: S._refused("copy_started", "the repository folder is not mounted", {}),
        S.STEP_FUNCTIONS["copy_started"].run))
    w.backup()
    said = w.lines_of("0")[0]
    assert "step 4" in said and "the repository folder is not mounted" in said and "offload_enabled" in said
    assert w.ran_on_host == 0
    assert {int(row["number"]): row["state"] for row in _rows(w)} == {0: "failed"}


def test_a_step_that_cannot_be_switched_off_runs_whatever_the_entry_states(world):
    """The backup itself has no ``off_by``: an entry that states every switch false still takes its backup - nothing
    an entry states can switch off a step its list does not let it."""
    w = world(offload=_offload(enabled=False, encrypt=False, delete_source=False, repository_check=False))
    w.backup()
    states = _states(w)
    assert [states[n] for n in (1, 2, 3, 10)] == ["done"] * 4
    with w.catalog.connect() as conn:
        live = FS.live_steps(conn)
    assert live["backup_started"]["off_by"] == [] and live["backup_done"]["off_by"] == []


# --------------------------------------------------------------------------- #
# Planned once
# --------------------------------------------------------------------------- #
def test_a_list_edited_mid_run_does_not_change_the_run(world, monkeypatch):
    """Q2, the operator: *planned once; a run already going follows the plan it had when it started*."""
    w = world(offload=_offload())
    execute = w._execute

    def edited_while_running(item, **kwargs):
        with w.catalog.connect() as conn:
            step = dict(FS.live_steps(conn)["copy_started"])
            FS.write_step(conn, {**step, "name": "Copying to {repository}"}, written_by="test",
                          reason="renamed mid-run", now="2026-12-18T00:00:00Z")
        return execute(item, **kwargs)

    from dbabrain.backup_restore import backup as B

    monkeypatch.setattr(B, "execute_backup_job", edited_while_running)
    w.backup()
    assert f"4. Copy to {REPO} started" in w.titles
    assert _rows(w)[4]["name"] == f"Copy to {REPO} started"
    with w.catalog.connect() as conn:
        assert FS.live_steps(conn)["copy_started"]["name"] == "Copying to {repository}"


def test_a_dry_run_is_step_0_alone(world):
    """Nothing opened, written or run: the steps planned and named, as step 1 would list them."""
    w = world(offload=_offload())
    answer = w.backup(dry_run=True)
    [job] = answer["jobs"]
    assert job["status"] == "dry-run" and job["steps"][0] == "1 Backup process started"
    assert f"4 Copy to {REPO} started" in job["steps"]
    assert w.catalog.connect().execute("SELECT COUNT(*) AS n FROM backup_runs").fetchone()["n"] == 0
    assert w.events == [] and w.ran_on_host == 0


def test_the_run_names_its_kind_and_its_plan_on_step_0s_row(world):
    w = world(offload=_offload())
    w.backup()
    zero = _rows(w)[0]
    assert zero["state"] == "done"
    assert json.loads(zero["result_json"]) == {"kind": "backup.sqlserver.full", "steps": 11}
