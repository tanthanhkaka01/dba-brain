"""Every test file sits in the folder of one component and is of one kind.

The operator, 2026-12-09: *765 test files in one folder is too many* - and the suite had no split by unit, by case or
by anything else. Two splits, each held here:

* **by component** - ``tests/<package>/`` for each package of ``dbabrain`` a file tests, ``tests/tree/`` for the guards
  of the tree as a whole (docs, export, layers, names). A file at ``tests/`` itself, or a folder no package is named
  by, would be the one folder again, one file at a time;
* **by kind** - ``guard``, ``contract``, ``case`` or ``unit``, read by ``tests/kinds.py`` from what the tree already
  says (``docs/rules.md``, the file's name, its docstring) and put on every test as a marker at collection. A kind
  written on a test by hand would be a second place to keep in step, so none is.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import kinds

ROOT = Path(__file__).resolve().parents[2]
TESTS = ROOT / "tests"
FILES = sorted(TESTS.rglob("test_*.py"))
PACKAGES = {path.name for path in (ROOT / "dbabrain").iterdir() if (path / "__init__.py").is_file()}


def test_no_test_file_sits_in_the_tests_folder_itself():
    assert [path.name for path in TESTS.glob("test_*.py")] == []


def test_every_folder_of_tests_is_a_package_of_dbabrain_or_the_tree():
    folders = {path.parent.relative_to(TESTS).as_posix() for path in FILES}
    assert folders <= PACKAGES | {"tree"}, folders - PACKAGES - {"tree"}


def test_every_test_file_is_of_exactly_one_kind():
    for path in FILES:
        assert kinds.kind_of(path) in kinds.KINDS, path


def test_every_guard_docs_rules_names_exists_and_is_a_guard():
    found = {path.name: path for path in FILES}
    assert kinds.guards() and kinds.guards() <= set(found), sorted(kinds.guards() - set(found))
    assert all(kinds.kind_of(found[name]) == "guard" for name in kinds.guards())


def test_no_test_file_writes_a_kind_on_itself():
    written = re.compile(r"pytest\.mark\.(" + "|".join(kinds.KINDS) + r")\b")
    assert [path.name for path in FILES if written.search(path.read_text(encoding="utf-8"))] == []


def test_each_kind_selects_its_files_and_the_four_cover_the_suite():
    """``-m guard`` collects a guard's tests and no unit's - the marker reaches the tests, not only this module."""
    guard = next(path for path in FILES if kinds.kind_of(path) == "guard")
    unit = next(path for path in FILES if kinds.kind_of(path) == "unit")
    run = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-m", "guard", str(guard), str(unit)],
                         cwd=ROOT, capture_output=True, text=True, timeout=300)
    listed = {line.split("::")[0] for line in run.stdout.splitlines() if "::" in line}
    assert listed == {guard.relative_to(ROOT).as_posix()}, run.stdout[-2000:]
