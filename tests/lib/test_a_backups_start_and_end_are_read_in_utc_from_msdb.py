"""A backup's start and end are read from the source's own record, in UTC by that backup's own offset (2.5.0.3).

On 100.250 two LOG runs were cut by deploys (2026-12-17 03:47Z and 15:35Z); ``catalog-backfill`` took their ten
``.trn`` files in with no start or end, and every page placed them on the day they were catalogued. msdb knew:
``backupset.backup_start_date`` / ``backup_finish_date`` are the instance's local time and ``time_zone`` that backup's
own offset from UTC in 15-minute units - ``time_zone`` 28 there, 10:47:04 local = 03:47:04Z. The reading is exact or
it is nothing: ``time_zone`` 127 is msdb's *unknown*, and Oracle's piece times carry no offset at all - neither is
turned into UTC by a guess.
"""

from __future__ import annotations

import pytest

from dbabrain.lib import chain_coordinates as coords


def test_a_local_msdb_moment_is_moved_by_its_own_time_zone():
    assert coords.msdb_moment_to_utc("2026-12-17T10:47:04", 28) == "2026-12-17T03:47:04Z", "100.250, +07:00"
    assert coords.msdb_moment_to_utc("2026-12-17 22:35:10", "28") == "2026-12-17T15:35:10Z"
    assert coords.msdb_moment_to_utc("2026-12-17T01:30:00", 22) == "2026-12-16T20:00:00Z", "+05:30 crosses the day"
    assert coords.msdb_moment_to_utc("2026-12-17T10:00:00", -20) == "2026-12-17T15:00:00Z", "UTC-05:00"


def test_msdbs_milliseconds_are_kept_and_a_whole_second_has_none():
    assert coords.msdb_moment_to_utc("2026-12-17T10:47:04.007", 28) == "2026-12-17T03:47:04.007Z"
    assert coords.msdb_moment_to_utc("2026-12-17T10:47:04.000", 28) == "2026-12-17T03:47:04Z"


@pytest.mark.parametrize("zone", [127, "127", None, "", "x", True, 57, -49])
def test_a_time_zone_that_states_no_offset_gives_no_moment(zone):
    assert coords.time_zone(zone) is None
    assert coords.msdb_moment_to_utc("2026-12-17T10:47:04", zone) is None, "never a guessed offset"


def test_a_moment_that_already_states_an_offset_is_not_msdbs_and_is_not_moved_again():
    assert coords.msdb_moment_to_utc("2026-12-17T10:47:04+07:00", 28) is None
    assert coords.msdb_moment_to_utc("", 28) is None and coords.msdb_moment_to_utc("not a date", 28) is None


def test_the_source_is_asked_for_each_backups_start_end_and_time_zone_beside_its_lsns():
    sql = coords.source_sql("sqlserver", ["D:\\b\\x.trn"])

    assert "CONVERT(varchar(23), bs.backup_start_date, 126)" in sql
    assert "CONVERT(varchar(23), bs.backup_finish_date, 126)" in sql and "bs.time_zone" in sql
    assert sql.index("bs.time_zone") < sql.index("FROM msdb.dbo.backupset"), "after the five LSNs, before FROM"
    assert sql.index("IN (") > sql.index("WHERE"), "the path list is the statement's only IN list"


def test_each_path_the_source_answered_has_its_moments_or_says_it_has_no_offset():
    rows = [["D:\\b\\a.trn", "1", "2", None, None, None, "2026-12-17T10:46:58", "2026-12-17T10:47:04", 28],
            ["D:\\b\\b.trn", "2", "3", None, None, None, "2026-12-17T10:50:00", "2026-12-17T10:50:01", 127],
            ["D:\\b\\c.trn", "3", "4", None, None, None]]

    found = coords.source_times("sqlserver", rows)

    assert found["D:\\b\\a.trn"] == {"backup_started_at": "2026-12-17T03:46:58Z",
                                     "backup_ended_at": "2026-12-17T03:47:04Z", "time_zone": 28}
    assert found["D:\\b\\b.trn"] == {"backup_started_at": None, "backup_ended_at": None, "time_zone": 127}
    assert found["D:\\b\\c.trn"]["backup_ended_at"] is None, "a row with no time columns gives none"
    assert coords.source_rows("sqlserver", rows)["D:\\b\\a.trn"] == {"chain_first": "1", "chain_last": "2"}, \
        "the coordinates are read as before"


def test_the_newest_backup_set_of_a_path_gives_its_moments():
    rows = [["D:\\b\\a.bak", "1", "2", None, None, None, "2026-12-01T10:00:00", "2026-12-01T10:05:00", 28],
            ["D:\\b\\a.bak", "5", "6", None, None, None, "2026-12-17T10:00:00", "2026-12-17T10:05:00", 28]]

    assert coords.source_times("sqlserver", rows)["D:\\b\\a.bak"]["backup_ended_at"] == "2026-12-17T03:05:00Z"


def test_oracle_and_postgresql_give_no_times_and_say_why():
    assert coords.TIMED == ("sqlserver",)
    assert coords.source_times("oracle", [["/u01/l0", "1000", None, "1", None, None, 0, None, None]]) == {}
    assert "no offset recorded" in coords.UNTIMED_WHY["oracle"] and "no exact UTC" in coords.UNTIMED_WHY["oracle"]
    assert "not read" in coords.UNTIMED_WHY["postgresql"]
