"""What is true about a target **now**, shared by every page that claims to say so.

Two report pages answer "what is wrong with this server": the fleet page
(``database-inventory.html``) and the per-server page (``server-metrics.html``). They used to
answer it with different code over different rows, so they disagreed about the same server at the
same moment — one listed 17 critical lock results while the other showed blocking at zero, and a
95 ms write-latency finding existed on one page and nowhere on the other.

The disagreement had one root cause: **"current" was never defined.** Keeping the newest row per
``(server, metric_code, metric_item)`` sounds like current state and is not. When a metric's
condition clears, the collector writes a single row with ``metric_item = NULL`` ("SQL returned no
rows", see ``metrics/collector.py``). That row lands in a *different* partition from the item it
cleared, so the old CRITICAL item stayed "newest" — and therefore "current" — for the whole report
window. Blocking that ended on Tuesday was still on the page on Friday.

Current state is defined here as **the complete newest collection snapshot per
``(server, metric_code)``**, NULL-item rows included. A metric either produced items in its last
run or it did not; there is no such thing as an item surviving its own metric's next collection.
History keeps every row — timelines and charts read it — but a verdict never does.

The severity rules and the problem grouping live here for the same reason: one classifier, so the
two pages cannot drift apart again.
"""

from __future__ import annotations

import datetime
import re

from dbabrain.lib import event_policy, page_rules

# ``ERROR`` is the collector failing, ``CRITICAL`` is the collector succeeding and not liking what
# it found. Both are red on a page: a metric that cannot be read is not a healthy metric.
CRITICAL_STATUSES = {"CRITICAL", "ERROR"}
# UNKNOWN/NO_DATA are warnings, not OK — "we did not find out" is a finding.
WARNING_STATUSES = {"WARNING", "WARN", "UNKNOWN", "NO_DATA"}
SEVERITY_RANK = {"CRITICAL": 3, "WARNING": 2, "OK": 1, "UNKNOWN": 0}

#: The item name given to a row the collector wrote without one — an outright failure, or an
#: empty result. Without it those rows are invisible on the per-server page (its query dropped
#: ``metric_item IS NULL`` outright), which is how a metric that had been failing for two days
#: could still display its last successful value as the current one.
COLLECTOR_ITEM = "__collector__"

#: The action for a metric whose every finding is the collector failing. The metric's own advice
#: ("Find the top process", "Free space") answers a reading, and there was none: thirteen rows of
#: it on a host whose SSH login was refused read as a machine short of CPU and disk (0.32.0 sheet).
COLLECTOR_FAILURE_ACTION = ("Nothing was read, so this says nothing about the server: fix what the "
                            "error names - the credential or its auth type, the host's access, a "
                            "permission or the network path - and the next run fills it in.")

#: The code and the name of the one line a server's unread checks share (:func:`group_findings`). Not a metric's.
UNREAD_CODE = "CHECKS_NOT_READ"
UNREAD_LABEL = "Checks not read"
#: How much of an error one unread check quotes; the whole of it is in its own entry.
UNREAD_REASON_CHARS = 200


def is_unread(*, status: object, item: object = "", value: object = None, error_type: object = "") -> bool:
    """Does this row only say that nothing was read? The collector filed it as its own failure (``error_type``), or got
    no row where one was due (``NO_DATA``), or it names neither an item nor a value. A reading with an item or a value is
    a finding whatever its message says: a login check is about permissions, and it was read. A row that is no finding
    (``SQL returned no rows``, OK: the condition cleared) was read too."""
    if severity_of(str(status or "")) == "OK":
        return False
    if str(status or "").upper() == "NO_DATA" or str(error_type or "").upper() in event_policy.COLLECTOR_FAILURE_ERROR_TYPES:
        return True
    return str(item or COLLECTOR_ITEM) == COLLECTOR_ITEM and str(value if value is not None else "") == ""


def sums_up(item: object, names: object) -> bool:
    """Is ``item`` a row that only sums up its metric's others? ``names`` is the metric's ``report_policy.summary_items``;
    one that begins with ``*`` is an ending (``* :: dead_tuple_backlog``, a row a database)."""
    text = str(item or "")
    return any(text.endswith(name[1:]) if name.startswith("*") else text == name for name in names or ())


def severity_of(status: str) -> str:
    upper = str(status or "").upper()
    if upper in CRITICAL_STATUSES:
        return "CRITICAL"
    if upper in WARNING_STATUSES:
        return "WARNING"
    if not upper:
        return "UNKNOWN"
    return "OK"


def current_severity(*, code: str, status: str, rules: dict, value=None, item: str = "") -> str:
    """The severity both pages must show for one current row: by its value where ``rules`` (``page_rules``) grade the
    metric so - its collector logs it without judging - and by its status everywhere else."""
    metric = page_rules.judged_rule(rules, code, item)
    if metric is not None and "warning" in metric:
        return page_rules.severity_by_value(metric, value)
    return severity_of(status)


#: The note the collector appended to a message when ``metrics.metric_overrides`` remapped a status, until 2.4.0.3 -
#: the only record of what such a row graded itself before config lowered it. Rows written since hold their grade,
#: and :func:`silenced_to` says what their alert is lowered to (``lib.severity_map``).
_REMAP_NOTE = re.compile(r"severity remapped\s+([A-Z_]+)\s*->\s*([A-Z_]+)\s+by metric_overrides",
                         re.IGNORECASE)


def downgraded_from(message: str) -> str:
    """The severity a ``severity_map`` removed from this row, or ``""`` when it removed nothing.

    A remap is a decision about *alerting*, and a page that shows only its result contradicts
    itself: the CPU tile on ``ACME-192-0-2-249-HOST`` printed ``90.67%`` under its own stated
    rule ``CRITICAL >= 90%`` and coloured itself green, because the stored status was ``LOGGING``
    — the deliberate 2026-08-14 override for that host's one-second CPU sample. Nothing on the
    page said a decision had been made, so the tile read as "90.67% is fine", which is the one
    thing it did not mean.

    Returns the original severity only when it was genuinely *lowered*. A remap that raises a
    status (``WARNING -> CRITICAL``) already shows in the colour and needs no marker.
    """
    match = _REMAP_NOTE.search(str(message or ""))
    if not match:
        return ""
    was, now = severity_of(match.group(1)), severity_of(match.group(2))
    return was if SEVERITY_RANK.get(was, 0) > SEVERITY_RANK.get(now, 0) else ""


def silenced_to(grade: object, alert: object) -> str:
    """The severity a row's alert is lowered to, when a ``severity_map`` tells it below its grade (2.4.0.3), or ``""``.

    The mirror of :func:`downgraded_from` for rows written since 2.4.0.3: their status is the grade, and the page marks
    them *silenced* with the level the map tells them at - read from today's map, so lifting it shows at the next page
    build. A map that raises a row needs no mark: the alert already says more than the grade."""
    was, told = severity_of(str(grade or "")), severity_of(str(alert or ""))
    # Said in the map's own word (LOGGING, not OK): it is what the alert is told at.
    return str(alert or "").strip().upper() if SEVERITY_RANK.get(told, 0) < SEVERITY_RANK.get(was, 0) else ""


# `to_number` lived here until 2026-08-16 and was called by nothing — one of three identical
# copies of "a float, or None when it is not one" inside `lib`. The one that survived is
# `lib.coerce.as_float`, which says in one place why the fallback is None and not zero.


# --------------------------------------------------------------------------- #
# Current snapshot
# --------------------------------------------------------------------------- #
def snapshot_at(rows, *, code_key: str = "metric_code", time_key: str = "collected_at") -> dict[str, str]:
    """``{metric_code: newest collected_at}`` over ``rows``."""
    newest: dict[str, str] = {}
    for row in rows:
        code = str(row.get(code_key) or "")
        stamp = str(row.get(time_key) or "")
        if stamp > newest.get(code, ""):
            newest[code] = stamp
    return newest


def latest_snapshot(rows: list[dict], *, code_key: str = "metric_code",
                    time_key: str = "collected_at") -> list[dict]:
    """Only the rows belonging to each metric's most recent collection.

    Every row of one metric execution carries the same ``collected_at`` (the collector stamps it
    once per metric per target), so equality against the metric's newest stamp is exactly "this
    row is part of the latest run" — no tolerance window needed, and none wanted: a tolerance is
    how an item from the *previous* run sneaks back into the present.
    """
    newest = snapshot_at(rows, code_key=code_key, time_key=time_key)
    return [row for row in rows
            if str(row.get(time_key) or "") == newest.get(str(row.get(code_key) or ""), "")]


# --------------------------------------------------------------------------- #
# Problem grouping — the one list both pages render
# --------------------------------------------------------------------------- #
def age_hint(text: str, *, now: int) -> str:
    """``"2026-05-10 16:17"`` -> ``"80 days ago"``. A bare timestamp is not a finding on its own."""
    match = re.match(r"\s*(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2}))?", str(text or ""))
    if not match:
        return ""
    year, month, day = (int(match.group(i)) for i in (1, 2, 3))
    hour = int(match.group(4) or 0)
    minute = int(match.group(5) or 0)
    try:
        stamp = datetime.datetime(year, month, day, hour, minute, tzinfo=datetime.timezone.utc)
    except ValueError:
        return ""
    days = (now - int(stamp.timestamp())) / 86400.0
    if days < 0:
        return ""
    if days < 1:
        return f"{round(days * 24)}h ago"
    return f"{round(days)} days ago"


def without_sums(findings: list[dict]) -> list[dict]:
    """``findings`` without each row that only sums up others of its metric that are here themselves (``sumsUp``).

    ``databases`` WARNING over one database WARNING is one thing to do and counted as two: 17 rows of the estate's pages on
    2026-12-23 (2.7.0.74), an expired certificate three CRITICALs where there were two. Kept where it is the finding - its
    own items are inventory at LOGGING (login health, the age of statistics), or graded below it, as twenty failed
    logins none of which failed twenty times are: a count that dropped the graver of two rows would hide it."""
    def rank(finding: dict) -> int:
        return SEVERITY_RANK.get(str(finding.get("severity") or ""), 0)

    worst: dict[str, int] = {}
    for finding in findings:
        if not finding.get("sumsUp") and not finding.get("unread"):
            code = str(finding.get("code") or "")
            worst[code] = max(worst.get(code, 0), rank(finding))
    return [finding for finding in findings if not finding.get("sumsUp") or rank(finding) <= SEVERITY_RANK["OK"]
            or worst.get(str(finding.get("code") or ""), 0) < rank(finding)]


def _unread_group(unread: list[dict]) -> dict:
    """The one line of every check of a server that could not be read, each named in it by the reason it gives."""
    reasons: dict[str, dict] = {}
    for finding in unread:
        # One refused login is one reason however many checks it stopped; the seconds it waited are not another.
        why = " ".join(str(finding.get("message") or "").split()) or "no reason was given"
        held = reasons.setdefault(event_policy.normalize_error_signature(why), {"why": why, "names": []})
        held["names"].append(str(finding.get("label") or finding.get("code") or ""))
    count = len(unread)
    said = f"{count} check{'' if count == 1 else 's'} could not be read"
    stamps = [finding["collectedAt"] for finding in unread if finding.get("collectedAt") is not None]
    told = {str(finding.get("silencedTo") or "") for finding in unread}
    detail = " | ".join(
        f"{', '.join(held['names'])}: {held['why'][:UNREAD_REASON_CHARS]}{'…' if len(held['why']) > UNREAD_REASON_CHARS else ''}"
        for held in sorted(reasons.values(), key=lambda held: -len(held["names"])))
    newest = max(stamps, key=str) if stamps else None
    return {
        "code": UNREAD_CODE, "label": UNREAD_LABEL, "severity": "WARNING", "action": COLLECTOR_FAILURE_ACTION,
        "actionFor": "", "count": 1, "headline": said, "collectedAt": newest,
        # Silenced only where nobody is told of any of them.
        "items": [{"item": said, "value": "", "age": "", "severity": "WARNING", "detail": detail, "collectedAt": newest,
                   "silencedTo": max(told, key=lambda level: SEVERITY_RANK.get(severity_of(level), 0)) if "" not in told else ""}],
        "checks": [{"code": str(finding.get("code") or ""), "label": finding.get("label") or finding.get("code") or "",
                    "detail": finding.get("message") or "", "collectedAt": finding.get("collectedAt"),
                    "silencedTo": finding.get("silencedTo") or ""} for finding in unread],
    }


def group_findings(findings: list[dict], *, now: int) -> list[dict]:
    """Group per-item findings by metric code - CRITICAL first, then by name - each saying what to do.

    Flat, one row per item, this list was 48 near-identical lines on the ERP host — 24 of them a
    statistics object name and a date. Grouping collapses those into one line with the count and
    the worst example, and carries the collector's own message so a row says *why* it is a problem
    instead of only naming the object.

    A finding is ``{code, label, item, value, severity, message, collectedAt, action, lastText}``.
    Both callers build that shape: the server page from its chart series, the fleet page from the
    store's current-snapshot query. ``collectedAt`` rides along because a fleet card that does not
    say when the sample was taken is how a two-day-old incident passed for a present one.

    Two kinds of rows are not one finding each (2.7.0.74). One that sums up others here (``sumsUp``) is left out
    (:func:`without_sums`). The WARNINGs that only say a check could not be read (``unread``) are one finding of the server,
    ``code`` :data:`UNREAD_CODE`, with every check named in it: a host whose SSH did not answer had twenty amber lines, one a
    metric, and one thing wrong. Never none - what nobody could read is not healthy - and a CRITICAL about not reading, a
    metric whose ``connection_error_severity`` says the silence is the outage, stays its own.
    """
    findings = without_sums(findings)
    unread = [finding for finding in findings if finding.get("unread") and finding.get("severity") == "WARNING"]
    findings = [finding for finding in findings if not (finding.get("unread") and finding.get("severity") == "WARNING")]
    groups: dict[str, dict] = {}
    for finding in findings:
        severity = str(finding.get("severity") or "")
        if severity in ("OK", "UNKNOWN", ""):
            continue
        code = str(finding.get("code") or "")
        group = groups.setdefault(code, {
            "code": code,
            "label": finding.get("label") or code,
            "severity": severity,
            "action": finding.get("action") or "Check the metric detail below.",
            # The platform or engine the action was worded for ("" for a general one): what a page
            # that merges one metric across servers tells its sentences apart by.
            "actionFor": finding.get("actionFor") or "",
            "items": [],
        })
        if SEVERITY_RANK[severity] > SEVERITY_RANK[group["severity"]]:
            group["severity"] = severity
        group["items"].append({
            "item": finding.get("item") or "",
            "value": finding.get("value") or "—",
            "age": age_hint(str(finding.get("lastText") or ""), now=now),
            "severity": severity,
            "detail": finding.get("message") or "",
            # Left as the caller gave it: the server page keys its rows by epoch (its charts do),
            # the fleet page by the store's ISO text. Both sort correctly against themselves,
            # which is all this needs — it is never compared across the two.
            "collectedAt": finding.get("collectedAt"),
            # Its alert lowered by a severity_map (silenced_to): graded as it is, told at this.
            "silencedTo": finding.get("silencedTo") or "",
        })

    out = []
    for group in groups.values():
        group["items"].sort(key=lambda row: (-SEVERITY_RANK[row["severity"]], row["item"]))
        group["count"] = len(group["items"])
        # Only when nothing but the failure is there: a real reading beside it is still a reading,
        # and its advice still applies.
        if all(row["item"] == COLLECTOR_ITEM for row in group["items"]):
            group["action"] = COLLECTOR_FAILURE_ACTION
        worst = group["items"][0]
        group["headline"] = (
            f"{worst['item']} · {worst['value']}" if group["count"] == 1
            else f"{group['count']} items · worst: {worst['item']} · {worst['value']}"
        )
        if worst["age"]:
            group["headline"] += f" ({worst['age']})"
        # The newest sample behind the group. A card built from this must print it: severity
        # without a timestamp is what let a 48-hour-old error log finding read as "now".
        stamps = [row["collectedAt"] for row in group["items"] if row["collectedAt"] is not None]
        group["collectedAt"] = max(stamps, key=str) if stamps else None
        out.append(group)
    if unread:
        out.append(_unread_group(unread))
    # CRITICAL before WARNING, then by name. The count came second, and put a failing disk - one item - under every
    # metric that happens to have many (the operator, 2026-12-19: *no hard-coded order but critical first*).
    out.sort(key=lambda group: (-SEVERITY_RANK[group["severity"]], str(group["label"]).lower()))
    return out
