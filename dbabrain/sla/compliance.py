from __future__ import annotations

import sqlite3
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from dbabrain.lib import sla_scope, sla_tiers
from dbabrain.lib import timezone as timezone_lib
from dbabrain.lib.rows import row_text
from dbabrain.sla.models import SlaPolicy, SlaPolicyResult, SlaValidationSummary
from dbabrain.sla.storage import SlaStore


# Placeholder target_id for an aggregate (fleet-wide) result or a policy with no samples.
AGGREGATE_TARGET = "*"


def validate_sla_policies(
    *,
    sqlite_path: str | Path,
    policies: list[SlaPolicy],
    window_end: str | None = None,
    data_dir: str | Path | None = None,
    tiers: sla_tiers.TierConfig | None = None,
) -> SlaValidationSummary:
    """For each policy, compute the SLI per instance from ``metric_results`` and evaluate it
    against the policy's SLO. Pure read: this never connects to a monitored database and never
    writes. Persisting the returned summary is the caller's job (see ``SlaStore.save_summary``).

    ``data_dir`` is where the enabled-target inventory is read from, because the evaluated
    population comes from the inventory rather than from whichever samples are in the window
    (see :func:`_expected_scope`). It is a parameter rather than a module default so a caller
    evaluating a synthetic store is not silently measured against the production estate.

    ``tiers`` (``policies.load_sla_tiers``, the same file as the policies) is what a policy with
    ``objective_from_tier`` grades each unit against; ``None`` is no tier for anyone, and each unit of
    such a policy then says so instead of borrowing a number.
    """
    end_dt = _parse_time(window_end) if window_end else datetime.now(timezone.utc)
    end_text = _format_time(end_dt)

    # No policies is not a pass. With an empty list nothing is evaluated, `required_failure` is
    # False because there is nothing to fail, and the summary fell out of that as **PASSED** - a
    # green SLA page over an estate nobody has written a single objective for. A missing policy
    # file must never make a page say something false (audit of 2026-09-14): "no rule required this" and
    # "no rule exists" must never produce the same sentence, and the most dangerous configuration
    # state a monitoring tool can be in must not render as its healthiest answer.
    if not policies:
        return SlaValidationSummary(
            status="NOT_CONFIGURED", policy_count=0, result_count=0, passed_count=0,
            at_risk_count=0, failed_count=0, no_data_count=0, window_end=end_text, results=(),
            reason=("no SLA policy is configured: data/sla_policies.json is absent, empty, or "
                    "every policy in it is inactive. Nothing was measured, so nothing is "
                    "compliant - this is unjudged, not a pass."),
        )

    store = SlaStore(sqlite_path)
    results: list[SlaPolicyResult] = []
    for policy in policies:
        results.extend(_evaluate_policy(store=store, policy=policy, window_end=end_dt,
                                        data_dir=data_dir, tiers=tiers))
    results_tuple = tuple(results)
    passed_count = sum(1 for result in results_tuple if result.status == "PASSED")
    at_risk_count = sum(1 for result in results_tuple if result.status == "AT_RISK")
    failed_count = sum(1 for result in results_tuple if result.status == "FAILED")
    no_data_count = sum(1 for result in results_tuple if result.status == "NO_DATA")
    burning_count = sum(1 for result in results_tuple if result.status == "BURNING")
    required_failure = any(result.required and result.status in {"FAILED", "NO_DATA", "STALE", "INSUFFICIENT_DATA", "NOT_CONFIGURED"} for result in results_tuple)
    status = "FAILED" if required_failure else "PASSED"

    # An install with no targets has nothing to be compliant about, and saying FAILED there is the
    # rule this project already has: "not configured" is a state, not a failure, and a default
    # schedule that errors every cycle on a correct install teaches its reader to ignore the log.
    #
    # Measured on 2026-09-10, on a root that had only ever run `init`: five required policies, all
    # NO_DATA because nothing has ever been collected, summary FAILED, `sla validate` exit 1 - and
    # `APP-SLA-VALIDATE` is in the shipped schedule, so a new user's first day is a failing app
    # command every cycle.
    #
    # The discriminator is **configured targets**, not "are all the results NO_DATA". On a running
    # estate every result going NO_DATA means collection has stopped, which is exactly the outage
    # this must keep reporting as FAILED. No targets at all is a different fact.
    if _no_targets_configured(data_dir) and not any(
            result.status in {"PASSED", "AT_RISK", "FAILED"} for result in results_tuple):
        status = "NO_DATA"
    return SlaValidationSummary(
        status=status,
        policy_count=len(policies),
        result_count=len(results_tuple),
        passed_count=passed_count,
        at_risk_count=at_risk_count,
        failed_count=failed_count,
        no_data_count=no_data_count,
        window_end=end_text,
        results=results_tuple,
        burning_count=burning_count,
    )


def _no_targets_configured(data_dir: str | Path | None = None) -> bool:
    """True when the inventory names no enabled target, so there is nothing to measure.

    Read rather than inferred from the results: "nothing is configured" and "everything stopped
    reporting" both produce a page of NO_DATA, and only one of them is an incident.
    """
    from dbabrain.lib import data_sources

    try:
        instances = data_sources.load_db_instances(data_dir)
    except Exception:  # noqa: BLE001 - an unreadable inventory is not a reason to claim FAILED.
        return False
    return not any(record.get("enabled", True) for record in instances
                   if isinstance(record, dict))


def _evaluate_policy(*, store: SlaStore, policy: SlaPolicy, window_end: datetime,
                     data_dir: str | Path | None = None,
                     tiers: sla_tiers.TierConfig | None = None) -> list[SlaPolicyResult]:
    from dataclasses import replace

    unit = count_unit(policy)
    results = [replace(result, count_unit=unit)
               for result in _evaluate_policy_results(store=store, policy=policy, window_end=window_end,
                                                      data_dir=data_dir, tiers=tiers)]
    return [_reported(result) for result in results] if policy.report_only else results


def _reported(result: SlaPolicyResult) -> SlaPolicyResult:
    """A result of a policy nobody is held to (``report_only``): what was measured, and what it would have been. One with
    nothing to judge - no data, not configured - says that as before."""
    from dataclasses import replace

    if result.status not in ("PASSED", "AT_RISK", "BURNING", "FAILED"):
        return result
    return replace(result, status="REPORTED", required=False, compliant=None, burn_alert="",
                   reason=f"Reported, not held to its objective (report_only): it would be {result.status}. {result.reason}".strip())


def _evaluate_policy_results(*, store: SlaStore, policy: SlaPolicy, window_end: datetime,
                             data_dir: str | Path | None = None,
                             tiers: sla_tiers.TierConfig | None = None) -> list[SlaPolicyResult]:
    if policy.sli_source == "sql_runs":
        # 2.2: graded from the runs of SQL tasks, not from metric samples (dbabrain.sla.sql_run_sli).
        from dbabrain.sla import sql_run_sli

        return sql_run_sli.evaluate(store=store, policy=policy, window_end=window_end, data_dir=data_dir,
                                    tiers=tiers)
    if policy.policy_model == "restore_drill":
        return _evaluate_restore_drill_policy(store=store, policy=policy, window_end=window_end, data_dir=data_dir,
                                              tiers=tiers)
    if policy.policy_model == "backup_rpo":
        return _evaluate_backup_rpo_policy(store=store, policy=policy, window_end=window_end, data_dir=data_dir)
    window_start = window_end - timedelta(hours=policy.window_hours)
    start_text = _format_time(window_start)
    end_text = _format_time(window_end)
    expected, expected_servers = _expected_scope(policy, data_dir=data_dir)
    if policy.aggregation == "minutes":
        return _evaluate_minutes_policy(
            store=store,
            policy=policy,
            window_start=window_start,
            window_end=window_end,
            start_text=start_text,
            end_text=end_text,
            expected=expected,
            expected_servers=expected_servers,
            data_dir=data_dir,
            tiers=tiers,
        )
    rows = store.fetch_metric_samples(
        target_ids=policy.target_ids,
        server_ids=tuple(expected_servers),
        db_types=policy.db_types,
        metric_codes=policy.metric_codes,
        window_start=start_text,
        window_end=end_text,
    )
    rows, unasked = _without_unasked(rows, data_dir=data_dir)
    rows, nothing_there = _without_nothing_to_judge(rows, policy=policy)
    if policy.aggregate:
        # One deliberate fleet-wide number across every instance in scope.
        return [_build_result(policy, AGGREGATE_TARGET, rows, start_text, end_text)]

    # The population comes from the enabled inventory, not from whichever samples happen to be in
    # the window. Grouping only the returned rows made the evaluated set move on its own: between
    # runs #688 and #689 five targets reappeared and the totals jumped 204 -> 288 results and
    # 57 -> 79 failures, which read as 22 new incidents and was a population change. It also cut
    # both ways - a target with no qualifying sample simply vanished from the policy instead of
    # saying so, and a target whose metrics had been switched off kept being evaluated for another
    # seven days off its historical samples.
    grouped: dict[str, list[sqlite3.Row]] = {target_id: [] for target_id in expected}
    for row in rows:
        target_id = str(row["target_id"] or "")
        if expected and target_id not in grouped:
            # Samples from a target that is no longer enabled (or no longer in scope). Its
            # history stays in the store; it just stops producing a verdict the moment it is
            # switched off, rather than when its last sample ages out.
            continue
        grouped.setdefault(target_id, []).append(row)
    if not expected:
        # No inventory to say who is in scope: a target whose every sample was left out above was still seen.
        for target_id in {*unasked, *nothing_there}:
            grouped.setdefault(target_id, [])

    if not grouped:
        # Nothing in scope at all -> one visible row so the policy does not disappear silently.
        return [_build_result(policy, AGGREGATE_TARGET, [], start_text, end_text)]
    results = []
    for target_id, target_rows in sorted(grouped.items()):
        result = _build_result(policy, target_id, target_rows, start_text, end_text)
        if not target_rows and target_id in unasked:
            result = _nothing_asked(result)
        elif not target_rows and target_id in nothing_there:
            result = _nothing_there(result, nothing_there[target_id])
        results.append(result)
    return results


def _without_nothing_to_judge(rows: list, *, policy: SlaPolicy) -> tuple[list, dict[str, str]]:
    """``rows`` without the samples whose value says there is nothing of this kind on the target
    (``not_applicable_values``), and ``{target_id: that value}``.

    ``BACKUP_JOB_STATUS`` answers ``NOT_FOUND`` where no Agent job backs anything up. Read as a good sample, the backup
    job SLO passed 688 of 688 on four servers with no backup job at all (2.7.0.54, SL-5)."""
    values = {value.upper() for value in policy.not_applicable_values}
    if not values:
        return rows, {}
    kept, found = [], {}
    for row in rows:
        value = str(row["metric_value"] or "").strip().upper()
        if value in values:
            found[str(row["target_id"] or "")] = value
        else:
            kept.append(row)
    return kept, found


def _nothing_there(result: SlaPolicyResult, value: str) -> SlaPolicyResult:
    """A target on which the policy's metrics found nothing to judge: neither met nor missed, and not missing data."""
    from dataclasses import replace

    return replace(result, status="NOT_CONFIGURED", compliant=None, required=False,
                   reason=f"not applicable: every sample of {result.target_id.split('/', 1)[0]} reads {value}")


def _without_unasked(rows: list, *, data_dir: str | Path | None = None) -> tuple[list, set[str]]:
    """``rows`` without the backup ages and results of databases no backup is asked of, and the targets that had any.

    The collector grades a backup's age by its own hours and knows no policy, so on 2026-12-22 ALL_BACKUP_HEALTH_7D
    failed a server whose five databases were backed up every 15 minutes: 504 of its 521 bad samples were master, model
    and msdb, which ``backup_policy.json`` asks no backup of - while its page and ALL_BACKUP_RPO_24H said within policy
    (2.7.0.46).
    """
    from dbabrain.lib import backup_policy, data_sources

    codes = {*backup_policy.BACKUP_LAST_RESULT_CODES, "BACKUP_AGE"}
    if not any(str(row["metric_code"]) in codes for row in rows):
        return rows, set()
    document = data_sources.load_backup_policy(data_dir=data_dir)
    asked: dict[tuple[str, str], bool] = {}
    kept, unasked = [], set()
    for row in rows:
        database = str(row["metric_item"] or "").split(" / ")[0].strip()
        if str(row["metric_code"]) in codes and database:
            key = (str(row["server_id"] or ""), database.lower())
            if key not in asked:
                asked[key] = backup_policy.asks(document, server_id=key[0], database=database)
            if not asked[key]:
                unasked.add(str(row["target_id"] or ""))
                continue
        kept.append(row)
    return kept, unasked


def _share(good: int, total: int) -> float:
    return round(100.0 * good / total, 4) if total else 0.0


def _nothing_asked(result: SlaPolicyResult) -> SlaPolicyResult:
    """A target whose every backup sample was of a database no backup is asked of: not judged, and not missing data."""
    from dataclasses import replace

    return replace(result, status="NOT_CONFIGURED", compliant=None, required=False,
                   reason=f"no backup is asked of the databases of {result.target_id.split('/', 1)[0]} (data/backup_policy.json)")


def _expected_scope(policy: SlaPolicy, *, data_dir: str | Path | None = None) -> tuple[list[str], list[str]]:
    """The enabled targets this policy applies to, as ``(target_ids, server_ids)``.

    Both come from the same config pass because they answer different halves of one question:
    ``server_id`` says which rows to read out of the store, ``target_id`` says which verdict each
    row belongs to (one machine can serve several databases).

    Built with :func:`dbabrain.lib.data_sources.load_config_metric_targets`, which
    composes ``<server_id>/<db_type>/<db_name>`` with the same formula the metrics collector uses
    — a second spelling here would invent NO_DATA rows for targets that do have data.

    An empty result means "cannot tell", not "nothing applies": the caller then falls back to
    grouping whatever samples exist, because losing every verdict to an unreadable config file
    would be a worse failure than the drift this replaces.
    """
    try:
        from dbabrain.lib.data_sources import load_config_metric_targets

        targets = (
            load_config_metric_targets(data_dir=data_dir, require_metrics_enabled=True)
            if data_dir is not None
            else load_config_metric_targets(require_metrics_enabled=True)
        )
    except Exception:  # noqa: BLE001 - a config problem must not empty the whole SLA run.
        return [], []
    wanted_ids = {str(item).strip() for item in (policy.target_ids or ()) if str(item).strip()}
    wanted_types = {str(item).strip().lower() for item in (policy.db_types or ()) if str(item).strip()}
    out = set()
    servers = set()
    for target in targets:
        target_id = str(getattr(target, "target_id", "") or "")
        if not target_id:
            continue
        if wanted_ids and target_id not in wanted_ids:
            continue
        if wanted_types and str(getattr(target, "db_type", "") or "").lower() not in wanted_types:
            continue
        if _policy_is_switched_off_for(policy, getattr(target, "raw_config", None)):
            continue
        out.add(target_id)
        server_id = str(getattr(target, "server_id", "") or "")
        if server_id:
            servers.add(server_id)
    return sorted(out), sorted(servers)


def _policy_is_switched_off_for(policy: SlaPolicy, raw_config) -> bool:
    """True when EVERY metric this policy reads is deliberately not collected on this target.

    Not collected means `metric_overrides.<CODE>.enabled: false`, or a collector class off. Only that:
    `report_policy.disabled_metric_codes` (`["*"]` included) is not read here. It keeps a metric out of the
    alerts, and the metric is still collected, so it is still graded - the operator, 2026-12-21 (ORD 552):
    a cluster whose Telegram alerts are switched off keeps its SLA. Until then a target listing every code a
    policy read was out of that policy, so silencing a machine's alerts took it out of the SLA too.

    A target that is not measured on purpose is out of scope, not a gap. Emitting NO_DATA for it
    would be worse than the disappearance this population fix replaces: the fleet verdict counts
    NO_DATA as a required failure, so switching a metric off on one host would turn the whole
    estate red — and the operator who switched it off is exactly the person who already knows.

    Only "every" counts. A policy reading three metrics of which one still runs is still
    measurable, so it stays in scope and reports on what it has.
    """
    if not isinstance(raw_config, dict):
        return False
    codes = {str(code).strip().upper() for code in (policy.metric_codes or ()) if str(code).strip()}
    if not codes:
        return False
    metrics_config = raw_config.get("metrics") if isinstance(raw_config.get("metrics"), dict) else {}
    overrides = metrics_config.get("metric_overrides") if isinstance(metrics_config.get("metric_overrides"), dict) else {}
    # `cmd` off means every OS_* collector is off on this host — the common case, and the one
    # that produced 12 NO_DATA rows apiece for the OS policies.
    disabled_collectors = {
        str(name).strip().lower()
        for name in (metrics_config.get("disabled_collector_types") or [])
        if str(name).strip()
    }
    for code in codes:
        override = overrides.get(code)
        if isinstance(override, dict) and override.get("enabled") is False:
            continue
        if "cmd" in disabled_collectors and code.startswith("OS_"):
            continue
        return False
    return True


#: ``error_type`` values that say the collector could not take the measurement. The metrics app
#: already classifies every failure into these (``dbabrain.lib.event_policy``), so this is a
#: lookup, not a second attempt at parsing error messages - which would drift from the first.
COLLECTION_FAILURE_TYPES = frozenset({
    "AUTH_FAILED", "CONNECT_FAILED", "QUERY_FAILED", "PERMISSION_DENIED",
})


# `_row_field` is `dbabrain.lib.rows.row_text` since 2026-08-16. Coverage must never be the
# thing that kills an SLA run: a stored sample from before a column existed would otherwise
# raise mid-evaluation and lose every policy in the run.


def _is_collection_failure(row) -> bool:
    """True when this row describes the monitoring system, not the monitored service."""
    try:
        error_type = row["error_type"]
    except (KeyError, IndexError, TypeError):
        # Older stored samples predate the column; treat them as measurements, which is what
        # they were read as before this split existed.
        return False
    return str(error_type or "").strip().upper() in COLLECTION_FAILURE_TYPES


def _latest_cycle(rows: list[sqlite3.Row]) -> list[sqlite3.Row]:
    """The newest collection of each metric, and nothing older.

    "Is this configuration compliant?" and "how many objects are affected?" are both questions
    about now. Answering them from a window mixes a problem that was fixed on Monday into
    Friday's verdict, and — worse for the inventory model — counts the same object once per
    snapshot, which is how 1,503 stale statistics were reported as 3,377 failures.

    Per metric_code, not globally: a policy reading two metrics on different cadences would
    otherwise lose the slower one entirely the moment the faster one ran.
    """
    newest: dict[str, str] = {}
    for row in rows:
        code = row_text(row, "metric_code")
        collected = row_text(row, "collected_at")
        if collected > newest.get(code, ""):
            newest[code] = collected
    return [row for row in rows if row_text(row, "collected_at") == newest.get(row_text(row, "metric_code"))]


def _window_label(minutes: int) -> str:
    """Format minutes to the largest whole unit: days, hours, or minutes."""
    if minutes >= 1440 and minutes % 1440 == 0:
        return f"{minutes // 1440}d"
    if minutes >= 60 and minutes % 60 == 0:
        return f"{minutes // 60}h"
    return f"{minutes}m"


def _evaluate_minutes_policy(
    *,
    store: SlaStore,
    policy: SlaPolicy,
    window_start: datetime,
    window_end: datetime,
    start_text: str,
    end_text: str,
    expected: list[str],
    expected_servers: list[str],
    data_dir: str | Path | None = None,
    tiers: sla_tiers.TierConfig | None = None,
) -> list[SlaPolicyResult]:
    from dataclasses import replace

    from dbabrain.sla import availability

    window_starts = {"policy": start_text}
    unique_burn_windows: dict[str, int] = {}
    for pair in policy.burn_rate_alerts:
        long_m = pair["long_window_minutes"]
        short_m = pair["short_window_minutes"]
        unique_burn_windows[_window_label(long_m)] = long_m
        unique_burn_windows[_window_label(short_m)] = short_m

    for label, minutes in unique_burn_windows.items():
        w_start_dt = window_end - timedelta(minutes=minutes)
        window_starts[label] = _format_time(w_start_dt)

    minute_counts = store.minute_counts(
        target_ids=policy.target_ids,
        server_ids=tuple(expected_servers),
        db_types=policy.db_types,
        metric_codes=policy.metric_codes,
        good_statuses=policy.good_statuses,
        excluded_error_types=COLLECTION_FAILURE_TYPES,
        window_end=end_text,
        window_starts=window_starts,
        maintenance_windows=policy.maintenance_windows,
    )

    minute_details = store.minute_details(
        target_ids=policy.target_ids,
        server_ids=tuple(expected_servers),
        db_types=policy.db_types,
        metric_codes=policy.metric_codes,
        good_statuses=policy.good_statuses,
        excluded_error_types=COLLECTION_FAILURE_TYPES,
        window_start=start_text,
        window_end=end_text,
        maintenance_windows=policy.maintenance_windows,
    )

    # 2.1.0: a minute the instance refused every connection in, while the collector reached another
    # target the same way, is down - not unobserved (dbabrain.lib.sla_tiers). The earliest start covers
    # every burn window, each of which counts its own share of the minutes.
    outages = availability.outages(
        store, policy, expected_servers=expected_servers,
        window_start=min(window_starts.values()), window_end=end_text,
        routes=availability.routes_by_target(data_dir) if policy.unreachable_is_down else {},
    ) if policy.unreachable_is_down else {}

    if expected:
        target_ids = list(expected)
    else:
        found_targets = sorted(set(minute_counts.keys()) | set(minute_details.keys()) | set(outages.keys()))
        target_ids = found_targets if found_targets else [AGGREGATE_TARGET]

    results: list[SlaPolicyResult] = []
    for target_id in sorted(target_ids):
        t_counts = minute_counts.get(target_id, {})
        t_details = minute_details.get(target_id, {})
        outage = outages.get(target_id, availability.TargetOutage())

        # The unit's tier decides its objective when the policy grades by tier; a unit with no tier
        # is measured and named, never judged against a number nobody gave it.
        tier = tiers.tier_of(target_id.split("/", 1)[0]) if (policy.objective_from_tier and tiers) else None
        graded = policy
        if tier is not None and not tier.report_only:
            graded = replace(policy, objective_percent=float(tier.availability_objective_percent))
        budget_fraction = 1.0 - (graded.objective_percent / 100.0)

        obs_minutes, good_minutes = t_counts.get("policy", (0, 0))
        down_minutes = outage.down_since(start_text)
        obs_minutes += down_minutes
        total_count = obs_minutes
        good_count = good_minutes
        bad_count = obs_minutes - good_minutes

        expected_count = int(policy.window_hours * 60)
        coverage = round(min(100.0, (total_count / expected_count * 100.0)), 2) if expected_count else 0.0
        no_data = (total_count == 0)

        actual_value = (good_count / total_count * 100.0) if total_count else None
        actual_percent = round(actual_value, 4) if actual_value is not None else 0.0

        # The failure rows of a down minute are a measurement now, not a monitoring gap.
        collection_rows = max(0, int(t_details.get("collection_rows") or 0) - outage.down_rows)
        newest = t_details.get("newest")
        newest_minute_up = t_details.get("newest_minute_up")
        failures_by_status = dict(t_details.get("failures_by_status") or {})
        if down_minutes:
            failures_by_status["UNREACHABLE"] = down_minutes

        freshness = None
        if newest is not None:
            freshness = max(0.0, (window_end - _parse_time(str(newest))).total_seconds())

        current_status = (
            "" if newest_minute_up is None
            else "OK" if newest_minute_up
            else "BAD"
        )
        # The newest sample refused the connection in a minute proven down: the instance is down now.
        if outage.down and newest is not None and outage.down[-1] >= str(newest)[:16]:
            current_status = "BAD"
        affected_objects = 1 if bad_count > 0 else 0
        samples_for_sufficiency = total_count

        burn_rates: dict[str, float | None] = {}
        for label, minutes in sorted(unique_burn_windows.items(), key=lambda x: x[1]):
            w_obs, w_good = t_counts.get(label, (0, 0))
            w_obs += outage.down_since(window_starts[label])
            if w_obs == 0 or budget_fraction <= 0:
                burn_rates[label] = None
            else:
                w_err_rate = (w_obs - w_good) / w_obs
                burn = w_err_rate / budget_fraction
                burn_rates[label] = round(burn, 4)

        firing_severities: set[str] = set()
        for pair in policy.burn_rate_alerts:
            long_label = _window_label(pair["long_window_minutes"])
            short_label = _window_label(pair["short_window_minutes"])
            long_burn = burn_rates.get(long_label)
            short_burn = burn_rates.get(short_label)
            factor = pair["factor"]
            if long_burn is not None and short_burn is not None:
                if long_burn >= factor and short_burn >= factor:
                    firing_severities.add(pair["severity"])

        burn_alert = "page" if "page" in firing_severities else ("ticket" if "ticket" in firing_severities else "")
        if policy.objective_from_tier:
            burn_alert = sla_tiers.burn_alert_for(tier, burn_alert) if tier is not None and not tier.report_only else ""

        result = _judge_verdict(
            policy=graded,
            target_id=target_id,
            window_start=start_text,
            window_end=end_text,
            total_count=total_count,
            good_count=good_count,
            bad_count=bad_count,
            actual_value=actual_value,
            actual_percent=actual_percent,
            expected_count=expected_count,
            coverage=coverage,
            no_data=no_data,
            collection_rows_count=collection_rows,
            failures_by_status=failures_by_status,
            affected_objects=affected_objects,
            current_status=current_status,
            freshness=freshness,
            samples_for_sufficiency=samples_for_sufficiency,
            burn_rates=burn_rates,
            burn_alert=burn_alert,
        )
        extra = []
        if down_minutes:
            extra.append(f"{down_minutes} minute(s) down: the instance refused every connection while the "
                         "collector reached another target the same way.")
        if outage.unobserved:
            extra.append(f"{outage.unobserved} minute(s) with only connection failures left unobserved: no "
                         "target reached the same way answered in them, so the monitoring may be what failed.")
        result = replace(result, unreachable_minutes=down_minutes,
                         reason=" ".join([result.reason, *extra]).strip())
        if policy.objective_from_tier:
            result = _graded_by_tier(result, tier=tier, server=target_id.split("/", 1)[0])
        results.append(result)

    return results


def _graded_by_tier(result: SlaPolicyResult, *, tier: sla_tiers.Tier | None, server: str) -> SlaPolicyResult:
    """A result of a policy that grades by tier, as its unit's tier has it.

    No tier: NOT_CONFIGURED and not required - the unit is measured and shown, its reason names the
    missing assignment, and it does not turn the estate red (a new instance is not an incident; an
    unjudged one is said to be unjudged). A report-only tier: REPORTED, the measurement with no
    objective, no budget and no alert - non-production is shown, never red.
    """
    from dataclasses import replace

    if tier is None:
        return replace(result, status="NOT_CONFIGURED", required=False, compliant=None, burn_alert="",
                       objective_value=None,
                       reason=(f"Not judged: no tier is assigned to {server or 'this unit'} in sla_policies.json "
                               f"tier_assignments. Measured {result.actual_percent}%. {result.reason}").strip())
    if tier.report_only:
        return replace(result, status="REPORTED", required=False, compliant=None, burn_alert="",
                       objective_value=None, tier=tier.name, error_budget_percent=0.0,
                       budget_consumed_percent=0.0, budget_remaining_percent=0.0, error_budget_total=0.0,
                       error_budget_consumed=0.0, error_budget_remaining=0.0, burn_rate=None,
                       reason=(f"{tier.name} ({tier.display_name}) is reported, not judged: measured "
                               f"{result.actual_percent}%. {result.reason}").strip())
    return replace(result, tier=tier.name,
                   reason=f"Graded as {tier.name} ({tier.display_name}). {result.reason}".strip())


def _build_result(
    policy: SlaPolicy,
    target_id: str,
    rows: list[sqlite3.Row],
    window_start: str,
    window_end: str,
) -> SlaPolicyResult:
    rows = [row for row in rows if not _is_maintenance_sample(str(row["collected_at"]), policy.maintenance_windows)]
    good_statuses = {status.upper() for status in policy.good_statuses}

    # An observation the collector could not take is not an observation of the service. Splitting
    # it out is the difference between "backups are failing" and "we cannot log in to look at the
    # backups" - the same row used to say both. On 192.0.2.250 all 26 bad observations in
    # SQLSERVER_BACKUP_JOB_7D were authentication failures recorded while the collector could not
    # connect; none of them was a backup-job result. Counting them as service failures also
    # multiplies ONE collector incident across every policy that touches that target.
    #
    # The rows are not discarded: they drive the data-quality verdict and the coverage figure, so
    # a target nobody can reach reads as unmeasured rather than as compliant OR as failing.
    collection_rows = [row for row in rows if _is_collection_failure(row)]
    measured_rows = [row for row in rows if not _is_collection_failure(row)]
    # A "user"-scoped policy counts the instance's own databases (1.525): master, model and msdb read
    # as LOGGING - good - had made a server's five stale CHECKDBs read 3 / 8. They leave the count
    # and the coverage alike, and the newest cycle's are named on a line of their own.
    not_counted = ""
    if policy.database_scope == "user":
        system_rows = [row for row in measured_rows
                       if sla_scope.is_system_database(row_text(row, "db_type"), row_text(row, "metric_item"))]
        if system_rows:
            measured_rows = [row for row in measured_rows if row not in system_rows]
            not_counted = "system databases " + ", ".join(
                f"{row_text(row, 'metric_item')} {str(row['status'] or '').upper()}"
                for row in sorted(_latest_cycle(system_rows), key=lambda r: row_text(r, "metric_item").lower()))

    # Which rows answer this policy's question. A time SLO reads the whole window because the
    # samples ARE time; the other two read only the newest cycle, because "was this config wrong
    # last Tuesday" and "how many objects are affected" are both answered by the present, and
    # averaging them over a window produces a number with no referent.
    #
    # window_rows stays the FULL measured set no matter which model is in play, because coverage
    # and freshness are questions about collection, not about the verdict. Narrowing them to the
    # newest cycle would report every current_state policy as ~1% covered — one observed cycle
    # against a day of expected ones — and turn a working collector into a data-quality alarm.
    window_rows = measured_rows
    latest_rows = _latest_cycle(measured_rows)
    # The present tense, kept for EVERY model — including time_slo, whose window figure is
    # exactly the one that reads as an active incident when the incident is already over.
    current_status = ("" if not latest_rows
                      else "OK" if all(str(row["status"] or "").upper() in good_statuses for row in latest_rows)
                      else "BAD")
    if policy.policy_model in ("current_state", "finding_inventory"):
        measured_rows = latest_rows

    # No measured sample is NO_DATA even when collection rows exist - especially then. A policy
    # whose every sample was an auth failure knows nothing about the service, and reporting that
    # as 100% compliant would be worse than the old behaviour, not better.
    no_data = not window_rows
    total_count = len(measured_rows)
    good_count = sum(1 for row in measured_rows if str(row["status"] or "").upper() in good_statuses)
    bad_rows = [row for row in measured_rows if str(row["status"] or "").upper() not in good_statuses]
    bad_count = len(bad_rows)
    # Distinct objects, not observations. On 192.0.2.115 the maintenance backlog was 1,503
    # statistics seen across repeated collections, reported as 3,377 bad rows; an operator has
    # 1,503 things to fix, and the larger number only measures how often we looked.
    affected_objects = len({row_text(row, "metric_item") or row_text(row, "metric_code") for row in bad_rows})
    actual_value = _aggregate_value(policy, measured_rows, good_count)
    if policy.policy_model == "current_state":
        # Binary, not a share of objects. "Compliant" means nothing in the newest look is wrong;
        # one host pending a reboot out of thirty is not 96.7% compliant with a reboot policy, it
        # is non-compliant with one host to fix — and affected_objects says how many.
        # None when nothing was measured: "no bad row" over no rows is not compliant, it is unknown,
        # and the pages printed it "ok / compliant" (audit 2026-11-05, D2).
        actual_value = None if not latest_rows else (0.0 if bad_rows else 100.0)
    if policy.policy_model == "finding_inventory":
        # The answer is a count of open findings, not a share of rows. Comparing it against a
        # percentage objective is what turned a real backlog into "4.09% maintenance compliance".
        actual_value = float(affected_objects)
    actual_percent = round(actual_value, 4) if actual_value is not None else 0.0

    # Coverage counts COLLECTION CYCLES, not rows. One collection writes one row per database,
    # index or login it found, so MAINTENANCE_INDEX_USAGE on 192.0.2.8 is 6,685 rows from three
    # cycles: comparing rows against expected cycles reads as 100% covered on a metric that ran
    # three times in a day. A cycle is one (metric_code, collected_at) pair, and a policy reading
    # several metrics expects one cycle of each.
    #
    # Cycles that produced only collection failures do not count as covered — that is the whole
    # point of separating them: an hour nobody could log in is an hour not measured.
    observed_cycles = len({
        (row_text(row, "metric_code"), row_text(row, "collected_at")) for row in window_rows
    })
    expected_count = 0
    if policy.expected_collection_interval_seconds:
        per_metric = max(1, int(policy.window_hours * 3600 / policy.expected_collection_interval_seconds))
        expected_count = per_metric * max(1, len(policy.metric_codes or ()))
    if expected_count:
        coverage = round(min(100.0, observed_cycles / expected_count * 100), 2)
    elif collection_rows:
        # No configured interval to measure against, but we know some attempts failed: report the
        # share that produced a measurement rather than the flat 100% that made a target nobody
        # could log into read as fully covered.
        attempted = len(window_rows) + len(collection_rows)
        coverage = round(len(window_rows) / attempted * 100, 2) if attempted else 0.0
    else:
        coverage = 100.0 if window_rows else 0.0

    # Freshness is the age of the newest MEASUREMENT. Counted over every row, a stream of failed
    # attempts kept it young while the last good cycle grew old - and that old cycle was then
    # reported as the present ("OK now", D2). With nothing measured it falls back to the attempts.
    freshness = None
    fresh_rows = window_rows or rows
    if fresh_rows:
        freshness = max(0.0, (_parse_time(window_end) - max(_parse_time(str(row["collected_at"])) for row in fresh_rows)).total_seconds())

    samples_for_sufficiency = len(window_rows)
    failures_by_status = _count_by_status(bad_rows)

    verdict = _judge_verdict(
        policy=policy,
        target_id=target_id,
        window_start=window_start,
        window_end=window_end,
        total_count=total_count,
        good_count=good_count,
        bad_count=bad_count,
        actual_value=actual_value,
        actual_percent=actual_percent,
        expected_count=expected_count,
        coverage=coverage,
        no_data=no_data,
        collection_rows_count=len(collection_rows),
        failures_by_status=failures_by_status,
        affected_objects=affected_objects,
        current_status=current_status,
        freshness=freshness,
        samples_for_sufficiency=samples_for_sufficiency,
    )
    if not not_counted:
        return verdict
    from dataclasses import replace

    return replace(verdict, not_counted=not_counted)


def count_unit(policy: SlaPolicy) -> str:
    """What a policy's good / total counts (``SlaPolicyResult.count_unit``)."""
    if policy.policy_model in ("backup_rpo", "restore_drill"):
        return "databases"
    if policy.policy_model in sla_scope.COUNTING_MODELS:
        return "databases" if policy.database_scope == "user" else "items"
    if policy.aggregation == "minutes":
        return "minutes"
    return "runs" if policy.sli_source == "sql_runs" else "samples"


def _judge_verdict(
    *,
    policy: SlaPolicy,
    target_id: str,
    window_start: str,
    window_end: str,
    total_count: int,
    good_count: int,
    bad_count: int,
    actual_value: float | None,
    actual_percent: float,
    expected_count: int,
    coverage: float,
    no_data: bool,
    collection_rows_count: int,
    failures_by_status: dict[str, int],
    affected_objects: int,
    current_status: str,
    freshness: float | None,
    samples_for_sufficiency: int,
    burn_rates: dict[str, float | None] | None = None,
    burn_alert: str = "",
) -> SlaPolicyResult:
    stale = bool(policy.freshness_threshold_seconds is not None and freshness is not None and freshness > policy.freshness_threshold_seconds)
    # Sample sufficiency is about the window too: a current_state policy reads one cycle by
    # design, and judging that single cycle against a 20-sample minimum would mark every one of
    # them INSUFFICIENT_DATA forever.
    insufficient = bool((not no_data) and samples_for_sufficiency < policy.minimum_sample_count)
    objective_value = policy.target_value if policy.target_value is not None else policy.objective_percent
    compliant = None if no_data or stale or insufficient or actual_value is None else _compare(actual_value, objective_value, policy.comparison_operator)

    # Error budget: how much non-compliance the SLO tolerates, and how much is left.
    # Consumed is clamped to [0, 100] so a large breach reads as "budget exhausted"
    # rather than an unbounded negative number. For NO_DATA the budget is undefined.
    # Only a time SLO has an error budget: the budget is "how much of the window may be bad", and
    # neither a present-tense yes/no nor a count of affected objects is measured in window time.
    budgeted = policy.aggregation in ("success_ratio", "minutes") and policy.policy_model == "time_slo"
    error_budget_percent = round(100.0 - policy.objective_percent, 4) if budgeted else 0.0
    bad_percent = round(100.0 - actual_percent, 4) if budgeted else 0.0
    if no_data:
        budget_consumed_percent = 0.0
        budget_remaining_percent = 0.0
    else:
        if error_budget_percent > 0:
            raw_consumed = (bad_percent / error_budget_percent) * 100
        else:
            # A 100% objective has no budget: any bad sample fully consumes it.
            raw_consumed = 0.0 if bad_percent <= 0 else 100.0
        budget_consumed_percent = round(min(100.0, max(0.0, raw_consumed)), 2)
        budget_remaining_percent = round(100.0 - budget_consumed_percent, 2)

    # Collection loss is reported as a data-quality verdict, never as a service verdict. It ranks
    # above STALE/INSUFFICIENT because being unable to look at all is the more basic problem.
    quality_status = (
        "NO_DATA" if no_data
        else "COLLECTION_FAILED" if collection_rows_count > 0
        else "STALE" if stale
        else "INSUFFICIENT_DATA" if insufficient
        else "OK"
    )
    if no_data and policy.missing_data_policy in {"good", "ignore"}:
        compliant = True
        quality_status = "MISSING_EXCLUDED"
    elif no_data and policy.missing_data_policy == "bad":
        compliant = False
    status = _resolve_status(
        no_data=no_data and policy.missing_data_policy == "unknown",
        meets_objective=bool(compliant),
        budget_remaining_percent=budget_remaining_percent,
        at_risk_budget_percent=policy.at_risk_budget_percent,
    )
    if stale:
        status = "STALE"
    elif insufficient:
        status = "INSUFFICIENT_DATA"

    # A fast burn (page pair) is BURNING when status would otherwise be PASSED or AT_RISK.
    # An already failed objective stays FAILED; STALE, INSUFFICIENT_DATA and NO_DATA stay what they are.
    if burn_alert == "page" and status in ("PASSED", "AT_RISK"):
        status = "BURNING"

    burn_rate = round(bad_percent / error_budget_percent, 4) if error_budget_percent > 0 and not no_data else None
    return SlaPolicyResult(
        policy_id=policy.policy_id,
        name=policy.name,
        target_id=target_id,
        status=status,
        objective_percent=policy.objective_percent,
        actual_percent=actual_percent,
        error_budget_percent=error_budget_percent,
        budget_consumed_percent=budget_consumed_percent,
        budget_remaining_percent=budget_remaining_percent,
        total_count=total_count,
        good_count=good_count,
        bad_count=bad_count,
        no_data=no_data,
        window_hours=policy.window_hours,
        window_start=window_start,
        window_end=window_end,
        scope=_scope_text(policy),
        category=policy.category,
        failures_by_status=failures_by_status,
        sli_code=policy.sli_code or policy.policy_id,
        domain=policy.category,
        aggregation=policy.aggregation,
        policy_model=policy.policy_model,
        affected_objects=affected_objects,
        current_status=current_status,
        comparison_operator=policy.comparison_operator,
        actual_value=actual_value,
        objective_value=objective_value,
        unit=policy.unit,
        compliant=compliant,
        expected_sample_count=expected_count,
        coverage_percent=coverage,
        data_quality_status=quality_status,
        data_freshness_seconds=freshness,
        reason=_quality_reason(quality_status, samples_for_sufficiency, policy.minimum_sample_count),
        required=policy.required,
        error_budget_total=error_budget_percent,
        error_budget_consumed=min(error_budget_percent, bad_percent),
        error_budget_remaining=max(0.0, error_budget_percent - bad_percent),
        burn_rate=burn_rate,
        burn_rates=burn_rates or {},
        burn_alert=burn_alert,
    )


def _aggregate_value(policy: SlaPolicy, rows: list[sqlite3.Row], good_count: int) -> float | None:
    if not rows:
        return None
    if policy.aggregation == "success_ratio":
        return (good_count / len(rows)) * 100
    values = []
    for row in rows:
        try:
            value = float(row["metric_value"])
            if math.isfinite(value):
                values.append(value)
        except (TypeError, ValueError):
            continue
    if not values:
        return None
    operations = {
        "average": lambda: sum(values) / len(values), "minimum": lambda: min(values), "maximum": lambda: max(values),
        "sum": lambda: sum(values), "count": lambda: float(len(values)), "latest": lambda: values[-1],
        "percentile": lambda: _percentile(values, policy.percentile),
    }
    return round(float(operations[policy.aggregation]()), 6)


def _percentile(values: list[float], percentile: float) -> float:
    ordered = sorted(values)
    position = (len(ordered) - 1) * percentile / 100
    lower, upper = math.floor(position), math.ceil(position)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def _compare(actual: float, objective: float, operator: str) -> bool:
    return {">=": actual >= objective, ">": actual > objective, "<=": actual <= objective,
            "<": actual < objective, "==": actual == objective, "!=": actual != objective}[operator]


def _is_maintenance_sample(collected_at: str, windows: tuple[tuple[str, str], ...]) -> bool:
    return any(start <= collected_at <= end for start, end in windows)


def _quality_reason(status: str, count: int, minimum: int) -> str:
    if status == "NO_DATA":
        return "No observations were collected in the evaluation window."
    if status == "STALE":
        return "The newest observation exceeds the configured freshness threshold."
    if status == "INSUFFICIENT_DATA":
        return f"Only {count} samples are available; at least {minimum} are required."
    if status == "MISSING_EXCLUDED":
        return "Missing observations were excluded by policy."
    return "Observations are sufficiently fresh and complete for evaluation."


def _resolve_status(
    *,
    no_data: bool,
    meets_objective: bool,
    budget_remaining_percent: float,
    at_risk_budget_percent: float,
) -> str:
    if no_data:
        return "NO_DATA"
    if not meets_objective:
        return "FAILED"
    if budget_remaining_percent <= at_risk_budget_percent:
        return "AT_RISK"
    return "PASSED"


def _scope_text(policy: SlaPolicy) -> str:
    if policy.sli_source == "sql_runs":
        return "sql_tasks:" + ",".join(policy.sql_codes) + (
            " on " + ",".join(policy.server_ids) if policy.server_ids else "")
    if policy.target_ids:
        return "targets:" + ",".join(policy.target_ids)
    if policy.db_types:
        return "db_types:" + ",".join(policy.db_types)
    if policy.policy_model == "restore_drill":
        return "fleet"
    return ""


def _count_by_status(rows: list[sqlite3.Row]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        key = str(row["status"] or "").upper()
        counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items()))


def _parse_time(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return datetime.fromisoformat(text).astimezone(timezone.utc)


def _format_time(value: datetime) -> str:
    return value.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _evaluate_backup_rpo_policy(
    *,
    store: SlaStore,
    policy: SlaPolicy,
    window_end: datetime,
    data_dir: str | Path | None = None,
) -> list[SlaPolicyResult]:
    """Operator decision (2026-10-15): backup RPO compliance is evaluated in the SLA app against
    data/backup_policy.json.

    The metrics app only collects and reports raw ages without judging them. Reuses
    dbabrain.lib.backup_policy for the single definition of backup RPO compliance.
    """
    window_start = window_end - timedelta(hours=policy.window_hours)
    start_text = _format_time(window_start)
    end_text = _format_time(window_end)
    expected, expected_servers = _expected_scope(policy, data_dir=data_dir)

    rows = [dict(row) for row in store.fetch_metric_samples(
        target_ids=policy.target_ids,
        server_ids=tuple(expected_servers),
        db_types=policy.db_types,
        metric_codes=policy.metric_codes or ("BACKUP_LAST_RESULT", "POSTGRES_BACKUP_LAST_RESULT"),
        window_start=start_text,
        window_end=end_text,
        with_message=True,
    )]
    reach = _recovery_reach_by_server(store)
    if policy.aggregate:
        return [_with_reach(_build_backup_rpo_result(policy, AGGREGATE_TARGET, rows, start_text, end_text,
                                                     data_dir=data_dir, window_end_dt=window_end), reach)]

    grouped: dict[str, list[dict[str, Any]]] = {target_id: [] for target_id in expected}
    for row in rows:
        target_id = str(row.get("target_id") or "")
        if expected and target_id not in grouped:
            continue
        grouped.setdefault(target_id, []).append(row)

    if not grouped:
        return [_with_reach(_build_backup_rpo_result(policy, AGGREGATE_TARGET, [], start_text, end_text,
                                                     data_dir=data_dir, window_end_dt=window_end), reach)]
    return [
        _with_reach(_build_backup_rpo_result(policy, target_id, target_rows, start_text, end_text,
                                             data_dir=data_dir, window_end_dt=window_end), reach,
                    server_id=next((str(r.get("server_id") or "") for r in target_rows if r.get("server_id")),
                                   target_id.split("/", 1)[0]))
        for target_id, target_rows in sorted(grouped.items())
    ]


def _recovery_reach_by_server(store: SlaStore) -> dict[str, list[str]]:
    """Each server's backup entries and how far back a restore can reach with them, from the
    backup catalog (``retention_rows``: each entry's newest run) - ``{server_id: ["<entry>: <reach>"]}``.

    The backup policy judges how old the newest backup is; it never said how far back one could go,
    which is what the retention the catalog records answers (1.233). ``{}`` where the catalog was
    never created: an install without the backup app has nothing to say here, and that is no failure.
    """
    from dbabrain.db.backup_catalog import retention_rows
    from dbabrain.lib import cleanup_retention, store_outage

    try:
        with store.connect() as conn:
            rows = retention_rows(conn)
    except Exception as exc:  # noqa: BLE001 - only a store that is down is the run's failure
        if store_outage.is_transient(exc):
            raise
        return {}
    out: dict[str, list[str]] = {}
    for row in rows:
        seconds = row.get("pitr_reach_seconds")
        text = "kept, no limit by age" if seconds is None else cleanup_retention.describe(int(seconds))
        out.setdefault(str(row.get("server_id") or ""), []).append(f"{row.get('backup_id')}: {text}")
    return out


def _with_reach(result: SlaPolicyResult, reach: dict[str, list[str]], *, server_id: str = "") -> SlaPolicyResult:
    """``result`` carrying its server's recovery reach - every server's for a fleet-wide result."""
    from dataclasses import replace

    if server_id:
        parts = reach.get(server_id) or []
    elif result.target_id == AGGREGATE_TARGET:
        parts = [f"{server} {part}" for server, items in sorted(reach.items()) for part in items]
    else:
        parts = []
    return replace(result, recovery_reach="; ".join(parts)) if parts else result


def _build_backup_rpo_result(
    policy: SlaPolicy,
    target_id: str,
    rows: list[dict[str, Any]],
    window_start: str,
    window_end: str,
    *,
    data_dir: str | Path | None = None,
    window_end_dt: datetime,
) -> SlaPolicyResult:
    from dbabrain.lib import backup_policy, data_sources

    policy_doc = data_sources.load_backup_policy(data_dir=data_dir)
    if not backup_policy.policy_is_configured(policy_doc):
        # A missing or rule-less backup policy is unjudged, never PASSED.
        return SlaPolicyResult(
            policy_id=policy.policy_id,
            name=policy.name,
            target_id=target_id,
            status="NOT_CONFIGURED",
            objective_percent=policy.objective_percent,
            actual_percent=0.0,
            error_budget_percent=0.0,
            budget_consumed_percent=0.0,
            budget_remaining_percent=0.0,
            total_count=len(rows),
            good_count=0,
            bad_count=0,
            no_data=not bool(rows),
            window_hours=policy.window_hours,
            window_start=window_start,
            window_end=window_end,
            scope=_scope_text(policy),
            category=policy.category,
            sli_code=policy.sli_code or policy.policy_id,
            domain=policy.category,
            aggregation=policy.aggregation,
            policy_model=policy.policy_model,
            comparison_operator=policy.comparison_operator,
            actual_value=None,
            objective_value=policy.target_value if policy.target_value is not None else 0.0,
            unit=policy.unit,
            compliant=False,
            data_quality_status="OK" if rows else "NO_DATA",
            reason="no backup policy configured: data/backup_policy.json is absent or carries no rule, so backup ages are unjudged, not compliant",
            required=policy.required,
        )

    rows = [row for row in rows if not _is_maintenance_sample(str(row.get("collected_at") or ""), policy.maintenance_windows)]
    collection_rows = [row for row in rows if _is_collection_failure(row)]
    measured_rows = [row for row in rows if not _is_collection_failure(row)]

    latest_rows = _latest_cycle(measured_rows)
    no_data = not latest_rows

    if no_data:
        quality_status = "COLLECTION_FAILED" if collection_rows else "NO_DATA"
        compliant = None
        if policy.missing_data_policy in {"good", "ignore"}:
            compliant = True
            quality_status = "MISSING_EXCLUDED"
        elif policy.missing_data_policy == "bad":
            compliant = False
        status = "NO_DATA" if compliant is None else ("PASSED" if compliant else "FAILED")
        # A server the policy asks no backup of and that has none: the row nobody asked for is not missing data.
        # Asked of the server as a whole - with no row there is no database to ask it of.
        unasked = target_id != AGGREGATE_TARGET and not backup_policy.is_asked(
            policy_doc, server_id=target_id.split("/", 1)[0], database="", recovery_model="FULL")
        if unasked:
            status, compliant = "NOT_CONFIGURED", None
        return SlaPolicyResult(
            policy_id=policy.policy_id,
            name=policy.name,
            target_id=target_id,
            status=status,
            objective_percent=policy.objective_percent,
            actual_percent=0.0,
            error_budget_percent=0.0,
            budget_consumed_percent=0.0,
            budget_remaining_percent=0.0,
            total_count=len(rows),
            good_count=0,
            bad_count=0,
            no_data=True,
            window_hours=policy.window_hours,
            window_start=window_start,
            window_end=window_end,
            scope=_scope_text(policy),
            category=policy.category,
            sli_code=policy.sli_code or policy.policy_id,
            domain=policy.category,
            aggregation=policy.aggregation,
            policy_model=policy.policy_model,
            comparison_operator=policy.comparison_operator,
            actual_value=None,
            objective_value=policy.target_value if policy.target_value is not None else 0.0,
            unit=policy.unit,
            compliant=compliant,
            data_quality_status=quality_status,
            reason=(f"no backup is asked of {target_id.split('/', 1)[0]} (data/backup_policy.json)" if unasked else
                    _quality_reason(quality_status, len(measured_rows), policy.minimum_sample_count)),
            required=policy.required and not unasked,
        )

    server_id = str(latest_rows[0].get("server_id") or "")
    if not server_id and target_id != AGGREGATE_TARGET:
        server_id = target_id.split("/", 1)[0]

    # The window's end on the operator's wall clock, naive - the clock a backup's
    # `backup_finish_date` is written in, and the one backup_policy reads it against (its
    # `collect_evidence` default). It was naive UTC here, so on a +07 estate an age taken from the
    # finish date read seven hours young (audit 2026-11-05, D4).
    now_naive = timezone_lib.to_display(window_end_dt).replace(tzinfo=None)
    # Ages as of the window's end, not frozen at collection: a backup row collected 20 h before
    # still says the LOG was 1 h old (audit 2026-11-05, D1).
    evaluation = backup_policy.evaluate_backup_policy(
        latest_rows, server_id=server_id, policy=policy_doc, now=now_naive,
        as_of_utc=window_end_dt.astimezone(timezone.utc),
        intervals=data_sources.load_collection_intervals(data_dir=data_dir),
    )
    databases = evaluation.get("databases", [])
    if not databases:
        return SlaPolicyResult(
            policy_id=policy.policy_id,
            name=policy.name,
            target_id=target_id,
            status="NO_DATA",
            objective_percent=policy.objective_percent,
            actual_percent=0.0,
            error_budget_percent=0.0,
            budget_consumed_percent=0.0,
            budget_remaining_percent=0.0,
            total_count=len(latest_rows),
            good_count=0,
            bad_count=0,
            no_data=True,
            window_hours=policy.window_hours,
            window_start=window_start,
            window_end=window_end,
            scope=_scope_text(policy),
            category=policy.category,
            sli_code=policy.sli_code or policy.policy_id,
            domain=policy.category,
            aggregation=policy.aggregation,
            policy_model=policy.policy_model,
            comparison_operator=policy.comparison_operator,
            actual_value=None,
            objective_value=policy.target_value if policy.target_value is not None else 0.0,
            unit=policy.unit,
            compliant=None,
            data_quality_status="NO_DATA",
            reason="No database backup evidence found in latest cycle.",
            required=policy.required,
        )

    breaches: list[str] = []
    warnings: list[str] = []
    # The counts are of databases, the reasons of (database, type) pairs. A row of the cycle is one
    # type of one database and a type never backed up has no row at all, so counting breaches
    # against rows gave a good_count of -14 on a server whose databases each missed two or three
    # types (2026-10-19, 0.30.0's soak). They are the policy's own - *12 of 20* here, on the server
    # page, the fleet page and the backup page (2.7.0.46).
    breach_dbs: set[str] = set()
    warning_dbs: set[str] = set()
    for db_entry in databases:
        db_name = db_entry.get("database", "")
        # What the policy has against the database, in the policy's own words (``lib.backup_policy``): the pages and
        # this verdict read one list, so a copy that failed or evidence too old to judge by cannot be on one and not
        # on the other. The data backup - the newest of FULL or DIFF - is one of them, beside the types.
        for finding in db_entry["findings"]:
            said = f"{db_name} {finding['sla']}"
            if finding["state"] == "CRITICAL":
                breach_dbs.add(db_name)
                breaches.append(said)
            elif finding["state"] == "WARNING":
                warning_dbs.add(db_name)
                warnings.append(said)

    actual_value = float(len(breaches))
    target_value = policy.target_value if policy.target_value is not None else 0.0
    compliant = _compare(actual_value, target_value, policy.comparison_operator)
    unasked = evaluation["summary"]["status"] == backup_policy.NOT_REQUIRED
    if unasked:
        # Nothing is asked of this server, so nothing was met: not a pass, and no failure either.
        status, compliant, actual_value = "NOT_CONFIGURED", None, None
        reason = evaluation["summary"]["reason"]
    elif breaches:
        status = "FAILED"
        reason = "; ".join(breaches)
    elif warnings:
        status = "AT_RISK"
        reason = "; ".join(warnings)
    else:
        status = "PASSED"
        reason = "Every required backup is within policy thresholds."

    current_status = "BAD" if breaches else "OK"
    quality_status = "COLLECTION_FAILED" if collection_rows else "OK"

    return SlaPolicyResult(
        policy_id=policy.policy_id,
        name=policy.name,
        target_id=target_id,
        status=status,
        objective_percent=policy.objective_percent,
        # Of the databases a backup is asked of, the ones within policy: a server with 12 of 20 stored 0 (2.7.0.54, SL-7).
        actual_percent=_share(evaluation["summary"]["compliant"], evaluation["summary"]["eligible"]),
        error_budget_percent=0.0,
        budget_consumed_percent=100.0 if breaches else 0.0,
        budget_remaining_percent=0.0 if breaches else 100.0,
        total_count=evaluation["summary"]["eligible"],
        good_count=evaluation["summary"]["compliant"],
        bad_count=len(breach_dbs),
        no_data=False,
        window_hours=policy.window_hours,
        window_start=window_start,
        window_end=window_end,
        scope=_scope_text(policy),
        category=policy.category,
        failures_by_status={"CRITICAL": len(breaches), "WARNING": len(warnings)} if (breaches or warnings) else {},
        sli_code=policy.sli_code or policy.policy_id,
        domain=policy.category,
        aggregation=policy.aggregation,
        policy_model=policy.policy_model,
        affected_objects=len(breach_dbs | warning_dbs),
        current_status=current_status,
        comparison_operator=policy.comparison_operator,
        actual_value=actual_value,
        objective_value=target_value,
        unit=policy.unit,
        compliant=compliant,
        expected_sample_count=0,
        coverage_percent=100.0,
        data_quality_status=quality_status,
        reason=reason,
        required=policy.required and not unasked,
    )


def _evaluate_restore_drill_policy(
    *,
    store: SlaStore,
    policy: SlaPolicy,
    window_end: datetime,
    data_dir: str | Path | None = None,
    tiers: sla_tiers.TierConfig | None = None,
) -> list[SlaPolicyResult]:
    """Is every database a backup of is held proven by a restore, in time and fast enough?

    Judged by :mod:`dbabrain.db.restore_drill` alone, whose answer the backup and the restore page print too
    (2.7.0.44): this only counts what it says. With ``objective_from_tier`` (2.1.0) each database is held to its server's
    tier - drill age and RTO - and else to ``restore_drill_policy.json``'s age and the policy's ``rto_target_seconds``.
    A database whose server has no tier is named as not judged, and counted in neither the good nor the bad.
    """
    from dbabrain.db import restore_drill
    from dbabrain.lib import data_sources, store_outage, target_flags

    window_start = window_end - timedelta(hours=policy.window_hours)
    rule = restore_drill.DrillRule(
        policy=data_sources.load_restore_drill_policy(data_dir=data_dir),
        tiers=(tiers or sla_tiers.TierConfig(tiers={}, assignments={})) if policy.objective_from_tier else None,
        rto_target_seconds=policy.rto_target_seconds)
    servers = [str(record.get("server_id") or "") for record in data_sources.load_db_instances(data_dir)
               if isinstance(record, dict) and target_flags.is_target_enabled(record)]
    unreadable, verdicts = "", []
    try:
        with store.connect() as conn:
            verdicts = restore_drill.judged(conn, rule=rule, servers=servers, now=window_end)
    except Exception as exc:  # noqa: BLE001 - a store that is down is the run's failure, not NO_DATA
        if store_outage.is_transient(exc):
            raise
        unreadable = f"the backup catalog's restore runs cannot be read: {exc}"

    def result(status: str, reason: str, *, total: int = 0, bad: int = 0, **stated: Any) -> SlaPolicyResult:
        judged = status in ("PASSED", "FAILED")
        return SlaPolicyResult(
            policy_id=policy.policy_id,
            name=policy.name,
            target_id=AGGREGATE_TARGET,
            status=status,
            objective_percent=policy.objective_percent,
            actual_percent=_share(total - bad, total),
            error_budget_percent=0.0,
            budget_consumed_percent=100.0 if bad else 0.0,
            budget_remaining_percent=100.0 if status == "PASSED" else 0.0,
            total_count=total,
            good_count=total - bad,
            bad_count=bad,
            window_hours=policy.window_hours,
            window_start=_format_time(window_start),
            window_end=_format_time(window_end),
            scope=_scope_text(policy),
            category=policy.category,
            sli_code=policy.sli_code or policy.policy_id,
            domain=policy.category,
            aggregation=policy.aggregation,
            policy_model=policy.policy_model,
            comparison_operator=policy.comparison_operator,
            actual_value=float(bad) if judged else None,
            objective_value=policy.target_value if policy.target_value is not None else 0.0,
            unit=policy.unit,
            compliant=_compare(float(bad), policy.target_value or 0.0, policy.comparison_operator) if judged else None,
            reason=reason,
            **stated,
        )

    if unreadable or not verdicts:
        return [result("NO_DATA", unreadable or "No backup of any database of the register is held, so there is nothing "
                                                "a restore could prove.",
                       no_data=True, data_quality_status="NO_DATA", required=policy.required)]
    asked = [one for one in verdicts if one["status"] not in restore_drill.UNJUDGED_STATUSES]
    bad = [one for one in asked if one["status"] != "OK"]
    unjudged = [f"{one['server_id']} / {one['database_name']}" for one in verdicts if one["status"] == "NOT_JUDGED"]
    parts = ["; ".join(f"{one['server_id']} / {one['database_name']}: {one['reason']}" for one in bad)] if bad else (
        ["Every database has a proven restore drill within policy and RTO target."] if asked else [])
    if unjudged:
        parts.append(f"Not judged ({'no tier assigned to the server in sla_policies.json tier_assignments' if policy.objective_from_tier else 'no restore_drill_policy.json'}): {', '.join(unjudged)}.")
    # Nothing was judged: not a pass over an empty list.
    status = "FAILED" if bad else "PASSED" if asked else "NOT_CONFIGURED"
    return [result(status, " ".join(parts), total=len(asked), bad=len(bad), no_data=False, affected_objects=len(bad),
                   current_status="BAD" if bad else "OK", expected_sample_count=0, coverage_percent=100.0,
                   data_quality_status="OK", required=policy.required and status != "NOT_CONFIGURED")]
