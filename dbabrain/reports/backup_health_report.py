"""The daily backup report's text: what is true of every server's backups and restores now (2.7.0.49).

Until then the message was a count of events over seven days. *FULL events: 641/641 OK* is 100 % on any day, because only
a backup that happened is an event; each database's line showed the worst grade and the largest age of the week as if
they were today's; a database never backed up printed *age=unknown*, the mildest line of the list; and it read SQL Server
alone, and only ``msdb``. On 2026-12-22 that was 12,646 characters in four messages, and none of them said that one
server's nightly job had failed four nights running.

It says what the pages say, from the same two judgements - ``lib.backup_policy`` and ``db.restore_drill``, through
``backup_catalog_sections.build_instances``, which the Backups page is drawn from: one line for each server that is not
within policy, one for each whose restores are not proven, the backup jobs whose last run failed, and a count of the rest.
A text and nothing else: ``metrics_reports`` reads the store and writes the report's row.
"""

from __future__ import annotations

from typing import Any

from dbabrain.lib import backup_policy
from dbabrain.reports.backup_catalog_sections import NOT_JUDGED

#: The most databases a line names of one reason; the Backups page names every one.
NAMES = 5
#: What a proof that is not one reads as, in the summary's words.
_UNPROVEN = (("never_restored", "never restored with success"), ("failing", "failing"), ("stale", "out of date"),
             ("slow", "slower than the objective"), ("never_drilled", "not drilled yet"), ("not_judged", "with no deadline stated"))


#: The words of a policy's status, worst first.
_POLICY_WORDS = (("CRITICAL", "policy violated"), ("WARNING", "aging"), ("OK", "compliant"), ("NOT_REQUIRED", "not required"),
                 ("UNKNOWN", "with no policy to judge by"), (NOT_JUDGED, "not judged"))


def _worst(levels: set[str]) -> str:
    return next((level for level in ("CRITICAL", "WARNING", "OK") if level in levels), "")


def backups_said(instances: list[dict[str, Any]]) -> tuple[str, str]:
    """``(level, "14 policy violated, 3 aging, 5 compliant")``: the servers of the Backups page by the policy's status - on
    this message, and on the landing page's card (2.7.0.54, X-1)."""
    states = [_status(one) for one in instances if one["current"]]
    return _worst(set(states)), ", ".join(f"{states.count(state)} {word}" for state, word in _POLICY_WORDS if state in states)


def restores_said(instances: list[dict[str, Any]]) -> tuple[str, str]:
    """``(level, "19 of 47 databases proven; 18 out of date, 9 not drilled yet")``."""
    proofs = [one["proof"] for instance in instances if instance["current"] for one in instance["databases"]
              if one["proof"] and one["proof"]["status"] != "NOT_REQUIRED"]
    unproven = [f"{count} {word}" for state, word in _UNPROVEN if (count := sum(1 for proof in proofs if proof["state"] == state))]
    return (_worst({str(proof["status"]) for proof in proofs}),
            f"{sum(1 for proof in proofs if proof['state'] == 'proven')} of {len(proofs)} databases proven"
            + (f"; {', '.join(unproven)}" if unproven else ""))


def _status(instance: dict[str, Any]) -> str:
    return str(instance["summary"].get("status") or NOT_JUDGED) if instance["judged"] else NOT_JUDGED


def _line(instance: dict[str, Any], quiet: set[str]) -> str:
    summary = instance["summary"]
    missing = backup_policy.missing_said([one["record"] for one in instance["databases"] if one["record"]], most=NAMES)
    return (f"- {_name(instance, quiet)}: {summary.get('compliant', 0)} of {summary.get('eligible', 0)} within policy. "
            + ". ".join(missing))


def _name(instance: dict[str, Any], quiet: set[str]) -> str:
    return instance["server_id"] + (" (alerts lowered)" if instance["server_id"].lower() in quiet else "")


def _unproven_line(instance: dict[str, Any], quiet: set[str]) -> str:
    reasons = [(one["database_name"], one["proof"]["reason"]) for one in instance["databases"]
               if one["proof"] and one["proof"]["status"] not in ("OK", "NOT_REQUIRED")]
    if not reasons:
        return ""
    return f"- {_name(instance, quiet)}: " + ". ".join(backup_policy.by_reason(reasons, most=NAMES))


def backup_health_text(instances: list[dict[str, Any]], *, title: str, generated: str, failed_jobs: list[tuple[str, str, str]],
                       quiet: set[str] = frozenset()) -> str:
    """The message. ``failed_jobs``: ``(server_id, job, what its last run said)`` of each backup job whose newest reading
    is not OK. ``quiet``: the servers, lower case, whose backup alerts are lowered or off - still said, and marked: what an
    alert is lowered to is not what is true."""
    current = [one for one in instances if one["current"]]
    by_status: dict[str, list[dict[str, Any]]] = {}
    for one in current:
        by_status.setdefault(_status(one), []).append(one)
    asked = [one for instance in current for one in instance["databases"] if one["asked"]]
    nobody = sum(1 for one in asked if one["by"] == backup_policy.BY_NOBODY)
    lines = [
        f"[{title}]", f"Generated: {generated}",
        "What is true now, as the Backups page and the SLA say it: backup_policy.json for the backups, the server's tier or "
        "restore_drill_policy.json for the restores.", "",
        "[SUMMARY]",
        f"Servers: {backups_said(instances)[1]}" if current else "Servers: none - no backup is read or held of any server yet",
        f"Databases: {sum(1 for one in asked if one['status'] == 'OK')} of {len(asked)} within policy; {nobody} backed up by nobody",
        f"Restores: {restores_said(instances)[1]}",
        f"Backup jobs whose last run failed: {len(failed_jobs)}",
    ]

    def section(head: str, body: list[str]) -> None:
        if body:
            lines.extend(["", f"[{head}]", *body])

    section("BACKUP JOBS FAILED", [f"- {server}: {job}: {said}" for server, job, said in failed_jobs])
    section("BACKUP POLICY VIOLATED", [_line(one, quiet) for one in by_status.get("CRITICAL", [])])
    section("BACKUPS AGING", [_line(one, quiet) for one in by_status.get("WARNING", [])])
    section("RESTORES NOT PROVEN", [line for one in current if (line := _unproven_line(one, quiet))])
    section("NOT JUDGED - no backup metric is read", [f"- {_name(one, quiet)}" for one in by_status.get(NOT_JUDGED, [])])
    section("WITHIN POLICY", [", ".join(_name(one, quiet) for one in by_status["OK"])] if by_status.get("OK") else [])
    return "\n".join(lines).strip()
