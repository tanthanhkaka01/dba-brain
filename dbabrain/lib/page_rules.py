"""How a report page reads and judges what is stored: ``reports_config.json`` ``page_rules``.

Nothing on a report page is hard-coded, nor how much time a figure is read over. The spans a figure is read over, the
thresholds the page grades by, how far back a section reads, when a server counts as stale and how many points a chart
draws were constants of six modules, and the same three spans were written twice. They are one object now, and the code
states none of them: a file without it stops the page, naming ``upgrade-config`` (step ``report-texts``), which writes
the shipped one.

* ``windows`` - the spans a figure is read over, **each counted back from the newest sample**, in the order printed:
  ``{key, label, short, seconds, min_fraction}``; a span with less than ``min_fraction`` of itself covered is not shown.
  Exactly one is ``newest_only`` - the latest interval or reading, within ``seconds``.
* ``graded_window`` - the key of the window a severity is taken from; the newest reading answers when it has none yet.
* ``judged_metrics`` - the metrics a page judges over the windows, not by their newest row, and ``how``: ``counter``
  (disk latency: the counters differenced for the figure, a direction with under ``min_ios`` I/Os left out; the severity
  is the collector's own that held. The latency that lasts is graded once, by the interval metrics that difference the
  same counters - until 2.7 the page graded them a second time, by a rule of its own that one burst could fill),
  ``gauge`` (the average, graded by ``warning`` / ``critical``), ``held`` (the severity the collector gave that held)
  and ``held_per_collection`` (the same across the metric's items, only ever lowering). ``items`` / ``item_suffix``
  narrow one to some of its items; ``lowest_is_worst`` reads the thresholds downwards. A ``held`` one may name the metric it is
  ``superseded_by``: where the server has a reading of that, this one is shown and judges nothing - one second an hour of a
  host's CPU, beside the metric that reads the whole of every quarter of an hour.
* ``held`` - ``share`` of the window's samples a severity must hold, and the fewest samples (``min_samples``).
* ``engine_cpu_percent`` - ``warning`` / ``critical`` of the database's own CPU where the host's is not read.
* ``read_back_seconds`` - how far back ``workload``, ``latency``, ``probe``, ``diagnostics`` and
  ``query_store_findings`` read, never more than the page's own window.
* ``stale_after_seconds`` - nothing newer than this on a ``server`` page, in the ``fleet``'s row of a server, or of a
  ``volume`` beside its newer reading: the past, not the present.
* ``late_after`` - a metric is late after ``missed_runs`` of its own interval, never before ``at_least_seconds``.
* ``charts`` - ``max_items`` (``max_database_items`` for the sizes), ``max_points``, ``min_points``.
* ``metric_groups`` - the metrics drawn first (``primary``), as diagnostics, and as database sizes; the rest are detail.
* ``table_rows`` - the most rows a table lists: ``catalog_files`` and ``catalog_logs`` per server, ``restores``, the
  workload's ``statements``, ``databases`` and ``waits``, ``latency_intervals`` per database, ``diagnostic_lines`` per source.
* ``alert_history`` - the alerts a page keeps after they are over (:mod:`dbabrain.lib.alert_history`): the most ``rows`` each page
  lists (``server``, ``fleet``); and ``items_per_metric``, how many of one metric's items the server page lists before it says how
  many more there are.
* ``restore_calendar`` - the most ``weeks`` a calendar draws, and the ``least_days`` it reaches back.
* ``cost_threshold_for_parallelism`` - a finding at or under ``finding_at``, and the advised range
  ``advised_from`` - ``advised_to`` (under its start is drift).
* ``meters`` - the colour of a figure the page itself draws, by what it measures (``{warning, critical, lowest_is_worst}``;
  one that only turns red states no ``warning``): the Query Store's storage, a tablespace, a process limit, a rollback
  segment's waits, a cache's hit ratio, the recovery area, a host's CPU and memory on the fleet page, and the score's own bar.
* ``score`` - what a ``critical`` and a ``warning`` take off 100, the most each may take, and the most a stale server has.
* ``standing_debt`` - the ``metrics`` whose finding is a debt of the estate and not something to act on today: listed and
  scored at its grade, in one card of the fleet page, while a server's verdict takes no more than ``verdict_at_most`` from
  it. Empty as shipped: which finding is a debt is the operator's to say.
* ``fleet_cards`` - which findings the fleet page draws a card of. It is the estate's page: a finding of one server is on that
  server's. A critical one is drawn from ``critical_from_servers`` servers on, a warning from ``warning_from_servers``, a card
  whose key ``always`` names (``page_texts.fleet_cards``) whatever it is; a note is drawn only so. Each names
  ``names_most`` servers at most and counts the others.
"""

from __future__ import annotations

from typing import Any

from dbabrain.lib import report_settings

__all__ = ["PAGE_RULES", "cost_advice", "cost_range", "debt_metrics", "graded_codes", "graded_window", "grades_by_value", "judged_rule", "newest_window", "on_the_fleet_page", "severity_by_value", "share_text", "span_text",
           "state_page_rules", "stated_page_rules", "superseded_by", "thresholds_text", "widest_seconds"]

PAGE_RULES = "page_rules"

#: ``{setting: its fields}``; every one is stated. ``windows`` and ``judged_metrics`` are lists, held below.
_OBJECTS = {
    "held": ("share", "min_samples"),
    "engine_cpu_percent": ("warning", "critical"),
    "stale_after_seconds": ("server", "fleet", "volume"),
    "late_after": ("missed_runs", "at_least_seconds"),
    "charts": ("max_items", "max_database_items", "max_points", "min_points"),
    "table_rows": ("catalog_files", "catalog_logs", "restores", "statements", "databases", "waits", "latency_intervals",
                   "diagnostic_lines"),
    "restore_calendar": ("weeks", "least_days"),
    "cost_threshold_for_parallelism": ("finding_at", "advised_from", "advised_to"),
    "score": ("critical", "critical_most", "warning", "warning_most", "stale_most"),
}
#: Settings that count things: whole numbers.
_COUNTS = {"charts": _OBJECTS["charts"], "table_rows": _OBJECTS["table_rows"],
           "restore_calendar": _OBJECTS["restore_calendar"], "held": ("min_samples",)}
_GROUPS = ("primary", "diagnostics", "database_size")
_METERS = ("query_store_storage", "tablespace_used", "process_limit_used", "rollback_wait", "cache_hit", "recovery_area_unreclaimable",
           "host_used", "score")
_KEYS = ("meters", "windows", "graded_window", "judged_metrics", "metric_groups", "standing_debt", "fleet_cards", "alert_history", *_OBJECTS)
_HISTORY_PAGES = ("server", "fleet")
#: How far back a block looks was stated here until 2.11 and is a setting of the block now (``lib.report_settings``):
#: ``{key: {its name there: (page, block, subject)}}``.
_MOVED = {
    "read_back_seconds": {
        "workload": ("server_metrics", "workload", ""), "latency": ("server_metrics", "latency", ""),
        "probe": ("server_metrics", "latency", "INSTANCE_STATUS"), "diagnostics": ("server_metrics", "diagnostics", ""),
        "query_store_findings": ("server_metrics", "query_store_findings", "")},
    "alert_history.shown_seconds": {
        f"{page}.{kind}": (*place, kind) for page, place in (("server", ("server_metrics", "incidents")), ("fleet", ("inventory", "came_and_went")))
        for kind in report_settings.ALERT_KINDS},
}
_FLEET_COUNTS = ("critical_from_servers", "warning_from_servers", "names_most")
#: What a standing debt may be worth to a verdict at most.
_DEBT_AT_MOST = ("WARNING", "OK")
#: ``{how: the fields it needs}``.
_HOW = {"counter": ("min_ios",), "gauge": ("warning", "critical"), "held": (),
        "held_per_collection": ()}


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0


def _hold_fields(record: Any, required: tuple[str, ...], optional: tuple[str, ...], where: str) -> None:
    if not isinstance(record, dict):
        raise ValueError(f"{where} is not an object")
    unknown = sorted(set(record) - {*required, *optional})
    if unknown:
        raise ValueError(f"{where}.{unknown[0]} is not a field of it (known: {', '.join(sorted({*required, *optional}))})")
    missing = [name for name in required if name not in record]
    if missing:
        raise ValueError(f"{where} states no {missing[0]}")


def _hold_numbers(record: dict[str, Any], names: tuple[str, ...], where: str) -> None:
    for name in names:
        if name in record and not _number(record[name]):
            raise ValueError(f"{where}.{name} must be a number above 0")


def _hold_texts(value: Any, where: str) -> None:
    if not isinstance(value, list) or not value or not all(isinstance(item, str) and item.strip() for item in value):
        raise ValueError(f"{where} must be a list of texts")


def _hold_order(limits: dict[str, Any], where: str) -> None:
    lowest = limits.get("lowest_is_worst") is True
    if "warning" in limits and (limits["critical"] > limits["warning"]) == lowest:
        raise ValueError(f"{where}: critical must be {'below' if lowest else 'above'} warning")


def _hold_windows(rules: dict[str, Any], where: str) -> None:
    windows = rules["windows"]
    if not isinstance(windows, list) or not windows:
        raise ValueError(f"{where}.windows must be a list with at least one window")
    keys: list[str] = []
    for index, window in enumerate(windows):
        at = f"{where}.windows[{index}]"
        newest = isinstance(window, dict) and window.get("newest_only") is True
        _hold_fields(window, ("key", "label", "short", "seconds") + (() if newest else ("min_fraction",)),
                     ("newest_only",), at)
        for name in ("key", "label", "short"):
            if not isinstance(window[name], str) or not window[name].strip():
                raise ValueError(f"{at}.{name} must be a text")
        _hold_numbers(window, ("seconds", "min_fraction"), at)
        if window.get("min_fraction", 1) > 1:
            raise ValueError(f"{at}.min_fraction must be at most 1")
        if window["key"] in keys:
            raise ValueError(f"{at}: the window {window['key']} is stated twice")
        keys.append(window["key"])
    if sum(1 for window in windows if window.get("newest_only") is True) != 1:
        raise ValueError(f"{where}.windows must have exactly one window with newest_only true")
    if rules["graded_window"] not in keys:
        raise ValueError(f"{where}.graded_window must be one of: {', '.join(keys)}")


def _hold_judged(rules: dict[str, Any], where: str) -> None:
    judged = rules["judged_metrics"]
    if not isinstance(judged, list):
        raise ValueError(f"{where}.judged_metrics must be a list")
    for index, metric in enumerate(judged):
        at = f"{where}.judged_metrics[{index}]"
        how = metric.get("how") if isinstance(metric, dict) else None
        if isinstance(metric, dict) and how not in _HOW:
            raise ValueError(f"{at}.how must be one of: {', '.join(_HOW)}")
        needed = _HOW.get(how, ())
        _hold_fields(metric, ("code", "how", *needed), ("items", "item_suffix", "lowest_is_worst", "why",
                                                        *(("superseded_by",) if how == "held" else ())), at)
        if "superseded_by" in metric and (not isinstance(metric["superseded_by"], str) or not metric["superseded_by"].strip()):
            raise ValueError(f"{at}.superseded_by must be a text")
        _hold_numbers(metric, needed, at)
        for name in ("items", "item_suffix"):
            if name in metric:
                _hold_texts(metric[name], f"{at}.{name}")
        if "warning" in needed:
            _hold_order(metric, at)


def _hold_history(history: Any, where: str) -> None:
    _hold_fields(history, ("rows", "items_per_metric"), (), where)
    _hold_fields(history["rows"], _HISTORY_PAGES, (), f"{where}.rows")
    for record, name, at in (*((history["rows"], page, f"{where}.rows") for page in _HISTORY_PAGES), (history, "items_per_metric", where)):
        if not isinstance(record[name], int) or isinstance(record[name], bool) or record[name] < 1:
            raise ValueError(f"{at}.{name} must be a whole number, 1 or more")


def stated_page_rules(document: Any) -> dict[str, Any]:
    """The rules ``reports_config.json`` states, whole. Raises ``ValueError`` naming what is missing or wrong: a limit
    taken from anywhere else would be one nobody configured."""
    rules = document.get(PAGE_RULES) if isinstance(document, dict) else None
    where = f"reports_config.json {PAGE_RULES}"
    hint = "run `dbabrain common upgrade-config` (step report-texts), which writes the shipped ones"
    if rules is None:
        raise ValueError(f"reports_config.json states no {PAGE_RULES}: {hint}")
    for name in _MOVED:
        if _taken(rules, name) is not None:
            raise ValueError(f"{where}.{name} is stated there no more: how far back a block looks is in the store, beside the block "
                             "(`dbabrain db report-setting`). Run `dbabrain common upgrade-config` (step report-texts), which takes "
                             "it out and says how to keep a value of your own")
    try:
        _hold_fields(rules, _KEYS, (), where)
    except ValueError as exc:
        raise ValueError(f"{exc}: {hint}" if "states no" in str(exc) else str(exc)) from None
    _hold_windows(rules, where)
    _hold_judged(rules, where)
    for name, fields in _OBJECTS.items():
        _hold_fields(rules[name], fields, (), f"{where}.{name}")
        _hold_numbers(rules[name], fields, f"{where}.{name}")
    _hold_fields(rules["meters"], _METERS, (), f"{where}.meters")
    for name in _METERS:
        _hold_fields(rules["meters"][name], ("critical",), ("warning", "lowest_is_worst"), f"{where}.meters.{name}")
        _hold_numbers(rules["meters"][name], ("critical", "warning"), f"{where}.meters.{name}")
        _hold_order(rules["meters"][name], f"{where}.meters.{name}")
    for name, fields in _COUNTS.items():
        for field in fields:
            if not isinstance(rules[name][field], int):
                raise ValueError(f"{where}.{name}.{field} must be a whole number")
    if rules["held"]["share"] > 1:
        raise ValueError(f"{where}.held.share must be at most 1")
    _hold_fields(rules["metric_groups"], _GROUPS, (), f"{where}.metric_groups")
    for name in _GROUPS:
        _hold_texts(rules["metric_groups"][name], f"{where}.metric_groups.{name}")
    debt = rules["standing_debt"]
    _hold_fields(debt, ("metrics", "verdict_at_most"), (), f"{where}.standing_debt")
    if debt["metrics"] != []:
        _hold_texts(debt["metrics"], f"{where}.standing_debt.metrics")
    if debt["verdict_at_most"] not in _DEBT_AT_MOST:
        raise ValueError(f"{where}.standing_debt.verdict_at_most must be one of: {', '.join(_DEBT_AT_MOST)}")
    _hold_history(rules["alert_history"], f"{where}.alert_history")
    fleet = rules["fleet_cards"]
    _hold_fields(fleet, (*_FLEET_COUNTS, "always"), (), f"{where}.fleet_cards")
    for name in _FLEET_COUNTS:
        if not isinstance(fleet[name], int) or isinstance(fleet[name], bool) or fleet[name] < 1:
            raise ValueError(f"{where}.fleet_cards.{name} must be a whole number, 1 or more")
    if fleet["always"] != []:
        _hold_texts(fleet["always"], f"{where}.fleet_cards.always")
    return rules


def _taken(rules: Any, name: str, *, out: bool = False) -> Any:
    """What ``rules`` states under the dotted ``name``, or ``None``; with ``out`` it is removed from them."""
    *parents, last = name.split(".")
    for parent in parents:
        rules = rules.get(parent) if isinstance(rules, dict) else None
    if not isinstance(rules, dict):
        return None
    return rules.pop(last, None) if out else rules.get(last)


def _take_out_the_moved(stated: dict[str, Any]) -> list[dict[str, str]]:
    """The periods that are settings of a block now, taken out; the command for each that was not the shipped one."""
    changes, shipped = [], report_settings.declared()
    for name, places in _MOVED.items():
        held = _taken(stated, name, out=True)
        if held is None:
            continue
        keep = []
        for key, (page, block, subject) in places.items():
            value = _taken(held, key)
            if _number(value) and value != shipped.period(page, block, subject):
                keep.append(f"dbabrain db report-setting --page {page} --block {block}{' --for ' + subject if subject else ''} --value {value:g}")
        changes.append({"where": PAGE_RULES, "field": name, "value": "removed: it is in the store, beside the block it is of"
                        + (f". To keep your own: {'; '.join(keep)}" if keep else "")})
    return changes


def state_page_rules(document: dict[str, Any], shipped: dict[str, Any]) -> list[dict[str, str]]:
    """Write each setting the node's file does not state, at the shipped value; one it states is the node's, whole.
    What ``upgrade-config`` (``report-texts``) runs. Returns the changes made, as the step reports them."""
    ours = (shipped or {}).get(PAGE_RULES)
    if not isinstance(document, dict) or not isinstance(ours, dict):
        return []
    stated = document.setdefault(PAGE_RULES, {})
    if not isinstance(stated, dict):
        return []
    missing = [name for name in ours if name not in stated]
    for name in missing:
        stated[name] = ours[name]
    changes = [{"where": PAGE_RULES, "field": name, "value": "the shipped setting"} for name in missing] + _take_out_the_moved(stated)
    # A counter states no threshold since 2.7: the interval metrics grade it, by their own collector_env.
    for metric in stated["judged_metrics"] if isinstance(stated.get("judged_metrics"), list) else []:
        if not isinstance(metric, dict) or metric.get("how") != "counter":
            continue
        gone = [name for name in ("warning", "critical") if metric.pop(name, None) is not None]
        if gone:
            changes.append({"where": f"{PAGE_RULES}.judged_metrics.{metric.get('code')}", "field": ", ".join(gone),
                            "value": "removed: the interval metrics grade the counters"})
    return changes


# --------------------------------------------------------------------------- #
# Reading them
# --------------------------------------------------------------------------- #
def newest_window(rules: dict[str, Any]) -> dict[str, Any]:
    return next(window for window in rules["windows"] if window.get("newest_only"))


def graded_window(rules: dict[str, Any]) -> dict[str, Any]:
    return next(window for window in rules["windows"] if window["key"] == rules["graded_window"])


def widest_seconds(rules: dict[str, Any]) -> float:
    """How much history fills the widest window."""
    return max(window["seconds"] for window in rules["windows"])


def judged_rule(rules: dict[str, Any], code: str, item: str) -> dict[str, Any] | None:
    """The rule a page judges this ``(code, item)`` by, or ``None``: its newest row is what it is."""
    for metric in rules["judged_metrics"]:
        if metric["code"] != code:
            continue
        if not metric.get("items") and not metric.get("item_suffix"):
            return metric
        if item in metric.get("items", ()) or str(item or "").endswith(tuple(metric.get("item_suffix", ()))):
            return metric
    return None


def grades_by_value(rules: dict[str, Any], code: str, item: str) -> bool:
    """Whether the page grades this ``(code, item)`` itself, by its value; every other grade is its collector's."""
    return "warning" in (judged_rule(rules, code, item) or {})


def superseded_by(rules: dict[str, Any], code: str, item: str) -> str:
    """The metric that judges in this one's place wherever a server has a reading of it, or ``""``."""
    return str((judged_rule(rules, code, item) or {}).get("superseded_by") or "")


def graded_codes(rules: dict[str, Any]) -> list[str]:
    """The metrics whose window decides though their newest row says nothing: those the page grades by value, and a
    counter, whose window may have held a severity its newest minute no longer has (Oracle grades its own)."""
    return sorted({metric["code"] for metric in rules["judged_metrics"]
                   if "warning" in metric or metric["how"] == "counter"})


def on_the_fleet_page(rules: dict[str, Any], *, key: str, severity: str, servers: int) -> bool:
    """Whether the fleet page draws a card: ``severity`` is the card's (``crit``, ``warn``, ``info``), ``servers`` how many it is about."""
    fleet = rules["fleet_cards"]
    least = {"crit": fleet["critical_from_servers"], "warn": fleet["warning_from_servers"]}.get(severity)
    return key in fleet["always"] or (least is not None and servers >= least)


def debt_metrics(rules: dict[str, Any]) -> frozenset[str]:
    """The metric codes whose finding is a standing debt (``standing_debt``)."""
    return frozenset(rules["standing_debt"]["metrics"])


def severity_by_value(metric: dict[str, Any], value: float | None) -> str:
    """``value`` against a rule's ``warning`` / ``critical``. No value is nothing to grade; downwards, neither is 0."""
    if value is None:
        return "OK"
    if metric.get("lowest_is_worst"):
        return ("OK" if value <= 0 else "CRITICAL" if value < metric["critical"]
                else "WARNING" if value < metric["warning"] else "OK")
    return "CRITICAL" if value >= metric["critical"] else "WARNING" if value >= metric["warning"] else "OK"


def share_text(rules: dict[str, Any]) -> str:
    """How much of a window a severity must hold, in words."""
    share = rules["held"]["share"]
    return "half" if share == 0.5 else f"{share * 100:g}%"


def thresholds_text(metric: dict[str, Any], unit: str) -> str:
    sign = "<" if metric.get("lowest_is_worst") else "≥"
    return f"WARN {sign} {metric['warning']:g} {unit} · CRITICAL {sign} {metric['critical']:g} {unit}"


def cost_range(rules: dict[str, Any]) -> str:
    rule = rules["cost_threshold_for_parallelism"]
    return f"{rule['advised_from']:g}–{rule['advised_to']:g}"


def cost_advice(rules: dict[str, Any], cost: float | None) -> str:
    """What to do about a cost threshold for parallelism below the advised range; ``""`` when it is not below it."""
    rule = rules["cost_threshold_for_parallelism"]
    if cost is None or cost >= rule["advised_from"]:
        return ""
    return f"cost threshold for parallelism = {cost:g} → raise to {cost_range(rules)}"


def span_text(seconds: float | None) -> str:
    """A span as a reader says it: ``45 min``, ``24 h``, ``2.5 h``."""
    if not seconds:
        return ""
    minutes = seconds / 60.0
    if minutes < 90:
        return f"{round(minutes)} min"
    hours = minutes / 60.0
    return f"{hours:.0f} h" if abs(hours - round(hours)) < 0.05 else f"{hours:.1f} h"
