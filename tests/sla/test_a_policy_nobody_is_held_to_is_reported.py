"""An SLA policy with ``report_only`` is measured and shown, and nobody fails by it (2.7.0.47).

On 2026-12-23 every system of the SLA page was FAILED. Some objectives fail on every unit they measure - security
configuration on 20 of 20 servers, the age of CHECKDB on 19 of 19 - and those say something of the objective; beside them a
system that missed one for the first time looked like all the others. Which objective nobody is held to yet is the
operator's to say, per policy; none is as shipped.
"""

from __future__ import annotations

import datetime as dt
import json

import pytest
from conftest import metric_run, shipped_config

from dbabrain.metrics.models import MetricResult
from dbabrain.metrics.storage import MetricStore
from dbabrain.sla.compliance import validate_sla_policies
from dbabrain.sla.policies import load_sla_policies, parse_sla_policy

NOW = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
STAMP = "%Y-%m-%dT%H:%M:%SZ"


#: A policy as a node's file states one: this test's own, since which policies a node holds is its operator's.
PATCHED = {"policy_id": "ALL_OS_PATCH_STATE_7D", "display_name": "OS patch / reboot-pending SLO", "category": "maintenance",
           "description": "Hosts do not wait for a restart for days.", "active": True, "db_types": ["host"],
           "metric_codes": ["OS_REBOOT_PENDING"], "objective_percent": 99.0, "window_hours": 168, "at_risk_budget_percent": 25.0,
           "good_statuses": ["OK", "LOGGING"], "expected_collection_interval_seconds": 72000,
           "freshness_threshold_seconds": 216000, "policy_model": "current_state", "database_scope": "all"}


def _policy(tmp_path, **stated):
    """That policy over one host."""
    path = tmp_path / "sla_policies.json"
    path.write_text(json.dumps({"sla_policies": [{**PATCHED, "target_ids": ["S1/host/S1"], "minimum_sample_count": 1, **stated}]}),
                    encoding="utf-8")
    return load_sla_policies(path)


def _summary(tmp_path, policies, *statuses: str):
    store = MetricStore(tmp_path / "store.sqlite")
    store.initialize()
    store.insert_results(run_id=metric_run(store, 1), results=[MetricResult(
        target_id="S1/host/S1", server_id="S1", ip="192.0.2.1", db_type="host", db_name="", metric_code="OS_REBOOT_PENDING",
        metric_item="reboot_pending", metric_value="true", metric_unit="", status=status, importance=3, message="",
        collected_at=(NOW - dt.timedelta(hours=n + 1)).strftime(STAMP)) for n, status in enumerate(statuses)])
    return validate_sla_policies(sqlite_path=tmp_path / "store.sqlite", window_end=NOW.strftime(STAMP), data_dir=tmp_path, policies=policies)


def test_a_policy_held_to_its_objective_fails_as_before(tmp_path):
    summary = _summary(tmp_path, _policy(tmp_path), "CRITICAL", "CRITICAL")
    assert (summary.status, summary.failed_count) == ("FAILED", 1)


def test_the_same_policy_nobody_is_held_to_is_reported_with_what_it_would_have_been(tmp_path):
    summary = _summary(tmp_path, _policy(tmp_path, report_only=True), "CRITICAL", "CRITICAL")
    [result] = summary.results
    assert (result.status, result.required, result.actual_percent) == ("REPORTED", False, 0.0)
    assert result.reason.startswith("Reported, not held to its objective (report_only): it would be FAILED.")
    assert summary.failed_count == 0 and summary.status != "FAILED"


def test_nothing_measured_is_still_said_as_nothing_measured(tmp_path):
    [result] = _summary(tmp_path, _policy(tmp_path, report_only=True)).results
    assert result.status == "NO_DATA"


def test_a_switch_that_is_not_true_or_false_is_refused_by_name(tmp_path):
    [policy] = _policy(tmp_path)
    assert policy.report_only is False
    with pytest.raises(ValueError, match="report_only must be true or false"):
        parse_sla_policy({"policy_id": "X", "db_types": ["host"], "metric_codes": ["A"], "objective_percent": 99, "database_scope": "all",
                          "policy_model": "current_state", "report_only": "yes"})


def test_no_shipped_policy_is_let_off():
    document = json.loads(shipped_config("sla_policies.json").read_text(encoding="utf-8"))
    assert not [policy["policy_id"] for policy in document["sla_policies"] if policy.get("report_only")]
