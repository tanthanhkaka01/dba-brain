"""Which files a PostgreSQL, Oracle or SQL Server restore copies, chosen by their place in the log - LSN / SCN (2.2.0,
1.592).

The operator, 2026-12-12: *carry it into 2.2, for Oracle and PostgreSQL both*; 2026-12-14: *and it must run by
LSN, not by the time of the backup*. Found by the December restore drill (ORD 531, drill #2): a point-in-time
restore of the store from the repository chose the right bases and then ``wal/`` whole - 17,058 segments, 286 GB,
three days past the moment - where about sixty are replayed; the space check refused it and nothing moved.

What the catalog states, per file (:mod:`dbabrain.lib.chain_coordinates`): a base backup's start, end and
timeline and the start of the backup an incremental builds on; a WAL segment's range from its name; an RMAN
piece's checkpoint SCN, incremental SCN and incarnation, an archivelog set's first and next SCN. This module reads
them, pure - catalog rows in, the files to copy out, with a sentence saying how they were chosen.

**PostgreSQL.** The full is the newest one, by its start LSN, that a restore can use (for a point in time, one
that had ended by the moment); its incrementals are joined by position - each one's ``INCREMENTAL FROM LSN`` is
the start of the one before (``chain_coordinates.restore_set``), never by name or by date. The WAL is walked from
the segment holding the last base's start, segment after segment on its timeline, with every ``.history`` file.

**Oracle (RMAN).** The level 0 is the newest one, by its checkpoint SCN, that had ended by the moment; its level 1s
are joined by SCN (each one's incremental SCN at or after the checkpoint of the one before, in one incarnation);
the archivelog sets are walked from the checkpoint of the last of them, each from the ``next_change#`` of the one
before. The controlfile and spfile backups carry no SCN: the ones of the newest run of the chain that had ended by
the point (the newest run, restoring to the newest) travel with the pieces - DUPLICATE restores one control file
written at or before its UNTIL TIME, and catalogs every other piece from the BACKUP LOCATION itself (2.2.0.9).

**SQL Server.** Per database the restore takes: the full is the newest one, by its checkpoint LSN, that had ended by
the moment; its differential the newest one whose ``DifferentialBaseLSN`` is that checkpoint; the logs walked from
the last of them by LSN - each beginning where the one before ended, a log that holds nothing past the point left
out - up to the first log that ended at or after the moment (its header's end; the moment is in it, or in one
before; one ending AT the moment ends the line with no STOPAT, 2.7.0.11).
Not the names: the layout ``<database>/FULL|DIFF|LOG/<name>_<stamp>Z`` is whatever wrote the file - drill 5 of ORD
531 (2026-12-13) copied a log named after the differential whose LSNs ended where the differential ended, and the
run counted it as restored. The paths copied are each file's recorded host path under the entry's backup folder.
Such a log is never applied, but it shows the database wrote nothing after the point until it was taken
(``chain_coordinates.still``, 2.3): a moment before it restores the base alone (or the logs walked before it), the
window reaches its time, and the plan says why no log is applied.

**Where the logs end.** A moment is a time, and the catalog holds no archive time per segment or per log: the
sweep that copied it is all it knows. A sweep copies what was archived before it began, so a log first copied by
a sweep whose *previous* sweep had already begun after the moment was archived after the moment - it, or one
before it, holds the moment. The logs are walked up to the first such log and stop with it: an end that errs
later, never earlier. To the newest, the walk goes to the end of what the catalog holds, and a hole refuses the
restore (recovery would stop there and open on an older state).

**Nothing falls back** (the operator, 2026-12-14: *never a fallback in dbabrain*). A backup that carries no position -
a base catalogued before 2.1.0 whose coordinates were not filled, an RMAN run with no SCN, a SQL Server file with no
LSN - is never placed by its name or its time. Until 2.2 (1.605) one such file anywhere in what was kept refused
every restore, including one whose chain could not hold it; the operator, 2026-12-15: *only the backups with their
position count, and the point in time is chosen from the valid files*. So a chain is built from placed backups only,
proven by its positions (an incremental joins by its parent's position, the logs follow one another), and every
backup left out is named in what the plan says, with ``catalog-chain-coordinates`` to fill it. None placed at all
raises :class:`ChainNotPlaced`. The same for a log since 2.5.0.1 (the operator, 2026-12-18: *read by LSN only*): a
WAL segment, an archivelog piece or a log backup with no range is never walked by its time - the logs stop where
the numbers stop, and the plan names it.

**The line** (2.7.0.11). Every answer carries each database's :class:`Line` - one for a PostgreSQL cluster or an
Oracle database, one per SQL Server database: its files in the order they apply, whether the last carries the stop
(STOPAT, the recovery target, UNTIL TIME - only the last, and on SQL Server only when it ends past the moment), the
still logs, what travels beside it, what was left out and why, and :meth:`Line.after` - the files after any one of
them, where a resumed run goes on. The copy takes these files; every planner applies this line and only confirms that
the staged copies are these backups. Restore run 23953 (2026-12-19) is why: the copy chose by LSN here and the SQL
Server planner chose again from the staged headers by time - eight databases opened five days short and the run said
it passed (the operator, 2026-12-21: *the choice of the chain and of the next file is ONE procedure*).

**The window** (1.605). The valid backups restore to one range of moments, said in every plan: from the end of the
earliest placed full whose logs reach past it, to the latest moment a log of a chain certainly passes (a SQL Server
database with no log backup: to its newest full or differential). A moment outside it - a point in time in 2000, or
one the logs have not reached yet - is refused, and the refusal says the range, *from* and *to*: the same rule for
PostgreSQL, Oracle and SQL Server (the operator, 2026-12-15).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

from dbabrain.lib import chain_coordinates as coords
from dbabrain.lib import errors

#: Where a restore reads the files from: the source server's own folder, or the repository's copies.
SERVER = "server"
REPOSITORY = "repository"

#: A timeline history file, ``<8 hex>.history``.
_TIMELINE_HISTORY = re.compile(r"^[0-9A-Fa-f]{8}\.history$")
#: An encrypted repository copy's suffix: the catalog names the plain file.
_AGE = ".age"


class ChainNotPlaced(errors.RequestError):
    """A file the chain could need carries no position in the catalog: the restore is refused, and its coordinates
    are filled by ``catalog-chain-coordinates`` - never guessed."""


class ChainRefused(errors.RequestError):
    """The chain read by position cannot restore what was asked - a hole, a log not valid, nothing to start
    from. Nothing is copied."""


@dataclass(frozen=True)
class LineFile:
    """One file of a :class:`Line`, as the catalog states it: what a planner applies, and what the staged copy's own
    header is held to (2.7.0.11)."""

    #: Relative to the backup folder, as the copy names it (a PostgreSQL base: ``base/<folder>``).
    path: str
    #: Its own name (a base: its folder) - how a staged file and a resumed run's last file are matched to it.
    name: str
    #: The catalog's ``file_type``: FULL / DIFF / LOG, FULL_BASE / INCR_BASE / WAL, RMAN_L0 / RMAN_L1 / ARCHIVELOG,
    #: CONTROLFILE / SPFILE.
    kind: str
    first: int | None = None
    last: int | None = None
    checkpoint: int | None = None
    diff_base: int | None = None
    #: Its end as the catalog records it, ``YYYY-MM-DD HH:MM:SS`` UTC - ``""`` when none is recorded.
    ended: str = ""


@dataclass(frozen=True)
class Line:
    """One database's restore, as the one choice reads it (2.7.0.11; the operator, 2026-12-21: *the choice of the
    chain, and of the next file, is ONE procedure for PostgreSQL, Oracle and SQL Server*): its files in the order
    they apply, which one carries the stop, and the file after any one of them.

    Restore run 23953 (2026-12-19) is why it is one: the copy chose each SQL Server database's chain here by LSN and
    the planner chose it again from the staged headers by time - eight databases opened five days short and the run
    said it passed. A planner applies a line; it never chooses one."""

    #: The database the backup names (SQL Server); ``""`` for a PostgreSQL cluster or an Oracle database.
    database: str
    #: In the order they apply: the full, the differential / incrementals, the logs walked by position.
    files: tuple[LineFile, ...]
    #: The moment asked, ``YYYY-MM-DD HH:MM:SS`` UTC - ``""`` to the newest.
    moment: str = ""
    #: The last file carries the stop at :attr:`moment` (STOPAT / recovery target / UNTIL TIME) - only the last, and
    #: only when it ends past the moment. ``False``: restored to the line's end, which holds the moment's state.
    stop: bool = False
    #: SQL Server: the logs after the line's end that end AT it - never applied, each proves nothing was written
    #: there until it was taken (``chain_coordinates.still``).
    still: tuple[LineFile, ...] = ()
    #: Copied with the line and applied by none of its steps: PostgreSQL's timeline history files, an RMAN run's
    #: controlfile and spfile pieces.
    beside: tuple[LineFile, ...] = ()
    #: What the choice left out of the line and why, one sentence each (a differential naming another full, a backup
    #: with no position in the catalog) - said by the planner as by the copy, never applied.
    left_out: tuple[str, ...] = ()

    @property
    def carrier(self) -> LineFile | None:
        """The file that carries the stop - the last, when :attr:`stop` - else ``None``."""
        return self.files[-1] if self.stop and self.files else None

    def after(self, name: str) -> tuple[LineFile, ...] | None:
        """The files after ``name`` (a file name, any folder or ``.age`` left off, any case), in the order they apply:
        where a run that stopped after it goes on. ``None`` when the line holds no such file - the chain has moved
        on (a newer full or differential), and a run cannot be taken up from it."""
        wanted = _plain(name)
        at = next((index for index, item in enumerate(self.files) if _plain(item.name) == wanted), None)
        return None if at is None else self.files[at + 1:]


def _plain(name: Any) -> str:
    plain = str(name or "").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].lower()
    return plain[: -len(_AGE)] if plain.endswith(_AGE) else plain


def _stamp(moment: datetime | None) -> str:
    return f"{moment:%Y-%m-%d %H:%M:%S}" if moment is not None else ""


def _line_file(row: dict[str, Any], *, path: str, name: str = "") -> LineFile:
    c = coords.of(row)
    return LineFile(path=path, name=name or _base_name(row), kind=str(row.get("file_type") or "").upper(),
                    first=c.first, last=c.last, checkpoint=c.checkpoint, diff_base=c.diff_base,
                    ended=_stamp(_at(row.get("backup_ended_at"))))


@dataclass(frozen=True)
class Chosen:
    """What a restore copies, read by position."""

    engine: str
    #: Path prefixes relative to the backup folder, for ``prepare-staging``'s ``include`` - never empty.
    include: tuple[str, ...]
    #: Every chosen file, relative to the backup folder - each must be found at the source (a ``.age`` answers
    #: its plain name; a folder catalogued as one row, by a file under it).
    paths: tuple[str, ...]
    #: PostgreSQL: the base folders in the order they combine; Oracle: the backup runs the pieces come from.
    members: tuple[str, ...]
    logs: int
    first_log: str
    last_log: str
    #: The moment was met: the last log is the first one certainly past it.
    reached: bool
    said: str
    #: The moments the valid backups restore to, ``<from> .. <to> UTC`` (1.605) - in every plan, asked or not.
    window: str = ""
    #: Each database's :class:`Line` (one for a PostgreSQL cluster or an Oracle database): what every planner applies.
    lines: tuple[Line, ...] = ()

    def line_of(self, database: str = "") -> Line | None:
        """The line of ``database`` (any case); with ``""``, the one line of a cluster or an Oracle database."""
        wanted = str(database or "").lower()
        return next((line for line in self.lines if line.database.lower() == wanted), None)


# --------------------------------------------------------------------------- #
# Small readings
# --------------------------------------------------------------------------- #
def _at(text: Any) -> datetime | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value


def _held(row: dict[str, Any], where: str) -> bool:
    """The file is where the copy reads it: proven on the repository, or still on the server."""
    if str(row.get("verdict") or "").lower() != "ok":
        return False
    if where == REPOSITORY:
        return str(row.get("offload_state") or "").lower() == "verified"
    return str(row.get("state") or "").lower() == "present"


def _name(row: dict[str, Any]) -> str:
    name = str(row.get("file_name") or "").replace("\\", "/").strip("/")
    return name[: -len(_AGE)] if name.endswith(_AGE) else name


def _base_name(row: dict[str, Any]) -> str:
    return _name(row).rsplit("/", 1)[-1]


def _lsn_text(value: int | None) -> str:
    return f"{value >> 32:X}/{value & 0xFFFFFFFF:X}" if value is not None else "?"


def _runs_after(runs: Iterable[dict[str, Any]], moment: datetime | None) -> set[int]:
    """The runs whose logs were all archived after ``moment``: those whose previous run of the same entry had
    already begun at or after it. Only runs that finished count - a failed sweep copied nothing for sure."""
    if moment is None:
        return set()
    by_entry: dict[str, list[tuple[datetime, int]]] = {}
    for run in runs:
        started = _at(run.get("started_at"))
        if started is None or str(run.get("status")).upper() != "DONE":
            continue
        by_entry.setdefault(str(run.get("backup_id") or ""), []).append((started, int(run["backup_run_id"])))
    cut: set[int] = set()
    for started_runs in by_entry.values():
        started_runs.sort()
        for (before, _id), (_started, run_id) in zip(started_runs, started_runs[1:]):
            if before >= moment:
                cut.add(run_id)
    return cut


def _previous_starts(runs: Iterable[dict[str, Any]]) -> dict[int, datetime]:
    """Each finished run's previous finished run's start, in the same entry: a log a run copied was archived after
    it (see :func:`_runs_after`) - the latest moment that run's logs certainly pass."""
    by_entry: dict[str, list[tuple[datetime, int]]] = {}
    for run in runs:
        started = _at(run.get("started_at"))
        if started is None or str(run.get("status")).upper() != "DONE":
            continue
        by_entry.setdefault(str(run.get("backup_id") or ""), []).append((started, int(run["backup_run_id"])))
    previous: dict[int, datetime] = {}
    for started_runs in by_entry.values():
        started_runs.sort()
        for (before, _id), (_started, run_id) in zip(started_runs, started_runs[1:]):
            previous[run_id] = before
    return previous


def _until(run_ids: Iterable[int], previous: dict[int, datetime]) -> datetime | None:
    """The latest moment the logs of ``run_ids`` certainly pass."""
    found = [previous[run_id] for run_id in run_ids if run_id in previous]
    return max(found) if found else None


def _reach(engine: str, tip: coords.Coordinates, logs: list[tuple[Any, coords.Coordinates, bool]]
           ) -> tuple[coords.ThreadEnd, ...]:
    """Where each redo thread's logs walked from ``tip`` stop - a hole or the end - never refusing: the window's
    reading, by the one walk every reader takes a chain's reach from (``chain_coordinates.thread_ends``, 2.6.0.4).
    One thread per instance on an Oracle RAC database (2.2, 1.608); every other source one."""
    point = coords.roll_from(engine, tip)
    if point is None:
        return (coords.ThreadEnd(1),)
    return coords.thread_ends(engine, point, tip, logs)


def _until_all(ends: tuple[coords.ThreadEnd, ...], run_of: Callable[[Any], int | None],
               previous: dict[int, datetime], closed: dict[int, datetime] | None = None) -> datetime | None:
    """The latest moment every thread's walked logs certainly pass - the earliest of the threads' (1.608), each
    thread's the sweep that certainly passed its last log (``chain_coordinates.least_reach``); a thread closed and
    walked to its last log, the moment its state was read, if later (2.6.0.4)."""
    return coords.least_reach(ends, lambda item: previous.get(run) if (run := run_of(item)) is not None else None,
                              closed)


def _redo_records(runs: Iterable[dict[str, Any]]) -> list[tuple[datetime, list[dict[str, Any]]]]:
    """Each run's recorded redo threads (2.6.0.4, ``chain_coordinates.redo_records``), its moment as this module
    reads one."""
    return [(at, threads) for text, threads in coords.redo_records(list(runs)) if (at := _at(text)) is not None]


def _span(window: tuple[datetime, datetime] | None) -> str:
    if window is None:
        return ""
    return f"from {window[0]:%Y-%m-%d %H:%M:%S} to {window[1]:%Y-%m-%d %H:%M:%S} UTC"


def _window(points: Iterable[tuple[datetime | None, datetime | None]]) -> tuple[datetime, datetime] | None:
    """The moments a set of chain points restore to. Each point is ``(its end, the latest moment the logs walked from
    it certainly pass)``; a point whose logs pass its end opens the window there. From the earliest such end to the
    latest such pass - ``None`` when no point both starts and reaches."""
    starts = [end for end, until in points if end is not None and until is not None and until >= end]
    ends = [until for _end, until in points if until is not None]
    if not starts or not ends or min(starts) > max(ends):
        return None
    return min(starts), max(ends)


def _outside(who: str, moment: datetime, window: str) -> ChainRefused:
    """The one refusal of a moment the valid backups do not restore to, for every engine - saying the range."""
    return ChainRefused(f"{who}: {moment:%Y-%m-%d %H:%M:%S} UTC is outside what the valid backups restore to - "
                        f"{window or 'none: no placed full whose logs reach past it'}. Choose a moment in that range. "
                        "Nothing was copied.")


def _hold_to_window(who: str, moment: datetime | None, window: tuple[datetime, datetime] | None) -> None:
    if moment is not None and window is not None and not window[0] <= moment <= window[1]:
        raise _outside(who, moment, _span(window))


def _walk_logs(engine: str, tip: coords.Coordinates, logs: list[tuple[Any, coords.Coordinates, bool]], *,
               cut_run: Callable[[Any], bool], to_latest: bool, word: str, who: str,
               moment: datetime | None = None, records: list[tuple[datetime, list[dict[str, Any]]]] | None = None
               ) -> tuple[list[Any], bool]:
    """The logs from ``tip`` on, by position, up to the first one ``cut_run`` names (included) - and whether
    one was met. A hole or a log not valid before that refuses the restore when it must reach the newest; for a
    moment, only when the moment has not been passed yet. An Oracle RAC database's threads are walked each on its
    own (2.2, 1.608): every thread from the checkpoint on, the moment met only when every thread passes it."""
    groups = coords.threads(engine, logs)
    if len(groups) > 1:
        # A thread closed when a run read it, and walked to its last log, passes every moment up to then (2.6.0.4).
        point = coords.roll_from(engine, tip)
        closed = (coords.closed_until(engine, coords.thread_ends(engine, point, tip, logs), logs, records or [])
                  if point is not None and moment is not None else {})
        walked_all: list[Any] = []
        reached_all = True
        for thread, group in sorted(groups.items()):
            walked, reached = _walk_logs(engine, tip, group, cut_run=cut_run, to_latest=to_latest, word=word,
                                         who=f"{who} (redo thread {thread})")
            walked_all += walked
            reached_all = reached_all and (reached or (closed.get(thread) is not None and closed[thread] >= moment))
        return walked_all, reached_all
    point = coords.roll_from(engine, tip)
    if point is None:
        raise ChainNotPlaced(f"{who}: the last base of the chain has no {word} to roll forward from.")
    walked, stopped, why = coords.walk_one(engine, point, tip, logs)
    # A SQL Server log ending AT the base's point shows nothing was written after it until it was taken (2.3,
    # ``chain_coordinates.still``): a moment before one of them restores the base alone - no log applied.
    if any(cut_run(item) for item in coords.still(engine, point, tip, logs)):
        return [], True
    for index, item in enumerate(walked):
        if cut_run(item):
            return walked[: index + 1], True
    # After the last walked log the same: the walked logs restore a moment up to the newest still one.
    if walked and any(cut_run(item) for item in coords.still(engine, point, tip, logs, walked)):
        return walked, True
    if why == "none":
        on_line = [c for _i, c, _v in logs if coords.same_line(tip, c)]
        if any(c.last > point for c in on_line):
            raise ChainRefused(f"{who}: no log holds {word} {point}, where the chain's last base rolls forward from "
                               "- the log it needs is not backed up there. Nothing was copied.")
        return [], False
    if why == "invalid":
        raise ChainRefused(f"{who}: a log of the chain is not valid ({_describe(stopped)}) - recovery would stop "
                           "there. Nothing was copied.")
    if why == "gap" and to_latest:
        raise ChainRefused(f"{who}: the logs have a hole after {_describe(walked[-1])} - the next one begins later "
                           f"({_describe(stopped)}); recovery to the newest would stop at the hole and open on an "
                           "older state. Nothing was copied.")
    if why == "gap":
        raise ChainRefused(f"{who}: the logs have a hole after {_describe(walked[-1])}, before the moment was "
                           "passed - recovery cannot reach it. Nothing was copied.")
    return walked, False


def _describe(item: Any) -> str:
    if isinstance(item, dict):
        return _name(item)
    if isinstance(item, tuple) and item and isinstance(item[0], dict):
        return _name(item[0]) + (f" +{len(item) - 1}" if len(item) > 1 else "")
    return str(item)


# --------------------------------------------------------------------------- #
# PostgreSQL
# --------------------------------------------------------------------------- #
@dataclass
class _Base:
    folder: str
    kind: str              # FULL_BASE | INCR_BASE
    rows: list[dict[str, Any]]
    started: datetime | None
    ended: datetime | None
    coords: coords.Coordinates
    placed: bool           # its own catalogued coordinates


def _bases(rows: list[dict[str, Any]], where: str) -> list[_Base]:
    folders: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        kind = str(row.get("file_type") or "").upper()
        if kind in ("FULL_BASE", "INCR_BASE", "MANIFEST"):
            folders.setdefault(_name(row).split("/", 1)[0], []).append(row)
    found = []
    for folder, members in folders.items():
        if not all(_held(row, where) for row in members):
            continue
        kinds = {str(row.get("file_type")).upper() for row in members} - {"MANIFEST"}
        if len(kinds) != 1:
            raise ChainNotPlaced(f"{folder}: its catalogued files say {sorted(kinds) or 'no kind'} - a base backup is "
                                 "one FULL_BASE or one INCR_BASE.")
        kind = kinds.pop()
        placed_rows = [row for row in members if row.get("chain_first") is not None]
        c = coords.of(placed_rows[0]) if placed_rows else coords.NONE
        ends = [e for e in (_at(row.get("backup_ended_at")) for row in members) if e is not None]
        starts = [e for e in (_at(row.get("backup_started_at")) for row in members) if e is not None]
        found.append(_Base(folder=folder, kind=kind, rows=members, started=min(starts) if starts else None,
                           ended=max(ends) if ends else None, coords=c, placed=c.first is not None))
    return found


def _unplaced_note(unplaced: list[str], what: str) -> str:
    return (f"{len(unplaced)} {what} with no position in the catalog left out "
            f"({', '.join(unplaced[:6])}{' ...' if len(unplaced) > 6 else ''}) - catalog-chain-coordinates fills them"
            if unplaced else "")


def _pg_chain(full: _Base, placed: list[_Base], moment: datetime | None) -> tuple[list[_Base], list[str]]:
    """The full and the incrementals joined onto it by position (ended by ``moment``), and what was left out. An
    incremental that names no base (no ``INCREMENTAL FROM LSN`` in the catalog) is left out and named like an
    unplaced base (2.5.0.1) - never joined by its time: the WAL rolls on from the last one joined by position."""
    candidates = sorted((b for b in placed if b.kind == "INCR_BASE" and coords.same_line(full.coords, b.coords)
                         and b.coords.first > full.coords.first
                         and (moment is None or (b.ended is not None and b.ended <= moment))),
                        key=lambda b: b.coords.first)
    found = coords.restore_set("postgresql", (full, full.coords), [(b, b.coords) for b in candidates], [],
                               cumulative=False)
    blank = {id(b) for b in found.unplaced}
    notes = [f"{diff.folder} left out: {why}" for diff, why in found.passed if id(diff) not in blank]
    if blank:
        notes.append(_unplaced_note(sorted(b.folder for b in found.unplaced), "incremental(s)"))
    return [full, *found.diffs], notes


def _pg_window(placed: list[_Base], segments: list[tuple[Any, coords.Coordinates, bool]],
               previous: dict[int, datetime]) -> tuple[datetime, datetime] | None:
    """Each point of each placed chain - the full, then each incremental joined on - with the latest moment the WAL
    walked from it certainly passes (:func:`_window`)."""
    points = []
    for full in (b for b in placed if b.kind == "FULL_BASE"):
        for member in _pg_chain(full, placed, None)[0]:
            walked = _reach("postgresql", member.coords, segments)
            points.append((member.ended, _until_all(walked, lambda row: int(row["backup_run_id"])
                                                    if row.get("backup_run_id") is not None else None, previous)))
    return _window(points)


def choose_postgresql(rows: list[dict[str, Any]], runs: list[dict[str, Any]], *, moment: datetime | None = None,
                      where: str = REPOSITORY, server_id: str = "") -> Chosen:
    """The bases and WAL a PostgreSQL restore of ``server_id`` to ``moment`` (naive UTC; ``None``: the newest)
    copies, from the catalog's ``rows`` of that server and its backup ``runs``."""
    who = server_id or "the source"
    engine = "postgresql"
    every = _bases(rows, where)
    # Only the bases with their position (1.605): one without is left out and named, never placed by its name or
    # time - the chain is proven by the positions of the ones it takes, the WAL walked on from the last of them.
    placed = [b for b in every if b.placed]
    unplaced = sorted(b.folder for b in every if not b.placed)
    wal_rows = [row for row in rows if str(row.get("file_type")).upper() == "WAL"]
    wal_run_ids = {int(row["backup_run_id"]) for row in wal_rows if row.get("backup_run_id") is not None}
    wal_runs = [run for run in runs if int(run["backup_run_id"]) in wal_run_ids]
    segments = [(row, coords.of(row), True) for row in wal_rows
                if _held(row, where) and coords.of(row).is_log and not coords.no_place("WAL", _base_name(row))]
    # A segment with no range in the catalog has no place (2.5.0.1): never walked by its name's order - the walk
    # stops where the ranges stop, and the plan names it.
    blank_wal = sorted(_base_name(row) for row in wal_rows if _held(row, where) and not coords.of(row).is_log
                       and not coords.no_place("WAL", _base_name(row)))
    window = _pg_window(placed, segments, _previous_starts(wal_runs))
    asked = "the newest" if moment is None else f"{moment:%Y-%m-%d %H:%M:%S} UTC"
    bases = [b for b in placed if moment is None or (b.ended is not None and b.ended <= moment)]
    if not any(b.kind == "FULL_BASE" for b in bases):
        if not any(b.kind == "FULL_BASE" for b in placed) and unplaced:
            raise ChainNotPlaced(f"{who}: no full base backup with its WAL position in the catalog - "
                                 + _unplaced_note(unplaced, "base backup(s)")
                                 + " (read from each base's backup_manifest). Nothing was copied.")
        if moment is not None and window is not None:
            raise _outside(who, moment, _span(window))
        raise ChainRefused(f"{who}: no full base backup at {'the ' + where if where == REPOSITORY else 'the server'}"
                           + ("" if moment is None else f" that had ended by {asked}")
                           + " - there is no chain to restore from. Nothing was copied.")
    _hold_to_window(who, moment, window)

    full = max((b for b in bases if b.kind == "FULL_BASE"), key=lambda b: b.coords.first)
    members, notes = _pg_chain(full, placed, moment)
    if unplaced:
        notes.append(_unplaced_note(unplaced, "base backup(s)"))
    if blank_wal:
        notes.append(_unplaced_note(blank_wal, "WAL segment(s)"))
    tip = members[-1].coords
    joined = "joined by position (each incremental's INCREMENTAL FROM LSN is the start of the one before)"
    cut = _runs_after(wal_runs, moment)
    walked, reached = _walk_logs(engine, tip, segments,
                                 cut_run=lambda row: row.get("backup_run_id") is not None
                                 and int(row["backup_run_id"]) in cut,
                                 to_latest=moment is None, word="WAL position", who=who)
    if moment is not None and not reached:
        raise _outside(who, moment, _span(window))
    timelines = [row for row in wal_rows if _held(row, where) and _TIMELINE_HISTORY.match(_base_name(row))]
    include = [f"base/{b.folder}/" for b in members] + [f"wal/{_base_name(row)}" for row in walked] \
        + [f"wal/{_base_name(row)}" for row in timelines]
    paths = [f"base/{_name(row)}" for b in members for row in b.rows] \
        + [f"wal/{_base_name(row)}" for row in walked + timelines]
    first = _base_name(walked[0]) if walked else ""
    last_log = _base_name(walked[-1]) if walked else ""
    said = (f"{len(members)} base backup(s) {members[0].folder}"
            + (f" .. {members[-1].folder}" if len(members) > 1 else "") + f", {joined}"
            + f"; {len(walked)} WAL segment(s) from {_lsn_text(tip.first)}"
            + (f" ({first} .. {last_log})" if walked else "")
            + (f", to the first one certainly archived after {asked}" if reached
               else (", to the newest archived" if moment is None
                     else f", to the newest archived - {asked} is not certainly passed by any"))
            + (f"; {len(timelines)} timeline history file(s)" if timelines else "")
            + ("; " + "; ".join(notes) if notes else "")
            + (f"; the valid backups restore to a moment {_span(window)}" if window else ""))
    line = Line(database="", files=tuple(
        LineFile(path=f"base/{b.folder}", name=b.folder, kind=b.kind, first=b.coords.first, last=b.coords.last,
                 checkpoint=b.coords.checkpoint, diff_base=b.coords.diff_base, ended=_stamp(b.ended))
        for b in members) + tuple(_line_file(row, path=f"wal/{_base_name(row)}") for row in walked),
        # A moment is always met here (one not met was refused above): the recovery target stops in the last segment.
        moment=_stamp(moment), stop=moment is not None,
        beside=tuple(_line_file(row, path=f"wal/{_base_name(row)}") for row in timelines), left_out=tuple(notes))
    return Chosen(engine=engine, include=tuple(include), paths=tuple(paths), members=tuple(b.folder for b in members),
                  logs=len(walked), first_log=first, last_log=last_log, reached=reached, said=said,
                  window=_span(window), lines=(line,))


# --------------------------------------------------------------------------- #
# Oracle
# --------------------------------------------------------------------------- #
_LEVELS = ("RMAN_L0", "RMAN_L1")
_AUTOBACKUPS = ("CONTROLFILE", "SPFILE")


def _control_of(who: str, rows: list[dict[str, Any]], ends: dict[int, datetime], moment: datetime | None, where: str,
                asked: str) -> tuple[list[dict[str, Any]], int]:
    """The controlfile and spfile pieces a duplicate of the chain starts from, and the run that wrote them (2.2.0.9):
    those of the newest run of the chain that had ended by ``moment`` - the newest run when restoring to the newest.

    A control file carries no SCN: DUPLICATE ... UNTIL TIME restores one written at or before its point (a newer one
    alone is RMAN-06024) and catalogs every other piece in its BACKUP LOCATION itself, and the duplicate names no
    SPFILE. Every run writes them; restore 21724 copied all of them from the level 0's start - 57 control file and 21
    spfile pieces, nearly half of its 2.8 GB - and on the chain to 2026-12-18 03:11Z 7.0 of 9.05 GB were these
    copies. A run's own end is the latest its pieces were written, so one ended by the point wrote them by it. The
    run whose pieces are not all held is refused by name, never replaced by an older run's."""
    eligible = [run_id for run_id, ended in ends.items() if moment is None or ended <= moment]
    pieces = [row for row in rows if str(row.get("file_type")).upper() in _AUTOBACKUPS
              and row.get("backup_run_id") is not None]
    holding = [run_id for run_id in eligible if any(int(row["backup_run_id"]) == run_id for row in pieces)]
    if not holding:
        raise ChainRefused(f"{who}: no run of the chain that had ended by {asked if moment is not None else 'its end'} "
                           "wrote a controlfile backup - a duplicate has none to start from. Nothing was copied.")
    run_id = max(holding, key=lambda run: (ends[run], run))
    own = [row for row in pieces if int(row["backup_run_id"]) == run_id]
    missing = sorted(_base_name(row) for row in own if not _held(row, where))
    if missing:
        raise ChainRefused(f"{who}: the controlfile/spfile backup of backup run {run_id}, the newest of the chain by "
                           f"{asked if moment is not None else 'its end'}, is not where the copy reads it - "
                           f"{', '.join(missing)}. Nothing was copied.")
    return own, run_id


@dataclass
class _Level:
    run_id: int
    kind: str
    rows: list[dict[str, Any]]
    ended: datetime | None
    coords: coords.Coordinates


def _oracle_levels(rows: list[dict[str, Any]], runs: dict[int, dict[str, Any]], where: str) -> tuple[list[_Level], list[_Level]]:
    """``(placed, unplaced)`` level 0 / 1 backups, one per run: its checkpoint the smallest of its datafile
    pieces', its incremental SCN the smallest of its level 1 pieces', its incarnation the largest."""
    by_run: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        if str(row.get("file_type") or "").upper() in _LEVELS and row.get("backup_run_id") is not None:
            by_run.setdefault(int(row["backup_run_id"]), []).append(row)
    placed, unplaced = [], []
    for run_id, members in by_run.items():
        # Only a finished run's pieces, all of them held where the copy reads: anything less is not a backup.
        if run_id not in runs or not all(_held(row, where) for row in members):
            continue
        kinds = {str(r.get("file_type")).upper() for r in members}
        if len(kinds) != 1:
            raise ChainNotPlaced(f"backup run {run_id}: its pieces say {sorted(kinds)} - one run is one level.")
        kind = kinds.pop()
        ended = _at(runs[run_id].get("ended_at"))
        # The run's pieces are one backup (2.6.0.4): the same reading the restore page and the backup page take.
        backup = coords.backup_of("oracle", [coords.of(row) for row in members])
        if backup.checkpoint is None:
            unplaced.append(_Level(run_id, kind, members, ended, coords.NONE))
            continue
        if kind != "RMAN_L1":
            backup = replace(backup, diff_base=None)
        placed.append(_Level(run_id, kind, members, ended, backup))
    return placed, unplaced


def _oracle_chain(base: _Level, usable: list[_Level]) -> tuple[list[_Level], list[str]]:
    """The level 0 and the level 1s that apply onto it in turn, by SCN."""
    level1s = sorted((lv for lv in usable if lv.kind == "RMAN_L1" and coords.same_line(base.coords, lv.coords)
                      and lv.coords.checkpoint > base.coords.checkpoint), key=lambda lv: lv.coords.checkpoint)
    members = [base]
    notes = []
    for lv in level1s:
        # A level 1 holds the blocks changed after its incremental SCN: it applies when that SCN is at or after the
        # level 0's checkpoint and not past where the chain has reached (1.605) - a differential one onto the level 1
        # before it, a cumulative one onto the level 0. One whose incremental SCN lies past the chain's last
        # checkpoint follows a level 1 that is not here (left out for having no SCN, not held): applying it would
        # skip the blocks changed in between, so it is left out too and the archived logs roll on from the last.
        tip = members[-1].coords.checkpoint
        if lv.coords.diff_base is not None and base.coords.checkpoint <= lv.coords.diff_base <= tip:
            members.append(lv)
        else:
            notes.append(f"run {lv.run_id} left out: its incremental SCN {lv.coords.diff_base} does not follow this "
                         f"chain (checkpoint {tip})")
    return members, notes


def choose_oracle(rows: list[dict[str, Any]], runs: list[dict[str, Any]], *, moment: datetime | None = None,
                  where: str = REPOSITORY, server_id: str = "") -> Chosen:
    """The RMAN pieces a restore of ``server_id`` to ``moment`` (naive UTC; ``None``: the newest) copies, by SCN."""
    who = server_id or "the source"
    engine = "oracle"
    asked = "the newest" if moment is None else f"{moment:%Y-%m-%d %H:%M:%S} UTC"
    by_id = {int(run["backup_run_id"]): run for run in runs}
    # Only the runs with their SCN (1.605): one without is left out and named, never placed by its time.
    placed, unplaced = _oracle_levels(rows, by_id, where)
    # One log item per archivelog SET: its pieces share the set's range, and all of them travel together.
    sets: dict[tuple[int, int, int, int | None, int], list[dict[str, Any]]] = {}
    # An archivelog piece with no range (a set of two redo threads, written before 2.2) or no sequence (2.6.0.4) has
    # no place (2.5.0.1): never walked by its time nor joined by SCN - the walk stops there, and the plan names it.
    blank_logs: list[str] = []
    for row in rows:
        if str(row.get("file_type") or "").upper() != "ARCHIVELOG" or not _held(row, where):
            continue
        c = coords.of(row)
        if coords.placed_log(engine, c) and row.get("backup_run_id") is not None:
            sets.setdefault((int(row["backup_run_id"]), c.first, c.last, c.timeline,
                             coords.thread_of(engine, c)), []).append(row)
        else:
            blank_logs.append(_base_name(row))
    logs = [(tuple(members_), coords.of(members_[0]), True) for members_ in sets.values()]
    log_runs = [run for run in runs if int(run["backup_run_id"]) in {key[0] for key in sets}]
    previous = _previous_starts(log_runs)
    records = _redo_records(runs)
    points = []
    for level0 in (lv for lv in placed if lv.kind == "RMAN_L0"):
        for member in _oracle_chain(level0, placed)[0]:
            ends = _reach(engine, member.coords, logs)
            closed = coords.closed_until(engine, ends, logs, records)
            points.append((member.ended, _until_all(ends, lambda item: int(item[0]["backup_run_id"]), previous,
                                                    closed)))
    window = _window(points)
    usable = [lv for lv in placed if moment is None or (lv.ended is not None and lv.ended <= moment)]
    level0s = [lv for lv in usable if lv.kind == "RMAN_L0"]
    if not level0s:
        if moment is not None and window is not None:
            raise _outside(who, moment, _span(window))
        raise ChainNotPlaced(f"{who}: no level 0 with its checkpoint SCN in the catalog"
                             + ("" if moment is None else f" that had ended by {asked}")
                             + ("; " + _unplaced_note([str(lv.run_id) for lv in unplaced], "backup run(s)")
                                if unplaced else "") + ".")
    _hold_to_window(who, moment, window)
    base = max(level0s, key=lambda lv: lv.coords.checkpoint)
    members, notes = _oracle_chain(base, usable)
    if unplaced:
        notes.append(_unplaced_note(sorted(str(lv.run_id) for lv in unplaced), "backup run(s)"))
    if blank_logs:
        notes.append(_unplaced_note(sorted(set(blank_logs)), "archivelog piece(s)"))
    tip = members[-1].coords
    cut = _runs_after(log_runs, moment)
    walked, reached = _walk_logs(engine, tip, logs, cut_run=lambda item: int(item[0]["backup_run_id"]) in cut,
                                 to_latest=moment is None, word="SCN", who=who, moment=moment, records=records)
    if moment is not None and not reached:
        raise _outside(who, moment, _span(window))
    run_ids = {m.run_id for m in members} | {int(item[0]["backup_run_id"]) for item in walked}
    ends = {run_id: _at(by_id[run_id].get("ended_at")) for run_id in run_ids}
    if None in ends.values():
        raise ChainNotPlaced(f"{who}: a run of the chain has no recorded end - its controlfile backup cannot be "
                             "placed. Nothing was copied.")
    autobackups, control_run = _control_of(who, rows, ends, moment, where, asked)
    chosen_rows = [row for m in members for row in m.rows] + [row for item in walked for row in item] + autobackups
    names: list[str] = []
    for row in chosen_rows:
        if _base_name(row) not in names:
            names.append(_base_name(row))
    if not names:
        raise ChainRefused(f"{who}: the chain read by SCN holds no piece. Nothing was copied.")
    first_log = _describe(walked[0]) if walked else ""
    last_log = _describe(walked[-1]) if walked else ""
    said = (f"level 0 of backup run {base.run_id} (checkpoint SCN {base.coords.checkpoint})"
            + (f" + {len(members) - 1} level 1 joined by SCN" if len(members) > 1 else "")
            + f"; {len(walked)} archivelog set(s) walked by SCN from {tip.checkpoint}"
            + (f", to the first one certainly backed up after {asked}" if reached
               else (", to the newest backed up" if moment is None
                     else f", to the newest backed up - {asked} is not certainly passed by any"))
            + f"; {len(autobackups)} controlfile/spfile piece(s) of backup run {control_run} - {len(names)} piece(s)"
            + ("; " + "; ".join(notes) if notes else "")
            + (f"; the valid backups restore to a moment {_span(window)}" if window else ""))
    line = Line(database="", files=tuple(_line_file(row, path=_base_name(row)) for m in members for row in m.rows)
                + tuple(_line_file(row, path=_base_name(row)) for item in walked for row in item),
                # RMAN applies the pieces itself; UNTIL TIME is the stop, met (one not met was refused above).
                moment=_stamp(moment), stop=moment is not None,
                beside=tuple(_line_file(row, path=_base_name(row)) for row in autobackups), left_out=tuple(notes))
    return Chosen(engine=engine, include=tuple(names), paths=tuple(names),
                  members=tuple(str(run_id) for run_id in sorted(run_ids)), logs=len(walked), first_log=first_log,
                  last_log=last_log, reached=reached, said=said, window=_span(window), lines=(line,))


# --------------------------------------------------------------------------- #
# SQL Server
# --------------------------------------------------------------------------- #
_SQL_KINDS = ("FULL", "DIFF", "LOG")


def _relative(row: dict[str, Any], root: str) -> str | None:
    """The file's recorded host path under ``root`` (the entry's backup folder), ``/``-separated - ``None`` when it is
    not under it. A Windows path compares without case, as Windows does."""
    path = str(row.get("host_path") or row.get("file_path") or "").replace("\\", "/")
    base = str(root or "").replace("\\", "/").rstrip("/")
    if not path or not base:
        return None
    windows = len(base) > 1 and base[1] == ":"
    head, rest = path[: len(base) + 1], path[len(base) + 1:]
    same = head.lower() == (base + "/").lower() if windows else head == base + "/"
    return rest if same and rest else None


def choose_sqlserver(rows: list[dict[str, Any]], runs: list[dict[str, Any]], *, moment: datetime | None = None,
                     where: str = REPOSITORY, server_id: str = "", root: str = "",
                     databases: Iterable[str] = ()) -> Chosen:
    """The full, differential and logs of each database a SQL Server restore of ``server_id`` to ``moment`` (naive
    UTC; ``None``: the newest) copies, by LSN. ``databases``: the ones the entry restores (by the name the backup
    carries); empty, every database the catalog holds a full of - one with no full by the moment was not there yet,
    and is said, not restored. ``root``: the entry's backup folder, which each path is copied relative to."""
    who = server_id or "the source"
    engine = "sqlserver"
    asked = "the newest" if moment is None else f"{moment:%Y-%m-%d %H:%M:%S} UTC"
    del runs  # A SQL Server file carries its own end: no sweep is read for where its logs stop.
    by_db: dict[str, dict[str, list[dict[str, Any]]]] = {}
    names: dict[str, str] = {}
    for row in rows:
        kind = str(row.get("file_type") or "").upper()
        database = str(row.get("database_name") or "")
        if kind in _SQL_KINDS and database and _held(row, where):
            by_db.setdefault(database.lower(), {k: [] for k in _SQL_KINDS})[kind].append(row)
            names.setdefault(database.lower(), database)
    wanted = [str(name) for name in databases if str(name).strip()]
    if wanted:
        absent = [name for name in wanted if name.lower() not in by_db]
        if absent:
            raise ChainRefused(f"{who}: no backup of {', '.join(absent)} at {'the ' + where if where == REPOSITORY else 'the server'}"
                               " - there is no chain to restore from. Nothing was copied.")
        keys = [name.lower() for name in wanted]
    else:
        keys = sorted(by_db)
    if not keys:
        raise ChainRefused(f"{who}: no SQL Server backup at {'the ' + where if where == REPOSITORY else 'the server'}. "
                           "Nothing was copied.")

    def ended(row: dict[str, Any]) -> datetime | None:
        return _at(row.get("backup_ended_at"))

    def by_moment(row: dict[str, Any]) -> bool:
        return moment is None or ((end := ended(row)) is not None and end <= moment)

    def chain(files: dict[str, list[dict[str, Any]]], full: dict[str, Any], limit: datetime | None) -> Any:
        full_c = coords.of(full)
        diffs = sorted((row for row in files["DIFF"] if (limit is None or ((end := ended(row)) is not None
                                                                           and end <= limit))
                        and coords.of(row).first > full_c.first), key=lambda row: coords.of(row).first)
        return coords.restore_set(engine, (full, full_c), [(row, coords.of(row)) for row in diffs], [],
                                  cumulative=True)

    def _still(tip: coords.Coordinates, logs: list[tuple[Any, coords.Coordinates, bool]],
               walked: list[Any]) -> list[Any]:
        point = coords.roll_from(engine, tip)
        return coords.still(engine, point, tip, logs, walked) if point is not None else []

    def db_window(files: dict[str, list[dict[str, Any]]]) -> tuple[datetime, datetime] | None:
        """Each full, and each differential on it, with the end of the last log walked from it (:func:`_window`) -
        with no log backup at all (simple recovery), from its first full to its newest full or differential."""
        logs = [(row, coords.of(row), True) for row in files["LOG"]]
        if not logs:
            ends = [end for kind in ("FULL", "DIFF") for row in files[kind] if (end := ended(row)) is not None]
            firsts = [end for row in files["FULL"] if (end := ended(row)) is not None]
            return (min(firsts), max(ends)) if firsts else None
        points = []
        for full in files["FULL"]:
            full_c = coords.of(full)
            # A differential holds every change since its full: each one on this full is a point of its own.
            members = [full] + [row for row in files["DIFF"] if coords.of(row).diff_base == full_c.checkpoint]
            for member in members:
                walked = list(_reach(engine, coords.of(member), logs)[0].walked)
                # The logs that show nothing changed where the walk ends reach the moment they were taken (2.3).
                walked = walked + _still(coords.of(member), logs, walked)
                points.append((ended(member), max([end for row in walked if (end := ended(row)) is not None],
                                                  default=None)))
        return _window(points)

    ordered: list[dict[str, Any]] = []
    db_lines: list[tuple[str, list[dict[str, Any]], bool, list[dict[str, Any]], list[str]]] = []
    lines: list[str] = []
    skipped: list[str] = []
    windows: list[str] = []
    reached_all = True
    for key in keys:
        name = names[key]
        every = by_db[key]
        # Only the backups with their LSN (1.605): one without is left out and named - a log left out leaves a hole
        # the walk refuses, a full or differential left out is one the chain is built without. "With its LSN" is
        # the place its kind needs (``chain_coordinates.placed``, 2.5.0.1): a log its whole range - one with a last
        # LSN but no first was kept here and then dropped by the walk unnamed - a differential the base it names;
        # a full or differential its first LSN too, which orders it.
        files = {kind: [row for row in every[kind] if coords.placed(kind, coords.of(row))
                        and (kind == "LOG" or coords.of(row).first is not None)] for kind in _SQL_KINDS}
        unplaced = sorted(_name(row) for kind in _SQL_KINDS for row in every[kind] if row not in files[kind])
        window = db_window(files)
        windows.append(f"{name} {_span(window) or 'none'}")
        fulls = [row for row in files["FULL"] if by_moment(row)]
        if not fulls:
            if not files["FULL"] and unplaced:
                raise ChainNotPlaced(f"{who}: {name}: no full backup with its LSN in the catalog - "
                                     + _unplaced_note(unplaced, "backup(s)") + ". Nothing was copied.")
            if wanted or window is None:
                if moment is not None and window is not None:
                    raise _outside(f"{who}: {name}", moment, _span(window))
                if wanted:
                    raise ChainRefused(f"{who}: {name}: no full backup at "
                                       f"{'the ' + where if where == REPOSITORY else 'the server'} - there is no chain "
                                       "to restore from. Nothing was copied.")
            skipped.append(f"{name} (it restores to a moment {_span(window) or 'none'})")
            continue
        _hold_to_window(f"{who}: {name}", moment, window)
        full = max(fulls, key=lambda row: coords.of(row).checkpoint)
        found = chain(files, full, moment)
        if found.unplaced:
            # Never met: ``files`` holds placed backups only. Were one handed, it would have no place - refused by
            # name, never applied by its time (2.5.0.1).
            raise ChainNotPlaced(f"{who}: {name}: "
                                 + _unplaced_note(sorted(_name(row) for row in found.unplaced), "backup(s)")
                                 + ". Nothing was copied.")
        applied = [full, *found.diffs]
        tip = coords.of(applied[-1])
        logs = [(row, coords.of(row), True) for row in files["LOG"]]
        # A log that ends AT the moment reaches it too (2.7.0.11): the window says its end is a moment the backups
        # restore to, and the line then ends with it - no STOPAT, the database as it stood at that log's end. It was
        # refused as outside a window it was inside.
        walked, reached = _walk_logs(engine, tip, logs,
                                     cut_run=lambda row: moment is not None and (end := ended(row)) is not None
                                     and end >= moment,
                                     to_latest=moment is None, word="LSN", who=f"{who}: {name}")
        if moment is not None and not reached and files["LOG"]:
            raise _outside(f"{who}: {name}", moment, _span(window))
        reached_all = reached_all and (reached or moment is None)
        ordered += applied + walked
        # Why no log (or no later log) is applied where the database wrote nothing (2.3): said, never silent.
        quiet = _still(tip, logs, walked)
        # The stop rides on the last log only when that log ends past the moment (it was cut there). Reached through
        # a still log, or with no log at all, the line's end is the moment's state: no STOPAT - one past the last
        # log applied leaves SQL Server RESTORING (Msg 4326).
        db_lines.append((name, applied + walked,
                         bool(moment is not None and walked and (end := ended(walked[-1])) is not None and end > moment),
                         quiet, [f"{_name(item)} left out: {why}" for item, why in found.passed]
                         + ([_unplaced_note(unplaced, "backup(s)")] if unplaced else [])))
        last = (walked or applied)[-1]
        newest = max((end for row in quiet if (end := ended(row)) is not None), default=None)
        still_note = (f"; the {len(quiet)} log(s) after {_name(last)} end at its LSN "
                      f"{coords.of(last).last}: nothing was written after it"
                      + (f" until {newest:%Y-%m-%d %H:%M:%S} UTC" if newest is not None else "")
                      + " - not applied" if quiet else "")
        lines.append(f"{name}: full {_name(full)}" + (f" + diff {_name(found.diffs[0])}" if found.diffs else "")
                     + f" + {len(walked)} log(s)" + still_note
                     + ("" if files["LOG"] else " (no log backup: to the newest full or differential by the moment)")
                     + "".join(f"; {_name(item)} left out: {why}" for item, why in found.passed)
                     + (f"; {_unplaced_note(unplaced, 'backup(s)')}" if unplaced else ""))
    paths: list[str] = []
    relative: dict[int, str] = {}
    for row in ordered:
        rel = _relative(row, root)
        if rel is None:
            raise ChainRefused(f"{who}: {_name(row)} was recorded at {row.get('host_path') or row.get('file_path')}, "
                               f"not under the entry's backup folder {root} - its copy cannot be found. Nothing was "
                               "copied.")
        paths.append(rel)
        relative[id(row)] = rel
    db_line_objects = tuple(
        Line(database=name, files=tuple(_line_file(row, path=relative[id(row)]) for row in applied_rows),
             moment=_stamp(moment), stop=stop,
             still=tuple(_line_file(row, path=_relative(row, root) or _name(row)) for row in quiet_rows),
             left_out=tuple(notes))
        for name, applied_rows, stop, quiet_rows, notes in db_lines)
    if not paths:
        if moment is not None:
            raise _outside(who, moment, "; ".join(windows))
        raise ChainRefused(f"{who}: no database of the restore had a full backup by {asked} - "
                           f"{'; '.join(skipped)}. Nothing was copied.")
    said = ("read by LSN - " + "; ".join(lines)
            + (f"; to the first log that ended after {asked}" if moment is not None else "; to the newest log")
            + (f"; no full backup by {asked}, not restored: {', '.join(skipped)}" if skipped else "")
            + f"; the valid backups restore to a moment: {'; '.join(windows)}")
    return Chosen(engine=engine, include=tuple(paths), paths=tuple(paths), members=tuple(paths),
                  logs=sum(1 for row in ordered if str(row.get("file_type")).upper() == "LOG"),
                  first_log="", last_log="", reached=moment is not None and reached_all, said=said,
                  window="; ".join(windows), lines=db_line_objects)


def missing(chosen: Chosen, listed: Iterable[str]) -> list[str]:
    """The chosen files the source's listing (relative paths) does not hold - a ``.age`` answers its plain name, and
    a folder catalogued as one row is held by any file under it."""
    held: set[str] = set()
    for path in listed:
        rel = str(path or "").replace("\\", "/").strip("/")
        rel = rel[: -len(_AGE)] if rel.endswith(_AGE) else rel
        held.add(rel)
        parts = rel.split("/")
        held.update("/".join(parts[:n]) for n in range(1, len(parts)))
    return [path for path in chosen.paths if path.strip("/") not in held]


def choose(engine: str, rows: list[dict[str, Any]], runs: list[dict[str, Any]], *, moment: datetime | None = None,
           where: str = REPOSITORY, server_id: str = "", root: str = "", databases: Iterable[str] = ()) -> Chosen:
    """:func:`choose_postgresql`, :func:`choose_oracle` or :func:`choose_sqlserver` - ``ChainNotPlaced`` for any other
    engine.

    A file the scrub found ``damaged`` (2026-12-18: on its server, its bytes could not be read) is never held, so no
    chain takes it; what the plan or its refusal says names it - the file, the host's words, and for a log the
    point-in-time window its loss breaks (``integrity.chain_gap``) - so a hole the walk refuses is never a hole
    nobody can explain."""
    engine = str(engine or "").strip().lower()
    wanted = {str(name).lower() for name in databases if str(name).strip()}
    note = _damage_note([row for row in rows if str(row.get("state") or "").lower() == "damaged"
                         and (not wanted or str(row.get("database_name") or "").lower() in wanted)], rows, runs, where)
    try:
        if engine in ("postgresql", "postgres"):
            chosen = choose_postgresql(rows, runs, moment=moment, where=where, server_id=server_id)
        elif engine == "oracle":
            chosen = choose_oracle(rows, runs, moment=moment, where=where, server_id=server_id)
        elif engine in ("sqlserver", "mssql"):
            chosen = choose_sqlserver(rows, runs, moment=moment, where=where, server_id=server_id, root=root,
                                      databases=databases)
        else:
            raise ChainNotPlaced(f"{engine or 'this engine'}: its restore chain is not read by position here.")
    except (ChainNotPlaced, ChainRefused) as exc:
        if note:
            raise type(exc)(f"{exc} {note}") from exc
        raise
    return replace(chosen, said=f"{chosen.said}; {note}") if note else chosen


@dataclass(frozen=True)
class Damage:
    """One damaged file and what its loss breaks: ``gap`` (``integrity.chain_gap``) the window no restore reaches, or
    ``whole`` the sentence why its chain is whole without it. Neither for a full, a differential, or a log whose
    repository copy is proven."""

    row: dict[str, Any]
    gap: dict[str, Any] | None
    whole: str


def damage(file_ids: Iterable[int], rows: list[dict[str, Any]], runs: list[dict[str, Any]]) -> list[Damage]:
    """What the loss of each of ``file_ids`` breaks, from the same ``rows`` and ``runs`` a restore chooses its chain
    from (``BackupCatalogStore.position_rows``).

    The one procedure for it (2.7.0.57, the operator, 2026-12-22: *it has to come from the command or the procedure that
    already gets the backup and restore chain*): the restore's plan says it, and the server and fleet pages show it.
    The pages read the damaged files by a query of their own, which left the chain columns out: a log whose LSNs the
    catalog holds was said to have none, and stood CRITICAL on both pages while it had broken nothing. A file that is
    not among ``rows`` is refused - it is never judged from less than its catalog row."""
    from dbabrain.lib import integrity

    started = {run.get("backup_run_id"): run.get("started_at") for run in runs}
    rows = [{**row, "run_started_at": started.get(row.get("backup_run_id"))} for row in rows]
    of_id = {row["file_id"]: row for row in rows}
    found = []
    for file_id in file_ids:
        if file_id not in of_id:
            raise ChainRefused(f"backup file {file_id} is not among the catalog's rows of its server: "
                               "what its loss breaks cannot be read.")
        row = of_id[file_id]
        found.append(Damage(row, integrity.chain_gap(row, rows), integrity.chain_whole_said(row, rows)))
    return found


def _damage_note(damaged: list[dict[str, Any]], rows: list[dict[str, Any]], runs: list[dict[str, Any]],
                 where: str) -> str:
    """What the damaged files mean to a restore read from ``where`` - empty when none is in its way. One proven on
    the repository is used from there, so a repository restore says nothing of it."""
    from dbabrain.lib import integrity

    if not damaged:
        return ""
    said: list[str] = []
    for lost in damage([row["file_id"] for row in damaged], rows, runs):
        row, gap, whole = lost.row, lost.gap, lost.whole
        copy = str(row.get("offload_state") or "").lower() == "verified"
        if where == REPOSITORY and copy:
            continue
        line = (f"{_name(row)} ({row.get('database_name') or '?'}, {row.get('file_type') or '?'}) is DAMAGED on its "
                f"server, not used - {str(row.get('damaged_why') or 'its bytes could not be read')[:200]}")
        if gap is not None:
            line += f"; {integrity.chain_gap_said(gap)}"
        elif copy:
            line += "; its repository copy is proven - a restore from the repository uses it"
        elif whole:
            line += f"; {whole}"
        said.append(line)
    return ("Damaged: " + " | ".join(said)) if said else ""
