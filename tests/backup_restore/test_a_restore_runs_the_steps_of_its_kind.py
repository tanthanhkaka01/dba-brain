"""A restore runs the list of steps its kind keeps in the store (2.5.0, item 2.2.0.5, S3; UC-280 TC01-TC06).

The operator, 2026-12-17: *each backup and each restore has its list of steps, kept in the DB*. A restore used to say
the same eleven numbered steps for every engine, five of them "none" on an RMAN duplicate that does its incrementals
and its logs inside one command. Now step 0 finds the entry's kind, plans each of its steps and writes one row per
step; step 1 says what step 0 planned, and every message after it is numbered and named by its row. A step that
applies files is named by the file types it applies (2.2.0.4) - never by the kind's idea of them.
"""

from __future__ import annotations

import pytest

from conftest import restore_entry, run_rows
from dbabrain.backup_restore import restore_messages, restore_script, steps
from dbabrain.backup_restore import restore_by_id as R
from dbabrain.db import flow_steps as FS

pytestmark = pytest.mark.usefixtures("restore_targets_are_lab")

CHECK = {"op": "verify-restore", "request": {}}


def _rman(*, l1=8):
    paths = ([f"/stage/PRIDB_L0_{n}.bkp" for n in range(3)] + [f"/stage/PRIDB_L1_{n}.bkp" for n in range(l1)]
             + [f"/stage/PRIDB_ARCH_{n}.bkp" for n in range(12)])
    return [{"op": "restore-full", "source_database": "PRIDB",
             "request": {"mode": "duplicate", "oracle_sid": "FREE", "backup_paths": paths}}, CHECK]


def _sql_server(logs=4):
    return ([{"op": "restore-full", "source_database": "APPDB",
              "request": {"database_name": "APPDB", "backup_path": "/b/APPDB/FULL/APPDB_FULL_20261218_010000Z.bak"}},
             {"op": "restore-diff", "source_database": "APPDB",
              "request": {"database_name": "APPDB", "backup_path": "/b/APPDB/DIFF/APPDB_DIFF_20261218_050000Z.bak"}}]
            + [{"op": "restore-log", "source_database": "APPDB",
                "request": {"database_name": "APPDB", "backup_path": f"/b/APPDB/LOG/APPDB_LOG_20261218_06{n:02d}00Z.trn"}}
               for n in range(logs)] + [CHECK])


def _kind_list(catalog, code):
    with catalog.connect() as conn:
        return [item["step"] for item in FS.live_kinds(conn)[code]["steps"]]


# --------------------------------------------------------------------------- TC01, TC02
def test_an_rman_duplicate_is_one_step_over_its_three_types(restore_from_the_store):
    restore_from_the_store(restore_entry("oracle"), plan=_rman())

    rows = run_rows(restore_from_the_store.catalog)
    assert [row["step_code"] for row in rows] == _kind_list(restore_from_the_store.catalog,
                                                           "restore.oracle.rman_duplicate")
    apply = [row for row in rows if row["step_code"] == "restore_chain"]
    assert [row["name"] for row in apply] == ["Restore RMAN_L0 + RMAN_L1 + ARCHIVELOG"]
    assert all(row["state"] in ("done", "off") for row in rows)
    assert not any(code in ("restore_diff", "restore_log") for code in (row["step_code"] for row in rows))


def test_a_sql_server_chain_has_its_three_operations(restore_from_the_store, monkeypatch):
    said = []
    monkeypatch.setattr(restore_messages, "process_started",
                        lambda *a, **k: said.append(a[2]) or {"flow_title": "R · 1. started", "flow_lines": []})
    restore_from_the_store(restore_entry(), plan=_sql_server(logs=4))

    rows = {row["number"]: row["name"] for row in said[0]}
    assert (rows[5], rows[6], rows[7]) == ("Restore FULL", "Restore DIFF", "Restore LOG")
    logs = [title for phase, title in restore_from_the_store.said if phase == "RESTORE_LOG_DONE"]
    assert logs == [f"APP_TO_LAB · 7.{n} Restore LOG APPDB_LOG_20261218_06{n - 1:02d}00Z.trn done"
                    for n in range(1, 5)]
    assert restore_from_the_store.ops == ["restore-full", "restore-diff"] + ["restore-log"] * 4 + ["verify-restore"]


# --------------------------------------------------------------------------- TC03
@pytest.mark.parametrize("db_type, fields, request_, plan, kind", [
    ("sqlserver", {}, {}, _sql_server(logs=1), "restore.sqlserver"),
    ("postgresql", {}, {}, [{"op": "restore-full", "request": {
        "db_type": "postgresql", "wal_dir": "/stage/wal", "backup_paths": ["/stage/base/20261218T0100Z_FULL"]}},
        CHECK], "restore.postgresql"),
    ("oracle", {}, {}, _rman(), "restore.oracle.rman_duplicate"),
    ("oracle", {"oracle_restore_method": "imp"}, {}, [
        {"op": "restore-full", "request": {"mode": "import", "pdb": "LABPDB", "schemas": ["APP"],
                                           "backup_path": "/stage/APP_EXP_20261218_010000Z.dmp"}}],
     "restore.oracle.imp"),
    ("sqlserver", {}, {"copy_only": True}, [], "restore.copy_only"),
])
def test_each_restore_kind_runs_its_own_list(restore_from_the_store, db_type, fields, request_, plan, kind):
    restore_from_the_store(restore_entry(db_type, **fields), plan=plan, request=request_)

    rows = run_rows(restore_from_the_store.catalog)
    assert [row["step_code"] for row in rows] == _kind_list(restore_from_the_store.catalog, kind)
    assert {row["kind_code"] for row in rows} == {kind}
    assert all(row["state"] in ("done", "off") for row in rows), [(r["number"], r["state"]) for r in rows]


# --------------------------------------------------------------------------- TC04
def test_a_dry_run_is_step_0_alone(restore_from_the_store, monkeypatch):
    monkeypatch.setattr(restore_script, "plan_transfer", lambda *a, **k: {
        "files": [{"path": "APPDB/FULL/APPDB_FULL_20261218_010000Z.bak"},
              {"path": "APPDB/LOG/APPDB_LOG_20261218_060000Z.trn"}],
        "would_refuse": []})
    monkeypatch.setattr(R, "_where_it_lands", lambda *a, **k: [])
    # Step 0 names the copy's files in the order the one choice applies them (2.7.0.11): that choice, stated.
    from conftest import chain_read_by_position

    chain_read_by_position(monkeypatch, ["APPDB/FULL/APPDB_FULL_20261218_010000Z.bak",
                                         "APPDB/LOG/APPDB_LOG_20261218_060000Z.trn"])

    answer = restore_from_the_store(restore_entry(), plan=_sql_server(), request={"dry_run": True})

    assert answer["dry_run"] is True and answer["would_refuse"] == []
    assert answer["steps"][:3] == ["1 Restore process started", "2 Copy to LAB-01",
                                   "3 Instance metadata before the restore (off: server_metadata.enabled is false)"]
    assert "5 Restore FULL" in answer["steps"] and "7 Restore LOG" in answer["steps"]
    assert "6 Restore DIFF (none: the chain holds no DIFF - nothing to apply)" in answer["steps"]
    with restore_from_the_store.catalog.connect() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM restore_runs").fetchone()["n"] == 0
        assert conn.execute("SELECT COUNT(*) AS n FROM run_steps").fetchone()["n"] == 0
    assert restore_from_the_store.copies == [] and restore_from_the_store.ops == []
    assert restore_from_the_store.said == []


# --------------------------------------------------------------------------- TC05
def test_a_step_is_named_by_the_types_it_applies_not_by_its_kind(restore_from_the_store):
    restore_from_the_store(restore_entry("oracle"), plan=_rman(l1=0))

    names = [row["name"] for row in run_rows(restore_from_the_store.catalog) if row["step_code"] == "restore_chain"]
    assert names == ["Restore RMAN_L0 + ARCHIVELOG"]
    assert any(title.startswith("APP_TO_LAB · 4.1 Restore RMAN_L0 + ARCHIVELOG ")
               for _phase, title in restore_from_the_store.said)


# --------------------------------------------------------------------------- TC06
def test_step_1_never_lists_a_step_no_plan_answered(restore_from_the_store, monkeypatch):
    listed = []
    monkeypatch.setattr(restore_messages, "process_started",
                        lambda *a, **k: listed.append([r["number"] for r in a[2]])
                        or {"flow_title": "R · 1. started", "flow_lines": []})
    restore_from_the_store(restore_entry(), plan=_sql_server(logs=1))
    assert listed == [[row["number"] for row in run_rows(restore_from_the_store.catalog)]]

    # A plan form that answers no plan refuses the run at step 0: step 1 is never said, nothing runs.
    held = steps.STEP_FUNCTIONS["restore_check"]
    monkeypatch.setitem(steps.STEP_FUNCTIONS, "restore_check", steps.StepFunction(
        "restore_check", lambda context: steps._refused("restore_check", "the check cannot be planned", {}), held.run))
    restore_from_the_store.ops.clear()
    restore_from_the_store.said.clear()
    entry = restore_entry(restore_id="APP_TO_LAB_2")
    with pytest.raises(Exception, match="the check cannot be planned"):
        restore_from_the_store(entry, plan=_sql_server(logs=1))

    assert listed[1:] == [] and restore_from_the_store.ops == []
    assert [phase for phase, _title in restore_from_the_store.said] == ["ERROR"]
    assert [(row["number"], row["state"]) for row in run_rows(restore_from_the_store.catalog, "APP_TO_LAB_2")] == [
        (0, "failed")]
