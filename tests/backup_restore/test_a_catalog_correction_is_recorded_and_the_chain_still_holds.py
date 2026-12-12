"""A catalogued file's type is corrected through dbabrain, with who and why (2.1, G-25).

The two first Oracle 8i dumps were catalogued FULL before EXP_DUMP existed. They were retyped by a scratch
script that wrote the live store, with the passphrase on its command line - the operator's rules say
*everything through dbabrain*. And ``file_type`` is in the row hash, so the retype broke the entry's chain:
``catalog-verify-chain`` would name an honest correction as tampering, forever.

``catalog-correct`` writes the new type to the file and to every row that copies it, and records the
correction - old and new value, who, why, how. The chain verifier hashes a corrected row as it was written,
so the chain holds and the correction stays visible. A row already changed outside dbabrain gets only the
record - and only when its own hash proves the value it was written with.
"""

from __future__ import annotations

import io
import json
import sqlite3
from contextlib import redirect_stdout

import pytest

import tests.backup_restore.test_every_backup_run_records_its_files_and_their_checksums as receipts
from dbabrain.backup_restore import backup as backup_module
from dbabrain.db.backup_catalog import CATALOG_SCHEMA_VERSION, BackupCatalogError, BackupCatalogStore


@pytest.fixture
def catalog(tmp_path):
    store = BackupCatalogStore(tmp_path / "catalog.sqlite")
    store.initialize()
    job = receipts._job()
    for i in range(3):
        backup_module.record_in_catalog(store, job, receipts._result(job, [
            receipts._line("APPDB", "FULL", f"/b/f{i}.dmp", size=1000 + i)]),
            job_run_id=i + 1, started_at=f"2026-10-2{i}T01:00:00Z", finished_at=f"2026-10-2{i}T01:10:00Z")
    return store


def _file_id(catalog, name):
    return catalog.stored_files(server_id="ACME-192-0-2-250", file_names=[name])[name]["file_id"]


def _type(tmp_path, name):
    with sqlite3.connect(tmp_path / "catalog.sqlite") as conn:
        return conn.execute("SELECT file_type FROM backup_files WHERE file_name = ?", (name,)).fetchone()[0]


def _ask(catalog, name, **extra):
    return catalog.correct_file(file_id=_file_id(catalog, name), column="file_type", value="EXP_DUMP",
                                was="FULL", reason="an export catalogued before EXP_DUMP existed",
                                corrected_by="operator", **extra)


def test_the_catalog_version_carries_the_corrections_table():
    assert CATALOG_SCHEMA_VERSION >= 15, "version 15 brought the corrections table; a later one keeps it"


def test_without_apply_nothing_is_written(catalog, tmp_path):
    answer = _ask(catalog, "f1.dmp")
    assert answer["how"] == "applied" and answer["applied"] is False and answer["rows"]["backup_files"] == 1
    assert _type(tmp_path, "f1.dmp") == "FULL" and catalog.corrections() == []


def test_an_applied_correction_changes_the_type_records_it_and_the_chain_holds(catalog, tmp_path):
    answer = _ask(catalog, "f1.dmp", apply=True, app_version="2.88.69")
    assert _type(tmp_path, "f1.dmp") == "EXP_DUMP"
    [record] = catalog.corrections()
    assert (record["old_value"], record["new_value"], record["how"], record["corrected_by"]) == (
        "FULL", "EXP_DUMP", "applied", "operator")
    assert record["reason"] and record["tables_changed"].startswith("backup_files=1")
    assert answer["correction_id"] == record["correction_id"]
    entry = catalog.verify_row_chain()["entries"][0]
    assert entry["broken_at"] is None and entry["chained"] == 3 and entry["corrected"] == 1


def test_a_type_changed_by_hand_breaks_the_chain_until_it_is_recorded(catalog, tmp_path):
    with sqlite3.connect(tmp_path / "catalog.sqlite") as conn:
        conn.execute("UPDATE backup_files SET file_type = 'EXP_DUMP' WHERE file_name = 'f1.dmp'")
    assert catalog.verify_row_chain()["entries"][0]["broken_at"]["file_name"] == "f1.dmp"
    answer = _ask(catalog, "f1.dmp", apply=True)
    assert answer["how"] == "recorded" and answer["rows"] == {}
    assert catalog.verify_row_chain()["broken"] == 0


def test_a_record_naming_a_value_the_row_was_never_written_with_is_refused(catalog, tmp_path):
    with sqlite3.connect(tmp_path / "catalog.sqlite") as conn:
        conn.execute("UPDATE backup_files SET file_type = 'EXP_DUMP' WHERE file_name = 'f1.dmp'")
    with pytest.raises(BackupCatalogError, match="was not written as DIFF"):
        catalog.correct_file(file_id=_file_id(catalog, "f1.dmp"), column="file_type", value="EXP_DUMP",
                             was="DIFF", reason="r", corrected_by="o", apply=True)
    assert catalog.corrections() == []


def test_a_row_changed_elsewhere_is_not_corrected_over(catalog, tmp_path):
    with sqlite3.connect(tmp_path / "catalog.sqlite") as conn:
        conn.execute("UPDATE backup_files SET file_path = '/elsewhere/f1.dmp' WHERE file_name = 'f1.dmp'")
    with pytest.raises(BackupCatalogError, match="does not hold as it stands"):
        _ask(catalog, "f1.dmp", apply=True)


@pytest.mark.parametrize("change, match", [
    ({"column": "file_path"}, "column must be one of file_type"),
    ({"value": "NOT_A_TYPE"}, "value must be one of"),
    ({"was": "EXP_DUMP"}, "the same"),
    ({"reason": " "}, "who made it and why"),
    ({"corrected_by": ""}, "who made it and why"),
])
def test_a_correction_without_its_facts_is_refused(catalog, change, match):
    asked = {"file_id": _file_id(catalog, "f1.dmp"), "column": "file_type", "value": "EXP_DUMP", "was": "FULL",
             "reason": "r", "corrected_by": "o", **change}
    with pytest.raises(BackupCatalogError, match=match):
        catalog.correct_file(**asked)


def test_a_row_holding_neither_value_is_refused(catalog):
    with pytest.raises(BackupCatalogError, match="neither was"):
        catalog.correct_file(file_id=_file_id(catalog, "f1.dmp"), column="file_type", value="EXP_DUMP",
                             was="DIFF", reason="r", corrected_by="o")


def test_the_same_correction_is_not_recorded_twice(catalog):
    _ask(catalog, "f1.dmp", apply=True)
    with pytest.raises(BackupCatalogError, match="already recorded"):
        _ask(catalog, "f1.dmp", apply=True)


def test_a_second_correction_keeps_the_first_value_for_the_chain(catalog):
    _ask(catalog, "f1.dmp", apply=True)
    catalog.correct_file(file_id=_file_id(catalog, "f1.dmp"), column="file_type", value="EXPDP_DUMP",
                         was="EXP_DUMP", reason="it was a Data Pump dump", corrected_by="o", apply=True)
    assert [c["new_value"] for c in catalog.corrections()] == ["EXP_DUMP", "EXPDP_DUMP"]
    assert catalog.verify_row_chain()["broken"] == 0


def test_the_command_takes_a_json_request_and_refuses_unknown_fields(catalog, tmp_path, monkeypatch):
    from dbabrain.backup_restore import cli

    class _Config:
        pass

    monkeypatch.setattr(BackupCatalogStore, "from_config", classmethod(lambda cls, _c: catalog))
    args = type("A", (), {"command": "catalog-correct"})()
    for request, ok in ((dict(file_id=_file_id(catalog, "f2.dmp"), was="FULL", value="EXP_DUMP", reason="r",
                              by="o", apply=True), True),
                        (dict(file_id=1, was="FULL", value="EXP_DUMP", reason="r", by="o", force=True), False),
                        (dict(file_id="1", was="FULL", value="EXP_DUMP", reason="r", by="o"), False)):
        args.request = json.dumps(request)
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli._catalog_correct_command(args, _Config())
        answer = json.loads(out.getvalue())
        assert (code == 0) is ok and answer["success"] is ok, answer
    assert _type(tmp_path, "f2.dmp") == "EXP_DUMP"


def test_the_command_without_a_request_prints_its_help(capsys):
    from dbabrain.backup_restore import cli

    args = type("A", (), {"command": "catalog-correct", "request": None})()
    assert cli._catalog_correct_command(args, None) == 2
    assert "how=recorded" in capsys.readouterr().out
