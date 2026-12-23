"""What a SQL Server instance-metadata bundle *is* — its layout, its two phases, its order.

The work of exporting and replaying one is an operation and stays in
``dbabrain.common.sqlserver_instance``, behind ``common.cli sqlserver-export-instance`` and its
siblings. These are the facts a caller needs **before** any of that runs: where the artifacts sit
inside a bundle, which of the two phases it is talking about, and what order artifacts go in.

``backup_restore`` needs all three while it is still reading config — deciding whether an entry's
``server_metadata`` block is valid, and whether a bundle exists at all — long before there is
anything to connect to. It cannot import ``common`` to ask, and a subprocess cannot answer a
question about a string constant, so the values live here.

**The order is not cosmetic.** Agent jobs replayed before the user databases exist create job
steps against missing databases, which fail on their first schedule, quietly, at 02:00. That is
the whole reason ``artifacts_in_order`` sorts rather than returning the policy's key order.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from dbabrain.lib.errors import RequestError


#: The two halves of a replay, named because they are not interchangeable: ``pre-database`` must
#: run before the databases are restored or their users are orphaned, ``post-database`` after,
#: because Agent job steps name databases that have to exist.
PRE_DATABASE = "pre-database"
POST_DATABASE = "post-database"

#: Artifacts live under this subdirectory of the bundle, so a bundle can later gain siblings (the
#: user-database backups it belongs with) without the two mixing.
SERVER_DIR = "server"

#: Written next to the artifacts. Replay reads it to know what it is being handed *before* it
#: executes anything — source build, edition, collation, and every secret reference emitted.
MANIFEST_NAME = "manifest.json"

#: Where the node keeps a bundle for each server, under its root: a folder named by the server_id.
BUNDLES = "runtime/instance_bundles"

#: What a bundle's secret references may begin with: the start of a name in the secret store, nothing a path or a
#: script would read as its own.
_PREFIX = re.compile(r"[A-Za-z0-9_.\-]{1,64}")

__all__ = ["BUNDLES", "MANIFEST_NAME", "POST_DATABASE", "PRE_DATABASE", "SERVER_DIR", "artifacts_in_order", "bundle_folder",
           "one_line", "secret_prefix"]


def one_line(value: Any) -> str:
    """``value`` on one line, for a ``--`` comment: what follows a line break there is a statement the replay runs with
    the node's own login - a job's name on the source server is enough to write one (the review of 2026-12-22, R-07)."""
    return " ".join("".join(char if ord(char) >= 32 and ord(char) != 127 else " " for char in str("" if value is None else value)).split())


def secret_prefix(request: dict[str, Any], resolved: dict[str, Any], otherwise: str) -> str:
    """What this bundle's secret references begin with: ``secret_prefix`` as asked - a name, or refused (R-01) - else the
    server's id, else ``otherwise``."""
    stated = str(request.get("secret_prefix") or "").strip()
    if stated and (not _PREFIX.fullmatch(stated) or not stated.strip(".")):
        raise RequestError(f"secret_prefix {stated[:60]!r} is not a name: letters, digits, _ . - and 64 characters at most.")
    return stated or str(resolved.get("server_id") or otherwise)


def bundle_folder(request: dict[str, Any], resolved: dict[str, Any], prefix: str, *, root: Path) -> Path:
    """Where the bundle is written: ``output_dir`` as asked, else the server's own folder under :data:`BUNDLES`. Never a
    folder the prefix names while the server has an id: that wrote one server's bundle over another's (R-01)."""
    stated = str(request.get("output_dir") or "").strip()
    return Path(stated) if stated else root / BUNDLES / str(resolved.get("server_id") or prefix)


def artifacts_in_order(policy: dict[str, Any], *, phase: str = "") -> list[str]:
    """Artifact names in dependency order, optionally limited to one phase.

    Takes the policy document as an argument rather than reading it: the read is
    ``data_sources.load_sqlserver_instance_policy`` and belongs to the one reader of the data
    folder, while ordering a document somebody already has is arithmetic.
    """
    entries = policy.get("artifacts") or {}
    named = [
        (str(name), value)
        for name, value in entries.items()
        if isinstance(value, dict) and "order" in value
    ]
    if phase:
        named = [item for item in named if str(item[1].get("phase") or "") == phase]
    return [name for name, _ in sorted(named, key=lambda item: int(item[1]["order"]))]
