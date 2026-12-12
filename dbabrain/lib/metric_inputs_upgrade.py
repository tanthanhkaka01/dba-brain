"""``upgrade-config``'s ``metric-inputs`` step: what two kinds of metric are handed, stated where 2.1.0 reads it.

Until 2.1.0 the metrics engine graded them itself (rules R58):

- **the clocks** - a metric stating ``report_policy.clock`` (``warning_seconds``, ``critical_seconds``,
  ``reference_timeout_seconds``) had its rows graded by the engine against the window ``metric-batch``
  measured. Since 2.1.0 its ``grader`` file grades them: the numbers are the metric's ``collector_env``
  (``CLOCK_WARNING_SECONDS`` / ``CLOCK_CRITICAL_SECONDS``) and ``grader.reference_timeout_seconds``, and an
  Oracle 8i reading's zone comes through ``store_reads``.
- **POSTGRES_REPLICATION** - a target's ``metrics.expected_replica_count`` in db_instances.json re-graded its
  rows. Since 2.1.0 the SQL grades them, the count a ``sql_settings`` of the replication file:
  ``expected_replica_count`` in the catalog's variant, a target's own in
  ``metrics.metric_overrides.POSTGRES_REPLICATION.sql_settings``.

**The record does what it did.** A node's own numbers move with it: its clock levels into
``collector_env`` (a value it already states there is kept), its reference timeout into the shipped
``grader``; a target's replica count into its override. A clock metric the shipped catalogue has no grader
for is left as it is - the loader says its policy is read by nothing. The catalogue's
``collection.store_reads_max_reads`` is stated (the shipped cap) once a metric reads the store.

Values and rules only (R06/R07): the caller reads and writes the file.
"""

from __future__ import annotations

import copy
from typing import Any

from dbabrain.lib import store_reads_upgrade

#: The ``report_policy`` key 2.1.0 stopped reading.
OLD_CLOCK = "clock"
#: ``report_policy.clock`` level -> the grader's ``collector_env`` name.
CLOCK_ENV = {"warning_seconds": "CLOCK_WARNING_SECONDS", "critical_seconds": "CLOCK_CRITICAL_SECONDS"}
#: The metric a target's replica count was for, and the name it has now.
REPLICATION_METRIC = "POSTGRES_REPLICATION"
REPLICA_COUNT = "expected_replica_count"


def _shipped_metrics(shipped: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    return {str(item.get("metric_code")): item for item in (shipped or {}).get("metrics") or [] if isinstance(item, dict)}


def _clock(item: dict[str, Any], template: dict[str, Any] | None, changes: list[dict[str, Any]]) -> None:
    code = str(item.get("metric_code"))
    policy = item.get("report_policy")
    if not isinstance(policy, dict) or OLD_CLOCK not in policy:
        return
    if not isinstance(template, dict) or not isinstance(template.get("grader"), dict):
        return
    clock = policy.pop(OLD_CLOCK)
    clock = clock if isinstance(clock, dict) else {}
    env = item.setdefault("collector_env", {})
    shipped_env = template.get("collector_env") or {}
    for key, name in CLOCK_ENV.items():
        if name in env:
            continue
        value = clock.get(key, shipped_env.get(name))
        if value is not None:
            env[name] = value
            changes.append({"where": f"metrics[{code}].collector_env", "field": name,
                            "value": f"{value} (report_policy.clock.{key})"})
    if "grader" not in item:
        grader = copy.deepcopy(template["grader"])
        timeout = clock.get("reference_timeout_seconds")
        if timeout is not None and grader.get("reference_timeout_seconds") is not None:
            grader["reference_timeout_seconds"] = timeout
        item["grader"] = grader
        changes.append({"where": f"metrics[{code}]", "field": "grader",
                        "value": f"{grader.get('file')} (the shipped grader, reference_timeout_seconds "
                                 f"{grader.get('reference_timeout_seconds')})"})
    if isinstance(template.get("store_reads"), dict) and "store_reads" not in item:
        item["store_reads"] = copy.deepcopy(template["store_reads"])
        changes.append({"where": f"metrics[{code}]", "field": "store_reads",
                        "value": f"{item['store_reads'].get('metric_code')} (the shipped declaration)"})
    changes.append({"where": f"metrics[{code}].report_policy", "field": OLD_CLOCK,
                    "value": "removed - read by nothing since 2.1.0, its grader grades the clock"})


def _replica_setting(item: dict[str, Any], template: dict[str, Any] | None, changes: list[dict[str, Any]]) -> None:
    """The replication variants' ``expected_replica_count`` stated as the shipped catalogue states it."""
    if not isinstance(template, dict):
        return
    shipped = {str(variant.get("name")): variant for variant in template.get("variants") or [] if isinstance(variant, dict)}
    for variant in item.get("variants") or []:
        if not isinstance(variant, dict):
            continue
        settings = (shipped.get(str(variant.get("name"))) or {}).get("sql_settings") or {}
        if REPLICA_COUNT not in settings or REPLICA_COUNT in (variant.get("sql_settings") or {}):
            continue
        variant.setdefault("sql_settings", {})[REPLICA_COUNT] = settings[REPLICA_COUNT]
        changes.append({"where": f"metrics[{item.get('metric_code')}].variants[{variant.get('name')}].sql_settings",
                        "field": REPLICA_COUNT, "value": f"{settings[REPLICA_COUNT]} (the shipped value)"})


def state_metric_inputs(document: dict[str, Any], shipped: dict[str, Any] | None) -> list[dict[str, Any]]:
    """metric_definitions.json: each clock policy moved to its grader, the replica count stated; the changes."""
    metrics = document.get("metrics") if isinstance(document, dict) else None
    if not isinstance(metrics, list):
        return []
    templates = _shipped_metrics(shipped)
    changes: list[dict[str, Any]] = []
    for item in metrics:
        if not isinstance(item, dict):
            continue
        template = templates.get(str(item.get("metric_code")))
        _clock(item, template, changes)
        if str(item.get("metric_code")) == REPLICATION_METRIC:
            _replica_setting(item, template, changes)
    reads_store = any(isinstance(item, dict) and item.get("store_reads") for item in metrics)
    if reads_store:
        changes += store_reads_upgrade.state_cap(document, shipped)
    return changes


def state_replica_counts(document: dict[str, Any], _shipped: Any = None) -> list[dict[str, Any]]:
    """db_instances.json: each target's ``metrics.expected_replica_count`` moved to its replication override."""
    records = document.get("db_instances") if isinstance(document, dict) else None
    if not isinstance(records, list):
        return []
    changes: list[dict[str, Any]] = []
    for record in records:
        metrics = record.get("metrics") if isinstance(record, dict) else None
        if not isinstance(metrics, dict) or REPLICA_COUNT not in metrics:
            continue
        value = metrics.pop(REPLICA_COUNT)
        overrides = metrics.get("metric_overrides")
        if not isinstance(overrides, dict):
            overrides = metrics["metric_overrides"] = {}
        key = next((name for name in overrides if str(name).upper() == REPLICATION_METRIC), REPLICATION_METRIC)
        override = overrides.get(key)
        if not isinstance(override, dict):
            override = overrides[key] = {}
        settings = override.get("sql_settings")
        if not isinstance(settings, dict):
            settings = override["sql_settings"] = {}
        # The engine read this field and no other until 2.1.0: its value is what the target ran with.
        settings[REPLICA_COUNT] = value
        where = record.get("db_instance_name") or record.get("server_id") or "?"
        changes.append({"where": f"db_instances[{where}].metrics", "field": REPLICA_COUNT,
                        "value": f"{value} -> metric_overrides.{key}.sql_settings.{REPLICA_COUNT}"})
    return changes
