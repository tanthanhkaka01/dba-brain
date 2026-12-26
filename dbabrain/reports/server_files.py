"""``server-metrics.html``: every physical file of the instance, one row a file.

The page said how full a database, a tablespace and a volume are, and never which files they are made of: where one lies, how
large it is, the step it grows by and how far it may. ``DATABASE_FILE_INVENTORY`` lists them on every engine that has them, in
one form, and this makes the table of it. It grades nothing: a file near its largest size is said as a share of it, and whether
that is a finding belongs to the metrics that judge a filegroup, a tablespace and a log.
"""

from __future__ import annotations

from typing import Any

from dbabrain.lib.coerce import as_float

FILE_INVENTORY_CODE = "DATABASE_FILE_INVENTORY"

#: The order the kinds are listed in, inside a database: what holds data first. A kind that is not here comes last.
KINDS = ("tablespace", "database", "data", "undo", "filestream", "fulltext", "temp", "log", "redo", "standby redo", "wal",
         "control", "server log")


def file_fields(message: Any) -> dict[str, str]:
    """The ``key=value`` parts of a row's message, ``" | "`` between them. The path is the last and is taken whole: it may
    hold a comma, an equals sign and the separator itself, as a database's name may hold the first two."""
    head, found, path = str(message or "").partition(" | path=")
    fields = {}
    for part in head.split(" | "):
        name, stated, value = part.partition("=")
        if stated:
            fields.setdefault(name.strip(), value.strip())
    if found:
        fields["path"] = path.strip()
    return fields


def _file(row: dict[str, Any]) -> dict[str, Any] | None:
    fields = file_fields(row.get("message"))
    if not str(row.get("metric_item") or "").strip() or "kind" not in fields:
        return None  # a collection that failed is stored with no item, and is no file
    size, used, largest = as_float(fields.get("size_mb")), as_float(fields.get("used_mb")), as_float(fields.get("max_mb"))
    return {
        "kind": fields["kind"],
        "database": fields.get("database") or fields.get("container") or "",
        "group": fields.get("group", ""),
        "thread": fields.get("thread", ""),
        # SQL Server's logical name; Oracle numbers its files and names them by their path alone.
        "name": fields.get("file", ""),
        "path": fields.get("path", ""),
        "sizeMB": size,
        "usedMB": used,
        "freeMB": round(size - used, 2) if size is not None and used is not None else None,
        "usedPct": round(used / size * 100, 1) if size and used is not None else None,
        "growth": fields.get("growth", ""),
        # A number, or the word the engine's setting comes to: "none" - it may not grow -, "unlimited", or a target.
        "maxMB": largest,
        "max": "" if largest is not None else fields.get("max_mb", ""),
        "maxPct": round(size / largest * 100, 1) if size is not None and largest else None,
        "files": fields.get("files", ""),
        "state": fields.get("state", ""),
        "readOnly": fields.get("read_only") == "yes",
        "unread": fields.get("used_unread", ""),
    }


def build_files(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The files of one server's newest listing, by database and kind, and what each kind comes to. No sum of the kinds: a redo
    member and a control file are kept more than once on purpose, and a tablespace's folder holds the databases' own.

    Built from the raw store rows like the logins and the linked servers: a list of what exists, whose newest collection is
    the whole truth - a file dropped last week is not in it."""
    files = [one for one in map(_file, rows) if one]
    order = {kind: place for place, kind in enumerate(KINDS)}
    files.sort(key=lambda one: (one["database"].casefold(), order.get(one["kind"], len(order)), one["group"].casefold(),
                                one["path"].casefold()))
    kinds: dict[str, dict[str, Any]] = {}
    for one in files:
        held = kinds.setdefault(one["kind"], {"kind": one["kind"], "files": 0, "sizeMB": 0.0})
        held["files"] += 1
        held["sizeMB"] = round(held["sizeMB"] + (one["sizeMB"] or 0), 2)
    return {
        "physicalFiles": files,
        "kinds": sorted(kinds.values(), key=lambda held: order.get(held["kind"], len(order))),
        "collectedAt": max((str(row.get("collected_at") or "") for row in rows), default="") if files else "",
        "unread": sorted({one["database"] for one in files if one["unread"]}, key=str.casefold),
    }
