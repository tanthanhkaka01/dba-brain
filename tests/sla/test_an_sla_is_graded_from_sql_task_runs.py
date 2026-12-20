"""An SLA policy is graded from the runs of SQL tasks - ``sli_source: "sql_runs"`` (2.2).

The engine read ``metric_results`` only. A check that only a SQL task can make - a sign-in probe, a cluster's health
read from its own tables, a queue of stuck jobs - could not hold an objective without a metric built for one
server. A policy now names the tasks by ``sql_code`` and is graded like any other: SLO, error budget, tier, burn
rate, NO_DATA and STALE. The configuration decides the population (every active target of the tasks), a forced run
is not the schedule, and a run whose node vanished is a monitoring failure, not the service's.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from dbabrain.db import DbaBrainStore
from dbabrain.lib import sla_tiers
from dbabrain.sla import sql_run_sli
from dbabrain.sla.compliance import validate_sla_policies
from dbabrain.sla.policies import parse_sla_policy

END = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
CODE = "PROBE-SIGNIN"
SERVER = "ACME-192-0-2-31"
OTHER = "ACME-192-0-2-23"
TIERS = {"T1": {"display_name": "Tier 1", "availability_objective_percent": 99.0, "rpo_objective_minutes": 30,
                "rto_objective_seconds": 7200, "restore_drill_max_age_hours": 168, "burn_rate_alerts": "page",
                "note": ""}}


def _stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _data_dir(tmp_path: Path, *, targets=((1, SERVER, True),), command_active=True, repeat=300) -> Path:
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    (data / "db_instances.json").write_text(json.dumps({"db_instances": [
        {"server_id": server, "db_type": "sqlserver", "service_name": "app", "ip": "192.0.2.1", "enabled": True}
        for _no, server, _active in targets]}), encoding="utf-8")
    (data / "sql_commands.json").write_text(json.dumps({"sql_commands": [
        {"sql_id": 71, "sql_code": CODE, "display_name": "Sign-in probe", "db_type": "sqlserver",
         "script_type": "single", "script_path": "assets/tasks/sqlserver/probe.sql", "active": command_active}]}),
        encoding="utf-8")
    (data / "sql_targets.json").write_text(json.dumps({"sql_targets": [
        {"sql_id": 71, "target_no": no, "server_id": server, "db_type": "sqlserver", "service_name": "app",
         "instance_name": "MSSQLSERVER", "database_name": None, "credential_name": "c", "active": active,
         "time_window": {"from_day": 1, "to_day": 31, "from_hour": 0, "to_hour": 23, "repeat_interval": repeat,
                         "timeout": 120},
         "notify": {"logging_on_run": {"enabled": False, "telegram_chat": "sql", "chat_id": ""},
                    "alert_on_warning": {"enabled": False, "telegram_chat": "sql", "chat_id": ""}, "alert_on_error": {"enabled": False, "telegram_chat": "sql", "chat_id": ""}},
         "output": {"format": "none", "telegram_chat": "sql", "chat_id": ""}}
        for no, server, active in targets]}), encoding="utf-8")
    return data


def _store(tmp_path: Path) -> DbaBrainStore:
    store = DbaBrainStore(tmp_path / "dbabrain.sqlite")
    store.initialize()
    return store


def _run(store, at: datetime, status: str, *, target_no=1, server=SERVER, seconds=20, **metadata):
    run_id = store.insert_sql_run(
        run_key=f"71|{target_no}|{server}|sqlserver|app|MSSQLSERVER|", sql_id=71, sql_code=CODE,
        target_no=target_no, server_id=server, db_type="sqlserver", service_name="app",
        instance_name="MSSQLSERVER", database_name=None, credential_name="c", status="running", level="logging",
        message="started", started_at=_stamp(at), metadata={"trigger": "scheduled", **metadata})
    if status != "running":
        store.update_sql_run(sql_run_id=run_id, status=status, level="logging" if status == "done" else "error",
                             message=status, finished_at=_stamp(at + timedelta(seconds=seconds)),
                             error_text=None if status == "done" else "THROW 50000, 'probe failed'",
                             metadata=metadata or None)
    return run_id


def _every_five_minutes(store, hours=1, bad=()):
    """A probe every 5 minutes over the last ``hours``: the runs whose index is in ``bad`` fail."""
    for index in range(hours * 12):
        _run(store, END - timedelta(hours=hours) + timedelta(minutes=5 * index, seconds=5),
             "error" if index in bad else "done")


def _policy(**fields):
    raw = {"policy_id": "SIGNIN", "display_name": "Sign-in works", "sli_source": "sql_runs", "sql_codes": [CODE],
           "policy_model": "time_slo", "aggregation": "success_ratio", "objective_percent": 90.0,
           "window_hours": 1}
    raw.update(fields)
    if raw.get("aggregation") == "minutes":
        raw.setdefault("objective_from_tier", False)
    return parse_sla_policy(raw)


def _grade(tmp_path, policy, data_dir=None, tiers=None):
    summary = validate_sla_policies(sqlite_path=tmp_path / "dbabrain.sqlite", policies=[policy],
                                    window_end=_stamp(END), data_dir=data_dir or _data_dir(tmp_path), tiers=tiers)
    return list(summary.results)


# --------------------------------------------------------------------------- #
# The policy
# --------------------------------------------------------------------------- #
def test_a_sql_runs_policy_names_its_tasks_and_counts_runs_or_minutes():
    policy = _policy(server_ids=[SERVER])
    assert (policy.sli_source, policy.sql_codes, policy.server_ids) == ("sql_runs", (CODE,), (SERVER,))
    assert parse_sla_policy({"policy_id": "M", "db_types": ["sqlserver"], "metric_codes": ["X"]}).sli_source \
        == "metric_results", "every policy before 2.2 reads the metric samples, unchanged"


@pytest.mark.parametrize("fields, words", [
    ({"sql_codes": []}, "requires sql_codes"),
    ({"metric_codes": ["INSTANCE_STATUS"]}, "states metric_codes"),
    ({"db_types": ["sqlserver"]}, "states db_types"),
    ({"policy_model": "current_state"}, "must be a time_slo"),
    ({"aggregation": "average"}, "counts with average"),
    ({"aggregation": "minutes", "unreachable_is_down": True}, "unreachable_is_down"),
    ({"calendar_month_report": True}, "calendar_month_report"),
    ({"sli_source": "logs"}, "invalid sli_source"),
])
def test_a_sql_runs_policy_that_says_a_second_scope_or_a_question_runs_cannot_answer_is_refused(fields, words):
    with pytest.raises(ValueError, match=words):
        _policy(**fields)


def test_a_metric_policy_that_names_sql_codes_is_refused():
    with pytest.raises(ValueError, match="only a policy with sli_source"):
        parse_sla_policy({"policy_id": "M", "db_types": ["sqlserver"], "metric_codes": ["X"], "sql_codes": [CODE]})


# --------------------------------------------------------------------------- #
# What a run says
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("status, metadata, verdict", [
    ("done", {}, sql_run_sli.GOOD),
    ("error", {}, sql_run_sli.BAD),
    ("error", {"stale_running": True, "timed_out": True}, sql_run_sli.BAD),
    ("error", {"stale_running": True}, sql_run_sli.COLLECTION),
    ("error", {"stale_running": True, "closed_by": "operator"}, sql_run_sli.COLLECTION),
    ("running", {}, sql_run_sli.RUNNING),
    ("done", {"trigger": "forced"}, sql_run_sli.FORCED),
    ("done", {"trigger": "scheduled"}, sql_run_sli.GOOD),
])
def test_each_run_is_good_bad_or_not_the_services(status, metadata, verdict):
    assert sql_run_sli.verdict_of({"status": status, "metadata_json": json.dumps(metadata)}) == verdict


# --------------------------------------------------------------------------- #
# success_ratio: each counted run is one sample
# --------------------------------------------------------------------------- #
def test_good_runs_over_counted_runs_and_a_throw_is_a_bad_run(tmp_path):
    store = _store(tmp_path)
    _every_five_minutes(store, bad={3})
    (result,) = _grade(tmp_path, _policy())
    assert result.target_id == f"{SERVER}/sql_task/{CODE}/1"
    assert (result.good_count, result.total_count, result.count_unit) == (11, 12, "runs")
    assert result.status in ("PASSED", "AT_RISK") and round(result.actual_percent, 2) == 91.67
    assert result.failures_by_status == {"ERROR": 1}


def test_a_forced_run_a_running_one_and_one_whose_node_vanished_are_not_counted(tmp_path):
    store = _store(tmp_path)
    _every_five_minutes(store)
    _run(store, END - timedelta(minutes=7), "error", trigger="forced")
    _run(store, END - timedelta(minutes=8), "error", stale_running=True)
    _run(store, END - timedelta(minutes=1), "running")
    (result,) = _grade(tmp_path, _policy())
    assert (result.good_count, result.total_count) == (12, 12)
    assert result.data_quality_status == "COLLECTION_FAILED", "the vanished node is said, as a monitoring failure"


def test_a_run_the_sweep_closed_for_passing_its_timeout_is_bad(tmp_path):
    store = _store(tmp_path)
    _every_five_minutes(store)
    _run(store, END - timedelta(minutes=9), "error", stale_running=True, timed_out=True)
    (result,) = _grade(tmp_path, _policy())
    assert (result.bad_count, result.failures_by_status) == (1, {"TIMED_OUT": 1})


def test_a_retry_after_a_failure_is_a_run_like_any_other(tmp_path):
    store = _store(tmp_path)
    _run(store, END - timedelta(minutes=40), "error")
    _run(store, END - timedelta(minutes=35), "done")
    _run(store, END - timedelta(minutes=5), "done")
    (result,) = _grade(tmp_path, _policy(objective_percent=50.0, freshness_threshold_seconds=3600))
    assert (result.good_count, result.total_count) == (2, 3)


# --------------------------------------------------------------------------- #
# minutes: a verdict holds until the next run, at most repeat_interval + timeout
# --------------------------------------------------------------------------- #
def test_minutes_count_how_long_each_verdict_held(tmp_path):
    store = _store(tmp_path)
    # One run an hour and a quarter before the window starts, then every 5 minutes: run 3 fails.
    _run(store, END - timedelta(hours=1, minutes=1), "done", seconds=0)
    _every_five_minutes(store, bad={3})
    (result,) = _grade(tmp_path, _policy(aggregation="minutes", objective_percent=90.0))
    assert result.count_unit == "minutes"
    assert result.total_count == 60, "the run just before the window covers its first minutes"
    assert result.bad_count == 5, "the failed run's verdict held until the next run, 5 minutes later"


def test_a_minute_nobody_covered_is_unobserved_not_bad(tmp_path):
    store = _store(tmp_path)
    _run(store, END - timedelta(minutes=50), "done", seconds=0)  # holds 300 + 120 s = 7 minutes
    _run(store, END - timedelta(minutes=5), "done", seconds=0)
    (result,) = _grade(tmp_path, _policy(aggregation="minutes", objective_percent=99.0))
    assert (result.good_count, result.bad_count, result.total_count) == (12, 0, 12)
    assert result.status == "PASSED" and result.coverage_percent == 20.0


def test_a_minutes_policy_grades_each_unit_by_its_servers_tier(tmp_path):
    store = _store(tmp_path)
    _every_five_minutes(store, bad={3})
    tiers = sla_tiers.parse_tiers({"tiers": TIERS, "tier_assignments": [{"server_id": SERVER, "tier": "T1"}]})
    (result,) = _grade(tmp_path, _policy(aggregation="minutes", objective_from_tier=True, objective_percent=50.0),
                       tiers=tiers)
    assert result.tier == "T1" and result.objective_percent == 99.0 and result.status == "FAILED"


def test_a_unit_in_no_tier_is_measured_and_not_judged(tmp_path):
    store = _store(tmp_path)
    _every_five_minutes(store)
    (result,) = _grade(tmp_path, _policy(aggregation="minutes", objective_from_tier=True),
                       tiers=sla_tiers.parse_tiers({"tiers": TIERS, "tier_assignments": []}))
    assert result.status == "NOT_CONFIGURED" and not result.required


def test_a_failing_probe_burns_its_budget_and_pages(tmp_path):
    store = _store(tmp_path)
    _every_five_minutes(store, bad=set(range(6, 12)))
    burn = [{"severity": "page", "factor": 2.0, "long_window_minutes": 60, "short_window_minutes": 10}]
    (result,) = _grade(tmp_path, _policy(aggregation="minutes", objective_percent=90.0, burn_rate_alerts=burn))
    assert result.burn_alert == "page" and result.burn_rates["10m"] and result.burn_rates["1h"] >= 2.0


# --------------------------------------------------------------------------- #
# The population, NO_DATA and STALE
# --------------------------------------------------------------------------- #
def test_every_active_target_of_the_task_is_a_unit_and_one_with_no_run_is_no_data(tmp_path):
    store = _store(tmp_path)
    _every_five_minutes(store)
    data = _data_dir(tmp_path, targets=((1, SERVER, True), (2, OTHER, True), (3, "ACME-OFF", False)))
    results = {r.target_id: r for r in _grade(tmp_path, _policy(), data_dir=data)}
    assert set(results) == {f"{SERVER}/sql_task/{CODE}/1", f"{OTHER}/sql_task/{CODE}/2"}
    assert results[f"{OTHER}/sql_task/{CODE}/2"].status == "NO_DATA"


def test_server_ids_narrow_the_task_to_those_servers(tmp_path):
    _store(tmp_path)
    data = _data_dir(tmp_path, targets=((1, SERVER, True), (2, OTHER, True)))
    (result,) = _grade(tmp_path, _policy(server_ids=[OTHER]), data_dir=data)
    assert result.target_id == f"{OTHER}/sql_task/{CODE}/2"


def test_a_newest_run_older_than_its_hold_is_stale(tmp_path):
    store = _store(tmp_path)
    _run(store, END - timedelta(minutes=50), "done")
    (result,) = _grade(tmp_path, _policy())
    assert result.status == "STALE", "repeat_interval 300 + timeout 120 s, and the newest run is 50 minutes old"


def test_a_task_that_is_gone_or_off_leaves_one_visible_row_saying_so(tmp_path):
    _store(tmp_path)
    (gone,) = _grade(tmp_path, _policy(sql_codes=["NO-SUCH-TASK"]))
    assert gone.status == "NO_DATA" and "NO-SUCH-TASK" in gone.reason
    (off,) = _grade(tmp_path, _policy(), data_dir=_data_dir(tmp_path, command_active=False))
    assert off.status == "NO_DATA" and "No active target" in off.reason


def test_aggregate_gives_one_number_for_every_target(tmp_path):
    store = _store(tmp_path)
    _every_five_minutes(store, bad={0})
    for index in range(12):
        _run(store, END - timedelta(hours=1) + timedelta(minutes=5 * index, seconds=9), "done", target_no=2,
             server=OTHER)
    data = _data_dir(tmp_path, targets=((1, SERVER, True), (2, OTHER, True)))
    (result,) = _grade(tmp_path, _policy(aggregate=True), data_dir=data)
    assert (result.target_id, result.good_count, result.total_count) == ("*", 23, 24)


# --------------------------------------------------------------------------- #
# The runner says which runs were forced
# --------------------------------------------------------------------------- #
def test_the_runner_marks_a_forced_run_and_a_scheduled_one():
    import inspect

    from dbabrain.sql_tasks import runner

    assert inspect.signature(runner.run_one_sql_task).parameters["trigger"].default == "scheduled"
    source = inspect.getsource(runner.run_sql_id_tasks)
    assert 'trigger="forced"' in source, "run-sql-id is always --force: its runs are forced"
    assert '"trigger": trigger' in inspect.getsource(runner.run_one_sql_task)
