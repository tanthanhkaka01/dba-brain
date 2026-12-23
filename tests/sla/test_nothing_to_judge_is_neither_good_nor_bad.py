"""A sample that says there is nothing of its kind is no pass (2.7.0.54, SL-5).

``BACKUP_JOB_STATUS`` answers ``NOT_FOUND`` where no Agent job takes a backup. The backup job SLO read that as a good
sample and passed, 688 of 688, on four servers dbabrain itself backs up - a pass with nothing measured.
"""

from __future__ import annotations

import datetime as dt
import json

from conftest import metric_run

from dbabrain.metrics.models import MetricResult
from dbabrain.metrics.storage import MetricStore
from dbabrain.sla.compliance import validate_sla_policies
from dbabrain.sla.policies import load_sla_policies

NOW = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
STAMP = "%Y-%m-%dT%H:%M:%SZ"
JOB = ("Nightly full", "SUCCEEDED", "OK")
NONE = ("backup_job", "NOT_FOUND", "LOGGING")


def _result(tmp_path, *samples, **stated):
    path = tmp_path / "sla_policies.json"
    path.write_text(json.dumps({"sla_policies": [{
        "policy_id": "BACKUP_JOBS", "display_name": "Backup jobs", "active": True, "db_types": ["sqlserver"], "target_ids": ["S1/sqlserver/APP"],
        "metric_codes": ["BACKUP_JOB_STATUS"], "objective_percent": 99.0, "window_hours": 24, "minimum_sample_count": 1, **stated}]}), encoding="utf-8")
    store = MetricStore(tmp_path / "store.sqlite")
    store.initialize()
    store.insert_results(run_id=metric_run(store, 1), results=[MetricResult(
        target_id="S1/sqlserver/APP", server_id="S1", ip="192.0.2.1", db_type="sqlserver", db_name="APP", metric_code="BACKUP_JOB_STATUS",
        metric_item=item, metric_value=value, metric_unit="", status=status, importance=3, message="",
        collected_at=(NOW - dt.timedelta(minutes=15 * (n + 1))).strftime(STAMP)) for n, (item, value, status) in enumerate(samples)])
    [result] = validate_sla_policies(sqlite_path=tmp_path / "store.sqlite", window_end=NOW.strftime(STAMP), data_dir=tmp_path,
                                     policies=load_sla_policies(path)).results
    return result


def test_a_server_with_no_backup_job_is_not_judged_by_the_backup_jobs(tmp_path):
    result = _result(tmp_path, NONE, NONE, NONE, not_applicable_values=["NOT_FOUND"])
    assert (result.status, result.required, result.total_count) == ("NOT_CONFIGURED", False, 0)
    assert result.reason == "not applicable: every sample of S1 reads NOT_FOUND"


def test_the_jobs_of_a_server_that_has_some_are_counted_without_those_samples(tmp_path):
    result = _result(tmp_path, JOB, ("Nightly full", "FAILED", "CRITICAL"), NONE, not_applicable_values=["NOT_FOUND"])
    assert (result.status, result.good_count, result.total_count) == ("FAILED", 1, 2)


def test_a_policy_that_names_no_such_value_counts_as_it_did(tmp_path):
    assert _result(tmp_path, NONE, NONE).status == "PASSED"


def test_no_sample_at_all_is_still_missing_data(tmp_path):
    assert _result(tmp_path, not_applicable_values=["NOT_FOUND"]).status == "NO_DATA"

