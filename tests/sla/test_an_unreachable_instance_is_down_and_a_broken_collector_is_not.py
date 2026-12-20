"""A minute in which the instance refused every connection is downtime - unless the monitoring is what broke.

Every cloud database SLA (RDS, Aurora, Cloud SQL, Azure SQL) counts a minute in which no connection succeeds
as down. dbabrain left such a minute out as *unobserved*, so an outage lowered coverage and never
availability: on 2026-12-07 06:11-06:20Z a production SQL Server restarted twice for a cumulative update, its eight
minutes of `CONNECT_FAILED` were left out, and INSTANCE_AVAILABILITY_30D still read 100.0 % (40,096 of
40,096 minutes; read from the live store on 2026-12-11). The same store holds the case the old rule was
right about: on 2026-11-20 the legacy Oracle bridge timed out for 21 hours, and both 8i targets behind it
recorded `CONNECT_FAILED` although neither database was down.

So a minute is down only when every sample of it is a connect-phase failure AND another target reached the
same way (direct, or through the same bridge) answered in that minute - the collector was working. A worker
that is down, a missing key, a dead bridge or a script error leave the minute unobserved, as before
(`dbabrain.lib.sla_tiers`, docs/09).
"""

from __future__ import annotations

import json
from pathlib import Path

from dbabrain.lib import event_policy, sla_tiers
from dbabrain.metrics.models import MetricResult
from dbabrain.metrics.storage import MetricStore
from dbabrain.sla.compliance import validate_sla_policies
from dbabrain.sla.models import SlaPolicy
from dbabrain.sla.storage import SlaStore
from conftest import metric_run, whole

BRIDGE = {"method": "api", "bridge_url": "http://192.0.2.99:8765/query"}
WINDOW_END = "2026-12-07T07:00:00Z"


def _data_dir(tmp_path: Path) -> Path:
    """Two instances reached directly, two through one bridge."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    records = [
        {"server_id": "SALES", "db_type": "sqlserver", "service_name": "app", "ip": "192.0.2.1", "active": True,
         "metrics": {"enabled": True}},
        {"server_id": "ERP", "db_type": "sqlserver", "service_name": "app", "ip": "192.0.2.2", "active": True,
         "metrics": {"enabled": True}},
        {"server_id": "LBR1", "db_type": "oracle", "service_name": "LBR", "ip": "192.0.2.3", "active": True,
         "metrics": {"enabled": True}, "sql_access": dict(BRIDGE)},
        {"server_id": "LBR2", "db_type": "oracle", "service_name": "LBR", "ip": "192.0.2.4", "active": True,
         "metrics": {"enabled": True}, "sql_access": dict(BRIDGE)},
    ]
    # Whole records (P4): the reader leaves out an instance that breaks its model.
    records = [whole("db_instance", record) for record in records]
    (data_dir / "db_instances.json").write_text(json.dumps({"db_instances": records}), encoding="utf-8")
    return data_dir


TARGETS = {"SALES": "SALES/sqlserver/app", "ERP": "ERP/sqlserver/app",
           "LBR1": "LBR1/oracle/LBR", "LBR2": "LBR2/oracle/LBR"}


def _policy(**overrides) -> SlaPolicy:
    kwargs = dict(policy_id="INSTANCE_AVAILABILITY_1H", name="Instance availability", db_types=("sqlserver", "oracle"),
                  metric_codes=("INSTANCE_STATUS",), aggregation="minutes", policy_model="time_slo",
                  objective_percent=99.0, window_hours=1, minimum_sample_count=1, unreachable_is_down=True)
    kwargs.update(overrides)
    return SlaPolicy(**kwargs)


def _sample(server: str, minute: int, *, status: str = "OK", error_type: str | None = None,
            second: int = 10) -> MetricResult:
    return MetricResult(
        target_id=TARGETS[server], server_id=server, ip="192.0.2.1", db_type=TARGETS[server].split("/")[1],
        db_name=TARGETS[server].split("/")[2], metric_code="INSTANCE_STATUS", metric_item="instance",
        metric_value="1", metric_unit="", status=status, importance=5, message=None,
        collected_at=f"2026-12-07T06:{minute:02d}:{second:02d}Z", error_type=error_type)


def _down(server: str, minute: int, error_type: str = "CONNECT_FAILED", second: int = 10) -> MetricResult:
    return _sample(server, minute, status="CRITICAL", error_type=error_type, second=second)


def _healthy_hour(*servers: str, skip: dict[str, set[int]] | None = None) -> list[MetricResult]:
    skip = skip or {}
    return [_sample(server, minute) for server in servers for minute in range(60)
            if minute not in skip.get(server, set())]


def _run(tmp_path: Path, samples: list[MetricResult], policy: SlaPolicy | None = None):
    store = MetricStore(tmp_path / "dbabrain.sqlite")
    store.initialize()
    store.insert_results(run_id=metric_run(store, 1), results=samples)
    summary = validate_sla_policies(sqlite_path=tmp_path / "dbabrain.sqlite", policies=[policy or _policy()],
                                    window_end=WINDOW_END, data_dir=_data_dir(tmp_path))
    return {result.target_id: result for result in summary.results}


def test_a_minute_the_instance_refused_while_another_answered_is_down(tmp_path):
    outage = set(range(11, 16))
    samples = _healthy_hour("SALES", "ERP", skip={"SALES": outage}) + [_down("SALES", m) for m in outage]

    sales = _run(tmp_path, samples)[TARGETS["SALES"]]

    assert (sales.total_count, sales.good_count, sales.bad_count) == (60, 55, 5)
    assert sales.unreachable_minutes == 5
    assert sales.failures_by_status.get("UNREACHABLE") == 5
    assert sales.status == "FAILED"
    assert "5 minute(s) down" in sales.reason
    # A down minute is a measurement: it no longer reads as a broken collector.
    assert sales.data_quality_status == "OK"


def test_a_refused_login_counts_as_down_like_a_refused_connection(tmp_path):
    samples = _healthy_hour("SALES", "ERP", skip={"SALES": {20}}) + [_down("SALES", 20, "AUTH_FAILED")]

    sales = _run(tmp_path, samples)[TARGETS["SALES"]]

    assert sales.bad_count == 1 and sales.unreachable_minutes == 1


def test_when_every_target_failed_at_once_the_monitoring_failed_and_the_minutes_stay_unobserved(tmp_path):
    """The worker's network, a missing key or a missing secret: every target fails together."""
    gap = set(range(30, 35))
    samples = (_healthy_hour("SALES", "ERP", skip={"SALES": gap, "ERP": gap})
               + [_down(server, m) for server in ("SALES", "ERP") for m in gap])

    results = _run(tmp_path, samples)

    for server in ("SALES", "ERP"):
        result = results[TARGETS[server]]
        assert (result.total_count, result.bad_count, result.unreachable_minutes) == (55, 0, 0)
        assert result.status == "PASSED"
        assert "left unobserved" in result.reason


def test_a_dead_bridge_is_not_an_outage_of_the_databases_behind_it(tmp_path):
    """2026-11-20: the bridge timed out for 21 hours while the SQL Servers answered directly."""
    gap = set(range(0, 30))
    samples = (_healthy_hour("SALES", "LBR1", "LBR2", skip={"LBR1": gap, "LBR2": gap})
               + [_down(server, m) for server in ("LBR1", "LBR2") for m in gap])

    results = _run(tmp_path, samples)

    for server in ("LBR1", "LBR2"):
        assert results[TARGETS[server]].bad_count == 0
        assert results[TARGETS[server]].unreachable_minutes == 0


def test_one_database_down_behind_a_bridge_that_answers_for_the_other_is_down(tmp_path):
    """2026-11-19 02:45-03:04Z: ORA-01034 on .236 while .235 answered through the same bridge."""
    outage = set(range(45, 50))
    samples = _healthy_hour("LBR1", "LBR2", skip={"LBR2": outage}) + [_down("LBR2", m) for m in outage]

    results = _run(tmp_path, samples)

    assert results[TARGETS["LBR2"]].unreachable_minutes == 5
    assert results[TARGETS["LBR1"]].bad_count == 0


def test_a_query_that_failed_means_the_instance_answered_and_proves_no_outage(tmp_path):
    samples = (_healthy_hour("SALES", "ERP", skip={"SALES": {40, 41}})
               + [_down("SALES", 40, "QUERY_FAILED"),
                  # One refused attempt and one that connected and failed its query: a connection succeeded.
                  _down("SALES", 41, "CONNECT_FAILED", second=5), _down("SALES", 41, "QUERY_FAILED", second=40)])

    sales = _run(tmp_path, samples)[TARGETS["SALES"]]

    assert sales.bad_count == 0 and sales.unreachable_minutes == 0
    assert sales.total_count == 58


def test_a_policy_that_does_not_count_unreachable_minutes_leaves_them_out_as_before(tmp_path):
    outage = set(range(11, 16))
    samples = _healthy_hour("SALES", "ERP", skip={"SALES": outage}) + [_down("SALES", m) for m in outage]

    sales = _run(tmp_path, samples, _policy(unreachable_is_down=False))[TARGETS["SALES"]]

    assert (sales.total_count, sales.bad_count, sales.unreachable_minutes) == (55, 0, 0)
    assert sales.status == "PASSED"


def test_an_instance_down_in_its_newest_minute_is_bad_now(tmp_path):
    outage = set(range(55, 60))
    samples = _healthy_hour("SALES", "ERP", skip={"SALES": outage}) + [_down("SALES", m) for m in outage]

    sales = _run(tmp_path, samples)[TARGETS["SALES"]]

    assert sales.current_status == "BAD"


def test_the_calendar_month_counts_the_same_minutes_down(tmp_path):
    from dbabrain.sla.months import get_month_availability

    outage = set(range(11, 19))
    samples = _healthy_hour("SALES", "ERP", skip={"SALES": outage}) + [_down("SALES", m) for m in outage]
    store = MetricStore(tmp_path / "dbabrain.sqlite")
    store.initialize()
    store.insert_results(run_id=metric_run(store, 1), results=samples)

    month = get_month_availability(SlaStore(tmp_path / "dbabrain.sqlite"), _policy(), window_end=WINDOW_END,
                                   data_dir=_data_dir(tmp_path))

    this_month = month["target_stats"][TARGETS["SALES"]]["this_month"]
    assert (this_month.observed_minutes, this_month.down_minutes) == (60, 8)


def test_the_down_rule_reads_the_connect_phase_the_metrics_app_defines():
    """lib may import nothing from dbabrain, so the rule holds its own copy - this keeps the two equal."""
    assert set(sla_tiers.DOWN_ERROR_TYPES) == set(event_policy.CONNECT_PHASE_ERROR_TYPES)


def test_the_route_is_direct_or_the_bridge_an_instance_is_reached_through():
    assert sla_tiers.access_route({}) == "direct"
    assert sla_tiers.access_route({"sql_access": dict(BRIDGE)}) == "api http://192.0.2.99:8765/query"
    assert sla_tiers.access_route({"sql_access": {"method": "subprocess"}}) == "subprocess"
