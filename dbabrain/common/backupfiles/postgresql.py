"""PostgreSQL: the layout is the answer, so it is read rather than interrogated.

``pg_basebackup`` writes one directory per backup, named here ``base/<stamp>_FULL`` and
``base/<stamp>_INCR``, with WAL segments under ``wal/``. There is no catalogue to ask and no header
to read — the directory names carry the level. This is the one engine where reading names is
correct rather than a shortcut, because the names are what the backup job wrote on purpose.

``database`` is null on every row and stays null: ``pg_basebackup`` is whole-cluster, so there is
no per-database backup to name. Inventing one would let a caller filter on something never true.
"""

from __future__ import annotations

import shlex
from typing import Any

from dbabrain.common.backupfiles import (
    DIFF, FULL, HOST_NOW, LOG, BackupListError, age_seconds, listing_timeout, row)
from dbabrain.common.hostcmd import parse_host, run

def _utc(modified: str) -> str | None:
    """``stat -c %y`` in UTC, the clock a point in time is compared in.

    ``finished_at`` stays the host's own clock, cut to 19 characters, because retention compares it
    with the operator's wall clock (lib.backupfiles_retention). A moment, though, is converted to
    UTC, and compared against the host clock it was seven hours off on the +07 lab host, choosing
    an older full than it needed - and on a host behind UTC it would choose one that finished after
    the moment (2026-09-25).
    """
    from dbabrain.lib.restore.moment import MomentError, server_clock_text

    text = str(modified or "").strip()
    head, dot, rest = text.partition(".")
    if dot and len(head) >= 19:
        text = head + rest.lstrip("0123456789")
    try:
        return server_clock_text(text) if text[19:].strip() else None
    except MomentError:
        return None


#: Marks a WAL segment name line in the listing's output (1.250).
WAL_SEGMENT = "__wal_segment__"


def list_files(request: dict[str, Any]) -> list[dict[str, Any]]:
    host = parse_host(request.get("host"))
    directory = str(request.get("path") or "").strip()
    if not directory:
        raise BackupListError("path is required: the backup root holding base/ and wal/.")
    root = shlex.quote(directory.rstrip("/"))

    # One listing rather than three: the walk is the slow part over an internet hop, and the names
    # already carry everything the caller asked for. One line per directory: name|size|mtime.
    #
    # The time is `backup_manifest`'s, not the directory's. pg_basebackup writes the manifest last,
    # so its mtime is when the backup finished, and the tar copy to a restore target keeps a file's
    # mtime - but a directory there is created by the copy and dated by it. A full and its
    # incremental staged in the same second then read as finished together, and the chain dropped
    # the incremental (the lab drill, 2026-09-25: `..._FULL` and `..._INCR` both "10:53:22").
    #
    # The last line is the host's own clock, in the format `stat -c %y` prints: a file's age is
    # then the difference of two instants on one clock (see `age_seconds`).
    #
    # A backup directory holding no file at all is not a backup: it is the husk a removed set
    # leaves, and dated by its own mtime - the removal - it read as the newest full, so a restore
    # combined it with every incremental after it (the 0.26 node, 2026-10-03). It is skipped.
    command = (
        f"for d in {root}/base/*_FULL {root}/base/*_INCR {root}/wal; do "
        f"[ -e \"$d\" ] || continue; "
        f"[ \"$d\" = {root}/wal ] || [ -n \"$(find \"$d\" -type f -print -quit 2>/dev/null)\" ] "
        f"|| continue; "
        f"if [ -f \"$d/backup_manifest\" ]; then m=\"$d/backup_manifest\"; else m=\"$d\"; fi; "
        # The WAL segment the base backup starts from (1.250): `START WAL LOCATION: 0/2000028 (file
        # 000000010000000000000002)` in its backup_label - empty for wal/ and an older layout.
        f"s=$(sed -n 's/^START WAL LOCATION: .*(file \\([0-9A-F]*\\)).*/\\1/p' \"$d/backup_label\" 2>/dev/null | head -1); "
        # A TAR backup (0.37.0) has its backup_label inside base.tar: its manifest's WAL-Ranges instead,
        # turned into the segment name here (lib.integrity.postgresql_start_wal_from_manifest) by the
        # cluster's own segment size - the size of a segment in the backup's pg_wal.tar, the WAL streamed
        # during the copy (1.518: it was 16 MiB of the code's own). M:<bytes>:<ranges>.
        f"[ -n \"$s\" ] || [ ! -f \"$d/backup_manifest\" ] || s=\"M:$(tar -tvf \"$d/pg_wal.tar\" 2>/dev/null "
        f"| awk '{{n = $NF; sub(\".*/\", \"\", n); if (length(n) == 24 && n !~ /[^0-9A-F]/) {{ print $3; exit }}}}')"
        f":$(tr -d ' \\n\\r\\t' < \"$d/backup_manifest\" "
        f"2>/dev/null | grep -o '\"WAL-Ranges\":\\[[^]]*\\]' | head -1)\"; "
        f"printf '%s|%s|%s|%s\\n' \"$d\" \"$(stat -c %s \"$d\")\" \"$(stat -c %y \"$m\")\" \"$s\"; "
        f"done 2>/dev/null; printf '{HOST_NOW}|%s\\n' \"$(date '+%Y-%m-%d %H:%M:%S')\""
    )
    if request.get("wal_segments"):
        # Every segment name under wal/, one per line, marked: what a chain's continuity is read
        # from. Asked for, not always sent - a cluster archives thousands.
        command += (f"; for f in {root}/wal/*; do n=${{f##*/}}; case \"$n\" in "
                    f"????????????????????????) printf '{WAL_SEGMENT}|%s\\n' \"$n\";; esac; done 2>/dev/null")
    result = run(host, command, timeout=listing_timeout(request, what="the directory walk"))

    lines = [line.strip() for line in result["stdout"].splitlines()]
    host_now = next((line.split("|", 1)[1] for line in lines if line.startswith(HOST_NOW + "|")), "")
    rows: list[dict[str, Any]] = []
    segments: list[str] = []
    for line in lines:
        if not line or "|" not in line or line.startswith(HOST_NOW + "|"):
            continue
        if line.startswith(WAL_SEGMENT + "|"):
            segments.append(line.split("|", 1)[1].strip().upper())
            continue
        path, size, modified, start_wal = (line.split("|", 3) + ["", "", ""])[:4]
        name = path.rsplit("/", 1)[-1]
        if name == "wal":
            kind = LOG
        elif name.endswith("_FULL"):
            kind = FULL
        elif name.endswith("_INCR"):
            kind = DIFF
        else:
            continue
        extra: dict[str, Any] = {}
        start_wal = start_wal.strip()
        if start_wal.startswith("M:"):
            from dbabrain.lib.integrity import postgresql_start_wal_from_manifest

            # No segment in pg_wal.tar to measure: no start named, rather than one named by a guessed size.
            segment, _, ranges = start_wal[2:].partition(":")
            start_wal = (postgresql_start_wal_from_manifest(ranges, segment_bytes=int(segment))
                         if segment.isdigit() else "")
        if kind != LOG and start_wal:
            extra["start_wal"] = start_wal.upper()
        rows.append(row(path=path, kind=kind, database=None,
                        size=int(size) if size.isdigit() else None,
                        finished_at=modified.strip() or None,
                        finished_at_utc=_utc(modified),
                        age=age_seconds(modified, host_now), **extra))
    if request.get("wal_segments"):
        for item in rows:
            if item["kind"] == LOG:
                item["wal_segments"] = sorted(segments)
    return rows
