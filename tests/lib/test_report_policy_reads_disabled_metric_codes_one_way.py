"""``lib.report_policy`` reads ``report_policy.disabled_metric_codes`` once, for the reports and the reference alike.

Until 2026-12-21 the reports and the SLA each read the list with a copy of their own, and neither knew ``*``. Now one
pure function answers ``(every_metric, codes)``, and the reference's checker is the same module, so a list the
reference refuses is the list the reports refuse to guess at.
"""

from __future__ import annotations

import pytest

from dbabrain.lib.report_policy import ReportPolicyError, problems, report_policy_codes


def test_the_star_alone_names_every_metric():
    assert report_policy_codes({"disabled_metric_codes": ["*"]}) == (True, frozenset())


def test_a_list_of_codes_names_those_codes_in_upper_case():
    assert report_policy_codes({"disabled_metric_codes": ["os_cpu_usage", " BACKUP_AGE ", ""]}) == (
        False, frozenset({"OS_CPU_USAGE", "BACKUP_AGE"}))


@pytest.mark.parametrize("policy", [None, {}, {"disabled_metric_codes": None}, {"disabled_metric_codes": []}])
def test_a_policy_that_states_no_list_keeps_nothing_out(policy):
    assert report_policy_codes(policy) == (False, frozenset())


@pytest.mark.parametrize("codes", [["*", "OS_CPU_USAGE"], ["OS_CPU_USAGE", "*"], ["*", "*"]])
def test_the_star_beside_anything_is_refused_by_name(codes):
    with pytest.raises(ReportPolicyError, match="only element"):
        report_policy_codes({"disabled_metric_codes": codes})
    assert len(problems({"disabled_metric_codes": codes})) == 1


@pytest.mark.parametrize("codes", ["*", "OS_CPU_USAGE", [1]])
def test_a_list_that_is_not_a_list_of_text_is_refused(codes):
    with pytest.raises(ReportPolicyError, match="disabled_metric_codes"):
        report_policy_codes({"disabled_metric_codes": codes})


def test_the_other_keys_of_report_policy_are_not_judged_here():
    assert problems({"severity_overrides": {"X": 1}, "disabled_metric_codes": ["OS_CPU_USAGE"]}) == []
