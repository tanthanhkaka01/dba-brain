"""A run correction's request and answer are the declared objects (2.5.0, 2.2.0.11 / 2.2.0.13).

The operator, 2026-12-15: *JSON in, JSON out, declared in the shared config - every function, every step*.
``catalog-correct-run`` takes ``input_catalog_correct_run``, held before the store is opened, so a wrong request is
refused by the field it breaks and nothing is written; it answers ``output_catalog_correct_run`` - the value the row
held, the one it holds, and what in the store proves it.
"""

from __future__ import annotations

import pytest

from dbabrain.backup_restore import catalog_correct_run
from dbabrain.lib import shared_objects
from tests.db.test_a_run_record_is_corrected_only_where_the_store_proves_it import (  # noqa: F401
    _restore_21577, stores)

GOOD = {"table": "restore_runs", "run_id": 21577, "column": "phase", "value": "done",
        "reason": "refused by a declaration fixed since", "by": "operator"}


def _answer(record: dict) -> list:
    return shared_objects.check_record("output_catalog_correct_run", record, where="test", in_config=False)


@pytest.mark.parametrize("apply", [False, True], ids=["a dry run", "applied"])
def test_a_run_corrections_answer_holds_its_declaration(stores, apply):  # noqa: F811
    _store, catalog = stores
    run_id, _file = _restore_21577(catalog)

    answer = catalog_correct_run.run({**GOOD, "run_id": run_id, "apply": apply}, catalog,
                                     command="catalog-correct-run", app_version="x")

    assert answer["success"] is True, answer
    assert _answer(answer["data"]) == []
    assert answer["data"]["applied"] is apply and ("correction_id" in answer["data"]) is apply


def test_a_request_that_holds_its_declaration_is_read():
    assert catalog_correct_run.refused(GOOD) == ""
    assert catalog_correct_run.refused({**GOOD, "table": "backup_runs", "column": "ended_at",
                                        "value": "2026-12-16T12:01:02Z", "apply": True}) == ""


@pytest.mark.parametrize("change, named", [
    ({"force": True}, "force"),
    ({"run_id": "21577"}, "run_id"),
    ({"run_id": 0}, "run_id"),
    ({"apply": "yes"}, "apply"),
    ({"table": "copy_attempts"}, "table"),
    ({"column": "error_text"}, "column"),
    ({"value": ""}, "value"),
    ({"reason": ""}, "reason"),
    ({"by": None}, "by"),
], ids=["an unknown key", "a number as text", "no such row", "a word for a boolean", "a table it does not correct",
        "a column it does not correct", "no value", "no reason", "nobody"])
def test_a_request_that_breaks_its_declaration_is_refused_by_the_field(change, named):
    request = {key: value for key, value in {**GOOD, **change}.items() if value is not None}

    why = catalog_correct_run.refused(request)

    assert why.startswith(f"{named}:"), why


def test_a_refused_request_never_reaches_the_catalog():
    class _Untouchable:
        def correct_run(self, **_kwargs):
            pytest.fail("a refused request reached the catalog")

    answer = catalog_correct_run.run({**GOOD, "apply": "yes"}, _Untouchable(), command="catalog-correct-run",
                                     app_version="x")

    assert answer["success"] is False and "Nothing was written" in answer["error"]


def test_a_run_the_catalog_refuses_says_why(stores):  # noqa: F811
    _store, catalog = stores
    run_id, _file = _restore_21577(catalog, databases_failed=1)

    answer = catalog_correct_run.run({**GOOD, "run_id": run_id, "apply": True}, catalog,
                                     command="catalog-correct-run", app_version="x")

    assert answer["success"] is False and "databases_failed 1" in answer["error"]
