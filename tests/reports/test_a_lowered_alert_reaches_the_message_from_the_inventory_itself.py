"""A ``severity_map`` in ``db_instances.json`` reaches the message that is sent - read as the reports read it (2.7.0.37).

From 2026-12-18 (2.4.0.3) to 2026-12-22 no map lowered any alert. The map had moved from the collector to the reports,
which read it off each target's ``metrics_config`` - a field the reports' own loader never gave, and
``getattr(target, "metrics_config", None) or {}`` read its absence as *this server has no map*. A production server the
operator had lowered to the logging chat went from no critical message a day to 434. The tests of the map passed the
whole time: each made its own target **with** the field and put it in the loader's place, so what they proved was
*given the map, the row is lowered* - never that the map arrives.

So nothing here stands in for the loader: every test writes the inventory, stores rows, builds the report and reads
its text. tests/tree/test_no_test_stands_in_for_the_inventory_loader.py keeps the other tests to the same.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from conftest import metric_run, shipped_config

from dbabrain.db import DbaBrainStore, lockdown_store, restart_notice
from dbabrain.lib import data_sources
from dbabrain.metrics.models import MetricResult
from dbabrain.metrics.storage import MetricStore
from dbabrain.reports import metrics_reports as mr

LOWERED = "ACME-192-0-2-10"
OTHER = "ACME-192-0-2-20"
CPU, DISK = "OS_CPU_USAGE", "OS_DISK_USAGE"
TO_LOGGING = {"CRITICAL": "LOGGING", "WARNING": "LOGGING"}

#: The three places a map is written, each lowering the same row: LOWERED's OS_DISK_USAGE of C:.
AT_THE_TARGET = {"enabled": True, "severity_map": TO_LOGGING}
AT_THE_METRIC = {"enabled": True, "metric_overrides": {DISK: {"severity_map": TO_LOGGING}}}
AT_THE_ITEM = {"enabled": True, "metric_overrides": {DISK: {"metric_item_overrides": {
    "C:": {"severity_map": TO_LOGGING}}}}}


def _at(minutes_ago: float) -> str:
    moment = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return moment.replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def _row(server_id: str, code: str = DISK, item: str = "C:", *, status: str = "CRITICAL", message: str = "",
         minutes_ago: float = 5, unit: str | None = "percent", value: str = "97") -> MetricResult:
    return MetricResult(target_id=f"{server_id}/sqlserver/SALESDB", server_id=server_id, ip="192.0.2.1",
                        db_type="sqlserver", db_name="SALESDB", metric_code=code, metric_item=item, metric_value=value,
                        metric_unit=unit, status=status, importance=5,
                        message=message or f"{code} {item} is {value}.", collected_at=_at(minutes_ago))


class Node:
    """An inventory file and a store: what a scheduled report of this node reads."""

    def __init__(self, estate, path) -> None:
        self.estate, self.path = estate, path

    def inventory(self, metrics: dict) -> None:
        """LOWERED with these ``metrics``, OTHER with no map."""
        self.estate.db_instances(self.estate.instance(server_id=LOWERED, ip="192.0.2.10", metrics=metrics),
                                 self.estate.instance(server_id=OTHER, ip="192.0.2.20", metrics={"enabled": True}))

    def store(self, *rows: MetricResult) -> None:
        metrics = MetricStore(self.path)
        metrics.insert_results(run_id=metric_run(metrics, 1), results=list(rows))

    def told(self, level: str) -> list[str]:
        """The texts one pass of the hourly (or daily) report of ``level`` queues."""
        made = mr.create_metric_report_for_level(sqlite_path=self.path, report_code=f"rp_metric_hourly_{level}",
                                                 level=level, freshness_seconds=3600, unreported_only=True)
        by_id = {row["report_id"]: str(row["report_text"])
                 for row in DbaBrainStore(self.path).fetch_reports_for_push(limit=50)}
        return [by_id[report_id] for report_id in made["report_ids"]]


@pytest.fixture
def node(estate, tmp_path, monkeypatch) -> Node:
    estate.also_redirect("dbabrain.reports.metrics_reports.DEFAULT_DATA_DIR")
    monkeypatch.setattr(mr, "_collect_only_metric_codes", lambda: set())
    monkeypatch.setattr(mr, "load_metric_targets", lambda **_: [])
    monkeypatch.setattr(data_sources, "restart_notice_hours", lambda data_dir=None: 24.0)
    restart_notice.forget()
    yield Node(estate, tmp_path / "runtime.sqlite")
    restart_notice.forget()


# ------------------------------------------------------------------------------------- the hourly messages
@pytest.mark.parametrize("metrics", [AT_THE_TARGET, AT_THE_METRIC, AT_THE_ITEM], ids=["target", "metric", "item"])
def test_the_critical_message_leaves_out_the_server_its_inventory_lowers(node, metrics):
    node.inventory(metrics)
    node.store(_row(LOWERED), _row(OTHER))

    [text] = node.told("critical")

    assert OTHER in text and LOWERED not in text


@pytest.mark.parametrize("level, status", [("critical", "CRITICAL"), ("warning", "WARNING")])
def test_a_lowered_server_alone_sends_no_message(node, level, status):
    """What the operator saw: 434 critical messages in a day from one server lowered to the logging chat."""
    node.inventory(AT_THE_TARGET)
    node.store(_row(LOWERED, status=status), _row(LOWERED, CPU, "cpu", status=status))

    assert node.told(level) == []


@pytest.mark.parametrize("status", ["ERROR", "NO_DATA"])
def test_a_failed_read_a_map_lowers_is_no_warning(node, status):
    """A mounted standby refuses every connect: its map lowers the failure words too, which the warning report tells."""
    node.inventory({"enabled": True, "severity_map": {"ERROR": "LOGGING", "NO_DATA": "LOGGING"}})
    node.store(_row(LOWERED, status=status))

    assert node.told("warning") == []


def test_a_row_lowered_to_warning_is_told_as_a_warning_and_not_as_critical(node):
    node.inventory({"enabled": True, "severity_map": {"CRITICAL": "WARNING"}})
    node.store(_row(LOWERED))

    assert node.told("critical") == []
    [text] = node.told("warning")
    assert LOWERED in text


def test_a_row_a_map_raises_is_told_as_critical(node):
    node.inventory({"enabled": True, "metric_overrides": {DISK: {"severity_map": {"WARNING": "CRITICAL"}}}})
    node.store(_row(LOWERED, status="WARNING"))

    [text] = node.told("critical")

    assert LOWERED in text


@pytest.mark.parametrize("metrics, code, item", [(AT_THE_METRIC, CPU, "cpu"), (AT_THE_ITEM, DISK, "D:")],
                         ids=["another-metric", "another-item"])
def test_what_the_map_does_not_name_is_still_told(node, metrics, code, item):
    """The other way to fail: a map read too widely hides a failing server."""
    node.inventory(metrics)
    node.store(_row(LOWERED), _row(LOWERED, code, item, message="the one no map names"))

    [text] = node.told("critical")

    assert LOWERED in text and "the one no map names" in text
    assert f"{DISK} C: is 97." not in text


def test_a_lifted_map_alerts_again_on_the_next_pass(node):
    """The map is read from today's inventory at each pass, never from the row (2.4.0.3)."""
    node.inventory(AT_THE_TARGET)
    node.store(_row(LOWERED, minutes_ago=9))
    assert node.told("critical") == []

    node.inventory({"enabled": True})
    node.store(_row(LOWERED, minutes_ago=3))

    [text] = node.told("critical")
    assert LOWERED in text


def test_a_lowered_row_is_in_the_daily_logging_summary(node):
    """Lowered, not lost: the row is counted there at the level it is told at."""
    node.inventory(AT_THE_TARGET)
    node.store(_row(LOWERED))

    [text] = node.told("logging")

    assert LOWERED in text and "WARNING: 0" in text and "CRITICAL: 0" in text


def test_a_report_of_the_latest_rows_leaves_a_lowered_row_out_of_critical(node):
    """``create-reports`` (every level in one pass) reads the same inventory."""
    node.inventory(AT_THE_TARGET)
    node.store(_row(LOWERED), _row(OTHER))

    mr.create_metrics_reports(sqlite_path=node.path)

    critical = [str(row["report_text"]) for row in DbaBrainStore(node.path).fetch_reports_for_push(limit=20)
                if row["report_level"] == "critical"]
    assert len(critical) == 1 and OTHER in critical[0] and LOWERED not in critical[0]


# --------------------------------------------------------------------------------------------- a restart
def _restart(server_id: str) -> MetricResult:
    down, up = _at(20), _at(18)
    return _row(server_id, "HOST_RESTART", f"restart:{up}", unit="event", value="120", minutes_ago=16,
                message=f"kind=host; down={down}; up={up}; down_seconds=120; shutdown=clean; by=svchost.exe (HOST-A); "
                        "user=SYSTEM; reason=Other (Planned); type=restart")


def test_a_restart_of_a_lowered_server_is_no_critical_message(node):
    node.inventory(AT_THE_TARGET)
    node.store(_restart(LOWERED), _restart(OTHER))

    [text] = node.told("critical")

    assert OTHER in text and LOWERED not in text


def test_a_restart_of_a_lowered_server_is_not_in_the_red_block_of_the_pages(node, monkeypatch):
    node.inventory(AT_THE_TARGET)
    node.store(_restart(LOWERED), _restart(OTHER))
    monkeypatch.setattr(lockdown_store, "_PAGE_SOURCE", [node.path])
    restart_notice.forget()

    _hours, [(line, _earlier)], quiet = restart_notice.page_restarts()

    assert line.startswith(OTHER) and quiet == ()


# ------------------------------------------------------------------------------ the other two alert readers
def test_the_daily_backup_report_says_what_is_true_of_a_lowered_server_and_marks_it(node):
    """What an alert is lowered to is not what is true (2.4.0.3): the server's state is said, and that its alerts are
    lowered beside it (2.7.0.49). The report used to leave it out of a count of *issues*."""
    node.inventory({"enabled": True, "metric_overrides": {"BACKUP_AGE": {"severity_map": TO_LOGGING}}})
    rows = [_row(server, "BACKUP_AGE", "SALES", unit="hours", value="99", minutes_ago=60,
                 message="Last full/differential backup 99 hours ago for database SALES.")
            for server in (LOWERED, OTHER)]
    node.store(*rows)
    for name in ("backup_policy.json", "metric_definitions.json"):
        (node.estate.data_dir / name).write_text(shipped_config(name).read_text(encoding="utf-8"), encoding="utf-8")

    assert mr.create_backup_health_report(sqlite_path=node.path, force=True)["created"] == 1

    [report] = DbaBrainStore(node.path).fetch_reports_for_push(limit=10)
    assert "Servers: 2 policy violated" in report["report_text"]
    assert f"- {LOWERED} (alerts lowered): 0 of 1 within policy." in report["report_text"]
    assert f"- {OTHER}: 0 of 1 within policy." in report["report_text"]


def test_the_alert_summary_leaves_out_a_row_the_inventory_lowers(node, monkeypatch):
    from dbabrain.metrics import cli

    node.inventory(AT_THE_TARGET)
    monkeypatch.setattr(cli, "DEFAULT_DATA_DIR", node.estate.data_dir)
    rows = [{"target_id": f"{server}/sqlserver/SALESDB", "metric_code": DISK, "metric_item": "C:",
             "status": "CRITICAL", "importance": 1, "message": "Full."} for server in (LOWERED, OTHER)]
    args = SimpleNamespace(include_warning=True, include_ok="false", importance_min=5)

    assert [row["target_id"] for row in cli._told_at_alert_level(rows, args)] == [f"{OTHER}/sqlserver/SALESDB"]
