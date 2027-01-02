"""Scheduled backup execution for the backup_restore app.

The app could restore but never take a backup, so RMAN was the one part of the Oracle
recovery story still done by hand. ``backup`` closes that: it scans the configured backup
jobs, runs the ones that are due, and records every run in SQLite.

Scheduling follows the same contract as sql_tasks (and the daemon, and metrics): a job has a
``time_window``, and the *last run of any status* drives the next one, so a failing job backs
off on ``retry_interval`` instead of hammering the database every tick. That is why each run
is written to ``job_runs`` before and after execution - the row is not just a log, it is the
state the next due check reads.

What actually runs is a shell script asset (``assets/backup/oracle/*.sh``) shipped over SSH to
the container host and executed there, mirroring how the metrics docker collector reaches the
same hosts. Keeping the RMAN logic in a visible, editable ``.sh`` (rather than embedded in
Python) means a DBA can read and adjust the backup commands without touching the scheduler.
"""

from __future__ import annotations

from dbabrain.lib.secret_text import resolve_key as resolve_store_key

import json
import os
import re
import socket
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dbabrain.transport import common_cli
from dbabrain.backup_restore.config import DEFAULT_RESTORE_CONFIG_PATH, parse_backup_restore_notify
from dbabrain.backup_restore.events import emit_backup_restore_event, stdout_excerpt
from dbabrain.backup_restore import chain_coordinates as chain_reader
from dbabrain.backup_restore import retry_scope, schedule
from dbabrain.backup_restore import unrecorded
from dbabrain.backup_restore.server_metadata import (
    export_for_backup,
    instance_bundle_dir,
    parse_server_metadata,
    summarize as summarize_server_metadata,
)
from dbabrain.lib import coerce, config_check, data_sources, errors
from dbabrain.lib.json_io import load_json_file
from dbabrain.lib.ssh_errors import SshError
from dbabrain.lib.notify import NotifyConfig, levels_read_once
from dbabrain.lib import cleanup_retention
from dbabrain.lib import chain_coordinates, integrity, run_clock
from dbabrain.db import lockdown_store
from dbabrain.lib.backup_run import RUN_TAG_ENV, run_tag
from dbabrain.lib import offload as offload_rules
from dbabrain.lib import backup_scope
from dbabrain.lib.backup_level import level_of_job
from dbabrain.lib.restore import stated as record_stated
from dbabrain.lib.timezone import format_display_text
from dbabrain.lib.version import __version__
from dbabrain.db.backend import one_connection
from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.lib.time_window import TimeWindow, is_time_window_open, job_due, parse_time_window_config
from dbabrain.lib.config import DbaBrainConfig
from dbabrain.db.job_runs import JobRun
from dbabrain.db.store import DbaBrainStore, RunAlreadyClaimed, utc_now_text
from dbabrain.lib.paths import TOOL_ROOT  # noqa: F401 - one definition, see that module
from dbabrain.lib.declared import declared
from dbabrain.lib.verified_cleanup import last_part


# One vocabulary for the operator, three for the engines. `--backup-type full` means the same
# thing everywhere; what reaches the script is whatever that engine's own script understands
# (RMAN counts levels, pg_basebackup names them, SQL Server has native terms). Without this the
# operator has to remember that Oracle wants 0/1 and PostgreSQL wants full/incr - which is how
# a "full" backup ends up being taken as an incremental.
BACKUP_TYPES = ("full", "diff", "log")


def backup_level_for(db_type: str, backup_type: str) -> str:
    """The engine's own name for ``backup_type``. Raises when that engine has no such level.

    Re-exported from :mod:`dbabrain.lib.backup_level`, where it now lives: it is engine knowledge,
    not app configuration, and the CLI, the spec and this app must not be able to disagree about
    what "full" means for Oracle. Kept importable from here because runbooks and tests name it.
    """
    from dbabrain.lib.backup_level import backup_level_for as _level_for

    return _level_for(db_type, backup_type)


@dataclass(frozen=True)
class BackupJob:
    backup_id: str
    job: str
    db_type: str
    server_id: str
    script: str
    backup_dir: str
    #: How long the directory this job writes to keeps its files, in seconds. The one retention
    #: field, shared with the restore side - see dbabrain.lib.cleanup_retention. Not defaulted:
    #: every job states it, and a default here would reintroduce the silent fallback just removed.
    cleanup_retention: int
    time_window: TimeWindow
    active: bool = True
    env: dict[str, str] = field(default_factory=dict)
    # Env vars whose value is a secret-store ref, resolved at run time: {ENV_NAME: SECRET_REF}.
    # A backup script that needs a database password or an encryption passphrase must get it
    # this way — `env` is plain config and lives in a committed file.
    env_secrets: dict[str, str] = field(default_factory=dict)
    # Opt-in: also export this instance's server-level metadata (logins, Agent jobs, linked
    # servers, ...) next to the backup. An entry without the block is unchanged in every
    # way - see dbabrain.backup_restore.server_metadata.
    server_metadata: Any = None
    # Per-job notify object (dbabrain.lib.notify), inherited from the backup entry and
    # overridable rule by rule on the sub-job.
    notify: NotifyConfig = field(default_factory=NotifyConfig)
    # Where the run's files go after it (0.34.0): the repository copy, its scan, the delete at the
    # source - dbabrain.lib.offload. ``None`` only for an entry upgrade-config has not reached.
    offload: Any = None
    # Which databases the job takes, as a list (0.34.0, dbabrain.lib.backup_scope) - handed to the
    # script by the app. ``None`` only for a job upgrade-config has not reached.
    scope: Any = None
    # Older files of the entry re-hashed after each run (lib.integrity.scrub_files_per_run).
    scrub_files_per_run: int = integrity.SCRUB_FILES_PER_RUN
    # The entry's tuning values - stated on it, read at no value of the code's. Left out, the entry loads
    # on what it ran on and its runs are refused by name (entry_unstated).
    size_anomaly_factor: float = integrity.SIZE_ANOMALY_FACTOR
    size_history_min: int = integrity.SIZE_HISTORY_MIN
    backfill_settle_seconds: int = integrity.BACKFILL_SETTLE_SECONDS
    partial_settle_seconds: int = integrity.PARTIAL_SETTLE_SECONDS
    # How long one listing of the entry's directory may run - Oracle and PostgreSQL; 0 on an engine
    # listed through the instance.
    listing_timeout_seconds: int = 0
    # How long one hashing of the entry's files may take - stated on the entry.
    hash_timeout_seconds: int = integrity.HASH_TIMEOUT_SECONDS
    # How long after its backup ended a file its run could not hash may be hashed by a later pass; past it the
    # file is deleted at its source unproven - stated on the entry, None where it states none (then whoever
    # needs it refuses by name, :func:`stated_window` - no number of this code's stands in for it).
    late_hash_window_seconds: int | None = None
    # How long after its backup ended a run the catalog could not be written for may be recorded by a later backup,
    # held to its kept receipt (2.5.0) - stated on the entry, the same.
    unrecorded_recover_window_seconds: int | None = None
    # How long backup-stop may take on the host - stated on the entry.
    stop_timeout_seconds: int = integrity.STOP_TIMEOUT_SECONDS
    # Oracle (0.40.0): after each run the source's RMAN is asked for the restore chain and the answer
    # kept on the run - what a restore from the repository copies by. Stated on the entry.
    record_chain: bool = False
    # The level the job takes - full, diff or log (2.5.0): the kind of backup whose list of steps its run follows,
    # matched with its engine (and an Oracle entry's method). "" for a job that states none: loaded, and refused
    # inside its run (``unstated``); upgrade-config's backup-level step writes it.
    level: str = ""
    # Oracle: rman | exp | expdp - how the entry backs up, handed to its script as
    # ORACLE_BACKUP_METHOD, which refuses a method it does not carry out. "" for an entry that
    # states none (refused inside its run; upgrade-config writes rman).
    oracle_backup_method: str = ""
    # The windows per file type; ``cleanup_retention`` above is their longest, for the readers
    # that apply one number. ``None`` for a job built without the loader.
    retention: Any = None
    # The fields that decide what a run does and that the job - and, apart, its entry - left to a
    # default (0.39.0, lib.restore.stated: BACKUP_JOB_FIELDS, BACKUP_ENTRY_FIELDS). The job loads
    # on what it had been running on; its run is refused, naming them (require_job_stated).
    unstated: tuple[str, ...] = ()
    entry_unstated: tuple[str, ...] = ()
    #: Fields stated on the wrong kind of record: an entry field on this job, a job field on its
    #: entry. Refused in the job's own run, like an unstated one.
    misplaced: tuple[str, ...] = ()
    entry_misplaced: tuple[str, ...] = ()

    @property
    def retention_days(self) -> int | None:
        """``cleanup_retention`` in whole days, for the readers that only speak days.

        Derived, never configured: the backup scripts take ``RETENTION_DAYS`` in their environment,
        and it is not a second setting - it is this one, at the edge where it leaves Python.

        **A window under a day is one day here**, the smallest a day-speaking reader can state:
        never a 0 it would read as "delete everything", and no longer nothing at all, which left
        each script on its own default of fourteen - a lab job declaring ``cleanup_retention:
        7200`` kept every backup it took, 77 GB on one host in 31 hours of an hourly cycle. RMAN
        is such a reader: its recovery window is whole days, so an Oracle job with a two-hour
        window keeps one day. The scripts that can do better are also handed
        :attr:`retention_seconds`. ``None`` for 0, which is "no age gate" and not a window.
        """
        if self.cleanup_retention <= 0:
            return None
        return max(1, int(cleanup_retention.as_days(self.cleanup_retention)))

    @property
    def retention_seconds(self) -> int | None:
        """The window exactly, when it is under a day; ``None`` otherwise.

        Handed to the script as ``RETENTION_SECONDS`` beside ``RETENTION_DAYS``, and read by the
        ones whose engine can apply it: SQL Server (file age, below the newest full) and
        PostgreSQL (whole chains, on the names' own UTC stamps). Only under a day, so a window
        stated in days is judged exactly as it always was.
        """
        if 0 < self.cleanup_retention < 86400:
            return int(self.cleanup_retention)
        return None

    @property
    def job_code(self) -> str:
        return schedule.backup_job_code(self.backup_id, self.job)

    @property
    def label(self) -> str:
        return f"{self.backup_id}/{self.job}"


def _read_backup_entries(path: Path | None) -> tuple[list[tuple[int, Any]], list[tuple[int, Any, str]]] | None:
    """``backup_restore.backups`` from one config file - ``(kept, left out)`` by ``lib.config_check``, each entry with
    its index in the file - or None when it declares none. An entry that breaks ``backup_entry`` is left out with why
    (2.2), and a job that breaks ``backup_job`` is left out of its entry."""
    if path is None or not path.exists():
        return None
    raw = load_json_file(path, raw=True)
    section = raw.get("backup_restore")
    if not isinstance(section, dict) or section.get("backups") is None:
        return None
    if not isinstance(section["backups"], list):
        raise ValueError("backup_restore.backups must be a JSON array.")
    return config_check.items_of(path, "backup_restore.backups")


def _tuning(entry: dict[str, Any], *, label: str) -> dict[str, Any]:
    """The entry's tuning fields, each refused when malformed. Left out, it is the value the entry had run on
    - and the entry's runs are refused by name (lib.restore.stated), so it is never used."""
    return {
        "size_anomaly_factor": integrity.tuning_value(entry, "size_anomaly_factor", ran_on=integrity.SIZE_ANOMALY_FACTOR,
                                                      low=1.1, high=100, label=label, whole=False),
        "size_history_min": integrity.tuning_value(entry, "size_history_min", ran_on=integrity.SIZE_HISTORY_MIN,
                                                   low=1, high=1000, label=label),
        "backfill_settle_seconds": integrity.tuning_value(entry, "backfill_settle_seconds",
                                                          ran_on=integrity.BACKFILL_SETTLE_SECONDS,
                                                          low=0, high=86400, label=label),
        "partial_settle_seconds": integrity.tuning_value(entry, "partial_settle_seconds",
                                                         ran_on=integrity.PARTIAL_SETTLE_SECONDS,
                                                         low=1, high=3600, label=label),
        "hash_timeout_seconds": integrity.tuning_value(entry, "hash_timeout_seconds",
                                                       ran_on=integrity.HASH_TIMEOUT_SECONDS,
                                                       low=10, high=86400, label=label),
        "stop_timeout_seconds": integrity.tuning_value(entry, "stop_timeout_seconds",
                                                       ran_on=integrity.STOP_TIMEOUT_SECONDS,
                                                       low=10, high=3600, label=label),
        **integrity.recovery_windows(entry, label=label),
        **({"listing_timeout_seconds": integrity.tuning_value(
            entry, "listing_timeout_seconds", ran_on=integrity.LISTING_TIMEOUT_SECONDS[engine],
            low=10, high=86400, label=label)} if (engine := integrity.listed_through_a_shell(entry.get("db_type")))
           else {}),
    }


@levels_read_once()
def load_backup_jobs(config_path: str | Path | None = None, *, strict: bool = False) -> BackupJobs:
    """Read ``backup_restore.backups[]`` into one BackupJob per (entry, job).

    Falls back to the canonical ``data/restore_config.json`` the same way
    ``load_restore_configs`` does. The scheduled command runs with ``--config config.json``
    (app settings live there, backup entries do not), so without this fallback the daemon
    would find zero jobs and back up nothing without ever reporting an error.

    One entry that cannot be read is kept out, with its reason, in the answer's ``refused`` - the others
    load and run (2.2). Raised for the whole file, one entry (``offload_delete_source`` true on an RMAN
    entry) once failed every backup pass of a node for 18 minutes. ``strict`` raises at the first one,
    as before - what registering an entry validates its candidate document with.
    """
    path = Path(config_path) if config_path else None
    entries = _read_backup_entries(path)
    if entries is None and (path is None or path.resolve() != DEFAULT_RESTORE_CONFIG_PATH.resolve()):
        entries = _read_backup_entries(DEFAULT_RESTORE_CONFIG_PATH)
    if entries is None:
        return BackupJobs()

    jobs = BackupJobs()
    kept, left_out = entries
    for index, entry, why in left_out:
        if strict:
            backup_id = str(entry.get("backup_id") or "").strip() if isinstance(entry, dict) else ""
            raise ValueError(f"backup_restore.backups[{index}]{f' ({backup_id})' if backup_id else ''} {why}")
        jobs.refused.append(refused_entry(index, entry, ValueError(why)))
    seen: set[str] = set()
    for index, entry in kept:
        try:
            items = _jobs_of_entry(index, entry)
            codes = [item.job_code for item in items]
            twice = next((item for k, item in enumerate(items) if item.job_code in seen or item.job_code in codes[:k]),
                         None)
            if twice is not None:
                raise ValueError(f"Duplicate backup job: {twice.label}. backup_id + job must be unique.")
        except (ValueError, TypeError) as exc:
            if strict:
                raise
            jobs.refused.append(refused_entry(index, entry, exc))
            continue
        seen.update(item.job_code for item in items)
        jobs.extend(items)
    return jobs


class BackupJobs(list):
    """The jobs of every backup entry that loads - and, apart, ``refused``: each entry that does not, as
    the declared ``output_refused_backup_entry`` (``backup_id``, ``index``, ``active``, ``reason``)."""

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.refused: list[dict[str, Any]] = []


def refused_entry(index: int, entry: Any, exc: Exception) -> dict[str, Any]:
    """One entry the loader kept out, as ``output_refused_backup_entry``."""
    backup_id = str(entry.get("backup_id") or "").strip() if isinstance(entry, dict) else ""
    try:
        active = coerce.as_bool(entry.get("active"), default=True) if isinstance(entry, dict) else True
    except (ValueError, TypeError):
        active = True  # an unreadable switch is read as on: its refusal is then said, never hidden
    return {"backup_id": backup_id or f"backup_restore.backups[{index}]", "index": index, "active": active,
            "reason": str(exc)}


def _one_of(entry: dict[str, Any], field: str, allowed: tuple[str, ...], *, where: str) -> str:
    """The entry's word for ``field``, ``""`` where it states none; one that is none of ``allowed`` is refused by name."""
    value = entry.get(field)
    if value is None:
        return ""
    if not isinstance(value, str) or value.strip().lower() not in allowed:
        raise ValueError(f"{where}.{field} must be one of {', '.join(allowed)}; got {value!r}.")
    return value.strip().lower()


def _jobs_of_entry(index: int, entry: Any) -> list[BackupJob]:
    """One entry's jobs, or a ValueError naming what in it cannot be read."""
    items: list[BackupJob] = []
    if not isinstance(entry, dict):
        raise ValueError(f"backup_restore.backups[{index}] must be an object.")
    backup_id = str(entry.get("backup_id") or "").strip()
    if not backup_id:
        raise ValueError(f"backup_restore.backups[{index}] requires backup_id.")
    entry_active = coerce.as_bool(entry.get("active"), default=True)
    db_type = str(entry.get("db_type") or "").strip().lower()
    server_id = str(entry.get("server_id") or "").strip()
    if not server_id:
        raise ValueError(f"backup_restore.backups[{index}] ({backup_id}) requires server_id.")
    backup_dir = str(entry.get("backup_dir") or "").strip()
    entry_offload = offload_rules.parse_backup_offload(
        entry, label=f"backup_restore.backups[{index}] ({backup_id})", db_type=db_type)
    raw_jobs = entry.get("jobs") or []
    if not isinstance(raw_jobs, list) or not raw_jobs:
        raise ValueError(f"backup_restore.backups[{index}] ({backup_id}) requires a non-empty jobs array.")
    entry_unstated = record_stated.unstated(entry, kind=record_stated.BACKUP_ENTRY)
    entry_misplaced = record_stated.misplaced(entry, kind=record_stated.BACKUP_ENTRY)
    record_chain = entry.get("record_chain")
    if record_chain is not None and not isinstance(record_chain, bool):
        raise ValueError(f"backup_restore.backups[{index}] ({backup_id}).record_chain must be true or false.")
    if record_chain and db_type != "oracle":
        raise ValueError(f"backup_restore.backups[{index}] ({backup_id}).record_chain is Oracle's: the RMAN "
                         f"chain is what it records, and a {db_type or 'non-Oracle'} entry has none.")
    oracle_backup_method = entry.get("oracle_backup_method")
    if oracle_backup_method is not None:
        if db_type != "oracle":
            raise ValueError(f"backup_restore.backups[{index}] ({backup_id}).oracle_backup_method is Oracle's; "
                             f"a {db_type or 'non-Oracle'} entry has one way to back up.")
        if (not isinstance(oracle_backup_method, str)
                or oracle_backup_method.strip().lower() not in cleanup_retention.ORACLE_BACKUP_METHODS):
            raise ValueError(f"backup_restore.backups[{index}] ({backup_id}).oracle_backup_method must be one of "
                             f"{', '.join(cleanup_retention.ORACLE_BACKUP_METHODS)}; got {oracle_backup_method!r}.")
        oracle_backup_method = oracle_backup_method.strip().lower()
    method = oracle_backup_method or ""
    if record_chain and method and method != "rman":
        raise ValueError(f"backup_restore.backups[{index}] ({backup_id}).record_chain records RMAN's chain; an "
                         f"oracle_backup_method {method} entry writes none - state record_chain false.")
    compression = entry.get("oracle_rman_compression")
    if compression is not None:
        # Whether RMAN writes the pieces compressed, handed to each job as RMAN_COMPRESSION.
        if db_type != "oracle" or method not in ("", "rman"):
            raise ValueError(f"backup_restore.backups[{index}] ({backup_id}).oracle_rman_compression is an RMAN "
                             f"entry's; a {method or db_type or 'non-Oracle'} entry writes no RMAN piece.")
        if (not isinstance(compression, str)
                or compression.strip().lower() not in cleanup_retention.ORACLE_RMAN_COMPRESSIONS):
            raise ValueError(f"backup_restore.backups[{index}] ({backup_id}).oracle_rman_compression must be one "
                             f"of {', '.join(cleanup_retention.ORACLE_RMAN_COMPRESSIONS)}; got {compression!r}.")
        compression = compression.strip().lower()
    where = f"backup_restore.backups[{index}] ({backup_id})"
    configure = _one_of(entry, "oracle_rman_configure", cleanup_retention.ORACLE_RMAN_CONFIGURES, where=where)
    if configure and (db_type != "oracle" or method not in ("", "rman")):
        raise ValueError(f"{where}.oracle_rman_configure is an RMAN entry's; a {method or db_type or 'non-Oracle'} entry sets nothing "
                         "in RMAN.")
    readers = _one_of(entry, "backup_files_readable_by", cleanup_retention.BACKUP_FILES_READERS, where=where)
    if readers and not str(entry.get("backup_dir") or "").strip().startswith("/"):
        raise ValueError(f"{where}.backup_files_readable_by is a Linux host's; the rights of {entry.get('backup_dir')!r} are Windows' own, "
                         "and no run changes them.")
    oracle_sid = entry.get("oracle_sid")
    if oracle_sid is not None:
        # The instance the entry backs up, handed to each job as ORACLE_SID.
        if db_type != "oracle":
            raise ValueError(f"backup_restore.backups[{index}] ({backup_id}).oracle_sid is Oracle's; a "
                             f"{db_type or 'non-Oracle'} entry names no SID.")
        if not isinstance(oracle_sid, str) or not re.match(r"^[A-Za-z][A-Za-z0-9_]{0,29}$", oracle_sid):
            raise ValueError(f"backup_restore.backups[{index}] ({backup_id}).oracle_sid must be an Oracle SID - "
                             f"letters, digits and underscores, starting with a letter; got {oracle_sid!r}.")
    for job_index, raw_job in enumerate(raw_jobs):
        if not isinstance(raw_job, dict):
            raise ValueError(f"{backup_id}.jobs[{job_index}] must be an object.")
        job_name = str(raw_job.get("job") or "").strip()
        if not job_name:
            raise ValueError(f"{backup_id}.jobs[{job_index}] requires job.")
        script = str(raw_job.get("script") or "").strip()
        if not script:
            raise ValueError(f"{backup_id}.{job_name} requires script.")
        # Each field in one place: the folder, the retention, the secrets and the server metadata
        # are the entry's, read from the entry only - a job's copy is refused in its run
        # (``misplaced``), never preferred and never fallen back from.
        if not backup_dir:
            raise ValueError(f"{backup_id} requires backup_dir.")
        context = f"backup_restore.backups[{index}].jobs[{job_index}]"
        parsed = parse_time_window_config(raw_job, context=context)
        # The same field the restore side reads, in the same unit, handled differently:
        # backup prunes the directory it wrote to, restore prunes what it staged. One idea,
        # one spelling - see dbabrain.lib.cleanup_retention.
        # The entry states it once for its folder (one place since 2.1).
        if not cleanup_retention.states_it(entry) and cleanup_retention.states_it(raw_job):
            raise ValueError(f"{backup_id}.{job_name} states {cleanup_retention.FIELD} on the job; it is the "
                             "entry's - once, for the folder all its jobs write. Move it to the entry, "
                             "or run upgrade-config (step one-place folds the jobs' values).")
        retention_seconds = cleanup_retention.parse(entry, context=f"{backup_id}.{job_name}")
        per_type = cleanup_retention.parse_per_type(entry, context=f"{backup_id}.{job_name}",
                                                    engine=db_type, method=method)
        job_env = raw_job.get("env") or {}
        if not isinstance(job_env, dict):
            raise ValueError(f"{backup_id}.{job_name}.env must be an object.")
        if db_type == "oracle" and oracle_sid:
            stated_sid = str(job_env.get("ORACLE_SID") or "").strip()
            if stated_sid and stated_sid.upper() != oracle_sid.upper():
                raise ValueError(f"{backup_id}.{job_name}.env.ORACLE_SID {stated_sid!r} is not the entry's "
                                 f"oracle_sid {oracle_sid!r}: one entry backs up one instance.")
            job_env = {**job_env, "ORACLE_SID": oracle_sid}
        if method:
            stated_method = str(job_env.get("ORACLE_BACKUP_METHOD") or "").strip().lower()
            if stated_method and stated_method != method:
                raise ValueError(f"{backup_id}.{job_name}.env.ORACLE_BACKUP_METHOD {stated_method!r} is not the "
                                 f"entry's oracle_backup_method {method!r}.")
            job_env = {**job_env, "ORACLE_BACKUP_METHOD": method}
        if compression:
            stated_compression = str(job_env.get("RMAN_COMPRESSION") or "").strip().lower()
            if stated_compression and stated_compression != compression:
                raise ValueError(f"{backup_id}.{job_name}.env.RMAN_COMPRESSION {stated_compression!r} is not the "
                                 f"entry's oracle_rman_compression {compression!r}.")
            job_env = {**job_env, "RMAN_COMPRESSION": compression}
        for value, name, said_as in ((configure, "RMAN_CONFIGURE", "oracle_rman_configure"),
                                     (readers, "BACKUP_FILES_READABLE_BY", "backup_files_readable_by")):
            stated_here = str(job_env.get(name) or "").strip().lower()
            if value and stated_here and stated_here != value:
                raise ValueError(f"{backup_id}.{job_name}.env.{name} {stated_here!r} is not the entry's {said_as} {value!r}.")
            if value:
                job_env = {**job_env, name: value}
        level = raw_job.get("level")
        if level is not None:
            if level not in integrity.BACKUP_LEVELS:
                raise ValueError(f"{backup_id}.{job_name}.level must be one of {', '.join(integrity.BACKUP_LEVELS)}; "
                                 f"got {level!r}.")
            named = level_of_job(db_type, job_env, script) if job_env.get("BACKUP_LEVEL") else None
            if named is not None and named != level:
                raise ValueError(f"{backup_id}.{job_name}.level {level!r} is not the level its env.BACKUP_LEVEL "
                                 f"{job_env.get('BACKUP_LEVEL')!r} takes on {db_type} ({named!r}): one run, one level.")
        job_env_secrets = entry.get("env_secrets") or {}
        if not isinstance(job_env_secrets, dict):
            raise ValueError(f"{backup_id}.env_secrets must be an object of {{ENV_NAME: secret_ref}}.")
        item = BackupJob(
            backup_id=backup_id,
            job=job_name,
            db_type=db_type,
            server_id=server_id,
            script=script,
            backup_dir=backup_dir,
            cleanup_retention=retention_seconds,
            retention=per_type,
            time_window=parsed.time_window,
            active=entry_active and coerce.as_bool(raw_job.get("active"), default=True),
            env={str(k): str(v) for k, v in job_env.items()},
            env_secrets={str(k): str(v) for k, v in job_env_secrets.items()},
            server_metadata=parse_server_metadata(
                entry.get("server_metadata"),
                label=f"{backup_id}.{job_name}",
                db_type=str(entry.get("db_type") or ""),
            ),
            # Each job states its own rules - why a full backup can report every run while the
            # log/WAL job beside it, running every 15 minutes, stays quiet.
            notify=parse_backup_restore_notify(raw_job, context=context),
            offload=entry_offload,
            scope=backup_scope.parse_backup_databases(raw_job, label=f"{backup_id}.{job_name}", db_type=db_type),
            scrub_files_per_run=integrity.scrub_files_per_run(entry, label=backup_id),
            **_tuning(entry, label=backup_id),
            record_chain=record_chain is True,
            oracle_backup_method=method,
            level=str(level or ""),
            unstated=record_stated.unstated(raw_job, kind=record_stated.BACKUP_JOB, parent=entry),
            entry_unstated=entry_unstated,
            misplaced=record_stated.misplaced(raw_job, kind=record_stated.BACKUP_JOB),
            entry_misplaced=entry_misplaced,
        )
        items.append(item)
    return items


def stated_window(job: BackupJob, name: str) -> int:
    """One of the entry's two windows (``integrity.recovery_windows``), refused by name where it states none."""
    value = getattr(job, name)
    if value is None:
        raise integrity.IntegrityConfigError(f"backup {job.backup_id} states no {name} - upgrade-config writes it.")
    return int(value)


def require_job_stated(job: BackupJob) -> None:
    """Refuse a job - or the entry it belongs to - that left a field deciding its run to a default
    (0.39.0), naming each field and what it decides. Inside the job's own run, so the rest of the
    pass runs; ``upgrade-config`` writes the value the job had been running on."""
    record_stated.require_stated(job.entry_unstated, label=f"backup entry {job.backup_id}")
    record_stated.require_stated(job.unstated, label=f"backup job {job.label}")
    record_stated.require_in_place(job.entry_misplaced, label=f"backup entry {job.backup_id}",
                                   kind=record_stated.BACKUP_ENTRY)
    record_stated.require_in_place(job.misplaced, label=f"backup job {job.label}", kind=record_stated.BACKUP_JOB)


def select_due_backup_jobs(
    *,
    jobs: list[BackupJob],
    latest_runs: dict[str, Any],
    now: datetime | None = None,
    local_now: datetime | None = None,
) -> list[BackupJob]:
    """The due subset. The rule itself lives in schedule.is_due, shared with restore entries."""
    return [
        item for item in jobs
        if item.active and schedule.is_due(
            job_code=item.job_code, time_window=item.time_window,
            latest_runs=latest_runs, now=now, local_now=local_now,
        )
    ]


# --------------------------------------------------------------------------- #
# Target resolution (SSH + container come from db_instances.json, not restated here)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class BackupTarget:
    server_id: str
    host: str
    port: int
    username: str
    container_name: str
    key_file: str | None
    password_ref: str | None
    #: What runs on that machine, from db_instances.json. Carried because the spec below has to
    #: say `runtime` and a Windows SQL Server is neither a container nor a Linux host - it was
    #: hardcoded to "linux", which is right for every entry that existed before Windows had one.
    platform: str = "linux"
    #: How to reach it: ``ssh`` or ``winrm``. Independent of ``platform`` - a Windows host may run
    #: an OpenSSH server, and most of the Windows estate here is reached over WinRM instead. This
    #: used to be absent because the resolver refused anything but SSH; see its docstring.
    access: str = "ssh"
    #: WinRM only: 5986 with TLS, 5985 without.
    ssl: bool = False
    #: WinRM only, as ``cmd_access`` states them (``lib.cmd_access.winrm_fields``): how the session signs in, whether the
    #: host's certificate is checked.
    winrm_auth: str = ""
    cert_validation: bool = False
    #: ``cmd_access.smb_min_protocol``: the oldest SMB dialect its shares are read with.
    smb_min_protocol: str = ""
    #: ``cmd_access.shell`` and ``shell_version``: what runs the script there, and which version of it - a
    #: script needing more is refused before it is shipped.
    shell: str = ""
    shell_version: str = ""
    #: The instance's ``oracle_home`` (2.2): for Oracle on the host itself, the home whose ``rman`` and ``sqlplus``
    #: a backup runs - exported after the login profile, as the SID is. Empty in a container.
    oracle_home: str = ""


def resolve_backup_target(job: BackupJob, *, data_dir: str | Path | None = None) -> BackupTarget:
    return resolve_ssh_target(job.server_id, label=job.label, data_dir=data_dir)


def resolve_ssh_target(server_id: str, *, label: str, data_dir: str | Path | None = None) -> BackupTarget:
    """Find a server's command endpoint and container in db_instances.json.

    The endpoint and container name are already declared there for the metrics collectors;
    duplicating them in restore_config.json would mean two places to update when a lab host
    moves, so the backup config only names the ``server_id``.

    **SSH or WinRM.** This refused anything but SSH at first, which read as a statement about what
    the transport could do and was really a statement about what nobody had needed yet:
    ``hostcmd.run_script`` has spoken WinRM the whole time, delegating to the same
    :mod:`dbabrain.common.remote_exec` the metrics collectors use against these hosts every cycle.
    The cost of the restriction was that a Windows SQL Server reachable only over WinRM could not
    be backed up at all - it failed with ``needs cmd_access.method=ssh, got winrm`` at config
    resolution, before anything was attempted. The alternative was installing an OpenSSH server on
    such a host to satisfy a check rather than a limitation.
    """
    instance = None
    for item in data_sources.load_db_instances(data_dir):
        if str(item.get("server_id") or "").strip() == server_id:
            instance = item
            break
    if instance is None:
        raise ValueError(f"{label}: server_id not found in db_instances.json: {server_id}")

    cmd_access = instance.get("cmd_access") or {}
    if not bool(cmd_access.get("enabled", False)):
        raise ValueError(f"{label}: cmd_access is not enabled for {server_id}.")
    method = str(cmd_access.get("method") or "").strip().lower()
    if method not in SUPPORTED_BACKUP_ACCESS:
        raise ValueError(
            f"{label}: needs cmd_access.method to be one of "
            f"{', '.join(sorted(SUPPORTED_BACKUP_ACCESS))}; got {method or '<missing>'}. "
            "`local` is refused on purpose: it would back up the dbabrain container, under the "
            "target's name."
        )
    container_name = str(instance.get("container_name") or "").strip()
    platform = str(instance.get("platform") or "").strip().lower() or "linux"
    # No container_name is the engine on the host itself, on Linux as on Windows (2.2). Every backup script has run
    # there since 0.21.0 (DOCKER_CONTAINER unset), but this refused a Linux source without a container until 2.2 -
    # an Oracle installed on the host could not be backed up ("has no container_name"). What the host needs is the
    # instance's own: its oracle_home (rules R59), which instance-add and check-objects require there.

    host = str(cmd_access.get("host") or instance.get("ip") or "").strip()
    if not host:
        raise ValueError(f"{label}: no host/ip for {server_id}.")
    credential_name = str(cmd_access.get("credential_name") or "").strip()
    username, password_ref = _lookup_remote_credential(credential_name, data_dir=data_dir)
    ssl = bool(cmd_access.get("ssl", False))
    return BackupTarget(
        server_id=server_id,
        host=host,
        port=int(cmd_access.get("port") or _default_access_port(method, ssl=ssl)),
        username=username,
        container_name=container_name,
        # A key is an SSH idea; carrying one on a WinRM target would silently suppress the
        # password the transport actually needs (see spec_builder._ssh_password).
        key_file=(str(cmd_access.get("key_file") or "").strip() or None) if method == "ssh" else None,
        password_ref=password_ref,
        platform=platform,
        access=method,
        ssl=ssl,
        winrm_auth=str(cmd_access.get("winrm_auth") or "").strip(),
        cert_validation=bool(cmd_access.get("cert_validation", False)),
        smb_min_protocol=str(cmd_access.get("smb_min_protocol") or "").strip().upper(),
        shell=str(cmd_access.get("shell") or "").strip().lower(),
        shell_version=str(cmd_access.get("shell_version") or "").strip(),
        oracle_home=("" if container_name else str(instance.get("oracle_home") or "").strip()),
    )


#: Transports a backup can be run over, each implemented in :func:`dbabrain.common.hostcmd.run_script`;
#: this set is what the config resolver will accept. ``wmi``: a Windows Server 2003 host, its script
#: run under cmd.exe - the Oracle 8i export (``oracle_exp_windows.cmd``).
SUPPORTED_BACKUP_ACCESS = frozenset({"ssh", "winrm", "wmi"})


def _default_access_port(method: str, *, ssl: bool) -> int:
    """The port to use when ``cmd_access`` does not state one.

    Defaulting to 22 for every method was harmless while only SSH was allowed and is not now: a
    WinRM target with no explicit port would try to speak WinRM to an SSH port and report the host
    unreachable, which is the least informative way to be wrong.
    """
    if method == "winrm":
        return 5986 if ssl else 5985
    if method == "wmi":
        return 135
    return 22


def _lookup_remote_credential(credential_name: str, *, data_dir: str | Path | None = None) -> tuple[str, str | None]:
    if not credential_name:
        raise ValueError("cmd_access.credential_name is required for backup targets.")
    for group in data_sources.load_remote_credentials(data_dir):
        for credential in group.get("credentials") or []:
            if str(credential.get("credential_name") or "").strip() == credential_name:
                username = str(credential.get("username") or "").strip()
                if not username:
                    raise ValueError(f"Remote credential {credential_name} has no username.")
                return username, str(credential.get("password_ref") or "").strip() or None
    raise ValueError(f"Remote credential not found in users.json: {credential_name}")


# --------------------------------------------------------------------------- #
# Execution
# --------------------------------------------------------------------------- #
@dataclass
class BackupRunResult:
    job: BackupJob
    status: str
    exit_code: int | None
    duration_ms: int
    stdout: str
    stderr: str
    error_text: str | None = None
    #: The files the script wrote, from its FILE lines (``common.cli backup-database``'s ``files``).
    files: list[dict[str, Any]] = field(default_factory=list)
    #: The script started and was cut off at its timeout (``backup-database``'s ``timed_out``): it may
    #: still be running on the host, and what it wrote is not in ``files``.
    timed_out: bool = False


@declared(answers="output_backup_catalogued")
def record_in_catalog(
    catalog: BackupCatalogStore,
    item: BackupJob,
    result: BackupRunResult,
    *,
    job_run_id: int | None,
    started_at: str,
    finished_at: str,
    backup_run_id: int | None = None,
) -> dict[str, Any]:
    """Write one finished run and its files into the backup catalog; answer what was verified. ``backup_run_id``: the
    run its step 0 opened (2.5.0), written whole now.

    Every backup run is saved into the store - file name, server, checksum
    - so every run is verified. A file the script could not hash, or whose engine check failed,
    is recorded as such and makes the run an error: a backup nobody can verify is not a success.
    The run's level is its files' (``lib.integrity.LEVEL_OF_FILE_TYPE``) - a PostgreSQL job asked
    for an incremental may have taken a full - and is NULL for a run that wrote nothing.
    """
    engine = str(item.db_type or "").strip().lower()
    files = [dict(entry) for entry in result.files or []]
    levels = {integrity.LEVEL_OF_FILE_TYPE.get(str(entry.get("file_type") or "")) for entry in files}
    levels.discard(None)
    # The job's stated level (2.5.0) - the run's kind, a failed run's too, which wrote no file to read one from. A
    # job loaded before it stated one: one level when the files agree; the strongest otherwise (a level 0 run also
    # writes archivelogs).
    level = getattr(item, "level", "") or next((name for name in ("full", "diff", "log") if name in levels), None)
    rows = []
    for entry in files:
        verdict = integrity.file_verdict(entry)
        rows.append({
            "backup_id": item.backup_id, "job_run_id": job_run_id, "server_id": item.server_id,
            "database_name": entry.get("database_name") or "", "engine": engine,
            "file_name": entry.get("file_name") or "", "file_type": entry.get("file_type") or "",
            "file_path": entry.get("path") or "", "file_folder": entry.get("file_folder") or "",
            "host_path": entry.get("host_path") or "", "container_name": entry.get("container_name") or "",
            # When this file's backup began, from its FILE line. NULL where the script did not say,
            # not the run's start: a WAL segment the server archived was written before the run.
            "backup_started_at": entry.get("backup_started_at"),
            "backup_ended_at": finished_at, "size_bytes": entry.get("size_bytes"), "mtime_utc": entry.get("mtime_utc"),
            "checksum_algo": integrity.SHA256, "checksum_after_backup": entry.get("sha256"),
            "engine_verify": entry.get("engine_verify"),
            "engine_verify_text": entry.get("engine_verify_text") or "", "verdict": verdict,
            # As the script wrote it (its FILE line); NULL when the script did not say.
            "encrypted": entry.get("encrypted"),
            # Written this minute, so on disk and the stored checksum is its own; verify-backup-files
            # keeps both answers true afterwards. Unknown for a file that could not be hashed.
            "on_disk": 1, "checksum_matches": 1 if entry.get("sha256") else None,
            "last_checked_at": finished_at if entry.get("sha256") else None,
            "last_check_result": "match" if entry.get("sha256") else None,
            "checksum_last_check": entry.get("sha256"),
            # Waiting for its repository copy, when the entry has one; NULL when it has none.
            "offload_state": "pending" if (item.offload is not None and item.offload.enabled) else None,
            # Its place in the engine's log sequence, as the receipt gave it (2.1.0): absent, NULL.
            **{name: entry[name] for name in chain_coordinates.COLUMNS if entry.get(name)},
        })
    unverified = [row for row in rows if row["verdict"] != "ok"]
    status = "DONE" if result.status == "done" and not unverified else "ERROR"
    verify_results = {row["engine_verify"] for row in rows}
    run = {
        "backup_id": item.backup_id, "job_run_id": job_run_id, "server_id": item.server_id,
        "engine": engine, "level": level, "node_host": socket.gethostname(),
        "app_version": __version__, "started_at": started_at, "ended_at": finished_at,
        "status": status, "files_count": len(rows),
        "bytes_total": sum(int(row["size_bytes"] or 0) for row in rows),
        "engine_verify": ("failed" if "failed" in verify_results else "passed" if "passed" in verify_results
                          else "not_run" if rows else None),
        "error_text": str(result.error_text or "")[:2000],
        **_retention_of(item),
    }
    backup_run_id = catalog.record_backup(run=run, files=rows, backup_run_id=backup_run_id)
    return {"backup_run_id": backup_run_id, "files": len(rows), "level": level,
            "verified": len(rows) - len(unverified),
            "unverified": [f"{row['file_name']} ({row['verdict']})" for row in unverified]}


class _UnavailableCatalog:
    """Stands in for a catalog that could not be opened: every write raises with the reason, so each
    run records "the backup catalog could not be written" on its own row - one bad store does not
    stop the pass, and no run reads as recorded when it was not."""

    def __init__(self, reason: str) -> None:
        self.reason = reason

    def record_backup(self, **_kwargs: Any) -> int:
        # The run's own error, of the kind it is: the catalog could not be opened.
        raise errors.OperationFailed(self.reason)


def _open_catalog(app_config: Any) -> Any:
    try:
        return BackupCatalogStore.from_config(app_config)
    except Exception as exc:  # noqa: BLE001 - becomes each run's own error, see _UnavailableCatalog
        return _UnavailableCatalog(f"{type(exc).__name__}: {exc}")


#: What a backup folder holds that a restore uses, per engine catalog-backfill reads. SQL Server's layout
#: `<DB>/FULL|DIFF|LOG/<file>` types every file; a PostgreSQL base backup's every file under
#: `base/<stamp>_<level>/` (since 0.40.0 - its directory before), and under `wal/` a segment (24 hex digits)
#: or a backup-history file; an RMAN piece is typed by the names the Oracle scripts give it (0.35.0).
BACKFILL_PATTERNS = {"sqlserver": ["*.bak", "*.trn", "*.cer", "*.pvk"],
                     "postgresql": ["*"],
                     "oracle": ["*.bkp", "autobackup_*", "c-*"]}
_BACKFILL_NOTE = "catalog-backfill: hashed as found on the server, not verified by the engine"
_BACKFILL_NOTES = {
    "postgresql": "catalog-backfill: each file of the base backup hashed as found, as its receipt does",
    "oracle": "catalog-backfill: hashed as found, typed by its piece name (a level run's controlfile piece "
              "reads as that level)",
}


def _backfill_item(engine: str, relative: str, name: str) -> tuple[str, str, str] | None:
    """``(file_type, catalogued name, catalogued relative path)`` of one file ``file-checksum`` listed, or
    None for a file the engine's layout does not catalogue. A PostgreSQL base backup's files are each a
    row, named from their backup's directory on (``integrity.catalog_name``)."""
    if engine == "postgresql":
        parts = [part for part in relative.split("/") if part]
        if len(parts) >= 3 and parts[0] == "base" and integrity.is_base_directory("FULL_BASE", parts[1]):
            # Every file of a base backup is of its level - its backup_manifest too, as the receipt types it.
            level = "INCR_BASE" if parts[1].upper().endswith("_INCR") else "FULL_BASE"
            return level, integrity.catalog_name(relative), relative
        if (relative.startswith("wal/") or "/wal/" in relative) and (
                integrity.WAL_SEGMENT_NAME.match(name.upper()) or integrity.WAL_HISTORY_NAME.match(name.upper())):
            return "WAL", name, relative
        return None
    if engine == "oracle":
        return integrity.script_file_type(engine, relative), name, relative
    return integrity.sqlserver_file_type(relative), name, relative
#: A file written this recently may be a backup still being written: it is left for the next pass.


def catalog_backfill(
    *,
    app_config: DbaBrainConfig,
    config_path: str | Path,
    backup_id: str,
    apply: bool = False,
    max_files: int = 5000,
    data_dir: str | Path | None = None,
    key: str | None = None,
    key_base64: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Catalog the backups an entry wrote before 0.34.0 - hashed as they are found.

    Every file a restore copies is held to the checksum its backup recorded; a file taken before
    the catalog existed has none, so the gate can only compare the copy with the source
    (``uncatalogued: compare_copy``) and an entry that says ``refuse`` cannot restore it at all. This
    hashes each such file **on its own server** (``file-checksum`` with a ``folder``) and records it
    with ``baseline='backfill'`` and ``engine_verify='not_run'``. That proves the file has not changed
    since the backfill - not that it was good when written - and the row says which it is.

    A dry run unless ``apply``: the answer lists what would be written. Files already catalogued are
    left alone, and so is a file written in the last ``backfill_settle_seconds`` - the entry's (a backup running now).

    **Each file is written whole**: before a row is recorded its source is asked for its chain coordinates and its
    start and end (SQL Server's msdb, in UTC by that backup's own ``time_zone``; Oracle's SCNs), so the row is
    inserted - and hashed - with them. A file the source does not know, or gives no exact UTC for, keeps NULL;
    ``chain_coordinates`` (the declared ``output_chain_coordinates_fill``) counts them and its notes say why. The dry
    run asks too (read only) and lists each file's moments.
    """
    from dbabrain.backup_restore.spec_builder import host_block

    jobs = [job for job in load_backup_jobs(config_path) if job.backup_id == backup_id]
    if not jobs:
        raise ValueError(f"No backup entry found with backup_id={backup_id}.")
    job = jobs[0]
    engine = str(job.db_type or "").strip().lower()
    if engine == "oracle" and not str(job.env.get("ORACLE_SID") or "").strip():
        # Its files are catalogued under the SID the entry states - never a placeholder.
        raise ValueError(f"{backup_id}: states no oracle_sid - the SID its files are catalogued under. "
                         "State it on the entry (upgrade-config cannot guess it).")
    if engine not in BACKFILL_PATTERNS:
        raise ValueError(
            f"{backup_id}: catalog-backfill reads the layouts the SQL Server, PostgreSQL and Oracle backup "
            f"scripts write; a {engine or 'blank'} entry has none it knows.")
    catalog = BackupCatalogStore.from_config(app_config)
    target = resolve_backup_target(job, data_dir=data_dir)
    needs_password = not target.key_file and bool(target.password_ref)
    secrets = _load_secrets(data_dir=data_dir, key=key, key_base64=key_base64) if needs_password else {}
    host = host_block(target, secrets=secrets, data_dir=data_dir)
    settled_before = (now or datetime.now(timezone.utc)).timestamp() - job.backfill_settle_seconds
    summary: dict[str, Any] = {"backup_id": backup_id, "server_id": job.server_id, "apply": bool(apply),
                               "folders": [], "found": 0, "catalogued_already": 0, "too_new": 0,
                               "written": 0, "would_write": 0, "failed": [], "truncated": False, "files": [],
                               "chain_coordinates": None}
    logins: list[dict[str, str] | None] = []

    def source_logins() -> dict[str, str] | None:
        # Read once, and only when a file is to be asked of its source.
        if not logins:
            try:
                logins.append(_load_secrets(data_dir=data_dir, key=key, key_base64=key_base64))
            except Exception:  # noqa: BLE001 - the login is then looked up without them, and says why if it cannot
                logins.append(None)
        return logins[0]

    for folder in sorted({j.backup_dir for j in jobs if j.backup_dir}):
        listing = found_backup_files(job, engine=engine, folder=folder, host=host, catalog=catalog,
                                     container=target.container_name or "", max_files=max_files)
        summary["folders"].append(listing["folder"])
        summary["found"] += listing["found"]
        summary["truncated"] = summary["truncated"] or listing["truncated"]
        summary["catalogued_already"] += listing["catalogued_already"]
        if listing["not_a_backup"]:
            summary["not_a_backup"] = summary.get("not_a_backup", 0) + listing["not_a_backup"]
        settled: list[tuple[dict[str, Any], str]] = []
        for row, relative in listing["rows"]:
            mtime = row.get("mtime_utc")
            if mtime and datetime.fromisoformat(str(mtime).replace("Z", "+00:00")).timestamp() > settled_before:
                summary["too_new"] += 1
                continue
            settled.append(({**row, "backup_id": backup_id}, relative))
        if not settled:
            continue
        # Asked before anything is recorded, so each row is written - and hashed - with what its source knows.
        given, asked = chain_reader.given_before_recording(
            [row for row, _relative in settled], engine=engine, server_id=job.server_id, data_dir=data_dir,
            secrets=source_logins() if engine in chain_coordinates.ASKED else None)
        written = []
        for row, relative in settled:
            if len(summary["files"]) < 50:
                summary["files"].append({"file": relative, "type": row["file_type"], "size_bytes": row["size_bytes"],
                                         **{name: row.get(name) for name in chain_coordinates.TIME_COLUMNS}})
            if not apply:
                summary["would_write"] += 1
                written.append(False)
                continue
            try:
                catalog.record_backup_file(**row)
                summary["written"] += 1
                written.append(True)
            except Exception as exc:  # noqa: BLE001 - one file's row must not stop the others
                summary["failed"].append({"file": relative, "why": f"{type(exc).__name__}: {exc}"[:300]})
                written.append(False)
        summary["chain_coordinates"] = _merged_fill(summary["chain_coordinates"],
                                                    chain_reader.recorded(asked, given, written, apply=bool(apply)))
    if summary["chain_coordinates"] is None:
        summary["chain_coordinates"] = chain_reader.nothing_filled()
    return summary


def _merged_fill(before: dict[str, Any] | None, more: dict[str, Any]) -> dict[str, Any]:
    """Two folders' ``output_chain_coordinates_fill`` as one: the counts added, the failures and notes joined."""
    if before is None:
        return more
    return {key: (before[key] + more[key]) for key in more}


def found_backup_files(job: "BackupJob", *, engine: str, folder: str, host: dict[str, Any], catalog: Any,
                       container: str, max_files: int = 5000) -> dict[str, Any]:
    """Every backup file under ``folder`` on the entry's server that the catalog does not hold, hashed where it
    lies (``file-checksum``), as a catalog row with no run - ``{"folder", "found", "truncated",
    "catalogued_already", "not_a_backup", "rows": [(row, relative path)]}``. What ``catalog-backfill`` writes, and
    what a run that died left behind (2.2, :mod:`dbabrain.backup_restore.adopt`): one reading of a folder."""
    answer = common_cli.run("file-checksum", {
        "host": host, "folder": folder, "include": BACKFILL_PATTERNS[engine],
        "container": container, "max_files": int(max_files),
        "timeout_seconds": int(job.hash_timeout_seconds)},
        timeout_seconds=int(job.hash_timeout_seconds) + _HASH_MARGIN_SECONDS)
    host_folder = str(answer.get("host_folder") or folder)
    files = list(answer.get("files") or [])
    found: dict[str, Any] = {
        "folder": {"folder": folder, "host_folder": host_folder, "found": bool(answer.get("folder_found")),
                   "files": len(files)},
        "found": len(files), "truncated": bool(answer.get("truncated")), "catalogued_already": 0,
        "not_a_backup": 0, "rows": [], "listed": []}
    windows = "\\" in host_folder or ":" in host_folder[:3]
    root = host_folder.replace("\\", "/").rstrip("/")
    listed = []
    for item in files:
        normalized = str(item["path"]).replace("\\", "/")
        name = normalized.rsplit("/", 1)[-1]
        relative = (normalized[len(root) + 1:] if normalized.lower().startswith(root.lower() + "/")
                    else name)
        typed = _backfill_item(engine, relative, name)
        if typed is None:
            found["not_a_backup"] += 1
            continue
        listed.append((item, *typed))
        # Every backup file there, catalogued or not, by its catalogued name: where a base's parent is.
        found["listed"].append((typed[1], str(item["path"])))
    names = sorted({entry[2] for entry in listed})
    # A base backup catalogued before 0.40.0 as one row for its directory is catalogued already:
    # its files are not recorded beside it - one backup, one shape.
    directories = sorted({name.split("/", 1)[0] for name in names if "/" in name})
    known = catalog.stored_files(server_id=job.server_id, file_names=names + directories) if names else {}
    for item, file_type, name, relative in listed:
        if name in known or ("/" in name and name.split("/", 1)[0] in known):
            found["catalogued_already"] += 1
            continue
        parts = [part for part in relative.split("/") if part]
        separator = "\\" if windows else "/"
        file_path = folder.rstrip("/\\") + separator + relative.replace("/", separator)
        if engine == "sqlserver":
            database = parts[0] if len(parts) > 1 and file_type != "CERT" else ""
        else:
            # As the scripts' receipts say: a PostgreSQL backup is the cluster's, an RMAN piece the
            # database's - the entry's SID, refused by the caller when it states none.
            database = "cluster" if engine == "postgresql" else str(job.env.get("ORACLE_SID") or "")
        short = integrity.wal_not_whole(name, item.get("size_bytes"), file_type)
        found["rows"].append(({
            "server_id": job.server_id, "engine": engine, "database_name": database,
            "file_name": name, "file_type": file_type, "file_path": file_path,
            # The file's own folder: a base backup's file is named from its directory on, so the folder
            # is cut at the path's last separator, never by the name's length.
            "file_folder": file_path[: max(file_path.rfind("/"), file_path.rfind("\\"))],
            # The server's own path of the file catalogued - every row a file since 0.40.0.
            "host_path": str(item["path"]), "container_name": container,
            "size_bytes": item.get("size_bytes"), "mtime_utc": item.get("mtime_utc"),
            "checksum_after_backup": item.get("sha256"),
            "verdict": "verify_failed" if short else "ok",
            "engine_verify": "failed" if short else "not_run", "baseline": "backfill", "state": "present", "on_disk": 1,
            "checksum_matches": 1,
            "engine_verify_text": short or _BACKFILL_NOTES.get(engine, _BACKFILL_NOTE),
            # A WAL segment's place in the log is its name and size (2.1.0).
            **(chain_coordinates.postgresql_wal(name, item.get("size_bytes")) if file_type == "WAL" else {}),
        }, relative))
    return found


@declared(answers="output_backup_scrub")
def verify_backup_files(
    *,
    app_config: DbaBrainConfig,
    config_path: str | Path,
    backup_id: str | None = None,
    server_id: str | None = None,
    limit: int = 500,
    data_dir: str | Path | None = None,
    key: str | None = None,
    key_base64: str | None = None,
    unhashed_of_run: int | None = None,
    found_missing: bool = False,
) -> dict[str, Any]:
    """Is each catalogued backup file still on disk, and still the bytes the backup wrote?

    The files checked longest ago (or never) first, ``limit`` of them. Each is hashed on its own
    server at its ``host_path`` - the server's own path, so a stopped container does not stop the
    check - through ``common.cli file-checksum``, and the catalog holds the answer to the checksum
    IT stored (``check_backup_file``): ``on_disk``, ``checksum_matches``, ``state``. A mismatch is a
    backup that changed after it was written - the ransomware signal - and is named in the answer.

    A file its server opened and could not read (``file-checksum``'s ``unreadable``: a bad block, a CRC error) is
    ``damaged``: marked so with the host's words and the moment, nothing deleted, named under ``damaged`` once -
    with, for a log, WAL segment or archivelog, the point-in-time window its loss breaks
    (``lib.integrity.chain_gap``) - and never read again. A server that could not be reached at all is still
    ``unreadable``: not checked, said as such.

    ``unhashed_of_run``: only the files that backup run could not hash, finished now within their entry's window -
    a recover step's part of it (2.5.0).

    ``found_missing``: the files an earlier check found gone, and those alone, when a person asks (2.11): one that is back is
    held to its checksum, one its retention took is marked pruned. No scheduled check asks for them - a loss is said once.
    """
    from dbabrain.backup_restore.spec_builder import host_block

    catalog = BackupCatalogStore.from_config(app_config)
    files = catalog.files_to_check(server_id=server_id or "", backup_id=backup_id or "", limit=limit,
                                   unhashed_of_run=unhashed_of_run, found_missing=found_missing)
    jobs: dict[str, BackupJob] = {}
    # Every job's retention, per FOLDER: any job writing a folder prunes it with its own window - a
    # LOG entry's 7 days cut the FULL entry's files beside it (separate entries, one directory) -
    # so a gone file is held to every window that can reach it, not only its own entry's.
    retentions: dict[tuple[str, str], list[Any]] = {}
    for job in load_backup_jobs(config_path):
        jobs.setdefault(job.backup_id, job)
        retentions.setdefault((job.server_id, job.backup_dir.rstrip("/\\")), []).append(
            job.retention or cleanup_retention.Retention(default=job.cleanup_retention, uniform=True))
    summary: dict[str, Any] = {"checked": 0, "match": 0, "mismatch": [], "missing": [], "skipped": [],
                               "pruned": [], "unreadable": [], "unhashed": [], "hashed_late": [], "discarded": [],
                               "damaged": []}
    # Each server's files, read once and only when a damaged log needs its next full or differential.
    server_rows: dict[tuple[str, str], list[dict[str, Any]]] = {}
    now_utc = utc_now_text()
    bases: dict[str, str | None] = {}
    level_0: dict[tuple[str, str], list[dict[str, Any]]] = {}
    by_entry: dict[str, list[dict[str, Any]]] = {}
    for row in files:
        by_entry.setdefault(str(row["backup_id"]), []).append(row)

    for entry_id, rows in by_entry.items():
        job = jobs.get(entry_id)
        if job is None:
            summary["skipped"] += [{"file": r["file_name"], "why": f"backup entry {entry_id} is no longer configured"}
                                   for r in rows]
            continue
        checkable = [r for r in rows if r.get("host_path")]
        summary["skipped"] += [{"file": r["file_name"], "why": "in no mount of its container - no path on the server"}
                               for r in rows if not r.get("host_path")]
        if not checkable:
            continue
        try:
            host, paths, answer = hash_on_its_server(job, checkable, data_dir=data_dir, key=key, key_base64=key_base64)
        except Exception as exc:  # noqa: BLE001 - one unreachable server must not stop the others
            reasons = [{"file": r["file_name"], "why": f"{job.server_id}: {exc}"} for r in checkable]
            summary["skipped"] += reasons
            # Said, not swallowed: a scrub that read nothing looked exactly like a clean one.
            summary["unreadable"] += reasons
            continue
        found = {item["path"]: item for item in answer.get("files") or []}
        damaged_now = {item["path"]: item for item in answer.get("unreadable") or []}
        # Released since they were listed: the offload deletes a file at source once its copy is
        # verified and marks the row pruned - possibly between the listing above and the hashing. The
        # row as it is now says so; read from the listing, three such files once engaged the
        # lockdown.
        released = catalog.pruned_now([r["file_id"] for r in checkable
                                       if paths[r["file_id"]] not in found and paths[r["file_id"]] not in damaged_now])
        for row in checkable:
            bad = damaged_now.get(paths[row["file_id"]])
            if bad is not None:
                summary["damaged"].append(_record_damage(catalog, row, bad, now_utc=now_utc, server_rows=server_rows))
                continue
            item = found.get(paths[row["file_id"]])
            if not item and row["file_id"] in released:
                summary["pruned"].append({"server_id": row["server_id"], "file": row["file_name"],
                                          "why": released[row["file_id"]]})
                continue
            # Gone past its type's window: the backup script's own retention removed it, and the
            # catalog says so - pruned, with the window - instead of an attack's "gone".
            why = "" if item else next((reason for reason in (
                cleanup_retention.removed_by_retention(
                    retention, str(row.get("file_type") or ""), _written_from(row), now_utc=now_utc)
                for retention in retentions.get((job.server_id, job.backup_dir.rstrip("/\\")), [])) if reason), "")
            if not item and not why:
                why = _cut_by_archivecleanup(catalog, row, bases) or _before_the_level_0_needed(
                    catalog, row, level_0, retentions.get((job.server_id, job.backup_dir.rstrip("/\\")), []), now_utc=now_utc)
            if why:
                catalog.set_backup_file(row["file_id"], state="pruned", on_disk=0, pruned_by=why)
                summary["pruned"].append({"server_id": row["server_id"], "file": row["file_name"], "why": why})
                continue
            if item and not row.get("checksum_after_backup"):
                # Its run's hash step failed (verdict hash_failed): taken now, once, if the file is still the
                # one its run wrote (2.2) - then offloaded and encrypted like any other. Held to a stored
                # nothing, a dump of Oracle 8i whose SMB1 read was reset read as changed, made its entry's
                # runs CRITICAL and never left its server.
                late = catalog.take_late_checksum(row["file_id"], sha256=item.get("sha256"),
                                                  size_bytes=item.get("size_bytes"), mtime_utc=item.get("mtime_utc"),
                                                  window_seconds=stated_window(job, "late_hash_window_seconds"),
                                                  now=now_utc)
                if late.get("past_window"):
                    # Past its entry's window: nothing proved it in between, so it is deleted at its source -
                    # never offloaded, never restored - and the run that stands in for it named.
                    summary["discarded"].append(discard_unproven(
                        catalog, job, row, item, late=late, host=host, hashed_at=paths[row["file_id"]],
                        app_config=app_config))
                    continue
                if not late["taken"]:
                    summary["unhashed"].append({"server_id": row["server_id"], "file": row["file_name"],
                                                "host_path": row["host_path"], "reason": late["reason"]})
                    continue
                summary["hashed_late"].append({"server_id": row["server_id"], "file": row["file_name"],
                                               "host_path": row["host_path"], "sha256": late["sha256"],
                                               "gap_seconds": late["gap_seconds"],
                                               "window_seconds": late["window_seconds"]})
            result = catalog.check_backup_file(
                row["file_id"], checksum_now=item["sha256"] if item else None,
                size_now=item.get("size_bytes") if item else None,
                checked_by="scrub", by_run_id="verify-backup-files")
            summary["checked"] += 1
            if result == "match":
                summary["match"] += 1
            else:
                summary[result].append({"server_id": row["server_id"], "file": row["file_name"],
                                        "host_path": row["host_path"]})
    return summary


def _record_damage(catalog: Any, row: dict[str, Any], bad: dict[str, Any], *, now_utc: str,
                   server_rows: dict[tuple[str, str], list[dict[str, Any]]]) -> dict[str, Any]:
    """A stored file its server opened and could not read: marked ``damaged`` with the host's words and this moment
    - nothing deleted - and said as ``output_scrub_damaged``, with the chain its loss breaks.

    A damaged stored file is CRITICAL, once, and a broken backup chain: after a LOG backup was written onto a bad block
    of a failing USB disk, every LOG run of its entry re-read it, failed the whole batch on its CRC error and sent "13
    stored file(s) could not be re-read" 46 times."""
    reason = str(bad["reason"])  # always stated: filechecksum._unreadable_item writes the host's words
    catalog.mark_damaged(int(row["file_id"]), why=reason, at=now_utc)
    gap, whole = None, ""
    if str(row.get("file_type") or "").upper() in integrity.CHAIN_LOG_TYPES:
        key = (str(row["server_id"]), str(row.get("engine") or ""))
        if key not in server_rows:
            server_rows[key] = _server_files(catalog, server_id=key[0], engine=key[1])
        gap = integrity.chain_gap(row, server_rows[key])
        whole = integrity.chain_whole_said(row, server_rows[key])
    return {"file": {"server_id": row["server_id"], "file": row["file_name"], "host_path": row["host_path"]},
            "database_name": str(row.get("database_name") or ""), "file_type": str(row.get("file_type") or ""),
            "reason": reason, "found_at": now_utc,
            "repository_copy": str(row.get("offload_state") or "").lower() == "verified", "chain_gap": gap,
            "chain_whole": whole}


def _server_files(catalog: Any, *, server_id: str, engine: str) -> list[dict[str, Any]]:
    """The catalog's files of one server, each with its run's start (``run_started_at``) - a file a script printed no
    start for is placed by its run, as the scrub places it."""
    rows, runs = catalog.position_rows(server_id=server_id, engine=engine)
    started = {run.get("backup_run_id"): run.get("started_at") for run in runs}
    return [{**row, "run_started_at": started.get(row.get("backup_run_id"))} for row in rows]


def _chain_broken_by_run(catalog: Any, item: "BackupJob",
                         catalog_summary: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
    """Each log, WAL segment or archivelog a FAILED run wrote and could not prove (its verdict not ``ok``), with the
    point-in-time window it breaks (``output_chain_gap``) - none when the run wrote no such file, or proved each. Read
    from the run's own rows. ``(gaps, why it could not be read)``: never raises - the run's verdict stands, and a
    catalog that could not be read is said, never taken for a whole chain."""
    try:
        rows = [row for row in catalog.backup_run_rows(int(catalog_summary["backup_run_id"]))
                if str(row.get("file_type") or "").upper() in integrity.CHAIN_LOG_TYPES
                and str(row.get("verdict") or "").lower() != "ok"]
        if not rows:
            return [], ""
        server = _server_files(catalog, server_id=item.server_id, engine=str(item.db_type or "").strip().lower())
        run = catalog.backup_run(int(catalog_summary["backup_run_id"])) or {}
        gaps = [integrity.chain_gap({**row, "run_started_at": run.get("started_at")}, server) for row in rows]
        return [gap for gap in gaps if gap is not None], ""
    except Exception as exc:  # noqa: BLE001 - said in the run's message, the run's verdict stands
        return [], " ".join(f"{type(exc).__name__}: {exc}".split())[:300]


def _source_fence(job: BackupJob, row: dict[str, Any]) -> str:
    """The entry's backup folder as the file's host names it - the fence its delete is held to - or ``""`` when
    the file lies outside it (then nothing is deleted). A Windows folder is compared case-blind, as Windows does."""
    host_path = str(row.get("host_path") or "").replace("\\", "/")
    base = str(job.backup_dir or "").replace("\\", "/").rstrip("/")
    if not host_path or not base:
        return ""
    if base[1:2] == ":":
        return str(job.backup_dir).rstrip("/\\") if host_path.lower().startswith(base.lower() + "/") else ""
    file_path = str(row.get("file_path") or "").replace("\\", "/")
    if not file_path.startswith(base + "/"):
        return ""
    tail = file_path[len(base):]
    return host_path[: -len(tail)] if host_path.endswith(tail) and len(host_path) > len(tail) else ""


def discard_unproven(catalog: Any, job: BackupJob, row: dict[str, Any], item: dict[str, Any], *,
                      late: dict[str, Any], host: dict[str, Any], hashed_at: str, app_config: Any,
                      because: str = "") -> dict[str, Any]:
    """A file its run could not hash, read again only past its entry's ``late_hash_window_seconds`` - or a file of a
    run never recorded, ``because`` of what its recover step read (2.5.0, ``unrecorded``).

    A file no hash was taken of within its window has no proven origin (one hashed 48 hours late was copied,
    encrypted and released as if it had). Past the window the plain file is deleted where it lies
    (``delete-verified-file``, held to the bytes and sha256 this scrub just read: the file looked at is the file
    removed), its row pruned with why, its verdict left ``hash_failed`` so no copy, encryption or restore takes it
    - and the run that stands in for it named. Never while a lockdown is on (a delete at the source is what it
    stops), never a base backup directory, never a file outside its entry's backup folder: each is said, and the
    file stays for the next scrub."""
    replaced = catalog.replacing_run(int(row["file_id"]))
    said = {"server_id": row["server_id"], "file": row["file_name"], "host_path": row["host_path"],
            "gap_seconds": int(late["gap_seconds"]), "window_seconds": int(late["window_seconds"]), "deleted": False,
            "replaced_by_run_id": int(replaced["backup_run_id"]) if replaced else None,
            "replaced_by_started_at": _moment_text(replaced.get("started_at")) if replaced else None}
    fence = _source_fence(job, row)
    sha256, size = str(item.get("sha256") or "").lower(), item.get("size_bytes")
    reason = ""
    if lockdown_store.lockdown_on(app_config):
        reason = "a lockdown is on - deleted at its source once it is turned off"
    elif integrity.is_base_directory(str(row.get("file_type") or ""), str(row.get("file_name") or "")):
        reason = "a base backup directory - the scrub deletes single files only"
    elif not fence or hashed_at != row.get("host_path"):
        reason = (f"{row.get('host_path')} is not a file of {job.backup_dir} as its server names it - "
                  "nothing deleted")
    elif not integrity.SHA256_HEX.match(sha256) or isinstance(size, bool) or not isinstance(size, int):
        reason = "no bytes or sha256 read for it now - nothing deleted"
    if reason:
        return {**said, "reason": reason}
    ok, answer, error = common_cli.run_allowing_failure(
        "delete-verified-file", {"host": host, "path": hashed_at, "file_name": last_part(hashed_at),
                                 "size_bytes": size, "sha256": sha256, "must_be_under": fence,
                                 "timeout_seconds": int(job.hash_timeout_seconds)},
        timeout_seconds=int(job.hash_timeout_seconds) + _HASH_MARGIN_SECONDS)
    line = (answer or {}).get("file") or {}
    if not (ok and line.get("status") in ("deleted", "not_found")):
        return {**said, "reason": f"delete {line.get('status') or 'refused'} - {line.get('reason') or error}"[:500]}
    stands_in = (f"replaced by run {replaced['backup_run_id']} (started {said['replaced_by_started_at']})"
                 if replaced else "no later run of its level has ended DONE yet")
    reading = because or (f"scrub: its hash step was not finished within late_hash_window_seconds "
                          f"({said['window_seconds']} s) - read {said['gap_seconds']} s after its backup ended")
    catalog.discard_unproven(int(row["file_id"]), why=(
        f"{reading}, deleted at its source unproven, never offloaded; {stands_in}"))
    return {**said, "deleted": True, "reason": f"deleted at its source ({line.get('status')}); {stands_in}"}


def _moment_text(value: Any) -> str | None:
    """A stored moment as ``YYYY-MM-DDTHH:MM:SSZ`` - text on SQLite, a datetime on the typed store."""
    if value is None or value == "":
        return None
    if hasattr(value, "astimezone"):
        return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return str(value)


def _written_from(row: dict[str, Any]) -> str:
    """The earliest moment a stored file can have been written - its backup's start, else its run's.

    A script's window cuts a file by its write time on the server (`find -mmin`, LastWriteTime), and
    that time lies between the backup's start and its end. Held to the END, a file the script cut on
    the window's last seconds was still inside it by the catalog's clock and read as gone: twice that
    engaged the lockdown (five LOG files cut at 14 days by the script at 12:07:39, their run ended
    12:07:46). Held to the start, every file the script may cut is the window's, and one gone well
    inside it is still the signal. The end and the row's own time only where the catalog holds neither
    start."""
    return str(row.get("backup_started_at") or row.get("run_started_at") or row.get("backup_ended_at")
               or row.get("created_at") or "")


def _cut_by_archivecleanup(catalog: Any, row: dict[str, Any], bases: dict[str, str | None]) -> str:
    """Why a gone WAL segment was the archive cleanup's, or ``""``. The PostgreSQL WAL job cuts the
    archive at the START WAL of the oldest base backup kept - by position, not by age - so segments
    well inside their age window go every time a base chain is dropped. Read as gone, twenty of them
    engaged the lockdown. One that ended before the oldest kept full base began is the cleanup's;
    one after it, gone, is still the signal."""
    if str(row.get("file_type") or "").upper() != "WAL":
        return ""
    server = str(row.get("server_id") or "")
    if server not in bases:
        bases[server] = catalog.oldest_kept_base(server_id=server)
    base, ended = bases[server], str(row.get("backup_ended_at") or row.get("created_at") or "")
    if base and ended and ended < base:
        return f"pg_archivecleanup: before the oldest base backup kept ({base})"
    return ""


def _before_the_level_0_needed(catalog: Any, row: dict[str, Any], taken: dict[tuple[str, str], list[dict[str, Any]]],
                               retentions: list[Any], *, now_utc: str) -> str:
    """Why a gone archived log of Oracle was its recovery window's, or ``""`` (2.11). RMAN calls a log obsolete by what
    is in it, not by when it was backed up: old logs backed up late went five days after their backup, and 23 of them were
    told as an attack. The level 0 a restore inside the window starts from is the newest one begun before the window did - the oldest
    there is, where none is that old; a log whose last change is no later than that one's checkpoint is needed by nothing. One
    that ends after it, gone, is still the signal, and so is one whose place, incarnation or level 0 the catalog does not know."""
    if str(row.get("file_type") or "").upper() != "ARCHIVELOG":
        return ""
    ends = chain_coordinates.as_int(row.get("chain_last"))
    windows = [retention.window_for("RMAN_L0") for retention in retentions]
    if ends is None or not row.get("chain_timeline") or not windows or None in windows:
        return ""
    place = (str(row.get("server_id") or ""), str(row.get("database_name") or ""))
    if place not in taken:
        taken[place] = catalog.level_0_runs(server_id=place[0], database_name=place[1])
    runs = [run for run in taken[place] if run["incarnation"] == row["chain_timeline"]]
    opens = (coerce.as_epoch(now_utc) or 0) - max(windows)
    before = [run for run in runs if (coerce.as_epoch(run["started_at"]) or opens + 1) <= opens]
    needed = before[-1] if before else runs[0] if runs else None
    if needed is None or needed["checkpoint"] is None or ends > needed["checkpoint"]:
        return ""
    return (f"recovery window ({cleanup_retention.describe(max(windows))}): its last change {ends} is before the level 0 of "
            f"{needed['started_at']} (checkpoint {needed['checkpoint']}), the oldest a restore needs")


#: How long the transport waits past a hashing's own limit (``hash_timeout_seconds``): the process's start and
#: the answer's way back, never a second limit on the hashing itself.
_HASH_MARGIN_SECONDS = 300


def hash_on_its_server(job: BackupJob, rows: list[dict[str, Any]], *, data_dir: str | Path | None, key: str | None,
                       key_base64: str | None) -> tuple[dict[str, Any], dict[int, str], dict[str, Any]]:
    """``rows`` (each its ``file_id``, ``file_type``, ``host_path`` and ``file_path``) read and hashed where they lie:
    the ``host`` block they were read through, the path each was read under, and the ``file-checksum`` answer."""
    from dbabrain.backup_restore.spec_builder import host_block

    target = resolve_backup_target(job, data_dir=data_dir)
    needs_password = not target.key_file and bool(target.password_ref)
    secrets = _load_secrets(data_dir=data_dir, key=key, key_base64=key_base64) if needs_password else {}
    host = host_block(target, secrets=secrets, data_dir=data_dir)
    paths, answer = _hash_stored_files(rows, host=host, timeout=int(job.hash_timeout_seconds),
                                       container=getattr(target, "container_name", "") or "")
    return host, paths, answer


def _hash_stored_files(rows: list[dict[str, Any]], *, host: dict[str, Any], timeout: int,
                       container: str) -> tuple[dict[int, str], dict[str, Any]]:
    """Hash the stored files on their server: by their path on the host, and - when that cannot be
    read and the engine runs in a container - inside the container by its own path. A backup in a
    docker VOLUME (the runtime store's own) lives under /var/lib/docker, which the SSH user may
    not read: every file was skipped and the scrub said "checked 0". Answers the path each file
    was hashed under, and the ``file-checksum`` answer."""
    on_host = {r["file_id"]: integrity.hashed_path(r["file_type"], r["host_path"]) for r in rows}
    wait = timeout + _HASH_MARGIN_SECONDS
    try:
        return on_host, common_cli.run("file-checksum", {"host": host, "paths": sorted(set(on_host.values())),
                                                         "timeout_seconds": timeout}, timeout_seconds=wait)
    except Exception:
        if not container or not all(r.get("file_path") for r in rows):
            raise
    inside = {r["file_id"]: integrity.hashed_path(r["file_type"], r["file_path"]) for r in rows}
    return inside, common_cli.run("file-checksum", {
        "host": {**host, "runtime": "docker", "container": container}, "paths": sorted(set(inside.values())),
        "timeout_seconds": timeout}, timeout_seconds=wait)


def restore_candidates(*, app_config: Any, backup_id: str) -> dict[str, Any]:
    """Each chain of an entry - a full and the files that need it - newest first, with what a person
    choosing a restore point after an attack needs (0.35.0):

    * ``verified``: every member on disk, hashed ok when written and unchanged when last checked;
    * ``ended_at``: the newest member's end;
    * ``before_first_signal``: the chain ended before the catalog's first file found changed or gone,
      or before the lockdown - the newest chain may already be the attacker's (dwell time);
    * ``candidate``: both - a chain to restore from.

    Read-only: it lists, it chooses nothing.

    **The new flow** (0.39.0). A server's FULL, DIFF and LOG are three entries there, so the chains are
    read across every entry of the backup_id's server - one entry held only fulls, never a chain. A
    file released at its source is sound when its repository copy is proven (``offload_state``
    verified): read as it was, every offloaded chain was "not verified". And a chain is read by time -
    a full, then the files of its database until the next full - because ``chain_parent_file_id`` named
    an older full, or none, for a file written after its full had left the server (0.38.0's backup page
    reads it the same way).
    """
    from dbabrain.db.lockdown_store import LockdownStore

    catalog = BackupCatalogStore.from_config(app_config)
    own = catalog.chain_files(backup_id=backup_id)
    server_id = str(own[0].get("server_id") or "") if own else ""
    files = catalog.chain_files(server_id=server_id) if server_id else own
    signal = catalog.first_signal(backup_id=backup_id)
    try:
        lockdown = LockdownStore.from_config(app_config).active()
    except Exception:  # noqa: BLE001 - a lockdown that cannot be read is no signal to date chains by
        lockdown = None
    marks = [m for m in (signal, (lockdown or {}).get("started_at")) if m]
    first = min(marks) if marks else None
    by_database: dict[str, list[list[dict[str, Any]]]] = {}
    for row in sorted(files, key=lambda r: (str(r["ended_at"] or ""), int(r["file_id"]))):
        groups = by_database.setdefault(str(row["database_name"] or ""), [])
        if integrity.LEVEL_OF_FILE_TYPE.get(str(row["file_type"] or "").upper()) == "full":
            groups.append([row])
        elif groups:
            groups[-1].append(row)
        # A file before its database's first full belongs to no chain this catalog can restore.

    def sound(m: dict[str, Any]) -> bool:
        on_the_server = (m["state"] == "present" and m["verdict"] == "ok" and m["on_disk"] != 0
                         and m["checksum_matches"] != 0)
        return on_the_server or (m["verdict"] == "ok" and m["offload_state"] == "verified")

    chains = []
    for members in (group for groups in by_database.values() for group in groups):
        full = members[0]

        verified = all(sound(m) for m in members)
        ended = max(str(m["ended_at"] or "") for m in members)
        before = first is None or ended < first
        chains.append({
            "database_name": full["database_name"], "full": full["file_name"], "full_ended_at": full["ended_at"],
            "files": len(members), "ended_at": ended, "verified": verified,
            "unverified": [m["file_name"] for m in members if not sound(m)][:10],
            "offloaded": sum(1 for m in members if m["offload_state"] == "verified"),
            "on_the_server": sum(1 for m in members if m["state"] == "present"),
            "last_restored": max((str(m["last_restore_at"]) for m in members if m["last_restore_at"]), default=None),
            "before_first_signal": before, "candidate": verified and before,
        })
    chains.sort(key=lambda c: (c["database_name"] or "", c["ended_at"]), reverse=True)
    return {"backup_id": backup_id, "server_id": server_id or None,
            "backup_ids": sorted({str(f.get("backup_id") or "") for f in files}),
            "first_signal": first, "signal_from": (
                "lockdown" if first and lockdown and first == lockdown.get("started_at") else
                "a stored file changed or gone" if first else None),
            "chains": chains, "candidates": sum(1 for c in chains if c["candidate"])}


def _retention_of(item: "BackupJob") -> dict[str, Any]:
    """What a backup run records of its job's retention: the configured value and how far back
    point-in-time reaches - the shorter of the base and the log window."""
    retention = getattr(item, "retention", None)
    if retention is None:
        seconds = getattr(item, "cleanup_retention", None)
        if seconds is None:
            return {}
        return {"retention_json": json.dumps(cleanup_retention.record_of_seconds(int(seconds)), sort_keys=True),
                "pitr_reach_seconds": int(seconds)}
    reach = cleanup_retention.point_in_time_reach(retention, engine=str(item.db_type or ""))
    # One form, typed (2.2): output_retention_record - it was the integer or the config object.
    return {"retention_json": json.dumps(retention.as_record(), sort_keys=True),
            "pitr_reach_seconds": None if reach is None else int(reach)}


def repository_takes_it(catalog: Any, item: Any, catalog_summary: dict[str, Any] | None) -> bool:
    """Whether this run's files go on to the repository - its offload then says steps 4-9 (0.40.0).

    Asked of the catalog the offload reads, by the same rule (``files_to_offload``): an entry that
    offloads nothing, a run that wrote no file, or wrote only what never goes there (a certificate), or
    a catalog that cannot be read - the run's own process ends with it, so it still ends in a message."""
    offload = getattr(item, "offload", None)
    run_id = (catalog_summary or {}).get("backup_run_id")
    if offload is None or not getattr(offload, "enabled", False) or run_id is None:
        return False
    try:
        return bool(catalog.files_to_offload(backup_id=item.backup_id, limit=1, since=offload.files_since,
                                             backup_run_id=int(run_id)))
    except Exception:  # noqa: BLE001 - a catalog that cannot say: the run says its own end
        return False


def where_without_a_repository(item: Any, catalog_summary: dict[str, Any] | None) -> str:
    files = int((catalog_summary or {}).get("files") or 0)
    offload = getattr(item, "offload", None)
    if offload is None or not getattr(offload, "enabled", False):
        return f"- {files} file(s) on {item.server_id} only - this entry has no repository"
    return (f"- {files} file(s) on {item.server_id}; nothing of this run for the repository"
            if files else f"- no file written on {item.server_id}")


@declared(answers="output_ransom_check")
def _ransom_markers(item: "BackupJob", *, data_dir: Any, key: str | None,
                    key_base64: str | None) -> dict[str, Any]:
    """The files in the entry's backup folder named like ransomware's notes or encrypted files, as
    ``{"checked": bool, "markers": [names], "error": str | None}`` (2.2). A listing that could not be taken
    answered ``[]`` - no marker - and a folder nobody looked in read as a clean one."""
    from dbabrain.backup_restore.spec_builder import host_block

    if not item.backup_dir:
        return {"checked": False, "markers": [], "error": "the entry states no backup_dir to look in"}
    try:
        target = resolve_backup_target(item, data_dir=data_dir)
        needs_password = not target.key_file and bool(target.password_ref)
        secrets = _load_secrets(data_dir=data_dir, key=key, key_base64=key_base64) if needs_password else {}
        host = host_block(target, secrets=secrets, data_dir=data_dir)
        request = {"folder": item.backup_dir, "include": list(integrity.RANSOM_MARKERS), "max_files": 50,
                   "timeout_seconds": int(item.hash_timeout_seconds)}
        try:
            answer = common_cli.run("file-checksum", {**request, "host": host,
                                                      "container": target.container_name or ""})
        except Exception:
            if not target.container_name:
                raise
            # A folder in a docker volume is not readable from the host (see _hash_stored_files):
            # listed inside the container, by its own path.
            answer = common_cli.run("file-checksum", {
                **request, "host": {**host, "runtime": "docker", "container": target.container_name}})
    except Exception as exc:  # noqa: BLE001 - not looked is said, the backup stands
        return {"checked": False, "markers": [], "error": f"{type(exc).__name__}: {exc}"[:300]}
    return {"checked": True, "error": None,
            "markers": sorted(str(f.get("path") or "").replace("\\", "/").rsplit("/", 1)[-1]
                              for f in answer.get("files") or [])}


def _size_anomalies(catalog: Any, item: "BackupJob", catalog_summary: dict[str, Any] | None) -> tuple[list[str], str]:
    """Each full backup's file of this run whose size is far from the same database's and type's history, and
    why the sizes could not be compared (empty when they were).

    Only a full is judged: it holds the whole database, so it changes as the database does. A differential's
    and a log's size is the work done since the one before - on a week of real backups 2,329 of 37,121 files were
    three times off their median, every one of them ordinary, and a warning said that often is read by nobody."""
    if not catalog_summary or not catalog_summary.get("backup_run_id"):
        return [], ""
    found = []
    try:
        for row in catalog.backup_run_files(int(catalog_summary["backup_run_id"])):
            if integrity.LEVEL_OF_FILE_TYPE.get(str(row.get("file_type") or "")) != "full":
                continue
            history = catalog.earlier_sizes(backup_id=item.backup_id, database_name=row.get("database_name") or "",
                                            file_type=row.get("file_type") or "",
                                            before_run=int(catalog_summary["backup_run_id"]),
                                            file_name=str(row.get("file_name") or ""))
            why = integrity.size_anomaly(row.get("size_bytes"), history, factor=item.size_anomaly_factor,
                                         history_min=item.size_history_min)
            if why:
                found.append(f"{row.get('file_name')}: {why}")
    except Exception as exc:  # noqa: BLE001 - not a finding, and said: swallowed, it hid a check that never ran
        return found, f"{type(exc).__name__}: {exc}"[:300]
    return found, ""


def _load_secrets(
    *, data_dir: str | Path | None, key: str | None, key_base64: str | None
) -> dict[str, str]:
    """The decrypted secret store, for jobs that declare ``env_secrets``."""
    from dbabrain.lib.secret_text import resolve_cli_key

    secret_key: str | None = None
    try:
        secret_key = resolve_cli_key(key, key_base64)
    except Exception:  # noqa: BLE001 - no/invalid key on argv; the env may still carry one.
        secret_key = None
    secret_key = secret_key or resolve_store_key() or None
    try:
        return data_sources.load_secret_text(data_dir, key=secret_key) if secret_key \
            else data_sources.load_secret_text(data_dir)
    except Exception as exc:  # noqa: BLE001 - report which job needed it, in the caller.
        raise ValueError(f"Could not read the secret store for a job that needs it: {exc}") from exc


def execute_backup_job(
    job: BackupJob,
    *,
    target: BackupTarget,
    data_dir: str | Path | None = None,
    key: str | None = None,
    key_base64: str | None = None,
    env_overrides: dict[str, str] | None = None,
    backup_type: str | None = None,
) -> BackupRunResult:
    """Ship the job's script to the container host over SSH and run it there.

    The running itself moved to :mod:`dbabrain.common.backup`; what is left here is the app's half —
    read the secret store, build the spec, and translate the answer back into a ``BackupRunResult``
    the scheduler and the store rows already speak. The receipt rule, the level translation and the
    transport all live below now, so a one-off run against an unregistered machine gets exactly the
    behaviour the scheduled run gets.
    """
    request = _backup_request(job, target=target, data_dir=data_dir, key=key, key_base64=key_base64,
                              env_overrides=env_overrides, backup_type=backup_type)
    # `run_allowing_failure`, not `run`: a backup that fails is an outcome this app records, not
    # an exception it stops on. The CLI answers `success: false` with the exit code, stderr and
    # error text still in `data` — which is exactly what the job_runs row below is made of.
    asked = time.monotonic()
    _ok, result, error = common_cli.run_allowing_failure("backup-database", request)
    # A command that failed outside its own report (a refused request, an exception of its own) answers its error and
    # no data: how long it took is then what this app waited for it. Left None, the run's row broke its declaration
    # and the whole pass died on it: the run was read as a killed process - TIMEOUT - and its error lost.
    waited_ms = int((time.monotonic() - asked) * 1000)
    return BackupRunResult(
        job=job, status=result.get("status") or "error", exit_code=result.get("exit_code"),
        duration_ms=waited_ms if result.get("duration_ms") is None else result["duration_ms"],
        stdout=result.get("stdout") or "", stderr=result.get("stderr") or "",
        error_text=result.get("error") or error or None, files=list(result.get("files") or []),
        timed_out=bool(result.get("timed_out")),
    )


def _backup_request(job: BackupJob, *, target: BackupTarget, data_dir: str | Path | None, key: str | None,
                    key_base64: str | None, env_overrides: dict[str, str] | None = None,
                    backup_type: str | None = None) -> dict[str, Any]:
    """The ``backup-database`` request for ``job`` - built once, for the run and for its stop, so a
    stop reaches the run's host with the run's own login."""
    from dbabrain.backup_restore.spec_builder import backup_request_from_job

    # The store is read when *the spec* will need a secret — which is more than when the job
    # declares env_secrets. The SSH password is a secret too, and since the transport moved to
    # dbabrain.common.backup the target's password_ref is resolved here into spec.host.password
    # instead of lazily inside execute_over_ssh. A password-auth target on a job with no
    # env_secrets therefore built its spec against an empty store and failed every single run with
    # "password_ref ... is not in the secret store" — every ACME_* job at once, while the key-auth
    # CLOUD_* ones kept working because a key needs nothing decrypted.
    needs_ssh_password = not target.key_file and bool(target.password_ref)
    secrets: dict[str, str] = {}
    if job.env_secrets or needs_ssh_password:
        # Still conditional: a key-auth job that decrypts nothing keeps working on a node where
        # the passphrase is not available.
        secrets = _load_secrets(data_dir=data_dir, key=key, key_base64=key_base64)
    return backup_request_from_job(
        job, target=target, secrets=secrets, level=str(backup_type or ""),
        env_overrides=env_overrides, data_dir=data_dir,
    )


def _stopped_by_operator(store: Any, log_id: int) -> bool:
    """Whether ``backup-stop`` closed this run's row (its metadata says so)."""
    try:
        row = store.fetch_job_run(log_id)
    except Exception:  # noqa: BLE001 - a store that cannot answer leaves the runner to write its row
        return False
    if row is None:
        return False
    try:
        return bool(json.loads(row["metadata_json"] or "{}").get("stopped_by_operator"))
    except (TypeError, ValueError):
        return False


def _stop_on_host(job: BackupJob, log_id: int, *, data_dir: str | Path | None, key: str | None,
                  key_base64: str | None) -> tuple[bool, dict[str, Any], str]:
    """``common.cli backup-stop`` for one run of ``job``: its process tree on the host, then its
    sessions. Answers (stopped, the stop's data, its error) - for the operator's stop and for a run the
    transport cut off at its timeout, which go the same way to the same host with the run's own login."""
    tag = run_tag(job.backup_id, log_id)
    target = resolve_backup_target(job, data_dir=data_dir)
    request = _backup_request(job, target=target, data_dir=data_dir, key=key, key_base64=key_base64)
    _ok, data, error = common_cli.run_allowing_failure("backup-stop", {
        "run_tag": tag, "db_type": request["db_type"], "host": request["host"],
        "env": request.get("env") or {}, "timeout_seconds": int(job.stop_timeout_seconds)},
        timeout_seconds=int(job.stop_timeout_seconds) + 60)
    data = dict(data or {})
    return bool(data.get("stopped")), data, str(error or data.get("error") or "")


def _stop_timed_out_run(item: BackupJob, result: BackupRunResult, *, log_id: int, data_dir: str | Path | None,
                        key: str | None, key_base64: str | None) -> dict[str, Any]:
    """Stop on its host a run the transport cut off at its timeout, and say so on the run.

    A timeout only stops the *waiting*: a server's first LOG backup was cut at 1800 s, its script went on
    and backed up eight more databases at the same time as the next run, and the files of both were on
    the server while the catalog held only the second's. Stopping the script keeps two runs of one
    entry from ever writing side by side. What it wrote before the stop came back in no FILE line, so
    the error names ``catalog-backfill``, the one command that records such files."""
    try:
        stopped, data, error = _stop_on_host(item, log_id, data_dir=data_dir, key=key, key_base64=key_base64)
    except Exception as exc:  # noqa: BLE001 - a stop that could not run is said on the run, never lost
        stopped, data, error = False, {}, f"{type(exc).__name__}: {exc}"
    ended = (f"{len(data.get('killed') or [])} process(es), "
             f"{len(data.get('sessions_killed') or [])} session(s) ended")
    if stopped:
        said = (f"stopped on the host ({ended}); files written before the stop are not catalogued - "
                f"run catalog-backfill --backup-id {item.backup_id}")
    else:
        said = (f"NOT stopped on the host ({ended}): {error or 'something of the run is still there'} - "
                "the script may go on beside the next run")
    result.error_text = " - ".join(filter(None, [result.error_text, said]))
    return {"stopped": stopped, "pid": data.get("pid"), "killed": data.get("killed") or [],
            "sessions_killed": data.get("sessions_killed") or [],
            "sessions_left": data.get("sessions_left") or [], "process_alive": data.get("process_alive"),
            "error": "" if stopped else error}


def stop_backup_run(
    *,
    app_config: DbaBrainConfig,
    config_path: str | Path,
    backup_id: str,
    data_dir: str | Path | None = None,
    key: str | None = None,
    key_base64: str | None = None,
    logger: Any = None,
) -> dict[str, Any]:
    """Stop every running run of ``backup_id`` on its host, and close its row as stopped.

    The order is ``common.cli backup-stop``'s: the run's process tree first, then its sessions -
    where the session alone was killed, the script backed up the next database. The row is closed
    only while it still says RUNNING, and says *stopped by the operator* with what was ended; the
    runner, when its call returns, finds that and leaves it.
    """
    jobs = [job for job in load_backup_jobs(config_path) if job.backup_id == backup_id]
    if not jobs:
        raise ValueError(f"No backup entry found with backup_id={backup_id}.")
    store = DbaBrainStore.from_config(app_config)
    stops: list[dict[str, Any]] = []
    for job in jobs:
        for row in store.fetch_running_job_runs(job.job_code):
            if row["job_code"] != job.job_code:
                continue
            log_id = int(row["log_id"])
            tag = run_tag(job.backup_id, log_id)
            stopped, data, error = _stop_on_host(job, log_id, data_dir=data_dir, key=key, key_base64=key_base64)
            ended = (f"{len(data.get('killed') or [])} process(es), "
                     f"{len(data.get('sessions_killed') or [])} session(s) ended")
            message = (f"Backup {job.label} stopped by the operator - {ended}."
                       if stopped else
                       f"Backup {job.label} stop asked by the operator - {ended}, NOT fully stopped: "
                       f"{error or data.get('error') or 'something of the run is still there'}")
            try:
                previous = json.loads(row["metadata_json"] or "{}")
            except (TypeError, ValueError):
                previous = {}
            metadata = {**previous, "run_tag": tag, "stopped_by_operator": {
                "at": utc_now_text(), "stopped": stopped, "pid": data.get("pid"),
                "killed": data.get("killed") or [], "sessions_killed": data.get("sessions_killed") or [],
                "sessions_left": data.get("sessions_left") or [], "process_alive": data.get("process_alive")}}
            closed = store.update_job_run(
                log_id=log_id, level="error", status="ERROR", message=message, finished_at=utc_now_text(),
                error_text=None if stopped else (error or data.get("error") or message)[:2000],
                metadata=metadata, only_if_running=True)
            if closed:
                emit_backup_restore_event(
                    app_config=app_config, command="backup", phase="ERROR", level="warning",
                    message=message, logger=logger, started_at=row["started_at"], finished_at=utc_now_text(),
                    metadata=metadata, notify=job.notify)
            stops.append({"backup_id": job.backup_id, "job": job.job, "log_id": log_id, "run_tag": tag,
                          "stopped": stopped, "row_closed": bool(closed), "message": message, "stop": data})
    return {"backup_id": backup_id, "running": len(stops), "stops": stops,
            "stopped": bool(stops) and all(item["stopped"] for item in stops)}


@dataclass
class BackupPass:
    """One pass's due backup jobs, with the store, the catalog and the summary the workflow fills."""

    jobs: list[Any]
    due: list[Any]
    store: Any
    catalog: Any
    listed_at: str
    summary: dict[str, Any]
    #: Each job code's newest run row as the pass read it: the run before the one it starts.
    latest: dict[str, Any]
    #: Every job the pass loaded, before ``backup_id`` / ``job_name`` narrowed it: what another entry of the
    #: same server states still holds for this one (its instance bundle, 2.2).
    loaded: tuple[Any, ...] = ()


@one_connection()
def plan_backup_pass(
    *,
    app_config: DbaBrainConfig,
    config_path: str | Path,
    logger: Any = None,
    backup_id: str | None = None,
    job_name: str | None = None,
    force: bool = False,
    dry_run: bool = False,
) -> BackupPass:
    """The due backup jobs of one pass - selection only, nothing said (0.40.0).

    The messages are the outermost code's, never an inner function's: ``workflow.run_backup`` runs
    each job and says its steps; this and the functions below only answer what happened.
    """
    jobs = load_backup_jobs(config_path)
    refused = list(getattr(jobs, "refused", None) or [])
    loaded = tuple(jobs)
    if backup_id:
        jobs = [item for item in jobs if item.backup_id == backup_id]
        why = next((item["reason"] for item in refused if item["backup_id"] == backup_id), "")
        if not jobs and why:
            raise ValueError(f"backup entry {backup_id} cannot be read, so it does not run: {why}")
        if not jobs:
            raise ValueError(f"No backup entry found with backup_id={backup_id}.")
    if job_name:
        jobs = [item for item in jobs if item.job == job_name]
        if not jobs:
            raise ValueError(f"No backup job named {job_name}.")

    store = DbaBrainStore.from_config(app_config)
    catalog = _open_catalog(app_config)
    # Close and report runs abandoned at RUNNING past their timeout — a job whose process was
    # killed never got to report its own failure. See schedule.reap_stale_runs. Every job loaded, not
    # only the ones asked for; a plan closes nothing and alerts no one.
    stale = [] if dry_run else schedule.reap_stale_runs(
        store=store, app_config=app_config, logger=logger, kinds=(schedule.BACKUP_JOB_PREFIX,),
        **schedule.timeouts_of(loaded))
    listed_at = utc_now_text()
    latest_runs = store.fetch_latest_job_runs_by_job_code()
    if not backup_id and not job_name and not dry_run:
        say_refused_entries(app_config=app_config, logger=logger, refused=refused, latest_runs=latest_runs)
    # --force runs every selected job regardless of schedule; the due check is the normal path.
    # --force skips the schedule, never a run that is still in flight: two backups of the
    # same database at once is what the RUNNING row exists to prevent.
    due = ([j for j in jobs if j.active and not schedule.is_running(j.job_code, latest_runs)]
           if force else select_due_backup_jobs(jobs=jobs, latest_runs=latest_runs))

    summary: dict[str, Any] = {
        "configured": len(jobs),
        "due": len(due),
        "timed_out": stale,
        "ran": 0,
        "succeeded": 0,
        "failed": 0,
        "skipped": len(jobs) - len(due),
        "dry_run": bool(dry_run),
        "jobs": [],
        # Each entry kept out (output_refused_backup_entry): the others ran (2.2).
        "refused": refused,
    }
    return BackupPass(jobs=jobs, due=due, store=store, catalog=catalog, listed_at=listed_at, summary=summary,
                      latest=latest_runs, loaded=loaded)


def say_refused_entries(*, app_config: Any, logger: Any, refused: list[dict[str, Any]],
                        latest_runs: dict[str, Any], id_key: str = "backup_id", command: str = "",
                        noun: str = "backup") -> list[dict[str, Any]]:
    """Say each active entry the loader kept out - once per reason - and each that loads again (2.2).

    A pass runs every few seconds: an entry said on every one was 267 messages in 18 minutes of the
    one refusal that stopped every backup. Its row ``backup_restore.entry_refused. <backup_id>.error``
    holds the reason said last; the same reason is not said again, a new one is, and an entry that loads
    again after one gets ``....end``. Answers what was said, as ``output_refused_entry_said`` items.

    The restore pass says its own the same way: ``id_key`` ``restore_id``, ``command``
    ``restore_entry_refused``, ``noun`` ``restore`` - its items are ``output_refused_restore_said``."""
    from dbabrain.backup_restore.events import REFUSED_ENTRY_COMMAND

    command = command or REFUSED_ENTRY_COMMAND
    prefix = f"backup_restore.{command}."

    def newer(row: Any, than: Any) -> bool:
        return row is not None and (than is None or int(row["log_id"]) > int(than["log_id"]))

    said: list[dict[str, Any]] = []
    now = {item[id_key]: item for item in refused if item["active"]}
    for entry_id, item in now.items():
        last = latest_runs.get(f"{prefix}{entry_id}.error")
        back = latest_runs.get(f"{prefix}{entry_id}.end")
        if last is not None and str(last["error_text"] or "") == item["reason"] and not newer(back, last):
            continue
        emit_backup_restore_event(
            app_config=app_config, command=f"{command}.{entry_id}", phase="ERROR", level="error",
            message=f"{noun} entry {entry_id} is kept out of every pass - its configuration cannot be read; "
                    "the other entries run", error_text=item["reason"], logger=logger,
            metadata={id_key: entry_id, "refused": item})
        said.append({id_key: entry_id, "phase": "ERROR", "reason": item["reason"]})
    for code, row in latest_runs.items():
        if not (code.startswith(prefix) and code.endswith(".error")):
            continue
        entry_id = code[len(prefix):-len(".error")]
        # Still kept out - active or switched off - is not "loads again".
        if entry_id in {item[id_key] for item in refused} or newer(latest_runs.get(f"{prefix}{entry_id}.end"), row):
            continue
        emit_backup_restore_event(
            app_config=app_config, command=f"{command}.{entry_id}", phase="END", level="info",
            message=f"{noun} entry {entry_id} loads again - it runs on its schedule", logger=logger,
            metadata={id_key: entry_id})
        said.append({id_key: entry_id, "phase": "END", "reason": None})
    return said


def claim_backup_job(item: Any, *, store: Any, listed_at: str,
                     force: bool) -> tuple[int | None, run_clock.RunClock | None, dict[str, Any]]:
    """``(log_id, clock, {})`` once the job's run row is claimed - ``clock.started_at`` its start, and the mark its
    end is measured from - or ``(None, None, why)`` when it is not this pass's to run."""
    # Due when this run listed it is not the same as still due: an overlapping async run may have
    # taken it since, and finished it (schedule.taken_since). An explicit --force still runs.
    if not force and schedule.taken_since(store, item.job_code, listed_at):
        return None, None, {"skipped": "taken_by_another_run", "backup_id": item.backup_id, "job": item.job}
    clock = run_clock.RunClock.start()
    started_at = clock.started_at
    try:
        log_id = store.insert_job_run(
            JobRun(
                job_code=item.job_code,
                # One backup job runs at a time on one host, whatever calls it. The store's
                # unique index is what says so, so two overlapping scans cannot both start it
                # and write to the same target directory.
                claim_key=item.job_code,
                level="logging",
                status="RUNNING",
                message=f"Backup {item.label} started.",
                started_at=started_at,
                host_name=socket.gethostname(),
                metadata={"backup_id": item.backup_id, "job": item.job, "server_id": item.server_id},
            )
        )
    except RunAlreadyClaimed as exc:
        # Already running. Skipped rather than failed: the scheduler is working, and an alert
        # here would be an alert about nothing going wrong.
        return None, None, {"skipped": "already_running", "backup_id": item.backup_id, "job": item.job,
                            "detail": str(exc)}
    return log_id, clock, {}


@dataclass
class BackupOutcome:
    """What one backup job's run did - every fact its messages and its run row are written from."""

    item: Any
    log_id: int
    started_at: str
    finished_at: str
    result: Any
    level: str
    message: str
    metadata: dict[str, Any]
    catalog_summary: dict[str, Any] | None
    scrub: dict[str, Any] | None
    anomalies: list[str]
    markers: list[str]
    stopped: bool
    #: The whole receipt of a run the catalog could not be written for (2.5.0, ``unrecorded.keep``) - None otherwise.
    receipt: dict[str, Any] | None = None


def coordinates_after_run(catalog: Any, item: Any, backup_run_id: int, *, data_dir: str | Path | None, key: str | None,
                          key_base64: str | None) -> dict[str, Any]:
    """Where each file of a run just recorded sits in its engine's log sequence (``chain_reader.after_run``)."""
    try:
        secrets = _load_secrets(data_dir=data_dir, key=key, key_base64=key_base64)
    except Exception:  # noqa: BLE001 - the login is then looked up without them, and says why if it cannot
        secrets = None
    found = chain_reader.after_run(catalog, backup_run_id=backup_run_id, engine=str(item.db_type or ""),
                                   server_id=item.server_id, data_dir=data_dir, secrets=secrets)
    # And each redo thread's state while the source states it: a thread closed now holds back no moment of a chain
    # up to now. Kept on the run, never able to change its verdict.
    chain_reader.redo_threads_after_run(catalog, backup_run_id=backup_run_id, engine=str(item.db_type or ""),
                                        server_id=item.server_id, data_dir=data_dir, secrets=secrets)
    return found


def _adopt_dead_runs(item: Any, *, config_path: str | Path, store: Any, catalog: Any, started_at: str,
                     data_dir: str | Path | None, key: str | None, key_base64: str | None) -> dict[str, Any] | None:
    """:func:`dbabrain.backup_restore.adopt.adopt_dead_runs` for ``item``'s entry - never able to stop or change
    the run: what goes wrong is said on its row."""
    if isinstance(catalog, _UnavailableCatalog) or not hasattr(store, "fetch_job_runs_started_since"):
        return None
    from dbabrain.backup_restore import adopt

    try:
        from dbabrain.backup_restore.spec_builder import host_block

        jobs = load_backup_jobs(config_path)
        entry_jobs = [job for job in jobs if job.backup_id == item.backup_id]
        folders = {job.backup_dir for job in entry_jobs if job.backup_dir}
        sharing = [job for job in jobs if job.backup_id != item.backup_id and job.server_id == item.server_id
                   and job.backup_dir in folders]
        target = resolve_backup_target(item, data_dir=data_dir)

        def host() -> dict[str, Any]:
            needs_password = not target.key_file and bool(target.password_ref)
            secrets = _load_secrets(data_dir=data_dir, key=key, key_base64=key_base64) if needs_password else {}
            return host_block(target, secrets=secrets, data_dir=data_dir)

        def secrets() -> dict[str, str] | None:
            try:
                return _load_secrets(data_dir=data_dir, key=key, key_base64=key_base64)
            except Exception:  # noqa: BLE001 - the source login is then looked up without them, and says why
                return None

        return adopt.adopt_dead_runs(item, entry_jobs=entry_jobs, sharing_jobs=sharing, store=store,
                                     catalog=catalog, host=host, container=target.container_name or "",
                                     started_at=started_at, data_dir=data_dir, secrets=secrets)
    except Exception as exc:  # noqa: BLE001 - said on the run, the backup runs whatever this answers
        # One shape (2.2): the declared `output_backup_adopt`, nothing adopted, and why.
        return {**adopt.nothing_adopted(), "error": " ".join(f"{type(exc).__name__}: {exc}".split())[:300]}


@declared(answers="output_backup_run_metadata", attribute="metadata")
def run_claimed_backup_job(
    item: Any,
    *,
    log_id: int,
    clock: run_clock.RunClock,
    app_config: DbaBrainConfig,
    config_path: str | Path,
    store: Any,
    catalog: Any,
    data_dir: str | Path | None = None,
    key: str | None = None,
    key_base64: str | None = None,
    env_overrides: dict[str, str] | None = None,
    backup_type: str | None = None,
    dry_run: bool = False,
    backup_run_id: int | None = None,
    last_run: Any = None,
    counted_from: str | None = None,
) -> BackupOutcome:
    """Run one claimed job: the backup on its server, the catalog, the scrub, the markers, the metadata
    export - and answer what happened. Says nothing, and leaves the run row open: the workflow says
    step 3 before it closes it (:func:`close_backup_job`). ``clock``: the claim's (:func:`claim_backup_job`) - the
    run's start, and its end measured from it. ``backup_run_id``: the catalog's run its step 0 opened (2.5.0), written
    whole with its files. ``last_run``: the job's run before this one, for a scheduled run - after a failed one the
    databases it did back up are left out (``retry_scope``). ``counted_from``: the moment the job's next run is counted
    from, where that is not this run's start."""
    started_at = clock.started_at
    left_out: dict[str, Any] = {"databases": [], "counted_from": None}
    # What a run of this entry that died had written, catalogued before this run writes its own (2.2).
    adopted = None if dry_run else _adopt_dead_runs(item, config_path=config_path, store=store, catalog=catalog,
                                                    started_at=started_at, data_dir=data_dir, key=key,
                                                    key_base64=key_base64)
    try:
        # Before anything reaches the host: a job whose run a default would decide is refused,
        # recorded as this run's error like any other (0.39.0).
        require_job_stated(item)
        target = resolve_backup_target(item, data_dir=data_dir)
        job_env = dict(env_overrides or {})
        # What a stop finds this run by on its host: the script's pid file and its sessions'
        # host_name (0.34.0).
        job_env[RUN_TAG_ENV] = run_tag(item.backup_id, log_id)
        if str(item.db_type).lower() == "postgresql" and not isinstance(catalog, _UnavailableCatalog):
            # The WAL job lists the segments after the newest one the catalog holds: the
            # archive is written by PostgreSQL, not by the job, so only the store knows where
            # the last run left off (0.34.0). Ignored by the base backup script.
            # Absent, not empty, before the catalog holds a segment: the spec refuses an empty
            # env value (it is how a missing secret arrives), and the script reads absent as
            # "from the first segment". Sent empty, the store's own WAL job failed its first
            # run.
            last_wal = catalog.last_file_name(backup_id=item.backup_id, file_type="WAL")
            if last_wal:
                job_env.setdefault("CATALOG_AFTER", last_wal)
        # A certificate the vault holds is not exported beside the backups again (0.37.0): it was
        # taken off the server on purpose. Absent when the vault holds none or cannot be read -
        # the script then exports as it always did.
        from dbabrain.backup_restore.certificate_take import HELD_ENV, held_thumbprints

        held = held_thumbprints(app_config, item)
        if held:
            job_env.setdefault(HELD_ENV, held)
        # Read here, once a dead run's files are catalogued above: what it had backed up is left out too.
        left_out = retry_scope.read(item, last_run=last_run, catalog=catalog, started_at=started_at)
        job_env.update(retry_scope.script_env(left_out))
        # backup_type travels as a word, not as a translated BACKUP_LEVEL: the same word maps
        # to a different level per engine (and a --backup-id can select jobs of more than one),
        # so the translation belongs where the engine is known — once, in the spec.
        result = execute_backup_job(
            item, target=target, data_dir=data_dir, key=key, key_base64=key_base64,
            env_overrides=job_env, backup_type=backup_type,
        )
    except (ValueError, SshError, OSError) as exc:
        result = BackupRunResult(
            job=item, status="error", exit_code=None, duration_ms=0,
            stdout="", stderr=str(exc), error_text=str(exc),
        )
    except Exception as exc:  # noqa: BLE001 - one job's failure must not stop the pass.
        # A `common.cli` child that printed no JSON (crash, OOM, import error) raises
        # CommonCliError - a RuntimeError - which used to leave this function: every job after
        # it in the pass was skipped and its own row stayed RUNNING.
        text = f"{type(exc).__name__}: {exc}"
        result = BackupRunResult(
            job=item, status="error", exit_code=None, duration_ms=0,
            stdout="", stderr=text, error_text=text,
        )

    timeout_stop: dict[str, Any] | None = None
    if result.timed_out and not dry_run:
        timeout_stop = _stop_timed_out_run(item, result, log_id=log_id, data_dir=data_dir, key=key,
                                           key_base64=key_base64)

    # Only after the data backup succeeded, and never able to change its verdict: a metadata
    # export that could not read sys.credentials must not turn a good backup into a failed
    # one, which is why export_for_backup returns its failure instead of raising. Exporting
    # after a FAILED backup would be worse than useless - it would pair a fresh bundle with
    # no backup to restore it beside.
    server_metadata_result = None
    if result.status == "done":
        server_metadata_result = export_for_backup(
            item.server_metadata,
            server_id=item.server_id,
            bundle_dir=instance_bundle_dir(item.server_id),
            data_dir=data_dir,
        )

    # Its start plus its length on the monotonic clock, never a second reading of the wall clock: two runs
    # straddled a daily step back of their host's clock and were stored ending before they started.
    finished_at = clock.ended_at()
    # Every run into the backup catalog, a failed one too (0.34.0). A file left unverified, or
    # a catalog that cannot be written, turns the run into an error: every run is verified and
    # recorded, and a green run that is neither is the failure this exists to end.
    catalog_summary: dict[str, Any] | None = None
    receipt: dict[str, Any] | None = None
    try:
        catalog_summary = record_in_catalog(catalog, item, result, job_run_id=log_id, started_at=started_at,
                                            finished_at=finished_at, backup_run_id=backup_run_id)
        if catalog_summary["unverified"] and result.status == "done":
            result.status = "error"
            result.error_text = ("written but not verified: "
                                 + ", ".join(catalog_summary["unverified"][:10]))
    except Exception as exc:  # noqa: BLE001 - recorded on the run, never lost in a traceback
        if result.files and not dry_run:
            # Nothing but this receipt names the files it wrote: kept whole, with the script's own verdict, before the
            # failure is said (2.5.0) - the backup that records them later reads it.
            receipt = unrecorded.receipt_of(item, result, job_run_id=log_id, backup_run_id=backup_run_id,
                                            started_at=started_at, ended_at=finished_at)
        if result.status == "done":
            result.status = "error"
        result.error_text = " ".join(filter(None, [
            result.error_text, f"the backup catalog could not be written: {type(exc).__name__}: {exc}"]))
        if receipt is not None:
            try:
                result.error_text += f" - its receipt is kept in {unrecorded.keep(receipt, runtime_dir=app_config.runtime_dir)}"
            except OSError as kept:
                result.error_text += f" - and its receipt could not be written on this node: {kept}"
    # Where each file sits in its engine's log sequence, asked of the source while it knows (2.1.0): what the
    # receipt did not give - SQL Server's msdb LSNs, Oracle's SCNs. Never able to change the run's verdict.
    if catalog_summary and catalog_summary.get("files") and not dry_run:
        catalog_summary["chain_coordinates"] = coordinates_after_run(
            catalog, item, int(catalog_summary["backup_run_id"]), data_dir=data_dir, key=key, key_base64=key_base64)
    # A failed run that left a log it wrote unproven breaks its chain: a LOG was written onto a
    # bad block, its run ended ERROR, and the message said nothing of the chain. Never able to
    # change the run's verdict; a chain it cannot read is said on the row.
    chain_broken, chain_unread = (_chain_broken_by_run(catalog, item, catalog_summary)
                                  if result.status != "done" and catalog_summary and catalog_summary.get("files")
                                  and not dry_run else ([], ""))
    # The rolling scrub: the entry's older files, the ones checked longest ago first,
    # re-hashed where they lie. Not on a failed run - its host may be the reason it failed.
    scrub: dict[str, Any] | None = None
    if result.status == "done" and item.scrub_files_per_run and not dry_run:
        try:
            scrub = verify_backup_files(app_config=app_config, config_path=config_path,
                                        backup_id=item.backup_id, limit=item.scrub_files_per_run,
                                        data_dir=data_dir, key=key, key_base64=key_base64)
        except Exception as exc:  # noqa: BLE001 - a scrub that could not run is said, the backup stands
            scrub = {"error": f"{type(exc).__name__}: {exc}"[:300]}
    # What ransomware leaves in a folder: looked for by name only, so it costs a listing.
    ransom_check: dict[str, Any] | None = None
    if result.status == "done" and not dry_run:
        ransom_check = _ransom_markers(item, data_dir=data_dir, key=key, key_base64=key_base64)
    markers: list[str] = list((ransom_check or {}).get("markers") or [])
    level = "logging" if result.status == "done" else "error"
    message = (
        f"Backup {item.label} finished: {result.status}"
        + (f" (exit {result.exit_code})" if result.exit_code is not None else "")
    )
    # The REASON goes in the message, not only in error_text. Both are written to the run row,
    # but only the message reaches backup.log, the Telegram alert and the workflow summary - so
    # a failure read anywhere but the store said "error (exit 1)" and nothing else. Once a
    # backup failed every cycle, and its cause - `pg_basebackup failed (level=INCR); partial
    # target removed` - was sitting in job_runs.error_text and nowhere a person was looking. A
    # script's own words are the diagnosis; the exit code is not.
    _reason = " ".join(str(result.error_text or "").split())
    if result.status != "done" and _reason:
        message += f" - {_reason[:300]}"
    metadata = {
        "backup_id": item.backup_id,
        "job": item.job,
        "server_id": item.server_id,
        **({"adopted": adopted} if adopted and (adopted.get("dead") or adopted.get("error")) else {}),
        "exit_code": result.exit_code,
        "duration_ms": result.duration_ms,
        "stdout_tail": stdout_excerpt(result.stdout),
    }
    if left_out["databases"]:
        metadata["left_out"] = left_out
        message += f" - {retry_scope.said(left_out)}"
    counted_from = counted_from or left_out["counted_from"]
    if counted_from:
        metadata["counted_from"] = counted_from
    if timeout_stop is not None:
        metadata["timeout_stop"] = timeout_stop
        if not timeout_stop["stopped"]:
            # A script still running on the host after its run was closed: the next run would start
            # beside it, so it is not an ordinary failed backup.
            level = "critical"
    if catalog_summary is not None:
        metadata["catalog"] = catalog_summary
        if catalog_summary["files"]:
            message += (f" - {catalog_summary['verified']}/{catalog_summary['files']} file(s) "
                        "hashed and verified")
    if chain_unread:
        message += f" - whether a log it wrote breaks its chain could not be read: {chain_unread}"
    if chain_broken:
        # CRITICAL, not the run's ERROR: what was lost is every point in time until the chain starts again.
        level = "critical"
        metadata["chain_broken"] = chain_broken
        message += "".join(f" - {integrity.chain_gap_said(gap)}" for gap in chain_broken[:3])
        if item.late_hash_window_seconds:
            message += (f" (unless a later pass hashes it within late_hash_window_seconds, "
                        f"{int(item.late_hash_window_seconds)} s)")
    if ransom_check is not None and not ransom_check["checked"]:
        metadata["ransom_check"] = ransom_check
        message += f" - backup folder not looked at for ransom markers: {ransom_check['error']}"
    if markers:
        # Not a backup: an attack. CRITICAL, named - and what to do about it is the DBA's.
        level = "critical"
        metadata["ransom_markers"] = markers[:20]
        message += f" - RANSOM MARKERS in {item.backup_dir}: {', '.join(markers[:5])} - {lockdown_store.BY_HAND}"
    anomalies, sizes_unread = _size_anomalies(catalog, item, catalog_summary)
    if sizes_unread:
        message += f" - file sizes not held to their history: {sizes_unread}"
    if anomalies:
        metadata["size_anomalies"] = anomalies[:10]
        if level == "logging":
            level = "warning"
        message += " - SIZE far from its history: " + "; ".join(anomalies[:3])
    if scrub is not None:
        changed, gone = scrub.get("mismatch") or [], scrub.get("missing") or []
        unreadable = scrub.get("unreadable") or []
        damaged = scrub.get("damaged") or []
        # Counted, under names of their own (2.2): `mismatch` and the rest are the scrub's LISTS in
        # output_backup_scrub, and one name says one fact.
        metadata["scrub"] = {"checked": scrub.get("checked", 0), "match": scrub.get("match", 0),
                              "mismatch_count": len(changed), "missing_count": len(gone),
                              "pruned_count": len(scrub.get("pruned") or []), "unreadable_count": len(unreadable),
                              "unhashed_count": len(scrub.get("unhashed") or []),
                              "hashed_late_count": len(scrub.get("hashed_late") or []),
                              "discarded_count": len(scrub.get("discarded") or []), "damaged_count": len(damaged),
                              "error": scrub.get("error")}
        discarded = scrub.get("discarded") or []
        if discarded:
            # Never proven within its window: a backup that will not be offloaded or restored - a warning,
            # with the run that stands in for it, never a change (nothing was stored to change from).
            if level == "logging":
                level = "warning"
            first = discarded[0]
            message += (f" - SCRUB: {len(discarded)} file(s) never hashed within late_hash_window_seconds: "
                        f"{first.get('file')} {str(first.get('reason') or '')[:200]}")
        if damaged:
            # Read by its server and its bytes unreadable: a backup lost, said once - the file is never offered
            # again - and CRITICAL, with the chain a lost log breaks.
            level = "critical"
            for bad in damaged[:3]:
                message += (f" - DAMAGED stored backup {bad['file']['file']} ({bad['database_name']}, "
                            f"{bad['file_type']}) on {bad['file']['server_id']}: {bad['reason'][:200]}")
                if bad.get("chain_gap"):
                    message += f"; {integrity.chain_gap_said(bad['chain_gap'])}"
                elif bad.get("repository_copy"):
                    message += "; its repository copy is proven and carries it"
                elif bad.get("chain_whole"):
                    message += f"; {bad['chain_whole']}"
            if len(damaged) > 3:
                message += f" - and {len(damaged) - 3} more damaged"
        if unreadable and not (changed or gone):
            # Not an attack, and not a clean scrub either: the files could not be read at all.
            if level == "logging":
                level = "warning"
            message += (f" - SCRUB could not read {len(unreadable)} stored file(s): "
                        f"{str(unreadable[0].get('why') or '')[:200]}")
        if changed or gone:
            # A stored backup changed after it was written, or vanished: the ransomware signal.
            # CRITICAL whatever tonight's backup did - the backup stands, this is another finding.
            level = "critical"
            names = ", ".join(str(f.get("file")) for f in [*changed, *gone][:5])
            message += (f" - SCRUB: {len(changed)} stored backup file(s) changed after they were written, "
                        f"{len(gone)} gone: {names} - {lockdown_store.BY_HAND}")
        elif scrub.get("checked"):
            message += f" - {scrub['checked']} older file(s) re-hashed, all unchanged"
    if server_metadata_result is not None:
        metadata["server_metadata"] = summarize_server_metadata(server_metadata_result)
        # Named in the message because the alternative is an operator having to open the run
        # row to discover the bundle beside tonight's backup is yesterday's.
        if not server_metadata_result.get("ok", False):
            message += " (server metadata export FAILED - see metadata.server_metadata)"
            # A warning on the run, never its failure: the export runs only after a good backup, and that
            # backup stands. Left at `logging`, step 3 went out green with the failure a line inside it.
            if level == "logging":
                level = "warning"
    stopped = _stopped_by_operator(store, log_id)
    if stopped:
        # backup-stop closed this row and said so; what the killed script left behind (a WinRM
        # error, a broken pipe) is not news, and must not replace "stopped by the operator".
        result.status = "stopped"
    return BackupOutcome(item=item, log_id=log_id, started_at=started_at, finished_at=finished_at, result=result,
                         level=level, message=message, metadata=metadata, catalog_summary=catalog_summary,
                         scrub=scrub, anomalies=anomalies, markers=markers, stopped=stopped, receipt=receipt)


def close_backup_job(outcome: BackupOutcome, *, store: Any) -> None:
    """Close the job's run row - after its step 3 is said, so the copy can never be told first."""
    if outcome.stopped:
        return
    result = outcome.result
    store.update_job_run(
        log_id=outcome.log_id,
        level=outcome.level,
        status=result.status.upper(),
        message=outcome.message,
        finished_at=outcome.finished_at,
        duration_ms=result.duration_ms,
        error_text=result.error_text,
        metadata=outcome.metadata,
    )


def refused_outcome(item: Any, *, log_id: int, clock: run_clock.RunClock, error: str, step: int = 0) -> BackupOutcome:
    """A run refused at its step 0 (2.5.0): nothing ran on the host, and its row closes ``ERROR`` with why - counted
    as a failed run, as a job a default would decide always was (0.39.0). ``step``: a run an exception stopped
    later, before its backup answered, closes the same way and names that step - its row left open was read as
    TIMEOUT by the next pass."""
    result = BackupRunResult(job=item, status="error", exit_code=None, duration_ms=0, stdout="", stderr=error,
                             error_text=error)
    return BackupOutcome(item=item, log_id=log_id, started_at=clock.started_at, finished_at=clock.ended_at(),
                         result=result, level="error", message=(f"Backup {item.label} refused at its step 0: {error}" if not step
                                  else f"Backup {item.label} failed at its step {step}: {error}"),
                         metadata={"backup_id": item.backup_id, "job": item.job, "server_id": item.server_id,
                                   **({} if step else {"refused_at_plan": error})},
                         catalog_summary=None, scrub=None, anomalies=[], markers=[], stopped=False)


def count_backup(summary: dict[str, Any], outcome: BackupOutcome) -> None:
    result = outcome.result
    summary["succeeded" if result.status == "done" else "failed"] += 1
    summary["jobs"].append({"job": outcome.item.label, "status": result.status,
                            "exit_code": result.exit_code, "duration_ms": result.duration_ms})
