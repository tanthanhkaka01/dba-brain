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

For each row of a FULL / DIFF / LOG, the newest catalog backup of that level and database that wrote a file
type of ``CATALOG_FILE_TYPES`` (``collector_env``: a level groups what the policy judges, and an Oracle
``full`` may be an ``exp`` dump no chain restores from) takes the row's place when the row has no finish or
an older one. The row then says so: its finish and age are the catalog's, ``evidence=backup_catalog``, and
it names the run (``source_metric``, ``source_ids``, ``source_at``). A catalog ``database_name`` of
``cluster`` is a whole PostgreSQL cluster: it answers every row of the target. A row the catalog has nothing
newer for is printed as the script wrote it, and a catalog that could not be read is named in every row
(``catalog_state``) - never a silent fallback.

The script writes its finish in UTC (``date -u``), the catalog keeps UTC: both sides are compared as UTC.

Runs by hand: ``DBABRAIN_READING='{"rows": [...]}' DBABRAIN_STORE_READS='{...}' CATALOG_FILE_TYPES=FULL_BASE
python backup_last_result.py``.
"""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from typing import Any

from dbabrain.lib import store_reads
from dbabrain.lib.interval_rates import message_fields

#: The variable the engine hands the reading over in - ``metrics.collector.GRADER_READING_ENV`` says the same.
from dbabrain.lib.store_reads import GRADER_READING_ENV as READING_ENV  # noqa: E402
#: The file types a catalog backup must have written to count (comma separated, ``collector_env``).
FILE_TYPES_ENV = "CATALOG_FILE_TYPES"
#: The catalog's level -> the backup type the rows and the policy name.
LEVEL_TYPES = {"full": "FULL", "diff": "DIFF", "log": "LOG"}
#: A catalog backup of a whole PostgreSQL cluster (``db.backup_catalog``): every database of the target.
WHOLE_CLUSTER = "cluster"
_FINISH_TEXT = "%Y-%m-%d %H:%M:%S"
_PAIR_RE = r"(,\s*)?\b{name}=[^,]*"


def parse_utc(value: Any) -> datetime | None:
    """A moment as the script (``YYYY-MM-DD HH:MM:SS``) or the catalog (``...Z``) writes it, read as UTC."""
    text = str(value or "").strip()
    if not text or text.upper() in ("NULL", "NONE"):
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00").replace(" ", "T", 1))
    except ValueError:
        return None
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)


def _set_pair(message: str, name: str, value: str) -> str:
    """``message`` with ``name=value`` in place of its own, or added at the end."""
    pattern = re.compile(_PAIR_RE.format(name=re.escape(name)), re.IGNORECASE)
    stripped = pattern.sub("", message).strip().lstrip(",").strip()
    return f"{stripped}, {name}={value}" if stripped else f"{name}={value}"


def newest_held(backups: list[dict[str, Any]], *, database: str, backup_type: str,
                file_types: set[str]) -> tuple[dict[str, Any], datetime] | None:
    """The newest catalog backup that answers a row of ``database`` and ``backup_type``, with its end."""
    best: tuple[dict[str, Any], datetime] | None = None
    for backup in backups:
        if LEVEL_TYPES.get(str(backup.get("level") or "").lower()) != backup_type:
            continue
        name = str(backup.get("database_name") or "").strip().lower()
        if name != WHOLE_CLUSTER and name != database.lower():
            continue
        if not file_types & {str(kind).upper() for kind in backup.get("file_types") or []}:
            continue
        ended = parse_utc(backup.get("ended_at"))
        if ended is not None and (best is None or ended > best[1]):
            best = (backup, ended)
    return best


def grade(reading: dict[str, Any], handover: dict[str, Any], environ: dict[str, str]) -> list[dict[str, Any]]:
    """The rows, each FULL / DIFF / LOG answered by the newest held catalog backup where that is newer."""
    rows = [dict(row) for row in reading.get("rows") or [] if isinstance(row, dict)]
    file_types = {part.strip().upper() for part in str(environ.get(FILE_TYPES_ENV) or "").split(",") if part.strip()}
    state = str(handover.get("state") or "store_error")
    if not file_types:
        state, error = "not_configured", f"{FILE_TYPES_ENV} is not set: which file types count is not stated"
    else:
        error = str(handover.get("error") or "")
    as_of = parse_utc(handover.get("as_of")) or datetime.now(timezone.utc)
    backups = handover.get("backups") if state == "ok" else []
    for row in rows:
        message = str(row.get("message") or "")
        if state in ("store_error", "not_configured"):
            row["message"] = _set_pair(message, "catalog_state", f"{state}: {error}".replace(",", ";")[:300])
            continue
        fields = message_fields(message)
        backup_type = str(fields.get("backup_type") or "").upper()
        database = str(fields.get("database") or str(row.get("metric_item") or "").split(" / ")[0]).strip()
        if backup_type not in LEVEL_TYPES.values() or not database:
            continue
        found = newest_held(backups or [], database=database, backup_type=backup_type, file_types=file_types)
        if found is None:
            continue
        backup, ended = found
        seen = parse_utc(fields.get("backup_finish_date"))
        if seen is not None and seen >= ended:
            continue
        hours = int(max((as_of - ended).total_seconds(), 0) // 3600)
        for name, value in (("backup_finish_date", ended.strftime(_FINISH_TEXT)),
                            ("backup_set", str(backup.get("backup_id") or backup["backup_run_id"])),
                            ("evidence", "backup_catalog"),
                            ("source_metric", "backup_catalog"),
                            ("source_ids", str(backup["backup_run_id"])),
                            ("source_at", ended.strftime("%Y-%m-%dT%H:%M:%SZ"))):
            message = _set_pair(message, name, value)
        row.update(metric_value=str(hours), message=message)
    return rows


def main() -> int:
    raw = os.environ.get(READING_ENV, "")
    try:
        reading = json.loads(raw) if raw else {}
    except ValueError as exc:
        print(f"{READING_ENV} is not JSON: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(grade(reading if isinstance(reading, dict) else {}, store_reads.handover(os.environ),
                           dict(os.environ))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
