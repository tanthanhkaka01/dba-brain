"""A later backup carries on what an earlier run left open (2.5.0, item 2.2.0.5 S6; UC-240).

Why it matters: run 24272 (2026-12-15) wrote a 5.5 GB export whose hash a dropped connection cut, and the deploys of
2026-12-17 stopped two LOG runs before their copy. Each left files at their source only, and nothing named them again:
the offload pass copies what is waiting and knows no run, so an encryption or a clean-up that failed stayed failed.
The operator, 2026-12-17: *when a FULL fails at some step, the DIFF or LOG after it scans and carries it on*. A DIFF or
a LOG now does, before its own backup, and the two ways it could do harm are held here too: nothing is said
``recovered`` unless the files prove it, and a recovery that fails never holds tonight's backup back.
"""

from __future__ import annotations

import dataclasses
import json
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from test_a_backups_messages_follow_the_steps_of_its_flow import REPO, _offload, _World

from dbabrain.backup_restore import backup as B
from dbabrain.backup_restore import backup_recover as BR
from dbabrain.backup_restore import lost_full as LF
from dbabrain.backup_restore import offload as O
from dbabrain.backup_restore import unrecorded as UR
from dbabrain.backup_restore import workflow
from dbabrain.db import flow_steps as FS
from dbabrain.db.store import RunAlreadyClaimed
from dbabrain.lib.backup_scope import BackupScope
from dbabrain.lib.run_clock import RunClock

#: No pause before a failed step is tried again, so a case says what is carried on, not when.
AT_ONCE = dict(retry_interval_seconds=0)


class _Nights(_World):
    """The flow's world with a job of each level, one entry each, run one after another on one catalog."""

    def __init__(self, monkeypatch, tmp_path, **kwargs):
        super().__init__(monkeypatch, tmp_path, **{"offload": _offload(**AT_ONCE), **kwargs})
        full = dataclasses.replace(self.job, scrub_files_per_run=0)
        self.jobs = {"full": full, **{level: dataclasses.replace(full, backup_id=f"SRV_{level.upper()}", job=level,
                                                                 level=level) for level in ("diff", "log")}}
        self.every = list(self.jobs.values())
        monkeypatch.setattr(B, "load_backup_jobs", lambda _p: B.BackupJobs(self.every))
        monkeypatch.setattr(O, "entries_to_offload", lambda _p: O.entries_from_jobs(self.every))
        # Each night its own moment and its own files, as a server has them.
        self.nights = 0
        self.first_night = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=12)
        monkeypatch.setattr(RunClock, "start", classmethod(lambda cls: cls(
            (self.first_night + timedelta(minutes=self.nights)).strftime("%Y-%m-%dT%H:%M:%SZ"), time.monotonic())))
        self.repository_down = False
        hosts = O.open_hosts

        def open_hosts(entry, **kwargs):
            if self.repository_down:
                raise OSError(f"{REPO}: connection timed out")
            return hosts(entry, **kwargs)

        monkeypatch.setattr(O, "open_hosts", open_hosts)

    def _execute(self, item, **kwargs):
        result = super()._execute(item, **kwargs)
        for file in result.files:
            name = file["file_name"].replace("APPDB", f"APPDB{self.nights}")
            file.update(file_name=name, path=f"F:\\BK\\{name}", host_path=f"F:\\BK\\{name}")
        return result

    def run(self, level: str) -> int:
        """One backup of ``level`` - its run id."""
        self.nights += 1
        self.events.clear()
        self.backup(backup_id=self.jobs[level].backup_id)
        with self.catalog.connect() as conn:
            return int(conn.execute("SELECT MAX(backup_run_id) AS n FROM backup_runs WHERE level = ?",
                                    (level,)).fetchone()["n"])

    def rows(self, run_id: int) -> dict[str, dict]:
        with self.catalog.connect() as conn:
            return {row["step_code"]: row for row in FS.run_steps_of(conn, backup_run_id=run_id)}

    def states(self, run_id: int) -> set[str]:
        return {row["state"] for row in self.rows(run_id).values()}

    def said(self, part: str) -> str:
        """The lines of every message whose title holds ``part``."""
        return "\n".join(line for event in self.events if part in str(event["metadata"]["flow_title"])
                         for line in event["metadata"]["flow_lines"])


@pytest.fixture
def nights(monkeypatch, tmp_path):
    return lambda **kwargs: _Nights(monkeypatch, tmp_path, **kwargs)


def _failed_at_its_copy(w, level: str) -> int:
    w.repository_down = True
    run_id = w.run(level)
    w.repository_down = False
    assert w.rows(run_id)["copy_started"]["state"] == "failed"
    return run_id


def _unhashed(monkeypatch, w) -> None:
    """The next backup writes its files and cannot hash the second - run 24272's case."""
    execute = w._execute

    def cut(item, **kwargs):
        result = execute(item, **kwargs)
        result.files[1] = {**result.files[1], "sha256": None, "verified": False}
        monkeypatch.setattr(B, "execute_backup_job", execute)
        return result

    monkeypatch.setattr(B, "execute_backup_job", cut)


def _scrub(monkeypatch, w, *, late: bool) -> list[dict]:
    """The scrub stood in for: it finishes the run's unhashed file, or finds it past its window and deletes it."""
    asked = []

    def verify(**kwargs):
        asked.append(kwargs)
        answer = {"hashed_late": [], "discarded": [], "unhashed": [], "unreadable": [], "skipped": [], "damaged": []}
        for row in w.catalog.files_to_check(backup_id=kwargs["backup_id"], unhashed_of_run=kwargs["unhashed_of_run"]):
            if late:
                with w.catalog.connect() as conn:
                    conn.execute("UPDATE backup_files SET checksum_after_backup = ?, verdict = 'ok', "
                                 "checksum_late_gap_seconds = 900 WHERE file_id = ?", ("a" * 64, row["file_id"]))
                answer["hashed_late"].append({"file": row["file_name"], "gap_seconds": 900, "window_seconds": 1500})
            else:
                w.catalog.discard_unproven(int(row["file_id"]), why="past its window")
                answer["discarded"].append({"file": row["file_name"], "deleted": True, "gap_seconds": 172164,
                                            "reason": "deleted at its source (deleted); replaced by run 99 (started x)"})
        return answer

    monkeypatch.setattr(B, "verify_backup_files", verify)
    return asked


# --------------------------------------------------------------------------- #
# Which levels a kind recovers
# --------------------------------------------------------------------------- #
def _recover_steps(w, level: str) -> list[str]:
    return [code for code in w.rows(w.run(level)) if code.startswith("backup_recover_")]


def test_a_full_runs_no_recover_step(nights):
    assert _recover_steps(nights(), "full") == []


def test_a_diff_runs_recover_full_and_recover_diff(nights):
    assert _recover_steps(nights(), "diff") == ["backup_recover_full", "backup_recover_diff"]


def test_a_log_runs_all_three_recover_steps_full_first(nights):
    assert _recover_steps(nights(), "log") == ["backup_recover_full", "backup_recover_diff", "backup_recover_log"]


# --------------------------------------------------------------------------- #
# Carried on
# --------------------------------------------------------------------------- #
def test_a_diff_carries_on_its_fulls_open_steps(nights):
    w = nights()
    full = _failed_at_its_copy(w, "full")

    diff = w.run("diff")

    rows = w.rows(full)
    assert {code: row["state"] for code, row in rows.items() if row["number"] >= 4} == {
        code: "recovered" for code, row in rows.items() if row["number"] >= 4}
    assert {row["recovered_by_backup_run_id"] for row in rows.values() if row["state"] == "recovered"} == {diff}
    assert "connection timed out" in rows["copy_started"]["error_text"], "why it failed is kept beside who mended it"
    assert w.states(diff) == {"done"}
    assert f"run {full} of SRV_FULL: recovered" in w.said("Recover earlier FULL runs: done")
    files = w.catalog.backup_run_rows(full)
    assert files and all(file["offload_state"] == "verified" for file in files)


def test_the_recovery_is_said_before_tonights_own_backup(nights):
    w = nights()
    _failed_at_its_copy(w, "full")

    w.run("diff")

    titles = w.titles
    own = next(i for i, title in enumerate(titles) if "Backup on" in title and title.endswith("started"))
    recovered = next(i for i, title in enumerate(titles) if title.endswith("Recover earlier FULL runs: done"))
    assert titles[0].endswith("Backup process started") and recovered < own


def test_a_diff_carries_on_an_earlier_diffs_open_steps(nights):
    """Its encryption failed: nothing is left to copy, and the encryption is taken late."""
    w = nights()
    w.encrypt_fails = {"APPDB1_0.bak"}
    earlier = w.run("diff")
    assert w.rows(earlier)["encrypt_done"]["state"] == "failed"
    w.encrypt_fails = set()

    later = w.run("diff")

    rows = w.rows(earlier)
    assert rows["copy_done"]["state"] == "done", "a step that was done is not done again"
    assert rows["encrypt_done"]["state"] == "recovered" and rows["encrypt_done"]["recovered_by_backup_run_id"] == later
    assert "failed" not in w.states(earlier) and "planned" not in w.states(earlier)


def test_a_log_carries_on_an_earlier_logs_open_steps(nights):
    w = nights()
    w.copy_fails = {"APPDB1_1.bak"}
    earlier = w.run("log")
    assert w.rows(earlier)["copy_done"]["state"] == "failed"
    w.copy_fails = set()

    later = w.run("log")

    assert w.rows(earlier)["copy_done"]["state"] == "recovered"
    assert all(file["offload_state"] == "verified" for file in w.catalog.backup_run_rows(earlier))
    assert w.states(later) == {"done"}


def test_an_unfinished_hash_is_taken_within_its_window(nights, monkeypatch):
    w = nights()
    _unhashed(monkeypatch, w)
    full = w.run("full")
    assert w.rows(full)["backup_done"]["state"] == "failed"
    asked = _scrub(monkeypatch, w, late=True)

    diff = w.run("diff")

    assert asked[0]["backup_id"] == "SRV_FULL" and asked[0]["unhashed_of_run"] == full
    row = w.rows(full)["backup_done"]
    assert (row["state"], row["recovered_by_backup_run_id"]) == ("recovered", diff)
    assert "900 s after its backup ended" in row["error_text"]
    files = w.catalog.backup_run_rows(full)
    assert [file["checksum_late_gap_seconds"] for file in files] == [None, 900]
    assert all(file["offload_state"] == "verified" for file in files), "hashed, then carried to the repository"


def test_an_unfinished_hash_past_its_window_is_abandoned(nights, monkeypatch):
    w = nights()
    _unhashed(monkeypatch, w)
    full = w.run("full")
    _scrub(monkeypatch, w, late=False)

    w.run("diff")

    row = w.rows(full)["backup_done"]
    assert row["state"] == "abandoned" and "replaced by run 99" in row["error_text"]
    by_name = {file["file_name"]: file for file in w.catalog.backup_run_rows(full)}
    assert by_name["APPDB1_1.bak"]["state"] == "pruned" and by_name["APPDB1_1.bak"]["offload_state"] != "verified"
    assert by_name["APPDB1_0.bak"]["offload_state"] == "verified", "the file that was proven is not lost with it"


# --------------------------------------------------------------------------- #
# Never carried on
# --------------------------------------------------------------------------- #
def test_a_step_marked_not_recoverable_is_never_carried_on(nights):
    w = nights()
    w.status, w.files = "error", 0
    full = w.run("full")
    w.status, w.files = "done", 2
    before = w.rows(full)

    w.run("diff")

    assert w.rows(full) == before and not w.said("Recover earlier FULL runs")


def test_a_full_never_recovers_an_earlier_diff(nights):
    w = nights()
    earlier = _failed_at_its_copy(w, "diff")

    w.run("full")
    assert w.rows(earlier)["copy_started"]["state"] == "failed"

    w.run("diff")
    assert w.rows(earlier)["copy_started"]["state"] == "recovered"


def test_a_diff_never_recovers_a_log(nights):
    w = nights()
    earlier = _failed_at_its_copy(w, "log")

    w.run("diff")

    assert w.rows(earlier)["copy_started"]["state"] == "failed"


def test_a_recover_step_reads_only_its_own_servers_chain(nights):
    w = nights()
    earlier = _failed_at_its_copy(w, "full")
    with w.catalog.connect() as conn:
        conn.execute("UPDATE backup_runs SET server_id = 'ANOTHER' WHERE backup_run_id = ?", (earlier,))

    w.run("diff")

    assert w.rows(earlier)["copy_started"]["state"] == "failed"


def test_an_open_step_of_a_removed_entry_is_abandoned_by_name(nights):
    w = nights()
    full = _failed_at_its_copy(w, "full")
    w.every = [job for job in w.every if job.backup_id != "SRV_FULL"]

    w.run("diff")

    row = w.rows(full)["copy_started"]
    assert row["state"] == "abandoned" and "its entry SRV_FULL is no longer in the configuration" in row["error_text"]


def test_an_entry_switched_off_or_unreadable_keeps_its_runs_open(nights):
    """Switched off or refused by the loader is not removed: its runs wait for it, nothing is abandoned - and nothing
    is said, or a LOG of every few minutes would say it each time. Step 1's plan and the row name the run."""
    w = nights()
    full = _failed_at_its_copy(w, "full")
    w.every = [dataclasses.replace(job, active=job.backup_id != "SRV_FULL") for job in w.every]

    diff = w.run("diff")

    assert w.rows(full)["copy_started"]["state"] == "failed"
    assert json.loads(w.rows(diff)["backup_recover_full"]["result_json"])["left"] == [full]
    assert not w.said("Recover earlier")


def test_a_run_whose_files_are_gone_before_their_copy_is_abandoned_never_recovered(nights):
    w = nights()
    full = _failed_at_its_copy(w, "full")
    for file in w.catalog.backup_run_rows(full):
        w.catalog.set_backup_file(int(file["file_id"]), state="pruned", on_disk=0, pruned_by="its type's window")

    w.run("diff")

    row = w.rows(full)["copy_started"]
    assert row["state"] == "abandoned" and "were never copied" in row["error_text"]


# --------------------------------------------------------------------------- #
# Never in the way
# --------------------------------------------------------------------------- #
def test_a_recovery_that_cannot_reach_the_repository_never_holds_the_backup(nights):
    w = nights()
    full = _failed_at_its_copy(w, "full")
    w.repository_down = True

    diff = w.run("diff")

    rows = w.rows(diff)
    assert (rows["backup_recover_full"]["state"], rows["backup_recover_full"]["recoverable"]) == ("failed", "no")
    assert rows["backup_started"]["state"] == "done" and rows["backup_done"]["state"] == "done"
    said = w.said("Recover earlier FULL runs: FAILED")
    assert "not recovered" in said and "tonight's backup goes on" in said
    assert w.rows(full)["copy_started"]["state"] == "failed", "still open, for the next"


def test_a_failed_recovery_never_holds_tonights_backup(nights, monkeypatch):
    """Two earlier runs open, the first one's recovery raises: said and recorded, the second recovered."""
    w = nights()
    first, second = _failed_at_its_copy(w, "full"), _failed_at_its_copy(w, "full")
    carry = BR._carry_run

    def one_breaks(run_id, found, **kwargs):
        if run_id == first:
            raise RuntimeError("the store did not answer")
        return carry(run_id, found, **kwargs)

    monkeypatch.setattr(BR, "_carry_run", one_breaks)

    diff = w.run("diff")

    assert w.rows(first)["copy_started"]["state"] == "failed"
    assert w.rows(second)["copy_started"]["state"] == "recovered"
    row = w.rows(diff)["backup_recover_full"]
    assert row["state"] == "failed" and f"run {first}: RuntimeError" in row["error_text"]
    assert w.rows(diff)["backup_process_done"]["state"] == "done"


def test_one_open_step_is_carried_on_once(nights, monkeypatch):
    """Another pass holds the entry's offload: this one leaves the step, says so, and fails nothing."""
    w = nights()
    full = _failed_at_its_copy(w, "full")
    start = O.start_offload_run

    def held(entry, **kwargs):
        if entry.backup_id == "SRV_FULL":
            raise RunAlreadyClaimed("held by run 77")
        return start(entry, **kwargs)

    monkeypatch.setattr(O, "start_offload_run", held)

    diff = w.run("diff")

    assert w.rows(full)["copy_started"]["state"] == "failed" and w.states(diff) == {"done"}
    assert "another pass is carrying out" in w.said("Recover earlier FULL runs: done")


def test_an_unfinished_hash_is_claimed_by_one_run(nights, monkeypatch):
    w = nights()
    _unhashed(monkeypatch, w)
    row = w.rows(w.run("full"))["backup_done"]
    with w.catalog.connect() as conn:
        assert FS.claim_failed_step(conn, row["run_step_id"], now="2026-12-19T01:00:00Z") is True
        assert FS.claim_failed_step(conn, row["run_step_id"], now="2026-12-19T01:00:00Z") is False


def test_a_second_recovery_finds_nothing(nights):
    w = nights()
    full = _failed_at_its_copy(w, "full")
    w.run("diff")
    before = w.rows(full)

    w.run("diff")

    assert w.rows(full) == before and not w.said("Recover earlier")


def test_an_offload_pass_carries_on_a_run_with_nothing_left_to_copy(nights):
    """A FULL no DIFF or LOG follows: its encryption failed, every file is copied, and the pass knew no run to name."""
    w = nights()
    w.encrypt_fails = {"APPDB1_0.bak"}
    full = w.run("full")
    assert w.rows(full)["encrypt_done"]["state"] == "failed"
    w.encrypt_fails = set()

    w.offload_pass()

    rows = w.rows(full)
    assert w.states(full) == {"done"}, {code: row["state"] for code, row in rows.items()}
    assert rows["encrypt_done"]["recovered_by_backup_run_id"] is None, "a pass is no backup run"
    said = len(w.events)
    w.offload_pass()
    assert len(w.events) == said, "nothing open, nothing said"


def test_an_offload_pass_carries_on_a_run_knowing_the_servers_instance_bundle(nights, monkeypatch):
    """The bundle is the FULL entry's; the run carried on is a LOG's. Its own jobs alone name no bundle, and the
    repository check called the two files strays: 12 of 12 copied, and the pass FAILED (50.253, 2026-12-22)."""
    w = nights()
    w.encrypt_fails = {"APPDB1_0.bak"}
    log = w.run("log")
    assert w.rows(log)["encrypt_done"]["state"] == "failed", "every file copied: only the run carried on is left to do"
    w.encrypt_fails = set()
    bundle = SimpleNamespace(enabled=True, repository_path="/mnt/nas/SRV/_instance")
    w.every[:] = [dataclasses.replace(job, server_metadata=bundle) if job.level == "full" else job for job in w.every]
    allowed = []
    offload = workflow._offload

    def seen(entry, **kwargs):
        allowed.append((entry.backup_id, sorted(path.rsplit("/", 1)[-1] for path in entry.bundle_paths)))
        return offload(entry, **kwargs)

    monkeypatch.setattr(workflow, "_offload", seen)
    w.offload_pass()

    assert w.states(log) == {"done"}
    assert ("SRV_LOG", ["instance_bundle.json", "instance_bundle.tar.age"]) in allowed
    assert all(names for backup_id, names in allowed if backup_id == "SRV_LOG")


def test_an_offload_pass_abandons_a_run_whose_files_are_gone_once_and_says_so(nights):
    w = nights()
    full = _failed_at_its_copy(w, "full")
    for file in w.catalog.backup_run_rows(full):
        w.catalog.set_backup_file(int(file["file_id"]), state="pruned", on_disk=0, pruned_by="its type's window")
    w.events.clear()

    w.offload_pass()
    w.offload_pass()

    assert w.rows(full)["copy_started"]["state"] == "abandoned"
    assert len(w.events) == 1 and f"run {full} of SRV_FULL: abandoned" in w.said("Repository upkeep")


def test_an_offload_pass_waits_the_entrys_pause_in_silence(nights):
    w = nights(offload=_offload(retry_interval_seconds=3600))
    w.encrypt_fails = {"APPDB1_0.bak"}
    full = w.run("full")

    entry = O.entries_from_jobs([w.jobs["full"]])[0]

    assert BR.open_repository_steps(w.catalog, entry, taken=set(), busy=False) == []
    entry = dataclasses.replace(entry, offload=_offload(**AT_ONCE))
    assert {step["backup_run_id"] for step in BR.open_repository_steps(w.catalog, entry, taken=set(), busy=False)} == {full}
    assert BR.open_repository_steps(w.catalog, entry, taken={full}, busy=False) == []
    assert BR.open_repository_steps(w.catalog, entry, taken=set(), busy=True) == []


def test_a_failed_repository_step_waits_its_entrys_pause():
    """A LOG runs every few minutes: a repository that is down is not asked for the same FULL by each of them."""
    now = datetime(2026, 12, 19, 2, 0, tzinfo=timezone.utc)
    ended = [{"ended_at": (now - timedelta(seconds=600)).strftime("%Y-%m-%dT%H:%M:%SZ")}]

    assert BR.waits_until(ended, 3600, now=now) == "2026-12-19T02:50:00Z"
    assert BR.waits_until(ended, 600, now=now) == "" and BR.waits_until([{"ended_at": None}], 3600, now=now) == ""


# --------------------------------------------------------------------------- #
# A run the catalog could not be written for: recorded by its age (Q6)
# --------------------------------------------------------------------------- #
LATE, RECOVER = 1500, 86400


class _Unrecorded:
    """A FULL whose catalog could not be written ``age`` seconds ago, its receipt kept - and the server's disk as the
    next backup reads it."""

    def __init__(self, w, monkeypatch, *, age: int, store_row: bool = True, receipt_file: bool = True):
        self.w = w
        w.first_night = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=age, minutes=1)
        w.every = [dataclasses.replace(job, late_hash_window_seconds=LATE, unrecorded_recover_window_seconds=RECOVER)
                   for job in w.every]
        record = w.catalog.record_backup

        def refused(**_k):
            raise RuntimeError("the store did not answer")

        monkeypatch.setattr(w.catalog, "record_backup", refused)
        self.run_id = w.run("full")
        monkeypatch.setattr(w.catalog, "record_backup", record)
        [self.path] = list((w.runtime_dir / "receipts").glob("*.json"))
        self.receipt = json.loads(self.path.read_text(encoding="utf-8"))
        assert w.rows(self.run_id)["backup_done"]["state"] == "failed" and not w.catalog.backup_run_rows(self.run_id)
        if not store_row:
            with w.catalog.connect() as conn:
                conn.execute("UPDATE run_steps SET result_json = NULL WHERE backup_run_id = ?", (self.run_id,))
        if not receipt_file:
            self.path.unlink()
        self.disk = {file["host_path"]: {"path": file["host_path"], "sha256": file["sha256"], "mtime_utc": self.receipt["ended_at"],
                                         "size_bytes": file["size_bytes"]} for file in self.receipt["files"]}
        self.deleted: list[str] = []
        monkeypatch.setattr(B, "hash_on_its_server", self._read)
        monkeypatch.setattr(B, "discard_unproven", self._discard)

    def _read(self, job, rows, **_k):
        paths = {row["file_id"]: row["host_path"] for row in rows}
        return {}, paths, {"files": [self.disk[path] for path in paths.values() if path in self.disk], "unreadable": []}

    def _discard(self, catalog, job, row, item, *, late, because, **_k):
        self.deleted.append(row["file_name"])
        catalog.discard_unproven(int(row["file_id"]), why=because)
        return {"deleted": True, "reason": "deleted at its source (deleted); replaced by run 99 (started x)"}

    @property
    def files(self) -> list[dict]:
        return self.w.catalog.backup_run_rows(self.run_id)

    @property
    def step(self) -> dict:
        return self.w.rows(self.run_id)["backup_done"]

    def verifies(self) -> bool:
        """Every file's row held to its signatures and its entry's chain, as the copy to the repository holds it."""
        verdicts = self.w.catalog.file_verdicts([file["file_id"] for file in self.files])
        return bool(verdicts) and all(v.ok for v in verdicts.values()) and self.w.catalog.verify_row_chain()["broken"] == 0


@pytest.fixture
def unrecorded_run(nights, monkeypatch):
    return lambda **kwargs: _Unrecorded(nights(), monkeypatch, **kwargs)


def test_an_unrecorded_run_within_the_late_hash_window_is_recorded(unrecorded_run):
    u = unrecorded_run(age=600)

    diff = u.w.run("diff")

    assert (u.step["state"], u.step["recovered_by_backup_run_id"]) == ("recovered", diff)
    assert UR.LATE_HASH in u.step["error_text"] and "the store did not answer" in u.step["error_text"]
    assert len(u.files) == 2 and {file["checksum_taken_late_at"] for file in u.files} == {None}, (
        "its run took each checksum: the row is late, the checksum is not")
    assert u.verifies()
    assert all(file["offload_state"] == "verified" for file in u.files), "recorded, then carried to the repository"
    assert u.w.catalog.backup_run(u.run_id)["status"] == "DONE"
    assert not u.path.exists(), "its receipt is on its row; the file is done with"


def test_a_file_never_hashed_is_hashed_now_within_the_first_window_only(unrecorded_run):
    """Its run could neither hash it nor record it: the first window takes the hash read now, the second has nothing
    to hold it to."""
    stated, disk = {"size_bytes": 10, "sha256": None}, {"size_bytes": 10, "sha256": "a" * 64,
                                                        "mtime_utc": "2026-12-19T01:00:00Z"}
    ended = datetime(2026, 12, 19, 1, 0, tzinfo=timezone.utc)

    assert UR.differs(stated, disk, None, ended_at=ended, whole=False) == ""
    assert "holds no sha256" in UR.differs(stated, disk, None, ended_at=ended, whole=True)
    assert "after its backup ended" in UR.differs(stated, {**disk, "mtime_utc": "2026-12-19T01:00:01Z"}, None,
                                                  ended_at=ended, whole=False)


def test_a_file_its_run_could_not_hash_is_recorded_with_a_late_checksum_that_verifies(unrecorded_run):
    """One file of the receipt has no sha256: its row is written so, and the hash read now is a late one, signed."""
    u = unrecorded_run(age=600, store_row=False)
    unhashed = u.receipt["files"][0]["file_name"]
    u.receipt["files"][0]["sha256"] = None
    u.path.write_text(json.dumps(u.receipt), encoding="utf-8")

    u.w.run("diff")

    late = {file["file_name"]: file["checksum_late_gap_seconds"] for file in u.files}
    assert 600 <= late.pop(unhashed) < 660 and set(late.values()) == {None}
    assert {file["verdict"] for file in u.files} == {"ok"} and u.verifies()
    assert u.w.catalog.backup_run(u.run_id)["status"] == "DONE"
    assert {file["offload_state"] for file in u.files} == {"verified"}


def test_an_unrecorded_run_matching_its_receipt_within_a_day_is_recorded(unrecorded_run):
    u = unrecorded_run(age=40000)

    u.w.run("diff")

    assert u.verifies()
    assert u.step["state"] == "recovered" and UR.RECEIPT_MATCH in u.step["error_text"]
    assert {file["verdict"] for file in u.files} == {"ok"}


def test_one_file_differing_from_its_receipt_abandons_the_run(unrecorded_run):
    u = unrecorded_run(age=40000)
    changed = u.receipt["files"][1]
    u.disk[changed["host_path"]]["sha256"] = "b" * 64

    u.w.run("diff")

    assert u.step["state"] == "abandoned"
    assert changed["file_name"] in u.step["error_text"] and "replaced by run 99" in u.step["error_text"]
    assert sorted(u.deleted) == sorted(file["file_name"] for file in u.receipt["files"]), "the run's every file"
    assert {(file["verdict"], file["state"]) for file in u.files} == {("hash_failed", "pruned")}
    assert u.w.states(u.run_id) <= {"done", "abandoned"}, "its repository steps have nothing to carry"


def test_a_file_differing_from_its_receipt_is_never_recorded_even_when_young(unrecorded_run):
    u = unrecorded_run(age=600)
    u.disk[u.receipt["files"][0]["host_path"]]["size_bytes"] = 11

    u.w.run("diff")

    assert u.step["state"] == "abandoned" and "11 bytes now, 10 in its receipt" in u.step["error_text"]


def test_no_receipt_past_the_late_hash_window_abandons_the_run(unrecorded_run):
    u = unrecorded_run(age=40000, store_row=False, receipt_file=False)

    u.w.run("diff")

    assert u.step["state"] == "abandoned" and "no receipt of it is kept" in u.step["error_text"]
    assert not u.deleted and not u.files, "what it wrote is not known: nothing is recorded, nothing deleted"
    assert u.w.catalog.backup_run(u.run_id)["status"] == "ERROR"


def test_an_unrecorded_run_past_its_recover_window_is_abandoned_even_if_it_matches(unrecorded_run):
    u = unrecorded_run(age=90000)

    u.w.run("diff")

    assert u.step["state"] == "abandoned" and "unrecorded_recover_window_seconds (86400 s)" in u.step["error_text"]
    assert len(u.deleted) == 2


def test_the_tier_boundaries_are_inclusive():
    tiers = [UR.tier(age, late_seconds=LATE, recover_seconds=RECOVER) for age in (1500, 1501, 86400, 86401)]

    assert tiers == [UR.LATE_HASH, UR.RECEIPT_MATCH, UR.RECEIPT_MATCH, ""]


def test_the_receipt_survives_a_store_that_is_down(unrecorded_run):
    """The store was down: its row holds no receipt, the node's file does - and the next recovery reads it."""
    u = unrecorded_run(age=600, store_row=False)

    u.w.run("diff")

    assert u.step["state"] == "recovered" and {file["verdict"] for file in u.files} == {"ok"}


def test_a_server_that_cannot_be_read_leaves_the_run_open(unrecorded_run, monkeypatch):
    u = unrecorded_run(age=600)

    def unreachable(*_a, **_k):
        raise OSError("no route to host")

    monkeypatch.setattr(B, "hash_on_its_server", unreachable)
    diff = u.w.run("diff")

    assert u.step["state"] == "failed" and u.step["recoverable"] == "yes" and not u.files
    assert u.path.exists() and u.w.rows(diff)["backup_process_done"]["state"] == "done"


def test_a_run_whose_process_died_is_left_to_its_entrys_next_run(unrecorded_run, monkeypatch):
    """Its entry's next run takes in what a killed run wrote (2.2, 1.609): abandoned here, it would be said lost."""
    u = unrecorded_run(age=40000, store_row=False, receipt_file=False)
    monkeypatch.setattr(type(u.w.store), "fetch_job_run", lambda _self, _id: {"status": "TIMEOUT"}, raising=False)

    u.w.run("diff")

    assert u.step["state"] == "failed" and not u.w.said("Recover earlier")


# --------------------------------------------------------------------------- #
# The full a differential stands on: lost, or not (Q5)
# --------------------------------------------------------------------------- #
BASE, OLDER = 5000, 1000


def _full(checkpoint, *, verdict="ok", state="present", copy=None, name="APPDB_FULL.bak") -> dict:
    return {"file_name": name, "verdict": verdict, "state": state, "offload_state": copy, "pruned_by": "",
            "chain_checkpoint": None if checkpoint is None else str(checkpoint), "database_name": "APPDB"}


def test_a_failed_full_with_a_usable_base_is_not_taken_again():
    """Last night's full wrote nothing, so the engine's base is the older one - proven, on the repository."""
    assert LF.judge(OLDER, OLDER, [_full(OLDER, state="pruned", copy="verified")])[0] == LF.WHOLE


def test_the_catalog_and_the_engine_disagreeing_is_not_lost():
    """A full taken outside dbabrain is the engine's base: another full of ours would not bring it back."""
    state, why = LF.judge(BASE, BASE, [_full(OLDER, state="pruned")])

    assert state == LF.UNSURE and "a full the catalog does not hold (checkpoint LSN 5000)" in why


@pytest.mark.parametrize("base, newest, fulls, state", [
    (BASE, BASE, [_full(BASE, verdict="hash_failed", state="pruned"), _full(OLDER)], LF.LOST),
    (None, None, [], LF.LOST),
    (None, BASE, [_full(BASE, state="pruned")], LF.LOST),
    (None, BASE, [], LF.UNSURE),
    (None, None, [_full(OLDER)], LF.UNSURE),
    (BASE, BASE, [_full(BASE, verdict="hash_failed")], LF.UNSURE),
    (BASE, BASE, [_full(None)], LF.UNSURE),
    (BASE, BASE, [_full(BASE, state="damaged", copy="verified")], LF.WHOLE),
], ids=["its base was deleted unproven", "a new database", "restored, its full gone", "msdb names one we do not know",
        "a proven full, no base", "its base waits for its hash", "a proven full with no place",
        "damaged at its source, proven on the repository"])
def test_a_full_is_lost_only_where_both_records_say_so(base, newest, fulls, state):
    assert LF.judge(base, newest, fulls)[0] == state


class _Bases:
    """The nights' server with two databases, as its instance answers ``lost_full.BASES_SQL``."""

    def __init__(self, w, monkeypatch, rows):
        self.w = w
        scopes = {"full": BackupScope(databases=(), all_databases=True),
                  "diff": BackupScope(databases=("APPDB", "OTHER"), all_databases=False)}
        w.every = [dataclasses.replace(job, scope=scopes.get(job.level, job.scope)) for job in w.every]
        self.took = []
        execute = w._execute

        def seen(item, **kwargs):
            self.took.append((item.level, tuple(item.scope.databases) if item.scope else ()))
            return execute(item, **kwargs)

        monkeypatch.setattr(B, "execute_backup_job", seen)
        read = LF.read

        def answered(item, **kwargs):
            def run(command, request, **_k):
                if isinstance(rows, Exception):
                    raise rows
                return {"rows": rows}
            return read(item, **{**kwargs, "run": run})

        monkeypatch.setattr(LF, "read", answered)
        from dbabrain.lib.data_sources import request_fill

        monkeypatch.setattr(request_fill, "sql_connection", lambda *_a, **_k: {})


def test_a_lost_full_is_taken_again_before_the_diff(nights, monkeypatch):
    """APPDB has no full in either record; OTHER's base is proven: the full job runs for APPDB alone, then the DIFF."""
    w = nights()
    w.catalog.record_backup_file(
        server_id=w.job.server_id, backup_id="SRV_FULL", engine="sqlserver", database_name="OTHER",
        file_name="OTHER_FULL.bak", file_type="FULL", file_path="F:/BK/OTHER_FULL.bak", verdict="ok", size_bytes=1,
        checksum_after_backup="a" * 64, chain_checkpoint=str(BASE))
    b = _Bases(w, monkeypatch, [["APPDB", None, None], ["OTHER", str(BASE), str(BASE)]])

    diff = w.run("diff")

    assert b.took == [("full", ("APPDB",)), ("diff", ("APPDB", "OTHER"))]
    starts = [line for event in w.events if event["metadata"]["flow_title"].endswith("1. Backup process started")
              for line in event["metadata"]["flow_lines"]]
    assert any("taken now for SRV_DIFF/diff, whose full is lost" in line for line in starts)
    assert any("APPDB: neither the catalog nor msdb holds a full" in line for line in starts)
    assert any("the full of APPDB was lost: taken again just before, by SRV_FULL/full" in line for line in starts)
    kept = json.loads(w.rows(diff)["backup_recover_full"]["result_json"])["bases"]
    assert {one["database"]: one["state"] for one in kept} == {"APPDB": LF.LOST, "OTHER": LF.WHOLE}


def test_an_unreadable_source_never_decides_a_full_is_lost(nights, monkeypatch):
    w = nights()
    b = _Bases(w, monkeypatch, OSError("the instance is down"))

    diff = w.run("diff")

    assert [level for level, _databases in b.took] == ["diff"]
    assert "the full of APPDB is not established: not read - OSError: the instance is down" in w.said("process started")
    assert w.rows(diff)["backup_process_done"]["state"] == "done"


def test_a_full_that_just_failed_is_not_taken_again_by_every_retry_of_the_diff(nights, monkeypatch):
    w = nights()
    _Bases(w, monkeypatch, [])
    diff, full = w.every[1], dataclasses.replace(
        w.every[0], time_window=dataclasses.replace(w.every[0].time_window, retry_interval=1800))
    now = datetime(2026, 12, 19, 2, 0, tzinfo=timezone.utc)
    lost = {"databases": [{"database": "APPDB", "state": LF.LOST, "why": "held nowhere"}]}

    def taken(seconds_ago, jobs=(full,)):
        return LF.fulls_to_take(diff, lost, jobs=jobs, last_started=lambda _job: now - timedelta(seconds=seconds_ago),
                                now=now)

    assert taken(1799)[0] == [] and "tried again 1800 s after it" in taken(1799)[1][0]
    assert [job.scope.databases for job in taken(1800)[0]] == [("APPDB",)]
    none, said = taken(9999, jobs=(dataclasses.replace(full, active=False),))
    assert none == [] and "no active full job" in said[0]
