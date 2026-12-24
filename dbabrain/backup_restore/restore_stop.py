"""Stop a running restore, and close both rows it wrote - ``restore-stop``, the twin of ``backup-stop``.

Why a command: a restore writes two rows, its run (``job_runs``, the claim that refuses a second one) and its
record in the catalog (``restore_runs``, with its files and steps). A person who ends its process ends neither: the
restore stayed in flight on the page, and its claim refused the next restore of the entry.

The process is what is stopped, and only where it runs: a pid read on another host is somebody else's process or
none. So a run of another host or node is left, named with where to stop it, and so is a process that is doing
another entry's work too. The rows are closed after the process is seen to be gone, never before - a claim released
while its owner still works is how two restores met in one database.

What the run had started on its target is not ended here and is said: the step it was in, and the target to look at.
The entry's next run reads what each step left (:mod:`.restore_flow`) and carries on, or starts afresh.
"""

from __future__ import annotations

import socket
from typing import Any

from dbabrain.backup_restore import schedule
from dbabrain.db import flow_steps
from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.db.store import DbaBrainStore, utc_now_text
from dbabrain.lib import integrity, node_identity, process_liveness, run_claim

#: The runs of the catalog a restore entry makes. An offload is a backup entry's.
RESTORE_ACTIONS = (integrity.ACTION_RESTORE, integrity.ACTION_COPY_ONLY)
#: How long the process has to go before it is said not to have stopped.
GRACE_SECONDS = 10.0


def stop_restore(*, app_config: Any, config_path: Any, restore_id: str, notify: Any = None,
                 logger: Any = None) -> dict[str, Any]:
    """Stop every running run of ``restore_id`` this host holds and close both its rows; the entry need not be in the
    configuration any more. ``{"restore_id", "running", "stops", "stopped"}`` - ``running`` the runs found going,
    ``stopped`` true when every one of them was stopped and both its rows closed."""
    store = DbaBrainStore.from_config(app_config)
    catalog = BackupCatalogStore.from_config(app_config)
    # A run whose process is already gone is no run to stop: closed as what it is, like any other of this host.
    schedule.close_this_hosts_ended_runs(app_config=app_config, config_path=config_path, store=store, logger=logger)
    stops = [_stop(process, app_config=app_config, restore_id=restore_id, store=store, catalog=catalog, notify=notify,
                   logger=logger)
             for process in _processes(store, catalog, restore_id=restore_id)]
    return {"restore_id": restore_id, "running": len(stops), "stops": stops,
            "stopped": bool(stops) and all(stop["stopped"] and not stop["not_closed"] for stop in stops)}


def _processes(store: Any, catalog: Any, *, restore_id: str) -> list[dict[str, Any]]:
    """The entry's open rows, by the process that claimed them: one restore is one process, and two rows."""
    found: dict[tuple[str, int | None], dict[str, Any]] = {}

    def of(host: str, pid: int | None, node: str, started: str) -> dict[str, Any]:
        process = found.setdefault((host, pid), {"host": host, "pid": pid, "node": "", "started": "", "job_runs": [],
                                                 "restore_runs": []})
        process["node"], process["started"] = process["node"] or node, process["started"] or started
        return process

    job_code = schedule.restore_job_code(restore_id)
    for row in store.fetch_running_job_runs(job_code):
        if str(row["job_code"]) == job_code:
            metadata = run_claim.row_metadata(row)
            pid, host = run_claim.claim_owner(metadata, host_fallback=run_claim.row_host(row))
            of(host, pid, run_claim.claim_node(metadata), run_claim.claim_started(metadata))["job_runs"].append(row)
    for row in catalog.open_restore_runs():
        if str(row["restore_id"]) == restore_id and row["action"] in RESTORE_ACTIONS:
            pid = None if row["claim_pid"] is None else int(row["claim_pid"])
            of(str(row["node_host"] or ""), pid, str(row["claim_node"] or ""),
               str(row["claim_started"] or ""))["restore_runs"].append(row)
    return list(found.values())


def _stop(process: dict[str, Any], *, app_config: Any, restore_id: str, store: Any, catalog: Any, notify: Any,
          logger: Any) -> dict[str, Any]:
    pid, host = process["pid"], process["host"]
    step = _step_running(catalog, process["restore_runs"])
    answer = {"host": host, "pid": pid, "job_run_ids": [int(row["log_id"]) for row in process["job_runs"]],
              "restore_run_ids": [int(row["restore_run_id"]) for row in process["restore_runs"]],
              "step": step, "stopped": False, "rows_closed": 0, "not_closed": []}
    why_not = _not_from_here(process) or _works_for_another(process, store, catalog, restore_id=restore_id)
    if not why_not and not process_liveness.stop_process_and_children(
            int(pid), started=process["started"], grace_seconds=GRACE_SECONDS):
        why_not = f"pid {pid} is still running: it did not end within {GRACE_SECONDS:.0f} s, or could not be told to"
    if why_not:
        return {**answer, "message": f"Restore {restore_id} NOT stopped - {why_not}."}
    targets = sorted({str(row["target_server_id"] or "") for row in process["restore_runs"]} - {""})
    message = (f"Restore {restore_id} stopped by the operator{f' at step {step}' if step else ''} - pid {pid} on {host} "
               f"and what it had started there ended."
               + (f" What that step had started on {', '.join(targets)} was not looked at: see that it ended before "
                  "the next run." if step and targets else ""))
    now = utc_now_text()
    for row in process["restore_runs"]:
        try:
            closed = catalog.close_ended_restore_run(int(row["restore_run_id"]), error_text=message)["closed"]
        except Exception as exc:  # noqa: BLE001 - said; the claim is released all the same, its process is gone
            answer["not_closed"].append(f"restore run {row['restore_run_id']}: {type(exc).__name__}: {exc}"[:500])
            continue
        answer["rows_closed"] += bool(closed)
    # The claim last: until here a second restore of the entry is refused.
    for row in process["job_runs"]:
        metadata = {**run_claim.row_metadata(row), "stopped_by_operator": {
            "at": now, "stopped": True, "pid": pid, "host": host, "step": step}}
        answer["rows_closed"] += bool(store.update_job_run(
            log_id=int(row["log_id"]), level="error", status="ERROR", message=message, finished_at=now,
            metadata=metadata, only_if_running=True))
    _say(app_config, restore_id=restore_id, message=message, process=process, step=step, notify=notify, logger=logger)
    return {**answer, "stopped": True, "message": message}


def _not_from_here(process: dict[str, Any]) -> str:
    """Why this host cannot stop the process - ``""`` when it can."""
    here, node = socket.gethostname(), node_identity.current()
    pid, host = process["pid"], process["host"]
    alive = (schedule.still_the_process(pid, process["started"]) if pid is not None and host == here else None)
    verdict = run_claim.ended_verdict(host=host, pid=pid, node=process["node"], started="", this_host=here,
                                      this_node=node, pid_alive=alive)
    if host != here or verdict.other_node:
        return f"it runs on {host or 'a host its row does not name'}, not on {here}: run restore-stop there"
    if pid is None or not process["started"]:
        return "its rows do not say which process it is - no pid, or no start of it: nothing is ended on a guess"
    return ""


def _works_for_another(process: dict[str, Any], store: Any, catalog: Any, *, restore_id: str) -> str:
    """What else the same process is doing - another entry's backup, restore or offload would end with it."""
    others = []
    for kind in (schedule.BACKUP_JOB_PREFIX, schedule.RESTORE_JOB_PREFIX, schedule.OFFLOAD_JOB_PREFIX):
        for row in store.fetch_running_job_runs(kind):
            pid, host = run_claim.claim_owner(run_claim.row_metadata(row), host_fallback=run_claim.row_host(row))
            if (host, pid) == (process["host"], process["pid"]) and row["job_code"] != schedule.restore_job_code(restore_id):
                others.append(str(row["job_code"]))
    others += [f"{row['action']} of {row['restore_id']}" for row in catalog.open_restore_runs()
               if (str(row["node_host"] or ""), row["claim_pid"]) == (process["host"], process["pid"])
               and not (str(row["restore_id"]) == restore_id and row["action"] in RESTORE_ACTIONS)]
    if not others:
        return ""
    return f"pid {process['pid']} is doing {', '.join(sorted(set(others)))} too, which would end with it"


def _step_running(catalog: Any, runs: list[dict[str, Any]]) -> str:
    """The step the run is in, by its number and name - ``""`` when it recorded none."""
    if not runs:
        return ""
    with catalog.connect() as conn:
        steps = [step for run in runs for step in flow_steps.run_steps_of(conn, restore_run_id=int(run["restore_run_id"]))
                 if step["state"] == "running"]
    return ", ".join(f"{step['number']} ({step['name']})" for step in steps)


def _say(app_config: Any, *, restore_id: str, message: str, process: dict[str, Any], step: str, notify: Any,
         logger: Any) -> None:
    from dbabrain.backup_restore.events import emit_backup_restore_event

    started = min((str(row["started_at"]) for row in [*process["job_runs"], *process["restore_runs"]]
                   if row["started_at"]), default=None)
    emit_backup_restore_event(
        app_config=app_config, command="restore-stop", phase="ERROR", level="warning", message=message, logger=logger,
        started_at=started, finished_at=utc_now_text(),
        metadata={"restore_id": restore_id, "pid": process["pid"], "host": process["host"], "step": step},
        notify=notify)
