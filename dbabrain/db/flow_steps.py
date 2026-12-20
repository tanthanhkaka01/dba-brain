"""The step lists of every backup and restore, as rows of the backup catalog (2.5.0, item 2.2.0.5).

The operator, 2026-12-17: *each backup and each restore has its list of steps, kept in the DB - backup full is one,
backup diff another, backup log another; restore mssql is one, oracle another*. Before, the steps were written in
the code, in five places that each said them their own way, and restore run 21724's step 1 promised *5 RMAN_L0,
6 RMAN_L1, 7 ARCHIVELOG* for one RMAN DUPLICATE that applies all three in step 5. The plan is
``audits/20261217_plan_backup_restore_steps_in_the_store.md``.

Six tables (catalog schema 23, :mod:`dbabrain.db.backup_catalog`):

* ``flow_steps``       one row per step, by its unique code - its name, the function that does it, whether a
  failure in it can be recovered and how, and the config fields that switch it off. One step is defined once
  and attached to as many kinds as run it.
* ``flow_kinds``       one row per kind of backup or restore (``backup.sqlserver.full``, ``restore.oracle.imp``).
* ``flow_kind_match``  the fields an entry must hold, every one, to be of a kind.
* ``flow_kind_steps``  a kind's list: each step at its number, from 0 (the plan).
* ``run_steps``        one row per step of one run, copied from its kind's list when the run starts - a later
  edit never changes a run already going (the operator: *it runs the plan it had when it started*).
* ``flow_seed_loads``  each revision of the packaged seed the start wrote, with every row it replaced.

**Where the first rows come from.** A store is not empty on its first day: the lists ship as
``catalogue/flow_steps_seed.json``, held by its model (``flow_steps_seed`` in the reference), and the start
writes a revision the store does not hold yet (:func:`hold_seed`). Between versions the store is the authority;
``db.cli flow-steps`` edits it, each change a new revision with the old row soft-deleted - never a ``DELETE``
and never by hand in SQL. **A new version's list is followed** (the operator, 2026-12-17): a seed revision the
store has not had is written over the kinds it names, and an operator's edit it replaces is named in its
``flow_seed_loads`` row.

What a value may be - a step's function, its recoverability, a run step's state - is the reference's
(``flow_step``, ``flow_kind``, ``run_step``), read from the generated models: never a list written here.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal, get_args, get_origin

from dbabrain.lib import errors, model_rules
from dbabrain.db.store_base import utc_now_text

#: The packaged seed - beside the code, so every install has the same first lists.
SEED_PATH = Path(__file__).resolve().parent / "catalogue" / "flow_steps_seed.json"
SEED_OBJECT = "flow_steps_seed"
#: The seed's revision is kept in ``schema_meta`` under this name, beside the catalog's own version: a process
#: whose store holds both reads one row each and builds nothing.
SEED_OWNER = "FlowStepsSeed"
REQUEST = "input_flow_steps"
ANSWER = "output_flow_steps"
#: The function of step 0: it plans every other step, so it is each list's first and nothing else's.
PLAN_FUNCTION = "plan"
#: The number step 0 holds in every list - the plan, before anything runs.
PLAN_NUMBER = 0


class FlowStepsError(errors.OperationFailed):
    """A list refused - by its model, by a rule across its records, or because the store holds it otherwise."""


def allowed(object_name: str, field: str) -> tuple[str, ...]:
    """The values the reference allows ``object_name.field`` - its ``Literal`` in the generated model."""
    annotation = model_rules.model_of(object_name).model_fields[field].annotation
    # ``Literal[...]``, or ``Literal[...] | None`` for a nullable field.
    literals = [annotation] if get_origin(annotation) is Literal else [
        argument for argument in get_args(annotation) if get_origin(argument) is Literal]
    found = [str(value) for literal in literals for value in get_args(literal)]
    if not found:
        raise FlowStepsError(f"the reference states no values for {object_name}.{field}")
    return tuple(found)


def check_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


# --------------------------------------------------------------------------- #
# The seed and the rules across its records
# --------------------------------------------------------------------------- #
def read_seed(path: Path | str = SEED_PATH) -> dict[str, Any]:
    """The seed at ``path``, held to its model and to the rules across its records, or :class:`FlowStepsError`."""
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise FlowStepsError(f"the step lists' seed {path} cannot be read: {exc}") from exc
    try:
        model_rules.validated(SEED_OBJECT, document, where=str(path), side="input")
    except model_rules.DeclarationError as exc:
        raise FlowStepsError(str(exc)) from exc
    refused = lists_refused(document["steps"], document["kinds"])
    if refused:
        raise FlowStepsError(f"{path}: " + "; ".join(refused))
    return document


def _step_refused(step: dict[str, Any]) -> list[str]:
    said = []
    if (step["recoverable"] == "no") != bool(str(step["why_not_recoverable"]).strip()):
        said.append(f"step {step['code']}: why_not_recoverable is said exactly where recoverable is no")
    if len(set(step["off_by"])) != len(step["off_by"]) or not all(str(f).strip() for f in step["off_by"]):
        said.append(f"step {step['code']}: off_by names each field once, none blank")
    return said


def _kind_refused(kind: dict[str, Any], steps: dict[str, dict[str, Any]]) -> list[str]:
    code, said = kind["code"], []
    if (kind["app"] == "backup") != (kind["level"] is not None):
        said.append(f"kind {code}: a backup kind states its level, a restore kind none")
    fields = [item["field"] for item in kind["match"]]
    if not fields:
        said.append(f"kind {code}: no match - no entry could be of it")
    for field in sorted({f for f in fields if fields.count(f) > 1}):
        said.append(f"kind {code}: the field {field} is matched twice")
    numbers = [item["number"] for item in kind["steps"]]
    for number in sorted({n for n in numbers if numbers.count(n) > 1}):
        said.append(f"kind {code}: the number {number} is used twice")
    if sorted(set(numbers)) != list(range(len(set(numbers)))):
        said.append(f"kind {code}: its numbers run from 0 with no gap, not {sorted(set(numbers))}")
    named = [item["step"] for item in kind["steps"]]
    for step in sorted({s for s in named if named.count(s) > 1}):
        said.append(f"kind {code}: the step {step} is attached twice")
    for step in sorted(set(named) - set(steps)):
        said.append(f"kind {code}: the step {step} is not a live step")
    by_number = {item["number"]: item["step"] for item in kind["steps"]}
    planners = [n for n, s in by_number.items() if s in steps and steps[s]["step_function"] == PLAN_FUNCTION]
    if planners != [PLAN_NUMBER]:
        said.append(f"kind {code}: step 0, and only step 0, is the plan (a step whose function is "
                    f"{PLAN_FUNCTION}) - found at {sorted(planners) or 'no number'}")
    return said


def lists_refused(steps: list[dict[str, Any]], kinds: list[dict[str, Any]]) -> list[str]:
    """Every rule across the records that one record's model cannot hold, each said by name; empty when none."""
    said = []
    codes = [step["code"] for step in steps]
    for code in sorted({c for c in codes if codes.count(c) > 1}):
        said.append(f"the step code {code} is held by two steps")
    kind_codes = [kind["code"] for kind in kinds]
    for code in sorted({c for c in kind_codes if kind_codes.count(c) > 1}):
        said.append(f"the kind code {code} is held by two kinds")
    by_code = {step["code"]: step for step in steps}
    for step in steps:
        said.extend(_step_refused(step))
    for kind in kinds:
        said.extend(_kind_refused(kind, by_code))
    return said


# --------------------------------------------------------------------------- #
# The store's live rows, in the seed's own shape
# --------------------------------------------------------------------------- #
_STEP_FIELDS = ("code", "name", "step_function", "recoverable", "recovered_by", "why_not_recoverable")
_KIND_FIELDS = ("code", "app", "engine", "level", "description")


def _step_record(row: Any) -> dict[str, Any]:
    record = {name: row[name] for name in _STEP_FIELDS}
    record["off_by"] = list(json.loads(row["off_by_json"] or "[]"))
    return record


def live_steps(conn: Any) -> dict[str, dict[str, Any]]:
    """Every live step by its code, as a ``flow_step`` record, with its row id under ``_id``."""
    rows = conn.execute("SELECT * FROM flow_steps WHERE deleted_at IS NULL ORDER BY code").fetchall()
    return {str(row["code"]): {**_step_record(row), "_id": int(row["flow_step_id"]),
                               "_written_by": row["written_by"]} for row in rows}


def live_kinds(conn: Any) -> dict[str, dict[str, Any]]:
    """Every live kind by its code, as a ``flow_kind`` record with its match and its list, ids under ``_id``."""
    kinds: dict[str, dict[str, Any]] = {}
    for row in conn.execute("SELECT * FROM flow_kinds WHERE deleted_at IS NULL ORDER BY code").fetchall():
        kind_id = int(row["flow_kind_id"])
        match = conn.execute("SELECT field, value FROM flow_kind_match WHERE flow_kind_id = ? AND deleted_at IS NULL "
                             "ORDER BY field", (kind_id,)).fetchall()
        steps = conn.execute(
            "SELECT ks.number, s.code FROM flow_kind_steps ks JOIN flow_steps s ON s.flow_step_id = ks.flow_step_id "
            "WHERE ks.flow_kind_id = ? AND ks.deleted_at IS NULL ORDER BY ks.number", (kind_id,)).fetchall()
        kinds[str(row["code"])] = {
            **{name: row[name] for name in _KIND_FIELDS},
            "match": [{"field": m["field"], "value": m["value"]} for m in match],
            "steps": [{"number": int(s["number"]), "step": s["code"]} for s in steps],
            "_id": kind_id, "_written_by": row["written_by"]}
    return kinds


#: The steps that carry on earlier runs: one that failed leaves nothing of its own to carry on - the earlier runs' own
#: rows stay open, and the next one reads them itself.
RECOVER_STEPS = ("backup_recover_full", "backup_recover_diff", "backup_recover_log")


def open_backup_steps(conn: Any, *, server_id: str = "", level: str = "", backup_id: str = "") -> list[dict[str, Any]]:
    """The steps a later run may carry on: failed, marked ``recoverable: yes``, of earlier runs - oldest first, each
    as its run_steps row with its run's ``backup_id``. Read only: what a recover step's plan lists.

    A recover step asks by the server and the run's level, never by an entry's name: an entry renamed since still has
    its runs found. The offload pass asks by ``backup_id``, the entry whose repository steps it carries out."""
    if not server_id and not backup_id:
        raise FlowStepsError("open_backup_steps names a server, with a level, or a backup entry")
    asked = {"br.server_id": server_id, "br.level": level, "br.backup_id": backup_id}
    where = "".join(f"AND {column} = ? " for column, value in asked.items() if value)
    marks = ", ".join("?" for _ in RECOVER_STEPS)
    rows = conn.execute(
        "SELECT rs.run_step_id, rs.backup_run_id, rs.kind_code, rs.step_code, rs.name, rs.number, rs.error_text, "
        "rs.ended_at, br.backup_id FROM run_steps rs JOIN backup_runs br ON br.backup_run_id = rs.backup_run_id "
        f"WHERE rs.state = 'failed' AND rs.recoverable = 'yes' AND rs.step_code NOT IN ({marks}) {where}"
        "ORDER BY br.started_at, rs.backup_run_id, rs.number",
        (*RECOVER_STEPS, *(value for value in asked.values() if value))).fetchall()
    return [{name: row[name] for name in ("run_step_id", "backup_run_id", "backup_id", "kind_code", "step_code",
                                          "name", "number", "error_text", "ended_at")} for row in rows]


def runs_waiting_for_encryption(conn: Any, *, backup_id: str) -> list[dict[str, Any]]:
    """The entry's backup runs whose encryption was begun and is not said done - ``{backup_run_id, job_run_id}``,
    oldest first. A run whose encryption ended, failed or was never begun is none of them."""
    return [{"backup_run_id": int(row["backup_run_id"]), "job_run_id": row["job_run_id"]} for row in conn.execute(
        "SELECT br.backup_run_id, br.job_run_id FROM backup_runs br "
        "JOIN run_steps begun ON begun.backup_run_id = br.backup_run_id AND begun.step_code = 'encrypt_started' "
        "JOIN run_steps ended ON ended.backup_run_id = br.backup_run_id AND ended.step_code = 'encrypt_done' "
        "WHERE br.backup_id = ? AND begun.state = 'done' AND ended.state IN ('planned', 'running') "
        "ORDER BY br.backup_run_id", (backup_id,)).fetchall()]


def claim_failed_step(conn: Any, run_step_id: int, *, now: str) -> bool:
    """Take one failed step to carry it on: ``running`` from now - or False when another run took it first. One
    statement, so two runs reading the same open step never both carry it."""
    cursor = conn.execute("UPDATE run_steps SET state = 'running', updated_at = ? "
                          "WHERE run_step_id = ? AND state = 'failed'", (now, int(run_step_id)))
    return int(getattr(cursor, "rowcount", 0) or 0) == 1


def close_backup_steps(conn: Any, run_step_ids: list[int], *, state: str, now: str, why: str,
                       by_backup_run_id: int | None = None) -> None:
    """Rows of an earlier backup run closed: ``recovered`` by the run that carried them on, or ``abandoned`` where
    nothing can be. ``why`` is added to each row's own error, never over it."""
    if state not in CLOSING_STATES:
        raise FlowStepsError(f"{state!r} does not close an earlier run's steps ({', '.join(CLOSING_STATES)})")
    for run_step_id in run_step_ids:
        conn.execute(
            "UPDATE run_steps SET state = ?, recovered_by_backup_run_id = ?, updated_at = ?, "
            "ended_at = COALESCE(ended_at, ?), error_text = CASE WHEN COALESCE(error_text, '') = '' THEN ? "
            "ELSE error_text || ' | ' || ? END WHERE run_step_id = ?",
            (state, by_backup_run_id, now, now, str(why)[:2000], str(why)[:2000], int(run_step_id)))


def kind_of(conn: Any, *, app: str, value_of: Any, where: str) -> dict[str, Any]:
    """The one live kind of ``app`` whose every match the entry holds - ``value_of(field)`` reads the entry's stated
    value of a field, ``""`` where it states none. No kind, or two, is refused by name: a run never guesses its list.

    Matched as rows, never as an ``if``: the fields come from ``flow_kind_match``, so a kind added by
    ``db flow-steps set`` is found the same way as a shipped one."""
    found = [kind for kind in live_kinds(conn).values() if kind["app"] == app and kind["match"]
             and all(str(value_of(item["field"])) == str(item["value"]) for item in kind["match"])]
    if len(found) == 1:
        return found[0]
    fields = sorted({item["field"] for kind in live_kinds(conn).values() if kind["app"] == app
                     for item in kind["match"]})
    stated = ", ".join(f"{field}={value_of(field)!r}" for field in fields)
    if not found:
        raise FlowStepsError(f"{where}: no {app} kind of the store matches the entry ({stated}) - its list of steps "
                             "cannot be read; add the kind with `db flow-steps set`, or correct the entry")
    raise FlowStepsError(f"{where}: the entry ({stated}) matches {len(found)} {app} kinds - "
                         f"{', '.join(kind['code'] for kind in found)}; a run follows one list")


_RUN_STEP_COLUMNS = ("run_step_id", "restore_run_id", "backup_run_id", "kind_code", "step_code", "name", "number",
                     "state", "recoverable", "off_field", "off_value", "plan_json", "result_json", "error_text",
                     "started_at", "ended_at", "recovered_by_restore_run_id", "recovered_by_backup_run_id")


def write_run_steps(conn: Any, *, kind: dict[str, Any], rows: list[dict[str, Any]], now: str,
                    restore_run_id: int | None = None, backup_run_id: int | None = None) -> list[int]:
    """One ``run_steps`` row per step of a restore run or a backup run (one of the two, as the table's check holds),
    copied from its kind's list as it is now - a later edit of the list never changes a run already going. ``rows``:
    ``number``, ``step``, ``name``, ``state``, ``off_field``, ``off_value``, ``plan`` (and ``result``, ``error_text``,
    ``started_at``, ``ended_at`` where already known); the recoverability is the step's own. Their ids, in order."""
    if (restore_run_id is None) == (backup_run_id is None):
        raise FlowStepsError(f"kind {kind['code']}: a run's steps belong to one restore run or one backup run")
    steps = live_steps(conn)
    held = {int(row["number"]): int(row["flow_kind_step_id"]) for row in conn.execute(
        "SELECT number, flow_kind_step_id FROM flow_kind_steps WHERE flow_kind_id = ? AND deleted_at IS NULL",
        (int(kind["_id"]),)).fetchall()}
    ids = []
    for row in rows:
        if int(row["number"]) not in held:
            raise FlowStepsError(f"kind {kind['code']}: holds no step {row['number']} - its list changed while the "
                                 "run was planned")
        ids.append(_insert(conn, "run_steps", {
            "flow_kind_step_id": held[int(row["number"])],
            "restore_run_id": None if restore_run_id is None else int(restore_run_id),
            "backup_run_id": None if backup_run_id is None else int(backup_run_id),
            "kind_code": kind["code"], "step_code": row["step"], "name": row["name"], "number": int(row["number"]),
            "state": row["state"], "recoverable": steps[row["step"]]["recoverable"],
            "off_field": row.get("off_field"), "off_value": row.get("off_value"),
            "plan_json": json.dumps(row["plan"]) if row.get("plan") is not None else None,
            "result_json": json.dumps(row["result"], default=str) if row.get("result") is not None else None,
            "error_text": str(row.get("error_text") or ""), "started_at": row.get("started_at"),
            "ended_at": row.get("ended_at"), "created_at": now, "updated_at": now}))
    return ids


def set_run_step(conn: Any, run_step_id: int, *, state: str, now: str, result: Any = None, error_text: str = "",
                 started: bool = False, ended: bool = False, recoverable: str | None = None) -> None:
    """Move one run step on: ``running`` with its start, ``done`` or ``failed`` with its end, its answer and why.
    ``recoverable``: a failure that no rerun can mend though its step can be (a backup file that differs from its
    catalog, a database the check found corrupt) is recorded ``no`` on its own row - the step's list is unchanged."""
    if state not in allowed("run_step", "state"):
        raise FlowStepsError(f"run step {run_step_id}: {state!r} is not a run step's state")
    values: dict[str, Any] = {"state": state, "updated_at": now}
    if recoverable is not None:
        if recoverable not in allowed("run_step", "recoverable"):
            raise FlowStepsError(f"run step {run_step_id}: {recoverable!r} is not a run step's recoverable")
        values["recoverable"] = recoverable
    if started:
        values["started_at"] = now
    if ended:
        values["ended_at"] = now
    if result is not None:
        values["result_json"] = json.dumps(result, default=str)
    if error_text:
        values["error_text"] = str(error_text)[:4000]
    columns = list(values)
    conn.execute(f"UPDATE run_steps SET {', '.join(f'{name} = ?' for name in columns)} WHERE run_step_id = ?",
                 (*(values[name] for name in columns), int(run_step_id)))


#: A failed row nothing later mends: a backup that wrote nothing usable, or a restore whose file is not what its catalog
#: says or gives a database the check finds corrupt - the same files give the same result (the plan's section 5).
NOT_RECOVERABLE = "no"
#: The declared answer of a step that ran - a backup's and a restore's alike, its row's ``result_json``.
RUN_STEP_ANSWER = "output_run_step"


def step_answer(row: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    """:data:`RUN_STEP_ANSWER` of the step of ``row``: done, and what it did."""
    return {"number": int(row["number"]), "step": row["step"], "name": row["name"], "state": "done", "facts": facts}


def run_steps_of(conn: Any, *, restore_run_id: int | None = None,
                 backup_run_id: int | None = None) -> list[dict[str, Any]]:
    """A restore run's or a backup run's steps in their order, each as its row - what the run said it would do and
    what it did. A run from before 2.5.0 holds none: nothing is invented for it."""
    column, run_id = ("restore_run_id", restore_run_id) if restore_run_id is not None else (
        "backup_run_id", backup_run_id)
    if run_id is None:
        raise FlowStepsError("run_steps_of names one restore run or one backup run")
    rows = conn.execute(f"SELECT * FROM run_steps WHERE {column} = ? ORDER BY number", (int(run_id),)).fetchall()
    return [{name: row[name] for name in _RUN_STEP_COLUMNS} for row in rows]


def close_running_backup_steps(conn: Any, *, backup_id: str, error_text: str, now: str) -> list[int]:
    """The steps a backup entry's runs left ``running`` when no process of the entry is running - its backup jobs
    and its offload all ended: each ``failed`` with why, never left running for ever (2.5.0, 2.2.0.5 S5, the plan's
    UC-239-TC19). The backup runs whose steps it closed."""
    rows = conn.execute(
        "SELECT rs.run_step_id, rs.backup_run_id FROM run_steps rs JOIN backup_runs br "
        "ON br.backup_run_id = rs.backup_run_id WHERE br.backup_id = ? AND rs.state = 'running'",
        (str(backup_id),)).fetchall()
    for row in rows:
        conn.execute("UPDATE run_steps SET state = 'failed', error_text = ?, ended_at = ?, updated_at = ? "
                     "WHERE run_step_id = ?", (str(error_text)[:4000], now, now, int(row["run_step_id"])))
    return sorted({int(row["backup_run_id"]) for row in rows})


def close_running_steps(conn: Any, *, restore_run_id: int, error_text: str, now: str) -> int:
    """A run whose process is proven gone: each step it left ``running`` is ``failed`` with why - never left running
    for ever. Steps it never reached stay ``planned``. How many it closed."""
    cursor = conn.execute(
        "UPDATE run_steps SET state = 'failed', error_text = ?, ended_at = ?, updated_at = ? "
        "WHERE restore_run_id = ? AND state = 'running'", (str(error_text)[:4000], now, now, int(restore_run_id)))
    return max(int(getattr(cursor, "rowcount", 0) or 0), 0)


#: The run step states a later run closes an earlier run's open rows with (2.5.0, 2.2.0.5 S4): ``recovered`` by the
#: run that carried it on, ``abandoned`` with why where it is not carried on.
CLOSING_STATES = ("recovered", "abandoned")
#: The states of a row an earlier run left open - not done, not switched off.
OPEN_STATES = ("failed", "running", "planned")


def prior_restore_runs(conn: Any, *, restore_id: str, kind_code: str, before: int) -> list[dict[str, Any]]:
    """The earlier runs of ``restore_id`` that hold ``run_steps`` of ``kind_code``, newest first - what a rerun reads
    to carry one on (section 5.1). ``before``: the run asking, left out. A run from before 2.5.0 holds no steps and is
    not among them: there is nothing to read, and nothing is invented for it."""
    sql = ("SELECT r.restore_run_id, r.phase, r.error_text FROM restore_runs r WHERE r.restore_id = ? AND EXISTS "
           "(SELECT 1 FROM run_steps s WHERE s.restore_run_id = r.restore_run_id AND s.kind_code = ?)")
    sql += " AND r.restore_run_id < ?"
    params: tuple[Any, ...] = (str(restore_id), str(kind_code), int(before))
    return [{"restore_run_id": int(row["restore_run_id"]), "phase": str(row["phase"]),
             "error_text": str(row["error_text"] or "")}
            for row in conn.execute(sql + " ORDER BY r.restore_run_id DESC", params).fetchall()]


def open_restore_runs_before(conn: Any, *, restore_id: str, before: int, actions: tuple[str, ...]
                             ) -> list[dict[str, Any]]:
    """The runs of ``restore_id`` of ``actions`` opened before ``before`` and not ended - a run still going, or one
    whose process ended and the sweep has not closed (1.506)."""
    marks = ", ".join("?" for _ in actions)
    rows = conn.execute(f"SELECT restore_run_id, phase FROM restore_runs WHERE restore_id = ? AND action IN ({marks}) "
                        "AND ended_at IS NULL AND restore_run_id < ? ORDER BY restore_run_id",
                        (str(restore_id), *actions, int(before))).fetchall()
    return [{"restore_run_id": int(row["restore_run_id"]), "phase": str(row["phase"])} for row in rows]


def carried_from(rows: list[dict[str, Any]]) -> set[int]:
    """The earlier runs a run's rows were carried over from - the runs it carried on."""
    found = set()
    for row in rows:
        result = json.loads(row["result_json"]) if row["result_json"] else None
        if isinstance(result, dict) and result.get("carried_from") is not None:
            found.add(int(result["carried_from"]))
    return found


def close_open_steps(conn: Any, *, restore_run_id: int, state: str, now: str, why: str,
                     by_restore_run_id: int | None = None) -> int:
    """An earlier run's open rows closed by a later run: ``recovered`` (``by_restore_run_id`` carried it on) or
    ``abandoned`` (not carried on). ``why`` is added to each row's own error, never over it. How many it closed."""
    if state not in CLOSING_STATES:
        raise FlowStepsError(f"run {restore_run_id}: {state!r} does not close an earlier run's steps "
                             f"({', '.join(CLOSING_STATES)})")
    marks = ", ".join("?" for _ in OPEN_STATES)
    cursor = conn.execute(
        "UPDATE run_steps SET state = ?, recovered_by_restore_run_id = ?, updated_at = ?, error_text = "
        "CASE WHEN error_text = '' THEN ? ELSE error_text || ' | ' || ? END "
        f"WHERE restore_run_id = ? AND state IN ({marks})",
        (state, by_restore_run_id, now, str(why)[:2000], str(why)[:2000], int(restore_run_id), *OPEN_STATES))
    return max(int(getattr(cursor, "rowcount", 0) or 0), 0)


def _public(record: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in record.items() if not name.startswith("_")}


def _same_kind(live: dict[str, Any], wanted: dict[str, Any]) -> bool:
    def norm(kind: dict[str, Any]) -> dict[str, Any]:
        public = _public(kind)
        return {**public, "match": sorted((m["field"], m["value"]) for m in public["match"]),
                "steps": sorted((s["number"], s["step"]) for s in public["steps"])}
    return norm(live) == norm(wanted)


# --------------------------------------------------------------------------- #
# Writing a revision - soft delete, then the new row
# --------------------------------------------------------------------------- #
def _insert(conn: Any, table: str, values: dict[str, Any]) -> int:
    columns = list(values)
    cursor = conn.execute(f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
                          tuple(values[name] for name in columns))
    return int(cursor.lastrowid)


def _retire_rows(conn: Any, table: str, where: str, params: tuple[Any, ...], now: str) -> None:
    conn.execute(f"UPDATE {table} SET deleted_at = ?, updated_at = ? WHERE {where} AND deleted_at IS NULL",
                 (now, now, *params))


def write_step(conn: Any, step: dict[str, Any], *, written_by: str, reason: str, now: str) -> int:
    """The step as a new revision: the live row of its code soft-deleted, the new one added, and every kind that
    held the old one given the new one at the same number. Its id."""
    live = live_steps(conn).get(step["code"])
    if live is not None:
        _retire_rows(conn, "flow_steps", "flow_step_id = ?", (live["_id"],), now)
    step_id = _insert(conn, "flow_steps", {
        **{name: step[name] for name in _STEP_FIELDS}, "off_by_json": json.dumps(list(step["off_by"])),
        "written_by": written_by, "reason": reason, "created_at": now, "updated_at": now})
    if live is not None:
        held = conn.execute("SELECT flow_kind_id, number FROM flow_kind_steps WHERE flow_step_id = ? "
                            "AND deleted_at IS NULL", (live["_id"],)).fetchall()
        _retire_rows(conn, "flow_kind_steps", "flow_step_id = ?", (live["_id"],), now)
        for row in held:
            _insert(conn, "flow_kind_steps", {"flow_kind_id": int(row["flow_kind_id"]), "flow_step_id": step_id,
                                              "number": int(row["number"]), "written_by": written_by,
                                              "created_at": now, "updated_at": now})
    return step_id


def write_kind(conn: Any, kind: dict[str, Any], *, written_by: str, reason: str, now: str) -> int:
    """The kind as a new revision, with its match and its whole list: the live row of its code and its children
    soft-deleted, the new ones added. Every step it names must be live. Its id."""
    steps = live_steps(conn)
    missing = sorted({item["step"] for item in kind["steps"]} - set(steps))
    if missing:
        raise FlowStepsError(f"kind {kind['code']}: {', '.join(missing)} is not a live step")
    live = live_kinds(conn).get(kind["code"])
    if live is not None:
        for table in ("flow_kind_match", "flow_kind_steps"):
            _retire_rows(conn, table, "flow_kind_id = ?", (live["_id"],), now)
        _retire_rows(conn, "flow_kinds", "flow_kind_id = ?", (live["_id"],), now)
    kind_id = _insert(conn, "flow_kinds", {
        **{name: kind[name] for name in _KIND_FIELDS}, "written_by": written_by, "reason": reason,
        "created_at": now, "updated_at": now})
    for item in kind["match"]:
        _insert(conn, "flow_kind_match", {"flow_kind_id": kind_id, "field": item["field"], "value": item["value"],
                                          "created_at": now, "updated_at": now})
    for item in kind["steps"]:
        _insert(conn, "flow_kind_steps", {"flow_kind_id": kind_id, "flow_step_id": steps[item["step"]]["_id"],
                                          "number": int(item["number"]), "written_by": written_by,
                                          "created_at": now, "updated_at": now})
    return kind_id


def _seed_said(revision: int) -> str:
    return f"seed:{revision}"


def hold_seed(conn: Any, seed: dict[str, Any], *, app_version: str) -> dict[str, Any]:
    """Write the seed's revision over the kinds and steps it names, where the store holds them otherwise.

    Only a revision the store has not had: one it holds already leaves every list as it is - between versions
    the store is the authority. A row it replaces that an operator wrote (``written_by`` not a seed's) is named
    in ``replaced``; both lists are kept on the revision's ``flow_seed_loads`` row. A step or kind the seed does
    not name is left alone: an operator may have added one. ``{"revision", "loaded", "changes", "replaced"}``."""
    revision = int(seed["revision"])
    had = conn.execute("SELECT flow_seed_load_id FROM flow_seed_loads WHERE revision = ?", (revision,)).fetchone()
    if had is not None:
        return {"revision": revision, "loaded": False, "changes": [], "replaced": []}
    now, by = utc_now_text(), _seed_said(revision)
    reason = f"the seed of revision {revision}, shipped with {app_version or 'this version'}"
    changes: list[str] = []
    replaced: list[str] = []
    steps = live_steps(conn)
    for step in seed["steps"]:
        live = steps.get(step["code"])
        if live is not None and _public(live) == step:
            continue
        if live is not None and not str(live["_written_by"]).startswith("seed:"):
            replaced.append(f"step {step['code']} as {live['_written_by']} wrote it")
        write_step(conn, step, written_by=by, reason=reason, now=now)
        changes.append(f"step {step['code']} {'revised' if live is not None else 'added'}")
    kinds = live_kinds(conn)
    for kind in seed["kinds"]:
        live = kinds.get(kind["code"])
        if live is not None and _same_kind(live, kind):
            continue
        if live is not None and not str(live["_written_by"]).startswith("seed:"):
            replaced.append(f"kind {kind['code']} as {live['_written_by']} wrote it")
        write_kind(conn, kind, written_by=by, reason=reason, now=now)
        changes.append(f"kind {kind['code']} {'revised' if live is not None else 'added'}")
    _insert(conn, "flow_seed_loads", {"revision": revision, "app_version": app_version, "loaded_at": now,
                                      "changes_json": json.dumps(changes), "replaced_json": json.dumps(replaced)})
    return {"revision": revision, "loaded": True, "changes": changes, "replaced": replaced}


# --------------------------------------------------------------------------- #
# db.cli flow-steps
# --------------------------------------------------------------------------- #
def _refused(request: Any) -> str:
    """Why the request is refused against ``input_flow_steps``, and what its operation needs; empty when it holds."""
    try:
        model_rules.validated(REQUEST, request, where="request", side="input")
    except model_rules.DeclarationError as exc:
        return str(exc)
    operation = request["operation"]
    needs = {"show": ("kind", "step"), "retire": ("kind", "step"), "set": ("flow_step", "flow_kind")}.get(operation)
    if needs and sum(1 for name in needs if name in request) != 1:
        return f"{operation} takes exactly one of {' or '.join(needs)}"
    if operation in ("set", "retire"):
        absent = [name for name in ("reason", "by") if not str(request.get(name) or "").strip()]
        if absent:
            return f"{operation} needs {' and '.join(absent)}: a revision says who made it and why"
    if operation == "set" and "new" not in request:
        return "set needs new: true for a code not live yet, false for a revision of a live one"
    return ""


def _answer(operation: str, *, applied: bool, kinds: list[dict[str, Any]], steps: list[dict[str, Any]],
            changes: list[str]) -> dict[str, Any]:
    answer = {"operation": operation, "applied": applied, "kinds": [_public(k) for k in kinds],
              "steps": [_public(s) for s in steps], "changes": changes}
    model_rules.validated(ANSWER, answer, where=f"flow-steps {operation}")
    return answer


def _set(conn: Any, request: dict[str, Any], now: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    steps, kinds = live_steps(conn), live_kinds(conn)
    new, by, reason = bool(request["new"]), str(request["by"]), str(request["reason"])
    written_by = f"command:{by}"
    if "flow_step" in request:
        step = dict(request["flow_step"])
        held = step["code"] in steps
        if new and held:
            raise FlowStepsError(f"the step code {step['code']} is held by a live step - a code is one step's")
        if not new and not held:
            raise FlowStepsError(f"no live step has the code {step['code']} - set it with new true")
        refused = _step_refused(step)
        if refused:
            raise FlowStepsError("; ".join(refused))
        holders = [code for code, kind in kinds.items() if any(s["step"] == step["code"] for s in kind["steps"])]
        write_step(conn, step, written_by=written_by, reason=reason, now=now)
        _hold_the_store(conn)
        verb = "added" if new else "revised"
        return [], [step], [f"step {step['code']} {verb}"] + [f"kind {code} holds it at the same number"
                                                               for code in holders]
    kind = dict(request["flow_kind"])
    held = kind["code"] in kinds
    if new and held:
        raise FlowStepsError(f"the kind code {kind['code']} is held by a live kind")
    if not new and not held:
        raise FlowStepsError(f"no live kind has the code {kind['code']} - set it with new true")
    refused = _kind_refused(kind, steps)
    if refused:
        raise FlowStepsError("; ".join(refused))
    write_kind(conn, kind, written_by=written_by, reason=reason, now=now)
    _hold_the_store(conn)
    return [kind], [], [f"kind {kind['code']} {'added' if new else 'revised'}"]


def _hold_the_store(conn: Any) -> None:
    """Every live list held to the rules again, with the change in it: a change that breaks any is refused."""
    refused = lists_refused([_public(s) for s in live_steps(conn).values()],
                            [_public(k) for k in live_kinds(conn).values()])
    if refused:
        raise FlowStepsError("; ".join(refused))


def _retire(conn: Any, request: dict[str, Any], now: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]],
                                                                    list[str]]:
    steps, kinds = live_steps(conn), live_kinds(conn)
    if "step" in request:
        code = request["step"]
        if code not in steps:
            raise FlowStepsError(f"no live step has the code {code}")
        holders = sorted(name for name, kind in kinds.items() if any(s["step"] == code for s in kind["steps"]))
        if holders:
            raise FlowStepsError(f"step {code} is still in the list of {', '.join(holders)} - set those kinds "
                                 "without it first")
        _retire_rows(conn, "flow_steps", "flow_step_id = ?", (steps[code]["_id"],), now)
        return [], [steps[code]], [f"step {code} retired"]
    code = request["kind"]
    if code not in kinds:
        raise FlowStepsError(f"no live kind has the code {code}")
    kind_id = kinds[code]["_id"]
    for table in ("flow_kind_match", "flow_kind_steps", "flow_kinds"):
        _retire_rows(conn, table, "flow_kind_id = ?", (kind_id,), now)
    return [kinds[code]], [], [f"kind {code} retired"]


def run_command(request: Any, connect: Any, *, command: str) -> dict[str, Any]:
    """``db.cli flow-steps``: the envelope, ``output_flow_steps`` in ``data``, or the refusal. ``connect`` opens
    the catalog's connection (its schema built); a write is one transaction, rolled back when it is refused, and
    a dry run is rolled back always."""
    from dbabrain.lib import response

    why = _refused(request)
    if why:
        return response.fail(command, f"{why}. Nothing was written.")
    operation = request["operation"]
    apply = request.get("apply") is True
    with connect() as conn:
        if operation in ("list", "show"):
            steps, kinds = live_steps(conn), live_kinds(conn)
            if operation == "list":
                answer = _answer(operation, applied=False, kinds=list(kinds.values()), steps=list(steps.values()),
                                 changes=[])
                return response.ok(command, message=f"{len(kinds)} kind(s), {len(steps)} step(s)", data=answer)
            name = request.get("kind") or request.get("step")
            found = kinds.get(name) if "kind" in request else steps.get(name)
            if found is None:
                return response.fail(command, f"no live {'kind' if 'kind' in request else 'step'} has the code "
                                              f"{name}")
            answer = _answer(operation, applied=False, kinds=[found] if "kind" in request else [],
                             steps=[found] if "step" in request else [], changes=[])
            return response.ok(command, message=f"{name}", data=answer)
        try:
            kinds_said, steps_said, changes = (_set if operation == "set" else _retire)(conn, request, utc_now_text())
        except FlowStepsError as exc:
            conn.rollback()
            return response.fail(command, f"{exc}. Nothing was written.")
        if not apply:
            conn.rollback()
        answer = _answer(operation, applied=apply, kinds=kinds_said, steps=steps_said, changes=changes)
    verb = "wrote" if apply else "would write"
    return response.ok(command, message=f"{verb}: {'; '.join(changes)}", data=answer)
