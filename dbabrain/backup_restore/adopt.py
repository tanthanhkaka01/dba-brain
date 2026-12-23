"""What a backup run that died had written, catalogued by its entry's next run (2.2, 1.609).

The operator, 2026-12-15 (translated): *when a run is reaped TIMEOUT because the container restarted, the next
scan must take in the files already on disk instead of leaving them out - for Oracle, PostgreSQL and SQL Server*.
The case: a SQL Server's LOG run of 07:47 (+07) was running when the worker's container was replaced (2.89.80). SQL
Server finished the five ``.trn`` files and msdb recorded them, but the process that would have catalogued them
was gone; the reaper closed its row TIMEOUT, the 07:52 run catalogued its own, and the catalog's log chain had a
hole at 07:47 - every database's RPO read from 07:45 on, six hours red, while the files sat on the disk.

**The rule, run at the start of each run of an entry** (:func:`adopt_dead_runs`, never able to change the run's
verdict):

* **A dead run** is a ``job_runs`` row of one of the entry's backup jobs closed ``TIMEOUT`` - what the reaper
  writes for a process killed, a container restarted, a host rebooted - that no ``backup_runs`` row names,
  started within the entry's retention (a file older is gone by its own rule).
* **Its window** runs from its start (less :data:`CLOCK_SLACK_SECONDS`: the file's time is its host's clock) to
  the earliest of its reaping plus the entry's ``backfill_settle_seconds``, the next run of the same job, and
  this run.
* **What it wrote** is each file under the entry's folders that the catalog does not hold, of a type its script
  writes (:func:`types_written`), modified inside that window, and settled (older than
  ``backfill_settle_seconds``). **One such file not settled yet holds the dead run back whole** - ``waiting``, nothing
  recorded, the next run looks again (2.7.0.17): a dead run is read once, so recorded with a file left out it lost that
  file for good.
* **A folder shared with another entry** (an Oracle database and archivelog entry, SQL Server's full / diff /
  log): only a type both write can be the other's. Another entry's run in the window **still running** - nothing
  is adopted now, the next run looks again; another **dead** run there - that type's files are given to neither,
  and named: ``catalog-backfill`` takes them in by hand.
* **Recorded as the dead run's own backup run** (its ``job_run_id``): ``DONE`` with the files found, ``ERROR``
  with none ("nothing it wrote was found") - read once, never again. Each file is ``baseline='backfill'``,
  ``engine_verify='not_run'``: hashed as found, which proves it unchanged since, not that it was good when
  written. Waiting for its repository copy when the entry offloads, as any file.
* **Its place in the chain** as for any run: a WAL segment's from its name; a base backup's from its
  ``backup_manifest`` (read with ``read-file``) and, for an incremental, from the manifest of the base before it
  in the folder - the parent the script chains onto (``pg_basebackup_database.sh``: the newest ``*_FULL`` /
  ``*_INCR``); SQL Server's and Oracle's asked of the source before the rows are recorded
  (``chain_coordinates.given_before_recording``), with SQL Server's start and end in UTC from msdb (2.5.0.3) - each row
  written whole. A file its source does not know, and an Oracle piece (no exact UTC), keeps its moments NULL.
"""

from __future__ import annotations

import base64
import json
import socket
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from dbabrain.backup_restore import chain_coordinates as chain_reader
from dbabrain.backup_restore import schedule
from dbabrain.lib import chain_coordinates, integrity
from dbabrain.lib.coerce import as_utc_datetime as _at
from dbabrain.lib.version import __version__
from dbabrain.lib.declared import declared
from dbabrain.transport import common_cli

#: What the reaper writes on the row of a run whose process ended without reporting (``schedule``).
DEAD_STATUS = "TIMEOUT"
#: A file's time is its host's clock, a run's the worker's: how far apart the two may be read.
CLOCK_SLACK_SECONDS = 120
#: How large a ``backup_manifest`` is read: a plain base backup lists every file of the data directory.
MANIFEST_MAX_BYTES = 16 * 1024 * 1024


def types_written(job: Any) -> frozenset[str]:
    """The file types ``job``'s script writes - empty for one whose files are not adopted (an ``exp`` dump: one
    file a run that died may have left half written, with nothing to tell)."""
    stem = integrity.script_stem(job.script)
    if stem == integrity.SQLSERVER_SCRIPT:
        return integrity.SQLSERVER_FILE_TYPES.get(str(job.env.get("BACKUP_LEVEL") or job.job or "").strip().lower(),
                                                  frozenset())
    return integrity.SCRIPT_FILE_TYPES.get(stem, frozenset())


def _text(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _started(row: Any) -> datetime | None:
    return _at(row["started_at"] or row["created_at"])


def _job_of(job_code: str, jobs: list[Any]) -> Any:
    return next((job for job in jobs if job.job_code == job_code), None)


def window(dead: Any, *, runs_of_job: list[Any], settle_seconds: int, until: datetime) -> tuple[datetime, datetime]:
    """``(from, to)`` a dead run's files were written in - see the module's rule."""
    start = _started(dead)
    ends = [until]
    reaped = _at(dead["finished_at"])
    if reaped is not None:
        ends.append(reaped + timedelta(seconds=int(settle_seconds)))
    later = [moment for row in runs_of_job if int(row["log_id"]) > int(dead["log_id"])
             and (moment := _started(row)) is not None]
    if later:
        ends.append(min(later))
    return start - timedelta(seconds=CLOCK_SLACK_SECONDS), min(ends) + timedelta(seconds=CLOCK_SLACK_SECONDS)


def _overlaps(row: Any, start: datetime, end: datetime) -> bool:
    began = _started(row)
    ended = _at(row["finished_at"])
    return began is not None and began < end and (ended is None or ended > start)


def nothing_adopted() -> dict[str, Any]:
    """No dead run: the declared ``output_backup_adopt``, empty (2.2, 1.629)."""
    return {"dead": 0, "adopted": [], "waiting": [], "not_given": []}


@declared(answers="output_backup_adopt")
def adopt_dead_runs(item: Any, *, entry_jobs: list[Any], sharing_jobs: list[Any], store: Any, catalog: Any,
                    host: Callable[[], dict[str, Any]], container: str, started_at: str,
                    now: datetime | None = None, data_dir: Any = None,
                    secrets: Callable[[], dict[str, str] | None] | None = None,
                    run_sql: Callable[..., dict[str, Any]] | None = None,
                    read_file: Callable[[dict[str, Any]], dict[str, Any]] | None = None) -> dict[str, Any]:
    """Catalogue what the entry's dead runs wrote (the module's rule). ``entry_jobs``: the entry's jobs;
    ``sharing_jobs``: the other entries' jobs writing to one of its folders on the same server; ``host``: the
    ``host`` block, built only when a dead run is there. The answer says what was done:
    ``{"dead", "adopted": [{"job_run_id", "backup_run_id", "files", ...}], "waiting", "not_given"}``."""
    now = now or datetime.now(timezone.utc)
    this_run = _at(started_at) or now
    retention = max(int(getattr(item, "cleanup_retention", 0) or 0), 86400)
    since = _text(now - timedelta(seconds=retention))
    prefix = schedule.backup_job_code(item.backup_id, "")
    runs = store.fetch_job_runs_started_since(prefix, since)
    dead = [row for row in runs if str(row["status"] or "").upper() == DEAD_STATUS
            and (_started(row) or now) < this_run]
    answer = nothing_adopted()
    if dead:
        dead = [row for row in dead
                if int(row["log_id"]) not in catalog.job_runs_catalogued([int(r["log_id"]) for r in dead])]
    answer["dead"] = len(dead)
    if not dead:
        return answer
    engine = str(item.db_type or "").strip().lower()
    from dbabrain.backup_restore.backup import BACKFILL_PATTERNS, found_backup_files

    if engine not in BACKFILL_PATTERNS:
        answer["not_given"].append(f"a {engine or 'blank'} entry's files are not read by layout")
        return answer
    # Every other entry's runs in the same span, by the folders they share: whose run could have written there.
    shared: dict[str, list[Any]] = {}
    for job in sharing_jobs:
        shared.setdefault(job.backup_id, []).append(job)
    others = {backup_id: store.fetch_job_runs_started_since(schedule.backup_job_code(backup_id, ""), since)
              for backup_id in shared}
    host_block = host()
    logins = secrets() if secrets is not None else None
    listings: dict[str, dict[str, Any]] = {}
    for row in dead:
        job = _job_of(str(row["job_code"]), entry_jobs)
        if job is None:
            answer["not_given"].append(f"job run {row['log_id']}: {row['job_code']} is no job of the entry now")
            continue
        types = set(types_written(job))
        start, end = window(row, runs_of_job=[r for r in runs if r["job_code"] == row["job_code"]],
                            settle_seconds=int(item.backfill_settle_seconds), until=this_run)
        running = []
        for backup_id, jobs in shared.items():
            for other in others[backup_id]:
                other_job = _job_of(str(other["job_code"]), jobs)
                if other_job is None or not (types & set(types_written(other_job))) \
                        or not _overlaps(other, start, end):
                    continue
                status = str(other["status"] or "").upper()
                if status == "RUNNING":
                    running.append(f"{backup_id} (job run {other['log_id']})")
                elif status == DEAD_STATUS and int(other["log_id"]) not in catalog.job_runs_catalogued(
                        [int(other["log_id"])]):
                    both = types & set(types_written(other_job))
                    types -= both
                    answer["not_given"].append(
                        f"job run {row['log_id']}: {', '.join(sorted(both))} files of its window left out - "
                        f"{backup_id}'s run {other['log_id']} died in it too, and either could have written "
                        "them (catalog-backfill takes them in)")
        if running:
            answer["waiting"].append(f"job run {row['log_id']}: {', '.join(running)} was writing to the same "
                                     "folder then - looked at again on the next run")
            continue
        settled = now - timedelta(seconds=int(item.backfill_settle_seconds))
        rows, settling = [], []
        for folder in sorted({j.backup_dir for j in entry_jobs if j.backup_dir}):
            if folder not in listings:
                listings[folder] = found_backup_files(item, engine=engine, folder=folder, host=host_block,
                                                      catalog=catalog, container=container)
            for file_row, _relative in listings[folder]["rows"]:
                written = _at(file_row.get("mtime_utc"))
                if (file_row["file_type"] in types and written is not None and start <= written <= end
                        and not file_row.get("_taken")):
                    (rows if written <= settled else settling).append(file_row)
        if settling:
            # A dead run is read once: recorded now with these left out, they were lost for good. RAC01's archivelog
            # run 26064 (2026-12-17 03:47Z, ORD 531) died seconds after RMAN wrote two pieces; the next run began at
            # 03:52, inside the entry's 600 s settle, recorded "nothing it wrote was found", and RMAN - counting them
            # backed up - never took those logs again: a hole in the catalog for good (2.7.0.17).
            answer["waiting"].append(
                f"job run {row['log_id']}: {len(settling)} file(s) of its window written less than "
                f"backfill_settle_seconds ({int(item.backfill_settle_seconds)} s) ago - "
                f"{', '.join(sorted(str(f.get('file_name') or f.get('file_path')) for f in settling)[:6])} - "
                "looked at again on the next run")
            continue
        for file_row in rows:
            file_row["_taken"] = True
        answer["adopted"].append(_record(item, job, row, rows, catalog=catalog, engine=engine, host=host_block,
                                         data_dir=data_dir, secrets=logins, run_sql=run_sql, read_file=read_file,
                                         listed=[entry for f in listings.values() for entry in f["listed"]]))
    return answer


def _record(item: Any, job: Any, dead: Any, rows: list[dict[str, Any]], *, catalog: Any, engine: str,
            host: dict[str, Any], data_dir: Any, secrets: dict[str, str] | None, run_sql: Any, read_file: Any,
            listed: list[tuple[str, str]]) -> dict[str, Any]:
    note = (f"adopted: written by job run {dead['log_id']}, which ended without reporting ({DEAD_STATUS}); "
            "hashed as found by the entry's next run, not verified by the engine (2.2, 1.609)")
    files = []
    for row in rows:
        file_row = {key: value for key, value in row.items() if not key.startswith("_")}
        file_row.update({
            "backup_id": item.backup_id, "job_run_id": int(dead["log_id"]), "engine_verify_text": note,
            # An engine asked of its source takes its start and end from there, or none (2.5.0.3): the file's time
            # on its host is no record of the backup, and the row hash covers what is written now. A PostgreSQL
            # file has no source to ask: its own time on the server is the one reading there is.
            "backup_ended_at": None if engine in chain_coordinates.ASKED else file_row.get("mtime_utc"),
            "offload_state": "pending" if (item.offload is not None and item.offload.enabled) else None})
        if not file_row.get("checksum_after_backup"):
            file_row.update(verdict="hash_failed", checksum_matches=None)
        files.append(file_row)
    if engine == "postgresql":
        _base_coordinates(files, listed, host=host, read_file=read_file)
    given: list[dict[str, bool]] = []
    asked: dict[str, Any] = {}
    if files and engine in chain_coordinates.ASKED:
        # Asked BEFORE the rows are recorded (2.5.0.3), so each is written - and hashed - with its coordinates and
        # its start and end; asked after, a time could only come as a correction.
        given, asked = chain_reader.given_before_recording(files, engine=engine, server_id=item.server_id,
                                                           data_dir=data_dir, secrets=secrets, run=run_sql)
    levels = {integrity.LEVEL_OF_FILE_TYPE.get(str(f["file_type"])) for f in files} - {None}
    # The job's stated level (2.5.0, Q10), as its own run would have recorded it; else what its files are.
    level = getattr(job, "level", "") or next((name for name in ("full", "diff", "log") if name in levels), None)
    ended = max((f["mtime_utc"] for f in files if f.get("mtime_utc")), default=None) or dead["finished_at"]
    from dbabrain.backup_restore.backup import _retention_of

    run = {
        "backup_id": item.backup_id, "job_run_id": int(dead["log_id"]), "server_id": item.server_id,
        "engine": engine, "level": level, "node_host": socket.gethostname(), "app_version": __version__,
        "started_at": _text(_started(dead)), "ended_at": ended,
        "status": "DONE" if files else "ERROR", "files_count": len(files),
        # A file whose size was not read adds nothing: it is not a file of size 0.
        "bytes_total": sum(int(f["size_bytes"]) for f in files if f.get("size_bytes") is not None),
        "engine_verify": "not_run" if files else None,
        "error_text": (note if files else
                       f"job run {dead['log_id']} ended without reporting ({DEAD_STATUS}); nothing it wrote was "
                       "found on the server - it wrote nothing, or what it wrote is gone"),
        **_retention_of(job),
    }
    # Into the run its step 0 opened, where it got that far (2.5.0, item 2.2.0.5): one run, one row.
    opened = catalog.open_backup_run(int(dead["log_id"]))
    backup_run_id = catalog.record_backup(run=run, files=files, backup_run_id=opened)
    found: dict[str, Any] = {"job_run_id": int(dead["log_id"]), "job": job.job, "backup_run_id": backup_run_id,
                             "files": len(files), "names": [f["file_name"] for f in files[:10]]}
    if given:
        found["chain_coordinates"] = chain_reader.recorded(asked, given, [True] * len(files), apply=True)
    return found


def _base_directory(row: dict[str, Any]) -> str:
    name = str(row.get("file_name") or "")
    return name.split("/", 1)[0] if "/" in name else ""


def _base_coordinates(files: list[dict[str, Any]], listed: list[tuple[str, str]], *, host: dict[str, Any],
                      read_file: Any) -> None:
    """A base backup's coordinates from its manifest, its parent's for an incremental - as its receipt gives
    them (``pg_basebackup_database.sh``), read here with ``read-file``. Left unset when a manifest cannot be
    read: the chain names the base as one with no position."""
    reader = read_file or (lambda request: common_cli.run("read-file", request, timeout_seconds=600))
    # Every base directory in the folder, catalogued or not, by its manifest's path on the server.
    manifests = {name.split("/", 1)[0]: path for name, path in listed if name.endswith("/backup_manifest")}
    directories = sorted(d for d in manifests if d.upper().endswith(("_FULL", "_INCR")))
    ranges: dict[str, str] = {}

    def wal_ranges(directory: str) -> str:
        if directory not in ranges:
            text = ""
            try:
                answer = reader({"host": host, "path": manifests[directory],
                                 "max_bytes": MANIFEST_MAX_BYTES, "timeout_seconds": 300})
                text = base64.b64decode(answer.get("base64") or "").decode("utf-8", "replace")
            except Exception:  # noqa: BLE001 - a manifest not read leaves the base with no position
                text = ""
            try:
                ranges[directory] = json.dumps(json.loads(text).get("WAL-Ranges") or [])
            except (ValueError, AttributeError):
                ranges[directory] = ""
        return ranges[directory]

    for row in files:
        directory = _base_directory(row)
        if row.get("file_type") not in ("FULL_BASE", "INCR_BASE") or directory not in manifests:
            continue
        parent = ""
        if row["file_type"] == "INCR_BASE":
            before = [d for d in directories if d < directory]
            if not before:
                continue
            parent = wal_ranges(before[-1])
        values = chain_coordinates.postgresql_base(wal_ranges(directory), parent=parent)
        if row["file_type"] == "INCR_BASE" and "chain_diff_base" not in values:
            continue
        row.update(values)
