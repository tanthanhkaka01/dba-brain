"""Which kind a restore entry is: a script entry, or an SMB entry (``source.backup_share``).

Since 2.2.0 (1.596) only a script entry is run - its chain read by LSN from the backup catalog. An SMB
entry chose its files by the names and times on a share; it is named and never run, with
:data:`SMB_RETIRED` saying how to restate it. Every reader tells the two apart the same way - the
loader, the scheduled pass, the registrar, ``upgrade-config`` and the runbook
(:mod:`dbabrain.lib.backup_runbook`) - so the rule and the sentence live here, once.
"""

from __future__ import annotations

from typing import Any

#: Restore entries for these engines are driven by a script, not by the SQL Server share-driven
#: flow. They live in the same ``restores`` list so an operator sees one list of restores with one
#: shape (restore_id + time_window), but they carry none of the SQL Server fields (SMB share, .bak
#: paths, sqlcmd) that flow requires - so its parser steps over them rather than fail on them.
SCRIPT_RESTORE_DB_TYPES = {"oracle", "postgresql", "mysql"}


#: The engines a restore can read from the repository. PostgreSQL's and SQL Server's chain is read
#: from the folder's own layout, which the repository keeps; Oracle's (0.40.0, 1.380) is the one its
#: RMAN named at backup time, recorded in the catalog (``lib.restore.oracle_chain``). One definition
#: for the restore and for the assistant's runbook, which says the same rule (0.39.0).
REPOSITORY_ENGINES = ("postgresql", "sqlserver", "oracle")


def is_script_restore(item: dict[str, Any]) -> bool:
    """Whether this entry is driven by a shell script rather than the SQL Server engine.

    Declaring a ``script`` is what makes an entry script-driven — the engine is not the
    deciding factor. SQL Server can be either: the production flow reads an SMB share and
    drives sqlcmd through ``restore_database.py``, while a container-to-container drill is the
    same shape as the Oracle/PostgreSQL ones and reuses their machinery (host-to-host
    transfer, staging into the target container, env_secrets). Keying off ``db_type`` alone
    would force every SQL Server entry down one path or the other.
    """
    entry = item or {}
    if str(entry.get("script") or "").strip():
        return True
    return str(entry.get("db_type") or "").strip().lower() in SCRIPT_RESTORE_DB_TYPES


#: Why an SMB entry no longer runs (2.2, item 1.596; the operator, 2026-12-14: *every backup and restore by LSN* -
#: *drop the SMB route*). It chose its files by the stamp in each name and the files' times on the share, in the copy
#: and again in the restore; a script entry reads its chain by LSN from the backup catalog (1.592).
SMB_RETIRED = (
    "{restore_id}: an SMB entry (source.backup_share - copy-backup, then restore-latest) is not run since 2.2: it "
    "chose its files by the names and times on the share, and a restore reads its chain by LSN from the backup "
    "catalog. Restate it as a script entry - server_id (the source), source_backup_host_dir (the folder on the source "
    "host the share serves, where dbabrain's own backups are catalogued), target_server_id, script, restore_from, "
    "sql_runs_as and the rest a script entry states (docs/08_backup_restore_app.md, *An SMB entry, restated*). "
    "Nothing was run.")
