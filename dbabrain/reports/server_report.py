"""Server metric history: one page for the fleet, answering "is this server healthy?".

The fleet inventory report answers "which server is in trouble". This answers the next question
— "what is wrong with this one, and is it getting worse" — from ``metric_results``.

A wall of charts does not answer that. A DBA opening this page has to know, in seconds: is it
healthy, what is broken now, what needs doing, and is it improving. So the page leads with a
verdict (health summary), then the current state of each health area with its threshold, then
the problems in severity order with an action, then a timeline of when things started and
cleared — and only then the charts, with the ones that matter open and the rest folded away.

Two rules the analysis follows, because breaking either produces a confident lie:

* **Status comes from the collector**, which computed it against the thresholds in its own SQL.
  The report never re-decides that a WARNING is really fine.
* Except where no collector judges: PAGE_LIFE_EXPECTANCY returns 'OK' on every branch (it is
  logging-only). Its area is classified here instead, and the threshold shown says so, so nobody
  reads a report threshold as an alerting one. Disk latency was the other until 2.7; the
  interval metrics grade it, and the page shows their verdict.

**One page, not one page per server.** Stamping a page per server per run cost 6.5 MB every
run (18 servers, the ERP host alone 706 KB): at one inventory run every two hours that is
~2.3 GB a month of near-duplicate HTML. So the page (``server-metrics.html``) and the series
files (``server-metrics_<slug>.json``) have stable names and are overwritten each run, and the
page fetches only the series of the server being looked at.

Charts are hand-drawn SVG — the worker has no internet, so no chart library can be fetched.
"""

from __future__ import annotations
from dbabrain.lib.coerce import as_float
import datetime
import json
from dbabrain.lib.html_json import json_for_html
from dbabrain.lib.json_io import atomic_write_text
import math
import re
from pathlib import Path
from dbabrain.lib import data_sources
from dbabrain.lib import report_archive
from dbabrain.lib import backup_policy, capacity_forecast, refusals
from dbabrain.lib import engine_sections, health_model, interval_rates, server_tables as table_rules
from dbabrain.lib.store_reads import CHANGE_UNIT
from dbabrain.db.backend import one_connection
from dbabrain.db.metric_store import MetricStore
from dbabrain.db.metric_store import _parse_as_of as metric_store_as_of
from dbabrain.reports import backup_catalog_sections, page_settings, refused, restores_table
from dbabrain.reports import inventory_health
from dbabrain.reports import workload as workload_block
from dbabrain.reports import workload_attribution
from dbabrain.reports.page_texts import page_rules
from dbabrain.lib.paths import DEFAULT_DATA_DIR
from dbabrain.lib import page_banner, page_kit, page_source, report_blocks, restart_block
from dbabrain.lib import target_flags
from dbabrain.db import report_declaration, report_head, restart_notice
from dbabrain.lib.timezone import format_offset, offset_minutes
from dbabrain.lib.time_window import window_of
from dbabrain.reports.server_series import (  # noqa: F401 - re-exported: every name kept its address
    CRITICAL_STATUSES,
    METRIC_DEFINITIONS,
    metric_labels,
    QUERY_STORE_CODE,
    SEVERITY_RANK,
    WARNING_STATUSES,
    _SPARSE_ITEM_CODES,
    _cadence,
    _catalog_entries,
    _database_size_rows,
    _downsample,
    _epoch,
    _int_or_none,
    _int_or_zero,
    _is_low_cadence,
    _is_percent_unit,
    _message_kv,
    _metric_item_limit,
    _nice_ceiling,
    _series_capacity,
    _series_scale,
    _worst_items,
    build_freshness,
    load_alert_history,
    load_fleet_series,
    load_server_series,
    metric_alerts,
    open_series,
    metric_catalog,
    metric_intervals,
    metric_label,
    severity_of,
    sparse_item_metric_codes,
)
from dbabrain.reports.server_health import (  # noqa: F401 - re-exported: every name kept its address
    _age_hint,
    _backup_area_state,
    _selector_matches,
    _value_text,
    area_members,
    build_areas,
    build_findings,
    collection_state,
    build_health,
    build_problems,
    build_timeline,
    health_areas,
    metric_action,
    metric_action_for,
    leave_to_the_policy,
    mark_silenced,
    metric_actions,
    os_unwatched,
    series_downgraded,
    series_severity,
)
from dbabrain.reports.server_sections import (  # noqa: F401 - re-exported: every name kept its address
    CAPACITY_CODE,
    FORECAST_CODE,
    DATABASE_SECTION_CODES,
    DATABASE_USERS_CODE,
    JOB_INVENTORY_CODE,
    LINKED_SERVER_CODE,
    OS_VOLUME_CODE,
    QUERY_STORE_ISSUES_CODE,
    SERVER_PRINCIPALS_CODE,
    VOLUME_SECTION_CODES,
    _HIGH_DATABASE_ROLES,
    _HIGH_SERVER_ROLES,
    _JOB_FIELDS,
    _LINKED_FAILURE_FIX,
    _LINKED_VERDICTS,
    _NOT_A_VOLUME,
    _QS_NUMBERS,
    _bracket_list,
    _job_fields,
    _pipe_fields,
    _query_store_finding,
    _volume_from_engine_row,
    _volume_from_os_row,
    _volume_key,
    build_access,
    build_capacity,
    build_databases,
    build_jobs,
    build_linked_servers,
    build_query_store,
    build_query_store_findings,
    build_server_detail,
    build_volumes,
)
from dbabrain.reports.server_files import FILE_INVENTORY_CODE, build_files
from dbabrain.reports.server_tables import build_tables, server_tables
from dbabrain.reports.server_oracle import (  # noqa: F401 - re-exported: every name kept its address
    DATAFILE_CODE,
    ORACLE_BUFFER_CACHE_CODE,
    ORACLE_EXTENT_LIMIT_CODE,
    ORACLE_INDEX_UNUSABLE_CODE,
    ORACLE_INSTANCE_CODES,
    ORACLE_INVALID_OBJECTS_CODE,
    ORACLE_LIBRARY_CACHE_CODE,
    ORACLE_OBJECT_CODES,
    ORACLE_POOL_CODE,
    ORACLE_PROCESS_LIMIT_CODE,
    ORACLE_REDO_CODE,
    ORACLE_ROLLBACK_CODE,
    ORACLE_SECTION_CODES,
    ORACLE_TOP_DISK_SQL_CODE,
    ORACLE_TOP_GETS_SQL_CODE,
    ORACLE_TOP_SEGMENT_CODE,
    ORACLE_TOP_SQL_CODES,
    TABLESPACE_CODE,
    TABLESPACE_SECTION_CODES,
    TEMP_SPACE_CODE,
    _ORACLE_REDO_ITEMS,
    _datafiles_by_tablespace,
    _item_of,
    _leading_float,
    _rows_of,
    _tail_field,
    _temp_usage_by_tablespace,
    build_oracle_instance,
    build_oracle_objects,
    build_oracle_redo,
    build_oracle_top_sql,
    build_tablespaces,
)
from dbabrain.reports.server_latency import (  # noqa: F401 - re-exported: every name kept its address
    LATENCY_CODES,
    PROBE_CODE,
    ORACLE_WAIT_HISTOGRAM_CODE,
    POSTGRES_STATEMENT_TOTALS_CODE,
    QUERY_LATENCY_PERCENTILES_CODE,
    build_latency,
)
from dbabrain.reports.server_diagnostics import (  # noqa: F401 - re-exported: every name kept its address
    DIAGNOSTICS_CODES,
    build_diagnostics,
)



TEMPLATE_HTML = Path(__file__).resolve().parent / "templates" / "server_report.html"
#: The backup catalog's file table, shared with the fleet page (backup_restore_report).
BACKUP_FILES_JS = TEMPLATE_HTML.parent / "backup_files.js"


PAGE_NAME = "server-metrics.html"


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-") or "server"


def series_file_name(server_id: str) -> str:
    return f"server-metrics_{_slug(server_id)}.json"


def page_href(server_id: str) -> str:
    return f"{PAGE_NAME}?server={_slug(server_id)}"


_REFERENCE = re.compile(r"reference [^(]*\(([^)]+)\)")
_UNCERTAINTY = re.compile(r"\(\+/- ([0-9.]+) s")


def build_clock(series: list[dict]) -> dict:
    """The server's clock in one line (it was two charts folded under the detailed metrics, seen only by
    opening them): the newest INSTANCE_CLOCK offset against the reference and its zone, and OS_TIME_SYNC,
    each with the collector's own status and words. Empty when neither is collected here - no line, rather
    than a line saying nothing."""
    def newest(code: str, item: str) -> dict | None:
        found = [s for s in series if s.get("code") == code and (not item or s.get("item") == item)]
        return max(found, key=lambda s: s.get("lastAt") or 0) if found else None

    offset = newest("INSTANCE_CLOCK", "clock_offset")
    zone = newest("INSTANCE_CLOCK", "time_zone") or newest("OS_CLOCK", "time_zone")
    sync = newest("OS_TIME_SYNC", "time_sync")
    steps = newest("OS_TIME_SYNC", "clock_steps")
    # The same clock read by the host's OS (OS_CLOCK), beside SQL's.
    os_offset = newest("OS_CLOCK", "clock_offset")
    if not (offset or zone or sync or os_offset):
        return {}
    clock: dict = {}
    if offset:
        message = offset.get("message") or ""
        reference = _REFERENCE.search(message)
        within = _UNCERTAINTY.search(message)
        clock.update(offset=offset.get("last"), offsetStatus=offset.get("status") or "", offsetMessage=message,
                     offsetAt=offset.get("lastAt"), reference=reference.group(1) if reference else "",
                     uncertainty=float(within.group(1)) if within else None)
    if os_offset:
        message = os_offset.get("message") or ""
        within = _UNCERTAINTY.search(message)
        clock.update(osOffset=os_offset.get("last"), osOffsetStatus=os_offset.get("status") or "",
                     osOffsetMessage=message, osUncertainty=float(within.group(1)) if within else None)
        clock.setdefault("offsetAt", os_offset.get("lastAt"))
        if "reference" not in clock:
            reference = _REFERENCE.search(message)
            clock["reference"] = reference.group(1) if reference else ""
    if zone:
        clock.update(zone=zone.get("last"), zoneStatus=zone.get("status") or "", zoneMessage=zone.get("message") or "")
    if sync:
        clock.update(sync=sync.get("lastText") or "", syncStatus=sync.get("status") or "",
                     syncMessage=sync.get("message") or "", syncAt=sync.get("lastAt"))
    if steps:
        # What the time service wrote down of the last day: a clock that is set back and right again within minutes is met by few hourly reads.
        said = _message_kv(steps.get("message"))
        clock.update(steps=int(said.get("clock_steps") or 0) + int(said.get("jumps") or 0), stepLargest=steps.get("last"), stepAt=said.get("at") or "",
                     stepMessage=steps.get("message") or "")
    return clock


def build_payload(series: list[dict], omitted: list[dict], *, now: int | None = None, history: list[dict] | None = None,
                  backup: dict | None = None, freshness: dict | None = None,
                  linked_rows: list[dict] | None = None,
                  capacity_rows: list[dict] | None = None, server_id: str = "",
                  access_rows: list[dict] | None = None,
                  file_rows: list[dict] | None = None,
                  table_rows: list[dict] | None = None,
                  table_change_rows: list[dict] | None = None,
                  query_store_rows: list[dict] | None = None,
                  query_store_issue_rows: list[dict] | None = None,
                  job_rows: list[dict] | None = None,
                  tablespace_rows: list[dict] | None = None,
                  volume_rows: list[dict] | None = None,
                  oracle_rows: list[dict] | None = None,
                  workload_rows: list[dict] | None = None,
                  database_code_map: dict | None = None,
                  latency_rows: list[dict] | None = None,
                  probe_rows: list[dict] | None = None,
                  diagnostics_rows: list[dict] | None = None,
                  server_detail: dict | None = None,
                  backup_file_rows: list[dict] | None = None, backup_files_counted: dict | None = None,
                  retention_rows: list[dict] | None = None,
                  restore_file_rows: list[dict] | None = None,
                  backup_repository: dict[int, dict] | None = None,
                  backup_chains: dict[int, dict] | None = None,
                  backup_signatures: dict | None = None,
                  backup_open_steps: list[dict] | None = None,
                  restore_runs: list[dict] | None = None,
                  collection: dict | None = None,
                  damaged: list[dict] | None = None,
                  metrics_config: dict | None = None,
                  refused_block: dict | None = None,
                  platform: str = "", db_type: str = "") -> dict:
    """Everything the page renders for one server.

    ``backup`` and ``freshness`` are computed from the raw store rows rather than from ``series``
    (see :func:`load_server_context`): both need rows the chart pipeline deliberately drops — the
    per-database backup evidence is not a time series, and a metric that produced no rows at all
    has no series to be late.

    ``damaged``: the catalog's damaged files of this server still inside their restore window
    (``backup_catalog_sections.damaged_breaks``); with ``collection`` they are the facts the verdict counts that no
    metric carries (``build_findings``). ``history``: the items that had an alert in the window, every sample of them
    (``server_series.load_alert_history``) - ``series`` holds the points the charts draw. ``metrics_config``: the server's ``db_instances.json`` ``metrics``, whose
    ``severity_map`` says which of the policy's databases nobody is told of.
    """
    now = now if now is not None else int(datetime.datetime.now(datetime.timezone.utc).timestamp())
    unwatched = os_unwatched(collection, os_collector=target_flags.OS_COLLECTOR_TYPE)
    # What to do is worded for this server's operating system and engine (metric_action_for).
    # A backup's age is the policy's to grade, and the verdict counts it from there (build_findings).
    problems = build_problems([entry for entry in series if not entry.get("byPolicy")], now=now, platform=platform,
                              db_type=db_type)
    # Worst first inside every group: with 23 database files a "disk latency" section is 23
    # charts, and the one at 94 ms must not be the twentieth one down the page.
    def worst_first(entry):
        if entry.get("tier") == "database_size":
            kind = 0 if entry["code"] == "DATABASE_DATA_SIZE" else 1
            return (-SEVERITY_RANK[series_severity(entry)], 1, entry["item"].casefold(), kind)
        return (-SEVERITY_RANK[series_severity(entry)], 0, entry["label"], entry["item"])

    # An alert of a metric that is a list is in the problems and in the list's own table (server_series ``listed``).
    drawn = [entry for entry in series if not entry.get("listed")]
    charts = sorted((entry for entry in drawn if not entry["static"]), key=worst_first)
    # Linked servers get their own table, so they are kept out of the generic status chips: a
    # chip saying "PRODSRV: REACHABLE" beside a table row that says REACHABLE / KEEP / 14
    # procedures is the same fact twice, and the chip is the useless half.
    # So are the metrics whose list is a table of its own, whole (reports_config.json server_tables).
    listed = {LINKED_SERVER_CODE, *table_rules.listed_codes(server_tables())}
    cards = sorted((entry for entry in drawn if entry["static"] and entry["code"] not in listed), key=worst_first)
    # The severity each one is coloured by is decided here, once: the page grades nothing itself.
    charts, cards = ([{**entry, "severity": series_severity(entry)} for entry in group] for group in (charts, cards))
    workload = workload_block.build_workload(workload_rows or [], db_type=db_type)
    return {
        "health": build_health(series, problems, now=now, freshness=freshness,
                               findings=build_findings(damaged=damaged, unwatched=unwatched, backup=backup,
                                                       metrics_config=metrics_config)),
        "areas": build_areas(series, backup=backup, freshness=freshness, workload=workload,
                             db_type=db_type, platform=platform, damaged=damaged, unwatched=unwatched),
        "problems": problems,
        "clock": build_clock(series),
        "timeline": build_timeline(history or [], now=now, standing=frozenset(
            (entry["code"], entry["item"]) for entry in series if series_severity(entry) in ("CRITICAL", "WARNING"))),
        "cards": cards,
        # The colour limits of the figures the page draws itself (page_rules.meters).
        "meters": page_rules()["meters"],
        "linkedServers": build_linked_servers(linked_rows or []),
        "capacity": build_capacity(capacity_rows or []),
        "volumes": build_volumes(volume_rows or []),
        "access": build_access(access_rows or []),
        "files": build_files(file_rows or []),
        # What a server has, each list whole: which metrics have one is reports_config.json server_tables.
        "tables": build_tables(table_rows or [], table_change_rows or []),
        "queryStore": build_query_store(query_store_rows or []),
        "queryStoreFindings": build_query_store_findings(query_store_issue_rows or []),
        # Everything the inventory says about this server - the instance's build and edition, the
        # configuration, the host, security, findings - built by the caller from the inventory's
        # own record (server_sections.build_server_detail). Never less than the inventory.
        "serverDetail": server_detail or {},
        # Whether this server is collected at all: see collection_state.
        "collection": collection or {},
        # The backup catalog, file by file, in ONE section (0.34.0: backup and restore need not be
        # two reports): what each backup wrote and every restore or copy that used it - newest first,
        # filterable on the page by file type and by whether it was used for a restore. With each
        # entry's retention and point-in-time reach, read from the catalog.
        "backupFiles": {**backup_catalog_sections.build_files(backup_file_rows or [], restore_file_rows or [],
                                                              server_id=server_id, repository=backup_repository,
                                                              chains=backup_chains, signatures=backup_signatures,
                                                              counted=backup_files_counted),
                        "retention": backup_catalog_sections.build_retention(retention_rows or []),
                        # Its backups' steps that failed and wait for the next backup of their kind.
                        "openSteps": backup_catalog_sections.build_open_steps(backup_open_steps or [])},
        # The restores of or onto this server, each with the files it applied in order (0.39.0): the
        # fleet page's own Restores table (restores_table), carried as HTML so it is drawn once.
        "restores": restores_table.for_server(restore_runs or []),
        "databases": _per_engine(build_databases(database_code_map or {}, backup),
                                 database_code_map or {}, freshness),
        "tablespaces": build_tablespaces(tablespace_rows or []),
        # Four Oracle sections. Each renders nothing when its metrics produced no rows, which is
        # how a SQL Server or PostgreSQL page stays exactly as it was without the builder being
        # told which engine it is looking at.
        "oracleInstance": build_oracle_instance(oracle_rows or []),
        "oracleObjects": build_oracle_objects(oracle_rows or []),
        "oracleRedo": build_oracle_redo(oracle_rows or []),
        "oracleTopSql": build_oracle_top_sql(oracle_rows or []),
        # How much work the instance did, from cumulative counters differenced across two
        # collections. Built from the raw store rows, not from `series`: an interval needs
        # two samples of the same counter, and the chart pipeline reduces each metric to
        # one point per item per collection with the message — the baseline marker — gone.
        "workload": workload,
        # Which database wrote the log and which statements did the work, over the same windows.
        # From the same rows: the fetch below carries both code lists, and each builder reads its
        # own codes and ignores the rest.
        "attribution": workload_attribution.build_attribution(workload_rows or [],
                                                              workload=workload),
        # Latency percentiles across Query Store intervals, Oracle wait event histograms,
        # and PostgreSQL statement totals.
        "latency": build_latency(latency_rows or [], probe_rows=probe_rows or []),
        # Operational diagnostics across error logs, ADR incidents, memory dumps, server logs,
        # and suspect pages corruption.
        "diagnostics": build_diagnostics(diagnostics_rows or []),
        "jobs": build_jobs(job_rows or []),
        # Who tried to get in and did not, over weeks: one attempt counted once however many reads saw it (reports/refused.py).
        "refused": refused_block or {},
        "series": charts,
        "omitted": [entry for entry in omitted if entry.get("code") not in listed],
        "backup": backup or {},
        "freshness": freshness or {},
    }


def _per_engine(databases: dict, code_map: dict, freshness: dict | None) -> dict:
    """The Databases table, told what this engine has and has not.

    The table is SQL Server's shape. On Oracle and PostgreSQL its Last CHECKDB column read *never*
    in red and the header counted every database as never checked - for an engine that has no
    CHECKDB. Which metrics fit a target is the catalogue's word, carried in the freshness block;
    where DATABASE_CHECKDB is not among them the column says n/a. And PostgreSQL's log is one WAL
    for the cluster, not a file per database: its files and size go on the table's header line,
    from LOG_FILE_SPACE's ``pg_wal`` row.
    """
    summary = databases.get("summary") or {}
    if freshness is not None:
        fits = ({row.get("code") for row in freshness.get("metrics", [])}
                | {row.get("code") for row in freshness.get("notCollected", [])})
        if fits and "DATABASE_CHECKDB" not in fits:
            for row in databases.get("databases") or []:
                row["checkdb"] = None
            summary["neverCheckdb"] = 0
            summary["checkdbApplies"] = False
    wal = code_map.get(("LOG_FILE_SPACE", "pg_wal"))
    if wal:
        fields = interval_rates.message_fields(wal.get("message"))
        summary["wal"] = {"files": as_float(fields.get("wal_files")),
                          "sizeMB": as_float(fields.get("wal_size_mb")),
                          "maxWalSizeMB": as_float(fields.get("max_wal_size_mb")),
                          "status": str(wal.get("status") or "")}
    return databases


def render_page(*, servers: list[dict], snapshot_date: str, stamp: str,
                days: int, report_dir=None) -> str:
    """The shared page. It carries only the server index; the series are fetched per server."""
    html, own = page_source.read(TEMPLATE_HTML), report_declaration.page_blocks()
    replacements = {
        "__SNAPSHOT_DATE__": snapshot_date,
        "__WINDOW_DAYS__": str(int(days)),
        "__STAMP__": stamp,
        # The page renders every time itself, in JS, so it needs the clock as a value rather than
        # a rendered string. Baked in at build time and not read from the browser: a report is a
        # file that gets shared, and it must say the same hour to everyone who opens it.
        "__UTC_OFFSET_MINUTES__": str(offset_minutes()),
        "__UTC_OFFSET_LABEL__": format_offset(offset_minutes()),
        "__BANNER_CSS__": page_banner.CSS + restart_block.CSS,
        "__BACKUP_FILES_JS__": page_source.read(BACKUP_FILES_JS),
        # snapshot_date is the day the numbers are for, which is what a page rebuilt
        # for a past day must say - never today.
        # The head used to name three pages and never the index reports - so an estate could
        # publish one per server every night with nothing linking to any of them. `report_dir` is
        # optional: without one there is nothing to filter against, and the three stable siblings
        # are offered exactly as before.
        "__PAGE_BANNER__": report_head.head(
            "server-metrics.html", snapshot_at=snapshot_date,
            held=None if report_dir is None else lambda name: (Path(report_dir) / name).exists()),
        "__SERVERS__": json_for_html(servers, separators=(",", ":")),
        "__BLOCKS__": json_for_html(list(report_blocks.codes("server_metrics", without=report_blocks.IN_THE_SERVER_PAGE, own=own)), separators=(",", ":")),
        "__NAMES__": json_for_html(report_blocks.renamed("server_metrics", own), separators=(",", ":")),
        # How far back each block looks, said in its head. The page itself was given no more than its own window of samples.
        "__PERIODS__": json_for_html({block.code: said for block in report_blocks.of("server_metrics") if (said := page_settings.block_settings().said(
            "server_metrics", block.code, most=days * 86400 if block.code == "incidents" else None, label=metric_label))}, separators=(",", ":")),
        # The picker's sections in page order, so the template does not hold its own copy of it.
        "__ENGINE_SECTIONS__": json_for_html([list(section) for section in engine_sections.SECTIONS],
                                             separators=(",", ":")),
    }
    for key, value in replacements.items():
        html = html.replace(key, value)
    return page_kit.inline(report_head.body("server_metrics", html))


@one_connection()
def build_server_pages(*, sqlite_path: str | Path, models: list[dict], output_dir: str | Path,
                       stamp: str, snapshot_date: str, days: int,
                       as_of: str | None = None,
                       archive_only: bool = False) -> dict[str, str]:
    """Write the shared page plus one series file per server, all with stable names (they are
    overwritten each run, so the report directory does not grow with every build).

    Returns {server_id: href} so the inventory report can link each server row to its charts.
    Keyed by server_id, not by IP: the three PostgreSQL instances share one host, and keying
    on the IP would give all three the same link."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # Two fleet-wide queries instead of two per server: both answer questions about rows the
    # chart pipeline drops (per-database backup evidence is not a series; a metric that returned
    # nothing at all has no series to be late), and neither is worth a round trip per server.
    store = MetricStore(sqlite_path)
    settings = page_settings.load(sqlite_path)

    def rows_of(block: str, codes: list[str]) -> dict[str, list[dict]]:
        """The rows of ``codes`` by server, the oldest first, as far back as the block looks (``lib.report_settings``)."""
        found: dict[str, list[dict]] = {}
        periods = settings.by_period("server_metrics", block, codes)
        for seconds, group in periods.items():
            for row in store.fetch_health_metrics(codes=group, days=seconds / 86400, as_of=as_of):
                found.setdefault(str(row.get("server_id") or ""), []).append(row)
        if len(periods) > 1:
            for rows in found.values():
                rows.sort(key=lambda row: str(row["collected_at"]))
        return found

    freshness_rows = store.fetch_metric_freshness(days=int(days), as_of=as_of)
    # Every server's backups, judged once for every page of this build.
    judged = inventory_health.judge_backups(store, days=int(days), as_of=as_of)
    # Linked servers, same shape and same reason: they are dropped by the chart pipeline, so the
    # section reads the store rows directly. Only the newest collection per server counts — a
    # linked server that was removed last week must not linger in the table.
    linked_rows: dict[str, list[dict]] = {}
    for row in store.fetch_newest_collections(codes=[LINKED_SERVER_CODE], days=int(days), as_of=as_of):
        linked_rows.setdefault(str(row.get("server_id") or ""), []).append(row)
    # When each disk is full: made by the metric, from the last two weeks; its newest read is what it says now.
    capacity_rows: dict[str, list[dict]] = {}
    for row in store.fetch_newest_collections(codes=[FORECAST_CODE], days=int(days), as_of=as_of):
        capacity_rows.setdefault(str(row.get("server_id") or ""), []).append(row)
    # Logins and database users: inventories, so only the newest collection counts. A login
    # dropped last week must not linger in the table any more than a removed linked server does.
    access_rows: dict[str, list[dict]] = {}
    for row in store.fetch_newest_collections(codes=[SERVER_PRINCIPALS_CODE, DATABASE_USERS_CODE],
                                              days=int(days), as_of=as_of):
        access_rows.setdefault(str(row.get("server_id") or ""), []).append(row)
    # The physical files, every one of them: a list of what exists, so the newest collection is the whole truth.
    file_rows: dict[str, list[dict]] = {}
    for row in store.fetch_newest_collections(codes=[FILE_INVENTORY_CODE], days=int(days), as_of=as_of):
        file_rows.setdefault(str(row.get("server_id") or ""), []).append(row)
    # The lists that are a table of their own: what exists, so the newest collection; and what changed in them, over the page's
    # whole span - the change is one row of one hour, and nobody is alerted of it.
    listed, changed = table_rules.listed_codes(server_tables()), table_rules.change_codes(server_tables())
    table_rows: dict[str, list[dict]] = {}
    for row in store.fetch_newest_collections(codes=listed, days=int(days), as_of=as_of):
        table_rows.setdefault(str(row.get("server_id") or ""), []).append(row)
    table_change_rows: dict[str, list[dict]] = {}
    for row in store.fetch_health_metrics(codes=changed, days=int(days), as_of=as_of, units=(CHANGE_UNIT,)):
        table_change_rows.setdefault(str(row.get("server_id") or ""), []).append(row)
    # Query Store coverage: a once-a-day inventory of every database, so the newest collection is
    # the whole truth and a database dropped last week must not linger in the table.
    query_store_rows: dict[str, list[dict]] = {}
    for row in store.fetch_newest_collections(codes=[QUERY_STORE_CODE], days=int(days), as_of=as_of):
        query_store_rows.setdefault(str(row.get("server_id") or ""), []).append(row)
    # Latency percentiles: Query Store intervals, Oracle wait event histograms, PG statement totals.
    # Its own span whatever the window: an interval is the newest two collections, and a seven-day fetch of a
    # 15-minute metric would load rows nothing renders.
    latency_rows = rows_of("latency", LATENCY_CODES)
    # The connection probe: a day of INSTANCE_STATUS times, narrow rows - not fetch_health_metrics,
    # which would carry ~2,900 messages a target with them.
    probe_rows: dict[str, list[dict]] = {}
    for row in store.fetch_execution_times(codes=[PROBE_CODE], days=settings.period("server_metrics", "latency", PROBE_CODE) / 86400,
                                           as_of=as_of):
        probe_rows.setdefault(str(row.get("server_id") or ""), []).append(row)
    # Operational diagnostics: error/alert log, ADR incidents, dumps, server log, corruption.
    # Its own span whatever the window: these are current states, and an older run's finding that has cleared must
    # not be brought forward.
    diagnostics_rows = rows_of("diagnostics", list(DIAGNOSTICS_CODES))
    # Query Store findings: one row per regressed or heavy query plan over the last day, each
    # marked still-happening or cleared against the newest collection.
    # Not the page's window and not the newest run alone: a 15-minute metric over seven days would load 672 runs per server.
    query_store_issue_rows = rows_of("query_store_findings", [QUERY_STORE_ISSUES_CODE])
    # Scheduled jobs: a nightly inventory, so the newest collection is the whole truth — a job
    # deleted last week must not linger in the table any more than a removed linked server does.
    job_rows: dict[str, list[dict]] = {}
    for row in store.fetch_newest_collections(codes=[JOB_INVENTORY_CODE], days=int(days), as_of=as_of):
        job_rows.setdefault(str(row.get("server_id") or ""), []).append(row)
    # Oracle tablespaces and their datafiles: an inventory of what exists, so the newest
    # collection is the whole truth — a datafile added this morning must appear, and one dropped
    # last week must not linger.
    tablespace_rows: dict[str, list[dict]] = {}
    for row in store.fetch_newest_collections(codes=TABLESPACE_SECTION_CODES, days=int(days),
                                              as_of=as_of):
        tablespace_rows.setdefault(str(row.get("server_id") or ""), []).append(row)
    # Host storage: what volumes exist, how large they are, how full. An inventory of the
    # current state, so the newest collection is the whole truth — a volume unmounted this
    # morning must stop being listed, and a new one must appear.
    volume_rows: dict[str, list[dict]] = {}
    for row in store.fetch_newest_collections(codes=VOLUME_SECTION_CODES, days=int(days), as_of=as_of):
        volume_rows.setdefault(str(row.get("server_id") or ""), []).append(row)
    # The Oracle-only sections: pools and limits, segments and objects, redo and archiving, top
    # SQL. All four are inventories of the current state, so the newest collection is the whole
    # truth — an object made valid this morning must stop being listed.
    oracle_rows: dict[str, list[dict]] = {}
    for row in store.fetch_newest_collections(codes=ORACLE_SECTION_CODES, days=int(days), as_of=as_of):
        oracle_rows.setdefault(str(row.get("server_id") or ""), []).append(row)
    # The workload counters, and the only section that wants *every* sample rather than the
    # newest: a rate is the difference between two of them. Capped at its own span regardless of the
    # report window — the widest reading the page shows is 24 hours, and a seven-day fetch of a
    # 15-minute metric would load five days of rows nothing renders.
    # The attribution codes ride on the same fetch. They are this page's alone — the fleet overlay
    # loads WORKLOAD_CODES for every server and renders no per-statement or per-database rows.
    workload_rows = rows_of("workload", workload_block.WORKLOAD_CODES + workload_attribution.ATTRIBUTION_CODES)
    # The per-database section. Indexed by the same helper the fleet overlay uses, which reduces
    # each metric to its newest collection per server — a database table must be a snapshot, not
    # a week of samples stacked up (the mistake the fragmentation list once made).
    database_index = inventory_health.index_by_server(
        store.fetch_newest_collections(codes=list(DATABASE_SECTION_CODES), days=int(days), as_of=as_of))
    # "Now" is the moment the report describes. Rebuilding 1 August against today's clock would
    # mark every one of that day's collections stale by two days and paint the whole fleet
    # UNKNOWN — a rebuilt past report has to be judged by its own date.
    now = int((metric_store_as_of(as_of) or datetime.datetime.now(datetime.timezone.utc)).timestamp())
    # Who each server refused, over the block's own period: far longer than the page's window, and a few rows a day.
    refused_by_server = refused.read(store, settings, "server_metrics", now=now, as_of=as_of)
    refused_first = store.fetch_first_reads(codes=list(refusals.CODES), saying=refusals.BY_HOUR,
                                            seconds=settings.widest("server_metrics", "refused"), as_of=as_of)
    refused_newest: dict[str, list[dict]] = {}
    for row in store.fetch_newest_collections(codes=list(refusals.CODES), days=int(days), as_of=as_of):
        refused_newest.setdefault(str(row.get("server_id") or ""), []).append(row)
    machine_names = refused.names_by_address(models)
    # The backup catalog, read per server - today's only: a page rebuilt for a past day (as_of)
    # shows none rather than today's files. A store without the catalog yet shows an empty section.
    catalog = None
    if not as_of:
        try:
            from dbabrain.db.backup_catalog import BackupCatalogStore

            catalog = BackupCatalogStore(sqlite_path)
            catalog.initialize()
        except Exception:  # noqa: BLE001 - the page is still built, without the two sections
            catalog = None

    # The damaged backup files of every server, read once - today's, like the catalog.
    damaged_by_server: dict[str, list[dict]] = {}
    if catalog is not None:
        for row in catalog.damaged_files():
            damaged_by_server.setdefault(str(row["server_id"]), []).append(row)

    # The switches are today's (db_instances.json): a page rebuilt for a past day (as_of) says none.
    records: dict[str, dict] = {}
    if not as_of:
        try:
            records = {str(item.get("server_id") or "").lower(): item for item in data_sources.load_db_instances()
                       if isinstance(item, dict)}
        except Exception:  # noqa: BLE001 - the page is still built, without the note
            records = {}

    # One read for every server: each page then describes the moment the pass began reading.
    fleet_series = load_fleet_series(sqlite_path, days=days, as_of=as_of)
    peaks = store.fetch_peaks(seconds=int(days) * 86400, codes=metric_alerts()[1], as_of=as_of)
    index: list[dict] = []
    restart_blocks = restart_notice.server_restart_blocks()
    links: dict[str, str] = {}
    for model in models:
        server_id = str(model.get("server_id") or "")
        if not server_id:
            continue
        # Taken out as it is used: the fleet's history is a few hundred MB, and no page reads another's.
        stored = open_series(fleet_series.pop(server_id, []))
        series, omitted = load_server_series(stored, days=days)
        history = load_alert_history(stored, days=days, peaks=peaks.get(server_id, []), leave_out=[
            (entry["code"], entry["item"]) for entry in series if entry.get("supersededBy")])
        # Today's severity_map marks each entry whose alert it lowers; a past day's page has no switches.
        metrics_config = (records.get(server_id.lower()) or {}).get("metrics")
        series, history = mark_silenced(series, metrics_config), mark_silenced(history, metrics_config)
        # A target with no database is its own kind, whatever it was registered as.
        db_type = "host" if model.get("osOnly") else str(model.get("dbType") or "")
        platform = str(model.get("osFamily") or "")
        freshness = build_freshness(freshness_rows.get(server_id, []), now=now, days=int(days), platform=platform)
        backup = judged.get(server_id) or backup_policy.evaluate_backup_policy([])
        series, history = leave_to_the_policy(series, backup), leave_to_the_policy(history, backup)
        catalog_rows, catalog_counted = (backup_catalog_sections.load_server_files(catalog, server_id) if catalog else ([], None))
        retention = catalog.retention_by_entry(server_id=server_id) if catalog is not None else []
        damaged = (backup_catalog_sections.load_damaged(catalog, damaged_by_server[server_id], retention=retention,
                                                        now=now)
                   if catalog is not None and damaged_by_server.get(server_id) else [])
        payload = build_payload(series, omitted, now=now, history=history, backup=backup, freshness=freshness,
                                linked_rows=health_model.latest_snapshot(
                                    linked_rows.get(server_id, [])),
                                capacity_rows=capacity_rows.get(server_id, []),
                                server_id=server_id,
                                file_rows=file_rows.get(server_id, []),
                                table_rows=table_rows.get(server_id, []),
                                table_change_rows=table_change_rows.get(server_id, []),
                                access_rows=health_model.latest_snapshot(
                                    access_rows.get(server_id, [])),
                                query_store_rows=health_model.latest_snapshot(
                                    query_store_rows.get(server_id, [])),
                                # Not latest_snapshot: the section keeps a day.
                                query_store_issue_rows=query_store_issue_rows.get(server_id, []),
                                job_rows=health_model.latest_snapshot(
                                    job_rows.get(server_id, [])),
                                tablespace_rows=health_model.latest_snapshot(
                                    tablespace_rows.get(server_id, [])),
                                volume_rows=health_model.latest_snapshot(
                                    volume_rows.get(server_id, [])),
                                oracle_rows=health_model.latest_snapshot(
                                    oracle_rows.get(server_id, [])),
                                # Not latest_snapshot: this is the one section that needs the
                                # history, because a rate is two samples subtracted.
                                workload_rows=workload_rows.get(server_id, []),
                                database_code_map=database_index.get(server_id, [None, {}])[1],
                                latency_rows=latency_rows.get(server_id, []),
                                probe_rows=probe_rows.get(server_id, []),
                                diagnostics_rows=diagnostics_rows.get(server_id, []),
                                # The model's facts are the inventory's, read now: a page rebuilt
                                # for a past day (as_of) gets none rather than today's values.
                                server_detail=None if as_of else build_server_detail(model),
                                retention_rows=retention,
                                backup_file_rows=catalog_rows, backup_files_counted=catalog_counted,
                                backup_repository=(backup_catalog_sections.load_repository(catalog, catalog_rows)
                                                   if catalog else {}),
                                backup_chains=(backup_catalog_sections.load_chains(catalog, catalog_rows)
                                               if catalog else {}),
                                backup_signatures=(backup_catalog_sections.load_signatures(catalog, catalog_rows)
                                                   if catalog else None),
                                backup_open_steps=(catalog.open_backup_steps(server_id=server_id) if catalog else []),
                                restore_file_rows=(catalog.server_restore_files(
                                    server_id, limit=backup_catalog_sections.catalog_rows()) if catalog else []),
                                # By the run's own source and target, not server_restore_chains: that
                                # lists chain files by their source only, so a restore onto this server
                                # and one that failed before its first file would be missing.
                                restore_runs=(catalog.restore_history(
                                    server_id=server_id, limit=restores_table.restore_rows()) if catalog else []),
                                refused_block=refused.for_server(
                                    refused_by_server.get(server_id, []), first=refused_first.get(server_id, {}),
                                    newest=refused_newest.get(server_id, []), names=machine_names, settings=settings, now=now, every=metric_intervals()),
                                collection=collection_state(records.get(server_id.lower())),
                                damaged=damaged, metrics_config=metrics_config,
                                platform=platform, db_type=db_type)
        file_name = series_file_name(server_id)
        # archive_only is a backfill: it produces the dated copy of a past day and must leave the
        # live file alone. Writing the stable name would publish 1 August's data as "now".
        _write(out_dir, file_name,
               json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
               stamp=stamp, archive_only=archive_only)
        index.append({
            "slug": _slug(server_id),
            # server_id, not the role name: role names are not unique. The FCI pair
            # 192.0.2.115 / .113 both report server_name SALESCLUSTER, so the picker had two
            # identical buttons and the page title could not say which node you were reading.
            "name": server_id,
            "role": str(model.get("role") or ""),
            "ip": str(model.get("ip") or ""),
            "platform": str(model.get("platform") or ""),
            # The operating system, first on the page's host line. What the OS collector read on the
            # host; `osStatic` when it is the inventory's word instead; "" when neither says - the
            # page then prints that it was not read, never a guess.
            "os": "" if model.get("os") in (None, "", "\u2014") else str(model.get("os")),
            "osStatic": "os" in (model.get("staticFields") or []),
            # The picker's section. One flat row of every target - SQL Server instances, Oracle and
            # PostgreSQL databases, bare hosts - made "the Oracle servers" a search; so there is
            # one row per engine, grouped by the rule every page shares.
            "engine": engine_sections.section_of(model.get("dbType"),
                                                 os_only=bool(model.get("osOnly"))),
            # The picker dot is the server's own verdict, not the fleet report's: this page is
            # what the DBA is looking at, so the two must not disagree.
            "status": payload["health"]["status"],
            "score": payload["health"]["score"],
            "file": file_name,
            # The restart block of this server alone: the page shows it when the server is picked,
            # not on every page.
            "restart": restart_blocks.get(server_id, ""),
        })
        links[server_id] = page_href(server_id)

    _write(out_dir, PAGE_NAME,
           render_page(
               servers=index,
               snapshot_date=snapshot_date, stamp=stamp, days=days,
               report_dir=out_dir,
           ),
           stamp=stamp, archive_only=archive_only)
    return links


def _write(out_dir: Path, name: str, text: str, *, stamp: str, archive_only: bool) -> None:
    """Publish one file under its live name and its day-stamped one.

    The dated copy is what makes `?date=` reach these pages at all: unlike the fleet inventory
    they keep a stable name and are overwritten every run, so without it there is no history to
    serve (see :mod:`dbabrain.lib.report_archive` for why this is daily and not per run).

    Each is put in place whole: a reader who asks while it is written gets the page of the run before,
    never half of this one - and two nodes may share the folder.
    """
    dated = out_dir / report_archive.archive_name(stamp, name)
    atomic_write_text(dated, text, made_again=True)
    if not archive_only:
        atomic_write_text(out_dir / name, text, made_again=True)
