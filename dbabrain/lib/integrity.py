"""What a backup file is, and what a restore must prove about it before it runs - one place for both.

Two things live here, and they are the same subject (0.34.0):

* **The words the backup catalog stores.** ``file_type``, the verdicts, the check results and the
  virus-scan status are each one list, read by the store's ``CHECK`` constraints
  (``dbabrain.db.backup_catalog``) and by every writer. A second spelling of ``LOG`` in one writer
  would be a row nobody can group with the rest.
* **The ``integrity`` object on a restore entry** - parsed once here, like ``time_window`` and
  ``cleanup_retention``, never by each app. ``copy_max_retry`` is in it, and **it is stated on every
  entry** (*mandatory, default 3, declared in full in the shared object json*): ``upgrade-config``
  writes it into each entry that has none, ``restore-add`` writes it into each new one, and the
  reference marks the block required, so ``check-objects`` names an entry without it. An entry that
  states nothing is never quietly given 3 at the moment of a copy (rules R50):
  :func:`require_restore_integrity` refuses it where the gate reads it.

Imports nothing from ``dbabrain`` but ``lib`` (rules R04's mirror for ``lib``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from dbabrain.lib import chain_coordinates, coerce, errors

SHA256 = "sha256"
ALGORITHMS = (SHA256,)
#: A SHA-256 and a SHA-1 as lowercase hex - what a request, a catalog row and a script's answer are
#: each held to. One spelling of each: they were written in five modules and in two (0.38.0).
SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")
SHA1_HEX = re.compile(r"^[0-9a-f]{40}$")


def sha256_of_file(path) -> str:
    """The sha256 of a file this process can read, a megabyte at a time - one definition for the
    copy gate's local side and common's file transfers (it was written twice)."""
    import hashlib
    from pathlib import Path

    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()
CHECKSUM_LENGTH = {SHA256: 64}

ENGINES = ("sqlserver", "postgresql", "oracle", "mysql")
BACKUP_LEVELS = ("full", "diff", "log")

#: What the engine wrote, not just the level: a PostgreSQL FULL is several files of different kinds,
#: and a restore has to know which is which.
FILE_TYPES = (
    "FULL", "DIFF", "LOG",                                  # SQL Server: .bak, differential .bak, .trn
    "FULL_BASE", "INCR_BASE", "MANIFEST", "WAL",            # PostgreSQL
    "RMAN_L0", "RMAN_L1", "ARCHIVELOG", "CONTROLFILE", "SPFILE",  # Oracle, RMAN
    # Oracle, logical: an `exp` dump (8i on, read by imp) and a Data Pump `expdp` dump (10g on, read
    # by impdp) - neither is a FULL, a DIFF or a LOG, and neither reads the other's file.
    "EXP_DUMP", "EXPDP_DUMP",
    "CERT",                                                 # a backup certificate a restore stages
)

#: The restore operation each file type goes in by (2.5.0): what a restore's step 0 reads a chain it has
#: not staged yet by, to name each step by the types it applies. A type not here travels with its chain and is
#: applied by no operation of its own - a PostgreSQL manifest, an RMAN controlfile or spfile piece, a certificate.
APPLIED_BY = {
    "FULL": "restore-full", "DIFF": "restore-diff", "LOG": "restore-log",
    "FULL_BASE": "restore-full", "INCR_BASE": "restore-diff", "WAL": "restore-log",
    "RMAN_L0": "restore-full", "RMAN_L1": "restore-diff", "ARCHIVELOG": "restore-log",
    "EXP_DUMP": "restore-full", "EXPDP_DUMP": "restore-full",
}

#: File types never copied to the repository (0.37.0): *certificates and keys are not kept where
#: the backups are* - a stolen repository must not hold both the encrypted backups and what
#: decrypts them. They are kept apart, encrypted, by dbabrain.
NEVER_ON_REPOSITORY = ("CERT",)
#: The fields of a backup file row that never change after it is written - what its row_hash covers,
#: and what its signature signs. The state, the checks and the
#: offload move afterwards and are not in it: they are the record of what happened later, not of what the backup
#: wrote. One tuple here, read by ``db.backup_catalog`` (the hash) and ``db.data_signing`` (the signature): two
#: copies held equal by a test was a duplicate the tree's guard refused in 2.6.0's public suite.
CHAIN_FIELDS = ("backup_id", "server_id", "database_name", "engine", "file_name", "file_type", "file_path",
                "size_bytes", "checksum_after_backup", "backup_started_at", "backup_ended_at", "baseline")
#: The database level of a repository path for a row that names no database. A PostgreSQL row is
#: not one: its receipts name it ``cluster`` (a base backup and its WAL are the whole cluster's), and
#: ``<server_id>/cluster/`` is where those copies live.
INSTANCE_LEVEL = "_instance"


def is_certificate_file(relative_path: str) -> bool:
    """A backup certificate or its key - never copied anywhere (*keep them in dbabrain and delete
    them on the server_id; copy the backups to the repository, never _cert*).

    The pair the SQL Server script exports (``_cert/<name>.cer`` + ``.pvk``) goes to dbabrain's
    vault with ``take-certificate``; a restore imports it from there. A copy that carried it - to a
    share, a restore target or the repository - would leave what decrypts the backups beside them."""
    return sqlserver_file_type(relative_path) == "CERT"

BACKUP_RUN_STATUSES = ("RUNNING", "DONE", "ERROR")
ENGINE_VERIFY_RESULTS = ("passed", "failed", "not_run")
#: ``size_failed``: hashed, but its size in bytes could not be read - every file records its
#: size, and a file that does not is not ``ok``.
BACKUP_FILE_VERDICTS = ("ok", "verify_failed", "hash_failed", "size_failed")
#: ``damaged``: the file is on its server and its bytes could not be read there - a bad block, a CRC error
#: (``file-checksum``'s ``unreadable``). Said once, CRITICAL, and never read again by a scrub; no restore and no
#: copy takes it (they take ``present`` files). Its reason and moment are ``damaged_why`` / ``damaged_at``. The
#: state a file its server cannot read is in - named once: the scrub writes it, the pages read it.
DAMAGED_STATE = "damaged"
BACKUP_FILE_STATES = ("present", "pruned", "missing", "mismatch", DAMAGED_STATE)
BASELINES = ("backup", "backfill")

CHECK_RESULTS = ("match", "mismatch", "missing")
CHECKED_BY = ("scrub", "restore", "copy_only", "vault", "av_scan", "backfill", "offload")
CHECK_LOCATIONS = ("source", "vault", "repository")

#: What a restore ENTRY may state as its ``action``.
RESTORE_ACTIONS = ("restore", "copy_only")
#: What a run row in ``restore_runs`` may be: an entry's action, or the repository copy a backup
#: entry makes of its own files (``offload``) - a copy no entry asks for by action, so it is
#: never an entry's word, and never a restore or a drill.
ACTION_OFFLOAD = "offload"
RUN_ACTIONS = (*RESTORE_ACTIONS, ACTION_OFFLOAD)
#: Where a backup file's repository copy stands (``backup_files.offload_state``; NULL = the entry
#: does not offload). ``pending`` - written, not yet copied; ``verified`` - copied off the host and
#: proven there by checksum and bytes (and scanned clean when the entry scans); ``failed`` - the
#: copy could not be proven, the source is kept and the next pass tries again; ``quarantined`` - the
#: copy was proven but a scan flagged it: never a restore's, never a reason to delete the source;
#: ``expired`` - the repository's retention removed the copy (it WAS verified; offload_expired_at).
OFFLOAD_STATES = ("pending", "verified", "failed", "quarantined", "expired")
RESTORE_PHASES = ("planning", "copying", "verified", "restoring", "verifying_db",
                  "copied", "done", "refused", "error")
#: One file of a restore or a copy-only run. `copying` while it is in flight; the three that end
#: with the copy proven are `match` (already on the target, not copied), `copied`, `recopied`.
#: ``interrupted`` (2.1.0): the file was in flight when its run's process ended - a container a
#: deploy replaced, a child killed - and the sweep that closed the run closed it too.
RUN_FILE_VERDICTS = ("copying", "match", "copied", "recopied", "source_mismatch", "source_missing",
                     "uncatalogued_refused", "copy_failed_after_retries", "interrupted")
PROVEN_VERDICTS = ("match", "copied", "recopied")
ATTEMPT_RESULTS = ("match", "mismatch", "copy_error")

#: NULL in the store means never scanned; these are the answers a scan can give.
AV_SCAN_STATUSES = ("clean", "infected", "error", "skipped")
AV_SCAN_COLUMNS = ("av_scan_status", "av_scanned_at", "av_scan_tool", "av_scan_tool_version",
                   "av_scan_signature_version", "av_scan_server_id", "av_scan_result_text")

# --------------------------------------------------------------------------- #
# The `integrity` object on a restore entry
# --------------------------------------------------------------------------- #
DEFAULT_COPY_MAX_RETRY = 3
#: Above this a broken link is retried for most of a night; ten copies of a 60 GB FULL that never
#: arrive intact is a fault to report, not to keep paying for.
MAX_COPY_MAX_RETRY = 10
DEFAULT_COPY_RETRY_INTERVAL_SECONDS = 30
UNCATALOGUED_CHOICES = ("compare_copy", "refuse")

#: How many of an entry's older files each backup run re-hashes (0.35.0).
#: Ransomware encrypts last week's backups, not tonight's: within days every
#: file on disk has been re-read. A backup entry's `scrub_files_per_run` changes it; 0 is off.
SCRUB_FILES_PER_RUN = 20


#: What ransomware leaves in a folder it encrypted (0.35.0): the C3RB3R wave's `read-me3.txt` and `*.L0CK3D`, and the generic notes and
#: extensions. No engine writes any of these, so one in a backup folder is an attack, not a backup.
RANSOM_MARKERS = ("read-me*.txt", "*.L0CK3D", "*README*", "*DECRYPT*", "*RESTORE_FILES*",
                  "*HOW_TO_RECOVER*", "*.locked", "*.encrypted", "*.crypt", "*.crypted")

#: A new file this many times bigger or smaller than its own history's median is reported
#: (BACKUP_SIZE_ANOMALY): encrypted data does not compress, so a FULL that suddenly triples is a sign,
#: and one that shrinks to a third is a backup that lost most of what it should hold. Each backup entry
#: states its own since 2.1 (``size_anomaly_factor``); this is the value ``upgrade-config`` writes.
SIZE_ANOMALY_FACTOR = 3.0
#: Fewer earlier files than this is no history to judge by (``size_history_min``, the same).
SIZE_HISTORY_MIN = 5
#: A file written this recently is left by ``catalog-backfill`` - a backup running now
#: (``backfill_settle_seconds``, the same).
BACKFILL_SETTLE_SECONDS = 600
#: How long apart the repository encryption's two listings of a partial ``.age`` are - a partial still
#: growing is an earlier pass still encrypting (``partial_settle_seconds``, the same).
PARTIAL_SETTLE_SECONDS = 15
#: The whole-command limit of one round of a script-driven restore's staging copy: a day
#: (``staging_copy_timeout_seconds``, the same).
STAGING_COPY_TIMEOUT_SECONDS = 24 * 3600
#: How long one hashing of files where they lie may take - a fresh FULL hashed at disk speed, the scrub, a
#: restore's staged files (``hash_timeout_seconds``: ``common.cli file-checksum``'s and
#: ``backup-database``'s own default until then).
HASH_TIMEOUT_SECONDS = 3600
#: How long one listing of a restore's staging folder may take before its prune (``staging_listing_timeout_seconds``:
#: ``common.cli list-files``' own default until then).
STAGING_LISTING_TIMEOUT_SECONDS = 600
#: How long one read or write of a restore's staging copy may stop moving before its file fails
#: (``staging_stall_seconds``: ``common.cli copy-files``' own ``STALL_SECONDS`` until then).
STAGING_STALL_SECONDS = 300
#: How long one listing of a server's metadata-bundle folder may take (``server_metadata.listing_timeout_seconds``,
#: a literal in ``instance_bundle_store`` until then).
BUNDLE_LISTING_TIMEOUT_SECONDS = 600
#: How long stopping one running backup may take - its process tree, then its sessions (``stop_timeout_seconds``:
#: ``common.cli backup-stop``'s own default until then).
STOP_TIMEOUT_SECONDS = 120
#: How long one listing of a backup directory may run (``list-backup-files`` through a shell), by engine:
#: what an entry that stated no ``listing_timeout_seconds`` ran on (it was the listing's
#: own default). SQL Server is listed through the instance and has no such limit.
LISTING_TIMEOUT_SECONDS = {"oracle": 600, "postgresql": 300}


def listed_through_a_shell(db_type: Any) -> str:
    """``oracle`` / ``postgresql`` for an engine whose backups are listed through a shell (and so state
    how long that may take), ``""`` for any other."""
    engine = str(db_type or "").strip().lower()
    engine = "postgresql" if engine == "postgres" else engine
    return engine if engine in LISTING_TIMEOUT_SECONDS else ""


def size_anomaly(size: int | None, history: list[int], *, factor: float, history_min: int) -> str:
    """Why ``size`` is far from ``history`` (the same database and type, newest first); empty when not.
    ``factor`` and ``history_min`` are the entry's own - no value of the code's decides."""
    sizes = sorted(int(s) for s in history if s)
    if size is None or len(sizes) < history_min:
        return ""
    median = sizes[len(sizes) // 2]
    if median and (size > factor * median or size * factor < median):
        return f"{size:,} bytes against a median of {median:,} over its last {len(sizes)} backups"
    return ""


def tuning_value(record: dict[str, Any] | None, name: str, *, ran_on: Any, low: float, high: float,
                 label: str, whole: bool = True) -> Any:
    """One tuning field of a backup / restore record, refused when malformed. Left out, the record
    loads on ``ran_on`` - what it had run on - and its run is refused by name (lib.restore.stated)."""
    value = (record or {}).get(name, ran_on)
    kinds = (int,) if whole else (int, float)
    if isinstance(value, bool) or not isinstance(value, kinds) or not low <= value <= high:
        kind = "a whole number" if whole else "a number"
        raise IntegrityConfigError(f"{label}: {name} must be {kind} from {low:g} to {high:g}; got {value!r}.")
    return value


def recovery_windows(entry: dict[str, Any] | None, *, label: str) -> dict[str, int | None]:
    """An entry's two windows for what its run left unproven (2.5.0): ``late_hash_window_seconds`` (a file its
    run could not hash, hashed by a later pass) and ``unrecorded_recover_window_seconds`` (a run the catalog could not
    be written for, recorded by a later backup). Each only as the entry states it - one it leaves out is None, and
    whoever needs it refuses by name (*no hard code*). The second below the first is refused: a run in between would be
    too old to hash and too old to record, and still neither."""
    held = {name: tuning_value(entry, name, ran_on=0, low=0, high=604800, label=label) if name in (entry or {}) else None
            for name in ("late_hash_window_seconds", "unrecorded_recover_window_seconds")}
    late, recover = held.values()
    if late is not None and recover is not None and recover < late:
        raise IntegrityConfigError(f"{label}: unrecorded_recover_window_seconds ({recover}) is below "
                                   f"late_hash_window_seconds ({late}).")
    return held


def scrub_files_per_run(entry: dict[str, Any] | None, *, label: str = "backup") -> int:
    """The entry's `scrub_files_per_run`, 0 to 1000; absent is :data:`SCRUB_FILES_PER_RUN`."""
    value = (entry or {}).get("scrub_files_per_run", SCRUB_FILES_PER_RUN)
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 1000:
        raise IntegrityConfigError(f"{label}: scrub_files_per_run must be a whole number 0 to 1000, "
                                   f"got {value!r} (0 switches the scrub off).")
    return value

INTEGRITY_FIELDS = ("algorithm", "copy_max_retry", "copy_retry_interval_seconds",
                    "verify_source_before_copy", "uncatalogued", "engine_verify_before_restore")


class IntegrityConfigError(errors.ConfigError):
    """A restore entry's ``integrity`` block is absent where it is needed, or says something invalid."""


@dataclass(frozen=True)
class RestoreIntegrity:
    """How a restore or a copy-only run proves each file before it is used."""

    algorithm: str = SHA256
    #: Copies after the first, when the copy's hash differs from the source's. 3 = up to 4 copies.
    copy_max_retry: int = DEFAULT_COPY_MAX_RETRY
    copy_retry_interval_seconds: int = DEFAULT_COPY_RETRY_INTERVAL_SECONDS
    #: Hash the source on its own server before the copy, and refuse a file that differs from what
    #: the backup recorded - a changed backup is an incident, not a transfer fault.
    verify_source_before_copy: bool = True
    #: A file the catalog has no row for: compare source and copy (`compare_copy`), or refuse it.
    uncatalogued: str = "compare_copy"
    #: The engine checks the staged copy too (VERIFYONLY, pg_verifybackup, RMAN VALIDATE).
    engine_verify_before_restore: bool = False

    def as_record(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in INTEGRITY_FIELDS}


def stated_restore_integrity() -> dict[str, Any]:
    """The block ``upgrade-config`` writes into an existing entry that states none: what the entry has
    always done, ``uncatalogued: compare_copy`` included - an upgrade states behaviour, never changes it."""
    return RestoreIntegrity().as_record()


def new_restore_integrity() -> dict[str, Any]:
    """The block ``restore-add`` writes into a NEW entry (0.35.0: *never drill an
    unverified file*): ``uncatalogued: refuse``. Every backup a new entry restores was written by a
    dbabrain job that catalogued it, or by an older one ``catalog-backfill`` can catalogue; a file
    neither recorded is not one to drill. New entries only - the entries already running keep
    ``compare_copy`` until their backups are backfilled and each is switched."""
    return RestoreIntegrity(uncatalogued="refuse").as_record()


def _bool(raw: dict[str, Any], name: str, default: bool, label: str) -> bool:
    value = raw.get(name, default)
    if not isinstance(value, bool):
        # Strictly a boolean: "yes" read as true is a check nobody stated.
        raise IntegrityConfigError(f"{label}: integrity.{name} must be true or false, got {value!r}.")
    return value


def _int(raw: dict[str, Any], name: str, default: int, label: str, *, low: int, high: int) -> int:
    value = raw.get(name, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise IntegrityConfigError(f"{label}: integrity.{name} must be a whole number, got {value!r}.")
    if not low <= value <= high:
        raise IntegrityConfigError(f"{label}: integrity.{name} must be {low} to {high}, got {value}.")
    return value


def parse_restore_integrity(entry: dict[str, Any] | None, *, label: str = "restore") -> RestoreIntegrity | None:
    """Read an entry's ``integrity`` block; ``None`` when the entry states none.

    ``None`` is not 3: the caller that copies refuses it (:func:`require_restore_integrity`). A
    block that is present is held field by field - an unknown key, a wrong type, a retry count
    outside 0..10 - because a misspelled ``copy_max_retries`` would otherwise leave the real field at
    whatever this module chose.
    """
    raw = (entry or {}).get("integrity")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise IntegrityConfigError(f"{label}: integrity must be an object, e.g. "
                                   f"{{\"copy_max_retry\": {DEFAULT_COPY_MAX_RETRY}}}.")
    unknown = sorted(name for name in raw if name not in INTEGRITY_FIELDS and not str(name).startswith("_"))
    if unknown:
        raise IntegrityConfigError(f"{label}: unknown integrity field(s) {', '.join(unknown)}; "
                                   f"it has {', '.join(INTEGRITY_FIELDS)}.")
    if "copy_max_retry" not in raw:
        raise IntegrityConfigError(
            f"{label}: integrity.copy_max_retry is required - how many times a copy whose checksum "
            f"differs from the source is copied again ({DEFAULT_COPY_MAX_RETRY} is the default "
            "upgrade-config and restore-add write).")
    algorithm = str(raw.get("algorithm") or SHA256).strip().lower()
    if algorithm not in ALGORITHMS:
        raise IntegrityConfigError(f"{label}: integrity.algorithm must be one of {', '.join(ALGORITHMS)}, "
                                   f"got {raw.get('algorithm')!r}.")
    uncatalogued = str(raw.get("uncatalogued") or "compare_copy").strip().lower()
    if uncatalogued not in UNCATALOGUED_CHOICES:
        raise IntegrityConfigError(f"{label}: integrity.uncatalogued must be one of "
                                   f"{', '.join(UNCATALOGUED_CHOICES)}, got {raw.get('uncatalogued')!r}.")
    engine_verify = _bool(raw, "engine_verify_before_restore", False, label)
    if engine_verify:
        # Accepted until now and read by nothing - an entry stating true promised a check no run
        # made. Refused until it is built; what a restore proves already is said with the refusal.
        raise IntegrityConfigError(
            f"{label}: integrity.engine_verify_before_restore true is not built - no restore runs an engine-level "
            "check of the staged files (VERIFYONLY, pg_verifybackup, RMAN VALIDATE). A restore already holds each "
            "staged file to the bytes and SHA-256 taken when it was backed up, restores WITH CHECKSUM and runs the "
            "consistency check after. State false.")
    return RestoreIntegrity(
        algorithm=algorithm,
        copy_max_retry=_int(raw, "copy_max_retry", DEFAULT_COPY_MAX_RETRY, label, low=0, high=MAX_COPY_MAX_RETRY),
        copy_retry_interval_seconds=_int(raw, "copy_retry_interval_seconds",
                                         DEFAULT_COPY_RETRY_INTERVAL_SECONDS, label, low=0, high=3600),
        verify_source_before_copy=_bool(raw, "verify_source_before_copy", True, label),
        uncatalogued=uncatalogued,
        engine_verify_before_restore=engine_verify,
    )


def require_restore_integrity(entry: dict[str, Any] | None, *, label: str = "restore") -> RestoreIntegrity:
    """The entry's ``integrity``, or a refusal naming the entry - for the code that copies (R50)."""
    parsed = parse_restore_integrity(entry, label=label)
    if parsed is None:
        raise IntegrityConfigError(
            f"{label} states no integrity block, so nothing says how often a copy that arrives "
            f"different is copied again. Run upgrade-config (it writes "
            f"{{\"copy_max_retry\": {DEFAULT_COPY_MAX_RETRY}, ...}} into every entry) or state it.")
    return parsed


#: What an entry does, written into every entry (0.34.0): ``restore`` - copy, gate, RESTORE,
#: verify, cleanup - or ``copy_only`` - copy from ``server_id`` to the target, gate, and stop.
ACTION_RESTORE, ACTION_COPY_ONLY = RESTORE_ACTIONS
#: The value ``upgrade-config`` writes into an entry that states none: what every entry did before.
STATED_ACTION = ACTION_RESTORE


def parse_restore_action(entry: dict[str, Any] | None, *, label: str = "restore") -> str | None:
    """An entry's ``action``; ``None`` when it states none - the scheduler refuses that
    (:func:`require_restore_action`), never reading it as a restore."""
    raw = (entry or {}).get("action")
    if raw is None:
        return None
    value = str(raw).strip().lower() if isinstance(raw, str) else raw
    if value not in RESTORE_ACTIONS:
        raise IntegrityConfigError(f"{label}: action must be one of {', '.join(RESTORE_ACTIONS)}, got {raw!r}.")
    return value


def require_restore_action(action: str | None, *, label: str = "restore") -> str:
    """The action an entry stated, or a refusal naming the entry (R50)."""
    if action is None:
        raise IntegrityConfigError(
            f"{label} states no action, so nothing says whether it restores or only copies. Run "
            f"upgrade-config (it writes \"action\": \"{STATED_ACTION}\" into every entry) or state it.")
    return action


def stated_overwrite(value: Any) -> bool | None:
    """An entry's ``overwrite_existing`` as it stated it: ``True`` / ``False``, or ``None`` when it states
    none - or something that is not one of the two, which says nothing either (0.39.0)."""
    return value if isinstance(value, bool) else None


def require_overwrite_stated(value: bool | None, *, label: str = "restore") -> bool:
    """Whether a restore may replace a database that exists on its target - as the entry STATED it.

    The rule: *overwriting a DB must be a required field in the config, set explicitly, off by default
    (no overwriting).* Until 0.39.0 an entry that said nothing was read as false, and PostgreSQL and
    Oracle never read the field at all. Refused inside the entry's own run, as an unstated ``action`` is
    (R50), so one entry cannot stop the others loading.
    """
    if value is None:
        raise IntegrityConfigError(
            f"{label} states no overwrite_existing (true or false), so nothing says whether this restore may "
            "replace a database that exists on its target. State it - false: never over an existing database; "
            "true: replace it. upgrade-config writes false into every entry that states none.")
    return bool(value)


def state_restore_integrity(document: dict[str, Any]) -> list[dict[str, str]]:
    """Write the stated block, and the stated ``action``, into every restore entry of a
    ``restore_config.json`` that has none.

    ``upgrade-config``'s ``stated-integrity`` step. An entry that states either keeps it, every
    field as it is - the step adds, it never overrides. Returns one change per field written.
    """
    changes: list[dict[str, str]] = []
    section = document.get("backup_restore") if isinstance(document, dict) else None
    restores = section.get("restores") if isinstance(section, dict) else None
    for index, entry in enumerate(restores if isinstance(restores, list) else []):
        if not isinstance(entry, dict):
            continue
        label = str(entry.get("restore_id") or f"restores[{index}]")
        if "action" not in entry:
            entry["action"] = STATED_ACTION
            changes.append({"where": f"backup_restore.restores[{label}]", "field": "action",
                            "value": f"{STATED_ACTION}, stated - what the entry has always done"})
        if not isinstance(entry.get("overwrite_existing"), bool):
            # Off, never the old reading of a missing field: replacing what exists is stated, not
            # inherited. A non-boolean value is the operator's to read.
            if "overwrite_existing" not in entry:
                entry["overwrite_existing"] = False
                changes.append({"where": f"backup_restore.restores[{label}]", "field": "overwrite_existing",
                                "value": "false, stated - never over a database that exists on the target"})
        if "integrity" in entry:
            continue
        entry["integrity"] = stated_restore_integrity()
        changes.append({"where": f"backup_restore.restores[{label}]", "field": "integrity",
                        "value": f"copy_max_retry {DEFAULT_COPY_MAX_RETRY} and the other defaults, stated"})
    return changes


# --------------------------------------------------------------------------- #
# The receipt a backup script prints for each file it wrote (0.34.0)
# --------------------------------------------------------------------------- #
#: One compact JSON line per file since 2.2 (dbabrain.lib.script_receipt), the declared
#: ``output_receipt_backup_file`` under ``{"backup_file": ...}``: ``db``, ``type``, ``size``, ``sha256``,
#: ``verify`` (passed | failed | not_run) and ``note`` (why), ``encrypted`` (true | false; null unknown),
#: ``start`` (UTC ``YYYY-MM-DDTHH:MM:SSZ``, when that file's backup began - the run's start is the first
#: database's), ``chain`` (``output_receipt_chain``: its place in the engine's log sequence) or a PostgreSQL
#: base backup's ``wal_ranges`` / ``parent_wal_ranges``, ``path`` where the engine wrote it (inside
#: ``container`` when there is one) and ``host_path`` the same file on the server itself, through the
#: container's mount - empty for a file in no mount. It was ``FILE<TAB>key=value`` text until 2.2.
_UTC_STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

#: What level a file's type belongs to - a run's level is its files'. An Oracle export's dump
#: is a type of its own and a whole backup: it restores alone, so its level is full.
LEVEL_OF_FILE_TYPE = {
    "FULL": "full", "FULL_BASE": "full", "RMAN_L0": "full", "EXP_DUMP": "full", "EXPDP_DUMP": "full",
    "DIFF": "diff", "INCR_BASE": "diff", "RMAN_L1": "diff",
    "LOG": "log", "WAL": "log", "ARCHIVELOG": "log",
}

#: The file types each shipped backup script writes, by its name without the extension - SQL Server's by the level
#: its job asks for (``SQLSERVER_FILE_TYPES``). What a dead run's files are adopted by (2.2), and what
#: ``upgrade-config`` reads a job's level from where its job names none (2.5.0): a script that writes
#: only one level's files takes that level.
SQLSERVER_FILE_TYPES = {"full": frozenset({"FULL", "CERT"}), "diff": frozenset({"DIFF"}), "log": frozenset({"LOG"})}
SQLSERVER_SCRIPT = "mssql_backup_database"
SCRIPT_FILE_TYPES = {
    "pg_basebackup_database": frozenset({"FULL_BASE", "INCR_BASE"}),
    "pg_archive_wal": frozenset({"WAL"}),
    "oracle_rman_database": frozenset({"RMAN_L0", "RMAN_L1", "ARCHIVELOG", "CONTROLFILE", "SPFILE"}),
    "oracle_rman_archivelog": frozenset({"ARCHIVELOG", "CONTROLFILE"}),
}


def script_stem(script: Any) -> str:
    """A job's script by its name without folder or extension: ``pg_archive_wal``."""
    return str(script or "").replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]

#: The files a point-in-time chain is walked through, one after the other: one lost breaks the chain from its own
#: start to the next full or differential of its database - SQL Server's log, PostgreSQL's WAL, an Oracle
#: archivelog.
CHAIN_LOG_TYPES = ("LOG", "WAL", "ARCHIVELOG")
#: What a broken chain starts again from: a full or a differential of the same database. An Oracle export's dump is
#: a whole backup of its own and no base of the RMAN chain.
CHAIN_BASE_TYPES = tuple(file_type for file_type, level in LEVEL_OF_FILE_TYPE.items()
                         if level in ("full", "diff") and file_type not in ("EXP_DUMP", "EXPDP_DUMP"))


def _utc_said(value: Any) -> str | None:
    """A stored moment as ``YYYY-MM-DDTHH:MM:SSZ`` - text on SQLite, a datetime on the typed store - or None."""
    moment = coerce.as_utc_datetime(value.isoformat() if hasattr(value, "isoformat") else value)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ") if moment is not None else None


#: The engine whose log each chain file type is - the rule its numbers are read by.
_ENGINE_OF_LOG = {"LOG": "sqlserver", "WAL": "postgresql", "ARCHIVELOG": "oracle"}


def _held_sound(row: dict[str, Any]) -> bool:
    """A catalogued file a restore can use: its verdict ok, on its server or proven on the repository."""
    return (str(row.get("verdict") or "").lower() == "ok"
            and (str(row.get("state") or "").lower() == "present"
                 or str(row.get("offload_state") or "").lower() == "verified"))


def _began(row: dict[str, Any]) -> str | None:
    return _utc_said(row.get("backup_started_at") or row.get("run_started_at") or row.get("backup_ended_at"))


def _ended(row: dict[str, Any]) -> str | None:
    return _utc_said(row.get("backup_ended_at") or row.get("created_at"))


def _chain_loss(lost: dict[str, Any], rows: Any) -> tuple[dict[str, Any] | None, str]:
    """``(the gap, why the chain is whole without the file)`` - at most one of the two, neither for a file that is no
    log or whose repository copy is proven. :func:`chain_gap` and :func:`chain_whole_said` are its two halves."""
    file_type = str(lost.get("file_type") or "").upper()
    if file_type not in CHAIN_LOG_TYPES or str(lost.get("offload_state") or "").lower() == "verified":
        return None, ""
    engine = _ENGINE_OF_LOG[file_type]
    word = chain_coordinates.WORD[engine]
    database, name = str(lost.get("database_name") or ""), str(lost.get("file_name") or "")
    own = _utc_said(lost.get("backup_started_at") or lost.get("run_started_at") or lost.get("backup_ended_at")
                    or lost.get("created_at"))
    gap = {"database_name": database, "file": name, "file_type": file_type, "placed": True, "lost_from": own,
           "next_base": None, "next_base_started_at": None}
    at = chain_coordinates.of(lost)
    if not chain_coordinates.placed_log(engine, at):
        return {**gap, "placed": False}, ""
    if engine == "sqlserver" and at.first == at.last:
        return None, (f"it held no change of {database or 'its database'} (its first and last {word} are both "
                      f"{at.first}): the {file_type} chain is whole without it")
    sound = [(row, chain_coordinates.of(row)) for row in rows or ()
             if str(row.get("database_name") or "") == database and str(row.get("file_name") or "") != name
             and _held_sound(row)]
    sound = [(row, c) for row, c in sound if chain_coordinates.same_line(at, c)]
    thread = chain_coordinates.thread_of(engine, at)
    logs = [(row, c) for row, c in sound if str(row.get("file_type") or "").upper() == file_type
            and chain_coordinates.placed_log(engine, c) and chain_coordinates.thread_of(engine, c) == thread]
    if engine == "oracle":
        # By sequence: every sequence it held is in another sound set of its thread.
        held = {n for _row, c in logs for n in range(c.seq_first, c.seq_last + 1)}
        whole = all(n in held for n in range(at.seq_first, at.seq_last + 1))
    else:
        walked, _stopped, _why = chain_coordinates.walk_one(engine, at.first, at, [(row, c, True) for row, c in logs])
        whole = bool(walked) and chain_coordinates.of(walked[-1]).last >= at.last
    if whole:
        return None, (f"every change it held is in other {file_type} backups: the {file_type} chain of "
                      f"{database or 'its database'} is whole without it")
    bases = [(chain_coordinates.roll_from(engine, c), row) for row, c in sound
             if str(row.get("file_type") or "").upper() in CHAIN_BASE_TYPES]
    bases = [(point, row) for point, row in bases if point is not None]
    # The last moment a restore still reaches without it: the end of the log that ends where it begins, else of a base
    # taken inside its range. The numbers choose the file; its time is only what is said of it.
    before = ([_ended(row) for row, c in logs if (c.seq_last == at.seq_first - 1 if engine == "oracle"
                                                  else c.last == at.first)]
              or [_ended(row) for point, row in bases if at.first <= point < at.last])
    gap["lost_from"] = max((moment for moment in before if moment), default=own)
    # And the first base whose own roll-forward starts at or past its end: nothing of it is needed from there on.
    after = sorted(((point, _began(row) or "", str(row.get("file_name") or "")) for point, row in bases
                    if point >= at.last))
    if after:
        gap["next_base"], gap["next_base_started_at"] = after[0][2], after[0][1] or None
    return gap, ""


def chain_gap(lost: dict[str, Any], rows: Any) -> dict[str, Any] | None:
    """What losing ``lost`` - a catalog row - costs its point-in-time chain, or None when it costs none.

    The rule: *a damaged stored file is a broken backup chain*. A log, a WAL segment or an archivelog is walked one
    after the other: with one lost, no moment past the file it follows is reached until a full or a differential of the
    same database that needs nothing of it. None for a full or a differential (a later log still rolls from the one
    before it), and for a file whose repository copy is proven (``offload_state`` verified) - that copy carries the
    chain.

    **Read by the engine's numbers only** (the rule of 2.5: *never by the time*). It was the first full
    or differential that began after the file, so the file it was made for was said to break eight hours of a
    database that wrote nothing in them: a SQL Server log whose first and last LSN are the same holds no change, and
    the next log begins at the same LSN - the restore page drew that chain whole, rightly, while the alert said BROKEN.
    None too, then, for a SQL Server log that holds nothing, and for one whose whole range other sound logs carry
    (:func:`chain_whole_said` says which). The next base is the sound one (``verdict`` ok, on its server or proven on
    the repository) whose roll-forward point is at or past the file's end.

    ``rows``: the catalog's files of the same server (``position_rows``, each with its run's ``run_started_at``).
    Answers ``output_chain_gap``: ``lost_from`` the end of the log it follows (of the base taken inside its range, its
    own start when the catalog holds neither); ``next_base`` / ``next_base_started_at`` null when none has been taken
    since; ``placed`` false for a file the catalog holds no numbers of - what it breaks is not known, never guessed
    from its time."""
    return _chain_loss(lost, rows)[0]


def chain_whole_said(lost: dict[str, Any], rows: Any) -> str:
    """Why a lost log breaks nothing, in one sentence; "" when it breaks its chain, is no log, or its
    repository copy carries it."""
    return _chain_loss(lost, rows)[1]


def chain_gap_said(gap: dict[str, Any]) -> str:
    """One sentence for a chain gap (:func:`chain_gap`): where it breaks, what it loses, and what mends it."""
    database = gap["database_name"] or "its database"
    if not gap["placed"]:
        word = chain_coordinates.WORD[_ENGINE_OF_LOG[gap["file_type"]]]
        return (f"{gap['file']} has no {word} in the catalog: what its loss breaks of the {gap['file_type']} chain of "
                f"{database} is not known until catalog-chain-coordinates reads it from the source")
    head = (f"the {gap['file_type']} chain of {database} is BROKEN at {gap['file']}: "
            f"no point in time from {gap.get('lost_from') or 'its start'}")
    if gap.get("next_base"):
        return (f"{head} to {gap['next_base_started_at']} can be restored - {gap['next_base']}, the next full or "
                "differential, starts it again")
    return f"{head} on can be restored, and it stays broken until a full or differential of {database} is taken"


def parse_file_lines(text: str) -> list[dict[str, Any]]:
    """Every file a backup script's receipt names, as the catalog's own words.

    Read from its ``{"backup_file": ...}`` lines (:func:`dbabrain.lib.script_receipt.read`). A line that breaks
    its declaration is still read here - the file is on disk and the catalog records it - and the caller fails
    the run on the same line (``script_receipt.read`` names it). A hash that is not 64 hex characters keeps
    ``sha256: None``: the catalog records that as ``hash_failed`` rather than dropping the file - a backup
    nobody can verify is a finding, not a gap.
    """
    from dbabrain.lib import script_receipt

    files: list[dict[str, Any]] = []
    for item in script_receipt.read(text, where="backup receipt")["backup_files"]:
        path = str(item.get("path") or "")
        if not path:
            continue
        sha = str(item.get("sha256") or "").strip().lower()
        valid = len(sha) == CHECKSUM_LENGTH[SHA256] and all(c in "0123456789abcdef" for c in sha)
        size = item.get("size")
        size = size if isinstance(size, int) and not isinstance(size, bool) and size >= 0 else None
        verify = str(item.get("verify") or "not_run").strip().lower()
        note = str(item.get("note") or "")
        short = "" if verify == "failed" else wal_not_whole(path, size, str(item.get("type") or ""))
        if short:
            verify, note = "failed", short
        encrypted = item.get("encrypted")
        started = str(item.get("start") or "").strip()
        file_type = str(item.get("type") or "").strip().upper()
        files.append({
            "path": path,
            "file_name": catalog_name(path),
            "file_folder": path.replace("\\", "/").rstrip("/").rsplit("/", 1)[0] if "/" in path.replace("\\", "/") else "",
            "database_name": str(item.get("db") or ""),
            # No container: the path the engine wrote IS the server's own.
            "host_path": str(item["host_path"] if item.get("host_path") is not None and "host_path" in item else path),
            "container_name": str(item.get("container") or ""),
            "file_type": file_type,
            "size_bytes": size,
            "sha256": sha if valid else None,
            # A verify the script named in a word this reader does not know is a verify that did not pass
            # (2.2): read as not_run, the file was graded ok.
            "engine_verify": verify if verify in ENGINE_VERIFY_RESULTS else "failed",
            "engine_verify_text": (note if verify in ENGINE_VERIFY_RESULTS else
                                   f"the script said verify={verify}, which is none of "
                                   f"{', '.join(ENGINE_VERIFY_RESULTS)}. {item.get('note') or ''}".strip()),
            # A boolean, as the catalog's column is (it was 1 / 0); null is unknown, never false.
            "encrypted": encrypted if isinstance(encrypted, bool) else None,
            # Anything but a UTC stamp is unknown, never a guess: the catalog falls back to the run's.
            "backup_started_at": started if _UTC_STAMP.match(started) else None,
            # When it was last written: of an archived WAL segment, when the server archived it. The run that lists it may come
            # long after - a host that hung took the last hour of a chain for the hour it was up again.
            "mtime_utc": str(item.get("written") or "") if _UTC_STAMP.match(str(item.get("written") or "")) else None,
            # Where the file sits in its engine's log sequence (2.1.0): absent when unknown.
            **chain_coordinates.from_receipt(item, file_type=file_type, file_name=path, size_bytes=size),
        })
    return files


#: The file a type's stored checksum was taken of, when it is not the catalogued path itself: a
#: PostgreSQL base backup catalogued before 0.40.0 is a directory, and its checksum is its manifest's.
HASHED_MEMBER = {"FULL_BASE": "backup_manifest", "INCR_BASE": "backup_manifest"}

#: A PostgreSQL base backup's directory, as pg_basebackup_database.sh names it: its UTC start and its level.
_BASE_DIRECTORY = re.compile(r"^\d{8}T\d{6}Z_(FULL|INCR)$", re.IGNORECASE)


def catalog_name(path: str) -> str:
    """The name a backup file is catalogued under - what makes it the one file of that name on its server.

    A backup's own file name carries its database and its UTC stamp. A PostgreSQL base backup's files do
    not: every one holds a ``base.tar.zst`` and a ``backup_manifest``. Since 0.40.0 (*the catalog
    records every file*, *3NF*) each is its own row, named from its backup's directory on -
    ``20261116T093216Z_FULL/base.tar.zst`` - so a name is still one file.
    """
    parts = [part for part in str(path or "").replace("\\", "/").rstrip("/").split("/") if part]
    for index in range(len(parts) - 2, -1, -1):
        if _BASE_DIRECTORY.match(parts[index]):
            return "/".join(parts[index:])
    return parts[-1] if parts else ""


def is_base_directory(file_type: Any, file_name: Any) -> bool:
    """A PostgreSQL base backup catalogued as ONE row for its whole directory - the shape before 0.40.0.
    Such rows stay readable until their retention removes them; a backup since is a row per file."""
    return str(file_type or "").upper() in HASHED_MEMBER and bool(_BASE_DIRECTORY.match(str(file_name or "").strip()))


def directory_member(file_type: Any, file_name: Any) -> str | None:
    """``backup_manifest`` for a base backup catalogued as its directory (before 0.40.0) - the file its
    checksum was taken of - else ``None``: every other row is one file."""
    return HASHED_MEMBER.get(str(file_type or "").upper()) if is_base_directory(file_type, file_name) else None


def hashed_path(file_type: str, path: str) -> str:
    """The path whose sha256 is the catalogued checksum of a file of ``file_type`` at ``path``: the
    manifest of a base backup directory (the shape before 0.40.0), else the file itself."""
    member = HASHED_MEMBER.get(str(file_type or "").upper())
    if not member or not path:
        return path
    last = str(path).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    if not _BASE_DIRECTORY.match(last):
        return path
    sep = "\\" if "\\" in path and "/" not in path else "/"
    return path.rstrip("/\\") + sep + member


def sqlserver_file_type(relative_path: str) -> str:
    """The ``file_type`` of a SQL Server backup file from its place in the layout every backup script
    writes - ``<DB>/FULL|DIFF|LOG/<file>`` and ``_cert/<name>.cer|.pvk``. A ``.trn`` is a log whatever
    folder it sits in."""
    parts = [part.upper() for part in str(relative_path).replace("\\", "/").split("/") if part]
    name = parts[-1] if parts else ""
    if name.endswith((".CER", ".PVK")) or "_CERT" in parts:
        return "CERT"
    if name.endswith(".TRN") or "LOG" in parts[:-1]:
        return "LOG"
    if "DIFF" in parts[:-1]:
        return "DIFF"
    return "FULL"


def script_file_type(db_type: str, relative: str) -> str:
    """A backup file's ``file_type`` from its place in the layout the engine scripts write: ``base/`` and
    ``wal/`` for PostgreSQL, RMAN's piece names for Oracle, SQL Server's ``<DB>/FULL|DIFF|LOG``.

    A best reading where the receipt is not there - a staged copy, a backup taken before the catalog
    (``catalog-backfill``). The catalog's own type wins whenever the backup recorded the file. One
    Oracle case it cannot see: the level 0/1 run's controlfile piece is written under the level's
    FORMAT, so its name reads as that level.
    """
    path = str(relative or "").replace("\\", "/")
    name = path.rstrip("/").rsplit("/", 1)[-1].upper()
    engine = str(db_type or "").lower()
    if engine == "postgresql":
        if path.startswith("wal/") or "/wal/" in path:
            return "WAL"
        if name == "BACKUP_MANIFEST":
            return "MANIFEST"
        return "INCR_BASE" if "_INCR" in path.upper() else "FULL_BASE"
    if engine == "oracle":
        if name.startswith("C-") or name.startswith("AUTOBACKUP_"):
            return "CONTROLFILE"      # RMAN's autobackup: c-<dbid>-<yyyymmdd>-<nn>, autobackup_%F
        for marker, kind in (("CONTROLFILE", "CONTROLFILE"), ("CTL_", "CONTROLFILE"), ("SPFILE", "SPFILE"),
                             ("ARCH", "ARCHIVELOG"), ("L1", "RMAN_L1"), ("INCR", "RMAN_L1")):
            if marker in name:
                return kind
        return "RMAN_L0"
    return sqlserver_file_type(path)


#: The inventory's `environment` values that mean a production instance. A restore target
#: with no `environment` at all is refused too - see :func:`production_target_refusal`.
PRODUCTION_ENVIRONMENTS = ("prod", "production")


def production_target_refusal(environment: str | None, *, allowed: bool, restore_id: str, target: str) -> str:
    """Why a restore into ``target`` is refused, or ``""`` (0.35.0).

    A restore REPLACEs what it lands on, and an entry mis-edited to name a production instance as its
    target would overwrite it at the next scheduled drill. R47's spirit: the target is named *and*
    allowed - a production target needs the entry's own ``allow_production_target: true``.

    ``environment`` is the target's inventory ``environment``: ``None`` when the inventory has no
    record of the target, ``""`` when its record states none. Both are refused (0.39.0):
    until then an unmarked target passed as if it were known not to be production, so the guard held
    only where somebody had remembered the label - and ``instance-add`` wrote records without one.
    Unknown is not "not production"; nobody but the machine's owner knows which it is, so the refusal
    asks for the label rather than guessing one. ``allow_production_target: true`` still lets any
    target through, as it always has.
    """
    stated = str(environment or "").strip()
    if allowed or (stated and stated.lower() not in PRODUCTION_ENVIRONMENTS):
        return ""
    if stated:
        return (f"{restore_id}: the target {target} is a production instance (environment "
                f"{environment!r} in db_instances.json). Refused: a restore overwrites what it lands on. "
                "If this target is meant, the entry says \"allow_production_target\": true.")
    if not str(target or "").strip():
        unknown = "names no target, so nothing says whether what it lands on is a production instance"
        to_do = ("Name the target with target_server_id - a server_id of db_instances.json whose record "
                 "states its environment")
    elif environment is None:
        unknown = (f"the target {target} is not in db_instances.json, so nothing says whether it is a "
                   "production instance")
        to_do = (f"Register {target} in db_instances.json with its environment (instance-add requires "
                 "site and environment)")
    else:
        unknown = (f"the target {target} has no environment in db_instances.json, so nothing says whether "
                   "it is a production instance")
        to_do = (f"State \"environment\" on {target}'s record in db_instances.json (prod, uat, test, dev or "
                 "the estate's own label)")
    return (f"{restore_id}: {unknown}. Refused: a restore overwrites what it lands on, and an unknown "
            f"target is not a non-production one. {to_do}; an entry meant to restore onto production "
            "says \"allow_production_target\": true.")


def sqlserver_chain_break(full: dict[str, Any], diff: dict[str, Any] | None,
                          logs: list[dict[str, Any]]) -> str:
    """The first break in a SQL Server restore chain, in words naming the piece; ``""`` when it holds
    (0.35.0: *chain completeness*).

    Read from ``RESTORE HEADERONLY``'s LSNs, which the listing already takes:

    * a DIFF belongs to the FULL whose ``CheckpointLSN`` is its ``DifferentialBaseLSN`` - a DIFF taken
      after another FULL restores onto nothing;
    * the first log that ends after the FULL / DIFF must start at or before where it ends;
    * each log starts exactly where the one before it ended - a missing ``.trn`` is a gap.

    A log that ends before the FULL / DIFF is not a break (SQL Server would only call it too early).
    An LSN the header did not give (0) is not judged: a check that guesses is worse than none.
    """
    def lsn(item: dict[str, Any] | None, key: str) -> int:
        try:
            return int((item or {}).get(key) or 0)
        except (TypeError, ValueError):
            return 0

    def name(item: dict[str, Any]) -> str:
        return str(item.get("path") or "").replace("\\", "/").rsplit("/", 1)[-1]

    if diff:
        base, checkpoint = lsn(diff, "differential_base_lsn"), lsn(full, "checkpoint_lsn")
        if base and checkpoint and base != checkpoint:
            return (f"the DIFF {name(diff)} is based on another FULL (its base LSN {base}, the FULL "
                    f"{name(full)} has checkpoint LSN {checkpoint})")
    anchor = diff or full
    previous_end = lsn(anchor, "last_lsn")
    started = False
    for item in logs:
        first, last = lsn(item, "first_lsn"), lsn(item, "last_lsn")
        if not first or not last or not previous_end:
            return ""
        if not started:
            if last <= previous_end:
                continue
            if first > previous_end:
                return (f"the logs start at LSN {first} ({name(item)}) after the "
                        f"{'DIFF' if diff else 'FULL'} {name(anchor)} ends at LSN {previous_end} - a log "
                        "backup between them is missing")
            started = True
        elif first != previous_end:
            return (f"a log backup is missing before {name(item)}: it starts at LSN {first}, the one "
                    f"before it ended at LSN {previous_end}")
        previous_end = last
    return ""


def postgresql_start_wal_from_manifest(wal_ranges: str, *, segment_bytes: int) -> str:
    """The WAL segment a base backup starts from, read off its ``backup_manifest`` (0.37.0).

    A TAR backup's ``backup_label`` is inside ``base.tar``; its manifest beside it carries
    ``"WAL-Ranges": [{"Timeline": 1, "Start-LSN": "0/2000028", "End-LSN": ...}]``. The segment is
    ``TTTTTTTT`` + the LSN's high word + its low word divided by the segment size, each eight
    hexadecimal digits - the name PostgreSQL itself gives it. The earliest range's start when there
    are several (a timeline switch during the backup). ``""`` when nothing can be read.

    ``segment_bytes`` is the cluster's own ``wal_segment_size`` - the size of the segments the backup
    carries. It was 16 MiB of this module's own, which named the wrong segment on a cluster initdb
    gave another size; no size, no name."""
    import json as _json

    text = str(wal_ranges or "").strip()
    if not text or not isinstance(segment_bytes, int) or segment_bytes <= 0:
        return ""
    if text.startswith('"WAL-Ranges"'):
        text = "{" + text + "}"
    try:
        data = _json.loads(text)
    except ValueError:
        return ""
    ranges = data.get("WAL-Ranges") if isinstance(data, dict) else data
    names = []
    for item in ranges if isinstance(ranges, list) else []:
        try:
            timeline = int(item["Timeline"])
            high, low = str(item["Start-LSN"]).split("/")
            names.append(f"{timeline:08X}{int(high, 16):08X}{int(low, 16) // int(segment_bytes):08X}")
        except (KeyError, TypeError, ValueError):
            continue
    return min(names) if names else ""


def postgresql_wal_break(start_wal: str, segments: list[str], *, to_latest: bool = True) -> str:
    """The first hole in the WAL a PostgreSQL restore replays from its base backup's start segment;
    ``""`` when it holds or cannot be judged (0.35.0).

    A recovery to *latest* replays segment after segment and stops at the first one missing - and then
    opens, as if that were the end: the drill reports done and has restored an older state. So:

    * the start segment (``backup_label``'s START WAL, or the manifest's for a tar backup) must be archived;
    * with ``to_latest``, every segment from it to the newest archived one, without a hole. A
      point-in-time restore is only held to the start: a hole after its target does not matter, and
      which segment holds the target cannot be read from a name.

    Not judged (``""``): no start or no segments given, another timeline after the start (a
    promotion - its history decides), or a segment number past 0xFF (a segment size other than
    16 MB, where the numbering differs).
    """
    start = str(start_wal or "").strip().upper()
    names = sorted({str(name).strip().upper() for name in segments or [] if WAL_SEGMENT_NAME.match(str(name).strip().upper())})
    if not WAL_SEGMENT_NAME.match(start) or not names:
        return ""
    timeline = start[:8]
    after = [name for name in names if name >= start]
    if any(name[:8] != timeline for name in after):
        return ""
    if start not in after:
        return f"the WAL segment the base backup starts from, {start}, is not archived"
    if not to_latest:
        return ""

    def number(name: str) -> int | None:
        log, seg = int(name[8:16], 16), int(name[16:24], 16)
        return None if seg > 0xFF else log * 0x100 + seg

    previous = number(start)
    for name in after[1:]:
        current = number(name)
        if previous is None or current is None:
            return ""
        if current != previous + 1:
            missing = previous + 1
            return (f"WAL segment {timeline}{missing // 0x100:08X}{missing % 0x100:08X} is missing - "
                    f"recovery would stop before {name} and open on an older state")
        previous = current
    return ""


#: A PostgreSQL WAL segment's name: 24 hex digits (timeline, log, segment). ``.partial`` and
#: ``.history`` files are not segments a restore replays.
WAL_SEGMENT_NAME = re.compile(r"^[0-9A-F]{24}$")
#: The backup-history file a base backup leaves in the archive (``<segment>.<offset>.backup``) - not a
#: segment a restore replays, but a file it copies, so the WAL job records it. Matched upper-cased.
WAL_HISTORY_NAME = re.compile(r"^[0-9A-F]{24}\.[0-9A-F]{8}\.BACKUP$")


def wal_not_whole(file_name: Any, size_bytes: Any, file_type: Any = "WAL") -> str:
    """Why an archived WAL file cannot be a whole segment, or "": a segment's name with a size no cluster gives its segments -
    empty, or cut off. Every segment is written whole, so what is missing is lost. The script that lists them holds each to its
    own cluster's size as well; this is what every other way into the catalog is held to. Not judged: a ``.history``, a
    ``.backup`` or a ``.partial`` file, small by right, and a size nobody could read."""
    name = str(file_name or "").replace("\\", "/").rsplit("/", 1)[-1].upper()
    if str(file_type or "").upper() != "WAL" or not WAL_SEGMENT_NAME.match(name) or size_bytes is None:
        return ""
    if chain_coordinates.postgresql_wal(name, size_bytes) or int(name[:8], 16) == 0:
        return ""
    return (f"{size_bytes} bytes: a whole WAL segment of that name is not that size, so what it held is lost, and no restore goes past it until the "
            "next base backup")


def file_verdict(item: dict[str, Any]) -> str:
    """``ok`` | ``hash_failed`` | ``size_failed`` | ``verify_failed`` for one parsed ``FILE`` line."""
    if not item.get("sha256"):
        return "hash_failed"
    if item.get("size_bytes") is None:
        return "size_failed"
    if item.get("engine_verify") == "failed":
        return "verify_failed"
    return "ok"


def check_list(column: str, values: tuple[str, ...]) -> str:
    """``column IN ('a', 'b')`` for a ``CHECK`` - the store's constraints are built from the lists above."""
    quoted = ", ".join("'" + value.replace("'", "''") + "'" for value in values)
    return f"{column} IN ({quoted})"
