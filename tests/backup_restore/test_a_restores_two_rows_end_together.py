"""A restore whose process is dead is closed in both its rows, and one a person stops is stopped in both.

A restore writes two rows: its run (``job_runs``, the claim that refuses a second one of the entry) and its record in
the catalog (``restore_runs``). The sweep of ended runs closed the second alone; the first was closed only for an
entry of the pass's own configuration, and only by a pass on the same host. Two drills started by hand on a DBA's PC
and stopped at their word (2026-12-23) were closed in the catalog two minutes later and stayed running in
``job_runs``: their entries lived in the drill's own configuration, gone with it, and that PC runs no pass.

The rule of who may close what has not moved: proof that the process ended, never age, and never another host's run.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import cli, restore_stop, schedule
from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.db.store import DbaBrainStore
from dbabrain.lib import process_liveness, run_claim
from dbabrain.lib.config import DbaBrainConfig

HERE = socket.gethostname()
DEAD = 999_999_01
RESTORE, BACKUP, OFFLOAD = schedule.RESTORE_JOB_PREFIX, schedule.BACKUP_JOB_PREFIX, schedule.OFFLOAD_JOB_PREFIX


class _Node:
    """One host's store, with the runs a test puts into it."""

    def __init__(self, tmp_path, monkeypatch):
        self.config = DbaBrainConfig(log_dir=tmp_path / "logs", runtime_dir=tmp_path / "runtime",
                                     sqlite_path=tmp_path / "store.sqlite")
        self.store = DbaBrainStore(tmp_path / "store.sqlite")
        self.store.initialize()
        self.catalog = BackupCatalogStore(tmp_path / "store.sqlite")
        self.catalog.initialize()
        monkeypatch.setattr(DbaBrainStore, "from_config", classmethod(lambda cls, config, **_: self.store))
        monkeypatch.setattr(BackupCatalogStore, "from_config", classmethod(lambda cls, config, **_: self.catalog))
        monkeypatch.delenv("DBABRAIN_NODE_IDENTITY", raising=False)
        self.events: list[dict] = []
        monkeypatch.setattr("dbabrain.backup_restore.events.emit_backup_restore_event",
                            lambda **event: self.events.append(event))

    def job_run(self, job_code, *, pid=DEAD, started="1", host=HERE, node="", hours_ago=0.1):
        log_id, _started = schedule.start_run(store=self.store, job_code=job_code, message="started", metadata={})
        claim = run_claim.claim_fields(pid=pid, host=host, node=node, started=started)
        at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - hours_ago * 3600))
        with self.store.connect() as conn:
            conn.execute("UPDATE job_runs SET metadata_json = ?, host_name = ?, started_at = ?, created_at = ? "
                         "WHERE log_id = ?", (json.dumps(claim), host, at, at, log_id))
        return log_id

    def restore(self, restore_id="DRILL", *, pid=DEAD, started="1", host=HERE, node="", hours_ago=0.1):
        """Both rows of one restore, and a file it was copying."""
        log_id = self.job_run(schedule.restore_job_code(restore_id), pid=pid, started=started, host=host, node=node,
                              hours_ago=hours_ago)
        run_id = self.catalog.start_restore_run(
            action="restore", restore_id=restore_id, job_run_id=log_id, source_server_id="SRC-1",
            target_server_id="LAB-1", copy_max_retry=3, phase="restoring", node_host=host, claim_pid=pid,
            claim_node=node, claim_started=started)
        return log_id, run_id

    def job(self, log_id):
        with self.store.connect() as conn:
            return dict(conn.execute("SELECT * FROM job_runs WHERE log_id = ?", (log_id,)).fetchone())

    def run(self, run_id):
        with self.catalog.connect() as conn:
            return dict(conn.execute("SELECT * FROM restore_runs WHERE restore_run_id = ?", (run_id,)).fetchone())

    def open_rows(self):
        return ([int(row["log_id"]) for row in self.store.fetch_running_job_runs()],
                [int(row["restore_run_id"]) for row in self.catalog.open_restore_runs()])

    def sweep(self, *entries, kinds=(RESTORE,)):
        """What each pass does at its start."""
        reaped = schedule.reap_stale_runs(store=self.store, app_config=self.config, kinds=kinds,
                                          **schedule.timeouts_of(entries))
        schedule.close_ended_restore_runs(catalog=self.catalog, store=self.store)
        return reaped


@pytest.fixture
def node(tmp_path, monkeypatch):
    return _Node(tmp_path, monkeypatch)


def _entry(restore_id="DRILL", timeout=7200):
    return SimpleNamespace(job_code=schedule.restore_job_code(restore_id), notify={"chat": restore_id},
                           time_window=SimpleNamespace(timeout=timeout))


# --------------------------------------------------------------------------- #
# A run whose process is dead
# --------------------------------------------------------------------------- #
def test_a_dead_run_whose_entry_is_gone_is_closed_in_both_its_rows_and_alerts_nobody(node):
    log_id, run_id = node.restore()

    [reaped] = node.sweep()

    assert reaped["restore_id"] == "DRILL" and node.open_rows() == ([], [])
    job, run = node.job(log_id), node.run(run_id)
    assert job["status"] == "TIMEOUT" and job["finished_at"]
    assert job["message"].startswith(f"restore_id=DRILL ended without reporting: pid {DEAD} is gone on {HERE}")
    assert run["phase"] == "error" and run["error_text"].startswith("Abandoned: its process ended")
    assert node.events == [], "no entry names a chat for it"


def test_a_dead_run_whose_entry_is_there_is_closed_in_both_and_said_in_its_entrys_chat(node):
    log_id, _run_id = node.restore()

    node.sweep(_entry())

    assert node.open_rows() == ([], [])
    [event] = node.events
    assert (event["phase"], event["level"], event["notify"]) == ("TIMEOUT", "critical", {"chat": "DRILL"})
    assert "timed out" in node.job(log_id)["message"]


def test_an_entry_that_never_times_out_has_its_dead_run_closed_and_said(node):
    node.restore()

    node.sweep(_entry(timeout=0))

    assert node.open_rows() == ([], [])
    assert "ended without reporting" in node.events[0]["message"]


@pytest.mark.parametrize("entries", [(), (_entry(),)])
def test_a_living_run_keeps_both_its_rows_however_old_and_whatever_became_of_its_entry(node, entries):
    log_id, run_id = node.restore(pid=os.getpid(), started=process_liveness.process_start_marker(os.getpid()),
                                  hours_ago=500)

    assert node.sweep(*entries) == []
    assert node.open_rows() == ([log_id], [run_id])


@pytest.mark.parametrize("owner", [{"host": "another-host"}, {"host": "another-host", "node": "another-node"}])
def test_another_hosts_run_with_no_entry_here_is_left_however_old(node, owner):
    log_id, run_id = node.restore(**owner, hours_ago=5000)

    assert node.sweep() == []
    assert node.open_rows() == ([log_id], [run_id])


def test_a_pid_handed_on_to_another_process_does_not_keep_a_dead_run_open(node):
    node.restore(pid=os.getpid(), started="the start of a process long gone")

    node.sweep()

    assert node.open_rows() == ([], [])


def test_a_pass_closes_no_run_of_a_kind_it_does_not_speak_for(node):
    """A backup pass that closed a restore's row as one with no entry would close it without its alert."""
    log_id = node.job_run(schedule.restore_job_code("DRILL"))

    node.sweep(kinds=(BACKUP, OFFLOAD))

    assert node.open_rows()[0] == [log_id]


def test_a_restore_by_hand_is_not_refused_by_its_entrys_own_dead_run(node, tmp_path):
    """On a host with no pass nothing else closes it: the entry could never be restored again by hand."""
    config = tmp_path / "restore_config.json"
    config.write_text(json.dumps({"backup_restore": {"backups": [], "restores": []}}), encoding="utf-8")
    dead_log, dead_run = node.restore()

    _store, log_id = cli._claim_restore_by_id(node.config, SimpleNamespace(
        restore_id="DRILL", server_id="SRC-1", target_server_id="LAB-1"), config_path=str(config))

    assert node.open_rows() == ([log_id], []) and log_id != dead_log
    assert node.run(dead_run)["phase"] == "error"


def test_the_runs_of_a_kind_whose_entries_cannot_be_read_are_left(node, tmp_path):
    """Closed without knowing its entry, a configured restore's alert would be lost. Its catalog row has none."""
    log_id, _run_id = node.restore()
    config = tmp_path / "restore_config.json"
    config.write_text("{ cut short", encoding="utf-8")

    schedule.close_this_hosts_ended_runs(app_config=node.config, config_path=config, store=node.store)

    assert node.open_rows() == ([log_id], [])


@pytest.mark.parametrize("plan", ["backup", "offload"])
def test_a_plan_of_the_backups_or_of_the_repository_closes_nothing(node, monkeypatch, plan):
    from dbabrain.backup_restore import backup, offload, workflow

    touched: list[str] = []
    monkeypatch.setattr(schedule, "reap_stale_runs", lambda **_: touched.append("reap") or [])
    monkeypatch.setattr(schedule, "close_ended_restore_runs", lambda **_: touched.append("sweep") or [])
    monkeypatch.setattr(backup, "load_backup_jobs", lambda _path: [])
    monkeypatch.setattr(offload, "entries_to_offload", lambda _path: [
        SimpleNamespace(backup_id="B", timeout_seconds=60, first=SimpleNamespace(notify=None))])
    monkeypatch.setattr(workflow, "_next_entry_with_work", lambda *a, **k: None)

    for dry_run, expected in ((True, []), (False, ["reap"] if plan == "backup" else ["reap", "sweep"])):
        touched.clear()
        if plan == "backup":
            backup.plan_backup_pass(app_config=node.config, config_path="x", dry_run=dry_run)
        else:
            workflow.run_offloads(app_config=node.config, config_path="x", dry_run=dry_run)
        assert touched == expected


# --------------------------------------------------------------------------- #
# restore-stop
# --------------------------------------------------------------------------- #
@pytest.fixture
def working():
    """A process that works for ever, with a child of its own - and both ended after the test, whatever it did."""
    child = "import time; time.sleep(600)"
    process = subprocess.Popen([sys.executable, "-c", "import subprocess, sys, time; "
                                f"p = subprocess.Popen([sys.executable, '-c', {child!r}]); print(p.pid, flush=True); "
                                "time.sleep(600)"], stdout=subprocess.PIPE, text=True)
    child_pid = int(process.stdout.readline())
    started = process_liveness.process_start_marker(process.pid)
    yield SimpleNamespace(pid=process.pid, child=child_pid, started=started, process=process)
    process_liveness.stop_process_and_children(process.pid, started=started)
    process.kill()
    process.wait()
    process.stdout.close()


def _stop(node, tmp_path, restore_id="DRILL"):
    config = tmp_path / "restore_config.json"
    config.write_text(json.dumps({"backup_restore": {"backups": [], "restores": []}}), encoding="utf-8")
    return restore_stop.stop_restore(app_config=node.config, config_path=config, restore_id=restore_id,
                                     notify={"chat": "drills"})


def test_a_stopped_restore_ends_its_process_what_it_started_and_both_its_rows(node, tmp_path, working):
    log_id, run_id = node.restore(pid=working.pid, started=working.started)
    with node.catalog.connect() as conn:
        conn.execute("INSERT INTO run_steps (flow_kind_step_id, restore_run_id, kind_code, step_code, name, number, "
                     "state, recoverable) SELECT flow_kind_step_id, ?, 'a', 'b', 'Restore the full', 5, 'running', 'yes' "
                     "FROM flow_kind_steps LIMIT 1", (run_id,))

    answer = _stop(node, tmp_path)

    working.process.wait(timeout=10)
    assert not process_liveness.is_pid_alive(working.child)
    [stop] = answer["stops"]
    assert answer["running"] == 1 and answer["stopped"] is True
    assert (stop["job_run_ids"], stop["restore_run_ids"], stop["rows_closed"]) == ([log_id], [run_id], 2)
    assert node.open_rows() == ([], [])
    job, run = node.job(log_id), node.run(run_id)
    said = f"Restore DRILL stopped by the operator at step 5 (Restore the full) - pid {working.pid} on {HERE}"
    assert job["status"] == "ERROR" and job["message"].startswith(said) and job["error_text"] is None
    assert "What that step had started on LAB-1 was not looked at" in job["message"]
    assert json.loads(job["metadata_json"])["stopped_by_operator"]["pid"] == working.pid
    assert run["phase"] == "error" and run["ended_at"] and run["error_text"] == job["message"]
    [event] = node.events
    assert (event["level"], event["notify"], event["message"]) == ("warning", {"chat": "drills"}, job["message"])


def test_with_nothing_running_it_says_so(node, tmp_path):
    assert _stop(node, tmp_path) == {"restore_id": "DRILL", "running": 0, "stops": [], "stopped": False}


def test_a_run_whose_process_had_already_ended_is_closed_as_that_not_as_stopped(node, tmp_path):
    log_id, run_id = node.restore()

    assert _stop(node, tmp_path)["running"] == 0
    assert node.job(log_id)["status"] == "TIMEOUT" and "Abandoned" in node.run(run_id)["error_text"]


def test_a_run_of_another_host_is_left_and_the_host_named(node, tmp_path):
    log_id, run_id = node.restore(host="the-worker")

    answer = _stop(node, tmp_path)

    assert answer["stopped"] is False and node.open_rows() == ([log_id], [run_id])
    assert f"it runs on the-worker, not on {HERE}: run restore-stop there" in answer["stops"][0]["message"]


def test_a_process_that_works_for_another_entry_too_is_left(node, tmp_path, working):
    node.restore(pid=working.pid, started=working.started)
    node.job_run(schedule.offload_job_code("OTHER"), pid=working.pid, started=working.started)

    answer = _stop(node, tmp_path)

    assert answer["stopped"] is False and working.process.poll() is None
    assert f"{OFFLOAD}.OTHER too, which would end with it" in answer["stops"][0]["message"]


def test_a_row_that_does_not_say_which_process_it_is_ends_none(node, tmp_path, working):
    log_id, run_id = node.restore(pid=working.pid, started="")

    answer = _stop(node, tmp_path)

    assert working.process.poll() is None and node.open_rows() == ([log_id], [run_id])
    assert "nothing is ended on a guess" in answer["stops"][0]["message"]


def test_a_process_that_does_not_end_keeps_both_its_rows(node, tmp_path, working, monkeypatch):
    """The claim is what refuses a second restore into the same database: never released while its owner works."""
    log_id, run_id = node.restore(pid=working.pid, started=working.started)
    monkeypatch.setattr(process_liveness, "stop_process_and_children", lambda *a, **k: False)

    answer = _stop(node, tmp_path)

    assert answer["stopped"] is False and "NOT stopped" in answer["stops"][0]["message"]
    assert node.open_rows() == ([log_id], [run_id]) and node.events == []


def test_the_command_answers_what_it_stopped_and_exits_by_it(node, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "load_config", lambda _path: node.config)
    monkeypatch.setattr(cli, "patch_stdout", lambda *a, **k: None)
    monkeypatch.setattr(cli, "setup_app_logger", lambda *a, **k: None)
    config = tmp_path / "restore_config.json"
    config.write_text(json.dumps({"backup_restore": {"backups": [], "restores": []}}), encoding="utf-8")
    line = ["restore-stop", "--config", str(config), "--restore-id", "DRILL"]

    assert cli.main(line) == 0
    assert "DRILL has no running run - nothing to stop" in capsys.readouterr().out
    node.restore(host="the-worker")
    assert cli.main(line) == 1
    assert json.loads(capsys.readouterr().out)["stopped"] is False
