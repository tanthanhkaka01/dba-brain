"""Script-driven restore for engines the SQL Server restore engine does not cover.

``restore_database.py`` is built around SQL Server: an SMB backup share, ``.bak``/``.trn`` files
copied to a VM, and ``sqlcmd RESTORE DATABASE``. Oracle and PostgreSQL restores share none of
that - their backups already sit on the container host that will restore them, so there is no
share to mount and no ``.bak`` to copy across the network.

So they are driven the same way their backups are: a shell script asset shipped over SSH and run
against the host, with the scheduling and run recording coming from :mod:`schedule` - the same
rules backup jobs use. Nothing here touches the SQL Server path.

The script runs the same logical phases as the SQL Server workflow, so an operator reads one
sequence whatever the engine is:

    restore-key   -> make the decryption material available on the target (wallet/keystore)
    copy-backup   -> put the backup pieces where the target instance can read them
    restore-data  -> restore/duplicate the database and open it

Each phase prints ``PHASE=<name> ...`` so a failure names the step it failed in.

A SQL Server entry that opts into ``server_metadata`` gets two more, printed the same way but
run from here rather than by the script - they are TDS connections, not shell steps:
``metadata-pre-database`` before ``restore-data`` and ``metadata-post-database`` after. Neither
can fail the restore; see :func:`replay_metadata_phase`.
"""

from __future__ import annotations

import json
import posixpath
import shlex
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from collections.abc import Callable
from typing import Any

from dbabrain.lib import coerce, config_check, errors, script_receipt, stated_facts
from dbabrain.lib import drill_tiers
from dbabrain.lib import consistency_check
from dbabrain.backup_restore.events import announce
from dbabrain.backup_restore import schedule
from dbabrain.backup_restore.backup import (
    TOOL_ROOT,
    BackupTarget,
    _script_path,
    execute_over_ssh,
    resolve_ssh_target,
)
from dbabrain.backup_restore.config import (
    DEFAULT_RESTORE_CONFIG_PATH,
    is_script_restore,
    parse_backup_restore_notify,
)
from dbabrain.backup_restore.server_metadata import (
    ServerMetadataPlan,
    parse_server_metadata,
    replay_phase,
)
from dbabrain.backup_restore.config import (
    DEFAULT_CLEANUP_RETENTION,
    _parse_copy_selection,
    parse_cleanup_retention,
)
from dbabrain.transport import common_cli
from dbabrain.lib import data_sources, instance_bundle, restore_space
from dbabrain.lib import integrity as restore_integrity
from dbabrain.lib import offload as offload_rules
from dbabrain.lib.shell import docker_cli
from dbabrain.lib.notify import NotifyConfig, levels_read_once
from dbabrain.lib.restore import landing as restore_landing
from dbabrain.lib.restore import stated as restore_stated
from dbabrain.lib.restore import windows as windows_target
from dbabrain.lib.restore.copy_mode import parse_copy_mode, transfer_of
from dbabrain.lib.time_window import TimeWindow, parse_time_window_config


@dataclass(frozen=True)
class ScriptRestore:
    restore_id: str
    db_type: str
    server_id: str
    backup_dir: str
    script: str
    time_window: TimeWindow
    target_container: str = ""
    # A target on another machine: a db_instances server_id whose cmd_access says how to reach it.
    # Empty means the target lives on the source's own host (the in-place drill).
    target_server_id: str = ""
    # Where the backup is placed on the target host before restoring. Only used for a remote
    # target, where the pieces have to be transferred rather than shared through a mount.
    target_backup_dir: str = ""
    # The backup as seen on the SOURCE HOST's own filesystem. ``backup_dir`` is the path inside
    # the database container, which SFTP cannot reach - a transfer needs the host path, and the
    # two are only the same when the backup lives on a bind mount.
    source_backup_host_dir: str = ""
    # The staged directory AS THE DATABASE SEES IT. Not the same string as target_backup_dir when
    # the target is a container: the files are staged on the host and reached through a mount, and
    # the database resolves the path in its own namespace. Empty means the two are the same.
    target_visible_dir: str = ""
    # How long staged files are kept on the target host (seconds; 0 = never delete). See
    # dbabrain.backup_restore.config.DEFAULT_CLEANUP_RETENTION.
    cleanup_retention: int = DEFAULT_CLEANUP_RETENTION
    active: bool = True
    # Opt-in: also replay the source instance's server-level metadata around this restore.
    # Absent means the restore behaves exactly as it did before this existed.
    server_metadata: ServerMetadataPlan = field(default_factory=ServerMetadataPlan)
    env: dict[str, str] = field(default_factory=dict)
    # Env vars whose value is a secret-store ref, resolved at run time: {ENV_NAME: SECRET_REF}.
    # A restore of an encrypted backup needs the passphrase, and it must not live in a
    # committed config file. Same mechanism as a backup job's env_secrets.
    env_secrets: dict[str, str] = field(default_factory=dict)
    # Per-entry notify object (dbabrain.lib.notify): logging_on_run + alert_on_error.
    notify: NotifyConfig = field(default_factory=NotifyConfig)
    # SQL Server: a full restore over a database ONLINE on the target is refused unless stated
    # (owner decision G2.10). See config.BackupRestoreConfig.overwrite_existing.
    overwrite_existing: bool = False
    # Oracle (2.1, G-26): rman - DUPLICATE of the recorded chain - or imp - an export's dump imported into a
    # pluggable database. "" on another engine; an Oracle entry stating none is refused inside its run.
    oracle_restore_method: str = ""
    # A target the inventory calls production is refused unless this says so (1.223).
    allow_production_target: bool = False
    # The engine's own consistency check after the restore (1.251): CHECKDB on a SQL Server
    # container, pg_amcheck, RMAN VALIDATE. The share-driven entry's `checkdb`, read here too.
    checkdb: bool = True
    # How long that check may run and on how many connections (0.37.0, lib.consistency_check): the
    # store's 60 GB drill ran a single-job pg_amcheck past the old fixed hour.
    checkdb_timeout_seconds: int = consistency_check.DEFAULT_TIMEOUT_SECONDS
    checkdb_jobs: int = consistency_check.DEFAULT_JOBS
    # One round of the staging copy's whole-command limit (1.518 phase 3) - stated where the entry stages.
    staging_copy_timeout_seconds: int = restore_integrity.STAGING_COPY_TIMEOUT_SECONDS
    # How long one listing of the staging folder may take before its prune (1.518 phase 4) - the same.
    staging_listing_timeout_seconds: int = restore_integrity.STAGING_LISTING_TIMEOUT_SECONDS
    # How long one read or write of the staging copy may stop moving (1.518 phase 4) - the same.
    staging_stall_seconds: int = restore_integrity.STAGING_STALL_SECONDS
    # How long one hashing of the staged files may take (1.518 phase 4) - stated where the entry stages.
    hash_timeout_seconds: int = restore_integrity.HASH_TIMEOUT_SECONDS
    # The restore steps' limits (1.518 phase 3b) - passed to every step's request, which has no default.
    restore_timeout_seconds: int = 7200
    recovery_timeout_seconds: int = 1800
    verify_timeout_seconds: int = 300
    # How long one listing of the backup directory may run (1.518 phase 4) - PostgreSQL's chain is listed.
    listing_timeout_seconds: int = 300
    # How often this drill must succeed - daily, weekly, monthly, or None (1.248); recorded on
    # each run so the reports judge it by its own deadline (lib.drill_tiers).
    tier: str | None = None
    # How the backup's files cross to a target on another machine - copy-files' transfer: `cat`
    # or `sftp` pinned, `auto` the cat stream; nothing steps down, the other way is never tried
    # (owner decision G4). See dbabrain.lib.restore.copy_mode.
    copy_mode: str = "auto"
    # The room the copy to another machine must find before it starts - the entry's `space_check`,
    # absent meaning on at x2. The tool checks it before the script runs; the script checks nothing
    # (the operator, 2026-10-02). Until then the field was read on a share-driven entry only.
    space_check: restore_space.SpaceCheck = field(default_factory=restore_space.SpaceCheck)
    # How each staged file is proven before it is used (0.34.0) - see config.BackupRestoreConfig.
    integrity: restore_integrity.RestoreIntegrity | None = None
    # `restore` or `copy_only` (0.34.0, 1.216) - see config.BackupRestoreConfig.action.
    action: str | None = None
    # `server` or `repository` (0.34.0) - see config.BackupRestoreConfig.restore_from.
    restore_from: str | None = None
    # What the copy to another machine takes (config.COPY_SELECTIONS): `chain` - the backups the
    # restore applies - or `window` - the chain and every file of `copy_recent_hours`. Read on a
    # script-driven entry since 2026-10-03; until then it was accepted and ignored here, so an
    # entry asking for every restore point of its window got the chain alone.
    copy_selection: str = "chain"
    copy_recent_hours: int = 24
    # The name of the file that marks `target_backup_dir` as this tool's staging folder; empty
    # means the copy's own default. An entry that staged before 0.29.0 states the name its folder
    # already carries (`upgrade-config` wrote it in): the default took the tool's new name, and a
    # folder retention has emptied down to its marker would have been refused under it.
    staging_marker: str = ""
    # Which databases a SQL Server restore takes and the name each lands under (0.39.0, 1.362):
    # `database_mappings` or `restore_all_databases`, as a share-driven entry states them. None when
    # the entry states neither - refused inside its own run - and on an engine that restores a whole
    # instance, where there is nothing to name. See dbabrain.lib.restore.landing.
    landing: restore_landing.Landing | None = None
    # Who a SQL Server restore's SQL runs as (1.510): the entry's `sql_runs_as` as written - read strictly by
    # lib.restore.sql_runs_as inside the run, so a malformed one refuses its own restore and no other.
    sql_runs_as: dict[str, Any] | None = None
    # Onto the source instance itself, under new names (1.510, G-03): only `true` as written opens it.
    restore_onto_source: bool = False
    # The fields that decide what a run does and that the entry left to a default (0.39.0, 1.366):
    # lib.restore.stated.SCRIPT_RESTORE_FIELDS - from production as a target to the time window, the
    # notify rules and the copy's transfer. The entry loads on what it had been running on; its run is
    # refused, naming them.
    unstated: tuple[str, ...] = ()

    @property
    def is_remote(self) -> bool:
        """Whether the restore copies its files into the target's staging - onto another machine, or onto the
        source instance itself under new names (1.510, G-03): there too the chain is copied into a staging of
        its own, never read from the folder the live databases' backups are written to."""
        return bool(self.target_server_id) and (self.target_server_id != self.server_id or self.restore_onto_source)

    @property
    def target_mode(self) -> str:
        """``docker`` when the target is a container, ``native`` when it is the host itself."""
        return "docker" if self.target_container else "native"

    @property
    def job_code(self) -> str:
        return schedule.restore_job_code(self.restore_id)

    @property
    def label(self) -> str:
        return f"{self.restore_id} ({self.db_type})"


class ScriptRestores(list):
    """The script-driven entries that can run - and, apart, the ones that cannot be read.

    ``unusable`` is ``{restore_id: why}``; ``refused`` the same entries as the declared
    ``output_refused_restore_entry`` (``restore_id``, ``index``, ``active``, ``reason``). Since 0.26.0 an entry states everything about its target
    or it is refused (owner decision G2), and the refusal was for the whole file: one retired drill
    that still named a two-level staging folder, or no ``target_server_id``, stopped every
    script-driven restore on the node - the scheduled pass, ``list-restores``, and registering a new
    entry through the bot - the "one item stops the pass" shape the same review removed everywhere
    else. An inactive one runs nothing, so it is kept out of the list with its reason, shown by
    ``list-restores``, and asking for it by id answers with that reason instead of "no such entry".

    Since 2.2 (1.623) an **active** one is kept out the same way, and said (``say_refused_restores``):
    the backup loader's refusal of one RMAN entry stopped every backup pass for 18 minutes on
    2026-12-15, and the restore loader had the same shape - one active entry that cannot be read
    stopped every drill of the node. Registering an entry still loads strictly (``strict=True``), so
    such a file is never written.
    """

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.unusable: dict[str, str] = {}
        self.refused: list[dict[str, Any]] = []

    def refuse(self, *, restore_id: str, index: int, active: bool, reason: str) -> None:
        self.unusable[restore_id] = reason
        self.refused.append({"restore_id": restore_id, "index": index, "active": active, "reason": reason})


def _switched_on(entry: dict[str, Any]) -> bool:
    try:
        return coerce.as_bool(entry.get("active"), default=True)
    except (ValueError, TypeError):
        return True  # an unreadable switch is read as on: its refusal is then said, never hidden


def unusable_reason(jobs: Any, restore_id: str) -> str:
    """Why ``restore_id`` was kept out of ``jobs``, or "" - ``jobs`` being any loader's answer."""
    return str(getattr(jobs, "unusable", {}).get(restore_id, ""))


def _read_entries(path: Path | None) -> tuple[list[tuple[int, Any]], list[tuple[int, Any, str]]] | None:
    """``backup_restore.restores`` - ``(kept, left out)`` by ``lib.config_check``, each entry with its index in the
    file: an entry that breaks ``restore_entry`` is left out with why (2.2, P4)."""
    if path is None or not path.exists():
        return None
    return config_check.items_of(path, "backup_restore.restores")


@levels_read_once()
def load_script_restores(config_path: str | Path | None = None, *, strict: bool = False) -> ScriptRestores:
    """The script-driven subset of ``backup_restore.restores[]``.

    Falls back to the canonical restore config for the same reason the backup loader does: the
    scheduled command runs with ``--config config.json``, which holds app settings and no restore
    entries, so without the fallback the daemon would silently restore nothing.

    The answer is a :class:`ScriptRestores`: an entry that cannot be read is not in it, and is named
    in its ``unusable`` and ``refused`` with the reason - the others load (1.623). ``strict`` is how
    registering reads a file it is about to write: an active entry that cannot be read raises, and so
    does an entry with no restore_id or one restore_id twice.
    """
    path = Path(config_path) if config_path else None
    entries = _read_entries(path)
    source = path
    if entries is None and (path is None or path.resolve() != DEFAULT_RESTORE_CONFIG_PATH.resolve()):
        entries = _read_entries(DEFAULT_RESTORE_CONFIG_PATH)
        source = DEFAULT_RESTORE_CONFIG_PATH
    if entries is None:
        return ScriptRestores()

    jobs = ScriptRestores()
    kept, left_out = entries
    for index, entry, why in left_out:
        if isinstance(entry, dict) and not is_script_restore(entry):
            continue  # an SMB entry, named with how to restate it by config.retired_smb_entries (1.596)
        restore_id = str(entry.get("restore_id") or "").strip() if isinstance(entry, dict) else ""
        active = _switched_on(entry) if isinstance(entry, dict) else True
        if strict and (active or not restore_id):
            raise ValueError(f"backup_restore.restores[{index}]{f' ({restore_id})' if restore_id else ''} {why}")
        jobs.refuse(restore_id=restore_id or f"backup_restore.restores[{index}]", index=index, active=active,
                    reason=why)
    scripts = [(index, entry) for index, entry in kept
               if isinstance(entry, dict) and is_script_restore(entry)]
    ids = [str(entry.get("restore_id") or "").strip() for _index, entry in scripts]
    twice = {restore_id for restore_id in ids if restore_id and ids.count(restore_id) > 1}
    where: dict[str, int] = {}
    for index, entry in scripts:
        restore_id = str(entry.get("restore_id") or "").strip()
        active = _switched_on(entry)
        try:
            if not restore_id:
                raise ValueError(f"backup_restore.restores[{index}] requires restore_id.")
            if restore_id in twice:
                # Neither runs: which of the two is meant is the operator's to say, not the file order's.
                raise ValueError(f"Duplicate restore_id: {restore_id}. restore_id must be unique - neither "
                                 "entry runs until one is renamed.")
            # The facts it must state (rules R50) - the login, for a SQL Server restore.
            unstated = stated_facts.restore_gaps({}, entry)
            if unstated:
                raise errors.ConfigError(stated_facts.sentence(unstated))
            jobs.append(_script_restore(index, entry, restore_id))
            where[restore_id] = index
        except ValueError as exc:
            if strict and (active or not restore_id or restore_id in twice):
                raise
            # Kept out with its reason, the others load (see ScriptRestores): an inactive entry is how an
            # estate retires a drill, and an active one that cannot be read is said by the pass.
            jobs.refuse(restore_id=restore_id or f"backup_restore.restores[{index}]", index=index, active=active,
                        reason=str(exc))
    for restore_id, why in _check_staging_dirs(
            jobs, machines=_target_machines(source.parent if source else None), strict=strict).items():
        job = next(job for job in jobs if job.restore_id == restore_id)
        jobs.refuse(restore_id=restore_id, index=where[restore_id], active=job.active, reason=why)
    jobs[:] = [job for job in jobs if job.restore_id not in jobs.unusable]
    return jobs


def _target_machines(data_dir: Path | None) -> dict[str, str]:
    """``server_id`` -> the machine that instance is on, from the inventory beside the restore file.

    A staging directory is a path on a *machine*, and one machine carries several instances: three
    lab restores onto the SQL Server, the PostgreSQL and the Oracle of one VM shared one
    `target_backup_dir`, each a different `target_server_id`, so the check below saw three targets
    and passed. Each copy then removed the other two's files as "gone at the source", and the
    PostgreSQL restore lost its base backup in the middle of `pg_combinebackup` 21 times in 24
    (the 0.26.0 soak, 2026-10-01).

    Empty when there is no inventory to read; an instance it does not list stands for itself, so
    the check is then the one it was - by instance.
    """
    try:
        records = data_sources.load_db_instances(data_dir)
    except Exception:  # noqa: BLE001 - an unreadable inventory must not stop the restores loading.
        return {}
    machines: dict[str, str] = {}
    for record in records:
        if not isinstance(record, dict):
            continue
        access = record.get("cmd_access") if isinstance(record.get("cmd_access"), dict) else {}
        address = str(access.get("host") or record.get("ip") or "").strip().lower()
        server_id = str(record.get("server_id") or "").strip()
        if server_id and address:
            machines[server_id] = address
    return machines


#: What an ``imp`` restore's ``env`` must state (2.1, G-26): the PDB it imports into, the dump's owners,
#: and the character set the dump was exported in - each decides what lands, none is guessed.
IMP_REQUIRED_ENV = ("IMP_PDB", "IMP_SCHEMAS", "NLS_LANG")


def _oracle_restore_method(entry: dict[str, Any], *, restore_id: str, db_type: str, env: dict[str, Any]) -> str:
    """An Oracle entry's ``oracle_restore_method`` (2.1, G-26), read strictly; ``""`` when it states none
    (refused inside its own run, as every unstated field is - rules R50) or is not Oracle."""
    from dbabrain.lib.restore.oracle_chain import ORACLE_RESTORE_METHODS

    raw = entry.get("oracle_restore_method")
    if raw is None:
        return ""
    if db_type != "oracle":
        raise ValueError(f"{restore_id}.oracle_restore_method is Oracle's; this entry restores {db_type}.")
    method = str(raw).strip().lower() if isinstance(raw, str) else ""
    if method not in ORACLE_RESTORE_METHODS:
        raise ValueError(f"{restore_id}.oracle_restore_method must be one of {', '.join(ORACLE_RESTORE_METHODS)}; "
                         f"got {raw!r}.")
    if method == "imp":
        missing = [name for name in IMP_REQUIRED_ENV if not str(env.get(name) or "").strip()]
        if missing:
            raise ValueError(f"{restore_id} imports an export's dump (oracle_restore_method imp), so its env states "
                             f"{', '.join(missing)}: the PDB it imports into, the dump's owners, the dump's "
                             "character set.")
        if entry.get("restore_from") != "repository":
            raise ValueError(f"{restore_id} imports an export's dump, which is released at its source once its "
                             "encrypted copy is proven (rules R57): state restore_from repository.")
    return method


def _script_restore(index: int, entry: dict[str, Any], restore_id: str) -> ScriptRestore:
    """One entry, read strictly: everything about its target stated, or a ``ValueError`` naming
    what is missing."""
    for required in ("server_id", "backup_dir", "script"):
        if not str(entry.get(required) or "").strip():
            raise ValueError(f"{restore_id} requires {required}.")
    # Nothing about the target is derived from the source (owner decision 2026-10-01, rules
    # R47): an entry that left `target_server_id` out used to mean "the source host", and on
    # SQL Server the restore then connected to the source's own port - production restored
    # over itself with REPLACE (review 0.25.0, B4.5).
    db_type = str(entry.get("db_type") or "").strip().lower()
    if not db_type:
        raise ValueError(f"{restore_id} requires db_type.")
    target_container = str(entry.get("target_container") or "").strip()
    target_server_id = str(entry.get("target_server_id") or "").strip()
    if not target_server_id:
        raise ValueError(
            f"{restore_id} requires target_server_id: the instance the backup is restored "
            f"onto. Name it even when it is on the source's machine - the source is never "
            f"assumed to be the target."
        )
    target_backup_dir = str(entry.get("target_backup_dir") or "").strip()
    target_visible_dir = str(entry.get("target_visible_dir") or "").strip()
    try:
        # A Windows staging (SQL Server running natively there, 0.39.0) is carried with forward slashes
        # whichever the entry wrote: every path of the staging is joined to it with "/", and the check
        # below counts its levels by "/" - `C:\dbabrain_restore\X` read as one level, too shallow.
        if windows_target.is_drive_path(target_backup_dir):
            target_backup_dir = windows_target.drive_path(target_backup_dir, field="target_backup_dir")
        if windows_target.is_drive_path(target_visible_dir):
            target_visible_dir = windows_target.drive_path(target_visible_dir, field="target_visible_dir")
    except ValueError as exc:
        raise ValueError(f"{restore_id}: {exc}") from None
    source_backup_host_dir = str(entry.get("source_backup_host_dir") or "").strip()
    env = entry.get("env") or {}
    if not isinstance(env, dict):
        raise ValueError(f"{restore_id}.env must be an object.")
    # Onto the source instance itself (1.510, G-03): not a second instance on that machine - no container or
    # port tells the two apart, there is one; the chain is copied into a staging of its own, as onto another
    # machine. Held by lib.restore.onto_source when the run starts.
    onto_source = entry.get("restore_onto_source") is True
    if target_server_id == str(entry["server_id"]).strip() and not onto_source:
        # Same machine as the source: the two instances differ only by container (and, for
        # SQL Server, by port), so both are stated, and so is where the target reads the set.
        if not target_container:
            raise ValueError(
                f"{restore_id} restores onto its own source machine ({target_server_id}), so it "
                f"requires target_container: the container the restore goes INTO."
            )
        if not target_visible_dir:
            raise ValueError(
                f"{restore_id} restores onto its own source machine, so it requires "
                f"target_visible_dir: the backup directory as the target container sees it."
            )
        if db_type == "sqlserver" and not str(env.get("MSSQL_PORT") or "").strip():
            raise ValueError(
                f"{restore_id} restores SQL Server onto its own source machine, so it requires "
                f"env.MSSQL_PORT: the target container's port. Without it the restore would "
                f"connect to the source instance."
            )
    if target_server_id and (target_server_id != str(entry["server_id"]).strip() or onto_source):
        if not target_backup_dir:
            raise ValueError(
                f"{restore_id} restores onto {target_server_id}, so it requires target_backup_dir: "
                f"the backup has to be transferred there, not shared through a mount."
            )
        if not source_backup_host_dir:
            raise ValueError(
                f"{restore_id} restores onto another machine, so it requires "
                f"source_backup_host_dir: backup_dir is a path inside the database container "
                f"and the transfer reads the source host's filesystem."
            )
    env_secrets = entry.get("env_secrets") or {}
    if not isinstance(env_secrets, dict):
        raise ValueError(f"{restore_id}.env_secrets must be an object of {{ENV_NAME: secret_ref}}.")
    try:
        copy_mode = parse_copy_mode(entry.get("copy_mode"))
        space_check = restore_space.parse_space_check(entry)
        integrity = restore_integrity.parse_restore_integrity(
            entry, label=f"backup_restore.restores[{restore_id}]")
        action = restore_integrity.parse_restore_action(entry, label=f"backup_restore.restores[{restore_id}]")
        restore_from = offload_rules.parse_restore_from(entry, label=f"backup_restore.restores[{restore_id}]")
        copy_selection = _parse_copy_selection(entry.get("copy_selection"))
        # 0 is a value - a window with no limit - not "absent": `or 24` read it as a day.
        hours = entry.get("copy_recent_hours")
        copy_recent_hours = 24 if hours is None or str(hours).strip() == "" else int(hours)
        # Which databases, under which names (1.362). Mistyped is refused here, with the entry; stating
        # neither field loads (None) and is refused inside the entry's own run, as an unstated action is.
        landing = restore_landing.parse_landing(entry, label=f"backup_restore.restores[{restore_id}]",
                                                db_type=db_type)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{restore_id}: {exc}") from None
    oracle_restore_method = _oracle_restore_method(entry, restore_id=restore_id, db_type=db_type, env=env)
    if space_check.measure_restore:
        # Refused, not ignored: an entry that says its restore is measured, and is not, is a
        # statement nothing keeps. Only the share-driven SQL Server restore can be asked today.
        raise ValueError(f"{restore_id}: {restore_space.MEASURE_RESTORE_UNSUPPORTED}")
    return ScriptRestore(
        restore_id=restore_id,
        db_type=db_type,
        server_id=str(entry["server_id"]).strip(),
        target_container=target_container,
        target_server_id=target_server_id,
        target_backup_dir=target_backup_dir,
        target_visible_dir=target_visible_dir,
        source_backup_host_dir=source_backup_host_dir,
        cleanup_retention=parse_cleanup_retention(
            entry, context=f"backup_restore.restores[{index}]"
        ),
        backup_dir=str(entry["backup_dir"]).strip(),
        script=str(entry["script"]).strip(),
        time_window=parse_time_window_config(
            entry, context=f"backup_restore.restores[{index}]"
        ).time_window,
        env_secrets={str(k): str(v) for k, v in env_secrets.items()},
        notify=parse_backup_restore_notify(
            entry, context=f"backup_restore.restores[{index}] ({restore_id})"
        ),
        active=coerce.as_bool(entry.get("active"), default=True),
        overwrite_existing=restore_integrity.stated_overwrite(entry.get("overwrite_existing")),
        oracle_restore_method=oracle_restore_method,
        allow_production_target=entry.get("allow_production_target") is True,
        checkdb=entry.get("checkdb") is not False,
        checkdb_timeout_seconds=consistency_check.parse_timeout(
            entry.get("checkdb_timeout_seconds"), where=f"backup_restore.restores[{index}] ({restore_id})"),
        checkdb_jobs=consistency_check.parse_jobs(
            entry.get("checkdb_jobs"), where=f"backup_restore.restores[{index}] ({restore_id})"),
        staging_copy_timeout_seconds=restore_integrity.tuning_value(
            entry, "staging_copy_timeout_seconds", ran_on=restore_integrity.STAGING_COPY_TIMEOUT_SECONDS,
            low=60, high=7 * 86400, label=f"backup_restore.restores[{index}] ({restore_id})"),
        staging_stall_seconds=restore_integrity.tuning_value(
            entry, "staging_stall_seconds", ran_on=restore_integrity.STAGING_STALL_SECONDS,
            low=10, high=86400, label=f"backup_restore.restores[{index}] ({restore_id})"),
        staging_listing_timeout_seconds=restore_integrity.tuning_value(
            entry, "staging_listing_timeout_seconds", ran_on=restore_integrity.STAGING_LISTING_TIMEOUT_SECONDS,
            low=10, high=86400, label=f"backup_restore.restores[{index}] ({restore_id})"),
        hash_timeout_seconds=restore_integrity.tuning_value(
            entry, "hash_timeout_seconds", ran_on=restore_integrity.HASH_TIMEOUT_SECONDS,
            low=10, high=86400, label=f"backup_restore.restores[{index}] ({restore_id})"),
        restore_timeout_seconds=restore_integrity.tuning_value(
            entry, "restore_timeout_seconds", ran_on=7200, low=60, high=7 * 86400,
            label=f"backup_restore.restores[{index}] ({restore_id})"),
        recovery_timeout_seconds=restore_integrity.tuning_value(
            entry, "recovery_timeout_seconds", ran_on=1800, low=60, high=7 * 86400,
            label=f"backup_restore.restores[{index}] ({restore_id})"),
        verify_timeout_seconds=restore_integrity.tuning_value(
            entry, "verify_timeout_seconds", ran_on=300, low=1, high=86400,
            label=f"backup_restore.restores[{index}] ({restore_id})"),
        listing_timeout_seconds=restore_integrity.tuning_value(
            entry, "listing_timeout_seconds", ran_on=restore_integrity.LISTING_TIMEOUT_SECONDS["postgresql"],
            low=10, high=86400, label=f"backup_restore.restores[{index}] ({restore_id})"),
        tier=drill_tiers.parse_tier(entry.get("tier"), where=f"backup_restore.restores[{index}].tier"),
        copy_mode=copy_mode,
        space_check=space_check,
        integrity=integrity,
        action=action,
        restore_from=restore_from,
        copy_selection=copy_selection,
        copy_recent_hours=copy_recent_hours,
        staging_marker=str(entry.get("staging_marker") or "").strip(),
        landing=landing,
        sql_runs_as=dict(entry["sql_runs_as"]) if isinstance(entry.get("sql_runs_as"), dict) else None,
        restore_onto_source=entry.get("restore_onto_source") is True,
        unstated=restore_stated.unstated(entry, kind=restore_stated.SCRIPT_RESTORE),
        env={str(k): str(v) for k, v in env.items()},
        server_metadata=parse_server_metadata(
            entry.get("server_metadata"),
            label=f"backup_restore.restores[{index}] ({restore_id})",
            for_restore=True,
            db_type=str(entry.get("db_type") or ""),
        ),
    )


def _check_staging_dirs(jobs: list[ScriptRestore], *, machines: dict[str, str] | None = None,
                        strict: bool = True) -> dict[str, str]:
    """Each cross-machine entry stages into a directory of its own (review 0.25.0, B4.7).

    The copy is a mirror and the prune deletes by age, so two entries sharing - or nesting - one
    `target_backup_dir` on a machine delete each other's files, and a shallow directory (`/`,
    `/data`) takes whatever else lives there. The docs asked operators for this; now it is checked.

    "On a machine", not "on a target": ``machines`` (:func:`_target_machines`) says which machine
    each target instance is on, so two entries restoring onto two instances of one host are held to
    the rule as well.

    An inactive entry that breaks the rule is returned as ``{restore_id: why}``, and where an active
    entry and an inactive one share a directory it is the inactive one that yields
    (:class:`ScriptRestores`). An active one that breaks it raises when ``strict``; otherwise it is
    returned too - and two active entries sharing one directory are both returned: neither runs.
    """
    where = machines or {}

    def machine(item: ScriptRestore) -> str:
        return where.get(item.target_server_id) or item.target_server_id

    unusable: dict[str, str] = {}
    kept: list[tuple[ScriptRestore, str]] = []
    for job in jobs:
        if not job.is_remote:
            continue
        directory = posixpath.normpath(job.target_backup_dir)
        problem = ""
        if len([part for part in directory.split("/") if part]) < 3:
            problem = (
                f"{job.restore_id}: target_backup_dir {job.target_backup_dir!r} is too shallow - the "
                f"staging copy deletes what it does not recognise there. Use a directory of its own, "
                f"at least three levels deep (e.g. /opt/db_ops/restore_staging/{job.restore_id}).")
        while not problem:
            clash = next(((other, held) for other, held in kept
                          if machine(other) == machine(job)
                          and (directory == held or directory.startswith(held + "/")
                               or held.startswith(directory + "/"))), None)
            if clash is None:
                break
            other, held = clash
            place = (job.target_server_id if other.target_server_id == job.target_server_id
                     else f"{machine(job)}, the machine both {other.target_server_id} and "
                          f"{job.target_server_id} are on")
            shared = (
                f"{job.restore_id} and {other.restore_id} stage into {directory} and {held} on "
                f"{place}: one directory holds the other, so each run would delete the "
                f"other's files. Give every restore its own target_backup_dir.")
            if job.active and not other.active:
                unusable[other.restore_id] = shared
                kept.remove(clash)
                continue
            if job.active and other.active and not strict:
                unusable[other.restore_id] = shared
                kept.remove(clash)
            problem = shared
        if problem:
            if job.active and strict:
                raise ValueError(problem)
            unusable[job.restore_id] = problem
            continue
        kept.append((job, directory))
    return unusable


def select_due_script_restores(
    *, jobs: list[ScriptRestore], latest_runs: dict[str, Any], now=None, local_now=None
) -> list[ScriptRestore]:
    return [
        item for item in jobs
        if item.active and schedule.is_due(
            job_code=item.job_code, time_window=item.time_window,
            latest_runs=latest_runs, now=now, local_now=local_now,
        )
    ]


def _restore_secrets(job: ScriptRestore, *, data_dir, key, key_base64) -> dict[str, str]:
    """The decrypted store, read only when the entry actually declares env_secrets - so a
    restore with nothing to decrypt still runs on a node without the passphrase."""
    if not job.env_secrets:
        return {}
    from dbabrain.backup_restore.backup import _load_secrets
    return _load_secrets(data_dir=data_dir, key=key, key_base64=key_base64)


def _script_env(job: ScriptRestore, source: BackupTarget,
                *, secrets: dict[str, str] | None = None) -> dict[str, str]:
    env = {
        # The container the backup was taken from, and the one it is being restored into.
        # They are deliberately separate: a restore drill must never write over the source.
        # Empty when the script runs on another machine: the source container does not exist
        # there, so checking for it would fail on a perfectly good restore.
        "SOURCE_CONTAINER": "" if job.is_remote else source.container_name,
        "TARGET_CONTAINER": job.target_container,
        # On a remote target the pieces were transferred here; in place they are the same path.
        "BACKUP_DIR": job.target_backup_dir if job.is_remote else job.backup_dir,
        "RESTORE_ID": job.restore_id,
        # docker: exec into TARGET_CONTAINER. native: run on the host itself (a VM with the
        # engine installed directly), where there is no container to exec into.
        "TARGET_MODE": job.target_mode,
    }
    env.update(job.env)
    if job.landing is not None and not job.landing.all_databases:
        # The script's own input, built from the entry's statement (0.39.0): the names, as it always
        # read them. It restores each under its backup's name - it has no word for another.
        env[restore_landing.SCRIPT_ENV] = ",".join(job.landing.sources)
    # Secrets last: the decryption passphrase reaches the script as an env var, exported ahead
    # of it on the remote side, so it never appears on a command line or in the config file.
    for name, ref in (job.env_secrets or {}).items():
        value = (secrets or {}).get(ref)
        if not value:
            raise ValueError(
                f"{job.restore_id}: env_secrets maps {name} to secret ref '{ref}', which is not "
                f"in the secret store. Add it, or pass --key/--key-base64 so the store can be read."
            )
        env[name] = str(value)
    return env


def _ssh_login(target: BackupTarget, *, data_dir, key, key_base64) -> dict[str, Any]:
    """The login a ``common.cli`` copy command opens its session with: resolved here, handed there.

    ``common`` reads no configuration, so the secret ref and the key name stop at this line. Nor does
    it guess what it reached: a machine whose inventory record says ``platform: windows`` is said to
    be one (0.39.0) - its staging is a drive path, its commands PowerShell, and no ``cat`` writes there.
    """
    from dbabrain.lib.data_sources import resolve_ssh_key, resolve_ssh_password

    login: dict[str, Any] = {"host": target.host, "port": target.port, "username": target.username}
    if str(getattr(target, "platform", "") or "").strip().lower() == windows_target.PLATFORM:
        login["platform"] = windows_target.PLATFORM
    if str(getattr(target, "access", "") or "").strip().lower() == "winrm":
        # A Windows host reached by WinRM alone (1.510): stated, as the platform is - the staging
        # commands open PowerShell remoting for it, and a key is an SSH idea it never carries.
        login["method"] = "winrm"
        if getattr(target, "ssl", False):
            login["ssl"] = True
    key_filename = resolve_ssh_key(target.key_file, data_dir) if target.key_file else None
    if key_filename:
        login["key_file"] = str(key_filename)
        from dbabrain.lib.data_sources import with_key_passphrase

        with_key_passphrase(login, data_dir=data_dir)
    else:
        login["password"] = resolve_ssh_password(
            password=None, password_ref=target.password_ref,
            key=key, key_base64=key_base64, data_dir=data_dir,
        )
    return login


def _chain_databases(job: Any) -> dict[str, list[str]]:
    """``{"databases": [...]}`` for the copy's chain when the entry names the databases it restores.

    0.39.0 (1.362): the folder holds every database its server backs up, and the copy took them all
    whatever the entry restored - copied, and from an encrypted repository decrypted, for nothing; a
    point in time refused the whole copy when a database nobody asked for had no full before the
    moment. With ``restore_all_databases`` every database is the restore's, and nothing is narrowed.
    """
    landing = getattr(job, "landing", None)
    if landing is None or landing.all_databases:
        return {}
    return {"databases": list(landing.sources)}


def plan_transfer(
    job: ScriptRestore,
    *,
    source: BackupTarget,
    target: BackupTarget,
    data_dir=None,
    key=None,
    key_base64=None,
    point_in_time: str = "",
    catalog: Any = None,
) -> dict[str, Any]:
    """What :func:`transfer_backup_to_target` would copy onto the target, and whether it fits - read only.

    0.39.0 (1.356). A restore's dry run planned from what was already staged, so on a target nothing
    had been restored to yet it failed listing an empty folder; and ``restore-workflow --dry-run``
    answered ``dry-run`` and nothing else. This reads the chain where the copy would read it - the
    repository for ``restore_from: repository`` - with ``prepare-staging``'s ``plan_only`` (no
    ``chmod`` at the source: a dry run changes nothing there either), names each file with the bytes
    it will have on the target (a ``.age`` by the plain size the store recorded, and a file no
    offload proved as one the restore would refuse), and asks the target, read only, whether the
    staging folder is usable and the files fit.
    """
    from dbabrain.lib.repository_keys import SUFFIX

    proofs: dict[str, dict[str, Any]] | None = None
    source_dir = job.source_backup_host_dir
    if getattr(job, "restore_from", None) == "repository":
        source, source_dir, proofs = _repository_source(job, catalog=catalog, data_dir=data_dir,
                                                         point_in_time=point_in_time)
    source_login = _ssh_login(source, data_dir=data_dir, key=key, key_base64=key_base64)
    target_login = _ssh_login(target, data_dir=data_dir, key=key, key_base64=key_base64)
    window = job.copy_selection == "window"
    request = {"source": source_login, "source_dir": source_dir, "make_readable": False, "plan_only": True,
               **({"window_hours": job.copy_recent_hours} if window and job.copy_recent_hours > 0 else {})}
    recorded: tuple[list[str], str] | None = None
    try:
        # 2.2.0 (1.592): by LSN / SCN from the catalog - for a window with no limit too, as the copy reads it.
        chosen = _position_chain(job, catalog=catalog, point_in_time=point_in_time, from_repository=proofs is not None)
    except CopyNotProvenError as exc:
        return {"reads_from": "the repository" if proofs is not None else "the source server",
                "source_server_id": source.server_id, "source_dir": source_dir,
                "target_server_id": getattr(job, "target_server_id", ""), "target_dir": job.target_backup_dir,
                "include": [], "files": [], "file_count": 0, "bytes": 0, "would_refuse": [str(exc)]}
    if window and job.copy_recent_hours <= 0:
        request["include"] = []
    else:
        if chosen is not None:
            request["include"] = list(chosen.include)
        elif proofs is not None and str(job.db_type).lower() == "oracle":
            # 0.40.0 (1.380): the chain RMAN named at backup time, from the catalog - never asked here.
            recorded = _oracle_recorded_pieces(job, catalog=catalog, point_in_time=point_in_time)
            request["include"] = recorded[0]
        else:
            request["chain"] = {"db_type": job.db_type, "backup_dir": job.backup_dir,
                                "container": source.container_name, "point_in_time": point_in_time,
                                **_chain_databases(job)}
    plan = common_cli.run("prepare-staging", request, stream_stderr=True)
    selected = [(str(item["path"]), int(item.get("size_bytes") or 0)) for item in plan.get("files") or []]
    missing = (_chain_missing(chosen, plan) if chosen is not None
               else _pieces_missing(recorded[0], plan) if recorded else [])
    encrypted = any(rel.endswith(SUFFIX) for rel, _size in selected)
    not_proven: list[str] = []
    incoming: list[tuple[str, int]] = []
    if encrypted:
        from dbabrain.db.repository_encryption_store import RepositoryEncryptionStore
        from dbabrain.lib.config import load_config

        base = str(source_dir).rstrip("/")
        proven = RepositoryEncryptionStore.from_config(load_config()).proven_under(
            repository_server_id=source.server_id, folder=base)
        for rel, size in selected:
            row = proven.get(f"{base}/{rel}")
            if row is None:
                not_proven.append(rel)
                incoming.append((rel[: -len(SUFFIX)] if rel.endswith(SUFFIX) else rel, size))
            else:
                incoming.append((rel[: -len(SUFFIX)], int(row["plain_size_bytes"])))
    else:
        incoming = list(selected)
        if proofs is not None:
            base = str(source_dir).rstrip("/")
            not_proven = [rel for rel, _size in selected
                          if f"{base}/{rel}" not in proofs and rel not in proofs]
    measured: dict[str, Any] = {}
    if incoming:
        measured = common_cli.run("prepare-staging", {
            "target": target_login, "target_dir": job.target_backup_dir, "dry_run": True,
            "incoming": [{"path": rel, "size_bytes": size} for rel, size in incoming],
            "space_check": restore_space.as_request(job.space_check), **_staging_marker(job)},
            stream_stderr=True)
    total = sum(size for _rel, size in incoming)
    room = measured.get("space_check") or {}
    refusals = ([f"{len(missing)} file(s) of the chain read by position not at the source - "
                 f"{', '.join(missing[:5])}: the restore refuses"] if missing and chosen is not None else
                [f"{len(missing)} piece(s) of the recorded RMAN chain not on the repository - "
                 f"{', '.join(missing[:5])}: the restore refuses"] if missing else [])         + ([f"{len(not_proven)} file(s) of the chain no offload proved on the repository - "
                 f"{', '.join(not_proven[:5])}: the restore refuses them"] if not_proven else []) \
        + ([measured["staging"]] if measured.get("refused") else []) \
        + ([str(room.get("detail"))] if room and room.get("ok") is False else []) \
        + (["the chain is empty: nothing to restore from"] if not incoming else [])
    return {
        "reads_from": "the repository" if proofs is not None else "the source server",
        "source_server_id": source.server_id, "source_dir": source_dir,
        "target_server_id": getattr(job, "target_server_id", ""), "target_dir": job.target_backup_dir,
        "include": list(plan.get("include") or []),
        **({"chain_said": recorded[1]} if recorded else {"chain_said": chosen.said} if chosen is not None else {}),
        "files": [{"path": rel, "size_bytes": size} for rel, size in incoming],
        "file_count": len(incoming), "bytes": total,
        # The same test the decryption makes (_stage_decrypted): the target's server_id, or its login's host.
        "encrypted": encrypted, "decrypted_through": ("the repository host" if encrypted and (
            str(getattr(job, "target_server_id", "")) == str(source.server_id)
            or str(target_login.get("host") or "") == str(source_login.get("host") or "")) else
            "this node, streamed to the target" if encrypted else "not encrypted - copied as it is"),
        "already_on_target": measured.get("skipped", 0), "to_copy_bytes": measured.get("pending_bytes", total),
        "staging": measured.get("staging", ""), **({"space_check": room} if room else {}),
        "would_refuse": refusals,
    }


def transfer_backup_to_target(
    job: ScriptRestore,
    *,
    source: BackupTarget,
    target: BackupTarget,
    data_dir=None,
    key=None,
    key_base64=None,
    log=None,
    prune: bool = True,
    point_in_time: str = "",
    catalog: Any = None,
    restore_run_id: int | None = None,
) -> dict[str, Any]:
    """Copy the backup from the source host to the target host before the restore runs.

    This is the copy-backup phase doing real work. In the in-place drill the same directory is
    visible to both ends through a mount and nothing moves; once the target is another machine
    the pieces genuinely have to travel, which is the whole difference between a drill and a
    recovery onto new hardware.

    ``common.cli`` commands, each a step of its own (0.23.0; these since 0.38.0, 1.329):
    ``prepare-staging`` says which parts of the source directory the restore needs (PostgreSQL's
    newest chain, RMAN's own answer for Oracle, SQL Server's chain, everything for a point in time),
    makes the staging folder ready and answers which files still have to travel; ``copy-files``
    carries them, each with its bytes and sha256 stated; ``finish-staging`` gives each its source's
    time and opens the folder for the engine. Nothing in the copy removes anything: what the source
    no longer has is deleted by verified commands (:func:`_clear_absent_at_source`). The app resolves
    the two logins; ``common`` opens the sessions. Progress streams on stderr as it happens (``log``
    is kept for callers and no longer used).

    ``prune=False`` leaves the retention cleanup to the caller: ``restore_by_id`` runs it after the
    restored databases are verified (its DELETE step), as the engine path does.

    Every file goes through the checksum gate (0.34.0, 1.213b, :func:`_copy_gated_between_hosts`);
    a copy that is not proven raises, so no restore runs on it. ``catalog`` records the run (its id
    is answered as ``restore_run_id``, for the caller to close with the restore's outcome).
    ``restore_run_id``: the run its caller opened at step 0 (2.5.0, item 2.2.0.5) - the copy records into it and
    leaves its end to that caller, whose steps are written against it; ``None`` opens one of its own.
    """
    del log
    proofs: dict[str, dict[str, Any]] | None = None
    source_dir = job.source_backup_host_dir
    if getattr(job, "restore_from", None) == "repository":
        source, source_dir, proofs = _repository_source(job, catalog=catalog, data_dir=data_dir,
                                                         point_in_time=point_in_time)
    source_login = _ssh_login(source, data_dir=data_dir, key=key, key_base64=key_base64)
    target_login = _ssh_login(target, data_dir=data_dir, key=key, key_base64=key_base64)
    window = job.copy_selection == "window"
    request = {
        "source": source_login, "source_dir": source_dir,
        "target": target_login, "target_dir": job.target_backup_dir,
        # A server's own backup folder may hold a file its login cannot read yet (a live archivelog
        # job writes 0640), so the copy may open it. The repository's files are the offload's, proven
        # and readable by its login: a restore never changes their modes (0.39.0, 1.369 - it ran a
        # sudo chmod over the repository folder on every restore, and where sudo wanted a password
        # each one left two errors in that host's journal).
        "make_readable": proofs is None,
        "space_check": restore_space.as_request(job.space_check),
        # The chain AND every file of the window: never fewer backups than `chain` copies.
        **({"window_hours": job.copy_recent_hours} if window and job.copy_recent_hours > 0 else {}),
        **_staging_marker(job),
    }
    # The chain read by position, for a window with no limit too: the copy then takes the whole folder, and the chain
    # still says which of its files the restore applies - the ones a run counts as restored (2.2.0, 1.592).
    chosen = _position_chain(job, catalog=catalog, point_in_time=point_in_time, from_repository=proofs is not None)
    if window and job.copy_recent_hours <= 0:
        # A window with no limit is the whole directory - and the chain must still be in it.
        plan = common_cli.run("prepare-staging", {**request, "include": [], "plan_only": True}, stream_stderr=True)
        missing = _chain_missing(chosen, plan) if chosen is not None else []
        if missing:
            raise CopyNotProvenError(
                f"{job.label}: {len(missing)} file(s) of the chain read by position are not at "
                f"{source.server_id}:{source_dir} - {', '.join(missing[:5])}. Nothing was copied.")
    elif chosen is not None:
        # 2.2.0 (1.592): the files the catalog's LSN / SCN positions name - stated, never read again from names
        # or from the files' times; a file of them the source does not hold refuses the copy.
        plan = common_cli.run("prepare-staging", {**request, "plan_only": True, "include": list(chosen.include)},
                              stream_stderr=True)
        missing = _chain_missing(chosen, plan)
        if missing:
            raise CopyNotProvenError(
                f"{job.label}: {len(missing)} file(s) of the chain read by position are not at "
                f"{source.server_id}:{source_dir} - {', '.join(missing[:5])}. Nothing was copied.")
    elif proofs is not None and str(job.db_type).lower() == "oracle":
        # 0.40.0 (1.380): from the repository the chain is the one RMAN named at backup time, read
        # from the catalog; a piece of it the repository does not hold refuses the copy.
        pieces, _said = _oracle_recorded_pieces(job, catalog=catalog, point_in_time=point_in_time)
        plan = common_cli.run("prepare-staging", {**request, "plan_only": True, "include": pieces},
                              stream_stderr=True)
        missing = _pieces_missing(pieces, plan)
        if missing:
            raise CopyNotProvenError(
                f"{job.label}: {len(missing)} piece(s) of the RMAN chain recorded at backup time are not on the "
                f"repository {source.server_id}:{source_dir} - {', '.join(missing[:5])}. Nothing was copied.")
    else:
        # The chain is read once, with the plan (RMAN's preview is not cheap), and stated from then on.
        plan = common_cli.run("prepare-staging", {**request, "plan_only": True, "chain": {
            "db_type": job.db_type, "backup_dir": job.backup_dir,
            "container": source.container_name, "point_in_time": point_in_time,
            # Oracle installed on the source host itself (2.2, 1.608): RMAN is asked there, with its home.
            "oracle_home": getattr(source, "oracle_home", "") or "",
            **_chain_databases(job)}}, stream_stderr=True)
    include = list(plan.get("include") or [])
    request["include"] = include
    if proofs is not None:
        # 0.37.0: a repository copy kept ENCRYPTED (offload_encrypt) is decrypted on its way here.
        decrypted = _stage_decrypted(job, request, source=source, source_login=source_login,
                                     target_login=target_login, key=key, key_base64=key_base64,
                                     catalog=catalog, plan=plan, chain=chosen.paths if chosen is not None else None,
                                     restore_run_id=restore_run_id)
        if decrypted is not None:
            decrypted["include"] = include
            decrypted["copy_selection"] = job.copy_selection
            if chosen is not None:
                decrypted["chain_said"] = chosen.said
                decrypted["chain_members"] = list(chosen.members)
            pruned = (prune_staged_backups(job, target=target, data_dir=data_dir, key=key, key_base64=key_base64,
                                           catalog=catalog)
                      if prune else {"ran": False, "reason": "left to the caller", "pruned": 0,
                                     "retention_seconds": int(job.cleanup_retention or 0)})
            decrypted["pruned"] = pruned.get("pruned", 0)
            decrypted["retention_seconds"] = pruned.get("retention_seconds", 0)
            return decrypted
    out = _copy_gated_between_hosts(job, request, source=source, target=target, catalog=catalog, proofs=proofs,
                                    plan=plan, chain=chosen.paths if chosen is not None else None,
                                    restore_run_id=restore_run_id)
    if proofs is not None:
        out["restore_from"] = "repository"
        out["repository_server_id"] = source.server_id
        out["repository_dir"] = source_dir
    out["include"] = include
    out["copy_selection"] = job.copy_selection
    if chosen is not None:
        out["chain_said"] = chosen.said
        out["chain_members"] = list(chosen.members)
    pruned = (prune_staged_backups(job, target=target, data_dir=data_dir, key=key,
                                   key_base64=key_base64, catalog=catalog)
              if prune else {"ran": False, "reason": "left to the caller", "pruned": 0,
                             "retention_seconds": int(job.cleanup_retention or 0)})
    out["pruned"] = pruned.get("pruned", 0)
    out["retention_seconds"] = pruned.get("retention_seconds", 0)
    return out




class CopyNotProvenError(errors.Refused):
    """A host-to-host copy the checksum gate could not prove; the restore is not run on it."""


def chain_positions(relatives: list[str], chain: tuple[str, ...] | None) -> list[int | None]:
    """Each copied file's place in the chain the restore applies, by its path under the backup folder (a ``.age``
    by its plain name) - ``None`` for a file copied and never applied: one a window added, or one the chain read by
    position left out (2.2.0, 1.592). A run counts as restored only the files it applied (the operator, 2026-12-14:
    drill 5 of ORD 531 counted a log SQL Server refused as too early, because it had been copied). With no chain
    read by position (an Oracle ``imp`` dump) every file copied is the restore's, in the order copied."""
    from dbabrain.lib.repository_keys import SUFFIX

    if chain is None:
        return list(range(1, len(relatives) + 1))
    order = {path.strip("/"): index for index, path in enumerate(chain, start=1)}

    def place(rel: str) -> int | None:
        plain = rel.replace("\\", "/").strip("/")
        plain = plain[: -len(SUFFIX)] if plain.endswith(SUFFIX) else plain
        if plain in order:
            return order[plain]
        # A base backup is chosen as its folder: a file under it is the folder's.
        parts = plain.split("/")
        return next((order[head] for n in range(len(parts) - 1, 0, -1)
                     if (head := "/".join(parts[:n])) in order), None)

    return [place(rel) for rel in relatives]


def _record_decrypted(job: Any, catalog: Any, *, source_server_id: str, source_dir: str, target_dir: str,
                      files: list[dict[str, Any]], chain: tuple[str, ...] | None = None,
                      restore_run_id: int | None = None) -> int | None:
    """One restore run and one proven run file per decrypted file - what the staging cleanup deletes by.

    Until 0.38.0 a decrypted staging left no record: its files were on the target with nothing in the
    catalog saying what they were, and the cleanup's ``find -delete`` did not ask. A verified delete
    does (1.329) - a staged file with no recorded facts is kept and named - so each file is recorded
    here with the bytes and sha256 ``fetch-decrypted-file`` / ``decrypt-on-host`` proved on arrival.
    ``None`` without a catalog (a call made by hand): the files are then the operator's to clear.
    """
    if catalog is None or not files:
        return None
    import socket

    from dbabrain.lib.version import __version__

    integrity = restore_integrity.require_restore_integrity(
        {"integrity": job.integrity.as_record()} if job.integrity else {}, label=f"restore_id={job.label}")
    if restore_run_id is not None:
        # The run step 0 opened (2.2.0.5): its steps are written against it, so the copy records there.
        run_id = int(restore_run_id)
        catalog.set_restore_run(run_id, phase="copying", target_folder=target_dir)
    else:
        run_id = catalog.start_restore_run(
            action=restore_integrity.ACTION_COPY_ONLY
            if getattr(job, "action", None) == restore_integrity.ACTION_COPY_ONLY
            else restore_integrity.ACTION_RESTORE, restore_id=job.restore_id, source_server_id=job.server_id,
            target_server_id=job.target_server_id, target_folder=target_dir,
            copy_max_retry=integrity.copy_max_retry, phase="copying", tier=getattr(job, "tier", None),
            node_host=socket.gethostname(), app_version=__version__)
    # Each decrypted file tied to the backup file it IS (0.39.0): the plain name is the backup's own,
    # so the catalog knows it by the SOURCE server and that name. Without the tie the backup's row
    # never said a restore had used it - `_mark_used` follows file_id - and a page could not show
    # which restore a file went into (the operator, 2026-11-13).
    try:
        known = catalog.backup_file_facts(
            server_id=job.server_id, file_names=sorted({restore_integrity.catalog_name(str(one["path"])) for one in files}))
    except Exception:  # noqa: BLE001 - the tie is evidence, not a condition of the restore
        known = {}
    relatives = [str(one["path"])[len(target_dir) + 1:] if str(one["path"]).startswith(target_dir + "/")
                 else posixpath.basename(str(one["path"])) for one in files]
    for position, one, relative in zip(chain_positions(relatives, chain), files, relatives):
        target_path = str(one["path"])
        fact = known.get(restore_integrity.catalog_name(target_path)) or {}
        catalog.add_run_file(
            restore_run_id=run_id, source_server_id=source_server_id, target_server_id=job.target_server_id,
            **({"file_id": fact["file_id"], "database_name": str(fact.get("database_name") or ""),
                "backup_taken_at": fact.get("backup_ended_at")} if fact else {}),
            engine=str(job.db_type or "").lower(), file_name=posixpath.basename(target_path),
            file_type=str(fact.get("file_type") or "") or _script_file_type(job.db_type, relative),
            # The source is the encrypted copy on the repository; what is held is the PLAIN file's hash,
            # which is what both ends were proven against.
            source_path=f"{source_dir}/{relative}", target_path=target_path,
            source_host_path=f"{source_dir}/{relative}", target_host_path=target_path,
            chain_position=position, copy_max_retry=integrity.copy_max_retry,
            size_source_bytes=int(one["size_bytes"]), size_target_bytes=int(one["size_bytes"]),
            checksum_source_before_copy=str(one["sha256"]), checksum_target_after_copy=str(one["sha256"]),
            target_on_disk=1, target_checksum_matches=1, verdict="match")
    catalog.set_restore_run(run_id, phase="verified", chain_files=len(files), files_matched=len(files))
    return run_id


def _stage_decrypted(job: Any, request: dict[str, Any], *, source: BackupTarget, source_login: dict[str, Any],
                     target_login: dict[str, Any], key: Any, key_base64: Any,
                     catalog: Any = None, plan: dict[str, Any] | None = None,
                     chain: tuple[str, ...] | None = None,
                     restore_run_id: int | None = None) -> dict[str, Any] | None:
    """The chain's ``.age`` files, decrypted on their way from the repository to the target (0.37.0).

    ``None`` when the chain on the repository holds no ``.age`` file - an unencrypted copy goes the
    usual way (prepare-staging, copy-files, the checksum gate). Otherwise EVERY file of the chain must be a
    proven encrypted file the store recorded (``repository_encrypted_files``): one that is not - a
    file nobody encrypted, a copy cut short, a stray - refuses the restore by name, as an
    uncatalogued file on the repository always has. Each goes through ``fetch-decrypted-file``: the
    ``.age`` held to the bytes and sha256 measured when it was encrypted, decrypted with the key it
    was encrypted for (an expired key still decrypts), the plaintext held to the plain file's bytes
    and sha256, and laid down under its plain name in the same layout - so the restore script reads
    the staging folder exactly as it reads one copied from the server.
    """
    from dbabrain.db.repository_encryption_store import RepositoryEncryptionStore
    from dbabrain.lib.config import load_config
    from dbabrain.lib.repository_keys import SUFFIX
    from dbabrain.lib.secret_text import resolve_cli_key, resolve_key

    if plan is None:
        plan = common_cli.run("prepare-staging", {**request, "plan_only": True}, stream_stderr=True)
    selected = [str(item["path"]) for item in plan.get("files") or []]
    if not any(rel.endswith(SUFFIX) for rel in selected):
        return None
    source_dir = str(request.get("source_dir") or "").rstrip("/")
    target_dir = job.target_backup_dir.rstrip("/")
    store = RepositoryEncryptionStore.from_config(load_config())
    proven = store.proven_under(repository_server_id=source.server_id, folder=source_dir)
    unknown = [rel for rel in selected if f"{source_dir}/{rel}" not in proven]
    if unknown:
        raise CopyNotProvenError(
            f"{job.label}: on the repository, {len(unknown)} file(s) of the chain are not proven encrypted "
            f"copies - {', '.join(unknown[:5])} - nothing is restored from a file no offload recorded.")
    passphrase = resolve_cli_key(key, key_base64) or resolve_key()
    transfer = _transfer_of(job)
    # The target is the repository host itself (a drill there): decrypted where it lies, the bytes
    # never leave the machine (0.37.0, the operator: *why copy to my PC - restore directly*).
    on_host = str(getattr(job, "target_server_id", "")) == str(source.server_id) or (
        str(target_login.get("host") or "") == str(source_login.get("host") or ""))
    # The staging made ready before the first file is decrypted, as a plain copy's is (0.39.0, 1.355):
    # this path skipped it, so no room was checked, no marker written (the cleanup then kept the
    # folder) and the engine's access never opened. The plain names and bytes are the store's.
    staging = common_cli.run("prepare-staging", {
        "target": target_login, "target_dir": target_dir,
        "incoming": [{"path": rel[: -len(SUFFIX)], "size_bytes": int(proven[f"{source_dir}/{rel}"]["plain_size_bytes"])}
                     for rel in selected],
        "space_check": request.get("space_check"),
        **({"staging_marker": request["staging_marker"]} if request.get("staging_marker") else {})},
        stream_stderr=True)
    # A failed restore is continued (0.39.0, 1.372): a plain file a previous run of this restore
    # already laid down is not decrypted again. "Already there" is proven, not assumed - the staging
    # says which files it holds at their plain size, and each of those is hashed where it lies and
    # held to the plaintext's sha256 the store recorded; anything else is decrypted over it.
    staged = _already_decrypted(
        staging, target_login=target_login, target_dir=target_dir, timeout=int(job.hash_timeout_seconds),
        expected={rel[: -len(SUFFIX)]: proven[f"{source_dir}/{rel}"] for rel in selected})
    identities: dict[int, str] = {}
    files, plain_bytes = [], 0
    for rel in selected:
        row = proven[f"{source_dir}/{rel}"]
        key_id = int(row["key_id"])
        plain_rel = rel[: -len(SUFFIX)]
        if plain_rel in staged:
            files.append({"path": f"{target_dir}/{plain_rel}", "size_bytes": int(row["plain_size_bytes"]),
                          "sha256": str(row["plain_sha256"]), "key_id": key_id, "already_staged": True})
            continue
        if key_id not in identities:
            identities[key_id] = store.identity(key_id, passphrase=passphrase)
        if on_host:
            # One file's decryption is part of the staging copy: its limit is the entry's (1.518 phase 4).
            answer = common_cli.run("decrypt-on-host", {
                "timeout_seconds": int(job.staging_copy_timeout_seconds),
                "host": {"runtime": "linux", "access": "ssh", **source_login},
                "path": f"{source_dir}/{rel}",
                "size_bytes": int(row["encrypted_size_bytes"]), "sha256": str(row["encrypted_sha256"]),
                "target_path": f"{target_dir}/{plain_rel}", "file_name": posixpath.basename(plain_rel),
                "must_be_under": target_dir,
                "plain_size_bytes": int(row["plain_size_bytes"]), "plain_sha256": str(row["plain_sha256"]),
                "identity": identities[key_id], "overwrite": True}, stream_stderr=True)
            # Deleted later by the catalog's facts (1.510, G-04): the decryption refused any other bytes.
            files.append({"path": answer["target_path"], "size_bytes": int(row["plain_size_bytes"]),
                          "sha256": str(row["plain_sha256"]).lower(), "key_id": key_id,
                          "decrypted_on": "the repository host"})
            plain_bytes += int(answer["plain_size_bytes"])
            continue
        answer = common_cli.run("fetch-decrypted-file", {
            "source": source_login, "path": f"{source_dir}/{rel}",
            "size_bytes": int(row["encrypted_size_bytes"]), "sha256": str(row["encrypted_sha256"]),
            "target": target_login, "target_path": f"{target_dir}/{plain_rel}",
            "file_name": posixpath.basename(plain_rel),
            "plain_size_bytes": int(row["plain_size_bytes"]), "plain_sha256": str(row["plain_sha256"]),
            "identity": identities[key_id], "transfer": transfer, "stall_seconds": int(job.staging_stall_seconds),
            # One file's fetch is part of the staging copy: its limit is the entry's (1.518).
            "timeout_seconds": int(job.staging_copy_timeout_seconds),
            # The staging folder is the restore's own: a file a previous drill left there is replaced.
            "overwrite": True}, stream_stderr=True, timeout_seconds=int(job.staging_copy_timeout_seconds) + 60)
        files.append({"path": answer["target_path"], "size_bytes": int(row["plain_size_bytes"]),
                      "sha256": str(row["plain_sha256"]).lower(), "key_id": key_id})
        plain_bytes += int(answer["plain_size_bytes"])
    # The engine's own uid reads the staging (a SQL Server container runs as 10001): the access a plain
    # copy's finish-staging opens, opened here too - and each file given its backup's time, as a plain
    # copy keeps its source's (0.39.0). Dated by the decryption, a PostgreSQL base backup's manifest
    # read as finished after any moment before the restore, and a point in time found "no base backup"
    # (the PIT test on the lab host, 2026-11-14: decrypted 07:24Z, the moment asked 07:21:15Z, the full of
    # 05:55Z). SQL Server dates by the file's name and did not see it.
    times = _backup_times(catalog, [proven[f"{source_dir}/{rel}"].get("file_id") for rel in selected])
    finished = common_cli.run("finish-staging", {
        "target": target_login, "target_dir": target_dir,
        "files": [{"path": rel[: -len(SUFFIX)],
                   "mtime": times.get(proven[f"{source_dir}/{rel}"].get("file_id"))} for rel in selected],
        "open_for_engine": True}, stream_stderr=True)
    # Recorded (0.38.0): the staging cleanup deletes a staged file only by facts the catalog holds.
    restore_run_id = _record_decrypted(job, catalog, source_server_id=source.server_id, source_dir=source_dir,
                                       target_dir=target_dir, files=files, chain=chain, restore_run_id=restore_run_id)
    # The keys every copy answers with (copied, bytes_copied, skipped) - the restore's own phases read
    # them; without them the drill of 2026-11-10 failed "'copied'" after a decryption that worked.
    decrypted_now = len(files) - len(staged)
    return {"restore_from": "repository", "repository_server_id": source.server_id, "repository_dir": source_dir,
            "copied": decrypted_now, "bytes_copied": plain_bytes, "skipped": len(staged),
            # One name for one fact (2.2, 1.627): `files_decrypted` and `bytes` repeated `copied` and
            # `bytes_copied`, and `transfer` was the copy's `copy_mode` under another name.
            "encrypted": True, "files": files,
            "copy_mode": "on the repository host" if on_host else transfer, "restore_run_id": restore_run_id,
            "space_check": staging.get("space_check"), "opened_for_engine": finished.get("opened_for_engine")}


def _backup_times(catalog: Any, file_ids: list[Any]) -> dict[Any, int]:
    """``file_id`` -> its backup's finish as epoch seconds, for ``finish-staging``; empty without a
    catalog (a call made by hand) or when it cannot be read - the file is then dated by its decryption,
    as before, and the restore still runs."""
    from dbabrain.lib.coerce import as_epoch

    if catalog is None:
        return {}
    try:
        ended = catalog.backup_ended_at_of([one for one in file_ids if one is not None])
    except Exception:  # noqa: BLE001 - a time is evidence for the plan, never a condition of the copy
        return {}
    return {file_id: int(epoch) for file_id, text in ended.items()
            if (epoch := as_epoch(text)) is not None}


def _already_decrypted(staging: dict[str, Any], *, target_login: dict[str, Any], target_dir: str,
                       expected: dict[str, Any], timeout: int) -> set[str]:
    """The plain files of ``expected`` the staging already holds AS the plaintext the store recorded.

    ``staging`` is ``prepare-staging``'s answer: ``pending`` names what is not there at its plain
    size. The rest are hashed on the target (``file-checksum``) and kept only when the sha256 is the
    recorded plaintext's - the same proof a fresh decryption ends with. An answer without ``pending``,
    a hash that cannot be read, a file that differs: decrypted again, never trusted.
    """
    if not isinstance(staging.get("pending"), list):
        return set()
    pending = {str(item.get("path") or "") for item in staging["pending"]}
    there = [rel for rel in expected if rel not in pending]
    if not there:
        return set()
    try:
        answer = common_cli.run("file-checksum", {"host": _ssh_host_block(target_login),
                                                  "paths": [f"{target_dir}/{rel}" for rel in there],
                                                  "timeout_seconds": timeout}, timeout_seconds=timeout + 60)
        found = {str(one.get("path") or ""): (str(one.get("sha256") or "").lower(), one.get("size_bytes"))
                 for one in answer.get("files") or []}
    except Exception:  # noqa: BLE001 - what cannot be proven is decrypted again
        return set()
    kept = set()
    for rel in there:
        sha, size = found.get(f"{target_dir}/{rel}", ("", None))
        row = expected[rel]
        if sha and sha == str(row["plain_sha256"]).lower() and (size is None or int(size) == int(row["plain_size_bytes"])):
            kept.add(rel)
    return kept


def _transfer_of(job: Any) -> str:
    """The transfer the source's backup entry states for its repository (offload_transfer)."""
    from dbabrain.backup_restore.backup import load_backup_jobs

    for backup in load_backup_jobs(getattr(job, "config_path", None) or None):
        offload = getattr(backup, "offload", None)
        if backup.server_id == job.server_id and offload is not None and offload.enabled:
            return offload.transfer
    raise CopyNotProvenError(f"{job.label}: no backup entry of {job.server_id} offloads to a repository - "
                             "its offload_transfer says how a repository copy travels.")


# The engines a restore reads from the repository: one definition, in lib (the runbook says the rule too).
from dbabrain.lib.restore.kind import REPOSITORY_ENGINES  # noqa: E402 - re-exported where it always lived
from dbabrain.lib.declared import declared


def _oracle_recorded_pieces(job: Any, *, catalog: Any, point_in_time: str) -> tuple[list[str], str]:
    """The RMAN pieces an Oracle restore from the repository copies, and the sentence saying which
    (0.40.0, 1.380): chosen by ``lib.restore.oracle_chain`` from the chains recorded at backup time."""
    from dbabrain.lib.restore import oracle_chain
    from dbabrain.lib.restore.moment import parse_moment

    if catalog is None:
        raise CopyNotProvenError(f"{job.label}: an Oracle restore from the repository reads the RMAN chain the "
                                 "backup catalog recorded, and no catalog is open.")
    runs, files = catalog.oracle_chain_rows(server_id=job.server_id)
    moment = parse_moment(point_in_time) if point_in_time else None
    try:
        if getattr(job, "oracle_restore_method", "") == "imp":
            # An export's dump (2.1, G-26): one whole file, the newest one taken by the moment.
            chosen = oracle_chain.choose_export(runs, files, point_in_time=moment, server_id=job.server_id)
        else:
            chosen = oracle_chain.choose(oracle_chain.runs_from_rows(runs, files), point_in_time=moment,
                                         server_id=job.server_id)
    except oracle_chain.ChainNotRecorded as exc:
        raise CopyNotProvenError(f"{job.label}: {exc}") from exc
    return list(chosen.pieces), chosen.said


#: The engines whose restore copies the files their catalog positions name (2.2.0, 1.592).
POSITION_ENGINES = ("postgresql", "postgres", "oracle", "sqlserver", "mssql")


def _position_chain(job: Any, *, catalog: Any, point_in_time: str, from_repository: bool) -> Any:
    """The files a PostgreSQL / Oracle RMAN / SQL Server restore copies, chosen by LSN / SCN from the catalog (2.2.0,
    1.592) - a ``lib.restore.position_chain.Chosen``; ``None`` only for an Oracle ``imp`` dump (its own rule). SQL
    Server joined them the same day, at the operator's word, after drill 5 of ORD 531 copied a log by its name that
    ended where its differential ended. Nothing falls back (the operator, 2026-12-14: *never
    a fallback in dbabrain*): no catalog, a file of the chain with no position, or a chain that cannot restore what
    was asked raises :class:`CopyNotProvenError`, and nothing is copied.

    The operator, 2026-12-12 and 2026-12-14: *the catalog holds the positions*, and *it must run by LSN, not by
    the time of the backup*. Until then a PostgreSQL restore took ``wal/`` whole and an Oracle point in time the
    whole folder - 17,058 segments, 286 GB, where about sixty were replayed (ORD 531, drill #2)."""
    from dbabrain.lib.restore import position_chain
    from dbabrain.lib.restore.moment import parse_moment

    engine = str(getattr(job, "db_type", "") or "").strip().lower()
    if engine not in POSITION_ENGINES or getattr(job, "oracle_restore_method", "") == "imp":
        return None
    read = getattr(catalog, "position_rows", None)
    if read is None:
        raise CopyNotProvenError(f"{job.label}: a {engine} restore copies the chain the backup catalog's positions "
                                 "name, and no catalog is open. Nothing was copied.")
    name = {"postgres": "postgresql", "mssql": "sqlserver"}.get(engine, engine)
    files, runs = read(server_id=job.server_id, engine=name)
    moment = parse_moment(point_in_time) if point_in_time else None
    where = position_chain.REPOSITORY if from_repository else position_chain.SERVER
    try:
        chosen = position_chain.choose(name, files, runs, moment=moment, where=where, server_id=job.server_id,
                                       root=str(getattr(job, "source_backup_host_dir", "") or ""),
                                       databases=_chain_databases(job).get("databases") or ())
    except (position_chain.ChainNotPlaced, position_chain.ChainRefused) as exc:
        raise CopyNotProvenError(f"{job.label}: {exc}") from exc
    print(f"{job.label}: the copy takes the chain read by position - {chosen.said}", file=sys.stderr, flush=True)
    return chosen


def _chain_missing(chosen: Any, plan: dict[str, Any]) -> list[str]:
    """The files of a chain read by position that the source's plan does not hold."""
    from dbabrain.lib.restore import position_chain

    return position_chain.missing(chosen, [str(item.get("path") or "") for item in plan.get("files") or []])


def _pieces_missing(pieces: list[str], plan: dict[str, Any]) -> list[str]:
    """The recorded pieces no file of the repository's plan answers - a ``.age`` answers its plain name."""
    from dbabrain.lib.repository_keys import SUFFIX

    found = set()
    for item in plan.get("files") or []:
        name = str(item.get("path") or "").replace("\\", "/").rsplit("/", 1)[-1]
        found.add(name[: -len(SUFFIX)] if name.endswith(SUFFIX) else name)
    return [piece for piece in pieces if piece not in found]


def _repository_source(job: Any, *, catalog: Any, data_dir: Any,
                       point_in_time: str = "") -> tuple[BackupTarget, str, dict[str, Any]]:
    """``restore_from: repository`` (0.34.0): the repository host as the copy's source, the folder there
    that stands for the entry's ``source_backup_host_dir``, and every repository file's offload proof.

    For Oracle the folder is the one holding the chain this restore reads (1.402): its pieces are
    known before the copy, from the chain recorded at backup time, and only their copies decide."""
    from dbabrain.backup_restore.backup import resolve_ssh_target
    from dbabrain.backup_restore.offload import OffloadRefused, repository_source

    engine = str(job.db_type or "").lower()
    if engine not in REPOSITORY_ENGINES:
        raise CopyNotProvenError(f"{job.label}: restore_from repository reads {', '.join(REPOSITORY_ENGINES)} "
                                 f"backups; {engine} is not built (RMAN catalogs its own pieces).")
    if catalog is None:
        raise CopyNotProvenError(f"{job.label}: restore_from repository reads the backup catalog - where each "
                                 "copy is and what it was proven as - and no catalog is open.")
    names = None
    if engine == "oracle":
        chosen = _position_chain(job, catalog=catalog, point_in_time=point_in_time, from_repository=True)
        names = (set(chosen.paths) if chosen is not None
                 else set(_oracle_recorded_pieces(job, catalog=catalog, point_in_time=point_in_time)[0]))
    try:
        server_id, folder = repository_source(
            catalog.repository_locations(server_id=job.server_id, under=job.source_backup_host_dir),
            job.source_backup_host_dir, names=names)
    except OffloadRefused as exc:
        if names is None or "places" not in str(exc):
            raise
        # The one way an Oracle chain lands in two folders: begun before 0.40.0 named its database by its
        # SID (1.387) - the copies before it are under `database`. A level 0 starts a chain in one place.
        raise OffloadRefused(f"{exc} The chain was begun before its database was named by its SID (0.40.0): "
                             "take a level 0, then restore from it.") from exc
    repository = resolve_ssh_target(server_id, label=f"{job.label} repository", data_dir=data_dir)
    proofs = catalog.repository_proofs(server_id=job.server_id, repository_server_id=server_id)
    return repository, folder, proofs


def _ssh_host_block(login: dict[str, Any]) -> dict[str, Any]:
    """``file-checksum``'s ``host`` for a machine reached over SSH - the login the staging copy uses.

    Its runtime is the login's platform: ``windows`` for a Windows host (PowerShell over Windows OpenSSH
    - hashing, listing and the verified deletes all speak it), ``linux`` otherwise. Its access is the
    login's method: ``winrm`` for a Windows host reached by WinRM alone (1.510), ``ssh`` otherwise.
    """
    block = {name: value for name, value in login.items() if name not in ("platform", "method")}
    access = str(login.get("method") or "ssh").strip().lower()
    return {"runtime": windows_target.PLATFORM if _is_windows_login(login) else "linux", "access": access, **block}


def _is_windows_login(login: dict[str, Any]) -> bool:
    return str((login or {}).get("platform") or "").strip().lower() == windows_target.PLATFORM


#: A staged file's ``file_type`` from its place in the layout - one reading, in ``lib.integrity``, shared
#: with ``catalog-backfill`` (0.35.0, 1.215), which types the same files the same way.
_script_file_type = restore_integrity.script_file_type


def _copy_gated_between_hosts(job: ScriptRestore, request: dict[str, Any], *, source: BackupTarget,
                              target: BackupTarget, catalog: Any = None,
                              proofs: dict[str, dict[str, Any]] | None = None,
                              plan: dict[str, Any] | None = None,
                              chain: tuple[str, ...] | None = None,
                              restore_run_id: int | None = None) -> dict[str, Any]:
    """A staging filled by ``copy-files`` and held to the checksum gate (0.34.0, 1.213b; 0.38.0, 1.329).

    1. ``prepare-staging`` with ``plan_only``: the files the request selects, read from the source.
    2. :func:`copy_gate.copy_verified_batch` over them: the sources hashed on the source host, the
       targets on the target, in one ``file-checksum`` call each per round.
    3. Each round is ``prepare-staging`` (the request as asked, plus ``replace`` naming the files the
       gate wants copied again, so a same-size copy with other bytes travels), then ONE ``copy-files``
       for what it answers as pending - every file with the size and sha256 the source was just
       hashed to, written over the staged name only when they hold - then ``finish-staging`` (the
       files' times, the engine's access). The copy is lazy: the gate asks for files one by one, and
       they travel together when it hashes the round. A file ``copy-files`` could not land is that
       file's attempt spent - the gate finds its target not proven - never the round's failure, and
       what the round said about it is the attempt's text. A round that could not run at all is an
       attempt spent for each of its files, with its error; a round that was REFUSED ("will not
       fit", a folder that is not dbabrain's) ends the run with that sentence - the next round
       would be refused the same way, one retry interval later.

    Only the plan's files travel: ``prepare-staging`` reads the source again each round, and the
    request's patterns may match a file written since (a WAL segment archived meanwhile). The gate
    holds the plan's files, so that one stays at the source - never staged unproven - and the answer
    names it (``written_after_the_plan``).

    A run whose files are all on the target already still makes one round, for what it does besides
    copying: the marker, opening the folder for the engine, and naming what the staging holds that
    the source no longer has. Anything not proven raises :class:`CopyNotProvenError`.

    4. What the source no longer has (0.38.0, 1.329): the copy used to remove it, as a mirror - now
       it names it, and :func:`_clear_absent_at_source` deletes each file by a verified command and
       each emptied folder by ``delete-empty-folder``. One left behind stops the restore.
    """
    from dbabrain.backup_restore import copy_gate

    integrity = restore_integrity.require_restore_integrity(
        {"integrity": job.integrity.as_record()} if job.integrity else {}, label=f"restore_id={job.label}")
    source_dir = str(request.get("source_dir") or job.source_backup_host_dir).rstrip("/")
    target_dir = job.target_backup_dir.rstrip("/")
    if proofs is not None:
        # From the repository, only what an offload proved: anything else there - a copy cut short,
        # a stray file - is refused, never restored (the entry's own uncatalogued choice is for its
        # server, where every file was written by a backup).
        from dataclasses import replace as _replace

        integrity = _replace(integrity, uncatalogued="refuse")
    if plan is None:
        plan = common_cli.run("prepare-staging", {**request, "plan_only": True}, stream_stderr=True)
    selected = [(str(item["path"]), int(item.get("size_bytes") or 0)) for item in plan.get("files") or []]

    stored: dict[str, dict[str, Any]] = dict(proofs or {})
    if proofs is None and catalog is not None and selected:
        # Asked by the name each file is catalogued under: a base backup's file from its directory on (1.386).
        names = sorted({restore_integrity.catalog_name(rel) for rel, _size in selected})
        for name, row in catalog.stored_files(server_id=job.server_id, file_names=names).items():
            # A name is held to its stored checksum only at the path the backup recorded it: a
            # rebuilt PostgreSQL cluster names its WAL from ...0001 again, and every base backup
            # has its own backup_manifest.
            # host_path, or the file's own path when it lies in no container's mount (the catalog's
            # column is file_path; "path" was a FILE line's word, and read None here - 1.213b).
            stored[restore_integrity.hashed_path(row.get("file_type") or "",
                                                 str(row.get("host_path") or row.get("file_path") or ""))] = row
    items = []
    for (rel, _size), position in zip(selected, chain_positions([rel for rel, _size in selected], chain)):
        source_path = f"{source_dir}/{rel}"
        row = stored.get(source_path) or {}
        items.append(copy_gate.FileToCopy(
            source_server_id=source.server_id if proofs is not None else job.server_id,
            target_server_id=job.target_server_id,
            # The type the backup recorded wins; the layout is read only for a file no backup recorded.
            file_name=posixpath.basename(rel), file_type=row.get("file_type") or _script_file_type(job.db_type, rel),
            source_path=source_path, target_path=f"{target_dir}/{rel}", engine=str(job.db_type or "").lower(),
            checksum_after_backup=row.get("checksum_after_backup"), size_after_backup=row.get("size_bytes"),
            file_id=row.get("file_id"), source_host_path=source_path, target_host_path=f"{target_dir}/{rel}",
            backup_taken_at=row.get("backup_ended_at"), chain_position=position))
    relative_of = {item.target_path: rel for item, (rel, _size) in zip(items, selected)}

    # The caller's run (2.5.0, item 2.2.0.5: step 0 opened it, and ends it with the restore), else one of its own.
    own_run = restore_run_id is None
    if catalog is not None and not own_run:
        catalog.set_restore_run(int(restore_run_id), phase="copying", target_folder=target_dir)
    elif catalog is not None:
        from dbabrain.lib.version import __version__
        import socket

        restore_run_id = catalog.start_restore_run(
            action=restore_integrity.ACTION_COPY_ONLY if getattr(job, "action", None) == restore_integrity.ACTION_COPY_ONLY
            else restore_integrity.ACTION_RESTORE, restore_id=job.restore_id, source_server_id=job.server_id,
            target_server_id=job.target_server_id, target_folder=target_dir,
            copy_max_retry=integrity.copy_max_retry, phase="copying", tier=getattr(job, "tier", None),
            node_host=socket.gethostname(), app_version=__version__)

    copies: list[dict[str, Any]] = []
    pending: list[str] = []
    source_host = _ssh_host_block(request["source"])
    target_host = _ssh_host_block(request["target"])
    # What each source file was hashed to on its host - the facts copy-files holds the file to.
    source_facts: dict[str, tuple[str, int | None]] = {}
    # The entry's copy_mode names the way the bytes cross - copy-files' transfer, the one way of
    # every round: a way that fails is tried again as itself, never as the other (G4).
    transfer = transfer_of(job.copy_mode)
    planned = set(relative_of.values())
    # What a round said about a file that did not arrive, by its target path: the gate writes it
    # into that file's attempt, or the reason ("no space left", the link's error) is on no screen.
    round_said: dict[str, str] = {}
    written_after_the_plan: list[str] = []

    def checksums(host: dict[str, Any], paths: list[str]) -> dict[str, tuple[str, int | None]]:
        answer = common_cli.run("file-checksum", {"host": host, "paths": list(paths),
                                                  "timeout_seconds": int(job.hash_timeout_seconds)},
                                timeout_seconds=int(job.hash_timeout_seconds) + 60)
        return {f["path"]: (f["sha256"], f.get("size_bytes")) for f in answer.get("files") or []}

    def facts_of(paths: list[str]) -> dict[str, tuple[str, int | None]]:
        """Each source file's sha256 and bytes: what the gate hashed, else what its backup or its
        offload recorded for that path, else hashed now - a file never travels without them."""
        for path in paths:
            row = stored.get(path) or {}
            sha = str(row.get("checksum_after_backup") or "").strip().lower()
            if path not in source_facts and len(sha) == 64 and isinstance(row.get("size_bytes"), int):
                source_facts[path] = (sha, int(row["size_bytes"]))
        missing = [path for path in paths if path not in source_facts]
        if missing:
            source_facts.update(checksums(source_host, missing))
        return {path: source_facts[path] for path in paths if path in source_facts}

    def flush(replace: list[str]) -> None:
        for rel in replace:
            round_said.pop(f"{target_dir}/{rel}", None)
        prepared = dict(common_cli.run("prepare-staging", {**request, "replace": replace}, stream_stderr=True))
        travelling: list[dict[str, Any]] = []
        for one in prepared.get("pending") or []:
            if one["path"] in planned:
                travelling.append(one)
            elif one["path"] not in written_after_the_plan:
                # Not in the plan, so not in the gate: copied now it would be staged with nothing
                # proving it. It stays at the source and is named.
                written_after_the_plan.append(one["path"])
        landed: list[dict[str, Any]] = []
        bytes_copied = 0
        if travelling:
            facts = facts_of([f"{source_dir}/{one['path']}" for one in travelling])
            files = []
            for one in travelling:
                source_path = f"{source_dir}/{one['path']}"
                if source_path not in facts or facts[source_path][1] is None:
                    round_said[f"{target_dir}/{one['path']}"] = "its source could not be hashed, so it did not travel"
                    continue
                files.append({"source": source_path, "target": f"{target_dir}/{one['path']}",
                              "file_name": posixpath.basename(one["path"]),
                              "size_bytes": int(facts[source_path][1]), "sha256": facts[source_path][0]})
            if files:
                sent = common_cli.run("copy-files", {
                    "source": request["source"], "target": request["target"], "files": files,
                    # prepare-staging decided each of these must travel: absent, another size, older
                    # than its source, or named by the gate as not proven.
                    "overwrite": True, "transfer": transfer, "stall_seconds": int(job.staging_stall_seconds),
                    # The entry's own limit for one round (1.518; a 17 GB RMAN set across two internet
                    # hops is hours). One read or write that stops moving fails its file after the
                    # entry's staging_stall_seconds.
                    "timeout_seconds": job.staging_copy_timeout_seconds}, stream_stderr=True)
                by_target = {str(line.get("target")): line for line in sent.get("files") or []}
                for sending in files:
                    line = by_target.get(sending["target"])
                    if line is not None and line.get("ok"):
                        bytes_copied += int(line.get("bytes_copied") or 0)
                    else:
                        round_said[sending["target"]] = str(
                            (line or {}).get("error") or "copy-files gave no answer for it")[:1000]
                landed = [one for one in travelling
                          if (by_target.get(f"{target_dir}/{one['path']}") or {}).get("ok")]
        finished = common_cli.run("finish-staging", {
            "target": request["target"], "target_dir": target_dir,
            "files": [{"path": one["path"], "mtime": one.get("mtime")} for one in landed],
            "open_for_engine": True}, stream_stderr=True)
        copies.append({
            "copied": len(landed), "bytes_copied": bytes_copied, "skipped": int(prepared.get("skipped") or 0),
            "absent_at_source": list(prepared.get("absent_at_source") or []),
            "folders_absent_at_source": list(prepared.get("folders_absent_at_source") or []),
            "opened_for_engine": bool(finished.get("opened_for_engine")),
            "copy_mode": transfer if travelling else "none",
            **({"space_check": prepared["space_check"]} if prepared.get("space_check") is not None else {})})

    def hasher(host: dict[str, Any], *, copies_first: bool = False, remember: bool = False):
        def batch(paths: list[str]) -> dict[str, tuple[str, int | None]]:
            if pending and copies_first:
                # The round's copies travel now, together, before the round is hashed.
                round_files, pending[:] = list(pending), []
                try:
                    flush(round_files)
                except Exception as exc:  # noqa: BLE001 - a failed round is an attempt spent, per file
                    if getattr(exc, "kind", None) == errors.KIND_REFUSED:
                        # "Will not fit", a staging that is not dbabrain's: the next round would be
                        # refused the same way, so the run ends here, with that sentence.
                        raise
                    said = f"{type(exc).__name__}: {exc}"[:1000]
                    copies.append({"error": said})
                    for rel in round_files:
                        # Its own reason, when the round got as far as that file, says more.
                        round_said.setdefault(f"{target_dir}/{rel}", said)
            if not paths:
                return {}
            found = checksums(host, paths)
            if remember:
                source_facts.update(found)
            return found
        return batch


    def copy(item: Any) -> int:
        pending.append(relative_of[item.target_path])
        return 0

    try:
        outcomes = copy_gate.copy_verified_batch(
            items, integrity=integrity, hash_sources=hasher(source_host, remember=True),
            hash_targets=hasher(target_host, copies_first=True),
            copy=copy, catalog=catalog, restore_run_id=restore_run_id, copy_engine="copy-files",
            copy_said=lambda item: round_said.get(item.target_path))
        if not copies:
            # Nothing needed copying: the marker, the engine's read access and the word on what the
            # source no longer has are still this run's, and a failure here is the run's own error.
            # (A round that failed is already an attempt spent, and its file says so.)
            flush([])
    except Exception as exc:
        if catalog is not None and restore_run_id is not None:
            catalog.set_restore_run(restore_run_id, phase="error", error_text=f"{type(exc).__name__}: {exc}"[:2000])
        raise
    summary = copy_gate.summarize(outcomes)
    if catalog is not None and restore_run_id is not None:
        catalog.set_restore_run(
            restore_run_id, phase="verified" if summary["proven"] else "refused",
            chain_files=summary["files"], files_matched=summary["verdicts"].get("match", 0),
            files_recopied=summary["recopied"], refused_reason="; ".join(summary["unproven"])[:2000])
    if not summary["proven"]:
        if catalog is not None and restore_run_id is not None and own_run:
            # Ended here: no restore follows a refused copy, so nobody else closes it - on the clock it started
            # with (2.2.0.13). A run its caller opened is ended by that caller, after its step is written failed.
            catalog.set_restore_run(restore_run_id, end=True)
        raise CopyNotProvenError(
            f"{job.label}: the copy {job.server_id} -> {job.target_server_id} is not proven, so it is not "
            f"restored - {'; '.join(summary['unproven'][:5])}")

    done = [answer for answer in copies if "error" not in answer]
    # The newest answer's word on what the staging holds that the source no longer has.
    cleared = _clear_absent_at_source(job, done[-1] if done else {}, target_host=target_host,
                                      target_dir=target_dir, catalog=catalog)
    out = dict(done[0]) if done else {}
    out["removed_absent_at_source"] = cleared
    out.pop("absent_at_source", None)
    out.pop("folders_absent_at_source", None)
    out["copied"] = sum(int(answer.get("copied") or 0) for answer in done)
    out["bytes_copied"] = sum(int(answer.get("bytes_copied") or 0) for answer in done)
    out["skipped"] = int(done[0].get("skipped") or 0) if done else 0
    if any(answer.get("copy_mode") not in (None, "none") for answer in done):
        # The way the bytes crossed, when any did - the first round may have had nothing to send.
        out["copy_mode"] = transfer
    if written_after_the_plan:
        out["written_after_the_plan"] = sorted(written_after_the_plan)
    out.pop("files", None)
    out["integrity"] = {**summary, "restore_run_id": restore_run_id}
    out["restore_run_id"] = restore_run_id
    return out


class StagingNotClearError(errors.Refused):
    """The staging still holds a file or folder the source no longer has - no restore runs on it."""


def _clear_absent_at_source(job: Any, answer: dict[str, Any], *, target_host: dict[str, Any], target_dir: str,
                            catalog: Any) -> int:
    """Delete what the staging holds that the source no longer has; the number of files deleted.

    The copy named them (``absent_at_source``, ``folders_absent_at_source``). Each file goes by
    ``delete-verified-files`` with the bytes and sha256 the copy that staged it measured on this
    target; each folder by ``delete-empty-folders``, deepest first. A file no proven copy recorded
    is not this restore's to delete - and is not restored over either: an old life's RMAN pieces or
    the husk of a removed base backup reaching the restore is what the mirror existed to prevent.
    So anything left raises :class:`StagingNotClearError`, by name, with the command that clears it.
    """
    from dbabrain.backup_restore import verified_cleanup

    files = [f"{target_dir}/{rel}" for rel in answer.get("absent_at_source") or []]
    folders = [f"{target_dir}/{rel}" for rel in answer.get("folders_absent_at_source") or []]
    if not files and not folders:
        return 0
    facts = (catalog.staged_file_facts(target_server_id=job.target_server_id, paths=files)
             if catalog is not None and files else {})
    cleanup = verified_cleanup.delete_files(host=target_host, paths=files, facts=facts, must_be_under=target_dir,
                                            timeout_seconds=int(job.hash_timeout_seconds))
    left = ([f"{one['path']} (not in the catalog)" for one in cleanup["kept"]]
            + [f"{one['path']} ({one['status']} - {one['reason']})" for one in cleanup["not_deleted"]])
    if not left and folders:
        # Deepest first, as the copy listed them: a parent is empty by the time it is tried.
        items = [{"path": folder, "must_be_under": target_dir} for folder in folders]
        _ok, folder_answer, error = common_cli.run_allowing_failure(
            "delete-empty-folders", {"host": target_host, "folders": items,
                                     "timeout_seconds": int(job.hash_timeout_seconds)},
            timeout_seconds=int(job.hash_timeout_seconds) + 60)
        from dbabrain.lib import verified_cleanup as rules

        left = [f"{one['path']} ({one['status']} - {one['reason']})"
                for one in rules.read_answer(folder_answer, items, error=error)["not_deleted"]]
    if left:
        raise StagingNotClearError(
            f"{job.label}: the staging {target_dir} on {job.target_server_id} holds {len(left)} item(s) the "
            f"source no longer has, and they could not be deleted by their recorded facts - "
            f"{'; '.join(left[:5])}{' ...' if len(left) > 5 else ''}. Nothing is restored over them. Clear "
            "each stray file by hand (common.cli delete-file with \"force\": true), then run the restore again.")
    return len(cleanup["deleted"])


def _staging_marker(job: Any) -> dict[str, str]:
    """The marker an entry states, as the request field; nothing when it states none, which leaves
    the copy its own default. One place, so the copy and the prune cannot be handed two names."""
    marker = str(job.staging_marker or "").strip()
    return {"staging_marker": marker} if marker else {}


#: The staging marker's default name - the copy's own (``common.backup_copy.STAGING_MARKER``); an
#: entry that states ``staging_marker`` names another.
DEFAULT_STAGING_MARKER = ".dbabrain-staging"


def staged_copies_of_entry(job: Any, catalog: Any, *, exclude_paths: set[str] | frozenset[str] = frozenset()
                           ) -> list[dict[str, Any]]:
    """Every copy of a backup this entry's runs put in its staging and nobody has recorded as gone -
    this run's and any earlier run's, decrypted or plain - for the clean-up after a restore that
    worked (0.39.0, 1.371).

    The operator, 2026-11-13: *a successful restore must delete the plain files*; 2026-11-14 (translated),
    on a failed restore's files left behind: *each restore checks, and deletes them once it has
    restored the DB successfully* - and on the copies from a source that was never encrypted (the
    server's own folder, a plain repository), which waited for the entry's retention: *delete them too*.
    A staged copy is a backup in the clear outside the place that keeps it; once the databases are
    restored and checked it has done its work.

    By proof, never by folder: the rows of THIS entry's runs onto this target
    (``BackupCatalogStore.staged_by_entry``) a proven copy wrote, each with the bytes and sha256 the
    copy measured on the target - what the verified delete holds the file to. Another entry's files in
    a shared staging and a file nobody recorded stay for the retention sweep. ``exclude_paths``: the
    files the caller already holds (this run's decrypted chain, with its own facts).
    """
    if catalog is None:
        return []
    target_dir = str(job.target_backup_dir or "").rstrip("/")
    if not target_dir:
        return []
    rows = catalog.staged_by_entry(restore_id=job.restore_id, target_server_id=job.target_server_id,
                                   folder=target_dir)
    return [{"path": row["path"], "size_bytes": row["size_bytes"], "sha256": row["sha256"],
             "run_file_id": row["run_file_id"], "restore_run_id": row["restore_run_id"]}
            for row in rows if row["path"] not in exclude_paths]


def delete_decrypted_staging(job: Any, *, target: BackupTarget, files: list[dict[str, Any]],
                             restore_run_id: int | None = None, data_dir=None, key=None, key_base64=None,
                             catalog: Any = None) -> dict[str, Any]:
    """The copies a restore staged, deleted once it has succeeded (0.39.0, 1.371) - decrypted or plain.

    The operator, 2026-11-13: *a successful restore must delete the plain files too (both at the
    repository and on the target server_id)*. The repository keeps a backup encrypted; a restore lays
    its chain down in the clear in the target's staging - which is on the repository host itself when
    the drill runs there (``decrypt-on-host``) and on the target server otherwise
    (``fetch-decrypted-file``). Until 0.39.0 those plain copies stayed for the entry's whole
    ``cleanup_retention``: days of a backup anyone who can read the folder can read, beside the
    encrypted one. Now each goes as soon as the restored databases are verified, by
    ``delete-verified-files`` held to the bytes and sha256 its decryption proved - the file this
    restore wrote, and no other.

    Called only after a success: a failed restore keeps what it staged, which is what a continued run
    reads. ``files`` may also carry the entry's staged copies the catalog knows
    (:func:`staged_copies_of_entry`), each with its ``run_file_id``: deleted the same way, their rows
    marked gone too; ``earlier_runs`` counts those an earlier run left. Never the restore's failure: a file that could not be deleted is named in ``error`` and
    stays for the retention sweep. Nothing encrypted is touched - every path is under the staging.

    **Each file's outcome is recorded on its row** (1.510, G-04 - after ORD 504 nobody could say which plain
    copies were gone): deleted by its facts (``target_deleted_at``, matched, gone), already gone, or still
    there - with whether its bytes still match, read from the hash the host took, not from the reason's
    words. A row that could not be written is said in ``record_error``; the files are not touched again.

    ``{"plain_files", "deleted", "already_gone", "bytes_deleted", "not_deleted", "error", "recorded",
    "record_error"}``.
    """
    from dbabrain.backup_restore import verified_cleanup

    target_dir = str(job.target_backup_dir or "").rstrip("/")
    facts = {str(one["path"]): {"size_bytes": int(one["size_bytes"]), "sha256": str(one["sha256"])}
             for one in files if one.get("path") and one.get("sha256") and one.get("size_bytes") is not None}
    result: dict[str, Any] = {"plain_files": len(facts), "deleted": 0, "already_gone": 0, "bytes_deleted": 0}
    earlier = {str(one["path"]): int(one["run_file_id"]) for one in files if one.get("run_file_id") is not None}
    left_before = [one for one in files if one.get("run_file_id") is not None
                   and one.get("restore_run_id") not in (None, restore_run_id)]
    if left_before:
        result["earlier_runs"] = len(left_before)
    if not facts or not target_dir:
        return result
    host = _ssh_host_block(_ssh_login(target, data_dir=data_dir, key=key, key_base64=key_base64))
    # A Windows host compares paths without case; a Linux call is the one it always was.
    cleanup = verified_cleanup.delete_files(host=host, paths=list(facts), facts=facts, must_be_under=target_dir,
                                            timeout_seconds=int(job.hash_timeout_seconds),
                                            **({"windows": True} if host.get("runtime") == windows_target.PLATFORM
                                               else {}))
    deleted = [str(path) for path in cleanup["deleted"]]
    result["deleted"] = len(deleted)
    result["already_gone"] = len(cleanup["already_gone"])
    result["bytes_deleted"] = sum(facts[path]["size_bytes"] for path in deleted if path in facts)
    left = ([{"path": one["path"], "status": "kept", "reason": str(one.get("reason") or "not under the staging")}
             for one in cleanup["kept"]] + list(cleanup["not_deleted"]))
    if left:
        result["not_deleted"] = left
        # Every file named, each with why (1.510, G-04): a plain copy left behind is the operator's to find.
        result["error"] = (f"{len(left)} plain file(s) could not be deleted and are still in the clear on "
                           f"{job.target_server_id} - " + kept_said(left))
    if catalog is not None:
        outcomes = staged_delete_outcomes(facts, deleted=deleted,
                                          already_gone=[str(path) for path in cleanup["already_gone"]],
                                          not_deleted=list(cleanup["not_deleted"]))
        result.update(record_staged_deletes(catalog, outcomes, restore_run_id=restore_run_id, earlier=earlier))
    return result


def kept_said(left: list[dict[str, Any]], *, most: int = 5) -> str:
    """Each staged file left behind, by name, with its status and reason - ``most`` of them, then a count."""
    said = [f"{str(one.get('path') or '').replace(chr(92), '/').rsplit('/', 1)[-1]}: {one.get('status')}"
            + (f" ({one.get('reason')})" if one.get("reason") else "") for one in left[:most]]
    return "; ".join(said) + (f"; and {len(left) - most} more" if len(left) > most else "")


def staged_delete_outcomes(facts: dict[str, dict[str, Any]], *, deleted: list[str], already_gone: list[str],
                           not_deleted: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Each staged file's row values after the verified delete, by path (1.510, G-04).

    ``deleted``: held to its facts where it lay, removed, its absence read back - ``target_deleted_at``,
    matched, gone. ``already_gone``: gone, nothing to hold it to. Not deleted, its bytes read by the host:
    still there, matching or not by that hash. Not deleted and not read (a refusal before the hash, a host
    that did not answer): nothing is said of it - a row is never written from a guess."""
    from dbabrain.db.store import utc_now_text

    now = utc_now_text()
    out: dict[str, dict[str, Any]] = {}
    for path in deleted:
        out[str(path)] = {"target_on_disk": False, "target_checksum_matches": True,
                          "target_checked_at": now, "target_deleted_at": now}
    for path in already_gone:
        out[str(path)] = {"target_on_disk": False, "target_checked_at": now}
    for one in not_deleted:
        path, expected = str(one.get("path") or ""), facts.get(str(one.get("path") or ""))
        found_sha, found_size = one.get("sha256_found"), one.get("size_bytes_found")
        if not path or expected is None or found_sha is None:
            continue
        matches = (str(found_sha).lower() == str(expected["sha256"]).lower()
                   and (found_size is None or int(found_size) == int(expected["size_bytes"])))
        out[path] = {"target_on_disk": True, "target_checksum_matches": matches, "target_checked_at": now}
    return out


def record_staged_deletes(catalog: Any, outcomes: dict[str, dict[str, Any]], *, restore_run_id: int | None,
                          earlier: dict[str, int]) -> dict[str, Any]:
    """The outcomes on their rows - this run's (by the target path it copied to) and an earlier run's (by its
    own row). ``{"recorded": n}``, and ``record_error`` when the store refused: said, never swallowed - the
    files themselves are already as the cleanup left them."""
    if not outcomes:
        return {"recorded": 0}
    rows: dict[str, int] = {}
    written = 0
    try:
        if restore_run_id is not None:
            for row in catalog.run_files(int(restore_run_id)):
                for key in (row.get("target_host_path"), row.get("target_path")):
                    if key:
                        rows.setdefault(str(key), int(row["run_file_id"]))
        rows.update(earlier)
        for path, values in outcomes.items():
            if path in rows:
                catalog.set_run_file(rows[path], **values)
                written += 1
    except Exception as exc:  # noqa: BLE001 - the record is not the cleanup: said, and the restore stands
        return {"recorded": written, "record_error": f"the catalog could not record what the cleanup did - "
                                                     f"{type(exc).__name__}: {exc}"[:300]}
    unrecorded = sorted(path for path in outcomes if path not in rows)
    answer: dict[str, Any] = {"recorded": written}
    if unrecorded:
        answer["record_error"] = (f"{len(unrecorded)} staged file(s) have no row in the catalog to record on - "
                                  f"{unrecorded[0]}")
    return answer


@declared(answers="output_staging_prune")
def prune_staged_backups(
    job: ScriptRestore,
    *,
    target: BackupTarget,
    data_dir=None,
    key=None,
    key_base64=None,
    log=None,
    catalog: Any = None,
    now: float | None = None,
) -> dict[str, Any]:
    """The DELETE step of a remote restore: its staging folder cleared past its retention.

    After the verify, not inside the copy: a drill that failed keeps what it staged for the next
    attempt - the rule the engine path has followed since 2026-09-11 ("the retention cleanup must
    not prune the backups when the drill that proves them restorable has just failed").

    **Each file by its own verified delete** (0.38.0, 1.329). Until then this was one command on the
    target - ``find -delete`` for the files, ``rm -rf`` for an emptied set - with nothing held to
    anything. Now the folder is listed (``list-files``), the regular files last written before the
    retention window are chosen, and each is deleted by ``delete-verified-files`` with the bytes and
    sha256 the copy that staged it measured on this target (the catalog's run files). **A file no
    proven copy recorded is kept and named** - it is not this restore's to delete; an operator
    clears one with ``common.cli delete-file`` and ``"force": true``. An emptied set's folders go by
    ``delete-empty-folders``; a folder that still holds a file is refused by the command itself.

    Only a folder carrying the staging marker is cleaned, as before: a ``target_backup_dir`` pointed
    one level too high must not have its host's own files judged by age.
    """
    del log
    import time as _time

    from dbabrain.backup_restore import verified_cleanup
    from dbabrain.lib import verified_cleanup as rules

    retention = int(job.cleanup_retention or 0)
    target_dir = str(job.target_backup_dir or "").rstrip("/")
    # The declared object output_staging_prune. Whether it ran is its own fact, and why not is its reason
    # (2.2, 1.617): "skipped" held the sentence here, where every other answer holds a count.
    result: dict[str, Any] = {"ran": True, "pruned": 0, "retention_seconds": retention}
    if not retention or not target_dir:
        return {**result, "ran": False, "reason": "retention disabled"}
    host = _ssh_host_block(_ssh_login(target, data_dir=data_dir, key=key, key_base64=key_base64))
    windows = host.get("runtime") == windows_target.PLATFORM
    wait = int(job.staging_listing_timeout_seconds)
    listing = common_cli.run("list-files", {"host": host, "folder": target_dir, "with_folders": True,
                                            "timeout_seconds": wait}, timeout_seconds=wait + 60)
    if not listing.get("folder_found"):
        return result
    if listing.get("truncated"):
        # A partial listing cannot say which sets are empty: nothing is deleted on half an answer.
        result["error"] = (f"{target_dir} holds more than {len(listing.get('files') or [])} entries - listed "
                           "in part, so nothing was deleted")
        return result
    marker = str(job.staging_marker or "").strip() or DEFAULT_STAGING_MARKER
    entries = list(listing.get("files") or [])
    folders = list(listing.get("folders") or [])
    if windows:
        # Windows names each entry by its own full path (`C:\dbabrain_restore\X\APP\FULL\a.bak`); the
        # staging's files were recorded - and are deleted - by the stated folder joined with "/". Read
        # in that form, the marker is found, the catalog knows each file, and the husks are POSIX-shaped.
        entries = [{**entry, "path": _under_stated(str(entry.get("path") or ""), target_dir)} for entry in entries]
        folders = [_under_stated(str(folder), target_dir) for folder in folders]
    if not any(str(entry.get("path")) == f"{target_dir}/{marker}" for entry in entries):
        if entries:
            mark = (f"New-Item -ItemType File -Path '{windows_target.sql_server_path(target_dir)}\\{marker}'"
                    if windows else f"touch {target_dir}/{marker}")
            result["error"] = (
                f"{target_dir} holds files and has no {marker} marker, so it is not known to be a dbabrain "
                f"staging directory - nothing was deleted there. If it is one, mark it: `{mark}`.")
        return result
    old = rules.past_retention(entries, retention_seconds=retention,
                               now=_time.time() if now is None else float(now), keep_names=[marker])
    facts = (catalog.staged_file_facts(target_server_id=job.target_server_id, paths=old)
             if catalog is not None and old else {})
    cleanup = verified_cleanup.delete_files(host=host, paths=old, facts=facts, must_be_under=target_dir,
                                            timeout_seconds=int(job.hash_timeout_seconds),
                                            **({"windows": True} if windows else {}))
    gone = set(cleanup["deleted"]) | set(cleanup["already_gone"])
    husks = verified_cleanup.delete_husks(
        host=host, root=target_dir, folders=folders,
        entries_left=[str(entry.get("path")) for entry in entries if str(entry.get("path")) not in gone],
        timeout_seconds=int(job.hash_timeout_seconds))
    result["pruned"] = len(cleanup["deleted"])
    result["folders_removed"] = len(husks["removed"])
    if cleanup["kept"]:
        # By name: a staged file the catalog does not know is somebody's to decide about.
        result["kept_unknown"] = cleanup["kept"]
    problems = cleanup["not_deleted"] + husks["not_removed"]
    if problems:
        first = problems[0]
        result["not_deleted"] = problems
        result["error"] = (f"{len(problems)} staged item(s) past retention could not be deleted - "
                           f"{first['path']}: {first['status']} - {first['reason']}")
    return result


def _under_stated(path: str, folder: str) -> str:
    """A path a Windows host listed under ``folder``, in the form the staging states: ``folder`` as
    written, then the rest with forward slashes. The comparison ignores case and separators, as Windows
    does; a path not under ``folder`` comes back with forward slashes and is no staging file of it."""
    normal = path.replace("\\", "/")
    base = folder.replace("\\", "/").rstrip("/")
    if normal.casefold().startswith(base.casefold() + "/"):
        return base + normal[len(base):]
    return normal


# `_announce` is `dbabrain.backup_restore.events.announce` since 2026-08-16 — it was four
# near-copies in this app, one of which had already drifted its parameter names.


def replay_metadata_phase(
    job: ScriptRestore,
    *,
    phase: str,
    data_dir: str | Path | None = None,
    on_phase: Callable[..., None] | None = None,
    restored: list[tuple[str, str]] | None = None,
) -> tuple[str, dict[str, Any] | None]:
    """Adapter onto the shared :func:`server_metadata.replay_phase`.

    The decision is shared with the engine path and lives there; this only says how a
    ``ScriptRestore`` answers its questions - a container-to-container restore names a container,
    where the engine path names an ip. ``restored``: the databases the restore landed, ``(source, target)`` each -
    what the post-database phase takes its Agent jobs through (2.7.0.9).
    """
    return replay_phase(
        job.server_metadata,
        phase=phase,
        label=job.label,
        source_server_id=job.server_id,
        target_server_id=job.target_server_id,
        target_container=job.target_container,
        data_dir=data_dir,
        announce=on_phase,
        restored=restored,
    )


def run_script_restore(
    job: ScriptRestore,
    *,
    data_dir: str | Path | None = None,
    key: str | None = None,
    key_base64: str | None = None,
    on_phase: Callable[..., None] | None = None,
) -> tuple[str, int | None, str, str]:
    """Run the restore. Returns (status, exit_code, out, err).

    In place, the script runs on the source's own host and execs into the target container.
    Onto another machine, the backup is transferred first and the script runs on the *target*
    host - so the engine commands, the data directory and the restored instance are all local
    to where the database will actually live.

    ``on_phase(phase, message, extra)`` is called at the copy boundaries when there is a copy to
    report, so a caller can announce them. It is optional and never affects the restore: a
    caller that does not pass it (or an emit that fails) must not turn a good restore into a
    failed one, which is why the copy runs outside the notification, not through it.
    """
    source = resolve_ssh_target(job.server_id, label=job.label, data_dir=data_dir)

    if job.is_remote:
        target = resolve_ssh_target(
            job.target_server_id, label=job.label, data_dir=data_dir,
        )
        if target.host == source.host and job.target_container == source.container_name:
            raise ValueError(
                f"{job.label}: the target is the source container ({source.container_name}). "
                f"A restore must not overwrite the database it is restoring from."
            )
        # Only a remote drill copies anything. An in-place one shares the directory through a
        # mount, so announcing a copy there would report work that never happened.
        announce(on_phase, "COPY_START",
                  f"Restore {job.label}: copy started {job.server_id} -> {job.target_server_id}.")
        transfer = transfer_backup_to_target(
            job, source=source, target=target,
            data_dir=data_dir, key=key, key_base64=key_base64,
        )
        announce(on_phase, "COPY_DONE",
                  f"Restore {job.label}: copy finished - {transfer['copied']} piece(s), "
                  f"{transfer['bytes_copied']} bytes, {transfer['skipped']} already present.",
                  {"copied": transfer["copied"], "skipped": transfer["skipped"],
                   "bytes_copied": transfer["bytes_copied"],
                   "pruned": transfer.get("pruned", 0)})
        prefix = (
            f"PHASE=copy-backup transferred {job.server_id} -> {job.target_server_id} "
            f"copied={transfer['copied']} skipped={transfer['skipped']} "
            f"bytes={transfer['bytes_copied']} pruned={transfer.get('pruned', 0)} "
            f"retention={transfer.get('retention_seconds', 0)}s\n"
        )
        run_on = target
    else:
        if not job.target_container:
            raise ValueError(
                f"{job.label}: an in-place restore needs target_container."
            )
        if job.target_container == source.container_name:
            raise ValueError(
                f"{job.label}: target_container is the source container ({source.container_name}). "
                f"A restore drill must not overwrite the database it is validating."
            )
        prefix = ""
        run_on = source

    # Before the databases are restored, or every restored database's users are orphaned: their
    # SIDs point at logins that do not exist on the target yet.
    pre_line, _pre = replay_metadata_phase(
        job, phase=instance_bundle.PRE_DATABASE, data_dir=data_dir, on_phase=on_phase,
    )

    script_text = _script_path(job.script, label=job.label).read_text(encoding="utf-8")
    out, err, exit_code = execute_over_ssh(
        script_text=script_text, env=_script_env(job, source, secrets=_restore_secrets(
            job, data_dir=data_dir, key=key, key_base64=key_base64)), target=run_on,
        timeout=job.time_window.timeout, data_dir=data_dir, key=key, key_base64=key_base64,
    )
    out = prefix + pre_line + out
    # The script's last {"result": ...} line says ok, and every line it printed is its declared object
    # (2.2, 1.625 - it was "RESULT=ok" anywhere in the output, our own prefix lines included). A failure
    # says the phase it stopped in, read from its JSON error.
    completed = script_receipt.ended_ok(out, where=f"restore {job.label}")
    status = "done" if exit_code == 0 and completed else "error"
    if status == "error":
        failed = [r for r in script_receipt.read(err, where="restore")["results"] if r.get("status") == "error"]
        if failed:
            err = (f"phase {failed[-1].get('phase') or 'init'}: {failed[-1].get('reason') or ''}\n" + err)

    # Only after a restore that worked. Agent job steps name databases that have to exist, so
    # replaying them onto a failed restore would create jobs pointing at databases that are not
    # there - and would do it while the operator is reading a failure message about something
    # else entirely.
    if status == "done":
        # The databases it landed are the entry's named ones (2.7.0.9); with restore_all_databases the script alone
        # knows which it found, so none is named and the phase's Agent jobs are skipped, said - never guessed.
        landing = getattr(job, "landing", None)
        post_line, _post = replay_metadata_phase(
            job, phase=instance_bundle.POST_DATABASE, data_dir=data_dir, on_phase=on_phase,
            restored=(list(landing.names) if landing is not None and not landing.all_databases else None),
        )
        out += post_line
    return status, exit_code, out, err
