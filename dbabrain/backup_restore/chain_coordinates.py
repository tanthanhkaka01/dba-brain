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
knows a file - msdb's history cleaned, a piece aged out of the controlfile - leaves it NULL: a row with no
coordinates has no place in a chain, and a chain that needs it stops there and names it until
``catalog-chain-coordinates`` fills it (2.5.0.1 - never read by the order the backups ended in). A coordinate once
written is never rewritten.

**A file's start and end come with them** (2.5.0.3). Two LOG runs on 100.250 cut by deploys (2026-12-17 03:47Z and
15:35Z) left ten ``.trn`` files that ``catalog-backfill`` took in with no ``backup_started_at`` / ``backup_ended_at``,
and every page placed them at the day they were catalogued. msdb knew: ``backup_start_date`` / ``backup_finish_date``
in the instance's local time and ``time_zone``, that backup's own offset (``lib.chain_coordinates.msdb_moment_to_utc``).
A file about to be catalogued from what was found on its server is asked first and written with them
(:func:`given_before_recording`); a row written without them is given them by :func:`fill` as a recorded correction
- the two moments are under the row's hash. Oracle's piece times carry no offset and are never turned into UTC.
"""

from __future__ import annotations

from typing import Any, Callable

from dbabrain.lib import chain_coordinates as coords
from dbabrain.lib.declared import declared

#: How long one ``run-sql`` of a batch may take, and its process.
SQL_TIMEOUT_SECONDS = 120
PROCESS_TIMEOUT_SECONDS = 300


def source_answer(answer: dict[str, Any]) -> list[Any]:
    """The rows of a ``run-sql`` answer, whichever way it carries them."""
    rows = answer.get("rows")
    if rows is None:
        sets = answer.get("result_sets") or [{}]
        rows = sets[0].get("rows") if sets else []
    return list(rows or [])


def _ask(engine: str, server_id: str, rows: list[dict[str, Any]], *, data_dir: Any, secrets: dict[str, str] | None,
         run: Callable[..., dict[str, Any]] | None, connection: dict[str, Any] | None
         ) -> tuple[dict[int, dict[str, str]], dict[int, dict[str, Any]], list[str]]:
    """``(coordinates, times, notes)`` of ``rows`` (``file_type``, ``file_name``, ``file_path``, ``size_bytes``),
    each keyed by the row's place in the list - a row need not be catalogued yet. ``times[i]`` is
    ``lib.chain_coordinates.source_times``' answer for the row's path: present when the source knows the file."""
    engine = str(engine or "").strip().lower()
    found: dict[int, dict[str, str]] = {}
    times: dict[int, dict[str, Any]] = {}
    notes: list[str] = []
    if engine == "postgresql":
        for index, row in enumerate(rows):
            if str(row.get("file_type") or "").upper() == "WAL":
                values = coords.postgresql_wal(row.get("file_name") or row.get("file_path"), row.get("size_bytes"))
                if values:
                    found[index] = values
        if any(str(row.get("file_type") or "").upper() != "WAL" for row in rows):
            notes.append("a PostgreSQL base backup's coordinates are its manifest's, printed by the backup that wrote "
                         "it; one catalogued before 2.1.0 keeps none and has no place in a chain - a chain that "
                         "needs it stops there and names it")
        return found, times, notes
    if engine not in coords.ASKED:
        return found, times, [f"{engine or 'this engine'} has no chain coordinates to read"]
    by_path: dict[str, list[int]] = {}
    for index, row in enumerate(rows):
        path = str(row.get("file_path") or "").strip()
        if path:
            by_path.setdefault(path, []).append(index)
    if not by_path:
        return found, times, notes
    if run is None:
        from dbabrain.transport import common_cli

        run = common_cli.run
    if connection is None:
        from dbabrain.lib.data_sources import request_fill

        try:
            connection = request_fill.sql_connection(server_id, data_dir=data_dir, secrets=secrets)
        except Exception as exc:  # noqa: BLE001 - said: the coordinates stay unknown
            return found, times, [" ".join(f"{server_id}: no login to read its backup history - "
                                           f"{type(exc).__name__}: {exc}".split())[:300]]
    paths = sorted(by_path)
    folded = {path.lower(): path for path in paths}

    def own(path: str) -> str:
        # SQL Server on Windows names a path in any case: the catalog's spelling is matched without it.
        return path if path in by_path else (folded.get(path.lower()) or "") if engine == "sqlserver" else ""

    for start in range(0, len(paths), coords.BATCH):
        batch = paths[start:start + coords.BATCH]
        try:
            answer = run("run-sql", {"connection": connection, "sql_text": coords.source_sql(engine, batch),
                                     "max_rows": 50000, "timeout_seconds": SQL_TIMEOUT_SECONDS,
                                     "connect_timeout_seconds": 15}, timeout_seconds=PROCESS_TIMEOUT_SECONDS)
        except Exception as exc:  # noqa: BLE001 - one batch's failure is said, the others go on
            notes.append(" ".join(f"{server_id}: {len(batch)} file(s) not read - {type(exc).__name__}: {exc}".split())[:300])
            continue
        answered = source_answer(answer)
        for path, values in coords.source_rows(engine, answered).items():
            for index in by_path.get(own(path), []):
                found[index] = values
        for path, moments in coords.source_times(engine, answered).items():
            for index in by_path.get(own(path), []):
                times[index] = moments
    return found, times, notes


def _times_said(engine: str, rows: list[dict[str, Any]], wanted: list[int], times: dict[int, dict[str, Any]]
                ) -> list[str]:
    """Why the rows of ``wanted`` (each lacking a moment) got none from the source - one line per reason."""
    engine = str(engine or "").strip().lower()
    unknown = [index for index in wanted if not any((times.get(index) or {}).get(c) for c in coords.TIME_COLUMNS)]
    if not unknown:
        return []
    if engine not in coords.TIMED:
        return [coords.UNTIMED_WHY.get(engine, f"{engine or 'this engine'}: its source records no backup's start "
                                                "and end in UTC; backup_started_at / backup_ended_at are not read")]
    source = coords.TIME_SOURCE.get(engine, "the source")
    no_zone = [index for index in unknown if index in times]
    said = []
    if no_zone:
        zones = sorted({str((times[index] or {}).get("time_zone")) for index in no_zone})
        said.append(f"{len(no_zone)} file(s): {source} states no offset from UTC for them (time_zone "
                    f"{', '.join(zones)}; {coords.UNKNOWN_TIME_ZONE} is its unknown) - their start and end are not "
                    "read, never guessed")
    if len(unknown) > len(no_zone):
        said.append(f"{len(unknown) - len(no_zone)} file(s) {source} does not hold (its history cleaned, the source "
                    "not read, or another instance wrote them) - no start or end read")
    return said


def read(engine: str, server_id: str, files: list[dict[str, Any]], *, data_dir: Any = None,
         secrets: dict[str, str] | None = None, run: Callable[..., dict[str, Any]] | None = None,
         connection: dict[str, Any] | None = None
         ) -> tuple[dict[int, dict[str, str]], dict[int, dict[str, Any]], list[str]]:
    """``({file_id: coordinates}, {file_id: times}, notes)`` for catalog rows ``files`` (``file_id``, ``file_type``,
    ``file_name``, ``file_path``, ``size_bytes``) of one server. A file nothing is known of is left out; a note says
    why a whole batch could not be read. ``times`` (2.5.0.3): ``lib.chain_coordinates.source_times``' answer for each
    file the source knows, on an engine whose source records them in UTC."""
    found, times, notes = _ask(engine, server_id, files, data_dir=data_dir, secrets=secrets, run=run,
                               connection=connection)
    return ({int(files[i]["file_id"]): values for i, values in found.items()},
            {int(files[i]["file_id"]): values for i, values in times.items()}, notes)


def _no_times() -> dict[str, int]:
    return {"times_found": 0, "times_not_known": 0, "times_written": 0, "times_would_write": 0, "times_kept": 0}


def _reason(engine: str, moments: dict[str, Any], by: str) -> str:
    """A time correction's reason: the record it was read from, with the offset that record gave."""
    source = coords.TIME_SOURCE.get(str(engine or "").lower(), "the source")
    return f"read from {source} (time_zone {moments.get('time_zone')}) by {by}"


@declared(answers="output_chain_coordinates_fill")
def fill(catalog: Any, files: list[dict[str, Any]], *, engine: str, server_id: str, apply: bool,
         data_dir: Any = None, secrets: dict[str, str] | None = None,
         run: Callable[..., dict[str, Any]] | None = None, connection: dict[str, Any] | None = None,
         corrected_by: str = "catalog-chain-coordinates") -> dict[str, Any]:
    """Read ``files``' coordinates and - ``apply`` - write each where the row has none. The answer counts them.

    And their start and end (2.5.0.3): a row holding no ``backup_started_at`` / ``backup_ended_at`` is given the
    source's, each as a recorded correction (``BackupCatalogStore.correct_backup_times``) - by ``corrected_by``,
    the reason naming the record and its ``time_zone``. A moment the row holds is never changed (``times_kept``)."""
    from dbabrain.lib.version import __version__

    found, times, notes = read(engine, server_id, files, data_dir=data_dir, secrets=secrets, run=run,
                               connection=connection)
    summary: dict[str, Any] = {"asked": len(files), "found": len(found), "not_known": len(files) - len(found),
                               "written": 0, "would_write": 0, "failed": [], "notes": notes, **_no_times()}
    by_id = {int(row["file_id"]): row for row in files}
    for file_id, values in sorted(found.items()):
        # Only what the row lacks: a row asked for its times may hold every coordinate already.
        if not any(by_id.get(file_id, {}).get(name) is None for name in values):
            continue
        if not apply:
            summary["would_write"] += 1
            continue
        try:
            if catalog.fill_chain_coordinates(file_id, values):
                summary["written"] += 1
        except Exception as exc:  # noqa: BLE001 - one row's failure must not stop the others
            summary["failed"].append({"file_id": file_id, "why": f"{type(exc).__name__}: {exc}"[:300]})
    wanted = [index for index, row in enumerate(files) if any(row.get(c) is None for c in coords.TIME_COLUMNS)]
    summary["notes"] += _times_said(engine, files, wanted, {i: times.get(int(files[i]["file_id"])) or {}
                                                             for i in wanted if int(files[i]["file_id"]) in times})
    for index in wanted:
        row = files[index]
        file_id = int(row["file_id"])
        given = times.get(file_id) or {}
        moments = {name: given[name] for name in coords.TIME_COLUMNS if given.get(name)}
        if not moments:
            summary["times_not_known"] += 1
            continue
        summary["times_found"] += 1
        empty = {name: value for name, value in moments.items() if row.get(name) is None}
        if len(empty) < len(moments):
            summary["times_kept"] += 1
        if not empty:
            continue
        if not apply:
            summary["times_would_write"] += 1
            continue
        try:
            if catalog.correct_backup_times(file_id, empty, reason=_reason(engine, given, corrected_by),
                                            corrected_by=corrected_by, app_version=__version__):
                summary["times_written"] += 1
        except Exception as exc:  # noqa: BLE001 - one row's failure must not stop the others
            summary["failed"].append({"file_id": file_id, "why": f"{type(exc).__name__}: {exc}"[:300]})
    return summary


def nothing_filled() -> dict[str, Any]:
    """A fill that asked nothing: the declared ``output_chain_coordinates_fill``, every count 0."""
    return {"asked": 0, "found": 0, "not_known": 0, "written": 0, "would_write": 0, "failed": [], "notes": [],
            **_no_times()}


@declared(answers="output_chain_coordinates_fill")
def after_run(catalog: Any, *, backup_run_id: int, engine: str, server_id: str, data_dir: Any = None,
              secrets: dict[str, str] | None = None,
              run: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    """The coordinates of what one run wrote that its receipt did not give - asked of the source as soon as the
    run is catalogued, while it still knows them - and, where its source records them (SQL Server), a start or end
    the receipt did not give (2.5.0.3), as a recorded correction. Never raises: the backup stands whatever this
    answers."""
    try:
        files = catalog.files_without_coordinates(backup_run_id=int(backup_run_id),
                                                  missing_times=str(engine or "").strip().lower() in coords.TIMED)
        if not files:
            return nothing_filled()
        return fill(catalog, files, engine=engine, server_id=server_id, apply=True, data_dir=data_dir,
                    secrets=secrets, run=run, corrected_by="backup")
    except Exception as exc:  # noqa: BLE001 - said on the run's summary, the backup stands
        # One shape (2.2, 1.629): the counts of a fill that wrote nothing, and why - not a lone `error`.
        return {**nothing_filled(), "error": " ".join(f"{type(exc).__name__}: {exc}".split())[:300]}


def redo_threads_after_run(catalog: Any, *, backup_run_id: int, engine: str, server_id: str, data_dir: Any = None,
                           secrets: dict[str, str] | None = None, run: Callable[..., dict[str, Any]] | None = None,
                           connection: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Each redo thread's state as an Oracle source states it right after a backup run (2.6.0.4), kept on the run
    (``BackupCatalogStore.record_redo_threads``, the declared ``output_redo_threads_record``) - ``None`` for another
    engine. Asked through ``run-sql``, read only, with the login the inventory names, as the coordinates are. A
    thread CLOSED then holds back no moment of a chain up to it (``lib.chain_coordinates.closed_until``): with one
    RAC node off, every later moment was refused. Never raises - the backup stands; what failed is kept as the
    record's ``error``, and a chain then reads that thread as open."""
    if str(engine or "").strip().lower() != "oracle":
        return None
    try:
        if run is None:
            from dbabrain.transport import common_cli

            run = common_cli.run
        if connection is None:
            from dbabrain.lib.data_sources import request_fill

            connection = request_fill.sql_connection(server_id, data_dir=data_dir, secrets=secrets)
        answer = run("run-sql", {"connection": connection, "sql_text": coords.THREAD_STATES_SQL, "max_rows": 1000,
                                 "timeout_seconds": SQL_TIMEOUT_SECONDS, "connect_timeout_seconds": 15},
                     timeout_seconds=PROCESS_TIMEOUT_SECONDS)
        threads = coords.thread_states(source_answer(answer))
        if not threads:
            raise ValueError("V$THREAD named no redo thread")
        return catalog.record_redo_threads(int(backup_run_id), threads=threads)
    except Exception as exc:  # noqa: BLE001 - the backup stands; the record says why the threads were not read
        error = " ".join(f"{type(exc).__name__}: {exc}".split())[:500]
        try:
            return catalog.record_redo_threads(int(backup_run_id), error=error)
        except Exception:  # noqa: BLE001 - the catalog itself failing leaves the run without a record
            return None


def given_before_recording(rows: list[dict[str, Any]], *, engine: str, server_id: str, data_dir: Any = None,
                           secrets: dict[str, str] | None = None, run: Callable[..., dict[str, Any]] | None = None,
                           connection: dict[str, Any] | None = None) -> tuple[list[dict[str, bool]], dict[str, Any]]:
    """Files about to be catalogued - ``catalog-backfill``'s, a dead run's adopted by the next run (2.5.0.3) - asked
    of their source for their coordinates and their start and end BEFORE they are recorded, so each row is written,
    and hashed, with them: no correction is needed for what was known when it was written. Puts on each row what it
    lacks; a file the source does not know, or gives no exact UTC for, keeps NULL and the notes say why.

    ``(given, summary)``: ``given[i]`` ``{"coordinates", "times"}`` - what row ``i`` took from the source;
    ``summary`` the counts asked and found, nothing written yet - :func:`recorded` completes it once the caller has
    written the rows."""
    found, times, notes = _ask(engine, server_id, rows, data_dir=data_dir, secrets=secrets, run=run,
                               connection=connection)
    given = []
    for index, row in enumerate(rows):
        values = {name: value for name, value in (found.get(index) or {}).items() if row.get(name) is None}
        moments = {name: (times.get(index) or {}).get(name) for name in coords.TIME_COLUMNS}
        moments = {name: value for name, value in moments.items() if value and row.get(name) is None}
        row.update(values)
        row.update(moments)
        given.append({"coordinates": bool(values), "times": bool(moments)})
    wanted = [index for index in range(len(rows)) if not given[index]["times"]
              and any(rows[index].get(c) is None for c in coords.TIME_COLUMNS)]
    summary = {"asked": len(rows), "found": len(found), "not_known": len(rows) - len(found), "written": 0,
               "would_write": 0, "failed": [], "notes": notes + _times_said(engine, rows, wanted, times),
               **_no_times(), "times_found": sum(1 for g in given if g["times"]), "times_not_known": len(wanted)}
    return given, summary


@declared(answers="output_chain_coordinates_fill")
def recorded(summary: dict[str, Any], given: list[dict[str, bool]], written: list[bool], *,
             apply: bool) -> dict[str, Any]:
    """:func:`given_before_recording`'s summary once the rows are written: ``written[i]`` - row ``i`` was recorded.
    A dry run counts what would be written with them."""
    done = dict(summary)
    for took, wrote in zip(given, written):
        if not apply:
            done["would_write"] += 1 if took["coordinates"] else 0
            done["times_would_write"] += 1 if took["times"] else 0
        elif wrote:
            done["written"] += 1 if took["coordinates"] else 0
            done["times_written"] += 1 if took["times"] else 0
    return done


def backfill(*, catalog: Any, job: Any, apply: bool, data_dir: Any = None, secrets: dict[str, str] | None = None,
             limit: int | None = None, run: Callable[..., dict[str, Any]] | None = None,
             connection: dict[str, Any] | None = None) -> dict[str, Any]:
    """``catalog-chain-coordinates``: an entry's catalogued fulls, diffs and logs that have no coordinate yet -
    and, where the source records them (SQL Server), no start or end (2.5.0.3) - read from its source and -
    ``apply`` - written, each moment as a recorded correction. A dry run answers what would be written.

    All of them, 200 paths a question to the source; ``limit`` is the caller's own cap, and ``left`` the files it left
    out. Until 2.5.0.14 the first 5000 were read and no more: an entry whose oldest 5000 its source had forgotten
    would have read the same ones at every run."""
    engine = str(job.db_type or "").strip().lower()
    lacking = catalog.files_without_coordinates(backup_id=job.backup_id, missing_times=engine in coords.TIMED)
    files = lacking if limit is None else lacking[:int(limit)]
    summary = fill(catalog, files, engine=engine, server_id=job.server_id, apply=apply, data_dir=data_dir,
                   secrets=secrets, run=run, connection=connection)
    return {"backup_id": job.backup_id, "server_id": job.server_id, "engine": engine, "apply": bool(apply),
            "limit": limit, "truncated": len(files) < len(lacking), "left": len(lacking) - len(files), **summary}
