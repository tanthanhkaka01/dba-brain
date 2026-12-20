"""Building a report and sending an alert do not wait on each other (2.2, item 1.594).

The operator, 2026-12-14 (ORD 544): *building reports and alerts must not wait on each other, like metric, backup,
restore.* The new ERP cluster's first CRITICAL / WARNING rows reached no group: ``APP-REPORTS-CREATE`` was ``sync``,
one pass evaluated the reports in turn, and the pass that built ``rp_inventory_health`` (~20 minutes) looked at no
``rp_metric_hourly_critical`` (due every 180 s) until it ended - every 30 minutes the alerts stopped for ~20.

Now the app is ``async`` and each pass claims a report before it evaluates it: a report another pass holds is
skipped by this one, never run twice, and the reports after it go on.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from dbabrain.lib.file_lock import FileLock
from dbabrain.reports import metrics_reports as R

CODES = ["rp_inventory_health", "rp_metric_hourly_critical", "rp_metric_hourly_warning"]


@pytest.fixture
def evaluated(monkeypatch):
    """The reports a pass evaluated, in order - no store, no page built, nothing sent."""
    calls: list[str] = []

    def one(*, report_config, **_k):
        calls.append(report_config["report_code"])
        if report_config.get("raises"):
            raise RuntimeError("the page build broke")
        return {"report_code": report_config["report_code"], "created": 1, "queued": 1}

    monkeypatch.setattr(R, "DbaBrainStore", lambda _path: object())
    monkeypatch.setattr(R, "load_report_configs", lambda *_a, **_k: [{"report_code": code} for code in CODES])
    monkeypatch.setattr(R, "_run_one_scheduled_report", one)
    return calls


def _pass(tmp_path, **kwargs):
    return R.run_scheduled_reports(sqlite_path=tmp_path / "s.sqlite", telegram_groups={},
                                   config=SimpleNamespace(runtime_dir=tmp_path / "runtime"), **kwargs)


def _held(tmp_path, code):
    return FileLock(tmp_path / "runtime" / "report_claims" / code, wait=False)


def test_an_inventory_build_held_by_another_pass_does_not_stop_the_alerts(tmp_path, evaluated):
    with _held(tmp_path, "rp_inventory_health"):
        result = _pass(tmp_path)
    assert evaluated == ["rp_metric_hourly_critical", "rp_metric_hourly_warning"]
    skipped = {item["report_code"]: item for item in result["reports"]}["rp_inventory_health"]
    assert skipped["skipped_reason"] == R.CLAIMED_BY_ANOTHER_PASS and skipped["created"] == 0
    assert result["failed"] == []


def test_a_held_report_is_skipped_not_run_twice(tmp_path, evaluated):
    with _held(tmp_path, "rp_metric_hourly_critical"):
        _pass(tmp_path)
    assert "rp_metric_hourly_critical" not in evaluated and len(evaluated) == 2


def test_a_pass_releases_each_claim_so_the_next_pass_takes_it(tmp_path, evaluated):
    _pass(tmp_path)
    _pass(tmp_path)
    assert evaluated == CODES + CODES
    with _held(tmp_path, "rp_inventory_health"):   # free again: this handle takes it
        pass


def test_a_report_that_raises_releases_its_claim(tmp_path, monkeypatch, evaluated):
    monkeypatch.setattr(R, "load_report_configs",
                        lambda *_a, **_k: [{"report_code": "rp_inventory_health", "raises": True}])
    result = _pass(tmp_path)
    assert result["failed"] == ["rp_inventory_health"]
    with _held(tmp_path, "rp_inventory_health"):
        pass


def test_without_a_config_no_claim_is_taken(tmp_path, evaluated):
    R.run_scheduled_reports(sqlite_path=tmp_path / "s.sqlite", telegram_groups={})
    assert evaluated == CODES and not (tmp_path / "runtime").exists()


# --------------------------------------------------------------------------- #
# A node of an earlier version
# --------------------------------------------------------------------------- #
def _app_commands(tmp_path: Path, run_mode: str, max_parallel: int) -> Path:
    data = tmp_path / "data"
    data.mkdir()
    path = data / "app_commands.json"
    path.write_text(json.dumps({"app_commands": [
        {"app_command_id": "APP-REPORTS-CREATE", "run_mode": run_mode, "max_parallel": max_parallel},
        {"app_command_id": "APP-SLA", "run_mode": "sync", "max_parallel": 1}]}, indent=2), encoding="utf-8")
    return path


def _reports_app(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))["app_commands"]


def test_upgrade_config_brings_a_node_s_sync_reports_app_to_async(tmp_path):
    from dbabrain.common import config_upgrade

    path = _app_commands(tmp_path, "sync", 1)
    config_upgrade.upgrade({"data_dir": str(path.parent), "dry_run": False, "steps": ["reports-async"]})
    reports, sla = _reports_app(path)
    assert (reports["run_mode"], reports["max_parallel"]) == ("async", 3)
    assert (sla["run_mode"], sla["max_parallel"]) == ("sync", 1)
    assert "reports-async" in config_upgrade.STEPS and "reports-async" in config_upgrade.USAGE


def test_upgrade_config_keeps_a_mode_the_node_chose(tmp_path):
    from dbabrain.common import config_upgrade

    path = _app_commands(tmp_path, "async", 2)
    config_upgrade.upgrade({"data_dir": str(path.parent), "dry_run": False, "steps": ["reports-async"]})
    reports, _sla = _reports_app(path)
    assert (reports["run_mode"], reports["max_parallel"]) == ("async", 2)
