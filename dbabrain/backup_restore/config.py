from __future__ import annotations

import dataclasses
import functools
import ipaddress
import json
import socket
from dataclasses import dataclass, field
import datetime as dt
from pathlib import Path, PureWindowsPath
from dbabrain.lib.paths import DEFAULT_DATA_DIR
from collections.abc import Callable
from typing import Any

from dbabrain.lib.notify import (
    NOTIFY_RULE_NAMES,
    NotifyConfig,
    NotifyConfigError,
    NotifyRule,
    parse_notify_config,
)
from dbabrain.lib import (
    cleanup_retention, errors, field_names, restore_space, sqlserver_certificate, stated_facts,
)
from dbabrain.lib import integrity as restore_integrity
from dbabrain.lib.restore import stated as restore_stated
from dbabrain.lib.restore.stated import RESTORE_PARSER_DEFAULTS  # noqa: F401 - re-exported: the parser reads it here
from dbabrain.lib import drill_tiers
from dbabrain.lib import consistency_check
from dbabrain.lib import offload as offload_rules
from dbabrain.lib.time_window import TimeWindow, parse_time_window_config
from dbabrain.lib.config import DEFAULT_CONFIG_PATH


DEFAULT_RESTORE_CONFIG_PATH = DEFAULT_DATA_DIR / "restore_config.json"

# Which of the two kinds a restore entry is - script-driven, or share-driven - is one rule, in
# ``lib`` since 0.38.0: the assistant's runbook (lib.backup_runbook) tells a person which command
# restores an entry, and a second copy of the rule would name the command that refuses it. The
# names stay importable from here: the loaders, the registrar and the tests name them.
from dbabrain.lib.restore.kind import SCRIPT_RESTORE_DB_TYPES, is_script_restore  # noqa: E402,F401 - re-exported


# backup_restore notifies by default: an entry with no ``notify`` object behaves exactly as
# it did before the object existed. The shape itself is dbabrain.lib.notify's.
# How long a restore keeps the backup files it staged on the TARGET. This is the target's own
# retention, unrelated to the source's: the source decides how far back it can recover from, the
# target only needs enough to run its next restore, and a staging directory that only ever grows
# eventually fills the disk it restores onto.
#
# 8 days by default because the full backup is weekly: the newest full is therefore never more
# than 7 days old, so an 8-day cutoff always keeps that full and every incremental chained to it.
# Over-deleting is self-correcting rather than destructive - the transfer compares against the
# source and re-copies anything missing - but a restore in between would fail, so the margin is
# deliberate rather than tight.
DEFAULT_CLEANUP_RETENTION = cleanup_retention.DEFAULT_SECONDS


def parse_cleanup_retention(entry: dict, *, context: str) -> int:
    """``cleanup_retention`` for a restore entry, in seconds.

    Kept under its old name so every caller here does not have to move at once; the field it reads
    is now the shared one. See :mod:`dbabrain.lib.cleanup_retention` for why there is one spelling
    and one unit.
    """
    return cleanup_retention.parse(entry, context=context)


BACKUP_RESTORE_NOTIFY_DEFAULTS = NotifyConfig(
    logging_on_run=NotifyRule(enabled=True),
    alert_on_error=NotifyRule(enabled=True),
)


def parse_backup_restore_notify(entry: dict[str, Any], *, context: str) -> NotifyConfig:
    """The ``notify`` object of one backup job or restore entry - its own rules, never another
    record's (1.518). ``BACKUP_RESTORE_NOTIFY_DEFAULTS`` stands only for a rule part the record
    leaves out, and such a record is refused in its run (R50)."""
    try:
        return parse_notify_config(entry, context=context, defaults=BACKUP_RESTORE_NOTIFY_DEFAULTS)
    except NotifyConfigError as exc:
        raise ValueError(str(exc)) from exc


def merge_notify_configs(blocks: list[NotifyConfig]) -> NotifyConfig:
    """The notify object for an event covering several entries at once (a multi-entry workflow).

    One entry's block must not decide for the others, so a rule is only switched off when
    **every** entry switches it off — otherwise an entry that expected the message would lose
    it because a different entry happened to be quiet. The destination follows the first
    entry that still wants the message.
    """
    if not blocks:
        return BACKUP_RESTORE_NOTIFY_DEFAULTS
    if len(blocks) == 1:
        return blocks[0]
    merged: dict[str, NotifyRule] = {}
    for name in NOTIFY_RULE_NAMES:
        rules = [getattr(block, name) for block in blocks]
        enabled = [rule for rule in rules if rule.enabled]
        merged[name] = enabled[0] if enabled else rules[0]
    return NotifyConfig(**merged)

# RESTORE_PARSER_DEFAULTS - what a share-driven entry reads where its file states nothing - is
# lib.restore.stated's since 0.39.0 (1.366): each value that decides the run is what an entry that
# left it out had been running on, and that entry is refused inside its run until it states it.


@dataclass(frozen=True)
class DatabaseRestoreMapping:
    source_database: str
    target_database: str = ""


#: The name dbabrain's own SQL Server backup job gives its encryption certificate - the one value,
#: kept in ``lib`` so the backup script's default, both restores and ``restore-key`` cannot drift.
DEFAULT_BACKUP_CERT_NAME = sqlserver_certificate.DEFAULT_NAME


@dataclass(frozen=True)
class BackupCertificateSource:
    """Where an SMB restore finds the certificate dbabrain's OWN backups were encrypted with.

    The backup job exports it beside the backups, as ``<share>/_cert/<name>.cer`` + ``.pvk``, and
    until 0.24.1 an SMB entry could take a certificate only from a Vault URL - so a share of
    dbabrain's own backups could not be restored anywhere the certificate was not already
    (2026-09-27, a production server into a lab VM). ``source_dir`` is the same folder as the SOURCE host sees
    it, read over that host's login when the share refuses the pair: a pair exported by a version
    before 0.24.1 is readable by the SQL Server service account only.
    """

    name: str
    password_ref: str
    source_dir: str = ""


@dataclass(frozen=True)
class BackupRestoreConfig:
    prod_backup_share: Path
    vm_import_unc: Path
    vm_import_local: Path
    vm_log_unc: Path
    vm_log_local: Path
    prod_smb_credential_target: str
    prod_smb_username: str
    prod_smb_password_env: str
    vm_credential_target: str
    vm_username: str
    vm_password_env: str
    restore_sql_instance_on_vm: str
    restore_sql_username: str = ""
    restore_sql_password_env: str = ""
    sql_login_timeout_seconds: int = 60
    sql_query_timeout_seconds: int = 0
    remote_command_timeout_seconds: int = 60
    restore_command_timeout_seconds: int = 0
    # How long one hashing of a Linux target's copies may take (1.518 phase 4) - stated on the entry.
    hash_timeout_seconds: int = restore_integrity.HASH_TIMEOUT_SECONDS
    source_id: str = ""
    target_id: str = ""
    restore_id: str = ""
    vm_platform: str = "windows"
    restore_data_dir_on_vm: Path = Path(r"D:\MSSQL\DATA")
    copy_file_patterns: tuple[str, ...] = ("*.bak", "*.trn")
    copy_recent_hours: int = 24
    # What the copy - and so the space check, which counts the same list - takes from the source:
    # `chain`, the backups the restore will apply (the default since 0.26.0), or `window`, every
    # file of `copy_recent_hours`, which is what every restore copied before. See COPY_SELECTIONS.
    copy_selection: str = "chain"
    # Seconds of staged backup kept on the target after a restore (0 = no age gate; see
    # parse_cleanup_retention).
    cleanup_retention: int = DEFAULT_CLEANUP_RETENTION
    # Does the incoming copy fit, with room to spare? Defaults to on at x2 - a check that has to
    # be switched on protects only the entries somebody remembered. See lib/restore_space.py for
    # the run that made it non-optional.
    space_check: restore_space.SpaceCheck = dataclasses.field(
        default_factory=restore_space.SpaceCheck)
    # How each staged file is proven before it is used - `copy_max_retry` among it (0.34.0).
    # ``None`` when the entry states none: the copy gate refuses that rather than assume 3 (R50);
    # upgrade-config and restore-add write it into every entry.
    integrity: restore_integrity.RestoreIntegrity | None = None
    # What the entry does (0.34.0, 1.216): `restore`, or `copy_only` - copy from server_id to the
    # target, held to the gate, and stop. ``None`` when unstated: the scheduler refuses it (R50).
    action: str | None = None
    # Where the restore reads its backups (0.34.0): `server` - the source's own folder, as always -
    # or `repository` - the verified copies an offload made. ``None`` when unstated (R50).
    restore_from: str | None = None
    full_backup_subdir: str = "FULL"
    sqlcmd_path: str = "sqlcmd"
    robocopy_path: str = "robocopy"
    source_database_name: str = ""
    restore_database_name: str = ""
    restore_data_file_on_vm: Path | None = None
    restore_log_file_on_vm: Path | None = None
    databases: tuple[DatabaseRestoreMapping, ...] = ()
    certificate_api_url: str = ""
    certificate_api_token_ref: str = ""
    certificate_api_verify_tls: bool = True
    certificate_api_ca_file: str = ""
    backup_certificate: BackupCertificateSource | None = None
    # The container the target's SQL Server runs in: sqlcmd runs inside it (`docker exec`), for a
    # host with no sqlcmd of its own - a lab VM with only Docker on it has none.
    sql_container: str = ""
    execution_mode: str = "sync"
    active: bool = True
    # `DBCC CHECKDB` on every restored database, after recovery. On unless the entry says
    # `checkdb: false` - the check is what proves the restored data is consistent, and turning it
    # off by default would silently weaken every drill on upgrade (the operator, 2026-09-24).
    checkdb: bool = True
    # How long that check may run and on how many connections (0.37.0, lib.consistency_check).
    checkdb_timeout_seconds: int = consistency_check.DEFAULT_TIMEOUT_SECONDS
    checkdb_jobs: int = consistency_check.DEFAULT_JOBS
    # The drill's tier - daily, weekly, monthly, or None (1.248, lib.drill_tiers).
    tier: str | None = None
    # A full restore over a database that is ONLINE on the target is refused unless the entry says
    # so (owner decision G2.10): REPLACE overwrites it, users and all. A drill that runs again over
    # its own last restore states `overwrite_existing: true`.
    overwrite_existing: bool = False
    # A target the inventory calls production is refused unless this says so (1.223) - and so is one
    # it does not list or lists with no environment (D-39.6).
    allow_production_target: bool = False
    # The fields that decide what a run does and that this entry - with the section above it - left
    # to a default (0.39.0, 1.366, lib.restore.stated.SHARE_RESTORE_FIELDS). Loaded, and refused
    # inside the entry's own run.
    unstated: tuple[str, ...] = ()
    # Every database whose FULL is on the share, each under its backup's own name - stated, never
    # implied by an empty `database_mappings` (0.27.0 1.101): the entry says either which databases
    # or this. The check after the restore then opens each one the run restored.
    restore_all_databases: bool = False
    # Opt-in: also replay the source instance's server-level metadata around this restore. The
    # same block, the same parser and the same two phases the script path uses - see
    # dbabrain.backup_restore.server_metadata. Absent means this entry behaves exactly as it did
    # before the capability existed.
    server_metadata: Any = None
    # Scheduling, mirroring a backup job: the workflow command runs the restore entries that are
    # due instead of every active one, and records each run so the next due check can read it.
    time_window: TimeWindow = field(default_factory=TimeWindow)
    # Per-entry notify object (dbabrain.lib.notify): logging_on_run + alert_on_error.
    notify: NotifyConfig = field(default_factory=lambda: BACKUP_RESTORE_NOTIFY_DEFAULTS)
    copy_window_start_utc: dt.datetime | None = None
    copy_window_end_utc: dt.datetime | None = None

    @property
    def is_linux(self) -> bool:
        return self.vm_platform.lower() == "linux"

    @property
    def vm_copy_log_unc(self) -> Path:
        # A UNC path names a Windows share, so it is joined the way Windows joins. Built with the
        # local separator it becomes `\\VM_IP\E$\LOGS/copy_sqlbk.log` on the Ubuntu worker that
        # actually runs this — and it is then passed to `robocopy /LOG:`, which is stricter about
        # its arguments than the filesystem API is about its paths.
        return Path(str(PureWindowsPath(self.vm_log_unc) / "copy_sqlbk.log"))

    @property
    def full_backup_dir(self) -> Path:
        if self.source_database_name:
            return self.vm_import_unc / self.source_database_name / self.full_backup_subdir
        return self.vm_import_unc / self.full_backup_subdir

    @property
    def source_backup_dir(self) -> Path:
        return self.prod_backup_share

    @property
    def local_import_dir(self) -> Path:
        return self.vm_import_unc

    @property
    def robocopy_log_path(self) -> Path:
        return self.vm_copy_log_unc

    @property
    def source_database(self) -> str:
        return self.source_database_name

    @property
    def restore_database(self) -> str:
        return self.restore_database_name

    @property
    def data_file(self) -> Path:
        if self.restore_data_file_on_vm:
            return self.restore_data_file_on_vm
        return self.restore_data_dir_on_vm

    @property
    def log_file(self) -> Path:
        if self.restore_log_file_on_vm:
            return self.restore_log_file_on_vm
        return self.restore_data_dir_on_vm

    @property
    def sql_instance(self) -> str:
        return self.restore_sql_instance_on_vm


def load_restore_configs(config_path: str | Path | None = None) -> list[BackupRestoreConfig]:
    values = _load_default_restore_values()
    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    # The flat single-source form's fields as written, for what it states (lib.restore.stated):
    # `values` has the parser's table under them.
    written: dict[str, Any] = {}
    if path.exists():
        with path.open("r", encoding="utf-8-sig") as file:
            raw = json.load(file)
        section = raw.get("backup_restore") if isinstance(raw, dict) else None
        if section is None and _looks_like_restore_config(raw):
            section = raw
        if section is None:
            section = {}
        if isinstance(section, list):
            return _parse_entries(section, merge=lambda item: {
                **values, **{key: value for key, value in item.items() if value is not None}})
        if not isinstance(section, dict):
            raise ValueError("backup_restore config must be a JSON object or array.")
        restores = section.get("restores")
        if restores is not None:
            return _parse_restore_items(values=values, section=section)
        sources = section.get("sources")
        if sources is not None:
            return _parse_restore_sources(values=values, section=section)
        values.update({key: value for key, value in section.items() if value is not None})
        written.update(section)

    if values.get("restores") is not None:
        return _parse_restore_items(values=RESTORE_PARSER_DEFAULTS, section=values,
                                    raw_block=_default_restore_section())
    if values.get("sources") is not None:
        return _parse_restore_sources(values=RESTORE_PARSER_DEFAULTS, section=values,
                                      raw_block=_default_restore_section())
    if "prod_backup_share" not in values:
        # Nothing declared a restore anywhere: no `restores`, no `sources`, and no flat
        # single-source block. That is **not configured**, which is a state and not a failure
        # (docs/13_common.md) - so it is an empty list, and the caller says what is missing.
        #
        # It used to fall through to `parse_restore_config(RESTORE_PARSER_DEFAULTS)`, which reads
        # `values["prod_backup_share"]` and raised a bare `KeyError: 'prod_backup_share'`. On a
        # fresh install with the backup/restore command switched on that is what the operator got,
        # every cycle, as the whole of the error text - a key name, naming neither the file that
        # is missing nor the app that wanted it. Reported 2026-09-11 from a node where
        # `data/restore_config.json` had never existed, because `init` does not write one.
        return []
    return [parse_restore_config(values, unstated=restore_stated.unstated(
        {**_default_restore_section(), **written}, kind=restore_stated.SHARE_RESTORE))]


def load_restore_config(config_path: str | Path | None = None) -> BackupRestoreConfig:
    configs = load_restore_configs(config_path)
    if not configs:
        raise ValueError("backup_restore must contain at least one source.")
    return configs[0]


def _unc_host(path_text: str) -> str:
    """Best-effort host from a UNC path ``\\\\host\\share\\...`` (else empty)."""
    text = str(path_text or "").strip().replace("/", "\\")
    if text.startswith("\\\\"):
        rest = text[2:]
        host = rest.split("\\", 1)[0]
        return host.strip().lower()
    return ""


def _instance_host(sql_instance: str) -> str:
    """Host part of a SQL Server instance spec ``host\\instance`` / ``host,port`` (else the whole thing)."""
    text = str(sql_instance or "").strip().lower()
    for sep in ("\\", ",", "/"):
        if sep in text:
            text = text.split(sep, 1)[0]
    return text.strip()


@functools.lru_cache(maxsize=256)
def _addresses(host: str) -> frozenset[str]:
    """Every address ``host`` names, loopback left out; empty when it does not resolve.

    Loopback is left out because it is relative: ``localhost`` in ``restore_sql_instance_on_vm`` is
    the target VM, not the machine running this check, and two loopbacks say nothing about whether
    two hosts are one. An unresolvable name proves nothing either way, so it adds no address and the
    string comparison still applies to it.
    """
    text = str(host or "").strip().strip("[]")
    if not text or text in {".", "(local)"}:
        return frozenset()
    try:
        literal = ipaddress.ip_address(text)
        return frozenset() if literal.is_loopback else frozenset({str(literal)})
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(text, None)
    except (OSError, UnicodeError):
        return frozenset()
    found: set[str] = set()
    for info in infos:
        try:
            address = ipaddress.ip_address(str(info[4][0]).split("%", 1)[0])
        except ValueError:
            continue
        if not address.is_loopback:
            found.add(str(address))
    return frozenset(found)


def _same_machine(first: str, second: str) -> bool:
    r"""One machine under two spellings - a name and its IP, a short name and an FQDN.

    The guard compared strings, so ``\\PRODSQL\...`` against ``10.0.0.5,1433`` passed while both
    were the production server (review 0.25.0, B4.6).
    """
    if not first or not second:
        return False
    return first == second or bool(_addresses(first) & _addresses(second))


class ProductionTargetRefused(errors.Refused, ValueError):
    """A restore aimed at a production instance its entry does not allow (1.223). A ValueError too,
    so a caller that handles an unsafe restore config handles this one the same way."""


def target_environment(target_server_id: str, *, data_dir: Any = None) -> str | None:
    """The inventory's ``environment`` of a restore target: ``""`` when its record states none, and
    ``None`` when the inventory has no record of it (or no target is named).

    Two answers rather than one ``""``, because the refusal says what to do and the two need
    different things done: a label added to a record, or a record registered (D-39.6).
    """
    from dbabrain.lib import data_sources

    wanted = str(target_server_id or "").strip()
    if not wanted:
        return None
    for record in data_sources.load_db_instances(data_dir):
        if str(record.get("server_id") or "").strip() == wanted:
            return str(record.get("environment") or "")
    return None


def assert_target_is_allowed(*, restore_id: str, target_server_id: str, allowed: bool, data_dir: Any = None) -> None:
    """Refuse a restore into a production instance its entry does not allow (1.223), and into a
    target whose environment the inventory does not state - or that it does not list (D-39.6)."""
    why = restore_integrity.production_target_refusal(
        target_environment(target_server_id, data_dir=data_dir), allowed=allowed,
        restore_id=restore_id, target=target_server_id)
    if why:
        raise ProductionTargetRefused(why)


def validate_restore_target_is_not_source(config: BackupRestoreConfig) -> None:
    source_target = config.prod_smb_credential_target.strip().lower()
    vm_target = config.vm_credential_target.strip().lower()
    sql_instance = config.restore_sql_instance_on_vm.strip().lower()
    vm_import_unc = str(config.vm_import_unc).strip().lower()

    if _same_machine(source_target, vm_target):
        raise ValueError(
            f"Unsafe restore config: source credential_target and target credential_target are both {config.vm_credential_target}."
        )
    if source_target and sql_instance and (source_target in sql_instance
                                           or _same_machine(source_target, _instance_host(sql_instance))):
        raise ValueError(
            f"Unsafe restore config: restore SQL instance points at source server {config.prod_smb_credential_target}."
        )
    if not config.is_linux and source_target and (vm_import_unc.startswith(f"\\\\{source_target}\\")
                                                  or _same_machine(source_target, _unc_host(vm_import_unc))):
        raise ValueError(
            f"Unsafe restore config: vm_import_unc points at source server {config.prod_smb_credential_target}."
        )

    # Identity-based checks that still fire when credential_target is unset (e.g. Linux
    # SSH targets that need no cmdkey). These catch a restore_id that was mis-edited to
    # aim back at the source even though the credential_target guard above no-ops.
    source_id = str(config.source_id or "").strip().lower()
    target_id = str(config.target_id or "").strip().lower()
    if source_id and target_id and source_id == target_id:
        raise ValueError(
            f"Unsafe restore config: source_id and target_id are both '{config.source_id}'; "
            "the restore would target its own source."
        )
    share_host = _unc_host(str(config.prod_backup_share))
    restore_host = _instance_host(sql_instance)
    if _same_machine(share_host, restore_host):
        raise ValueError(
            f"Unsafe restore config: the restore SQL instance host '{restore_host}' equals the "
            "backup source share host; the restore would overwrite a database on the source server."
        )


def _merge_source_config(*, values: dict[str, Any], common: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ValueError("backup_restore.sources entries must be objects.")
    merged = {**values, **common, **{key: value for key, value in item.items() if value is not None}}
    for nested_key in ("source", "target"):
        nested_common = _without_empty_values(common.get(nested_key)) if isinstance(common.get(nested_key), dict) else {}
        nested_item = _without_empty_values(item.get(nested_key)) if isinstance(item.get(nested_key), dict) else {}
        if nested_common or nested_item:
            merged[nested_key] = {**nested_common, **nested_item}
    return merged


def _without_empty_values(raw: object) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    return {key: value for key, value in raw.items() if value is not None and str(value).strip() != ""}


def _parse_restore_items(*, values: dict[str, Any], section: dict[str, Any],
                         raw_block: dict[str, Any] | None = None) -> list[BackupRestoreConfig]:
    restores = section.get("restores")
    if not isinstance(restores, list):
        raise ValueError("backup_restore.restores must be an array.")
    # `[]` is a complete answer - "this node restores nothing" - and refusing it was the second
    # half of the same defect: the fix for a *missing* file shipped an empty one, which then failed
    # here instead. Three lines below already return `[]` for a list whose entries are all
    # script-driven, so an empty list was the only shape of "no engine restores" that raised.
    restores = [item for item in restores if not (isinstance(item, dict) and is_script_restore(item))]
    if not restores:
        return []
    restore_ids = [str(item.get("restore_id", "")) for item in restores if isinstance(item, dict)]
    non_empty = [rid for rid in restore_ids if rid]
    dupes = sorted({rid for rid in non_empty if non_empty.count(rid) > 1})
    if dupes:
        raise ValueError(f"Duplicate restore_id values in backup_restore.restores: {dupes}")
    common = {key: value for key, value in section.items() if key not in ("restores", "sources") and value is not None}
    # The facts an entry must state (rules R50) are read from the file as written - its block and
    # the entry - never from `values`, where the parser's own defaults would answer for them.
    block = section if raw_block is None else raw_block
    return _parse_entries(restores, merge=lambda item: _merge_source_config(
        values=values, common=common, item=item),
        gaps=lambda item: stated_facts.restore_gaps(block, item),
        # The entry as written, never the block above it (1.518, one place): a block key the entry
        # does not state is refused in its run - the merge above can then never be what decides.
        stated=lambda item: restore_stated.unstated(item, kind=restore_stated.SHARE_RESTORE))


def _parse_restore_sources(*, values: dict[str, Any], section: dict[str, Any],
                           raw_block: dict[str, Any] | None = None) -> list[BackupRestoreConfig]:
    sources = section.get("sources")
    if not isinstance(sources, list):
        raise ValueError("backup_restore.sources must be an array.")
    common = {key: value for key, value in section.items() if key != "sources" and value is not None}
    block = section if raw_block is None else raw_block
    return _parse_entries(sources, merge=lambda item: _merge_source_config(
        values=values, common=common, item=item),
        # The entry as written, never the block above it (1.518, one place): a block key the entry
        # does not state is refused in its run - the merge above can then never be what decides.
        stated=lambda item: restore_stated.unstated(item, kind=restore_stated.SHARE_RESTORE))


class RestoreConfigs(list):
    """The SMB entries that can run - and, apart, the inactive ones that cannot be read.

    ``unusable`` is ``{restore_id: why}``, the shape of the script-driven loader's
    ``ScriptRestores``, so ``restore_script.unusable_reason`` reads either. That loader stopped
    refusing its whole file over one retired entry in 0.26.0 (review 0.25.0, U2); this one still
    did, and an inactive SMB entry missing a path stopped every SQL Server restore on the node,
    ``list-restores`` and ``restore-add`` with it (0.27.0). An **active** entry that cannot be read
    is still refused outright: it is about to run. An **inactive** one runs nothing.
    """

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.unusable: dict[str, str] = {}


def _parse_entries(items: list[Any], *, merge: Callable[[Any], dict[str, Any]],
                   gaps: Callable[[Any], list[dict[str, str]]] | None = None,
                   stated: Callable[[Any], tuple[str, ...]] | None = None) -> RestoreConfigs:
    """Each entry merged with what it inherits (``merge``) and parsed - see :class:`RestoreConfigs`.

    ``gaps`` names the facts the entry leaves to a default (rules R50): an entry with any is
    refused like one missing a required field - with the file when it is active, kept out with its
    reason when it is not. ``stated`` names the fields that decide its run and that it leaves out
    (lib.restore.stated): read from the entry as written, never from ``merge``'s answer, where the
    parser's own table would state them all; the entry loads, and its run refuses them."""
    configs = RestoreConfigs()
    for item in items:
        merged = merge(item)
        try:
            unstated = gaps(item) if gaps is not None else []
            if unstated:
                raise errors.ConfigError(stated_facts.sentence(unstated))
            configs.append(parse_restore_config(
                merged, unstated=stated(item) if stated is not None and isinstance(item, dict) else None))
        except ValueError as exc:
            restore_id = str(item.get("restore_id") or "").strip()
            if not restore_id or _parse_bool(merged.get("active"), default=True):
                raise
            # Kept out with its reason (RestoreConfigs): a retired entry is how an estate stops a
            # restore, and refusing the file over it stopped the active ones too.
            configs.unusable[restore_id] = (str(exc) if restore_id in str(exc)
                                            else f"{restore_id}: {exc}")
    return configs


def _default_restore_section() -> dict[str, Any]:
    """The node's own restore file's ``backup_restore`` block as written, defaults not merged."""
    if not DEFAULT_RESTORE_CONFIG_PATH.exists():
        return {}
    with DEFAULT_RESTORE_CONFIG_PATH.open("r", encoding="utf-8-sig") as file:
        raw = json.load(file)
    section = raw.get("backup_restore") if isinstance(raw, dict) else None
    if section is None and _looks_like_restore_config(raw):
        section = raw
    return section if isinstance(section, dict) else {}


def _load_default_restore_values() -> dict[str, Any]:
    values = dict(RESTORE_PARSER_DEFAULTS)
    if not DEFAULT_RESTORE_CONFIG_PATH.exists():
        return values
    with DEFAULT_RESTORE_CONFIG_PATH.open("r", encoding="utf-8-sig") as file:
        raw = json.load(file)
    section = raw.get("backup_restore") if isinstance(raw, dict) else None
    if section is None and _looks_like_restore_config(raw):
        section = raw
    if not isinstance(section, dict):
        raise ValueError(f"Default restore config must contain a backup_restore object: {DEFAULT_RESTORE_CONFIG_PATH}")
    values.update({key: value for key, value in section.items() if value is not None})
    return values


def _looks_like_restore_config(raw: object) -> bool:
    return isinstance(raw, dict) and ("restores" in raw or "sources" in raw or "source" in raw or "prod_backup_share" in raw)


#: The fields :func:`parse_restore_config` reads by subscript, and how an operator actually states
#: each one. Both halves matter: the left is what the KeyError used to say and the right is what
#: somebody has to go and type, and they are not the same word for a single field.
#:
#: On 2026-09-11 a fresh install with the backup/restore command switched on failed every cycle
#: with the whole of its error text being ``'prod_backup_share'`` — an internal key name, naming
#: neither the entry it belonged to, nor the file, nor anything present in the config the operator
#: had written. That one was fixed by returning "nothing configured" for a config that declares no
#: restores at all; this is the other half, for an entry that exists and is incomplete. Measured
#: again on 2026-09-14 through `restore-add`: a target missing its import path answered
#: ``'vm_import_unc'``, a key that entry had never mentioned under that name.
REQUIRED_RESTORE_FIELDS: dict[str, str] = {
    "prod_backup_share": "source.backup_share - the share the backups are read from",
    "vm_import_unc": "target.vm_import_unc, or target.vm_import_linux_path on a Linux target - "
                     "where they are staged",
    "vm_import_local": "target.vm_import_local, or target.vm_import_linux_path - the same folder "
                       "as the restoring instance sees it",
    "vm_log_unc": "target.vm_log_unc, or target.vm_import_linux_log_path",
    "vm_log_local": "target.vm_log_local",
    "restore_data_dir_on_vm": "target.restore_data_dir - where the restored data files go",
}


def _restore_all_databases(values: dict[str, Any]) -> bool:
    """``restore_all_databases``, held to what it means (0.27.0 1.101).

    Strictly a boolean: ``"yes"`` read as true would restore every database on a share on a
    spelling. And alone: with ``database_mappings`` the entry says two things about which databases;
    with ``restore_database_name`` every database would be restored under that one name.
    """
    raw = values.get("restore_all_databases")
    label = str(values.get("restore_id") or "?")
    if raw is None:
        return False
    if not isinstance(raw, bool):
        raise ValueError(f"backup_restore.restores[{label}]: restore_all_databases must be true or "
                         f"false, got {raw!r}.")
    if raw and field_names.read(values, "restore_entry", "database_mappings"):
        raise ValueError(f"backup_restore.restores[{label}]: states both database_mappings and "
                         "restore_all_databases - state one: the databases by name, or every one on "
                         "the share.")
    # restore_database_name beside it was refused here; since 1.518 no single-database spelling is read
    # (_refuse_single_database).
    return raw


def _optional_path(value: Any) -> Path | None:
    """A Path, or None for an absent or blank value.

    Written out because the two callers each read their key twice - once in a guard and once by
    subscript - and a subscript in this function has to mean "required" and nothing else, or the
    guard in ``tests/backup_restore/test_backup_restore_on_an_unconfigured_install.py`` cannot tell the two apart.
    """
    text = str(value or "").strip()
    return Path(text) if text else None


def _assert_restore_fields(values: dict[str, Any]) -> None:
    """Name every missing field at once, rather than the first one as a bare ``KeyError``.

    All at once because a restore entry is written by hand and half of these arrive together: a
    parser that stops at the first missing key turns one incomplete entry into six edit-and-rerun
    cycles. See :data:`REQUIRED_RESTORE_FIELDS` for what this cost when it was one key in quotes.
    """
    missing = [name for name in REQUIRED_RESTORE_FIELDS
               if not str(values.get(name) or "").strip()]
    if not missing:
        return
    label = str(values.get("restore_id") or values.get("source_id") or "?")
    detail = "; ".join(f"{name} ({REQUIRED_RESTORE_FIELDS[name]})" for name in missing)
    raise ValueError(
        f"backup_restore.restores[{label}]: missing required field(s): {detail}. "
        "data/restore_config.example.json carries a worked entry for both target platforms.")


#: The single-database spellings an entry once named its one database by (1.518, the operator
#: 2026-12-09: *one spelling*). ``database_mappings`` (or ``restore_all_databases``) names them now; read
#: beside it, one of these was a second answer, and a reader could not tell which the run took. No
#: record on the master or in the example used one when they were refused.
SINGLE_DATABASE_SPELLINGS = ("source_database", "restore_database", "data_file", "log_file",
                             "source_database_name", "restore_database_name", "restore_data_file_on_vm",
                             "restore_log_file_on_vm")


def _refuse_single_database(raw: dict[str, Any]) -> None:
    found = [name for name in SINGLE_DATABASE_SPELLINGS if name in raw]
    found += [f"{block}.{name}" for block in ("source", "target") if isinstance(raw.get(block), dict)
              for name in SINGLE_DATABASE_SPELLINGS if name in raw[block]]
    if found:
        label = str(raw.get("restore_id") or "?")
        raise ValueError(
            f"backup_restore.restores[{label}]: {', '.join(found)} - the single-database spelling is not read "
            "(1.518). State database_mappings [{\"source_database\": ..., \"target_database\": ...}] (or "
            "restore_all_databases), and the files' folder as restore_data_dir_on_vm.")


#: The old spellings of a share-driven restore's ``source`` / ``target`` block (1.518 phase 4; the operator
#: 2026-12-09: *one spelling*), each with the one now read. ``lib.field_names`` keeps the renames
#: ``upgrade-config``'s field-names step writes; ``source.id`` / ``target.id`` (and ``source.server_id``) are
#: the entry's ``server_id`` / ``target_server_id`` since 0.22.0 (its restore-machine-ids step). No record on the
#: master or in the example used one when they were refused.
OLD_BLOCK_SPELLINGS: dict[str, dict[str, str]] = {
    "source": {**field_names.RENAMES["restore_source"], "id": "server_id on the entry",
               "server_id": "server_id on the entry"},
    "target": {**field_names.RENAMES["restore_target"], "id": "target_server_id on the entry"},
}


def _refuse_old_block_spellings(raw: dict[str, Any]) -> None:
    found = [f"{block}.{name} (state {standard})" for block, names in OLD_BLOCK_SPELLINGS.items()
             if isinstance(raw.get(block), dict) for name, standard in names.items() if name in raw[block]]
    if found:
        label = str(raw.get("restore_id") or "?")
        raise ValueError(
            f"backup_restore.restores[{label}]: {', '.join(found)} - an old spelling is not read (1.518); "
            "common.cli upgrade-config writes the one that is.")


def parse_restore_config(raw: dict[str, Any], *, unstated: tuple[str, ...] | None = None) -> BackupRestoreConfig:
    """One share-driven entry. ``unstated`` is what the loader read the entry as leaving out, from
    the file as written; given none, ``raw`` itself is read as the entry as written."""
    _refuse_single_database(raw)
    _refuse_old_block_spellings(raw)
    values = _with_legacy_keys(_with_source_target_pair(raw))
    # Before anything is constructed: six of the fields below are read by subscript, and the first
    # one missing would otherwise be the entire error message.
    _assert_restore_fields(values)
    restore_all = _restore_all_databases(values)
    # Imported here, not at module scope: server_metadata imports common.sqlserver_instance,
    # which imports this module for TOOL_ROOT.
    from dbabrain.backup_restore.server_metadata import parse_server_metadata

    restore_id_for_label = str(values.get("restore_id") or "")
    return BackupRestoreConfig(
        server_metadata=parse_server_metadata(
            values.get("server_metadata"),
            label=f"backup_restore.restores ({restore_id_for_label or '?'})",
            for_restore=True,
            # The engine path is SQL Server by construction - it drives sqlcmd - and unlike a
            # script entry it carries no db_type field to check against.
            db_type="sqlserver",
        ),
        # `server_id` / `target_server_id` name the machines on every restore since 0.22.0 - the
        # script-driven entries always did. `source.id` / `target.id` are refused since 1.518; the flat
        # `source_id` / `target_id` of the sources[] form are still read, and lose to the standard one.
        source_id=str(values.get("server_id") or values.get("source_id") or values["prod_backup_share"]),
        target_id=str(values.get("target_server_id") or values.get("target_id")
                      or values.get("vm_credential_target") or values["vm_import_unc"]),
        restore_id=str(values.get("restore_id") or ""),
        # The ran-on values are the stated table's (1.518) - the entry is refused when it leaves one out.
        vm_platform=str(values.get("vm_platform") or restore_stated.VM_PLATFORM_RAN_ON).lower().strip(),
        prod_backup_share=Path(str(values["prod_backup_share"])),
        vm_import_unc=Path(str(values["vm_import_unc"])),
        vm_import_local=Path(str(values["vm_import_local"])),
        vm_log_unc=Path(str(values["vm_log_unc"])),
        vm_log_local=Path(str(values["vm_log_local"])),
        copy_file_patterns=_parse_patterns(values.get("copy_file_patterns")),
        copy_recent_hours=_parse_int(values.get("copy_recent_hours"), default=24),
        copy_selection=_parse_copy_selection(values.get("copy_selection")),
        cleanup_retention=parse_cleanup_retention(values, context="backup_restore"),
        space_check=restore_space.parse_space_check(values),
        integrity=restore_integrity.parse_restore_integrity(
            values, label=f"backup_restore.restores[{restore_id_for_label or '?'}]"),
        action=restore_integrity.parse_restore_action(
            values, label=f"backup_restore.restores[{restore_id_for_label or '?'}]"),
        restore_from=offload_rules.parse_restore_from(
            values, label=f"backup_restore.restores[{restore_id_for_label or '?'}]"),
        prod_smb_credential_target=str(values.get("prod_smb_credential_target") or ""),
        prod_smb_username=str(values.get("prod_smb_username") or ""),
        prod_smb_password_env=str(values.get("prod_smb_password_env") or ""),
        vm_credential_target=str(values.get("vm_credential_target") or ""),
        vm_username=str(values.get("vm_username") or ""),
        vm_password_env=str(values.get("vm_password_env") or ""),
        restore_sql_instance_on_vm=str(values.get("restore_sql_instance_on_vm")
                                       or RESTORE_PARSER_DEFAULTS["restore_sql_instance_on_vm"]),
        restore_sql_username=str(values.get("restore_sql_username") or values.get("sql_username") or ""),
        restore_sql_password_env=str(values.get("restore_sql_password_env") or values.get("sql_password_env") or ""),
        sql_login_timeout_seconds=_parse_int(values.get("sql_login_timeout_seconds"),
                                             default=RESTORE_PARSER_DEFAULTS["sql_login_timeout_seconds"]),
        sql_query_timeout_seconds=_parse_int(values.get("sql_query_timeout_seconds"),
                                             default=RESTORE_PARSER_DEFAULTS["sql_query_timeout_seconds"]),
        remote_command_timeout_seconds=_parse_int(values.get("remote_command_timeout_seconds"),
                                                  default=RESTORE_PARSER_DEFAULTS["remote_command_timeout_seconds"]),
        restore_command_timeout_seconds=_parse_int(values.get("restore_command_timeout_seconds"),
                                                   default=RESTORE_PARSER_DEFAULTS["restore_command_timeout_seconds"]),
        hash_timeout_seconds=restore_integrity.tuning_value(
            values, "hash_timeout_seconds", ran_on=restore_integrity.HASH_TIMEOUT_SECONDS, low=10, high=86400,
            label=f"backup_restore.restores[{values.get('restore_id') or '?'}]"),
        restore_data_dir_on_vm=Path(str(values["restore_data_dir_on_vm"])),
        full_backup_subdir=str(values.get("full_backup_subdir") or RESTORE_PARSER_DEFAULTS["full_backup_subdir"]),
        sqlcmd_path=str(values.get("sqlcmd_path") or RESTORE_PARSER_DEFAULTS["sqlcmd_path"]),
        robocopy_path=str(values.get("robocopy_path") or RESTORE_PARSER_DEFAULTS["robocopy_path"]),
        source_database_name=str(values.get("source_database_name") or ""),
        restore_database_name=str(values.get("restore_database_name") or ""),
        restore_data_file_on_vm=_optional_path(values.get("restore_data_file_on_vm")),
        restore_log_file_on_vm=_optional_path(values.get("restore_log_file_on_vm")),
        # `database_mappings` since 0.22.0; `databases` is the legacy spelling, still read.
        databases=_parse_database_mappings(
            field_names.read(values, "restore_entry", "database_mappings")),
        certificate_api_url=str(values.get("certificate_api_url") or values.get("api_link_get_cer") or ""),
        certificate_api_token_ref=str(values.get("certificate_api_token_ref") or ""),
        certificate_api_verify_tls=_parse_bool(values.get("certificate_api_verify_tls"), default=True),
        certificate_api_ca_file=str(values.get("certificate_api_ca_file") or "").strip(),
        backup_certificate=_parse_backup_certificate(
            values.get("backup_certificate"), restore_id=restore_id_for_label),
        sql_container=str(values.get("sql_container") or "").strip(),
        execution_mode=_parse_execution_mode(values.get("execution_mode")),
        active=_parse_bool(values.get("active"), default=True),
        checkdb=_parse_bool(values.get("checkdb"), default=True),
        checkdb_timeout_seconds=consistency_check.parse_timeout(
            values.get("checkdb_timeout_seconds"), where=f"restore entry {restore_id_for_label}"),
        checkdb_jobs=consistency_check.parse_jobs(
            values.get("checkdb_jobs"), where=f"restore entry {restore_id_for_label}"),
        tier=drill_tiers.parse_tier(values.get("tier"), where="restore entry tier"),
        overwrite_existing=restore_integrity.stated_overwrite(values.get("overwrite_existing")),
        allow_production_target=values.get("allow_production_target") is True,
        unstated=(restore_stated.unstated(raw, kind=restore_stated.SHARE_RESTORE)
                  if unstated is None else tuple(unstated)),
        restore_all_databases=restore_all,
        time_window=parse_time_window_config(
            values, context=f"backup_restore.restores[{values.get('restore_id') or '?'}]"
        ).time_window,
        notify=parse_backup_restore_notify(
            values, context=f"backup_restore.restores[{values.get('restore_id') or '?'}]"
        ),
    )


def _parse_backup_certificate(raw: Any, *, restore_id: str) -> BackupCertificateSource | None:
    if raw is None or raw == {}:
        return None
    where = f"backup_restore.restores[{restore_id or '?'}].source.backup_certificate"
    if not isinstance(raw, dict):
        raise ValueError(f"{where} must be an object: name, password_ref, source_dir.")
    password_ref = str(raw.get("password_ref") or "").strip()
    if not password_ref:
        raise ValueError(
            f"{where}.password_ref is required: the secret ref of the backup passphrase, which "
            "decrypts the certificate's private key.")
    return BackupCertificateSource(
        name=str(raw.get("name") or DEFAULT_BACKUP_CERT_NAME).strip(),
        password_ref=password_ref,
        source_dir=str(raw.get("source_dir") or "").strip(),
    )


def _with_source_target_pair(raw: dict[str, Any]) -> dict[str, Any]:
    values = dict(raw)
    source = values.pop("source", None) or {}
    target = values.pop("target", None) or {}
    if source:
        if not isinstance(source, dict):
            raise ValueError("backup_restore.sources[].source must be an object.")
        # One spelling each (1.518): an old one is refused before this (_refuse_old_block_spellings).
        source_map = {
            "password_ref": "prod_smb_password_env",
            "backup_share": "prod_backup_share",
            "credential_target": "prod_smb_credential_target",
            "username": "prod_smb_username",
            "certificate_api_url": "certificate_api_url",
            "certificate_api_token_ref": "certificate_api_token_ref",
            "certificate_api_verify_tls": "certificate_api_verify_tls",
            "certificate_api_ca_file": "certificate_api_ca_file",
        }
        for old_key, new_key in source_map.items():
            if old_key in source and _should_apply_nested_value(values, new_key):
                values[new_key] = source[old_key]
        for key, value in source.items():
            if key not in source_map and key not in values:
                values[key] = value
    if target:
        if not isinstance(target, dict):
            raise ValueError("backup_restore.sources[].target must be an object.")
        target_map = {
            "password_ref": "vm_password_env",
            "sql_password_ref": "restore_sql_password_env",
            "vm_import_unc": "vm_import_unc",
            "vm_import_local": "vm_import_local",
            "vm_import_linux_path": "vm_import_linux_path",
            "vm_import_linux_log_path": "vm_import_linux_log_path",
            "vm_log_unc": "vm_log_unc",
            "vm_log_local": "vm_log_local",
            "credential_target": "vm_credential_target",
            "username": "vm_username",
            "sql_instance": "restore_sql_instance_on_vm",
            "sql_username": "restore_sql_username",
            "sql_login_timeout_seconds": "sql_login_timeout_seconds",
            "sql_query_timeout_seconds": "sql_query_timeout_seconds",
            "remote_command_timeout_seconds": "remote_command_timeout_seconds",
            "restore_command_timeout_seconds": "restore_command_timeout_seconds",
            "restore_data_dir": "restore_data_dir_on_vm",
            "vm_platform": "vm_platform",
            # Where sqlcmd is inside `sql_container` (rules R50). Until 0.27.0 it passed through only
            # when the key was not in `values` already - and the parser's default "sqlcmd" always
            # was, so a target that stated it was silently ignored and the path inferred.
            "sqlcmd_path": "sqlcmd_path",
        }
        for old_key, new_key in target_map.items():
            if old_key in target and _should_apply_nested_value(values, new_key):
                values[new_key] = target[old_key]
        for key, value in target.items():
            if key not in target_map and key not in values:
                values[key] = value
    return values


def _should_apply_nested_value(values: dict[str, Any], key: str) -> bool:
    current = values.get(key)
    if current is None or str(current).strip() == "":
        return True
    return key in RESTORE_PARSER_DEFAULTS and current == RESTORE_PARSER_DEFAULTS[key]


def _with_legacy_keys(raw: dict[str, Any]) -> dict[str, Any]:
    values = dict(raw)
    legacy_map = {
        "source_backup_dir": "prod_backup_share",
        "local_import_dir": "vm_import_unc",
        "sql_instance": "restore_sql_instance_on_vm",
        "smb_credential_target": "prod_smb_credential_target",
        "smb_username": "prod_smb_username",
        "smb_password_env": "prod_smb_password_env",
    }
    for old_key, new_key in legacy_map.items():
        if new_key not in values and old_key in values:
            values[new_key] = values[old_key]
    if "vm_import_local" not in values and "local_import_dir" in values:
        values["vm_import_local"] = values["local_import_dir"]

    # Linux path fallbacks: vm_import_linux_path fills vm_import_unc/local when not set.
    linux_import = values.get("vm_import_linux_path")
    if linux_import:
        if not values.get("vm_import_unc"):
            values["vm_import_unc"] = linux_import
        if not values.get("vm_import_local"):
            values["vm_import_local"] = linux_import
    linux_log = values.get("vm_import_linux_log_path") or linux_import
    if linux_log:
        if not values.get("vm_log_unc"):
            values["vm_log_unc"] = linux_log
        if not values.get("vm_log_local"):
            values["vm_log_local"] = linux_log

    if "restore_data_dir_on_vm" not in values:
        values["restore_data_dir_on_vm"] = RESTORE_PARSER_DEFAULTS["restore_data_dir_on_vm"]
    if "vm_log_unc" not in values:
        legacy_log = values.get("robocopy_log_path")
        values["vm_log_unc"] = str(Path(str(legacy_log)).parent) if legacy_log else str(values.get("vm_import_unc", ""))
    if "vm_log_local" not in values:
        values["vm_log_local"] = str(values["vm_log_unc"])
    return values


def _parse_patterns(value: Any) -> tuple[str, ...]:
    if value is None:
        return ("*.bak", "*.trn")
    if isinstance(value, str):
        patterns = [item.strip() for item in value.split(",")]
    elif isinstance(value, list):
        patterns = [str(item).strip() for item in value]
    else:
        raise ValueError("copy_file_patterns must be a list or comma-separated string.")
    result = tuple(pattern for pattern in patterns if pattern)
    if not result:
        raise ValueError("copy_file_patterns must contain at least one file pattern.")
    return result


def _parse_database_mappings(value: Any) -> tuple[DatabaseRestoreMapping, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ValueError("database_mappings must be an array.")
    mappings: list[DatabaseRestoreMapping] = []
    for item in value:
        # One spelling (1.518): {source_database, target_database}. A bare name, or source / name /
        # target / restore_database, was read as the same thing - a second way to say it.
        if not isinstance(item, dict):
            raise ValueError(f"database mapping {item!r} must be an object "
                             '{"source_database": ..., "target_database": ...}.')
        other = sorted(set(item) - {"source_database", "target_database"})
        if other:
            raise ValueError(f"database mapping {item!r} states {', '.join(other)}: it is "
                             '{"source_database": ..., "target_database": ...} and nothing else (1.518).')
        source_database = str(item.get("source_database") or "").strip()
        target_database = str(item.get("target_database") or "").strip()
        if not source_database:
            raise ValueError("database mapping requires source_database.")
        if not target_database:
            raise ValueError(f"database mapping for {source_database} requires target_database.")
        mappings.append(DatabaseRestoreMapping(source_database=source_database, target_database=target_database))
    return tuple(mappings)


def _parse_int(value: Any, *, default: int) -> int:
    if value is None or str(value).strip() == "":
        return default
    return int(value)


#: What a SQL Server restore copies from its source (`copy_selection`).
#: ``chain`` - the backups the restore applies: the newest FULL at or before the moment, its newest
#: DIFF, the LOGs after (dbabrain/lib/sqlserver_backup_chain.py); a database whose chain cannot be
#: settled falls back to its window. ``window`` - every file written in `copy_recent_hours`, as
#: before 0.26.0: for an entry that wants the whole range on the target - every restore point of
#: the window, not only the latest chain - and has the room for it.
COPY_SELECTIONS = ("chain", "window")


def _parse_copy_selection(value: Any) -> str:
    """``chain`` when absent; a value outside COPY_SELECTIONS is refused rather than guessed at -
    a misspelt ``window`` silently copying the chain would be found only when a restore point the
    operator expected on the target is not there."""
    if value is None or str(value).strip() == "":
        return "chain"
    chosen = str(value).strip().lower()
    if chosen not in COPY_SELECTIONS:
        raise ValueError(f"copy_selection must be one of {', '.join(COPY_SELECTIONS)}, got: {value!r}")
    return chosen


def _parse_execution_mode(value: Any) -> str:
    if value is None or str(value).strip() == "":
        return "sync"
    mode = str(value).strip().lower()
    if mode not in ("sync", "unsync"):
        raise ValueError(f"execution_mode must be 'sync' or 'unsync', got: {value!r}")
    return mode


def _parse_bool(value: Any, *, default: bool) -> bool:
    if value is None or str(value).strip() == "":
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}
