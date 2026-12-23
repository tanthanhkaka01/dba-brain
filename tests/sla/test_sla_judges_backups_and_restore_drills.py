"""SLA policy models judge backup RPO freshness and restore drill RTO compliance.

Operator decision (2026-10-15): backups are graded against data/backup_policy.json
in the SLA app rather than inside metric collectors, which only report raw ages.
Under the older ALL_BACKUP_HEALTH_7D policy, BACKUP_LAST_RESULT emitted OK at any
age, so a 133-day-old log backup appeared compliant.

Similarly, the backup catalog records every restore, and the SLA app judges whether each
database a backup is held of has been proven restorable in time - by ``db.restore_drill``,
the rule the backup and the restore page print too (2.7.0.44).

The backup_rpo model evaluates newest-cycle backup ages per target against
data/backup_policy.json, distinguishing breaches from warnings and unconfigured
states. The restore_drill model counts the databases that rule does not find proven, at
fleet scope: how old a success may be is data/restore_drill_policy.json's or the
server's tier's, how long it may take rto_target_seconds or the tier's.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.metrics.models import MetricResult
from dbabrain.metrics.storage import MetricStore
from dbabrain.sla.compliance import validate_sla_policies
from dbabrain.sla.models import SlaPolicy
from dbabrain.sla.policies import parse_sla_policy
from conftest import metric_run, shipped_config, whole


def _inventory(tmp_path: Path, *targets: tuple[str, str]) -> Path:
    """Enabled-target inventory so data_dir resolves known targets."""
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    instances = [
        whole("db_instance", {
            "server_id": server_id,
            "db_type": db_type,
            "service_name": "app_db",
            "ip": "192.0.2.10",
            "active": True,
            "metrics": {"enabled": True},
        })
        for server_id, db_type in targets
    ]
    (data_dir / "db_instances.json").write_text(
        json.dumps({"db_instances": instances}),
        encoding="utf-8",
    )
    return data_dir


def _write_backup_policy(data_dir: Path, policy_dict: dict) -> None:
    (data_dir / "backup_policy.json").write_text(
        json.dumps({"backup_policy": {
            "evidence_late_after_intervals": 1.5, "evidence_late_status": "WARNING", "catalog_unread_status": "WARNING",
            "copy_failed_status": "CRITICAL", "system_databases": ["master", "model", "msdb"],
            "system_databases_at_most": "WARNING", **policy_dict}}),
        encoding="utf-8",
    )
    # How old a row may be before it is old evidence is read off the metric's own interval.
    (data_dir / "metric_definitions.json").write_text(
        shipped_config("metric_definitions.json").read_text(encoding="utf-8"), encoding="utf-8")


def _write_restore_drill_policy(data_dir: Path, max_age_hours: int = 168) -> None:
    (data_dir / "restore_drill_policy.json").write_text(
        json.dumps({"restore_drill_policy": {"defaults": {"max_age_hours": max_age_hours,
                                                          "never_drilled_status": "WARNING"}}}),
        encoding="utf-8",
    )


def _drilled(tmp_path: Path, *runs: tuple[str, str, str], server="ACME-192-0-2-10", database="app_db") -> None:
    """A database whose backup the catalog holds, and its restores as ``(started, ended, phase)``."""
    catalog = BackupCatalogStore(tmp_path / "dbabrain.sqlite")
    catalog.initialize()
    file_id = catalog.record_backup_file(
        server_id=server, backup_id="E", engine="sqlserver", file_name=f"{database}.bak", file_type="FULL",
        database_name=database, file_path=f"/b/{database}.bak", verdict="ok", size_bytes=10,
        checksum_after_backup="0" * 64, backup_ended_at="2026-05-01T00:00:00Z")
    for started, ended, phase in runs:
        run = catalog.start_restore_run(action="restore", restore_id="DRILL", source_server_id=server, target_server_id="LAB",
                                        copy_max_retry=3, started_at=started, phase="copying")
        catalog.add_run_file(restore_run_id=run, file_id=file_id, source_server_id=server, target_server_id="LAB",
                             file_name=f"{database}.bak", file_type="FULL", source_path=f"/b/{database}.bak",
                             target_path=f"/r/{database}.bak", copy_max_retry=3, verdict="copied", copy_attempts=1,
                             checksum_after_backup="0" * 64, checksum_source_before_copy="0" * 64,
                             checksum_target_after_copy="0" * 64, size_source_bytes=10, size_target_bytes=10)
        done = phase == "done"
        catalog.set_restore_run(run, phase=phase, databases_ok=1 if done else None, databases_failed=0 if done else None,
                                error_text="" if done else "no space left", ended_at=ended)


def _backup_metric_result(
    *,
    target_id: str = "ACME-192-0-2-10/sqlserver/app_db",
    server_id: str = "ACME-192-0-2-10",
    db_name: str = "app_db",
    backup_type: str = "FULL",
    recovery_model: str = "FULL",
    age_hours: float = 10.0,
    finish_date: str = "2026-05-28T00:00:00",
    collected_at: str = "2026-05-28T04:00:00Z",
) -> MetricResult:
    msg = (
        f"database={db_name}, recovery_model={recovery_model}, "
        f"backup_type={backup_type}, backup_finish_date={finish_date}"
    )
    return MetricResult(
        target_id=target_id,
        server_id=server_id,
        ip="192.0.2.10",
        db_type="sqlserver",
        db_name=db_name,
        metric_code="BACKUP_LAST_RESULT",
        metric_item=f"{db_name} / {backup_type}",
        metric_value=str(age_hours),
        metric_unit="hours",
        status="OK",
        importance=5,
        message=msg,
        collected_at=collected_at,
    )


def test_a_log_backup_older_than_the_policy_is_a_breach(tmp_path):
    data_dir = _inventory(tmp_path, ("ACME-192-0-2-10", "sqlserver"))
    _write_backup_policy(
        data_dir,
        {
            "defaults": {
                "types": {
                    "FULL": {"required": True, "warn_hours": 24, "critical_hours": 48},
                    "LOG": {"required_for_recovery_models": ["FULL"], "warn_hours": 2, "critical_hours": 4},
                }
            }
        },
    )

    store = MetricStore(tmp_path / "dbabrain.sqlite")
    store.insert_results(
        run_id=metric_run(store, 1),
        results=[
            _backup_metric_result(backup_type="FULL", age_hours=10.0, finish_date="2026-05-27T18:00:00"),
            _backup_metric_result(backup_type="LOG", age_hours=52.0, finish_date="2026-05-25T20:00:00"),
        ],
    )

    policy = SlaPolicy(
        policy_id="ALL_BACKUP_RPO_24H",
        name="Backup RPO compliance",
        policy_model="backup_rpo",
        comparison_operator="<=",
        target_value=0.0,
        window_hours=24,
        target_ids=("ACME-192-0-2-10/sqlserver/app_db",),
        metric_codes=("BACKUP_LAST_RESULT",),
    )

    summary = validate_sla_policies(
        sqlite_path=tmp_path / "dbabrain.sqlite",
        policies=[policy],
        window_end="2026-05-28T04:00:00Z",
        data_dir=data_dir,
    )

    assert summary.status == "FAILED"
    assert len(summary.results) == 1
    result = summary.results[0]
    assert result.status == "FAILED"
    assert result.actual_value == 1.0
    assert result.compliant is False
    assert "app_db LOG" in result.reason
    assert "limit 4" in result.reason


def test_a_required_backup_type_that_was_never_backed_up_is_a_breach(tmp_path):
    data_dir = _inventory(tmp_path, ("ACME-192-0-2-10", "sqlserver"))
    _write_backup_policy(
        data_dir,
        {
            "defaults": {
                "types": {
                    "FULL": {"required": True, "warn_hours": 24, "critical_hours": 48},
                    "LOG": {"required_for_recovery_models": ["FULL"], "warn_hours": 2, "critical_hours": 4},
                }
            }
        },
    )

    store = MetricStore(tmp_path / "dbabrain.sqlite")
    # FULL backup is present, but LOG backup has never been recorded for this FULL recovery DB.
    store.insert_results(
        run_id=metric_run(store, 1),
        results=[
            _backup_metric_result(backup_type="FULL", age_hours=10.0, finish_date="2026-05-27T18:00:00"),
        ],
    )

    policy = SlaPolicy(
        policy_id="ALL_BACKUP_RPO_24H",
        name="Backup RPO compliance",
        policy_model="backup_rpo",
        comparison_operator="<=",
        target_value=0.0,
        window_hours=24,
        target_ids=("ACME-192-0-2-10/sqlserver/app_db",),
        metric_codes=("BACKUP_LAST_RESULT",),
    )

    summary = validate_sla_policies(
        sqlite_path=tmp_path / "dbabrain.sqlite",
        policies=[policy],
        window_end="2026-05-28T04:00:00Z",
        data_dir=data_dir,
    )

    assert summary.status == "FAILED"
    result = summary.results[0]
    assert result.status == "FAILED"
    assert result.actual_value == 1.0
    assert "app_db LOG: required and never backed up" in result.reason


def test_the_counts_are_of_databases_and_never_go_below_zero(tmp_path):
    # 0.30.0's soak: a server whose databases each missed two or three backup types read
    # total 21, good -14, bad 35 - breaches of (database, type) counted against the cycle's rows.
    data_dir = _inventory(tmp_path, ("ACME-192-0-2-10", "sqlserver"))
    _write_backup_policy(
        data_dir,
        {
            "defaults": {
                "types": {
                    "FULL": {"required": True, "warn_hours": 24, "critical_hours": 48},
                    "LOG": {"required_for_recovery_models": ["FULL"], "warn_hours": 2, "critical_hours": 4},
                }
            }
        },
    )
    store = MetricStore(tmp_path / "dbabrain.sqlite")
    store.insert_results(
        run_id=metric_run(store, 1),
        results=[
            _backup_metric_result(db_name="app_db", backup_type="FULL", age_hours=10.0, finish_date="2026-05-27T18:00:00"),
            _backup_metric_result(db_name="app_db", backup_type="LOG", age_hours=1.0, finish_date="2026-05-28T03:00:00"),
            # hr_db breaches twice: its FULL is old and its LOG was never taken (no row at all).
            _backup_metric_result(db_name="hr_db", backup_type="FULL", age_hours=300.0, finish_date="2026-05-15T16:00:00"),
        ],
    )
    policy = SlaPolicy(
        policy_id="ALL_BACKUP_RPO_24H",
        name="Backup RPO compliance",
        policy_model="backup_rpo",
        comparison_operator="<=",
        target_value=0.0,
        window_hours=24,
        target_ids=("ACME-192-0-2-10/sqlserver/app_db",),
        metric_codes=("BACKUP_LAST_RESULT",),
    )

    summary = validate_sla_policies(
        sqlite_path=tmp_path / "dbabrain.sqlite",
        policies=[policy],
        window_end="2026-05-28T04:00:00Z",
        data_dir=data_dir,
    )

    result = summary.results[0]
    assert result.status == "FAILED"
    assert (result.total_count, result.good_count, result.bad_count) == (2, 1, 1)
    assert result.actual_value == 2.0
    assert "hr_db FULL" in result.reason and "hr_db LOG: required and never backed up" in result.reason


def test_a_data_backup_past_its_objective_is_a_breach_though_full_alone_is_within_its_own(tmp_path):
    # FULL is allowed 240 h because a weekly FULL is a normal plan; the data backup - the newest of
    # FULL or DIFF - is held to 48 h. The SLA read the types only until 2026-10-19, so a database
    # with a 96 h FULL and no DIFF passed the objective the policy exists for.
    data_dir = _inventory(tmp_path, ("ACME-192-0-2-10", "sqlserver"))
    _write_backup_policy(
        data_dir,
        {
            "defaults": {
                "data_backup": {"of_types": ["FULL", "DIFF"], "required": True, "warn_hours": 30, "critical_hours": 48},
                "types": {"FULL": {"required": True, "warn_hours": 192, "critical_hours": 240}},
            }
        },
    )
    store = MetricStore(tmp_path / "dbabrain.sqlite")
    store.insert_results(run_id=metric_run(store, 1), results=[
        _backup_metric_result(backup_type="FULL", age_hours=96.0, finish_date="2026-05-24T04:00:00"),
    ])
    policy = SlaPolicy(
        policy_id="ALL_BACKUP_RPO_24H",
        name="Backup RPO compliance",
        policy_model="backup_rpo",
        comparison_operator="<=",
        target_value=0.0,
        window_hours=24,
        target_ids=("ACME-192-0-2-10/sqlserver/app_db",),
        metric_codes=("BACKUP_LAST_RESULT",),
    )

    result = validate_sla_policies(
        sqlite_path=tmp_path / "dbabrain.sqlite", policies=[policy],
        window_end="2026-05-28T04:00:00Z", data_dir=data_dir,
    ).results[0]

    assert result.status == "FAILED"
    assert "app_db data backup (FULL or DIFF)" in result.reason and "limit 48" in result.reason
    assert (result.total_count, result.good_count, result.bad_count) == (1, 0, 1)


def test_a_backup_older_than_the_warning_threshold_only_is_at_risk(tmp_path):
    data_dir = _inventory(tmp_path, ("ACME-192-0-2-10", "sqlserver"))
    _write_backup_policy(
        data_dir,
        {
            "defaults": {
                "types": {
                    "FULL": {"required": True, "warn_hours": 24, "critical_hours": 48},
                }
            }
        },
    )

    store = MetricStore(tmp_path / "dbabrain.sqlite")
    # FULL age 30h is between warn_hours (24) and critical_hours (48) -> warning only.
    store.insert_results(
        run_id=metric_run(store, 1),
        results=[
            _backup_metric_result(backup_type="FULL", recovery_model="SIMPLE", age_hours=30.0, finish_date="2026-05-26T22:00:00"),
        ],
    )

    policy = SlaPolicy(
        policy_id="ALL_BACKUP_RPO_24H",
        name="Backup RPO compliance",
        policy_model="backup_rpo",
        comparison_operator="<=",
        target_value=0.0,
        window_hours=24,
        target_ids=("ACME-192-0-2-10/sqlserver/app_db",),
        metric_codes=("BACKUP_LAST_RESULT",),
    )

    summary = validate_sla_policies(
        sqlite_path=tmp_path / "dbabrain.sqlite",
        policies=[policy],
        window_end="2026-05-28T04:00:00Z",
        data_dir=data_dir,
    )

    assert summary.status == "PASSED"
    result = summary.results[0]
    assert result.status == "AT_RISK"
    assert result.actual_value == 0.0
    assert result.compliant is True
    assert "warn limit 24" in result.reason


def test_an_absent_or_unconfigured_backup_policy_file_is_not_passed(tmp_path):
    data_dir = _inventory(tmp_path, ("ACME-192-0-2-10", "sqlserver"))
    # No backup_policy.json is written to data_dir.

    store = MetricStore(tmp_path / "dbabrain.sqlite")
    store.insert_results(
        run_id=metric_run(store, 1),
        results=[
            _backup_metric_result(backup_type="FULL", age_hours=5.0),
        ],
    )

    policy = SlaPolicy(
        policy_id="ALL_BACKUP_RPO_24H",
        name="Backup RPO compliance",
        policy_model="backup_rpo",
        comparison_operator="<=",
        target_value=0.0,
        window_hours=24,
        target_ids=("ACME-192-0-2-10/sqlserver/app_db",),
        metric_codes=("BACKUP_LAST_RESULT",),
        required=True,
    )

    summary = validate_sla_policies(
        sqlite_path=tmp_path / "dbabrain.sqlite",
        policies=[policy],
        window_end="2026-05-28T04:00:00Z",
        data_dir=data_dir,
    )

    assert summary.status == "FAILED"
    result = summary.results[0]
    assert result.status == "NOT_CONFIGURED"
    assert result.status != "PASSED"
    assert "no backup policy configured" in result.reason


def test_a_restore_drill_older_than_the_drill_policy_is_a_breach(tmp_path):
    data_dir = _inventory(tmp_path, ("ACME-192-0-2-10", "sqlserver"))
    _write_restore_drill_policy(data_dir, max_age_hours=168)

    _drilled(tmp_path, ("2026-05-18T04:00:00Z", "2026-05-18T04:02:00Z", "done"))

    policy = SlaPolicy(
        policy_id="RESTORE_DRILL_RTO_30D",
        name="Restore drill RTO compliance",
        policy_model="restore_drill",
        comparison_operator="<=",
        target_value=0.0,
        window_hours=720,
        rto_target_seconds=7200,
    )

    summary = validate_sla_policies(
        sqlite_path=tmp_path / "dbabrain.sqlite",
        policies=[policy],
        window_end="2026-05-28T04:00:00Z",
        data_dir=data_dir,
    )

    assert summary.status == "FAILED"
    result = summary.results[0]
    assert result.status == "FAILED"
    assert result.actual_value == 1.0
    assert result.reason == "ACME-192-0-2-10 / app_db: last restored 10d ago; one is asked every 7d"


def test_a_newer_failed_restore_attempt_outranks_an_older_success(tmp_path):
    data_dir = _inventory(tmp_path, ("ACME-192-0-2-10", "sqlserver"))
    _write_restore_drill_policy(data_dir, max_age_hours=168)

    _drilled(tmp_path, ("2026-05-26T04:00:00Z", "2026-05-26T04:02:00Z", "done"),
             ("2026-05-27T04:00:00Z", "2026-05-27T04:05:00Z", "error"))

    policy = SlaPolicy(
        policy_id="RESTORE_DRILL_RTO_30D",
        name="Restore drill RTO compliance",
        policy_model="restore_drill",
        comparison_operator="<=",
        target_value=0.0,
        window_hours=720,
        rto_target_seconds=7200,
    )

    summary = validate_sla_policies(
        sqlite_path=tmp_path / "dbabrain.sqlite",
        policies=[policy],
        window_end="2026-05-28T04:00:00Z",
        data_dir=data_dir,
    )

    assert summary.status == "FAILED"
    result = summary.results[0]
    assert result.status == "FAILED"
    assert result.actual_value == 1.0
    assert "the last restore failed" in result.reason and "no space left" in result.reason


def test_a_database_never_restored_is_a_breach_and_a_server_switched_off_is_not_asked(tmp_path):
    """2.7.0.44: a database no drill was tried of was in no count at all, so an estate that drilled one database of ten
    passed on the one; and the runs of a server switched off months ago stood in the list for ever."""
    data_dir = _inventory(tmp_path, ("ACME-192-0-2-10", "sqlserver"))
    _write_restore_drill_policy(data_dir)
    _drilled(tmp_path, ("2026-05-27T16:00:00Z", "2026-05-27T16:10:00Z", "done"))
    _drilled(tmp_path, database="untried_db")
    _drilled(tmp_path, ("2026-01-01T00:00:00Z", "2026-01-01T00:10:00Z", "error"), server="GONE-192-0-2-99")
    policy = SlaPolicy(policy_id="RESTORE_DRILL_RTO_30D", name="Restore drill", policy_model="restore_drill",
                       comparison_operator="<=", target_value=0.0, window_hours=720, rto_target_seconds=7200)
    [result] = validate_sla_policies(sqlite_path=tmp_path / "dbabrain.sqlite", policies=[policy],
                                     window_end="2026-05-28T04:00:00Z", data_dir=data_dir).results
    assert (result.status, result.good_count, result.bad_count, result.total_count) == ("FAILED", 1, 1, 2)
    assert result.reason == "ACME-192-0-2-10 / untried_db: never restored: no drill of it has run"


def test_a_successful_restore_drill_slower_than_rto_target_seconds_is_a_breach(tmp_path):
    data_dir = _inventory(tmp_path, ("ACME-192-0-2-10", "sqlserver"))
    _write_restore_drill_policy(data_dir, max_age_hours=168)

    _drilled(tmp_path, ("2026-05-27T16:00:00Z", "2026-05-27T18:21:40Z", "done"))

    policy = SlaPolicy(
        policy_id="RESTORE_DRILL_RTO_30D",
        name="Restore drill RTO compliance",
        policy_model="restore_drill",
        comparison_operator="<=",
        target_value=0.0,
        window_hours=720,
        rto_target_seconds=7200,
    )

    summary = validate_sla_policies(
        sqlite_path=tmp_path / "dbabrain.sqlite",
        policies=[policy],
        window_end="2026-05-28T04:00:00Z",
        data_dir=data_dir,
    )

    assert summary.status == "FAILED"
    result = summary.results[0]
    assert result.status == "FAILED"
    assert result.actual_value == 1.0
    assert "in 8,500s, which exceeds target 7200s" in result.reason


def test_a_restore_drill_policy_without_rto_target_seconds_is_refused():
    with pytest.raises(ValueError, match="requires rto_target_seconds"):
        parse_sla_policy(
            {
                "policy_id": "RESTORE_DRILL_RTO_30D",
                "policy_model": "restore_drill",
                "window_hours": 720,
                "comparison_operator": "<=",
                "target_value": 0,
            }
        )


def test_the_existing_three_policy_models_behave_identically_to_their_established_semantics(tmp_path):
    data_dir = _inventory(tmp_path, ("ACME-192-0-2-10", "sqlserver"))
    store = MetricStore(tmp_path / "dbabrain.sqlite")
    store.insert_results(
        run_id=metric_run(store, 1),
        results=[
            MetricResult(
                target_id="ACME-192-0-2-10/sqlserver/app_db",
                server_id="ACME-192-0-2-10",
                ip="192.0.2.10",
                db_type="sqlserver",
                db_name="app_db",
                metric_code="INSTANCE_STATUS",
                metric_item="service",
                metric_value="1",
                metric_unit="",
                status="OK",
                importance=5,
                message=None,
                collected_at="2026-05-28T01:00:00Z",
            ),
            MetricResult(
                target_id="ACME-192-0-2-10/sqlserver/app_db",
                server_id="ACME-192-0-2-10",
                ip="192.0.2.10",
                db_type="sqlserver",
                db_name="app_db",
                metric_code="INSTANCE_STATUS",
                metric_item="service",
                metric_value="1",
                metric_unit="",
                status="ERROR",
                importance=5,
                message=None,
                collected_at="2026-05-28T02:00:00Z",
            ),
            MetricResult(
                target_id="ACME-192-0-2-10/sqlserver/app_db",
                server_id="ACME-192-0-2-10",
                ip="192.0.2.10",
                db_type="sqlserver",
                db_name="app_db",
                metric_code="INDEX_FRAGMENTATION",
                metric_item="tbl_orders.idx_orders_date",
                metric_value="45",
                metric_unit="percent",
                status="WARNING",
                importance=5,
                message=None,
                collected_at="2026-05-28T03:00:00Z",
            ),
        ],
    )

    # 1. time_slo: 1 of 2 INSTANCE_STATUS good -> 50%
    time_policy = SlaPolicy(
        policy_id="TIME_AVAILABILITY",
        name="Availability SLO",
        policy_model="time_slo",
        target_ids=("ACME-192-0-2-10/sqlserver/app_db",),
        metric_codes=("INSTANCE_STATUS",),
        objective_percent=99.0,
        window_hours=24,
    )
    # 2. current_state: latest cycle of INSTANCE_STATUS is ERROR -> not compliant (0.0)
    state_policy = SlaPolicy(
        policy_id="CURRENT_SERVICE_STATE",
        name="Current state SLO",
        policy_model="current_state",
        target_ids=("ACME-192-0-2-10/sqlserver/app_db",),
        metric_codes=("INSTANCE_STATUS",),
        objective_percent=99.0,
        window_hours=24,
    )
    # 3. finding_inventory: counts distinct bad items in latest cycle (1 fragmented index)
    inventory_policy = SlaPolicy(
        policy_id="INDEX_FRAGMENTATION_BACKLOG",
        name="Index backlog SLO",
        policy_model="finding_inventory",
        target_ids=("ACME-192-0-2-10/sqlserver/app_db",),
        metric_codes=("INDEX_FRAGMENTATION",),
        comparison_operator="<=",
        target_value=0.0,
        window_hours=24,
    )

    summary = validate_sla_policies(
        sqlite_path=tmp_path / "dbabrain.sqlite",
        policies=[time_policy, state_policy, inventory_policy],
        window_end="2026-05-28T04:00:00Z",
        data_dir=data_dir,
    )

    results = {r.policy_id: r for r in summary.results}

    assert results["TIME_AVAILABILITY"].actual_percent == 50.0
    assert results["TIME_AVAILABILITY"].status == "FAILED"

    assert results["CURRENT_SERVICE_STATE"].actual_value == 0.0
    assert results["CURRENT_SERVICE_STATE"].status == "FAILED"

    assert results["INDEX_FRAGMENTATION_BACKLOG"].actual_value == 1.0
    assert results["INDEX_FRAGMENTATION_BACKLOG"].status == "FAILED"


def test_a_backup_result_says_how_far_back_a_restore_reaches(tmp_path):
    """The policy judges how old the newest backup is; the catalog knows how far back the kept
    files reach, and the result carries it beside the verdict (1.233)."""
    from dbabrain.db.backup_catalog import BackupCatalogStore
    from dbabrain.sla import publish

    data_dir = _inventory(tmp_path, ("ACME-192-0-2-10", "sqlserver"))
    _write_backup_policy(data_dir, {"defaults": {"types": {
        "FULL": {"required": True, "warn_hours": 24, "critical_hours": 48}}}})
    store = MetricStore(tmp_path / "dbabrain.sqlite")
    store.insert_results(run_id=metric_run(store, 1), results=[_backup_metric_result(backup_type="FULL", age_hours=10.0)])
    catalog = BackupCatalogStore(tmp_path / "dbabrain.sqlite")
    catalog.start_backup_run(backup_id="APP_FULL", server_id="ACME-192-0-2-10", engine="sqlserver",
                             retention_json=json.dumps({"FULL": 604800}), pitr_reach_seconds=604800)
    catalog.start_backup_run(backup_id="OTHER_HOST", server_id="ACME-192-0-2-99", engine="sqlserver",
                             retention_json=json.dumps(86400), pitr_reach_seconds=86400)

    policy = SlaPolicy(policy_id="ALL_BACKUP_RPO_24H", name="Backup RPO compliance", policy_model="backup_rpo",
                       comparison_operator="<=", target_value=0.0, window_hours=24,
                       target_ids=("ACME-192-0-2-10/sqlserver/app_db",), metric_codes=("BACKUP_LAST_RESULT",))
    (result,) = validate_sla_policies(sqlite_path=tmp_path / "dbabrain.sqlite", policies=[policy],
                                      window_end="2026-05-28T04:00:00Z", data_dir=data_dir).results

    assert result.status == "PASSED"
    assert result.recovery_reach.startswith("APP_FULL: ")
    assert "OTHER_HOST" not in result.recovery_reach   # another server's entry is not this one's
    assert "point-in-time reach APP_FULL" in publish._cell_title(result)


def test_a_backup_result_without_a_catalog_carries_no_reach(tmp_path):
    data_dir = _inventory(tmp_path, ("ACME-192-0-2-10", "sqlserver"))
    _write_backup_policy(data_dir, {"defaults": {"types": {
        "FULL": {"required": True, "warn_hours": 24, "critical_hours": 48}}}})
    MetricStore(tmp_path / "dbabrain.sqlite").insert_results(
        run_id=metric_run(MetricStore(tmp_path / "dbabrain.sqlite"), 1), results=[_backup_metric_result(backup_type="FULL", age_hours=10.0)])
    policy = SlaPolicy(policy_id="ALL_BACKUP_RPO_24H", name="Backup RPO compliance", policy_model="backup_rpo",
                       comparison_operator="<=", target_value=0.0, window_hours=24,
                       target_ids=("ACME-192-0-2-10/sqlserver/app_db",), metric_codes=("BACKUP_LAST_RESULT",))
    (result,) = validate_sla_policies(sqlite_path=tmp_path / "dbabrain.sqlite", policies=[policy],
                                      window_end="2026-05-28T04:00:00Z", data_dir=data_dir).results
    assert result.status == "PASSED" and result.recovery_reach == ""
