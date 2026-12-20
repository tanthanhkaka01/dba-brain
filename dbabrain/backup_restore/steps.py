"""The step functions of every backup and restore: one registry, each with its run and its plan form (2.5.0, item
2.2.0.5).

The operator, 2026-12-17: *each backup and each restore has its list of steps, kept in the DB*. The store holds which
steps a kind runs, in which order, under which name (``dbabrain.db.flow_steps``); this module holds only what the code
must hold - the functions. ``STEP_FUNCTIONS`` maps each name the reference declares (``flow_step.step_function``) to a
:class:`StepFunction`: ``run`` does the step's work, ``plan`` answers, read only and before anything runs, what the step
will act on. Nothing here says a step's number or its title: those are the store's
(``tests/tree/test_every_step_function_is_in_a_list_and_every_list_names_known_functions.py`` holds the registry, the
reference and the seed to each other).

**Step 0 asks every plan form, in order** (:func:`plan_kind`). A step is ``off`` only where the entry's config says
so: the step's row names the fields that switch it off (``off_by``) and :func:`stated_off` reads them on the entry -
the first one stated false makes the step ``off``, with the field and its value. A field the entry does not state is
refused by name, never read as a default. A plan form may itself answer ``off`` where a field of the entry decides it
(a metadata phase the entry's ``server_metadata.phases`` does not list), and ``refused`` where the step cannot run and
nothing switches it off: the run is then refused at step 0, by name, and nothing runs.

Every plan answers the declared ``output_step_plan`` (``lib.declared``); its ``facts`` are the
``output_step_plan_facts`` a step's name is filled from (:func:`step_name`).

``run`` names the function that does the step's work. A restore's are ``restore_flow``'s, each one row's work
answering ``output_run_step`` (S3). A backup's own steps - its start, the backup on its server and its end - are
``backup_flow``'s, run the same way (S5); its repository steps name the offload's function that does each one's work,
and the offload carries them out, reading the run's rows (``backup_flow.steps_of``), in the backup's own process or in
a later pass. The recover steps carry on the open steps of earlier runs of their level (``backup_recover``, S6).
A function the registry holds without a run is refused at a run's step 0, by name
(``backup_flow.planned_rows``, :func:`runnable`), never skipped.
"""

from __future__ import annotations

import json
import string
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from dbabrain.backup_restore import backup_flow as BF
from dbabrain.backup_restore import offload as O
from dbabrain.backup_restore import restore_by_id as R
from dbabrain.backup_restore import restore_flow as F
from dbabrain.backup_restore import server_metadata as SM
from dbabrain.db import flow_steps as FS
from dbabrain.lib import cleanup_retention, errors
from dbabrain.lib import integrity as restore_integrity
from dbabrain.lib import sqlserver_certificate
from dbabrain.lib.declared import declared

PLAN_ANSWER = "output_step_plan"


class StepPlanError(errors.RequestError):
    """A step that cannot be planned as its entry states it - named, so the run is refused at step 0."""


@dataclass(frozen=True)
class StepContext:
    """What every plan form reads, gathered once at step 0. Read only: a plan form writes nothing.

    ``fields``: the entry's stated config values, by the names ``off_by`` uses (``offload_encrypt``,
    ``server_metadata.enabled``) - :func:`backup_fields` / :func:`restore_fields`. ``chain``: the restore's chain as
    :func:`chain_of_planner` gives it - each apply step's ``op``, its ``database`` and its ``files`` (name and file
    type), in the order they go in; ``None`` for a backup. ``level``: the kind's (``full``, ``diff``, ``log``; ``None``
    for a restore kind) - a backup's level is its kind's, never read off its job's name."""

    app: str
    kind: str
    level: str | None
    entry: Any
    fields: dict[str, Any]
    catalog: Any = None
    prepared: Any = None
    chain: list[dict[str, Any]] | None = None
    steps: int = 0


@dataclass(frozen=True)
class StepFunction:
    """One step function: ``plan`` answers ``output_step_plan`` from a :class:`StepContext`; ``run`` does the work
    (``None``: not built yet - :func:`runnable` refuses it by name)."""

    name: str
    plan: Callable[[StepContext], dict[str, Any]]
    run: Callable[..., Any] | None


# --------------------------------------------------------------------------- #
# The entry's stated fields, and the steps they switch off
# --------------------------------------------------------------------------- #
def backup_fields(job: Any) -> dict[str, Any]:
    """A backup job's offload fields as its entry states them (``lib.offload``'s record): what ``off_by`` reads."""
    if getattr(job, "offload", None) is None:
        raise StepPlanError(f"backup entry {job.backup_id}: states no offload_* fields - `dbabrain common "
                            "upgrade-config` writes them; no step can say whether it is switched off.")
    return dict(job.offload.as_record())


def restore_fields(job: Any) -> dict[str, Any]:
    """A restore entry's fields ``off_by`` reads: its ``server_metadata`` block (an entry without the block is one with
    ``enabled`` false, as ``server_metadata`` reads it)."""
    plan = getattr(job, "server_metadata", None)
    return {"server_metadata": {"enabled": bool(getattr(plan, "enabled", False)),
                                "phases": list(getattr(plan, "phases", ()) or ())}}


def _field(fields: dict[str, Any], name: str, *, where: str) -> Any:
    value: Any = fields
    for part in name.split("."):
        if not isinstance(value, dict) or part not in value:
            raise StepPlanError(f"{where}: the entry does not state {name}, which says whether the step is switched "
                                "off - state it; it is never read as a default.")
        value = value[part]
    return value


def stated_off(off_by: list[str], fields: dict[str, Any], *, where: str) -> tuple[str, Any] | None:
    """The first of ``off_by`` the entry states false, with its value - ``None`` when none is: the step runs."""
    for name in off_by:
        value = _field(fields, name, where=where)
        if not isinstance(value, bool):
            raise StepPlanError(f"{where}: {name} is {value!r} on the entry - a switch is true or false.")
        if value is False:
            return name, value
    return None


def _planned(function: str, facts: dict[str, Any], reason: str | None = None) -> dict[str, Any]:
    """A step that runs on ``facts``; ``reason`` says why it has nothing to act on, where it has none (a restore in
    place copies nothing) - said by step 1 and by the step itself, never decided anywhere else."""
    return {"step_function": function, "state": "planned", "off_field": None, "off_value": None, "reason": reason,
            "facts": facts}


def _off(function: str, field: str, value: Any, reason: str, facts: dict[str, Any]) -> dict[str, Any]:
    return {"step_function": function, "state": "off", "off_field": field, "off_value": json.dumps(value),
            "reason": reason, "facts": facts}


def _refused(function: str, reason: str, facts: dict[str, Any]) -> dict[str, Any]:
    return {"step_function": function, "state": "refused", "off_field": None, "off_value": None, "reason": reason,
            "facts": facts}


# --------------------------------------------------------------------------- #
# The plan forms - a backup's
# --------------------------------------------------------------------------- #
def _databases(job: Any) -> list[str]:
    scope = getattr(job, "scope", None)
    return list(getattr(scope, "databases", ()) or ()) if scope is not None else []


def _repository(job: Any) -> dict[str, Any]:
    offload = job.offload
    return {"repository": str(offload.server_id), "repository_folder": str(offload.folder or "")}


@declared(answers=PLAN_ANSWER)
def plan_plan(context: StepContext) -> dict[str, Any]:
    """Step 0 itself: the kind whose list the run follows, and how long it is."""
    return _planned("plan", {"kind": context.kind, "steps": context.steps})


@declared(answers=PLAN_ANSWER)
def plan_backup_process_started(context: StepContext) -> dict[str, Any]:
    job = context.entry
    return _planned("backup_process_started", {"backup_id": job.backup_id, "server_id": job.server_id,
                                                "job": job.job, "level": context.level})


def _plan_recover(function: str, level: str, context: StepContext) -> dict[str, Any]:
    """A recover step: the open recoverable steps of earlier ``level`` runs of the same server, read from the store."""
    if context.catalog is None:
        return _refused(function, "no backup catalog to read earlier runs from", {"level": level})
    with context.catalog.connect() as conn:
        found = FS.open_backup_steps(conn, server_id=str(context.entry.server_id), level=level)
    return _planned(function, {"server_id": str(context.entry.server_id), "level": level, "open_steps": len(found)})


@declared(answers=PLAN_ANSWER)
def plan_backup_recover_full(context: StepContext) -> dict[str, Any]:
    return _plan_recover("backup_recover_full", "full", context)


@declared(answers=PLAN_ANSWER)
def plan_backup_recover_diff(context: StepContext) -> dict[str, Any]:
    return _plan_recover("backup_recover_diff", "diff", context)


@declared(answers=PLAN_ANSWER)
def plan_backup_recover_log(context: StepContext) -> dict[str, Any]:
    return _plan_recover("backup_recover_log", "log", context)


@declared(answers=PLAN_ANSWER)
def plan_backup_started(context: StepContext) -> dict[str, Any]:
    job = context.entry
    if not str(getattr(job, "script", "") or "").strip():
        return _refused("backup_started", f"backup {job.label}: states no script", {"server_id": job.server_id})
    return _planned("backup_started", {"server_id": job.server_id, "script": job.script,
                                        "databases": _databases(job), "level": context.level})


@declared(answers=PLAN_ANSWER)
def plan_backup_done(context: StepContext) -> dict[str, Any]:
    job = context.entry
    return _planned("backup_done", {"server_id": job.server_id, "databases": _databases(job)})


@declared(answers=PLAN_ANSWER)
def plan_copy_started(context: StepContext) -> dict[str, Any]:
    return _planned("copy_started", {"server_id": context.entry.server_id, **_repository(context.entry)})


@declared(answers=PLAN_ANSWER)
def plan_copy_done(context: StepContext) -> dict[str, Any]:
    return _planned("copy_done", {"server_id": context.entry.server_id, **_repository(context.entry)})


@declared(answers=PLAN_ANSWER)
def plan_encrypt_started(context: StepContext) -> dict[str, Any]:
    return _planned("encrypt_started", {"encrypt": True, **_repository(context.entry)})


@declared(answers=PLAN_ANSWER)
def plan_encrypt_done(context: StepContext) -> dict[str, Any]:
    return _planned("encrypt_done", {"encrypt": True, **_repository(context.entry)})


@declared(answers=PLAN_ANSWER)
def plan_backup_plain_files_cleared(context: StepContext) -> dict[str, Any]:
    job = context.entry
    return _planned("backup_plain_files_cleared", {
        "server_id": job.server_id, "delete_source": bool(job.offload.delete_source),
        "encrypt": bool(job.offload.encrypt), **_repository(job)})


@declared(answers=PLAN_ANSWER)
def plan_repository_upkeep(context: StepContext) -> dict[str, Any]:
    job = context.entry
    return _planned("repository_upkeep", {"repository_check": bool(job.offload.repository_check), **_repository(job)})


@declared(answers=PLAN_ANSWER)
def plan_backup_process_done(context: StepContext) -> dict[str, Any]:
    return _planned("backup_process_done", {"backup_id": context.entry.backup_id})


# --------------------------------------------------------------------------- #
# The plan forms - a restore's
# --------------------------------------------------------------------------- #
def _typed(engine: str, path: str, known: dict[str, dict[str, Any]] | None) -> str:
    """A file's type: the catalog's, where its backup recorded it (``known``, by its catalogued name), else read by
    its place in the layout the engine scripts write - the 1.654 rule a run's messages already follow."""
    from dbabrain.lib.repository_keys import SUFFIX

    plain = path[: -len(SUFFIX)] if path.endswith(SUFFIX) else path
    fact = (known or {}).get(restore_integrity.catalog_name(plain)) or {}
    return str(fact.get("file_type") or "") or restore_integrity.script_file_type(engine, plain)


def _name(path: str) -> str:
    return path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def chain_of_planner(steps: list[dict[str, Any]], *, engine: str,
                     known: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """A restore planner's steps as the chain the plan forms read: each apply step (``restore-full``, ``-diff``,
    ``-log``) with its database and its files - name and file type (:func:`_typed`) - in the order they go in.
    Warnings, expectations and the check are not chain."""
    chain: list[dict[str, Any]] = []
    for step in steps:
        op = str(step.get("op") or "")
        if op not in R._CHAIN_STEPS:
            continue
        request = step.get("request") or {}
        paths = [str(item.get("path") or "") for item in step.get("chain") or []] or [
            str(p) for p in (request.get("backup_paths") or
                             ([request["backup_path"]] if request.get("backup_path") else []))]
        chain.append({"op": op, "database": str(step.get("source_database") or request.get("database_name") or ""),
                      "files": [{"name": _name(path), "file_type": _typed(engine, path, known)} for path in paths]})
    return chain


def chain_of_files(paths: list[str], *, engine: str,
                   known: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """The chain a copy will bring, read before it is staged (step 0 of a restore onto another machine): each file
    typed (:func:`_typed`) and put under the operation its type goes in by (``lib.integrity.APPLIED_BY``), one chain
    step per operation and database, in the order the copy names them. A type no operation applies (a manifest, a
    controlfile piece) travels with its chain and names no step."""
    chain: list[dict[str, Any]] = []
    by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for path in paths:
        kind = _typed(engine, path, known)
        op = restore_integrity.APPLIED_BY.get(kind)
        if op is None:
            continue
        database = str(((known or {}).get(restore_integrity.catalog_name(path)) or {}).get("database_name") or "")
        step = by_key.get((op, database))
        if step is None:
            step = by_key[(op, database)] = {"op": op, "database": database, "files": []}
            chain.append(step)
        step["files"].append({"name": _name(path), "file_type": kind})
    return chain


def _restore(context: StepContext) -> dict[str, Any]:
    job = context.entry
    return {"restore_id": str(job.restore_id), "target": str(job.target_server_id)}


def _applies(function: str, context: StepContext, *, required: bool) -> dict[str, Any]:
    """A restore step that applies files: the chain's steps of the operations it runs (``restore_flow.APPLIES`` -
    the same table its run applies by), their files and types in order. A base the chain lacks is refused; an
    incremental or a log it lacks is a step that applies nothing."""
    ops = F.APPLIES[function]
    if context.chain is None:
        return _refused(function, f"restore {context.entry.restore_id}: the chain is not planned - no step that "
                                  "applies files can say what it applies", _restore(context))
    steps = [step for step in context.chain if step["op"] in ops]
    files = [item for step in steps for item in step["files"]]
    if required and not files:
        return _refused(function, f"restore {context.entry.restore_id}: the chain has no base to restore",
                        _restore(context))
    types: list[str] = []
    for item in files:
        if item["file_type"] and item["file_type"] not in types:
            types.append(item["file_type"])
    databases: list[str] = []
    for step in steps:
        if step["database"] and step["database"] not in databases:
            databases.append(step["database"])
    if not files:
        # Named by the types its operations apply on this engine, as a run that held them would name it (2.2.0.4).
        engine = context.prepared.engine
        types = [kind for kind in cleanup_retention.ENGINE_FILE_TYPES[
                     cleanup_retention.ENGINE_ALIASES.get(engine, engine)]
                 if restore_integrity.APPLIED_BY.get(kind) in ops]
    return _planned(function, {**_restore(context), "databases": databases,
                               "files": [item["name"] for item in files], "file_types": " + ".join(types)},
                    None if files else f"the chain holds no {' or '.join(types)} - nothing to apply")


@declared(answers=PLAN_ANSWER)
def plan_restore_process_started(context: StepContext) -> dict[str, Any]:
    prep = context.prepared
    return _planned("restore_process_started", {**_restore(context), "server_id": str(context.entry.server_id),
                                                   "copy_only": bool(prep.copy_only),
                                                   "point_in_time": prep.point_in_time or None})


@declared(answers=PLAN_ANSWER)
def plan_restore_copy(context: StepContext) -> dict[str, Any]:
    prep = context.prepared
    return _planned("restore_copy", {**_restore(context), "server_id": str(context.entry.server_id),
                                        "copies": bool(prep.remote), "from_repository": bool(prep.from_repository)},
                    None if prep.remote else "the target reads the source's own folder - nothing is copied")


def _plan_metadata(function: str, phase: str, context: StepContext) -> dict[str, Any]:
    prep = context.prepared
    if prep.engine in ("oracle", "postgresql", "postgres"):
        return _planned(function, {**_restore(context), "phase": phase, "in_physical_backup": True},
                        "logins, roles and grants are inside the physical backup")
    phases = context.fields["server_metadata"]["phases"]
    if phase not in phases:
        return _off(function, "server_metadata.phases", phases, f"the entry's server_metadata lists no {phase} phase",
                    {**_restore(context), "phase": phase})
    return _planned(function, {**_restore(context), "phase": phase, "in_physical_backup": False,
                               "replays": SM.replay_said(context.entry.server_metadata, phase)})


@declared(answers=PLAN_ANSWER)
def plan_restore_metadata_before(context: StepContext) -> dict[str, Any]:
    return _plan_metadata("restore_metadata_before", "pre-database", context)


@declared(answers=PLAN_ANSWER)
def plan_restore_metadata_after(context: StepContext) -> dict[str, Any]:
    return _plan_metadata("restore_metadata_after", "post-database", context)


@declared(answers=PLAN_ANSWER)
def plan_restore_encryption_key(context: StepContext) -> dict[str, Any]:
    job = context.entry
    if not (getattr(job, "env_secrets", None) or {}).get("BACKUP_ENCRYPTION_PASSWORD"):
        return _planned("restore_encryption_key", {**_restore(context), "certificate": None},
                        "the backup is not encrypted - no certificate to import")
    name = (getattr(job, "env", None) or {}).get("BACKUP_CERT_NAME", sqlserver_certificate.DEFAULT_NAME)
    return _planned("restore_encryption_key", {**_restore(context), "certificate": str(name)})


@declared(answers=PLAN_ANSWER)
def plan_restore_full(context: StepContext) -> dict[str, Any]:
    return _applies("restore_full", context, required=True)


@declared(answers=PLAN_ANSWER)
def plan_restore_diff(context: StepContext) -> dict[str, Any]:
    return _applies("restore_diff", context, required=False)


@declared(answers=PLAN_ANSWER)
def plan_restore_log(context: StepContext) -> dict[str, Any]:
    return _applies("restore_log", context, required=False)


@declared(answers=PLAN_ANSWER)
def plan_restore_chain(context: StepContext) -> dict[str, Any]:
    return _applies("restore_chain", context, required=True)


@declared(answers=PLAN_ANSWER)
def plan_restore_import(context: StepContext) -> dict[str, Any]:
    return _applies("restore_import", context, required=True)


@declared(answers=PLAN_ANSWER)
def plan_restore_check(context: StepContext) -> dict[str, Any]:
    return _planned("restore_check", {**_restore(context),
                                       "consistency": bool(getattr(context.entry, "checkdb", True))})


@declared(answers=PLAN_ANSWER)
def plan_restore_plain_files_cleared(context: StepContext) -> dict[str, Any]:
    prep = context.prepared
    return _planned("restore_plain_files_cleared", {**_restore(context), "copies": bool(prep.remote)},
                    None if prep.remote else "nothing is staged on the target for this restore")


@declared(answers=PLAN_ANSWER)
def plan_restore_process_done(context: StepContext) -> dict[str, Any]:
    return _planned("restore_process_done", {**_restore(context), "copy_only": bool(context.prepared.copy_only)})


# --------------------------------------------------------------------------- #
# Step 0 - every step of the kind asked, in order
# --------------------------------------------------------------------------- #
def plan_kind(context: StepContext, kind_steps: list[dict[str, Any]],
              live_steps: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Each step of the kind's list (``flow_kind_step``, in order) planned: ``off`` where the entry's config switches
    it off (``off_by``), else its function's plan form. A step whose function the registry does not hold is refused
    by name - the store named a function the code does not have."""
    plans: list[dict[str, Any]] = []
    for item in kind_steps:
        step = live_steps[item["step"]]
        function = step["step_function"]
        where = f"{context.app} {getattr(context.entry, 'backup_id', None) or context.entry.restore_id}, " \
                f"step {item['number']} ({step['code']})"
        if function not in STEP_FUNCTIONS:
            raise StepPlanError(f"{where}: the step function {function} is not one the code holds - the kind's list "
                                "names it; correct the list with `db flow-steps set`.")
        switched = stated_off(step["off_by"], context.fields, where=where)
        if switched is not None:
            plan = _off(function, switched[0], switched[1], f"{switched[0]} is {json.dumps(switched[1])} on the "
                                                            "entry", {})
        else:
            plan = STEP_FUNCTIONS[function].plan(context)
        plans.append({"number": item["number"], "step": step["code"], "plan": plan})
    return plans


def step_name(template: str, facts: dict[str, Any], *, where: str) -> str:
    """A step's name with each ``{field}`` filled from its plan's facts. A field the plan does not answer is refused
    by name: a name is never said with a guess in it."""
    names = [field for _text, field, _spec, _conv in string.Formatter().parse(template) if field]
    # A step whose plan says it applies no file states its types as none: its name is said without them ("Restore")
    # - a fact, not a guess. Any other field left empty is refused.
    applies_nothing = facts.get("files") == []
    missing = [field for field in names if field not in facts or facts[field] is None
               or (facts[field] == "" and not applies_nothing)]
    if missing:
        raise StepPlanError(f"{where}: the step's name {template!r} needs {', '.join(missing)}, which its plan does "
                            "not answer.")
    return " ".join(template.format(**{field: facts[field] for field in names}).split())


def runnable(function: str, *, where: str) -> Callable[..., Any]:
    """The function that does ``function``'s work - refused by name where the code holds none yet."""
    held = STEP_FUNCTIONS.get(function)
    if held is None or held.run is None:
        raise StepPlanError(f"{where}: the step function {function} has no run in this version.")
    return held.run


# --------------------------------------------------------------------------- #
# The registry - every name the reference declares, nothing else
# --------------------------------------------------------------------------- #
STEP_FUNCTIONS: dict[str, StepFunction] = {item.name: item for item in (
    StepFunction("plan", plan_plan, plan_kind),
    StepFunction("backup_process_started", plan_backup_process_started, BF.run_process_started),
    StepFunction("backup_recover_full", plan_backup_recover_full, BF.run_recover),
    StepFunction("backup_recover_diff", plan_backup_recover_diff, BF.run_recover),
    StepFunction("backup_recover_log", plan_backup_recover_log, BF.run_recover),
    StepFunction("backup_started", plan_backup_started, BF.run_backup_started),
    StepFunction("backup_done", plan_backup_done, BF.run_backup_done),
    StepFunction("copy_started", plan_copy_started, O.start_offload_run),
    StepFunction("copy_done", plan_copy_done, O.offload_entry),
    StepFunction("encrypt_started", plan_encrypt_started, O.sealing_of),
    StepFunction("encrypt_done", plan_encrypt_done, O.encrypt_copies),
    StepFunction("backup_plain_files_cleared", plan_backup_plain_files_cleared, O.release_sources),
    StepFunction("repository_upkeep", plan_repository_upkeep, O.prune_repository),
    StepFunction("backup_process_done", plan_backup_process_done, O.finish_offload_run),
    StepFunction("restore_process_started", plan_restore_process_started, F.run_process_started),
    StepFunction("restore_copy", plan_restore_copy, F.run_copy),
    StepFunction("restore_metadata_before", plan_restore_metadata_before, F.run_metadata_before),
    StepFunction("restore_encryption_key", plan_restore_encryption_key, F.run_encryption_key),
    StepFunction("restore_full", plan_restore_full, F.run_apply),
    StepFunction("restore_diff", plan_restore_diff, F.run_apply),
    StepFunction("restore_log", plan_restore_log, F.run_apply),
    StepFunction("restore_chain", plan_restore_chain, F.run_apply),
    StepFunction("restore_import", plan_restore_import, F.run_apply),
    StepFunction("restore_check", plan_restore_check, F.run_check),
    StepFunction("restore_metadata_after", plan_restore_metadata_after, F.run_metadata_after),
    StepFunction("restore_plain_files_cleared", plan_restore_plain_files_cleared, F.run_plain_files_cleared),
    StepFunction("restore_process_done", plan_restore_process_done, F.run_process_done),
)}
