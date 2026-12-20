"""A later backup carries on what earlier runs left open (2.5.0, item 2.2.0.5 S6; UC-240).

The operator, 2026-12-17: *a backup recovers through another backup: when a FULL fails at some step, the DIFF or LOG
after it scans and carries it on*. A DIFF runs ``backup_recover_full`` and ``backup_recover_diff`` before its own backup,
a LOG those and ``backup_recover_log``, a FULL none. Each reads the rows earlier runs of its level on the job's server left
``failed`` with ``recoverable: yes``, and carries them on oldest first, through the parts that already did the work:

- a backup whose file was written and not hashed (its ``backup_done``): hashed now, within its own entry's
  ``late_hash_window_seconds``; past it the file is deleted at its source unproven (2.2.0.1) and the step ``abandoned``,
  the run that stands in for it named;
- a run the catalog could not be written for: recorded by its age, held to its kept receipt, or abandoned
  (``unrecorded.carry_on``);
- a repository step: the offload of that run, by its own entry - claimed as any offload is, so two runs never carry the
  same one - and then each row read against what the files are now.

A row is ``recovered`` by tonight's run only on evidence: the offload closed it, or every file of the run is where the
step was to bring it. One that cannot be carried (its entry gone from the configuration, its files gone from their
source) is ``abandoned`` with why. Anything else stays open for the next run. Nothing here holds tonight's own backup
back: what could not be carried is said, and the backup goes on (Q4).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from dbabrain.backup_restore import backup_flow as BF
from dbabrain.db import flow_steps as FS
from dbabrain.lib import errors

#: What became of one earlier run: ``recovered`` - nothing of it is open any more; ``left`` - open still, for a later
#: run, nothing failed now; ``abandoned`` - it cannot be carried on; ``failed`` - carrying it on failed.
RECOVERED, LEFT, ABANDONED, FAILED = "recovered", "left", "abandoned", "failed"
#: The states of a row nothing is left to do for.
CLOSED = ("done", "off", *FS.CLOSING_STATES)


class RecoverError(errors.OperationFailed):
    """An earlier run's step that could not be carried on - named with its run."""


@dataclass
class Carried:
    """One earlier run, as its recover step leaves it."""

    backup_run_id: int
    backup_id: str
    outcome: str
    why: str
    #: The rows this recovery closed, each as ``number name``.
    steps: list[str] = field(default_factory=list)


@dataclass
class Recovery:
    """What a recover step works with: the jobs the pass loaded and the parts that do the work - each given by the
    workflow, so this module decides and they act."""

    catalog: Any
    #: Every job of the configuration (``load_backup_jobs``), and the entries it could not read.
    jobs: Any
    refused: frozenset[str]
    #: The offload entries of those jobs, by ``backup_id``.
    entries: dict[str, Any]
    #: ``hash_late(backup_id, backup_run_id) -> summary``: the scrub, on that run's unhashed files alone.
    hash_late: Any
    #: ``record_late(run, row, jobs, claim) -> output_unrecorded_run``: a run the catalog holds no file of.
    record_late: Any
    #: ``offload(entry, run, steps) -> {"status": ...}``: that run's repository steps carried out and said.
    offload: Any
    #: ``sealed(entry) -> set of file ids``: the entry's copies that are encrypted.
    sealed: Any
    #: ``begins()``: told right before something is done for a run - never for one that only waits.
    begins: Any


def grouped(found: list[dict[str, Any]]) -> list[tuple[int, list[dict[str, Any]]]]:
    """Open steps by their run, the oldest run first (``FS.open_backup_steps``' order)."""
    runs: dict[int, list[dict[str, Any]]] = {}
    for step in found:
        runs.setdefault(int(step["backup_run_id"]), []).append(step)
    return list(runs.items())


def open_repository_steps(catalog: Any, entry: Any, *, taken: set[Any], busy: bool) -> list[dict[str, Any]]:
    """The failed repository steps an offload pass carries on for ``entry``: of runs it has no file left to copy for
    (``taken`` - those go through the pass's own copy), past the entry's pause, and none while one of its backups runs
    (``busy``, 2.2.0.12). A run whose hash is not finished is a later backup's, or the scrub's."""
    if busy:
        return []
    with catalog.connect() as conn:
        found = FS.open_backup_steps(conn, backup_id=entry.backup_id)
    now = datetime.now(timezone.utc)
    return [step for run_id, steps in grouped(found) if run_id not in {int(run) for run in taken if run is not None}
            and not any(step["step_code"] == "backup_done" for step in steps)
            and not waits_until(steps, entry.retry_seconds, now=now) for step in steps]


def _named(rows: list[dict[str, Any]]) -> list[str]:
    return [f"{row['number']} {row['name']}" for row in rows]


def _close(recovery: Recovery, rows: list[dict[str, Any]], *, state: str, why: str,
           by_run_id: int | None = None) -> list[str]:
    if rows:
        with recovery.catalog.connect() as conn:
            FS.close_backup_steps(conn, [row["run_step_id"] for row in rows], state=state, now=BF.utc_now_text(),
                                  why=why, by_backup_run_id=by_run_id)
        for row in rows:
            row["state"] = state
    return _named(rows)


def _abandon(recovery: Recovery, steps: BF.BackupSteps, run: dict[str, Any], why: str,
             closed: list[str] | None = None) -> Carried:
    """Every open row of the run closed ``abandoned``: nothing of it can be carried on, and why."""
    recovery.begins()
    rows = [row for row in steps.rows if row["state"] not in CLOSED]
    return Carried(int(run["backup_run_id"]), str(run["backup_id"]), ABANDONED, why,
                   [*(closed or []), *_close(recovery, rows, state="abandoned", why=why)])


def _moment(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    moment = value if hasattr(value, "astimezone") else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def waits_until(found: list[dict[str, Any]], retry_seconds: int, *, now: datetime) -> str:
    """Until when a run's failed repository step waits its entry's ``offload_retry_interval_seconds`` - ``""`` when it
    may be tried now. A LOG runs every few minutes: without the pause a repository that is down is asked for the same
    FULL on each of them."""
    ended = [moment for moment in (_moment(step.get("ended_at")) for step in found) if moment is not None]
    if not ended:
        return ""
    until = max(ended) + timedelta(seconds=int(retry_seconds))
    return "" if until <= now else until.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def carry_on(found: list[dict[str, Any]], *, by_run_id: int | None, recovery: Recovery,
             now: datetime | None = None) -> list[Carried]:
    """Carry on each earlier run ``found`` names, oldest first; one that fails never stops the next. ``by_run_id``: the
    backup run whose recover step this is - None for an offload pass, whose carried rows are simply ``done``."""
    now = now or datetime.now(timezone.utc)
    carried = []
    for run_id, steps in grouped(found):
        try:
            carried.append(_carry_run(run_id, steps, by_run_id=by_run_id, recovery=recovery, now=now))
        except Exception as exc:  # noqa: BLE001 - one earlier run's failure is its own, said; the next is carried on
            recovery.begins()
            carried.append(Carried(run_id, str(steps[0]["backup_id"]), FAILED,
                                   " ".join(f"{type(exc).__name__}: {exc}".split())[:600]))
    return carried


def _carry_run(run_id: int, found: list[dict[str, Any]], *, by_run_id: int | None, recovery: Recovery,
               now: datetime) -> Carried:
    run = recovery.catalog.backup_run(run_id)
    steps = BF.steps_of(recovery.catalog, run_id)
    backup_id = str(run["backup_id"])
    jobs = [job for job in recovery.jobs if job.backup_id == backup_id]
    if not jobs and backup_id in recovery.refused:
        return Carried(run_id, backup_id, LEFT, f"its entry {backup_id} cannot be read from the configuration now")
    if not jobs:
        return _abandon(recovery, steps, run, f"its entry {backup_id} is no longer in the configuration - where its "
                                              "files go is not known, and never guessed")
    if not any(job.active for job in jobs):
        return Carried(run_id, backup_id, LEFT, f"its entry {backup_id} is switched off")
    closed: list[str] = []
    ended = steps.row("backup_done")
    if any(step["run_step_id"] == ended["run_step_id"] for step in found):
        stopped = _finish_backup(run, steps, ended, jobs, by_run_id=by_run_id, recovery=recovery, closed=closed)
        if stopped is not None:
            return stopped
    # The rows after the backup's own end: what the offload carries out, the process's end among them.
    waiting = [row for row in steps.rows if row["number"] > ended["number"] and row["state"] not in CLOSED]
    if not waiting:
        return Carried(run_id, backup_id, RECOVERED, "", closed)
    return _carry_repository(run, steps, waiting, found, by_run_id=by_run_id, recovery=recovery, now=now, closed=closed)


# --------------------------------------------------------------------------- #
# The backup's own end: a file written, its hash not finished or its run never recorded
# --------------------------------------------------------------------------- #
def _finish_backup(run: dict[str, Any], steps: BF.BackupSteps, row: dict[str, Any], jobs: list[Any], *,
                   by_run_id: int | None, recovery: Recovery, closed: list[str]) -> Carried | None:
    """The files that run wrote and could not hash, read now (section 5.2, step 3 (b)), or the whole run recorded now
    where the catalog holds no file of it (c). None when the run goes on to its repository steps; else what became of
    it."""
    catalog, run_id, backup_id = recovery.catalog, int(run["backup_run_id"]), str(run["backup_id"])

    def claim() -> bool:
        with catalog.connect() as conn:
            if not FS.claim_failed_step(conn, row["run_step_id"], now=BF.utc_now_text()):
                return False
        row["state"] = "running"
        recovery.begins()
        return True

    recorded: dict[str, Any] = {}
    summary: dict[str, Any] = {}
    try:
        if not catalog.backup_run_rows(run_id):
            recorded = recovery.record_late(run, row, jobs, claim)
        elif claim():
            summary = recovery.hash_late(backup_id, run_id)
        else:
            return Carried(run_id, backup_id, LEFT, "another run is carrying it on now")
    except Exception as exc:
        steps.set("backup_done", "failed", ended=True, error_text=f"{type(exc).__name__}: {exc}"[:2000])
        raise RecoverError(f"its files could not be proven now - {type(exc).__name__}: {exc}") from exc
    if recorded.get("outcome") == "waiting":
        return Carried(run_id, backup_id, LEFT, recorded["why"])
    if recorded.get("outcome") == "abandoned":
        return _abandon(recovery, steps, run, recorded["why"])
    files = catalog.backup_run_rows(run_id)
    discarded = list(summary.get("discarded") or [])
    held = [file for file in files if file["verdict"] == "hash_failed" and file["state"] == "present"]
    if held:
        unread = [item for name in ("unhashed", "unreadable", "skipped") for item in summary.get(name) or []]
        said = [f"{item['file']}: {item.get('reason') or item.get('why')}"
                for item in [*unread, *(item for item in discarded if not item["deleted"])]]
        why = "; ".join(dict.fromkeys(said[:5])) or f"{len(held)} file(s) still not hashed"
        steps.set("backup_done", "failed", ended=True, error_text=why[:2000])
        raise RecoverError(why)
    lost = [f"{item['file']}: {item['reason']}" for item in discarded]
    lost += [f"{item['file']['file']}: damaged on its server - {item['reason']}" for item in summary.get("damaged") or []]
    if lost:
        why = "; ".join(lost)
        if not any(file["verdict"] == "ok" for file in files):
            return _abandon(recovery, steps, run, why)
        closed += _close(recovery, [row], state="abandoned", why=why)
        return None
    if recorded and not any(file["verdict"] == "ok" for file in files):
        return _abandon(recovery, steps, run, f"{recorded['why']} - none of them proven: "
                        + "; ".join(f"{file['file_name']} ({file['verdict']})" for file in files[:5]))
    if by_run_id is None:
        steps.set("backup_done", "done", ended=True)
        closed += _named([row])
        return None
    late = ", ".join(f"{item['file']} {item['gap_seconds']} s after its backup ended"
                     for item in summary.get("hashed_late") or [])
    closed += _close(recovery, [row], state="recovered", by_run_id=by_run_id,
                     why=recorded["why"] if recorded else f"hashed late: {late}" if late else "hashed since")
    return None


# --------------------------------------------------------------------------- #
# The repository's steps
# --------------------------------------------------------------------------- #
def _carry_repository(run: dict[str, Any], steps: BF.BackupSteps, waiting: list[dict[str, Any]],
                      found: list[dict[str, Any]], *, by_run_id: int | None, recovery: Recovery, now: datetime,
                      closed: list[str]) -> Carried:
    """That run's copy, encryption, plain files and upkeep, by its own entry's offload - then each row closed by what
    its files are now."""
    catalog, run_id, backup_id = recovery.catalog, int(run["backup_run_id"]), str(run["backup_id"])
    entry = recovery.entries.get(backup_id)
    if entry is None:
        return Carried(run_id, backup_id, LEFT, f"its entry {backup_id} states no repository now "
                                                "(offload_enabled false)", closed)
    files = [file for file in catalog.backup_run_rows(run_id) if file["verdict"] == "ok"]
    gone = [file for file in files if str(file["offload_state"] or "") != "verified" and file["state"] != "present"]
    if files and len(gone) == len(files):
        return _abandon(recovery, steps, run, f"its {len(files)} file(s) are gone from {run['server_id']} and were never "
                                              f"copied - {gone[0]['file_name']}: "
                                              f"{gone[0]['pruned_by'] or gone[0]['state']}", closed)
    ids = {row["run_step_id"] for row in waiting}
    until = waits_until([step for step in found if step["run_step_id"] in ids], entry.retry_seconds, now=now)
    if until:
        return Carried(run_id, backup_id, LEFT, f"tried again from {until} (offload_retry_interval_seconds "
                                                f"{entry.retry_seconds})", closed)
    recovery.begins()
    answer = recovery.offload(entry, run, BF.steps_of(catalog, run_id))
    if answer.get("status") == "already_running":
        return Carried(run_id, backup_id, LEFT, "another pass is carrying out its entry's repository steps now", closed)
    after = BF.steps_of(catalog, run_id)
    proven = proven_steps(entry, catalog.backup_run_rows(run_id), sealed=recovery.sealed)
    rows = [row for row in after.rows if row["run_step_id"] in ids and row["state"] not in ("off", *FS.CLOSING_STATES)]
    ready = [row for row in rows if row["state"] == "done" or row["function"] in proven]
    still = [row for row in rows if row not in ready]
    # The process's end alone left: it was failed or not said for a step that is closed now.
    if not answer.get("error") and [row["function"] for row in still] == [after.last["function"]]:
        ready, still = rows, []
    if by_run_id is None:
        for row in ready:
            if row["state"] != "done":
                after.set(row["function"], "done", started=row["state"] == "planned", ended=True)
        closed = [*closed, *_named(ready)]
    else:
        closed = [*closed, *_close(recovery, ready, state="recovered", why="carried on by a later backup",
                                   by_run_id=by_run_id)]
    if not still:
        return Carried(run_id, backup_id, RECOVERED, "", closed)
    broken = next((row for row in still if row["state"] == "failed"), None)
    if broken is None:
        return Carried(run_id, backup_id, LEFT, f"{len(still)} step(s) left for a later run, from step "
                                                f"{_named(still)[0]}", closed)
    with catalog.connect() as conn:
        error = next(row["error_text"] for row in FS.run_steps_of(conn, backup_run_id=run_id)
                     if row["run_step_id"] == broken["run_step_id"])
    return Carried(run_id, backup_id, FAILED, f"step {_named([broken])[0]}: {error}"[:600], closed)


def proven_steps(entry: Any, files: list[dict[str, Any]], *, sealed: Any) -> set[str]:
    """The repository steps whose work is done for every file of a run, read from the files as they are - a copy another
    pass made, an encryption taken late for the whole entry, a source file released since."""
    files = [file for file in files if file["verdict"] == "ok"]
    if not files or any(str(file["offload_state"] or "") != "verified" for file in files):
        return set()
    proven = {"copy_started", "copy_done"}
    if entry.offload.encrypt and not {int(file["file_id"]) for file in files} <= set(sealed(entry)):
        return proven
    proven |= {"encrypt_started", "encrypt_done"}
    if all(file["state"] != "present" for file in files):
        proven.add("backup_plain_files_cleared")
    return proven
