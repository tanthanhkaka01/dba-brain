"""``server-metrics.html``: the metric catalog as this page reads it, one server's chartable series, and how fresh each metric is.

Split out of ``reports/server_report.py``, which re-exports every name, so no import
changes.
"""

from __future__ import annotations
from dbabrain.lib.json_io import load_json_file
from dbabrain.lib.coerce import as_float
import datetime
import json
import math
import re
from pathlib import Path
from typing import Any, Iterable
from dbabrain.lib import data_sources
from dbabrain.lib import alert_history, backup_policy, health_model, interval_rates, page_rules as rules_table, report_windows
from dbabrain.db.metric_store import MetricStore
from dbabrain.lib.paths import DEFAULT_DATA_DIR
from dbabrain.lib.time_window import window_of
from dbabrain.reports.page_texts import page_rules


#: The Query Store coverage metric. Here, in the one server-page module that imports nothing else of
#: the page, because ``inventory_health`` both reads it and is read by the sections: while it lived
#: in ``server_report`` the two imported each other, and whichever came first met the other half
#: initialised - ``ImportError: cannot import name 'QUERY_STORE_CODE' from partially initialized
#: module``, every ``test_server_report_*`` file failing to collect when run on its own. A leaf has
#: no such order.
QUERY_STORE_CODE = "QUERY_STORE_COVERAGE"

#: ``OS_DISK_USAGE`` rows that are storage *activity*: rates and the queue, never a volume.
OS_DISK_ACTIVITY_ITEMS = ("disk_read_kbps", "disk_write_kbps", "disk_iops", "disk_queue_length")
#: ... and every row of it that is not a volume: the activity, plus ``disk_perf_counters`` - the
#: note that the activity could not be read (the counters are not registered, or did not answer in
#: time). They share the metric code with the mount points, and each page builder kept its own
#: copy of this list; the note reached one of the three, so the inventory listed it as a drive
#: with no size. The note is in neither tile: under Storage activity its LOGGING status would
#: colour a tile green that holds no reading. Here for the same reason as ``QUERY_STORE_CODE``:
#: all three import this module.
OS_DISK_NOT_A_VOLUME_ITEMS = (*OS_DISK_ACTIVITY_ITEMS, "disk_perf_counters")

#: Where a host's own log says its disks are failing: the event-log metric and its storage row.
DISK_SIGNAL_CODE, DISK_SIGNAL_ITEM = "OS_EVENTLOG_CRITICAL", "signal:storage"
#: The collectors' own field in that row, the same on Windows, Windows 2003 and Linux: " disks: Harddisk2 = F:;
#: Harddisk3 = G: + H:", ended by " - CRITICAL while" or by a full stop.
_DISKS_NAMED = re.compile(r" disks: (.+?)(?= - CRITICAL while|\. |\.?$)")


def failing_disk(row: Any) -> dict[str, Any] | None:
    """The storage signal of a host when it is not OK - ``status`` (before any severity_map: a remap silences an
    alert, not the page), ``said`` (the collector's whole finding), ``at`` and ``volumes``, ``{volume: the disk it is
    on}`` as the collector read them from the host. ``None`` when the log says nothing is wrong, or was not read.

    How full a volume is says nothing of the disk under it: 14 % used, green, over a disk with hundreds of bad blocks a
    day is what both pages drew. A disk the collector could not place on a volume is in ``said`` only."""
    if row is None:
        return None
    message = str(row["message"] or "")
    status = health_model.severity_of(health_model.downgraded_from(message) or row["status"])
    if status not in ("WARNING", "CRITICAL"):
        return None
    volumes: dict[str, str] = {}
    named = _DISKS_NAMED.search(message)
    for part in (named.group(1).split(";") if named else []):
        disk, held, names = part.partition(" = ")
        for name in (names.split(" + ") if held else []):
            volumes[volume_key(name)] = disk.strip()
    return {"status": status, "said": message, "at": str(row["collected_at"] or ""), "volumes": volumes}


def volume_key(name: Any) -> str:
    """``C:\\`` and ``C:`` are one volume, ``/`` and ``/boot`` are two: only a trailing separator is dropped, and never
    the whole name (on Linux the root mount *is* ``/``)."""
    text = str(name or "").strip()
    return text.rstrip("\\/") or text


def _cadence(definition: dict, code: str) -> int | None:
    """A metric definition's collection interval, as the scheduler reads it (rules R20)."""
    window = window_of(definition, context=code or "metric_definition")
    return window.repeat_interval if window else None

# How much is drawn is data (``reports_config.json`` ``page_rules.charts``), and why:
#
# A metric like LOCK_SLEEPING_OPEN_TRANSACTION keys its rows by session id: on the ERP host
# that is 777 one-off "series" in a 7-day window, none of which is a series at all. An item is
# only charted when it is still present in the most recent collection of its metric — that is
# what makes it a thing that exists (a drive, a database, a service), not a past event - and at most
# ``max_items`` of them, the worst first. Database size is an inventory-like dimension: the report must not
# silently stop at the generic limit when an instance hosts more databases (``max_database_items``).
#
# Being in the latest collection is not enough on its own: a session id that was seen once is
# also "the latest" of its own metric. A series needs a history to be a series (``min_points``)
# ...unless the metric could not possibly have produced that many samples. Index fragmentation
# runs weekly, so in a 7-day window every index has one sample and the whole metric was dropped
# — 0 of 42 fragmented indexes shown, the worst at 96%. A metric whose configured cadence
# cannot fill ``min_points`` in the window is exempt: one sample per item *is* its full history.
# The cadence comes from the metric catalog, so nothing here has to guess which metrics those
# are; without the catalog the exemption simply does not apply.
METRIC_DEFINITIONS = DEFAULT_DATA_DIR / "metric_definitions.json"

# LOGGING is the collector saying "recorded, not an alert" — it is not a problem.
# All four come from dbabrain.lib.health_model so this page and the fleet page cannot drift
# apart on what CRITICAL means; they are re-exported under their old names because that is what
# the rest of this module (and its tests) read.
CRITICAL_STATUSES = health_model.CRITICAL_STATUSES
WARNING_STATUSES = health_model.WARNING_STATUSES
SEVERITY_RANK = health_model.SEVERITY_RANK
_NOT_OK = CRITICAL_STATUSES | WARNING_STATUSES

# Metric codes are what the collector calls things. A DBA scanning a page should read English -
# and the English is each metric's own, `report_policy.label` in metric_definitions.json. It was a
# table here until 0.39.0: one more place a new metric had to be remembered in, and one that called
# a Linux journal the event log.
_METRIC_LABELS: dict[str, str] | None = None
_METRIC_SUMMARY_ITEMS: dict[str, tuple[str, ...]] | None = None
_METRIC_ALERTS: tuple[dict[str, str], dict[str, float], frozenset[str]] | None = None


def metric_labels(path: Path | None = None) -> dict[str, str]:
    """``{metric_code: label}`` from each metric's ``report_policy.label``, cached. Best-effort like
    :func:`metric_intervals`: without the catalog a metric is called by its code in words."""
    global _METRIC_LABELS
    if _METRIC_LABELS is not None and path is None:
        return _METRIC_LABELS
    labels: dict[str, str] = {}
    try:
        for definition in data_sources.load_metric_definition_records(Path(path or METRIC_DEFINITIONS)):
            policy = definition.get("report_policy") if isinstance(definition.get("report_policy"), dict) else {}
            code, label = str(definition.get("metric_code") or ""), str(policy.get("label") or "").strip()
            if code and label:
                labels[code] = label
    except (OSError, ValueError, AttributeError):
        labels = {}
    if path is None:
        _METRIC_LABELS = labels
    return labels


def metric_summary_items(path: Path | None = None) -> dict[str, tuple[str, ...]]:
    """``{metric_code: the items that only sum up its others}`` from each metric's ``report_policy.summary_items``, cached -
    what neither page counts beside the rows it sums up (``health_model.without_sums``). Without the catalog every row
    counts, as before 2.7: more findings than there are, never fewer."""
    global _METRIC_SUMMARY_ITEMS
    if _METRIC_SUMMARY_ITEMS is not None and path is None:
        return _METRIC_SUMMARY_ITEMS
    found: dict[str, tuple[str, ...]] = {}
    try:
        for definition in data_sources.load_metric_definition_records(Path(path or METRIC_DEFINITIONS)):
            policy = definition.get("report_policy") if isinstance(definition.get("report_policy"), dict) else {}
            names = tuple(str(name) for name in policy.get("summary_items") or () if str(name).strip())
            if names:
                found[str(definition.get("metric_code") or "")] = names
    except (OSError, ValueError, AttributeError, TypeError):
        found = {}
    if path is None:
        _METRIC_SUMMARY_ITEMS = found
    return found


def metric_alerts(path: Path | None = None) -> tuple[dict[str, str], frozenset[str]]:
    """``(what each metric's alert is, the metrics that alert only on what lasts)`` from the catalog (``report_policy.alert_kind``;
    ``collector_env``), cached. A kind that is no kind stops the page by the metric's name: read as something else, it would hide alerts."""
    global _METRIC_ALERTS
    if _METRIC_ALERTS is not None and path is None:
        return _METRIC_ALERTS
    kinds: dict[str, str] = {}
    lasting: set[str] = set()
    for entry in _catalog_entries(path):
        code, definition = entry["code"], entry["definition"]
        policy = definition.get("report_policy") if isinstance(definition.get("report_policy"), dict) else {}
        kind = policy.get(alert_history.KIND_KEY)
        if kind is not None:
            if kind not in alert_history.KINDS:
                raise ValueError(f"metric_definitions.json {code}: report_policy.{alert_history.KIND_KEY} must be one of: "
                                 f"{', '.join(alert_history.KINDS)}")
            kinds[code] = kind
        # An interval metric that alerts on several in a row, or an instant whose collector asks both of its reads.
        if kind == "instant" or any(str(name).startswith("SUSTAIN_") for name in definition.get("collector_env") or {}):
            lasting.add(code)
    found = (kinds, frozenset(lasting))
    if path is None:
        _METRIC_ALERTS = found
    return found


def _tier(code: str) -> str:
    """What is worth looking at first, second, and only when digging: ``page_rules.metric_groups``, else ``detail``."""
    groups = page_rules()["metric_groups"]
    return next((tier for tier, name in (("database_size", "database_size"), ("primary", "primary"),
                                         ("diagnostics", "diagnostics")) if code in groups[name]), "detail")


def _epoch(value: str) -> int | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return int(parsed.timestamp())


def _message_kv(message: str) -> dict[str, str]:
    """Extract the structured ``key=value`` fields carried in collector messages.

    One parser, shared with the collector: the page and the alert must read the same sample the
    same way, or they describe the same server differently.
    """
    return interval_rates.message_fields(message)


def _is_percent_unit(unit: str) -> bool:
    """Recognise every percentage spelling used by the collectors.

    Several SQL metrics use ``pct`` rather than ``percent``. The old browser-only check missed
    those units, so Data file, Log file, TempDB, and SQL memory charts were scaled to their
    seven-day observed min/max instead of the real 0..100 domain.
    """
    raw = str(unit or "").strip().lower()
    compact = re.sub(r"[^a-z0-9%]+", "_", raw).strip("_")
    return ("%" in raw or "percent" in compact or compact == "pct"
            or compact.startswith("pct_") or compact.endswith("_pct"))


def _series_capacity(code: str, item: str, unit: str, message: str) -> float | None:
    """Return a physical ceiling when the collector supplies one.

    Capacity exists for free disk GB and the absolute host-memory MB series. Percentage series
    are handled separately as a fixed 0..100 range. Metrics such as latency, sessions, IOPS,
    and throughput have no physical maximum and deliberately return ``None``.
    """
    kv = _message_kv(message)
    capacity = None
    if code == "STORAGE_DISK_FREE_SPACE":
        capacity = as_float(kv.get("total_gb"))
    elif code == "OS_MEMORY_USAGE" and item == "memory_used_mb":
        capacity = as_float(kv.get("total_mb"))
        if capacity is None:
            total_gb = as_float(kv.get("total_gb"))
            capacity = total_gb * 1024 if total_gb is not None else None
        if capacity is None:
            # Current OS collectors use "Memory used is 28672 MB of 65536 MB."
            match = re.search(r"\bof\s+([0-9]+(?:\.[0-9]+)?)\s*MB\b", str(message or ""), re.I)
            capacity = as_float(match.group(1)) if match else None
    return capacity if capacity is not None and capacity > 0 else None


def _nice_ceiling(value: float) -> float:
    """Round an unbounded series ceiling upward with headroom, never to its observed max."""
    if value <= 0:
        return 1.0
    target = value * 1.10
    magnitude = 10 ** math.floor(math.log10(target))
    normalized = target / magnitude
    for step in (1, 1.25, 1.5, 2, 2.5, 5, 7.5, 10):
        if normalized <= step:
            ceiling = step * magnitude
            break
    else:  # pragma: no cover - the final step always matches
        ceiling = 10 * magnitude
    return round(ceiling, 6)


def _series_scale(code: str, item: str, unit: str, message: str,
                  values: list[float]) -> tuple[float | None, float | None, str, float | None]:
    """Return ``(scale_min, scale_max, kind, capacity)`` for a numeric chart.

    Percentage uses fixed 0..100, capacity uses 0..physical total, and an unbounded metric uses
    a zero-based nice auto-scale with headroom. Observed window statistics remain separate and
    never define the SVG axes.
    """
    if not values:
        return None, None, "none", None
    observed_min, observed_max = min(values), max(values)
    if _is_percent_unit(unit) and observed_min >= 0 and observed_max <= 100:
        return 0.0, 100.0, "fixed", None

    capacity = _series_capacity(code, item, unit, message)
    if capacity is not None and observed_min >= 0 and observed_max <= capacity:
        rounded = round(capacity, 6)
        return 0.0, rounded, "capacity", rounded

    scale_min = 0.0 if observed_min >= 0 else -_nice_ceiling(abs(observed_min))
    scale_max = 0.0 if observed_max <= 0 else _nice_ceiling(observed_max)
    if scale_max <= scale_min:
        scale_max = scale_min + 1.0
    return scale_min, scale_max, "auto", round(capacity, 6) if capacity is not None else None


def _downsample(points: list) -> list:
    """Keep at most ``page_rules.charts.max_points`` points by bucket-averaging numeric values; a point has the worst status of
    its samples, or the one alert of forty minutes left no mark on the chart. Straight decimation would drop the spike that
    made the chart worth looking at; averaging keeps the shape and the page small. For drawing alone: what is counted or
    dated is read from the samples (:func:`load_alert_history`)."""
    limit = page_rules()["charts"]["max_points"]
    if len(points) <= limit:
        return points
    bucket = len(points) / limit
    out = []
    for index in range(limit):
        chunk = points[int(index * bucket):int((index + 1) * bucket)] or [points[min(int(index * bucket), len(points) - 1)]]
        values = [p[1] for p in chunk if p[1] is not None]
        out.append([
            chunk[-1][0],
            round(sum(values) / len(values), 2) if values else None,
            max(reversed(chunk), key=lambda point: SEVERITY_RANK[severity_of(point[2])])[2],
        ])
    return out


#: The two metrics whose message carries the size of a file or a log, read whole by :func:`_database_size_rows`.
DATABASE_SIZE_CODES = ("STORAGE_DATA_FILE_SPACE", "LOG_FILE_SPACE")


def _database_size_rows(rows: list) -> list[dict]:
    """Derive per-database allocated data/log sizes from the existing SQL Server metrics.

    ``STORAGE_DATA_FILE_SPACE`` emits one row per ROWS file and carries ``database`` and
    ``size_mb`` in its message, so MDF/NDF sizes are summed per collection. ``LOG_FILE_SPACE``
    already carries the total allocated LDF size for a database in ``log_size_mb``. These
    synthetic GB series deliberately have status OK: they describe capacity history; the
    source percentage metrics remain responsible for space alerts.

    The derivation happens while reading the store's history. It therefore provides the full retained chart immediately after a report rebuild without adding a new collector or
    waiting for new samples.
    """
    data_files: dict[tuple[str, str], dict[str, float]] = {}
    log_totals: dict[tuple[str, str], float] = {}

    for row in rows:
        code = str(row["metric_code"] or "")
        if code not in DATABASE_SIZE_CODES:
            continue
        fields = _message_kv(str(row["message"] or ""))
        database = str(fields.get("database") or "").strip()
        collected_at = str(row["collected_at"] or "").strip()
        if not database or not collected_at:
            continue

        if code == "STORAGE_DATA_FILE_SPACE":
            size_mb = as_float(fields.get("size_mb"))
            if size_mb is None or size_mb < 0:
                continue
            # De-duplicate an accidental repeat of the same file in one collection rather than
            # doubling the database. A real additional MDF/NDF has a distinct metric_item.
            file_key = str(row["metric_item"] or "")
            files = data_files.setdefault((database, collected_at), {})
            files[file_key] = max(size_mb, files.get(file_key, 0.0))
        else:
            size_mb = as_float(fields.get("log_size_mb"))
            if size_mb is None or size_mb < 0:
                continue
            # The SQL metric is already SUM(size) across all LDFs. Duplicate rows must not be
            # added together.
            key = (database, collected_at)
            log_totals[key] = max(size_mb, log_totals.get(key, 0.0))

    derived: list[dict] = []
    for (database, collected_at), files in data_files.items():
        size_gb = sum(files.values()) / 1024.0
        derived.append({
            "metric_code": "DATABASE_DATA_SIZE",
            "metric_item": database,
            "metric_value": round(size_gb, 4),
            "metric_unit": "GB",
            "status": "OK",
            "message": "allocated MDF/NDF data size",
            "collected_at": collected_at,
        })
    for (database, collected_at), size_mb in log_totals.items():
        derived.append({
            "metric_code": "DATABASE_LOG_SIZE",
            "metric_item": database,
            "metric_value": round(size_mb / 1024.0, 4),
            "metric_unit": "GB",
            "status": "OK",
            "message": "allocated LDF log size",
            "collected_at": collected_at,
        })
    return derived


def _metric_item_limit(code: str) -> int:
    charts = page_rules()["charts"]
    return charts["max_database_items" if _tier(code) == "database_size" else "max_items"]


_METRIC_INTERVALS: dict[str, int] | None = None


def metric_intervals(path: Path | None = None) -> dict[str, int]:
    """``{metric_code: repeat_interval_seconds}`` from the metric catalog, cached.

    Best-effort: a missing or unreadable catalog yields ``{}``, which only means the
    long-cadence exemption below never fires.
    """
    global _METRIC_INTERVALS
    if _METRIC_INTERVALS is not None and path is None:
        return _METRIC_INTERVALS
    source = Path(path or METRIC_DEFINITIONS)
    intervals: dict[str, int] = {}
    try:
        # One reader for metric_definitions.json (common.data_sources). The best-effort
        # contract below is unchanged: a missing catalog still yields {}.
        definitions = data_sources.load_metric_definition_records(source)
        for definition in definitions:
            code = str(definition.get("metric_code") or "")
            every = _cadence(definition, code)
            if code and isinstance(every, (int, float)) and every > 0:
                intervals[code] = int(every)
    except (OSError, ValueError, AttributeError):
        intervals = {}
    if path is None:
        _METRIC_INTERVALS = intervals
    return intervals


def _is_low_cadence(code: str, *, days: int, intervals: dict[str, int]) -> bool:
    """True when a single sample per item is all this metric can be expected to have.

    Two different reasons produce the same answer, and both must be honoured or the metric
    disappears from the page:

    * **Cadence** — the metric cannot physically produce ``min_points`` samples in the window.
    * **Sparse items** — the metric emits a row only while a condition holds, so its items come
      and go regardless of how often it runs. Index fragmentation reports an index only while it
      is above 30%, so an index that crosses the threshold on one night and not the next two
      never accumulates three samples.

    The second reason used to be covered by accident: fragmentation ran weekly, so the cadence
    test caught it. Moving it to a 20-hour interval (so the 3-day report window actually contains
    a run) removed that accident and would have re-opened the original bug — 0 of 42 fragmented
    indexes shown, the worst at 96% — which is why the property is now declared rather than
    inferred. See ``report_policy.sparse_items`` in ``data/metric_definitions.json``.
    """
    if code in sparse_item_metric_codes():
        return True
    every = intervals.get(code)
    return bool(every and every >= (int(days) * 86400) / page_rules()["charts"]["min_points"])


_SPARSE_ITEM_CODES: set[str] | None = None


def sparse_item_metric_codes(path: Path | None = None) -> set[str]:
    """Metrics whose items are intermittent by design, from ``report_policy.sparse_items``."""
    global _SPARSE_ITEM_CODES
    if _SPARSE_ITEM_CODES is not None and path is None:
        return _SPARSE_ITEM_CODES
    codes = {
        entry["code"].upper() for entry in _catalog_entries(path)
        if bool((entry["definition"].get("report_policy") or {}).get("sparse_items"))
    }
    if path is None:
        _SPARSE_ITEM_CODES = codes
    return codes


def _catalog_entries(path: Path | None = None) -> list[dict]:
    """``[{code, definition}]`` from the metric catalog. Best-effort: an unreadable catalog
    yields nothing, which only means the policies read from it never apply."""
    try:
        data = load_json_file(Path(path or METRIC_DEFINITIONS))
        definitions = data.get("metrics") if isinstance(data, dict) else data
        definitions = definitions if isinstance(definitions, list) else list((definitions or {}).values())
    except (OSError, ValueError, AttributeError):
        return []
    return [{"code": str(item.get("metric_code") or ""), "definition": item}
            for item in definitions if isinstance(item, dict) and item.get("metric_code")]


_METRIC_CATALOG: list[dict] | None = None


def _hosts(definition: dict) -> list[tuple[str, str]]:
    """``(platform, db_type)`` of each kind of host a metric read on the host is for, ``""`` for any. A variant for one way of
    reaching a host alone (``method``: the Windows 2003 hosts, over WMI) is no kind of host: a server that has it shows it."""
    declared = str(definition.get("db_type") or "").lower()
    return sorted({(str(variant.get("platform") or "").lower(),
                    str(variant.get("db_type") or ("" if declared == "multi" else declared)).lower())
                   for variant in (definition.get("variants") or [])
                   if variant.get("supported", True) is not False and not variant.get("method")})


def metric_catalog(path: Path | None = None) -> list[dict]:
    """``[{code, active, collector_type, db_types, hosts, cadence}]`` from the metric catalog, cached.

    Only what "should this target have this metric?" needs. Best-effort like
    :func:`metric_intervals`: without the catalog the coverage section simply reports nothing
    rather than reporting a wrong expectation.
    """
    global _METRIC_CATALOG
    if _METRIC_CATALOG is not None and path is None:
        return _METRIC_CATALOG
    source = Path(path or METRIC_DEFINITIONS)
    catalog: list[dict] = []
    try:
        definitions = data_sources.load_metric_definition_records(source)
        for definition in definitions:
            code = str(definition.get("metric_code") or "")
            if not code:
                continue
            # A variant that says `"supported": false` is the catalog stating the engine has no
            # such metric (Query Store on Oracle, CHECKDB on PostgreSQL). Counting it made every
            # Oracle and PostgreSQL page report ~40 SQL Server metrics as "not collected" - 26/66
            # on the one Oracle instance, 22/66 on the PostgreSQL one.
            db_types = {str(variant.get("db_type") or "").lower()
                        for variant in (definition.get("variants") or [])
                        if variant.get("db_type") and variant.get("supported", True) is not False}
            declared = str(definition.get("db_type") or "").lower()
            if declared and declared != "multi":
                db_types.add(declared)
            catalog.append({
                "code": code,
                "active": bool(definition.get("active", True)),
                "collector_type": str(definition.get("collector_type") or ""),
                "db_types": sorted(db_types),
                "hosts": _hosts(definition),
                "cadence": _cadence(definition, code),
            })
    except (OSError, ValueError, AttributeError):
        catalog = []
    if path is None:
        _METRIC_CATALOG = catalog
    return catalog


def build_freshness(rows: list[dict], *, now: int, days: int, platform: str = "") -> dict:
    """Per-metric recency and coverage for one server — the answer the page-wide "data age" is not.

    ``server-metrics.html`` reported an overall age near three minutes for 192.0.2.250 while
    ``LOG_RECENT_CRITICAL`` was 48 hours old and ``QUERY_LONG_WAITING_OR_ROLLBACK_REQUESTS`` 37
    hours, both on a five-minute cadence. A maximum over every series cannot say that: the
    freshest metric hides every late one behind it, and two metrics that produced no rows at all
    did not make the target look stale in the slightest.

    Each metric therefore reports its own ``last_attempt`` / ``last_success`` / age against its
    configured cadence, plus the error it currently returns. ``notCollected`` lists catalog
    metrics that fit this target's engine but produced nothing in the window — deliberately
    phrased as "no evidence", because a metric can also be switched off for one target through
    ``/spbot_metric_toggle``, and the report cannot see that from the store.

    ``platform`` is the host's (``linux``, ``windows``), as it was read: a metric of the other one is not missing here. Not
    known, every metric read on a host is counted.
    """
    # Late once this many of its own cadences have passed without an attempt: one missed run is a busy scheduler, three
    # in a row is the collector not reaching this metric. The floor stops a 60-second metric flapping on clock skew.
    late = page_rules()["late_after"]
    intervals = metric_intervals()
    seen: dict[str, dict] = {}
    db_types: set[str] = set()
    collector_types: set[str] = set()
    for row in rows:
        code = str(row.get("metric_code") or "")
        if not code:
            continue
        db_types.add(str(row.get("db_type") or "").lower())
        collector_types.add(str(row.get("collector_type") or "").lower())
        last_attempt = str(row.get("last_attempt") or "")
        last_success = str(row.get("last_success") or "")
        attempted_at = _epoch(last_attempt)
        age = None if attempted_at is None else max(0, now - attempted_at)
        cadence = intervals.get(code)
        late_after = max(int(cadence or 0) * late["missed_runs"], late["at_least_seconds"])
        if not last_success:
            state = "FAILED"
        elif last_success < last_attempt:
            # The metric still runs; its most recent run did not produce a usable result.
            state = "FAILED"
        elif age is not None and age > late_after:
            state = "LATE"
        else:
            state = "OK"
        seen[code] = {
            "code": code,
            "label": metric_label(code),
            "lastAttempt": last_attempt,
            "lastSuccess": last_success,
            "ageSeconds": age,
            "cadenceSeconds": cadence,
            "lateAfterSeconds": late_after,
            "state": state,
            "status": str(row.get("status") or ""),
            "error": str(row.get("message") or "") if state == "FAILED" else "",
        }

    expected = [
        entry["code"] for entry in metric_catalog()
        if entry["active"]
        and (
            (entry["collector_type"] == "sql" and db_types.intersection(entry["db_types"]))
            # A cmd/docker metric applies when this target is collected that way at all, and has a
            # script for its platform; which of them are enabled per target lives in
            # db_instances.json, not in the store.
            or (entry["collector_type"] == "docker" and "docker" in collector_types)
            or (entry["collector_type"] == "cmd" and "cmd" in collector_types
                and any((not platform or not its_platform or its_platform == platform.lower())
                        and (not its_engine or its_engine in db_types)
                        for its_platform, its_engine in entry["hosts"]))
        )
    ]
    not_collected = sorted(set(expected) - set(seen))
    metrics = sorted(seen.values(), key=lambda entry: (
        {"FAILED": 0, "LATE": 1, "OK": 2}.get(entry["state"], 3), entry["label"]))
    return {
        "metrics": metrics,
        "seen": len(seen),
        "expected": len(set(expected) | set(seen)),
        "notCollected": [{"code": code, "label": metric_label(code)} for code in not_collected],
        "failed": [entry["code"] for entry in metrics if entry["state"] == "FAILED"],
        "late": [entry["code"] for entry in metrics if entry["state"] == "LATE"],
        "windowDays": int(days),
    }


def _worst_items(live: dict) -> list[str]:
    """Item names ordered so the cap keeps the ones worth seeing.

    The cap used to take the first 24 item names alphabetically, which for a list-shaped
    metric is arbitrary: 24 of 100 stale statistics chosen by name, and the index at 96%
    fragmentation kept only if its table sorts early. Order by severity, then by the latest
    value, so whatever the cap drops is the least alarming end of the list.
    """
    def rank(item: str):
        last = live[item][-1]
        severity = SEVERITY_RANK[severity_of(str(last[2] or ""))]
        value = as_float(last[1])
        return (-severity, -(value if value is not None else float("-inf")), item.casefold())

    return sorted(live, key=rank)


def _summary_only_codes() -> set[str]:
    """The metrics that are a list (``report_policy.chart_summary_only``)."""
    from dbabrain.reports.metrics_reports import _chart_summary_only_metric_codes

    return _chart_summary_only_metric_codes()


def load_fleet_series(source: Any, *, days: int, as_of: str | None = None) -> dict[str, list[dict]]:
    """``{server_id: its series}`` for :func:`load_server_series`, read once for every server of the build.

    A metric whose ``report_policy.chart_summary_only`` is set gives its aggregate rows (``metric_unit``
    ``summary``, set in the metric's SQL for this) and the rows that are an alert: MAINTENANCE_INDEX_USAGE emits one row per
    index, ~29,000 for a large database, and an inventory of indexes has no line to plot. Its alerts are findings, and no chart
    (``listed``, :func:`load_server_series`). Not ``collect_only``: a metric can be maintenance
    work rather than an alert (fragmentation) and small enough to chart per item. The messages asked for whole are
    those a figure is read from: the file sizes, and the counters a ``counter`` rule differences.
    """
    rules = page_rules()
    counters = {code for code in report_windows.history_codes(rules)
                if any(rule["code"] == code and rule["how"] == "counter" for rule in rules["judged_metrics"])}
    return MetricStore(source).fetch_fleet_series(
        days=int(days), as_of=as_of, summary_only_codes=_summary_only_codes(),
        message_codes={*DATABASE_SIZE_CODES, *counters})


#: The status of a sample another metric judges in the place of (``_give_way``): stored, and no finding.
NOT_JUDGED = "LOGGING"


class _Samples:
    """One series' rows as the store grouped them, opened only when a page needs them."""

    __slots__ = ("code", "item", "last_at", "unit", "message", "error_type", "_text", "_rows", "_moments")

    def __init__(self, series: dict, moments: dict[int, str]) -> None:
        self.code, self.item, self.last_at = series["metric_code"], series["metric_item"], str(series["last_at"] or "")
        self.unit, self.message = str(series["metric_unit"] or ""), str(series["message"] or "")
        self.error_type = str(series.get("error_type") or "")
        self._text, self._rows, self._moments = series["samples"], None, moments

    def absorb(self, other: "_Samples") -> None:
        """Take in the same item read from a second source, in the order of time."""
        if other.last_at >= self.last_at:
            self.last_at, self.unit, self.message = other.last_at, other.unit, other.message
            self.error_type = other.error_type
        self._rows = sorted(self.samples + other.samples, key=lambda sample: sample[0] or 0)

    def was_not_ok(self) -> bool:
        """Whether any sample's status is a finding's - looked for in the text where the samples are not open yet: a server
        has thousands of items, and most were never anything but OK."""
        if self._rows is None:
            return any(f'"{status}"' in self._text for status in _NOT_OK)
        return any(str(sample[2] or "").upper() in _NOT_OK for sample in self._rows)

    @property
    def samples(self) -> list[list]:
        """``[epoch, value, status]`` per row, oldest first - and the message, of a metric whose figures are in it."""
        if self._rows is None:
            self._rows, self._text = json.loads(self._text), ""
        return self._rows

    def rows(self) -> list[dict]:
        """The rows by their column names, for the rules that read a stored row. A message not read with its row is
        ``""``: a rule that needs it asks for the metric's messages (:func:`load_fleet_series`)."""
        return [{"metric_code": self.code, "metric_item": self.item, "metric_value": sample[1],
                 "metric_unit": self.unit, "status": sample[2], "message": sample[3] if len(sample) > 3 else "",
                 "collected_at": self._moment(sample[0])} for sample in self.samples]

    def _moment(self, epoch: int | None) -> str:
        if epoch is None:
            return ""
        text = self._moments.get(epoch)
        if text is None:
            moment = datetime.datetime.fromtimestamp(epoch, tz=datetime.timezone.utc)
            text = self._moments[epoch] = moment.strftime("%Y-%m-%dT%H:%M:%SZ")
        return text


def _size_series(rows: list[dict]) -> list[dict]:
    """:func:`_database_size_rows` as series, the shape the store answers."""
    grouped: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        grouped.setdefault((row["metric_code"], row["metric_item"]), []).append(row)
    return [{"metric_code": code, "metric_item": item, "last_at": held[-1]["collected_at"],
             "metric_unit": held[-1]["metric_unit"], "message": held[-1]["message"],
             "samples": json.dumps([[_epoch(row["collected_at"]), row["metric_value"], row["status"]]
                                    for row in held])}
            for (code, item), held in grouped.items()]


def open_series(stored: Iterable[Any]) -> list[_Samples]:
    """One server's part of :func:`load_fleet_series`, to be read by more than one of the loaders below: each series is parsed
    once, by the first that needs it. What is open already is given back."""
    moments: dict[int, str] = {}
    return [one if isinstance(one, _Samples) else _Samples(one, moments) for one in stored]


#: Backup ages are graded by the policy, whatever their collector said: every item of them is read.
_BY_POLICY = frozenset({"BACKUP_AGE", *backup_policy.BACKUP_LAST_RESULT_CODES})


def load_alert_history(stored: Iterable[Any], *, days: int, peaks: Iterable[dict] = (),
                       leave_out: Iterable[tuple[str, str]] = ()) -> list[dict]:
    """Every item that had an alert in the window, with **all** its samples: what :func:`server_health.build_timeline` reads.

    Not the charts' series: those keep the items of a metric's newest collection and reduce them to points, and an alert that
    is over is lost by either. ``peaks``: the store's rows whose own sample was above OK (``MetricStore.fetch_peaks``).
    ``leave_out``: the items another metric judges in the place of (:func:`_give_way`).

    An entry has the shape the series have where the page's rules read one (``code``, ``item``, ``status``, ``points``), so the
    severity map and the backup policy are the same two functions. ``moments`` are the times the metric was collected at all."""
    rules, intervals, (kinds, _lasting) = page_rules(), metric_intervals(), metric_alerts()
    peaked: dict[tuple[str, str], dict[int, str]] = {}
    for row in peaks:
        peaked.setdefault((str(row["metric_code"]), str(row["metric_item"])), {})[_epoch(row["collected_at"])] = row["level"]
    by_code: dict[str, list[_Samples]] = {}
    for one in open_series(stored):
        by_code.setdefault(one.code, []).append(one)
    left = set(leave_out)
    out: list[dict] = []
    for code, items in by_code.items():
        # One sample an item, or an item that comes and goes by design: its state is in the problem list, and an incident
        # needs a before and an after.
        if _is_low_cadence(code, days=days, intervals=intervals):
            continue
        moments: list[int] = []
        for one in items:
            rule = rules_table.judged_rule(rules, code, one.item)
            by_value = rule if rule is not None and "warning" in rule else None
            if (code, one.item) in left or not (
                    by_value or code in _BY_POLICY or (code, one.item) in peaked or one.was_not_ok()):
                continue
            points = [[sample[0], as_float(sample[1]), sample[2] or ""] for sample in one.samples if sample[0] is not None]
            own = dict(peaked.get((code, one.item), {}))
            if by_value:
                own.update({epoch: level for epoch, value, _status in points
                            if (level := rules_table.severity_by_value(by_value, value)) != "OK"})
            found = [severity_of(status) for *_at, status in points] + list(own.values())
            if not points or (code not in _BY_POLICY and max(SEVERITY_RANK[level] for level in found) < SEVERITY_RANK["WARNING"]):
                continue
            moments = moments or sorted({sample[0] for other in items for sample in other.samples if sample[0] is not None})
            out.append({"code": code, "label": metric_label(code), "item": one.item, "unit": one.unit, "message": "",
                        "status": max(found, key=SEVERITY_RANK.__getitem__), "points": points, "peaks": own, "moments": moments,
                        "kind": alert_history.kind_of(code, one.item, kinds, rules)})
    return out


def load_server_series(stored: Iterable[Any], *, days: int) -> tuple[list[dict], list[dict]]:
    """Chartable series for one server, plus notes about anything deliberately left out.

    ``stored`` is the server's part of :func:`load_fleet_series`."""
    moments: dict[int, str] = {}
    held = open_series(stored)
    # The database-size history is made of these two metrics' own rows; their used-percentage charts answer a
    # different question and stay.
    sizes = sorted((row for one in held if one.code in DATABASE_SIZE_CODES for row in one.rows()),
                   key=lambda row: row["collected_at"])
    held += [_Samples(one, moments) for one in _size_series(_database_size_rows(sizes))]

    by_code: dict[str, dict[str, _Samples]] = {}
    newest_at: dict[str, str] = {}
    for one in held:
        # A database's size has two sources: the metric of that name, once a day, and its files' own rows.
        known = by_code.setdefault(one.code, {}).setdefault(one.item, one)
        if known is not one:
            known.absorb(one)
        if one.last_at > newest_at.get(one.code, ""):
            newest_at[one.code] = one.last_at

    series: list[dict] = []
    omitted: list[dict] = []
    intervals = metric_intervals()
    min_points = page_rules()["charts"]["min_points"]
    lists = _summary_only_codes()
    # A value repeats: a gauge that reads 0 all week is one text, read once.
    numbers: dict[Any, float | None] = {}
    # What a code judged per collection comes to, worked out for the first of its items: it is the same for every one.
    per_code: dict[str, dict | None] = {}
    for code, items in by_code.items():
        item_limit = _metric_item_limit(code)
        low_cadence = _is_low_cadence(code, days=days, intervals=intervals)
        # An OK collector row is "SQL returned no rows" — the condition clearing. Its whole job
        # was setting this metric's newest timestamp above, which is what drops the items it
        # cleared; charting it would add a flat empty series per metric per server.
        items = {item: one for item, one in items.items()
                 if item != health_model.COLLECTOR_ITEM
                 or severity_of(str(one.samples[-1][2] or "")) != "OK"}
        live = {
            item: one.samples for item, one in items.items()
            if one.last_at == newest_at.get(code)
            # A collector-*failure* row is exempt from ``min_points``. It is not a series and never
            # will be — it is the metric saying it cannot run — and dropping it for having too
            # few samples is how a whole health area went back to reading "not collected"
            # instead of naming the credential that broke it.
            # So is an alert of a metric that is a list: only its alerts are read, so one sample is all a new one has.
            and (low_cadence or item == health_model.COLLECTOR_ITEM or code in lists or len(one.samples) >= min_points)
        }
        dropped = len(items) - len(live)
        shown = min(len(live), item_limit)
        if dropped or len(live) > item_limit:
            omitted.append({
                "code": code,
                "label": metric_label(code),
                "dropped": dropped + max(0, len(live) - item_limit),
                "shown": shown,
            })
        for item in _worst_items(live)[:item_limit]:
            samples = live[item]
            points = []
            for sample in samples:
                epoch, stored_value, status = sample[0], sample[1], sample[2]
                if epoch is None:
                    continue
                if stored_value not in numbers:
                    numbers[stored_value] = as_float(stored_value)
                points.append([epoch, numbers[stored_value], status or ""])
            if not points:
                continue
            values = [p[1] for p in points if p[1] is not None]
            numeric = len(values) >= max(2, len(points) // 2)  # a value column that is really a number
            last_value, last_status = samples[-1][1], samples[-1][2]
            unit, message = items[item].unit, items[item].message
            texts = {str(sample[1] or "") for sample in samples}
            observed_min = round(min(values), 2) if values else None
            observed_max = round(max(values), 2) if values else None
            scale_min, scale_max, scale_kind, capacity = _series_scale(
                code, item, unit, message,
                values if numeric else [],
            )
            entry = {
                "code": code,
                "label": metric_label(code),
                "item": item,
                "unit": unit,
                "status": str(last_status or ""),
                "numeric": numeric,
                # A value that is a word and never changed (ONLINE, RUNNING, NOT_CONFIGURED) has
                # no shape to plot: charting it draws a flat bar that says nothing. It becomes a
                # status card instead. A word that *did* change (Running -> Stopped) is exactly
                # what a strip chart is for, so that one keeps its chart.
                "static": not numeric and len(texts) <= 1,
                "last": as_float(last_value) if numeric else None,
                "lastText": str(last_value or ""),
                # The collector already explains itself — "password_age_days=1335 last_set=…
                # (threshold=180d)", "page_count=5645 | action=REBUILD". Dropping it left rows
                # reading `Maintenance statistics age — SALESDB\\X._WA_Sys_0001 · 2026-05-10`,
                # which says nothing about what is wrong or why it matters.
                "message": message,
                "lastAt": points[-1][0],
                # min/max are the chart domain. Window statistics remain explicit so the UI
                # never presents a seven-day high as a physical maximum.
                "min": scale_min,
                "max": scale_max,
                "observedMin": observed_min,
                "observedMax": observed_max,
                "scaleKind": scale_kind,
                "capacity": capacity,
                "avg": round(sum(values) / len(values), 2) if values else None,
                "points": _downsample(points),
            }
            if health_model.is_unread(status=last_status, item=item, value=last_value, error_type=items[item].error_type):
                entry["unread"] = True
            entry["tier"] = _tier(code)
            entry["lowCadence"] = low_cadence
            # An alert of a list: the problem list says it, the list itself is a table, and there is nothing to draw.
            entry["listed"] = code in lists and not entry.get("unread") and str(unit or "").lower() != "summary"
            _apply_report_window(entry, by_code[code], per_code)
            series.append(entry)
    _give_way(series)
    return series, omitted


def _give_way(series: list[dict]) -> None:
    """A sample its rule says is superseded (``page_rules.superseded_by``) is shown and judges nothing where the server has a
    reading of the other metric: neither a tile, nor a problem, nor an incident of its samples. One second of a host's CPU,
    taken while dbabrain's own collection ran, was 76 % beside the 42 % of the hour, and most of a page's incidents."""
    rules = page_rules()
    newest: dict[str, dict] = {}
    for entry in series:
        if not entry.get("unread") and (entry["lastAt"] or 0) >= (newest.get(entry["code"], {}).get("lastAt") or 0):
            newest[entry["code"]] = entry
    for entry in series:
        other = newest.get(rules_table.superseded_by(rules, entry["code"], str(entry["item"] or "")))
        if other is None or entry.get("unread") or not report_windows.gives_way(entry["lastAt"], other["lastAt"], rules):
            continue
        entry.update({
            "status": NOT_JUDGED, "points": [[epoch, value, NOT_JUDGED if severity_of(status) != "OK" else status]
                                             for epoch, value, status in entry["points"]],
            "supersededBy": other["label"],
            "windowSummary": f"Shown, not judged: {other['label']} reads the whole time between two collections, and is what is graded.",
        })


def _apply_report_window(entry: dict, code_items: dict[str, _Samples],
                         per_code: dict[str, dict | None] | None = None) -> None:
    """Judge an entry on the graded window of its stored rows (``page_rules``), where its newest row is not "now".

    Disk latency's newest row is its average since the engine started, page life expectancy's one
    reading of a gauge, and CPU's, the disk queue's and the wait sample's one sample the collector
    graded on its own; :mod:`dbabrain.lib.report_windows` says how each is read instead. The tile,
    the problem list and the chart all read the entry, so the entry carries the hour's figure or
    status, the three readings, and the sentence that says which one decided.

    ``code_items`` is every item's series of the entry's metric: the wait sample is judged per
    collection, across items that change from one collection to the next - so its judgement is of the code, and
    ``per_code`` keeps it for the code's other items.
    """
    rules, code = page_rules(), entry["code"]
    # A reading nobody could take is not judged by the readings before it: page life expectancy, graded by its value, had
    # none and was OK on the page while its collector failed.
    if entry.get("unread") or not report_windows.is_judged(code, str(entry["item"] or ""), rules):
        return
    per_collection = report_windows.is_per_collection(code, rules)
    metric = rules_table.judged_rule(rules, code, str(entry["item"] or ""))
    of_the_code = per_code is not None and metric["how"] == "held_per_collection"
    if of_the_code and code in per_code:
        judged = per_code[code]
    else:
        item_rows = code_items[entry["item"]].rows()
        rows = [row for one in code_items.values() for row in one.rows()] if per_collection else item_rows
        judged = report_windows.rejudge(code, rows, item=str(entry["item"] or ""), rules=rules)
        if of_the_code:
            per_code[code] = judged
    if judged is None:
        return
    entry.update({"windows": judged["windows"], "windowSummary": judged["summary"],
                  "windowLine": judged["line"]})
    if judged["status"] is not None:
        entry["status"] = report_windows.judged_status(entry["status"], judged)
    if judged["status"] is not None and metric["how"] != "counter":
        # Collector-graded: the severity the hour held, and the hour's average beside it.
        if not per_collection and judged["value"] is not None:
            entry.update({"last": judged["value"], "lastText": f"{judged['value']:g}"})
        return
    if metric["how"] == "counter":
        # One point per collection interval instead of the running average, which drifts by
        # hundredths a day and draws a flat line through a stall.
        status_at = {_epoch(row["collected_at"]): str(row["status"] or "") for row in item_rows}
        points = [[epoch, value, status_at.get(epoch, "")]
                  for epoch, value in report_windows.io_interval_points(item_rows, metric["min_ios"])]
        if points:
            values = [point[1] for point in points if point[1] is not None]
            # The figure is the hour's intervals read together, those with too few I/Os for a point of their own among them: a
            # log written five times a quarter has it and no point, and stood at 0.05 beside "observed min 0.18". What was
            # observed is both; the average stays that of the points.
            observed = values if judged["value"] is None else [*values, judged["value"]]
            scale_min, scale_max, scale_kind, capacity = _series_scale(
                entry["code"], entry["item"], judged["unit"], entry["message"], observed)
            entry.update({
                "points": _downsample(points),
                "min": scale_min, "max": scale_max, "scaleKind": scale_kind, "capacity": capacity,
                "observedMin": round(min(observed), 2) if observed else None,
                "observedMax": round(max(observed), 2) if observed else None,
                "avg": round(sum(values) / len(values), 2) if values else None,
            })
    value = judged["value"]
    entry.update({
        "numeric": True,
        "static": False,
        "unit": judged["unit"],
        "last": value,
        "lastText": judged["text"] if value is None else f"{value:g}",
    })


def metric_label(code: str) -> str:
    """What a page calls ``code``: the metric's own label, else the code in words - never a raw code
    with underscores."""
    return metric_labels().get(code) or code.replace("_", " ").capitalize()


severity_of = health_model.severity_of


def _int_or_zero(value) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return 0


def _int_or_none(value) -> int | None:
    """Like :func:`_int_or_zero`, but keeps "not stated" distinct from zero.

    A Windows login has no password age at all; reporting it as 0 days would put it at the top of
    a table sorted by staleness, which is the opposite of true.
    """
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None
