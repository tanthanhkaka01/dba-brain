"""An SLA graded from SQL task runs - ``sli_source: "sql_runs"`` (2.2).

A check that only a SQL task can make - a sign-in probe through a web front, a cluster's health read from its own
tables, a queue of stuck jobs - had two ways into the SLA, both wrong: a metric built for one server, or no
objective at all. The engine read ``metric_results`` only. A policy now names SQL tasks by ``sql_code`` and is
graded from their runs like any other objective: SLO, error budget, tiers, burn rate, the page, Telegram.

**One unit per task target**, ``<server_id>/sql_task/<sql_code>/<target_no>``, from ``sql_targets.json``: every
active target of the named tasks, or only those on ``server_ids``. The population is the configuration's, not
whichever runs happen to be in the window - a target with no run reads NO_DATA instead of vanishing (the rule the
metric policies follow, ``compliance._expected_scope``). An inactive task or target is out of scope.

**What a run says** (:func:`verdict_of`):

* ``done`` is good; ``error`` is bad - a task that THROWs when the condition it checks is bad is the way a SQL
  task says *bad*;
* a run the stale sweep closed **for passing its timeout** is bad: the check did not answer in time;
* a run the sweep closed because **the node that ran it is gone**, or one an operator closed by hand
  (``close-run``), is a monitoring failure, not the service's: not counted, shown as a collection failure - the
  split ``compliance`` makes for a metric the collector could not take;
* a run still ``running`` is not counted yet;
* a **forced** run (``run-sql-id --force``, ``/spbot_run_sql_task``: ``trigger: forced`` in its metadata since
  2.2) is not counted: it may carry other parameters, run outside the window, or be run ten times over while
  someone tries a fix - the objective is about the schedule. A row from before 2.2 has no ``trigger`` and was
  scheduled (a forced run was rare and said so in no column): it counts.

A run after a failure (``retry_interval``) is an ordinary run and counts.

**Two ways to count** (``aggregation``):

* ``success_ratio`` - each counted run is one sample: good runs over counted runs in the window;
* ``minutes`` - each run's verdict holds from its finish until the next counted run's finish, at most the target's
  ``repeat_interval`` + ``timeout`` (:func:`Unit.hold_seconds`): past that nobody looked, and the minute is
  unobserved - it lowers the coverage, never the objective. This is the availability reading: a probe every five
  minutes that fails once and passes at the next run is ten bad minutes, not one bad sample in twelve. Tiers
  (``objective_from_tier``) and burn rate pairs apply as on a metric minutes policy.

No counted run in the window is NO_DATA; a newest run older than ``freshness_threshold_seconds`` - by default the
unit's hold - is STALE, the freshness a metric policy has.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from dbabrain.lib import sla_tiers
from dbabrain.sla.models import SlaPolicy, SlaPolicyResult

GOOD, BAD, COLLECTION, RUNNING, FORCED = "good", "bad", "collection", "running", "forced"
#: The ``trigger`` a forced run carries in ``sql_runs.metadata_json`` (2.2); a scheduled scan writes ``scheduled``.
FORCED_TRIGGER = "forced"


@dataclass(frozen=True)
class Unit:
    target_id: str
    server_id: str
    sql_code: str
    target_no: int
    #: How long a run's verdict stands for the minutes it covers: the target's repeat interval and its timeout.
    hold_seconds: int
    repeat_interval: int


def unit_id(server_id: str, sql_code: str, target_no: int) -> str:
    return f"{server_id}/sql_task/{sql_code}/{target_no}"


def _metadata(row: Any) -> dict[str, Any]:
    try:
        value = row["metadata_json"]
    except (KeyError, IndexError, TypeError):
        return {}
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value) if value else {}
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def verdict_of(row: Any) -> str:
    """What one ``sql_runs`` row says about the service: good, bad, collection, running or forced."""
    metadata = _metadata(row)
    if str(metadata.get("trigger") or "").strip().lower() == FORCED_TRIGGER:
        return FORCED
    status = str(row["status"] or "").strip().lower()
    if status == "running":
        return RUNNING
    if status == "done":
        return GOOD
    if metadata.get("stale_running"):
        return BAD if metadata.get("timed_out") else COLLECTION
    return BAD


def units(policy: SlaPolicy, *, data_dir: str | Path | None = None) -> tuple[list[Unit], list[str]]:
    """The policy's units from the SQL task configuration, and the ``sql_codes`` no task carries."""
    from dbabrain.lib import sql_task_catalog
    from dbabrain.lib.paths import DEFAULT_DATA_DIR

    root = Path(data_dir) if data_dir is not None else DEFAULT_DATA_DIR
    commands = sql_task_catalog.load_sql_commands(root / "sql_commands.json")
    targets = sql_task_catalog.load_sql_targets(root / "sql_targets.json")
    wanted = set(policy.sql_codes)
    by_id = {command.sql_id: command for command in commands.values() if command.sql_code in wanted}
    unknown = sorted(wanted - {command.sql_code for command in by_id.values()})
    servers = set(policy.server_ids)
    out: list[Unit] = []
    for target in targets:
        command = by_id.get(target.sql_id)
        if command is None or not command.active or not target.active:
            continue
        if servers and target.server_id not in servers:
            continue
        window = target.time_window
        repeat = int(getattr(window, "repeat_interval", 0) or 0)
        timeout = int(getattr(window, "timeout", 0) or 0) or sql_task_catalog.DEFAULT_SQL_TIMEOUT_SECONDS
        out.append(Unit(target_id=unit_id(target.server_id, command.sql_code, target.target_no),
                        server_id=target.server_id, sql_code=command.sql_code, target_no=target.target_no,
                        hold_seconds=max(repeat, 0) + timeout, repeat_interval=max(repeat, 0)))
    return sorted(out, key=lambda unit: unit.target_id), unknown


def _time(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        moment = value
    else:
        text = str(value).strip().replace(" ", "T", 1)
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


@dataclass(frozen=True)
class _Run:
    verdict: str
    started: datetime
    ended: datetime
    timed_out: bool


def _runs(rows: list[Any], unit: Unit, maintenance: tuple[tuple[str, str], ...]) -> list[_Run]:
    out = []
    for row in rows:
        if str(row["sql_code"] or "") != unit.sql_code or str(row["server_id"] or "") != unit.server_id:
            continue
        try:
            if int(row["target_no"]) != unit.target_no:
                continue
        except (TypeError, ValueError):
            continue
        started = _time(row["started_at"])
        if started is None:
            continue
        stamp = started.strftime("%Y-%m-%dT%H:%M:%SZ")
        if any(start <= stamp <= end for start, end in maintenance):
            continue
        out.append(_Run(verdict=verdict_of(row), started=started, ended=_time(row["finished_at"]) or started,
                        timed_out=bool(_metadata(row).get("timed_out"))))
    return sorted(out, key=lambda run: (run.ended, run.started))


def _held_seconds(counted: list[_Run], hold: int, start: datetime, end: datetime) -> tuple[float, float]:
    """Observed and good seconds in ``[start, end)``: each verdict from its run's end to the next's, at most ``hold``."""
    observed = good = 0.0
    for index, run in enumerate(counted):
        until = run.ended + timedelta(seconds=hold)
        if index + 1 < len(counted):
            until = min(until, counted[index + 1].ended)
        low, high = max(run.ended, start), min(until, end)
        if high > low:
            span = (high - low).total_seconds()
            observed += span
            if run.verdict == GOOD:
                good += span
        if run.ended >= end:
            break
    return observed, good


def evaluate(*, store: Any, policy: SlaPolicy, window_end: datetime, data_dir: str | Path | None = None,
             tiers: sla_tiers.TierConfig | None = None) -> list[SlaPolicyResult]:
    """Every unit's result for one ``sql_runs`` policy."""
    from dbabrain.sla import compliance as C

    window_start = window_end - timedelta(hours=policy.window_hours)
    start_text, end_text = C._format_time(window_start), C._format_time(window_end)
    try:
        unit_list, unknown = units(policy, data_dir=data_dir)
    except Exception as exc:  # noqa: BLE001 - an unreadable task config is said on the policy, never a crash of the run.
        return [_unscoped(policy, start_text, end_text, f"The SQL task configuration could not be read: {exc}.")]
    if not unit_list:
        missing = f" No task carries sql_code {', '.join(unknown)}." if unknown else ""
        return [_unscoped(policy, start_text, end_text,
                          f"No active target of {', '.join(policy.sql_codes)} is in scope.{missing}")]
    burn_windows: dict[str, int] = {}
    for pair in policy.burn_rate_alerts:
        for minutes in (pair["long_window_minutes"], pair["short_window_minutes"]):
            burn_windows[C._window_label(minutes)] = minutes
    reach = max([policy.window_hours * 60, *burn_windows.values()])
    longest_hold = max(unit.hold_seconds for unit in unit_list)
    # From one hold before the earliest window: the run just before it is the one whose verdict covers its start.
    since = window_end - timedelta(minutes=reach) - timedelta(seconds=longest_hold)
    rows = store.fetch_sql_runs(sql_codes=policy.sql_codes, since=C._format_time(since), until=end_text)

    measured = [_measure(policy, unit, _runs(rows, unit, policy.maintenance_windows), window_start=window_start,
                         window_end=window_end, burn_windows=burn_windows) for unit in unit_list]
    if policy.aggregate:
        return [_aggregate_result(policy, measured, start_text, end_text, unknown)]
    results = []
    for unit, measure in zip(unit_list, measured):
        tier = tiers.tier_of(unit.server_id) if (policy.objective_from_tier and tiers
                                                 and policy.aggregation == "minutes") else None
        results.append(_result(policy, unit, measure, start_text, end_text, tier=tier, unknown=unknown))
    return results


@dataclass
class _Measure:
    total: int
    good: int
    expected: int
    newest: _Run | None
    collection: int
    failures: dict[str, int]
    burn_counts: dict[str, tuple[float, float]]
    hold_seconds: int
    in_window: int


def _measure(policy: SlaPolicy, unit: Unit, runs: list[_Run], *, window_start: datetime, window_end: datetime,
             burn_windows: dict[str, int]) -> _Measure:
    counted = [run for run in runs if run.verdict in (GOOD, BAD)]
    in_window = [run for run in counted if window_start <= run.started <= window_end]
    failures: dict[str, int] = {}
    for run in in_window:
        if run.verdict == BAD:
            key = "TIMED_OUT" if run.timed_out else "ERROR"
            failures[key] = failures.get(key, 0) + 1
    collection = sum(1 for run in runs if run.verdict == COLLECTION and window_start <= run.started <= window_end)
    newest = max((run for run in counted if run.started <= window_end), key=lambda run: run.ended, default=None)
    burn_counts: dict[str, tuple[float, float]] = {}
    if policy.aggregation == "minutes":
        observed, good = _held_seconds(counted, unit.hold_seconds, window_start, window_end)
        total, good_count = int(round(observed / 60)), int(round(good / 60))
        expected = policy.window_hours * 60
        for label, minutes in burn_windows.items():
            burn_counts[label] = _held_seconds(counted, unit.hold_seconds,
                                               window_end - timedelta(minutes=minutes), window_end)
    else:
        total = len(in_window)
        good_count = sum(1 for run in in_window if run.verdict == GOOD)
        expected = int(policy.window_hours * 3600 / unit.repeat_interval) if unit.repeat_interval > 0 else 0
    return _Measure(total=total, good=good_count, expected=expected, newest=newest, collection=collection,
                    failures=failures, burn_counts=burn_counts, hold_seconds=unit.hold_seconds,
                    in_window=len(in_window))


def _result(policy: SlaPolicy, unit: Unit, measure: _Measure, start_text: str, end_text: str, *,
            tier: sla_tiers.Tier | None, unknown: list[str]) -> SlaPolicyResult:
    from dbabrain.sla import compliance as C

    graded = policy if policy.freshness_threshold_seconds else replace(
        policy, freshness_threshold_seconds=measure.hold_seconds)
    if tier is not None and not tier.report_only:
        graded = replace(graded, objective_percent=float(tier.availability_objective_percent))
    budget_fraction = 1.0 - graded.objective_percent / 100.0
    burn_rates: dict[str, float | None] = {}
    for label, (observed, good) in sorted(measure.burn_counts.items()):
        burn_rates[label] = (round(((observed - good) / observed) / budget_fraction, 4)
                             if observed > 0 and budget_fraction > 0 else None)
    firing = set()
    for pair in policy.burn_rate_alerts:
        long_burn = burn_rates.get(C._window_label(pair["long_window_minutes"]))
        short_burn = burn_rates.get(C._window_label(pair["short_window_minutes"]))
        if long_burn is not None and short_burn is not None and long_burn >= pair["factor"] \
                and short_burn >= pair["factor"]:
            firing.add(pair["severity"])
    burn_alert = "page" if "page" in firing else ("ticket" if "ticket" in firing else "")
    if policy.objective_from_tier and policy.aggregation == "minutes":
        burn_alert = sla_tiers.burn_alert_for(tier, burn_alert) if tier is not None and not tier.report_only else ""
    result = _judged(graded, unit.target_id, measure, start_text, end_text, burn_rates=burn_rates,
                     burn_alert=burn_alert)
    notes = [f"{measure.in_window} counted run(s) of {unit.sql_code} target {unit.target_no} in the window."]
    if measure.collection:
        notes.append(f"{measure.collection} run(s) closed because the node running them was gone, or by hand: "
                     "not counted.")
    if unknown:
        notes.append(f"No task carries sql_code {', '.join(unknown)}.")
    result = replace(result, reason=" ".join([result.reason, *notes]).strip())
    if policy.objective_from_tier and policy.aggregation == "minutes":
        result = C._graded_by_tier(result, tier=tier, server=unit.server_id)
    return result


def _judged(policy: SlaPolicy, target_id: str, measure: _Measure, start_text: str, end_text: str, *,
            burn_rates: dict[str, float | None] | None = None, burn_alert: str = "") -> SlaPolicyResult:
    from dbabrain.sla import compliance as C

    total, good = measure.total, measure.good
    actual = (good / total * 100.0) if total else None
    coverage = round(min(100.0, total / measure.expected * 100.0), 2) if measure.expected else (100.0 if total else 0.0)
    end = C._parse_time(end_text)
    freshness = max(0.0, (end - measure.newest.ended).total_seconds()) if measure.newest is not None else None
    current = "" if measure.newest is None else ("OK" if measure.newest.verdict == GOOD else "BAD")
    return C._judge_verdict(
        policy=policy, target_id=target_id, window_start=start_text, window_end=end_text, total_count=total,
        good_count=good, bad_count=total - good, actual_value=actual,
        actual_percent=round(actual, 4) if actual is not None else 0.0, expected_count=measure.expected,
        coverage=coverage, no_data=total == 0, collection_rows_count=measure.collection,
        failures_by_status=dict(measure.failures), affected_objects=1 if total - good > 0 else 0,
        current_status=current, freshness=freshness, samples_for_sufficiency=total,
        burn_rates=burn_rates, burn_alert=burn_alert)


def _aggregate_result(policy: SlaPolicy, measured: list[_Measure], start_text: str, end_text: str,
                      unknown: list[str]) -> SlaPolicyResult:
    from dbabrain.sla import compliance as C

    failures: dict[str, int] = {}
    for measure in measured:
        for key, count in measure.failures.items():
            failures[key] = failures.get(key, 0) + count
    newest = max((m.newest for m in measured if m.newest is not None), key=lambda run: run.ended, default=None)
    merged = _Measure(total=sum(m.total for m in measured), good=sum(m.good for m in measured),
                      expected=sum(m.expected for m in measured), newest=newest,
                      collection=sum(m.collection for m in measured), failures=failures, burn_counts={},
                      hold_seconds=max(m.hold_seconds for m in measured),
                      in_window=sum(m.in_window for m in measured))
    graded = policy if policy.freshness_threshold_seconds else replace(
        policy, freshness_threshold_seconds=merged.hold_seconds)
    result = _judged(graded, C.AGGREGATE_TARGET, merged, start_text, end_text)
    notes = [f"{merged.in_window} counted run(s) across {len(measured)} task target(s)."]
    if unknown:
        notes.append(f"No task carries sql_code {', '.join(unknown)}.")
    return replace(result, reason=" ".join([result.reason, *notes]).strip())


def _unscoped(policy: SlaPolicy, start_text: str, end_text: str, why: str) -> SlaPolicyResult:
    """One visible NO_DATA row, so a policy whose tasks are gone does not disappear from the page."""
    from dbabrain.sla import compliance as C

    empty = _Measure(total=0, good=0, expected=0, newest=None, collection=0, failures={}, burn_counts={},
                     hold_seconds=0, in_window=0)
    result = _judged(policy, C.AGGREGATE_TARGET, empty, start_text, end_text)
    return replace(result, reason=f"{result.reason} {why}".strip())
