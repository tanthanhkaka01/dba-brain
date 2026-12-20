import json
from pathlib import Path

from conftest import answer_metric_items
from dbabrain.metrics.collector import _collect_one_metric
from dbabrain.metrics.definitions import load_metric_definitions
from dbabrain.metrics.models import MetricDefinition, MetricTarget


TEST_WORK_DIR = Path(__file__).resolve().parents[2] / "runtime" / "test_metric_timeouts"


def test_load_metric_definitions_reads_default_timeout():
    work_dir = TEST_WORK_DIR / "definitions"
    sql_dir = work_dir / "sql"
    sql_dir.mkdir(parents=True, exist_ok=True)
    (sql_dir / "metric.sql").write_text("select 1", encoding="utf-8")
    definitions_path = work_dir / "metric_definitions.json"
    definitions_path.write_text(
        json.dumps(
            {
                "metrics": [
                    {
                        "metric_code": "INSTANCE_STATUS",
                        "db_type": "sqlserver",
                        "category": "availability",
                        "default_importance": 5,
                        # The declared forms (P4): interval and timeout in time_window, the file in
                        # `file` - `interval_seconds`, `default_timeout` and `sql_file` are older
                        # spellings the model leaves out.
                        "time_window": {"repeat_interval": 60, "timeout": 7},
                        "active": True,
                        "collector_type": "sql",
                        "file": "metric.sql",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    definitions = load_metric_definitions(definitions_path, sql_dir=sql_dir)

    assert definitions[0].default_timeout == 7


def test_collect_one_metric_passes_metric_timeout_to_executor(monkeypatch):
    work_dir = TEST_WORK_DIR / "collector"
    work_dir.mkdir(parents=True, exist_ok=True)
    sql_path = work_dir / "metric.sql"
    sql_path.write_text("select 1", encoding="utf-8")
    metric = MetricDefinition(
        metric_code="INSTANCE_STATUS",
        db_type="sqlserver",
        category="availability",
        default_importance=5,
        active=True,
        default_timeout=9,
        path=sql_path,
    )
    target = MetricTarget(
        target_id="server/sqlserver/master",
        server_id="server",
        ip="127.0.0.1",
        db_type="sqlserver",
        db_name="master",
        credential_name="test",
        credential={"username": "monitor", "password": "pw"},
    )
    sent = answer_metric_items(monkeypatch, lambda _item: {"rows": [{
        "metric_item": "server", "metric_value": "1", "metric_unit": "status", "status": "OK",
        "message": "Online."}]})

    results = _collect_one_metric(
        metric=metric,
        target=target,
        importance=5,
        secrets={},
        collected_at="2026-05-25T00:00:00Z",
    )

    assert sent[0]["timeout_seconds"] == 9
    assert results[0].status == "OK"
