"""An entry of the reference that ``narrows`` another takes that entry's fields by name, and a wrong one is refused
(``lib.shared_objects.narrowed``, 2.7.0.27, ORD 566).

An MCP tool's request is a part of its command's: run-select takes ten of run-sql's 26 fields. Copied, the two
descriptions drift - a type changed in one is still the old type in the other, and the model the call is held to
says something the command does not. So such an entry names the object it narrows and the fields it ``takes``; its
own ``fields`` add one or replace one taken, and ``requires`` makes a taken field required over MCP where the command
line has a default. Every reader - a model, ``check_record``, a tool's schema - loads the reference through this one
function, so a name that does not resolve must stop the reference there, by name: read on, it would give a model
with a field missing and nobody told.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from dbabrain.lib import shared_objects
from dbabrain.lib.shared_objects import SharedObjectError, narrowed

REPO = Path(__file__).resolve().parents[2]


def _field(name: str, **more) -> dict:
    return {"field": name, "required": False, "default": "none", "purpose": f"the command's {name}",
            "constraint": {"type": "string", "nullable": True, "max_length": 64}, **more}


def _parent() -> dict:
    return {"object": "input_command", "fields": [_field("server_id"), _field("sql_text"), _field("dry_run"),
                                                  _field("format")]}


def _child(**entry) -> dict:
    return {"object": "input_mcp_tool", "narrows": "input_command", "takes": ["format", "server_id"], "fields": [],
            **entry}


def _expanded(objects: list[dict], name: str = "input_mcp_tool") -> dict:
    return next(item for item in narrowed(objects) if item["object"] == name)


# --------------------------------------------------------------------------- #
# What it takes
# --------------------------------------------------------------------------- #
def test_its_own_fields_come_first_then_those_it_takes_in_the_order_takes_names_them():
    child = _child(takes=["format", "dry_run", "server_id"], fields=[_field("credential_name")])

    fields = _expanded([_parent(), child])["fields"]

    assert [field["field"] for field in fields] == ["credential_name", "format", "dry_run", "server_id"]
    assert fields[1] == _field("format"), "a taken field is the parent's as it is declared there"


def test_a_field_of_its_own_replaces_the_taken_field_of_the_same_name():
    own = _field("server_id", required=True, default="required", purpose="the server, from list-targets")

    fields = _expanded([_parent(), _child(fields=[own])])["fields"]

    assert [field["field"] for field in fields] == ["server_id", "format"]
    assert fields[0] == own


def test_requires_makes_a_taken_field_required_and_not_null_keeping_the_rest_of_its_constraint():
    fields = {field["field"]: field for field in
              _expanded([_parent(), _child(takes=["server_id", "dry_run"], requires=["dry_run"])])["fields"]}

    assert fields["dry_run"]["required"] is True and fields["dry_run"]["default"] == "required"
    assert fields["dry_run"]["constraint"] == {"type": "string", "nullable": False, "max_length": 64}
    assert fields["server_id"] == _field("server_id"), "a field taken and not required is left as it is"


def test_the_entry_it_narrows_and_every_other_entry_are_left_as_they_were():
    objects = [_parent(), _child(requires=["format"]), {"object": "time_window", "fields": [_field("start")]}]
    before = copy.deepcopy(objects)

    result = narrowed(objects)

    assert objects == before, "nothing the caller handed is changed"
    assert result[0] == before[0] and result[2] == before[2]


# --------------------------------------------------------------------------- #
# What it refuses - each by name
# --------------------------------------------------------------------------- #
def test_an_entry_that_narrows_an_object_not_described_is_refused_naming_both():
    with pytest.raises(SharedObjectError) as raised:
        narrowed([_parent(), _child(narrows="input_nowhere")], where="the test's reference")

    said = str(raised.value)
    assert "the test's reference" in said and "input_mcp_tool" in said and "'input_nowhere'" in said
    assert "an object not described" in said


def test_an_entry_that_narrows_one_that_itself_narrows_is_refused():
    middle = {"object": "input_middle", "narrows": "input_command", "takes": ["server_id"], "fields": []}

    with pytest.raises(SharedObjectError) as raised:
        narrowed([_parent(), middle, _child(narrows="input_middle")])

    said = str(raised.value)
    assert "input_mcp_tool" in said and "'input_middle'" in said and "an entry that narrows another" in said


def test_an_entry_that_both_narrows_and_extends_is_refused():
    with pytest.raises(SharedObjectError) as raised:
        narrowed([_parent(), _child(extends="output_mcp_answer")])

    said = str(raised.value)
    assert "input_mcp_tool" in said and "one or the other" in said


def test_takes_naming_a_field_the_parent_does_not_declare_is_refused_naming_the_entry_and_the_field():
    with pytest.raises(SharedObjectError) as raised:
        narrowed([_parent(), _child(takes=["server_id", "window", "log_number"])])

    said = str(raised.value)
    assert "input_mcp_tool takes window, log_number" in said and "input_command does not declare" in said
    assert "server_id" not in said, "only the fields it cannot take are named"


def test_requires_naming_a_field_it_does_not_take_is_refused_naming_it():
    # dry_run is the parent's, and the entry's own - but not taken: required of what, then?
    with pytest.raises(SharedObjectError) as raised:
        narrowed([_parent(), _child(fields=[_field("dry_run")], requires=["dry_run"])])

    said = str(raised.value)
    assert "input_mcp_tool requires dry_run, which it does not take" in said


def test_a_reference_file_whose_entry_takes_an_undeclared_field_is_refused_when_it_is_loaded(tmp_path):
    """``load`` reads through ``narrowed``: the file is named, so the person reading the refusal knows which copy."""
    (tmp_path / shared_objects.FILENAME).write_text(json.dumps({"shared_config_objects": [
        _parent(), _child(takes=["no_such_field"])]}), encoding="utf-8")

    with pytest.raises(SharedObjectError) as raised:
        shared_objects.load(tmp_path)

    said = str(raised.value)
    assert shared_objects.FILENAME in said and "no_such_field" in said and "input_mcp_tool" in said


# --------------------------------------------------------------------------- #
# The shipped reference
# --------------------------------------------------------------------------- #
def test_field_count_counts_the_fields_an_entry_holds_once_expanded_not_those_it_writes_itself():
    """A reader asking ``describe-object`` how many fields run-select takes is told 16, not the 6 it writes itself:
    ``field_count`` and ``required_field_count`` are the model's, not the file's."""
    # The file as it is written - wherever this checkout keeps it (a public one has only the example).
    path = shared_objects.reference_path(REPO / "data")
    raw = json.loads(path.read_text(encoding="utf-8"))["shared_config_objects"]
    loaded = {item["object"]: item for item in shared_objects.load(REPO / "data")}
    narrowing = [item for item in raw if item.get("narrows")]

    assert narrowing, "the shipped reference has entries that narrow another"
    for item in narrowing:
        fields = loaded[item["object"]]["fields"]
        assert item["field_count"] == len(fields), item["object"]
        assert item["required_field_count"] == sum(1 for field in fields if field.get("required")), item["object"]
    run_select = next(item for item in raw if item["object"] == "input_mcp_run_select")
    assert run_select["field_count"] == len(run_select["fields"]) + len(run_select["takes"]) > len(run_select["fields"])
