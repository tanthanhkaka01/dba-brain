"""A version's MINOR and PATCH never pass 99: one more carries into the part before it, as a counter does.

The operator, 2026-11-28, after ``bump-version --part patch`` had taken the internal version from 2.87.99 on to
2.87.121: *at most 99, then the minor goes up, then the major*. The image is tagged from this number and the
worker reports it, so a reader compares versions by eye - 2.87.121 reads as older than 2.87.99 to anyone
comparing the parts as text, and nothing about it says it is the 122nd patch of 2.87.
"""

import pytest

from dbabrain.control.version import PART_MAX, bump_string


def test_the_highest_part_is_99():
    assert PART_MAX == 99


@pytest.mark.parametrize(("old", "part", "new"), [
    ("2.87.98", "patch", "2.87.99"),
    ("2.01.00", "patch", "2.01.01"),
    ("2.87.05", "minor", "2.88.00"),
    ("2.87.05", "major", "3.00.00"),
])
def test_a_bump_below_the_limit_counts_up_as_before(old, part, new):
    assert bump_string(old, part) == new


def test_a_patch_past_99_carries_into_the_minor():
    assert bump_string("2.87.99", "patch") == "2.88.00"


def test_a_minor_past_99_carries_into_the_major():
    assert bump_string("2.99.05", "minor") == "3.00.00"


def test_both_parts_full_carry_all_the_way_to_the_major():
    assert bump_string("2.99.99", "patch") == "3.00.00"


def test_a_number_already_past_the_limit_carries_at_its_next_bump():
    # 2.87.121 was cut before the rule; its next patch is the next minor, not 2.87.122
    assert bump_string("2.87.121", "patch") == "2.88.00"


def test_a_version_not_in_three_parts_is_refused():
    with pytest.raises(SystemExit):
        bump_string("2.87", "patch")
