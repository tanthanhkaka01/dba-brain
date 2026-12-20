"""Each step function of a backup or a restore answers its plan form, and asking it changes nothing.

Step 0 of every run asks each step of its kind's list what it will act on, before anything runs: step 1 is said
from those answers, and a step that cannot run is refused there, by name - never found out halfway (2.5.0, item
2.2.0.5). A plan form that wrote a file, a row or a command on a host would make step 0 a step of its own; one that
answered an undeclared shape would make step 1 say a guess. So every function the registry holds is asked here on
an entry of its own app: its answer is the declared ``output_step_plan``, the store is the same row for row after
it, and no command reaches a host. A step is ``off`` only where the entry's config says so, with the field and its
value; a field the entry does not state is refused by name, never read as a default.
"""

from __future__ import annotations

import dataclasses
import json
from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import backup as B
from dbabrain.backup_restore import restore_by_id as R
from dbabrain.backup_restore import restore_flow as F
from dbabrain.backup_restore import steps as S
from dbabrain.backup_restore.server_metadata import ServerMetadataPlan
from dbabrain.db import backend
from dbabrain.db import flow_steps as FS
from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.lib.paths import DEFAULT_DATA_DIR

EXAMPLE = DEFAULT_DATA_DIR / "restore_config.example.json"
SEED = FS.read_seed()


@pytest.fixture()
def catalog(tmp_path):
    backend.reset_schema_ready()
    store = BackupCatalogStore(tmp_path / "catalog.sqlite")
    store.initialize()
    yield store
    backend.reset_schema_ready()


@pytest.fixture()
def no_host(monkeypatch):
    """Any command a plan form sent towards a host - recorded, and failing the test."""
    sent: list[str] = []

    def refuse(op, *_args, **_kwargs):
        sent.append(op)
        raise AssertionError(f"a plan form ran {op}")

    from dbabrain.transport import common_cli

    for name in ("run", "run_allowing_failure"):
        monkeypatch.setattr(common_cli, name, refuse)
    return sent


def _backup_job(**offload):
    job = next(j for j in B.load_backup_jobs(EXAMPLE) if j.db_type == "sqlserver")
    stated = {"enabled": True, "server_id": "REPO-01", "folder": "/mnt/nas", "encrypt": True, "delete_source": True,
              "repository_check": True, **offload}
    return dataclasses.replace(job, offload=dataclasses.replace(job.offload, **stated))


def _restore_job(*, engine="sqlserver", phases=("pre-database", "post-database"), enabled=True, encrypted=True):
    return SimpleNamespace(
        restore_id="APP_TO_LAB", server_id="SRC-01", target_server_id="LAB-01", db_type=engine, checkdb=True,
        env={}, env_secrets={"BACKUP_ENCRYPTION_PASSWORD": "BACKUP_ENC_APP"} if encrypted else {},
        server_metadata=ServerMetadataPlan(enabled=enabled, phases=tuple(phases)), is_remote=True,
        restore_from="repository")


def _prepared(job, *, copy_only=False):
    return R.Prepared(restore_id=job.restore_id, job=job, engine=job.db_type, planner=None, secrets={}, host={},
                      point_in_time="", copy_only=copy_only, dry_run=False, skip_transfer=False, data_dir=None,
                      key=None, key_base64=None)


CHAIN = [
    {"op": "restore-full", "database": "APP", "files": [{"name": "APP_FULL.bak", "file_type": "FULL"}]},
    {"op": "restore-diff", "database": "APP", "files": [{"name": "APP_DIFF.bak", "file_type": "DIFF"}]},
    {"op": "restore-log", "database": "APP", "files": [{"name": "APP_LOG_1.trn", "file_type": "LOG"},
                                                       {"name": "APP_LOG_2.trn", "file_type": "LOG"}]},
]


def _backup_context(catalog, job=None, *, level="full"):
    job = job or _backup_job()
    return S.StepContext(app="backup", kind=f"backup.sqlserver.{level}", level=level, entry=job,
                         fields=S.backup_fields(job), catalog=catalog, steps=11)


def _restore_context(catalog, job=None, *, chain=CHAIN, copy_only=False):
    job = job or _restore_job()
    return S.StepContext(app="restore", kind="restore.sqlserver", level=None, entry=job,
                         fields=S.restore_fields(job), catalog=catalog, prepared=_prepared(job, copy_only=copy_only),
                         chain=chain, steps=12)


def _context_for(function, catalog):
    return _restore_context(catalog) if function.startswith("restore_") else _backup_context(catalog)


def _snapshot(catalog):
    with catalog.connect() as conn:
        tables = [row["name"] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {table: [tuple(row) for row in conn.execute(f"SELECT * FROM {table}").fetchall()] for table in tables}


def _failed_run(catalog, *, server_id, level, step="copy_started", number=4, recoverable="yes"):
    """A backup run of ``server_id`` and ``level`` whose step ``number`` failed - what a recover step finds."""
    with catalog.connect() as conn:
        run_id = conn.execute(
            "INSERT INTO backup_runs (backup_id, server_id, engine, level, started_at, status) "
            "VALUES (?, ?, 'sqlserver', ?, ?, 'DONE')",
            (f"{server_id}_{level}", server_id, level, f"2026-12-1{number}T01:00:00Z")).lastrowid
        kind_step = conn.execute(
            "SELECT ks.flow_kind_step_id FROM flow_kind_steps ks JOIN flow_steps s ON s.flow_step_id = ks.flow_step_id "
            "JOIN flow_kinds k ON k.flow_kind_id = ks.flow_kind_id WHERE k.code = ? AND s.code = ? "
            "AND ks.deleted_at IS NULL", (f"backup.sqlserver.{level}", step)).fetchone()[0]
        conn.execute("INSERT INTO run_steps (flow_kind_step_id, backup_run_id, kind_code, step_code, name, number, "
                     "state, recoverable, error_text) VALUES (?, ?, ?, ?, 'Copy to REPO-01 started', ?, 'failed', ?, "
                     "'the repository did not answer')",
                     (kind_step, run_id, f"backup.sqlserver.{level}", step, number, recoverable))
        conn.commit()
    return run_id


# --------------------------------------------------------------------------- every function, its declared answer
@pytest.mark.parametrize("function", sorted(S.STEP_FUNCTIONS))
def test_every_registered_function_answers_its_declared_plan(function, catalog, no_host):
    held = S.STEP_FUNCTIONS[function]

    answer = held.plan(_context_for(function, catalog))

    assert held.plan.__declared__["answers"] == "output_step_plan"
    assert answer["step_function"] == function
    assert answer["state"] == "planned", answer["reason"]
    assert no_host == []


@pytest.mark.parametrize("function", sorted(S.STEP_FUNCTIONS))
def test_asking_a_plan_changes_nothing_in_the_store_or_on_a_host(function, catalog, no_host):
    _failed_run(catalog, server_id=_backup_job().server_id, level="full")
    context = _context_for(function, catalog)
    before = _snapshot(catalog)

    S.STEP_FUNCTIONS[function].plan(context)

    assert _snapshot(catalog) == before
    assert no_host == []


# --------------------------------------------------------------------------- off only where the config says so
def test_step_0_plans_a_step_the_config_switches_off_as_off_with_its_field_and_value(catalog, no_host):
    job = _backup_job(encrypt=False)
    context = _backup_context(catalog, job)
    with catalog.connect() as conn:
        kind, steps = FS.live_kinds(conn)["backup.sqlserver.full"], FS.live_steps(conn)

    plans = {item["step"]: item["plan"] for item in S.plan_kind(context, kind["steps"], steps)}

    for code in ("encrypt_started", "encrypt_done"):
        assert plans[code]["state"] == "off"
        assert (plans[code]["off_field"], plans[code]["off_value"]) == ("offload_encrypt", "false")
    assert plans["copy_started"]["state"] == "planned"
    assert plans["backup_plain_files_cleared"]["facts"]["encrypt"] is False


def test_a_whole_repository_switched_off_turns_off_each_of_its_steps_by_the_first_field(catalog, no_host):
    context = _backup_context(catalog, _backup_job(enabled=False, encrypt=False))
    with catalog.connect() as conn:
        kind, steps = FS.live_kinds(conn)["backup.sqlserver.full"], FS.live_steps(conn)

    plans = S.plan_kind(context, kind["steps"], steps)

    off = {item["step"]: item["plan"]["off_field"] for item in plans if item["plan"]["state"] == "off"}
    assert off == {code: "offload_enabled" for code in ("copy_started", "copy_done", "encrypt_started",
                                                        "encrypt_done", "backup_plain_files_cleared",
                                                        "repository_upkeep")}
    assert [item["number"] for item in plans] == list(range(len(plans)))


def test_a_switch_the_entry_does_not_state_is_refused_by_name():
    with pytest.raises(S.StepPlanError, match="does not state offload_encrypt"):
        S.stated_off(["offload_enabled", "offload_encrypt"], {"offload_enabled": True}, where="backup X, step 6")


def test_a_switch_that_is_not_true_or_false_is_refused_by_name():
    with pytest.raises(S.StepPlanError, match="offload_encrypt is 'no'"):
        S.stated_off(["offload_encrypt"], {"offload_encrypt": "no"}, where="backup X, step 6")


def test_an_entry_with_no_offload_fields_says_no_step_can_be_switched(catalog):
    job = dataclasses.replace(_backup_job(), offload=None)

    with pytest.raises(S.StepPlanError, match="states no offload_\\* fields"):
        S.backup_fields(job)


def test_a_metadata_phase_the_entry_does_not_list_is_off_by_its_phases(catalog, no_host):
    context = _restore_context(catalog, _restore_job(phases=("post-database",)))

    before = S.plan_restore_metadata_before(context)
    after = S.plan_restore_metadata_after(context)

    assert (before["state"], before["off_field"], json.loads(before["off_value"])) == (
        "off", "server_metadata.phases", ["post-database"])
    assert after["state"] == "planned" and after["facts"]["phase"] == "post-database"


def test_metadata_switched_off_by_the_entry_is_off_through_its_kind(catalog, no_host):
    context = _restore_context(catalog, _restore_job(enabled=False))
    with catalog.connect() as conn:
        kind, steps = FS.live_kinds(conn)["restore.sqlserver"], FS.live_steps(conn)

    plans = {item["step"]: item["plan"] for item in S.plan_kind(context, kind["steps"], steps)}

    for code in ("restore_metadata_before", "restore_metadata_after"):
        assert (plans[code]["state"], plans[code]["off_field"], plans[code]["off_value"]) == (
            "off", "server_metadata.enabled", "false")


# --------------------------------------------------------------------------- a restore's apply steps
def test_one_apply_step_names_every_type_of_its_chain_in_order(catalog, no_host):
    chain = S.chain_of_planner([
        {"op": "restore-full", "source_database": "PRIDB", "request": {"backup_paths": [
            "/stage/PRIDB_L0_1.bkp", "/stage/PRIDB_L1_2.bkp", "/stage/PRIDB_ARCH_3.bkp"]}},
        {"op": "verify-restore", "request": {}},
    ], engine="oracle")
    job = _restore_job(engine="oracle", encrypted=False)

    answer = S.plan_restore_chain(_restore_context(catalog, job, chain=chain))

    assert answer["facts"]["file_types"] == "RMAN_L0 + RMAN_L1 + ARCHIVELOG"
    assert answer["facts"]["files"] == ["PRIDB_L0_1.bkp", "PRIDB_L1_2.bkp", "PRIDB_ARCH_3.bkp"]
    assert answer["facts"]["databases"] == ["PRIDB"]


def test_a_chain_without_its_l1_is_named_by_the_types_it_applies(catalog, no_host):
    chain = [{"op": "restore-full", "database": "PRIDB", "files": [
        {"name": "PRIDB_L0_1.bkp", "file_type": "RMAN_L0"}, {"name": "PRIDB_ARCH_3.bkp", "file_type": "ARCHIVELOG"}]}]

    answer = S.plan_restore_chain(_restore_context(catalog, _restore_job(engine="oracle"), chain=chain))

    assert answer["facts"]["file_types"] == "RMAN_L0 + ARCHIVELOG"


def test_a_chain_with_no_base_is_refused_by_name(catalog, no_host):
    answer = S.plan_restore_full(_restore_context(catalog, chain=[]))

    assert answer["state"] == "refused" and "no base" in answer["reason"]


def test_an_incremental_the_chain_lacks_is_a_step_that_applies_nothing(catalog, no_host):
    answer = S.plan_restore_diff(_restore_context(catalog, chain=CHAIN[:1]))

    # No files; named by the type its operation applies on the engine (2.2.0.4), as a run that held one would be.
    assert answer["state"] == "planned" and answer["reason"] == "the chain holds no DIFF - nothing to apply"
    assert (answer["facts"]["files"], answer["facts"]["file_types"]) == ([], "DIFF")


def test_a_chain_not_yet_planned_refuses_the_steps_that_apply_files(catalog, no_host):
    answer = S.plan_restore_log(_restore_context(catalog, chain=None))

    assert answer["state"] == "refused" and "chain is not planned" in answer["reason"]


def test_the_encryption_key_step_says_the_certificate_or_none(catalog, no_host):
    with_key = S.plan_restore_encryption_key(_restore_context(catalog))
    without = S.plan_restore_encryption_key(_restore_context(catalog, _restore_job(encrypted=False)))

    assert with_key["facts"]["certificate"]
    assert without["state"] == "planned" and without["facts"]["certificate"] is None


# --------------------------------------------------------------------------- a backup's recover steps
def test_a_recover_step_plans_the_open_steps_of_earlier_runs_of_its_level_on_its_server(catalog, no_host):
    server = _backup_job().server_id
    _failed_run(catalog, server_id=server, level="full")
    _failed_run(catalog, server_id=server, level="diff", number=5, step="copy_done")
    _failed_run(catalog, server_id="ANOTHER", level="full")
    _failed_run(catalog, server_id=server, level="full", number=3, step="backup_started", recoverable="no")
    context = _backup_context(catalog, level="log")

    found = {name: S.STEP_FUNCTIONS[name].plan(context)["facts"]["open_steps"]
             for name in ("backup_recover_full", "backup_recover_diff", "backup_recover_log")}

    assert found == {"backup_recover_full": 1, "backup_recover_diff": 1, "backup_recover_log": 0}


def test_a_recover_step_without_a_catalog_refuses_by_name(no_host):
    answer = S.plan_backup_recover_full(_backup_context(None))

    assert answer["state"] == "refused" and "catalog" in answer["reason"]


# --------------------------------------------------------------------------- names, runs, functions
def test_a_steps_name_is_filled_from_its_plan(catalog, no_host):
    facts = S.plan_copy_started(_backup_context(catalog))["facts"]

    assert S.step_name("Copy to {repository} started", facts, where="step 4") == "Copy to REPO-01 started"


def test_a_name_whose_field_the_plan_does_not_answer_is_refused_by_name(catalog, no_host):
    facts = S.plan_backup_process_done(_backup_context(catalog))["facts"]

    with pytest.raises(S.StepPlanError, match="needs repository"):
        S.step_name("Copy to {repository} started", facts, where="step 4")


def test_every_seed_name_is_filled_by_its_own_steps_plan(catalog, no_host):
    for step in SEED["steps"]:
        function = step["step_function"]
        facts = S.STEP_FUNCTIONS[function].plan(_context_for(function, catalog))["facts"]
        assert S.step_name(step["name"], facts, where=step["code"]), step["code"]


def test_a_step_with_no_run_in_this_version_is_refused_by_name(monkeypatch):
    # Every function of this version has its run since S5 (the recover steps read and say): one is stood in without.
    monkeypatch.setitem(S.STEP_FUNCTIONS, "backup_recover_full",
                        S.StepFunction("backup_recover_full", S.plan_backup_recover_full, None))
    with pytest.raises(S.StepPlanError, match="backup_recover_full has no run"):
        S.runnable("backup_recover_full", where="backup X, step 2")
    assert S.runnable("restore_copy", where="restore X, step 2") is F.run_copy


def test_a_list_naming_a_function_the_code_does_not_hold_is_refused_at_step_0(catalog, no_host):
    with catalog.connect() as conn:
        kind, steps = FS.live_kinds(conn)["backup.sqlserver.full"], FS.live_steps(conn)
    steps = {**steps, "plan": {**steps["plan"], "step_function": "plan_by_hand"}}

    with pytest.raises(S.StepPlanError, match="plan_by_hand is not one the code holds"):
        S.plan_kind(_backup_context(catalog), kind["steps"], steps)
