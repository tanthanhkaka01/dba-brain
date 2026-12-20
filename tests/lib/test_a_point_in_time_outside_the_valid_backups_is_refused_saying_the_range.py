"""A point in time is chosen from the backups that carry their position, and one outside what they restore to is
refused saying the range - from which moment to which - for PostgreSQL, Oracle and SQL Server alike (2.2, 1.605).

Until 2.2 a backup with no position anywhere in what was kept refused every restore of the server, the newest
included, though the chain chosen could never hold it: on 2026-12-15 the store's PostgreSQL had 25 fulls and 71
incrementals catalogued before positions were recorded, and only the newer ones placed. The operator, the same day:
*only the backups with their position count, and the point in time is chosen from the valid files - full, diff and
log*; *a point in time in 2000 must be told*; *refusing is one thing, but it must say the range, from which point in
time to which*; *the same for Oracle, PostgreSQL and SQL Server, with tests that catch it*. So every plan says the
window, and a moment before the earliest placed full - or past what the logs certainly reach - is refused naming it.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from dbabrain.lib.restore import position_chain as pc
from test_a_restore_copies_the_chain_its_positions_name import (
    ROOT, _app, _base, _oracle_catalog, _postgresql_catalog, _row, _run,
)

YEAR_2000 = datetime(2000, 1, 1)
NEXT_YEAR = datetime(2027, 12, 1)

#: What each engine's catalog of the chain test restores to: the end of its earliest full whose logs pass it, to the
#: latest moment its logs certainly pass (PostgreSQL / Oracle: the start of the sweep before the last one walked;
#: SQL Server: the end of its last log).
WINDOWS = {
    "postgresql": "from 2026-12-01 10:00:00 to 2026-12-01 11:30:00 UTC",
    "oracle": "from 2026-12-01 10:00:00 to 2026-12-01 12:30:00 UTC",
    "sqlserver": "APP from 2026-11-29 20:00:32 to 2026-11-29 20:50:00 UTC",
}


def _catalog(engine: str):
    if engine == "postgresql":
        return _postgresql_catalog()
    if engine == "oracle":
        return _oracle_catalog()
    return _app(), []


def _choose(engine: str, moment: datetime | None = None, rows=None, runs=None):
    from conftest import sequenced

    if rows is None:
        rows, runs = _catalog(engine)
    return pc.choose(engine, sequenced(rows), runs, moment=moment, where=pc.SERVER, server_id="SRC", root=ROOT)


@pytest.mark.parametrize("engine", sorted(WINDOWS))
def test_a_point_in_time_in_2000_is_refused_saying_from_which_moment_to_which(engine):
    with pytest.raises(pc.ChainRefused) as refused:
        _choose(engine, YEAR_2000)
    said = str(refused.value)
    assert "2000-01-01 00:00:00 UTC is outside what the valid backups restore to" in said
    assert WINDOWS[engine] in said and "Nothing was copied" in said


@pytest.mark.parametrize("engine", sorted(WINDOWS))
def test_a_point_in_time_past_what_the_logs_certainly_reach_is_refused_saying_the_range(engine):
    with pytest.raises(pc.ChainRefused, match="2027-12-01 00:00:00 UTC is outside what the valid backups restore to"):
        _choose(engine, NEXT_YEAR)


@pytest.mark.parametrize("engine", sorted(WINDOWS))
def test_every_plan_says_the_range_the_valid_backups_restore_to(engine):
    chosen = _choose(engine)
    assert WINDOWS[engine] in chosen.window and WINDOWS[engine] in chosen.said


@pytest.mark.parametrize("engine, moment", [
    ("postgresql", datetime(2026, 12, 1, 11, 20)),
    ("oracle", datetime(2026, 12, 1, 11, 0)),
    ("sqlserver", datetime(2026, 11, 29, 20, 30)),
])
def test_a_point_in_time_inside_the_range_is_restored_and_reached(engine, moment):
    assert _choose(engine, moment).reached


def test_postgresql_an_unplaced_newer_full_neither_blocks_the_restore_nor_shifts_the_range():
    """The store's case: newer bases placed, older ones not - or the other way round - and the chain still proven."""
    rows, runs = _postgresql_catalog()
    rows += _base("20261201T113000Z_FULL", "FULL_BASE", 9, start=None, began="2026-12-01T11:30:00",
                  ended="2026-12-01T11:40:00")
    runs.append(_run(9, "PG_DB", "2026-12-01T11:30:00", "2026-12-01T11:40:00"))
    chosen = _choose("postgresql", rows=rows, runs=runs)
    assert chosen.members == ("20261201T090000Z_FULL", "20261201T104500Z_INCR")
    assert WINDOWS["postgresql"] in chosen.window and "20261201T113000Z_FULL" in chosen.said


def test_postgresql_only_unplaced_bases_name_them_and_catalog_chain_coordinates():
    rows, runs = _postgresql_catalog(placed=False)
    with pytest.raises(pc.ChainNotPlaced, match="no full base backup with its WAL position.*20261201T090000Z_FULL.*"
                                                "catalog-chain-coordinates"):
        _choose("postgresql", rows=rows, runs=runs)


def test_oracle_a_level_1_after_one_left_out_is_left_out_too_and_the_logs_roll_from_the_chain():
    """A differential level 1 holds the blocks changed since the level 1 before it: with that one left out (no SCN),
    applying it would skip the blocks in between - the archived logs roll on from the last one that applies."""
    rows, runs = _oracle_catalog()
    for row in rows:
        if row["file_name"] == "L1_a.bkp":
            row["chain_checkpoint"] = None                   # catalogued with no SCN: left out
    rows.append(_row("L1_b.bkp", "RMAN_L1", 207, ended="2026-12-01T13:00:00", chain_checkpoint=2600,
                     chain_diff_base=2100, chain_timeline=1))
    runs.append(_run(207, "ORA_DB", "2026-12-01T12:50:00", "2026-12-01T13:00:00"))
    chosen = _choose("oracle", rows=rows, runs=runs)
    assert "L1_a.bkp" not in chosen.include and "L1_b.bkp" not in chosen.include
    assert "run 207 left out: its incremental SCN 2100 does not follow this chain (checkpoint 1000)" in chosen.said
    assert {"arch_202.bkp", "arch_203.bkp", "arch_205.bkp", "arch_206.bkp"} <= set(chosen.include)


def test_sql_server_a_database_with_no_log_backup_restores_to_its_newest_full_or_differential_and_no_later():
    rows = _app(logs=False)
    assert _choose("sqlserver", datetime(2026, 11, 27), rows=rows).include == ("APP/FULL/APP_FULL_1.bak",)
    with pytest.raises(pc.ChainRefused, match="APP: 2026-12-05 00:00:00 UTC is outside what the valid backups restore "
                                              "to - from 2026-11-25 18:00:00 to 2026-11-29 21:00:00 UTC"):
        _choose("sqlserver", datetime(2026, 12, 5), rows=rows)
