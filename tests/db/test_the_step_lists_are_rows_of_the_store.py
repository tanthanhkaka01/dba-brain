"""The step lists of every backup and restore are rows of the store, loaded from the seed and edited by command.

UC-335 (2.5.0, item 2.2.0.5). Restore run 21724's step 1 promised *5 RMAN_L0, 6 RMAN_L1, 7 ARCHIVELOG* for one
RMAN DUPLICATE that applies all three in step 5: the steps were written in the code, five places each saying them
their own way. The operator, 2026-12-17: *each backup and each restore has its list of steps, kept in the DB*; step
codes unique, one step attached to many kinds; *a new version's list is followed*. So a new store holds every kind
of the packaged seed, a list is changed only by ``db.cli flow-steps`` - a soft-deleted revision, never a hand
``UPDATE`` - every list it would break is refused by name, and a seed of a newer revision is written over the
store's lists while an older store's runs are never given steps they did not have.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from dbabrain.db import backend, backup_catalog
from dbabrain.db import cli as db_cli
from dbabrain.db import flow_steps as FS
from dbabrain.db.backup_catalog import BackupCatalogStore

SEED = json.loads(FS.SEED_PATH.read_text(encoding="utf-8"))


@pytest.fixture()
def catalog(tmp_path):
    backend.reset_schema_ready()
    store = BackupCatalogStore(tmp_path / "catalog.sqlite")
    store.initialize()
    yield store
    backend.reset_schema_ready()


def _run(catalog, request):
    return FS.run_command(request, catalog.connect, command="flow-steps")


def _step(of, **changes):
    step = next(s for s in SEED["steps"] if s["code"] == of)
    return {**step, **changes}


def _kind(code, **changes):
    kind = next(k for k in SEED["kinds"] if k["code"] == code)
    return {**json.loads(json.dumps(kind)), **changes}


def _live(catalog):
    with catalog.connect() as conn:
        return FS.live_kinds(conn), FS.live_steps(conn)


def _set(catalog, **fields):
    return _run(catalog, {"operation": "set", "reason": "a test", "by": "the operator", "apply": True, **fields})


# --------------------------------------------------------------------------- TC01, TC08, TC10
def test_a_new_store_has_every_kind_from_the_seed(catalog):
    kinds, steps = _live(catalog)

    assert set(kinds) == {k["code"] for k in SEED["kinds"]}
    assert set(steps) == {s["code"] for s in SEED["steps"]}
    for kind in SEED["kinds"]:
        assert kinds[kind["code"]]["steps"] == kind["steps"]
        assert sorted(map(tuple, (m.values() for m in kinds[kind["code"]]["match"]))) == \
            sorted(map(tuple, (m.values() for m in kind["match"])))
    # Run 21724's kind: one apply step over its three file types, never three.
    assert [s["step"] for s in kinds["restore.oracle.rman_duplicate"]["steps"]].count("restore_chain") == 1
    assert catalog.seed_load["loaded"] is True and catalog.seed_load["replaced"] == []


def test_both_backends_hold_the_keys(catalog):
    with sqlite3.connect(catalog.sqlite_path) as conn:
        parents = {table: {row[2] for row in conn.execute(f"PRAGMA foreign_key_list({table})")}
                   for table in ("flow_kind_match", "flow_kind_steps", "run_steps")}
        indexes = {row[0]: row[1] for row in conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'index'")}
    assert parents == {"flow_kind_match": {"flow_kinds"}, "flow_kind_steps": {"flow_kinds", "flow_steps"},
                       "run_steps": {"flow_kind_steps", "backup_runs", "restore_runs"}}
    for name in ("uq_flow_steps_code", "uq_flow_kinds_code", "uq_flow_kind_steps_number", "uq_flow_kind_steps_step"):
        assert "WHERE deleted_at IS NULL" in indexes[name], name
    # PostgreSQL takes the same DDL, translated statement by statement: the keys and the partial indexes stay.
    translated = [backend.translate_statement(sql) for sql in backend.split_statements(backup_catalog.SCHEMA_SQL)]
    run_steps = next(sql for sql in translated if sql and "CREATE TABLE IF NOT EXISTS run_steps" in sql)
    assert "REFERENCES flow_kind_steps (flow_kind_step_id)" in run_steps and "AUTOINCREMENT" not in run_steps
    assert any(sql and "uq_flow_steps_code" in sql and "WHERE deleted_at IS NULL" in sql for sql in translated)


def test_one_step_is_attached_to_many_kinds(catalog):
    backups = [k["code"] for k in SEED["kinds"] if k["app"] == "backup"]
    with sqlite3.connect(catalog.sqlite_path) as conn:
        rows = conn.execute("SELECT COUNT(*) FROM flow_steps WHERE code = 'copy_started' AND deleted_at IS NULL")
        assert rows.fetchone()[0] == 1
        held = conn.execute(
            "SELECT k.code, ks.number FROM flow_kind_steps ks JOIN flow_kinds k ON k.flow_kind_id = ks.flow_kind_id "
            "JOIN flow_steps s ON s.flow_step_id = ks.flow_step_id WHERE s.code = 'copy_started' "
            "AND ks.deleted_at IS NULL").fetchall()
    assert sorted(code for code, _ in held) == sorted(backups)
    assert {number for _, number in held} == {4, 6, 7}, "each kind at its own number"

    answer = _set(catalog, new=False, flow_step=_step("copy_started", name="Copy to {repository} begun"))

    assert answer["success"] is True, answer
    kinds, steps = _live(catalog)
    assert steps["copy_started"]["name"] == "Copy to {repository} begun"
    assert all(any(s["step"] == "copy_started" for s in kinds[code]["steps"]) for code in backups)


# --------------------------------------------------------------------------- TC02
def test_a_store_at_22_is_migrated_without_inventing_steps(tmp_path):
    backend.reset_schema_ready()
    path = tmp_path / "catalog.sqlite"
    BackupCatalogStore(path).initialize()
    with sqlite3.connect(path) as conn:
        for table in ("run_steps", "flow_kind_steps", "flow_kind_match", "flow_kinds", "flow_steps",
                      "flow_seed_loads"):
            conn.execute(f"DROP TABLE {table}")
        conn.execute("UPDATE schema_meta SET schema_version = 22 WHERE schema_name = 'BackupCatalogStore'")
        conn.execute("DELETE FROM schema_meta WHERE schema_name = ?", (FS.SEED_OWNER,))
        conn.execute("INSERT INTO backup_runs (backup_id, server_id, engine, started_at, status) "
                     "VALUES ('SRV_FULL', 'SRV', 'sqlserver', '2026-12-16T01:00:00Z', 'DONE')")
    backend.reset_schema_ready()

    migrated = BackupCatalogStore(path)
    migrated.initialize()

    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM flow_kinds WHERE deleted_at IS NULL").fetchone()[0] == len(
            SEED["kinds"])
        assert conn.execute("SELECT COUNT(*) FROM run_steps").fetchone()[0] == 0, "an old run has no steps invented"
        assert conn.execute("SELECT COUNT(*) FROM backup_runs").fetchone()[0] == 1
        version = conn.execute("SELECT schema_version FROM schema_meta WHERE schema_name = 'BackupCatalogStore'")
        assert version.fetchone()[0] == backup_catalog.CATALOG_SCHEMA_VERSION
    backend.reset_schema_ready()


# --------------------------------------------------------------------------- TC03
def test_a_step_renamed_by_command_is_said_by_its_new_name(catalog):
    dry = _run(catalog, {"operation": "set", "new": False, "reason": "clearer", "by": "the operator",
                         "flow_step": _step("restore_check", name="Consistency check")})
    assert dry["success"] is True and dry["data"]["applied"] is False
    assert _live(catalog)[1]["restore_check"]["name"] == "Check", "a dry run writes nothing"

    answer = _set(catalog, new=False, flow_step=_step("restore_check", name="Consistency check"))

    assert answer["success"] is True and answer["data"]["applied"] is True, answer
    kinds, steps = _live(catalog)
    assert steps["restore_check"]["name"] == "Consistency check"
    assert steps["restore_check"]["_written_by"] == "command:the operator"
    with sqlite3.connect(catalog.sqlite_path) as conn:
        old = conn.execute("SELECT name, deleted_at FROM flow_steps WHERE code = 'restore_check' "
                           "AND deleted_at IS NOT NULL").fetchall()
    assert [name for name, _ in old] == ["Check"], "the revision before is kept, soft-deleted"
    assert {"number": 8, "step": "restore_check"} in kinds["restore.sqlserver"]["steps"]


# --------------------------------------------------------------------------- TC04, TC05, TC09, TC11, TC12
def test_a_number_twice_in_a_kind_is_refused(catalog):
    kind = _kind("restore.copy_only")
    kind["steps"][3]["number"] = 2

    answer = _set(catalog, new=False, flow_kind=kind)

    assert answer["success"] is False and "the number 2 is used twice" in answer["error"]
    assert "Nothing was written" in answer["error"]
    assert _live(catalog)[0]["restore.copy_only"]["steps"] == _kind("restore.copy_only")["steps"]


def test_an_unregistered_function_is_refused(catalog):
    answer = _set(catalog, new=True, flow_step=_step("restore_check", code="restore_vacuum",
                                                     step_function="restore_vacuum"))

    assert answer["success"] is False and "step_function" in answer["error"]
    assert "restore_vacuum" not in _live(catalog)[1]


def test_a_step_code_is_unique(catalog):
    answer = _set(catalog, new=True, flow_step=_step("restore_check", name="Another check"))

    assert answer["success"] is False
    assert "the step code restore_check is held by a live step" in answer["error"]
    assert _live(catalog)[1]["restore_check"]["name"] == "Check"


def test_a_step_twice_in_a_kind_is_refused(catalog):
    kind = _kind("restore.copy_only")
    kind["steps"].append({"number": 4, "step": "restore_copy"})

    answer = _set(catalog, new=False, flow_kind=kind)

    assert answer["success"] is False
    assert "kind restore.copy_only: the step restore_copy is attached twice" in answer["error"]


def test_a_step_still_attached_is_not_retired(catalog):
    answer = _run(catalog, {"operation": "retire", "step": "restore_copy", "reason": "a test", "by": "me",
                            "apply": True})

    assert answer["success"] is False
    assert "restore.copy_only" in answer["error"] and "restore.sqlserver" in answer["error"]
    assert "restore_copy" in _live(catalog)[1]


def test_a_step_no_kind_holds_is_retired_and_kept_soft_deleted(catalog):
    _set(catalog, new=True, flow_step=_step("restore_check", code="restore_spare"))

    answer = _run(catalog, {"operation": "retire", "step": "restore_spare", "reason": "a test", "by": "me",
                            "apply": True})

    assert answer["success"] is True and answer["data"]["changes"] == ["step restore_spare retired"]
    assert "restore_spare" not in _live(catalog)[1]
    with sqlite3.connect(catalog.sqlite_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM flow_steps WHERE code = 'restore_spare'").fetchone()[0] == 1


def test_set_and_retire_say_who_and_why_or_write_nothing(catalog):
    answer = _run(catalog, {"operation": "retire", "step": "restore_copy", "apply": True})

    assert answer["success"] is False and "reason and by" in answer["error"]


# --------------------------------------------------------------------------- TC06
def test_a_seed_that_breaks_its_model_is_refused(tmp_path, monkeypatch):
    backend.reset_schema_ready()
    broken = json.loads(json.dumps(SEED))
    broken["steps"][0]["recoverable"] = "maybe"
    seed = tmp_path / "seed.json"
    seed.write_text(json.dumps(broken), encoding="utf-8")
    monkeypatch.setattr(FS, "SEED_PATH", seed)
    monkeypatch.setattr(FS.read_seed, "__defaults__", (seed,))
    path = tmp_path / "catalog.sqlite"

    with pytest.raises(FS.FlowStepsError, match=r"flow_steps_seed - steps\.0\.recoverable"):
        BackupCatalogStore(path).initialize()

    assert not path.exists() or not sqlite3.connect(path).execute(
        "SELECT name FROM sqlite_master WHERE name = 'flow_steps'").fetchall(), "the store is left unchanged"
    backend.reset_schema_ready()


def test_a_seed_whose_kind_numbers_a_step_twice_is_refused_by_name(tmp_path):
    broken = json.loads(json.dumps(SEED))
    broken["kinds"][0]["steps"][2]["number"] = 1
    seed = tmp_path / "seed.json"
    seed.write_text(json.dumps(broken), encoding="utf-8")

    with pytest.raises(FS.FlowStepsError, match="kind backup.sqlserver.full: the number 1 is used twice"):
        FS.read_seed(seed)


# --------------------------------------------------------------------------- TC07
def test_a_new_versions_list_is_followed_and_the_replaced_edit_said(catalog, tmp_path, monkeypatch):
    edited = _kind("restore.copy_only", description="The operator's own words.")
    assert _set(catalog, new=False, flow_kind=edited)["success"] is True

    newer = json.loads(json.dumps(SEED))
    newer["revision"] = SEED["revision"] + 1
    kind = next(k for k in newer["kinds"] if k["code"] == "restore.copy_only")
    kind["description"] = "Copy only, as the new version says it."
    seed = tmp_path / "seed.json"
    seed.write_text(json.dumps(newer), encoding="utf-8")
    monkeypatch.setattr(FS.read_seed, "__defaults__", (seed,))
    backend.reset_schema_ready()

    again = BackupCatalogStore(catalog.sqlite_path)
    again.initialize()

    assert again.seed_load["loaded"] is True
    assert again.seed_load["changes"] == ["kind restore.copy_only revised"]
    assert again.seed_load["replaced"] == ["kind restore.copy_only as command:the operator wrote it"]
    assert _live(again)[0]["restore.copy_only"]["description"] == "Copy only, as the new version says it."
    with sqlite3.connect(catalog.sqlite_path) as conn:
        kept = conn.execute("SELECT description FROM flow_kinds WHERE code = 'restore.copy_only' "
                            "AND deleted_at IS NOT NULL ORDER BY flow_kind_id").fetchall()
        loads = conn.execute("SELECT revision, replaced_json FROM flow_seed_loads ORDER BY revision").fetchall()
    assert ("The operator's own words.",) in kept, "the operator's row is the revision before, soft-deleted"
    assert [revision for revision, _ in loads] == [SEED["revision"], SEED["revision"] + 1]
    assert json.loads(loads[-1][1]) == again.seed_load["replaced"]


def test_a_revision_the_store_holds_leaves_the_operators_edit_alone(catalog):
    edited = _kind("restore.copy_only", description="The operator's own words.")
    assert _set(catalog, new=False, flow_kind=edited)["success"] is True
    backend.reset_schema_ready()

    again = BackupCatalogStore(catalog.sqlite_path)
    again.initialize(force=True)

    assert again.seed_load == {"revision": SEED["revision"], "loaded": False, "changes": [], "replaced": []}
    assert _live(again)[0]["restore.copy_only"]["description"] == "The operator's own words."


# --------------------------------------------------------------------------- the command's door
def test_the_command_lists_through_db_cli(catalog, monkeypatch, capsys):
    monkeypatch.setattr(backup_catalog.BackupCatalogStore, "from_config", classmethod(lambda cls, config: catalog))
    monkeypatch.setattr(db_cli, "load_config", lambda path: None)

    code = db_cli.main(["flow-steps", '{"operation": "show", "kind": "restore.oracle.rman_duplicate"}'])

    answer = json.loads(capsys.readouterr().out)
    assert code == 0 and answer["success"] is True
    assert [s["step"] for s in answer["data"]["kinds"][0]["steps"]][4] == "restore_chain"


def test_a_request_the_reference_does_not_declare_is_refused(catalog):
    answer = _run(catalog, {"operation": "list", "steps_off": ["copy_started"]})

    assert answer["success"] is False and "steps_off" in answer["error"]


def test_the_seed_ships_beside_the_code():
    assert Path(FS.SEED_PATH).parent.name == "catalogue", "the wheel carries catalogue/*.json and nothing else"
