"""What an Oracle instance and its database are, asked so the answer cannot be misread (2.2, 1.615).

A restore step used to judge RMAN by its text: a duplicate was done when "Finished Duplicate Db" was printed,
which a localised NLS_LANG hides and which says nothing of the database it left. The step now asks the
instance itself, after each step, for two JSON objects declared in shared_config_objects.json -
``output_oracle_instance_state`` (v$instance) and ``output_oracle_database_state`` (v$database) - and judges
the state they report.

The objects are built by concatenation, not JSON_OBJECT: that needs 12.2, and the labs include 11g. Every
value concatenated is one of Oracle's own words or a number (open_mode, status, database_role, the name of
the database, its DBID), none of which can hold a quote. In NOMOUNT v$database cannot be read: that line
is an error, and the database object is ``None``.
"""
from __future__ import annotations

from typing import Any

from dbabrain.lib import shared_objects

INSTANCE = "output_oracle_instance_state"
DATABASE = "output_oracle_database_state"

#: Each object's fields, in order, and the column of its view that answers each. Written out by name so the
#: SQL is built from the declared fields, not a string that hides them.
INSTANCE_FIELDS = (("instance_name", "instance_name"), ("status", "status"))
DATABASE_FIELDS = (("name", "name"), ("open_mode", "open_mode"), ("database_role", "database_role"), ("dbid", "dbid"))
_NUMBERS = {"dbid"}


def _object_sql(fields: tuple[tuple[str, str], ...], view: str) -> str:
    parts = []
    for index, (field, column) in enumerate(fields):
        opening = "{" if index == 0 else ","
        value = column if field in _NUMBERS else f"'\"' || {column} || '\"'"
        parts.append(f"'{opening}\"{field}\":' || {value}")
    return "select " + " || ".join(parts) + f" || '}}' from {view};"


SCRIPT = ("set heading off feedback off pagesize 0 linesize 400 trimspool on\n"
          + _object_sql(INSTANCE_FIELDS, "v$instance") + "\n"
          + _object_sql(DATABASE_FIELDS, "v$database") + "\n"
          + "exit;\n")



def read(output: str) -> dict[str, Any]:
    """``{"instance": <INSTANCE object> | None, "database": <DATABASE object> | None}`` from sqlplus's output:
    each the first line that matches its declaration, returned as built."""
    found: dict[str, Any] = {}
    for key, name in (("instance", INSTANCE), ("database", DATABASE)):
        answers = shared_objects.declared_lines(name, output, where="sqlplus's answer", reference=shared_objects.loaded_once())
        found[key] = answers[0] if answers else None
    return found
