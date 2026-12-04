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

import json
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path

from dbabrain.lib import page_banner, page_kit
from dbabrain.lib.html_json import json_for_html
from dbabrain.lib.timezone import format_offset, offset_minutes
from dbabrain.reports import backup_catalog_sections, restore_calendar, restores_table
# The number of restores listed, for both pages' tables.
from dbabrain.reports.restores_table import RESTORE_ROWS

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


def _coverage_cell(status: str, note: str = "") -> str:
    badge = "bg-green-lt" if status == "complete" else "bg-orange-lt"
    return f"<td><span class='badge {badge} st-{escape(status)}'>{escape(status)}</span>{note}</td>"


def _db_row(c: dict, *, group: str = "", minutes: int) -> str:
    levels_note = ""
    if str(c.get("recovery_model") or "").upper() == "SIMPLE":
        levels_note = " <span class='br-note'>SIMPLE recovery: no log</span>"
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
    missing_text = "; ".join(f"{item} ({n} of {len(rows)})" if many else item for item, n in missing.items()) or "-"
    status = "complete" if not incomplete else "incomplete"
    note = (f" <span class='br-note'>{len(incomplete)} of {len(rows)}</span>" if many and incomplete else "")
    toggle = _toggle(group, len(rows), "databases") if many else ""
    head = (f"<tr class='br-inst'><td class='br-name'><b>{escape(server)}</b> <span class='badge bg-secondary-lt'>{engine}</span> {toggle}</td>"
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
        rows = sorted(by_server[server], key=lambda r: (r["status"] == "complete", str(r["database_name"]).lower()))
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
        "their newest backups, what any of them lacks; press the number of databases to list them. Complete is: a "
        "full, log or WAL backups (none for a database in SIMPLE recovery), a copy off the host, a restore drill. "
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


def render_calendars(catalog, *, servers: set[str] | None = None, now: datetime | None = None,
                     minutes: int | None = None) -> str:
    """The *Restore points* section: each instance's calendar of the last year (:mod:`restore_calendar`),
    in the configured clock's days, as every moment on the page."""
    now = now or datetime.now(timezone.utc)
    minutes = offset_minutes() if minutes is None else minutes
    today = (now.astimezone(timezone.utc) + timedelta(minutes=minutes)).date()
    since = restore_calendar.grid_start(today)
    registered = {s.lower() for s in servers} if servers is not None else None
    cards, engines = [], []
    for server in sorted(catalog.catalogued_servers(), key=str.lower):
        if registered is not None and server.lower() not in registered:
            continue
        rows = catalog.chain_rows(server, levels=("full", "diff", "log"))
        if not rows:
            continue
        units = _units(rows)
        lines = []
        for name, engine, cumulative, unit_rows in units:
            days = restore_calendar.unit_days(unit_rows, engine=engine, cumulative=cumulative, now=now,
                                              offset_minutes=minutes, since=since)
            label = f"{server} {name}".strip()
            title = f"<div class='rp-name'>{escape(name)}</div>" if name else ""
            lines.append(f"<div class='rp-row'>{title}{restore_calendar.render(days, engine=engine, today=today, offset_minutes=minutes, label=label)}</div>")
        if units[0][1] not in engines:
            engines.append(units[0][1])
        engine = escape(units[0][1])
        count = f"<span class='br-note'>{len(units)} database(s)</span>" if units[0][0] else ""
        cards.append(f"<div class='card rp-card'><div class='card-header'><h3 class='card-title'>{escape(server)}</h3>"
                     f"<span class='badge bg-secondary-lt'>{engine}</span>{count}</div>"
                     f"<div class='card-body rp-body'>{''.join(lines)}</div></div>")
    body = "".join(cards) or "<p class='br-empty'>The catalog holds no backup yet.</p>"
    return (
        "<section class='br-sec' id='restore-points'><h2>Restore points</h2>"
        "<p class='subtitle'>A day is coloured by what a restore from that day's backups can do today: a valid base "
        "to start from - a SQL Server full or diff, a PostgreSQL full or incremental base backup, an Oracle RMAN level 0 "
        "or level 1 (verdict ok, never found changed, still on its server or verified on the repository; a diff or "
        "incremental with what it builds on) - and whether every log after it up to the next base is valid too: SQL "
        "Server's log backups, PostgreSQL's WAL, Oracle's archivelog backups. A day whose backups were pruned is not "
        "coloured. A day with several shows the best: a full with its chain, then a diff with its chain, then a full, "
        "then a diff. SQL Server by database, PostgreSQL and Oracle by instance. Days and times are in the "
        f"{escape(format_offset(minutes))} clock, as everywhere on this page. Point at a day for what it holds.</p>"
        f"{restore_calendar.legend(minutes, engines)}{body}</section>")


def _drill_head(tiered: bool) -> str:
    """The State column only once a drill states a tier (0.41.0): until then every drill would read
    UNTIERED in it, which says nothing."""
    return ("<tr><th>Restores from / drill</th>" + ("<th>State</th>" if tiered else "")
            + "<th>Last success</th><th>Last run</th><th>OK, 7 days</th><th>OK, 30 days</th><th>Onto</th></tr>")



#: The worse a drill's state, the earlier in this list; the instance's row shows its worst.
_STATE_ORDER = ("NEVER", "OVERDUE", "UNTIERED", "OK", "REMOVED")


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


def render_restores(catalog, *, limit: int = RESTORE_ROWS) -> str:
    """The *Restores* section (0.39.0, 1.365): each of the newest restores - how it ended, the moment
    asked, where the target says each database stopped, and under it the files it applied, in the
    order they went in. From the catalog alone (``restore_history``); what a run did not record is
    said, not left blank. The table is :func:`restores_table.restores_table`, the one a server page
    folds under its backup section."""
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
  /* The restore points: four colours, not four shades - each level means something else (the operator:
     at least four different colours). Green and blue: a point in time can be reached; orange and yellow:
     only the backup's own moment. */
  .rp-cal{--k-cal-4:var(--tblr-green);--k-cal-3:var(--tblr-azure);--k-cal-2:var(--tblr-orange);--k-cal-1:var(--tblr-yellow)}
  .rp-legend{margin:2px 0 12px}
  .rp-card{margin-bottom:14px}
  .rp-card .card-header{display:flex;flex-wrap:wrap;align-items:center;gap:6px 12px}
  .rp-body{display:grid;grid-template-columns:repeat(auto-fill,minmax(830px,1fr));gap:14px 32px}
  .rp-row{display:flex;flex-direction:column;gap:4px;min-width:0}
  .rp-name{font-weight:600;font-size:13px;margin-left:30px}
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
                backups: str = "", stamp: str = "") -> str:
    """``backup.html``, its file rows baked in - every file but the logs, whose rows are each server's own
    file, fetched when *Log backups* is opened (0.41.0, 1.393)."""
    return _fill(TEMPLATE_HTML, {
        "__REPORT_CSS__": report_css(),
        "__BANNER_CSS__": page_banner.CSS,
        "__PAGE_BANNER__": page_banner.render(title="Backups", snapshot_at=snapshot_date, here=BACKUP_PAGE,
                                              links=_links(report_dir, BACKUP_PAGE)),
        "__SNAPSHOT_DATE__": snapshot_date,
        "__STAMP__": stamp,
        "__LOG_ROW_LIMIT__": str(backup_catalog_sections.LOG_ROW_LIMIT),
        "__UTC_OFFSET_MINUTES__": str(offset_minutes()),
        "__UTC_OFFSET_LABEL__": format_offset(offset_minutes()),
        "__BACKUPS__": backups,
        "__FILES__": json_for_html(files, separators=(",", ":")),
        "__BACKUP_FILES_JS__": BACKUP_FILES_JS.read_text(encoding="utf-8"),
    })


def render_restore_page(*, snapshot_date: str, report_dir: str | Path | None = None, calendars: str = "",
                        drills: str = "", restores: str = "") -> str:
    """``restore.html``: restore points, drills, restores - all baked in."""
    return _fill(RESTORE_TEMPLATE, {
        "__REPORT_CSS__": report_css(),
        "__BANNER_CSS__": page_banner.CSS,
        "__PAGE_BANNER__": page_banner.render(title="Restores", snapshot_at=snapshot_date, here=RESTORE_PAGE,
                                              links=_links(report_dir, RESTORE_PAGE)),
        "__SNAPSHOT_DATE__": snapshot_date,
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
            restore_rows = catalog.server_restore_files(server_id, limit=backup_catalog_sections.ROW_LIMIT)
            per_server[server_id] = (
                catalog.server_backup_files(server_id, limit=backup_catalog_sections.ROW_LIMIT, logs=False),
                [row for row in restore_rows if not is_log(row)])
            log_rows = catalog.server_backup_files(server_id, limit=backup_catalog_sections.LOG_ROW_LIMIT, logs=True)
            if log_rows:
                logs_of[server_id] = (log_rows, [row for row in restore_rows if is_log(row)])
        # The register, through lib.data_sources - the one reader of data/ - never the backup app.
        servers = {str(item.get("server_id") or "") for item in data_sources.load_db_instances() if isinstance(item, dict)}
        backups = render_backups(catalog, recovery_models=_recovery_models(sqlite_path), servers=servers)
        calendars = render_calendars(catalog, servers=servers)
        # The configured drills, so a tiered one with no run in the window is listed late (C3).
        drills = render_drills(catalog, entries=data_sources.load_restore_entries())
        restores = render_restores(catalog)
        repository = backup_catalog_sections.load_repository(
            catalog, [row for group in (per_server, logs_of) for rows, _r in group.values() for row in rows])
        chains: dict[int, dict] = {}
        for rows, _restores in per_server.values():       # per server: each one's own newest rows
            chains.update(backup_catalog_sections.load_chains(catalog, rows))
        for rows, _restores in logs_of.values():
            chains.update(backup_catalog_sections.load_chains(catalog, rows,
                                                              limit=backup_catalog_sections.LOG_ROW_LIMIT))
    except Exception:  # noqa: BLE001 - the other pages are still built; these are not offered
        return ""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    files = backup_catalog_sections.for_the_page(backup_catalog_sections.build_fleet(per_server, repository, chains))
    files["logs"] = []
    for server_id, rows in sorted(logs_of.items()):
        table = backup_catalog_sections.for_the_page(
            backup_catalog_sections.build_fleet({server_id: rows}, repository, chains,
                                                limit=backup_catalog_sections.LOG_ROW_LIMIT))
        name = logs_file_name(server_id)
        _write(out_dir, name, json.dumps(table, separators=(",", ":"), default=str), stamp=stamp, archive_only=False)
        files["logs"].append({"server": server_id, "file": name, "count": table["shown"]})
    _write(out_dir, BACKUP_PAGE, render_page(files=files, snapshot_date=snapshot_date, report_dir=out_dir,
                                             backups=backups, stamp=stamp), stamp=stamp, archive_only=False)
    _write(out_dir, RESTORE_PAGE, render_restore_page(snapshot_date=snapshot_date, report_dir=out_dir,
                                                      calendars=calendars, drills=drills, restores=restores),
           stamp=stamp, archive_only=False)
    _write(out_dir, OLD_PAGE, render_old_page(), stamp=stamp, archive_only=False)
    return str(out_dir / BACKUP_PAGE)
