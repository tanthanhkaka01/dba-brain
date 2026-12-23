"""`upgrade-config` (`backup-evidence`) brings a node of before 2.7.0.39 to the backup and disk verdicts of it.

The six judgement fields of `backup_policy.json` are required and have no default, so a node upgraded without the
step has a policy file that is refused by its first missing field, and pages that do not build. And a node that kept
its old metric definitions would go on reading msdb's staging paths and calling its offloaded backups a finding. The
step writes the shipped values and declarations, keeps every value the node chose, and a second run writes nothing.
"""

from __future__ import annotations

import copy
import json

import pytest

from dbabrain.common import config_upgrade, scaffold
from dbabrain.lib import backup_policy, data_sources, errors, page_rules

SHIPPED = {item["metric_code"]: item for item in scaffold.packaged_catalogue()["metrics"]}
CODES = ("BACKUP_LAST_RESULT", "STORAGE_FILE_PLACEMENT", "PERFORMANCE_IO_LATENCY_INTERVAL")
POSTGRES = "POSTGRES_BACKUP_LAST_RESULT"
#: The variant 2.7.0.43 gave a file; the sentence that stood in its place.
UNREAD = {"db_type": "oracle", "min_major_version": 0, "max_major_version": 9, "name": "oracle_pre_10g_unsupported",
          "supported": False, "unsupported_reason": "v$rman_backup_job_details exists from 10g Release 2"}


def _before(code: str) -> dict:
    """The shipped metric as it was before 2.7.0.39."""
    metric = copy.deepcopy(SHIPPED[code])
    for name in ("store_reads", "grader", "collector_env"):
        del metric[name]
    for variant in metric["variants"]:
        variant.pop("sql_settings", None)
    if code == "BACKUP_LAST_RESULT":
        metric["time_window"]["repeat_interval"] = 7200
        metric["variants"] = [UNREAD if one["name"] == "oracle_legacy_8i" else one for one in metric["variants"]]
    return metric


def _postgres_before() -> dict:
    """The PostgreSQL half as 2.2.0 to 2.7.0.42 shipped it."""
    metric = copy.deepcopy(SHIPPED[POSTGRES])
    metric["store_reads"].update(items=["full", "diff"],
                                 fields=["database_name", "level", "file_types", "backup_id", "ended_at"])
    metric["collector_env"]["CATALOG_FILE_TYPES"] = "FULL_BASE,INCR_BASE"
    metric["time_window"]["repeat_interval"] = 3600
    return metric


@pytest.fixture
def data(tmp_path):
    root = tmp_path / "data"
    root.mkdir()
    policy = scaffold.packaged_default("data/backup_policy.json")
    for name in backup_policy.JUDGEMENT_FIELDS:
        del policy["backup_policy"][name]
    (root / "backup_policy.json").write_text(json.dumps(policy), encoding="utf-8")
    collection = scaffold.packaged_catalogue()["collection"]
    (root / "metric_definitions.json").write_text(json.dumps(
        {"collection": collection, "metrics": [*(_before(code) for code in CODES), _postgres_before()]}), encoding="utf-8")
    return root


def _upgrade(data) -> dict:
    _message, answer = config_upgrade.upgrade({"data_dir": str(data), "dry_run": False, "steps": ["backup-evidence"]})
    return answer["steps"][0]


def _metrics(data) -> dict:
    return {item["metric_code"]: item
            for item in json.loads((data / "metric_definitions.json").read_text(encoding="utf-8"))["metrics"]}


def test_a_policy_of_before_is_refused_by_name_until_the_step_has_run(data):
    with pytest.raises(errors.InvalidConfig, match="evidence_late_after_intervals"):
        data_sources.load_backup_policy(data_dir=data)
    _upgrade(data)
    stated = data_sources.load_backup_policy(data_dir=data)
    shipped = scaffold.packaged_default("data/backup_policy.json")["backup_policy"]
    assert {name: stated[name] for name in backup_policy.JUDGEMENT_FIELDS} == {
        name: shipped[name] for name in backup_policy.JUDGEMENT_FIELDS}


def _sets(metric: dict) -> dict:
    """A metric with the lists whose order means nothing as sets: the step adds to a node's list, at its end."""
    reads = metric.get("store_reads") or {}
    return {**metric, "store_reads": {**reads, "fields": set(reads.get("fields") or []), "items": set(reads.get("items") or [])}}


def test_a_postgresql_node_asks_the_catalog_for_its_logs_and_copies_too(data):
    """2.7.0.43: without the step its grader is handed backups with no word of their copies, and says so in every row."""
    _upgrade(data)
    assert _sets(_metrics(data)[POSTGRES]) == _sets(SHIPPED[POSTGRES])


def test_what_a_postgresql_node_chose_is_kept_and_what_the_grader_needs_is_added(data):
    path = data / "metric_definitions.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    own = document["metrics"][-1]
    own["time_window"]["repeat_interval"] = 900
    own["collector_env"]["CATALOG_FILE_TYPES"] = "FULL_BASE"
    own["store_reads"]["max_age_seconds"] = 86400
    path.write_text(json.dumps(document), encoding="utf-8")
    _upgrade(data)
    kept = _metrics(data)[POSTGRES]
    assert (kept["time_window"]["repeat_interval"], kept["collector_env"]["CATALOG_FILE_TYPES"],
            kept["store_reads"]["max_age_seconds"]) == (900, "FULL_BASE", 86400)
    assert "offload_state" in kept["store_reads"]["fields"]


def test_the_three_metrics_read_and_grade_as_the_shipped_ones(data):
    _upgrade(data)
    upgraded = _metrics(data)
    for code in CODES:
        metric = upgraded[code]
        for field in ("store_reads", "grader", "collector_env", "time_window", "variants"):
            assert metric[field] == SHIPPED[code][field], f"{code}.{field}"


def test_an_interval_or_a_value_the_node_chose_is_kept(data):
    path = data / "metric_definitions.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    document["metrics"][0]["time_window"]["repeat_interval"] = 3600
    document["metrics"][2]["collector_env"] = {"SUSTAIN_SAMPLES": 3}
    path.write_text(json.dumps(document), encoding="utf-8")
    _upgrade(data)
    metrics = _metrics(data)
    assert metrics["BACKUP_LAST_RESULT"]["time_window"]["repeat_interval"] == 3600
    assert metrics["PERFORMANCE_IO_LATENCY_INTERVAL"]["collector_env"]["SUSTAIN_SAMPLES"] == 3


def test_a_second_run_writes_nothing(data):
    _upgrade(data)
    assert _upgrade(data)["records_changed"] == 0


def test_the_pages_own_disk_latency_limits_are_taken_out_of_the_page_rules():
    """Left in, they are refused by name: the page would grade the counters a second time, by a rule of its own."""
    shipped = scaffold.packaged_default("data/reports_config.json")
    node = copy.deepcopy(shipped)
    rule = next(item for item in node["page_rules"]["judged_metrics"] if item["how"] == "counter")
    rule.update(warning=20, critical=50)
    with pytest.raises(ValueError, match="critical is not a field"):
        page_rules.stated_page_rules(node)
    changes = page_rules.state_page_rules(node, shipped)
    assert [change["field"] for change in changes] == ["warning, critical"]
    assert page_rules.stated_page_rules(node) == page_rules.stated_page_rules(shipped)
