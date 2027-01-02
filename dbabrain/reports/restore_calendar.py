"""The restore page's calendar: up to a year of days, a column a week, each day coloured by what a restore
from that day's backups can do today (2.0.0). It starts at the unit's oldest day with a backup, the
last 30 days at least (:func:`weeks_for`).

PostgreSQL and Oracle by instance, SQL Server by database, drawn like GitHub's calendar of days: a day
with no valid full or diff is not coloured; a valid full without a valid log chain is one colour, a
valid diff without one another, full + log another, diff + log another - and on hover, the day itself.

**Valid is what a restore could read now**, from the catalog alone:

* a file is valid when its verdict is ``ok`` (its size, hash and the engine's check held when it was
  written), it was never found changed (``state`` ``mismatch``), and it can be had - still on its server
  and readable there, or verified on the repository (``backup_catalog_sections._can_be_had``). A file its
  server could not read (``damaged``) is not, and its day says so in the host's words. A file pruned by retention is
  not: a day whose backups are all gone is uncoloured, which is the truth about restoring to it today;
* a full is valid when its file is;
* a diff is valid when its file is and so is the base its own numbers name - a SQL Server differential the full
  whose checkpoint LSN is its differential base LSN; an incremental that builds on the one before it (PostgreSQL
  ``INCR_BASE``, RMAN level 1) the backup it names, itself held to its own base the same way, so one not valid
  on the way breaks every incremental after it;
* a base's log chain is the logs its engine's numbers roll it forward with - one log pruned, changed or failed
  and the chain breaks there. A database in SIMPLE recovery has no log, so its days are at most a full or a diff.

**A chain is read by the engine's own numbers only** (2.1.0; :mod:`dbabrain.lib.chain_coordinates` - SQL Server's
LSNs, PostgreSQL's WAL positions, Oracle's SCNs). With full A 7 days ago, full B 2 days ago, full C 1 day ago, no
log backup for 7 days, then log L: a full never breaks or truncates the log chain, so L applies after A, after B
and after C. A log belongs to **every** valid base whose roll-forward point it holds, and the chain goes on
through each log beginning where the one before ends, up to a gap or a log that is not valid - through every
later full and diff, which break nothing. A diff restores onto the base its own numbers name, wherever that base
lies in time; one naming no base, or one the catalog does not hold, is not a restore point.

**Never by the order the backups ended in, on any engine**, and with no fallback to it. Until 2.1 a base was read
by its numbers only when every log after it carried its range, and otherwise by the catalog's order, its reach
stopping at the next base. One LOG run cut by a deploy left twelve logs with no LSN, and every base before them
was read by order: each night's minutes between the last log and the 03:01 differential were drawn as a hole on
all twelve databases, though their LSNs ran unbroken through every differential. Now a file with no numbers is
never placed by its time: a base with no roll-forward point reaches its own moment only, and says it carries no
LSN (WAL position, SCN); a diff naming no base is no restore point, and says so; a log with no range is no part
of any walk - a chain stops where the numbers stop, and its line names the file the catalog holds no number for
(``catalog-chain-coordinates`` fills them from the source).

**A SQL Server database idle after its base is whole, not broken** (2.3: a diff, then every log backup ending at
the diff's last LSN). A log whose last LSN is the point the chain stands at - the base's, or the last walked log's
- is never applied (SQL Server calls it too early), but its last LSN is the next record to be written, so it shows
nothing was written there until it was taken (:func:`dbabrain.lib.chain_coordinates.still`). The page read "log
chain broken - no log holds its LSN" and the RPO grew late for hours; such a base now reaches the newest of those
logs, its line saying so: ``diff 20:28 + 14 log(s) to 18 Dec 00:01 - no change after the diff until then: each ends
at its LSN ...``. A later log going past the point with none holding it is still a break.

A day takes the best of its bases: a full with its chain (4), a diff with its chain (3), a full (2), a diff
(1) - a day with a valid full, a valid diff and their logs is a full with its chain; its text lists both.

**An Oracle logical full - Data Pump ``expdp`` (``EXPDP_DUMP``), or ``exp`` on 8i (``EXP_DUMP``) - is a colour of
its own** (5), shown only on a day no valid level 0 or level 1 colours. It is imported, not restored: no level 1
builds on it and no archivelog rolls it forward, so it is never a level 0 - once the catalog's ``full`` made it
one here, a level 1 could take it as its base and the archivelogs after it read as its chain. A day the RMAN
colours keeps them; its text names the dump too.

**Days and times are the configured clock's** (``lib.timezone``), as every moment on the report pages
is - a report is all local or all UTC, never both; the store stays UTC. The calendar was UTC for a
morning; it is the page's clock again. The section's line, the legend and every day's text name the
offset.

**Each engine in its own words**: a PostgreSQL day is a full or incremental base backup and its WAL, an
Oracle day an RMAN level 0 or level 1 and its archivelogs, a SQL Server day a full or diff and its log
backups. The colours mean the same on all three; the legend gives each engine on the page its own line.

Pure: rows in, a structure and its markup out. The page builder reads the catalog.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from html import escape
from typing import Any

from dbabrain.lib import chain_coordinates as coords
from dbabrain.lib import integrity
# A stored moment as an aware UTC datetime - the one reading every page shares (backup_restore_report uses it
# through this module).
from dbabrain.lib.coerce import as_utc_datetime as _instant
from dbabrain.lib.timezone import format_offset
from dbabrain.reports.page_texts import page_rules
from dbabrain.reports.backup_catalog_sections import _can_be_had, is_damaged

#: Each engine's words for its full, its diff and its logs (the catalog's full / diff / log): a
#: PostgreSQL incremental is ``pg_basebackup --incremental`` and its log the archived WAL, an Oracle
#: full and diff RMAN levels 0 and 1 and its log the archivelog backups.
WORDS = {
    "sqlserver": {"full": "full", "diff": "diff", "log": "log", "logs": "log(s)"},
    "postgresql": {"full": "full", "diff": "incremental", "log": "WAL", "logs": "WAL file(s)"},
    "oracle": {"full": "level 0", "diff": "level 1", "log": "archivelog", "logs": "archivelog backup(s)",
               "dump": "expdp full"},
}
#: A logical full - imported, never restored - and its name on a day: Data Pump, and ``exp`` on Oracle 8i.
DUMP_TYPES = {"EXPDP_DUMP": "expdp full", "EXP_DUMP": "exp full"}
#: The colour of a day whose only valid restore point is a logical full.
DUMP_LEVEL = 5
#: The colour of a day with no valid full or diff of its own that a log chain from an earlier one covers all 24h of
#: (2.2).
LOG_LEVEL = 6
#: The colour of a day with no valid full or diff of its own that a chain from an earlier one reaches a part of. It was drawn as a
#: day with nothing, over the text of the hours a restore reaches in it.
PART_LEVEL = 7
#: An engine with no words of its own here reads the catalog's.
CATALOG_WORDS = {"full": "full", "diff": "diff", "log": "log", "logs": "log(s)"}


def words(engine: str) -> dict[str, str]:
    return WORDS.get(str(engine or "").strip().lower(), CATALOG_WORDS)


def levels(engine: str) -> dict[int, str]:
    """What each colour means on ``engine``, worst to best - the legend's order and words."""
    w = words(engine)
    full, diff = w["full"].capitalize(), w["diff"].capitalize()
    return {1: f"{diff}, {w['log']} chain not covering 24h", 2: f"{full}, {w['log']} chain not covering 24h",
            3: f"{diff} + {w['log']} chain covering 24h", 4: f"{full} + {w['log']} chain covering 24h"}


def legend_levels(engine: str) -> list[tuple[int, str]]:
    """The legend's keys, best first: the days a point-in-time restore covers, the days it reaches in part, then an
    engine's logical full when it has one."""
    w = words(engine)
    keys = sorted(levels(engine).items(), reverse=True)
    keys[2:2] = [(LOG_LEVEL, f"{w['log'][:1].upper() + w['log'][1:]} chain only, covering 24h")]
    keys.append((PART_LEVEL, f"{w['log'][:1].upper() + w['log'][1:]} chain only, not covering 24h"))
    dump = w.get("dump")
    return keys + ([(DUMP_LEVEL, f"{dump.capitalize()} only")] if dump else [])


def no_base(engine: str) -> str:
    w = words(engine)
    if w.get("dump"):
        return f"No valid {w['full']}, {w['diff']} or {w['dump']}"
    return f"No valid {w['full']} or {w['diff']}"




@dataclass(frozen=True, eq=False)
class _File:
    at: datetime          # when it ended, UTC
    level: str            # full / diff / log, or dump: a logical full (DUMP_TYPES)
    valid: bool
    why: str              # why it is not valid; "" when it is
    name: str = ""        # a dump's name on the day (expdp full / exp full)
    c: coords.Coordinates = coords.NONE   # its chain coordinates, when the catalog holds them (2.1.0)
    aside: bool = False   # a WAL-type file that is no segment (.backup, .history): no place in the log to read
    end: datetime | None = None   # when an archived WAL segment was written; its ``at`` is when a run listed it
    file: str = ""        # its file name - what a day names when the catalog holds no number for it


def _why_not(row: dict) -> str:
    # Its server cannot read it: said before the verdict, in the host's words - a file whose verdict was ``ok``
    # when written and that a later read found damaged was counted restorable until then. A verified repository
    # copy still carries it.
    if is_damaged(row) and not _can_be_had(row):
        why = str(row.get("damaged_why") or "").strip()
        return f"damaged on its server ({why})" if why else "damaged on its server"
    if str(row.get("verdict") or "") != "ok":
        return f"verdict {row.get('verdict') or 'not recorded'}"
    if str(row.get("state") or "") == "mismatch":
        return "found changed"
    if not _can_be_had(row):
        return "no longer kept" if str(row.get("state") or "") == "pruned" else "not on its server nor the repository"
    return ""


def _files(rows: list[dict], engine: str = "") -> list[_File]:
    """One entry per backup, not per file: a PostgreSQL base backup is several files (its archive, its
    manifest) ending at the same moment, and it is valid only when every one of them is. An RMAN level 0 or 1 is
    every piece its run wrote: it ended when its last piece did, and its numbers are the run's
    (``chain_coordinates.backup_of``) - read from the first piece, a level 0 was the piece with no SCN."""
    if str(engine or "").lower() == "oracle":
        rows = _runs_as_one(rows)
    merged: dict[tuple[str, datetime, int | None], _File] = {}
    for row in rows:
        kind = str(row.get("file_type") or "").upper()
        level = "dump" if kind in DUMP_TYPES else integrity.LEVEL_OF_FILE_TYPE.get(kind, "")
        at = _instant(row.get("ended_at") or row.get("backup_ended_at") or row.get("created_at"))
        if not level or at is None:
            continue
        why = _why_not(row)
        c = coords.NONE if level == "dump" else coords.of(row)
        aside = coords.no_place(kind, row.get("file_name"))
        # A log with its range is its own entry: a run that archived fifty WAL segments catalogues them all at its
        # end, and one missing among them is a gap, not hidden in the run.
        key = (level, at, c.first if level == "log" else None)
        known = merged.get(key)
        if known is not None:
            # Valid only when every file of it is; its coordinates from whichever file carries them.
            why, c = known.why or why, known.c if known.c != coords.NONE else c
        merged[key] = _File(at=at, level=level, valid=not why, why=why, name=DUMP_TYPES.get(kind, ""), c=c,
                            aside=aside and (known is None or known.aside),
                            end=_instant(row.get("mtime_utc")) if kind == "WAL" else None,
                            file=(known.file if known is not None and known.file else str(row.get("file_name") or "")))
    return sorted(merged.values(), key=lambda f: (f.at, f.c.first or 0))


def _runs_as_one(rows: list[dict]) -> list[dict]:
    """Each RMAN run's level pieces as one row: the run's end - its last piece's - and its numbers
    (``chain_coordinates.backup_of``), valid only when every piece is (:func:`_files` merges the verdicts). Every
    other row as it is."""
    pieces: dict[tuple[str, Any], list[dict]] = {}
    out: list[dict] = []
    for row in rows:
        kind = str(row.get("file_type") or "").upper()
        level = integrity.LEVEL_OF_FILE_TYPE.get(kind, "")
        if level in ("full", "diff") and kind not in DUMP_TYPES and row.get("backup_run_id") is not None:
            pieces.setdefault((kind, row.get("backup_run_id")), []).append(row)
        else:
            out.append(row)
    for members in pieces.values():
        backup = coords.backup_of("oracle", [coords.of(row) for row in members])
        last = max(members, key=lambda row: _instant(row.get("ended_at") or row.get("backup_ended_at")
                                                      or row.get("created_at")) or datetime.min.replace(tzinfo=timezone.utc))
        numbers = {"chain_checkpoint": backup.checkpoint, "chain_diff_base": backup.diff_base,
                   "chain_timeline": backup.timeline}
        for row in members:
            out.append({**row, "ended_at": last.get("ended_at") or last.get("backup_ended_at") or last.get("created_at"),
                        **{name: (str(value) if value is not None else None) for name, value in numbers.items()}})
    return out


def _walk(engine: str, base: _File, logs: list[_File], redo: list | None = None
          ) -> tuple[list[_File], list[_File], _File | None, str, tuple, dict]:
    """``lib.chain_coordinates.thread_ends`` over this unit's logs - ``(walked, still, stopped, why, ends)``: ``still``
    the logs that show nothing was written where the walked logs end (``chain_coordinates.still``, 2.3). Never
    applied, they carry the base's reach to their own time. A log with no range is in neither: it has no place to be
    read at. ``ends`` each redo thread's: the chain reaches what every thread passes, and ``closed`` the threads a run
    read CLOSED, walked to their last log, up to when (``redo``: the unit's runs' recorded threads,
    ``chain_coordinates.closed_until``). ``base`` must carry its roll-forward point
    (:func:`dbabrain.lib.chain_coordinates.roll_from`)."""
    point = coords.roll_from(engine, base.c)
    entries = [(log, log.c, log.valid) for log in logs]
    ends = coords.thread_ends(engine, point, base.c, entries)
    walked, stopped, why = coords.merged(ends)
    closed = coords.closed_until(engine, ends, entries, redo or [])
    return walked, coords.still(engine, point, base.c, entries, walked), stopped, why, ends, closed


def _reached(base: _File, walked: list[_File], still: list[_File], ends: tuple, closed: dict | None = None) -> datetime:
    """The last moment a restore from ``base`` reaches: on one thread its last walked log - or the newest log after
    it that shows nothing changed (2.3); on a RAC database the earliest of the threads' last logs
    (``chain_coordinates.least_reach``) - a moment is reached only when every thread's redo passes it; a thread a
    run read CLOSED passes every moment up to then (``closed``). The base's own moment when no log goes past it."""
    if len(ends) > 1:
        return max(base.at, coords.least_reach(ends, lambda log: log.at, closed) or base.at)
    return max([base.at, *(log.at for log in [*walked, *still])])


def _written_until(base: _File, walked: list[_File], still: list[_File], ends: tuple, closed: dict | None = None
                   ) -> tuple[datetime, bool]:
    """:func:`_reached` as a person may ask for it, and whether that hour is known. An archived WAL segment is listed by a run after
    it was written - after a host that hung, half an hour after - so the chain ends when its last segment was written (``end``).
    A row that holds no such hour ends *at the latest* when it was listed, and is said so."""
    reached = _reached(base, walked, still, ends, closed)
    last = [log for log in [*walked, *still] if log.at == reached] if len(ends) <= 1 else []
    if not last or reached <= base.at:
        return reached, True
    if all(log.end is not None for log in last):
        return max(base.at, min(reached, max(log.end for log in last))), True
    return reached, not any(coords.WAL_NAMED.match(log.file.upper()) for log in last)


def _bases(files: list[_File], w: dict[str, str], cumulative: bool, engine: str = "") -> list[tuple[_File, str]]:
    """Every base a restore could start from, oldest first, with why it cannot ("" when it can): a full when its
    file is valid; a diff when its file is valid and so is the base its own numbers name
    (:func:`dbabrain.lib.chain_coordinates.named_parent`) - ``cumulative`` (a SQL Server differential) a full, else
    the full or the incremental it names, which is held to its own base the same way.

    By the numbers only: a diff naming no base, or a base the catalog does not hold, is no restore point and says
    why - never matched to the newest full before it by time, nor broken by an incremental between them by time
    that it does not build on."""
    fulls = [f for f in files if f.level == "full"]
    diffs = [f for f in files if f.level == "diff"]
    whys: dict[int, str] = {id(f): f.why for f in fulls}
    usable: list[tuple[_File, str]] = [(f, f.why) for f in fulls]
    for d in diffs:
        why = d.why
        if not why:
            # named_parent takes the backups taken before the diff, oldest first: a base is written before
            # what builds on it. Which one is the base is the numbers' alone.
            candidates = [f for f in (fulls if cumulative else sorted(fulls + diffs, key=lambda f: f.at))
                          if f.at < d.at]
            parent, why = coords.named_parent(engine, d.c, [(f, f.c) for f in candidates])
            if parent is not None:
                parent_why = whys.get(id(parent), parent.why)
                why = f"its {w[parent.level]} {parent_why}" if parent_why else ""
        whys[id(d)] = why
        usable.append((d, why))
    usable.sort(key=lambda pair: pair[0].at)
    return usable


def recovery_point(rows: list[dict], *, engine: str, cumulative: bool, redo: list | None = None) -> dict | None:
    """The points a restore from this unit's catalog can reach today, and how far apart they lie - what its RPO
    is (2.1: the distance between two logs, not the time since the last one). From the newest valid full: the full
    itself, every valid diff after it, and every valid log while the chain holds - a log missing, changed or failed
    breaks it until the next valid base. Read by the engine's numbers only (2.1.0): a log is a point when a walk from
    the full or a later valid base reaches it (:func:`dbabrain.lib.chain_coordinates.walk`) - a log with no range never
    is, and a base with no roll-forward point is a point itself and reaches no log. ``{"at": the newest point, "by":
    "log" | "full" | "diff" | "dump", "base": the full's moment, "gaps": [seconds between consecutive points, oldest
    first], "most_logs": the most logs after one base before the next}`` (all UTC); with no valid base, the newest valid
    logical full (an Oracle dump), no gaps. ``None`` when nothing in the catalog can be restored. ``redo``: the unit's
    runs' recorded redo threads, ``[(moment, threads)]`` - a thread closed then holds back no point up to it."""
    files = _files(rows, engine)
    usable = [base for base, why in _bases(files, words(engine), cumulative, engine) if not why]
    fulls = [base for base in usable if base.level == "full"]
    if fulls or usable:
        first = (fulls or usable)[-1]
        valid_bases = {id(base) for base in usable}
        logs = [f for f in files if f.level == "log"]
        walked: set[int] = set()
        # The logs that show nothing changed (2.3) are points a restore reaches - by its base or its walked logs,
        # none of them applied: they are no log to count in ``most_logs``. One a newer base stands still at is not
        # applied though an older base's walk takes it: a restore starts from the newest base.
        still: set[int] = set()
        for base in [first, *(b for b in usable if b.at > first.at)]:
            if coords.roll_from(engine, base.c) is not None:
                found = _walk(engine, base, logs, redo)
                # Only what every redo thread reaches: a log of one thread past the others' end is no point a restore
                # can stop at.
                upto = _reached(base, found[0], found[1], found[4], found[5])
                walked.update(id(log) for log in found[0] if log.at <= upto)
                still.update(id(log) for log in found[1])
        walked |= still
        points: list[_File] = [first]
        for f in files:
            if f.at <= first.at or f.level == "dump":
                continue
            if f.level == "log":
                if id(f) in walked:
                    points.append(f)
            elif id(f) in valid_bases:
                points.append(f)
        # The WAL segments one run archived end at one moment: one point, as before they had coordinates.
        points = [p for i, p in enumerate(points)
                  if not (i and p.level == "log" and points[i - 1].level == "log" and points[i - 1].at == p.at)]
        gaps = [(b.at - a.at).total_seconds() for a, b in zip(points, points[1:])]
        # The most logs a restore must apply after its base: a failure just before the next base needs every log
        # since the last one - what the restore page's longest RTO is predicted with.
        most, run = 0, 0
        for point in points[1:]:
            if id(point) in still:
                continue
            run = run + 1 if point.level == "log" else 0
            most = max(most, run)
        last = points[-1]
        # The WAL segments of one run are one point: it is reached when the last of them was written, where all of them say.
        written = [f.end for f in files if id(f) in walked and f.at == last.at] if last.level == "log" else []
        until = max(end for end in written if end) if written and all(written) else last.at
        return {"at": max(first.at, min(until, last.at)), "by": points[-1].level, "base": first.at, "gaps": gaps, "most_logs": most}
    dumps = [f for f in files if f.level == "dump" and f.valid]
    return {"at": dumps[-1].at, "by": "dump", "base": dumps[-1].at, "gaps": [], "most_logs": 0} if dumps else None


def _merged(spans: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    """Spans joined where they meet or overlap, oldest first."""
    out: list[tuple[datetime, datetime]] = []
    for lo, hi in sorted(spans):
        if out and lo <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], hi))
        else:
            out.append((lo, hi))
    return out


def _holds(spans: list[tuple[datetime, datetime]], start: datetime, end: datetime) -> bool:
    """Whether one of the joined ``spans`` holds every moment from ``start`` to ``end``."""
    return any(lo <= start and hi >= end for lo, hi in spans)


def unit_days(rows: list[dict], *, engine: str, cumulative: bool, now: datetime, offset_minutes: int,
              since: date, rpo_seconds: float | None = None, redo: list | None = None) -> dict[date, dict]:
    """``{day: {"level": 0-7, "tip": text}}`` for one unit's ``rows`` - ``BackupCatalogStore.chain_rows``
    of its fulls, diffs and logs, any order - for every day from ``since`` on that a restore reaches.
    ``cumulative``: a diff restores onto a full (SQL Server), not onto the incremental before it.

    **A day's colour is what a point-in-time restore reaches in it** (2.2: a full and a chain covering 24 h is one
    colour, a diff and such a chain another, logs alone covering the whole day another, in the configured clock). Each
    valid base opens a span from the moment it ended - a restore reaches nothing inside a backup before it is done - to
    the last log its chain reaches by the engine's numbers without a gap or a log that is not valid (``reach``: a log
    with no range is never placed, and a chain needing one stops before it). A log written by the base's own run (an
    RMAN level 0 or 1 archives the redo of its own run) ends where the base ends, so it makes the base consistent and
    reaches no later point: until 2.2 such a day read as a chain. A day is covered when the spans together hold every
    moment of it, from its midnight to the next - today to ``now`` less ``rpo_seconds``, the gap the unit's schedules
    allow (its configured RPO). A covered day is 4 when a valid full ended in it, 3 when only a diff did,
    :data:`LOG_LEVEL` when neither - its logs carry a chain from an earlier base. A day not covered is 2 with a valid
    full of its own, 1 with a diff, and :data:`PART_LEVEL` with neither - its text says the part a restore reaches. The way
    the industry reads it: a recoverable range, AWS RDS's earliest and latest restorable time, SSMS's timeline - not a
    count of backups."""
    files = _files(rows, engine)
    w, names = words(engine), dict(legend_levels(engine))
    shift = timedelta(minutes=offset_minutes)
    zone = format_offset(offset_minutes)
    word = coords.WORD.get(str(engine or "").lower(), "position")
    logs = [f for f in files if f.level == "log"]
    dumps = [f for f in files if f.level == "dump"]
    ranged = [f for f in logs if coords.placed_log(engine, f.c)]
    blank = [f for f in logs if not coords.placed_log(engine, f.c) and not f.aside]

    usable = _bases(files, w, cumulative, engine)
    walks: dict[int, tuple[list[_File], list[_File], _File | None, str, tuple, dict]] = {}

    def walk_of(base: _File) -> tuple[list[_File], list[_File], _File | None, str, tuple, dict]:
        if id(base) not in walks:
            walks[id(base)] = _walk(engine, base, logs, redo)
        return walks[id(base)]

    def unplaced_after(moment: datetime) -> str:
        """The logs the catalog holds no range for, taken at or after ``moment`` - the chain's last reached log, or
        the base - named; "" when none is. The time only picks which to NAME: a log taken before the last one
        reached ended before it and cannot be what follows it, while one run archives many WAL segments at one
        moment. None of them is ever placed in a chain."""
        after = [f for f in blank if f.at >= moment]
        if not after:
            return ""
        first = after[0].file or f"the {w['log']} of {(after[0].at + shift):%d %b %H:%M}"
        if len(after) == 1:
            return f"{first} has no {word} in the catalog"
        return f"{first} and {len(after) - 1} more have no {word} in the catalog"

    def chain_line(base: _File, name: str, clock: str) -> str:
        """``base``'s line in the day's text: the logs its engine's numbers roll it forward with - through every
        later full and diff, which break nothing - and where and why the chain stops. Never by the order the
        files ended in."""
        point = coords.roll_from(engine, base.c)
        if point is None:
            return f"{name} {clock} alone - it carries no {word} to roll forward from in the catalog"
        walked, still, stopped, why, ends, closed = walk_of(base)
        if not walked and still and why == "none":
            # No log holds the point and the logs after the base end AT it (2.3): nothing was written since. The
            # chain is whole to the newest of them unless a later log goes past the point - the one holding it is
            # then missing.
            past = [log for log in ranged if coords.same_line(base.c, log.c) and log.c.last > point]
            why = "gap" if past else ""
        chain = [*walked, *still]
        quiet = [log for log in chain if log in still]
        applied = [log for log in chain if log not in still]
        named = unplaced_after(max((log.at for log in chain), default=base.at)) if why in ("", "gap", "none") else ""
        if named:
            # The chain stops where the numbers stop: a log with no range may be the one that goes on from there.
            if not chain:
                return f"{name} {clock}, {w['log']} chain stops at the {name} - {named}"
            until, known = _written_until(base, walked, still, ends, closed)
            to = f"{(until + shift):%d %b %H:%M}" + ("" if known else " at the latest")
            return f"{name} {clock} + {len(chain)} {w['logs']}, {w['log']} chain stops after {to} - {named}"
        if why == "" and chain:
            # On a RAC database the earliest thread's end: what a restore reaches, not the furthest log.
            to = f"{((_reached(base, walked, still, ends, closed) if len(ends) > 1 else chain[-1].at) + shift):%d %b %H:%M}"
            if not quiet:
                return f"{name} {clock} + {len(chain)} {w['logs']} to {to}"
            if not applied:
                return (f"{name} {clock} + {len(quiet)} {w['logs']} to {to} - no change after the {name} until "
                        f"then: each ends at its {word} {point}")
            return (f"{name} {clock} + {len(applied)} {w['logs']} to {(applied[-1].at + shift):%d %b %H:%M}, "
                    f"then {len(quiet)} {w['logs']} to {to} - no change after {word} {applied[-1].c.last}")
        if not chain and why == "none":
            if not any(log.c.last > point for log in ranged):
                return f"{name} {clock}, no {w['log']} after it"
            return f"{name} {clock}, {w['log']} chain broken - no {w['log']} holds its {word} {point}"
        if why == "invalid" and stopped is not None:
            return (f"{name} {clock}, {w['log']} chain broken - the {w['log']} of "
                    f"{((stopped.end or stopped.at) + shift):%d %b %H:%M} {stopped.why}")
        if not walked:
            return (f"{name} {clock}, {w['log']} chain broken after {(chain[-1].at + shift):%d %b %H:%M} (no "
                    f"change after the {name} until then) - no {w['log']} holds its {word} {point}")
        if str(engine or "").lower() == "oracle" and walked[-1].c.has_sequence:
            # A thread's next log is its next sequence: the one missing is named by it, not by an SCN.
            return (f"{name} {clock}, {w['log']} chain broken after {(chain[-1].at + shift):%d %b %H:%M} - no "
                    f"{w['log']} of redo thread {coords.thread_of(engine, walked[-1].c)} carries sequence "
                    f"{walked[-1].c.seq_last + 1}")
        return (f"{name} {clock}, {w['log']} chain broken after {(chain[-1].at + shift):%d %b %H:%M} - no "
                f"{w['log']} begins at {word} {walked[-1].c.last}")

    def reach(base: _File) -> datetime:
        """The last moment a restore from ``base`` reaches: its chain's last log - or the newest log after it that
        shows nothing changed (2.3) - read as :func:`chain_line` reads it, by the engine's numbers over every log (a
        full never breaks the chain). The base's own moment when no log goes past it, or when it carries no
        roll-forward point: nothing is placed after it by time."""
        if coords.roll_from(engine, base.c) is None:
            return base.at
        walked, still, _stopped, _why, ends, closed = walk_of(base)
        until, known = _written_until(base, walked, still, ends, closed)
        if not known:
            unsure.add(until)
        return until

    unsure: set[datetime] = set()   # the ends that are no later than this, and may be earlier
    spans = [(base.at, reach(base), base) for base, why in usable if not why]
    every = _merged([(lo, hi) for lo, hi, _base in spans])
    today = (now + shift).date()

    days: dict[date, dict] = {}
    for base, why in usable:
        day = (base.at + shift).date()
        if day < since:
            continue
        item = days.setdefault(day, {"level": 0, "lines": [], "unusable": []})
        clock = (base.at + shift).strftime("%H:%M")
        name = w[base.level]
        if why:
            item["unusable"].append(f"{name} {clock}: {why}")
            continue
        item["lines"].append(chain_line(base, name, clock))
    first = min((lo for lo, _hi, _b in spans), default=None)
    if first is not None:
        day = max(since, (first + shift).date())
        while day <= today:
            start = datetime(day.year, day.month, day.day, tzinfo=now.tzinfo) - shift
            end = start + timedelta(days=1)
            if day == today:
                end = max(start, now - timedelta(seconds=rpo_seconds or 0))
            # ``end`` judges whether the day is covered; what a restore reaches in it is shown to the day's own end.
            # Cut at ``end`` too, a base of today newer than now less the RPO was no part of today: with an RPO of
            # two days ``end`` is midnight, and a day read "No valid full or diff" over its own diff 01:01.
            close = start + timedelta(days=1)
            reached = [(max(lo, start), min(hi, close)) for lo, hi in every if lo <= close and hi >= start]
            if reached:
                item = days.setdefault(day, {"level": 0, "lines": [], "unusable": []})
                own = {b.level for lo, _hi, b in spans if start <= lo < start + timedelta(days=1)}
                if _holds(every, start, end):
                    item["level"] = 4 if "full" in own else 3 if "diff" in own else LOG_LEVEL
                else:
                    item["level"] = (2 if "full" in own else 1 if "diff" in own
                                     else PART_LEVEL if any(hi > lo for lo, hi in reached) else 0)
                upto = (f"now less the RPO {rpo_seconds:,.0f}s, {(end + shift):%H:%M}" if day == today and rpo_seconds
                        else f"now, {(end + shift):%H:%M}" if day == today else "")
                def clock(moment: datetime) -> str:
                    return "24:00" if moment >= start + timedelta(days=1) else f"{(moment + shift):%H:%M}"

                item["reach"] = ("point in time: " + ", ".join(
                    clock(lo) + (f"-{clock(hi)}" + (" at the latest" if hi in unsure and day != today else "") if hi > lo else "")
                    for lo, hi in reached)
                    + (f" (today, judged to {upto})" if upto else ""))
            day += timedelta(days=1)
    for dump in dumps:
        day = (dump.at + shift).date()
        if day < since:
            continue
        item = days.setdefault(day, {"level": 0, "lines": [], "unusable": []})
        clock = (dump.at + shift).strftime("%H:%M")
        if dump.why:
            item["unusable"].append(f"{dump.name} {clock}: {dump.why}")
            continue
        item["lines"].append(f"{dump.name} {clock} (imported, no {w['log']} applies)")
        item["dump"] = item.get("dump") or dump.name
    for day, item in days.items():
        if item["level"] in (0, PART_LEVEL) and item.get("dump"):
            item["level"] = DUMP_LEVEL
        head = ((names.get(item["level"]) if item["level"] != DUMP_LEVEL else None) or (f"{item['dump'].capitalize()} only" if item.get("dump") else no_base(engine)))
        head += f" on {day:%a %d %b %Y} ({zone})"
        tip = [head, *([item["reach"]] if item.get("reach") else []), *item["lines"],
               *(f"not usable - {line}" for line in item["unusable"])]
        item["tip"] = "\n".join(tip[:8] + ([f"... {len(tip) - 8} more"] if len(tip) > 8 else []))
    return {day: {"level": item["level"], "tip": item["tip"]} for day, item in days.items()}


def weeks_for(first_day: date | None, today: date) -> int:
    """How many week columns reach back to ``first_day`` (the oldest day with a backup), and at least
    ``page_rules.restore_calendar.least_days`` before ``today``; at most its ``weeks``. ``None``: nothing to show but
    those days. A year of empty weeks before an instance's first backup made the page long and said nothing."""
    shown = page_rules()["restore_calendar"]
    start = today - timedelta(days=shown["least_days"] - 1)
    if first_day is not None and first_day < start:
        start = first_day
    sunday = start - timedelta(days=(start.weekday() + 1) % 7)
    this_sunday = today - timedelta(days=(today.weekday() + 1) % 7)
    return min(shown["weeks"], (this_sunday - sunday).days // 7 + 1)


def grid_start(today: date, weeks: int | None = None) -> date:
    """The Sunday that opens the first column: ``weeks`` back, the calendar's most (``page_rules``) when not said."""
    weeks = weeks or page_rules()["restore_calendar"]["weeks"]
    first = today - timedelta(weeks=weeks - 1)
    return first - timedelta(days=(first.weekday() + 1) % 7)


def render(days: dict[date, dict], *, engine: str, today: date, offset_minutes: int, label: str = "",
           weeks: int | None = None) -> str:
    """One unit's calendar as the site kit's ``k-cal`` (kit 1.12.0): Sunday first, a column a week, the
    month named over the week it starts in - except a month that starts in the very first column and
    is followed by another within three weeks, whose name would sit on the next one's (GitHub skips it).
    A day after today is kept in the grid but not shown. Each day's text is its ``aria-label``."""
    weeks = weeks or page_rules()["restore_calendar"]["weeks"]
    start = grid_start(today, weeks)
    columns = [start + timedelta(weeks=w) for w in range(weeks)]
    months: list[str] = []
    for i, sunday in enumerate(columns):
        week_days = [sunday + timedelta(days=n) for n in range(7)]
        first = next((d for d in week_days if d.day == 1), None)
        months.append(first.strftime("%b") if first is not None else "")
    if not months[0] and columns[0].day <= 7:
        months[0] = columns[0].strftime("%b")
    if months[0] and any(months[1:4]):
        months[0] = ""
    cells = []
    for sunday in columns:
        for n in range(7):
            day = sunday + timedelta(days=n)
            if day > today:
                cells.append('<span class="k-cal__day k-cal__day--out"></span>')
                continue
            item = days.get(day)
            w = words(engine)
            nothing = f"No {w['full']}, {w['diff']} or {w['dump']}" if w.get("dump") else f"No {w['full']} or {w['diff']}"
            tip = item["tip"] if item else f"{nothing} on {day:%a %d %b %Y} ({format_offset(offset_minutes)})"
            level = item["level"] if item else 0
            cells.append(f'<span class="k-cal__day" data-k-level="{level}" tabindex="0" aria-label="{escape(tip)}"></span>')
    wdays = "".join(f"<span>{name}</span>" for name in ("", "Mon", "", "Wed", "", "Fri", ""))
    return (f'<div class="k-cal rp-cal" role="group" aria-label="{escape(label)}">'
            f'<div class="k-cal__months">{"".join(f"<span>{m}</span>" for m in months)}</div>'
            f'<div class="k-cal__body"><div class="k-cal__wdays">{wdays}</div>'
            f'<div class="k-cal__grid">{"".join(cells)}</div></div></div>')


def legend(offset_minutes: int, engines: list[str]) -> str:
    """What each colour means, as a table: a colour a row, best first, an engine of the page a column, each in its own words. Three
    lines of seven colours each were read word by word to find one."""
    shown = engines or [""]
    said = {engine: {**dict(legend_levels(engine)), 0: no_base(engine)} for engine in shown}
    order = [level for level, _text in legend_levels("")]
    order += [level for level in (DUMP_LEVEL, 0) if any(level in texts for texts in said.values())]
    head = "".join(f'<th scope="col">{escape(engine or "Every engine")}</th>' for engine in shown)
    rows = "".join(
        f'<tr><th scope="row"><i class="k-cal__swatch" data-k-level="{level}"></i></th>'
        + "".join(f'<td>{escape(said[engine][level])}</td>' if level in said[engine] else '<td class="rp-none">-</td>' for engine in shown)
        + "</tr>" for level in order)
    return (f'<div class="k-cal rp-cal rp-legend"><table><caption>What a day\'s colour means. Days in the '
            f'{escape(format_offset(offset_minutes))} clock</caption><thead><tr><th scope="col">Colour</th>{head}</tr></thead>'
            f'<tbody>{rows}</tbody></table></div>')
