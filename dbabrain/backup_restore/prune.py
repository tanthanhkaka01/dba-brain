"""Deleting a backup entry's obsolete files, as its own scheduled step.

Separate from ``backup`` on purpose, and the separation is the point. Taking a backup and deleting
one are different risks with different failure modes: a backup that fails costs a run, a prune that
is wrong costs the thing the run produced. They also want different cadences — a full runs nightly
and needs pruning weekly at most — and folding the second into the first would tie them together
forever.

The split against ``common`` is the same one the backup half uses: this reads
``restore_config.json`` for the entry, ``db_instances.json`` for the SSH host behind a
``server_id``, and the secret store for the credential; :mod:`dbabrain.common.backupfiles` is handed
a request and answers it. What comes back is recorded in ``job_runs`` and reported the same way a
backup run is, because an operator asking "did the cleanup run" is asking the same question about
the same estate.

**The backup scripts already prune their own directories**, each the way its engine does it: RMAN's
``DELETE OBSOLETE`` for Oracle, whole chains and ``pg_archivecleanup`` for PostgreSQL, age below the
newest full for SQL Server (``RETENTION_DAYS``, and ``RETENTION_SECONDS`` for a window under a day -
see ``spec_builder``). This exists for the directories nothing prunes — a Windows share, a copy on a
second host — and to make the decision inspectable before it happens: ``--dry-run`` lists every
file with the reason it is going, which the in-script cleanup cannot be asked for.

**It does not delete a file the repository has no proven copy of**, on an entry that goes to one
(:func:`not_on_the_repository`).

**It does not delete a PostgreSQL backup.** A base backup is a directory and a member of a chain;
the script drops whole chains and this would remove one directory at a time - and could not: the
delete it uses takes files only, so until 0.26.0 a PostgreSQL ``--apply`` planned, then failed on
every path. It reports, and says by name that it will not delete.
"""

from __future__ import annotations

import socket
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from dbabrain.transport import common_cli
from dbabrain.backup_restore import verified_cleanup
from dbabrain.backup_restore.backup import _load_secrets, load_backup_jobs, resolve_backup_target
from dbabrain.lib import integrity
from dbabrain.lib import verified_cleanup as rules
from dbabrain.backup_restore.events import emit_backup_restore_event
from dbabrain.lib.backupfiles_retention import AGE, DEFAULT_RETENTION_DAYS
from dbabrain.lib.declared import declared
from dbabrain.db.job_runs import JobRun
from dbabrain.db.store import DbaBrainStore, utc_now_text

#: Entries whose engine is listed from the host alone. SQL Server is asked through the instance
#: instead (the files carry their own headers), which needs a login: the job's own, when it states
#: one (:func:`sql_login`). Without one the entry is refused by name rather than half-attempted.
LISTABLE = {"oracle", "postgresql", "postgres"}

#: Engines this reports on and never deletes from: their backups are directories in chains, and
#: the backup script's own sweep is what removes them.
REPORT_ONLY = {"postgresql", "postgres"}
REPORT_ONLY_REASON = (
    "a PostgreSQL base backup is a directory in a chain: the backup script removes whole chains "
    "itself (RETENTION_DAYS, or RETENTION_SECONDS under a day) and trims the WAL archive with "
    "pg_archivecleanup. This command reports on it and deletes nothing.")


def sql_login(job: Any, *, secrets: dict[str, str] | None = None,
              data_dir: str | Path | None = None) -> dict[str, Any] | None:
    """The SQL Server login a backup job runs under, as the ``target`` block a listing takes.

    The job's script logs in as its ``env.MSSQL_USER`` with the secret behind
    ``env_secrets.MSSQL_PASSWORD``; the instance's address is the inventory's. ``None`` when the
    job states no such secret - a Windows job on integrated security - or the inventory does not
    hold the instance: the caller then says the entry cannot be listed, by name. An instance that states
    no ``port`` raises :class:`dbabrain.lib.stated_facts.FactNotStated` (R50): it had been listed on 1433,
    a number of this module's own. A job that hands a password and names no user raises it too (``sa`` is
    never a default): it had been listed as ``sa``.
    """
    from dbabrain.lib import stated_facts
    from dbabrain.lib import data_sources

    ref = str((getattr(job, "env_secrets", None) or {}).get("MSSQL_PASSWORD") or "").strip()
    password = (secrets or {}).get(ref) if ref else None
    if not password:
        return None
    instance = next((item for item in data_sources.load_db_instances(data_dir)
                     if str(item.get("server_id") or "").strip() == job.server_id), None)
    address = str((instance or {}).get("ip") or "").strip()
    if not address:
        return None
    stated_facts.require_instance_facts(instance, facts=("port",))
    env = getattr(job, "env", None) or {}
    username = str(env.get("MSSQL_USER") or "").strip()
    if not username:
        raise stated_facts.FactNotStated(
            f"backup job {getattr(job, 'label', job.server_id)} hands its script env_secrets.MSSQL_PASSWORD "
            "and states no env.MSSQL_USER - the login it signs in as (no default; upgrade-config writes the "
            "sa it ran as)")
    return {"host": address, "port": int(instance["port"]), "username": username, "password": str(password)}


def not_listable(job: Any, *, secrets: dict[str, str] | None = None,
                 data_dir: str | Path | None = None) -> str:
    """Why this job's directory cannot be listed, or ``""`` when it can."""
    engine = str(job.db_type or "").strip().lower()
    if engine in LISTABLE:
        return ""
    if engine == "sqlserver":
        from dbabrain.lib import stated_facts

        try:
            if sql_login(job, secrets=secrets, data_dir=data_dir):
                return ""
        except stated_facts.FactNotStated as exc:
            return f"sqlserver backups are listed through the instance, and {exc}"
        return ("sqlserver backups are listed through the instance, and this job states no login "
                "for it (env_secrets.MSSQL_PASSWORD); prune it with common.cli prune-backup-files "
                "and a target block.")
    return f"{engine or 'unknown'} backups cannot be listed by this command."


def prune_job_request(job: Any, *, target: Any, secrets: dict[str, str] | None = None,
                      retention_seconds: int | None = None, mode: str = AGE, delete: bool = False,
                      dry_run: bool = False, data_dir: str | Path | None = None) -> dict[str, Any]:
    """The ``prune-backup-files`` request for one configured backup job.

    Built here and not in ``common`` because every value in it is a lookup: the directory comes
    from the entry, the host from the inventory, the credential from the secret store, and the
    retention from whatever the job already declares — the same number its own script prunes with,
    so the two cannot drift apart.
    """
    # The same two helpers the backup spec uses, so a prune reaches a host exactly the way the
    # backup that filled it did. Resolved here rather than left to `common`, which holds no
    # credentials and would otherwise be handed a key_file it cannot find.
    from dbabrain.backup_restore.spec_builder import _key_passphrase, _resolved_key_file, _ssh_password

    login = (sql_login(job, secrets=secrets, data_dir=data_dir)
             if str(job.db_type or "").strip().lower() == "sqlserver" else None)
    return {
        # Only for SQL Server, which is listed through the instance.
        **({"target": login} if login else {}),
        "db_type": job.db_type,
        "path": job.backup_dir,
        # Seconds, under the one name both halves of the app read - see
        # dbabrain.lib.cleanup_retention. The planner takes them as seconds. A job whose retention
        # names types sends the object, unless the caller gave a window of its own for this run.
        "cleanup_retention": (int(retention_seconds) if retention_seconds is not None
                              else job.retention.as_config()
                              if getattr(job, "retention", None) is not None and not job.retention.uniform
                              else int(job.cleanup_retention)),
        "mode": mode,
        "delete": bool(delete),
        "dry_run": bool(dry_run),
        # How long the listing may run - the entry's; SQL Server's is the instance's own.
        **({"timeout_seconds": int(job.listing_timeout_seconds)}
           if str(job.db_type or "").strip().lower() != "sqlserver" else {}),
        "host": {
            "runtime": "docker" if target.container_name else "linux",
            "host": target.host,
            "port": target.port,
            "username": target.username,
            "container": target.container_name,
            "key_file": _resolved_key_file(target, data_dir),
            "key_passphrase": _key_passphrase(target, data_dir, secrets or {}),
            "password": _ssh_password(target, secrets or {}),
            # The dbabrain user is not in the docker group on these hosts; the metrics collectors
            # and the backup scripts both reach docker through sudo for the same reason.
            "sudo": bool(target.container_name),
        },
    }


@declared(answers="output_prune_backups")
def run_prune(
    *,
    app_config: Any,
    config_path: str | Path,
    logger: Any = None,
    backup_id: str | None = None,
    job_name: str | None = None,
    retention_seconds: int | None = None,
    mode: str = AGE,
    data_dir: str | Path | None = None,
    key: str | None = None,
    key_base64: str | None = None,
    apply: bool = False,
    allow_mass_delete: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """Prune the obsolete files of every selected backup entry.

    A file is deleted only by a verified command (0.38.0): the catalog's own record of it - its
    path, bytes and sha256 - held to the file on the host. An obsolete file the catalog does not
    know is **kept and named**; ``force`` (an operator, by hand) deletes each of those too, one
    forced command per file, and the answer records the bytes and sha256 of what went.

    ``apply`` is what makes it delete. Without it the command answers and removes nothing — the
    opposite default from ``backup``, because reporting a backup that did not happen is a wasted
    run and reporting a deletion that did not happen is not.
    """
    if apply:
        # No prune while a lockdown is on: deleting is exactly what an attacker wants next.
        from dbabrain.db.lockdown_store import refuse_if_locked

        refuse_if_locked(app_config, "prune-backups --apply")
    jobs = [item for item in load_backup_jobs(config_path) if item.active]
    if backup_id:
        jobs = [item for item in jobs if item.backup_id == backup_id]
        if not jobs:
            raise ValueError(f"No active backup entry found with backup_id={backup_id}.")
    if job_name:
        jobs = [item for item in jobs if item.job == job_name]
        if not jobs:
            raise ValueError(f"No active backup job named {job_name}.")

    store = DbaBrainStore.from_config(app_config)
    # Only a run that deletes needs the catalog: its rows are the facts each delete is held to.
    catalog = None
    if apply:
        from dbabrain.db.backup_catalog import BackupCatalogStore

        catalog = BackupCatalogStore.from_config(app_config)
    summary: dict[str, Any] = {
        "configured": len(jobs), "pruned": 0, "obsolete": 0, "deleted": 0, "failed": 0,
        "skipped": 0, "kept_unknown": 0, "apply": bool(apply), "force": bool(force), "mode": mode, "jobs": [],
    }
    secrets = _load_secrets(data_dir=data_dir, key=key, key_base64=key_base64)

    for item in jobs:
        refusal = not_listable(item, secrets=secrets, data_dir=data_dir)
        if refusal:
            # Named rather than skipped quietly: an operator who configured a SQL Server entry and
            # sees nothing happen would reasonably conclude the prune ran and found nothing.
            summary["skipped"] += 1
            summary["jobs"].append({"job": item.label, "status": "skipped", "reason": refusal})
            continue

        started_at = utc_now_text()
        # Every run brackets itself: exactly one START and exactly one terminal event. Prune only
        # ever emitted the END, so "how many prunes ran" was unanswerable from the messages, and a
        # prune that hung looked identical to one that was never due.
        emit_backup_restore_event(
            app_config=app_config, command="prune", phase="START", level="logging",
            message=f"Prune {item.label} started.", logger=logger, started_at=started_at,
            metadata={"backup_id": item.backup_id, "job": item.job}, notify=item.notify,
        )
        try:
            target = resolve_backup_target(item, data_dir=data_dir)
            report_only = str(item.db_type or "").strip().lower() in REPORT_ONLY
            request = prune_job_request(item, target=target, secrets=secrets,
                                        retention_seconds=retention_seconds, mode=mode,
                                        delete=bool(apply) and not report_only, dry_run=False,
                                        data_dir=data_dir)
            request["allow_mass_delete"] = bool(allow_mass_delete)
            result = _prune_one(request, secrets=secrets, catalog=catalog, server_id=item.server_id,
                                force=bool(force), delete_timeout=int(item.hash_timeout_seconds), offload=item.offload)
        except Exception as exc:  # noqa: BLE001 - one entry must not stop the rest.
            summary["failed"] += 1
            summary["jobs"].append({"job": item.label, "status": "error", "error": str(exc)})
            _record(store, item, status="ERROR", started_at=started_at, message=str(exc),
                    app_config=app_config, logger=logger, level="error")
            continue

        if result.get("refused"):
            summary["failed"] += 1
            summary["jobs"].append({"job": item.label, "status": "refused", "reason": result["refused"]})
            _record(store, item, status="ERROR", started_at=started_at, message=f"{item.label}: {result['refused']}",
                    app_config=app_config, logger=logger, level="error")
            continue
        obsolete = result["counts"]["obsolete"]
        cleanup = result.get("deleted") or {}
        deleted = len(cleanup.get("deleted") or []) + len(cleanup.get("forced") or [])
        kept_unknown = cleanup.get("kept") or []
        not_deleted = cleanup.get("not_deleted") or []
        summary["pruned"] += 1
        summary["obsolete"] += obsolete
        summary["deleted"] += deleted
        summary["kept_unknown"] += len(kept_unknown)
        summary["jobs"].append({
            "job": item.label, "status": "done" if not not_deleted else "not_deleted", "path": item.backup_dir,
            "retention_days": result["retention_days"], "obsolete": obsolete, "deleted": deleted,
            "kept": result["counts"]["keep"],
            # Each by name: a file the catalog does not know is somebody's to decide about.
            **({"kept_unknown": kept_unknown} if kept_unknown else {}),
            **({"forced": cleanup["forced"]} if cleanup.get("forced") else {}),
            **({"not_deleted": not_deleted} if not_deleted else {}),
            # Said on the entry it applies to: `--apply` was given and nothing was deleted - a flag and its
            # reason, each its own field (2.2: report_only held the sentence).
            **({"report_only": True, "reason": REPORT_ONLY_REASON} if apply and report_only else {}),
        })
        message = (f"{item.label}: {obsolete} obsolete of {result['counts']['total']} at "
                   f"a {result.get('window') or str(result['retention_days']) + '-day'} window"
                   + (f" - {verified_cleanup.summary_line(cleanup)}." if apply and not report_only
                      else ", nothing deleted (report only)."))
        if not_deleted:
            # A file that should have gone and did not is the run's failure, said as one.
            summary["failed"] += 1
        _record(store, item, status="ERROR" if not_deleted else "DONE", started_at=started_at, message=message,
                app_config=app_config, logger=logger, level="error" if not_deleted else "logging",
                metadata={"obsolete": obsolete, "deleted": deleted, "kept_unknown": len(kept_unknown),
                          "not_deleted": len(not_deleted)})

    return summary


def catalog_rows(catalog: Any, *, server_id: str, paths: list[str]) -> dict[str, dict[str, Any]]:
    """``{path: row}`` for the listed paths the backup catalog recorded.

    A backup file's name carries its database and a UTC stamp, so the catalog is asked by name
    (``stored_files``) - and a row counts only at the path it was recorded at: ``file_path`` (as the
    engine's own listing names it, inside a container) or ``host_path``. A file of the same name
    lying somewhere else is not that row's file, and stays unknown.
    """
    if catalog is None or not paths:
        return {}
    # By the name each file is catalogued under - a base backup's file from its directory on.
    names = sorted({integrity.catalog_name(path) for path in paths})
    rows = catalog.stored_files(server_id=server_id, file_names=names)
    found: dict[str, dict[str, Any]] = {}
    for path in paths:
        row = rows.get(integrity.catalog_name(path))
        if not row:
            continue
        recorded = [str(row.get(field) or "") for field in ("file_path", "host_path")]
        if not any(place and rules.same_path(place, path) for place in recorded):
            continue
        found[path] = row
    return found


def catalog_facts(rows: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """``{path: {"size_bytes", "sha256", "file_id"}}``: what each delete is held to, of :func:`catalog_rows`."""
    return {path: {"size_bytes": row.get("size_bytes"), "sha256": row.get("checksum_after_backup"),
                   "file_id": row.get("file_id")} for path, row in rows.items()}


#: The states of a file whose copy the repository proved: held there, or held and since let go by the repository's own
#: retention.
PROVEN_ON_THE_REPOSITORY = ("verified", "expired")


def not_on_the_repository(offload: Any, rows: Mapping[str, Mapping[str, Any]]) -> dict[str, str]:
    """``{path: why}`` - the files of an entry that goes to a repository, and that no copy has reached yet.

    The age window asks nothing of the repository: an offload stuck for longer than the window, and the prune deleted
    the one copy there was. The backup script's own window is bounded for the same reason
    (``lib.offload.source_age_cut_before``). Which files go is the offload's own question
    (``BackupCatalogStore.files_to_offload``): not a certificate, and none written before ``offload_files_since``."""
    if offload is None or not offload.enabled:
        return {}
    waiting: dict[str, str] = {}
    for path, row in rows.items():
        written = str(row.get("backup_ended_at") or row.get("created_at") or "")
        if str(row.get("file_type") or "").upper() in integrity.NEVER_ON_REPOSITORY \
                or (offload.files_since and written and written < offload.files_since):
            continue
        state = row.get("offload_state")
        if state not in PROVEN_ON_THE_REPOSITORY:
            said = state if state else "not tried"
            waiting[path] = f"no verified copy on the repository yet (offload: {said})"
    return waiting


def unsigned_paths(catalog: Any, facts: dict[str, dict[str, Any]]) -> dict[str, str]:
    """``{path: "signature: ..."}`` - the catalogued files whose catalog row does not verify against the node's data
    key: never deleted, said as kept, whatever the retention says."""
    ids = {int(fact["file_id"]): path for path, fact in facts.items() if fact.get("file_id") is not None}
    if catalog is None or not ids:
        return {}
    verdicts = catalog.file_verdicts(ids)
    return {ids[file_id]: f"signature: {verdict.state} - {verdict.reason}"
            for file_id, verdict in verdicts.items() if not verdict.ok}


@declared(answers="output_backup_prune")
def _prune_one(request: dict[str, Any], *, secrets: dict[str, str], delete_timeout: int, catalog: Any = None,
               server_id: str = "", force: bool = False, offload: Any = None) -> dict[str, Any]:
    """List, judge, and (when the request says so) delete.

    The two halves are deliberately not the same kind of thing. Listing what is on the share and
    deleting from it are **operations on another machine**, so they go through the ``common`` CLI
    like every other one; a failure there still raises, because
    :mod:`dbabrain.transport.common_cli` turns ``success: false`` into an exception rather than
    letting it look like "nothing to delete".

    Deciding *which* files the retention window no longer covers is a pure function of the listing,
    and it stays an import: it is a rule about values, and a subprocess to apply arithmetic to a
    list would be the wrong shape at any speed.
    """
    from dbabrain.lib.backupfiles_retention import plan_retention

    from dbabrain.lib import cleanup_retention

    listed = common_cli.run("list-backup-files", request)
    per_type = cleanup_retention.parse_per_type(request, context="prune", engine=request.get("db_type"))
    plan = plan_retention(
        listed["files"],
        # The configured seconds as they are: converting to whole days made anything under a day
        # 0, and 0 became DEFAULT_RETENTION_DAYS - 14 days, silently.
        retention_days=DEFAULT_RETENTION_DAYS,
        retention_seconds=int(cleanup_retention.parse(request, context="prune") or 0),
        mode=request["mode"],
        windows=cleanup_retention.windows_by_level(per_type, engine=str(request.get("db_type") or "")))
    if not request.get("delete") or not plan["obsolete_paths"]:
        return {**plan, "deleted": None}
    from dbabrain.lib.backupfiles_retention import mass_delete_refusal

    refusal = "" if request.get("allow_mass_delete") else mass_delete_refusal(
        plan["counts"]["obsolete"], plan["counts"]["total"])
    if refusal:
        # Nothing at all, not "half of it": a cap that deleted the first half of a mass delete would
        # have done half the damage before anyone looked.
        return {**plan, "deleted": None, "refused": refusal}
    # Each file by its own verified delete (0.38.0), held to what the catalog recorded for it; the
    # entry's own directory is the only place anything may be removed from. An obsolete file the
    # catalog does not know is kept and named - or, forced by hand, deleted one command per file.
    paths = list(plan["obsolete_paths"])
    rows = catalog_rows(catalog, server_id=server_id, paths=paths)
    facts = catalog_facts(rows)
    cleanup = verified_cleanup.delete_files(
        host=request["host"], paths=paths, facts=facts,
        # A file whose catalog row does not verify, and one the repository has no proven copy of, are never
        # deleted, not even forced.
        withheld={**not_on_the_repository(offload, rows), **unsigned_paths(catalog, facts)},
        must_be_under=str(request["path"]), force=bool(force),
        # Each file's delete hashes it first: the entry's hash_timeout_seconds.
        timeout_seconds=int(delete_timeout))
    return {**plan, "deleted": cleanup}


def _record(store: DbaBrainStore, job: Any, *, status: str, started_at: str, message: str,
            app_config: Any, logger: Any, level: str = "logging",
            metadata: dict[str, Any] | None = None) -> None:
    """One ``job_runs`` row per entry, under its own job code.

    Its own code and not the backup's: a prune that failed must not look like a backup that failed,
    and the scheduler's "when did this last run" is a different question for each.
    """
    code = f"backup_restore.prune_job.{job.backup_id}.{job.job}"
    store.insert_job_run(JobRun(
        job_code=code, level=level, status=status, message=message,
        started_at=started_at, finished_at=utc_now_text(), host_name=socket.gethostname(),
        metadata={"backup_id": job.backup_id, "job": job.job, "server_id": job.server_id,
                  **(metadata or {})},
    ))
    emit_backup_restore_event(
        app_config=app_config, command="prune",
        # The terminal event says which way the run ended. Reporting a failure as END at error
        # level worked only because the level overrides the phase in message_type_for; saying
        # ERROR outright means the phase alone is readable.
        phase="END" if status == "DONE" else "ERROR",
        level=level,
        message=message, logger=logger, started_at=started_at,
        metadata={"backup_id": job.backup_id, "job": job.job}, notify=job.notify,
    )
