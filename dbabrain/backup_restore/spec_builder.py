"""Turning a configured backup entry into the complete request ``common.cli backup-database`` takes.

This is the half that reads data, and it lives here because reading data is an app's job:
``restore_config.json`` for the entry, ``db_instances.json`` for the host behind a ``server_id``,
and the encrypted store for the passwords. ``common`` does none of that - it is handed the answers.

It also built a ``RestoreSpec`` for ``common.cli restore-database`` until 0.24.0; that command was a
third route for a SQL Server restore and went (rules R43), and the spec with it.
"""

from __future__ import annotations

from dbabrain.lib import errors
from dbabrain.lib import backup_scope, cmd_access
from pathlib import Path
from typing import Any

from dbabrain.lib.paths import resolve_tool_path
from dbabrain.lib.timezone import display_now


class SpecBuildError(errors.ConfigError):
    """The entry cannot be turned into a complete request: a secret or a script it names is missing."""


#: The SQL Server folders a backup writes, each pruned by its own window.
SQLSERVER_RETENTION_TYPES = ("FULL", "DIFF", "LOG")
#: PostgreSQL's two: the base chains (an INCR_BASE goes with its chain, so FULL_BASE's window is the
#: chain's) and the WAL archive.
POSTGRESQL_RETENTION_TYPES = ("FULL_BASE", "WAL")
#: Oracle's: the level 0 sets RMAN's recovery window (a level 1 goes with its chain), the
#: archived logs on disk, and the controlfile and spfile backups.
ORACLE_RETENTION_TYPES = ("RMAN_L0", "ARCHIVELOG", "CONTROLFILE", "SPFILE")
RETENTION_TYPES_BY_ENGINE = {"sqlserver": SQLSERVER_RETENTION_TYPES, "mssql": SQLSERVER_RETENTION_TYPES,
                             "postgresql": POSTGRESQL_RETENTION_TYPES, "postgres": POSTGRESQL_RETENTION_TYPES,
                             "oracle": ORACLE_RETENTION_TYPES}
#: An Oracle export: one type, its dump.
ORACLE_EXPORT_RETENTION_TYPES = {"exp": ("EXP_DUMP",), "expdp": ("EXPDP_DUMP",)}


def _retention_kinds(job: Any) -> tuple[str, ...] | None:
    """The types a job's per-type retention is handed by - an Oracle export's by its method."""
    method = str(getattr(job, "oracle_backup_method", "") or "")
    if str(getattr(job, "db_type", "")).lower() == "oracle" and method in ORACLE_EXPORT_RETENTION_TYPES:
        return ORACLE_EXPORT_RETENTION_TYPES[method]
    return RETENTION_TYPES_BY_ENGINE.get(str(getattr(job, "db_type", "")).lower())


#: Types whose ``keep`` the engine cannot carry out: RMAN's policy is a window, and archived logs
#: kept for ever fill the archive destination until the database stops.
NO_KEEP = {"RMAN_L0", "ARCHIVELOG"}


def _retention_per_type_env(job: Any) -> dict[str, str]:
    """``RETENTION_<TYPE>_SECONDS`` for a job whose retention names types (0.35.0): each type cut
    by its own window - seconds, or ``keep``. SQL Server's FULL / DIFF / LOG folders instead of one
    window over all three, where the job with the shortest decided for its siblings' files too;
    PostgreSQL's base chains and WAL archive. The one-window form sends nothing new;
    ``RETENTION_DAYS`` stays the longest, so a script from before reads what it always did and
    removes nothing early."""
    retention = getattr(job, "retention", None)
    kinds = _retention_kinds(job)
    if retention is None or getattr(retention, "uniform", True) or not kinds:
        return {}
    env = {}
    for kind in kinds:
        window = retention.window_for(kind)
        if window == 0:
            # 0 is "no age gate" in the one-window form. Per folder it would cut every file below
            # the newest full at once; a window says how long, or the folder is kept.
            raise ValueError(f"{job.label}: cleanup_retention.{kind} is 0 - per file type, a window "
                             "takes seconds (at least 60) or \"keep\".")
        if window is None and kind in NO_KEEP:
            raise ValueError(f"{job.label}: cleanup_retention.{kind} is keep - RMAN's recovery window and the "
                             "archived logs on disk need a window in seconds.")
        env[f"RETENTION_{kind}_SECONDS"] = "keep" if window is None else str(int(window))
    return env


def _source_age_cut_before(job: Any) -> int | None:
    """``lib.offload.source_age_cut_before`` for one job: whether its retention keeps every file type
    of its engine is read off the job's own windows."""
    from dbabrain.lib import offload as offload_rules

    retention = getattr(job, "retention", None)
    kinds = _retention_kinds(job) or ()
    keeps = bool(kinds) and retention is not None and all(retention.window_for(kind) is None for kind in kinds)
    return offload_rules.source_age_cut_before(getattr(job, "offload", None), db_type=str(getattr(job, "db_type", "")),
                                               keeps_every_type=keeps, label=job.label)


def _secret(ref: str, secrets: dict[str, str], *, where: str) -> str:
    """Resolve one secret ref, or say which field wanted it. An empty password reaches the target
    as a failed login, which is a much worse place to discover a missing ref."""
    if not ref:
        return ""
    value = secrets.get(ref, "")
    if not value:
        raise SpecBuildError(
            f"{where} maps to secret ref {ref!r}, which is not in the secret store. Add it, or "
            "pass --key/--key-base64 so the store can be read."
        )
    return str(value)


def backup_request_from_job(
    job: Any, *, target: Any, secrets: dict[str, str], level: str = "",
    env_overrides: dict[str, str] | None = None, dry_run: bool = False,
    data_dir: str | Path | None = None,
) -> dict:
    """The ``backup-database`` request for one configured job — every lookup already resolved.

    This is the seam the layering rests on, and it is the app's half of it: ``restore_config.json``
    produced the job, ``db_instances.json`` produced the target, and the secret store turned each
    ``env_secrets`` ref into the value the script will read. What crosses to ``common`` is a plain
    object with no reference to any of that, so the same call works for a scheduled run and for a
    one-off against a machine in no inventory at all.
    """
    env: dict[str, str] = {"BACKUP_DIR": job.backup_dir}
    # The weekly-full rule in the PostgreSQL and Oracle scripts ("Sunday") is a day in THIS node's
    # configured timezone. Left to the script it read the host's clock, which may be UTC - a
    # Sunday that began seven hours late on a +07 node. Set before job.env so a job can pin it.
    env["DBABRAIN_WEEKDAY"] = str(display_now().isoweekday())
    if target.container_name:
        # Omitted rather than sent empty on a host with no container: the spec refuses an empty
        # env value, because an empty value is how a missing secret arrives. A Windows SQL Server
        # runs the engine natively and has nothing to `docker exec` into.
        env["DOCKER_CONTAINER"] = target.container_name
    if job.retention_days is not None:
        env["RETENTION_DAYS"] = str(job.retention_days)
    # A window under a day, exactly. Beside the days, not instead of them: each script prunes the
    # way its engine does, and RMAN's recovery window is whole days - Oracle reads the days (one,
    # at least), SQL Server and PostgreSQL read these seconds. See BackupJob.retention_seconds.
    if getattr(job, "retention_seconds", None) is not None:
        env["RETENTION_SECONDS"] = str(job.retention_seconds)
    env.update(_retention_per_type_env(job))
    # The age window cuts only what never goes to the repository (0.39.0): an entry whose files the
    # repository copy releases states the moment they start going there, or keep.
    cut_before = _source_age_cut_before(job)
    if cut_before is not None:
        env["RETENTION_ONLY_BEFORE"] = str(cut_before)
    # The databases, from the job's own list (0.34.0) - stated on every job, never left to a code
    # default (R50): a job with none stated is refused here, before anything is shipped.
    env.update(backup_scope.script_env(backup_scope.require_backup_databases(
        getattr(job, "scope", None), label=job.label)))
    env.update(job.env)
    for name, ref in (job.env_secrets or {}).items():
        env[name] = _secret(str(ref), secrets, where=f"{job.label}.env_secrets.{name}")
    # CLI --env wins over config: it exists for the one-off run (a level 0 baseline outside the
    # Sunday schedule) and must not be silently overruled by the job's own settings.
    env.update(env_overrides or {})
    env.update(_oracle_home_env(job, target, env))

    script_path = _script_path(job.script, label=job.label, data_dir=data_dir)
    _refuse_a_script_the_host_cannot_run(job, target, script_path)
    return {
        "db_type": job.db_type,
        "label": job.label,
        "level": level,
        "script_path": str(script_path),
        "env": env,
        "host": host_block(target, secrets=secrets, data_dir=data_dir),
        # The job's own window, as stated: 0 is no limit (0.39.0). It was `or 3600`, so a stated 0 ran
        # under an hour nobody wrote; an unstated one is refused with the job before it gets here.
        "timeout": _stated_timeout(job),
        # How long the new files' hashing may take: the entry's, never the command's own.
        "hash_timeout_seconds": int(job.hash_timeout_seconds),
        "dry_run": dry_run,
    }


def _oracle_home_env(job: Any, target: Any, env: dict[str, str]) -> dict[str, str]:
    """``ORACLE_HOME`` for an RMAN backup of Oracle on a Linux host itself (2.2): the instance's ``oracle_home`` (rules
    R59), which the scripts export after the login profile, with its ``bin`` first on ``PATH`` - as they export the
    SID. A host may hold two homes, and the profile is not the instance's word. In a container, or on Windows (the 8i
    export states its own home), nothing is added. A job whose env names another home is refused: the home is the
    instance's, stated once."""
    if str(getattr(job, "db_type", "") or "").lower() != "oracle" or getattr(target, "container_name", "") \
            or str(getattr(target, "platform", "") or "linux").lower() == "windows":
        return {}
    home = str(getattr(target, "oracle_home", "") or "").strip()
    if not home:
        raise SpecBuildError(f"{job.label}: {target.server_id} runs Oracle on the host itself and states no oracle_home "
                             "- the home whose rman runs the backup; none is looked for (rules R59). Add it to its "
                             "db_instances.json record.")
    stated = str(env.get("ORACLE_HOME") or "").strip()
    if stated and stated != home:
        raise SpecBuildError(f"{job.label}: env.ORACLE_HOME {stated!r} is not {target.server_id}'s oracle_home {home!r} "
                             "- the home is the instance's, stated once; take it off the job.")
    return {"ORACLE_HOME": home}


def _refuse_a_script_the_host_cannot_run(job: Any, target: Any, script_path: Path) -> None:
    """Refuse, before anything is shipped, a script the host's stated shell cannot run.

    A Windows Server 2012 host runs PowerShell 3.0; the script used a 5.0 cmdlet and died 0.7 s into its
    first FULL, at night, with a message about `&`. Stated in ``cmd_access.shell_version``, the same
    mismatch is a refusal naming both versions, in the dry run as well.
    """
    from dbabrain.lib.cmd_access import script_refusal

    refusal = script_refusal(script_path.name, script_path.read_text(encoding="utf-8-sig"),
                             shell=str(getattr(target, "shell", "") or ""),
                             shell_version=str(getattr(target, "shell_version", "") or ""))
    if refusal:
        raise SpecBuildError(f"{job.label}: {refusal}")


def _stated_timeout(job: Any) -> int:
    timeout = getattr(getattr(job, "time_window", None), "timeout", None)
    if timeout is None:
        raise SpecBuildError(f"{job.label}: time_window.timeout is not stated - the seconds its backup may run, "
                             "or 0 for no limit. State it, or run upgrade-config.")
    return int(timeout)


def winrm_fields(target: Any) -> dict[str, Any]:
    """What a WinRM session to ``target`` is opened with beside its login, as its instance states it - nothing for a
    host reached any other way."""
    if str(getattr(target, "access", "") or "").strip().lower() != "winrm":
        return {}
    return cmd_access.winrm_fields({name: getattr(target, name, None) for name in cmd_access.WINRM_FIELDS})


def host_block(target: Any, *, secrets: dict[str, str], data_dir: str | Path | None = None) -> dict:
    """The ``host`` a ``common.cli`` request reaches a backup's server with - the server itself.

    One builder for the backup run and for ``file-checksum`` re-checking what it wrote (rules R43).
    """
    return {
        # windows: the engine runs natively on the host. docker: the script `docker exec`s
        # into the container itself, so it still runs ON the host - the runtime tells hostcmd
        # which interpreter to use, not where to step into.
        "runtime": ("windows" if str(getattr(target, "platform", "")).lower() == "windows"
                    else "linux"),
        "host": target.host,
        "port": target.port,
        "username": target.username,
        "key_file": _resolved_key_file(target, data_dir),
        "key_passphrase": _key_passphrase(target, data_dir, secrets),
        "password": _ssh_password(target, secrets),
        # How to reach it, which is a different question from what runs there: a Windows
        # SQL Server may answer on SSH or on WinRM, and hostcmd dispatches on this.
        "access": str(getattr(target, "access", "") or "ssh").strip().lower(),
        "ssl": bool(getattr(target, "ssl", False)),
        **winrm_fields(target),
        **({"smb_min_protocol": target.smb_min_protocol} if getattr(target, "smb_min_protocol", "") else {}),
    }


def _script_path(script: str, *, label: str, data_dir: str | Path | None = None) -> Path:
    from dbabrain.backup_restore.backup import TOOL_ROOT

    path = Path(script)
    candidate = resolve_tool_path(path)
    if not candidate.is_file():
        raise SpecBuildError(f"{label}: script not found: {candidate}")
    return candidate


def _resolved_key_file(target: Any, data_dir: str | Path | None = None) -> str:
    """The private key as a path on this machine, or empty when the target uses a password."""
    if not getattr(target, "key_file", None):
        return ""
    from dbabrain.lib.data_sources import resolve_ssh_key

    return str(resolve_ssh_key(target.key_file, data_dir) or "")


def _key_passphrase(target: Any, data_dir: str | Path | None = None,
                    secrets: dict[str, str] | None = None) -> str:
    """What opens the target's key when it is sealed; empty otherwise."""
    key_file = _resolved_key_file(target, data_dir)
    if not key_file:
        return ""
    from dbabrain.lib.data_sources import key_passphrase

    return key_passphrase(key_file, data_dir=data_dir, secrets=secrets or None)


def _ssh_password(target: Any, secrets: dict[str, str]) -> str:
    """Only when there is no key. A spec carrying both invites a caller to wonder which wins."""
    if getattr(target, "key_file", None):
        return ""
    ref = str(getattr(target, "password_ref", "") or "")
    return _secret(ref, secrets, where="backup.host.password_ref") if ref else ""
