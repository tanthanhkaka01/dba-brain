"""The restore page's calendar: a year of days, a column a week, each day coloured by what a restore
from that day's backups can do today (2.0.0).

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
  in between and the chain breaks there. Continuity is by the catalog's order of ending, as the file
  page's chain is (``build_chains``): the engine's own LSN / WAL check is the restore's, before it
  restores anything. A database in SIMPLE recovery has no log, so its days are at most a full or a diff.

A day takes the best of its bases: a full with its chain (4), a diff with its chain (3), a full (2), a diff
(1) - a day with a valid full, a valid diff and their logs is a full with its chain; its text lists both.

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
    "oracle": {"full": "level 0", "diff": "level 1", "log": "archivelog", "logs": "archivelog backup(s)"},
}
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


def no_base(engine: str) -> str:
    w = words(engine)
    return f"No valid {w['full']} or {w['diff']}"

#: Weeks shown: a year, as GitHub's calendar.
WEEKS = 53


@dataclass(frozen=True)
class _File:
    at: datetime          # when it ended, UTC
    level: str            # full / diff / log
    valid: bool
    why: str              # why it is not valid; "" when it is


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
    merged: dict[tuple[str, datetime], _File] = {}
    for row in rows:
        level = integrity.LEVEL_OF_FILE_TYPE.get(str(row.get("file_type") or "").upper(), "")
        at = _instant(row.get("ended_at") or row.get("backup_ended_at") or row.get("created_at"))
        if not level or at is None:
            continue
        why = _why_not(row)
        known = merged.get((level, at))
        if known is None or (known.valid and why):
            merged[(level, at)] = _File(at=at, level=level, valid=not why, why=why)
    return sorted(merged.values(), key=lambda f: f.at)


def unit_days(rows: list[dict], *, engine: str, cumulative: bool, now: datetime, offset_minutes: int,
              since: date) -> dict[date, dict]:
    """``{day: {"level": 0-4, "tip": text}}`` for one unit's ``rows`` - ``BackupCatalogStore.chain_rows``
    of its fulls, diffs and logs, any order - for every day from ``since`` on that has a full or a diff.
    ``cumulative``: a diff needs its full alone (SQL Server), not every incremental before it."""
    files = _files(rows)
    w, names = words(engine), levels(engine)
    shift = timedelta(minutes=offset_minutes)
    zone = format_offset(offset_minutes)
    fulls = [f for f in files if f.level == "full"]
    diffs = [f for f in files if f.level == "diff"]
    logs = [f for f in files if f.level == "log"]
    log_at = [f.at for f in logs]
    # Invalid logs counted up to each position: "every log in a range is valid" is two lookups.
    bad_before = [0]
    for f in logs:
        bad_before.append(bad_before[-1] + (0 if f.valid else 1))

    def base_full(at: datetime) -> _File | None:
        earlier = [f for f in fulls if f.at < at]
        return earlier[-1] if earlier else None

    usable: list[tuple[_File, str]] = []     # every base a restore could start from, with why a diff is not
    for f in fulls:
        usable.append((f, f.why))
    for d in diffs:
        why = d.why
        full = base_full(d.at)
        if not why:
            if full is None:
                why = f"no {w['full']} before it"
            elif not full.valid:
                why = f"its {w['full']} {full.why}"
            elif not cumulative:
                broken = next((x for x in diffs if full.at < x.at < d.at and not x.valid), None)
                if broken is not None:
                    why = f"a {w['diff']} before it {broken.why}"
        usable.append((d, why))
    usable.sort(key=lambda pair: pair[0].at)
    valid_bases = [b.at for b, why in usable if not why]

    def chain(base: _File) -> tuple[bool, int, datetime | None]:
        """Whether the logs after ``base`` up to the next valid base (or now) are all valid - and how many."""
        nxt = bisect_right(valid_bases, base.at)
        until = valid_bases[nxt] if nxt < len(valid_bases) else now
        lo, hi = bisect_right(log_at, base.at), bisect_right(log_at, until)
        count = hi - lo
        return count > 0 and bad_before[hi] == bad_before[lo], count, (log_at[hi - 1] if count else None)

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
        ok, count, last = chain(base)
        level = (4 if ok else 2) if base.level == "full" else (3 if ok else 1)
        item["level"] = max(item["level"], level)
        if ok:
            item["lines"].append(f"{name} {clock} + {count} {w['logs']} to {(last + shift):%d %b %H:%M}")
        else:
            item["lines"].append(f"{name} {clock}, " + (f"no {w['log']} after it" if not count
                                                        else f"{w['log']} chain broken ({count} {w['logs']}, not all valid)"))
    for day, item in days.items():
        head = (names[item["level"]] if item["level"] else no_base(engine)) + f" on {day:%a %d %b %Y} ({zone})"
        tip = [head, *item["lines"], *(f"not usable - {line}" for line in item["unusable"])]
        item["tip"] = "\n".join(tip[:8] + ([f"... {len(tip) - 8} more"] if len(tip) > 8 else []))
    return {day: {"level": item["level"], "tip": item["tip"]} for day, item in days.items()}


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
            tip = item["tip"] if item else f"No {w['full']} or {w['diff']} on {day:%a %d %b %Y} ({format_offset(offset_minutes)})"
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
                       for level, text in sorted(levels(engine).items(), reverse=True))
        head = f'<span class="k-cal__key"><b>{escape(engine)}</b></span>' if engine else ""
        clock = (f'<span class="k-cal__key"><b>Days in the {escape(format_offset(offset_minutes))} clock</b></span>'
                 if n == 0 else "")
        lines.append(f'<div class="k-cal__keys">{head}{keys}<span class="k-cal__key"><i class="k-cal__swatch" '
                     f'data-k-level="0"></i>{escape(no_base(engine))}</span>{clock}</div>')
    return f'<div class="k-cal rp-cal rp-legend">{"".join(lines)}</div>'
