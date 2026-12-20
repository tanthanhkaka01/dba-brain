"""Is the full a differential stands on lost? Decided from evidence, before the differential runs (2.5.0, item 2.2.0.5
S6, Q5).

The operator, 2026-12-17: *careful - the FULL may still be there and the DIFF not know it, and run a FULL again; if the
DIFF has established that the FULL is really lost, running FULL + DIFF is fine*. So one failed run never decides it. Two
records are read and held to each other, per database of the differential: the catalog's fulls, and the engine's own -
the base its next differential would be taken on (``sys.master_files.differential_base_lsn``, a full's checkpoint LSN)
and its newest full in ``msdb``. By the numbers only, never by time (2.5.0.1):

- ``whole`` - the engine's base is a full the catalog holds, proven, at its source or on the repository;
- ``lost`` - the base is a full the catalog knows and holds nowhere proven, or the engine has no base and neither
  record holds a full;
- ``unsure`` - anything else, said and nothing run for it: the instance not read, a full the catalog does not know
  (taken outside dbabrain, or by a run never recorded), a full still waiting for its hash, a full with no place.

A lost full is taken again first, by the server's own active full job that takes that database, narrowed to the
databases that lost theirs - each full a run of its own, with its own steps and messages - and then the differential.
Only SQL Server is asked: PostgreSQL's script and RMAN take a full by themselves where an incremental has no base.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from dbabrain.lib import backup_scope
from dbabrain.lib import chain_coordinates as coords
from dbabrain.lib.coerce import as_utc_datetime as _at
from dbabrain.lib.declared import declared

WHOLE, LOST, UNSURE = "whole", "lost", "unsure"

#: One row per database a differential can take - the backup script's own list: online, writable, not a system one.
BASES_SQL = (
    "SELECT d.name, "
    "(SELECT CONVERT(varchar(40), MAX(mf.differential_base_lsn)) FROM sys.master_files mf "
    "WHERE mf.database_id = d.database_id AND mf.type = 0), "
    "(SELECT TOP 1 CONVERT(varchar(40), bs.checkpoint_lsn) FROM msdb.dbo.backupset bs "
    "WHERE bs.database_name = d.name AND bs.type = 'D' AND bs.is_copy_only = 0 ORDER BY bs.backup_set_id DESC) "
    "FROM sys.databases d WHERE d.database_id > 4 AND d.state_desc = 'ONLINE' AND d.is_read_only = 0 ORDER BY d.name")


def asks(item: Any, backup_type: str | None) -> bool:
    """Whether ``item``'s run stands on a full this module can look for: a SQL Server differential, run as itself."""
    return (str(item.db_type or "").strip().lower() == "sqlserver" and item.level == "diff" and item.scope is not None
            and str(backup_type or "diff").strip().lower() == "diff")


def _proven(row: dict[str, Any]) -> bool:
    """A full a restore can still take: proven, and at its source or on the repository."""
    return (str(row["verdict"] or "") == "ok"
            and (row["state"] == "present" or str(row["offload_state"] or "") == "verified"))


def judge(base: Any, newest: Any, fulls: list[dict[str, Any]]) -> tuple[str, str]:
    """``(state, why)`` of one database: ``base`` the checkpoint LSN its next differential stands on, ``newest`` the
    one of msdb's newest full, ``fulls`` the catalog's fulls of it (``BackupCatalogStore.fulls_of``)."""
    base, newest = coords.as_int(base), coords.as_int(newest)
    known = {coords.as_int(row["chain_checkpoint"]): row for row in fulls if coords.as_int(row["chain_checkpoint"])}
    waiting = [row for row in fulls if row["verdict"] == "hash_failed" and row["state"] == "present"]
    unplaced = [row for row in fulls if _proven(row) and not coords.as_int(row["chain_checkpoint"])]
    if base and base in known and _proven(known[base]):
        return WHOLE, f"{known[base]['file_name']} is proven"
    if waiting:
        return UNSURE, f"{waiting[-1]['file_name']} still waits for its hash"
    if unplaced:
        return UNSURE, f"{unplaced[-1]['file_name']} is proven, and which full it is (its checkpoint LSN) is not known"
    if base:
        if base not in known:
            return UNSURE, (f"the engine's base is a full the catalog does not hold (checkpoint LSN {base}) - taken "
                            "outside dbabrain, or by a run never recorded")
        row = known[base]
        where = "; ".join(str(part) for part in (f"{row['verdict']}, {row['state']} at its source", row["pruned_by"]) if part)
        return LOST, f"the engine's base {row['file_name']} is held nowhere proven ({where})"
    if any(_proven(row) for row in fulls):
        return UNSURE, "the catalog holds a proven full, and the engine has no base for a differential"
    if newest and newest not in known:
        return UNSURE, f"msdb names a full the catalog does not hold (checkpoint LSN {newest})"
    return LOST, "neither the catalog nor msdb holds a full a differential can stand on"


@declared(answers="output_full_bases")
def read(item: Any, *, catalog: Any, data_dir: Any = None, secrets: dict[str, str] | None = None,
         run: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    """Every database of ``item``'s differential with the state of the full it stands on. Never raises: what could not
    be read is ``unsure``, with why."""
    from dbabrain.backup_restore import chain_coordinates as chain_reader

    named = list(item.scope.databases)
    try:
        if run is None:
            from dbabrain.transport import common_cli

            run = common_cli.run
        from dbabrain.lib.data_sources import request_fill

        answer = run("run-sql", {"connection": request_fill.sql_connection(item.server_id, data_dir=data_dir,
                                                                           secrets=secrets),
                                 "sql_text": BASES_SQL, "max_rows": 50000,
                                 "timeout_seconds": chain_reader.SQL_TIMEOUT_SECONDS, "connect_timeout_seconds": 15},
                     timeout_seconds=chain_reader.PROCESS_TIMEOUT_SECONDS)
        rows = [list(row.values()) if isinstance(row, dict) else list(row) for row in chain_reader.source_answer(answer)]
        fulls = catalog.fulls_of(server_id=item.server_id)
    except Exception as exc:  # noqa: BLE001 - a record not read decides nothing: the differential runs as before
        why = " ".join(f"not read - {type(exc).__name__}: {exc}".split())[:300]
        return {"databases": [{"database": name, "state": UNSURE, "why": why} for name in named or ["(every database)"]]}
    engine = {str(name).casefold(): (str(name), base, newest) for name, base, newest in rows}
    held: dict[str, list[dict[str, Any]]] = {}
    for row in fulls:
        held.setdefault(str(row["database_name"]).casefold(), []).append(row)
    answered = []
    for name in named or [found[0] for found in engine.values()]:
        if name.casefold() not in engine:
            state, why = UNSURE, "the instance has no such online, writable database"
        else:
            own, base, newest = engine[name.casefold()]
            state, why = judge(base, newest, held.get(own.casefold(), []))
        answered.append({"database": name, "state": state, "why": why})
    return {"databases": answered}


def fulls_to_take(item: Any, bases: dict[str, Any], *, jobs: Any, last_started: Callable[[Any], Any],
                  now: datetime | None = None) -> tuple[list[Any], list[str]]:
    """``(jobs, said)``: the full jobs to run before ``item``, each narrowed to the databases whose full is lost, and a
    line per database whose full is not taken though it is not ``whole``. ``last_started(job)``: when that job last
    started - one that did within its own ``retry_interval`` is not run again by every retry of the differential."""
    now = now or datetime.now(timezone.utc)
    wanted: dict[str, tuple[Any, list[str]]] = {}
    said = []
    for one in bases["databases"]:
        name = one["database"]
        if one["state"] == UNSURE:
            said.append(f"⚠ the full of {name} is not established: {one['why']} - no full is run for it")
        if one["state"] != LOST:
            continue
        job = next((job for job in jobs if job.active and job.level == "full" and job.server_id == item.server_id
                    and str(job.db_type).lower() == "sqlserver" and job.scope is not None
                    and (job.scope.all_databases
                         or name.casefold() in {own.casefold() for own in job.scope.databases})), None)
        if job is None:
            said.append(f"❌ the full of {name} is lost: {one['why']} - no active full job of {item.server_id} takes it")
            continue
        started, pause = _at(last_started(job)), int(job.time_window.retry_interval or 0)
        if started is not None and now < started + timedelta(seconds=pause):
            said.append(f"❌ the full of {name} is lost: {one['why']} - {job.label} ran at {started:%Y-%m-%dT%H:%M:%SZ}, "
                        f"and is tried again {pause} s after it")
            continue
        wanted.setdefault(job.label, (job, []))[1].append(name)
    return ([dataclasses.replace(job, scope=backup_scope.BackupScope(databases=tuple(names), all_databases=False))
             for job, names in wanted.values()], said)


def why_taken(item: Any, full: Any, bases: dict[str, Any]) -> list[str]:
    """What a full taken for ``item`` says at its step 1: for whom, and the evidence per database."""
    names = set(full.scope.databases)
    return [f"⚠ taken now for {item.label}, whose full is lost",
            *(f"- {one['database']}: {one['why']}" for one in bases["databases"] if one["database"] in names)]
