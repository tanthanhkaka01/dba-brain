"""Build a dated inventory-health snapshot from collected metrics.

The metrics app collects metric rows into SQLite; this report builds the per-server
health blocks (``database_health``, ``disk_health``, ``backup_by_database``,
``sql_agent_job_health``, ``performance_health``, ``config_warnings``) and writes them to
``<YYYYMMDD_HHMMSS>_database-inventory.json`` as an overlay keyed by ``server_id``/``ip``.

The overlay only contains servers that have metrics; applying it to the canonical
``architecture/database-inventory.json`` updates those servers and leaves every other
server (e.g. lab VMs with no metrics) untouched.
"""

from __future__ import annotations
from dbabrain.reports.server_series import QUERY_STORE_CODE  # noqa: F401 - one definition, see that module
from dbabrain.reports.server_series import (DISK_SIGNAL_CODE, DISK_SIGNAL_ITEM, OS_DISK_NOT_A_VOLUME_ITEMS, failing_disk,
                                             metric_summary_items)
from dbabrain.lib import data_sources
from dbabrain.lib.coerce import as_epoch, as_float
from dbabrain.lib.json_io import atomic_write_text
from dbabrain.lib.text_format import some_of
from dbabrain.lib.inventory_render import (  # moved to common: shared with control
    _norm_mount,
    is_database_online,  # noqa: F401 - one definition, re-exported for the report builders
    merged_drives,
    merged_sql_resources,
    named_by_folder,
)

import datetime
import json
import re
from typing import Any
from pathlib import Path

from dbabrain.lib import backup_policy
from dbabrain.reports import backup_catalog_sections, page_settings, protection, server_health, server_series, workload
from dbabrain.lib import alert_history, health_model, page_rules as rule_table, principals, report_windows, server_place, severity_map, target_flags
from dbabrain.reports.page_texts import page_rules
from dbabrain.db.metric_store import MetricStore
from dbabrain.lib.timezone import display_now, file_stamp, format_display

#: The one metric of :data:`HEALTH_CODES` the store is asked only the aggregate rows of (``metric_unit`` ``summary``).
INDEX_USAGE_CODE = "MAINTENANCE_INDEX_USAGE"

# Metric codes that feed the inventory health blocks.
HEALTH_CODES = [
    # The engine's own identity: product version, patch level (CU/KB), edition, host, collation
    # and start time. Rendered as the "engine build" facts a DBA needs before judging anything
    # else on the page.
    "INSTANCE_STATUS",
    "DATABASE_STATUS", "DATABASE_CONFIG", "DATABASE_CHECKDB",
    # Index health as COUNTS, never as the ~29k per-index rows behind them. Only the aggregate
    # rows (metric_unit='summary') are read here (load_metrics).
    INDEX_USAGE_CODE,
    # Fragmentation is maintenance work, not an incident, so it is collect_only like index usage.
    # Counted here so removing it from the alert reports does not make it invisible.
    "MAINTENANCE_INDEX_FRAGMENTATION",
    # Per-database size and log usage: the numbers that make a database row judgeable
    # (a 99%-full log next to an unchanged data file is a broken log-backup chain).
    "DATABASE_DATA_SIZE", "DATABASE_LOG_SIZE", "LOG_FILE_SPACE",
    # Whether each database is recording query history. Per database, because that is the scope
    # of the answer: a reader deciding where yesterday's slowdown can still be investigated needs
    # it on the database row, not as one instance-wide verdict.
    "QUERY_STORE_COVERAGE",
    # Who can get in, and who is trying. A production instance taking ~10k failed logins a day
    # for one principal is a finding no amount of green performance charts makes up for.
    "SECURITY_FAILED_LOGINS", "SECURITY_LOGIN_HEALTH", "SECURITY_CERTIFICATE_EXPIRY",
    "DATABASE_USER_PERMISSIONS",
    "STORAGE_DISK_FREE_SPACE", "STORAGE_FILE_PLACEMENT",
    "BACKUP_AGE", "BACKUP_LAST_RESULT",
    # The PostgreSQL half of BACKUP_LAST_RESULT (same message contract, docker collector — see
    # backup_policy.BACKUP_LAST_RESULT_CODES). Without it loaded here the Backup column read
    # "No metrics" for every PostgreSQL server, because the overlay never saw the rows at all.
    "POSTGRES_BACKUP_LAST_RESULT",
    # Per-job backup outcome + last run time. The canonical inventory carries a static
    # copy of this that is never refreshed, so without the live metric the report showed
    # job run times months out of date next to current backup evidence.
    "BACKUP_JOB_STATUS",
    "JOB_FAILED", "SQL_AGENT_JOB_INVENTORY", "SQL_AGENT_JOB_RUNTIME",
    "SYSTEM_CPU_MEMORY", "PAGE_LIFE_EXPECTANCY", "LOCK_BLOCKING_SESSIONS",
    "LOCK_DEADLOCK_RECENT", "QUERY_LONG_RUNNING", "INSTANCE_CONNECTIONS",
    "STORAGE_TEMP_SPACE", "LOG_REUSE_WAIT", "PERFORMANCE_WAIT_STATS", "SQL_CONFIGURATION",
    # OS metrics. These are the only signals a host with no database has, and they are
    # collected for database hosts too (cmd collectors run on every target with cmd_access).
    # HOST_RESTART reads the start of the host every few minutes, OS_INFO and OS_UPTIME once a day.
    "OS_INFO", "OS_CPU_USAGE", "OS_CPU_BUSY_INTERVAL", "OS_MEMORY_USAGE", "OS_DISK_USAGE", "OS_NETWORK",
    "OS_UPTIME", "HOST_RESTART", "OS_SERVICE_STATUS", "OS_PROCESS_TOP_CPU", "OS_PROCESS_TOP_MEMORY",
    "OS_EVENTLOG_CRITICAL", "OS_REBOOT_PENDING",
    # What Oracle and PostgreSQL collect under their own names (0.28.0). This list was written in
    # SQL Server's vocabulary: an Oracle 8i server had 26 metric codes in the store and the page
    # loaded 9 of them, a PostgreSQL server 22 and 9 - the process ceiling, the tablespaces, the
    # wraparound horizon and the vacuum backlog were collected every few minutes and shown nowhere
    # on the fleet page. Each of these is exclusive to its engine, so a SQL Server record gains no
    # row from them (see ENGINE_FACTS below).
    "PROCESS_LIMIT", "PROCESS_DEAD_WEIGHT", "TABLESPACE_FREE_SPACE", "SEGMENT_EXTENT_LIMIT",
    "SHARED_POOL_FREE", "BUFFER_CACHE_HIT", "LIBRARY_CACHE", "ROLLBACK_SEGMENT_CONTENTION",
    "INVALID_OBJECTS", "INDEX_UNUSABLE", "INDEX_INVENTORY", "TOP_SEGMENT_SIZE",
    "POSTGRES_IDENTITY_ROLE", "POSTGRES_XID_WRAPAROUND", "POSTGRES_VACUUM_HEALTH",
    "POSTGRES_TABLE_BLOAT", "POSTGRES_LONG_TRANSACTIONS", "POSTGRES_DATABASE_HEALTH",
    "POSTGRES_REPLICATION", "POSTGRES_REPLICATION_SLOTS", "POSTGRES_WAL_ARCHIVE",
    "POSTGRES_INVALID_INDEXES",
    # An Oracle database's size is the sum of its data files: it has no DATABASE_DATA_SIZE, so
    # its row on the page said "-" beside SQL Server's and PostgreSQL's gigabytes.
    "STORAGE_DATA_FILE_SPACE",
    # Who can take a database's files (0.38.0): each database's data-file encryption and the
    # host's administrators - inventories, rendered as the protection block on both pages - and,
    # since 2.1.0, their change reports, store metrics of their own (reports/protection.py).
    "SECURITY_DATA_ENCRYPTION", "SECURITY_HOST_ADMINS",
    "SECURITY_DATA_ENCRYPTION_CHANGE", "SECURITY_HOST_ADMINS_CHANGE",
    # Where a server runs (2.10, lib/server_place.py), with OS_INFO: who holds the engine's port on its host, the containers
    # that share the host's network, and SQL Server's own word on whether it is in one.
    "SECURITY_HOST_LISTENERS", "OS_CONTAINER_INVENTORY", "SQL_BUILD_SUPPORT",
]


CONFIG_RULES = {
    "cost threshold for parallelism":
        (lambda v: as_float(v) is not None and as_float(v) <= page_rules()["cost_threshold_for_parallelism"]["finding_at"],
         "cost threshold for parallelism={v} is low (default 5); consider {advised} for DW workloads"),
    "backup compression default":
        (lambda v: v == "0", "backup compression default=0; consider enabling backup compression"),
    "optimize for ad hoc workloads":
        (lambda v: v == "0", "optimize for ad hoc workloads=0; consider enabling to reduce single-use plan cache bloat"),
    "remote admin connections":
        (lambda v: v == "0", "remote admin connections=0; consider enabling remote DAC for production"),
    "blocked process threshold (s)":
        (lambda v: v == "0", "blocked process threshold (s)=0; set 30-60 to capture blocking events"),
}

_SELECT_COLS = ("ip, server_id, db_name, metric_code, metric_item, metric_value, "
                "metric_unit, status, message, collected_at")


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #


def _to_int(value):
    n = as_float(value)
    return int(n) if n is not None else 0


def _to_int_or_none(value):
    """Like :func:`_to_int`, but keeps "not collected" distinct from zero.

    Used for `database_id`: a target whose metric has not been re-collected since the id was added
    reports nothing, and folding that to 0 would sort every one of its databases ahead of `master`.
    """
    n = as_float(value)
    return int(n) if n is not None else None


def _num_or_str(value):
    n = as_float(value)
    if n is None:
        return value if value not in (None, "") else 0
    return int(n) if n == int(n) else n


def _stated_or_none(value):
    """A stated value as a number or text, and ``None`` - never 0 - for one that was not stated."""
    return None if value in (None, "") else _num_or_str(value)


def _datafile_size_gb(code_map):
    """An Oracle database's size: the sum of its data files, or ``None`` when no file says one.

    Oracle has no DATABASE_DATA_SIZE - a database *is* its tablespaces' files - so its row on the
    fleet page showed no size at all. STORAGE_DATA_FILE_SPACE names each file with its tablespace
    and its size (``size_mb`` on 8i, ``current_mb`` from 10g on). Only a row that names a
    ``tablespace`` counts: SQL Server and PostgreSQL write this metric too, in other shapes, and
    have a size metric of their own.
    """
    total_gb, _files = _datafiles(code_map)
    return total_gb


def _datafiles(code_map):
    """``(GB, files)`` of an Oracle database's data files - ``(None, None)`` when none says a size."""
    total_mb, files = 0.0, 0
    for _item, row in items_for(code_map, "STORAGE_DATA_FILE_SPACE"):
        fields = parse_kv(row.get("message") or "")
        if not fields.get("tablespace"):
            continue
        size = as_float(fields.get("size_mb") or fields.get("current_mb"))
        if size is not None:
            total_mb += size
            files += 1
    return (round(total_mb / 1024, 2), files) if files else (None, None)


def parse_kv(message):
    out = {}
    for part in (message or "").split(","):
        if "=" in part:
            key, val = part.split("=", 1)
            out[key.strip()] = val.strip()
    return out


def parse_kv_any(message):
    """k=v pairs from a message that separates them with ``;`` **or** ``,``.

    The collectors are not consistent about this: DATABASE_STATUS writes
    ``database=X, state=Y`` while INSTANCE_STATUS writes ``server=X; ip=Y; port=Z``. Neither of
    the existing parsers copes with both - :func:`parse_kv` splits on commas only, and
    :func:`parse_os_kv` lets a value run to the next comma, so on a semicolon-separated message it
    would swallow the entire rest of the line as one value.

    Values therefore terminate at either separator. Leading prose ("SQL Server connection is
    available. ") is skipped because only ``key=value`` tokens are matched.
    """
    return {
        key: value.strip()
        for key, value in re.findall(
            r"(?:^|[;,]\s*|\s)([A-Za-z_][A-Za-z0-9_]*)=([^;,]*)", str(message or "")
        )
    }


def parse_os_kv(message):
    """k=v pairs out of an OS collector message.

    OS messages lead with an operator-readable sentence and then carry the structured values
    ("Memory usage is 43.8 percent. total_gb=64, used_gb=28.03"). :func:`parse_kv` splits on
    commas and would take "Memory usage is 43.8 percent. total_gb" as the key, so the pairs
    are matched on the key token instead. Values run to the next comma."""
    return {
        key: value.strip()
        for key, value in re.findall(r"(?:^|[,\s])([A-Za-z_][A-Za-z0-9_]*)=([^,]*)", str(message or ""))
    }


# --------------------------------------------------------------------------- #
# Load + index metrics
# --------------------------------------------------------------------------- #
def load_metrics(store_source, days: int) -> list[dict]:
    """Health-overlay rows, read through :class:`MetricStore`: each metric's newest collection, which is all
    :func:`index_by_server` keeps.

    ``store_source`` is anything a store accepts - a config (follows the declared backend), a
    ``StoreTarget``, or a plain SQLite path (which still means SQLite, so existing callers and tests
    keep working). This used to open SQLite directly, which tied the report to one backend.
    """
    return MetricStore(store_source).fetch_newest_collections(codes=list(HEALTH_CODES), days=int(days),
                                                              summary_only=(INDEX_USAGE_CODE,))


def index_by_server(rows: list[dict]):
    """Return ``{server_id: (ip, {(code, item): row})}`` holding **only the current snapshot**.

    Newest row per ``(code, item)`` first, then everything that is not part of its metric's most
    recent collection is dropped. This overlay is a current-state document — every block it
    builds is rendered as "what is true now" — so an item that did not survive its own metric's
    next run has no business in it. Keeping it is how a rebooted service kept reporting
    NOT_FOUND for a week, an unmounted disk kept its last free %, and a lock row that had already
    cleared kept a production server red (see :mod:`dbabrain.lib.health_model`).

    Rows the collector wrote without an item (a failure, or an empty result) stay in the map:
    they are what makes the metric's snapshot timestamp correct, and dropping them is how a
    cleared condition failed to clear.
    """
    servers: dict[str, list] = {}
    for row in rows:  # oldest-first; newer overwrites older
        sid = row.get("server_id") or row.get("ip")
        if not sid:
            continue
        ip, code_map = servers.setdefault(sid, [row.get("ip"), {}])
        if not ip and row.get("ip"):
            servers[sid][0] = row.get("ip")
        code_map[(row["metric_code"], row["metric_item"])] = row
    for sid, (ip, code_map) in servers.items():
        servers[sid] = [ip, current_snapshot(code_map)]
    return servers


def current_snapshot(code_map: dict) -> dict:
    """``code_map`` restricted to each metric's most recent collection."""
    newest = health_model.snapshot_at(code_map.values())
    return {
        key: row for key, row in code_map.items()
        if str(row.get("collected_at") or "") == newest.get(str(row.get("metric_code") or ""), "")
    }


def items_for(code_map, code):
    """Named items of ``code`` in the current snapshot.

    ``index_by_server`` has already reduced ``code_map`` to the latest collection of each metric,
    so this and :func:`latest_items_for` mean the same thing. Both names are kept because the
    distinction used to matter and callers still read either way.
    """
    return [(item, row) for (mc, item), row in code_map.items() if mc == code and item is not None]


def items_for_any(code_map, codes):
    """:func:`items_for` across several metric codes that answer the same question.

    Backup evidence arrives under one code per collector type (SQL for SQL Server and Oracle,
    docker for PostgreSQL) while meaning exactly one thing, so the readers take the set rather
    than a code. Only one code ever produces rows for a given server, so no de-duplication is
    needed — a server is one engine.
    """
    return [pair for code in codes for pair in items_for(code_map, code)]


def latest_items_for(code_map, code):
    """``items_for`` restricted to the most recent collection of that metric.

    Idempotent against a snapshot-reduced ``code_map``, and still correct when a caller builds a
    raw window map itself (the tests do).
    """
    items = items_for(code_map, code)
    if not items:
        return []
    newest = max(str(row.get("collected_at") or "") for _item, row in items)
    return [(item, row) for item, row in items if str(row.get("collected_at") or "") == newest]


def one(code_map, code, item):
    return code_map.get((code, item))


# --------------------------------------------------------------------------- #
# Per-block builders
# --------------------------------------------------------------------------- #
#: Databases that exist on every SQL Server instance and are never dropped. Named here because
#: DATABASE_STATUS excludes them (`database_id > 4`) while other per-database metrics do not, so
#: the report has to know they are legitimately absent from that metric rather than gone.
#: Harmless on other engines, which have no database by these names.
SYSTEM_DATABASE_NAMES = frozenset({"master", "model", "msdb", "tempdb"})


def _is_service(row) -> bool:
    """A row of DATABASE_STATUS that is about a service of the instance - the SQL Server Agent - and no database: every
    SQL Server said one database more than it has, and that one not online."""
    return str(row.get("metric_unit") or "").lower() == "service"


def _log_size_gb(daily, space) -> float | None:
    """The size of a log by the newest reading that has one. ``DATABASE_LOG_SIZE`` is read once a day, ``LOG_FILE_SPACE`` every
    few minutes with the size in its message: a log that grew since the morning stood with its old size beside how full it is now."""
    size, at = (as_float(daily["metric_value"]), str(daily.get("collected_at") or "")) if daily else (None, "")
    now_mb = as_float(parse_kv(space["message"]).get("log_size_mb")) if space else None
    if now_mb is None or (size is not None and at > str(space.get("collected_at") or "")):
        return size
    return round(now_mb / 1024, 2)


def build_database_health(code_map):
    """Per-database facts an operator judges a database by, all from live metrics.

    Size and log usage live here rather than in the semi-static ``database_sizes`` block so a
    reader gets today's numbers: a log at 99% used with the data file unchanged is the whole
    story of a broken log-backup chain, and a size copied from a manual inventory months ago
    tells it wrong.
    """
    names = sorted({
        item for (mc, item), row in code_map.items()
        if mc in ("DATABASE_STATUS", "DATABASE_CONFIG", "DATABASE_CHECKDB",
                  "DATABASE_DATA_SIZE", "DATABASE_LOG_SIZE", "LOG_FILE_SPACE",
                  QUERY_STORE_CODE) and item and not _is_service(row)
    })
    # DATABASE_STATUS is the authority on which databases exist, when it ran: the size metrics are
    # daily and the log-space metric covers only databases with a log to measure, so a database
    # dropped this morning would keep a row on this page until yesterday's size sample aged out.
    #
    # But its authority stops at its own scope. The SQL Server variant selects
    # `WHERE d.database_id > 4`, so it never names master/tempdb/model/msdb — and letting it
    # decide the whole list therefore *deleted* those four from every database table, while
    # DATABASE_CHECKDB went on reporting findings against them. That is how master, model and msdb
    # could each carry a CHECKDB warning with no row anywhere on the page to attach it to.
    # A metric's own scope must never erase another metric's findings.
    current = {item for item, row in items_for(code_map, "DATABASE_STATUS") if not _is_service(row)}
    if current:
        # System databases are exempt from the drop-detection above for the reason it exists at
        # all: nobody drops master. Keeping them costs nothing and is the only way a finding
        # about one is visible.
        names = sorted(current | {name for name in names if name in SYSTEM_DATABASE_NAMES})
    users = build_database_users(code_map)
    datafile_size_gb, datafile_count = _datafiles(code_map)
    out = []
    for db in names:
        status_row = one(code_map, "DATABASE_STATUS", db)
        cfg_row = one(code_map, "DATABASE_CONFIG", db)
        chk_row = one(code_map, "DATABASE_CHECKDB", db)
        data_row = one(code_map, "DATABASE_DATA_SIZE", db)
        log_row = one(code_map, "DATABASE_LOG_SIZE", db)
        logspace_row = one(code_map, "LOG_FILE_SPACE", db)
        reuse_row = one(code_map, "LOG_REUSE_WAIT", db)
        qs_row = one(code_map, QUERY_STORE_CODE, db)
        cfg_kv = parse_kv(cfg_row["message"]) if cfg_row else {}
        status_kv = parse_kv(status_row["message"]) if status_row else {}
        query_store = build_query_store_entry(qs_row)
        out.append({
            "database_name": db,
            # The order every database list is rendered in. Read from DATABASE_CONFIG first
            # because that metric has no `database_id > 4` filter, so it is the only one carrying
            # an id for master/tempdb/model/msdb — the rows whose position this mostly decides.
            "database_id": _to_int_or_none(
                cfg_kv.get("database_id") or status_kv.get("database_id")),
            "state": (status_row["metric_value"] if status_row else cfg_kv.get("state", "")) or "",
            # Oracle's DATABASE_STATUS states its log mode (ARCHIVELOG / NOARCHIVELOG) - the same
            # question SQL Server's recovery model answers, whether a point in time can be
            # recovered - and the column was blank for it because only DATABASE_CONFIG was read.
            "recovery_model": (cfg_row["metric_value"] if cfg_row
                               else status_kv.get("log_mode", "")) or "",
            # DATABASE_CONFIG is SQL-Server-only, so on any other engine this column was blank.
            # DATABASE_STATUS now carries the same fact for every engine that has one -
            # 'compatibility_level' on SQL Server, 'compatible' on Oracle (its COMPATIBLE
            # parameter) - so fall back to it rather than leaving the column empty.
            # None where the engine states none: PostgreSQL has no compatibility level, and
            # `_num_or_str("")` is 0 - the page printed "0" for every PostgreSQL database.
            "compatibility_level": _stated_or_none(
                cfg_kv.get("compatibility_level")
                or status_kv.get("compatibility_level")
                or status_kv.get("compatible")
            ),
            "is_read_only": _to_int(status_kv.get("read_only", cfg_kv.get("is_read_only", "0"))),
            "page_verify_option": cfg_kv.get("page_verify", ""),
            "last_good_checkdb": (chk_row["metric_value"] if chk_row else "") or "",
            "data_size_gb": (as_float(data_row["metric_value"]) if data_row
                             else (datafile_size_gb if len(names) == 1 else None)),
            "log_size_gb": _log_size_gb(log_row, logspace_row),
            # How many files each size is spread over, as the collectors count them: SQL Server's
            # size metrics carry `files` / `log_files`, Oracle's are its data files counted.
            "data_files": (_to_int_or_none(parse_kv(data_row["message"]).get("files")) if data_row
                           else (datafile_count if len(names) == 1 else None)),
            "log_files": _to_int_or_none(parse_kv(log_row["message"]).get("log_files")) if log_row else None,
            "log_used_percent": as_float(logspace_row["metric_value"]) if logspace_row else None,
            # LOG_FILE_SPACE's own verdict, before any severity_map: it grades fullness only when the
            # log cannot grow (a full log on autogrow is LOGGING by design). The pages coloured the
            # percentage on thresholds of their own - 95/85 on one, 90/75 on the other.
            "log_used_status": ((health_model.downgraded_from(logspace_row["message"])
                                 or health_model.severity_of(logspace_row["status"]))
                                if logspace_row and logspace_row["status"] else None),
            # Why the log cannot truncate — LOG_BACKUP here plus a stale log backup age is the
            # broken-chain diagnosis in one row.
            "log_reuse_wait": (reuse_row["metric_value"] if reuse_row else "") or "",
            "user_count": (users.get(db) or {}).get("users"),
            "high_privilege_users": (users.get(db) or {}).get("high_privilege"),
            "db_owners": (users.get(db) or {}).get("owners") or [],
            # Whether this database is capturing query history at all. A reader deciding where a
            # slowdown can still be investigated needs it per database, and until the collector
            # reported the healthy ones too there was nothing here to show.
            "query_store": query_store,
            "as_of": _latest_collected(status_row, cfg_row, chk_row, data_row, log_row,
                                       logspace_row, qs_row),
        })
    return out



#: ``readonly_reason`` is a bit mask; these are the bits worth naming to a reader. 65536 is the
#: one that matters in practice — Query Store hit its size limit and stopped capturing by itself.
QUERY_STORE_READONLY_REASONS = (
    (1, "database is read-only"),
    (2, "database is in single-user mode"),
    (4, "database is in emergency mode"),
    (8, "database is a secondary replica"),
    (65536, "storage size limit reached"),
    (131072, "internal error"),
)


def describe_query_store_readonly_reason(value) -> str:
    """The bit mask spelled out, e.g. ``storage size limit reached``.

    A page that prints ``readonly_reason=65536`` has told the reader nothing they can act on,
    and that number is exactly the case they most need to act on.
    """
    try:
        mask = int(value)
    except (TypeError, ValueError):
        return ""
    if mask <= 0:
        return ""
    reasons = [text for bit, text in QUERY_STORE_READONLY_REASONS if mask & bit == bit]
    return ", ".join(reasons) or f"reason bits {mask}"


def build_query_store_entry(row) -> dict:
    """One database's Query Store state and settings, from its ``QUERY_STORE_COVERAGE`` row.

    ``state`` is the *actual* state, not the configured one: a Query Store that filled its
    max_storage_size flips itself to READ_ONLY and stops capturing while
    ``sys.databases.is_query_store_on`` still reads 1. Reporting the configured value would call
    that database covered when it has captured nothing since the day it filled up.

    An empty dict when the metric has not run for this database — the caller renders that as
    "unknown", which is honestly different from "off".
    """
    if not row:
        return {}
    fields = parse_kv(str(row.get("message") or ""))
    state = str(row.get("metric_value") or "").strip().upper()
    return {
        "state": state,
        "on": state in ("READ_WRITE", "READ_ONLY"),
        "capturing": state == "READ_WRITE",
        "desired_state": fields.get("desired_state", ""),
        "actual_state": fields.get("actual_state", ""),
        "readonly_reason": as_float(fields.get("readonly_reason")),
        "readonly_reason_desc": describe_query_store_readonly_reason(fields.get("readonly_reason")),
        "current_storage_mb": as_float(fields.get("current_storage_mb")),
        "max_storage_mb": as_float(fields.get("max_storage_mb")),
        "storage_used_pct": as_float(fields.get("storage_used_pct")),
        "capture_mode": fields.get("capture_mode", ""),
        "cleanup_mode": fields.get("cleanup_mode", ""),
        "wait_stats_capture": fields.get("wait_stats_capture", ""),
        "stale_query_threshold_days": as_float(fields.get("stale_query_threshold_days")),
        "interval_length_minutes": as_float(fields.get("interval_length_minutes")),
        "flush_interval_seconds": as_float(fields.get("flush_interval_seconds")),
        "max_plans_per_query": as_float(fields.get("max_plans_per_query")),
        "issue_type": fields.get("issue_type", ""),
        # WHY it is not capturing. "off" alone cannot be acted on: somebody switching Query Store
        # off is a decision, while Query Store switching itself off after an error is a fault with
        # captured data still sitting in the database. SALESDB on 192.0.2.115 is the second kind
        # and read as the first for as long as this field did not exist.
        "off_reason": fields.get("off_reason", ""),
        "off_reason_desc": QUERY_STORE_OFF_REASONS.get(fields.get("off_reason", ""), ""),
        "status": str(row.get("status") or "").strip().upper(),
        "as_of": str(row.get("collected_at") or ""),
    }


#: ``off_reason`` from the collector, in words. The distinction that matters is the first two:
#: one is somebody's decision, the other is Query Store having stopped on its own.
QUERY_STORE_OFF_REASONS = {
    "TURNED_OFF": "switched off",
    "ERROR_STATE": "stopped after an error",
    "SIZE_LIMIT_REACHED": "storage size limit reached",
    "STOPPED_WHILE_ENABLED": "stopped while still enabled",
    "DATABASE_NOT_ONLINE": "database is not online",
    "AG_SECONDARY": "readable only on the primary replica",
    "UNKNOWN": "reason not reported",
}


def _latest_collected(*rows) -> str:
    stamps = [str(r.get("collected_at") or "") for r in rows if r]
    return max(stamps) if stamps else ""


def build_database_users(code_map) -> dict[str, dict]:
    """``{database: {users, high_privilege, owners}}`` from ``DATABASE_USER_PERMISSIONS``.

    Items are ``<database>\\<principal>`` and the message carries the login, its roles and a
    HIGH_PRIVILEGE marker. Counting them per database answers the question a database row
    could not: *who can get into this one, and how many of them own it.*
    """
    out: dict[str, dict] = {}
    for item, row in items_for(code_map, "DATABASE_USER_PERMISSIONS"):
        db, _, principal = str(item).partition("\\")
        if not db or not principal or str(row.get("metric_unit") or "").lower() in principals.NO_DATABASE_USER:
            continue
        entry = out.setdefault(db, {"users": 0, "high_privilege": 0, "owners": []})
        entry["users"] += 1
        message = str(row.get("message") or "")
        if "HIGH_PRIVILEGE" in message:
            entry["high_privilege"] += 1
        if "db_owner" in message:
            entry["owners"].append(principal)
    for entry in out.values():
        entry["owners"] = sorted(entry["owners"])
    return out


def build_security_health(code_map) -> dict:
    """Failed logins, password age and certificate expiry — the instance's security posture.

    Collected for a while, reported nowhere: neither the fleet report nor the per-server page
    had a security section, so ~10k failed logins a day against one login was invisible on
    both. Thresholds stay the collector's (they are in its message); this only shapes them.
    """
    def verdict(row) -> str:
        # The collector's own, before any severity_map: the pages grade security by it, never by
        # counts of their own.
        return health_model.downgraded_from(row["message"]) or health_model.severity_of(row["status"] or "OK")

    failed_total = None
    failed_total_status = None
    failed_unread = ""
    principals: list[dict] = []
    for item, row in items_for(code_map, "SECURITY_FAILED_LOGINS"):
        value = as_float(row["metric_value"])
        if str(item).startswith("failed_logins"):
            failed_total = value
            failed_total_status = verdict(row)
            if value is None:  # the log was not read, or no failed login is written to it: not a zero
                failed_unread = f"{row['metric_value']}: {row['message'] or ''}".strip()
            continue
        login = str(item).partition("\\")[2] or str(item)
        principals.append({"login": login, "attempts": value, "status": verdict(row)})

    passwords: list[dict] = []
    summary_kv: dict[str, str] = {}
    for item, row in items_for(code_map, "SECURITY_LOGIN_HEALTH"):
        kv = parse_kv(row["message"])
        if str(item).startswith("login_health"):
            summary_kv = kv
            continue
        if str(item).startswith("password_old"):
            passwords.append({
                "login": str(item).partition("\\")[2] or str(item),
                "age_days": _to_int(kv.get("password_age_days")) or as_float(row["metric_value"]),
                "last_set": kv.get("last_set", ""),
                "status": verdict(row),
            })
        elif failed_total is None and str(item).startswith("failed_login"):
            principals.append({"login": str(item).partition("\\")[2] or str(item),
                               "attempts": as_float(row["metric_value"]),
                               "status": verdict(row)})

    cert_kv = {}
    for _item, row in items_for(code_map, "SECURITY_CERTIFICATE_EXPIRY"):
        cert_kv = parse_kv(row["message"])

    principals.sort(key=lambda p: -(p["attempts"] or 0))
    passwords.sort(key=lambda p: -(p["age_days"] or 0))
    rows = [row for (mc, _i), row in code_map.items()
            if mc in ("SECURITY_FAILED_LOGINS", "SECURITY_LOGIN_HEALTH", "SECURITY_CERTIFICATE_EXPIRY")]
    return {
        "failed_logins_24h": failed_total,
        "failed_logins_24h_status": failed_total_status,
        "failed_logins_24h_unread": failed_unread,
        # Whole: what a page names a few of, it counts first (text_format.some_of).
        "failed_login_principals": principals,
        "passwords_over_threshold": passwords,
        "password_threshold_days": _to_int((summary_kv or {}).get("threshold")) or 180,
        "dormant_logins": _to_int((summary_kv or {}).get("dormant")),
        # None where nothing was collected: "0 expired" is an answer nobody gave.
        "certificates_expired": _to_int_or_none(cert_kv.get("expired")),
        "certificates_expiring_30d": _to_int_or_none(cert_kv.get("expiring_30d")),
        "as_of": _latest_collected(*rows),
    }


def build_disk_health(code_map):
    drives = {}
    for drive, row in items_for(code_map, "STORAGE_DISK_FREE_SPACE"):
        kv = parse_kv(row["message"])
        free_gb = as_float(row["metric_value"])
        total_gb = as_float(kv.get("total_gb"))
        free_pct = round(100.0 * free_gb / total_gb, 2) if (free_gb is not None and total_gb) else None
        # The collector's own verdict (013: CRITICAL under 5% or 5 GB, WARNING under 10% or 10 GB),
        # as it graded the row before any severity_map lowered it - a remap silences the alert, not
        # the page, which is where the operator reads the disk. Re-grading here at 10/15% made the
        # fleet page call a 6.45 % drive the collector graded WARNING "critically low".
        status = ((health_model.downgraded_from(row["message"]) or health_model.severity_of(row["status"]))
                  if row["status"] else "UNKNOWN")
        drives[drive] = {"total_gb": total_gb, "free_gb": free_gb,
                         "free_percent": free_pct, "status": status,
                         "as_of": str(row.get("collected_at") or ""),
                         **({"named_by_folder": True} if named_by_folder(row["message"]) else {})}

    data_drives, log_drives, tempdb_drives, backup_paths = set(), set(), set(), set()
    rows_by_db, log_by_db = {}, {}
    for item, row in items_for(code_map, "STORAGE_FILE_PLACEMENT"):
        drive = row["metric_value"]
        if item.startswith("BACKUP |"):
            if row["message"]:
                backup_paths.add(row["message"])
            continue
        if item.startswith("PLACEMENT |"):
            continue        # the graded row: a verdict, not a file's drive
        db, _, ftype = item.partition(" | ")
        if db == "tempdb":
            tempdb_drives.add(drive)
        if ftype == "ROWS":
            data_drives.add(drive)
            rows_by_db.setdefault(db, set()).add(drive)
        elif ftype == "LOG":
            log_drives.add(drive)
            log_by_db.setdefault(db, set()).add(drive)

    colocated = any(
        rows_by_db.get(db) and log_by_db.get(db) and (rows_by_db[db] & log_by_db[db])
        for db in set(rows_by_db) | set(log_by_db)
    )
    return {
        "drives": drives,
        "data_file_drives": sorted(data_drives),
        "log_file_drives": sorted(log_drives),
        "tempdb_drives": sorted(tempdb_drives),
        "backup_path": sorted(backup_paths),
        "log_on_same_disk_as_data": colocated if (rows_by_db and log_by_db) else None,
    }


def build_backup_policy(code_map, server_id: str = ""):
    """Per-database compliance against ``data/backup_policy.json``.

    See :mod:`dbabrain.lib.backup_policy`. This is the block both the fleet Backup column and
    the per-server Backup tile read; neither derives its own verdict from raw backup rows any
    more, which is how one healthy database used to answer for a whole instance.
    """
    rows = [row for (mc, _item), row in code_map.items()
            if mc in (*backup_policy.BACKUP_LAST_RESULT_CODES, "BACKUP_AGE")]
    return backup_policy.evaluate_backup_policy(
        rows, server_id=server_id, policy=data_sources.load_backup_policy(),
        intervals=data_sources.load_collection_intervals())


def judge_backups(store, *, days: float, as_of: str | None = None) -> dict[str, dict]:
    """``{server_id: build_backup_policy}`` of every server a backup metric was read of in the last ``days`` - from each
    metric's newest collection, which is what is true now. The server pages, the backup page and the restore page read
    this one; the fleet page judges the same rows out of the snapshot it has already read."""
    rows = store.fetch_newest_collections(codes=[*backup_policy.BACKUP_LAST_RESULT_CODES, "BACKUP_AGE"], days=days,
                                          as_of=as_of)
    return {server: build_backup_policy(code_map, server) for server, (_ip, code_map) in index_by_server(rows).items()}


def leave_to_the_policy(rows: list[dict], judged: dict) -> list[dict]:
    """A server's not-OK rows without the backup ages ``backup_policy.json`` grades (``server_health.leave_to_the_policy``
    on the server page): the collector grades those by its own hours, and one of them turned a whole server red beside a
    Backup column that said *Not required*. What the policy says of them reaches the status, the card and the count
    through its verdict."""
    return [row for row in rows if backup_policy.rule_of_row(judged, row.get("metric_code"), row.get("metric_item")) is None]


def severity_of_problems(problems: list[dict]) -> dict:
    """The worst severity of a server's grouped problem list (:func:`build_metric_problems`), and the metrics it comes from.

    Counted from the list both pages print. It was a count of its own over the stored statuses, so a CPU at 99 % for one
    sample of a quiet hour held a server red here while its own page, which judges the hour, called it a warning."""
    rules = page_rules()
    debt_codes = rule_table.debt_metrics(rules)
    items = [(str(group["code"]), item["severity"]) for group in problems for item in group["items"]]
    debt = [code for code, _found in items if code in debt_codes]
    of = {severity: [code for code, found in items if found == severity and code not in debt_codes]
          for severity in ("CRITICAL", "WARNING")}
    worst = ("CRITICAL" if of["CRITICAL"] else "WARNING"
             if of["WARNING"] or (debt and rules["standing_debt"]["verdict_at_most"] == "WARNING") else "OK")
    return {"worst": worst, "critical_codes": sorted(set(of["CRITICAL"])), "warning_codes": sorted(set(of["WARNING"])),
            "critical_rows": len(of["CRITICAL"]), "warning_rows": len(of["WARNING"]),
            # The operator's standing debt, counted apart as on the server's page.
            "debt_codes": sorted(set(debt)), "debt_rows": len(debt)}


def build_backup_by_database(code_map, policy_result=None):
    """Per-database backup ages, one row per database and one column per backup type.

    The age of **each** type is kept, not just the newest backup of any type: a daily FULL with a
    log backup 121 days behind is an RPO violation, and a single "last backup" number reports that
    as healthy. ``status`` is the policy verdict, not the old ``NO_FULL_BACKUP``-or-``OK`` pair
    that could only ever say one thing about a database with a 124-day-old log backup.
    """
    by_database = {record["database"]: record
                   for record in (policy_result or {}).get("databases", [])}
    out = []
    age_by_db = {item: row for item, row in items_for(code_map, "BACKUP_AGE")}
    last_by_db = {}
    for item, row in items_for_any(code_map, backup_policy.BACKUP_LAST_RESULT_CODES):
        db = (item.split(" / ")[0]).strip()
        last_by_db.setdefault(db, []).append(row)
    whole_cluster = {(item.split(" / ")[0]).strip()
                     for item, _row in items_for_any(code_map, backup_policy.WHOLE_CLUSTER_BACKUP_CODES)}
    for db in sorted(set(age_by_db) | set(last_by_db)):
        finish = {"FULL": None, "DIFF": None, "LOG": None}
        ages = {"FULL": None, "DIFF": None, "LOG": None}
        recovery = ""
        for row in last_by_db.get(db, []):
            kv = parse_kv(row["message"])
            recovery = kv.get("recovery_model", recovery)
            btype = _BACKUP_TYPE_MAP.get(str(kv.get("backup_type", "")).upper())
            if not btype:
                continue
            when = backup_policy.finish_text(kv.get("backup_finish_date")) or None
            finish[btype] = when or finish[btype]
            # metric_value of BACKUP_LAST_RESULT is hours_since_last_backup for that type.
            age = as_float(row["metric_value"])
            if age is not None:
                ages[btype] = age
        age_row = age_by_db.get(db)
        verdict = by_database.get(db) or {}
        types = verdict.get("types") or {}
        out.append({
            "database_name": db,
            # The name is the instance's and the backup holds every database of it (pg_basebackup).
            "whole_cluster": db in whole_cluster,
            "recovery_model": recovery or verdict.get("recovery_model") or "",
            "last_full_backup": finish["FULL"] or "",
            "last_diff_backup": finish["DIFF"] or "",
            "last_log_backup": finish["LOG"] or "",
            "full_age_hours": ages["FULL"] if ages["FULL"] is not None else (
                as_float(age_row["metric_value"]) if age_row else None),
            "diff_age_hours": ages["DIFF"],
            "log_age_hours": ages["LOG"],
            "status": verdict.get("status") or (
                "NO_FULL_BACKUP" if (age_row is None and not finish["FULL"]) else "OK"),
            "reason": verdict.get("reason") or "",
            # Which types this database is actually required to have. A blank DIFF column on a
            # database whose policy does not require one is not a gap, and the page must be able
            # to tell the reader that instead of leaving them to guess.
            "required_types": sorted(name for name, slot in types.items() if slot.get("required")),
            # The policy's verdict on each type's age (OK / WARNING / CRITICAL / NOT_REQUIRED), from
            # its own warn/critical hours. Both database tables coloured ages at 26/48 h for a FULL
            # and 4/24 h for a LOG, so a weekly FULL five days old read red while the policy said it
            # was in time, and a log three hours old - past the policy's two - read plain. None
            # where no policy verdict exists: the page then colours nothing.
            "type_states": {name: slot.get("state") for name, slot in types.items()} or None,
            "as_of": _latest_collected(age_row, *last_by_db.get(db, [])),
        })
    return out


_BACKUP_TYPE_MAP = {"D": "FULL", "DATABASE": "FULL", "FULL": "FULL",
                    "I": "DIFF", "DIFF": "DIFF", "DIFFERENTIAL": "DIFF",
                    "L": "LOG", "LOG": "LOG"}


def build_database_rows(health_block, backup_block, *, static_sizes=None) -> list[dict]:
    """One row per database, joining :func:`build_database_health` with
    :func:`build_backup_by_database`: what the database is, how big, and how well protected.

    Shared because two reports render this same table — the fleet page's Server Detail and the
    per-server page's Databases section — and a second copy of the join is a second set of
    columns that can disagree about the same database.

    ``static_sizes`` (``{name: size_mb}``) is the fleet report's fallback to the semi-static
    canonical inventory for a size the live metrics did not carry; the per-server page has no such
    file and passes nothing. A row filled from it is marked ``staticSize`` so a stale number is
    visible as stale instead of passing for today's.

    A backup of the whole cluster is each database's backup. Its row carries the instance's name, and joined by name it
    was a database nobody has - no state, no size, badged red - while the real ones read as never backed up.
    """
    health = {str(d.get("database_name")): d for d in (health_block or [])}
    backup = {str(b.get("database_name")): b for b in (backup_block or [])}
    if health:
        for label in [name for name, b in backup.items() if b.get("whole_cluster")]:
            of_the_cluster = backup.pop(label)
            backup = {**{name: of_the_cluster for name in health}, **backup}
    static_sizes = static_sizes or {}

    def in_catalog_order(name):
        """`database_id` order — master, tempdb, model, msdb, then user databases as created.

        The order a DBA reads a database list in, and the order every other tool shows it in;
        alphabetical put `SALESDB` above `master` and scattered the system four through the middle.

        A database whose id has not been collected yet sorts *after* the ones that have, by name.
        That is the honest place for it: a target that has not re-run the metric since the id was
        added should not have its databases interleaved with another's on a guessed key.
        """
        database_id = (health.get(name) or {}).get("database_id")
        return (database_id is None, database_id if database_id is not None else 0, name)

    rows = []
    for name in sorted(set(health) | set(backup), key=in_catalog_order):
        h, b = health.get(name, {}), backup.get(name, {})
        data_gb = as_float(h.get("data_size_gb"))
        static_size = False
        if data_gb is None and static_sizes.get(name) is not None:
            data_gb = round(static_sizes[name] / 1024.0, 2)
            static_size = True
        rows.append({
            "name": name,
            "databaseId": h.get("database_id"),
            "state": h.get("state") or "",
            # Usable, by the one definition both pages share (lib.inventory_render): Oracle says
            # READ WRITE, not ONLINE, and the fleet table badged every Oracle database red while its
            # own header counted it online.
            "online": is_database_online(h.get("state")) if h.get("state") else None,
            "recovery": h.get("recovery_model") or b.get("recovery_model") or "",
            "dataGB": data_gb,
            "logGB": as_float(h.get("log_size_gb")),
            "dataFiles": h.get("data_files"),
            "logFiles": h.get("log_files"),
            "logUsedPct": as_float(h.get("log_used_percent")),
            "logUsedStatus": h.get("log_used_status"),
            "logReuseWait": h.get("log_reuse_wait") or "",
            "compat": h.get("compatibility_level"),
            "pageVerify": h.get("page_verify_option") or "",
            "checkdb": h.get("last_good_checkdb") or "",
            "users": h.get("user_count"),
            "highPrivUsers": h.get("high_privilege_users"),
            # Query Store per database: whether a slowdown on this one can still be investigated
            # afterwards. `state` is the ACTUAL state — a Query Store that filled its size limit
            # reads as on while capturing nothing, which is the case worth seeing here.
            "queryStore": (h.get("query_store") or {}).get("state") or "",
            "queryStoreCapturing": (h.get("query_store") or {}).get("capturing"),
            "queryStoreDetail": h.get("query_store") or {},
            "owners": list(h.get("db_owners") or []),
            "fullAgeHours": as_float(b.get("full_age_hours")),
            "diffAgeHours": as_float(b.get("diff_age_hours")),
            "logAgeHours": as_float(b.get("log_age_hours")),
            "backupStatus": b.get("status") or "",
            "backupReason": b.get("reason") or "",
            "requiredTypes": b.get("required_types"),
            "typeStates": b.get("type_states"),
            "staticSize": static_size,
            "asOf": h.get("as_of") or b.get("as_of") or "",
            # A composite row is only as current as its *oldest* input. Stamping it with the
            # newest is how a daily 21 GB allocated-log sample sat beside a 15-minute 99.77%
            # log-used value and read as one measurement.
            "oldestAsOf": min([x for x in (h.get("as_of"), b.get("as_of")) if x], default=""),
        })
    return rows


def build_backup_evidence(code_map, policy_result=None):
    """Server-level latest FULL/DIFF/LOG backup evidence from ``BACKUP_LAST_RESULT`` (the
    freshest collected backup, including DIFF). Stored as a health block so the report's
    Backup posture reflects live metrics instead of the semi-static ``backup.latest_by_type``
    carried in the canonical inventory.

    ``latest_status`` used to be the literal string ``"OK"`` for every type, whatever the age —
    which is how a page could print a 3185-hour backup age beside a green status. It now carries
    the policy's verdict for that type across the databases that require it, and
    ``database_count`` is joined by ``required``/``compliant`` so "Full+Diff+Log" can no longer be
    claimed from evidence covering one database out of six.
    """
    agg: dict[str, dict] = {}
    for _item, row in items_for_any(code_map, backup_policy.BACKUP_LAST_RESULT_CODES):
        kv = parse_kv(row["message"])
        finish = backup_policy.finish_text(kv.get("backup_finish_date"))
        if not finish:
            continue
        btype = _BACKUP_TYPE_MAP.get((kv.get("backup_type") or "").strip().upper())
        if not btype:
            continue
        entry = agg.setdefault(btype, {"latest_finish": None, "dbs": set()})
        if entry["latest_finish"] is None or finish > entry["latest_finish"]:
            entry["latest_finish"] = finish
        if kv.get("database"):
            entry["dbs"].add(kv["database"])
    # The operator's wall clock, deliberately naive: `finish` is a backup completion time
    # read off a database server and carries no zone, so the two have to be on one clock
    # for the age to mean anything. It used to be the host's - which in the worker
    # container is UTC, seven hours out from the servers being measured.
    now = display_now().replace(tzinfo=None)
    by_type = ((policy_result or {}).get("summary") or {}).get("byType") or {}
    out = {}
    for btype, entry in agg.items():
        finish = entry["latest_finish"]
        try:
            age_hours = round((now - datetime.datetime.fromisoformat(finish)).total_seconds() / 3600, 1)
        except (TypeError, ValueError):
            age_hours = None
        policy_state = (by_type.get(btype) or {}).get("state") or ""
        out[btype] = {
            "latest_finish": finish,
            "latest_status": {"OK": "OK", "VIOLATED": "CRITICAL", "AT_RISK": "WARNING",
                              "NOT_REQUIRED": "NOT_REQUIRED"}.get(policy_state, "UNKNOWN"),
            "latest_age_hours": age_hours,
            "database_count": len(entry["dbs"]),
            "required_databases": (by_type.get(btype) or {}).get("required"),
            "compliant_databases": (by_type.get(btype) or {}).get("compliant"),
        }
    return out


_SQLCFG_KEYS = {
    "max degree of parallelism": ("sql_cpu", "max_degree_of_parallelism"),
    "cost threshold for parallelism": ("sql_cpu", "cost_threshold_for_parallelism"),
    "max server memory (MB)": ("memory", "max_server_memory_mb"),
    "min server memory (MB)": ("memory", "min_server_memory_mb"),
    "backup compression default": ("important_config", "backup_compression_default"),
    "optimize for ad hoc workloads": ("important_config", "optimize_for_ad_hoc_workloads"),
    "remote admin connections": ("important_config", "remote_admin_connections"),
    "blocked process threshold (s)": ("important_config", "blocked_process_threshold_s"),
    "clr enabled": ("important_config", "clr_enabled"),
    "xp_cmdshell": ("important_config", "xp_cmdshell"),
    "max worker threads": ("important_config", "max_worker_threads"),
}


def build_sql_governance(code_map):
    """Fresh SQL governance from live metrics: ``SQL_CONFIGURATION`` (sp_configure: MAXDOP,
    cost threshold, max/min server memory, config flags), ``SYSTEM_CPU_MEMORY`` (host RAM,
    SQL memory in use, **and the visible-CPU/scheduler counts**), and ``STORAGE_TEMP_SPACE``
    (tempdb size). Stored as a health block so the report's governance reflects live metrics,
    not the semi-static ``sqlserver_resources``.

    **The CPU counts used to be in the second group and should not have been.** They were listed
    as "fields with no metric" and kept coming from the hand-written inventory, so a host upgraded
    from 24 to 32 vCPU went on reporting 24 until somebody remembered to edit a file — while the
    memory figure beside it, which does come from a metric, updated by itself. The instance knows
    both numbers and is asked every cycle now.

    ``cpu_seen_at`` is recorded whether or not the counts came through, because it is what the
    fallback needs: a reader looking at a stored count has to be able to tell "nobody has asked
    this box in a week" from "we asked it a minute ago and it still did not say"."""
    out: dict = {"sql_cpu": {}, "memory": {}, "important_config": {}, "tempdb": {}}
    seen = False
    for item, row in items_for(code_map, "SQL_CONFIGURATION"):
        mapping = _SQLCFG_KEYS.get((item or "").strip())
        if not mapping:
            continue
        seen = True
        out[mapping[0]][mapping[1]] = _num_or_str(row["metric_value"])
    cpu_row = one(code_map, "SYSTEM_CPU_MEMORY", "cpu")
    if cpu_row:
        cpu_kv = parse_kv(cpu_row["message"])
        counts = {
            "sql_visible_cpu_count": as_float(cpu_kv.get("sql_visible_cpu_count")),
            "scheduler_count": as_float(cpu_kv.get("scheduler_count")),
        }
        for key, value in counts.items():
            if value is not None:
                out["sql_cpu"][key] = int(value)
                seen = True
        if any(value is not None for value in counts.values()):
            # Only when the counts are ours: the merge cannot tell a live value from a stored one
            # afterwards, and the report has to render them differently.
            out["sql_cpu"]["cpu_count_source"] = "metric"
        out["sql_cpu"]["cpu_seen_at"] = cpu_row.get("collected_at") or ""
        seen = True

    for item in ("sql_memory", "system_memory"):
        row = one(code_map, "SYSTEM_CPU_MEMORY", item)
        if not row:
            continue
        kv = parse_kv(row["message"])
        total_mb = as_float(kv.get("total_physical_memory_mb"))
        # On SQL Server on Linux the engine's total is its own limit (mssql-conf
        # memory.memorylimitmb), not the host's RAM: 24 GB on a host of about 64 (0.31.0). The
        # host's figure is OS_MEMORY_USAGE's, which the report prefers anyway.
        host_scope = kv.get("memory_scope") != "sql_server_limit"
        if total_mb and host_scope and not out["memory"].get("host_physical_memory_gb"):
            out["memory"]["host_physical_memory_gb"] = round(total_mb / 1024, 2)
        if item == "sql_memory":
            # The collector's own choice of figure first: committed on Linux, where the process
            # figure read 4.1 GB beside a Total Server Memory of 21.2. Older rows have only that one.
            in_use = (as_float(kv.get("sql_memory_held_mb"))
                      or as_float(kv.get("sql_physical_memory_in_use_mb")))
            if in_use is not None:
                out["memory"]["sql_committed_mb"] = in_use
                seen = True
    tdb = one(code_map, "STORAGE_TEMP_SPACE", "tempdb")
    if tdb:
        total_mb = as_float(parse_kv(tdb["message"]).get("total_mb"))
        if total_mb is not None:
            out["tempdb"]["total_mb"] = total_mb
            seen = True
    return out if seen else {}


def build_backup_jobs(code_map):
    """Per-job backup outcome and last run time, from BACKUP_JOB_STATUS.

    The same facts the canonical inventory carries under ``backup.jobs`` - but collected, so the
    times are current. The static copy is only a fallback now (see inventory_report._build_detail).
    """
    jobs = {}
    for name, row in items_for(code_map, "BACKUP_JOB_STATUS"):
        kv = parse_kv(row.get("message"))
        last_run = kv.get("last_run_datetime", "")
        # One row per run lands in the window; keep the most recent per job.
        if name in jobs and jobs[name]["last_run"] >= last_run:
            continue
        jobs[name] = {
            "job": name,
            "last_status": kv.get("last_status") or row.get("metric_value") or "",
            "last_run": last_run,
            "status": row.get("status") or "",
            "as_of": row.get("collected_at") or "",
        }
    return [jobs[name] for name in sorted(jobs)]


def build_sql_agent_job_health(code_map):
    failed = one(code_map, "JOB_FAILED", "sql_agent")
    disabled = [item for item, row in items_for(code_map, "SQL_AGENT_JOB_INVENTORY")
                if (row["metric_value"] or "") == "DISABLED"]
    long_running = [item for item, row in items_for(code_map, "SQL_AGENT_JOB_RUNTIME")
                    if (row["metric_value"] or "").startswith("RUNNING")]
    return {
        "failed_jobs_24h": _num_or_str(failed["metric_value"]) if failed else 0,
        "disabled_jobs": sorted(disabled),
        "long_running_jobs": sorted(long_running),
    }


def build_index_health(code_map):
    """Index counts for one instance, from the MAINTENANCE_INDEX_USAGE aggregate rows.

    Only rows with ``metric_unit = 'summary'`` are read. The same metric also emits one row per
    index — around 29,000 for a single large database — and pulling those into an inventory page
    would be both unreadable and pointlessly expensive. The counts answer what the page is for:
    how much of this instance's index footprint is dead weight.

    ``droppable`` is deliberately narrower than ``cold``: nonclustered, not unique, not a primary
    key or unique constraint, and never read. Everything excluded from it is excluded because
    dropping it would break something, not because it is in use.
    """
    per_db = []
    totals = {"indexes_total": 0, "used": 0, "unused": 0, "cold": 0,
              "disabled": 0, "disabled_clustered": 0, "droppable": 0}
    for item, row in items_for(code_map, INDEX_USAGE_CODE):
        if str(row["metric_unit"] or "").lower() != "summary":
            continue
        fields = parse_kv(row["message"] or "")
        counts = {k: _to_int(fields.get(k)) or 0 for k in totals}
        # The instance-wide row is the one without a db= field; the rest are per database.
        if not fields.get("db"):
            totals.update(counts)
            continue
        entry = {"database": fields.get("db") or item}
        entry.update(counts)
        per_db.append(entry)

    # The instance-wide row is one row among thousands; if it is missing, unparsed, or lost to a
    # row cap, the per-database rows still carry the same information. Summing them is not a
    # fallback nicety - it is what keeps the totals honest when the single row that stated them
    # is the one thing that went missing.
    if not any(totals.values()) and per_db:
        for key in totals:
            totals[key] = sum(entry.get(key, 0) for entry in per_db)

    # Fragmented indexes: this metric emits one row per index needing a REBUILD and has no
    # aggregate row of its own, so the count is taken here. Rows carrying a collection error
    # rather than a percentage are not fragmentation findings and must not inflate it.
    fragmented = 0
    for _item, row in items_for(code_map, "MAINTENANCE_INDEX_FRAGMENTATION"):
        message = str(row["message"] or "")
        if "action=REBUILD" in message or "action=REORGANIZE" in message:
            fragmented += 1
    if fragmented:
        totals["fragmented"] = fragmented

    if not per_db and not any(totals.values()):
        return {}
    # Worst first: a page that leads with the databases carrying the most dead indexes.
    per_db.sort(key=lambda e: (e.get("droppable", 0), e.get("cold", 0)), reverse=True)
    return {"totals": totals, "databases": per_db}


def _blocking(code_map) -> dict:
    """Blocked sessions across the whole instance, not only the literal item ``server``.

    ``009_sqlserver_blocking_sessions.sql`` emits ``server = 0`` **only when nothing is blocked**;
    the moment something is, the rows are keyed by database instead. Reading the ``server`` item
    alone therefore reported zero exactly when the answer was not zero: the fleet page said
    ``blocking_count = 0`` for 192.0.2.115 while its own page showed 42 blocked sessions in
    SALESDB. Summing the current snapshot's items is the count; the collector's worst status is the
    severity (it already weighs both session count and wait duration).
    """
    rows = items_for(code_map, "LOCK_BLOCKING_SESSIONS")
    by_database = {}
    total = 0.0
    max_wait = None
    worst = "OK"
    for item, row in rows:
        count = as_float(row.get("metric_value")) or 0
        if item != "server" or count:
            by_database[item] = _num_or_str(count)
        total += count
        wait = as_float(parse_kv(row.get("message")).get("max_wait_seconds"))
        if wait is not None and (max_wait is None or wait > max_wait):
            max_wait = wait
        state = str(row.get("status") or "").upper()
        if state in ("CRITICAL", "ERROR"):
            worst = "CRITICAL"
        elif state == "WARNING" and worst != "CRITICAL":
            worst = "WARNING"
    return {
        "count": _num_or_str(total),
        "status": worst if rows else "",
        "by_database": dict(sorted(by_database.items(), key=lambda kv: -(as_float(kv[1]) or 0))),
        "max_wait_seconds": max_wait,
    }


def _session_count(code_map, conn, conn_kv):
    """How many sessions the instance holds, or None when no collector counted them.

    Every engine's INSTANCE_CONNECTIONS answers this, under three shapes, and until 0.28.0 the page
    read one of them:

    - SQL Server, Oracle and PostgreSQL write item ``server`` whose **value** is the count. The
      value is read first because it means the same thing on all three; the message's
      ``active_sessions`` does not - on SQL Server it is the same number, on Oracle it is only the
      sessions whose status is ACTIVE, so an Oracle server with 400 logins showed a handful.
    - Oracle 8i writes item ``session_count`` (beside ``process_count``). The page asked for
      ``server``, found nothing and printed **0 sessions** for two production instances that hold
      several hundred - the number their whole process-ceiling history is about.
    - A row with no usable value falls back to the message, which is where the count first lived.
    """
    for row in (conn, one(code_map, "INSTANCE_CONNECTIONS", "session_count")):
        value = (row or {}).get("metric_value")
        if value not in (None, ""):
            return _num_or_str(value)
    if conn_kv.get("active_sessions") not in (None, ""):
        return _num_or_str(conn_kv["active_sessions"])
    return None


def build_performance_health(code_map):
    def val(code, item):
        row = one(code_map, code, item)
        return row["metric_value"] if row else None

    def status(code, item):
        row = one(code_map, code, item)
        return row["status"] if row else ""

    log_waits = sorted({
        row["metric_value"] for _, row in items_for(code_map, "LOG_REUSE_WAIT")
        if row["metric_value"] and row["metric_value"] != "NOTHING"
    })
    top_waits = [{"wait_type": item, "wait_seconds": as_float(row["metric_value"])}
                 for item, row in items_for(code_map, "PERFORMANCE_WAIT_STATS")][:5]
    conn = one(code_map, "INSTANCE_CONNECTIONS", "server")
    conn_kv = parse_kv(conn["message"]) if conn else {}
    blocking = _blocking(code_map)
    # A number nobody measured is None, never 0 (0.28.0). Page life expectancy and the deadlock
    # count are SQL Server's metrics; an Oracle or PostgreSQL server has neither, and "or 0" printed
    # PLE 0 for it - which the fleet page badges red, a memory emergency in SQL Server's terms.
    ple = val("PAGE_LIFE_EXPECTANCY", "page_life_expectancy")
    deadlocks = val("LOCK_DEADLOCK_RECENT", "deadlock")
    return {
        "cpu_status": status("SYSTEM_CPU_MEMORY", "cpu"),
        "memory_status": status("SYSTEM_CPU_MEMORY", "memory"),
        "page_life_expectancy": None if ple is None else _num_or_str(ple),
        "blocking_count": blocking["count"],
        "blocking_status": blocking["status"],
        "blocking_by_database": blocking["by_database"],
        "blocking_max_wait_seconds": blocking["max_wait_seconds"],
        "deadlock_count_24h": None if deadlocks is None else _num_or_str(deadlocks),
        "long_running_query_count": _num_or_str(val("QUERY_LONG_RUNNING", "server") or 0),
        "active_session_count": _session_count(code_map, conn, conn_kv),
        "tempdb_usage_status": status("STORAGE_TEMP_SPACE", "tempdb"),
        "log_reuse_wait": ", ".join(log_waits),
        "top_waits": top_waits,
    }


# SQL Server major version -> the database compatibility level that engine ships as native.
# A database below its engine's native level runs on an older query optimizer and cannot use
# features introduced since, which is usually an upgrade nobody finished rather than a decision.
SQLSERVER_NATIVE_COMPAT = {
    "10": 100,   # 2008 / 2008 R2
    "11": 110,   # 2012
    "12": 120,   # 2014
    "13": 130,   # 2016
    "14": 140,   # 2017
    "15": 150,   # 2019
    "16": 160,   # 2022
    "17": 170,   # 2025
}


def build_config_warnings(code_map):
    warnings = []
    for name, row in items_for(code_map, "SQL_CONFIGURATION"):
        rule = CONFIG_RULES.get(name)
        if rule and rule[0](row["metric_value"]):
            warnings.append(rule[1].format(v=row["metric_value"], advised=rule_table.cost_range(page_rules())))
    warnings.extend(_compat_level_warnings(code_map))
    return sorted(warnings)


def _compat_level_warnings(code_map):
    """Databases left below their engine's native compatibility level.

    Both halves are already collected - the engine build from INSTANCE_STATUS, the per-database
    level from DATABASE_STATUS/DATABASE_CONFIG - but nothing compared them, so a database still on
    compatibility level 80 (SQL Server 2000 semantics) under a 2008 R2 engine looked entirely
    healthy on the report. It is flagged as one warning per level rather than per database, because
    the finding is "these were never raised after an upgrade", not a per-database fault.
    """
    instance = build_instance_health(code_map)
    version = instance.get("product_version") or ""
    native = SQLSERVER_NATIVE_COMPAT.get(version.split(".")[0])
    if not native:
        return []

    behind = {}
    for _name, row in items_for(code_map, "DATABASE_STATUS"):
        kv = parse_kv(row.get("message"))
        level = kv.get("compatibility_level")
        if level and str(level).isdigit() and int(level) < native:
            behind.setdefault(int(level), []).append(row.get("metric_item") or "")

    return [
        f"compatibility level {level} is below the engine native {native} "
        f"({len(names)} database{'s' if len(names) != 1 else ''}: "
        f"{some_of(sorted(n for n in names if n), 6)})"
        for level, names in sorted(behind.items())
    ]


def build_inventory_status(code_map, index_items=0):
    """Auto-derive the ``inventory_status`` block from collected metrics, replacing the old
    hand-maintained value for any server that has metrics (servers without metrics keep their
    manual baseline because the overlay never includes them). ``last_checked`` follows the
    real collection time instead of a frozen date.

    ``index_items``: how many items the index usage metric's newest collection holds, of which ``code_map`` carries the
    aggregates alone (:func:`load_metrics`) - the count of what the collectors read names every one."""
    rows = list(code_map.values())
    times = sorted(r["collected_at"] for r in rows if r.get("collected_at"))
    last_checked = times[-1][:10] if times else ""

    db_rows = [row for (mc, _item), row in code_map.items()
               if mc in ("DATABASE_STATUS", "DATABASE_CONFIG", "DATABASE_CHECKDB")]
    db_ok = any((r.get("status") or "").upper() not in ("ERROR", "UNKNOWN") for r in db_rows)
    has_os = any(mc in ("STORAGE_DISK_FREE_SPACE", "OS_DISK_USAGE", "OS_INFO") for (mc, _item) in code_map)
    has_sql_res = any(mc in ("SYSTEM_CPU_MEMORY", "SQL_CONFIGURATION") for (mc, _item) in code_map)
    # No database rows at all (not even an error row) means no database collector ran against
    # this host: it has no database, so "no db metadata" is the expected state, not a gap.
    db_metadata = "ok" if db_ok else ("failed" if db_rows else ("not_applicable" if has_os else "no_metrics"))

    status = {
        "last_checked": last_checked,
        "source": "dbabrain metrics (auto)",
        "db_metadata": db_metadata,
        "os_resources": "collected_remote" if has_os else "not_collected",
        "sql_resource_governance": "ok" if has_sql_res else "not_collected",
        "metric_rows": len(rows) + max(0, index_items - len(items_for(code_map, INDEX_USAGE_CODE))),
    }
    if not db_ok:
        err = next((r.get("message") for r in db_rows
                    if (r.get("status") or "").upper() in ("ERROR", "UNKNOWN") and r.get("message")), "")
        if err:
            status["reason"] = str(err)[:240]
    return status


def build_instance_health(code_map):
    """Engine build/identity facts from INSTANCE_STATUS.

    ``001_sqlserver_instance_status.sql`` reports the patch level in two parts that are easy to
    confuse: ``level`` is the service-pack-era ProductLevel ("RTM"), ``CU`` is
    ProductUpdateLevel ("CU26") and ``update`` is the KB article ProductUpdateReference
    ("KB5093420"). All three are kept because "RTM" alone reads as unpatched when the instance is
    in fact 26 cumulative updates in.

    Engine-neutral on purpose: the same keys are populated from whatever an engine's
    INSTANCE_STATUS message provides, so Oracle/PostgreSQL rows fill in what they have and leave
    the rest blank rather than inventing it.
    """
    rows = latest_items_for(code_map, "INSTANCE_STATUS")
    if not rows:
        return {}
    # One instance per server: take the most recently collected row.
    item, row = max(rows, key=lambda pair: str(pair[1].get("collected_at") or ""))
    kv = parse_kv_any(row.get("message"))

    build = " ".join(part for part in (kv.get("version"), kv.get("level")) if part)
    patch = " ".join(part for part in (kv.get("CU"), kv.get("update")) if part and part != "N/A")
    return {
        "instance": kv.get("instance") or item or "",
        "status": row.get("metric_value") or "",
        "state": row.get("status") or "",
        "product_version": kv.get("version", ""),
        "product_level": kv.get("level", ""),
        # ProductUpdateLevel, e.g. "CU26" - the number that actually says how patched this is.
        "cumulative_update": _blank_na(kv.get("CU")),
        # ProductUpdateReference, e.g. "KB5093420".
        "update_reference": _blank_na(kv.get("update")),
        "build": build,
        "patch": patch,
        "edition": kv.get("edition", ""),
        "engine_edition": kv.get("engine", ""),
        # `host` is what the Oracle 8i variant wrote until 0.28.0, and what its rows still in the
        # store say: an 8i server's machine name was collected for months and never shown.
        "machine_name": kv.get("machine") or kv.get("host", ""),
        "physical_name": _blank_na(kv.get("physical")),
        "clustered": kv.get("clustered", ""),
        "collation": kv.get("collation", ""),
        "started_at": kv.get("started", ""),
        "listen_ip": _blank_na(kv.get("ip")),
        "listen_port": _blank_na(kv.get("port")),
        "auth_scheme": _blank_na(kv.get("auth")),
        "transport": _blank_na(kv.get("transport")),
        "process_id": kv.get("pid", ""),
        # What Oracle and PostgreSQL state about themselves, each under the name that engine uses
        # (0.28.0). Blank where an engine has no such thing: an Oracle instance has no WAL level
        # and a PostgreSQL server no open mode, and nothing is carried across from one engine's
        # vocabulary to fill another's gap.
        "banner": kv.get("banner") or kv.get("build", ""),
        "role": kv.get("role", ""),
        "open_mode": kv.get("open_mode", ""),
        "database_name": kv.get("database", ""),
        "unique_name": kv.get("unique_name", ""),
        "platform": kv.get("platform", ""),
        "charset": kv.get("charset") or kv.get("encoding", ""),
        "log_mode": kv.get("log_mode", ""),
        "archiver": kv.get("archiver", ""),
        "rac": kv.get("rac", ""),
        "logins": kv.get("logins", ""),
        "wal_level": kv.get("wal_level", ""),
        "archive_mode": kv.get("archive_mode", ""),
        "ssl": _blank_na(kv.get("ssl")),
        "timezone": kv.get("timezone", ""),
        "max_connections": kv.get("max_connections", ""),
        # PostgreSQL has no server-wide collation: this is the one of the database the collector
        # is connected to, and it is carried with that database's name so it cannot be read as
        # the server's.
        "connected_database": kv.get("connected_database", ""),
        "database_collation": _blank_na(kv.get("database_collation")),
        "as_of": row.get("collected_at") or "",
    }


def _blank_na(value):
    """The collectors write 'N/A' where a property is unavailable; the report shows nothing."""
    text = str(value or "").strip()
    return "" if text.upper() in ("N/A", "NULL", "NONE") else text


def instance_identity_rows(inst) -> list:
    """What an instance says about itself, as ``[label, value]`` rows: build, edition, host, endpoint.

    Shared by the inventory's Server Detail and the per-server page's Instance section. The page
    had none until 0.34.0: an operator looking at one server for its version and patch level found
    the role, the address and the platform, and had to go back to the inventory for the rest. One
    function, so the two pages cannot describe one instance two ways.

    Engine build first. "RTM" on its own reads as an unpatched instance, so the cumulative update
    and its KB are shown next to it - SQL Server 2022 RTM-CU26 is 26 CUs in, not fresh.
    """
    if not inst:
        return []
    out = []
    build = " ".join(x for x in (inst.get("product_version"), inst.get("product_level")) if x)
    patch = " ".join(x for x in (inst.get("cumulative_update"), inst.get("update_reference")) if x)
    if build or patch:
        out.append(["Engine build", " · ".join(x for x in (build, patch) if x)])
    edition = " · ".join(x for x in (inst.get("edition"), inst.get("engine_edition")) if x)
    if edition:
        out.append(["Edition", edition])
    host_bits = [inst.get("machine_name"), inst.get("physical_name")]
    host = " · ".join(dict.fromkeys(x for x in host_bits if x))
    if inst.get("clustered"):
        host += f" · clustered {inst['clustered']}"
    if host.strip(" ·"):
        out.append(["Instance host", host])
    endpoint = ":".join(x for x in (inst.get("listen_ip"), inst.get("listen_port")) if x)
    endpoint_bits = [endpoint, inst.get("transport"), inst.get("auth_scheme")]
    endpoint_txt = " · ".join(x for x in endpoint_bits if x)
    if endpoint_txt:
        out.append(["Listening on", endpoint_txt])
    if inst.get("collation"):
        out.append(["Server collation", inst["collation"]])
    if inst.get("started_at"):
        out.append(["Engine started", inst["started_at"]])
    out.extend(engine_own_facts(inst))
    return out


def instance_summary(inst) -> str:
    """One line for a page's header: the build, its patch and the edition, each where stated."""
    if not inst:
        return ""
    build = " ".join(x for x in (inst.get("product_version"), inst.get("product_level")) if x)
    patch = " ".join(x for x in (inst.get("cumulative_update"), inst.get("update_reference")) if x)
    return " · ".join(x for x in (build, patch, inst.get("edition")) if x)


def engine_own_facts(inst) -> list:
    """What Oracle and PostgreSQL state about themselves, as ``[label, value]`` rows (0.28.0).

    Until then an Oracle or PostgreSQL server's detail stopped at its version, beside a dozen rows
    for SQL Server - not because the engines say less, but because their collectors asked less.
    Each row appears only where the engine stated the fact. A blank row would read as a zero, and
    a SQL Server label over an Oracle value as a claim nobody measured: a role, a log mode and a
    character set are each engine's own word and are shown under it.
    """
    out = []
    if inst.get("banner"):
        out.append(["Engine banner", inst["banner"]])
    database = " · ".join(dict.fromkeys(
        x for x in (inst.get("database_name"), inst.get("unique_name")) if x))
    if database:
        out.append(["Database name", database])
    # Oracle 8i states an open mode and no role: under "Role" its READ WRITE would read as one.
    role = " · ".join(x for x in (inst.get("role"), inst.get("open_mode")) if x)
    if role:
        out.append(["Role" if inst.get("role") else "Open mode", role])
    if inst.get("platform"):
        # The system the engine was built for. Not "Platform": the page's own fact of that name says which engine it is.
        out.append(["Built for", inst["platform"]])
    if inst.get("charset"):
        out.append(["Character set", inst["charset"]])
    if inst.get("database_collation"):
        of = f" (database {inst['connected_database']})" if inst.get("connected_database") else ""
        out.append(["Database collation", inst["database_collation"] + of])
    log_bits = [inst.get("log_mode"),
                f"archiver {inst['archiver']}" if inst.get("archiver") else ""]
    log = " · ".join(x for x in log_bits if x)
    if log:
        out.append(["Log mode", log])
    wal_bits = [f"wal_level {inst['wal_level']}" if inst.get("wal_level") else "",
                f"archive_mode {inst['archive_mode']}" if inst.get("archive_mode") else ""]
    wal = " · ".join(x for x in wal_bits if x)
    if wal:
        out.append(["WAL", wal])
    if inst.get("rac"):
        out.append(["RAC", inst["rac"]])
    if inst.get("logins"):
        out.append(["Logins", inst["logins"]])
    setting_bits = [f"max_connections {inst['max_connections']}" if inst.get("max_connections") else "",
                    f"timezone {inst['timezone']}" if inst.get("timezone") else "",
                    f"ssl {inst['ssl']}" if inst.get("ssl") else ""]
    settings = " · ".join(x for x in setting_bits if x)
    if settings:
        out.append(["Server settings", settings])
    return out


def _service_said(item: str, row: Any) -> dict[str, str]:
    """One service of ``OS_SERVICE_STATUS`` as a page says it. ``auto_services`` is no service: it counts those that should run by
    themselves and do not, and read as a service named so, in the state *1*. Their names are in the collector's message."""
    state, status = str(row["metric_value"] or ""), str(row["status"] or "")
    if item != "auto_services":
        return {"name": item, "state": state, "status": status}
    if state == "0":
        return {"name": "Automatic services", "state": "all running", "status": status}
    listed = re.search(r"not running[^:]*: (.+?)\. (?:Start it|\w+=)", str(row["message"] or ""))
    names = [one.strip() for one in listed.group(1).split(";") if one.strip()] if listed else []
    said = some_of(names, 3, between="; ")
    return {"name": "Automatic services not running", "state": said or state, "status": status}


def build_os_health(code_map):
    """Host-level health from the OS (cmd) collectors.

    This is what a host with no database has instead of ``database_health`` /
    ``performance_health`` / ``backup_evidence``, and it is collected for database hosts as
    well. Values that the collectors put in the message as ``k=v`` pairs (memory totals,
    CPU topology, disk sizes) are lifted out here so the report never re-parses messages.
    """
    info = {}
    for item, row in latest_items_for(code_map, "OS_INFO"):
        kv = parse_os_kv(row["message"])
        if item == "os_name":
            info.update({
                "os_family": kv.get("os_family", ""),
                "os_name": row["metric_value"] or "",
                "edition": kv.get("edition", ""),
                "version": kv.get("version", ""),
                "build": kv.get("build", ""),
                "architecture": kv.get("architecture", ""),
            })
        elif item == "hostname":
            info["hostname"] = row["metric_value"] or ""
        elif item == "timezone":
            info["timezone"] = row["metric_value"] or ""
        elif item == "last_boot_time":
            info["last_boot_time"] = row["metric_value"] or ""
            info["uptime_seconds"] = _to_int(kv.get("uptime_seconds"))

    uptime_row = one(code_map, "OS_UPTIME", "uptime")
    if uptime_row and not info.get("uptime_seconds"):
        info["uptime_seconds"] = _to_int(uptime_row["metric_value"])

    # The newest word on when the host started: a day-old one said 137 days of a host started an hour before.
    boot_row = one(code_map, "HOST_RESTART", "boot")
    boot = dict(re.findall(r"(\w+)=([^;]*)", str(boot_row["message"] or ""))) if boot_row else {}
    if boot.get("last_boot") and as_float(boot.get("uptime_seconds")) is not None:
        info.update(last_boot_time=boot["last_boot"].strip(), uptime_seconds=_to_int(boot["uptime_seconds"]))

    cpu = {}
    cpu_row = one(code_map, "OS_CPU_USAGE", "cpu_usage")
    if cpu_row:
        kv = parse_os_kv(cpu_row["message"])
        cpu = {
            "usage_percent": as_float(cpu_row["metric_value"]),
            "status": ((health_model.downgraded_from(cpu_row["message"])
                        or health_model.severity_of(cpu_row["status"])) if cpu_row["status"] else ""),
            "model": kv.get("model", ""),
            "sockets": _to_int(kv.get("sockets")),
            "cores": _to_int(kv.get("cores")),
            "logical_cpus": _to_int(kv.get("logical_cpus")),
        }
    # The whole interval before the one second of the sample, as on the server's own page.
    busy_row = one(code_map, "OS_CPU_BUSY_INTERVAL", "host")
    if busy_row and as_float(busy_row["metric_value"]) is not None:
        cpu.update(usage_percent=as_float(busy_row["metric_value"]), status=health_model.severity_of(busy_row["status"]))
    load_row = one(code_map, "OS_CPU_USAGE", "load_average")
    if load_row:
        cpu["load_average_1m"] = as_float(load_row["metric_value"])
    queue_row = one(code_map, "OS_CPU_USAGE", "processor_queue_length")
    if queue_row:
        cpu["processor_queue_length"] = as_float(queue_row["metric_value"])

    memory = {}
    memory_row = one(code_map, "OS_MEMORY_USAGE", "memory_usage")
    if memory_row:
        kv = parse_os_kv(memory_row["message"])
        memory = {
            "usage_percent": as_float(memory_row["metric_value"]),
            "status": ((health_model.downgraded_from(memory_row["message"])
                        or health_model.severity_of(memory_row["status"])) if memory_row["status"] else ""),
            "total_gb": as_float(kv.get("total_gb")),
            "used_gb": as_float(kv.get("used_gb")),
            "available_gb": as_float(kv.get("available_gb")),
        }
    for swap_item in ("swap_usage", "pagefile_usage"):
        swap_row = one(code_map, "OS_MEMORY_USAGE", swap_item)
        if swap_row:
            kv = parse_os_kv(swap_row["message"])
            memory.update({
                "swap_usage_percent": as_float(swap_row["metric_value"]),
                "swap_total_gb": as_float(kv.get("swap_total_gb")),
                "swap_used_gb": as_float(kv.get("swap_used_gb")),
            })

    # OS_DISK_USAGE carries the host's IO rates alongside its drives: they are rows of the same
    # metric, not mount points. Charting them is right; listing them as drives is not.
    disks = {}
    for mount, row in latest_items_for(code_map, "OS_DISK_USAGE"):
        if mount in OS_DISK_NOT_A_VOLUME_ITEMS or mount == "disk_usage":
            continue
        kv = parse_os_kv(row["message"])
        free_pct = as_float(kv.get("free_percent"))
        disks[mount] = {
            "total_gb": as_float(kv.get("total_gb")),
            "free_gb": as_float(kv.get("free_gb")),
            "free_percent": free_pct,
            "as_of": str(row.get("collected_at") or ""),
            # Before a severity_map, as for STORAGE_DISK_FREE_SPACE above.
            "status": ((health_model.downgraded_from(row["message"]) or health_model.severity_of(row["status"]))
                       if row["status"] else "UNKNOWN"),
            "file_system_type": kv.get("filesystem", ""),
            "logical_volume_name": kv.get("label") or kv.get("device") or "",
        }

    # OS_NETWORK also carries "<iface> send" / "<iface> receive" throughput rows. They are rates,
    # not interfaces: reading them as one would list an interface whose "IP address" is 0.04.
    throughput = {}
    for item, row in latest_items_for(code_map, "OS_NETWORK"):
        for suffix, key in ((" send", "send_mbps"), (" receive", "receive_mbps")):
            if item.endswith(suffix):
                throughput.setdefault(item[: -len(suffix)], {})[key] = as_float(row["metric_value"])

    network = [
        {
            "interface": item,
            "ip_address": row["metric_value"] or "",
            "speed_mbps": _to_int(parse_os_kv(row["message"]).get("speed_mbps")),
            "send_mbps": throughput.get(item, {}).get("send_mbps"),
            "receive_mbps": throughput.get(item, {}).get("receive_mbps"),
            "bytes_sent": _to_int(parse_os_kv(row["message"]).get("bytes_sent")),
            "bytes_received": _to_int(parse_os_kv(row["message"]).get("bytes_received")),
            "errors": _to_int(parse_os_kv(row["message"]).get("errors")),
            "dropped": _to_int(parse_os_kv(row["message"]).get("dropped")),
            "status": row["status"] or "",
        }
        for item, row in sorted(latest_items_for(code_map, "OS_NETWORK"))
        if item != "network" and not item.endswith((" send", " receive"))
    ]

    services = [_service_said(item, row) for item, row in sorted(latest_items_for(code_map, "OS_SERVICE_STATUS"))]

    def processes(code, rank_key):
        out = []
        for item, row in latest_items_for(code_map, code):
            kv = parse_os_kv(row["message"])
            out.append({
                "process": item,
                "cpu_percent": as_float(kv.get("cpu_percent")),
                "memory_mb": as_float(kv.get("memory_mb")),
                "memory_percent": as_float(kv.get("memory_percent")),
                "process_count": _to_int(kv.get("process_count")) or None,
            })
        out.sort(key=lambda entry: (entry.get(rank_key) is None, -(entry.get(rank_key) or 0)))
        return out

    # A signal row (signal:storage ...) is graded by what its events say and its message is the finding - a
    # bad block, where, what to do; a log row is context, its top ids the detail (the page drew a CRITICAL
    # signal:storage as one more amber "500 error events" chip with no word of the bad blocks).
    events = [
        {"log": item, "count": _to_int(row["metric_value"]), "status": row["status"] or "",
         "signal": item.startswith("signal:"),
         "detail": (str(row["message"] or "") if item.startswith("signal:")
                    else parse_os_kv(row["message"]).get("top", ""))}
        for item, row in sorted(latest_items_for(code_map, "OS_EVENTLOG_CRITICAL"))
    ]

    reboot_row = one(code_map, "OS_REBOOT_PENDING", "reboot_pending")
    pending_reboot = (reboot_row["metric_value"] if reboot_row else "") or ""

    return {
        "os_info": info,
        "cpu": cpu,
        "memory": memory,
        "disks": disks,
        # What the host's log says of the disks under them - None when nothing.
        "failing_disk": failing_disk(one(code_map, DISK_SIGNAL_CODE, DISK_SIGNAL_ITEM)),
        "network": network,
        "services": services,
        "top_cpu": processes("OS_PROCESS_TOP_CPU", "cpu_percent"),
        "top_memory": processes("OS_PROCESS_TOP_MEMORY", "memory_mb"),
        "events": events,
        "pending_reboot": pending_reboot,
    }


#: The metrics an engine collects under its own name, and how each is said in one line on the fleet
#: page: ``(metric code, label, what its rows are, which rows speak for it)``.
#:
#: **Every code here is exclusive to one engine** - no SQL Server variant exists - so the block
#: these build is empty for a SQL Server record by construction, and that page stays as it was
#: without the builder being told which engine it is looking at.
#:
#: The last field decides which rows are quoted, because "the largest number" is the wrong answer
#: as often as the right one: the tablespace to read about is the one with the *least* free, the
#: database closest to wraparound the one with the *oldest* XID.
#:
#: - ``each``    - every row (a handful: sessions and processes, each pool)
#: - ``lowest``  - the worst status, then the smallest value (free space)
#: - ``highest`` - the worst status, then the largest value (an age, a contention ratio)
#: - ``top``     - the three largest values, without their messages (a ranking)
#: - ``summary`` - the collector's own aggregate row (unit ``summary``), never its detail rows
ENGINE_FACTS: tuple[tuple[str, str, str, str], ...] = (
    # Oracle
    ("PROCESS_LIMIT", "Sessions and processes", "resources", "each"),
    ("PROCESS_DEAD_WEIGHT", "Dead sessions and threads", "kinds", "each"),
    ("TABLESPACE_FREE_SPACE", "Tablespace free space", "tablespaces", "lowest"),
    ("SEGMENT_EXTENT_LIMIT", "Segments near their extent limit", "segments", "highest"),
    ("SHARED_POOL_FREE", "Pool free memory", "pools", "each"),
    ("BUFFER_CACHE_HIT", "Buffer cache hit ratio", "ratios", "each"),
    ("LIBRARY_CACHE", "Library cache reloads", "namespaces", "top"),
    ("ROLLBACK_SEGMENT_CONTENTION", "Rollback segment contention", "rollback segments", "highest"),
    ("INVALID_OBJECTS", "Invalid objects", "owner and type groups", "top"),
    ("INDEX_UNUSABLE", "Unusable indexes", "indexes", "top"),
    ("INDEX_INVENTORY", "Indexes", "indexes", "summary"),
    ("TOP_SEGMENT_SIZE", "Largest segments", "segments", "top"),
    # PostgreSQL
    ("POSTGRES_IDENTITY_ROLE", "Role and identity", "facts", "each"),
    ("POSTGRES_XID_WRAPAROUND", "Transaction ID wraparound", "databases", "highest"),
    ("POSTGRES_VACUUM_HEALTH", "Dead tuples awaiting vacuum", "tables", "top"),
    ("POSTGRES_TABLE_BLOAT", "Table bloat", "rows", "each"),
    ("POSTGRES_LONG_TRANSACTIONS", "Long transactions", "transactions", "highest"),
    ("POSTGRES_DATABASE_HEALTH", "Database activity", "databases", "highest"),
    ("POSTGRES_REPLICATION", "Replication", "rows", "each"),
    ("POSTGRES_REPLICATION_SLOTS", "Replication slots", "slots", "highest"),
    ("POSTGRES_WAL_ARCHIVE", "WAL archive", "rows", "each"),
    ("POSTGRES_INVALID_INDEXES", "Invalid indexes", "indexes", "top"),
)

#: How many rows ``each`` quotes before it becomes a count with its worst row.
ENGINE_FACT_EACH_LIMIT = 4
#: How much of a collector's own sentence one quoted row keeps.
ENGINE_FACT_MESSAGE_LIMIT = 150

_FACT_SEVERITY = {"CRITICAL": 4, "ERROR": 4, "WARNING": 3, "LOGGING": 2, "NO_DATA": 1}


def _fact_rank(row) -> int:
    return _FACT_SEVERITY.get(str(row.get("status") or "").upper(), 0)


def _fact_value_text(item, row) -> str:
    return " ".join(str(part) for part in (item, row.get("metric_value"), row.get("metric_unit"))
                    if part not in (None, ""))


def _fact_row_text(item, row) -> str:
    """One row in the collector's own words: its item and value, then the sentence it wrote.

    The value comes first because not every message repeats it - the buffer cache row's sentence
    is the three counters behind the ratio, and without the value the line named everything but
    the ratio.
    """
    message = " ".join(str(row.get("message") or "").split())
    if len(message) > ENGINE_FACT_MESSAGE_LIMIT:
        message = message[:ENGINE_FACT_MESSAGE_LIMIT].rstrip(" ,;") + "…"
    head = _fact_value_text(item, row)
    return f"{head} — {message}" if message else head


def build_engine_facts(code_map) -> list[dict]:
    """What Oracle and PostgreSQL collect under their own names, one line per metric.

    The fleet page's blocks are SQL Server's questions - page life expectancy, TempDB, the Agent's
    jobs - and an Oracle or PostgreSQL record answered almost none of them. Not because nothing was
    known: the process ceiling, the tablespaces, the wraparound horizon and the vacuum backlog were
    in the store, collected every few minutes, with a status and a sentence each. This reads them.

    Deliberately generic, and deliberately quoting: a row's ``message`` is what the collector's
    author decided an operator needs to see in an alert, with the numbers that decided the status
    in it. Re-deriving a nicer sentence per metric here would be a second copy of each collector's
    logic that drifts the first time one of them changes.

    Three states are kept apart, because they are three different facts:

    - the metric has **no row at all** for this server - not collected here; no line is written,
      so a SQL Server record gets none of these and an Oracle record gets no PostgreSQL ones;
    - the collector **ran and returned nothing** - for an "invalid objects" or "unusable indexes"
      metric that is the good answer, and it is said as *none found*;
    - the collector **failed** - the line says so, with the head of its error.
    """
    facts = []
    for code, label, noun, how in ENGINE_FACTS:
        every = [(item, row) for (metric, item), row in code_map.items() if metric == code]
        if not every:
            continue
        as_of = max(str(row.get("collected_at") or "") for _item, row in every)
        named = [(item, row) for item, row in every if item not in (None, "")]
        # A row that sums up the others is not one more of what is counted (health_model.without_sums).
        named = [found["pair"] for found in health_model.without_sums([
            {"code": code, "severity": health_model.severity_of(str(row.get("status") or "")), "pair": (item, row),
             "sumsUp": health_model.sums_up(item, metric_summary_items().get(code))} for item, row in named])]
        if how == "summary":
            named = [(item, row) for item, row in named
                     if str(row.get("metric_unit") or "").lower() == "summary"] or named
        if not named:
            marker = max((row for _item, row in every), key=_fact_rank)
            status = str(marker.get("status") or "").upper() or "OK"
            text = "none found" if status == "OK" else _error_summary(marker.get("message"))
            facts.append({"code": code, "label": label, "status": status, "text": text,
                          "as_of": as_of})
            continue

        status = str(max((row for _item, row in named), key=_fact_rank).get("status") or "OK").upper()
        counts: dict[str, int] = {}
        for _item, row in named:
            name = str(row.get("status") or "OK").upper()
            counts[name] = counts.get(name, 0) + 1
        not_ok = ", ".join(f"{count} {name}" for name, count in
                           sorted(counts.items(), key=lambda pair: -_FACT_SEVERITY.get(pair[0], 0))
                           if name != "OK")
        head = f"{len(named)} {noun}" + (f" ({not_ok})" if not_ok else "")

        if how == "summary":
            text = " ".join(str(named[0][1].get("message") or "").split())
        elif how == "each" and len(named) <= ENGINE_FACT_EACH_LIMIT:
            ordered = sorted(named, key=lambda pair: (-_fact_rank(pair[1]), str(pair[0])))
            text = " · ".join(_fact_row_text(item, row) for item, row in ordered)
        elif how == "top":
            ranked = sorted(named, key=lambda pair: (-_fact_rank(pair[1]),
                                                     -(as_float(pair[1].get("metric_value")) or 0)))
            text = head + " · " + " · ".join(_fact_value_text(item, row) for item, row in ranked[:3])
        else:
            sign = 1 if how == "lowest" else -1
            picked = min(named, key=lambda pair: (-_fact_rank(pair[1]),
                                                  sign * (as_float(pair[1].get("metric_value")) or 0)))
            text = head + " · " + _fact_row_text(*picked)
        facts.append({"code": code, "label": label, "status": status, "text": text, "as_of": as_of})
    return facts


def _held_port(rows: list, number: str) -> server_place.Port:
    """Who holds this TCP port, out of a host's ``SECURITY_HOST_LISTENERS`` rows."""
    container = program = ""
    for item, row in rows:
        section, _, rest = str(item or "").partition(":")
        said = parse_os_kv(row["message"])
        if rest == f"tcp:{number}" and section == "published":
            container = said.get("program", "").removeprefix("container ").strip()
        elif rest == f"tcp:{number}" and section == "owner":
            program = str(row["metric_value"] or "")
        elif section == "dynamic" and number in said.get("port", "").split():
            program = program or said.get("program", "")
    return server_place.Port(number, container, "" if program == "not read" else program)


def build_place(code_map, record: dict | None, machine: dict | None = None) -> list[list[str]]:
    """``[label, value]`` rows - a third word, ``static``, where the value is only what the inventory states - of where a server
    runs: its host's name, what the machine is, where the engine runs.

    ``machine`` maps a metric's code to the readings of another entry of the same address: a host whose databases are entries of
    their own is read under one of them alone."""
    record = record or {}

    def read(code: str) -> list:
        return latest_items_for(code_map, code) or latest_items_for((machine or {}).get(code) or {}, code)

    info = {item: row for item, row in read("OS_INFO") if item}
    facts = parse_os_kv(info["machine"]["message"]) if "machine" in info else {}
    asked = bool((record.get("cmd_access") or {}).get("enabled")) or bool(info)
    unread = server_place.UNREAD_YET if asked else server_place.UNREAD_HOST
    engine = str((one(code_map, "SQL_BUILD_SUPPORT", "container") or {}).get("metric_value") or "")
    instance = build_instance_health(code_map)
    # An engine in a container answers with the container's name, which is not the host's.
    named = "" if engine not in ("", "NONE") or record.get("container_name") else instance.get("physical_name") or instance.get("machine_name")
    rows = [["Host name", str((info.get("hostname") or {}).get("metric_value") or "")
             or (f"{named}, by the engine's own word" if named else unread)],
            ["Machine", server_place.machine_text(facts) or unread]]
    if str(record.get("db_type") or "") not in ("", "host"):
        sharing = [parse_os_kv(row["message"]).get("name", "") for item, row in read("OS_CONTAINER_INVENTORY")
                   if row["metric_value"] == "running" and parse_os_kv(row["message"]).get("network") == "host"]
        text, stated = server_place.engine_text(
            engine_says=engine, sharing=sharing, stated=str(record.get("container_name") or ""), host_read=asked,
            port=_held_port(read("SECURITY_HOST_LISTENERS"), str(record.get("port") or "")))
        rows.append(["Database runs", text, *(["static"] if stated else [])])
    return rows


def _by_machine(servers: dict) -> dict[str, dict[str, dict]]:
    """``address -> {metric code: the readings of the entry that has it}``: what one entry of a machine reads for all of them."""
    out: dict[str, dict[str, dict]] = {}
    for _sid, (ip, code_map) in sorted(servers.items()):
        if ip:
            for code in ("OS_INFO", "SECURITY_HOST_LISTENERS", "OS_CONTAINER_INVENTORY"):
                if latest_items_for(code_map, code):
                    out.setdefault(str(ip), {}).setdefault(code, code_map)
    return out


def build_server_overlay(server_id, ip, code_map, problems=None,
                         freshness=None, workload_rows=None, environment="",
                         edition_rule=None, vault=None, damaged=None, unwatched=None, policy_result=None,
                         metrics_config=None, index_items=0, db_type="", record=None, machine=None, alerts_over=None):
    # When these blocks were true. Everything below is derived from metrics, so one stamp
    # covers them all — and a server the overlay never reaches keeps its old blocks with no
    # stamp at all, which is exactly how the report tells "live" from "last known".
    #
    # health_as_of is the *newest* stamp, which is the right answer to "when was this server last
    # heard from" and the wrong answer to "is every block on this page current". metric_freshness
    # answers the second one per metric, because the newest metric otherwise hides every late one
    # behind it (see MetricStore.fetch_metric_freshness).
    stamps = [str(r.get("collected_at") or "") for r in code_map.values() if r.get("collected_at")]
    if policy_result is None:
        policy_result = build_backup_policy(code_map, server_id)
    # What the server page's verdict counts beside the metrics, by the function that page calls.
    findings = server_health.build_findings(damaged=damaged, unwatched=unwatched, backup=policy_result,
                                            metrics_config=metrics_config)
    return {
        "server_id": server_id,
        "ip": ip,
        "health_as_of": max(stamps) if stamps else "",
        "health_oldest_as_of": min(stamps) if stamps else "",
        # The verdict across every metric the collectors ran - not just the ones this report builds blocks from -
        # counted from the problem list below. This is what keeps the fleet page and the per-server detail page
        # saying the same thing about the same server.
        "metric_severity": severity_of_problems(problems or []),
        # The same grouped problem list the per-server page renders, so Priority Attention can be
        # built from what is actually wrong rather than re-derived from a hand-picked subset.
        "metric_problems": problems or [],
        # What was alerted, or peaked, and is over: no finding of now, and counted in no severity.
        "alerts_over": alerts_over or [],
        "metric_freshness": freshness or {},
        "instance_health": build_instance_health(code_map),
        "engine_facts": build_engine_facts(code_map),
        "place": build_place(code_map, record, machine),
        "database_health": build_database_health(code_map),
        "disk_health": build_disk_health(code_map),
        "backup_policy": policy_result,
        "backup_by_database": build_backup_by_database(code_map, policy_result),
        "backup_evidence": build_backup_evidence(code_map, policy_result),
        "sql_governance": build_sql_governance(code_map),
        "sql_agent_job_health": build_sql_agent_job_health(code_map),
        "backup_jobs": build_backup_jobs(code_map),
        "performance_health": build_performance_health(code_map),
        # How much work the instance did, as an interval rather than a since-boot total.
        # Built from raw rows and not from `code_map`, which holds only each metric's most
        # recent collection: a rate is two collections subtracted, so the snapshot this
        # overlay is built from cannot produce one.
        "workload": workload.build_workload(workload_rows or [], db_type=db_type),
        "index_health": build_index_health(code_map),
        "security_health": build_security_health(code_map),
        # Who can take this server's files: data-file encryption, the host's administrators, and
        # the edition held to the environment the inventory states (0.38.0).
        "protection": protection.build_protection(
            code_map, environment=environment,
            edition=str(build_instance_health(code_map).get("edition") or ""),
            edition_rule=edition_rule, vault=vault),
        "config_warnings": build_config_warnings(code_map),
        "os_health": build_os_health(code_map),
        "inventory_status": build_inventory_status(code_map, index_items=index_items),
        # The two facts the server page's verdict counts that no metric carries, built by the same functions
        # so the two pages cannot disagree: the damaged backup files inside their restore window
        # (backup_catalog_sections.damaged_breaks), each with its sentence; and whether the OS is watched.
        "damaged_backups": [{**item, "said": server_health.damaged_said(item)} for item in damaged or []],
        "os_unwatched": ({**unwatched, "said": server_health.unwatched_said(unwatched)} if unwatched else {}),
        "findings_beside_metrics": findings,
        "silenced_only": server_health.all_silenced(
            [*findings, *(item for group in problems or [] if group["code"] not in rule_table.debt_metrics(page_rules())
                          for item in group.get("items") or [])]),
    }


# --------------------------------------------------------------------------- #
# Report entry point (called by reports CLI)
# --------------------------------------------------------------------------- #
def _error_summary(message, *, limit: int = 130) -> str:
    """The readable head of a collector error.

    Driver messages run to several hundred characters of ODBC state codes and nested "failed:"
    prefixes, so this keeps the head rather than a clause: the first line of
    ``sqlserver connect to 192.0.2.250:1433 failed: SQL Server pymssql connect failed:
    (18456, ...)`` already says which host, which port and which kind of failure. The full text
    stays in the finding's ``detail``.
    """
    text = " ".join(str(message or "").split())
    if not text:
        return "collector returned no result"
    head = text.split(". ", 1)[0]
    return head if len(head) <= limit else text[:limit].rstrip() + "…"


def _give_way(code_map: dict, rules: dict) -> None:
    """A sample another metric judges in the place of (``page_rules.superseded_by``) is no finding here either: the server
    page's rule (``server_series._give_way``) on the newest rows."""
    newest: dict[str, str] = {}
    for (code, _item), row in code_map.items():
        if not _unread(row):
            newest[str(code or "")] = max(newest.get(str(code or ""), ""), str(row.get("collected_at") or ""))
    for key, row in list(code_map.items()):
        other = newest.get(rule_table.superseded_by(rules, str(key[0] or ""), str(key[1] or "")))
        if other and not _unread(row) and report_windows.gives_way(row.get("collected_at"), other, rules):
            code_map[key] = {**row, "status": "LOGGING"}


def _superseded(row: dict, code_map: dict, rules: dict) -> bool:
    """Whether a row of the problem list is a sample :func:`_give_way` has taken the judging from."""
    key = (row.get("metric_code"), row.get("metric_item"))
    return bool(rule_table.superseded_by(rules, str(key[0] or ""), str(key[1] or ""))
                and key in code_map and str(code_map[key].get("status") or "") == "LOGGING")


def _freshness_block(rows: list[dict], *, now: int, days: int, platform: str = "") -> dict:
    """Per-metric freshness for the overlay, built by the same code the server page uses."""
    from dbabrain.reports.server_report import build_freshness  # noqa: PLC0415 - same app, avoids a cycle

    return build_freshness(rows, now=now, days=days, platform=platform)


def alerts_that_are_over(samples: dict[str, list[dict]], peaks: dict[str, list[dict]], *, servers: dict, problem_rows: dict[str, list[dict]],
                         judged: dict[str, dict], records: dict[str, dict], now: int) -> dict[str, list[dict]]:
    """``{server_id: alert_history.fleet_rows}``: what each server was alerted of, or peaked at, and is over.

    ``samples`` and ``peaks`` are ``MetricStore.fetch_alert_samples`` and ``fetch_peaks``. Left out, as from the findings beside it:
    what still stands (``problem_rows``; an event is told all the same), a sample another metric judges in the place of, a backup's
    age where the policy grades it, and an alert that today's ``severity_map`` tells nobody."""
    rules, settings, (kinds, _lasting) = page_rules(), page_settings.block_settings(), server_series.metric_alerts()
    out: dict[str, list[dict]] = {}
    for sid in {*samples, *peaks}:
        code_map = servers.get(sid, ("", {}))[1]
        standing = {(str(row.get("metric_code") or ""), str(row.get("metric_item") or health_model.COLLECTOR_ITEM))
                    for row in problem_rows.get(sid, [])}
        config = (records.get(sid.lower()) or {}).get("metrics")
        held: dict[tuple[str, str], dict] = {}
        for series in samples.get(sid, []):
            code, item = str(series["metric_code"]), str(series["metric_item"])
            rule = rule_table.judged_rule(rules, code, item) or {}
            points = [[sample[0], as_float(sample[1]), sample[2] or ""] for sample in json.loads(series["samples"]) if sample[0] is not None]
            own = {epoch: level for epoch, value, _status in points
                   if "warning" in rule and (level := rule_table.severity_by_value(rule, value)) != "OK"}
            held[(code, item)] = {"code": code, "item": item, "unit": str(series["metric_unit"] or ""), "points": points, "peaks": own}
        for row in peaks.get(sid, []):
            key = (str(row["metric_code"]), str(row["metric_item"]))
            entry = held.setdefault(key, {"code": key[0], "item": key[1], "unit": str(row["metric_unit"] or ""), "points": [], "peaks": {}})
            at = int(as_epoch(row["collected_at"]) or 0)
            entry["points"].append([at, as_float(row["metric_value"]), "OK"])
            entry["peaks"][at] = row["level"]
        rows = []
        for (code, item), entry in held.items():
            entry["points"].sort(key=lambda point: point[0])
            kind = alert_history.kind_of(code, item, kinds, rules)
            # Counted over the time it is shown: *5 times* of a list that says today is not three days' five.
            since = now - alert_history.shown_seconds("fleet", code, kind, settings)
            alerts = [alert for alert in server_health.alerts_of(entry) if alert[0] >= since]
            other = rule_table.superseded_by(rules, code, item)
            if (not alerts or (other and any(key[0] == other and not _unread(row) for key, row in code_map.items()))
                    or backup_policy.rule_of_row(judged.get(sid), code, item) is not None
                    or health_model.severity_of(severity_map.alert_level(config, code, item, max(
                        (alert[2] for alert in alerts), key=health_model.SEVERITY_RANK.__getitem__))) == "OK"):
                continue
            rows.append({"code": code, "label": server_series.metric_label(code), "item": "no answer" if item == health_model.COLLECTOR_ITEM else item,
                         **alert_history.incident(alerts, kind=kind, unit=entry["unit"], once=alert_history.told_again(item, entry["unit"]),
                                                  standing=(code, item) in standing,
                                                  lowest_is_worst=bool((rule_table.judged_rule(rules, code, item) or {}).get("lowest_is_worst")))})
        found = alert_history.fleet_rows(rows, now=now, settings=settings)
        if found:
            out[sid] = found
    return out


def build_metric_problems(rows: list[dict], *, now: int | None = None, platform: object = "",
                          db_type: object = "", metrics_config: dict | None = None) -> list[dict]:
    """The grouped problem list for one server, from the store's current-snapshot rows.

    Same shape, same severities and same actions as the per-server page's ``problems`` — see
    :func:`dbabrain.lib.health_model.group_findings`. The fleet page renders this instead of
    re-deriving findings from a hand-picked subset of signals, which is what left 42 current
    blocked sessions and a 95 ms latency finding with no Priority Attention card of their own.

    ``metrics_config``: the server's ``db_instances.json`` ``metrics`` - each finding whose alert its severity_map
    lowers carries ``silencedTo``, as on the server page (``server_health.mark_silenced``).
    """
    from dbabrain.reports.server_report import metric_action_for, metric_label  # noqa: PLC0415 - same app, avoids a cycle

    now = now if now is not None else int(
        datetime.datetime.now(datetime.timezone.utc).timestamp())
    findings = []
    for row in rows:
        code = str(row.get("metric_code") or "")
        value = as_float(row.get("metric_value"))
        text = str(row.get("metric_value") or "")
        unit = str(row.get("metric_unit") or "")
        item = str(row.get("metric_item") or health_model.COLLECTOR_ITEM)
        unread = _unread(row)
        findings.append({
            "code": code,
            "label": metric_label(code),
            "item": item,
            # A collector-failure row has no value and no item — its message is the whole
            # finding, so it becomes the value. Without this the card read
            # "__collector__ · —", which names the problem's shape and not the problem.
            "value": (_error_summary(row.get("message")) if item == health_model.COLLECTOR_ITEM and not text
                      else (f"{text} {unit}".strip() if text else "—")),
            "severity": (health_model.severity_of(str(row.get("status") or "")) if unread else health_model.current_severity(
                code=code, item=item, status=row.get("status"), value=value, rules=page_rules())),
            "unread": unread,
            "sumsUp": health_model.sums_up(item, metric_summary_items().get(code)),
            "message": str(row.get("message") or ""),
            "lastText": text,
            "silencedTo": (health_model.silenced_to(row.get("status"), severity_map.alert_level(
                metrics_config, code, row.get("metric_item") or None, row.get("status"))) if metrics_config else ""),
            # Worded for THIS server's operating system and engine, and saying whom it is for: the
            # fleet page merges one metric across servers, and a Windows host and a Linux one read
            # different sentences (it was the code's one sentence for every platform).
            **dict(zip(("action", "actionFor"), metric_action_for(code, platform=platform, db_type=db_type))),
            "collectedAt": str(row.get("collected_at") or ""),
        })
    return health_model.group_findings(findings, now=now)


def _unread(row: dict) -> bool:
    return health_model.is_unread(status=row.get("status"), item=row.get("metric_item"), value=row.get("metric_value"),
                                  error_type=row.get("error_type"))


def _windowed(server_id: str, row: dict, history: dict) -> dict:
    """``row`` judged on its window of stored rows, when it is one a page judges so - and was read at all."""
    code, item = str(row.get("metric_code") or ""), str(row.get("metric_item") or "")
    rules = page_rules()
    if _unread(row) or not report_windows.is_judged(code, item, rules):
        return row
    return report_windows.rejudged_row(
        row, report_windows.history_for(history, server_id, code, item, rules), rules)


def _os_family(code_map: dict) -> str:
    """``Windows`` / ``Linux`` as the OS collector read it on the host (``OS_INFO``'s ``os_family``); ``""``
    when no such row is there - the inventory's stated platform is then the caller's next word."""
    for item, row in latest_items_for(code_map, "OS_INFO"):
        if item == "os_name":
            return str(parse_os_kv(row["message"]).get("os_family") or "")
    return ""


def _engines() -> dict[str, tuple[str, str]]:
    """``server_id -> (db_type, platform)`` as the inventory states them; ``{}`` when there is none to read."""
    try:
        return {str(server.get("server_id") or ""): (str(database.get("db_type") or ""),
                                                     str(server.get("platform") or database.get("platform") or ""))
                for server in data_sources.load_inventory()
                for database in (server.get("databases") or [])[:1] if isinstance(database, dict)}
    except Exception:  # noqa: BLE001 - a page without it still says what was read, in the general words.
        return {}


def _environments() -> dict[str, str]:
    """``server_id -> environment`` as the inventory states it; ``{}`` when there is none to read."""
    try:
        return {str(server.get("server_id") or ""): str(database.get("environment") or "")
                for server in data_sources.load_inventory()
                for database in (server.get("databases") or [])[:1] if isinstance(database, dict)}
    except Exception:  # noqa: BLE001 - a page without the environment still says what was read.
        return {}


def _edition_rule() -> dict:
    """``SECURITY_DATA_ENCRYPTION``'s ``report_policy.edition_rule`` - the estate's, not the code's."""
    try:
        for item in data_sources.load_metric_definition_records():
            if str(item.get("metric_code") or "").upper() == protection.ENCRYPTION_CODE:
                rule = (item.get("report_policy") or {}).get("edition_rule")
                return rule if isinstance(rule, dict) else {}
    except Exception:  # noqa: BLE001 - no rule read is no edition finding, never a failed page.
        pass
    return {}


def _vault_thumbprints(store_source) -> dict[str, set[str]] | None:
    """``server_id -> thumbprints`` (lower case) the certificate vault holds; ``None`` when it could
    not be read - then no row on a page claims anything about the vault."""
    from dbabrain.db.certificate_vault import CertificateVault  # noqa: PLC0415 - only this block reads it

    try:
        held: dict[str, set[str]] = {}
        for row in CertificateVault(store_source).listing():
            held.setdefault(str(row.get("server_id") or ""), set()).add(str(row.get("thumbprint") or "").lower())
        return held
    except Exception:  # noqa: BLE001 - a store without the vault's table, or one not reachable.
        return None


def _damaged_by_server(store_source, *, now: int) -> dict[str, list[dict]]:
    """``server_id -> damaged_breaks`` for every server with a damaged backup file: the catalog read once, each such
    server's files and retention after. A read that fails stops the page: it answered ``{}``, and the page then said
    of every server that none of its backups is damaged."""
    from dbabrain.db.backup_catalog import BackupCatalogStore  # noqa: PLC0415 - only this block reads it

    catalog = BackupCatalogStore(store_source)
    by_server: dict[str, list[dict]] = {}
    for row in catalog.damaged_files():
        by_server.setdefault(str(row["server_id"]), []).append(row)
    return {sid: backup_catalog_sections.load_damaged(catalog, rows, retention=catalog.retention_by_entry(
                server_id=sid), now=now) for sid, rows in by_server.items()}


def _records_by_server() -> dict[str, dict]:
    """``server_id (lower case) -> its db_instances.json record``, today's; ``{}`` when it cannot be read."""
    try:
        return {str(item.get("server_id") or "").lower(): item for item in data_sources.load_db_instances()
                if isinstance(item, dict)}
    except Exception:  # noqa: BLE001 - a page without the switches still says what was read.
        return {}


def _unwatched_by_server(records: dict[str, dict]) -> dict[str, dict]:
    """``server_id (lower case) -> server_health.os_unwatched`` from today's records."""
    out = {}
    for record in records.values():
        state = server_health.os_unwatched(server_health.collection_state(record),
                                           os_collector=target_flags.OS_COLLECTOR_TYPE)
        if state:
            out[str(record.get("server_id") or "").lower()] = state
    return out


def build_inventory_health(*, sqlite_path, config=None, output_dir=None, days=2,
                           date=None, logger=None, environments=None) -> dict:
    rows = load_metrics(sqlite_path, int(days))
    servers = index_by_server(rows)
    store = MetricStore(sqlite_path)
    index_items = {str(row["server_id"]): int(row["held"]) for row in
                   store.fetch_newest_readings(codes=[INDEX_USAGE_CODE], days=int(days), count_items=True)}
    environments = environments if environments is not None else _environments()
    engines = _engines()
    edition_rule = _edition_rule()
    vault = _vault_thumbprints(sqlite_path)
    # Fetched apart from `rows` on purpose. `index_by_server` reduces every metric to its newest
    # collection, which is right for a current-state overlay and is exactly what a rate cannot be
    # computed from — so these rows are read whole, and capped at their own window so the fleet
    # page's `days` cannot decide how much history of a 15-minute metric gets loaded.
    rules, settings = page_rules(), page_settings.load(sqlite_path)
    workload_rows: dict[str, list[dict]] = {}
    for row in store.fetch_health_metrics(codes=workload.WORKLOAD_CODES, days=settings.period("server_metrics", "workload") / 86400):
        workload_rows.setdefault(str(row.get("server_id") or row.get("ip") or ""), []).append(row)
    problem_rows = store.fetch_current_problems(days=int(days), judged_codes=rule_table.graded_codes(rules))
    # Disk latency, page life expectancy, CPU, the disk queue and the wait sample are judged here
    # on the graded window of their stored rows (page_rules), as the server page judges them - not on the newest
    # row, which for disk latency is the average since the engine started and for the others one
    # sample (dbabrain.lib.report_windows). Both places a newest row is read from are rewritten:
    # the snapshot the overlay's columns come from, and the problem list.
    window_history = report_windows.history_by_item(store.fetch_health_metrics(
        codes=report_windows.history_codes(rules), days=rule_table.widest_seconds(rules) / 86400), rules)
    for sid, (_ip, code_map) in servers.items():
        for key, row in list(code_map.items()):
            if report_windows.is_judged(str(key[0] or ""), str(key[1] or ""), rules):
                code_map[key] = _windowed(sid, row, window_history)
        _give_way(code_map, rules)
    problem_rows = {sid: [_windowed(sid, row, window_history) for row in rows
                          if not _superseded(row, servers.get(sid, ("", {}))[1], rules)]
                    for sid, rows in problem_rows.items()}
    # The store's problem query keeps only rows that were not OK when collected. A CPU whose
    # newest sample was fine and whose hour was not is a finding the hour makes, so the judged
    # snapshot rows join the list (the report-judged codes are in it already, whatever their status).
    for sid, (_ip, code_map) in servers.items():
        listed = {(row.get("metric_code"), row.get("metric_item")) for row in problem_rows.get(sid, [])}
        extra = [row for key, row in code_map.items()
                 if report_windows.is_held(str(key[0] or ""), str(key[1] or ""), rules)
                 and (row.get("metric_code"), row.get("metric_item")) not in listed
                 and health_model.severity_of(str(row.get("status") or "")) != "OK"]
        if extra:
            problem_rows.setdefault(sid, []).extend(extra)
    freshness_rows = store.fetch_metric_freshness(days=int(days))
    now = int(datetime.datetime.now(datetime.timezone.utc).timestamp())
    damaged = _damaged_by_server(sqlite_path, now=now)
    records = _records_by_server()
    unwatched = _unwatched_by_server(records)
    judged = {sid: build_backup_policy(code_map, sid) for sid, (_ip, code_map) in servers.items()}
    problem_rows = {sid: leave_to_the_policy(problem_rows.get(sid, []), result) for sid, result in judged.items()}
    # What came and went: the list above reads each metric's newest collection, and an alert that is over is in none of them.
    back = alert_history.longest_shown("fleet", settings)
    over = alerts_that_are_over(
        store.fetch_alert_samples(seconds=back, judged_codes=[metric["code"] for metric in rules["judged_metrics"] if "warning" in metric]),
        store.fetch_peaks(seconds=back, codes=server_series.metric_alerts()[1]),
        servers=servers, problem_rows=problem_rows, judged=judged, records=records, now=now)
    machines = _by_machine(servers)
    overlay_servers = [
        build_server_overlay(
            sid, ip, code_map,
            problems=build_metric_problems(
                problem_rows.get(sid, []), now=now,
                # The OS as the collector read it on the host, else the inventory's stated platform.
                platform=_os_family(code_map) or engines.get(sid, ("", ""))[1],
                db_type=engines.get(sid, ("", ""))[0],
                metrics_config=(records.get(sid.lower()) or {}).get("metrics")),
            freshness=_freshness_block(freshness_rows.get(sid, []), now=now, days=int(days),
                                       platform=_os_family(code_map) or engines.get(sid, ("", ""))[1]),
            db_type=engines.get(sid, ("", ""))[0],
            workload_rows=workload_rows.get(sid, []),
            environment=environments.get(sid, ""),
            edition_rule=edition_rule,
            vault=None if vault is None else vault.get(sid, set()),
            damaged=damaged.get(sid, []),
            unwatched=unwatched.get(sid.lower(), {}),
            policy_result=judged[sid],
            metrics_config=(records.get(sid.lower()) or {}).get("metrics"),
            index_items=index_items.get(sid, 0),
            record=records.get(sid.lower()),
            machine=machines.get(str(ip)),
            alerts_over=over.get(sid),
        )
        for sid, (ip, code_map) in sorted(servers.items())
    ]

    stamp = date or file_stamp()
    out_dir = Path(output_dir) if output_dir else (config.runtime_dir if config else Path("."))
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{stamp}_database-inventory.json"

    overlay = {
        "generated_at": format_display(),
        "source": "dbabrain metrics",
        "days_window": int(days),
        "servers": overlay_servers,
    }
    atomic_write_text(out_path, json.dumps(overlay, ensure_ascii=False, indent=2))
    return {
        "status": "SUCCESS",
        "file": str(out_path),
        "file_name": out_path.name,
        "servers": len(overlay_servers),
        "metric_rows": len(rows),
        "days_window": int(days),
    }
