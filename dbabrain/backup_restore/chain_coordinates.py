"""A catalogued file's chain coordinates, read from its source (2.1.0, 1.570).

The operator, 2026-12-11: *store first_lsn, last_lsn, checkpoint_lsn, database_backup_lsn, differential_base_lsn
when a backup file is catalogued, and compute the log chain by LSN instead of by date; for PostgreSQL and Oracle
too*. What each column means per engine, and the rules a chain is read by: :mod:`dbabrain.lib.chain_coordinates`.

Where each comes from:

* **PostgreSQL** - a WAL segment's are its name and size, read when it is catalogued; a base backup's are its
  manifest's WAL-Ranges, which ``pg_basebackup_database.sh`` prints on its receipt (``wal_ranges=``). Nothing is
  asked of the cluster.
* **SQL Server** - ``msdb.dbo.backupset``, by the path the engine wrote (``backupmediafamily``).
* **Oracle** - ``V$BACKUP_PIECE`` and its set's ``V$BACKUP_DATAFILE`` / ``V$BACKUP_REDOLOG``, by piece handle.

The two that ask the source do it **through ``run-sql``**, read only, with the login the inventory names for
the instance - the way ``source_clock`` reads its offset: right after a backup run is catalogued
(:func:`after_run`, never able to change the run's verdict), and for the rows catalogued before 2.1.0 by
``catalog-chain-coordinates`` (:func:`backfill`, a dry run unless asked to write). A source that no longer
knows a file - msdb's history cleaned, a piece aged out of the controlfile - leaves it NULL, and the pages
read that file's chain by the catalog's order, as before. A coordinate once written is never rewritten.
"""

from __future__ import annotations

from typing import Any, Callable

from dbabrain.lib import chain_coordinates as coords

#: How long one ``run-sql`` of a batch may take, and its process.
SQL_TIMEOUT_SECONDS = 120
PROCESS_TIMEOUT_SECONDS = 300


def _rows(answer: dict[str, Any]) -> list[Any]:
    rows = answer.get("rows")
    if rows is None:
        sets = answer.get("result_sets") or [{}]
        rows = sets[0].get("rows") if sets else []
    return list(rows or [])


def read(engine: str, server_id: str, files: list[dict[str, Any]], *, data_dir: Any = None,
         secrets: dict[str, str] | None = None, run: Callable[..., dict[str, Any]] | None = None,
         connection: dict[str, Any] | None = None) -> tuple[dict[int, dict[str, str]], list[str]]:
    """``({file_id: coordinates}, notes)`` for catalog rows ``files`` (``file_id``, ``file_type``, ``file_name``,
    ``file_path``, ``size_bytes``) of one server. A file nothing is known of is left out; a note says why a
    whole batch could not be read."""
    engine = str(engine or "").strip().lower()
    found: dict[int, dict[str, str]] = {}
    notes: list[str] = []
    if engine == "postgresql":
        for row in files:
            if str(row.get("file_type") or "").upper() == "WAL":
                values = coords.postgresql_wal(row.get("file_name") or row.get("file_path"), row.get("size_bytes"))
                if values:
                    found[int(row["file_id"])] = values
        if any(str(row.get("file_type") or "").upper() != "WAL" for row in files):
            notes.append("a PostgreSQL base backup's coordinates are its manifest's, printed by the backup that wrote "
                         "it; one catalogued before 2.1.0 keeps none and its chain is read by order")
        return found, notes
    if engine not in coords.ASKED:
        return found, [f"{engine or 'this engine'} has no chain coordinates to read"]
    by_path: dict[str, list[int]] = {}
    for row in files:
        path = str(row.get("file_path") or "").strip()
        if path:
            by_path.setdefault(path, []).append(int(row["file_id"]))
    if not by_path:
        return found, notes
    if run is None:
        from dbabrain.transport import common_cli

        run = common_cli.run
    if connection is None:
        from dbabrain.lib.data_sources import request_fill

        try:
            connection = request_fill.sql_connection(server_id, data_dir=data_dir, secrets=secrets)
        except Exception as exc:  # noqa: BLE001 - said: the coordinates stay unknown
            return found, [" ".join(f"{server_id}: no login to read its backup history - {type(exc).__name__}: "
                                    f"{exc}".split())[:300]]
    paths = sorted(by_path)
    folded = {path.lower(): path for path in paths}
    for start in range(0, len(paths), coords.BATCH):
        batch = paths[start:start + coords.BATCH]
        try:
            answer = run("run-sql", {"connection": connection, "sql_text": coords.source_sql(engine, batch),
                                     "max_rows": 50000, "timeout_seconds": SQL_TIMEOUT_SECONDS,
                                     "connect_timeout_seconds": 15}, timeout_seconds=PROCESS_TIMEOUT_SECONDS)
        except Exception as exc:  # noqa: BLE001 - one batch's failure is said, the others go on
            notes.append(" ".join(f"{server_id}: {len(batch)} file(s) not read - {type(exc).__name__}: {exc}".split())[:300])
            continue
        for path, values in coords.source_rows(engine, _rows(answer)).items():
            # SQL Server on Windows names a path in any case: the catalog's spelling is matched without it.
            own = path if path in by_path else folded.get(path.lower()) if engine == "sqlserver" else None
            for file_id in by_path.get(own or "", []):
                found[file_id] = values
    return found, notes


def fill(catalog: Any, files: list[dict[str, Any]], *, engine: str, server_id: str, apply: bool,
         data_dir: Any = None, secrets: dict[str, str] | None = None,
         run: Callable[..., dict[str, Any]] | None = None, connection: dict[str, Any] | None = None) -> dict[str, Any]:
    """Read ``files``' coordinates and - ``apply`` - write each where the row has none. The answer counts them."""
    found, notes = read(engine, server_id, files, data_dir=data_dir, secrets=secrets, run=run, connection=connection)
    summary: dict[str, Any] = {"asked": len(files), "found": len(found), "not_known": len(files) - len(found),
                               "written": 0, "would_write": 0, "failed": [], "notes": notes}
    for file_id, values in sorted(found.items()):
        if not apply:
            summary["would_write"] += 1
            continue
        try:
            if catalog.fill_chain_coordinates(file_id, values):
                summary["written"] += 1
        except Exception as exc:  # noqa: BLE001 - one row's failure must not stop the others
            summary["failed"].append({"file_id": file_id, "why": f"{type(exc).__name__}: {exc}"[:300]})
    return summary


def after_run(catalog: Any, *, backup_run_id: int, engine: str, server_id: str, data_dir: Any = None,
              secrets: dict[str, str] | None = None,
              run: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    """The coordinates of what one run wrote that its receipt did not give - asked of the source as soon as the
    run is catalogued, while it still knows them. Never raises: the backup stands whatever this answers."""
    try:
        files = catalog.files_without_coordinates(backup_run_id=int(backup_run_id))
        if not files:
            return {"asked": 0, "found": 0, "not_known": 0, "written": 0, "would_write": 0, "failed": [], "notes": []}
        return fill(catalog, files, engine=engine, server_id=server_id, apply=True, data_dir=data_dir,
                    secrets=secrets, run=run)
    except Exception as exc:  # noqa: BLE001 - said on the run's summary, the backup stands
        return {"error": " ".join(f"{type(exc).__name__}: {exc}".split())[:300]}


def backfill(*, catalog: Any, job: Any, apply: bool, data_dir: Any = None, secrets: dict[str, str] | None = None,
             limit: int = 5000, run: Callable[..., dict[str, Any]] | None = None,
             connection: dict[str, Any] | None = None) -> dict[str, Any]:
    """``catalog-chain-coordinates``: an entry's catalogued fulls, diffs and logs that have no coordinate yet,
    read from its source and - ``apply`` - written. A dry run answers what would be written."""
    engine = str(job.db_type or "").strip().lower()
    files = catalog.files_without_coordinates(backup_id=job.backup_id, limit=int(limit))
    summary = fill(catalog, files, engine=engine, server_id=job.server_id, apply=apply, data_dir=data_dir,
                   secrets=secrets, run=run, connection=connection)
    return {"backup_id": job.backup_id, "server_id": job.server_id, "engine": engine, "apply": bool(apply),
            "limit": int(limit), "truncated": len(files) >= int(limit), **summary}
