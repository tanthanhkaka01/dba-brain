"""A backup file's place in its engine's log sequence - its chain coordinates (2.1.0).

The operator, 2026-12-11 (translated): *store first_lsn, last_lsn, checkpoint_lsn, database_backup_lsn,
differential_base_lsn when a backup file is catalogued, and compute the log chain by LSN instead of by date;
for PostgreSQL and Oracle too*. The case that asked for it: SQL Server, full A 7 days ago, full B 2 days ago,
full C 1 day ago, no log backup for 7 days, then log L. A full never breaks or truncates the log chain, so L
restores after A, after B and after C - read by the catalog's order, A's and B's days had "no log chain".

**Six columns, one meaning per engine** (``backup_files``, all nullable - a row catalogued before 2.1.0, or a
file its engine gave none for, has NULL and is read by the order rule as before):

================  ==========================  ===============================  ==============================
column            SQL Server (msdb.backupset)  PostgreSQL                        Oracle (v$backup_*)
================  ==========================  ===============================  ==============================
chain_first       first_lsn                   base: its earliest WAL-Ranges    archivelog set: min
                                              Start-LSN (START WAL LOCATION);  first_change#
                                              WAL segment: its first LSN
chain_last        last_lsn                    base: its latest End-LSN (STOP   archivelog set: max
                                              WAL LOCATION); WAL segment: the  next_change#
                                              first LSN of the next segment
chain_checkpoint  checkpoint_lsn              base: = chain_first, the point   level 0/1: min datafile
                                              an incremental names              checkpoint_change#
chain_base        database_backup_lsn         -                                -
chain_diff_base   differential_base_lsn       incremental: its parent's        level 1: max datafile
                                              earliest Start-LSN (INCREMENTAL  incremental_change#
                                              FROM LSN)
chain_timeline    -                           base: its last WAL-Ranges        resetlogs_change# (the
                                              Timeline; WAL: the name's        incarnation)
================  ==========================  ===============================  ==============================

**Stored as decimal digits, compared as integers here.** SQL Server's LSN is ``numeric(25,0)`` - wider than a
64-bit integer - and the store's ``NUMERIC`` is SQLite's ``REAL`` and a float when PostgreSQL's is read back
(``db.backend``): a float holds 15-16 digits and an LSN has 17 or more, so two different LSNs would read as one.
A PostgreSQL LSN ``X/Y`` is its 64-bit position (``X << 32 | Y``), so it compares as one number too. Text never
compared as text: ``as_int`` reads each.

**The rules a chain is read by** (:func:`holds`, :func:`follows`, :func:`parent_of`), each the engine's own:

* SQL Server (``RESTORE`` documentation, *Apply transaction log backups*; ``msdb.dbo.backupset``): the first log
  after a full or a diff is the one with ``first_lsn <= base.last_lsn <= last_lsn``; each next log begins where the
  one before ends (``first_lsn = previous last_lsn``). A full never breaks the chain - a log applies after *every*
  full whose last LSN it covers. A differential applies only onto the full whose ``checkpoint_lsn`` is its
  ``differential_base_lsn``.
* PostgreSQL (*Continuous Archiving and Point-in-Time Recovery*; ``backup_manifest``'s ``WAL-Ranges``;
  ``pg_basebackup --incremental``): a base backup is rolled forward by the WAL from its start LSN on, on its
  timeline - the segment holding the start (``first <= start < next``), then each next segment. A segment's name
  is ``TTTTTTTT`` (timeline) + the LSN's high word + the segment number in it, so its range is the name and the
  cluster's segment size (the file's own size: segments are archived whole and uncompressed). An incremental
  restores onto the backup whose manifest it named: PostgreSQL writes that manifest's earliest start LSN as its
  ``INCREMENTAL FROM LSN``. A timeline switch ends a chain read here: the ``.history`` file is not read.
* Oracle (``V$BACKUP_DATAFILE``, ``V$BACKUP_REDOLOG``; RMAN *Incremental Backups*): an archivelog applies from a
  level 0/1 on when its range holds the backup's checkpoint SCN (``first_change# <= scn < next_change#``), then
  each next log from the one before's ``next_change#``, in one incarnation (``resetlogs_change#``). A level 1
  holds the blocks changed after its ``incremental_change#``: it restores onto the newest level 0 or 1 whose
  checkpoint is at or before that SCN. More than one redo thread (RAC) is not read: no coordinates, the order
  rule. Data Pump and ``exp`` dumps are logical - no archivelog applies to them, and they carry none.

Pure: values in, values out. ``reports.restore_calendar`` reads the chains with it, and since 1.571 the
backup page's file chains (``reports.backup_catalog_sections.build_chains``) and the SQL Server restore planner
(``backup_restore.restore_by_id``) read a restore's set with :func:`restore_set` - one rule, three readers;
``lib.integrity`` reads a backup script's receipt with :func:`from_receipt`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

#: The columns, in the order a receipt's ``chain=`` field lists them.
COLUMNS = ("chain_first", "chain_last", "chain_checkpoint", "chain_base", "chain_diff_base", "chain_timeline")

#: Each engine's name for the numbers, on a page.
WORD = {"sqlserver": "LSN", "postgresql": "WAL position", "oracle": "SCN"}

#: A WAL segment is a power of two from 1 MiB to 1 GiB (``initdb --wal-segsize``).
_SEGMENT_SIZES = frozenset(1 << n for n in range(20, 31))


def as_int(value: Any) -> int | None:
    """A coordinate as an integer, exactly - ``None`` for nothing, zero or anything not a whole number.

    Zero is "not known": SQL Server answers 0 or NULL for a full's ``differential_base_lsn``, and no position in
    any engine's log is 0. A PostgreSQL ``X/Y`` LSN is read as its 64-bit position. A float is taken only when it
    is exact (below 2**53) - an LSN read through a float has already lost its last digits."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, Decimal):
        if value != value.to_integral_value():
            return None
        number = int(value)
    elif isinstance(value, float):
        if not value.is_integer() or abs(value) >= 2 ** 53:
            return None
        number = int(value)
    else:
        text = str(value).strip()
        if "/" in text:
            return pg_lsn(text)
        if text.endswith(".0"):
            text = text[:-2]
        if not text.isdigit():
            try:
                parsed = Decimal(text)
            except (InvalidOperation, ValueError):
                return None
            return as_int(parsed) if parsed.is_finite() else None
        number = int(text)
    return number if number > 0 else None


def as_text(value: Any) -> str | None:
    """A coordinate as the store holds it: decimal digits, or ``None``."""
    number = as_int(value)
    return str(number) if number is not None else None


def pg_lsn(text: Any) -> int | None:
    """``0/2000028`` -> its 64-bit position; ``None`` when it is not an LSN."""
    high, sep, low = str(text or "").strip().partition("/")
    if not sep:
        return None
    try:
        number = (int(high, 16) << 32) | int(low, 16)
    except ValueError:
        return None
    return number if number > 0 else None


def _wal_ranges(text: Any) -> list[tuple[int, int, int]]:
    """``(timeline, start, end)`` of a manifest's ``WAL-Ranges`` - the array, the ``"WAL-Ranges": [...]`` member
    or the whole manifest."""
    raw = str(text or "").strip()
    if not raw:
        return []
    if raw.startswith('"WAL-Ranges"'):
        raw = "{" + raw + "}"
    try:
        data = json.loads(raw)
    except ValueError:
        return []
    ranges = data.get("WAL-Ranges") if isinstance(data, dict) else data
    found = []
    for item in ranges if isinstance(ranges, list) else []:
        if not isinstance(item, dict):
            continue
        try:
            timeline = int(item["Timeline"])
        except (KeyError, TypeError, ValueError):
            continue
        start, end = pg_lsn(item.get("Start-LSN")), pg_lsn(item.get("End-LSN"))
        if timeline > 0 and start is not None and end is not None:
            found.append((timeline, start, end))
    return found


def postgresql_base(wal_ranges: Any, *, parent: Any = "") -> dict[str, str]:
    """A base backup's coordinates from its manifest's ``WAL-Ranges`` (and, for an incremental, its parent's):
    the earliest start, the latest end, the timeline it ended on; its checkpoint is its start - the point an
    incremental taken on it names. ``{}`` when the ranges cannot be read."""
    ranges = _wal_ranges(wal_ranges)
    if not ranges:
        return {}
    start = min(r[1] for r in ranges)
    found = {"chain_first": str(start), "chain_last": str(max(r[2] for r in ranges)),
             "chain_checkpoint": str(start), "chain_timeline": str(max(r[0] for r in ranges))}
    parents = _wal_ranges(parent)
    if parents:
        found["chain_diff_base"] = str(min(r[1] for r in parents))
    return found


def postgresql_wal(file_name: Any, size_bytes: Any) -> dict[str, str]:
    """A WAL segment's range from its name and its size - ``{}`` for anything that is not a whole segment
    (a ``.history``, a ``.backup`` history file, a ``.partial``, a compressed copy)."""
    name = str(file_name or "").replace("\\", "/").rsplit("/", 1)[-1].upper()
    size = as_int(size_bytes)
    if len(name) != 24 or any(c not in "0123456789ABCDEF" for c in name) or size not in _SEGMENT_SIZES:
        return {}
    timeline, high, segment = int(name[:8], 16), int(name[8:16], 16), int(name[16:], 16)
    if timeline <= 0 or segment >= (1 << 32) // size:
        return {}
    first = (high << 32) | (segment * size)
    return {"chain_first": str(first), "chain_last": str(first + size), "chain_timeline": str(timeline)}


def from_receipt(fields: dict[str, Any], *, file_type: str = "", file_name: str = "",
                 size_bytes: Any = None) -> dict[str, str]:
    """The coordinates a backup script's ``FILE`` line gives (``lib.integrity.parse_file_lines``):

    * ``chain=`` - the six columns in :data:`COLUMNS`' order, comma-separated, empty where unknown (SQL Server,
      Oracle);
    * ``wal_ranges=`` / ``parent_wal_ranges=`` - a base backup's manifest ``WAL-Ranges`` and its parent's
      (PostgreSQL);
    * a WAL segment's from its name and size, which the line already carries."""
    found: dict[str, str] = {}
    slots = str(fields.get("chain") or "").split(",")
    for column, value in zip(COLUMNS, slots):
        text = as_text(value)
        if text is not None:
            found[column] = text
    if fields.get("wal_ranges"):
        found.update(postgresql_base(fields.get("wal_ranges"), parent=fields.get("parent_wal_ranges") or ""))
    if str(file_type or "").upper() == "WAL" and not found:
        found.update(postgresql_wal(file_name, size_bytes))
    return found


# --------------------------------------------------------------------------- #
# Reading a chain
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Coordinates:
    first: int | None = None
    last: int | None = None
    checkpoint: int | None = None
    base: int | None = None
    diff_base: int | None = None
    timeline: int | None = None

    @property
    def is_log(self) -> bool:
        """A log's range is known: it can be placed in a chain."""
        return self.first is not None and self.last is not None and self.last >= self.first


NONE = Coordinates()


def of(row: dict[str, Any]) -> Coordinates:
    """A catalog row's coordinates."""
    return Coordinates(*(as_int(row.get(column)) for column in COLUMNS))


def roll_from(engine: str, base: Coordinates) -> int | None:
    """Where the first log a base needs must reach: a SQL Server full's or diff's last LSN, a PostgreSQL base
    backup's start LSN, an RMAN backup's checkpoint SCN."""
    engine = str(engine or "").lower()
    if engine == "sqlserver":
        return base.last
    if engine == "postgresql":
        return base.first
    if engine == "oracle":
        return base.checkpoint
    return None


def same_line(a: Coordinates, b: Coordinates) -> bool:
    """One timeline (PostgreSQL) or one incarnation (Oracle) - or one of the two not known."""
    return a.timeline is None or b.timeline is None or a.timeline == b.timeline


def holds(engine: str, log: Coordinates, point: int) -> bool:
    """``log`` is the first a base whose roll-forward starts at ``point`` needs. SQL Server's rule is the one the
    operator stated, both ends held; a WAL segment's and an archivelog's end is the next one's start."""
    if not log.is_log:
        return False
    if str(engine or "").lower() == "sqlserver":
        return log.first <= point <= log.last
    return log.first <= point < log.last


def follows(previous: Coordinates, log: Coordinates) -> bool:
    """``log`` begins exactly where ``previous`` ends, on the same timeline / incarnation."""
    return log.is_log and previous.is_log and log.first == previous.last and same_line(previous, log)


def parent_of(engine: str, diff: Coordinates, bases: list[tuple[Any, Coordinates]]) -> Any:
    """The base a diff restores onto, of ``bases`` (``(item, coordinates)``, oldest first, each taken before the
    diff): SQL Server the full whose checkpoint LSN is its differential base LSN, PostgreSQL the backup whose start
    its INCREMENTAL FROM LSN names - both exact; Oracle the newest level 0 or 1 whose checkpoint SCN is at or
    before its incremental SCN, in its incarnation. ``None`` when none is."""
    if diff.diff_base is None:
        return None
    engine = str(engine or "").lower()
    if engine == "oracle":
        found = None
        for item, coords in bases:
            if (coords.checkpoint is not None and coords.checkpoint <= diff.diff_base and same_line(coords, diff)
                    and (diff.checkpoint is None or coords.checkpoint < diff.checkpoint)):
                found = item
        return found
    matches = [item for item, coords in bases if coords.checkpoint == diff.diff_base and same_line(coords, diff)]
    return matches[-1] if matches else None


def walk(engine: str, point: int, line: Coordinates, logs: list[tuple[Any, Coordinates, bool]]
         ) -> tuple[list[Any], Any, str]:
    """The logs a base rolls forward with, read by their coordinates - ``(walked, stopped_at, why)``.

    ``point`` is :func:`roll_from` of the base, ``line`` its coordinates (its timeline / incarnation), ``logs``
    every log of the unit with a known range, ``(item, coordinates, valid)``. From the valid log holding ``point``
    (the one reaching furthest when two do), then each valid log beginning where the one before ends. It stops at
    the end of what the catalog holds (``why`` ""), at a log that is not valid (``stopped_at`` that log, ``why``
    "invalid"), or at a gap - no log begins where the last one ends while a later one does (``why`` "gap").
    ``walked`` empty: no log holds the point (``why`` "none")."""
    usable = [(item, coords, valid) for item, coords, valid in logs if coords.is_log and same_line(line, coords)]
    holders = [entry for entry in usable if holds(engine, entry[1], point)]
    if not holders:
        return [], None, "none"
    valid_holders = [entry for entry in holders if entry[2]]
    if not valid_holders:
        return [], holders[0][0], "invalid"
    current = max(valid_holders, key=lambda entry: entry[1].last)
    walked = [current[0]]
    starts: dict[int, list[tuple[Any, Coordinates, bool]]] = {}
    for entry in usable:
        starts.setdefault(entry[1].first, []).append(entry)
    seen = {id(current[0])}
    while True:
        after = [entry for entry in starts.get(current[1].last, []) if follows(current[1], entry[1])
                 and id(entry[0]) not in seen]
        good = [entry for entry in after if entry[2]]
        if good:
            current = max(good, key=lambda entry: entry[1].last)
            seen.add(id(current[0]))
            walked.append(current[0])
            continue
        if after:
            return walked, after[0][0], "invalid"
        later = any(entry[1].first > current[1].last for entry in usable)
        return walked, None, "gap" if later else ""


#: A WAL segment's name - 24 hexadecimal digits. A WAL-type file named otherwise has no place in the log.
_SEGMENT_NAME = re.compile(r"^[0-9A-Fa-f]{24}$")


def no_place(file_type: Any, file_name: Any) -> bool:
    """A WAL-type file that is no segment (a ``.backup`` or ``.history`` file, a ``.partial``): it carries no
    range and none is missing from a chain for it - so a chain is read past it, never held back by it."""
    name = str(file_name or "").replace("\\", "/").rsplit("/", 1)[-1]
    return str(file_type or "").upper() == "WAL" and not _SEGMENT_NAME.match(name)


def readable(engine: str, base: Coordinates, logs: list[Coordinates]) -> bool:
    """Whether a chain from ``base`` is read by coordinates (2.1.0): it has its roll-forward point
    (:func:`roll_from`) and every log after it (``logs``, the caller's: each one taken after the base, none of
    :func:`no_place`) has its range. Otherwise it is read by the catalog's order, as before 2.1.0 - a log with no
    range could be the one that holds the point, or the one a gap is missing. The one rule the restore page, the
    backup page's file chains and the restore planner decide it by."""
    return roll_from(engine, base) is not None and all(log.is_log for log in logs)


def named_parent(engine: str, diff: Coordinates, candidates: list[tuple[Any, Coordinates]]) -> tuple[bool, Any]:
    """``(read by coordinates, the base)`` of a diff among ``candidates`` (``(item, coordinates)``, oldest first,
    each taken before it) - :func:`parent_of`, held to what the catalog can prove. Not read (``False``) when the
    diff names no base, when no candidate carries its checkpoint, or when the base it names is not found while a
    candidate carries none (it may be that one, catalogued before 2.1.0). Read with base ``None``: every
    candidate carries its checkpoint and none is the one it names - its base is not in the catalog."""
    known = [(item, coords) for item, coords in candidates if coords.checkpoint is not None]
    if diff.diff_base is None or not known:
        return False, None
    parent = parent_of(engine, diff, known)
    if parent is None and len(known) < len(candidates):
        return False, None
    return True, parent


@dataclass(frozen=True)
class RestoreSet:
    """What a restore from one full applies, read by coordinates (:func:`restore_set`)."""

    diffs: tuple = ()      # the diffs applied onto the full, oldest first (one, for a cumulative engine)
    passed: tuple = ()     # ``(diff, why)``: a diff after the full that does not restore onto it
    logs: tuple = ()       # the logs, in the order they apply
    reached: bool = False  # ``through`` was met: the last of ``logs`` is the first it named
    why: str = ""          # how the logs ended when ``through`` was not met: "" (the end of what was handed -
    #                        or no log needed), "gap", "invalid", "none" (no log holds the point)
    stopped: Any = None    # the first log beyond the gap ("gap", "none"), or the one not valid ("invalid")
    end: int | None = None  # where the next log had to begin ("gap") or what it had to hold ("none")


def restore_set(engine: str, full: tuple[Any, Coordinates], diffs: list[tuple[Any, Coordinates]],
                logs: list[tuple[Any, Coordinates, bool]], *, cumulative: bool, through: Any = None
                ) -> RestoreSet | None:
    """The diffs and the logs a restore from ``full`` applies, read by the engine's numbers - ``None`` when a
    file it needs carries none (:func:`readable`, :func:`named_parent`): the caller then reads the catalog's
    order, exactly as before 2.1.0. The one reading of a restore's set the backup page's file chains and the
    restore planner share (2.1.0; the operator, 2026-12-11).

    ``full`` is ``(item, coordinates)``; ``diffs`` every diff taken after it that the restore may use (oldest
    first); ``logs`` every log after it, ``(item, coordinates, valid)``; ``through(item)`` the first log that is
    far enough (the one holding the moment, the file a page asks about) - the logs stop with it; ``None`` takes
    them to the end of what the chain holds.

    * A diff applies only onto the base it names: a cumulative engine's (SQL Server's differential) the newest
      one naming the full; another engine's incrementals one after another, each naming the one before. A diff
      naming another base is ``passed`` with why, never applied.
    * The logs are :func:`walk` from the last base's roll-forward point: contiguous, a gap or a log not valid
      ends them, a PostgreSQL timeline / an Oracle incarnation is not crossed. No log after the point at all is
      no log needed (``why`` "")."""
    full_item, full_c = full
    if any(not log_c.is_log for _item, log_c, _valid in logs):
        return None
    members: list[tuple[Any, Coordinates]] = [(full_item, full_c)]
    chosen: tuple[Any, Coordinates] | None = None
    passed: list[tuple[Any, str]] = []
    word = WORD.get(str(engine or "").lower(), "position")
    for item, diff_c in diffs:
        read, parent = named_parent(engine, diff_c, [(full_item, full_c)] if cumulative else members)
        if not read:
            return None
        if parent is None:
            passed.append((item, f"it names a base ({word} {diff_c.diff_base}) that is not this chain's"))
        elif cumulative:
            chosen = (item, diff_c)
        elif parent is members[-1][0]:
            members.append((item, diff_c))
        else:
            passed.append((item, "it builds on an earlier backup of this chain, not on the one before it"))
    applied = ([chosen] if chosen else []) if cumulative else members[1:]
    tip_item, tip_c = applied[-1] if applied else (full_item, full_c)
    if not readable(engine, tip_c, [log_c for _item, log_c, _valid in logs]):
        return None
    point = roll_from(engine, tip_c)
    walked, stopped, why = walk(engine, point, tip_c, logs)
    for index, item in enumerate(walked):
        if through is not None and through(item):
            return RestoreSet(diffs=tuple(i for i, _c in applied), passed=tuple(passed),
                              logs=tuple(walked[:index + 1]), reached=True)
    end = None
    on_line = [(item, log_c) for item, log_c, _valid in logs if same_line(tip_c, log_c)]
    if why == "none":
        if not any(log_c.last > point for _item, log_c in on_line):
            why = ""      # every log the catalog holds ends before the point: none is needed yet
        else:
            end = point
            beyond = sorted((log_c.first, id(item), item) for item, log_c in on_line if log_c.first > point)
            stopped = beyond[0][2] if beyond else None
    elif why == "gap":
        by_item = {id(item): log_c for item, log_c, _valid in logs}
        end = by_item[id(walked[-1])].last
        beyond = sorted((log_c.first, id(item), item) for item, log_c in on_line if log_c.first > end)
        stopped = beyond[0][2] if beyond else None
    return RestoreSet(diffs=tuple(i for i, _c in applied), passed=tuple(passed), logs=tuple(walked), why=why,
                      stopped=stopped, end=end)


# --------------------------------------------------------------------------- #
# Asking the source (the backup app runs these through ``run-sql``)
# --------------------------------------------------------------------------- #
#: Files named in one statement: well under Oracle's 1000 expressions in an IN list.
BATCH = 200

#: The engines whose catalogued files the source is asked for (``source_sql``); PostgreSQL's WAL needs no source.
ASKED = ("sqlserver", "oracle")


def _in_list(values: list[str], *, national: bool) -> str:
    mark = "N" if national else ""
    return ", ".join(f"{mark}'{str(value).replace(chr(39), chr(39) * 2)}'" for value in values)


def source_sql(engine: str, paths: list[str]) -> str:
    """The read-only SELECT that answers ``paths``' coordinates on ``engine`` - one row per path the source
    knows, its columns as :func:`source_rows` reads them. Numbers are turned into text by the engine itself:
    a ``numeric(25,0)`` LSN through a driver's float loses its last digits.

    * SQL Server: ``msdb.dbo.backupset`` by ``backupmediafamily.physical_device_name`` - the path the engine
      wrote, the catalog's ``file_path``; the newest backup set of a path last.
    * Oracle: ``V$BACKUP_PIECE`` by ``handle``, its set's datafiles (``V$BACKUP_DATAFILE``, file# 0 is the
      controlfile) and archived logs (``V$BACKUP_REDOLOG``). A level 1's base is its datafiles' smallest
      ``incremental_change#``, a datafile created since its parent (whose incremental SCN is its creation) left
      out."""
    engine = str(engine or "").lower()
    if engine == "sqlserver":
        return (
            "SELECT mf.physical_device_name, CONVERT(varchar(40), bs.first_lsn), CONVERT(varchar(40), bs.last_lsn), "
            "CONVERT(varchar(40), bs.checkpoint_lsn), CONVERT(varchar(40), bs.database_backup_lsn), "
            "CONVERT(varchar(40), bs.differential_base_lsn) "
            "FROM msdb.dbo.backupset bs JOIN msdb.dbo.backupmediafamily mf ON mf.media_set_id = bs.media_set_id "
            f"WHERE mf.physical_device_name IN ({_in_list(paths, national=True)}) ORDER BY bs.backup_set_id")
    if engine == "oracle":
        same_set = "x.set_stamp = p.set_stamp AND x.set_count = p.set_count"
        return (
            "SELECT p.handle, "
            f"(SELECT TO_CHAR(MIN(x.checkpoint_change#)) FROM v$backup_datafile x WHERE {same_set} AND x.file# > 0), "
            f"(SELECT TO_CHAR(MIN(x.incremental_change#)) FROM v$backup_datafile x WHERE {same_set} AND x.file# > 0 "
            "AND x.incremental_level = 1 AND x.incremental_change# > x.creation_change#), "
            f"(SELECT TO_CHAR(MAX(x.resetlogs_change#)) FROM v$backup_datafile x WHERE {same_set} AND x.file# > 0), "
            f"(SELECT TO_CHAR(MIN(x.first_change#)) FROM v$backup_redolog x WHERE {same_set}), "
            f"(SELECT TO_CHAR(MAX(x.next_change#)) FROM v$backup_redolog x WHERE {same_set}), "
            f"(SELECT COUNT(DISTINCT x.thread#) FROM v$backup_redolog x WHERE {same_set}), "
            f"(SELECT TO_CHAR(MAX(x.resetlogs_change#)) FROM v$backup_redolog x WHERE {same_set}) "
            f"FROM v$backup_piece p WHERE p.handle IN ({_in_list(paths, national=False)})")
    raise ValueError(f"{engine or 'this engine'}: its files' coordinates are not asked of the source")


def source_rows(engine: str, rows: list[Any]) -> dict[str, dict[str, str]]:
    """``{path: coordinates}`` from :func:`source_sql`'s rows (lists, as ``run-sql`` answers them). A path the
    source answered with no coordinate at all - a controlfile piece, an archivelog set of two redo threads - is
    not in it."""
    engine = str(engine or "").lower()
    found: dict[str, dict[str, str]] = {}
    for row in rows or []:
        values = list(row.values()) if isinstance(row, dict) else list(row or [])
        if not values or not str(values[0] or "").strip():
            continue
        path = str(values[0]).strip()
        coords: dict[str, str] = {}
        if engine == "sqlserver":
            for column, value in zip(COLUMNS[:5], values[1:6]):
                text = as_text(value)
                if text is not None:
                    coords[column] = text
        elif engine == "oracle":
            values += [None] * (8 - len(values))
            checkpoint, incremental, data_reset, first, nxt, threads, log_reset = values[1:8]
            if as_text(checkpoint) is not None:
                coords["chain_checkpoint"] = as_text(checkpoint)
                if as_text(incremental) is not None:
                    coords["chain_diff_base"] = as_text(incremental)
                if as_text(data_reset) is not None:
                    coords["chain_timeline"] = as_text(data_reset)
            elif as_int(threads) == 1 and as_text(first) is not None and as_text(nxt) is not None:
                coords.update({"chain_first": as_text(first), "chain_last": as_text(nxt)})
                if as_text(log_reset) is not None:
                    coords["chain_timeline"] = as_text(log_reset)
        if coords:
            found[path] = coords
    return found
