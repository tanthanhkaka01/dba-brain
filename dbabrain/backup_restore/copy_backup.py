from __future__ import annotations

from dbabrain.lib import errors
from dbabrain.backup_restore.shell_quoting import _BACKUP_TIMESTAMP_RE, backup_time_from_name, _log_progress, _write_temp_powershell_script  # noqa: F401 - one definition

import dataclasses
import datetime as dt
import fnmatch
import logging
import os
import re
import shlex
import shutil
import socket
import stat
import sys
import tempfile
import time
from pathlib import Path, PurePosixPath

from dbabrain.backup_restore.config import BackupRestoreConfig, load_restore_config
from dbabrain.lib import data_sources
from dbabrain.lib import sqlserver_backup_chain as chain_rule
from dbabrain.lib.remote_host import RemoteHost
from dbabrain.lib import integrity as restore_integrity_rules
from dbabrain.logging_ops import log_event


ROBOCOPY_SUCCESS_MAX_EXIT_CODE = 7


@dataclasses.dataclass(frozen=True)
class CopyBackupFileResult:
    source_file: Path
    target_file: Path
    status: str
    bytes: int


@dataclasses.dataclass(frozen=True)
class CopyBackupResult:
    returncode: int
    source_backup_dir: Path
    local_import_dir: Path
    files_considered: int
    copied: int
    skipped: int
    file_results: tuple[CopyBackupFileResult, ...]
    failed: int = 0
    replaced: int = 0
    #: The catalog's run row, and the gate's answer - counts per verdict, ``proven`` (0.34.0).
    restore_run_id: int | None = None
    integrity: dict | None = None


class _Gate:
    """One restore run's checksum gate on the Linux copy paths (0.34.0, 1.213).

    Holds what every file is held to - the entry's ``integrity``, the catalog, the run row - and the
    target's login, so the smbclient pre-skip and the SFTP push answer to the same rules:
    ``copy_gate.confirm_on_target`` for a file already on the target, ``copy_gate.copy_verified_batch``
    for a file copied. A file that is not proven fails the copy, and the restore is never run on it.
    """

    def __init__(self, config: BackupRestoreConfig, catalog, *, logger: logging.Logger | None) -> None:
        from dbabrain.lib import integrity as restore_integrity

        self.config = config
        self.integrity = restore_integrity.require_restore_integrity(
            {"integrity": config.integrity.as_record()} if config.integrity else {},
            label=f"restore_id={config.restore_id or '?'}")
        self.catalog = catalog
        self.logger = logger
        self.outcomes: list = []
        self.restore_run_id: int | None = None
        if catalog is not None:
            from dbabrain.lib.version import __version__

            self.restore_run_id = catalog.start_restore_run(
                # A copy-only run is recorded as one: it never counts as a restore (1.216).
                action=restore_integrity.ACTION_COPY_ONLY if config.action == restore_integrity.ACTION_COPY_ONLY
                else restore_integrity.ACTION_RESTORE, restore_id=config.restore_id, source_server_id=config.source_id,
                target_server_id=config.target_id, target_folder=str(config.vm_import_unc),
                copy_max_retry=self.integrity.copy_max_retry, phase="copying", tier=getattr(config, "tier", None),
                node_host=socket.gethostname(), app_version=__version__)

    def _item(self, *, relative: str, target_posix: str, source_display: str, stored: dict) -> "object":
        from dbabrain.backup_restore.copy_gate import FileToCopy
        from dbabrain.lib import integrity as restore_integrity

        row = stored.get(PurePosixPath(relative).name) or {}
        parts = [part for part in relative.split("/") if part]
        return FileToCopy(
            source_server_id=self.config.source_id, target_server_id=self.config.target_id,
            file_name=PurePosixPath(relative).name, file_type=restore_integrity.sqlserver_file_type(relative),
            source_path=source_display, target_path=target_posix, database_name=parts[0] if len(parts) > 1 else "",
            engine="sqlserver", checksum_after_backup=row.get("checksum_after_backup"),
            size_after_backup=row.get("size_bytes"),
            file_id=row.get("file_id"), source_host_path=str(row.get("host_path") or ""),
            target_host_path=target_posix, backup_taken_at=row.get("backup_ended_at"))

    def _stored(self, names: list[str]) -> dict:
        return self.catalog.stored_files(server_id=self.config.source_id, file_names=names) if self.catalog else {}

    def hash_targets(self, remote: RemoteHost):
        """The Linux target, hashed on itself - one ``common.cli file-checksum`` per batch, as long as the entry's
        ``hash_timeout_seconds`` says (1.518 phase 4)."""
        from dbabrain.transport import common_cli

        timeout = int(self.config.hash_timeout_seconds)

        def batch(paths: list[str]) -> dict:
            if not paths:
                return {}
            answer = common_cli.run("file-checksum", {"host": remote.host_block(), "paths": list(paths),
                                                      "timeout_seconds": timeout}, timeout_seconds=timeout + 60)
            return {item["path"]: (item["sha256"], item.get("size_bytes")) for item in answer.get("files") or []}
        return batch

    @staticmethod
    def hash_local(paths: list[str]) -> dict:
        """Paths this process reads itself - a Windows node's UNC target (1.213b). The bytes hashed are
        the ones the share serves, which are the ones the restore will read."""
        found = {}
        for path in paths:
            file = Path(path)
            if file.is_file():
                found[path] = (_local_sha256(file), file.stat().st_size)
        return found

    def confirm(self, candidates: list[tuple[str, str]], *, hash_targets) -> set[str]:
        """``candidates``: ``(relative, target)`` of files the target holds at the source's size.
        Answers the relatives proven against the catalog; the rest are copied."""
        from dbabrain.backup_restore.copy_gate import confirm_on_target

        stored = self._stored([PurePosixPath(rel).name for rel, _ in candidates])
        items = [self._item(relative=rel, target_posix=target, stored=stored,
                            source_display=f"{self.config.prod_backup_share}\\{rel.replace('/', chr(92))}")
                 for rel, target in candidates]
        outcomes, remaining = confirm_on_target(items, integrity=self.integrity, hash_targets=hash_targets,
                                                catalog=self.catalog, restore_run_id=self.restore_run_id)
        proven = [index for index in range(len(items)) if index not in set(remaining)]
        self.outcomes.extend(outcomes[index] for index in proven)
        return {candidates[index][0] for index in proven}

    def copy(self, files: list[tuple[Path, str, str, str]], put, *, hash_targets, copy_engine: str) -> list:
        """``files``: ``(local, relative, target, source_display)``; ``put(local, target)`` copies
        one. Answers one outcome per file, in order."""
        from dbabrain.backup_restore.copy_gate import copy_verified_batch

        stored = self._stored([PurePosixPath(rel).name for _, rel, _, _ in files])
        items = [self._item(relative=rel, target_posix=target, source_display=display, stored=stored)
                 for _, rel, target, display in files]
        local_of = {item.source_path: local for item, (local, _, _, _) in zip(items, files)}
        target_of = {item.target_path: local for item, (local, _, _, _) in zip(items, files)}

        def hash_sources(paths: list[str]) -> dict:
            # The bytes this node read from the share: what the copy will carry, hashed here.
            return {path: (_local_sha256(local_of[path]), local_of[path].stat().st_size)
                    for path in paths if local_of.get(path) is not None and local_of[path].is_file()}

        outcomes = copy_verified_batch(
            items, integrity=self.integrity, hash_sources=hash_sources, hash_targets=hash_targets,
            copy=lambda item: put(target_of[item.target_path], item.target_path),
            catalog=self.catalog, restore_run_id=self.restore_run_id, copy_engine=copy_engine)
        self.outcomes.extend(outcomes)
        return outcomes

    def finish(self) -> dict:
        from dbabrain.backup_restore.copy_gate import summarize

        summary = summarize(self.outcomes)
        if self.catalog is not None and self.restore_run_id is not None:
            self.catalog.set_restore_run(
                self.restore_run_id, phase="verified" if summary["proven"] else "refused",
                chain_files=summary["files"], files_matched=summary["verdicts"].get("match", 0),
                files_recopied=summary["recopied"],
                refused_reason="; ".join(summary["unproven"])[:2000])
        summary["restore_run_id"] = self.restore_run_id
        return summary


def _local_sha256(path: Path) -> str:
    return restore_integrity_rules.sha256_of_file(path)


def share_login_request(*, credential_target: str, username: str, password_env: str) -> dict[str, str] | None:
    """The ``smb-credential`` request for one share login, the password resolved here - or ``None``
    when no login is configured. ``cmdkey`` itself runs in ``common`` since 0.24.0 (rules R10)."""
    if not credential_target and not username and not password_env:
        return None
    if not credential_target or not username or not password_env:
        raise ValueError("credential_target, username, and password_env are all required when credential setup is enabled.")
    password = resolve_password_ref(password_env)
    if not password:
        raise errors.NotConfigured(f"Password ref not found in environment or secret_text.json: {password_env}")
    return {"target": credential_target, "username": username, "password": password}


def store_share_logins(requests: list[dict[str, str]]) -> None:
    """Store each login Windows needs for the UNC paths that follow (``common.cli smb-credential``)."""
    from dbabrain.backup_restore import share

    for request in requests:
        share.store_login(**request)


def resolve_password_ref(password_ref: str) -> str:
    env_value = os.getenv(password_ref, "").strip()
    if env_value:
        return env_value
    secrets = data_sources.load_secret_text()
    return str(secrets.get(password_ref, "")).strip()


def copy_share_login_requests(config: BackupRestoreConfig) -> list[dict[str, str]]:
    """The share logins a copy needs stored: the source share's, and a Windows target's."""
    requests = []
    prod = share_login_request(
        credential_target=config.prod_smb_credential_target,
        username=config.prod_smb_username,
        password_env=config.prod_smb_password_env,
    )
    if prod:
        requests.append(prod)
    if not config.is_linux:
        vm = share_login_request(
            credential_target=config.vm_credential_target,
            username=config.vm_username,
            password_env=config.vm_password_env,
        )
        if vm:
            requests.append(vm)
    return requests


def should_list_the_share(config: BackupRestoreConfig) -> bool:
    """A Windows node copying UNC to UNC lists the source through ``smb-list``."""
    return os.name == "nt" and str(config.prod_backup_share).startswith("\\\\") and str(config.vm_import_unc).startswith("\\\\")


#: The four ways a copy reads its source and writes its target.
ENGINE_SMBCLIENT = "smbclient"   # a Linux node: the share through smb-list / smb-get, then SFTP
ENGINE_SFTP = "sftp"             # a Windows node to a Linux target: the share as a path, then SFTP
ENGINE_SHARE = "share"           # a Windows node, share to share: the source through smb-list
ENGINE_PYTHON = "python"         # both ends as paths this process can read


def copy_engine(config: BackupRestoreConfig) -> str:
    """Which of the four this copy is - asked by the copy, and by the space check that counts for it.

    One rule, because the two must read the source the same way: the check walked the share as a
    path whatever the copy did, and on a Linux node a UNC path is no folder at all - it found
    nothing, counted **0 bytes** and passed, on every restore the worker ran (review notes R8).
    """
    if config.is_linux and _running_on_linux() and _is_unc_share(config.prod_backup_share):
        return ENGINE_SMBCLIENT
    if config.is_linux:
        return ENGINE_SFTP
    if should_list_the_share(config):
        return ENGINE_SHARE
    return ENGINE_PYTHON


def build_robocopy_command(config: BackupRestoreConfig) -> list[str]:
    _validate_unc_source(config.prod_backup_share)
    cmd = [
        config.robocopy_path,
        str(config.prod_backup_share),
        str(config.vm_import_unc),
        "/E",
        "/Z",
        "/FFT",
        "/R:3",
        "/W:5",
    ]
    if config.robocopy_log_path:
        cmd.append(f"/LOG:{config.robocopy_log_path}")
    return cmd


def list_backup_files(source_dir: Path, patterns: tuple[str, ...]) -> list[Path]:
    return _scan_backup_files(source_dir=source_dir, patterns=patterns, cutoff=None)


def mapped_database_folders(config: BackupRestoreConfig) -> list[str]:
    """The folders a copy reads: one per mapped source database, as the entry spells it - or ``[]``
    when the entry maps none, which means everything on the share.

    The backup jobs write ``<share>/<database>/<FULL|DIFF|LOG>/``, and the restore looks for
    ``<import>/<source_database>/FULL``. The Linux node's copy (``smbclient``) always read only the
    mapped folders; the Windows node's two did not, and took every recent file on the WHOLE share
    - on 2026-09-27, an entry mapping two databases of a production server would have staged the third's 30 G
    full and a day of its logs into a lab VM with 17 G free. Reading ``<share>/<spelling>`` also
    stages it under that spelling, which is the one the restore then asks the Linux target for.
    """
    return [mapping.source_database for mapping in config.databases if mapping.source_database]


def newest_backup_hint(config: BackupRestoreConfig, *, now: float | None = None) -> str:
    """What to add when the copy window holds nothing: the newest matching file there IS, and how
    long before the window it was written.

    "Selected no files" read like a window that was set too narrow. On 2026-09-27 it meant the
    share was dead: a production server's Agent share had had no new file for eight days, because dbabrain's
    own backup job writes that server's backups somewhere else now - and every entry for that server still
    named the old share. Only asked on this failure, so it may list the folders it reads.
    """
    from dbabrain.backup_restore import share

    root = str(config.prod_backup_share).replace("/", "\\").rstrip("\\")
    patterns = [pattern.lower() for pattern in config.copy_file_patterns]
    folders = mapped_database_folders(config)
    newest: tuple[float, str] | None = None
    try:
        password = resolve_password_ref(config.prod_smb_password_env) if config.prod_smb_password_env else ""
        for listed in ([f"{root}\\{name}" for name in folders] if folders else [root]):
            for item in share.list_files(listed, username=config.prod_smb_username or "", password=password):
                modified = item.get("modified_epoch")
                name = str(item.get("name") or "").lower()
                if modified is None or not any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns):
                    continue
                if newest is None or float(modified) > newest[0]:
                    newest = (float(modified), f"{listed}\\{item['path']}")
    except Exception as exc:  # noqa: BLE001 - the hint must never replace the error it explains.
        return f" - and the share could not be listed to say more ({exc})"
    if newest is None:
        return " - nothing under it matches the entry's copy_file_patterns at all"
    written = dt.datetime.fromtimestamp(newest[0], tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    cutoff, _end = _copy_window_timestamps(config, now=now)
    if cutoff is None or newest[0] >= cutoff:
        return f" - the newest matching file there is {newest[1]}, written {written}"
    days = (cutoff - newest[0]) / 86400
    return (f" - the newest matching file there is {newest[1]}, written {written}, {days:.1f} day(s) "
            "before the window opens: the source no longer writes its backups to this share, or the "
            "entry names the wrong one")


def list_recent_backup_files(config: BackupRestoreConfig | None = None, *, now: float | None = None,
                              report=None) -> list[Path]:
    """The backups this copy moves: each database's restore chain, else its copy window.

    The chain is the one the restore will apply (:func:`chain_until`, :mod:`dbabrain.lib.
    sqlserver_backup_chain`); a database the chain cannot be settled for is copied by its window as
    before. The space check counts this same list, so it measures what is copied.
    """
    restore_config = config or load_restore_config()
    cutoff, end_ts = _copy_window_timestamps(restore_config, now=now)
    root = restore_config.source_backup_dir
    folders = mapped_database_folders(restore_config)
    found: list[tuple[float, Path]] = []
    for source_dir in ([root / name for name in folders] if folders else [root]):
        found.extend(_scan_backup_files_with_mtime(
            source_dir=source_dir,
            patterns=restore_config.copy_file_patterns,
            cutoff=None,
            end_ts=None,
        ))
    candidates = [
        chain_rule.Candidate(item=(mtime, path), database=path.parent.parent.name,
                             kind=chain_rule.kind_from_folder(path.parent.name),
                             timestamp=backup_time_from_name(path.name) or mtime)
        for mtime, path in found
    ]
    chosen = _chain_or_window(
        restore_config, candidates,
        in_window=lambda item: (cutoff is None or item[0] >= cutoff) and (end_ts is None or item[0] <= end_ts),
        report=report)
    return [path for _, path in sorted(chosen, key=lambda item: (item[0], str(item[1]).lower()))]


def chain_until(config: BackupRestoreConfig) -> float | None:
    """The moment the copy's chain is cut at: the point in time, or ``None`` for latest."""
    end = config.copy_window_end_utc
    return end.timestamp() if end is not None else None


def _chain_or_window(config: BackupRestoreConfig, candidates: list, *, in_window, report=None) -> list:
    """The chain's items, plus - for a database the chain could not be settled for - its window.

    ``copy_recent_hours`` stopped deciding what a SQL Server restore copies (0.26.0 §1.74): the copy
    took every file of its window, which for a weekly FULL is eight days of DIFFs and LOGs - 527.9
    GiB on the 2026-10-01 drill, for a chain of 56.8 GiB. It is still the fallback, and still how old
    a staged FULL may be for the restore step to take it.
    """
    if str(getattr(config, "copy_selection", "chain") or "chain") == "window":
        # The entry asked for the whole range (copy_selection: window): every file of the window -
        # and the chain, since 2026-10-03, so a window shorter than the FULL interval still stages
        # the FULL the restore applies; a window copy is never less restorable than a chain copy.
        # The same rule as the copy to another machine (common.cli copy-backup-dir window_hours).
        # The space check counts this list, so it is refused if it does not fit.
        picked = [c.item for c in candidates if in_window(c.item)]
        chosen = set(picked)
        picked += [item for item in chain_rule.restore_chain(candidates, until=chain_until(config)).selected
                   if item not in chosen]
        if callable(report):
            report(f"copy_selection=window: {len(picked)} of {len(candidates)} file(s), the chain "
                   "and every file of the copy window")
        return picked
    choice = chain_rule.restore_chain(candidates, until=chain_until(config))
    unresolved = {name.lower() for name in choice.unresolved}
    picked = list(choice.selected) + [
        c.item for c in candidates
        if str(c.database or "(no database folder)").lower() in unresolved and in_window(c.item)]
    if callable(report):
        for line in choice.lines:
            report(line)
    return picked


def _copy_window_timestamps(config: BackupRestoreConfig, *, now: float | None = None) -> tuple[float | None, float | None]:
    start_ts = config.copy_window_start_utc.timestamp() if config.copy_window_start_utc is not None else None
    end_ts = config.copy_window_end_utc.timestamp() if config.copy_window_end_utc is not None else None
    if start_ts is None and config.copy_recent_hours > 0:
        start_ts = (time.time() if now is None else now) - (config.copy_recent_hours * 60 * 60)
    return start_ts, end_ts


def _scan_backup_files(*, source_dir: Path, patterns: tuple[str, ...], cutoff: float | None, end_ts: float | None = None) -> list[Path]:
    return [path for _, path in _scan_backup_files_with_mtime(
        source_dir=source_dir, patterns=patterns, cutoff=cutoff, end_ts=end_ts)]


def _scan_backup_files_with_mtime(*, source_dir: Path, patterns: tuple[str, ...], cutoff: float | None,
                                  end_ts: float | None = None) -> list[tuple[float, Path]]:
    """``(mtime, path)`` for every file under ``source_dir`` matching a pattern, in the window,
    oldest first. A folder that is not there answers nothing - a mapped database with no backups
    yet is the restore's to report, not the copy's."""
    if not source_dir.is_dir():
        return []
    seen: set[str] = set()
    files: dict[str, tuple[float, Path]] = {}
    for pattern in patterns:
        for path in source_dir.rglob(pattern):
            key = str(path).lower()
            if key in seen:
                continue
            seen.add(key)
            try:
                file_stat = path.stat()
            except OSError:
                continue
            if not stat.S_ISREG(file_stat.st_mode):
                continue
            if cutoff is not None and file_stat.st_mtime < cutoff:
                continue
            if end_ts is not None and file_stat.st_mtime > end_ts:
                continue
            files[key] = (file_stat.st_mtime, path)
    return sorted(files.values(), key=lambda item: (item[0], str(item[1]).lower()))


def copy_backup_file(source_file: Path, *, source_root: Path, target_root: Path) -> CopyBackupFileResult:
    relative_path = source_file.relative_to(source_root)
    target_file = target_root / relative_path
    source_size = source_file.stat().st_size

    if target_file.exists() and target_file.stat().st_size == source_size:
        return CopyBackupFileResult(
            source_file=source_file,
            target_file=target_file,
            status="SKIPPED_EXISTS",
            bytes=source_size,
        )

    target_file.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source_file, target_file)
    return CopyBackupFileResult(
        source_file=source_file,
        target_file=target_file,
        status="COPIED",
        bytes=source_size,
    )


def list_recent_backup_files_on_share(
    config: BackupRestoreConfig,
    *,
    now: float | None = None,
) -> list[Path]:
    """The recent backups on a Windows source share, read through ``common.cli smb-list`` (R10).

    The same selection the PowerShell scan made until 0.24.0 - in the mapped database folders only
    since 0.24.1 (:func:`mapped_database_folders`): every file whose NAME matches a copy
    pattern (case-insensitive, as ``Get-ChildItem -Include`` matched) and whose last write falls in
    the copy window - oldest first, then by full path.
    """
    return [path for _, path, _size in _select_on_share(config, now=now)]


def _select_on_share(config: BackupRestoreConfig, *,
                     now: float | None = None) -> list[tuple[float, Path, int | None]]:
    """``(last write, path, bytes)`` for each file :func:`list_recent_backup_files_on_share` takes.

    The size rides along because the listing states it and the space check needs it: a second walk
    of the share to ``stat`` each file is a second selection, and the two can disagree.
    """
    from dbabrain.backup_restore import share

    cutoff_ts, end_ts = _copy_window_timestamps(config, now=now)
    password = resolve_password_ref(config.prod_smb_password_env) if config.prod_smb_password_env else ""
    root = str(config.prod_backup_share).replace("/", "\\").rstrip("\\")
    patterns = [pattern.lower() for pattern in config.copy_file_patterns]
    # One listing per mapped database folder, as the Linux node's copy does - never the whole
    # share, whose other databases this entry does not restore (mapped_database_folders).
    folders = mapped_database_folders(config)
    candidates: list[chain_rule.Candidate] = []
    for listed, database in ([(f"{root}\\{name}", name) for name in folders] if folders else [(root, "")]):
        for item in share.list_files(listed, username=config.prod_smb_username or "", password=password):
            name = str(item.get("name") or "").lower()
            modified = item.get("modified_epoch")
            if not any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns) or modified is None:
                continue
            parts = PurePosixPath(str(item["path"]).replace("\\", "/")).parts
            size = item.get("size_bytes")
            candidates.append(chain_rule.Candidate(
                item=(float(modified), Path(listed + "\\" + str(item["path"])),
                      int(size) if size is not None else None),
                database=database or (parts[-3] if len(parts) >= 3 else ""),
                kind=chain_rule.kind_from_folder(parts[-2] if len(parts) >= 2 else ""),
                timestamp=backup_time_from_name(str(item.get("name") or "")) or float(modified)))
    chosen = _chain_or_window(
        config, candidates,
        in_window=lambda item: (cutoff_ts is None or item[0] >= cutoff_ts) and (end_ts is None or item[0] <= end_ts))
    return sorted(chosen, key=lambda item: (item[0], str(item[1]).lower()))


def copy_recent_backup_files_on_share(
    config: BackupRestoreConfig,
    *,
    now: float | None = None,
) -> tuple[CopyBackupFileResult, ...]:
    selected_files = list_recent_backup_files_on_share(config, now=now)
    return tuple(
        copy_backup_file(
            source_file,
            source_root=config.prod_backup_share,
            target_root=config.vm_import_unc,
        )
        for source_file in selected_files
    )


def target_file_for_source(source_file: Path, *, source_root: Path, target_root: Path) -> Path:
    return target_root / source_file.relative_to(source_root)


def copy_backup_file_with_logging(
    source_file: Path,
    *,
    source_root: Path,
    target_root: Path,
    source_id: str,
    restore_id: str = "",
    logger: logging.Logger | None,
    force: bool = False,
) -> CopyBackupFileResult:
    target_file = target_file_for_source(source_file, source_root=source_root, target_root=target_root)
    source_size = source_file.stat().st_size
    _rid = f"restore_id={restore_id} " if restore_id else ""
    if not force and target_file.exists() and target_file.stat().st_size == source_size:
        result = CopyBackupFileResult(
            source_file=source_file,
            target_file=target_file,
            status="SKIPPED_EXISTS",
            bytes=source_size,
        )
        _log_progress(
            logger,
            (
                f"{_rid}copy-backup source_id={source_id} file_copy_skip "
                f"file={source_file} target={target_file} reason=already_exists_or_same_size"
            ),
        )
        return result

    _log_progress(
        logger,
        (
            f"{_rid}copy-backup source_id={source_id} file_copy_start "
            f"file={source_file} target={target_file} size_bytes={source_size}"
        ),
    )
    started = time.monotonic()
    try:
        result = copy_backup_file(source_file, source_root=source_root, target_root=target_root)
    except Exception as exc:
        _log_progress(
            logger,
            (
                f"{_rid}copy-backup source_id={source_id} file_copy_failed "
                f"file={source_file} target={target_file} error={_format_log_value(exc)}"
            ),
        )
        return CopyBackupFileResult(
            source_file=source_file,
            target_file=target_file,
            status="FAILED",
            bytes=source_size,
        )
    duration_seconds = time.monotonic() - started
    _log_progress(
        logger,
        (
            f"{_rid}copy-backup source_id={source_id} file_copy_done "
            f"file={source_file} target={target_file} size_bytes={result.bytes} "
            f"duration_seconds={duration_seconds:.3f}"
        ),
    )
    return result


def open_ssh_connection(config: BackupRestoreConfig) -> RemoteHost:
    """The Linux restore target, reached through ``common.cli`` - ``run-cmd``, ``push-file``.

    Until 0.24.0 this handed out a raw paramiko client from ``common.remote_exec``, which made this
    app one that imports ``common`` (rules R03). The password is resolved here, as the session
    used to - the environment first, then the secret store - and travels in each request on stdin.
    Nothing is open between calls, so closing it (or leaving the ``with``) costs nothing.
    """
    from dbabrain.transport import common_cli

    if not config.is_linux:
        raise errors.Refused(
            f"Target context mismatch: restore_id={config.restore_id} target_host={config.vm_credential_target} "
            "target_os_type=windows cannot execute remote_exec_type=ssh."
        )
    if config.remote_command_timeout_seconds < 1:
        # It bounds opening the session; 0 fell back to 30 s written in the code (1.518: no fallback).
        raise errors.Refused(f"restore_id={config.restore_id}: target.remote_command_timeout_seconds must be "
                             f"1 or more - it bounds opening the SSH session; got "
                             f"{config.remote_command_timeout_seconds}.")
    password = resolve_password_ref(config.vm_password_env) if config.vm_password_env else ""
    if config.vm_password_env and not password:
        raise errors.NotConfigured(f"password not found for vm_password_env={config.vm_password_env}")
    return RemoteHost(
        host=config.vm_credential_target, username=config.vm_username, password=password,
        auth_type="password" if config.vm_password_env else "key",
        connect_timeout_seconds=config.remote_command_timeout_seconds,
        call=common_cli.run_allowing_failure)


def _prepare_linux_base_import_dir(remote: RemoteHost, config: BackupRestoreConfig) -> None:
    """Ensure the Linux import base dir exists and is traversable+writable by the SSH user."""
    linux_import = str(config.vm_import_unc).replace("\\", "/")
    username = config.vm_username
    # Fast path: plain mkdir (works if parent chain is already writable by this user)
    if remote.run(f"mkdir -p {shlex.quote(linux_import)}").ok:
        return
    # Need root. Also fix ancestor dirs that might block traverse (e.g. /var/opt/mssql/backup owned
    # by mssql). One line under `sudo`, the login's password on stdin (run-cmd's own).
    ancestors = []
    current = PurePosixPath("/")
    for part in PurePosixPath(linux_import).parts[1:]:  # skip root '/'
        current = current / part
        ancestors.append(str(current))
    # chmod o+x on every ancestor except the leaf (which we chown to tuser)
    ancestor_dirs = ancestors[:-1]
    chmod_part = ""
    if ancestor_dirs:
        chmod_part = "chmod o+x " + " ".join(shlex.quote(d) for d in ancestor_dirs) + " && "
    cmd = (
        f"mkdir -p {shlex.quote(linux_import)} && "
        f"{chmod_part}"
        f"chown {shlex.quote(username)} {shlex.quote(linux_import)}"
    )
    result = remote.run(cmd, sudo=True)
    if not result.ok:
        raise errors.OperationFailed(
            f"Could not prepare Linux import directory {linux_import}: "
            f"{result.stderr.strip() or result.stdout.strip()}"
        )


def _copy_backup_files_via_sftp(
    config: BackupRestoreConfig,
    selected_files: list[Path],
    *,
    logger: logging.Logger | None,
    force: bool = False,
    source_root: Path | None = None,
    gate: "_Gate | None" = None,
) -> tuple[CopyBackupFileResult, ...]:
    # source_root is the base the selected files are relative to. On Windows it is
    # the UNC share; on Linux it is the local smbclient staging dir.
    root = source_root or config.prod_backup_share
    linux_import = PurePosixPath(str(config.vm_import_unc).replace("\\", "/"))
    results: list[CopyBackupFileResult] = []
    _rid = f"restore_id={config.restore_id} " if config.restore_id else ""

    if gate is not None:
        return _copy_gated_via_sftp(config, selected_files, root=root, linux_import=linux_import,
                                    gate=gate, logger=logger, from_share=source_root is not None)

    with open_ssh_connection(config) as remote:
        _prepare_linux_base_import_dir(remote, config)
        for source_file in selected_files:
            relative_parts = source_file.relative_to(root).parts
            target_posix = str(linux_import.joinpath(*relative_parts))
            source_size = source_file.stat().st_size
            # Inspect the FINAL destination (not just the temp/staging dir) so an
            # already-imported backup of the same size is never re-transferred, and a
            # changed one is replaced atomically rather than overwritten in place.
            existing_size: int | None = None
            try:
                existing_size = remote.stat(target_posix).st_size
            except FileNotFoundError:
                existing_size = None
            except OSError:
                existing_size = None
            if not force and existing_size is not None and existing_size == source_size:
                results.append(CopyBackupFileResult(
                    source_file=source_file,
                    target_file=Path(target_posix),
                    status="SKIPPED_EXISTS",
                    bytes=source_size,
                ))
                _log_progress(
                    logger,
                    (
                        f"{_rid}copy-backup source_id={config.source_id} copy_skip_existing "
                        f"file={source_file} target={target_posix} size_bytes={source_size} "
                        f"reason=destination_same_size"
                    ),
                )
                continue
            is_replace = existing_size is not None
            if is_replace:
                _log_progress(
                    logger,
                    (
                        f"{_rid}copy-backup source_id={config.source_id} copy_replace_size_mismatch "
                        f"file={source_file} target={target_posix} source_bytes={source_size} "
                        f"destination_bytes={existing_size} action=copy_then_atomic_move"
                    ),
                )
            _log_progress(
                logger,
                (
                    f"{_rid}copy-backup source_id={config.source_id} copy_start "
                    f"file={source_file} target={target_posix} size_bytes={source_size} "
                    f"mode={'replace' if is_replace else 'new'}"
                ),
            )
            parent = str(PurePosixPath(target_posix).parent)
            remote.mkdirs(parent)
            started = time.monotonic()
            try:
                src_mtime = source_file.stat().st_mtime
                if is_replace:
                    # Stage to a temp name in the destination dir, then atomically
                    # move over the old file so a valid backup is never left partial.
                    staged_posix = f"{target_posix}.dbabrain_partial"
                    remote.put(source_file, staged_posix)
                    try:
                        remote.set_mtime(staged_posix, src_mtime)
                    except OSError:
                        pass
                    remote.rename(staged_posix, target_posix)
                    status = "REPLACED"
                else:
                    remote.put(source_file, target_posix)
                    # Preserve the source mtime so the restore's log-chain filter
                    # (which compares log vs full backup file times) works on Linux.
                    try:
                        remote.set_mtime(target_posix, src_mtime)
                    except OSError:
                        pass
                    status = "COPIED"
                duration_seconds = time.monotonic() - started
                results.append(CopyBackupFileResult(
                    source_file=source_file,
                    target_file=Path(target_posix),
                    status=status,
                    bytes=source_size,
                ))
                _log_progress(
                    logger,
                    (
                        f"{_rid}copy-backup source_id={config.source_id} copy_done "
                        f"file={source_file} target={target_posix} size_bytes={source_size} "
                        f"status={status} duration_seconds={duration_seconds:.3f}"
                    ),
                )
            except Exception as exc:
                results.append(CopyBackupFileResult(
                    source_file=source_file,
                    target_file=Path(target_posix),
                    status="FAILED",
                    bytes=source_size,
                ))
                _log_progress(
                    logger,
                    f"{_rid}copy-backup source_id={config.source_id} copy_failed file={source_file} error={_format_log_value(exc)}",
                )
    return tuple(results)


def _copy_gated_via_sftp(
    config: BackupRestoreConfig,
    selected_files: list[Path],
    *,
    root: Path,
    linux_import: PurePosixPath,
    gate: _Gate,
    logger: logging.Logger | None,
    from_share: bool,
) -> tuple[CopyBackupFileResult, ...]:
    """Every selected file through the checksum gate (0.34.0): source hashed as this node holds it,
    the target hashed on the target before and after, copied again over itself up to
    ``copy_max_retry``. Always to a temporary name, then renamed: a valid copy is never overwritten
    in place, and a copy cut off midway is never under the real name."""
    _rid = f"restore_id={config.restore_id} " if config.restore_id else ""
    files = []
    for source_file in selected_files:
        relative = "/".join(source_file.relative_to(root).parts)
        target_posix = str(linux_import.joinpath(*source_file.relative_to(root).parts))
        display = (f"{config.prod_backup_share}\\{relative.replace('/', chr(92))}" if from_share
                   else str(source_file))
        files.append((source_file, relative, target_posix, display))

    with open_ssh_connection(config) as remote:
        _prepare_linux_base_import_dir(remote, config)

        def put(local: Path, target_posix: str) -> int:
            remote.mkdirs(str(PurePosixPath(target_posix).parent))
            staged = f"{target_posix}.dbabrain_partial"
            remote.put(local, staged)
            try:
                # The source's time travels with it: the restore's log-chain filter compares them.
                remote.set_mtime(staged, local.stat().st_mtime)
            except OSError:
                pass
            remote.rename(staged, target_posix)
            return local.stat().st_size

        outcomes = gate.copy(files, put, hash_targets=gate.hash_targets(remote), copy_engine="sftp")

    return _gated_results(config, files, outcomes, logger=logger)


def _copy_gated_locally(
    config: BackupRestoreConfig,
    selected_files: list[Path],
    *,
    gate: _Gate,
    engine: str,
    logger: logging.Logger | None,
    force: bool = False,
) -> tuple[CopyBackupFileResult, ...]:
    """A Windows node's copy, share to share or path to path, through the same gate (0.34.0, 1.213b).

    Until 1.213b this copied by size alone, like the Linux paths before 1.213: a target file at the
    source's size was skipped unread. Now a same-size file is skipped only when its hash IS what its
    backup recorded (``confirm``); everything else is hashed on both sides as this node reads them and
    copied again over itself up to ``copy_max_retry``. Every copy goes to a temporary name and is
    renamed, so a copy cut off midway never sits under the real name for the restore to pick up.
    """
    _rid = f"restore_id={config.restore_id} " if config.restore_id else ""
    root, target_root = config.prod_backup_share, config.vm_import_unc
    files = []
    for source_file in selected_files:
        target_file = target_file_for_source(source_file, source_root=root, target_root=target_root)
        relative = "/".join(source_file.relative_to(root).parts)
        files.append((source_file, relative, str(target_file), str(source_file)))

    candidates = []
    # --force skips no file on the catalog's word; the gate still leaves a target already equal alone.
    for source_file, relative, target, _display in ([] if force else files):
        try:
            if Path(target).is_file() and Path(target).stat().st_size == source_file.stat().st_size:
                candidates.append((relative, target))
        except OSError:
            continue
    proven = gate.confirm(candidates, hash_targets=gate.hash_local) if candidates else set()
    for relative, target in candidates:
        if relative in proven:
            _log_progress(logger, (
                f"{_rid}copy-backup source_id={config.source_id} copy_skip_existing file={relative} "
                f"target={target} reason=target_matches_the_backup_checksum"))

    def put(local: Path, target: str) -> int:
        target_file = Path(target)
        target_file.parent.mkdir(parents=True, exist_ok=True)
        staged = target_file.with_name(target_file.name + ".dbabrain_partial")
        shutil.copy2(local, staged)
        os.replace(staged, target_file)
        return target_file.stat().st_size

    to_copy = [item for item in files if item[1] not in proven]
    outcomes = gate.copy(to_copy, put, hash_targets=gate.hash_local, copy_engine=engine) if to_copy else []
    skipped = tuple(CopyBackupFileResult(source_file=source_file, target_file=Path(target), status="SKIPPED_EXISTS",
                                         bytes=source_file.stat().st_size)
                    for source_file, relative, target, _display in files if relative in proven)
    return skipped + _gated_results(config, to_copy, outcomes, logger=logger)


def _gated_results(config: BackupRestoreConfig, files: list, outcomes: list, *,
                   logger: logging.Logger | None) -> tuple[CopyBackupFileResult, ...]:
    """The gate's verdicts as the copy's statuses: anything not proven is ``FAILED``, which stops the
    workflow before ``RESTORE``."""
    _rid = f"restore_id={config.restore_id} " if config.restore_id else ""
    results: list[CopyBackupFileResult] = []
    for (source_file, _relative, target_posix, _display), outcome in zip(files, outcomes):
        status = {"match": "SKIPPED_EXISTS", "copied": "COPIED", "recopied": "REPLACED"}.get(outcome.verdict, "FAILED")
        try:
            size = source_file.stat().st_size
        except OSError:
            # A share file gone since it was listed: the gate said source_missing, the copy says FAILED.
            size = 0
        results.append(CopyBackupFileResult(source_file=source_file, target_file=Path(target_posix),
                                            status=status, bytes=size))
        _log_progress(logger, (
            f"{_rid}copy-backup source_id={config.source_id} copy_verified file={source_file} "
            f"target={target_posix} verdict={outcome.verdict} attempts={len(outcome.attempts)} "
            f"sha256={(outcome.checksum_source_before_copy or '')[:16]}"
            + (f" reason={_format_log_value(outcome.reason)}" if outcome.reason else "")))
    return tuple(results)


def _format_log_value(value: object) -> str:
    return str(value).replace("\r", " ").replace("\n", " ").replace("|", "/")




def _running_on_linux() -> bool:
    return os.name != "nt"


def _is_unc_share(path: Path) -> bool:
    text = str(path)
    return text.startswith("\\\\") or text.startswith("//")


def _parse_unc_share(unc: Path) -> tuple[str, str, str]:
    """Split \\\\host\\share\\sub\\dir into (host, share, subpath_posix)."""
    parts = [segment for segment in str(unc).replace("\\", "/").split("/") if segment]
    if len(parts) < 2:
        raise errors.InvalidConfig(f"Invalid SMB share path: {unc}")
    return parts[0], parts[1], "/".join(parts[2:])


# Timeout for an smbclient bulk download (staging recent backups). Generous because
# a full-instance recurse can be many GB; bounded so a hung smbclient still fails.
# (The short remote_command_timeout is for quick SSH commands, not this transfer.)
_SMB_DOWNLOAD_TIMEOUT_SECONDS = 3600
# Quick directory listing (size validation), not a bulk transfer.
_SMB_LIST_TIMEOUT_SECONDS = 600
# Targeted re-fetch attempts for a backup that downloaded short (partial/in-progress).
_SMB_MAX_DOWNLOAD_ATTEMPTS = 3



@dataclasses.dataclass(frozen=True)
class _RemoteBackup:
    relative_path: str
    size_bytes: int
    backup_timestamp: float | None
    modified_epoch: float | None = None


def _share_login(config: BackupRestoreConfig) -> tuple[str, str]:
    """The source share's login, the password resolved here - ``common`` reads no configuration."""
    password = resolve_password_ref(config.prod_smb_password_env) if config.prod_smb_password_env else ""
    return config.prod_smb_username or "", password


def _list_remote_backups(config: BackupRestoreConfig, host: str, share_name: str,
                         remote_dir: str) -> list[_RemoteBackup]:
    """Every ``.bak`` / ``.trn`` under ``remote_dir`` on the share, relative to it (``smb-list``)."""
    from dbabrain.backup_restore import share

    username, password = _share_login(config)
    unc = _unc_of(host, share_name, remote_dir)
    try:
        files = share.list_files(unc, username=username, password=password, recurse=True,
                                 suffixes=(".bak", ".trn"), timeout_seconds=_SMB_LIST_TIMEOUT_SECONDS)
    except share.ShareError as exc:
        raise errors.OperationFailed(f"smbclient list failed for //{host}/{share_name}/{remote_dir}: {exc}") from exc
    return [_RemoteBackup(relative_path=str(item["path"]), size_bytes=int(item["size_bytes"]),
                          backup_timestamp=_backup_time_from_name(str(item["name"])),
                          modified_epoch=(float(item["modified_epoch"])
                                          if item.get("modified_epoch") is not None else None))
            for item in files]


def _get_remote_backup(config: BackupRestoreConfig, host: str, share_name: str, remote_path: str,
                       local_target: Path) -> None:
    """One backup from the share to ``local_target`` (``smb-get``); its size is checked by the caller."""
    from dbabrain.backup_restore import share

    username, password = _share_login(config)
    share.get_file(_unc_of(host, share_name), remote_path, local_target, username=username,
                   password=password, timeout_seconds=_SMB_DOWNLOAD_TIMEOUT_SECONDS)


def _unc_of(host: str, share_name: str, subpath: str = "") -> str:
    """``\\\\host\\share[\\subpath]`` - how a share is named to ``smb-list`` / ``smb-get``."""
    return "\\\\" + host + "\\" + share_name + ("\\" + subpath if subpath else "")


def _remote_backup_matches_window(
    backup: _RemoteBackup,
    *,
    cutoff: float | None,
    end_ts: float | None,
    require_timestamp: bool,
) -> tuple[bool, str]:
    if backup.backup_timestamp is None:
        return (False, "missing_backup_timestamp") if require_timestamp else (True, "no_timestamp_available")
    if cutoff is not None and backup.backup_timestamp < cutoff:
        return False, "before_copy_window"
    if end_ts is not None and backup.backup_timestamp > end_ts:
        return False, "after_copy_window"
    return True, "selected"


def _selected_remote_backups(
    backups: list[_RemoteBackup],
    *,
    cutoff: float | None,
    end_ts: float | None,
    patterns: tuple[str, ...],
) -> tuple[list[_RemoteBackup], list[tuple[_RemoteBackup, str]]]:
    selected: list[_RemoteBackup] = []
    skipped: list[tuple[_RemoteBackup, str]] = []
    require_timestamp = cutoff is not None or end_ts is not None
    for backup in sorted(backups, key=lambda item: (item.backup_timestamp or 0.0, item.relative_path.lower())):
        path = PurePosixPath(backup.relative_path.replace("\\", "/"))
        if not any(path.match(pattern) for pattern in patterns):
            skipped.append((backup, "pattern_mismatch"))
            continue
        matched, reason = _remote_backup_matches_window(
            backup,
            cutoff=cutoff,
            end_ts=end_ts,
            require_timestamp=require_timestamp,
        )
        if matched:
            selected.append(backup)
        else:
            skipped.append((backup, reason))
    return selected, skipped


def _chain_remote_backups(
    config: BackupRestoreConfig,
    backups: list[_RemoteBackup],
    *,
    database: str,
    cutoff: float | None,
    end_ts: float | None,
    patterns: tuple[str, ...],
    report=None,
) -> tuple[list[_RemoteBackup], list[tuple[_RemoteBackup, str]]]:
    """The smbclient copy's selection: the restore chain, else the window (:func:`_chain_or_window`)."""
    matching = [b for b in backups
                if any(PurePosixPath(b.relative_path.replace("\\", "/")).match(p) for p in patterns)]
    skipped = [(b, "pattern_mismatch") for b in backups if b not in matching]
    candidates = []
    for backup in matching:
        parts = PurePosixPath(backup.relative_path.replace("\\", "/")).parts
        stamp = backup.backup_timestamp if backup.backup_timestamp is not None else backup.modified_epoch
        candidates.append(chain_rule.Candidate(
            item=backup, database=database or (parts[-3] if len(parts) >= 3 else ""),
            kind=chain_rule.kind_from_folder(parts[-2] if len(parts) >= 2 else ""),
            timestamp=float(stamp) if stamp is not None else 0.0))

    def in_window(backup: _RemoteBackup) -> bool:
        matched, _reason = _remote_backup_matches_window(
            backup, cutoff=cutoff, end_ts=end_ts, require_timestamp=cutoff is not None or end_ts is not None)
        return matched

    chosen = _chain_or_window(config, candidates, in_window=in_window, report=report)
    chosen_ids = {id(b) for b in chosen}
    skipped.extend((b, "not_in_restore_chain") for b in matching if id(b) not in chosen_ids)
    return sorted(chosen, key=lambda b: (b.backup_timestamp or b.modified_epoch or 0.0,
                                         b.relative_path.lower())), skipped


def _backup_time_from_name(name: str) -> float | None:
    """Parse the backup time encoded in a file name (..._YYYYMMDD_HHMMSS[Z].bak/.trn)."""
    return backup_time_from_name(name)


def _format_copy_window(config: BackupRestoreConfig) -> str:
    start_ts, end_ts = _copy_window_timestamps(config)
    start = dt.datetime.fromtimestamp(start_ts, tz=dt.timezone.utc).isoformat() if start_ts is not None else "unbounded"
    end = dt.datetime.fromtimestamp(end_ts, tz=dt.timezone.utc).isoformat() if end_ts is not None else "unbounded"
    return f"window_start_utc={start} window_end_utc={end}"


def _remote_destination_sizes(config: BackupRestoreConfig, *, logger: logging.Logger | None) -> dict[str, int]:
    """Return ``{relative_posix_path_lower: size_bytes}`` for files already present in the
    final import destination (``config.vm_import_unc``) on the Linux target, fetched once
    via a single SSH ``find``. Relative paths are POSIX and relative to ``vm_import_unc``,
    matching the staging/sftp layout, so the smbclient staging step can decide — BEFORE
    transferring anything — whether a backup is already imported. Returns ``{}`` when the
    destination does not exist yet or the listing fails (callers then fall back to copying)."""
    dest_root = str(config.vm_import_unc).replace("\\", "/").rstrip("/")
    sizes: dict[str, int] = {}
    try:
        with open_ssh_connection(config) as ssh:
            answer = ssh.run(
                f'find {shlex.quote(dest_root)} -type f -printf "%s %p\\n" 2>/dev/null || true'
            )
            lines = answer.stdout.splitlines()
    except Exception as exc:  # noqa: BLE001 - missing destination must not abort the copy.
        _log_progress(
            logger,
            f"copy-backup source_id={config.source_id} destination_scan_skipped reason={_format_log_value(exc)}",
        )
        return {}
    prefix = dest_root + "/"
    for line in lines:
        parts = line.split(" ", 1)
        if len(parts) < 2:
            continue
        try:
            size = int(parts[0])
        except ValueError:
            continue
        path = parts[1].strip()
        rel = path[len(prefix):] if path.startswith(prefix) else path
        sizes[rel.replace("\\", "/").lower()] = size
    return sizes


def _smbclient_selection(config: BackupRestoreConfig, *, logger: logging.Logger | None = None,
                         announce: bool = True):
    """Per mapped database, what a Linux node's copy takes from the share: ``(database or None,
    folder on the share, the backups selected)``.

    The listing and the chain rule in one place, for the copy and for the space check that counts
    the same files before it (``announce=False``: the check lists, the copy is what reports).
    """
    host, share, subpath = _parse_unc_share(config.prod_backup_share)
    cutoff, end_ts = _copy_window_timestamps(config)
    _rid = f"restore_id={config.restore_id} " if config.restore_id else ""
    base = subpath.replace("/", "\\") if subpath else ""
    db_names = [mapping.source_database for mapping in config.databases] if config.databases else [None]

    def say(message: str) -> None:
        if announce:
            _log_progress(logger, f"{_rid}copy-backup source_id={config.source_id} {message}")

    for db in db_names:
        remote_dir = f"{base}\\{db}" if (base and db) else (db or base)
        say(f"smbclient_list_start remote={remote_dir or '/'} "
            f"timeout_seconds={_SMB_LIST_TIMEOUT_SECONDS} {_format_copy_window(config)}")
        remote_backups = _list_remote_backups(config, host, share, remote_dir)
        selected, skipped = _chain_remote_backups(
            config,
            remote_backups,
            database=db or "",
            cutoff=cutoff,
            end_ts=end_ts,
            patterns=config.copy_file_patterns,
            report=lambda line: say(f"restore_chain {line}"),
        )
        say(f"smbclient_list_done remote={remote_dir or '/'} scanned_files={len(remote_backups)} "
            f"selected_files={len(selected)} skipped_files={len(skipped)}")
        for backup, reason in skipped:
            say(f"smbclient_skip file={backup.relative_path} reason={reason}")
        yield db, remote_dir, selected


def selected_backup_sizes(config: BackupRestoreConfig, *, now: float | None = None) -> dict[str, int]:
    """``{path under the staging root: bytes}`` for every file this copy selects.

    Read **the way the copy's own engine reads the source** (:func:`copy_engine`), so the number
    the space check judges is the number the copy moves. A source that cannot be read raises - it
    is never an empty selection: "nothing to copy" and "could not look" are different answers, and
    the second read as the first is a check that passes on a disk it never measured.
    """
    engine = copy_engine(config)
    if engine == ENGINE_SMBCLIENT:
        sizes: dict[str, int] = {}
        for db, _remote_dir, selected in _smbclient_selection(config, announce=False):
            for backup in selected:
                relative = backup.relative_path.replace("\\", "/")
                sizes[f"{db}/{relative}" if db else relative] = int(backup.size_bytes)
        return sizes
    # A Windows node reads a share with the login the copy stores first; without it a share never
    # opened in this session is not a folder, and the copy that follows would open it.
    if not _running_on_linux():
        store_share_logins(copy_share_login_requests(config))
    root = Path(config.prod_backup_share)
    if engine == ENGINE_SHARE:
        sizes = {}
        for _modified, path, size in _select_on_share(config, now=now):
            if size is None:
                raise OSError(f"the share listing states no size for {path}")
            sizes[_staging_key(path, root)] = size
        return sizes
    if not root.is_dir():
        raise OSError(f"{root} cannot be read from this node")
    return {_staging_key(path, root): path.stat().st_size
            for path in list_recent_backup_files(config, now=now)}


def _staging_key(path: Path, root: Path) -> str:
    """A selected file's path under the staging root, as the copy lays it out there."""
    try:
        relative = path.relative_to(root)
    except ValueError:
        relative = Path(path.name)
    return relative.as_posix()


def _smbclient_download_selected_to_staging(
    config: BackupRestoreConfig,
    *,
    logger: logging.Logger | None,
    force: bool = False,
    confirm=None,
) -> tuple[Path, list[CopyBackupFileResult], int]:
    """List first, filter remote backups, then download only selected files one by one.

    ``confirm`` (0.34.0): with the checksum gate on, a file the target holds at the source's size is
    only a candidate - ``confirm(candidates)`` answers which of them are proven against the catalog,
    and only those are skipped; every other one is downloaded and goes through the gate. Without it,
    the size alone decides, as before.

    Files that already exist in the FINAL destination (``vm_import_unc`` on the target)
    with a matching size are skipped at the source — never downloaded from SMB — so a
    re-run only transfers missing or changed backups. Returns
    ``(staging_dir, pre_skipped_results, total_selected)`` where ``pre_skipped_results``
    are the destination-existing files (status ``SKIPPED_EXISTS``) and ``total_selected``
    is the count of files matching the copy window (skipped or not)."""
    host, share, _subpath = _parse_unc_share(config.prod_backup_share)
    staging = Path(tempfile.mkdtemp(prefix=f"dbabrain_smb_{config.source_id or 'src'}_"))
    _rid = f"restore_id={config.restore_id} " if config.restore_id else ""
    total_selected = 0
    pre_skipped: list[CopyBackupFileResult] = []
    dest_sizes = {} if force else _remote_destination_sizes(config, logger=logger)
    linux_import = str(config.vm_import_unc).replace("\\", "/").rstrip("/")
    try:
        selections = list(_smbclient_selection(config, logger=logger))
        same_size: list[tuple[str, str]] = []
        for db, _remote_dir, selected in selections:
            for backup in selected:
                rel_backup = backup.relative_path.replace("\\", "/")
                dest_rel = f"{db}/{rel_backup}" if db else rel_backup
                if not force and dest_sizes.get(dest_rel.lower()) == backup.size_bytes:
                    same_size.append((dest_rel, f"{linux_import}/{dest_rel}"))
        if confirm is not None:
            skippable = confirm(same_size) if same_size else set()
            skip_reason = "verified_on_target"
        else:
            skippable = {dest_rel for dest_rel, _ in same_size}
            skip_reason = "destination_same_size"
        for db, remote_dir, selected in selections:
            local_dir = (staging / db) if db else staging
            local_dir.mkdir(parents=True, exist_ok=True)
            total_selected += len(selected)
            for index, backup in enumerate(selected, start=1):
                remote_path = f"{remote_dir}\\{backup.relative_path}" if remote_dir else backup.relative_path
                local_target = local_dir / Path(backup.relative_path.replace("\\", "/"))
                # Destination-relative path (POSIX) mirrors the sftp target layout:
                # <db>/<relative> when databases are configured, else just <relative>.
                rel_backup = backup.relative_path.replace("\\", "/")
                dest_rel = f"{db}/{rel_backup}" if db else rel_backup
                dest_target = f"{linux_import}/{dest_rel}"
                existing_dest = dest_sizes.get(dest_rel.lower())
                if dest_rel in skippable:
                    pre_skipped.append(CopyBackupFileResult(
                        source_file=Path(dest_target),
                        target_file=Path(dest_target),
                        status="SKIPPED_EXISTS",
                        bytes=backup.size_bytes,
                    ))
                    _log_progress(
                        logger,
                        (
                            f"{_rid}copy-backup source_id={config.source_id} copy_skip_existing "
                            f"file={backup.relative_path} target={dest_target} size_bytes={backup.size_bytes} "
                            f"reason={skip_reason} sequence={index} total={len(selected)}"
                        ),
                    )
                    continue
                if not force and existing_dest is not None:
                    _log_progress(
                        logger,
                        (
                            f"{_rid}copy-backup source_id={config.source_id} "
                            + ("copy_replace_not_proven " if existing_dest == backup.size_bytes
                               else "copy_replace_size_mismatch ")
                            + f"file={backup.relative_path} target={dest_target} source_bytes={backup.size_bytes} "
                            f"destination_bytes={existing_dest} action=download_then_atomic_move"
                        ),
                    )
                _log_progress(
                    logger,
                    (
                        f"{_rid}copy-backup source_id={config.source_id} smbclient_download_start "
                        f"file={backup.relative_path} remote={remote_path} local={local_target} "
                        f"size_bytes={backup.size_bytes} sequence={index} total={len(selected)} "
                        f"timeout_seconds={_SMB_DOWNLOAD_TIMEOUT_SECONDS}"
                    ),
                )
                started = time.monotonic()
                try:
                    _get_remote_backup(config, host, share, remote_path, local_target)
                except Exception as exc:
                    raise errors.OperationFailed(f"smbclient download failed file={backup.relative_path}: {exc}") from exc
                actual_size = local_target.stat().st_size if local_target.exists() else -1
                if actual_size != backup.size_bytes:
                    local_target.unlink(missing_ok=True)
                    raise errors.OperationFailed(
                        f"smbclient download size mismatch file={backup.relative_path} "
                        f"expected_bytes={backup.size_bytes} actual_bytes={actual_size}"
                    )
                if backup.backup_timestamp is not None:
                    os.utime(local_target, (backup.backup_timestamp, backup.backup_timestamp))
                _log_progress(
                    logger,
                    (
                        f"{_rid}copy-backup source_id={config.source_id} smbclient_download_done "
                        f"file={backup.relative_path} local={local_target} size_bytes={actual_size} "
                        f"duration_seconds={time.monotonic() - started:.3f}"
                    ),
                )
    except Exception:
        # A failed staging leaves nothing behind: it used to leave the staging folder AND the
        # login file, which now lives and dies inside common.cli smb-list / smb-get.
        shutil.rmtree(staging, ignore_errors=True)
        raise
    if total_selected == 0:
        raise errors.OperationFailed(
            f"smbclient source scan selected no files from //{host}/{share} "
            f"{_format_copy_window(config)} patterns={','.join(config.copy_file_patterns)}"
            + newest_backup_hint(config)
        )
    _log_progress(
        logger,
        (
            f"{_rid}copy-backup source_id={config.source_id} smbclient_stage_summary "
            f"selected={total_selected} skipped_existing={len(pre_skipped)} "
            f"to_transfer={total_selected - len(pre_skipped)}"
        ),
    )
    return staging, pre_skipped, total_selected


def run_copy_backup(
    config: BackupRestoreConfig | None = None,
    *,
    logger: logging.Logger | None = None,
    force: bool = False,
    catalog=None,
) -> CopyBackupResult:
    """Copy an entry's chain to its target. On the Linux paths every file goes through the
    checksum gate (0.34.0, ``_Gate``); ``catalog`` records it, and without one the gate still decides."""
    restore_config = config or load_restore_config()
    _validate_unc_source(restore_config.prod_backup_share)
    if not restore_config.is_linux:
        _validate_unc_source(restore_config.vm_import_unc)
    started = time.monotonic()
    found_count = 0
    file_results_list: list[CopyBackupFileResult] = []
    failed_before_copy = 0
    gate: _Gate | None = None
    gate_summary: dict | None = None
    _rid = f"restore_id={restore_config.restore_id} " if restore_config.restore_id else ""
    try:
        _log_progress(
            logger,
            (
                f"{_rid}copy-backup source_id={restore_config.source_id} start "
                f"source={restore_config.prod_backup_share} target={restore_config.vm_import_unc} "
                f"hours={restore_config.copy_recent_hours} patterns={','.join(restore_config.copy_file_patterns)} "
                f"platform={restore_config.vm_platform} force={force} {_format_copy_window(restore_config)}"
            ),
        )
        _log_progress(
            logger,
            (
                f"{_rid}copy-backup source_id={restore_config.source_id} scan_filter "
                f"hours={restore_config.copy_recent_hours} patterns={','.join(restore_config.copy_file_patterns)} "
                f"{_format_copy_window(restore_config)}"
            ),
        )
        credential_requests = copy_share_login_requests(restore_config)
        _log_progress(logger, f"{_rid}copy-backup source_id={restore_config.source_id} smb_credential_commands={len(credential_requests)}")
        # A stored login is Windows-only. On Linux every smb-list / smb-get carries the login
        # itself (smbclient), and the target copy goes over SSH, so there is nothing to store.
        if not _running_on_linux():
            store_share_logins(credential_requests)

        engine = copy_engine(restore_config)
        _log_progress(logger, f"{_rid}copy-backup source_id={restore_config.source_id} scanning engine={engine}")
        # Every engine, since 1.213b. Refuses an entry with no integrity block (R50): the gate never
        # assumes copy_max_retry.
        gate = _Gate(restore_config, catalog, logger=logger)

        if engine == ENGINE_SMBCLIENT:
            # dbabrain runs on Linux and cannot read the Windows UNC share directly:
            # list/filter/download files locally via smbclient, then sftp them to the target.
            # Files already present in the final destination are skipped at the source and
            # never downloaded; pre_skipped carries them into the summary.
            staging, pre_skipped, total_selected = _smbclient_download_selected_to_staging(
                restore_config, logger=logger, force=force,
                confirm=lambda candidates: gate.confirm(
                    candidates, hash_targets=gate.hash_targets(open_ssh_connection(restore_config))),
            )
            try:
                # Staged is exactly what was selected. A second window filter here dropped the LOG
                # that carries a point in time - it is written after the moment (0.26.0 §1.74).
                selected_files = _scan_backup_files(
                    source_dir=staging,
                    patterns=restore_config.copy_file_patterns,
                    cutoff=None,
                    end_ts=None,
                )
                found_count = total_selected
                reason = " reason=no_matching_files" if found_count == 0 else ""
                _log_progress(
                    logger,
                    (
                        f"{_rid}copy-backup source_id={restore_config.source_id} scan_completed "
                        f"found_files={found_count} skipped_existing={len(pre_skipped)} "
                        f"staged_files={len(selected_files)}{reason}"
                    ),
                )
                file_results_list = list(pre_skipped)
                file_results_list.extend(_copy_backup_files_via_sftp(
                    restore_config, selected_files, logger=logger, force=force, source_root=staging,
                    gate=gate,
                ))
            finally:
                shutil.rmtree(staging, ignore_errors=True)
        elif engine == ENGINE_SFTP:
            selected_files = list_recent_backup_files(
                restore_config, report=lambda line: _log_progress(
                    logger, f"{_rid}copy-backup source_id={restore_config.source_id} restore_chain {line}"))
            found_count = len(selected_files)
            reason = " reason=no_matching_files" if found_count == 0 else ""
            _log_progress(logger, f"{_rid}copy-backup source_id={restore_config.source_id} scan_completed found_files={found_count}{reason}")
            file_results_list = list(_copy_backup_files_via_sftp(restore_config, selected_files, logger=logger,
                                                                 force=force, gate=gate))
        else:
            selected_files = (
                list_recent_backup_files_on_share(restore_config)
                if engine == ENGINE_SHARE
                else list_recent_backup_files(restore_config)
            )
            found_count = len(selected_files)
            reason = " reason=no_matching_files" if found_count == 0 else ""
            _log_progress(logger, f"{_rid}copy-backup source_id={restore_config.source_id} scan_completed found_files={found_count}{reason}")
            file_results_list = list(_copy_gated_locally(restore_config, selected_files, gate=gate,
                                                         engine=engine, logger=logger, force=force))

        file_results = tuple(file_results_list)
        _write_copy_log(restore_config, file_results)
        if gate is not None:
            gate_summary = gate.finish()
            _log_progress(logger, (
                f"{_rid}copy-backup source_id={restore_config.source_id} checksum_gate "
                f"files={gate_summary['files']} proven={gate_summary['proven']} "
                f"verdicts={gate_summary['verdicts']} restore_run_id={gate_summary['restore_run_id']}"))
    except Exception as exc:
        failed_before_copy = 1
        if gate is not None and gate.catalog is not None and gate.restore_run_id is not None:
            gate.catalog.set_restore_run(gate.restore_run_id, phase="error",
                                         error_text=f"{type(exc).__name__}: {exc}"[:2000])
        _log_progress(
            logger,
            f"{_rid}copy-backup source_id={restore_config.source_id} exit_early reason={_format_log_value(exc)}",
        )
        raise
    finally:
        duration_seconds = time.monotonic() - started
        copied_count = sum(1 for item in file_results_list if item.status == "COPIED")
        replaced_count = sum(1 for item in file_results_list if item.status == "REPLACED")
        skipped_existing_count = sum(1 for item in file_results_list if item.status == "SKIPPED_EXISTS")
        failed_count = failed_before_copy + sum(1 for item in file_results_list if item.status == "FAILED")
        _log_progress(
            logger,
            (
                f"{_rid}copy-backup source_id={restore_config.source_id} completed "
                f"found_count={found_count} copied_count={copied_count} "
                f"skipped_existing_count={skipped_existing_count} replaced_count={replaced_count} "
                f"failed_count={failed_count} duration_seconds={duration_seconds:.3f}"
            ),
        )
    file_results = tuple(file_results_list)
    failed_count = sum(1 for item in file_results if item.status == "FAILED")
    return CopyBackupResult(
        returncode=1 if failed_count else 0,
        source_backup_dir=restore_config.prod_backup_share,
        local_import_dir=restore_config.vm_import_unc,
        files_considered=found_count,
        copied=sum(1 for item in file_results if item.status in ("COPIED", "REPLACED")),
        skipped=sum(1 for item in file_results if item.status == "SKIPPED_EXISTS"),
        file_results=file_results,
        failed=failed_count,
        restore_run_id=gate.restore_run_id if gate is not None else None,
        integrity=gate_summary,
        replaced=sum(1 for item in file_results if item.status == "REPLACED"),
    )


def _write_copy_log(config: BackupRestoreConfig, file_results: tuple[CopyBackupFileResult, ...]) -> None:
    if not config.robocopy_log_path or config.is_linux:
        return
    config.robocopy_log_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f"copy_recent_hours={config.copy_recent_hours}",
        f"copy_file_patterns={','.join(config.copy_file_patterns)}",
    ]
    lines.extend(f"{item.status}|{item.bytes}|{item.source_file}|{item.target_file}" for item in file_results)
    with config.robocopy_log_path.open("a", encoding="utf-8") as file:
        file.write("\n".join(lines))
        file.write("\n")




def _validate_unc_source(source: object) -> None:
    text = str(source)
    if not text.startswith("\\\\"):
        raise ValueError(
            "source_backup_dir must be a UNC SMB path like \\\\server\\SQLBK. "
            "Mapped drives such as Z: are not safe for scheduled automation."
        )
