"""A target's ``severity_map``: what a metric row's ALERT is lowered (or raised) to - never its grade (2.4.0.3).

The operator, 2026-12-18 (translated): *the severity map belongs to the report side only; the metric's grade is never
lowered - a result the metric grades CRITICAL stays CRITICAL, and only the alert is lowered to WARNING (or LOGGING)*.
Until 2.4.0.3 the collector applied the map before writing, so ``metric_results.status`` held the lowered word and the
grade survived only as the message's *severity remapped X->Y by metric_overrides* note: a disk at 96% read as a calm
LOGGING row on every page, and an SLA counted it good.

Now the collector writes the grade, and this module is the one place a map is read - by the alerts
(``reports.metrics_reports``, ``metrics.cli alert-summary``) to decide the level a row is told at, and by the pages to
mark a row whose alert is silenced. Values and rules only: it imports nothing of dbabrain but ``lib``.

The map is ``db_instances.json`` ``metrics``: a target-level ``severity_map``, one per metric under
``metric_overrides.<CODE>.severity_map``, and one per item under ``metric_overrides.<CODE>.metric_item_overrides.<item>
.severity_map`` - the more specific wins key by key. Rows written before 2.4.0.3 keep their lowered status and their
note (the operator: *what is stored stays as it is*); :func:`dbabrain.lib.health_model.downgraded_from` reads those.
"""

from __future__ import annotations

from typing import Any

from dbabrain.lib import metric_status

#: Statuses a map may name as a source or a destination.
STATUSES = frozenset(metric_status.RESULT_STATUSES)

#: How a row told at another level than its grade says so - the words the collector wrote into rows until 2.4.0.3,
#: which ``health_model.downgraded_from`` reads back, so an alert reads as it always did.
NOTE = "severity remapped {grade}->{alert} by metric_overrides"


def normalize(value: Any) -> str:
    """A status as the maps spell it: upper case, ``WARN`` read as ``WARNING``."""
    status = str(value or "").strip().upper()
    return "WARNING" if status == "WARN" else status


def coerce(raw: Any) -> dict[str, str]:
    """One stated map as ``{source: destination}``; a pair naming a status that is none is left out."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for key, value in raw.items():
        source, destination = normalize(key), normalize(value)
        if source in STATUSES and destination in STATUSES:
            out[source] = destination
    return out


def override_config(metrics_config: Any, metric_code: str) -> dict[str, Any]:
    """``metric_overrides.<CODE>`` of a target's ``metrics`` - the code matched case-blind; ``{}`` when none."""
    overrides = (metrics_config or {}).get("metric_overrides") if isinstance(metrics_config, dict) else None
    if not isinstance(overrides, dict):
        return {}
    matched = overrides.get(metric_code)
    if matched is None:
        wanted = str(metric_code or "").upper()
        matched = next((value for key, value in overrides.items() if str(key).upper() == wanted), None)
    return matched if isinstance(matched, dict) else {}


def item_override_config(metric_config: dict[str, Any], metric_item: str | None) -> dict[str, Any]:
    """``metric_item_overrides.<item>`` of one metric's override - the item matched case-blind; ``{}`` when none."""
    overrides = metric_config.get("metric_item_overrides") if isinstance(metric_config, dict) else None
    if not isinstance(overrides, dict) or not metric_item:
        return {}
    matched = overrides.get(metric_item)
    if matched is None:
        wanted = str(metric_item).lower()
        matched = next((value for key, value in overrides.items() if str(key).lower() == wanted), None)
    return matched if isinstance(matched, dict) else {}


def resolve(metrics_config: Any, metric_code: str, metric_item: str | None) -> dict[str, str]:
    """The map that applies to one row: the target's, then the metric's, then the item's, key by key.

    The target-level map is for a target where every metric of a kind is expected to fail - a mounted Data Guard
    standby refuses every connect - so a metric added later is quieted with the rest."""
    metrics = metrics_config if isinstance(metrics_config, dict) else {}
    metric_config = override_config(metrics, metric_code)
    merged = coerce(metrics.get("severity_map"))
    merged.update(coerce(metric_config.get("severity_map")))
    merged.update(coerce(item_override_config(metric_config, metric_item).get("severity_map")))
    return merged


def alert_level(metrics_config: Any, metric_code: str, metric_item: str | None, grade: Any) -> str:
    """The level a row graded ``grade`` is told at on this target: the map's word for it, else the grade itself."""
    current = normalize(grade)
    return resolve(metrics_config, metric_code, metric_item).get(current) or current


def note(grade: Any, alert: Any) -> str:
    """:data:`NOTE` for one row."""
    return NOTE.format(grade=normalize(grade), alert=normalize(alert))


def with_note(message: Any, grade: Any, alert: Any) -> str:
    """``message`` with :func:`note` after it, as the collector appended it until 2.4.0.3."""
    said = note(grade, alert)
    text = str(message or "")
    return f"{said[:1].upper()}{said[1:]}." if not text else f"{text} Policy: {said}."


def told_rows(rows: Any, maps: dict[str, Any]) -> list[Any]:
    """Each row as an alert tells it: ``maps`` is ``{target_id: the target's metrics config}``. A row a map moves is a
    copy (a dict) whose ``status`` is its alert level and whose message carries :func:`note` - every reader after it
    reads it as it read a lowered row before 2.4.0.3; a row no map moves is returned as it came. Rows are
    mapping-like: ``target_id``, ``metric_code``, ``metric_item``, ``status``, ``message``."""
    out: list[Any] = []
    for row in rows or ():
        config = maps.get(str(row["target_id"] or ""))
        if not config:
            # No map on its target: nothing else of the row is read.
            out.append(row)
            continue
        grade = normalize(row["status"])
        level = alert_level(config, str(row["metric_code"] or ""), str(row["metric_item"] or "") or None, grade)
        if level == grade:
            out.append(row)
            continue
        told = dict(row)
        told["status"] = level
        told["message"] = with_note(row["message"], grade, level)
        out.append(told)
    return out
