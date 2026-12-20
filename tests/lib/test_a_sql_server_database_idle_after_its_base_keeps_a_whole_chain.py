"""A SQL Server database idle after its base keeps a whole chain: its logs that end AT the point show nothing changed.

The live case of 2026-12-18 (ACME-192-0-2-53, database RPA): a differential at 20:28Z whose last LSN is
76000000527000001, then the log of 20:43 ending at that very LSN, then a log every 15 minutes beginning and ending
there - nothing was written. A log backup's last LSN is the next LSN to be written, so each of them says the
database still stood at the diff's end when it was taken. The chain rule took "no log holds the point" for a
missing log: the restore page said *log chain broken* and the RPO grew late for hours, though every log backup ran.

Such a log is still never applied - SQL Server refuses a log ending at the point as "too early" (drill 5, 2.2.0,
1.592) - but it carries the base's reach to its own time (``chain_coordinates.still``). The rule held here, for the
shared reading (``restore_set``) and the copy to another machine (``restore.position_chain``):

* idle after the diff, only still logs: whole, no log applied, reaching the newest still log;
* idle, then activity: a moment in the still span is the base alone; one after the first log holding the point
  applies it, and the walk goes on as before;
* the log ending at the point is never among the logs applied;
* a log that goes past the point while none holds it is still a gap;
* PostgreSQL and Oracle never stand still: a segment or an archivelog ends where the next begins, whatever was
  written.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from dbabrain.lib import chain_coordinates as coords
from dbabrain.lib.restore import position_chain as pc

# RPA's numbers: the diff's last LSN, and where the activity after it reached.
POINT = 76000000527000001
DIFF_FIRST = 76000000526800001
FULL = coords.Coordinates(first=76000000500000001, last=76000000500200001, checkpoint=76000000500100001)
DIFF = coords.Coordinates(first=DIFF_FIRST, last=POINT, checkpoint=DIFF_FIRST, diff_base=FULL.checkpoint)
COVERING = coords.Coordinates(first=DIFF_FIRST, last=POINT)          # 20:43, the diff's range, ending at its end
EMPTY = coords.Coordinates(first=POINT, last=POINT)                  # every log after it
HOLDER = coords.Coordinates(first=POINT, last=76000000527500001)     # 00:02, the first write after the diff
NEXT = coords.Coordinates(first=76000000527500001, last=76000000528000001)


def _set(logs, *, through=None):
    return coords.restore_set("sqlserver", ("full", FULL), [("diff", DIFF)], logs, cumulative=True, through=through)


def _idle():
    return [("17 20:43", COVERING, True), ("17 20:58", EMPTY, True), ("17 21:13", EMPTY, True)]


def test_a_log_ending_at_the_point_shows_the_database_still_there_on_sql_server_only():
    assert coords.still_at("sqlserver", COVERING, POINT) and coords.still_at("sqlserver", EMPTY, POINT)
    assert not coords.still_at("sqlserver", HOLDER, POINT), "it holds the point: it is applied, not still"
    for engine in ("postgresql", "oracle"):
        assert not coords.still_at(engine, COVERING, POINT), engine


def test_an_idle_diff_with_only_still_logs_is_whole_and_applies_no_log():
    found = _set(_idle())

    assert found.logs == () and found.why == "" and found.diffs == ("diff",)
    assert found.still == ("17 20:43", "17 20:58", "17 21:13")


def test_a_moment_in_the_still_span_restores_the_base_alone_though_a_log_holds_the_point_later():
    logs = [*_idle(), ("18 00:02", HOLDER, True), ("18 00:17", NEXT, True)]

    found = _set(logs, through=lambda item: item >= "17 21:00")

    assert found.reached and found.logs == () and "17 21:13" in found.still


def test_a_moment_after_the_still_span_applies_the_first_log_holding_the_point_and_the_walk_goes_on():
    logs = [*_idle(), ("18 00:02", HOLDER, True), ("18 00:17", NEXT, True)]

    assert _set(logs, through=lambda item: item >= "18 00:10").logs == ("18 00:02", "18 00:17")
    assert _set(logs).logs == ("18 00:02", "18 00:17"), "to the newest: the walk from the holder, as before"


def test_the_log_ending_at_the_point_is_never_applied():
    logs = [*_idle(), ("18 00:02", HOLDER, True)]

    for through in (None, lambda item: item >= "18 00:00", lambda item: item >= "17 20:50"):
        assert "17 20:43" not in _set(logs, through=through).logs


def test_still_logs_after_the_last_walked_log_carry_the_moment_without_another_log():
    logs = [("18 00:02", HOLDER, True), ("18 00:17", NEXT, True),
            ("18 00:32", coords.Coordinates(first=NEXT.last, last=NEXT.last), True)]

    found = _set(logs, through=lambda item: item >= "18 00:20")

    assert found.reached and found.logs == ("18 00:02", "18 00:17") and found.still == ("18 00:32",)


def test_a_still_log_that_is_not_valid_carries_nothing():
    logs = [("17 20:43", COVERING, True), ("17 20:58", EMPTY, False)]

    assert coords.still("sqlserver", POINT, DIFF, logs) == ["17 20:43"]


def test_a_log_past_the_point_while_none_holds_it_is_still_a_gap():
    beyond = coords.Coordinates(first=POINT + 100000, last=POINT + 200000)

    found = _set([*_idle(), ("18 00:02", beyond, True)])

    assert found.why == "none" and found.stopped == "18 00:02" and found.end == POINT and found.logs == ()


# --------------------------------------------------------------------------- the copy to another machine


def _mssql(kind: str, name: str, ended: str, c: coords.Coordinates) -> dict:
    return {"file_name": name, "file_type": kind, "database_name": "RPA", "state": "present", "verdict": "ok",
            "backup_ended_at": ended, "host_path": f"C:\\SQLBK\\RPA\\{kind}\\{name}",
            **{column: coords.as_text(value) for column, value in zip(coords.COLUMNS, (
                c.first, c.last, c.checkpoint, c.base, c.diff_base, c.timeline)) if value is not None}}


def _rpa(*, activity: bool = False) -> list[dict]:
    rows = [_mssql("FULL", "RPA_FULL.bak", "2026-12-17T12:00:00Z", FULL),
            _mssql("DIFF", "RPA_DIFF.bak", "2026-12-17T20:28:54Z", DIFF),
            _mssql("LOG", "RPA_LOG_2043.trn", "2026-12-17T20:43:00Z", COVERING),
            _mssql("LOG", "RPA_LOG_2058.trn", "2026-12-17T20:58:00Z", EMPTY),
            _mssql("LOG", "RPA_LOG_2313.trn", "2026-12-17T23:13:00Z", EMPTY)]
    if activity:
        rows += [_mssql("LOG", "RPA_LOG_0002.trn", "2026-12-18T00:02:00Z", HOLDER),
                 _mssql("LOG", "RPA_LOG_0017.trn", "2026-12-18T00:17:00Z", NEXT)]
    return rows


def _copy(rows, **kw):
    return pc.choose("sqlserver", rows, [], where=pc.SERVER, server_id="SRC", root="c:/SQLBK", **kw)


def test_the_copy_window_reaches_the_newest_still_log():
    assert _copy(_rpa()).window == "RPA from 2026-12-17 20:28:54 to 2026-12-17 23:13:00 UTC"


def test_the_copy_to_a_moment_in_the_still_span_takes_the_base_alone_and_says_why():
    chosen = _copy(_rpa(activity=True), moment=datetime(2026, 12, 17, 22, 0))

    assert list(chosen.include) == ["RPA/FULL/RPA_FULL.bak", "RPA/DIFF/RPA_DIFF.bak"]
    assert ("the 3 log(s) after RPA_DIFF.bak end at its LSN 76000000527000001: nothing was written after it until "
            "2026-12-17 23:13:00 UTC - not applied") in chosen.said


def test_the_copy_to_a_moment_after_the_first_write_takes_the_log_holding_the_point():
    chosen = _copy(_rpa(activity=True), moment=datetime(2026, 12, 18, 0, 1))

    assert list(chosen.include) == ["RPA/FULL/RPA_FULL.bak", "RPA/DIFF/RPA_DIFF.bak", "RPA/LOG/RPA_LOG_0002.trn"]


def test_the_copy_to_a_moment_after_the_newest_still_log_is_outside_the_window():
    with pytest.raises(pc.ChainRefused, match="to 2026-12-17 23:13:00 UTC"):
        _copy(_rpa(), moment=datetime(2026, 12, 17, 23, 30))
