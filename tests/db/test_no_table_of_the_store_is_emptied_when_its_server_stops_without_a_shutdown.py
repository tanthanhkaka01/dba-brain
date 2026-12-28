"""No table of dbabrain's store is UNLOGGED: PostgreSQL empties such a table when its server ends without a shutdown.

The incident of 2026-12-26: the host of the store hung and was reset. What dbabrain had committed was all there; 55 tables of another
application on the same server, made UNLOGGED for speed, came back empty. A metric's history or a backup's catalog has nowhere to be loaded
from again.
"""

from __future__ import annotations

import re
from pathlib import Path

import dbabrain

PACKAGE = Path(dbabrain.__file__).parent
MADE = re.compile(r"\b(?:CREATE|SET)\s+UNLOGGED\b", re.IGNORECASE)


def test_nothing_that_makes_the_store_makes_an_unlogged_table():
    files = [path for path in (PACKAGE / "db").rglob("*") if path.suffix in (".py", ".sql")]
    assert any("CREATE TABLE" in path.read_text(encoding="utf-8") for path in files), "the store's tables are made in these files"
    assert not [path.name for path in files if MADE.search(path.read_text(encoding="utf-8"))]
