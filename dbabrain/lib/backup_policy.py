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

**Three things a red must be told from.** On 2026-12-22 a server whose log backups ran every 15
minutes and were all verified on the repository was CRITICAL on its card, for none of these reasons:

* *Where the copy is.* A database dbabrain backs up is answered by its catalog, in the metric's own row
  (``graders/backup_last_result.py``, ``lib.catalog_backups``): the newest backup, where its copy stands and the
  oldest copy still owed. A copy that failed is a finding at once, however fresh the backup on the server; one
  still on its way is judged by how long the database has been without a verified copy; an entry that copies
  nothing off the host is judged by its age, as any database msdb answers for.
* *How old the evidence is.* The age is in minutes and grows with the time since the row was collected - until the
  row is older than ``evidence_late_after_intervals`` of its metric's own interval. From then on the collector is
  what is late, and its row adds no age: it is graded as it stood when it was read. A log backup that was on time
  then is not called old, a backup may well have run unseen; and it is not called fine either - the database is
  ``evidence_late_status``, *not read again for 5h*. One that was 267 days old when read stays CRITICAL: a
  collector that stops must not turn a true red yellow.
* *Whose limit it is.* The policy's ``system_databases`` are graded by their collector (``BACKUP_AGE``), on its own
  looser number, and give their server ``system_databases_at_most``. The rules are for the operator's own databases.

What each of these is worth is the policy document's (:data:`JUDGEMENT_FIELDS`), never this module's: one it does
not state is refused by its name.

Each finding is worded here once (``findings``), for the pages and the SLA alike.
"""

from __future__ import annotations
from dbabrain.lib import catalog_backups, field_names, health_model, severity_map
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

#: Of those, the ones whose backup is of the whole cluster: ``database=`` names the instance there, never a database of it.
WHOLE_CLUSTER_BACKUP_CODES = ("POSTGRES_BACKUP_LAST_RESULT",)
TYPE_ALIASES = {
    "D": "FULL", "DATABASE": "FULL", "FULL": "FULL",
    "I": "DIFF", "DIFF": "DIFF", "DIFFERENTIAL": "DIFF",
    "L": "LOG", "LOG": "LOG",
}

_SEVERITY_RANK = {"CRITICAL": 3, "WARNING": 2, "OK": 1, "NOT_REQUIRED": 0, "UNKNOWN": 0}

#: A type, a database or a server the policy asks no backup of: neither a pass nor a gap.
NOT_REQUIRED = "NOT_REQUIRED"
#: What is said of one, wherever it is shown.
NOT_ASKED_TEXT = "no backup is asked of it (data/backup_policy.json)"

#: What a summary says when there is no policy to judge against. Named so the report layer can
#: recognise the state with ``summary["configured"] is False`` instead of matching this sentence.
NOT_CONFIGURED_REASON = (
    "no backup policy configured - data/backup_policy.json is absent or carries no rule, so "
    "{count} database(s) with backup evidence are unjudged, not compliant"
)




def _override_of(policy: dict, *, server_id: str, database: str) -> dict:
    """The override that answers for one database - the first that names it, or no other - or ``{}``."""
    for override in policy.get("overrides") or []:
        wanted_server = str(override.get("server_id") or "").strip().lower()
        wanted_db = str(field_names.read(override, "backup_policy_override", "database_name", "") or "").strip().lower()
        if wanted_server in ("", str(server_id or "").strip().lower()) and wanted_db in ("", str(database or "").strip().lower()):
            return override
    return {}


def _type_rule(policy: dict, *, server_id: str, database: str, backup_type: str) -> dict:
    """The rule for one ``(database, type)``: the first matching override, else the default."""
    rule: dict[str, Any] = dict(((policy.get("defaults") or {}).get("types") or {}).get(backup_type) or {})
    rule.update((_override_of(policy, server_id=server_id, database=database).get("types") or {}).get(backup_type) or {})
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
    override = _override_of(policy, server_id=server_id, database=database)
    if "data_backup" not in override:
        return rule
    stated = override["data_backup"]
    return None if stated is None else {**(rule or {}), **stated}


def _is_required(rule: dict, recovery_model: str) -> bool:
    models = rule.get("required_for_recovery_models")
    if models is not None:
        return str(recovery_model or "").strip().upper() in {str(m).upper() for m in models}
    return bool(rule.get("required"))


def is_asked(policy: dict | None, *, server_id: str, database: str, recovery_model: str = "") -> bool:
    """Does the policy ask any backup of this database: a type, or the newest full or diff?

    ``False`` is an answer somebody wrote down - an override whose every requirement is off - and what is then said
    of the database is that none is asked, never that it is within policy. With no policy at all nobody said."""
    policy = policy or {}
    if not policy_is_configured(policy):
        return True
    named = {"server_id": server_id, "database": database}
    return (any(_is_required(_type_rule(policy, **named, backup_type=backup_type), recovery_model)
                for backup_type in BACKUP_TYPES)
            or _is_required(_data_backup_rule(policy, **named) or {}, recovery_model))


def asks(policy: dict | None, *, server_id: str, database: str) -> bool:
    """Is a backup of this database asked at all - neither let off by an override nor left out by ``exclude_databases``?
    For a reader of stored rows, which has no recovery model to hand: asked as of a database with logs."""
    excluded = {str(name).lower() for name in ((policy or {}).get("exclude_databases") or [])}
    return str(database or "").strip().lower() not in excluded and is_asked(
        policy, server_id=server_id, database=database, recovery_model="FULL")


def rule_of_row(judged: dict | None, code: object, item: object) -> dict | None:
    """What the policy says of the backup a stored row is an age of, or ``None`` for a row it does not stand over.

    ``{"state", "asked", "warn_hours", "critical_hours"}`` of that row's own type (``asked``: any backup of its database
    is): ``BACKUP_AGE`` is the newest full or
    differential, ``BACKUP_LAST_RESULT``'s item names the database and the type. The collector grades an age by its own
    hours and knows no policy: at 25 hours it said WARNING under a policy that warns at 30, and it held a database
    red that ``exclude_databases`` names - beside a Backup tile that had judged both. One document judges
    a backup's age, on the tile, on the card and in the verdict. No policy, or a reading that failed: the row's own."""
    code = str(code or "").upper()
    if code not in (*BACKUP_LAST_RESULT_CODES, "BACKUP_AGE") or not ((judged or {}).get("summary") or {}).get("configured"):
        return None
    database, _slash, kind = (part.strip().lower() for part in str(item or "").partition(" / "))
    if database in judged["excluded"]:
        return {"state": NOT_REQUIRED, "asked": False, "warn_hours": None, "critical_hours": None}
    record = next((one for one in judged["databases"] if one["database"].lower() == database), None)
    if record is None:
        return None
    if record.get("system_database"):
        # Graded by BACKUP_AGE itself, on its own looser number: the row's grade is the policy's.
        return {"state": record["status"], "asked": True, "warn_hours": None, "critical_hours": None}
    types = record["types"]
    entry = types.get(TYPE_ALIASES.get(kind.upper(), "")) or record.get("data_backup") or types["FULL"]
    return {"asked": record["status"] != NOT_REQUIRED, **{name: entry[name] for name in ("state", "warn_hours", "critical_hours")}}


def verdict(judged: dict | None, *, metrics_config: dict | None = None, most: int | None = None) -> list[dict]:
    """What the policy has against a server, as its page's verdict counts it: one line for each severity, with how many
    databases it is about, by name (:func:`missing_said`).

    ``metrics_config`` is the server's ``metrics`` of ``db_instances.json``: the databases whose ``BACKUP_AGE`` alert a
    ``severity_map`` lowers are said on a line of their own, with ``silencedTo``."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for record in (judged or {}).get("databases") or []:
        status = record["status"]
        if status in ("CRITICAL", "WARNING"):
            told = severity_map.alert_level(metrics_config, "BACKUP_AGE", record["database"], status)
            groups.setdefault((status, health_model.silenced_to(status, told)), []).append(record)
    return [{"severity": status, "area": "backup", "silencedTo": silenced, "count": len(records),
             "text": "Backups outside the policy: " + ". ".join(missing_said(records, most=most))}
            for (status, silenced), records in sorted(groups.items(), key=lambda pair: (-_SEVERITY_RANK[pair[0][0]], pair[0][1]))]


#: Who takes a database's backups, as its evidence says (:func:`taken_by`).
BY_DBABRAIN, BY_ITS_SERVER, BY_NOBODY = "dbabrain", "its server", "nobody"


def taken_by(record: dict) -> str:
    """Who backs one judged database up: dbabrain (a type of it is in the catalog), its own server's jobs (a data backup
    of its history within the policy's critical limit), or nobody - never, or not any more: a full of 406 days ago is
    the last of a job that is gone."""
    types = record.get("types") or {}
    if any(slot.get("evidence") == "backup_catalog" for slot in types.values()):
        return BY_DBABRAIN
    data = record.get("data_backup") or types.get("FULL") or {}
    if data.get("age_hours") is None:
        return BY_NOBODY
    return BY_NOBODY if data.get("state") == "CRITICAL" else BY_ITS_SERVER


def last_backup_said(record: dict) -> str:
    """*never backed up*, or how many days ago the last one of a database nobody backs up any more was."""
    ages = [slot["age_hours"] for slot in (record.get("types") or {}).values() if slot.get("age_hours") is not None]
    return f"last backed up {min(ages) / 24:.0f} days ago" if ages else "never backed up"


def by_reason(named: list[tuple[str, str]], *, most: int | None = None) -> list[str]:
    """``A, B (2): reason`` for each reason of ``(name, reason)``, the names that share one together; ``most`` names of a
    group, the rest counted."""
    groups: dict[str, list[str]] = {}
    for name, reason in named:
        if reason:
            groups.setdefault(reason, []).append(str(name))
    lines = []
    for reason, names in groups.items():
        names = sorted(names, key=str.lower)
        shown = names if most is None or len(names) <= most else [*names[:most], f"+{len(names) - most} more"]
        lines.append(f"{', '.join(shown)}{f' ({len(names)})' if len(names) > 1 else ''}: {reason}")
    return lines


def why_no_log(policy: dict | None, *, server_id: str, records: list[dict]) -> str:
    """Why no log backup is asked of a server's judged databases, in the policy's own words: an override with its note, or
    the databases' recovery model. The card told its reader to confirm a SIMPLE recovery model on a server whose log
    backups an override had switched off, with the reason written in it."""
    said: dict[str, list[str]] = {}
    for record in records:
        if record["status"] == NOT_REQUIRED or (record["types"].get("LOG") or {}).get("required") is not False:
            continue
        override = _override_of(policy or {}, server_id=server_id, database=record["database"])
        why = (f"by policy override: {str(override.get('note') or 'it gives no reason').strip()}"
               if "LOG" in (override.get("types") or {}) else f"{record['recovery_model'] or 'no'} recovery model")
        said.setdefault(why, []).append(record["database"])
    return "; ".join(why if len(said) == 1 else f"{', '.join(sorted(names, key=str.lower))}: {why}" for why, names in said.items())


def missing_said(records: list[dict], *, most: int | None = None) -> list[str]:
    """What a server's judged databases lack, by name: the ones nobody backs up first, then the ones outside the policy
    with the policy's own reason. The backup page and the fleet page's card print these lines."""
    asked = [record for record in records if record["status"] != NOT_REQUIRED]
    nobody = [record for record in asked if taken_by(record) == BY_NOBODY]
    outside = [record for record in asked if record not in nobody and record["status"] in ("CRITICAL", "WARNING")]
    return ([f"Nobody backs up {line}" for line in
             by_reason([(record["database"], last_backup_said(record)) for record in nobody], most=most)]
            + by_reason([(record["database"], record["reason"]) for record in outside], most=most))


def policy_is_configured(policy: dict | None) -> bool:
    """Does this document carry a rule at all? "Not required" and "nobody said" are not the same.

    An absent ``data/backup_policy.json`` loads as ``{}``; every type then evaluates to
    ``NOT_REQUIRED``, every database's worst state is ``OK``, and the summary reads
    ``15/15 DB within policy`` on a server whose newest LOG backup is 168 days old. Measured
    across two nodes holding *identical* backup evidence: the one with the policy file reported
    nine servers in violation, the one without reported the whole estate compliant.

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
    return (now - parsed).total_seconds() / 3600.0


def finish_text(finish: str) -> str:
    """A row's ``backup_finish_date`` on the wall clock a page is read by.

    The server's history writes its own local time and no zone, and is taken as it is. The catalog's answer ends
    in ``Z`` (``graders/backup_last_result.py``): shown as it is, a backup of one o'clock read six in the morning
    beside a msdb row of the same backup. It carries its offset, as every clock dbabrain writes does.
    """
    text = str(finish or "").strip()
    if text.upper() in ("", "NULL", "NONE"):
        return ""
    if not text.endswith("Z"):
        return text
    moment = catalog_backups.parse_utc(text)
    return text if moment is None else timezone_lib.format_display(moment)


def _hours(minutes: float | None) -> float | None:
    """Minutes as the hours a page prints; the limits are held to the minutes, never to this."""
    return None if minutes is None else round(minutes / 60.0, 1)


def _minutes_since_collected(collected_at, as_of_utc: datetime.datetime | None) -> float:
    """How long ago a row was collected, in minutes, against ``as_of_utc`` (aware UTC); 0 without one.

    ``metric_value`` is the engine's age at collection. Read at a later moment it has to grow by the
    time since: a LOG 1 h old in a row collected 20 h ago is 21 h old now, and the SLA called it
    within policy. ``collected_at`` is UTC, as metric_results stores it.
    """
    if as_of_utc is None or not collected_at:
        return 0.0
    try:
        stamp = datetime.datetime.fromisoformat(str(collected_at).strip().replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=datetime.timezone.utc)
    return max(0.0, (as_of_utc - stamp).total_seconds() / 60.0)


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
            "types": {backup_type: {"latest_finish": "", "age_minutes": None, "age_hours": None, "seen": False}
                      for backup_type in BACKUP_TYPES},
            "as_of": "", "catalog_state": "", "read": {},
        })

    for row in rows:
        code = str(row.get("metric_code") or "")
        item = str(row.get("metric_item") or "")
        if code in BACKUP_LAST_RESULT_CODES:
            fields = _parse_kv(row.get("message"))
            # The contract's ``database=``, never the item's first word: a script that could not reach its container
            # says so in a row of its own name, which was judged as a database never backed up.
            database = fields.get("database")
            if not database:
                continue
            record = entry(database)
            record["recovery_model"] = fields.get("recovery_model") or record["recovery_model"]
            record["as_of"] = max(record["as_of"], str(row.get("collected_at") or ""))
            since = _minutes_since_collected(row.get("collected_at"), as_of_utc)
            # On a row that names no backup too: *never backed up* is a reading, and it ages like any other.
            record["read"][code] = min(since, record["read"].get(code, since))
            backup_type = TYPE_ALIASES.get(str(fields.get("backup_type") or "").upper())
            if not backup_type:
                continue
            slot = record["types"][backup_type]
            slot["seen"] = True
            finish = finish_text(fields.get("backup_finish_date") or "")
            # The collector's own age is preferred: it is computed on the engine, against the engine's clock, so
            # it is not affected by the report host's timezone. In minutes where the collector states them; a
            # collector that counts whole hours (PostgreSQL's) is taken at its word.
            age = as_float(fields.get("age_minutes"))
            if age is None:
                hours = as_float(row.get("metric_value"))
                hours = hours if (hours is not None and hours >= 0) else None
                age = None if hours is None else hours * 60.0
            if age is None or age < 0:
                hours = _age_hours(finish, now=now)
                age = None if hours is None else hours * 60.0
            else:
                age += since
            if (finish and (not slot["latest_finish"] or finish > slot["latest_finish"])) or slot["age_minutes"] is None:
                slot.update(latest_finish=finish or slot["latest_finish"], age_minutes=age, age_hours=_hours(age),
                            evidence_code=code, evidence_minutes=since, **_copies(fields, since))
            if fields.get("catalog_state"):
                record["catalog_state"] = fields["catalog_state"]
        elif code == "BACKUP_AGE" and item and str(row.get("status") or "").upper() not in ("NO_DATA", "ERROR"):
            # A reading that failed or read nothing carries the target's own label for an item, never a database's name.
            record = entry(item)
            record["as_of"] = max(record["as_of"], str(row.get("collected_at") or ""))
            since = _minutes_since_collected(row.get("collected_at"), as_of_utc)
            fallback = as_float(row.get("metric_value"))
            record["fallback_minutes"] = None if fallback is None else fallback * 60.0 + since
            record["fallback_age_hours"] = _hours(record["fallback_minutes"])
            record["fallback_status"] = str(row.get("status") or "")
            record["read"][code] = since

    return evidence


def _copies(fields: dict[str, str], since: float) -> dict[str, Any]:
    """Where a row says its backup's copy stands (``lib.catalog_backups``), its ages grown like the backup's own.

    ``offload`` is ``""`` on a row no catalog answered: nothing is known of a copy, and nothing is claimed.
    """
    def grown(name: str) -> float | None:
        value = as_float(fields.get(name))
        return None if value is None else value + since

    return {"evidence": str(fields.get("evidence") or "").lower(), "taken_as": str(fields.get("taken_as") or "").lower(),
            "offload": str(fields.get("offload") or "").lower(), "kept_on": fields.get("kept_on") or "",
            "copy_minutes": grown("copy_age_minutes"), "waiting_state": str(fields.get("waiting_state") or "").lower(),
            "waiting_minutes": grown("waiting_minutes"), "server_minutes": grown("server_age_minutes")}


#: What the policy document states about its own evidence, beside the rules: each is required, none has a default.
JUDGEMENT_FIELDS = ("evidence_late_after_intervals", "evidence_late_status", "catalog_unread_status",
                    "copy_failed_status", "system_databases", "system_databases_at_most")


def _stated(document: dict, field: str, *, where: str = "") -> Any:
    """``field`` of the policy document or of one of its rules, or a refusal that names it."""
    value = document.get(field)
    if value is None:
        raise ValueError(
            f"backup_policy.json states no {where}{field}: these backups are not judged on a number or a status nobody "
            "stated." + (" `python -m dbabrain.common.cli upgrade-config '{\"steps\": [\"backup-evidence\"]}'` "
                         "writes the shipped one." if field in JUDGEMENT_FIELDS else ""))
    return value


def _worse(status: str, other: str) -> str:
    """``status``, or ``other`` where that is the more severe."""
    return max(status, other, key=_SEVERITY_RANK.__getitem__)


def _held_to(status: str, at_most: str) -> str:
    """``status``, or ``at_most`` where that is the milder."""
    return min(status, at_most, key=_SEVERITY_RANK.__getitem__)


def _is_late(minutes: float | None, code: str, policy: dict, intervals: dict[str, int] | None) -> bool:
    """Is a row collected ``minutes`` ago old evidence - over ``evidence_late_after_intervals`` of ``code``'s interval?

    Both numbers are configuration and neither has a default: a row whose age is judged without them would be
    called an old backup or current evidence on a number nobody stated.
    """
    if not minutes:
        return False
    late_after = float(_stated(policy, "evidence_late_after_intervals"))
    interval = (intervals or {}).get(code)
    if not interval:
        raise ValueError(f"metric_definitions.json states no time_window.repeat_interval for {code}: whether its row, "
                         f"{age_text(minutes / 60)} old, is late is not known, so its backups are not judged.")
    return minutes * 60 > interval * late_after


def _copy_failed(slot: dict) -> str:
    """The state of a copy that was tried and is not there - the newest backup's, or an older one still owed."""
    for state in (slot.get("offload"), slot.get("waiting_state")):
        if state in catalog_backups.FAILED_STATES:
            return str(state)
    return ""


def _unprotected_minutes(slot: dict) -> float | None:
    """How long a type has gone without what is asked of it: a backup, and off its host where its entry copies it.

    The backup's own age, unless a copy is owed: then the age of the newest one that is whole on the repository,
    and of the oldest still waiting - newer copies that arrived do not close the hole it leaves in the chain.
    """
    ages = [slot.get("age_minutes"), slot.get("waiting_minutes")]
    if slot.get("offload") == "pending":
        ages.append(slot.get("copy_minutes"))
    known = [age for age in ages if age is not None]
    return max(known) if known and slot.get("age_minutes") is not None else slot.get("age_minutes")


def _limited(minutes: float, rule: dict, what: str) -> tuple[str, float | None]:
    """The state of an age under a rule's two limits, and the limit it passed."""
    warn, critical = (_stated(rule, name, where=f"{what} ") for name in ("warn_hours", "critical_hours"))
    if minutes >= float(critical) * 60:
        return "CRITICAL", critical
    if minutes >= float(warn) * 60:
        return "WARNING", warn
    return "OK", None


def _finding(what: str, state: str, page: str, sla: str) -> dict[str, str]:
    """One thing the policy has against a database: the page's words and the SLA's, which names the limit."""
    return {"what": what, "state": state, "page": page, "sla": f"{what}: {sla}"}


#: The ages of a type that grow from its row's collection to the moment the page is read.
_GROWN = ("age_minutes", "copy_minutes", "waiting_minutes", "server_minutes")


def _as_read(record: dict, policy: dict, intervals: dict[str, int] | None) -> float | None:
    """Take back the age ``record``'s late rows were given since they were read; the oldest such reading's minutes.

    A late row is graded as it stood when it was read. The time since says nothing of the backups, only that nobody
    looked - and holding the whole verdict to a WARNING instead made a log backup 267 days old yellow for as long
    as its collector was down.
    """
    codes = [code for code in BACKUP_LAST_RESULT_CODES if code in record["read"]] or ["BACKUP_AGE"]
    late = [record["read"][code] for code in codes
            if _is_late(record["read"].get(code), code, policy, intervals)]
    for slot in record["types"].values():
        since = slot.get("evidence_minutes")
        if slot.get("age_minutes") is None or not _is_late(since, slot.get("evidence_code") or "", policy, intervals):
            continue
        late.append(since)
        slot.update({name: max(slot[name] - since, 0) for name in _GROWN if slot.get(name) is not None},
                    late_minutes=since)
        slot["age_hours"] = _hours(slot["age_minutes"])
    return max(late, default=None)


def _late_finding(late: float, policy: dict) -> dict[str, str]:
    """What a late reading is worth by itself: nobody knows what ran since, so the database is not green."""
    text = f"not read again for {age_text(late / 60)}, so what ran since is not known"
    return _finding("evidence", _stated(policy, "evidence_late_status"), text, text)


def _as_known(finding: dict[str, str], *, record: dict, policy: dict, late: float | None) -> dict[str, str]:
    """``finding`` as its evidence can carry it: said as of its reading when that is late, held to
    ``catalog_unread_status`` when the catalog was not read."""
    if late is not None:
        finding = {**finding, "page": f"{finding['page']} when read",
                   "sla": f"{finding['sla']} when read {age_text(late / 60)} ago"}
    if record["catalog_state"]:
        finding = {**finding, "state": _held_to(finding["state"], _stated(policy, "catalog_unread_status"))}
    return finding


def _judge_type(backup_type: str, slot: dict, rule: dict, policy: dict, *, required: bool) -> dict[str, str] | None:
    """What the policy has against one ``(database, type)``, or ``None``: its limits, and its copy."""
    age = slot.get("age_minutes")
    failed = _copy_failed(slot)
    if failed:
        # Required or not: an entry backs this type up and is to copy it off the host, and it did not.
        older = slot.get("offload") not in catalog_backups.FAILED_STATES
        text = (f"its copy to {slot.get('kept_on') or 'the repository'} "
                + ("was flagged by its scan" if failed == "quarantined" else "failed")
                + (f" for a backup {age_text((slot.get('waiting_minutes') or 0) / 60)} old" if older else ""))
        return _finding(backup_type, _stated(policy, "copy_failed_status"),
                        f"{backup_type} {age_text((age or 0) / 60)} old, {text}", text)
    if not required:
        return None
    if age is None:
        return _finding(backup_type, "CRITICAL", f"no {backup_type} backup on record",
                        f"required and never backed up (limit {_stated(rule, 'critical_hours', where=backup_type + ' ')}h)")
    judged = _unprotected_minutes(slot)
    state, limit = _limited(judged, rule, backup_type)
    if state == "OK":
        return None
    text = f"{age_text(judged / 60)} " + ("old" if judged == age else "without a verified copy")
    own = slot.get("server_minutes")
    if own is not None and judged == age:
        text += f" - the server's own history has one {age_text(own / 60)} old that dbabrain did not take"
    return _finding(backup_type, state, f"{backup_type} {text}",
                    f"{text} ({'limit' if state == 'CRITICAL' else 'warn limit'} {limit}h)")


def evaluate_backup_policy(rows: list[dict], *, server_id: str = "",
                           policy: dict | None = None,
                           now: datetime.datetime | None = None,
                           as_of_utc: datetime.datetime | None = None,
                           intervals: dict[str, int] | None = None) -> dict:
    """Per-database compliance plus the server summary the Backup tile and fleet card render.

    ``intervals`` is ``{metric_code: seconds between two collections}`` from ``metric_definitions.json``: with the
    policy's ``evidence_late_after_intervals`` it says when a row is old evidence and no longer an age (:func:`_is_late`).
    """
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
        asked = is_asked(policy, server_id=server_id, database=database, recovery_model=record["recovery_model"])
        if asked and record.get("fallback_status") and database.lower() in {
                str(name).lower() for name in _stated(policy, "system_databases")}:
            databases.append(_system_database(record, policy, intervals))
            continue
        recovery = record["recovery_model"]
        types: dict[str, dict] = {}
        findings: list[dict[str, str]] = []
        full = record["types"]["FULL"]
        if full["age_minutes"] is None and record.get("fallback_minutes") is not None:
            full.update(age_minutes=record["fallback_minutes"], age_hours=record["fallback_age_hours"],
                        evidence_code="BACKUP_AGE", evidence_minutes=record["read"]["BACKUP_AGE"])
        late = _as_read(record, policy, intervals)
        late_state = "OK" if late is None else str(_stated(policy, "evidence_late_status"))
        for backup_type in BACKUP_TYPES:
            rule = _type_rule(policy, server_id=server_id, database=database, backup_type=backup_type)
            slot = record["types"][backup_type]
            required = _is_required(rule, recovery)
            finding = _judge_type(backup_type, slot, rule, policy, required=required)
            if finding:
                finding = _as_known(finding, record=record, policy=policy, late=late)
                findings.append(finding)
            types[backup_type] = {
                # A required type nobody has read again is not a green one.
                "state": _worse(finding["state"] if finding else "OK", late_state) if finding or required
                         else "NOT_REQUIRED",
                "required": required, "age_hours": slot["age_hours"], "age_minutes": slot["age_minutes"],
                "latest_finish": slot["latest_finish"],
                "warn_hours": rule.get("warn_hours"), "critical_hours": rule.get("critical_hours"),
                "offload": slot.get("offload") or "", "kept_on": slot.get("kept_on") or "",
                "evidence": slot.get("evidence") or "", "taken_as": slot.get("taken_as") or "",
                "late_minutes": slot.get("late_minutes"),
            }
        data_backup_entry, finding = _judge_data_backup(
            record, _data_backup_rule(policy, server_id=server_id, database=database), policy, late, late_state)
        if finding:
            findings.append(finding)
        # Of a database nothing is asked of, only a copy that failed is said: dbabrain was to make it. How old its
        # evidence is and whether its catalog was read decide nothing.
        if asked and record["catalog_state"]:
            text = f"the backup catalog could not be read ({record['catalog_state']}), so where the copies are is not known"
            findings.append(_finding("copies", _stated(policy, "catalog_unread_status"), text, text))
        if asked and late is not None:
            findings.append(_late_finding(late, policy))

        db_entry = {
            "database": database,
            "recovery_model": recovery,
            "status": max((finding["state"] for finding in findings), key=_SEVERITY_RANK.__getitem__,
                          default="OK" if asked else NOT_REQUIRED),
            # Never "chain broken": see the module docstring. This names the violated objective.
            "reason": "; ".join(finding["page"] for finding in findings),
            "findings": findings,
            "types": types,
            "as_of": record["as_of"],
        }
        if data_backup_entry is not None:
            db_entry["data_backup"] = data_backup_entry
        databases.append(db_entry)

    summary = _summarize(databases)
    summary.update(configured=True, whyNoLog=why_no_log(policy, server_id=server_id, records=databases))
    return {"databases": databases, "summary": summary, "excluded": sorted(excluded)}


def _judge_data_backup(record: dict, rule: dict | None, policy: dict, late: float | None,
                       late_state: str) -> tuple[dict | None, dict[str, str] | None]:
    """The data backup objective - the newest of ``of_types`` - as its entry and what the policy has against it."""
    if rule is None:
        return None, None
    of_types = tuple(_stated(rule, "of_types", where="data_backup "))
    required = _is_required(rule, record["recovery_model"])
    label = " or ".join(of_types)
    what = f"data backup ({label})"
    slots = [(minutes, name) for name in of_types
             if (minutes := _unprotected_minutes(record["types"].get(name) or {})) is not None]
    judged, from_type = min(slots, default=(None, None))
    slot = record["types"][from_type] if from_type else {}
    finding = None
    if required and judged is None:
        finding = _finding(what, "CRITICAL", f"no {label} backup on record",
                           f"none on record (limit {rule.get('critical_hours')}h)")
    elif required:
        state, limit = _limited(judged, rule, "data_backup")
        if state != "OK":
            text = f"{age_text(judged / 60)} " + ("old" if judged == slot["age_minutes"] else "without a verified copy")
            finding = _finding(what, state, f"{what} {text}",
                               f"{text} ({'limit' if state == 'CRITICAL' else 'warn limit'} {limit}h)")
    if finding:
        finding = _as_known(finding, record=record, policy=policy, late=late)
    return {
        "state": _worse(finding["state"] if finding else "OK", late_state) if required else "NOT_REQUIRED",
        "required": required, "age_hours": slot.get("age_hours"), "of_types": list(of_types), "from_type": from_type,
        "latest_finish": str(slot.get("latest_finish") or ""),
        "warn_hours": rule.get("warn_hours"), "critical_hours": rule.get("critical_hours"),
    }, finding


def _system_database(record: dict, policy: dict, intervals: dict[str, int] | None) -> dict:
    """A database of ``system_databases``: the grade ``BACKUP_AGE`` gave it, on its own number (``system_warning_hours``).

    No limit of this policy is held to it. master, model and msdb were judged by the FULL rule of the operator's own
    databases and read CRITICAL on nearly every server, under a collector that grades them on a looser number.
    """
    minutes, since = record.get("fallback_minutes"), record["read"]["BACKUP_AGE"]
    late = _is_late(since, "BACKUP_AGE", policy, intervals)
    findings = []
    graded = str(record["fallback_status"]).upper()
    status = _held_to(graded if graded in _SEVERITY_RANK else "WARNING" if graded == "ERROR" else "OK",
                      _stated(policy, "system_databases_at_most"))
    if status != "OK":
        text = ("no data backup on record" if minutes is None else
                f"data backup {age_text((minutes - (since if late else 0)) / 60)} old")
        findings.append(_as_known(_finding("system database", status, text, text), record=record, policy=policy,
                                  late=since if late else None))
    if late:
        finding = _late_finding(since, policy)
        finding["state"] = _held_to(finding["state"], _stated(policy, "system_databases_at_most"))
        findings.append(finding)
        status = _worse(status, finding["state"])
    return {
        "database": record["database"], "recovery_model": record["recovery_model"], "system_database": True,
        "status": status, "reason": "; ".join(finding["page"] for finding in findings),
        "findings": findings,
        "types": {backup_type: {"state": "NOT_REQUIRED", "required": False,
                                "age_hours": record.get("fallback_age_hours") if backup_type == "FULL" else None,
                                "latest_finish": "", "warn_hours": None, "critical_hours": None, "offload": "",
                                "kept_on": ""} for backup_type in BACKUP_TYPES},
        "as_of": record["as_of"]}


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
    return {"databases": databases, "summary": summary, "excluded": sorted(excluded)}


def age_text(hours: float) -> str:
    # Under two hours in minutes: a log backup's limits are 90 and 120 of them, and "2h old" is both sides of one.
    if hours < 2:
        return f"{int(hours * 60 + 1e-6)} min"
    if hours < 48:
        return f"{round(hours)}h"
    return f"{round(hours / 24)}d"


def _type_state(states: list[str]) -> str:
    """One backup type across the databases that require it. VIOLATED is a passed limit, which a CRITICAL card is
    raised on; a WARNING - ageing, or evidence too old to say - is AT_RISK and never raises it."""
    if not states:
        return "NOT_REQUIRED"
    return "VIOLATED" if "CRITICAL" in states else "AT_RISK" if "WARNING" in states else "OK"


def _kept_text(databases: list[dict]) -> str:
    """Whose backups dbabrain takes and where the copies are: *5 database(s) kept on REPO, newest LOG 14 min ago*.

    Said on a card that is green too: that the copies are off the host is the answer, not only the absence of a red.
    """
    where: dict[str, list[tuple[float, str, str]]] = {}
    for record in databases:
        for backup_type, slot in record["types"].items():
            if slot.get("kept_on") and slot.get("offload") in ("verified", "pending") and slot.get("age_minutes") is not None:
                where.setdefault(slot["kept_on"], []).append((
                    slot["age_minutes"], backup_type, record["database"], slot.get("late_minutes") is not None))
    parts = []
    for repository, backups in sorted(where.items()):
        age, backup_type, _name, late = min(backups)
        # Of a late reading the newest backup it saw is not the newest there is, so no age is said.
        parts.append(f"{len({name for _age, _type, name, _late in backups})} database(s) kept on {repository}"
                     + ("" if late else f", newest {backup_type} {age_text(age / 60)} ago"))
    return "; ".join(parts)


def _summarize(databases: list[dict]) -> dict:
    if not databases:
        return {"status": "UNKNOWN", "compliant": 0, "eligible": 0, "reason": "",
                "byType": {}, "collectedAt": None, "worstDatabases": []}
    # Counted among what is asked: "12/12 within policy" over twelve databases nobody asks a backup of is a pass
    # that nothing earned.
    judged = [record for record in databases if record["status"] != NOT_REQUIRED]
    eligible, unasked = len(judged), len(databases) - len(judged)
    compliant = sum(1 for record in judged if record["status"] == "OK")
    worst = "OK" if judged else NOT_REQUIRED
    for record in judged:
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
            "state": _type_state([record["types"][backup_type]["state"] for record in required]),
            "worstAgeHours": max(ages) if ages else None,
        }

    failing = sorted((record for record in databases if record["status"] in ("CRITICAL", "WARNING")),
                     key=lambda record: (-_SEVERITY_RANK[record["status"]], record["database"]))
    reason = ""
    if failing:
        reason = (f"{len(failing)} of {eligible} database(s) outside policy — "
                  f"{failing[0]['database']}: {failing[0]['reason']}")
    elif unasked and not judged:
        reason = f"no backup is asked of its {unasked} database(s) (data/backup_policy.json)"
    summary = {
        "status": worst,
        "compliant": compliant,
        "eligible": eligible,
        "notRequired": unasked,
        "reason": reason,
        "byType": by_type,
        "collectedAt": max((record["as_of"] for record in databases), default=""),
        "worstDatabases": [record["database"] for record in failing[:8]],
        "kept": _kept_text(databases),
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
            "state": _type_state([record["data_backup"]["state"] for record in data_req]),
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
    if summary.get("status") == NOT_REQUIRED:
        return "Not required"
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
    """``(warn_hours, critical_hours)`` a restore point's age is held to on the restore page (2.1): a
    unit with log backups (SQL Server's log, PostgreSQL's WAL, Oracle's archivelogs) to the LOG rule - its
    recovery point moves with every log - and one without to the data backup rule, the newest full or diff.
    The same rules as the fleet page's, read from ``backup_policy.json``; ``None`` where the policy states none, or
    asks no backup of the database."""
    if not is_asked(policy, server_id=server_id, database=database, recovery_model="FULL" if has_log else "SIMPLE"):
        return None, None
    rule = _type_rule(policy or {}, server_id=server_id, database=database, backup_type="LOG") if has_log else (
        _data_backup_rule(policy or {}, server_id=server_id, database=database) or {})
    return as_float(rule.get("warn_hours")), as_float(rule.get("critical_hours"))
