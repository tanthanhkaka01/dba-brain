"""The restore page's calendar: up to a year of days, a column a week, each day coloured by what a restore
from that day's backups can do today (2.0.0). It starts at the unit's oldest day with a backup, the
last 30 days at least (:func:`weeks_for`, 2.88.29).

The operator, 2026-12-03 (translated): *the restore part, learn from Databasus: PostgreSQL and Oracle by
instance, SQL Server by database, drawn like GitHub's calendar of days; a day with no valid full or diff
is not coloured; a valid full without a valid log chain one colour, a valid diff without one another,
full + log another, diff + log another - at least four colours* - and *on hover, the day itself*.

**Valid is what a restore could read now**, from the catalog alone:

* a file is valid when its verdict is ``ok`` (its size, hash and the engine's check held when it was
  written), it was never found changed (``state`` ``mismatch``), and it can be had - still on its server,
  or verified on the repository (``backup_catalog_sections._can_be_had``). A file pruned by retention is
  not: a day whose backups are all gone is uncoloured, which is the truth about restoring to it today;
* a full is valid when its file is;
* a diff is valid when its file is, the full it builds on (the newest full of the same unit before it)
  is valid, and - for an engine whose incrementals build on each other (PostgreSQL ``INCR_BASE``, RMAN
  level 1) - every incremental between that full and it is valid. A SQL Server differential holds
  everything since its full, so it needs that full alone;
* a base's log chain is valid when the catalog holds at least one log after it and every log from it
  up to the next valid base (or up to now, for the newest) is valid - one log pruned, changed or failed
  in between and the chain breaks there. A database in SIMPLE recovery has no log, so its days are at most
  a full or a diff.

**A chain is read by the engine's own numbers where the catalog holds them** (2.1.0, 1.570;
:mod:`dbabrain.lib.chain_coordinates` - SQL Server's LSNs, PostgreSQL's WAL positions, Oracle's SCNs). The
operator, 2026-12-11: full A 7 days ago, full B 2 days ago, full C 1 day ago, no log backup for 7 days, then
log L - *a full never breaks or truncates the log chain, so L applies after A, after B and after C*. Read by
the catalog's order, A's and B's days said "no log chain": L came after C. Read by LSN, a log belongs to
**every** valid base whose roll-forward point it holds, and the chain goes on through each log beginning where
the one before ends, up to a gap or a log that is not valid; it holds when it reaches the next valid base (or
the newest log the catalog has). A diff restores onto the base its own numbers name - a SQL Server
differential onto the full whose checkpoint LSN is its differential base LSN, wherever that full lies in
time; one whose base is not in the catalog is not a restore point. **A row with no coordinates** - catalogued
before 2.1.0 and not filled since (``catalog-chain-coordinates``), or a file its engine gave none for - keeps
the order rule: a base is read by coordinates only when it has its point and every log after it has its
range. A day's text says ``read by LSN`` (WAL position, SCN) where that reading gave another answer than the
order would.

A day takes the best of its bases: a full with its chain (4), a diff with its chain (3), a full (2), a diff
(1) - a day with a valid full, a valid diff and their logs is a full with its chain; its text lists both.

**An Oracle logical full - Data Pump ``expdp`` (``EXPDP_DUMP``), or ``exp`` on 8i (``EXP_DUMP``) - is a colour of
its own** (5), shown only on a day no valid level 0 or level 1 colours (the operator, 2026-12-11: *Oracle should
also have expdp full, a completely different colour, shown only when there is no full, level 1, log*). It is
imported, not restored: no level 1 builds on it and no archivelog rolls it forward, so it is never a level 0 -
until 2.89.65 the catalog's ``full`` made it one here, a level 1 could take it as its base and the archivelogs
after it read as its chain. A day the RMAN colours keeps them; its text names the dump too.

**Days and times are the configured clock's** (``lib.timezone``), as every moment on the report pages
is - the operator, 2026-12-03: *a report is all local or all UTC, never both*; the store stays UTC. The
calendar was UTC for a morning; it is the page's clock again. The section's line, the legend and every
day's text name the offset.

**Each engine in its own words** (the operator, 2026-12-03: *PostgreSQL is not full + log*): a PostgreSQL
day is a full or incremental base backup and its WAL, an Oracle day an RMAN level 0 or level 1 and its
archivelogs, a SQL Server day a full or diff and its log backups. The colours mean the same on all three;
the legend gives each engine on the page its own line.

Pure: rows in, a structure and its markup out. The page builder reads the catalog.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html import escape
from typing import Any

from dbabrain.lib import chain_coordinates as coords
from dbabrain.lib import integrity
# A stored moment as an aware UTC datetime - the one reading every page shares (backup_restore_report uses it
# through this module).
from dbabrain.lib.coerce import as_utc_datetime as _instant
from dbabrain.lib.timezone import format_offset
from dbabrain.reports.backup_catalog_sections import _can_be_had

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
#: An engine with no words of its own here reads the catalog's.
CATALOG_WORDS = {"full": "full", "diff": "diff", "log": "log", "logs": "log(s)"}


def words(engine: str) -> dict[str, str]:
    return WORDS.get(str(engine or "").strip().lower(), CATALOG_WORDS)


def levels(engine: str) -> dict[int, str]:
    """What each colour means on ``engine``, worst to best - the legend's order and words."""
    w = words(engine)
    full, diff = w["full"].capitalize(), w["diff"].capitalize()
    return {1: f"{diff}, no {w['log']} chain", 2: f"{full}, no {w['log']} chain",
            3: f"{diff} + {w['log']} chain", 4: f"{full} + {w['log']} chain"}


def legend_levels(engine: str) -> list[tuple[int, str]]:
    """The legend's keys, best first: the four restore colours, then an engine's logical full when it has one."""
    keys = sorted(levels(engine).items(), reverse=True)
    dump = words(engine).get("dump")
    return keys + ([(DUMP_LEVEL, f"{dump.capitalize()} only")] if dump else [])


def no_base(engine: str) -> str:
    w = words(engine)
    if w.get("dump"):
        return f"No valid {w['full']}, {w['diff']} or {w['dump']}"
    return f"No valid {w['full']} or {w['diff']}"

#: Weeks shown: a year, as GitHub's calendar.
WEEKS = 53


@dataclass(frozen=True, eq=False)
class _File:
    at: datetime          # when it ended, UTC
    level: str            # full / diff / log, or dump: a logical full (DUMP_TYPES)
    valid: bool
    why: str              # why it is not valid; "" when it is
    name: str = ""        # a dump's name on the day (expdp full / exp full)
    c: coords.Coordinates = coords.NONE   # its chain coordinates, when the catalog holds them (2.1.0)
    aside: bool = False   # a WAL-type file that is no segment (.backup, .history): no place in the log to read


def _why_not(row: dict) -> str:
    if str(row.get("verdict") or "") != "ok":
        return f"verdict {row.get('verdict') or 'not recorded'}"
    if str(row.get("state") or "") == "mismatch":
        return "found changed"
    if not _can_be_had(row):
        return "no longer kept" if str(row.get("state") or "") == "pruned" else "not on its server nor the repository"
    return ""


def _files(rows: list[dict]) -> list[_File]:
    """One entry per backup, not per file: a PostgreSQL base backup is several files (its archive, its
    manifest) ending at the same moment, and it is valid only when every one of them is."""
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
                            aside=aside and (known is None or known.aside))
    return sorted(merged.values(), key=lambda f: (f.at, f.c.first or 0))


def _by_coordinates(engine: str, base: _File, logs: list[_File]) -> bool:
    """Whether ``base``'s chain is read by coordinates - :func:`dbabrain.lib.chain_coordinates.readable` over the
    logs after it, the backup page's and the restore planner's rule too."""
    return coords.readable(engine, base.c, [log.c for log in logs if log.at > base.at and not log.aside])


def _walk(engine: str, base: _File, logs: list[_File]) -> tuple[list[_File], _File | None, str]:
    """``lib.chain_coordinates.walk`` over this unit's logs."""
    return coords.walk(engine, coords.roll_from(engine, base.c), base.c, [(log, log.c, log.valid) for log in logs])


def _bases(files: list[_File], w: dict[str, str], cumulative: bool, engine: str = "") -> list[tuple[_File, str]]:
    """Every base a restore could start from, oldest first, with why it cannot ("" when it can): a full when its
    file is valid; a diff when its file is, its full is, and - not ``cumulative`` - every diff between them is.
    A diff that names its base (``chain_diff_base``) among bases that carry theirs is held to that one instead
    (:func:`dbabrain.lib.chain_coordinates.parent_of`), wherever it lies in time."""
    fulls = [f for f in files if f.level == "full"]
    diffs = [f for f in files if f.level == "diff"]
    whys: dict[int, str] = {id(f): f.why for f in fulls}

    def base_full(at: datetime) -> _File | None:
        earlier = [f for f in fulls if f.at < at]
        return earlier[-1] if earlier else None

    def named_base(d: _File) -> tuple[bool, str]:
        """``(read by coordinates, why)`` - not read when the diff names no base or no earlier base carries one."""
        candidates = [f for f in (fulls if cumulative else sorted(fulls + diffs, key=lambda f: f.at)) if f.at < d.at]
        read, parent = coords.named_parent(engine, d.c, [(f, f.c) for f in candidates])
        if not read:
            return False, ""          # no base named, or the one it names may be catalogued before the coordinates
        if parent is None:
            word = coords.WORD.get(engine, "position")
            return True, f"its {w['full'] if cumulative else 'base'} ({word} {d.c.diff_base}) is not in the catalog"
        why = whys.get(id(parent), parent.why)
        return True, (f"its {w[parent.level]} {why}" if why else "")

    usable: list[tuple[_File, str]] = [(f, f.why) for f in fulls]
    for d in diffs:
        why = d.why
        full = base_full(d.at)
        read, named_why = named_base(d) if not why else (False, "")
        if read:
            why = named_why
        elif not why:
            if full is None:
                why = f"no {w['full']} before it"
            elif not full.valid:
                why = f"its {w['full']} {full.why}"
            elif not cumulative:
                broken = next((x for x in diffs if full.at < x.at < d.at and not x.valid), None)
                if broken is not None:
                    why = f"a {w['diff']} before it {broken.why}"
        whys[id(d)] = why
        usable.append((d, why))
    usable.sort(key=lambda pair: pair[0].at)
    return usable


def recovery_point(rows: list[dict], *, engine: str, cumulative: bool) -> dict | None:
    """The points a restore from this unit's catalog can reach today, and how far apart they lie - what its RPO
    is (2.1, 1.568; the operator, 2026-12-11: *RPO is not the 6m40s since the last log but 15 min, the distance
    between two logs*). From the newest valid full: the full itself, every valid diff after it, and every valid log
    while the chain holds - a log missing, changed or failed breaks it until the next valid base. Read by the
    engine's numbers where the catalog holds them (2.1.0, 1.570): a log is a point when a walk from the full or a
    later valid base reaches it (:func:`dbabrain.lib.chain_coordinates.walk`). ``{"at": the newest
    point, "by": "log" | "full" | "diff" | "dump", "base": the full's moment, "gaps": [seconds between consecutive
    points, oldest first], "most_logs": the most logs after one base before the next}`` (all UTC); with no valid base, the newest valid logical full (an Oracle dump), no gaps.
    ``None`` when nothing in the catalog can be restored."""
    files = _files(rows)
    usable = [base for base, why in _bases(files, words(engine), cumulative, engine) if not why]
    fulls = [base for base in usable if base.level == "full"]
    if fulls or usable:
        first = (fulls or usable)[-1]
        valid_bases = {id(base) for base in usable}
        logs = [f for f in files if f.level == "log"]
        walked: set[int] | None = None
        if _by_coordinates(engine, first, logs):
            walked = set()
            for base in [first, *(b for b in usable if b.at > first.at)]:
                if coords.roll_from(engine, base.c) is not None:
                    walked.update(id(log) for log in _walk(engine, base, logs)[0])
        points: list[_File] = [first]
        reachable = True
        for f in files:
            if f.at <= first.at or f.level == "dump":
                continue
            if f.level == "log":
                if walked is not None:
                    if id(f) in walked:
                        points.append(f)
                elif not f.valid:
                    reachable = False
                elif reachable:
                    points.append(f)
            elif id(f) in valid_bases:
                points.append(f)
                reachable = True
        # The WAL segments one run archived end at one moment: one point, as before they had coordinates.
        points = [p for i, p in enumerate(points)
                  if not (i and p.level == "log" and points[i - 1].level == "log" and points[i - 1].at == p.at)]
        gaps = [(b.at - a.at).total_seconds() for a, b in zip(points, points[1:])]
        # The most logs a restore must apply after its base: a failure just before the next base needs every log
        # since the last one - what the restore page's longest RTO is predicted with.
        most, run = 0, 0
        for point in points[1:]:
            run = run + 1 if point.level == "log" else 0
            most = max(most, run)
        return {"at": points[-1].at, "by": points[-1].level, "base": first.at, "gaps": gaps, "most_logs": most}
    dumps = [f for f in files if f.level == "dump" and f.valid]
    return {"at": dumps[-1].at, "by": "dump", "base": dumps[-1].at, "gaps": [], "most_logs": 0} if dumps else None


def unit_days(rows: list[dict], *, engine: str, cumulative: bool, now: datetime, offset_minutes: int,
              since: date) -> dict[date, dict]:
    """``{day: {"level": 0-4, "tip": text}}`` for one unit's ``rows`` - ``BackupCatalogStore.chain_rows``
    of its fulls, diffs and logs, any order - for every day from ``since`` on that has a full or a diff.
    ``cumulative``: a diff needs its full alone (SQL Server), not every incremental before it."""
    files = _files(rows)
    w, names = words(engine), levels(engine)
    shift = timedelta(minutes=offset_minutes)
    zone = format_offset(offset_minutes)
    word = coords.WORD.get(str(engine or "").lower(), "position")
    logs = [f for f in files if f.level == "log"]
    dumps = [f for f in files if f.level == "dump"]
    log_at = [f.at for f in logs]
    # Invalid logs counted up to each position: "every log in a range is valid" is two lookups.
    bad_before = [0]
    for f in logs:
        bad_before.append(bad_before[-1] + (0 if f.valid else 1))

    usable = _bases(files, w, cumulative, engine)
    valid_bases = [b.at for b, why in usable if not why]

    def until_of(base: _File) -> datetime:
        nxt = bisect_right(valid_bases, base.at)
        return valid_bases[nxt] if nxt < len(valid_bases) else now

    def by_order(base: _File) -> tuple[bool, int, datetime | None]:
        """Whether the logs after ``base`` up to the next valid base (or now) are all valid - and how many."""
        until = until_of(base)
        lo, hi = bisect_right(log_at, base.at), bisect_right(log_at, until)
        count = hi - lo
        return count > 0 and bad_before[hi] == bad_before[lo], count, (log_at[hi - 1] if count else None)

    def chain_line(base: _File, name: str, clock: str) -> tuple[bool, str]:
        """Whether ``base`` has its log chain, and its line in the day's text."""
        ordered = by_order(base)
        if not _by_coordinates(engine, base, logs):
            ok, count, last = ordered
            if ok:
                return True, f"{name} {clock} + {count} {w['logs']} to {(last + shift):%d %b %H:%M}"
            return False, f"{name} {clock}, " + (f"no {w['log']} after it" if not count
                                                 else f"{w['log']} chain broken ({count} {w['logs']}, not all valid)")
        walked, stopped, why = _walk(engine, base, logs)
        until = until_of(base)
        reach = next((i for i, log in enumerate(walked) if log.at >= until), None)
        shown = walked[:reach + 1] if reach is not None else walked
        ok = bool(walked) and (reach is not None or why == "")
        # Said only where the order would have said otherwise - the operator's A and B, whose log came after C.
        note = f" - read by {word}" if ok != ordered[0] else ""
        if ok:
            return True, f"{name} {clock} + {len(shown)} {w['logs']} to {(shown[-1].at + shift):%d %b %H:%M}{note}"
        if not walked and why == "none":
            later = [log for log in logs if log.at > base.at]
            if not later:
                return False, f"{name} {clock}, no {w['log']} after it"
            return False, (f"{name} {clock}, {w['log']} chain broken - no {w['log']} holds its {word} "
                           f"{coords.roll_from(engine, base.c)}{note}")
        if why == "invalid" and stopped is not None:
            return False, (f"{name} {clock}, {w['log']} chain broken - the {w['log']} of "
                           f"{(stopped.at + shift):%d %b %H:%M} {stopped.why}{note}")
        return False, (f"{name} {clock}, {w['log']} chain broken after {(walked[-1].at + shift):%d %b %H:%M} - no "
                       f"{w['log']} begins at {word} {walked[-1].c.last}{note}")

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
        ok, line = chain_line(base, name, clock)
        level = (4 if ok else 2) if base.level == "full" else (3 if ok else 1)
        item["level"] = max(item["level"], level)
        item["lines"].append(line)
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
        if not item["level"] and item.get("dump"):
            item["level"] = DUMP_LEVEL
        head = (names.get(item["level"]) or (f"{item['dump'].capitalize()} only" if item.get("dump") else no_base(engine)))
        head += f" on {day:%a %d %b %Y} ({zone})"
        tip = [head, *item["lines"], *(f"not usable - {line}" for line in item["unusable"])]
        item["tip"] = "\n".join(tip[:8] + ([f"... {len(tip) - 8} more"] if len(tip) > 8 else []))
    return {day: {"level": item["level"], "tip": item["tip"]} for day, item in days.items()}


#: The fewest days a calendar shows (the operator, 2026-12-08): a year of empty weeks before an instance's
#: first backup made the page long and said nothing, so a calendar starts at its first day with a backup -
#: never later than this many days back, never earlier than a year.
MIN_DAYS = 30


def weeks_for(first_day: date | None, today: date) -> int:
    """How many week columns reach back to ``first_day`` (the oldest day with a backup), and at least
    to :data:`MIN_DAYS` before ``today``; at most :data:`WEEKS`. ``None``: nothing to show but those days."""
    start = today - timedelta(days=MIN_DAYS - 1)
    if first_day is not None and first_day < start:
        start = first_day
    sunday = start - timedelta(days=(start.weekday() + 1) % 7)
    this_sunday = today - timedelta(days=(today.weekday() + 1) % 7)
    return min(WEEKS, (this_sunday - sunday).days // 7 + 1)


def grid_start(today: date, weeks: int = WEEKS) -> date:
    """The Sunday that opens the first column: a year back, as GitHub's calendar."""
    first = today - timedelta(weeks=weeks - 1)
    return first - timedelta(days=(first.weekday() + 1) % 7)


def render(days: dict[date, dict], *, engine: str, today: date, offset_minutes: int, label: str = "",
           weeks: int = WEEKS) -> str:
    """One unit's calendar as the site kit's ``k-cal`` (kit 1.12.0): Sunday first, a column a week, the
    month named over the week it starts in - except a month that starts in the very first column and
    is followed by another within three weeks, whose name would sit on the next one's (GitHub skips it).
    A day after today is kept in the grid but not shown. Each day's text is its ``aria-label``."""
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
    """One line per engine on the page, each in its own words; the clock once, on the first."""
    lines = []
    for n, engine in enumerate(engines or [""]):
        keys = "".join(f'<span class="k-cal__key"><i class="k-cal__swatch" data-k-level="{level}"></i>{escape(text)}</span>'
                       for level, text in legend_levels(engine))
        head = f'<span class="k-cal__key"><b>{escape(engine)}</b></span>' if engine else ""
        clock = (f'<span class="k-cal__key"><b>Days in the {escape(format_offset(offset_minutes))} clock</b></span>'
                 if n == 0 else "")
        lines.append(f'<div class="k-cal__keys">{head}{keys}<span class="k-cal__key"><i class="k-cal__swatch" '
                     f'data-k-level="0"></i>{escape(no_base(engine))}</span>{clock}</div>')
    return f'<div class="k-cal rp-cal rp-legend">{"".join(lines)}</div>'
