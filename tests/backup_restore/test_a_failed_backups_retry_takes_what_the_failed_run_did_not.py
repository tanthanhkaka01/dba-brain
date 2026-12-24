"""A failed backup's retry takes the databases the failed run did not, and only those.

One run backs up every database its job names, and ends failed when one of them could not be: the others have their
backup, proven. The retry then took all of them again, at every ``retry_interval``, until somebody mended the one -
eight databases backed up eight times in a night for one that failed. Each database follows the job's own schedule: it
is due again ``repeat_interval`` after the start of the run that backed it up, whatever became of another one.

The runs below go through the workflow's own door on a store and a catalog of their own; only the server is made up.
"""

from __future__ import annotations

import dataclasses
import json
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import backup as B
from dbabrain.backup_restore import chain_coordinates as chain_reader
from dbabrain.backup_restore import workflow
from dbabrain.backup_restore.server_metadata import ServerMetadataPlan
from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.db.store import DbaBrainStore
from dbabrain.lib import shared_objects
from dbabrain.lib.backup_scope import BackupScope
from dbabrain.lib.run_clock import RunClock
from dbabrain.lib.time_window import TimeWindow
from conftest import no_repository, patch_sql_runner

LOG = TimeWindow(repeat_interval=900, retry_interval=300, timeout=600)
DIFF = TimeWindow(repeat_interval=72000, retry_interval=1800, timeout=3600)


class _Server:
    """One SQL Server and its one backup job, with a clock of the test's own."""

    def __init__(self, monkeypatch, tmp_path, *, level: str, window: TimeWindow, names: tuple[str, ...] = (),
                 db_type: str = "sqlserver") -> None:
        self.began = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=3)
        self.now = self.began
        self.holds = ["APP", "HR", "WEB"]
        self.broken: set[str] = set()
        #: The databases of each run that wrote a file, in order.
        self.taken: list[list[str]] = []
        self.unproven: set[str] = set()
        self.events: list[dict] = []
        self.level, self.names = level, names
        self.store = DbaBrainStore(tmp_path / "store.sqlite")
        self.catalog = BackupCatalogStore(tmp_path / "store.sqlite")
        self.catalog.initialize()
        self.job = B.BackupJob(
            backup_id=f"SRV_{level.upper()}", job=level, level=level, db_type=db_type, server_id="ACME-192-0-2-9",
            script="mssql_backup_database.sh", backup_dir="/bk", cleanup_retention=864000, time_window=window,
            server_metadata=ServerMetadataPlan(), offload=no_repository(), scrub_files_per_run=0,
            scope=BackupScope(databases=names, all_databases=not names))
        monkeypatch.setattr(B, "DbaBrainStore", SimpleNamespace(from_config=lambda _config: self.store))
        monkeypatch.setattr(B, "_open_catalog", lambda _config: self.catalog)
        monkeypatch.setattr(B, "load_backup_jobs", lambda _path: B.BackupJobs([self.job]))
        monkeypatch.setattr(B, "resolve_backup_target", lambda *a, **k: None)
        monkeypatch.setattr(B, "export_for_backup", lambda *a, **k: None)
        monkeypatch.setattr(B, "execute_backup_job", self._execute)
        monkeypatch.setattr(B, "coordinates_after_run", lambda *a, **k: chain_reader.nothing_filled())
        monkeypatch.setattr(B, "_ransom_markers", lambda *a, **k: {"checked": True, "markers": [], "error": None})
        monkeypatch.setattr(B, "_adopt_dead_runs", lambda *a, **k: None)
        monkeypatch.setattr("dbabrain.backup_restore.certificate_take.held_thumbprints", lambda *a: "")
        monkeypatch.setattr(workflow, "_lost_fulls", lambda *a, **k: ({"databases": []}, [], ()))
        for module in (B, workflow):
            monkeypatch.setattr(module, "emit_backup_restore_event", lambda **k: self.events.append(k))
        monkeypatch.setattr(RunClock, "start", classmethod(lambda cls: cls(self._text(), time.monotonic())))
        real = B.schedule.is_due
        monkeypatch.setattr(B.schedule, "is_due", lambda **k: real(**{**k, "now": self.now}))

    def _text(self) -> str:
        return self.now.strftime("%Y-%m-%dT%H:%M:%SZ")

    def _execute(self, item, *, env_overrides=None, **_kwargs) -> B.BackupRunResult:
        """What the script does: each database it is to take, one file or one failure."""
        left = (env_overrides or {}).get("MSSQL_TAKEN_ALREADY", "").split("\n")
        files, failed = [], []
        for name in item.scope.databases or self.holds:
            if name in left:
                continue
            if name in self.broken:
                failed.append(name)
                continue
            kind = item.level.upper()
            file = f"{name}_{kind}_{self.now:%Y%m%d_%H%M%S}Z.bak"
            files.append({"database_name": name, "file_name": file, "file_type": kind, "path": f"/bk/{name}/{file}",
                          "host_path": f"/bk/{name}/{file}", "file_folder": f"/bk/{name}", "size_bytes": 1,
                          "sha256": "a" * 64 if name not in self.unproven else None, "engine_verify": "passed"})
        self.taken.append([file["database_name"] for file in files])
        return B.BackupRunResult(job=item, status="error" if failed else "done", exit_code=1 if failed else 0,
                                 duration_ms=1, stdout="", stderr="",
                                 error_text=f"one or more backups failed: {', '.join(failed)}" if failed else None,
                                 files=files)

    def pass_at(self, seconds: int, *, force: bool = False) -> list[list[str]]:
        """One pass, ``seconds`` after the first: what each run it started took."""
        self.now = self.began + timedelta(seconds=seconds)
        before = len(self.taken)
        workflow.run_backup(app_config=SimpleNamespace(sqlite_path=":memory:", runtime_dir=None), config_path="x",
                            force=force, offload=False)
        return self.taken[before:]

    def last_row(self):
        return self.store.fetch_latest_job_runs_by_job_code()[self.job.job_code]


@pytest.fixture
def server(monkeypatch, tmp_path):
    return lambda **kwargs: _Server(monkeypatch, tmp_path, **kwargs)


@pytest.mark.parametrize("level, names", [("diff", ()), ("diff", ("APP", "HR", "WEB")), ("full", ()), ("full", ("APP", "HR", "WEB"))])
def test_a_retry_takes_the_database_that_failed_and_no_other(server, level, names):
    srv = server(level=level, window=DIFF, names=names)
    srv.broken = {"HR"}

    assert srv.pass_at(0) == [["APP", "WEB"]]
    assert srv.pass_at(1800) == [[]], "HR alone is tried, and fails again"
    assert srv.last_row()["status"] == "ERROR" and "HR" in srv.last_row()["error_text"]
    srv.broken = set()
    assert srv.pass_at(3600) == [["HR"]]
    assert srv.last_row()["status"] == "DONE"


def test_the_retry_says_what_it_left_out_and_its_row_holds_its_declaration(server):
    srv = server(level="diff", window=DIFF)
    srv.broken = {"HR"}
    srv.pass_at(0)
    srv.pass_at(1800)

    said = [line for event in srv.events for line in event["metadata"].get("flow_lines") or ()]
    assert "- retry of a failed run - backed up already, not taken again: APP (run 1), WEB (run 1)" in said
    metadata = json.loads(srv.last_row()["metadata_json"])
    assert shared_objects.check_record("output_backup_run_metadata", metadata, where="t", in_config=False) == []
    assert [one["database"] for one in metadata["left_out"]["databases"]] == ["APP", "WEB"]


def test_a_log_keeps_every_other_databases_interval_while_one_fails(server):
    """The others' log is due every 900 s from their own last one - not every 300 s, and never later than 900."""
    srv = server(level="log", window=LOG)
    srv.broken = {"HR"}

    assert [srv.pass_at(at) for at in (0, 300, 600, 900, 1200, 1500, 1800)] == [
        [["APP", "WEB"]], [[]], [[]], [["APP", "WEB"]], [[]], [[]], [["APP", "WEB"]]]


def test_a_retry_that_worked_does_not_put_the_others_off(server):
    """Counted from its own start, the retry at 300 would have made the next log of APP and WEB 1200 s after theirs."""
    srv = server(level="log", window=LOG)
    srv.broken = {"HR"}
    srv.pass_at(0)
    srv.broken = set()

    assert srv.pass_at(300) == [["HR"]]
    assert srv.pass_at(600) == [], "nothing is due"
    assert srv.pass_at(900) == [["APP", "HR", "WEB"]]
    assert srv.pass_at(1200) == [], "a whole run is counted from itself"


def test_the_others_are_due_on_time_though_no_retry_falls_there(server):
    srv = server(level="log", window=TimeWindow(repeat_interval=900, retry_interval=400, timeout=600))
    srv.broken = {"HR"}

    assert [srv.pass_at(at) for at in (0, 400, 800, 900)] == [[["APP", "WEB"]], [[]], [[]], [["APP", "WEB"]]]


def test_a_backup_that_is_not_proven_is_taken_again(server):
    srv = server(level="full", window=DIFF)
    srv.unproven = {"WEB"}
    assert srv.pass_at(0) == [["APP", "HR", "WEB"]]
    assert "WEB" in srv.last_row()["error_text"]
    srv.unproven = set()

    assert srv.pass_at(1800) == [["WEB"]]


@pytest.mark.parametrize("now", ["state = 'pruned'", "engine_verify = 'not_run'"], ids=["deleted", "unknown to its engine"])
def test_a_backup_held_nowhere_any_more_is_taken_again(server, now):
    """Deleted before it was copied; or found on the disk after its run died, and nothing says the engine finished it."""
    srv = server(level="full", window=DIFF)
    srv.broken = {"HR"}
    srv.pass_at(0)
    with srv.catalog.connect() as conn:
        conn.execute(f"UPDATE backup_files SET {now} WHERE database_name = 'APP'")

    assert srv.pass_at(1800) == [["APP"]]


def test_a_run_after_one_that_worked_takes_every_database(server):
    srv = server(level="diff", window=DIFF)

    assert srv.pass_at(0) == [["APP", "HR", "WEB"]] == srv.pass_at(72000)


def test_a_person_who_starts_the_failed_job_gets_all_it_names(server):
    srv = server(level="diff", window=DIFF)
    srv.broken = {"HR"}
    srv.pass_at(0)

    assert srv.pass_at(60, force=True) == [["APP", "WEB"]]


def test_a_database_taken_off_the_job_since_is_no_part_of_its_retry(server):
    srv = server(level="diff", window=DIFF, names=("APP", "HR", "WEB"))
    srv.broken = {"HR"}
    srv.pass_at(0)
    srv.job = dataclasses.replace(srv.job, scope=BackupScope(databases=("HR", "WEB"), all_databases=False))
    srv.pass_at(1800)

    assert [one["database"] for one in json.loads(srv.last_row()["metadata_json"])["left_out"]["databases"]] == ["WEB"]


def test_a_retry_with_nothing_left_to_take_ends_the_round(server):
    """The failed database is gone from the instance: the others are not taken again to learn it."""
    srv = server(level="diff", window=DIFF)
    srv.broken = {"HR"}
    srv.pass_at(0)
    srv.holds.remove("HR")

    assert srv.pass_at(1800) == [[]] and srv.last_row()["status"] == "DONE"
    assert srv.pass_at(3600) == []


def test_an_engine_that_backs_up_the_whole_instance_takes_it_again(server):
    srv = server(level="full", window=DIFF, db_type="postgresql")
    srv.broken = {"HR"}

    assert srv.pass_at(0) == [["APP", "WEB"]] == srv.pass_at(1800)


def test_a_full_taken_for_a_differential_leaves_the_full_jobs_schedule_where_it_was(server, monkeypatch):
    """A differential whose full is lost has it taken first, of that database alone. Counted as the full job's run,
    it put the next full of every other database off - past its window, when that window is short, by a week."""
    srv = server(level="full", window=TimeWindow(repeat_interval=72000, retry_interval=1800, timeout=3600))
    srv.pass_at(0)
    full = srv.job
    diff = dataclasses.replace(full, backup_id="SRV_DIFF", job="diff", level="diff",
                               time_window=TimeWindow(repeat_interval=-1))
    lost = dataclasses.replace(full, scope=BackupScope(databases=("HR",), all_databases=False))
    monkeypatch.setattr(B, "load_backup_jobs", lambda _path: B.BackupJobs([full, diff]))
    asked = [({"databases": []}, [lost], ())]
    monkeypatch.setattr(workflow, "_lost_fulls", lambda *a, **k: asked.pop() if asked else ({"databases": []}, [], ()))
    monkeypatch.setattr("dbabrain.backup_restore.lost_full.why_taken", lambda *a: ["taken for the differential"])
    srv.now = srv.began + timedelta(seconds=60000)
    before = len(srv.taken)
    workflow.run_backup(app_config=SimpleNamespace(sqlite_path=":memory:", runtime_dir=None), config_path="x",
                        backup_id="SRV_DIFF", force=True, offload=False)
    assert srv.taken[before:] == [["HR"], ["APP", "HR", "WEB"]]

    assert srv.pass_at(72000) == [["APP", "HR", "WEB"]]
