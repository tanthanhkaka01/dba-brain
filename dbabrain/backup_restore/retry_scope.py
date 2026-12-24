"""What a failed backup run's retry leaves out: the databases that already have their backup of this round.

A run takes every database its job names and ends failed when one of them could not be backed up. Its retry took them all
again, at every ``retry_interval``, until somebody mended the one. Here each database follows the job's own schedule: it
is due again ``repeat_interval`` after the start of the run that backed it up. So a retry takes the one that failed,
says it again when it fails again, and leaves out the others until they are due - for a full, a differential and a log
alike.

A backup counts only when it is proven, by its checksum and by its engine, and still held where a restore reads it. The
script is handed the names (:data:`TAKEN_ENV`) and leaves them out of the list it makes itself. An engine whose backup is
the whole cluster or instance has no part to leave out: what failed there is the one backup, and it is taken again.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from dbabrain.backup_restore import schedule
from dbabrain.lib.backup_scope import WHOLE_INSTANCE_ENGINES
from dbabrain.lib.coerce import as_utc_datetime, utc_text
from dbabrain.lib.declared import declared
from dbabrain.lib.time_window import ERROR_STATUSES, RUN_ONCE

#: The script's input: the names left out, one a line - a comma may stand in a name, and a line break in none it takes.
TAKEN_ENV = "MSSQL_TAKEN_ALREADY"


@declared(answers="output_backup_left_out")
def read(item: Any, *, last_run: Any, catalog: Any, started_at: str) -> dict[str, Any]:
    """The databases ``item``'s run leaves out, each with the run that backed it up, and the moment the next run is
    counted from. ``last_run``: the job's run before this one, or None for a run that is no retry - one a person
    started, or one of a level its caller named, takes what it was asked for. Nothing is left out after a run that did
    not fail."""
    nothing: dict[str, Any] = {"databases": [], "counted_from": None}
    if last_run is None or str(last_run["status"] or "").strip().lower() not in ERROR_STATUSES \
            or str(item.db_type or "").strip().lower() in WHOLE_INSTANCE_ENGINES:
        return nothing
    now = as_utc_datetime(started_at)
    repeat = item.time_window.repeat_interval
    since = (datetime(1970, 1, 1, tzinfo=timezone.utc) if repeat == RUN_ONCE
             else now - timedelta(seconds=int(schedule.DEFAULT_REPEAT_SECONDS if repeat is None else repeat)))
    named = item.scope.databases if item.scope is not None else ()
    newest: dict[str, dict[str, Any]] = {}
    for row in catalog.databases_taken(backup_id=item.backup_id, file_type=str(item.level).upper(), since=utc_text(since)):
        began = as_utc_datetime(row["started_at"])
        if named and row["database_name"] not in named:
            continue  # taken off the job since: it is no part of this run
        if not schedule.due_after(item.time_window, began, now=now):
            newest[str(row["database_name"])] = {"database": str(row["database_name"]),
                                                 "backup_run_id": int(row["backup_run_id"]), "started_at": utc_text(began)}
    if not newest:
        return nothing
    left_out = [newest[name] for name in sorted(newest)]
    return {"databases": left_out, "counted_from": min(one["started_at"] for one in left_out)}


def script_env(left_out: dict[str, Any]) -> dict[str, str]:
    """What the script is handed - nothing at all when no database is left out: it refuses an empty value."""
    return {TAKEN_ENV: "\n".join(one["database"] for one in left_out["databases"])} if left_out["databases"] else {}


def said(left_out: dict[str, Any]) -> str:
    """The line the run says it by."""
    names = [f"{one['database']} (run {one['backup_run_id']})" for one in left_out["databases"]]
    more = f" and {len(names) - 5} more" if len(names) > 5 else ""
    return f"retry of a failed run - backed up already, not taken again: {', '.join(names[:5])}{more}"
