"""``upgrade-config``'s ``store-reads`` step: a node's catalog in the 2.1.0 shape.

Until 2.1.0 a metric could state ``change_alert`` - ``{added, removed, changed}`` -> a status - and the
engine compared each read with the one before it (``lib/change_alert.py`` and the collector's
``_change_results``). Since 2.1.0 that comparison is a metric of its own: ``<CODE>_CHANGE``, a
``store`` metric that reads the source's last two reads from the store and states its levels in
``collector_env`` (``CHANGE_ADDED_STATUS`` / ``CHANGE_REMOVED_STATUS`` / ``CHANGE_CHANGED_STATUS``, ``NONE`` for a kind
not reported). The loader warns on a ``change_alert`` it no longer reads; this step moves it.

**The record does what it did.** A source that stated ``change_alert`` gets the shipped change
metric with the node's own levels; a source that stated none never reported a change, so its change
metric is added switched off - turning it on is the operator's. A node that already has the change
metric keeps it as it is. The catalog's ``collection.store_reads_max_reads`` is stated (the shipped
cap) once the catalog holds a metric that reads the store and states no cap: the loader refuses a
declaration with no cap stated.

Values and rules only (R06/R07): the caller reads and writes the file.
"""

from __future__ import annotations

import copy
from typing import Any

#: The field 2.1.0 stopped reading.
OLD_FIELD = "change_alert"
#: What a change metric's code is: its source's code and this.
CHANGE_SUFFIX = "_CHANGE"
#: ``change_alert`` kind -> the change metric's ``collector_env`` name.
KIND_ENV = {"added": "CHANGE_ADDED_STATUS", "removed": "CHANGE_REMOVED_STATUS", "changed": "CHANGE_CHANGED_STATUS"}
#: A kind the node did not state is not reported.
NOT_REPORTED = "NONE"
CAP_FIELD = "store_reads_max_reads"
#: The key 2.2.0 added to every declaration, the one source there was before it, and the new one.
SOURCE_FIELD = "source"
OLD_SOURCE = "metric_results"
CATALOG_SOURCE = "backup_catalog"


def change_levels(change_alert: Any) -> dict[str, str]:
    """The change metric's ``collector_env`` levels for one ``change_alert`` as the node stated it."""
    stated = change_alert if isinstance(change_alert, dict) else {}
    levels: dict[str, str] = {}
    for kind, env_name in KIND_ENV.items():
        value = stated.get(kind)
        levels[env_name] = str(value).strip().upper() if value not in (None, "") else NOT_REPORTED
    return levels


def state_store_reads(document: dict[str, Any], shipped: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Move each ``change_alert`` of ``document`` into its change metric; the changes made."""
    metrics = document.get("metrics") if isinstance(document, dict) else None
    if not isinstance(metrics, list):
        return []
    shipped_metrics = {str(item.get("metric_code")): item
                       for item in (shipped or {}).get("metrics") or [] if isinstance(item, dict)}
    present = {str(item.get("metric_code")) for item in metrics if isinstance(item, dict)}
    changes: list[dict[str, Any]] = []
    result: list[Any] = []
    for item in metrics:
        result.append(item)
        if not isinstance(item, dict):
            continue
        code = str(item.get("metric_code"))
        stated = OLD_FIELD in item
        old = item.pop(OLD_FIELD, None)
        if stated:
            changes.append({"where": f"metrics[{code}]", "field": OLD_FIELD,
                            "value": f"removed - read by nothing since 2.1.0, its levels are {code}{CHANGE_SUFFIX}'s"})
        change_code = code + CHANGE_SUFFIX
        template = shipped_metrics.get(change_code)
        if change_code in present or template is None:
            continue
        entry = copy.deepcopy(template)
        env = entry.setdefault("collector_env", {})
        if old:
            env.update(change_levels(old))
            value = "added with this node's change_alert levels"
        else:
            entry["active"] = False
            value = "added switched off - the source stated no change_alert, so no change was reported"
        result.append(entry)
        present.add(change_code)
        changes.append({"where": f"metrics[{change_code}]", "field": "(the metric)", "value": value})
    document["metrics"] = result
    changes += state_read_sources(result, shipped_metrics)
    reads_store = any(isinstance(item, dict) and item.get("store_reads") for item in result)
    if reads_store:
        changes += state_cap(document, shipped)
    return changes


def state_read_sources(metrics: list[Any], shipped_metrics: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Each ``store_reads`` in the 2.2.0 shape; the changes made.

    2.2.0 (ORD 559) added ``source`` - ``metric_results`` or ``backup_catalog`` - and states it on every
    declaration, no code default. **The record does what it did**: a declaration of a node read a metric's
    results, the only source there was, so it says ``metric_results``. A metric the shipped catalogue grades
    against the backup catalog (POSTGRES_BACKUP_LAST_RESULT) and that states no grader or reads of its own
    takes the shipped ones, and the ``collector_env`` names its grader reads where the node states none.
    """
    changes: list[dict[str, Any]] = []
    for item in metrics:
        if not isinstance(item, dict):
            continue
        code = str(item.get("metric_code"))
        reads = item.get("store_reads")
        if isinstance(reads, dict) and SOURCE_FIELD not in reads:
            item["store_reads"] = {SOURCE_FIELD: OLD_SOURCE, **reads}
            changes.append({"where": f"metrics[{code}].store_reads", "field": SOURCE_FIELD,
                            "value": f"{OLD_SOURCE} (the only source before 2.2.0)"})
        template = shipped_metrics.get(code) or {}
        shipped_reads = template.get("store_reads")
        if (not isinstance(shipped_reads, dict) or shipped_reads.get(SOURCE_FIELD) != CATALOG_SOURCE
                or "store_reads" in item or "grader" in item or not isinstance(template.get("grader"), dict)):
            continue
        item["store_reads"] = copy.deepcopy(shipped_reads)
        item["grader"] = copy.deepcopy(template["grader"])
        env = item.setdefault("collector_env", {})
        for name, value in (template.get("collector_env") or {}).items():
            if name not in env:
                env[name] = copy.deepcopy(value)
                changes.append({"where": f"metrics[{code}].collector_env", "field": name,
                                "value": f"{value} (the shipped value)"})
        changes.append({"where": f"metrics[{code}]", "field": "store_reads, grader",
                        "value": f"{template['grader'].get('file')} reads the backup catalog (the shipped declaration)"})
    return changes


def state_cap(document: dict[str, Any], shipped: dict[str, Any] | None) -> list[dict[str, Any]]:
    """``collection.store_reads_max_reads`` stated as shipped when the node states none; the change, if any.

    The caller calls it once a metric of the document reads the store (the ``metric-inputs`` step too).
    """
    collection = document.get("collection")
    cap = ((shipped or {}).get("collection") or {}).get(CAP_FIELD)
    if cap is None or (isinstance(collection, dict) and CAP_FIELD in collection):
        return []
    if not isinstance(collection, dict):
        collection = document["collection"] = {}
    collection[CAP_FIELD] = cap
    return [{"where": "collection", "field": CAP_FIELD, "value": f"{cap} (the shipped cap)"}]
