"""Publish SLA results to the two dbabrain delivery channels, without importing either app:

* Telegram — insert a row into ``telegram_send_messages`` (the telegram app's send queue).
* Web host — render a self-contained HTML page into the webhost serving root
  (``<runtime>/reports``), served at ``/report_dba/sla.html``.
"""

from __future__ import annotations

from typing import Any

import html
from datetime import datetime, timezone
from pathlib import Path

from dbabrain.lib import sealed_tree as _sealed
from dbabrain.lib import data_sources, engine_sections, page_banner, page_kit, page_style
from dbabrain.lib.json_io import atomic_write_text
from dbabrain.db import lockdown_store
from dbabrain.sla.models import SlaPolicy, SlaPolicyResult, SlaValidationSummary, state_key
from dbabrain.sla.storage import SlaStore
from dbabrain.lib.timezone import file_stamp, format_display


# Status -> (emoji, css class) used in both the Telegram text and the HTML page.
STATUS_DISPLAY = {
    "PASSED": ("✅", "ok"),
    "BURNING": ("🔥", "bad"),
    "AT_RISK": ("⚠️", "warn"),
    "FAILED": ("❌", "bad"),
    "NO_DATA": ("⬜", "nodata"),
    # Not a measurement: nothing was graded because nothing says what "good" is. It reads like
    # NO_DATA on purpose - blank, not green - and the summary's `reason` says which file is
    # missing. Green here would report an unjudged estate as compliant.
    "NOT_CONFIGURED": ("⬜", "nodata"),
    # 2.1.0: a unit of a report-only tier - measured, judged against nothing. Blank like NO_DATA, never
    # green (it met no objective) and never red (it had none).
    "REPORTED": ("📋", "nodata"),
}


SLA_NOTIFY_LEVEL = "sla"


def summary_notify_level(summary: SlaValidationSummary, groups: dict[str, str] | None = None) -> str:
    """The notify level this SLA run reports at.

    A deployment that dedicates a group to SLA (``notify_level: "sla"``) gets **every** SLA run
    there, pass or fail — the point of a per-domain group is that one place holds the whole
    story, instead of a FAILED run landing in Criticals next to unrelated alerts.

    Without such a group configured, the old severity routing stands: FAILED -> critical,
    AT_RISK/NO_DATA -> warning, otherwise logging. ``groups`` is the level -> chat map; omitted
    (or unresolvable) it is fetched from the shared router.
    """
    if groups is None:
        try:
            from dbabrain.lib.telegram_route import telegram_groups

            groups = telegram_groups()
        except Exception:  # noqa: BLE001 - routing unavailable: fall back to severity levels.
            groups = {}
    if str((groups or {}).get(SLA_NOTIFY_LEVEL) or "").strip():
        return SLA_NOTIFY_LEVEL
    if summary.status in ("FAILED", "BURNING") or summary.failed_count > 0 or getattr(summary, "burning_count", 0) > 0:
        return "critical"
    if summary.at_risk_count > 0 or summary.no_data_count > 0:
        return "warning"
    return "logging"


def chat_id_for_level(groups: dict[str, str], level: str) -> str:
    # Routing belongs to the shared layer; this app applies no rules of its own.
    from dbabrain.lib.telegram_route import chat_id_for_level as _resolve

    return _resolve(groups, level)


# Telegram rejects a sendMessage body longer than 4096 chars with HTTP 400
# ("message is too long"). Keep a margin below that; the full detail is always on the
# published web report, so the message only needs the header + as many worst-first
# attention lines as fit, then a "N more" pointer.
TELEGRAM_MESSAGE_MAX_CHARS = 3900


#: How many findings of one kind get named before the message defers to the web report. Six is
#: about what a phone notification shows without being collapsed; past that the reader is scrolling
#: a wall of text to find the one line that changed, which is the habit this whole redesign breaks.
TRANSITION_DETAIL_LIMIT = 6


def build_transition_message(summary: SlaValidationSummary, diff, decision, *, report_url: str = "") -> str:
    """A message about what *changed*, not a re-listing of everything that is wrong.

    The old body restated every non-passing row every hour: 3,852 characters of mostly identical
    text, which is how a channel gets muted. This one leads with the transition counts, names only
    the findings that moved, and links to the page for the standing detail — the page is always
    current, so copying it into the message bought nothing but length.
    """
    counts = diff.counts
    # No leading emoji here: the send layer tags every outgoing message from its header line
    # (dbabrain.telegram.severity), so one vocabulary covers all producers. What this function owes
    # it is a header that states the severity in words — see transition_status().
    if decision.kind == "reminder":
        headline = f"SLA daily reminder — {counts['unchanged']} unresolved"
    elif decision.kind == "baseline":
        headline = f"SLA baseline — {summary.failed_count} failing at first evaluation"
    else:
        # Every movement that happened, in one line. An earlier version said only "0 new, 3
        # recovered" while a policy had dropped to 0% in the same run: a headline that reports
        # good news and omits the bad is worse than no headline.
        moves = [f"{counts['new_failed']} new failed", f"{counts['recovered']} recovered"]
        if counts["worsened"]:
            moves.append(f"{counts['worsened']} worse")
        if counts["improved"]:
            moves.append(f"{counts['improved']} better")
        headline = "SLA changes — " + ", ".join(moves)

    burn_fleet = f"{summary.burning_count} burning · " if getattr(summary, "burning_count", 0) else ""
    lines = [
        headline,
        f"Window end: {summary.window_end}",
        f"❌ {counts['new_failed']} new failed · ✅ {counts['recovered']} recovered · "
        f"➖ {counts['unchanged']} unchanged",
        f"Fleet now: {summary.passed_count} passed · {burn_fleet}{summary.at_risk_count} at risk · "
        f"{summary.failed_count} failed · {summary.no_data_count} no-data",
    ]

    by_key = {state_key(result.policy_id, result.target_id): result for result in summary.results}
    lines += _transition_block("🆕 Newly failing", diff.new_bad, by_key)
    lines += _transition_block("✅ Recovered", diff.recovered, by_key, detail=False)
    lines += _transition_block("🔺 Worse", [item[0] for item in diff.worsened], by_key)
    lines += _transition_block("🔻 Better", [item[0] for item in diff.improved], by_key, detail=False)
    if decision.kind == "reminder":
        lines += _transition_block("➖ Still failing", diff.unchanged_bad, by_key)
    if diff.vanished_bad:
        # Explicitly not filed under "recovered": these stopped being evaluated. Saying so is the
        # difference between a fixed problem and a policy somebody quietly switched off.
        lines.append("")
        lines.append(f"⬜ {len(diff.vanished_bad)} no longer evaluated (policy or target removed)")

    if report_url:
        lines.append("")
        lines.append(f"Full detail: {report_url}")
    body = "\n".join(lines)
    if len(body) > TELEGRAM_MESSAGE_MAX_CHARS:
        body = body[: TELEGRAM_MESSAGE_MAX_CHARS - 1].rstrip() + "…"
    return body


def transition_status(diff, decision) -> str:
    """What this *message* is, for the send layer's emoji — not what the fleet is.

    The run status is FAILED on any estate with a standing backlog, so passing it through would
    stamp ❌ on a message whose only content is three recoveries. Severity here belongs to the
    change being reported: something newly broken is critical, something that got worse is a
    warning, and a message carrying only good news should look like good news.
    """
    if diff.new_bad:
        return "CRITICAL"
    if diff.worsened or decision.kind in ("reminder", "baseline"):
        return "WARNING"
    if diff.recovered or diff.improved:
        return "SUCCESS"
    return "WARNING"


def _transition_block(title: str, keys, by_key: dict, *, detail: bool = True) -> list[str]:
    """One titled group, capped, with a count of what was left out."""
    keys = list(keys)
    if not keys:
        return []
    lines = ["", f"{title} ({len(keys)}):"]
    for key in keys[:TRANSITION_DETAIL_LIMIT]:
        result = by_key.get(key)
        if result is not None and detail:
            # Every model but a time SLO in its own words: a finding inventory read "0.0%" here and a
            # current_state check "0.0% / SLO 99%" (1.525).
            if result.policy_model in ("backup_rpo", "restore_drill", "finding_inventory", "current_state"):
                reading = _reading(result)
                extra = f" ({result.reason})" if result.reason and result.status != "PASSED" else ""
                lines.append(f"• {key}: {result.status} {reading}{extra}")
            else:
                lines.append(f"• {key}: {result.status} {result.actual_percent}% / SLO {result.objective_percent}%")
        else:
            lines.append(f"• {key}")
    if len(keys) > TRANSITION_DETAIL_LIMIT:
        lines.append(f"• …and {len(keys) - TRANSITION_DETAIL_LIMIT} more")
    return lines


def _result_label(result: SlaPolicyResult) -> str:
    """A per-instance label: ``POLICY @ target`` (or just the policy for aggregate/no-data)."""
    if result.target_id and result.target_id != "*":
        return f"{result.policy_id} @ {result.target_id}"
    return result.policy_id


#: Data-quality verdicts meaning the collector could not produce a usable measurement. Counted
#: apart from service failures: "we cannot see this server" and "this server is breaching its
#: objective" need different people to do different things.
UNMEASURABLE_QUALITY = ("NO_DATA", "COLLECTION_FAILED", "STALE", "INSUFFICIENT_DATA")


def render_html(summary: SlaValidationSummary, *, recent_runs: list[dict],
                previous_state: dict[str, str] | None = None, history_limit: int = 0,
                report_dir: Path | None = None,
                policies: list[SlaPolicy] | None = None,
                store: SlaStore | None = None,
                runtime_dir: Path | str | None = None,
                data_dir: Path | str | None = None,
                calendar_month_html: str | None = None,
                tiers: Any = None,
                inventory: list[dict] | None = None) -> str:
    """The SLA page, read by system first (ORD 552, 2026-12-21).

    ``inventory`` is ``db_instances.json``'s records (``data_sources.load_db_instances``): each
    instance's ``system`` and ``db_type`` are read from its record. ``None`` reads none - every
    instance is then *Not in the inventory*, which is what the page says.
    """
    generated_at = format_display()
    # An SLA belongs to a service, and a service is several machines: the page reads the estate,
    # then each system (the instance record's `system`), then each instance. Until 2026-12-21 the
    # only grouping was the engine, which put one application cluster under three headings, and every
    # instance with a finding was open - on this estate all 54, a page 49,512 px tall.
    records = _records_by_server(inventory)
    instances = _instances(summary, records)
    groups = _system_groups(instances, records)
    history = "\n".join(_html_history_row(run) for run in recent_runs) or (
        '<tr><td colspan="6" class="muted">No stored runs.</td></tr>'
    )
    banner_emoji, banner_class = STATUS_DISPLAY.get(summary.status, ("", "nodata"))
    checks = len(summary.results)
    serving_bad = sum(1 for result in summary.results if result.current_status == "BAD")
    quality_bad = sum(1 for result in summary.results
                      if result.data_quality_status in UNMEASURABLE_QUALITY)
    burning_cnt = getattr(summary, "burning_count", 0)

    if calendar_month_html is None:
        if policies and store:
            try:
                from dbabrain.sla.months import render_calendar_month_section

                calendar_month_html = render_calendar_month_section(
                    policies,
                    store,
                    runtime_dir=runtime_dir,
                    window_end=summary.window_end,
                    data_dir=data_dir,
                    tiers=tiers,
                )
            except Exception as exc:  # noqa: BLE001 - the month table must not cost the whole page.
                # The page is the answer to "is the estate meeting its objectives"; a month
                # table that cannot be read (an archive scan that failed, an unwritable cache) says
                # so in its own place rather than taking every other section down with it.
                calendar_month_html = ('<section><div class="sec-head"><h2>Availability by calendar '
                                       'month</h2></div><p class="muted">Not available this run: '
                                       f'{html.escape(type(exc).__name__)}: {html.escape(str(exc))}</p></section>')
        else:
            calendar_month_html = ""

    return page_kit.inline(_PAGE_TEMPLATE.format(
        banner_css=page_banner.CSS,
        page_css=page_style.CSS,
        page_banner=page_banner.render(alert=lockdown_store.page_notice(), console=data_sources.console_href(),
            title="SLA / SLO compliance", snapshot_at=generated_at, here="sla.html",
            links=None if report_dir is None else page_banner.siblings_present(
                lambda name: name == "sla.html" or (report_dir / name).exists())),
        generated_at=html.escape(generated_at),
        status=html.escape(summary.status),
        banner_class=_PAGE_CLASS.get(banner_class, "idle"),
        banner_emoji=banner_emoji,
        window_end=html.escape(summary.window_end),
        scope_line=html.escape(_scope_line(instances, checks, summary.passed_count)),
        passed=summary.passed_count,
        at_risk=summary.at_risk_count,
        failed=summary.failed_count,
        burning=burning_cnt,
        serving_bad=serving_bad,
        serving_bad_class=page_style.kpi_class(serving_bad, "alert"),
        failed_class=page_style.kpi_class(summary.failed_count, "alert"),
        burning_class=page_style.kpi_class(burning_cnt, "alert"),
        at_risk_class=page_style.kpi_class(summary.at_risk_count, "warnum"),
        quality_class=page_style.kpi_class(quality_bad, "warnum"),
        debt_objects=sum(result.affected_objects for result in summary.results
                         if result.policy_model == "finding_inventory"),
        quality_bad=quality_bad,
        headline_note=html.escape(_headline_note()),
        delta_note=html.escape(_delta_note(summary, previous_state)),
        history_note=html.escape(_history_note(recent_runs, history_limit)),
        filter_bar=_filter_bar(groups, instances),
        system_table=_system_table(groups),
        engine_table=_engine_table(instances),
        system_sections=_system_sections(groups),
        calendar_month_section=calendar_month_html,
        tiers_section=_tiers_section(tiers),
        history=history,
    ))


def _hours_text(hours: float) -> str:
    hours = float(hours)
    if hours >= 48 and hours % 24 == 0:
        return f"{int(hours // 24)} d"
    return f"{hours:g} h"


def _tiers_section(tiers: Any) -> str:
    """The service tiers and who is in each (2.1.0): the objectives a tiered check was graded against.

    Read from ``sla_policies.json`` (``tiers``, ``tier_assignments``), the file the run graded with.
    Nothing when no tier is defined: a node that grades by no tier has nothing to say here.
    """
    defined = getattr(tiers, "tiers", None) or {}
    if not defined:
        return ""
    assignments = getattr(tiers, "assignments", None) or {}
    rows = []
    for name, tier in defined.items():
        members = sorted(server for server, tier_name in assignments.items() if tier_name == name)
        availability = ("report only" if tier.availability_objective_percent is None
                        else f"{tier.availability_objective_percent:g}%")
        names = ", ".join(html.escape(server) for server in members) or '<span class="muted">none assigned</span>'
        rows.append(
            "<tr>"
            f"<td><b>{html.escape(name)}</b></td><td>{html.escape(tier.display_name)}</td>"
            f'<td class="num-cell">{availability}</td>'
            f'<td class="num-cell">{tier.rpo_objective_minutes:g} min</td>'
            f'<td class="num-cell">{_hours_text(tier.rto_objective_seconds / 3600)}</td>'
            f'<td class="num-cell">{_hours_text(tier.restore_drill_max_age_hours)}</td>'
            f"<td>{html.escape(tier.burn_rate_alerts)}</td>"
            f'<td class="num-cell">{len(members)}</td>'
            f'<td class="prose">{names}</td>'
            "</tr>")
    # Folded (2026-12-21): reference, read when a tier is in question - not on the way to a finding.
    return ('<section><details class="fold ref"><summary><h2>Service tiers</h2>'
            f'<span class="hint">{len(defined)} tier{"s" if len(defined) != 1 else ""}, '
            f'{len(assignments)} instance{"s" if len(assignments) != 1 else ""} assigned</span></summary>'
            '<p class="hint">The objectives a tiered check is graded against, from sla_policies.json. An '
            'instance in no tier is measured and shown, not judged. The RPO objective is stated here; backups are '
            'graded against backup_policy.json.</p>'
            '<div class="tbl-scroll"><table><thead><tr><th>Tier</th><th>Name</th>'
            '<th class="num-cell">Availability</th><th class="num-cell">RPO objective</th>'
            '<th class="num-cell">RTO objective</th><th class="num-cell">Drill at least every</th>'
            '<th>Burn alerts</th><th class="num-cell">Instances</th><th>Assigned</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div></details></section>')


def _headline_note() -> str:
    """Say what the headline numbers mean, because they answer four different questions.

    "Failed" alone conflated a service that is down, a service that breached its objective some
    time in the last seven days, a maintenance backlog, and a target nobody could log into. All
    four were one red number, and an operator cannot act on that.
    """
    return (
        "Bad right now = the newest collection is failing; this is the one to act on. "
        "Window breach = the rolling objective is missed, and the service may already have "
        "recovered. Objects in backlog = operational debt, work to schedule rather than an "
        "incident. Cannot measure = the collector produced no reading, which is a monitoring "
        "fault rather than a service fault."
    )


def _delta_note(summary: SlaValidationSummary, previous_state: dict[str, str] | None) -> str:
    """How this run differs from the previous one.

    A page that shows only a level leaves the reader to remember what it said an hour ago. This
    uses the same comparison that drives the Telegram routing, so the page and the alert cannot
    disagree about what changed.
    """
    if previous_state is None:
        return "No previous run stored, so this page shows no change figures yet."
    from dbabrain.lib.state_transition import diff_states

    current = {state_key(result.policy_id, result.target_id): result.status for result in summary.results}
    diff = diff_states(previous_state, current, severity_order=("FAILED", "BURNING", "AT_RISK", "NO_DATA", "NOT_CONFIGURED", "PASSED", "REPORTED"),
                       healthy=("PASSED", "REPORTED"))
    counts = diff.counts
    text = (f"Since the previous run: {counts['new_failed']} newly failing, "
            f"{counts['recovered']} recovered, {counts['worsened']} worse, "
            f"{counts['improved']} better, {counts['unchanged']} unchanged.")
    if counts["vanished"]:
        # Never folded into "recovered": these stopped being evaluated, which is a monitoring
        # change and not a fix.
        text += f" {counts['vanished']} are no longer evaluated (policy or target removed)."
    return text


def _history_note(recent_runs: list[dict], history_limit: int) -> str:
    """State the range the table covers.

    It shows the newest 15 runs and said so nowhere, so on an hourly schedule a reader was looking
    at roughly the last 15 hours while reasonably assuming it was the whole history.
    """
    if not recent_runs:
        return "No runs stored yet."
    newest = str(recent_runs[0].get("finished_at") or recent_runs[0].get("started_at") or "")
    oldest = str(recent_runs[-1].get("finished_at") or recent_runs[-1].get("started_at") or "")
    capped = " (capped)" if history_limit and len(recent_runs) >= history_limit else ""
    return (f"Showing the newest {len(recent_runs)} runs{capped}, {oldest} to {newest}. "
            f"The store keeps them all.")


def publish_html(summary: SlaValidationSummary, *, recent_runs: list[dict], out_dir: str | Path,
                 previous_state: dict[str, str] | None = None, history_limit: int = 0,
                 policies: list[SlaPolicy] | None = None,
                 store: SlaStore | None = None,
                 runtime_dir: Path | str | None = None,
                 data_dir: Path | str | None = None,
                 calendar_month_html: str | None = None,
                 tiers: Any = None,
                 inventory: list[dict] | None = None) -> Path:
    """Write the stable ``sla.html`` (served at /report_dba/sla.html) plus a dated archive
    copy, refresh the ``index.html`` landing hub, and return the stable page path."""
    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    page = render_html(summary, recent_runs=recent_runs, previous_state=previous_state,
                       history_limit=history_limit, report_dir=directory,
                       policies=policies, store=store, runtime_dir=runtime_dir,
                       data_dir=data_dir, calendar_month_html=calendar_month_html, tiers=tiers,
                       inventory=inventory)
    stable_path = directory / "sla.html"
    atomic_write_text(stable_path, page)
    # One archive per DAY, overwritten, via the shared helper — not one per run. Stamping every
    # hourly run left 696 files and 422 MB in the serving directory over four weeks, growing
    # without bound: an archive nobody prunes eventually costs more than the history is worth.
    # archive_daily also keeps the naming identical to the other published reports.
    from dbabrain.lib.report_archive import archive_daily

    # The archive groups by day, so the stamp has to be on the same clock as every other
    # archived report - this one was UTC while all the rest were the host's.
    archive_daily([stable_path], stamp=file_stamp())
    publish_index(summary, out_dir=directory, changed=_delta_note(summary, previous_state))
    return stable_path


def publish_index(summary: SlaValidationSummary | None, *, out_dir: str | Path, changed: str = "") -> Path:
    """Write/refresh ``index.html`` — the landing hub for /report_dba/ that links to every report. ``changed``: what the SLA
    page says moved since the run before. Idempotent; safe to call on every publish."""
    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    index_path = directory / "index.html"
    atomic_write_text(index_path, render_index_html(summary, directory=directory, changed=changed))
    return index_path


#: The cards beside the SLA's and the inventory's: a page's file, its mark, its title and what it answers.
_REPORT_CARDS = (
    ("backup.html", "💾", "Backups", "what backs each database up, and whether that is within backup_policy.json"),
    ("restore.html", "⏪", "Restores", "what each instance can be restored to, and the drills that prove it"),
    ("server-metrics.html", "📈", "Server metrics", "one server at a time: its verdict, its problems, its charts"),
    ("index-usage.html", "📇", "Index usage", "which indexes are used, disabled, fragmented or never read"),
)


def _state_note(directory: Path, name: str) -> str:
    """What the published page ``name`` says of itself (``page_banner.page_state``), as its card prints it; the inventory's
    newest dated file answers for its stable name, which the web host serves."""
    path = directory / name
    if not path.exists() and name == "database-inventory.html":
        path = max(directory.glob("*_database-inventory-report.html"), default=path)
    if not path.exists():
        return ""
    level, said, moment = page_banner.page_state(_sealed.read_text_opened(path))
    if not said:
        return ""
    css = {"CRITICAL": "bad", "WARNING": "warn", "OK": "ok"}.get(level, "nodata")
    badge = f'<span class="badge {css}">{html.escape(level)}</span> ' if level else ""
    return f'{badge}{html.escape(said)}<span class="muted"> · {html.escape(moment)}</span><br>'


def render_index_html(summary: SlaValidationSummary | None, *, directory: Path, changed: str = "") -> str:
    generated_at = format_display()
    if summary is not None:
        emoji, css = STATUS_DISPLAY.get(summary.status, ("", "nodata"))
        burn_part = f" / {summary.burning_count} burning" if getattr(summary, "burning_count", 0) else ""
        sla_status = (
            f'<span class="badge {css}">{emoji} {html.escape(summary.status)}</span> '
            f"· {summary.passed_count} passed / {summary.at_risk_count} at risk{burn_part} / "
            f"{summary.failed_count} failed / {summary.no_data_count} no-data"
            # The status is red on most days; what moved is what a reader comes back for (2.7.0.54, X-2).
            + (f"<br>{html.escape(changed)}" if changed else "")
        )
    else:
        sla_status = '<span class="muted">not evaluated yet</span>'
    inventory_available = bool(list(directory.glob("*_database-inventory-report.html"))) or (directory / "database-inventory.html").exists()
    inventory_card = _index_card(
        href="database-inventory.html",
        emoji="🗄️",
        title="Database inventory report",
        # Naming the command and what it waits for, because "not generated yet" reads as "wait and
        # it will appear" and on a fresh install it will not until something is monitored. The
        # command ships active since 2026-09-11 (it shipped inactive before, and this card was a
        # standing promise on a node where the page had 404'd since install); with no instance
        # registered it reports NOT_CONFIGURED and publishes nothing, which is correct and is
        # exactly what this card has to say. The same run writes `server-metrics.html` and the
        # `index-usage_*` pages, so all three are missing together and for this one reason.
        note=(_state_note(directory, "database-inventory.html") + "servers, storage, health triage · supports ?date="
              if inventory_available else
              "not generated yet — produced hourly by "
              "<code>reports inventory-workflow --beauty 1</code> once an instance is registered "
              "in <code>data/db_instances.json</code>"),
        disabled=not inventory_available,
    )
    sla_card = _index_card(href="sla.html", emoji="📊", title="SLA / SLO compliance", note=sla_status, disabled=False)
    # Every report has its card and says its own state on it; until 2.7.0.54 there were two, and nothing here spoke of a backup.
    report_cards = "\n  ".join(
        _index_card(href=name, emoji=emoji, title=title, note=_state_note(directory, name) + html.escape(what), disabled=False)
        for name, emoji, title, what in _REPORT_CARDS if (directory / name).exists())
    return page_kit.inline(_INDEX_TEMPLATE.format(
        banner_css=page_banner.CSS,
        page_banner=page_banner.render(alert=lockdown_store.page_notice(), console=data_sources.console_href(),
            title="Reports", snapshot_at=generated_at, here="index.html",
            links=page_banner.siblings_present(lambda name: (directory / name).exists())),
        generated_at=html.escape(generated_at),
        sla_card=sla_card, inventory_card=inventory_card, report_cards=report_cards))


def _index_card(*, href: str, emoji: str, title: str, note: str, disabled: bool) -> str:
    cls = "hub-card disabled" if disabled else "hub-card"
    inner = (
        f'<div class="hub-title">{emoji} {html.escape(title)}</div>'
        f'<div class="hub-note">{note}</div>'
    )
    if disabled:
        return f'<div class="{cls}">{inner}</div>'
    return f'<a class="{cls}" href="{html.escape(href)}">{inner}</a>'


#: Worst first. A check nobody could measure sorts above one merely at risk: "we cannot see it" is
#: the reading an operator can least afford to scroll past. BURNING ranks immediately after FAILED.
_STATUS_ORDER = {"FAILED": 0, "BURNING": 1, "NO_DATA": 2, "STALE": 2, "INSUFFICIENT_DATA": 2, "NOT_CONFIGURED": 2,
                 "AT_RISK": 3, "PASSED": 4, "REPORTED": 5}

#: The statuses that need no reading: met its objective, or a report-only tier's measurement (2.1.0).
_NOT_A_FINDING = ("PASSED", "REPORTED")

#: STATUS_DISPLAY's class, in this page's palette (the inventory page's): ok / warn / crit / idle.
_PAGE_CLASS = {"ok": "ok", "warn": "warn", "bad": "crit", "nodata": "idle"}


def _status_rank(status: str) -> int:
    return _STATUS_ORDER.get(str(status or ""), 9)


def _status_class(status: str) -> str:
    return _PAGE_CLASS.get(STATUS_DISPLAY.get(status, ("", "nodata"))[1], "idle")


def _worst_first(results) -> list[SlaPolicyResult]:
    return sorted(results, key=lambda result: (_status_rank(result.status), result.policy_id))


def _worst_status(results) -> str:
    return min((result.status for result in results), key=_status_rank, default="NO_DATA")


def _server_of(result) -> str:
    """The machine a result belongs to: the first segment of ``target_id``.

    ``target_id`` is ``<server_id>/<db_type>/<service>``, so one server contributes several
    targets and, with 27 policies, tens of rows. A single flat table put 300 rows from 19 servers
    in one list ordered by status, which is the wrong axis for the question an operator actually
    has: "what is wrong with THIS server". Grouping by the server restores that.
    """
    target = str(getattr(result, "target_id", "") or "").strip()
    if not target or target == "*":
        return ""
    return target.split("/", 1)[0]


def _engine_of(result) -> str:
    """The engine section a result belongs to - the middle segment of ``target_id``.

    ``""`` for a fleet-wide result (``*``): it names no machine, so it belongs to no engine either.
    """
    target = str(getattr(result, "target_id", "") or "").strip()
    if not target or target == "*":
        return ""
    parts = target.split("/")
    return engine_sections.section_of(parts[1] if len(parts) > 1 else "")


#: The engine key and label of the results that name no machine. Last on every list.
_FLEET_KEY, _FLEET_LABEL = "", "Fleet-wide (no single target)"


def _records_by_server(inventory: list[dict] | None) -> dict[str, dict]:
    """``db_instances.json``'s records by ``server_id``; ``{}`` when the page was given none."""
    records: dict[str, dict] = {}
    for record in inventory or ():
        if isinstance(record, dict) and str(record.get("server_id") or "").strip():
            records[str(record["server_id"]).strip()] = record
    return records


def _system_of(record: dict | None) -> str:
    """The ``system`` a record states, or ``""`` when it states none. A label, compared and printed;
    never inferred from the site, the environment or a host name (ORD 552)."""
    if not record:
        return ""
    return str(record.get("system") or "").strip()


def _instances(summary, records: dict[str, dict] | None = None) -> list[dict]:
    """One entry per instance (``server_id``): its engine, its system, its results, its verdict and counts.

    Ordered the way every section of the page reads them: by engine, then worst instance first,
    then by name - so the SQL Server instance that is failing is the first SQL Server row in the
    matrix, the first SQL Server card line and the first SQL Server detail block.

    The engine is the instance record's ``db_type`` when ``records`` holds it: a host registered
    with ``target_id`` ``<server_id>/<host name>`` read its host name as the engine and landed
    under *Other* (17 machines of one cluster, 2026-12-21). A server with no record keeps its
    ``target_id``'s middle segment - the only statement of it there is.
    """
    records = records or {}
    by_server: dict[str, list] = {}
    for result in summary.results:
        by_server.setdefault(_server_of(result), []).append(result)
    instances = []
    for server, results in by_server.items():
        record = records.get(server) if server else None
        if record is not None:
            engine = engine_sections.section_of(record.get("db_type"))
        else:
            engine = next((key for key in (_engine_of(result) for result in results) if key), "")
        if server and not engine:
            engine = "other"
        instances.append({
            "server": server,
            "engine": engine,
            "listed": record is not None,
            "system": _system_of(record),
            "results": results,
            "status": _worst_status(results),
            "failed": sum(1 for r in results if r.status == "FAILED"),
            "burning": sum(1 for r in results if r.status == "BURNING"),
            "at_risk": sum(1 for r in results if r.status == "AT_RISK"),
            "passed": sum(1 for r in results if r.status == "PASSED"),
            "no_data": sum(1 for r in results if r.status in ("NO_DATA", "STALE", "INSUFFICIENT_DATA", "NOT_CONFIGURED")),
            "bad_now": sum(1 for r in results if getattr(r, "current_status", "") == "BAD"),
            # The tier its tiered checks were graded against (2.1.0); "" when none was.
            "tier": next((str(getattr(r, "tier", "") or "") for r in results if getattr(r, "tier", "")), ""),
        })

    def rank(entry) -> tuple:
        # Fleet-wide rows last: they belong to no machine, so they answer no per-server question.
        engine_rank = engine_sections.section_rank(entry["engine"]) if entry["server"] else 99
        return (engine_rank, -entry["failed"], -entry.get("burning", 0), -entry["no_data"], -entry["at_risk"], entry["server"])

    return sorted(instances, key=rank)


def _engines(instances: list[dict]) -> list[tuple[str, str, list[dict]]]:
    """``(key, label, instances)`` per engine present, in page order, fleet-wide last."""
    groups: list[tuple[str, str, list[dict]]] = []
    for key, label in engine_sections.present_sections(
            entry["engine"] for entry in instances if entry["server"]):
        groups.append((key, label, [entry for entry in instances
                                    if entry["server"] and entry["engine"] == key]))
    fleet = [entry for entry in instances if not entry["server"]]
    if fleet:
        groups.append((_FLEET_KEY, _FLEET_LABEL, fleet))
    return groups


def _anchor(server: str) -> str:
    """The id of an instance's detail block, so a matrix row and a card line can link to it."""
    slug = "".join(ch if ch.isalnum() else "-" for ch in (server or "fleet").lower()).strip("-")
    return f"inst-{slug or 'fleet'}"


def _instance_link(entry: dict) -> str:
    name = html.escape(entry["server"]) if entry["server"] else _FLEET_LABEL
    return f'<a href="#{_anchor(entry["server"])}">{name}</a>'


def _badge(status: str, text: str | None = None) -> str:
    emoji = STATUS_DISPLAY.get(status, ("", "nodata"))[0]
    label = html.escape(text if text is not None else status)
    return f'<span class="badge b-{_status_class(status)}">{emoji} {label}</span>'


def _scope_line(instances: list[dict], checks: int, passed: int) -> str:
    machines = sum(1 for entry in instances if entry["server"])
    engines = len({entry["engine"] for entry in instances if entry["server"]})
    return (f"{machines} instance{'s' if machines != 1 else ''} on {engines} "
            f"engine{'s' if engines != 1 else ''} · {passed} of {checks} checks passed")


def _counts(members: list[dict]) -> dict:
    """The counts of a group of instances, summed from each instance's own (``_instances``)."""
    results = [result for entry in members for result in entry["results"]]
    return {
        "results": results,
        "checks": len(results),
        "status": _worst_status(results),
        "passed": sum(entry["passed"] for entry in members),
        "failed": sum(entry["failed"] for entry in members),
        "burning": sum(entry.get("burning", 0) for entry in members),
        "at_risk": sum(entry["at_risk"] for entry in members),
        "no_data": sum(entry["no_data"] for entry in members),
        "bad_now": sum(entry["bad_now"] for entry in members),
    }


def _passed_cell(counts: dict) -> str:
    """``430 of 665 (65%)``: the share with the two numbers it is made of."""
    checks = counts["checks"]
    if not checks:
        return '<span class="muted">no check</span>'
    share = round(100.0 * counts["passed"] / checks)
    return f'{counts["passed"]} of {checks} <span class="muted">({share}%)</span>'


def _count_cell(value: int, css: str) -> str:
    return f'<span class="{css}">{value}</span>' if value else '<span class="muted">0</span>'


def _engine_table(instances: list[dict]) -> str:
    """One row per engine: its verdict and its counts - the engine cards of 2026-10-02 as one table.

    Kept beside the systems because the question it answers is still asked: *is PostgreSQL fine
    while SQL Server is not*.
    """
    rows = []
    for _key, label, members in _engines(instances):
        counts = _counts(members)
        machines = sum(1 for entry in members if entry["server"])
        rows.append(
            "<tr>"
            f"<td><b>{html.escape(label)}</b></td><td>{_badge(counts['status'])}</td>"
            f'<td class="num-cell">{machines or "—"}</td>'
            f'<td class="num-cell">{_passed_cell(counts)}</td>'
            f'<td class="num-cell">{_count_cell(counts["failed"], "crit-text")}</td>'
            f'<td class="num-cell">{_count_cell(counts["at_risk"], "warn-text")}</td>'
            f'<td class="num-cell">{_count_cell(counts["no_data"], "idle-text")}</td>'
            f'<td class="num-cell">{_count_cell(counts["bad_now"], "crit-text")}</td>'
            "</tr>")
    if not rows:
        return '<p class="muted">No policy results.</p>'
    return ('<div class="tbl-scroll"><table><thead><tr><th>Engine</th><th>Verdict</th>'
            '<th class="num-cell">Instances</th><th class="num-cell">Checks passed</th>'
            '<th class="num-cell">Failed</th><th class="num-cell">At risk</th>'
            '<th class="num-cell">Cannot measure</th><th class="num-cell">Bad now</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>')


#: The groups that are not a system, in the order they follow the systems. Each is a state the
#: page says in words, never a system it made up: a record that states no ``system``, a result whose
#: server has no record at all, and the results that name no machine.
_UNSET_KEY, _UNSET_LABEL = "none", "No system set"
_UNLISTED_KEY, _UNLISTED_LABEL = "unlisted", "Not in the inventory"
_FLEET_GROUP_KEY = "fleet"
_SPECIAL_RANK = {_UNSET_KEY: 1, _UNLISTED_KEY: 2, _FLEET_GROUP_KEY: 3}


def _is_active(record: dict) -> bool:
    value = record.get("active", record.get("enabled", True))
    return value is not False


def _system_groups(instances: list[dict], records: dict[str, dict]) -> list[dict]:
    """The page's groups: one per ``system`` a record states, then *No system set*, *Not in the
    inventory* and *Fleet-wide* - each only when it has something in it.

    A named system also carries the active machines the inventory puts in it (``machines``) and
    those of them no policy graded this run (``ungraded``): a machine of a service that nothing
    grades is a gap a reader of that service has to see, and the results alone cannot show it.
    """
    buckets: dict[str, list[dict]] = {}
    for entry in instances:
        if not entry["server"]:
            key = _FLEET_GROUP_KEY
        elif not entry.get("listed"):
            key = _UNLISTED_KEY
        elif entry.get("system"):
            key = "s:" + entry["system"]
        else:
            key = _UNSET_KEY
        buckets.setdefault(key, []).append(entry)

    graded = {entry["server"] for entry in instances if entry["server"]}
    in_system: dict[str, list[str]] = {}
    for server, record in records.items():
        if not _is_active(record):
            continue
        system = _system_of(record)
        in_system.setdefault("s:" + system if system else _UNSET_KEY, []).append(server)
    for key in in_system:
        if key.startswith("s:"):
            buckets.setdefault(key, [])

    groups = []
    slugs: set[str] = set()
    for key, members in buckets.items():
        if key.startswith("s:"):
            label, kind = key[2:], "system"
        elif key == _UNSET_KEY:
            label, kind = _UNSET_LABEL, key
        elif key == _UNLISTED_KEY:
            label, kind = _UNLISTED_LABEL, key
        else:
            label, kind = _FLEET_LABEL, key
        machines = sorted(in_system.get(key, [])) if kind in ("system", _UNSET_KEY) else []
        slug = "sys-" + ("".join(ch if ch.isalnum() else "-" for ch in label.lower()).strip("-") or "x")
        while slug in slugs:
            slug += "-"
        slugs.add(slug)
        counts = _counts(members)
        groups.append({
            "key": key, "label": label, "kind": kind, "anchor": slug,
            "members": members, "counts": counts, "machines": machines,
            "ungraded": [server for server in machines if server not in graded] if kind == "system" else [],
        })

    def rank(group) -> tuple:
        counts = group["counts"]
        return (_SPECIAL_RANK.get(group["key"], 0),
                _status_rank(counts["status"]) if counts["checks"] else 8,
                -counts["failed"], -counts["bad_now"], -counts["no_data"], group["label"].lower())

    return sorted(groups, key=rank)


def _engine_labels(members: list[dict]) -> str:
    keys = [key for key, _label in engine_sections.present_sections(entry["engine"] for entry in members
                                                                    if entry["server"])]
    return ", ".join(engine_sections.section_label(key) for key in keys)


def _tier_labels(members: list[dict]) -> str:
    return ", ".join(sorted({entry["tier"] for entry in members if entry.get("tier")}))


def _machines_cell(group: dict) -> str:
    graded = sum(1 for entry in group["members"] if entry["server"])
    if group["kind"] not in ("system", _UNSET_KEY):
        return f"{graded}" if graded else "—"
    return f'{graded} <span class="muted">of {len(group["machines"])}</span>'


def _system_table(groups: list[dict]) -> str:
    """One row per system, worst first: the answer to "which service is not meeting its objectives"."""
    if not groups:
        return '<p class="muted">No policy results.</p>'
    rows = []
    for group in groups:
        counts = group["counts"]
        verdict = _badge(counts["status"]) if counts["checks"] else '<span class="muted">no check</span>'
        name = html.escape(group["label"])
        name = f"<b>{name}</b>" if group["kind"] == "system" else f"<i>{name}</i>"
        rows.append(
            f'<tr data-system="{html.escape(group["key"], quote=True)}">'
            f'<td><a href="#{group["anchor"]}">{name}</a></td><td>{verdict}</td>'
            f'<td class="num-cell">{_machines_cell(group)}</td>'
            f'<td class="num-cell">{_passed_cell(counts)}</td>'
            f'<td class="num-cell">{_count_cell(counts["failed"], "crit-text")}</td>'
            f'<td class="num-cell">{_count_cell(counts["burning"], "crit-text")}</td>'
            f'<td class="num-cell">{_count_cell(counts["at_risk"], "warn-text")}</td>'
            f'<td class="num-cell">{_count_cell(counts["no_data"], "idle-text")}</td>'
            f'<td class="num-cell">{_count_cell(counts["bad_now"], "crit-text")}</td>'
            f"<td class=\"wrap\">{html.escape(_engine_labels(group['members'])) or '—'}</td>"
            f"<td class=\"wrap\">{html.escape(_tier_labels(group['members'])) or '—'}</td>"
            "</tr>")
    return ('<div class="tbl-scroll"><table id="by-system"><thead><tr><th>System</th><th>Verdict</th>'
            '<th class="num-cell" title="instances with a result this run, of the active machines the inventory '
            'puts in the system">Instances graded</th><th class="num-cell">Checks passed</th>'
            '<th class="num-cell">Failed</th><th class="num-cell">Burning</th><th class="num-cell">At risk</th>'
            '<th class="num-cell">Cannot measure</th><th class="num-cell">Bad now</th><th>Engines</th>'
            f'<th>Tiers</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>')


#: The SLI areas the matrix has a column for, in reading order. A result's ``domain`` (or its
#: ``category`` when it has none) picks the column; the same groups the page's old per-question
#: headings used, so a check does not move area because the layout changed.
_AREAS: tuple[tuple[str, str, frozenset[str]], ...] = (
    ("availability", "Availability", frozenset({"availability"})),
    ("recovery", "Backup &amp; recovery", frozenset({"backup", "recoverability", "data_protection"})),
    ("replication", "Replication / HA", frozenset({"replication", "ha"})),
    ("performance", "Performance", frozenset({"performance"})),
    ("capacity", "Capacity", frozenset({"capacity"})),
    ("integrity", "Integrity &amp; operations", frozenset({"integrity", "operational_health", "jobs"})),
    ("monitoring", "Monitoring", frozenset({"monitoring"})),
)


def _area_of(result) -> str:
    domain = str(getattr(result, "domain", "") or getattr(result, "category", "") or "").lower()
    return next((key for key, _label, domains in _AREAS if domain in domains), "other")


def _area_columns(summary) -> list[tuple[str, str]]:
    """The areas at least one result falls in. A column of dashes says nothing."""
    present = {_area_of(result) for result in summary.results}
    columns = [(key, label) for key, label, _domains in _AREAS if key in present]
    if "other" in present:
        columns.append(("other", "Other"))
    return columns


def _reading(result) -> str:
    """The shortest honest reading of one result, for a matrix cell."""
    # Nothing measured is said first, whatever the model: a current_state check with no data read
    # "ok" here (D2).
    if getattr(result, "no_data", False) or (result.policy_model == "current_state" and result.actual_value is None):
        return "no data"
    if result.policy_model == "finding_inventory":
        return f"{result.affected_objects} obj"
    if result.policy_model == "current_state":
        return "ok" if result.actual_value else "not ok"
    if result.policy_model in ("backup_rpo", "restore_drill"):
        count = int(result.actual_value) if result.actual_value is not None else 0
        word = "breach" if count == 1 else "breaches"
        return f"{count} {word}"
    if _status_rank(result.status) == 1:
        return "no data"
    value = result.actual_value if result.actual_value is not None else result.actual_percent
    return _number_with_unit(value, result.unit)


def _cell_title(result) -> str:
    objective = (result.objective_value if result.objective_value is not None
                 else result.objective_percent)
    tier = str(getattr(result, "tier", "") or "")
    objective_text = ("report only" if result.status == "REPORTED"
                      else f"{result.comparison_operator} {objective}")
    return html.escape(
        f"{result.policy_id}: {result.status} · measured {_reading(result)} · objective "
        f"{objective_text}{f' ({tier})' if tier else ''} · now {getattr(result, 'current_status', '') or '-'}"
        f" · data {result.data_quality_status}"
        + (f" · point-in-time reach {result.recovery_reach}" if getattr(result, "recovery_reach", "") else "")
        + (f" · not counted: {result.not_counted}" if getattr(result, "not_counted", "") else ""),
        quote=True)


def _filter_attrs(entry: dict) -> str:
    """What the filter bar reads off an instance's row or block: its name, engine, and whether it
    passes and has anything bad right now."""
    passing = "1" if entry["status"] in _NOT_A_FINDING else "0"
    return (f' data-inst="{html.escape(entry["server"] or "fleet", quote=True)}"'
            f' data-engine="{html.escape(entry["engine"] or "", quote=True)}"'
            f' data-passing="{passing}" data-badnow="{1 if entry["bad_now"] else 0}"')


def _group_matrix(members: list[dict]) -> str:
    """A system's instances against the SLI areas its checks fall in; the worst result fills a cell.

    One row per instance, worst first, the engine a column of its own: a system is several
    engines (an application cluster is a SQL Server and a dozen hosts), so grouping its rows by engine again
    would split it a second time.
    """
    graded = [entry for entry in members if entry["results"]]
    if not graded:
        return ""
    present = {_area_of(result) for entry in graded for result in entry["results"]}
    columns = [(key, label) for key, label, _domains in _AREAS if key in present]
    if "other" in present:
        columns.append(("other", "Other"))
    head = ("<thead><tr><th>Instance</th><th>Engine</th><th>Tier</th><th>Verdict</th>"
            + "".join(f'<th class="center">{label}</th>' for _key, label in columns)
            + '<th class="center">Bad now</th></tr></thead>')
    body = []
    for entry in sorted(graded, key=lambda e: (_status_rank(e["status"]), -e["failed"], -e["bad_now"],
                                               -e["no_data"], e["server"])):
        cells = []
        for area, _label in columns:
            results = _worst_first(r for r in entry["results"] if _area_of(r) == area)
            if not results:
                cells.append('<td class="center na">—</td>')
                continue
            worst = results[0]
            extra = f'<span class="more">+{len(results) - 1}</span>' if len(results) > 1 else ""
            cells.append(f'<td class="center"><span class="cell b-{_status_class(worst.status)}" '
                         f'title="{_cell_title(worst)}">{_reading(worst)}</span>{extra}</td>')
        now = (f'<span class="now crit">{entry["bad_now"]}</span>' if entry["bad_now"]
               else '<span class="muted">0</span>')
        tier = html.escape(entry.get("tier") or "") or '<span class="muted">—</span>'
        engine = engine_sections.section_label(entry["engine"]) if entry["server"] else "—"
        body.append(f'<tr{_filter_attrs(entry)}><td class="srv">{_instance_link(entry)}</td>'
                    f"<td>{html.escape(engine)}</td><td>{tier}</td>"
                    f"<td>{_badge(entry['status'])}</td>{''.join(cells)}"
                    f'<td class="center">{now}</td></tr>')
    return f'<div class="tbl-scroll"><table class="matrix">{head}<tbody>{"".join(body)}</tbody></table></div>'


def _attention_table(instances: list[dict]) -> str:
    """Every check of these instances that did not pass, worst first, bad right now first."""
    rows = []
    for entry in instances:
        for result in entry["results"]:
            if result.status in _NOT_A_FINDING:
                continue
            rows.append((entry, result))
    if not rows:
        return '<p class="good-line">✅ Nothing - every check passed.</p>'
    rows.sort(key=lambda pair: (_status_rank(pair[1].status),
                                0 if getattr(pair[1], "current_status", "") == "BAD" else 1,
                                engine_sections.section_rank(pair[0]["engine"]),
                                pair[0]["server"], pair[1].policy_id))
    body = []
    for entry, result in rows:
        engine = (engine_sections.section_label(entry["engine"]) if entry["server"]
                  else "Fleet-wide")
        reason = str(getattr(result, "reason", "") or "")
        # How far back a restore reaches beside how old the newest backup is (1.233).
        reach = str(getattr(result, "recovery_reach", "") or "")
        if reach:
            reason = f"{reason} Point-in-time reach: {reach}." if reason else f"Point-in-time reach: {reach}."
        # The system databases a "user"-scoped policy measured and did not count, on a line of
        # their own (1.525): left out of the count, never out of sight.
        not_counted = str(getattr(result, "not_counted", "") or "")
        if not_counted:
            reason = f"{reason} Not counted: {not_counted}." if reason else f"Not counted: {not_counted}."
        bad_now = 1 if getattr(result, "current_status", "") == "BAD" else 0
        body.append(
            f'<tr data-inst="{html.escape(entry["server"] or "fleet", quote=True)}"'
            f' data-engine="{html.escape(entry["engine"] or "", quote=True)}" data-passing="0"'
            f' data-badnow="{bad_now}">'
            f"<td>{_status_cell(result)}</td>"
            f"<td>{html.escape(engine)}</td>"
            f'<td class="srv">{_instance_link(entry)}</td>'
            f"<td>{html.escape(result.policy_id)}{_burn_rates_html(result)}</td>"
            f"<td>{_now_cell(result)}</td>"
            f'<td class="num-cell">{_actual_cell(result)}</td>'
            f'<td class="num-cell">{_objective_text(result)}</td>'
            f"<td>{html.escape(result.data_quality_status)}</td>"
            f'<td class="prose">{html.escape(reason)}</td>'
            "</tr>"
        )
    return ('<div class="tbl-scroll"><table><thead><tr><th>Status</th><th>Engine</th><th>Instance</th>'
            "<th>Check</th><th>Now</th><th>Measured</th><th>Objective</th><th>Data</th><th>Why</th>"
            f'</tr></thead><tbody>{"".join(body)}</tbody></table></div>')


def _detail_blocks(members: list[dict]) -> str:
    """Each instance's every check, one folded block per instance, worst instance first.

    Closed, all of them (2026-12-21): the rule was "open when anything did not pass", and on an
    estate where every instance has one finding it opened all 54 and hid nothing. A click on the
    instance anywhere on the page opens its block.
    """
    output = []
    for entry in members:
        title = html.escape(entry["server"]) if entry["server"] else _FLEET_LABEL
        counts = (f'{entry["failed"]} failed &middot; {entry["at_risk"]} at risk &middot; '
                  f'{entry["passed"]} passed &middot; {len(entry["results"])} checks')
        rows = "\n".join(_html_policy_row(result) for result in _worst_first(entry["results"]))
        output.append(
            f'<details class="inst" id="{_anchor(entry["server"])}"{_filter_attrs(entry)}>'
            f'<summary><span class="dot {_status_class(entry["status"])}"></span>'
            f'<span class="iname">{title}</span>{_badge(entry["status"])}'
            + (f'<span class="badge b-idle">{html.escape(entry["tier"])}</span>' if entry.get("tier") else "")
            + f'<span class="icount">{counts}</span></summary>'
            '<div class="tbl-scroll"><table><thead><tr>'
            "<th>Status</th><th>Check</th><th>Target</th><th>Area</th><th>Now</th><th>Measured</th>"
            "<th>Objective</th><th>Budget left</th><th>Good / total</th><th>Coverage / data</th>"
            f"</tr></thead><tbody>{rows}</tbody></table></div></details>"
        )
    return "".join(output)


def _server_sections(summary, *, instances: list[dict] | None = None) -> str:
    """Every instance's checks, one block per server, grouped under its engine."""
    instances = _instances(summary) if instances is None else instances
    output: list[str] = []
    for key, label, members in _engines(instances):
        if key != _FLEET_KEY:
            output.append(f'<h3 class="eng-head">{html.escape(label)}'
                          f'<span class="gcount">{len(members)}</span></h3>')
        output.append(_detail_blocks(members))
    return "".join(output) or '<p class="muted">No policy results.</p>'


def _group_hint(group: dict) -> str:
    if group["kind"] == _UNSET_KEY:
        return ("These instances' records in db_instances.json state no <code>system</code>. Set it on each "
                "machine of a service to read them as one.")
    if group["kind"] == _UNLISTED_KEY:
        return ("These results name a server that has no record in db_instances.json, so no system can be "
                "read for it.")
    if group["kind"] == _FLEET_GROUP_KEY:
        return "Results that name no single machine (a fleet-wide policy)."
    return ""


def _system_sections(groups: list[dict]) -> str:
    """One section per group: its counts, its machines nothing grades, its matrix, what did not pass
    (folded), and each instance's checks (folded)."""
    output = []
    for group in groups:
        counts = group["counts"]
        members = group["members"]
        verdict = _badge(counts["status"]) if counts["checks"] else '<span class="muted">no check</span>'
        machines = sum(1 for entry in members if entry["server"])
        summary_bits = [f"{machines} instance{'s' if machines != 1 else ''} graded"]
        if group["kind"] in ("system", _UNSET_KEY):
            summary_bits.append(f"{len(group['machines'])} active in the inventory")
        summary_bits.append(f"{counts['passed']} of {counts['checks']} checks passed")
        if counts["bad_now"]:
            summary_bits.append(f'<span class="crit-text">{counts["bad_now"]} bad right now</span>')
        parts = [f'<section class="sys" id="{group["anchor"]}" data-system="{html.escape(group["key"], quote=True)}">'
                 f'<div class="sys-head"><h2>{html.escape(group["label"])}</h2>{verdict}'
                 f'<span class="hint">{" · ".join(summary_bits)}</span></div>']
        hint = _group_hint(group)
        if hint:
            parts.append(f'<p class="hint">{hint}</p>')
        if group["ungraded"]:
            names = ", ".join(html.escape(server) for server in group["ungraded"])
            parts.append(f'<p class="ungraded"><b>Graded by no SLA policy this run '
                         f'({len(group["ungraded"])}):</b> <span class="mono">{names}</span></p>')
        parts.append(_group_matrix(members))
        not_passing = [result for entry in members for result in entry["results"]
                       if result.status not in _NOT_A_FINDING]
        if members:
            on = len({entry["server"] for entry in members for r in entry["results"]
                      if r.status not in _NOT_A_FINDING})
            parts.append(f'<details class="fold attn"><summary><b>Not passing</b> '
                         f'<span class="hint">{len(not_passing)} check{"s" if len(not_passing) != 1 else ""} on '
                         f'{on} instance{"s" if on != 1 else ""}, worst first</span></summary>'
                         f"{_attention_table(members)}</details>")
            parts.append('<h3 class="eng-head">Every check, by instance</h3>' + _detail_blocks(members))
        else:
            parts.append('<p class="muted">No check graded any machine of this system this run.</p>')
        parts.append("</section>")
        output.append("".join(parts))
    return "".join(output) or '<p class="muted">No policy results.</p>'


def _filter_bar(groups: list[dict], instances: list[dict]) -> str:
    """System, engine, what to show and a name to find - read by the page's own script.

    ``?system=<name>`` in the address opens the page on one system, so a reader can be sent the
    view of their service. With no script the page shows everything, which is still all true.
    """
    systems = ['<option value="">Every system</option>'] + [
        f'<option value="{html.escape(group["key"], quote=True)}" data-name="{html.escape(group["label"], quote=True)}">'
        f'{html.escape(group["label"])}</option>' for group in groups]
    engines = ['<option value="">Every engine</option>'] + [
        f'<option value="{html.escape(key, quote=True)}">{html.escape(label)}</option>'
        for key, label in engine_sections.present_sections(entry["engine"] for entry in instances if entry["server"])]
    return ('<div class="ffilters fbar" id="filters">'
            f'<label class="ffilter">System <select id="f-system">{"".join(systems)}</select></label>'
            f'<label class="ffilter">Engine <select id="f-engine">{"".join(engines)}</select></label>'
            '<label class="ffilter">Show <select id="f-show"><option value="all">every instance and check</option>'
            '<option value="notpassing">not passing</option><option value="bad">bad right now</option></select></label>'
            '<label class="ffilter">Find instance <input id="f-find" type="search" placeholder="server_id"></label>'
            '<span class="fcount" id="f-count"></span></div>')


def _now_cell(result: SlaPolicyResult) -> str:
    """The present tense, beside the rolling window.

    Without it a historical breach reads as an active incident. On ACME-192-0-2-250,
    OS_REBOOT_PENDING was warning 07-29 through 08-02 and OK on 08-03 and 08-04: the seven-day
    figure of 28.57% was arithmetically right and the host was not pending a reboot. Someone
    paged by that number goes looking for a problem that no longer exists.
    """
    if result.current_status == "OK":
        return '<span class="badge b-ok">OK now</span>' + _read_ago(result)
    if result.current_status == "BAD":
        return '<span class="badge b-crit">bad now</span>' + _read_ago(result)
    return '<span class="muted">—</span>'


def _actual_cell(result: SlaPolicyResult) -> str:
    """What this policy measured, in the terms its model actually means.

    The same column used to print a percentage for everything, so a maintenance backlog of 1,631
    objects appeared as "4.09 percentage" — a number that looks like availability and is not. Each
    model gets the reading that answers its own question.
    """
    if getattr(result, "no_data", False) or (result.policy_model == "current_state" and result.actual_value is None):
        return "no data"
    if result.policy_model == "finding_inventory":
        return f"{result.affected_objects} objects affected"
    if result.policy_model == "current_state":
        verdict = "compliant" if result.actual_value else "not compliant"
        if result.affected_objects and not result.actual_value:
            return f"{html.escape(verdict)} ({result.affected_objects} affected)"
        return html.escape(verdict)
    if result.policy_model in ("backup_rpo", "restore_drill"):
        count = int(result.actual_value) if result.actual_value is not None else 0
        word = "breach" if count == 1 else "breaches"
        return f"{count} {word}"
    value = result.actual_value if result.actual_value is not None else result.actual_percent
    return _number_with_unit(value, result.unit)


def _number_with_unit(value, unit) -> str:
    """``94.87 %`` rather than ``94.87327188940093 percentage``: two decimals say all there is."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return f"{html.escape(str(value))} {html.escape(str(unit or ''))}".strip()
    text = f"{number:.2f}".rstrip("0").rstrip(".")
    if str(unit or "").lower() in ("percentage", "percent", "%"):
        return f"{text}%"
    return f"{text} {html.escape(str(unit or ''))}".strip()


def _target_cell(result) -> str:
    """The target inside its instance's block: ``db_type/service``, the server being the heading."""
    target = str(result.target_id or "")
    if not target or target == "*":
        return "(no data)"
    return html.escape(target.split("/", 1)[1] if "/" in target else target)


def _burn_rates_html(result: SlaPolicyResult) -> str:
    parts: list[str] = []
    burn_alert = getattr(result, "burn_alert", "")
    if burn_alert:
        badge_cls = "b-crit" if burn_alert == "page" else "b-warn"
        parts.append(f'<span class="badge {badge_cls}">🔥 {html.escape(burn_alert)}</span>')
    burn_rates = getattr(result, "burn_rates", None)
    if burn_rates:
        rate_strs = [f"{w} {val:.1f}x" if val is not None else f"{w} &mdash;" for w, val in burn_rates.items()]
        parts.append(f'<span class="muted" style="font-size:11px;">{" &middot; ".join(rate_strs)}</span>')
    if not parts:
        return ""
    return '<div class="burn-rates">' + " ".join(parts) + "</div>"


def _good_total(result) -> str:
    """``0/5 databases``, ``591/598 samples``: the two numbers with what they count (1.525)."""
    unit = str(getattr(result, "count_unit", "") or "")
    return f"{result.good_count}/{result.total_count}" + (f" {html.escape(unit)}" if unit else "")


def _status_cell(result) -> str:
    """The verdict, and beside a PASSED whose data is not whole, what is wrong with the data.

    PASSED over 92.8 % coverage with failed collections read as a clean pass; the Data column said
    otherwise two columns away (1.525)."""
    badge = _badge(result.status)
    quality = str(getattr(result, "data_quality_status", "") or "OK")
    if result.status == "PASSED" and quality != "OK":
        coverage = getattr(result, "coverage_percent", None)
        note = quality + (f", coverage {coverage}%" if coverage is not None else "")
        return f'{badge}<div class="muted" style="font-size:11px;">data {html.escape(note)}</div>'
    return badge


def _read_ago(result) -> str:
    """How long ago the newest cycle was read, for a policy that judges only that cycle."""
    if result.policy_model not in ("current_state", "finding_inventory"):
        return ""
    seconds = getattr(result, "data_freshness_seconds", None)
    if seconds is None or float(seconds) < 3600:
        return ""
    hours = float(seconds) / 3600
    text = f"{hours:.0f} h ago" if hours < 48 else f"{hours / 24:.0f} d ago"
    return f'<div class="muted" style="font-size:11px;">read {text}</div>'


def _objective_text(result) -> str:
    """The objective a result was judged against, and the tier it came from (2.1.0).

    ``>= 99.5 · T2`` for a unit graded by its tier; ``report only · T3`` for a report-only tier;
    ``no tier`` for a unit of a tiered policy nobody assigned - never the policy's own number, which
    did not grade it.
    """
    tier = str(getattr(result, "tier", "") or "")
    if result.status == "REPORTED":
        return f"report only · {html.escape(tier)}" if tier else "report only"
    if result.status == "NOT_CONFIGURED" and result.objective_value is None and not tier:
        return "no tier"
    objective = result.objective_value if result.objective_value is not None else result.objective_percent
    text = f"{html.escape(result.comparison_operator)} {objective}"
    return f"{text} · {html.escape(tier)}" if tier else text


def _html_policy_row(result: SlaPolicyResult) -> str:
    return (
        "<tr>"
        f"<td>{_status_cell(result)}</td>"
        f"<td>{html.escape(result.policy_id)}{_burn_rates_html(result)}</td>"
        f'<td class="srv">{_target_cell(result)}</td>'
        f"<td>{html.escape(result.category or '')}</td>"
        f"<td>{_now_cell(result)}</td>"
        f'<td class="num-cell">{_actual_cell(result)}</td>'
        f'<td class="num-cell">{_objective_text(result)}</td>'
        f'<td class="num-cell">{_number_with_unit(result.error_budget_remaining, "")}</td>'
        f'<td class="num-cell">{_good_total(result)}</td>'
        f"<td>{result.coverage_percent}% / {html.escape(result.data_quality_status)}</td>"
        "</tr>"
    )


def _html_history_row(run: dict) -> str:
    return (
        "<tr>"
        f"<td>#{run.get('sla_run_id', '')}</td>"
        f"<td>{html.escape(str(run.get('finished_at') or run.get('started_at') or ''))}</td>"
        f"<td>{_badge(str(run.get('status') or ''))}</td>"
        f'<td class="num-cell">{run.get("passed_count", 0)}</td>'
        f'<td class="num-cell">{run.get("at_risk_count", 0)}</td>'
        f'<td class="num-cell">{run.get("failed_count", 0)}/{run.get("no_data_count", 0)}</td>'
        "</tr>"
    )


#: The page. Light, and in the inventory page's palette and parts - masthead, KPI strip, section
#: heads, bordered tables, badges - so the reports read as one product. Read by system since
#: 2026-12-21 (ORD 552): the estate, each system, each instance; the filters are the backup page's.
_PAGE_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DBA Brain · SLA / SLO compliance</title>
<style>
{page_css}
  /* Cards, tables, badges and selects are Tabler's (lib.page_kit.ALIASES); these are the page's layout and its state edges. */
  .fbar {{ display:flex; flex-wrap:wrap; align-items:center; gap:6px 4px;
          margin:14px 0 6px; padding:8px 12px; background:var(--surface-2); border:1px solid var(--line); border-radius:6px; }}
  .ffilter {{ font-size:12px; color:var(--muted); margin-right:12px; display:inline-flex; align-items:center; gap:6px; }}
  .ffilter input {{ font:inherit; font-size:12px; padding:3px 8px; border:1px solid var(--line); border-radius:4px; width:14em; }}
  .fcount {{ font-size:12px; color:var(--muted); margin-left:auto; }}
  .crit-text {{ color:var(--crit); font-weight:600; }} .warn-text {{ color:var(--warn); font-weight:600; }}
  .idle-text {{ color:var(--muted); font-weight:600; }}
  #by-system tr.picked td {{ background:var(--surface-2); }}
  #by-system td a {{ color:var(--ink); text-decoration:none; }} #by-system td a:hover {{ color:var(--link); }}
  section.sys {{ margin-top:22px; padding-top:6px; border-top:2px solid var(--line); }}
  .sys-head {{ display:flex; align-items:baseline; gap:10px; flex-wrap:wrap; margin-bottom:6px; }}
  .sys-head h2 {{ margin:0; }}
  .sys-head .hint {{ color:var(--muted); }}
  p.hint {{ color:var(--muted); margin:4px 0 8px; }}
  .ungraded {{ font-size:12.5px; margin:4px 0 8px; }}
  .mono {{ font-family:var(--mono); font-size:11.5px; }}
  details.fold {{ margin:8px 0; }}
  details.fold > summary {{ cursor:pointer; list-style:none; display:flex; align-items:baseline; gap:10px; flex-wrap:wrap; padding:9px 14px; }}
  details.fold > summary::-webkit-details-marker {{ display:none; }}
  details.fold > summary::before {{ content:"\\25b8"; color:var(--faint); }}
  details.fold[open] > summary::before {{ content:"\\25be"; }}
  details.fold > summary h2 {{ margin:0; }}
  details.fold > .tbl-scroll, details.fold > p {{ margin-left:14px; margin-right:14px; }}
  .now {{ display:inline-block; font-size:12px; font-weight:600; }}
  .now.crit {{ color:var(--crit); }} .now.ok {{ color:var(--ok); }}
  tbody td {{ white-space:nowrap; }}
  tbody td.wrap {{ white-space:normal; }}
  table.matrix thead th {{ white-space:normal; vertical-align:bottom; }}
  .gcount {{ margin-left:8px; text-transform:none; letter-spacing:0; }}
  td.srv a {{ color:var(--ink); text-decoration:none; font-weight:600; }}
  td.srv a:hover {{ color:var(--link); }}
  td.na {{ color:var(--faint); }}
  .cell {{ font-family:var(--mono); min-width:58px; text-align:center; cursor:default; }}
  .more {{ font-size:10.5px; color:var(--muted); margin-left:4px; }}
  .good-line {{ color:var(--ok); font-weight:600; margin:8px 14px; }}
  h3.eng-head {{ margin:14px 0 8px; }}
  details.inst {{ margin-bottom:6px; }}
  details.inst > summary {{ cursor:pointer; list-style:none; display:flex; align-items:center; gap:10px; flex-wrap:wrap; padding:8px 14px; }}
  details.inst > summary::-webkit-details-marker {{ display:none; }}
  details.inst > summary::before {{ content:"\\25b8"; color:var(--faint); }}
  details.inst[open] > summary::before {{ content:"\\25be"; }}
  details.inst .iname {{ font-family:var(--mono); font-weight:650; }}
  details.inst .icount {{ font-size:12px; color:var(--muted); margin-left:auto; }}
  details.inst .tbl-scroll {{ border:none; border-top:1px solid var(--line); border-radius:0; box-shadow:none; margin:0; }}
  .burn-rates {{ margin-top:4px; font-size:11px; }}
  [hidden] {{ display:none !important; }}
  @media print {{ details.inst {{ break-inside:avoid; }} .fbar {{ display:none; }} }}
{banner_css}
</style>
</head>
<body>
<header class="masthead">
  <div class="wrap">
  {page_banner}
  <h1 class="title">SLA / SLO compliance</h1>
  <p class="subtitle">Window end {window_end} · computed from collected metric results, no database connections</p>
  <div class="verdict {banner_class}">{banner_emoji} Overall: {status} <span class="scope">{scope_line}</span></div>
  <div class="kpi-strip">
    <div class="kpi {serving_bad_class}"><div class="num">{serving_bad}</div><div class="lbl">Bad right now</div></div>
    <div class="kpi {failed_class}"><div class="num">{failed}</div><div class="lbl">Window breach</div></div>
    <div class="kpi {burning_class}"><div class="num">{burning}</div><div class="lbl">Burning</div></div>
    <div class="kpi {at_risk_class}"><div class="num">{at_risk}</div><div class="lbl">At risk</div></div>
    <div class="kpi {quality_class}"><div class="num">{quality_bad}</div><div class="lbl">Cannot measure</div></div>
    <div class="kpi"><div class="num">{debt_objects}</div><div class="lbl">Objects in backlog</div></div>
    <div class="kpi good"><div class="num">{passed}</div><div class="lbl">Passed</div></div>
  </div>
  </div>
</header>
<div class="wrap">
  <div class="notes"><p>{headline_note}</p><p>{delta_note}</p></div>
  {filter_bar}

  <section>
    <div class="sec-head"><h2>By system</h2>
      <span class="hint">One row per system, worst first - the <code>system</code> each instance's record in db_instances.json states. Click a system for its instances.</span></div>
    {system_table}
  </section>
  <section>
    <div class="sec-head"><h2>By engine</h2>
      <span class="hint">The same checks counted by database engine.</span></div>
    {engine_table}
  </section>
  <div class="legend"><span><span class="badge b-ok">passed</span></span><span><span class="badge b-warn">at risk</span></span>
    <span><span class="badge b-crit">failed</span></span><span><span class="badge b-idle">no data</span> cannot measure</span><span>— the area has no check for this instance</span>
    <span>A matrix cell is the worst check in that area; hover it for the policy, the objective and the data quality.</span></div>

{system_sections}

{calendar_month_section}

{tiers_section}

  <section><details class="fold ref"><summary><h2>Recent runs</h2><span class="hint">{history_note}</span></summary>
    <div class="tbl-scroll">
    <table>
      <thead><tr><th>Run</th><th>Time</th><th>Status</th><th class="num-cell">Passed</th><th class="num-cell">At risk</th><th class="num-cell">Failed / no data</th></tr></thead>
      <tbody>
{history}
      </tbody>
    </table>
    </div>
  </details></section>
</div>
<script>
/* The filter bar (2026-12-21): which system, which engine, what to show, a name to find. Nothing is
   fetched; it hides what does not match. ?system=<name> opens the page on one system. */
(function () {{
  var fs = document.getElementById("f-system"), fe = document.getElementById("f-engine"),
      fw = document.getElementById("f-show"), ff = document.getElementById("f-find"),
      fc = document.getElementById("f-count");
  if (!fs) {{ return; }}
  function keep(el, engine, show, find) {{
    if (engine && el.getAttribute("data-engine") !== engine) {{ return false; }}
    if (find && (el.getAttribute("data-inst") || "").toLowerCase().indexOf(find) < 0) {{ return false; }}
    if (show === "notpassing" && el.getAttribute("data-passing") === "1") {{ return false; }}
    if (show === "bad" && el.getAttribute("data-badnow") !== "1") {{ return false; }}
    return true;
  }}
  function apply() {{
    var system = fs.value, engine = fe.value, show = fw.value, find = ff.value.trim().toLowerCase();
    var narrowed = engine || find || show !== "all", shownSystems = 0, shownInstances = 0;
    document.querySelectorAll("section.sys").forEach(function (sec) {{
      var on = !system || sec.getAttribute("data-system") === system, rows = 0;
      sec.querySelectorAll("[data-inst]").forEach(function (el) {{
        var ok = on && keep(el, engine, show, find);
        el.hidden = !ok;
        if (ok && el.tagName === "TR" && el.closest("table.matrix")) {{ rows += 1; }}
      }});
      sec.hidden = !on || (narrowed && rows === 0);
      if (!sec.hidden) {{ shownSystems += 1; shownInstances += rows; }}
      var attn = sec.querySelector("details.attn");
      if (attn && system) {{ attn.open = true; }}
    }});
    document.querySelectorAll("#by-system tr[data-system]").forEach(function (tr) {{
      tr.classList.toggle("picked", !!system && tr.getAttribute("data-system") === system);
    }});
    fc.textContent = (system || narrowed) ? shownSystems + " system(s), " + shownInstances + " instance(s) shown" : "";
  }}
  var wanted = new URLSearchParams(location.search).get("system");
  if (wanted) {{
    Array.prototype.forEach.call(fs.options, function (option) {{
      if (option.value === wanted || option.getAttribute("data-name") === wanted) {{ fs.value = option.value; }}
    }});
  }}
  function openHash() {{
    var id = decodeURIComponent(location.hash.slice(1)), el = id && document.getElementById(id);
    if (el && el.tagName === "DETAILS") {{ el.open = true; el.hidden = false; el.scrollIntoView(); }}
  }}
  [fs, fe, fw].forEach(function (el) {{ el.addEventListener("change", apply); }});
  ff.addEventListener("input", apply);
  window.addEventListener("hashchange", openHash);
  apply();
  openHash();
}})();
</script>
</body>
</html>
"""


_INDEX_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DBA Brain · Reports</title>
<style>
  /* Tabler draws the cards and badges (lib.page_kit.ALIASES); this is the page's layout. */
  /* The whole window like every other report page, not a centred 760px column (1.279). */
  .wrap {{ max-width: none; margin: 0; padding: 20px 24px 64px; }}
  .sub {{ color: var(--tblr-secondary); margin-bottom: 24px; }}
  /* The cards are Tabler card-links: its ".card-link + .card-link" (aliased "a.hub-card+a.hub-card")
     pushed every card after the first right; this reset must be at least as specific (1.279). */
  .hub-card {{ display: block; text-decoration: none; color: inherit; padding: 20px 22px; margin: 0 0 14px 0; }}
  .wrap a.hub-card + a.hub-card {{ margin-inline-start: 0; }}
  .hub-card.disabled {{ opacity: .55; }}
  .hub-note {{ color: var(--tblr-secondary); }}
  .muted {{ color: var(--tblr-secondary); }}
{banner_css}
</style>
</head>
<body>
<div class="wrap">
  {page_banner}
  <div class="sub">Web host landing page</div>
  {inventory_card}
  {sla_card}
  {report_cards}
</div>
</body>
</html>
"""
