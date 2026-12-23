"""What a grader reads of dbabrain's backup catalog, and how it writes it into its metric's rows (2.7.0.39).

A backup metric's SQL reads the server: msdb's history, the paths a backup was written to. Where the copy went
is known only to dbabrain's catalog, which a metric is handed by ``store_reads`` with ``source: backup_catalog``
(``db.backup_catalog.held_backup_reads``). Two graders read that hand-over - the last backup's age
(``graders/backup_last_result.py``) and the file placement (``graders/file_placement.py``) - and one reader reads
the pairs they write, ``lib.backup_policy``. What a held backup is, when its copy counts and the words for it are
here once, so a database cannot be covered on one card and not on the other.

The pairs a graded row carries, beside the collector's own:

* ``evidence=backup_catalog`` - the row's age is the catalog's newest backup, not the server's history;
* ``offload`` - where that backup's copy stands: ``verified``, ``pending``, ``failed``, ``quarantined``,
  ``expired``, or ``not_configured`` when its entry copies nothing off the host, which is not a failure;
* ``kept_on`` - the repository; ``copy_age_minutes`` - the age of the newest backup that is whole there;
* ``waiting_state`` / ``waiting_minutes`` - the oldest backup whose copy is still owed, and its age;
* ``taken_as`` - ``export`` when the backup is a dump (``exp`` / ``expdp``), the only kind dbabrain takes of the database;
* ``catalog_state`` - the catalog could not be read, and why: nothing of the above is known.

Values and rules only (R06 / R07): the graders read their environment and print.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from typing import Any

#: The catalog's level -> the backup type the rows and the policy name.
LEVEL_TYPES = {"full": "FULL", "diff": "DIFF", "log": "LOG"}
#: A catalog backup of a whole PostgreSQL cluster (``db.backup_catalog``): every database of the target.
WHOLE_CLUSTER = "cluster"
#: ``offload`` of a backup whose entry copies nothing off the host: the catalog holds no state for it.
NOT_CONFIGURED = "not_configured"
VERIFIED = "verified"
#: A copy that was tried and is not there to restore from. The next pass tries a failed one again; until it
#: succeeds the backup exists on one machine.
FAILED_STATES = frozenset({"failed", "quarantined"})
#: The file types a catalog backup must have written to count (comma separated, ``collector_env``).
FILE_TYPES_ENV = "CATALOG_FILE_TYPES"
#: The file types of an export, which count for a database dbabrain takes no other kind of backup of.
EXPORT_TYPES_ENV = "CATALOG_EXPORT_TYPES"
#: ``taken_as`` of such a backup, and the key :func:`backups_of` marks it by.
EXPORT = "export"
_AS_EXPORT = "_taken_as_export"


def parse_utc(value: Any) -> datetime | None:
    """A moment as a script (``YYYY-MM-DD HH:MM:SS``) or the catalog (``...Z``) writes it, read as UTC."""
    text = str(value or "").strip()
    if not text or text.upper() in ("NULL", "NONE"):
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00").replace(" ", "T", 1))
    except ValueError:
        return None
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)


def minutes_between(older: datetime | None, newer: datetime) -> int | None:
    """Whole minutes from ``older`` to ``newer``, never below 0; ``None`` when there is no ``older``."""
    return None if older is None else int(max((newer - older).total_seconds(), 0) // 60)


def unread(handover: Mapping[str, Any], environ: Mapping[str, str]) -> str:
    """Why the hand-over says nothing about this server's backups, or ``""`` when it was read.

    An empty catalog (``none``) was read: dbabrain backs nothing of this server up, and that is known.
    """
    if not file_types(environ):
        return f"not_configured: {FILE_TYPES_ENV} is not set: which file types count is not stated"
    state = str(handover.get("state") or "store_error")
    if any("offload_state" not in backup for backup in handover.get("backups") or []):
        # What of a backup reached the repository is half the verdict: a declaration that does not ask for it is not
        # answered with "nothing is copied".
        return ("not_configured: the metric's store_reads.fields does not name offload_state; "
                "upgrade-config (step backup-evidence) writes the shipped declaration")
    if state in ("ok", "none"):
        return ""
    return f"{state}: {handover.get('error') or 'no reason given'}".replace(",", ";")[:300]


def file_types(environ: Mapping[str, str], name: str = FILE_TYPES_ENV) -> set[str]:
    """The file types that count, from the metric's ``collector_env``."""
    return {part.strip().upper() for part in str(environ.get(name) or "").split(",") if part.strip()}


def is_export(backup: Mapping[str, Any]) -> bool:
    """Was this one of :func:`backups_of`'s answered as an export?"""
    return bool(backup.get(_AS_EXPORT))


def backups_of(handover: Mapping[str, Any], environ: Mapping[str, str], *, database: str,
               backup_type: str | None = None) -> list[tuple[dict[str, Any], datetime]]:
    """The handed backups of ``database`` (and of ``backup_type``) that count, newest first, each with its end.

    A database name compares without case: msdb keeps the spelling a backup was taken under, and the catalog the
    entry's. ``cluster`` answers for every database of the target. An export counts when no backup of the database,
    of any type, is of a kind that counts by itself.
    """
    counts, exports = file_types(environ), file_types(environ, EXPORT_TYPES_ENV)
    found: list[tuple[dict[str, Any], datetime]] = []
    dumps: list[tuple[dict[str, Any], datetime]] = []
    for backup in handover.get("backups") or []:
        kind = LEVEL_TYPES.get(str(backup.get("level") or "").lower())
        name = str(backup.get("database_name") or "").strip().lower()
        ended = parse_utc(backup.get("ended_at"))
        wrote = {str(item).upper() for item in backup.get("file_types") or []}
        if kind is None or ended is None or name not in (WHOLE_CLUSTER, database.lower()):
            continue
        if counts & wrote:
            found.append((backup, ended))
        elif exports & wrote:
            dumps.append(({**backup, _AS_EXPORT: True}, ended))
    taken = [pair for pair in found or dumps
             if backup_type is None or LEVEL_TYPES[str(pair[0]["level"]).lower()] == backup_type]
    return sorted(taken, key=lambda pair: pair[1], reverse=True)


def copy_state(backup: Mapping[str, Any]) -> str:
    """``offload`` of one handed backup, in the words a row carries."""
    return str(backup.get("offload_state") or NOT_CONFIGURED).lower()


def owed(backups: Iterable[tuple[dict[str, Any], datetime]]) -> tuple[dict[str, Any], datetime] | None:
    """The backup whose copy is owed the most: one that failed before one still on its way, then the oldest."""
    waiting = [pair for pair in backups if copy_state(pair[0]) not in (VERIFIED, NOT_CONFIGURED, "expired")]
    return min(waiting, key=lambda pair: (copy_state(pair[0]) not in FAILED_STATES, pair[1]), default=None)


def copy_pairs(backups: list[tuple[dict[str, Any], datetime]], *, as_of: datetime) -> dict[str, object]:
    """Where the copies of one database's backups of one type stand, as the pairs of a row (the module's list).

    ``backups`` is :func:`backups_of`'s: the newest, and the oldest still owed a copy when there is one.
    """
    newest, _ended = backups[0]
    waiting = owed(backups)
    verified = parse_utc(newest.get("newest_verified_at"))
    return {
        "offload": copy_state(newest),
        "kept_on": newest.get("offload_server_id"),
        "copy_age_minutes": minutes_between(verified, as_of),
        "waiting_state": copy_state(waiting[0]) if waiting else None,
        "waiting_minutes": minutes_between(waiting[1], as_of) if waiting else None,
    }


def source_pairs(backups: list[tuple[dict[str, Any], datetime]]) -> dict[str, object]:
    """The runs a row was made from, by the names the engine checks (``source_metric`` / ``_ids`` / ``_at``)."""
    return {"source_metric": "backup_catalog",
            "source_ids": "|".join(str(backup["backup_run_id"]) for backup, _ended in backups),
            "source_at": "|".join(ended.strftime("%Y-%m-%dT%H:%M:%SZ") for _backup, ended in backups)}
