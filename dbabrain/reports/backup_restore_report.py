"""The fleet's backup and restore pages - ``backup.html`` and ``restore.html`` (2.0.0; one page,
``backup-restore.html``, from 0.34.0).

Asked for on 2026-10-30, beside Fleet inventory, Server metrics, SLA and Index usage: every server's
backup files and every restore that used them. **Split in two on 2026-12-03** - the operator
(translated): *this page is too hard to read; I can hardly find what I need. Split it into a backup page
and a restore page; group backups and restore drills by instance, then list the databases (SQL Server)
- one row per database is too noisy; the restore part like Databasus, a calendar of days like GitHub's*.

* **backup.html** - each instance on one row (its databases folded under it, opened by a press):
  coverage, the newest full / diff / log, the copies off the host, the last restore, what is missing,
  and its entries' retention. Under them, folded, the file table every server page shares
  (``templates/backup_files.js``, :func:`backup_catalog_sections.build_fleet`) and each server's logs.
* **restore.html** - each instance's restore points as a calendar of the last year
  (:mod:`restore_calendar`: PostgreSQL and Oracle by instance, SQL Server by database), the restore
  drills grouped by the instance they restore from, and the newest restores with the files each applied.

``backup-restore.html`` is still written - a page that sends its reader to ``backup.html`` - so a link
or bookmark to it keeps working.

Today's only, like the server page's section: the catalog has no history of what it held, so a page
rebuilt for a past day is not written from today's rows.
"""

from __future__ import annotations

import functools
import json
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from typing import Any

from dbabrain.lib import backup_policy, data_sources, page_banner, page_kit, time_window
from dbabrain.db import lockdown_store
from dbabrain.lib.coerce import as_utc_datetime
from dbabrain.lib.html_json import json_for_html
from dbabrain.lib.timezone import format_offset, offset_minutes
from dbabrain.reports import backup_catalog_sections, restore_calendar, restores_table

BACKUP_PAGE = "backup.html"
RESTORE_PAGE = "restore.html"
#: The page these two replaced: written as a pointer to BACKUP_PAGE so old links keep working.
OLD_PAGE = "backup-restore.html"
#: Kept for the name the file table's tests and the server page read the page by.
PAGE_NAME = BACKUP_PAGE
TEMPLATES = Path(__file__).resolve().parent / "templates"
TEMPLATE_HTML = TEMPLATES / "backup_report.html"
RESTORE_TEMPLATE = TEMPLATES / "restore_report.html"
SERVER_TEMPLATE = TEMPLATES / "server_report.html"
# The table's code is the server page's file, one definition.
from dbabrain.reports.server_report import BACKUP_FILES_JS  # noqa: E402


def report_css() -> str:
    """The server page's stylesheet, so both pages look alike from one source: everything in its
    ``<style>`` before the banner's own block."""
    text = SERVER_TEMPLATE.read_text(encoding="utf-8")
    start = text.index("<style>") + len("<style>")
    return text[start:text.index("__BANNER_CSS__", start)].strip("\n")


def logs_file_name(server_id: str) -> str:
    """A server's log backups, beside the page (0.41.0, 1.393): ``backup-restore-logs_<slug>.json``."""
    from dbabrain.reports.server_report import _slug

    return f"backup-restore-logs_{_slug(server_id)}.json"


# --------------------------------------------------------------------------- #
# What both pages print
# --------------------------------------------------------------------------- #
def _local(value, *, minutes: int | None = None) -> str:
    """One of dbabrain's own moments (UTC) in the configured clock, to the minute and labelled - as the
    file table prints them (``when()`` in the page's script); ``-`` when there is none."""
    moment = restore_calendar._instant(value)
    if moment is None:
        return "-"
    minutes = offset_minutes() if minutes is None else minutes
    return escape(f"{(moment + timedelta(minutes=minutes)):%Y-%m-%d %H:%M} {format_offset(minutes)}")


def _toggle(group: str, count: int, what: str) -> str:
    return (f'<button type="button" class="btn btn-sm btn-ghost-secondary br-toggle" data-group="{escape(group)}" '
            f'aria-expanded="false" title="Show the {count} {what}">{count} {what}</button>')


def _folded(rows: list[str], what: str, head: str) -> str:
    """Rows that are history - a drill no longer configured, a server no longer in the register: kept, under
    their table, never among the live ones (0.41.0, 1.395)."""
    return (f"<details class='br-gone'><summary>{len(rows)} {what} - history, not counted above</summary>"
            f"<div class='table-responsive'><table class='table table-sm br-tbl'><thead>{head}</thead>"
            f"<tbody>{''.join(rows)}</tbody></table></div></details>") if rows else ""


# --------------------------------------------------------------------------- #
# backup.html - backups by instance
# --------------------------------------------------------------------------- #
_BACKUP_HEAD = ("<tr><th>Instance / database</th><th>Coverage</th><th>Newest full</th>"
                "<th>Newest diff / incr.</th><th>Newest log</th><th>Copied off host</th><th>Last restored</th>"
                "<th>Missing</th><th>Retention</th></tr>")


def _short(text: str) -> str:
    """``1209600s (14.0 days)`` as ``14.0 days``: the seconds are for the record, the days are for reading."""
    import re

    return re.sub(r"\b\d+s \(([^)]+)\)", r"\1", str(text or ""))


def _retention_cell(retention: list[dict]) -> str:
    """An instance's entries' retention and point-in-time reach, each distinct pair once (an instance's
    FULL, DIFF and LOG entries mostly keep the same window); every entry by name in the cell's title."""
    if not retention:
        return "<td>-</td>"
    pairs: dict[tuple[str, str], int] = {}
    for r in retention:
        key = (_short(r["windows"]), _short(r["reach"]))
        pairs[key] = pairs.get(key, 0) + 1
    title = "; ".join(f"{r['backupId']}: {r['windows']} - point-in-time reach {r['reach']}" for r in retention)
    lines = "".join(f"<div>{escape(windows)}<span class='br-note'> - reach {escape(reach)}"
                    f"{f' ({n} entries)' if n > 1 else ''}</span></div>" for (windows, reach), n in pairs.items())
    return f"<td class='br-wrap' title='{escape(title)}'>{lines}</td>"


#: What each coverage state reads as, and its colour. ``undrilled`` is not a warning colour: every backup
#: is there and nothing failed - the operator, 2026-12-08, read "incomplete" as a failing backup.
_COVERAGE_BADGE = {
    "complete": ("complete", "bg-green-lt"),
    "undrilled": ("backed up - not drilled yet", "bg-azure-lt"),
    "incomplete": ("backup missing", "bg-orange-lt"),
}


def _coverage_cell(status: str, note: str = "") -> str:
    text, badge = _COVERAGE_BADGE.get(status, (status, "bg-secondary-lt"))
    return f"<td><span class='badge {badge} st-{escape(status)}'>{escape(text)}</span>{note}</td>"


def _no_log_note(c: dict) -> str:
    """Why a database is asked for no log: SIMPLE recovery, or backed up by an export."""
    if str(c.get("recovery_model") or "").upper() == "SIMPLE":
        return " <span class='br-note'>SIMPLE recovery: no log</span>"
    if c.get("backed_up_by") == "export":
        return " <span class='br-note'>export dump: no log backups</span>"
    return ""


def _db_row(c: dict, *, group: str = "", minutes: int) -> str:
    levels_note = _no_log_note(c)
    hidden = f" class='br-db' data-of='{escape(group)}' hidden" if group else " class='br-db'"
    name = escape(c["database_name"] or "-")
    return (f"<tr{hidden}><td class='br-name'>{name}{levels_note}</td>"
            f"{_coverage_cell(c['status'])}"
            f"<td>{_local(c.get('newest_full'), minutes=minutes)}</td><td>{_local(c.get('newest_diff'), minutes=minutes)}</td>"
            f"<td>{_local(c.get('newest_log'), minutes=minutes)}</td><td>{c['offloaded']} of {c['files']}</td>"
            f"<td>{_local(c.get('last_restored'), minutes=minutes)}</td>"
            f"<td class='br-wrap'>{escape('; '.join(c['missing']) or '-')}</td><td></td></tr>")


def _stalest(rows: list[dict], key: str) -> tuple[str | None, str]:
    """The oldest of the databases' newest ``key`` - the one an instance's row has to show, since every
    other database has one at least as new - and that database's name; a database with none wins."""
    without = [r for r in rows if not r.get(key)]
    if without:
        return None, without[0]["database_name"]
    oldest = min(rows, key=lambda r: str(r[key]))
    return oldest[key], oldest["database_name"]


def _instance_rows(server: str, rows: list[dict], retention: list[dict], *, minutes: int) -> str:
    """One instance: its row (the weakest of its databases in each column, so nothing is hidden by the
    fold), then its databases folded under it, then its entries' retention."""
    group = f"bk-{server}"
    incomplete = [r for r in rows if r["status"] != "complete"]
    engine = escape(", ".join(sorted({str(r.get("engine") or "") for r in rows})))
    many = len(rows) > 1

    def stalest_cell(key: str) -> str:
        value, name = _stalest(rows, key)
        if not any(r.get(key) for r in rows):
            return "<td>-</td>"
        who = f"<div class='br-note'>{'none in ' if value is None else 'oldest: '}{escape(name or '-')}</div>" if many else ""
        return f"<td>{_local(value, minutes=minutes)}{who}</td>"

    missing: dict[str, int] = {}
    for r in rows:
        for item in r["missing"]:
            missing[item] = missing.get(item, 0) + 1
    missing_text = "; ".join(f"{item} ({n} of {len(rows)} databases)" if many else item
                             for item, n in missing.items()) or "-"
    # The instance reads as its worst database; the count says how many are in that state, so
    # "2 of 7" never stands alone as a number to guess at.
    status = min((r["status"] for r in rows), key=backup_catalog_sections.COVERAGE_ORDER.index)
    worst = [r for r in incomplete if r["status"] == status]
    note = (f" <span class='br-note'>{len(worst)} of {len(rows)} databases</span>" if many and incomplete else "")
    toggle = _toggle(group, len(rows), "databases") if many else ""
    own_note = "" if many else _no_log_note(rows[0])
    head = (f"<tr class='br-inst'><td class='br-name'><b>{escape(server)}</b> <span class='badge bg-secondary-lt'>{engine}</span> {toggle}{own_note}</td>"
            f"{_coverage_cell(status, note)}{stalest_cell('newest_full')}{stalest_cell('newest_diff')}"
            f"{stalest_cell('newest_log')}<td>{sum(r['offloaded'] for r in rows)} of {sum(r['files'] for r in rows)}</td>"
            f"<td>{_local(max((r['last_restored'] for r in rows if r['last_restored']), default=None), minutes=minutes)}</td>"
            f"<td class='br-wrap'>{escape(missing_text)}</td>{_retention_cell(retention)}</tr>")
    body = "".join(_db_row(r, group=group, minutes=minutes) for r in rows) if many else ""
    return f"<tbody class='br-group'>{head}{body}</tbody>"


def render_backups(catalog, *, recovery_models: dict[tuple[str, str], str] | None = None,
                   servers: set[str] | None = None, minutes: int | None = None) -> str:
    """The *Backups by instance* section: :func:`backup_catalog_sections.build_coverage` per database,
    shown per instance - what a restore needs (a full, log or WAL backups - none for a database in SIMPLE
    recovery -, a copy off the host, a drill) and each entry's retention (1.233, 1.252, 1.396)."""
    minutes = offset_minutes() if minutes is None else minutes
    coverage = backup_catalog_sections.build_coverage(catalog.coverage(), recovery_models=recovery_models)
    retention = backup_catalog_sections.build_retention(catalog.retention_by_entry())
    registered = {s.lower() for s in servers} if servers is not None else None
    by_server: dict[str, list[dict]] = {}
    for c in coverage:
        by_server.setdefault(c["server_id"], []).append(c)
    live, gone = [], []
    for server in sorted(by_server, key=str.lower):
        rows = sorted(by_server[server], key=lambda r: (backup_catalog_sections.COVERAGE_ORDER.index(r["status"]),
                                                        str(r["database_name"]).lower()))
        if registered is None or server.lower() in registered:
            live.append(_instance_rows(server, rows, [r for r in retention if str(r["server"]) == server],
                                       minutes=minutes))
        else:
            gone += [_db_row(r, minutes=minutes).replace("<td class='br-name'>", f"<td class='br-name'>{escape(server)} / ", 1)
                     for r in rows]
    table = ("<div class='table-responsive'><table class='table table-sm br-tbl'>"
             f"<thead>{_BACKUP_HEAD}</thead>{''.join(live)}</table></div>" if live
             else "<p class='br-empty'>The catalog holds no backup yet.</p>")
    return (
        "<section class='br-sec' id='backups'><h2>Backups by instance</h2>"
        "<p class='subtitle'>One row per instance, showing its weakest database in each column - the oldest of "
        "their newest backups, what any of them lacks; press the number of databases to list them. Coverage says "
        "what the held backups cover, not whether a backup run failed. <b>Complete</b>: a full, log or WAL backups "
        "(none for a database in SIMPLE recovery or backed up by an export - exp / expdp), a copy off the host and a "
        "restore drill. <b>Backed up - not drilled yet</b>: every backup is there, no restore of them proven yet. "
        "<b>Backup missing</b>: a kind of backup or its copy is not there, named under Missing. "
        "Retention: what the instance's backup entries keep and how far back point-in-time recovery reaches; point at it "
        "for each entry.</p>"
        f"{table}{_folded(gone, 'database(s) of servers no longer in the register', _BACKUP_HEAD)}</section>")


# --------------------------------------------------------------------------- #
# restore.html - restore points, drills, restores
# --------------------------------------------------------------------------- #
def _units(rows: list[dict]) -> list[tuple[str, str, bool, list[dict]]]:
    """``(name, engine, cumulative, rows)`` per calendar: SQL Server by database, any other engine by
    instance - a PostgreSQL base backup and its WAL are the whole cluster's, an RMAN backup the instance's."""
    engine = next((str(r.get("engine") or "") for r in rows if r.get("engine")), "")
    if engine != "sqlserver":
        return [("", engine, False, rows)]
    by_db: dict[str, list[dict]] = {}
    for row in rows:
        by_db.setdefault(str(row.get("database_name") or ""), []).append(row)
    return [(name, engine, True, by_db[name]) for name in sorted(by_db, key=str.lower)]


def instance_databases(collected: dict[tuple[str, str], str] | None, *,
                       exempt: Iterable[str] = ()) -> dict[str, list[str]] | None:
    """``{server_id: [database, ...]}`` - each SQL Server's databases as ``DATABASE_CONFIG`` last read them
    (``_recovery_models``'s rows: a database created appears by the next daily read, one dropped is gone three
    days later), less the ones no backup is asked of (``exempt``: ``reports_config.json``
    ``backup_exempt_databases.sqlserver``, never a list in code - the operator, 2026-12-10). ``None`` when the
    metric store could not be read. Server ids are matched without case; the first spelling read is kept."""
    if collected is None:
        return None
    skip = {str(name).strip().lower() for name in exempt}
    servers: dict[str, str] = {}
    found: dict[str, dict[str, str]] = {}
    for server, database in collected:
        name = str(database or "").strip()
        if not name or name.lower() in skip:
            continue
        key = servers.setdefault(str(server).lower(), str(server))
        found.setdefault(key, {}).setdefault(name.lower(), name)
    return {server: sorted(names.values(), key=str.lower) for server, names in found.items()}


def _on_instance(server: str, on_instance: dict[str, list[str]] | None) -> list[str] | None:
    if on_instance is None:
        return None
    return next((names for key, names in on_instance.items() if key.lower() == server.lower()), None)


def _database_count(server: str, backed_up: int, on_instance: dict[str, list[str]] | None) -> str:
    """``2 / 3 databases``: the calendars drawn over the databases the instance itself reported (the operator,
    2026-12-09: *"2 databases" should say 2 of how many*). A count that was not read is said, not guessed."""
    names = _on_instance(server, on_instance)
    if names is None:
        return (f"<span class='br-note' title='The instance reported no database list (DATABASE_CONFIG) in the last 3 "
                f"days'>{backed_up} / ? databases</span>")
    return (f"<span class='br-note' title='{backed_up} with a backup in the catalog, of the {len(names)} databases "
            f"the instance reported (DATABASE_CONFIG, last 3 days) that a backup is asked of'>"
            f"{backed_up} / {len(names)} databases</span>")


def not_backed_up(server: str, backed_up: Iterable[str], on_instance: dict[str, list[str]] | None) -> list[str]:
    """The databases an instance reported that no backup in the catalog is of - by name, in its own spelling
    (the operator, 2026-12-10: *show the MSSQL databases no backup runs for, each name is enough*)."""
    held = {str(name).lower() for name in backed_up}
    return [name for name in (_on_instance(server, on_instance) or []) if name.lower() not in held]


def _missing_line(names: list[str]) -> str:
    """In the card's header, beside the count it explains (the operator, 2026-12-11: *put it up there, by the
    1 / 2 databases*): under the calendars it sat after a row of them, where the eye had stopped looking."""
    if not names:
        return ""
    return (f"<span class='rp-missing' title='Reported by the instance (DATABASE_CONFIG, last 3 days); no backup of it "
            f"in the catalog - a backup outside dbabrain (an Agent job) is not counted'><span class='rp-missing-head'>No dbabrain backup ({len(names)}):</span> "
            f"{escape(', '.join(names))}</span>")


# --------------------------------------------------------------------------- #
# RPO and RTO - each database's and the instance's, beside its calendar (1.568)
# --------------------------------------------------------------------------- #
def _when(moment: datetime | None, minutes: int) -> str:
    return f"{moment + timedelta(minutes=minutes):%d %b %H:%M}" if moment is not None else ""


def _badge(text: str, state: str, title: str) -> str:
    colour = {"ok": "green", "warn": "yellow", "critical": "red"}.get(state, "secondary")
    return f"<span class='badge bg-{colour}-lt rp-obj' title='{escape(title)}'>{escape(text)}</span>"


@functools.lru_cache(maxsize=256)
def _configured_gap(windows: tuple) -> int | None:
    """:func:`time_window.longest_gap_seconds`, once per set of schedules - an instance's databases share theirs."""
    return time_window.longest_gap_seconds(list(windows))


def _has_log(rows: list[dict]) -> bool:
    """Whether the unit's catalog holds a log of its own - one no full or diff run wrote (2.2, 1.638): an RMAN level 0
    or 1 archives the redo of its own run beside it, which makes the backup consistent and carries no point in time
    past it. Read as a log stream, such an instance was held to the LOG rule of an RPO it has no job for."""
    bases = {row.get("backup_run_id") for row in rows if not backup_catalog_sections.is_log(row)}
    return any(backup_catalog_sections.is_log(row) and (row.get("backup_run_id") is None
                                                       or row.get("backup_run_id") not in bases) for row in rows)


def _unit_jobs(schedule: list[dict], *, name: str, has_log: bool) -> list[dict]:
    """The active backup jobs that cover one unit - a log job only when it has logs of its own."""
    return [job for job in schedule if job["window"] is not None
            and (job["databases"] is None or not name or name.lower() in job["databases"])
            and (has_log or not job.get("log"))]


def unit_rpo_seconds(rows: list[dict], *, name: str, schedule: list[dict]) -> float | None:
    """A unit's configured RPO - the longest gap its schedules allow between two restore points (:func:`_rpo`'s
    ``seconds``); ``None`` when no active job covers it. What today's day on the calendar is judged up to: now less
    it (the operator, 2026-12-16)."""
    jobs = _unit_jobs(schedule, name=name, has_log=_has_log(rows))
    return _configured_gap(tuple(job["window"] for job in jobs)) if jobs else None


def _redo_records(catalog: Any, server: str) -> list:
    """``[(moment, threads)]`` - the redo threads each run of ``server`` found on its source (2.6.0.4), each moment a
    UTC datetime; none for a catalog that keeps no such record."""
    reader = getattr(catalog, "redo_thread_records", None)
    if not callable(reader):
        return []
    return [(at, threads) for text, threads in reader(server_id=server) if (at := as_utc_datetime(text)) is not None]


def _rpo(rows: list[dict], *, server: str, name: str, engine: str, cumulative: bool, now: datetime,
         minutes: int, policy: dict, schedule: list[dict], redo: list | None = None) -> dict:
    """A unit's RPO as it is configured (the operator, 2026-12-11: *RPO is the log backup's config - 900s for
    one database - not what the catalog measured*): the longest gap the schedules of the active backup jobs that cover it
    allow between two restore points - every 900s where a log job takes it, a day or more where only full and diff
    do (a database in SIMPLE recovery). When its newest restorable point is older than that and than
    ``backup_policy.json``'s warning limit - the LOG rule when it has logs, else the data backup rule - the badge
    says how old ("now ...s"), coloured by that rule; the gaps the catalog measured are in its title. Every number
    is read when the page is built - the schedules, the policy, the catalog - so a changed config or a new drill
    shows on the next one."""
    point = restore_calendar.recovery_point(rows, engine=engine, cumulative=cumulative, redo=redo)
    has_log = _has_log(rows)
    warn, critical = backup_policy.rpo_limits(policy, server_id=server, database=name, has_log=has_log)
    limits = ", ".join(part for part in (f"warning past {warn:g} h" if warn is not None else "",
                                          f"critical past {critical:g} h" if critical is not None else "") if part)
    rule = f"backup_policy.json {'LOG' if has_log else 'data backup'} rule: {limits or 'no limit stated'}"
    jobs = _unit_jobs(schedule, name=name, has_log=has_log)
    configured = _configured_gap(tuple(job["window"] for job in jobs)) if jobs else None
    plan = ", ".join(f"{job['backup_id']}/{job['job']} every {_span(job['window'].repeat_interval)}"
                     + (f" in {job['window'].from_hour:02d}-{job['window'].to_hour:02d} h"
                        if job["window"].from_hour is not None and job["window"].to_hour is not None else "")
                     for job in jobs)
    since = max(0.0, (now - point["at"]).total_seconds()) if point is not None else None
    hours = since / 3600 if since is not None else None
    objective = critical * 3600 if critical is not None else None
    # The objective is the policy's critical limit (the operator, 2026-12-11: *these RPO, RTO are the drill's; the
    # objective can differ*): a schedule that allows more than it misses the objective before anything fails.
    state = ("critical" if point is None or configured is None else
             "critical" if objective is not None and configured > objective else
             "critical" if critical is not None and hours > critical else
             "warn" if warn is not None and hours > warn else "ok" if (warn is not None or critical is not None) else "")
    # Late by the policy's own limit, not a factor of this page's: past its warning, the age is said.
    late = since is not None and warn is not None and since > max(warn * 3600, configured or 0.0)
    text = f"RPO {_span(configured)}" + (f" now {_span(since)}" if late or configured is None and since is not None else "")
    how = (f"Configured: up to {_span(configured)} of changes lost - the longest gap the schedules allow ({plan})."
           if configured is not None else "Configured: no active backup job in restore_config.json covers it.")
    if point is None:
        now_text = " Now: no backup in the catalog can be restored today."
    else:
        w = restore_calendar.words(engine)
        kind = w["log"] if point["by"] == "log" else (w.get("dump", "dump") if point["by"] == "dump" else "backup")
        gaps = point["gaps"]
        now_text = (f" Now: the newest point a restore reaches is {_when(point['at'], minutes)} "
                    f"({format_offset(minutes)}), a {kind}, {_span(since)} ago"
                    + (f"; since the {w['full']} of {_when(point['base'], minutes)} the catalog holds {len(gaps)} gaps "
                       f"between points, fewest {_span(min(gaps))}, most {_span(max(gaps))}" if gaps else "") + ".")
    return {"seconds": configured, "late": late, "state": state, "text": text, "objective": objective,
            "has_log": has_log,
            "title": f"{how}{now_text} Objective: {_span(objective)} ({rule})."}


def _span(seconds: float | None) -> str:
    """``360s``, ``7,200s``: RPO and RTO in seconds, every one (the operator, 2026-12-11: *show it all in seconds -
    6 min = 360 seconds*), so two of them compare at a glance and with the SLA's ``rto_target_seconds``."""
    return "-" if seconds is None else f"{round(seconds):,}s"


def _predict(parts: dict | None, most_logs: int) -> dict | None:
    """The RTO to expect, from one measured restore's steps (the operator, 2026-12-11: *max = full + diff + log /
    files x the most files in 24 h*): its copy's, full's and diff's own times, and its logs' average - a failure
    right after a base needs no log (the fewest), one just before the next base every log since (``most_logs``)."""
    if not parts:
        return None
    per_log = parts["logs"] / parts["n"] if parts["n"] else 0.0
    low = (parts["copy"] or 0.0) + parts["full"] + parts["diff"]
    return {"low": low, "high": low + per_log * most_logs, "per_log": per_log, "most_logs": most_logs, **parts}


def _rto(times: list[tuple[float, dict]], *, target: float | None, minutes: int, scope: str, part: str,
         predicted: dict | None, copy_of: str | None = None) -> dict:
    """A measured RTO - ``times``: ``(seconds, run)`` for every successful restore of ``scope``, oldest first; the
    newest one's - and the range to expect (:func:`_predict`), against the SLA's restore drill target."""
    goal = f"target {_span(target)} (sla_policies.json, restore_drill)" if target else "no RTO target in sla_policies.json"
    if not times:
        return {"state": "", "text": "RTO -",
                "title": f"Not measured: no successful restore of {scope} is recorded in the catalog. {goal}."}
    last, run = times[-1]
    high = predicted["high"] if predicted else last
    state = ("critical" if last > target else "warn" if high > target else "ok") if target else ""
    spread = (f" ({_span(predicted['low'])}-{_span(predicted['high'])})"
              if predicted and _span(predicted["low"]) != _span(predicted["high"]) else "")
    # A database's own time carries its share of the copy, not the whole restore's.
    copy = run["parts"][copy_of]["copy"] if copy_of is not None else run.get("copy")
    copied = (f" - its copy and decryption from the repository {_span(copy)} included" if copy
              else " - the copy before its run row is not in the record (a restore before its START line was kept)"
              if copy is None else "")
    how = ""
    if predicted:
        how = (f" To expect: {_span(predicted['low'])} for a failure right after a base (copy "
               f"{_span(predicted['copy']) if predicted['copy'] is not None else 'not recorded'} + full "
               f"{_span(predicted['full'])} + diff {_span(predicted['diff'])}) up to {_span(predicted['high'])} just "
               f"before the next one (+ {predicted['most_logs']} logs, the most after one base since the full, at "
               f"{_span(predicted['per_log'])} each - {predicted['n']} took {_span(predicted['logs'])}).")
    whole = run.get("whole")
    after = (f" After the databases were back: the check of every one {_span(run.get('check'))}, the clearing of "
             f"the plain files {_span(run.get('clear'))}; the whole job took {_span(whole)}." if whole else "")
    return {"state": state, "text": f"RTO {_span(last)}{spread}",
            "title": f"Last restore: {part} took {_span(last)}{copied} - {run.get('restore_id') or 'restore'} run "
                     f"{run.get('restore_run_id')}, {_when(run['begin'], minutes)} ({format_offset(minutes)}), onto "
                     f"{run.get('target_server_id') or '?'}.{how}{after} {goal}."}


def _online_runs(online: list[dict], server: str) -> dict[int, dict]:
    """``{run id: {run fields, "back": {database: seconds after the restore began}, "own": {database: seconds},
    "parts": {database: {copy, full, diff, logs: seconds, n: logs applied}}}}`` for one source instance.

    A restore began at its job's START (``job_started_at``) - the copy and decryption from the repository come
    before its run row (the operator, 2026-12-11: *count the copy and decryption too*) - and restores its databases
    one after another. Each one's own time is its share of the copy, by its files' bytes, and the stretch from the
    one before it back (or the copy's end, for the first) to its own last step applied, split at its full's and
    diff's end."""
    runs: dict[int, dict] = {}
    for row in online:
        if str(row.get("source_server_id") or "").lower() != server.lower():
            continue
        opened = restore_calendar._instant(row.get("started_at"))
        back = restore_calendar._instant(row.get("online_at"))
        if opened is None or back is None:
            continue
        began = restore_calendar._instant(row.get("job_started_at"))
        copy = max(0.0, (opened - began).total_seconds()) if began is not None else None
        ended = restore_calendar._instant(row.get("ended_at"))
        run = runs.setdefault(int(row["restore_run_id"]), {
            **row, "start": opened, "begin": began or opened, "copy": copy, "back": {}, "own": {}, "parts": {},
            "steps": {}, "bytes": {},
            "whole": (ended - began).total_seconds() if began is not None and ended is not None else None,
            "check": row.get("check_seconds"), "clear": row.get("clear_seconds")})
        name = str(row.get("database_name") or "")
        run["back"][name] = (copy or 0.0) + max(0.0, (back - opened).total_seconds())
        after = {key: restore_calendar._instant(row.get(key)) for key in ("full_at", "diff_at")}
        run["steps"][name] = ({key: (copy or 0.0) + (moment - opened).total_seconds() if moment else None
                               for key, moment in after.items()}, int(row.get("logs") or 0))
        run["bytes"][name] = (row.get("db_bytes"), row.get("run_bytes"))
    for run in runs.values():
        before = run["copy"] or 0.0
        for name, seconds in sorted(run["back"].items(), key=lambda pair: pair[1]):
            mine, whole = run["bytes"][name]
            share = (None if run["copy"] is None else
                     run["copy"] * (float(mine) / float(whole)) if mine and whole else run["copy"] / len(run["back"]))
            ends, logs = run["steps"][name]
            full_end = ends["full_at"] if ends["full_at"] is not None else before
            diff_end = ends["diff_at"] if ends["diff_at"] is not None else full_end
            run["own"][name] = (share or 0.0) + max(0.0, seconds - before)
            run["parts"][name] = {"copy": share, "full": max(0.0, full_end - before),
                                  "diff": max(0.0, diff_end - full_end), "logs": max(0.0, seconds - diff_end), "n": logs}
            before = seconds
    return runs


def _rpo_head(rpos: dict[str, dict], names: list[str]) -> str:
    """The instance's RPO: its databases grouped by their configured RPO (the operator, 2026-12-11: *with two of
    five in SIMPLE, show them apart - 900s for these, 86,400s for those*); one value for all says just that."""
    groups: dict[str, list[str]] = {}
    for name in names:
        groups.setdefault(_span(rpos[name]["seconds"]), []).append(name)
    worst = max(rpos.values(), key=lambda r: ({"critical": 2, "warn": 1}.get(r["state"], 0),
                                              r["seconds"] if r["seconds"] is not None else float("inf")))
    late = [name for name in names if rpos[name]["late"] or rpos[name]["seconds"] is None]
    if len(groups) == 1:
        text = f"RPO {next(iter(groups))}"
    else:
        ordered = sorted(groups.items(), key=lambda pair: (pair[0] == "-", float(pair[0].rstrip("s").replace(",", "")
                                                                                if pair[0] != "-" else 0)))
        # The databases set apart are named; the largest group, when it is more than a few, is counted ("the
        # other 12") - the names are in the title.
        largest = max(groups, key=lambda value: len(groups[value]))
        text = "RPO " + " · ".join(
            f"{value}: the other {len(group)}" if value == largest and len(group) > 3
            else f"{value}: {', '.join(sorted(group, key=str.lower))}" for value, group in ordered)
    if late:
        text += f" · late: {', '.join(sorted(late, key=str.lower))}"
    title = " ".join(f"{name}: {rpos[name]['title']}" for name in sorted(names, key=str.lower))
    return _badge(text, worst["state"], title)


def _after_badge(run: dict) -> str:
    """What the last restore did after its databases were back, outside the RTO (the operator, 2026-12-11: *RTO
    5,585s is fine, but show how long the check took and the clearing of the files too*): the check of every
    database and the clearing of the plain files, and the whole job. Nothing when its lines do not say."""
    if run.get("check") is None and run.get("clear") is None:
        return ""
    parts = [f"check {_span(run['check'])}" if run.get("check") is not None else "",
             f"clear files {_span(run['clear'])}" if run.get("clear") is not None else ""]
    title = (f"After the databases were back - not in the RTO: the check of every restored database (can it be "
             f"opened, is it consistent) and the deletion of the plain backup files on the target. Run "
             f"{run.get('restore_run_id')}; the whole job took {_span(run.get('whole'))}.")
    return (f"<span class='badge bg-secondary-lt rp-obj' title='{escape(title, quote=True)}'>"
            f"{escape(' · '.join(part for part in parts if part))} · job {escape(_span(run.get('whole')))}</span>")


def _objective_badge(rpos: dict[str, dict], names: list[str], target: float | None) -> str:
    """The objectives, apart from what the schedules and the drills give (the operator, 2026-12-11: *these RPO, RTO
    are the drill's; the RPO, RTO objective can differ*): the RPO objective is ``backup_policy.json``'s critical
    limit - the LOG rule's for a database with logs, the data backup rule's for one without (SIMPLE recovery) - and
    the RTO objective the restore drill SLA's ``rto_target_seconds``."""
    groups: dict[str, list[str]] = {}
    for name in names:
        rpo = rpos[name]
        groups.setdefault(f"{_span(rpo['objective'])} ({'log' if rpo['has_log'] else 'no log'})"
                          if len(names) > 1 else _span(rpo["objective"]), []).append(name)
    rpo_text = " / ".join(groups)
    title = ("RPO objective: " + "; ".join(f"{value} for {', '.join(sorted(group, key=str.lower)) or 'the instance'}"
                                            for value, group in groups.items())
             + " - backup_policy.json's critical limit. RTO objective: "
             + (f"{_span(target)} - sla_policies.json, restore_drill rto_target_seconds." if target else "none stated."))
    return (f"<span class='badge bg-secondary-lt rp-obj' title='{escape(title, quote=True)}'>"
            f"Objective RPO {escape(rpo_text)} · RTO {escape(_span(target))}</span>")


def _objectives(server: str, units: list, runs: dict[int, dict], *, now: datetime, minutes: int,
                policy: dict, target: float | None, schedule: list[dict], redo: list | None = None
                ) -> tuple[str, dict[str, str]]:
    """The instance's line (its databases' RPOs; its RTO: every database it backs up back in one restore) and
    each database's own (SQL Server); a PostgreSQL or Oracle instance is one unit, its line the card's."""
    lines: dict[str, str] = {}
    rpos: dict[str, dict] = {}
    names = [name for name, _e, _c, _r in units]
    ordered = sorted(runs.values(), key=lambda run: run["begin"])
    # RTO only where the instance has been restored (the operator, 2026-12-11: *an instance with a restore drill,
    # show it*): one never restored carries no RTO at all; a database of a restored instance with none of its own
    # says "RTO -".
    drilled = bool(ordered)
    predictions: dict[str, dict | None] = {}
    for name, engine, cumulative, rows in units:
        rpo = _rpo(rows, server=server, name=name, engine=engine, cumulative=cumulative, now=now, minutes=minutes,
                   policy=policy, schedule=schedule, redo=redo)
        rpos[name] = rpo
        point = restore_calendar.recovery_point(rows, engine=engine, cumulative=cumulative, redo=redo)
        most_logs = int((point or {}).get("most_logs") or 0)
        if name:
            times = [(run["own"][name], run) for run in ordered if name in run["own"]]
            predictions[name] = _predict(times[-1][1]["parts"][name] if times else None, most_logs)
            rto = _rto(times, target=target, minutes=minutes, scope=name, predicted=predictions[name], copy_of=name,
                       part=f"{name}'s own restore (its share of the copy, by its files' bytes, and from the database "
                            "before it back to its last step applied)")
        else:
            times = [(max(run["back"].values()), run) for run in ordered]
            newest = times[-1][1] if times else None
            last_db = max(newest["back"], key=newest["back"].get) if newest else None
            rto = _rto(times, target=target, minutes=minutes, scope=server,
                       predicted=_predict(newest["parts"][last_db] if newest else None, most_logs),
                       part="the restore, its start to its last step applied")
        lines[name] = _badge(rpo["text"], rpo["state"], rpo["title"]) + (
            _badge(rto["text"], rto["state"], rto["title"]) if drilled else "")
        if not name and times:
            lines[name] += _after_badge(times[-1][1])
    if not names or names == [""]:
        return lines.get("", "") + _objective_badge(rpos, [""], target), {}
    # The instance: the restores that brought back the most of its databases; its RTO is when the last of them
    # was back, its range the sum of theirs (one after another). Fewer than all are said, never stretched.
    most = max((len(set(run["back"]) & set(names)) for run in ordered), default=0)
    whole = [run for run in ordered if most and len(set(run["back"]) & set(names)) == most]
    times = [(max(run["back"][name] for name in set(run["back"]) & set(names)), run) for run in whole]
    covered = sorted(set(whole[-1]["back"]) & set(names), key=str.lower) if whole else []
    parts = [predictions.get(name) for name in covered]
    summed = None
    if parts and all(parts):
        copies = [p["copy"] for p in parts]
        summed = {"low": sum(p["low"] for p in parts), "high": sum(p["high"] for p in parts),
                  "copy": sum(copies) if all(c is not None for c in copies) else None,
                  "full": sum(p["full"] for p in parts), "diff": sum(p["diff"] for p in parts),
                  "logs": sum(p["logs"] for p in parts), "n": sum(p["n"] for p in parts),
                  "most_logs": max(p["most_logs"] for p in parts),
                  "per_log": sum(p["logs"] for p in parts) / max(1, sum(p["n"] for p in parts))}
    scope = f"{most} of {len(names)} databases" if most else "any database"
    rto = _rto(times, target=target, minutes=minutes, scope=scope, predicted=summed,
               part=f"bringing back {scope}, the restore's start to the last of them back")
    if summed:
        rto["title"] = rto["title"].replace(" To expect:", " To expect, the databases' ranges added (one after another):")
    if most and most < len(names):
        rto["text"] += f" for {most}/{len(names)}"
    return (_rpo_head(rpos, names) + (_badge(rto["text"], rto["state"], rto["title"]) if drilled else "")
            + (_after_badge(times[-1][1]) if times else "") + _objective_badge(rpos, names, target)), lines


def render_calendars(catalog, *, servers: set[str] | None = None, now: datetime | None = None,
                     minutes: int | None = None, on_instance: dict[str, int] | None = None,
                     policy: dict | None = None, rto_target: float | None = None,
                     schedules: dict[str, list[dict]] | None = None) -> str:
    """The *Restore points* section: each instance's calendar (:mod:`restore_calendar`) from its oldest day
    with a backup - the last 30 days at least, a year at most - in the configured clock's days, as every
    moment on the page. ``on_instance`` (:func:`instance_databases`) is the databases each SQL Server
    reported: their count beside its name, and beside the count the ones with no backup at all (in the header
    since 2026-12-11) - an instance with none in the catalog gets a card of its own that says only that (1.533)."""
    now = now or datetime.now(timezone.utc)
    minutes = offset_minutes() if minutes is None else minutes
    today = (now.astimezone(timezone.utc) + timedelta(minutes=minutes)).date()
    since = restore_calendar.grid_start(today)
    registered = {s.lower() for s in servers} if servers is not None else None
    cards, engines, drawn_servers = [], [], set()
    reader = getattr(catalog, "restore_online_times", None)
    online = reader() if callable(reader) else []
    for server in sorted(catalog.catalogued_servers(), key=str.lower):
        if registered is not None and server.lower() not in registered:
            continue
        rows = catalog.chain_rows(server, levels=("full", "diff", "log"))
        if not rows:
            continue
        units = _units(rows)
        schedule = (schedules or {}).get(server.lower(), [])
        # Each run's redo threads as its source stated them (2.6.0.4): a thread closed then holds back nothing.
        redo = _redo_records(catalog, server)
        drawn = [(name, engine, restore_calendar.unit_days(
                     unit_rows, engine=engine, cumulative=cumulative, now=now, offset_minutes=minutes, since=since,
                     rpo_seconds=unit_rpo_seconds(unit_rows, name=name, schedule=schedule), redo=redo))
                 for name, engine, cumulative, unit_rows in units]
        # One width per instance, so its databases' days line up: from its oldest day with a backup,
        # at least the last 30 days (the operator, 2026-12-08: empty weeks before it are not drawn).
        weeks = restore_calendar.weeks_for(min((day for _n, _e, days in drawn for day in days), default=None), today)
        head_objectives, unit_objectives = _objectives(
            server, units, _online_runs(online, server), now=now, minutes=minutes, policy=policy or {},
            target=rto_target, schedule=(schedules or {}).get(server.lower(), []), redo=redo)
        lines = []
        for name, engine, days in drawn:
            label = f"{server} {name}".strip()
            title = (f"<div class='rp-name'>{escape(name)}</div><div class='rp-objs'>{unit_objectives.get(name, '')}</div>"
                     if name else "")
            lines.append(f"<div class='rp-row'>{title}{restore_calendar.render(days, engine=engine, today=today, offset_minutes=minutes, label=label, weeks=weeks)}</div>")
        if units[0][1] not in engines:
            engines.append(units[0][1])
        engine = escape(units[0][1])
        sqlserver = bool(units[0][0])
        count = _database_count(server, len(units), on_instance) if sqlserver else ""
        missing = _missing_line(not_backed_up(server, [u[0] for u in units], on_instance)) if sqlserver else ""
        drawn_servers.add(server.lower())
        cards.append(f"<div class='card rp-card'><div class='card-header'><h3 class='card-title'>{escape(server)}</h3>"
                     f"<span class='badge bg-secondary-lt'>{engine}</span>{count}"
                     f"<span class='rp-objs rp-objs-head'>{head_objectives}</span>{missing}</div>"
                     f"<div class='card-body rp-body'>{''.join(lines)}</div></div>")
    # An instance that reported databases and has no backup of any of them in the catalog: no calendar to
    # draw, and the most important thing on the page to say.
    for server in sorted(on_instance or {}, key=str.lower):
        if server.lower() in drawn_servers or (registered is not None and server.lower() not in registered):
            continue
        names = (on_instance or {})[server]
        if not names:
            continue
        cards.append(f"<div class='card rp-card'><div class='card-header'><h3 class='card-title'>{escape(server)}</h3>"
                     f"<span class='badge bg-secondary-lt'>sqlserver</span>{_database_count(server, 0, on_instance)}"
                     f"{_missing_line(names)}</div></div>")
    body = f"<div class='rp-cards'>{''.join(cards)}</div>" if cards else "<p class='br-empty'>The catalog holds no backup yet.</p>"
    return (
        "<section class='br-sec' id='restore-points'><h2>Restore points</h2>"
        "<p class='subtitle'>A day is coloured by what a restore from that day's backups can do today: a valid base "
        "to start from - a SQL Server full or diff, a PostgreSQL full or incremental base backup, an Oracle RMAN level 0 "
        "or level 1 (verdict ok, never found changed, still on its server or verified on the repository; a diff or "
        "incremental with the base its numbers name) - and whether the logs that roll it forward are valid too: SQL "
        "Server's log backups, PostgreSQL's WAL, Oracle's archivelog backups - read by the engine's own LSN, WAL "
        "position or SCN only, so a log belongs to every base it can roll forward; never by the order the files ended "
        "in: a chain stops at a file the catalog holds no such number for, and the day names it. A day whose backups "
        "were pruned is not "
        "coloured. A day with several shows the best: a full with its chain, then a diff with its chain, then a full, "
        "then a diff. SQL Server by database, PostgreSQL and Oracle by instance. Each instance's calendar starts at "
        "its oldest day with a backup - the last 30 days at least, a year at most. Days and times are in the "
        f"{escape(format_offset(minutes))} clock, as everywhere on this page. Point at a day for what it holds. "
        "<b>RPO</b>: how far back the newest point a restore reaches today lies - the last valid log after the newest "
        "valid base - held to backup_policy.json. <b>RTO</b>: how long after a successful restore of it started a database "
        "was back (its last step applied), the instance's when every database it backs up was back in one restore - held "
        "to the restore drill target in sla_policies.json. Point at either for where it was read.</p>"
        f"{restore_calendar.legend(minutes, engines)}{body}</section>")


def _drill_head(tiered: bool) -> str:
    """The State column only once a drill states a tier (0.41.0): until then every drill would read
    UNTIERED in it, which says nothing."""
    return ("<tr><th>Restores from / drill</th>" + ("<th>State</th>" if tiered else "")
            + "<th>Last success</th><th>Last run</th><th>OK, 7 days</th><th>OK, 30 days</th><th>Onto</th></tr>")



#: The worse a drill's state, the earlier in this list; the instance's row shows its worst.
_STATE_ORDER = ("NEVER", "OVERDUE", "UNTIERED", "OK", "REMOVED")


_LEVEL_BADGE = {"OK": "bg-green-lt", "WARNING": "bg-yellow-lt", "CRITICAL": "bg-red-lt"}
_PART_WORD = {"growing": "growing to its retention", "steady": "steady (as much leaves as comes in)",
              "young": "young - its rate not read yet", "kept for good": "kept for good - grows without end",
              "no retention known": "no retention known"}


def _gb(value) -> str:
    return "-" if value is None else f"{float(value):,.1f} GB"


def _repository_forecast(line: dict) -> str:
    """The forecast's sentence - or nothing, when it could not be made (the notes then say why)."""
    if "fits_horizon" not in line:
        return ""
    days = int(line["horizon_days"])
    verdict = (f"<span class='badge bg-green-lt'>enough for the next {days} days</span>" if line["fits_horizon"]
               else f"<span class='badge bg-red-lt'>NOT enough for the next {days} days</span>")
    settled = ("grows without end (a type is kept for good)" if line.get("settled_used_gb") is None
               else f"settles at {_gb(line['settled_used_gb'])} once every entry has run a whole retention cycle")
    when = []
    for name, word in (("critical", "past the critical level"), ("full", "full")):
        if line.get(f"{name}_on"):
            when.append(f"{word} on <b>{escape(line[f'{name}_on'])}</b> (in {line.get(f'{name}_in_days', 0)} days)")
    when_text = "; ".join(when) if when else "never full at this rate"
    measured = (f" The filesystem itself grew {line['measured_gb_per_day']:,.1f} GB a day."
                if line.get("measured_gb_per_day") is not None else "")
    return (f"<p class='br-repo-fc'>{verdict} - in {days} days {_gb(line['horizon_used_gb'])} used "
            f"({line['horizon_used_percent']}%); {settled}; {when_text}. Over the window "
            f"{_gb(line['in_gb'])} came in and retention removed {_gb(line['out_gb'])} "
            f"(net {line['net_gb_per_day']:,.1f} GB a day).{measured}</p>")


def _repository_part(part: dict) -> str:
    """One entry's file type on a repository: what it holds, its rate, how long it is kept, where it settles."""
    rate = "-" if part.get("gb_per_day") is None else f"{part['gb_per_day']:,.2f}"
    kept = "-" if "kept_days" not in part else ("for good" if part["kept_days"] is None else f"{part['kept_days']:g}")
    state = escape(_PART_WORD.get(part["state"], part["state"]))
    if part.get("read_from"):
        state += f" - read from {escape(part['read_from'])}"
    return (f"<tr><td class='br-name'>{escape(part['backup_id'])}</td><td>{escape(part['file_type'])}</td>"
            f"<td>{_gb(part['on_gb'])}</td><td>{rate}</td><td>{kept}</td><td>{_gb(part.get('settled_gb'))}</td>"
            f"<td>{state}</td></tr>")


def render_repositories(lines: list[dict], *, minutes: int | None = None, why_none: str = "") -> str:
    """The backup repositories at the head of the backup and restore pages (2.1, 1.564): one row per repository,
    however many - its size, level and forecast - and, folded, what each entry and file type holds there."""
    if not lines:
        text = escape(why_none or "No backup entry offloads to a repository.")
        return f"<section class='br-sec' id='repositories'><h2>Backup repositories</h2><p class='br-empty'>{text}</p></section>"
    blocks = []
    for line in lines:
        level = str(line.get("level") or "UNKNOWN")
        badge = f"<span class='badge {_LEVEL_BADGE.get(level, 'bg-secondary-lt')}'>{escape(level)}</span>"
        size = ("<span class='br-note'>size not read</span>" if line.get("total_gb") is None else
                f"{_gb(line['used_gb'])} used of {_gb(line['total_gb'])} (<b>{line['used_percent']}%</b>), "
                f"{_gb(line['free_gb'])} free")
        servers = line.get("servers") or []
        head = (f"<p class='br-repo'>{badge} <b>{escape(str(line['server_id']))}</b> "
                f"<code>{escape(str(line.get('mount') or line.get('folder') or ''))}</code> - {size} "
                f"<span class='br-note'>read {_local(line.get('read_at'), minutes=minutes)}; "
                f"{len(servers)} server(s), {int(line.get('entries') or 0)} entr{'y' if line.get('entries') == 1 else 'ies'}: "
                f"{escape(', '.join(servers))}</span></p>")
        notes = "".join(f"<p class='br-note'>Not computed: {escape(note)}</p>" for note in line.get("not_computed") or [])
        rows = "".join(_repository_part(part) for part in line.get("parts") or [])
        table = ("" if not rows else
                 "<details class='fold'><summary>What each entry keeps there, by file type</summary><div class='in'>"
                 "<div class='table-responsive'><table class='table table-sm br-tbl'><thead><tr><th>Entry</th><th>Type</th>"
                 "<th>On the repository</th><th>GB a day</th><th>Kept (days)</th><th>Settles at</th><th>State</th></tr>"
                 f"</thead><tbody>{rows}</tbody></table></div></div></details>")
        blocks.append(f"<div class='br-repo-line'>{head}{_repository_forecast(line)}{notes}{table}</div>")
    return ("<section class='br-sec' id='repositories'><h2>Backup repositories</h2>"
            "<p class='subtitle'>Each repository the backups are copied to - its size as its host read it, and whether "
            "it still has room: the growth of the copies less what each entry's retention removes; a type that has "
            "not yet run a whole retention cycle grows until it has.</p>" + "".join(blocks) + "</section>")


def _state_cell(d: dict) -> str:
    state = str(d["state"])
    badge = {"OK": "bg-green-lt", "OVERDUE": "bg-red-lt", "NEVER": "bg-red-lt"}.get(state, "bg-secondary-lt")
    word = "no longer configured" if state == "REMOVED" else state
    tier = f" <span class='br-note'>{escape(d['tier'])}</span>" if d.get("tier") else ""
    return f"<td><span class='badge {badge} st-{escape(state)}'>{escape(word)}</span>{tier}</td>"


def _drill_row(d: dict, *, group: str = "", minutes: int, tiered: bool) -> str:
    hidden = f" class='br-db' data-of='{escape(group)}' hidden" if group else " class='br-db'"
    return (f"<tr{hidden}><td class='br-name'>{escape(d['restore_id'])}</td>{_state_cell(d) if tiered else ''}"
            f"<td>{_local(d['last_success'], minutes=minutes)}</td>"
            f"<td>{_local(d['last_run'], minutes=minutes)} <span class='br-note'>{escape(d['last_phase'] or '')}</span></td>"
            f"<td>{d['ok_7']} / {d['runs_7']}</td><td>{d['ok_30']} / {d['runs_30']}</td>"
            f"<td>{escape(d['target'] or '')}</td></tr>")


def render_drills(catalog, *, now: datetime | None = None, entries: list[dict] | None = None,
                  minutes: int | None = None) -> str:
    """The *Restore drills* section (0.35.0, 1.253): each drill against its tier's deadline - last
    success, the 7- and 30-day success rates, OK / OVERDUE / NEVER - grouped by the instance it restores
    from, which shows its worst drill. A drill no longer configured is history, folded under the table."""
    from dbabrain.lib import drill_tiers

    now = now or datetime.now(timezone.utc)
    minutes = offset_minutes() if minutes is None else minutes
    # Back far enough to find the last success of the slowest tier (audit 2026-11-05, C3).
    since = (now - 2 * max(drill_tiers.TIERS.values())).strftime("%Y-%m-%dT%H:%M:%SZ")
    drills = backup_catalog_sections.build_drills(catalog.drill_runs(since=since), now=now, entries=entries)
    tiered = any(d["tier"] for d in drills)
    by_source: dict[str, list[dict]] = {}
    for d in drills:
        if d["state"] != "REMOVED":
            by_source.setdefault(str(d["source"] or "-"), []).append(d)
    groups = []
    for source in sorted(by_source, key=str.lower):
        rows = by_source[source]
        group = f"dr-{source}"
        worst = min(rows, key=lambda d: _STATE_ORDER.index(d["state"]) if d["state"] in _STATE_ORDER else 0)
        last_success = max((d["last_success"] for d in rows if d["last_success"]), default=None)
        last_run = max((d for d in rows if d["last_run"]), key=lambda d: str(d["last_run"]), default=None)
        many = len(rows) > 1
        name = (f"<b>{escape(source)}</b> {_toggle(group, len(rows), 'drills')}" if many
                else f"<b>{escape(source)}</b><div class='br-note'>{escape(rows[0]['restore_id'])}</div>")
        head = (f"<tr class='br-inst'><td class='br-name'>{name}</td>{_state_cell(worst) if tiered else ''}"
                f"<td>{_local(last_success, minutes=minutes)}</td>"
                f"<td>{_local(last_run['last_run'] if last_run else None, minutes=minutes)}"
                f"{' <span class=br-note>' + escape(last_run['last_phase'] or '') + '</span>' if last_run else ''}</td>"
                f"<td>{sum(d['ok_7'] for d in rows)} / {sum(d['runs_7'] for d in rows)}</td>"
                f"<td>{sum(d['ok_30'] for d in rows)} / {sum(d['runs_30'] for d in rows)}</td>"
                f"<td>{escape(', '.join(sorted({str(d['target'] or '') for d in rows})))}</td></tr>")
        body = "".join(_drill_row(d, group=group, minutes=minutes, tiered=tiered) for d in rows) if many else ""
        groups.append(f"<tbody class='br-group'>{head}{body}</tbody>")
    table = ("<div class='table-responsive'><table class='table table-sm br-tbl'>"
             f"<thead>{_drill_head(tiered)}</thead>{''.join(groups)}</table></div>" if groups
             else "<p class='br-empty'>No configured restore drill ran in the last 64 days.</p>")
    gone = _folded([_drill_row(d, minutes=minutes, tiered=tiered) for d in drills if d["state"] == "REMOVED"],
                   "drill(s) no longer configured", _drill_head(tiered))
    return (
        "<section class='br-sec' id='drills'><h2>Restore drills</h2>"
        "<p class='subtitle'>Grouped by the instance each drill restores from"
        + (", which shows its worst drill" if tiered else "") + "; press the number of drills to list them."
        " Each drill against its tier's deadline (daily 26 h, weekly 7.5 days, monthly 32 "
        "days)" + ("" if tiered else " - no drill states a tier yet, so none is held to a deadline") + ".</p>"
        f"{table}{gone}</section>")


def render_restores(catalog, *, limit: int | None = None) -> str:
    """The *Restores* section (0.39.0, 1.365): each of the newest restores - how it ended, the moment
    asked, where the target says each database stopped, and under it the files it applied, in the
    order they went in. From the catalog alone (``restore_history``); what a run did not record is
    said, not left blank. The table is :func:`restores_table.restores_table`, the one a server page
    folds under its backup section."""
    limit = limit or restores_table.restore_rows()
    restores = backup_catalog_sections.build_restores(catalog.restore_history(limit=limit))
    return (
        "<section class='recover restores br-sec' id='restores'><h2>Restores</h2>"
        f"<p class='subtitle'>The newest {int(limit)} restores, newest first: how each ended, the moment it was asked "
        "to restore to (or <i>latest</i>, and when it was asked), where the target itself says each database stopped "
        "(its own record, in the source server's clock; every other time in this page's clock), and the files it "
        "applied in the order they went in. <i>not recorded</i>: "
        "a restore from before 0.39.0, one that failed before its first file, or an engine that lays down a "
        "whole instance.</p>"
        f"{restores_table.restores_table(restores, empty='The catalog holds no restore yet.')}</section>")


# --------------------------------------------------------------------------- #
# The pages
# --------------------------------------------------------------------------- #
def _links(report_dir: str | Path | None, here: str):
    if report_dir is None:
        return None
    return page_banner.siblings_present(
        lambda name: name == here or (Path(report_dir) / name).exists() or name in (BACKUP_PAGE, RESTORE_PAGE),
        index_usage=page_banner.pick_index_usage(path.name for path in Path(report_dir).glob("index-usage_*.htm*")))


#: The grouped tables' and the calendars' own rules - layout only; their look is Tabler's table, badge and
#: card and the site kit's ``k-cal``, put on the page by ``lib.page_kit``.
GROUPED_CSS = """
  .br-sec{margin:16px 0 24px}
  .br-tbl{font-size:13px;margin-bottom:0}
  .br-tbl th,.br-tbl td{vertical-align:top;white-space:nowrap}
  .br-tbl td.br-name{white-space:normal;min-width:13rem}
  .br-tbl td.br-wrap{white-space:normal;min-width:9rem}
  .br-tbl tbody.br-group{border-top:2px solid var(--tblr-border-color)}
  .br-tbl tr.br-inst td{background:var(--tblr-bg-surface-secondary)}
  .br-tbl tr.br-db td.br-name{padding-left:1.6rem}
  .br-note{color:var(--tblr-secondary);font-size:12px;font-weight:400}
  .br-tbl td.br-name .br-note{display:block}
  .br-toggle{margin-left:6px;padding:1px 8px}
  .br-toggle::after{content:" \\25B8"}
  .br-toggle[aria-expanded=true]::after{content:" \\25BE"}
  details.br-gone{margin:6px 0 12px}
  details.br-gone summary{cursor:pointer;color:var(--tblr-secondary);font-size:12px}
  .br-empty{color:var(--tblr-secondary)}
  .br-repo-line{border-bottom:1px solid var(--tblr-border-color);padding:6px 0 8px}
  .br-repo-line:last-child{border-bottom:0}
  .br-repo,.br-repo-fc{margin:2px 0}
  .br-repo .br-note{display:block}
  /* The restore points: six kinds of day, six colours, not shades - each level means something else (the
     operator: at least four different colours). They are six of the kit's first seven (kit 1.22.0, --k-c1 ..
     --k-c7), the ones any two of which stay apart for normal and colour-blind sight, in light and in dark: Tabler's
     azure and indigo, a diff's day and a day of logs only, were nearly the same (the operator, 2026-12-16). Green
     and blue: a full's or a diff's day a point-in-time restore covers all 24h of; rust and gold: one it reaches only
     in part, or at the backup's own moment (2.2, 1.638). */
  .rp-cal{--k-cal-4:var(--k-c4);--k-cal-3:var(--k-c3);--k-cal-2:var(--k-c5);--k-cal-1:var(--k-c7)}
  /* An Oracle logical full (expdp / exp) only: a colour none of the others is near - it is imported, not restored
     (the operator, 2026-12-11: a completely different colour). The kit draws levels 0-4; this one is the page's. */
  .rp-cal [data-k-level="5"]{background:var(--k-c1)}
  /* A day with no full or diff of its own that a log chain from an earlier one covers all 24h of (2.2, 1.638; the
     operator, 2026-12-16: only logs, but the whole day covered, is another colour, between the blue and the red).
     Violet: past the blue on the way to the red, and not the magenta an Oracle dump already is. */
  .rp-cal [data-k-level="6"]{background:var(--k-c2)}
  .rp-legend{margin:2px 0 12px}
  /* RPO and RTO (1.568): the instance's in its card's header, each database's under its name. */
  .rp-objs{display:inline-flex;flex-wrap:wrap;gap:4px;margin:2px 0 4px}
  .rp-objs-head{margin:0 0 0 8px}
  .rp-row .rp-objs{display:flex;flex-direction:column;align-items:flex-start;gap:2px}
  .rp-obj{font-weight:600}
  /* A calendar is as wide as its weeks (from the oldest backup, 30 days at least). Each server_id is a
     row of its own (the operator, 2026-12-09: several servers sharing a row grouped too much, and a
     server's days were read against its neighbour's); the databases inside one sit side by side and
     wrap onto more rows when they do not fit. */
  .rp-cards{display:flex;flex-direction:column;align-items:stretch;gap:14px}
  .rp-card{margin-bottom:0;width:100%}
  .rp-card .card-header{display:flex;flex-wrap:wrap;align-items:center;gap:6px 12px}
  .rp-body{display:flex;flex-wrap:wrap;align-items:flex-start;gap:14px 32px}
  .rp-row{display:flex;flex-direction:column;gap:4px;min-width:0}
  .rp-name{font-weight:600;font-size:13px;margin-left:30px}
  /* In the header beside the count, taking the room left on its line and wrapping inside it. */
  .rp-missing{flex:1 1 320px;min-width:0;font-size:13px;color:#b45309}
  .rp-missing-head{font-weight:600}
"""

#: The press on an instance's count of databases or drills: its rows shown, or hidden again.
GROUPED_JS = """document.addEventListener("click", function (event) {
  var button = event.target.closest && event.target.closest("button.br-toggle");
  if (!button) return;
  var open = button.getAttribute("aria-expanded") !== "true";
  button.setAttribute("aria-expanded", String(open));
  document.querySelectorAll("tr[data-of]").forEach(function (row) {
    if (row.getAttribute("data-of") === button.getAttribute("data-group")) row.hidden = !open;
  });
});"""


def _fill(template: Path, replacements: dict[str, str]) -> str:
    replacements = {"__GROUPED_CSS__": GROUPED_CSS, "__GROUPED_JS__": GROUPED_JS, **replacements}
    html = template.read_text(encoding="utf-8")
    for key, value in replacements.items():
        html = html.replace(key, value)
    return page_kit.inline(html)


def render_page(*, files: dict, snapshot_date: str, report_dir: str | Path | None = None,
                backups: str = "", stamp: str = "", repositories: str = "") -> str:
    """``backup.html``, its file rows baked in - every file but the logs, whose rows are each server's own
    file, fetched when *Log backups* is opened (0.41.0, 1.393)."""
    return _fill(TEMPLATE_HTML, {
        "__REPORT_CSS__": report_css(),
        "__BANNER_CSS__": page_banner.CSS,
        "__PAGE_BANNER__": page_banner.render(alert=lockdown_store.page_notice(), console=data_sources.console_href(), title="Backups", snapshot_at=snapshot_date, here=BACKUP_PAGE,
                                              links=_links(report_dir, BACKUP_PAGE)),
        "__SNAPSHOT_DATE__": snapshot_date,
        "__STAMP__": stamp,
        "__LOG_ROW_LIMIT__": str(backup_catalog_sections.log_rows()),
        "__UTC_OFFSET_MINUTES__": str(offset_minutes()),
        "__UTC_OFFSET_LABEL__": format_offset(offset_minutes()),
        "__BACKUPS__": backups,
        "__REPOSITORIES__": repositories,
        "__FILES__": json_for_html(files, separators=(",", ":")),
        "__BACKUP_FILES_JS__": BACKUP_FILES_JS.read_text(encoding="utf-8"),
    })


def render_restore_page(*, snapshot_date: str, report_dir: str | Path | None = None, calendars: str = "",
                        drills: str = "", restores: str = "", repositories: str = "") -> str:
    """``restore.html``: restore points, drills, restores - all baked in."""
    return _fill(RESTORE_TEMPLATE, {
        "__REPORT_CSS__": report_css(),
        "__BANNER_CSS__": page_banner.CSS,
        "__PAGE_BANNER__": page_banner.render(alert=lockdown_store.page_notice(), console=data_sources.console_href(), title="Restores", snapshot_at=snapshot_date, here=RESTORE_PAGE,
                                              links=_links(report_dir, RESTORE_PAGE)),
        "__SNAPSHOT_DATE__": snapshot_date,
        "__REPOSITORIES__": repositories,
        "__CALENDARS__": calendars,
        "__DRILLS__": drills,
        "__RESTORES__": restores,
    })


def render_old_page() -> str:
    """``backup-restore.html`` since 2.0.0: where its two halves went, and on to the first."""
    return ("<!DOCTYPE html><html lang='en'><head><meta charset='UTF-8'>"
            f"<meta http-equiv='refresh' content='0; url={BACKUP_PAGE}'><title>Backup &amp; restore</title></head>"
            f"<body><p>This page is now two: <a href='{BACKUP_PAGE}'>Backups</a> and "
            f"<a href='{RESTORE_PAGE}'>Restores</a>.</p></body></html>")


def _recovery_models(source) -> dict[tuple[str, str], str] | None:
    """Each database's recovery model as collected in the last 3 days (``DATABASE_CONFIG``, daily) -
    ``None`` when the metric store cannot be read: the coverage then assumes nothing (1.396)."""
    from dbabrain.db.metric_store import MetricStore

    since = (datetime.now(timezone.utc) - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        return MetricStore(source).latest_values(metric_code="DATABASE_CONFIG", since=since)
    except Exception:  # noqa: BLE001 - the page is still built; log backups stay asked for
        return None


def _repository_section(source, catalog) -> str:
    """The backup repositories' section (2.1, 1.564), from the backup entries, the catalog's copies and the
    repository hosts' disk readings - a page is still built when any of them cannot be read, saying which."""
    from dbabrain.db.metric_store import MetricStore
    from dbabrain.lib import repository_capacity

    settings, why = repository_capacity.stated_settings(data_sources.repository_capacity_settings())
    now = datetime.now(timezone.utc)
    window = settings.growth_window_days if settings else 1
    since = (now - timedelta(days=window)).strftime("%Y-%m-%dT%H:%M:%SZ")
    entries = (data_sources.load_backup_restore_document().get("backup_restore") or {}).get("backups") or []
    hosts = sorted({str(e.get("offload_server_id")).strip() for e in entries
                    if isinstance(e, dict) and str(e.get("offload_server_id") or "").strip()})
    if not hosts:
        return render_repositories([], why_none="No backup entry offloads to a repository (no offload_server_id).")
    try:
        flows = catalog.repository_flows(since=since)
        readings = [dict(row) for row in MetricStore(source).mount_readings(server_ids=hosts, since=since)]
    except Exception as exc:  # noqa: BLE001 - the rest of the page is still built
        return render_repositories([], why_none=f"The repositories' figures could not be read: {exc}")
    return render_repositories(repository_capacity.lines(entries, flows=flows, readings=readings, settings=settings,
                                                         why_no_settings=why, now=now))


def build_page(*, sqlite_path, output_dir: str | Path, stamp: str, snapshot_date: str) -> str:
    """Write ``backup.html``, ``restore.html`` and the old ``backup-restore.html`` (each with its dated copy)
    from the catalog; ``""`` when the catalog cannot be opened - no page, so no banner offers a link to one
    that is not there. Answers the backup page's path."""
    from dbabrain.db.backup_catalog import BackupCatalogStore
    from dbabrain.lib import data_sources
    from dbabrain.reports.server_report import _write

    try:
        catalog = BackupCatalogStore(sqlite_path)
        catalog.initialize()
        # The logs apart (0.41.0, 1.393): the newest 500 files of a server with a log every 15 minutes
        # were its last hours' logs, and the full every restore of them needs was not on the page. Every
        # other file is embedded; the logs are each server's own file, read when they are asked for.
        is_log = backup_catalog_sections.is_log
        per_server: dict[str, tuple[list[dict], list[dict]]] = {}
        logs_of: dict[str, tuple[list[dict], list[dict]]] = {}
        for server_id in catalog.catalogued_servers():
            restore_rows = catalog.server_restore_files(server_id, limit=backup_catalog_sections.catalog_rows())
            per_server[server_id] = (
                catalog.server_backup_files(server_id, limit=backup_catalog_sections.catalog_rows(), logs=False),
                [row for row in restore_rows if not is_log(row)])
            log_rows = catalog.server_backup_files(server_id, limit=backup_catalog_sections.log_rows(), logs=True)
            if log_rows:
                logs_of[server_id] = (log_rows, [row for row in restore_rows if is_log(row)])
        # The register, through lib.data_sources - the one reader of data/ - never the backup app.
        servers = {str(item.get("server_id") or "") for item in data_sources.load_db_instances() if isinstance(item, dict)}
        recovery_models = _recovery_models(sqlite_path)
        backups = render_backups(catalog, recovery_models=recovery_models, servers=servers)
        # Which databases no backup is asked of is the operator's to say, in reports_config.json (1.533).
        exempt = data_sources.backup_exempt_databases().get("sqlserver", ())
        calendars = render_calendars(catalog, servers=servers,
                                     on_instance=instance_databases(recovery_models, exempt=exempt),
                                     policy=data_sources.load_backup_policy(),
                                     rto_target=data_sources.restore_rto_target_seconds(),
                                     schedules=data_sources.backup_schedules())
        # The configured drills, so a tiered one with no run in the window is listed late (C3).
        drills = render_drills(catalog, entries=data_sources.load_restore_entries())
        restores = render_restores(catalog)
        repositories = _repository_section(sqlite_path, catalog)
        repository = backup_catalog_sections.load_repository(
            catalog, [row for group in (per_server, logs_of) for rows, _r in group.values() for row in rows])
        # Every server's backup steps left open, for the line above the table (2.2.0.5 S7).
        open_steps = [{**step, "server": server_id} for server_id in sorted(per_server)
                      for step in backup_catalog_sections.build_open_steps(catalog.open_backup_steps(server_id=server_id))]
        signatures = backup_catalog_sections.load_signatures(
            catalog, [row for group in (per_server, logs_of) for rows, _r in group.values() for row in rows])
        chains: dict[int, dict] = {}
        for rows, _restores in per_server.values():       # per server: each one's own newest rows
            chains.update(backup_catalog_sections.load_chains(catalog, rows))
        for rows, _restores in logs_of.values():
            chains.update(backup_catalog_sections.load_chains(catalog, rows,
                                                              limit=backup_catalog_sections.log_rows()))
    except Exception:  # noqa: BLE001 - the other pages are still built; these are not offered
        return ""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    files = backup_catalog_sections.for_the_page(backup_catalog_sections.build_fleet(per_server, repository, chains,
                                                                                     signatures=signatures))
    files["openSteps"] = open_steps
    files["logs"] = []
    for server_id, rows in sorted(logs_of.items()):
        table = backup_catalog_sections.for_the_page(
            backup_catalog_sections.build_fleet({server_id: rows}, repository, chains, signatures=signatures,
                                                limit=backup_catalog_sections.log_rows()))
        name = logs_file_name(server_id)
        _write(out_dir, name, json.dumps(table, separators=(",", ":"), default=str), stamp=stamp, archive_only=False)
        files["logs"].append({"server": server_id, "file": name, "count": table["shown"]})
    _write(out_dir, BACKUP_PAGE, render_page(files=files, snapshot_date=snapshot_date, report_dir=out_dir,
                                             backups=backups, stamp=stamp, repositories=repositories), stamp=stamp, archive_only=False)
    _write(out_dir, RESTORE_PAGE, render_restore_page(snapshot_date=snapshot_date, report_dir=out_dir,
                                                      calendars=calendars, drills=drills, restores=restores,
                                                      repositories=repositories),
           stamp=stamp, archive_only=False)
    _write(out_dir, OLD_PAGE, render_old_page(), stamp=stamp, archive_only=False)
    return str(out_dir / BACKUP_PAGE)
