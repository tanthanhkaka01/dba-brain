"""A restore run from the store: step 0 reads its kind's list, every step is a row of ``run_steps`` (2.5.0).

Each kind of restore has its list of steps, kept in the runtime store. A restore no longer holds its steps in code.
Step 0 (:func:`plan`) finds the one kind of the store whose match the entry holds (``flow_steps.kind_of``), asks
each of its steps' plan forms (``steps.plan_kind``), names each step from its plan (``steps.step_name`` - a step
that applies files is named by the file types it applies) and writes one ``run_steps`` row per step: ``done`` for
step 0, ``planned`` or ``off`` (with the field that switches it off) for the rest. A plan that answers ``refused``
refuses the run at step 0, by name, and nothing runs.

Then each row runs in its order (:func:`run_restore`): an ``off`` row is said with its field and value; any other is
``running``, then ``done`` with what its function answered (the declared ``output_run_step``) or ``failed`` with why.
The functions are this module's ``run_*`` - each one step's work, done through ``restore_by_id``'s primitives - and
``steps.STEP_FUNCTIONS`` names them. Nothing here says a step's number or its title: both are the row's.

A run that fails says which plain files it left on the target (:func:`left_behind`): the copies it staged and did
not delete - the next run of the restore_id that works deletes them.
"""

from __future__ import annotations

import json
import posixpath
import time
from dataclasses import dataclass, field, replace
from typing import Any

from dbabrain.backup_restore import restore_by_id as R
from dbabrain.backup_restore import restore_messages as M
from dbabrain.backup_restore.copy_gate import record_run
from dbabrain.db import flow_steps as FS
from dbabrain.lib import cleanup_retention, errors
from dbabrain.lib import integrity as restore_integrity
from dbabrain.lib.declared import declared
from dbabrain.db.store_base import utc_now_text

#: What each apply step function applies: the planner's operations it runs, in their order. Its plan form names it by
#: the file types of these operations' files (``steps._applies``), so the name and the work are one table.
APPLIES = {
    "restore_full": ("restore-full",),
    "restore_diff": ("restore-diff",),
    "restore_log": ("restore-log",),
    "restore_chain": R._CHAIN_STEPS,
    "restore_import": ("restore-full",),
}
#: The planner's operation the check step runs.
CHECK_OPERATION = "verify-restore"
#: What a planner's list holds beside its operations: said or held, never run as a step of their own.
_NOT_OPERATIONS = ("expect", "continued")


#: A row whose step is mended by correcting its record, never by running again (step 11).
BY_CORRECTION = "by_correction"
#: A step's ``recovered_by`` where a failure there leaves nothing done - the plan and the start: the next run
#: plans again from step 0, and a run that failed there is not one a rerun reads.
NOTHING_DONE = "none"
#: The step that runs again when a run carries an earlier one on: a copy only matches the files already proven on
#: the target, and the steps after it read what it answers - the plain files it staged.
RERUN_ON_CARRY = ("restore_copy",)
#: The runs of a restore entry: a restore and a copy only both stage its files on the target.
RUN_ACTIONS = (restore_integrity.ACTION_RESTORE, restore_integrity.ACTION_COPY_ONLY)


class RestoreFlowError(errors.RequestError):
    """A restore that cannot follow its kind's list as the store and its plan state it - named, never guessed."""


class FactsRefused(R.RestoreByIdError):
    """A step refused by what its files are, not by how it went: running the restore again on the same backups gives
    the same refusal, so its row is recorded not recoverable."""

    mends_by_rerun = False


@dataclass
class RestoreRun:
    """One restore run going through its rows: what step 0 planned and what each step left for the next."""

    prep: Any
    catalog: Any
    kind: dict[str, Any]
    restore_run_id: int
    job_run_id: int | None
    say: Any
    runs: list[tuple[int, bool]]
    rows: list[dict[str, Any]]
    functions: dict[int, str]
    resume: dict[str, dict[str, Any]]
    transferred: dict[str, Any] | None = None
    target_host: Any = None
    certificate: dict[str, Any] | None = None
    steps: list[dict[str, Any]] | None = None
    chain_of_step: dict[int, list[int]] = field(default_factory=dict)
    file_types: dict[int, list[str]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    results: list[dict[str, Any]] = field(default_factory=list)
    verify: dict[str, Any] | None = None
    expects: list[dict[str, Any]] = field(default_factory=list)
    landed: list[dict[str, Any]] = field(default_factory=list)
    continued: list[dict[str, Any]] = field(default_factory=list)
    summary: str = ""
    cleaned: dict[str, Any] | None = None
    recovery: Recovery = field(default_factory=lambda: Recovery())


@dataclass
class Recovery:
    """What step 0 does about the last earlier run of the restore_id that did work: carry it on from its first
    open row, start afresh over it, or refuse this run."""

    previous: int | None = None
    #: The row this run carries the earlier one on from; the rows before it that run did are carried, not repeated.
    carry_from: int | None = None
    #: Why the earlier run's open rows are abandoned - this run starts afresh over a changed chain.
    abandon: str = ""
    #: Why this run is refused at step 0 - the earlier run is not carried on, and the same chain would meet it again.
    refused: str = ""


# --------------------------------------------------------------------------- #
# Step 0 - the kind's list, planned and written
# --------------------------------------------------------------------------- #
def _value_of(prep: Any) -> Any:
    """The entry's stated value of a field a kind matches on - its ``db_type`` read as the engine it names
    (``postgres`` is ``postgresql``, ``lib.cleanup_retention``), the rest as stated; ``""`` where it states none."""
    def value_of(name: str) -> str:
        value = str(getattr(prep.job, name, "") or "").strip()
        return cleanup_retention.ENGINE_ALIASES.get(value.lower(), value.lower()) if name == "db_type" else value
    return value_of


def required_catalog(catalog: Any, *, restore_id: str) -> Any:
    """The backup catalog a restore runs on - refused by name when none is open: its kind's list of steps is kept
    there, and every step is recorded in it. A run never goes on without one."""
    if catalog is None:
        raise RestoreFlowError(f"restore {restore_id}: no backup catalog is open - a restore runs the list of steps its "
                               "kind keeps there and records each step in it. Nothing was copied or restored.")
    return catalog


def _kind(prep: Any, catalog: Any) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    where = f"restore {prep.restore_id}"
    catalog = required_catalog(catalog, restore_id=prep.restore_id)
    catalog.initialize()
    with catalog.connect() as conn:
        return FS.kind_of(conn, app="restore", value_of=_value_of(prep), where=where), FS.live_steps(conn)


def chain_ahead(prep: Any, catalog: Any) -> list[dict[str, Any]] | None:
    """The chain the run will apply, read before anything is copied: what step 0 names each apply step by. ``None``
    for a copy only - it applies nothing. Onto another machine: the files the copy would bring, as
    ``restore_script.plan_transfer`` reads them (read only), typed by the catalog. In place: the planner's own dry
    run over the folder the target reads."""
    from dbabrain.backup_restore import steps as S

    if prep.copy_only:
        return None
    if prep.remote:
        from dbabrain.backup_restore.backup import resolve_ssh_target
        from dbabrain.backup_restore.restore_script import plan_transfer
        from dbabrain.lib.repository_keys import SUFFIX

        job = prep.job
        source = resolve_ssh_target(job.server_id, label=job.label, data_dir=prep.data_dir)
        target = resolve_ssh_target(job.target_server_id, label=job.label, data_dir=prep.data_dir)
        planned = plan_transfer(job, source=source, target=target, data_dir=prep.data_dir, key=prep.key,
                                key_base64=prep.key_base64, point_in_time=prep.point_in_time, catalog=catalog)
        if planned.get("would_refuse"):
            raise RestoreFlowError(f"restore {prep.restore_id}: the copy would be refused - "
                                   + "; ".join(str(why) for why in planned["would_refuse"]))
        # In the order the one choice applies them, not the order the copy lists them.
        paths = R.in_line_order(job, catalog, prep.point_in_time, [str(item["path"]) for item in planned["files"]])
        plain = [path[: -len(SUFFIX)] if path.endswith(SUFFIX) else path for path in paths]
        known = catalog.backup_file_facts(server_id=str(job.server_id), file_names=sorted(
            {restore_integrity.catalog_name(path) for path in plain}))
        return S.chain_of_files(paths, engine=prep.engine, known=known)
    planned_steps = prep.planner(prep.job, prep.secrets, point_in_time=prep.point_in_time, host=prep.host,
                                 data_dir=prep.data_dir, dry_run=True,
                                 **({"catalog": catalog} if prep.engine in ("oracle", "postgresql", "postgres", "sqlserver")
                                    else {}))
    return S.chain_of_planner(planned_steps, engine=prep.engine)


def planned_rows(prep: Any, *, catalog: Any, kind: dict[str, Any], live: dict[str, dict[str, Any]],
                 chain: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Every step of the kind planned and named - read only: what step 0 writes, and what a dry run says. Each:
    ``number``, ``step``, ``function``, ``name``, ``state`` (planned | off | refused), ``off_field``, ``off_value``,
    ``reason`` and ``plan``."""
    from dbabrain.backup_restore import steps as S

    context = S.StepContext(app="restore", kind=kind["code"], level=None, entry=prep.job,
                            fields=S.restore_fields(prep.job), catalog=catalog, prepared=prep, chain=chain,
                            steps=len(kind["steps"]))
    rows = []
    for item in S.plan_kind(context, kind["steps"], live):
        plan, step = item["plan"], live[item["step"]]
        where = f"restore {prep.restore_id}, step {item['number']} ({item['step']})"
        name = (step["name"] if plan["state"] == "refused"
                else S.step_name(step["name"], plan["facts"], where=where))
        rows.append({"number": int(item["number"]), "step": item["step"], "function": plan["step_function"],
                     "name": name, "state": plan["state"], "off_field": plan["off_field"],
                     "off_value": plan["off_value"], "reason": plan["reason"], "plan": plan})
    return rows


def _chain_of(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """*The same chain*: the files each apply row's plan names - read the same way off a row step 0 is writing and off
    an earlier run's ``run_steps.plan_json``. A row switched off applies nothing and names no file: it is held as
    ``off``, so switching a step on or off is a change of chain."""
    chain: dict[str, Any] = {}
    for row in rows:
        plan = row["plan"] if "plan" in row else json.loads(row["plan_json"] or "null")
        if plan is not None and plan["step_function"] in APPLIES:
            chain[str(row["step"] if "step" in row else row["step_code"])] = (
                "off" if plan["state"] == "off" else list(plan["facts"]["files"]))
    return chain


def _did_work(old: list[dict[str, Any]], live: dict[str, dict[str, Any]]) -> bool:
    """Whether an earlier run got past its plan and its start: a row of a step a failure leaves work behind in, done
    or begun. A run refused at step 0 or 1 did nothing a rerun reads."""
    return any(row["state"] in ("done", "failed", "running") and row["step_code"] in live
               and live[row["step_code"]]["recovered_by"] != NOTHING_DONE for row in old)


def recovery(conn: Any, *, prep: Any, kind: dict[str, Any], live: dict[str, dict[str, Any]],
             rows: list[dict[str, Any]], before: int) -> Recovery:
    """The rule for a rerun, read from the store (2.5.0): the last earlier run of this restore_id that did
    work, and what this run does about it.

    - its first open row recoverable, the same chain planned: carried on from that row;
    - the chain changed (a newer backup): this run starts afresh, the earlier run's open rows ``abandoned``;
    - its first open row not recoverable, the same chain: refused - the same files would meet it again;
    - every row done and its record refused, or its last step failed: refused until
      ``catalog-correct-run`` records it ``done`` - a newer chain does not mend a record.

    An earlier run of the restore_id still open - going, or ended and not yet closed by the sweep - refuses this
    one: two runs never stage and restore the same entry at once, and the later one gives way.
    """
    where = f"restore {prep.restore_id}"
    going = FS.open_restore_runs_before(conn, restore_id=prep.restore_id, before=before, actions=RUN_ACTIONS)
    if going:
        named = ", ".join(f"run {item['restore_run_id']} ({item['phase']})" for item in going)
        raise RestoreFlowError(f"{where}: {named} of this entry is still open - going, or ended and not yet closed by "
                               "the sweep. One run of an entry at a time. Nothing was copied or restored.")
    for earlier in FS.prior_restore_runs(conn, restore_id=prep.restore_id, kind_code=kind["code"], before=before):
        old = FS.run_steps_of(conn, restore_run_id=earlier["restore_run_id"])
        if not _did_work(old, live):
            continue
        run_id = earlier["restore_run_id"]
        open_rows = [row for row in old if row["state"] in ("failed", "running")]
        if not open_rows:
            if earlier["phase"] == "error" and all(row["state"] in ("done", "off") for row in old):
                return Recovery(previous=run_id, refused=_correct_first(prep, run_id, earlier["error_text"]))
            return Recovery(previous=run_id)
        first = min(open_rows, key=lambda row: int(row["number"]))
        said = f"run {run_id} stopped at step {first['number']} ({first['name']})"
        if first["recoverable"] == BY_CORRECTION:
            # Its work is done and only its record is wrong: a newer chain does not change that.
            return Recovery(previous=run_id, refused=_correct_first(prep, run_id, first["error_text"]))
        if _chain_of(old) != _chain_of(rows):
            return Recovery(previous=run_id, abandon=f"another chain than the one {said} on - a newer backup")
        if first["recoverable"] == FS.NOT_RECOVERABLE:
            return Recovery(previous=run_id, refused=(
                f"{where}: {said}, which no rerun mends - {first['error_text'][:600]}. The same chain is planned "
                f"again and would meet it again: no run of {prep.restore_id} starts until the chain changes (a "
                "newer backup). Nothing was copied or restored."))
        return Recovery(previous=run_id, carry_from=int(first["number"]))
    return Recovery()


def _correct_first(prep: Any, run_id: int, error: str) -> str:
    return (f"restore {prep.restore_id}: run {run_id} did every step and its record was refused - "
            f"{error[:600]}. Correct it first: `dbabrain backup_restore catalog-correct-run "
            f'{{"table": "restore_runs", "run_id": {run_id}, "column": "phase", "value": "done", ...}}`; until '
            f"it is recorded, no run of {prep.restore_id} starts. Nothing was copied or restored.")


def carry(rows: list[dict[str, Any]], old: list[dict[str, Any]], *, recovery: Recovery,
          live: dict[str, dict[str, Any]]) -> None:
    """The rows before the one this run carries on from that the earlier run did: marked carried over, not repeated
    - all but the copy, which runs again, and the plan and the start, which are this run's own."""
    done = {int(row["number"]): row for row in old if row["state"] == "done"}
    for row in rows:
        number = int(row["number"])
        if (recovery.carry_from is None or number >= recovery.carry_from or row["state"] != "planned"
                or row["function"] in RERUN_ON_CARRY or live[row["step"]]["recovered_by"] == NOTHING_DONE
                or number not in done or done[number]["step_code"] != row["step"]):
            continue
        row["state"], row["carried_from"] = "done", recovery.previous
        row["result"] = {"carried_from": recovery.previous}


def _close_earlier(conn: Any, previous: int, *, state: str, why: str, by: int) -> None:
    """The earlier run's open rows closed, and those of each run its rows were carried over from - one rerun closes
    the whole line of runs it carries on, never the last one alone."""
    seen: set[int] = set()
    waiting = [previous]
    while waiting:
        run_id = waiting.pop()
        if run_id in seen:
            continue
        seen.add(run_id)
        FS.close_open_steps(conn, restore_run_id=run_id, state=state, now=utc_now_text(), why=why,
                            by_restore_run_id=by if state == "recovered" else None)
        waiting += sorted(FS.carried_from(FS.run_steps_of(conn, restore_run_id=run_id)) - seen)


def _open_run(prep: Any, catalog: Any, *, job_run_id: int | None) -> int:
    """The restore's run row, opened at step 0 - before anything is copied, so every step is written against it."""
    import socket

    from dbabrain.lib.version import __version__

    job = prep.job
    stated = getattr(job, "integrity", None)
    if stated is None:
        raise RestoreFlowError(f"restore {prep.restore_id}: states no integrity block - its copy_max_retry is what "
                               "its run row records; `dbabrain common upgrade-config` writes it.")
    return catalog.start_restore_run(
        action=restore_integrity.ACTION_COPY_ONLY if prep.copy_only else restore_integrity.ACTION_RESTORE,
        restore_id=job.restore_id, job_run_id=job_run_id, source_server_id=job.server_id,
        target_server_id=job.target_server_id or job.server_id,
        target_folder=str(job.target_backup_dir), **R.storable_moment(prep.point_in_time),
        copy_max_retry=stated.copy_max_retry, phase="planning", tier=getattr(job, "tier", None),
        node_host=socket.gethostname(), app_version=__version__)


def plan(prep: Any, *, catalog: Any, job_run_id: int | None, say: Any,
         runs: list[tuple[int, bool]]) -> RestoreRun:
    """Step 0: the kind's list read, each step planned, named and written as a row of the run. A refusal writes
    step 0 ``failed`` with why, ends the run ``refused`` and raises: nothing was copied or restored."""
    kind, live = _kind(prep, catalog)
    run_id = _open_run(prep, catalog, job_run_id=job_run_id)
    now = utc_now_text()
    zero = next(item for item in kind["steps"] if item["number"] == FS.PLAN_NUMBER)
    try:
        # A name the target already holds, a replace under a lockdown, an older target - refused BEFORE a file is
        # copied; and where this entry's own unfinished restore left each database.
        resume = {} if prep.copy_only else R.refuse_before_copy(prep, catalog=catalog)
        rows = planned_rows(prep, catalog=catalog, kind=kind, live=live, chain=chain_ahead(prep, catalog))
        refused = [row for row in rows if row["state"] == "refused"]
        if refused:
            raise RestoreFlowError("; ".join(f"restore {prep.restore_id}, step {row['number']} ({row['name']}): "
                                             f"{row['reason']}" for row in refused))
        # What an earlier run of this entry left: carried on, started afresh over, or refused.
        with catalog.connect() as conn:
            recovered = recovery(conn, prep=prep, kind=kind, live=live, rows=rows, before=run_id)
            if recovered.refused:
                raise RestoreFlowError(recovered.refused)
            if recovered.carry_from is not None:
                carry(rows, FS.run_steps_of(conn, restore_run_id=recovered.previous), recovery=recovered, live=live)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"[:2000]
        with catalog.connect() as conn:
            FS.write_run_steps(conn, kind=kind, restore_run_id=run_id, now=now, rows=[{
                "number": FS.PLAN_NUMBER, "step": zero["step"], "name": live[zero["step"]]["name"], "state": "failed",
                "error_text": error, "started_at": now, "ended_at": now}])
        catalog.set_restore_run(run_id, phase="refused", refused_reason=error, error_text=error, end=True)
        raise
    with catalog.connect() as conn:
        ids = FS.write_run_steps(conn, kind=kind, restore_run_id=run_id, now=now, rows=[
            {**row, "state": "done" if row["number"] == FS.PLAN_NUMBER else row["state"],
             **({"result": row["plan"]["facts"], "started_at": now, "ended_at": now}
                if row["number"] == FS.PLAN_NUMBER else {})} for row in rows])
        if recovered.abandon:
            _close_earlier(conn, recovered.previous, state="abandoned", by=run_id,
                           why=f"not carried on: run {run_id} planned {recovered.abandon}")
    runs.append((run_id, True))
    for row, run_step_id in zip(rows, ids):
        row["run_step_id"] = run_step_id
    if say is not None:
        say.follow(rows)
    return RestoreRun(prep=prep, catalog=catalog, kind=kind, restore_run_id=run_id, job_run_id=job_run_id, say=say,
                      runs=runs, rows=rows, functions={row["number"]: row["function"] for row in rows},
                      resume=resume, recovery=recovered)


# --------------------------------------------------------------------------- #
# The rows, run in order
# --------------------------------------------------------------------------- #
class OneReading:
    """The backup catalog as one restore run reads it: what its chain is chosen from is read once - the positions,
    and for an export's dump the runs - and every step of the run chooses from that reading.

    One procedure chooses the chain, and one run calls it several times: step 0 to name its steps, the copy for the
    files it takes, the planner for the line it applies. To the newest, each call read the catalog again - and a log
    backed up while the files were being copied was in the planner's chain and not in the copy's. A restore once
    copied 174 files in 8 minutes and was refused for the log taken in the fifth: no restore whose copy outlasts the
    source's log interval could reach the newest. What the newest is, is settled when the run starts; a later backup
    is the next run's. Everything else is the catalog itself."""

    def __init__(self, catalog: Any) -> None:
        self._catalog = catalog
        self._read: dict[tuple[str, ...], Any] = {}

    def __getattr__(self, name: str) -> Any:
        return getattr(self._catalog, name)

    def position_rows(self, *, server_id: str, engine: str) -> Any:
        return self._once("position_rows", server_id=server_id, engine=engine)

    def oracle_chain_rows(self, *, server_id: str) -> Any:
        """What an Oracle import's dump is chosen from: an export has no position, and is chosen by its run."""
        return self._once("oracle_chain_rows", server_id=server_id)

    def _once(self, name: str, **asked: str) -> Any:
        key = (name, *asked.values())
        if key not in self._read:
            self._read[key] = getattr(self._catalog, name)(**asked)
        return self._read[key]


def run_restore(prep: Any, *, catalog: Any, job_run_id: int | None, say: Any,
                runs: list[tuple[int, bool]]) -> dict[str, Any]:
    """Step 0, then every row in its order; the restore's answer (``output_restore_by_id``'s fields)."""
    from dbabrain.backup_restore import steps as S
    from dbabrain.backup_restore.restore_script import CopyNotProvenError

    # One reading of the positions for the whole run: the copy and the planner choose the same chain (OneReading).
    catalog = OneReading(catalog)
    prep = replace(prep, catalog=catalog)
    run = plan(prep, catalog=catalog, job_run_id=job_run_id, say=say, runs=runs)
    for row in run.rows:
        if row["number"] == FS.PLAN_NUMBER:
            continue
        if row["state"] == "off":
            _tell(run, row, "SKIP", M.off(prep.restore_id, row))
            if say is not None:
                say.done(row)
            continue
        if row.get("carried_from") is not None:
            _tell(run, row, "SKIP", M.carried(prep.restore_id, row))
            if say is not None:
                say.done(row)
            continue
        do = S.runnable(row["function"], where=f"restore {prep.restore_id}, step {row['number']}")
        _set(run, row, "running", started=True)
        if say is not None:
            say.entering(row)
        try:
            answer = do(run, row)
        except Exception as exc:
            _set(run, row, "failed", ended=True, error_text=f"{type(exc).__name__}: {exc}",
                 **({"recoverable": FS.NOT_RECOVERABLE} if getattr(exc, "mends_by_rerun", True) is False else {}))
            if isinstance(exc, CopyNotProvenError):
                # The gate refused the copy: the run keeps its `refused` phase, ended by the caller.
                runs[:] = [(run_id, proven and run_id != run.restore_run_id) for run_id, proven in runs]
            if say is not None:
                say.left(left_behind(run))
            raise
        _set(run, row, "done", ended=True, result=answer["facts"])
        if run.recovery.carry_from == row["number"]:
            # Past the step the earlier run stopped at: that run, and every run it carried on, is recovered by this.
            with run.catalog.connect() as conn:
                _close_earlier(conn, run.recovery.previous, state="recovered", by=run.restore_run_id,
                               why=f"carried on by run {run.restore_run_id}, past step {row['number']}")
        if say is not None:
            say.done(row)
    if prep.copy_only:
        # Copied and proven - nothing restored, no metadata replayed, the staging kept (it is the product).
        return {"restore_id": prep.restore_id, "db_type": prep.engine, "copy_only": True, "dry_run": False,
                "transferred": run.transferred, "steps": [], "warnings": [], "restore_run_id": run.restore_run_id}
    return {"restore_id": prep.restore_id, "db_type": prep.engine, "steps": run.results,
            "transferred": run.transferred, "point_in_time": prep.point_in_time or None,
            "warnings": run.warnings, "plan": run.summary, "verify": run.verify,
            "pruned": run.cleaned["pruned"] if run.cleaned is not None else None, "landed": run.landed,
            "restore_run_id": run.restore_run_id, "continued": run.continued,
            "plain_deleted": run.cleaned["plain"] if run.cleaned is not None else None}


def _set(run: RestoreRun, row: dict[str, Any], state: str, **values: Any) -> None:
    with run.catalog.connect() as conn:
        FS.set_run_step(conn, row["run_step_id"], state=state, now=utc_now_text(), **values)
    row["state"] = state


def _tell(run: RestoreRun, row: dict[str, Any], event: str, said: dict[str, Any], *, level: str | None = None) -> None:
    """One message of a row - its phase the step's function and the event (``RESTORE_COPY_START``; ``_SKIP`` for a
    step switched off or with nothing to act on)."""
    if run.say is not None:
        run.say.tell(f"{row['function'].upper()}_{event}", said, row=row, level=level)


def _none(run: RestoreRun, row: dict[str, Any]) -> dict[str, Any]:
    """A planned step that has nothing to act on - said with the reason its plan gave."""
    _tell(run, row, "SKIP", M.none(run.prep.restore_id, row, row["reason"]))
    return FS.step_answer(row, {"reason": row["reason"]})


def left_behind(run: RestoreRun) -> dict[str, Any] | None:
    """The plain files this run staged on the target and did not delete: read from its own run files - on disk,
    never deleted. ``None`` when it left none."""
    try:
        files = [row for row in run.catalog.run_files(int(run.restore_run_id))
                 if row.get("target_on_disk") and not row.get("target_deleted_at")]
    except Exception as exc:  # noqa: BLE001 - said: a failure never hides what it left
        return {"error": f"its files could not be read from the catalog - {type(exc).__name__}: {exc}"[:300]}
    if not files:
        return None
    folders = sorted({posixpath.dirname(str(row["target_path"])) for row in files})
    # The bytes the catalog recorded on the target; a file it holds no size of is counted, never sized as nothing.
    return {"files": len(files), "bytes": sum(int(row["size_target_bytes"]) for row in files
                                              if row["size_target_bytes"] is not None),
            "target": str(run.prep.job.target_server_id), "folders": folders, "restore_id": run.prep.restore_id}


# --------------------------------------------------------------------------- #
# The run functions - each one row's work, each answering the declared output_run_step
# --------------------------------------------------------------------------- #
@declared(answers=FS.RUN_STEP_ANSWER)
def run_process_started(run: RestoreRun, row: dict[str, Any]) -> dict[str, Any]:
    """Step 1: says the run and every step after it, as step 0 planned them."""
    prep, job = run.prep, run.prep.job
    if run.say is not None:
        run.say.started(M.process_started(
            prep.restore_id, row, run.rows, source=str(job.server_id),
            target=str(job.target_server_id or job.server_id), moment=prep.point_in_time,
            from_repository=bool(prep.from_repository), started_at=run.say.started_at), row=row)
    if prep.remote:
        # Past its plan, into the copy; an in-place run moves on to `restoring` where its chain is read.
        record_run(run.catalog, run.restore_run_id, phase="copying")
    return FS.step_answer(row, {"restore_id": prep.restore_id, "kind": run.kind["code"], "steps": len(run.rows)})


@declared(answers=FS.RUN_STEP_ANSWER)
def run_copy(run: RestoreRun, row: dict[str, Any]) -> dict[str, Any]:
    """The chain copied onto the target and proven there, into the run step 0 opened."""
    prep = run.prep
    if not prep.remote:
        return _none(run, row)
    target = str(prep.job.target_server_id)
    _tell(run, row, "START", M.copy_step(prep.restore_id, row, event="start", source=str(prep.job.server_id),
                                         from_repository=bool(prep.from_repository)))
    from dbabrain.backup_restore.restore_script import CopyNotProvenError

    try:
        run.transferred, run.target_host = R.copy(prep, catalog=run.catalog, restore_run_id=run.restore_run_id)
    except CopyNotProvenError as exc:
        # The gate retried what it could: a file that is not the one its backup recorded, or not there.
        exc.mends_by_rerun = False
        raise
    _tell(run, row, "DONE", M.copy_step(prep.restore_id, row, event="done", transferred=run.transferred,
                                        source=str(prep.job.server_id), from_repository=bool(prep.from_repository)))
    done = run.transferred
    return FS.step_answer(row, {"target": target, "copied": done.get("copied"), "bytes_copied": done.get("bytes_copied"),
                         "skipped": done.get("skipped")})


def _metadata(run: RestoreRun, row: dict[str, Any]) -> dict[str, Any]:
    phase = str(row["plan"]["facts"]["phase"])
    if row["reason"]:
        return _none(run, row)
    report = R.metadata(run.prep, phase)
    _tell(run, row, "DONE", M.metadata_step(run.prep.restore_id, row, report=report),
          level="warning" if report.get("status") != "OFF" and not report.get("ok", True) else None)
    run.warnings += [w for w in [R.metadata_warning(report, phase)] if w]
    return FS.step_answer(row, {"phase": phase, "status": report.get("status"), "ok": report.get("ok")})


@declared(answers=FS.RUN_STEP_ANSWER)
def run_metadata_before(run: RestoreRun, row: dict[str, Any]) -> dict[str, Any]:
    return _metadata(run, row)


@declared(answers=FS.RUN_STEP_ANSWER)
def run_metadata_after(run: RestoreRun, row: dict[str, Any]) -> dict[str, Any]:
    return _metadata(run, row)


@declared(answers=FS.RUN_STEP_ANSWER)
def run_encryption_key(run: RestoreRun, row: dict[str, Any]) -> dict[str, Any]:
    """The backup's certificate from dbabrain's vault, imported on the target - before the chain is read: RESTORE
    HEADERONLY cannot read an encrypted backup on an instance without it (Msg 33111)."""
    if row["reason"]:
        return _none(run, row)
    run.certificate = R.certificate(run.prep)
    _tell(run, row, "DONE", M.certificate_step(run.prep.restore_id, row, result=run.certificate))
    return FS.step_answer(row, {"status": run.certificate.get("status"), "name": run.certificate.get("name")})


def _chain(run: RestoreRun) -> list[dict[str, Any]]:
    """The chain read where it is staged, once - at the first step that applies it, after the copy and the key - and
    written into the catalog before the first file goes in (0.39.0). Every operation it holds is one some row of the
    run applies, or the run is refused by name: a plan never holds work no step does."""
    if run.steps is not None:
        return run.steps
    prep = run.prep
    steps = R.plan_chain(prep, resume=run.resume)
    covered = {op for number, function in run.functions.items() for op in APPLIES.get(function, ())}
    covered |= {CHECK_OPERATION for function in run.functions.values() if function == "restore_check"}
    stray = sorted({str(step["op"]) for step in steps if not step.get("warning") and not step.get("done")
                    and step.get("op") not in _NOT_OPERATIONS and step.get("op") not in covered})
    if stray:
        raise RestoreFlowError(f"restore {prep.restore_id}: the plan holds {', '.join(stray)}, which no step of the "
                               f"kind {run.kind['code']} runs - correct the kind's list with `db flow-steps set`.")
    if (run.certificate or {}).get("step"):
        # The certificate was the first step of the plan before it became one of its own: its place in the answer
        # and the plan's summary stays.
        steps.insert(0, run.certificate["step"])
    run.summary = R._plan_summary(steps)
    record_run(run.catalog, run.restore_run_id, phase="restoring")
    run.chain_of_step, warning = R._record_chain(run.catalog, run.restore_run_id, prep.job, steps,
                                                 clock=prep.source_clock_offset_minutes,
                                                 types=run.file_types)
    run.warnings += [w for w in [warning] if w] + [str(s["warning"]) for s in steps if s.get("warning")]
    run.expects = [s["expect"] for s in steps if s.get("op") == "expect"]
    run.continued = [s["continued"] for s in steps if s.get("op") == "continued"]
    run.results += [{"step": s["op"], "ok": True} for s in steps if s.get("done")]
    run.steps = steps
    return steps


def _apply(run: RestoreRun, row: dict[str, Any]) -> dict[str, Any]:
    """Each of the chain's operations this row applies, in the chain's order - a database's full, diff or logs each
    said as ``<row>.<k>``: a full or a diff a start and a done, a log once applied."""
    ops = APPLIES[row["function"]]
    applied = 0
    for index, step in enumerate(_chain(run)):
        if step.get("warning") or step.get("done") or step.get("op") not in ops:
            continue
        applied += 1
        op = str(step["op"])
        facts = {**R.step_facts(step), "file_types": run.file_types.get(index, [])}
        log = op == "restore-log"
        if not log:
            _tell(run, row, "START", M.chain_step(run.prep.restore_id, row, applied, event="start", facts=facts))
        started = time.monotonic()
        # A log is said once applied, so a failed one is named in the error.
        outcome = R.apply(step, catalog=run.catalog, run_id=run.restore_run_id,
                          positions=run.chain_of_step.get(index), name_it=log)
        seconds = int(time.monotonic() - started)
        _tell(run, row, "DONE", (M.log_step if log else M.chain_step)(
            run.prep.restore_id, row, applied, event="done", facts=facts, seconds=seconds))
        run.results.append({"step": op, "ok": bool(outcome.get("ok", True))})
    if not applied:
        return _none(run, row)
    return FS.step_answer(row, {"applied": applied})


@declared(answers=FS.RUN_STEP_ANSWER)
def run_apply(run: RestoreRun, row: dict[str, Any]) -> dict[str, Any]:
    return _apply(run, row)


@declared(answers=FS.RUN_STEP_ANSWER)
def run_check(run: RestoreRun, row: dict[str, Any]) -> dict[str, Any]:
    """Each restored database opened and checked; where each stopped, held to what the plan asked."""
    prep = run.prep
    checks = [(index, step) for index, step in enumerate(_chain(run)) if step.get("op") == CHECK_OPERATION]
    if len(checks) != 1:
        raise RestoreFlowError(f"restore {prep.restore_id}: step {row['number']} ({row['name']}) runs the plan's one "
                               f"check, and the plan holds {len(checks)}.")
    index, step = checks[0]
    record_run(run.catalog, run.restore_run_id, phase="verifying_db")
    _tell(run, row, "START", M.check_step(prep.restore_id, row, event="start"))
    outcome = R.apply(step, catalog=run.catalog, run_id=run.restore_run_id, positions=run.chain_of_step.get(index))
    run.results.append({"step": CHECK_OPERATION, "ok": bool(outcome.get("ok", True))})
    run.verify = {"checked": outcome.get("checked"), "failed": outcome.get("failed")}
    run.landed, off_target = R.where_it_stopped(run.expects, outcome.get("databases") or [])
    if run.landed:
        import json

        record_run(run.catalog, run.restore_run_id, landed_json=json.dumps(run.landed, default=str))
    record_run(run.catalog, run.restore_run_id, databases_failed=int(outcome.get("failed") or 0),
               databases_ok=max(int(outcome.get("checked") or 0) - int(outcome.get("failed") or 0), 0))
    _tell(run, row, "DONE", M.check_step(prep.restore_id, row, event="done", checked=outcome.get("checked"),
                                         failed=outcome.get("failed")))
    if not outcome.get("ok"):
        # A restore that left a database nobody can query is the failure the whole check exists to catch.
        raise FactsRefused(f"{prep.restore_id}: restored, but verification failed - {outcome.get('failed')} "
                                 f"of {outcome.get('checked')} database(s) unusable.")
    if off_target:
        # Open and consistent, and not where it was asked to be (one said done seven hours early).
        raise R.RestoreByIdError(f"{prep.restore_id}: restored and checked, but not to what was asked - "
                                 + "; ".join(off_target))
    return FS.step_answer(row, {"checked": outcome.get("checked"), "failed": outcome.get("failed")})


@declared(answers=FS.RUN_STEP_ANSWER)
def run_plain_files_cleared(run: RestoreRun, row: dict[str, Any]) -> dict[str, Any]:
    """Every copy this entry staged, deleted now the databases are restored and checked."""
    if row["reason"]:
        return _none(run, row)
    if run.transferred is None or run.target_host is None:
        raise RestoreFlowError(f"restore {run.prep.restore_id}: step {row['number']} ({row['name']}) clears what the "
                               "copy staged, and no copy ran in this run.")
    run.cleaned = R.cleanup(run.prep, transferred=run.transferred, target_host=run.target_host,
                            run_id=run.restore_run_id, catalog=run.catalog)
    run.warnings += run.cleaned["warnings"]
    _tell(run, row, "DONE", M.plain_step(run.prep.restore_id, row, target=str(run.prep.job.target_server_id),
                                         cleaned=run.cleaned))
    return FS.step_answer(row, {"plain": run.cleaned["plain"], "pruned": run.cleaned["pruned"]})


@declared(answers=FS.RUN_STEP_ANSWER)
def run_process_done(run: RestoreRun, row: dict[str, Any]) -> dict[str, Any]:
    """The last step: the run's work is through. Said by its caller, which holds what the run row records."""
    return FS.step_answer(row, {"restore_id": run.prep.restore_id, "warnings": len(run.warnings)})


# --------------------------------------------------------------------------- #
# A dry run - step 0 alone
# --------------------------------------------------------------------------- #
def steps_said(rows: list[dict[str, Any]]) -> list[str]:
    """Each step after step 0 as a dry run lists it: ``2 Copy to LAB-01``, an off one with its field and value."""
    return [M.row_said(row, detail=True) for row in rows if row["number"] != FS.PLAN_NUMBER]


def dry_rows(prep: Any, *, catalog: Any, chain: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Step 0 alone, read only: the kind's steps planned and named - nothing written, copied or restored."""
    kind, live = _kind(prep, catalog)
    return planned_rows(prep, catalog=catalog, kind=kind, live=live, chain=chain)
