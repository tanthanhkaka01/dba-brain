"""An instant reading that an interval metric replaces is marked unused, where the replacement runs - and only there.

OS_DISK_LATENCY read two samples two seconds apart once an hour: a spot reading. Since 2.1.0
OS_DISK_LATENCY_INTERVAL grades reads and writes apart over the whole 15-minute interval from
OS_DISK_COUNTERS' totals, on Linux and on Windows over PowerShell. The operator, 2026-12-11: *if it is obsolete,
mark it unused*. So those two variants are `supported: false` and name their successor - the catalog's own way
of saying a variant is superseded (as the PostgreSQL variant of BACKUP_AGE names POSTGRES_BACKUP_LAST_RESULT) -
and a Windows 2003 host reached over WMI, which has no counters script, keeps the instant reading.

Not marked: OS_CPU_USAGE also reads load and the processor queue, and the server page draws it; OS_NETWORK
also says a link went down; the others are the sources the interval metrics difference.
"""

from __future__ import annotations

import pytest

from dbabrain.metrics.collector import _metric_unsupported_reason
from dbabrain.metrics.definitions import load_metric_definitions
from dbabrain.metrics.models import MetricTarget
from conftest import shipped_config


def _metrics():
    return {metric.metric_code: metric for metric in load_metric_definitions(shipped_config("metric_definitions.json"))}


def _host(platform: str, method: str) -> MetricTarget:
    return MetricTarget(
        target_id="ACME-192-0-2-36/host", server_id="ACME-192-0-2-36", ip="192.0.2.36", db_type="host",
        db_name="", credential_name="c", platform=platform,
        cmd_access={"enabled": True, "method": method, "host": "192.0.2.36"},
        cmd_credential={"credential_name": "r", "username": "u", "password_ref": "P"},
    )


@pytest.mark.parametrize("platform, method", [("linux", "ssh"), ("windows", "winrm")])
def test_where_the_interval_metric_runs_the_instant_disk_latency_is_skipped_and_names_its_successor(platform, method):
    reason = _metric_unsupported_reason(_metrics()["OS_DISK_LATENCY"], _host(platform, method))
    assert reason.startswith("Superseded by OS_DISK_LATENCY_INTERVAL")


@pytest.mark.parametrize("platform, method", [("linux", "ssh"), ("windows", "winrm")])
def test_the_successor_and_its_counters_run_there(platform, method):
    metrics = _metrics()
    assert _metric_unsupported_reason(metrics["OS_DISK_COUNTERS"], _host(platform, method)) == ""
    assert metrics["OS_DISK_LATENCY_INTERVAL"].store_reads["metric_code"] == "OS_DISK_COUNTERS"


def test_a_windows_2003_host_over_wmi_keeps_the_instant_reading_it_has_no_counters_script_for():
    metrics = _metrics()
    assert _metric_unsupported_reason(metrics["OS_DISK_LATENCY"], _host("windows", "wmi")) == ""
    assert "no WMI variant" in _metric_unsupported_reason(metrics["OS_DISK_COUNTERS"], _host("windows", "wmi"))


@pytest.mark.parametrize("code", ["OS_CPU_USAGE", "OS_NETWORK"])
def test_an_instant_metric_that_reads_more_than_its_interval_twin_stays_in_use(code):
    for platform, method in [("linux", "ssh"), ("windows", "winrm"), ("windows", "wmi")]:
        assert _metric_unsupported_reason(_metrics()[code], _host(platform, method)) == ""
