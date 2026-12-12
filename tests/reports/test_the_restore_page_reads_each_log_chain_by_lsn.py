"""The restore page reads each log chain by the engine's own numbers where the catalog holds them (2.1.0, 1.570).

The operator, 2026-12-11 (translated): SQL Server, full A 7 days ago, full B 2 days ago, full C 1 day ago, no log
backup for 7 days, then log L now - *a full never breaks or truncates the log chain, so L applies after A, after B
and after C*; a differential, unlike a log, goes only with its own base full. Read by the catalog's order the page
put L in C's chain alone, and A's and B's days said "no log chain" although each restores with L. So the chain is
read by LSN (SQL Server), WAL position (PostgreSQL) and SCN (Oracle) - and a row with none keeps the order rule,
or every day catalogued before 2.1.0 would change colour on a guess.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from dbabrain.lib import chain_coordinates as coords
from dbabrain.reports import restore_calendar

NOW = datetime(2026, 12, 3, 3, 0, tzinfo=timezone.utc)
SINCE = date(2026, 1, 1)
SEGMENT = 16 * 1024 * 1024


def _row(kind: str, at: str, *, ok: bool = True, name: str = "", **chain) -> dict:
    """A catalog row, verified on the repository unless ``ok=False`` (pruned from both); ``chain`` its
    coordinates by short name - first, last, checkpoint, diff_base, timeline."""
    held = {"offload_state": "verified"} if ok else {"offload_state": None, "on_disk": 0, "state": "pruned"}
    return {"file_type": kind, "ended_at": at, "verdict": "ok", "file_name": name, **held,
            **{f"chain_{key}": str(value) for key, value in chain.items()}}


def _days(rows, *, engine="sqlserver", cumulative=None):
    cumulative = engine == "sqlserver" if cumulative is None else cumulative
    return restore_calendar.unit_days(rows, engine=engine, cumulative=cumulative, now=NOW, offset_minutes=0,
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
        assert days[date.fromisoformat(day)]["level"] == 4, (day, days[date.fromisoformat(day)]["tip"])
    assert "full 01:00 + 1 log(s) to 03 Dec 02:00 - read by LSN" in days[date(2026, 11, 26)]["tip"]
    assert "read by LSN" in days[date(2026, 12, 1)]["tip"]
    assert "read by LSN" not in days[date(2026, 12, 2)]["tip"], "C's chain is the same read either way"


def test_the_same_rows_without_lsns_are_read_by_order_as_before():
    plain = [{k: v for k, v in row.items() if not k.startswith("chain_")} for row in _abcl()]
    days = _days(plain)
    assert days[date(2026, 11, 26)]["level"] == 2 and "no log after it" in days[date(2026, 11, 26)]["tip"]
    assert days[date(2026, 12, 1)]["level"] == 2
    assert days[date(2026, 12, 2)]["level"] == 4


def test_a_full_whose_last_lsn_no_log_holds_has_a_broken_chain_not_a_good_one():
    # The log begins after A ends: the log backup between them is missing. By order it read as A's chain.
    rows = _abcl(first=A["last"] + 10)
    assert _day(rows, "2026-11-26")["level"] == 2
    assert "log chain broken - no log holds its LSN 41000000001000900" in _day(rows, "2026-11-26")["tip"]
    assert _day(rows, "2026-12-02")["level"] == 4, "C's last LSN is still in it"


def test_a_gap_between_two_logs_breaks_the_chain_there():
    rows = [_row("FULL", "2026-12-01T01:00:00Z", **A),
            _row("LOG", "2026-12-01T02:00:00Z", first=A["first"], last=A["last"] + 100),
            _row("LOG", "2026-12-01T03:00:00Z", first=A["last"] + 200, last=A["last"] + 300)]
    day = _day(rows, "2026-12-01")
    assert day["level"] == 2
    assert "log chain broken after 01 Dec 02:00 - no log begins at LSN 41000000001001000" in day["tip"]
    rows[2]["chain_first"] = str(A["last"] + 100)
    assert _day(rows, "2026-12-01")["level"] == 4, "contiguous: each log begins where the one before ends"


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
    plain = [{k: v for k, v in row.items() if not k.startswith("chain_")} for row in rows]
    assert _day(plain, "2026-12-02")["level"] == 0, "by order it was B's, and B is gone"


def test_a_diff_whose_base_is_no_catalogued_full_is_refused():
    rows = [_row("FULL", "2026-11-26T01:00:00Z", **A), _row("FULL", "2026-12-01T01:00:00Z", **B),
            _row("DIFF", "2026-12-02T01:00:00Z", first=1, last=C["last"], checkpoint=C["checkpoint"],
                 diff_base=B["checkpoint"] + 7)]
    day = _day(rows, "2026-12-02")
    assert day["level"] == 0
    assert "not usable - diff 01:00: its full (LSN 41000000050000507) is not in the catalog" in day["tip"]


def test_a_log_without_its_lsns_after_a_base_keeps_the_order_rule():
    rows = [_row("FULL", "2026-11-26T01:00:00Z", **A), _row("FULL", "2026-12-01T01:00:00Z", **B),
            _row("LOG", "2026-12-03T02:00:00Z")]
    assert _day(rows, "2026-11-26")["level"] == 2, "a log with no range could be anything: read by order"
    assert _day(rows, "2026-12-01")["level"] == 4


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
    assert day["level"] == 4 and "+ 3 WAL file(s) to 01 Dec 01:20" in day["tip"], day["tip"]
    gone = [row for row in rows if row["file_name"] != "000000010000000000000006"]
    assert _day(gone, "2026-12-01", engine="postgresql")["level"] == 2, "a segment missing is a gap"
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
    assert day["level"] == 0 and "its base (WAL position 67108904) is not in the catalog" in day["tip"]


# --------------------------------------------------------------------------- Oracle


def test_an_archivelog_applies_from_the_level_0_whose_checkpoint_scn_it_holds():
    rows = [_row("RMAN_L0", "2026-11-26T01:00:00Z", checkpoint=1000, timeline=1),
            _row("RMAN_L0", "2026-12-01T01:00:00Z", checkpoint=5000, timeline=1),
            _row("ARCHIVELOG", "2026-12-02T01:00:00Z", first=900, last=4000, timeline=1),
            _row("ARCHIVELOG", "2026-12-02T02:00:00Z", first=4000, last=9000, timeline=1)]
    days = _days(rows, engine="oracle")
    assert days[date(2026, 11, 26)]["level"] == 4 and "read by SCN" in days[date(2026, 11, 26)]["tip"]
    assert days[date(2026, 12, 1)]["level"] == 4
    rows[3]["chain_timeline"] = "2"
    assert _day(rows, "2026-12-01", engine="oracle")["level"] == 2, "another incarnation: no part of its chain"


def test_a_level_1_restores_onto_the_newest_backup_at_or_before_its_incremental_scn():
    rows = [_row("RMAN_L0", "2026-11-30T01:00:00Z", checkpoint=1000),
            _row("RMAN_L0", "2026-12-01T00:00:00Z", ok=False, checkpoint=3000),
            _row("RMAN_L1", "2026-12-01T01:00:00Z", checkpoint=5000, diff_base=1000)]
    assert _day(rows, "2026-12-01", engine="oracle")["level"] == 1, "its base is the level 0 of SCN 1000"


def test_a_dump_carries_no_coordinates_and_stays_a_level_5_day():
    rows = [_row("EXPDP_DUMP", "2026-12-01T01:00:00Z", checkpoint=1000)]
    assert _day(rows, "2026-12-01", engine="oracle")["level"] == restore_calendar.DUMP_LEVEL
