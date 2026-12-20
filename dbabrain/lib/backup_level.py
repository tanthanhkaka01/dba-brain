"""What ``full``/``diff``/``log`` is called on each engine.

Pure engine knowledge, split out of ``common/backup/spec.py`` on 2026-08-15. ``backup_restore``
needs it while *deciding* which backup is due — before there is a request to hand over — so it
could not sit behind the CLI. Oracle counts levels (``0``/``1``) and has no separate log backup at
all; PostgreSQL calls a differential ``incr``; SQL Server uses the words. Getting this wrong is
silent: the script runs, and takes the wrong kind of backup.
"""

from __future__ import annotations

from typing import Any

from dbabrain.lib import cleanup_retention, errors, integrity

#: What each engine calls the level, keyed by the word a caller uses. One vocabulary across four
#: engines so a Telegram command or a runbook can say "full" without knowing which engine answers.
#:
#: Oracle and PostgreSQL have no ``log`` here on purpose: their archive/WAL backups are a *separate
#: script* with its own schedule, so asking for one at this level is a mistake worth naming rather
#: than passing an unknown value into a shell script that will interpret it as something else.
class BackupSpecError(errors.ConfigError):
    """The spec cannot be honoured as written."""


BACKUP_LEVEL_BY_ENGINE: dict[str, dict[str, str]] = {
    "oracle": {"full": "0", "diff": "1"},
    "postgresql": {"full": "full", "diff": "incr"},
    "sqlserver": {"full": "full", "diff": "diff", "log": "log"},
    "mysql": {"full": "full", "diff": "incr"},
}


def backup_level_for(db_type: str, backup_type: str) -> str:
    """The engine's own name for ``backup_type``. Raises when that engine has no such level."""
    engine = str(db_type or "").strip().lower()
    wanted = str(backup_type or "").strip().lower()
    levels = BACKUP_LEVEL_BY_ENGINE.get(engine)
    if levels is None:
        raise BackupSpecError(f"No backup levels defined for engine '{db_type}'.")
    if wanted not in levels:
        raise BackupSpecError(
            f"{engine} has no '{wanted}' level (it has: {', '.join(sorted(levels))}). "
            f"For {engine}, log/archive backups are a separate job."
        )
    return levels[wanted]


def level_of_job(db_type: str, env: Any, script: Any) -> str | None:
    """The level a backup job takes - ``full``, ``diff`` or ``log`` - read from what it states today (2.5.0, item
    2.2.0.5, Q10): its ``env.BACKUP_LEVEL`` in its engine's word (:data:`BACKUP_LEVEL_BY_ENGINE` read backwards - an
    Oracle ``1`` is ``diff``), else the files its script writes (``integrity.SCRIPT_FILE_TYPES``) when they are of one
    level (``pg_archive_wal`` writes WAL: ``log``). ``None`` when neither tells - a job ``upgrade-config`` cannot read a
    level from is named, never given one; never the job's name, which is a label."""
    engine = str(db_type or "").strip().lower()
    engine = cleanup_retention.ENGINE_ALIASES.get(engine, engine)
    word = str((env or {}).get("BACKUP_LEVEL") or "").strip().lower() if isinstance(env, dict) else ""
    if word:
        named = [level for level, said in BACKUP_LEVEL_BY_ENGINE.get(engine, {}).items() if said == word]
        return named[0] if len(named) == 1 else None
    stem = integrity.script_stem(script)
    if stem == integrity.SQLSERVER_SCRIPT:
        return None
    levels = {integrity.LEVEL_OF_FILE_TYPE.get(kind) for kind in integrity.SCRIPT_FILE_TYPES.get(stem, ())} - {None}
    return next(iter(levels)) if len(levels) == 1 else None
