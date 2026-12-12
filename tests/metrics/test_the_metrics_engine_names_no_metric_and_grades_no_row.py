"""The metrics engine runs metrics; what one metric means lives in that metric's own file (R58).

Until 2.1.0 the engine held pieces of six metrics: the change alert of two inventory metrics, a restart
told once, the clocks, SYSTEM_CPU_MEMORY's memory re-grade, POSTGRES_REPLICATION's lag, INSTANCE_STATUS
run first. Each was a line in ``metrics/collector.py`` that a reader of the metric's file could not see,
and that a new engine variant or a second node had to find to behave the same (plan 20261211, section
6). Since 2.1.0 a metric's logic is its file - a store metric when it needs earlier reads, a grader
file when it is graded against what this node measured around it (the clocks) - and its place in a
batch is a catalog flag (``gates_the_batch``).

This holds the engine to it: ``collector.py`` names no metric of the catalog, and sets no row's
status. The two lists below held what was left, each with the plan row it waited for; they only
shrink, and since 2026-12-11 both are empty - the clocks went to their grader (row 3), the replica
count into POSTGRES_REPLICATION's SQL (row 5). An entry whose code or function is gone fails until it
is deleted here.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ENGINE = REPO / "dbabrain" / "metrics" / "collector.py"
CATALOG = REPO / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"

#: Metric codes the engine still names, each with the row of plan 20261211 section 6a it waits for.
#: Written 2026-12-11 with OS_CLOCK (row 3) and POSTGRES_REPLICATION (row 5); empty the same day. Never widened.
NAMED_METRICS: dict[str, str] = {}

#: Functions of the engine that still set a row's status, with the same rows: _clock_rows (row 3) and
#: _apply_postgresql_collection_policy (row 5) until 2026-12-11. Never widened.
GRADING_FUNCTIONS: dict[str, str] = {}


def _tree() -> ast.Module:
    return ast.parse(ENGINE.read_text(encoding="utf-8"))


def _catalog_codes() -> set[str]:
    document = json.loads(CATALOG.read_text(encoding="utf-8"))
    return {str(item["metric_code"]) for item in document["metrics"]}


def _names_in_strings(tree: ast.Module, codes: set[str]) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in codes:
            found.add(node.value)
    return found


def _functions_that_grade(tree: ast.Module) -> set[str]:
    """Functions with ``<row>["status"] = ...`` or a call of a ``grade`` function in their own body."""
    grading: set[str] = set()
    for function in ast.walk(tree):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for node in ast.walk(function):
            if isinstance(node, ast.Assign) and any(
                    isinstance(target, ast.Subscript) and isinstance(target.slice, ast.Constant)
                    and target.slice.value == "status" for target in node.targets):
                grading.add(function.name)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "grade":
                grading.add(function.name)
    return grading


def test_the_engine_names_no_metric_of_the_catalog_but_the_listed_ones():
    named = _names_in_strings(_tree(), _catalog_codes())
    assert named <= set(NAMED_METRICS), (
        f"metrics/collector.py names {sorted(named - set(NAMED_METRICS))}: a metric's logic goes into its "
        "own file (a store metric when it needs earlier reads), its place in a batch into the catalog (R58)")


def test_the_engine_sets_no_row_status_outside_the_listed_functions():
    grading = _functions_that_grade(_tree())
    assert grading <= set(GRADING_FUNCTIONS), (
        f"metrics/collector.py grades rows in {sorted(grading - set(GRADING_FUNCTIONS))}: the collector file "
        "grades its own rows (R58)")


def test_every_exception_listed_is_still_there_so_the_list_only_shrinks():
    tree = _tree()
    assert set(NAMED_METRICS) <= _names_in_strings(tree, _catalog_codes()), "an exception moved - delete it here"
    assert set(GRADING_FUNCTIONS) <= _functions_that_grade(tree), "an exception moved - delete it here"
