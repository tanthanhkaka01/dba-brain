"""Is each database actually protected? — evaluated per database, per backup type.

The reports used to answer "is this server backed up" by taking the newest backup evidence found
anywhere on the instance. That is not an answer: one healthy database hides every stale one behind
it. On 192.0.2.115 the fleet page showed FULL and DIFF present and healthy while the newest LOG
backup on the instance was 124 days old and three databases sat at 99%+ log usage with
``LOG_REUSE_WAIT = LOG_BACKUP``. On 192.0.2.250 the page read "Full+Diff+Log" although the DIFF
evidence covered one database out of six.

So the unit of judgement here is ``(database, backup type)``:

* what the policy in ``data/backup_policy.json`` requires for that database, given its recovery
  model — a DIFF that policy does not require is reported **not required**, never "missing";
* whether the newest data backup (the newest of FULL or DIFF) meets the ``data_backup``
  objective when configured — so a weekly-FULL plus daily-DIFF plan does not flag a 4-day-old
  FULL as an SLA breach while daily DIFFs are healthy;
* how old the newest backup of that type is, or that there has never been one;
* the worst required state per database, and ``compliant / eligible`` counts per type.

**What this deliberately does not claim.** A stale LOG backup proves an RPO violation. It does not
prove the log chain is broken: that needs backup LSNs, recovery-fork ids and recovery-model
history, none of which the collectors gather. The wording stays "LOG RPO violated" until that
evidence exists, because "chain broken" is an instruction to take a fresh FULL and a DBA who acts
on it when the chain was in fact intact has destroyed a restore path for no reason.

**And it will not grade without a policy.** ``data/backup_policy.json`` missing is not a permissive
policy - it is no policy, and the two used to produce the same answer: every type "not required",
every database OK, ``15/15 DB within policy`` printed over a 168-day-old LOG backup. See
:func:`policy_is_configured`. An unconfigured verdict is ``UNKNOWN`` with ``compliant`` at zero and
``eligible`` still counting what evidence was found, so the page reports a blind spot instead of a
pass.
"""

from __future__ import annotations
from dbabrain.lib import field_names
from dbabrain.lib.coerce import as_float
from dbabrain.lib import timezone as timezone_lib

import datetime
import json
from typing import Any


#: msdb records the type as a single letter; the collectors already expand it, but both spellings
#: reach this module depending on which metric a row came from.
BACKUP_TYPES = ("FULL", "DIFF", "LOG")

#: Every metric that emits the ``BACKUP_LAST_RESULT`` message contract (``database=``,
#: ``recovery_model=``, ``backup_type=``, ``backup_finish_date=``), whatever engine it read.
#: SQL Server and Oracle share the code because both are SQL collectors and a metric's variants
#: may differ by engine; PostgreSQL needs its own because ``collector_type`` is per metric and a
#: base backup is a directory on disk, not a catalog row. Listing them here rather than at each
#: reader is what keeps "which codes count as backup evidence" a single fact — the report layer
#: previously hard-coded the one code, which is why Oracle and PostgreSQL servers showed
#: "No metrics" in the Backup column while their backups ran nightly.
BACKUP_LAST_RESULT_CODES = ("BACKUP_LAST_RESULT", "POSTGRES_BACKUP_LAST_RESULT")
TYPE_ALIASES = {
    "D": "FULL", "DATABASE": "FULL", "FULL": "FULL",
    "I": "DIFF", "DIFF": "DIFF", "DIFFERENTIAL": "DIFF",
    "L": "LOG", "LOG": "LOG",
}

_SEVERITY_RANK = {"CRITICAL": 3, "WARNING": 2, "OK": 1, "NOT_REQUIRED": 0, "UNKNOWN": 0}

#: What a summary says when there is no policy to judge against. Named so the report layer can
#: recognise the state with ``summary["configured"] is False`` instead of matching this sentence.
NOT_CONFIGURED_REASON = (
    "no backup policy configured - data/backup_policy.json is absent or carries no rule, so "
    "{count} database(s) with backup evidence are unjudged, not compliant"
)




def _type_rule(policy: dict, *, server_id: str, database: str, backup_type: str) -> dict:
    """The rule for one ``(database, type)``: the first matching override, else the default."""
    rule: dict[str, Any] = dict(((policy.get("defaults") or {}).get("types") or {}).get(backup_type) or {})
    for override in policy.get("overrides") or []:
        wanted_server = str(override.get("server_id") or "").strip().lower()
        wanted_db = str(field_names.read(override, "backup_policy_override", "database_name", "")
                        or "").strip().lower()
        if wanted_server and wanted_server != str(server_id or "").strip().lower():
            continue
        if wanted_db and wanted_db != str(database or "").strip().lower():
            continue
        rule.update((override.get("types") or {}).get(backup_type) or {})
        break
    return rule


def _data_backup_rule(policy: dict, *, server_id: str, database: str) -> dict | None:
    """The data backup objective: the first matching override, else the default.

    A weekly-FULL plus daily-DIFF plan needs the newest data backup judged as a unit,
    rather than grading FULL on its own at 48 hours. When neither defaults nor any
    matching override specifies ``data_backup``, returns None so an older policy
    document evaluates exactly as it did before.
    """
    defaults_rule = (policy.get("defaults") or {}).get("data_backup")
    rule: dict[str, Any] | None = dict(defaults_rule) if defaults_rule is not None else None
    for override in policy.get("overrides") or []:
        wanted_server = str(override.get("server_id") or "").strip().lower()
        wanted_db = str(field_names.read(override, "backup_policy_override", "database_name", "")
                        or "").strip().lower()
        if wanted_server and wanted_server != str(server_id or "").strip().lower():
            continue
        if wanted_db and wanted_db != str(database or "").strip().lower():
            continue
        if "data_backup" in override:
            override_rule = override.get("data_backup")
            if override_rule is not None:
                if rule is None:
                    rule = {}
                rule.update(override_rule)
            else:
                rule = None
        break
    return rule


def _is_required(rule: dict, recovery_model: str) -> bool:
    models = rule.get("required_for_recovery_models")
    if models is not None:
        return str(recovery_model or "").strip().upper() in {str(m).upper() for m in models}
    return bool(rule.get("required"))


def policy_is_configured(policy: dict | None) -> bool:
    """Does this document carry a rule at all? "Not required" and "nobody said" are not the same.

    An absent ``data/backup_policy.json`` loads as ``{}``; every type then evaluates to
    ``NOT_REQUIRED``, every database's worst state is ``OK``, and the summary reads
    ``15/15 DB within policy`` on a server whose newest LOG backup is 168 days old. Measured on
    2026-09-14 across two nodes holding *identical* backup evidence: the one with the policy file
    reported nine servers in violation, the one without reported the whole estate compliant.

    So the question is asked here, before any database is judged, rather than inferred afterwards
    from "nothing came out required" - which is also what a deliberately permissive policy looks
    like, and the two must not read the same.
    """
    policy = policy or {}
    defaults = policy.get("defaults") or {}
    if defaults.get("types") or defaults.get("data_backup"):
        return True
    return any(
        bool(override.get("types") or override.get("data_backup"))
        for override in (policy.get("overrides") or [])
    )




def _parse_kv(message: str) -> dict[str, str]:
    out = {}
    for part in str(message or "").split(","):
        if "=" in part:
            key, value = part.split("=", 1)
            out[key.strip()] = value.strip()
    return out


def _age_hours(finish: str, *, now: datetime.datetime) -> float | None:
    """Hours since a ``backup_finish_date``, which SQL Server writes in *its own* local time.

    Deliberately naive arithmetic against a naive ``now``: the report has no reliable offset
    between the engine's clock and the collector's, and inventing one would move every backup age
    by a whole timezone. The consequence is stated on the page rather than papered over here.
    """
    if not finish or str(finish).upper() in ("NULL", "NONE"):
        return None
    try:
        parsed = datetime.datetime.fromisoformat(str(finish).strip().replace("Z", ""))
    except ValueError:
        return None
    return round((now - parsed).total_seconds() / 3600.0, 1)


def _hours_since_collected(collected_at, as_of_utc: datetime.datetime | None) -> float:
    """How long ago a row was collected, in hours, against ``as_of_utc`` (aware UTC); 0 without one.

    ``metric_value`` is the engine's age at collection. Read at a later moment it has to grow by the
    time since: a LOG 1 h old in a row collected 20 h ago is 21 h old now, and the SLA called it
    within policy (audit 2026-11-05, D1). ``collected_at`` is UTC, as metric_results stores it.
    """
    if as_of_utc is None or not collected_at:
        return 0.0
    try:
        stamp = datetime.datetime.fromisoformat(str(collected_at).strip().replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=datetime.timezone.utc)
    return max(0.0, round((as_of_utc - stamp).total_seconds() / 3600.0, 1))


def collect_evidence(rows: list[dict], *, now: datetime.datetime | None = None,
                     as_of_utc: datetime.datetime | None = None) -> dict[str, dict]:
    """``{database: {recovery_model, types: {FULL: {...}}, as_of}}`` from the backup metric rows.

    Any code in :data:`BACKUP_LAST_RESULT_CODES` carries one row per ``(database, type)`` with the
    finish date and the age in its ``metric_value``; ``BACKUP_AGE`` is the FULL-or-DIFF fallback
    for a database that has no such row at all. Rows from any other metric are ignored, so a caller
    may hand over its whole snapshot.
    """
    # The operator's wall clock, deliberately naive: a backup's `latest_finish` is read off
    # a database server and carries no zone, so both sides of the subtraction have to be on
    # one clock for the age to mean anything. It used to be the host's - which in the worker
    # container is UTC, hours away from the servers being measured.
    # The moment the ages are read at. A caller that states neither clock is reading now; a caller
    # that states `now` alone (a test, a replay) reads the rows as of their collection.
    if as_of_utc is None and now is None:
        as_of_utc = datetime.datetime.now(datetime.timezone.utc)
    now = now or timezone_lib.display_now().replace(tzinfo=None)
    evidence: dict[str, dict] = {}

    def entry(database: str) -> dict:
        return evidence.setdefault(database, {
            "database": database, "recovery_model": "",
            "types": {backup_type: {"latest_finish": "", "age_hours": None, "seen": False}
                      for backup_type in BACKUP_TYPES},
            "as_of": "",
        })

    for row in rows:
        code = str(row.get("metric_code") or "")
        item = str(row.get("metric_item") or "")
        if code in BACKUP_LAST_RESULT_CODES:
            fields = _parse_kv(row.get("message"))
            database = fields.get("database") or item.split(" / ")[0].strip()
            if not database:
                continue
            record = entry(database)
            record["recovery_model"] = fields.get("recovery_model") or record["recovery_model"]
            record["as_of"] = max(record["as_of"], str(row.get("collected_at") or ""))
            backup_type = TYPE_ALIASES.get(str(fields.get("backup_type") or "").upper())
            if not backup_type:
                continue
            slot = record["types"][backup_type]
            slot["seen"] = True
            finish = fields.get("backup_finish_date") or ""
            if finish.upper() in ("NULL", "NONE"):
                finish = ""
            # The collector's own DATEDIFF is preferred: it is computed on the engine, against the
            # engine's clock, so it is not affected by the report host's timezone.
            age = as_float(row.get("metric_value"))
            age = (round(age + _hours_since_collected(row.get("collected_at"), as_of_utc), 1)
                   if (age is not None and age >= 0) else _age_hours(finish, now=now))
            if finish and (not slot["latest_finish"] or finish > slot["latest_finish"]):
                slot["latest_finish"] = finish
                slot["age_hours"] = age
            elif slot["age_hours"] is None:
                slot["age_hours"] = age
        elif code == "BACKUP_AGE" and item:
            record = entry(item)
            record["as_of"] = max(record["as_of"], str(row.get("collected_at") or ""))
            fallback = as_float(row.get("metric_value"))
            record["fallback_age_hours"] = (None if fallback is None else
                                            round(fallback + _hours_since_collected(row.get("collected_at"), as_of_utc), 1))
            record["fallback_status"] = str(row.get("status") or "")

    return evidence


def evaluate_backup_policy(rows: list[dict], *, server_id: str = "",
                           policy: dict | None = None,
                           now: datetime.datetime | None = None,
                           as_of_utc: datetime.datetime | None = None) -> dict:
    """Per-database compliance plus the server summary the Backup tile and fleet card render."""
    policy = policy or {}
    evidence = collect_evidence(rows, now=now, as_of_utc=as_of_utc)
    excluded = {str(name).lower() for name in (policy.get("exclude_databases") or [])}
    if not policy_is_configured(policy):
        return _unconfigured(evidence, excluded)

    databases: list[dict] = []
    for database in sorted(evidence):
        if database.lower() in excluded:
            continue
        record = evidence[database]
        recovery = record["recovery_model"]
        types: dict[str, dict] = {}
        worst = "OK"
        reasons: list[str] = []
        for backup_type in BACKUP_TYPES:
            rule = _type_rule(policy, server_id=server_id, database=database, backup_type=backup_type)
            slot = record["types"][backup_type]
            age = slot["age_hours"]
            if age is None and backup_type == "FULL":
                age = record.get("fallback_age_hours")
            required = _is_required(rule, recovery)
            if not required:
                state = "NOT_REQUIRED"
            elif age is None:
                state = "CRITICAL"
                reasons.append(f"no {backup_type} backup on record")
            elif age >= float(rule.get("critical_hours", 48)):
                state = "CRITICAL"
                reasons.append(f"{backup_type} {_age_text(age)} old")
            elif age >= float(rule.get("warn_hours", 24)):
                state = "WARNING"
                reasons.append(f"{backup_type} {_age_text(age)} old")
            else:
                state = "OK"
            if _SEVERITY_RANK[state] > _SEVERITY_RANK[worst]:
                worst = state
            types[backup_type] = {
                "state": state, "required": required, "age_hours": age,
                "latest_finish": slot["latest_finish"],
                "warn_hours": rule.get("warn_hours"), "critical_hours": rule.get("critical_hours"),
            }
        data_rule = _data_backup_rule(policy, server_id=server_id, database=database)
        data_backup_entry = None
        if data_rule is not None:
            of_types = tuple(data_rule.get("of_types") or ("FULL", "DIFF"))
            data_req = _is_required(data_rule, recovery)
            candidates: list[tuple[float, str, str]] = []
            for t in of_types:
                t_slot = types.get(t)
                if t_slot and t_slot.get("age_hours") is not None:
                    candidates.append((float(t_slot["age_hours"]), t, str(t_slot.get("latest_finish") or "")))
            if candidates:
                candidates.sort(key=lambda c: (c[0], c[1]))
                data_age, from_type, data_finish = candidates[0]
            else:
                data_age = None
                from_type = None
                data_finish = ""

            warn_h = data_rule.get("warn_hours")
            crit_h = data_rule.get("critical_hours")
            types_label = " or ".join(of_types)

            if not data_req:
                data_state = "NOT_REQUIRED"
            elif data_age is None:
                data_state = "CRITICAL"
                reasons.append(f"no {types_label} backup on record")
            elif crit_h is not None and data_age >= float(crit_h):
                data_state = "CRITICAL"
                reasons.append(f"data backup ({types_label}) {_age_text(data_age)} old")
            elif warn_h is not None and data_age >= float(warn_h):
                data_state = "WARNING"
                reasons.append(f"data backup ({types_label}) {_age_text(data_age)} old")
            else:
                data_state = "OK"

            if _SEVERITY_RANK[data_state] > _SEVERITY_RANK[worst]:
                worst = data_state

            data_backup_entry = {
                "state": data_state,
                "required": data_req,
                "age_hours": data_age,
                "of_types": list(of_types),
                "from_type": from_type,
                "latest_finish": data_finish,
                "warn_hours": warn_h,
                "critical_hours": crit_h,
            }

        db_entry = {
            "database": database,
            "recovery_model": recovery,
            "status": worst,
            # Never "chain broken": see the module docstring. This names the violated objective.
            "reason": "; ".join(reasons),
            "types": types,
            "as_of": record["as_of"],
        }
        if data_backup_entry is not None:
            db_entry["data_backup"] = data_backup_entry
        databases.append(db_entry)

    summary = _summarize(databases)
    summary["configured"] = True
    return {"databases": databases, "summary": summary}


def _unconfigured(evidence: dict[str, dict], excluded: set[str]) -> dict:
    """The verdict when nothing states what these databases are required to have.

    Every database is ``UNKNOWN`` and ``compliant`` is zero, and that pairing is the point:
    ``eligible`` still counts the databases evidence was found for, so the page says "we can see
    fifteen databases here and cannot grade one of them" rather than the old "fifteen of fifteen
    within policy". A blind spot must never be the same colour as a pass.
    """
    databases = [
        {"database": name, "recovery_model": record["recovery_model"], "status": "UNKNOWN",
         "reason": "no backup policy configured",
         "types": {backup_type: {"state": "UNKNOWN", "required": None,
                                 "age_hours": record["types"][backup_type]["age_hours"],
                                 "latest_finish": record["types"][backup_type]["latest_finish"],
                                 "warn_hours": None, "critical_hours": None}
                   for backup_type in BACKUP_TYPES},
         "as_of": record["as_of"]}
        for name, record in sorted(evidence.items()) if name.lower() not in excluded
    ]
    summary = {
        "status": "UNKNOWN",
        "configured": False,
        "compliant": 0,
        "eligible": len(databases),
        "reason": NOT_CONFIGURED_REASON.format(count=len(databases)) if databases else "",
        "byType": {backup_type: {"required": 0, "compliant": 0, "state": "UNKNOWN",
                                 "worstAgeHours": None}
                   for backup_type in BACKUP_TYPES},
        "collectedAt": max((record["as_of"] for record in databases), default=""),
        "worstDatabases": [],
    }
    return {"databases": databases, "summary": summary}


def _age_text(hours: float) -> str:
    if hours < 48:
        return f"{round(hours)}h"
    return f"{round(hours / 24)}d"


def _summarize(databases: list[dict]) -> dict:
    if not databases:
        return {"status": "UNKNOWN", "compliant": 0, "eligible": 0, "reason": "",
                "byType": {}, "collectedAt": None, "worstDatabases": []}
    eligible = len(databases)
    compliant = sum(1 for record in databases if record["status"] == "OK")
    worst = "OK"
    for record in databases:
        if _SEVERITY_RANK[record["status"]] > _SEVERITY_RANK[worst]:
            worst = record["status"]

    by_type: dict[str, dict] = {}
    for backup_type in BACKUP_TYPES:
        required = [record for record in databases if record["types"][backup_type]["required"]]
        ok = [record for record in required if record["types"][backup_type]["state"] == "OK"]
        ages = [record["types"][backup_type]["age_hours"] for record in required
                if record["types"][backup_type]["age_hours"] is not None]
        by_type[backup_type] = {
            "required": len(required),
            "compliant": len(ok),
            # 0 required is not 100% healthy and not a failure: the type is simply not part of
            # this server's plan, and the page must say so rather than imply either.
            "state": "NOT_REQUIRED" if not required else ("OK" if len(ok) == len(required) else "VIOLATED"),
            "worstAgeHours": max(ages) if ages else None,
        }

    failing = sorted((record for record in databases if record["status"] in ("CRITICAL", "WARNING")),
                     key=lambda record: (-_SEVERITY_RANK[record["status"]], record["database"]))
    reason = ""
    if failing:
        reason = (f"{len(failing)} of {eligible} database(s) outside policy — "
                  f"{failing[0]['database']}: {failing[0]['reason']}")
    summary = {
        "status": worst,
        "compliant": compliant,
        "eligible": eligible,
        "reason": reason,
        "byType": by_type,
        "collectedAt": max((record["as_of"] for record in databases), default=""),
        "worstDatabases": [record["database"] for record in failing[:8]],
    }
    if any("data_backup" in record for record in databases):
        # Some databases only: an override with "data_backup": null (a database the policy holds
        # no data objective for) leaves its record without the key, beside ones that have it.
        data_req = [record for record in databases
                    if (record.get("data_backup") or {}).get("required")]
        data_ok = [record for record in data_req if record["data_backup"]["state"] == "OK"]
        data_ages = [record["data_backup"]["age_hours"] for record in data_req
                     if record["data_backup"]["age_hours"] is not None]
        summary["dataBackup"] = {
            "required": len(data_req),
            "compliant": len(data_ok),
            "state": "NOT_REQUIRED" if not data_req else ("OK" if len(data_ok) == len(data_req) else "VIOLATED"),
            "worstAgeHours": max(data_ages) if data_ages else None,
        }
    return summary


def coverage_text(summary: dict) -> str:
    """"Full+Log · DIFF not required" — what the server's plan actually is.

    The old string was derived from "does any evidence of this type exist anywhere on the
    instance", which reported Full+Diff+Log for a server whose DIFF covered one database of six.
    """
    # Two different sentences, because they are two different facts: one says the policy was read
    # and asks nothing of this server, the other says there is no policy to read.
    if summary.get("configured") is False:
        return "No policy configured"
    by_type = summary.get("byType") or {}
    present = [backup_type for backup_type in BACKUP_TYPES
               if (by_type.get(backup_type) or {}).get("required")]
    if not present:
        return "No policy match"
    text = "+".join(backup_type.title() for backup_type in present)
    optional = [backup_type for backup_type in BACKUP_TYPES
                if (by_type.get(backup_type) or {}).get("state") == "NOT_REQUIRED"]
    if optional:
        text += f" · {', '.join(optional)} not required"
    return text


def rpo_limits(policy: dict, *, server_id: str, database: str, has_log: bool) -> tuple[float | None, float | None]:
    """``(warn_hours, critical_hours)`` a restore point's age is held to on the restore page (2.1, 1.568): a
    unit with log backups (SQL Server's log, PostgreSQL's WAL, Oracle's archivelogs) to the LOG rule - its
    recovery point moves with every log - and one without to the data backup rule, the newest full or diff.
    The same rules as the fleet page's, read from ``backup_policy.json``; ``None`` where the policy states none."""
    rule = _type_rule(policy or {}, server_id=server_id, database=database, backup_type="LOG") if has_log else (
        _data_backup_rule(policy or {}, server_id=server_id, database=database) or {})
    return as_float(rule.get("warn_hours")), as_float(rule.get("critical_hours"))
