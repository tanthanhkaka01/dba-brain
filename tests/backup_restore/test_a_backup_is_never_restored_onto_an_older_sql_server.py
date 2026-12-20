"""A SQL Server backup goes onto the same major version or a newer one - refused before the copy otherwise.

SQL Server refuses a backup from a newer version at the first RESTORE (Msg 3169), and for an entry restoring
from the repository that is after the whole chain was streamed, decrypted and proven on the target: the restore
of a production server's five databases on 2026-11-28 spent 50 minutes copying 65.7 GiB before its first RESTORE.
The inventory states each instance's ``major_version``; read before anything moves, an older target is refused
by name (1.4.0, 1.446). An unstated version is not a refusal - the engine still refuses what it cannot read.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from conftest import whole

from dbabrain.backup_restore import restore_by_id as R


def _data(tmp_path, source_major, target_major):
    records = [
        {"server_id": "ACME-SQL-PROD-01", "db_type": "sqlserver", "port": 1433, "major_version": source_major},
        {"server_id": "ACME-LAB-MSSQL", "db_type": "sqlserver", "port": 1433, "major_version": target_major},
    ]
    (tmp_path / "db_instances.json").write_text(
        json.dumps({"db_instances": [whole("db_instance", item) for item in records]}), encoding="utf-8")
    return tmp_path


def _job(engine="sqlserver"):
    return SimpleNamespace(restore_id="ACME_SQL_PROD_TO_LAB", db_type=engine, server_id="ACME-SQL-PROD-01",
                           target_server_id="ACME-LAB-MSSQL")


def test_a_target_older_than_the_source_is_refused_before_anything_is_copied(tmp_path):
    with pytest.raises(R.RestoreByIdError) as refused:
        R._refuse_an_older_target(_job(), data_dir=_data(tmp_path, 17, 16))
    said = str(refused.value)
    assert "major version 16" in said and "major version 17" in said
    assert "Nothing was copied or restored" in said and "major_version in db_instances.json" in said


@pytest.mark.parametrize("source, target", [(16, 16), (16, 17), (None, 16), (16, None), ("", 16)])
def test_the_same_or_a_newer_version_or_one_not_stated_goes_on(tmp_path, source, target):
    R._refuse_an_older_target(_job(), data_dir=_data(tmp_path, source, target))


def test_another_engine_is_not_held_to_it(tmp_path):
    R._refuse_an_older_target(_job("postgresql"), data_dir=_data(tmp_path, 18, 16))


def test_it_is_asked_before_the_copy(monkeypatch):
    asked: list[str] = []
    monkeypatch.setattr(R, "_refuse_an_older_target", lambda job, data_dir: asked.append("version"))
    monkeypatch.setattr(R, "_refuse_a_name_already_held", lambda *a, **k: asked.append("names") or {})
    monkeypatch.setattr(R, "_refuse_a_whole_instance_replace_under_a_lockdown", lambda *a, **k: asked.append("lock"))
    prep = SimpleNamespace(job=_job(), secrets={}, host={}, data_dir=None, restore_id="ACME_SQL_PROD_TO_LAB")

    R.refuse_before_copy(prep, catalog=None)
    assert asked == ["version", "names", "lock"]
