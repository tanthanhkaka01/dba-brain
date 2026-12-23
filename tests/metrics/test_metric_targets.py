import json

import pytest
from conftest import whole

from dbabrain.metrics.models import MetricTarget
from dbabrain.metrics.targets import load_metric_targets, resolve_metric_target


def metric_target(target_id, ip):
    return MetricTarget(
        target_id=target_id,
        server_id=target_id.split("/", 1)[0],
        ip=ip,
        db_type="sqlserver",
        db_name=target_id.rsplit("/", 1)[-1],
        credential_name="test",
    )


def test_resolve_metric_target_by_ip(monkeypatch):
    target = metric_target("server/sqlserver/db", "192.0.2.115")
    monkeypatch.setattr("dbabrain.metrics.targets.load_metric_targets", lambda **_: [target])

    resolved = resolve_metric_target(target_ip="192.0.2.115")

    assert resolved.target_id == "server/sqlserver/db"


def test_resolve_metric_target_by_ip_reports_no_match(monkeypatch):
    monkeypatch.setattr("dbabrain.metrics.targets.load_metric_targets", lambda **_: [])

    with pytest.raises(ValueError, match="No matching metrics target found.*target_ip=192.0.2.115"):
        resolve_metric_target(target_ip="192.0.2.115")


def test_resolve_metric_target_by_ip_reports_ambiguity(monkeypatch):
    targets = [
        metric_target("server-a/sqlserver/db", "192.0.2.115"),
        metric_target("server-b/sqlserver/db", "192.0.2.115"),
    ]
    monkeypatch.setattr("dbabrain.metrics.targets.load_metric_targets", lambda **_: targets)

    with pytest.raises(ValueError, match="Ambiguous metrics target.*server-a/sqlserver/db.*server-b/sqlserver/db"):
        resolve_metric_target(target_ip="192.0.2.115")


def test_resolve_metric_target_accepts_target_id_guard(monkeypatch):
    targets = [
        metric_target("server-a/sqlserver/db", "192.0.2.115"),
        metric_target("server-b/sqlserver/db", "192.0.2.115"),
    ]
    monkeypatch.setattr("dbabrain.metrics.targets.load_metric_targets", lambda **_: targets)

    resolved = resolve_metric_target(target_ip="192.0.2.115", target_id="server-b/sqlserver/db")

    assert resolved.target_id == "server-b/sqlserver/db"


def _write_instances(data_dir, *records):
    """The inventory, each record whole (P4): the reader leaves out one that breaks its model, so a test states
    only what it is about and ``whole`` completes the rest from the shipped example."""
    (data_dir / "db_instances.json").write_text(
        json.dumps({"db_instances": [whole("db_instance", record) for record in records]}), encoding="utf-8")


def test_load_metric_targets_skips_metrics_disabled_target(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _write_instances(
        data_dir,
        {"server_id": "ACME-192-0-2-115", "site": "ACME", "ip": "192.0.2.115", "db_type": "sqlserver",
         "service_name": "ERP", "active": True, "metrics": {"enabled": False}},
        {"server_id": "ACME-192-0-2-116", "site": "ACME", "ip": "192.0.2.116", "db_type": "sqlserver",
         "service_name": "ERP2", "active": True},
    )
    monkeypatch.setattr("dbabrain.metrics.targets.load_database_inventory", lambda *_args, **_kwargs: [])
    monkeypatch.setattr("dbabrain.metrics.targets.load_credentials_file", lambda *_args, **_kwargs: [])

    targets = load_metric_targets(data_dir=data_dir)

    assert [target.ip for target in targets] == ["192.0.2.116"]


def test_load_metric_targets_reads_the_stated_platform_and_loads_local_cmd_access(tmp_path, monkeypatch):
    """The platform is the record's own. It was inferred from `os` until 0.27.0; a record reaching
    its host without one is now refused there (rules R50 - its own test file)."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _write_instances(
        data_dir,
        {"server_id": "ACME-192-0-2-115", "site": "ACME", "ip": "192.0.2.115", "db_type": "sqlserver", "port": 1433,
         "service_name": "ERP", "os": "Windows Server 2019 Datacenter", "platform": "windows", "active": True,
         "metrics": {"enabled": True},
         "cmd_access": {"enabled": True, "method": "local", "shell": "powershell"}},
    )
    monkeypatch.setattr("dbabrain.metrics.targets.load_database_inventory", lambda *_args, **_kwargs: [])
    monkeypatch.setattr("dbabrain.metrics.targets.load_credentials_file", lambda *_args, **_kwargs: [])
    monkeypatch.setattr("dbabrain.metrics.targets.load_remote_credentials_file", lambda *_args, **_kwargs: [])

    targets = load_metric_targets(data_dir=data_dir)

    assert targets[0].platform == "windows"
    assert targets[0].cmd_access["method"] == "local"


def test_load_metric_targets_rejects_unknown_cmd_access_method(tmp_path, monkeypatch, capsys):
    """A method the model does not declare: since P4 the record is left out at the reader and said on
    stderr - it never reaches the scan, so it cannot take the scan down either."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _write_instances(
        data_dir,
        {"server_id": "ACME-192-0-2-115", "site": "ACME", "ip": "192.0.2.115", "db_type": "sqlserver",
         "service_name": "ERP", "platform": "windows", "active": True, "metrics": {"enabled": True},
         "cmd_access": {"enabled": True, "method": "telnet", "shell": "powershell"}},
    )
    monkeypatch.setattr("dbabrain.metrics.targets.load_database_inventory", lambda *_args, **_kwargs: [])
    monkeypatch.setattr("dbabrain.metrics.targets.load_credentials_file", lambda *_args, **_kwargs: [])
    monkeypatch.setattr("dbabrain.metrics.targets.load_remote_credentials_file", lambda *_args, **_kwargs: [])

    targets = load_metric_targets(data_dir=data_dir)

    assert targets == []
    assert "db_instances[0] (ACME-192-0-2-115) is left out - it breaks cmd_access: method" in capsys.readouterr().err


def test_a_broken_cmd_access_does_not_take_the_other_targets_down(tmp_path, monkeypatch):
    """The property that matters: one bad entry costs one target, never the scan.

    The bad block is one its model keeps and the host still cannot be reached by - it names a login no
    remote_credentials entry holds. Raising there aborted `load_metric_targets`, and with it every metric on
    every target (database ones included); seen 2026-08-01 when a host was moved off method=local before it
    had an SSH credential."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _write_instances(
        data_dir,
        {"server_id": "ACME-10-0-0-1", "site": "ACME", "ip": "10.0.0.1", "db_type": "sqlserver",
         "service_name": "BAD", "platform": "windows", "active": True, "metrics": {"enabled": True},
         "cmd_access": {"enabled": True, "method": "winrm", "credential_name": "nobody_has_this",
                        "shell": "powershell"}},
        {"server_id": "ACME-10-0-0-2", "site": "ACME", "ip": "10.0.0.2", "db_type": "sqlserver",
         "service_name": "GOOD", "platform": "windows", "active": True, "metrics": {"enabled": True},
         "cmd_access": {"enabled": True, "method": "local", "shell": "powershell"}},
    )
    monkeypatch.setattr("dbabrain.metrics.targets.load_database_inventory", lambda *_a, **_k: [])
    monkeypatch.setattr("dbabrain.metrics.targets.load_credentials_file", lambda *_a, **_k: [])
    monkeypatch.setattr("dbabrain.metrics.targets.load_remote_credentials_file", lambda *_a, **_k: [])

    targets = load_metric_targets(data_dir=data_dir)

    by_service = {t.service_name: t for t in targets}
    assert set(by_service) == {"BAD", "GOOD"}
    assert "nobody_has_this" in by_service["BAD"].cmd_access.get("error")
    assert not by_service["GOOD"].cmd_access.get("error")


def test_load_metric_targets_rejects_unknown_platform(tmp_path, monkeypatch, capsys):
    """A platform the model does not declare: since P4 the record is left out at the reader and said on
    stderr, rather than raised from the scan."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _write_instances(
        data_dir,
        {"server_id": "ACME-192-0-2-115", "site": "ACME", "ip": "192.0.2.115", "db_type": "sqlserver",
         "service_name": "ERP", "platform": "aix", "active": True, "metrics": {"enabled": True}},
    )
    monkeypatch.setattr("dbabrain.metrics.targets.load_database_inventory", lambda *_args, **_kwargs: [])
    monkeypatch.setattr("dbabrain.metrics.targets.load_credentials_file", lambda *_args, **_kwargs: [])

    assert load_metric_targets(data_dir=data_dir) == []
    assert "platform: Input should be 'windows', 'linux' or ''; got 'aix'" in capsys.readouterr().err


def test_load_metric_targets_resolves_remote_cmd_credential(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _write_instances(
        data_dir,
        {"server_id": "ACME-192-0-2-108", "site": "ACME", "ip": "192.0.2.108", "db_type": "sqlserver",
         "service_name": "DW", "platform": "windows", "active": True, "metrics": {"enabled": True},
         "cmd_access": {"enabled": True, "method": "winrm", "host": "192.0.2.108",
                        "credential_name": "remote_2.108_admin", "shell": "powershell"}},
    )
    monkeypatch.setattr("dbabrain.metrics.targets.load_database_inventory", lambda *_args, **_kwargs: [])
    monkeypatch.setattr("dbabrain.metrics.targets.load_credentials_file", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        "dbabrain.metrics.targets.load_remote_credentials_file",
        lambda *_args, **_kwargs: [
            {
                "server_id": "ACME-192-0-2-108",
                "host": "192.0.2.108",
                "credentials": [
                    {
                        "credential_name": "remote_2.108_admin",
                        "username": "admin",
                        "password_ref": "REMOTE_2_108_ADMIN",
                    }
                ],
            }
        ],
    )

    targets = load_metric_targets(data_dir=data_dir)

    assert targets[0].cmd_credential["username"] == "admin"
    assert targets[0].cmd_credential["password_ref"] == "REMOTE_2_108_ADMIN"
    assert targets[0].cmd_access["port"] == 5985
    assert targets[0].cmd_access["ssl"] is False


def test_load_metric_targets_preserves_report_policy_disabled_metric_codes(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _write_instances(
        data_dir,
        {"server_id": "ACME-192-0-2-108", "site": "ACME", "ip": "192.0.2.108", "db_type": "sqlserver",
         "service_name": "DW", "platform": "windows", "active": True, "metrics": {"enabled": True},
         "report_policy": {"enabled": True, "severity_overrides": {},
                           "disabled_metric_codes": ["OS_CPU_USAGE", "OS_DISK_USAGE"],
                           "disabled_event_codes": [], "disabled_report_events": []}},
    )
    monkeypatch.setattr("dbabrain.metrics.targets.load_database_inventory", lambda *_args, **_kwargs: [])
    monkeypatch.setattr("dbabrain.metrics.targets.load_credentials_file", lambda *_args, **_kwargs: [])

    targets = load_metric_targets(data_dir=data_dir)

    assert targets[0].report_policy["disabled_metric_codes"] == ["OS_CPU_USAGE", "OS_DISK_USAGE"]


def test_target_id_takes_the_inventorys_server_id(monkeypatch):
    """G-22 (2.1): `--target-id ACME-192-0-2-197` matched no target while `--target-ip 192.0.2.197` did -
    only `<server_id>/<engine>/<service>` was read. The server_id is what the operator has in hand."""
    targets = [metric_target("ACME-192-0-2-115/sqlserver/APP", "192.0.2.115"),
               metric_target("ACME-192-0-2-116/sqlserver/APP", "192.0.2.116")]
    monkeypatch.setattr("dbabrain.metrics.targets.load_metric_targets", lambda **_: targets)

    for asked in ("ACME-192-0-2-116", "acme-192-0-2-116", "ACME-192-0-2-116/sqlserver/APP"):
        assert resolve_metric_target(target_id=asked).target_id == "ACME-192-0-2-116/sqlserver/APP"
    with pytest.raises(ValueError, match="No matching"):
        resolve_metric_target(target_id="ACME-192-0-2")
