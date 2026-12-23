"""What the reference says of a field's inside - its items, its values, the object it is - is what holds a request.

Until 2.7.0.38 the objects and lists inside the ``common.cli`` requests were mostly ``free_form``: "an object", "a
list". A reader was told nothing, and a wrong inside reached the command - which ignored a key it did not know, or
failed three calls deep. Each inside is now stated once and held by the strict model and by ``check_value`` alike; a
map whose keys are the caller's own (``env``, ``named_params``) still holds its values to their type.

The words must also be the code's: ``copy-schema``'s ``with_data`` was declared true or false and read as a list of
tables, so the one form that works was refused.
"""

from __future__ import annotations

import pytest

from dbabrain.common import schema_copy
from dbabrain.lib import model_rules, request_check, shared_objects

SIDES = {"source": {"target": "LAB-A", "connection": {"db_type": "sqlserver"}, "database_name": "SALES"},
         "destination": {"target": "LAB-B", "connection": {"db_type": "sqlserver"}, "database_name": "SALES"}}


def _fields(command: str, request: dict) -> set[str]:
    return {finding["field"] for finding in request_check.check(command, request)}


def _constraint(object_name: str, field: str) -> dict:
    entry = next(item for item in shared_objects.load() if item["object"] == object_name)
    return next(item["constraint"] for item in entry["fields"] if item["field"] == field)


@pytest.mark.parametrize("value, refused", [({"BACKUP_DIR": "/b", "RETENTION_DAYS": 14}, False),
                                            ({"BACKUP_DIR": ["/b"]}, True), ({"BACKUP_DIR": {"path": "/b"}}, True)])
def test_a_map_of_any_keys_holds_its_values_to_their_type(value, refused):
    """The model and ``check_value`` - the config check's reading of the same constraint - answer alike."""
    by_model = "env.BACKUP_DIR" in _fields("backup-database", {"db_type": "oracle", "script": "x", "env": value})
    by_check = bool(shared_objects.check_value(_constraint("input_backup_database", "env"), value, where="request",
                                               field="env"))
    assert by_model is by_check is refused


@pytest.mark.parametrize("value, held", [("all", True), ("none", True), (["2024-01-01", "2025-01-01"], True),
                                         ("some", False), (True, False)])
def test_partition_boundaries_is_a_word_or_the_values_themselves(value, held):
    found = {field.split(".")[0] for field in _fields("copy-schema", {**SIDES, "partition_boundaries": value})}
    assert ("partition_boundaries" not in found) is held


def test_copy_schema_takes_the_tables_whose_rows_go_as_the_list_its_code_reads():
    assert _fields("copy-schema", {**SIDES, "with_data": ["SALES_*"], "plan": False}) == set()
    assert "with_data" in _fields("copy-schema", {**SIDES, "with_data": True})


def test_copy_schemas_phases_are_the_codes():
    """An allowed list copied into the reference is one more place to forget a phase in."""
    assert tuple(_constraint("input_copy_schema", "phases")["item_enum"]) == schema_copy.PHASES


def test_a_key_the_object_inside_does_not_have_is_named_by_its_path():
    request = {**SIDES, "source": {**SIDES["source"], "databse_name": "SALES"}}
    assert _fields("copy-schema", request) == {"source.databse_name"}


@pytest.mark.parametrize("path, has", [("", "source"), ("source", "database_name")])
def test_the_fields_at_a_path_are_those_of_the_object_there(path, has):
    assert has in model_rules.fields_at("input_copy_schema", path)


def test_a_path_that_holds_no_object_takes_no_field():
    assert model_rules.fields_at("input_copy_schema", "mode") == []
    assert model_rules.fields_at("input_copy_schema", "no_such_field") == []
