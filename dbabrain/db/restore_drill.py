"""Has a restore actually been proven lately? — the one question backups cannot answer, judged here and nowhere else.

"There is a backup" and "we can restore" are different claims, and only one of them can be tested.
:mod:`dbabrain.backup_restore` runs the drills and the backup catalog records every one (``restore_runs``, and each file
a run used). This module reads that record and judges it; it runs no drill, and every reader - the backup page, the
restore page, the SLA, ``db.cli restore-drill-status`` - prints what it answers (2.7.0.44).

Until then there were three rules. On 2026-12-22 the SLA held 53 databases to 168 hours or their server's tier, the
restore page said *no drill states a tier yet, so none is held to a deadline*, and the backup page asked only that a
file it still holds had ever been restored - so two Oracle servers drilled that month read *not drilled yet* once
retention had removed the dumps those drills used. Sixteen of the SLA's 35 failures were rows of
``backup_restore_history``, a table that names no server and that nothing has written since October.

**What is judged** (:func:`evaluate`): every database a backup of is held - on its server, or verified on the repository -
of a server that is in the register and switched on. A server nobody runs any more has nothing to prove, and a database
dbabrain holds no backup of is the backup policy's finding, not this one's.

**By what** (:class:`DrillRule`): how old a success may be is the database's own override in ``restore_drill_policy.json``,
else its server's tier in ``sla_policies.json`` when the active ``restore_drill`` policy grades by tier, else the file's
``defaults``; how long it may take, the same tier's RTO or that policy's ``rto_target_seconds``. A server in no tier is
not judged, and said so.

**The answers**, each kept apart because each is another thing to do:

* ``proven`` - the newest drill succeeded, within its deadline and its RTO;
* ``slow`` - it did, and took longer than the objective;
* ``stale`` - the last success is older than the deadline: WARNING, and past twice the deadline CRITICAL;
* ``failing`` - a drill failed after the last success. A newer failure outranks an older success: that is precisely the
  case where somebody assumes they are protected;
* ``never_restored`` - drills ran and none ever succeeded. The backup page called this *not drilled yet* of the store's own
  backup, which had been tried nine times (2.7.0.45);
* ``never_drilled`` - nobody has tried: ``never_drilled_status`` of the policy file;
* ``not_required`` - the policy retires it (``"required": false``); ``not_judged`` - no deadline is stated for its server.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from dbabrain.lib import data_sources, field_names, integrity, sla_tiers
from dbabrain.lib.coerce import as_float, as_utc_datetime
from dbabrain.lib.timezone import format_display

PROVEN, SLOW, STALE, FAILING = "proven", "slow", "stale", "failing"
NEVER_RESTORED, NEVER_DRILLED = "never_restored", "never_drilled"
NOT_REQUIRED, NOT_JUDGED = "not_required", "not_judged"
#: The ``status`` of a database nothing is held against, and of nothing that is a pass.
UNJUDGED_STATUSES = ("NOT_REQUIRED", "NOT_JUDGED")
#: Past this many deadlines a stale proof is no proof (docs/09): the verdict goes from WARNING to CRITICAL.
CRITICAL_AFTER_DEADLINES = 2
#: The most of a run's own error a verdict quotes; the whole of it is on the run.
_WHY_LENGTH = 160


@dataclass(frozen=True)
class DrillRule:
    """What a drill is held to. ``tiers`` is ``None`` where the SLA does not grade drills by tier."""

    policy: dict[str, Any] = field(default_factory=dict)
    tiers: sla_tiers.TierConfig | None = None
    rto_target_seconds: float | None = None

    def _override(self, database: str) -> dict[str, Any]:
        for entry in self.policy.get("overrides") or []:
            wanted = str(field_names.read(entry, "restore_drill_override", "database_name", "") or "").strip().lower()
            if wanted and wanted == str(database or "").strip().lower():
                return entry
        return {}

    def is_required(self, database: str) -> bool:
        """``False`` for a database whose drill was switched off, by name (``"required": false``)."""
        return self._override(database).get("required", True) is not False

    def max_age_hours(self, server_id: str, database: str) -> tuple[float | None, str]:
        """How old a success may be and the tier that says so (``""``: the policy file); ``None``: nobody states it."""
        own = as_float(self._override(database).get("max_age_hours"))
        if own is not None:
            return own, ""
        if self.tiers is not None:
            tier = self.tiers.tier_of(server_id)
            return (None, "") if tier is None else (tier.restore_drill_max_age_hours, tier.name)
        return as_float((self.policy.get("defaults") or {}).get("max_age_hours")), ""

    def rto_seconds(self, server_id: str) -> tuple[float | None, str]:
        """How long a restore may take, and the tier that says so."""
        if self.tiers is not None:
            tier = self.tiers.tier_of(server_id)
            return (None, "") if tier is None else (tier.rto_objective_seconds, tier.name)
        return self.rto_target_seconds, ""

    def never_drilled_status(self) -> str:
        """What a database nobody ever restored is worth: stated, never assumed."""
        value = (self.policy.get("defaults") or {}).get("never_drilled_status")
        if not value:
            raise ValueError("restore_drill_policy.json states no defaults.never_drilled_status: what a database that was "
                             "never restored is worth is not judged on a status nobody stated. `python -m "
                             "dbabrain.common.cli upgrade-config '{\"steps\": [\"backup-evidence\"]}'` writes the shipped one.")
        return str(value).strip().upper()

    def why_unjudged(self, server_id: str) -> str:
        if self.tiers is not None:
            return f"{server_id} is in no tier (sla_policies.json tier_assignments), so no deadline is stated for it"
        return "no restore drill policy is configured (data/restore_drill_policy.json)"


def load_rule(data_dir: str | Path | None = None) -> DrillRule:
    """The rule as this node's configuration states it: the pages' and the command's, and the SLA's by the same files."""
    stated = data_sources.restore_drill_objectives(data_dir=data_dir)
    return DrillRule(policy=data_sources.load_restore_drill_policy(data_dir=data_dir),
                     tiers=stated["tiers"] if stated["by_tier"] else None, rto_target_seconds=stated["rto_target_seconds"])


# --------------------------------------------------------------------------- the record


def drill_runs(conn: Any) -> list[dict[str, Any]]:
    """Every finished ``restore`` run of the catalog, one row per database whose files it used, oldest first.

    ``restored`` is whether the run proved that database: it ended ``done``, no database failed its check, and - for a
    run that kept its chain (0.39.0) - it applied a file of it. **The file may be gone by now**: a proof does not expire
    with the retention of the dump it was made from. The whole history, never a window: *never restored* and *restored
    too long ago* are different answers. ``[]`` where the catalog has never been created.
    """
    from dbabrain.db.backup_catalog import applied_by_its_run

    try:
        rows = conn.execute(
            "SELECT rr.restore_run_id, rr.restore_id, rr.started_at, rr.ended_at, rr.phase, rr.databases_ok, "
            "rr.databases_failed, rr.error_text, rr.refused_reason, bf.server_id, bf.database_name, "
            f"MAX(CASE WHEN {applied_by_its_run('rf')} THEN 1 ELSE 0 END) AS applied, "
            "MAX(CASE WHEN EXISTS (SELECT 1 FROM restore_chain_files c WHERE c.restore_run_id = rr.restore_run_id) "
            "THEN 1 ELSE 0 END) AS kept_chain "
            "FROM restore_runs rr JOIN restore_run_files rf ON rf.restore_run_id = rr.restore_run_id "
            "JOIN backup_files bf ON (rf.file_id = bf.file_id OR (rf.file_id IS NULL "
            "AND rf.source_server_id = bf.server_id AND rf.file_name = bf.file_name)) "
            f"WHERE rr.action = '{integrity.ACTION_RESTORE}' AND rr.phase IN ('done', 'error', 'refused') "
            "AND COALESCE(bf.database_name, '') <> '' "
            "GROUP BY rr.restore_run_id, rr.restore_id, rr.started_at, rr.ended_at, rr.phase, rr.databases_ok, "
            "rr.databases_failed, rr.error_text, rr.refused_reason, bf.server_id, bf.database_name "
            "ORDER BY rr.started_at, rr.restore_run_id").fetchall()
    except Exception as exc:  # noqa: BLE001 - only a catalog that does not exist yet is "no rows"
        if _no_catalog(exc):
            return []
        raise
    out = []
    for row in rows:
        failed = int(row["databases_failed"] or 0)
        done = row["phase"] == "done" and not failed
        if done and row["kept_chain"] and not row["applied"]:
            continue  # Copied beside the databases it restored: neither a proof of this one nor a failure.
        started, ended = as_utc_datetime(row["started_at"]), as_utc_datetime(row["ended_at"])
        out.append({
            "run": int(row["restore_run_id"]), "restore_id": str(row["restore_id"] or ""),
            "server_id": str(row["server_id"] or ""), "database_name": str(row["database_name"]),
            "restored": done, "started_at": started, "ended_at": ended,
            "duration_seconds": (ended - started).total_seconds() if started and ended else None,
            # A run may end in error after its database was checked: what the run itself recorded, both of it.
            "checked_ok": row["phase"] == "error" and int(row["databases_ok"] or 0) > 0 and not failed,
            "why": str(row["error_text"] or row["refused_reason"] or "")})
    return out


def held_databases(conn: Any) -> list[tuple[str, str]]:
    """``(server_id, database_name)`` of every database a backup of is held, on its server or verified on the repository."""
    from dbabrain.db.backup_catalog import HELD

    try:
        rows = conn.execute(f"SELECT DISTINCT server_id, database_name FROM backup_files WHERE {HELD} "
                            "AND COALESCE(database_name, '') <> '' ORDER BY server_id, database_name").fetchall()
    except Exception as exc:  # noqa: BLE001 - as above
        if _no_catalog(exc):
            return []
        raise
    return [(str(row["server_id"]), str(row["database_name"])) for row in rows]


def _no_catalog(exc: Exception) -> bool:
    text = str(exc).lower()
    return "no such table" in text or ("does not exist" in text and ("restore_" in text or "backup_files" in text))


def judged(conn: Any, *, rule: DrillRule, servers: Iterable[str], now: datetime | None = None) -> list[dict[str, Any]]:
    """The verdict of every database held of ``servers`` (the register's, switched on), worst first: what each reader
    prints."""
    return evaluate(drill_runs(conn), rule=rule, held=held_databases(conn), servers=servers, now=now)


# --------------------------------------------------------------------------- the rule


def evaluate(runs: Iterable[dict[str, Any]], *, rule: DrillRule, held: Iterable[tuple[str, str]],
             servers: Iterable[str] | None = None, override_hours: float | None = None,
             now: datetime | None = None) -> list[dict[str, Any]]:
    """One verdict per held database, worst first, from :func:`drill_runs`' rows. ``override_hours`` asks the question
    with another deadline, whatever the configuration states. ``servers`` left out: every server of ``held``."""
    now = now or datetime.now(timezone.utc)
    wanted = None if servers is None else {str(server).lower() for server in servers}
    by_database: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for run in runs:
        by_database.setdefault((run["server_id"].lower(), run["database_name"].lower()), []).append(run)
    out = []
    for server, database in held:
        if wanted is not None and server.lower() not in wanted:
            continue
        runs_of = sorted((run for run in by_database.get((server.lower(), database.lower()), []) if run["started_at"]),
                         key=lambda run: run["started_at"])
        out.append(_verdict(server, database, runs_of, rule, override_hours, now))
    rank = {"CRITICAL": 0, "WARNING": 1, "NOT_JUDGED": 2, "OK": 3, "NOT_REQUIRED": 4}
    out.sort(key=lambda one: (rank.get(one["status"], 5), -(one["ageHours"] or 0), one["server_id"].lower(),
                              one["database_name"].lower()))
    return out


def _verdict(server: str, database: str, runs: list[dict[str, Any]], rule: DrillRule, override_hours: float | None,
             now: datetime) -> dict[str, Any]:
    limit, tier = (float(override_hours), "") if override_hours is not None else rule.max_age_hours(server, database)
    target, rto_tier = rule.rto_seconds(server)
    success = next((run for run in reversed(runs) if run["restored"]), None)
    last = runs[-1] if runs else None
    failed = [run for run in runs if not run["restored"] and (success is None or run["started_at"] > success["started_at"])]
    age = (now - success["started_at"]) if success else None
    took = success["duration_seconds"] if success else None
    state, status, reason = _answer(server, database, rule, limit, target, rto_tier, success, failed, age, took)
    return {
        "server_id": server, "database_name": database, "state": state, "status": status, "reason": reason,
        "ageHours": round(age.total_seconds() / 3600.0, 1) if age is not None else None,
        "maxAgeHours": limit, "tier": tier or rto_tier, "rtoTargetSeconds": target, "durationSeconds": took,
        "lastSuccess": _text(success["started_at"]) if success else None,
        "lastSuccessEnded": _text(success["ended_at"]) if success else None,
        "lastAttempt": _text(last["started_at"]) if last else None,
        "lastAttemptStatus": "" if last is None else "SUCCESS" if last["restored"] else "FAILED",
        "attempts": len(runs), "failedSince": len(failed),
        # Runs that ended in error after their database was checked: the operator's to correct, never read as a success.
        "checkedOk": [run["run"] for run in failed if run["checked_ok"]],
    }


def _answer(server: str, database: str, rule: DrillRule, limit: float | None, target: float | None, rto_tier: str,
            success: dict | None, failed: list[dict], age: timedelta | None, took: float | None) -> tuple[str, str, str]:
    if not rule.is_required(database):
        return NOT_REQUIRED, "NOT_REQUIRED", "no drill is asked of it (data/restore_drill_policy.json)"
    if limit is None:
        return NOT_JUDGED, "NOT_JUDGED", rule.why_unjudged(server)
    if success is None and not failed:
        return NEVER_DRILLED, rule.never_drilled_status(), "never restored: no drill of it has run"
    if success is None:
        tried = ("the one restore of it failed," if len(failed) == 1 else
                 f"never restored with success: {len(failed)} drills, all failed, the newest")
        return NEVER_RESTORED, "CRITICAL", f"{tried} {format_display(failed[-1]['started_at'])}{_why(failed)}"
    asked = f"one is asked every {_span(limit)}"
    since = f"last restored {_span(age.total_seconds() / 3600)} ago"
    if failed:
        many = "the last restore failed" if len(failed) == 1 else f"the last {len(failed)} restores failed, the newest"
        return FAILING, "CRITICAL", f"{many} {format_display(failed[-1]['started_at'])}{_why(failed)}; {since}"
    if age > timedelta(hours=limit):
        old = age > timedelta(hours=limit * CRITICAL_AFTER_DEADLINES)
        return STALE, "CRITICAL" if old else "WARNING", f"{since}; {asked}"
    if target is not None and took is not None and took > target:
        return SLOW, "WARNING", (f"{since} in {took:,.0f}s, which exceeds target {target:g}s"
                                 + (f" ({rto_tier})" if rto_tier else ""))
    return PROVEN, "OK", f"{since}; {asked}"


def _why(failed: list[dict]) -> str:
    """The newest failure's own words, and the runs that had checked their database before they ended in error."""
    text = " ".join(str(failed[-1]["why"] or "").split())
    said = f": {text if len(text) <= _WHY_LENGTH else text[:_WHY_LENGTH].rstrip() + '...'}" if text else ""
    checked = [str(run["run"]) for run in failed if run["checked_ok"]]
    if checked:
        said += (f" (run{'s' if len(checked) > 1 else ''} {', '.join(checked)} had checked "
                 f"{'their' if len(checked) > 1 else 'its'} database before ending in error)")
    return said


def _span(hours: float) -> str:
    return f"{hours * 60:.0f} min" if hours < 2 else f"{hours:.0f}h" if hours < 48 else f"{hours / 24:.0f}d"


def _text(moment: datetime | None) -> str | None:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ") if moment else None


def summarize(results: list[dict]) -> dict[str, Any]:
    """Fleet-shaped counts, for a report header or a CLI reply: of the databases a drill is asked of."""
    asked = [item for item in results if item["status"] not in UNJUDGED_STATUSES]
    count = {name: sum(1 for item in asked if item["status"] == name) for name in ("OK", "WARNING", "CRITICAL")}
    return {"databases": len(asked), "compliant": count["OK"], "warning": count["WARNING"], "critical": count["CRITICAL"],
            "not_judged": sum(1 for item in results if item["status"] == "NOT_JUDGED"),
            "status": "CRITICAL" if count["CRITICAL"] else "WARNING" if count["WARNING"] else "OK"}
