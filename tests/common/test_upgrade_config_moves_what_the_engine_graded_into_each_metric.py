"""`upgrade-config` (`metric-inputs`) moves what the metrics engine graded by into the metrics that grade now.

Until 2.1.0 the engine graded two kinds of metric itself (rules R58): the clocks by a metric's
`report_policy.clock`, and POSTGRES_REPLICATION by a target's `metrics.expected_replica_count`. Since 2.1.0 a
clock is graded by its `grader` file - its levels in the metric's `collector_env`, its reference timeout in the
grader - and the replica count is a `sql_settings` of the replication SQL, a target's own in
`metrics.metric_overrides.POSTGRES_REPLICATION.sql_settings`. A node upgraded without moving them would grade a
clock at the shipped levels and lose a primary's expected standbys without a word: the record must do what it
did, so a node's own numbers move as they are.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from dbabrain.common import config_upgrade, scaffold
from dbabrain.lib import metric_inputs_upgrade


def _shipped() -> dict:
    return scaffold.packaged_catalogue()


def _old_node_catalog() -> dict:
    """The shipped catalogue as a 2.0 node had it: clock policies, no grader, no replica setting."""
    document = copy.deepcopy(_shipped())
    for item in document["metrics"]:
        if item["metric_code"] in ("INSTANCE_CLOCK", "OS_CLOCK"):
            for key in ("grader", "collector_env", "store_reads"):
                item.pop(key, None)
            item["report_policy"]["clock"] = {"warning_seconds": 3, "critical_seconds": 30,
                                              "reference_timeout_seconds": 4}
        if item["metric_code"] == "POSTGRES_REPLICATION":
            for variant in item["variants"]:
                variant.get("sql_settings", {}).pop("expected_replica_count", None)
    return document


def _by_code(document: dict) -> dict:
    return {item["metric_code"]: item for item in document["metrics"]}


def test_a_nodes_clock_levels_move_into_its_grader_and_collector_env():
    node = _old_node_catalog()
    changes = metric_inputs_upgrade.state_metric_inputs(node, _shipped())
    clock = _by_code(node)["INSTANCE_CLOCK"]
    assert clock["collector_env"] == {"CLOCK_WARNING_SECONDS": 3, "CLOCK_CRITICAL_SECONDS": 30}, "the node's own"
    assert clock["grader"]["file"] == "graders/clock.py" and clock["grader"]["reference_timeout_seconds"] == 4
    assert clock["store_reads"]["metric_code"] == "OS_CLOCK", "the 8i zone is handed through the store reads"
    assert "clock" not in clock["report_policy"] and "store_reads" not in _by_code(node)["OS_CLOCK"]
    assert any(change["field"] == "clock" for change in changes)


def test_the_replication_variants_state_the_shipped_replica_count():
    node = _old_node_catalog()
    metric_inputs_upgrade.state_metric_inputs(node, _shipped())
    [variant] = _by_code(node)["POSTGRES_REPLICATION"]["variants"]
    assert variant["sql_settings"]["expected_replica_count"] == 0


def test_a_catalog_already_in_the_new_shape_plans_nothing():
    node = copy.deepcopy(_shipped())
    assert metric_inputs_upgrade.state_metric_inputs(node, _shipped()) == []
    assert node == _shipped()


def _data(tmp_path: Path) -> Path:
    data = tmp_path / "data"
    data.mkdir()
    (data / "db_instances.json").write_text(json.dumps({"db_instances": [
        {"db_instance_name": "PG-PRIMARY", "server_id": "PG1", "metrics": {"expected_replica_count": 2}},
        {"db_instance_name": "PG-OTHER", "server_id": "PG2", "metrics": {"enabled": True}},
    ]}, indent=2) + "\n", encoding="utf-8")
    (data / "metric_definitions.json").write_text(json.dumps(_old_node_catalog(), indent=2) + "\n",
                                                  encoding="utf-8")
    return data


def _upgrade(data: Path, **request) -> dict:
    return config_upgrade.upgrade({"data_dir": str(data), "steps": ["metric-inputs"], **request})[1]


def test_a_targets_replica_count_moves_to_its_replication_override(tmp_path):
    data = _data(tmp_path)
    plan = _upgrade(data)
    assert plan["steps"][0]["records_changed"] > 0
    assert "expected_replica_count" in (data / "db_instances.json").read_text(encoding="utf-8"), "a plan writes nothing"

    _upgrade(data, dry_run=False)
    records = json.loads((data / "db_instances.json").read_text(encoding="utf-8"))["db_instances"]
    assert records[0]["metrics"] == {"metric_overrides": {"POSTGRES_REPLICATION": {
        "sql_settings": {"expected_replica_count": 2}}}}
    assert records[1]["metrics"] == {"enabled": True}
    assert _upgrade(data)["steps"][0]["records_changed"] == 0, "a second run has nothing to do"


def test_metric_inputs_is_a_step_of_upgrade_config():
    assert "metric-inputs" in config_upgrade.STEPS and "metric-inputs" in config_upgrade.USAGE
