"""A cross-machine SQL Server restore works on a fresh target, and says why when it does not.

On 2026-09-24 the lab drill - encrypted FULL/DIFF/LOG backups of a SQL Server lab on 192.0.2.249,
restored onto one on 192.0.2.250 - met six faults in a row before the first row arrived:

* the first run died listing a target folder it had not created yet ("[Errno 2] No such file");
* SQL Server could not open the pieces the copy had written as the SSH user, mode 0660 (Msg 3201);
* the backups could not be read before their certificate was imported, and the import was queued
  behind the listing that needed it (Msg 33111);
* both of those were swallowed as "stray files" and reported as "no databases found";
* every restore step then ran and failed on its own summary - ``data['engine']``, a key the 0.22.0
  rename had taken away - leaving the database RESTORING;
* and the alert said "Restore workflow FAILED." with the reason only in ``job_runs.error_text``.

The plan also connected to port 1433 whatever the target's port, which on a host with a 1433 and
an 11433 lab is the other instance. Each of these is pinned below; the drill itself then restored
1000 + 100 + 10 + 1 marked rows onto a fresh target, exactly what the source held.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import landing_of, restore_entry
from dbabrain.backup_restore import events, restore_by_id, restore_script
from dbabrain.common import backup_copy, cli_restorestep
from dbabrain.common import backup_copy as transfer
from dbabrain.common.backupfiles import BackupListError
from dbabrain.common.backupfiles import sqlserver as listing
from tests.common.test_backup_transfer_stream import _Client, _Sftp

# Its restore targets are lab machines the tests do not list in an inventory; a target whose
# environment nothing states is refused since 0.39.0 (D-39.6) - see tests/conftest.py.
pytestmark = pytest.mark.usefixtures("restore_targets_are_lab")


# --------------------------------------------------------------------------- #
# 1.11 - a restore step reports with the name it answers with
# --------------------------------------------------------------------------- #
def test_a_restore_step_summary_reads_db_type(monkeypatch):
    import dbabrain.common.restorestep as restorestep

    monkeypatch.setattr(restorestep, "restore_step",
                        lambda level, request: {"db_type": "sqlserver", "level": level, "applied": ["a.bak"]})

    data, message = cli_restorestep._dispatch("restore-full", {})

    assert message == "sqlserver: applied 1 full backup(s)."


# --------------------------------------------------------------------------- #
# 1.12 - the first run onto a new target
# --------------------------------------------------------------------------- #
class _FreshTarget(_Sftp):
    """A target on which the staging folder does not exist until something makes it."""

    def listdir_attr(self, path):
        if path not in self.made:
            raise IOError(2, "No such file")
        return super().listdir_attr(path)


def test_the_first_run_creates_the_target_folder_before_looking_in_it():
    source = _Client(sftp=_Sftp({"/src": [("a.bak", 100, False)]}))
    target_sftp = _FreshTarget({})

    result = transfer.prepare_staging(source_session=source, source_dir="/src",
                                      target_session=_Client(sftp=target_sftp), target_dir="/dst")

    assert "/dst" in target_sftp.made
    assert [rel for rel, _size, _mtime in result.pending] == ["a.bak"], "and its one file is still to travel"


class _Refusing(_Sftp):
    """A source whose listing fails with one errno at one path."""

    def __init__(self, tree, *, path, error):
        super().__init__(tree)
        self.refused_path, self.error = path, error

    def listdir_attr(self, path):
        if path == self.refused_path:
            raise self.error
        return super().listdir_attr(path)


def test_an_unreadable_source_still_stops_the_copy():
    """The walk stays strict where it matters: a source it cannot read looks like an empty one."""
    source = _Client(sftp=_Refusing({}, path="/src", error=IOError(13, "Permission denied")))

    with pytest.raises(PermissionError, match="could not be read by the SSH user"):
        transfer.prepare_staging(source_session=source, source_dir="/src",
                                 target_session=_Client(sftp=_Sftp({})), target_dir="/dst")


def test_a_source_folder_that_does_not_exist_is_said_to_be_missing_not_unreadable():
    """The 0.25.0 soak's first restores ran before any backup: the folder was not there, and the
    message blamed the SSH user's permissions."""
    source = _Client(sftp=_FreshTarget({}))

    with pytest.raises(FileNotFoundError, match="does not exist on that host - no backup has been "
                                                "written there yet") as caught:
        transfer.prepare_staging(source_session=source, source_dir="/src",
                                 target_session=_Client(sftp=_Sftp({})), target_dir="/dst")
    assert "could not be read" not in str(caught.value)


def test_a_folder_removed_while_it_is_listed_stops_the_copy_and_says_so():
    tree = {"/src": [("full", 0, True), ("a.bak", 100, False)]}
    source = _Client(sftp=_Refusing(tree, path="/src/full", error=IOError(2, "No such file")))

    with pytest.raises(FileNotFoundError, match="disappeared while it was being listed"):
        transfer.prepare_staging(source_session=source, source_dir="/src",
                                 target_session=_Client(sftp=_Sftp({})), target_dir="/dst")


# --------------------------------------------------------------------------- #
# 1.13 - the engine can read what the copy wrote
# --------------------------------------------------------------------------- #
def test_the_staged_pieces_are_opened_to_the_engine():
    client = _Client()

    assert backup_copy.open_for_the_engine(client, "/opt/db_ops/backup/in") is True
    assert client.commands == ["chmod -R a+rX /opt/db_ops/backup/in"]


def test_a_chmod_that_fails_is_said_and_does_not_stop_the_restore():
    client, said = _Client(rc=1), []

    assert backup_copy.open_for_the_engine(client, "/in", log=said.append) is False
    assert "could not open every staged piece" in said[0]


# --------------------------------------------------------------------------- #
# 1.14 / 1.17 - the plan: the certificate first, the target's own port
# --------------------------------------------------------------------------- #
def _job(**env):
    return SimpleNamespace(
        hash_timeout_seconds=3600, checkdb_timeout_seconds=3600, checkdb_jobs=1, restore_id="LAB_TO_LAB", server_id="SRC", target_server_id="TGT-11433", target_container="lab",
        target_backup_dir="/in", target_visible_dir="", backup_dir="/out",
        env={"MSSQL_USER": "sa", **env},
        env_secrets={"MSSQL_PASSWORD": "SA_REF", "BACKUP_ENCRYPTION_PASSWORD": "ENC_REF"},
        # restore_all_databases: every database the staged folder holds, as this lab entry restored.
        landing=landing_of(), overwrite_existing=True)


VAULT_CER, VAULT_PVK = b"DER-CERT-BYTES", b"PVK-BYTES"


@pytest.fixture
def plan(monkeypatch):
    calls: list[tuple[str, dict]] = []

    def execute(op, request):
        if op == "push-file":  # what push-file would carry: the bytes the vault handed over
            request = {**request, "bytes": Path(request["local_path"]).read_bytes()}
        calls.append((op, request))
        return {"ok": True}
    monkeypatch.setattr(restore_by_id, "_execute", execute)
    monkeypatch.setattr(restore_by_id, "_vault_pair", lambda server_id, name: (
        VAULT_CER, VAULT_PVK, {"certificate_id": 7, "thumbprint": "t"}) if server_id == "SRC" else None)

    def listing_(request):
        calls.append(("list", request))
        full = [{"path": "/in/DB/FULL/f.bak", "database_name": "DB", "kind": "full", "first_lsn": 100,
                 "last_lsn": 200, "checkpoint_lsn": 150}]
        return {"files": full if "full" in request.get("kinds", []) else [],
                "newest_finished_at": "2026-09-24T10:00:00"}

    monkeypatch.setattr(restore_by_id, "_list_backup_files", listing_)
    import dbabrain.lib.data_sources as data_sources
    monkeypatch.setattr(data_sources, "load_db_instances", lambda _d=None: [
        {"server_id": "TGT-11433", "db_type": "sqlserver", "port": 11433}])
    secrets = {"SA_REF": "pw", "ENC_REF": "enc"}

    def run(job, *, dry_run=False):
        steps = restore_by_id._plan_sqlserver(job, secrets, point_in_time="", host={"host": "192.0.2.250"},
                                              data_dir=None, dry_run=dry_run)
        return steps, calls
    return run


def test_the_certificate_is_imported_before_the_backups_are_listed(plan):
    steps, calls = plan(_job())

    assert [op for op, _ in calls][:7] == ["push-file", "push-file", "restore-key", "delete-verified-file",
                                           "delete-verified-file", "delete-empty-folder", "list"]
    assert steps[0]["op"] == "restore-key" and steps[0]["done"] is True and steps[0]["vault_row"] == 7


def test_the_certificate_comes_from_the_vault_and_is_removed_one_file_at_a_time(plan):
    """0.37.0, the operator: kept in dbabrain, never copied with the backups - placed on the target
    by its own command for the import, then deleted, each file held to its own bytes and sha256."""
    _steps, calls = plan(_job())
    pushed = [request for op, request in calls if op == "push-file"]
    assert [p["bytes"] for p in pushed] == [VAULT_CER, VAULT_PVK]
    assert [p["remote_path"] for p in pushed] == ["/in/__dbabrain_cert/dbabrain_backup_cert.cer",
                                                  "/in/__dbabrain_cert/dbabrain_backup_cert.pvk"]
    key = next(request for op, request in calls if op == "restore-key")
    assert key["cer_path"] == pushed[0]["remote_path"] and "_cert/" not in key["cer_path"].replace("__dbabrain_cert", "")
    deleted = [request for op, request in calls if op == "delete-verified-file"]
    assert [(d["path"], d["size_bytes"], d["sha256"]) for d in deleted] == [
        ("/in/__dbabrain_cert/dbabrain_backup_cert.cer", len(VAULT_CER), hashlib.sha256(VAULT_CER).hexdigest()),
        ("/in/__dbabrain_cert/dbabrain_backup_cert.pvk", len(VAULT_PVK), hashlib.sha256(VAULT_PVK).hexdigest())]
    assert all(d["must_be_under"] == "/in/__dbabrain_cert" and "paths" not in d for d in deleted)
    folder = next(request for op, request in calls if op == "delete-empty-folder")
    assert folder["path"] == "/in/__dbabrain_cert" and folder["must_be_under"] == "/in"


def test_a_certificate_the_vault_does_not_hold_fails_the_restore_before_anything_is_placed(plan):
    job = _job()
    job.server_id = "OTHER"
    with pytest.raises(restore_by_id.RestoreByIdError, match="take-certificate"):
        plan(job)


def test_a_failed_import_still_removes_the_pair_from_the_target(plan, monkeypatch):
    calls = []

    def execute(op, request):
        calls.append(op)
        if op == "restore-key":
            raise restore_by_id.RestoreByIdError("Msg 15208")
        return {"ok": True}
    monkeypatch.setattr(restore_by_id, "_execute", execute)
    with pytest.raises(restore_by_id.RestoreByIdError, match="15208"):
        plan(_job())
    assert calls == ["push-file", "push-file", "restore-key", "delete-verified-file", "delete-verified-file",
                     "delete-empty-folder"]


def test_a_dry_run_imports_nothing(plan):
    steps, calls = plan(_job(), dry_run=True)

    assert "restore-key" not in [op for op, _ in calls]
    assert steps[0]["op"] == "restore-key" and not steps[0].get("done")


def test_the_plan_connects_to_the_port_the_target_listens_on(plan):
    steps, _ = plan(_job())

    # Every step that reaches the target (an `expect` is the plan's note for the check, not a step).
    assert {step["request"]["target"]["port"] for step in steps if "request" in step} == {11433}


def test_env_mssql_port_overrides_the_inventory(plan):
    steps, _ = plan(_job(MSSQL_PORT="1533"))

    assert steps[1]["request"]["target"]["port"] == 1533


def test_a_step_run_while_planning_is_recorded_not_repeated(monkeypatch, restore_targets_are_lab):
    ran = []
    job = restore_entry(restore_id="R", is_remote=False, label="L", landing=landing_of())
    monkeypatch.setattr(restore_script, "load_script_restores", lambda _p=None: [job])
    monkeypatch.setattr(restore_by_id, "_host_block", lambda j, **_: {"host": "h"})
    monkeypatch.setattr(restore_by_id, "assert_target_is_not_source", lambda *a, **k: None)
    monkeypatch.setitem(restore_by_id._PLANNERS, "sqlserver", lambda *a, **k: [
        {"op": "restore-key", "request": {}, "done": True},
        {"op": "restore-full", "request": {"backup_path": "/in/DB/FULL/f.bak"}},
        {"op": "verify-restore", "request": {}}])
    monkeypatch.setattr(restore_by_id, "_execute", lambda op, request: ran.append(op) or {"ok": True})

    outcome = restore_by_id.restore_by_id({"restore_id": "R"})

    assert ran == ["restore-full", "verify-restore"]
    assert [s["step"] for s in outcome["steps"]] == ["restore-key", "restore-full", "verify-restore"]


# --------------------------------------------------------------------------- #
# 1.15 - a backup that cannot be read is not a stray file
# --------------------------------------------------------------------------- #
class _Cursor:
    rowcount = -1

    def __init__(self, error):
        self.error, self.description, self._rows = error, [("path",), ("size",)], []

    def execute(self, sql):
        if sql.startswith("RESTORE HEADERONLY"):
            raise RuntimeError(self.error)
        self._rows = [("/in/DB/FULL/f.bak", 10)]

    def fetchmany(self, size):
        taken, self._rows = self._rows[:size], self._rows[size:]
        return taken


class _Conn:
    def __init__(self, error):
        self._cursor = _Cursor(error)

    def cursor(self):
        return self._cursor

    def close(self):
        pass


def _list_with(monkeypatch, error):
    import dbabrain.common.db_connect as db_connect
    monkeypatch.setattr(db_connect, "connect_engine", lambda **_: _Conn(error))
    return listing.list_files({"path": "/in", "target": {"host": "192.0.2.250"}})


def test_a_file_sql_server_calls_not_a_backup_is_skipped(monkeypatch):
    assert _list_with(monkeypatch, "The media family on device is incorrectly formed. (3241)") == []


def test_an_empty_file_is_not_a_backup_either(monkeypatch):
    """The staging marker a copy leaves in the folder is one. With it there, the SQL Server
    restore of the soak's lab failed at the listing on its first run (2026-10-02):
    *cannot read /opt/db_ops/backup/.../.dbabrain-staging ... is empty. (3254)*."""
    error = ("The volume on device '/in/.dbabrain-staging' is empty. (3254) (SQLExecDirectW); "
             "RESTORE HEADERONLY is terminating abnormally. (3013)")
    assert _list_with(monkeypatch, error) == []


@pytest.mark.parametrize("error", [
    "Cannot open backup device. Operating system error 5(Access is denied.). (3201)",
    "Cannot find server certificate with thumbprint '0xB384'. (33111)",
])
def test_a_backup_that_cannot_be_read_is_named_not_skipped(monkeypatch, error):
    with pytest.raises(BackupListError, match="cannot read /in/DB/FULL/f.bak"):
        _list_with(monkeypatch, error)


# --------------------------------------------------------------------------- #
# 1.16 - the reason reaches the log and the alert
# --------------------------------------------------------------------------- #
@pytest.fixture
def emitted(monkeypatch):
    seen = {}
    monkeypatch.setattr(events, "_safe_log_file", lambda **kw: seen.update(log=kw["message"]))
    monkeypatch.setattr(events, "_safe_insert_sqlite", lambda **kw: None)
    monkeypatch.setattr(events, "_safe_push_telegram", lambda **kw: seen.update(
        telegram=events._format_telegram_message(level=kw["level"], message=kw["message"],
                                                 metadata=kw["metadata"])))
    return seen


def test_a_failed_restore_says_why(emitted):
    events.emit_backup_restore_event(
        app_config=SimpleNamespace(store=None), command="restore-workflow", phase="ERROR", level="error",
        message="Restore R finished: error.", logger=object(),
        error_text="restore-full failed: 'engine'", metadata={"restore_id": "R"})

    assert emitted["log"].endswith("finished: error. - restore-full failed: 'engine'")
    assert "error_text=restore-full failed: 'engine'" in emitted["telegram"]


def test_a_reason_already_in_the_message_is_not_repeated(emitted):
    events.emit_backup_restore_event(
        app_config=SimpleNamespace(store=None), command="backup", phase="ERROR", level="error",
        message="Backup B/log finished: error (exit 1) - cannot log in", logger=object(),
        error_text="cannot log in", metadata={"backup_id": "B"})

    assert emitted["log"].count("cannot log in") == 1
