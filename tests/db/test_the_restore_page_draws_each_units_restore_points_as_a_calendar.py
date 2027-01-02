"""The restore page draws each unit's restore points as a calendar of days (2.0.0).

The operator, 2026-12-03 (translated): *the restore part, learn from Databasus: PostgreSQL and Oracle
by instance, SQL Server by database, drawn like GitHub's calendar of days; a day with no valid full or
diff is not coloured; a valid full without a valid log chain one colour, a valid diff without one
another, full + log another, diff + log another - at least four colours* - and *on hover, the day
itself*. The page's whole point is to say where a restore can start from today; a day coloured for a
backup that is gone, or for a chain with a hole in it, is the one mistake it must not make.

A chain is read by each engine's own numbers only (2.5.0.1), so the rows here carry them as a catalog does: a
position for every moment (:func:`_pos`), a full or level 0 at its moment, a diff naming its base, each log from
where the hour before ended to its own moment - one log of every hour, each beginning where the one before ends.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

from dbabrain.reports import backup_restore_report, restore_calendar
from dbabrain.reports.page_texts import page_rules

NOW = datetime(2026, 12, 3, 3, 0, tzinfo=timezone.utc)
SINCE = date(2026, 1, 1)


def _row(kind: str, at: str, *, ok: bool = True, **extra) -> dict:
    """A catalog row: by default verified on the repository; ``ok=False`` is a file pruned from both."""
    held = {"offload_state": "verified"} if ok else {"offload_state": None, "on_disk": 0, "state": "pruned"}
    # Every chain column, as the catalog's read has them: a row without them is refused by name (2.7.0.57).
    chain = dict.fromkeys(("chain_first", "chain_last", "chain_checkpoint", "chain_base", "chain_diff_base", "chain_timeline",
                           "chain_sequence_first", "chain_sequence_last"))
    return {"file_type": kind, "ended_at": at, "verdict": "ok", **chain, **held, **extra}


def _pos(at: str) -> int:
    """The log position at a moment - a thousand a second, the same on every engine here."""
    return int(datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp()) * 1000


def _base(kind: str, at: str, *, on: str = "", ok: bool = True, **extra) -> dict:
    """A full (FULL, FULL_BASE, RMAN_L0) or, with ``on`` - the moment of the base it names - a diff (DIFF,
    INCR_BASE, RMAN_L1): its first, last and checkpoint position its moment's, so a SQL Server base rolls forward
    from its last LSN, a PostgreSQL one from its start and an Oracle one from its checkpoint SCN alike."""
    point = _pos(at)
    named = {"chain_diff_base": _pos(on)} if on else {}
    return _row(kind, at, ok=ok, chain_first=point, chain_last=point, chain_checkpoint=point, **named, **extra)


def _log(kind: str, at: str, *, ok: bool = True, hours: int = 1) -> dict:
    """A log from where the one ``hours`` before ended to its own moment."""
    before = (datetime.fromisoformat(at.replace("Z", "+00:00")) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return _row(kind, at, ok=ok, chain_first=_pos(before), chain_last=_pos(at))


def _days(rows, *, cumulative=True, engine="sqlserver"):
    from conftest import sequenced

    return restore_calendar.unit_days(sequenced(rows), engine=engine, cumulative=cumulative, now=NOW, offset_minutes=0, since=SINCE)


def _level(rows, day, **kw):
    return _days(rows, **kw).get(date.fromisoformat(day), {"level": 0})["level"]


def _hourly(kind: str, first: str, last: str) -> list[dict]:
    """A log every hour from ``first`` to ``last`` (UTC), as a log job writes them."""
    at, end, out = datetime.fromisoformat(first.replace("Z", "+00:00")), datetime.fromisoformat(last.replace("Z", "+00:00")), []
    while at <= end:
        out.append(_log(kind, at.strftime("%Y-%m-%dT%H:%M:%SZ")))
        at += timedelta(hours=1)
    return out


def test_a_full_with_every_log_after_it_valid_is_the_best_colour():
    """2.2 (1.638; the operator, 2026-12-16): the best colour is a full's day that a point-in-time restore covers all
    24h of - from its midnight, which only a chain from the day before can reach, to the next."""
    rows = [_base("FULL", "2026-11-30T01:00:00Z"), *_hourly("LOG", "2026-11-30T02:00:00Z", "2026-12-02T00:00:00Z"),
            _base("FULL", "2026-12-01T01:00:00Z")]
    days = _days(rows)
    assert days[date(2026, 12, 1)]["level"] == 4
    assert "point in time: 00:00-24:00" in days[date(2026, 12, 1)]["tip"]
    assert days[date(2026, 11, 30)]["level"] == 2, "its first day: nothing reaches 00:00-01:00"
    assert "point in time: 01:00-24:00" in days[date(2026, 11, 30)]["tip"]


def test_one_log_gone_from_the_chain_leaves_the_full_alone():
    rows = [_base("FULL", "2026-12-01T01:00:00Z"), _log("LOG", "2026-12-01T02:00:00Z", ok=False),
            _log("LOG", "2026-12-01T03:00:00Z")]
    assert _level(rows, "2026-12-01") == 2


def test_a_full_with_no_log_after_it_has_no_chain():
    assert _level([_base("FULL", "2026-12-01T01:00:00Z")], "2026-12-01") == 2


def test_a_diff_day_is_coloured_apart_from_a_full_day():
    rows = [_base("FULL", "2026-11-29T01:00:00Z"), *_hourly("LOG", "2026-11-29T02:00:00Z", "2026-12-02T00:00:00Z"),
            _base("DIFF", "2026-12-01T01:00:00Z", on="2026-11-29T01:00:00Z")]
    days = _days(rows)
    assert days[date(2026, 12, 1)]["level"] == 3, "diff + log, the whole day"
    assert days[date(2026, 11, 29)]["level"] == 2, "the full's own first day, reached from 01:00"
    full, diff = rows[0], rows[-1]
    assert _level([full, diff], "2026-12-01") == 1, "a diff with no log after it"
    assert _level([full, diff, _log("LOG", "2026-12-01T02:00:00Z")], "2026-11-29") == 2, "the one log holds the diff's LSN, not the full's"


def test_a_day_only_logs_cover_all_24h_of_is_its_own_colour():
    """The operator, 2026-12-16: *only logs, but the whole day covered, is another colour* - between the blue and
    the red."""
    rows = [_base("FULL", "2026-11-29T01:00:00Z"), *_hourly("LOG", "2026-11-29T02:00:00Z", "2026-12-02T00:00:00Z")]
    days = _days(rows)
    assert days[date(2026, 11, 30)]["level"] == days[date(2026, 12, 1)]["level"] == restore_calendar.LOG_LEVEL == 6
    assert days[date(2026, 11, 30)]["tip"].startswith("Log chain only, covering 24h on Mon 30 Nov 2026")
    keys = [level for level, _text in restore_calendar.legend_levels("sqlserver")]
    assert keys[:3] == [4, 3, 6], "after the green and the blue, before the rust"
    assert '.rp-cal [data-k-level="6"]{background:var(--k-c2)}' in backup_restore_report.GROUPED_CSS


def test_a_chain_broken_inside_a_day_leaves_that_day_reached_in_part():
    rows = [_base("FULL", "2026-11-29T01:00:00Z"), *_hourly("LOG", "2026-11-29T02:00:00Z", "2026-11-30T10:00:00Z"),
            _log("LOG", "2026-11-30T11:00:00Z", ok=False), *_hourly("LOG", "2026-11-30T12:00:00Z", "2026-12-01T00:00:00Z")]
    day = _days(rows)[date(2026, 11, 30)]
    assert day["level"] == restore_calendar.PART_LEVEL == 7 and "point in time: 00:00-10:00" in day["tip"]
    assert day["tip"].startswith("Log chain only, not covering 24h on Mon 30 Nov 2026"), "it was drawn, and named, as a day with nothing"
    assert '.rp-cal [data-k-level="7"]{background:var(--k-c6)}' in backup_restore_report.GROUPED_CSS


def test_a_day_no_restore_reaches_a_moment_of_stays_without_a_colour():
    rows = [_base("FULL", "2026-11-29T01:00:00Z"), *_hourly("LOG", "2026-11-29T02:00:00Z", "2026-11-30T00:00:00Z")]
    days = _days(rows)
    assert days.get(date(2026, 11, 30), {"level": 0})["level"] == 0, "its midnight, where the chain ends, is no part of it"


def test_today_is_judged_up_to_now_less_the_units_rpo():
    """The operator, 2026-12-16: today is covered up to now, less the RPO - a log job every 15 minutes is never
    later than that."""
    rows = [_base("FULL", "2026-12-01T01:00:00Z"), *_hourly("LOG", "2026-12-01T02:00:00Z", "2026-12-03T02:00:00Z")]
    days = restore_calendar.unit_days(rows, engine="sqlserver", cumulative=True, now=NOW, offset_minutes=0, since=SINCE,
                                      rpo_seconds=3600)
    assert days[date(2026, 12, 3)]["level"] == 6
    assert "today, judged to now less the RPO 3,600s, 02:00" in days[date(2026, 12, 3)]["tip"]
    late = restore_calendar.unit_days(rows[:-1], engine="sqlserver", cumulative=True, now=NOW, offset_minutes=0,
                                      since=SINCE, rpo_seconds=3600)
    assert late[date(2026, 12, 3)]["level"] == restore_calendar.PART_LEVEL, "the newest log is older than the RPO allows"


def test_a_backup_of_today_newer_than_now_less_the_rpo_is_todays_restore_point():
    """2026-12-19, one server of the estate (a full a week, a diff a night, no log; RPO 172,800 s): now less the RPO lies
    before today's midnight, so today's valid diff 01:01 was cut off and the day read *No valid full or diff* over the
    line *diff 01:01, no log after it*, uncoloured."""
    rows = [_base("FULL", "2026-12-01T01:00:00Z"), _base("DIFF", "2026-12-02T01:00:00Z", on="2026-12-01T01:00:00Z"),
            _base("DIFF", "2026-12-03T01:00:00Z", on="2026-12-01T01:00:00Z")]
    for rpo in (172_800, 10_800, None):
        today = restore_calendar.unit_days(rows, engine="sqlserver", cumulative=True, now=NOW, offset_minutes=0,
                                           since=SINCE, rpo_seconds=rpo)[date(2026, 12, 3)]
        assert today["level"] == 1, (rpo, today["tip"])
        assert today["tip"].startswith("Diff, log chain not covering 24h on") and "point in time: 01:00" in today["tip"]
    full = restore_calendar.unit_days([_base("FULL", "2026-12-03T01:00:00Z")], engine="sqlserver", cumulative=True, now=NOW,
                                      offset_minutes=0, since=SINCE, rpo_seconds=172_800)[date(2026, 12, 3)]
    assert full["level"] == 2
    bad = restore_calendar.unit_days([_base("FULL", "2026-12-03T01:00:00Z", ok=False)], engine="sqlserver", cumulative=True,
                                     now=NOW, offset_minutes=0, since=SINCE, rpo_seconds=172_800)[date(2026, 12, 3)]
    assert bad["level"] == 0 and bad["tip"].startswith("No valid full or diff on"), "an unproven one still colours nothing"


def test_an_oracle_levels_own_archivelogs_carry_no_point_in_time_past_it():
    """An RMAN level 0 or 1 backs up every archivelog not yet backed up beside it (oracle_rman_database.sh): the
    redo since the backup before it, up to its own end. So a restore reaches every moment between the two - and
    none after it. Until 1.638 such a day read as a chain covering it; RAC01's 16 Dec 01:07 level 1 did."""
    l0 = _row("RMAN_L0", "2026-11-30T01:00:00Z", chain_checkpoint=100)
    own_l0 = _row("ARCHIVELOG", "2026-11-30T01:00:00Z", chain_first=50, chain_last=120)
    l1 = _row("RMAN_L1", "2026-12-01T01:00:00Z", chain_checkpoint=500, chain_diff_base=100)
    own_l1 = _row("ARCHIVELOG", "2026-12-01T01:00:00Z", chain_first=120, chain_last=520)
    days = _days([l0, own_l0, l1, own_l1], engine="oracle", cumulative=False)
    assert days[date(2026, 12, 1)]["level"] == 1
    assert "point in time: 00:00-01:00" in days[date(2026, 12, 1)]["tip"], "up to the level 1's end, not past it"
    later = _row("ARCHIVELOG", "2026-12-02T00:30:00Z", chain_first=520, chain_last=900)
    days = _days([l0, own_l0, l1, own_l1, later], engine="oracle", cumulative=False)
    assert days[date(2026, 12, 1)]["level"] == 3, "the level 0's chain to 01:00, the archivelog job's on from it"
    assert "point in time: 00:00-24:00" in days[date(2026, 12, 1)]["tip"]


def test_four_colours_are_four_different_colours():
    levels = re.search(r"\.rp-cal\{([^}]*)\}", backup_restore_report.GROUPED_CSS).group(1)
    colours = dict(re.findall(r"--k-cal-(\d):([^;}]+)", levels))
    assert sorted(colours) == ["1", "2", "3", "4"] and len(set(colours.values())) == 4, colours
    for engine in ("sqlserver", "postgresql", "oracle"):
        assert len(set(restore_calendar.levels(engine).values())) == 4, engine


def test_the_six_kinds_of_day_wear_six_of_the_kits_colours_that_stay_apart():
    """The operator, 2026-12-16: on restore.html *Incremental + WAL chain covering 24h* and *WAL chain only, covering
    24h* were nearly the same colour (Tabler's azure and indigo). The kit (1.22.0) holds a set whose first seven
    colours stay apart two by two - normal and colour-blind sight, light and dark - so the page takes its six from
    those, one each, and none from anywhere else."""
    css = backup_restore_report.GROUPED_CSS
    levels = re.search(r"\.rp-cal\{([^}]*)\}", css).group(1)
    colours = dict(re.findall(r"--k-cal-(\d):([^;}]+)", levels))
    for level in ("5", "6"):
        colours[level] = re.search(r'\.rp-cal \[data-k-level="' + level + r'"\]\{background:([^}]+)\}', css).group(1)
    assert sorted(colours) == ["1", "2", "3", "4", "5", "6"], colours
    assert len(set(colours.values())) == 6, colours
    apart = {f"var(--k-c{n})" for n in range(1, 8)}
    assert set(colours.values()) <= apart, f"a colour from outside the kit's seven: {colours}"
    assert "--tblr-" not in levels


def test_a_diff_whose_full_is_gone_is_not_a_restore_point_and_says_why():
    rows = [_base("FULL", "2026-11-30T01:00:00Z", ok=False), _base("DIFF", "2026-12-01T01:00:00Z", on="2026-11-30T01:00:00Z"),
            _log("LOG", "2026-12-01T02:00:00Z")]
    day = _days(rows)[date(2026, 12, 1)]
    assert day["level"] == 0
    assert "not usable - diff 01:00: its full no longer kept" in day["tip"]


def test_a_sql_server_diff_needs_its_full_alone_and_an_incremental_every_one_before_it():
    """Which base a diff needs is what its own numbers name (2.5.0.1): a SQL Server differential the full, a
    PostgreSQL incremental the backup before it - and that one's base in turn."""
    rows = [_base("FULL", "2026-11-29T01:00:00Z"), _base("DIFF", "2026-11-30T01:00:00Z", ok=False, on="2026-11-29T01:00:00Z"),
            _base("DIFF", "2026-12-01T01:00:00Z", on="2026-11-29T01:00:00Z")]
    assert _level(rows, "2026-12-01", cumulative=True) == 1, "a differential holds everything since its full"
    pg = [_base("FULL_BASE", "2026-11-29T01:00:00Z"),
          _base("INCR_BASE", "2026-11-30T01:00:00Z", ok=False, on="2026-11-29T01:00:00Z"),
          _base("INCR_BASE", "2026-12-01T01:00:00Z", on="2026-11-30T01:00:00Z")]
    day = _days(pg, engine="postgresql", cumulative=False)[date(2026, 12, 1)]
    assert day["level"] == 0, "an incremental builds on the one before it"
    assert "not usable - incremental 01:00: its incremental no longer kept" in day["tip"]


def test_a_failed_or_changed_file_is_not_valid():
    assert _level([_row("FULL", "2026-12-01T01:00:00Z", verdict="failed")], "2026-12-01") == 0
    assert _level([_row("FULL", "2026-12-01T01:00:00Z", state="mismatch")], "2026-12-01") == 0


def test_a_base_backup_of_several_files_is_valid_only_when_every_one_is():
    at = "2026-12-01T01:00:00Z"
    rows = [_row("FULL_BASE", at, file_name="base.tar"), _row("FULL_BASE", at, ok=False, file_name="backup_manifest"),
            _row("WAL", "2026-12-01T02:00:00Z")]
    assert _level(rows, "2026-12-01") == 0
    assert _level([rows[0], rows[2]], "2026-12-01") == 2


def test_a_day_with_a_full_a_diff_and_their_logs_is_a_full_with_its_chain_and_says_both():
    rows = [_base("FULL", "2026-11-30T01:00:00Z"), *_hourly("LOG", "2026-11-30T02:00:00Z", "2026-12-02T00:00:00Z"),
            _base("FULL", "2026-12-01T01:00:00Z"), _base("DIFF", "2026-12-01T13:00:00Z", on="2026-12-01T01:00:00Z")]
    day = _days(rows)[date(2026, 12, 1)]
    assert day["level"] == 4
    # A diff breaks no log chain: the full's runs on through it, by LSN (2.5.0.1) - not cut at the next base.
    assert "full 01:00 + 23 log(s) to 02 Dec 00:00" in day["tip"] and "diff 13:00 + 11 log(s) to 02 Dec 00:00" in day["tip"]


def test_the_days_are_the_pages_clock_and_say_which(tmp_path):
    """The operator, 2026-12-03: *a report is all local or all UTC, never both* - and every page is the
    configured clock's, so the calendar is too, and names its offset."""
    from dbabrain.db.backup_catalog import BackupCatalogStore

    rows = [_base("FULL", "2026-11-30T20:00:00Z"), _log("LOG", "2026-11-30T21:00:00Z")]
    days = restore_calendar.unit_days(rows, engine="sqlserver", cumulative=True, now=NOW, offset_minutes=7 * 60, since=SINCE)
    assert list(days) == [date(2026, 12, 1)], "20:00 UTC is the next morning at +07"
    assert days[date(2026, 12, 1)]["tip"].startswith("Full, log chain not covering 24h on Tue 01 Dec 2026 (+07)")
    assert "full 03:00 + 1 log(s) to 01 Dec 04:00" in days[date(2026, 12, 1)]["tip"]
    catalog = BackupCatalogStore(tmp_path / "catalog.sqlite")
    catalog.initialize()
    section = backup_restore_report.render_calendars(catalog, now=NOW, minutes=7 * 60)
    assert "Days and times are in the +07 clock, as everywhere on this page" in section
    assert "Days in the +07 clock" in section


def test_postgresql_and_oracle_are_told_in_their_own_words_not_sql_servers():
    """The operator, 2026-12-03: *PostgreSQL is not full + log*. A PostgreSQL day is a full or an
    incremental base backup and its WAL; an Oracle day an RMAN level 0 or level 1 and its archivelogs.
    The colours mean the same; the words are the engine's."""
    pg = [_base("FULL_BASE", "2026-11-30T01:00:00Z"), _log("WAL", "2026-11-30T02:00:00Z"),
          _base("INCR_BASE", "2026-12-01T01:00:00Z", on="2026-11-30T01:00:00Z"), _log("WAL", "2026-12-01T02:00:00Z")]
    days = _days(pg, engine="postgresql", cumulative=False)
    assert days[date(2026, 11, 30)]["tip"].startswith("Full, WAL chain not covering 24h on Mon 30 Nov 2026")
    assert "full 01:00, WAL chain broken after 30 Nov 02:00 - no WAL begins at WAL position" in days[date(2026, 11, 30)]["tip"]
    assert days[date(2026, 12, 1)]["tip"].startswith("Incremental, WAL chain not covering 24h on Tue 01 Dec 2026")
    assert "incremental 01:00 + 1 WAL file(s) to 01 Dec 02:00" in days[date(2026, 12, 1)]["tip"]
    ora = [_base("RMAN_L0", "2026-11-30T01:00:00Z"), _base("RMAN_L1", "2026-12-01T01:00:00Z", on="2026-11-30T01:00:00Z")]
    days = _days(ora, engine="oracle", cumulative=False)
    assert days[date(2026, 11, 30)]["tip"].startswith("Level 0, archivelog chain not covering 24h on Mon 30 Nov 2026")
    assert "level 1 01:00, no archivelog after it" in days[date(2026, 12, 1)]["tip"]
    for engine in ("postgresql", "oracle"):
        assert not any(" log chain" in text or "Diff" in text for text in restore_calendar.levels(engine).values()), engine
    legend = restore_calendar.legend(0, ["postgresql", "sqlserver"])
    assert "Full + WAL chain" in legend and "Full + log chain" in legend and "No valid full or incremental" in legend
    assert legend.count("Days in the +00 clock") == 1


def test_the_calendar_is_a_year_of_weeks_with_every_day_named_on_hover():
    today = date(2026, 12, 3)
    html = restore_calendar.render({today: {"level": 4, "tip": "Full + log chain on Thu 03 Dec 2026"}}, engine="sqlserver", today=today, offset_minutes=0)
    cells = re.findall(r'<span class="k-cal__day[^"]*"[^>]*>', html)
    assert len(cells) == page_rules()["restore_calendar"]["weeks"] * 7
    assert restore_calendar.grid_start(today).weekday() == 6, "a column starts on Sunday, as GitHub's"
    assert 'data-k-level="4" tabindex="0" aria-label="Full + log chain on Thu 03 Dec 2026"' in html
    assert 'aria-label="No full or diff on Wed 02 Dec 2026 (+00)"' in html, "an empty day still names itself"
    assert sum("--out" in c for c in cells) == 2, "Friday and Saturday of this week are not yet"
    assert "<span>Mon</span>" in html and "<span>Dec</span>" in html


def test_sql_server_is_drawn_by_database_and_any_other_engine_by_instance():
    mssql = [{"engine": "sqlserver", "database_name": name} for name in ("SALES", "HR", "SALES")]
    pg = [{"engine": "postgresql", "database_name": name} for name in ("cluster", "other")]
    assert [(name, cumulative, len(rows)) for name, _e, cumulative, rows in backup_restore_report._units(mssql)] == [
        ("HR", True, 1), ("SALES", True, 2)]
    assert [(name, cumulative, len(rows)) for name, _e, cumulative, rows in backup_restore_report._units(pg)] == [
        ("", False, 2)]


def test_a_calendar_starts_at_its_oldest_backup_and_shows_the_last_30_days_at_least(tmp_path):
    """The operator, 2026-12-08: *if the old days hold no file, show only the last 30 days at least - a
    file 60 to 30 days back is still shown*. A year of empty weeks made the page long and said nothing."""
    from dbabrain.db.backup_catalog import BackupCatalogStore

    today = date(2026, 12, 3)
    assert restore_calendar.weeks_for(None, today) == 5, "30 days back from a Thursday reach 5 Sundays"
    assert restore_calendar.weeks_for(today - timedelta(days=3), today) == 5
    assert restore_calendar.weeks_for(today - timedelta(days=60), today) == 9, "Sun 04 Oct to the week of 03 Dec"
    assert restore_calendar.weeks_for(date(2020, 1, 1), today) == page_rules()["restore_calendar"]["weeks"], "a year at most"
    for first in (None, today - timedelta(days=60)):
        weeks = restore_calendar.weeks_for(first, today)
        start = restore_calendar.grid_start(today, weeks)
        assert start <= (first or today - timedelta(days=29)) and start.weekday() == 6
        assert start > (first or today - timedelta(days=29)) - timedelta(days=7), "no empty week before it"

    catalog = BackupCatalogStore(tmp_path / "catalog.sqlite")
    catalog.initialize()
    catalog.record_backup_file(server_id="S1", backup_id="X", engine="sqlserver", file_name="X_FULL.bak",
                               file_type="FULL", database_name="X", file_path="/b/X_FULL.bak", verdict="ok",
                               size_bytes=10, checksum_after_backup="0" * 64, backup_ended_at="2026-12-01T01:00:00Z")
    section = backup_restore_report.render_calendars(catalog, now=NOW, minutes=0)
    assert len(re.findall(r'<span class="k-cal__day[^"]*"', section)) == 5 * 7


def test_each_server_is_a_row_of_its_own_and_its_databases_wrap_inside_it():
    """The operator, 2026-12-09: several server_ids side by side on one row grouped too much."""
    cards = re.search(r"\.rp-cards\{([^}]*)\}", backup_restore_report.GROUPED_CSS).group(1)
    card = re.search(r"\.rp-card\{([^}]*)\}", backup_restore_report.GROUPED_CSS).group(1)
    body = re.search(r"\.rp-body\{([^}]*)\}", backup_restore_report.GROUPED_CSS).group(1)
    assert "flex-direction:column" in cards and "flex-wrap" not in cards
    assert "width:100%" in card
    assert "flex-wrap:wrap" in body


def test_an_instance_says_how_many_of_its_databases_have_restore_points(tmp_path):
    """The operator, 2026-12-09: *"2 databases" should say 2 of how many*. The whole is the databases the policy asks a
    backup of, as on every other page (2.7.0.46); a count never read is said, not guessed."""
    from dbabrain.db.backup_catalog import BackupCatalogStore
    from dbabrain.lib import backup_policy
    from dbabrain.reports import backup_catalog_sections

    catalog = BackupCatalogStore(tmp_path / "catalog.sqlite")
    catalog.initialize()
    for database in ("APP", "Shop_Stag"):
        catalog.record_backup_file(server_id="S1", backup_id="X", engine="sqlserver", file_name=f"{database}_FULL.bak",
                                   file_type="FULL", database_name=database, file_path=f"/b/{database}_FULL.bak",
                                   verdict="ok", size_bytes=10, checksum_after_backup="0" * 64,
                                   backup_ended_at="2026-12-01T01:00:00Z")
    policy = {"defaults": {"types": {"FULL": {"required": True, "warn_hours": 24, "critical_hours": 48}}},
              "exclude_databases": ["Scratch"], "overrides": [{"database_name": "master", "types": {"FULL": {"required": False}}}]}
    judged = {"S1": backup_policy.evaluate_backup_policy([
        {"metric_code": "BACKUP_LAST_RESULT", "metric_item": f"{name} / {kind}", "metric_value": value, "message":
         f"database={name}, recovery_model=SIMPLE, backup_type={kind}, backup_finish_date=NULL{taken}"}
        for name, kind, value, taken in (("APP", "FULL", "5", ", evidence=backup_catalog"),
                                         ("Shop_Stag", "FULL", "5", ", evidence=backup_catalog"),
                                         ("Old", "UNKNOWN", "-1", ""), ("master", "UNKNOWN", "-1", ""),
                                         ("Scratch", "UNKNOWN", "-1", ""))], server_id="S1", policy=policy, now=NOW.replace(tzinfo=None))}

    def section(answers):
        instances = backup_catalog_sections.build_instances(catalog.coverage(), judged=answers, proofs=[],
                                                            records={"s1": {"server_id": "S1"}})
        return backup_restore_report.render_calendars(catalog, now=NOW, minutes=0, instances=instances)

    assert "2 / 3 databases" in section(judged) and "Nobody backs up (1):</span> Old" in section(judged)
    assert "2 / ? databases" in section({}) and "No backup metric is read from it" in section({})


def test_an_oracle_day_with_only_an_expdp_full_is_its_own_colour_and_a_day_with_rman_keeps_rmans():
    """The operator, 2026-12-11: *Oracle should also have expdp full, a completely different colour, shown only
    when there is no full, level 1, log* - *and with no RMAN backup, show its colour as usual*. A dump is imported,
    not restored: no archivelog rolls it forward and no level 1 builds on it."""
    only_dump = [_row("EXPDP_DUMP", "2026-11-30T22:00:00Z"), _row("ARCHIVELOG", "2026-11-30T23:00:00Z")]
    day = _days(only_dump, engine="oracle", cumulative=False)[date(2026, 11, 30)]
    assert day["level"] == restore_calendar.DUMP_LEVEL == 5
    assert day["tip"].startswith("Expdp full only on Mon 30 Nov 2026")
    assert "expdp full 22:00 (imported, no archivelog applies)" in day["tip"]
    both = [_row("RMAN_L0", "2026-12-01T01:00:00Z"), _row("ARCHIVELOG", "2026-12-01T02:00:00Z"),
            _row("EXPDP_DUMP", "2026-12-01T22:00:00Z")]
    day = _days(both, engine="oracle", cumulative=False)[date(2026, 12, 1)]
    assert day["level"] == 2 and "expdp full 22:00" in day["tip"], "the level 0 keeps RMAN's colour"
    eight_i = _days([_row("EXP_DUMP", "2026-12-02T20:00:00Z")], engine="oracle", cumulative=False)[date(2026, 12, 2)]
    assert eight_i["level"] == 5 and eight_i["tip"].startswith("Exp full only")
    gone = _days([_row("EXPDP_DUMP", "2026-12-02T20:00:00Z", ok=False)], engine="oracle", cumulative=False)[date(2026, 12, 2)]
    assert gone["level"] == 0 and "not usable - expdp full 20:00: no longer kept" in gone["tip"]


def test_a_level_1_never_builds_on_an_expdp_full_nor_do_archivelogs_chain_from_it():
    rows = [_base("EXPDP_DUMP", "2026-11-30T22:00:00Z"), _base("RMAN_L1", "2026-12-01T01:00:00Z", on="2026-11-30T22:00:00Z"),
            _log("ARCHIVELOG", "2026-12-01T02:00:00Z")]
    day = _days(rows, engine="oracle", cumulative=False)[date(2026, 12, 1)]
    assert day["level"] == 0
    assert f"not usable - level 1 01:00: the base it names (SCN {_pos('2026-11-30T22:00:00Z')}) is not in the catalog" in day["tip"]


def test_the_oracle_legend_adds_the_expdp_colour_and_the_others_do_not():
    legend = restore_calendar.legend(0, ["oracle", "sqlserver"])
    rows = {int(row.split('data-k-level="')[1][0]): re.findall(r"<td[^>]*>([^<]*)</td>", row) for row in legend.split("<tr>")[2:]}
    assert re.findall(r'<th scope="col">([^<]*)</th>', legend) == ["Colour", "oracle", "sqlserver"], "an engine a column"
    assert rows[5] == ["Expdp full only", "-"] and rows[0] == ["No valid level 0, level 1 or expdp full", "No valid full or diff"]
    assert list(rows) == [4, 3, 6, 2, 1, 7, 5, 0], "a colour a row, the best first"
    assert 5 not in {int(level) for level in re.findall(r'data-k-level="(\d)"', restore_calendar.legend(0, ["sqlserver"]))}
    assert '.rp-cal [data-k-level="5"]{background:var(--k-c1)}' in backup_restore_report.GROUPED_CSS
