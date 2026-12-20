"""A declaration refusal a run row kept is read back from its own words, field by field (2.5.0, 2.2.0.11).

Restore run 21577 restored, verified and deleted its 409 plain files; then its answer was refused - *not a
output_restore_by_id - plain_deleted.recorded: Extra inputs are not permitted* - and its row says error. 1.653
declared ``recorded``. A correction of that row has to tell this refusal - every field one the reference declares
now - from a run that failed, and the row keeps nothing but the text: so the text is read back exactly, or not at all.
"""

from __future__ import annotations

from dbabrain.lib import model_rules

RUN_21577 = ("DeclarationError: dbabrain.backup_restore.workflow._restore_prepared answer: not a output_restore_by_id "
             "- plain_deleted.recorded: Extra inputs are not permitted")


def test_the_refusal_of_run_21577_is_read_as_its_object_and_its_one_field():
    said = model_rules.refusal_said(RUN_21577)

    assert said["object"] == "output_restore_by_id"
    assert said["findings"] == [{"field": "plain_deleted.recorded", "detail": model_rules.UNDECLARED}]


def test_a_refusal_is_read_with_every_field_it_names():
    said = model_rules.refusal_said(RUN_21577 + "; steps.0.extra: Extra inputs are not permitted")

    assert [f["field"] for f in said["findings"]] == ["plain_deleted.recorded", "steps.0.extra"]


def test_an_error_that_is_no_refusal_or_names_more_than_it_shows_is_not_read():
    assert model_rules.refusal_said("RestoreByIdError: RESTORE DATABASE failed (Msg 3201)") is None
    assert model_rules.refusal_said("") is None
    assert model_rules.refusal_said(RUN_21577 + " (and 3 more)") is None, "a refusal read in part is not read"


def test_a_field_the_reference_declares_now_is_told_from_one_it_does_not():
    assert model_rules.declares("output_restore_by_id", "plain_deleted.recorded"), "1.653 declared it"
    assert model_rules.declares("output_restore_by_id", "steps.0.step"), "a list's index is passed over"
    assert not model_rules.declares("output_restore_by_id", "plain_deleted.never_declared")
    assert not model_rules.declares("output_restore_by_id", "restore_id.inside_a_text")
