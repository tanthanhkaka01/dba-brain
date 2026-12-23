"""A last-backup reading graded against dbabrain's backup catalog (2.2.0, ORD 559).

POSTGRES_BACKUP_LAST_RESULT's script reads the base backups on the server's own disk. Once an offload moved
a FULL to the repository (100.118) and deleted it at its source, the script found none and the store's page
read "no FULL backup on record" over a FULL done on 2026-12-12 and verified on the repository - the Backup
tile went CRITICAL on a server whose backups were whole (2026-12-16). The operator, the same day: the metric
reads the catalog itself, through its ``store_reads`` - never a page or ``lib.backup_policy`` adding evidence
the metric did not write.

A **grader** (catalog ``grader``, R58): the script answers on the host, and this file runs on the node with
its rows in ``DBABRAIN_READING`` (``{"rows": [...]}``) and, in ``DBABRAIN_STORE_READS``, what the
``store_reads`` with ``source: backup_catalog`` declare - this server's backups that ended DONE and are
still held (on the server, or a copy verified on the repository)::

    {"state": "ok" | "none" | "store_error", "as_of": "...Z",
     "backups": [{"backup_run_id", "database_name", "level", "file_types", "ended_at", ...}]}

What counts is a backup of that level and database that wrote a file type of ``CATALOG_FILE_TYPES``
(``collector_env``: a level groups what the policy judges); a catalog ``database_name`` of ``cluster`` is a whole
PostgreSQL cluster and answers every row of the target. An **export** (``CATALOG_EXPORT_TYPES``, 2.7.0.43) counts for a
database dbabrain takes nothing else of: a dump is no base a log can be rolled onto, so beside an RMAN backup it answers
nothing, but where it is the backup its age is the database's - and the row says ``taken_as=export``. Two Oracle 8i
servers exported every night read UNKNOWN on their pages and NO_DATA in the SLA. A catalog that could not be read, or
whose hand-over does not say where the copies stand, is named in every row (``catalog_state``) - never a silent fallback.

**A database dbabrain backs up is judged by the catalog** (2.7.0.39; POSTGRES_BACKUP_LAST_RESULT too since 2.7.0.43),
and any other by the server's own history. msdb knows that a backup was written and not that it left the host; on
2026-12-22 a server whose 1,475 files of three days were all verified on the repository was red. Each type the catalog
holds of a database is answered by its newest run - age in minutes, where its copy stands and the oldest copy still owed
(``lib.catalog_backups``) - including a type the server has no row of. Where the server's history holds a newer one than
dbabrain took, the row says its age (``server_age_minutes``): somebody else backs the database up too, and a database
whose entry was retired is told from one whose entry stopped.

Runs by hand: ``DBABRAIN_READING='{"rows": [...]}' DBABRAIN_STORE_READS='{...}' CATALOG_FILE_TYPES=FULL_BASE,WAL
python backup_last_result.py``.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from typing import Any

from dbabrain.lib import catalog_backups, store_reads
from dbabrain.lib.interval_rates import message_fields

_FINISH_TEXT = "%Y-%m-%d %H:%M:%S"


def _described(row: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    """The database and backup type a row is about, and its message's fields; no database for a row that names none -
    a script that could not read its container says so in one row, and a whole cluster's backup would answer it."""
    fields = message_fields(str(row.get("message") or ""))
    return str(fields.get("database") or "").strip(), str(fields.get("backup_type") or "").upper(), fields


def _by_the_catalog(row: dict[str, Any], held: list, fields: dict[str, Any], as_of: datetime) -> None:
    """``row`` as the catalog answers it: the age of the newest backup dbabrain took and where its copies are."""
    backup, ended = held[0]
    waiting = catalog_backups.owed(held)
    age = catalog_backups.minutes_between(ended, as_of) or 0
    own = store_reads.number(fields.get("age_minutes"))
    row["metric_value"] = str(age // 60)
    row["message"] = store_reads.set_pairs(str(row.get("message") or ""), {
        # The catalog's clock is UTC and the server's history is local: the Z says which this is.
        "backup_finish_date": ended.strftime(_FINISH_TEXT) + "Z",
        "age_minutes": age,
        "backup_set": str(backup.get("backup_id") or backup["backup_run_id"]),
        "evidence": "backup_catalog",
        "taken_as": catalog_backups.EXPORT if catalog_backups.is_export(backup) else None,
        **catalog_backups.copy_pairs(held, as_of=as_of),
        # A run ends after its last database's backup, so msdb's finish of the same backup is a little older.
        "server_age_minutes": int(own) if own is not None and 0 <= own < age else None,
        **catalog_backups.source_pairs([held[0], *([waiting] if waiting and waiting is not held[0] else [])])})


def grade(reading: dict[str, Any], handover: dict[str, Any], environ: dict[str, str]) -> list[dict[str, Any]]:
    """The rows, each FULL / DIFF / LOG answered by the catalog as the module's docstring says."""
    rows = [dict(row) for row in reading.get("rows") or [] if isinstance(row, dict)]
    unread = catalog_backups.unread(handover, environ)
    if unread:
        for row in rows:
            row["message"] = store_reads.set_pair(str(row.get("message") or ""), "catalog_state", unread)
        return rows
    as_of = catalog_backups.parse_utc(handover.get("as_of")) or datetime.now(timezone.utc)
    answered: dict[str, set[str]] = {}
    models: dict[str, str] = {}
    for row in rows:
        database, backup_type, fields = _described(row)
        if not database:
            continue
        models.setdefault(database, str(fields.get("recovery_model") or ""))
        if backup_type not in catalog_backups.LEVEL_TYPES.values():
            continue
        answered.setdefault(database, set()).add(backup_type)
        held = catalog_backups.backups_of(handover, environ, database=database, backup_type=backup_type)
        if held:
            _by_the_catalog(row, held, fields, as_of)
        else:
            # The catalog was read and dbabrain took none: the server's history is the answer, and the row says so.
            row["message"] = store_reads.set_pair(str(row.get("message") or ""), "evidence", "server_history")
    rows.extend(_unseen(models, answered, handover, environ, as_of))
    return rows


def _unseen(models: dict[str, str], answered: dict[str, set[str]], handover: dict[str, Any], environ: dict[str, str],
            as_of: datetime) -> list[dict[str, Any]]:
    """A row for each type dbabrain took of a database the server has no history of it for - its msdb was
    restored or cleaned. A database the server did not name is not added: it is gone, not backed up late."""
    rows = []
    for database, model in models.items():
        for backup_type in catalog_backups.LEVEL_TYPES.values():
            held = catalog_backups.backups_of(handover, environ, database=database, backup_type=backup_type)
            if not held or backup_type in answered.get(database, set()):
                continue
            row = store_reads.row(f"{database} / {backup_type}", "", "hours_since_last_backup", "OK",
                                  f"database={database}, recovery_model={model}, backup_type={backup_type}")
            _by_the_catalog(row, held, {}, as_of)
            rows.append(row)
    return rows


if __name__ == "__main__":
    said, code = store_reads.graded(grade, os.environ)
    print(said, file=sys.stderr if code else sys.stdout)
    sys.exit(code)
