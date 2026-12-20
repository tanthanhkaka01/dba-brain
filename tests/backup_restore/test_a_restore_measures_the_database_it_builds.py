"""A file already staged is not counted twice, and a restore is measured by the database it builds
when its entry asks.

On 2026-10-01 the 100.250 drill passed its space check - *56.8 GiB to copy, x2 = 113.7 GiB needed,
452.3 GiB free - fits* - and the restore then built one database at **366.6 GB** of data and log
files: a compressed FULL of 30.1 GiB expands about twelvefold. The target was left at 96%, 21 GiB
free. And the next run of the same entry would have been refused, because the check counted the
chain again with every file of it already on the target (0.26.0 §1.76).

Two things came of it:

* **before the copy, only the files still to stage are counted** - what the target already holds at
  its size is left alone by the copy, so it takes no room. Always.
* **before each database's first RESTORE, the database can be measured** - the files the backup says
  it holds, less the files the restore writes over, asked of the target's own SQL Server. **Only
  when the entry says** ``space_check.measure_restore: true``. The operator's ruling (2026-10-02):
  the engineer who sets up a restore knows the disk has to hold the database; by default the rule is
  the copy at x2 and nothing else, on every engine. An entry that asks is held to it - a shortfall
  is refused, and so is a measurement that cannot be made, unless it also says ``on_unknown:
  proceed``.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest


from dbabrain.lib import restore_space

# Its restore targets are lab machines the tests do not list in an inventory; a target whose
# environment nothing states is refused since 0.39.0 (D-39.6) - see tests/conftest.py.
pytestmark = pytest.mark.usefixtures("restore_targets_are_lab")

GIB = 1024 ** 3


# --------------------------------------------------------------------------- #
# Before the copy: what is staged is not counted
# --------------------------------------------------------------------------- #
def test_a_file_already_staged_at_its_size_is_not_counted():
    to_write, staged = restore_space.remaining_bytes(
        {"DB/FULL/a.bak": 30 * GIB, "DB/LOG/b.trn": 1 * GIB}, {"DB/FULL/a.bak": 30 * GIB})

    assert (to_write, staged) == (1 * GIB, 30 * GIB)


def test_a_staged_file_of_another_size_is_written_again_whole():
    """The copy replaces it, so it is counted - a half-copied FULL is not room already paid for."""
    to_write, staged = restore_space.remaining_bytes({"DB/FULL/a.bak": 30 * GIB}, {"DB/FULL/a.bak": 12 * GIB})

    assert (to_write, staged) == (30 * GIB, 0)


def test_a_forced_copy_needs_room_for_the_largest_file_it_rewrites():
    """A forced copy writes each staged file again beside itself and moves it over the old one, one
    at a time: what it needs is the largest of them, not their sum and not nothing."""
    incoming = {"DB/FULL/a.bak": 30 * GIB, "DB/DIFF/b.bak": 4 * GIB, "DB/LOG/c.trn": 1 * GIB}
    staged = {"DB/FULL/a.bak": 30 * GIB, "DB/DIFF/b.bak": 4 * GIB}

    to_write, _staged = restore_space.remaining_bytes(incoming, staged, recopy=True)

    assert to_write == 1 * GIB + 30 * GIB


def _backup(root: Path, kind: str, hours_ago: float, suffix: str, size: int) -> Path:
    when = time.time() - hours_ago * 3600
    stamp = time.strftime("%Y%m%d_%H%M%S", time.gmtime(when))
    path = root / "PAYROLL_MAIN" / kind / f"PAYROLL_MAIN_{kind}_{stamp}Z.{suffix}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    os.utime(path, (when, when))
    return path


# --------------------------------------------------------------------------- #
# Before the first RESTORE: the database the backup holds
# --------------------------------------------------------------------------- #
def test_the_incident_would_now_be_refused_by_the_database_it_builds():
    """366.6 GiB of files, about 394 GiB free once the chain and the first database were there."""
    verdict = restore_space.judge_restore(int(366.6 * GIB), 0, 394 * GIB, 2.0)

    assert not verdict.ok
    assert "366.6 GiB of database files to create" in verdict.text
    assert "SHORT BY" in verdict.text


def test_the_same_restore_fits_where_the_entry_asks_for_no_margin():
    assert restore_space.judge_restore(int(366.6 * GIB), 0, 394 * GIB, 1.0).ok


def test_a_drill_run_again_over_its_own_last_restore_adds_only_what_the_database_grew_by():
    """Counted whole, every run after the first is refused on a disk the first one filled."""
    verdict = restore_space.judge_restore(367 * GIB, 366 * GIB, 21 * GIB, 2.0)

    assert verdict.ok
    assert verdict.added_bytes == 1 * GIB
    assert "1.0 GiB added" in verdict.text


def test_a_database_that_shrank_needs_nothing():
    assert restore_space.judge_restore(10 * GIB, 40 * GIB, 0, 2.0).ok


def test_measuring_is_asked_for_in_the_entry_s_space_check(tmp_path):
    rule = restore_space.parse_space_check({"space_check": {"measure_restore": True}})

    assert rule.measure_restore is True and rule.factor == 2.0
    with pytest.raises(restore_space.RestoreSpaceError, match="measure_restore must be true or false"):
        restore_space.parse_space_check({"space_check": {"measure_restore": "yes"}})

