"""The restore page draws each unit's restore points as a calendar of days (2.0.0).

The operator, 2026-12-03 (translated): *the restore part, learn from Databasus: PostgreSQL and Oracle
by instance, SQL Server by database, drawn like GitHub's calendar of days; a day with no valid full or
diff is not coloured; a valid full without a valid log chain one colour, a valid diff without one
another, full + log another, diff + log another - at least four colours* - and *on hover, the day
itself*. The page's whole point is to say where a restore can start from today; a day coloured for a
backup that is gone, or for a chain with a hole in it, is the one mistake it must not make.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

from dbabrain.reports import backup_restore_report, restore_calendar

NOW = datetime(2026, 12, 3, 3, 0, tzinfo=timezone.utc)
SINCE = date(2026, 1, 1)


def _row(kind: str, at: str, *, ok: bool = True, **extra) -> dict:
    """A catalog row: by default verified on the repository; ``ok=False`` is a file pruned from both."""
    held = {"offload_state": "verified"} if ok else {"offload_state": None, "on_disk": 0, "state": "pruned"}
    return {"file_type": kind, "ended_at": at, "verdict": "ok", **held, **extra}


def _days(rows, *, cumulative=True, engine="sqlserver"):
    return restore_calendar.unit_days(rows, engine=engine, cumulative=cumulative, now=NOW, offset_minutes=0, since=SINCE)


def _level(rows, day, **kw):
    return _days(rows, **kw).get(date.fromisoformat(day), {"level": 0})["level"]


def test_a_full_with_every_log_after_it_valid_is_the_best_colour():
    rows = [_row("FULL", "2026-12-01T01:00:00Z"), _row("LOG", "2026-12-01T02:00:00Z"), _row("LOG", "2026-12-01T03:00:00Z")]
    days = _days(rows)
    assert days[date(2026, 12, 1)]["level"] == 4
    assert "full 01:00 + 2 log(s) to 01 Dec 03:00" in days[date(2026, 12, 1)]["tip"]


def test_one_log_gone_from_the_chain_leaves_the_full_alone():
    rows = [_row("FULL", "2026-12-01T01:00:00Z"), _row("LOG", "2026-12-01T02:00:00Z", ok=False),
            _row("LOG", "2026-12-01T03:00:00Z")]
    assert _level(rows, "2026-12-01") == 2


def test_a_full_with_no_log_after_it_has_no_chain():
    assert _level([_row("FULL", "2026-12-01T01:00:00Z")], "2026-12-01") == 2


def test_a_diff_day_is_coloured_apart_from_a_full_day():
    rows = [_row("FULL", "2026-11-30T01:00:00Z"), _row("LOG", "2026-11-30T02:00:00Z"),
            _row("DIFF", "2026-12-01T01:00:00Z"), _row("LOG", "2026-12-01T02:00:00Z")]
    days = _days(rows)
    assert days[date(2026, 12, 1)]["level"] == 3, "diff + log"
    assert days[date(2026, 11, 30)]["level"] == 4, "the full's chain: its logs up to the diff, the next valid base"
    assert "+ 1 log(s) to 30 Nov 02:00" in days[date(2026, 11, 30)]["tip"]
    assert _level([rows[0], rows[2]], "2026-12-01") == 1, "a diff with no log after it"
    assert _level([rows[0], rows[2], rows[3]], "2026-11-30") == 2, "no log between the full and the next base"


def test_four_colours_are_four_different_colours():
    levels = re.search(r"\.rp-cal\{([^}]*)\}", backup_restore_report.GROUPED_CSS).group(1)
    colours = dict(re.findall(r"--k-cal-(\d):([^;}]+)", levels))
    assert sorted(colours) == ["1", "2", "3", "4"] and len(set(colours.values())) == 4, colours
    for engine in ("sqlserver", "postgresql", "oracle"):
        assert len(set(restore_calendar.levels(engine).values())) == 4, engine


def test_a_diff_whose_full_is_gone_is_not_a_restore_point_and_says_why():
    rows = [_row("FULL", "2026-11-30T01:00:00Z", ok=False), _row("DIFF", "2026-12-01T01:00:00Z"),
            _row("LOG", "2026-12-01T02:00:00Z")]
    day = _days(rows)[date(2026, 12, 1)]
    assert day["level"] == 0
    assert "not usable - diff 01:00: its full no longer kept" in day["tip"]


def test_a_sql_server_diff_needs_its_full_alone_and_an_incremental_every_one_before_it():
    rows = [_row("FULL", "2026-11-29T01:00:00Z"), _row("DIFF", "2026-11-30T01:00:00Z", ok=False),
            _row("DIFF", "2026-12-01T01:00:00Z")]
    assert _level(rows, "2026-12-01", cumulative=True) == 1, "a differential holds everything since its full"
    assert _level(rows, "2026-12-01", cumulative=False) == 0, "an incremental builds on the one before it"


def test_a_failed_or_changed_file_is_not_valid():
    assert _level([_row("FULL", "2026-12-01T01:00:00Z", verdict="failed")], "2026-12-01") == 0
    assert _level([_row("FULL", "2026-12-01T01:00:00Z", state="mismatch")], "2026-12-01") == 0


def test_a_base_backup_of_several_files_is_valid_only_when_every_one_is():
    at = "2026-12-01T01:00:00Z"
    rows = [_row("FULL_BASE", at, file_name="base.tar"), _row("FULL_BASE", at, ok=False, file_name="backup_manifest"),
            _row("WAL", "2026-12-01T02:00:00Z")]
    assert _level(rows, "2026-12-01") == 0
    assert _level([rows[0], rows[2]], "2026-12-01") == 4


def test_a_day_with_a_full_a_diff_and_their_logs_is_a_full_with_its_chain_and_says_both():
    rows = [_row("FULL", "2026-12-01T01:00:00Z"), _row("LOG", "2026-12-01T02:00:00Z"),
            _row("DIFF", "2026-12-01T13:00:00Z"), _row("LOG", "2026-12-01T14:00:00Z")]
    day = _days(rows)[date(2026, 12, 1)]
    assert day["level"] == 4
    assert "full 01:00 + 1 log(s)" in day["tip"] and "diff 13:00 + 1 log(s)" in day["tip"]


def test_the_days_are_the_pages_clock_and_say_which(tmp_path):
    """The operator, 2026-12-03: *a report is all local or all UTC, never both* - and every page is the
    configured clock's, so the calendar is too, and names its offset."""
    from dbabrain.db.backup_catalog import BackupCatalogStore

    rows = [_row("FULL", "2026-11-30T20:00:00Z"), _row("LOG", "2026-11-30T21:00:00Z")]
    days = restore_calendar.unit_days(rows, engine="sqlserver", cumulative=True, now=NOW, offset_minutes=7 * 60, since=SINCE)
    assert list(days) == [date(2026, 12, 1)], "20:00 UTC is the next morning at +07"
    assert days[date(2026, 12, 1)]["tip"].startswith("Full + log chain on Tue 01 Dec 2026 (+07)")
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
    pg = [_row("FULL_BASE", "2026-11-30T01:00:00Z"), _row("WAL", "2026-11-30T02:00:00Z"),
          _row("INCR_BASE", "2026-12-01T01:00:00Z"), _row("WAL", "2026-12-01T02:00:00Z")]
    days = _days(pg, engine="postgresql", cumulative=False)
    assert days[date(2026, 11, 30)]["tip"].startswith("Full + WAL chain on Mon 30 Nov 2026")
    assert "full 01:00 + 1 WAL file(s) to 30 Nov 02:00" in days[date(2026, 11, 30)]["tip"]
    assert days[date(2026, 12, 1)]["tip"].startswith("Incremental + WAL chain on Tue 01 Dec 2026")
    ora = [_row("RMAN_L0", "2026-11-30T01:00:00Z"), _row("RMAN_L1", "2026-12-01T01:00:00Z")]
    days = _days(ora, engine="oracle", cumulative=False)
    assert days[date(2026, 11, 30)]["tip"].startswith("Level 0, no archivelog chain on Mon 30 Nov 2026")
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
    assert len(cells) == restore_calendar.WEEKS * 7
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
    assert restore_calendar.weeks_for(date(2020, 1, 1), today) == restore_calendar.WEEKS, "a year at most"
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
    """The operator, 2026-12-09: *"2 databases" should say 2 of how many*. The whole is what the instance
    itself reported (DATABASE_CONFIG), less the ones the config exempts; a count never read is said, not guessed."""
    from dbabrain.db.backup_catalog import BackupCatalogStore

    catalog = BackupCatalogStore(tmp_path / "catalog.sqlite")
    catalog.initialize()
    for database in ("APP", "Tpro_Stag"):
        catalog.record_backup_file(server_id="S1", backup_id="X", engine="sqlserver", file_name=f"{database}_FULL.bak",
                                   file_type="FULL", database_name=database, file_path=f"/b/{database}_FULL.bak",
                                   verdict="ok", size_bytes=10, checksum_after_backup="0" * 64,
                                   backup_ended_at="2026-12-01T01:00:00Z")
    collected = {("S1", name): "FULL" for name in ("master", "model", "msdb", "tempdb", "APP", "Tpro_Stag", "Old")}
    on_instance = backup_restore_report.instance_databases(collected, exempt=("master", "model", "msdb", "tempdb"))
    assert on_instance == {"S1": ["APP", "Old", "Tpro_Stag"]}
    section = backup_restore_report.render_calendars(catalog, now=NOW, minutes=0, on_instance=on_instance)
    assert "2 / 3 databases" in section
    unread = backup_restore_report.render_calendars(catalog, now=NOW, minutes=0, on_instance=None)
    assert "2 / ? databases" in unread and "reported no database list" in unread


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
    assert day["level"] == 4 and "expdp full 22:00" in day["tip"]
    eight_i = _days([_row("EXP_DUMP", "2026-12-02T20:00:00Z")], engine="oracle", cumulative=False)[date(2026, 12, 2)]
    assert eight_i["level"] == 5 and eight_i["tip"].startswith("Exp full only")
    gone = _days([_row("EXPDP_DUMP", "2026-12-02T20:00:00Z", ok=False)], engine="oracle", cumulative=False)[date(2026, 12, 2)]
    assert gone["level"] == 0 and "not usable - expdp full 20:00: no longer kept" in gone["tip"]


def test_a_level_1_never_builds_on_an_expdp_full_nor_do_archivelogs_chain_from_it():
    rows = [_row("EXPDP_DUMP", "2026-11-30T22:00:00Z"), _row("RMAN_L1", "2026-12-01T01:00:00Z"),
            _row("ARCHIVELOG", "2026-12-01T02:00:00Z")]
    day = _days(rows, engine="oracle", cumulative=False)[date(2026, 12, 1)]
    assert day["level"] == 0 and "not usable - level 1 01:00: no level 0 before it" in day["tip"]


def test_the_oracle_legend_adds_the_expdp_colour_and_the_others_do_not():
    legend = restore_calendar.legend(0, ["oracle", "sqlserver"])
    oracle, sqlserver = legend.split('<div class="k-cal__keys">')[1:3]
    assert 'data-k-level="5"></i>Expdp full only' in oracle and "No valid level 0, level 1 or expdp full" in oracle
    assert 'data-k-level="5"' not in sqlserver
    assert '.rp-cal [data-k-level="5"]{background:var(--tblr-purple)}' in backup_restore_report.GROUPED_CSS
