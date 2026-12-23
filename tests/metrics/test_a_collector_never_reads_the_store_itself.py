"""No file under `metrics/collectors` opens the runtime store: what a metric needs of it is handed to it.

The operator, 2026-12-22: *a metric does not read the store; one that needs stored rows does it the way the interval
metrics do*. It declares `store_reads` in `metric_definitions.json`, the engine reads once and hands the rows over in
`DBABRAIN_STORE_READS`, and the metric's own file grades what it was handed. A collector that opened the store itself
would need the store's password wherever it runs, read it once per target, and could not be run by hand from a JSON
file - which is how each of them is tested. So a collector imports `dbabrain.lib` and nothing else of dbabrain, and
its code names no table of the store.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from dbabrain.db import store_schema

COLLECTORS = Path(__file__).resolve().parents[2] / "dbabrain" / "metrics" / "collectors"
FILES = sorted(path for path in COLLECTORS.rglob("*.py"))
#: Words of the runtime store: its tables, as the schema creates them.
TABLES = {"metric_results", "metric_runs", "backup_runs", "backup_files", "job_runs", "reports"}
#: ``store_reads`` answers name where they came from; those are the words of the hand-over, not a query.
_SQL = ("select ", "insert ", "update ", "delete ")


def _imports(tree: ast.AST) -> set[str]:
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def test_there_are_collectors_to_hold():
    assert len(FILES) > 10 and any("graders" in path.parts for path in FILES)
    assert TABLES - {"reports"} <= set(_schema_words()), "the names below are the store's tables"


def _schema_words() -> set[str]:
    text = "".join(path.read_text(encoding="utf-8")
                   for path in Path(store_schema.__file__).parent.glob("*.py"))
    return {word for word in TABLES if word in text}


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.relative_to(COLLECTORS).as_posix())
def test_a_collector_imports_only_the_shared_rules_and_queries_no_store_table(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    ours = {name for name in _imports(tree) if name.split(".")[0] == "dbabrain"}
    assert {name for name in ours if not name.startswith("dbabrain.lib")} == set()
    queries = [node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)
               and node.value.lower().lstrip().startswith(_SQL)]
    assert [text for text in queries if any(f" {table}" in text for table in TABLES)] == []
