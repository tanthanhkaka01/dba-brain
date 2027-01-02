import json
import sys
import types
from pathlib import Path

import pytest

from dbabrain.lib import severity_map
from dbabrain.lib.config import DbaBrainConfig
from dbabrain.metrics.collector import (
    CommandExecution,
    _collect_one_metric,
    _metric_enabled_for_target,
    _resolve_metric_file_path,
    collect_metrics,
)
from conftest import answer_metric_items, shipped_config
from dbabrain.metrics.definitions import DEFAULT_SQL_DIR, load_metric_definitions
from dbabrain.metrics.models import MetricDefinition, MetricTarget, MetricVariant
from tests.common.test_common_remote_exec import FakeChannel


def _target(db_type="sqlserver", *, platform="windows", method="local"):
    return MetricTarget(
        target_id=f"server/{db_type}/db",
        server_id="server",
        ip="127.0.0.1",
        db_type=db_type,
        db_name="db",
        credential_name="test",
        platform=platform,
        cmd_access={"enabled": True, "method": method, "host": "127.0.0.1", "shell": "powershell" if platform == "windows" else "bash"},
        cmd_credential={"credential_name": "remote", "username": "user", "password_ref": "PASS"},
    )


def _sql_target():
    import dataclasses

    return dataclasses.replace(_target(), credential={"username": "monitor", "password": "pw"})


def test_a_metric_kept_out_of_the_reports_is_still_collected():
    # report_policy.disabled_metric_codes silences a metric's alerts on one target. It stopped the
    # collection too until 0.31.0, and one server's OS metrics, listed for a reason long gone, never
    # reached the store - its CPU tile could not name a socket (0.31.0 sheet 1.189).
    target = _target()
    target.report_policy["disabled_metric_codes"] = ["os_cpu_usage"]

    assert _metric_enabled_for_target(_definition(metric_code="OS_CPU_USAGE"), target)
    assert _metric_enabled_for_target(_definition(metric_code="OS_MEMORY_USAGE"), target)


def test_metric_overrides_still_disable_collection():
    target = _target()
    target.metrics_config["metric_overrides"] = {"OS_CPU_USAGE": {"enabled": False}}

    assert not _metric_enabled_for_target(_definition(metric_code="OS_CPU_USAGE"), target)


def _remap(target, *, metric_code="BACKUP_AGE", metric_item=None, status="CRITICAL"):
    """The level a row is told at - the map's resolution, read where alerts are decided since 2.4.0.3."""
    return severity_map.alert_level(target.metrics_config, metric_code, metric_item, status)


def test_severity_map_metric_level_remaps_only_matching_status():
    target = _target()
    target.metrics_config["metric_overrides"] = {"BACKUP_AGE": {"severity_map": {"CRITICAL": "WARNING"}}}

    assert _remap(target, status="CRITICAL") == "WARNING"
    # A status not present in the map is left untouched.
    assert _remap(target, status="WARNING") == "WARNING"
    assert _remap(target, status="OK") == "OK"


def test_severity_map_item_level_wins_over_metric_level():
    target = _target()
    target.metrics_config["metric_overrides"] = {
        "BACKUP_AGE": {
            "severity_map": {"CRITICAL": "WARNING"},
            "metric_item_overrides": {
                "Export": {"severity_map": {"CRITICAL": "LOGGING", "WARNING": "LOGGING"}},
            },
        }
    }

    # Item with its own map fully suppresses to LOGGING.
    assert _remap(target, metric_item="Export", status="CRITICAL") == "LOGGING"
    assert _remap(target, metric_item="Export", status="WARNING") == "LOGGING"
    # Any other item falls back to the metric-level map.
    assert _remap(target, metric_item="OtherDb", status="CRITICAL") == "WARNING"


def test_severity_map_absent_is_passthrough():
    target = _target()
    target.metrics_config["metric_overrides"] = {"BACKUP_AGE": {"metric_item_overrides": {}}}

    assert _remap(target, status="CRITICAL") == "CRITICAL"


def test_target_level_severity_map_applies_to_every_metric():
    # A mounted Data Guard standby fails every SQL metric with the same ORA-01033; the map is
    # declared once on the target instead of under each of the 39 Oracle metric codes.
    target = _target(db_type="oracle")
    target.metrics_config["severity_map"] = {"WARNING": "LOGGING", "CRITICAL": "LOGGING"}

    assert _remap(target, metric_code="INSTANCE_STATUS", status="WARNING") == "LOGGING"
    assert _remap(target, metric_code="PERFORMANCE_WAIT_STATS", status="CRITICAL") == "LOGGING"
    # A metric code with no override entry of its own is still covered.
    assert _remap(target, metric_code="SOME_METRIC_ADDED_LATER", status="WARNING") == "LOGGING"
    # Statuses outside the map are untouched.
    assert _remap(target, metric_code="INSTANCE_STATUS", status="OK") == "OK"


def test_metric_level_severity_map_wins_over_target_level():
    target = _target(db_type="oracle")
    target.metrics_config["severity_map"] = {"CRITICAL": "LOGGING"}
    target.metrics_config["metric_overrides"] = {"BACKUP_AGE": {"severity_map": {"CRITICAL": "WARNING"}}}

    # The metric-level entry overrides the target default for this code only.
    assert _remap(target, metric_code="BACKUP_AGE", status="CRITICAL") == "WARNING"
    assert _remap(target, metric_code="INSTANCE_STATUS", status="CRITICAL") == "LOGGING"


def test_collect_metrics_runs_a_metric_kept_out_of_the_reports(tmp_path, monkeypatch):
    target = _target()
    target.report_policy["disabled_metric_codes"] = ["OS_CPU_USAGE"]
    executed = []

    def fake_collect_metric_batch(*, target, planned, secrets):
        executed.extend(metric.metric_code for metric, _importance in planned)
        return [[] for _ in planned]

    monkeypatch.setattr(
        "dbabrain.metrics.collector.load_metric_definitions",
        lambda *_, **__: [_definition(metric_code="OS_CPU_USAGE"), _definition(metric_code="OS_MEMORY_USAGE")],
    )
    monkeypatch.setattr("dbabrain.metrics.collector.load_metric_importance_overrides", lambda *_, **__: [])
    monkeypatch.setattr("dbabrain.metrics.collector.load_metric_targets", lambda **_: [target])
    monkeypatch.setattr("dbabrain.metrics.collector.data_sources.load_secret_text", lambda *_, **__: {})
    monkeypatch.setattr("dbabrain.metrics.collector._collect_metric_batch", fake_collect_metric_batch)
    # The catalogue is read twice on this path: once for the definitions, which this test supplies,
    # and once by `load_max_parallel_servers`, which takes its own default path. Redirecting only
    # the first left the second reading the repository's real `data/` — so on a checkout without
    # it the test failed on a missing file rather than on the thing it is about.
    monkeypatch.setattr("dbabrain.metrics.collector.load_max_parallel_servers", lambda *_, **__: 1)

    summary = collect_metrics(
        config=DbaBrainConfig(log_dir=tmp_path / "logs", runtime_dir=tmp_path / "runtime", sqlite_path=tmp_path / "runtime.sqlite"),
        dry_run=False,
        force=True,
    )

    assert executed == ["OS_CPU_USAGE", "OS_MEMORY_USAGE"]
    assert summary.disabled_count == 0
    assert "SKIP disabled" not in summary.message


def _definition(**overrides):
    values = {
        "metric_code": "INSTANCE_STATUS",
        "db_type": "sqlserver",
        "category": "availability",
        "default_importance": 5,
        "active": True,
        "collector_type": "sql",
        "default_timeout": 5,
    }
    values.update(overrides)
    return MetricDefinition(**values)


def _write_catalog(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_load_metric_definitions_reads_new_variants(tmp_path):
    sql_dir = tmp_path / "sql"
    sql_dir.mkdir()
    (sql_dir / "metric.sql").write_text("select 1", encoding="utf-8")
    catalog = tmp_path / "metric_definitions.json"
    _write_catalog(
        catalog,
        {
            "metrics": [
                {
                    "metric_code": "INSTANCE_STATUS",
                    "collector_type": "sql",
                    "db_type": "multi",
                    "category": "availability",
                    "default_importance": 5,
                    "active": True,
                    "variants": [
                        {
                            "name": "sqlserver_current",
                            "db_type": "sqlserver",
                            "file": "metric.sql",
                        }
                    ],
                }
            ]
        },
    )

    definitions = load_metric_definitions(catalog, sql_dir=sql_dir)

    assert definitions[0].collector_type == "sql"
    assert definitions[0].variants[0].file == "metric.sql"


def test_a_metric_still_stating_sql_variants_is_left_out(tmp_path, capsys):
    """``sql_variants`` was the older spelling of ``variants`` and was converted with a warning. Since P4 the
    catalog is read through its model, strict: a metric stating it is left out and said on stderr."""
    sql_dir = tmp_path / "sql"
    sql_dir.mkdir()
    (sql_dir / "metric.sql").write_text("select 1", encoding="utf-8")
    catalog = tmp_path / "metric_definitions.json"
    _write_catalog(
        catalog,
        {
            "metrics": [
                {
                    "metric_code": "INSTANCE_STATUS",
                    "db_type": "multi",
                    "category": "availability",
                    "default_importance": 5,
                    "active": True,
                    "sql_variants": [
                        {
                            "name": "sqlserver_current",
                            "db_type": "sqlserver",
                            "sql_file": "metric.sql",
                        }
                    ],
                }
            ]
        },
    )

    definitions = load_metric_definitions(catalog, sql_dir=sql_dir)

    assert [item.metric_code for item in definitions] == []
    assert "sql_variants: Extra inputs are not permitted" in capsys.readouterr().err


def test_unsupported_collector_type_rejected(tmp_path, capsys):
    """A collector type the model does not declare: since P4 the metric is left out, said on stderr, and the
    rest of the catalog loads."""
    sql_dir = tmp_path / "sql"
    sql_dir.mkdir()
    catalog = tmp_path / "metric_definitions.json"
    _write_catalog(
        catalog,
        {
            "metrics": [
                {
                    "metric_code": "BROKER_STATUS",
                    "collector_type": "dgmgrl",
                    "db_type": "oracle",
                    "category": "availability",
                    "default_importance": 5,
                    "active": True,
                    "variants": [{"name": "oracle", "db_type": "oracle", "file": "broker.sh"}],
                }
            ]
        },
    )

    assert load_metric_definitions(catalog, sql_dir=sql_dir) == []
    assert "metrics[0] is left out - it breaks metric_definition: collector_type" in capsys.readouterr().err


def test_extension_validation_by_collector_type(tmp_path):
    sql_dir = tmp_path / "sql"
    sql_dir.mkdir()
    (sql_dir / "metric.py").write_text("[]", encoding="utf-8")
    catalog = tmp_path / "metric_definitions.json"
    _write_catalog(
        catalog,
        {
            "metrics": [
                {
                    "metric_code": "INSTANCE_STATUS",
                    "collector_type": "sql",
                    "db_type": "sqlserver",
                    "category": "availability",
                    "default_importance": 5,
                    "active": True,
                    "variants": [{"name": "sqlserver", "db_type": "sqlserver", "file": "metric.py"}],
                }
            ]
        },
    )

    with pytest.raises(RuntimeError, match="extension"):
        load_metric_definitions(catalog, sql_dir=sql_dir)


def test_unsupported_variant_may_omit_file(tmp_path):
    sql_dir = tmp_path / "sql"
    sql_dir.mkdir()
    catalog = tmp_path / "metric_definitions.json"
    _write_catalog(
        catalog,
        {
            "metrics": [
                {
                    "metric_code": "BACKUP_AGE",
                    "collector_type": "sql",
                    "db_type": "multi",
                    "category": "backup",
                    "default_importance": 5,
                    "active": True,
                    "variants": [
                        {
                            "name": "oracle",
                            "db_type": "oracle",
                            "supported": False,
                            "unsupported_reason": "Not available.",
                        }
                    ],
                }
            ]
        },
    )

    definitions = load_metric_definitions(catalog, sql_dir=sql_dir)

    assert definitions[0].variants[0].supported is False
    assert definitions[0].variants[0].file == ""


def test_sql_collector_dispatch_and_result_validation(tmp_path, monkeypatch):
    sql_path = tmp_path / "metric.sql"
    sql_path.write_text("select 1", encoding="utf-8")
    metric = _definition(path=sql_path)
    sent = answer_metric_items(monkeypatch, lambda _item: {"rows": [{
        "metric_item": "server", "metric_value": "1", "metric_unit": "status", "status": "OK",
        "message": "Online."}]})

    results = _collect_one_metric(
        metric=metric,
        target=_sql_target(),
        importance=5,
        secrets={},
        collected_at="2026-06-08T00:00:00Z",
    )

    assert sent[0]["kind"] == "sql"
    assert "select 1" in sent[0]["sql"]
    assert results[0].metric_item == "server"


def test_sql_result_missing_required_field_fails(tmp_path, monkeypatch):
    sql_path = tmp_path / "metric.sql"
    sql_path.write_text("select 1", encoding="utf-8")
    metric = _definition(path=sql_path)
    answer_metric_items(monkeypatch, lambda _item: {"rows": [{"metric_item": "server", "metric_value": "1"}]})

    results = _collect_one_metric(
        metric=metric,
        target=_sql_target(),
        importance=5,
        secrets={},
        collected_at="2026-06-08T00:00:00Z",
    )

    assert results[0].status == "WARNING"
    assert "missing required field" in str(results[0].message)


def test_cmd_collector_dispatch_and_json_validation(tmp_path):
    script = tmp_path / "metric.py"
    script.write_text(
        "import json\n"
        "print(json.dumps([{'metric_item':'cluster_status','metric_value':'ONLINE','metric_unit':'status','status':'OK','message':'Online.'}]))\n",
        encoding="utf-8",
    )
    metric = _definition(collector_type="cmd", path=script, default_timeout=5)

    results = _collect_one_metric(
        metric=metric,
        target=_target(),
        importance=5,
        secrets={},
        collected_at="2026-06-08T00:00:00Z",
    )

    assert results[0].status == "OK"
    assert results[0].raw_stdout
    assert results[0].exit_code == 0


def test_cmd_invalid_json_failure(tmp_path):
    script = tmp_path / "metric.py"
    script.write_text("print('not json')\n", encoding="utf-8")
    metric = _definition(collector_type="cmd", path=script, default_timeout=5)

    results = _collect_one_metric(
        metric=metric,
        target=_target(),
        importance=5,
        secrets={},
        collected_at="2026-06-08T00:00:00Z",
    )

    assert results[0].status == "WARNING"
    assert "valid JSON" in str(results[0].message)
    assert results[0].raw_stdout.strip() == "not json"


def test_cmd_timeout_failure(tmp_path):
    script = tmp_path / "metric.py"
    script.write_text("import time\ntime.sleep(2)\n", encoding="utf-8")
    metric = _definition(collector_type="cmd", path=script, default_timeout=1)

    results = _collect_one_metric(
        metric=metric,
        target=_target(),
        importance=5,
        secrets={},
        collected_at="2026-06-08T00:00:00Z",
    )

    assert results[0].status == "WARNING"
    assert "timed out" in str(results[0].message)


def test_cmd_non_zero_exit_code_failure(tmp_path):
    script = tmp_path / "metric.py"
    script.write_text("import sys\nprint('[]')\nsys.exit(3)\n", encoding="utf-8")
    metric = _definition(collector_type="cmd", path=script, default_timeout=5)

    results = _collect_one_metric(
        metric=metric,
        target=_target(),
        importance=5,
        secrets={},
        collected_at="2026-06-08T00:00:00Z",
    )

    assert results[0].status == "WARNING"
    assert results[0].exit_code == 3


def test_cmd_required_field_validation(tmp_path):
    script = tmp_path / "metric.py"
    script.write_text(
        "import json\nprint(json.dumps([{'metric_item':'cluster_status'}]))\n",
        encoding="utf-8",
    )
    metric = _definition(collector_type="cmd", path=script, default_timeout=5)

    results = _collect_one_metric(
        metric=metric,
        target=_target(),
        importance=5,
        secrets={},
        collected_at="2026-06-08T00:00:00Z",
    )

    assert results[0].status == "WARNING"
    assert "missing required field" in str(results[0].message)


def test_cmd_runner_uses_local_python_for_py_files(tmp_path):
    script = tmp_path / "metric.py"
    script.write_text(
        "import json, sys\n"
        "print(json.dumps([{'metric_item':'python','metric_value':sys.executable,'metric_unit':'path','status':'OK','message':'Python runner.'}]))\n",
        encoding="utf-8",
    )
    metric = _definition(collector_type="cmd", path=script, default_timeout=5)

    results = _collect_one_metric(
        metric=metric,
        target=_target(),
        importance=5,
        secrets={},
        collected_at="2026-06-08T00:00:00Z",
    )

    assert results[0].metric_value == sys.executable


def test_cmd_metric_selects_variant_by_target_platform(tmp_path):
    windows_script = tmp_path / "windows.py"
    linux_script = tmp_path / "linux.py"
    windows_script.write_text(
        "import json\nprint(json.dumps([{'metric_item':'platform','metric_value':'windows','metric_unit':'status','status':'OK','message':'Windows.'}]))\n",
        encoding="utf-8",
    )
    linux_script.write_text(
        "import json\nprint(json.dumps([{'metric_item':'platform','metric_value':'linux','metric_unit':'status','status':'OK','message':'Linux.'}]))\n",
        encoding="utf-8",
    )
    metric = _definition(
        collector_type="cmd",
        variants=[
            MetricVariant(name="windows", db_type="multi", platform="windows", file="windows.py", path=windows_script),
            MetricVariant(name="linux", db_type="multi", platform="linux", file="linux.py", path=linux_script),
        ],
    )

    results = _collect_one_metric(
        metric=metric,
        target=_target(platform="linux"),
        importance=5,
        secrets={},
        collected_at="2026-06-08T00:00:00Z",
    )

    assert results[0].metric_value == "linux"


def test_cmd_ssh_execution_dispatch(tmp_path, monkeypatch):
    script = tmp_path / "metric.sh"
    script.write_text("echo []", encoding="utf-8")
    metric = _definition(collector_type="cmd", path=script)
    sent = answer_metric_items(monkeypatch, lambda _item: {
        "exit_code": 0, "stderr": "", "duration_seconds": 0.1,
        "stdout": '[{"metric_item": "ssh", "metric_value": "1", "metric_unit": "count", "status": "OK", "message": "SSH."}]'})

    results = _collect_one_metric(
        metric=metric,
        target=_target(platform="linux", method="ssh"),
        importance=5,
        secrets={"PASS": "secret"},
        collected_at="2026-06-08T00:00:00Z",
    )

    [item] = sent
    assert (item["kind"], item["shell"], item["script"]) == ("script", "bash", "echo []")
    assert item["credential"]["username"] == "user"
    assert results[0].metric_item == "ssh"


def test_cmd_winrm_execution_dispatch(tmp_path, monkeypatch):
    script = tmp_path / "metric.ps1"
    script.write_text("'[]'", encoding="utf-8")
    metric = _definition(collector_type="cmd", path=script)

    sent = answer_metric_items(monkeypatch, lambda _item: {
        "exit_code": 0, "stderr": "", "duration_seconds": 0.1,
        "stdout": '[{"metric_item": "winrm", "metric_value": "1", "metric_unit": "count", "status": "OK", "message": "WinRM."}]'})

    results = _collect_one_metric(
        metric=metric,
        target=_target(platform="windows", method="winrm"),
        importance=5,
        secrets={"PASS": "secret"},
        collected_at="2026-06-08T00:00:00Z",
    )

    assert sent[0]["shell"] == "powershell"
    assert results[0].metric_item == "winrm"


def test_winrm_execution_uses_cmd_access_port_and_ssl(tmp_path, monkeypatch):
    from dbabrain.metrics.collector import execute_winrm

    script = tmp_path / "metric.ps1"
    script.write_text(
        "ConvertTo-Json -InputObject @(@{metric_item='x';metric_value='1';metric_unit='count';status='OK';message='ok'})",
        encoding="utf-8",
    )
    captured = {}

    class FakeClient:
        def __init__(self, host, **kwargs):
            captured["host"] = host
            captured.update(kwargs)

        def execute_ps(self, _script):
            return (
                '[{"metric_item":"x","metric_value":"1","metric_unit":"count","status":"OK","message":"ok"}]',
                "",
                0,
            )

    fake_client_module = types.ModuleType("pypsrp.client")
    fake_client_module.Client = FakeClient
    fake_package = types.ModuleType("pypsrp")
    fake_package.client = fake_client_module
    monkeypatch.setitem(sys.modules, "pypsrp", fake_package)
    monkeypatch.setitem(sys.modules, "pypsrp.client", fake_client_module)

    target = _target(platform="windows", method="winrm")
    target.cmd_access.update({"host": "192.0.2.108", "port": 5985, "ssl": False})

    result = execute_winrm(script, target=target, secrets={"PASS": "secret"}, timeout_seconds=12)

    assert captured["host"] == "192.0.2.108"
    assert captured["username"] == "192.0.2.108\\user"
    assert captured["port"] == 5985
    assert captured["ssl"] is False
    assert captured["connection_timeout"] == 12
    assert result.rows[0]["metric_item"] == "x"


def test_winrm_non_string_streams_are_coerced_to_text(tmp_path, monkeypatch):
    from dbabrain.metrics.collector import execute_winrm

    script = tmp_path / "metric.ps1"
    script.write_text("Write-Output nope", encoding="utf-8")

    class FakeStreams:
        def __str__(self):
            return "stream detail"

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def execute_ps(self, _script):
            return ("not json", FakeStreams(), 0)

    fake_client_module = types.ModuleType("pypsrp.client")
    fake_client_module.Client = FakeClient
    fake_package = types.ModuleType("pypsrp")
    fake_package.client = fake_client_module
    monkeypatch.setitem(sys.modules, "pypsrp", fake_package)
    monkeypatch.setitem(sys.modules, "pypsrp.client", fake_client_module)

    target = _target(platform="windows", method="winrm")

    results = _collect_one_metric(
        metric=_definition(collector_type="cmd", path=script),
        target=target,
        importance=5,
        secrets={"PASS": "secret"},
        collected_at="2026-06-08T00:00:00Z",
    )

    assert results[0].status == "WARNING"
    assert results[0].raw_stdout == "not json"
    assert results[0].raw_stderr == "stream detail"


def test_cmd_unknown_platform_rejected(tmp_path):
    script = tmp_path / "metric.py"
    script.write_text("print('[]')", encoding="utf-8")
    metric = _definition(collector_type="cmd", variants=[MetricVariant(name="linux", db_type="multi", platform="linux", file="metric.py", path=script)])

    results = _collect_one_metric(
        metric=metric,
        target=_target(platform="aix"),
        importance=5,
        secrets={},
        collected_at="2026-06-08T00:00:00Z",
    )

    assert results[0].status == "WARNING"
    assert "Unsupported target platform" in str(results[0].message)


def test_cmd_unknown_access_method_rejected(tmp_path):
    script = tmp_path / "metric.py"
    script.write_text("print('[]')", encoding="utf-8")
    metric = _definition(collector_type="cmd", path=script)

    results = _collect_one_metric(
        metric=metric,
        target=_target(method="telnet"),
        importance=5,
        secrets={},
        collected_at="2026-06-08T00:00:00Z",
    )

    assert results[0].status == "WARNING"
    assert "Unsupported cmd_access.method" in str(results[0].message)


# ---------------------------------------------------------------------------
# SSH execution tests
# ---------------------------------------------------------------------------

def _make_fake_paramiko(monkeypatch, *, stdout_data: bytes = b"", exit_code: int = 0, connect_raises=None):
    """Register a fake paramiko in sys.modules and return a captured-calls dict."""
    captured: dict = {}

    class _FakeFile:
        def __init__(self, channel):
            self.channel = channel

        def write(self, data: bytes) -> None:
            captured.setdefault("stdin_written", b"")
            captured["stdin_written"] += data

    class _FakeSSHClient:
        def load_host_keys(self, _path):
            pass

        def set_missing_host_key_policy(self, policy):
            pass

        def connect(self, hostname, **kwargs):
            captured["hostname"] = hostname
            captured["connect_kwargs"] = kwargs
            if connect_raises is not None:
                raise connect_raises

        def exec_command(self, command, **kwargs):
            captured["command"] = command
            captured["placed"] = dict(placed)
            channel = FakeChannel(stdout_data, b"", exit_code)
            return _FakeFile(channel), _FakeFile(channel), _FakeFile(channel)

        def open_sftp(self):
            return _FakeSftp()

        def close(self):
            pass

    placed: dict[str, bytes] = {}

    class _FakeHandle:
        def __init__(self, name: str):
            self.name = name

        def write(self, data: bytes) -> None:
            placed[self.name] = placed.get(self.name, b"") + data

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return None

    class _FakeSftp:
        def open(self, name, mode):
            placed[name] = b""
            return _FakeHandle(name)

        def chmod(self, name, mode):
            pass

        def normalize(self, name):
            return captured.get("home", "/home/ops") + "/" + name

        def remove(self, name):
            placed.pop(name, None)

        def close(self):
            pass

    fake_ssh_exc = types.ModuleType("paramiko.ssh_exception")
    fake_ssh_exc.NoValidConnectionsError = OSError

    fake_paramiko = types.ModuleType("paramiko")
    fake_paramiko.SSHClient = _FakeSSHClient
    fake_paramiko.MissingHostKeyPolicy = object
    fake_paramiko.AuthenticationException = PermissionError
    fake_paramiko.ssh_exception = fake_ssh_exc

    monkeypatch.setitem(sys.modules, "paramiko", fake_paramiko)
    monkeypatch.setitem(sys.modules, "paramiko.ssh_exception", fake_ssh_exc)
    return captured


def test_ssh_windows_ps1_runs_as_a_file_placed_on_the_target(tmp_path, monkeypatch):
    """SSH to Windows places the PS1's content on the target and runs it with ``-File`` - never
    this machine's path, which the target does not have, and not ``-EncodedCommand``, which runs
    out of command line past ~8 KB of script (0.25.0)."""
    from dbabrain.metrics.collector import execute_ssh

    script = tmp_path / "metric.ps1"
    script.write_text("Get-Date", encoding="utf-8")

    ok_json = b'[{"metric_item":"t","metric_value":"1","metric_unit":"u","status":"OK","message":"ok"}]'
    captured = _make_fake_paramiko(monkeypatch, stdout_data=ok_json)
    captured["home"] = "/C:/Users/ops"

    target = _target(platform="windows", method="ssh")
    result = execute_ssh(script, target=target, secrets={}, timeout_seconds=10)

    [(name, body)] = captured["placed"].items()
    assert body.endswith(b"Get-Date")
    assert f"-File 'C:\\Users\\ops\\{name}'" in captured["command"]
    assert str(script) not in captured["command"], "this machine's path means nothing on the target"
    assert result.rows[0]["status"] == "OK"


def test_ssh_linux_sh_runs_as_a_file_placed_on_the_target_with_stdin_closed(tmp_path, monkeypatch):
    """SSH to Linux places the .sh's content on the target and runs it with stdin closed. As
    ``bash -s`` stdin, a command in the script that read stdin swallowed the rest (0.25.0)."""
    from dbabrain.metrics.collector import execute_ssh

    script = tmp_path / "metric.sh"
    script.write_text("echo hi", encoding="utf-8")

    ok_json = b'[{"metric_item":"t","metric_value":"1","metric_unit":"u","status":"OK","message":"ok"}]'
    captured = _make_fake_paramiko(monkeypatch, stdout_data=ok_json)

    target = _target(platform="linux", method="ssh")
    execute_ssh(script, target=target, secrets={}, timeout_seconds=10)

    [(name, body)] = captured["placed"].items()
    assert body == b"echo hi"
    assert captured["command"] == f"trap 'rm -f /home/ops/{name}' EXIT; bash /home/ops/{name} < /dev/null"
    assert captured.get("stdin_written") is None


def test_ssh_uses_port_22_by_default(tmp_path, monkeypatch):
    """SSH resolves to port 22 when no explicit port is set in cmd_access."""
    from dbabrain.metrics.collector import execute_ssh

    script = tmp_path / "metric.ps1"
    script.write_text("$true", encoding="utf-8")

    ok_json = b'[{"metric_item":"t","metric_value":"1","metric_unit":"u","status":"OK","message":"ok"}]'
    captured = _make_fake_paramiko(monkeypatch, stdout_data=ok_json)

    target = _target(platform="windows", method="ssh")
    execute_ssh(script, target=target, secrets={}, timeout_seconds=10)

    assert captured["connect_kwargs"].get("port") == 22


def test_ssh_auth_failure_gives_clear_message(tmp_path, monkeypatch):
    """Authentication failure produces an ERROR result with an informative message."""
    from dbabrain.metrics.collector import execute_ssh, MetricCommandError

    script = tmp_path / "metric.ps1"
    script.write_text("$true", encoding="utf-8")
    _make_fake_paramiko(monkeypatch, connect_raises=PermissionError("auth fail"))

    target = _target(platform="windows", method="ssh")
    with pytest.raises(MetricCommandError, match="authentication failed"):
        execute_ssh(script, target=target, secrets={}, timeout_seconds=10)


def test_ssh_connection_refused_gives_clear_message(tmp_path, monkeypatch):
    """Port-closed / unreachable error produces a MetricCommandError describing port and host."""
    from dbabrain.metrics.collector import execute_ssh, MetricCommandError

    script = tmp_path / "metric.ps1"
    script.write_text("$true", encoding="utf-8")
    _make_fake_paramiko(monkeypatch, connect_raises=ConnectionRefusedError("refused"))

    target = _target(platform="windows", method="ssh")
    with pytest.raises(MetricCommandError, match="port 22 is open"):
        execute_ssh(script, target=target, secrets={}, timeout_seconds=10)


def test_an_os_metric_is_skipped_on_a_target_with_no_cmd_access():
    """A database in a container has no OS to log into — the engine is the whole target. An OS
    metric there is not a failure, it is not applicable. Before this, every cmd metric produced a
    WARNING row on the PostgreSQL lab targets on every cycle (61 rows a day), and each new OS
    metric added another one until someone remembered to list its code in a per-target disable
    list."""
    from dbabrain.metrics.collector import _metric_unsupported_reason

    container_target = MetricTarget(                      # a lab database in Docker: no OS access
        target_id="ACME-192-0-2-249-PGLAB-5433/postgresql/pg_ha_01_primary",
        server_id="ACME-192-0-2-249-PGLAB-5433", ip="192.0.2.249", db_type="postgresql",
        db_name="pg_ha_01_primary", credential_name="c", platform="linux", cmd_access={},
    )

    reason = _metric_unsupported_reason(
        _definition(metric_code="OS_INFO", collector_type="cmd", db_type="multi"), container_target)
    assert "no cmd_access" in reason

    # A SQL metric on the same target is unaffected.
    assert _metric_unsupported_reason(
        _definition(metric_code="INSTANCE_STATUS", collector_type="sql", db_type="postgresql"),
        container_target) == ""


# --------------------------------------------------------------------------- #
# metrics.disabled_collector_types — turn off a whole class of collector on one target.
# --------------------------------------------------------------------------- #
def test_disabled_collector_types_turns_off_that_whole_class():
    """Listing every OS metric code in disabled_metric_codes was the only way to say "this
    target has no OS to look at" — so every OS metric added later started producing noise until
    someone extended the list. The switch belongs on what they have in common."""
    target = _target()
    target.metrics_config["disabled_collector_types"] = ["cmd"]

    assert not _metric_enabled_for_target(_definition(metric_code="OS_CPU_USAGE", collector_type="cmd"), target)
    assert not _metric_enabled_for_target(_definition(metric_code="OS_NETWORK", collector_type="cmd"), target)
    # A metric added tomorrow is covered too, without touching this target's config again.
    assert not _metric_enabled_for_target(_definition(metric_code="OS_SOMETHING_NEW", collector_type="cmd"), target)
    # SQL metrics keep running.
    assert _metric_enabled_for_target(_definition(metric_code="INSTANCE_STATUS", collector_type="sql"), target)


def test_disabled_collector_types_can_turn_off_sql_instead():
    target = _target()
    target.metrics_config["disabled_collector_types"] = ["sql"]

    assert not _metric_enabled_for_target(_definition(metric_code="INSTANCE_STATUS", collector_type="sql"), target)
    assert _metric_enabled_for_target(_definition(metric_code="OS_CPU_USAGE", collector_type="cmd"), target)


def test_an_unknown_collector_type_is_an_error_not_a_silent_no_op():
    """["command"] instead of ["cmd"] would collect everything while the operator believed it
    was off. A config typo must fail loudly."""
    target = _target()
    target.metrics_config["disabled_collector_types"] = ["command"]

    with pytest.raises(RuntimeError, match="unknown value"):
        _metric_enabled_for_target(_definition(metric_code="OS_CPU_USAGE", collector_type="cmd"), target)


def test_no_switch_means_everything_runs():
    target = _target()
    assert _metric_enabled_for_target(_definition(metric_code="OS_CPU_USAGE", collector_type="cmd"), target)
    assert _metric_enabled_for_target(_definition(metric_code="INSTANCE_STATUS", collector_type="sql"), target)


# ---------------------------------------------------------------------------
# A metric that fails outright must honour the same severity overrides
# ---------------------------------------------------------------------------

def _fail_collection(monkeypatch, message):
    """Make the SQL collector raise, the way a refused connect does."""
    def boom(**_kwargs):
        raise RuntimeError(message)
    monkeypatch.setattr("dbabrain.metrics.collector._run_sql_file", boom)


ORA_01033 = "ORA-01033: ORACLE initialization or shutdown in progress"


def test_a_failed_metric_is_stored_at_its_grade_and_the_map_lowers_only_its_alert(monkeypatch):
    """2.4.0.3: a mounted Data Guard standby refuses every connect; its rows say so at the metric's own grade, and its
    target's severity_map tells them at LOGGING where an alert is decided (``severity_map.told_rows``)."""
    _fail_collection(monkeypatch, ORA_01033)
    target = _target(db_type="oracle")
    target.metrics_config["severity_map"] = {"WARNING": "LOGGING", "CRITICAL": "LOGGING"}
    plain = _collect_one_metric(
        metric=_definition(metric_code="INSTANCE_STATUS", db_type="oracle"),
        target=_target(db_type="oracle"), importance=5, secrets={}, collected_at="2026-07-25T00:00:00Z")

    results = _collect_one_metric(
        metric=_definition(metric_code="INSTANCE_STATUS", db_type="oracle"),
        target=target, importance=5, secrets={}, collected_at="2026-07-25T00:00:00Z",
    )

    assert [item.status for item in results] == [plain[0].status] and results[0].status != "LOGGING"
    assert ORA_01033 in (results[0].message or "") and "severity remapped" not in (results[0].message or "")
    assert _remap(target, metric_code="INSTANCE_STATUS", status=results[0].status) == "LOGGING"


def test_a_failed_metric_without_a_map_keeps_its_severity(monkeypatch):
    _fail_collection(monkeypatch, ORA_01033)

    results = _collect_one_metric(
        metric=_definition(metric_code="INSTANCE_STATUS", db_type="oracle"),
        target=_target(db_type="oracle"), importance=5, secrets={},
        collected_at="2026-07-25T00:00:00Z",
    )

    assert results[0].status != "LOGGING"


def test_metric_level_map_still_wins_on_the_failure_path(monkeypatch):
    _fail_collection(monkeypatch, ORA_01033)
    target = _target(db_type="oracle")
    target.metrics_config["severity_map"] = {"WARNING": "LOGGING"}
    target.metrics_config["metric_overrides"] = {
        "INSTANCE_STATUS": {"severity_map": {"WARNING": "CRITICAL"}}
    }

    results = _collect_one_metric(
        metric=_definition(metric_code="INSTANCE_STATUS", db_type="oracle"),
        target=target, importance=5, secrets={}, collected_at="2026-07-25T00:00:00Z",
    )

    assert _remap(target, metric_code="INSTANCE_STATUS", status="WARNING") == "CRITICAL"
    assert "severity remapped" not in (results[0].message or "")


def test_a_returned_row_is_stored_at_the_metric_s_grade_whatever_its_target_s_map(monkeypatch):
    """2.4.0.3 (the operator: *a result graded CRITICAL stays CRITICAL; only the alert is lowered*)."""
    from dbabrain.metrics.collector import _row_to_result

    target = _target()
    target.metrics_config["severity_map"] = {"CRITICAL": "LOGGING"}
    result = _row_to_result({"metric_item": "app_db", "status": "CRITICAL", "message": "Offline."},
                            _definition(), target, 5, "2026-12-18T00:00:00Z")

    assert result.status == "CRITICAL" and result.message == "Offline."


def test_the_alert_summary_tells_each_row_at_its_target_s_level(monkeypatch):
    from types import SimpleNamespace

    from dbabrain.metrics import cli

    lab = SimpleNamespace(target_id="T1", metrics_config={"severity_map": {"CRITICAL": "LOGGING"}})
    monkeypatch.setattr(cli, "load_metric_targets", lambda **_: [lab, SimpleNamespace(target_id="T2", metrics_config={})])
    rows = [{"target_id": target, "metric_code": "INSTANCE_STATUS", "metric_item": None, "status": "CRITICAL",
             "importance": 1, "message": "Down."} for target in ("T1", "T2")]
    args = SimpleNamespace(include_warning=True, include_ok="false", importance_min=5)

    # T1's row is told at LOGGING, below every level asked for, and leaves the summary as it did when the collector
    # lowered it; T2's stays at its grade.
    assert [row["target_id"] for row in cli._told_at_alert_level(rows, args)] == ["T2"]
