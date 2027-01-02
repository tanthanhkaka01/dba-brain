"""When a disk is full, by the free space of its last two weeks - and no date where there is none to give.

One disk had two forecasts on one page: 7,776 days by the metric that alerts, which counted the databases alone, and 31 by
the page, which began again whenever some gigabytes came free. Neither was right: it had lost 3 GB a day for two weeks.
And a host without a database had no metric at all: nobody was told that one would be full in six weeks.
"""

from datetime import date, timedelta

import pytest

from dbabrain.lib import capacity_forecast as cf

START = date(2026, 12, 16)


def _days(values, *, skip=()):
    return [((START + timedelta(days=at)).isoformat(), float(value)) for at, value in enumerate(values) if at not in skip]


def _of(values, total=1000.0, **more):
    return cf.forecast(_days(values), total=total, **more)


def test_a_disk_that_falls_steadily_has_a_date():
    result = _of([120 - 3 * day for day in range(15)])
    assert (result["per_day"], result["days_to_full"]) == (-3.0, 26.0)
    assert cf.said(result) == "loses 3.00 GB a day over 15 days since 2026-12-16"


@pytest.mark.parametrize("values", [[300] * 15, [300 + day for day in range(15)]])
def test_a_disk_that_does_not_fill_has_none(values):
    result = _of(values)
    assert result["days_to_full"] is None and result["per_day"] is not None and cf.said(result).startswith("does not fill")


def test_some_gigabytes_that_come_free_do_not_start_the_count_again():
    """270 GB to 207 in two weeks, 4 GB of it back on one day: by the old rule its history began that day."""
    values = [270, 266.5, 263, 259.5, 256, 260, 256.5, 253, 249.5, 246, 242.5, 239, 235.5, 232, 228.5]
    result = _of(values, total=3725)
    assert result["cleaned_on"] == "" and -3.6 < result["per_day"] < -2.8 and result["days_read"] == 15


def test_a_cleanup_is_said_and_both_its_sides_count():
    """Fourteen days of -5 GB with 200 GB freed in the middle: over the whole of it the disk seems to gain."""
    values = [100 - 5 * day for day in range(8)] + [265 - 5 * day for day in range(7)]
    result = _of(values)
    assert (result["per_day"], result["cleaned_on"], result["days_to_full"]) == (-5.0, "2026-12-24", 47.0)
    assert "the room that was freed on 2026-12-24 is not counted" in cf.said(result)


def test_a_cleanup_of_yesterday_leaves_the_pace_of_the_days_before_it():
    result = _of([100 - 5 * day for day in range(14)] + [300])
    assert (result["per_day"], result["days_to_full"]) == (-5.0, 60.0)


def test_a_disk_that_a_job_clears_every_week_is_judged_by_what_is_left():
    """It falls 20 GB a day and gets 120 back each Sunday: at the pace of a weekday it would be full on Thursday, every week."""
    week = [300, 280, 260, 240, 220, 200]
    result = _of([*week, *week, *week][:15], total=500)
    assert result["cleaned_on"] == "" and (result["days_to_full"] is None or result["days_to_full"] > 60)


def test_too_few_days_are_no_forecast_and_never_a_disk_that_does_not_fill():
    result = _of([500, 400, 300])
    assert result["per_day"] is None and result["days_to_full"] is None
    assert cf.said(result) == "no forecast yet: free space of 3 day(s) is stored and it takes 7"


def test_a_day_without_a_read_changes_no_pace():
    values = [120 - 3 * day for day in range(15)]
    assert cf.forecast(_days(values, skip=(4, 5, 9)), total=1000)["per_day"] == -3.0


def test_what_must_stay_free_is_not_room():
    assert _of([120 - 3 * day for day in range(15)], reserve=48)["days_to_full"] == 10.0
    assert _of([60 - 3 * day for day in range(15)], reserve=48)["days_to_full"] == 0.0


# --------------------------------------------------------------------------- how near is a finding
def test_the_horizons_are_the_configurations():
    policy = {"defaults": {"critical_days_to_full": 10, "warning_days_to_full": 20}}
    assert cf.horizons(policy) == (10, 20)
    assert [cf.severity_for(days, policy) for days in (9.9, 10, 19.9, 20, None)] == ["CRITICAL", "WARNING", "WARNING", "OK", "OK"]


def test_a_volume_has_limits_of_its_own_under_either_spelling():
    """SQL Server says ``L:\\`` and the host ``L:``: the exception was written in the first and is read by the second."""
    policy = {"defaults": {"critical_days_to_full": 7, "warning_days_to_full": 30},
              "overrides": [{"server_id": "ACME-1", "item": "L:\\", "critical_days_to_full": 45, "warning_days_to_full": 120, "reserve_gb": 50}]}
    for item in ("L:\\", "L:", "l:"):
        assert cf.horizons(policy, server_id="ACME-1", item=item) == (45, 120) and cf.reserve_gb(policy, server_id="ACME-1", item=item) == 50
    assert cf.horizons(policy, server_id="ACME-1", item="C:") == cf.horizons(policy, server_id="ACME-2", item="L:") == (7, 30)
    assert cf.horizons({"overrides": [{"item": "/", "critical_days_to_full": 3}]}, item="/")[0] == 3


def test_the_limits_a_node_was_given_before_are_brought_to_the_shipped_ones_and_its_own_stay():
    shipped = {"capacity_policy": {"defaults": {"critical_days_to_full": 7, "warning_days_to_full": 30, "reserve_gb": 0}}}
    given = {"capacity_policy": {"defaults": {"critical_days_to_full": 30, "warning_days_to_full": 90, "reserve_gb": 5}}}
    assert len(cf.state_horizons(given, shipped)) == 2 and given["capacity_policy"]["defaults"] == {
        "critical_days_to_full": 7, "warning_days_to_full": 30, "reserve_gb": 5}
    assert cf.state_horizons(given, shipped) == []
    own = {"capacity_policy": {"defaults": {"critical_days_to_full": 30, "warning_days_to_full": 60}}}
    assert cf.state_horizons(own, shipped) == [] and own["capacity_policy"]["defaults"]["warning_days_to_full"] == 60
