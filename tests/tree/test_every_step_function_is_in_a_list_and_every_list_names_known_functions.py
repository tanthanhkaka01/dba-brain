"""Every step function the code holds is in a list, and every list names a function the code holds (rule R60).

A backup's or a restore's steps are named and ordered by the store (``dbabrain.db.flow_steps``) and done by the
code's registry (``dbabrain.backup_restore.steps.STEP_FUNCTIONS``). The two are written in different places by
different hands: a kind's list edited by ``db flow-steps set``, a function added or removed in a version. Each must
name only what the other holds - a list naming a function the code does not have would refuse every run of its
kind at step 0, and a function no list names is code no run reaches. The reference's enum
(``flow_step.step_function``) is the one vocabulary both are checked against, so ``db flow-steps`` can refuse a
function the code does not hold without importing the app.
"""

from __future__ import annotations

from dbabrain.backup_restore import steps as S
from dbabrain.db import flow_steps as FS

SEED = FS.read_seed()


def test_the_registry_holds_exactly_the_functions_the_reference_declares():
    assert sorted(S.STEP_FUNCTIONS) == sorted(FS.allowed("flow_step", "step_function"))


def test_every_function_of_the_registry_is_named_by_a_step_of_the_seed():
    named = {step["step_function"] for step in SEED["steps"]}

    assert sorted(set(S.STEP_FUNCTIONS) - named) == []


def test_every_step_of_the_seed_names_a_function_of_the_registry():
    unknown = sorted(f"{step['code']}: {step['step_function']}" for step in SEED["steps"]
                     if step["step_function"] not in S.STEP_FUNCTIONS)

    assert unknown == []


def test_every_step_of_the_seed_is_in_a_kinds_list():
    listed = {item["step"] for kind in SEED["kinds"] for item in kind["steps"]}

    assert sorted({step["code"] for step in SEED["steps"]} - listed) == []


def test_every_function_has_a_declared_plan_form():
    undeclared = sorted(name for name, held in S.STEP_FUNCTIONS.items()
                        if getattr(held.plan, "__declared__", {}).get("answers") != S.PLAN_ANSWER)

    assert undeclared == []
