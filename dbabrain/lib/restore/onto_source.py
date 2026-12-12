"""A restore onto its source instance itself, under new names - stated, and held (1.510, G-03).

ORD 504 (2026-12-05): APP-DB lost rows in SALESDB_STG, and what the requester needed was the database as it
was at 09:25, beside the live one on the same instance, under another name - restored by hand, because
every restore whose target is the source instance was refused ("would overwrite production"). The operator,
2026-12-08: allow it **only when the entry states it**, with guards. ``restore_onto_source: true`` says so;
then, all of it before a file is copied:

* SQL Server only - it lands database by database. PostgreSQL and Oracle lay a whole instance down: onto the
  source that is the production instance replaced;
* ``overwrite_existing`` false - nothing on the source instance is ever replaced by this restore;
* every database named, with the name it lands under (``database_mappings``) - not ``restore_all_databases``,
  whose names are the source's own;
* no landing name is a name the entry restores from (case aside: SQL Server compares names without case on
  the usual collations);
* no landing name is on the instance now, in any state - read from the instance before the copy.

Without the field (``false``, what every entry ran on) the source instance stays refused as before; with it
on an entry whose target is another instance, the entry says something untrue and is refused too.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

FIELD = "restore_onto_source"

#: The state ``verify-restore`` answers for a name the instance does not hold.
ABSENT = "ABSENT"


def refusal(*, label: str, db_type: str, overwrite_existing: bool, landing: Any) -> str:
    """Why an entry stating ``restore_onto_source: true`` may not run onto its source instance; "" when it may
    - as far as the entry itself says (the instance's own names are :func:`taken`'s)."""
    engine = str(db_type or "").strip().lower()
    if engine != "sqlserver":
        return (f"{label}: {FIELD} is true, and a {engine or 'non-SQL Server'} restore lays the whole instance down - "
                "onto the source that replaces production. Only SQL Server lands database by database.")
    if overwrite_existing:
        return (f"{label}: {FIELD} is true with overwrite_existing true - a restore onto the source instance never "
                "replaces anything there. State overwrite_existing: false.")
    if landing is None or getattr(landing, "all_databases", False) or not getattr(landing, "names", ()):
        return (f"{label}: {FIELD} is true - name each database and the name it lands under in database_mappings "
                "(restore_all_databases lands every database under its source name, the live one).")
    sources = {str(source).lower() for source, _lands in landing.names}
    same = sorted({lands for _source, lands in landing.names if str(lands).lower() in sources})
    if same:
        return (f"{label}: {FIELD} is true and {', '.join(same)} would land under a name the restore reads from - "
                "on the source instance that is the live database. Give each a new name in database_mappings.")
    return ""


def taken(names: Iterable[str], states: Mapping[str, str]) -> list[str]:
    """The landing names the source instance holds now, in any state - ``states`` keyed by lower-cased name as
    ``verify-restore`` answered. A name it did not answer for is taken: unread is never free."""
    found = {str(key).lower(): str(value or "") for key, value in states.items()}
    return [name for name in names if found.get(str(name).lower(), "") != ABSENT]
