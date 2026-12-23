"""A restore reports every step it takes, in order - and each step is a `common.cli` command.

Read in Telegram on 2026-09-25, a PostgreSQL drill said *started*, *copy started*, *copy
finished*, *finished status=done*, and nothing else. The operator asked where the restore was,
where the verify was, then the delete and the metadata, then asked for the steps to be split:
"not one long command - common cli copy, common cli verify, common cli metadata ...".

Behind the silence, the script path (PostgreSQL, Oracle, container SQL Server) did less than
the SQL Server engine path around the same work:

* no event between COPY_DONE and END - an Oracle DUPLICATE is minutes, a large one hours;
* no VERIFY_START / VERIFY_DONE, which the engine path has said since 2026-09-15;
* its staging cleanup ran inside the copy - before the restore, and even for a drill that then
  failed - and said nothing but a count in COPY_DONE's metadata;
* no instance metadata at all: the move onto `restore_by_id` (2.69.52) left the replay behind;
* an END of `status=done`, without what was restored or whether it opened, and without the
  warning a "done with a warning" is about.

The copy and the cleanup were also the two steps that were not `common.cli` commands: the app
opened its own SSH sessions for them. They became `backup-chain`, `copy-backup-dir` and
`prune-staged-backups` that day; since 0.38.0 (1.329) the copy is `prepare-staging` (the plan, then
the staging made ready), `copy-files` (the bytes, each file with its size and sha256) and
`finish-staging`, and the delete is a `list-files` followed by verified deletes - each still a
command of its own, which is what was asked for.

The scenario, success first, then each way it stops:

    START  COPY_START COPY_DONE  METADATA(pre)  RESTORE_START RESTORE_STEP... RESTORE_DONE
           VERIFY_START VERIFY_DONE  METADATA(post)  DELETE_START DELETE_DONE  END

``RESTORE_STEP`` since 0.39.0 (1.370): one per step of the chain as it finishes - the full, the
differential, the logs - where there was one line for all of them.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from conftest import landing_of, no_repository
from dbabrain.backup_restore import events, restore_by_id, restore_script, workflow
from dbabrain.backup_restore.server_metadata import ServerMetadataPlan
from dbabrain.common import backup_copy
from dbabrain.lib import restore_space
from dbabrain.lib.integrity import RestoreIntegrity

# Its restore targets are lab machines the tests do not list in an inventory; a target whose
# environment nothing states is refused since 0.39.0 (D-39.6) - see tests/conftest.py.
pytestmark = pytest.mark.usefixtures("restore_targets_are_lab")

# The rows of the kind's list since 2.5.0 (2.2.0.5), as the workflow runs and says them - the last is its caller's:
# a PostgreSQL restore is 1 started, 2 copy, 3 metadata before (off: the entry's server_metadata.enabled), 4 its
# chain - a start and a done per operation -, 5 the check, 6 metadata after (off), 7 the plain files. Each phase is
# the row's step function and the event.
SUCCESS = ["START", "RESTORE_COPY_START", "RESTORE_COPY_DONE", "RESTORE_METADATA_BEFORE_SKIP", "RESTORE_CHAIN_START",
           "RESTORE_CHAIN_DONE", "RESTORE_CHECK_START", "RESTORE_CHECK_DONE", "RESTORE_METADATA_AFTER_SKIP",
           "RESTORE_PLAIN_FILES_CLEARED_DONE"]


def _job(db_type="postgresql", *, remote=True, metadata=False):
    return SimpleNamespace(
        restore_id="LAB_A_TO_B", db_type=db_type, label=f"LAB_A_TO_B ({db_type})", action="restore",
        oracle_restore_method="rman" if db_type == "oracle" else "",
        server_id="LAB-192-0-2-49", target_server_id="LAB-192-0-2-50",
        target_container="PG_LAB_B", is_remote=remote, env={}, env_secrets={},
        backup_dir="/b/PG_LAB_A", source_backup_host_dir="/b/PG_LAB_A",
        target_backup_dir="/b/pg_restore_from_a", target_visible_dir="/b/pg_restore_from_a",
        cleanup_retention=259200, copy_mode="auto", space_check=restore_space.SpaceCheck(),
        staging_copy_timeout_seconds=86400, hash_timeout_seconds=3600, staging_listing_timeout_seconds=600, staging_stall_seconds=300,
        copy_selection="chain", copy_recent_hours=24, staging_marker="",
        integrity=RestoreIntegrity(copy_retry_interval_seconds=0),
        # What a SQL Server entry states it restores (1.362): every database of the folder - or, where its metadata
        # replays Agent jobs after the databases, the one database its plan lands, by name (2.7.0.9: the jobs follow
        # the databases it lands, and every database is the one choice's to name).
        landing=landing_of("APPDB") if metadata else landing_of(),
        server_metadata=ServerMetadataPlan(enabled=metadata, phases=("pre-database", "post-database")))


PG_PLAN = [
    {"op": "restore-diff", "request": {"db_type": "postgresql", "wal_dir": "/b/wal",
                                       "backup_paths": ["/b/base/20260925T0047Z_FULL",
                                                        "/b/base/20260925T0600Z_INCR"]}},
    {"op": "verify-restore", "request": {"db_type": "postgresql"}},
]


@pytest.fixture
def drill(monkeypatch):
    """Run restore_by_id with every host call faked; return (events, ops run, calls made)."""
    state = {"events": [], "ops": [], "calls": []}

    def run(job, *, plan=PG_PLAN, verify_ok=True, fail_op=None, copy_fails=False,
            point_in_time="", metadata_report=None):
        monkeypatch.setattr(restore_script, "load_script_restores", lambda _p=None: [job])
        monkeypatch.setattr(restore_by_id, "_host_block", lambda j, **_: {"host": "h"})
        monkeypatch.setattr(restore_by_id, "assert_target_is_not_source", lambda *a, **k: None)
        monkeypatch.setitem(restore_by_id._PLANNERS, job.db_type, lambda *a, **k: plan)
        monkeypatch.setattr("dbabrain.backup_restore.backup.resolve_ssh_target",
                            lambda *a, **k: SimpleNamespace(host="h", port=22, username="u",
                                                            container_name="c", key_file=None))

        def transfer(*a, **k):
            state["calls"].append(("copy", k.get("prune"), k.get("point_in_time")))
            if copy_fails:
                raise RuntimeError("prepare-staging failed: target not writable")
            return {"copied": 3, "skipped": 1, "bytes_copied": 99, "include": ["base/x", "wal/"],
                    "removed_absent_at_source": 0}

        def execute(op, request):
            state["ops"].append(op)
            if op == fail_op:
                raise restore_by_id.RestoreByIdError(f"{op} failed: RMAN-06054")
            if op == "verify-restore":
                return {"ok": verify_ok, "checked": 2, "failed": 0 if verify_ok else 1}
            return {"ok": True}

        def replay(job, *, phase, data_dir=None, on_phase=None, restored=None):
            state["calls"].append(("metadata", phase))
            return "", (metadata_report or {"ok": True, "target": "PG_LAB_B"})

        monkeypatch.setattr(restore_script, "transfer_backup_to_target", transfer)
        monkeypatch.setattr(restore_script, "prune_staged_backups",
                            lambda *a, **k: state["calls"].append(("prune",))
                            or {"ran": True, "pruned": 4, "retention_seconds": 259200})
        monkeypatch.setattr(restore_script, "replay_metadata_phase", replay)
        monkeypatch.setattr(restore_by_id, "_execute", execute)
        request = {"restore_id": job.restore_id,
                   **({"point_in_time": point_in_time} if point_in_time else {})}
        # The workflow calls each step and says it (0.40.0, 1.375): its messages are what is read here.
        monkeypatch.setattr(workflow, "emit_backup_restore_event",
                            lambda **k: state["events"].append((k["phase"], k["message"])))
        say = workflow._RestoreSay(app_config=None, logger=None, notify=None, metadata={},
                                   restore_id=job.restore_id, target=job.target_server_id, source=job.server_id)
        return workflow.run_restore_by_id(request, say=say)

    run.state = state
    return run


def _phases(drill):
    return [phase for phase, _ in drill.state["events"]]


def _said(drill, phase):
    return next(message for p, message in drill.state["events"] if p == phase)


# --------------------------------------------------------------------------- #
# The scenario
# --------------------------------------------------------------------------- #
def test_a_remote_restore_reports_copy_metadata_restore_verify_and_delete_in_that_order(drill):
    outcome = drill(_job())

    assert _phases(drill) == SUCCESS
    assert drill.state["ops"] == ["restore-diff", "verify-restore"]
    assert outcome["verify"] == {"checked": 2, "failed": 0}


def test_the_delete_runs_after_the_verify_and_not_inside_the_copy(drill):
    drill(_job())

    assert ("copy", False, "") in drill.state["calls"], "the copy must leave the prune to the caller"
    assert drill.state["calls"].index(("prune",)) == len(drill.state["calls"]) - 1


def test_an_in_place_restore_has_no_copy_and_no_delete(drill):
    drill(_job(remote=False))

    # The copy and the plain files said as having nothing to act on: the target reads the source's own folder.
    assert _phases(drill) == ["START", "RESTORE_COPY_SKIP", "RESTORE_METADATA_BEFORE_SKIP", "RESTORE_CHAIN_START",
                              "RESTORE_CHAIN_DONE", "RESTORE_CHECK_START", "RESTORE_CHECK_DONE",
                              "RESTORE_METADATA_AFTER_SKIP", "RESTORE_PLAIN_FILES_CLEARED_SKIP"]
    assert "2. Copy to LAB-192-0-2-50: none" in drill.state["events"][1][1]
    assert "reads the source's own folder" in drill.state["events"][1][1]


def test_a_failed_copy_stops_at_copy_start(drill):
    with pytest.raises(RuntimeError, match="not writable"):
        drill(_job(), copy_fails=True)

    assert _phases(drill) == ["START", "RESTORE_COPY_START"]
    assert drill.state["ops"] == []


def test_a_failed_restore_step_stops_before_the_verify_and_deletes_nothing(drill):
    with pytest.raises(restore_by_id.RestoreByIdError, match="RMAN-06054"):
        drill(_job(), fail_op="restore-diff")

    assert _phases(drill) == ["START", "RESTORE_COPY_START", "RESTORE_COPY_DONE", "RESTORE_METADATA_BEFORE_SKIP",
                              "RESTORE_CHAIN_START"]
    assert ("prune",) not in drill.state["calls"]


def test_a_failed_verify_is_announced_then_fails_the_run_and_deletes_nothing(drill):
    with pytest.raises(restore_by_id.RestoreByIdError, match="1 of 2 database"):
        drill(_job(), verify_ok=False)

    assert _phases(drill)[-2:] == ["RESTORE_CHECK_START", "RESTORE_CHECK_ERROR"]
    assert "2 database(s) checked, 1 unusable" in _said(drill, "RESTORE_CHECK_ERROR")
    assert ("prune",) not in drill.state["calls"]


def test_instance_metadata_is_replayed_before_the_databases_and_after_them(drill):
    drill(_job("sqlserver", metadata=True), plan=[
        {"op": "restore-full", "request": {"database_name": "APPDB", "backup_path": "/b/APPDB_FULL.bak"}},
        {"op": "verify-restore", "request": {}}])

    assert _phases(drill) == ["START", "RESTORE_COPY_START", "RESTORE_COPY_DONE", "RESTORE_METADATA_BEFORE_DONE",
                              "RESTORE_ENCRYPTION_KEY_SKIP", "RESTORE_FULL_START", "RESTORE_FULL_DONE",
                              "RESTORE_DIFF_SKIP", "RESTORE_LOG_SKIP", "RESTORE_CHECK_START", "RESTORE_CHECK_DONE",
                              "RESTORE_METADATA_AFTER_DONE", "RESTORE_PLAIN_FILES_CLEARED_DONE"]
    assert "3. Instance metadata before the restore done" in _said(drill, "RESTORE_METADATA_BEFORE_DONE")
    assert [c for c in drill.state["calls"] if c[0] == "metadata"] == [
        ("metadata", "pre-database"), ("metadata", "post-database")]


def test_no_post_database_metadata_after_a_restore_that_failed(drill):
    with pytest.raises(restore_by_id.RestoreByIdError):
        drill(_job("sqlserver", metadata=True), fail_op="restore-full", plan=[
            {"op": "restore-full", "request": {"database_name": "APPDB", "backup_path": "/b/APPDB_FULL.bak"}}])

    assert [c for c in drill.state["calls"] if c[0] == "metadata"] == [("metadata", "pre-database")]


@pytest.mark.parametrize("engine", ["postgresql", "oracle", "sqlserver"])
def test_an_entry_without_metadata_says_why_once(drill, engine):
    drill(_job(engine), plan=PG_PLAN if engine == "postgresql" else [
        {"op": "restore-full", "request": {"database_name": "APPDB", "backup_path": "/b/APPDB_FULL.bak"}},
        {"op": "verify-restore", "request": {}}])

    # With no metadata there is still a message, before and after (the operator, 2026-11-15) - since 2.5.0 the
    # step switched off, with the entry's field that does it.
    said = [message for phase, message in drill.state["events"] if phase.startswith("RESTORE_METADATA")]
    assert len(said) == 2 and all(": off" in m and "server_metadata.enabled is false" in m for m in said)


# --------------------------------------------------------------------------- #
# What the messages say
# --------------------------------------------------------------------------- #
def test_each_step_names_what_goes_in(drill):
    drill(_job())

    assert "base backup 20260925T0047Z_FULL + 1 incremental(s), then WAL replay" in _said(drill, "RESTORE_CHAIN_START")


def test_step_1_says_the_moment_the_restore_goes_to(drill):
    drill(_job(), point_in_time="2026-09-25 08:23:46 +08:00")

    assert _said(drill, "START").startswith("1. Restore process started")
    assert "to 2026-09-25 " in _said(drill, "START")


def test_a_sql_server_plan_is_named_per_database_and_oracle_by_its_duplicate():
    assert restore_by_id._plan_summary([
        {"op": "restore-full", "request": {"database_name": "APPDB", "backup_path": "/b/APPDB_FULL.bak"}},
        {"op": "restore-log", "request": {"database_name": "APPDB", "backup_paths": ["/b/1.trn", "/b/2.trn"]}},
    ]) == "APPDB: full APPDB_FULL.bak + 2 log(s)"
    assert "RMAN DUPLICATE of PRIDB1 on SRC onto FREE on TGT from /stage/ora" in restore_by_id._plan_summary([
        {"op": "restore-full", "request": {"mode": "duplicate", "oracle_sid": "FREE", "backup_location": "/stage/ora"},
         "duplicated": {"of": {"server_id": "SRC", "oracle_sid": "PRIDB1"},
                        "onto": {"server_id": "TGT", "oracle_sid": "FREE"}}}])


def test_a_step_without_a_named_path_is_described_not_indexed():
    """A summary that raised would fail the restore it describes."""
    assert restore_by_id._plan_summary([{"op": "restore-full", "request": {}}]) == "the planned backup"


def test_the_telegram_end_says_what_was_restored_whether_it_opened_and_the_warning():
    text = events._format_restore_workflow_telegram_message(level="warning", message="x", metadata={
        "command": "restore-workflow", "phase": "END", "status": "done", "restore_id": "R",
        "restored": "base backup F + 1 incremental(s), then WAL replay",
        "verified": "2 database(s) checked, 0 unusable",
        "warnings": ["1 file(s) named like backups could not be read"]})

    assert "restored=base backup F + 1 incremental(s), then WAL replay" in text
    assert "verified=2 database(s) checked, 0 unusable" in text
    assert "warning=1 file(s) named like backups could not be read" in text


def test_a_step_event_leads_with_its_own_message():
    text = events._format_restore_workflow_telegram_message(level="logging", message=(
        "Restore R: restoring base backup F, to the newest backup."), metadata={
        "command": "restore-workflow", "phase": "RESTORE_START", "restore_id": "R"})

    assert text.splitlines()[0].endswith("Restore R: restoring base backup F, to the newest backup.")


# --------------------------------------------------------------------------- #
# Each step is its own common.cli command
# --------------------------------------------------------------------------- #
def _chain_read_by_position(monkeypatch, include):
    """Since 2.2.0 (1.592) a PostgreSQL copy states the chain the catalog's LSNs name - held by
    tests/lib/test_a_restore_copies_the_chain_its_positions_name.py; here it is given."""
    from dbabrain.backup_restore import restore_script as _rs
    from dbabrain.lib.restore.position_chain import Chosen

    chosen = Chosen(engine="postgresql", include=tuple(include), paths=(), members=("F",), logs=0,
                    first_log="", last_log="", reached=False, said="read by position")
    monkeypatch.setattr(_rs, "_position_chain", lambda *_a, **_k: chosen)
    return chosen


def test_the_copy_is_a_plan_a_staging_a_copy_and_its_times_and_the_delete_starts_with_a_listing(monkeypatch):
    """The plan (0.34.0, 1.213b) is how the checksum gate learns the files before any moves; it
    reads the chain as well since 0.38.0, where `backup-chain` was a command of its own."""
    called = []
    sha = "a" * 64
    selected = [{"path": "wal/0001", "size_bytes": 5}]

    def run(command, request, **kwargs):
        called.append((command, request))
        if command == "prepare-staging":
            if request.get("plan_only"):
                return {"include": ["base/F", "wal/"], "narrowed": True, "files": selected}
            return {"files": selected, "pending": [{**selected[0], "mtime": 1_790_000_000}], "skipped": 0,
                    "absent_at_source": [], "folders_absent_at_source": []}
        if command == "file-checksum":
            # The source holds the file; the target holds it once it has been copied there.
            held = request["host"]["host"] == "192.0.2.49" or any(c == "copy-files" for c, _ in called)
            return {"files": [{"path": path, "sha256": sha, "size_bytes": 5} for path in request["paths"]]
                    if held else []}
        if command == "copy-files":
            return {"files": [{"target": one["target"], "ok": True, "bytes_copied": 5} for one in request["files"]]}
        if command == "finish-staging":
            return {"timed": len(request["files"]), "not_timed": [], "opened_for_engine": True}
        # The delete step reads the staging first (0.38.0); with only its marker there,
        # nothing is past retention and no delete is asked for.
        return {"list-files": {"folder": request.get("folder"), "folder_found": True, "listed": 1,
                               "truncated": False, "folders": [],
                               "files": [{"path": f"{request.get('folder')}/.dbabrain-staging", "type": "file",
                                          "size_bytes": 0, "mtime_utc": "2026-09-25T00:00:00Z"}]}}[command]

    monkeypatch.setattr(restore_script.common_cli, "run", run)
    monkeypatch.setattr(restore_script, "_ssh_login",
                        lambda target, **k: {"host": target.host, "username": "u", "password": "p"})
    _chain_read_by_position(monkeypatch, ["base/F", "wal/"])
    job = _job()
    source = SimpleNamespace(host="192.0.2.49", container_name="PG_LAB_A")
    target = SimpleNamespace(host="192.0.2.50", container_name="")

    out = restore_script.transfer_backup_to_target(job, source=source, target=target, prune=False,
                                                   point_in_time="2026-09-25 08:23:46 +08:00")
    pruned = restore_script.prune_staged_backups(job, target=target)

    assert [c for c, _ in called] == [
        "prepare-staging",                      # the plan: the files of the chain, from the source alone
        "file-checksum", "file-checksum",       # the gate: the source, then what the target holds
        "prepare-staging", "copy-files", "finish-staging",
        "file-checksum",                        # the copy proven on the target
        "list-files"]                           # the delete, asked for after the restore
    plan, staged, copy, finish, listing = (called[index][1] for index in (0, 3, 4, 5, 7))
    assert plan["plan_only"] is True and "plan_only" not in staged
    assert plan["include"] == ["base/F", "wal/"] and "chain" not in plan
    assert staged["include"] == ["base/F", "wal/"] and staged["replace"] == ["wal/0001"]
    assert staged["source"]["host"] == "192.0.2.49" and staged["target"]["host"] == "192.0.2.50"
    assert [(one["source"], one["target"], one["size_bytes"], one["sha256"]) for one in copy["files"]] == [
        ("/b/PG_LAB_A/wal/0001", "/b/pg_restore_from_a/wal/0001", 5, sha)]
    assert copy["source"]["host"] == "192.0.2.49" and copy["target"]["host"] == "192.0.2.50"
    assert finish["target_dir"] == "/b/pg_restore_from_a" and finish["open_for_engine"] is True
    assert finish["files"] == [{"path": "wal/0001", "mtime": 1_790_000_000}]
    assert listing["host"]["host"] == "192.0.2.50" and listing["with_folders"] is True
    assert pruned["pruned"] == 0 and "error" not in pruned
    assert out["include"] == ["base/F", "wal/"]
    # What COPY_DONE says to the operator is read from these three.
    assert (out["copied"], out["bytes_copied"], out["skipped"]) == (1, 5, 0)


def test_an_oracle_point_in_time_copies_the_whole_directory_without_asking_the_source():
    """RMAN decides what a moment needs, so Oracle's copy takes the whole directory for one. PostgreSQL
    and SQL Server read the chain that reaches the moment since 0.39.0 (1.360) -
    test_every_engine_copies_its_chain_or_its_window.py."""
    class _NoTouch:
        def open_stream(self, *_a, **_k):
            raise AssertionError("the source was asked about a chain it cannot choose")

        def run(self, *_a, **_k):
            raise AssertionError("the source was asked about a chain it cannot choose")

    for engine in ("oracle",):
        assert backup_copy.chain_include(engine, _NoTouch(), source_dir="/b", container="c",
                                         point_in_time="2026-09-25 08:23:46 +08:00") == ()


def test_the_copy_commands_take_their_request_on_stdin_only(capsys):
    from dbabrain.common import cli_backup_copy

    for command in cli_backup_copy.COMMANDS:
        code = cli_backup_copy.run(command, ['{"source_dir": "/b"}'], read_request=None)
        assert code != 0
        assert "stdin" in capsys.readouterr().out


# --------------------------------------------------------------------------- #
# A backup: START, then END or ERROR - and a refusal names the id it was given
# --------------------------------------------------------------------------- #
class _Store:
    """The four calls run_backup makes on the store."""

    @classmethod
    def from_config(cls, config, **kwargs):
        return cls()

    def fetch_latest_job_runs_by_job_code(self):
        return {}

    def fetch_running_job_runs(self, _prefix=""):
        return []

    def insert_job_run(self, _run):
        return 1

    def update_job_run(self, **kwargs):
        pass


# Steps 1, 2, 3 and - with nothing for a repository - 10, its own (0.40.0, 1.374).
@pytest.mark.parametrize("status, expected", [("done", ["START", "BACKUP_START", "END", "PROCESS_DONE"]),
                                              ("error", ["START", "BACKUP_START", "ERROR", "PROCESS_ERROR"])])
def test_a_backup_reports_start_then_its_end_or_its_error_with_the_reason(monkeypatch, tmp_path, status, expected):
    from dbabrain.backup_restore import backup as backup_module
    from dbabrain.backup_restore import workflow as workflow_module
    from dbabrain.backup_restore.server_metadata import ServerMetadataPlan
    from dbabrain.db.backup_catalog import BackupCatalogStore
    from dbabrain.lib.time_window import TimeWindow

    # A run that is not recorded is not a success (0.34.0): the backup writes into a real catalog.
    catalog = BackupCatalogStore(tmp_path / "catalog.sqlite")
    monkeypatch.setattr(backup_module, "BackupCatalogStore", SimpleNamespace(from_config=lambda config: catalog))

    emitted = []
    job = backup_module.BackupJob(
        backup_id="PG_LAB_A_DB", job="database_full", level="full", db_type="postgresql",
        server_id="LAB-192-0-2-49", script="assets/backup/postgresql/pg_basebackup_database.sh",
        backup_dir="/b/PG_LAB_A", cleanup_retention=259200, time_window=TimeWindow(),
        server_metadata=ServerMetadataPlan(), offload=no_repository())
    monkeypatch.setattr(backup_module, "DbaBrainStore", _Store)
    _emit = lambda **k: emitted.append(k)
    monkeypatch.setattr(backup_module, "emit_backup_restore_event", _emit)
    monkeypatch.setattr(workflow_module, "emit_backup_restore_event", _emit)
    monkeypatch.setattr(backup_module.schedule, "reap_stale_runs", lambda **k: [])
    monkeypatch.setattr(backup_module, "resolve_backup_target", lambda *a, **k: None)
    monkeypatch.setattr(backup_module, "load_backup_jobs", lambda _p: [job])
    monkeypatch.setattr(backup_module, "execute_backup_job", lambda item, **k: backup_module.BackupRunResult(
        job=item, status=status, exit_code=0 if status == "done" else 1, duration_ms=1,
        stdout="RESULT=ok" if status == "done" else "", stderr="",
        error_text=None if status == "done" else "container 'PG_LAB_A' is not running"))

    workflow_module.run_backup(app_config=SimpleNamespace(sqlite_path=":memory:"), config_path="x", force=True)

    assert [e["phase"] for e in emitted] == expected
    assert all(e["metadata"]["backup_id"] == "PG_LAB_A_DB" for e in emitted)
    if status == "error":
        assert "is not running" in emitted[-1]["message"], "the reason, not only the exit code"


@pytest.fixture
def empty_root(tmp_path, monkeypatch):
    from dbabrain.backup_restore import backup as backup_module
    from dbabrain.backup_restore import workflow as workflow_module
    from dbabrain.backup_restore import config as config_module

    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.chdir(tmp_path)
    for module in (config_module, backup_module, restore_script):
        monkeypatch.setattr(module, "DEFAULT_RESTORE_CONFIG_PATH", data / "restore_config.json",
                            raising=False)
    return tmp_path


@pytest.mark.parametrize("argv, key, value", [
    (["backup", "--config", "config.json", "--backup-id", "NO_SUCH_BACKUP"], "backup_id", "NO_SUCH_BACKUP"),
    (["restore-workflow", "--config", "config.json", "--restore-id", "NO_SUCH_RESTORE"],
     "restore_id", "NO_SUCH_RESTORE")])
def test_a_refused_id_is_named_in_the_refusal(empty_root, monkeypatch, argv, key, value):
    """The bot's refusal cases read `backup_id=<unknown>` - the one message that most needs to
    name the id it was given (2026-09-25)."""
    from dbabrain.backup_restore import cli
    from dbabrain.lib.config import DbaBrainConfig

    emitted = []
    monkeypatch.setattr(cli, "load_config", lambda _path: DbaBrainConfig(
        log_dir=empty_root / "logs", runtime_dir=empty_root / "runtime",
        sqlite_path=empty_root / "runtime" / "dbabrain.sqlite"))
    monkeypatch.setattr(cli, "patch_stdout", lambda *a, **k: None)
    monkeypatch.setattr(cli, "setup_app_logger", lambda *a, **k: None)
    monkeypatch.setattr(cli, "emit_backup_restore_event", lambda **k: emitted.append(k))

    assert cli.main(argv) != 0

    error = [e for e in emitted if e["phase"] == "ERROR"][-1]
    assert events.resolve_run_id(error["command"], error["metadata"]) == (key, value)


def test_what_a_copy_command_says_while_working_never_reaches_its_answer(monkeypatch, capsys):
    """Opening a session prints "Connecting to ..." on stdout; the first lab run's answer arrived
    behind it and the app could not read it ("backup-chain exited 0 without a JSON response" - the
    command that read the chain then; `prepare-staging` reads it now, with the plan)."""
    import json

    from dbabrain.common import cli_backup_copy

    class _Client:
        def run(self, _command):      # the chmod that makes the source readable
            pass

        def close(self):
            pass

    def chatty_open(login, *, role):
        print(f"Connecting to u@{login['host']}:22 ...")
        return _Client()

    monkeypatch.setattr(cli_backup_copy, "_open", chatty_open)
    monkeypatch.setattr(backup_copy, "chain_include", lambda *a, **k: ("wal/",))
    monkeypatch.setattr(backup_copy, "plan_backup_dir",
                        lambda **k: backup_copy.TransferResult(files=[("wal/000000010000000000000001", 16)]))
    request = {"source": {"host": "192.0.2.49"}, "source_dir": "/b", "chain": {"db_type": "postgresql"},
               "plan_only": True}

    code = cli_backup_copy.run("prepare-staging", ["-"], read_request=lambda _s, _u: (request, 0))

    out = capsys.readouterr()
    assert code == 0
    data = json.loads(out.out)["data"]
    assert (data["include"], data["narrowed"]) == (["wal/"], True)
    assert data["files"] == [{"path": "wal/000000010000000000000001", "size_bytes": 16}]
    assert "Connecting to" in out.err



def test_metadata_asked_for_and_not_replayed_is_a_warning_on_the_restore(drill):
    """The 100.250 drill restored its three databases, replayed no login and ended SUCCESS with no
    word of it in its answer - the skip was an event only, and 23 users were orphaned (1.88)."""
    skipped = {"ok": False, "status": "SKIPPED",
               "error": "no bundle at runtime/instance_bundles/SRC: it is written by the node that "
                        "runs the backup entry of SRC with server_metadata on"}

    answer = drill(_job("sqlserver", metadata=True), metadata_report=skipped, plan=[
        {"op": "restore-full", "request": {"database_name": "APPDB", "backup_path": "/b/APPDB_FULL.bak"}},
        {"op": "verify-restore", "request": {}}])

    assert len(answer["warnings"]) == 2, "one per phase that was asked for"
    assert all("instance metadata" in w and "not replayed" in w for w in answer["warnings"])
    assert "written by the node that runs the backup entry" in answer["warnings"][0]
    assert answer["verify"] == {"checked": 2, "failed": 0}, "still a restore that worked"


def test_metadata_replayed_adds_no_warning(drill):
    answer = drill(_job("sqlserver", metadata=True), plan=[
        {"op": "restore-full", "request": {"database_name": "APPDB", "backup_path": "/b/APPDB_FULL.bak"}},
        {"op": "verify-restore", "request": {}}])

    assert answer["warnings"] == []


def test_the_skip_names_the_node_that_writes_the_bundle_and_the_command_that_exports_it(tmp_path, monkeypatch):
    """It said "the backup entry needs server_metadata.enabled too" - on the soak node the entry had
    it on and was inactive, the worker running it; the advice pointed at a setting already set."""
    from dbabrain.backup_restore import server_metadata

    monkeypatch.setattr(server_metadata, "instance_bundle_dir", lambda server_id: tmp_path / server_id)
    plan = SimpleNamespace(enabled=True, phases=("pre-database", "post-database"))

    line, report = server_metadata.replay_phase(
        plan, phase="pre-database", label="R (sqlserver)", source_server_id="SRC",
        target_server_id="DST", target_container="", target_host="", data_dir=None,
        announce=None)

    assert report["status"] == "SKIPPED"
    assert "server_metadata.enabled too" not in line
    assert "export-instance-bundle" in report["error"] and "inactive" in report["error"]


def test_a_postgresql_restore_with_incrementals_is_one_step_named_by_its_types(drill):
    """The operator, 2026-12-16: the START line listed "5 full", 3 and 4 each said "none", and 5 said nothing - the
    base backup is combined with its incrementals and restored as 6.1, and the record could not tell that from a
    step missed. Since 2.5.0 a PostgreSQL restore's kind has one chain step, named by the types it applies."""
    drill(_job())

    assert _said(drill, "RESTORE_CHAIN_START").startswith("4.1 Restore FULL_BASE + INCR_BASE")
    assert "4 Restore FULL_BASE + INCR_BASE" in _said(drill, "START")


def test_a_postgresql_step_states_its_finish_times_in_utc_beside_its_stop():
    """The operator, 2026-12-16: "backups finished 2026-12-13 01:06:53 .. 2026-12-16 14:07:47" was the +07
    repository host's clock with no zone, beside "stopped at 2026-12-14 11:17:39 +00:00"."""
    from dbabrain.backup_restore import restore_by_id

    step = {"op": "restore-diff", "request": {"stopat": "2026-12-14 11:17:39 +00:00"},
            "chain": [{"path": "/r/F", "finished_at": "2026-12-13 01:06:53", "finished_at_utc": "2026-12-12 18:06:53"},
                      {"path": "/r/wal/", "finished_at": "2026-12-16 14:07:47", "finished_at_utc": "2026-12-16 07:07:47"}]}

    assert restore_by_id.step_facts(step)["finished"] == ["2026-12-12 18:06:53 +00:00", "2026-12-16 07:07:47 +00:00"]
    assert "(backups finished 2026-12-12 18:06:53 +00:00 .. 2026-12-16 07:07:47 +00:00), stopped at 2026-12-14 " \
           "11:17:39 +00:00" in restore_by_id.step_said(step)
