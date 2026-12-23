from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class SlaPolicy:
    """A Service Level Agreement: a scope (which instances) + a Service Level Objective
    (``objective_percent`` over ``window_hours``) evaluated against a Service Level
    Indicator computed purely from collected ``metric_results`` rows.

    Scope selects the *population of instances* the policy applies to — either explicit
    ``target_ids`` or, more commonly, every target of a ``db_types``. By default the SLO is
    evaluated **per instance** (one result per ``target_id``), because an SLA belongs to a
    specific service, not a lumped fleet. Set ``aggregate=True`` only for a deliberate
    fleet-wide number.
    """

    policy_id: str
    name: str
    metric_codes: tuple[str, ...] = ()
    objective_percent: float = 99.0
    target_ids: tuple[str, ...] = ()
    db_types: tuple[str, ...] = ()
    window_hours: int = 24
    good_statuses: tuple[str, ...] = ("OK", "LOGGING")
    # Below this much error budget remaining, a still-passing SLO is flagged AT_RISK.
    at_risk_budget_percent: float = 25.0
    aggregate: bool = False
    category: str = ""
    description: str = ""
    sli_code: str = ""
    aggregation: str = "success_ratio"
    #: Which question this policy answers. One row-weighted ratio cannot answer every question,
    #: and using it for all of them is how "one superuser role warning plus one good row" became
    #: "50% security compliance", and how 3,377 stale-statistics rows became "4.09% maintenance".
    #:
    #: * ``time_slo`` — the fraction of the window the service was good. Availability,
    #:   connectivity, saturation, latency. The only model where a percentage of
    #:   samples means anything, because the samples are time.
    #: * ``current_state`` — is it compliant *now*? Only the newest cycle is read. Reboot pending,
    #:   security configuration, service state, latest CHECKDB. A config that was wrong for six
    #:   days and is right now is compliant; averaging it over the window answers no useful
    #:   question.
    #: * ``finding_inventory`` — how many distinct things are affected? Stale statistics,
    #:   fragmented indexes, risky roles, failed jobs. Counts distinct ``metric_item`` values in
    #:   the newest cycle, so repeated snapshots of the same 1,503 objects count once, not
    #:   3,377 times.
    #: * ``backup_rpo`` — are backups fresh enough against data/backup_policy.json? Evaluates the
    #:   newest cycle of backup rows per database and required backup type against warn and
    #:   critical RPO limits.
    #: * ``restore_drill`` — have backups been proven restorable within target RTO? Evaluates
    #:   backup_restore_history rows per database against data/restore_drill_policy.json and
    #:   an rto_target_seconds threshold.
    policy_model: str = "time_slo"
    comparison_operator: str = ">="
    target_value: float | None = None
    unit: str = "percentage"
    minimum_sample_count: int = 1
    expected_collection_interval_seconds: int | None = None
    freshness_threshold_seconds: int | None = None
    missing_data_policy: str = "unknown"
    required: bool = True
    maintenance_windows: tuple[tuple[str, str], ...] = ()
    percentile: float = 95.0
    rto_target_seconds: int | None = None
    burn_rate_alerts: tuple[dict[str, Any], ...] = ()
    calendar_month_report: bool = False
    #: Which databases a counting policy counts (``dbabrain.lib.sla_scope``): ``"user"`` leaves the
    #: engine's system databases out of the count and reports them on a line of their own, ``"all"``
    #: counts every item. Stated in the file on every current_state / finding_inventory policy.
    database_scope: str = "all"
    #: 2.1.0 (``dbabrain.lib.sla_tiers``): grade each unit against its tier's objective rather than
    #: ``objective_percent`` / ``rto_target_seconds``. Stated on every minutes and restore_drill policy.
    objective_from_tier: bool = False
    #: 2.7.0.54: the ``metric_value``s that say there is nothing of this kind on the target - neither good nor bad. A target
    #: with no other sample is not judged.
    not_applicable_values: tuple[str, ...] = ()
    #: 2.7.0.47: measured and shown, nobody fails it - each result is REPORTED with what it would have been. For an
    #: objective every unit misses: it says something of the objective, and holds every system red beside the ones that moved.
    report_only: bool = False
    #: 2.1.0: a minute in which the instance refused every connection while the collector reached
    #: another target the same way counts as down, not as unobserved. Stated on every minutes policy.
    unreachable_is_down: bool = False
    #: 2.2: where the SLI is read. ``metric_results`` (every policy before 2.2) or ``sql_runs`` - the runs of the
    #: SQL tasks named in ``sql_codes`` (``dbabrain.sla.sql_run_sli``): a probe or a check that is a SQL task is
    #: graded like any other objective, SLO, error budget, tiers and burn rate, with no metric made for one server.
    sli_source: str = "metric_results"
    #: With ``sli_source: sql_runs``: the tasks, by ``sql_code`` as ``sql_commands.json`` names them.
    sql_codes: tuple[str, ...] = ()
    #: With ``sli_source: sql_runs``: only these servers' targets of the tasks; empty is every active target.
    server_ids: tuple[str, ...] = ()


# SlaPolicyResult, SlaValidationSummary and state_key moved to dbabrain/common/sla_results.py when
# the SLA store moved to common (common may not import an app). Re-exported here so the app's own
# imports, and the tests that import them from this module, keep working.
from dbabrain.db.sla_results import (  # noqa: E402,F401 - re-exported for compatibility
    SlaPolicyResult,
    SlaValidationSummary,
    state_key,
)
