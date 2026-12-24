"""Shared scheduling + run recording for the backup_restore workflow.

Backup jobs and restore entries are scheduled by exactly the same rules, so those rules live
here once instead of being written twice and drifting. A unit of work has a ``time_window`` and
a ``job_code``; the *last run of any status* decides when it runs again, which is why every run
is written to ``job_runs`` before and after it executes - the row is not just a log, it is the
state the next due check reads.

Same contract as sql_tasks, the daemon and metrics (``dbabrain.lib.time_window``): window open,
not already running, ``repeat_interval`` after a success, ``retry_interval`` after a failure, and
a stale ``running`` recovered after its timeout.
"""

from __future__ import annotations

import json
import socket
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from typing import Any

from dbabrain.lib.coerce import as_utc_datetime
from dbabrain.lib.time_window import TimeWindow, due_from_row, is_time_window_open, run_anchor
from dbabrain.lib.restore.stated import DEFAULT_REPEAT_SECONDS
from dbabrain.lib.timezone import display_now
from dbabrain.lib import node_identity, process_liveness, run_claim
from dbabrain.db.job_runs import JobRun
from dbabrain.db.store import DbaBrainStore, utc_now_text

# One namespace per kind of work, distinct from the ``backup_restore.<command>.<phase>`` codes
# emit_backup_restore_event writes: these rows carry schedule state and must not be mixed in.
BACKUP_JOB_PREFIX = "backup_restore.backup_job"
RESTORE_JOB_PREFIX = "backup_restore.restore_job"
#: A backup entry's repository copy (0.34.0) - its own run, never counted as a backup job.
OFFLOAD_JOB_PREFIX = "backup_restore.offload_job"

# DEFAULT_REPEAT_SECONDS (300, the sql_tasks default: work with no repeat_interval is reconsidered every
# 5 minutes) is lib.restore.stated's since 0.39.0: it is what a backup job or a restore entry that
# states no repeat_interval ran on, and upgrade-config writes it into such a record from there.


def backup_job_code(backup_id: str, job: str) -> str:
    return f"{BACKUP_JOB_PREFIX}.{backup_id}.{job}"


def restore_job_code(restore_id: str) -> str:
    return f"{RESTORE_JOB_PREFIX}.{restore_id}"


def offload_job_code(backup_id: str) -> str:
    return f"{OFFLOAD_JOB_PREFIX}.{backup_id}"


def is_due(
    *,
    job_code: str,
    time_window: TimeWindow,
    latest_runs: dict[str, Any],
    now: datetime | None = None,
    local_now: datetime | None = None,
) -> bool:
    """Whether one unit of work should run now."""
    now = now or datetime.now(timezone.utc)
    # A restore drill declared for 01:00-05:00 means the operator's small hours, on every
    # node. It used to mean the host's, which in the worker container is UTC.
    local_now = local_now or display_now()
    if not is_time_window_open(time_window, local_now):
        return False
    # A run still marked RUNNING is either in flight or died mid-way; the shared rule's stale
    # handling recovers it after the timeout rather than starting a second copy against the same
    # database. `retry_default` is the repeat interval: a failed drill is not retried faster than
    # its normal schedule unless the entry asks for it.
    row = latest_runs.get(job_code)
    if due_from_row(
        time_window=time_window,
        row=row,
        now=now,
        retry_default=time_window.repeat_interval,
        default_repeat=DEFAULT_REPEAT_SECONDS,
        # A run of this unit open on another node is that node's: no timeout of this entry
        # makes it due here while a backup or a restore may still be writing over there.
        this_node=node_identity.current(),
    ).due:
        return True
    # A run that took a part of its databases does not move the schedule of the others.
    began = as_utc_datetime(_row_metadata(row).get("counted_from")) if row is not None else None
    return began is not None and due_after(time_window, began, now=now)


def due_after(time_window: TimeWindow, began: datetime, *, now: datetime) -> bool:
    """Whether what a run that began at ``began`` did is due again - the shared rule, for a run that worked."""
    return due_from_row(time_window=time_window, row={"started_at": began, "status": "done"}, now=now,
                        default_repeat=DEFAULT_REPEAT_SECONDS).due


def counted_from(row: Any) -> str | None:
    """The moment the unit's next run is counted from, as its last row says: the one it states, or its own start."""
    began = as_utc_datetime(_row_metadata(row).get("counted_from")) or run_time(row) if row is not None else None
    return None if began is None else began.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def taken_since(store: DbaBrainStore, job_code: str, since: str) -> bool:
    """Whether another run started this unit of work at or after ``since``.

    ``since`` is when this run read its due list. APP-BACKUP-RESTORE is ``async`` (``max_parallel``
    4, due every 30 s), so a second run starts while the first is still working through its list,
    and takes whatever is due and not running - the jobs the first has not reached yet. The RUNNING
    claim stops the two from overlapping. It does not stop the first from running the same job
    again once the second has finished it. Driving the real ``run_backup`` showed exactly that:
    ``['LONG_A', 'SHORT_B (by the other run)', 'SHORT_B']``. So a scheduled run asks again, just
    before it claims each job, whether someone already has.
    """
    return store.job_run_started_since(job_code, since)


def is_running(job_code: str, latest_runs: dict[str, Any]) -> bool:
    """Whether this unit of work has a run still open.

    ``--force`` means "ignore the schedule", not "ignore the run in flight". Those are
    different things and conflating them started two copies of the same restore against one
    database, each waiting on the other. A stale row is not covered here: closing it is
    :func:`reap_stale_runs`'s job, and until it does, a second run must not start.
    """
    latest = latest_runs.get(job_code)
    if latest is None:
        return False
    try:
        return str(latest["status"] or "").strip().lower() == "running"
    except (KeyError, IndexError, TypeError):
        return False


def run_time(row: Any) -> datetime | None:
    """When a ``job_runs`` row started — :func:`dbabrain.lib.time_window.run_anchor` under this
    module's own name, kept because the stale-run reaper below reads well with it."""
    return run_anchor(row)


# `_parse_utc` is `dbabrain.lib.coerce.as_utc_datetime` — the same nine lines also lived in `common/restore_drill.py`
# (`db/restore_drill.py` since 0.25.0), one deciding whether a backup is due and the other whether a drill counts, which
# is not a rule that should have had two copies.


def start_run(*, store: DbaBrainStore, job_code: str, message: str, metadata: dict[str, Any],
              every_node: bool = False) -> tuple[int, str]:
    """Record the RUNNING row that both the operator and the next due check read - claimed on this
    host, or on every node when ``every_node`` (an offload)."""
    started_at = utc_now_text()
    log_id = store.insert_job_run(
        JobRun(
            job_code=job_code,
            # A backup job and a restore are single units of work: one at a time on one host,
            # always, whatever mode the app command around them runs in. The store's unique index
            # is what enforces it, so two scans overlapping cannot both start this job.
            claim_key=job_code,
            level="logging",
            status="RUNNING",
            message=message,
            started_at=started_at,
            host_name=socket.gethostname(),
            metadata=metadata,
            claim_global=every_node,
        )
    )
    return log_id, started_at


def reap_stale_runs(
    *,
    store: DbaBrainStore,
    kinds: tuple[str, ...],
    timeouts: dict[str, int | None],
    notify: dict[str, Any] | None = None,
    app_config: Any = None,
    logger: Any = None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Close runs stuck at RUNNING past their ``time_window.timeout``, or whose process is gone, and report each.

    Until now ``timeout`` only answered "may the next run start?" (:func:`is_due` feeds it to
    ``job_due`` as the stale grace). Nothing ever *closed* the abandoned row or told anyone:
    when a run died without raising — the daemon killing the process at its own timeout, a
    container restart, an OOM — the row stayed RUNNING forever and the operator got no
    message at all, because the code that emits the failure event never ran.

    This is that missing half. It only writes the run row and emits the event; it does not
    touch any process. Killing in-flight work stays with the daemon, which owns the
    processes — stopping a restore mid-``RESTORE DATABASE`` would leave the database
    RESTORING and is not something a bookkeeping pass should decide.

    ``timeouts`` maps ``job_code`` -> configured timeout in seconds, of **every** entry of ``kinds``
    this node's configuration holds. A timeout of 0 means "never time out" — the same convention
    ``time_window`` uses everywhere else — and a job_code absent from it has no entry any more: no
    timeout applies to either, so such a run is closed on proof only, that its process ended. An
    entry can go while its run is in flight (a drill's own configuration, deleted with the drill),
    and its row then said RUNNING for ever.
    ``kinds``: the job-code prefixes this pass speaks for. A pass that loads backups knows nothing of
    the restores, and a restore's row closed as "no entry" would be closed without its alert.
    ``notify`` maps ``job_code`` -> that job's Telegram routing block, so a timeout alert
    follows the same per-job routing as the job's own events. A run with no entry has none: it is
    written to the log, and nobody is alerted.
    """
    now = now or datetime.now(timezone.utc)
    reaped: list[dict[str, Any]] = []

    for prefix in kinds:
        for row in store.fetch_running_job_runs(prefix):
            job_code = str(row["job_code"])
            # 0 - never time out, or no entry - leaves reap_verdict the proof alone: a pid that is gone.
            timeout = int(timeouts.get(job_code) or 0)
            started = run_time(row)
            if started is None:
                continue
            elapsed = int((now - started).total_seconds())
            metadata = _row_metadata(row)
            # **Is anybody still running it?** Until now the timeout was the whole answer, and a
            # backup or restore that legitimately outran it had its row closed here — which, now
            # that the RUNNING row is a claim (ux_job_runs_claim), is exactly what would let the
            # next scan start a second one on top of it. That has happened: a second restore began
            # 47 minutes into the first. A live pid on this host holds its claim whatever the
            # clock says; another host's row waits for a long grace, because this host cannot see
            # that host's processes. The row's own host column too, as the daemon's start-up reads
            # it (0.27.0).
            row_host = run_claim.row_host(row)
            owner_pid, owner_host = run_claim.claim_owner(metadata, host_fallback=row_host)
            this_host = socket.gethostname()
            verdict = run_claim.reap_verdict(
                metadata=metadata,
                this_host=this_host,
                elapsed_seconds=elapsed,
                timeout_seconds=timeout,
                pid_alive=(still_the_process(owner_pid, run_claim.claim_started(metadata))
                           if owner_pid is not None and owner_host == this_host else None),
                this_node=node_identity.current(),
                host_fallback=row_host,
            )
            if not verdict.reap:
                continue

            message = (
                f"{_run_label(job_code)} timed out: {verdict.reason}, after {elapsed}s "
                f"(timeout={timeout}s). The run died without reporting — process killed, "
                f"container restarted, or host rebooted."
                if timeout else
                f"{_run_label(job_code)} ended without reporting: {verdict.reason}, {elapsed}s after it "
                f"started. Its process was killed, its container restarted, or its host rebooted."
            )
            # Only while the row still says RUNNING. It was read at the top of this pass; a run that
            # finished since then wrote its own verdict and exited, and its pid being gone is then
            # the end of a run, not the death of one. Unguarded, the TIMEOUT landed on top of the
            # run's DONE in the same second, with a timeout alert for a restore that had verified
            # (0.31.0).
            closed = store.update_job_run(
                log_id=int(row["log_id"]),
                level="error",
                status="TIMEOUT",
                message=message,
                finished_at=utc_now_text(),
                duration_ms=elapsed * 1000,
                error_text=message,
                metadata={**metadata, "timeout_seconds": timeout, "elapsed_seconds": elapsed,
                          "reaped_by": socket.gethostname()},
                only_if_running=True,
            )
            if not closed:
                continue
            if job_code not in timeouts:
                _say(logger, f"job run {int(row['log_id'])} closed: {message} No entry this node can read names it, "
                             "so nobody is alerted.")
            elif app_config is not None:
                _emit_timeout_event(
                    app_config=app_config, job_code=job_code, message=message,
                    metadata=metadata, elapsed=elapsed, timeout=timeout,
                    started_at=str(row["started_at"] or row["created_at"] or ""), logger=logger,
                    notify=(notify or {}).get(job_code),
                )
            reaped.append({"job_code": job_code, "elapsed_seconds": elapsed,
                           "timeout_seconds": timeout, **_run_ids(job_code, metadata)})
    return reaped


def timeouts_of(entries: Iterable[Any]) -> dict[str, dict[str, Any]]:
    """:func:`reap_stale_runs`' ``timeouts`` and ``notify``, of the backup jobs or the restore entries a
    configuration holds: each carries its own job code, window and routing."""
    entries = list(entries)
    return {"timeouts": {entry.job_code: entry.time_window.timeout for entry in entries},
            "notify": {entry.job_code: entry.notify for entry in entries}}


def offload_timeouts(entries: Iterable[Any]) -> dict[str, dict[str, Any]]:
    """The same of the entries' repository copies: the timeout is the entry's, the routing its first job's."""
    entries = list(entries)
    return {"timeouts": {offload_job_code(entry.backup_id): entry.timeout_seconds for entry in entries},
            "notify": {offload_job_code(entry.backup_id): entry.first.notify for entry in entries}}


def still_the_process(pid: int, started: str) -> bool:
    """Whether ``pid``, on this host, is still the process that claimed the run: alive, and - when the claim
    recorded its start marker - started when that one was. A number handed on to another process kept a dead
    run's row open for as long as that process lived."""
    if not process_liveness.is_pid_alive(pid):
        return False
    now = process_liveness.process_start_marker(pid)
    return not (started and now and now != started)


#: How far around an open run's start its node's claims are looked for. The container that ran it
#: claimed under its host name while it ran; a day either side covers a run started just after the
#: container's first claim or a clock stepped back (the worker's steps a minute a day).
CLAIM_LOOKUP_MARGIN_SECONDS = 86_400


def claim_lookup_window(rows: list[dict[str, Any]]) -> tuple[str, str] | None:
    """(since, until) in the store's text form: the open runs' starts, a margin either side - or None.

    The window the sweep reads ``job_runs`` / ``job_runs_history`` in, so its cost is the claims of
    those days and not the whole history. None when no row states a start it can read: then nothing
    is looked up and the run is left, which is what an unproven run gets anyway.
    """
    starts = [moment for moment in (as_utc_datetime(r.get("started_at")) for r in rows) if moment is not None]
    if not starts:
        return None
    margin = timedelta(seconds=CLAIM_LOOKUP_MARGIN_SECONDS)
    text = "%Y-%m-%dT%H:%M:%SZ"
    return (min(starts) - margin).strftime(text), (max(starts) + margin).strftime(text)


def close_ended_restore_runs(
    *,
    catalog: Any,
    store: Any,
    logger: Any = None,
    this_host: str | None = None,
    this_node: str | None = None,
) -> list[dict[str, Any]]:
    """Close every open catalog run (restore, copy, offload) whose process is proven gone (2.1.0).

    ``reap_stale_runs`` closes the ``job_runs`` row of a run that died; nothing closed the CATALOG's
    row, which stayed ``copying`` for ever: 14 offloads of containers a deploy replaced still showed in
    flight on the backup page, and the deploy's wait-until-quiet never saw the worker quiet. The rule
    is :func:`run_claim.ended_verdict` - proof the process ended, never age: a live run, however old,
    is left. One log line per closed row, no alert: an old run closing is bookkeeping, and the failure
    it records was the run's own.

    Called beside ``reap_stale_runs``, which closes the run's other row on the same proof: by each restore
    scan and offload pass - the daemon starts them minutes after it starts, so a restart's leftovers close in
    the first pass after it - and by :func:`close_this_hosts_ended_runs` for a restore started by hand. Never
    raises: one row that cannot be read or closed stops nothing.
    """
    this_host = this_host or socket.gethostname()
    this_node = node_identity.current() if this_node is None else this_node
    try:
        rows = catalog.open_restore_runs()
    except Exception:  # noqa: BLE001 - a catalog that cannot be read closes nothing
        return []
    # Rows from before runs recorded a claim: which of their hosts were this node's, read once - and
    # only in the claims written while those runs were alive (claim_lookup_window).
    legacy_rows = [r for r in rows
                   if not r.get("claim_node") and r.get("node_host") and r.get("node_host") != this_host]
    legacy = {str(r.get("node_host") or "") for r in legacy_rows}
    window = claim_lookup_window(legacy_rows)
    try:
        this_nodes_hosts = (store.hosts_claimed_by_node(this_node, legacy, since=window[0], until=window[1])
                            if legacy and this_node and window else set())
    except Exception:  # noqa: BLE001 - unproven is left, never closed
        this_nodes_hosts = set()
    closed: list[dict[str, Any]] = []
    for row in rows:
        host = str(row.get("node_host") or "")
        pid = row.get("claim_pid")
        pid = int(pid) if pid is not None else None
        here = bool(host) and host == this_host and pid is not None
        verdict = run_claim.ended_verdict(
            host=host, pid=pid, node=str(row.get("claim_node") or ""),
            started=str(row.get("claim_started") or ""), this_host=this_host, this_node=this_node,
            pid_alive=process_liveness.is_pid_alive(pid) if here else None,
            started_now=process_liveness.process_start_marker(pid) if here else None,
            host_was_this_nodes=host in this_nodes_hosts)
        if not verdict.reap:
            continue
        # Said as what it is: abandoned - its process ended and never wrote the run's end - and why the sweep may
        # say so, from the claim the run recorded.
        error_text = (f"Abandoned: its process ended without writing the run's end - {verdict.reason}. Closed from "
                      "the run's claim; whatever it had copied stays as its files record.")
        try:
            done = catalog.close_ended_restore_run(int(row["restore_run_id"]), error_text=error_text)
        except Exception as exc:  # noqa: BLE001 - one row that cannot be closed stops nothing
            _say(logger, f"restore run {row.get('restore_run_id')}: could not be closed - {exc}")
            continue
        if not done.get("closed"):
            continue
        item = {"restore_run_id": int(row["restore_run_id"]), "action": row.get("action"),
                "restore_id": row.get("restore_id"), "node_host": host, "reason": verdict.reason,
                "files_interrupted": done.get("files", 0)}
        if done.get("files_error"):
            item["files_error"] = done["files_error"]
        closed.append(item)
        _say(logger, f"{row.get('action')} run {row['restore_run_id']} ({row.get('restore_id')}, started "
                     f"{row.get('started_at')}) closed: {verdict.reason}; {done.get('files', 0)} file(s) interrupted"
                     + (f"; files left copying - {done['files_error']}" if done.get("files_error") else ""))
    return closed


def close_this_hosts_ended_runs(*, app_config: Any, config_path: Any, store: Any, logger: Any = None) -> None:
    """Both rows of every backup, restore and offload of this host whose process ended without writing its end - what
    the passes do, for a host that runs none.

    Only the host a run ran on can prove its pid gone, and a host with no daemon (a DBA's PC, where drills are run
    by hand) runs no pass: a restore that died there stayed open, and its RUNNING row refused the next restore of
    the entry. So each restore a person starts, and ``restore-stop``, does this first. Bookkeeping: never raises. A
    kind whose entries cannot be read here is left - closed without knowing its entry, its alert would be lost."""
    from dbabrain.backup_restore.backup import load_backup_jobs
    from dbabrain.backup_restore.offload import entries_from_jobs
    from dbabrain.backup_restore.restore_script import load_script_restores
    from dbabrain.db.backup_catalog import BackupCatalogStore

    def jobs() -> Any:
        return load_backup_jobs(config_path)

    for kind, entries in ((BACKUP_JOB_PREFIX, lambda: timeouts_of(jobs())),
                          (RESTORE_JOB_PREFIX, lambda: timeouts_of(load_script_restores(config_path))),
                          (OFFLOAD_JOB_PREFIX, lambda: offload_timeouts(entries_from_jobs(jobs())))):
        try:
            reap_stale_runs(store=store, app_config=app_config, logger=logger, kinds=(kind,), **entries())
        except Exception as exc:  # noqa: BLE001 - the other kinds go on, and so does what called this
            _say(logger, f"{kind}: the ended runs of this host were not closed - {type(exc).__name__}: {exc}")
    try:
        close_ended_restore_runs(catalog=BackupCatalogStore.from_config(app_config), store=store, logger=logger)
    except Exception as exc:  # noqa: BLE001 - a catalog that cannot be opened closes nothing
        _say(logger, f"the catalog's ended runs of this host were not closed - {type(exc).__name__}: {exc}")


def _say(logger: Any, text: str) -> None:
    """One line to the run's logger when it has one; the sweep never fails on its log."""
    try:
        if logger is not None and hasattr(logger, "info"):
            logger.info(text)
    except Exception:  # noqa: BLE001
        pass


def _row_metadata(row: Any) -> dict[str, Any]:
    """The stored metadata of a run row — it carries the restore_id/backup_id we must report."""
    try:
        raw = row["metadata_json"]
    except (KeyError, IndexError, TypeError):
        return {}
    try:
        parsed = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _run_ids(job_code: str, metadata: dict[str, Any]) -> dict[str, Any]:
    """The id of the run, from its metadata or — if that is missing — from the job_code,
    which embeds it by construction (``backup_restore.restore_job.<restore_id>``)."""
    if job_code.startswith(OFFLOAD_JOB_PREFIX):
        return {"backup_id": str(metadata.get("backup_id") or job_code[len(OFFLOAD_JOB_PREFIX) + 1:])}
    if job_code.startswith(BACKUP_JOB_PREFIX):
        suffix = job_code[len(BACKUP_JOB_PREFIX) + 1:]
        backup_id = str(metadata.get("backup_id") or suffix.rsplit(".", 1)[0] or "")
        return {"backup_id": backup_id}
    suffix = job_code[len(RESTORE_JOB_PREFIX) + 1:]
    return {"restore_id": str(metadata.get("restore_id") or suffix or "")}


def _run_label(job_code: str) -> str:
    ids = _run_ids(job_code, {})
    key, value = next(iter(ids.items()))
    return f"{key}={value}"


def _emit_timeout_event(
    *, app_config: Any, job_code: str, message: str, metadata: dict[str, Any],
    elapsed: int, timeout: int, started_at: str, logger: Any,
    notify: Any = None,
) -> None:
    # Imported here: events imports the config/store stack, and only this path needs it.
    from dbabrain.backup_restore.events import emit_backup_restore_event

    is_backup = job_code.startswith(BACKUP_JOB_PREFIX)
    emit_backup_restore_event(
        app_config=app_config,
        # The run's own command, with TIMEOUT as the phase: a timeout is something that happened
        # *to* this run, not a different kind of run. Encoding it in the command was the other
        # half of the two-conventions problem - a step is a phase, never a command suffix.
        command=("offload" if job_code.startswith(OFFLOAD_JOB_PREFIX)
                 else "backup" if is_backup else "restore-workflow"),
        phase="TIMEOUT",
        level="critical",
        message=message,
        logger=logger,
        started_at=started_at or None,
        finished_at=utc_now_text(),
        duration_ms=elapsed * 1000,
        error_text=message,
        metadata={**metadata, **_run_ids(job_code, metadata), "job_code": job_code,
                  "timeout_seconds": timeout, "elapsed_seconds": elapsed},
        notify=notify,
    )


def finish_run(
    *,
    store: DbaBrainStore,
    log_id: int,
    status: str,
    message: str,
    duration_ms: int,
    error_text: str | None,
    metadata: dict[str, Any],
) -> str:
    finished_at = utc_now_text()
    store.update_job_run(
        log_id=log_id,
        level="logging" if status == "done" else "error",
        status=status.upper(),
        message=message,
        finished_at=finished_at,
        duration_ms=duration_ms,
        error_text=error_text,
        metadata=metadata,
    )
    return finished_at
