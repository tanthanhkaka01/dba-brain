from __future__ import annotations

from dbabrain.lib.secret_text import resolve_key as resolve_store_key

from dbabrain.lib import errors
import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from dbabrain.backup_restore.backup import (
    BACKUP_TYPES,
    _load_secrets,
    load_backup_jobs,
)
from dbabrain.backup_restore.restore_script import load_script_restores, unusable_reason
from dbabrain.lib.time_window import weekdays_text
from dbabrain.lib.backup_runbook import LOG_STREAM_JOBS
from dbabrain.lib.listing import active_only, hidden_note
# The backup's and the offload's messages are the workflow's (0.40.0): a hand run goes through it too.
from dbabrain.backup_restore.workflow import run_backup, run_offloads, run_workflow
from dbabrain.backup_restore.config import (
    BACKUP_RESTORE_NOTIFY_DEFAULTS,
    retired_smb_entries,
)
from dbabrain.backup_restore.events import emit_backup_restore_event, resolve_run_id
from dbabrain.backup_restore.sanitize import sanitize_text
from dbabrain.lib.notify import NotifyConfig
from dbabrain.lib.secret_text import add_key_argument, set_key_env
from dbabrain.lib.config import load_config, resolve_config_path
from dbabrain.lib.stdout_lines import line_by_line
from dbabrain.db.store import utc_now_text
from dbabrain.logging_ops import LOG_SCOPE_ENV_VAR, log_event, log_function_call, setup_app_logger
from dbabrain.logging_ops.runtime_stdout import patch_stdout


def parse_args(argv: list[str]) -> argparse.Namespace:
    config_parent = argparse.ArgumentParser(add_help=False)
    # SUPPRESS for the same reason as the key flags below: the top-level parser registers
    # --config too, and a plain default here overwrote a --config given before the subcommand,
    # silently falling back to config.json instead of the file that was asked for.
    config_parent.add_argument("--config", default=argparse.SUPPRESS, help="Path to dbabrain config JSON. Defaults to config.backup_restore.json or config.json.")
    # inherited=True: these same flags are registered on the top-level parser below, and every
    # subcommand inherits this one. Without it, a --key-base64 given *before* the subcommand was
    # overwritten by this copy's default at subparse time and the run died with "No decryption
    # key provided" on a command line that was perfectly correct.
    add_key_argument(config_parent, inherited=True)

    parser = argparse.ArgumentParser(description="dbabrain backup restore automation.")
    parser.add_argument("--config", default=None, help="Path to dbabrain config JSON. Defaults to config.backup_restore.json or config.json.")
    add_key_argument(parser)
    subparsers = parser.add_subparsers(dest="command", required=True)

    # `copy-backup`, `delete-backup`, `restore-latest` and `import-certificate` ran an SMB entry
    # (source.backup_share), which chose its files by the names and times on the share; one restore route
    # since 2.2: a script entry, its chain read by LSN from the backup catalog.

    backup = subparsers.add_parser(
        "backup",
        parents=[config_parent],
        help="Run every configured backup job that is due (scans backup_restore.backups).",
    )
    backup.add_argument("--backup-id", help="Run jobs for only one configured backup entry.")
    backup.add_argument("--job", help="Run only this job name within the selected entries (e.g. database, archivelog).")
    backup.add_argument("--force", action="store_true", help="Run the selected jobs even if they are not due.")
    backup.add_argument("--dry-run", action="store_true", help="List the jobs that would run without executing them.")
    backup.add_argument(
        "--backup-type", choices=BACKUP_TYPES, default=None,
        help="Force the level for this run instead of letting the script derive it from the "
             "weekday: full | diff | log. One word for every engine - it is translated to that "
             "engine's own name (Oracle 0/1, PostgreSQL full/incr, SQL Server full/diff/log). "
             "The scheduled config passes nothing, so the script keeps deciding for itself.",
    )
    backup.add_argument(
        "--env", action="append", default=[], metavar="KEY=VALUE",
        help="Override one script env var for this run only, e.g. --env BACKUP_LEVEL=0 to take a "
             "level 0 baseline on a day the script would otherwise pick level 1. Repeatable.",
    )

    take_cert = subparsers.add_parser(
        "take-certificate",
        parents=[config_parent],
        help="Take a SQL Server entry's backup certificate pair into dbabrain's vault (encrypted, in the "
             "runtime store), once; with --delete-at-source, then delete it on the server. Run by hand.",
    )
    take_cert.add_argument("--backup-id", required=True, help="The SQL Server backup entry whose pair to take.")
    take_cert.add_argument("--apply", action="store_true",
                           help="Keep it in the vault and prove it. Without: read and report only.")
    take_cert.add_argument("--delete-at-source", action="store_true",
                           help="After the vault row is proven: delete the .cer, then the .pvk, one file per "
                                "command with the facts the vault holds, then the empty _cert folder.")
    subparsers.add_parser("certificates", parents=[config_parent],
                          help="List the backup certificates dbabrain's vault holds (no secret shown).")
    cert_files = subparsers.add_parser(
        "certificate-files", parents=[config_parent],
        help="Every verified vault row as a sealed file on THIS node (age, for dbabrain and the offline "
             "recovery key): a file there is proven, never rewritten; --apply writes a missing one.")
    cert_files.add_argument("--apply", action="store_true", help="Write the missing files. Without: report only.")
    vault_key = subparsers.add_parser(
        "vault-key", parents=[config_parent],
        help="Make a key for the vault's files: --recovery --out FILE (the private half to FILE, to keep "
             "off every dbabrain machine) or --dbabrain (dbabrain's own, into the secret store, once).")
    which_key = vault_key.add_mutually_exclusive_group(required=True)
    which_key.add_argument("--recovery", action="store_true", help="A recovery key.")
    which_key.add_argument("--dbabrain", action="store_true", help="dbabrain's own identity.")
    vault_key.add_argument("--out", help="With --recovery: the file the private half is written to (never overwritten).")

    prune = subparsers.add_parser(
        "prune-backups",
        parents=[config_parent],
        help="Delete the obsolete backup files of the configured entries (retention cleanup).",
    )
    prune.add_argument("--backup-id", help="Prune only one configured backup entry.")
    prune.add_argument("--job", help="Prune only this job name within the selected entries.")
    prune.add_argument(
        "--retention-seconds", type=int, default=None,
        help="Override the window for this run, in seconds. Default: whatever each job already "
             "declares in cleanup_retention, which is the same number its own script prunes with.",
    )
    prune.add_argument(
        "--retention-days", type=int, default=None,
        help="Deprecated spelling of --retention-seconds, in days.",
    )
    prune.add_argument(
        "--mode", choices=("age", "recovery_window"), default="age",
        help="age (default): a file older than the window is obsolete, full/diff/log alike. "
             "recovery_window: keep whatever is needed to restore to any point in the window.",
    )
    prune.add_argument(
        "--apply", action="store_true",
        help="Actually delete. Without it the command reports what is obsolete and removes "
             "nothing - the opposite default from `backup`, because reporting a backup that did "
             "not happen is a wasted run and reporting a deletion that did not happen is not.",
    )
    prune.add_argument(
        "--force", action="store_true",
        help="With --apply: also delete the obsolete files the catalog does NOT know (stray files), "
             "each by its own forced command - measured on the host, deleted, its bytes and sha256 "
             "recorded in the answer. Without it such a file is kept and named. By hand only.",
    )
    prune.add_argument(
        "--allow-mass-delete", action="store_true",
        help="Delete even when more than half of an entry's files would go in one run. "
             "Refused without it: a window cut by mistake or a folder rewritten by ransomware looks "
             "exactly like that.",
    )

    workflow = subparsers.add_parser(
        "workflow",
        parents=[config_parent],
        help="Run the due backup jobs, then the due restore entries (the scheduled entry point).",
    )
    workflow.add_argument("--backup-id", help="Limit the backup half to one configured backup entry.")
    workflow.add_argument("--job", help="Limit the backup half to this job name (e.g. database, archivelog).")
    workflow.add_argument("--restore-id", help="Limit the restore half to one configured restore entry.")
    workflow.add_argument("--force", action="store_true", help="Run the selected work even if it is not due.")
    workflow.add_argument("--dry-run", action="store_true", help="List what would run without executing it.")
    workflow.add_argument("--skip-backup", action="store_true", help="Run only the restore half.")
    workflow.add_argument("--skip-restore", action="store_true", help="Run only the backup half.")
    workflow.add_argument("--skip-offload", action="store_true",
                          help="Leave the repository copies (offload_enabled entries) for the next pass.")
    workflow.add_argument(
        "--backup-type", choices=BACKUP_TYPES, default=None,
        help="Force the backup level for the backup half of this run: full | diff | log.",
    )
    workflow.add_argument(
        "--env", action="append", default=[], metavar="KEY=VALUE",
        help="Override one backup script env var for this run only. Repeatable.",
    )

    subparsers.add_parser(
        "list-backups", parents=[config_parent],
        help="List configured backup IDs with their engine, level and schedule.",
    )

    # 0.34.0: is each catalogued backup file still on disk, and still the bytes the backup wrote?
    verify_files = subparsers.add_parser(
        "verify-backup-files", parents=[config_parent],
        help="Re-hash catalogued backup files on their own server and hold each to the checksum the "
             "catalog stored: sets on_disk and checksum_matches. Read-only on the servers.",
    )
    verify_files.add_argument("--backup-id", help="Only this backup entry's files.")
    verify_files.add_argument("--server-id", help="Only this server's files.")
    verify_files.add_argument("--limit", type=int, default=500,
                              help="At most this many files, the ones checked longest ago first (500).")
    verify_files.add_argument("--found-missing", action="store_true",
                              help="The files an earlier check found gone, and no others: one that is back is held to its "
                                   "checksum, one its retention took is marked pruned.")

    # 0.34.0: the repository copy on its own - what the workflow runs after its restores.
    offload = subparsers.add_parser(
        "offload", parents=[config_parent],
        help="Copy every catalogued file of the entries with offload_enabled to their repository, prove "
             "each copy there by checksum and size, and - with offload_delete_source - release the "
             "source of a verified copy (never the newest chain).",
    )
    offload.add_argument("--backup-id", help="Only this backup entry.")
    offload.add_argument("--dry-run", action="store_true", help="Say what each entry would copy and release.")
    # No default of its own (0.38.0): a stated 100 replaced every entry's `offload_files_per_pass`
    # on each run started by hand, so the same entry took 5 files from the scheduler and 100 from a
    # terminal.
    offload.add_argument("--limit", type=_files_per_run, default=None,
                         help="At most this many files per entry, for this run only "
                              "(default: each entry's offload_files_per_pass).")

    # 0.34.0: the backups taken before the catalog, hashed where they lie and recorded as
    # `baseline=backfill` - so a restore's gate has a checksum to hold each one to.
    chain = subparsers.add_parser(
        "catalog-verify-chain", parents=[config_parent],
        help="Recompute the backup catalog's hash chain: a row edited after it was written breaks "
             "it, and the first broken row of each entry is named. Exit 1 when one is.")
    chain.add_argument("--backup-id", default="", help="Only this entry.")
    # 2.1: a catalogued file's type corrected through dbabrain, with who and why - the two first Oracle
    # 8i dumps were retyped FULL -> EXP_DUMP by a scratch script that wrote the live store.
    correct = subparsers.add_parser(
        "catalog-correct", parents=[config_parent],
        help="Correct one catalogued file's type, recorded with who and why; the row hash chain still holds "
             "(see --help). A dry run unless the request says apply.")
    correct.add_argument(
        "request", nargs="?",
        help="A JSON object, @path/to/file.json, or - to read stdin. Omit for the full help.")
    # 2.5.0: a run row's record corrected through dbabrain where the store proves it - a restore run that said
    # error after it worked, a backup run that ended before it started.
    correct_run = subparsers.add_parser(
        "catalog-correct-run", parents=[config_parent],
        help="Correct one run row's column (backup_runs.ended_at, restore_runs.phase) where the store proves the new "
             "value, recorded with the proof, who and why (see --help). A dry run unless the request says apply.")
    correct_run.add_argument(
        "request", nargs="?",
        help="A JSON object, @path/to/file.json, or - to read stdin. Omit for the full help.")
    # 2.4: the rows written before the catalog signed, signed once per node on the admin's word.
    sign_existing = subparsers.add_parser(
        "catalog-sign-existing", parents=[config_parent],
        help="Sign the backup catalog's rows written before it signed, once per node; a broken row is refused and "
             "named (see --help). A dry run unless the request says apply.")
    sign_existing.add_argument(
        "request", nargs="?",
        help="A JSON object, @path/to/file.json, or - to read stdin. Omit for the full help.")
    candidates = subparsers.add_parser(
        "restore-candidates", parents=[config_parent],
        help="Each backup chain of an entry, newest first: verified or not, and whether it ended before "
             "the first sign of an attack - the clean points to restore from.")
    candidates.add_argument("--backup-id", required=True, help="The backup entry.")
    backfill = subparsers.add_parser(
        "catalog-backfill", parents=[config_parent],
        help="Hash the backup files of one entry that the catalog does not hold yet (taken before "
             "0.34.0), on their own server, and record them as baseline=backfill. A dry run unless --apply.",
    )
    backfill.add_argument("--backup-id", required=True, help="The backup entry whose folder is read.")
    backfill.add_argument("--apply", action="store_true", help="Write the rows; without it, only say what would be written.")
    backfill.add_argument("--max-files", type=int, default=5000,
                          help="At most this many files per folder (5000); more is answered as truncated.")
    # 2.1.0: the chain coordinates of the files catalogued before them - SQL Server's LSNs from msdb, Oracle's SCNs
    # from V$BACKUP_*, a WAL segment's from its name - so the restore page reads their chains by them.
    coordinates = subparsers.add_parser(
        "catalog-chain-coordinates", parents=[config_parent],
        help="Fill the chain coordinates (LSN / WAL position / SCN) of an entry's catalogued files that have none, "
             "read from the source - msdb for SQL Server, V$BACKUP_* for Oracle, the WAL name for PostgreSQL - and, "
             "on SQL Server, a start or end the row was written without, from msdb in UTC, each a recorded "
             "correction. A dry run unless --apply; a coordinate or moment already known is never "
             "rewritten.")
    coordinates.add_argument("--backup-id", required=True, help="The backup entry whose files are read.")
    coordinates.add_argument("--apply", action="store_true",
                             help="Write the coordinates; without it, only say how many would be written.")
    coordinates.add_argument("--max-files", type=int, default=None,
                             help="At most this many files, oldest first; `left` answers how many it left out. Not "
                                  "given: every file of the entry.")

    # 0.34.0: stop a running backup the right way round - its process tree on the host, then its sessions.
    # Killing the session alone let the script back up the next database (a production SQL Server).
    backup_stop = subparsers.add_parser(
        "backup-stop", parents=[config_parent],
        help="Stop the running run(s) of one backup entry: its script's process tree on the host first, "
             "then (SQL Server) every session the run opened; the run is recorded as stopped by the operator.",
    )
    backup_stop.add_argument("--backup-id", required=True, help="The backup entry whose running run is stopped.")

    # Its twin: a restore ended from outside left its run and its catalog row in flight, and its claim refused the
    # next one of the entry.
    restore_stop = subparsers.add_parser(
        "restore-stop", parents=[config_parent],
        help="Stop the running run(s) of one restore entry, on the host they run on: the restore's process and all it "
             "started there, then its run and its catalog row are closed as stopped by the operator. What a step had "
             "started on the target is named, not ended.",
    )
    restore_stop.add_argument("--restore-id", required=True,
                              help="The restore whose running run is stopped; its entry may be gone from the "
                                   "configuration.")

    # The JSON-request contract, the same one `instance-add` takes: one object, inline, @file or
    # `-`. Never flags for the payload - a backup entry is a nested object with an array of jobs
    # inside it, and flattening that into flags is how `--job-1-cleanup-retention` gets invented.
    backup_add = subparsers.add_parser(
        "backup-add", parents=[config_parent],
        help="Register one backup entry from a JSON request object (see --help).",
    )
    backup_add.add_argument(
        "request", nargs="?",
        help="A JSON object, @path/to/file.json, or - to read stdin. Omit for the full help.")

    restore_add = subparsers.add_parser(
        "restore-add", parents=[config_parent],
        help="Register one restore entry from a JSON request object (see --help).",
    )
    restore_add.add_argument(
        "request", nargs="?",
        help="A JSON object, @path/to/file.json, or - to read stdin. Omit for the full help.")

    entry_active = subparsers.add_parser(
        "entry-active", parents=[config_parent],
        help="Switch backup and restore entries on or off - their active flag only (see --help).",
    )
    entry_active.add_argument(
        "request", nargs="?",
        help="A JSON object, @path/to/file.json, or - to read stdin. Omit for the full help.")

    restore_workflow = subparsers.add_parser(
        "restore-workflow",
        parents=[config_parent],
        help="Restore one entry by its restore_id, as the schedule runs it (`workflow` runs every due entry).",
    )
    restore_workflow.add_argument(
        "restore_id_pos", nargs="?", default=None, metavar="RESTORE_ID",
        help="Optional positional restore_id — equivalent to --restore-id RESTORE_ID.",
    )
    restore_workflow.add_argument("--restore-id", help="The restore entry to run. Example: python -m dbabrain.backup_restore.cli restore-workflow --config data/restore_config.json --restore-id ACME_APPDB_TO_DRILL")
    restore_workflow.add_argument(
        "--dry-run", action="store_true",
        help="The plan, read only: the chain it would copy, whether it fits on the target, where each database "
             "lands and what would refuse it. Nothing is copied, restored or deleted.")
    restore_workflow.add_argument("--force", action="store_true",
                                  help="Accepted for older callers: an entry named by id always runs, active or not.")
    restore_workflow.add_argument(
        "--point-in-time",
        default=None,
        help="Restore to a specific point in time (PITR). Format: 'YYYY-MM-DD HH:MM:SS +HH:MM'. "
             "The offset is required (+00:00 is UTC); the moment is turned into UTC. Requires log backups. "
             "If omitted, restores to the latest available state.",
    )
    restore_workflow.add_argument(
        "--copy-only", action="store_true",
        help="Copy from the entry's server_id to its target and prove every file by checksum, then "
             "stop: nothing is restored. An entry whose action is copy_only always runs this way.")
    restore_workflow.add_argument(
        "--confirm-target", default="", metavar="SERVER_ID",
        help="The target's server_id, said by you: asked the first time an entry with overwrite_existing: true "
             "restores onto its target. The schedule is never asked.")
    # `restore-full`, `restore-diff` and `restore-log` were hidden commands here until 0.24.0 - one
    # step of a configured restore, the job `common.cli restore-full/-diff/-log` does (rules R43).
    # The diff and log ones were handed no file and only ever skipped.

    by_id = subparsers.add_parser(
        "restore-by-id", parents=[config_parent],
        help="Restore one configured entry through the dbabrain.common primitives (JSON request).")
    by_id.add_argument("request", help="JSON object: {\"restore_id\": ..., \"point_in_time\": ..., \"dry_run\": ..., "
                                      "\"confirm_target\": ...} - the last is the target's server_id, asked the first "
                                      "time an entry with overwrite_existing: true restores there.")

    bundle = subparsers.add_parser(
        "export-instance-bundle", parents=[config_parent],
        help="Export one backup entry's instance metadata bundle (logins, jobs ...) on THIS node - "
             "read-only on the source - and carry it, sealed, to the entry's "
             "server_metadata.repository_path, so a restore can replay it without waiting for the "
             "next FULL. Runs whether or not the entry is active on this node; its server_metadata "
             "must be on.")
    bundle.add_argument("--backup-id", required=True)
    bundle.add_argument("--no-carry", action="store_true",
                        help="Keep the bundle on this node only. Without it a bundle whose entry states "
                             "server_metadata.repository_path is sealed and carried there, as a FULL carries it.")

    # `verify-restore` was here until 0.24.0 - its own CHECKDB through run-sqlcmd, the job
    # `common.cli verify-restore` does on every engine (rules R43, the operator's choice). The
    # restore workflow's last phase asks common's; a person does the same, with the login stated.
    subparsers.add_parser(
        "list-restores",
        parents=[config_parent],
        help="List configured restore IDs with their source and target IPs (reads restore_config.json; no secrets needed).",
    )
    subparsers.add_parser(
        "check-entries",
        parents=[config_parent],
        help="Load every backup and restore entry the way the scheduled passes do and answer, as JSON, which are "
             "kept out and why (output_check_entries). Exit 1 when an active one is kept out - what `control "
             "deploy --type config` asks before it pushes restore_config.json.",
    )
    return parser.parse_args(argv)


def check_entries(config_path: str | Path | None) -> dict[str, Any]:
    """Which backup and restore entries the scheduled passes would keep out, as ``output_check_entries``.

    Both loaders, non-strict - exactly what a pass reads. ``ok`` is false when an active entry is kept out:
    a push of such a file stops that entry on the worker, and before 2.2 one such push (an RMAN entry
    stating offload_delete_source true) stopped every backup for 18 minutes."""
    backups = load_backup_jobs(config_path)
    restores = load_script_restores(config_path)
    refused_backups = list(getattr(backups, "refused", None) or [])
    refused_restores = list(getattr(restores, "refused", None) or [])
    return {
        "ok": not any(item["active"] for item in [*refused_backups, *refused_restores]),
        "backups_loaded": len({job.backup_id for job in backups}),
        "restores_loaded": len(restores),
        "refused_backups": refused_backups,
        "refused_restores": refused_restores,
    }


def _format_restore_list(script_jobs: list | None = None, retired: dict[str, dict] | None = None) -> str:
    """Human/Telegram-friendly listing of the restore_ids that can actually be run.

    Every entry that runs is a script entry since 2.2. An SMB entry still in the file is listed after them,
    by name, with how to restate it: it is not run, and this is where an operator looks first.
    """
    scripts, hidden_scripts = active_only(script_jobs or [])
    # Entries the loader could not read (`ScriptRestores.refused`, active ones too since 2.2): they stop
    # nothing else, and they are said here, each with what it lacks.
    refused = sorted(getattr(script_jobs, "refused", None) or [], key=lambda item: item["restore_id"])
    incomplete = ([f"Kept out - their configuration cannot be read ({len(refused)}), not run until fixed:"]
                  + [f"- {item['restore_id']}{'' if item['active'] else ' (inactive)'}: {item['reason']}"
                     for item in refused]) if refused else []
    smb = ([f"Not run - SMB entries ({len(retired)}), the route retired in 2.2:"]
           + [f"- {item['why']}" for _restore_id, item in sorted(retired.items())]) if retired else []
    tail = ([""] + incomplete if incomplete else []) + ([""] + smb if smb else [])
    if not scripts:
        note = hidden_note(hidden_scripts, noun="entry")
        return "\n".join(["No active restore entries in restore_config.json."] + ([note] if note else []) + tail)

    lines = [f"Restore IDs ({len(scripts)}):"]
    for job in scripts:
        lines.append(f"- {job.restore_id}")
        lines.append(f"    {job.db_type} script restore on {job.server_id}")
        lines.append(f"    target: {job.target_container or '?'}")
    note = hidden_note(hidden_scripts, noun="entry")
    if note:
        lines.extend(["", note])
    lines.extend(tail)
    return "\n".join(lines)


def _registration_command(args) -> int:
    """``backup-add`` / ``restore-add`` — the CLI face of :mod:`dbabrain.backup_restore.registration`.

    Both take one JSON object, the way every command in the ``instance-add`` family does, and both
    answer with the shared response envelope so a shell caller and the bot read the same shape.
    The passphrase is already in the environment: ``main`` calls ``set_key_env`` before this runs,
    so ``--key-base64`` given before *or* after the subcommand has the same effect.
    """
    from dbabrain.backup_restore import registration
    from dbabrain.lib import response
    from dbabrain.lib.json_io import read_json_request

    add, usage = ((registration.add_backup, registration.BACKUP_ADD_USAGE)
                  if args.command == "backup-add"
                  else (registration.add_restore, registration.RESTORE_ADD_USAGE))
    source = getattr(args, "request", None)
    if not source:
        sys.stdout.write(usage)
        return 2
    try:
        request = read_json_request(source)
    except ValueError as exc:
        return _emit(response.fail(args.command, str(exc)))
    try:
        outcome = add(request, key=resolve_store_key() or None)
    except registration.RegistrationError as exc:
        return _emit(response.fail(args.command, str(exc)))
    name = outcome.get("backup_id") or outcome.get("restore_id")
    verb = "replaced" if outcome["replaced"] else "registered"
    return _emit(response.ok(
        args.command,
        message=f"{verb} {name} - wrote {', '.join(outcome['files_written'])}",
        data=outcome))


def _catalog_correct_command(args, app_config) -> int:
    """``catalog-correct`` - :mod:`dbabrain.backup_restore.catalog_correct` behind the JSON-request contract."""
    from dbabrain.backup_restore import catalog_correct
    from dbabrain.db.backup_catalog import BackupCatalogStore
    from dbabrain.lib import response
    from dbabrain.lib.json_io import read_json_request
    from dbabrain.lib.version import __version__

    source = getattr(args, "request", None)
    if not source:
        sys.stdout.write(catalog_correct.USAGE)
        return 2
    try:
        request = read_json_request(source)
    except ValueError as exc:
        return _emit(response.fail(args.command, str(exc)))
    if catalog_correct.refused(request):
        # Refused before the store is opened: a wrong request never reaches the catalog.
        return _emit(catalog_correct.run(request, None, command=args.command, app_version=__version__))
    return _emit(catalog_correct.run(request, BackupCatalogStore.from_config(app_config), command=args.command,
                                     app_version=__version__))


def _catalog_for_the_door(args) -> Any:
    """The backup catalog the node's config names, initialized - None when it cannot be opened: the door then leaves
    the command to report its own catalog's state, as every command did before."""
    try:
        from dbabrain.db.backup_catalog import BackupCatalogStore

        catalog = BackupCatalogStore.from_config(load_config(resolve_config_path("backup_restore",
                                                                                 getattr(args, "config", None))))
        catalog.initialize()
        return catalog
    except Exception:  # noqa: BLE001 - see the docstring
        return None


def _catalog_sign_existing_command(args, app_config) -> int:
    """``catalog-sign-existing`` - :mod:`dbabrain.backup_restore.catalog_sign_existing` behind the JSON-request
    contract."""
    from dbabrain.backup_restore import catalog_sign_existing
    from dbabrain.db.backup_catalog import BackupCatalogStore
    from dbabrain.lib import response
    from dbabrain.lib.json_io import read_json_request
    from dbabrain.lib.version import __version__

    source = getattr(args, "request", None)
    if not source:
        sys.stdout.write(catalog_sign_existing.USAGE)
        return 2
    try:
        request = read_json_request(source)
    except ValueError as exc:
        return _emit(response.fail(args.command, str(exc)))
    if catalog_sign_existing.refused(request):
        # Refused before the store is opened: a wrong request never reaches the catalog.
        return _emit(catalog_sign_existing.run(request, None, app_version=__version__))
    return _emit(catalog_sign_existing.run(request, BackupCatalogStore.from_config(app_config),
                                           app_version=__version__))


def _catalog_correct_run_command(args, app_config) -> int:
    """``catalog-correct-run`` - :mod:`dbabrain.backup_restore.catalog_correct_run` behind the JSON-request
    contract."""
    from dbabrain.backup_restore import catalog_correct_run
    from dbabrain.db.backup_catalog import BackupCatalogStore
    from dbabrain.lib import response
    from dbabrain.lib.json_io import read_json_request
    from dbabrain.lib.version import __version__

    source = getattr(args, "request", None)
    if not source:
        sys.stdout.write(catalog_correct_run.USAGE)
        return 2
    try:
        request = read_json_request(source)
    except ValueError as exc:
        return _emit(response.fail(args.command, str(exc)))
    if catalog_correct_run.refused(request):
        # Refused before the store is opened: a wrong request never reaches the catalog.
        return _emit(catalog_correct_run.run(request, None, command=args.command, app_version=__version__))
    return _emit(catalog_correct_run.run(request, BackupCatalogStore.from_config(app_config), command=args.command,
                                         app_version=__version__))


def _entry_active_command(args) -> int:
    """``entry-active`` — the CLI face of :func:`registration.set_entries_active`, in the same
    JSON-request contract and response envelope as ``backup-add`` / ``restore-add``."""
    from dbabrain.backup_restore import registration
    from dbabrain.lib import response
    from dbabrain.lib.json_io import read_json_request

    source = getattr(args, "request", None)
    if not source:
        sys.stdout.write(registration.ENTRY_ACTIVE_USAGE)
        return 2
    try:
        request = read_json_request(source)
    except ValueError as exc:
        return _emit(response.fail(args.command, str(exc)))
    try:
        outcome = registration.set_entries_active(request)
    except registration.RegistrationError as exc:
        return _emit(response.fail(args.command, str(exc)))
    changed = [item.get("backup_id") or item.get("restore_id") for item in outcome["items"] if item["changed"]]
    state = "on" if outcome["active"] else "off"
    return _emit(response.ok(
        args.command,
        message=(f"switched {state}: {', '.join(changed)} - wrote {', '.join(outcome['files_written'])}"
                 if changed else f"already {state}: nothing changed"),
        data=outcome))


def _vault_files_command(args, app_config) -> int:
    """``certificate-files`` and ``vault-key`` (0.37.0) - one JSON answer each."""
    from dbabrain.backup_restore import certificate_files
    from dbabrain.lib.secret_text import resolve_cli_key, resolve_key

    key, key_base64 = getattr(args, "key", None), getattr(args, "key_base64", None)
    try:
        if args.command == "vault-key" and args.recovery:
            if not args.out:
                raise ValueError("--recovery needs --out FILE: where the private half is written.")
            from dbabrain.db.store import utc_now_text

            answer = certificate_files.new_recovery_key(args.out, created_at=utc_now_text())
        else:
            secrets = _load_secrets(data_dir=None, key=key, key_base64=key_base64)
            if args.command == "vault-key":
                answer = certificate_files.new_dbabrain_identity(app_config, secrets=secrets)
            else:
                passphrase = resolve_cli_key(key, key_base64) or resolve_key()
                answer = certificate_files.seal_all(app_config, passphrase=passphrase, secrets=secrets,
                                                    apply=bool(args.apply))
    except Exception as exc:  # noqa: BLE001 - one answer, said
        sys.stdout.write(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"},
                                    ensure_ascii=False, indent=2) + "\n")
        return 1
    sys.stdout.write(json.dumps({"ok": True, **answer}, ensure_ascii=False, indent=2, default=str) + "\n")
    return 0 if answer.get("ok", True) else 1


def _files_per_run(text: str) -> int:
    """``offload --limit``, read by argparse: 1 or more. Zero or less is refused at the command
    line, not read as "no limit" - a pass of zero files would end ``done`` having copied nothing."""
    try:
        limit = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"a number of files, got {text!r}") from None
    if limit < 1:
        raise argparse.ArgumentTypeError(
            f"1 or more, got {limit}; leave --limit out for each entry's offload_files_per_pass")
    return limit


def _request_is_dry_run(request_text: str) -> bool:
    """Whether a ``restore-by-id`` request asks for a dry run - read before the run is announced.
    A request that does not parse is not a dry run: the run fails on it and says so."""
    try:
        request = json.loads(request_text)
    except (TypeError, ValueError):
        return False
    return isinstance(request, dict) and bool(request.get("dry_run"))


def _first_overwrite_refusal(app_config: Any, job: Any, *, typed: Any, copy_only: bool, dry_run: bool) -> str:
    """Why a restore by hand of this entry does not start, or "": the first one that may replace what its
    target holds states that target's server_id. A catalog that does not open has shown no earlier run - the question
    is asked, and the restore itself refuses without its catalog."""
    from dbabrain.lib.integrity import ACTION_COPY_ONLY
    from dbabrain.lib.restore import first_overwrite

    target = str(getattr(job, "target_server_id", "") or getattr(job, "server_id", ""))
    may_replace = bool(getattr(job, "overwrite_existing", False))
    copies = copy_only or getattr(job, "action", "") == ACTION_COPY_ONLY
    before = False
    if may_replace and not copies and not dry_run:
        catalog = _open_catalog(app_config, None)
        before = catalog is not None and catalog.has_restored(str(job.restore_id), target)
    return first_overwrite.refusal(
        restore_id=str(job.restore_id), target_server_id=target, typed=str(typed or ""),
        asked=first_overwrite.is_asked(overwrite_existing=may_replace, copy_only=copies, dry_run=dry_run,
                                       restored_before=before))


def _emit(result: dict) -> int:
    """The response envelope on stdout, the way ``restore-by-id`` already writes it here."""
    from dbabrain.lib import response

    sys.stdout.write(json.dumps(result, ensure_ascii=False, default=str) + chr(10))
    return response.exit_code(result)


def _retention_text(job: Any) -> str:
    """The job's windows, and how far back point-in-time reaches - the number an operator
    means by "retention", printed rather than inferred."""
    from dbabrain.lib import cleanup_retention

    retention = getattr(job, "retention", None)
    if retention is None or retention.uniform:
        return cleanup_retention.describe(int(job.cleanup_retention))
    windows = ", ".join(f"{kind} {cleanup_retention.describe_window(window)}"
                        for kind, window in retention.windows.items())
    reach = cleanup_retention.point_in_time_reach(retention, engine=str(job.db_type or ""))
    return (f"{windows}, default {cleanup_retention.describe_window(retention.default)}"
            f" | point-in-time reach {cleanup_retention.describe_window(reach)}")


def _format_backup_list(jobs: list) -> str:
    """Human/Telegram-friendly listing of backup_id + engine + level + schedule.

    What an operator needs before typing `spbot_backup <id>`: which ids exist, what each one
    backs up, and whether its level is fixed or derived - because `--backup-type` only makes
    sense for the derived ones.
    """
    active, hidden = active_only(jobs)
    # The entries the loader kept out (2.2): said first, with why - they back up nothing.
    refused = [f"- {item['backup_id']}{'' if item['active'] else ' (inactive)'}: {item['reason']}"
               for item in getattr(jobs, "refused", [])]
    refused = [f"Kept out - their configuration cannot be read ({len(refused)}):", *refused, ""] if refused else []
    if not active:
        note = hidden_note(hidden, noun="backup")
        return "\n".join(refused) + "No active backup entries in restore_config.json." + (f"\n{note}" if note else "")
    lines = [*refused, f"Backup IDs ({len(active)}):"]
    for job in sorted(active, key=lambda j: j.backup_id):
        window = job.time_window
        if window.from_hour is not None:
            when = f"{window.from_hour:02d}-{window.to_hour:02d}h"
        elif window.repeat_interval:
            when = f"every {window.repeat_interval // 60}m"
        else:
            when = "run-once"
        # The days, when the entry names them. Since 0.21.0 "the weekly full" is
        # `time_window.weekdays` rather than a literal inside the engine script, and an entry that
        # runs one day in seven listed as "every 1200m" reads as a job that runs every 20 hours.
        # `[]` is a real configuration meaning never, so it is printed, not skipped.
        if window.weekdays is not None:
            when = f"{when} on {weekdays_text(window.weekdays)}"
        # A log/archive job has no full-vs-diff choice, so naming a derived level there would
        # invite --backup-type on a job that cannot take one. The names are lib's: the assistant's
        # runbook (lib.backup_runbook) withholds the same flag from the same jobs.
        if job.job in LOG_STREAM_JOBS:
            level = f"{job.job} (no full/diff level)"
        else:
            # No BACKUP_LEVEL is a level the SCRIPT picks, and it no longer picks it by the day:
            # it takes the incremental/diff, and promotes to a baseline when there is nothing it
            # can chain onto. Saying "auto (Sun=full, else diff)" here outlived the rule it
            # described by a whole version, and it was the only place an operator could read it.
            level = job.env.get("BACKUP_LEVEL") or "unset (script default: diff/incr)"
        encrypted = "  [encrypted]" if job.env_secrets.get("BACKUP_ENCRYPTION_PASSWORD") else ""
        lines.append(f"- {job.backup_id}{encrypted}")
        lines.append(f"    {job.db_type} {job.server_id}")
        lines.append(f"    level: {level} | schedule: {when}")
        if getattr(job, "cleanup_retention", None) is not None:
            lines.append(f"    retention: {_retention_text(job)}")
    # A PostgreSQL incremental chains onto the newest backup in BACKUP_DIR/base/, so the baseline
    # has to be a job of the SAME entry - that is what makes them share one backup_dir. Split across
    # two entries, a mismatched directory is not an error: `latest` comes back empty, the script
    # takes a FULL baseline instead, reports success, and does so for ever. Nothing else would say
    # so, which is why it is said here, in the listing an operator reads before running one.
    # Grouped by backup_id, because `active` is already flattened one element per JOB - the first
    # draft of this read each element as an entry and so reported every incremental in the estate.
    by_entry: dict[str, set[str]] = {}
    engines: dict[str, str] = {}
    for one in active:
        by_entry.setdefault(one.backup_id, set()).add(str(getattr(one, "job", "")).lower())
        engines[one.backup_id] = str(getattr(one, "db_type", "")).lower()
    for backup_id in sorted(by_entry):
        if engines.get(backup_id) != "postgresql":
            continue
        levels = by_entry[backup_id]
        if "database" in levels and "database_full" not in levels:
            lines.append(f"    ! {backup_id}: an incremental with no database_full job beside "
                         "it. A PostgreSQL incremental chains onto the newest backup in this "
                         "entry's own backup_dir, so a baseline in another entry is not one it can "
                         "reach - every run will take a FULL instead, and report success.")
    lines.append("")
    lines.append("Run one:  /spbot_backup <backup_id> <full|diff|log|->")
    lines.append("Use - to let the schedule's own rule pick the level.")
    note = hidden_note(hidden, noun="backup")
    if note:
        lines.append(note)
    return "\n".join(lines)


def _parse_env_overrides(values: list[str] | None) -> dict[str, str]:
    """Parse repeated ``--env KEY=VALUE`` into a dict."""
    overrides: dict[str, str] = {}
    for item in values or []:
        name, sep, value = str(item).partition("=")
        if not sep or not name.strip():
            raise ValueError(f"--env expects KEY=VALUE, got: {item!r}")
        overrides[name.strip()] = value
    return overrides


def _retention_override(seconds: int | None, hours: int | None) -> int | None:
    """One run's retention override, in seconds, from either spelling.

    ``None`` means "use what the entry states", which is now always something: `cleanup_retention`
    is mandatory on every restore entry and every backup job. The hours form is the old flag kept
    working; it is multiplied here, in the open, rather than the configured seconds being divided
    down somewhere inside the workflow - the division was `max(1, seconds // 3600)` and it turned
    every retention under an hour into one hour without a word.
    """
    if seconds is not None:
        return int(seconds)
    if hours is not None:
        return int(hours) * 3600
    return None


def _run_script_restore_on_demand(args, app_config, config_path: str, restore_id: str, log_scope: str) -> int:
    """``restore-workflow --restore-id <script-driven entry>``: one run, forced, active or not."""
    from dbabrain.backup_restore.workflow import run_scheduled_restores

    logger = setup_app_logger(app_config, app_name=log_scope, log_scope=log_scope,
                              enable_telegram_alerts=False, enable_console=False)
    log_function_call(logger, function_name="backup_restore.restore-workflow")
    summary = run_scheduled_restores(
        app_config=app_config, config_path=config_path, logger=logger, restore_id=restore_id,
        force=True, on_demand=True, key=getattr(args, "key", None),
        key_base64=getattr(args, "key_base64", None),
        point_in_time=str(getattr(args, "point_in_time", "") or ""),
        copy_only=bool(getattr(args, "copy_only", False)),
        # It was not passed: `--dry-run` on a script-driven entry ran the restore for real - stopped
        # that day only because the target's cmd_access was not enabled yet.
        dry_run=bool(getattr(args, "dry_run", False)))
    if getattr(args, "dry_run", False):
        # One sentence for the chat that asked (/spbot_restore_plan, 0.39.0): its reply reads `said`.
        summary["said"] = "; ".join(str(item.get("said") or "") for item in summary.get("restores") or []
                                    if item.get("said")) or f"{restore_id}: no script restore entry ran a dry run"
    sys.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2, default=str) + "\n")
    if getattr(args, "dry_run", False):
        return 0
    if summary.get("failed") or not summary.get("succeeded"):
        return 1
    # The line /spbot_restore's success_output_contains looks for, as the SQL Server path prints.
    sys.stdout.write(f"restore-workflow completed status=SUCCESS restore_id={restore_id}\n")
    return 0


def _carry_instance_bundle(config_path: str, job: Any, *, bundle_dir: Path, key: str | None,
                           key_base64: str | None) -> dict[str, Any] | None:
    """The exported bundle sealed and pushed to ``repository_path`` on the entry's repository - the call step 5
    of a FULL makes (``workflow._carry_bundle``). ``None`` when the entry states no repository_path."""
    from dbabrain.backup_restore import instance_bundle_store
    from dbabrain.backup_restore import offload as O
    from dbabrain.lib.secret_text import resolve_cli_key, resolve_key

    where = str(getattr(job.server_metadata, "repository_path", "") or "").strip()
    if not where:
        return None
    entries = [entry for entry in O.entries_to_offload(config_path) if entry.backup_id == job.backup_id]
    if not entries:
        return {"error": f"{job.backup_id} offloads nowhere - its repository_path has no repository to be on",
                "path": where}
    entry = entries[0]
    try:
        hosts, secrets = O.open_hosts(entry, data_dir=None, key=key, key_base64=key_base64)
        carried = instance_bundle_store.carry_to_repository(
            entry, bundle_dir=bundle_dir, repository_path=where, repository_host=hosts.repository_host,
            app_config=load_config(config_path), secrets=secrets,
            passphrase=resolve_cli_key(key, key_base64) or resolve_key() or "")
    except Exception as exc:  # noqa: BLE001 - said in the answer, the export stands
        return {"error": f"{type(exc).__name__}: {exc}"[:400], "path": where, "repository": entry.offload.server_id}
    return {**carried, "repository": entry.offload.server_id}


def _default_log_scope(command: str) -> str:
    """Long-running, separately scheduled commands get their own runtime log file."""
    if command == "restore-workflow":
        return "restore_workflow"
    if command in ("backup", "workflow", "offload"):
        return "backup"
    return "backup_restore"


def _export_instance_bundle(config_path: str, backup_id: str, *, key: str | None = None,
                            key_base64: str | None = None, carry: bool = True) -> int:
    """The bundle a restore on this node replays, exported here.

    It is written by the node that runs the source's backup, beside that backup - so a node that
    restores a source whose backup another node runs never has one, and the restore replays no
    login. Two scripts did this by hand; this is that call, for any backup entry, active here or
    not. Read-only on the source.

    Carried to the repository too when the entry states ``server_metadata.repository_path`` (1.5.0)
    - sealed for the server's repository key, as step 5 of its FULL carries it - so a restore from
    the repository need not wait for the next FULL. ``carry=False`` (``--no-carry``) keeps it on
    this node only.
    """
    import json as _json

    from dbabrain.backup_restore.server_metadata import export_for_backup, instance_bundle_dir
    from dbabrain.lib import response as _response

    jobs = [job for job in load_backup_jobs(config_path) if job.backup_id == backup_id]
    if not jobs:
        result = _response.fail("export-instance-bundle", f"no backup entry {backup_id!r}.",
                                kind="request")
    elif not jobs[0].server_metadata.enabled:
        result = _response.fail(
            "export-instance-bundle",
            f"{backup_id} has server_metadata off - there is no bundle to export for it.",
            kind="not_configured")
    else:
        job = jobs[0]
        bundle_dir = instance_bundle_dir(job.server_id)
        exported = export_for_backup(job.server_metadata, server_id=job.server_id,
                                     bundle_dir=bundle_dir)
        ok = bool((exported or {}).get("ok", False))
        carried = (_carry_instance_bundle(config_path, job, bundle_dir=bundle_dir, key=key, key_base64=key_base64)
                   if ok and carry else None)
        where = (f"; carried to {carried['path']} on {carried['repository']}, sealed (age key #{carried['key_id']})"
                 if carried and not carried.get("error") else
                 f"; NOT carried to the repository - {carried['error']}" if carried else
                 "" if not carry else "; kept on this node - the entry states no server_metadata.repository_path")
        if carried and carried.get("error"):
            ok = False
        result = (_response.ok("export-instance-bundle",
                               message=f"{job.server_id}: bundle exported to {bundle_dir}{where}.",
                               data={"bundle_dir": str(bundle_dir), "export": exported, "carried": carried})
                  if ok else
                  _response.fail("export-instance-bundle",
                                 f"{job.server_id}: bundle exported to {bundle_dir}{where}",
                                 data={"bundle_dir": str(bundle_dir), "export": exported, "carried": carried})
                  if carried and carried.get("error") else
                  _response.fail("export-instance-bundle",
                                 f"{job.server_id}: export failed - "
                                 f"{(exported or {}).get('error') or 'see data.export'}",
                                 data={"bundle_dir": str(bundle_dir), "export": exported}))
    sys.stdout.write(_json.dumps(result, ensure_ascii=False, default=str) + chr(10))
    return _response.exit_code(result)


#: Commands that only read what is configured or recorded (1.5.0): not a run, so not held at the key's door -
#: `list-backups` on a node with no key printed "CRITICAL: no valid dbabrain key ... this asked-for run goes on"
#: before a list. The MCP tools that only read answer the same way.
READ_ONLY_COMMANDS = frozenset({"list-backups", "list-restores", "check-entries", "certificates", "restore-candidates",
                                "catalog-verify-chain"})


def main(argv: list[str]) -> int:
    line_by_line()
    args = parse_args(argv)
    set_key_env(getattr(args, "key", None), getattr(args, "key_base64", None))
    from dbabrain.lib import dbabrain_key
    # 1.5.0: `backup-add` / `restore-add` with no request print their full help ("Omit for the full help") - on a
    # node with no key a new install got the key's sentence instead of the fields. 2.3: `entry-active` too - it
    # says the same "Omit for the full help" and the gate answered its help with the certificate's sentence.
    asks_for_help = (args.command in {"backup-add", "restore-add", "entry-active", "catalog-sign-existing"}
                     and not getattr(args, "request", None))
    if args.command not in READ_ONLY_COMMANDS and not asks_for_help:
        # 2.3: the node's registration certificate decides, not the dbabrain key (db.node_certificate) - a restore
        # a person asks for included (1.0.0 to 2.2 let it go on, said CRITICAL).
        from dbabrain.db import node_certificate

        refused = dbabrain_key.said_at_the_door(
            node_certificate.gate_here("backup_restore"),
            app="backup_restore")
        if refused is not None:
            return refused
        # Every catalog fact a restore, prune or release acts on is signed with the node's data key - opened here,
        # right after the gate, so a node that cannot sign refuses before a file is written on any server.
        from dbabrain.db import data_signing

        try:
            data_signing.signer_here()
        except data_signing.NoDataKey as exc:
            print(f"backup_restore: {exc}", file=sys.stderr)
            return dbabrain_key.EXIT_NEEDS_KEY
        # And the rows written before it signed are signed once (phase 2.4) - else a restore refuses every one of them.
        # catalog-sign-existing is the command that does it; a catalog that does not open is left to say so itself.
        if args.command != "catalog-sign-existing":
            try:
                data_signing.require_signed(lambda: _catalog_for_the_door(args))
            except data_signing.NotSignedYet as exc:
                print(f"backup_restore: {exc}", file=sys.stderr)
                return dbabrain_key.EXIT_NEEDS_KEY
    logger = None
    app_config = None
    start_monotonic = time.monotonic()
    started_at = utc_now_text()
    # The restore ids this invocation is working on. Carried into every event (START, END and
    # the failure path) so no message about a run can be published without naming it — and so
    # a failure that happens before restore_configs resolve still says which ids it meant.
    _id_meta: dict[str, object] = {}
    # The id the operator typed, before anything resolves it: the refusal of an unknown id is the
    # message that most needs to name it, and it said `backup_id=<unknown>` for NO_SUCH_BACKUP.
    for _arg, _key in (("restore_id", "restore_id"), ("restore_id_pos", "restore_id"),
                       ("backup_id", "backup_id")):
        if getattr(args, _arg, None) and _key not in _id_meta:
            _id_meta[_key] = str(getattr(args, _arg))
    # Bound here, not where the entries are resolved: the failure path below reads it, and a
    # command that fails *before* resolving its entries (an unknown restore_id, a bad config)
    # would otherwise die with UnboundLocalError and hide the real error.
    _notify: NotifyConfig = BACKUP_RESTORE_NOTIFY_DEFAULTS
    try:
        # getattr, not args.config: the inherited parser leaves the attribute unset when the flag
        # was not given (see parse_args), which is what stops it clobbering the top-level value.
        resolved_config_path = str(resolve_config_path("backup_restore", getattr(args, "config", None)))
        # list-restores returns early — before patch_stdout — so the listing reaches
        # real stdout (captured by the Telegram cli_execute caller), needs no key,
        # and does not require a single resolved restore entry.
        if args.command == "restore-by-id":
            # The app reads the config and decrypts; dbabrain.common performs. This is the seam.
            import json as _json

            from dbabrain.lib import response as _response

            # This branch returns before the block that brackets every other subcommand, so it
            # used to emit nothing at all: a restore driven from here - by an operator or by a
            # Telegram command - was completely silent, while the same restore through the
            # scheduler reported four events. Whoever starts a run brackets it, so this one
            # brackets its own.
            _rbid_app_config = load_config(resolved_config_path)
            _rbid_request = _json.loads(args.request) or {}
            _rbid_id = str(_rbid_request.get("restore_id") or "")
            from dbabrain.backup_restore.restore_by_id import RestoreByIdError, moment_asked

            try:
                moment_asked(_rbid_request.get("point_in_time"), restore_id=_rbid_id)
            except RestoreByIdError as exc:   # refused before anything is claimed or said
                return _emit(_response.fail("restore-by-id", str(exc)))
            _rbid_meta = {"restore_id": _rbid_id}
            _rbid_started = utc_now_text()
            _rbid_notify = _restore_entry_notify(resolved_config_path, _rbid_id)

            def _rbid_event(phase: str, message: str, extra: dict[str, object] | None = None,
                            level: str = "logging", error_text: str | None = None) -> None:
                emit_backup_restore_event(
                    app_config=_rbid_app_config, command="restore-by-id", phase=phase,
                    level=level, message=message, started_at=_rbid_started,
                    error_text=error_text, metadata={**_rbid_meta, **(extra or {})},
                    notify=_rbid_notify,
                )

            # A dry run is bracketed like a run - whoever starts one reports it - but in its own
            # words (0.38.0): it used to say "started" and "finished: done" to the entry's group,
            # which reads as a database restored when nothing was touched.
            _rbid_dry = _request_is_dry_run(args.request)
            _rbid_noun = f"Restore {_rbid_id} dry run" if _rbid_dry else f"Restore {_rbid_id}"
            if _rbid_dry:
                _rbid_meta["dry_run"] = True
            # A restore by hand says the same steps as a scheduled one - its kind's rows, said by the workflow that
            # runs them (0.40.0); a dry run keeps its own two words - it touches nothing.
            from dbabrain.backup_restore.restore_script import load_script_restores as _load_scripts
            from dbabrain.backup_restore.workflow import _RestoreSay, run_restore_by_id

            _rbid_job = next((j for j in _load_scripts(resolved_config_path) if j.restore_id == _rbid_id), None)
            _rbid_say = None
            if _rbid_job is not None:   # by hand, so the first overwrite names its target - nothing claimed or said yet
                _rbid_refused = _first_overwrite_refusal(
                    _rbid_app_config, _rbid_job, typed=_rbid_request.get("confirm_target"),
                    copy_only=bool(_rbid_request.get("copy_only")), dry_run=_rbid_dry)
                if _rbid_refused:
                    return _emit(_response.fail("restore-by-id", _rbid_refused))
            # The run claim first (1.4.0): an entry already running refuses before anything is said or
            # touched; a dry run claims nothing, it only reads.
            _rbid_store, _rbid_log_id = None, None
            if _rbid_job is not None and not _rbid_dry:
                try:
                    _rbid_store, _rbid_log_id = _claim_restore_by_id(
                        _rbid_app_config, _rbid_job, config_path=resolved_config_path)
                except AlreadyRunning as exc:
                    refused = _response.fail("restore-by-id", str(exc))
                    sys.stdout.write(_json.dumps(refused, ensure_ascii=False, default=str) + chr(10))
                    return _response.exit_code(refused)
            if _rbid_job is not None and not _rbid_dry:
                # Its steps said as its rows run - step 1 by the run itself, once step 0 planned it.
                _rbid_say = _RestoreSay(app_config=_rbid_app_config, logger=None, notify=_rbid_notify,
                                        metadata=_rbid_meta, restore_id=_rbid_id, command="restore-by-id",
                                        target=str(_rbid_job.target_server_id or _rbid_job.server_id),
                                        source=str(_rbid_job.server_id))
            else:
                _rbid_event("START", f"{_rbid_noun} started." + (" Nothing will be restored." if _rbid_dry else ""))
            _rbid_clock = time.monotonic()
            try:
                payload = _json.loads(args.request)
                # A dry run is handed the catalog too, as the workflow's is: an entry restoring from the
                # repository plans from it (where each copy is, what it was proven as), and without it the
                # dry run refused what the real run then restored. It only reads there.
                data = run_restore_by_id(payload, key=getattr(args, "key", None),
                                         key_base64=getattr(args, "key_base64", None), say=_rbid_say,
                                         catalog=_open_catalog(_rbid_app_config, None),
                                         **({"job_run_id": _rbid_log_id} if _rbid_log_id is not None else {}))
                _close_restore_by_id(_rbid_store, _rbid_log_id, restore_id=_rbid_id, started=_rbid_clock,
                                     status="done")
                result = _response.ok("restore-by-id",
                                      message=(f"{data['restore_id']} dry run: the plan was read, nothing restored "
                                               f"({data['db_type']})." if _rbid_dry
                                               # A copy-only run restores nothing (one once answered "restored"):
                                               # it says what it did.
                                               else f"{data['restore_id']} copied, nothing restored "
                                               f"({data['db_type']})." if data.get("copy_only")
                                               else f"{data['restore_id']} restored ({data['db_type']})."),
                                      data=data)
                _rbid_warnings = [str(w) for w in (data.get("warnings") or [])]
                if _rbid_say is not None:
                    from dbabrain.backup_restore.workflow import restored_said

                    _rbid_say.finished(status="done", copy_only=bool(data.get("copy_only")),
                                       restored=restored_said(data), warnings=_rbid_warnings,
                                       seconds=int(time.monotonic() - _rbid_clock))
                else:
                    _rbid_event("END", (f"{_rbid_noun} finished: the plan was read, nothing restored." if _rbid_dry
                                        else f"{_rbid_noun} finished: done.")
                                + (f" With a warning - {'; '.join(_rbid_warnings)}" if _rbid_warnings else ""),
                                {"warnings": _rbid_warnings} if _rbid_warnings else None,
                                level="warning" if _rbid_warnings else "logging")
            except Exception as exc:  # noqa: BLE001 - reported as JSON, like the common commands.
                result = _response.fail("restore-by-id", str(exc))
                _close_restore_by_id(_rbid_store, _rbid_log_id, restore_id=_rbid_id, started=_rbid_clock,
                                     status="error", error=str(exc))
                if _rbid_say is not None:
                    _rbid_say.finished(status="error", error=str(exc)[-2000:],
                                       seconds=int(time.monotonic() - _rbid_clock))
                else:
                    _rbid_event("ERROR", f"{_rbid_noun} FAILED.", level="error",
                                error_text=str(exc)[-2000:])
            sys.stdout.write(_json.dumps(result, ensure_ascii=False, default=str) + chr(10))
            return _response.exit_code(result)

        if args.command in {"backup-add", "restore-add"}:
            return _registration_command(args)
        if args.command == "entry-active":
            return _entry_active_command(args)
        if args.command == "export-instance-bundle":
            return _export_instance_bundle(resolved_config_path, str(args.backup_id),
                                           key=getattr(args, "key", None),
                                           key_base64=getattr(args, "key_base64", None),
                                           carry=not bool(getattr(args, "no_carry", False)))
        if args.command == "list-backups":
            sys.stdout.write(_format_backup_list(load_backup_jobs(resolved_config_path)) + "\n")
            return 0
        if args.command == "check-entries":
            answer = check_entries(resolved_config_path)
            sys.stdout.write(json.dumps(answer, ensure_ascii=False) + "\n")
            return 0 if answer["ok"] else 1
        if args.command == "list-restores":
            sys.stdout.write(_format_restore_list(
                load_script_restores(resolved_config_path),
                retired_smb_entries(resolved_config_path),
            ) + "\n")
            return 0
        app_config = load_config(resolved_config_path)
        log_scope = os.getenv(LOG_SCOPE_ENV_VAR) or _default_log_scope(args.command)
        patch_stdout(app_config.log_dir / f"{log_scope}_runtime.log", app_name=log_scope, sanitizer=sanitize_text)
        # backup returns early: it is driven by backup_restore.backups, not by the restore
        # entries the rest of main() resolves, and it must run even with no restores configured.
        if args.command == "workflow":
            logger = setup_app_logger(app_config, app_name=log_scope, log_scope=log_scope,
                                      enable_telegram_alerts=False, enable_console=False)
            log_function_call(logger, function_name="backup_restore.workflow")
            summary = run_workflow(
                app_config=app_config,
                config_path=resolved_config_path,
                logger=logger,
                backup_id=getattr(args, "backup_id", None),
                job_name=getattr(args, "job", None),
                restore_id=getattr(args, "restore_id", None),
                key=getattr(args, "key", None),
                key_base64=getattr(args, "key_base64", None),
                dry_run=bool(getattr(args, "dry_run", False)),
                force=bool(getattr(args, "force", False)),
                env_overrides=_parse_env_overrides(getattr(args, "env", None)),
                backup_type=getattr(args, "backup_type", None),
                skip_backup=bool(getattr(args, "skip_backup", False)),
                skip_restore=bool(getattr(args, "skip_restore", False)),
                skip_offload=bool(getattr(args, "skip_offload", False)),
            )
            sys.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
            return 1 if summary.get("failed") else 0
        if args.command == "offload":
            logger = setup_app_logger(app_config, app_name=log_scope, log_scope=log_scope,
                                      enable_telegram_alerts=False, enable_console=False)
            summary = run_offloads(
                app_config=app_config, config_path=resolved_config_path, logger=logger,
                backup_id=getattr(args, "backup_id", None), dry_run=bool(args.dry_run),
                limit=args.limit, key=getattr(args, "key", None),
                key_base64=getattr(args, "key_base64", None))
            sys.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2, default=str) + "\n")
            return 1 if summary["failed"] else 0
        if args.command == "catalog-verify-chain":
            from dbabrain.db.backup_catalog import BackupCatalogStore

            summary = BackupCatalogStore.from_config(app_config).verify_row_chain(backup_id=args.backup_id)
            sys.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2, default=str) + chr(10))
            return 1 if summary["broken"] else 0
        if args.command == "catalog-correct":
            return _catalog_correct_command(args, app_config)
        if args.command == "catalog-correct-run":
            return _catalog_correct_run_command(args, app_config)
        if args.command == "catalog-sign-existing":
            return _catalog_sign_existing_command(args, app_config)
        if args.command == "restore-candidates":
            from dbabrain.backup_restore.backup import restore_candidates

            summary = restore_candidates(app_config=app_config, backup_id=args.backup_id)
            sys.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2, default=str) + chr(10))
            return 0
        if args.command == "catalog-chain-coordinates":
            from dbabrain.backup_restore import chain_coordinates as chain_reader
            from dbabrain.backup_restore.backup import _load_secrets
            from dbabrain.db.backup_catalog import BackupCatalogStore

            jobs = [job for job in load_backup_jobs(resolved_config_path) if job.backup_id == args.backup_id]
            if not jobs:
                raise ValueError(f"No backup entry found with backup_id={args.backup_id}.")
            secrets = _load_secrets(data_dir=None, key=getattr(args, "key", None),
                                    key_base64=getattr(args, "key_base64", None))
            summary = chain_reader.backfill(catalog=BackupCatalogStore.from_config(app_config), job=jobs[0],
                                            apply=bool(args.apply), secrets=secrets, limit=args.max_files)
            sys.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2, default=str) + "\n")
            return 1 if summary["failed"] else 0
        if args.command == "catalog-backfill":
            from dbabrain.backup_restore.backup import catalog_backfill

            summary = catalog_backfill(
                app_config=app_config, config_path=resolved_config_path, backup_id=args.backup_id,
                apply=bool(args.apply), max_files=int(args.max_files or 5000),
                key=getattr(args, "key", None), key_base64=getattr(args, "key_base64", None))
            sys.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2, default=str) + "\n")
            return 1 if summary["failed"] else 0
        if args.command == "backup-stop":
            from dbabrain.backup_restore.backup import stop_backup_run

            logger = setup_app_logger(app_config, app_name=log_scope, log_scope=log_scope,
                                      enable_telegram_alerts=False, enable_console=False)
            summary = stop_backup_run(
                app_config=app_config, config_path=resolved_config_path, backup_id=args.backup_id,
                key=getattr(args, "key", None), key_base64=getattr(args, "key_base64", None), logger=logger)
            sys.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2, default=str) + "\n")
            if not summary["running"]:
                sys.stdout.write(f"backup-stop: {args.backup_id} has no running run - nothing to stop.\n")
                return 0
            return 0 if summary["stopped"] else 1
        if args.command == "restore-stop":
            from dbabrain.backup_restore.restore_stop import stop_restore

            logger = setup_app_logger(app_config, app_name=log_scope, log_scope=log_scope,
                                      enable_telegram_alerts=False, enable_console=False)
            summary = stop_restore(
                app_config=app_config, config_path=resolved_config_path, restore_id=args.restore_id,
                notify=_restore_entry_notify(resolved_config_path, args.restore_id), logger=logger)
            sys.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2, default=str) + "\n")
            if not summary["running"]:
                sys.stdout.write(f"restore-stop: {args.restore_id} has no running run - nothing to stop.\n")
                return 0
            return 0 if summary["stopped"] else 1
        if args.command == "verify-backup-files":
            from dbabrain.backup_restore.backup import verify_backup_files

            summary = verify_backup_files(
                app_config=app_config, config_path=resolved_config_path,
                backup_id=getattr(args, "backup_id", None), server_id=getattr(args, "server_id", None),
                limit=int(getattr(args, "limit", 500) or 500), found_missing=bool(args.found_missing),
                key=getattr(args, "key", None), key_base64=getattr(args, "key_base64", None))
            sys.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
            # A changed, vanished or damaged backup is the answer this exists to give - a non-zero exit. A server that
            # did not answer (`unreadable`) says nothing about its files: it is in the summary.
            return 1 if summary["mismatch"] or summary["missing"] or summary["damaged"] else 0
        if args.command == "backup":
            logger = setup_app_logger(app_config, app_name=log_scope, log_scope=log_scope,
                                      enable_telegram_alerts=False, enable_console=False)
            log_function_call(logger, function_name="backup_restore.backup")
            summary = run_backup(
                app_config=app_config,
                config_path=resolved_config_path,
                logger=logger,
                backup_id=getattr(args, "backup_id", None),
                job_name=getattr(args, "job", None),
                key=getattr(args, "key", None),
                key_base64=getattr(args, "key_base64", None),
                dry_run=bool(getattr(args, "dry_run", False)),
                force=bool(getattr(args, "force", False)),
                env_overrides=_parse_env_overrides(getattr(args, "env", None)),
                backup_type=getattr(args, "backup_type", None),
            )
            sys.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
            return 1 if summary.get("failed") else 0
        if args.command in ("certificate-files", "vault-key"):
            return _vault_files_command(args, app_config)
        if args.command in ("take-certificate", "certificates"):
            from dbabrain.lib.secret_text import resolve_cli_key

            if args.command == "certificates":
                from dbabrain.db.certificate_vault import CertificateVault

                rows = CertificateVault.from_config(app_config).listing()
                sys.stdout.write(json.dumps({"certificates": rows}, ensure_ascii=False, indent=2, default=str) + "\n")
                return 0
            from dbabrain.backup_restore.certificate_take import take_certificate

            passphrase = resolve_cli_key(getattr(args, "key", None), getattr(args, "key_base64", None)) or ""
            if not passphrase:
                from dbabrain.lib.secret_text import resolve_key

                passphrase = resolve_key()
            try:
                answer = take_certificate(
                    app_config=app_config, config_path=resolved_config_path, backup_id=args.backup_id,
                    passphrase=passphrase, key=getattr(args, "key", None), key_base64=getattr(args, "key_base64", None),
                    apply=bool(args.apply), delete_at_source=bool(args.delete_at_source), by="take-certificate")
            except Exception as exc:  # noqa: BLE001 - one answer, said
                sys.stdout.write(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"},
                                            ensure_ascii=False, indent=2) + "\n")
                return 1
            sys.stdout.write(json.dumps({"ok": True, **answer}, ensure_ascii=False, indent=2, default=str) + "\n")
            return 0
        if args.command == "prune-backups":
            from dbabrain.backup_restore.prune import run_prune

            logger = setup_app_logger(app_config, app_name=log_scope, log_scope=log_scope,
                                      enable_telegram_alerts=False, enable_console=False)
            log_function_call(logger, function_name="backup_restore.prune")
            summary = run_prune(
                app_config=app_config,
                config_path=resolved_config_path,
                logger=logger,
                backup_id=getattr(args, "backup_id", None),
                job_name=getattr(args, "job", None),
                retention_seconds=_retention_override(
                    getattr(args, "retention_seconds", None),
                    (getattr(args, "retention_days", None) or 0) * 24 or None),
                mode=getattr(args, "mode", "age"),
                key=getattr(args, "key", None),
                key_base64=getattr(args, "key_base64", None),
                apply=bool(getattr(args, "apply", False)),
                allow_mass_delete=bool(getattr(args, "allow_mass_delete", False)),
                force=bool(getattr(args, "force", False)),
            )
            sys.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
            return 1 if summary.get("failed") else 0
        # One restore route since 2.2 (every backup and restore by LSN): a restore entry is a script entry,
        # its chain read by LSN from the backup catalog, run here by the scheduler's own runner. An SMB entry
        # (source.backup_share) is named with how to restate it.
        restore_id_filter = getattr(args, "restore_id", None) or getattr(args, "restore_id_pos", None)
        if not restore_id_filter:
            raise ValueError(
                "`restore-workflow` restores one entry: name it with --restore-id. The schedule's pass over "
                "every due entry is `workflow`; `list-restores` lists the entries.")
        retired = retired_smb_entries(resolved_config_path)
        if restore_id_filter in retired:
            raise ValueError(retired[restore_id_filter]["why"])
        script_jobs = load_script_restores(resolved_config_path)
        why_not = unusable_reason(script_jobs, restore_id_filter)
        if why_not:
            # An inactive entry the loader could not read: its own reason, not "no entry".
            raise ValueError(why_not)
        if restore_id_filter in {job.restore_id for job in script_jobs}:
            refused = _first_overwrite_refusal(
                app_config, next(job for job in script_jobs if job.restore_id == restore_id_filter),
                typed=getattr(args, "confirm_target", ""), copy_only=bool(getattr(args, "copy_only", False)),
                dry_run=bool(getattr(args, "dry_run", False)))
            if refused:
                raise ValueError(refused)
            # /spbot_restore runs exactly this; the runner writes the restore-workflow rows its probe reads.
            return _run_script_restore_on_demand(args, app_config, resolved_config_path,
                                                 restore_id_filter, log_scope)
        if not script_jobs and not getattr(script_jobs, "unusable", None) and not retired:
            # Nothing configured: name the file, not an entry the operator never wrote.
            raise ValueError(
                f"`{args.command}` needs a restore entry and none is configured: "
                "data/restore_config.json declares no `backup_restore.restores`. Add one with restore-add "
                "or by hand; `list-restores` shows what the file declares.")
        raise ValueError(f"No backup_restore entry found with restore_id={restore_id_filter}.")
    except Exception as exc:  # noqa: BLE001 - command-line failure path.
        if bool(getattr(args, "dry_run", False)):
            # A plan that cannot be made answers so to its caller only: nothing ran, so nothing is alerted.
            # `check-instance` view `restore` - a read-only plan, run as `restore-workflow --dry-run` -
            # once asked for a restore_id not yet registered, and a CRITICAL *Restore workflow FAILED ...
            # No backup_restore entry found* reached Telegram.
            print(sanitize_text(f"ERROR: {exc}"), file=sys.stderr)
            return 1
        if logger:
            _failed_command = getattr(args, "command", "cli")
            _, _failed_id = resolve_run_id(_failed_command, _id_meta)
            log_event(logger, level="critical", message=sanitize_text(
                f"backup_restore.{_failed_command} failed restore_id={_failed_id}: {type(exc).__name__}: {exc}"))
        if app_config:
            error_metadata: dict[str, object] = dict(_id_meta)
            error_metadata.update(_exception_metadata(exc, app_config=app_config, log_scope=os.getenv(LOG_SCOPE_ENV_VAR) or "backup_restore"))
            emit_backup_restore_event(
                app_config=app_config,
                command=getattr(args, "command", "cli"),
                phase="ERROR",
                level="critical",
                message=sanitize_text(f"failed: {exc}"),
                logger=logger,
                started_at=started_at,
                finished_at=utc_now_text(),
                duration_ms=int((time.monotonic() - start_monotonic) * 1000),
                error_text=sanitize_text(f"{type(exc).__name__}: {exc}"),
                metadata=error_metadata or None,
                notify=_notify,
            )
        print(sanitize_text(f"ERROR: {exc}"), file=sys.stderr)
        return 1


def _restore_entry_notify(config_path: str, restore_id: str) -> NotifyConfig:
    """The entry's own notify block, so a manual run reports where the scheduled one does.

    Looked up rather than defaulted: `restore` and `backup` go to different chats, and falling
    back to the app defaults would put a hand-run restore in whichever chat the defaults name -
    quietly, and only for the runs somebody is watching most closely.
    """
    try:
        for entry in load_script_restores(config_path):
            if getattr(entry, "restore_id", "") == restore_id:
                return entry.notify
    except Exception:  # noqa: BLE001 - a bad entry must not stop the run reporting itself.
        pass
    return BACKUP_RESTORE_NOTIFY_DEFAULTS


def summarize_error_tail(text: str, *, max_lines: int = 20) -> str:
    """The last ``max_lines`` lines of an error, secrets masked - what an ERROR event carries."""
    return "\n".join(sanitize_text(text).splitlines()[-max_lines:])


def _exception_metadata(exc: Exception, *, app_config: object, log_scope: str) -> dict[str, object]:
    text = sanitize_text(str(exc))
    metadata: dict[str, object] = {
        "exception_type": type(exc).__name__,
        "exception_message": text,
        "error_tail": summarize_error_tail(text),
    }
    log_dir = getattr(app_config, "log_dir", None)
    if log_dir is not None:
        metadata["log_file_path"] = str(Path(log_dir) / f"{log_scope}_runtime.log")
    stdout_tail = _section_tail(text, "stdout:")
    stderr_tail = _section_tail(text, "stderr:")
    if stdout_tail:
        metadata["stdout_tail"] = stdout_tail
    if stderr_tail:
        metadata["stderr_tail"] = stderr_tail
    sql_error = _sql_error_text(text)
    if sql_error:
        metadata["sql_error_text"] = sql_error
    return metadata


def _section_tail(text: str, marker: str, *, max_lines: int = 12) -> str:
    index = text.lower().find(marker.lower())
    if index < 0:
        return ""
    section = text[index + len(marker):]
    for next_marker in ("stdout:", "stderr:"):
        next_index = section.lower().find(next_marker)
        if next_index > 0:
            section = section[:next_index]
    lines = [line for line in section.strip().splitlines() if line.strip()]
    return "\n".join(lines[-max_lines:])


def _sql_error_text(text: str, *, max_lines: int = 12) -> str:
    lines = []
    for line in text.splitlines():
        lowered = line.lower()
        if (
            lowered.startswith("msg ")
            or "restore " in lowered
            or "alter database" in lowered
            or "sql server" in lowered
        ):
            lines.append(line)
    return "\n".join(lines[-max_lines:])


class AlreadyRunning(errors.Refused):
    """A hand-started restore whose entry has a run in flight: nothing is started."""


def _claim_restore_by_id(app_config: object, job: object, *, config_path: str) -> tuple[object, int | None]:
    """The RUNNING row of a script-driven entry, taken before ``restore-by-id`` touches anything (1.4.0).
    ``(store, job run id)``; ``(None, None)`` when the store cannot be used.

    ``restore-by-id`` claimed none: a restore of an entry started by hand could run beside the scheduled one or the
    bot's ``/spbot_restore`` of the same entry (two restores into one database, which has happened), and its
    ``time_window.timeout`` meant nothing - the reaper closes only a claimed row past it. ``active`` still does not
    stop a hand run: running an inactive entry on demand is what such an entry is for. A store that cannot be
    reached is not a refusal, as for every restore by hand (``_claim_hand_started``)."""
    from dbabrain.backup_restore import schedule
    from dbabrain.db.store import DbaBrainStore, RunAlreadyClaimed

    restore_id = str(getattr(job, "restore_id", ""))
    job_code = schedule.restore_job_code(restore_id)
    try:
        store = DbaBrainStore.from_config(app_config)
        # First, so a run of this entry that died here does not refuse the one that would do its work again.
        schedule.close_this_hosts_ended_runs(app_config=app_config, config_path=config_path, store=store)
        if schedule.is_running(job_code, store.fetch_latest_job_runs_by_job_code()):
            raise AlreadyRunning(
                f"restore_id={restore_id} is already running - two restores into one database is what the run "
                f"claim stops. Nothing was started. Wait for it, or stop it on the host it runs on: restore-stop "
                f"--restore-id {restore_id}. A run whose process ended is closed on that host by its next pass, or "
                "its next restore by hand.")
        try:
            log_id, _started = schedule.start_run(
                store=store, job_code=job_code, message=f"Restore {restore_id} started by hand.",
                metadata={"restore_id": restore_id, "source_id": str(getattr(job, "server_id", "")),
                          "target_id": str(getattr(job, "target_server_id", "")), "started_by": "restore-by-id"})
        except RunAlreadyClaimed as exc:
            raise AlreadyRunning(f"restore_id={restore_id} is already running ({exc}). Nothing was started.") from exc
    except AlreadyRunning:
        raise
    except Exception:  # noqa: BLE001 - the claim is a guard, not a condition of a restore by hand
        return None, None
    return store, log_id


def _close_restore_by_id(store: object, log_id: int | None, *, restore_id: str, started: float, status: str,
                         error: str = "") -> None:
    """Close ``restore-by-id``'s claimed row with what the restore came to. Never raises: the record is not the
    restore."""
    if store is None or log_id is None:
        return
    from dbabrain.backup_restore import schedule

    try:
        schedule.finish_run(
            store=store, log_id=log_id, status=status, message=f"Restore {restore_id} finished: {status}.",
            duration_ms=int((time.monotonic() - started) * 1000), error_text=error[-2000:] or None,
            metadata={"restore_id": restore_id, "status": status, "started_by": "restore-by-id"})
    except Exception:  # noqa: BLE001
        return


def _open_catalog(app_config: object, logger: object | None):
    """The backup catalog on this node's store, or None when it cannot be opened - said as a warning. A restore then
    refuses at its start (2.5.0): its kind's list of steps is kept there."""
    try:
        from dbabrain.db.backup_catalog import BackupCatalogStore

        catalog = BackupCatalogStore.from_config(app_config)
        catalog.initialize()
        return catalog
    except Exception as exc:  # noqa: BLE001 - reported, and the restore still verifies every file
        if logger:
            log_event(logger, level="warning",
                      message=sanitize_text(f"backup catalog unavailable, copies are verified but not recorded: {exc}"))
        return None


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
