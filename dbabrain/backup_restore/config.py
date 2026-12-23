from __future__ import annotations

from dbabrain.lib.json_io import load_json_file
import functools
import ipaddress
import json
import socket
from pathlib import Path
from dbabrain.lib.paths import DEFAULT_DATA_DIR
from typing import Any

from dbabrain.lib.notify import (
    NotifyConfig,
    NotifyConfigError,
    NotifyRule,
    parse_notify_config,
)
from dbabrain.lib import (
    cleanup_retention, errors,
)
from dbabrain.lib import integrity as restore_integrity
from dbabrain.lib.restore import kind as restore_kind
from dbabrain.lib.restore.stated import RESTORE_PARSER_DEFAULTS  # noqa: F401 - re-exported: the parser reads it here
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


# RESTORE_PARSER_DEFAULTS - what a share-driven entry reads where its file states nothing - is
# lib.restore.stated's since 0.39.0 (1.366): each value that decides the run is what an entry that
# left it out had been running on, and that entry is refused inside its run until it states it.


#: Why an SMB entry no longer runs (2.2, 1.596) - one sentence, in lib.restore.kind.
SMB_RETIRED = restore_kind.SMB_RETIRED


def retired_smb_entries(config_path: str | Path | None = None) -> dict[str, dict[str, Any]]:
    """Each SMB entry of the restore file, ``{restore_id: {"active", "why"}}`` - none runs since 2.2 (1.596)."""
    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    if not path.exists():
        path = DEFAULT_RESTORE_CONFIG_PATH
    if not path.exists():
        return {}
    # Raw (2.2, P4): an SMB entry states no script, so its model leaves it out of every reader - and naming each
    # one, with how to restate it, is this function's whole job.
    raw = load_json_file(path, raw=True)
    section = raw.get("backup_restore") if isinstance(raw, dict) else None
    if section is None and _looks_like_restore_config(raw):
        section = raw
    if isinstance(section, list):
        items: list[Any] = section
    elif isinstance(section, dict):
        items = [*(section.get("restores") or []), *(section.get("sources") or [])]
        flat = any(key in section for key in ("prod_backup_share", "source_backup_dir")) or (
            isinstance(section.get("source"), dict) and "backup_share" in section["source"])
        if not items and flat:
            items = [section]   # the flat single-source form
    else:
        items = []
    found: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(items):
        if not isinstance(item, dict) or is_script_restore(item):
            continue
        restore_id = str(item.get("restore_id") or item.get("source_id") or f"restores[{index}]").strip()
        found[restore_id] = {"active": _parse_bool(item.get("active"), default=True),
                             "why": SMB_RETIRED.format(restore_id=restore_id)}
    return found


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


def _looks_like_restore_config(raw: object) -> bool:
    return isinstance(raw, dict) and ("restores" in raw or "sources" in raw or "source" in raw or "prod_backup_share" in raw)


def _parse_int(value: Any, *, default: int) -> int:
    if value is None or str(value).strip() == "":
        return default
    return int(value)


#: What a SQL Server restore copies from its source (`copy_selection`).
#: ``chain`` - the backups the restore applies, chosen by LSN from the catalog (one choice for the copy
#: and the restore: dbabrain/lib/restore/position_chain.py, 2.7.0.11; the time-based
#: sqlserver_backup_chain.py and its fall back to the window went with the share route in 2.2.0, 1.596). ``window`` - every file written in `copy_recent_hours`, as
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


def _parse_bool(value: Any, *, default: bool) -> bool:
    if value is None or str(value).strip() == "":
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}
