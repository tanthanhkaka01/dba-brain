"""Restoring a configured entry by ``restore_id``, through the common primitives.

This is the seam the whole layering rests on. ``dbabrain/common`` reads no config and knows no
``server_id``; it takes a complete request and performs it. Something has to turn "restore
CLOUD_MSSQL_TO_CLOUD2" into that request, and that something is an app - it is the half that
knows where ``restore_config.json`` lives, what a ``server_id`` means, and how to decrypt a
password. So the lookup is here and the work is there.

It replaces the shell scripts for the *restore* itself. What it deliberately does not replace is
the **transfer**: ``transfer_backup_to_target`` already moves a backup set between hosts, has been
doing it nightly for months, and re-deriving it would repeat exactly the mistakes this module was
written after - the ones where a primitive turned out to know less than the script it was meant to
generalise.

Each engine gets the sequence that was actually proven against it on 2026-08-07, not a sequence
that looks symmetrical:

* **sqlserver** - import the backup certificate if the set carries one, restore the newest full
  ``NORECOVERY``, the newest differential after it, then every log after that with ``RECOVERY``
  (and ``STOPAT`` when a moment was asked for), then verify.
* **oracle** - one ``DUPLICATE``. RMAN picks the level 0, the incrementals and the archived logs
  itself, so there is no diff or log step to run; asking for one would describe work it did not do.
* **postgresql** - combine the full and every incremental after it in one ``pg_combinebackup``,
  write the recovery configuration, then verify. The incrementals are not applied one at a time.
"""

from __future__ import annotations

from dataclasses import dataclass

from dbabrain.lib import errors
from dbabrain.lib import consistency_check
from dbabrain.lib import instance_fields
import posixpath
import re


import hashlib
import tempfile
from pathlib import Path

from typing import Any

from dbabrain.transport import common_cli
from dbabrain.lib import chain_coordinates
from dbabrain.lib import integrity as restore_integrity
from dbabrain.lib.restore import landing as restore_landing
from dbabrain.lib.restore import stated as restore_stated
from dbabrain.lib.restore import windows as windows_target
from dbabrain.lib import sqlserver_certificate
from dbabrain.lib.secret_temp import secret_temp_dir


class RestoreByIdError(errors.RequestError):
    """The entry cannot be restored as configured."""


def _secret(ref: str, secrets: dict[str, str], *, where: str) -> str:
    if not ref:
        return ""
    value = secrets.get(ref, "")
    if not value:
        raise RestoreByIdError(
            f"{where} maps to secret ref {ref!r}, which is not in the secret store. Add it, or "
            "pass --key/--key-base64 so the store can be read."
        )
    return str(value)


def _host_block(job: Any, *, data_dir: Any, load_secrets: Any = None) -> dict[str, Any]:
    """Where the target database runs, in the shape :mod:`dbabrain.common.hostcmd` expects.

    Derived from the entry rather than restated: ``target_server_id`` names the host and
    ``target_container`` the container on it, which is the same chain ``server_metadata`` follows.

    A target that logs in with a password gets it here - ``load_secrets()`` is called only then.
    The block used to carry a key file or nothing, so every PostgreSQL and Oracle restore onto a
    password-login machine failed at planning, "open_ssh_client needs either a password or a
    key_filename" (the lab drill, 2026-09-24); the key-login cloud hosts never showed it.

    **A Windows target** (0.39.0): the target's inventory record says ``platform: windows`` and the
    entry names no container - SQL Server running natively there, reached over Windows OpenSSH, or over
    WinRM for a restore from the repository (1.510). The block's runtime is then ``windows`` (PowerShell,
    never ``sudo``) and its access the record's, read from the record and never guessed from a path. What
    that shape cannot do is refused here, before anything is copied: another engine, a container, a
    WinRM host restoring from the server, a staging that is not a drive path
    (:func:`dbabrain.lib.restore.windows.refusal`) - and the other way round, a drive path on a target
    whose record does not say windows.
    """
    from dbabrain.backup_restore.backup import resolve_ssh_target

    target_server_id = str(getattr(job, "target_server_id", "") or "").strip()
    if not target_server_id:
        raise RestoreByIdError(f"{job.restore_id} names no target_server_id; the source is never "
                               "assumed to be the target.")
    target = resolve_ssh_target(
        target_server_id, label=job.label,
        data_dir=data_dir,
    )
    windows = str(getattr(target, "platform", "") or "").strip().lower() == windows_target.PLATFORM
    staging = {"target_dir": getattr(job, "target_backup_dir", ""), "visible_dir": getattr(job, "target_visible_dir", "")}
    why = (windows_target.refusal(db_type=getattr(job, "db_type", ""), access=getattr(target, "access", "ssh"),
                                  container=getattr(job, "target_container", ""),
                                  restore_from=getattr(job, "restore_from", "") or "", **staging)
           if windows else windows_target.linux_refusal(**staging))
    if why:
        raise RestoreByIdError(f"{job.restore_id} cannot restore onto {target_server_id}: {why} Nothing was copied.")
    if windows:
        # No sudo: there is none on Windows, and the engine is the host's own service, not a container.
        access = str(getattr(target, "access", "") or "ssh").strip().lower()
        block: dict[str, Any] = {"runtime": windows_target.PLATFORM, "access": access,
                                 "host": target.host, "port": target.port, "username": target.username}
        if access == "winrm" and getattr(target, "ssl", False):
            block["ssl"] = True
    else:
        block = {
            "runtime": "docker" if job.target_container else "linux",
            "host": target.host, "port": target.port, "username": target.username,
            # Reaching docker on these hosts needs it, and guessing is how a restore fails with
            # "permission denied while trying to connect to the Docker daemon socket".
            "sudo": True,
        }
    if target.key_file:
        from dbabrain.lib.data_sources import resolve_ssh_key

        block["key_file"] = str(resolve_ssh_key(target.key_file, data_dir))
        from dbabrain.lib.data_sources import with_key_passphrase

        with_key_passphrase(block, data_dir=data_dir)
    elif target.password_ref and load_secrets is not None:
        from dbabrain.backup_restore.spec_builder import _ssh_password

        block["password"] = _ssh_password(target, load_secrets())
    if job.target_container:
        block["container"] = job.target_container
    return block


def _engine_dir(directory: str, host: dict[str, Any]) -> str:
    """The staged directory in the form the ENGINE names files: on Windows, with backslashes.

    SQL Server lists the folder (``sys.dm_os_enumerate_filesystem``) and reads every backup by this
    path, and on Windows it names its own files ``C:\\...``; the entry states the staging with forward
    slashes, the form every hop to the host takes. Elsewhere unchanged.
    """
    if host.get("runtime") == windows_target.PLATFORM:
        return windows_target.sql_server_path(directory, field="target_visible_dir")
    return directory


def _visible_dir(job: Any) -> str:
    """The staged backup directory **as the database sees it**.

    Not the same string as ``target_backup_dir`` when the target is a container: the files are
    staged on the host and reached through a mount, and the database resolves the path in its own
    namespace. Stated in the entry as ``target_visible_dir`` when the two differ - guessing it is
    how a restore reports "file not found" for a file that is plainly there.
    """
    stated = str(getattr(job, "target_visible_dir", "") or "").strip()
    if stated:
        return stated
    remote = str(getattr(job, "target_server_id", "") or "").strip() not in (
        "", str(getattr(job, "server_id", "") or "").strip())
    if remote and str(getattr(job, "target_backup_dir", "") or "").strip():
        # The copy staged the set there, on the target's own filesystem: the same directory, named.
        return str(job.target_backup_dir)
    # Never the source's `backup_dir`: that is where the SOURCE keeps its backups, and reading it
    # as the target's was a guess that only held when both happened to share a mount.
    raise RestoreByIdError(
        f"{job.restore_id}: state target_visible_dir - the backup directory as the target sees it.")


# --------------------------------------------------------------------------- #
# Per-engine plans. Each mirrors a sequence proven against the real systems.
# --------------------------------------------------------------------------- #


#: Pieces the listings of the current plan could not read as backups (1.23). Cleared per restore.
_UNREADABLE: set[str] = set()


def _list_backup_files(request: dict[str, Any]) -> dict[str, Any]:
    """What is on the share, asked through the `common` CLI.

    Planning a restore is a read of somebody else's filesystem, so it crosses the same boundary
    the steps themselves do. Wrapped rather than called inline because the planners ask three or
    four times each and every one of them wants the failure as an exception, not as an empty file
    list — "no backups found" and "the listing command did not run" lead to opposite actions.
    """
    try:
        found = common_cli.run("list-backup-files", request)
    except common_cli.CommonCliError as exc:
        raise RestoreByIdError(str(exc)) from exc
    _UNREADABLE.update(found.get("unreadable") or [])
    return found


def _sqlserver_port(job: Any, *, data_dir: Any) -> int:
    """The SQL port of the instance the restore goes INTO.

    It was 1433 whatever the target was, so on a host running two SQL Server labs (1433 and 11433)
    a restore meant for one planned - and would have restored - against the other. The target's
    own inventory record says which port it listens on; ``env.MSSQL_PORT`` overrides it for a
    target named by a host record, which carries no port.
    """

    override = str((job.env or {}).get("MSSQL_PORT") or "").strip()
    if override:
        return int(override)
    wanted = str(getattr(job, "target_server_id", "") or "").strip()
    port = _instance_sql_port(wanted, data_dir=data_dir) if wanted else None
    if port is None:
        # No 1433, and never the source's port: either is a guess about which instance to
        # overwrite (review 0.25.0, B4.5).
        raise RestoreByIdError(
            f"{job.restore_id}: the target's SQL Server port is not stated - give env.MSSQL_PORT, or "
            f"a port on the db_instances.json record of {wanted or 'the target'}.")
    return port


def _instance_sql_port(server_id: str, *, data_dir: Any) -> int | None:
    """The port a SQL Server inventory record states, or ``None``."""
    from dbabrain.lib import data_sources

    for record in data_sources.load_db_instances(data_dir):
        if str(record.get("server_id") or "").strip() != server_id:
            continue
        if str(record.get("db_type") or "").strip().lower() in ("sqlserver", "mssql") and record.get("port"):
            return int(record["port"])
        return None
    return None


def _same_machine(left: str, right: str) -> bool:
    """Do two host strings name one machine? Compared as text, then by resolved address."""
    import socket

    a, b = str(left or "").strip().lower(), str(right or "").strip().lower()
    if not a or not b:
        return False
    if a == b:
        return True
    try:
        addresses = [{info[4][0] for info in socket.getaddrinfo(name, None)} for name in (a, b)]
    except OSError:
        return False
    return bool(addresses[0] & addresses[1])


def assert_target_is_not_source(job: Any, host: dict[str, Any], *, data_dir: Any) -> bool:
    """Refuse a restore whose target is the source instance itself - unless the entry states it.

    The SQL Server engine path has had this check since 0.2x (`validate_restore_target_is_not_source`);
    this path, which the scheduler uses, never did (review 0.25.0, B4.5 / F10.3). Same machine is
    allowed only into another container, and for SQL Server only on another port.

    1.510, G-03: an entry stating ``restore_onto_source: true`` may land there under new names, held by
    :mod:`dbabrain.lib.restore.onto_source` (the instance's own names are read before the copy,
    :func:`assert_landing_names_are_free`). Answers whether the target is the source instance; an entry
    stating the field whose target is another instance is refused - it says something untrue.
    """
    from dbabrain.backup_restore.backup import resolve_ssh_target
    from dbabrain.lib.restore import onto_source

    onto = bool(getattr(job, "restore_onto_source", False))
    source = resolve_ssh_target(job.server_id, label=job.label, data_dir=data_dir)
    if not _same_machine(source.host, host.get("host", "")):
        return _not_the_source(job, onto)
    target_container = str(getattr(job, "target_container", "") or "").strip()
    source_container = str(source.container_name or "").strip()
    if not target_container or target_container == source_container:
        if onto:
            problem = onto_source.refusal(label=job.restore_id, db_type=str(job.db_type),
                                          overwrite_existing=bool(getattr(job, "overwrite_existing", False)),
                                          landing=getattr(job, "landing", None))
            if problem:
                raise RestoreByIdError(problem)
            return True
        raise RestoreByIdError(
            f"{job.restore_id}: the target is the source instance itself ({source.host}"
            f"{', container ' + source_container if source_container else ''}). Refused: a restore "
            f"there would overwrite production with its own backup. To land beside the live databases "
            f"under new names, state restore_onto_source: true (SQL Server, database_mappings to new names, "
            f"overwrite_existing false).")
    if str(job.db_type).lower() == "sqlserver":
        source_port = _instance_sql_port(job.server_id, data_dir=data_dir)
        sql_port = _sqlserver_port(job, data_dir=data_dir)
        if source_port is None or sql_port is None:
            raise RestoreByIdError(
                f"{job.restore_id}: target and source are on one machine, and the SQL Server ports "
                f"needed to tell the two instances apart are not both stated "
                f"(source {source_port}, target {sql_port}).")
        if source_port == sql_port:
            if onto:
                problem = onto_source.refusal(label=job.restore_id, db_type=str(job.db_type),
                                              overwrite_existing=bool(getattr(job, "overwrite_existing", False)),
                                              landing=getattr(job, "landing", None))
                if problem:
                    raise RestoreByIdError(problem)
                return True
            raise RestoreByIdError(
                f"{job.restore_id}: the target port {sql_port} is the source instance's port on the "
                f"same machine. Refused: the restore would overwrite production.")
    return _not_the_source(job, onto)


def _not_the_source(job: Any, onto: bool) -> bool:
    if onto:
        raise RestoreByIdError(
            f"{job.restore_id}: restore_onto_source is true, but its target is another instance than its source. "
            "State restore_onto_source: false.")
    return False


def assert_landing_names_are_free(job: Any, secrets: dict[str, str], *, host: dict[str, Any],
                                  data_dir: Any) -> None:
    """Onto the source instance (1.510, G-03): no landing name may be there now, in any state - asked of the
    instance before a file is copied (``verify-restore``, no consistency check). A name it could not be asked
    about is refused, never assumed free; the restore step's own guard holds it again when it runs."""
    from dbabrain.lib.restore import onto_source

    names = [lands for _source, lands in job.landing.names]
    target = _sqlserver_target(job, secrets, host=host, data_dir=data_dir)
    _usable, answer, error = common_cli.run_allowing_failure(
        "verify-restore", {"db_type": "sqlserver", "consistency": False, "target": target, "database_names": names})
    rows = answer.get("databases") if isinstance(answer, dict) else None
    if not rows:
        raise RestoreByIdError(f"{job.restore_id}: restore_onto_source - the source instance could not be asked "
                               f"which names it holds ({error or 'no answer'}); nothing was copied.")
    taken = onto_source.taken(names, {str(row.get("database_name") or ""): str(row.get("state") or "")
                                      for row in rows})
    if taken:
        raise RestoreByIdError(f"{job.restore_id}: restore_onto_source - the source instance already holds "
                               f"{', '.join(taken)}; a restore onto it lands under names it does not hold. "
                               "Give each a new name in database_mappings. Nothing was copied.")


def _server_clock(text: str) -> str:
    """A moment or a listing's time in the server's clock, comparable as text."""
    from dbabrain.lib.restore.moment import MomentError, server_clock_text

    head, dot, rest = str(text or "").strip().partition(".")
    text = head + rest.lstrip("0123456789") if dot and len(head) >= 19 else str(text or "").strip()
    try:
        return server_clock_text(text[:-1] + "+00:00" if text.endswith("Z") else text)
    except MomentError:
        return text.replace("T", " ")[:19]


def _sqlserver_target(job: Any, secrets: dict[str, str], *, host: dict[str, Any], data_dir: Any) -> dict[str, Any]:
    """Who the restore's SQL runs as - the entry's ``sql_runs_as`` (1.510), every statement of the restore.

    ``login: sql``: the SQL Server login, over TCP from this node. ``login: os``: the target host's OS
    account by Windows authentication - the ``target`` then carries ``os_login``, the host login of the
    credential the entry names, and every ``common`` command runs its SQL on the host through it
    (:mod:`dbabrain.common.hostsql`). Only on a Windows host reached by WinRM.

    An entry built before 1.510 (a job made in code) states no ``sql_runs_as``: it runs as
    ``env.MSSQL_USER``, stated (rules R50, G2.11) - it ran as `sa` when the entry said nothing until
    0.27.0. The loader refuses such an entry; this is the same rule for a job built any other way."""
    from dbabrain.lib.restore import sql_runs_as as runs_as_rule

    raw = getattr(job, "sql_runs_as", None)
    if raw is not None:
        try:
            runs_as = runs_as_rule.parse(raw, label=job.restore_id, env=job.env, env_secrets=job.env_secrets)
        except runs_as_rule.SqlRunsAsError as exc:
            raise RestoreByIdError(str(exc)) from None
        port = _sqlserver_port(job, data_dir=data_dir)
        if runs_as.is_os:
            return {"host": host["host"], "port": port,
                    "os_login": _os_login(job, runs_as, secrets, host=host, data_dir=data_dir)}
        return {"host": host["host"], "port": port, "username": runs_as.username,
                "password": _secret(runs_as.password_ref, secrets, where=f"{job.restore_id}.sql_runs_as.password_ref")}
    username = str(job.env.get("MSSQL_USER") or "").strip()
    if not username:
        raise RestoreByIdError(
            f"{job.restore_id}: env.MSSQL_USER is not stated - the restore would log in as sa; "
            "state it - a record without it is refused (rules R50, G2.11).")
    return {"host": host["host"], "port": _sqlserver_port(job, data_dir=data_dir), "username": username,
            "password": _secret(job.env_secrets.get("MSSQL_PASSWORD", ""), secrets,
                                where=f"{job.restore_id}.env_secrets.MSSQL_PASSWORD")}


def _os_login(job: Any, runs_as: Any, secrets: dict[str, str], *, host: dict[str, Any], data_dir: Any) -> dict[str, Any]:
    """The host login an ``os`` ``sql_runs_as`` runs the SQL through: the target's own host and WinRM
    port, as the account of the credential the entry names - its user held to the entry's ``username``."""
    from dbabrain.backup_restore.backup import _lookup_remote_credential
    from dbabrain.lib.restore import sql_runs_as as runs_as_rule

    if host.get("runtime") != windows_target.PLATFORM or host.get("access") != "winrm":
        raise RestoreByIdError(
            f"{job.restore_id}: sql_runs_as login os runs the SQL on the target host by Windows authentication, "
            "over WinRM - the target must be a Windows host whose cmd_access.method is winrm (over SSH the "
            "statements, a certificate's password among them, would reach the host's command line).")
    try:
        username, password_ref = _lookup_remote_credential(runs_as.credential_name, data_dir=data_dir)
        runs_as_rule.credential_agrees(runs_as, username, label=job.restore_id)
    except (ValueError, runs_as_rule.SqlRunsAsError) as exc:
        raise RestoreByIdError(f"{job.restore_id}: sql_runs_as: {exc}") from None
    if not password_ref:
        raise RestoreByIdError(f"{job.restore_id}: sql_runs_as: credential {runs_as.credential_name!r} states no "
                               "password_ref - Windows authentication over WinRM logs in with its password.")
    login: dict[str, Any] = {"runtime": windows_target.PLATFORM, "access": "winrm", "host": host["host"],
                             "port": host["port"], "username": username,
                             "password": _secret(password_ref or "", secrets,
                                                 where=f"{job.restore_id}.sql_runs_as.credential_name "
                                                       f"{runs_as.credential_name}")}
    if host.get("ssl"):
        login["ssl"] = True
    return login


def _chosen(job: Any, catalog: Any, point_in_time: str, *, engine: str) -> Any:
    """The one choice of the chain (2.7.0.11): ``lib.restore.position_chain`` read from the catalog by LSN / SCN,
    through :func:`restore_script._position_chain` - the copy's own call, for the same moment and the same place. Its
    :class:`~dbabrain.lib.restore.position_chain.Line` of each database is what a planner applies: the files in
    order, which one carries the stop, the file after any one of them.

    The operator, 2026-12-21: *the choice of the chain to restore, and of the next file to restore, must be ONE
    procedure for PostgreSQL, Oracle and SQL Server*. Restore run 23953 (2026-12-19) chose twice - the copy by LSN,
    the planner again from the staged headers by time - and eight databases opened five days short. No catalog, or a
    chain the catalog cannot place, refuses the restore by name: never chosen again from what is staged. ``engine``:
    the planner's - a job whose ``db_type`` says another is refused, never planned as it."""
    from dbabrain.backup_restore import restore_script

    if catalog is None:
        raise RestoreByIdError(f"{job.restore_id}: a restore applies the chain the backup catalog's positions name, "
                               "and no catalog is open. Nothing was restored.")
    stated = str(getattr(job, "db_type", "") or "").strip().lower()
    if {"postgres": "postgresql", "mssql": "sqlserver"}.get(stated, stated) != engine:
        raise RestoreByIdError(f"{job.restore_id}: db_type {stated!r} is planned as {engine}. Nothing was restored.")
    try:
        found = restore_script._position_chain(job, catalog=catalog, point_in_time=point_in_time,
                                               from_repository=getattr(job, "restore_from", None) == "repository")
    except restore_script.CopyNotProvenError as exc:
        raise RestoreByIdError(f"{exc}") from exc
    if found is None or not getattr(found, "lines", ()):
        raise RestoreByIdError(f"{job.restore_id}: db_type {getattr(job, 'db_type', '')!r}: no chain read by "
                               "position from the backup catalog. Nothing was restored.")
    return found


def in_line_order(job: Any, catalog: Any, point_in_time: str, paths: list[str]) -> list[str]:
    """The copy's files (paths under the backup folder, a ``.age`` by its plain name) in the order the one choice
    applies them (2.7.0.11) - what step 0 of a restore onto another machine names each apply step by, before
    anything is staged. A file the line does not place (one a window added) keeps the copy's order after them; with
    no chain read by position (an Oracle ``imp`` dump) the copy's order stands."""
    from dbabrain.backup_restore.restore_script import _position_chain, chain_positions

    chosen = _position_chain(job, catalog=catalog, point_in_time=point_in_time,
                             from_repository=getattr(job, "restore_from", None) == "repository")
    if chosen is None:
        return list(paths)
    places = chain_positions(list(paths), tuple(chosen.paths))
    return [path for _unplaced, _place, _index, path in sorted(
        (place is None, place or 0, index, path) for index, (path, place) in enumerate(zip(paths, places)))]


def _plain_name(path: Any) -> str:
    """A backup's file name, any folder and an ``.age`` left off, in lower case - how a staged file is matched to
    the chain the copy chose."""
    name = _file_name(str(path or "")).lower()
    return name[: -len(".age")] if name.endswith(".age") else name


#: The header LSNs a staged SQL Server backup is held to, by its kind: the numbers that place it in its line.
_CONFIRMED = {"FULL": ("first", "last", "checkpoint"), "DIFF": ("first", "last", "checkpoint", "diff_base"),
              "LOG": ("first", "last")}


def _staged_line(line: Any, staged: list[dict[str, Any]], *, named: str, directory: str,
                 restore_id: str) -> list[tuple[Any, dict[str, Any]]]:
    """Each file of the line beside its staged copy, in the line's order. The staged header only CONFIRMS what the
    catalog placed (2.7.0.11): a file of the line not staged, or whose header LSNs differ from the catalog's, refuses
    the restore by name - it is never chosen again, and a staged file the line does not name is never applied."""
    by_name = {_plain_name(item.get("path")): item for item in staged}
    paired: list[tuple[Any, dict[str, Any]]] = []
    for step in line.files:
        item = by_name.get(_plain_name(step.name))
        if item is None:
            raise RestoreByIdError(
                f"{restore_id}: {named}: {step.name}, the {step.kind} of the chain chosen by LSN from the catalog, is "
                f"not staged under {directory}. Nothing was restored.")
        header = _lsns(item)
        wrong = [f"{field} LSN {getattr(header, field)} (the catalog: {getattr(step, field)})"
                 for field in _CONFIRMED.get(step.kind, ("first", "last"))
                 if getattr(step, field) is not None and getattr(header, field) != getattr(step, field)]
        if wrong:
            raise RestoreByIdError(
                f"{restore_id}: {named}: the staged {step.name} is not the backup the catalog placed - its header "
                f"says {', '.join(wrong)}. Nothing was restored.")
        paired.append((step, item))
    return paired


def _source_offset(step: Any, item: dict[str, Any], *, named: str, restore_id: str) -> int:
    """The source's clock, in minutes east of UTC, read off one file of the line: its header's end (the source's
    clock) against the catalog's end of the same backup (UTC). STOPAT and the target's record are in that clock.
    Read from the file the line names, never from a file name's stamp; one that does not read refuses the restore."""
    from dbabrain.lib.restore.moment import offset_between

    offset = (offset_between(str(item.get("finished_at") or ""), f"{step.ended} +00:00") if step.ended else None)
    if offset is None:
        raise RestoreByIdError(
            f"{restore_id}: {named}: the source's clock is not read off {step.name} - its header ends "
            f"{item.get('finished_at') or 'at no stated time'}, the catalog records {step.ended or 'no end'} UTC; "
            "STOPAT and the target's record are in the source's clock. Nothing was restored.")
    return offset


_APPLIED_BY = {"FULL": "restore-full", "DIFF": "restore-diff", "LOG": "restore-log"}


def _plan_sqlserver(job: Any, secrets: dict[str, str], *, point_in_time: str,
                    host: dict[str, Any], data_dir: Any, dry_run: bool = False,
                    resume: dict[str, dict[str, Any]] | None = None,
                    with_certificate: bool = True, catalog: Any = None) -> list[dict[str, Any]]:
    """Each database's line (:func:`_chosen`) applied as it is: one step a file, NORECOVERY on all but the last,
    the STOPAT on the last only when the line says it carries the stop. ``with_certificate`` false: the certificate
    is the workflow's own step, run before this (0.40.0, 1.375) - a dry run still plans it."""
    from dbabrain.lib.restore.moment import offset_between, utc_to_source_clock

    _UNREADABLE.clear()  # this plan's listings only - never a previous restore's
    # The login first: a plan never runs as `sa` on its own, whatever else it lacks.
    target = _sqlserver_target(job, secrets, host=host, data_dir=data_dir)
    stated_dir = _visible_dir(job)
    directory = _engine_dir(stated_dir, host)
    steps: list[dict[str, Any]] = []

    cert_password = _secret(job.env_secrets.get("BACKUP_ENCRYPTION_PASSWORD", ""), secrets,
                            where=f"{job.restore_id}.env_secrets.BACKUP_ENCRYPTION_PASSWORD") \
        if job.env_secrets.get("BACKUP_ENCRYPTION_PASSWORD") and with_certificate else ""
    if cert_password:
        name = job.env.get("BACKUP_CERT_NAME", sqlserver_certificate.DEFAULT_NAME)
        # Imported NOW, before the listing below: RESTORE HEADERONLY cannot read an encrypted
        # backup on an instance without its certificate (Msg 33111), so a key step queued behind
        # the listing never ran on a fresh target - the listing failed first. The import finds
        # the certificate by thumbprint and never drops one, so doing it on every run is safe - and
        # it no longer replaces a target's own certificate of the same name. A dry run changes
        # nothing, so there it stays a planned step - and its listing may fail for this reason.
        steps.append(_key_from_vault(job, name=name, password=cert_password, target=target, host=host,
                                     directory=stated_dir, dry_run=dry_run))

    base = {"db_type": "sqlserver", "path": directory, "target": target}
    # Which databases, and the name each lands under - the entry's own statement (0.39.0, 1.362).
    try:
        landing = restore_landing.require_landing(getattr(job, "landing", None),
                                                  label=f"restore_id={job.restore_id}")
    except restore_landing.LandingError as exc:
        raise RestoreByIdError(str(exc)) from exc
    # The one choice (2.7.0.11): every database's line, read by LSN from the catalog - the copy's. With
    # restore_all_databases, the databases are the ones it holds a line for (never what the staging holds).
    chosen = _chosen(job, catalog, point_in_time, engine="sqlserver")
    names = restore_landing.landing_names(
        landing, sorted(line.database for line in chosen.lines) if landing.all_databases else [])
    if not names:
        raise RestoreByIdError(f"{job.restore_id}: no databases in the chain chosen by LSN for {directory}.")

    listed: list[dict[str, Any]] | None = None
    for database, lands_as in names:
        named = database if database.lower() == lands_as.lower() else f"{database} (as {lands_as})"
        resumed = (resume or {}).get(lands_as.lower())
        if resumed and resumed.get("complete"):
            # This entry's unfinished run already restored it to its end and opened it (1.372): a
            # recovered database takes no more of a chain, so it is kept as it is, said, and held to
            # where THAT run was to stop - while the databases the run never finished go on.
            steps.append({"op": "continued", "continued": {
                "database_name": lands_as, "source_database": database, "complete": True,
                "from_run": resumed.get("restore_run_id"), "after_file": resumed.get("file_name"),
                "after": resumed.get("after")}})
            steps.append({"op": "expect", "expect": {
                "database_name": lands_as, "source_database": database,
                "moment": str(resumed.get("stopat") or ""), "stopat": bool(resumed.get("stopat")),
                "chain_ends": str(resumed.get("after") or ""), "files": 0}})
            continue
        line = chosen.line_of(database)
        if line is None or not line.files:
            raise RestoreByIdError(f"{job.restore_id}: {named}: the chain chosen by LSN from the catalog holds no "
                                   "backup of it. Nothing was restored.")
        # Listed by the name the BACKUP carries; restored as the name the entry states. Never bounded by a time:
        # the listing only confirms the line's files are staged and are the backups the catalog placed.
        # The folder is read ONCE for the whole plan: a listing opens every file in it (RESTORE HEADERONLY), whatever
        # database or kind it was asked for, and asked per kind and per database 12 databases with 1,104 files were
        # opened 36 times over - 50 minutes before the first RESTORE (ORD 531, run 26491).
        if listed is None:
            listed = _list_backup_files({**base, "kinds": ["full", "diff", "log"]}).get("files") or []
        staged = [item for item in listed if str(item.get("database_name") or "").lower() == database.lower()]
        paired = _staged_line(line, staged, named=named, directory=directory, restore_id=job.restore_id)
        items = [item for _step, item in paired]
        # The engine's own proof of the set (1.250, gap G10), on the staged headers: a missing log found at RESTORE
        # LOG leaves the target half-restored, and found here it is named instead.
        broken = restore_integrity.sqlserver_chain_break(
            items[0], next((item for step, item in paired if step.kind == "DIFF"), None),
            [item for step, item in paired if step.kind == "LOG"])
        if broken:
            raise RestoreByIdError(f"{job.restore_id}: {named}: the backup chain is broken - {broken}. "
                                   "Nothing was restored.")
        # What the choice left out of the line, said as the copy says it (a diff of another full, a backup with no
        # position in the catalog): never applied, never silent.
        steps.extend({"op": "warning", "warning": f"{named}: {said} (read by LSN)"} for said in line.left_out)
        last_step, last_item = paired[-1]
        # The source's clock, read off the line's own last file: a moment asked (STOPAT, the check after) cannot go
        # without it; the still logs' end is said in it when it reads, else in UTC.
        offset = (_source_offset(last_step, last_item, named=named, restore_id=job.restore_id) if line.moment
                  else offset_between(str(last_item.get("finished_at") or ""), f"{last_step.ended} +00:00")
                  if last_step.ended else None)
        moment = utc_to_source_clock(f"{line.moment} +00:00", offset) if line.moment else ""

        # A database this entry's own failed run left RESTORING goes on from the file after the last one the TARGET
        # says it applied (1.372) - the next file of the same line (2.7.0.11), never one found again by its time.
        go = paired
        if resumed:
            left = line.after(str(resumed.get("file_name") or ""))
            if not left:
                raise RestoreByIdError(
                    f"{job.restore_id}: {named}: the target holds it RESTORING - run {resumed.get('restore_run_id')} "
                    f"of this entry stopped after {resumed.get('file_name')} - and "
                    + ("that file is not in the chain to restore now (a newer full or differential has been "
                       "taken since)" if left is None else "nothing of its chain is left to apply")
                    + ". It cannot be continued: drop the unfinished database on the target, or state "
                      "overwrite_existing: true to restore over it. Nothing was restored.")
            go = paired[len(paired) - len(left):]
            steps.append({"op": "continued", "continued": {
                "database_name": lands_as, "source_database": database, "complete": False,
                "from_run": resumed.get("restore_run_id"), "after_file": resumed.get("file_name"),
                "after": resumed.get("after"), "skipped": len(paired) - len(go), "left": len(go)}})

        # Why no log (or no later log) is applied where the database wrote nothing after the line's end (2.3): the
        # still logs the line names, each ending AT its last LSN - said on the plan line and in the step's message.
        newest_still = max((item.ended for item in line.still if item.ended), default="")
        still_until = ("" if not newest_still else utc_to_source_clock(f"{newest_still} +00:00", offset)
                       if offset is not None else f"{newest_still} +00:00")
        has_log = any(step.kind == "LOG" for step in line.files)
        still_said = (f"no {'later ' if has_log else ''}log applied: the {len(line.still)} log backup(s) after "
                      f"{last_step.name} end at its LSN {last_step.last} - nothing was written after it"
                      + (f" until {still_until}" if still_until else "") if line.still else "")
        no_log = "" if last_step.kind == "LOG" else (
            still_said or ("no log needed up to the moment asked - the chain read by position holds none before it"
                           if line.moment else "no log backup after it"))
        logs_left = [step for step, _item in go if step.kind == "LOG"]
        for index, (step, item) in enumerate(go):
            op = _APPLIED_BY.get(step.kind)
            if op is None:
                raise RestoreByIdError(f"{job.restore_id}: {named}: {step.name} is a {step.kind or 'file of no kind'} - "
                                       "a SQL Server chain applies a FULL, a DIFF and LOGs. Nothing was restored.")
            last = index == len(go) - 1
            request: dict[str, Any] = {"db_type": "sqlserver", "database_name": lands_as, "target": target,
                                       "backup_path": item["path"],
                                       # NORECOVERY on everything but the last: a database recovered early cannot
                                       # take the rest of its chain, and the only fix is to start again.
                                       "with_recovery": last}
            planned: dict[str, Any] = {"op": op, "source_database": database, "chain": [item]}
            if op == "restore-full":
                # Which way its chain was read, said in the run's plan line (2.1.0, 1.571).
                planned["read_by"] = "LSN" + (f" - {still_said}" if still_said else "")
                # Onto another server, always (0.39.0, 1.354): the backup names its source's paths - a Windows
                # server's D:\ on a Linux target - so every file goes to the target's folders. The entry's word on a
                # name the target already holds (G2.10), never while a lockdown is on (1.220).
                request.update({"relocate": {},
                                "overwrite_existing": bool(job.overwrite_existing) and not _locked()})
            if op == "restore-log":
                # One step per log file (0.39.0, 1.370): its own message, its own chain row applied or failed.
                planned.update({"log_number": logs_left.index(step) + 1, "log_total": len(logs_left)})
            if last and line.stop:
                # The line's stop, on its last file only - a log that ends past the moment (2.7.0.11).
                request["stopat"] = moment
            if last and op != "restore-log":
                # Why no log follows the base that opens the database (2.90.09): its step message says it.
                planned["no_log"] = no_log
            planned["request"] = request
            steps.append(planned)
        # What this database was asked to stop at, for the check after it (1.362): the moment as the engine was
        # handed it - the SOURCE's clock - whether a STOPAT carries it, and the end of the last backup of the line.
        steps.append({"op": "expect", "expect": {
            "database_name": lands_as, "source_database": database,
            "moment": moment, "stopat": bool(line.stop),
            "chain_ends": str(last_item.get("finished_at") or ""), "files": len(paired),
            # What the END message says of where it landed (2.90.09): the kind of the last backup applied and the
            # still logs after it - each proves nothing was written until it was taken.
            "last_kind": last_step.kind.lower(), "last_file": last_step.name,
            "still_until": still_until, "still_logs": len(line.still)}})

    # The consistency check too (1.251) unless the entry says `checkdb: false`.
    steps.append({"op": "verify-restore", "request": {
        "db_type": "sqlserver", "database_names": [lands_as for _database, lands_as in names], "target": target,
        "consistency": getattr(job, "checkdb", True), **consistency_check.verify_fields(job)}})
    if _UNREADABLE:
        steps.append({"op": "warning", "warning": (
            f"{len(_UNREADABLE)} file(s) named like backups could not be read as backups and were "
            f"passed over - none is in the chain chosen by LSN: "
            f"{', '.join(sorted(_UNREADABLE)[:5])}")})
    return steps


def _lsns(item: dict[str, Any]) -> chain_coordinates.Coordinates:
    """A listed backup's header LSNs as chain coordinates - the numbers ``msdb.backupset`` holds, which the
    catalog keeps as its ``chain_*`` columns."""
    return chain_coordinates.Coordinates(
        first=chain_coordinates.as_int(item.get("first_lsn")), last=chain_coordinates.as_int(item.get("last_lsn")),
        checkpoint=chain_coordinates.as_int(item.get("checkpoint_lsn")),
        diff_base=chain_coordinates.as_int(item.get("differential_base_lsn")))


#: The folder the vault's pair is placed in on the target for the import, and removed from right
#: after - one file per command, each held to the pair's own facts.
KEY_STAGE = "__dbabrain_cert"


def _vault_pair(server_id: str, name: str):
    """``(cer, pvk, row)``, the newest proven pair dbabrain's vault holds, or ``None``."""
    from dbabrain.backup_restore.certificate_take import vault_pair
    from dbabrain.lib.config import load_config
    from dbabrain.lib.secret_text import resolve_key

    passphrase = resolve_key()
    if not passphrase:
        return None
    return vault_pair(load_config(), server_id=server_id, certificate_name=name, passphrase=passphrase)


def _key_from_vault(job: Any, *, name: str, password: str, target: dict[str, Any], host: dict[str, Any],
                    directory: str, dry_run: bool) -> dict[str, Any]:
    """The source's certificate, from dbabrain's vault, imported on the target (0.37.0).

    Never from beside the backups: the operator, 2026-11-10 - *the certificate and key are kept in
    dbabrain and deleted on the server_id; a copy carries the backups, never _cert*. The pair is
    placed on the target only for the import (``push-file``, proven on arrival), and removed right
    after by ``delete-verified-file`` - one file per command, held to the pair's own bytes and
    sha256 - then the empty folder. A pair that cannot be removed fails the restore by name.
    """
    stage = f"{directory.rstrip('/')}/{KEY_STAGE}"
    # The engine reads the pair by its own form of the path (a Windows SQL Server: backslashes); the
    # file commands place and remove it by the stated one.
    request = {"certificate_name": name, "cer_path": _engine_dir(f"{stage}/{name}.cer", host),
               "pvk_path": _engine_dir(f"{stage}/{name}.pvk", host), "password": password, "target": target}
    step: dict[str, Any] = {"op": "restore-key", "request": request, "from": "dbabrain's certificate vault"}
    if dry_run:
        return step
    source_id = str(getattr(job, "server_id", "") or "").strip()
    pair = _vault_pair(source_id, name)
    if pair is None:
        raise RestoreByIdError(
            f"{job.restore_id}: dbabrain's certificate vault holds no proven {name} for {source_id} - "
            "take it first (backup_restore take-certificate --backup-id ID --apply). A certificate is "
            "never read from beside the backups.")
    cer, pvk, row = pair
    placed: list[tuple[str, str, int, str]] = []
    failed = False
    try:
        # The pair on its way to the target is in memory here (a tmpfs on a Linux node), never on disk.
        with tempfile.TemporaryDirectory(prefix="dbabrain_key_", dir=secret_temp_dir()) as local:
            for suffix, data in (("cer", cer), ("pvk", pvk)):
                file_name = f"{name}.{suffix}"
                local_path = Path(local) / file_name
                local_path.write_bytes(data)
                remote = f"{stage}/{file_name}"
                _execute("push-file", {"local_path": str(local_path), "remote_path": remote, "host": host})
                placed.append((remote, file_name, len(data), hashlib.sha256(data).hexdigest()))
        _execute("restore-key", request)
    except BaseException:
        failed = True
        raise
    finally:
        left = _remove_staged_key(host, stage=stage, placed=placed, timeout=int(job.hash_timeout_seconds))
        if left and not failed:
            raise RestoreByIdError(f"{job.restore_id}: the certificate imported, but its pair could not be "
                                   f"removed from the target: {'; '.join(left)}")
    step["done"] = True
    step["vault_row"] = row["certificate_id"]
    return step


def _remove_staged_key(host: dict[str, Any], *, stage: str, placed: list[tuple[str, str, int, str]],
                       timeout: int) -> list[str]:
    """What could not be removed - each file by its own command and facts, then the folder; each within the
    entry's hash_timeout_seconds (1.518 phase 4)."""
    left = []
    root = stage.rsplit("/", 1)[0]
    for remote, file_name, size, sha in placed:
        try:
            _execute("delete-verified-file", {"host": host, "path": remote, "file_name": file_name,
                                              "size_bytes": size, "sha256": sha, "must_be_under": stage,
                                              "timeout_seconds": timeout})
        except RestoreByIdError as exc:
            left.append(f"{remote}: {exc}")
    if placed and not left:
        try:
            _execute("delete-empty-folder", {"host": host, "path": stage, "must_be_under": root,
                                             "timeout_seconds": timeout})
        except RestoreByIdError as exc:
            left.append(f"{stage}: {exc}")
    return left


def _locked() -> bool:
    from dbabrain.db.lockdown_store import lockdown_on

    return lockdown_on()


def _target_record(job: Any, *, data_dir: Any) -> dict[str, Any]:
    """The target's ``db_instances.json`` record - where its machine's own facts are (2.2, item 1.604)."""
    from dbabrain.lib import data_sources

    wanted = str(getattr(job, "target_server_id", "") or "").strip()
    for record in data_sources.load_db_instances(data_dir):
        if isinstance(record, dict) and str(record.get("server_id") or "").strip() == wanted:
            return record
    raise RestoreByIdError(f"{job.restore_id}: its target {wanted or '(none)'} is not in db_instances.json. "
                           "Nothing was restored.")


def _target_facts(job: Any, engine: str, *, host: dict[str, Any], data_dir: Any) -> dict[str, Any]:
    """The target instance's own facts a restore runs with (2.2, item 1.604; rules R59): Oracle's SID and - on the
    host itself - its home; PostgreSQL's data directory and - on the host itself - its port and binaries.

    Read from the target's ``db_instances.json`` record, never from the entry: they are facts of the machine,
    stated once on it, and every entry onto it restated them in its env until 1.604 (an ``imp`` onto rac01 found
    no ``sqlplus``: nothing had asked for the home). An entry that still states one is refused - one place per fact
    - and ``upgrade-config`` step ``instance-facts`` moves it onto the instance. Nothing is looked for on the host."""
    stated_on_entry = instance_fields.entry_env_facts({"env": job.env or {}})
    if stated_on_entry:
        raise RestoreByIdError(
            f"{job.restore_id}: env {', '.join(stated_on_entry)} restates its target machine's own facts, which are "
            f"its db_instances.json record's since 2.2 ({', '.join(instance_fields.ENTRY_ENV_FACTS[k] for k in stated_on_entry)}"
            ") - upgrade-config step instance-facts moves them there. Nothing was restored.")
    record = _target_record(job, data_dir=data_dir)
    target = str(record.get("server_id"))
    on_host = host.get("runtime") != "docker"
    facts: dict[str, Any] = {}
    missing: list[str] = []
    if engine == "oracle":
        facts["oracle_sid"] = instance_fields.oracle_sid(record)
        missing += [] if facts["oracle_sid"] else ["instance_name"]
        if on_host:
            facts["oracle_home"] = str(record.get("oracle_home") or "").strip()
            missing += [] if facts["oracle_home"] else ["oracle_home"]
    else:
        facts["pg_data_dir"] = str(record.get("pg_data_dir") or "").strip()
        missing += [] if facts["pg_data_dir"] else ["pg_data_dir"]
        if on_host:
            # In a container psql takes the cluster's own port; the record's is the one published on the host.
            facts["port"] = record.get("port")
            facts["pg_bin_dir"] = str(record.get("pg_bin_dir") or "").strip()
            missing += [name for name in ("port", "pg_bin_dir") if not instance_fields.stated(facts[name])]
    if missing:
        raise RestoreByIdError(f"{job.restore_id}: its target {target} states no {', '.join(missing)} - a restore "
                               f"onto {engine} {'on the host itself' if on_host else 'in a container'} runs with it, "
                               "and none is looked for. Add it to the db_instances.json record. Nothing was restored.")
    return facts


def _duplicated(job: Any, *, target_sid: str, data_dir: Any) -> dict[str, Any]:
    """What an RMAN DUPLICATE copies and onto what, for its words (2.5.0, 2.2.0.10): the source's server_id and SID,
    the SID as the source's ``db_instances.json`` record states it (:func:`instance_fields.oracle_sid`, the rule the
    target's is read by), and the target's. It was said *RMAN DUPLICATE of FREE* - the target's SID, the database
    the duplicate replaces - for rac01's PRIDB duplicated onto FREE. A source whose SID no record states is said so,
    never named by another field."""
    from dbabrain.lib import data_sources

    source = str(getattr(job, "server_id", "") or "").strip()
    record = next((item for item in data_sources.load_db_instances(data_dir)
                   if isinstance(item, dict) and str(item.get("server_id") or "").strip() == source), None)
    of: dict[str, Any] = {"server_id": source, "oracle_sid": instance_fields.oracle_sid(record) if record else ""}
    if not of["oracle_sid"]:
        of["unstated"] = ("not in db_instances.json" if record is None
                          else "its db_instances.json record states no instance_name")
    return {"of": of, "onto": {"server_id": str(getattr(job, "target_server_id", "") or "").strip(),
                               "oracle_sid": target_sid}}


def _duplicate_said(step: dict[str, Any], request: dict[str, Any]) -> str:
    """``pridb1 on <source> onto FREE on <target>`` - read off the step (:func:`_duplicated`); a step planned
    without it names only what it lands on, never the target as what is copied."""
    def who(side: dict[str, Any]) -> str:
        sid, server = str(side.get("oracle_sid") or ""), str(side.get("server_id") or "")
        if not sid:
            return f"{server} ({side.get('unstated') or 'its SID not stated'})"
        return f"{sid} on {server}" if server else sid

    duplicated = step.get("duplicated") or {}
    onto = duplicated.get("onto") or {"oracle_sid": request.get("oracle_sid")}
    if not str(onto.get("oracle_sid") or "") and not str(onto.get("server_id") or ""):
        onto_said = "the instance"
    else:
        onto_said = who(onto)
    return (f"of {who(duplicated['of'])} onto {onto_said}" if duplicated.get("of")
            else f"onto {onto_said}")


def _oracle_chain_record(line: Any, directory: str) -> list[dict[str, Any]]:
    """An RMAN restore's chain as its record holds it (2.7.0.14): one item per piece of the line, in the order the
    DUPLICATE reads them - the controlfile and spfile autobackup first, then the level 0, each level 1 and the archived
    logs walked by SCN - each with the step its type is applied by (``integrity.APPLIED_BY``; the autobackup goes with
    the DUPLICATE itself). The last archived log carries the stop. Each piece's end is the catalog's, in UTC: a backup
    piece's own header is not read."""
    base = directory.rstrip("/")
    chain: list[dict[str, Any]] = [{"path": f"{base}/{item.path}"} for item in line.beside]
    for item in line.files:
        ended = f"{item.ended} +00:00" if item.ended else None
        chain.append({"path": f"{base}/{item.path}", "finished_at": ended, "finished_at_utc": item.ended or None,
                      **({"step": restore_integrity.APPLIED_BY[item.kind]}
                         if item.kind in restore_integrity.APPLIED_BY else {})})
    return chain


def _plan_oracle_import(job: Any, *, point_in_time: str, host: dict[str, Any], catalog: Any,
                        facts: dict[str, Any]) -> list[dict[str, Any]]:
    """An export's dump imported with ``imp`` (2.1, G-26): the dump the copy chose, by the same choice."""
    from dbabrain.backup_restore.restore_script import _oracle_recorded_pieces

    pieces, _said = _oracle_recorded_pieces(job, catalog=catalog, point_in_time=point_in_time)
    path = _visible_dir(job).rstrip("/") + "/" + pieces[0]
    env = job.env
    request: dict[str, Any] = {
        "db_type": "oracle", "mode": "import", "host": host, "backup_path": path,
        # The target instance's (1.604): its SID and, on the host itself, its home - an SSH command reads no profile.
        **facts, "pdb": env["IMP_PDB"],
        "schemas": [name for name in str(env["IMP_SCHEMAS"]).replace(",", " ").split() if name],
        "nls_lang": env["NLS_LANG"],
        "imp_params": [item for item in str(env.get("IMP_PARAMS") or "").split() if item],
        # The entry's word, as for a DUPLICATE (0.39.0, 1.362) - never while a lockdown is on (1.220).
        "overwrite_existing": bool(getattr(job, "overwrite_existing", False)) and not _locked(),
    }
    if str(env.get("IMP_INTO") or "").strip():
        request["into"] = [name for name in str(env["IMP_INTO"]).replace(",", " ").split() if name]
    # The entry's own, always (1.518): the step has no default for any of the three. One left out is
    # refused by name before the run (lib.restore.stated) - and by the step, should anything reach it.
    request["default_tablespace"] = str(env.get("IMP_DEFAULT_TABLESPACE") or "")
    request["length_semantics"] = str(env.get("IMP_LENGTH_SEMANTICS") or "")
    limit = str(env.get("IMP_TIMEOUT_SECONDS") or "").strip()
    request["timeout_seconds"] = int(limit) if limit.isdigit() else limit
    # No verify-restore after it: the import counts every table it brought back against imp's own rows.
    return [{"op": "restore-full", "request": request, "chain": [{"path": path}]}]


def _plan_oracle(job: Any, secrets: dict[str, str], *, point_in_time: str,
                 host: dict[str, Any], data_dir: Any, dry_run: bool = False,
                 clock_offset_minutes: int | None = None, catalog: Any = None) -> list[dict[str, Any]]:
    facts = _target_facts(job, "oracle", host=host, data_dir=data_dir)
    if getattr(job, "oracle_restore_method", "") == "imp":
        return _plan_oracle_import(job, point_in_time=point_in_time, host=host, catalog=catalog, facts=facts)
    directory = _visible_dir(job)
    request: dict[str, Any] = {
        "db_type": "oracle", "mode": "duplicate", "host": host,
        "backup_path": directory, "backup_location": directory,
        # The target instance's (1.604): its SID and, on the host itself, its home - an SSH command reads no profile.
        **facts,
        # The entry's own limit (1.518): the step has no default.
        "timeout_seconds": job.restore_timeout_seconds,
    }
    encryption = job.env_secrets.get("BACKUP_ENCRYPTION_PASSWORD", "")
    if encryption:
        request["encryption_password"] = _secret(
            encryption, secrets, where=f"{job.restore_id}.env_secrets.BACKUP_ENCRYPTION_PASSWORD")
    # The one choice (2.7.0.11): the database's line, read by SCN from the catalog - the level 0, its level 1s and the
    # archivelog sets walked by sequence. RMAN applies the pieces itself; the line decides whether UNTIL TIME is
    # handed, and refuses here, by name, a chain the copy would have refused.
    line = _chosen(job, catalog, point_in_time, engine="oracle").line_of("")
    if line is None or not line.files:
        raise RestoreByIdError(f"{job.restore_id}: the chain chosen by SCN from the catalog holds no level 0. "
                               "Nothing was restored.")
    if line.stop:
        # In the source's clock (1.385): the time its archived logs carry, which UNTIL TIME is read
        # against - the moment arrives in UTC with its offset stated (prepare).
        from dbabrain.lib.restore.moment import server_clock_text

        request["stopat"] = (server_clock_text(point_in_time, server_utc_offset_hours=clock_offset_minutes / 60)
                             if clock_offset_minutes is not None else point_in_time)
    # The entry's word (0.39.0, 1.362): a DUPLICATE rebuilds the whole target database, so without
    # it the step stops when that database holds user data. Never while a lockdown is on (1.220).
    request["overwrite_existing"] = bool(getattr(job, "overwrite_existing", False)) and not _locked()
    # One DUPLICATE and nothing else: RMAN applies the level 0, the incrementals and the archived logs itself, so a
    # diff or log step here would describe work it did not do. Its chain is recorded piece by piece (2.7.0.14), as the
    # other two engines record theirs: the line names every piece, and the copy staged those and no other - run 23628
    # held one row, the folder, for its 583 pieces.
    return [{"op": "restore-full", "request": request, "chain": _oracle_chain_record(line, directory),
             # Beside the request, not in it: words for the chat, which the restore-full command does not take.
             "duplicated": _duplicated(job, target_sid=request["oracle_sid"], data_dir=data_dir)},
            # What the choice left out (a level 1 of another chain, a run with no SCN), as the copy says it (2.7.0.11).
            *({"op": "warning", "warning": f"{said} (read by SCN)"} for said in line.left_out),
            # Where it lands, for the END message (2.90.09): UNTIL TIME, or the newest archived log RMAN finds.
            {"op": "expect", "expect": {"database_name": str(request["oracle_sid"]),
                                        "source_database": str(request["oracle_sid"]), "engine": "oracle",
                                        "planned": True, "moment": str(request.get("stopat") or ""),
                                        "stopat": bool(request.get("stopat")),
                                        "chain_ends": (f"{line.files[-1].ended} +00:00" if line.files[-1].ended
                                                       else ""),
                                        "last_kind": line.files[-1].kind.lower(), "files": len(line.files)}},
            # The SID goes to the check as well as to the restore. Without it `sqlplus / as sysdba`
            # takes whatever ORACLE_SID the shell carries, which is right for a container holding
            # one instance and wrong for a host holding two - and a check that answers for the
            # wrong instance under the right name is worse than no check.
            {"op": "verify-restore", "request": {"db_type": "oracle", "host": host,
                                                 "timeout_seconds": job.verify_timeout_seconds,
                                                 "oracle_sid": request["oracle_sid"],
                                                 **({"oracle_home": request["oracle_home"]}
                                                    if request.get("oracle_home") else {}),
                                                 "consistency": getattr(job, "checkdb", True),
                                                 **consistency_check.verify_fields(job)}}]


def _plan_postgresql(job: Any, secrets: dict[str, str], *, point_in_time: str,
                     host: dict[str, Any], data_dir: Any, dry_run: bool = False,
                     catalog: Any = None) -> list[dict[str, Any]]:
    directory = _visible_dir(job)
    # Listed on the HOST: the layout is read from directory names, and the host is where the
    # staging lives. The combine itself runs inside the container.
    listing_host = {**host, "runtime": "linux"}
    listing_host.pop("container", None)
    base = {"db_type": "postgresql", "path": directory, "host": listing_host,
            "timeout_seconds": job.listing_timeout_seconds}

    # The one choice (2.7.0.11): the cluster's line, read by LSN from the catalog - the bases in the order they
    # combine, then the WAL walked from the last one's start. Never chosen again here from what the staging folder
    # holds (an earlier restore's chain may still be there), nor by name or time.
    line = _chosen(job, catalog, point_in_time, engine="postgresql").line_of("")
    if line is None or not line.files:
        raise RestoreByIdError(f"{job.restore_id}: the chain chosen by LSN from the catalog holds no base backup. "
                               "Nothing was restored.")
    bases = [step for step in line.files if step.kind in ("FULL_BASE", "INCR_BASE")]
    staged = _list_backup_files({**base, "kinds": ["full", "diff"]})
    by_name = {posixpath.basename(f["path"].rstrip("/")): f for f in staged["files"]}
    absent = [step.name for step in bases if step.name not in by_name]
    if absent:
        raise RestoreByIdError(f"{job.restore_id}: the chain read by position names {', '.join(absent)}, "
                               f"not staged under {directory}. Nothing was restored.")
    members = [by_name[step.name] for step in bases]
    chain = [f["path"] for f in members]

    # Every WAL segment of the line staged before anything is restored (1.250, gap G10; 2.7.0.11): a segment's name
    # is its position, so the staged names confirm the line - recovery stops at the first one missing and opens on an
    # older state, and the drill would have reported done.
    wal = _list_backup_files({**base, "kinds": ["log"], "wal_segments": True})
    segments = {name for item in wal["files"] for name in item.get("wal_segments") or []}
    unstaged = [step.name for step in line.files if step.kind == "WAL" and step.name not in segments]
    if unstaged:
        raise RestoreByIdError(f"{job.restore_id}: the WAL chain is broken - {len(unstaged)} segment(s) of the chain "
                               f"read by LSN are not staged under {directory}/wal ({', '.join(unstaged[:5])}). "
                               "Nothing was restored.")
    ends = f"{line.files[-1].ended} +00:00" if line.files[-1].ended else ""

    # The data directory is the target instance's (1.604); the staging is the entry's choice (1.518).
    facts = _target_facts(job, "postgresql", host=host, data_dir=data_dir)
    data_directory = facts["pg_data_dir"]
    staging = job.env["PG_STAGING"]
    common = {"db_type": "postgresql", "host": host, "data_dir": data_directory,
              "staging_dir": staging,
              # The entry's own limits (1.518): the steps have no default.
              "timeout_seconds": job.restore_timeout_seconds,
              "recovery_timeout_seconds": job.recovery_timeout_seconds}
    # Every incremental after the full, together: pg_combinebackup reads them as one, and a chain
    # missing its middle produces a data directory that starts and is incomplete.
    step = ({"op": "restore-diff", "request": {**common, "backup_paths": chain}} if len(chain) > 1
            else {"op": "restore-full", "request": {**common, "backup_path": chain[0]}})
    # The entry's word (0.39.0, 1.362): the base backup becomes the target's whole data directory, so
    # without it the step stops when that directory holds a cluster with user data. Never while a
    # lockdown is on (1.220).
    step["request"]["overwrite_existing"] = bool(getattr(job, "overwrite_existing", False)) and not _locked()
    # What this restore applies, for the record: each base backup of the chain, then the WAL folder - ending where
    # the line's last segment ends.
    step["chain"] = [*members, {"path": f"{directory.rstrip('/')}/wal/", "step": "restore-log",
                                "finished_at": ends or None, "finished_at_utc": ends[:19] or None}]
    # The recovery target only where the line carries the stop (2.7.0.11): a moment the WAL has not passed was
    # refused by the choice, so the last segment walked always passes it.
    recovery = {"wal_dir": f"{directory.rstrip('/')}/wal",
                **({"stopat": point_in_time} if line.stop else {})}
    # The recovery configuration travels WITH the combine, written before the first start. As a separate step
    # after it, it reached a server that had already started and replayed no WAL at all (the lab drill,
    # 2026-09-24) - into a container then, and onto a host's own cluster until 2.2.0 (1.592), whose step also
    # started nothing: it now stops the cluster, rebuilds it, starts it on the target instance's port and waits.
    step["request"].update(recovery)
    if host.get("runtime") != "docker":
        # On the host itself both are the target instance's (2.2.0, on the instance since 1.604): the cluster's port,
        # and the binaries that run it - a host can hold two majors, and none is looked for.
        step["request"]["port"] = int(facts["port"])
        step["request"]["bin_dir"] = facts["pg_bin_dir"]
    # What the choice left out (an incremental of another chain, a base or segment with no position): said, as the copy
    # says it (2.7.0.11).
    left_out = [{"op": "warning", "warning": f"{said} (read by LSN)"} for said in line.left_out]
    # Where it lands, for the END message (2.90.09): the cluster keeps no record to read back, so the plan's own.
    landing = {"op": "expect", "expect": {
        "database_name": f"cluster {facts.get('port') or data_directory}", "source_database":
            f"cluster {facts.get('port') or data_directory}", "engine": "postgresql", "planned": True,
        "moment": point_in_time if line.stop else "", "stopat": bool(line.stop), "chain_ends": ends,
        "last_kind": line.files[-1].kind.lower(), "files": len(members)}}
    return [
        step,
        *left_out,
        landing,
        # The instance's port on the host itself: psql with no -p takes the default cluster, which is right
        # inside a container and wrong on a host running two.
        {"op": "verify-restore", "request": {
            "db_type": "postgresql", "host": host, "consistency": getattr(job, "checkdb", True),
            "timeout_seconds": job.verify_timeout_seconds, **consistency_check.verify_fields(job),
            **({"port": facts["port"]} if "port" in facts else {})}},
    ]


_PLANNERS = {"sqlserver": _plan_sqlserver, "oracle": _plan_oracle,
             "postgresql": _plan_postgresql, "postgres": _plan_postgresql}


#: The step names are the `common` CLI command names. That was already true when these ran
#: in-process; since 2026-08-15 it is also how they are invoked.
_STEP_COMMANDS = frozenset({"restore-key", "restore-full", "restore-diff", "restore-log",
                            "verify-restore",
                            # 0.37.0: the vault's certificate placed for the import, then removed.
                            "push-file", "delete-verified-file", "delete-empty-folder"})


def _execute(op: str, request: dict[str, Any]) -> dict[str, Any]:
    """Run one `common` primitive through its CLI and return the ``data`` it answered with.

    The step names *are* the CLI command names — that was already true when these ran in-process,
    and since 2026-08-15 it is also how they are invoked. See
    :mod:`dbabrain.transport.common_cli` for why the transport lives app-side and why a failed
    step raises instead of coming back as data.
    """
    if op not in _STEP_COMMANDS:
        raise RestoreByIdError(f"unknown step {op!r}.")
    try:
        return common_cli.run(op, request)
    except common_cli.CommonCliError as exc:
        raise RestoreByIdError(str(exc)) from exc


def _plan_summary(steps: list[dict[str, Any]]) -> str:
    """What a plan restores, in the words a Telegram reader needs: which backups, how many.

    Read off the plan itself rather than written per engine, so it cannot describe work the plan
    does not do.
    """
    parts: list[str] = []
    by_database: dict[str, list[str]] = {}
    logs_of: dict[str, int] = {}
    read_by: dict[str, str] = {}
    for step in steps:
        op, req = step.get("op"), step.get("request") or {}
        paths = [str(p) for p in (req.get("backup_paths") or
                                  ([req["backup_path"]] if req.get("backup_path") else []))]
        names = [_file_name(p) for p in paths]
        if op == "restore-key":
            parts.append("the backup certificate")
        elif op == "restore-full" and req.get("mode") == "import":
            parts.append(f"imp of the export {names[0] if names else '?'} into {req.get('pdb')} "
                         f"({', '.join(req.get('schemas') or [])}), every table's rows counted after")
        elif op == "restore-full" and req.get("mode") == "duplicate":
            parts.append(f"RMAN DUPLICATE {_duplicate_said(step, req)} from "
                         f"{req.get('backup_location') or (paths[0] if paths else '?')} (level 0, "
                         "incrementals and archived logs as RMAN picks them)")
        elif req.get("database_name"):
            # SQL Server: one chain per database.
            words = {"restore-full": f"full {names[0] if names else ''}".strip(),
                     "restore-diff": f"diff {names[0] if names else ''}".strip()}
            if op in words or op == "restore-log":
                source = str(step.get("source_database") or req["database_name"])
                label = source if source.lower() == str(req["database_name"]).lower() \
                    else f"{source} as {req['database_name']}"
                said = by_database.setdefault(label, [])
                if step.get("read_by"):
                    read_by[label] = str(step["read_by"])
                if op != "restore-log":
                    said.append(words[op])
                else:
                    # A log step holds one file since 1.370: a database's logs are counted together,
                    # and a single one is named - the plan says "46 log(s)", a step says which log.
                    count = logs_of.get(label, 0)
                    logs_of[label] = count + len(paths)
                    if count:
                        said.pop()
                    said.append(f"log {names[0]}" if logs_of[label] == 1 and names
                                else f"{logs_of[label]} log(s)")
        elif op in ("restore-full", "restore-diff"):
            # A summary that raised would fail the restore it describes; a step without a named
            # path is described, not indexed.
            chain = ("the planned backup" if not names else f"base backup {names[0]}"
                     + (f" + {len(names) - 1} incremental(s)" if len(names) > 1 else ""))
            parts.append(chain + (", then WAL replay" if req.get("wal_dir") else ""))
        elif op == "restore-log":
            parts.append("WAL replay")
    parts.extend(f"{database}: {' + '.join(words)}" + (f" (read by {read_by[database]})" if database in read_by else "")
                 for database, words in by_database.items())
    return "; ".join(parts)




#: The steps whose files are a restore's chain - the ``common.cli`` command names, as the catalog holds them.
_CHAIN_STEPS = ("restore-full", "restore-diff", "restore-log")


def step_said(step: dict[str, Any]) -> str:
    """One restore step in the words of the chat (0.39.0, 1.370): the database, the backup(s) it
    applies and when they were taken, a STOPAT it carries, and whether it leaves the database open.

    The operator, 2026-11-13: *restore is like backup - it must message every step of its flow;
    restore has restore full -> diff -> log as well, a message for each*. Read off the step itself
    (:func:`_plan_summary`), so it cannot describe work the step does not do; and never the reason a
    restore fails - a step that cannot be described is named by its command.
    """
    try:
        request = step.get("request") or {}
        said = _plan_summary([step]) or str(step.get("op") or "a step")
        if step.get("log_total"):
            # Where this log stands in its database's logs (1.370): a reader of the chat counts them down.
            said += f" ({step['log_number']} of {step['log_total']} logs)"
        ends = _finished_said(step)
        if len(ends) == 1:
            said += f" (backup finished {ends[0]})"
        elif ends:
            said += f" (backups finished {ends[0]} .. {ends[-1]})"
        if request.get("stopat"):
            said += f", stopped at {request['stopat']}"
        if request.get("database_name"):
            said += (" - recovered, the database is open" if request.get("with_recovery")
                     else " - left restoring for the next step")
        if step.get("no_log"):
            said += f" ({step['no_log']})"
        return said
    except Exception:  # noqa: BLE001 - a message is not the restore
        return str(step.get("op") or "a step")


def continued_said(continued: list[dict[str, Any]]) -> str:
    """One line per database a run took up from an unfinished one (1.372), for the chat and the END message."""
    parts = []
    for item in continued:
        name = item["database_name"] if str(item.get("source_database") or "").lower() == str(item["database_name"]).lower() \
            else f"{item.get('source_database')} as {item['database_name']}"
        if item.get("complete"):
            parts.append(f"{name}: kept as run {item.get('from_run')} restored it (to {item.get('after')})")
        else:
            parts.append(f"{name}: continued after {item.get('after_file')} - run {item.get('from_run')} stopped "
                         f"there; {item.get('skipped')} file(s) already applied, {item.get('left')} to go")
    return "; ".join(parts)


def continuation(recorded: list[dict[str, Any]], *, state: Any, restored_to: Any) -> dict[str, Any] | None:
    """Whether a database the target already holds is this entry's own unfinished restore - and after
    which file a run goes on (0.39.0, 1.372). ``None`` when it is not: the name is then held like any
    other database that exists (refused, or replaced when the entry says so).

    The operator, 2026-11-13: *like backup - can a failed restore go on?* Until now it could not: a
    restore that failed after its full left the database RESTORING, and the next run - which since
    1.362 replaces nothing that exists - was refused by that very database. Two records are held to
    each other, and it goes on only where they agree:

    - ``recorded``: the chain rows of this entry's runs onto this target since its last finished
      restore, for this landing name (``BackupCatalogStore.unfinished_chain``) - what makes the
      database *this entry's*; a RESTORING database nobody recorded is somebody's standby.
    - ``restored_to``: what the TARGET says it applied last (``verify-restore``, from msdb) - the
      truth about where it stopped: a SQL Server log is a step of its own since 1.370, so its row says
      which log failed - but a row is what dbabrain asked and heard back, the target is what it holds.

    RESTORING, the target's last backup among the recorded files: continued after that file. ONLINE
    with its last recorded file applied and that file the target's last: this entry's unfinished run
    restored it to its end - kept (``complete``), so the run's other databases can go on.
    """
    if not recorded or not isinstance(restored_to, dict):
        return None
    from dbabrain.lib.restore.moment import offset_between, utc_to_source_clock

    last = _clock(restored_to.get("last_backup_finished"))
    # The rows hold a backup's end in UTC (2.0.0, 1.504); the target's msdb states it in the source's
    # clock, and in UTC by the offset its backup set records. Without that UTC end nothing is matched -
    # so nothing is continued, and the name is held as any other database that exists.
    stated_utc = restored_to.get("last_backup_finished_utc")
    last_utc = _utc(f"{stated_utc} +00:00") if stated_utc else ""
    if not last or not last_utc:
        return None
    at = next((row for row in reversed(recorded) if _utc(row.get("backup_ended_at")) == last_utc), None)
    if at is None:
        return None
    offset = offset_between(last, last_utc)
    found = {"restore_run_id": at.get("restore_run_id"), "file_name": at.get("file_name"), "after": last}
    status = str(state or "").upper()
    if status == "RESTORING":
        return {**found, "complete": False}
    final = recorded[-1]
    if (status == "ONLINE" and str(final.get("result") or "") == "applied"
            and _utc(final.get("backup_ended_at")) == last_utc):
        # Held against what the target says it stopped at: in the source's clock, as msdb states it.
        stopat = (utc_to_source_clock(str(final["stopat"]), offset)
                  if final.get("stopat") and offset is not None else "")
        return {**found, "complete": True, "stopat": stopat}
    return None


def _utc(text: Any) -> str:
    """A stored or stated moment as the store's UTC text, for comparing two; ``""`` for none or unread."""
    from dbabrain.lib.restore.moment import MomentError, stored_moment

    try:
        return stored_moment(str(text)) if str(text or "").strip() else ""
    except MomentError:
        return ""


def _file_name(path: str) -> str:
    """A step's file name, whichever separator its path uses - the last part, or the path itself.

    A SQL Server on Windows reads its backup as ``C:\\...\\APP_LOG_....trn`` (0.39.0): split on ``/``
    alone, the "name" was the whole path, so its chain rows were tied to no catalogued backup file and
    its messages named the path (found by the first restore onto the lab host's native instance, 2026-11-14)."""
    text = str(path or "").rstrip("/\\")
    return re.split(r"[\\/]", text)[-1] or str(path or "")


def _chain_rows(job: Any, steps: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[int, list[int]]]:
    """The chain a plan applies, one row per file in the order they go in, and - per step index - the
    positions of its files. Read off the plan's own steps, so it cannot name a file the plan does not use."""
    rows: list[dict[str, Any]] = []
    positions: dict[int, list[int]] = {}
    for index, step in enumerate(steps):
        files = step.get("chain") or []
        if step.get("op") not in _CHAIN_STEPS or not files:
            continue
        request = step.get("request") or {}
        for number, item in enumerate(files, start=1):
            last = number == len(files)
            path = str(item.get("path") or "")
            rows.append({
                "source_server_id": str(getattr(job, "server_id", "") or ""),
                "target_server_id": str(getattr(job, "target_server_id", "") or getattr(job, "server_id", "") or ""),
                "database_name": str(step.get("source_database") or ""),
                "restored_as": str(request.get("database_name") or ""),
                # A file may say its own step: PostgreSQL's WAL folder travels with the combine.
                "step": str(item.get("step") or step["op"]),
                "file_name": _file_name(path), "file_path": path,
                "backup_ended_at": str(item.get("finished_at") or "") or None,
                # A boolean, as the column is (2.2, 1.617): it was 1 / 0.
                "with_recovery": bool(last and request.get("with_recovery")),
                "stopat": str(request["stopat"]) if last and request.get("stopat") else None})
            positions.setdefault(index, []).append(len(rows))
    return rows, positions


def _chain_types(job: Any, rows: list[dict[str, Any]], positions: dict[int, list[int]],
                 types: dict[int, list[str]]) -> None:
    """Each chain step's file types, each once, in the order its files go in - the catalog's where a row has
    it, else the file read by its name."""
    engine = str(getattr(job, "db_type", "") or "")
    for index, at in positions.items():
        said: list[str] = []
        for position in at:
            row = rows[position - 1]
            kind = str(row.get("file_type") or "") or restore_integrity.script_file_type(
                engine, str(row.get("file_path") or row.get("file_name") or ""))
            if kind and kind not in said:
                said.append(kind)
        types[index] = said


def asked_moment(asked: str | None) -> dict[str, Any]:
    """What a restore was asked to reach, as an answer says it (2.2, 1.617): ``{"point_in_time": <moment> | None,
    "latest": bool}``. The word ``LATEST`` stood in the moment's place; whether it is the newest is its own fact."""
    moment = str(asked or "").strip() or None
    return {"point_in_time": moment, "latest": moment is None}


def storable_moment(asked: str) -> dict[str, str | None]:
    """The run row's asked moment: in UTC with its offset, as every moment asked is (:func:`moment_asked`) - or
    ``None``, nothing asked, which the store records as ``latest`` with the moment it was asked (2.2, 1.617)."""
    return {"point_in_time": str(asked or "").strip() or None}


def _record_chain(catalog: Any, run_id: int | None, job: Any, steps: list[dict[str, Any]], *,
                  clock: int | None = None,
                  types: dict[int, list[str]] | None = None) -> tuple[dict[int, list[int]], str]:
    """Write the plan's chain into the catalog, each file tied to its backup file where the catalog
    knows it. ``({step index: positions}, warning)`` - the warning is said when the chain could not be
    written: the record is not the restore (:func:`copy_gate.close_restore_runs`), but a restore whose
    files nobody can show afterwards says so instead of ending as if they were kept.

    ``types``, when given, is filled with each chain step's file types in the order they go in (2.2, 1.654):
    the catalog's type of each file where the backup recorded it, else its reading by name
    (``integrity.script_file_type``) - what the step's messages are named by."""
    rows, positions = _chain_rows(job, steps)
    if types is not None:
        _chain_types(job, rows, positions, types)
    if not rows:
        return {}, ""
    if catalog is None or run_id is None:
        return {}, ("the files this restore applied are not recorded - no catalog was open for it" if catalog is None
                    else "the files this restore applied are not recorded - the run has no catalog row")
    try:
        # A PostgreSQL base backup is applied as its directory; recorded file by file (1.386), it is tied
        # to its backup_manifest - the file that stands for the whole backup.
        names = {row["file_name"] for row in rows}
        known = catalog.backup_file_facts(server_id=str(getattr(job, "server_id", "") or ""),
                                          file_names=sorted(names | {f"{name}/backup_manifest" for name in names
                                                                     if restore_integrity.is_base_directory("FULL_BASE", name)}))
        facts = []
        for row in rows:
            fact = known.get(row["file_name"]) or known.get(f"{row['file_name']}/backup_manifest")
            facts.append(fact)
            if fact:
                row["file_id"] = fact["file_id"]
                row["file_type"] = str(fact.get("file_type") or "")
        if types is not None:
            _chain_types(job, rows, positions, types)
        _chain_in_utc(rows, facts, clock=clock)
        catalog.plan_chain(int(run_id), rows)
    except Exception as exc:  # noqa: BLE001 - the record is not the restore; it is said, never silent.
        return {}, f"the files this restore applied could not be recorded - {type(exc).__name__}: {exc}"[:400]
    return positions, ""


def _chain_in_utc(rows: list[dict[str, Any]], facts: list[dict[str, Any] | None], *, clock: int | None) -> int | None:
    """The chain's moments in UTC, as the store holds every moment (2.0.0, 1.504). A file's end is the
    backup header's - the SOURCE's clock - and a STOPAT is in that clock too (SQL Server, Oracle) or
    states its offset (PostgreSQL).

    A row tied to a catalogued file takes that file's own end, which the catalog holds in UTC. The rest
    take the source's offset: the one the plan read (``clock``, Oracle / PostgreSQL), else the one the
    tied rows show (header end against the catalog's end of the same backup) - else ``None``, never guessed
    (2.7.0.11: the offset a file name's UTC stamp suggested is gone with the time reading it served)."""
    from collections import Counter

    from dbabrain.lib.restore.moment import offset_between, source_moment_to_utc, stored_moment

    offset = clock
    if offset is None:
        seen = Counter(found for row, fact in zip(rows, facts) if fact and fact.get("backup_ended_at")
                       for found in [offset_between(row.get("backup_ended_at"), str(fact["backup_ended_at"]))]
                       if found is not None)
        offset = seen.most_common(1)[0][0] if seen else None
    for row, fact in zip(rows, facts):
        if fact and fact.get("backup_ended_at"):
            row["backup_ended_at"] = stored_moment(str(fact["backup_ended_at"]))
        else:
            row["backup_ended_at"] = source_moment_to_utc(row.get("backup_ended_at"), offset)
        row["stopat"] = source_moment_to_utc(row.get("stopat"), offset) if row.get("stopat") else None
    return offset


def _mark_chain(catalog: Any, run_id: int | None, positions: list[int] | None, *, result: str,
                error_text: str = "") -> None:
    if catalog is None or run_id is None or not positions:
        return
    try:
        catalog.set_chain_step(int(run_id), positions, result=result, error_text=error_text)
    except Exception:  # noqa: BLE001 - the record is not the restore
        return


def _finished_said(step: dict[str, Any]) -> list[str]:
    """When each backup of a step finished, as its messages print it: in UTC with the offset stated where the
    listing gives it (PostgreSQL's ``finished_at_utc``). A PostgreSQL restore said "backups finished
    2026-12-13 01:06:53 .. 2026-12-16 14:07:47" - the +07 repository host's own clock, no zone - beside
    "stopped at 2026-12-14 11:17:39 +00:00" (the operator, 2026-12-16). A listing that gives only the server's
    clock (SQL Server, Oracle, where STOPAT is in that clock too) is printed as before."""
    said = []
    for item in step.get("chain") or []:
        if item.get("finished_at_utc"):
            said.append(f"{str(item['finished_at_utc'])[:19].replace('T', ' ')} +00:00")
        elif item.get("finished_at"):
            said.append(_clock(item.get("finished_at")))
    return said


def _clock(text: Any) -> str:
    """A moment as ``YYYY-MM-DD HH:MM:SS`` for comparing two of them; ``""`` for none."""
    raw = str(text or "").strip()
    return _server_clock(raw) if raw else ""


def where_it_stopped(expects: list[dict[str, Any]], rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """What the target recorded of each restored database, held to what the plan asked (0.39.0, 1.362).

    ``(landed, off_target)``. A restore that opens and checks clean can still be in the wrong place:
    1.363's stopped seven hours early and said done. So after the check, the target's own record is
    read (``verify-restore`` answers it per database as ``restored_to``) and compared:

    - a moment carried by a STOPAT: the target's ``stop_at`` is that moment;
    - anything else - the newest backup, a moment at or past the newest log, a chain with no log:
      the last backup the target applied ended when the last file of the plan's chain ended.

    Both sides are in the SOURCE's clock - the backup's headers and STOPAT are. ``off_target`` names
    each database whose record differs; one the target gave no record for is ``not read`` and a
    difference of nothing (an engine or a login that cannot answer is not a wrong restore).
    """
    by_name = {str(row.get("database_name") or "").lower(): row for row in rows}
    landed: list[dict[str, Any]] = []
    off_target: list[str] = []
    for expect in expects:
        name = str(expect.get("database_name") or "")
        row = by_name.get(name.lower()) or {}
        got = row.get("restored_to") if isinstance(row.get("restored_to"), dict) else {}
        item = {"database_name": name, "source_database": expect.get("source_database") or name,
                "state": row.get("state"), "asked": expect.get("moment") or "the newest backup",
                "by_stopat": bool(expect.get("stopat")), "chain_ends": expect.get("chain_ends") or "",
                "stop_at": got.get("stop_at"), "last_backup_finished": got.get("last_backup_finished"),
                "last_backup_type": got.get("last_backup_type"), "restored_at": got.get("restored_at"),
                # The plan's own words of where it lands (2.90.09), for the END message.
                **{key: expect[key] for key in ("last_kind", "last_file", "still_until", "still_logs", "past_newest",
                                                "planned", "engine") if key in expect}}
        if expect.get("planned"):
            # PostgreSQL and Oracle (2.90.09): the target keeps no per-database record to read back - what the
            # plan handed the recovery is said, as planned, and fails nothing.
            item.update({"stop_at": expect.get("moment") if expect.get("stopat") else None,
                         "last_backup_finished": expect.get("chain_ends") or None, "verdict": "as planned"})
            landed.append(item)
            continue
        if not got or (not got.get("stop_at") and not got.get("last_backup_finished")):
            item["verdict"] = "not read"
        elif expect.get("stopat"):
            if _clock(got.get("stop_at")) == _clock(expect.get("moment")):
                item["verdict"] = "stopped at the moment asked"
            else:
                item["verdict"] = "NOT at the moment asked"
                off_target.append(f"{name}: asked to stop at {_clock(expect.get('moment'))}, the target recorded "
                                  f"{_clock(got.get('stop_at')) or 'no stop point'}")
        elif not expect.get("chain_ends"):
            item["verdict"] = "not read"
        elif _clock(got.get("last_backup_finished")) == _clock(expect.get("chain_ends")):
            item["verdict"] = "restored to the end of its chain"
        else:
            item["verdict"] = "NOT at the end of its chain"
            off_target.append(f"{name}: its chain ends {_clock(expect.get('chain_ends'))}, the last backup the "
                              f"target applied ended {_clock(got.get('last_backup_finished')) or 'at no known time'}")
        landed.append(item)
    return landed, off_target


def landed_said(landed: list[dict[str, Any]]) -> str:
    """Where each database landed, for the END message, grouped by how it got there (2.90.09).

    The operator, 2026-12-20: *when it finishes, say in full which database reached which moment - now too: five
    restored to now, to what time; six only to their diff, to what time*. One line per way - at the moment by STOPAT,
    at the newest log, on a base or a log the empty logs after it carry to a later time, as at the base when the
    moment needs no log - each database with its own time, in the source's clock."""
    groups: dict[str, list[str]] = {}
    for item in landed:
        head, said = _landed_line(item)
        groups.setdefault(head, []).append(said)
    if len(landed) == 1:
        head, said = next(iter(groups.items()))
        return f"{said[0]} - {head}"
    lines = [f"{len(landed)} databases:"]
    lines.extend(f"• {head} ({len(said)}): {'; '.join(said)}" for head, said in groups.items())
    return "\n".join(lines)


def _landed_line(item: dict[str, Any]) -> tuple[str, str]:
    """``(how, the database and its moment)`` for :func:`landed_said`."""
    name = item["database_name"] if str(item["source_database"]).lower() == str(item["database_name"]).lower() \
        else f"{item['source_database']} as {item['database_name']}"
    verdict = str(item.get("verdict") or "")
    flag = f" - {verdict}" if verdict.startswith("NOT") else ""
    kind = str(item.get("last_backup_type") or item.get("last_kind") or "").upper()
    ended = _clock(item.get("last_backup_finished"))
    asked = str(item.get("asked") or "")
    moment = asked if asked and asked != "the newest backup" else ""
    if verdict == "not read":
        return "stop point not read", name
    if item.get("planned"):
        if item.get("stop_at"):
            return f"to the moment asked, {_clock(item['stop_at'])} (as planned)", name
        if item.get("engine") == "oracle":
            return "to the newest archived log RMAN finds (as planned)", name
        return "to the end of the archived WAL (as planned)", f"{name}: newest WAL {ended or 'not listed'}"
    if item.get("by_stopat") and item.get("stop_at"):
        return f"at the moment asked, {_clock(item['stop_at'])}, by STOPAT on a log{flag}", name
    where = f"{name}: {' '.join(part for part in (kind, ended) if part)}" if kind or ended else name
    still = _clock(item.get("still_until"))
    if still:
        logs = item.get("still_logs")
        return ((f"as at the moment asked: the {'' if moment else 'newest '}empty log(s) after the last backup applied "
                 f"show nothing changed{flag}") if moment and not item.get("past_newest") else
                f"to the newest: last backup with changes applied, the empty log(s) after it show nothing changed"
                f"{flag}"), f"{where}, unchanged to {still} ({logs} empty log(s))"
    if moment and item.get("past_newest"):
        return f"to its newest backup - the moment asked is after it{flag}", where
    if moment:
        return (f"as at the moment asked: no log needed after the last backup applied{flag}" if kind != "LOG"
                else f"to its last log before the moment asked{flag}"), where
    return f"to its newest backup{flag}", where


def _where_it_lands(job: Any, secrets: dict[str, str], *, host: dict[str, Any], data_dir: Any,
                    files: list[dict[str, Any]], catalog: Any = None) -> list[dict[str, Any]]:
    """For a dry run: each database of the restore, the name it lands under, and what the target holds
    under that name now - asked read only (``verify-restore`` with no consistency check).

    SQL Server lands database by database. PostgreSQL and Oracle lay down a whole instance: one row
    saying so, and that the step itself reads what the target holds when it runs.
    """
    engine = str(getattr(job, "db_type", "") or "").lower()
    overwrite = bool(getattr(job, "overwrite_existing", False))
    if engine == "oracle" and getattr(job, "oracle_restore_method", "") == "imp":
        env = getattr(job, "env", None) or {}
        return [{"lands": f"schema(s) {env.get('IMP_INTO') or env.get('IMP_SCHEMAS')} in {env.get('IMP_PDB')}",
                 "will": ("a schema already there is dropped and imported again (overwrite_existing is true)" if overwrite else
                          "refused by its restore step when a schema is already there (overwrite_existing is "
                          "false) - read when it runs, not by this dry run")}]
    if engine not in restore_landing.BY_DATABASE_ENGINES:
        return [{"lands": "the whole instance of the target",
                 "will": ("REPLACES whatever the target instance holds (overwrite_existing is true)" if overwrite else
                          "refused by its restore step when the target instance holds user data "
                          "(overwrite_existing is false) - read when it runs, not by this dry run")}]
    landing = getattr(job, "landing", None)
    if landing is None:
        return []
    found = sorted({str(item.get("path") or "").replace("\\", "/").split("/")[0] for item in files
                    if "/" in str(item.get("path") or "").replace("\\", "/")})
    names = restore_landing.landing_names(landing, found)
    if not names:
        return []
    try:
        target = _sqlserver_target(job, secrets, host=host, data_dir=data_dir)
        # A failed verdict is the usual answer here, not an error: verify-restore says "not usable" for
        # a database that is not there - exactly the name a restore under a new name asks about (found
        # on the first dry run of one, 2026-11-13: the plan read "the target could not be asked").
        _usable, answer, error = common_cli.run_allowing_failure(
            "verify-restore", {"db_type": "sqlserver", "consistency": False, "target": target,
                               "database_names": [lands_as for _source, lands_as in names]})
        rows = answer.get("databases") if isinstance(answer, dict) else None
        if not rows:
            raise errors.OperationFailed(error or "the target gave no answer")
        states = {str(row.get("database_name") or "").lower(): str(row.get("state") or "") for row in rows}
        records = {str(row.get("database_name") or "").lower(): row.get("restored_to") for row in rows}
    except Exception as exc:  # noqa: BLE001 - a dry run says what it could not read; it does not stop.
        return [{"source_database": source, "lands_as": lands_as, "on_target": "not read",
                 "will": f"not known - the target could not be asked: {type(exc).__name__}: {exc}"[:300]}
                for source, lands_as in names]
    # This entry's own unfinished restore (1.372): read only where the entry may not replace - with
    # overwrite_existing true a run restores over what is there, as it always has.
    unfinished: list[dict[str, Any]] = []
    if catalog is not None and not overwrite and any(state and state != "ABSENT" for state in states.values()):
        try:
            unfinished = catalog.unfinished_chain(restore_id=str(job.restore_id),
                                                  target_server_id=str(getattr(job, "target_server_id", "") or
                                                                       getattr(job, "server_id", "") or ""))
        except Exception:  # noqa: BLE001 - without the record nothing is continued; the name is held as before
            unfinished = []
    # Only a plan this node signed is gone on from (2.4.0.1): a run whose plan does not verify is not continued, and
    # its database is refused as any other name the target holds - a new run plans again.
    unsigned_plans: dict[int, Any] = {}
    if unfinished:
        verdicts = catalog.plan_verdicts({int(row["restore_run_id"]) for row in unfinished})
        unsigned_plans = {run_id: verdict for run_id, verdict in verdicts.items() if not verdict.ok}
        unfinished = [row for row in unfinished if int(row["restore_run_id"]) not in unsigned_plans]
    lands = []
    for source, lands_as in names:
        state = states.get(lands_as.lower()) or "ABSENT"
        item: dict[str, Any] = {"source_database": source, "lands_as": lands_as, "on_target": state}
        goes_on = None if state == "ABSENT" or overwrite else continuation(
            [row for row in unfinished if str(row.get("restored_as") or "").lower() == lands_as.lower()],
            state=state, restored_to=records.get(lands_as.lower()))
        if state == "ABSENT":
            item["will"] = "created - the target holds no database of that name"
        elif overwrite:
            item["will"] = f"REPLACES the database there now ({state}) - overwrite_existing is true"
        elif goes_on:
            item["continues"] = goes_on
            item["will"] = (f"KEPT - run {goes_on['restore_run_id']} of this entry restored it to its end "
                            f"({goes_on['after']}) before it failed elsewhere" if goes_on.get("complete") else
                            f"CONTINUED after {goes_on['file_name']} - run {goes_on['restore_run_id']} of this "
                            f"entry stopped there and left it {state}")
        else:
            item["will"] = "REFUSED"
            item["refused"] = (f"{lands_as} exists on the target ({state}) and overwrite_existing is false - "
                               "the restore stops before it restores anything"
                               + (" (it is not an unfinished restore of this entry that can be continued: no "
                                  "failed run of it recorded the backup the target applied last)"
                                  if state.upper() == "RESTORING" else "")
                               + "".join(f"; run {run_id}'s plan is not signed by this node's data key "
                                         f"({verdict.state}: {verdict.reason}) - it is not gone on from"
                                         for run_id, verdict in sorted(unsigned_plans.items())))
        lands.append(item)
    return lands


def _refuse_a_whole_instance_replace_under_a_lockdown(job: Any, *, restore_id: str) -> None:
    """A PostgreSQL or Oracle entry that may replace its target, under a lockdown: refused before the
    copy, by the lockdown's name (0.39.0).

    Its restore lays down the whole instance, and whether the target holds data of its own is read by
    the restore step itself, after the copy - which a lockdown runs without the entry's true. The
    overwrite test on the lab host (2026-11-14, under the lockdown of 2026-11-13) copied its chain, and the
    step then answered *overwrite_existing is not true* for an entry that states true. A lockdown is
    the exception; this entry's intent is to replace, so it waits for the lockdown, said as such."""
    if (str(getattr(job, "db_type", "") or "").lower() in restore_landing.BY_DATABASE_ENGINES
            or not bool(getattr(job, "overwrite_existing", False)) or not _locked()):
        return
    raise RestoreByIdError(
        f"{restore_id}: overwrite_existing is true, so this restore replaces whatever its target instance holds "
        "- and a lockdown is on: nothing is replaced until it is turned off (/spbot_lockdown, or dbabrain "
        "control lockdown off). Nothing was copied or restored.")


def _refuse_a_name_already_held(job: Any, secrets: dict[str, str], *, host: dict[str, Any], data_dir: Any,
                                catalog: Any = None) -> dict[str, dict[str, Any]]:
    """Stop a SQL Server restore whose landing name the target holds, before its copy starts - and
    answer the names this run goes on from instead (1.372): ``{landing name, lower: continuation}``,
    a database this entry's own unfinished restore left RESTORING, or restored to its end.

    Nothing when the entry may replace (``overwrite_existing: true``), names no database
    (``restore_all_databases``), or is another engine - a whole-instance restore is asked by its own
    step. A target that could not be asked is not a refusal here: the step's guard still decides.
    """
    landing = getattr(job, "landing", None)
    overwrite = bool(getattr(job, "overwrite_existing", False))
    # A lockdown holds every replace (1.220): the RESTORE is then sent without REPLACE and refused by
    # the server - after the whole copy, and in words that told the entry to state the true it states
    # (the overwrite test on the lab host, 2026-11-14, under the lockdown of 2026-11-13). Asked here, first.
    locked = overwrite and _locked()
    if (str(getattr(job, "db_type", "") or "").lower() not in restore_landing.BY_DATABASE_ENGINES
            or landing is None or landing.all_databases or (overwrite and not locked)):
        return {}
    lands = _where_it_lands(job, secrets, host=host, data_dir=data_dir, files=[], catalog=catalog)
    held = [item["refused"] for item in lands if item.get("refused")]
    if held and locked:
        names = ", ".join(str(item["lands_as"]) for item in lands if item.get("refused"))
        raise RestoreByIdError(
            f"{job.restore_id}: {names} exist(s) on the target and the entry states overwrite_existing true, "
            "but a lockdown is on - nothing is replaced until it is turned off (/spbot_lockdown, or "
            "dbabrain control lockdown off). Nothing was copied or restored.")
    if held:
        raise RestoreByIdError(
            f"{job.restore_id}: " + "; ".join(held) + ". Nothing was copied or restored. State "
            "overwrite_existing: true on the entry when replacing it is the intent, or map the database to "
            "another name (database_mappings).")
    return {str(item["lands_as"]).lower(): item["continues"] for item in lands if item.get("continues")}


def restore_by_id(request: dict[str, Any], *, data_dir: Any = None,
                  key: str | None = None, key_base64: str | None = None,
                  on_phase: Any = None, catalog: Any = None,
                  job_run_id: int | None = None) -> dict[str, Any]:
    """Restore one configured entry through the common primitives - and say nothing.

    The steps are this module's (:func:`prepare`, :func:`copy`, :func:`metadata`, :func:`certificate`,
    :func:`plan_chain`, :func:`apply`, :func:`cleanup`); the order they run in, and every message
    about them, are the workflow's (0.40.0, 1.375 - the operator, 2026-11-16: *the workflow calls
    each step*): ``workflow.run_restore_by_id``. This is that same run with no one told - what a
    caller that only wants the answer runs. ``on_phase`` is accepted and not called: nothing under the
    workflow says a step any more.

    ``catalog`` records the copy's checksum gate (0.34.0, 1.213b); its run row is closed with the
    restore's outcome. Every restore has a row (1.214), moved through ``restoring`` and
    ``verifying_db``, with ``job_run_id`` (the scheduler's row) and the databases the check opened.
    """
    from dbabrain.backup_restore.workflow import run_restore_by_id

    return run_restore_by_id(request, data_dir=data_dir, key=key, key_base64=key_base64, catalog=catalog,
                             job_run_id=job_run_id, say=None)


# --------------------------------------------------------------------------- #
# The steps - each answers, none says (0.40.0, 1.375)
# --------------------------------------------------------------------------- #
@dataclass
class Prepared:
    """One restore, resolved and held to its rules - what every step after it reads."""

    restore_id: str
    job: Any
    engine: str
    planner: Any
    secrets: dict[str, str]
    host: dict[str, Any]
    point_in_time: str
    copy_only: bool
    dry_run: bool
    skip_transfer: bool
    data_dir: Any
    key: str | None
    key_base64: str | None
    #: The source database's clock, minutes east of UTC, for an Oracle / PostgreSQL point in time
    #: (1.385) - ``None`` when there is none to read or it was not needed.
    source_clock_offset_minutes: int | None = None
    #: The backup catalog the restore was prepared with - an Oracle import reads the dump it chose (2.1, G-26).
    catalog: Any = None

    @property
    def remote(self) -> bool:
        return bool(getattr(self.job, "is_remote", False)) and not self.skip_transfer

    @property
    def from_repository(self) -> bool:
        return getattr(self.job, "restore_from", None) == "repository"


#: Everything a ``restore-by-id`` request may say (1.510, G-02): which entry, to which moment, and how far to go.
REQUEST_KEYS = ("restore_id", "point_in_time", "dry_run", "copy_only", "skip_transfer", "config")


def names_a_secret(job: Any) -> bool:
    """Whether the entry names a secret the run reads - its ``env_secrets``, or who its SQL runs as (1.510).

    An entry whose SQL runs as the host's OS account over WinRM states no ``env_secrets``: with only those
    asked, the store was left unread and its plan, its landing check and its dry run met *not in the secret
    store* for a ref that was there (a point-in-time entry's first dry run, 2026-12-09)."""
    return bool(getattr(job, "env_secrets", None)) or bool(getattr(job, "sql_runs_as", None))


def moment_asked(text: Any, *, restore_id: str) -> str:
    """The moment a restore is asked for, in UTC with its offset; "" for the newest. One that states no offset is
    refused on every engine (``lib.restore.moment.utc_moment_text``) - before the run is claimed or a file copied."""
    from dbabrain.lib.restore.moment import MomentError, utc_moment_text

    if not str(text or "").strip():
        return ""
    try:
        return utc_moment_text(str(text))
    except MomentError as exc:
        raise RestoreByIdError(f"{restore_id}: {exc} Nothing was copied or restored.") from exc


def prepare(request: dict[str, Any], *, data_dir: Any, key: str | None, key_base64: str | None,
            catalog: Any = None) -> Prepared:
    """The entry the request names, held to every rule that refuses it before anything is touched."""
    from dbabrain.backup_restore.backup import _load_secrets
    from dbabrain.backup_restore.restore_script import load_script_restores, unusable_reason

    restore_id = str(request.get("restore_id") or "").strip()
    if not restore_id:
        raise RestoreByIdError("restore_id is required.")
    unread = sorted(set(request) - set(REQUEST_KEYS))
    if unread:
        # 1.510, G-02 (the operator, 2026-12-08): what a restore restores, and the names it lands under, are the
        # entry's - an incident restore is an entry of its own. A key this run would not read was ignored
        # before: `databases` here restored every database the entry names, while its writer believed otherwise.
        raise RestoreByIdError(
            f"restore-by-id reads {', '.join(REQUEST_KEYS)} - not {', '.join(unread)}. The databases and the names "
            "they land under are the entry's database_mappings: register an entry for this restore (inactive) and "
            "run it by its restore_id.")
    point_in_time = moment_asked(request.get("point_in_time"), restore_id=restore_id)
    dry_run = bool(request.get("dry_run"))
    config_path = str(request.get("config") or "") or None

    loaded = load_script_restores(config_path)
    why_not = unusable_reason(loaded, restore_id)
    if why_not:
        # An inactive entry the loader could not read: its own reason, not "no such entry".
        raise RestoreByIdError(why_not)
    jobs = [j for j in loaded if j.restore_id == restore_id]
    if not jobs:
        # An SMB entry (source.backup_share) is not run since 2.2 (1.596): said, with how to restate it.
        from dbabrain.backup_restore.config import retired_smb_entries

        retired = retired_smb_entries(config_path)
        if restore_id in retired:
            raise RestoreByIdError(retired[restore_id]["why"])
        raise RestoreByIdError(f"No backup_restore entry found with restore_id={restore_id}.")
    job = jobs[0]
    copy_only = bool(request.get("copy_only"))
    # The refusals restore-workflow makes before it runs an entry, made here too (0.39.0, 1.361): this
    # second door ran a repository entry the workflow refuses - in place, an engine the repository does
    # not hold - and an entry stating no action.
    from dbabrain.backup_restore.workflow import _entry_action

    if getattr(job, "overwrite_existing", False) is None:
        # Loaded, and stating none (0.39.0, 1.362): the workflow's refusal, at this door too.
        from dbabrain.lib.integrity import require_overwrite_stated

        try:
            require_overwrite_stated(None, label=f"restore_id={restore_id}")
        except Exception as exc:  # noqa: BLE001 - said as this door's own error
            raise RestoreByIdError(str(exc)) from exc
    if str(getattr(job, "db_type", "") or "").lower() in restore_landing.BY_DATABASE_ENGINES:
        # Which databases, under which names (1.362) - refused here, before a file is copied for it.
        try:
            restore_landing.require_landing(getattr(job, "landing", None), label=f"restore_id={restore_id}")
        except restore_landing.LandingError as exc:
            raise RestoreByIdError(str(exc)) from exc
    try:
        # The fields that decide the run, stated (1.366) - refused here, before a file is copied.
        restore_stated.require_stated(getattr(job, "unstated", ()), label=f"restore_id={restore_id}")
    except restore_stated.StatedError as exc:
        raise RestoreByIdError(str(exc)) from exc
    if getattr(job, "restore_from", None) == "repository":
        # The loader already refuses an entry that states no restore_from or action (R50); what this door
        # skipped were the repository's own rules.
        _action, refused = _entry_action(job, copy_only=copy_only)
        if refused is not None:
            raise RestoreByIdError(str(refused))
    if copy_only:
        import dataclasses

        from dbabrain.lib.integrity import ACTION_COPY_ONLY

        if not getattr(job, "is_remote", False):
            # In place, the target reads the source's own folder through a mount: nothing travels,
            # so there is nothing to copy and nothing to prove.
            raise RestoreByIdError(f"{restore_id}: copy only needs a target_server_id other than the "
                                   "source - this entry restores in place, and nothing is copied.")
        job = dataclasses.replace(job, action=ACTION_COPY_ONLY)
    engine = str(job.db_type or "").strip().lower()
    planner = _PLANNERS.get(engine)
    if planner is None:
        raise RestoreByIdError(f"{restore_id}: db_type {engine!r} has no plan.")

    secrets = _load_secrets(data_dir=data_dir, key=key, key_base64=key_base64) if names_a_secret(job) else {}
    host = _host_block(job, data_dir=data_dir, load_secrets=lambda: secrets or _load_secrets(
        data_dir=data_dir, key=key, key_base64=key_base64))
    if assert_target_is_not_source(job, host, data_dir=data_dir) and not dry_run:
        # Before a file is copied (1.510, G-03); a dry run says what each name holds in its plan instead.
        assert_landing_names_are_free(job, secrets or _load_secrets(data_dir=data_dir, key=key,
                                                                    key_base64=key_base64),
                                      host=host, data_dir=data_dir)
    from dbabrain.backup_restore.config import assert_target_is_allowed

    assert_target_is_allowed(restore_id=job.restore_id, target_server_id=getattr(job, "target_server_id", ""),
                             allowed=bool(getattr(job, "allow_production_target", False)), data_dir=data_dir)
    clock = None
    if point_in_time and engine == "oracle":
        clock = _oracle_clock(job, catalog=catalog, data_dir=data_dir, key=key, key_base64=key_base64)
    return Prepared(restore_id=restore_id, job=job, engine=engine, planner=planner, secrets=secrets, host=host,
                    point_in_time=point_in_time, copy_only=copy_only, dry_run=dry_run,
                    skip_transfer=bool(request.get("skip_transfer")), data_dir=data_dir, key=key,
                    key_base64=key_base64, source_clock_offset_minutes=clock, catalog=catalog)


def _oracle_clock(job: Any, *, catalog: Any, data_dir: Any, key: str | None, key_base64: str | None) -> int:
    """The source's clock, minutes east of UTC: Oracle's UNTIL TIME is read in it, whatever the moment states (1.385).

    The source database is asked its offset; a backup's recorded one stands in when it does not answer (a restore
    from the repository of a source that is gone). With neither the restore is refused, before a file is copied.
    """
    from dbabrain.backup_restore import source_clock
    from dbabrain.backup_restore.backup import _load_secrets

    try:
        secrets = _load_secrets(data_dir=data_dir, key=key, key_base64=key_base64)
    except Exception:  # noqa: BLE001 - the login is then resolved by the fill itself
        secrets = None
    clock, why = source_clock.ask(job.server_id, db_type="oracle", data_dir=data_dir, secrets=secrets)
    if clock is None:
        clock = source_clock.recorded(catalog, job.server_id)
    if clock is None:
        raise RestoreByIdError(
            f"{job.restore_id}: Oracle's UNTIL TIME is read in the source's clock, and it could not be had - "
            f"{why or 'not recorded'}; no backup of {job.server_id} recorded it either (record_chain).")
    return clock


def dry_run(prep: Prepared, *, catalog: Any) -> dict[str, Any]:
    """Step 0 alone, read only - nothing copied, made, restored, deleted or written (2.5.0, item 2.2.0.5): the kind's
    list read from the store, each step planned and named as a run would name it, and what would refuse it. The
    steps it says are the store's rows, never a list of this module's."""
    from dbabrain.backup_restore import restore_flow

    job, restore_id, engine = prep.job, prep.restore_id, prep.engine
    answer: dict[str, Any] = {"restore_id": restore_id, "db_type": engine, "dry_run": True,
                              "copy_only": prep.copy_only, **asked_moment(prep.point_in_time), "transferred": None}
    chain = None
    would_refuse: list[str] = []
    if prep.remote:
        # 0.39.0 (1.356): onto another machine a dry run planned from what was already staged - on a
        # target nothing was restored to yet, an empty folder - and failed there. It reads the
        # chain where the copy would read it and asks the target, read only, whether it fits.
        from dbabrain.backup_restore.backup import resolve_ssh_target
        from dbabrain.backup_restore.restore_script import plan_transfer

        source = resolve_ssh_target(job.server_id, label=job.label, data_dir=prep.data_dir)
        target_host = resolve_ssh_target(job.target_server_id, label=job.label,
                                         data_dir=prep.data_dir)
        transfer_plan = plan_transfer(job, source=source, target=target_host, data_dir=prep.data_dir, key=prep.key,
                                      key_base64=prep.key_base64, point_in_time=prep.point_in_time, catalog=catalog)
        # Where it lands (0.39.0, 1.362): asked of the target, read only - a name already held there is
        # said now, as the restore's own refusal or as what it will replace.
        lands = [] if prep.copy_only else _where_it_lands(job, prep.secrets, host=prep.host, data_dir=prep.data_dir,
                                                          files=transfer_plan.get("files") or [], catalog=catalog)
        transfer_plan["would_refuse"] = list(transfer_plan.get("would_refuse") or []) + [
            item["refused"] for item in lands if item.get("refused")]
        would_refuse = list(transfer_plan["would_refuse"])
        answer.update({"transfer_plan": transfer_plan, "lands": lands})
        if not prep.copy_only:
            from dbabrain.backup_restore import steps as S
            from dbabrain.lib.repository_keys import SUFFIX

            paths = in_line_order(job, catalog, prep.point_in_time,
                                  [str(item.get("path") or "") for item in transfer_plan.get("files") or []])
            known = catalog.backup_file_facts(server_id=str(job.server_id), file_names=sorted(
                {restore_integrity.catalog_name(path[: -len(SUFFIX)] if path.endswith(SUFFIX) else path)
                 for path in paths})) if catalog is not None else {}
            chain = S.chain_of_files(paths, engine=engine, known=known)
    elif not prep.copy_only:
        from dbabrain.backup_restore import steps as S

        chain = S.chain_of_planner(prep.planner(
            job, prep.secrets, point_in_time=prep.point_in_time, host=prep.host, data_dir=prep.data_dir, dry_run=True,
            **({"catalog": prep.catalog} if prep.engine in ("oracle", "postgresql", "postgres", "sqlserver") else {})),
            engine=engine)
    rows = restore_flow.dry_rows(prep, catalog=catalog, chain=chain)
    would_refuse += [f"step {row['number']} ({row['name']}): {row['reason']}" for row in rows
                     if row["state"] == "refused"]
    answer.update({"steps": restore_flow.steps_said(rows), "would_refuse": would_refuse,
                   "changed": "nothing - no file copied, no folder made, nothing restored, deleted or written"})
    return answer


def refuse_before_copy(prep: Prepared, *, catalog: Any) -> dict[str, dict[str, Any]]:
    """A name the target already holds, asked BEFORE anything is copied (0.39.0, 1.362), and a whole
    instance replace under a lockdown. Answers the databases a run goes on from, where this entry's
    own unfinished restore left them (1.372)."""
    _refuse_an_older_target(prep.job, data_dir=prep.data_dir)
    resume = _refuse_a_name_already_held(prep.job, prep.secrets, host=prep.host, data_dir=prep.data_dir,
                                         catalog=catalog)
    _refuse_a_whole_instance_replace_under_a_lockdown(prep.job, restore_id=prep.restore_id)
    return resume


def _sqlserver_major(server_id: str, *, data_dir: Any) -> int | None:
    """The ``major_version`` a SQL Server inventory record states, or ``None`` - absent, or not a number."""
    from dbabrain.lib import data_sources

    for record in data_sources.load_db_instances(data_dir):
        if str(record.get("server_id") or "").strip() != server_id:
            continue
        if str(record.get("db_type") or "").strip().lower() not in ("sqlserver", "mssql"):
            return None
        try:
            return int(record.get("major_version"))
        except (TypeError, ValueError):
            return None
    return None


def _refuse_an_older_target(job: Any, *, data_dir: Any) -> None:
    """A SQL Server backup goes onto the same major version or a newer one - never an older one, which SQL Server
    refuses at the first RESTORE (Msg 3169), after the whole chain was copied (1.4.0, 1.446: a 65.7 GiB copy took
    50 minutes before anything was restored). Read from the inventory's ``major_version`` of the source and the
    target, before the copy. Either one unstated is not a refusal: the engine still refuses what it cannot read."""
    if str(getattr(job, "db_type", "") or "").lower() != "sqlserver":
        return
    source_id = str(getattr(job, "server_id", "") or "").strip()
    target_id = str(getattr(job, "target_server_id", "") or "").strip()
    source = _sqlserver_major(source_id, data_dir=data_dir) if source_id else None
    target = _sqlserver_major(target_id, data_dir=data_dir) if target_id else None
    if source is None or target is None or target >= source:
        return
    raise RestoreByIdError(
        f"{job.restore_id}: the target {target_id} is SQL Server major version {target} and the backups come from "
        f"{source_id}, major version {source} - SQL Server restores a backup only onto the same version or a newer "
        "one. Nothing was copied or restored. Restore onto an instance of version "
        f"{source} or later, or correct major_version in db_instances.json if it is wrong.")


def copy(prep: Prepared, *, catalog: Any, restore_run_id: int) -> tuple[dict[str, Any], Any]:
    """The chain copied onto the target and proven there (decrypted on its way from an encrypted
    repository) - ``(transferred, target_host)``, recorded into the run step 0 opened. Only for a restore onto
    another machine."""
    from dbabrain.backup_restore.backup import resolve_ssh_target
    from dbabrain.backup_restore.restore_script import transfer_backup_to_target

    job = prep.job
    source = resolve_ssh_target(job.server_id, label=job.label, data_dir=prep.data_dir)
    target_host = resolve_ssh_target(job.target_server_id, label=job.label, data_dir=prep.data_dir)
    transferred = transfer_backup_to_target(job, source=source, target=target_host, data_dir=prep.data_dir,
                                            key=prep.key, key_base64=prep.key_base64, prune=False,
                                            point_in_time=prep.point_in_time, catalog=catalog,
                                            restore_run_id=restore_run_id)
    return transferred, target_host


def metadata(prep: Prepared, phase: str) -> dict[str, Any]:
    """One instance-metadata phase around the restore - its report, never raising: the databases are
    the deliverable. ``{"status": "OFF", "reason": ...}`` when the entry restores none (an engine whose
    logins are inside the physical backup, or the entry's field off)."""
    from dbabrain.backup_restore.restore_script import replay_metadata_phase

    plan = getattr(prep.job, "server_metadata", None)
    if plan is None or not getattr(plan, "enabled", False):
        reason = ("logins, roles and grants are inside the physical backup"
                  if prep.engine in ("oracle", "postgresql", "postgres") else "server_metadata is off for this entry")
        return {"ok": True, "status": "OFF", "reason": reason}
    from dbabrain.backup_restore.server_metadata import replays_agent_jobs
    from dbabrain.lib import instance_bundle

    restored = None
    if phase == instance_bundle.POST_DATABASE and replays_agent_jobs(plan):
        try:
            restored = landed_names(prep)
        except Exception as exc:  # noqa: BLE001 - never raising: the databases are the deliverable; said instead
            why = f"the databases this restore landed could not be named - {type(exc).__name__}: {exc}"[:500]
            return {"ok": False, "status": "SKIPPED", "error": why}
    _line, report = replay_metadata_phase(prep.job, phase=phase, data_dir=prep.data_dir, on_phase=None,
                                          restored=restored)
    if report is None:
        return {"ok": True, "status": "OFF", "reason": f"the entry's server_metadata has no {phase} phase"}
    return report


def landed_names(prep: Prepared) -> list[tuple[str, str]]:
    """The databases a SQL Server restore lands, ``(source, target)`` each - what its Agent jobs are taken through
    (2.7.0.9): the entry's ``database_mappings``, or with ``restore_all_databases`` every database the one choice holds
    a line for (2.7.0.11), as the planner lands them - never what the target or the staging happens to hold."""
    landing = restore_landing.require_landing(getattr(prep.job, "landing", None),
                                              label=f"restore_id={prep.restore_id}")
    found: list[str] = []
    if landing.all_databases:
        found = sorted(line.database for line in _chosen(prep.job, prep.catalog, prep.point_in_time,
                                                          engine="sqlserver").lines)
    return restore_landing.landing_names(landing, found)


def metadata_warning(report: dict[str, Any], phase: str) -> str | None:
    """A phase asked for and not replayed is a warning on a restore that worked (1.88) - never a failure."""
    if report.get("status") == "OFF" or report.get("ok", True):
        return None
    return (f"instance metadata ({phase}) was asked for and not replayed - "
            f"{report.get('error') or report.get('status') or 'see the restore events'}")


def certificate(prep: Prepared) -> dict[str, Any]:
    """The backup's certificate, from dbabrain's vault, imported on the target - before the chain is
    planned: RESTORE HEADERONLY cannot read an encrypted backup on an instance without it (Msg 33111).
    Answers ``{"status": "imported" | "none" | "not_applicable", ...}``."""
    job = prep.job
    if prep.engine != "sqlserver":
        return {"status": "not_applicable", "engine": prep.engine}
    if not job.env_secrets.get("BACKUP_ENCRYPTION_PASSWORD"):
        return {"status": "none"}
    password = _secret(job.env_secrets["BACKUP_ENCRYPTION_PASSWORD"], prep.secrets,
                       where=f"{job.restore_id}.env_secrets.BACKUP_ENCRYPTION_PASSWORD")
    name = job.env.get("BACKUP_CERT_NAME", sqlserver_certificate.DEFAULT_NAME)
    step = _key_from_vault(job, name=name, password=password, target=_sqlserver_target(job, prep.secrets,
                           host=prep.host, data_dir=prep.data_dir), host=prep.host,
                           directory=_visible_dir(job), dry_run=False)
    return {"status": "imported", "name": name, "vault_row": step.get("vault_row"), "step": step}


def plan_chain(prep: Prepared, *, resume: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """The chain to apply - each full, diff and log a step, then the check - read where it is staged.
    The certificate is :func:`certificate`'s, already imported."""
    kwargs: dict[str, Any] = {"resume": resume} if resume else {}
    if prep.engine == "sqlserver":
        kwargs["with_certificate"] = False
    if prep.engine == "oracle":
        kwargs["clock_offset_minutes"] = prep.source_clock_offset_minutes
        kwargs["catalog"] = prep.catalog
    if prep.engine in ("postgresql", "postgres", "sqlserver"):
        kwargs["catalog"] = prep.catalog
    return prep.planner(prep.job, prep.secrets, point_in_time=prep.point_in_time, host=prep.host,
                        data_dir=prep.data_dir, dry_run=False, **kwargs)


def apply(step: dict[str, Any], *, catalog: Any, run_id: int | None, positions: list[int] | None,
          name_it: bool = False) -> dict[str, Any]:
    """One step of the plan run, and the files it carries marked applied or failed in the restore's chain.

    ``name_it``: the flow said nothing of this step before it ran (a log - said only once applied), so its error
    names it. The error is said under the flow's own step (*11. Restore process FAILED at step 7*), once: it
    carried the entry's name, which the header already says, and a count of the chain's steps of its own -
    *ORA_SALES_TO_DRILL: step 1 of 1 failed - RMAN DUPLICATE of ...* under *FAILED at step 5*,
    whose 5.1 start had said the duplicate already (2.5.0, 2.2.0.7)."""
    try:
        outcome = _execute(step["op"], step["request"])
    except Exception as exc:
        # One command carries a step's files, so the step's error is each of theirs.
        _mark_chain(catalog, run_id, positions, result="failed", error_text=f"{type(exc).__name__}: {exc}")
        if name_it and isinstance(exc, RestoreByIdError):
            raise RestoreByIdError(f"{step_said(step)}: {exc}") from exc
        raise
    _mark_chain(catalog, run_id, positions, result="applied")
    return outcome


def step_facts(step: dict[str, Any]) -> dict[str, Any]:
    """What a chain step applies, as facts - its database, the name it lands as, its files and when they
    were taken, a STOPAT, whether it opens the database. The workflow words it."""
    request = step.get("request") or {}
    paths = [str(p) for p in (request.get("backup_paths") or
                              ([request["backup_path"]] if request.get("backup_path") else []))]
    landing = str(request.get("database_name") or "")
    return {"op": step.get("op"), "database": str(step.get("source_database") or landing),
            "landing": landing, "files": [_file_name(p) for p in paths],
            "finished": _finished_said(step),
            "stopat": str(request.get("stopat") or ""), "recovered": bool(request.get("with_recovery")),
            "mode": str(request.get("mode") or ""), "wal": bool(request.get("wal_dir")),
            "summary": _plan_summary([step]), "log_number": step.get("log_number"), "log_total": step.get("log_total"),
            "no_log": str(step.get("no_log") or "")}


def cleanup(prep: Prepared, *, transferred: dict[str, Any], target_host: Any, run_id: int | None,
            catalog: Any) -> dict[str, Any]:
    """Every copy this entry staged, deleted now the databases are restored and checked (1.371), and the
    staged files past retention pruned. Never turns a verified restore into a failed one: what could not
    be done comes back as ``warnings``."""
    from dbabrain.backup_restore.restore_script import (
        delete_decrypted_staging,
        prune_staged_backups,
        staged_copies_of_entry,
    )

    job = prep.job
    warnings: list[str] = []
    decrypted = list(transferred.get("files") or []) if transferred.get("encrypted") else []
    staged: list[dict[str, Any]] = []
    try:
        staged = staged_copies_of_entry(job, catalog, exclude_paths={str(one.get("path")) for one in decrypted})
    except Exception as exc:  # noqa: BLE001 - the cleanup never turns a verified restore into a failed one
        warnings.append(f"staging: the copies this entry staged could not be read from the catalog - "
                        f"{type(exc).__name__}: {exc}"[:400])
    to_delete = decrypted + staged
    plain = None
    if to_delete:
        try:
            plain = delete_decrypted_staging(job, target=target_host, files=to_delete, restore_run_id=run_id,
                                             data_dir=prep.data_dir, key=prep.key, key_base64=prep.key_base64,
                                             catalog=catalog)
        except Exception as exc:  # noqa: BLE001 - the cleanup never turns a verified restore into a failed one
            plain = {"plain_files": len(to_delete), "deleted": 0, "already_gone": 0, "bytes_deleted": 0,
                     "error": f"the staged copies could not be deleted and are still in the clear on "
                              f"{job.target_server_id} - {type(exc).__name__}: {exc}"[:400]}
        if plain.get("error"):
            warnings.append(f"staging: {plain['error']}")
        if plain.get("record_error"):
            warnings.append(f"staging: {plain['record_error']}")
        plain["earlier_runs"] = sum(1 for one in staged if one.get("restore_run_id") not in (None, run_id))
    pruned = prune_staged_backups(job, target=target_host, data_dir=prep.data_dir, key=prep.key,
                                  key_base64=prep.key_base64, catalog=catalog)
    # Said in the run's own words (0.38.0): a staged file the catalog does not know is kept and
    # named, and one that should have gone and did not is a warning on a restore that worked.
    kept = pruned.get("kept_unknown") or []
    if kept:
        names = ", ".join(str(one.get("path") or "").rsplit("/", 1)[-1] for one in kept[:3])
        warnings.append(
            f"{len(kept)} staged file(s) past retention are not in the catalog and were kept "
            f"({names}{', ...' if len(kept) > 3 else ''}) - clear one with "
            "common.cli delete-file and \"force\": true")
    if pruned.get("error"):
        warnings.append(f"staging cleanup: {pruned['error']}")
    return {"plain": plain, "pruned": pruned, "kept": len(kept), "warnings": warnings}
