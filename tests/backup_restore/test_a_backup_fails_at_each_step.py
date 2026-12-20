"""A backup that fails at any step stops there, and its row says whether a later run can carry it on (2.5.0, item
2.2.0.5, S5; UC-239, the plan's section 5.2).

Why it matters: before 2.5.0 a failed backup left a status and an error text, and nothing said which step it reached
or whether its files could still be used. Run 24272 (2026-12-15) wrote a 5.5 GB export whose hash was cut by a
dropped SMB connection: the file was good, the record said only ERROR, and nobody could tell it from an engine that
wrote nothing. Each step's failure now fails its own row - ``recoverable`` ``no`` where nothing usable was written,
``yes`` where a later run can carry it on, ``by_correction`` where only the record is wrong - and the rows after it
stay ``planned``: never ``done`` by assumption, never left ``running``.
"""

from __future__ import annotations

import dataclasses

import pytest

from test_a_backups_messages_follow_the_steps_of_its_flow import REPO, SRC, _offload, _World

from dbabrain.backup_restore import backup as B
from dbabrain.backup_restore import backup_flow as BF
from dbabrain.backup_restore import offload as O
from dbabrain.backup_restore import workflow as W
from dbabrain.db import flow_steps as FS
from dbabrain.db.store import RunAlreadyClaimed


@pytest.fixture
def world(monkeypatch, tmp_path):
    return lambda **kwargs: _World(monkeypatch, tmp_path, **{"offload": _offload(), **kwargs})


def _rows(w) -> dict[int, dict]:
    with w.catalog.connect() as conn:
        [run_id] = [row["backup_run_id"] for row in conn.execute("SELECT backup_run_id FROM backup_runs")]
        return {int(row["number"]): row for row in FS.run_steps_of(conn, backup_run_id=int(run_id))}


def _state(w) -> dict[int, tuple[str, str]]:
    return {number: (row["state"], row["recoverable"]) for number, row in _rows(w).items()}


# --------------------------------------------------------------------------- #
# Before the backup: nothing to carry on
# --------------------------------------------------------------------------- #
def test_step_0_fails_and_nothing_runs(world):
    w = world()
    w.job = dataclasses.replace(w.job, script="")
    w.backup()
    assert w.titles == ["0. Plan: FAILED"]
    assert "states no script" in w.lines_of("0")[0]
    assert w.ran_on_host == 0
    assert _state(w) == {0: ("failed", "no")}
    with w.catalog.connect() as conn:
        assert conn.execute("SELECT status FROM backup_runs").fetchone()["status"] == "ERROR"


def test_step_1_fails_and_is_marked_not_recoverable(world, monkeypatch):
    """Another run holds the entry: refused before a run is opened, the holder named - and the list marks the step
    plainly as one no later run carries on."""
    w = world()

    def held(_run):
        raise RunAlreadyClaimed("backup_restore.backup_job.SRV_FULL.full is held by run 77 on node worker-1")

    monkeypatch.setattr(w.store, "insert_job_run", held)
    answer = w.backup()
    [skipped] = answer["already_running"]
    assert "held by run 77 on node worker-1" in skipped["detail"]
    assert w.events == [] and w.ran_on_host == 0
    with w.catalog.connect() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM backup_runs").fetchone()["n"] == 0
        assert FS.live_steps(conn)["backup_process_started"]["recoverable"] == "no"


def test_step_2_fails_and_is_marked_not_recoverable(world, monkeypatch):
    """The host unreachable: no file, nothing to carry on - the next FULL takes it again."""
    w = world()

    def unreachable(item, **_k):
        raise OSError(f"{SRC}: connection timed out")

    monkeypatch.setattr(B, "execute_backup_job", unreachable)
    w.backup()
    states = _state(w)
    assert states[2] == ("failed", "no")
    assert states[3][0] == "planned" and states[4][0] == "planned"
    assert w.titles[-1] == "10. Backup process done: FAILED at step 2"
    assert any("connection timed out" in line for line in w.lines_of("10"))


def test_a_run_its_backup_step_raised_in_is_closed_as_an_error_with_the_reason_never_left_running(world, monkeypatch):
    """2026-12-18, six runs of two 8i hosts: an answer that broke its declaration killed the pass, the job's row stayed
    RUNNING and the next pass called it TIMEOUT - a killed process nobody had killed (2.5.0.4)."""
    w = world()
    execute = w._execute
    monkeypatch.setattr(B, "execute_backup_job",
                        lambda item, **kwargs: dataclasses.replace(execute(item, **kwargs), duration_ms=None))
    closed = []
    monkeypatch.setattr(B, "close_backup_job", lambda outcome, *, store: closed.append(outcome))
    answer = w.backup()

    [outcome] = closed
    assert outcome.result.status == "error" and "duration_ms" in outcome.result.error_text
    assert outcome.message.startswith(f"Backup {w.job.label} failed at its step 2: DeclarationError")
    assert answer["failed"] == 1 and _state(w)[2][0] == "failed"


def test_step_3_engine_failure_is_not_recoverable(world):
    w = world(status="error", files=0)
    w.backup()
    states = _state(w)
    assert states[2] == ("done", "no") and states[3] == ("failed", "no")
    assert w.titles[-1] == "10. Backup process done: FAILED at step 3"


def test_step_3_unfinished_hash_is_recoverable(world, monkeypatch):
    """Run 24272's case: the file written, its hash cut - kept, and carried on by a later run within its window."""
    w = world()
    execute = w._execute

    def hash_cut(item, **kwargs):
        result = execute(item, **kwargs)
        result.files[1] = {**result.files[1], "sha256": None, "verified": False}
        return result

    monkeypatch.setattr(B, "execute_backup_job", hash_cut)
    w.backup()
    assert _state(w)[3] == ("failed", "yes")
    with w.catalog.connect() as conn:
        verdicts = sorted(row["verdict"] for row in conn.execute("SELECT verdict FROM backup_files"))
    assert verdicts == ["hash_failed", "ok"], "the file is kept, waiting for its hash"


def test_step_3_unrecorded_files_are_recoverable(world, monkeypatch):
    """The catalog could not be written: the files are at the source only, and a later run records them by age."""
    w = world()

    def refused(**_k):
        raise RuntimeError("the store did not answer")

    monkeypatch.setattr(w.catalog, "record_backup", refused)
    w.backup()
    assert _state(w)[3] == ("failed", "yes")
    assert any("the backup catalog could not be written" in line for line in w.lines_of("3"))


# --------------------------------------------------------------------------- #
# The repository's steps: a later run carries them on
# --------------------------------------------------------------------------- #
def test_step_4_fails_recoverably(world, monkeypatch):
    w = world()

    def unreachable(entry, **_k):
        raise OSError(f"{REPO}: no route to host")

    monkeypatch.setattr(O, "open_hosts", unreachable)
    w.backup()
    states = _state(w)
    assert [states[n][0] for n in (1, 2, 3)] == ["done"] * 3
    assert states[4] == ("failed", "yes")
    assert w.titles[-1] == "10. Backup process done: FAILED at step 4"


def test_a_repository_unreachable_at_plan_time_runs_up_to_the_step_that_needs_it(world, monkeypatch):
    """Q4, the operator: *run every step up to the one that needs the repository, which fails and stops*. Step 0
    reaches no host: the backup of the night is never held back by its repository."""
    w = world()
    monkeypatch.setattr(O, "open_hosts", lambda entry, **_k: (_ for _ in ()).throw(OSError("unreachable")))
    w.backup()
    states = _state(w)
    assert w.ran_on_host == 1
    assert [states[n][0] for n in range(0, 4)] == ["done"] * 4
    assert states[4] == ("failed", "yes")
    assert [states[n][0] for n in range(5, 11)] == ["planned"] * 6, "the run stopped at the step that needs it"


def test_step_5_fails_recoverably(world):
    w = world()
    w.copy_fails = {"APPDB_1.bak"}
    w.backup()
    states = _state(w)
    assert states[4][0] == "done" and states[5] == ("failed", "yes")
    assert "FactMismatch" in _rows(w)[5]["error_text"]


def test_step_7_fails_recoverably(world):
    w = world()
    w.on_the_way = False
    w.encrypt_fails = {"APPDB_0.bak"}
    w.backup()
    states = _state(w)
    assert states[7] == ("failed", "yes")
    assert w.titles[-1] == "10. Backup process done: FAILED at step 7"


def test_step_8_fails_recoverably(world, monkeypatch):
    w = world()

    def refused(entry, *, catalog, hosts, rows, encrypted, sealed):
        return {"deleted": 0, "kept": len(rows), "deleted_ids": [],
                "refused": [f"{row['file_name']}: access denied" for row in rows]}

    monkeypatch.setattr(O, "release_sources", refused)
    w.backup()
    states = _state(w)
    assert states[8] == ("failed", "yes")
    assert "APPDB_0.bak: access denied" in _rows(w)[8]["error_text"]
    assert w.titles[-1] == "10. Backup process done: FAILED at step 8"


def test_step_9_fails_recoverably(world, monkeypatch):
    """One retention delete refused of 13: the twelve done are said, the one named."""
    w = world()
    monkeypatch.setattr(O, "_expirable", lambda entry, catalog: [{"file_id": n} for n in range(13)])
    monkeypatch.setattr(O, "prune_repository", lambda entry, **_k: {"expired": 12,
                                                                     "refused": ["OLD_12.bak: permission denied"]})
    w.backup()
    states = _state(w)
    assert states[9] == ("failed", "yes")
    assert "OLD_12.bak: permission denied" in _rows(w)[9]["error_text"]
    assert any(line.startswith("❌ retention: 12 copy(ies)") for line in w.lines_of("9"))


def test_step_10_fails_and_is_corrected_not_rerun(world, monkeypatch):
    """The work done, only its record refused: steps 1-9 stand, and step 10 is the step's own ``by_correction``."""
    w = world()
    said = W.emit_backup_restore_event

    def refused_at_the_end(**event):
        if event["phase"] == "PROCESS_DONE":
            raise ValueError("The answer does not match its reference: output.note: Extra inputs are not permitted")
        return said(**event)

    monkeypatch.setattr(W, "emit_backup_restore_event", refused_at_the_end)
    w.backup()
    states = _state(w)
    assert [states[n][0] for n in range(10)] == ["done"] * 10
    assert states[10] == ("failed", "by_correction")
    assert "Extra inputs are not permitted" in _rows(w)[10]["error_text"]


def test_a_backup_killed_between_steps_is_closed_honestly(world, monkeypatch):
    """The daemon killed between step 5 and step 6: step 6 left ``running``. The next pass finds no process of the
    entry running and closes it ``failed`` with why - never left running for ever."""
    w = world()
    w.backup(offload=False)
    rows = _rows(w)
    with w.catalog.connect() as conn:
        for number, state in ((4, "done"), (5, "done"), (6, "running")):
            FS.set_run_step(conn, rows[number]["run_step_id"], state=state, now="2026-12-18T00:00:00Z", started=True)
    # While a process of the entry still runs, nothing is closed.
    w.store.runs[99] = {"status": "RUNNING", "job_code": "backup_restore.offload_job.SRV_FULL"}
    assert BF.close_orphans(w.catalog, w.store, "SRV_FULL", prefixes=O.process_codes(O.entries_from_jobs([w.job])[0])) \
        == []
    assert _rows(w)[6]["state"] == "running"
    w.store.runs[99]["status"] = "TIMEOUT"
    closed = BF.close_orphans(w.catalog, w.store, "SRV_FULL",
                              prefixes=O.process_codes(O.entries_from_jobs([w.job])[0]))
    assert closed == [int(rows[6]["backup_run_id"])]
    assert _rows(w)[6]["state"] == "failed"
    assert "ended without reporting" in _rows(w)[6]["error_text"]
