"""Stopping a running backup stops its driver on the host first, then its sessions (0.34.0, 1.238).

Why it matters: on a production SQL Server (2026-10-29) the operator said "stop it" to a manual FULL, and the
engine session doing the backup was killed. The script driving it went through its database list,
reconnected a second later and backed up the next database - 548 GB from and onto the drive holding
the data file - for another hour, slowing the application's bulk inserts. It was finally stopped by
ending the run's WinRM host and its sqlcmd, by pid and parent.

So every run carries a tag (``DBABRAIN_RUN_TAG``, ``<backup_id>_<job_runs id>``):
- its script writes its own pid under it;
- every sqlcmd of the run names its session ``host_name = dbabrain:<tag>``;
- ``backup-stop`` ends that process tree, then those sessions - never a native job's backup on the
  same instance;
- a pid is ended only when that process started before the pid file was written, so a stale file
  never ends a stranger;
- the run's row then says *stopped by the operator*, and the runner leaves that row alone.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import receipt_result, stop_step

from dbabrain.backup_restore import backup as backup_module
from dbabrain.common.backup import stop
from dbabrain.lib import backup_run, script_receipt
from tests.backup_restore.test_every_backup_run_records_its_files_and_their_checksums import (  # noqa: F401 - the fixture
    _job, _scheduled, catalog)

SCRIPTS = Path("dbabrain/common/backup_scripts")


# --------------------------------------------------------------------------- #
# The tag
# --------------------------------------------------------------------------- #
def test_a_runs_tag_is_its_backup_id_and_its_row_and_safe_on_a_host():
    assert backup_run.run_tag("ACME_MSSQL_SALES_FULL", 8812) == "ACME_MSSQL_SALES_FULL_8812"
    assert backup_run.run_tag("odd id/with spaces;", 7) == "odd_id_with_spaces__7"
    assert backup_run.RUN_TAG_RE.match(backup_run.run_tag("x" * 300, 1))


def test_every_scheduled_run_hands_its_script_the_tag(monkeypatch, catalog):  # noqa: F811
    seen: dict = {}
    _scheduled(monkeypatch, catalog, _job(), [], seen_env=seen)
    assert seen[backup_run.RUN_TAG_ENV] == "ACME_250_APPDB_1", "<backup_id>_<job_runs id>"


# --------------------------------------------------------------------------- #
# The scripts: a pid file under the tag, and sqlcmd sessions named by it
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("script", sorted(str(p) for p in SCRIPTS.glob("*/*.sh") if p.parent.name != "stop")
                         + [str(SCRIPTS / "sqlserver" / "mssql_backup_database.ps1")])
def test_every_backup_script_writes_its_pid_under_the_tag_and_removes_it(script):
    text = Path(script).read_text(encoding="utf-8")
    assert "DBABRAIN_RUN_TAG" in text and "dbabrain_runs" in text
    assert ("trap 'rm -f \"$run_file\"' EXIT" in text) or (text.count("Remove-RunFile") >= 3), \
        "removed on exit - the PowerShell one on each of its exits"


def test_every_sqlcmd_of_a_sql_server_run_names_its_session_by_the_tag():
    ps1 = (SCRIPTS / "sqlserver" / "mssql_backup_database.ps1").read_text(encoding="utf-8")
    assert ps1.count("+ (Get-TrustFlag) + $runHost") == ps1.count("+ (Get-TrustFlag)") >= 3
    assert "@('-H', \"dbabrain:$($env:DBABRAIN_RUN_TAG)\")" in ps1
    sh = (SCRIPTS / "sqlserver" / "mssql_backup_database.sh").read_text(encoding="utf-8")
    assert sh.count("-S localhost") == sh.count('-S localhost ${run_host[@]+"${run_host[@]}"}') >= 3
    assert 'run_host=(-H "dbabrain:${DBABRAIN_RUN_TAG}")' in sh


@pytest.mark.skipif(shutil.which("bash") is None, reason="no bash on this machine")
@pytest.mark.parametrize("script", sorted(p.as_posix() for p in SCRIPTS.glob("*/*.sh")))
def test_every_bash_script_still_parses(script):
    assert subprocess.run(["bash", "-n", script], capture_output=True).returncode == 0


# --------------------------------------------------------------------------- #
# common.cli backup-stop
# --------------------------------------------------------------------------- #
def test_the_stop_lines_read_as_one_answer():
    answer = stop.parse_stop_lines("\n".join([
        "noise", stop_step("pid_file", pid=11488, found=True), stop_step("process_killed", pid=14344),
        stop_step("process_killed", pid=11488), stop_step("process_checked", pid=11488, alive=False),
        stop_step("session_killed", session_id=508, database="SALESDB"),
        stop_step("session_left", session_id=77, database="HR"), receipt_result()]))
    assert answer["problems"] == []
    assert answer["pid"] == 11488 and answer["killed"] == [14344, 11488] and answer["process_alive"] is False
    assert answer["sessions_killed"] == [{"session_id": 508, "database": "SALESDB"}]
    assert answer["sessions_left"] == [{"session_id": 77, "database": "HR"}]


@pytest.mark.parametrize("runtime, marker", [("windows", "Get-WmiObject Win32_Process"), ("linux", "pgrep -P")])
def test_the_hosts_platform_picks_the_stop_and_only_the_runs_login_travels(monkeypatch, runtime, marker):
    sent: dict = {}

    def run_script(host, script, *, env=None, timeout=None):
        sent.update(script=script, env=env, timeout=timeout)
        return {"exit_code": 0, "stdout": stop_step("pid_file", found=False) + "\n" + receipt_result() + "\n",
                "stderr": ""}

    monkeypatch.setattr(stop, "run_script", run_script)
    data = stop.stop_backup({"run_tag": "ACME_SALES_9", "db_type": "sqlserver", "timeout_seconds": 120,
                             "host": {"runtime": runtime, "host": "192.0.2.245"},
                             "env": {"MSSQL_USER": "u", "MSSQL_PASSWORD": "p", "BACKUP_ENCRYPTION_PASSWORD": "x"}})
    assert marker in sent["script"]
    assert sent["env"] == {"MSSQL_USER": "u", "MSSQL_PASSWORD": "p", "DBABRAIN_RUN_TAG": "ACME_SALES_9",
                           "DB_TYPE": "sqlserver"}, "the backup's other secrets never reach the stop"
    assert data["stopped"] is True and data["pid_file"] == "missing"


def test_a_session_still_open_means_not_stopped(monkeypatch):
    monkeypatch.setattr(stop, "run_script", lambda *a, **k: {
        "exit_code": 0, "stdout": "\n".join([stop_step("pid_file", pid=5, found=True),
                                             stop_step("process_checked", pid=5, alive=False),
                                             stop_step("session_left", session_id=77, database="HR"), receipt_result()])})
    data = stop.stop_backup({"run_tag": "T_1", "db_type": "sqlserver", "host": {"runtime": "linux"},
                             "timeout_seconds": 120})
    assert data["stopped"] is False and data["sessions_left"][0]["session_id"] == 77


@pytest.mark.parametrize("tag", ["", "a b", "x';DROP", "../etc", "x" * 101])
def test_a_tag_that_could_reach_a_path_or_a_sql_literal_is_refused(tag):
    with pytest.raises(stop.BackupStopError, match="run_tag is required"):
        stop.stop_backup({"run_tag": tag, "db_type": "sqlserver", "host": {}, "timeout_seconds": 120})


@pytest.mark.parametrize("request_timeout", [{}, {"timeout_seconds": None}, {"timeout_seconds": 5},
                                             {"timeout_seconds": True}, {"timeout_seconds": "120"}])
def test_a_stop_states_how_long_it_may_take(request_timeout):
    """1.518 phase 4: a common.cli request states its own limits - the backup entry's stop_timeout_seconds;
    120 was this code's own, and a stop taking longer than nobody decided is not a stop anyone chose."""
    with pytest.raises(stop.BackupStopError, match="timeout_seconds is required"):
        stop.stop_backup({"run_tag": "T_1", "db_type": "sqlserver", "host": {}, **request_timeout})


def test_the_old_spelling_of_the_stops_limit_is_refused_by_name():
    with pytest.raises(stop.BackupStopError, match="timeout is timeout_seconds"):
        stop.stop_backup({"run_tag": "T_1", "db_type": "sqlserver", "host": {}, "timeout": 120,
                          "timeout_seconds": 120})


@pytest.mark.skipif(os.name != "nt", reason="the PowerShell stop, run for real, needs Windows")
def test_the_windows_stop_ends_a_real_runs_tree_and_never_a_stale_pids_process():
    """The script itself, on this machine: a stand-in run and its child are ended; a pid file naming a
    process that started after the file was written ends nothing."""
    tag = f"PYTEST_STOP_{os.getpid()}"
    run_dir = Path(tempfile.gettempdir()) / "dbabrain_runs"
    run_dir.mkdir(exist_ok=True)
    pid_file = run_dir / f"{tag}.pid"
    runner = (f"Set-Content -LiteralPath '{pid_file}' -Value $PID -Encoding ASCII; "
              "& ping.exe -n 60 127.0.0.1 > $null")
    run = subprocess.Popen(["powershell", "-NoProfile", "-Command", runner],
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        for _ in range(50):
            if pid_file.exists():
                break
            time.sleep(0.2)
        time.sleep(1)
        out = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                              str(SCRIPTS / "stop" / "backup_stop.ps1")],
                             env={**os.environ, "DBABRAIN_RUN_TAG": tag, "DB_TYPE": "postgresql"},
                             capture_output=True, text=True, timeout=60).stdout
        answer = stop.parse_stop_lines(out)
        assert answer["pid"] == run.pid and run.pid in answer["killed"] or answer["killed"], out
        assert run.wait(timeout=10) is not None and answer["process_alive"] is False
        assert not pid_file.exists()

        late = subprocess.Popen(["ping.exe", "-n", "30", "127.0.0.1"], stdout=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        pid_file.write_text(str(late.pid), encoding="ascii")
        old = time.time() - 600
        os.utime(pid_file, (old, old))
        out = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                              str(SCRIPTS / "stop" / "backup_stop.ps1")],
                             env={**os.environ, "DBABRAIN_RUN_TAG": tag, "DB_TYPE": "postgresql"},
                             capture_output=True, text=True, timeout=60).stdout
        assert stop.parse_stop_lines(out)["killed"] == [] and late.poll() is None, \
            "a process started after the pid file was written is someone else's"
        late.kill()
    finally:
        if run.poll() is None:
            run.kill()
        pid_file.unlink(missing_ok=True)


# --------------------------------------------------------------------------- #
# The app: the row says "stopped by the operator", and the runner leaves it
# --------------------------------------------------------------------------- #
def test_a_stop_closes_the_running_row_as_stopped_and_the_runner_leaves_it(tmp_path, monkeypatch):
    from dbabrain.db.job_runs import JobRun
    from dbabrain.db.store import DbaBrainStore

    store = DbaBrainStore(tmp_path / "store.sqlite")
    store.initialize()
    job = SimpleNamespace(backup_id="ACME_MSSQL_SALES_FULL", job="full", label="ACME_MSSQL_SALES_FULL/full",
                          job_code="backup_restore.backup.ACME_MSSQL_SALES_FULL.full", notify={},
                          stop_timeout_seconds=90)
    log_id = store.insert_job_run(JobRun(job_code=job.job_code, claim_key=job.job_code, level="logging",
                                         status="RUNNING", message="started", started_at="2026-10-29T06:02:15Z",
                                         host_name="node", metadata={"backup_id": job.backup_id}))
    asked: list = []
    events: list = []
    monkeypatch.setattr(backup_module, "load_backup_jobs", lambda _p: [job])
    monkeypatch.setattr(backup_module, "DbaBrainStore", SimpleNamespace(from_config=lambda _c: store))
    monkeypatch.setattr(backup_module, "resolve_backup_target", lambda *a, **k: None)
    monkeypatch.setattr(backup_module, "_backup_request", lambda *a, **k: {
        "db_type": "sqlserver", "host": {"runtime": "windows", "host": "192.0.2.245"},
        "env": {"MSSQL_USER": "u", "MSSQL_PASSWORD": "p"}})
    monkeypatch.setattr(backup_module.common_cli, "run_allowing_failure", lambda command, request, **_kw: (
        asked.append((command, request)) or (True, {
            "stopped": True, "pid": 11488, "killed": [14344, 11488], "process_alive": False,
            "sessions_killed": [{"session_id": 508, "database": "SALESDB"}], "sessions_left": []}, "")))
    monkeypatch.setattr(backup_module, "emit_backup_restore_event", lambda **k: events.append(k))

    summary = backup_module.stop_backup_run(app_config=None, config_path="x", backup_id=job.backup_id)

    assert asked[0][0] == "backup-stop" and asked[0][1]["run_tag"] == f"ACME_MSSQL_SALES_FULL_{log_id}"
    assert asked[0][1]["timeout_seconds"] == 90, "the entry's stop_timeout_seconds, never the code's"
    assert summary["stopped"] is True and summary["running"] == 1
    row = store.fetch_job_run(log_id)
    assert row["status"] == "ERROR" and "stopped by the operator - 2 process(es), 1 session(s) ended" in row["message"]
    assert json.loads(row["metadata_json"])["stopped_by_operator"]["sessions_killed"][0]["session_id"] == 508
    assert events[0]["level"] == "warning"
    assert backup_module._stopped_by_operator(store, log_id) is True, \
        "the runner, returning from the killed script, finds the row closed and leaves it"
    assert backup_module.stop_backup_run(app_config=None, config_path="x", backup_id=job.backup_id)["running"] == 0


def _stop_with_sqlcmd(tmp_path, sqlcmd_body: str):
    import shutil
    import subprocess

    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("needs bash")
    fake = tmp_path / "sqlcmd"
    fake.write_text("#!/bin/bash\n" + sqlcmd_body + "\n", encoding="utf-8", newline="\n")
    fake.chmod(0o755)
    script = (Path(__file__).resolve().parents[2] / "dbabrain" / "common" / "backup_scripts" / "stop"
              / "backup_stop.sh").read_text(encoding="utf-8")
    # Run under its own PATH so `sqlcmd` is the fake; no pid file, no container.
    env = {"DBABRAIN_RUN_TAG": "ENTRY_1.full.42", "DB_TYPE": "sqlserver", "MSSQL_USER": "u",
           "MSSQL_PASSWORD": "p", "PATH": f"{tmp_path.as_posix()}:/usr/bin:/bin", "TMPDIR": tmp_path.as_posix()}
    harness = script.replace("sleep 3", ":").replace(
        "for candidate in /opt/mssql-tools18/bin/sqlcmd /opt/mssql-tools/bin/sqlcmd sqlcmd; do",
        "for candidate in sqlcmd; do")
    return subprocess.run([bash, "-s"], input=harness.encode(), capture_output=True, timeout=60, env=env)


def test_a_login_that_fails_is_not_read_as_no_session_left(tmp_path):
    # 2.2, 1.615: sqlcmd's exit code was never read - a failed login listed nothing, and the stop said every
    # session was gone while they ran on.
    result = _stop_with_sqlcmd(tmp_path, "echo \"Login failed for user 'u'.\"; exit 1")

    assert result.returncode == 2
    assert b'"status":"ok"' not in result.stdout
    reason = script_receipt.error_reason(result.stderr.decode())
    assert "could not list the run's sessions" in reason and "Login failed" in reason


def test_a_session_on_a_database_with_a_space_is_one_row(tmp_path):
    result = _stop_with_sqlcmd(tmp_path, 'case "$*" in *KILL*) exit 0;; *) echo "57|Sales DB";; esac')

    answer = stop.parse_stop_lines(result.stdout.decode())
    assert answer["problems"] == [] and script_receipt.ended_ok(result.stdout.decode())
    assert answer["sessions_killed"] == [{"session_id": 57, "database": "Sales DB"}]
    assert answer["sessions_left"] == [{"session_id": 57, "database": "Sales DB"}]
