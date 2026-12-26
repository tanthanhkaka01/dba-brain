from pathlib import Path
import sys
import types

from dbabrain.lib.sql_text import apply_sql_settings
from dbabrain.metrics.collector import _apply_threshold_override, _sql_settings_for
from dbabrain.metrics.definitions import load_metric_definitions
from dbabrain.metrics.models import MetricDefinition, MetricResult, MetricTarget
from dbabrain.metrics.storage import MetricStore
from dbabrain.sla.compliance import validate_sla_policies
from dbabrain.sla.models import SlaPolicy
from dbabrain.sla.policies import parse_sla_policy
from dbabrain.lib.paths import builtin_asset_root, resolve_tool_path
from conftest import metric_run
from conftest import shipped_config
from conftest import whole


def _target(expected: int | None) -> MetricTarget:
    overrides = ({} if expected is None else
                 {"metric_overrides": {"POSTGRES_REPLICATION": {"sql_settings": {"expected_replica_count": expected}}}})
    return MetricTarget(
        target_id="lab/postgresql/pg1", server_id="lab", ip="127.0.0.1",
        db_type="postgresql", db_name="postgres", credential_name="fake",
        metrics_config=overrides,
    )


def _replication_sql(expected: int | None) -> str:
    """POSTGRES_REPLICATION's SQL as the engine sends it to a target stating ``expected`` standbys.

    The role-aware rule is the SQL's since 2.1.0 (rules R58) - it was the engine's
    ``_apply_postgresql_collection_policy`` - and the count is a setting: the catalog's 0, the target's own
    written over it (``metric_overrides.POSTGRES_REPLICATION.sql_settings``).
    """
    [metric] = [m for m in load_metric_definitions(shipped_config("metric_definitions.json")) if m.metric_code == "POSTGRES_REPLICATION"]
    [variant] = metric.variants
    settings = _sql_settings_for(metric, variant.path, _target(expected))
    return apply_sql_settings(variant.path.read_text(encoding="utf-8"), settings)


def test_standalone_primary_with_zero_expected_replicas_is_healthy():
    sql = _replication_sql(None)
    assert "        0 AS expected_replica_count" in sql, "the catalog states 0: a standalone primary is the default"
    standalone = sql.split("-- 2. Primary with no connected standby", 1)[1].split("UNION ALL", 1)[0]
    assert "CASE WHEN p.expected_replica_count > 0 THEN 'CRITICAL' ELSE 'OK' END AS status" in standalone
    assert "'role=primary, connected_replicas=0, expected_replicas=' || p.expected_replica_count" in standalone
    assert "a standalone primary is healthy" in standalone


def test_primary_missing_expected_replicas_is_critical():
    sql = _replication_sql(2)
    assert "        2 AS expected_replica_count" in sql, "the target's own count reaches the SQL"
    primary = sql.split("-- 1. Primary: per-connected standby", 1)[1].split("UNION ALL", 1)[0]
    assert ("    CASE\n        WHEN c.connected_replicas < p.expected_replica_count THEN 'CRITICAL'\n"
            "        WHEN r.state IS NULL THEN 'WARNING'") in primary, \
        "fewer standbys than expected outranks every lag rule, as the engine's override did"
    assert "|| ', expected_replicas=' || p.expected_replica_count" in primary


def test_a_replica_count_the_sql_does_not_declare_fails_that_target_not_the_scan():
    import pytest
    from dbabrain.lib.sql_text import SqlSettingError

    metric = MetricDefinition("POSTGRES_REPLICATION", "postgresql", "replication", 5, True)
    target = _target(None)
    object.__setattr__(target, "metrics_config", {"metric_overrides": {
        "POSTGRES_REPLICATION": {"sql_settings": {"expected_standbys": 2}}}})
    with pytest.raises(SqlSettingError, match="expected_standbys"):
        apply_sql_settings("SELECT\n        0 AS expected_replica_count\n", _sql_settings_for(metric, None, target))


def test_target_threshold_override_is_data_driven():
    target = _target(0)
    object.__setattr__(target, "metrics_config", {"metric_overrides": {
        "POSTGRES_REPLICATION_SLOTS": {"warning_threshold": 100, "critical_threshold": 200}
    }})
    metric = MetricDefinition("POSTGRES_REPLICATION_SLOTS", "postgresql", "replication", 5, True)
    status, message = _apply_threshold_override(
        metric=metric, target=target, metric_value="250", status="OK", message="slot"
    )
    assert status == "CRITICAL"
    assert "threshold override" in message


def test_postgresql_sql_is_read_only_bounded_and_secret_free():
    # The package's own folder: an estate with one file of its own under assets/metrics/postgresql has that folder too.
    root = builtin_asset_root("metrics") / "postgresql"
    files = sorted(root.glob("*.sql"))
    assert len(files) >= 15
    text = "\n".join(path.read_text(encoding="utf-8").lower() for path in files)
    for forbidden in ("pg_switch_wal(", "create database", "drop database", "truncate ", " password="):
        assert forbidden not in text
    assert "limit 20" in text
    assert "pg_is_in_recovery()" in text


def test_postgresql_statement_timeout_is_set(monkeypatch):
    calls = []

    class Cursor:
        def execute(self, sql, params=None):
            calls.append((sql, params))

        def close(self):
            calls.append(("close", None))

    class Connection:
        def cursor(self):
            return Cursor()

        def close(self):
            calls.append(("connection_close", None))

    dbapi = types.SimpleNamespace(connect=lambda **_kwargs: Connection())
    package = types.ModuleType("pg8000")
    package.dbapi = dbapi
    monkeypatch.setitem(sys.modules, "pg8000", package)
    monkeypatch.setattr("dbabrain.common.sql_run.execute_capture", lambda *_args, **_kwargs: ([], 0, False))
    from dbabrain.common import metric_batch

    # The per-engine connect moved to dbabrain.common.db_connect, so the metrics app has one
    # execution path instead of four - and since 0.24.0 it runs in `metric-batch`. The
    # statement_timeout guarantee has to survive both moves: it is what bounds a catalog query
    # when the socket stays healthy but a relation is locked.
    metric_batch._execute({"db_type": "postgresql", "host": "127.0.0.1", "username": "monitor",
                           "password": "not-logged"}, "postgres", "select 1", timeout=7, max_rows=0)
    # Inlined, not bound. pg8000's paramstyle is a module-level global with no per-connection
    # override, and the runtime store pins it to 'qmark' for its own '?' placeholders - so a '%s'
    # here failed with `syntax error at or near "%"` on every PostgreSQL target once the store and
    # the collector shared a process. An int() cannot be an injection.
    assert ("SELECT set_config('statement_timeout', '7000', false)", None) in calls
    assert not any("%s" in str(sql) for sql, _ in calls), "no format-style placeholder may remain"


def test_numeric_sla_and_coverage(tmp_path):
    store = MetricStore(tmp_path / "db.sqlite")
    store.insert_results(run_id=metric_run(store, 1), results=[
        _metric("10", "2026-07-10T00:00:00Z"), _metric("20", "2026-07-10T00:05:00Z"),
        _metric("30", "2026-07-10T00:10:00Z"),
    ])
    policy = SlaPolicy(
        policy_id="PG_LAG", name="Replay lag", target_ids=("lab/postgresql/pg1",),
        metric_codes=("POSTGRES_REPLAY_LAG",), objective_percent=99, window_hours=1,
        sli_code="REPLICATION_REPLAY_LAG", aggregation="maximum", comparison_operator="<=",
        target_value=30, unit="seconds", minimum_sample_count=3,
        expected_collection_interval_seconds=300, freshness_threshold_seconds=600,
    )
    summary = validate_sla_policies(sqlite_path=tmp_path / "db.sqlite", policies=[policy],
                                    window_end="2026-07-10T00:15:00Z")
    result = summary.results[0]
    assert result.actual_value == 30
    assert result.compliant is True
    assert result.coverage_percent == 25.0
    assert result.data_quality_status == "OK"


def test_maintenance_samples_are_excluded(tmp_path):
    store = MetricStore(tmp_path / "db.sqlite")
    store.insert_results(run_id=metric_run(store, 1), results=[
        _metric("1", "2026-07-10T00:00:00Z", status="CRITICAL"),
        _metric("1", "2026-07-10T00:10:00Z", status="OK"),
    ])
    policy = SlaPolicy(
        policy_id="AVAIL", name="Availability", target_ids=("lab/postgresql/pg1",),
        metric_codes=("POSTGRES_REPLAY_LAG",), objective_percent=100, window_hours=1,
        maintenance_windows=(("2026-07-09T23:59:00Z", "2026-07-10T00:01:00Z"),),
    )
    result = validate_sla_policies(sqlite_path=tmp_path / "db.sqlite", policies=[policy],
                                   window_end="2026-07-10T00:15:00Z").results[0]
    assert result.actual_percent == 100
    assert result.total_count == 1


def test_policy_validation_rejects_invalid_operator():
    try:
        parse_sla_policy({"policy_id": "X", "target_ids": ["x"], "metric_codes": ["M"], "operator": "~"})
    except ValueError as exc:
        assert "invalid comparison operator" in str(exc)
    else:
        raise AssertionError("invalid operator was accepted")


def _configured_data_dir(tmp_path):
    """A `data/` naming one enabled instance, so "nothing is configured" is not the answer.

    Without it this test reads whichever tree it runs in: the summary of an all-STALE run is FAILED
    on an operator's checkout and NO_DATA in the distribution, where `data/db_instances.json` does
    not ship. The assertion is about staleness, so the inventory has to be stated.
    """
    import json

    data_dir = tmp_path / "data"
    data_dir.mkdir(exist_ok=True)
    (data_dir / "db_instances.json").write_text(json.dumps({"db_instances": [
        whole("db_instance", {"server_id": "LAB-192-0-2-9", "db_type": "postgresql", "ip": "192.0.2.9",
                              "port": 5432, "service_name": "pg1", "active": True}),
    ]}), encoding="utf-8")
    return data_dir


def test_stale_required_sli_fails_rollup(tmp_path):
    store = MetricStore(tmp_path / "db.sqlite")
    store.insert_results(run_id=metric_run(store, 1), results=[_metric("1", "2026-07-10T00:00:00Z")])
    policy = SlaPolicy(
        policy_id="STALE", name="Stale", target_ids=("lab/postgresql/pg1",),
        metric_codes=("POSTGRES_REPLAY_LAG",), objective_percent=99, window_hours=2,
        freshness_threshold_seconds=60,
    )
    summary = validate_sla_policies(sqlite_path=tmp_path / "db.sqlite", policies=[policy],
                                    window_end="2026-07-10T01:00:00Z",
                                    data_dir=_configured_data_dir(tmp_path))
    assert summary.status == "FAILED"
    assert summary.results[0].status == "STALE"


def test_optional_failed_sli_does_not_fail_required_rollup(tmp_path):
    store = MetricStore(tmp_path / "db.sqlite")
    store.insert_results(run_id=metric_run(store, 1), results=[_metric("1", "2026-07-10T00:00:00Z", status="CRITICAL")])
    policy = SlaPolicy(
        policy_id="OPTIONAL", name="Optional", target_ids=("lab/postgresql/pg1",),
        metric_codes=("POSTGRES_REPLAY_LAG",), objective_percent=100, window_hours=1,
        required=False,
    )
    summary = validate_sla_policies(sqlite_path=tmp_path / "db.sqlite", policies=[policy],
                                    window_end="2026-07-10T00:10:00Z")
    assert summary.results[0].status == "FAILED"
    assert summary.status == "PASSED"


def _metric(value: str, collected_at: str, status: str = "OK") -> MetricResult:
    return MetricResult(
        target_id="lab/postgresql/pg1", server_id="lab", ip="127.0.0.1", db_type="postgresql",
        db_name="postgres", metric_code="POSTGRES_REPLAY_LAG", metric_item="standby",
        metric_value=value, metric_unit="seconds", status=status, importance=5,
        message="safe", collected_at=collected_at,
    )
