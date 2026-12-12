"""Which databases a per-database SLA policy counts - its ``database_scope`` (1.525).

On one SQL Server's page (2026-12-10) the CHECKDB row read 3 / 8: the five databases its backups protect
were all stale (last CHECKDB 121 days before), and master, model and msdb - never checked, and read
as LOGGING, which the policy counts as good - made up the 3 good and the 8. The operator counts five.
A policy that counts the items of its newest cycle therefore **states** which databases it counts,
in ``data/sla_policies.json``; the code supplies no default (rules R50):

* ``"user"`` - the instance's own databases. The engine's system databases are left out of the count
  and reported on a line of their own, so nothing measured disappears.
* ``"all"`` - every item the metric returned, as these policies counted until 2.1.0.

``COUNTING_MODELS`` are the models that count items (``current_state``, ``finding_inventory``): a
``time_slo`` counts samples of time, ``backup_rpo`` judges the databases ``backup_policy.json``
names, ``restore_drill`` the drills - none of them counts a metric's database items.

The system databases are a fact of each engine, so they are written here once; ``common.db_catalog``
asks the SQL Server instance itself (``database_id <= 4``), which the SLA, reading stored samples,
cannot.
"""
from __future__ import annotations

from typing import Any

FIELD = "database_scope"
DATABASE_SCOPES = ("all", "user")
COUNTING_MODELS = ("current_state", "finding_inventory")
#: The value a policy that stated none had been counting with - written into the record by
#: ``upgrade-config``'s step ``sla-database-scope``, so an upgrade changes no verdict by itself.
EARLIER_SCOPE = "all"

SYSTEM_DATABASES: dict[str, frozenset[str]] = {
    "sqlserver": frozenset({"master", "model", "msdb", "tempdb"}),
    "postgresql": frozenset({"postgres", "template0", "template1"}),
    "postgres": frozenset({"postgres", "template0", "template1"}),
    "mysql": frozenset({"information_schema", "mysql", "performance_schema", "sys"}),
    "oracle": frozenset({"cdb$root", "pdb$seed"}),
}


def needs_scope(policy_model: str) -> bool:
    """True when a policy of this model must state its ``database_scope``."""
    return str(policy_model or "").strip().lower() in COUNTING_MODELS


def parse_scope(raw: dict[str, Any], *, policy_id: str, policy_model: str) -> str:
    """The policy's stated scope; a counting policy that states none, or an unknown value, is refused."""
    value = raw.get(FIELD)
    if value is None:
        if needs_scope(policy_model):
            raise ValueError(
                f"SLA policy {policy_id} is a {policy_model} and must state {FIELD}: "
                f'"user" (the instance\'s own databases; the system ones on a line of their own) or '
                f'"all" (every item the metric returns). upgrade-config writes "{EARLIER_SCOPE}", '
                "how it counted before 2.1.0, into a policy that states none.")
        return EARLIER_SCOPE
    text = str(value).strip().lower()
    if text not in DATABASE_SCOPES:
        raise ValueError(f"SLA policy {policy_id} has invalid {FIELD}: {value!r}. "
                         f"Expected one of {', '.join(DATABASE_SCOPES)}.")
    return text


def item_database(metric_item: str) -> str:
    """The database a metric item names: the item itself (``msdb``) or its last part
    (``PLACEMENT | ACME_PROD``) - the two shapes the per-database collectors write."""
    text = str(metric_item or "").strip()
    return text.rsplit("|", 1)[-1].strip() if "|" in text else text


def is_system_database(db_type: str, metric_item: str) -> bool:
    """True when the item is one of the engine's own databases."""
    names = SYSTEM_DATABASES.get(str(db_type or "").strip().lower())
    return bool(names) and item_database(metric_item).lower() in names


def state_database_scope(document: dict[str, Any], _shipped: Any = None) -> list[dict[str, Any]]:
    """Write ``database_scope: "all"`` into each counting policy that states none; the changes made.

    ``upgrade-config``'s step: a node's own policies keep counting as they did, and the operator
    chooses ``"user"`` per policy afterwards. A policy that states a scope is left as it is.
    """
    changes: list[dict[str, Any]] = []
    items = document.get("sla_policies") if isinstance(document, dict) else None
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or FIELD in item:
            continue
        if not needs_scope(str(item.get("policy_model") or "time_slo")):
            continue
        item[FIELD] = EARLIER_SCOPE
        changes.append({"where": f"sla_policies[{item.get('policy_id')}]", "field": FIELD,
                        "value": f"{EARLIER_SCOPE} (how it counted before 2.1.0)"})
    return changes
