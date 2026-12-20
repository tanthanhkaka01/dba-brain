"""Every shared object is a strict pydantic model rendered from the reference (2.2, plan P0).

The operator, 2026-12-16: *"build a library of objects from the shared object JSON with pydantic, and have every
input and output accept only those objects - standard, no fallback"*. Two answers had broken their declarations
(1.626) and every test passed, because the guards checked a declared field's NAME, never its type. The models are
the declaration made to run: rendered from ``shared_config_objects.json`` - never written by hand, so they cannot
drift from it - and strict: a value is its declared type or it is refused, by name.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dbabrain.lib import model_rules, models, request_types, shared_objects

PACKAGE = Path(request_types.__file__).resolve().parents[1]
REFERENCE = shared_objects.load(PACKAGE / "common" / "catalogue")


def test_the_committed_models_are_the_reference_rendered():
    committed = (PACKAGE / "lib" / "models.py").read_text(encoding="utf-8")

    assert committed == request_types.render_models(REFERENCE), (
        "lib/models.py differs from the reference: run `python -m dbabrain.control.cli request-types --write`")


def test_every_object_of_the_reference_is_a_model_that_builds():
    assert set(models.MODELS) == {str(entry["object"]) for entry in REFERENCE}
    for name, model in models.MODELS.items():
        assert model.object_name == name
        model.model_rebuild(force=True)


def test_a_field_keeps_its_name_in_the_json_whatever_python_calls_it():
    # `schema` and `list` cannot be attributes of a model; each is renamed and keeps its name as the alias.
    for entry in REFERENCE:
        model = models.MODELS[str(entry["object"])]
        declared = {str(field["field"]) for field in entry.get("fields") or []} | set(entry.get("document_keys") or ())
        if entry.get("extends"):
            # The object it extends brings its fields with it, named once (instance-add's request: a db_instance).
            parent = next(item for item in REFERENCE if item["object"] == entry["extends"])
            declared |= {str(field["field"]) for field in parent.get("fields") or []}
        assert {info.alias or attribute for attribute, info in model.model_fields.items()} == declared, entry["object"]


@pytest.mark.parametrize("value", ["2", True, 2.0, None], ids=["text", "a boolean", "a float", "null"])
def test_a_count_is_a_whole_number_and_nothing_that_reads_as_one(value):
    said = model_rules.problems("output_rman_chain_asked", {"piece_count": value, "clock_offset_minutes": None,
                                                            "error": None})

    assert [(finding["kind"], finding["field"]) for finding in said] == [("value", "piece_count")]


@pytest.mark.parametrize("value", ["true", "yes", 1], ids=["the word", "yes", "one"])
def test_a_flag_is_true_or_false_and_no_word_for_it(value):
    said = model_rules.problems("output_retention_record", {"default_seconds": 1, "uniform": value, "by_type": []})

    assert [finding["field"] for finding in said] == ["uniform"]


def test_a_key_the_object_does_not_declare_is_refused_by_name():
    said = model_rules.problems("output_rman_chain_asked", {"piece_count": 1, "clock_offset_minutes": None,
                                                            "error": None, "pieces": 1})

    assert said == [{"kind": "unknown", "where": "output_rman_chain_asked", "field": "pieces",
                     "detail": "Extra inputs are not permitted"}]


def test_a_required_field_left_out_is_missing_by_name():
    said = model_rules.problems("output_rman_chain_asked", {"piece_count": 1, "error": None})

    assert [(finding["kind"], finding["field"]) for finding in said] == [("missing", "clock_offset_minutes")]


def test_a_child_object_is_its_own_model_checked_where_it_sits():
    said = model_rules.problems("output_retention_record", {"default_seconds": 1, "uniform": False,
                                                            "by_type": [{"file_type": "LOG", "seconds": "keep"}]})

    assert [finding["field"] for finding in said] == ["by_type.0.seconds"]


def test_blank_text_where_the_declaration_wants_text_is_refused():
    from typing import Annotated

    from pydantic import TypeAdapter, ValidationError

    # Every string field that does not allow empty text and is no enum: its model refuses "  " and takes "x".
    fields = [(entry["object"], field["field"]) for entry in REFERENCE for field in entry.get("fields") or []
              if (field.get("constraint") or {}).get("kind") == "string"
              and not field["constraint"].get("allow_empty") and not field["constraint"].get("enum")
              and not field["constraint"].get("also_accepts")]
    assert fields
    for object_name, name in fields:
        info = next(info for attribute, info in models.MODELS[object_name].model_fields.items()
                    if (info.alias or attribute) == name)
        adapter = TypeAdapter(Annotated[info.annotation, *info.metadata] if info.metadata else info.annotation)
        assert adapter.validate_python("x") == "x"
        with pytest.raises(ValidationError, match="must not be empty"):
            adapter.validate_python("  ")


def test_a_record_that_breaks_its_model_raises_naming_the_step_and_every_field():
    with pytest.raises(model_rules.DeclarationError) as raised:
        model_rules.validated("output_rman_chain_asked", {"piece_count": "2", "error": None}, where="step 3")

    assert raised.value.object_name == "output_rman_chain_asked" and raised.value.where == "step 3"
    assert {finding["field"] for finding in raised.value.findings} == {"piece_count", "clock_offset_minutes"}


def test_a_valid_record_comes_back_as_its_json_unchanged():
    record = {"default_seconds": None, "uniform": False, "by_type": [{"file_type": "LOG", "seconds": None}]}

    assert model_rules.validated("output_retention_record", record).as_json() == record


def test_two_objects_never_render_as_one_class():
    twins = [{"object": "input_a_b", "kind": "input", "fields": []},
             {"object": "input_a-b", "kind": "input", "fields": []}]

    with pytest.raises(ValueError, match="two objects render as one class"):
        request_types.render_models(twins)


def test_a_successful_answer_that_breaks_its_model_is_answered_as_an_internal_failure():
    """P2: ``response.emit`` prints a success only as its command's answer model - a count where a list is declared
    is the command's defect, never handed to the caller that would read it."""
    from dbabrain.lib import response

    assert models.COMMAND_ANSWERS["run-sql"] == "output_run_sql"
    answered = response.held_to_its_answer(response.ok("run-sql", data={"row_count": "3", "colour": "blue"}))

    assert answered["success"] is False and answered["error_kind"] == "internal"
    assert "output_run_sql" in answered["error"]
    assert "row_count" in answered["error"] and "colour" in answered["error"]


def test_a_failure_is_not_held_to_the_answer_of_a_success():
    """A failure's ``data`` is what the command got to - partial by nature."""
    from dbabrain.lib import response

    failed = response.fail("run-sql", "no route to host", data={"row_count": "3"})

    assert response.held_to_its_answer(failed) is failed
