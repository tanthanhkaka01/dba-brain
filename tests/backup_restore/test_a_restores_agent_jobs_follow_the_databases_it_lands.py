"""A restore's Agent jobs follow the databases it lands, and are created as its entry states (ORD 531, 2.7.0.9).

Restore run 23953 (2026-12-19) restored twelve databases of 50.253 onto 100.108 under new names (``Hr`` as
``Hr_50253PIT``) and replayed the source's Agent jobs after them. The replay handed each job step the source's
``@database_name`` as it was: 8 jobs naming ``DtradeProduction`` and ``Hr`` failed with *The specified @database_name
does not exist (14262)*, and the 14 it made were enabled on their source schedules, some reaching the source's linked
servers - they were disabled by hand two minutes later.

Now the export writes the jobs as data beside their SQL; the replay renders them for the target: each step's
database through the restore's ``database_mappings``, a job naming a database it does not restore left out and
named, every job created enabled or disabled as the entry's ``server_metadata.agent_jobs_enabled`` says - a field
with no default.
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
from dbabrain.lib.restore import stated


@pytest.fixture(autouse=True)
def _instance_policy(estate):
    write_sqlserver_instance_policy(estate.data_dir)


def _step(database: str | None, *, step_id: int = 1) -> dict:
    return {"step_id": step_id, "step_name": f"step {step_id}", "subsystem": "TSQL", "command": "EXEC dbo.go;",
            "database_name": database, "on_success_action": 1, "on_fail_action": 2, "retry_attempts": 0,
            "retry_interval": 0, "on_success_step_id": 0, "on_fail_step_id": 0, "proxy_name": None}


def _job(name: str, *databases: str | None, enabled: bool = True, skipped: str | None = None) -> dict:
    return {"name": name, "job_id": f"id-{name}", "enabled": enabled, "owner": "sa", "description": None,
            "category": "", "skipped": skipped,
            "steps": [_step(database, step_id=number) for number, database in enumerate(databases, start=1)],
            "schedules": [f"{name} nightly"]}


_JOBS = [_job("Hr_staff_update", "Hr"), _job("Dtrade_insert", "DtradeProduction", "Hr"),
         _job("Maintenance_purge", "master"), _job("Copy_from_payroll", "Payroll"), _job("CmdExec_only", None),
         _job("Repl_agent", "Hr", skipped="category REPL-Distribution is not portable")]

_LANDED = [{"source_database": "Hr", "target_database": "Hr_50253PIT"},
           {"source_database": "DtradeProduction", "target_database": "DtradeProduction_50253PIT"}]


def _bundle(tmp_path: Path, *, record: bool = True) -> Path:
    root = tmp_path / "bundle"
    (root / si.SERVER_DIR).mkdir(parents=True)
    (root / si.MANIFEST_NAME).write_text(json.dumps({"source": {"build": "10.50.1600.1"}, "secret_prefix": "SRC"}),
                                         encoding="utf-8")
    (root / si.SERVER_DIR / "agent_jobs.sql").write_text(
        si._render("agent_jobs", {}, source="SRC", body=si.render_agent_jobs(_JOBS)), encoding="utf-8")
    if record:
        (root / si.SERVER_DIR / si.AGENT_JOBS_RECORD).write_text(json.dumps({"jobs": _JOBS}), encoding="utf-8")
    return root


class _Cursor:
    rowcount = -1
    description = ()

    def __init__(self):
        self.executed: list[str] = []

    def execute(self, sql, params=None):
        self.executed.append(sql)
        return self

    def fetchall(self):
        return []

    def fetchmany(self, size):
        return []

    def nextset(self):
        return False


def _replay(monkeypatch, tmp_path, *, record: bool = True, **request):
    from dbabrain.lib import data_sources

    cursor = _Cursor()
    connection = SimpleNamespace(cursor=lambda: cursor, commit=lambda: None, close=lambda: None)
    monkeypatch.setattr(si, "_connect", lambda _request, **_k: (connection, {}))
    monkeypatch.setattr(si, "server_info", lambda _cursor: {"build": "17.0.1000.7", "edition": "Developer",
                                                            "engine_edition": "3", "collation": ""})
    answer = si.replay_instance({"target": "LAB", "bundle_dir": str(_bundle(tmp_path, record=record)),
                                 "phase": "post-database", "include": ["agent_jobs"], "confirm": True,
                                 "assume_yes": True, "evidence": False,
                                 "policy": data_sources.load_sqlserver_instance_policy(), **request})
    return answer, "\n".join(cursor.executed)


def test_each_job_step_names_the_database_as_the_restore_lands_it(monkeypatch, tmp_path):
    _answer, ran = _replay(monkeypatch, tmp_path, database_mappings=_LANDED, agent_jobs_enabled=False)

    assert "@database_name = 'Hr_50253PIT'" in ran
    assert "@database_name = 'DtradeProduction_50253PIT'" in ran
    assert "@database_name = 'Hr'" not in ran and "'DtradeProduction'" not in ran, \
        "run 23953: a step handed the source's name failed 14262 on a target that holds it renamed"


def test_a_job_naming_a_database_the_restore_does_not_land_is_left_out_and_named(monkeypatch, tmp_path):
    answer, ran = _replay(monkeypatch, tmp_path, database_mappings=_LANDED, agent_jobs_enabled=False)

    assert "Copy_from_payroll" not in ran
    gate = next(g for g in answer["gates"] if g["name"] == "replay.agent_jobs.left_out")
    assert "1 job(s) left out" in gate["detail"] and "Copy_from_payroll (Payroll)" in gate["detail"]
    # A step in a database every instance has, or in none, needs nothing restored.
    assert "Maintenance_purge" in ran and "CmdExec_only" in ran
    assert "Repl_agent" not in ran


def test_the_jobs_are_created_as_the_entry_states(monkeypatch, tmp_path):
    _answer, ran = _replay(monkeypatch, tmp_path, database_mappings=_LANDED, agent_jobs_enabled=False)
    assert "@enabled = 1" not in ran and "@enabled = 0" in ran

    answer, ran = _replay(monkeypatch, tmp_path / "on", database_mappings=_LANDED, agent_jobs_enabled=True)
    assert "@enabled = 0" not in ran and "@enabled = 1" in ran
    gate = next(g for g in answer["gates"] if g["name"] == "replay.agent_jobs")
    assert gate["detail"].endswith("created enabled")


def test_a_bundle_without_the_jobs_record_is_refused_never_replayed_as_the_source_had_them(monkeypatch, tmp_path):
    answer, ran = _replay(monkeypatch, tmp_path, record=False, database_mappings=_LANDED, agent_jobs_enabled=False)

    assert "sp_add_job" not in ran
    gate = next(g for g in answer["gates"] if g["name"] == "replay.agent_jobs")
    assert gate["status"] == "FAIL" and si.AGENT_JOBS_RECORD in gate["detail"]


def test_a_malformed_mapping_is_refused_before_anything_is_connected_to(monkeypatch, tmp_path):
    with pytest.raises(si.SqlServerInstanceError, match="source_database, target_database"):
        _replay(monkeypatch, tmp_path, database_mappings=[{"source_database": "Hr"}], agent_jobs_enabled=False)


def test_a_restore_hands_its_replay_what_it_landed_and_what_its_entry_states(monkeypatch, tmp_path):
    plan = sm.parse_server_metadata({"enabled": True, "source": "node", "on_unsupported": "skip",
                                     "agent_jobs_enabled": False}, label="DRILL", for_restore=True)
    seen: dict = {}
    from dbabrain.backup_restore import instance_metadata

    monkeypatch.setattr(instance_metadata, "replay_instance", lambda request: seen.update(request) or {"ok": True})
    sm.replay_for_restore(plan, phase="post-database", bundle_dir=tmp_path, target="LAB",
                          restored=[("Hr", "Hr_50253PIT")])

    assert seen["database_mappings"] == [{"source_database": "Hr", "target_database": "Hr_50253PIT"}]
    assert seen["agent_jobs_enabled"] is False


def test_an_entry_that_replays_jobs_and_does_not_state_how_they_are_created_is_refused():
    record = {"db_type": "sqlserver", "server_metadata": {"enabled": True, "artifacts": [],
                                                          "phases": ["pre-database", "post-database"]}}
    assert "server_metadata.agent_jobs_enabled" in {field.name for field in stated.SCRIPT_RESTORE_FIELDS
                                                    if field.applies is None or field.applies(record, None)}
    # A block that replays no job states nothing about them.
    logins_only = {"db_type": "sqlserver", "server_metadata": {"enabled": True, "artifacts": ["logins"],
                                                               "phases": ["pre-database"]}}
    assert "server_metadata.agent_jobs_enabled" not in {
        field.name for field in stated.SCRIPT_RESTORE_FIELDS if field.applies is None or field.applies(logins_only, None)}


def test_the_phase_is_skipped_and_said_when_the_entry_states_nothing_or_names_no_database(tmp_path):
    unstated = sm.parse_server_metadata({"enabled": True, "source": "node", "on_unsupported": "skip"},
                                        label="DRILL", for_restore=True)
    line, report = sm.replay_phase(unstated, phase="post-database", label="DRILL", source_server_id="SRC",
                                   restored=[("Hr", "Hr")])
    assert report["status"] == "SKIPPED" and "agent_jobs_enabled is not stated" in report["error"]

    stated_off = sm.parse_server_metadata({"enabled": True, "source": "node", "on_unsupported": "skip",
                                           "agent_jobs_enabled": False}, label="DRILL", for_restore=True)
    _line, report = sm.replay_phase(stated_off, phase="post-database", label="DRILL", source_server_id="SRC",
                                    restored=None)
    assert report["status"] == "SKIPPED" and "databases this restore landed are not known" in report["error"]


def test_the_block_refuses_its_own_database_mappings_and_a_backup_states_no_job_flag():
    with pytest.raises(sm.ServerMetadataConfigError, match="database_mappings"):
        sm.parse_server_metadata({"enabled": True, "source": "node", "agent_jobs_enabled": False,
                                  "database_mappings": _LANDED}, label="DRILL", for_restore=True)
    with pytest.raises(sm.ServerMetadataConfigError, match="agent_jobs_enabled"):
        sm.parse_server_metadata({"enabled": True, "agent_jobs_enabled": "no"}, label="DRILL", for_restore=True)
    with pytest.raises(sm.ServerMetadataConfigError, match="agent_jobs_enabled"):
        sm.parse_server_metadata({"enabled": True, "agent_jobs_enabled": False}, label="BACKUP")


def test_step_9_says_the_jobs_it_left_out():
    report = sm.summarize({"ok": True, "status": "OK", "gates": [
        {"name": "replay.agent_jobs", "status": "OK", "detail": "7 ok, 0 failed, created disabled"},
        {"name": "replay.agent_jobs.left_out", "status": "OK",
         "detail": "1 job(s) left out - the databases they name are not restored by this entry: Copy_from_payroll "
                   "(Payroll)"}]})

    lines = restore_messages.metadata_step("DRILL", {"number": 9, "name": "Instance metadata after the restore"},
                                           report={"target": "LAB", **report})["flow_lines"]
    assert "- agent_jobs: 7 ok, 0 failed, created disabled" in lines
    assert any(line.startswith("- left out: agent_jobs: 1 job(s) left out") and "Copy_from_payroll" in line
               for line in lines)


def test_the_export_writes_the_jobs_as_data_beside_their_sql():
    class _Rows(_Cursor):
        def __init__(self):
            super().__init__()
            self._rows: list[dict] = []

        def execute(self, sql, params=None):
            self._rows = ([{"job_id": "J1", "name": "Hr_staff_update", "enabled": 1, "description": None,
                            "notify_level_email": 0, "category_name": "", "owner_name": "sa", "notify_operator": None}]
                          if "FROM msdb.dbo.sysjobs AS j" in sql else
                          [{"job_id": "J1", "step_id": 1, "step_name": "s", "subsystem": "TSQL", "command": "x",
                            "database_name": "Hr", "on_success_action": 1, "on_fail_action": 2, "retry_attempts": 0,
                            "retry_interval": 0, "on_success_step_id": 0, "on_fail_step_id": 0, "proxy_name": None}]
                          if "sysjobsteps" in sql else [])
            self.description = tuple((key,) for key in (self._rows[0] if self._rows else {}))
            return self

        def fetchall(self):
            return [tuple(row.values()) for row in self._rows]

        def fetchmany(self, size):
            taken, self._rows = self._rows[:size], self._rows[size:]
            return [tuple(row.values()) for row in taken]

    text, jobs = si._export_agent_jobs(_Rows(), {"agent_jobs": {}}, {}, "SRC")

    assert jobs[0]["name"] == "Hr_staff_update" and jobs[0]["steps"][0]["database_name"] == "Hr"
    assert "@database_name = 'Hr'" in text, "the .sql stays the source's jobs as they are, for a person to read"
