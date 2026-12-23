"""A backup file's place in its engine's log sequence - its chain coordinates (2.1.0).

The operator, 2026-12-11 (translated): *store first_lsn, last_lsn, checkpoint_lsn, database_backup_lsn,
differential_base_lsn when a backup file is catalogued, and compute the log chain by LSN instead of by date;
for PostgreSQL and Oracle too*. The case that asked for it: SQL Server, full A 7 days ago, full B 2 days ago,
full C 1 day ago, no log backup for 7 days, then log L. A full never breaks or truncates the log chain, so L
restores after A, after B and after C - read by the catalog's order, A's and B's days had "no log chain".

**By the numbers only - never by the order the backups ended in, on any engine** (2.5.0.1; the operator, 2026-12-18:
*never fall back, read by LSN only, for Oracle, PostgreSQL and SQL Server; remove the reading by time entirely* - and
*dbabrain never falls back*). Until then a row with no coordinates sent the whole chain back to the catalog's order:
one LOG run cut by a deploy (ACME-192-0-2-53, 2026-12-18 02:34Z) left twelve rows with none, and every base before
them was read by order - each one's reach stopped at the next base, and every night's five minutes before the
differential were drawn as uncovered on all twelve databases. Now a file with no coordinates is never placed by its
time: a chain that needs it stops where the numbers stop and names it (:attr:`RestoreSet.unplaced`, ``why``
``"unplaced"``); ``catalog-chain-coordinates`` fills the numbers from the source.

**Six columns, one meaning per engine** (``backup_files``, all nullable - a row catalogued before 2.1.0, or a
file its engine gave none for, has NULL: it has no place in a chain until they are filled):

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
chain_base        database_backup_lsn         -                                archivelog set: its redo
                                                                               thread# (2.2, 1.608)
chain_diff_base   differential_base_lsn       incremental: its parent's        level 1: max datafile
                                              earliest Start-LSN (INCREMENTAL  incremental_change#
                                              FROM LSN)
chain_timeline    -                           base: its last WAL-Ranges        resetlogs_change# (the
                                              Timeline; WAL: the name's        incarnation)
chain_sequence_   -                           -                                archivelog set: min sequence#
first                                                                          (2.6.0.4)
chain_sequence_   -                           -                                archivelog set: max sequence#
last                                                                           (2.6.0.4)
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
  ``differential_base_lsn``. A log that begins at or before the point and ends AT it is never applied ("too early")
  but proves the database wrote nothing after the point until it was taken (:func:`still`, 2.3): a database idle
  after its differential is whole to its newest such log, not "broken - no log holds its LSN".
* PostgreSQL (*Continuous Archiving and Point-in-Time Recovery*; ``backup_manifest``'s ``WAL-Ranges``;
  ``pg_basebackup --incremental``): a base backup is rolled forward by the WAL from its start LSN on, on its
  timeline - the segment holding the start (``first <= start < next``), then each next segment. A segment's name
  is ``TTTTTTTT`` (timeline) + the LSN's high word + the segment number in it, so its range is the name and the
  cluster's segment size (the file's own size: segments are archived whole and uncompressed). An incremental
  restores onto the backup whose manifest it named: PostgreSQL writes that manifest's earliest start LSN as its
  ``INCREMENTAL FROM LSN``. A timeline switch ends a chain read here: the ``.history`` file is not read.
* Oracle (``V$BACKUP_DATAFILE``, ``V$BACKUP_REDOLOG``; RMAN *Incremental Backups*): an archivelog applies from a
  level 0/1 on when its range holds the backup's checkpoint SCN (``first_change# <= scn < next_change#``), then
  each next log of its thread by sequence - ``sequence#`` one past the one before's, in one incarnation
  (``resetlogs_change#``) - **never by SCN** (2.6.0.4; the operator, 2026-12-19). A thread's next log may begin at a
  later SCN than the one before ended, which Oracle allows: on the RAC source on 2026-12-19 sequence 248 ended at
  SCN 16616774 and 249 began at 16617634, both threads whole by sequence (1-252, 1-213), and joined by SCN eleven
  such logs read as missing. SCN only finds the first log after the base. An archivelog set with no sequence in the
  catalog has no place in a chain (:func:`placed_log`), as one with no range: it is never joined by SCN. A level 1
  holds the blocks changed after its ``incremental_change#``: it restores onto the newest level 0 or 1 whose
  checkpoint is at or before that SCN. A RAC database writes one redo stream per instance (thread#): since 2.2
  (1.608) the backup writes one archived log per set (``FILESPERSET 1``), each set's thread in ``chain_base``, and
  a chain is walked thread by thread (``lib.restore.position_chain``) - every thread's logs from the checkpoint on.
  A set of two threads, as written before, carries no coordinates and is left out. A read-only datafile - PDB$SEED, a READ ONLY tablespace - gives no checkpoint (2.2, 1.610): its own
  stays where it went read only, recovery applies no redo to it, and taken as the smallest it put a level 0's
  roll-forward point where no archived log is (rac01's seed, SCN 2084622 beside 4406371). Data Pump and ``exp`` dumps are logical - no archivelog applies to them, and they carry none.

Pure: values in, values out. ``reports.restore_calendar`` reads the chains with it, and since 1.571 the
backup page's file chains (``reports.backup_catalog_sections.build_chains``) and the SQL Server restore planner
(``backup_restore.restore_by_id``) read a restore's set with :func:`restore_set`, and so does the copy of a chain to
another machine (``lib.restore.position_chain``) - one rule, four readers;
``lib.integrity`` reads a backup script's receipt with :func:`from_receipt`.
"""

from __future__ import annotations

import functools
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from dbabrain.lib import errors

#: The columns, in the order a receipt's ``chain=`` field lists them.
COLUMNS = ("chain_first", "chain_last", "chain_checkpoint", "chain_base", "chain_diff_base", "chain_timeline",
           "chain_sequence_first", "chain_sequence_last")

#: When a file's backup began and ended (``backup_files``), asked of the source beside its coordinates (2.5.0.3) for
#: a file catalogued without them - ``catalog-backfill``, a dead run's file adopted by the next run. Unlike the
#: coordinates they are under the row's hash (``db.backup_catalog.CHAIN_FIELDS``): a row is written with them, and a
#: row written without them is given them as a recorded correction, never a silent fill.
TIME_COLUMNS = ("backup_started_at", "backup_ended_at")

#: The engines whose source records each backup's start and end with that backup's own offset from UTC - SQL
#: Server's ``msdb.dbo.backupset.time_zone``. Oracle's ``V$BACKUP_PIECE.START_TIME`` / ``COMPLETION_TIME`` are DATEs
#: in the instance host's clock with no offset recorded: today's offset is no proof of the one they were written in,
#: so they are never turned into UTC (:data:`UNTIMED_WHY`).
TIMED = ("sqlserver",)

#: Where a timed engine's start and end are read - said in each correction's reason.
TIME_SOURCE = {"sqlserver": "msdb.dbo.backupset"}

#: Why an engine's start and end are not read from its source - said on the answer, the rows left as they are.
UNTIMED_WHY = {
    "oracle": "Oracle: V$BACKUP_PIECE's START_TIME and COMPLETION_TIME are DATEs in the instance host's clock with "
              "no offset recorded - no exact UTC (today's offset is no proof of theirs); backup_started_at / "
              "backup_ended_at are not read",
    "postgresql": "PostgreSQL: no source records when a base backup's file or a WAL segment was written; "
                  "backup_started_at / backup_ended_at are not read",
}

#: msdb's ``time_zone`` for a backup whose offset it did not know.
UNKNOWN_TIME_ZONE = 127
#: The offsets a clock is set to, in msdb's 15-minute units: UTC-12:00 to UTC+14:00. msdb documents -48 to +48;
#: a clock set past +12:00 (Kiribati, Tonga) is recorded the same way, and nothing beyond +14:00 is a clock's.
_TIME_ZONES = range(-48, 57)


def time_zone(value: Any) -> int | None:
    """msdb's ``backupset.time_zone`` as an integer, ``None`` when it states no offset: 127 (msdb's *unknown*),
    nothing, or a number no clock is set to."""
    zone = as_whole(value)
    return zone if zone is not None and zone in _TIME_ZONES else None


def utc_text(moment: datetime) -> str:
    """A UTC moment as the catalog stores one - ``...Z``, with its milliseconds when it has any."""
    text = moment.strftime("%Y-%m-%dT%H:%M:%S")
    return text + (f".{moment.microsecond // 1000:03d}" if moment.microsecond // 1000 else "") + "Z"


def msdb_moment_to_utc(local: Any, zone: Any) -> str | None:
    """A ``msdb.dbo.backupset`` moment in UTC - exact, the engine's own record: ``backup_start_date`` and
    ``backup_finish_date`` are the instance's local time, ``time_zone`` that backup's own offset from UTC in
    15-minute units, so UTC = local - 15 x ``time_zone`` minutes (100.250, 2026-12-17: ``time_zone`` 28, 10:47:04
    local = 03:47:04Z). ``None`` when either is not known - no moment, ``time_zone`` 127 - never a guessed offset."""
    offset = time_zone(zone)
    text = str(local or "").strip()
    if offset is None or not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace(" ", "T"))
    except ValueError:
        return None
    if moment.tzinfo is not None:
        return None          # msdb's moments carry no offset: one that states its own is not what was asked
    return utc_text(moment - timedelta(minutes=15 * offset))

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
    """The coordinates a backup script's receipt gives (``lib.integrity.parse_file_lines``):

    * ``chain`` - the declared ``output_receipt_chain``, each of :data:`COLUMNS` digits as text or null (SQL
      Server, Oracle). It was six comma-separated numbers in a ``chain=`` field until 2.2 (1.620);
    * ``wal_ranges`` / ``parent_wal_ranges`` - a base backup's manifest ``WAL-Ranges`` and its parent's
      (PostgreSQL);
    * a WAL segment's from its name and size, which the line already carries."""
    found: dict[str, str] = {}
    chain = fields.get("chain")
    for column in COLUMNS:
        text = as_text(chain.get(column)) if isinstance(chain, dict) else None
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
    seq_first: int | None = None   # an Oracle archivelog set's first and last sequence# (2.6.0.4)
    seq_last: int | None = None

    @property
    def is_log(self) -> bool:
        """A log's range is known: it can be placed in a chain."""
        return self.first is not None and self.last is not None and self.last >= self.first

    @property
    def has_sequence(self) -> bool:
        """An Oracle archivelog set's sequences are known: it can follow, and be followed by, its thread's logs."""
        return self.seq_first is not None and self.seq_last is not None and self.seq_last >= self.seq_first


NONE = Coordinates()


def of(row: dict[str, Any]) -> Coordinates:
    """A catalog row's coordinates. A row read without the columns is refused: read as empty ones, a query that forgot
    them said *has no LSN in the catalog* of a file whose LSNs the catalog holds (2026-12-22)."""
    if not any(column in row for column in COLUMNS):
        raise errors.OperationFailed(f"backup file {row.get('file_name') or row.get('file_id') or '?'} was read without "
                                     f"its chain columns ({', '.join(COLUMNS)}): its place in the log is not known here.")
    return _of_values(*(row.get(column) for column in COLUMNS))


# A page reads every log's chain, and a chain reads every log before it: the same few thousand rows were parsed 6.7
# million times in one build of the backup page (2026-12-19). ``typed``: ``True`` and ``1`` are equal and not one answer.
@functools.lru_cache(maxsize=1 << 18, typed=True)
def _of_values(*values: Any) -> Coordinates:
    return Coordinates(*(as_int(value) for value in values))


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
    """``log`` is the first a base whose roll-forward starts at ``point`` needs: it begins at or before the point and
    ends after it. A WAL segment's and an archivelog's end is the next one's start. A SQL Server log whose last LSN
    IS the point holds nothing the base does not (2.2.0, 1.592): SQL Server refuses it as "too early to apply" -
    drill 5 of ORD 531, 2026-12-13, where APP's log ended at its differential's last LSN, was copied by its name
    and counted as restored. It is no longer a holder; the log after it, which begins at the point, is. What such a
    log does show - nothing written after the point until it was taken - is :func:`still_at`'s (2.3)."""
    if not log.is_log:
        return False
    return log.first <= point < log.last


def still_at(engine: str, log: Coordinates, point: int) -> bool:
    """``log`` shows that nothing was written at ``point`` by the time it was taken - never applied, it proves the
    database still stood where its chain ends (2.3; a live case of 2026-12-18). SQL
    Server only: a log backup's last LSN is the LSN of the next record to be written, so a log that begins at or
    before the point and ends AT it (:func:`holds` refuses it: SQL Server calls it "too early to apply") says no
    record came after the point until that log was taken - a database idle after its differential, or after its
    last log. A PostgreSQL WAL segment and an Oracle archivelog end where the next one begins, whatever was
    written: one ending at the point says nothing of what followed, and none is ever still."""
    if str(engine or "").lower() != "sqlserver" or not log.is_log:
        return False
    return log.first <= point == log.last


def still(engine: str, point: int, line: Coordinates, logs: list[tuple[Any, Coordinates, bool]],
          walked: list[Any] | tuple = ()) -> list[Any]:
    """The valid logs, in the order given, that show nothing was written where a chain ends (:func:`still_at`):
    at ``point`` when ``walked`` is empty, else at the last walked log's end - the logs a restore never applies but
    that carry its reach to their own time, unchanged. A log not valid shows nothing here: it neither carries the
    reach nor breaks the chain, as no restore applies it. Empty on every engine but SQL Server."""
    if str(engine or "").lower() != "sqlserver":
        return []
    by_item = {id(item): coords for item, coords, _valid in logs}
    end = by_item[id(walked[-1])].last if walked else point
    if end is None:
        return []
    done = {id(item) for item in walked}
    return [item for item, coords, valid in logs if valid and id(item) not in done and same_line(line, coords)
            and still_at(engine, coords, end)]


def follows(previous: Coordinates, log: Coordinates, engine: str = "") -> bool:
    """``log`` comes right after ``previous``, on the same timeline / incarnation: an Oracle archivelog set its
    thread's next sequence (2.6.0.4 - never by SCN), every other engine's log beginning exactly where the one
    before ends."""
    if not (log.is_log and previous.is_log and same_line(previous, log)):
        return False
    if str(engine or "").lower() == "oracle":
        return (log.has_sequence and previous.has_sequence and log.seq_first == previous.seq_last + 1
                and thread_of(engine, log) == thread_of(engine, previous))
    return log.first == previous.last


def placed_log(engine: str, log: Coordinates) -> bool:
    """A log the catalog states its place for: its range, and on Oracle its sequences too (2.6.0.4) - an archivelog
    set with no sequence is never joined to its thread by SCN."""
    return log.is_log and (str(engine or "").lower() != "oracle" or log.has_sequence)


def parent_of(engine: str, diff: Coordinates, bases: list[tuple[Any, Coordinates]]) -> Any:
    """The base a diff restores onto, of ``bases`` (``(item, coordinates)``, oldest first, each taken before the
    diff): SQL Server the full whose checkpoint LSN is its differential base LSN, PostgreSQL the backup whose start
    its INCREMENTAL FROM LSN names - both exact; Oracle the newest level 0 or 1 whose checkpoint SCN is at or
    before its incremental SCN, in its incarnation. ``None`` when none is."""
    if diff.diff_base is None:
        return None
    engine = str(engine or "").lower()
    if engine == "oracle":
        # The newest by SCN, not by its place in the list (2.5.0.1): the list's order is the time each backup ended.
        fits = [(coords.checkpoint, index, item) for index, (item, coords) in enumerate(bases)
                if coords.checkpoint is not None and coords.checkpoint <= diff.diff_base and same_line(coords, diff)
                and (diff.checkpoint is None or coords.checkpoint < diff.checkpoint)]
        return max(fits, key=lambda fit: (fit[0], fit[1]))[2] if fits else None
    matches = [item for item, coords in bases if coords.checkpoint == diff.diff_base and same_line(coords, diff)]
    return matches[-1] if matches else None


def thread_of(engine: str, log: Coordinates) -> int:
    """The redo thread a log belongs to: an Oracle archivelog set's ``chain_base`` (RAC, 2.2, 1.608), 1 when it
    states none (one instance, or a set catalogued before); every other engine has one stream, 1."""
    return (log.base or 1) if str(engine or "").lower() == "oracle" else 1


def threads(engine: str, logs: list[tuple[Any, Coordinates, bool]]) -> dict[int, list[tuple[Any, Coordinates, bool]]]:
    """``logs`` by their redo thread (:func:`thread_of`), each in the order given - one group unless Oracle RAC."""
    found: dict[int, list[tuple[Any, Coordinates, bool]]] = {}
    for entry in logs:
        found.setdefault(thread_of(engine, entry[1]), []).append(entry)
    return found or {1: []}


def backup_of(engine: str, pieces: list[Coordinates]) -> Coordinates:
    """One backup's coordinates from its pieces' (2.6.0.4): an RMAN level 0 or 1 is every piece one run wrote - its
    roll-forward point the smallest checkpoint any piece gives (a read-only datafile's piece gives none, 2.2, 1.610),
    its incremental SCN the smallest a level 1 piece gives, its incarnation the largest. Taken from one piece, a
    level 0 was read from the piece with no SCN and the backup page's chain said no log could be placed after it.
    Every other engine's pieces state one backup's numbers alike (a striped SQL Server backup, a base backup's
    archive and manifest): the first piece that carries any."""
    if str(engine or "").lower() != "oracle":
        return next((c for c in pieces if c != NONE), NONE)
    checkpoints = [c.checkpoint for c in pieces if c.checkpoint is not None]
    if not checkpoints:
        return NONE
    diffs = [c.diff_base for c in pieces if c.diff_base is not None]
    lines = [c.timeline for c in pieces if c.timeline is not None]
    return Coordinates(checkpoint=min(checkpoints), diff_base=min(diffs) if diffs else None,
                       timeline=max(lines) if lines else None)


@dataclass(frozen=True)
class ThreadEnd:
    """Where one redo thread's walk from a base stops (:func:`thread_ends`)."""

    thread: int
    walked: tuple = ()   # its logs, in the order they apply
    stopped: Any = None  # the log beyond a gap, or the one not valid
    why: str = ""        # "" (the end of what the catalog holds), "gap", "invalid", "none"


def thread_ends(engine: str, point: int, line: Coordinates, logs: list[tuple[Any, Coordinates, bool]]
                ) -> tuple[ThreadEnd, ...]:
    """:func:`walk_one` on each redo thread, by thread number (2.6.0.4): what every reader of a chain takes a
    chain's reach from. A restore reaches a moment only when EVERY thread's logs pass it - the thread that reaches
    least is where the chain ends. The restore page took the thread that reached furthest, the planner the least:
    with a log missing in one thread the page would still be green. One thread on every engine but Oracle RAC."""
    return tuple(ThreadEnd(thread, *(lambda found: (tuple(found[0]), found[1], found[2]))(
        walk_one(engine, point, line, group))) for thread, group in sorted(threads(engine, logs).items()))


def least_reach(ends: tuple[ThreadEnd, ...] | list[ThreadEnd], moment_of: Any, closed: dict[int, Any] | None = None
                ) -> Any:
    """The latest moment every thread's walked logs pass - the earliest of the threads' last moments, each read by
    ``moment_of(log)`` (a log's end on the restore page, the sweep that certainly passed it in the planner).
    ``closed`` (:func:`closed_until`): a thread closed and walked to its last log holds back no moment up to when its
    state was read - its own moment is that one, if later. ``None`` when a thread walked no log and is not closed:
    no moment after the base is reached on it."""
    found = []
    for end in ends:
        moments = [m for m in (moment_of(item) for item in end.walked) if m is not None]
        if closed and closed.get(end.thread) is not None:
            moments.append(closed[end.thread])
        if not moments:
            return None
        found.append(max(moments))
    return min(found) if found else None


# --------------------------------------------------------------------------- #
# A redo thread's state when a backup ran (2.6.0.4)
# --------------------------------------------------------------------------- #
#: What the source says of each redo thread, asked right after an Oracle backup run (``V$THREAD``): its state, and
#: the sequence and SCN of its last redo. Read only; numbers turned to text by the engine itself.
THREAD_STATES_SQL = ("SELECT TO_CHAR(thread#), status, enabled, TO_CHAR(last_redo_sequence#), "
                     "TO_CHAR(last_redo_change#) FROM v$thread ORDER BY thread#")

#: The state of a thread that writes no more redo: an instance of a RAC database that is down.
CLOSED = "CLOSED"


def thread_states(rows: list[Any]) -> list[dict[str, Any]]:
    """The declared ``output_redo_thread`` of each row :data:`THREAD_STATES_SQL` answered (lists or mappings, as
    ``run-sql`` gives them): ``thread``, ``status``, ``enabled``, ``last_sequence``, ``last_change`` (digits as text).
    A row with no thread number is left out."""
    found = []
    for row in rows or []:
        values = list(row.values()) if isinstance(row, dict) else list(row or [])
        values += [None] * (5 - len(values))
        thread = as_int(values[0])
        if thread is None:
            continue
        found.append({"thread": thread, "status": str(values[1] or "").strip().upper(),
                      "enabled": str(values[2] or "").strip().upper(), "last_sequence": as_int(values[3]),
                      "last_change": as_text(values[4])})
    return found


def redo_records(runs: list[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]]]]:
    """``[(recorded_at, threads)]`` from runs' ``backup_runs.redo_threads_json`` (the declared
    ``output_redo_threads_record``), in the order given - those whose source stated its threads; one that could not
    be asked states none, and its threads are read as open."""
    found = []
    for run in runs:
        raw = run.get("redo_threads_json")
        if not raw:
            continue
        recorded = json.loads(raw) if isinstance(raw, str) else dict(raw)
        if recorded.get("threads") and recorded.get("recorded_at"):
            found.append((str(recorded["recorded_at"]), list(recorded["threads"])))
    return found


def closed_until(engine: str, ends: tuple[ThreadEnd, ...] | list[ThreadEnd],
                 logs: list[tuple[Any, Coordinates, bool]], records: list[tuple[Any, list[dict[str, Any]]]]
                 ) -> dict[int, Any]:
    """``{thread: moment}`` - each redo thread that holds back no moment up to ``moment`` because it was closed then
    (2.6.0.4; the operator, 2026-12-19). With one RAC node off, its thread is CLOSED and writes no more redo: every
    later moment was refused, for as long as that node stayed off, though recovery needs nothing more of it.

    ``records``: ``(when the state was read, the declared ``output_redo_thread`` list)`` - one per backup run, read
    from the source when it ran (``backup_runs.redo_threads_json``). A thread counts as closed until the latest moment
    a record says it was ``CLOSED`` with its last redo in a sequence the catalog's logs of that thread reach, and its
    walk from the base did not stop at a gap or at a log that is not valid. The state is read, never guessed from
    silence: a thread that is open and merely late, or one no record states, holds the chain back. Oracle only."""
    if str(engine or "").lower() != "oracle" or not records:
        return {}
    reached: dict[int, int] = {}
    for _item, c, _valid in logs:
        if placed_log(engine, c):
            thread = thread_of(engine, c)
            reached[thread] = max(reached.get(thread, c.seq_last), c.seq_last)
    found: dict[int, Any] = {}
    for end in ends:
        if end.why not in ("", "none"):
            continue
        walked_ids = {id(item) for item in end.walked}
        walked_to = max((c.seq_last for item, c, _v in logs if id(item) in walked_ids and c.has_sequence),
                        default=None)
        held = walked_to if walked_to is not None else (reached.get(end.thread) if end.why == "none" else None)
        if held is None:
            continue
        moments = [at for at, states in records for state in states or ()
                   if state.get("thread") == end.thread and state.get("status") == CLOSED
                   and state.get("last_sequence") is not None and state["last_sequence"] <= held]
        if moments:
            found[end.thread] = max(moments)
    return found


def walk(engine: str, point: int, line: Coordinates, logs: list[tuple[Any, Coordinates, bool]]
         ) -> tuple[list[Any], Any, str]:
    """:func:`walk_one` on each redo thread (2.2, 1.608): a RAC database recovers from every thread's logs, each
    from the log holding ``point`` on. The walked logs of every thread together; the first thread that stops
    short says why (``invalid``, ``gap``, ``none`` - in that order of weight), and its walked logs come last, so the
    last of ``walked`` is where that thread stopped (2.6.0.4)."""
    return merged(thread_ends(engine, point, line, logs))


def merged(ends: tuple[ThreadEnd, ...]) -> tuple[list[Any], Any, str]:
    """:func:`walk`'s answer from the thread ends already walked: every thread's logs, the one that stops short last,
    with its ``stopped`` and ``why``."""
    if len(ends) == 1:
        return list(ends[0].walked), ends[0].stopped, ends[0].why
    weights = [{"invalid": 3, "gap": 2, "none": 1}.get(end.why, 0) for end in ends]
    worst = max(range(len(ends)), key=lambda index: (weights[index], -index))
    walked = [item for index, end in enumerate(ends) if index != worst for item in end.walked]
    walked += ends[worst].walked
    return walked, ends[worst].stopped, ends[worst].why


def walk_one(engine: str, point: int, line: Coordinates, logs: list[tuple[Any, Coordinates, bool]]
             ) -> tuple[list[Any], Any, str]:
    """The logs a base rolls forward with, read by their coordinates - ``(walked, stopped_at, why)``.

    ``point`` is :func:`roll_from` of the base, ``line`` its coordinates (its timeline / incarnation), ``logs``
    every log of the unit with a known range, ``(item, coordinates, valid)``. From the valid log holding ``point``
    (the one reaching furthest when two do), then each valid log beginning where the one before ends. It stops at
    the end of what the catalog holds (``why`` ""), at a log that is not valid (``stopped_at`` that log, ``why``
    "invalid"), or at a gap - no log begins where the last one ends while a later one does (``why`` "gap",
    ``stopped_at`` the first log beyond it, since 2.6.0.4).
    A log with no range is never in the walk (2.5.0.1): it has no place, whatever its time.
    ``walked`` empty: no log holds the point (``why`` "none").

    On Oracle (2.6.0.4) the first log is still the one holding the point by SCN, and each next one is its thread's
    next sequence (:func:`follows`); a gap is a sequence missing while a later one of the thread is there. A set
    with no sequence is never walked (:func:`placed_log`)."""
    usable = [(item, coords, valid) for item, coords, valid in logs if placed_log(engine, coords)
              and same_line(line, coords)]
    holders = [entry for entry in usable if holds(engine, entry[1], point)]
    if not holders:
        return [], None, "none"
    valid_holders = [entry for entry in holders if entry[2]]
    if not valid_holders:
        return [], holders[0][0], "invalid"
    current = max(valid_holders, key=lambda entry: entry[1].last)
    walked = [current[0]]
    by_sequence = str(engine or "").lower() == "oracle"
    starts: dict[int, list[tuple[Any, Coordinates, bool]]] = {}
    for entry in usable:
        starts.setdefault(entry[1].seq_first if by_sequence else entry[1].first, []).append(entry)
    seen = {id(current[0])}
    while True:
        # A log that begins and ends at the same place holds nothing (a log backup of an idle database): SQL
        # Server refuses it as too early, and the walk goes on from the same place (2.2.0, 1.592).
        nxt = current[1].seq_last + 1 if by_sequence else current[1].last
        after = [entry for entry in starts.get(nxt, []) if follows(current[1], entry[1], engine)
                 and id(entry[0]) not in seen and entry[1].last > entry[1].first]
        good = [entry for entry in after if entry[2]]
        if good:
            current = max(good, key=lambda entry: entry[1].last)
            seen.add(id(current[0]))
            walked.append(current[0])
            continue
        if after:
            return walked, after[0][0], "invalid"
        if by_sequence:
            later = sorted((entry[1].seq_first, index) for index, entry in enumerate(usable)
                           if entry[1].seq_first > current[1].seq_last)
        else:
            later = sorted((entry[1].first, index) for index, entry in enumerate(usable)
                           if entry[1].first > current[1].last)
        return (walked, usable[later[0][1]][0], "gap") if later else (walked, None, "")


#: A WAL segment's name - 24 hexadecimal digits. A WAL-type file named otherwise has no place in the log.
_SEGMENT_NAME = re.compile(r"^[0-9A-Fa-f]{24}$")


def no_place(file_type: Any, file_name: Any) -> bool:
    """A WAL-type file that is no segment (a ``.backup`` or ``.history`` file, a ``.partial``): it carries no
    range and none is missing from a chain for it - so a chain is read past it, never held back by it."""
    name = str(file_name or "").replace("\\", "/").rsplit("/", 1)[-1]
    return str(file_type or "").upper() == "WAL" and not _SEGMENT_NAME.match(name)


def named_parent(engine: str, diff: Coordinates, candidates: list[tuple[Any, Coordinates]]) -> tuple[Any, str]:
    """``(the base, why not)`` of a diff among ``candidates`` (``(item, coordinates)``, oldest first, each taken
    before it) - :func:`parent_of`, held to what the catalog can prove; ``why`` is "" when the base is found. By the
    numbers only (2.5.0.1): a diff that names no base, or whose base is not among the candidates that carry their
    checkpoint, has none - never the newest before it by time. ``why`` says which, the numbers named."""
    word = WORD.get(str(engine or "").lower(), "position")
    if diff.diff_base is None:
        return None, f"it carries no base {word} in the catalog"
    known = [(item, coords) for item, coords in candidates if coords.checkpoint is not None]
    parent = parent_of(engine, diff, known)
    if parent is not None:
        return parent, ""
    blank = len(candidates) - len(known)
    if blank:
        return None, (f"the base it names ({word} {diff.diff_base}) is none of the backups before it whose {word} the "
                      f"catalog holds - {blank} carry none")
    return None, f"the base it names ({word} {diff.diff_base}) is not in the catalog"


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
    still: tuple = ()      # the logs that show nothing was written where ``logs`` end (:func:`still`) - never
    #                        applied; ``reached`` by one of them: the moment is in that unchanged span
    unplaced: tuple = ()   # every file handed that carries none of the numbers its place needs (2.5.0.1): the
    #                        base with no roll-forward point, a diff naming no base, a log with no range - never
    #                        placed by its time. ``why`` is "unplaced" when the chain stops for one of them
    threads: tuple = ()    # :class:`ThreadEnd` of each redo thread from the last base (2.6.0.4): the chain reaches
    #                        what every thread passes (:func:`least_reach`)


def restore_set(engine: str, full: tuple[Any, Coordinates], diffs: list[tuple[Any, Coordinates]],
                logs: list[tuple[Any, Coordinates, bool]], *, cumulative: bool, through: Any = None
                ) -> RestoreSet:
    """The diffs and the logs a restore from ``full`` applies, read by the engine's numbers only - never by the
    order the files ended in (2.5.0.1): a file that carries none of the numbers its place needs is in ``unplaced``,
    and a chain that needs it stops there (``why`` "unplaced"). The one reading of a restore's set the backup
    page's file chains and the restore planner share (2.1.0; the operator, 2026-12-11).

    ``full`` is ``(item, coordinates)``; ``diffs`` every diff taken after it that the restore may use (oldest
    first); ``logs`` every log after it, ``(item, coordinates, valid)``; ``through(item)`` the first log that is
    far enough (the one holding the moment, the file a page asks about) - the logs stop with it; ``None`` takes
    them to the end of what the chain holds.

    * A diff applies only onto the base it names: a cumulative engine's (SQL Server's differential) the newest
      one naming the full; another engine's incrementals one after another, each naming the one before. A diff
      naming another base is ``passed`` with why, never applied.
    * The logs are :func:`walk` from the last base's roll-forward point: contiguous, a gap or a log not valid
      ends them, a PostgreSQL timeline / an Oracle incarnation is not crossed. No log after the point at all is
      no log needed (``why`` "").
    * A SQL Server log that ends where the chain ends (:func:`still`) is never applied, and says nothing was written
      there until it was taken: ``through`` one of them at the base's point is the base alone (no log); after the
      last walked log, the walked logs. Either is ``reached``, the still logs in ``still``."""
    full_item, full_c = full
    blank_logs = tuple(item for item, log_c, _valid in logs if not placed_log(engine, log_c))
    blank_diffs: list[Any] = []
    members: list[tuple[Any, Coordinates]] = [(full_item, full_c)]
    chosen: tuple[Any, Coordinates] | None = None
    passed: list[tuple[Any, str]] = []
    word = WORD.get(str(engine or "").lower(), "position")
    for item, diff_c in diffs:
        parent, why_not = named_parent(engine, diff_c, [(full_item, full_c)] if cumulative else members)
        if diff_c.diff_base is None:
            blank_diffs.append(item)
            passed.append((item, why_not))
        elif parent is None:
            # When an earlier backup of the chain carries no checkpoint, the base it names may be that one: say so.
            passed.append((item, why_not if "carry none" in why_not
                           else f"it names a base ({word} {diff_c.diff_base}) that is not this chain's"))
        elif cumulative:
            chosen = (item, diff_c)
        elif parent is members[-1][0]:
            members.append((item, diff_c))
        else:
            passed.append((item, "it builds on an earlier backup of this chain, not on the one before it"))
    applied = ([chosen] if chosen else []) if cumulative else members[1:]
    tip_item, tip_c = applied[-1] if applied else (full_item, full_c)
    point = roll_from(engine, tip_c)
    if point is None:
        # The base carries no roll-forward point: no log can be placed after it (2.5.0.1) - never one by its time.
        return RestoreSet(diffs=tuple(i for i, _c in applied), passed=tuple(passed), why="unplaced",
                          stopped=tip_item, unplaced=(tip_item, *blank_diffs, *blank_logs))
    unplaced = (*blank_diffs, *blank_logs)
    ends = thread_ends(engine, point, tip_c, logs)
    walked, stopped, why = merged(ends)
    # A SQL Server log ending AT the base's point, taken after it, shows nothing was written since (2.3): every
    # one comes before the first log holding the point, and a moment before it is taken restores the base alone.
    at_base = still(engine, point, tip_c, logs)
    if through is not None and any(through(item) for item in at_base):
        return RestoreSet(diffs=tuple(i for i, _c in applied), passed=tuple(passed), reached=True,
                          still=tuple(at_base), unplaced=unplaced, threads=ends)
    for index, item in enumerate(walked):
        if through is not None and through(item):
            return RestoreSet(diffs=tuple(i for i, _c in applied), passed=tuple(passed),
                              logs=tuple(walked[:index + 1]), reached=True, unplaced=unplaced, threads=ends)
    # The same after the last log walked: the walked logs restore a moment up to the newest still one.
    at_end = still(engine, point, tip_c, logs, walked) if walked else at_base
    if walked and through is not None and any(through(item) for item in at_end):
        return RestoreSet(diffs=tuple(i for i, _c in applied), passed=tuple(passed), logs=tuple(walked),
                          reached=True, still=tuple(at_end), unplaced=unplaced, threads=ends)
    end = None
    on_line = [(item, log_c) for item, log_c, _valid in logs if log_c.is_log and same_line(tip_c, log_c)]
    # Two logs beginning at the same number: the first of them as ``logs`` lists them (2.7.0.40). The tie was broken
    # by the row's address in memory, so two builds of the same catalog named different files after the same gap.
    if why == "none":
        if not any(log_c.last > point for _item, log_c in on_line):
            why = ""      # every log the catalog holds ends before the point: none is needed yet
        else:
            end = point
            beyond = sorted((log_c.first, index, item) for index, (item, log_c) in enumerate(on_line)
                            if log_c.first > point)
            stopped = beyond[0][2] if beyond else None
    elif why == "gap":
        by_item = {id(item): log_c for item, log_c, _valid in logs}
        end = by_item[id(walked[-1])].last
        if str(engine or "").lower() == "oracle":
            # The log beyond a gap is the thread's next sequence there is (2.6.0.4), not the next SCN.
            tip_log = by_item[id(walked[-1])]
            beyond = sorted((log_c.seq_first, index, item) for index, (item, log_c) in enumerate(on_line)
                            if log_c.has_sequence and thread_of(engine, log_c) == thread_of(engine, tip_log)
                            and log_c.seq_first > tip_log.seq_last)
        else:
            beyond = sorted((log_c.first, index, item) for index, (item, log_c) in enumerate(on_line)
                            if log_c.first > end)
        stopped = beyond[0][2] if beyond else None
    if blank_logs and why in ("", "gap", "none"):
        # A log with no range may be the one that continues the chain: where the numbers stop, the chain stops, and
        # the files that carry none are named (2.5.0.1) - never placed by their time.
        if why == "" and end is None:
            end = _walked_end(logs, walked) if walked else point
        why = "unplaced"
    return RestoreSet(diffs=tuple(i for i, _c in applied), passed=tuple(passed), logs=tuple(walked), why=why,
                      stopped=stopped, end=end, still=tuple(at_end), unplaced=unplaced, threads=ends)


def _walked_end(logs: list[tuple[Any, Coordinates, bool]], walked: list[Any]) -> int | None:
    """The last number of the newest walked log - where the next one had to begin."""
    by_item = {id(item): log_c for item, log_c, _valid in logs}
    return by_item[id(walked[-1])].last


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
      wrote, the catalog's ``file_path``; the newest backup set of a path last. After the five LSNs, the set's
      ``backup_start_date`` and ``backup_finish_date`` (local time, ISO 8601) and its ``time_zone`` - read by
      :func:`source_times` (2.5.0.3).
    * Oracle: ``V$BACKUP_PIECE`` by ``handle``, its set's datafiles (``V$BACKUP_DATAFILE``, file# 0 is the
      controlfile) and archived logs (``V$BACKUP_REDOLOG``). A level 1's base is its datafiles' smallest
      ``incremental_change#``, a datafile created since its parent (whose incremental SCN is its creation) left
      out. An archivelog set's first and last ``sequence#`` last (2.6.0.4): they join it to its thread."""
    engine = str(engine or "").lower()
    if engine == "sqlserver":
        return (
            "SELECT mf.physical_device_name, CONVERT(varchar(40), bs.first_lsn), CONVERT(varchar(40), bs.last_lsn), "
            "CONVERT(varchar(40), bs.checkpoint_lsn), CONVERT(varchar(40), bs.database_backup_lsn), "
            "CONVERT(varchar(40), bs.differential_base_lsn), "
            "CONVERT(varchar(23), bs.backup_start_date, 126), CONVERT(varchar(23), bs.backup_finish_date, 126), "
            "bs.time_zone "
            "FROM msdb.dbo.backupset bs JOIN msdb.dbo.backupmediafamily mf ON mf.media_set_id = bs.media_set_id "
            f"WHERE mf.physical_device_name IN ({_in_list(paths, national=True)}) ORDER BY bs.backup_set_id")
    if engine == "oracle":
        same_set = "x.set_stamp = p.set_stamp AND x.set_count = p.set_count"
        # A read-only datafile - PDB$SEED (con_id 2), a READ ONLY tablespace - is left out (2.2, 1.610): its
        # checkpoint stays where it went read only, and recovery applies no redo to it.
        written = ("x.file# > 0 AND x.file# NOT IN (SELECT d.file# FROM v$datafile d "
                   "WHERE d.enabled = 'READ ONLY' OR d.con_id = 2)")
        return (
            "SELECT p.handle, "
            f"(SELECT TO_CHAR(MIN(x.checkpoint_change#)) FROM v$backup_datafile x WHERE {same_set} AND {written}), "
            f"(SELECT TO_CHAR(MIN(x.incremental_change#)) FROM v$backup_datafile x WHERE {same_set} AND {written} "
            "AND x.incremental_level = 1 AND x.incremental_change# > x.creation_change#), "
            f"(SELECT TO_CHAR(MAX(x.resetlogs_change#)) FROM v$backup_datafile x WHERE {same_set} AND {written}), "
            f"(SELECT TO_CHAR(MIN(x.first_change#)) FROM v$backup_redolog x WHERE {same_set}), "
            f"(SELECT TO_CHAR(MAX(x.next_change#)) FROM v$backup_redolog x WHERE {same_set}), "
            f"(SELECT COUNT(DISTINCT x.thread#) FROM v$backup_redolog x WHERE {same_set}), "
            f"(SELECT TO_CHAR(MAX(x.resetlogs_change#)) FROM v$backup_redolog x WHERE {same_set}), "
            f"(SELECT TO_CHAR(MIN(x.thread#)) FROM v$backup_redolog x WHERE {same_set}), "
            f"(SELECT TO_CHAR(MIN(x.sequence#)) FROM v$backup_redolog x WHERE {same_set}), "
            f"(SELECT TO_CHAR(MAX(x.sequence#)) FROM v$backup_redolog x WHERE {same_set}) "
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
            values += [None] * (11 - len(values))
            checkpoint, incremental, data_reset, first, nxt, threads, log_reset, thread, seq_first, seq_last = \
                values[1:11]
            if as_text(checkpoint) is not None:
                coords["chain_checkpoint"] = as_text(checkpoint)
                if as_text(incremental) is not None:
                    coords["chain_diff_base"] = as_text(incremental)
                if as_text(data_reset) is not None:
                    coords["chain_timeline"] = as_text(data_reset)
            elif as_int(threads) == 1 and as_text(first) is not None and as_text(nxt) is not None:
                coords.update({"chain_first": as_text(first), "chain_last": as_text(nxt)})
                if as_text(thread) is not None:
                    coords["chain_base"] = as_text(thread)
                if as_text(log_reset) is not None:
                    coords["chain_timeline"] = as_text(log_reset)
                if as_text(seq_first) is not None and as_text(seq_last) is not None:
                    coords.update({"chain_sequence_first": as_text(seq_first),
                                   "chain_sequence_last": as_text(seq_last)})
        if coords:
            found[path] = coords
    return found


def source_times(engine: str, rows: list[Any]) -> dict[str, dict[str, Any]]:
    """``{path: {"backup_started_at", "backup_ended_at", "time_zone"}}`` from :func:`source_sql`'s rows (2.5.0.3) -
    each moment in UTC (:func:`msdb_moment_to_utc`), ``None`` where the source states no offset; ``time_zone`` as
    msdb gave it. Every path the source answered is in it, so a file it knows with no offset is told from one it does
    not know. Empty for an engine not :data:`TIMED`: its source gives no exact UTC."""
    if str(engine or "").lower() not in TIMED:
        return {}
    found: dict[str, dict[str, Any]] = {}
    for row in rows or []:
        values = list(row.values()) if isinstance(row, dict) else list(row or [])
        if not values or not str(values[0] or "").strip():
            continue
        values += [None] * (9 - len(values))
        started, ended, zone = values[6:9]
        # The newest backup set of a path is the last row (``ORDER BY backup_set_id``): it is the file on disk.
        found[str(values[0]).strip()] = {"backup_started_at": msdb_moment_to_utc(started, zone),
                                         "backup_ended_at": msdb_moment_to_utc(ended, zone),
                                         "time_zone": as_whole(zone)}
    return found


def as_whole(value: Any) -> int | None:
    """A whole number as the source gave it (negative too), ``None`` for nothing or anything else."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(str(value).strip())
    except ValueError:
        return None


def placed(kind: str, coords: Coordinates) -> bool:
    """A SQL Server file whose place in its chain the catalog states: a full its last and checkpoint LSN, a diff
    its last and differential base LSN, a log its range."""
    kind = str(kind or "").upper()
    if kind == "LOG":
        return coords.is_log
    if kind == "DIFF":
        return coords.last is not None and coords.diff_base is not None
    return kind == "FULL" and coords.last is not None and coords.checkpoint is not None


def still_needed(kept: list[tuple[Any, str, Coordinates]], going: list[tuple[Any, str, Coordinates]], *,
                 name: Any = str) -> list[tuple[Any, str]]:
    """Of ``going`` - one SQL Server database's files a retention would remove - the ones a ``kept`` file's chain
    still needs, read by LSN: ``[(item, why)]`` (2.2.0, 1.597; the operator, 2026-12-14: *SQL Server by LSN too*).

    Each file is ``(item, kind, coordinates)``, ``kind`` FULL / DIFF / LOG. A file stays when what stays needs it,
    until nothing more is needed:

    * **a full while a staying diff restores onto it** - the full whose checkpoint LSN is the diff's
      differential base LSN;
    * **the logs and the base a staying log rolls forward from** - walked back from the log, each log the one
      ending where the next begins, to the first base (full, or diff whose full is listed) whose last LSN a log of
      the walk holds (:func:`holds`); a staying base there ends the walk, else the newest of those bases stays,
      and the logs walked with it. A log no base reaches keeps nothing: there is no chain to keep;
    * **every stripe of a staying backup** - the files with its kind and LSNs;
    * **the newest base's reach, while that base stays** (2.3) - of the bases listed, the one with the newest last
      LSN: the logs that show nothing was written where its chain ends (:func:`still` - at its own last LSN when
      no log holds it, else at the end of the logs :func:`walk` takes from it), and the logs walked to them. The
      newest base's chain end is the latest moment the restore page and the planner say is restorable; with those
      logs gone it falls back to the base's own time, though nothing was written in between. An older base's reach
      is answered by the logs after it - a staying one keeps what it rolls forward from, above - and once a newer
      base is listed, the older base's still logs are needed by nothing;
    * **a file that states no place** (:func:`placed`) - what needs it cannot be read, and it is not deleted on a
      guess.

    Only ever spares: what was kept stays kept. A log backup of an idle database (first = last LSN) holds nothing
    to apply, and stays only as the newest base's reach."""
    going_ids = {id(item) for item, _kind, _c in going}
    spared: dict[int, tuple[Any, str]] = {}

    def staying(item: Any) -> bool:
        return id(item) not in going_ids or id(item) in spared

    def spare(item: Any, why: str) -> bool:
        if staying(item):
            return False
        spared[id(item)] = (item, why)
        return True

    for item, kind, coords in going:
        if not placed(kind, coords):
            spare(item, "it carries no LSN - what needs it cannot be read, so it is not deleted on a guess")
    rows = [entry for entry in kept + going if placed(entry[1], entry[2])]
    fulls = [(item, coords) for item, kind, coords in rows if kind.upper() == "FULL"]
    checkpoints = {coords.checkpoint for _item, coords in fulls}
    # A diff is a base only while the full it names is listed: without it, it restores nothing.
    bases = sorted(((item, kind.upper(), coords) for item, kind, coords in rows
                    if kind.upper() == "FULL" or (kind.upper() == "DIFF" and coords.diff_base in checkpoints)),
                   key=lambda entry: entry[2].last)
    base_lasts = [entry[2].last for entry in bases]
    ending: dict[int, list[tuple[Any, Coordinates]]] = {}
    for item, kind, coords in rows:
        if kind.upper() == "LOG" and coords.last > coords.first:
            ending.setdefault(coords.last, []).append((item, coords))

    def landing(log: Coordinates) -> list[tuple[Any, str, Coordinates]]:
        from bisect import bisect_left

        found = []
        for index in range(bisect_left(base_lasts, log.first), len(bases)):
            if bases[index][2].last >= log.last:
                break
            found.append(bases[index])
        return found

    def stripes() -> bool:
        changed = False
        held = {(kind.upper(), coords.first, coords.last, coords.checkpoint)
                for item, kind, coords in rows if staying(item) and kind.upper() in ("FULL", "DIFF")}
        for item, kind, coords in rows:
            key = (kind.upper(), coords.first, coords.last, coords.checkpoint)
            if key in held:
                changed |= spare(item, "a stripe of a backup that stays")
        return changed

    log_rows = [(item, coords, True) for item, kind, coords in rows if kind.upper() == "LOG"]

    def reach() -> bool:
        if not bases or not staying(bases[-1][0]):
            return False
        base, _kind, base_c = bases[-1]
        walked, _stopped, _why = walk("sqlserver", base_c.last, base_c, log_rows)
        shown = still("sqlserver", base_c.last, base_c, log_rows, walked)
        changed = False
        for log in shown:
            changed |= spare(log, f"it shows nothing was written where the newest base {name(base)}'s chain ends - "
                                  "that base's reach")
        for log in walked if shown else ():
            changed |= spare(log, f"the newest base {name(base)} reaches its still logs through it")
        return changed

    changed = True
    while changed:
        changed = stripes() | reach()
        for item, kind, coords in rows:
            if not staying(item):
                continue
            if kind.upper() == "DIFF":
                for full, full_c in fulls:
                    if full_c.checkpoint == coords.diff_base:
                        changed |= spare(full, f"{name(item)} restores onto it (differential base LSN "
                                               f"{coords.diff_base})")
            elif kind.upper() == "LOG" and coords.last > coords.first:
                walked: list[Any] = []
                current = coords
                seen = {id(item)}
                while True:
                    found = landing(current)
                    if found:
                        if not any(staying(base) for base, _k, _c in found):
                            base = max(found, key=lambda entry: entry[2].last)[0]
                            changed |= spare(base, f"{name(item)} rolls forward from it")
                            for log in walked:
                                changed |= spare(log, f"{name(item)} rolls forward from {name(base)} through it")
                        elif walked:
                            for log in walked:
                                changed |= spare(log, f"{name(item)} rolls forward through it")
                        break
                    before = [entry for entry in ending.get(current.first, []) if id(entry[0]) not in seen]
                    if not before:
                        break                     # no base reaches it: nothing to keep for it
                    if any(staying(entry[0]) for entry in before):
                        for log in walked:
                            changed |= spare(log, f"{name(item)} rolls forward through it")
                        break                     # the staying log before it answers for the rest
                    previous, current = max(before, key=lambda entry: entry[1].first)
                    seen.add(id(previous))
                    walked.append(previous)
    return list(spared.values())

