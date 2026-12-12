"""Which minutes an instance was down although nothing could be measured in them (2.1.0).

The rule is ``dbabrain.lib.sla_tiers`` (one place, read by the doc and the tests); this module applies it
to what the store returns: the store names every minute whose samples were all connect-phase failures and,
for each, the targets the collector did reach in that minute; the inventory says how each target is
reached; a minute is down when a peer on the same route answered.

Read by the rolling windows (``compliance``) and the calendar months (``months``) alike, so the page's
two availability figures never count the same outage two ways.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from dbabrain.lib import event_policy, sla_tiers
from dbabrain.sla.models import SlaPolicy
from dbabrain.sla.storage import SlaStore


@dataclass
class TargetOutage:
    """What the store showed for one target: the minutes counted down, and how many failure-only
    minutes stayed unobserved because no peer proved the collector was working."""

    down: list[str] = field(default_factory=list)
    unobserved: int = 0
    #: The collector-failure rows of the down minutes - no longer a monitoring gap, so the data
    #: quality verdict stops counting them.
    down_rows: int = 0

    def down_since(self, start_text: str) -> int:
        start = str(start_text or "")[:16]
        return sum(1 for minute in self.down if minute >= start)


def routes_by_target(data_dir: str | Path | None = None) -> dict[str, str]:
    """``target_id`` -> how the collector reaches it, for every enabled target of the inventory.

    Every enabled target, not only those with metrics on: a peer's evidence is that it answered, and a
    target the policy does not judge can still prove the collector was up. ``{}`` when the inventory
    cannot be read - then no minute can be proven down and every one stays unobserved, as before 2.1.0.
    """
    try:
        from dbabrain.lib.data_sources import load_config_metric_targets

        targets = (load_config_metric_targets(data_dir=data_dir) if data_dir is not None
                   else load_config_metric_targets())
    except Exception:  # noqa: BLE001 - an unreadable inventory proves nothing; it must not end the run.
        return {}
    return {str(target.target_id): sla_tiers.access_route(getattr(target, "raw_config", None))
            for target in targets if getattr(target, "target_id", "")}


def outages(
    store: SlaStore,
    policy: SlaPolicy,
    *,
    expected_servers: list[str] | tuple[str, ...],
    window_start: str,
    window_end: str,
    routes: dict[str, str],
    include_archive: bool = False,
) -> dict[str, TargetOutage]:
    """Per target in scope, its down and unobserved failure-only minutes in [window_start, window_end)."""
    if not policy.unreachable_is_down:
        return {}
    rows = store.unreachable_minutes(
        target_ids=policy.target_ids,
        server_ids=tuple(expected_servers),
        db_types=policy.db_types,
        metric_codes=policy.metric_codes,
        down_error_types=sla_tiers.DOWN_ERROR_TYPES,
        collector_failure_types=event_policy.COLLECTOR_FAILURE_ERROR_TYPES,
        window_start=window_start,
        window_end=window_end,
        maintenance_windows=policy.maintenance_windows,
        include_archive=include_archive,
    )
    minutes: dict[tuple[str, str], tuple[list[tuple[str, str]], int]] = {}
    for target_id, minute, peer, failure_rows in rows:
        peers, _ = minutes.get((target_id, minute), ([], failure_rows))
        if peer:
            peers.append((peer, routes.get(peer, "")))
        minutes[(target_id, minute)] = (peers, failure_rows)
    out: dict[str, TargetOutage] = {}
    for (target_id, minute), (peers, failure_rows) in sorted(minutes.items()):
        entry = out.setdefault(target_id, TargetOutage())
        if sla_tiers.is_down_minute(routes.get(target_id, ""), peers, target_id=target_id):
            entry.down.append(minute)
            entry.down_rows += failure_rows
        else:
            entry.unobserved += 1
    return out
