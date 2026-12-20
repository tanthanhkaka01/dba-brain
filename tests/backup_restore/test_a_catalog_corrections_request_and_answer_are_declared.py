"""A catalog correction's request and answer are the declared objects (2.2, 1.628).

The operator, 2026-12-15: *JSON in, JSON out, declared in the shared config - every function, every step*.
``catalog-correct`` checked the request keys and two types it remembered, in words of its own, and its answer
was declared nowhere. Its request is now ``input_catalog_correct``, held before the store is opened, so a
wrong request is refused by name and nothing is written. Its answer is ``output_catalog_correct``: what
changed and what would, table by table in ``output_catalog_correct_rows``.
"""

from __future__ import annotations

import pytest

from dbabrain.backup_restore import catalog_correct
from dbabrain.lib import shared_objects
from tests.backup_restore.test_a_catalog_correction_is_recorded_and_the_chain_still_holds import (  # noqa: F401
    _ask, _file_id, catalog)

GOOD = {"file_id": 1, "was": "FULL", "value": "EXP_DUMP", "reason": "an 8i export", "by": "operator"}


def _answer(record: dict) -> list:
    return shared_objects.check_record("output_catalog_correct", record, where="test", in_config=False)


@pytest.mark.parametrize("apply", [False, True], ids=["a dry run", "applied"])
def test_a_corrections_answer_holds_its_declaration(catalog, apply):  # noqa: F811
    answer = _ask(catalog, "f1.dmp", apply=apply)

    assert _answer(answer) == []
    assert answer["applied"] is apply and ("correction_id" in answer) is apply
    assert answer["rows"]["backup_files"] == 1


def test_a_request_that_holds_its_declaration_is_read():
    assert catalog_correct.refused(GOOD) == ""
    assert catalog_correct.refused({**GOOD, "column": "file_type", "apply": True}) == ""


@pytest.mark.parametrize("change, named", [
    ({"force": True}, "force"),
    ({"file_id": "1"}, "file_id"),
    ({"file_id": 0}, "file_id"),
    ({"apply": "yes"}, "apply"),
    ({"value": "FULLY"}, "value"),
    ({"column": "file_name"}, "column"),
    ({"reason": ""}, "reason"),
    ({"by": None}, "by"),
], ids=["an unknown key", "a number as text", "no such row", "a word for a boolean", "a type nobody knows",
        "a column a correction may not change", "no reason", "nobody"])
def test_a_request_that_breaks_its_declaration_is_refused_by_the_field(change, named):
    request = {key: value for key, value in {**GOOD, **change}.items() if value is not None}

    why = catalog_correct.refused(request)

    assert why.startswith(f"{named}:"), why


def test_a_refused_request_never_reaches_the_catalog(tmp_path):
    class _Untouchable:
        def correct_file(self, **_kwargs):
            pytest.fail("a refused request reached the catalog")

    answer = catalog_correct.run({**GOOD, "apply": "yes"}, _Untouchable(), command="catalog-correct",
                                 app_version="x")

    assert answer["success"] is False and "Nothing was written" in answer["error"]


def test_a_request_the_catalog_refuses_says_why(catalog):  # noqa: F811
    request = {**GOOD, "file_id": _file_id(catalog, "f0.dmp"), "was": "LOG"}

    answer = catalog_correct.run(request, catalog, command="catalog-correct", app_version="x")

    assert answer["success"] is False and "neither was" in answer["error"]
