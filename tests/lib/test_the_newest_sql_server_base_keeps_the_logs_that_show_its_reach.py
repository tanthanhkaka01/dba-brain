"""A SQL Server retention keeps the logs that show how far the newest base reaches, while that base stays (2.3).

A log backup that ends where a chain ends - at a diff's last LSN, or at the end of the logs after it - is never
applied, but shows nothing was written there until it was taken (``chain_coordinates.still``): the restore page and
the planner read the newest base as restorable up to the newest such log. ``still_needed`` treated such a log as
needed by nothing (first = last LSN, it holds nothing to apply), so a retention could remove it and the newest
base's reach fell back to the base's own time, though the database had written nothing in between.

So, while the newest base stays, the logs that show its chain end unchanged stay, and the logs walked to them. An
older base's still logs are needed by nothing once a newer base is listed, and a base that goes takes no log with it.
The rule only ever spares.
"""

from __future__ import annotations

from dbabrain.lib import chain_coordinates as C


def _file(name, kind, first=None, last=None, checkpoint=None, diff_base=None):
    return name, kind, C.Coordinates(first=first, last=last, checkpoint=checkpoint, diff_base=diff_base)


def _spared(kept, going):
    return {item: why for item, why in C.still_needed(kept, going)}


FULL = _file("F1", "FULL", 100, 110, checkpoint=100)
DIFF = _file("D1", "DIFF", 150, 160, checkpoint=150, diff_base=100)


def test_the_logs_ending_at_the_newest_base_s_last_lsn_stay_while_it_stays():
    still = [_file("S0", "LOG", 140, 160), _file("S1", "LOG", 160, 160), _file("S2", "LOG", 160, 160)]

    spared = _spared([FULL, DIFF], still)

    assert sorted(spared) == ["S0", "S1", "S2"]


def test_a_still_log_kept_for_the_newest_base_says_why():
    spared = _spared([FULL, DIFF], [_file("S1", "LOG", 160, 160)])

    assert spared["S1"] == "it shows nothing was written where the newest base D1's chain ends - that base's reach"


def test_the_still_logs_after_the_logs_walked_from_the_newest_base_stay_with_those_logs():
    logs = [_file("L1", "LOG", 90, 150), _file("L2", "LOG", 150, 200),
            _file("S1", "LOG", 200, 200), _file("S2", "LOG", 200, 200)]

    assert sorted(_spared([FULL], logs)) == ["L1", "L2", "S1", "S2"]


def test_an_older_base_s_still_logs_go_once_a_newer_base_is_listed():
    newer = _file("F2", "FULL", 300, 310, checkpoint=300)
    after = _file("L3", "LOG", 305, 400)

    assert _spared([FULL, newer, after], [_file("S1", "LOG", 110, 110), _file("S2", "LOG", 110, 110)]) == {}


def test_the_newest_base_s_still_logs_go_with_it():
    assert _spared([], [FULL, _file("S1", "LOG", 110, 110), _file("S2", "LOG", 110, 110)]) == {}
