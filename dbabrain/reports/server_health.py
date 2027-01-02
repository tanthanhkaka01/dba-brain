"""``server-metrics.html``: the verdict: the health areas, the problems grouped by metric, the timeline, the score.

Split out of ``reports/server_report.py``, which re-exports every name, so no import
changes.
"""

from __future__ import annotations
import datetime
import re
from pathlib import Path
from dbabrain.lib import alert_history, backup_policy, health_areas as area_table, health_model, interval_rates
from dbabrain.lib import page_rules as rule_table
from dbabrain.lib import restart_events, severity_map, target_flags
from dbabrain.lib.coerce import as_epoch, as_float
from dbabrain.lib.inventory_render import named_by_folder
from dbabrain.lib.json_io import load_json_file
from dbabrain.lib.store_reads import SUMMARY_UNIT
from dbabrain.reports import page_settings, page_texts
from dbabrain.reports.server_series import (
    SEVERITY_RANK,
    _is_percent_unit,
    metric_catalog,
    metric_label,
    metric_summary_items,
    severity_of,
)


# The health areas - which metric's rows answer which area, in the order the page draws them - are data:
# ``reports_config.json`` ``health_areas`` (``lib/health_areas.py`` says what each field means). They were a table
# here, under texts that had been data since 0.39.0 (``page_texts.areas``).
_HEALTH_AREAS: dict[str, list[dict]] = {}


def health_areas(path=None) -> list[dict]:
    """The areas this node's ``reports_config.json`` states, cached per file. A file that states none, or a field that is
    not one, stops the page by name: a table read from somewhere else would draw tiles nobody configured."""
    source = str(path or page_texts.REPORTS_CONFIG)
    if source not in _HEALTH_AREAS:
        _HEALTH_AREAS[source] = area_table.stated_health_areas(load_json_file(Path(source)))
    return _HEALTH_AREAS[source]


# What to do about it. Keyed by metric code; the area falls back to its own note.
#: What to do about a metric is the metric's own text, in ``metric_definitions.json`` -
#: ``report_policy.action``, with ``action_by_platform`` / ``action_by_db_type`` where the right
#: words differ by operating system or engine. It was a table in this module keyed by the code
#: alone, so one sentence was shown on every platform: a Linux host with errors in its journal was
#: told to read the Windows event log, on its own page and in the fleet page's card for a group
#: holding both.
GENERIC_ACTION = "Check the metric detail below."

#: The words a group of servers on several platforms is told apart by.
PLATFORM_NAMES = {"windows": "Windows", "linux": "Linux"}

_METRIC_ACTIONS: dict[str, dict] | None = None


def _texts(value: object) -> dict[str, str]:
    """``{key: sentence}`` from an ``action_by_*`` object - lower-cased keys, empty sentences dropped."""
    if not isinstance(value, dict):
        return {}
    return {str(key).strip().lower(): str(text).strip() for key, text in value.items() if str(text or "").strip()}


def metric_actions(path=None) -> dict[str, dict]:
    """``{code: {"action", "by_platform", "by_db_type"}}`` from each metric's ``report_policy``, cached.

    Best-effort, as every reader of the catalog here is: without the file a problem row falls back
    to its area's note rather than failing the page.
    """
    global _METRIC_ACTIONS
    if _METRIC_ACTIONS is not None and path is None:
        return _METRIC_ACTIONS
    from dbabrain.lib import data_sources
    from dbabrain.reports.server_series import METRIC_DEFINITIONS

    found: dict[str, dict] = {}
    try:
        for definition in data_sources.load_metric_definition_records(path or METRIC_DEFINITIONS):
            policy = definition.get("report_policy") if isinstance(definition.get("report_policy"), dict) else {}
            entry = {"action": str(policy.get("action") or "").strip(),
                     "by_platform": _texts(policy.get("action_by_platform")),
                     "by_db_type": _texts(policy.get("action_by_db_type"))}
            code = str(definition.get("metric_code") or "")
            if code and (entry["action"] or entry["by_platform"] or entry["by_db_type"]):
                found[code] = entry
    except (OSError, ValueError, AttributeError):
        found = {}
    if path is None:
        _METRIC_ACTIONS = found
    return found


def _platform_key(platform: object) -> str:
    """``windows`` / ``linux`` from what a collector or the inventory said (``Linux``, ``windows``), else ``""``."""
    text = str(platform or "").strip().lower()
    return text if text in PLATFORM_NAMES else ""


def _engine_key(db_type: object) -> str:
    """The engine's key as the definitions spell it (``postgres`` -> ``postgresql``), ``host`` for a server registered
    with no database; ``""`` when nobody said."""
    from dbabrain.lib import engine_sections

    key = engine_sections.section_of(db_type) if str(db_type or "").strip() else ""
    return key if key != "other" else ""


def series_severity(entry: dict) -> str:
    # No value to grade: the status is what the metric makes of a reading that failed.
    if entry.get("unread"):
        return health_model.severity_of(entry.get("status"))
    return health_model.current_severity(
        code=entry["code"], item=str(entry.get("item") or ""), status=entry.get("status"), value=entry.get("last"),
        rules=page_texts.page_rules())


def mark_silenced(series: list[dict], metrics_config: dict | None) -> list[dict]:
    """Each entry whose alert today's ``severity_map`` lowers carries ``silencedTo`` - the level it is told at: its
    status is its grade, and the page marks it *silenced* rather than repainting it. ``metrics_config`` is the
    server's ``db_instances.json`` ``metrics``; none, nothing is marked."""
    if not metrics_config:
        return series
    out = []
    for entry in series:
        alert = severity_map.alert_level(metrics_config, entry["code"], entry.get("item") or None, entry.get("status"))
        silenced = health_model.silenced_to(entry.get("status"), alert)
        out.append({**entry, "silencedTo": silenced} if silenced else entry)
    return out


def leave_to_the_policy(series: list[dict], backup: dict | None) -> list[dict]:
    """Each backup age graded by ``backup_policy.json`` - its newest point by what the policy says of it now, the earlier
    ones by the same limits - and not by the hours its collector's SQL carries (``backup_policy.rule_of_row``).

    ``byPolicy`` marks them: the verdict counts the policy's databases (:func:`build_findings`), so the problem list
    leaves these rows to it, or one late database was counted on two lines and by two limits."""
    out = []
    for entry in series:
        rule = backup_policy.rule_of_row(backup, entry["code"], entry.get("item"))
        if rule is not None:
            held = rule["state"] != backup_policy.NOT_REQUIRED
            entry = {**entry, "byPolicy": True, "status": rule["state"] if held else "OK",
                     "points": [[epoch, value, _by_limits(value, status, rule) if held else "OK"]
                                for epoch, value, status in entry["points"]]}
            if not rule["asked"]:
                entry.update(silencedTo="", message=f"{backup_policy.NOT_ASKED_TEXT} | {entry.get('message') or ''}".rstrip(" |"))
        out.append(entry)
    return out


def _by_limits(hours: float | None, status: str, rule: dict) -> str:
    """One earlier reading of a backup's age by the policy's limits. A reading that failed, or a rule without limits (a
    system database), keeps the reading's own grade."""
    if rule.get("critical_hours") is None or str(status or "").upper() in ("NO_DATA", "ERROR"):
        return status
    # -1 is the collectors' word for a backup that never was.
    if hours is None or hours < 0 or hours >= float(rule["critical_hours"]):
        return "CRITICAL"
    return "WARNING" if rule.get("warn_hours") is not None and hours >= float(rule["warn_hours"]) else "OK"


def series_downgraded(entry: dict) -> str:
    """The severity ``metrics.metric_overrides`` took off this entry, ``""`` when none was."""
    return health_model.downgraded_from(str(entry.get("message") or ""))


def _bytes_text(value: float) -> str:
    for unit, size in (("TB", 1024 ** 4), ("GB", 1024 ** 3), ("MB", 1024 ** 2)):
        if abs(value) >= size:
            return f"{value / size:,.2f} {unit}"
    return f"{value:,.0f} bytes"


def _value_text(entry: dict) -> str:
    if entry.get("numeric") and entry.get("last") is not None:
        value = entry["last"]
        unit = str(entry.get("unit") or "")
        # PostgreSQL's database size is stored in bytes: "48803043007 bytes" was the tile.
        if unit.lower() == "bytes":
            return _bytes_text(value)
        # A word for the kind of row, not for what is counted: a restart's row holds the seconds it was down, and read
        # "1506 event".
        if unit.lower() == restart_events.EVENT_UNIT:
            return "event"
        unit = "" if unit.lower() == SUMMARY_UNIT else unit
        number = f"{value:.0f}" if abs(value) >= 100 else f"{value:g}"
        suffix = ("%" if unit.lower().startswith(("percent", "pct", "%"))
                  else (f" {unit}" if unit else ""))
        return f"{number}{suffix}"
    # A collector-failure row has no value at all — that is what it is saying. "—" on the tile
    # reads as "nothing to report", which is the opposite of the truth.
    if entry.get("item") == health_model.COLLECTOR_ITEM and not entry.get("lastText"):
        return "collector failed"
    return str(entry.get("lastText") or "—")


def _selector_matches(selector: dict, entry: dict) -> bool:
    if entry["code"] != selector["code"]:
        return False
    item = str(entry.get("item") or "")
    items = selector.get("items")
    if items is not None and item not in items:
        return False
    suffixes = selector.get("item_suffix")
    if suffixes is not None and not item.endswith(tuple(suffixes)):
        return False
    contains = selector.get("item_contains")
    if contains is not None and contains not in item:
        return False
    if item in (selector.get("exclude") or ()):
        return False
    if selector.get("units") == "percent" and not _is_percent_unit(entry.get("unit")):
        return False
    return True


def area_members(spec: dict, series: list[dict], *, engine: str = "") -> list[tuple[int, dict]]:
    """``(priority, entry)`` for every series entry this area selects.

    ``priority`` is the selector's position in the area: the first selector is what the area is
    *about*, the rest are supporting evidence. It decides which value the tile shows when nothing
    is wrong, so a healthy CPU area shows CPU rather than whichever of its members happens to
    carry the largest number.
    """
    return [
        (priority, entry)
        for priority, selector in enumerate(spec.get("selectors") or [])
        if _selector_is_for(selector, engine)
        for entry in series
        if _selector_matches(selector, entry)
        # ``only_not_ok``: evidence that joins the area when it says something is wrong, and is never its value.
        and not (selector.get("only_not_ok") and series_severity(entry) == "OK")
    ]


def _not_ok_lines(spec: dict, members: list[tuple[int, dict]], *, worst: dict, engine: str) -> list[dict]:
    """What else is not OK in an area, one line per metric: CRITICAL before WARNING, then by name.

    A tile has one value, and ``(+3 more not OK)`` beside it named nothing: a full C: would have hidden a failing disk
    under the same tile. No metric outranks another here (critical before warning, and among criticals alphabetical).
    The tile's own metric is on its value and detail line already, so it has a line only when its finding is to be read
    whole (``show_message``)."""
    direction = -1 if spec.get("lowest_is_worst") else 1
    by_code: dict[str, list[dict]] = {}
    for _priority, entry in members:
        if series_severity(entry) in ("CRITICAL", "WARNING") and entry not in by_code.setdefault(entry["code"], []):
            by_code[entry["code"]].append(entry)
    lines = []
    for code, entries in by_code.items():
        if not entries:
            continue
        said = any(selector.get("show_message") for selector in spec["selectors"]
                   if selector["code"] == code and _selector_is_for(selector, engine))
        if code == worst["code"] and not said:
            continue
        top = max(entries, key=lambda entry: (SEVERITY_RANK[series_severity(entry)], direction * (entry.get("last") or 0)))
        lines.append({"severity": series_severity(top), "label": top["label"], "item": top["item"],
                      "value": _value_text(top), "more": len(entries) - 1, "collectedAt": top.get("lastAt"),
                      "message": str(top.get("message") or "") if said else "",
                      "silencedTo": str(top.get("silencedTo") or "")})
    return sorted(lines, key=lambda line: (-SEVERITY_RANK[line["severity"]], line["label"].lower()))


def _selector_is_for(selector: dict, engine: str) -> bool:
    """Whether a selector, or a whole area, is this server's engine's: ``engines`` only those, ``not_engines`` all but those."""
    if selector.get("engines") is not None and engine not in selector["engines"]:
        return False
    return engine not in (selector.get("not_engines") or ())


def build_areas(series: list[dict], *, backup: dict | None = None,
                freshness: dict | None = None, workload: dict | None = None,
                db_type: object = "", platform: object = "", damaged: list[dict] | None = None,
                unwatched: dict | None = None) -> list[dict]:
    """Current state of each health area: the worst thing in it, its value, and the rule.

    Selection is ``(severity, downgraded severity, selector priority, value)`` in that order.
    ``notOk`` (:func:`_not_ok_lines`) names the area's other metrics that are not OK, so the one shown hides none.
    Severity first because an area exists to say whether something is wrong; the severity a
    ``severity_map`` removed second, so a silenced finding is not hidden by a healthy neighbour;
    priority third so the tile answers its own question; value last so that among equals the
    fullest disk wins. Comparing raw values *first* is what let 53083 KB/s decide an area measured
    in percent.

    ``workload`` is the Workload block, read for one thing: how many of the host's CPUs the engine
    may use, which the CPU tile states beside its percentage (``capacity``).

    ``damaged``: ``backup_catalog_sections.damaged_breaks`` - the Backup tile is CRITICAL over them.
    ``unwatched``: :func:`os_unwatched` - each tile that reads the host's OS says it is not watched.
    """
    stale_codes = {row["code"] for row in (freshness or {}).get("metrics", [])
                   if row.get("state") in ("LATE", "FAILED")}
    # The metrics that ran on time and without an error - whether or not they returned a row.
    ran_clean = {row["code"] for row in (freshness or {}).get("metrics", [])
                 if row.get("state") == "OK"}
    # Every metric this target has or should have: what it produced, plus what the catalogue
    # says fits its engine and produced nothing. An area built only from SQL metrics none of
    # which is in this set is not a gap in collection - the engine has no such metric (TempDB
    # on PostgreSQL, the Agent's jobs on Oracle), and "not collected" sends a reader looking
    # for a collector that does not exist. Known only where freshness was computed.
    fits_target = ({row["code"] for row in (freshness or {}).get("metrics", [])}
                   | {row["code"] for row in (freshness or {}).get("notCollected", [])})
    sql_codes = {entry["code"] for entry in metric_catalog()
                 if entry["collector_type"] == "sql"} if fits_target else set()

    areas = []
    for spec in health_areas():
        if not _selector_is_for(spec, _engine_key(db_type)):
            continue
        # The area's own words, as they are said for this server's engine (page_texts.areas).
        base = {"key": spec["key"], **{field: page_texts.area_text(spec["key"], field, db_type=db_type,
                                                                   platform=platform)
                                       for field in ("label", "threshold", "note")}}
        base["reportJudged"] = False
        if spec.get("policy") == "backup":
            areas.append({**base, **_backup_area_state(backup, damaged=damaged)})
            continue
        members = area_members(spec, series, engine=_engine_key(db_type))
        if not members and spec.get("empty_is_ok"):
            ran = sorted(ran_clean.intersection(
                selector["code"] for selector in spec["selectors"]))
            if ran:
                areas.append({
                    **base, "status": "OK", "value": "none found",
                    "detail": ", ".join(metric_label(code) for code in ran)
                              + " ran and returned no rows",
                    "sourceCode": ran[0], "sourceItem": "", "collectedAt": None,
                    "stale": False, "downgradedFrom": ""})
                continue
        if not members and spec.get("figures") == "cpu":
            # No host and no engine CPU metric (Oracle without host access): the engine's own CPU
            # counters, from the Workload block, or why there is no reading.
            engine_tile = _engine_cpu_tile(series, workload)
            if engine_tile:
                areas.append({**base, **engine_tile})
                continue
        if not members and spec.get("only_when_collected"):
            # An engine's own area on a server that is not that engine: no tile at all. "Not
            # collected" would be a gap on the page for a metric the server does not have.
            continue
        if not members:
            codes = {selector["code"] for selector in spec["selectors"]
                     if _selector_is_for(selector, _engine_key(db_type)) and not selector.get("only_not_ok")}
            no_such_metric = bool(codes) and codes <= sql_codes and not codes & fits_target
            # The value is two words on purpose: it sits beside the tile's title, and a whole
            # sentence there wrapped the title at 1366 px. The sentence is the detail line - and it
            # names what is missing.
            areas.append({**base, "status": "UNKNOWN",
                          "value": "no such metric" if no_such_metric else "not collected",
                          "detail": ("this engine has no metric for this area" if no_such_metric
                                     else f"no row of {', '.join(sorted(codes))} for this server" if codes else ""),
                          "sourceCode": "", "sourceItem": "", "collectedAt": None, "stale": False,
                          "downgradedFrom": ""})
            continue
        # Severity, then the severity config *removed*, then priority, then value. The second key
        # is what keeps a silenced finding from being hidden by a genuinely healthy neighbour: a
        # CPU area holding a downgraded-from-CRITICAL cpu_usage and an OK load_average must show
        # the one somebody decided not to alert on, not the one that had nothing to say.
        # Between those a reading before none: a host that has just started has no interval yet, and its
        # one-second sample is still a figure.
        # The last key is "the fullest disk wins" - and for an area that counts what is *left*
        # (free megabytes, a hit ratio) the fullest is the smallest number, so the sign turns.
        direction = -1 if spec.get("lowest_is_worst") else 1
        priority, worst = max(
            members,
            key=lambda pair: (SEVERITY_RANK[series_severity(pair[1])],
                              SEVERITY_RANK.get(series_downgraded(pair[1]), 0),
                              pair[1].get("last") is not None or bool(pair[1].get("lastText")), -pair[0],
                              direction * (pair[1].get("last") or 0)),
        )
        status = series_severity(worst)
        not_ok = sum(1 for _priority, entry in members if series_severity(entry) != "OK")
        detail = f"{worst['label']} · {worst['item']}"
        if not_ok > 1:
            detail += f" (+{not_ok - 1} more not OK)"
        if worst.get("last") is None and not worst.get("lastText") and worst.get("message"):
            # No figure, and the collector says why: a host that has just started has no interval yet.
            detail += f" · {str(worst['message']).split(', ')[0]}"
        # An area whose own metric is late or failing does not get to report OK from the last
        # sample that worked. It reports what it is: unknown, and why.
        # A selector for another engine is not this tile's: its lateness says nothing of it.
        # Nor is evidence that joins only when it is not OK (``only_not_ok``).
        stale = sorted(stale_codes.intersection(
            selector["code"] for selector in spec["selectors"]
            if _selector_is_for(selector, _engine_key(db_type)) and not selector.get("only_not_ok")))
        if stale and status == "OK":
            status = "UNKNOWN"
            detail = f"{', '.join(stale)} is late or failing — this area is not current"
        capacity, capacity_note = (
            _cpu_capacity(series, workload, worst) if spec.get("figures") == "cpu"
            else (_memory_capacity(series), "") if spec.get("figures") == "memory"
            else (_disk_capacity(worst, members), "") if spec.get("figures") == "volumes"
            # The graded hour beside the latest interval and the day, so a spike that is over
            # and a slow day that is not both show on the tile.
            else (worst.get("windowLine") or "", "") if spec.get("figures") == "window"
            else ("", ""))
        if worst.get("supersededBy"):
            detail = f"{detail} · one sample, not judged: {worst['supersededBy']} has no reading now"
        elif worst.get("windowLine") and spec.get("figures") != "window":
            # Every other tile judged on the hour says so on its source line.
            detail = f"{detail} · {worst['windowLine']}"
        areas.append({
            **base, "status": status, "value": _value_text(worst), "detail": detail,
            # What the percentage is of, in figures; and, where it changes how to read the tile, why.
            "capacity": capacity, "capacityNote": capacity_note,
            "sourceCode": worst["code"], "sourceItem": worst["item"],
            # Of the metric on the tile, not of the tile: its other metrics were graded by their collectors.
            "reportJudged": bool(spec.get("report_judged")) and rule_table.grades_by_value(
                page_texts.page_rules(), worst["code"], str(worst["item"] or "")),
            "unit": str(worst.get("unit") or ""), "collectedAt": worst.get("lastAt"),
            "stale": bool(stale), "priority": priority,
            # Not part of the status: the tile stays the colour config asked for. It is the
            # missing half of the sentence — "this value crossed the rule printed above it, and
            # somebody decided that is not an alert here".
            "downgradedFrom": series_downgraded(worst),
            # Its grade is the status; a severity_map tells its alert at this (mark_silenced).
            "silencedTo": str(worst.get("silencedTo") or ""),
            "notOk": _not_ok_lines(spec, members, worst=worst, engine=_engine_key(db_type)),
        })
    if unwatched:
        # Each tile that reads the host's OS says it is not watched: its value, where one shows, is the engine's
        # own reading or an old sample - the tile still carries it, and the verdict counts the WARNING.
        os_codes = {entry["code"] for entry in metric_catalog() if entry["collector_type"] == unwatched["collector"]}
        line = unwatched_said(unwatched)
        reads_os = {spec["key"] for spec in health_areas()
                    if any(selector["code"] in os_codes for selector in spec["selectors"])}
        areas = [{**area, "unwatched": line} if area["key"] in reads_os else area for area in areas]
    return areas


# --------------------------------------------------------------------------------------------- #
# Capacity: what the percentage on a tile is a percentage *of*.
#
# "CPU 5.12%" on a 60-CPU host that SQL Server Standard may use 48 of, "Memory 63%" of 400 GB, a
# disk at 83% that is 172 GB from full - each tile carried the first number and none of the second,
# so a reader had to open the charts to learn whether 83% was a crisis or a week of headroom. The
# collectors already state the totals in their messages; these read them back, for every engine.
# --------------------------------------------------------------------------------------------- #

_CONTAINER_MEMORY = re.compile(r"mem_usage=(\S+)\s*/\s*(\S+)")
#: What the pair's second figure is (009_docker_container_stats.sh, 2.2): a container with no memory limit
#: has the host's RAM there. A row from before it says neither, and the page says so.
_CONTAINER_MEMORY_BASIS = re.compile(r"mem_basis=(\w+)")
_CONTAINER_MEMORY_OF = {"limit": "container limit", "host_no_limit": "host RAM (no container limit)"}


def _message_fields(entry: dict | None) -> dict[str, str]:
    if not entry:
        return {}
    return interval_rates.message_fields(entry.get("message"))


def _series_entry(series: list[dict], code: str, item: str) -> dict | None:
    return next((entry for entry in series
                 if entry.get("code") == code and entry.get("item") == item), None)


def _size_pair(used_gb: float, total_gb: float) -> str:
    """``used / total`` in one unit, the one the total reads best in."""
    if total_gb >= 1024:
        return f"{used_gb / 1024:.2f} / {total_gb / 1024:.2f} TB"
    if total_gb >= 100:
        return f"{used_gb:,.0f} / {total_gb:,.0f} GB"
    return f"{used_gb:.1f} / {total_gb:.1f} GB"


def _size(gb: float) -> str:
    if gb >= 1024:
        return f"{gb / 1024:.2f} TB"
    return f"{gb:,.0f} GB" if gb >= 100 else f"{gb:.1f} GB"


def _cpu_topology(fields: dict) -> str:
    """The host's processors as its OS counted them: ``3 sockets, 17 cores (8 + 6 + 3)``.

    One form for every host, and nothing in it the collector did not write. The tile used to choose
    between ``2 sockets × 16 cores`` and ``3 sockets, 17 cores`` by whether the total divided by the
    sockets - so two servers' tiles read differently, and the ``×`` claimed every socket alike,
    which a virtual machine need not be: the guest behind ``3 sockets, 17 cores`` has 8 + 6 + 3. The
    collectors write each socket's cores since 0.32.0 (``cores_per_socket``); a row from before has
    the totals only, and the tile prints the totals only.
    """
    sockets = as_float(fields.get("sockets"))
    cores = as_float(fields.get("cores"))
    per_socket = [part for part in str(fields.get("cores_per_socket") or "").split("+") if part]
    parts = []
    if sockets:
        parts.append(f"{int(sockets)} socket{'' if int(sockets) == 1 else 's'}")
    if cores:
        text = f"{int(cores)} cores"
        if sockets and int(sockets) > 1 and len(per_socket) == int(sockets):
            text += f" ({' + '.join(per_socket)})"
        parts.append(text)
        # Why 32 logical CPUs sit beside 16 cores: the OS counts each core's threads. Said only
        # from the two counts the collector read, and only when they divide.
        logical = as_float(fields.get("logical_cpus"))
        if logical and int(logical) > int(cores) and int(logical) % int(cores) == 0:
            parts.append(f"{int(logical) // int(cores)} threads per core")
    return ", ".join(parts)


def _cpu_capacity(series: list[dict], workload: dict | None,
                  shown: dict | None = None) -> tuple[str, str]:
    """``48 / 60 CPUs online / total``, and - when those differ - what that does to the tile.

    ``shown`` is the entry the tile prints. When it is the engine's row on SQL Server on Linux
    (``cpu_basis=sql_process``) the percentage is SQL Server's own share: the host's idle time is
    not reported there (0.31.0), and the note says so rather than let it read as the host's.
    """
    if (shown or {}).get("code") == "DOCKER_CONTAINER_STATS":
        return _container_cpu_capacity(shown)
    host = _message_fields(_series_entry(series, "OS_CPU_USAGE", "cpu_usage"))
    engine = _message_fields(_series_entry(series, "SYSTEM_CPU_MEMORY", "cpu"))
    facts = (workload or {}).get("cpu") or {}
    total = (as_float(host.get("logical_cpus")) or facts.get("total")
             or as_float(engine.get("sql_visible_cpu_count")))
    online = facts.get("online") or as_float(engine.get("scheduler_count"))
    if not total:
        return "", ""
    total = int(total)
    # The pair whenever the engine's count is known, equal or not: "32 CPUs" alone did not say
    # whether the engine had been asked how many it may use, beside a "48 / 60" on the next server.
    # Logical CPUs, said so: the cores beside them are physical, and "32 CPUs · 16 cores" read as a
    # contradiction.
    text = f"{int(online)} / {total} logical CPUs online / total" if online else f"{total} logical CPUs"
    online = int(online) if online else total
    topology = _cpu_topology(host)
    if topology:
        text += f" · {topology}"
    note = ""
    if online < total:
        who = facts.get("engine") or "the database"
        reason = facts.get("limit") or f"{who} runs on {online} of them"
        # The tile is the host's CPU. With the engine held to part of the host, the engine at full
        # load is this share of the tile - well under the CRITICAL line drawn above it.
        note = (f"{reason[0].upper()}{reason[1:]}, so {who} saturated reads about "
                f"{round(online * 100 / total)}% on this tile.")
    if (shown or {}).get("code") == "SYSTEM_CPU_MEMORY" and engine.get("cpu_basis") == "sql_process":
        basis = ("SQL Server on Linux does not report the host's idle time: this is SQL Server's "
                 "own share of the CPU, not the host's.")
        note = f"{note} {basis}".strip()
    return text, note


def _container_cpu_capacity(entry: dict) -> tuple[str, str]:
    """``1.35 of 8 CPUs busy``, and what the 8 is: the container's limit, or the host's count.

    `docker stats` counts in CPUs, so the tile used to print ``319%`` with nothing to divide it by.
    The collector reads the denominator - ``--cpus``, a CPU quota, a cpuset, else the daemon's
    count of the host's CPUs - and names which; a row from before it has none, and the tile says so
    instead of choosing one.
    """
    fields = _message_fields(entry)
    cpus = as_float(fields.get("cpus"))
    busy = as_float(fields.get("cpus_busy"))
    if busy is None:
        raw = as_float(str(fields.get("cpu") or "").rstrip("%"))
        busy = raw / 100 if raw is not None else None
    if not cpus:
        return ("", "docker stats counts in CPUs (100% is one CPU busy); this row does not say how "
                    "many CPUs the container may use.")
    text = f"{busy:.2f} of {cpus:g} CPUs busy" if busy is not None else f"{cpus:g} CPUs"
    basis = str(fields.get("cpus_basis") or "")
    if basis == "host_no_limit":
        note = f"No CPU limit is set on the container: its share is of the host's {cpus:g} CPUs."
    elif basis == "limit_cpus":
        note = f"The container is limited to {cpus:g} CPUs (--cpus)."
    elif basis == "limit_cpu_quota":
        note = f"The container is limited to {cpus:g} CPUs by its CPU quota."
    elif basis.startswith("cpuset_"):
        note = f"The container is pinned to CPUs {basis[len('cpuset_'):].replace(';', ',')}."
    else:
        note = ""
    return text, note


def _engine_cpu_tile(series: list[dict], workload: dict | None) -> dict | None:
    """The CPU tile from the engine's own CPU counters, where nothing else measures the CPU.

    An Oracle reached without host access has no OS metric and no engine CPU row; its Workload
    section differences ``v$sysstat`` / ``v$sys_time_model`` into a percentage of the CPUs it may
    use, and the tile read *not collected* beside it. With ``timed_statistics`` off the instance
    times nothing - the collector reads the parameter, and the tile says that rather than 0%.
    """
    facts = (workload or {}).get("cpu") or {}
    capacity, _note = _cpu_capacity(series, workload)
    common = {"capacity": capacity, "capacityNote": "", "sourceCode": "PERFORMANCE_WORKLOAD_COUNTERS",
              "sourceItem": "cpu_usage_ms", "collectedAt": as_epoch((workload or {}).get("asOf")),
              "stale": False, "downgradedFrom": "", "unit": "percent", "reportJudged": True}
    if str(facts.get("timedStatistics") or "").upper() == "FALSE":
        return {**common, "status": "UNKNOWN", "value": "not timed",
                "detail": ("timed_statistics=FALSE on this instance: the database records no CPU "
                           "time, so its CPU use cannot be read from it")}
    row = next((row for group in (workload or {}).get("groups") or []
                for row in group.get("rows") or [] if row.get("key") == "cpu_pct"), None)
    if not row:
        return None
    values = row.get("values") or {}
    # The graded window first, the newest interval next, then the other spans (page_rules.windows).
    rules = page_texts.page_rules()
    first = [rules["graded_window"], rule_table.newest_window(rules)["key"]]
    windows = sorted(rules["windows"], key=lambda window: first.index(window["key"]) if window["key"] in first else len(first))
    read = [(window, (values.get(window["key"]) or {}).get("total")) for window in windows]
    graded = next((total for window, total in read if window["key"] in first and total is not None), None)
    if graded is None:
        return None
    status = rule_table.severity_by_value(rules["engine_cpu_percent"], graded)
    shown = " · ".join(f"{window['short']} {total:g}%" for window, total in read if total is not None)
    return {**common, "status": status, "value": f"{graded:g}%",
            "detail": f"the database's own CPU, from its counters: {shown} · {row.get('source') or ''}".rstrip(" ·")}


def _memory_capacity(series: list[dict]) -> str:
    """``254 / 400 GB used / total`` from the OS, the engine's view, or the container's limit.

    On SQL Server on Linux the engine's view is of its own limit (``memory_scope=sql_server_limit``,
    mssql-conf ``memory.memorylimitmb``), and a server page printed it as the host's RAM - 24 GB
    on a host of about 64 (0.31.0). The OS's total still comes first; the engine's is labelled for
    what it is.
    """
    os_mem = _message_fields(_series_entry(series, "OS_MEMORY_USAGE", "memory_usage"))
    sys_mem = _message_fields(_series_entry(series, "SYSTEM_CPU_MEMORY", "system_memory"))
    sql_mem = _message_fields(_series_entry(series, "SYSTEM_CPU_MEMORY", "sql_memory"))
    text = ""
    of_what = "total"
    total, used = as_float(os_mem.get("total_gb")), as_float(os_mem.get("used_gb"))
    available = as_float(os_mem.get("available_gb"))
    if not total:
        total_mb = as_float(sys_mem.get("total_physical_memory_mb"))
        available_mb = as_float(sys_mem.get("available_physical_memory_mb"))
        if total_mb and available_mb is not None:
            total, available = total_mb / 1024, available_mb / 1024
            used = total - available
            if sys_mem.get("memory_scope") == "sql_server_limit":
                of_what = "SQL Server's limit"
    if total and used is not None:
        text = f"{_size_pair(used, total)} used / {of_what}"
        if available is not None:
            text += f" · {_size(available)} available"
    else:
        container = next((entry for entry in series if entry.get("code") == "DOCKER_CONTAINER_STATS"
                          and str(entry.get("item") or "").endswith(":memory")), None)
        # DOCKER_CONTAINER_STATS separates its fields with spaces, not commas: read the pair itself.
        usage = _CONTAINER_MEMORY.search(str((container or {}).get("message") or ""))
        if usage:
            # A container with no limit read "used / container limit" over the host's RAM.
            basis = _CONTAINER_MEMORY_BASIS.search(str((container or {}).get("message") or ""))
            of_what = _CONTAINER_MEMORY_OF.get(basis.group(1) if basis else "",
                                               "docker's limit (not read whether the container has one)")
            text = f"{usage.group(1)} / {usage.group(2)} used / {of_what}"
    # `sql_memory_held_mb` is the collector's own choice of figure (committed on Linux, where the
    # process figure read 4.1 GB beside a Total Server Memory of 21.2); rows from before 0.34.0
    # carry only the process figure.
    held_mb = (as_float(sql_mem.get("sql_memory_held_mb"))
               or as_float(sql_mem.get("sql_physical_memory_in_use_mb")))
    if text and held_mb:
        text += f" · SQL Server holds {_size(held_mb / 1024)}"
    return text


def _volume_key(item: str) -> str:
    """``C:\\`` and ``C:`` are one volume. A Linux root is ``/`` and not nothing: stripped, the volume that is most of the host
    was left out of the tile's line, and one named by a folder of it would have stood alone for it."""
    text = str(item or "").strip()
    return text.rstrip("\\/").rstrip(":").upper() or text[:1]


def _volume_sizes(entry: dict) -> tuple[float, float, float] | None:
    """``(used, total, free)`` GB of a volume row, from whichever fields its collector wrote."""
    fields = _message_fields(entry)
    total = as_float(fields.get("total_gb"))
    free = as_float(fields.get("free_gb"))
    used = as_float(fields.get("used_gb"))
    if not total:
        return None
    if used is None and free is not None:
        used = total - free
    if free is None and used is not None:
        free = total - used
    if used is None or free is None:
        return None
    return used, total, free


def _disk_capacity(worst: dict, members: list[tuple[int, dict]]) -> str:
    """The worst volume as ``used / total`` and its free space, then every volume together."""
    volumes: dict[str, tuple[str, tuple[float, float, float]]] = {}
    seen_at: dict[str, float] = {}
    os_read: list[float] = []
    stopped = page_texts.page_rules()["stale_after_seconds"]["volume"]
    # The newer reading of a volume wins when the other collector has stopped. A container's
    # volume is named by its mount, not by the item that carries the container's name.
    for code in ("OS_DISK_USAGE", "STORAGE_DISK_FREE_SPACE", "DOCKER_CONTAINER_STATS"):
        for _priority, entry in members:
            if entry.get("code") != code:
                continue
            sizes = _volume_sizes(entry)
            key = _volume_key(entry.get("item"))
            name = _message_fields(entry).get("mount") or str(entry.get("item") or "")
            at = float(entry.get("lastAt") or 0)
            if code == "OS_DISK_USAGE" and sizes:
                os_read.append(at)
            elif named_by_folder(entry.get("message")) and any(at - read <= stopped for read in os_read):
                continue                    # one of the OS's volumes, named by a folder of its files: not a second one
            # A later collector replaces an earlier one only when that one has stopped (older by
            # more than ``stale_after_seconds.volume``); within one cycle OS_DISK_USAGE, read first, is kept.
            if sizes and key and (key not in volumes or at - seen_at[key] > stopped):
                volumes[key] = (name, sizes)
                seen_at[key] = at
    if not volumes:
        return ""
    worst_key = _volume_key(worst.get("item"))
    if worst_key in volumes:
        name, (used, total, free) = volumes[worst_key]
        text = f"{name} {_size_pair(used, total)} used / total · {_size(free)} free"
    else:
        # The worst reading is a file, not a volume - the fullest volume is still worth a line.
        name, (used, total, free) = max(volumes.values(), key=lambda pair: pair[1][0] / pair[1][1])
        text = f"fullest volume {name} {_size_pair(used, total)} · {_size(free)} free"
    if len(volumes) > 1:
        all_free = sum(sizes[2] for _name, sizes in volumes.values())
        all_total = sum(sizes[1] for _name, sizes in volumes.values())
        text += f" · {len(volumes)} volumes, {_size(all_free)} free of {_size(all_total)}"
    return text


def _backup_area_state(backup: dict | None, *, damaged: list[dict] | None = None) -> dict:
    """The Backup tile, from the per-database policy rather than from a metric row.

    See :mod:`dbabrain.lib.backup_policy`. The old rule took the largest number out of mixed
    FULL/DIFF/LOG/job rows, which on the ERP FCI produced ``OK 3185 hours_since_last_backup``
    under a stated 48-hour threshold — the number was the finding and the status was the wrong
    row's.
    """
    if damaged:
        # A backup its server can no longer read, inside its restore window: CRITICAL whatever the policy says
        # of the newest backups - they may all be on time while a chain of the past days is broken.
        summary = (backup or {}).get("summary") or {}
        first = damaged[0]
        said = ("no backup asked" if summary.get("status") == backup_policy.NOT_REQUIRED else
                f"{summary.get('compliant', 0)}/{summary.get('eligible', 0)} compliant")
        policy = f" · policy: {said}" if backup and backup.get("databases") else ""
        return {"status": "CRITICAL", "value": f"{len(damaged)} damaged",
                "detail": damaged_said(first) + (f" (+{len(damaged) - 1} more damaged)" if len(damaged) > 1 else "")
                + policy,
                "sourceCode": "", "sourceItem": "catalog", "collectedAt": first.get("at"), "stale": False,
                "downgradedFrom": ""}
    if not backup or not backup.get("databases"):
        return {"status": "UNKNOWN", "value": "not collected", "detail": "",
                "sourceCode": "", "sourceItem": "", "collectedAt": None, "stale": False,
                "downgradedFrom": ""}
    summary = backup.get("summary") or {}
    unasked = summary.get("status") == backup_policy.NOT_REQUIRED
    return {
        "status": str(summary.get("status") or "UNKNOWN"),
        "value": "not required" if unasked else f"{summary.get('compliant', 0)}/{summary.get('eligible', 0)} compliant",
        # Where the copies are, on a green tile too; a red one is its reason alone.
        "detail": " · ".join(part for part in (
            str(summary.get("reason") or ""),
            f"{summary['notRequired']} database(s) no backup is asked of" if summary.get("notRequired") and not unasked else "",
            "" if summary.get("status") == "CRITICAL" else str(summary.get("kept") or "")) if part),
        "sourceCode": "BACKUP_LAST_RESULT", "sourceItem": "policy",
        "collectedAt": summary.get("collectedAt"), "stale": False,
        # The backup tile is decided by policy, not by a metric row, so no severity_map ever
        # reaches it. Stated rather than left absent, so every tile has the same shape.
        "downgradedFrom": "",
    }


def damaged_said(item: dict) -> str:
    """One damaged backup file (``backup_catalog_sections.damaged_breaks``) in a sentence: which, when, the host's
    words, and the window its loss breaks."""
    reach = "" if item.get("reach") is not None else "; its entry states no point-in-time reach"
    return (f"{item['file']} ({item['database'] or 'its database'}, {item['type']}) damaged on its server"
            f"{' at ' + str(item['at']) if item.get('at') else ''}: {item['why'] or 'no reason recorded'}"
            f"{' - ' + item['gap'] if item.get('gap') else ''}{reach}")


def collection_state(record: dict | None) -> dict:
    """Whether metrics are collected from this server, and if not, since when and why.

    A server's page showed only inventory fields and did not say why so little (until 2.1) - its
    ``metrics.enabled`` was false, and nothing on the page said so. The reason and the date are what
    ``metric-toggle`` keeps in ``metrics.off_notes``; a record switched off by hand before that has
    neither, and the page says the switch alone. ``{}`` when everything is collected, so a collecting
    server's page is exactly as it was.
    """
    if not isinstance(record, dict):
        return {}
    metrics = record.get("metrics") if isinstance(record.get("metrics"), dict) else {}
    notes = metrics.get("off_notes") if isinstance(metrics.get("off_notes"), dict) else {}

    def noted(scope: str) -> dict:
        note = notes.get(scope) if isinstance(notes.get(scope), dict) else {}
        return {"since": str(note.get("at") or ""), "reason": str(note.get("reason") or "")}

    if not target_flags.is_target_enabled(record):
        return {"off": True, "scope": "server", "since": "", "reason": ""}
    if not target_flags.is_metrics_enabled(record):
        return {"off": True, "scope": "all", **noted("all")}
    classes = [str(item or "").strip().lower() for item in (metrics.get("disabled_collector_types") or [])
               if str(item or "").strip()]
    if classes:
        return {"off": False, "collectorsOff": [{"collector": name, **noted(f"collector:{name}")}
                                                for name in classes]}
    return {}


def os_unwatched(collection: dict | None, *, os_collector: str) -> dict:
    """Whether this server's OS goes unwatched by a switch (a warning, never a state of its own): ``{"reason": ...,
    "since": ..., "why": ...}`` or ``{}``. From :func:`collection_state`: metrics off for the whole server, or
    ``os_collector`` - the collector type that reads the host - among its ``disabled_collector_types``. A server
    switched off altogether (``active: false``) is retired, not unwatched."""
    if not collection:
        return {}
    if collection.get("off"):
        if collection.get("scope") == "server":
            return {}
        return {"reason": "metrics are switched off (metrics.enabled: false)", "collector": os_collector,
                "since": str(collection.get("since") or ""), "why": str(collection.get("reason") or "")}
    for note in collection.get("collectorsOff") or ():
        if str(note.get("collector") or "") == os_collector:
            return {"reason": f"the {os_collector} collector is switched off", "collector": os_collector,
                    "since": str(note.get("since") or ""), "why": str(note.get("reason") or "")}
    return {}


def unwatched_said(unwatched: dict) -> str:
    """:func:`os_unwatched` in a line: what is off, since when, and why - each said missing where it is."""
    return (f"OS not watched - {unwatched['reason']}, "
            f"{'since ' + unwatched['since'] if unwatched.get('since') else 'date not recorded'}, "
            f"{'reason: ' + unwatched['why'] if unwatched.get('why') else 'no reason recorded'}")


#: The most databases a finding names of one reason; the tile and the Backups page have the rest.
FINDING_NAMES = 5


def build_findings(*, damaged: list[dict] | None = None, unwatched: dict | None = None, backup: dict | None = None,
                   metrics_config: dict | None = None) -> list[dict]:
    """The facts the verdict counts that no metric row carries: each damaged backup file inside its restore window,
    CRITICAL; an OS nobody watches, WARNING - neither OK nor a state of its own. A metric's problem has its row;
    these come from the backup catalog and the inventory's switches, and until 2.4 a server read HEALTHY with a
    broken LOG chain and its OS collector off.

    And the databases outside the backup policy, which the Backup tile alone said: a server read WARNING, no critical,
    over a tile that was CRITICAL. ``count`` is how many things a line stands for."""
    out = [{"severity": "CRITICAL", "area": "backup", "text": damaged_said(item), "count": 1, "silencedTo": "",
            "fromCatalog": True} for item in damaged or ()]
    out += backup_policy.verdict(backup, metrics_config=metrics_config, most=FINDING_NAMES)
    if unwatched:
        out.append({"severity": "WARNING", "area": "os", "text": unwatched_said(unwatched), "count": 1, "silencedTo": ""})
    return out


def all_silenced(found: list[dict]) -> bool:
    """Is every CRITICAL among ``found`` (problem items and findings) one whose alert a ``severity_map`` lowers? The grade
    stays CRITICAL; the page says beside it that nobody is told, or it reads as one nobody has seen."""
    critical = [item for item in found if item["severity"] == "CRITICAL"]
    return bool(critical) and all(item.get("silencedTo") for item in critical)


_age_hint = health_model.age_hint


def metric_action_for(code: str, *, platform: object = "", db_type: object = "") -> tuple[str, str]:
    """``(what to do, whom it is for)`` for ``code`` on a server of that operating system and engine.

    The engine's own sentence first, then the operating system's, then the metric's general one,
    then its area's note. *Whom it is for* is the platform or engine a specific sentence was chosen
    by (``Linux``, ``SQL Server``) and ``""`` for a general one - what the fleet page labels the
    sentences with when one card holds servers of several.

    A metric whose only sentences are per platform, on a server whose platform nobody read, gets
    every one of them, each named: the page does not guess which applies.
    """
    from dbabrain.lib import engine_sections

    stated = metric_actions().get(code) or {}
    engine, system = _engine_key(db_type), _platform_key(platform)
    if engine and stated.get("by_db_type", {}).get(engine):
        return stated["by_db_type"][engine], engine_sections.section_label(engine)
    if system and stated.get("by_platform", {}).get(system):
        return stated["by_platform"][system], PLATFORM_NAMES[system]
    if stated.get("action"):
        return stated["action"], ""
    every = [f"{PLATFORM_NAMES.get(key, key)}: {sentence}" for key, sentence in sorted(stated.get("by_platform", {}).items())]
    every += [f"{engine_sections.section_label(key)}: {sentence}"
              for key, sentence in sorted(stated.get("by_db_type", {}).items())]
    if every:
        return " ".join(every), ""
    area = next((key for key, codes in area_table.area_codes(health_areas()).items() if code in codes), None)
    note = page_texts.area_text(area, "note", db_type=db_type, platform=platform) if area else ""
    return note or GENERIC_ACTION, ""


def metric_action(code: str, *, platform: object = "", db_type: object = "") -> str:
    """What to do about ``code`` on that platform and engine. Shared with the fleet page."""
    return metric_action_for(code, platform=platform, db_type=db_type)[0]


def build_problems(series: list[dict], *, now: int | None = None, platform: object = "",
                   db_type: object = "") -> list[dict]:
    """What is not OK right now, **grouped by metric**, worst first, each saying what to do.

    The grouping itself lives in :func:`dbabrain.lib.health_model.group_findings`, because the
    fleet page's Priority Attention is built from exactly the same structure — that is what stops
    the two pages describing the same server differently.
    """
    now = now if now is not None else int(datetime.datetime.now(datetime.timezone.utc).timestamp())
    return health_model.group_findings([
        {
            "code": entry["code"],
            "label": entry["label"],
            "item": entry["item"],
            "value": _value_text(entry),
            "severity": series_severity(entry),
            # A windowed metric says first which window decided and what the others read: the
            # collector's own message under it is the since-boot figure (report_windows).
            "message": (f"{entry['windowSummary']} | {entry.get('message', '')}"
                        if entry.get("windowSummary") else entry.get("message", "")),
            "lastText": entry.get("lastText", ""),
            "silencedTo": entry.get("silencedTo", ""),
            "unread": bool(entry.get("unread")),
            "sumsUp": health_model.sums_up(entry["item"], metric_summary_items().get(entry["code"])),
            **_action_fields(entry["code"], platform=platform, db_type=db_type),
            "collectedAt": entry.get("lastAt"),
        }
        for entry in series
    ], now=now)


def _action_fields(code: str, *, platform: object, db_type: object) -> dict:
    """A finding's ``action`` and ``actionFor`` - the sentence for this server, and whom it was chosen for."""
    sentence, whom = metric_action_for(code, platform=platform, db_type=db_type)
    return {"action": sentence, "actionFor": whom}


def alerts_of(entry: dict) -> list[tuple[int, float | None, str, bool]]:
    """``(epoch, value, severity, graded)`` of each sample of one ``load_alert_history`` entry that says something was wrong:
    by its status, or - ``graded`` False - by the grade of that sample alone."""
    found = []
    for epoch, value, status in entry["points"]:
        severity = severity_of(status)
        if severity in ("CRITICAL", "WARNING") and alert_history.is_a_finding(entry["item"], status):
            found.append((epoch, value, severity, True))
        elif severity == "OK" and epoch in entry["peaks"]:
            found.append((epoch, value, entry["peaks"][epoch], False))
    return found


def build_incidents(history: list[dict], *, standing: frozenset[tuple[str, str]] = frozenset()) -> list[dict]:
    """:func:`alert_history.incident` for each entry with an alert. ``standing``: the items the page finds not OK now, which is
    what decides it for an *instant* - one bad sample a minute ago is a peak until enough of the hour's samples were bad."""
    rules, rows = page_texts.page_rules(), []
    for entry in history:
        alerts = alerts_of(entry)
        if not alerts:
            continue
        now_too = ((entry["code"], entry["item"]) in standing if entry["kind"] == "instant"
                   else alerts[-1][3] and alerts[-1][0] == entry["moments"][-1])
        rule = rule_table.judged_rule(rules, entry["code"], entry["item"]) or {}
        rows.append({"code": entry["code"], "label": entry["label"], "silencedTo": entry.get("silencedTo", ""),
                     "item": "no answer" if entry["item"] == health_model.COLLECTOR_ITEM else entry["item"],
                     **alert_history.incident(alerts, kind=entry["kind"], unit=entry["unit"], standing=now_too,
                                              once=alert_history.told_again(entry["item"], entry["unit"]),
                                              moments=entry["moments"], lowest_is_worst=bool(rule.get("lowest_is_worst")))})
    return rows


def build_timeline(history: list[dict], *, now: int, standing: frozenset[tuple[str, str]] = frozenset()) -> list[dict]:
    """What was wrong in the window, when it began and whether it is over: "is this getting better or worse", which no table
    of current values answers.

    Read from every stored sample (``server_series.load_alert_history``), so a warning that came and went at 03:00 is there at
    09:00, and by what the metric's alert is (:mod:`dbabrain.lib.alert_history`). One row an item, with how many times."""
    return alert_history.server_rows(build_incidents(history, standing=standing), now=now, rules=page_texts.page_rules(),
                                     settings=page_settings.block_settings())


def build_health(series: list[dict], problems: list[dict], *, now: int,
                 freshness: dict | None = None, findings: list[dict] | None = None) -> dict:
    """The verdict. UNKNOWN when the data is too old to describe the present.

    The score is a blunt instrument on purpose: a critical costs four times a warning as shipped
    (``page_rules.score``), so one critical can never be hidden by a wall of green. It is a shorthand for "how bad", not a
    measurement.
    """
    last_at = max((entry["lastAt"] for entry in series), default=None)
    age = None if last_at is None else max(0, now - last_at)
    # Nothing newer than this: the page is describing the past, not the present. Nothing being newer than a
    # few hours means collection itself has stopped — which is a finding, not a healthy server.
    rules = page_texts.page_rules()
    stale_after = rules["stale_after_seconds"]["server"]
    stale = last_at is None or age > stale_after

    # Counted per failing item, not per group: grouping is how the page is *read*, but "3
    # databases offline" must not score the same as one.
    # A standing debt (page_rules.standing_debt) is counted apart: patch age alone held 47 of 77 servers CRITICAL,
    # and the server that broke this morning stood among them.
    debt_codes = rule_table.debt_metrics(rules)
    debt = [row for problem in problems if problem["code"] in debt_codes for row in problem["items"]]
    items = [row for problem in problems if problem["code"] not in debt_codes for row in problem["items"]]
    # And the facts no metric carries (:func:`build_findings`). A damaged backup is read from the catalog, not from a
    # sample, so it is current however old the samples are: CRITICAL even on a stale page.
    findings = list(findings or [])

    def counted(severity: str, *, silenced: bool = False) -> int:
        return sum(row.get("count", 1) for row in [*items, *findings]
                   if row["severity"] == severity and (row.get("silencedTo") or not silenced))

    critical, warning = counted("CRITICAL"), counted("WARNING")

    if any(row["severity"] == "CRITICAL" and row.get("fromCatalog") for row in findings):
        status = "CRITICAL"
    elif stale:
        status = "UNKNOWN"
    elif critical:
        status = "CRITICAL"
    elif warning or (debt and rules["standing_debt"]["verdict_at_most"] == "WARNING"):
        status = "WARNING"
    else:
        status = "HEALTHY"

    cost, owed = rules["score"], {level: sum(1 for row in debt if row["severity"] == level) for level in ("CRITICAL", "WARNING")}
    score = max(0, 100 - min(cost["critical_most"], cost["critical"] * (critical + owed["CRITICAL"]))
                - min(cost["warning_most"], cost["warning"] * (warning + owed["WARNING"])))
    if stale:
        score = min(score, cost["stale_most"])   # a server nobody is collecting from is not a healthy server

    failed = list((freshness or {}).get("failed") or [])
    late = list((freshness or {}).get("late") or [])
    return {
        "status": status,
        "score": score,
        "critical": critical,
        "warning": warning,
        # Of them, the ones a severity_map tells lower; and whether that is every critical there is.
        "criticalSilenced": counted("CRITICAL", silenced=True),
        "warningSilenced": counted("WARNING", silenced=True),
        "silenced": status == "CRITICAL" and all_silenced([*items, *findings]),
        # Findings of the metrics the operator calls a standing debt: in the list and the score, not in the two counts.
        "standingDebt": len(debt),
        "lastCollected": last_at,
        "ageSeconds": age,
        "stale": stale,
        "staleAfterSeconds": stale_after,
        "seriesCount": len(series),
        # Monitoring's own health, kept separate from the server's. A page saying HEALTHY while
        # four of its metrics have not returned in two days is describing what it can still see,
        # and it has to say how much that is.
        "failedMetrics": failed,
        "lateMetrics": late,
        "metricsSeen": (freshness or {}).get("seen"),
        "metricsExpected": (freshness or {}).get("expected"),
        "metricsNotCollected": [entry["code"] for entry in (freshness or {}).get("notCollected") or []],
        "findings": findings,
    }
