"""The *Restores* table - each restore, and under it the files it applied in order - drawn one way on
the fleet's restore page (``restore.html``; ``backup-restore.html`` until 2.0.0) and on a server's page (``server-metrics.html``) (0.39.0,
1.365).

The fleet page drew it first, in Python, from :func:`backup_catalog_sections.build_restores`. The
server page is drawn in the browser from its JSON, and a second drawing of the same table in
JavaScript would drift from this one - the reason ``backup_files.js`` is one file pasted into both
pages. So the server page carries this table as HTML, every value escaped here, and its script only
folds it under its backup section.

One clock for what dbabrain stores: a run's start and end, the moment it was asked to reach, a file's
*applied*, a backup's end and a STOPAT are held in UTC (2.0.0, 1.504) and shown in the configured clock
with its offset, as every moment of the page around the table. *Restored to* is that moment, or *latest*
and the moment the newest was asked for. Where a database stopped is what the TARGET recorded, in the
source server's clock, and is printed as recorded - a reading, not a row of the store. What a run did
not record reads *not recorded* - never a blank that reads as *none*.
"""

from __future__ import annotations

from html import escape

from dbabrain.lib.timezone import format_display_text
from dbabrain.reports import backup_catalog_sections
from dbabrain.reports.page_texts import page_rules


def restore_rows() -> int:
    """How many of the newest restores a page lists - the fleet's, or one server's (``page_rules.table_rows.restores``)."""
    return page_rules()["table_rows"]["restores"]


NOT_RECORDED = "<span class='rs-none'>not recorded</span>"


def when_text(value) -> str:
    """One of dbabrain's own moments (stored UTC) in the configured clock, labelled with its offset;
    ``-`` when there is none."""
    text = str(value or "").strip()
    return escape(format_display_text(text)) if text else "-"


def as_recorded(value) -> str:
    """A moment the TARGET recorded of where a database stopped - the source server's clock - as it is."""
    text = str(value or "").strip()
    return escape(text[:19].replace("T", " ")) if text else "-"


def counts_text(counts: dict, order: tuple[str, ...]) -> str:
    known = [f"{counts[name]} {name}" for name in order if counts.get(name)]
    other = [f"{number} {name}" for name, number in counts.items() if name not in order and number]
    return ", ".join(known + other)


def _named(database: str, restored_as: str) -> str:
    return escape(database if not restored_as or database.lower() == restored_as.lower()
                  else f"{database} as {restored_as}")


def _landed_line(one: dict) -> str:
    where = ("stopped at " + as_recorded(one["stopAt"]) if one["byStopat"] and one["stopAt"]
             else "last backup applied ended " + as_recorded(one["lastBackupFinished"])
             if one["lastBackupFinished"] else "stop point not read")
    # One block per database. Its own class names: the pages share the server page's stylesheet,
    # where `verdict` is the big verdict block - each stop point came out with blank lines under it.
    return (f"<div class='rs-db'>{_named(one['database'], one['restoredAs'])}: {where} "
            f"<span class='rs-note'>({escape(one['verdict'])})</span></div>")


def _landed(landed: list[dict]) -> str:
    """Where each database stopped, one line per outcome (0.41.0, 1.394).

    A drill of 13 databases said 13 lines of 4-5 wrapped lines each - every run half a screen high,
    though all 13 stopped at the same moment or each at the end of its own chain. The databases that
    reached the same place are one line - how many, where (a STOPAT's moment, or the span of their
    last backups' ends), the verdict - and their names fold under it. A verdict that is NOT what was
    asked keeps its names in sight: that line is the one to read. One database is its own line, as
    before."""
    if not landed:
        return NOT_RECORDED
    groups: dict[tuple[str, str], list[dict]] = {}
    for one in landed:
        stop = str(one["stopAt"] or "") if one["byStopat"] else ""
        groups.setdefault((str(one["verdict"]), stop), []).append(one)
    lines = []
    for (verdict, stop), ones in groups.items():
        if len(ones) == 1:
            lines.append(_landed_line(ones[0]))
            continue
        ends = sorted(str(one["lastBackupFinished"]) for one in ones if one["lastBackupFinished"])
        where = ("stopped at " + as_recorded(stop) if stop
                 else "last backups applied ended " + (as_recorded(ends[0]) if ends[0][:19] == ends[-1][:19]
                                                       else f"{as_recorded(ends[0])} - {as_recorded(ends[-1])}")
                 + ("" if len(ends) == len(ones) else f"; {len(ones) - len(ends)} not read")
                 if ends else "stop point not read")
        names = ", ".join(_named(one["database"], one["restoredAs"]) for one in ones)
        head = f"<b>{len(ones)} databases</b>: {where} <span class='rs-note'>({escape(verdict)})</span>"
        lines.append(f"<div class='rs-db'>{head}<div class='rs-why'>{names}</div></div>"
                     if verdict.startswith("NOT") or not ends and not stop
                     else f"<div class='rs-db'>{head}<details class='rs-dbs'><summary>which</summary>{names}</details></div>")
    return "".join(lines)


def _chain_row(row: dict) -> str:
    unknown = "" if row["inCatalog"] else " <span class='rs-none'>(not in the backup catalog)</span>"
    # A skipped log carries SQL Server's reason, a failed step its error: the reason is the result.
    result = escape(row["result"]) + (" - " + escape(row["error"][:200]) if row["error"] else "")
    last = ("STOPAT " + when_text(row["stopat"])) if row["stopat"] else ("recovers" if row["recovers"] else "-")
    # Only an applied file has an applied time; one the run applied and did not stamp is not recorded.
    applied = (when_text(row["appliedAt"]) if row["appliedAt"]
               else NOT_RECORDED if row["result"] == "applied" else "-")
    return (f"<tr><td>{escape(str(row['position']))}</td><td>{escape(row['step'])}</td>"
            f"<td class='db'>{_named(row['database'], row['restoredAs'])}</td>"
            f"<td class='file'>{escape(row['file'])}{unknown}</td>"
            f"<td>{when_text(row['backupEnded']) if row['backupEnded'] else NOT_RECORDED}</td>"
            f"<td class='st-{escape(row['result'])}'>{result}</td><td>{applied}</td>"
            f"<td>{last}</td></tr>")


#: How a failed step is recovered, by its row's ``recoverable`` (2.5.0): a restore recovers by its ``restore_id`` again.
RECOVERS = {"yes": "recoverable - run the same restore again", "no": "not recoverable - fix its cause, then run it again"}


def _failed_step(item: dict) -> str:
    """The step the run failed at, and whether running its ``restore_id`` again carries it on (2.2.0.5 S7)."""
    step = item.get("failedStep")
    if not step:
        return ""
    how = RECOVERS.get(step["recoverable"], step["recoverable"] or NOT_RECORDED)
    again = f" - recovered by run {escape(str(step['recoveredBy']))}" if step.get("recoveredBy") else ""
    return (f"<div class='rs-why'>at step {escape(str(step['number']))} {escape(step['name'])}</div>"
            f"<div class='rs-run'>{escape(how)}{again}</div>")


def _steps_row(item: dict) -> str:
    """The run's steps in a row of their own, folded - each as its list ran it."""
    steps = item.get("runSteps") or []
    if not steps:
        return ""
    lines = "".join(
        f"<tr><td>{escape(str(step['number']))}</td><td>{escape(step['name'])}</td>"
        f"<td class='st-{escape(step['state'])}'>{escape(step['state'])}"
        + (" - " + escape(step["error"][:200]) if step["error"] else "") + "</td>"
        f"<td>{escape(step['recoverable'])}</td>"
        f"<td>{when_text(step['started']) if step['started'] else '-'}</td>"
        f"<td>{when_text(step['ended']) if step['ended'] else '-'}</td></tr>" for step in steps)
    return ("<tr class='chain-row'><td colspan='7'><details><summary>the steps of its list, as they ran</summary>"
            "<table class='chain'><thead><tr><th>#</th><th>Step</th><th>State</th><th>Recoverable</th>"
            f"<th>Started</th><th>Ended</th></tr></thead><tbody>{lines}</tbody></table></details></td></tr>")


def _restored_to(item: dict) -> str:
    """*Restored to*: the moment asked, or *latest* and when the newest was asked for (1.504)."""
    if item.get("latest"):
        return f"latest<div class='rs-run rs-when'>asked {when_text(item['moment'])}</div>"
    return f"<span class='rs-when'>{when_text(item['moment'])}</span>"


def restores_table(restores: list[dict], *, empty: str) -> str:
    """The table: ``restores`` is :func:`backup_catalog_sections.build_restores`'s, newest first;
    ``empty`` the sentence a table with no restore says."""
    rows = []
    for item in restores:
        how = "done" if item["phase"] == "done" else ("failed" if item["phase"] == "error" else item["phase"] or "?")
        landed = _landed(item["landed"])
        # The chain in a row of its own, across the table: inside the last column its file names
        # wrapped letter by letter at 1366 px (looked at in a browser, 2026-11-13).
        chain_row_html = ""
        if item["chain"]:
            counts = (f"<div class='rs-when'>{item['files']} file(s) - "
                      f"{escape(counts_text(item['results'], ('applied', 'skipped', 'failed', 'planned')))}</div>"
                      f"<div class='rs-run'>{escape(counts_text(item['steps'], ('full', 'diff', 'log')))}</div>")
            chain_row_html = (
                "<tr class='chain-row'><td colspan='7'><details><summary>the files, in the order they went in"
                "</summary><table class='chain'><thead><tr><th>#</th><th>Step</th><th>Database</th><th>File</th>"
                "<th>Backup finished</th><th>Result</th><th>Applied</th><th>Ends with</th></tr></thead>"
                f"<tbody>{''.join(_chain_row(row) for row in item['chain'])}</tbody></table></details></td></tr>")
        else:
            counts = NOT_RECORDED
        rows.append(
            f"<tr{' class=has-chain' if chain_row_html else ''}>"
            f"<td>{escape(item['restoreId'])}<div class='rs-run'>run {escape(str(item['run']))}"
            + (f" · {escape(str(item['tier']))}" if item["tier"] else "") + "</div></td>"
            f"<td class='rs-route'><div>{escape(item['source'])}</div><div>&rarr; {escape(item['target'])}</div></td>"
            f"<td class='rs-when'>{when_text(item['started'])}</td>"
            f"<td class='st-{escape(how)}'>{escape(how)}<div class='rs-run rs-when'>{when_text(item['ended']) if item['ended'] else 'not closed'}</div>"
            # The reason's first 160 characters, the whole of it on hover (1.394): 400 in that column
            # stood a failed run ~20 lines high.
            + (f"<div class='rs-why' title='{escape(item['error'][:2000])}'>{escape(item['error'][:160])}"
               f"{'...' if len(item['error']) > 160 else ''}</div>" if item["error"] else "")
            + _failed_step(item) + "</td>"
            f"<td>{_restored_to(item)}</td><td>{landed}</td><td>{counts}</td></tr>{_steps_row(item)}{chain_row_html}")
    body = "".join(rows) or f"<tr><td colspan='7'>{escape(empty)}</td></tr>"
    return ("<table><thead><tr><th>Restore</th><th>From &rarr; onto</th><th>Started</th><th>Ended</th>"
            "<th>Restored to</th><th>Where each database stopped</th><th>Files applied</th></tr></thead>"
            f"<tbody>{body}</tbody></table>")


def for_server(runs: list[dict]) -> dict:
    """A server page's *Restores* (``restores`` in its payload): ``runs`` is
    ``BackupCatalogStore.restore_history(server_id=...)`` - the restores that read this server's
    backups or restored onto it. The table is :func:`restores_table`, in the class names the
    stylesheet both pages share gives it (``section.restores``); the counts are for the fold's line.
    ``{}`` when the catalog holds none: the page then draws no section, as for its backup files."""
    restores = backup_catalog_sections.build_restores(runs)
    if not restores:
        return {}
    return {"shown": len(restores), "limit": restore_rows(),
            "failed": sum(1 for item in restores if item["phase"] == "error"),
            "refused": sum(1 for item in restores if item["phase"] == "refused"),
            "html": "<section class='recover restores'>"
                    + restores_table(restores, empty="The catalog holds no restore of or onto this server.")
                    + "</section>"}
