"""A statement of the store never says ``? IS NULL``.

PostgreSQL types a parameter by what it is compared with. ``? IS NULL`` compares it with nothing, so the server
refuses the whole statement: *could not determine data type of parameter $4* (42P18). SQLite takes it, and so do
the tests that run on it: the sizes of earlier backups were asked for that way, the refusal was swallowed by the
caller, and since that check exists no backup's size was ever compared on a PostgreSQL store. The value is known
where the statement is written, so the condition is left out there instead.
"""

from __future__ import annotations

import re
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2] / "dbabrain"
UNTYPED = re.compile(r"(?<![\w)\]\"'(])\?\s+IS\s+(?:NOT\s+)?NULL|\(\s*\?\s+IS\s+(?:NOT\s+)?NULL", re.IGNORECASE)


def test_no_statement_of_dbabrain_tests_a_bare_parameter_for_null():
    said = [f"{path.relative_to(PACKAGE).as_posix()}:{number}"
            for path in sorted(PACKAGE.rglob("*.py"))
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
            if UNTYPED.search(line.split("#", 1)[0])]
    assert not said, f"PostgreSQL refuses a statement that says `? IS NULL`: {said}"


def test_the_pattern_sees_the_statement_that_was_refused():
    assert UNTYPED.search("AND (? IS NULL OR backup_run_id < ?)") and UNTYPED.search("WHERE ? IS NOT NULL")
    assert not UNTYPED.search("AND (backup_run_id IS NULL OR backup_run_id < ?)")
