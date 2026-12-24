"""Taking the dated files out of the report folder that are older than the node keeps them.

Which files those are is ``lib.report_archive.past_retention``; how long is ``dated_pages_retention_seconds`` of
``reports_config.json``. Here is what is asked before one goes, and what is said after.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from dbabrain.db import lockdown_store
from dbabrain.lib import report_archive
from dbabrain.lib.data_sources import dated_pages_retention_seconds
from dbabrain.lib.timezone import display_now


def remove_old(folder: Path, *, config: Any, data_dir: str | Path | None = None) -> dict[str, Any]:
    """Remove the dated pages and their data past ``dated_pages_retention_seconds``; none where it is not stated, and none
    while a lockdown is on."""
    keep = dated_pages_retention_seconds(data_dir)
    if keep is None:
        return {"removed": 0, "reason": "reports_config.json states no dated_pages_retention_seconds: all are kept"}
    old = report_archive.past_retention(folder, keep_seconds=keep, now=display_now())
    if not old:
        return {"removed": 0, "kept_seconds": keep}
    try:
        lockdown_store.refuse_if_locked(config, "removing old report files")
    except lockdown_store.Locked as exc:
        return {"removed": 0, "kept_seconds": keep, "past_it": len(old), "reason": str(exc)}
    removed, size, left = 0, 0, []
    for path in old:
        try:
            bytes_held = path.stat().st_size
            path.unlink()
        except OSError as exc:
            left.append(f"{path.name}: {type(exc).__name__}")
            continue
        removed, size = removed + 1, size + bytes_held
    return {"removed": removed, "removed_bytes": size, "kept_seconds": keep, **({"not_removed": left} if left else {})}
