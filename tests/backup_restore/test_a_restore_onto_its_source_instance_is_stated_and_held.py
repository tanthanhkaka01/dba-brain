"""A restore onto its source instance itself is stated on the entry and held, before a file is copied (1.510, G-03).

ORD 504 (2026-12-05): the requester needed SALESDB_STG as it was at 09:25, beside the live one on APP-DB under
another name. Every restore whose target is its source instance was refused, so it was done by hand. The
operator, 2026-12-08: allow it only when the entry states it, with guards - and an incident restore is its
own registered entry: ``restore-by-id`` takes no databases or names of its own (G-02).

What holds it, each test one job:

* ``restore_onto_source`` is stated on every script-driven entry; ``upgrade-config`` writes false;
* without it the source instance is refused as before, and the refusal says how to state it;
* with it: SQL Server only, ``overwrite_existing`` false, every database named with a new name - none of the
  names it restores from;
* the instance's own names are read before the copy: a name it holds, in any state, or one it did not answer
  for, is refused;
* stated on an entry whose target is another instance, it is refused - the entry says something untrue.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from conftest import whole

from dbabrain.backup_restore import restore_by_id
from dbabrain.lib.restore import onto_source as O
from dbabrain.lib.restore import stated as S


def _landing(*names, all_databases=False):
    return SimpleNamespace(names=tuple(names), all_databases=all_databases)


SALES = _landing(("SALESDB_STG", "SALESDB_STG_20261204_0925"))


def _refusal(**over):
    values = {"label": "SALES_PIT", "db_type": "sqlserver", "overwrite_existing": False, "landing": SALES, **over}
    return O.refusal(**values)


# --------------------------------------------------------------------------- #
# Stated
# --------------------------------------------------------------------------- #
def test_every_script_driven_entry_states_whether_it_may_land_on_its_source():
    field = next(field for field in S.SCRIPT_RESTORE_FIELDS if field.name == O.FIELD)

    assert field.applies is None and field.value_for({}) is False


# --------------------------------------------------------------------------- #
# What the entry must say when it is true
# --------------------------------------------------------------------------- #
def test_an_entry_that_names_new_names_on_sql_server_may_land_on_its_source():
    assert _refusal() == ""


@pytest.mark.parametrize("engine", ["postgresql", "oracle"])
def test_an_engine_that_lays_a_whole_instance_down_is_refused(engine):
    assert "lays the whole instance down" in _refusal(db_type=engine)


def test_overwrite_existing_true_is_refused():
    assert "never replaces anything there" in _refusal(overwrite_existing=True)


def test_restoring_every_database_under_its_own_name_is_refused():
    assert "name each database" in _refusal(landing=_landing(("SALESDB_STG", "SALESDB_STG"), all_databases=True))


def test_a_landing_name_that_is_a_name_it_restores_from_is_refused_case_aside():
    said = _refusal(landing=_landing(("APP", "SALESDB_STG_old"), ("SALESDB_STG", "app")))

    assert "app would land under a name the restore reads from" in said


# --------------------------------------------------------------------------- #
# What the instance holds, read before the copy
# --------------------------------------------------------------------------- #
def test_a_landing_name_the_instance_holds_in_any_state_is_taken():
    assert O.taken(["A_old", "B_old"], {"a_old": "RESTORING", "b_old": "ABSENT"}) == ["A_old"]


def test_a_landing_name_the_instance_did_not_answer_for_is_taken():
    assert O.taken(["A_old"], {}) == ["A_old"]


def _job(**over):
    values = {"restore_id": "SALES_PIT", "label": "SALES_PIT (sqlserver)", "server_id": "SALES", "db_type": "sqlserver",
              "target_container": "", "overwrite_existing": False, "landing": SALES, "restore_onto_source": True}
    values.update(over)
    return SimpleNamespace(**values)


@pytest.fixture
def instance(monkeypatch):
    """The source instance answers verify-restore for the names asked, as ``held`` says."""
    held: dict[str, str] = {}
    asked: list = []

    def run(command, request, **_kwargs):
        asked.append((command, request))
        rows = [{"database_name": name, "state": held.get(name, "ABSENT")} for name in request["database_names"]]
        return False, {"databases": rows}, ""

    monkeypatch.setattr(restore_by_id, "_sqlserver_target", lambda *a, **k: {"host": "tpro", "port": 1433})
    monkeypatch.setattr(restore_by_id.common_cli, "run_allowing_failure", run)
    return held, asked


def test_names_the_instance_does_not_hold_pass_before_the_copy(instance):
    _held, asked = instance

    restore_by_id.assert_landing_names_are_free(_job(), {}, host={}, data_dir=None)

    assert asked[0][1]["database_names"] == ["SALESDB_STG_20261204_0925"] and asked[0][1]["consistency"] is False


def test_a_name_the_instance_holds_is_refused_before_the_copy(instance):
    held, _asked = instance
    held["SALESDB_STG_20261204_0925"] = "ONLINE"

    with pytest.raises(restore_by_id.RestoreByIdError, match="already holds SALESDB_STG_20261204_0925"):
        restore_by_id.assert_landing_names_are_free(_job(), {}, host={}, data_dir=None)


# --------------------------------------------------------------------------- #
# The source instance, and the field's word
# --------------------------------------------------------------------------- #
@pytest.fixture
def same_machine(monkeypatch):
    from dbabrain.backup_restore import backup

    monkeypatch.setattr(backup, "resolve_ssh_target",
                        lambda *a, **k: SimpleNamespace(host="tpro-db", container_name=""))
    monkeypatch.setattr(restore_by_id, "_same_machine", lambda a, b: a == b)


def test_without_the_field_the_source_instance_is_refused_and_told_how_to_state_it(same_machine):
    with pytest.raises(restore_by_id.RestoreByIdError, match="state restore_onto_source: true"):
        restore_by_id.assert_target_is_not_source(_job(restore_onto_source=False), {"host": "tpro-db"}, data_dir=None)


def test_with_the_field_the_source_instance_is_taken(same_machine):
    assert restore_by_id.assert_target_is_not_source(_job(), {"host": "tpro-db"}, data_dir=None) is True


def test_with_the_field_an_unheld_entry_is_still_refused_on_the_source(same_machine):
    with pytest.raises(restore_by_id.RestoreByIdError, match="never replaces anything"):
        restore_by_id.assert_target_is_not_source(_job(overwrite_existing=True), {"host": "tpro-db"}, data_dir=None)


def test_the_field_on_an_entry_whose_target_is_another_instance_is_refused(same_machine):
    with pytest.raises(restore_by_id.RestoreByIdError, match="target is another instance"):
        restore_by_id.assert_target_is_not_source(_job(), {"host": "itdb01"}, data_dir=None)


def test_another_instance_without_the_field_passes_as_before(same_machine):
    assert restore_by_id.assert_target_is_not_source(_job(restore_onto_source=False), {"host": "itdb01"},
                                                     data_dir=None) is False


# --------------------------------------------------------------------------- #
# The request names the entry, never its databases (G-02)
# --------------------------------------------------------------------------- #
def test_a_request_naming_databases_of_its_own_is_refused_and_pointed_at_the_entry():
    with pytest.raises(restore_by_id.RestoreByIdError, match="not databases.*register an entry"):
        restore_by_id.prepare({"restore_id": "SALES_PIT", "databases": {"SALESDB_STG": "SALESDB_STG_old"}},
                              data_dir=None, key=None, key_base64=None)


def test_every_key_the_scheduler_and_the_dry_run_send_is_read():
    assert {"restore_id", "point_in_time", "dry_run", "copy_only"} <= set(restore_by_id.REQUEST_KEYS)


def test_an_entry_onto_its_source_copies_into_a_staging_of_its_own():
    """Onto the same server_id it is not an in-place drill: from the repository the chain must be copied, and
    the repository flow refuses an entry that copies nothing."""
    from dbabrain.backup_restore.restore_script import ScriptRestore

    fields = {name: None for name in ScriptRestore.__dataclass_fields__}
    onto = ScriptRestore(**{**fields, "server_id": "SALES", "target_server_id": "SALES", "restore_onto_source": True})
    in_place = ScriptRestore(**{**fields, "server_id": "SALES", "target_server_id": "SALES", "restore_onto_source": False})

    assert onto.is_remote and not in_place.is_remote


def _source_entry(**over):
    entry = {"restore_id": "SALES_PIT", "db_type": "sqlserver", "server_id": "SALES", "target_server_id": "SALES",
             "backup_dir": "C:\\SQLBK", "source_backup_host_dir": "C:\\SQLBK", "script": "sqlserver",
             "target_backup_dir": "C:/dbabrain_restore/SALES_PIT", "target_visible_dir": "C:/dbabrain_restore/SALES_PIT",
             "cleanup_retention": 86400, "time_window": {"from_hour": 0, "to_hour": 23}, "env": {},
             "restore_from": "repository", "action": "restore", "overwrite_existing": False,
             "sql_runs_as": {"login": "os", "username": "Administrator", "credential_name": "remote_tpro"},
             "database_mappings": [{"source_database": "SALESDB_STG", "target_database": "SALESDB_STG_pit"}]}
    entry.update(over)
    return whole("restore_entry", entry)


def _load_one(tmp_path, entry):
    import json

    from dbabrain.backup_restore.restore_script import load_script_restores

    path = tmp_path / "restore_config.json"
    path.write_text(json.dumps({"backup_restore": {"restores": [entry]}}), encoding="utf-8")
    return load_script_restores(path, strict=True)[0]


def test_the_loader_takes_an_entry_onto_its_source_with_no_container(tmp_path):
    job = _load_one(tmp_path, _source_entry(restore_onto_source=True))

    assert job.restore_onto_source and job.is_remote and job.target_container == ""


def test_the_loader_still_asks_a_second_instance_on_that_machine_for_its_container(tmp_path):
    with pytest.raises(ValueError, match="requires target_container"):
        _load_one(tmp_path, _source_entry(restore_onto_source=False))


def test_the_loader_asks_an_entry_onto_its_source_for_its_own_staging(tmp_path):
    # Left out, not "": an empty one the entry's model already refuses as blank (P4).
    entry = _source_entry(restore_onto_source=True)
    entry.pop("target_backup_dir")
    with pytest.raises(ValueError, match="requires target_backup_dir"):
        _load_one(tmp_path, entry)
