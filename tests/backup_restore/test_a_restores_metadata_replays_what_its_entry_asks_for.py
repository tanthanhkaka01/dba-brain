"""A restore's metadata replay does what its entry asks, takes what the target can take, and says it.

The lab drill of 2026-12-01 restored one database of a SQL Server 2008 R2 instance onto a SQL Server
2025 lab, replaying the logins, server roles and permissions from the bundle its FULL had sealed into
the repository. The database came back clean; the metadata did not, and the message did not say why:

- 1.486: the entry asked for three artifacts and the replay ran every one in the bundle -
  sp_configure, credentials, endpoints - with linked servers held back only by missing secrets;
- 1.487: 9 of 37 logins failed (15010) because their default database was one the drill did not
  restore - and pre-database runs before ANY database is there - so their users stayed orphaned;
  a login already on the target with another SID orphaned its users with no word at all;
- 1.488: step 3 said "blocked by replay.logins" and nothing else;
- 1.489: the dry run listed every step but the metadata the drill was run for.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import write_sqlserver_instance_policy

from dbabrain.backup_restore import restore_messages
from dbabrain.backup_restore import server_metadata as sm
from dbabrain.common import sqlserver_instance as si
from dbabrain.common.evidence import GateReport


@pytest.fixture(autouse=True)
def _instance_policy(estate):
    write_sqlserver_instance_policy(estate.data_dir)


class _Cursor:
    """Answers per SQL fragment; records what was executed."""

    rowcount = -1

    def __init__(self, answers: dict[str, list[dict]] | None = None, fail: str = ""):
        self._answers = answers or {}
        self._fail = fail
        self._rows: list[dict] = []
        self.description = ()
        self.executed: list[str] = []

    def execute(self, sql, params=None):
        self.executed.append(sql)
        if self._fail and self._fail in sql:
            raise RuntimeError(self._fail)
        for fragment, rows in self._answers.items():
            if fragment in sql:
                self._rows = rows
                self.description = tuple((key,) for key in (rows[0] if rows else {}))
                return self
        self._rows, self.description = [], ()
        return self

    def fetchall(self):
        return [tuple(row.values()) for row in self._rows]

    def fetchmany(self, size):
        taken, self._rows = self._rows[:size], self._rows[size:]
        return [tuple(row.values()) for row in taken]

    def nextset(self):
        return False


def _login(name: str, *, database: str, sid: str = "0x01") -> str:
    return (f"IF NOT EXISTS (SELECT 1 FROM sys.server_principals WHERE name = '{name}')\n"
            f"    CREATE LOGIN [{name}] WITH PASSWORD = 0xABCD HASHED, SID = {sid}, "
            f"DEFAULT_DATABASE = [{database}], CHECK_POLICY = OFF, CHECK_EXPIRATION = OFF;\nGO\n")


_TARGET = {"FROM sys.databases": [{"name": "master"}, {"name": "HR"}],
           "FROM sys.server_principals": [{"name": "dba", "sid": "0xFF"}, {"name": "same", "sid": "0x07"}]}


# --------------------------------------------------------------------------- #
# 1.487 - the logins as this target can take them
# --------------------------------------------------------------------------- #

def test_a_login_whose_default_database_is_not_on_the_target_is_created_with_master_and_said():
    report = GateReport("sqlserver-replay-instance", target="LAB")
    text = _login("app_user1", database="SALES_DB") + _login("anna", database="HR")

    fitted = si._fit_logins_to_target(_Cursor(_TARGET), text, report)

    assert "CREATE LOGIN [app_user1]" in fitted and "DEFAULT_DATABASE = [master]" in fitted
    assert "DEFAULT_DATABASE = [SALES_DB]" not in fitted
    assert "DEFAULT_DATABASE = [HR]" in fitted, "a default database the target holds is kept"
    gates = {gate["name"]: gate for gate in report.to_dict([])["gates"]}
    said = gates["replay.logins.default_database"]
    assert said["status"] == "WARN" and "1 login(s) created with default database master" in said["detail"]
    assert "SALES_DB: app_user1" in said["detail"]


def test_a_login_already_on_the_target_with_another_sid_is_said_not_silent():
    report = GateReport("sqlserver-replay-instance", target="LAB")
    text = _login("dba", database="master", sid="0x01") + _login("same", database="master", sid="0x07")

    si._fit_logins_to_target(_Cursor(_TARGET), text, report)

    gates = {gate["name"]: gate for gate in report.to_dict([])["gates"]}
    said = gates["replay.logins.sid"]
    assert said["status"] == "WARN" and "1 login(s) already on the target with another SID" in said["detail"]
    assert "dba" in said["detail"] and "same" not in said["data"]


def test_a_target_that_cannot_be_read_leaves_the_file_as_it_was_and_says_so():
    report = GateReport("sqlserver-replay-instance", target="LAB")
    text = _login("app_user1", database="Gone")

    fitted = si._fit_logins_to_target(_Cursor(fail="sys.databases"), text, report)

    assert fitted == text
    assert any(gate["name"] == "replay.logins.target" for gate in report.to_dict([])["gates"])


# --------------------------------------------------------------------------- #
# 1.486 - the entry's artifacts, and only those
# --------------------------------------------------------------------------- #

def _bundle(tmp_path: Path) -> Path:
    root = tmp_path / "bundle"
    (root / si.SERVER_DIR).mkdir(parents=True)
    (root / si.MANIFEST_NAME).write_text(json.dumps({"source": {"build": "10.50.1600.1"}}), encoding="utf-8")
    (root / si.SERVER_DIR / "logins.sql").write_text(_login("app_user1", database="master"), encoding="utf-8")
    (root / si.SERVER_DIR / "sp_configure.sql").write_text(
        "EXEC sp_configure 'cost threshold for parallelism', 100;\nGO\n", encoding="utf-8")
    return root


def _replay(monkeypatch, tmp_path, **request):
    from dbabrain.lib import data_sources

    cursor = _Cursor({"FROM sys.databases": [{"name": "master"}], "FROM sys.server_principals": []})
    connection = SimpleNamespace(cursor=lambda: cursor, commit=lambda: None, close=lambda: None)
    monkeypatch.setattr(si, "_connect", lambda _request, **_k: (connection, {}))
    monkeypatch.setattr(si, "server_info", lambda _cursor: {"build": "17.0.1000.7", "edition": "Developer",
                                                            "engine_edition": "3", "collation": ""})
    answer = si.replay_instance({"target": "LAB", "bundle_dir": str(_bundle(tmp_path)), "phase": "pre-database",
                                 "confirm": True, "assume_yes": True, "evidence": False,
                                 "policy": data_sources.load_sqlserver_instance_policy(), **request})
    return answer, cursor


def test_the_replay_runs_only_the_artifacts_its_request_includes(monkeypatch, tmp_path):
    answer, cursor = _replay(monkeypatch, tmp_path, include=["logins"])

    ran = "\n".join(cursor.executed)
    assert "CREATE LOGIN [app_user1]" in ran
    assert "sp_configure" not in ran, "a lab that asked for logins must not take production's settings"
    gate = next(g for g in answer["gates"] if g["name"] == "replay.include")
    assert "left out on purpose: sp_configure" in gate["detail"]


def test_without_include_the_whole_bundle_is_replayed_as_before(monkeypatch, tmp_path):
    _answer, cursor = _replay(monkeypatch, tmp_path)

    assert "sp_configure" in "\n".join(cursor.executed)


def test_an_unknown_artifact_in_include_is_refused(monkeypatch, tmp_path):
    with pytest.raises(si.SqlServerInstanceError, match="Unknown artifact"):
        _replay(monkeypatch, tmp_path, include=["logins", "loginz"])


# --------------------------------------------------------------------------- #
# 1.488 - step 3 says what failed and why
# --------------------------------------------------------------------------- #

_FAILED = {
    "ok": False, "status": "FAIL", "error": "blocked by replay.logins", "blockers": ["replay.logins"],
    "evidence_file": "runtime/evidence/sqlserver-replay-instance/20261201_014519.json",
    "gates": [
        {"name": "replay.server_roles", "status": "OK", "detail": "21 ok, 0 failed"},
        {"name": "replay.logins", "status": "FAIL", "detail": "27 ok, 9 failed, 1 unsupported on this edition",
         "data": [
             "('42000', \"[42000] [Microsoft][ODBC Driver 18 for SQL Server][SQL Server]The database "
             "'SALES_DB' does not exist. Supply a valid database name. (15010) (SQLExecDirectW)\") | "
             "IF NOT EXISTS (SELECT 1 FROM sys.server_principals WHERE name = 'app_user1')",
             "('42000', \"[42000] [Microsoft][ODBC Driver 18 for SQL Server][SQL Server]The database "
             "'SALES_DB' does not exist. Supply a valid database name. (15010) (SQLExecDirectW)\") | "
             "IF NOT EXISTS (SELECT 1 FROM sys.server_principals WHERE name = 'app_user2')"]},
    ],
}


def test_a_failed_replay_is_summarized_with_each_distinct_error_once_and_what_it_hit():
    summary = sm.summarize(_FAILED)

    failure = summary["failures"][0]
    assert failure.startswith("replay.logins: 27 ok, 9 failed")
    assert "2 x The database 'SALES_DB' does not exist. Supply a valid database name. (15010)" in failure
    assert "app_user1, app_user2" in failure
    assert summary["replayed"] == ["server_roles: 21 ok, 0 failed"]


# Step 3 of an SQL Server restore's list, as step 0 named it (2.5.0, 2.2.0.5).
BEFORE = {"number": 3, "name": "Instance metadata before the restore", "step": "restore_metadata_before"}


def test_step_3_of_a_failed_replay_says_the_failure_the_replayed_and_the_evidence():
    report = {"target": "LAB-2025", **sm.summarize(_FAILED)}

    said = restore_messages.metadata_step("DRILL", BEFORE, report=report)
    lines = "\n".join(said["flow_lines"])

    assert said["flow_title"].endswith("3. Instance metadata before the restore FAILED")
    assert "❌ blocked by replay.logins" in lines
    assert "does not exist" in lines and "app_user1" in lines
    assert "- server_roles: 21 ok, 0 failed" in lines
    assert "- evidence: runtime/evidence/sqlserver-replay-instance/20261201_014519.json" in lines
    assert lines.endswith("- the restore itself is unaffected")


def test_step_3_of_a_replay_that_worked_names_what_it_replayed():
    report = {"target": "LAB-2025", "ok": True, "status": "WARN",
              "replayed": ["logins: 36 ok, 0 failed"],
              "warnings": ["replay.logins.default_database: 9 login(s) created with default database master"]}

    lines = restore_messages.metadata_step("DRILL", BEFORE, report=report)["flow_lines"]

    assert lines[0] == "✅ replayed onto LAB-2025 · WARN"
    assert "- logins: 36 ok, 0 failed" in lines
    assert any(line.startswith("⚠ replay.logins.default_database") for line in lines)


# --------------------------------------------------------------------------- #
# 1.489 - the dry run names the metadata steps
# --------------------------------------------------------------------------- #

def _dry_run(tmp_path, plan):
    """A restore's dry run - step 0 alone, its steps the rows of its kind's list (2.5.0, 2.2.0.5) - onto a target that
    reads the source's folder, with ``plan`` as its ``server_metadata``."""
    from conftest import restore_entry

    from dbabrain.backup_restore import restore_by_id, restore_flow
    from dbabrain.db.backup_catalog import BackupCatalogStore

    catalog = BackupCatalogStore(tmp_path / "catalog.sqlite")
    catalog.initialize()
    prep = restore_by_id.Prepared(
        restore_id="DRILL", job=restore_entry(is_remote=False, server_metadata=plan), engine="sqlserver",
        planner=None, secrets={}, host={}, point_in_time="", copy_only=False, dry_run=True, skip_transfer=False,
        data_dir=tmp_path, key=None, key_base64=None)
    chain = [{"op": "restore-full", "database": "APP", "files": [{"name": "APP_FULL.bak", "file_type": "FULL"}]}]
    return restore_flow.steps_said(restore_flow.dry_rows(prep, catalog=catalog, chain=chain))


def test_the_dry_run_names_the_metadata_steps_where_they_run(tmp_path):
    plan = sm.parse_server_metadata(
        {"enabled": True, "source": "repository", "path": "/mnt/nas/SRC/_instance",
         "artifacts": ["logins", "server_roles", "permissions"], "phases": ["pre-database"]},
        label="DRILL", for_restore=True)
    steps = _dry_run(tmp_path, plan)

    assert "3 Instance metadata before the restore - logins, server_roles, permissions replayed from the " \
           "repository's sealed bundle /mnt/nas/SRC/_instance (decrypted on this node), before the databases " \
           "(logins with their SIDs, so the restored users are not orphaned)" in steps
    # The phase the entry does not list is switched off by the field that lists them.
    assert any(step.startswith("9 Instance metadata after the restore (off: server_metadata.phases is ")
               for step in steps), steps


def test_an_entry_with_metadata_off_plans_no_metadata_step(tmp_path):
    steps = _dry_run(tmp_path, sm.ServerMetadataPlan())

    assert [step for step in steps if "metadata" in step] == [
        "3 Instance metadata before the restore (off: server_metadata.enabled is false)",
        "9 Instance metadata after the restore (off: server_metadata.enabled is false)"]


# --------------------------------------------------------------------------- #
# 1.493 - a Windows login of the source machine is not an edition limit
# --------------------------------------------------------------------------- #

def test_a_windows_login_local_to_the_source_is_said_as_such_not_as_unsupported_on_this_edition(monkeypatch, tmp_path):
    from dbabrain.lib import data_sources

    root = _bundle(tmp_path)
    (root / si.SERVER_DIR / "logins.sql").write_text(
        "IF NOT EXISTS (SELECT 1 FROM sys.server_principals WHERE name = 'SRC01\\Administrator')\n"
        "    CREATE LOGIN [SRC01\\Administrator] FROM WINDOWS;\nGO\n", encoding="utf-8")

    class _Refusing(_Cursor):
        def execute(self, sql, params=None):
            if "FROM WINDOWS" in sql:
                raise RuntimeError("[SQL Server]Windows NT user or group 'SRC01\\Administrator' not found. "
                                   "Check the name again. (15401)")
            return super().execute(sql, params)

    cursor = _Refusing({"FROM sys.databases": [{"name": "master"}], "FROM sys.server_principals": []})
    connection = SimpleNamespace(cursor=lambda: cursor, commit=lambda: None, close=lambda: None)
    monkeypatch.setattr(si, "_connect", lambda _request, **_k: (connection, {}))
    monkeypatch.setattr(si, "server_info", lambda _c: {"build": "17.0.1000.7", "edition": "Developer",
                                                       "engine_edition": "3", "collation": ""})
    answer = si.replay_instance({"target": "LAB", "bundle_dir": str(root), "phase": "pre-database",
                                 "include": ["logins"], "confirm": True, "assume_yes": True, "evidence": False,
                                 "policy": data_sources.load_sqlserver_instance_policy()})

    gate = next(g for g in answer["gates"] if g["name"] == "replay.logins")
    assert "unsupported on this edition" not in gate["detail"]
    assert "1 Windows login(s) of the source machine skipped - they exist only there: SRC01\\Administrator" \
        in gate["detail"]


# --------------------------------------------------------------------------- #
# 1.497-1.499 - a login already on the target is the target's own (the drill of 2026-12-02)
# --------------------------------------------------------------------------- #

def _rerun_bundle(tmp_path: Path) -> Path:
    """A source with a disabled sysadmin ``dba`` and an ordinary ``app_user1``, each granted something."""
    root = tmp_path / "bundle"
    (root / si.SERVER_DIR).mkdir(parents=True)
    (root / si.MANIFEST_NAME).write_text(json.dumps({"source": {"build": "10.50.1600.1"}}), encoding="utf-8")
    (root / si.SERVER_DIR / "logins.sql").write_text(
        "-- dbabrain instance metadata: logins\n" + _login("dba", database="SALES_DB", sid="0x01")
        + "ALTER LOGIN [dba] DISABLE;\nGO\n" + _login("app_user1", database="master", sid="0x02"), encoding="utf-8")
    (root / si.SERVER_DIR / "server_roles.sql").write_text(
        "IF EXISTS (SELECT 1 FROM sys.server_principals WHERE name = 'dba')\n"
        "    ALTER SERVER ROLE [sysadmin] ADD MEMBER [dba];\nGO\n"
        "IF EXISTS (SELECT 1 FROM sys.server_principals WHERE name = 'app_user1')\n"
        "    ALTER SERVER ROLE [dbcreator] ADD MEMBER [app_user1];\nGO\n", encoding="utf-8")
    (root / si.SERVER_DIR / "permissions.sql").write_text(
        "IF EXISTS (SELECT 1 FROM sys.server_principals WHERE name = 'dba')\n    DENY CONNECT SQL TO [dba];\nGO\n"
        "IF EXISTS (SELECT 1 FROM sys.server_principals WHERE name = 'app_user1')\n"
        "    GRANT VIEW SERVER STATE TO [app_user1];\nGO\n", encoding="utf-8")
    return root


def _replay_onto(monkeypatch, tmp_path, logins_there: list[dict]):
    from dbabrain.lib import data_sources

    cursor = _Cursor({"FROM sys.databases": [{"name": "master"}], "FROM sys.server_principals": logins_there})
    connection = SimpleNamespace(cursor=lambda: cursor, commit=lambda: None, close=lambda: None)
    monkeypatch.setattr(si, "_connect", lambda _request, **_k: (connection, {}))
    monkeypatch.setattr(si, "server_info", lambda _c: {"build": "17.0.1000.7", "edition": "Developer",
                                                       "engine_edition": "3", "collation": ""})
    answer = si.replay_instance({"target": "LAB", "bundle_dir": str(_rerun_bundle(tmp_path)), "phase": "pre-database",
                                 "include": ["logins", "server_roles", "permissions"], "confirm": True,
                                 "assume_yes": True, "evidence": False,
                                 "policy": data_sources.load_sqlserver_instance_policy()})
    return answer, "\n".join(cursor.executed)


def test_a_login_already_on_the_target_is_not_disabled_made_sysadmin_or_denied_by_the_bundle(monkeypatch, tmp_path):
    """1.497: the guard kept CREATE LOGIN off the target's own ``dba``, but DISABLE, the sysadmin
    membership and the DENY that followed it were not tied to that guard - the target's login took them."""
    answer, ran = _replay_onto(monkeypatch, tmp_path, [{"name": "dba", "sid": "0xFF"}])

    assert "ALTER LOGIN [dba] DISABLE" not in ran
    assert "ADD MEMBER [dba]" not in ran and "TO [dba]" not in ran
    assert "CREATE LOGIN [app_user1]" in ran and "ADD MEMBER [app_user1]" in ran and "TO [app_user1]" in ran, \
        "a login this replay creates takes what the bundle gives it"
    gates = {gate["name"]: gate for gate in answer["gates"]}
    said = gates["replay.logins.existing"]
    assert said["status"] == "WARN" and "1 login(s) already on the target, left as they are" in said["detail"]
    assert said["detail"].endswith(": dba")
    assert "1 left out for logins already on the target" in gates["replay.server_roles"]["detail"]
    assert "1 left out for logins already on the target" in gates["replay.permissions"]["detail"]


def test_a_login_already_on_the_target_is_not_said_to_be_created_with_master(monkeypatch, tmp_path):
    """1.498: the drill said "9 login(s) created with default database master" for nine logins that
    were there from the day before - none was created."""
    answer, _ = _replay_onto(monkeypatch, tmp_path, [{"name": "dba", "sid": "0x01"}])

    assert not any(gate["name"] == "replay.logins.default_database" for gate in answer["gates"])


def test_a_rerun_reads_none_created_and_every_login_already_there(monkeypatch, tmp_path):
    """1.499: a guarded CREATE LOGIN whose login exists runs as a no-op, so a first run and a rerun
    both read "36 ok". The count says which."""
    first, _ = _replay_onto(monkeypatch, tmp_path / "first", [])
    rerun, ran = _replay_onto(monkeypatch, tmp_path / "rerun", [{"name": "dba", "sid": "0x01"},
                                                                {"name": "app_user1", "sid": "0x02"}])

    detail = {gate["name"]: gate["detail"] for gate in first["gates"]}["replay.logins"]
    assert detail.startswith("2 created, 0 already on the target, 0 failed")
    detail = {gate["name"]: gate["detail"] for gate in rerun["gates"]}["replay.logins"]
    assert detail.startswith("0 created, 2 already on the target, 0 failed")
    assert "CREATE LOGIN" not in ran and "ADD MEMBER" not in ran and "GRANT" not in ran
