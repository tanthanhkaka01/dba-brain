"""Switching a scheduled job off, on whichever engine owns it.

The operation the 2026-08-10 log-full outage needed and did not have. `OptimizeIndex_Weekly` has
taken 192.0.2.115 down five times in nine weeks,
and every time the only way to stop the next run was to reach a workstation, open SSMS and
untick a box. Disabling is the *safe* half of that emergency: it changes no data, it interrupts
nothing that is already running, and it is trivially reversible — which is exactly why it should
be reachable from a phone when the alternative is watching a volume fill.

**Why this is not in `sqlserver_emergency`.** That module is SQL Server by name and by every line
in it. A job is one of the few dangerous objects all three engines in this estate have, and they
disagree about what it *is*:

* **SQL Server** — one Agent, `msdb.dbo.sp_update_job @enabled = 0`.
* **Oracle** — two schedulers. `DBMS_SCHEDULER.DISABLE` for a modern job, `DBMS_JOB.BROKEN` for
  the older `DBMS_JOB` entries this estate still runs on its 8i/9i hosts. The `source` reported by
  ``list-jobs`` says which one owns a given name, and this module dispatches on it rather than
  guessing.
* **PostgreSQL** — nothing built in. `pg_cron` is the usual add-on (`UPDATE cron.job SET active`),
  and when it is absent that is reported as "there is no scheduler here", never as "no jobs".
* **MySQL** (ORD 516, E5) — events, `ALTER DEFINER = <its definer> EVENT ... DISABLE`. The definer is
  restated because a bare `ALTER EVENT` makes the login running it the definer: on the lab an
  event of `ord516_noproc@%` became `root@localhost`'s, and would have run with root's rights.

**Starting one now** (`start_job`, ORD 516 E5) is Oracle's here; SQL Server's Agent start stays in
`sqlserver_emergency`, which hands an Oracle request to this module. `DBMS_SCHEDULER.RUN_JOB` with
`use_current_session => FALSE` hands the job to the scheduler and returns; a `DBMS_JOB` entry gets
`NEXT_DATE(n, SYSDATE)`, which the job queue picks up - not `DBMS_JOB.RUN`, which runs the job in
the calling session until it ends, holding a phone action open for the whole run. pg_cron and MySQL
events have no run-now.

**Disable, not delete.** There is no `drop-job` here and there should not be: a dropped Agent job
takes its schedule, steps and history with it and no confirmation prompt makes that recoverable.
Disabling is the reversible action, so it is the one a phone gets.

**Running jobs are left alone, and the report says so.** Disabling does not stop the execution
already in flight — Agent and DBMS_SCHEDULER both let the current run finish — so a report that
said only "disabled" would let an operator believe they had stopped the thing filling their disk.
"""

from __future__ import annotations

from dbabrain.lib import errors
import re
from pathlib import Path
from typing import Any, Callable

from dbabrain.common import confirm, db_catalog, sql_run
from dbabrain.common.evidence import FAIL, OK, WARN, GateReport

__all__ = ["JobControlError", "disable_job", "start_job"]

#: Deliberately narrow, and for the same reason as the one in ``sqlserver_emergency``: these names
#: reach SQL after quoting, and refusing anything that has no business being in a job name is
#: cheaper to be sure of than the quoting is. Oracle's ``DBMS_JOB:123`` synthetic id is allowed
#: because ``list-jobs`` is what produced it.
_SAFE_JOB_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_ .$#:-]{0,127}$")

_DBMS_JOB_PREFIX = "DBMS_JOB:"


class JobControlError(errors.OperationFailed):
    """A user-facing failure: unknown target, unsupported engine, no such job."""


def _literal(value: str) -> str:
    """A SQL string literal. Doubling the quote is the whole escape in every engine here."""
    return "'" + str(value).replace("'", "''") + "'"


def disable_job(
    request: dict[str, Any],
    *,
    echo: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Disable one scheduled job by name, after confirming what it is.

    Looks before it asks, like every operation in this layer: the confirmation banner names the
    job's current enabled state, its owner and which scheduler owns it, because a prompt that says
    "disable X?" when X is already disabled teaches the operator that the prompt is noise.

    An already-disabled job is reported **OK, not FAIL** — the desired state is the actual state,
    and a retry after a Telegram timeout should not look like an error.
    """
    job = _job_name(request)

    lookup = dict(request)
    lookup["enabled_only"] = False
    try:
        listed = db_catalog.list_jobs(lookup)
    except db_catalog.DbCatalogError as exc:
        raise JobControlError(str(exc)) from exc

    target_id = str(listed["server_id"])
    db_type = str(listed["db_type"])
    report = GateReport("disable-job", target=f"{target_id}/{job}", echo=echo)
    report.note("target", {"server_id": target_id, "ip": listed.get("ip"),
                           "db_type": db_type, "job_name": job})

    match = next((row for row in listed["jobs"] if str(row.get("name") or "") == job), None)
    if match is None:
        report.add("job", FAIL,
                   f"no job named {job!r} on {target_id} ({db_type}). Nothing was changed. "
                   f"Run list-jobs to see the {listed['count']} job(s) that are there.")
        return report.to_dict(request.get("override") or ())

    source = str(match.get("source") or "")
    report.note("job", {"enabled": bool(match.get("enabled")), "owner": match.get("owner"),
                        "category": match.get("category"), "source": source})
    if not match.get("enabled"):
        # Not a failure: the desired state is already the actual state. Reported as OK and
        # non-blocking so a retry after a timeout does not look like an error.
        report.add("job", OK, f"{job!r} is already disabled on {target_id}. Nothing to do.",
                   blocking=False)
        return report.to_dict(request.get("override") or ())

    report.add("job", OK, f"{job!r} found, enabled, owner={match.get('owner') or 'unknown'}"
                          f"{', source=' + source if source else ''}")

    if request.get("dry_run"):
        report.add("dry-run", OK,
                   f"would disable {job!r} on {target_id} — nothing executed.")
        return report.to_dict(request.get("override") or ())

    if not confirm.authorize_operation(
            report, request, operation="disable-job", target_id=target_id,
            target_label=f"{target_id} — {db_type} job {job!r}",
            extra_effects=[f"{job!r} will not start on its schedule until it is re-enabled"]):
        return report.to_dict(request.get("override") or ())

    statement = _disable_statement(db_type, job, source, owner=str(match.get("owner") or ""))
    exec_request: dict[str, Any] = {
        # The same stated login the listing above used - rules R09, nothing is looked up.
        "target": request.get("target") or target_id,
        "connection": request.get("connection"),
        "sql": statement,
        "commit": True,
        "sql_access": request.get("sql_access"),
    }
    if db_type == "sqlserver":
        exec_request["database"] = "msdb"
    elif request.get("database_name") or request.get("database"):
        exec_request["database"] = request.get("database_name") or request.get("database")
    if request.get("timeout_seconds"):
        exec_request["timeout_seconds"] = request["timeout_seconds"]

    try:
        sql_run.run_sql(exec_request)
    except sql_run.SqlRunError as exc:
        hint = ""
        if db_type == "mysql" and ("SET_ANY_DEFINER" in str(exc) or "SET_USER_ID" in str(exc)):
            hint = (f" Keeping the event's definer ({match.get('owner')}) needs SET_ANY_DEFINER "
                    "(SET_USER_ID before 8.2) - without it the event would become this login's.")
        report.add("disable", FAIL, f"failed: {exc}{hint}")
        return report.to_dict(request.get("override") or ())

    report.add("disable", OK,
               f"{job!r} is disabled on {target_id}. It will not start on its schedule until it "
               "is re-enabled.", blocking=False)
    # Stated every time rather than only when a run is in flight: `list-jobs` reads the definition,
    # not the activity tables, so this module does not actually know whether one is running. An
    # unconditional, accurate sentence beats a conditional one built on a fact it does not have.
    report.add("running", WARN,
               "A run already in progress is NOT stopped by this — disabling only affects future "
               "schedules. Check the job's activity if something is running now.", blocking=False)
    return report.to_dict(request.get("override") or ())


def _job_name(request: Any) -> str:
    if not isinstance(request, dict):
        raise JobControlError("request must be a JSON object.")
    job = str(request.get("job_name") or request.get("job") or "").strip()
    if not job:
        raise JobControlError("job_name is required.")
    if not _SAFE_JOB_NAME.match(job):
        raise JobControlError(
            f"job_name={job!r} is not a plain job name. Letters, digits, space and "
            "_ . $ # : - only, up to 128 characters."
        )
    return job


def _scheduler_name(owner: str, job: str) -> str:
    """``"OWNER"."JOB"`` as a literal: a bare name is resolved in the login's own schema, so a DBA login
    reached nobody else's job - DBMS_SCHEDULER answered ORA-27476 (does not exist)."""
    if not owner:
        return _literal(job)
    return _literal('"' + owner.replace('"', '""') + '"."' + job.replace('"', '""') + '"')


def _mysql_event(job: str, owner: str) -> str:
    """``DEFINER = 'user'@'host' EVENT `schema`.`event```. A schema name holds no dot, so the first one
    splits the name list-jobs made."""
    schema, _dot, event = job.partition(".")
    if not event:
        raise JobControlError(f"{job!r} is not a MySQL event as list-jobs names it: schema.event.")
    user, _at, host = owner.rpartition("@")
    definer = f"DEFINER = {_literal(user)}@{_literal(host)} " if user else ""
    return definer + "EVENT `" + schema.replace("`", "``") + "`.`" + event.replace("`", "``") + "`"


def _disable_statement(db_type: str, job: str, source: str, *, owner: str = "") -> str:
    """The one statement that switches this job off, for the engine that owns it."""
    if db_type == "sqlserver":
        return f"EXEC msdb.dbo.sp_update_job @job_name = {_literal(job)}, @enabled = 0;"
    if db_type == "oracle":
        if source == "dbms_job" or job.startswith(_DBMS_JOB_PREFIX):
            job_number = job[len(_DBMS_JOB_PREFIX):].strip()
            if not job_number.isdigit():
                raise JobControlError(
                    f"{job!r} looks like a DBMS_JOB entry but carries no numeric id.")
            # BROKEN is DBMS_JOB's only "do not run this" switch; there is no enabled flag.
            return f"BEGIN DBMS_JOB.BROKEN({job_number}, TRUE); END;"
        return f"BEGIN DBMS_SCHEDULER.DISABLE({_scheduler_name(owner, job)}); END;"
    if db_type == "postgresql":
        return f"UPDATE cron.job SET active = false WHERE jobname = {_literal(job)};"
    if db_type == "mysql":
        return f"ALTER {_mysql_event(job, owner)} DISABLE"
    raise JobControlError(
        f"disable-job does not know engine {db_type!r}; supported: mysql, oracle, postgresql, sqlserver.")


def _read(request: dict[str, Any], sql: str) -> list[dict[str, Any]]:
    """One read with the request's own login, rows as lower-case dicts."""
    asked = {"target": request.get("target"), "connection": request.get("connection"), "sql": sql,
             "sql_access": request.get("sql_access")}
    if request.get("timeout_seconds"):
        asked["timeout_seconds"] = request["timeout_seconds"]
    try:
        result = sql_run.json_safe_result(sql_run.run_sql(asked))
    except sql_run.SqlRunError as exc:
        raise JobControlError(str(exc)) from exc
    columns = [str(name).lower() for name in result.get("columns") or []]
    return [dict(zip(columns, row)) for row in result.get("rows") or []]


def start_job(
    request: dict[str, Any],
    *,
    echo: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Start one Oracle job now, after looking at it - ORD 516, E5.

    Success means *handed to the scheduler*, never finished, as with the Agent. A job already
    running is refused (the scheduler would answer ORA-27478); a disabled scheduler job is started
    all the same - RUN_JOB runs it once, and the banner says it stays disabled - while a broken
    DBMS_JOB entry is refused, because the job queue never picks one up.
    """
    job = _job_name(request)
    lookup = dict(request)
    lookup["enabled_only"] = False
    try:
        listed = db_catalog.list_jobs(lookup)
    except db_catalog.DbCatalogError as exc:
        raise JobControlError(str(exc)) from exc
    target_id = str(listed["server_id"])
    db_type = str(listed["db_type"])
    if db_type != "oracle":
        raise JobControlError(f"start_job here starts an Oracle job; {target_id} is {db_type}.")
    report = GateReport("start-job", target=f"{target_id}/{job}", echo=echo)
    report.note("target", {"server_id": target_id, "ip": listed.get("ip"), "db_type": db_type,
                           "job_name": job})

    matches = [row for row in listed["jobs"] if str(row.get("name") or "") == job]
    if not matches:
        report.add("job", FAIL, f"no job named {job!r} on {target_id}. Nothing was started. Run list-jobs "
                                f"to see the {listed['count']} job(s) that are there.")
        return report.to_dict(request.get("override") or ())
    if len(matches) > 1:
        owners = ", ".join(sorted(str(row.get("owner") or "") for row in matches))
        report.add("job", FAIL, f"{len(matches)} schemas have a job named {job!r} ({owners}); which one is "
                                "meant cannot be told from the name. Nothing was started.")
        return report.to_dict(request.get("override") or ())
    match = matches[0]
    owner = str(match.get("owner") or "")
    source = str(match.get("source") or "")
    enabled = bool(match.get("enabled"))
    report.note("job", {"enabled": enabled, "owner": owner, "source": source})

    if source == "dbms_job" or job.startswith(_DBMS_JOB_PREFIX):
        number = job[len(_DBMS_JOB_PREFIX):].strip()
        if not number.isdigit():
            raise JobControlError(f"{job!r} looks like a DBMS_JOB entry but carries no numeric id.")
        if not enabled:
            report.add("job", FAIL, f"{job!r} is broken: the job queue does not run a broken DBMS_JOB "
                                    "entry. Nothing was started.")
            return report.to_dict(request.get("override") or ())
        running = _read(request, f"SELECT COUNT(*) AS n FROM dba_jobs_running WHERE job = {number}")
        statement = f"BEGIN DBMS_JOB.NEXT_DATE({number}, SYSDATE); END;"
    else:
        running = _read(request, "SELECT COUNT(*) AS n FROM dba_scheduler_running_jobs WHERE owner = "
                                 f"{_literal(owner)} AND job_name = {_literal(job)}")
        statement = (f"BEGIN DBMS_SCHEDULER.RUN_JOB({_scheduler_name(owner, job)}, "
                     "use_current_session => FALSE); END;")
    if running and int(running[0].get("n") or 0):
        report.add("job", FAIL, f"{job!r} is running now on {target_id}. Nothing was started - a second "
                                "run is not what the scheduler does.")
        return report.to_dict(request.get("override") or ())
    report.add("job", OK, f"{job!r} found, owner={owner or 'unknown'}, source={source}, "
                          f"{'enabled' if enabled else 'DISABLED - it runs once now and stays disabled'}, "
                          "not running")

    if request.get("dry_run"):
        report.add("dry-run", OK, f"would run {statement} — nothing executed.")
        return report.to_dict(request.get("override") or ())
    if not confirm.authorize_operation(
            report, request, operation="start-job", target_id=target_id,
            target_label=f"{target_id} — oracle job {job!r}",
            extra_effects=[f"{job!r} runs now, outside its schedule"]):
        return report.to_dict(request.get("override") or ())

    exec_request: dict[str, Any] = {"target": request.get("target") or target_id,
                                    "connection": request.get("connection"), "sql": statement,
                                    "commit": True, "sql_access": request.get("sql_access")}
    if request.get("timeout_seconds"):
        exec_request["timeout_seconds"] = request["timeout_seconds"]
    try:
        sql_run.run_sql(exec_request)
    except sql_run.SqlRunError as exc:
        report.add("start", FAIL, f"failed: {exc}")
        return report.to_dict(request.get("override") or ())
    report.add("start", OK, f"{job!r} handed to the {'job queue' if source == 'dbms_job' else 'scheduler'} "
                            f"on {target_id}: started, not finished.", blocking=False)
    return report.to_dict(request.get("override") or ())
