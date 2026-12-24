"""A restore runs with its target machine's own facts, read from the target's instance record (rules R59).

Oracle's home and SID, PostgreSQL's data directory, binaries and port are facts of the machine a restore lands on.
Until 2.2 every restore entry onto a machine restated them in its env, and the one place that should have known -
the instance - did not: an ``imp`` of the 1.236 dump onto rac01 (2026-12-15) ran ``sqlplus`` over an SSH login
that reads no profile, with no home named anywhere, and found no ``sqlplus``. Since item 1.604 they are the
target's ``db_instances.json`` fields (``oracle_home``, ``instance_name`` / ``sid``, ``pg_data_dir``,
``pg_bin_dir``, ``port``), a restore reads them there and nowhere else, an entry that still states one is
refused - one place per fact - and ``upgrade-config`` (step ``instance-facts``) moves an old entry's onto its
target. These hold each of those.

And they are read before the copy, not after it: the plan that needs them is made of what the copy staged, so a target
whose record lacked its data directory was found out only once the whole chain had crossed, and by no dry run.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from conftest import machine, restore_entry, restore_target, run_rows, stated, whole
from dbabrain.backup_restore import restore_by_id, restore_script
from dbabrain.lib import data_sources, instance_fields

#: The reading itself, before the suite stands in for it (conftest: a faked planner needs no facts of its target).
READ = restore_by_id.read_what_the_target_states

_RUNS = [{"backup_run_id": 1, "ended_at": "2026-12-14T19:30:00Z"}]
_FILES = [{"backup_run_id": 1, "file_name": "LBR_FULL_1.dmp", "file_type": "EXP_DUMP"}]


def _entry(**over) -> dict:
    entry = {"restore_id": "ORA8I_TO_RAC01_IMP", "db_type": "oracle", "server_id": "SRC", "target_server_id": "TGT",
             "backup_dir": "D:\\ORABK", "script": "oracle", "target_backup_dir": "/u01/dbabrain_restore/imp",
             "source_backup_host_dir": "D:\\ORABK", "cleanup_retention": 7200,
             "time_window": {"from_hour": 0, "to_hour": 23}, "overwrite_existing": False, "action": "restore",
             "restore_from": "repository", "oracle_restore_method": "imp",
             "env": {"IMP_PDB": "PRIDBPDB1", "IMP_SCHEMAS": "LTR", "NLS_LANG": "AMERICAN_AMERICA.WE8ISO8859P1"}}
    entry.update(over)
    return whole("restore_entry", stated(entry))


def _job(tmp_path, entry):
    from dbabrain.backup_restore.restore_script import load_script_restores

    path = tmp_path / "restore_config.json"
    path.write_text(json.dumps({"backup_restore": {"restores": [entry]}}), encoding="utf-8")
    return load_script_restores(path)[0]


def _plan(monkeypatch, tmp_path, job, host):
    monkeypatch.setattr(restore_by_id, "_locked", lambda: False)
    catalog = SimpleNamespace(oracle_chain_rows=lambda server_id: (_RUNS, _FILES))
    return restore_by_id._plan_oracle(job, {}, point_in_time="", host=host, data_dir=tmp_path, catalog=catalog)


def test_an_import_onto_the_host_runs_with_the_target_instances_home_and_sid(monkeypatch, tmp_path):
    restore_target(tmp_path, instance_name="pridb1", oracle_home="/u01/app/product/db26ai")
    [step] = _plan(monkeypatch, tmp_path, _job(tmp_path, _entry()), {"runtime": "linux"})
    request = step["request"]
    assert (request["oracle_sid"], request["oracle_home"]) == ("pridb1", "/u01/app/product/db26ai")

    # The import's commands start with that home's bin on PATH and the SID - the words a DUPLICATE's start with.
    from dbabrain.common.restorestep.oracle import environment

    assert environment(request) == ("export ORACLE_HOME=/u01/app/product/db26ai "
                                    "PATH=/u01/app/product/db26ai/bin:$PATH; export ORACLE_SID=pridb1; ")


def test_a_sid_other_than_the_instance_name_is_the_one_used(monkeypatch, tmp_path):
    restore_target(tmp_path, instance_name="PRIDB", sid="pridb1", oracle_home="/u01/app/product/db26ai")
    [step] = _plan(monkeypatch, tmp_path, _job(tmp_path, _entry()), {"runtime": "linux"})
    assert step["request"]["oracle_sid"] == "pridb1"


def test_in_a_container_the_image_s_home_is_used_and_none_is_asked_for(monkeypatch, tmp_path):
    restore_target(tmp_path, container_name="ora")
    [step] = _plan(monkeypatch, tmp_path, _job(tmp_path, _entry()), {"runtime": "docker", "container": "ora"})
    assert step["request"]["oracle_sid"] == "FREE" and "oracle_home" not in step["request"]


def test_a_target_instance_without_its_home_is_refused_before_anything_runs(monkeypatch, tmp_path):
    target = restore_target(tmp_path)
    target.pop("oracle_home")
    (tmp_path / "db_instances.json").write_text(json.dumps({"db_instances": [target]}), encoding="utf-8")
    with pytest.raises(restore_by_id.RestoreByIdError, match="TGT states no oracle_home"):
        _plan(monkeypatch, tmp_path, _job(tmp_path, _entry()), {"runtime": "linux"})
    # Nor is a target missing from the inventory taken as anything.
    with pytest.raises(restore_by_id.RestoreByIdError, match="ELSEWHERE is not in db_instances.json"):
        _plan(monkeypatch, tmp_path, _job(tmp_path, _entry(target_server_id="ELSEWHERE")), {"runtime": "linux"})


def test_the_step_itself_refuses_an_import_on_the_host_with_no_home():
    from dbabrain.common.restorestep import RestoreStepError
    from dbabrain.common.restorestep import oracle_import

    with pytest.raises(RestoreStepError, match="oracle_home is required"):
        oracle_import.apply_import("full", {"host": {"runtime": "linux", "host": "192.0.2.1"}, "pdb": "P",
                                            "schemas": ["S"], "nls_lang": "AMERICAN_AMERICA.WE8ISO8859P1", "default_tablespace": "USERS",
                                            "length_semantics": "BYTE", "timeout_seconds": 60}, ["/x.dmp"])


@pytest.mark.parametrize("name", sorted(instance_fields.ENTRY_ENV_FACTS))
def test_an_entry_that_restates_a_machine_fact_is_refused(monkeypatch, tmp_path, name):
    restore_target(tmp_path, instance_name="pridb1", oracle_home="/u01/app/product/db26ai")
    entry = _entry()
    entry["env"][name] = "anything"
    with pytest.raises(restore_by_id.RestoreByIdError, match=f"env {name} restates its target machine"):
        _plan(monkeypatch, tmp_path, _job(tmp_path, entry), {"runtime": "linux"})


def test_a_postgresql_restore_takes_the_data_directory_port_and_binaries_of_its_target(tmp_path):
    record = restore_target(tmp_path, db_type="postgresql", port=5442, pg_data_dir="/srv/pg/18/main",
                            pg_bin_dir="/usr/lib/postgresql/18/bin")
    job = SimpleNamespace(restore_id="PG", target_server_id="TGT", env={})
    facts = restore_by_id._target_facts(job, "postgresql", host={"runtime": "linux"}, data_dir=tmp_path)
    assert facts == {"pg_data_dir": "/srv/pg/18/main", "port": 5442, "pg_bin_dir": "/usr/lib/postgresql/18/bin"}
    # In a container psql takes the cluster's own port: the record's is the one published on the host.
    assert restore_by_id._target_facts(job, "postgresql", host={"runtime": "docker"}, data_dir=tmp_path) == {
        "pg_data_dir": record["pg_data_dir"]}


def test_check_objects_names_an_entry_that_restates_one(tmp_path):
    from dbabrain.lib.shared_objects import restated_instance_facts

    entry = _entry()
    entry["env"]["ORACLE_HOME"] = "/u01/app/product/db26ai"
    (tmp_path / "restore_config.json").write_text(json.dumps({"backup_restore": {"restores": [entry]}}),
                                                  encoding="utf-8")
    [found] = restated_instance_facts(tmp_path)
    assert (found["field"], found["kind"]) == ("env.ORACLE_HOME", "value") and "oracle_home" in found["detail"]


def _upgrade(tmp_path, *, dry_run=False):
    from dbabrain.common import config_upgrade

    return config_upgrade.upgrade({"data_dir": str(tmp_path), "steps": ["instance-facts"], "dry_run": dry_run})


def test_upgrade_config_moves_each_fact_onto_the_target_and_a_second_run_writes_nothing(tmp_path):
    record = restore_target(tmp_path, instance_name="pridb1")
    record.pop("oracle_home")
    (tmp_path / "db_instances.json").write_text(json.dumps({"db_instances": [record]}, indent=2), encoding="utf-8")
    entry = _entry()
    entry["env"].update({"ORACLE_HOME": "/u01/app/product/db26ai", "ORACLE_SID": "PRIDB1"})
    (tmp_path / "restore_config.json").write_text(json.dumps({"backup_restore": {"restores": [entry]}}, indent=2),
                                                  encoding="utf-8")
    _message, data = _upgrade(tmp_path)
    assert data["conflicts"] == 0 and data["records_changed"] == 1
    [moved] = json.loads((tmp_path / "db_instances.json").read_text(encoding="utf-8"))["db_instances"]
    assert (moved["oracle_home"], moved["instance_name"]) == ("/u01/app/product/db26ai", "pridb1")
    [after] = json.loads((tmp_path / "restore_config.json").read_text(encoding="utf-8"))["backup_restore"]["restores"]
    assert not instance_fields.entry_env_facts(after) and after["env"]["IMP_PDB"] == "PRIDBPDB1"
    assert _upgrade(tmp_path)[1]["records_changed"] == 0


def test_a_fact_the_target_states_otherwise_is_a_conflict_and_nothing_moves(tmp_path):
    restore_target(tmp_path, oracle_home="/u01/app/product/db26ai")
    entry = _entry()
    entry["env"]["ORACLE_HOME"] = "/opt/oracle/other"
    path = tmp_path / "restore_config.json"
    path.write_text(json.dumps({"backup_restore": {"restores": [entry]}}, indent=2), encoding="utf-8")
    before = path.read_bytes()
    _message, data = _upgrade(tmp_path)
    assert data["conflicts"] == 1 and path.read_bytes() == before


# --------------------------------------------------------------------------- #
# What the record lacks is said before anything is copied, on every engine
# --------------------------------------------------------------------------- #
LACKING = [("oracle", {}, "oracle_home", "LAB-01 states no oracle_home"),
           ("oracle", {}, "instance_name", "LAB-01 states no instance_name"),
           ("postgresql", {}, "pg_data_dir", "LAB-01 states no pg_data_dir"),
           ("postgresql", {}, "pg_bin_dir", "LAB-01 states no pg_bin_dir"),
           # Replacing what is there, nothing else asks a SQL Server before its copy.
           ("sqlserver", {"overwrite_existing": True, "env": {"MSSQL_USER": "restorer"}}, "port",
            "the target's SQL Server port is not stated")]


@pytest.fixture
def onto_a_target_lacking(monkeypatch):
    """The target ``LAB-01`` of ``restore_entry``, every field of its engine stated but one."""
    def lacking(engine, field):
        record = machine({"server_id": "LAB-01", "db_type": engine, "ip": "192.0.2.50", "active": True, "port": 1521})
        record.pop(field)
        monkeypatch.setattr(data_sources, "load_db_instances", lambda *_a, **_k: [record])
        monkeypatch.setattr(restore_by_id, "read_what_the_target_states", READ)
        monkeypatch.setattr(restore_by_id, "_locked", lambda: False)
    return lacking


@pytest.mark.parametrize("engine, fields, lacks, said", LACKING)
def test_what_the_targets_record_lacks_stops_the_restore_before_a_file_is_copied(
        restore_from_the_store, onto_a_target_lacking, engine, fields, lacks, said):
    onto_a_target_lacking(engine, lacks)

    with pytest.raises(restore_by_id.RestoreByIdError, match=said):
        restore_from_the_store(restore_entry(engine, **fields), plan=[])

    assert restore_from_the_store.copies == [] and restore_from_the_store.ops == []
    assert [(row["number"], row["state"]) for row in run_rows(restore_from_the_store.catalog)] == [(0, "failed")]


@pytest.mark.parametrize("engine, fields, lacks, said", LACKING)
def test_a_dry_run_says_what_the_targets_record_lacks(
        restore_from_the_store, onto_a_target_lacking, monkeypatch, engine, fields, lacks, said):
    onto_a_target_lacking(engine, lacks)
    monkeypatch.setattr(restore_script, "plan_transfer", lambda *a, **k: {"files": [], "would_refuse": ["no room"]})
    monkeypatch.setattr(restore_by_id, "_where_it_lands", lambda *a, **k: [])
    monkeypatch.setattr(restore_by_id, "in_line_order", lambda job, catalog, moment, paths: paths)

    answer = restore_from_the_store(restore_entry(engine, **fields), plan=[], request={"dry_run": True})

    assert said in answer["would_refuse"][0] and "no room" in answer["would_refuse"], answer["would_refuse"]
    assert restore_from_the_store.copies == []


def test_a_copy_only_run_restores_nothing_and_asks_the_record_nothing(restore_from_the_store, onto_a_target_lacking):
    onto_a_target_lacking("postgresql", "pg_data_dir")

    restore_from_the_store(restore_entry("postgresql"), plan=[], request={"copy_only": True})

    assert len(restore_from_the_store.copies) == 1
