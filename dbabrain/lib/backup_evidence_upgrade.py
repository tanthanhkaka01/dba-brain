"""``upgrade-config``'s ``backup-evidence`` step: a node's files in the shape of 2.7.

2.7 made four things configuration that were nowhere, or in code:

* ``backup_policy.json`` states what a verdict may rest on (``lib.backup_policy.JUDGEMENT_FIELDS``) - required, so a
  node's file without them is refused by their names until this step has written the shipped ones;
* ``BACKUP_LAST_RESULT`` and ``STORAGE_FILE_PLACEMENT`` read the backup catalog, and ``PERFORMANCE_IO_LATENCY_INTERVAL``
  its own earlier samples, each through a grader: the shipped ``store_reads``, ``grader`` and ``collector_env`` names;
* ``STORAGE_FILE_PLACEMENT``'s SQL takes the days it looks back from its variant's ``sql_settings``;
* ``BACKUP_LAST_RESULT`` is collected every 30 minutes. Every two hours, the interval shipped until now, is as long as
  the limit a log backup is held to, so half of each interval read a healthy schedule as late. Only that shipped
  interval is changed: one the node chose is the node's, and stays.

It brings the other engines to the same evidence: ``POSTGRES_BACKUP_LAST_RESULT``'s declaration asks for the log
backups and for where the copies stand, and is collected as often; ``BACKUP_LAST_RESULT``'s variant for an Oracle of
before 10g, which was a sentence saying why there was none, is the shipped file.

It has one list of the databases no backup is asked of, ``backup_policy.json``'s: ``reports_config.json``'s own, which
only the restore page read, is taken out.

It gives a restore drill one rule: ``restore_drill_policy.json`` states what a database never restored is worth.

A value the node states is kept. Values and rules only (R06/R07): the caller reads and writes the file.
"""

from __future__ import annotations

import copy
from typing import Any

from dbabrain.lib import backup_policy, store_reads_upgrade

POLICY = "backup_policy"
#: The restore page's own list of databases without a backup to miss, until 2.7.
EXEMPT_LIST = "backup_exempt_databases"
DRILL_POLICY, NEVER_DRILLED = "restore_drill_policy", "never_drilled_status"
#: The metrics whose grader and store reads 2.7 added.
GRADED = ("BACKUP_LAST_RESULT", "STORAGE_FILE_PLACEMENT", "PERFORMANCE_IO_LATENCY_INTERVAL")
#: The metrics collected at another interval, and the one each was shipped with until now.
SOONER = {"BACKUP_LAST_RESULT": 7200, "POSTGRES_BACKUP_LAST_RESULT": 3600}
#: The PostgreSQL half of the backup metric, and the file types it was shipped with until then.
POSTGRES, EARLIER_POSTGRES_TYPES = "POSTGRES_BACKUP_LAST_RESULT", "FULL_BASE,INCR_BASE"
#: The variant that said an Oracle of before 10g cannot be read, and the shipped one that reads it.
UNREAD_VARIANT, READ_VARIANT = "oracle_pre_10g_unsupported", "oracle_legacy_8i"


def state_policy(document: dict[str, Any], shipped: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The judgement fields of ``backup_policy.json`` at the shipped values, where the node states none."""
    policy, ours = document.get(POLICY), (shipped or {}).get(POLICY)
    if not isinstance(policy, dict) or not isinstance(ours, dict):
        return []
    changes = []
    for name in backup_policy.JUDGEMENT_FIELDS:
        if name not in policy:
            policy[name] = copy.deepcopy(ours[name])
            changes.append({"where": POLICY, "field": name, "value": f"{ours[name]} (the shipped value)"})
    return changes


def state_drill_policy(document: dict[str, Any], shipped: dict[str, Any] | None) -> list[dict[str, Any]]:
    """``defaults.never_drilled_status`` of ``restore_drill_policy.json`` at the shipped value, where none is stated."""
    ours = (((shipped or {}).get(DRILL_POLICY) or {}).get("defaults") or {}).get(NEVER_DRILLED)
    defaults = (document.get(DRILL_POLICY) or {}).get("defaults") if isinstance(document, dict) else None
    if not isinstance(defaults, dict) or not ours or NEVER_DRILLED in defaults:
        return []
    defaults[NEVER_DRILLED] = ours
    return [{"where": f"{DRILL_POLICY}.defaults", "field": NEVER_DRILLED, "value": f"{ours} (the shipped value)"}]


def drop_exempt_list(document: dict[str, Any], _shipped: dict[str, Any] | None) -> list[dict[str, Any]]:
    """``reports_config.json`` without ``backup_exempt_databases``: which databases a backup is asked of is
    ``backup_policy.json``'s, on every page. The names it held are said, for whoever wants one let off there too."""
    if not isinstance(document, dict) or EXEMPT_LIST not in document:
        return []
    names = document.pop(EXEMPT_LIST)
    return [{"where": "reports_config.json", "field": EXEMPT_LIST,
             "value": f"removed ({names}) - backup_policy.json says which databases a backup is asked of: its overrides "
                      "let one off, exclude_databases leaves one out"}]


def state_metrics(document: dict[str, Any], shipped: dict[str, Any] | None, *, take: bool) -> list[dict[str, Any]]:
    """The three metrics of ``metric_definitions.json`` read what they grade by, as the shipped catalogue states it.

    A value the node states - an interval, the file types asked for, a variant - is moved to the shipped one only with
    ``take``; without it that is an offer (``offered``) and nothing is written of it."""
    metrics = document.get("metrics") if isinstance(document, dict) else None
    if not isinstance(metrics, list):
        return []
    templates = {str(item.get("metric_code")): item for item in (shipped or {}).get("metrics") or []}
    changes: list[dict[str, Any]] = []
    for item in metrics:
        code = str(item.get("metric_code")) if isinstance(item, dict) else ""
        template = templates.get(code)
        if code == POSTGRES and template is not None:
            changes += _state_postgres(item, template, take=take)
        if code not in GRADED or template is None:
            continue
        where = f"metrics[{code}]"
        if "store_reads" not in item and "grader" not in item:
            item["store_reads"], item["grader"] = (copy.deepcopy(template[name]) for name in ("store_reads", "grader"))
            changes.append({"where": where, "field": "store_reads, grader",
                            "value": f"{template['grader']['file']} (the shipped declaration)"})
        if (item.get("grader") or {}).get("file") == template["grader"]["file"]:
            env = item.setdefault("collector_env", {})
            for name, value in template["collector_env"].items():
                if name not in env:
                    env[name] = copy.deepcopy(value)
                    changes.append({"where": f"{where}.collector_env", "field": name, "value": f"{value} (the shipped value)"})
        changes += _state_interval(item, template, take=take)
        changes += _state_read_variant(item, template, take=take)
        ours = {variant.get("file"): variant.get("sql_settings") for variant in template.get("variants") or []}
        for variant in item.get("variants") or []:
            settings = ours.get(variant.get("file")) if variant.get("file") else None
            for name, value in (settings or {}).items():
                if name not in (variant.get("sql_settings") or {}):
                    variant.setdefault("sql_settings", {})[name] = value
                    changes.append({"where": f"{where}.variants[{variant['file']}].sql_settings", "field": name,
                                    "value": f"{value} (the shipped value)"})
    if any(not change.get("offered") for change in changes):
        changes += store_reads_upgrade.state_cap(document, shipped)
    return changes


def _offer(where: str, field: str, *, shipped: Any, stated: Any) -> list[dict[str, Any]]:
    """A value this version ships and the node states otherwise: said, not written."""
    return [{"where": where, "field": field, "value": f"{shipped} (the shipped value)", "stated": str(stated), "offered": True}]


def _state_interval(item: dict[str, Any], template: dict[str, Any], *, take: bool) -> list[dict[str, Any]]:
    """The shipped interval where the node has the earlier shipped one: written with ``take``, else offered."""
    code, window = str(item.get("metric_code")), item.get("time_window")
    earlier = SOONER.get(code)
    if earlier is None or not isinstance(window, dict) or window.get("repeat_interval") != earlier:
        return []
    if not take:
        return _offer(f"metrics[{code}].time_window", "repeat_interval",
                      shipped=template["time_window"]["repeat_interval"], stated=earlier)
    window["repeat_interval"] = template["time_window"]["repeat_interval"]
    return [{"where": f"metrics[{code}].time_window", "field": "repeat_interval",
             "value": f"{window['repeat_interval']} (was the earlier shipped {earlier})"}]


def _state_read_variant(item: dict[str, Any], template: dict[str, Any], *, take: bool) -> list[dict[str, Any]]:
    """The shipped variant in the place of the one that said the releases it covers cannot be read: with ``take``, else offered."""
    variants = item.get("variants") or []
    shipped = next((one for one in template.get("variants") or [] if one.get("name") == READ_VARIANT), None)
    at = next((index for index, one in enumerate(variants)
               if one.get("name") == UNREAD_VARIANT and one.get("supported") is False), None)
    if shipped is None or at is None:
        return []
    if not take:
        return _offer(f"metrics[{item.get('metric_code')}].variants", READ_VARIANT, shipped=shipped["file"], stated=UNREAD_VARIANT)
    variants[at] = copy.deepcopy(shipped)
    return [{"where": f"metrics[{item.get('metric_code')}].variants", "field": READ_VARIANT,
             "value": f"{shipped['file']} (was {UNREAD_VARIANT}: no SQL for these releases)"}]


def _state_postgres(item: dict[str, Any], template: dict[str, Any], *, take: bool) -> list[dict[str, Any]]:
    """What the shipped declaration asks of the catalog and the node's does not; its own values are kept."""
    where, reads, changes = f"metrics[{POSTGRES}]", item.get("store_reads"), []
    if not isinstance(reads, dict) or (item.get("grader") or {}).get("file") != template["grader"]["file"]:
        return []  # Step store-reads gives a node of before 2.2.0 the whole declaration; another grader is the node's.
    for name in ("items", "fields"):
        missing = [one for one in template["store_reads"][name] if one not in (reads.get(name) or [])]
        if missing and reads.get(name) is not None:
            reads[name] = [*reads[name], *missing]
            changes.append({"where": f"{where}.store_reads", "field": name, "value": f"added {', '.join(missing)}"})
    env = item.get("collector_env") or {}
    shipped = template["collector_env"]["CATALOG_FILE_TYPES"]
    if env.get("CATALOG_FILE_TYPES") == EARLIER_POSTGRES_TYPES and not take:
        changes += _offer(f"{where}.collector_env", "CATALOG_FILE_TYPES", shipped=shipped, stated=EARLIER_POSTGRES_TYPES)
    elif env.get("CATALOG_FILE_TYPES") == EARLIER_POSTGRES_TYPES:
        env["CATALOG_FILE_TYPES"] = shipped
        changes.append({"where": f"{where}.collector_env", "field": "CATALOG_FILE_TYPES",
                        "value": f"{shipped} (was the earlier shipped {EARLIER_POSTGRES_TYPES})"})
    return changes + _state_interval(item, template, take=take)
