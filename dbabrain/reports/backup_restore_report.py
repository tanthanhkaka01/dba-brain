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
import sys
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from typing import Any

from dbabrain.lib import backup_policy, data_sources, page_banner, page_kit, target_flags, time_window
from dbabrain.db import lockdown_store, restore_drill
from dbabrain.lib.coerce import as_utc_datetime
from dbabrain.lib.html_json import json_for_html
from dbabrain.lib.timezone import format_offset, offset_minutes
from dbabrain.reports import backup_catalog_sections, restore_calendar, restores_table
from dbabrain.reports.backup_health_report import backups_said, restores_said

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
    said = f"{count} {what[:-1] if count == 1 else what}"
    return (f'<button type="button" class="btn btn-sm btn-ghost-secondary br-toggle" data-group="{escape(group)}" '
            f'aria-expanded="false" title="Show the {said}">{said}</button>')


def _folded(rows: list[str], what: str, head: str) -> str:
    """Rows that are history - a drill no longer configured, a server no longer in the register: kept, under
    their table, never among the live ones (0.41.0, 1.395)."""
    return (f"<details class='br-gone'><summary>{len(rows)} {what} - history, not counted above</summary>"
            f"<div class='table-responsive'><table class='table table-sm br-tbl'><thead>{head}</thead>"
            f"<tbody>{''.join(rows)}</tbody></table></div></details>") if rows else ""


# --------------------------------------------------------------------------- #
# backup.html - backups by instance
# --------------------------------------------------------------------------- #
#: The answer first - the verdict, what is missing by name, the proof - then what it was read from: as the last column of
#: nine, what is missing stood past the edge of a 1600 px window (2026-12-23).
_BACKUP_HEAD = ("<tr><th>Instance / database</th><th>Backups</th><th>What is missing</th><th>Restore proof</th>"
                "<th>Newest full</th><th>Newest diff / incr.</th><th>Newest log</th><th>Copied off host</th>"
                "<th>Retention</th></tr>")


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


#: The backup policy's answer in the words the fleet page's posture table uses, and its colour.
_BACKUP_BADGE = {
    "CRITICAL": ("policy violated", "bg-red-lt"), "WARNING": ("aging", "bg-yellow-lt"), "OK": ("compliant", "bg-green-lt"),
    "NOT_REQUIRED": ("not required", "bg-secondary-lt"), "NOT_JUDGED": ("not judged", "bg-secondary-lt"),
}
#: What ``db.restore_drill``'s answer reads as. A database nobody has restored yet is no warning colour: every backup of
#: it may be there and nothing failed - the operator, 2026-12-08, read the page's old word for it as a failing backup.
#: One whose drills all failed is another thing, and red (2.7.0.45).
_PROOF_WORD = {
    "proven": "proven", "slow": "slower than its objective", "stale": "proof out of date", "failing": "restores failing",
    "never_restored": "never restored - drills failed", "never_drilled": "not drilled yet",
    "not_judged": "no deadline stated", "not_required": "not required",
}
_PROOF_COLOUR = {"OK": "bg-green-lt", "WARNING": "bg-yellow-lt", "CRITICAL": "bg-red-lt"}


def _badge_of(word: str, colour: str, state: str, title: str = "") -> str:
    return (f"<span class='badge {colour} st-{escape(state)}'" + (f" title='{escape(title, quote=True)}'" if title else "")
            + f">{escape(word)}</span>")


def _backup_badge(status: str, title: str = "") -> str:
    word, colour = _BACKUP_BADGE[status]
    return _badge_of(word, colour, status, title)


def _proof_badge(proof: dict) -> str:
    colour = "bg-azure-lt" if proof["state"] == "never_drilled" else _PROOF_COLOUR.get(proof["status"], "bg-secondary-lt")
    return _badge_of(_PROOF_WORD[proof["state"]], colour, proof["state"], proof["reason"])


def _note(text: str) -> str:
    return f"<div class='br-note'>{escape(text)}</div>" if text else ""


def _named(names: Iterable[str]) -> str:
    return ", ".join(sorted((str(name) for name in names), key=str.lower))


#: The policy's name of each column of newest backups.
_LEVEL_KINDS = {"full": "FULL", "diff": "DIFF", "log": "LOG"}


def _newest(one: dict, level: str, *, now: datetime) -> tuple[float, str, bool] | None:
    """One database's newest backup of ``level``: its age in minutes, its moment, and whether the server's own history
    says it - which is that server's clock, and no zone. The catalog's, where dbabrain holds one."""
    held = restore_calendar._instant((one["held"] or {}).get(level))
    if held is not None:
        return (now - held).total_seconds() / 60, str(one["held"][level]), False
    own = one["own"].get(_LEVEL_KINDS[level]) or {}
    if own.get("age_hours") is None or own.get("evidence") == "backup_catalog":
        return None
    return float(own.get("age_minutes") or own["age_hours"] * 60), str(own.get("latest_finish") or ""), True


def _newest_cell(databases: list[dict], level: str, *, now: datetime, minutes: int) -> str:
    """The newest ``level`` of one database, or of an instance the oldest of its databases' - every other has one at
    least as new. A database nobody backs up is named under *What is missing*, not here."""
    # The databases a backup is asked of, where any is: a master of 607 days ago is no instance's newest full.
    asked = [one for one in databases if one["asked"]] or databases
    found = [(one, _newest(one, level, now=now)) for one in asked if one["by"] != backup_policy.BY_NOBODY]
    have = [(newest, one) for one, newest in found if newest is not None]
    if not have:
        return "<td>-</td>"
    (_age, moment, own), stalest = max(have, key=lambda pair: pair[0][0])
    # BACKUP_AGE says how old and not when: its age is what there is to print.
    text = (escape(moment[:16]) or f"{_age / 1440:.0f} days ago") if own else _local(moment, minutes=minutes)
    notes = []
    if len(found) > 1:
        without = [one["database_name"] for one, newest in found if newest is None]
        notes.append(f"oldest: {stalest['database_name']}" + (f"; none in {len(without)}" if without else ""))
    if own:
        notes.append("its server's history and clock")
    return f"<td>{text}{_note('; '.join(notes))}</td>"


def _copied_cell(databases: list[dict]) -> str:
    held = [one["held"] for one in databases if one["held"]]
    if not held:
        return "<td>-</td>"
    copied, waiting, failed, files = (sum(item[count] for item in held) for count in ("offloaded", "waiting", "failed", "files"))
    # *16922 of 16994* did not say whether the rest was on its way or lost (2.7.0.54, B-6).
    rest = [f"{count} {word}" for count, word in ((failed, "failed"), (waiting, "waiting"),
                                                   (files - copied - waiting - failed, "taken when its entry copied nothing")) if count]
    return f"<td>{copied} of {files}{_note(', '.join(rest))}</td>"


def _proof_cell(databases: list[dict], *, minutes: int, why: Iterable[str] = ()) -> str:
    """Whether a restore of it is proven. An instance shows its worst database's answer and how many share it; ``why``
    are the reasons, for a table that has no column of its own for them."""
    judged = [one for one in databases if one["proof"]]
    if not judged:
        return "<td>-</td>"
    worst = min(judged, key=lambda one: backup_catalog_sections.PROOF_ORDER.index(one["proof"]["state"]))["proof"]
    alike = [one for one in judged if one["proof"]["state"] == worst["state"]]
    last = max((one["proof"]["lastSuccessEnded"] for one in judged if one["proof"]["lastSuccessEnded"]), default=None)
    note = (f"{len(alike)} of {len(judged)} databases" if len(judged) > 1 and len(alike) < len(judged) else "")
    return (f"<td{' class=br-wrap' if why else ''}>{_proof_badge(worst)}{_note(note)}{''.join(_note(line) for line in why)}"
            + (f"<div class='br-note'>last restored {_local(last, minutes=minutes)}</div>" if last else "") + "</td>")


def _why_no_log(one: dict) -> str:
    """Why a database is asked for no log, as its name's note: nothing is missing."""
    if one["export"]:
        return "backed up by an export (exp / expdp)"
    return "SIMPLE recovery: no log" if str(one["recovery_model"]).upper() == "SIMPLE" else ""


def _unproven(databases: list[dict]) -> list[tuple[str, str]]:
    return [(one["database_name"], one["proof"]["reason"]) for one in databases
            if one["proof"] and one["proof"]["status"] not in ("OK", "NOT_REQUIRED")]


def _missing_cell(databases: list[dict]) -> str:
    """What is missing, each database by name: ``backup_policy.missing_said``'s lines, then the restores not proven. On
    a row of one database its name is on the left, so only what is missing is said."""
    if len(databases) > 1:
        lines = (backup_policy.missing_said([one["record"] for one in databases if one["record"]])
                 + [f"Restore of {line}" for line in backup_policy.by_reason(_unproven(databases))])
    else:
        [one] = databases
        nobody = one["asked"] and one["by"] == backup_policy.BY_NOBODY
        lines = [f"Nobody backs it up: {backup_policy.last_backup_said(one['record'])}" if nobody else one["reason"],
                 *(f"Restore: {reason}" for _name, reason in _unproven(databases))]
    return f"<td class='br-wrap'>{''.join(f'<div>{escape(line)}</div>' for line in lines if line) or '-'}</td>"


def _db_row(one: dict, *, group: str = "", minutes: int, now: datetime, owner: str = "") -> str:
    hidden = f" class='br-db' data-of='{escape(group)}' hidden" if group else " class='br-db'"
    note = _why_no_log(one)
    return (f"<tr{hidden}><td class='br-name'>{escape(owner)}{escape(one['database_name'] or '-')}"
            f"{f' <span class=br-note>{escape(note)}</span>' if note else ''}</td>"
            f"<td>{_backup_badge(one['status'], one['reason'])}{_note('by ' + one['by'] if one['asked'] and one['by'] != backup_policy.BY_NOBODY else '')}</td>"
            f"{_missing_cell([one])}{_proof_cell([one], minutes=minutes)}"
            + "".join(_newest_cell([one], level, now=now, minutes=minutes) for level in _LEVEL_KINDS)
            + f"{_copied_cell([one])}<td></td></tr>")


def _backups_cell(instance: dict) -> str:
    """The instance's verdict - ``lib.backup_policy``'s, the server page's own - with its count, and who takes them."""
    databases, summary = instance["databases"], instance["summary"]
    asked = [one for one in databases if one["asked"]]
    if not instance["judged"]:
        return f"<td class='br-mid'>{_backup_badge('NOT_JUDGED')}{_note('no backup metric is read from it: its databases and what is asked of them are not known')}</td>"
    status = str(summary.get("status") or "")
    if status not in _BACKUP_BADGE:
        return f"<td class='br-mid'>{_backup_badge('NOT_JUDGED')}{_note(str(summary.get('reason') or ''))}</td>"
    count = "" if status == "NOT_REQUIRED" else f"{summary.get('compliant', 0)} of {summary.get('eligible', 0)} databases within policy"
    by = [f"{sum(1 for one in asked if one['by'] == who)} by {who}" for who in
          (backup_policy.BY_DBABRAIN, backup_policy.BY_ITS_SERVER, backup_policy.BY_NOBODY)
          if any(one["by"] == who for one in asked)]
    return f"<td class='br-mid'>{_backup_badge(status)}{_note(count)}{_note('backed up ' + ', '.join(by) if by else '')}</td>"


def _instance_rows(instance: dict, retention: list[dict], *, minutes: int, now: datetime) -> str:
    """One instance: its row, then its databases folded under it, then its entries' retention."""
    server, databases = instance["server_id"], instance["databases"]
    group, many = f"bk-{server}", len(databases) > 1
    toggle = _toggle(group, len(databases), "databases") if many else ""
    own_note = _why_no_log(databases[0]) if len(databases) == 1 else ""
    head = (f"<tr class='br-inst'><td class='br-name'><b>{escape(server)}</b> <span class='badge bg-secondary-lt'>"
            f"{escape(instance['engine'])}</span> {toggle}{f'<span class=br-note>{escape(own_note)}</span>' if own_note else ''}</td>"
            + f"{_backups_cell(instance)}{_missing_cell(databases)}{_proof_cell(databases, minutes=minutes)}"
            + "".join(_newest_cell(databases, level, now=now, minutes=minutes) for level in _LEVEL_KINDS)
            + f"{_copied_cell(databases)}{_retention_cell(retention)}</tr>")
    body = "".join(_db_row(one, group=group, minutes=minutes, now=now) for one in databases) if many else ""
    return f"<tbody class='br-group'>{head}{body}</tbody>"


def _unknown_line(instances: list[dict], records: dict[str, dict]) -> str:
    """The database servers of the register this page can say nothing of: neither read nor backed up by dbabrain."""
    seen = {instance["server_id"].lower() for instance in instances}
    blind = [str(record.get("server_id")) for key, record in records.items()
             if str(record.get("db_type") or "host").lower() != "host" and key not in seen]
    if not blind:
        return ""
    return (f"<p class='br-note'>Not known for {len(blind)} server(s) - no backup metric is read from them and dbabrain takes "
            f"no backup of them: {escape(_named(blind))}.</p>")


def render_backups(instances: list[dict], *, retention: list[dict], records: dict[str, dict],
                   minutes: int | None = None, now: datetime | None = None) -> str:
    """The *Backups by instance* section, from :func:`backup_catalog_sections.build_instances`: the policy's verdict of
    every server a backup is read or held of, what the catalog holds, and whether a restore is proven (1.233, 1.252;
    one judgement with the other pages since 2.7.0.46)."""
    minutes = offset_minutes() if minutes is None else minutes
    now = now or datetime.now(timezone.utc)
    kept = backup_catalog_sections.build_retention(retention)
    live = [_instance_rows(instance, [r for r in kept if str(r["server"]) == instance["server_id"]], minutes=minutes, now=now)
            for instance in instances if instance["current"]]
    gone = [_db_row(one, minutes=minutes, now=now, owner=f"{instance['server_id']} / ")
            for instance in instances if not instance["current"] for one in instance["databases"]]
    table = ("<div class='table-responsive'><table class='table table-sm br-tbl'>"
             f"<thead>{_BACKUP_HEAD}</thead>{''.join(live)}</table></div>" if live
             else "<p class='br-empty'>No backup is read or held of any server yet.</p>")
    return (
        "<section class='br-sec' id='backups'><h2>Backups by instance</h2>"
        "<p class='subtitle'>Every server a backup is read or held of, whoever takes it. <b>Backups</b> is the verdict of "
        "backup_policy.json, the same on the server page, the fleet page and in the SLA: every database a backup is asked "
        "of, those dbabrain takes by its catalog, any other by the server's own history. The newest full, diff and log are "
        "the oldest among the databases somebody backs up; press the number of databases to list them. <b>Restore proof</b> "
        "is whether a restore of it succeeded in time - restore_drill_policy.json and the server's tier, the same as in the "
        "SLA; <i>not drilled yet</i> is a backup nobody has restored, not a backup that failed. Retention: what the "
        "instance's backup entries keep and how far back point-in-time recovery reaches; point at it for each entry.</p>"
        f"{table}{_unknown_line(instances, records)}"
        f"{_folded(gone, 'database(s) of servers switched off or no longer in the register', _BACKUP_HEAD)}</section>")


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


def _of(server: str, instances: Iterable[dict]) -> dict | None:
    return next((one for one in instances if one["server_id"].lower() == server.lower()), None)


def _database_count(instance: dict | None, drawn: int) -> str:
    """``12 / 20 databases``: those dbabrain backs up over those a backup is asked of - the policy's count, the one of the
    server page, the fleet page and the SLA (2.7.0.46). It was the databases ``DATABASE_CONFIG`` listed, less a list of
    this page's own: 21 beside the others' 20. A count that was not read is said, not guessed."""
    if instance is None or not instance["judged"]:
        return (f"<span class='br-note' title='No backup metric is read from it, so its databases are not known'>"
                f"{drawn} / ? databases</span>")
    asked = [one for one in instance["databases"] if one["asked"]]
    ours = sum(1 for one in asked if one["by"] == backup_policy.BY_DBABRAIN)
    return (f"<span class='br-note' title='{ours} backed up by dbabrain, of the {len(asked)} databases backup_policy.json "
            f"asks a backup of'>{ours} / {len(asked)} databases</span>")


def not_backed_up(instance: dict | None) -> tuple[list[str], list[str]]:
    """``(nobody backs up, their server's own jobs do)``: the databases a backup is asked of that dbabrain takes none of,
    by name (the operator, 2026-12-10: *each name is enough*)."""
    asked = [one for one in (instance or {}).get("databases") or [] if one["asked"]]
    return ([one["database_name"] for one in asked if one["by"] == backup_policy.BY_NOBODY],
            [one["database_name"] for one in asked if one["by"] == backup_policy.BY_ITS_SERVER])


def _missing_line(instance: dict | None) -> str:
    """In the card's header, beside the count it explains (the operator, 2026-12-11: *put it up there, by the
    1 / 2 databases*): under the calendars it sat after a row of them, where the eye had stopped looking."""
    nobody, own = not_backed_up(instance)
    said = [f"<span class='rp-missing-head'>{head} ({len(names)}):</span> {escape(_named(names))}" for head, names in
            (("Nobody backs up", nobody), ("Backed up by its server's own jobs", own)) if names]
    return f"<span class='rp-missing'>{'. '.join(said)}</span>" if said else ""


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
    asked = backup_policy.is_asked(policy, server_id=server, database=name, recovery_model="FULL" if has_log else "SIMPLE")
    state = ("" if not asked else
             "critical" if point is None or configured is None else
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
    # The restore itself applied ``n`` after one base: it is as many as it took, whatever the catalog holds today.
    most_logs = max(most_logs, parts["n"])
    return {"low": low, "high": low + per_log * most_logs, "per_log": per_log, "most_logs": most_logs, **parts}


def _predict_run(run: dict | None, most_logs: dict[str, int]) -> dict | None:
    """:func:`_predict` for a whole restore: the steps of **that** run, every database's, added - so what it took lies
    within what it says to expect (2.7.0.48). Each database's own newest restore may be another run's."""
    if run is None:
        return None
    parts = [_predict(part, most_logs.get(name, 0)) for name, part in run["parts"].items()]
    full, diff, logs, n = (sum(part[key] for part in parts) for key in ("full", "diff", "logs", "n"))
    low = (run["copy"] or 0.0) + full + diff
    return {"low": low, "high": low + sum(part["per_log"] * part["most_logs"] for part in parts), "copy": run["copy"],
            "full": full, "diff": diff, "logs": logs, "n": n, "per_log": logs / n if n else 0.0,
            "most_logs": max(part["most_logs"] for part in parts)}


def _objective_said(objective: tuple[float | None, str]) -> str:
    """The RTO objective and who states it: the server's tier, or the restore drill policy's one number."""
    target, tier = objective
    if not target:
        return "RTO objective: none stated - it is in no tier of sla_policies.json"
    return f"RTO objective: {_span(target)} (sla_policies.json, {f'tier {tier}' if tier else 'restore_drill'})"


def _rto(times: list[tuple[float, dict]], *, objective: tuple[float | None, str], minutes: int, scope: str, part: str,
         predicted: dict | None, copy_of: str | None = None) -> dict:
    """A measured RTO - ``times``: ``(seconds, run)`` for every successful restore of ``scope``, oldest first; the
    newest one's - and the range to expect (:func:`_predict`), against the server's objective (``DrillRule.rto_seconds``)."""
    target, goal = objective[0], _objective_said(objective)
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
    # A restore with no log, or whose chain went in as one step (RMAN), has one time and no range.
    if predicted and predicted["high"] > predicted["low"]:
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
    before its first step (the operator, 2026-12-11: *count the copy and decryption too*). Each database's own time is
    its share of the copy, by its files' bytes, and its own steps, in whatever order the run applied them
    (``BackupCatalogStore.restore_online_times``)."""
    runs: dict[int, dict] = {}
    for row in online:
        if str(row.get("source_server_id") or "").lower() != server.lower():
            continue
        opened = restore_calendar._instant(row.get("started_at"))
        back = restore_calendar._instant(row.get("online_at"))
        if opened is None or back is None:
            continue
        began = restore_calendar._instant(row.get("job_started_at"))
        ended = restore_calendar._instant(row.get("ended_at"))
        run = runs.setdefault(int(row["restore_run_id"]), {
            **row, "start": opened, "begin": began or opened, "copy": row["copy_seconds"], "back": {}, "own": {}, "parts": {},
            "whole": (ended - began).total_seconds() if began is not None and ended is not None else None,
            "check": row.get("check_seconds"), "clear": row.get("clear_seconds")})
        name = str(row.get("database_name") or "")
        run["back"][name] = max(0.0, (back - run["begin"]).total_seconds())
        run["parts"][name] = {"copy": (row.get("db_bytes"), row.get("run_bytes")), "full": row["full_seconds"],
                              "diff": row["diff_seconds"], "logs": row["log_seconds"], "n": int(row["logs"])}
    for run in runs.values():
        for name, part in run["parts"].items():
            mine, whole = part["copy"]
            part["copy"] = (None if run["copy"] is None else
                            run["copy"] * (float(mine) / float(whole)) if mine and whole else run["copy"] / len(run["back"]))
            run["own"][name] = (part["copy"] or 0.0) + part["full"] + part["diff"] + part["logs"]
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


def _objective_badge(rpos: dict[str, dict], names: list[str], objective: tuple[float | None, str]) -> str:
    """The objectives, apart from what the schedules and the drills give (the operator, 2026-12-11: *these RPO, RTO
    are the drill's; the RPO, RTO objective can differ*): the RPO objective is ``backup_policy.json``'s critical
    limit - the LOG rule's for a database with logs, the data backup rule's for one without (SIMPLE recovery) - and
    the RTO objective its tier's (2.7.0.48: one number, Tier 1's two hours, stood on every server)."""
    target, tier = objective
    groups: dict[str, list[str]] = {}
    for name in names:
        rpo = rpos[name]
        groups.setdefault(f"{_span(rpo['objective'])} ({'log' if rpo['has_log'] else 'no log'})"
                          if len(names) > 1 else _span(rpo["objective"]), []).append(name)
    rpo_text = " / ".join(groups)
    title = ("RPO objective: " + "; ".join(f"{value} for {', '.join(sorted(group, key=str.lower)) or 'the instance'}"
                                            for value, group in groups.items())
             + f" - backup_policy.json's critical limit. {_objective_said(objective)}.")
    return (f"<span class='badge bg-secondary-lt rp-obj' title='{escape(title, quote=True)}'>"
            f"Objective RPO {escape(rpo_text)} · RTO {escape(_span(target))}{escape(f' ({tier})') if tier else ''}</span>")


def _objectives(server: str, units: list, runs: dict[int, dict], *, now: datetime, minutes: int,
                policy: dict, objective: tuple[float | None, str], schedule: list[dict], redo: list | None = None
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
    most_logs_of: dict[str, int] = {}
    for name, engine, cumulative, rows in units:
        rpo = _rpo(rows, server=server, name=name, engine=engine, cumulative=cumulative, now=now, minutes=minutes,
                   policy=policy, schedule=schedule, redo=redo)
        rpos[name] = rpo
        point = restore_calendar.recovery_point(rows, engine=engine, cumulative=cumulative, redo=redo)
        most_logs = most_logs_of[name] = int((point or {}).get("most_logs") or 0)
        if name:
            times = [(run["own"][name], run) for run in ordered if name in run["own"]]
            rto = _rto(times, objective=objective, minutes=minutes, scope=name, copy_of=name,
                       predicted=_predict(times[-1][1]["parts"][name] if times else None, most_logs),
                       part=f"{name}'s own restore (its share of the copy, by its files' bytes, and its own steps)")
        else:
            times = [(max(run["back"].values()), run) for run in ordered]
            newest = times[-1][1] if times else None
            rto = _rto(times, objective=objective, minutes=minutes, scope=server,
                       predicted=_predict_run(newest, dict.fromkeys((newest or {}).get("parts") or (), most_logs)),
                       part="the restore, its start to its last step applied")
        lines[name] = _badge(rpo["text"], rpo["state"], rpo["title"]) + (
            _badge(rto["text"], rto["state"], rto["title"]) if drilled else "")
        if not name and times:
            lines[name] += _after_badge(times[-1][1])
    if not names or names == [""]:
        return lines.get("", "") + _objective_badge(rpos, [""], objective), {}
    # The instance: the restores that brought back the most of its databases; its RTO is when the last of them
    # was back, its range that run's own steps.
    most = max((len(set(run["back"]) & set(names)) for run in ordered), default=0)
    whole = [run for run in ordered if most and len(set(run["back"]) & set(names)) == most]
    times = [(max(run["back"].values()), run) for run in whole]
    summed = _predict_run(whole[-1] if whole else None, most_logs_of)
    scope = f"{most} of {len(names)} databases" if most else "any database"
    rto = _rto(times, objective=objective, minutes=minutes, scope=scope, predicted=summed,
               part=f"bringing back {scope}, the restore's start to the last of them back")
    if summed:
        rto["title"] = rto["title"].replace(" To expect:", " To expect, every database's steps added:")
    if most and most < len(names):
        # A restore of some of its databases measured those: green for one of seven read as the instance's (2.7.0.48).
        rto.update(state="", text=f"RTO not measured whole: {most} of {len(names)} databases back in {_span(times[-1][0])}",
                   title=f"No restore brought back all {len(names)} databases, so the instance's own RTO is not known. {rto['title']}")
    return (_rpo_head(rpos, names) + (_badge(rto["text"], rto["state"], rto["title"]) if drilled else "")
            + (_after_badge(times[-1][1]) if times else "") + _objective_badge(rpos, names, objective)), lines


def _ages(hours: list[float]) -> str:
    """``4h old`` or ``4h - 12h old``: the newest and the oldest of several databases' ages."""
    if not hours:
        return ""
    said = [backup_policy.age_text(one) for one in (min(hours), max(hours))]
    return f"{said[0]} old" if said[0] == said[1] else f"{said[0]} - {said[1]} old"


def _not_ours(instances: list[dict]) -> str:
    """The servers dbabrain takes no backup of, in one table: what their own history shows of each, and what nobody backs
    up. Fourteen cards of a header and nothing under it stood here, amber alike whether the server's own jobs took a log
    every half hour or no backup existed (2.7.0.48)."""
    rows = []
    for instance in instances:
        nobody, own = not_backed_up(instance)
        if not nobody and not own:
            continue
        records = [one["record"] for one in instance["databases"] if one["database_name"] in own]
        data = [slot["age_hours"] for one in records if (slot := one.get("data_backup") or one["types"]["FULL"])["age_hours"] is not None]
        asked_logs = [one["types"]["LOG"] for one in records if one["types"]["LOG"]["required"]]
        logs = [slot["age_hours"] for slot in asked_logs if slot["age_hours"] is not None]
        never = len(asked_logs) - len(logs)
        said = "; ".join(part for part in (
            _ages(logs), f"none on record of {never} that need{'s' if never == 1 else ''} one" if never else "") if part)
        rows.append(f"<tr><td class='br-name'>{escape(instance['server_id'])}</td><td>{escape(instance['engine'])}</td>"
                    f"<td class='br-wrap'>{escape(_named(own)) or '-'}</td><td>{escape(_ages(data)) or '-'}</td>"
                    f"<td>{escape(said) or ('not asked' if own else '-')}</td>"
                    f"<td class='br-wrap rp-missing-head'>{escape(_named(nobody)) or '-'}</td></tr>")
    if not rows:
        return ""
    return ("<h3 class='rp-others' id='not-ours'>Not backed up by dbabrain</h3><p class='subtitle'>dbabrain holds no backup of "
            "these servers, so it can restore none of their databases. What their own backup history shows, and the databases "
            "nobody backs up.</p><div class='table-responsive'><table class='table table-sm br-tbl'><thead><tr><th>Server</th>"
            "<th>Engine</th><th>Backed up by its own jobs</th><th>Newest full or diff</th><th>Newest log</th>"
            f"<th>Nobody backs up</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>")


def render_calendars(catalog, *, servers: set[str] | None = None, now: datetime | None = None,
                     minutes: int | None = None, instances: Iterable[dict] = (),
                     policy: dict | None = None, rule: restore_drill.DrillRule | None = None,
                     schedules: dict[str, list[dict]] | None = None) -> str:
    """The *Restore points* section: each instance's calendar (:mod:`restore_calendar`) from its oldest day
    with a backup - the last 30 days at least, a year at most - in the configured clock's days, as every
    moment on the page. ``instances`` (:func:`backup_catalog_sections.build_instances`) says how many of each SQL
    Server's databases dbabrain backs up, beside its name, and the ones it does not by name (in the header since
    2026-12-11). An instance with none in the catalog has no calendar: the last table names those with what is known of
    their own backups (:func:`_not_ours`). ``rule``: what each server's RTO is held to, its tier's or the drill
    policy's (``db.restore_drill``)."""
    rule = rule or restore_drill.DrillRule()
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
            objective=rule.rto_seconds(server), schedule=(schedules or {}).get(server.lower(), []), redo=redo)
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
        count = _database_count(_of(server, instances), len(units)) if sqlserver else ""
        missing = _missing_line(_of(server, instances)) if sqlserver else ""
        drawn_servers.add(server.lower())
        cards.append(f"<div class='card rp-card'><div class='card-header'><h3 class='card-title'>{escape(server)}</h3>"
                     f"<span class='badge bg-secondary-lt'>{engine}</span>{count}"
                     f"<span class='rp-objs rp-objs-head'>{head_objectives}</span>{missing}</div>"
                     f"<div class='card-body rp-body'>{''.join(lines)}</div></div>")
    body = f"<div class='rp-cards'>{''.join(cards)}</div>" if cards else "<p class='br-empty'>The catalog holds no backup yet.</p>"
    body += _not_ours([one for one in instances if one["current"] and one["server_id"].lower() not in drawn_servers])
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
        "to the RTO objective of the server's tier in sla_policies.json. In brackets the range to expect of the same "
        "restore: with no log to apply, and with the most logs one base has had. Point at either for where it was "
        "read.</p>"
        f"{restore_calendar.legend(minutes, engines)}{body}</section>")


_DRILL_HEAD = ("<tr><th>Restores from / drill</th><th>Restore proof</th><th>Last run</th>"
               "<th>OK, 7 days</th><th>OK, 30 days</th><th>Onto</th></tr>")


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


def _entry_row(d: dict, *, group: str = "", minutes: int) -> str:
    """One restore entry: what ran. Whether its databases are proven is the instance's, never the entry's (2.7.0.44)."""
    hidden = f" class='br-db' data-of='{escape(group)}' hidden" if group else " class='br-db'"
    meant = f" <span class='br-note'>meant to run {escape(d['tier'])}</span>" if d.get("tier") else ""
    return (f"<tr{hidden}><td class='br-name'>{escape(d['restore_id'])}{meant}</td>"
            f"<td><span class='br-note'>last done {_local(d['last_success'], minutes=minutes)}</span></td>"
            f"<td>{_local(d['last_run'], minutes=minutes)} <span class='br-note'>{escape(d['last_phase'] or '')}</span></td>"
            f"<td>{d['ok_7']} / {d['runs_7']}</td><td>{d['ok_30']} / {d['runs_30']}</td>"
            f"<td>{escape(d['target'] or '')}</td></tr>")


def render_drills(catalog, *, proofs: list[dict], now: datetime | None = None, entries: list[dict] | None = None,
                  minutes: int | None = None) -> str:
    """The *Restore drills* section (0.35.0, 1.253): every instance dbabrain holds a backup of, with the one answer to
    whether a restore of its databases is proven (``db.restore_drill``, what the backup page and the SLA print - 2.7.0.44)
    and, folded, the drills that ran. The whole history: the last success of a drill may be older than any window."""
    now = now or datetime.now(timezone.utc)
    minutes = offset_minutes() if minutes is None else minutes
    drills = backup_catalog_sections.build_drills(catalog.drill_runs(), now=now, entries=entries)
    by_source: dict[str, list[dict]] = {}
    for d in drills:
        if not d["removed"]:
            by_source.setdefault(str(d["source"] or "-").lower(), []).append(d)
    proof_of: dict[str, list[dict]] = {}
    for proof in proofs:
        proof_of.setdefault(proof["server_id"].lower(), []).append({"proof": proof, "database_name": proof["database_name"]})
    names = {**{str(d["source"] or "-").lower(): str(d["source"] or "-") for rows in by_source.values() for d in rows},
             **{proof["server_id"].lower(): proof["server_id"] for proof in proofs}}
    groups = []
    for key in sorted(names):
        rows, judged = by_source.get(key, []), proof_of.get(key, [])
        group = f"dr-{names[key]}"
        last_run = max((d for d in rows if d["last_run"]), key=lambda d: str(d["last_run"]), default=None)
        why = ([reason for _name, reason in _unproven(judged)] if len(judged) == 1 else
               backup_policy.by_reason(_unproven(judged)))
        toggle = _toggle(group, len(rows), "drills") if rows else "<span class='br-note'>no restore entry</span>"
        head = (f"<tr class='br-inst'><td class='br-name'><b>{escape(names[key])}</b> {toggle}</td>"
                f"{_proof_cell(judged, minutes=minutes, why=why) if judged else '<td>-</td>'}"
                f"<td>{_local(last_run['last_run'] if last_run else None, minutes=minutes)}"
                f"{' <span class=br-note>' + escape(last_run['last_phase'] or '') + '</span>' if last_run else ''}</td>"
                f"<td>{sum(d['ok_7'] for d in rows)} / {sum(d['runs_7'] for d in rows)}</td>"
                f"<td>{sum(d['ok_30'] for d in rows)} / {sum(d['runs_30'] for d in rows)}</td>"
                f"<td>{escape(', '.join(sorted({str(d['target'] or '') for d in rows})))}</td></tr>")
        body = "".join(_entry_row(d, group=group, minutes=minutes) for d in rows)
        groups.append(f"<tbody class='br-group'>{head}{body}</tbody>")
    table = ("<div class='table-responsive'><table class='table table-sm br-tbl'>"
             f"<thead>{_DRILL_HEAD}</thead>{''.join(groups)}</table></div>" if groups
             else "<p class='br-empty'>No backup is held of any database yet, so there is nothing to drill.</p>")
    gone = _folded([_entry_row(d, minutes=minutes) for d in drills if d["removed"]], "drill(s) no longer configured", _DRILL_HEAD)
    return (
        "<section class='br-sec' id='drills'><h2>Restore drills</h2>"
        "<p class='subtitle'>Every instance dbabrain holds a backup of, and whether a restore of its databases is proven: "
        "how old a success may be and how long it may take are the server's tier in sla_policies.json, or "
        "restore_drill_policy.json - one rule, the backup page's and the SLA's. The instance shows its worst database, and "
        "why; press the number of drills to list what ran.</p>"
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
        lambda name: name == here or (Path(report_dir) / name).exists() or name in (BACKUP_PAGE, RESTORE_PAGE))


#: The grouped tables' and the calendars' own rules - layout only; their look is Tabler's table, badge and
#: card and the site kit's ``k-cal``, put on the page by ``lib.page_kit``.
GROUPED_CSS = """
  .br-sec{margin:16px 0 24px}
  .br-tbl{font-size:13px;margin-bottom:0}
  .br-tbl th,.br-tbl td{vertical-align:top;white-space:nowrap}
  .br-tbl td.br-name{white-space:normal;min-width:13rem}
  .br-tbl td.br-wrap{white-space:normal;min-width:18rem}
  .br-tbl td.br-mid{min-width:12rem}
  .br-tbl td .br-note{white-space:normal;max-width:18rem}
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
  .rp-others{margin:22px 0 2px;font-size:1rem}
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
                backups: str = "", stamp: str = "", repositories: str = "", state: tuple[str, str] = ("", "")) -> str:
    """``backup.html``, its file rows baked in - every file but the logs, whose rows are each server's own
    file, fetched when *Log backups* is opened (0.41.0, 1.393)."""
    return _fill(TEMPLATE_HTML, {
        "__REPORT_CSS__": report_css(),
        "__BANNER_CSS__": page_banner.CSS,
        "__PAGE_BANNER__": page_banner.render(alert=lockdown_store.page_notice(), console=data_sources.console_href(), title="Backups", snapshot_at=snapshot_date, here=BACKUP_PAGE, state=state,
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
                        drills: str = "", restores: str = "", repositories: str = "",
                        state: tuple[str, str] = ("", "")) -> str:
    """``restore.html``: restore points, drills, restores - all baked in."""
    return _fill(RESTORE_TEMPLATE, {
        "__REPORT_CSS__": report_css(),
        "__BANNER_CSS__": page_banner.CSS,
        "__PAGE_BANNER__": page_banner.render(alert=lockdown_store.page_notice(), console=data_sources.console_href(), title="Restores", snapshot_at=snapshot_date, here=RESTORE_PAGE, state=state,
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


def register() -> dict[str, dict]:
    """The register's servers that are switched on, by lower-case ``server_id`` - through ``lib.data_sources``, the one
    reader of data/, never the backup app."""
    return {str(item.get("server_id") or "").lower(): item for item in data_sources.load_db_instances()
            if isinstance(item, dict) and item.get("server_id") and target_flags.is_target_enabled(item)}


def load_instances(source, catalog, *, records: dict[str, dict], days: float, now: datetime
                   ) -> tuple[list[dict], list[dict]]:
    """``(instances, proofs)``: :func:`backup_catalog_sections.build_instances` over the policy's verdict of every server
    (``inventory_health.judge_backups``, the server page's and the fleet page's own) and ``db.restore_drill``'s."""
    from dbabrain.db.metric_store import MetricStore
    from dbabrain.reports.inventory_health import judge_backups

    with catalog.connect() as conn:
        proofs = restore_drill.judged(conn, rule=restore_drill.load_rule(), now=now,
                                      servers=[str(record["server_id"]) for record in records.values()])
    judged = judge_backups(MetricStore(source), days=days)
    return backup_catalog_sections.build_instances(catalog.coverage(), judged=judged, proofs=proofs,
                                                   records=records), proofs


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


def build_page(*, sqlite_path, output_dir: str | Path, stamp: str, snapshot_date: str, days: float) -> str:
    """Write ``backup.html``, ``restore.html`` and the old ``backup-restore.html`` (each with its dated copy)
    from the catalog; ``""`` when the catalog cannot be opened - no page, so no banner offers a link to one
    that is not there. ``days`` is how far back the backup metrics are read, as the server pages of the same build read
    them. Answers the backup page's path."""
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
        now, records = datetime.now(timezone.utc), register()
        instances, proofs = load_instances(sqlite_path, catalog, records=records, days=days, now=now)
        servers = {str(record["server_id"]) for record in records.values()}
        backups = render_backups(instances, retention=catalog.retention_by_entry(), records=records, now=now)
        calendars = render_calendars(catalog, servers=servers, instances=instances, now=now,
                                     policy=data_sources.load_backup_policy(),
                                     rule=restore_drill.load_rule(),
                                     schedules=data_sources.backup_schedules())
        drills = render_drills(catalog, proofs=proofs, entries=data_sources.load_restore_entries(), now=now)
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
    except Exception as exc:  # noqa: BLE001 - the other pages are still built; these are not offered
        # Said, not only left out: a policy file refused by a field's name read as a page that quietly stayed as it was.
        print(f"The backup and restore pages are not written: {type(exc).__name__}: {exc}", file=sys.stderr)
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
                                             backups=backups, stamp=stamp, repositories=repositories,
                                             state=backups_said(instances)), stamp=stamp, archive_only=False)
    _write(out_dir, RESTORE_PAGE, render_restore_page(snapshot_date=snapshot_date, report_dir=out_dir,
                                                      calendars=calendars, drills=drills, restores=restores,
                                                      repositories=repositories, state=restores_said(instances)),
           stamp=stamp, archive_only=False)
    _write(out_dir, OLD_PAGE, render_old_page(), stamp=stamp, archive_only=False)
    return str(out_dir / BACKUP_PAGE)
