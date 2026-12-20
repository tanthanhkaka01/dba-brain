"""No list of a backup's or a restore's steps is written in code: its steps are the rows of its kind's list in the
store (rule R60; 2.5.0, item 2.2.0.5).

Until 2.5.0 a restore's eleven steps lived three times over - ``STEP_TITLES`` in ``restore_messages``, the numbers
``_RestoreSay`` said them under, and ``DRY_RUN_STEPS`` / ``IMPORT_DRY_RUN_STEPS`` a dry run listed - and the store's
list since S1 would have been a fourth. A copy drifts: the Oracle import's dry run listed RMAN DUPLICATE and
VALIDATE (the first live drill, 2026-12-09), steps that run did not take. Each step is now named and numbered by its
row, and this guard fails on a new copy: a constant that names one of the old lists, or a message that starts with a
step's number and title (``"5. Restore FULL"``, ``f"8. Check {...}"``) - a number the row gives.

A backup's ten steps were written the same way - ``plan_line`` listed them as ``2-3 backup, 4-5 copy, ... 10 done``
for every level, and each message started with its number - so a DIFF or a LOG, whose kind holds two or three
recover steps more, could not have been said by them. S5 moved them onto the store, and the debt this guard named
for them until then is paid.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "dbabrain" / "backup_restore"

#: The names the lists had: none may come back.
GONE = ("STEP_TITLES", "DRY_RUN_STEPS", "IMPORT_DRY_RUN_STEPS", "step_title", "_dry_run_steps", "_with_metadata_steps",
        "plan_line")
#: ``5. Restore``, ``7.2 Restore``, ``11. Restore process`` - a step's number, then its title.
NUMBERED = re.compile(r"^\s*\d{1,2}(\.\d{1,2})?\.?\s+[A-Z][a-z]")


def _modules() -> list[Path]:
    return sorted(APP.glob("*.py"))


def _found(path: Path) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        name = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else \
            node.name if isinstance(node, (ast.FunctionDef, ast.ClassDef)) else None
        if name in GONE:
            found.append(f"{path.name}:{node.lineno} {name}")
        head = node.values[0] if isinstance(node, ast.JoinedStr) and node.values else node
        if isinstance(head, ast.Constant) and isinstance(head.value, str) and NUMBERED.match(head.value):
            found.append(f"{path.name}:{node.lineno} {head.value[:40]!r}")
    return found


def test_the_guard_reads_the_backups_and_the_restores_modules():
    """A rename that left it scanning nothing would pass it."""
    names = {path.name for path in _modules()}
    assert {"restore_flow.py", "restore_messages.py", "restore_by_id.py", "workflow.py", "backup_flow.py",
            "backup_messages.py"} <= names


def test_no_backup_or_restore_step_is_numbered_or_listed_in_code():
    found = [item for path in _modules() for item in _found(path)]

    assert found == [], "a step's number and title are its row's - read them from the kind's list: " + "; ".join(found)

