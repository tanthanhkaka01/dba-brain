"""Whether a PostgreSQL cluster has left recovery, asked so its answer cannot be misread (2.2, 1.614).

A bare ``f`` / ``t`` used to be read off psql's output. On 2026-12-15 the worker's store restored onto Ubuntu
24.04 warned on every connection of a collation version mismatch (glibc 2.41 -> 2.39); the warning came
before the answer, the restore step read "WARNING: ... f" as not ended, and two restores whose recovery had
ended waited their full 1800 s and failed (restore runs 20810 and 20912). The same output, read by the
verification, would have called a cluster still in recovery ACCEPTING.

The query now answers one JSON object - booleans, not letters - and the reader takes the line that parses as
that object, nothing else. It is still asked with psql on the host: a cluster just restored carries the
source's roles and passwords, so only the local ``postgres`` login reaches it.
"""
from __future__ import annotations

import json
from typing import Any

from dbabrain.lib import shared_objects

#: The object this module answers, declared in shared_config_objects.json - its fields and their types are
#: read from there, not restated here.
OBJECT = "output_postgresql_recovery"

# pg_is_wal_replay_paused() raises once recovery has ended, so it is asked only while recovering.
SQL = ("select json_build_object('in_recovery', pg_is_in_recovery(), "
       "'replay_paused', case when pg_is_in_recovery() then pg_is_wal_replay_paused() else false end, "
       "'databases', (select count(*) from pg_database))")



def problems(answer: Any) -> list[dict[str, str]]:
    """What in ``answer`` does not match its declaration (``OBJECT``) - empty when it matches."""
    return shared_objects.check_record(OBJECT, answer, where="psql's answer", in_config=False,
                                       reference=shared_objects.loaded_once())


def read(output: str) -> dict[str, Any] | None:
    """The query's object from psql's output - the line that parses as JSON and matches ``OBJECT`` - or ``None``
    when no line does. Returned as the server built it, its types untouched."""
    for line in reversed((output or "").splitlines()):
        try:
            answer = json.loads(line.strip())
        except ValueError:
            continue
        if isinstance(answer, dict) and not problems(answer):
            return answer
    return None


def server_warning(text: str) -> str | None:
    """What the server warned of on connecting, kept beside the answer: not a failure, but a drill must say it
    (indexes on text built under another collation may order differently until rebuilt)."""
    said = " ".join((text or "").split())
    return said[:400] if "WARNING" in said else None


def answered(result: dict[str, Any]) -> dict[str, Any] | None:
    """The query's object from one psql run, with the server's warning (``None`` when there was none) - as
    the server answered it, never turned into a word. ``None`` when the run gave no such object."""
    answer = read(result.get("stdout") or "")
    if answer is None:
        return None
    return {**answer, "server_warning": server_warning(result.get("stderr") or "")}


def unread(result: dict[str, Any]) -> str:
    """What a run that gave no object said instead, for the error that names it."""
    return " ".join(((result.get("stderr") or "") + " " + (result.get("stdout") or "")).split())[-300:]
