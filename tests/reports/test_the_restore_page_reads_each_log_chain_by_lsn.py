"""The restore page reads each log chain by the engine's own numbers only (2.1.0, 1.570; 2.5.0.1).

The operator, 2026-12-11 (translated): SQL Server, full A 7 days ago, full B 2 days ago, full C 1 day ago, no log
backup for 7 days, then log L now - *a full never breaks or truncates the log chain, so L applies after A, after B
and after C*; a differential, unlike a log, goes only with its own base full. Read by the catalog's order the page
put L in C's chain alone, and A's and B's days said "no log chain" although each restores with L. So the chain is
read by LSN (SQL Server), WAL position (PostgreSQL) and SCN (Oracle).

And by those numbers only (2.5.0.1; the operator, 2026-12-18: *never fall back to reading by time, for Oracle,
PostgreSQL and SQL Server - dbabrain never falls back*). A row with no numbers used to send its unit back to the
order rule: one LOG run cut by a deploy left twelve logs on ACME-192-0-2-53 with no LSN, every base before them
was read by order, and every night's minutes before the 03:01 differential were drawn as a hole on twelve databases
whose LSNs ran unbroken. A file with no numbers is now never placed by its time - the chain stops where the numbers
stop, and the day names the file - so a page can be wrong only by saying less, never by drawing a hole or a chain
the backups do not have.

From 2.2 (1.638) a day's colour is what a point-in-time restore covers of it, all 24h or in part
(``tests/db/test_the_restore_page_draws_each_units_restore_points_as_a_calendar.py``): a chain read here shows as
the span its day's text says - ``point in time: 01:00-24:00`` - and colours every day it covers whole.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from dbabrain.lib import chain_coordinates as coords
from dbabrain.reports import restore_calendar

NOW = datetime(2026, 12, 3, 3, 0, tzinfo=timezone.utc)
SINCE = date(2026, 1, 1)
SEGMENT = 16 * 1024 * 1024


def _row(kind: str, at: str, *, ok: bool = True, name: str = "", **chain) -> dict:
    """A catalog row, verified on the repository unless ``ok=False`` (pruned from both); ``chain`` its
    coordinates by short name - first, last, checkpoint, diff_base, timeline."""
    held = {"offload_state": "verified"} if ok else {"offload_state": None, "on_disk": 0, "state": "pruned"}
    return {**dict.fromkeys(coords.COLUMNS), "file_type": kind, "ended_at": at, "verdict": "ok", "file_name": name, **held,
            **{f"chain_{key}": str(value) for key, value in chain.items()}}


def _days(rows, *, engine="sqlserver", cumulative=None):
    from conftest import sequenced

    cumulative = engine == "sqlserver" if cumulative is None else cumulative
    return restore_calendar.unit_days(sequenced(rows), engine=engine, cumulative=cumulative, now=NOW, offset_minutes=0,
                                      since=SINCE)


def _day(rows, day, **kw):
    return _days(rows, **kw).get(date.fromisoformat(day), {"level": 0, "tip": ""})


# The operator's case. LSNs of 17 digits: a float would round their last ones away.
A = dict(first=41000000001000001, last=41000000001000900, checkpoint=41000000001000500)
B = dict(first=41000000050000001, last=41000000050000900, checkpoint=41000000050000500)
C = dict(first=41000000080000001, last=41000000080000900, checkpoint=41000000080000500)
L = dict(first=41000000000900000, last=41000000099000000)


def _abcl(**log_extra):
    return [_row("FULL", "2026-11-26T01:00:00Z", **A), _row("FULL", "2026-12-01T01:00:00Z", **B),
            _row("FULL", "2026-12-02T01:00:00Z", **C), _row("LOG", "2026-12-03T02:00:00Z", **{**L, **log_extra})]


def test_the_operators_log_applies_after_every_full_whose_last_lsn_it_holds():
    days = _days(_abcl())
    for day in ("2026-11-26", "2026-12-01", "2026-12-02"):
        assert "full 01:00 + 1 log(s) to 03 Dec 02:00" in days[date.fromisoformat(day)]["tip"], day
    assert days[date(2026, 11, 26)]["level"] == 2, "A's own day: nothing reaches its first hour"
    assert days[date(2026, 11, 27)]["level"] == restore_calendar.LOG_LEVEL, "A's chain covers the days between"
    assert days[date(2026, 12, 1)]["level"] == days[date(2026, 12, 2)]["level"] == 4, "A's chain covers B's and C's whole"
    assert "read by" not in days[date(2026, 11, 26)]["tip"], "every chain is read by LSN: nothing to tell it from"


def test_the_same_rows_without_lsns_are_never_read_by_order():
    """UC-081-TC25: by order L was C's chain and C's day was covered - a chain the catalog cannot prove. Read by the
    numbers only, each full reaches its own moment and says it carries none; the log is placed nowhere."""
    plain = [{**row, **dict.fromkeys(coords.COLUMNS)} for row in _abcl()]
    days = _days(plain)
    for day in ("2026-11-26", "2026-12-01", "2026-12-02"):
        tip = days[date.fromisoformat(day)]["tip"]
        assert days[date.fromisoformat(day)]["level"] == 2, day
        assert "point in time: 01:00\n" in tip, day
        assert "full 01:00 alone - it carries no LSN to roll forward from in the catalog" in tip, day
    assert date(2026, 11, 27) not in days and date(2026, 12, 3) not in days, "a log with no range covers nothing"


def test_a_full_whose_last_lsn_no_log_holds_has_a_broken_chain_not_a_good_one():
    # The log begins after A ends: the log backup between them is missing.
    rows = _abcl(first=A["last"] + 10)
    assert "point in time: 01:00\n" in _day(rows, "2026-11-26")["tip"]
    assert "log chain broken - no log holds its LSN 41000000001000900" in _day(rows, "2026-11-26")["tip"]
    assert "full 01:00 + 1 log(s) to 03 Dec 02:00" in _day(rows, "2026-12-02")["tip"], "C's last LSN is still in it"


def test_a_gap_between_two_logs_breaks_the_chain_there():
    rows = [_row("FULL", "2026-12-01T01:00:00Z", **A),
            _row("LOG", "2026-12-01T02:00:00Z", first=A["first"], last=A["last"] + 100),
            _row("LOG", "2026-12-01T03:00:00Z", first=A["last"] + 200, last=A["last"] + 300)]
    day = _day(rows, "2026-12-01")
    assert "point in time: 01:00-02:00" in day["tip"]
    assert "log chain broken after 01 Dec 02:00 - no log begins at LSN 41000000001001000" in day["tip"]
    rows[2]["chain_first"] = str(A["last"] + 100)
    assert "point in time: 01:00-03:00" in _day(rows, "2026-12-01")["tip"], "contiguous: each log begins where the one before ends"


def test_a_log_that_is_not_valid_breaks_the_chain_read_by_lsn_too():
    rows = [_row("FULL", "2026-12-01T01:00:00Z", **A),
            _row("LOG", "2026-12-01T02:00:00Z", first=A["first"], last=A["last"] + 100),
            _row("LOG", "2026-12-01T03:00:00Z", ok=False, first=A["last"] + 100, last=A["last"] + 300)]
    day = _day(rows, "2026-12-01")
    assert day["level"] == 2 and "the log of 01 Dec 03:00 no longer kept" in day["tip"]


def test_a_diff_restores_only_onto_the_full_its_base_lsn_names():
    # B was a copy-only full (or simply pruned): the diff is A's, by its differential base LSN.
    rows = [_row("FULL", "2026-11-26T01:00:00Z", **A), _row("FULL", "2026-12-01T01:00:00Z", ok=False, **B),
            _row("DIFF", "2026-12-02T01:00:00Z", first=1, last=C["last"], checkpoint=C["checkpoint"],
                 diff_base=A["checkpoint"])]
    assert _day(rows, "2026-12-02")["level"] == 1, "valid: its full is A, not the pruned B before it"
    plain = [{**row, **dict.fromkeys(coords.COLUMNS)} for row in rows]
    day = _day(plain, "2026-12-02")
    assert day["level"] == 0, "never the newest full before it by time"
    assert "not usable - diff 01:00: it carries no base LSN in the catalog" in day["tip"]


def test_a_diff_whose_base_is_no_catalogued_full_is_refused():
    rows = [_row("FULL", "2026-11-26T01:00:00Z", **A), _row("FULL", "2026-12-01T01:00:00Z", **B),
            _row("DIFF", "2026-12-02T01:00:00Z", first=1, last=C["last"], checkpoint=C["checkpoint"],
                 diff_base=B["checkpoint"] + 7)]
    day = _day(rows, "2026-12-02")
    assert day["level"] == 0
    assert "not usable - diff 01:00: the base it names (LSN 41000000050000507) is not in the catalog" in day["tip"]


def test_a_log_without_its_lsns_is_placed_in_no_chain_and_is_named_where_the_chain_stops():
    """By order the log was B's chain and B's day was covered whole; it carries no LSN, so it is no one's."""
    rows = [_row("FULL", "2026-11-26T01:00:00Z", **A), _row("FULL", "2026-12-01T01:00:00Z", **B),
            _row("LOG", "2026-12-03T02:00:00Z", name="SALES_LOG_20261203_020000Z.trn")]
    for day in ("2026-11-26", "2026-12-01"):
        tip = _day(rows, day)["tip"]
        assert "point in time: 01:00\n" in tip, day
        assert ("full 01:00, log chain stops at the full - SALES_LOG_20261203_020000Z.trn has no LSN in the "
                "catalog") in tip, day


def test_the_rpo_follows_the_chains_read_by_lsn():
    rows = [_row("FULL", "2026-12-01T01:00:00Z", **A),
            _row("LOG", "2026-12-01T02:00:00Z", first=A["first"], last=A["last"] + 100),
            _row("LOG", "2026-12-01T03:00:00Z", first=A["last"] + 200, last=A["last"] + 300)]
    point = restore_calendar.recovery_point(rows, engine="sqlserver", cumulative=True)
    assert point["at"] == datetime(2026, 12, 1, 2, 0, tzinfo=timezone.utc), "the log after the gap is out of reach"
    assert point["most_logs"] == 1
    rows[2]["chain_first"] = str(A["last"] + 100)
    point = restore_calendar.recovery_point(rows, engine="sqlserver", cumulative=True)
    assert point["at"] == datetime(2026, 12, 1, 3, 0, tzinfo=timezone.utc) and point["most_logs"] == 2


# --------------------------------------------------------------------------- PostgreSQL


def _wal(name: str, at: str, *, ok: bool = True) -> dict:
    values = coords.postgresql_wal(name, SEGMENT)
    return _row("WAL", at, ok=ok, name=name, **{key[len("chain_"):]: value for key, value in values.items()})


def _base(kind: str, at: str, start: str, end: str, *, timeline: int = 1, parent: str = "") -> dict:
    ranges = f'[{{"Timeline": {timeline}, "Start-LSN": "{start}", "End-LSN": "{end}"}}]'
    parent_ranges = f'[{{"Timeline": {timeline}, "Start-LSN": "{parent}", "End-LSN": "{parent}"}}]' if parent else ""
    values = coords.postgresql_base(ranges, parent=parent_ranges)
    return _row(kind, at, **{key[len("chain_"):]: value for key, value in values.items()})


def test_a_postgresql_base_rolls_forward_from_the_segment_holding_its_start_lsn():
    rows = [_base("FULL_BASE", "2026-12-01T01:00:00Z", "0/5000028", "0/5000100"),
            _wal("000000010000000000000005", "2026-12-01T01:05:00Z"),
            _wal("000000010000000000000006", "2026-12-01T01:05:00Z"),
            _wal("000000010000000000000007", "2026-12-01T01:20:00Z"),
            _row("WAL", "2026-12-01T01:05:00Z", name="000000010000000000000005.00000028.backup")]
    day = _day(rows, "2026-12-01", engine="postgresql")
    assert "point in time: 01:00-01:20" in day["tip"] and "+ 3 WAL file(s) to 01 Dec 01:20" in day["tip"], day["tip"]
    gone = [row for row in rows if row["file_name"] != "000000010000000000000006"]
    assert "point in time: 01:00-01:05" in _day(gone, "2026-12-01", engine="postgresql")["tip"], "a segment missing is a gap"
    point = restore_calendar.recovery_point(rows, engine="postgresql", cumulative=False)
    assert point["most_logs"] == 2, "the segments one run archived are one point"


def test_a_segment_of_another_timeline_is_no_part_of_the_bases_chain():
    rows = [_base("FULL_BASE", "2026-12-01T01:00:00Z", "0/5000028", "0/5000100"),
            _wal("000000020000000000000005", "2026-12-01T01:05:00Z")]
    assert _day(rows, "2026-12-01", engine="postgresql")["level"] == 2


def test_an_incremental_restores_onto_the_backup_its_incremental_from_lsn_names():
    full = _base("FULL_BASE", "2026-11-30T01:00:00Z", "0/3000028", "0/3000100")
    incr = _base("INCR_BASE", "2026-12-01T01:00:00Z", "0/5000028", "0/5000100", parent="0/3000028")
    assert _day([full, incr], "2026-12-01", engine="postgresql")["level"] == 1
    stray = _base("INCR_BASE", "2026-12-01T01:00:00Z", "0/5000028", "0/5000100", parent="0/4000028")
    day = _day([full, stray], "2026-12-01", engine="postgresql")
    assert day["level"] == 0 and "the base it names (WAL position 67108904) is not in the catalog" in day["tip"]


# --------------------------------------------------------------------------- Oracle


def test_an_archivelog_applies_from_the_level_0_whose_checkpoint_scn_it_holds():
    rows = [_row("RMAN_L0", "2026-11-26T01:00:00Z", checkpoint=1000, timeline=1),
            _row("RMAN_L0", "2026-12-01T01:00:00Z", checkpoint=5000, timeline=1),
            _row("ARCHIVELOG", "2026-12-02T01:00:00Z", first=900, last=4000, timeline=1),
            _row("ARCHIVELOG", "2026-12-02T02:00:00Z", first=4000, last=9000, timeline=1)]
    days = _days(rows, engine="oracle")
    assert "point in time: 01:00-24:00" in days[date(2026, 11, 26)]["tip"]
    assert "level 0 01:00 + 2 archivelog backup(s) to 02 Dec 02:00" in days[date(2026, 11, 26)]["tip"]
    assert days[date(2026, 12, 1)]["level"] == 4, "the first level 0's chain covers the second's day whole"
    rows[3]["chain_timeline"] = "2"
    day = _day(rows, "2026-12-01", engine="oracle")
    assert "level 0 01:00, archivelog chain broken - no archivelog holds its SCN 5000" in day["tip"], "another incarnation: no part of its chain"
    assert day["level"] == 4, "the first level 0's chain, to the archivelog of its own incarnation, still covers the day"


def test_a_level_1_restores_onto_the_newest_backup_at_or_before_its_incremental_scn():
    rows = [_row("RMAN_L0", "2026-11-30T01:00:00Z", checkpoint=1000),
            _row("RMAN_L0", "2026-12-01T00:00:00Z", ok=False, checkpoint=3000),
            _row("RMAN_L1", "2026-12-01T01:00:00Z", checkpoint=5000, diff_base=1000)]
    assert _day(rows, "2026-12-01", engine="oracle")["level"] == 1, "its base is the level 0 of SCN 1000"


def test_a_dump_carries_no_coordinates_and_stays_a_level_5_day():
    rows = [_row("EXPDP_DUMP", "2026-12-01T01:00:00Z", checkpoint=1000)]
    assert _day(rows, "2026-12-01", engine="oracle")["level"] == restore_calendar.DUMP_LEVEL


# --------------------------------------------------------------------------- by the numbers only (2.5.0.1)


def _night(*, blank: str = "") -> list[dict]:
    """ACME-192-0-2-53's shape: a full at 03:01, a differential every night at 03:01, a log every 15 minutes at
    :04, :19, :34 and :49 - each log beginning where the one before ends, straight through every differential (a
    differential truncates no log). ``blank``: the moment of the one log the catalog holds no LSN for, as a LOG run
    cut by a deploy leaves it."""
    zero = datetime(2026, 11, 28, 0, 0, tzinfo=timezone.utc)

    def lsn(moment: datetime) -> int:
        return 52000000000000000 + int((moment - zero).total_seconds() // 60) * 1000

    def at(moment: datetime) -> str:
        return moment.strftime("%Y-%m-%dT%H:%M:%SZ")

    full_at = datetime(2026, 11, 28, 3, 1, tzinfo=timezone.utc)
    checkpoint = lsn(full_at) - 400
    rows = [_row("FULL", at(full_at), first=lsn(full_at) - 500, last=lsn(full_at), checkpoint=checkpoint)]
    for nights in range(1, 5):
        moment = full_at + timedelta(days=nights)
        rows.append(_row("DIFF", at(moment), first=lsn(moment) - 500, last=lsn(moment),
                         checkpoint=lsn(moment) - 400, diff_base=checkpoint))
    moment = full_at + timedelta(minutes=3)
    while moment < NOW:
        name = f"Digitalization_LOG_{moment:%Y%m%d_%H%M%S}Z.trn"
        if at(moment) == blank:
            rows.append(_row("LOG", at(moment), name=name))
        else:
            rows.append(_row("LOG", at(moment), name=name, first=lsn(moment - timedelta(minutes=15)), last=lsn(moment)))
        moment += timedelta(minutes=15)
    return rows


def test_nightly_differentials_with_lsns_running_through_them_leave_no_hole_before_any_of_them():
    """UC-081-TC52, the RIGHT side of 50.253: every night's differential is a base of its own, and no reason for
    the chain before it to stop - each day after the full is covered all 24h."""
    days = _days(_night())

    for day in ("2026-11-29", "2026-11-30", "2026-12-01", "2026-12-02"):
        assert days[date.fromisoformat(day)]["level"] == 3, day
        assert "point in time: 00:00-24:00" in days[date.fromisoformat(day)]["tip"], day
        assert "stops" not in days[date.fromisoformat(day)]["tip"] and "broken" not in days[date.fromisoformat(day)]["tip"]
    assert "diff 03:01 + 96 log(s) to 03 Dec 02:49" in days[date(2026, 12, 2)]["tip"]
    assert "point in time: 03:01-24:00" in days[date(2026, 11, 28)]["tip"]


def test_one_log_with_no_lsn_stops_the_chains_there_and_names_it_without_a_hole_at_any_earlier_differential():
    """UC-081-TC53, the WRONG side of 50.253: the log of 01 Dec 02:34 carries no LSN. The bases before it are read by
    LSN up to the log before it - through 29 and 30 Nov's differentials, so those days stay whole - and stop there,
    naming the file; the differential after it reads on. Read by order, each night had a hole before its
    differential."""
    days = _days(_night(blank="2026-12-01T02:34:00Z"))

    for day in ("2026-11-29", "2026-11-30"):
        assert days[date.fromisoformat(day)]["level"] == 3, day
        assert "point in time: 00:00-24:00" in days[date.fromisoformat(day)]["tip"], day
    first = days[date(2026, 12, 1)]
    assert first["level"] == 1 and "point in time: 00:00-02:19, 03:01-24:00" in first["tip"], first["tip"]
    assert ("diff 03:01 + 190 log(s), log chain stops after 01 Dec 02:19 - Digitalization_LOG_20261201_023400Z.trn "
            "has no LSN in the catalog") in days[date(2026, 11, 29)]["tip"]
    assert "diff 03:01 + 94 log(s), log chain stops after 01 Dec 02:19" in days[date(2026, 11, 30)]["tip"]
    assert "diff 03:01 + 192 log(s) to 03 Dec 02:49" in first["tip"], "the diff after it reads on by LSN"
    assert days[date(2026, 12, 2)]["level"] == 3


def test_a_base_with_no_roll_forward_point_reaches_only_itself_and_a_diff_naming_no_base_is_no_restore_point():
    """UC-081-TC54: what the catalog holds no number for is never placed by its time - said, not guessed."""
    rows = [_row("FULL", "2026-12-01T01:00:00Z"),
            _row("LOG", "2026-12-01T02:00:00Z", first=A["first"], last=A["last"] + 100),
            _row("DIFF", "2026-12-02T01:00:00Z", first=1, last=C["last"], checkpoint=C["checkpoint"])]
    days = _days(rows)
    assert days[date(2026, 12, 1)]["level"] == 2 and "point in time: 01:00\n" in days[date(2026, 12, 1)]["tip"]
    assert "full 01:00 alone - it carries no LSN to roll forward from in the catalog" in days[date(2026, 12, 1)]["tip"]
    assert days[date(2026, 12, 2)]["level"] == 0
    assert "not usable - diff 01:00: it carries no base LSN in the catalog" in days[date(2026, 12, 2)]["tip"]
    point = restore_calendar.recovery_point(rows, engine="sqlserver", cumulative=True)
    assert point["at"] == datetime(2026, 12, 1, 1, 0, tzinfo=timezone.utc) and point["by"] == "full", "no log placed"
    oracle = _days([_row("RMAN_L0", "2026-12-01T01:00:00Z"), _row("RMAN_L1", "2026-12-02T01:00:00Z", checkpoint=5000)],
                   engine="oracle")
    assert "level 0 01:00 alone - it carries no SCN to roll forward from in the catalog" in oracle[date(2026, 12, 1)]["tip"]
    assert "not usable - level 1 01:00: it carries no base SCN in the catalog" in oracle[date(2026, 12, 2)]["tip"]


def test_one_wal_segment_or_archivelog_with_no_range_stops_the_chain_there_by_name():
    """UC-081-TC55: the same on PostgreSQL and Oracle - the file after the one with no range is never joined on by
    its time."""
    pg = [_base("FULL_BASE", "2026-12-01T01:00:00Z", "0/5000028", "0/5000100"),
          _wal("000000010000000000000005", "2026-12-01T01:05:00Z"),
          _row("WAL", "2026-12-01T01:05:00Z", name="000000010000000000000006"),
          _wal("000000010000000000000007", "2026-12-01T01:20:00Z")]
    day = _day(pg, "2026-12-01", engine="postgresql")
    assert "point in time: 01:00-01:05" in day["tip"], day["tip"]
    assert ("full 01:00 + 1 WAL file(s), WAL chain stops after 01 Dec 01:05 at the latest - 000000010000000000000006 has no WAL "
            "position in the catalog") in day["tip"], "01:05 is when a run listed it"
    ora = [_row("RMAN_L0", "2026-12-01T01:00:00Z", checkpoint=1000, timeline=1),
           _row("ARCHIVELOG", "2026-12-01T02:00:00Z", first=900, last=2000, timeline=1),
           _row("ARCHIVELOG", "2026-12-01T03:00:00Z", name="ORCL_ARC_20261201_030000.bkp"),
           _row("ARCHIVELOG", "2026-12-01T04:00:00Z", first=3000, last=4000, timeline=1)]
    day = _day(ora, "2026-12-01", engine="oracle")
    assert "point in time: 01:00-02:00" in day["tip"], day["tip"]
    assert ("level 0 01:00 + 1 archivelog backup(s), archivelog chain stops after 01 Dec 02:00 - "
            "ORCL_ARC_20261201_030000.bkp has no SCN in the catalog") in day["tip"]


def test_a_wal_chain_ends_when_its_last_segment_was_written_not_when_a_run_listed_it():
    """2026-12-26: a host hung at 13:36, was up at 13:59, and the run of 14:02 listed what had been archived until then. The page
    offered 13:50, which no restore reaches."""
    from conftest import sequenced

    listed = "2026-12-01T14:02:00Z"
    pg = [_base("FULL_BASE", "2026-12-01T01:00:00Z", "0/5000028", "0/5000100"),
          {**_wal("000000010000000000000005", listed), "mtime_utc": "2026-12-01T13:31:00Z"},
          {**_wal("000000010000000000000006", listed), "mtime_utc": "2026-12-01T13:34:00Z"},
          {**_wal("000000010000000000000007", listed), "mtime_utc": "2026-12-01T13:35:00Z", "verdict": "verify_failed"},
          {**_wal("000000010000000000000008", listed), "mtime_utc": "2026-12-01T14:01:00Z"}]
    day = _day(pg, "2026-12-01", engine="postgresql")

    assert "point in time: 01:00-13:34" in day["tip"] and "at the latest" not in day["tip"], day["tip"]
    assert "WAL chain broken - the WAL of 01 Dec 13:35 verdict verify_failed" in day["tip"]
    point = restore_calendar.recovery_point(sequenced(pg), engine="postgresql", cumulative=False)
    assert f"{point['at']:%H:%M}" == "13:34", "and the RPO is counted from there"


def test_the_restore_page_holds_no_reading_by_order():
    """UC-081-TC56: the order rule is gone, not merely unused (2.5.0.1) - no fallback is left to be reached again."""
    source = Path(restore_calendar.__file__).read_text(encoding="utf-8")

    for words in ("by_order", "until_of", "readable(", "_by_coordinates", "bisect", "base_full"):
        assert words not in source, words
