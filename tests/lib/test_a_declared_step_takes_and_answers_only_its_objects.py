"""A step holds its input and its output to their declared models every time it runs (2.2, plan P1).

The operator, 2026-12-16: *"every input and output accepts only these objects - standard, no fallback"*, and
earlier: *"JSON in, JSON out, so we know which step failed and retry it next time"*. ``@declared`` refuses a request
before the step does anything and fails the step that built an answer its declaration does not hold - naming the
step, the object and each field - in the product, not only under test.
"""

from __future__ import annotations

import pytest

from dbabrain.lib import errors
from dbabrain.lib.declared import declared
from dbabrain.lib.model_rules import DeclarationError

ASKED = {"piece_count": 2, "clock_offset_minutes": None, "error": None}


def test_a_step_that_answers_its_object_returns_it_untouched():
    @declared(answers="output_rman_chain_asked")
    def ask():
        return ASKED

    assert ask() is ASKED


def test_an_answer_that_breaks_its_declaration_fails_the_step_that_built_it():
    @declared(answers="output_rman_chain_asked")
    def ask():
        return {**ASKED, "piece_count": "2"}

    with pytest.raises(DeclarationError) as raised:
        ask()

    assert raised.value.side == "output" and errors.kind_of(raised.value) == errors.KIND_INTERNAL
    assert "test_an_answer_that_breaks_its_declaration_fails_the_step_that_built_it.<locals>.ask answer" in str(
        raised.value)
    assert [finding["field"] for finding in raised.value.findings] == ["piece_count"]


def test_a_request_that_breaks_its_declaration_is_refused_before_the_step_runs():
    ran = []

    @declared(takes="output_retention_window")
    def step(request):
        ran.append(request)

    with pytest.raises(DeclarationError) as raised:
        step({"file_type": "LOG", "seconds": "60"})

    assert ran == [], "nothing ran on a request its declaration refuses"
    assert raised.value.side == "input" and errors.kind_of(raised.value) == errors.KIND_REQUEST


def test_the_request_is_found_by_its_parameter_however_it_is_passed():
    @declared(takes="output_retention_window", request="window")
    def step(label, window=None):
        return label

    assert step("a", {"file_type": "LOG", "seconds": 60}) == "a"
    assert step("b", window={"file_type": "LOG", "seconds": None}) == "b"
    with pytest.raises(DeclarationError):
        step("c")  # the default, None, is no window


def test_nothing_to_say_is_an_answer_only_where_it_is_declared():
    @declared(answers="output_rman_chain_asked", or_none=True)
    def maybe():
        return None

    @declared(answers="output_rman_chain_asked")
    def always():
        return None

    assert maybe() is None
    with pytest.raises(DeclarationError):
        always()


@pytest.mark.parametrize("kwargs, said", [({}, "names the object"), ({"answers": "output_no_such"}, "output_no_such"),
                                          ({"takes": "output_retention_window", "request": "nope"}, "nope")])
def test_a_declaration_that_cannot_hold_fails_where_the_function_is_defined(kwargs, said):
    with pytest.raises((ValueError, KeyError), match=said):
        @declared(**kwargs)
        def step(request):
            return request
