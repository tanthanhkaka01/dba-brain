"""The combined backup -> restore workflow.

Backup and restore used to be two separately scheduled app commands with two different shapes:
backup entries had a ``backup_id``, a ``time_window`` and a run row per job, while restore
entries had none of that - the scheduler ran *every* active restore on its own fixed interval and
kept no per-entry state. That made the two halves of the same recovery story behave differently
and impossible to reason about together.

They are one command now. A restore entry is scheduled exactly like a backup job: it has a
``time_window``, its due check is :func:`dbabrain.backup_restore.schedule.is_due`, and every run is
written to ``job_runs`` under its own ``restore_id`` - so a restore that fails backs off on
``retry_interval`` and one that is still running is never started twice.

Order matters: backup runs first. A restore drill validates the backups, so validating the set
taken moments ago is the point; running them the other way round would test yesterday's.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any

from dbabrain.backup_restore import restore_messages, schedule
from dbabrain.backup_restore.config import retired_smb_entries
from dbabrain.backup_restore.restore_script import (
    load_script_restores,
    select_due_script_restores,
    unusable_reason,
)
from dbabrain.backup_restore.events import emit_backup_restore_event, stdout_excerpt
from dbabrain.lib.integrity import (
    ACTION_COPY_ONLY, IntegrityConfigError, require_overwrite_stated, require_restore_action)
from dbabrain.lib.offload import OffloadConfigError, require_restore_from
from dbabrain.lib.restore import landing as restore_landing
from dbabrain.lib.restore import stated as restore_stated
from dbabrain.lib import instance_bundle, run_clock
from dbabrain.lib.declared import declared
from dbabrain.db.backend import one_connection
from dbabrain.db.store import DbaBrainStore, RunAlreadyClaimed, utc_now_text
from dbabrain.logging_ops import log_event


def restore_mode_metadata(point_in_time: str) -> dict[str, Any]:
    """``restore_mode`` and the moment, carried on every message of a script-driven run.

    The engine path has always set them. This one did not, and the formatter's default filled in
    ``LATEST``: every message of a point-in-time drill read ``restore_mode=LATEST``, and only the
    RESTORE_START text named the moment (the .251 -> .252 drill, 2026-09-25). The UTC form is said of a
    moment that states its offset: one without is in the source's clock, which is not known here.
    """
    if not str(point_in_time or "").strip():
        return {"restore_mode": "LATEST"}
    from dbabrain.lib.restore.moment import MomentError, parse_moment, stored_moment

    meta: dict[str, Any] = {"restore_mode": "POINT_IN_TIME", "point_in_time_original": point_in_time}
    try:
        stored_moment(point_in_time)   # raises where no offset is stated
        meta["point_in_time_utc"] = parse_moment(point_in_time).isoformat() + "+00:00"
    except MomentError:
        pass
    return meta


def script_restore_metadata(job: Any) -> dict[str, Any]:
    """Event metadata for a script-driven restore, in the keys the shared formatter reads.

    ``source_id`` / ``target_id`` / ``target_host`` are what ``events.py`` renders as the
    ``target=`` line, and the SQL Server engine branch has always published them. This branch
    published only ``server_id`` and ``target_container``, so every script-driven restore —
    Oracle, PostgreSQL, and the container-to-container SQL Server drill — arrived in Telegram
    with no target named at all, while an engine restore of the same database type showed one.
    The engine-specific keys are kept as well: they are what ``job_runs.metadata_json`` is read
    by, and a container name is not a host name.

    An in-place drill declares no ``target_server_id``; there the target host *is* the source.
    """
    return {
        "restore_id": job.restore_id,
        "db_type": job.db_type,
        "server_id": job.server_id,
        "target_container": job.target_container,
        "source_id": job.server_id,
        "target_id": job.target_server_id,
        "target_host": job.target_container,
    }


@declared(answers="output_restore_run_metadata")
def restore_run_row(metadata: dict[str, Any], *, exit_code: int | None, duration_ms: int, status: str,
                    restored: dict[str, str], outcome: dict[str, Any] | None) -> dict[str, Any]:
    """What a restore run's row is closed with: the declared ``output_restore_run_metadata`` (2.2, 1.631).

    ``outcome`` is the restore's own answer, ``output_restore_by_id``, as it is - ``None`` when it failed. Until
    1.631 the row kept it as ``stdout_tail``: its JSON dumped to text and cut at the excerpt's length, a word where
    the facts were."""
    return {**metadata, "exit_code": exit_code, "duration_ms": duration_ms, "status": status, **restored,
            "outcome": outcome}


def _dry_run_plan(job: Any, *, copy_only: bool, point_in_time: str | None, key: Any, key_base64: Any,
                  app_config: Any, logger: Any) -> dict[str, Any]:
    """One script restore's dry run: its plan, or the sentence that refuses it (0.39.0, 1.356)."""
    head = {"restore_id": job.restore_id, "db_type": job.db_type, "status": "dry-run"}
    action, action_error = _entry_action(job, copy_only=copy_only)
    if action_error is not None:
        return {**head, "would_refuse": [str(action_error)], "said": f"refused - {action_error}"}
    try:
        from dbabrain.backup_restore.cli import _open_catalog
        from dbabrain.backup_restore.restore_by_id import restore_by_id

        plan = restore_by_id({"restore_id": job.restore_id, "dry_run": True,
                              **({"point_in_time": point_in_time} if point_in_time else {}),
                              **({"copy_only": True} if action == ACTION_COPY_ONLY else {})},
                             key=key, key_base64=key_base64, catalog=_open_catalog(app_config, logger))
    except Exception as exc:  # noqa: BLE001 - a dry run says what stops the restore; it does not stop.
        return {**head, "would_refuse": [f"{type(exc).__name__}: {exc}"], "said": f"refused - {exc}"}
    answer = {**head, "action": action, **{k: v for k, v in plan.items() if k not in head}}
    answer["said"] = dry_run_said(answer)
    return answer


def dry_run_said(plan: dict[str, Any]) -> str:
    """A restore's dry run in one sentence - what the chat that asked for it reads (0.39.0, 1.356)."""
    refused = list(plan.get("would_refuse") or [])
    copy = plan.get("transfer_plan") or {}
    parts = []
    if copy:
        room = copy.get("space_check") or {}
        parts.append(
            f"{copy.get('file_count', 0)} file(s), {copy.get('bytes', 0) / 1024 ** 3:.2f} GB from {copy.get('reads_from')} "
            f"({copy.get('source_server_id')}) to {copy.get('target_server_id')}:{copy.get('target_dir')}"
            + (f", decrypted through {copy.get('decrypted_through')}" if copy.get("encrypted") else "")
            + (f"; {copy.get('already_on_target')} already there" if copy.get("already_on_target") else "")
            + (f"; room: {'fits' if room.get('ok') else 'DOES NOT FIT'}" if room.get("checked") else "")
            + (f"; staging: {copy.get('staging')}" if copy.get("staging") else ""))
    lands = [item for item in plan.get("lands") or [] if item.get("will")]
    if lands:
        # Where it lands (0.39.0, 1.362): each database, the name it is restored as, and what the
        # target holds under that name now.
        parts.append("lands: " + "; ".join(
            (f"{item['source_database']}" + ("" if str(item["source_database"]).lower() == str(item["lands_as"]).lower()
                                             else f" as {item['lands_as']}") + f" - {item['will']}")
            if item.get("lands_as") else f"{item.get('lands')} - {item['will']}" for item in lands))
    if plan.get("steps"):
        parts.append("then " + ", ".join(str(step).split(" - ")[0] for step in plan["steps"]))
    head = ("WOULD BE REFUSED - " + "; ".join(refused) + (" | " if parts else "")) if refused else "would run: "
    return head + " | ".join(parts) + " - nothing changed"


def _entry_action(entry: Any, *, copy_only: bool) -> tuple[str | None, Exception | None]:
    """What this run of ``entry`` does: copy only when the run says so, else the entry's stated
    ``action`` - or the refusal for an entry that states none, raised inside its own run (R50)."""
    label = f"restore_id={entry.restore_id}"
    try:
        # Stated on every entry (R50). `repository` reads the offload's proven copies: built for the
        # script-driven restores of the engines whose chain the folder's layout states; refused by
        # name elsewhere rather than read as `server`.
        source = require_restore_from(getattr(entry, "restore_from", None), label=label)
        if source == "repository":
            from dbabrain.backup_restore.restore_script import REPOSITORY_ENGINES, ScriptRestore

            engine = str(getattr(entry, "db_type", "") or "").lower()
            if not isinstance(entry, ScriptRestore) or engine not in REPOSITORY_ENGINES:
                raise OffloadConfigError(
                    f"{label}: restore_from repository is built for the script-driven {' and '.join(REPOSITORY_ENGINES)} "
                    "restores (an SSH copy from the repository); this entry is "
                    f"{'share-driven SQL Server' if not isinstance(entry, ScriptRestore) else engine} - "
                    "state restore_from: server.")
            if not entry.is_remote:
                # In place nothing is copied: the script reads the server's own folder, which is not
                # the repository - read so, the entry would say one thing and do another.
                raise OffloadConfigError(f"{label}: restore_from repository copies the repository's files to the "
                                         "target's staging; an in-place entry copies nothing - give it a target "
                                         "server, or state restore_from: server.")
        # Stated on every entry (0.39.0, 1.362): whether a restore may replace a database that exists.
        require_overwrite_stated(getattr(entry, "overwrite_existing", False), label=label)
        # And, on a script-driven SQL Server entry, which databases it restores and the name each lands
        # under (1.362): with none named it restored whatever FULL it found. A share-driven entry has
        # stated the same since 0.27.0 (lib.stated_facts); a whole-instance engine has nothing to name.
        from dbabrain.backup_restore.restore_script import ScriptRestore as _Script

        if isinstance(entry, _Script) and str(entry.db_type or "").lower() in restore_landing.BY_DATABASE_ENGINES:
            restore_landing.require_landing(entry.landing, label=label)
        # And the four that decided a run from a default (1.366): whether production may be the
        # target, whether the consistency check runs, what the copy takes, whether the room is checked.
        restore_stated.require_stated(getattr(entry, "unstated", ()), label=label)
        if copy_only:
            return ACTION_COPY_ONLY, None
        return require_restore_action(entry.action, label=label), None
    except (IntegrityConfigError, OffloadConfigError, restore_landing.LandingError,
            restore_stated.StatedError) as exc:
        return None, exc


def run_scheduled_restores(
    *,
    app_config: Any,
    config_path: str,
    logger: Any = None,
    restore_id: str | None = None,
    dry_run: bool = False,
    force: bool = False,
    key: str | None = None,
    key_base64: str | None = None,
    on_demand: bool = False,
    point_in_time: str = "",
    copy_only: bool = False,
) -> dict[str, Any]:
    """Run every restore entry that is due, recording each under its own restore_id.

    Each entry does what its ``action`` states (0.34.0, 1.216): ``restore``, or ``copy_only`` - the
    copy from ``server_id`` to the target through the checksum gate, and nothing restored. An entry
    that states none is that entry's error (R50). ``copy_only=True`` makes this one run copy only,
    whatever the entries state (``restore-workflow --copy-only``).

    ``on_demand`` is an operator naming one entry (``restore-workflow --restore-id``, which is
    what ``/spbot_restore`` runs): it runs whether or not the entry is active, as the SQL Server
    path always has. ``point_in_time`` reaches a script-driven restore's plan.
    """
    # One route since 2.2 (1.596): an SMB entry (source.backup_share) is not run - each is named in the
    # answer with how to restate it, and an active one is said as a warning; the script entries run.
    if point_in_time:
        # Refused before a run is claimed or a message sent: a moment that does not say its clock.
        from dbabrain.backup_restore.restore_by_id import moment_asked

        moment_asked(point_in_time, restore_id=restore_id or "restore")
    retired = retired_smb_entries(config_path)
    script_jobs = load_script_restores(config_path)
    if restore_id:
        # An inactive entry the loader could not read is not "missing": it says what it lacks.
        why_not = (retired.get(restore_id) or {}).get("why") or unusable_reason(script_jobs, restore_id)
        script_jobs = [item for item in script_jobs if item.restore_id == restore_id]
        retired = {}
        if why_not:
            raise ValueError(why_not)
        if not script_jobs:
            raise ValueError(f"No backup_restore entry found with restore_id={restore_id}.")

    store = DbaBrainStore.from_config(app_config)
    # Its reads of the store, over one connection.
    with one_connection():
        # Close and report any run abandoned at RUNNING past its timeout before choosing what to
        # run now: a run that died without raising reports nothing on its own, and the operator
        # should hear about it in the same cycle that notices, not the next time someone reads
        # the table. Every entry is considered, not just the due ones. Never by a dry run (2.7.0.13): a plan is
        # read - it closes nothing and alerts no one; the next pass that runs does both.
        stale = [] if dry_run else schedule.reap_stale_runs(
            store=store, app_config=app_config, logger=logger,
            timeouts={job.job_code: job.time_window.timeout for job in script_jobs},
            notify={job.job_code: job.notify for job in script_jobs},
        )
        # And the catalog's own row of a run that ended without writing its end (1.506).
        try:
            from dbabrain.db.backup_catalog import BackupCatalogStore

            if not dry_run:
                schedule.close_ended_restore_runs(catalog=BackupCatalogStore.from_config(app_config), store=store,
                                                  logger=logger)
        except Exception:  # noqa: BLE001 - bookkeeping; the scan goes on
            pass
        listed_at = utc_now_text()
        latest_runs = store.fetch_latest_job_runs_by_job_code()
    refused = list(getattr(script_jobs, "refused", None) or [])
    if not restore_id and not dry_run:
        # An entry the loader kept out (1.623) stops only itself: said once per reason, and when it loads.
        from dbabrain.backup_restore.backup import say_refused_entries
        from dbabrain.backup_restore.events import RESTORE_REFUSED_COMMAND

        say_refused_entries(app_config=app_config, logger=logger, refused=refused, latest_runs=latest_runs,
                            id_key="restore_id", command=RESTORE_REFUSED_COMMAND, noun="restore")
    summary: dict[str, Any] = {
        "refused": refused,
        "configured": 0,
        "due": 0,
        "ran": 0,
        "succeeded": 0,
        "failed": 0,
        "skipped": 0,
        "dry_run": bool(dry_run),
        "timed_out": stale,
        "restores": [],
    }
    # Each SMB entry, by name, with how to restate it; an active one is the operator's to restate, said as a
    # warning every pass until it is - a drill that silently stopped running is what this must not become.
    if retired:
        summary["not_run_smb"] = [{"restore_id": rid, "active": item["active"], "why": item["why"]}
                                  for rid, item in sorted(retired.items())]
        active = sorted(rid for rid, item in retired.items() if item["active"])
        if active and logger is not None:
            log_event(logger, level="warning", message=(
                f"restore entries not run - SMB route retired in 2.2, restate each as a script entry: "
                f"{', '.join(active)}"))

    summary["configured"] += len(script_jobs)
    script_due = ([j for j in script_jobs
                   if (j.active or on_demand) and not schedule.is_running(j.job_code, latest_runs)]
                  if force else select_due_script_restores(jobs=script_jobs, latest_runs=latest_runs))
    summary["due"] += len(script_due)
    summary["skipped"] += len(script_jobs) - len(script_due)

    for job in script_due:
        if dry_run:
            # 0.39.0 (1.356): the dry run answered "dry-run" and nothing else. It is now the restore's
            # own plan, read only: what the entry's action is or why it is refused, the chain where the
            # copy would read it, whether it fits on the target, and the steps after it. No run is
            # claimed, nothing is announced.
            summary["restores"].append(_dry_run_plan(job, copy_only=copy_only, point_in_time=point_in_time,
                                                     key=key, key_base64=key_base64, app_config=app_config,
                                                     logger=logger))
            continue
        if not force and schedule.taken_since(store, job.job_code, listed_at):
            summary["skipped"] += 1
            summary["restores"].append({"restore_id": job.restore_id, "db_type": job.db_type,
                                        "status": "taken-by-another-run"})
            continue
        action, action_error = _entry_action(job, copy_only=copy_only)
        is_copy = action == ACTION_COPY_ONLY
        noun = "Copy only" if is_copy else "Restore"
        metadata = {**script_restore_metadata(job), **restore_mode_metadata(point_in_time), "action": action or ""}
        try:
            log_id, _started = schedule.start_run(
                store=store, job_code=job.job_code,
                message=f"{noun} {job.label} started.", metadata=metadata,
            )
        except RunAlreadyClaimed as exc:
            # Another run of this same restore is in flight. Skipped, not failed, and not counted
            # as a run: a restore is not idempotent, and two of them into one database is the
            # failure of 2026-09-14 rather than a busy scheduler.
            summary["skipped"] += 1
            summary["restores"].append({"restore_id": job.restore_id, "db_type": job.db_type,
                                        "status": "already-running", "detail": str(exc)})
            continue
        summary["ran"] += 1
        started = time.monotonic()
        started_at = utc_now_text()
        # Every step said as its row runs (0.40.0, 1.375; 2.5.0, item 2.2.0.5): step 1 lists what step 0 planned,
        # the last is said below, with what the run row records.
        say = _RestoreSay(app_config=app_config, logger=logger, notify=job.notify, metadata=metadata,
                          restore_id=job.restore_id, target=str(job.target_server_id or job.server_id),
                          source=str(job.server_id))
        try:
            # Since 2.69.52 the scheduled restore drives dbabrain.common's primitives instead of the
            # shell script. The script remains on disk and still works; what changed is that the
            # nightly run now exercises the same code an operator reaches through the CLI, so a
            # bug in one is a bug in both rather than a surprise in whichever was not tested.
            from dbabrain.backup_restore.cli import _open_catalog

            if action_error is not None:
                raise action_error
            outcome = run_restore_by_id(
                {"restore_id": job.restore_id,
                 **({"point_in_time": point_in_time} if point_in_time else {}),
                 **({"copy_only": True} if is_copy else {})},
                key=key, key_base64=key_base64,
                # Its kind's steps are read from it and every step recorded in it (2.2.0.5): none refuses the run.
                catalog=_open_catalog(app_config, logger),
                job_run_id=log_id, say=say,
            )
            status, exit_code = "done", 0
            error_text = None
            warnings = [str(w) for w in (outcome.get("warnings") or [])]
            restored = restored_said(outcome)
        except Exception as exc:  # noqa: BLE001 - one restore must not stop the others.
            status, exit_code, outcome = "error", None, None
            error_text = str(exc)[-2000:]
            warnings = []
            restored = {}
        duration_ms = int((time.monotonic() - started) * 1000)
        end_metadata = restore_run_row(metadata, exit_code=exit_code, duration_ms=duration_ms, status=status,
                                       restored=restored, outcome=outcome)
        end_message = f"{noun} {job.label} finished: {status}." + (
            " Nothing restored - the files are staged and proven on the target." if is_copy and status == "done" else "")
        if warnings:
            # Done, and something the operator must hear about - a piece passed over (1.23). Said
            # in the message and raised to `warning`, so the alert is not a quiet success.
            end_message = f"Restore {job.label} finished: done with a warning - {'; '.join(warnings)}"
            end_metadata["warnings"] = warnings
        schedule.finish_run(
            store=store, log_id=log_id, status=status,
            message=end_message,
            duration_ms=duration_ms, error_text=error_text,
            metadata=end_metadata,
        )
        say.finished(status=status, copy_only=is_copy, restored=restored, warnings=warnings, error=error_text or "",
                     seconds=duration_ms // 1000, run_row=end_metadata)
        summary["succeeded" if status == "done" else "failed"] += 1
        summary["restores"].append({"restore_id": job.restore_id, "db_type": job.db_type,
                                    "status": status, "exit_code": exit_code, "duration_ms": duration_ms,
                                    # What a person at the CLI reads without opening the store: why it
                                    # failed, what it warned of, and where each database stopped.
                                    **({"error": error_text} if error_text else {}),
                                    **({"warnings": warnings} if warnings else {}),
                                    **({"landed": restored["landed"]} if restored.get("landed") else {})})

    return summary


def run_workflow(
    *,
    app_config: Any,
    config_path: str,
    logger: Any = None,
    backup_id: str | None = None,
    job_name: str | None = None,
    restore_id: str | None = None,
    key: str | None = None,
    key_base64: str | None = None,
    dry_run: bool = False,
    force: bool = False,
    env_overrides: dict[str, str] | None = None,
    backup_type: str | None = None,
    skip_backup: bool = False,
    skip_restore: bool = False,
    copy_only: bool = False,
    skip_offload: bool = False,
) -> dict[str, Any]:
    """Run the due backup jobs, then the due restore entries, then the repository copies.

    The repository copy (0.34.0, 1.240) is the backup half's last step and runs with it: an entry
    with ``offload_enabled`` has its written files copied off the server, proven there, and - with
    ``offload_delete_source`` - released. Last, so a long copy never delays a due restore in this
    pass; and it writes nothing at all for an entry with nothing to copy.
    """
    result: dict[str, Any] = {"backup": None, "restore": None, "offload": None}

    if not skip_backup:
        result["backup"] = run_backup(
            app_config=app_config, config_path=config_path, logger=logger,
            backup_id=backup_id, job_name=job_name, key=key, key_base64=key_base64,
            dry_run=dry_run, force=force, env_overrides=env_overrides,
            backup_type=backup_type, offload=not skip_offload,
        )
    if not skip_restore:
        result["restore"] = run_scheduled_restores(
            app_config=app_config, config_path=config_path, logger=logger,
            restore_id=restore_id,
            dry_run=dry_run, force=force, key=key, key_base64=key_base64, copy_only=copy_only,
        )

    if not skip_backup and not skip_offload:
        # What each backup's own process left (1.374): retries, files past the pass's limit, an
        # encryption still running, the upkeep.
        result["offload"] = run_offloads(
            app_config=app_config, config_path=config_path, logger=logger, backup_id=backup_id,
            key=key, key_base64=key_base64, dry_run=dry_run)

    result["failed"] = sum(int((part or {}).get("failed") or 0)
                           for part in (result["backup"], result["restore"], result["offload"]))
    return result


# --------------------------------------------------------------------------- #
# A backup's steps - the rows of its run, run and said here (0.40.0, 1.374; 2.5.0, item 2.2.0.5)
# --------------------------------------------------------------------------- #
# The operator, 2026-11-16: *the messages are handled in the outermost code, not inside each internal
# proc* - and, asked which: run_workflow orchestrates the whole process. Per due job it plans the run (step 0),
# runs the backup's own rows, copies that backup's files right there and says the repository's rows. The procs
# under it (backup.run_claimed_backup_job, the offload's copy, encryption, deletes) answer what they did and say
# nothing. What is left over - a copy to try again, files past offload_files_per_pass, an encryption still running,
# the upkeep - is run_offloads' pass, and its messages are said here too. Since 2.5.0 the steps are the rows step 0
# wrote from the kind's list in the store (backup_flow): their numbers and their names are the rows', never this
# module's.
@dataclass
class _Pass:
    """What every step of a pass needs: where it records, how it reaches its hosts, who it tells."""

    app_config: Any
    store: Any
    catalog: Any
    logger: Any
    data_dir: Any
    key: str | None
    key_base64: str | None
    sleep: Any
    locked: bool


def _said_text(said: dict[str, Any]) -> str:
    """A step's message as the log file and the event row read it: its title, then its lines - each line's
    own leading "- " (a step with nothing to do) dropped, so the row does not read "- - "."""
    lines = [line[2:] if str(line).startswith("- ") else str(line) for line in said.get("flow_lines") or []]
    return said["flow_title"].split(" · ", 1)[-1] + (f" - {'; '.join(lines)}" if lines else "")


def _say(ctx: _Pass, *, command: str, phase: str, said: dict[str, Any], notify: Any, metadata: dict[str, Any],
         level: str | None = None, message: str = "", **times: Any) -> None:
    """One step's message: its level from what it says (a step that failed is an error), its text the
    flow's; the log file and the event row read the step and its lines."""
    bad = any(str(line).startswith("❌") for line in said.get("flow_lines") or []) or "FAILED" in said["flow_title"]
    if bad and phase.endswith("_DONE"):
        phase = phase[:-len("_DONE")] + "_ERROR"
    emit_backup_restore_event(
        app_config=ctx.app_config, command=command, phase=phase, level=level or ("error" if bad else "logging"),
        message=message or _said_text(said),
        logger=ctx.logger, metadata={**metadata, **said}, notify=notify, **times)


def _record_rman_chain(item: Any, *, run_id: Any, ctx: _Pass) -> dict[str, Any] | None:
    """Ask the Oracle source's RMAN which pieces form the restore chain now, and keep the answer on the
    backup run (0.40.0, 1.380) - the declared ``output_rman_chain_asked`` (``piece_count``, ``clock_offset_minutes``,
    ``error``), or ``None`` when the entry does not record its chain. ``pieces`` named the count here and the list on
    the row until 2.2 (1.633).

    The same question a restore from the server asks at copy time (``prepare-staging`` with its
    ``chain``, plan only: nothing is read or changed at the source but RMAN's catalog), asked while the
    source answers: a restore from the repository may be the one that runs when it no longer does.
    """
    if str(item.db_type).lower() != "oracle" or not getattr(item, "record_chain", False) or run_id is None:
        return None
    from dbabrain.backup_restore.backup import resolve_ssh_target
    from dbabrain.backup_restore.restore_script import _ssh_login
    from dbabrain.transport import common_cli

    try:
        rows = ctx.catalog.backup_run_rows(int(run_id))
        # Where the pieces lie on the server itself: a container names them by its own mount.
        folders = {str(row.get("host_path") or "").replace("\\", "/").rsplit("/", 1)[0]
                   for row in rows if row.get("host_path")}
        source_dir = sorted(folders)[0] if len(folders) == 1 else item.backup_dir
        source = resolve_ssh_target(item.server_id, label=item.label, data_dir=ctx.data_dir)
        answer = common_cli.run("prepare-staging", {
            "source": _ssh_login(source, data_dir=ctx.data_dir, key=ctx.key, key_base64=ctx.key_base64),
            "source_dir": source_dir, "make_readable": False, "plan_only": True,
            "chain": {"db_type": "oracle", "backup_dir": item.backup_dir, "container": source.container_name,
                      # On the host itself (2.2, 1.608): RMAN is asked with the instance's home and the entry's SID.
                      "oracle_home": getattr(source, "oracle_home", "") or "",
                      "oracle_sid": str((getattr(item, "env", None) or {}).get("ORACLE_SID") or "")}},
            stream_stderr=True)
        pieces = [str(piece) for piece in answer.get("include") or []]
        if not pieces:
            raise ValueError("RMAN named no piece of the chain")
        # The source's clock beside it (1.385): a point in time restored from the repository is read
        # in it, and the source may be gone by then.
        from dbabrain.backup_restore import source_clock

        clock, _why = source_clock.ask(item.server_id, db_type="oracle", data_dir=ctx.data_dir)
        ctx.catalog.record_rman_chain(int(run_id), pieces=pieces, clock_offset_minutes=clock)
        return {"piece_count": len(pieces), "clock_offset_minutes": clock, "error": None}
    except Exception as exc:  # noqa: BLE001 - the backup stands; its step 3 says why the chain was not kept
        error = " ".join(f"{type(exc).__name__}: {exc}".split())[:500]
        try:
            ctx.catalog.record_rman_chain(int(run_id), error=error)
        except Exception:  # noqa: BLE001 - the catalog itself failing is said by the same line
            pass
        return {"piece_count": 0, "clock_offset_minutes": None, "error": error}


def run_backup(
    *,
    app_config: Any,
    config_path: str,
    logger: Any = None,
    backup_id: str | None = None,
    job_name: str | None = None,
    data_dir: Any = None,
    key: str | None = None,
    key_base64: str | None = None,
    dry_run: bool = False,
    force: bool = False,
    env_overrides: dict[str, str] | None = None,
    backup_type: str | None = None,
    offload: bool = True,
    sleep: Any = time.sleep,
) -> dict[str, Any]:
    """Run the due backup jobs, each through the rows of its kind's list (2.5.0, item 2.2.0.5), and say every step.

    ``offload`` false (``--skip-offload``) stops each process at its backup: the repository's rows are left to a
    later pass, which says them and the process's end.
    """
    from dbabrain.backup_restore import backup as B
    from dbabrain.backup_restore import backup_flow as BF
    from dbabrain.backup_restore import backup_messages as BM
    from dbabrain.backup_restore import lost_full as LF
    from dbabrain.backup_restore import offload as O
    from dbabrain.db.lockdown_store import lockdown_on

    plan = B.plan_backup_pass(app_config=app_config, config_path=config_path, logger=logger, backup_id=backup_id,
                              job_name=job_name, force=force, dry_run=dry_run)
    summary = plan.summary
    ctx = _Pass(app_config=app_config, store=plan.store, catalog=plan.catalog, logger=logger, data_dir=data_dir,
                key=key, key_base64=key_base64, sleep=sleep, locked=False)
    entries = {entry.backup_id: entry for entry in O.entries_from_jobs(plan.jobs, every=plan.loaded)} if offload and plan.due else {}
    waiting = [(item, None) for item in plan.due]
    while waiting:
        item, taken_for = waiting.pop(0)
        if dry_run:
            summary["jobs"].append(_backup_dry_run(item, catalog=plan.catalog))
            continue
        noted: tuple[str, ...] = ()
        bases = None
        if taken_for is not None:
            noted, bases = taken_for
        elif LF.asks(item, backup_type):
            # The full it stands on, decided from evidence before anything runs (Q5): one really lost is taken again
            # first, as a run of its own, and then this differential.
            bases, fulls, noted = _lost_fulls(item, ctx=ctx, jobs=plan.loaded)
            if fulls:
                entries.update({entry.backup_id: entry for entry in O.entries_from_jobs(
                    [job for job in plan.loaded if job.backup_id in {full.backup_id for full in fulls}],
                    every=plan.loaded)} if offload else {})
                noted = (*noted, *(f"⚠ the full of {', '.join(full.scope.databases)} was lost: taken again just before, "
                                   f"by {full.label}" for full in fulls))
                waiting[:0] = [*((full, (tuple(LF.why_taken(item, full, bases)), None)) for full in fulls),
                               (item, (noted, bases))]
                summary["due"] += len(fulls)
                continue
        # A full taken for a differential is not due by its own schedule, and is never narrowed by this pass's options.
        for_another = item.level == "full" and taken_for is not None
        log_id, clock, skipped = B.claim_backup_job(item, store=plan.store, listed_at=plan.listed_at,
                                                    force=force or for_another)
        if log_id is None:
            summary["skipped"] += 1
            summary.setdefault(skipped.pop("skipped"), []).append(skipped)
            continue
        started_at = clock.started_at
        summary["ran"] += 1
        said_by = {"backup_id": item.backup_id, "job": item.job, "server_id": item.server_id}
        try:
            # Step 0: the kind's list read from the store, every step planned, named and written as a row of the run.
            steps = BF.plan(item, catalog=plan.catalog, clock=clock, job_run_id=log_id)
        except Exception as exc:  # noqa: BLE001 - one job's refusal is its own run's, never the pass's
            error = " ".join(f"{type(exc).__name__}: {exc}".split())[:2000]
            _say(ctx, command="backup", phase="PLAN_ERROR", said=BM.refused(item.backup_id, BF.plan_said(plan.catalog),
                                                                             error),
                 notify=item.notify, metadata=said_by, level="error", started_at=started_at)
            outcome = B.refused_outcome(item, log_id=log_id, clock=clock, error=error)
            B.close_backup_job(outcome, store=plan.store)
            B.count_backup(summary, outcome)
            continue
        run = BF.BackupRun(
            item=item, steps=steps, started_at=started_at, job_run_id=log_id,
            tell=lambda phase, said, *, item=item, said_by=said_by, **values: _say(
                ctx, command="backup", phase=phase, said=said, notify=item.notify,
                metadata=values.pop("metadata", said_by), started_at=started_at, **values),
            noted=noted, bases=bases,
            run_job=lambda *, backup_run_id, item=item, log_id=log_id, clock=clock, own=for_another:
            B.run_claimed_backup_job(
                item, log_id=log_id, clock=clock, app_config=app_config, config_path=config_path, store=plan.store,
                catalog=plan.catalog, data_dir=data_dir, key=key, key_base64=key_base64,
                env_overrides=None if own else env_overrides, backup_type=None if own else backup_type,
                dry_run=dry_run, backup_run_id=backup_run_id),
            after_backup=lambda outcome, *, item=item: _after_backup(item, outcome, ctx=ctx),
            recover=lambda found, *, by_run_id, begins: _recover(
                found, by_run_id=by_run_id, begins=begins, ctx=ctx, jobs=plan.loaded,
                entries=O.entries_from_jobs(plan.loaded), refused=plan.summary["refused"],
                config_path=config_path, store=plan.store))
        stopped_at = BF.run_own_rows(run)
        outcome = run.outcome
        if outcome is None:
            # Stopped before its backup answered (its start could not be said, its step raised): the job's row closes
            # with why, and at which step.
            outcome = B.refused_outcome(item, log_id=log_id, clock=clock, error=stopped_at["error"],
                                        step=int(stopped_at["row"]["number"]))
        if outcome.stopped:
            B.count_backup(summary, outcome)
            continue
        result = outcome.result
        times = {"started_at": started_at, "finished_at": outcome.finished_at}
        run_id = steps.backup_run_id
        done_row = steps.row("backup_done")
        if stopped_at is not None and stopped_at["row"] is not done_row:
            # Stopped before its backup's end - nothing written to carry on (section 5.2, step 2): the process
            # ends at that step, said by its last row.
            _say(ctx, command="backup", phase="PROCESS_DONE",
                 said=BM.process_done(item.backup_id, steps.last, started_at=started_at,
                                      finished_at=outcome.finished_at, failed_step=stopped_at["row"]["number"],
                                      where=[B.where_without_a_repository(item, outcome.catalog_summary)],
                                      error=stopped_at["error"][:300]),
                 notify=item.notify, metadata=outcome.metadata, level="error", **times)
            B.close_backup_job(outcome, store=plan.store)
            B.count_backup(summary, outcome)
            continue
        entry = entries.get(item.backup_id)
        claimed = None
        takes = B.repository_takes_it(plan.catalog, item, outcome.catalog_summary)
        if takes and entry is not None and steps.runs("copy_started"):
            # The offload claimed BEFORE the backup's row closes: no other pass takes these files first.
            try:
                claimed = O.start_offload_run(entry, store=plan.store, metadata={
                    "backup_id": entry.backup_id, "server_id": entry.server_id,
                    "repository_server_id": entry.offload.server_id, "backup_run_id": int(run_id)})
            except RunAlreadyClaimed:
                claimed = None  # another pass holds this entry's offload: a later pass says the repository's rows
        elif not takes:
            # Nothing of this backup goes to the repository: its process ends here, in its last row's message.
            failed = result.status != "done"
            _end(steps, lambda: _say(
                ctx, command="backup", phase="PROCESS_DONE",
                said=BM.process_done(item.backup_id, steps.last, started_at=started_at,
                                     finished_at=outcome.finished_at,
                                     failed_step=done_row["number"] if failed else None,
                                     where=[B.where_without_a_repository(item, outcome.catalog_summary)],
                                     warnings=BM.export_warnings(outcome.metadata.get("server_metadata")),
                                     error=" ".join(str(result.error_text or "failed").split())[:300]
                                     if failed else ""),
                notify=item.notify, metadata=outcome.metadata, level=outcome.level, **times), done=not failed)
        B.close_backup_job(outcome, store=plan.store)
        B.count_backup(summary, outcome)
        if claimed is not None:
            ctx.locked = lockdown_on(app_config)
            backup_run = plan.catalog.backup_run(int(run_id))
            per_pass = int(entry.offload.files_per_pass)
            summary.setdefault("offload", []).append(_offload(
                entry, ctx=ctx, run=backup_run, steps=steps, own=True,
                rows=O.run_rows(entry, catalog=plan.catalog, backup_run_id=int(run_id)),
                releasable=[], expirable=O._expirable(entry, plan.catalog), last=True, claimed=claimed,
                bundle_of=_bundle_to_carry(item, outcome), bundle_left_on_node=_bundle_left_on_node(item, outcome),
                refresh_release=O.release_refresher(entry, catalog=plan.catalog, locked=ctx.locked,
                                                    per_pass=per_pass),
                summary={"ran": 0, "succeeded": 0, "failed": 0}))
    return summary


def _lost_fulls(item: Any, *, ctx: _Pass, jobs: Any) -> tuple[dict[str, Any], list[Any], tuple[str, ...]]:
    """``(bases, fulls, said)``: the full each database of a SQL Server differential stands on (``lost_full.read``), the
    full jobs to run before it, and its step 1's lines about what is not settled."""
    from dbabrain.backup_restore import backup as B
    from dbabrain.backup_restore import lost_full as LF

    try:
        secrets = B._load_secrets(data_dir=ctx.data_dir, key=ctx.key, key_base64=ctx.key_base64)
    except Exception:  # noqa: BLE001 - the login is then looked up without them, and says why if it cannot
        secrets = None
    bases = LF.read(item, catalog=ctx.catalog, data_dir=ctx.data_dir, secrets=secrets)
    latest = ctx.store.fetch_latest_job_runs_by_job_code()

    def last_started(job: Any) -> Any:
        row = latest.get(job.job_code)
        return None if row is None else row["started_at"]

    fulls, said = LF.fulls_to_take(item, bases, jobs=jobs, last_started=last_started)
    return bases, fulls, tuple(said)


def _recover(found: list[dict[str, Any]], *, by_run_id: int | None, begins: Any, ctx: _Pass, jobs: Any,
             entries: list[Any], refused: Any, config_path: Any, store: Any) -> list[Any]:
    """Earlier runs' open steps carried on (``backup_recover.carry_on``) with the parts this workflow has: the scrub on
    one run's unhashed files, a run never recorded held to its receipt, and the offload of one run - claimed, said and
    recorded as any offload is. ``entries``: the offload entries of ``jobs``, as the pass that asks built them from all
    it loaded - built here from one entry's jobs, the server's instance bundle, which its FULL entry states, read as
    two stray files (2.7.0.58)."""
    from dbabrain.backup_restore import backup as B
    from dbabrain.backup_restore import backup_recover as BR
    from dbabrain.backup_restore import offload as O
    from dbabrain.backup_restore import unrecorded
    from dbabrain.backup_restore.adopt import DEAD_STATUS
    from dbabrain.db import flow_steps as FS
    from dbabrain.db.lockdown_store import lockdown_on

    ctx.locked = lockdown_on(ctx.app_config)

    def ended_unreported(job_run_id: int) -> bool:
        held = store.fetch_job_run(job_run_id)
        return held is not None and str(held["status"] or "").upper() == DEAD_STATUS

    def record_late(run: dict[str, Any], row: dict[str, Any], entry_jobs: list[Any], claim: Any) -> dict[str, Any]:
        with ctx.catalog.connect() as conn:
            kept = next(held["result_json"] for held in FS.run_steps_of(conn, backup_run_id=int(run["backup_run_id"]))
                        if held["run_step_id"] == row["run_step_id"])
        return unrecorded.carry_on(run, result_json=kept, jobs=entry_jobs, catalog=ctx.catalog,
                                   app_config=ctx.app_config, claim=claim, ended_unreported=ended_unreported,
                                   data_dir=ctx.data_dir, key=ctx.key, key_base64=ctx.key_base64)

    def hash_late(backup_id: str, backup_run_id: int) -> dict[str, Any]:
        return B.verify_backup_files(app_config=ctx.app_config, config_path=config_path, backup_id=backup_id,
                                     data_dir=ctx.data_dir, key=ctx.key, key_base64=ctx.key_base64,
                                     limit=len(ctx.catalog.backup_run_rows(backup_run_id)),
                                     unhashed_of_run=backup_run_id)

    def carry_out(entry: Any, run: dict[str, Any], steps: Any) -> dict[str, Any]:
        plan = O.plan_entry(entry, catalog=ctx.catalog, app_config=ctx.app_config, running=set(), locked=ctx.locked)
        return _offload(entry, ctx=ctx, run=run, steps=steps, own=False,
                        rows=O.run_rows(entry, catalog=ctx.catalog, backup_run_id=int(run["backup_run_id"])),
                        releasable=plan.releasable, expirable=plan.expirable, last=True,
                        refresh_release=O.release_refresher(entry, catalog=ctx.catalog, locked=ctx.locked,
                                                            per_pass=plan.per_pass),
                        summary={"ran": 0, "succeeded": 0, "failed": 0})

    return BR.carry_on(found, by_run_id=by_run_id, recovery=BR.Recovery(
        catalog=ctx.catalog, jobs=jobs, refused=frozenset(str(item["backup_id"]) for item in refused),
        entries={entry.backup_id: entry for entry in entries}, hash_late=hash_late,
        record_late=record_late, offload=carry_out, begins=begins,
        sealed=lambda entry: O.encryption_state(entry, app_config=ctx.app_config)[0]))


def _after_backup(item: Any, outcome: Any, *, ctx: _Pass) -> tuple[dict[str, Any] | None, str]:
    """What the backup's end says beside its files: an Oracle entry's RMAN chain, asked of its source now (0.40.0,
    1.380), and the level of its message - a chain not recorded is a warning; the backup stands."""
    run_id = (outcome.catalog_summary or {}).get("backup_run_id")
    chain = _record_rman_chain(item, run_id=run_id, ctx=ctx) if outcome.result.status == "done" else None
    level = outcome.level
    if chain and chain.get("error") and level in (None, "logging", "info"):
        level = "warning"
    return chain, level


def _backup_dry_run(item: Any, *, catalog: Any) -> dict[str, Any]:
    """A dry run of a due job is its step 0 alone: the kind's steps planned and named, nothing opened, written or
    run - or why its run would be refused, by name."""
    from dbabrain.backup_restore import backup_flow as BF

    try:
        return {"job": item.label, "status": "dry-run", "steps": BF.dry_rows(item, catalog=catalog)}
    except Exception as exc:  # noqa: BLE001 - the refusal is the answer
        return {"job": item.label, "status": "refused", "error": " ".join(f"{type(exc).__name__}: {exc}".split())}


def run_offloads(
    *,
    app_config: Any,
    config_path: str,
    logger: Any = None,
    backup_id: str | None = None,
    data_dir: Any = None,
    key: str | None = None,
    key_base64: str | None = None,
    dry_run: bool = False,
    limit: int | None = None,
    sleep: Any = time.sleep,
) -> dict[str, Any]:
    """The pass for what each backup's own process left: a copy to try again, files past
    ``offload_files_per_pass``, an encryption an earlier pass left running, the upkeep - said as the
    steps they are (1.374). An entry with nothing to do writes nothing: no run row, no message.
    ``limit`` overrides the entry's ``offload_files_per_pass`` for this pass only."""
    from dbabrain.backup_restore import backup_flow as BF
    from dbabrain.backup_restore import backup_recover as BR
    from dbabrain.backup_restore import offload as O
    from dbabrain.backup_restore import schedule
    from dbabrain.db.backup_catalog import BackupCatalogStore
    from dbabrain.db.lockdown_store import lockdown_on
    from dbabrain.db.store import DbaBrainStore

    entries = [e for e in O.entries_to_offload(config_path) if not backup_id or e.backup_id == backup_id]
    summary: dict[str, Any] = {"entries": len(entries), "ran": 0, "succeeded": 0, "failed": 0, "jobs": []}
    if not entries:
        summary["said"] = O.said(summary, backup_id=backup_id, dry_run=dry_run)
        return summary
    store = DbaBrainStore.from_config(app_config)
    catalog = BackupCatalogStore.from_config(app_config)
    with one_connection():
        schedule.reap_stale_runs(
            store=store, app_config=app_config, logger=logger,
            timeouts={schedule.offload_job_code(e.backup_id): e.timeout_seconds for e in entries},
            notify={schedule.offload_job_code(e.backup_id): e.first.notify for e in entries})
        # Runs whose process ended without writing their end - a replaced container's (1.506).
        schedule.close_ended_restore_runs(catalog=catalog, store=store, logger=logger)
        ctx = _Pass(app_config=app_config, store=store, catalog=catalog, logger=logger, data_dir=data_dir, key=key,
                    key_base64=key_base64, sleep=sleep, locked=lockdown_on(app_config))
        running = O.backup_runs_still_running(store)
        backing_up = O.backup_jobs_running(store)
    rest = iter(entries)
    while (found := _next_entry_with_work(rest, ctx=ctx, running=running, backing_up=backing_up, limit=limit,
                                          dry_run=dry_run)) is not None:
        entry, plan, waiting = found
        if dry_run:
            summary["jobs"].append({"backup_id": entry.backup_id, "status": "dry-run", "to_copy": len(plan.rows),
                                    "to_release": len(plan.releasable), "to_expire": len(plan.expirable),
                                    "to_encrypt": len(plan.encryptable),
                                    "to_recover": len(BR.grouped(waiting))})
            continue
        if waiting:
            _recover_in_a_pass(entry, waiting, ctx=ctx, config_path=config_path, summary=summary, store=store)
            plan = O.plan_entry(entry, catalog=catalog, app_config=app_config, running=running, locked=ctx.locked,
                                limit=limit, backing_up=backing_up)
            if plan.empty:
                continue
        refresh = O.release_refresher(entry, catalog=catalog, locked=ctx.locked, per_pass=plan.per_pass)
        # One backup after another: each backup's files are one offload run carrying out that run's rows, so one
        # backup's messages are never interleaved with another's. The retention and the folder check go
        # with the last; a pass with no file to copy is the entry's upkeep, said alone by its step's name.
        groups = O.by_backup_run(plan.rows) or [(None, [])]
        for index, (run_id, group) in enumerate(groups):
            last = index == len(groups) - 1
            run = catalog.backup_run(run_id) if run_id is not None else None
            summary["jobs"].append(_offload(
                entry, ctx=ctx, run=run, steps=_steps_of_offload(entry, run, ctx=ctx), own=False, rows=group,
                releasable=plan.releasable if index == 0 else [], expirable=plan.expirable if last else [],
                last=last, refresh_release=refresh, summary=summary))
    summary["said"] = O.said(summary, backup_id=backup_id, dry_run=dry_run)
    return summary


@one_connection()
def _next_entry_with_work(rest: Any, *, ctx: _Pass, running: set[int], backing_up: set[str], limit: int | None,
                          dry_run: bool) -> tuple[Any, Any, list[dict[str, Any]]] | None:
    """The next of ``rest`` with something to do - ``(entry, its plan, its runs to carry on)`` - or ``None``.

    An entry with nothing to do is six reads of the store and no word, and most passes find only such entries. They
    are read over one connection, which is closed before the work: that may take hours, and what the entries after it
    need is read when their turn comes."""
    from dbabrain.backup_restore import backup_flow as BF
    from dbabrain.backup_restore import backup_recover as BR
    from dbabrain.backup_restore import offload as O

    for entry in rest:
        if not dry_run:
            # A step left running by a process that ended without reporting (killed, its container replaced) is
            # closed `failed` once no process of the entry runs - never left running for ever (UC-239-TC19).
            BF.close_orphans(ctx.catalog, ctx.store, entry.backup_id, prefixes=O.process_codes(entry))
        plan = O.plan_entry(entry, catalog=ctx.catalog, app_config=ctx.app_config, running=running, locked=ctx.locked,
                            limit=limit, backing_up=backing_up)
        # A run with a repository step failed and no file waiting for its copy: nothing above would name it again, so
        # this pass carries it on (2.5.0, S6) - the whole recovery of an entry whose level no DIFF or LOG follows.
        waiting = BR.open_repository_steps(ctx.catalog, entry, taken={row.get("backup_run_id") for row in plan.rows},
                                           busy=bool(set(O.process_codes(entry)) & backing_up))
        if not plan.empty or waiting:
            return entry, plan, waiting
    return None


def _recover_in_a_pass(entry: Any, waiting: list[dict[str, Any]], *, ctx: _Pass, config_path: Any,
                       summary: dict[str, Any], store: Any) -> None:
    """An entry's earlier runs carried on by an offload pass: each step closed is ``done`` - no later backup did it. The
    offload says the steps it carries out; a run that can no longer be carried on is said here."""
    from dbabrain.backup_restore import backup_flow as BF
    from dbabrain.backup_restore import backup_messages as BM

    carried = _recover(waiting, by_run_id=None, begins=lambda: None, ctx=ctx, jobs=entry.jobs, entries=[entry],
                       refused=(), config_path=config_path, store=store)
    summary["jobs"] += [{"backup_id": one.backup_id, "backup_run_id": one.backup_run_id, "status": one.outcome,
                         "steps": one.steps, "why": one.why} for one in carried]
    abandoned = [one for one in carried if one.outcome == "abandoned"]
    if abandoned:
        _say(ctx, command="offload", phase="RECOVER_DONE",
             said=BM.recover_done(entry.backup_id, BF.step_said(ctx.catalog, "repository_upkeep"), abandoned),
             notify=entry.first.notify, metadata={"backup_id": entry.backup_id, "server_id": entry.server_id},
             level="warning")


def _steps_of_offload(entry: Any, run: dict[str, Any] | None, *, ctx: _Pass) -> Any:
    """The rows a pass carries out for ``run`` (``backup_flow.steps_of_run``); ``None`` for the entry's upkeep alone,
    which is no run's. A run whose steps cannot be named is a failure of that run's offload, said by it."""
    from dbabrain.backup_restore import backup_flow as BF

    if run is None:
        return None
    try:
        return BF.steps_of_run(ctx.catalog, run, entry.jobs)
    except Exception as exc:  # noqa: BLE001 - that run's offload fails by name; the pass goes on
        return exc


def _bundle_to_carry(item: Any, outcome: Any) -> Any:
    """The backup job whose metadata bundle this run exported and its entry carries to the repository
    (0.40.0, 1.376) - ``None`` when there is none to carry."""
    plan = getattr(item, "server_metadata", None)
    exported = (outcome.metadata.get("server_metadata") or {}) if outcome is not None else {}
    if plan is None or not getattr(plan, "enabled", False) or not getattr(plan, "repository_path", ""):
        return None
    return item if exported.get("ok") else None


def _bundle_left_on_node(item: Any, outcome: Any) -> bool:
    """This run exported a bundle that no ``repository_path`` carries (1.5.0, 1.451) - step 5 says so."""
    plan = getattr(item, "server_metadata", None)
    exported = (outcome.metadata.get("server_metadata") or {}) if outcome is not None else {}
    return bool(plan is not None and getattr(plan, "enabled", False) and not getattr(plan, "repository_path", "")
                and exported.get("ok"))


def _offload(entry: Any, *, ctx: _Pass, run: dict[str, Any] | None, steps: Any, own: bool,
             rows: list[dict[str, Any]], releasable: list[dict[str, Any]], expirable: list[dict[str, Any]], last: bool,
             summary: dict[str, Any], refresh_release: Any = None, claimed: tuple[int, str] | None = None,
             bundle_of: Any = None, bundle_left_on_node: bool = False) -> dict[str, Any]:
    """One offload run - one backup's files, or the entry's upkeep - carrying out the run's repository rows in order
    and saying each (``steps``: the run's rows, ``backup_flow.BackupSteps``; ``None`` for the upkeep alone).

    The rows after the copy wait for the backup's last file: a backup cut by ``offload_files_per_pass`` says its copy
    in part and ends in a later pass. A step that fails ends the process at that step; the next pass starts again
    from its copy. An encryption an earlier pass left running is not a failure: this pass says the encryption and the
    plain files waiting, the upkeep, and the end, and the pass that finishes it says that backup's encryption, plain
    files and end (the operator, 2026-11-16). ``own``: the run that just ended, in its own process - any other run's
    messages name it, its id and when it was taken (2.2.0.12).
    """
    from dbabrain.backup_restore import backup_flow as BF
    from dbabrain.backup_restore import backup_messages as BM
    from dbabrain.backup_restore import offload as O

    run_id = int(run["backup_run_id"]) if run else None
    metadata: dict[str, Any] = {
        "backup_id": entry.backup_id, "server_id": entry.server_id, "repository_server_id": entry.offload.server_id,
        "to_copy": len(rows), "to_release": len(releasable), "to_expire": len(expirable),
        **({"backup_run_id": run_id} if run_id is not None else {})}
    if claimed is None:
        try:
            claimed = O.start_offload_run(entry, store=ctx.store, metadata=metadata)
        except RunAlreadyClaimed:
            return {"backup_id": entry.backup_id, "status": "already_running"}
    log_id, started_at = claimed
    summary["ran"] += 1
    started = time.monotonic()
    repository_id = str(entry.offload.server_id)
    result: dict[str, Any] = {}
    error = ""
    unnamed = steps if isinstance(steps, Exception) else None
    steps = None if unnamed is not None else steps
    # The row a failure is charged to - where the process stopped, said by its last row. A run carried on with nothing
    # left to copy (2.5.0, S6) is charged to its first step still open, never to a copy that was made.
    step = "copy_started"
    if steps is not None and not rows:
        step = next((row["function"] for row in steps.rows if row["number"] > steps.row("backup_done")["number"]
                     and row["state"] in ("failed", "planned")), step)
    left = 0
    encrypted: set[int] = set()
    on_the_way: dict[str, Any] | None = None
    after: dict[str, Any] = {}
    waiting_before: dict[int, list[int]] = {}

    def tell(phase: str, said: dict[str, Any], *, about: dict[str, Any] | None = run,
             level: str | None = None) -> None:
        if about is not None and (not own or about is not run):
            # Not the run that just ended (2.2.0.12): said with the run it is about.
            said = {**said, "flow_lines": [BM.earlier_run(about), *said.get("flow_lines", [])]}
        _say(ctx, command="offload", phase=phase, said=said, notify=entry.first.notify, started_at=started_at,
             metadata={**metadata, **({"backup_run_id": int(about["backup_run_id"])} if about is not None else {})},
             level=level)

    def mark(function: str, state: str, **values: Any) -> None:
        if steps is not None:
            steps.set(function, state, **values)

    try:
        if unnamed is not None:
            raise unnamed
        if entry.offload.encrypt:
            waiting_before = O.waiting_backups(ctx.store, entry, catalog=ctx.catalog)
        hosts, secrets = O.open_hosts(entry, data_dir=ctx.data_dir, key=ctx.key, key_base64=ctx.key_base64)
        sealing = O.sealing_of(entry, app_config=ctx.app_config, secrets=secrets, key=ctx.key,
                               key_base64=ctx.key_base64) if rows else None
        if rows and steps is not None:
            again = any(str(r.get("offload_state") or "") == "failed" for r in rows) or any(
                str(f.get("offload_state") or "") == "verified" for f in ctx.catalog.backup_run_rows(run_id))
            mark("copy_started", "running", started=True)
            tell("COPY_START", BM.copy_started(
                entry.backup_id, steps.row("copy_started"), files=len(rows),
                size_bytes=sum(int(r.get("size_bytes") or 0) for r in rows), again=again,
                directory=any(O.I.is_base_directory(r.get("file_type"), r.get("file_name")) for r in rows)))
            if steps.runs("encrypt_started"):
                mark("encrypt_started", "running", started=True)
                tell("ENCRYPT_START", BM.encrypt_started(entry.backup_id, steps.row("encrypt_started"),
                                                         on_the_way=sealing is not None))
        if rows:
            result["copy"] = O.offload_entry(entry, catalog=ctx.catalog, hosts=hosts, rows=rows, sleep=ctx.sleep,
                                             sealing=sealing)
            mark("copy_started", "done", ended=True, result={"files": len(rows)})
            if bundle_of is not None:
                result["bundle"] = _carry_bundle(entry, bundle_of, ctx=ctx, hosts=hosts, secrets=secrets)
            if steps is not None:
                left = O.files_left(entry, catalog=ctx.catalog, backup_run_id=run_id)
                copied = result["copy"]
                tell("COPY_DONE", BM.copy_done(entry.backup_id, steps.row("copy_done"), copied,
                                               repository=repository_id, left=left, bundle=result.get("bundle"),
                                               bundle_left_on_node=bundle_left_on_node))
                if copied.get("failed"):
                    mark("copy_done", "failed", started=True, ended=True, error_text="; ".join(copied["failed"][:5]))
                elif not left:
                    mark("copy_done", "done", started=True, ended=True,
                         result={"verified": copied["verified"], "files": copied["files"]})
        step = "encrypt_started"
        if entry.offload.encrypt:
            after = O.encrypt_copies(entry, app_config=ctx.app_config, catalog=ctx.catalog, hosts=hosts,
                                     secrets=secrets, key=ctx.key, key_base64=ctx.key_base64)
            on_the_way = (result.get("copy") or {}).pop("sealed", None)
            result["encrypt"] = O._merge_encrypt(on_the_way, after)
            mark("encrypt_started", "done", ended=True)
        step = "backup_plain_files_cleared"
        if refresh_release is not None and (rows or result.get("encrypt")):
            # This pass's own copies, verified (and sealed) just now, are released in this pass too.
            releasable = refresh_release()
        sealed: dict[int, list[dict[str, Any]]] = {}
        if entry.offload.encrypt or releasable or expirable:
            encrypted, sealed = O.encryption_state(entry, app_config=ctx.app_config)
        if releasable:
            result["release"] = O.release_sources(entry, catalog=ctx.catalog, hosts=hosts, rows=releasable,
                                                  encrypted=encrypted, sealed=sealed)
        step = "repository_upkeep"
        if expirable and last:
            result["expire"] = O.prune_repository(entry, catalog=ctx.catalog, hosts=hosts, encrypted=encrypted,
                                                  sealed=sealed)
        if entry.offload.repository_check and last:
            result["repository_check"] = O.check_folder(entry, store=ctx.store, catalog=ctx.catalog,
                                                        app_config=ctx.app_config, hosts=hosts)
        step = "backup_process_done"
    except Exception as exc:  # noqa: BLE001 - one entry's failure is its own run's, never the pass's
        error = f"{type(exc).__name__}: {exc}"[:2000]
        failing = steps.row(step) if steps is not None else None
        if failing is not None and failing["state"] != "off":
            mark(step, "failed", started=failing["state"] == "planned", ended=True, error_text=error)
    # Whose rows: this backup's (its encryption, its plain files), an earlier backup that was waiting (its
    # encryption, plain files and end), or the rest - sealed late (the upkeep).
    own_ids = ({int(f["file_id"]) for f in ctx.catalog.backup_run_rows(run_id)} if run_id is not None and not error
               else set())
    sealed_now = set(encrypted) | set(after.get("file_ids") or [])
    finished_waiting = {b: ids for b, ids in waiting_before.items() if b != run_id and ids and set(ids) <= sealed_now}
    late = O.rows_of(after, exclude=own_ids | {i for ids in finished_waiting.values() for i in ids})
    own_waiting = [i for i in after.get("waiting_ids") or [] if i in own_ids]
    if own_waiting:
        metadata["encrypt_waiting"] = own_waiting
    if finished_waiting:
        metadata["encrypt_finished_runs"] = sorted(finished_waiting)
    status, finished_at = O.finish_offload_run(entry, store=ctx.store, log_id=log_id, started=started,
                                               result=result, error=error, metadata=metadata)
    key_until = O._key_until(ctx.app_config, result)
    for earlier_run_id in sorted(finished_waiting):
        earlier = ctx.catalog.backup_run(earlier_run_id)
        if earlier is not None:
            _say_a_finished_wait(entry, earlier, ids=finished_waiting[earlier_run_id], after=after, ctx=ctx,
                                 sealed=sealed_now, finished_at=finished_at, tell=tell, key_until=key_until)
    released = result.get("release") or {}
    own_files = O.repository_files(ctx.catalog, run_id) if run_id is not None else []
    own_names = [str(f.get("file_name")) for f in own_files]
    upkeep = dict(server_id=entry.server_id, repository=repository_id, offload=entry.offload,
                  earlier_released=len([i for i in released.get("deleted_ids") or [] if int(i) not in own_ids]),
                  release_refused=[r for r in released.get("refused") or []
                                   if not any(str(r).startswith(name) for name in own_names)],
                  expired=result.get("expire") or None, late=late, check=result.get("repository_check") or None)
    if run is not None and steps is not None:
        _say_the_end_of_a_backup(entry, run, steps, ctx=ctx, result=result, error=error, step=step, left=left,
                                 own=own_ids, files=own_files, encrypted=set(encrypted), on_the_way=on_the_way,
                                 after=after, own_waiting=own_waiting, upkeep=upkeep, last=last,
                                 finished_at=finished_at, tell=tell, key_until=key_until)
    elif run is not None:
        # Its steps could not be named (taken before 2.5.0, its level no job's any more): its offload fails by
        # name, said by the upkeep's step.
        tell("UPKEEP_DONE", BM.repository_upkeep(entry.backup_id, BF.step_said(ctx.catalog, "repository_upkeep"),
                                                 **upkeep, error=error))
    elif error or released or result.get("expire") or result.get("repository_check") \
            or late.get("encrypted") or late.get("failed"):
        tell("UPKEEP_DONE", BM.repository_upkeep(entry.backup_id, BF.step_said(ctx.catalog, "repository_upkeep"),
                                                 **upkeep, error=error))
    summary["succeeded" if status == "done" else "failed"] += 1
    return {"backup_id": entry.backup_id, "status": status, **result, **({"error": error} if error else {})}


def _carry_bundle(entry: Any, job: Any, *, ctx: _Pass, hosts: Any, secrets: dict[str, str]) -> dict[str, Any]:
    """The instance's metadata bundle, sealed and carried beside its backups (0.40.0, 1.376). Never the
    reason a backup's copy fails: what went wrong is said on its own line."""
    from dbabrain.backup_restore import instance_bundle_store
    from dbabrain.backup_restore.server_metadata import instance_bundle_dir
    from dbabrain.lib.secret_text import resolve_cli_key, resolve_key

    try:
        return instance_bundle_store.carry_to_repository(
            entry, bundle_dir=instance_bundle_dir(entry.server_id),
            repository_path=str(job.server_metadata.repository_path), repository_host=hosts.repository_host,
            app_config=ctx.app_config, secrets=secrets,
            passphrase=resolve_cli_key(ctx.key, ctx.key_base64) or resolve_key() or "")
    except Exception as exc:  # noqa: BLE001 - said on step 5's line, the backup stands
        return {"error": f"{type(exc).__name__}: {exc}"[:400], "path": str(job.server_metadata.repository_path)}


def _say_a_finished_wait(entry: Any, run: dict[str, Any], *, ids: list[int], after: dict[str, Any], ctx: _Pass,
                         sealed: set[int], finished_at: Any, tell: Any, key_until: str) -> None:
    """An earlier backup whose encryption this pass finished: its encryption done, its plain files cleared, its end
    - each said by that run's own row, and named as that run (2.2.0.12)."""
    from dbabrain.backup_restore import backup_flow as BF
    from dbabrain.backup_restore import backup_messages as BM
    from dbabrain.backup_restore import offload as O

    run_id = int(run["backup_run_id"])
    try:
        steps = BF.steps_of_run(ctx.catalog, run, entry.jobs)
    except Exception as exc:  # noqa: BLE001 - said by the upkeep: its steps cannot be named
        tell("UPKEEP_DONE", BM.repository_upkeep(
            entry.backup_id, BF.step_said(ctx.catalog, "repository_upkeep"), server_id=entry.server_id,
            repository=str(entry.offload.server_id), offload=entry.offload,
            error=f"backup run {run_id}: {type(exc).__name__}: {exc}"[:400]), about=run)
        return
    files = O.repository_files(ctx.catalog, run_id)
    on_repository = [f for f in files if str(f.get("offload_state") or "") == "verified"]
    plain = sum(1 for f in on_repository if int(f["file_id"]) not in sealed)
    warnings = _backup_run_warnings(run, ctx=ctx)
    tell("ENCRYPT_DONE", BM.encrypt_done(entry.backup_id, steps.row("encrypt_done"),
                                         O.rows_of(after, only=set(ids)), key_until=key_until), about=run)
    steps.set("encrypt_done", "done", ended=True)
    plain_row = steps.row("backup_plain_files_cleared")
    if plain_row is not None and plain_row["state"] != "off":
        tell("PLAIN_DONE", BM.plain_cleared(
            entry.backup_id, plain_row, server_id=entry.server_id, delete_source=bool(entry.offload.delete_source),
            released=None, own_files=len(files),
            own_released=sum(1 for f in files if str(f.get("state") or "") != "present"),
            repository=str(entry.offload.server_id), repository_plain=plain), about=run)
        steps.set("backup_plain_files_cleared", "failed" if plain else "done", ended=True)
    failed = _plain_failed_at(steps) if plain else None
    _end(steps, lambda: tell("PROCESS_DONE", BM.process_done(
        entry.backup_id, steps.last, started_at=run.get("started_at"), finished_at=finished_at, failed_step=failed,
        where=[f"✅ on {entry.offload.server_id}: {len(on_repository)} of {len(files)} file(s) of this backup"
               + (", each .age" if on_repository and not plain else "")], warnings=warnings),
         about=run, level="warning" if warnings and not plain else None), done=failed is None)


def _plain_failed_at(steps: Any) -> Any:
    """The row plain files left on the repository are charged to: its plain-files row, or - where the entry keeps its
    sources and that row is off - its encryption's end, whose work left them plain."""
    row = steps.row("backup_plain_files_cleared")
    if row is None or row["state"] == "off":
        row = steps.row("encrypt_done")
    return row["number"]


def _say_the_end_of_a_backup(entry: Any, run: dict[str, Any], steps: Any, *, ctx: _Pass, result: dict[str, Any],
                             error: str, step: str, left: int, own: set[int], files: list[dict[str, Any]],
                             encrypted: set[int], on_the_way: dict[str, Any] | None, after: dict[str, Any],
                             own_waiting: list[int], upkeep: dict[str, Any], last: bool, finished_at: Any, tell: Any,
                             key_until: str) -> None:
    """The repository rows of one backup after its copy - once its last file is through, or when a step failed.

    The plain files are read, not assumed (the operator listed the step as *clear the plain files from server_id and
    the repo*): at the source, how many of this backup's files are deleted and how many kept; at the repository,
    which of its copies are not sealed."""
    from dbabrain.backup_restore import backup_messages as BM
    from dbabrain.backup_restore import offload as O

    copied = result.get("copy") or {}
    released = result.get("release") or {}
    warnings = _backup_run_warnings(run, ctx=ctx)
    if error and step in ("copy_started", "copy_done", "encrypt_started", "encrypt_done",
                          "backup_plain_files_cleared"):
        # Stopped before its steps were through: the process ends at the step it was in.
        tell("PROCESS_DONE", BM.process_done(entry.backup_id, steps.last, started_at=run.get("started_at"),
                                             finished_at=finished_at, failed_step=steps.row(step)["number"],
                                             error=error, warnings=warnings))
        return
    own_encrypt = O.rows_of(after, only=own)
    if on_the_way:
        own_encrypt = {**own_encrypt, "rows": own_encrypt["rows"] + int(on_the_way.get("rows") or 0),
                       "encrypted": own_encrypt["encrypted"] + int(on_the_way.get("encrypted") or 0),
                       "failed": list(on_the_way.get("failed") or []) + own_encrypt["failed"],
                       "key_id": on_the_way.get("key_id") or own_encrypt.get("key_id")}
    if copied and steps.runs("encrypt_done"):
        tell("ENCRYPT_DONE", BM.encrypt_done(entry.backup_id, steps.row("encrypt_done"), own_encrypt,
                                             key_until=key_until, waiting=len(own_waiting),
                                             repository=str(entry.offload.server_id)))
        if own_encrypt.get("failed"):
            steps.set("encrypt_done", "failed", started=True, ended=True,
                      error_text="; ".join(str(f) for f in own_encrypt["failed"][:5]))
        elif not own_waiting:
            steps.set("encrypt_done", "done", started=True, ended=True,
                      result={"encrypted": own_encrypt.get("encrypted", 0), "key_id": own_encrypt.get("key_id")})
    failed_step = (steps.row("copy_done")["number"] if copied.get("failed")
                   else steps.row("encrypt_done")["number"] if own_encrypt.get("failed") else None)
    if failed_step is None and left:
        return  # copied in part: the rest, and this backup's end, in a later pass
    names = [str(f.get("file_name")) for f in files]
    own_refused = [r for r in released.get("refused") or [] if any(str(r).startswith(name) for name in names)]
    on_repository = [f for f in files if str(f.get("offload_state") or "") == "verified"]
    repository_plain = (sum(1 for f in on_repository if int(f["file_id"]) not in encrypted)
                        if entry.offload.encrypt else None)
    if failed_step is None and steps.runs("backup_plain_files_cleared"):
        tell("PLAIN_DONE", BM.plain_cleared(
            entry.backup_id, steps.row("backup_plain_files_cleared"), server_id=entry.server_id,
            delete_source=bool(entry.offload.delete_source), released={"refused": own_refused}, own_files=len(files),
            own_released=sum(1 for f in files if str(f.get("state") or "") != "present"),
            repository=str(entry.offload.server_id), repository_plain=repository_plain, locked=ctx.locked,
            waiting=bool(own_waiting)))
        if own_refused or (repository_plain and not own_waiting):
            steps.set("backup_plain_files_cleared", "failed", started=True, ended=True,
                      error_text="; ".join(str(r) for r in own_refused[:5])
                      or f"{repository_plain} file(s) of this backup still plain on {entry.offload.server_id}")
        elif not own_waiting:
            steps.set("backup_plain_files_cleared", "done", started=True, ended=True)
    said = BM.repository_upkeep(entry.backup_id, steps.row("repository_upkeep"), **upkeep, error=error)
    if not last and entry.offload.repository_check:
        # The folder is checked once a pass, after its last backup: said there, not "not run" here.
        said["flow_lines"] = [line if not line.startswith("- repository check") else
                              "- repository check: after the last backup of this pass" for line in said["flow_lines"]]
    tell("UPKEEP_DONE", said)
    upkeep_failed = "FAILED" in said["flow_title"]
    steps.set("repository_upkeep", "failed" if upkeep_failed else "done", started=True, ended=True,
              **({"error_text": error or "; ".join(line for line in said["flow_lines"] if line.startswith("❌"))}
                 if upkeep_failed else {}))
    if failed_step is None and (own_refused or (repository_plain and not own_waiting)):
        failed_step = _plain_failed_at(steps)
    if (failed_step is None and str(run.get("status") or "").upper() == "ERROR"
            and steps.row("backup_done")["state"] not in ("done", "recovered")):
        # The backup itself failed on the server; its good files still went to the repository.
        failed_step = steps.row("backup_done")["number"]
    if failed_step is None and error:
        failed_step = steps.row(step)["number"]
    sealed_all = bool(on_repository) and all(int(f["file_id"]) in encrypted for f in on_repository)
    _end(steps, lambda: tell("PROCESS_DONE", BM.process_done(
        entry.backup_id, steps.last, started_at=run.get("started_at"), finished_at=finished_at,
        failed_step=failed_step,
        where=[f"✅ on {entry.offload.server_id}: {len(on_repository)} of {len(files)} file(s) of this backup"
               + (", each .age" if entry.offload.encrypt and sealed_all else "")],
        later=(f"{len(own_waiting)} file(s) still being encrypted - its encryption and plain files are said again "
               "when a later pass finishes them" if own_waiting else ""),
        error=error, warnings=warnings),
         level="warning" if warnings and failed_step is None and not error else None),
         done=failed_step is None and not own_waiting)


def _end(steps: Any, say: Any, *, done: bool) -> None:
    """The process's last row: said, then ``done`` where every step before it was. A message refused after the work
    was done fails that row alone - its step's recoverability is ``by_correction``: the record is corrected, nothing
    is run again (section 5.2, step 10)."""
    try:
        say()
    except Exception as exc:  # noqa: BLE001 - the backup and its copies stand; only their record failed
        steps.set(steps.last["function"], "failed", started=True, ended=True,
                  error_text=" ".join(f"{type(exc).__name__}: {exc}".split())[:2000])
        return
    if done:
        steps.set(steps.last["function"], "done", started=True, ended=True)


def _backup_run_warnings(run: dict[str, Any], *, ctx: _Pass) -> list[str]:
    """What the backup's own run warned of that its step 10 names (2.2.0.3) - read off that run's row, as a later
    pass that ends the process reads it too: the backup's outcome is gone by then, its row is not."""
    from dbabrain.backup_restore import backup_messages as BM

    job_run_id = run.get("job_run_id")
    row = ctx.store.fetch_job_run(int(job_run_id)) if job_run_id is not None else None
    if row is None:
        return []
    return BM.export_warnings(json.loads(row["metadata_json"] or "{}").get("server_metadata"))


# --------------------------------------------------------------------------- #
# A restore's steps - the rows of its run, called and said here (0.40.0, 1.375; 2.5.0, item 2.2.0.5)
# --------------------------------------------------------------------------- #
# The operator, 2026-11-16: the workflow calls each restore step itself and says it, as it does a backup's;
# restore_by_id only answers. Since 2.5.0 the steps are the rows step 0 wrote from the kind's list in the store
# (restore_flow): their numbers and their names are the rows', never this module's.


def restored_said(outcome: dict[str, Any]) -> dict[str, str]:
    """What a restore put in, as its last message and its run row say it."""
    from dbabrain.backup_restore.restore_by_id import continued_said, landed_said

    restored = {"restored": outcome.get("plan") or ""}
    if outcome.get("verify"):
        restored["verified"] = (f"{outcome['verify'].get('checked')} database(s) checked, "
                                f"{outcome['verify'].get('failed')} unusable")
    if outcome.get("landed"):
        # Where each database stopped, as the target itself recorded it (0.39.0, 1.362).
        restored["landed"] = landed_said(outcome["landed"])
    if outcome.get("continued"):
        # Taken up from this entry's own unfinished restore (1.372).
        restored["continued"] = continued_said(outcome["continued"])
    if outcome.get("plain_deleted"):
        # The copies this entry staged - decrypted or plain - deleted after it worked (1.371).
        gone = outcome["plain_deleted"]
        # The size in the one form step 10 says it in (a lab drill, 2026-11-16: step 10 said 2.6 GB
        # and step 11 the same files as 2746138112 bytes).
        restored["plain_deleted"] = (f"{gone.get('deleted', 0)} of {gone.get('plain_files', 0)} staged "
                                     f"copy(ies) ({restore_messages.size_said(gone.get('bytes_deleted', 0))})")
    return restored


class _RestoreSay:
    """Says one restore's steps as its rows run - each under its row's number and name - and knows the row a failure
    stopped in. Holds no step of its own: the rows are step 0's (:meth:`follow`)."""

    def __init__(self, *, app_config: Any, logger: Any, notify: Any, metadata: dict[str, Any], restore_id: str,
                 target: str, source: str = "", command: str = "restore-workflow") -> None:
        self.app_config, self.logger, self.notify = app_config, logger, notify
        self.metadata, self.restore_id, self.command = metadata, restore_id, command
        self.target = target
        self.source = source
        self.rows: list[dict[str, Any]] = []      # the run's rows, once step 0 wrote them
        self.current: dict[str, Any] | None = None  # the row running now - where a failure stopped
        self.closed = False  # the row running last said itself done: a failure now is AFTER it, not in it
        self.left_behind: dict[str, Any] | None = None  # what a failed run left on the target (2.2.0.8)
        # Its end is measured from this, on the monotonic clock (2.2.0.13): the wall clock is set back daily.
        self.clock = run_clock.RunClock.start()
        self.started_at = self.clock.started_at

    def _emit(self, phase: str, said: dict[str, Any], *, level: str | None = None,
              event: dict[str, Any] | None = None, **extra: Any) -> None:
        bad = any(str(line).startswith("❌") for line in said.get("flow_lines") or []) or "FAILED" in said["flow_title"]
        if bad and phase.endswith("_DONE"):
            phase = phase[:-len("_DONE")] + "_ERROR"
        emit_backup_restore_event(
            app_config=self.app_config, command=self.command, phase=phase,
            level=level or ("error" if bad else "logging"),
            message=_said_text(said),
            logger=self.logger, started_at=self.started_at, metadata={**self.metadata, **extra, **said},
            notify=self.notify, **(event or {}))

    def follow(self, rows: list[dict[str, Any]]) -> None:
        """The run's rows as step 0 wrote them: what the last message is numbered by."""
        self.rows = rows

    def entering(self, row: dict[str, Any]) -> None:
        """A row about to run: a failure from now on is that row's, said by the last step."""
        self.current = row
        self.closed = False

    def started(self, said: dict[str, Any], *, row: dict[str, Any]) -> None:
        """Step 1 - the run's start, with every step step 0 planned."""
        self.entering(row)
        self._emit("START", said)

    def done(self, row: dict[str, Any]) -> None:
        """``row`` is over - done, or said off: what fails next fails after it, not in it (run 21577, 2026-12-16).
        Read off its row, never off a message: a log said done is not its step done."""
        self.current = row
        self.closed = True

    def tell(self, phase: str, said: dict[str, Any], *, row: dict[str, Any], level: str | None = None) -> None:
        """One message of ``row``."""
        if self.current is not row:
            self.entering(row)
        self._emit(phase, said, level=level)

    def left(self, left_behind: dict[str, Any] | None) -> None:
        """What a failed run left on the target, said in its last message (2.2.0.8)."""
        self.left_behind = left_behind

    def finished(self, *, status: str, copy_only: bool = False, restored: dict[str, Any] | None = None,
                 warnings: list[str] | None = None, error: str = "", seconds: int | None = None,
                 run_row: dict[str, Any] | None = None) -> None:
        """The last step, under the kind's last row. ``run_row``: what the run's row records (its status, duration,
        output tail), carried on the event as before."""
        ended_at = self.clock.ended_at()
        self._emit("END" if status == "done" else "ERROR", restore_messages.process_done(
            self.restore_id, status=status, last=self.rows[-1] if self.rows else None, failed_at=self.current,
            copy_only=copy_only, restored=restored, warnings=warnings, error=error, seconds=seconds,
            started_at=self.started_at, finished_at=ended_at, after_step=self.closed, left=self.left_behind),
            level=("warning" if warnings else "logging") if status == "done" else "error",
            # The run's end as its event row records it: when, how long, and why it failed.
            event={"finished_at": ended_at, "duration_ms": None if seconds is None else int(seconds) * 1000,
                   "error_text": error or None},
            **(run_row or {}))


def run_restore_by_id(request: dict[str, Any], *, data_dir: Any = None, key: str | None = None,
                      key_base64: str | None = None, catalog: Any = None, job_run_id: int | None = None,
                      say: _RestoreSay | None = None) -> dict[str, Any]:
    """Restore one configured entry, calling each of restore_by_id's steps in order and saying each
    (``say``; ``None`` says nothing). Its run rows in the catalog are closed with the outcome."""
    from dbabrain.backup_restore import restore_flow
    from dbabrain.backup_restore.copy_gate import close_restore_runs

    # Before anything is read: the kind's list of steps is in the catalog, and every step is recorded there (2.5.0,
    # item 2.2.0.5).
    catalog = restore_flow.required_catalog(catalog, restore_id=str(request.get("restore_id") or ""))
    runs: list[tuple[int, bool]] = []
    try:
        result = _restore_by_id_steps(request, data_dir=data_dir, key=key, key_base64=key_base64, catalog=catalog,
                                      job_run_id=job_run_id, say=say, runs=runs)
    except Exception as exc:
        close_restore_runs(catalog, runs, phase="error", error_text=f"{type(exc).__name__}: {exc}"[:2000])
        raise
    close_restore_runs(catalog, runs, phase="copied" if result.get("copy_only") else "done", error_text="")
    return result


def _restore_by_id_steps(request: dict[str, Any], *, data_dir: Any, key: str | None, key_base64: str | None,
                         catalog: Any, job_run_id: int | None, say: _RestoreSay | None,
                         runs: list[tuple[int, bool]]) -> dict[str, Any]:
    from dbabrain.backup_restore import restore_by_id as R

    prep = R.prepare(request, data_dir=data_dir, key=key, key_base64=key_base64, catalog=catalog)
    if prep.dry_run:
        return R.dry_run(prep, catalog=catalog)
    return _restore_prepared(prep, catalog=catalog, job_run_id=job_run_id, say=say, runs=runs)


@declared(answers="output_restore_by_id")
def _restore_prepared(prep: Any, *, catalog: Any, job_run_id: int | None, say: _RestoreSay | None,
                      runs: list[tuple[int, bool]]) -> dict[str, Any]:
    """The restore itself, once prepared - step 0, then each row of its kind's list (``restore_flow``): its answer
    is the declared ``output_restore_by_id`` (2.2, 1.627)."""
    from dbabrain.backup_restore import restore_flow

    return restore_flow.run_restore(prep, catalog=catalog, job_run_id=job_run_id, say=say, runs=runs)
