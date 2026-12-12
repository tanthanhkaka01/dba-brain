"""The SLA page says what each number counts (1.525, S4 of the plan of 2026-12-10).

One server's section read "3/8" on its CHECKDB row and "591/598" on its sessions row in the same column: databases
in one, samples in the other. A finding inventory printed "0 %" in the CLI and in the transition message, where it
counts objects. A PASSED over failed collections read as a clean pass, its data quality two columns away. And a
current_state check read once a day said "OK now" fourteen hours after the reading. Each now says what it is.
"""

from __future__ import annotations

from dbabrain.sla import cli, compliance, publish
from dbabrain.sla.models import SlaPolicy, SlaPolicyResult


def _result(**fields):
    base = dict(policy_id="P", name="p", target_id="SRV/sqlserver/X", status="PASSED", objective_percent=99.0,
                actual_percent=100.0, error_budget_percent=1.0, budget_consumed_percent=0.0,
                budget_remaining_percent=100.0, total_count=5, good_count=5, bad_count=0, no_data=False,
                window_hours=24, window_start="2026-12-09T09:24:00Z", window_end="2026-12-10T09:24:00Z")
    base.update(fields)
    return SlaPolicyResult(**base)


def _policy(model, **fields):
    return SlaPolicy(policy_id="P", name="p", metric_codes=("M",), policy_model=model, **fields)


def test_each_model_names_what_its_good_and_total_count():
    assert compliance.count_unit(_policy("time_slo")) == "samples"
    assert compliance.count_unit(_policy("time_slo", aggregation="minutes")) == "minutes"
    assert compliance.count_unit(_policy("current_state", database_scope="user")) == "databases"
    assert compliance.count_unit(_policy("finding_inventory", database_scope="all")) == "items"
    assert compliance.count_unit(_policy("backup_rpo")) == "databases"


def test_the_good_total_cell_carries_its_unit():
    result = _result(good_count=0, total_count=5, count_unit="databases")

    assert publish._good_total(result) == "0/5 databases"


def test_a_pass_over_incomplete_data_says_so_beside_the_verdict():
    result = _result(data_quality_status="COLLECTION_FAILED", coverage_percent=92.8)

    cell = publish._status_cell(result)

    assert "PASSED" in cell
    assert "data COLLECTION_FAILED, coverage 92.8%" in cell


def test_a_clean_pass_shows_the_verdict_alone():
    assert "data " not in publish._status_cell(_result(data_quality_status="OK"))


def test_a_daily_reading_says_when_it_was_read():
    result = _result(policy_model="current_state", current_status="OK", actual_value=100.0,
                     data_freshness_seconds=14 * 3600)

    assert "read 14 h ago" in publish._now_cell(result)


def test_a_time_slo_says_nothing_of_when_it_was_read():
    result = _result(policy_model="time_slo", current_status="OK", data_freshness_seconds=14 * 3600)

    assert "read" not in publish._now_cell(result)


def test_a_finding_inventory_is_never_a_percentage_in_the_cli():
    text = cli._actual_text({"policy_model": "finding_inventory", "affected_objects": 0, "actual_percent": 0.0,
                             "objective_percent": 99.0, "comparison_operator": "<=", "objective_value": 0.0})

    assert "%" not in text
    assert text.startswith("objects=0")


def test_a_current_state_check_is_never_a_percentage_in_the_transition_message():
    result = _result(policy_model="current_state", status="FAILED", actual_value=0.0, actual_percent=0.0,
                     affected_objects=5)

    lines = publish._transition_block("Failed", ["P @ SRV"], {"P @ SRV": result})

    assert lines[-1] == "• P @ SRV: FAILED not ok"


def test_a_validation_s_results_carry_what_they_count(tmp_path):
    from dbabrain.sla.compliance import validate_sla_policies

    policy = SlaPolicy(policy_id="NO_DATA", name="n", target_ids=("server/sqlserver/db",),
                       metric_codes=("BACKUP_AGE",), objective_percent=99.0, window_hours=24)

    summary = validate_sla_policies(sqlite_path=tmp_path / "dbabrain.sqlite", policies=[policy],
                                    window_end="2026-05-28T04:00:00Z")

    assert {result.count_unit for result in summary.results} == {"samples"}
