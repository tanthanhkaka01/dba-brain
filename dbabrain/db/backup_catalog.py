"""The backup catalog: every file a backup wrote, and every file a restore or a copy used, checked.

Since 0.34.0. The rule: *every backup and restore run is saved into the db - file name, server,
checksum - so every run is verified; a copy stores the checksum before and after; the DB must be
complete - source and target server_id, file name, file type, the checksum before and after the
copy; the same for every backup run without the target half; nullable columns for the virus scan.*

Seven tables:

* ``backup_runs``         one row per backup run.
* ``backup_files``        one row per file a backup wrote: server, database, name, type, path, size,
  ``checksum_after_backup`` (taken on the server that holds it), the engine's own verification, its
  place in the chain, and the virus scan. Never deleted: a pruned file's row stays as evidence.
* ``backup_file_checks``  every later hash of a stored file - the scrub, a restore's source check,
  the vault, a virus scan - so the history is kept and not only the latest.
* ``restore_runs``        one row per restore or copy-only run.
* ``restore_run_files``   one row per file a run copied: both ``server_id``s, the file name and type,
  and the checksums before and after the copy, plus the virus scan of the copy.
* ``copy_attempts``       one row per copy attempt of one file, with the hash each attempt produced.
* ``restore_chain_files`` one row per backup file a restore APPLIED, in the order it applied them -
  the full, the differential, each log - with the database it holds, the name it was restored as,
  and whether that file went in (0.39.0). ``restore_run_files`` says what was copied; this says what
  the engine was given, which a restore in place (nothing copied) has too.

**A row reads on its own.** The server ids, file name and file type are repeated on the per-file
and per-attempt rows, though a join could find them: a row read alone, or exported, still says where
a file came from and where it went.

**Keys, in full** (as in every store table): a primary key each, a foreign key to every parent
*inside* the catalog, unique keys on the natural key. Two choices are deliberate:

* **No foreign key to ``job_runs``.** ``job_run_id`` is a plain column. ``job_runs`` ages out into
  its archive, and a request table that pointed at it with a real key blocked that sweep for days
  (``run_requests.py``). The catalog outlives the run log by design.
* **The unique key on a backup file is partial** - ``(server_id, file_path)`` among rows that are not
  ``pruned`` - so a pruned file's row is kept and a later backup that reuses the name is not refused.

**The store enforces what "proven" means.** A per-file verdict of ``match``, ``copied`` or
``recopied`` is only accepted with a target checksum equal to the source checksum - a ``CHECK``, not
a convention a writer could forget. Every list a column may hold is ``lib.integrity``'s.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from collections.abc import Iterable
from typing import Any

from dbabrain.lib.catalog_backups import FAILED_STATES
from dbabrain.lib import chain_coordinates, errors, model_rules, models, node_identity, process_liveness, run_clock
from dbabrain.lib import integrity as I
from dbabrain.lib.integrity import CHAIN_FIELDS
from dbabrain.lib.coerce import as_utc_datetime
from dbabrain.lib.config import StoreConfig
from dbabrain.lib.declared import declared
from dbabrain.db import backend as backend_mod
from dbabrain.db import data_signing
from dbabrain.db import flow_steps as FS
from dbabrain.db import store_keys
from dbabrain.db.backend import StoreTarget
from dbabrain.db.store import utc_now_text
from dbabrain.db.store_schema import STORE_WIDENED_CHECKS, StoreTableNotAsBuilt

#: Bumped when these tables or their additive migrations change. 2 (0.34.0): the repository copy
#: - backup_files' offload columns, the ``offload`` run, the ``repository`` check location -
#: and a proven copy's size held to its source's. 3 (0.34.0): the repository's retention -
#: ``expired``, ``offload_expired_at``, and offload_state's list CHECK by a name of ours. 8 (0.39.0):
#: ``restore_chain_files`` - the files a restore applied, in order - and ``restore_runs.landed_json``,
#: what the target itself recorded of where each database stopped. 9 (0.39.0): ``skipped`` joins a chain
#: file's results, the list CHECK by a name of ours (:data:`WIDENED_CHECKS`). 10 (0.40.0):
#: ``backup_runs.rman_chain_json`` - the RMAN chain an Oracle source named after the run, which a
#: restore from the repository copies by. 11 (2.0.0): ``restore_runs.latest``; a run's
#: ``point_in_time`` and its chain's ``backup_ended_at`` / ``stopat`` in UTC - a PostgreSQL store's rows moved by
#: ``db migrate-types`` (:func:`restore_moments_to_utc`); an older SQLite catalog's are left as written.
#: 12 (2.1.0): ``restore_runs.claim_pid`` / ``claim_node`` / ``claim_started`` - which process owns an open
#: run, so a run whose process ended is closed on that proof (``interrupted`` joins the run-file verdicts).
#: 13: ``EXP_DUMP`` / ``EXPDP_DUMP`` in every ``file_type`` CHECK - an Oracle export's dump is no
#: FULL. The four column CHECKs become named ones (:data:`WIDENED_CHECKS`).
#: 15 (2.1.0): ``catalog_corrections`` - a file's ``file_type`` corrected by a command, with who and why,
#: and the row hash chain held to the value the row was written with.
#: 16 (2.1.0): ``backup_files``' foreign keys to ``restore_runs`` and the repository tables' to
#: ``backup_files`` on PostgreSQL - :mod:`dbabrain.db.store_keys`.
#: 17 (2.1.0): ``backup_files``' chain coordinates - ``chain_first`` ... ``chain_timeline``
#: (:mod:`dbabrain.lib.chain_coordinates`), a log's place in its engine's log sequence, read by LSN / SCN.
#: 18 (2.2): ``backup_files.checksum_taken_late_at`` - a first checksum the run's hash step could not take,
#: taken by a later pass (:meth:`BackupCatalogStore.take_late_checksum`); the row hash stays the row as written.
#: 19: ``backup_files.checksum_late_gap_seconds`` - how long after its backup ended that late checksum was
#: taken, said on the row; filled for the rows hashed late before it.
#: 20: ``damaged`` joins a file's states - on its server, its bytes could not be read there (a bad block, a CRC error)
#: - with ``damaged_at`` / ``damaged_why``, when the scrub found it and the host's words; the state's list CHECK by a
#: name of ours (:data:`WIDENED_CHECKS`). Found on 2026-12-17, when a LOG landed on a bad block of a failing USB disk.
#: 21: ``catalog_corrections`` records a file's ``backup_started_at`` / ``backup_ended_at`` given later, from
#: the source's own record, to a row written without them - ``old_value`` NULL, the column list CHECK by a name of ours
#: (:data:`WIDENED_CHECKS`). Two LOG runs cut by deploys on 2026-12-17 left ten files catalogued with no times.
#: 22 (2.5.0): ``run_corrections`` - a run row's ``backup_runs.ended_at`` or
#: ``restore_runs.phase`` corrected by ``catalog-correct-run``, with what in the store proves the new value, who and
#: why. A new table, made whole by the start: no stored rule changes, so no operator step comes with it.
#: 23 (2.5.0): the step lists of every backup and restore kind - ``flow_steps``, ``flow_kinds``,
#: ``flow_kind_match``, ``flow_kind_steps`` - each run's steps, ``run_steps``, and ``flow_seed_loads``
#: (:mod:`dbabrain.db.flow_steps`). Six new tables made whole by the start, then the packaged seed's lists written
#: into them; no table that was there changes, so no operator step comes with it.
#: 24: ``backup_files.chain_sequence_first`` / ``chain_sequence_last`` - an Oracle archivelog set's first and
#: last ``sequence#``, which join it to the next log of its thread (an SCN may jump between two logs). Two nullable
#: columns added by the start; filled for the sets catalogued before by ``catalog-chain-coordinates``.
#: 25: ``backup_runs.redo_threads_json`` - each redo thread's state as an Oracle source stated it right after
#: the run (``V$THREAD``, ``output_redo_threads_record``): a thread CLOSED then holds back no moment up to it
#: (``lib.chain_coordinates.closed_until``). One nullable column added by the start.
#: 26 (layer 2): a signature beside each fact a restore, a prune or a release acts on, made with the node's
#: data key (``db.data_signing``): ``backup_files.row_sig`` / ``late_sig`` / ``offload_sig``,
#: ``restore_run_files.proof_sig``, ``backup_runs.chain_sig``, ``catalog_corrections.sig``, ``restore_runs.plan_sig``.
#: Seven nullable columns added by the start.
#: 27 (phase 2.4): ``data_signing_runs`` / ``data_signing_refusals`` - the rows written before 26, signed once
#: per node, and the ones refused, named (``BackupCatalogStore.sign_existing``).
#: See :func:`_migrate`.
CATALOG_SCHEMA_VERSION = 27

TABLES = ("backup_runs", "backup_files", "backup_file_checks", "restore_runs", "restore_run_files",
          "copy_attempts", "restore_chain_files", "catalog_corrections", "run_corrections",
          "flow_steps", "flow_kinds", "flow_kind_match", "flow_kind_steps", "run_steps", "flow_seed_loads",
          "data_signing_runs", "data_signing_refusals")

#: The columns of a catalogued file a correction may change (2.1). The two first Oracle 8i dumps
#: were catalogued FULL before EXP_DUMP existed, and were retyped by a scratch script that wrote the live
#: store. Only the type: a file's name, path, size and checksums are the evidence every later check is
#: held to (:data:`FIRST_CHECKSUMS`), never corrected.
CORRECTABLE_COLUMNS = ("file_type",)
#: The moments a row may be given after it was written, and only where it holds none: a file catalogued
#: from what was found on its server (``catalog-backfill``, a dead run's file adopted) has no start or end until its
#: source's own record gives them (``catalog-chain-coordinates``). They are in the row hash, so each is a recorded
#: correction - ``old_value`` NULL, the row hashed as written - never a silent fill; a moment written is never changed.
TIME_CORRECTABLE_COLUMNS = ("backup_started_at", "backup_ended_at")
#: Every column a correction may name - ``catalog_corrections.column_name``'s list.
CORRECTED_COLUMNS = CORRECTABLE_COLUMNS + TIME_CORRECTABLE_COLUMNS
#: How a correction came to the rows: ``applied`` - this command changed them; ``recorded`` - they were
#: already changed outside dbabrain, and the record catches up, proven by the row's own hash.
CORRECTION_HOW = ("applied", "recorded")
#: The run columns a correction may change (22, ``catalog-correct-run``), per table with the key that names a row,
#: each only where the store proves the new value (:meth:`BackupCatalogStore.correct_run`):
#: ``backup_runs.ended_at`` - a run whose wall-clock end came before its start (its host's clock was set back),
#: given its start plus its measured length; ``restore_runs.phase`` - a restore whose every step finished and whose
#: answer alone was refused by a declaration fixed since.
RUN_CORRECTABLE = {"backup_runs": ("backup_run_id", ("ended_at",)), "restore_runs": ("restore_run_id", ("phase",))}
#: The one phase a restore run's phase is corrected to: the one a restore that worked ends in.
RUN_PHASE_CORRECTED_TO = "done"
#: The tables that carry a file's type beside ``backup_files``, each by the column that names the file.
_FILE_TYPE_COPIES = (("backup_file_checks", "file_id = ?"), ("restore_run_files", "file_id = ?"),
                     ("restore_chain_files", "file_id = ?"),
                     ("copy_attempts", "run_file_id IN (SELECT run_file_id FROM restore_run_files WHERE file_id = ?)"))

#: What a file of a restore's chain came to: written ``planned`` before the first step runs, so a
#: restore that dies leaves the chain it meant to apply; ``applied`` once its step returned; ``failed``
#: when its step raised - every file of that step (a SQL Server log is a step of its own).
#: ``skipped`` (0.39.0): a log SQL Server refused that the restore passed over and still reached its
#: end - Msg 4326, a log that ends before the database's restore point (a log taken just before the
#: full holds nothing it needs), or Msg 4305, a log that begins after it when a LATER log of the same
#: database then went in (a file out of the chain, not a gap). Its ``error_text`` says which. Neither
#: ``failed`` - nothing broke, and a restore that worked would show a failed file every night - nor
#: ``planned``, which reads as never reached.
CHAIN_RESULTS = ("planned", "applied", "skipped", "failed")
#: The restore steps a chain file is applied by - the ``common.cli`` command names.
CHAIN_STEPS = ("restore-full", "restore-diff", "restore-log")

_NOW = "(strftime('%Y-%m-%dT%H:%M:%SZ','now'))"


def _av_columns() -> str:
    return f"""
    av_scan_status VARCHAR(4000) NULL CHECK (av_scan_status IS NULL OR {I.check_list('av_scan_status', I.AV_SCAN_STATUSES)}),
    av_scanned_at TIMESTAMPTZ NULL,
    av_scan_tool VARCHAR(4000) NULL,
    av_scan_tool_version VARCHAR(4000) NULL,
    av_scan_signature_version VARCHAR(4000) NULL,
    av_scan_server_id VARCHAR(4000) NULL,
    av_scan_result_text TEXT NULL,"""


def _named_check(table: str, column: str, allowed: tuple[str, ...]) -> str:
    """A list CHECK by a name of ours, not the backend's. A column CHECK is named by PostgreSQL
    (``<table>_<column>_check``) and cannot be widened in place. Every list CHECK of WIDENED_CHECKS is
    declared by this name in the CREATE TABLE, so a new table is built whole; :func:`_migrate` adds one
    an older table lacks and never drops one (2.3) - a list that grows is changed by hand."""
    return f"CONSTRAINT ck_{table}_{column} CHECK ({I.check_list(column, allowed)}),"


#: backup_files' repository copy - one list for the CREATE and for the migration
#: that adds them to a catalog made before them (CATALOG_SCHEMA_VERSION 2). NULL offload_state: the
#: entry does not offload. No FK on offload_run_id, as on last_restore_run_id: restore_runs is
#: created after this table.
OFFLOAD_COLUMNS = (
    # Its list CHECK is a named one (WIDENED_CHECKS): the list grew once already (expired, schema 3).
    ("offload_state", "VARCHAR(4000) NULL"),
    ("offload_server_id", "VARCHAR(4000) NULL"),
    ("offload_path", "VARCHAR(4000) NULL"),
    ("offload_run_id", "INTEGER NULL"),
    ("offload_attempted_at", "TIMESTAMPTZ NULL"),
    ("offload_verified_at", "TIMESTAMPTZ NULL"),
    ("offload_error", "TEXT NOT NULL DEFAULT ''"),
    ("source_deleted_at", "TIMESTAMPTZ NULL"),
    # When the repository's retention removed the copy (offload_state expired, schema 3).
    ("offload_expired_at", "TIMESTAMPTZ NULL"),
)

#: The rules the repository copy is held to BY THE DATABASE, as table constraints: one list for the
#: CREATE and for the migration. ``(table, name, check, validate)`` - ``validate`` False adds it NOT
#: VALID on PostgreSQL (held for every new row, not re-proven over rows written before the rule).
ADDED_CONSTRAINTS = (
    # "verified" names the copy: where it is, which run proved it, when.
    ("backup_files", "ck_backup_files_offload_verified",
     "offload_state IS NULL OR offload_state <> 'verified' OR (offload_server_id IS NOT NULL "
     "AND offload_path IS NOT NULL AND offload_run_id IS NOT NULL AND offload_verified_at IS NOT NULL)", True),
    # The scenario's first principle: never delete an original before its copy is verified. A released
    # file's copy may later reach its own retention on the repository: expired, once verified.
    ("backup_files", "ck_backup_files_source_deleted_after_copy",
     "source_deleted_at IS NULL OR (offload_state IN ('verified', 'expired') AND offload_verified_at IS NOT NULL)",
     True),
    ("backup_files", "ck_backup_files_offload_expired",
     "offload_state IS NULL OR offload_state <> 'expired' OR (offload_expired_at IS NOT NULL "
     "AND offload_verified_at IS NOT NULL)", True),
    # A staged copy recorded deleted was deleted by its facts - gone, and it matched when it went.
    ("restore_run_files", "ck_restore_run_files_target_deleted",
     "target_deleted_at IS NULL OR (target_on_disk = FALSE AND target_checksum_matches = TRUE)", True),
    # A proven copy has its source's size, when both were read.
    ("restore_run_files", "ck_restore_run_files_size",
     "verdict NOT IN ('match', 'copied', 'recopied') OR size_target_bytes IS NULL "
     "OR size_source_bytes IS NULL OR size_target_bytes = size_source_bytes", False),
)

#: Column CHECKs that became named ones when their list grew (version 2): ``(table, column, allowed)``.
WIDENED_CHECKS = (
    ("restore_runs", "action", I.RUN_ACTIONS),
    ("backup_file_checks", "checked_by", I.CHECKED_BY),
    ("backup_file_checks", "location", I.CHECK_LOCATIONS),
    ("backup_files", "offload_state", I.OFFLOAD_STATES),
    # Version 9 (0.39.0): ``skipped``. The live store holds the table with version 8's column CHECK
    # (restores in a lab wrote it); a SQLite catalog never had version 8 outside this tree's
    # tests - no wheel shipped it - so its table is made with the named CHECK from the start.
    ("restore_chain_files", "result", CHAIN_RESULTS),
    # Version 12 (2.1.0): ``interrupted``. A SQLite catalog made before keeps its column CHECK and
    # refuses it: the sweep then closes the run and leaves its files ``copying`` (and says so).
    ("restore_run_files", "verdict", I.RUN_FILE_VERDICTS),
    # Version 13: the Oracle export dumps. A SQLite catalog made before keeps its column CHECK and
    # refuses such a row by that constraint's name - none exists outside this tree's tests.
    ("backup_files", "file_type", I.FILE_TYPES),
    # Version 20: ``damaged``. A PostgreSQL store made before holds the column CHECK backup_files_state_check,
    # and its start stops until `db.cli widen-catalog-check` replaces it (never dropped by the code - 2.3); a
    # SQLite catalog made before keeps its column CHECK and refuses a damaged row by name.
    ("backup_files", "state", I.BACKUP_FILE_STATES),
    ("backup_file_checks", "file_type", I.FILE_TYPES),
    ("copy_attempts", "file_type", I.FILE_TYPES),
    ("restore_run_files", "file_type", I.FILE_TYPES),
    # Version 21: the two backup moments. A PostgreSQL store made before holds the column CHECK
    # catalog_corrections_column_name_check, and its start stops until `db.cli widen-catalog-check` replaces it; a
    # SQLite catalog made before keeps it, and a time correction is refused there by name (time_corrections_refused).
    ("catalog_corrections", "column_name", CORRECTED_COLUMNS),
)

#: Columns a later catalog version makes NULL that an earlier one made NOT NULL: ``(table, column)``. The start never
#: relaxes one itself (2.3 - the code never drops or changes a stored rule on its own): a PostgreSQL store still
#: holding the NOT NULL stops the start, naming ``widen-catalog-check --name <table>_<column>_not_null``.
#: catalog_corrections.old_value (21): a time correction's row held no value before it.
RELAXED_COLUMNS = (("catalog_corrections", "old_value"),)


def widened_rules() -> tuple[tuple[str, str, tuple[str, ...]], ...]:
    """Every list CHECK by a name of ours that ``widen-catalog-check`` replaces: the catalog's and the store's own
    (:data:`dbabrain.db.store_schema.STORE_WIDENED_CHECKS`) - one mechanism, one command."""
    return (*WIDENED_CHECKS, *STORE_WIDENED_CHECKS)


def relaxed_names() -> dict[str, tuple[str, str]]:
    """``<table>_<column>_not_null`` -> ``(table, column)`` - PostgreSQL 18's own name for such a NOT NULL."""
    return {f"{table}_{column}_not_null": (table, column) for table, column in RELAXED_COLUMNS}


def _offload_columns() -> str:
    return "".join(f"\n    {name} {sql}," for name, sql in OFFLOAD_COLUMNS)


#: A file's chain coordinates (2.1.0): decimal digits, read as integers by
#: :mod:`dbabrain.lib.chain_coordinates` - SQL Server's numeric(25,0) LSN is wider than a 64-bit integer and the
#: store's NUMERIC is read back as a float. NULL: not known (a row catalogued before them, a file its engine gave
#: none for) - it has no place in a chain: a chain that needs it stops there and names it until
#: ``catalog-chain-coordinates`` fills it (never read by the order the backups ended in).
CHAIN_COLUMNS = tuple((name, "VARCHAR(40) NULL") for name in chain_coordinates.COLUMNS)


def _chain_columns() -> str:
    return "".join(f"\n    {name} {sql}," for name, sql in CHAIN_COLUMNS)


def _added_constraints(table: str) -> str:
    named = "".join(f"\n    {_named_check(owner, column, allowed)}"
                    for owner, column, allowed in WIDENED_CHECKS
                    if owner == table and owner == "backup_files")
    return named + "".join(f"\n    CONSTRAINT {name} CHECK ({check}),"
                           for owner, name, check, _validate in ADDED_CONSTRAINTS if owner == table)


def _checksum(column: str, *, nullable: bool) -> str:
    # The length is the algorithm's; one algorithm today, so the CHECK says 64.
    length = I.CHECKSUM_LENGTH[I.SHA256]
    null = "NULL" if nullable else "NOT NULL"
    guard = f"{column} IS NULL OR length({column}) = {length}" if nullable else f"length({column}) = {length}"
    return f"{column} VARCHAR(4000) {null} CHECK ({guard}),"


SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS backup_runs
(
    backup_run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    backup_id VARCHAR(4000) NOT NULL,
    job_run_id INTEGER NULL,
    server_id VARCHAR(4000) NOT NULL,
    engine VARCHAR(4000) NOT NULL CHECK ({I.check_list('engine', I.ENGINES)}),
    -- NULL when the run wrote no file: no database due, no new archivelog.
    level VARCHAR(4000) NULL CHECK (level IS NULL OR {I.check_list('level', I.BACKUP_LEVELS)}),
    node_host VARCHAR(4000) NOT NULL DEFAULT '',
    app_version VARCHAR(4000) NOT NULL DEFAULT '',
    started_at TIMESTAMPTZ NOT NULL,
    ended_at TIMESTAMPTZ NULL,
    status VARCHAR(4000) NOT NULL DEFAULT 'RUNNING' CHECK ({I.check_list('status', I.BACKUP_RUN_STATUSES)}),
    files_count INTEGER NOT NULL DEFAULT 0 CHECK (files_count >= 0),
    bytes_total INTEGER NOT NULL DEFAULT 0 CHECK (bytes_total >= 0),
    engine_verify VARCHAR(4000) NULL CHECK (engine_verify IS NULL OR {I.check_list('engine_verify', I.ENGINE_VERIFY_RESULTS)}),
    engine_verify_text VARCHAR(4000) NOT NULL DEFAULT '',
    error_text TEXT NOT NULL DEFAULT '',
    -- The retention the run's job states, as configured, and its point-in-time reach in seconds
    -- (NULL with a retention stated: kept, no limit by age) - so a page reads it here.
    retention_json JSON NULL,
    pitr_reach_seconds INTEGER NULL,
    -- An Oracle run's RMAN chain, asked of the source after it: its piece names, or why none.
    rman_chain_json JSON NULL,
    redo_threads_json JSON NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT {_NOW},
    CONSTRAINT uq_backup_runs UNIQUE (backup_id, started_at)
);

CREATE INDEX IF NOT EXISTS ix_backup_runs_server ON backup_runs (server_id, started_at DESC);

CREATE TABLE IF NOT EXISTS backup_files
(
    file_id INTEGER PRIMARY KEY AUTOINCREMENT,
    backup_run_id INTEGER NULL,
    backup_id VARCHAR(4000) NOT NULL DEFAULT '',
    job_run_id INTEGER NULL,
    server_id VARCHAR(4000) NOT NULL,
    database_name VARCHAR(4000) NOT NULL DEFAULT '',
    engine VARCHAR(4000) NOT NULL CHECK ({I.check_list('engine', I.ENGINES)}),
    file_name VARCHAR(4000) NOT NULL,
    file_type VARCHAR(4000) NOT NULL,
    file_path VARCHAR(4000) NOT NULL,
    file_folder VARCHAR(4000) NOT NULL DEFAULT '',
    -- The path on the server itself. file_path is where the ENGINE wrote it - inside its container
    -- when it runs in one; host_path is the same file through the container's mount, the path a
    -- person or a copy on that server uses. Equal without a container; '' for a file in no mount.
    host_path VARCHAR(4000) NOT NULL DEFAULT '',
    container_name VARCHAR(4000) NOT NULL DEFAULT '',
    backup_started_at TIMESTAMPTZ NULL,
    backup_ended_at TIMESTAMPTZ NULL,
    size_bytes INTEGER NULL CHECK (size_bytes IS NULL OR size_bytes >= 0),
    mtime_utc TIMESTAMPTZ NULL,
    checksum_algo VARCHAR(4000) NOT NULL DEFAULT 'sha256' CHECK ({I.check_list('checksum_algo', I.ALGORITHMS)}),
    {_checksum('checksum_after_backup', nullable=True)}
    engine_verify VARCHAR(4000) NULL CHECK (engine_verify IS NULL OR {I.check_list('engine_verify', I.ENGINE_VERIFY_RESULTS)}),
    engine_verify_text VARCHAR(4000) NOT NULL DEFAULT '',
    chain_parent_file_id INTEGER NULL,
    chain_position INTEGER NULL CHECK (chain_position IS NULL OR chain_position >= 1),
    engine_meta_json JSON NOT NULL DEFAULT '{{}}',
    encrypted BOOLEAN NULL,
    cert_thumbprint VARCHAR(4000) NOT NULL DEFAULT '',
    verdict VARCHAR(4000) NOT NULL CHECK ({I.check_list('verdict', I.BACKUP_FILE_VERDICTS)}),
    -- Its list CHECK is a named one (WIDENED_CHECKS): the list grew (damaged, schema 20).
    state VARCHAR(4000) NOT NULL DEFAULT 'present',
    -- The two answers a person asks of a backup: is it still there, and is it still the same bytes
    -- the backup wrote. 1 / 0 as of last_checked_at; NULL = not known (never checked, or no hash).
    on_disk BOOLEAN NULL,
    checksum_matches BOOLEAN NULL,
    {_checksum('checksum_last_check', nullable=True)}
    last_checked_at TIMESTAMPTZ NULL,
    last_check_result VARCHAR(4000) NULL CHECK (last_check_result IS NULL OR {I.check_list('last_check_result', I.CHECK_RESULTS)}),
    baseline VARCHAR(4000) NOT NULL DEFAULT 'backup' CHECK ({I.check_list('baseline', I.BASELINES)}),{_av_columns()}
    -- The last restore or copy that USED this file: when, on which server_id and target_id, with what
    -- result. The source is this row's server_id. Set by the store whenever that run or its file row
    -- changes (_mark_used), so the result follows the run to its end; NULL = never used. Every use,
    -- not only the last, is a restore_run_files row. No FK: restore_runs is created after this table;
    -- the store writes the id from that table.
    last_restore_run_id INTEGER NULL,
    -- sha256 of this row's own fields and the entry's previous row_hash: a hash chain.
    row_hash VARCHAR(4000) NULL,
    -- When a later pass took the first checksum its run's hash step could not; NULL when the run took it.
    checksum_taken_late_at TIMESTAMPTZ NULL,
    -- How many seconds after its backup ended that late checksum was taken: the time nothing proved it.
    checksum_late_gap_seconds INTEGER NULL,
    -- What removed a pruned file: the retention window of its type, or the offload's release.
    pruned_by VARCHAR(4000) NULL,
    -- A damaged file (schema 20): when the scrub found its bytes unreadable on its server, and the host's words.
    damaged_at TIMESTAMPTZ NULL,
    damaged_why VARCHAR(4000) NULL,
    last_restore_at TIMESTAMPTZ NULL,
    last_restore_action VARCHAR(4000) NULL CHECK (last_restore_action IS NULL OR {I.check_list('last_restore_action', I.RESTORE_ACTIONS)}),
    last_restore_target_server_id VARCHAR(4000) NULL,
    last_restore_result VARCHAR(4000) NULL CHECK (last_restore_result IS NULL OR {I.check_list('last_restore_result', I.RESTORE_PHASES)}),
    last_restore_verdict VARCHAR(4000) NULL CHECK (last_restore_verdict IS NULL OR {I.check_list('last_restore_verdict', I.RUN_FILE_VERDICTS)}),{_offload_columns()}{_chain_columns()}
    created_at TIMESTAMPTZ NOT NULL DEFAULT {_NOW},
    updated_at TIMESTAMPTZ NOT NULL DEFAULT {_NOW},
    -- A file the run could not hash is recorded as such, never with an invented checksum.
    CONSTRAINT ck_backup_files_hashed CHECK (checksum_after_backup IS NOT NULL OR verdict = 'hash_failed'),
    -- Every file states its size in bytes; one whose size could not be read says so in its verdict.
    CONSTRAINT ck_backup_files_sized CHECK (size_bytes IS NOT NULL OR verdict IN ('hash_failed', 'size_failed')),{_added_constraints('backup_files')}
    CONSTRAINT fk_backup_files_run FOREIGN KEY (backup_run_id) REFERENCES backup_runs (backup_run_id),
    CONSTRAINT fk_backup_files_chain_parent FOREIGN KEY (chain_parent_file_id) REFERENCES backup_files (file_id)
);

-- Partial: a pruned file's row stays, and a later file at the same path is not refused for it.
CREATE UNIQUE INDEX IF NOT EXISTS ux_backup_files_path
    ON backup_files (server_id, file_path) WHERE state <> 'pruned';
CREATE INDEX IF NOT EXISTS ix_backup_files_server_db
    ON backup_files (server_id, database_name, backup_ended_at DESC);
CREATE INDEX IF NOT EXISTS ix_backup_files_run ON backup_files (backup_run_id);
CREATE INDEX IF NOT EXISTS ix_backup_files_last_restore ON backup_files (last_restore_run_id);
CREATE INDEX IF NOT EXISTS ix_backup_files_last_checked ON backup_files (state, last_checked_at);

CREATE TABLE IF NOT EXISTS backup_file_checks
(
    check_id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id INTEGER NOT NULL,
    server_id VARCHAR(4000) NOT NULL,
    database_name VARCHAR(4000) NOT NULL DEFAULT '',
    file_name VARCHAR(4000) NOT NULL,
    file_type VARCHAR(4000) NOT NULL,
    file_path VARCHAR(4000) NOT NULL,
    checked_at TIMESTAMPTZ NOT NULL,
    checked_by VARCHAR(4000) NOT NULL,
    by_run_id VARCHAR(4000) NOT NULL DEFAULT '',
    location VARCHAR(4000) NOT NULL DEFAULT 'source',
    checksum_algo VARCHAR(4000) NOT NULL DEFAULT 'sha256' CHECK ({I.check_list('checksum_algo', I.ALGORITHMS)}),
    {_checksum('checksum_after_backup', nullable=True)}
    {_checksum('checksum_now', nullable=True)}
    size_now INTEGER NULL CHECK (size_now IS NULL OR size_now >= 0),
    result VARCHAR(4000) NULL CHECK (result IS NULL OR {I.check_list('result', I.CHECK_RESULTS)}),{_av_columns()}
    created_at TIMESTAMPTZ NOT NULL DEFAULT {_NOW},
    -- A hash check has a result; only a virus scan's row may leave it empty.
    CONSTRAINT ck_backup_file_checks_result CHECK (result IS NOT NULL OR checked_by = 'av_scan'),
    {_named_check('backup_file_checks', 'checked_by', I.CHECKED_BY)}
    {_named_check('backup_file_checks', 'file_type', I.FILE_TYPES)}
    {_named_check('backup_file_checks', 'location', I.CHECK_LOCATIONS)}
    CONSTRAINT uq_backup_file_checks UNIQUE (file_id, checked_at, location, checked_by),
    CONSTRAINT fk_backup_file_checks_file FOREIGN KEY (file_id) REFERENCES backup_files (file_id)
);

CREATE INDEX IF NOT EXISTS ix_backup_file_checks_server ON backup_file_checks (server_id, checked_at DESC);

CREATE TABLE IF NOT EXISTS restore_runs
(
    restore_run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    action VARCHAR(4000) NOT NULL,
    restore_id VARCHAR(4000) NOT NULL DEFAULT '',
    job_run_id INTEGER NULL,
    source_server_id VARCHAR(4000) NOT NULL,
    target_server_id VARCHAR(4000) NOT NULL,
    target_folder VARCHAR(4000) NOT NULL DEFAULT '',
    -- The moment the restore was asked to reach, UTC. A restore asked for the newest its backups hold
    -- records the moment it was asked, and latest (2.0.0: it held the word LATEST until then).
    point_in_time TIMESTAMPTZ NOT NULL,
    latest BOOLEAN NOT NULL DEFAULT FALSE,
    tier VARCHAR(4000) NULL,
    node_host VARCHAR(4000) NOT NULL DEFAULT '',
    -- Which process owns the run while it is open (2.1.0), as run_claim writes on job_runs: its pid on
    -- node_host, the node's identity, the process's start marker. NULL on rows made before.
    claim_pid INTEGER NULL,
    claim_node VARCHAR(4000) NULL,
    claim_started VARCHAR(4000) NULL,
    app_version VARCHAR(4000) NOT NULL DEFAULT '',
    started_at TIMESTAMPTZ NOT NULL,
    ended_at TIMESTAMPTZ NULL,
    phase VARCHAR(4000) NOT NULL DEFAULT 'planning' CHECK ({I.check_list('phase', I.RESTORE_PHASES)}),
    chain_files INTEGER NOT NULL DEFAULT 0 CHECK (chain_files >= 0),
    files_matched INTEGER NOT NULL DEFAULT 0 CHECK (files_matched >= 0),
    files_recopied INTEGER NOT NULL DEFAULT 0 CHECK (files_recopied >= 0),
    copy_max_retry INTEGER NOT NULL CHECK (copy_max_retry BETWEEN 0 AND {I.MAX_COPY_MAX_RETRY}),
    refused_reason TEXT NOT NULL DEFAULT '',
    databases_ok INTEGER NULL,
    databases_failed INTEGER NULL,
    error_text TEXT NOT NULL DEFAULT '',
    -- What the TARGET recorded of each restored database, read back after the restore (0.39.0): the
    -- name it landed under, its state, where the restore stopped and the last backup applied.
    landed_json JSON NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT {_NOW},
    {_named_check('restore_runs', 'action', I.RUN_ACTIONS)}
    CONSTRAINT uq_restore_runs UNIQUE (restore_id, source_server_id, target_server_id, started_at)
);

CREATE INDEX IF NOT EXISTS ix_restore_runs_source ON restore_runs (source_server_id, started_at DESC);
CREATE INDEX IF NOT EXISTS ix_restore_runs_target ON restore_runs (target_server_id, started_at DESC);

CREATE TABLE IF NOT EXISTS restore_run_files
(
    run_file_id INTEGER PRIMARY KEY AUTOINCREMENT,
    restore_run_id INTEGER NOT NULL,
    file_id INTEGER NULL,
    source_server_id VARCHAR(4000) NOT NULL,
    target_server_id VARCHAR(4000) NOT NULL,
    database_name VARCHAR(4000) NOT NULL DEFAULT '',
    engine VARCHAR(4000) NOT NULL DEFAULT '' CHECK (engine = '' OR {I.check_list('engine', I.ENGINES)}),
    file_name VARCHAR(4000) NOT NULL,
    file_type VARCHAR(4000) NOT NULL,
    source_path VARCHAR(4000) NOT NULL,
    target_path VARCHAR(4000) NOT NULL,
    -- Each side's path on that server itself (through a container's mount), as on backup_files.
    source_host_path VARCHAR(4000) NOT NULL DEFAULT '',
    target_host_path VARCHAR(4000) NOT NULL DEFAULT '',
    backup_taken_at TIMESTAMPTZ NULL,
    chain_position INTEGER NULL CHECK (chain_position IS NULL OR chain_position >= 1),
    -- Is the file still on disk, and do its bytes still hash to the checksum dbabrain STORED -
    -- checksum_after_backup, or the source's hash at the copy when no backup recorded it - on the
    -- source server and on the target. 1 / 0 as of each side's checked_at; NULL = not known.
    source_on_disk BOOLEAN NULL,
    source_checksum_matches BOOLEAN NULL,
    source_checked_at TIMESTAMPTZ NULL,
    target_on_disk BOOLEAN NULL,
    target_checksum_matches BOOLEAN NULL,
    target_checked_at TIMESTAMPTZ NULL,
    -- When dbabrain deleted the staged copy on the target after the restore was verified: its size and
    -- sha256 held to the catalog's where it lay, deleted, its absence read back. NULL: not deleted by a
    -- verified delete - still there, gone on its own (target_on_disk 0), or never staged plain.
    target_deleted_at TIMESTAMPTZ NULL,
    size_source_bytes INTEGER NULL CHECK (size_source_bytes IS NULL OR size_source_bytes >= 0),
    size_target_bytes INTEGER NULL CHECK (size_target_bytes IS NULL OR size_target_bytes >= 0),
    checksum_algo VARCHAR(4000) NOT NULL DEFAULT 'sha256' CHECK ({I.check_list('checksum_algo', I.ALGORITHMS)}),
    {_checksum('checksum_after_backup', nullable=True)}
    {_checksum('checksum_source_before_copy', nullable=True)}
    {_checksum('checksum_target_before_copy', nullable=True)}
    {_checksum('checksum_target_after_copy', nullable=True)}
    copy_attempts INTEGER NOT NULL DEFAULT 0 CHECK (copy_attempts >= 0),
    copy_max_retry INTEGER NOT NULL CHECK (copy_max_retry BETWEEN 0 AND {I.MAX_COPY_MAX_RETRY}),
    copy_started_at TIMESTAMPTZ NULL,
    copy_ended_at TIMESTAMPTZ NULL,
    verdict VARCHAR(4000) NOT NULL DEFAULT 'copying',{_av_columns()}
    created_at TIMESTAMPTZ NOT NULL DEFAULT {_NOW},
    updated_at TIMESTAMPTZ NOT NULL DEFAULT {_NOW},
    -- No copy without the source's own hash, unless the source was not there to hash - or the file
    -- was already on the target and is held to the checksum its backup recorded instead (a match
    -- proven against the catalog, the source not read again).
    CONSTRAINT ck_restore_run_files_source CHECK (
        checksum_source_before_copy IS NOT NULL OR verdict = 'source_missing'
        OR (verdict = 'match' AND checksum_after_backup IS NOT NULL)),
    -- "Proven" means the copy's hash IS the source's - or, read against the catalog, the backup's:
    -- held by the store, not by each writer.
    CONSTRAINT ck_restore_run_files_proven CHECK (
        verdict NOT IN ('match', 'copied', 'recopied')
        OR (checksum_target_after_copy IS NOT NULL
            AND checksum_target_after_copy = COALESCE(checksum_source_before_copy, checksum_after_backup))),
    CONSTRAINT ck_restore_run_files_attempts CHECK (copy_attempts <= copy_max_retry + 1),{_added_constraints('restore_run_files')}
    {_named_check('restore_run_files', 'verdict', I.RUN_FILE_VERDICTS)}
    {_named_check('restore_run_files', 'file_type', I.FILE_TYPES)}
    CONSTRAINT uq_restore_run_files UNIQUE (restore_run_id, source_path),
    CONSTRAINT fk_restore_run_files_run FOREIGN KEY (restore_run_id) REFERENCES restore_runs (restore_run_id),
    CONSTRAINT fk_restore_run_files_file FOREIGN KEY (file_id) REFERENCES backup_files (file_id)
);

CREATE INDEX IF NOT EXISTS ix_restore_run_files_source
    ON restore_run_files (source_server_id, database_name, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_restore_run_files_file ON restore_run_files (file_id);

CREATE TABLE IF NOT EXISTS copy_attempts
(
    attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_file_id INTEGER NOT NULL,
    attempt_no INTEGER NOT NULL CHECK (attempt_no >= 1 AND attempt_no <= {I.MAX_COPY_MAX_RETRY + 1}),
    source_server_id VARCHAR(4000) NOT NULL,
    target_server_id VARCHAR(4000) NOT NULL,
    file_name VARCHAR(4000) NOT NULL,
    file_type VARCHAR(4000) NOT NULL,
    source_path VARCHAR(4000) NOT NULL,
    target_path VARCHAR(4000) NOT NULL,
    source_host_path VARCHAR(4000) NOT NULL DEFAULT '',
    target_host_path VARCHAR(4000) NOT NULL DEFAULT '',
    started_at TIMESTAMPTZ NOT NULL,
    ended_at TIMESTAMPTZ NULL,
    bytes_copied INTEGER NULL CHECK (bytes_copied IS NULL OR bytes_copied >= 0),
    copy_engine VARCHAR(4000) NOT NULL DEFAULT '',
    {_checksum('checksum_source_before_copy', nullable=False)}
    {_checksum('checksum_target_after_copy', nullable=True)}
    size_target_after_copy INTEGER NULL CHECK (size_target_after_copy IS NULL OR size_target_after_copy >= 0),
    result VARCHAR(4000) NOT NULL CHECK ({I.check_list('result', I.ATTEMPT_RESULTS)}),
    error_text TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT {_NOW},
    CONSTRAINT ck_copy_attempts_match CHECK (
        result <> 'match' OR checksum_target_after_copy = checksum_source_before_copy),
    {_named_check('copy_attempts', 'file_type', I.FILE_TYPES)}
    CONSTRAINT uq_copy_attempts UNIQUE (run_file_id, attempt_no),
    CONSTRAINT fk_copy_attempts_run_file FOREIGN KEY (run_file_id) REFERENCES restore_run_files (run_file_id)
);

CREATE TABLE IF NOT EXISTS restore_chain_files
(
    chain_file_id INTEGER PRIMARY KEY AUTOINCREMENT,
    restore_run_id INTEGER NOT NULL,
    -- The order the restore applied its files in, across the whole run: 1, 2, 3 ...
    position INTEGER NOT NULL CHECK (position >= 1),
    source_server_id VARCHAR(4000) NOT NULL,
    target_server_id VARCHAR(4000) NOT NULL,
    -- The database the backup holds, and the name it was restored as (the same, unless the entry
    -- maps it to another). '' for an engine whose backup is the whole instance.
    database_name VARCHAR(4000) NOT NULL DEFAULT '',
    restored_as VARCHAR(4000) NOT NULL DEFAULT '',
    step VARCHAR(4000) NOT NULL CHECK ({I.check_list('step', CHAIN_STEPS)}),
    -- The catalogued backup file, when the catalog knows it by its server and name. No file is
    -- invented for one it does not know: the name and path below are then all that is held.
    file_id INTEGER NULL,
    file_name VARCHAR(4000) NOT NULL,
    file_type VARCHAR(4000) NOT NULL DEFAULT '',
    -- The path the target's engine read it at.
    file_path VARCHAR(4000) NOT NULL,
    -- The backup's own end as its header states it - the SOURCE's clock.
    backup_ended_at TIMESTAMPTZ NULL,
    with_recovery BOOLEAN NOT NULL DEFAULT FALSE,
    -- The moment the step was told to stop at, on the file that carries it; the source's clock.
    stopat TIMESTAMPTZ NULL,
    result VARCHAR(4000) NOT NULL DEFAULT 'planned',
    error_text TEXT NOT NULL DEFAULT '',
    applied_at TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT {_NOW},
    updated_at TIMESTAMPTZ NOT NULL DEFAULT {_NOW},
    {_named_check('restore_chain_files', 'result', CHAIN_RESULTS)}
    CONSTRAINT uq_restore_chain_files UNIQUE (restore_run_id, position),
    CONSTRAINT fk_restore_chain_files_run FOREIGN KEY (restore_run_id) REFERENCES restore_runs (restore_run_id),
    CONSTRAINT fk_restore_chain_files_file FOREIGN KEY (file_id) REFERENCES backup_files (file_id)
);

CREATE INDEX IF NOT EXISTS ix_restore_chain_files_file ON restore_chain_files (file_id);
CREATE INDEX IF NOT EXISTS ix_restore_chain_files_source
    ON restore_chain_files (source_server_id, database_name, created_at DESC);

CREATE TABLE IF NOT EXISTS catalog_corrections
(
    correction_id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id INTEGER NOT NULL,
    -- Its list CHECK is a named one (WIDENED_CHECKS): the list grew (the two backup moments, schema 21).
    column_name VARCHAR(4000) NOT NULL,
    -- The value the row held before, and the one it holds after. The first correction of a column holds
    -- the value the row was written with: the row hash chain is recomputed over it. NULL (schema 21): the row
    -- was written with none - a backup moment given later from the source's own record.
    old_value VARCHAR(4000) NULL,
    new_value VARCHAR(4000) NOT NULL,
    how VARCHAR(4000) NOT NULL CHECK ({I.check_list('how', CORRECTION_HOW)}),
    -- The tables whose rows took the new value, with how many: 'backup_files=1,restore_run_files=2'.
    tables_changed VARCHAR(4000) NOT NULL DEFAULT '',
    reason TEXT NOT NULL,
    corrected_by VARCHAR(4000) NOT NULL,
    app_version VARCHAR(4000) NOT NULL DEFAULT '',
    corrected_at TIMESTAMPTZ NOT NULL DEFAULT {_NOW},
    {_named_check('catalog_corrections', 'column_name', CORRECTED_COLUMNS)}
    CONSTRAINT ck_catalog_corrections_changes CHECK (old_value <> new_value),
    CONSTRAINT fk_catalog_corrections_file FOREIGN KEY (file_id) REFERENCES backup_files (file_id)
);

CREATE INDEX IF NOT EXISTS ix_catalog_corrections_file ON catalog_corrections (file_id, correction_id);

CREATE TABLE IF NOT EXISTS run_corrections
(
    run_correction_id INTEGER PRIMARY KEY AUTOINCREMENT,
    -- The run corrected: one of the two, each held by its key - a run row is no backup file, so it has a
    -- table of its own beside catalog_corrections rather than a file_id it does not have.
    backup_run_id INTEGER NULL,
    restore_run_id INTEGER NULL,
    column_name VARCHAR(4000) NOT NULL,
    -- The value the row held before - kept readable here, the row itself holds the new one - and the new.
    old_value VARCHAR(4000) NOT NULL,
    new_value VARCHAR(4000) NOT NULL,
    -- What in the store proves the new value: the rows and the values it was read from.
    proof TEXT NOT NULL,
    -- The tables whose rows took it, with how many: 'restore_runs=1,backup_files=409'.
    tables_changed VARCHAR(4000) NOT NULL DEFAULT '',
    reason TEXT NOT NULL,
    corrected_by VARCHAR(4000) NOT NULL,
    app_version VARCHAR(4000) NOT NULL DEFAULT '',
    corrected_at TIMESTAMPTZ NOT NULL DEFAULT {_NOW},
    CONSTRAINT ck_run_corrections_one_run CHECK ((backup_run_id IS NULL) <> (restore_run_id IS NULL)),
    CONSTRAINT ck_run_corrections_column CHECK (
        (backup_run_id IS NOT NULL AND {I.check_list('column_name', RUN_CORRECTABLE['backup_runs'][1])})
        OR (restore_run_id IS NOT NULL AND {I.check_list('column_name', RUN_CORRECTABLE['restore_runs'][1])})),
    CONSTRAINT ck_run_corrections_changes CHECK (old_value <> new_value),
    CONSTRAINT fk_run_corrections_backup_run FOREIGN KEY (backup_run_id) REFERENCES backup_runs (backup_run_id),
    CONSTRAINT fk_run_corrections_restore_run FOREIGN KEY (restore_run_id) REFERENCES restore_runs (restore_run_id)
);

CREATE INDEX IF NOT EXISTS ix_run_corrections_backup_run ON run_corrections (backup_run_id);
CREATE INDEX IF NOT EXISTS ix_run_corrections_restore_run ON run_corrections (restore_run_id);

-- The rows written before the catalog signed (27): signed once, by data_signing_runs' one row - its snapshot of the
-- highest id of each table, what it signed, what it signed as found, what it refused - and each refusal named in
-- data_signing_refusals: a refused row stays refused, restorable with the engine's own tools only.
CREATE TABLE IF NOT EXISTS data_signing_runs
(
    signing_run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    -- Once per node: a second run is refused naming the first.
    one_run INTEGER NOT NULL DEFAULT 1 CHECK (one_run = 1),
    dkid VARCHAR(40) NOT NULL,
    started_at TIMESTAMPTZ NOT NULL,
    ended_at TIMESTAMPTZ NOT NULL,
    snapshot_json JSON NOT NULL,
    counts_json JSON NOT NULL,
    by_whom VARCHAR(4000) NOT NULL,
    app_version VARCHAR(4000) NOT NULL DEFAULT '',
    CONSTRAINT uq_data_signing_runs_one UNIQUE (one_run)
);

CREATE TABLE IF NOT EXISTS data_signing_refusals
(
    refusal_id INTEGER PRIMARY KEY AUTOINCREMENT,
    signing_run_id INTEGER NOT NULL,
    table_name VARCHAR(4000) NOT NULL,
    row_id INTEGER NOT NULL,
    why TEXT NOT NULL,
    CONSTRAINT uq_data_signing_refusals_row UNIQUE (table_name, row_id),
    CONSTRAINT fk_data_signing_refusals_run FOREIGN KEY (signing_run_id) REFERENCES data_signing_runs (signing_run_id)
);

-- The step lists (23): flow_steps.py says what each table is. A row is never deleted: a revision soft-deletes
-- the row it replaces (deleted_at), so a code, a kind's number and a kind's step are unique among the live
-- rows only - partial unique indexes, on both backends.
CREATE TABLE IF NOT EXISTS flow_steps
(
    flow_step_id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(4000) NOT NULL,
    name VARCHAR(4000) NOT NULL,
    step_function VARCHAR(4000) NOT NULL,
    recoverable VARCHAR(4000) NOT NULL CHECK ({FS.check_list('recoverable', FS.allowed('flow_step', 'recoverable'))}),
    recovered_by VARCHAR(4000) NOT NULL CHECK ({FS.check_list('recovered_by', FS.allowed('flow_step', 'recovered_by'))}),
    why_not_recoverable VARCHAR(4000) NOT NULL DEFAULT '',
    -- The entry's fields that switch it off, in order: a JSON list of names, [] for none.
    off_by_json JSON NOT NULL,
    -- seed:<revision> or command:<who> - which revision of the seed, or which operator, wrote the row.
    written_by VARCHAR(4000) NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT {_NOW},
    updated_at TIMESTAMPTZ NOT NULL DEFAULT {_NOW},
    deleted_at TIMESTAMPTZ NULL,
    CONSTRAINT ck_flow_steps_why CHECK ((recoverable = 'no') = (why_not_recoverable <> ''))
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_flow_steps_code ON flow_steps (code) WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS flow_kinds
(
    flow_kind_id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(4000) NOT NULL,
    app VARCHAR(4000) NOT NULL CHECK ({FS.check_list('app', FS.allowed('flow_kind', 'app'))}),
    -- NULL: any engine (copy only).
    engine VARCHAR(4000) NULL,
    -- A backup kind's level - which recover step of a later backup carries its runs on; NULL for a restore.
    level VARCHAR(4000) NULL CHECK (level IS NULL OR {FS.check_list('level', FS.allowed('flow_kind', 'level'))}),
    description TEXT NOT NULL,
    written_by VARCHAR(4000) NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT {_NOW},
    updated_at TIMESTAMPTZ NOT NULL DEFAULT {_NOW},
    deleted_at TIMESTAMPTZ NULL,
    CONSTRAINT ck_flow_kinds_level CHECK ((app = 'backup') = (level IS NOT NULL))
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_flow_kinds_code ON flow_kinds (code) WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS flow_kind_match
(
    flow_kind_match_id INTEGER PRIMARY KEY AUTOINCREMENT,
    flow_kind_id INTEGER NOT NULL,
    field VARCHAR(4000) NOT NULL,
    value VARCHAR(4000) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT {_NOW},
    updated_at TIMESTAMPTZ NOT NULL DEFAULT {_NOW},
    deleted_at TIMESTAMPTZ NULL,
    CONSTRAINT fk_flow_kind_match_kind FOREIGN KEY (flow_kind_id) REFERENCES flow_kinds (flow_kind_id)
);

-- One value per field in a kind: two would make the kind match nothing.
CREATE UNIQUE INDEX IF NOT EXISTS uq_flow_kind_match ON flow_kind_match (flow_kind_id, field) WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS flow_kind_steps
(
    flow_kind_step_id INTEGER PRIMARY KEY AUTOINCREMENT,
    flow_kind_id INTEGER NOT NULL,
    flow_step_id INTEGER NOT NULL,
    number INTEGER NOT NULL CHECK (number >= 0),
    written_by VARCHAR(4000) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT {_NOW},
    updated_at TIMESTAMPTZ NOT NULL DEFAULT {_NOW},
    deleted_at TIMESTAMPTZ NULL,
    CONSTRAINT fk_flow_kind_steps_kind FOREIGN KEY (flow_kind_id) REFERENCES flow_kinds (flow_kind_id),
    CONSTRAINT fk_flow_kind_steps_step FOREIGN KEY (flow_step_id) REFERENCES flow_steps (flow_step_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_flow_kind_steps_number
    ON flow_kind_steps (flow_kind_id, number) WHERE deleted_at IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_flow_kind_steps_step
    ON flow_kind_steps (flow_kind_id, flow_step_id) WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS ix_flow_kind_steps_step ON flow_kind_steps (flow_step_id);

CREATE TABLE IF NOT EXISTS run_steps
(
    run_step_id INTEGER PRIMARY KEY AUTOINCREMENT,
    -- The kind's step as it was when the run started; its code, name and number are copied beside it, so the
    -- row reads on its own and a later revision never changes it.
    flow_kind_step_id INTEGER NOT NULL,
    backup_run_id INTEGER NULL,
    restore_run_id INTEGER NULL,
    -- An offload run that carried out a backup's repository steps.
    carried_by_restore_run_id INTEGER NULL,
    kind_code VARCHAR(4000) NOT NULL,
    step_code VARCHAR(4000) NOT NULL,
    name VARCHAR(4000) NOT NULL,
    number INTEGER NOT NULL CHECK (number >= 0),
    state VARCHAR(4000) NOT NULL DEFAULT 'planned' CHECK ({FS.check_list('state', FS.allowed('run_step', 'state'))}),
    recoverable VARCHAR(4000) NOT NULL CHECK ({FS.check_list('recoverable', FS.allowed('run_step', 'recoverable'))}),
    -- The config field that switched the step off, and the value it holds there.
    off_field VARCHAR(4000) NULL,
    off_value VARCHAR(4000) NULL,
    plan_json JSON NULL,
    result_json JSON NULL,
    error_text TEXT NOT NULL DEFAULT '',
    started_at TIMESTAMPTZ NULL,
    ended_at TIMESTAMPTZ NULL,
    recovered_by_backup_run_id INTEGER NULL,
    recovered_by_restore_run_id INTEGER NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT {_NOW},
    updated_at TIMESTAMPTZ NOT NULL DEFAULT {_NOW},
    CONSTRAINT ck_run_steps_one_run CHECK ((backup_run_id IS NULL) <> (restore_run_id IS NULL)),
    CONSTRAINT ck_run_steps_off CHECK ((state = 'off') = (off_field IS NOT NULL)),
    CONSTRAINT uq_run_steps_backup UNIQUE (backup_run_id, number),
    CONSTRAINT uq_run_steps_restore UNIQUE (restore_run_id, number),
    CONSTRAINT fk_run_steps_kind_step FOREIGN KEY (flow_kind_step_id) REFERENCES flow_kind_steps (flow_kind_step_id),
    CONSTRAINT fk_run_steps_backup_run FOREIGN KEY (backup_run_id) REFERENCES backup_runs (backup_run_id),
    CONSTRAINT fk_run_steps_restore_run FOREIGN KEY (restore_run_id) REFERENCES restore_runs (restore_run_id),
    CONSTRAINT fk_run_steps_carried_by FOREIGN KEY (carried_by_restore_run_id) REFERENCES restore_runs (restore_run_id),
    CONSTRAINT fk_run_steps_recovered_by_backup
        FOREIGN KEY (recovered_by_backup_run_id) REFERENCES backup_runs (backup_run_id),
    CONSTRAINT fk_run_steps_recovered_by_restore
        FOREIGN KEY (recovered_by_restore_run_id) REFERENCES restore_runs (restore_run_id)
);

CREATE INDEX IF NOT EXISTS ix_run_steps_restore_run ON run_steps (restore_run_id, number);
CREATE INDEX IF NOT EXISTS ix_run_steps_open ON run_steps (state, step_code);
CREATE INDEX IF NOT EXISTS ix_run_steps_kind_step ON run_steps (flow_kind_step_id);

CREATE TABLE IF NOT EXISTS flow_seed_loads
(
    flow_seed_load_id INTEGER PRIMARY KEY AUTOINCREMENT,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    app_version VARCHAR(4000) NOT NULL DEFAULT '',
    loaded_at TIMESTAMPTZ NOT NULL,
    -- What the revision wrote, and each operator's row it replaced (a new version's list is followed).
    changes_json JSON NOT NULL,
    replaced_json JSON NOT NULL,
    CONSTRAINT uq_flow_seed_loads UNIQUE (revision)
);
"""


def _check_moment() -> str:
    """A check's time to the microsecond: a restore gate and a scrub can check one file in the same
    second, and the history keys a check by its moment - whole seconds refused the second check."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


#: The checksums - and the sizes in bytes beside them - a run records the first time it reads a file,
#: and never again (*the checksum created the first time - backup, restore - is never updated*). They
#: are the evidence every later check is held to; one that could be rewritten would let a changed
#: backup be "fixed" by recording its new hash or size. A later reading is a row of its own
#: (backup_file_checks, copy_attempts) or a `*_now` / `*_checked_at` column.
FIRST_CHECKSUMS = {
    "backup_files": ("checksum_after_backup", "size_bytes"),
    "restore_run_files": ("checksum_after_backup", "checksum_source_before_copy",
                          "checksum_target_before_copy", "checksum_target_after_copy",
                          "size_source_bytes"),
}
_GUARD_MESSAGE = "a first checksum is never updated, nor a first size - they are what every later check is held to"


def _changed(column: str) -> str:
    # A stored first checksum that the update would replace - by another value, or by NULL.
    return (f"(OLD.{column} IS NOT NULL AND (NEW.{column} IS NULL "
            f"OR NEW.{column} <> OLD.{column}))")


#: The same rule as FIRST_CHECKSUMS, held by the DATABASE (*the first checksum validates every
#: later one, so it may never be changed*). The store class refuses it on its own update path;
#: these refuse it for anything else that can reach the store - a hand-written UPDATE, another
#: tool. One trigger per table, per backend: SQLite's WHEN / RAISE, PostgreSQL's plpgsql. Created
#: after the tables; each statement is sent whole, never split on its semicolons.
FIRST_CHECKSUM_TRIGGERS_SQLITE = tuple(
    f"""CREATE TRIGGER IF NOT EXISTS trg_{table}_first_checksum
BEFORE UPDATE ON {table}
WHEN {' OR '.join(_changed(column) for column in columns)}
BEGIN
    SELECT RAISE(ABORT, '{table}: {_GUARD_MESSAGE}');
END"""
    for table, columns in FIRST_CHECKSUMS.items())

FIRST_CHECKSUM_FUNCTION_POSTGRES = """CREATE OR REPLACE FUNCTION dbabrain_first_checksum_guard()
RETURNS trigger LANGUAGE plpgsql AS $guard$
BEGIN
    IF TG_TABLE_NAME = 'backup_files' THEN
        IF """ + " OR ".join(_changed(column) for column in FIRST_CHECKSUMS["backup_files"]) + """ THEN
            RAISE EXCEPTION 'backup_files: """ + _GUARD_MESSAGE + """';
        END IF;
    ELSIF """ + " OR ".join(_changed(column) for column in FIRST_CHECKSUMS["restore_run_files"]) + """ THEN
        RAISE EXCEPTION 'restore_run_files: """ + _GUARD_MESSAGE + """';
    END IF;
    RETURN NEW;
END
$guard$"""


def _install_first_checksum_guard(conn: Any, backend: str) -> None:
    if backend == backend_mod.POSTGRESQL_BACKEND:
        conn.execute(FIRST_CHECKSUM_FUNCTION_POSTGRES)
        for table in FIRST_CHECKSUMS:
            # Created when missing rather than replaced: CREATE OR REPLACE TRIGGER needs PostgreSQL
            # 14, and nothing here drops one.
            exists = conn.execute(
                "SELECT 1 FROM pg_trigger WHERE tgname = ? AND tgrelid = to_regclass(?)",
                (f"trg_{table}_first_checksum", table)).fetchone()
            if exists is None:
                conn.execute(f"CREATE TRIGGER trg_{table}_first_checksum BEFORE UPDATE ON {table} "
                             "FOR EACH ROW EXECUTE FUNCTION dbabrain_first_checksum_guard()")
        return
    for statement in FIRST_CHECKSUM_TRIGGERS_SQLITE:
        conn.execute(statement)


#: Columns a later version adds to a run table (version 4): the drill's tier, so the reports
#: judge a drill by its own deadline without reading the backup app's configuration.
RUN_COLUMNS = (("restore_runs", "tier", "VARCHAR(4000) NULL"),
               # Version 5: the hash chain of backup_files, per entry.
               ("backup_files", "row_hash", "VARCHAR(4000) NULL"),
               # Version 6: what removed a pruned file.
               ("backup_files", "pruned_by", "VARCHAR(4000) NULL"),
               # Version 7: each run's retention and point-in-time reach.
               ("backup_runs", "retention_json", "JSON NULL"),
               ("backup_runs", "pitr_reach_seconds", "INTEGER NULL"),
               # Version 8 (0.39.0): what the target recorded of where each restored database stopped.
               ("restore_runs", "landed_json", "JSON NULL"),
               # Version 10 (0.40.0): the RMAN chain an Oracle source named after the run.
               ("backup_runs", "rman_chain_json", "JSON NULL"),
               ("backup_runs", "redo_threads_json", "JSON NULL"),
               # Version 11 (2.0.0): whether a restore was asked for the newest moment.
               ("restore_runs", "latest", "BOOLEAN NOT NULL DEFAULT FALSE"),
               # Version 12 (2.1.0): which process owns an open run.
               ("restore_runs", "claim_pid", "INTEGER NULL"),
               ("restore_runs", "claim_node", "VARCHAR(4000) NULL"),
               ("restore_runs", "claim_started", "VARCHAR(4000) NULL"),
               # Version 14 (2.1.0): when the verified delete removed a staged copy on the target.
               ("restore_run_files", "target_deleted_at", "TIMESTAMPTZ NULL"),
               # Version 17 (2.1.0): a file's chain coordinates.
               *(("backup_files", name, sql) for name, sql in CHAIN_COLUMNS),
               # Version 18 (2.2): a first checksum taken by a later pass.
               ("backup_files", "checksum_taken_late_at", "TIMESTAMPTZ NULL"),
               # Version 19: how long after its backup ended that checksum was taken.
               ("backup_files", "checksum_late_gap_seconds", "INTEGER NULL"),
               # Version 20: a damaged file's moment and the host's words.
               ("backup_files", "damaged_at", "TIMESTAMPTZ NULL"),
               ("backup_files", "damaged_why", "VARCHAR(4000) NULL"),
               # Version 26: each signed fact's signature (db.data_signing).
               *((table, column, "VARCHAR(200) NULL") for table, column in data_signing.SIGNATURE_COLUMNS))

#: A row hashed late before version 19 gets its gap from the two moments it already holds - filled, never left
#: blank: one such row was of an 8i dump, hashed 48 hours after its backup.
_LATE_GAP_BACKFILL = {
    backend_mod.POSTGRESQL_BACKEND: "UPDATE backup_files SET checksum_late_gap_seconds = "
                                    "CAST(EXTRACT(EPOCH FROM (checksum_taken_late_at - backup_ended_at)) AS INTEGER) "
                                    "WHERE checksum_taken_late_at IS NOT NULL AND backup_ended_at IS NOT NULL "
                                    "AND checksum_late_gap_seconds IS NULL",
    "sqlite": "UPDATE backup_files SET checksum_late_gap_seconds = "
              "CAST(ROUND((julianday(checksum_taken_late_at) - julianday(backup_ended_at)) * 86400) AS INTEGER) "
              "WHERE checksum_taken_late_at IS NOT NULL AND backup_ended_at IS NOT NULL "
              "AND checksum_late_gap_seconds IS NULL",
}


#: The name a CHECK is rendered under to be compared - a temporary table's, inside a savepoint rolled back.
_CHECK_PROBE = "catalog_check_probe"


def _constraint_definition(conn: Any, table: str, name: str) -> str | None:
    """``pg_get_constraintdef`` of ``name`` on ``table`` (the store's schema), ``None`` when it has none."""
    row = conn.execute("SELECT pg_get_constraintdef(oid) AS definition FROM pg_constraint "
                       "WHERE conname = ? AND conrelid = to_regclass(?)", (name, table)).fetchone()
    return None if row is None else str(row["definition"])


def _is_nullable(conn: Any, table: str, column: str) -> bool | None:
    """Whether a PostgreSQL store's ``table.column`` (the store's schema) takes NULL - ``None`` when it has none."""
    row = conn.execute("SELECT is_nullable FROM information_schema.columns WHERE table_schema = current_schema() "
                       "AND table_name = ? AND column_name = ?", (table, column)).fetchone()
    return None if row is None else str(row["is_nullable"]).upper() == "YES"


def _rendered_check(conn: Any, table: str, check: str) -> str:
    """How PostgreSQL writes ``check`` on ``table``'s columns - added to a temporary copy of the table's shape in a
    savepoint, read, and rolled back: nothing is created that outlives the call, and nothing is dropped."""
    conn.execute(f"SAVEPOINT {_CHECK_PROBE}")
    try:
        conn.execute(f"CREATE TEMP TABLE {_CHECK_PROBE} (LIKE {table})")
        conn.execute(f"ALTER TABLE {_CHECK_PROBE} ADD CONSTRAINT {_CHECK_PROBE} CHECK ({check}) NOT VALID")
        rendered = _constraint_definition(conn, f"pg_temp.{_CHECK_PROBE}", _CHECK_PROBE)
    finally:
        conn.execute(f"ROLLBACK TO SAVEPOINT {_CHECK_PROBE}")
        conn.execute(f"RELEASE SAVEPOINT {_CHECK_PROBE}")
    return str(rendered or "")


def _bare(definition: str) -> str:
    """A CHECK's text without the NOT VALID a later-proven one carries - the rule, not whether old rows were read."""
    text = " ".join(str(definition).split())
    return text[:-len(" NOT VALID")] if text.endswith(" NOT VALID") else text


def _hold_named_check(conn: Any, table: str, name: str, check: str, *, validate: bool) -> None:
    """A named CHECK added where the table lacks it; one it holds must already say what this version says.

    Until 2.3 every named CHECK was dropped and added again at each catalog version, so a rule whose text changed
    became today's. The rule: *never drop anything, and the code must never drop or delete on its own.* A CHECK
    that differs now stops the start with :class:`StoreTableNotAsBuilt`, naming both texts; the operator changes
    it by hand."""
    live = _constraint_definition(conn, table, name)
    if live is None:
        conn.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({check})" + ("" if validate else " NOT VALID"))
        return
    wanted = _rendered_check(conn, table, check)
    if _bare(live) != _bare(wanted):
        raise StoreTableNotAsBuilt(
            f"store table {table} holds {name} as {_bare(live)}; this version's is {_bare(wanted)}. dbabrain does "
            f"not drop a constraint itself - drop {name} by hand, or run `python -m dbabrain.db.cli "
            f"widen-catalog-check --name {name}` (it shows both; --apply drops and adds it in one transaction), "
            "then start again: the start adds this version's")


def _hold_widened(conn: Any, table: str, column: str, allowed: tuple[str, ...], *, first: str) -> None:
    # The backend's own name for the column CHECK of version 1: a table still holding it is refused.
    if _constraint_definition(conn, table, f"{table}_{column}_check") is not None:
        raise StoreTableNotAsBuilt(
            f"store table {table} still holds the column CHECK {table}_{column}_check of {first} "
            f"(its list cannot grow); dbabrain does not drop a constraint itself - drop it by hand, or run "
            f"`python -m dbabrain.db.cli widen-catalog-check --name {table}_{column}_check` (--apply drops it "
            f"and adds ck_{table}_{column} in one transaction), then start again: the start adds "
            f"ck_{table}_{column} with this version's list")
    _hold_named_check(conn, table, f"ck_{table}_{column}", I.check_list(column, allowed), validate=True)


def hold_store_checks(conn: Any) -> None:
    """The store's own list CHECKs (:data:`~dbabrain.db.store_schema.STORE_WIDENED_CHECKS`) on a PostgreSQL store whose
    tables are made: each added where missing, compared where present, never dropped (2.3) - the start stops with
    :class:`StoreTableNotAsBuilt` naming ``widen-catalog-check`` instead."""
    for table, column, allowed in STORE_WIDENED_CHECKS:
        _hold_widened(conn, table, column, allowed, first="the store before schema 12")


def catalog_checks() -> dict[str, tuple[str, str, bool]]:
    """Every CHECK the catalog declares by a name of its own: ``name -> (table, check, validate)``."""
    named = {f"ck_{table}_{column}": (table, I.check_list(column, allowed), True)
             for table, column, allowed in widened_rules()}
    named.update({name: (table, check, validate) for table, name, check, validate in ADDED_CONSTRAINTS})
    return named


def table_of_rule(name: str) -> str:
    """The table a catalog rule is on: one of :func:`catalog_checks`, a column CHECK of version 1, or a relaxed NOT NULL."""
    version_one = {f"{table}_{column}_check": table for table, column, _allowed in widened_rules()}
    if name in version_one:
        return version_one[name]
    return relaxed_names()[name][0] if name in relaxed_names() else catalog_checks()[name][0]


def holds_rule(conn: Any, table: str, name: str) -> bool:
    """Whether the store's ``table`` holds the rule ``name`` now - a relaxed NOT NULL is read on its column."""
    if name in relaxed_names():
        return _is_nullable(conn, table, relaxed_names()[name][1]) is False
    return _constraint_definition(conn, table, name) is not None


def check_change_plan(conn: Any, name: str) -> dict[str, Any]:
    """What ``db.cli widen-catalog-check --name NAME`` changes on a PostgreSQL catalog - read only (2.3).

    ``name`` is the constraint the start named when it refused: one of this version's named CHECKs
    (:func:`catalog_checks`) that says something else, or a column CHECK of catalog version 1
    (``<table>_<column>_check``), whose list could not grow. The answer names the table, every constraint that
    would be dropped with its text as the store holds it, and the CHECK added as this version writes it - the
    start's own comparison (:func:`_rendered_check`), so what the command calls the same the start does too.
    Raises ``ValueError`` for a name the catalog does not declare: the command changes only those.

    ``<table>_<column>_not_null`` of :data:`RELAXED_COLUMNS` (21) names a NOT NULL this version no longer holds: its
    plan drops it (``ALTER COLUMN ... DROP NOT NULL``) and adds nothing - a looser rule every row already meets."""
    relaxed = relaxed_names()
    if name in relaxed:
        table, column = relaxed[name]
        nullable = _is_nullable(conn, table, column)
        if nullable is None:
            raise ValueError(f"{name}: the store has no column {table}.{column}")
        return {"table": table, "constraint": name, "catalog_constraint": name,
                "drops": [] if nullable else [{"constraint": name, "definition": f"{column} NOT NULL"}],
                "add": None, "state": "as this version writes it" if nullable else "differs"}
    version_one = {f"{table}_{column}_check": f"ck_{table}_{column}" for table, column, _allowed in widened_rules()}
    declared = catalog_checks()
    named = version_one.get(name, name)
    if named not in declared:
        raise ValueError(f"{name} is not a CHECK of the backup catalog - widen-catalog-check changes only "
                         f"{', '.join(sorted(declared))}, their catalog version 1 column CHECKs "
                         f"({', '.join(sorted(version_one))}) and the NOT NULLs {', '.join(sorted(relaxed))}")
    table, check, validate = declared[named]
    wanted = _bare(_rendered_check(conn, table, check))
    drops = []
    if named != name:
        old = _constraint_definition(conn, table, name)
        if old is not None:
            drops.append({"constraint": name, "definition": _bare(old)})
    live = _constraint_definition(conn, table, named)
    same = live is not None and _bare(live) == wanted
    if live is not None and not same:
        drops.append({"constraint": named, "definition": _bare(live)})
    add = None if same else {"constraint": named, "definition": wanted, "not_valid": not validate}
    return {"table": table, "constraint": name, "catalog_constraint": named, "drops": drops, "add": add,
            "state": "as this version writes it" if not drops and add is None
            else ("missing - the start adds it" if not drops else "differs")}


def change_check(conn: Any, change: dict[str, Any]) -> dict[str, Any]:
    """Run :func:`check_change_plan`'s answer: every drop and the add in ONE transaction, then read it back.

    A row the new CHECK refuses fails the ADD (a validated CHECK reads every row), and the whole change is rolled
    back - the table keeps the constraint it had. The catalog's own name is never dropped without this version's
    being added in the same commit, so the table is never without its rule."""
    table, add = change["table"], change["add"]
    relaxed = relaxed_names()
    try:
        for drop in change["drops"]:
            if drop["constraint"] in relaxed:
                # A NOT NULL is no constraint by name before PostgreSQL 18: it is dropped on its column.
                conn.execute(f"ALTER TABLE {table} ALTER COLUMN {relaxed[drop['constraint']][1]} DROP NOT NULL")
                continue
            conn.execute(f"ALTER TABLE {table} DROP CONSTRAINT {drop['constraint']}")
        if add is not None:
            declared = catalog_checks()[add["constraint"]]
            conn.execute(f"ALTER TABLE {table} ADD CONSTRAINT {add['constraint']} CHECK ({declared[1]})"
                         + (" NOT VALID" if add["not_valid"] else ""))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    if change["catalog_constraint"] in relaxed:
        column = relaxed[change["catalog_constraint"]][1]
        nullable = _is_nullable(conn, table, column)
        return {**change, "applied": True, "after": None if nullable else f"{column} NOT NULL"}
    after = _constraint_definition(conn, table, change["catalog_constraint"])
    return {**change, "applied": True, "after": None if after is None else _bare(after)}


def _migrate(conn: Any, backend: str) -> None:
    """Bring a catalog made by an earlier CATALOG_SCHEMA_VERSION up to this one, additively.

    ``CREATE TABLE IF NOT EXISTS`` leaves an existing table as it is, so what a later version adds
    to one is added here, and only what is missing - run twice, it changes nothing. Version 2: the
    offload columns, the widened list CHECKs, the added constraints, the offload index. A named
    CHECK is added where it is missing and compared where it is present - never dropped (2.3): a
    table still holding version 1's column CHECK, or a CHECK that says something else, stops the
    start with :class:`StoreTableNotAsBuilt`. So does a column this version takes NULL in that the store still holds
    NOT NULL (:data:`RELAXED_COLUMNS`, 21): the operator relaxes it with ``widen-catalog-check``.

    **PostgreSQL gets all of it** - the first live stores have version 1. **SQLite gets the columns
    only**: it cannot add or drop a table constraint without rebuilding the table, and no SQLite
    catalog of version 1 exists outside a test (0.34.0 shipped no wheel before version 2). A version
    1 SQLite catalog would refuse an ``offload`` run by its old action CHECK - an error naming the
    constraint, never a wrong row.
    """
    if backend == backend_mod.POSTGRESQL_BACKEND:
        for name, sql in OFFLOAD_COLUMNS:
            conn.execute(f"ALTER TABLE backup_files ADD COLUMN IF NOT EXISTS {name} {sql}")
        for table, name, sql in RUN_COLUMNS:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {name} {sql}")
        for table, column, allowed in WIDENED_CHECKS:
            _hold_widened(conn, table, column, allowed, first="catalog version 1")
        for table, name, check, validate in ADDED_CONSTRAINTS:
            _hold_named_check(conn, table, name, check, validate=validate)
        for name, (table, column) in relaxed_names().items():
            if _is_nullable(conn, table, column) is False:
                raise StoreTableNotAsBuilt(
                    f"store table {table} still holds {column} NOT NULL (catalog schema {CATALOG_SCHEMA_VERSION} "
                    f"takes NULL there); dbabrain does not change a stored rule itself - run `python -m "
                    f"dbabrain.db.cli widen-catalog-check --name {name}` (it shows it; --apply drops the NOT NULL), "
                    "then start again")
    else:
        present = {str(row["name"]) for row in conn.execute("PRAGMA table_info(backup_files)").fetchall()}
        for name, sql in OFFLOAD_COLUMNS:
            if name not in present:
                conn.execute(f"ALTER TABLE backup_files ADD COLUMN {name} {sql}")
        for table, name, sql in RUN_COLUMNS:
            columns = {str(row["name"]) for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
            if columns and name not in columns:      # no columns: the table is not there to widen
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {sql}")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_backup_files_offload ON backup_files (offload_state, backup_id)")
    conn.execute(_LATE_GAP_BACKFILL[backend_mod.POSTGRESQL_BACKEND if backend == backend_mod.POSTGRESQL_BACKEND
                                    else "sqlite"])


def _as_written(row: dict[str, Any], first_values: dict[str, Any]) -> dict[str, Any]:
    """The row with each corrected column put back to the value it was written with - and a first
    checksum a later pass took put back to the NULL its run wrote: recorded, not hidden."""
    written = {**row, **first_values} if first_values else row
    return {**written, "checksum_after_backup": None} if row.get("checksum_taken_late_at") else written


def _first_values(conn: Any, file_ids: list[int] | None = None) -> dict[int, dict[str, Any]]:
    """Per file, each corrected column's value before its FIRST correction - what the row was written with."""
    clause, params = "", ()
    if file_ids is not None:
        if not file_ids:
            return {}
        clause, params = f"WHERE file_id IN ({', '.join('?' for _ in file_ids)}) ", tuple(file_ids)
    found: dict[int, dict[str, Any]] = {}
    for row in conn.execute(f"SELECT file_id, column_name, old_value FROM catalog_corrections {clause}"
                            "ORDER BY correction_id", params).fetchall():
        found.setdefault(int(row["file_id"]), {}).setdefault(str(row["column_name"]), row["old_value"])
    return found


def row_hash(values: dict[str, Any], previous: str | None) -> str:
    """sha256 over the entry's previous row_hash and this row's :data:`CHAIN_FIELDS`, each as text - so
    a value written as 1024 and read back as "1024" hashes the same."""
    fields = {name: (None if values.get(name) is None else str(values.get(name))) for name in CHAIN_FIELDS}
    return hashlib.sha256(json.dumps([previous or "", fields], sort_keys=True).encode("utf-8")).hexdigest()


def _insert_chained(conn: Any, values: dict[str, Any], signer: data_signing.Signer) -> int:
    """Insert a backup file row and chain it: its row_hash is taken over the row AS STORED - read back,
    the store's own defaults included - and the newest hashed row of the same entry before it. Then signed with the
    node's data key over the same row and its hash, in the same transaction."""
    file_id = _insert(conn, "backup_files", values)
    stored = conn.execute(f"SELECT backup_id, {', '.join(CHAIN_FIELDS)} FROM backup_files WHERE file_id = ?",
                          (int(file_id),)).fetchone()
    previous = conn.execute(
        "SELECT row_hash FROM backup_files WHERE backup_id = ? AND row_hash IS NOT NULL AND file_id < ? "
        "ORDER BY file_id DESC LIMIT 1", (stored["backup_id"], int(file_id))).fetchone()
    conn.execute("UPDATE backup_files SET row_hash = ? WHERE file_id = ?",
                 (row_hash(dict(stored), previous["row_hash"] if previous is not None else None), int(file_id)))
    data_signing.sign_row(conn, signer, "backup_file", "backup_files", "file_id", int(file_id))
    return file_id


def _moment(value: Any) -> datetime | None:
    """A stored moment as an aware UTC datetime - text ``...Z`` (SQLite, the untyped store) or a datetime (the
    typed store) - ``None`` for a blank or unreadable one."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value or "").strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


class BackupCatalogError(errors.OperationFailed):
    """A catalog row could not be written as asked."""


def _require(values: dict[str, Any], *names: str) -> None:
    missing = [name for name in names if values.get(name) in (None, "")]
    if missing:
        raise BackupCatalogError(f"missing required field(s): {', '.join(missing)}.")


def _one_of(values: dict[str, Any], name: str, allowed: tuple[str, ...]) -> None:
    value = values.get(name)
    if value is not None and value not in allowed:
        raise BackupCatalogError(f"{name} must be one of {', '.join(allowed)}; got {value!r}.")


def _insert(conn: Any, table: str, values: dict[str, Any]) -> int:
    columns = [name for name, value in values.items() if value is not None]
    placeholders = ", ".join("?" for _ in columns)
    cursor = conn.execute(f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})",
                          tuple(values[name] for name in columns))
    return int(cursor.lastrowid)


def _refuse_rewrite(conn: Any, table: str, key: str, key_value: int, values: dict[str, Any]) -> None:
    """Empty to a value is the first write; the same value again is harmless; anything else is refused."""
    guarded = [name for name in FIRST_CHECKSUMS.get(table, ()) if name in values]
    if not guarded:
        return
    row = conn.execute(f"SELECT {', '.join(guarded)} FROM {table} WHERE {key} = ?", (key_value,)).fetchone()
    if row is None:
        return
    for name in guarded:
        stored = row[name]
        if stored is not None and values[name] != stored:
            raise BackupCatalogError(
                f"{table}.{name} of {key} {key_value} was recorded as {str(stored)[:12]}... and is never "
                "rewritten - it is what every later check is held to. A later hash is a check of its own.")


def _update(conn: Any, table: str, key: str, key_value: int, values: dict[str, Any]) -> None:
    if not values:
        return
    _refuse_rewrite(conn, table, key, key_value, values)
    assignments = ", ".join(f"{name} = ?" for name in values)
    conn.execute(f"UPDATE {table} SET {assignments} WHERE {key} = ?", (*values.values(), key_value))


def _hold_offload(conn: Any, file_id: int, values: dict[str, Any]) -> None:
    """The repository rules, held by the store on every backend (PostgreSQL holds them again as
    constraints; a SQLite catalog made before them cannot): ``verified`` names its copy, and a source
    is deleted only once its copy is verified - never on the copy command's word."""
    row = conn.execute("SELECT * FROM backup_files WHERE file_id = ?", (file_id,)).fetchone()
    if row is None:
        raise BackupCatalogError(f"no backup file {file_id} in the catalog.")
    merged = {**dict(row), **values}
    if merged.get("offload_state") == "verified":
        missing = [name for name in ("offload_server_id", "offload_path", "offload_run_id", "offload_verified_at")
                   if merged.get(name) in (None, "")]
        if missing:
            raise BackupCatalogError(f"backup file {file_id}: a verified repository copy names "
                                     f"{', '.join(missing)}.")
    if merged.get("offload_state") == "expired" and not (merged.get("offload_expired_at")
                                                         and merged.get("offload_verified_at")):
        raise BackupCatalogError(f"backup file {file_id}: only a copy that was verified can expire, and it "
                                 "says when (offload_expired_at).")
    if merged.get("source_deleted_at") and not (merged.get("offload_state") in ("verified", "expired")
                                                and merged.get("offload_verified_at")):
        raise BackupCatalogError(f"backup file {file_id}: its source is deleted only after its repository copy "
                                 f"is verified - offload_state is {merged.get('offload_state')!r}.")


def applied_by_its_run(rf: str = "rf", *, positions: list[int] | None = None) -> str:
    """SQL: the run file ``rf`` was APPLIED by its own run - a line of that run's chain
    (``restore_chain_files``) that ended ``applied`` carries it: tied to it by ``file_id`` (a SQL Server
    file, an Oracle 8i dump, a PostgreSQL base by its manifest), at its very path, or - for a file of the
    line the copy chose (``chain_position``) - under the folder the line was applied as (a PostgreSQL base's
    members and its ``wal/`` folder, an RMAN folder). A file copied and never applied - a run that failed
    before its first RESTORE, a DIFF outside the line, a log whose last LSN is the DIFF's, a line that
    failed or was passed over - is copied, not restored.

    The folder by ``substr``, never ``LIKE``: the paths are full of ``_``, which ``LIKE`` reads as any
    character. ``positions``: by one of these lines of the chain only."""
    folder = "rtrim(ac.file_path, '/') || '/'"
    lines = "" if positions is None else f"AND ac.position IN ({', '.join(str(int(at)) for at in positions)}) "
    return (f"EXISTS (SELECT 1 FROM restore_chain_files ac WHERE ac.restore_run_id = {rf}.restore_run_id "
            f"{lines}AND ac.result = 'applied' AND ((ac.file_id IS NOT NULL AND ac.file_id = {rf}.file_id) "
            f"OR ac.file_path = {rf}.target_path OR ({rf}.chain_position IS NOT NULL "
            f"AND substr({rf}.target_path, 1, length({folder})) = {folder})))")


def _mark_used(conn: Any, *, restore_run_id: int | None = None, run_file_id: int | None = None,
               positions: list[int] | None = None) -> None:
    """Mark each catalogued backup file a run APPLIED: when, onto which target, the run's result and
    this file's copy verdict. Run on every write to the run, its files or its chain, so the mark follows the run
    to its end. A file's mark only moves forward - an older run finishing late never covers a newer
    one's.

    Only a file the run applied (:func:`applied_by_its_run`): it marked every file a run copied, whatever its
    phase - one failed before its first RESTORE and marked all 239 files it had copied, another whose lines
    failed its 535, a third eight DIFFs outside its line. A file copied and not applied stays as its last
    restore left it; the copy is its ``restore_run_files`` row. A file applied by a run that failed after it
    is marked with that run's result - it went in.

    Only a mark that says something else is written, and a step of the chain (``positions``) asks about its own
    lines alone. Each step wrote every mark of its run again: 1,104 logs of 0.8 s each took 4.4 s more apiece,
    over a million updates of the store for one restore."""
    where, key = (("rf.run_file_id = ?", run_file_id) if run_file_id is not None
                  else ("rf.restore_run_id = ?", restore_run_id))
    used = conn.execute(
        "SELECT rf.file_id, rf.verdict, rr.restore_run_id, rr.started_at, rr.action, rr.target_server_id, "
        "rr.phase FROM restore_run_files rf JOIN restore_runs rr ON rr.restore_run_id = rf.restore_run_id "
        "JOIN backup_files bf ON bf.file_id = rf.file_id "
        # A repository copy is not a use: it is the backup's own second home, and its run
        # would hide the last real restore of the file behind it.
        f"WHERE {where} AND rf.file_id IS NOT NULL AND rr.action <> '{I.ACTION_OFFLOAD}' "
        "AND (bf.last_restore_run_id IS NULL OR bf.last_restore_run_id < rr.restore_run_id "
        "OR (bf.last_restore_run_id = rr.restore_run_id AND (bf.last_restore_at IS NULL "
        "OR bf.last_restore_at <> rr.started_at OR COALESCE(bf.last_restore_action, '') <> rr.action "
        "OR COALESCE(bf.last_restore_target_server_id, '') <> rr.target_server_id "
        "OR COALESCE(bf.last_restore_result, '') <> rr.phase "
        "OR COALESCE(bf.last_restore_verdict, '') <> COALESCE(rf.verdict, '')))) "
        f"AND {applied_by_its_run('rf', positions=positions)}", (int(key),)).fetchall()
    for row in used:
        conn.execute(
            "UPDATE backup_files SET last_restore_run_id = ?, last_restore_at = ?, last_restore_action = ?, "
            "last_restore_target_server_id = ?, last_restore_result = ?, last_restore_verdict = ?, "
            "updated_at = ? WHERE file_id = ? AND (last_restore_run_id IS NULL OR last_restore_run_id <= ?)",
            (row["restore_run_id"], row["started_at"], row["action"], row["target_server_id"], row["phase"],
             row["verdict"], utc_now_text(), row["file_id"], row["restore_run_id"]))


#: The columns a writer may set on each table - anything else is a misspelling, refused.
_COLUMNS = {
    "backup_runs": ("backup_id", "job_run_id", "server_id", "engine", "level", "node_host",
                    "app_version", "started_at", "ended_at", "status", "files_count", "bytes_total",
                    "engine_verify", "engine_verify_text", "error_text", "retention_json",
                    "pitr_reach_seconds", "rman_chain_json", "redo_threads_json"),
    "backup_files": ("backup_run_id", "backup_id", "job_run_id", "server_id", "database_name", "engine",
                     "file_name", "file_type", "file_path", "file_folder", "host_path", "container_name",
                     "backup_started_at",
                     "backup_ended_at", "size_bytes", "mtime_utc", "checksum_algo",
                     "checksum_after_backup", "engine_verify", "engine_verify_text",
                     "chain_parent_file_id", "chain_position", "engine_meta_json", "encrypted",
                     "cert_thumbprint", "verdict", "state", "on_disk", "checksum_matches",
                     "checksum_last_check", "last_checked_at",
                     "last_check_result", "baseline", "pruned_by", "checksum_taken_late_at", "checksum_late_gap_seconds",
                     "damaged_at", "damaged_why",
                     *I.AV_SCAN_COLUMNS,
                     *(name for name, _sql in OFFLOAD_COLUMNS), *chain_coordinates.COLUMNS),
    "backup_file_checks": ("file_id", "server_id", "database_name", "file_name", "file_type", "file_path",
                           "checked_at", "checked_by", "by_run_id", "location", "checksum_algo",
                           "checksum_after_backup", "checksum_now", "size_now", "result",
                           *I.AV_SCAN_COLUMNS),
    "restore_runs": ("action", "restore_id", "job_run_id", "source_server_id", "target_server_id",
                     "target_folder", "point_in_time", "latest", "tier", "node_host", "claim_pid", "claim_node",
                     "claim_started", "app_version", "started_at",
                     "ended_at", "phase", "chain_files", "files_matched", "files_recopied",
                     "copy_max_retry", "refused_reason", "databases_ok", "databases_failed", "error_text",
                     "landed_json"),
    "restore_chain_files": ("restore_run_id", "position", "source_server_id", "target_server_id",
                            "database_name", "restored_as", "step", "file_id", "file_name", "file_type",
                            "file_path", "backup_ended_at", "with_recovery", "stopat", "result",
                            "error_text", "applied_at"),
    "restore_run_files": ("restore_run_id", "file_id", "source_server_id", "target_server_id",
                          "database_name", "engine", "file_name", "file_type", "source_path",
                          "target_path", "source_host_path", "target_host_path", "backup_taken_at",
                          "chain_position", "source_on_disk", "source_checksum_matches",
                          "source_checked_at", "target_on_disk", "target_checksum_matches",
                          "target_checked_at", "target_deleted_at", "size_source_bytes",
                          "size_target_bytes", "checksum_algo", "checksum_after_backup",
                          "checksum_source_before_copy", "checksum_target_before_copy",
                          "checksum_target_after_copy", "copy_attempts", "copy_max_retry",
                          "copy_started_at", "copy_ended_at", "verdict", *I.AV_SCAN_COLUMNS),
    "catalog_corrections": ("file_id", "column_name", "old_value", "new_value", "how", "tables_changed",
                            "reason", "corrected_by", "app_version", "corrected_at"),
    "run_corrections": ("backup_run_id", "restore_run_id", "column_name", "old_value", "new_value", "proof",
                        "tables_changed", "reason", "corrected_by", "app_version", "corrected_at"),
    "copy_attempts": ("run_file_id", "attempt_no", "source_server_id", "target_server_id", "file_name",
                      "file_type", "source_path", "target_path", "source_host_path", "target_host_path",
                      "started_at", "ended_at",
                      "bytes_copied", "copy_engine", "checksum_source_before_copy",
                      "checksum_target_after_copy", "size_target_after_copy", "result", "error_text"),
}


def _asked_moment(asked: Any, started_at: str) -> dict[str, Any]:
    """A restore's asked moment as the store holds it: ``{"point_in_time", "latest"}``.

    Nothing asked, or ``LATEST``, is the newest its backups reach: the moment recorded is the moment it
    was asked (the run's start), and ``latest`` says so - *when it is latest, put the now() of that
    moment in, with a column that says it is latest*. A moment is stored in UTC and must state its
    offset; one that does not is in some server's clock, and is refused."""
    from dbabrain.lib.restore.moment import MomentError, stored_moment

    text = str(asked or "").strip()
    if not text or text.upper() == "LATEST":
        return {"point_in_time": stored_moment(started_at) if started_at else None, "latest": True}
    try:
        return {"point_in_time": stored_moment(text), "latest": False}
    except MomentError as exc:
        raise BackupCatalogError(f"point_in_time: {exc}") from exc


def _chain_moments(item: dict[str, Any]) -> dict[str, Any]:
    """A chain file's ``backup_ended_at`` and ``stopat`` held to UTC with an offset: the writer
    turns a source's clock into UTC (:func:`dbabrain.lib.restore.moment.source_moment_to_utc`), and a
    moment that still states none is refused here rather than stored in an unknown clock."""
    from dbabrain.lib.restore.moment import MomentError, stored_moment

    moved = dict(item)
    for name in ("backup_ended_at", "stopat"):
        if moved.get(name):
            try:
                moved[name] = stored_moment(str(moved[name]))
            except MomentError as exc:
                raise BackupCatalogError(f"{name}: {exc}") from exc
        else:
            moved[name] = None
    return moved


def restore_moments_to_utc(conn: Any) -> dict[str, int]:
    """Move the restore moments a catalog wrote before 2.0.0 into UTC - run once per store, and
    again it changes nothing. Plain SQL on both backends, on text columns: SQLite's, or a PostgreSQL
    store's before ``db migrate-types`` makes them ``timestamptz``.

    - ``restore_runs.point_in_time``: ``LATEST`` (or empty) becomes the run's ``started_at`` with
      ``latest``; a moment with an offset becomes UTC.
    - ``restore_chain_files.backup_ended_at``: the catalogued file's own end (UTC) where the row is tied
      to one; otherwise the header's end (the SOURCE's clock) by the run's offset - read off its tied
      rows, header end against the catalog's end of the same backup - or ``NULL`` when there is none.
    - ``restore_chain_files.stopat``: by its stated offset, or by the run's.

    Answers how many rows moved and how many were set to ``NULL`` for want of a clock."""
    from collections import Counter

    from dbabrain.lib.restore.moment import (MomentError, offset_between, source_moment_to_utc,
                                             stored_moment)

    counts = {"runs_latest": 0, "runs_moved": 0, "runs_unread": 0, "chain_moved": 0, "chain_unknown": 0}
    utc_shape = "____-__-__T__:__:__Z"
    for row in conn.execute("SELECT restore_run_id, point_in_time, started_at FROM restore_runs "
                            "WHERE point_in_time IS NULL OR point_in_time NOT LIKE ?", (utc_shape,)).fetchall():
        text = str(row["point_in_time"] or "").strip()
        if not text or text.upper() == "LATEST":
            conn.execute("UPDATE restore_runs SET point_in_time = ?, latest = ? WHERE restore_run_id = ?",
                         (stored_moment(str(row["started_at"])), True, int(row["restore_run_id"])))
            counts["runs_latest"] += 1
            continue
        try:
            conn.execute("UPDATE restore_runs SET point_in_time = ?, latest = ? WHERE restore_run_id = ?",
                         (stored_moment(text), False, int(row["restore_run_id"])))
            counts["runs_moved"] += 1
        except MomentError:
            counts["runs_unread"] += 1       # said by the caller; db migrate-types refuses on it
    rows = [dict(row) for row in conn.execute(
        "SELECT cf.chain_file_id, cf.restore_run_id, cf.backup_ended_at, cf.stopat, bf.backup_ended_at AS catalog_end "
        "FROM restore_chain_files cf LEFT JOIN backup_files bf ON bf.file_id = cf.file_id "
        "WHERE (cf.backup_ended_at IS NOT NULL AND cf.backup_ended_at NOT LIKE ?) "
        "OR (cf.stopat IS NOT NULL AND cf.stopat NOT LIKE ?) ORDER BY cf.chain_file_id",
        (utc_shape, utc_shape)).fetchall()]
    offsets: dict[int, Counter] = {}
    for row in rows:
        found = offset_between(row["backup_ended_at"], row["catalog_end"]) if row["catalog_end"] else None
        if found is not None:
            offsets.setdefault(int(row["restore_run_id"]), Counter())[found] += 1
    for row in rows:
        seen = offsets.get(int(row["restore_run_id"]))
        offset = seen.most_common(1)[0][0] if seen else None
        ended = (stored_moment(str(row["catalog_end"])) if row["catalog_end"] else
                 source_moment_to_utc(row["backup_ended_at"], offset)) if row["backup_ended_at"] else None
        stopat = source_moment_to_utc(row["stopat"], offset) if row["stopat"] else None
        if (row["backup_ended_at"] and ended is None) or (row["stopat"] and stopat is None):
            counts["chain_unknown"] += 1
        conn.execute("UPDATE restore_chain_files SET backup_ended_at = ?, stopat = ? WHERE chain_file_id = ?",
                     (ended, stopat, int(row["chain_file_id"])))
        counts["chain_moved"] += 1
    return counts


def _known(table: str, values: dict[str, Any]) -> dict[str, Any]:
    unknown = sorted(set(values) - set(_COLUMNS[table]))
    if unknown:
        raise BackupCatalogError(f"{table} has no column(s) {', '.join(unknown)}.")
    return values


#: The clock of each run this process started through the catalog: ``(store, table, run id) ->
#: RunClock``. A run is ended by the process that started it (the claim), so its end is read off the
#: monotonic mark taken with its start - never a second reading of the wall clock. Per process, as the schema's
#: readiness is (``backend._SCHEMA_READY``): a mark of another process means nothing here.
_RUN_CLOCKS: dict[tuple[str, str, int], run_clock.RunClock] = {}


def _hold_order(conn: Any, table: str, key: str, run_id: int, ended_at: Any) -> None:
    """Refuse an end before the run's own start, as the row holds it - before it reaches the store."""
    row = conn.execute(f"SELECT started_at FROM {table} WHERE {key} = ?", (int(run_id),)).fetchone()
    if row is None:
        raise BackupCatalogError(f"no {table} row has {key} {run_id}.")
    if run_clock.ended_before_started(row["started_at"], ended_at):
        raise BackupCatalogError(run_clock.refused_end(table, key, run_id, row["started_at"], ended_at))


def _has_table(conn: Any, backend: str, table: str) -> bool:
    """Whether the store holds ``table`` - the run log beside the catalog may not be there (a catalog of its own)."""
    if backend == backend_mod.POSTGRESQL_BACKEND:
        sql = ("SELECT 1 FROM information_schema.tables WHERE table_schema = current_schema() AND table_name = ?")
    else:
        sql = "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?"
    return conn.execute(sql, (table,)).fetchone() is not None


def _proven_done(conn: Any, row: dict[str, Any], *, run_id: int, value: str) -> tuple[str, str]:
    """``(was, proof)`` for a restore run's ``phase`` corrected to ``done`` - or :class:`BackupCatalogError`
    naming what the store says failed. Read from what the store holds of the run's steps: the run row (its end, the
    check's databases), its chain (``restore_chain_files``), its copied files (``restore_run_files``), and its error,
    which must be a declaration refusal whose every field the reference declares now - the refusal fixed since, and
    nothing else."""
    def refuse(why: str) -> BackupCatalogError:
        return BackupCatalogError(f"restore_runs {run_id}: {why}. Nothing was written.")

    if value != RUN_PHASE_CORRECTED_TO:
        raise refuse(f"a restore run's phase is corrected only to {RUN_PHASE_CORRECTED_TO}; got {value!r}")
    if row["action"] != I.ACTION_RESTORE:
        raise refuse(f"it is a {row['action']} run - only a restore is corrected to {RUN_PHASE_CORRECTED_TO}")
    if row["phase"] != "error":
        raise refuse(f"its phase is {row['phase']} - only a run that says error is corrected")
    if row["ended_at"] is None:
        raise refuse("it has no end - an open run is closed by its own process or the sweep, not corrected")
    ok, failed = row["databases_ok"], row["databases_failed"]
    if ok is None or failed is None or int(ok) < 1 or int(failed) != 0:
        raise refuse(f"its check says databases_ok {ok}, databases_failed {failed} - a run whose every database "
                     "was checked ok, and none failed, is what is corrected")
    chain = {str(r["result"]): int(r["n"]) for r in conn.execute(
        "SELECT result, COUNT(*) AS n FROM restore_chain_files WHERE restore_run_id = ? GROUP BY result",
        (int(run_id),)).fetchall()}
    unfinished = {result: n for result, n in chain.items() if result not in ("applied", "skipped")}
    if not chain or unfinished:
        raise refuse("its chain holds " + (", ".join(f"{n} {result}" for result, n in sorted(unfinished.items()))
                                           if chain else "no file") + " - every file applied or passed over is a "
                     "restore whose steps finished")
    files = {str(r["verdict"]): int(r["n"]) for r in conn.execute(
        "SELECT verdict, COUNT(*) AS n FROM restore_run_files WHERE restore_run_id = ? GROUP BY verdict",
        (int(run_id),)).fetchall()}
    unproven = {verdict: n for verdict, n in files.items() if verdict not in I.PROVEN_VERDICTS}
    if unproven:
        raise refuse("its copied files hold " + ", ".join(f"{n} {verdict}" for verdict, n in sorted(unproven.items()))
                     + " - every copy proven is a restore whose steps finished")
    error = str(row["error_text"] or "")
    said = model_rules.refusal_said(error)
    if said is None:
        raise refuse(f"its error is not a declaration refusal - a run that failed is not corrected: {error[:300]!r}")
    if said["object"] not in models.MODELS:
        raise refuse(f"its error names {said['object']}, which the reference does not declare")
    still = [f["field"] for f in said["findings"]
             if f["detail"] != model_rules.UNDECLARED or not model_rules.declares(said["object"], f["field"])]
    if still:
        raise refuse(f"its error is a refusal of {said['object']} the reference still makes - {', '.join(still)} - "
                     "a run that failed is not corrected")
    fields = ", ".join(f["field"] for f in said["findings"])
    proof = (f"ended {run_clock.moment_text(row['ended_at'])}; databases_ok {ok}, databases_failed 0; chain "
             f"{', '.join(f'{n} {result}' for result, n in sorted(chain.items()))}; copied files "
             f"{', '.join(f'{n} {verdict}' for verdict, n in sorted(files.items())) or 'none'}; its error refused "
             f"{said['object']} for {fields}, which the reference declares now")
    return str(row["phase"]), proof



def retention_rows(conn: Any, *, server_id: str = "") -> list[dict[str, Any]]:
    """Each backup entry's retention and point-in-time reach as its newest run recorded it,
    on an open connection - ``BackupCatalogStore.retention_by_entry`` and the SLA's backup policy
    read the same rows (the SLA has the store's connection, not a catalog store)."""
    clause, params = ("AND r.server_id = ? ", (server_id,)) if server_id else ("", ())
    return [dict(row) for row in conn.execute(
        "SELECT r.backup_id, r.server_id, r.engine, r.retention_json, r.pitr_reach_seconds, r.started_at "
        "FROM backup_runs r WHERE r.retention_json IS NOT NULL " + clause +
        "AND r.backup_run_id = (SELECT MAX(r2.backup_run_id) FROM backup_runs r2 "
        "WHERE r2.backup_id = r.backup_id AND r2.retention_json IS NOT NULL) "
        "ORDER BY r.server_id, r.backup_id", params).fetchall()]

def held_backup_reads(conn: Any, *, server_id: str, levels: list[str] | None, statuses: list[str],
                      reads: int, newer_than: str) -> list[dict[str, Any]]:
    """The backups of one server the estate still holds, newest first - what a metric's ``store_reads``
    with ``source: backup_catalog`` hands its collector (2.2.0), on an open connection.

    A backup collector reads the server's own disk or msdb, so once an offload moved a FULL to the repository
    and deleted it at its source, POSTGRES_BACKUP_LAST_RESULT said "no FULL backup on record" over a FULL done
    and verified three days before. The catalog is dbabrain's own record of the backups it took: a run counts
    when it started at ``newer_than`` or later, ended in one of ``statuses`` at a ``level`` of ``levels``
    (``None``: every level), and still has a file on its server (``present``) or a copy verified on the
    repository. The newest ``reads`` of each (database, level), each with the file types it wrote - a level
    groups what the policy judges, and an Oracle ``full`` may be an ``exp`` dump. Read through
    ``ix_backup_runs_server`` and ``ix_backup_files_run``. Moments are UTC text.

    Each also says where its copy stands: the file placement card called a database whose every
    backup was verified on the repository CRITICAL, because it read the server's own paths. A run has many
    files, so ``offload_state`` is ``verified`` only when every file of that database is, else the worst of
    them; ``None`` when the entry asked for no offload - which is not a failed one. A certificate is never
    copied (``integrity.NEVER_ON_REPOSITORY``) and is not counted. ``newest_verified_at`` is the end of the
    newest backup of that database and level whose every file is verified.

    Beside the newest ``reads``, one more of each (database, level): the oldest with a file still waiting on
    its server for its copy, a failed one first. Newer backups that did arrive would hide it, and it is the
    hole in the repository's chain.
    """
    wanted = sorted({str(status).strip().upper() for status in statuses if str(status).strip()})
    if not server_id or reads < 1 or not wanted:
        return []
    clauses = ["r.server_id = ?", "r.started_at >= ?", "r.ended_at IS NOT NULL", "r.level IS NOT NULL",
               f"upper(r.status) IN ({', '.join('?' for _ in wanted)})"]
    params: list[Any] = [server_id, newer_than, *wanted]
    if levels is not None:
        names = sorted({str(level).strip().lower() for level in levels if str(level).strip()})
        if not names:
            return []
        clauses.append(f"r.level IN ({', '.join('?' for _ in names)})")
        params.extend(names)
    to_copy = "upper(f.file_type) NOT IN (" + ", ".join(f"'{kind}'" for kind in I.NEVER_ON_REPOSITORY) + ")"
    counted = {"held": "f.state = 'present' OR f.offload_state = 'verified'",
               "asked": f"{to_copy} AND f.offload_state IS NOT NULL",
               "unverified": f"{to_copy} AND COALESCE(f.offload_state, '-') <> 'verified'",
               "waiting": f"{to_copy} AND f.state = 'present' AND f.offload_state IN "
                          "('pending', 'failed', 'quarantined')",
               **{state: f"{to_copy} AND f.offload_state = '{state}'" for state in _OFFLOAD_WORST_FIRST}}
    # Counted and ranked in the store: 35 days of a log backup every 15 minutes is thousands of runs a
    # database, and two or three of them are the answer.
    rows = conn.execute(
        "WITH runs AS (SELECT r.backup_run_id, r.backup_id, r.level, r.started_at, r.ended_at, f.database_name, "
        "MAX(CASE WHEN f.offload_state = 'verified' THEN f.offload_server_id END) AS verified_on, "
        "MAX(f.offload_server_id) AS sent_to, "
        + ", ".join(f"SUM(CASE WHEN {condition} THEN 1 ELSE 0 END) AS n_{name}" for name, condition in counted.items())
        + " FROM backup_runs r JOIN backup_files f ON f.backup_run_id = r.backup_run_id "
        f"WHERE {' AND '.join(clauses)} "
        "GROUP BY r.backup_run_id, r.backup_id, r.level, r.started_at, r.ended_at, f.database_name), "
        "held AS (SELECT runs.*, CASE WHEN n_waiting > 0 THEN 1 ELSE 0 END AS is_waiting, "
        "CASE WHEN n_failed + n_quarantined > 0 THEN 0 ELSE 1 END AS failed_first FROM runs WHERE n_held > 0), "
        "ranked AS (SELECT held.*, "
        "ROW_NUMBER() OVER (PARTITION BY database_name, level ORDER BY ended_at DESC, backup_run_id DESC) AS newest, "
        "ROW_NUMBER() OVER (PARTITION BY database_name, level, is_waiting "
        "ORDER BY failed_first, ended_at, backup_run_id) AS oldest_waiting, "
        "MAX(CASE WHEN n_asked > 0 AND n_unverified = 0 THEN ended_at END) "
        "OVER (PARTITION BY database_name, level) AS newest_verified_at FROM held) "
        "SELECT * FROM ranked WHERE newest <= ? OR (is_waiting = 1 AND oldest_waiting = 1) "
        "ORDER BY ended_at DESC, backup_run_id DESC, database_name", (*params, int(reads))).fetchall()
    if not rows:
        return []
    runs = sorted({int(row["backup_run_id"]) for row in rows})
    file_types: dict[tuple[int, str], list[str]] = {}
    for row in conn.execute(
            "SELECT DISTINCT f.backup_run_id, f.database_name, f.file_type FROM backup_files f "
            f"WHERE f.backup_run_id IN ({', '.join('?' for _ in runs)}) AND ({counted['held']}) "
            "ORDER BY f.file_type", tuple(runs)).fetchall():
        file_types.setdefault((int(row["backup_run_id"]), str(row["database_name"])), []).append(str(row["file_type"]))
    return [{
        "backup_run_id": int(row["backup_run_id"]), "backup_id": str(row["backup_id"]),
        "database_name": str(row["database_name"]), "level": str(row["level"]),
        "file_types": file_types.get((int(row["backup_run_id"]), str(row["database_name"])), []),
        "started_at": _utc_text(row["started_at"]), "ended_at": _utc_text(row["ended_at"]),
        "offload_state": _copy_state(row), "unverified_files": int(row["n_unverified"]),
        "offload_server_id": row["verified_on"] or row["sent_to"],
        "newest_verified_at": _utc_text(row["newest_verified_at"])} for row in rows]


#: What a run's copy is called when not every file is verified: the first of these any file is in. A run
#: with a failed file has failed, whatever its other files are; ``expired`` was verified once, so a file
#: still ``pending`` beside it says more.
_OFFLOAD_WORST_FIRST = ("failed", "quarantined", "pending", "expired")


def _copy_state(row: Any) -> str | None:
    """One run's ``offload_state`` from the counts of its files - ``None`` when none was to be copied."""
    if not int(row["n_asked"]):
        return None
    if not int(row["n_unverified"]):
        return "verified"
    # A file with no state beside files that have one is written and not copied yet, like a pending one.
    return next((state for state in _OFFLOAD_WORST_FIRST if int(row[f"n_{state}"])), "pending")


def _utc_text(value: Any) -> str | None:
    """A stored moment as ``YYYY-MM-DDTHH:MM:SSZ`` - PostgreSQL answers a datetime, SQLite the text."""
    moment = as_utc_datetime(value)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ") if moment is not None else None


#: ``pruned_by`` of the newest base backup whose files a release deleted but its manifest - which the
#: next incremental chains onto (offload_source_keeps_newest_chain false).
#: A base backup's manifest recorded as its own row: ``<stamp>_<level>/backup_manifest``.
BASE_MANIFEST_LIKE = "%/backup_manifest"
MANIFEST_KEPT = "offload: released but its backup_manifest, which the next incremental reads"


#: A backup the estate still holds: on its server, or its copy verified on the repository.
HELD = "(state = 'present' OR offload_state = 'verified')"

def _app_version() -> str:
    import dbabrain

    return str(dbabrain.__version__)


#: What the repository's retention reads of a copy (``backup_restore.offload.expiry_plan``), beside ``chain_start``.
RETENTION_COLUMNS = ("file_id", "backup_id", "database_name", "file_type", "file_name", "backup_ended_at", "created_at",
                     *chain_coordinates.COLUMNS)


def _log_types(logs_before: dict[str, str | None]) -> list[str]:
    """The log-level file types, each of which ``logs_before`` states the window of. Compared as they are written:
    the store holds ``file_type`` to its list, and ``UPPER`` of every row was half of what such a read cost."""
    kinds = sorted(kind for kind, level in I.LEVEL_OF_FILE_TYPE.items() if level == "log")
    if sorted(logs_before) != kinds:
        raise BackupCatalogError(f"each log type states its window, or None: {', '.join(kinds)} - "
                                 f"not {', '.join(sorted(logs_before)) or 'none'}.")
    return kinds


class PartRow(dict):
    """A catalog row read by some of its columns. One that was not read is refused, never answered as empty: a
    retention that took a column nobody read for "not known" would decide by it."""

    def get(self, key: str, default: Any = None) -> Any:
        return self[key]


class BackupCatalogStore:
    """The six catalog tables (SQLite or PostgreSQL, per the store declaration).

    Writers call one method per event - a run started, a file written, a file checked, an attempt
    made - so a run that dies half way leaves every row it reached, which is what the evidence is
    for. Each method opens its own transaction.
    """

    def __init__(self, source: "str | Path | StoreTarget | StoreConfig", *,
                 key: str | None = None, password: str | None = None,
                 signer: data_signing.Signer | None = None) -> None:
        self.target = StoreTarget.coerce(source, key=key, password=password)
        self.sqlite_path = self.target.sqlite_path
        #: The node's data key that signs what this catalog writes - opened from the node's store at the
        #: first signed write when not given (``db.data_signing.signer_here``).
        self._signer_given = signer
        #: What the start's load of the step lists' seed did, when this process built the schema.
        self.seed_load: dict[str, Any] | None = None

    @classmethod
    def from_config(cls, config, *, key: str | None = None,
                    password: str | None = None) -> "BackupCatalogStore":
        return cls(StoreTarget.from_config(config, key=key, password=password))

    @property
    def backend(self) -> str:
        return self.target.store.backend

    def signer(self) -> data_signing.Signer:
        """The signer of this catalog's facts - :class:`dbabrain.db.data_signing.NoDataKey` by name when the node has
        no data key: asked before a signed write opens its transaction, so nothing is written then."""
        return self._signer_given if self._signer_given is not None else data_signing.signer_here()

    def connect(self):
        return self.target.connect()

    def initialize(self, *, force: bool = False) -> None:
        if not force and backend_mod.schema_is_ready("BackupCatalogStore", self.target):
            return
        # The step lists' seed is read before anything is built: a seed that breaks its model stops the start by
        # name with the store unchanged.
        seed = FS.read_seed()
        if not force and backend_mod.remote_schema_is_current(
                self.target, "BackupCatalogStore", CATALOG_SCHEMA_VERSION) and backend_mod.remote_schema_is_current(
                self.target, FS.SEED_OWNER, int(seed["revision"])):
            backend_mod.mark_schema_ready("BackupCatalogStore", self.target)
            return
        self.target.prepare()
        with self.connect() as conn:
            backend_mod.acquire_schema_lock(conn)
            conn.executescript(SCHEMA_SQL)
            _migrate(conn, self.backend)
            _install_first_checksum_guard(conn, self.backend)
            # A key not had in its lock wait leaves the version where it was: the next process tries again.
            if self.target.is_sqlite or store_keys.hold_foreign_keys(conn, store_keys.CATALOG_TABLES):
                backend_mod.record_schema_version(conn, "BackupCatalogStore", CATALOG_SCHEMA_VERSION)
            # A new version's list is followed; one the store holds is left alone.
            self.seed_load = FS.hold_seed(conn, seed, app_version=_app_version())
            backend_mod.record_schema_version(conn, FS.SEED_OWNER, int(seed["revision"]))
        backend_mod.mark_schema_ready("BackupCatalogStore", self.target)

    # ------------------------------------------------------------------ #
    # Backup side
    # ------------------------------------------------------------------ #
    def _started(self, values: dict[str, Any], clock: run_clock.RunClock | None) -> run_clock.RunClock | None:
        """The run's start: its clock's - one this store takes now when the caller names no start - or the
        ``started_at`` the caller gives, whose end is then the caller's to give. Both at once is two starts."""
        if clock is not None and "started_at" in values:
            raise BackupCatalogError("a run starts once: give its clock or its started_at, not both.")
        if clock is None and "started_at" not in values:
            clock = run_clock.RunClock.start()
        if clock is not None:
            values["started_at"] = clock.started_at
        return clock

    def _hold_clock(self, table: str, run_id: int, clock: run_clock.RunClock | None) -> None:
        if clock is not None:
            _RUN_CLOCKS[(self.target.describe(), table, int(run_id))] = clock

    def _run_end(self, conn: Any, table: str, key: str, run_id: int) -> str:
        """The end of a run this process started: its start plus its length on the monotonic clock.
        Refused by name for a run this process holds no clock of - its end was not measured here - or a clock
        whose start is not the row's (another run that reused the id in a store made again)."""
        clock = _RUN_CLOCKS.get((self.target.describe(), table, int(run_id)))
        row = conn.execute(f"SELECT started_at FROM {table} WHERE {key} = ?", (int(run_id),)).fetchone()
        if row is None:
            raise BackupCatalogError(f"no {table} row has {key} {run_id}.")
        if clock is None or run_clock.moment_text(clock.started_at) != run_clock.moment_text(row["started_at"]):
            raise BackupCatalogError(
                f"{table} {key} {run_id}: this process did not start it, so its length was not measured here - its "
                "end is its start plus that length (lib.run_clock), and is given by the process that ran it. "
                "Nothing was written.")
        return clock.ended_at()

    def start_backup_run(self, *, clock: run_clock.RunClock | None = None, **values: Any) -> int:
        values = _known("backup_runs", values)
        clock = self._started(values, clock)
        _require(values, "backup_id", "server_id", "engine")
        _one_of(values, "engine", I.ENGINES)
        _one_of(values, "level", I.BACKUP_LEVELS)
        self.initialize()
        with self.connect() as conn:
            backup_run_id = _insert(conn, "backup_runs", values)
        self._hold_clock("backup_runs", backup_run_id, clock)
        return backup_run_id

    def finish_backup_run(self, backup_run_id: int, *, status: str, **values: Any) -> None:
        """Close a run: ``ended_at`` the caller's, or - named none - the clock this process started it with
        (:meth:`_run_end`). An end before the run's start is refused by name, never stored."""
        _one_of({"status": status}, "status", I.BACKUP_RUN_STATUSES)
        values = _known("backup_runs", {"status": status, **values})
        _one_of(values, "engine_verify", I.ENGINE_VERIFY_RESULTS)
        self.initialize()
        with self.connect() as conn:
            if "ended_at" not in values:
                values["ended_at"] = self._run_end(conn, "backup_runs", "backup_run_id", int(backup_run_id))
            _hold_order(conn, "backup_runs", "backup_run_id", int(backup_run_id), values["ended_at"])
            _update(conn, "backup_runs", "backup_run_id", int(backup_run_id), values)

    def record_backup(self, *, run: dict[str, Any], files: list[dict[str, Any]],
                      backup_run_id: int | None = None) -> int:
        """A finished backup run and every file it wrote, in one transaction.

        Written at the end because the files are known only then - the script prints them as its
        receipt. One transaction, so the store never holds a run with half its files. A DIFF, an
        incremental or a log is linked to the newest FULL of the same database on the same server
        (``chain_parent_file_id``), which is what lets a restore read its chain from here. The newest
        full **whatever its state**: the link asked for one still ``present``, and a full
        released to the repository is ``pruned`` on its server - so every file written after the
        release was linked to an older full left there, or to none (found on the estate).

        ``backup_run_id``: the run step 0 opened ``RUNNING`` for its steps (2.5.0) - written whole now,
        with its files; one that is not this entry's open run is refused by name.
        """
        run = _known("backup_runs", dict(run))
        _require(run, "backup_id", "server_id", "engine", "started_at", "status")
        _one_of(run, "engine", I.ENGINES)
        _one_of(run, "level", I.BACKUP_LEVELS)
        _one_of(run, "status", I.BACKUP_RUN_STATUSES)
        # Before anything is written: two runs were once stored ending before they started.
        if run_clock.ended_before_started(run["started_at"], run.get("ended_at")):
            raise BackupCatalogError(run_clock.refused_end("backup_runs", "backup_id", run["backup_id"],
                                                           run["started_at"], run["ended_at"]))
        rows = [_known("backup_files", dict(item)) for item in files]
        for item in rows:
            _require(item, "server_id", "engine", "file_name", "file_type", "file_path", "verdict")
            _one_of(item, "file_type", I.FILE_TYPES)
            _one_of(item, "verdict", I.BACKUP_FILE_VERDICTS)
        full_types = tuple(t for t, level in I.LEVEL_OF_FILE_TYPE.items() if level == "full")
        signer = self.signer()
        self.initialize()
        with self.connect() as conn:
            if backup_run_id is None:
                backup_run_id = _insert(conn, "backup_runs", run)
            else:
                held = conn.execute("SELECT backup_id, status, started_at FROM backup_runs WHERE backup_run_id = ?",
                                    (int(backup_run_id),)).fetchone()
                if (held is None or str(held["status"]) != "RUNNING" or held["backup_id"] != run["backup_id"]
                        or run_clock.moment_text(held["started_at"]) != run_clock.moment_text(run["started_at"])):
                    raise BackupCatalogError(f"backup run {backup_run_id} is not the open run of {run['backup_id']} "
                                             f"started {run['started_at']} - nothing was written.")
                _update(conn, "backup_runs", "backup_run_id", int(backup_run_id),
                        {key: value for key, value in run.items() if key != "started_at"})
            for item in rows:
                item["backup_run_id"] = backup_run_id
                if (I.LEVEL_OF_FILE_TYPE.get(item["file_type"]) in ("diff", "log")
                        and item.get("chain_parent_file_id") is None):
                    marks = ", ".join("?" for _ in full_types)
                    parent = conn.execute(
                        f"SELECT file_id FROM backup_files WHERE server_id = ? AND database_name = ? "
                        f"AND file_type IN ({marks}) "
                        f"ORDER BY file_id DESC LIMIT 1",
                        (item["server_id"], item.get("database_name") or "", *full_types)).fetchone()
                    if parent is not None:
                        item["chain_parent_file_id"] = int(parent["file_id"])
                _insert_chained(conn, item, signer)
            return backup_run_id

    def verify_row_chain(self, *, backup_id: str = "") -> dict[str, Any]:
        """Walk each entry's rows in order and recompute their row_hash. A row edited after it
        was written breaks its own hash and every one after it; the first broken row is named. Rows
        from before the chain (no row_hash, older than the first hashed row) are counted, not judged;
        an unhashed row after a hashed one is a row written past the chain, and is a break."""
        self.initialize()
        clause, params = ("WHERE backup_id = ?", (backup_id,)) if backup_id else ("", ())
        with self.connect() as conn:
            rows = [dict(r) for r in conn.execute(
                f"SELECT file_id, row_hash, checksum_taken_late_at, {', '.join(CHAIN_FIELDS)} FROM backup_files {clause} "
                "ORDER BY backup_id, file_id", params).fetchall()]
            # A corrected column is hashed as it was written: the correction is recorded, not hidden.
            written = _first_values(conn)
        entries: dict[str, dict[str, Any]] = {}
        previous: dict[str, str | None] = {}
        for row in rows:
            entry = str(row["backup_id"] or "")
            state = entries.setdefault(entry, {"backup_id": entry, "rows": 0, "chained": 0, "before_chain": 0,
                                               "corrected": 0, "broken_at": None})
            state["rows"] += 1
            if state["broken_at"] is not None:
                continue
            if not row["row_hash"]:
                if entry in previous:
                    state["broken_at"] = {"file_id": row["file_id"], "file_name": row["file_name"],
                                          "why": "no row_hash after the chain began"}
                else:
                    state["before_chain"] += 1
                continue
            first = written.get(int(row["file_id"]), {})
            state["corrected"] += 1 if first else 0
            expected = row_hash(_as_written(row, first), previous.get(entry))
            if expected != row["row_hash"]:
                state["broken_at"] = {"file_id": row["file_id"], "file_name": row["file_name"],
                                      "why": "the row is not what was written, or a row before it was removed"}
                continue
            previous[entry] = row["row_hash"]
            state["chained"] += 1
        broken = [e for e in entries.values() if e["broken_at"] is not None]
        # And each entry's rows held to the node's data key: one command says both (R43). A node that
        # holds no key still has its chain judged; why the signatures were not read is said instead.
        unread = ""
        try:
            verdicts = self.file_verdicts([int(r["file_id"]) for r in rows])
        except data_signing.NoDataKey as exc:
            verdicts, unread = {}, str(exc)
        for state in entries.values():
            state["signatures"] = None if unread else {verdict: 0 for verdict in data_signing.ds.VERDICTS}
        for row in rows if not unread else ():
            verdict = verdicts.get(int(row["file_id"]))
            if verdict is not None:
                entries[str(row["backup_id"] or "")]["signatures"][verdict.state] += 1
        return {"entries": sorted(entries.values(), key=lambda e: e["backup_id"]), "broken": len(broken),
                "signatures_unread": unread or None}

    # ----------------------------------------------------------------------------------------------------------- #
    # The rows written before the catalog signed (phase 2.4)
    # ----------------------------------------------------------------------------------------------------------- #
    def signing_run(self) -> dict[str, Any] | None:
        """The one run that signed the rows written before signing, or None while none has (``data_signing_runs``)."""
        self.initialize()
        with self.connect() as conn:
            row = conn.execute("SELECT signing_run_id, dkid, started_at, ended_at, by_whom, counts_json "
                               "FROM data_signing_runs").fetchone()
        return dict(row) if row is not None else None

    def signing_refusals(self, table: str) -> dict[int, str]:
        """``{row_id: why}`` - the rows of ``table`` the signing of the rows written before refused: refused for
        ever, whatever signature they carry later."""
        self.initialize()
        with self.connect() as conn:
            return {int(r["row_id"]): str(r["why"]) for r in conn.execute(
                "SELECT row_id, why FROM data_signing_refusals WHERE table_name = ?", (table,)).fetchall()}

    def file_verdicts(self, file_ids: Iterable[int], *, signer: data_signing.Signer | None = None,
                      repository: bool = False, read_from: dict[int, str] | None = None) -> dict[int, Any]:
        """``{file_id: lib.data_signature.Verdict}`` - each file's signed facts as a restore, a prune or a release acts
        on them (phase 2.5): its row as written and its hash, its late checksum when it was hashed late, where
        its repository copy is (``repository``: the copy is what is read; ``read_from``: ``{file_id: server_id}`` the
        file is read from - its copy's where that server is its repository), and each correction of it. The first fact
        that does not verify is the file's verdict; a row the signing of the rows written before refused says so first
        (``refused_at_migration``), whatever it carries now. A file the catalog does not hold is absent."""
        ids = sorted({int(i) for i in file_ids})
        if not ids:
            return {}
        signer = signer or self.signer()
        refused = self.signing_refusals("backup_files")
        refused_corrections = self.signing_refusals("catalog_corrections")
        columns = ", ".join(dict.fromkeys(("file_id", "row_hash", "checksum_taken_late_at", *CHAIN_FIELDS,
                                           *data_signing.FIELDS["late_checksum"], *data_signing.FIELDS["offload"],
                                           "row_sig", "late_sig", "offload_sig")))
        rows: list[dict[str, Any]] = []
        corrections: dict[int, list[dict[str, Any]]] = {}
        written: dict[int, dict[str, Any]] = {}
        with self.connect() as conn:
            for start in range(0, len(ids), 500):
                part = ids[start:start + 500]
                marks = ", ".join("?" for _ in part)
                rows += [dict(r) for r in conn.execute(
                    f"SELECT {columns} FROM backup_files WHERE file_id IN ({marks})", tuple(part)).fetchall()]
                written.update(_first_values(conn, part))
                for r in conn.execute(f"SELECT {', '.join(data_signing.FIELDS['correction'])}, sig FROM "
                                      f"catalog_corrections WHERE file_id IN ({marks}) ORDER BY correction_id",
                                      tuple(part)).fetchall():
                    corrections.setdefault(int(r["file_id"]), []).append(dict(r))
        found: dict[int, Any] = {}
        for row in rows:
            file_id = int(row["file_id"])
            verdict = signer.verdict("backup_file", data_signing.fields_of("backup_file", {
                **_as_written(row, written.get(file_id, {})), "file_id": file_id, "row_hash": row["row_hash"]}),
                row["row_sig"], refused.get(file_id, ""))
            if verdict.ok and row.get("checksum_taken_late_at") is not None:
                verdict = signer.verdict("late_checksum", data_signing.fields_of("late_checksum", row), row["late_sig"])
            from_repository = repository or bool(read_from and row.get("offload_server_id")
                                                 and read_from.get(file_id) == row["offload_server_id"])
            if verdict.ok and from_repository:
                verdict = signer.verdict("offload", data_signing.fields_of("offload", row), row["offload_sig"])
            for correction in corrections.get(file_id, ()) if verdict.ok else ():
                verdict = signer.verdict("correction", data_signing.fields_of("correction", correction),
                                         correction["sig"], refused_corrections.get(int(correction["correction_id"]), ""))
                if not verdict.ok:
                    break
            found[file_id] = verdict
        return found

    def plan_verdicts(self, restore_run_ids: Iterable[int], *,
                      signer: data_signing.Signer | None = None) -> dict[int, Any]:
        """``{restore_run_id: lib.data_signature.Verdict}`` - each run's planned chain held to its signature:
        a restore goes on from an unfinished run's plan only when this node signed it."""
        ids = sorted({int(i) for i in restore_run_ids})
        if not ids:
            return {}
        signer = signer or self.signer()
        refused = self.signing_refusals("restore_runs")
        found: dict[int, Any] = {}
        with self.connect() as conn:
            for run_id in ids:
                row = conn.execute("SELECT plan_sig FROM restore_runs WHERE restore_run_id = ?", (run_id,)).fetchone()
                if row is None:
                    continue
                chain = [dict(r) for r in conn.execute(
                    f"SELECT {', '.join(data_signing.PLAN_FIELDS)} FROM restore_chain_files WHERE restore_run_id = ? "
                    "ORDER BY position", (run_id,)).fetchall()]
                found[run_id] = signer.verdict("restore_plan", data_signing.plan_fields(run_id, chain),
                                               row["plan_sig"], refused.get(run_id, ""))
        return found

    @declared(answers="output_catalog_sign_existing")
    def sign_existing(self, *, signer: data_signing.Signer, apply: bool, by: str,
                      app_version: str = "") -> dict[str, Any]:
        """Sign the rows written before the catalog signed - once per node, on the admin's word (phase 2.4).

        The highest id of each signed table is read first: a row written later was signed by its writer and is not
        touched. Each entry's backup files are walked as ``catalog-verify-chain`` walks them - a row whose hash holds
        is signed; a row from before the chain began is signed **as found** and counted apart; a row whose hash does not
        hold, and every row of its entry after it, is **refused** and named. Then each late checksum and repository
        copy of a file not refused; each proven copy whose hashes prove it and whose file is not refused; each RMAN
        chain that reads as one; each correction of a file not refused; each restore's plan none of whose files is
        refused. A refused row stays refused: a restore names it, and its file is restorable with the engine's own
        tools only.

        The trust is stated plainly: what the catalog holds at the first key is signed on the admin's word, and this
        run records how much - the answer and ``data_signing_runs`` carry every count. Without ``apply`` nothing is
        written; a second applied run is refused naming the first."""
        if not str(by or "").strip():
            raise BackupCatalogError("by is required: the signing of the rows written before says who asked for it.")
        self.initialize()
        started = utc_now_text()
        counts: dict[str, dict[str, int]] = {kind: {"signed": 0, "as_found": 0, "refused": 0, "already": 0}
                                              for kind in data_signing.COLUMN_OF}
        refusals: list[tuple[str, int, str]] = []
        updates: list[tuple[str, str, str, str, int]] = []
        with self.connect() as conn:
            held = conn.execute("SELECT signing_run_id, started_at, by_whom FROM data_signing_runs").fetchone()
            if held is not None:
                raise BackupCatalogError(
                    f"the rows written before signing were signed once already - signing run {held['signing_run_id']}"
                    f" of {held['started_at']} by {held['by_whom']}. Nothing was written.")
            snapshot = {table: int((conn.execute(f"SELECT MAX({column}) AS n FROM {table}").fetchone()["n"]) or 0)
                        for table, column in (("backup_files", "file_id"), ("restore_run_files", "run_file_id"),
                                              ("backup_runs", "backup_run_id"), ("catalog_corrections", "correction_id"),
                                              ("restore_runs", "restore_run_id"))}
            written = _first_values(conn)
            refused_files: dict[int, str] = {}
            file_columns = ", ".join(dict.fromkeys(("file_id", "row_hash", "checksum_taken_late_at", *CHAIN_FIELDS,
                                                    *data_signing.FIELDS["late_checksum"],
                                                    *data_signing.FIELDS["offload"], "row_sig", "late_sig",
                                                    "offload_sig")))
            entries = [r["backup_id"] for r in conn.execute(
                "SELECT DISTINCT backup_id FROM backup_files WHERE file_id <= ?", (snapshot["backup_files"],)).fetchall()]

            def sign(kind: str, fields: dict[str, str | None], row_id: int, id_column: str) -> None:
                table, column = data_signing.COLUMN_OF[kind]
                updates.append((table, column, id_column, signer.sign(kind, fields), int(row_id)))

            def refuse(kind: str, table: str, row_id: int, why: str) -> None:
                counts[kind]["refused"] += 1
                refusals.append((table, int(row_id), why))

            for entry in entries:
                rows = [dict(r) for r in conn.execute(
                    f"SELECT {file_columns} FROM backup_files WHERE backup_id IS NOT DISTINCT FROM ? AND file_id <= ? "
                    "ORDER BY file_id", (entry, snapshot["backup_files"])).fetchall()]
                previous: str | None = None
                chained = False
                broken = ""
                for row in rows:
                    file_id = int(row["file_id"])
                    if not broken and not row["row_hash"] and chained:
                        broken = f"file_id {file_id} has no row hash after its entry's chain began"
                    elif not broken and row["row_hash"]:
                        if row_hash(_as_written(row, written.get(file_id, {})), previous) != row["row_hash"]:
                            broken = (f"file_id {file_id}: the row is not what was written, or a row before it was "
                                      "removed")
                    if broken:
                        why = broken if broken.startswith(f"file_id {file_id}") else f"after the break of its entry: {broken}"
                        refused_files[file_id] = why
                        refuse("backup_file", "backup_files", file_id, why)
                        continue
                    if row["row_hash"]:
                        chained, previous = True, row["row_hash"]
                    if row["row_sig"]:
                        counts["backup_file"]["already"] += 1
                    else:
                        counts["backup_file"]["signed" if row["row_hash"] else "as_found"] += 1
                        sign("backup_file", data_signing.fields_of("backup_file", {
                            **_as_written(row, written.get(file_id, {})), "file_id": file_id,
                            "row_hash": row["row_hash"]}), file_id, "file_id")
                    for kind, present, column in (
                            ("late_checksum", row.get("checksum_taken_late_at") is not None, "late_sig"),
                            ("offload", row.get("offload_state") is not None or row.get("source_deleted_at") is not None,
                             "offload_sig")):
                        if not present:
                            continue
                        if row[column]:
                            counts[kind]["already"] += 1
                        else:
                            counts[kind]["signed"] += 1
                            sign(kind, data_signing.fields_of(kind, row), file_id, "file_id")
            for row in [dict(r) for r in conn.execute(
                    f"SELECT {', '.join(data_signing.FIELDS['correction'])}, sig FROM catalog_corrections "
                    "WHERE correction_id <= ? ORDER BY correction_id", (snapshot["catalog_corrections"],)).fetchall()]:
                if row["sig"]:
                    counts["correction"]["already"] += 1
                elif int(row["file_id"]) in refused_files:
                    refuse("correction", "catalog_corrections", row["correction_id"],
                           f"its file was refused - {refused_files[int(row['file_id'])]}")
                else:
                    counts["correction"]["signed"] += 1
                    sign("correction", data_signing.fields_of("correction", row), row["correction_id"],
                         "correction_id")
            proven = ", ".join(f"'{v}'" for v in I.PROVEN_VERDICTS)
            for row in [dict(r) for r in conn.execute(
                    f"SELECT {', '.join(data_signing.FIELDS['copy_proof'])}, proof_sig FROM restore_run_files "
                    f"WHERE run_file_id <= ? AND verdict IN ({proven}) ORDER BY run_file_id",
                    (snapshot["restore_run_files"],)).fetchall()]:
                if row["proof_sig"]:
                    counts["copy_proof"]["already"] += 1
                elif row["file_id"] is not None and int(row["file_id"]) in refused_files:
                    refuse("copy_proof", "restore_run_files", row["run_file_id"],
                           f"the file it copied was refused - {refused_files[int(row['file_id'])]}")
                elif not row["checksum_target_after_copy"] or row["checksum_target_after_copy"] != (
                        row["checksum_source_before_copy"] or row["checksum_after_backup"]):
                    refuse("copy_proof", "restore_run_files", row["run_file_id"],
                           f"verdict {row['verdict']}, and its copy's hash is not its source's: not a proven copy")
                else:
                    counts["copy_proof"]["signed"] += 1
                    sign("copy_proof", data_signing.fields_of("copy_proof", row), row["run_file_id"], "run_file_id")
            for row in [dict(r) for r in conn.execute(
                    "SELECT backup_run_id, rman_chain_json, chain_sig FROM backup_runs WHERE backup_run_id <= ? "
                    "AND rman_chain_json IS NOT NULL ORDER BY backup_run_id", (snapshot["backup_runs"],)).fetchall()]:
                raw = row["rman_chain_json"]
                try:
                    recorded = json.loads(raw) if isinstance(raw, str) else dict(raw)
                    # Either shape record_rman_chain writes: the pieces RMAN named, or why it could not be asked (an
                    # honest record, and never a chain).
                    reads = isinstance(recorded, dict) and (isinstance(recorded.get("pieces"), list)
                                                            or bool(str(recorded.get("error") or "").strip()))
                except (TypeError, ValueError):
                    reads = False
                if row["chain_sig"]:
                    counts["rman_chain"]["already"] += 1
                elif not reads:
                    refuse("rman_chain", "backup_runs", row["backup_run_id"], "its RMAN chain does not read as one")
                else:
                    counts["rman_chain"]["signed"] += 1
                    sign("rman_chain", data_signing.fields_of("rman_chain", row), row["backup_run_id"],
                         "backup_run_id")
            for row in [dict(r) for r in conn.execute(
                    "SELECT r.restore_run_id, r.plan_sig FROM restore_runs r WHERE r.restore_run_id <= ? AND EXISTS "
                    "(SELECT 1 FROM restore_chain_files c WHERE c.restore_run_id = r.restore_run_id) "
                    "ORDER BY r.restore_run_id", (snapshot["restore_runs"],)).fetchall()]:
                run_id = int(row["restore_run_id"])
                chain = [dict(r) for r in conn.execute(
                    f"SELECT {', '.join(data_signing.PLAN_FIELDS)} FROM restore_chain_files WHERE restore_run_id = ? "
                    "ORDER BY position", (run_id,)).fetchall()]
                hit = next((int(c["file_id"]) for c in chain if c["file_id"] is not None
                            and int(c["file_id"]) in refused_files), None)
                if row["plan_sig"]:
                    counts["restore_plan"]["already"] += 1
                elif hit is not None:
                    refuse("restore_plan", "restore_runs", run_id, f"file_id {hit} of its plan was refused")
                else:
                    counts["restore_plan"]["signed"] += 1
                    sign("restore_plan", data_signing.plan_fields(run_id, chain), run_id, "restore_run_id")
            answer: dict[str, Any] = {
                "applied": bool(apply), "signing_run_id": None, "dkid": signer.signing, "snapshot": snapshot,
                "counts": counts, "refused_total": len(refusals),
                "refused": [{"table": t, "row_id": i, "why": w} for t, i, w in refusals[:50]]}
            if not apply:
                return answer
            run_id = _insert(conn, "data_signing_runs", {
                "dkid": signer.signing, "started_at": started, "ended_at": started,
                "snapshot_json": json.dumps(snapshot, sort_keys=True), "counts_json": "{}", "by_whom": str(by).strip(),
                "app_version": app_version})
            for table, column, id_column, signature, row_id in updates:
                conn.execute(f"UPDATE {table} SET {column} = ? WHERE {id_column} = ?", (signature, row_id))
            for table, row_id, why in refusals:
                _insert(conn, "data_signing_refusals", {"signing_run_id": run_id, "table_name": table,
                                                        "row_id": row_id, "why": why})
            conn.execute("UPDATE data_signing_runs SET ended_at = ?, counts_json = ? WHERE signing_run_id = ?",
                         (utc_now_text(), json.dumps(counts, sort_keys=True), run_id))
        return {**answer, "signing_run_id": run_id}

    @declared(answers="output_catalog_correct")
    def correct_file(self, *, file_id: int, column: str, value: str, was: str, reason: str, corrected_by: str,
                     apply: bool = False, app_version: str = "") -> dict[str, Any]:
        """Correct one column of one catalogued file, and record it with who and why (2.1).

        ``was`` is the value the asker says the row holds or held - never guessed:

        - the row holds ``was``: the new value is written to ``backup_files`` and to every row that copies a
          file's type (checks, restore files, copy attempts, chain files) - ``how`` ``applied``;
        - the row already holds ``value``: it was changed outside dbabrain, and only the record is written -
          ``how`` ``recorded`` - and only when the row's hash, taken over ``was``, is the hash it was written
          with. Without that proof the record would name a value the row never held.

        A hashed row whose hash no longer holds before the change is refused: something else changed it, and
        a correction would bury that. Without ``apply`` nothing is written; the answer says what would be.
        """
        # Only the type: a backup moment is given from its source's record, by correct_backup_times.
        if column not in CORRECTABLE_COLUMNS:
            raise BackupCatalogError(f"column must be one of {', '.join(CORRECTABLE_COLUMNS)}; got {column!r}.")
        allowed = I.FILE_TYPES
        for name, given in (("value", value), ("was", was)):
            if given not in allowed:
                raise BackupCatalogError(f"{name} must be one of {', '.join(allowed)}; got {given!r}.")
        if value == was:
            raise BackupCatalogError("value and was are the same: nothing to correct.")
        if not str(reason or "").strip() or not str(corrected_by or "").strip():
            raise BackupCatalogError("reason and by are required: a correction says who made it and why.")
        signer = self.signer() if apply else None
        self.initialize()
        with self.connect() as conn:
            row = conn.execute(f"SELECT file_id, row_hash, checksum_taken_late_at, {', '.join(CHAIN_FIELDS)} FROM backup_files "
                               "WHERE file_id = ?", (int(file_id),)).fetchone()
            if row is None:
                raise BackupCatalogError(f"no catalogued file has file_id {file_id}.")
            row = dict(row)
            previous = conn.execute(
                "SELECT row_hash FROM backup_files WHERE backup_id = ? AND row_hash IS NOT NULL AND file_id < ? "
                "ORDER BY file_id DESC LIMIT 1", (row["backup_id"], int(file_id))).fetchone()
            previous_hash = previous["row_hash"] if previous is not None else None
            first = _first_values(conn, [int(file_id)]).get(int(file_id), {})
            current = row[column]
            if current == was:
                how = "applied"
                holds = row["row_hash"] is None or row_hash(_as_written(row, first), previous_hash) == row["row_hash"]
                if not holds:
                    raise BackupCatalogError(
                        f"file_id {file_id}: its row hash does not hold as it stands - something changed it "
                        "outside a correction; catalog-verify-chain names the break. Nothing was written.")
            elif current == value:
                how = "recorded"
                if any(int(r["n"]) for r in conn.execute(
                        "SELECT COUNT(*) AS n FROM catalog_corrections WHERE file_id = ? AND column_name = ? "
                        "AND new_value = ?", (int(file_id), column, value)).fetchall()):
                    raise BackupCatalogError(
                        f"file_id {file_id}: a correction to {value} is already recorded. Nothing was written.")
                proven = _as_written(row, {column: was, **first})
                if row["row_hash"] is not None and row_hash(proven, previous_hash) != row["row_hash"]:
                    raise BackupCatalogError(
                        f"file_id {file_id} holds {value}, and its row hash does not hold for {column}={was}: "
                        f"the row was not written as {was}. Nothing was written.")
            else:
                raise BackupCatalogError(
                    f"file_id {file_id} holds {column}={current}, neither was ({was}) nor value ({value}). "
                    "Nothing was written.")
            counts = {"backup_files": 1}
            for table, where in _FILE_TYPE_COPIES:
                found = conn.execute(f"SELECT COUNT(*) AS n FROM {table} WHERE {where}", (int(file_id),)).fetchone()
                counts[table] = int(found["n"])
            answer = {"file_id": int(file_id), "file_name": row["file_name"], "backup_id": row["backup_id"],
                      "column": column, "was": was, "value": value, "how": how, "applied": bool(apply),
                      "rows": counts if how == "applied" else {}}
            if not apply:
                return answer
            changed = []
            if how == "applied":
                conn.execute(f"UPDATE backup_files SET {column} = ?, updated_at = ? WHERE file_id = ?",
                             (value, utc_now_text(), int(file_id)))
                changed.append("backup_files=1")
                for table, where in _FILE_TYPE_COPIES:
                    if counts[table]:
                        conn.execute(f"UPDATE {table} SET {column} = ? WHERE {where}", (value, int(file_id)))
                        changed.append(f"{table}={counts[table]}")
            correction_id = _insert(conn, "catalog_corrections", {
                "file_id": int(file_id), "column_name": column, "old_value": was, "new_value": value,
                "how": how, "tables_changed": ",".join(changed), "reason": str(reason).strip(),
                "corrected_by": str(corrected_by).strip(), "app_version": app_version,
                "corrected_at": utc_now_text()})
            data_signing.sign_row(conn, signer, "correction", "catalog_corrections", "correction_id", correction_id)
            answer["correction_id"] = correction_id
            return answer

    def corrections(self, *, file_id: int | None = None) -> list[dict[str, Any]]:
        """Every recorded correction, oldest first - or one file's."""
        self.initialize()
        clause, params = ("WHERE file_id = ? ", (int(file_id),)) if file_id is not None else ("", ())
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                f"SELECT * FROM catalog_corrections {clause}ORDER BY correction_id", params).fetchall()]

    @declared(answers="output_catalog_correct_run")
    def correct_run(self, *, table: str, run_id: int, column: str, value: str, reason: str, corrected_by: str,
                    apply: bool = False, app_version: str = "") -> dict[str, Any]:
        """Correct one column of one run row, where the store proves the new value, and record it (22).

        The run row takes the new value - every page and report reads it there, as a corrected file type is read
        off its row - and ``run_corrections`` keeps the value it held, what proves the new one, who and why.
        Only :data:`RUN_CORRECTABLE`'s columns, each held to its own proof:

        - ``backup_runs.ended_at``: only a run whose end is before its start, and only to its start plus
          its job's ``job_runs.duration_ms`` - the backup script's length on the monotonic clock - read from
          ``job_runs`` or ``job_runs_history``; any other value is refused, naming the one the store proves.
        - ``restore_runs.phase``: only ``error`` -> ``done``, for a restore whose every step finished -
          ended, every database checked ok and none failed, every chain file applied or passed over, every copied
          file proven - and whose error is a declaration refusal of fields the reference declares now. A run that
          really failed is refused, naming what failed.

        Without ``apply`` nothing is written; the answer says what would be. Raises :class:`BackupCatalogError`."""
        if table not in RUN_CORRECTABLE:
            raise BackupCatalogError(f"table must be one of {', '.join(RUN_CORRECTABLE)}; got {table!r}.")
        key, columns = RUN_CORRECTABLE[table]
        if column not in columns:
            raise BackupCatalogError(
                f"{table}.{column} is not corrected: a run correction changes only "
                f"{', '.join(f'{t}.{c}' for t, (_k, cs) in RUN_CORRECTABLE.items() for c in cs)}.")
        if not str(reason or "").strip() or not str(corrected_by or "").strip():
            raise BackupCatalogError("reason and by are required: a correction says who made it and why.")
        self.initialize()
        with self.connect() as conn:
            found = conn.execute(f"SELECT * FROM {table} WHERE {key} = ?", (int(run_id),)).fetchone()
            if found is None:
                raise BackupCatalogError(f"no {table} row has {key} {run_id}. Nothing was written.")
            row = dict(found)
            if column == "ended_at":
                was, proof = self._proven_end(conn, row, run_id=int(run_id), value=value)
            else:
                was, proof = _proven_done(conn, row, run_id=int(run_id), value=value)
            answer = {"table": table, "run_id": int(run_id), "column": column, "was": was, "value": value,
                      "proof": proof, "applied": bool(apply)}
            if not apply:
                return answer
            # Only the value read: a run another writer moved meanwhile is not corrected over.
            cursor = conn.execute(f"UPDATE {table} SET {column} = ? WHERE {key} = ? AND {column} = ?",
                                  (value, int(run_id), row[column]))
            if not getattr(cursor, "rowcount", 0):
                raise BackupCatalogError(f"{table} {key} {run_id}: its {column} changed while it was read. "
                                         "Nothing was written.")
            changed = [f"{table}=1"]
            if table == "restore_runs":
                # Each backup file it used says the run's result on its own row (_mark_used): moved with it.
                _mark_used(conn, restore_run_id=int(run_id))
                used = conn.execute("SELECT COUNT(*) AS n FROM backup_files WHERE last_restore_run_id = ?",
                                    (int(run_id),)).fetchone()
                if int(used["n"]):
                    changed.append(f"backup_files={int(used['n'])}")
            answer["tables_changed"] = ",".join(changed)
            answer["correction_id"] = _insert(conn, "run_corrections", {
                key: int(run_id), "column_name": column, "old_value": was, "new_value": value, "proof": proof,
                "tables_changed": answer["tables_changed"], "reason": str(reason).strip(),
                "corrected_by": str(corrected_by).strip(), "app_version": app_version,
                "corrected_at": utc_now_text()})
            return answer

    def _proven_end(self, conn: Any, row: dict[str, Any], *, run_id: int, value: str) -> tuple[str, str]:
        """``(was, proof)`` for a backup run's ``ended_at`` - or :class:`BackupCatalogError` naming why not."""
        started, ended = row["started_at"], row["ended_at"]
        if ended is None:
            raise BackupCatalogError(f"backup_runs {run_id} has no end: an open run is closed by its own process, "
                                     "not corrected. Nothing was written.")
        if not run_clock.ended_before_started(started, ended):
            raise BackupCatalogError(
                f"backup_runs {run_id} ended at {run_clock.moment_text(ended)}, not before its start "
                f"{run_clock.moment_text(started)}: only an end before its start is corrected. Nothing was written.")
        given = str(value or "").strip()
        if not given.endswith("Z") or run_clock.moment_text(given) is None:
            raise BackupCatalogError(f"value must be a UTC moment ending in Z; got {value!r}. Nothing was written.")
        if run_clock.ended_before_started(started, given):
            raise BackupCatalogError(f"value {given} is before the run's start {run_clock.moment_text(started)}. "
                                     "Nothing was written.")
        job_run_id = row.get("job_run_id")
        if job_run_id is None:
            raise BackupCatalogError(f"backup_runs {run_id} names no job_runs row, so no length of it was measured "
                                     "to prove an end by. Nothing was written.")
        measured = None
        for log in ("job_runs", "job_runs_history"):
            if _has_table(conn, self.backend, log):
                hit = conn.execute(f"SELECT duration_ms FROM {log} WHERE log_id = ?", (int(job_run_id),)).fetchone()
                if hit is not None:
                    measured = (log, hit["duration_ms"])
                    break
        if measured is None or measured[1] is None:
            where = ("is in neither job_runs nor job_runs_history" if measured is None
                     else f"holds no duration_ms in {measured[0]}")
            raise BackupCatalogError(f"backup_runs {run_id}: job run {job_run_id} {where} - no measured length to "
                                     "prove an end by. Nothing was written.")
        log, duration_ms = measured[0], int(measured[1])
        proven = run_clock.end_after(started, duration_ms / 1000)
        proof = (f"started_at {run_clock.moment_text(started)} + {log} {job_run_id}.duration_ms {duration_ms} - the "
                 "backup script's length on the monotonic clock")
        if run_clock.moment_text(given) != run_clock.moment_text(proven):
            raise BackupCatalogError(f"value {given} is not the end the store proves: {proven} = {proof}. "
                                     "Nothing was written.")
        return str(run_clock.moment_text(ended)), proof

    def run_corrections(self, *, table: str = "", run_id: int | None = None) -> list[dict[str, Any]]:
        """Every recorded run correction, oldest first - or one run's (``table`` and ``run_id``)."""
        self.initialize()
        clause, params = "", ()
        if run_id is not None:
            if table not in RUN_CORRECTABLE:
                raise BackupCatalogError(f"table must be one of {', '.join(RUN_CORRECTABLE)}; got {table!r}.")
            clause, params = f"WHERE {RUN_CORRECTABLE[table][0]} = ? ", (int(run_id),)
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                f"SELECT * FROM run_corrections {clause}ORDER BY run_correction_id", params).fetchall()]

    def chain_files(self, *, backup_id: str = "", server_id: str = "") -> list[dict[str, Any]]:
        """Every file of an entry - or of every entry of a server (0.39.0) - whatever its state, with what
        makes a chain of it - the full it belongs to (``chain_parent_file_id``, NULL on the full itself) -
        and its verification. Not only the files still ``present``: a file the scrub found changed
        would drop out of its chain, and the chain would read as verified."""
        if not (backup_id or server_id):
            raise ValueError("chain_files needs a backup_id or a server_id.")
        self.initialize()
        column, value = ("server_id", server_id) if server_id else ("backup_id", backup_id)
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT file_id, backup_id, server_id, database_name, file_type, file_name, chain_parent_file_id, "
                "COALESCE(backup_ended_at, created_at) AS ended_at, verdict, state, on_disk, checksum_matches, "
                "last_checked_at, last_check_result, offload_state, last_restore_at, last_restore_result "
                f"FROM backup_files WHERE {column} = ? ORDER BY file_id", (value,)).fetchall()]

    def chain_rows(self, server_id: str, *, levels: tuple[str, ...], since: str = "") -> list[dict[str, Any]]:
        """A server's files of ``levels`` (``full``, ``diff``, ``log``) that ended at or after ``since``,
        oldest first, each with where it stands - what a page reads to say which files a restore of
        one of them needs (0.38.0). By server and time, **not** by ``chain_parent_file_id``:
        that link was written as "the newest full still on the server", so every diff and log taken
        after its full had been released to the repository points at an older full, or at none - and
        a row's link is under its ``row_hash``, never rewritten. Few columns: a week of quarter-hourly
        logs for a dozen databases is thousands of rows."""
        types = tuple(t for t, level in I.LEVEL_OF_FILE_TYPE.items() if level in levels)
        if not types:
            return []
        self.initialize()
        marks = ", ".join("?" for _ in types)
        moment = "COALESCE(backup_ended_at, created_at)"
        with self.connect() as conn:
            return backend_mod.dict_rows(conn.execute(
                f"SELECT file_id, backup_run_id, server_id, database_name, engine, file_type, file_name, {moment} AS ended_at, "
                "verdict, state, on_disk, source_deleted_at, pruned_by, offload_state, offload_server_id, "
                # A file its server can no longer read: the pages say when and the host's words, and the
                # window it breaks from the backup's own start - lib.integrity.chain_gap's moment.
                "damaged_at, damaged_why, backup_started_at, "
                f"offload_verified_at, {', '.join(chain_coordinates.COLUMNS)} "
                f"FROM backup_files WHERE server_id = ? AND file_type IN ({marks}) "
                f"AND (? = '' OR {moment} >= ?) ORDER BY {moment}, file_id",
                # The moment's own parameter is NULL when none is asked: '' is no timestamptz.
                (server_id, *types, since, since or None)))

    def first_signal(self, *, backup_id: str) -> str | None:
        """The earliest moment a stored file of the entry was found changed or gone - the first
        sign of an attack the catalog holds. A chain that ended before it is a clean candidate."""
        self.initialize()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT MIN(c.checked_at) AS at FROM backup_file_checks c JOIN backup_files f ON f.file_id = c.file_id "
                "WHERE f.backup_id = ? AND c.result IN ('mismatch', 'missing')", (backup_id,)).fetchone()
        return str(row["at"]) if row is not None and row["at"] else None

    def oldest_kept_base(self, *, server_id: str) -> str | None:
        """When the oldest full base backup the catalog still holds as present on a server began - the
        line ``pg_archivecleanup`` cuts the WAL archive at (its START WAL)."""
        self.initialize()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT MIN(COALESCE(backup_started_at, backup_ended_at, created_at)) AS at FROM backup_files "
                "WHERE server_id = ? AND file_type = 'FULL_BASE' AND state = 'present'", (server_id,)).fetchone()
        return str(row["at"]) if row is not None and row["at"] else None

    def level_0_runs(self, *, server_id: str, database_name: str) -> list[dict[str, Any]]:
        """Each RMAN level 0 taken of a database, oldest first: ``{started_at, checkpoint, incarnation}`` - the first change
        a restore from it needs is its earliest datafile checkpoint, ``None`` where one of its pieces states none it can be read of.
        Whatever became of its files: which one a recovery window starts from is a matter of when it was taken."""
        self.initialize()
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT backup_run_id, COALESCE(backup_started_at, backup_ended_at, created_at) AS at, chain_checkpoint, "
                "chain_timeline FROM backup_files WHERE server_id = ? AND database_name = ? AND file_type = 'RMAN_L0' "
                "AND verdict = 'ok' AND chain_checkpoint IS NOT NULL ORDER BY at, file_id", (server_id, database_name)).fetchall()
        runs: dict[Any, dict[str, Any]] = {}
        for row in rows:
            # Compared as integers here, as every coordinate is (lib.chain_coordinates).
            at = chain_coordinates.as_int(row["chain_checkpoint"])
            run = runs.setdefault(row["backup_run_id"], {"started_at": str(row["at"]), "checkpoint": at, "incarnation": row["chain_timeline"]})
            if at is not None and run["checkpoint"] is not None:
                run["checkpoint"] = min(run["checkpoint"], at)
        return list(runs.values())

    def retention_by_entry(self, *, server_id: str = "") -> list[dict[str, Any]]:
        """Each backup entry's retention as its newest run recorded it - what the pages show,
        read from the store: the reports never read the backup app's configuration.

        And how far back its logs really go (2.11): ``oldest_log_at``, the end of the oldest one that is still at its server or
        verified on the repository, and ``logs_gone``, how many expired there or were pruned with no copy left. A repository has a
        retention of its own, and an entry that states none was printed as kept without a limit while its logs went after 14 days."""
        self.initialize()
        of_server, params = ("AND server_id = ? ", (server_id,)) if server_id else ("", ())
        logs = ", ".join(f"'{kind}'" for kind, level in sorted(I.LEVEL_OF_FILE_TYPE.items()) if level == "log")
        with self.connect() as conn:
            rows = retention_rows(conn, server_id=server_id)
            held = {row["backup_id"]: row for row in conn.execute(
                "SELECT backup_id, MIN(CASE WHEN offload_state = 'verified' OR (state = 'present' AND source_deleted_at IS NULL) "
                "THEN backup_ended_at END) AS oldest_log_at, "
                "SUM(CASE WHEN offload_state = 'expired' OR (state = 'pruned' AND offload_state IS NULL) THEN 1 ELSE 0 END) AS logs_gone "
                f"FROM backup_files WHERE file_type IN ({logs}) {of_server}GROUP BY backup_id", params).fetchall()}
        for row in rows:
            one = held.get(row["backup_id"])
            row.update(oldest_log_at=one["oldest_log_at"] if one else None, logs_gone=int(one["logs_gone"] or 0) if one else 0)
        return rows

    def files_counted(self, *, server_id: str) -> dict[str, int]:
        """How many files of one server the catalog holds: ``logs`` (LOG, WAL, ARCHIVELOG) and ``others``."""
        self.initialize()
        counted = {"logs": 0, "others": 0}
        with self.connect() as conn:
            for row in conn.execute("SELECT file_type, COUNT(*) AS n FROM backup_files WHERE server_id = ? GROUP BY file_type", (server_id,)).fetchall():
                counted["logs" if I.LEVEL_OF_FILE_TYPE.get(str(row["file_type"] or "").upper()) == "log" else "others"] += int(row["n"])
        return counted

    def backup_run_files(self, backup_run_id: int) -> list[dict[str, Any]]:
        """The files one backup run wrote."""
        self.initialize()
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT file_id, file_name, database_name, file_type, size_bytes FROM backup_files "
                "WHERE backup_run_id = ? ORDER BY file_id", (int(backup_run_id),)).fetchall()]

    def earlier_sizes(self, *, backup_id: str, database_name: str, file_type: str, before_run: int | None,
                      limit: int = 20, file_name: str = "") -> list[int]:
        """The sizes of the same entry's, database's and type's files before this run, newest first -
        the history a new file's size is held to. A base backup's file (``<stamp>_<level>/<part>``)
        is held to the same part of the earlier ones only: its base.tar.zst and its backup_manifest
        are one type and nothing alike in size."""
        self.initialize()
        part = file_name.split("/", 1)[1] if "/" in file_name else ""
        clause, extra = ("AND file_name LIKE ? ", (f"%/{part}",)) if part else ("", ())
        # Written only when there is a run to stop at: `? IS NULL` alone gives PostgreSQL nothing to type the
        # parameter by, so it refused the whole statement (42P18) and no size was ever compared on such a store.
        if before_run is not None:
            clause, extra = clause + "AND (backup_run_id IS NULL OR backup_run_id < ?) ", (*extra, int(before_run))
        with self.connect() as conn:
            return [int(row["size_bytes"]) for row in conn.execute(
                "SELECT size_bytes FROM backup_files WHERE backup_id = ? AND database_name = ? AND file_type = ? "
                f"AND size_bytes IS NOT NULL {clause}ORDER BY file_id DESC LIMIT ?",
                (backup_id, database_name, file_type, *extra, int(limit))).fetchall()]

    def stored_files(self, *, server_id: str, file_names: list[str]) -> dict[str, dict[str, Any]]:
        """The catalog's row for each named file of a server, newest first - what a restore's copy
        holds a file to. Backup file names carry their database and a UTC stamp, so a name is the
        file on that server. Pruned rows are left out: their file is gone."""
        if not file_names:
            return {}
        self.initialize()
        found: dict[str, dict[str, Any]] = {}
        with self.connect() as conn:
            for start in range(0, len(file_names), 400):
                chunk = file_names[start:start + 400]
                marks = ", ".join("?" for _ in chunk)
                for row in conn.execute(
                        f"SELECT * FROM backup_files WHERE server_id = ? AND file_name IN ({marks}) "
                        f"AND state <> 'pruned' AND checksum_after_backup IS NOT NULL ORDER BY file_id DESC",
                        (server_id, *chunk)):
                    found.setdefault(str(row["file_name"]), dict(row))
        return found

    def job_runs_catalogued(self, job_run_ids: list[int]) -> set[int]:
        """Of ``job_run_ids``, the ones a written backup run row names (2.2): a run that died has none until
        its entry's next run catalogues what it left (``backup_restore.adopt``). The row its step 0 opened
        (``RUNNING``, 2.5.0) is not a written one - it is the row the adoption writes."""
        ids = sorted({int(i) for i in job_run_ids})
        if not ids:
            return set()
        self.initialize()
        found: set[int] = set()
        with self.connect() as conn:
            for start in range(0, len(ids), 400):
                chunk = ids[start:start + 400]
                marks = ", ".join("?" for _ in chunk)
                found |= {int(row["job_run_id"]) for row in conn.execute(
                    f"SELECT DISTINCT job_run_id FROM backup_runs WHERE job_run_id IN ({marks}) "
                    "AND status <> 'RUNNING'", tuple(chunk))}
        return found

    def open_backup_run(self, job_run_id: int) -> int | None:
        """The backup run a job run's step 0 opened and nothing has written yet (``RUNNING``, 2.5.0) -
        ``None`` when there is none: the run died before its step 0, or ran before 2.5.0."""
        self.initialize()
        with self.connect() as conn:
            row = conn.execute("SELECT backup_run_id FROM backup_runs WHERE job_run_id = ? AND status = 'RUNNING' "
                               "ORDER BY backup_run_id DESC", (int(job_run_id),)).fetchone()
        return None if row is None else int(row["backup_run_id"])

    def last_file_name(self, *, backup_id: str, file_type: str) -> str:
        """The newest file name catalogued for an entry and type - where a WAL job continues from."""
        self.initialize()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT file_name FROM backup_files WHERE backup_id = ? AND file_type = ? "
                "ORDER BY file_name DESC LIMIT 1", (backup_id, file_type)).fetchone()
        return str(row["file_name"]) if row is not None else ""

    def record_backup_file(self, **values: Any) -> int:
        """One file a backup wrote. ``checksum_after_backup`` absent only with ``verdict='hash_failed'``."""
        values = _known("backup_files", values)
        _require(values, "server_id", "engine", "file_name", "file_type", "file_path", "verdict")
        _one_of(values, "file_type", I.FILE_TYPES)
        _one_of(values, "verdict", I.BACKUP_FILE_VERDICTS)
        _one_of(values, "av_scan_status", I.AV_SCAN_STATUSES)
        signer = self.signer()
        self.initialize()
        with self.connect() as conn:
            return _insert_chained(conn, values, signer)

    def files_without_coordinates(self, *, backup_id: str = "", backup_run_id: int | None = None,
                                  missing_times: bool = False) -> list[dict[str, Any]]:
        """Every one of an entry's (or one run's) fulls, diffs and logs with no chain coordinate yet (2.1.0) - what
        ``catalog-chain-coordinates`` asks the source for. Oldest first; every state, a pruned file too: its
        place in the chain is what the restore page reads, and its source may still know it.

        ``missing_times``: also the rows with no ``backup_started_at`` or ``backup_ended_at`` - for an
        engine whose source records them (``lib.chain_coordinates.TIMED``). Each row carries its coordinates and its
        two moments, so the caller writes only what it lacks.

        An Oracle archivelog set with no sequence is one of them though its SCNs are known: its sequences
        join it to its thread, and the source is asked for them while it keeps the set's record."""
        if not backup_id and backup_run_id is None:
            raise ValueError("files_without_coordinates needs a backup_id or a backup_run_id.")
        types = tuple(t for t, level in I.LEVEL_OF_FILE_TYPE.items() if level in ("full", "diff", "log")
                      and t not in ("EXP_DUMP", "EXPDP_DUMP"))
        marks = ", ".join("?" for _ in types)
        column, value = ("backup_run_id", int(backup_run_id)) if backup_run_id is not None else ("backup_id", backup_id)
        lacking = " AND ".join(f"{name} IS NULL" for name in chain_coordinates.COLUMNS)
        lacking = f"({lacking}) OR (file_type = 'ARCHIVELOG' AND chain_sequence_first IS NULL)"
        if missing_times:
            lacking = f"({lacking}) OR {' OR '.join(f'{name} IS NULL' for name in TIME_CORRECTABLE_COLUMNS)}"
        self.initialize()
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT file_id, backup_id, server_id, database_name, engine, file_type, file_name, file_path, "
                f"size_bytes, {', '.join(TIME_CORRECTABLE_COLUMNS)}, {', '.join(chain_coordinates.COLUMNS)} "
                f"FROM backup_files WHERE {column} = ? AND file_type IN ({marks}) AND ({lacking}) "
                "ORDER BY file_id", (value, *types)).fetchall()]

    def time_corrections_refused(self) -> str:
        """Why this catalog cannot record a backup moment given later - empty when it can.

        A SQLite catalog made before schema 21 keeps the ``catalog_corrections`` it was made with: ``old_value`` NOT
        NULL and a column CHECK of ``file_type`` only. SQLite cannot change either in place, and dbabrain never
        rebuilds a table itself (2.3), so the times stay as they are there - said, never written without a record.
        A PostgreSQL store that still holds them does not start (:func:`_migrate`)."""
        if not self.target.is_sqlite:
            return ""
        self.initialize()
        with self.connect() as conn:
            made = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'catalog_corrections'"
                                ).fetchone()
            not_null = any(str(row["name"]) == "old_value" and int(row["notnull"]) for row in conn.execute(
                "PRAGMA table_info(catalog_corrections)").fetchall())
        if made is not None and "ck_catalog_corrections_column_name" in str(made["sql"]) and not not_null:
            return ""
        return ("this SQLite catalog's catalog_corrections was made before catalog schema 21 - old_value NOT NULL, "
                "file_type its only column - so a backup moment given later cannot be recorded as a correction, and "
                "is not written: SQLite cannot change a table's rules in place and dbabrain does not rebuild a table "
                "itself; the times stay as they are")

    def correct_backup_times(self, file_id: int, moments: dict[str, Any], *, reason: str, corrected_by: str,
                             app_version: str = "") -> list[str]:
        """Give a file's ``backup_started_at`` / ``backup_ended_at`` where its row holds none, each as a recorded
        correction - the columns written. ``moments`` are UTC with their ``Z``, read from the
        source's own record; ``reason`` says which record (``msdb.dbo.backupset (time_zone 28)``).

        Both are in the row hash, so a fill without a record would make the row read as tampered: each column written
        is a ``catalog_corrections`` row, ``old_value`` NULL - the value the row was written with - and
        ``catalog-verify-chain`` hashes the row with it. A moment the row holds is never changed, whatever the
        source says now. A hashed row whose hash does not hold as it stands is refused: something else changed it,
        and a correction would bury that. Raises :class:`BackupCatalogError`; nothing is written then."""
        unknown = sorted(set(moments) - set(TIME_CORRECTABLE_COLUMNS))
        if unknown:
            raise BackupCatalogError(f"only {', '.join(TIME_CORRECTABLE_COLUMNS)} are given this way; got "
                                     f"{', '.join(unknown)}.")
        given = {name: str(value).strip() for name, value in moments.items() if value is not None}
        for name, text in given.items():
            if not text.endswith("Z") or _moment(text) is None:
                raise BackupCatalogError(f"{name} must be a UTC moment ending in Z; got {text!r}.")
        if not str(reason or "").strip() or not str(corrected_by or "").strip():
            raise BackupCatalogError("reason and corrected_by are required: a correction says who made it and why.")
        if not given:
            return []
        signer = self.signer()
        self.initialize()
        refused = self.time_corrections_refused()
        if refused:
            raise BackupCatalogError(refused)
        with self.connect() as conn:
            row = conn.execute(f"SELECT file_id, row_hash, checksum_taken_late_at, {', '.join(CHAIN_FIELDS)} "
                               "FROM backup_files WHERE file_id = ?", (int(file_id),)).fetchone()
            if row is None:
                raise BackupCatalogError(f"no backup file {file_id} in the catalog")
            row = dict(row)
            empty = [name for name in TIME_CORRECTABLE_COLUMNS if name in given and row[name] is None]
            if not empty:
                return []
            previous = conn.execute(
                "SELECT row_hash FROM backup_files WHERE backup_id = ? AND row_hash IS NOT NULL AND file_id < ? "
                "ORDER BY file_id DESC LIMIT 1", (row["backup_id"], int(file_id))).fetchone()
            first = _first_values(conn, [int(file_id)]).get(int(file_id), {})
            if row["row_hash"] is not None and row_hash(
                    _as_written(row, first), previous["row_hash"] if previous is not None else None) != row["row_hash"]:
                raise BackupCatalogError(
                    f"file_id {file_id}: its row hash does not hold as it stands - something changed it outside a "
                    "correction; catalog-verify-chain names the break. Nothing was written.")
            now = utc_now_text()
            # IS NULL on each column again: a moment another pass wrote meanwhile is never overwritten.
            conn.execute(f"UPDATE backup_files SET {', '.join(f'{name} = ?' for name in empty)}, updated_at = ? "
                         f"WHERE file_id = ? AND {' AND '.join(f'{name} IS NULL' for name in empty)}",
                         (*(given[name] for name in empty), now, int(file_id)))
            for name in empty:
                correction_id = _insert(conn, "catalog_corrections", {
                    "file_id": int(file_id), "column_name": name, "old_value": None, "new_value": given[name],
                    "how": "applied", "tables_changed": "backup_files=1", "reason": str(reason).strip(),
                    "corrected_by": str(corrected_by).strip(), "app_version": app_version, "corrected_at": now})
                data_signing.sign_row(conn, signer, "correction", "catalog_corrections", "correction_id",
                                      correction_id)
            return empty

    def fill_chain_coordinates(self, file_id: int, coordinates: dict[str, Any]) -> list[str]:
        """Write a file's chain coordinates where it has none (2.1.0) - the columns written. A known
        coordinate is never rewritten: it is what the engine said when it was first read. Not under the row's
        hash (``CHAIN_FIELDS``): a row catalogued before them is filled later, and its hash still holds."""
        values = {name: chain_coordinates.as_text(coordinates.get(name)) for name in chain_coordinates.COLUMNS}
        values = {name: text for name, text in values.items() if text is not None}
        if not values:
            return []
        self.initialize()
        with self.connect() as conn:
            row = conn.execute(f"SELECT {', '.join(values)} FROM backup_files WHERE file_id = ?",
                               (int(file_id),)).fetchone()
            if row is None:
                raise BackupCatalogError(f"no backup file {file_id} in the catalog")
            empty = [name for name in values if row[name] is None]
            if empty:
                conn.execute(f"UPDATE backup_files SET {', '.join(f'{name} = ?' for name in empty)}, updated_at = ? "
                             "WHERE file_id = ?", (*(values[name] for name in empty), utc_now_text(), int(file_id)))
            return empty

    def set_backup_file(self, file_id: int, **values: Any) -> None:
        """Change a file's state, its latest check or its virus scan - never its recorded checksum."""
        values = _known("backup_files", values)
        if "checksum_after_backup" in values:
            # Refused outright here, not only when it differs: a file's checksum is set by the
            # backup that wrote it (record_backup / record_backup_file), and by nothing after.
            raise BackupCatalogError(
                "checksum_after_backup is what the backup recorded and is never rewritten; a later "
                "hash is a check (record_file_check).")
        _one_of(values, "state", I.BACKUP_FILE_STATES)
        _one_of(values, "av_scan_status", I.AV_SCAN_STATUSES)
        _one_of(values, "offload_state", I.OFFLOAD_STATES)
        # Where the repository copy is and the source's release are signed: a prune or a restore acts on
        # them. The key is asked before the transaction opens.
        offload = set(values) & set(data_signing.FIELDS["offload"])
        signer = self.signer() if offload else None
        self.initialize()
        with self.connect() as conn:
            if "source_deleted_at" in values or "offload_state" in values:
                _hold_offload(conn, int(file_id), values)
            _update(conn, "backup_files", "file_id", int(file_id), {**values, "updated_at": utc_now_text()})
            if signer is not None:
                data_signing.sign_row(conn, signer, "offload", "backup_files", "file_id", int(file_id))

    @declared(answers="output_late_checksum")
    def take_late_checksum(self, file_id: int, *, sha256: str, size_bytes: Any, mtime_utc: Any,
                           window_seconds: int, now: str = "") -> dict[str, Any]:
        """The hash step its run could not finish, finished by a later pass (2.2) - or why not.

        The run's answer said which step failed: ``verdict`` ``hash_failed`` with no checksum - the script wrote
        the file and the engine read it back, and only the hash did not come (an SMB1 read reset on a 6 GB 8i
        dump). Left so, the file was never offloaded nor encrypted, and the scrub called it changed. The step is
        taken again by the next pass and its checksum becomes the file's first, once - only for a file still the
        one its run wrote: the size its script stated, last written no later than its backup ended.
        ``checksum_taken_late_at`` says it was late; the row hash stays the row as written.

        **And only within ``window_seconds`` of its backup's end** (the entry's ``late_hash_window_seconds``).
        That dump was hashed 48 hours after its backup ended, and what was read then proved only that it was the same
        size and older than the backup's end - not that nothing had touched it while it lay unproven on its share
        (*why hash a file of unknown origin late?* - and then: *keep it, within a stated window: a LOG chain whose
        hash failed is lost without it*). Past the window the answer says ``past_window`` and the caller deletes the
        file at its source; within it, ``checksum_late_gap_seconds`` records the seconds from the backup's end to
        this hash - the time nothing proved it.

        Answers the declared ``output_late_checksum``: ``taken`` true, or false with its ``reason``; ``gap_seconds``
        wherever the backup's end is known."""
        signer = self.signer()
        self.initialize()
        now = now or utc_now_text()
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM backup_files WHERE file_id = ?", (int(file_id),)).fetchone()
            if row is None:
                raise BackupCatalogError(f"no backup file {file_id} in the catalog.")
            row = dict(row)
            answer: dict[str, Any] = {"file_id": int(file_id), "file_name": row["file_name"], "taken": False,
                                      "window_seconds": int(window_seconds)}
            moment = _moment(mtime_utc)
            ended = _moment(row.get("backup_ended_at"))
            at = _moment(now)
            if ended is not None and at is not None:
                answer["gap_seconds"] = max(0, int((at - ended).total_seconds()))
            reason = ""
            if row.get("checksum_after_backup"):
                reason = "its run took its checksum - nothing to finish"
            elif row.get("verdict") != "hash_failed":
                reason = f"its verdict is {row.get('verdict')}, not hash_failed - another step failed"
            elif row.get("engine_verify") == "failed":
                reason = "its engine verification failed - the file is not a backup to vouch for"
            elif row.get("size_bytes") is None or size_bytes is None or int(size_bytes) != int(row["size_bytes"]):
                reason = (f"read at {size_bytes} bytes, its script stated {row.get('size_bytes')}: "
                          "not the file its run wrote")
            elif moment is None or ended is None:
                reason = "no modified time read, or no backup end recorded: when it was last written is unknown"
            elif moment > ended:
                reason = (f"last written {moment.isoformat()}, after its backup ended {ended.isoformat()}: "
                          "not the file its run wrote")
            elif not I.SHA256_HEX.match(str(sha256 or "").lower()):
                reason = f"the hash read is not a sha256: {str(sha256)[:80]!r}"
            elif "gap_seconds" not in answer:
                reason = f"the moment now ({now!r}) cannot be read: how late this hash would be is unknown"
            elif answer["gap_seconds"] > int(window_seconds):
                answer["past_window"] = True
                reason = (f"{answer['gap_seconds']} s after its backup ended, past its entry's late_hash_window_seconds "
                          f"({int(window_seconds)} s): nothing proved it in between")
            if reason:
                return {**answer, "reason": reason}
            # The first checksum is written once (the trigger refuses replacing one); this one replaces a NULL.
            conn.execute("UPDATE backup_files SET checksum_after_backup = ?, checksum_taken_late_at = ?, "
                         "checksum_late_gap_seconds = ?, verdict = 'ok', updated_at = ? "
                         "WHERE file_id = ? AND checksum_after_backup IS NULL AND verdict = 'hash_failed'",
                         (str(sha256).lower(), now, answer["gap_seconds"], now, int(file_id)))
            data_signing.sign_row(conn, signer, "late_checksum", "backup_files", "file_id", int(file_id))
            return {**answer, "taken": True, "sha256": str(sha256).lower(), "taken_at": now}

    def replacing_run(self, file_id: int) -> dict[str, Any] | None:
        """The run that stands in for a file never proven: the first run of its entry at its level that
        started after the file's own run and ended DONE - ``{backup_run_id, started_at, ended_at}``, or None when
        none has yet. The rule: *the message names the run that replaces it*."""
        self.initialize()
        with self.connect() as conn:
            found = conn.execute(
                "SELECT r.backup_run_id, r.started_at, r.ended_at FROM backup_files f "
                "JOIN backup_runs own ON own.backup_run_id = f.backup_run_id "
                "JOIN backup_runs r ON r.backup_id = own.backup_id AND r.level = own.level "
                "AND r.started_at > own.started_at AND r.status = 'DONE' "
                "WHERE f.file_id = ? ORDER BY r.started_at, r.backup_run_id LIMIT 1", (int(file_id),)).fetchone()
        return dict(found) if found is not None else None

    def mark_damaged(self, file_id: int, *, why: str, at: str) -> None:
        """A stored file whose bytes its server could not read: ``damaged``, with the host's words and the moment -
        nothing deleted. ``files_to_check`` never offers it again, and a restore or a copy takes only ``present``
        files."""
        self.set_backup_file(int(file_id), state=I.DAMAGED_STATE, damaged_why=(" ".join(str(why).split()) or "unreadable")[:4000],
                             damaged_at=at)

    def damaged_files(self, *, server_id: str = "") -> list[dict[str, Any]]:
        """Every file still on its server that its server could not read (``damaged``, :meth:`mark_damaged`) - of one
        server, or of all - oldest first: what the server and fleet pages say beside the policy. A damaged file
        later released or pruned is gone from its server and no longer one of them.

        Which files, and of which servers: what the loss of one breaks is ``lib.restore.position_chain.damage``'s to
        say, from :meth:`position_rows` - the read a restore chooses its chain from."""
        self.initialize()
        clause, params = ("AND server_id = ? ", (server_id,)) if server_id else ("", ())
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT file_id, backup_run_id, backup_id, server_id, engine, database_name, file_name, file_type, "
                "backup_started_at, backup_ended_at, created_at, verdict, state, offload_state, damaged_at, damaged_why "
                "FROM backup_files WHERE state = ? AND on_disk = ? AND source_deleted_at IS NULL " + clause +
                "ORDER BY damaged_at, file_id", (I.DAMAGED_STATE, True, *params)).fetchall()]

    def discard_unproven(self, file_id: int, *, why: str) -> None:
        """A file whose hash step was not finished within its window, deleted at its source: pruned with
        why, never offloaded - its verdict stays ``hash_failed``, so no copy, encryption or restore ever takes it."""
        self.set_backup_file(int(file_id), state="pruned", on_disk=0, pruned_by=str(why)[:4000])

    def files_to_offload(self, *, backup_id: str, limit: int = 200, retry_before: str = "",
                         since: str = "", backup_run_id: int | None = None) -> list[dict[str, Any]]:
        """An entry's backup files still to be copied to its repository, oldest first.

        Every file the entry's backups wrote and that is still on its server, intact (``verdict``
        ``ok``) - not only the ones written since the entry turned the offload on: a repository that
        holds tonight's LOGs but not the FULL under them restores nothing. A ``failed`` copy is
        tried again; ``verified`` and ``quarantined`` are done with. A FULL before the files that
        depend on it, so a pass cut short leaves a usable prefix of the chain on the repository.

        ``retry_before``: a ``failed`` copy is taken only when its last attempt is older - filtered
        here, before the LIMIT, so a hundred failures waiting out their pause never fill the batch
        and starve the files written since.

        ``backup_run_id``: one run's files only - whether a run has anything left for the repository,
        so its process ends in the offload's message or its own (0.40.0).
        """
        self.initialize()
        full_types = tuple(t for t, level in I.LEVEL_OF_FILE_TYPE.items() if level == "full")
        marks = ", ".join("?" for _ in full_types)
        # A certificate or key is never offered (0.37.0): it is kept apart from the backups.
        never = ", ".join("?" for _ in I.NEVER_ON_REPOSITORY)
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT * FROM backup_files WHERE backup_id = ? AND state = 'present' AND verdict = 'ok' "
                f"AND UPPER(file_type) NOT IN ({never}) "
                "AND (offload_state IS NULL OR offload_state = 'pending' OR (offload_state = 'failed' "
                "AND (? = '' OR offload_attempted_at IS NULL OR offload_attempted_at < ?))) "
                # offload_files_since: a file the entry wrote before it stays its server's own.
                "AND (? = '' OR COALESCE(backup_ended_at, created_at) >= ?) "
                # A NULL parameter on both sides of an OR is one PostgreSQL cannot type: asked only when given.
                + ("AND backup_run_id = ? " if backup_run_id is not None else "")
                + f"ORDER BY COALESCE(backup_ended_at, created_at), CASE WHEN file_type IN ({marks}) THEN 0 ELSE 1 END, "
                "file_id LIMIT ?", (backup_id, *I.NEVER_ON_REPOSITORY, retry_before, retry_before or None, since, since or None,
                                    *(() if backup_run_id is None else (int(backup_run_id),)), *full_types, int(limit)))]

    def backup_run(self, backup_run_id: int) -> dict[str, Any] | None:
        """One backup run's row - its level, its start, its status - or ``None``: the offload's messages
        number a run's steps 4-9 from it and time its process from its start (0.40.0)."""
        self.initialize()
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM backup_runs WHERE backup_run_id = ?", (int(backup_run_id),)).fetchone()
        return dict(row) if row else None

    @declared(answers="output_rman_chain_record")
    def record_rman_chain(self, backup_run_id: int, *, pieces: list[str] | None = None, error: str = "",
                          clock_offset_minutes: int | None = None) -> dict[str, Any]:
        """The RMAN chain the Oracle source named right after this run (0.40.0) - the piece names a
        restore from the repository copies by - or why it could not be asked (``error``).

        One form (2.2), the declared ``output_rman_chain_record``: ``pieces`` (empty when it could not be
        asked), ``clock_offset_minutes``, ``error`` (null when it was) and ``recorded_at``. It was ``{"pieces"}`` or
        ``{"error"}``, each with its own keys."""
        failed = pieces is None or bool(error)
        recorded = {
            "pieces": [] if failed else sorted(set(pieces or ())),
            "error": " ".join(str(error or "no answer").split())[:1000] if failed else None,
            # The source database's clock: what a point in time is read in, kept for a restore
            # from the repository when the source no longer answers.
            "clock_offset_minutes": None if clock_offset_minutes is None else int(clock_offset_minutes)}
        recorded["recorded_at"] = utc_now_text()
        signer = self.signer()
        self.initialize()
        with self.connect() as conn:
            _update(conn, "backup_runs", "backup_run_id", int(backup_run_id),
                    _known("backup_runs", {"rman_chain_json": json.dumps(recorded)}))
            data_signing.sign_row(conn, signer, "rman_chain", "backup_runs", "backup_run_id", int(backup_run_id))
        return recorded

    def oracle_chain_rows(self, *, server_id: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Every finished Oracle backup run of ``server_id`` with its recorded chain, and every file those
        runs wrote by name - what ``lib.restore.oracle_chain`` chooses a repository restore's pieces from."""
        self.initialize()
        with self.connect() as conn:
            runs = [dict(row) for row in conn.execute(
                "SELECT backup_run_id, backup_id, level, ended_at, status, rman_chain_json FROM backup_runs "
                "WHERE server_id = ? AND engine = 'oracle' AND status = 'DONE' AND ended_at IS NOT NULL "
                "ORDER BY ended_at, backup_run_id", (server_id,))]
            files = [dict(row) for row in conn.execute(
                "SELECT f.backup_run_id, f.file_name, f.file_type FROM backup_files f JOIN backup_runs r "
                "ON r.backup_run_id = f.backup_run_id WHERE r.server_id = ? AND r.engine = 'oracle' "
                "AND r.status = 'DONE' ORDER BY f.file_id", (server_id,))]
        return runs, files

    def position_rows(self, *, server_id: str, engine: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Every catalogued file of ``server_id`` on ``engine`` with its chain coordinates and where it is, and
        every finished backup run of it - what ``lib.restore.position_chain`` chooses a PostgreSQL / Oracle / SQL
        Server restore's files from, by LSN / SCN (2.2.0)."""
        self.initialize()
        columns = ", ".join(("file_id", "backup_run_id", "backup_id", "database_name", "file_name", "file_type",
                             "file_path", "host_path", "size_bytes", "backup_started_at", "backup_ended_at", "verdict", "state",
                             "offload_state", "offload_path", "damaged_at", "damaged_why", *chain_coordinates.COLUMNS))
        with self.connect() as conn:
            files = [dict(row) for row in conn.execute(
                f"SELECT {columns} FROM backup_files WHERE server_id = ? AND engine = ? ORDER BY file_id",
                (server_id, engine))]
            runs = [dict(row) for row in conn.execute(
                "SELECT backup_run_id, backup_id, level, started_at, ended_at, status, redo_threads_json "
                "FROM backup_runs WHERE server_id = ? AND engine = ? AND status = 'DONE' ORDER BY backup_run_id",
                (server_id, engine))]
        return files, runs

    @declared(answers="output_redo_threads_record")
    def record_redo_threads(self, backup_run_id: int, *, threads: list[dict[str, Any]] | None = None,
                            error: str = "") -> dict[str, Any]:
        """Each redo thread's state as the Oracle source stated it right after this run - or why it could
        not be asked (``error``). The declared ``output_redo_threads_record``: ``threads`` (empty when it could not
        be asked), ``error`` (null when it was), ``recorded_at`` - when it was read, on this node's clock in UTC: the
        moment up to which a thread stated CLOSED holds back nothing (``lib.chain_coordinates.closed_until``)."""
        failed = threads is None or bool(error)
        recorded = {"threads": [] if failed else list(threads or ()),
                    "error": " ".join(str(error or "no answer").split())[:1000] if failed else None,
                    "recorded_at": utc_now_text()}
        self.initialize()
        with self.connect() as conn:
            _update(conn, "backup_runs", "backup_run_id", int(backup_run_id),
                    _known("backup_runs", {"redo_threads_json": json.dumps(recorded)}))
        return recorded

    def redo_thread_records(self, *, server_id: str) -> list[tuple[str, list[dict[str, Any]]]]:
        """``[(recorded_at, threads)]`` of every finished run of ``server_id`` whose source stated its redo threads,
        oldest first - what the restore page reads a closed thread by."""
        self.initialize()
        with self.connect() as conn:
            rows = [dict(row) for row in conn.execute(
                "SELECT redo_threads_json FROM backup_runs WHERE server_id = ? AND status = 'DONE' "
                "AND redo_threads_json IS NOT NULL ORDER BY backup_run_id", (server_id,))]
        return chain_coordinates.redo_records(rows)

    def backup_run_rows(self, backup_run_id: int) -> list[dict[str, Any]]:
        """Every file one backup run recorded, whole rows (its offload and source state) - what its step 8
        counts at the source and its step 9 on the repository."""
        self.initialize()
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT * FROM backup_files WHERE backup_run_id = ? ORDER BY file_id", (int(backup_run_id),))]

    @staticmethod
    def _chain_floor_sql(full_types: tuple[str, ...], *, outer: str) -> str:
        """The moment the newest chain of ``outer``'s database begins: the START of its newest full's
        run (``backup_runs.started_at``). Not its end - a LOG or WAL written while that full ran
        belongs to it: PostgreSQL needs the WAL of a base backup's own window to make it consistent.

        The database's, on its SERVER - not one entry's: a WAL or LOG stream is its own entry beside the
        one that takes the fulls (``..._WAL`` / ``..._LOG``), and read by entry it had no full at all, so
        nothing of it was ever older than "the newest chain" and none was released."""
        marks = ", ".join("?" for _ in full_types)
        return ("(SELECT MAX(COALESCE(fr.started_at, ff.backup_started_at, ff.backup_ended_at, ff.created_at)) "
                "FROM backup_files ff LEFT JOIN backup_runs fr ON fr.backup_run_id = ff.backup_run_id "
                f"WHERE ff.server_id = {outer}.server_id AND ff.database_name = {outer}.database_name "
                f"AND ff.state = 'present' AND ff.verdict = 'ok' AND ff.file_type IN ({marks}))")

    def fulls_of(self, *, server_id: str) -> list[dict[str, Any]]:
        """Every SQL Server full the catalog holds of one server, whatever became of it, oldest first - what
        ``lost_full`` holds the engine's own base to. By server, never by an entry's name."""
        self.initialize()
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT file_id, backup_run_id, database_name, file_name, verdict, state, offload_state, pruned_by, "
                "chain_checkpoint FROM backup_files WHERE server_id = ? AND file_type = 'FULL' ORDER BY file_id",
                (str(server_id),)).fetchall()]

    def databases_taken(self, *, backup_id: str, file_type: str, since: str) -> list[dict[str, Any]]:
        """Each backup of ``file_type`` an entry's runs since ``since`` hold of a database, oldest run first:
        ``{database_name, backup_run_id, started_at}``, the start being its run's. Proven alone - hashed, checked by
        its engine or known to it by its LSNs, and still where a restore reads it."""
        self.initialize()
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT f.database_name, f.backup_run_id, r.started_at FROM backup_files f JOIN backup_runs r "
                "ON r.backup_run_id = f.backup_run_id WHERE f.backup_id = ? AND f.file_type = ? AND f.verdict = 'ok' "
                "AND (f.state = 'present' OR f.offload_state = 'verified') "
                "AND (f.engine_verify = 'passed' OR f.chain_last IS NOT NULL) AND r.started_at >= ? "
                "ORDER BY r.started_at, f.file_id", (backup_id, file_type, since)).fetchall()]

    def newest_full_per_database(self, *, backup_id: str) -> list[dict[str, Any]]:
        """Each database's newest chain start of an entry, ``{database_name, at}`` - the floor below
        which a source may be released: the newest chain stays (see _chain_floor_sql)."""
        self.initialize()
        full_types = tuple(t for t, level in I.LEVEL_OF_FILE_TYPE.items() if level == "full")
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                f"SELECT d.database_name, {self._chain_floor_sql(full_types, outer='d')} AS at "
                "FROM (SELECT DISTINCT server_id, database_name FROM backup_files WHERE backup_id = ?) d",
                (*full_types, backup_id))]

    def repository_copies(self, *, backup_id: str) -> list[dict[str, Any]]:
        """An entry's verified repository copies, oldest first, each with ``chain_start`` - for a full,
        the start of the run that wrote it - what the repository's retention reads (expiry_plan)."""
        self.initialize()
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT bf.*, COALESCE(br.started_at, bf.backup_started_at, bf.backup_ended_at, bf.created_at) "
                "AS chain_start FROM backup_files bf LEFT JOIN backup_runs br ON br.backup_run_id = bf.backup_run_id "
                "WHERE bf.backup_id = ? AND bf.offload_state = 'verified' "
                "ORDER BY COALESCE(bf.backup_ended_at, bf.created_at), bf.file_id", (backup_id,))]

    def server_repository_copies(self, *, server_id: str) -> list[dict[str, Any]]:
        """Every verified repository copy of a server, every entry's, as :meth:`repository_copies` gives
        one entry's: the chains are the server's - a LOG or DIFF entry beside the entry that takes the
        fulls has no full of its own, and read alone it never expired a thing."""
        self.initialize()
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT bf.*, COALESCE(br.started_at, bf.backup_started_at, bf.backup_ended_at, bf.created_at) "
                "AS chain_start FROM backup_files bf LEFT JOIN backup_runs br ON br.backup_run_id = bf.backup_run_id "
                "WHERE bf.server_id = ? AND bf.offload_state = 'verified' "
                "ORDER BY COALESCE(bf.backup_ended_at, bf.created_at), bf.file_id", (server_id,))]

    def repository_flows(self, *, since: str) -> list[dict[str, Any]]:
        """What each entry keeps on each repository, by file type (2.1: the repository's size and its
        forecast on the backup and restore pages): ``offload_server_id``, ``backup_id``, ``server_id``,
        ``file_type``; ``on_repo`` the bytes there now (verified copies); ``in_window`` the bytes that reached it
        since ``since`` (copies verified then, those its retention removed since included); ``out_window`` the
        bytes its retention removed since then; ``first_in`` its first copy ever. One grouped read: a copy that
        retention expired takes no room and is counted only as what went out."""
        self.initialize()
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT offload_server_id, backup_id, MIN(server_id) AS server_id, UPPER(COALESCE(file_type, '')) AS file_type, "
                "SUM(CASE WHEN offload_state = 'verified' THEN COALESCE(size_bytes, 0) ELSE 0 END) AS on_repo, "
                "SUM(CASE WHEN offload_verified_at >= ? THEN COALESCE(size_bytes, 0) ELSE 0 END) AS in_window, "
                "SUM(CASE WHEN offload_state = 'expired' AND offload_expired_at >= ? THEN COALESCE(size_bytes, 0) "
                "ELSE 0 END) AS out_window, MIN(offload_verified_at) AS first_in "
                "FROM backup_files WHERE offload_server_id IS NOT NULL AND offload_state IN ('verified', 'expired') "
                "AND offload_verified_at IS NOT NULL "
                "GROUP BY offload_server_id, backup_id, UPPER(COALESCE(file_type, '')) "
                "ORDER BY offload_server_id, backup_id, 4", (since, since))]

    # has_repository_copy_before was replaced by has_expirable_copy: its question was always yes.

    def has_expirable_copy(self, *, backup_id: str, before_by_type: dict[str, str], before_other: str | None,
                           never: tuple[str, ...] = ("CERT",)) -> bool:
        """Whether any verified repository copy of the entry is past its OWN type's window and older than the
        newest chain of its database - the copies the retention could remove (expiry_plan rules 1, 2 and 4).

        ``before_by_type``: per file type, the moment its window started; ``before_other`` the same for a type
        named in none (``None``: kept for good); ``never`` the types never expired here. The question it
        replaces asked "any copy older than the shortest window", and the newest chain's full and an older
        chain still in its own window always were: every pass of every entry read the server's whole set of
        copies (17,554 rows on the store's server) and planned nothing. A copy this says yes for may still be
        kept (it holds up a copy that stays); then the plan reads, as before."""
        self.initialize()
        by_type = {str(t).upper(): at for t, at in before_by_type.items() if at}
        clauses: list[str] = []
        params: list[Any] = [backup_id]
        for file_type, at in sorted(by_type.items()):
            clauses.append("(UPPER(bf.file_type) = ? AND COALESCE(bf.backup_ended_at, bf.created_at) < ?)")
            params.extend([file_type, at])
        named = sorted({*by_type, *(str(t).upper() for t in before_by_type), *(str(t).upper() for t in never)})
        if before_other:
            marks = ", ".join("?" for _ in named)
            clauses.append(f"(UPPER(COALESCE(bf.file_type, '')) NOT IN ({marks}) "
                           "AND COALESCE(bf.backup_ended_at, bf.created_at) < ?)")
            params.extend([*named, before_other])
        if not clauses:
            return False
        full_types = tuple(t for t, level in I.LEVEL_OF_FILE_TYPE.items() if level == "full")
        marks = ", ".join("?" for _ in full_types)
        params.extend(full_types)
        # The newest chain ON THE REPOSITORY, as expiry_plan reads it (a full's chain_start) - not the source's
        # (_chain_floor_sql counts fulls still present there, and a source that deletes after the copy has none).
        # A database with no full there has no floor, and nothing of it expires (rule 4).
        floor = ("(SELECT MAX(COALESCE(fr.started_at, ff.backup_started_at, ff.backup_ended_at, ff.created_at)) "
                 "FROM backup_files ff LEFT JOIN backup_runs fr ON fr.backup_run_id = ff.backup_run_id "
                 "WHERE ff.server_id = bf.server_id AND ff.database_name = bf.database_name "
                 f"AND ff.offload_state = 'verified' AND UPPER(ff.file_type) IN ({marks}))")
        with self.connect() as conn:
            return conn.execute(
                "SELECT 1 FROM backup_files bf WHERE bf.backup_id = ? AND bf.offload_state = 'verified' "
                f"AND ({' OR '.join(clauses)}) AND COALESCE(bf.backup_ended_at, bf.created_at) < {floor} "
                "LIMIT 1", params).fetchone() is not None

    def repository_copies_but_new_logs(self, *, server_id: str, logs_before: dict[str, str | None]) -> list[PartRow]:
        """A server's verified repository copies, every entry's, but for the logs still inside their window: what
        the retention is first planned over. ``logs_before``: per log type, the moment before which one is past its
        window (``None``: kept for good). Only the columns the plan reads (:data:`RETENTION_COLUMNS`), each row
        refusing any other: the whole rows of one server were 24 MB a pass."""
        kinds = _log_types(logs_before)
        past = [(kind, logs_before[kind]) for kind in kinds if logs_before[kind] is not None]
        old = "".join(" OR (bf.file_type = ? AND COALESCE(bf.backup_ended_at, bf.created_at) < ?)" for _ in past)
        return self._retention_rows(
            f"bf.server_id = ? AND (bf.file_type NOT IN ({', '.join('?' for _ in kinds)}){old})",
            [server_id, *kinds, *(value for pair in past for value in pair)])

    def repository_new_logs(self, *, server_id: str, logs_before: dict[str, str | None],
                            wanted: list[dict[str, Any]]) -> list[PartRow]:
        """Of the logs :meth:`repository_copies_but_new_logs` leaves out, the ones ``wanted`` names, one ask a
        database (``backup_restore.offload._logs_that_decide``): by ``"lsn"`` the logs that begin at or before
        ``begins_by``; by ``"time"`` the ones that ended from ``from`` up to ``before``; ``"all"`` of them.

        Coordinates are decimal digits as text, wider than a 64-bit integer: the shorter is the smaller, two of one
        length compare as text. One written any other way is answered too, for the plan to read - as is a log of
        another engine in a database asked by LSN, which that ask could not know of."""
        kinds = _log_types(logs_before)
        inside = " OR ".join("bf.file_type = ?" if logs_before[kind] is None else
                             "(bf.file_type = ? AND COALESCE(bf.backup_ended_at, bf.created_at) >= ?)" for kind in kinds)
        params = [value for kind in kinds for value in (kind, logs_before[kind]) if value is not None]
        clauses: list[str] = []
        named: list[Any] = []
        for ask in wanted:
            named.append(ask["database_name"])
            if ask["by"] == "all":
                clauses.append("bf.database_name = ?")
            elif ask["by"] == "time":
                clauses.append("(bf.database_name = ? AND COALESCE(bf.backup_ended_at, bf.created_at) >= ? "
                               "AND COALESCE(bf.backup_ended_at, bf.created_at) < ?)")
                named.extend([ask["from"], ask["before"]])
            elif ask["by"] == "lsn":
                clauses.append("(bf.database_name = ? AND (bf.file_type <> 'LOG' "
                               "OR LENGTH(bf.chain_first) < LENGTH(?) "
                               "OR (LENGTH(bf.chain_first) = LENGTH(?) AND bf.chain_first <= ?) "
                               "OR LTRIM(bf.chain_first, '0123456789') <> '' OR bf.chain_first LIKE '0%'))")
                named.extend([ask["begins_by"]] * 3)
            else:
                raise BackupCatalogError(f"a server's logs are asked by lsn, time or all, not {ask['by']!r}.")
        if not clauses:
            return []
        return self._retention_rows(f"bf.server_id = ? AND ({inside}) AND ({' OR '.join(clauses)})",
                                    [server_id, *params, *named])

    def _retention_rows(self, where: str, params: list[Any]) -> list[PartRow]:
        # The run's start is looked up a row, never joined: the few rows wanted took the whole of backup_runs read.
        self.initialize()
        with self.connect() as conn:
            return [PartRow(row) for row in conn.execute(
                f"SELECT {', '.join(f'bf.{name}' for name in RETENTION_COLUMNS)}, "
                "COALESCE((SELECT br.started_at FROM backup_runs br WHERE br.backup_run_id = bf.backup_run_id), "
                "bf.backup_started_at, bf.backup_ended_at, bf.created_at) AS chain_start "
                f"FROM backup_files bf WHERE bf.offload_state = 'verified' AND {where} "
                "ORDER BY COALESCE(bf.backup_ended_at, bf.created_at), bf.file_id", params)]

    def repository_copies_to_encrypt(self, *, backup_id: str) -> list[dict[str, Any]]:
        """The entry's verified repository copies not yet wholly encrypted, as :meth:`repository_copies` gives
        them. The pass read every copy and every encrypted row of the entry and kept the difference - 17,554 of
        each on the store's WAL entry, every pass, to find none."""
        self.initialize()
        with self.connect() as conn:
            if not backend_mod.table_exists(conn, "repository_encrypted_rows"):
                return self.repository_copies(backup_id=backup_id)
            return [dict(row) for row in conn.execute(
                "SELECT bf.*, COALESCE(br.started_at, bf.backup_started_at, bf.backup_ended_at, bf.created_at) "
                "AS chain_start FROM backup_files bf LEFT JOIN backup_runs br ON br.backup_run_id = bf.backup_run_id "
                "WHERE bf.backup_id = ? AND bf.offload_state = 'verified' "
                "AND NOT EXISTS (SELECT 1 FROM repository_encrypted_rows e WHERE e.file_id = bf.file_id) "
                "ORDER BY COALESCE(bf.backup_ended_at, bf.created_at), bf.file_id", (backup_id,))]

    def repository_locations(self, *, server_id: str, under: str = "") -> list[dict[str, Any]]:
        """Every one of a server's verified repository copies of files under ``under`` (a folder as the server names
        it), newest first: ``{offload_server_id, host_path, file_path, offload_path}`` - what a restore
        from the repository maps its folder with. Filtered by the folder here, so the newest LOGs of
        some other folder never crowd out the copies the restore asks about.

        All of them, no newest N: it answered the newest 50, and an Oracle restore keeps of those the
        pieces of its chain - a level 0 three days old with 893 copies after it was "no verified repository copy
        of the 45 file(s)", every one of them verified."""
        self.initialize()
        prefix = under.replace("\\", "/").rstrip("/")
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT offload_server_id, host_path, file_path, offload_path FROM backup_files "
                "WHERE server_id = ? AND offload_state = 'verified' AND offload_path IS NOT NULL "
                "AND (? = '' OR REPLACE(COALESCE(NULLIF(host_path, ''), file_path), '\\', '/') LIKE ?) "
                "ORDER BY COALESCE(offload_verified_at, created_at) DESC, file_id DESC",
                (server_id, prefix, prefix + "/%"))]

    def repository_proofs(self, *, server_id: str, repository_server_id: str) -> dict[str, dict[str, Any]]:
        """Every file of ``server_id``'s backups on its repository, by its path there, with the checksum
        and size its offload PROVED it at (0.34.0, restore_from repository).

        Taken from the offload runs' own file rows - each the repository path, held to the source's
        checksum when it was copied - so a member of a base backup directory has its proof too, not
        only the files a backup recorded one by one. Only copies whose backup file is still
        ``verified``: an expired or failed copy proves nothing. The newest proof of a path wins.
        """
        self.initialize()
        proven = "(" + ", ".join(f"'{v}'" for v in I.PROVEN_VERDICTS) + ")"
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT rf.target_path, rf.checksum_target_after_copy, rf.size_target_bytes, rf.size_source_bytes, "
                "rf.file_id, rf.file_type, rf.file_name, rf.database_name, bf.backup_ended_at, rf.run_file_id "
                "FROM restore_run_files rf JOIN restore_runs rr ON rr.restore_run_id = rf.restore_run_id "
                "JOIN backup_files bf ON bf.file_id = rf.file_id "
                f"WHERE rr.action = '{I.ACTION_OFFLOAD}' AND rr.source_server_id = ? AND rr.target_server_id = ? "
                f"AND rf.verdict IN {proven} AND bf.offload_state = 'verified' "
                "ORDER BY rf.run_file_id", (server_id, repository_server_id)).fetchall()
        found: dict[str, dict[str, Any]] = {}
        for row in rows:
            found[str(row["target_path"])] = {
                "checksum_after_backup": row["checksum_target_after_copy"],
                "size_bytes": row["size_target_bytes"] if row["size_target_bytes"] is not None else row["size_source_bytes"],
                "file_id": row["file_id"], "file_type": row["file_type"], "file_name": row["file_name"],
                "database_name": row["database_name"], "backup_ended_at": row["backup_ended_at"]}
        return found

    def files_to_release(self, *, backup_id: str, limit: int = 500,
                         keep_newest_chain: bool = True) -> list[dict[str, Any]]:
        """An entry's files ``offload_delete_source`` may delete, oldest first: the repository
        copy verified, the source still on the server, older than the newest chain of its database on
        its server. A base backup directory is one of them since 2026-11-11 (*delete at the server_id
        once verified on the repository - file by file, a folder only once it is empty*):
        ``release_sources`` deletes its files one by one, by the facts its offload proved, then the empty
        folder - the script's own sweep (``rm -rf`` of a whole chain) is left to ``keep``.

        ``keep_newest_chain`` false (``offload_source_keeps_newest_chain``): no chain floor - every
        verified file is offered, the newest chain too - except the newest base backup once all but
        its manifest is gone (``MANIFEST_KEPT``): nothing of it may go until a newer one is there.

        The rules are in the query, not only in the caller: a file that may never be released - the
        newest chain - left in this answer would make every pass a run with nothing to do, and with a
        LIMIT it would crowd out the files that may.
        """
        self.initialize()
        full_types = tuple(t for t, level in I.LEVEL_OF_FILE_TYPE.items() if level == "full")
        directories = tuple(I.HASHED_MEMBER)
        dir_marks = ", ".join("?" for _ in directories)
        if keep_newest_chain:
            floor = self._chain_floor_sql(full_types, outer="bf")
            where, args = f"AND COALESCE(bf.backup_ended_at, bf.created_at) < {floor} ", full_types
        else:
            # The newest base with only its manifest left waits for a newer one; anything else goes.
            where = ("AND NOT (COALESCE(bf.pruned_by, '') = ? AND NOT EXISTS (SELECT 1 FROM backup_files nb "
                     "WHERE nb.server_id = bf.server_id AND nb.database_name = bf.database_name "
                     f"AND nb.file_type IN ({dir_marks}) AND nb.state = 'present' "
                     "AND COALESCE(nb.backup_ended_at, nb.created_at) > COALESCE(bf.backup_ended_at, bf.created_at))) ")
            args = (MANIFEST_KEPT, *directories)
            # A base backup recorded file by file: its newest backup_manifest stays - the next
            # incremental chains onto it - and is never listed, so it crowds out nothing under the LIMIT.
            where += ("AND NOT (bf.file_name LIKE ? AND NOT EXISTS (SELECT 1 FROM backup_files nm "
                      "WHERE nm.server_id = bf.server_id AND nm.database_name = bf.database_name "
                      f"AND nm.file_name LIKE ? AND nm.file_type IN ({dir_marks}) "
                      "AND COALESCE(nm.backup_ended_at, nm.created_at) > COALESCE(bf.backup_ended_at, bf.created_at))) ")
            args = (*args, BASE_MANIFEST_LIKE, BASE_MANIFEST_LIKE, *directories)
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT bf.* FROM backup_files bf WHERE bf.backup_id = ? AND bf.state = 'present' "
                "AND bf.offload_state = 'verified' AND bf.source_deleted_at IS NULL "
                f"{where}"
                "ORDER BY COALESCE(bf.backup_ended_at, bf.created_at), bf.file_id LIMIT ?",
                (backup_id, *args, int(limit)))]

    def newest_base_directory(self, *, server_id: str, database_name: str) -> int | None:
        """The file_id of a database's newest base backup on its server still present - the one the
        next incremental chains onto, by its backup_manifest."""
        self.initialize()
        directories = tuple(I.HASHED_MEMBER)
        marks = ", ".join("?" for _ in directories)
        with self.connect() as conn:
            row = conn.execute(
                "SELECT file_id FROM backup_files WHERE server_id = ? AND database_name = ? "
                f"AND file_type IN ({marks}) AND state = 'present' "
                "ORDER BY COALESCE(backup_ended_at, created_at) DESC, file_id DESC LIMIT 1",
                (server_id, database_name, *directories)).fetchone()
        return int(row["file_id"]) if row is not None else None

    def newest_base_manifest(self, *, server_id: str, database_name: str) -> int | None:
        """The file_id of a database's newest base backup's ``backup_manifest`` recorded as its own row,
        whatever its state - what the next incremental chains onto, so a release keeps it."""
        self.initialize()
        directories = tuple(I.HASHED_MEMBER)
        marks = ", ".join("?" for _ in directories)
        with self.connect() as conn:
            row = conn.execute(
                "SELECT file_id FROM backup_files WHERE server_id = ? AND database_name = ? AND file_name LIKE ? "
                f"AND file_type IN ({marks}) ORDER BY COALESCE(backup_ended_at, created_at) DESC, file_id DESC LIMIT 1",
                (server_id, database_name, BASE_MANIFEST_LIKE, *directories)).fetchone()
        return int(row["file_id"]) if row is not None else None

    def base_files_present(self, *, server_id: str, directory: str) -> int:
        """How many files of one base backup (``directory``, e.g. ``20261116T093216Z_FULL``) are still at
        their source - its folder is removed once none is."""
        self.initialize()
        with self.connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM backup_files WHERE server_id = ? AND file_name LIKE ? "
                               "AND state = 'present'", (server_id, f"{directory}/%")).fetchone()
        return int(row["n"] or 0)

    def offload_members(self, file_id: int) -> list[dict[str, Any]]:
        """Each file of one catalog row as its newest proven offload copied it - the source's path, bytes
        and sha256 measured before the copy, the repository's after. A base backup directory has one per
        file in it; this is what a release deletes it by, file by file."""
        return self.offload_members_of([int(file_id)]).get(int(file_id), [])

    def offload_members_of(self, file_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
        """:meth:`offload_members` for many rows in one read per 500 - what the backup page shows of
        each backup's files on the repository."""
        self.initialize()
        proven = "(" + ", ".join(f"'{v}'" for v in I.PROVEN_VERDICTS) + ")"
        found: dict[int, list[dict[str, Any]]] = {}
        ids = sorted({int(f) for f in file_ids})
        with self.connect() as conn:
            for start in range(0, len(ids), 500):
                chunk = ids[start:start + 500]
                marks = ", ".join("?" for _ in chunk)
                rows = conn.execute(
                    "SELECT rf.file_id, rf.source_path, rf.source_host_path, rf.target_path, rf.size_source_bytes, "
                    "rf.size_target_bytes, rf.checksum_source_before_copy, rf.checksum_target_after_copy, rf.verdict, "
                    # The copy's own window, from its attempts: the run's end is when the whole
                    # offload pass finished - after the verify - and read as "copied" it put the copy
                    # after its own verification on the page's timeline.
                    "(SELECT MIN(ca.started_at) FROM copy_attempts ca WHERE ca.run_file_id = rf.run_file_id) AS copy_started_at, "
                    "(SELECT MAX(ca.ended_at) FROM copy_attempts ca WHERE ca.run_file_id = rf.run_file_id) AS copy_ended_at, "
                    "rr.ended_at AS copied_at FROM restore_run_files rf JOIN restore_runs rr "
                    "ON rr.restore_run_id = rf.restore_run_id "
                    f"WHERE rf.file_id IN ({marks}) AND rf.restore_run_id = (SELECT MAX(r2.restore_run_id) "
                    "FROM restore_run_files r2 JOIN restore_runs q2 ON q2.restore_run_id = r2.restore_run_id "
                    f"WHERE r2.file_id = rf.file_id AND q2.action = '{I.ACTION_OFFLOAD}' AND r2.verdict IN {proven}) "
                    "ORDER BY rf.run_file_id", tuple(chunk)).fetchall()
                for row in rows:
                    found.setdefault(int(row["file_id"]), []).append(dict(row))
        return found

    def record_file_check(self, **values: Any) -> int:
        """One later hash (or virus scan) of a stored file; the file's latest-check columns follow it."""
        values = _known("backup_file_checks", {"checked_at": _check_moment(), **values})
        _require(values, "file_id", "server_id", "file_name", "file_type", "file_path", "checked_by")
        _one_of(values, "checked_by", I.CHECKED_BY)
        _one_of(values, "result", I.CHECK_RESULTS)
        self.initialize()
        with self.connect() as conn:
            check_id = _insert(conn, "backup_file_checks", values)
            latest: dict[str, Any] = {}
            # The latest-check columns speak for the file ON ITS SERVER. A check of its repository
            # copy is a row of the history, and the copy's own state is offload_state - a
            # copy found changed must never make the source read "mismatch", nor the reverse.
            if values.get("result") and values.get("location", "source") == "source":
                result = values["result"]
                latest = {"checksum_last_check": values.get("checksum_now"),
                          "last_checked_at": values["checked_at"], "last_check_result": result,
                          "on_disk": 0 if result == "missing" else 1,
                          "checksum_matches": {"match": 1, "mismatch": 0}.get(result),
                          # A file found again with its bytes intact is present again.
                          "state": "present" if result == "match" else result}
                row = conn.execute("SELECT state FROM backup_files WHERE file_id = ?",
                                   (int(values["file_id"]),)).fetchone()
                if row is not None and row["state"] == "pruned":
                    # Deleted on purpose (a retention, a released source): "missing" is what it is
                    # meant to be, never an alert, and the path stays free for a later backup.
                    latest.pop("state")
            if values.get("checked_by") == "av_scan":
                latest.update({name: values.get(name) for name in I.AV_SCAN_COLUMNS})
            if latest:
                _update(conn, "backup_files", "file_id", int(values["file_id"]),
                        {**latest, "updated_at": utc_now_text()})
            return check_id

    def check_backup_file(self, file_id: int, *, checksum_now: str | None, size_now: int | None = None,
                          checked_by: str = "scrub", by_run_id: str = "", location: str = "source",
                          checked_at: str | None = None) -> str:
        """Hold a file found on disk now - or not found: ``checksum_now=None`` - to the checksum this
        catalog STORED when the backup wrote it, and record the answer. Returns match | mismatch |
        missing.

        The comparison is made here, against the stored value, never by a caller with a hash of its
        own: the operator's question is *is the file still the one the backup wrote*, and only the
        catalog holds that answer.
        """
        self.initialize()
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM backup_files WHERE file_id = ?", (int(file_id),)).fetchone()
        if row is None:
            raise BackupCatalogError(f"no backup file {file_id} in the catalog.")
        stored = row["checksum_after_backup"]
        now = (checksum_now or "").lower() or None
        result = "missing" if now is None else ("match" if stored and now == stored else "mismatch")
        self.record_file_check(
            file_id=int(file_id), server_id=row["server_id"], database_name=row["database_name"],
            file_name=row["file_name"], file_type=row["file_type"], file_path=row["file_path"],
            checked_at=checked_at or _check_moment(), checked_by=checked_by, by_run_id=by_run_id,
            location=location, checksum_after_backup=stored, checksum_now=now, size_now=size_now,
            result=result)
        return result

    def files_to_check(self, *, server_id: str = "", backup_id: str = "", limit: int = 500,
                       unhashed_of_run: int | None = None, found_missing: bool = False) -> list[dict[str, Any]]:
        """Catalogued backup files not pruned, the ones checked longest ago (or never) first.

        A file already found ``missing`` is not offered again (*a file known lost is said once*): it
        was the CRITICAL of the run that found it, and re-checking it made every later run of its
        entry CRITICAL for the same loss. Nor is one found ``damaged``: its bytes could not be read,
        and reading them again is the same loss said again. ``found_missing`` offers the first kind, and it alone: a person asked.

        ``unhashed_of_run``: only the files that backup run could not hash (``hash_failed``) - what a recover step
        finishes for it, its other files left to the scrub's own turn."""
        self.initialize()
        where = ["state = 'missing'" if found_missing else "state NOT IN ('pruned', 'missing', 'damaged')"]
        params: list[Any] = []
        if server_id:
            where.append("server_id = ?")
            params.append(server_id)
        if backup_id:
            where.append("backup_id = ?")
            params.append(backup_id)
        if unhashed_of_run is not None:
            where += ["backup_run_id = ?", "verdict = 'hash_failed'"]
            params.append(int(unhashed_of_run))
        # With its run's start (0.39.0): the earliest a file can have been written, which a scrub holds
        # a gone file's age to - its backup_started_at is empty on the rows written before that column.
        where = [f"f.{clause}" for clause in where]
        sql = (f"SELECT f.*, r.started_at AS run_started_at FROM backup_files f "
               f"LEFT JOIN backup_runs r ON r.backup_run_id = f.backup_run_id WHERE {' AND '.join(where)} "
               "ORDER BY CASE WHEN f.last_checked_at IS NULL THEN 0 ELSE 1 END, f.last_checked_at, f.file_id LIMIT ?")
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(sql, (*params, int(limit)))]

    # ------------------------------------------------------------------ #
    # Restore and copy-only side
    # ------------------------------------------------------------------ #
    def start_restore_run(self, *, clock: run_clock.RunClock | None = None, **values: Any) -> int:
        """Open a restore / copy-only / offload run. Its start is ``clock``'s, or one this store takes now - held in
        this process, so ``set_restore_run(end=True)`` ends it on the same clock - or the ``started_at``
        the caller gives, whose ``ended_at`` is then the caller's to give."""
        values = _known("restore_runs", values)
        clock = self._started(values, clock)
        values.update(_asked_moment(values.get("point_in_time"), str(values["started_at"])))
        _require(values, "action", "source_server_id", "target_server_id")
        if values.get("copy_max_retry") is None:
            # Never filled in here: the entry states it (lib.integrity), and a run that does not
            # know it has not read its entry.
            raise BackupCatalogError("copy_max_retry is required - the entry's integrity.copy_max_retry.")
        _one_of(values, "action", I.RUN_ACTIONS)
        _one_of(values, "phase", I.RESTORE_PHASES)
        # The claim: the process writing the row is the one doing the work - every caller starts
        # its run in the process that copies and restores - so a later sweep can ask whether it is gone.
        if values.get("claim_pid") is None:
            values["claim_pid"] = os.getpid()
            values.setdefault("claim_started", process_liveness.process_start_marker(os.getpid()) or None)
        values.setdefault("claim_node", node_identity.current() or None)
        self.initialize()
        with self.connect() as conn:
            restore_run_id = _insert(conn, "restore_runs", values)
        self._hold_clock("restore_runs", restore_run_id, clock)
        return restore_run_id

    def has_restored(self, restore_id: str, target_server_id: str) -> bool:
        """Whether this entry has restored onto that target before, to the end."""
        with self.connect() as conn:
            return conn.execute(
                "SELECT 1 AS found FROM restore_runs WHERE restore_id = ? AND target_server_id = ? "
                "AND action = ? AND phase = ? LIMIT 1",
                (str(restore_id), str(target_server_id), I.ACTION_RESTORE, "done")).fetchone() is not None

    def open_restore_runs(self) -> list[dict[str, Any]]:
        """Every restore / copy / offload run with no ``ended_at``, with what it claims."""
        self.initialize()
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT restore_run_id, action, restore_id, target_server_id, node_host, claim_pid, claim_node, "
                "claim_started, app_version, started_at, phase FROM restore_runs WHERE ended_at IS NULL "
                "ORDER BY restore_run_id")]

    def close_ended_restore_run(self, restore_run_id: int, *, error_text: str) -> dict[str, Any]:
        """Close a run whose process is proven gone: ``phase`` error, ``ended_at`` now, its files
        still ``copying`` marked ``interrupted``. Only while it is still open - a run that finished between
        the sweep's read and this write keeps its own verdict. Answers ``closed`` and ``files``.

        ``ended_at`` is when the sweep found it ended: its process is gone, so no length of it was measured. A
        ``now`` before the run's start - the node's clock set back since - is refused by name, and the
        next sweep closes it."""
        self.initialize()
        now = utc_now_text()
        with self.connect() as conn:
            _hold_order(conn, "restore_runs", "restore_run_id", int(restore_run_id), now)
            cursor = conn.execute(
                "UPDATE restore_runs SET phase = 'error', ended_at = ?, error_text = ? "
                "WHERE restore_run_id = ? AND ended_at IS NULL", (now, error_text, int(restore_run_id)))
            closed = bool(getattr(cursor, "rowcount", 0))
        if not closed:
            return {"closed": False, "files": 0, "files_error": ""}
        # Its steps too: the step it was in when its process ended is failed with the same why - a step left
        # `running` for ever would read as one still going.
        with self.connect() as conn:
            FS.close_running_steps(conn, restore_run_id=int(restore_run_id), error_text=error_text, now=now)
        try:
            with self.connect() as conn:
                cursor = conn.execute(
                    "UPDATE restore_run_files SET verdict = 'interrupted', copy_ended_at = COALESCE(copy_ended_at, ?), "
                    "updated_at = ? WHERE restore_run_id = ? AND verdict = 'copying'", (now, now, int(restore_run_id)))
                files = max(int(getattr(cursor, "rowcount", 0) or 0), 0)
        except Exception as exc:  # noqa: BLE001 - a SQLite catalog of version 11 refuses the verdict: said
            return {"closed": True, "files": 0, "files_error": f"{type(exc).__name__}: {exc}"[:300]}
        return {"closed": True, "files": files, "files_error": ""}

    def set_restore_run(self, restore_run_id: int, *, end: bool = False, **values: Any) -> None:
        """Move a run on. ``end``: the run ends now, at its start plus its length on the clock this process started it
        with (:meth:`_run_end`) - the way every run dbabrain itself runs is closed. An ``ended_at`` given
        instead is the caller's; either way an end before the run's start is refused by name, never stored."""
        values = _known("restore_runs", values)
        if end and "ended_at" in values:
            raise BackupCatalogError("a run ends once: end=True measures its end, or ended_at gives it - not both.")
        if "point_in_time" in values:
            asked = _asked_moment(values.pop("point_in_time"), "")
            # Latest keeps the moment the run recorded when it started: the moment it was asked.
            values.update({"latest": True} if asked["latest"] else asked)
        _one_of(values, "phase", I.RESTORE_PHASES)
        self.initialize()
        with self.connect() as conn:
            if end:
                values["ended_at"] = self._run_end(conn, "restore_runs", "restore_run_id", int(restore_run_id))
            if values.get("ended_at") is not None:
                _hold_order(conn, "restore_runs", "restore_run_id", int(restore_run_id), values["ended_at"])
            _update(conn, "restore_runs", "restore_run_id", int(restore_run_id), values)
            _mark_used(conn, restore_run_id=int(restore_run_id))

    def add_run_file(self, **values: Any) -> int:
        """One file of a run, written once its source has been hashed (or found missing)."""
        values = _known("restore_run_files", values)
        _require(values, "restore_run_id", "source_server_id", "target_server_id", "file_name",
                 "file_type", "source_path", "target_path")
        if values.get("copy_max_retry") is None:
            raise BackupCatalogError("copy_max_retry is required - the entry's integrity.copy_max_retry.")
        _one_of(values, "file_type", I.FILE_TYPES)
        _one_of(values, "verdict", I.RUN_FILE_VERDICTS)
        signer = self.signer() if values.get("verdict") in I.PROVEN_VERDICTS else None
        self.initialize()
        with self.connect() as conn:
            run_file_id = _insert(conn, "restore_run_files", values)
            _mark_used(conn, run_file_id=run_file_id)
            if signer is not None:
                data_signing.sign_row(conn, signer, "copy_proof", "restore_run_files", "run_file_id", run_file_id)
            return run_file_id

    def set_run_file(self, run_file_id: int, **values: Any) -> None:
        values = _known("restore_run_files", values)
        _one_of(values, "verdict", I.RUN_FILE_VERDICTS)
        _one_of(values, "av_scan_status", I.AV_SCAN_STATUSES)
        # A copy proven is signed: a repository restore applies a file on it. Asked before the transaction.
        proof = set(values) & set(data_signing.FIELDS["copy_proof"])
        signer = self.signer() if proof else None
        self.initialize()
        with self.connect() as conn:
            _update(conn, "restore_run_files", "run_file_id", int(run_file_id),
                    {**values, "updated_at": utc_now_text()})
            _mark_used(conn, run_file_id=int(run_file_id))
            if signer is not None:
                verdict = conn.execute("SELECT verdict FROM restore_run_files WHERE run_file_id = ?",
                                       (int(run_file_id),)).fetchone()
                if verdict is not None and verdict["verdict"] in I.PROVEN_VERDICTS:
                    data_signing.sign_row(conn, signer, "copy_proof", "restore_run_files", "run_file_id",
                                          int(run_file_id))

    def check_run_file(self, run_file_id: int, *, side: str, checksum_now: str | None,
                       checked_at: str | None = None) -> str:
        """One side of a copied file, found on disk now (or not: ``checksum_now=None``), held to the
        checksum dbabrain STORED for it - the backup's ``checksum_after_backup``, or, for a file no
        backup recorded, the source's hash taken at the copy. ``side`` is ``source`` or ``target``.
        Sets that side's ``*_on_disk``, ``*_checksum_matches`` and ``*_checked_at``; returns
        match | mismatch | missing.
        """
        if side not in ("source", "target"):
            raise BackupCatalogError(f"side must be source or target; got {side!r}.")
        self.initialize()
        with self.connect() as conn:
            row = conn.execute("SELECT checksum_after_backup, checksum_source_before_copy "
                               "FROM restore_run_files WHERE run_file_id = ?", (int(run_file_id),)).fetchone()
        if row is None:
            raise BackupCatalogError(f"no copied file {run_file_id} in the catalog.")
        stored = row["checksum_after_backup"] or row["checksum_source_before_copy"]
        now = (checksum_now or "").lower() or None
        result = "missing" if now is None else ("match" if stored and now == stored else "mismatch")
        self.set_run_file(run_file_id, **{
            f"{side}_on_disk": 0 if result == "missing" else 1,
            f"{side}_checksum_matches": {"match": 1, "mismatch": 0}.get(result),
            f"{side}_checked_at": checked_at or utc_now_text()})
        return result

    def record_copy_attempt(self, **values: Any) -> int:
        values = _known("copy_attempts", {"started_at": utc_now_text(), **values})
        _require(values, "run_file_id", "attempt_no", "source_server_id", "target_server_id",
                 "file_name", "file_type", "source_path", "target_path",
                 "checksum_source_before_copy", "result")
        _one_of(values, "file_type", I.FILE_TYPES)
        _one_of(values, "result", I.ATTEMPT_RESULTS)
        self.initialize()
        with self.connect() as conn:
            return _insert(conn, "copy_attempts", values)

    # ------------------------------------------------------------------ #
    # The chain a restore applied (0.39.0)
    # ------------------------------------------------------------------ #
    def backup_file_facts(self, *, server_id: str, file_names: list[str]) -> dict[str, dict[str, Any]]:
        """``file_name`` -> ``{file_id, database_name, file_type, backup_ended_at}`` for a server's
        catalogued backup files, **whatever their state**: a file released at its source once its
        repository copy was proven reads ``pruned`` there, and it is exactly the file a restore from
        the repository applies (:meth:`stored_files` leaves those out - it answers for a copy read
        from the server). The newest row of a name wins."""
        if not file_names:
            return {}
        self.initialize()
        found: dict[str, dict[str, Any]] = {}
        with self.connect() as conn:
            for start in range(0, len(file_names), 400):
                chunk = file_names[start:start + 400]
                marks = ", ".join("?" for _ in chunk)
                for row in conn.execute(
                        "SELECT file_id, file_name, database_name, file_type, backup_ended_at FROM backup_files "
                        f"WHERE server_id = ? AND file_name IN ({marks}) ORDER BY file_id DESC",
                        (server_id, *chunk)):
                    found.setdefault(str(row["file_name"]), dict(row))
        return found

    def pruned_now(self, file_ids: list[int]) -> dict[int, str]:
        """``file_id`` -> its ``pruned_by``, for the rows the catalog marks pruned NOW (2.1.0).

        The scrub lists its rows before it hashes them, and the offload may release a file at source in
        between - its copy verified, the row marked pruned. Read from the listing, such a file was "gone":
        three WAL segments released at 17:29:36-40Z and hashed at 17:29:42Z engaged the lockdown of
        2026-12-03. The row as it is now is the answer, not the row as it was listed."""
        ids = sorted({int(one) for one in file_ids if one is not None})
        if not ids:
            return {}
        self.initialize()
        found: dict[int, str] = {}
        with self.connect() as conn:
            for start in range(0, len(ids), 400):
                chunk = ids[start:start + 400]
                marks = ", ".join("?" for _ in chunk)
                for row in conn.execute(
                        "SELECT file_id, pruned_by FROM backup_files "
                        f"WHERE state = 'pruned' AND file_id IN ({marks})", tuple(chunk)):
                    found[int(row["file_id"])] = str(row["pruned_by"] or "pruned since the scrub listed it")
        return found

    def backup_ended_at_of(self, file_ids: list[int]) -> dict[int, str]:
        """``file_id`` -> when that backup finished (``backup_ended_at``, else the row's own time) - the
        time a file decrypted from the repository is given on the target (0.39.0), as a plain copy
        keeps its source's. A decrypted file is otherwise dated by the decryption."""
        ids = sorted({int(one) for one in file_ids if one is not None})
        if not ids:
            return {}
        self.initialize()
        found: dict[int, str] = {}
        with self.connect() as conn:
            for start in range(0, len(ids), 400):
                chunk = ids[start:start + 400]
                marks = ", ".join("?" for _ in chunk)
                for row in conn.execute(
                        "SELECT file_id, COALESCE(backup_ended_at, created_at) AS ended FROM backup_files "
                        f"WHERE file_id IN ({marks})", tuple(chunk)):
                    if row["ended"]:
                        found[int(row["file_id"])] = str(row["ended"])
        return found

    def plan_chain(self, restore_run_id: int, files: list[dict[str, Any]]) -> int:
        """Write the chain a restore is about to apply - every file, in order, ``planned`` - before
        its first step runs. A run's chain is written once: a second call for the same run changes
        nothing and answers 0 (a retried step must not double the record). Returns the rows written. The plan is
        signed with the node's data key: a restore in place applies only a plan that verifies."""
        signer = self.signer()
        self.initialize()
        with self.connect() as conn:
            held = conn.execute("SELECT 1 FROM restore_chain_files WHERE restore_run_id = ? LIMIT 1",
                                (int(restore_run_id),)).fetchone()
            if held is not None:
                return 0
            for position, item in enumerate(files, start=1):
                values = _known("restore_chain_files", {**_chain_moments(item), "restore_run_id": int(restore_run_id),
                                                        "position": position, "result": "planned"})
                _require(values, "source_server_id", "target_server_id", "step", "file_name", "file_path")
                _one_of(values, "step", CHAIN_STEPS)
                _insert(conn, "restore_chain_files", values)
            data_signing.sign_plan(conn, signer, int(restore_run_id))
        return len(files)

    def set_chain_step(self, restore_run_id: int, positions: list[int], *, result: str,
                       error_text: str = "") -> None:
        """What became of the files one restore step carried: ``applied``; ``skipped`` with the
        engine's reason (a log the restore passed over and still reached its end); or ``failed`` with
        the step's own error. Files after a failed step stay ``planned`` - never reached."""
        if result not in CHAIN_RESULTS:
            raise BackupCatalogError(f"result must be one of {', '.join(CHAIN_RESULTS)}; got {result!r}.")
        if not positions:
            return
        self.initialize()
        now = utc_now_text()
        marks = ", ".join("?" for _ in positions)
        with self.connect() as conn:
            conn.execute(
                f"UPDATE restore_chain_files SET result = ?, error_text = ?, applied_at = ?, updated_at = ? "
                f"WHERE restore_run_id = ? AND position IN ({marks})",
                (result, str(error_text or "")[:2000], now if result == "applied" else None, now,
                 int(restore_run_id), *[int(p) for p in positions]))
            # A file's restore mark moves when its line is applied, not when it is copied.
            _mark_used(conn, restore_run_id=int(restore_run_id), positions=[int(p) for p in positions])

    def chain_of(self, restore_run_id: int) -> list[dict[str, Any]]:
        """One restore's chain, in the order it was applied."""
        self.initialize()
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT * FROM restore_chain_files WHERE restore_run_id = ? ORDER BY position",
                (int(restore_run_id),))]

    def unfinished_chain(self, *, restore_id: str, target_server_id: str) -> list[dict[str, Any]]:
        """The chain rows of this entry's restores onto that target SINCE ITS LAST FINISHED ONE, oldest
        first (0.39.0): what a failed run - or one that was killed and never closed its row -
        planned and applied. A later run holds what the target says it holds to these rows before it
        goes on from a database left RESTORING. Empty when the newest restore with a chain ended ``done``."""
        self.initialize()
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT cf.*, rr.phase AS run_phase, rr.started_at AS run_started_at "
                "FROM restore_chain_files cf JOIN restore_runs rr ON rr.restore_run_id = cf.restore_run_id "
                "WHERE rr.restore_id = ? AND rr.target_server_id = ? AND rr.phase <> 'done' "
                "AND rr.restore_run_id > COALESCE((SELECT MAX(d.restore_run_id) FROM restore_runs d "
                "WHERE d.restore_id = ? AND d.target_server_id = ? AND d.phase = 'done' AND EXISTS "
                "(SELECT 1 FROM restore_chain_files c WHERE c.restore_run_id = d.restore_run_id)), 0) "
                "ORDER BY cf.restore_run_id, cf.position",
                (str(restore_id), str(target_server_id), str(restore_id), str(target_server_id)))]

    def restore_history(self, *, since: str = "", limit: int = 60, server_id: str = "") -> list[dict[str, Any]]:
        """The newest restores and what each applied (0.39.0), newest first: each run's own row -
        its entry, where from and onto, the moment asked, how it ended, where each database stopped
        (``landed_json``) - with its chain files in the order they went in under ``chain``. A copy-only
        run restores nothing and is not listed; a restore from before 0.39.0 has an empty chain.

        ``server_id``: only the restores that read that server's backups or restored onto it - a
        server page's. By the run's own source and target, not by its chain files, so a run that
        failed before its first file is still that server's."""
        self.initialize()
        with self.connect() as conn:
            runs = [dict(row) for row in conn.execute(
                "SELECT restore_run_id, restore_id, source_server_id, target_server_id, point_in_time, latest, tier, "
                "phase, started_at, ended_at, databases_ok, databases_failed, error_text, refused_reason, "
                "landed_json FROM restore_runs WHERE action = ? AND (? = '' OR started_at >= ?) "
                "AND (? = '' OR source_server_id = ? OR target_server_id = ?) "
                "ORDER BY started_at DESC, restore_run_id DESC LIMIT ?",
                (I.ACTION_RESTORE, since, since or None, server_id, server_id, server_id, int(limit))).fetchall()]
            by_run = {int(run["restore_run_id"]): run for run in runs}
            for run in runs:
                run["chain"] = []
                # Its steps as its list ran them: which failed, and whether a rerun recovers it.
                run["run_steps"] = []
            ids = list(by_run)
            for start in range(0, len(ids), 200):
                chunk = ids[start:start + 200]
                marks = ", ".join("?" for _ in chunk)
                for row in conn.execute(
                        f"SELECT * FROM restore_chain_files WHERE restore_run_id IN ({marks}) "
                        "ORDER BY restore_run_id, position", tuple(chunk)):
                    by_run[int(row["restore_run_id"])]["chain"].append(dict(row))
                for row in conn.execute(
                        "SELECT restore_run_id, number, step_code, name, state, recoverable, error_text, started_at, "
                        f"ended_at, recovered_by_restore_run_id FROM run_steps WHERE restore_run_id IN ({marks}) "
                        "ORDER BY restore_run_id, number", tuple(chunk)):
                    by_run[int(row["restore_run_id"])]["run_steps"].append(dict(row))
        return runs

    def open_backup_steps(self, *, server_id: str) -> list[dict[str, Any]]:
        """A server's backup steps that failed and wait for a later backup to carry them on (``recoverable: yes``),
        oldest first - what its page says is still open. Read only."""
        self.initialize()
        with self.connect() as conn:
            return FS.open_backup_steps(conn, server_id=str(server_id))

    def restores_using(self, file_id: int, *, limit: int = 100) -> list[dict[str, Any]]:
        """Every restore that applied one backup file, newest first - the run, its entry, its target,
        the moment it restored to, how it ended, and this file's place and result in it."""
        self.initialize()
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT rr.restore_run_id, rr.restore_id, rr.source_server_id, rr.target_server_id, "
                "rr.point_in_time, rr.started_at, rr.ended_at, rr.phase, cf.position, cf.step, "
                "cf.database_name, cf.restored_as, cf.result, cf.stopat, cf.applied_at "
                "FROM restore_chain_files cf JOIN restore_runs rr ON rr.restore_run_id = cf.restore_run_id "
                "WHERE cf.file_id = ? ORDER BY rr.started_at DESC, cf.position LIMIT ?",
                (int(file_id), int(limit)))]

    def server_restore_chains(self, server_id: str, *, since: str = "", limit: int = 2000) -> list[dict[str, Any]]:
        """Every chain file of the restores that read ``server_id``'s backups, newest run first and in
        chain order inside a run - what a page lists under each restore."""
        self.initialize()
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT cf.*, rr.restore_id, rr.point_in_time, rr.started_at AS run_started_at, "
                "rr.ended_at AS run_ended_at, rr.phase AS run_phase "
                "FROM restore_chain_files cf JOIN restore_runs rr ON rr.restore_run_id = cf.restore_run_id "
                "WHERE cf.source_server_id = ? AND (? = '' OR rr.started_at >= ?) "
                "ORDER BY rr.started_at DESC, cf.restore_run_id DESC, cf.position LIMIT ?",
                (server_id, since, since or None, int(limit)))]

    # ------------------------------------------------------------------ #
    # Reads
    # ------------------------------------------------------------------ #
    def backup_history(self, *, server_id: str, since: str = "", database_name: str = "",
                       limit: int = 500) -> list[dict[str, Any]]:
        """A server's backup files, oldest first - what ``db.cli backup-history`` prints."""
        self.initialize()
        sql = ("SELECT * FROM backup_files WHERE server_id = ?"
               + (" AND backup_ended_at >= ?" if since else "")
               + (" AND database_name = ?" if database_name else "")
               + " ORDER BY database_name, backup_ended_at, file_id LIMIT ?")
        params = [server_id, *([since] if since else []), *([database_name] if database_name else []),
                  int(limit)]
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(sql, tuple(params))]

    def catalogued_servers(self) -> list[str]:
        """Every server the catalog holds a backup file of, or a copy from or onto - the fleet page's
        rows (backup.html; backup-restore.html until 2.0.0)."""
        self.initialize()
        with self.connect() as conn:
            found = {str(r["server_id"]) for r in conn.execute("SELECT DISTINCT server_id FROM backup_files")}
            for r in conn.execute("SELECT DISTINCT source_server_id, target_server_id FROM restore_run_files"):
                found.update({str(r["source_server_id"]), str(r["target_server_id"])})
        return sorted(server for server in found if server)

    def drill_runs(self) -> list[dict[str, Any]]:
        """Every restore drill (a copy-only or an offload is no drill), newest first: what the *Restore drills* section
        counts per entry. The whole history: a window hid the last success of an entry run less often than it."""
        self.initialize()
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT restore_run_id, restore_id, source_server_id, target_server_id, tier, phase, "
                "databases_ok, databases_failed, started_at, ended_at, error_text, refused_reason "
                "FROM restore_runs WHERE action = ? ORDER BY started_at DESC", (I.ACTION_RESTORE,)).fetchall()]

    def restore_online_times(self) -> list[dict[str, Any]]:
        """Per successful restore run and database, when that database was back - the last of its chain's
        steps applied (the one WITH RECOVERY) - beside the run's start and end: what the restore page reads a
        measured RTO from (2.1: *the restore page has no RTO, RPO ... each database on its own, and the
        instance's total*). A run whose databases all came back (``done``, none failed); its steps'
        ``applied_at`` are the store's own, so nothing is estimated. Oldest first.

        ``job_started_at`` is when the restore itself began, its job's START line (:meth:`restore_job_starts`), ``None``
        for a restore older than that line; ``copy_seconds`` its copy and decryption from the repository (*count the
        copy and decryption from the repository too* - 49 minutes of one drill on 28 Nov). A restore up to 2.5 opened
        its run row after the copy; since 2.6 the row is opened first and the job's COPY_DONE line says when the copy
        ended.

        ``full_seconds``, ``diff_seconds``, ``log_seconds``: each database's own steps, each step timed from the step
        before it **in the run**, whichever database that was of. Since 2.6 a restore applies every full, then every
        differential, then the logs; timed from its own database's step before, each one also counted the others' work
        between them, and the range to expect began above the time the whole restore had taken. ``db_bytes``
        and ``run_bytes``: the database's files and all of the run's, to share the copy among its databases."""
        self.initialize()
        with self.connect() as conn:
            steps = [dict(row) for row in conn.execute(
                "SELECT rr.restore_run_id, rr.restore_id, rr.source_server_id, rr.target_server_id, rr.started_at, "
                "rr.ended_at, c.database_name, c.step, c.applied_at "
                "FROM restore_runs rr JOIN restore_chain_files c ON c.restore_run_id = rr.restore_run_id "
                "WHERE rr.action = ? AND rr.phase = 'done' AND COALESCE(rr.databases_failed, 0) = 0 "
                "AND c.result = 'applied' AND c.applied_at IS NOT NULL "
                "ORDER BY rr.started_at, rr.restore_run_id, c.applied_at, c.position",
                (I.ACTION_RESTORE,)).fetchall()]
            ids = sorted({int(row["restore_run_id"]) for row in steps})
            sizes: dict[tuple[int, str], float] = {}
            for chunk in (ids[i:i + 500] for i in range(0, len(ids), 500)):
                marks = ", ".join("?" for _ in chunk)
                for row in conn.execute(
                        "SELECT restore_run_id, database_name, SUM(size_source_bytes) AS bytes FROM restore_run_files "
                        f"WHERE restore_run_id IN ({marks}) GROUP BY restore_run_id, database_name", tuple(chunk)).fetchall():
                    sizes[(int(row["restore_run_id"]), str(row["database_name"] or "").lower())] = float(row["bytes"] or 0)
        by_run: dict[int, list[dict[str, Any]]] = {}
        for row in steps:
            by_run.setdefault(int(row["restore_run_id"]), []).append(row)
        starts = self.restore_job_starts()
        previous: dict[str, datetime] = {}
        found: list[dict[str, Any]] = []
        for run, applied in by_run.items():
            head = {key: applied[0][key] for key in ("restore_run_id", "restore_id", "source_server_id", "target_server_id",
                                                     "started_at", "ended_at")}
            opened = _moment(head["started_at"])
            after = previous.get(str(head["restore_id"]))
            # The newest START of this entry before its row was opened, and after the run before it - one
            # START is never two restores' beginning.
            job = max((job for job in starts.get(str(head["restore_id"]), [])
                       if opened is not None and job["start"] <= opened and (after is None or job["start"] > after)),
                      key=lambda job: job["start"], default={})
            if opened is not None:
                previous[str(head["restore_id"])] = opened
            copied = max((moment for moment in (opened, job.get("copy_done")) if moment is not None), default=None)
            head.update(
                job_started_at=job["start"].strftime("%Y-%m-%dT%H:%M:%SZ") if job else None,
                copy_seconds=(copied - job["start"]).total_seconds() if job and copied is not None else None,
                # The check and the clearing after the databases were back; None where the job's lines do not say (a
                # restore before they were written, or one with no check).
                check_seconds=((job["check_done"] - job["check_start"]).total_seconds()
                               if "check_start" in job and "check_done" in job else None),
                clear_seconds=((job["plain_done"] - job["check_done"]).total_seconds()
                               if "plain_done" in job and "check_done" in job else None),
                run_bytes=sum(size for (of, _name), size in sizes.items() if of == run) or None)
            databases: dict[str, dict[str, Any]] = {}
            before = copied
            for step in applied:
                name, at = str(step["database_name"] or ""), _moment(step["applied_at"])
                database = databases.setdefault(name, {
                    **head, "database_name": step["database_name"], "full_seconds": 0.0, "diff_seconds": 0.0,
                    "log_seconds": 0.0, "logs": 0, "db_bytes": sizes.get((run, name.lower()))})
                database["online_at"] = step["applied_at"]
                kind = {"restore-log": "log", "restore-diff": "diff"}.get(str(step["step"]), "full")
                database["logs"] += kind == "log"
                if at is not None and before is not None:
                    database[f"{kind}_seconds"] += max(0.0, (at - before).total_seconds())
                    before = max(before, at)
            found.extend(databases.values())
        return found

    #: The lines of a restore job its times are read from, and the names each has been written under: a step's line is
    #: named by its function since 2.6 (``restore_check_done``). The record is append-only, so both are in it.
    _STEP_LINES = {"start": ("start",), "copy_done": ("copy_done", "restore_copy_done"),
                   "check_start": ("check_start", "restore_check_start"), "check_done": ("check_done", "restore_check_done"),
                   "plain_done": ("plain_done", "restore_plain_files_cleared_done"), "end": ("end",)}
    #: And the two commands that restore an entry. Read under ``restore-by-id`` alone, no restore of the schedule's
    #: (``restore-workflow``) had a start, a copy or a check on the page.
    _JOB_STEPS = {f"backup_restore.{command}.{line}": step for step, lines in _STEP_LINES.items()
                  for command in ("restore-by-id", "restore-workflow") for line in lines}

    def restore_job_starts(self) -> dict[str, list[dict[str, datetime]]]:
        """``{restore_id: [{"start", "copy_done", "check_start", "check_done", "plain_done", "end": moment}, ...]}`` - each
        restore job (not a dry run) from its lines in ``job_runs`` and its archive ``job_runs_history``: when it
        began, when its copy ended, and how long its check of the databases and the clearing of its plain files took after
        they were back (*show how long the check took, and the clearing, too*). Every line of one job carries the job's
        start as its ``started_at``; a step's own moment is its ``created_at``. A store without the archive reads the
        live table."""
        jobs: dict[tuple[str, datetime], dict[str, datetime]] = {}
        marks = ", ".join("?" for _ in self._JOB_STEPS)
        for table in ("job_runs", "job_runs_history"):
            try:
                with self.connect() as conn:
                    lines = conn.execute(
                        f"SELECT job_code, started_at, created_at, metadata_json FROM {table} WHERE job_code IN ({marks}) "
                        "ORDER BY created_at",
                        tuple(self._JOB_STEPS)).fetchall()
            except Exception:  # noqa: BLE001 - an archive table this store has not made: the live one is enough
                continue
            for line in lines:
                meta = line["metadata_json"]
                if isinstance(meta, (str, bytes)):
                    try:
                        meta = json.loads(meta)
                    except ValueError:
                        meta = {}
                began = _moment(line["started_at"])
                if not isinstance(meta, dict) or meta.get("dry_run") or not meta.get("restore_id") or began is None:
                    continue
                step = self._JOB_STEPS[str(line["job_code"])]
                at = began if step == "start" else _moment(line["created_at"])
                if at is not None:
                    jobs.setdefault((str(meta["restore_id"]), began), {"start": began})[step] = at
        found: dict[str, list[dict[str, datetime]]] = {}
        for (restore_id, _began), steps in jobs.items():
            found.setdefault(restore_id, []).append(steps)
        return found

    def coverage(self) -> list[dict[str, Any]]:
        """Per server, database and file type, what its held backups cover - on the server, or verified on the
        repository (0.37.0: a backup released at its source still restores from there): how many files, the newest, and
        how many are copied off the host, wait to be, or failed to be - the rest nobody asked a copy of.
        Whether a restore of them is proven is ``db.restore_drill``'s: asked
        here of the files still held, it forgot every drill whose backup retention had removed."""
        self.initialize()
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT server_id, database_name, engine, file_type, COUNT(*) AS files, "
                "MAX(COALESCE(backup_ended_at, created_at)) AS newest, "
                "SUM(CASE WHEN offload_state = 'verified' THEN 1 ELSE 0 END) AS offloaded, "
                "SUM(CASE WHEN offload_state = 'pending' THEN 1 ELSE 0 END) AS waiting, "
                f"SUM(CASE WHEN offload_state IN ({', '.join(repr(one) for one in sorted(FAILED_STATES))}) THEN 1 ELSE 0 END) AS failed "
                f"FROM backup_files WHERE {HELD} "
                "GROUP BY server_id, database_name, engine, file_type ORDER BY server_id, database_name").fetchall()]

    def server_backup_files(self, server_id: str, *, limit: int = 500,
                            logs: bool | None = None) -> list[dict[str, Any]]:
        """A server's backup files, newest first - the server page's *Backup & restore files*.

        Each row also carries its own restore mark (``last_restore_*``, moved only by a run that APPLIED the file)
        and two counts: every restore or copy that COPIED the file (``used_count``), and the ones that
        **restored it successfully** - a proven copy (``match`` / ``copied`` / ``recopied``) of a file the run
        applied (:func:`applied_by_its_run`: a ``chain_position`` alone does not say it, as a line's file
        is chosen before it is applied) in a ``restore`` run that ended ``done`` (``restored_ok_count``,
        with the last such run's time and target). Matched by ``file_id``, or
        by the source server and the file name for a copy made before the file was catalogued.

        And (0.39.0) the restores that APPLIED it by how they ended - ``restore_done_count``,
        ``restore_fail_count`` (``error`` / ``refused``: it went in, the run failed after it); a run that copied it
        and never applied it - failed first, passed it over, or left it out of its line - counts in neither
        (one run counted a failure on 239 files it never restored). And what happened to THIS file in the restore
        its mark names: whether that run applied it (``last_applied``: a mark written before 2.7 may name a run
        that only copied it), its line of that run's chain (``last_chain_result`` - applied / skipped / failed /
        planned, never reached - and ``last_chain_error``) and the run's own reason (``last_run_error``). The
        page once showed a log as ``error``: the run had stopped at its first file, a lockdown's refusal, and never
        reached this one - *show restore done, fail with its reason; how many done, how many failed*.

        ``logs`` (0.41.0): ``True`` only the log stream's files (``LOG`` / ``WAL`` / ``ARCHIVELOG``),
        ``False`` every other, ``None`` all. The fleet page read the newest 500 of all, and on a server
        with a log every 15 minutes those were the last hours' logs only - not the full every restore
        of them needs.
        """
        self.initialize()
        log_types = "(" + ", ".join(f"'{t}'" for t, level in sorted(I.LEVEL_OF_FILE_TYPE.items())
                                    if level == "log") + ")"
        of_kind = "" if logs is None else f"AND bf.file_type {'' if logs else 'NOT '}IN {log_types} "
        proven = "(" + ", ".join(f"'{v}'" for v in I.PROVEN_VERDICTS) + ")"
        # The page's files once, then every copy and restore of them once, joined. Each count was a
        # subquery of its own per file - six of them, and each read every run file the server ever sourced to find
        # the few copied before their file was catalogued: 500 files over 33,000 run files was 8 seconds a server,
        # and the catalog grows by thousands of run files a day. A run file is of a page file by ``file_id``, or
        # (never both: the second asks for no ``file_id``) by the source server and the file name.
        page = (f"SELECT bf.* FROM backup_files bf WHERE bf.server_id = ? {of_kind}"
                "ORDER BY COALESCE(bf.backup_ended_at, bf.created_at) DESC, bf.file_id DESC LIMIT ?")
        # Restored is APPLIED (2.2.0): a file copied and never applied - a window's extra, a log that
        # holds nothing past its differential, a file of a run that failed before reaching it - is not counted.
        use = (f"SELECT p.file_id AS of_file_id, rf.restore_run_id, rf.verdict, "
               f"CASE WHEN {applied_by_its_run('rf')} THEN 1 ELSE 0 END AS applied FROM page p JOIN restore_run_files rf ")
        uses = (f"{use}ON rf.file_id = p.file_id UNION ALL {use}ON rf.file_id IS NULL "
                "AND rf.source_server_id = p.server_id AND rf.file_name = p.file_name")
        restored = f"u.verdict IN {proven} AND u.applied = 1 AND rr.action = 'restore' AND rr.phase = 'done'"
        runs_of = f"rr.action = '{I.ACTION_RESTORE}' AND u.applied = 1"
        tally = ("SELECT u.of_file_id, "
                 f"SUM(CASE WHEN rr.action <> '{I.ACTION_OFFLOAD}' THEN 1 ELSE 0 END) AS used_count, "
                 f"SUM(CASE WHEN {restored} THEN 1 ELSE 0 END) AS restored_ok_count, "
                 f"MAX(CASE WHEN {restored} THEN rr.ended_at END) AS last_restored_ok_at, "
                 f"SUM(CASE WHEN {runs_of} AND rr.phase = 'done' THEN 1 ELSE 0 END) AS restore_done_count, "
                 f"SUM(CASE WHEN {runs_of} AND rr.phase IN ('error', 'refused') THEN 1 ELSE 0 END) AS restore_fail_count "
                 "FROM uses u JOIN restore_runs rr ON rr.restore_run_id = u.restore_run_id GROUP BY u.of_file_id")
        marked = ("FROM restore_run_files lf WHERE lf.restore_run_id = bf.last_restore_run_id "
                  f"AND lf.file_id = bf.file_id AND {applied_by_its_run('lf')}")
        chain_line = ("FROM restore_chain_files c WHERE c.restore_run_id = bf.last_restore_run_id "
                      "AND (c.file_id = bf.file_id OR (c.file_id IS NULL AND c.file_name = bf.file_name)) "
                      "ORDER BY c.position LIMIT 1")
        sql = (f"WITH page AS ({page}), uses AS ({uses}), tally AS ({tally}) "
               "SELECT bf.*, COALESCE(t.used_count, 0) AS used_count, "
               "COALESCE(t.restored_ok_count, 0) AS restored_ok_count, "
               "t.last_restored_ok_at AS last_restored_ok_at, "
               "(SELECT rr.target_server_id FROM uses u JOIN restore_runs rr ON rr.restore_run_id = u.restore_run_id "
               f"WHERE u.of_file_id = bf.file_id AND {restored} ORDER BY rr.ended_at DESC LIMIT 1) AS last_restored_to, "
               "COALESCE(t.restore_done_count, 0) AS restore_done_count, "
               "COALESCE(t.restore_fail_count, 0) AS restore_fail_count, "
               f"(SELECT COUNT(*) {marked}) AS last_applied, "
               f"(SELECT c.result {chain_line}) AS last_chain_result, "
               f"(SELECT c.error_text {chain_line}) AS last_chain_error, "
               "(SELECT COALESCE(lr.error_text, lr.refused_reason) FROM restore_runs lr "
               "WHERE lr.restore_run_id = bf.last_restore_run_id) AS last_run_error "
               "FROM page bf LEFT JOIN tally t ON t.of_file_id = bf.file_id "
               "ORDER BY COALESCE(bf.backup_ended_at, bf.created_at) DESC, bf.file_id DESC")
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(sql, (server_id, int(limit)))]

    def server_restore_files(self, server_id: str, *, limit: int = 500) -> list[dict[str, Any]]:
        """Every file copied or restored from or onto a server, newest first, with its run's
        outcome - the server page's *Restore files* section. A run that ended ``done`` is a
        restore (or copy) that finished and was verified; its proven files are the tested ones."""
        self.initialize()
        sql = ("SELECT rf.*, rr.action, rr.restore_id, rr.phase AS run_phase, rr.started_at AS run_started_at, "
               "rr.ended_at AS run_ended_at, rr.point_in_time, rr.refused_reason, "
               "COALESCE(rr.error_text, rr.refused_reason) AS run_error, "
               "(SELECT c.result FROM restore_chain_files c WHERE c.restore_run_id = rf.restore_run_id "
               "AND c.file_name = rf.file_name ORDER BY c.position LIMIT 1) AS chain_result, "
               "(SELECT c.error_text FROM restore_chain_files c WHERE c.restore_run_id = rf.restore_run_id "
               "AND c.file_name = rf.file_name ORDER BY c.position LIMIT 1) AS chain_error, "
               # Whether its run applied it: a copy that never went in is copied, not restored.
               f"CASE WHEN {applied_by_its_run('rf')} THEN 1 ELSE 0 END AS applied, "
               # The server whose backup the copied file is (0.41.0): a copy read from the repository
               # names the repository as its source, and was listed as a file of its own beside the backup's row.
               "(SELECT bf.server_id FROM backup_files bf WHERE bf.file_id = rf.file_id) AS backup_server_id "
               "FROM restore_run_files rf JOIN restore_runs rr ON rr.restore_run_id = rf.restore_run_id "
               "WHERE rf.source_server_id = ? OR rf.target_server_id = ? "
               "ORDER BY rr.started_at DESC, rf.chain_position, rf.run_file_id DESC LIMIT ?")
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(sql, (server_id, server_id, int(limit)))]

    def staged_file_facts(self, *, target_server_id: str, paths: list[str]) -> dict[str, dict[str, Any]]:
        """What a restore's copy proved about each staged file - ``{path: {"size_bytes", "sha256"}}``
        for the paths a proven copy put on ``target_server_id`` (0.38.0).

        The facts a staging cleanup deletes by: the newest run file with a proven verdict (``match``,
        ``copied``, ``recopied`` - 0.39.0: read as ``match`` alone, a file a run copied fresh and nobody
        found again was kept past its retention as *not in the catalog*) at that path, whose
        ``checksum_target_after_copy`` and ``size_target_bytes`` are what the copy gate measured ON
        the target. A path no proven copy recorded is absent - the cleanup keeps and
        names such a file. Matched on the path the target host itself uses (``target_host_path``),
        else the entry's own ``target_path``.
        """
        if not paths:
            return {}
        self.initialize()
        proven = "(" + ", ".join(f"'{v}'" for v in I.PROVEN_VERDICTS) + ")"
        found: dict[str, dict[str, Any]] = {}
        with self.connect() as conn:
            for start in range(0, len(paths), 200):
                chunk = paths[start:start + 200]
                marks = ", ".join("?" for _ in chunk)
                for row in conn.execute(
                        "SELECT target_path, target_host_path, size_target_bytes, checksum_target_after_copy "
                        f"FROM restore_run_files WHERE target_server_id = ? AND verdict IN {proven} "
                        "AND checksum_target_after_copy IS NOT NULL AND size_target_bytes IS NOT NULL "
                        f"AND (target_path IN ({marks}) OR target_host_path IN ({marks})) "
                        "ORDER BY run_file_id DESC", (target_server_id, *chunk, *chunk)):
                    facts = {"size_bytes": int(row["size_target_bytes"]),
                             "sha256": str(row["checksum_target_after_copy"])}
                    for path in (row["target_host_path"], row["target_path"]):
                        if path and path in chunk:
                            found.setdefault(str(path), facts)
        return found

    def staged_by_entry(self, *, restore_id: str, target_server_id: str, folder: str,
                        exclude_run_ids: tuple[int, ...] = ()) -> list[dict[str, Any]]:
        """The files one restore entry's runs put in its staging ``folder`` on that target and nobody has
        recorded as gone - the newest proven row per path, oldest first (0.39.0).

        What a successful restore checks for plain files an earlier run of the same entry decrypted and
        left there - a run that failed keeps its files for a continued run, and nobody may run it again.
        A row the copy did not prove (not ``match`` / ``copied`` / ``recopied``, no size or sha256) is
        not listed: a verified delete has nothing to hold it to. Read by the entry's own ``restore_id``,
        never by folder alone: a staging another entry shares is that entry's to clear.

        Every proven verdict, not ``match`` alone: a file copied fresh by this run is ``copied`` (the
        store holds its sha256 to the source's, as it does ``match``). Read as ``match`` only, a plain
        copy from a source that was never encrypted was never listed - the Oracle overwrite test on
        the lab host left its 11 files, 2.35 GB, in the target's staging after a restore that worked: *0
        staged file(s) removed*.

        The newest row of a path decides, gone included: a delete marks the rows it was handed, and an
        older run's row of the same path - a failed run's copy the next run found there - still said
        *on disk*. Read past the newest, the deleted file came back as staged (the same test: 80 files
        of the SQL Server entry and 11 of the Oracle one, all deleted, listed again).
        """
        self.initialize()
        proven = "(" + ", ".join(f"'{v}'" for v in I.PROVEN_VERDICTS) + ")"
        prefix = folder.rstrip("/") + "/"
        skip = {int(one) for one in exclude_run_ids if one is not None}
        found: dict[str, dict[str, Any]] = {}
        with self.connect() as conn:
            for row in conn.execute(
                    "SELECT f.run_file_id, f.restore_run_id, f.source_server_id, f.source_path, f.target_path, "
                    "f.target_host_path, f.size_target_bytes, f.checksum_target_after_copy, f.target_on_disk "
                    "FROM restore_run_files f JOIN restore_runs r ON r.restore_run_id = f.restore_run_id "
                    f"WHERE r.restore_id = ? AND f.target_server_id = ? AND f.verdict IN {proven} "
                    "AND f.checksum_target_after_copy IS NOT NULL AND f.size_target_bytes IS NOT NULL "
                    "ORDER BY f.run_file_id",
                    (str(restore_id), str(target_server_id))):
                if int(row["restore_run_id"]) in skip:
                    continue
                path = str(row["target_host_path"] or row["target_path"] or "")
                if not path.startswith(prefix):
                    continue
                found.pop(path, None)
                found[path] = {"path": path, "run_file_id": int(row["run_file_id"]),
                               "on_disk": row["target_on_disk"],
                               "restore_run_id": int(row["restore_run_id"]),
                               "source_server_id": str(row["source_server_id"]), "source_path": str(row["source_path"]),
                               "size_bytes": int(row["size_target_bytes"]),
                               "sha256": str(row["checksum_target_after_copy"])}
        return [{key: value for key, value in one.items() if key != "on_disk"}
                for one in found.values() if one["on_disk"] is None or int(one["on_disk"]) != 0]

    def run_files(self, restore_run_id: int) -> list[dict[str, Any]]:
        """One run's files in chain order - what ``db.cli copy-history`` prints."""
        self.initialize()
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT * FROM restore_run_files WHERE restore_run_id = ? "
                "ORDER BY chain_position, run_file_id", (int(restore_run_id),))]

    def attempts(self, run_file_id: int) -> list[dict[str, Any]]:
        self.initialize()
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT * FROM copy_attempts WHERE run_file_id = ? ORDER BY attempt_no",
                (int(run_file_id),))]
