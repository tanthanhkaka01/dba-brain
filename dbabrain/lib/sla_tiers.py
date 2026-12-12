"""Service tiers for the SLA, and the rule that makes an unreachable minute downtime (2.1.0).

**Tiers.** One availability objective, one RTO and one drill age for every database judged a lab VM by
production's numbers and gave a 5 GB and a 500 GB database the same two hours (audit 2026-12-11, gaps 1
and 2; AWS REL13-BP01 tiers recovery objectives by business impact). ``data/sla_policies.json`` states:

* ``tiers`` - ``{name: tier}``, each tier stating every field of :data:`TIER_FIELDS`. An
  ``availability_objective_percent`` of ``null`` is a tier that is *reported, never judged* (non-production).
* ``tier_assignments`` - ``[{server_id, tier, note}]``: which tier each inventory instance is in. The
  code supplies no tier (rules R50): a unit nobody assigned reads *not judged: no tier*, never "tier 2".

A policy uses them only when it says so - ``objective_from_tier: true`` - and a policy of the kinds tiers
apply to must state that switch (:func:`needs_tier_switch`); ``upgrade-config``'s step ``sla-tiers``
writes ``false``, the policy's own objective as before, so an upgrade changes no verdict by itself.

**Unreachable is down** (``unreachable_is_down``, the same kinds of policy, the same upgrade). Every cloud
database SLA counts a minute in which no connection succeeds as downtime (RDS, Aurora, Cloud SQL, Azure
SQL). dbabrain dropped such a minute as *unobserved*: on 2026-12-07 06:11-06:20Z a production SQL Server restarted twice
for a cumulative update, eight minutes refused every connection, and INSTANCE_AVAILABILITY_30D still read
100.0 %. The distinction it protected is right - a broken monitor is not a broken database - so a minute
is **down** only when all three hold (:func:`is_down_minute`):

1. every sample of the minute is a connect-phase failure (``CONNECT_PHASE_ERROR_TYPES``: the instance
   refused, timed out, or refused the login) - a query or permission failure means it answered;
2. no sample of the minute is good;
3. **the collector was working in that minute**: another target reached *the same way*
   (:func:`access_route` - direct, or through one named bridge) answered in the same minute.

Anything else stays unobserved: the worker down (no rows at all), no key or no secret (every target fails
at once, so no peer answered), the legacy Oracle bridge down (both 8i targets fail through it - on
2026-11-20 it timed out for 21 hours and its rows say CONNECT_FAILED, because its error carries the word
"timed out"), a script error (QUERY_FAILED). The cost: an estate with one target per route never counts
a down minute, and two instances down at the same moment through the one bridge are unobserved.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

TIERS_FIELD = "tiers"
ASSIGNMENTS_FIELD = "tier_assignments"
TIERED_FIELD = "objective_from_tier"
UNREACHABLE_FIELD = "unreachable_is_down"

#: Every field a tier states; all required, ``availability_objective_percent`` may be ``null``.
TIER_FIELDS: tuple[str, ...] = (
    "display_name",
    "availability_objective_percent",
    "rpo_objective_minutes",
    "rto_objective_seconds",
    "restore_drill_max_age_hours",
    "burn_rate_alerts",
    "note",
)
#: What a firing burn pair becomes for a unit of the tier: as the policy says, a ticket at most, nothing.
BURN_MODES: tuple[str, ...] = ("page", "ticket", "none")
#: The fields of one ``tier_assignments`` record.
ASSIGNMENT_FIELDS: tuple[str, ...] = ("server_id", "tier", "note")

#: The ``error_type`` values that can only come from never having reached the instance - the same two
#: :data:`dbabrain.lib.event_policy.CONNECT_PHASE_ERROR_TYPES` names (lib imports nothing from dbabrain;
#: a guard holds the two equal).
DOWN_ERROR_TYPES: tuple[str, ...] = ("CONNECT_FAILED", "AUTH_FAILED")

#: The value a policy that stated neither switch had been judged with - ``upgrade-config`` writes it.
EARLIER_SWITCH = False


@dataclass(frozen=True)
class Tier:
    name: str
    display_name: str
    availability_objective_percent: float | None
    rpo_objective_minutes: float
    rto_objective_seconds: float
    restore_drill_max_age_hours: float
    burn_rate_alerts: str
    note: str = ""

    @property
    def report_only(self) -> bool:
        """True for a tier whose availability is measured and shown, never judged."""
        return self.availability_objective_percent is None


@dataclass(frozen=True)
class TierConfig:
    tiers: dict[str, Tier]
    #: ``server_id`` -> tier name.
    assignments: dict[str, str]

    def tier_of(self, server_id: str) -> Tier | None:
        name = self.assignments.get(str(server_id or "").strip())
        return self.tiers.get(name) if name else None


def needs_tier_switch(policy_model: str, aggregation: str) -> bool:
    """True for the policies tiers apply to: availability counted in minutes, and restore drills."""
    model = str(policy_model or "time_slo").strip().lower()
    return model == "restore_drill" or (model == "time_slo" and str(aggregation or "").strip().lower() == "minutes")


def needs_down_rule(policy_model: str, aggregation: str) -> bool:
    """True for the policies that count minutes, the only ones a minute can be down in."""
    return (str(policy_model or "time_slo").strip().lower() == "time_slo"
            and str(aggregation or "").strip().lower() == "minutes")


def parse_switch(raw: dict[str, Any], field: str, *, policy_id: str, required: bool) -> bool:
    """A policy's ``true`` / ``false`` switch; refused by name when required and not stated."""
    value = raw.get(field)
    if value is None:
        if required:
            raise ValueError(
                f"SLA policy {policy_id} must state {field}: true or false. upgrade-config writes "
                f"{str(EARLIER_SWITCH).lower()}, how it was judged before 2.1.0, into a policy that states none.")
        return EARLIER_SWITCH
    if not isinstance(value, bool):
        raise ValueError(f"SLA policy {policy_id} {field} must be true or false, got {value!r}.")
    return value


def parse_tiers(document: Any) -> TierConfig:
    """The ``tiers`` and ``tier_assignments`` of an ``sla_policies.json`` document.

    Absent blocks are an empty config, not an error: no policy may then grade by tier, and each that tries
    says so per unit. A block that is present is checked whole - a tier missing a field, an assignment
    naming a tier that does not exist, or one server assigned twice is refused by name.
    """
    if not isinstance(document, dict):
        return TierConfig(tiers={}, assignments={})
    raw_tiers = document.get(TIERS_FIELD)
    tiers: dict[str, Tier] = {}
    if raw_tiers is not None:
        if not isinstance(raw_tiers, dict):
            raise ValueError(f"sla_policies.json {TIERS_FIELD} must be an object of tiers by name.")
        for name, raw in raw_tiers.items():
            if str(name).startswith("_"):
                continue
            tiers[str(name)] = _parse_tier(str(name), raw)
    raw_assignments = document.get(ASSIGNMENTS_FIELD)
    assignments: dict[str, str] = {}
    if raw_assignments is not None:
        if not isinstance(raw_assignments, list):
            raise ValueError(f"sla_policies.json {ASSIGNMENTS_FIELD} must be an array of records.")
        for index, item in enumerate(raw_assignments):
            if not isinstance(item, dict):
                raise ValueError(f"sla_policies.json {ASSIGNMENTS_FIELD}[{index}] must be an object.")
            server_id = str(item.get("server_id") or "").strip()
            tier = str(item.get("tier") or "").strip()
            if not server_id or not tier:
                raise ValueError(f"sla_policies.json {ASSIGNMENTS_FIELD}[{index}] must state server_id and tier.")
            if tier not in tiers:
                raise ValueError(f"sla_policies.json {ASSIGNMENTS_FIELD}[{index}] ({server_id}) names tier "
                                 f"{tier!r}, which {TIERS_FIELD} does not define.")
            if server_id in assignments:
                raise ValueError(f"sla_policies.json {ASSIGNMENTS_FIELD} assigns {server_id} twice.")
            assignments[server_id] = tier
    return TierConfig(tiers=tiers, assignments=assignments)


def _parse_tier(name: str, raw: Any) -> Tier:
    if not isinstance(raw, dict):
        raise ValueError(f"SLA tier {name} must be an object.")
    missing = [field for field in TIER_FIELDS if field not in raw]
    if missing:
        raise ValueError(f"SLA tier {name} must state {', '.join(missing)}.")
    availability = raw["availability_objective_percent"]
    if availability is not None:
        availability = _number(name, "availability_objective_percent", availability)
        if not 0 < availability < 100:
            raise ValueError(f"SLA tier {name} availability_objective_percent must be above 0 and below 100, or null.")
    burn = str(raw["burn_rate_alerts"] or "").strip().lower()
    if burn not in BURN_MODES:
        raise ValueError(f"SLA tier {name} burn_rate_alerts must be one of {', '.join(BURN_MODES)}.")
    values = {field: _number(name, field, raw[field]) for field in
              ("rpo_objective_minutes", "rto_objective_seconds", "restore_drill_max_age_hours")}
    for field, value in values.items():
        if value <= 0:
            raise ValueError(f"SLA tier {name} {field} must be above 0.")
    return Tier(name=name, display_name=str(raw["display_name"] or name),
                availability_objective_percent=availability, burn_rate_alerts=burn,
                note=str(raw.get("note") or ""), **values)


def _number(name: str, field: str, value: Any) -> float:
    if isinstance(value, bool):
        raise ValueError(f"SLA tier {name} {field} must be a number.")
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ValueError(f"SLA tier {name} {field} must be a number.") from None


def access_route(record: Any) -> str:
    """How the collector reaches an instance, from its inventory record: ``direct``, or the method and,
    for a bridge (``api``), the bridge it goes through. Two targets on one route fail together when the
    route breaks, so only a target on the same route can prove the collector was working."""
    sql_access = record.get("sql_access") if isinstance(record, dict) else None
    sql_access = sql_access if isinstance(sql_access, dict) else {}
    method = str(sql_access.get("method") or "direct").strip().lower() or "direct"
    if method == "api":
        return f"api {str(sql_access.get('bridge_url') or '').strip()}"
    return method


def is_down_minute(route: str, peers_reached: list[tuple[str, str]], *, target_id: str) -> bool:
    """Condition 3 of the rule: a failure-only minute is down when another target on the same route
    answered in it. ``peers_reached`` is ``[(peer_target_id, peer_route)]`` for the minute; a target
    whose route is unknown (not in the inventory) proves nothing."""
    if not route:
        return False
    return any(peer != target_id and peer_route == route for peer, peer_route in peers_reached)


def burn_alert_for(tier: Tier | None, firing: str) -> str:
    """The burn alert a unit of ``tier`` raises when ``firing`` (``page`` / ``ticket`` / "") fired."""
    if not firing or tier is None:
        return firing
    if tier.burn_rate_alerts == "none":
        return ""
    if tier.burn_rate_alerts == "ticket":
        return "ticket"
    return firing


def state_tiers(document: dict[str, Any], shipped: Any = None) -> list[dict[str, Any]]:
    """``upgrade-config``'s step ``sla-tiers``: the changes made to one ``sla_policies.json`` document.

    Each policy of the kinds the switches apply to is given ``objective_from_tier`` and
    ``unreachable_is_down`` at ``false`` where it states none - judged as it was. A file with no ``tiers``
    is given the shipped tiers (definitions only; they grade nothing until a policy and an assignment use
    them), and one with no ``tier_assignments`` an empty list: which tier an instance is in is the
    operator's to say, never guessed from its name or environment.
    """
    changes: list[dict[str, Any]] = []
    if not isinstance(document, dict):
        return changes
    items = document.get("sla_policies")
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        model = str(item.get("policy_model") or "time_slo")
        aggregation = str(item.get("aggregation") or item.get("aggregation_method") or "")
        wanted = []
        if needs_tier_switch(model, aggregation):
            wanted.append(TIERED_FIELD)
        if needs_down_rule(model, aggregation):
            wanted.append(UNREACHABLE_FIELD)
        for field in wanted:
            if field in item:
                continue
            item[field] = EARLIER_SWITCH
            changes.append({"where": f"sla_policies[{item.get('policy_id')}]", "field": field,
                            "value": "false (how it was judged before 2.1.0)"})
    if TIERS_FIELD not in document:
        shipped_tiers = shipped.get(TIERS_FIELD) if isinstance(shipped, dict) else None
        if isinstance(shipped_tiers, dict):
            document[TIERS_FIELD] = shipped_tiers
            changes.append({"where": "sla_policies.json", "field": TIERS_FIELD,
                            "value": "the shipped tiers (" + ", ".join(
                                name for name in shipped_tiers if not str(name).startswith("_")) + ")"})
    if ASSIGNMENTS_FIELD not in document:
        document[ASSIGNMENTS_FIELD] = []
        changes.append({"where": "sla_policies.json", "field": ASSIGNMENTS_FIELD,
                        "value": "[] - no instance is assigned a tier until the operator says which"})
    return changes
