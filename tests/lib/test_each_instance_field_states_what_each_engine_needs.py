"""Each `db_instances.json` field states, per engine, whether it is required - one table (2.2, item 1.604; rules R59).

The operator, 2026-12-15: *oracle_home is a field of the instance; the fields are required for each db type;
shared_config_objects.json must be common, the standard, and designed so the automated tests catch it.* It
came from restoring 1.236's dump onto rac01: the `imp` step found no `sqlplus`, because nothing had asked
for the Oracle home it runs from, and the reference's `db_instance` required six fields of every record
and nothing of any engine - `os`, `owner`, an Oracle SID or a PostgreSQL data directory could be left out
and nothing said so.

So the table lives twice, on purpose, and these tests hold the two to one: in the reference, where
`check-objects` reads it for every active record (`required_by_key`, `required_by_terms` and each field's
`required_by`), and in `dbabrain.lib.instance_fields`, where `instance-add` and the restore plan read it.
What they hold:

* every field names a term for every engine - none left out - and every term is one the entry defines;
* the reference and `lib` are the same table, the same terms, the same spellings, the same skip;
* `check-objects` and `instance-add` judge a record the same way, field by field and engine by engine;
* a record that leaves a required field out is reported, by name; one stating a field its engine does not
  use is reported; an inactive one, and an engine in a container for an on-host field, are not;
* the shipped examples obey it.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from dbabrain.common import instance_admin
from dbabrain.lib import instance_fields as F
from dbabrain.lib import shared_objects

from conftest import machine

REPO = Path(__file__).resolve().parents[2]
KEY = "test-passphrase"


@pytest.fixture(scope="module")
def entry() -> dict:
    return shared_objects.describe("db_instance", data_dir=REPO / "data")


def _record(db_type: str, **over) -> dict:
    record = {"server_id": f"T-{db_type}", "site": "LAB", "environment": "lab", "ip": "192.0.2.10",
              "db_type": db_type, "active": True, "port": None if db_type == "host" else 1000}
    machine(record, access=True)
    record.update(over)
    return record


def _checked(record: dict) -> list[dict]:
    return shared_objects.check_record("db_instance", record, where="t", data_dir=REPO / "data")


# --------------------------------------------------------------------------- #
# One table, stated for every engine
# --------------------------------------------------------------------------- #
def test_every_field_names_a_term_for_every_engine_and_none_is_left_out(entry):
    terms = entry["required_by_terms"]
    assert entry["required_by_key"] == F.KEY
    for spec in entry["fields"]:
        by = spec.get("required_by")
        assert isinstance(by, dict), f"{spec['field']} states no required_by"
        assert set(by) == set(F.DB_TYPES), f"{spec['field']}: {sorted(set(F.DB_TYPES) ^ set(by))}"
        assert set(by.values()) <= set(terms), f"{spec['field']}: a term the entry does not define"


def test_the_reference_and_lib_are_one_table(entry):
    assert {spec["field"]: spec["required_by"] for spec in entry["fields"]} == F.TABLE
    assert {term: meaning["meaning"] for term, meaning in entry["required_by_terms"].items()} == F.TERMS
    assert entry["required_by_skip_when"] == F.SKIP_WHEN
    assert entry["required_by_spellings"] == F._SPELLINGS
    assert entry["legacy_fields"] == F.LEGACY


def test_each_term_means_in_the_reference_what_it_does_in_lib(entry):
    terms = entry["required_by_terms"]
    assert terms[F.REQUIRED] == {"meaning": F.TERMS[F.REQUIRED], "requires": True}
    assert terms[F.ON_HOST]["requires"] is True and terms[F.ON_HOST]["unless_stated"] == "container_name"
    assert terms[F.OPTIONAL]["requires"] is False and not terms[F.OPTIONAL].get("forbidden")
    assert terms[F.NOT_USED]["forbidden"] is True


def test_a_field_every_record_requires_is_required_for_every_engine(entry):
    for spec in entry["fields"]:
        if spec["required"]:
            assert set(spec["required_by"].values()) == {F.REQUIRED}, spec["field"]


def test_the_machines_own_facts_are_fields_of_the_instance(entry):
    """The home, the binaries and the data directory are the machine's: on the instance, once, never
    restated by each restore entry onto it."""
    assert F.TABLE["oracle_home"]["oracle"] == F.ON_HOST
    assert F.TABLE["pg_bin_dir"]["postgresql"] == F.ON_HOST
    assert F.TABLE["pg_data_dir"]["postgresql"] == F.REQUIRED
    for name in ("os", "platform", "owner"):
        assert set(F.TABLE[name].values()) == {F.REQUIRED}, name
    assert F.TABLE["cmd_access"]["host"] == F.REQUIRED


# --------------------------------------------------------------------------- #
# check-objects and instance-add judge a record alike
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("db_type", F.DB_TYPES)
def test_a_complete_record_of_each_engine_has_no_finding(db_type):
    record = _record(db_type)
    assert F.gaps(record) == []
    assert [item for item in _checked(record) if item["kind"] in ("missing", "value")] == []


@pytest.mark.parametrize("db_type", F.DB_TYPES)
def test_each_required_field_left_out_is_named_by_both_readers(db_type):
    for field, terms in F.TABLE.items():
        if terms[db_type] not in (F.REQUIRED, F.ON_HOST) or field in ("server_id", "db_type"):
            continue
        record = _record(db_type)
        record.pop(field, None)
        for old, new in F.LEGACY.items():
            if new == field:
                record.pop(old, None)
        lib = {(item["kind"], item["field"]) for item in F.gaps(record)}
        reference = {(item["kind"], item["field"]) for item in _checked(record) if item["kind"] == "missing"}
        assert ("missing", field) in lib, (db_type, field)
        assert ("missing", field) in reference, (db_type, field)


@pytest.mark.parametrize("db_type", F.DB_TYPES)
def test_a_field_its_engine_does_not_use_is_named_by_both_readers(db_type):
    for field, terms in F.TABLE.items():
        if terms[db_type] != F.NOT_USED:
            continue
        record = _record(db_type, **{field: "x"})
        assert ("value", field) in {(i["kind"], i["field"]) for i in F.gaps(record)}, (db_type, field)
        assert ("value", field) in {(i["kind"], i["field"]) for i in _checked(record)}, (db_type, field)


def test_an_engine_in_a_container_states_no_home_and_one_on_the_host_must():
    in_container = _record("oracle", container_name="ORACLE_LAB")
    in_container.pop("oracle_home")
    assert F.gaps(in_container) == []
    assert not [i for i in _checked(in_container) if i["field"] == "oracle_home"]
    on_the_host = _record("oracle")
    on_the_host.pop("oracle_home")
    assert [i["field"] for i in F.gaps(on_the_host)] == ["oracle_home"]


def test_an_inactive_record_is_held_only_when_switched_on():
    record = {"server_id": "OLD", "db_type": "oracle", "ip": "192.0.2.9", "site": "LAB", "environment": "lab",
              "active": False}
    assert F.gaps(record) == []
    assert not [i for i in _checked(record) if i["kind"] == "missing"]
    assert {i["field"] for i in F.gaps({**record, "active": True})} >= {"os", "owner", "instance_name", "oracle_home"}


def test_an_older_spelling_counts_as_the_field():
    record = _record("postgresql")
    record["database"] = record.pop("database_name")
    assert F.gaps(record) == []
    assert not [i for i in _checked(record) if i["kind"] == "missing"]


# --------------------------------------------------------------------------- #
# instance-add writes no active record its engine would refuse
# --------------------------------------------------------------------------- #
def _root(tmp_path: Path) -> Path:
    (tmp_path / "db_instances.json").write_text(json.dumps({"db_instances": []}), encoding="utf-8")
    (tmp_path / "users.json").write_text(json.dumps({"database_credentials": []}), encoding="utf-8")
    return tmp_path


def test_instance_add_refuses_an_oracle_on_the_host_without_its_home_naming_every_gap(tmp_path):
    root = _root(tmp_path)
    request = {"server_id": "RAC-1", "db_type": "oracle", "ip": "192.0.2.41", "site": "LAB", "environment": "lab",
               "port": 1521, "service_name": "PDB1", "username": "system", "password_ref": "REF"}
    with pytest.raises(instance_admin.InstanceAdminError) as caught:
        instance_admin.add_instance(request, data_dir=root, key=KEY)
    said = str(caught.value)
    for name in ("os", "platform", "owner", "major_version", "instance_name", "oracle_home"):
        assert name in said, name
    assert "Nothing was written" in said
    assert json.loads((root / "db_instances.json").read_text(encoding="utf-8"))["db_instances"] == []


def test_instance_add_writes_a_complete_record_and_says_a_hosts_access_is_still_to_come(tmp_path):
    root = _root(tmp_path)
    answer = instance_admin.add_instance(
        machine({"server_id": "VM-1", "db_type": "host", "ip": "192.0.2.5", "site": "LAB", "environment": "lab"}),
        data_dir=root, key=KEY)
    assert any("remote-credential-add" in warning for warning in answer["warnings"])
    record = json.loads((root / "db_instances.json").read_text(encoding="utf-8"))["db_instances"][0]
    assert [i["field"] for i in F.gaps(record)] == ["cmd_access"]


def test_instance_add_keeps_an_inactive_record_for_later(tmp_path):
    root = _root(tmp_path)
    instance_admin.add_instance({"server_id": "LATER", "db_type": "oracle", "ip": "192.0.2.6", "site": "LAB",
                                 "environment": "lab", "port": 1521, "service_name": "X", "active": False},
                                data_dir=root, key=KEY)
    assert json.loads((root / "db_instances.json").read_text(encoding="utf-8"))["db_instances"][0]["active"] is False


# --------------------------------------------------------------------------- #
# The shipped examples teach the table
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("path", [
    REPO / "data" / "db_instances.example.json",
    *sorted((REPO / "examples").glob("*/data/db_instances.json")),
], ids=lambda path: str(path.relative_to(REPO)))
def test_the_shipped_examples_state_what_each_engine_needs(path):
    records = json.loads(path.read_text(encoding="utf-8-sig"))["db_instances"]
    found = [f"{record.get('server_id')}: {item['kind']} {item['field']}"
             for record in records for item in _checked(copy.deepcopy(record)) if item["kind"] in ("missing", "value")]
    assert found == []
