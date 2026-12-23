"""Where a database's backups are kept, from dbabrain's catalog - not only where they were first written (2.7.0.39).

``055_sqlserver_file_placement.sql`` reads the paths msdb wrote its backups to and grades them: on the drive that
holds the data and nowhere else CRITICAL, on the host - or on a device whose files it cannot place - WARNING. An entry
that offloads writes there first - *staged* - and copies each file to the backup repository, proven there by its checksum.
msdb never hears of the copy, so a server whose every backup was verified off the host read ``same drive`` and CRITICAL
(2026-12-22). The operator: *on the same disk as the database but already offloaded: it should not be critical*.

A **grader** (docs/04): the SQL's rows come in ``DBABRAIN_READING`` and, in ``DBABRAIN_STORE_READS``, the backups of
this server the catalog holds from the last days its ``store_reads`` state. Only a ``PLACEMENT | <database>`` row the
SQL graded below OK is looked at, and only its grade and its words change:

* **OK, ``off host``** - every backup dbabrain took of the database in that time is verified on the repository, or
  its copy is still being made and no backup has waited ``OFFLOAD_PENDING_MAX_MINUTES`` for it;
* **the SQL's own grade** - a copy failed, one has waited longer than that, the entry copies nothing off the
  host, or dbabrain took no backup of it in that time. The row says which (``offload``);
* **the SQL's own grade, and ``catalog_state``** - the catalog could not be read, so no copy is known; one that was
  read and holds no backup of the database says ``evidence=server_history``.

A database whose last days hold one verified log and one failed FULL is not covered: the worst of its backups
decides.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from typing import Any

from dbabrain.lib import catalog_backups, store_reads
from dbabrain.lib.interval_rates import message_fields

#: How long a backup's copy may take before the placement counts it as not there (``collector_env``).
PENDING_ENV = "OFFLOAD_PENDING_MAX_MINUTES"
_ITEM_PREFIX = "PLACEMENT | "


def _placed(message: str, held: list, *, as_of: datetime, patience: float) -> tuple[bool, str]:
    """Whether every backup of ``held`` is off the host or on its way, and the row's message saying so."""
    waiting = catalog_backups.owed(held)
    states = {catalog_backups.copy_state(backup) for backup, _ended in held}
    waited = catalog_backups.minutes_between(waiting[1], as_of) if waiting else None
    said = {"offload": (catalog_backups.copy_state(waiting[0]) if waiting
                        else catalog_backups.NOT_CONFIGURED if catalog_backups.NOT_CONFIGURED in states
                        else "expired" if "expired" in states else catalog_backups.VERIFIED),
            "waiting_minutes": waited,
            **catalog_backups.source_pairs([waiting or held[0]])}
    repository = next((backup.get("offload_server_id") for backup, _ended in held
                       if backup.get("offload_server_id")), None)
    on_its_way = said["offload"] == "pending" and waited is not None and waited <= patience
    if said["offload"] != catalog_backups.VERIFIED and not (on_its_way and repository):
        to = f"its copy to {repository} is {said['offload']}" if repository and waiting else (
            "its backup entry copies nothing off the host" if said["offload"] == catalog_backups.NOT_CONFIGURED
            else f"its copy is {said['offload']}")
        return False, store_reads.set_pairs(f"{to}, {message}", said)
    example = str(message_fields(message).get("example") or "")
    staged = f"staged on {example[:2]}" if example[1:2] == ":" else "staged on the host"
    pending = sum(1 for backup, _ended in held if catalog_backups.copy_state(backup) == "pending")
    return True, store_reads.set_pairs(
        f"{staged}, kept on {repository}{f' ({pending} still being copied)' if pending else ''}, {message}", said)


def grade(reading: dict[str, Any], handover: dict[str, Any], environ: dict[str, str]) -> list[dict[str, Any]]:
    rows = [dict(row) for row in reading.get("rows") or [] if isinstance(row, dict)]
    patience = store_reads.number(environ.get(PENDING_ENV))
    unread = catalog_backups.unread(handover, environ) or (
        "" if patience is not None else f"not_configured: {PENDING_ENV} is not stated in the metric's collector_env")
    as_of = catalog_backups.parse_utc(handover.get("as_of")) or datetime.now(timezone.utc)
    for row in rows:
        item, message = str(row.get("metric_item") or ""), str(row.get("message") or "")
        if not item.startswith(_ITEM_PREFIX) or str(row.get("status") or "").upper() == "OK":
            continue
        if unread:
            row["message"] = store_reads.set_pair(message, "catalog_state", unread)
            continue
        held = catalog_backups.backups_of(handover, environ, database=item[len(_ITEM_PREFIX):].strip())
        if not held:
            row["message"] = store_reads.set_pair(message, "evidence", "server_history")
            continue
        covered, row["message"] = _placed(message, held, as_of=as_of, patience=patience or 0)
        if covered:
            row.update(metric_value="off host", status="OK")
    return rows


if __name__ == "__main__":
    said, code = store_reads.graded(grade, os.environ)
    print(said, file=sys.stderr if code else sys.stdout)
    sys.exit(code)
