"""What kind of test a file is - read from what the tree already says, never written by hand on a test.

The operator, 2026-12-09: the suite had no split by unit, by case or by anything else - 765 files in one folder, the
guards known only from a list kept in CLAUDE.md. Folders now split it by component (``tests/<package>/``, the tree's
own guards in ``tests/tree/``); this splits it by kind, as a pytest marker each file gets at collection
(``tests/conftest.py``), so ``pytest -m guard`` runs exactly the guards a commit must not trip:

* ``guard`` - a file ``docs/rules.md`` names as the guard of a rule;
* ``contract`` - a file holding a shape others rely on: a JSON contract, a response shape, the reference a request is
  checked against (by its name);
* ``case`` - a file written for one concrete case: its docstring names the ORD, the Claude bench, a G-item of a
  release sheet, or the incident it came from;
* ``unit`` - every other file: a module's behaviour.

The first that applies wins, so a file is of exactly one kind; ``tests/tree/test_every_test_file_has_one_kind.py``
holds that, and that no file marks a kind itself.
"""

from __future__ import annotations

import ast
import re
from functools import lru_cache
from pathlib import Path

KINDS = ("guard", "contract", "case", "unit")
ROOT = Path(__file__).resolve().parents[1]
CONTRACT_NAME = re.compile(r"contract|shape$|the_reference|(?<!one)_reference$|reference_accepts")
CASE_DOCSTRING = re.compile(r"\bORD \d+|\bClaude bench\b|\bG-\d\d\b|\bincident\b", re.IGNORECASE)


@lru_cache(maxsize=1)
def guards() -> frozenset[str]:
    """The file names ``docs/rules.md`` gives as guards - by name, wherever the file sits."""
    text = (ROOT / "docs" / "rules.md").read_text(encoding="utf-8")
    return frozenset(re.findall(r"tests/(?:[a-z_]+/)?(test_[a-z0-9_]+\.py)", text))


def docstring(path: Path) -> str:
    try:
        return ast.get_docstring(ast.parse(path.read_text(encoding="utf-8"))) or ""
    except (SyntaxError, UnicodeDecodeError):
        return ""


def kind_of(path: Path) -> str:
    path = Path(path)
    if path.name in guards():
        return "guard"
    if CONTRACT_NAME.search(path.stem):
        return "contract"
    if CASE_DOCSTRING.search(docstring(path)):
        return "case"
    return "unit"
