"""Render the "beauty" Database Inventory & Health report (HTML + Markdown).

This is an *additive* output for the reports app: ``inventory-workflow --beauty 1``
calls :func:`build_inventory_report` after the normal merge step. The plain
``*-summary.md`` from ``inventory_summary`` is unchanged and still produced.

Both files are rendered from the same data model computed from the merged
``architecture/database-inventory.json``:

* ``<stamp>_database-inventory-report.html`` — fills the shipped template
  ``templates/inventory_report.html`` by injecting the ``SCOPE`` / ``SERVERS`` /
  ``TRIAGE`` data the template's own JavaScript renders from (the template's
  documented contract: "replace this object from database-inventory.json").
* ``<stamp>_database-inventory-report.md`` — the same content as static Markdown.

The ``TRIAGE`` (Priority Attention) items are auto-derived from thresholds
(stale log backups, low disk, low PLE, FULL-only coverage, config drift,
xp_cmdshell, un-collected hosts), not hand-written.
"""

from __future__ import annotations
from dbabrain.lib.coerce import as_float
from dbabrain.lib.data_sources import inventory_exclude_ip_prefixes
from dbabrain.lib.inventory_render import backup_latest_by_type, on_the_report
from dbabrain.reports.server_series import metric_label, volume_key
from dbabrain.lib.inventory_render import DEFAULT_INVENTORY, DISK_CRIT_PCT, DISK_WARN_PCT, EXCLUDE_IP_PREFIXES, _primary_db  # noqa: F401 - one definition

import datetime
import json
import sys
from typing import Any
import time

from dbabrain.lib.html_json import json_for_html
from dbabrain.lib.json_io import atomic_write_text
from dbabrain.lib.text_format import some_of
import re
from pathlib import Path

from dbabrain.lib import backup_policy
from dbabrain.lib import health_model as _health_model
from dbabrain.lib import page_rules as page_rule_table
from dbabrain.reports import inventory_health
from dbabrain.reports import page_settings, page_texts, refused
from dbabrain.reports.inventory_health import merged_drives, merged_sql_resources
from dbabrain.lib.paths import TOOL_ROOT  # noqa: F401 - one definition, see that module
from dbabrain.lib import page_banner, page_kit, page_source, report_blocks, restart_block
from dbabrain.db import report_head, restart_notice
from dbabrain.lib import sealed_tree as _sealed
from dbabrain.lib.timezone import file_stamp, format_display, format_display_text, label_from_file_stamp

TEMPLATE_HTML = Path(__file__).resolve().parent / "templates" / "inventory_report.html"

#: What a curated note from the canonical inventory file is prefixed with wherever it is listed
#: beside live findings: it was written by hand at some point and is not re-read.
STATIC_NOTE_PREFIX = "[documented note, not re-read] "
UNCAPPED_MEM_MB = 2147483647

_EDITION_SHORT = [
    ("developer", "Dev"), ("enterprise", "Ent"), ("standard", "Std"),
    ("express", "Express"), ("web", "Web"), ("business intelligence", "BI"),
]




def _short_edition(edition: str) -> str:
    low = (edition or "").lower()
    for key, short in _EDITION_SHORT:
        if key in low:
            return short
    return (edition or "").split()[0] if edition else ""


def _uptime_text(seconds) -> str:
    value = as_float(seconds)
    if not value or value <= 0:
        return ""
    days = int(value // 86400)
    hours = int((value % 86400) // 3600)
    if days:
        return f"{days} day{'s' if days != 1 else ''}"
    return f"{hours} hour{'s' if hours != 1 else ''}"


def _build_os(os_health: dict) -> dict:
    """Flatten the os_health overlay into what the report renders for a host: identity,
    live CPU/memory, the services that were asked for, and the processes actually burning
    CPU and RAM. Empty when the host has no OS metrics in the window."""
    if not os_health:
        return {}
    info = os_health.get("os_info") or {}
    cpu = os_health.get("cpu") or {}
    memory = os_health.get("memory") or {}
    top_cpu = os_health.get("top_cpu") or []
    top_memory = os_health.get("top_memory") or []
    events = os_health.get("events") or []
    return {
        "hostname": info.get("hostname") or "",
        "osName": info.get("os_name") or "",
        "arch": info.get("architecture") or "",
        "timezone": info.get("timezone") or "",
        "uptime": _uptime_text(info.get("uptime_seconds")),
        "lastBoot": info.get("last_boot_time") or "",
        "cpuPct": cpu.get("usage_percent"),
        # The OS collectors' verdicts (CPU, memory: WARNING >= 85, CRITICAL >= 95 for memory), before
        # any remap - the page coloured both at 80 / 90 % and warned at 90 %.
        "cpuStatus": cpu.get("status") or "",
        "memStatus": memory.get("status") or "",
        "cpuModel": cpu.get("model") or "",
        "cores": cpu.get("cores") or None,
        "logicalCpus": cpu.get("logical_cpus") or None,
        "loadOrQueue": cpu.get("load_average_1m") if cpu.get("load_average_1m") is not None
                       else cpu.get("processor_queue_length"),
        "memTotalGB": memory.get("total_gb"),
        "memUsedGB": memory.get("used_gb"),
        "memPct": memory.get("usage_percent"),
        "swapPct": memory.get("swap_usage_percent"),
        "swapTotalGB": memory.get("swap_total_gb"),
        "services": [{"name": item.get("name"), "state": item.get("state"), "status": item.get("status")}
                     for item in (os_health.get("services") or [])],
        "topCpu": top_cpu[:3],
        "topMemory": top_memory[:3],
        "network": os_health.get("network") or [],
        "events": [item for item in events if int(item.get("count") or 0) > 0],
        "pendingReboot": os_health.get("pending_reboot") or "",
    }


def _platform(db0, os_info: dict | None = None) -> str:
    dt = db0.get("db_type")
    if not db0:
        # Host with no database (e.g. an ERP AOS app VM): OS metrics only.
        family = (os_info or {}).get("os_family") or ""
        return f"{family} · OS only" if family else "OS only"
    if dt != "sqlserver":
        # Oracle records "version" (e.g. "Oracle 8i"); other engines record db_type.
        return db0.get("version") or {"oracle": "Oracle", "mysql": "MySQL",
                                       "postgresql": "PostgreSQL"}.get(dt, dt or "")
    short = _short_edition(db0.get("edition", ""))
    year = ""
    m = re.search(r"SQL Server (\d{4})", db0.get("version", "") or "")
    if m and short in ("Std", "Ent"):
        year = f" {m.group(1)}"
    return "SQL Server · " + (short + year if short else "")




#: The most databases a card names of one reason; the backup page names every one.
CARD_NAMES = 5


def _build_backup(server) -> dict:
    """The Backup column, decided by the per-database policy rather than by newest evidence.

    Coverage used to be inferred from "does a FULL/DIFF/LOG row exist anywhere on this instance",
    which labelled a server Full+Diff+Log whose DIFF evidence covered one database out of six, and
    the note said "LOG chain stale" — an assertion about chain continuity that no collected metric
    supports. Both now come from :mod:`dbabrain.lib.backup_policy`: what each database is
    *required* to have, how many comply, and "LOG RPO violated" instead of "chain broken".

    ``policyConfigured`` is the third state that column needs. Where there is no policy at all the
    verdict is not "compliant" and not "violated" but "nobody said" - see
    :func:`dbabrain.lib.backup_policy.policy_is_configured`.
    """
    if not _primary_db(server):
        return {"cov": "—", "full": None, "diff": None, "log": None,
                "fullAgeHours": None, "diffAgeHours": None, "logAgeHours": None,
                "logStale": False, "compliant": None, "eligible": None, "worstDatabases": [],
                "policyConfigured": True, "note": "No database on this host"}
    # Prefer the fresh metric-derived backup_evidence health block; fall back to the
    # semi-static backup.latest_by_type only when the overlay has not been merged yet.
    lbt = backup_latest_by_type(server)
    full_row, diff_row, log_row = (lbt.get("FULL") or {}), (lbt.get("DIFF") or {}), (lbt.get("LOG") or {})
    full = full_row.get("latest_finish")
    diff = diff_row.get("latest_finish")
    log = log_row.get("latest_finish")
    full_age = as_float(full_row.get("latest_age_hours"))
    diff_age = as_float(diff_row.get("latest_age_hours"))
    log_age = as_float(log_row.get("latest_age_hours"))
    summary = ((server.get("backup_policy") or {}).get("summary")) or {}

    # A server none of whose databases was ever backed up has no finish to show and is judged all the same: "No
    # metrics" stood here beside a CRITICAL tile on its own page.
    unasked = summary.get("status") == backup_policy.NOT_REQUIRED
    if not (full or diff or log) and not summary.get("eligible") and not unasked:
        return {"cov": "No metrics", "full": None, "diff": None, "log": None,
                "fullAgeHours": None, "diffAgeHours": None, "logAgeHours": None,
                "logStale": False, "compliant": None, "eligible": None, "worstDatabases": [],
                "policyConfigured": True, "note": "No backup metrics in window"}

    if unasked:
        cov, note = backup_policy.coverage_text(summary), summary["reason"]
    elif summary.get("eligible"):
        cov = backup_policy.coverage_text(summary)
        note = f"{summary.get('compliant', 0)}/{summary['eligible']} DB within policy"
        if summary.get("reason"):
            note = summary["reason"]
        if summary.get("kept") and summary.get("status") != "CRITICAL":
            note += f" · {summary['kept']}"
    else:
        # No policy verdict (an older overlay, or a server whose backup metrics did not run):
        # say what evidence exists and no more.
        cov = "Full+Diff+Log" if (full and log and diff) else ("Full+Log" if (full and log)
              else ("Full only" if (full or diff) else "Log only"))
        note = f"{full_row.get('database_count')} DB" if full_row.get("database_count") else ""

    log_violated = (summary.get("byType") or {}).get("LOG", {}).get("state") == "VIOLATED"
    return {"cov": cov, "full": full, "diff": diff, "log": log,
            "fullAgeHours": full_age, "diffAgeHours": diff_age, "logAgeHours": log_age,
            "status": summary.get("status") or "",
            "compliant": summary.get("compliant"), "eligible": summary.get("eligible"),
            "worstDatabases": summary.get("worstDatabases") or [],
            # What its databases lack, by name, as the backup page says it.
            "missing": backup_policy.missing_said(
                [one for one in (server.get("backup_policy") or {}).get("databases") or [] if one.get("types")],
                most=CARD_NAMES) if summary.get("configured", True) else [],
            # Kept under the old name because the template and markdown read it; the *meaning*
            # is now "the LOG RPO this policy sets is violated", not "the chain is broken".
            "logStale": bool(log_violated),
            # False only when evidence was collected and there is no policy to grade it by. The
            # triage card reads this rather than the note text, because a blind spot that can only
            # be found by reading prose is a blind spot nobody finds.
            "policyConfigured": summary.get("configured", True),
            "whyNoLog": summary.get("whyNoLog") or "its overlay is of an earlier version and does not say why",
            "note": note}


def _fmt_cpu(cfg) -> str:
    """``32`` when the instance said so; ``24 ⚠ stored, asked <UTC>`` when it did not.

    A stored count is not wrong so much as undated — it was right for the hardware someone typed
    it against. The timestamp is what separates "nobody has collected from this box in a week"
    from "we asked it a minute ago and it still cannot tell us", and only the second of those is
    a reason to go and edit the inventory file.
    """
    value = cfg.get("cpu")
    if value is None:
        return "—"
    if cfg.get("cpuLive"):
        return str(value)
    seen = cfg.get("cpuSeenAt")
    return f"{value} ⚠ stored, asked {seen}" if seen else f"{value} ⚠ stored"


def _cost_advice(cost) -> str:
    return page_rule_table.cost_advice(page_texts.page_rules(), as_float(cost))


def _build_cfg(server) -> dict:
    sr = merged_sql_resources(server)
    if not sr:
        return {"warns": len(server.get("config_warnings") or []), "govMissing": True}
    cpu = sr.get("sql_cpu") or {}
    mem = sr.get("memory") or {}
    ic = sr.get("important_config") or {}
    tdb = sr.get("tempdb") or {}
    gov = server.get("sql_governance") or {}
    # The size is the overlay's (STORAGE_TEMP_SPACE, now); the file count may be the canonical
    # file's: "4160 MB / 9 files" printed a live size beside June's count.
    files_live = (gov.get("tempdb") or {}).get("file_count") is not None
    tempdb = (f"{tdb.get('total_mb', '')} MB / {tdb.get('file_count', '')} files"
              + ("" if files_live or tdb.get("file_count") in (None, "") else " (file count static)")) if tdb else "—"
    return {
        # Nothing of this row was collected: every value is the canonical file's.
        "static": not gov,
        "cpu": cpu.get("sql_visible_cpu_count"),
        "cpuText": _fmt_cpu({"cpu": cpu.get("sql_visible_cpu_count"),
                             "cpuLive": cpu.get("cpu_count_source") == "metric",
                             "cpuSeenAt": cpu.get("cpu_seen_at") or ""}),
        "sched": cpu.get("scheduler_count"),
        # Where the two counts came from, and when the instance was last asked. After the merge a
        # live value and a hand-written one look identical, and they must not read identically:
        # one is what the box says now, the other is what somebody typed before the last upgrade.
        "cpuLive": cpu.get("cpu_count_source") == "metric",
        "cpuSeenAt": cpu.get("cpu_seen_at") or "",
        "maxdop": cpu.get("max_degree_of_parallelism"),
        "cost": cpu.get("cost_threshold_for_parallelism"),
        "costAdvice": _cost_advice(cpu.get("cost_threshold_for_parallelism")),
        "maxmemMB": mem.get("max_server_memory_mb"),
        "committedMB": mem.get("sql_committed_mb"),
        "tempdb": tempdb,
        "backupCompr": ic.get("backup_compression_default"),
        "remoteDac": ic.get("remote_admin_connections"),
        "optAdhoc": ic.get("optimize_for_ad_hoc_workloads"),
        "blockedThr": ic.get("blocked_process_threshold_s"),
        "clr": ic.get("clr_enabled"),
        "xpcmd": ic.get("xp_cmdshell"),
        "warns": len(server.get("config_warnings") or []),
    }


def _disk_sev(d: dict) -> str:
    """A drive's severity on the fleet page: the one `_build_disks` settled, or else the stated
    status. Never a percentage of the page's own beside it (see build_triage)."""
    if d.get("sev"):
        return d["sev"]
    st = str(d.get("st") or "").upper()
    return "crit" if st in ("CRITICAL", "ERROR") else "warn" if st in ("WARNING", "WARN") else ""


def _build_disks(server) -> list:
    out = []
    # A volume on a failing disk is that signal's severity however empty it is; ``room`` is its own.
    damage = (server.get("os_health") or {}).get("failing_disk")
    worse = {"CRITICAL": "crit", "WARNING": "warn"}.get((damage or {}).get("status"))
    for mount, info in merged_drives(server).items():
        label = info.get("logical_volume_name")
        m = f"{mount} {label}" if label else mount
        pct = info.get("free_percent")
        # st = the status the metric/inventory-health layer already computed for this drive
        # (OK/WARNING/CRITICAL). Severity decisions downstream use this, not a re-hardcoded %.
        status = str(info.get("status") or "").upper()
        if status in ("CRITICAL", "ERROR"):
            severity = "crit"
        elif status in ("WARNING", "WARN"):
            severity = "warn"
        elif status in ("UNKNOWN", "NO_DATA"):
            severity = "idle"
        elif status:
            severity = "ok"
        elif pct is None:
            severity = "idle"
        elif pct < DISK_CRIT_PCT:
            severity = "crit"
        elif pct < DISK_WARN_PCT:
            severity = "warn"
        else:
            severity = "ok"
        entry = {
            "m": m,
            "free": pct,
            "freeGB": info.get("free_gb"),
            "totalGB": info.get("total_gb"),
            "st": info.get("status"),
            "sev": severity,
        }
        if pct is None and info.get("status") and info["status"] != "OK":
            entry["flag"] = info["status"]
        if info.get("snapshot_only"):
            # Known only from the canonical file's os_resources (a snapshot): no figure of it is today's. A
            # server with its metrics off printed D: "0.2/2047.98 GB free" in an orange badge with no date. Say
            # that nothing current was read instead.
            entry.update(freeGB=None, totalGB=None, flag="not collected", sev="idle")
        entry["room"] = entry["sev"]
        disk = damage["volumes"].get(volume_key(mount)) if damage else None
        if disk:
            entry["failing"] = f"{'disk failing' if worse == 'crit' else 'disk errors'} · {disk}"
            if entry["sev"] != "crit":
                entry["sev"] = worse
        out.append(entry)
    return out


def _build_detail(server, db0) -> list:
    """Extra structured fields surfaced in Server Detail that the template's base schema
    doesn't already render (database sizes, FCI mapping, governance extras, deployment,
    oracle params, backup jobs, notes). Each entry is a ``[label, value]`` pair."""
    out = []
    sr = merged_sql_resources(server)

    # Engine build first - the same rows the per-server page's Instance section prints
    # (inventory_health.instance_identity_rows), so the two pages say one thing about a server.
    out.extend(inventory_health.instance_identity_rows(server.get("instance_health") or {}))

    # What the engine collects under its own name - the process ceiling, the tablespaces, the
    # wraparound horizon. One row per metric, in the collector's words, with its status in front
    # when it is not OK. Empty for SQL Server: every code behind it is exclusive to its engine.
    for fact in server.get("engine_facts") or []:
        status = str(fact.get("status") or "OK")
        text = str(fact.get("text") or "")
        out.append([str(fact.get("label") or fact.get("code") or ""),
                    text if status == "OK" else f"{status} · {text}"])

    if db0.get("server_name"):
        out.append(["Server name", db0["server_name"]])
    dep = server.get("deployment") or {}
    if dep:
        bits = [dep.get("platform"), dep.get("host_os"), dep.get("container_or_node_name")]
        txt = ", ".join(str(b) for b in bits if b)
        if dep.get("sql_data_root"):
            txt += f" · data {dep['sql_data_root']}"
        out.append(["Deployment", txt])
    fci = server.get("fci_cluster") or {}
    if fci:
        parts = []
        if fci.get("listener_name"):
            parts.append(f"listener {fci['listener_name']}")
        if fci.get("current_node_name"):
            parts.append(f"active {fci['current_node_name']} ({fci.get('current_node_ip')})")
        for n in fci.get("inactive_nodes", []) or []:
            parts.append(f"inactive {n.get('node_name')} ({n.get('ip')})")
        if fci.get("validation_status"):
            parts.append(f"validation {fci['validation_status']}")
        out.append(["FCI cluster", ", ".join(parts)])
    # Database sizes are now a column of the per-database table, taken from live metrics.
    # The static list stays only when metrics carried no database at all, and says so —
    # showing both would put two different numbers for the same file on one page.
    sizes = sr.get("database_sizes") or []
    if sizes and not (server.get("database_health") or []):
        out.append(["Database sizes", ", ".join(
            f"{x.get('database_name')}={x.get('size_mb')}MB" for x in sizes), "static"])
    params = (server.get("oracle_resources") or {}).get("parameters") or {}
    if params:
        out.append(["Oracle parameters", ", ".join(f"{k}={v}" for k, v in params.items())])
    # Live per-job outcomes from BACKUP_JOB_STATUS. The canonical inventory carries the same
    # shape under backup.jobs but is never refreshed, so it was reporting runs from June next to
    # current backup evidence. The static copy is the fallback for a server with no such metric.
    live_jobs = server.get("backup_jobs") or []
    if live_jobs:
        out.append(["Backup jobs", "; ".join(
            f"{j['job']}: {j['last_status']}" + (f" at {j['last_run']}" if j.get("last_run") else "")
            for j in live_jobs)])
    jobs = [] if live_jobs else ((server.get("backup") or {}).get("jobs") or [])
    if jobs:
        out.append(["Backup jobs", "; ".join(
            f"{j.get('job_name')}: {j.get('last_status')} at {j.get('last_run_datetime')}"
            for j in jobs if j.get("job_name")), "static"])
    notes = server.get("notes") or []
    if notes:
        out.append(["Notes", " · ".join(str(n) for n in notes)])
    return out


def _build_databases(server) -> list:
    """One row per database for this server's detail block.

    The join itself lives in :func:`inventory_health.build_database_rows` because the per-server
    page renders the same table from the same two blocks; only the static-size fallback is this
    report's own, since it is the only one with a canonical inventory file to fall back to.
    """
    return inventory_health.build_database_rows(
        server.get("database_health"),
        server.get("backup_by_database"),
        static_sizes={str(x.get("database_name")): as_float(x.get("size_mb"))
                      for x in (merged_sql_resources(server).get("database_sizes") or [])},
    )


def _build_security(server) -> dict:
    """Failed logins, stale passwords and certificate expiry for one server.

    The report had no security section at all, so an instance taking ~10k failed logins a day
    against a single principal read as healthy. ``worst`` is what the fleet row shows; the
    lists are what the detail block expands to.
    """
    sec = server.get("security_health") or {}
    principals = [p for p in (sec.get("failed_login_principals") or []) if (p.get("attempts") or 0) > 0]
    passwords = sec.get("passwords_over_threshold") or []
    worst_login = principals[0] if principals else None
    return {
        "failed24h": sec.get("failed_logins_24h"),
        "failed24hStatus": sec.get("failed_logins_24h_status"),
        "failed24hUnread": sec.get("failed_logins_24h_unread") or "",
        "principals": principals,
        "worstLogin": worst_login,
        "passwordsOld": passwords,
        "passwordThresholdDays": sec.get("password_threshold_days"),
        "oldestPasswordDays": (passwords[0].get("age_days") if passwords else None),
        "certsExpired": sec.get("certificates_expired"),
        "certsExpiring30d": sec.get("certificates_expiring_30d"),
        "asOf": sec.get("as_of") or "",
        "collected": bool(sec),
    }


def _build_freshness(server) -> dict:
    """How current this server's blocks are, so the page can say which and how old.

    ``health_as_of`` is stamped by the metrics overlay; a server the overlay never reached
    keeps its previous blocks and an older stamp (or none). That difference is the whole
    point: values from a June collection must not render the same as values from an hour ago.
    """
    st = server.get("inventory_status") or {}
    as_of = str(server.get("health_as_of") or "").strip()
    age_hours = None
    if as_of:
        try:
            # metric_results stores UTC (docs/14 timezone convention), so compare in UTC.
            stamp = datetime.datetime.strptime(as_of[:19], "%Y-%m-%dT%H:%M:%S").replace(
                tzinfo=datetime.timezone.utc)
            # Clamped at 0: a sample stamped slightly ahead of this node's clock is clock
            # skew, and "-3h ago" reads like a bug in the report rather than one in NTP.
            age_hours = max(0.0, round(
                (datetime.datetime.now(datetime.timezone.utc) - stamp).total_seconds() / 3600.0, 1))
        except ValueError:
            age_hours = None
    db_meta = str(st.get("db_metadata") or "")
    return {
        "asOf": as_of,
        "ageHours": age_hours,
        "lastChecked": str(st.get("last_checked") or ""),
        # No live metrics at all, or metrics that could not read the database: either way the
        # numbers on this row are the last known ones, not the current ones.
        "stale": bool(as_of == "" or (age_hours is not None and age_hours > page_texts.page_rules()["stale_after_seconds"]["fleet"] / 3600)),
        "collectFailed": db_meta not in ("", "ok", "not_applicable"),
        "collectReason": str(st.get("reason") or "")[:200],
    }


def _build_inv(server) -> str:
    st = server.get("inventory_status") or {}
    parts = [f"last_checked {st.get('last_checked', '')}"]
    if st.get("db_metadata") and st["db_metadata"] not in ("ok", "not_applicable"):
        parts.append(f"db_metadata {st['db_metadata']}")
    elif st.get("os_resources"):
        parts.append(str(st["os_resources"]))
    if st.get("reason"):
        parts.append(str(st["reason"])[:160])
    if st.get("metric_rows") is not None:
        parts.append(f"metric_rows {st['metric_rows']}")
    return " · ".join(parts)


def _graded(code: str, value) -> str:
    return _health_model.current_severity(code=code, status="", value=value, rules=page_texts.page_rules())


def _ple_severity(model) -> str:
    """Page life expectancy by the rule both pages share (``page_rules.judged_metrics``). The fleet page had its own - a red badge under 500,
    a warning card and status under 2000, never critical - so 150 s read as a warning and 400 s
    as red."""
    return _graded("PAGE_LIFE_EXPECTANCY", model.get("ple"))


def _status(model) -> str:
    """Worst-severity status: crit > warn > idle (no data) > ok.

    Critical conditions (broken log chain, a disk at/over the critical threshold) win even
    when a host has no live DB metrics — e.g. 2-101 has no DB login but a near-full disk, so
    it is **crit**, not 'no data'. This keeps the fleet KPI counts consistent with the crit
    items shown in Priority Attention. A host is 'idle' only when nothing actionable at all
    was collected. Disk severity follows the metric-computed ``st`` (CRITICAL/WARNING)."""
    # A server whose blocks are older than ``stale_after_seconds.fleet`` (or that no live metric ever reached)
    # carries its last merged values, not current ones: it is graded 'idle' and said to be stale,
    # never counted crit / warn on what it looked like days ago. A server with its metrics switched
    # off kept a near-full September disk and read critical. A damaged backup file is read from the catalog, not
    # from a sample: current however old the samples are, so it is counted before staleness - the server page's
    # verdict says CRITICAL on it the same way.
    if model.get("damaged"):
        return "crit"
    if (model.get("freshness") or {}).get("stale"):
        return "idle"
    bk = model["backup"]
    disks = model["disks"]
    osh = model.get("os_health") or {}
    # The collectors' own verdict comes first. Each collector computed its status against the
    # thresholds in its own SQL, and the per-server detail page reports exactly that. The rules
    # below only ever looked at a hand-picked subset of signals, so a server whose collectors
    # reported CRITICAL - 1533 stack dumps in LOG_RECENT_CRITICAL, sessions pinning locks - read
    # healthy on the fleet page and critical on its own. The two pages now rest on the same fact.
    severity = str((model.get("severity") or {}).get("worst") or "").upper()
    crit_disk = any(_disk_sev(d) == "crit" for d in disks)
    warn_disk = any(_disk_sev(d) == "warn" for d in disks)
    # A configured service that is not running is the OS equivalent of a database offline:
    # it is the reason the host is monitored at all.
    stopped_service = any(str(item.get("status") or "").upper() == "CRITICAL"
                          for item in (osh.get("services") or []))
    missing_service = any(str(item.get("state") or "").upper() == "NOT_FOUND"
                          for item in (osh.get("services") or []))

    # --- CRITICAL ---
    if severity == "CRITICAL" or _ple_severity(model) == "CRITICAL":
        return "crit"
    if str(bk.get("status") or "").upper() == "CRITICAL" or crit_disk or stopped_service:
        return "crit"
    # --- WARNING ---
    if severity == "WARNING":
        return "warn"
    if model["total"] and model["online"] is not None and model["online"] < model["total"]:
        return "warn"
    if str(bk.get("status") or "").upper() == "WARNING":
        return "warn"
    if _ple_severity(model) == "WARNING":
        return "warn"
    if warn_disk or missing_service:
        return "warn"
    if osh.get("cpuStatus") in ("CRITICAL", "WARNING") or osh.get("memStatus") in ("CRITICAL", "WARNING"):
        return "warn"
    if model.get("oracle") and (model["total"] or 0) > (model["online"] or 0):
        return "warn"
    # An OS nobody watches is a WARNING, no state of its own: its disks and services say nothing here.
    if model.get("unwatched"):
        return "warn"
    # --- IDLE (no actionable data) vs OK ---
    # A host with no database is fully inventoried once its OS metrics land; DB-level
    # signals (databases online, PLE, sessions) never exist for it.
    has_metrics = bool(model["disks"] or osh) if model.get("osOnly") else bool(
        model["total"] or model["ple"] or model["sessions"])
    return "ok" if has_metrics else "idle"


# --------------------------------------------------------------------------- #
# Model + triage
# --------------------------------------------------------------------------- #
def _merge_findings(server) -> list:
    """Static findings, the metric codes the collectors flagged, and the config warnings.

    The severity line comes first and names the metric codes responsible. A status badge with no
    stated reason is what sent a reader to the detail page to find out why the two disagreed, so
    the fleet page now carries the same answer.
    """
    merged = []
    severity = server.get("metric_severity") or {}
    critical = severity.get("critical_codes") or []
    warning = severity.get("warning_codes") or []
    if critical:
        merged.append(
            f"{severity.get('critical_rows', 0)} critical metric result(s) from: "
            f"{', '.join(critical[:6])}{', ...' if len(critical) > 6 else ''}"
        )
    elif warning:
        merged.append(
            f"{severity.get('warning_rows', 0)} warning metric result(s) from: "
            f"{', '.join(warning[:6])}{', ...' if len(warning) > 6 else ''}"
        )
    # `findings` are curated notes in the canonical file - written once, never re-read - and sat
    # beside the live lines unmarked: "LOG backup stale: 1633.0 hours (as of 2026-06-20)" read as
    # today's. They say what they are. config_warnings are the overlay's.
    for item in [f"{STATIC_NOTE_PREFIX}{note}" for note in server.get("findings") or []] + list(
            server.get("config_warnings") or []):
        if item not in merged:
            merged.append(item)
    return merged


def display_order(data: dict) -> list[str]:
    """The server_ids in the order every page lists them - the fleet page's rows and the server metrics page's
    picker (:func:`build_models`), and the index reports' picker (it sorted by name)."""
    _scope, models = build_models(data, exclude_ip_prefixes=inventory_exclude_ip_prefixes())
    return [str(model.get("server_id") or "") for model in models]


def build_models(data: dict, *, exclude_ip_prefixes=EXCLUDE_IP_PREFIXES):
    servers_raw = [s for s in data.get("servers", [])
                   if not any(str(s.get("ip", "")).startswith(p) for p in exclude_ip_prefixes)]
    models = []
    for idx, s in enumerate(servers_raw):
        db0 = _primary_db(s)
        dt = db0.get("db_type")
        dh = s.get("database_health") or []
        ph = s.get("performance_health") or {}
        os_res = s.get("os_resources") or {}
        mem = merged_sql_resources(s).get("memory") or {}

        oh = s.get("os_health") or {}
        os_info = oh.get("os_info") or {}
        os_cpu = oh.get("cpu") or {}
        os_mem = oh.get("memory") or {}

        total = len(dh) if dh else None
        online = sum(1 for d in dh if inventory_health.is_database_online(d.get("state"))) if dh else None
        model = {
            "ip": s.get("ip"),
            "server_id": s.get("server_id", ""),
            "company": s.get("company_code", ""),
            "osOnly": not db0,
            # Identify by server_id. It is the key everything else is addressed by - the metric
            # rows, the overlay, the per-server charts URL - so a card headed "SALESCLUSTER"
            # (the engine's machine name) could not be matched back to the server it describes.
            # The machine name is still shown, as the endpoint line under it.
            "role": s.get("server_id") or db0.get("machine_name") or db0.get("server_name")
                    or os_info.get("hostname") or s.get("role"),
            "machine": db0.get("machine_name") or db0.get("server_name") or os_info.get("hostname") or "",
            "endpoint": db0.get("endpoint_name") or db0.get("server_name") or os_info.get("hostname") or "—",
            "platform": _platform(db0, os_info),
            # Windows / Linux as the OS collector read it on the host, else the inventory's stated
            # platform: what a metric's advice is worded for (server_health.metric_action_for).
            "osFamily": str(os_info.get("os_family") or s.get("platform") or db0.get("platform") or ""),
            # The live OS metric wins over the static WinRM inventory and the DB's view of it.
            "os": os_info.get("os_name") or os_res.get("os_caption") or db0.get("os") or "—",
            "ramGB": os_mem.get("total_gb") or mem.get("host_physical_memory_gb") or os_res.get("physical_memory_gb"),
            # The facts on this row taken from the canonical file rather than a metric - said, not
            # shown as readings. HA / DR is documented only.
            "staticFields": [name for name, live in (
                ("ramGB", bool(os_mem.get("total_gb")
                               or ((s.get("sql_governance") or {}).get("memory") or {}).get("host_physical_memory_gb"))),
                ("os", bool(os_info.get("os_name"))),
                ("ha", False)) if not live],
            "online": online,
            "total": total,
            "ple": ph.get("page_life_expectancy") if ph else None,
            "pleSev": _graded("PAGE_LIFE_EXPECTANCY", ph.get("page_life_expectancy") if ph else None),
            "sessions": ph.get("active_session_count") if ph else None,
            "backup": _build_backup(s),
            "ha": " · ".join(str(x) for x in ((s.get("ha") or {}).get("mode"),
                                              (s.get("ha") or {}).get("role")) if x) or "none_documented",
            "cfg": _build_cfg(s),
            "disks": _build_disks(s),
            "failingDisk": oh.get("failing_disk"),
            "dbs": db0.get("database_names") or db0.get("schemas") or [],
            "databases": _build_databases(s),
            "inv": _build_inv(s),
            # config_warnings previously reached the HTML only as a *count* in the Config
            # column - the text existed solely in the Markdown summary, so a reader of the page
            # could see "3 warnings" and had no way to learn what they were. The template already
            # renders a findings list; these belong in it.
            "findings": _merge_findings(s),
            # Where it runs - its host's name, the machine, the engine (lib/server_place.py) - first of the detail.
            "place": s.get("place") or [],
            "detail": [*(s.get("place") or []), *_build_detail(s, db0)],
            "instance": s.get("instance_health") or {},
            "severity": s.get("metric_severity") or {},
            # The per-server page's own problem list, carried through the overlay. Priority
            # Attention is rendered from this, so the two pages cannot describe the same server
            # differently — which they did, in both directions.
            "problems": s.get("metric_problems") or [],
            "alerts_over": s.get("alerts_over") or [],
            "freshness_detail": s.get("metric_freshness") or {},
            "os_health": _build_os(oh),
            "dbType": dt or "",
            "freshness": _build_freshness(s),
            "security": _build_security(s),
            # Who can take this server's files - the overlay's block, as built: the server page
            # renders the same one, so the two pages cannot describe one server differently.
            "protection": s.get("protection") or {},
            # The interval counters, carried through whole rather than reduced here: the
            # per-server page renders the same block from the same builder, and a fleet
            # page that summarised it differently would describe the same hour two ways.
            "workload": s.get("workload") or {},
            # What the server page's verdict counts beside the metrics, from the overlay's blocks: the damaged
            # backup files inside their restore window, and whether the OS is watched.
            "damaged": s.get("damaged_backups") or [],
            "unwatched": s.get("os_unwatched") or {},
            # Current findings whose alert a severity_map lowers: a server carrying many maps stands out.
            "silenced": sum(1 for group in (s.get("metric_problems") or []) for item in group.get("items") or []
                            if item.get("silencedTo"))
            + sum(found["count"] for found in s.get("findings_beside_metrics") or [] if found["silencedTo"]),
            # Every critical of it is one nobody is told of: said beside the badge, as its own page says it.
            "silencedOnly": bool(s.get("silenced_only")),
        }
        if dt == "oracle":
            model["oracle"] = True
        model["status"] = _status(model)
        # Display order. A server may set "server_order" in the inventory JSON to pin its
        # position; otherwise it defaults to its position in the file (1, 2, 3 ...). The page and
        # every section of the Markdown render in this order.
        raw_order = s.get("server_order")
        model["server_order"] = int(raw_order) if isinstance(raw_order, (int, float)) else idx + 1
        models.append(model)

    models.sort(key=lambda m: (m["server_order"], str(m.get("server_id") or "")))

    # Counted by engine, not by "everything that is not Oracle": the PostgreSQL HA instances
    # would otherwise be reported as SQL Servers.
    sql = sum(1 for m in models if m.get("dbType") == "sqlserver")
    ora = sum(1 for m in models if m.get("oracle"))
    pg = sum(1 for m in models if m.get("dbType") in ("postgresql", "postgres"))
    os_only = sum(1 for m in models if m.get("osOnly"))
    health = sum(1 for m in models if m["total"] is not None)
    scope = {"servers": len(models), "sqlserver": sql, "oracle": ora, "postgresql": pg,
             "os_only": os_only, "health": health,
             # The damaged backup files inside their restore window, and the servers whose OS is not watched.
             "damaged_files": sum(len(m.get("damaged") or []) for m in models),
             "damaged_servers": sum(1 for m in models if m.get("damaged")),
             "os_unwatched": sum(1 for m in models if m.get("unwatched"))}
    return scope, models


def _ip_tag(m):
    """How an address is written on a report page: **in full, always**.

    It used to be the last two octets - `0-113` for `192.0.2.113` - which read compactly and
    cost this project a leak. An abbreviation is a string the product invents at render time, so it
    exists in **no** configuration file, and every scanner here is built from configuration: the
    showcase scrubber learns its terms from the inventory, `check-identifiers` searches the same
    terms, and gitleaks looks for secrets. All three certified a published page clean while 31 of
    these fragments sat in it, and all three were right about what they were asked.

    It is also not usable: `100-108` cannot be pasted into a ping, a connection string or a ticket,
    and two estates on different /16s produce the same fragment for different machines.

    One function so there is one answer. A narrower column is not a reason to bring the fragment
    back; `tests/reports/test_a_report_never_abbreviates_an_address.py` says so as a test.
    """
    return str(m["ip"])


#: Conditions Priority Attention already explains in its own words, with its own action. Their
#: metric rows would otherwise arrive a second time as a generic card.
_TRIAGE_OWNED_CODES = {
    "OS_SERVICE_STATUS", "BACKUP_AGE", "BACKUP_LAST_RESULT",
    "SECURITY_FAILED_LOGINS", "SECURITY_LOGIN_HEALTH",
    "STORAGE_DISK_FREE_SPACE", "OS_DISK_USAGE", "PAGE_LIFE_EXPECTANCY",
}
_SEV_FROM_SEVERITY = {"CRITICAL": "crit", "WARNING": "warn"}


def _metric_action_across(code: str, models: list) -> str:
    """What to do about ``code`` for the servers of one card: each server's sentence, worded for its
    own operating system and engine (``metric_definitions.json``), merged as a card's are."""
    from dbabrain.reports.server_report import metric_action_for  # noqa: PLC0415 - same app, avoids a cycle

    actions: list[tuple[str, str]] = []
    for model in models:
        sentence = metric_action_for(code, platform=model.get("osFamily"), db_type=model.get("dbType"))
        if sentence[0] and sentence not in actions:
            actions.append(sentence)
    return _merged_action(actions)


def _merged_action(actions: list[tuple[str, str]]) -> str:
    """One card's action from its servers' sentences: the sentence itself when they agree, else
    each one named by the platform or engine it is for (``Windows: ... Linux: ...``)."""
    if len(actions) <= 1:
        return actions[0][0] if actions else ""
    return " ".join(f"{whom}: {sentence}" if whom else sentence for sentence, whom in actions)


def _card(key: str, *, sev: str, tags: list, action: str | None = None, **values) -> dict:
    """One fleet card whose title, body and action are the page's texts (reports_config.json,
    page_texts.fleet_cards) with the values this page computed; action given means the card's
    action is computed, not a text."""
    return {
        "key": key,
        "sev": sev,
        "title": page_texts.card_text(key, "title", **values),
        "body": page_texts.card_text(key, "body", **values),
        "action": action if action is not None else page_texts.card_text(key, "action", **values),
        "tags": tags,
    }


def _named(lines: list[str], more: str = "more server(s)") -> str:
    """The servers a card names, one after another: the first of them, and how many it leaves out."""
    most = page_texts.page_rules()["fleet_cards"]["names_most"]
    return "; ".join(lines[:most]) + (f" (+{len(lines) - most} {more})" if len(lines) > most else "")


def _metric_problem_cards(models: list) -> list:
    """One card per metric condition that is true **now**, at the severity the classifier gave it.

    The overlay carries the same grouped problem list the per-server page renders
    (``metric_problems``, built by :func:`inventory_health.build_metric_problems`), so a finding
    cannot exist on one page and not the other. Findings are merged across servers by metric code
    so the section stays readable on an 18-server fleet, and every line names its server, its
    worst item and when the sample was taken.
    """
    by_code: dict[str, dict] = {}
    for model in models:
        for group in model.get("problems") or []:
            code = str(group.get("code") or "")
            if code in _TRIAGE_OWNED_CODES:
                continue
            severity = str(group.get("severity") or "")
            if severity not in _SEV_FROM_SEVERITY:
                continue
            entry = by_code.setdefault(code, {
                "label": group.get("label") or code,
                "actions": [],
                "severity": severity,
                "lines": [], "tags": [], "items": 0,
            })
            # Each server's action is worded for its own operating system and engine; one card can
            # hold a Windows host and a Linux one, so every distinct sentence is kept, with whom it
            # is for. It was the first server's sentence for all of them.
            sentence = (str(group.get("action") or ""), str(group.get("actionFor") or ""))
            if sentence[0] and sentence not in entry["actions"]:
                entry["actions"].append(sentence)
            if severity == "CRITICAL":
                entry["severity"] = "CRITICAL"
            entry["items"] += int(group.get("count") or 0)
            entry["tags"].append(_ip_tag(model))
            when = str(group.get("collectedAt") or "")
            silenced = sorted({str(item.get("silencedTo")) for item in group.get("items") or [] if item.get("silencedTo")})
            # The checks of a server nobody could read are one finding: it names each, by the error it met.
            unread = str(group["items"][0].get("detail") or "") if group.get("checks") else ""
            entry["lines"].append(
                f"{model['role']} ({model['ip']}) — {group.get('headline') or ''}"
                + (f" - {unread}" if unread else "")
                + (f" [sampled {format_display_text(when)}]" if when else "")
                # Graded as shown; its alert told lower by a severity_map.
                + (f" [silenced: alert at {', '.join(silenced)}]" if silenced else ""))

    cards = []
    debt = {code: by_code.pop(code) for code in sorted(page_rule_table.debt_metrics(page_texts.page_rules()) & set(by_code))}
    if debt:
        # One card for what the operator calls a standing debt, after everything there is to act on.
        cards.append(_card(
            "standing_debt",
            sev="info",
            tags=sorted({tag for entry in debt.values() for tag in entry["tags"]}),
            items=sum(entry["items"] for entry in debt.values()),
            servers=len({tag for entry in debt.values() for tag in entry["tags"]}),
            detail=". ".join(f"{entry['label']}: {entry['items']} on {len(entry['lines'])} server(s) - {'; '.join(entry['lines'][:3])}"
                             + (f" (+{len(entry['lines']) - 3} more)" if len(entry["lines"]) > 3 else "") for entry in debt.values()),
        ))
    for code, entry in by_code.items():
        cards.append(_card(
            "metric_problem",
            sev=_SEV_FROM_SEVERITY[entry["severity"]],
            tags=sorted(set(entry["tags"])),
            action=_merged_action(entry["actions"]),
            label=entry["label"],
            items=entry["items"],
            servers=len(entry["lines"]),
            detail=_named(entry["lines"]),
            code=code,
        ))
    return cards


def _monitoring_gap_cards(models: list) -> list:
    """Metrics that are failing, late, or produced nothing at all.

    Monitoring that stopped is not a healthy server, and until this existed nothing said so: the
    fleet page took its overall age from the freshest metric on a server, so a target could read
    "3 minutes old" with a metric that had not returned in two days.
    """
    failing, late, missing = [], [], []
    for model in models:
        freshness = model.get("freshness_detail") or {}
        if freshness.get("failed"):
            failing.append(f"{model['role']} ({model['ip']}) — "
                           + ", ".join(freshness["failed"][:6]))
        if freshness.get("late"):
            late.append(f"{model['role']} ({model['ip']}) — " + ", ".join(freshness["late"][:6]))
        not_collected = [entry["code"] for entry in freshness.get("notCollected") or []]
        if not_collected:
            missing.append(f"{model['role']} ({model['ip']}) — " + ", ".join(not_collected[:6]))

    cards = []
    if failing:
        cards.append(_card(
            "metrics_failing",
            sev="crit",
            tags=[_ip_tag(m) for m in models if (m.get("freshness_detail") or {}).get("failed")],
            count=len(failing),
            servers=_named(failing),
        ))
    if late:
        cards.append(_card(
            "metrics_overdue",
            sev="warn",
            tags=[_ip_tag(m) for m in models if (m.get("freshness_detail") or {}).get("late")],
            count=len(late),
            servers=_named(late),
        ))
    if missing:
        cards.append(_card(
            "metrics_no_evidence",
            sev="warn",
            tags=[_ip_tag(m) for m in models
                  if (m.get("freshness_detail") or {}).get("notCollected")],
            count=len(missing),
            servers=_named(missing),
        ))
    return cards


def _damaged_and_unwatched_cards(models: list) -> list:
    """The two cards of what the verdict counts beside the metrics, built before the stale servers are set aside: a
    damaged backup is the catalog's fact and an unwatched OS the inventory's switch, neither a sample."""
    cards = []
    damaged = [m for m in models if m.get("damaged")]
    if damaged:
        cards.append(_card(
            "damaged_backups", sev="crit", tags=[_ip_tag(m) for m in damaged],
            count=sum(len(m["damaged"]) for m in damaged), servers_count=len(damaged),
            servers="; ".join(f"{m['role']} ({m['ip']}) - " + "; ".join(item["said"] for item in m["damaged"][:3])
                              + (f" (+{len(m['damaged']) - 3} more)" if len(m["damaged"]) > 3 else "")
                              for m in damaged)))
    unwatched = [m for m in models if m.get("unwatched")]
    if unwatched:
        cards.append(_card(
            "os_unwatched", sev="warn", tags=[_ip_tag(m) for m in unwatched], count=len(unwatched),
            servers="; ".join(f"{m['role']} ({m['ip']}) - {m['unwatched']['said']}" for m in unwatched)))
    return cards


def build_triage(models: list) -> list:
    cards = _damaged_and_unwatched_cards(models)

    # A stale server's blocks are its last known values: one card names them with their age, and
    # none of the cards below is built from them.
    stale = [m for m in models if (m.get("freshness") or {}).get("stale")]
    if stale:
        def _last(m):
            f = m.get("freshness") or {}
            return f"last {f['asOf'][:16]}" if f.get("asOf") else "no live metrics"
        cards.append(_card(
            "stale_servers",
            sev="warn",
            tags=[_ip_tag(m) for m in stale],
            count=len(stale),
            servers="; ".join(f"{m['role']} ({m['ip']}) — {_last(m)}" for m in stale),
        ))
        models = [m for m in models if m not in stale]

    stopped = [
        (m, item)
        for m in models
        for item in ((m.get("os_health") or {}).get("services") or [])
        if str(item.get("status") or "").upper() == "CRITICAL" or str(item.get("state") or "").upper() == "NOT_FOUND"
    ]
    if stopped:
        down = [pair for pair in stopped if str(pair[1].get("status") or "").upper() == "CRITICAL"]
        cards.append(_card(
            "services_stopped",
            sev="crit" if down else "warn",
            tags=sorted({_ip_tag(m) for m, _ in stopped}),
            count=len(stopped),
            servers="; ".join(f"{m['role']} ({m['ip']}) — {item.get('name')}: {item.get('state')}"
                              for m, item in stopped),
            # The metric's own sentence, worded for each host's operating system - it said
            # "event log, service recovery settings" to a Linux host too.
            metric_action=_metric_action_across("OS_SERVICE_STATUS", [m for m, _ in stopped]),
        ))

    # Every server the posture table and its own page call red, by what the policy says of it. The card was raised on
    # a late log alone and listed whatever else was wrong there, so it once said 11 servers over a table that said 16,
    # and a server with a database nobody ever backed up was in no card.
    violated = [m for m in models if str(m["backup"].get("status") or "").upper() == "CRITICAL"]
    if violated:
        cards.append(_card(
            "backup_policy_violated",
            sev="crit",
            tags=[_ip_tag(m) for m in violated],
            count=len(violated),
            servers="; ".join(
                f"{m['role']} ({m['ip']}) — {m['backup'].get('compliant') or 0} of {m['backup'].get('eligible') or 0} "
                f"databases within policy. {'. '.join(m['backup'].get('missing') or [m['backup']['note']])}"
                for m in violated),
        ))

    # Before the aging card, because a server that is not being graded cannot appear in either of
    # the two above it, and the reader has to know that the absence is silence rather than health.
    ungraded = [m for m in models if m["backup"].get("policyConfigured") is False]
    if ungraded:
        cards.append(_card(
            "backup_not_graded",
            sev="warn",
            tags=[_ip_tag(m) for m in ungraded],
            count=len(ungraded),
            servers="; ".join(f"{m['role']} ({m['ip']}) — "
                              f"{m['backup'].get('eligible') or 0} database(s) unjudged"
                              for m in ungraded[:8]),
            more=f" (+{len(ungraded) - 8} more server(s))" if len(ungraded) > 8 else "",
        ))

    aging = [m for m in models
             if str(m["backup"].get("status") or "").upper() == "WARNING"]
    if aging:
        cards.append(_card(
            "backup_aging",
            sev="warn",
            tags=[_ip_tag(m) for m in aging],
            count=len(aging),
            servers="; ".join(f"{m['role']} ({m['ip']}) — {m['backup']['note']}" for m in aging),
        ))

    idle = [m for m in models if m["status"] == "idle"]
    if idle:
        cards.append(_card(
            "not_inventoried",
            sev="warn",
            tags=[_ip_tag(m) for m in idle],
            count=len(idle),
            servers="; ".join(f"{_ip_tag(m)} ({m['inv']})" for m in idle),
        ))

    # "No LOG required" is a policy fact, not a defect — but on a production database it is a
    # decision worth re-reading, because it means the RPO is one whole FULL cycle.
    full_only = [m for m in models
                 if (m["backup"].get("eligible") or 0)
                 and m["backup"]["cov"].startswith("Full")
                 and "LOG not required" in m["backup"]["cov"]]
    if full_only:
        cards.append(_card(
            "no_log_requirement",
            sev="warn",
            tags=[_ip_tag(m) for m in full_only],
            count=len(full_only),
            servers="; ".join(f"{m['role']} ({m['ip']}) - {m['backup']['whyNoLog']}" for m in full_only),
        ))

    # Security. A login being hammered thousands of times a day is either an attack or an
    # integration holding a dead credential; both are findings, and both were invisible here.
    # Graded by the collectors (060 failed logins, 063 password age), never by counts of the page's
    # own: a principal failing 500 times a day - the collector's WARNING - had no card at all, and
    # one at 1,200 a critical card the collector never raised.
    flagged = {"CRITICAL", "WARNING"}

    def _hammered_logins(m):
        return [p for p in (m.get("security") or {}).get("principals") or [] if p.get("status") in flagged]

    hammered = [m for m in models if _hammered_logins(m)]
    if hammered:
        worst = "crit" if any(p.get("status") == "CRITICAL" for m in hammered for p in _hammered_logins(m)) else "warn"
        cards.append(_card(
            "failed_logins",
            sev=worst,
            tags=[_ip_tag(m) for m in hammered],
            count=len(hammered),
            servers="; ".join(
                f"{m['role']} ({m['ip']}) - " + some_of(
                    (f"{p['login']}: {int(p.get('attempts') or 0):,} attempts/24h" for p in _hammered_logins(m)), 3)
                for m in hammered),
        ))

    def _old_passwords(m):
        return [p for p in (m.get("security") or {}).get("passwordsOld") or [] if p.get("status") in flagged]

    stale_pw = [m for m in models if _old_passwords(m)]
    if stale_pw:
        cards.append(_card(
            "passwords_old",
            sev="warn",
            tags=[_ip_tag(m) for m in stale_pw],
            servers="; ".join(
                f"{m['role']} ({m['ip']}) - {len(_old_passwords(m))} login(s) past "
                f"{(m.get('security') or {}).get('passwordThresholdDays') or 180} days, oldest "
                f"{int(max(p.get('age_days') or 0 for p in _old_passwords(m)))} days"
                for m in stale_pw),
        ))

    low_ple = [m for m in models if _ple_severity(m) != "OK"]
    if low_ple:
        cards.append(_card(
            "low_ple",
            sev="crit" if any(_ple_severity(m) == "CRITICAL" for m in low_ple) else "warn",
            tags=[_ip_tag(m) for m in low_ple],
            servers="; ".join(f"{m['role']} (PLE {m['ple']} · {m['sessions']} sessions)" for m in low_ple),
        ))

    # Disk severity follows the status the metric layer already computed (CRITICAL/WARNING),
    # falling back to the collected free% only when a status is absent. A near-full volume
    # (CRITICAL, e.g. 2-101 D: at 0.01%) becomes its own crit item, not a lumped warning.
    crit_disk, warn_disk = [], []
    for m in models:
        for d in m["disks"]:
            st = str(d.get("st") or "").upper()
            free = d.get("free")
            label = (f"{_ip_tag(m)} {d['m']} ({free}% free)" if free is not None
                     else f"{_ip_tag(m)} {d['m']} ({d.get('flag') or st})")
            # `sev` is the collector's verdict (_build_disks); the page's own percentages decide
            # only for a drive no collector graded. A second "or free < 10" here listed
            # a 6.45 % drive (the collector's WARNING) as critically low.
            room = d.get("room") or _disk_sev(d)
            if room == "crit":
                crit_disk.append(label)
            elif room == "warn":
                warn_disk.append(label)
    # A disk its host's own log reports errors of: one line per server, the volumes on it named.
    failing = [(m, m["failingDisk"]) for m in models if m.get("failingDisk")]
    if failing:
        cards.append(_card(
            "disk_failing",
            sev="crit" if any(found["status"] == "CRITICAL" for _m, found in failing) else "warn",
            tags=[f"{_ip_tag(m)} {', '.join(sorted(found['volumes'])) or 'volume not named'}" for m, found in failing],
            count=len(failing),
            detail="; ".join(f"{_ip_tag(m)} — {found['said']}" for m, found in failing),
        ))
    if crit_disk:
        cards.append(_card(
            "disk_critical",
            sev="crit",
            tags=crit_disk,
            count=len(crit_disk),
            detail="; ".join(crit_disk),
        ))
    if warn_disk:
        cards.append(_card(
            "disk_low",
            sev="warn",
            tags=warn_disk,
            detail="; ".join(warn_disk),
        ))

    wrong_edition = [m for m in models if (m.get("protection") or {}).get("editionFinding")]
    if wrong_edition:
        cards.append(_card(
            "wrong_edition",
            sev="warn",
            tags=[_ip_tag(m) for m in wrong_edition],
            count=len(wrong_edition),
            servers="; ".join(f"{m['role']} ({_ip_tag(m)}) — {m['protection']['editionFinding']}"
                              for m in wrong_edition),
        ))

    plain = [(m, enc) for m in models
             for enc in [(m.get("protection") or {}).get("encryption") or {}]
             if enc.get("collected") and not enc.get("error") and enc.get("total")
             and enc.get("encrypted", 0) < enc["total"]]
    if plain:
        cards.append(_card(
            "not_encrypted",
            sev="info",
            tags=[_ip_tag(m) for m, _enc in plain],
            count=len(plain),
            servers="; ".join(f"{m['role']} ({_ip_tag(m)}) — {enc['encrypted']} of {enc['total']} encrypted"
                              for m, enc in plain),
        ))

    xpcmd = [m for m in models if (m["cfg"].get("xpcmd") == 1)]
    if xpcmd:
        cards.append(_card(
            "xp_cmdshell",
            sev="info",
            tags=[_ip_tag(m) for m in xpcmd],
            servers=", ".join(f"{m['role']} ({m['ip']})" for m in xpcmd),
        ))

    standalone = [m for m in models if m["total"] and not m.get("oracle")
                  and "none_documented" in m["ha"] and "standalone" in m["ha"]]
    if standalone:
        cards.append(_card(
            "no_dr",
            sev="info",
            tags=[_ip_tag(m) for m in standalone],
            servers=", ".join(f"{m['role']} ({_ip_tag(m)})" for m in standalone),
        ))

    cards.extend(_metric_problem_cards(models))
    cards.extend(_monitoring_gap_cards(models))

    # Curated findings recorded directly in the inventory (low disk on hosts without live
    # metrics, "SQL resource not connected", stale DIFF, …). Low-disk ones are skipped — the
    # low_disk card above already covers them from the merged disk source.
    #
    # These are notes a person wrote once, not current measurements, so they sit at the bottom
    # and stay 'info'. Packing live CRITICAL findings in with them — which is what happened to
    # everything build_triage had no hand-coded card for — is how a server with 42 blocked
    # sessions reached Priority Attention as one sentence inside an informational paragraph.
    documented = []
    for m in models:
        extra = [f for f in m.get("findings", []) if not str(f).lower().startswith("low disk")]
        if extra:
            documented.append(f"{m['role']} ({_ip_tag(m)}): " + "; ".join(extra))
    if documented:
        cards.append(_card(
            "inventory_notes",
            sev="info",
            tags=[_ip_tag(m) for m in models if [f for f in m.get('findings', [])
                                                    if not str(f).lower().startswith('low disk')]],
            detail=" · ".join(documented),
        ))

    drift = [m for m in models if not m.get("oracle") and not m["cfg"].get("govMissing")
             and (m["cfg"].get("backupCompr") == 0 or m["cfg"].get("remoteDac") == 0
                  or m["cfg"].get("optAdhoc") == 0 or m["cfg"].get("costAdvice"))]
    if drift:
        cards.append(_card(
            "config_drift",
            sev="info",
            tags=[f"{len(drift)} servers", "baseline"],
            count=len(drift),
        ))

    # Order so the most severe items lead Priority Attention: crit, then warn, then info.
    return sorted(cards, key=lambda c: {"crit": 0, "warn": 1, "info": 2}.get(c["sev"], 3))


# --------------------------------------------------------------------------- #
# HTML render (inject data into the shipped template)
# --------------------------------------------------------------------------- #
def fleet_cards(cards: list) -> tuple[list, int]:
    """``(the cards of the fleet page, how many are left to the servers' own pages)``, by ``page_rules.fleet_cards``.

    The page had 60 cards, 38 of them about one to three servers, and each server's detail again under them: what is wrong
    everywhere could not be told from what is wrong somewhere. A server's finding is on its own page, which its row of the
    matrix opens; the row says how bad it is."""
    rules = page_texts.page_rules()
    shown = [card for card in cards if page_rule_table.on_the_fleet_page(
        rules, key=card["key"], severity=card["sev"], servers=len(set(card["tags"])))]
    return shown, len(cards) - len(shown)


#: What the fleet page draws of a server: its row of the matrix and the totals. The rest of the record is the server page's.
_ROW_FIELDS = ("server_id", "server_order", "ip", "role", "platform", "ramGB", "staticFields", "osOnly", "online", "total", "backup",
               "ha", "ple", "pleSev", "sessions", "disks", "failingDisk", "os_health", "freshness", "damaged", "unwatched",
               "silenced", "silencedOnly", "status", "reportUrl")


def _moment(epoch: int) -> str:
    """A stored moment in the display zone, as the rest of the page says one."""
    return format_display(datetime.datetime.fromtimestamp(epoch, tz=datetime.timezone.utc))


def fleet_alerts_over(models: list) -> tuple[list[dict], int]:
    """``(the alerts that came and went, across the estate, how many more there are)``: the worst first, the newest first among
    equals, as many as ``page_rules.alert_history.rows.fleet``. Each names its server; the others are on their servers' pages."""
    rows = [{"server_id": str(model.get("server_id") or ""), "ip": model.get("ip") or "", "reportUrl": model.get("reportUrl") or "", **row}
            for model in models for row in model.get("alerts_over") or []]
    rows.sort(key=lambda row: (-_health_model.SEVERITY_RANK[row["severity"]], -row["last"], row["server_id"], row["label"]))
    most = page_texts.page_rules()["alert_history"]["rows"]["fleet"]
    return [{**row, "firstText": _moment(row["first"]), "lastText": _moment(row["last"])} for row in rows[:most]], max(0, len(rows) - most)


def fleet_row(model: dict) -> dict:
    """One server's part of the page's data. The whole record of 77 servers was 2.3 of the page's 2.8 MB."""
    row = {name: model[name] for name in _ROW_FIELDS if name in model}
    row["backup"] = {name: (model.get("backup") or {}).get(name) for name in ("cov", "status")}
    row["cfg"] = {"warns": (model.get("cfg") or {}).get("warns")}
    host = model.get("os_health") or {}
    row["os_health"] = {"cpuPct": host.get("cpuPct"), "memPct": host.get("memPct"),
                        "services": [{"status": one.get("status")} for one in host.get("services") or []]}
    row["damaged"] = [{"said": one.get("said")} for one in model.get("damaged") or []]
    return row


def fleet_said(models: list) -> tuple[str, str]:
    """``(level, "23 of 77 servers critical, 8 of them with every alert silenced; 54 warning")``: the page in a sentence, for
    the landing page's card of it."""
    states = [model.get("status") for model in models]
    critical, warning, idle = (states.count(state) for state in ("crit", "warn", "idle"))
    quiet = sum(1 for model in models if model.get("status") == "crit" and model.get("silencedOnly"))
    said = f"{critical} of {len(models)} servers critical" + (f", {quiet} of them with every alert silenced" if quiet else "")
    said += (f"; {warning} warning" if warning else "") + (f"; {idle} with no current data" if idle else "")
    return "CRITICAL" if critical else "WARNING" if warning else "OK", said


def render_html(scope, models, triage, date_iso, report_dir=None, refused_rows=None) -> str:
    """``refused_rows``: the addresses that several servers refused (``reports.refused.for_fleet``)."""
    template = page_source.read(TEMPLATE_HTML)
    cards, left = fleet_cards(triage)
    over, over_left = fleet_alerts_over(models)
    return page_kit.inline(report_head.body("inventory", template
            .replace("__BANNER_CSS__", page_banner.CSS + restart_block.CSS)
            .replace("__RESTARTS__", restart_block.render(*restart_notice.page_restarts()))
            # The head offered three pages and never the index reports, which is how an estate
            # published fourteen of them nightly with nothing linking to any. `report_dir` is
            # optional so a caller that only wants markup still gets it - and without one the
            # filter cannot run, so the three stable siblings are offered as before.
            .replace("__PAGE_BANNER__", report_head.head(
                "database-inventory.html", snapshot_at=date_iso, state=fleet_said(models),
                held=None if report_dir is None else lambda name: (Path(report_dir) / name).exists()))
            .replace("__SNAPSHOT_DATE__", date_iso)
            # Without the spaces that lay it out for a reader of the source: a third of the page, and one is kept
            # for every build.
            .replace("__SCOPE__", json_for_html({**scope, "cards_left": left, "over_left": over_left}))
            .replace("__SERVERS__", json_for_html([fleet_row(model) for model in models], separators=(",", ":")))
            .replace("__METERS__", json_for_html(page_texts.page_rules()["meters"]))
            .replace("__ALERTS_OVER__", json_for_html(over, separators=(",", ":")))
            .replace("__REFUSED__", json_for_html([{**row, "firstText": _moment(row["first"]), "lastText": _moment(row["last"])}
                                                   for row in refused_rows or []], separators=(",", ":")))
            .replace("__PERIODS__", json_for_html({block.code: said for block in report_blocks.of("inventory") if (
                said := page_settings.block_settings().said("inventory", block.code, label=metric_label))}, separators=(",", ":")))
            .replace("__TRIAGE__", json_for_html(cards, separators=(",", ":")))))


# --------------------------------------------------------------------------- #
# Markdown render (every finding and every server, static: the page draws the estate's part of it)
# --------------------------------------------------------------------------- #
_SEV_RANK = {"crit": 0, "warn": 1, "idle": 2, "ok": 3}
_STATUS_EMOJI = {"crit": "🔴", "warn": "🟠", "ok": "🟢", "idle": "⚪"}


def _fmt(n):
    return "—" if n is None else (f"{n:,}" if isinstance(n, (int, float)) else str(n))


def _max_mem(mb):
    if mb is None:
        return "—"
    if mb == UNCAPPED_MEM_MB:
        return "∞ uncapped"
    return f"{round(mb / 1024)} GB"


def _disk_text(d: dict) -> str:
    """A drive's room, and the disk under it where the host's log reports errors of it."""
    return f"{_disk_room_text(d)} — {d['failing']}" if d.get("failing") else _disk_room_text(d)


def _disk_room_text(d: dict) -> str:
    mount = f"`{d['m']}`"
    free_gb, total_gb, free_pct = d.get("freeGB"), d.get("totalGB"), d.get("free")
    if free_gb is not None and total_gb is not None:
        capacity = f"{_fmt(free_gb)}/{_fmt(total_gb)} GB free"
        return f"{mount} {capacity} ({_fmt(free_pct)}%)" if free_pct is not None else f"{mount} {capacity}"
    if free_gb is not None:
        capacity = f"{_fmt(free_gb)} GB free (capacity unknown)"
        return f"{mount} {capacity} ({_fmt(free_pct)}%)" if free_pct is not None else f"{mount} {capacity}"
    if free_pct is not None:
        return f"{mount} {_fmt(free_pct)}%"
    return f"{mount} {d.get('flag') or 'unknown'}"


def _lowest_disk(m):
    have = [d for d in m["disks"] if d.get("free") is not None]
    if have:
        return _disk_text(min(have, key=lambda x: x["free"]))
    flagged = next((d for d in m["disks"] if d.get("flag")), None)
    return _disk_text(flagged) if flagged else "—"


def _backup_assess(m):
    """The Backup verdict, from the policy. Never "chain broken" — see dbabrain.lib.backup_policy:
    a stale LOG backup proves an RPO gap and nothing about LSN continuity, and a DBA who reads
    "broken" takes a fresh FULL that may have destroyed a working restore path."""
    bk = m["backup"]
    if bk["cov"] == "No metrics":
        return "⚪ Unverified"
    status = str(bk.get("status") or "").upper()
    if status == "CRITICAL":
        return f"🔴 Policy violated · {bk.get('compliant', 0)}/{bk.get('eligible', 0)} DB"
    if status == "WARNING":
        return f"🟠 Backups aging · {bk.get('compliant', 0)}/{bk.get('eligible', 0)} DB"
    if status == "OK":
        return f"🟢 Compliant · {bk.get('eligible', 0)} DB"
    if status == backup_policy.NOT_REQUIRED:
        return "⚪ Not required"
    return "⚪ Unverified"


def render_md(scope, models, triage, date_iso) -> str:
    # models is already ordered by server_order (build_models); keep that order in every section.
    sorted_m = list(models)
    crit = sum(1 for m in models if m["status"] == "crit")
    warn = sum(1 for m in models if m["status"] == "warn")
    idle = sum(1 for m in models if m["status"] == "idle")
    online_dbs = sum(m["online"] or 0 for m in models)

    L = ["# 🗄️ Database Inventory & Health Report\n",
         f"> **Snapshot:** {date_iso}",
         "> **Source:** `architecture/database-inventory.json` (full inventory + merged health)",
         "> **Scope note:** Lab/test VMs and credential fields excluded.\n",
         "## 📊 At a Glance\n",
         "| Servers | SQL Server / Oracle / PostgreSQL | OS only | Databases online | 🔴 Critical | 🟠 Warning | ⚪ No data |",
         "|:-------:|:-------------------------------:|:-------:|:----------------:|:-----------:|:----------:|:---------:|",
         f"| **{scope['servers']}** | {scope['sqlserver']} / {scope['oracle']} / {scope.get('postgresql', 0)} "
         f"| {scope.get('os_only', 0)} | **{online_dbs}** | **{crit}** | **{warn}** | {idle} |\n",
         "---\n",
         "## 1. 🔺 Priority Attention\n",
         "*Auto-derived from thresholds. Each item names the fix.*\n"]

    sev_label = {"crit": "### 🔴 Critical", "warn": "### 🟠 Warning", "info": "### 🔵 Notes (lower priority)"}
    last_sev = None
    n = 0
    for card in triage:
        if card["sev"] != last_sev:
            L.append("")
            L.append(sev_label.get(card["sev"], "### Notes"))
            last_sev = card["sev"]
        n += 1
        L.append(f"\n**{n}. {card['title']}**")
        L.append(card["body"])
        L.append(f"→ **Action:** {card['action']}")
    if not triage:
        L.append("- No threshold findings in the current inventory.")

    L += ["\n---\n", "## 2. 🖥️ Fleet Health Matrix\n",
          "*One row per target, sorted worst-first.*\n",
          "| Status | Server | Platform | DBs online | Backup | HA / DR | PLE | Sessions | Lowest disk | Cfg ⚠ |",
          "|:------:|--------|----------|:----------:|--------|---------|----:|---------:|-------------|:-----:|"]
    for m in sorted_m:
        dbs = "—" if m["total"] is None else f"{m['online']}/{m['total']}"
        ha_short = m["ha"].split(" · ")[0] if "FCI" in m["ha"] else (m["ha"].split(" · ")[-1])
        L.append(f"| {_STATUS_EMOJI[m['status']]} | **{m['role']}** `{m['ip']}` | {m['platform']}"
                 f"{(' · ' + str(m['ramGB']) + ' GB') if m['ramGB'] else ''} | {dbs} | {m['backup']['cov']} "
                 f"| {ha_short} | {_fmt(m['ple'])} | {_fmt(m['sessions'])} | {_lowest_disk(m)} "
                 f"| {m['cfg'].get('warns') or 0} |")

    L += ["\n---\n", "## 3. 💾 Backup & Recovery Posture\n",
          "*Last successful backup evidence within the inventory window.*\n",
          "| Server | Coverage | Last FULL | Last DIFF | Last LOG | Assessment |",
          "|--------|----------|-----------|-----------|----------|------------|"]
    for m in sorted_m:
        if not m.get("dbType"):
            continue  # No database on this host. Every engine else: Oracle and PostgreSQL were left out.
        bk = m["backup"]
        L.append(f"| **{m['role']}** `{m['ip']}` | {bk['cov']} | {bk['full'] or '—'} | {bk['diff'] or '—'} "
                 f"| {bk['log'] or '—'} | {_backup_assess(m)} |")

    L += ["\n---\n", "## 4. ⚙️ SQL Configuration Baseline\n",
          "*✓ = aligned to baseline · ✗ = deviates · ! = security review. (Oracle & uncollected hosts omitted.)*\n",
          "| Server | vCPU | MAXDOP | Cost thr. | Max mem | Backup compr. | Remote DAC | Opt. adhoc | Blocked thr. | xp_cmdshell |",
          "|--------|:----:|:------:|:---------:|:-------:|:-------------:|:----------:|:----------:|:------------:|:-----------:|"]

    def yn(v, good):
        return "—" if v is None else ("✓" if v == good else "✗")

    for m in sorted_m:
        c = m["cfg"]
        if m.get("oracle") or c.get("govMissing"):
            continue
        cost = c.get("cost")
        cost_txt = f"✗ {cost}" if c.get("costAdvice") else _fmt(cost)
        blocked = "—" if c.get("blockedThr") is None else ("✓" if c["blockedThr"] > 0 else "✗")
        xp = "—" if c.get("xpcmd") is None else ("! on" if c["xpcmd"] == 1 else "off")
        L.append(f"| **{m['role']}** `{m['ip']}` | {_fmt_cpu(c)} | {_fmt(c.get('maxdop'))} | {cost_txt} "
                 f"| {_max_mem(c.get('maxmemMB'))} | {yn(c.get('backupCompr'), 1)} | {yn(c.get('remoteDac'), 1)} "
                 f"| {yn(c.get('optAdhoc'), 1)} | {blocked} | {xp} |")

    L += ["\n---\n", "## 5. 📋 Server Detail\n"]
    for m in sorted_m:
        c = m["cfg"]
        L.append("<details>")
        L.append(f"<summary>{_STATUS_EMOJI[m['status']]} <b>{m['role']}</b> — {m['ip']} · {m['endpoint']}</summary>\n")
        L.append("| | |")
        L.append("|---|---|")
        L.append(f"| **Company** | {m['company']} |")
        L.append(f"| **Platform / OS** | {m['platform']} · {m['os']} |")
        if m.get("osOnly"):
            # No database on this host: PLE, sessions, backup and HA do not exist for it.
            L += _os_detail_rows(m)
        else:
            if m["ramGB"]:
                L.append(f"| **Host RAM** | {m['ramGB']} GB |")
            L.append(f"| **HA / DR** | {m['ha']} |")
            L.append(f"| **Backup** | {m['backup']['cov']}{(' — ' + m['backup']['note']) if m['backup']['note'] else ''} |")
            if m["ple"] is not None or m["sessions"] is not None:
                L.append(f"| **PLE / Sessions** | {_fmt(m['ple'])} / {_fmt(m['sessions'])} |")
        if not c.get("govMissing") and not m.get("oracle"):
            L.append(f"| **CPU / MAXDOP / Cost** | {_fmt_cpu(c)} / {_fmt(c.get('maxdop'))} / {_fmt(c.get('cost'))} |")
            L.append(f"| **Max / committed mem** | {_max_mem(c.get('maxmemMB'))} / {_max_mem(c.get('committedMB'))} |")
            L.append(f"| **TempDB** | {c.get('tempdb', '—')} |")
        if m["disks"]:
            disk_txt = " · ".join(_disk_text(d) for d in m["disks"])
            L.append(f"| **Disks** | {disk_txt} |")
        for line in _db_table_md(m):
            L.append(line)
        if m["dbs"]:
            L.append(f"| **Databases ({len(m['dbs'])})** | {', '.join(str(x) for x in m['dbs'])} |")
        if m.get("findings"):
            L.append(f"| **Findings** | {'<br>'.join(str(f) for f in m['findings'])} |")
        for row in m.get("detail", []):
            k, v = row[0], row[1]
            src = row[2] if len(row) > 2 else ""
            L.append(f"| **{k}** | {v}{' _(static inventory — not refreshed by metrics)_' if src == 'static' else ''} |")
        if m.get("reportUrl"):
            L.append(f"| **Metric history** | [one chart per metric item]({m['reportUrl']}) |")
        L.append(f"| **Inventory** | {m['inv']} |")
        L.append("\n</details>\n")

    L.append("*Database Inventory Report · auto-generated by dbabrain reports · "
             "source `architecture/database-inventory.json`*")
    return "\n".join(L)


def _process_text(process: dict) -> str:
    parts = [str(process.get("process") or "")]
    if process.get("cpu_percent") is not None:
        parts.append(f"CPU {process['cpu_percent']}%")
    memory_mb = process.get("memory_mb")
    if memory_mb is not None:
        parts.append(f"RAM {round(memory_mb / 1024, 1)} GB" if memory_mb >= 1024 else f"RAM {memory_mb} MB")
    return " · ".join(parts)


def _age_text(hours) -> str:
    if hours is None:
        return "—"
    if hours < 48:
        return f"{round(hours)}h"
    return f"{round(hours / 24)}d"


def _db_table_md(model: dict) -> list:
    """The per-database table for the markdown report: same columns as the HTML one."""
    rows = model.get("databases") or []
    if not rows:
        return []
    out = ["| **Databases** | recovery · size · log · protection |", "| --- | --- |"]
    for d in rows:
        size = f"{d['dataGB']} GB" if d.get("dataGB") is not None else "—"
        log = f"{d['logGB']} GB" if d.get("logGB") is not None else "—"
        used = f" ({d['logUsedPct']}% used)" if d.get("logUsedPct") is not None else ""
        checkdb = d.get("checkdb") or "—"
        out.append(
            f"| `{d['name']}` | {d.get('state') or '—'} · {d.get('recovery') or '—'} · data {size} · "
            f"log {log}{used} · compat {d.get('compat') or '—'} · {d.get('pageVerify') or '—'} · "
            f"CHECKDB {checkdb} · FULL {_age_text(d.get('fullAgeHours'))} / "
            f"DIFF {_age_text(d.get('diffAgeHours'))} / LOG {_age_text(d.get('logAgeHours'))} |"
        )
    return out


def _os_detail_rows(model: dict) -> list:
    """Server-detail rows for a host with no database: what it actually has."""
    osh = model.get("os_health") or {}
    rows = []
    if osh.get("hostname"):
        rows.append(f"| **Hostname** | {osh['hostname']} |")
    if osh.get("uptime"):
        rows.append(f"| **Uptime** | {osh['uptime']} |")
    if osh.get("cpuPct") is not None:
        cores = f"{osh['logicalCpus']} vCPU · " if osh.get("logicalCpus") else ""
        rows.append(f"| **CPU** | {cores}{osh['cpuPct']}% |")
    if osh.get("memPct") is not None:
        total = f"{osh['memTotalGB']} GB · " if osh.get("memTotalGB") else ""
        used = f"{osh['memUsedGB']} GB used · " if osh.get("memUsedGB") is not None else ""
        rows.append(f"| **Memory** | {total}{used}{osh['memPct']}% |")
    if osh.get("services"):
        rows.append("| **Services** | "
                    + "<br>".join(f"{item['name']}: {item['state']}" for item in osh["services"]) + " |")
    if osh.get("topCpu"):
        rows.append(f"| **Top process (CPU)** | {_process_text(osh['topCpu'][0])} |")
    if osh.get("topMemory"):
        rows.append(f"| **Top process (memory)** | {_process_text(osh['topMemory'][0])} |")
    if osh.get("events"):
        rows.append("| **Event log** | "
                    + "<br>".join(f"{item['log']}: {item['count']} error events" for item in osh["events"]) + " |")
    if osh.get("pendingReboot"):
        rows.append(f"| **Pending reboot** | {osh['pendingReboot']} |")
    return rows


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #
def _declare_the_pages(source: Any) -> None:
    """What the pages just written are, as rows of the store (``db.report_declaration``). They are on disk by then: a store
    that does not take the rows is said, and the next build writes them."""
    from dbabrain.db.report_declaration import ReportPagesStore

    try:
        written = ReportPagesStore(source).sync()
    except Exception as exc:  # noqa: BLE001 - see above
        print(f"WARNING: the declaration of the pages was not written to the store: {type(exc).__name__}: {exc}", file=sys.stderr)
        return
    if any(written.values()):
        print("Declared in the store: " + ", ".join(f"{count} row(s) of {table}" for table, count in written.items()))


def build_inventory_report(*, inventory: str | Path = DEFAULT_INVENTORY,
                           output_dir: str | Path = ".", date: str | None = None,
                           sqlite_path: str | Path | None = None, days: int = 7,
                           reportable_ids=None) -> dict:
    """Render the fleet report. With ``sqlite_path``, also render one metric-history page per
    server (charts over the same window) and link every server row to its page.
    ``reportable_ids`` narrows the canonical file to the servers the register still reports
    (``inventory_render.on_the_report``); ``None`` is all of them."""
    data = on_the_report(json.loads(_sealed.read_opened(Path(inventory)).decode("utf-8-sig")),
                         reportable_ids)
    stamp = date or file_stamp()
    # Displayed datetime is parsed from this file's own stamp (the YYYYMMDD_HHMMSS prefix
    # of its filename), so a snapshot served via webhost ?date= always shows the moment
    # that file belongs to — not the current wall-clock time of whoever is viewing it.
    #
    # It now carries its offset. "Snapshot 2026-09-07 07:32:56" was a wall-clock time on an
    # unnamed clock: the reader could not tell whose 07:32 it was, and could not line it up
    # against metric_results.collected_at, which is UTC.
    date_iso = label_from_file_stamp(stamp)

    scope, models = build_models(data, exclude_ip_prefixes=inventory_exclude_ip_prefixes())
    triage = build_triage(models)

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    html_path = out_dir / f"{stamp}_database-inventory-report.html"
    md_path = out_dir / f"{stamp}_database-inventory-report.md"

    server_pages: dict[str, str] = {}
    refused_rows: list[dict] = []
    if sqlite_path:
        # Imported here so the fleet report still renders from the JSON alone (no SQLite).
        from dbabrain.db.metric_store import MetricStore
        from dbabrain.reports.server_report import build_server_pages
        from dbabrain.reports import backup_restore_report

        # The fleet's backup & restore page first, so every page built after it in this run - the
        # server page, this report - finds it on disk and offers it in its banner (0.34.0).
        backup_restore_report.build_page(sqlite_path=sqlite_path, output_dir=out_dir, stamp=stamp,
                                         snapshot_date=date_iso, days=int(days))
        server_pages = build_server_pages(
            sqlite_path=sqlite_path, models=models, output_dir=out_dir, stamp=stamp,
            snapshot_date=date_iso, days=int(days),
        )
        for model in models:
            model["reportUrl"] = server_pages.get(str(model.get("server_id") or ""), "")
        settings = page_settings.load(sqlite_path)
        refused_rows = refused.for_fleet(refused.read(MetricStore(sqlite_path), settings, "inventory", now=time.time()), models, settings=settings)

    atomic_write_text(html_path, render_html(scope, models, triage, date_iso, report_dir=output_dir, refused_rows=refused_rows), made_again=True)
    atomic_write_text(md_path, render_md(scope, models, triage, date_iso), made_again=True)
    print(f"Wrote {html_path}")
    print(f"Wrote {md_path}")
    if server_pages:
        print(f"Wrote the shared metric-history page + {len(server_pages)} server series file(s)")
    if sqlite_path:
        _declare_the_pages(sqlite_path)
    return {"html": str(html_path), "md": str(md_path),
            "servers": scope["servers"], "triage_items": len(triage),
            "server_pages": len(server_pages)}
