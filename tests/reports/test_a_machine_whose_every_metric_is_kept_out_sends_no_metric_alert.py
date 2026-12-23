"""``report_policy.disabled_metric_codes: ["*"]`` keeps every metric of a machine out of the alerts - and it is still watched.

The operator, 2026-12-21 (ORD 552), after a cluster of 26 machines filled Telegram with ~1,300 warning and critical
messages a day: *there should be a way to turn off all alerts for every metric* on a machine; then, the same day:
*remove the alerts field entirely, since it is not used, and let disabled_metric_codes take ``*``*. One switch, and
``["*"]`` names every metric - a metric added to the catalogue later included, which a list of every code today misses.
Then: the SLA does not read the list at all - a machine whose Telegram alerts are off keeps its SLA.

What is pinned: the hourly messages and the restart notice leave the machine out, the daily logging summary too (it
reads the same filter, as the full list did); a code no list names is left out; the SLA still grades the machine,
with ``["*"]`` and with every code of a policy listed; ``*`` beside codes is refused by the reference, and the reports
reading such a list keep the machine in rather than guess.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from conftest import metric_run

from dbabrain.db import DbaBrainStore
from dbabrain.lib import data_sources, shared_objects
from dbabrain.metrics.models import MetricResult
from dbabrain.metrics.storage import MetricStore
from dbabrain.reports import metrics_reports as mr

QUIET = "ACME-192-0-2-10"
LOUD = "ACME-192-0-2-20"


def _at(minutes_ago: float) -> str:
    moment = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return moment.replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def _row(server_id: str, code: str = "OS_DISK_USAGE", *, status: str = "CRITICAL", item: str = "C:",
         unit: str | None = None, value: str | None = "97", message: str = "Disk C: is 97% full.",
         minutes_ago: float = 5) -> MetricResult:
    return MetricResult(target_id=f"{server_id}/host/{server_id}", server_id=server_id, ip="192.0.2.1",
                        db_type="host", db_name=server_id, metric_code=code, metric_item=item, metric_value=value,
                        metric_unit=unit, status=status, importance=5, message=message,
                        collected_at=_at(minutes_ago))


def _record(server_id: str, codes: list[str] | None) -> dict:
    record = {"server_id": server_id, "db_type": "host", "ip": "192.0.2.10", "site": "ACME", "environment": "prod",
              "server_name": server_id, "platform": "windows", "active": True, "metrics": {"enabled": True}}
    return record if codes is None else {**record, "report_policy": {"disabled_metric_codes": codes}}


@pytest.fixture
def quiet_codes():
    return ["*"]


@pytest.fixture
def store(tmp_path, monkeypatch, estate, quiet_codes):
    # The inventory is written and the reports' own loader reads it (2.7.0.37).
    estate.db_instances(_record(QUIET, quiet_codes), _record(LOUD, None))
    estate.also_redirect("dbabrain.reports.metrics_reports.DEFAULT_DATA_DIR")
    monkeypatch.setattr(mr, "_collect_only_metric_codes", lambda: set())
    monkeypatch.setattr(mr, "load_metric_targets", lambda **_: [])
    monkeypatch.setattr(data_sources, "restart_notice_hours", lambda data_dir=None: 24.0)
    return tmp_path / "runtime.sqlite"


def _insert(path, rows) -> None:
    metric_store = MetricStore(path)
    metric_store.insert_results(run_id=metric_run(metric_store, 1), results=rows)


def _texts(path) -> list[str]:
    return [str(report["report_text"]) for report in DbaBrainStore(path).fetch_reports_for_push(limit=20)]


def _level(path, level: str) -> dict:
    return mr.create_metric_report_for_level(sqlite_path=path, report_code=f"rp_metric_hourly_{level}", level=level,
                                             freshness_seconds=3600, unreported_only=True)


# ------------------------------------------------------------------------------------------------ the messages
def test_the_critical_message_names_only_the_machine_not_kept_out(store):
    _insert(store, [_row(QUIET), _row(LOUD)])

    assert _level(store, "critical")["created"] == 1
    [text] = _texts(store)
    assert LOUD in text and QUIET not in text


def test_a_machine_kept_out_alone_makes_no_message(store):
    _insert(store, [_row(QUIET, status="WARNING"), _row(QUIET, "OS_CPU_USAGE", status="CRITICAL", item="cpu")])

    assert _level(store, "warning")["created"] == 0
    assert _level(store, "critical")["created"] == 0
    assert _texts(store) == []


def test_a_restart_of_a_machine_kept_out_is_no_message(store):
    up = _at(18)
    _insert(store, [_row(QUIET, "HOST_RESTART", item=f"restart:{up}", unit="event", value="120",
                         message=f"kind=host; down={_at(20)}; up={up}; down_seconds=120; shutdown=clean; "
                                 "by=shutdown.exe (HOST-A); user=SYSTEM; reason=Other (Planned); type=restart",
                         minutes_ago=16)])

    assert _level(store, "critical")["created"] == 0


def test_the_daily_logging_summary_leaves_the_machine_out_as_the_full_list_did(store):
    rows = [{"target_id": f"{QUIET}/host/{QUIET}", "metric_code": "OS_DISK_USAGE", "metric_item": "C:",
             "status": "OK", "message": ""}]

    assert mr._filter_rows_for_reports(rows) == []


def test_a_metric_no_list_names_is_left_out_by_the_star(store):
    """The reason ``*`` exists: a list of every code today misses the metric the catalogue gains tomorrow."""
    rows = [{"target_id": f"{QUIET}/host/{QUIET}", "metric_code": "A_METRIC_ADDED_LATER", "metric_item": "x",
             "status": "CRITICAL", "message": ""}]

    assert mr._filter_rows_for_reports(rows) == []


@pytest.mark.parametrize("quiet_codes", [["OS_DISK_USAGE", "OS_CPU_USAGE"]])
def test_a_list_of_codes_keeps_a_metric_it_does_not_name(store):
    rows = [{"target_id": f"{QUIET}/host/{QUIET}", "metric_code": code, "metric_item": "x", "status": "CRITICAL",
             "message": ""} for code in ("OS_DISK_USAGE", "A_METRIC_ADDED_LATER")]

    assert [row["metric_code"] for row in mr._filter_rows_for_reports(rows, alert=False)] == ["A_METRIC_ADDED_LATER"]


@pytest.mark.parametrize("quiet_codes", [["*", "OS_DISK_USAGE"]])
def test_a_list_mixing_the_star_and_a_code_keeps_the_machine_in_and_says_so(store, capsys):
    """Which of the two was meant is not guessed. Keeping the rows is the side that cannot hide a failing machine.

    The record breaks its model, so the inventory's reader leaves it out and names it and why (stderr, the job's log);
    a row of a machine no record silences is told."""
    rows = [{"target_id": f"{QUIET}/host/{QUIET}", "metric_code": "OS_CPU_USAGE", "metric_item": "cpu",
             "status": "CRITICAL", "message": ""}]

    kept = mr._filter_rows_for_reports(rows)

    said = capsys.readouterr().err
    assert len(kept) == 1
    assert "only element" in said and QUIET in said


# ------------------------------------------------------------------------------------------------ the reference
def test_the_reference_refuses_the_star_beside_a_code_by_name():
    record = {"report_policy": {"disabled_metric_codes": ["*", "OS_DISK_USAGE"]}}

    found = [item for item in shared_objects.check_record("db_instance", record, where="db_instances[0]")
             if item["field"] == "report_policy"]

    assert len(found) == 1 and "only element" in found[0]["detail"] and "OS_DISK_USAGE" in found[0]["detail"]


@pytest.mark.parametrize("codes", [["*"], ["OS_DISK_USAGE"], []])
def test_the_reference_takes_the_star_alone_and_a_list_of_codes(codes):
    record = {"report_policy": {"disabled_metric_codes": codes}}

    assert [item for item in shared_objects.check_record("db_instance", record, where="db_instances[0]")
            if item["field"] == "report_policy"] == []


# ------------------------------------------------------------------------------------------------ still graded
def _register(tmp_path, codes) -> None:
    record = {"server_id": QUIET, "db_type": "host", "ip": "192.0.2.10", "site": "ACME", "environment": "prod",
              "server_name": QUIET, "platform": "windows", "active": True, "metrics": {"enabled": True},
              "report_policy": {"disabled_metric_codes": codes}}
    (tmp_path / "db_instances.json").write_text(json.dumps({"db_instances": [record]}), encoding="utf-8")


@pytest.mark.parametrize("codes", [["*"], ["OS_DISK_USAGE", "OS_CPU_USAGE"]], ids=["star", "every-code-listed"])
def test_the_sla_still_grades_a_machine_kept_out_of_the_alerts(tmp_path, codes):
    from dbabrain.sla.compliance import _expected_scope

    _register(tmp_path, codes)
    policy = SimpleNamespace(target_ids=(), db_types=(), metric_codes=("OS_DISK_USAGE", "OS_CPU_USAGE"))

    targets, servers = _expected_scope(policy, data_dir=tmp_path)

    assert servers == [QUIET] and targets == [f"{QUIET}/host/{QUIET}"]


def test_the_sla_still_leaves_out_a_machine_whose_metrics_are_not_collected(tmp_path):
    """The SLA's one switch is collection: a target not measured on purpose is out of scope, not NO_DATA."""
    from dbabrain.sla.compliance import _expected_scope

    record = {"server_id": QUIET, "db_type": "host", "ip": "192.0.2.10", "site": "ACME", "environment": "prod",
              "active": True, "metrics": {"enabled": True, "metric_overrides": {"OS_DISK_USAGE": {"enabled": False}}}}
    (tmp_path / "db_instances.json").write_text(json.dumps({"db_instances": [record]}), encoding="utf-8")
    policy = SimpleNamespace(target_ids=(), db_types=(), metric_codes=("OS_DISK_USAGE",))

    assert _expected_scope(policy, data_dir=tmp_path) == ([], [])
