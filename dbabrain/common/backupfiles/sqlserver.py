"""SQL Server: ask the instance, because the files carry their own headers.

A ``.bak``'s name says nothing reliable — it is whatever the job that wrote it chose, and a file
copied from another database keeps its old name. ``RESTORE HEADERONLY`` says what the file *is*,
which database it came from, when it finished and where it sits in the LSN sequence, so that is
what is asked.

The directory is listed through the instance too (``sys.dm_os_enumerate_filesystem``) rather than
locally: on a container target the backup path does not exist on the machine running this code at
all, and listing locally would work on the one topology where the two coincide.
"""

from __future__ import annotations

import re
from typing import Any

from dbabrain.common import sql_run
from dbabrain.lib.chain_coordinates import as_int
from dbabrain.common.backupfiles import DIFF, FULL, LOG, BackupListError, age_seconds, row

#: RESTORE HEADERONLY's BackupType codes, and the letters some tools report instead.
_KIND = {"1": FULL, "5": DIFF, "2": LOG, "D": FULL, "I": DIFF, "L": LOG}

#: SQL Server's own numbers for "this file is not a backup": the media family is incorrectly formed
#: (3241), or not Microsoft Tape Format (3242, 3243). Measured on a certificate file, 2026-09-24.
#: And *the volume on device is empty* (3254): a file with nothing in it. The marker a restore's
#: copy leaves in its staging folder (`.dbops-staging`, 0.26.0) is one, and with it in the folder
#: every script-driven SQL Server restore stopped at the listing - *cannot read
#: .../.dbops-staging* - before restoring anything (the lab, 2026-10-02, before the soak's clock).
_NOT_A_BACKUP = frozenset({"3241", "3242", "3243", "3254"})
_NUMBERED = re.compile(r"\((\d{3,5})\)")
#: What this tool's SQL Server jobs name their pieces; anything else in the folder is not ours.
_BACKUP_SUFFIXES = (".bak", ".trn")

_LIST = ("SELECT full_filesystem_path AS path, size_in_bytes AS size "
         "FROM sys.dm_os_enumerate_filesystem(N'{directory}', N'*') "
         "WHERE is_directory = 0")


def lsn(value: Any) -> int:
    """A header's LSN exactly, 0 when it gave none (2.1.0, 1.570). It was ``int(float(...))``: an LSN has 17 or
    more digits and a float holds 15-16, so the last ones were rounded away. A driver that answers a float
    itself is read as before, rounded: a chain check given 0 would judge nothing."""
    exact = as_int(value)
    if exact is not None:
        return exact
    try:
        return max(0, int(float(value or 0)))
    except (TypeError, ValueError):
        return 0


def lsn_text(value: Any) -> str | None:
    """A header's LSN as the listing answers it: every digit, as text, or ``None`` when the header gave none (0).

    ``output_backup_file_listing`` declares the LSNs digits as text (2.2, 1.616): an LSN is ``numeric(25,0)``, longer
    than a 64-bit integer, and the catalog keeps it as text too. :func:`lsn` answered an integer, and restore run 23677
    (2026-12-19) was refused at the answer's check after three hours of copying (2.6.0.6). Every reader of the listing
    turns it back into a number (``chain_coordinates.as_int``, ``integrity.sqlserver_chain_break``); ``None`` is the
    "not known" each of them already read a 0 as."""
    number = lsn(value)
    return str(number) if number else None


def list_files(request: dict[str, Any], skipped: list[str] | None = None) -> list[dict[str, Any]]:
    target = request.get("target") or {}
    directory = str(request.get("path") or "").strip()
    if not directory:
        raise BackupListError("path is required: the directory the instance should look in.")
    if not str(target.get("host") or "").strip():
        raise BackupListError("target.host is required for sqlserver.")

    from dbabrain.common import hostsql

    connection = hostsql.connect(
        target, statement_timeout_seconds=0,
    )
    try:
        cursor = connection.cursor()
        # A literal, not a `?` placeholder: SQL Server is reached through pyodbc when the local
        # ODBC stack can negotiate TLS with it and through pymssql when it cannot, and the
        # pymssql adapter takes the statement alone - `execute() takes 2 positional arguments
        # but 3 were given` on the first target that fell back. The value is ours, and escaped.
        found = sql_run.query_rows(
            cursor, _LIST.format(directory=directory.replace(chr(39), chr(39) * 2)))
        # BackupFinishDate is the instance's own clock and carries no zone; so is GETDATE(). A
        # piece's age is the difference between the two (see `backupfiles.age_seconds`).
        stamped = sql_run.query_rows(cursor, "SELECT GETDATE() AS server_now")
        server_now = stamped[0].get("server_now") if stamped else None

        rows: list[dict[str, Any]] = []
        for item in sorted(found, key=lambda i: str(i.get("path") or "")):
            path = str(item.get("path") or "")
            escaped = path.replace("'", "''")
            try:
                heads = sql_run.query_rows(cursor, f"RESTORE HEADERONLY FROM DISK = N'{escaped}'")
            except Exception as exc:  # noqa: BLE001 - sorted below: stray file, or a real failure.
                # A file that is not a backup (the exported certificate beside the backups, a
                # README) is skipped: SQL Server says so with 3241-3243. Anything else is a backup
                # that could not be read, and skipping it too is how "Access is denied" (3201) and
                # a missing certificate (33111) both came out as "no databases found" on
                # 2026-09-24 - or, worse, how a restore quietly stops at an older piece.
                if _NOT_A_BACKUP.intersection(_NUMBERED.findall(str(exc))):
                    # Named like a backup and still not one: a truncated or damaged piece. Passed
                    # over - the chain is built from what can be read - but reported, because the
                    # newest piece silently missing is how a restore quietly goes back in time.
                    if skipped is not None and path.lower().endswith(_BACKUP_SUFFIXES):
                        skipped.append(path)
                    continue
                raise BackupListError(f"cannot read {path}: {exc}") from exc
            for head in heads:
                kind = _KIND.get(str(head.get("BackupType") or "").strip().upper())
                if not kind:
                    # An unrecognised type is dropped rather than guessed: a file-copy-only or
                    # partial backup offered as a full would be picked by a restore and be wrong.
                    continue
                finished = head.get("BackupFinishDate")
                rows.append(row(
                    path=path, kind=kind,
                    database=str(head.get("DatabaseName") or "") or None,
                    size=int(item.get("size") or 0) or None,
                    finished_at=finished.isoformat() if hasattr(finished, "isoformat") else None,
                    first_lsn=lsn_text(head.get("FirstLSN")),
                    last_lsn=lsn_text(head.get("LastLSN")),
                    # What a chain is checked by before anything is restored (0.35.0, 1.250): a
                    # DIFF belongs to the FULL whose checkpoint it names.
                    checkpoint_lsn=lsn_text(head.get("CheckpointLSN")),
                    differential_base_lsn=lsn_text(head.get("DifferentialBaseLSN")),
                    age=age_seconds(finished, server_now),
                ))
        return rows
    finally:
        connection.close()
