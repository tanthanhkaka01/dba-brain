"""A backup run from the store: step 0 reads its kind's list, every step is a row of ``run_steps`` (2.5.0, item
2.2.0.5, S5).

The operator, 2026-12-17: *each backup and each restore has its list of steps, kept in the DB - backup full is one,
backup diff another, backup log another*. A backup no longer holds its steps in code. Step 0 (:func:`plan`) finds the
one kind of the store whose match the job holds - its engine, its stated ``level`` and an Oracle entry's method, never
its name (Q10) - opens the catalog's run, asks each step's plan form (``steps.plan_kind``), names each step from its
plan and writes one ``run_steps`` row per step: ``done`` for step 0, ``planned`` or ``off`` (with the field that
switches it off) for the rest. A plan that answers ``refused``, or a step whose function has no run in this version,
refuses the run at step 0, by name, and nothing runs on the host.

Then the workflow runs each row in its order: the rows of the backup itself through the registry
(:func:`run_process_started`, :func:`run_backup_started`, :func:`run_backup_done` - each one row's work, answering the
declared ``output_run_step``), and the repository's rows by the offload, which reads them back from the store
(:func:`steps_of`) when it carries them out - in the same pass, or in a later one. Each row goes ``running``, then
``done`` or ``failed`` with whether a failure there can be recovered. Nothing here says a step's number or its title:
both are the row's.
"""

from __future__ import annotations

import json
import socket
import string
from dataclasses import dataclass, field
from typing import Any

from dbabrain.backup_restore import backup_messages as BM
from dbabrain.db import flow_steps as FS
from dbabrain.db.store_base import utc_now_text
from dbabrain.lib import cleanup_retention, errors
from dbabrain.lib.declared import declared



class BackupFlowError(errors.RequestError):
    """A backup that cannot follow its kind's list as the store and its plan state it - named, never guessed."""


@dataclass
class BackupSteps:
    """One backup run's rows: what step 0 planned, each moved on as it runs - read back by the pass that carries out
    the repository's (:func:`steps_of`)."""

    catalog: Any
    backup_run_id: int
    kind_code: str
    rows: list[dict[str, Any]]
    #: False for a run taken before 2.5.0: its kind's list read to say its steps, nothing written for it.
    stored: bool = True

    def row(self, function: str) -> dict[str, Any] | None:
        """The row whose step runs ``function`` - ``None`` when the kind lists none."""
        return next((row for row in self.rows if row["function"] == function), None)

    def runs(self, function: str) -> bool:
        """Whether the kind lists ``function`` and the entry does not switch it off."""
        row = self.row(function)
        return row is not None and row["state"] != "off"

    @property
    def last(self) -> dict[str, Any]:
        return self.rows[-1]

    def set(self, function: str, state: str, **values: Any) -> None:
        """Move the row of ``function`` on - a row the kind does not list, one switched off, or one a later run closed
        (``recovered``, ``abandoned``) has nothing to move."""
        row = self.row(function)
        if row is None or row["state"] == "off" or row["state"] in FS.CLOSING_STATES:
            return
        if not self.stored:
            row["state"] = state
            return
        with self.catalog.connect() as conn:
            FS.set_run_step(conn, row["run_step_id"], state=state, now=utc_now_text(), **values)
        row["state"] = state


@dataclass
class BackupRun:
    """One backup run going through its rows, and what each left for the next."""

    item: Any
    steps: BackupSteps
    tell: Any
    started_at: str
    job_run_id: int
    run_job: Any = None
    after_backup: Any = None
    #: ``recover(found, by_run_id=..., begins=...)``: earlier runs' open steps carried on
    #: (``backup_recover.carry_on``).
    recover: Any = None
    #: What was decided before this run about the full it stands on (``lost_full``): its step 1's lines, and the
    #: declared ``output_full_bases`` its ``backup_recover_full`` row keeps.
    noted: tuple[str, ...] = ()
    bases: dict[str, Any] | None = None
    outcome: Any = None
    chain: dict[str, Any] | None = None
    level: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Step 0 - the kind's list, planned and written
# --------------------------------------------------------------------------- #
def _value_of(job: Any) -> Any:
    """The job's stated value of a field a kind matches on - its ``db_type`` read as the engine it names (``postgres``
    is ``postgresql``, ``lib.cleanup_retention``), the rest as stated; ``""`` where it states none."""
    def value_of(name: str) -> str:
        value = str(getattr(job, name, "") or "").strip()
        return cleanup_retention.ENGINE_ALIASES.get(value.lower(), value.lower()) if name == "db_type" else value
    return value_of


def required_catalog(catalog: Any, *, label: str) -> Any:
    """The backup catalog a backup runs on - refused by name when none is open: its kind's list of steps is kept
    there, and every step is recorded in it."""
    if catalog is None or not hasattr(catalog, "connect"):
        why = getattr(catalog, "reason", "") if catalog is not None else ""
        raise BackupFlowError(f"backup {label}: no backup catalog is open{f' ({why})' if why else ''} - a backup runs "
                              "the list of steps its kind keeps there and records each step in it. Nothing ran on the "
                              "host.")
    return catalog


def kind_of(job: Any, catalog: Any) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """The job's kind and the live steps - refused by name when the job states no level, or matches no kind or two."""
    from dbabrain.backup_restore import backup as B

    # A job that leaves a field deciding its run to a default is refused before anything else (0.39.0, 1.366) - its
    # level among them: the kind is read from it.
    B.require_job_stated(job)
    catalog = required_catalog(catalog, label=job.label)
    catalog.initialize()
    with catalog.connect() as conn:
        return (FS.kind_of(conn, app="backup", value_of=_value_of(job), where=f"backup {job.label}"),
                FS.live_steps(conn))


def planned_rows(job: Any, *, catalog: Any, kind: dict[str, Any],
                 live: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Every step of the kind planned and named - read only: what step 0 writes, and what a dry run says. A step whose
    function has no run in this version is ``refused``: a run never reaches a step it cannot carry out."""
    from dbabrain.backup_restore import steps as S

    context = S.StepContext(app="backup", kind=kind["code"], level=kind["level"], entry=job,
                            fields=S.backup_fields(job), catalog=catalog, steps=len(kind["steps"]))
    rows = []
    for item in S.plan_kind(context, kind["steps"], live):
        plan, step = item["plan"], live[item["step"]]
        where = f"backup {job.label}, step {item['number']} ({item['step']})"
        if plan["state"] == "planned" and S.STEP_FUNCTIONS[plan["step_function"]].run is None:
            plan = {**plan, "state": "refused",
                    "reason": f"the step function {plan['step_function']} has no run in this version"}
        if plan["state"] == "refused" and step["off_by"]:
            # The field that would switch it off, where the list lets one: the operator's choice, never made here.
            plan = {**plan, "reason": f"{plan['reason']} - it runs unless the entry states "
                                      f"{' or '.join(step['off_by'])} false"}
        name = (step["name"] if plan["state"] == "refused" else off_name(step["name"]) if plan["state"] == "off"
                else S.step_name(step["name"], plan["facts"], where=where))
        rows.append({"number": int(item["number"]), "step": item["step"], "function": plan["step_function"],
                     "name": name, "state": plan["state"], "off_field": plan["off_field"],
                     "off_value": plan["off_value"], "reason": plan["reason"], "plan": plan})
    return rows


def off_name(template: str) -> str:
    """A step the entry switches off acts on nothing, so its name says each of its fields by the field's own name
    (``Copy to repository started``) - an entry with no repository has none to name, and none is guessed."""
    return " ".join("".join(text + (field.replace("_", " ") if field else "")
                            for text, field, _spec, _conv in string.Formatter().parse(template)).split())


def plan(job: Any, *, catalog: Any, clock: Any, job_run_id: int) -> BackupSteps:
    """Step 0: the kind's list read, the catalog's run opened, each step planned, named and written as a row of it. A
    refusal before the run is opened (no level, no kind) raises with nothing written; one after writes step 0
    ``failed`` with why and ends the run ``ERROR``. Either way nothing ran on the host."""
    from dbabrain.lib.version import __version__

    kind, live = kind_of(job, catalog)
    run_id = catalog.start_backup_run(
        clock=clock, backup_id=job.backup_id, job_run_id=int(job_run_id), server_id=job.server_id,
        engine=_value_of(job)("db_type"), level=job.level, node_host=socket.gethostname(), app_version=__version__)
    now = utc_now_text()
    zero = next(item for item in kind["steps"] if item["number"] == FS.PLAN_NUMBER)
    try:
        rows = planned_rows(job, catalog=catalog, kind=kind, live=live)
        refused = [row for row in rows if row["state"] == "refused"]
        if refused:
            raise BackupFlowError("; ".join(f"backup {job.label}, step {row['number']} ({row['name']}): "
                                            f"{row['reason']}" for row in refused))
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"[:2000]
        with catalog.connect() as conn:
            FS.write_run_steps(conn, kind=kind, backup_run_id=run_id, now=now, rows=[{
                "number": FS.PLAN_NUMBER, "step": zero["step"], "name": live[zero["step"]]["name"], "state": "failed",
                "error_text": error, "started_at": now, "ended_at": now}])
        catalog.finish_backup_run(run_id, status="ERROR", error_text=error)
        raise
    with catalog.connect() as conn:
        ids = FS.write_run_steps(conn, kind=kind, backup_run_id=run_id, now=now, rows=[
            {**row, "state": "done" if row["number"] == FS.PLAN_NUMBER else row["state"],
             **({"result": row["plan"]["facts"], "started_at": now, "ended_at": now}
                if row["number"] == FS.PLAN_NUMBER else {})} for row in rows])
    for row, run_step_id in zip(rows, ids):
        row["run_step_id"] = run_step_id
        if row["number"] == FS.PLAN_NUMBER:
            row["state"] = "done"
    return BackupSteps(catalog=catalog, backup_run_id=run_id, kind_code=kind["code"], rows=rows)


def plan_said(catalog: Any) -> dict[str, Any]:
    """Step 0 as a refusal says it: its number and the name the store gives it - the name of its step function
    where the store cannot be read (no catalog open is itself a refusal that must still be said)."""
    try:
        with catalog.connect() as conn:
            step = next(step for step in FS.live_steps(conn).values() if step["step_function"] == FS.PLAN_FUNCTION)
        return {"number": FS.PLAN_NUMBER, "name": step["name"]}
    except Exception:  # noqa: BLE001 - the refusal is said whatever the store answers
        return {"number": FS.PLAN_NUMBER, "name": FS.PLAN_FUNCTION}


def step_said(catalog: Any, function: str) -> dict[str, Any]:
    """A step no run holds - an entry's repository upkeep in a pass that copied no backup: said by the name the
    store gives its function, with no number (it is no run's)."""
    with catalog.connect() as conn:
        step = next(step for step in FS.live_steps(conn).values() if step["step_function"] == function)
    return {"number": None, "name": step["name"], "function": function}


def steps_of(catalog: Any, backup_run_id: int) -> BackupSteps | None:
    """A backup run's rows as its step 0 wrote them and its steps moved them since - ``None`` for a run from before
    2.5.0, which holds none: nothing is invented for it."""
    with catalog.connect() as conn:
        held = FS.run_steps_of(conn, backup_run_id=int(backup_run_id))
    if not held:
        return None
    rows = []
    for row in held:
        plan = json.loads(row["plan_json"]) if row["plan_json"] else None
        rows.append({"number": int(row["number"]), "step": row["step_code"], "name": row["name"],
                     "function": (plan or {}).get("step_function") or row["step_code"], "state": row["state"],
                     "off_field": row["off_field"], "off_value": row["off_value"],
                     "reason": (plan or {}).get("reason"), "plan": plan, "run_step_id": int(row["run_step_id"]),
                     "recoverable": row["recoverable"]})
    return BackupSteps(catalog=catalog, backup_run_id=int(backup_run_id), kind_code=str(held[0]["kind_code"]),
                       rows=rows)


def steps_of_run(catalog: Any, run: dict[str, Any], jobs: Any) -> BackupSteps:
    """The rows an offload pass carries out for a backup run: those its step 0 wrote, or - for a run taken before
    2.5.0, which holds none - its kind's list read now, through the entry's job of the run's level, to say its steps
    by; nothing is written for such a run (nothing it did is invented). A run whose level no job of its entry takes
    any more is refused by name."""
    held = steps_of(catalog, int(run["backup_run_id"]))
    if held is not None:
        return held
    job = next((job for job in jobs if getattr(job, "level", "") and job.level == run.get("level")), None)
    if job is None:
        raise BackupFlowError(f"backup run {run['backup_run_id']} of {run.get('backup_id')} was taken before 2.5.0 "
                              f"at level {run.get('level')!r}, and no job of its entry states that level - its "
                              "repository steps cannot be named; state the job's level.")
    kind, live = kind_of(job, catalog)
    rows = planned_rows(job, catalog=catalog, kind=kind, live=live)
    return BackupSteps(catalog=catalog, backup_run_id=int(run["backup_run_id"]), kind_code=kind["code"], rows=rows,
                       stored=False)


def close_orphans(catalog: Any, store: Any, backup_id: str, *, prefixes: tuple[str, ...]) -> list[int]:
    """A step of the entry's runs left ``running`` while no process of the entry runs - its backup jobs and its
    offload all ended (a container replaced, a process killed): ``failed`` with why, never left running for ever
    (the plan's UC-239-TC19). ``prefixes``: the job codes of the entry's processes. The runs it closed steps of."""
    try:
        running = [row for prefix in prefixes for row in store.fetch_running_job_runs(prefix)]
    except Exception:  # noqa: BLE001 - not proven ended is not ended: nothing is closed, the next pass reads again
        return []
    if running:
        return []
    with catalog.connect() as conn:
        return FS.close_running_backup_steps(
            conn, backup_id=backup_id, now=utc_now_text(),
            error_text="its process ended without reporting - no run of the entry was going when the next pass read "
                       "it (a process killed, a container replaced)")


# --------------------------------------------------------------------------- #
# The run functions - each one row's work, each answering the declared output_run_step
# --------------------------------------------------------------------------- #
@declared(answers=FS.RUN_STEP_ANSWER)
def run_process_started(run: BackupRun, row: dict[str, Any]) -> dict[str, Any]:
    """Step 1: says the run and every step after it, as step 0 planned them."""
    item = run.item
    run.tell("START", BM.process_started(item, row, run.steps.rows, started_at=run.started_at, noted=run.noted),
             message=f"{item.label} started.")
    return FS.step_answer(row, {"backup_id": item.backup_id, "kind": run.steps.kind_code, "steps": len(run.steps.rows)})


@declared(answers=FS.RUN_STEP_ANSWER)
def run_backup_started(run: BackupRun, row: dict[str, Any]) -> dict[str, Any]:
    """The backup on its server: said, then the script run and its run written into the catalog's row step 0 opened.
    What it answered is the next row's to judge; this row fails only where nothing ran on the server - the host or
    its login refused before the script could start (section 5.2, step 2: no file, not recoverable)."""
    item = run.item
    run.tell("BACKUP_START", BM.backup_started(item, row))
    run.outcome = run.run_job(backup_run_id=run.steps.backup_run_id)
    result = run.outcome.result
    if run.outcome.stopped:
        raise StepNotRecoverable(f"backup {item.label}: stopped by the operator (backup-stop)")
    run.chain, run.level = run.after_backup(run.outcome)
    if result.status != "done" and result.exit_code is None and not (run.outcome.catalog_summary or {}).get("files"):
        raise StepNotRecoverable(f"backup {item.label}: the backup did not start on {item.server_id} - "
                                 f"{' '.join(str(result.error_text or 'failed').split())[:600]}")
    return FS.step_answer(row, {"server_id": item.server_id, "exit_code": result.exit_code})


class StepNotRecoverable(BackupFlowError):
    """A step that wrote nothing usable: no later backup carries it on (section 5.2, steps 2 and 3 (a))."""

    mends_by_rerun = False


def done_recoverable(outcome: Any) -> str:
    """Whether a backup that ended badly at its step 3 can be recovered by a later backup (section 5.2): yes where its
    files are on disk and only their proof or their record is missing - a hash cut short (b), a catalog that could
    not be written (c); no where the engine wrote nothing usable (a)."""
    summary = outcome.catalog_summary
    if summary is None:
        # Never recorded: carried on only where it wrote files, which its kept receipt names (S6).
        return "yes" if outcome.result.files else FS.NOT_RECOVERABLE
    if summary.get("files") and any(str(name).endswith("(hash_failed)") for name in summary.get("unverified") or []):
        return "yes"
    return FS.NOT_RECOVERABLE


@declared(answers=FS.RUN_STEP_ANSWER)
def run_backup_done(run: BackupRun, row: dict[str, Any]) -> dict[str, Any]:
    """Step 3: the backup's end said - when, its files, its findings - BEFORE its job's row closes, so no copy is told
    ahead of it. A backup that failed fails this row, recoverable as :func:`done_recoverable` reads it."""
    item, outcome = run.item, run.outcome
    result = outcome.result
    run.tell("END" if result.status == "done" else "ERROR",
             BM.backup_done(item, row, result=result, started_at=run.started_at, finished_at=outcome.finished_at,
                            catalog_summary=outcome.catalog_summary, scrub=outcome.scrub, anomalies=outcome.anomalies,
                            markers=outcome.markers, server_metadata=outcome.metadata.get("server_metadata"),
                            chain=run.chain, lockdown=outcome.metadata.get("lockdown"),
                            chain_broken=outcome.metadata.get("chain_broken")),
             metadata=outcome.metadata, level=run.level, message=outcome.message, duration_ms=result.duration_ms,
             error_text=result.error_text, finished_at=outcome.finished_at)
    if result.status != "done":
        error = BackupFlowError(f"backup {item.label}: {' '.join(str(result.error_text or 'failed').split())[:600]}")
        error.recoverable = done_recoverable(outcome)
        error.result = outcome.receipt
        raise error
    # A backup that is done was recorded: its catalog summary counts what it wrote (``record_in_catalog``).
    summary = outcome.catalog_summary
    return FS.step_answer(row, {"server_id": item.server_id, "files": int(summary["files"]),
                         "verified": int(summary["verified"])})


class RecoveryFailed(BackupFlowError):
    """A recover step that could not read or carry on what earlier runs left: its row fails, said - and tonight's
    backup goes on (Q4, the operator: *a recover step stops its recovery and the backup goes on - never held back*).
    ``said``: its own end already named each run it could not carry on."""

    def __init__(self, text: str, *, said: bool = False) -> None:
        super().__init__(text)
        self.said = said


@declared(answers=FS.RUN_STEP_ANSWER)
def run_recover(run: BackupRun, row: dict[str, Any]) -> dict[str, Any]:
    """A recover step (``backup_recover_full`` / ``_diff`` / ``_log``): the open recoverable steps of earlier runs of
    its level on the job's server (``FS.open_backup_steps``) - said, carried on oldest first
    (``backup_recover.carry_on``), and what became of each run said. Said only when something is done for one of them:
    a LOG runs every few minutes, and a run that only waits (its pause, its entry switched off) is in step 1's plan and
    on this row, not in a message each time.
    An earlier run whose recovery failed stays open and fails this row, said; the others are carried on and tonight's
    backup goes on (Q4)."""
    item = run.item
    level = row["plan"]["facts"]["level"]
    function = row["function"].upper()
    try:
        with run.steps.catalog.connect() as conn:
            found = [step for step in FS.open_backup_steps(conn, server_id=str(item.server_id), level=level)
                     if int(step["backup_run_id"]) != run.steps.backup_run_id]
    except Exception as exc:  # noqa: BLE001 - its own failure, never tonight's backup's
        raise RecoveryFailed(f"backup {item.label}: the open steps of earlier {level} runs could not be read - "
                             f"{type(exc).__name__}: {exc}") from exc
    carried: list[Any] = []
    told: list[str] = []

    def begins() -> None:
        if not told:
            told.append(function)
            run.tell(f"{function}_START", BM.recover_started(item.backup_id, row, found))

    if found:
        try:
            carried = run.recover(found, by_run_id=run.steps.backup_run_id, begins=begins)
        except Exception as exc:  # noqa: BLE001 - its own failure, never tonight's backup's
            raise RecoveryFailed(f"backup {item.label}: the open steps of earlier {level} runs could not be carried on "
                                 f"- {type(exc).__name__}: {exc}") from exc
        if told:
            run.tell(f"{function}_DONE", BM.recover_done(item.backup_id, row, carried),
                     level="logging" if all(one.outcome == "recovered" for one in carried) else "warning")
    failed = [one for one in carried if one.outcome == "failed"]
    if failed:
        raise RecoveryFailed("; ".join(f"run {one.backup_run_id}: {one.why}" for one in failed), said=True)
    return FS.step_answer(row, {"level": level, "open_steps": len(found),
                         "runs": sorted({int(step["backup_run_id"]) for step in found}),
                         **({"bases": run.bases["databases"]} if run.bases is not None and level == "full" else {}),
                         **{outcome: [one.backup_run_id for one in carried if one.outcome == outcome]
                            for outcome in ("recovered", "left", "abandoned")}})


# --------------------------------------------------------------------------- #
# A dry run - step 0 alone
# --------------------------------------------------------------------------- #
def dry_rows(job: Any, *, catalog: Any) -> list[str]:
    """Step 0 alone, read only: the kind's steps planned and named, each as step 1 would list it - nothing opened,
    written or run."""
    from dbabrain.backup_restore.restore_messages import row_said

    kind, live = kind_of(job, catalog)
    rows = planned_rows(job, catalog=catalog, kind=kind, live=live)
    refused = [row for row in rows if row["state"] == "refused"]
    if refused:
        raise BackupFlowError("; ".join(f"step {row['number']} ({row['name']}): {row['reason']}" for row in refused))
    return [row_said(row) for row in rows if row["number"] != FS.PLAN_NUMBER]


# --------------------------------------------------------------------------- #
# The backup's own rows, in their order
# --------------------------------------------------------------------------- #
#: The step functions this module runs row by row; the rows after them are the repository's, carried out by the
#: offload (``workflow._offload``), which reads them by their function. A set of functions, never a list of steps:
#: their order and numbers are the kind's.
OWN_RUNS = (run_process_started, run_recover, run_backup_started, run_backup_done)


def run_own_rows(run: BackupRun) -> dict[str, Any] | None:
    """Every row of the backup itself, in the kind's order, up to the first the offload carries out: each
    ``running``, then ``done`` or ``failed`` with whether it can be recovered. ``None`` when every one was done; else
    the row a failure stopped the run at and why (``{"row", "error"}``) - the rows after it stay ``planned``."""
    from dbabrain.backup_restore import steps as S

    for row in run.steps.rows:
        if row["number"] == FS.PLAN_NUMBER or row["state"] == "off":
            continue
        do = S.runnable(row["function"], where=f"backup {run.item.label}, step {row['number']}")
        if do not in OWN_RUNS:
            return None
        run.steps.set(row["function"], "running", started=True)
        try:
            answer = do(run, row)
        except RecoveryFailed as exc:
            # Its recovery stops; tonight's backup goes on (Q4). Nothing of this row is for a later run: the earlier
            # runs' own rows stay open, and the next recover step reads them itself.
            run.steps.set(row["function"], "failed", ended=True, error_text=" ".join(str(exc).split())[:2000],
                          recoverable=FS.NOT_RECOVERABLE)
            if not exc.said:
                run.tell(f"{row['function'].upper()}_ERROR", BM.recover_failed(run.item.backup_id, row, str(exc)))
            continue
        except Exception as exc:  # noqa: BLE001 - the run stops at its row; the workflow says it
            error = " ".join(f"{type(exc).__name__}: {exc}".split())[:2000]
            recoverable = (FS.NOT_RECOVERABLE if getattr(exc, "mends_by_rerun", True) is False
                           else getattr(exc, "recoverable", None))
            run.steps.set(row["function"], "failed", ended=True, error_text=error,
                          **({"recoverable": recoverable} if recoverable else {}),
                          **({"result": exc.result} if getattr(exc, "result", None) else {}))
            return {"row": row, "error": error}
        run.steps.set(row["function"], "done", ended=True, result=answer["facts"])
    return None
