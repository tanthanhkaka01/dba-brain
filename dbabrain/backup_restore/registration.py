r"""Registering one backup entry or one restore entry, as a single operation.

Asked for in the same words that produced ``instance-add``:

    *"there has to be a CLI that adds a backup and a restore, like the one that adds an instance"* (translated) — 2026-09-13

Registering a backup was a hand-edit of ``data/restore_config.json``: a nested object, an array of
jobs inside it, a ``time_window`` and a ``cleanup_retention`` per job, and one field —
``env_secrets`` — that could only be filled by writing a password into ``secrets/secret_text.json``
in the clear and running ``encrypt-secret``. That last step is the one deleting the file afterwards
does not undo, and it is why this is a command rather than a longer section in the guide.

**It lives here rather than in ``common`` because this app owns the file.** ``docs/08`` says so, and
the layering makes it the only workable home anyway: validating an entry means loading it with
:func:`load_backup_jobs` / :func:`load_restore_configs`, and ``common`` may not import an app
(``tests/tree/test_import_boundaries.py``). ``instance-add`` is in ``common`` for the mirror-image
reason — ``db_instances.json`` is ``common``'s to read.

**What is written is validated by this app's own loader, not by a schema kept here.** Those two
functions already refuse every malformed shape and already name the missing field. A second,
parallel set of rules in this module would be a set of rules that drifts, so the candidate document
is written to a temporary file, loaded through the real loader, and committed only if it loads. A
refusal here is therefore the exact sentence the scheduled app would have failed with at 01:00 —
and ``'prod_backup_share'`` as an entire error message cannot come back.

**``cleanup_retention`` stays mandatory**, in seconds, on every backup job and every restore entry.
It was made so on 2026-09-11 because six of fourteen restore entries silently carried none and ran
on whatever that release's default happened to be. An absent field reads exactly like a considered
one, so nothing here supplies it.
"""

from __future__ import annotations

from dbabrain.lib import errors
import json
from pathlib import Path
from typing import Any

from dbabrain.lib import field_names
from dbabrain.lib import integrity as restore_integrity
from dbabrain.lib import offload as offload_rules
from dbabrain.lib.restore import landing as restore_landing
from dbabrain.lib.restore import stated as restore_stated
from dbabrain.lib import backup_scope
from dbabrain.lib import cleanup_retention
from dbabrain.lib import data_sources
from dbabrain.lib import secret_text
from dbabrain.lib.json_io import atomic_write_text

#: The file both halves live in — by history rather than by fit: it has carried ``backups`` as well
#: as ``restores`` since backups became schedulable.
CONFIG_FILENAME = "restore_config.json"


class RegistrationError(errors.DbaBrainError, RuntimeError):
    """The entry cannot be registered as asked. Nothing was written."""

    kind = errors.KIND_REQUEST


BACKUP_ADD_USAGE = r"""usage: python -m dbabrain.backup_restore.cli backup-add <json>|@<file>|- [--key-base64 ...]

Registers ONE backup entry in data/restore_config.json: the entry, its jobs, and any secret its
scripts read as an environment variable. The secret never reaches the disk in the clear.

  backup_id      required. Its name in list-backups and in every log line
  server_id      required. The machine it runs on - transport, address and credential
                 all come from db_instances.json through this
  db_type        optional; taken from that server_id's record when absent
  backup_dir     required, on the entry: the folder every job of it writes
  jobs           required, non-empty. One object per level:
                   job                 database | log | archivelog | wal | ...
                   script              e.g. assets/backup/sqlserver/mssql_backup_database.sh
                   cleanup_retention   REQUIRED on the entry, in SECONDS or per file type -
                                       how long the folder keeps what its jobs wrote.
                                       691200 = 8 days. Given alike on every job it is
                                       moved to the entry; different values are refused
                   time_window         REQUIRED {from_hour,to_hour,repeat_interval,...}.
                                       Absent is not 'unscheduled': a job with no window
                                       repeats every 300s inside an always-open one
                   notify              REQUIRED, per job (one given on the entry is written
                                       into each job that states none): {logging_on_run,
                                       alert_on_error}, each {enabled, telegram_chat,
                                       chat_id}. Absent it still notifies, but to the
                                       NEUTRAL 'logging'/'error' levels and not this
                                       entry's own chat
                   databases, all_databases
                                       REQUIRED: which databases - ["HR", "SALESDB"] with
                                       all_databases false, or [] with all_databases true
                                       for every user database. A PostgreSQL base backup
                                       takes the cluster: written all_databases true
                   env                 optional {NAME: value} - plain environment for the
                                       script, e.g. {"BACKUP_LEVEL": "full"}. Secrets go in
                                       env_secrets / env_secret_values, never here
                   active              optional; default true
  server_metadata  optional {enabled, artifacts, note} - on a successful backup, also
                 export this instance's server-level metadata (logins with their SIDs and
                 password hashes, server roles, Agent jobs)
  env_secrets    optional {ENV_NAME: secret_ref} - refs to secrets that already exist
  env_secret_values  optional {ENV_NAME: "the actual value"} - encrypted into the store
                 here and turned into a ref. This is the field that was otherwise a
                 plaintext hand-edit
  active, note   optional
  replace        overwrite an existing backup_id instead of refusing

The document is loaded back through load_backup_jobs before it is committed, so a refusal names
the field the scheduled app would have failed on. Verify with:

  python -m dbabrain.backup_restore.cli list-backups
  python -m dbabrain.backup_restore.cli backup --dry-run
"""


#: The restore script each script-driven engine ships, used when an entry names none (1.480).
ENGINE_RESTORE_SCRIPTS = {
    "postgresql": "assets/restore/postgresql/pg_restore_basebackup.sh",
    "oracle": "assets/restore/oracle/oracle_rman_restore.sh",
}

RESTORE_ADD_USAGE = r"""usage: python -m dbabrain.backup_restore.cli restore-add <json>|@<file>|- [--key-base64 ...]

Registers ONE restore entry in data/restore_config.json: where the backups come from, the
instance they are restored onto, and which databases to carry across.

  restore_id     required
  cleanup_retention  REQUIRED, in SECONDS - how long the target keeps what this entry
                 staged for restoring. 86400 (a day) covers the next drill
  time_window    REQUIRED {from_hour, to_hour, repeat_interval, retry_interval, timeout}.
                 Absent, the entry is due on EVERY pass of APP-BACKUP-RESTORE - every
                 300 seconds - and a restore that takes longer than that simply runs
                 back to back. A daily drill is {"from_hour": 2, "to_hour": 5,
                 "repeat_interval": 72000, "retry_interval": 600, "timeout": 7200}
  server_id      the machine the backup is read FROM - a server_id in db_instances.json
  target_server_id  the instance it is restored ONTO - a server_id in db_instances.json.
                 Register an unmonitored target inactive (instance-add ... "active": false)
                 rather than inventing a label; check-references holds both to the inventory
  source         required object: backup_share, credential_target, username,
                 and password_ref (a secret REF) or password (encrypted here)
  target         required object: vm_platform, credential_target, username,
                 password_ref / password, sql_instance, sql_username,
                 sql_password_ref / sql_password, restore_data_dir, ...
                 (password_env / sql_password_env are the old spellings, still taken)
  database_mappings  list of {source_database, target_database} - the databases restored
  restore_all_databases  true: every database whose FULL is on the share, each under its
                 backup's own name. A SQL Server entry states one of the two (rules R50);
                 an empty list alone is refused. Script-driven entries restore the instance
  server_metadata  optional {enabled, artifacts, phases}
  notify         REQUIRED {logging_on_run, alert_on_error}, each {enabled, telegram_chat,
                 chat_id} - which chat this entry's runs and failures go to. Absent it
                 still notifies, but to the NEUTRAL 'logging'/'error' levels, which reads
                 as nothing having been sent from whichever group you are watching
  integrity      {copy_max_retry, copy_retry_interval_seconds, verify_source_before_copy,
                 uncatalogued, engine_verify_before_restore, algorithm} - how each staged
                 file is proven before it is used. Always WRITTEN: what you give, the rest
                 stated from the defaults (copy_max_retry 3, 30 s apart, the source hashed
                 before the copy, sha256), so no entry leaves it to the code
  active, note   optional
  replace        overwrite an existing restore_id instead of refusing

password / sql_password inside source and target are encrypted into the store and replaced by
the matching *_env ref. Give the value or the ref, never both.

A PostgreSQL, Oracle or MySQL entry is SCRIPT-DRIVEN: no source / target object, no database_mappings.

  db_type        taken from server_id's record when absent
  backup_dir     required. Where the backups are, as the source's database sees it
                 (inside its container when it runs in one)
  script         the engine's own when absent: assets/restore/postgresql/pg_restore_basebackup.sh,
                 assets/restore/oracle/oracle_rman_restore.sh
  target_backup_dir      required when the target is another machine: where the files are staged there
  source_backup_host_dir required when the target is another machine: backup_dir as the source HOST
                 sees it (the transfer reads the host's filesystem, not the container's)
  target_container  the container the restore goes INTO - taken from target_server_id's
                 container_name when absent; without one the restore runs on the host itself
  overwrite_existing  false (default) refuses a target instance that holds user data

  {"restore_id": "PG_DRILL", "server_id": "PG-SOURCE", "target_server_id": "PG-DRILL-TARGET",
   "backup_dir": "/opt/backup/pg", "source_backup_host_dir": "/opt/backup/pg",
   "target_backup_dir": "/opt/backup/restore_pg", "cleanup_retention": 86400,
   "time_window": {"from_hour": 2, "to_hour": 5, "repeat_interval": 72000, "retry_interval": 600, "timeout": 7200},
   "notify": {"logging_on_run": {"enabled": true, "telegram_chat": "logging", "chat_id": ""},
              "alert_on_error": {"enabled": true, "telegram_chat": "error", "chat_id": ""}}}

  then: restore-workflow --restore-id PG_DRILL --dry-run

The document is loaded back through load_restore_configs before it is committed. Verify with:

  python -m dbabrain.backup_restore.cli list-restores
"""


def _config_path(data_dir: str | Path | None) -> Path:
    root = Path(data_dir) if data_dir else data_sources.DEFAULT_DATA_DIR
    return root / CONFIG_FILENAME


def _read_document(path: Path) -> dict[str, Any]:
    """The whole file, with both arrays present. An absent file is an empty one, not an error."""
    if not path.exists():
        return {"backup_restore": {"backups": [], "restores": []}}
    try:
        data = json.loads(path.read_bytes().decode("utf-8-sig"))
    except ValueError as exc:
        raise RegistrationError(f"{path.name} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise RegistrationError(f"{path.name} is not a JSON object.")
    section = data.setdefault("backup_restore", {})
    if not isinstance(section, dict):
        raise RegistrationError(f"{path.name}: backup_restore must be an object.")
    section.setdefault("backups", [])
    section.setdefault("restores", [])
    return data


def _validate(path: Path, document: dict[str, Any], loader) -> None:
    """Refuse a document this app's own loader would not accept, before anything is written.

    The candidate goes to a sibling file, the real loader is pointed at *that*, and the sibling is
    always removed. It runs **before** any secret is stored: a document the loader rejects must
    leave nothing behind at all, and storing the secret first would leave one in the encrypted
    store under a ref no config ever mentions - invisible, and impossible to tell from a live one.
    """
    scratch = path.with_name(path.name + ".candidate")
    atomic_write_text(scratch, json.dumps(document, ensure_ascii=False, indent=2) + "\n")
    try:
        loader(scratch)
    except KeyError as exc:
        # Defence in depth rather than the main path. `parse_restore_config` used to read six
        # fields by subscript, so a missing one arrived as a KeyError whose entire text was the key
        # in quotes; it checks them up front now and names every one, in the spelling an operator
        # writes (`config.REQUIRED_RESTORE_FIELDS`). This stays because a *new* unguarded subscript
        # anywhere under the loaders would otherwise reach the caller as a bare key again - and
        # because that is precisely how `'prod_backup_share'` cost a day in September 2026.
        raise RegistrationError(
            f"missing required field: {exc.args[0] if exc.args else exc}. The entry is incomplete "
            "for this restore shape - see restore-add --help and "
            "data/restore_config.example.json for a worked entry. Nothing was written.") from exc
    except Exception as exc:  # noqa: BLE001 - the loader's own sentence is the useful one.
        raise RegistrationError(
            "the entry was refused by the loader the scheduled app uses, so nothing was written: "
            f"{exc}") from exc
    finally:
        scratch.unlink(missing_ok=True)


def _load_every_restore(path: Path, *, registering: str = "") -> None:
    """Load ``restores[]`` the way each consumer does: the SQL Server engine path, then the
    script-driven one the scheduler and ``restore-workflow`` run.

    ``registering`` is the entry being written. Both loaders keep an inactive entry they cannot
    read out of their answer rather than refusing the file (``RestoreConfigs``, ``ScriptRestores``),
    so an old retired entry no longer blocks a new one - but the entry being registered is held to
    the rule whether it is active or not: one that could never run is not written.
    """
    from dbabrain.backup_restore.config import load_restore_configs
    from dbabrain.backup_restore.restore_script import load_script_restores, unusable_reason

    why_not = (unusable_reason(load_restore_configs(path), registering)
               or unusable_reason(load_script_restores(path), registering))
    if why_not:
        raise ValueError(why_not)


def _write_document(path: Path, document: dict[str, Any]) -> None:
    atomic_write_text(path, json.dumps(document, ensure_ascii=False, indent=2) + "\n")


def _ref_for(prefix: str, entry_id: str, name: str) -> str:
    """``BACKUP_ACME_APPDB_FULL_BACKUP_ENCRYPTION_PASSWORD`` — derived, so it cannot disagree."""
    def slug(text: str) -> str:
        out = "".join(char if char.isalnum() else "_" for char in str(text)).upper()
        while "__" in out:
            out = out.replace("__", "_")
        return out.strip("_")
    return f"{prefix}_{slug(entry_id)}_{slug(name)}"


def _store(root: Path, ref: str, value: str, key: str | None, *, overwrite: bool) -> None:
    if not key:
        raise RegistrationError(
            "a secret value was given but no passphrase is available to encrypt it. Export "
            "DBABRAIN_SECRET_KEY, or pass --key-base64. Nothing was written.")
    try:
        secret_text.set_secret_text(root, ref, value, key=key, overwrite=overwrite)
    except RuntimeError as exc:
        raise RegistrationError(str(exc)) from exc


def _instance_field(root: Path, server_id: str, field: str) -> Any:
    """One field off the inventory record, so db_type need not be repeated by hand."""
    path = data_sources.db_instances_path(root)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_bytes().decode("utf-8-sig"))
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    for item in data.get("db_instances") or []:
        if isinstance(item, dict) and str(item.get("server_id")) == server_id:
            # Either spelling of a field 0.22.0 renamed; the file keeps the old one until every
            # node reads both.
            return field_names.read(item, "db_instance", field_names.standard_of("db_instance", field))
    return None


def _put_entry(entries: list[Any], id_field: str, entry_id: str,
               entry: dict[str, Any]) -> list[Any]:
    """The list with *entry* where the entry of that id was, or at the end when it is new.

    Until 2026-10-03 a replaced entry was removed and appended, so ``replace`` moved it to the end
    of its list. The order means nothing to the scheduler, but the file's diff after one ``replace``
    showed an entry removed and an entry added and no way to see what had changed in it - while
    ``sql-command-add`` and ``sql-target-add`` replaced in place (the 0.26 sheet, section 6). A
    second entry carrying the same id - a hand-edit - is dropped, as it always was.
    """
    result: list[Any] = []
    placed = False
    for item in entries:
        if isinstance(item, dict) and str(item.get(id_field)) == entry_id:
            if not placed:
                result.append(entry)
                placed = True
            continue
        result.append(item)
    if not placed:
        result.append(entry)
    return result


def add_backup(request: dict[str, Any] | None = None, *,
               data_dir: str | Path | None = None,
               key: str | None = None) -> dict[str, Any]:
    """Register one ``backup_restore.backups[]`` entry and the secrets its scripts read."""
    from dbabrain.backup_restore.backup import load_backup_jobs

    payload = dict(request or {})
    root = Path(data_dir) if data_dir else data_sources.DEFAULT_DATA_DIR
    path = _config_path(data_dir)
    replace = bool(payload.get("replace"))

    backup_id = str(payload.get("backup_id") or "").strip()
    server_id = str(payload.get("server_id") or "").strip()
    missing = [name for name, value in (("backup_id", backup_id), ("server_id", server_id))
               if not value]
    if missing:
        raise RegistrationError(
            f"missing required field(s): {', '.join(missing)}. A backup entry needs at least a "
            "backup_id (its name in list-backups) and a server_id (the machine it runs on).")

    jobs = payload.get("jobs")
    if not isinstance(jobs, list) or not jobs:
        raise RegistrationError(
            f"{backup_id} needs a non-empty jobs array - one object per level, each with job, "
            "script and cleanup_retention (in seconds). Nothing schedules an entry with no jobs.")
    # Required for the same reason it is required on a restore entry, and it is the SAME rule:
    # backup jobs and restore entries both go through `schedule.is_due`, where a job carrying no
    # window gets an always-open window and `DEFAULT_REPEAT_SECONDS` - 300. "No time_window" does
    # not mean unscheduled, it means every five minutes, which for a full backup is as wrong as
    # it was for the restore that ran back to back for half an hour at a time on 2026-09-14.
    unnotified = [str(job.get("job") or f"#{index}")
                  for index, job in enumerate(jobs)
                  if isinstance(job, dict) and not (job.get("notify") or {})]
    if unnotified and not (payload.get("notify") or {}):
        raise RegistrationError(
            f"{backup_id}: job(s) {', '.join(unnotified)} need a notify object, or give one on the "
            "entry for all of them. Without it they still notify, but to the neutral 'logging' and "
            "'error' levels rather than this entry's own chat, which reads as nothing having been "
            'sent. Use {"logging_on_run": {"enabled": true, "telegram_chat": "backup"}, '
            '"alert_on_error": {"enabled": true, "telegram_chat": "backup"}}.')

    windowless = [str(job.get("job") or f"#{index}")
                  for index, job in enumerate(jobs)
                  if isinstance(job, dict) and not (job.get("time_window") or {})]
    if windowless:
        raise RegistrationError(
            f"{backup_id}: job(s) {', '.join(windowless)} need a time_window. Without one a job "
            "repeats every 300 seconds inside an always-open window - not 'unscheduled'. A nightly "
            'full is {"from_hour": 1, "to_hour": 4, "repeat_interval": 72000, '
            '"retry_interval": 1800, "timeout": 7200}; a log backup every 15 minutes is '
            '{"repeat_interval": 900, "retry_interval": 300, "timeout": 1800}.')

    document = _read_document(path)
    section = document["backup_restore"]
    existing = [item for item in section["backups"]
                if isinstance(item, dict) and str(item.get("backup_id")) == backup_id]
    if existing and not replace:
        raise RegistrationError(
            f"{backup_id} is already in {path.name}. Pass replace to overwrite it - a silent "
            "overwrite of a backup somebody else registered is not something to guess at.")

    db_type = str(payload.get("db_type") or "").strip().lower()
    if not db_type:
        db_type = str(_instance_field(root, server_id, "db_type") or "").strip().lower()

    env_secrets = dict(payload.get("env_secrets") or {})
    values = payload.get("env_secret_values") or {}
    if not isinstance(values, dict):
        raise RegistrationError("env_secret_values must be an object of {ENV_NAME: value}.")
    both = sorted(set(env_secrets) & set(values))
    if both:
        raise RegistrationError(
            f"{', '.join(both)} appears in both env_secrets (a ref) and env_secret_values (a "
            "value). Two answers to 'which secret' is how the wrong one gets used.")

    entry: dict[str, Any] = {name: value for name, value in payload.items()
                             if name not in {"replace", "env_secret_values"}}
    entry["backup_id"] = backup_id
    entry["server_id"] = server_id
    if db_type:
        entry["db_type"] = db_type
    entry.setdefault("active", True)
    # Every offload field stated (0.34.0): what was given, the rest as "off", read back through the
    # one parser so a misspelled or contradictory value is refused here.
    for name, value in offload_rules.OFFLOAD_FIELDS.items():
        entry.setdefault(name, json.loads(json.dumps(value)))   # its own copy, never the shared one
    # Every job names its databases, as a list (0.34.0). A whole-cluster engine takes them all - the
    # only answer it has; a SQL Server job states which, or all_databases true.
    for job in entry.get("jobs") or []:
        if isinstance(job, dict) and db_type in backup_scope.WHOLE_INSTANCE_ENGINES:
            job.setdefault("databases", [])
            job.setdefault("all_databases", True)
    try:
        offload_rules.parse_backup_offload(entry, label=backup_id, db_type=db_type)
    except offload_rules.OffloadConfigError as exc:
        raise RegistrationError(str(exc)) from None

    # The refs are derived first and the values stored last, with validation in between: a ref is
    # only a string, so the document can be checked complete before a single secret exists.
    stored = {str(name): _ref_for("BACKUP", backup_id, name) for name in values}
    env_secrets.update(stored)
    if env_secrets:
        entry["env_secrets"] = env_secrets
    # Each field in one place (1.518): an entry field given alike on every job is moved to the entry,
    # an entry notify written into each job, and two different values for one field are refused - the
    # loader reads no field through the other record.
    _placed, conflicts = restore_stated.place_fields({"backup_restore": {"backups": [entry]}})
    if conflicts:
        raise RegistrationError("; ".join(conflicts))
    # Every field that decides its runs (0.39.0, 1.366), at the value a record that says nothing had
    # run on: each job's switch, window, notify rules and env, and the entry's switch, secrets, scrub
    # and server metadata.
    for job in entry.get("jobs") or []:
        if isinstance(job, dict):
            restore_stated.state_record(job, kind=restore_stated.BACKUP_JOB, parent=entry)
    restore_stated.state_record(entry, kind=restore_stated.BACKUP_ENTRY)

    section["backups"] = _put_entry(section["backups"], "backup_id", backup_id, entry)
    _validate(path, document, load_backup_jobs)
    # After the loader, so its own refusals (a job without cleanup_retention, ...) are said first;
    # the loader reads an unstated job as unstated, and a registrar does not write one.
    for job in entry.get("jobs") or []:
        name = f"{backup_id}.{job.get('job', '?') if isinstance(job, dict) else '?'}"
        try:
            backup_scope.require_backup_databases(
                backup_scope.parse_backup_databases(job, label=name, db_type=db_type), label=name)
        except backup_scope.BackupScopeError as exc:
            raise RegistrationError(str(exc)) from None
        # A dependent type kept past its base is refused when it is written (1.227, decision D-R3):
        # `LOG: 14 days, FULL: 7 days` reads as 14 days of point-in-time and gives 7.
        if isinstance(job, dict) and isinstance(job.get("cleanup_retention"), dict):
            why = cleanup_retention.registrar_refusal(job, context=name, engine=db_type)
            if why:
                raise RegistrationError(why)
    if isinstance(entry.get("cleanup_retention"), dict):
        why = cleanup_retention.registrar_refusal(entry, context=backup_id, engine=db_type)
        if why:
            raise RegistrationError(why)

    written: list[str] = []
    for name, value in values.items():
        _store(root, stored[str(name)], str(value), key, overwrite=replace)
    if stored:
        written.append(data_sources.secret_text_path(root).name)
    _write_document(path, document)
    written.append(path.name)

    loaded = [job for job in load_backup_jobs(path)
              if str(getattr(job, "backup_id", "")) == backup_id]
    return {
        "backup_id": backup_id,
        "server_id": server_id,
        "db_type": db_type,
        "jobs": len(jobs),
        "jobs_loaded": len(loaded),
        "secrets_stored": sorted(stored.values()),
        "replaced": bool(existing),
        "files_written": written,
        "next": [
            "dbabrain backup_restore list-backups",
            "dbabrain backup_restore backup --dry-run",
        ],
    }


def add_restore(request: dict[str, Any] | None = None, *,
                data_dir: str | Path | None = None,
                key: str | None = None) -> dict[str, Any]:
    """Register one ``backup_restore.restores[]`` entry and the secrets it logs in with."""
    from dbabrain.backup_restore.config import (
        SCRIPT_RESTORE_DB_TYPES, is_script_restore, load_restore_configs)

    # `databases` is accepted and written as `database_mappings` (0.22.0 section 1.4): one name, one
    # meaning, and a new entry is never written under the old one.
    payload, _renamed, conflicts = field_names.standardize(dict(request or {}), "restore_entry")
    if conflicts:
        raise RegistrationError(
            "databases and database_mappings were both given, with different values - give "
            "database_mappings only.")
    # The machines are named on the entry, by server_id (0.22.0 section 2.2). An id given the old way,
    # inside source / target, is moved there - so what reaches the file is one spelling per concept.
    for block_name, standard in (("source", "server_id"), ("target", "target_server_id")):
        block = payload.get(block_name)
        if isinstance(block, dict) and block.get("id") and not payload.get(standard):
            block = dict(block)
            payload[standard] = block.pop("id")
            payload[block_name] = block
    root = Path(data_dir) if data_dir else data_sources.DEFAULT_DATA_DIR
    path = _config_path(data_dir)
    replace = bool(payload.get("replace"))
    # 1.5.0 (1.480, a new install's walk, restoring a PostgreSQL backup onto a second VM): the entry
    # was refused "needs a source object" until db_type was repeated by hand - backup-add takes it
    # from the record, this did not; registered, it then ran its restore on the target HOST
    # (`mkdir /var/lib/postgresql: Permission denied`), because target_container was left empty
    # while the target's record names its container. Both come from the inventory now, and so does
    # the engine's own script.
    filled: dict[str, str] = {}
    source_id = str(payload.get("server_id") or "").strip()
    if not str(payload.get("db_type") or "").strip() and source_id:
        found = str(_instance_field(root, source_id, "db_type") or "").strip().lower()
        if found:
            payload["db_type"] = found
            filled["db_type"] = found
    if is_script_restore(payload) and not str(payload.get("script") or "").strip():
        engine = str(payload.get("db_type") or "").strip().lower()
        if engine in ENGINE_RESTORE_SCRIPTS:
            payload["script"] = ENGINE_RESTORE_SCRIPTS[engine]
            filled["script"] = payload["script"]
    target_id = str(payload.get("target_server_id") or "").strip()
    if is_script_restore(payload) and not str(payload.get("target_container") or "").strip() and target_id:
        container = str(_instance_field(root, target_id, "container_name") or "").strip()
        if container:
            payload["target_container"] = container
            filled["target_container"] = container

    restore_id = str(payload.get("restore_id") or "").strip()
    if not restore_id:
        raise RegistrationError(
            "missing required field(s): restore_id. A restore entry needs a name before anything "
            "else can refer to it.")
    # Two shapes live in `restores[]`, and this command knew only one. `config.is_script_restore`
    # is the product's own answer to which is which - declaring a `script` makes an entry
    # script-driven, and so does an Oracle/PostgreSQL/MySQL `db_type` - and the SQL Server parser
    # already skips those rather than failing on the SMB/`.bak`/sqlcmd fields they do not carry.
    # Requiring `source` and `target` of every entry therefore refused, by construction, every
    # entry the engine path is written to step over.
    #
    # Measured 2026-09-17 rebuilding a node one command at a time: **9 of 14 production restores
    # were refused**, all with "needs a source object" - the Oracle/PostgreSQL drills and the
    # cross-site transfers. Each one runs today and each one had to go back to being a hand-edit
    # of restore_config.json, which is the hand-edit `restore-add` was added in 0.17.0 to replace.
    if is_script_restore(payload):
        # What a script-driven entry reads from. The script itself may come from `script` or be
        # implied by `db_type`, so `backup_dir` is the one field that is always its own.
        if not str(payload.get("backup_dir") or "").strip():
            raise RegistrationError(
                f"{restore_id} is script-driven (it declares a script, or a db_type of "
                f"{'/'.join(sorted(SCRIPT_RESTORE_DB_TYPES))}), so it needs backup_dir - the "
                "directory the script reads the backup from. A script-driven entry takes no "
                "source/target object; those belong to the SQL Server engine path.")
    else:
        for name in ("source", "target"):
            block = payload.get(name)
            if not isinstance(block, dict) or not block:
                raise RegistrationError(
                    f"{restore_id} needs a {name} object - `dbabrain backup-restore restore-add` "
                    "prints the fields it takes. (An entry that declares a script, or an "
                    "oracle/postgresql/mysql db_type - taken from server_id's record when absent - "
                    "is script-driven and needs backup_dir instead.)")
    # Checked here rather than left to the loader, because the loader accepts the two legacy
    # spellings and this command must not let a new entry be written in them.
    if "cleanup_retention" not in payload:
        raise RegistrationError(
            f"{restore_id} needs cleanup_retention, in SECONDS - how long the target keeps what "
            "this entry staged for restoring. It is mandatory because an absent value reads "
            "exactly like a considered one; 86400 (a day) covers the next drill.")
    if isinstance(payload.get("cleanup_retention"), dict):
        why = cleanup_retention.registrar_refusal(
            payload, context=restore_id,
            engine=str(payload.get("db_type") or ("sqlserver" if not is_script_restore(payload) else "")))
        if why:
            raise RegistrationError(why)
    # Required for the same reason, and for one measured on 2026-09-14: an entry registered
    # without a window restored a 183 GB database back to back for half an hour at a time,
    # because "no window" means due on every pass of APP-BACKUP-RESTORE and that runs every 300
    # seconds. The target lost about 5 GB of free disk per cycle and nothing in the logs called
    # it unusual - each run reported success.
    # Required for a third reason, measured 2026-09-15: an entry with no notify object still
    # notifies - the loader defaults it on, deliberately - but to the NEUTRAL levels, `logging` and
    # `error`. So a restore registered here posted "Restore workflow started" into the Logs group
    # while the operator watched the Restore group and reported that nothing was sent at all. Every
    # hand-written entry on this estate routes to its own chat; only the ones this command made did
    # not, because the field was not offered.
    if not (payload.get("notify") or {}):
        raise RegistrationError(
            f"{restore_id} needs a notify object. Without one it still notifies, but to the "
            "neutral 'logging' and 'error' levels rather than this entry's own chat - which reads "
            "as nothing having been sent, from whichever group you are watching. Use "
            '{"logging_on_run": {"enabled": true, "telegram_chat": "restore"}, '
            '"alert_on_error": {"enabled": true, "telegram_chat": "restore"}}, '
            "or state the levels you do want.")

    if not (payload.get("time_window") or {}):
        raise RegistrationError(
            f"{restore_id} needs a time_window. Without one it is due on EVERY pass of "
            "APP-BACKUP-RESTORE - every 300 seconds - so a restore taking longer than that runs "
            'back to back for as long as the daemon is up. A daily drill is {"from_hour": 2, '
            '"to_hour": 5, "repeat_interval": 72000, "retry_interval": 600, "timeout": 7200}.')

    # Mandatory on every entry (the operator, 2026-10-29: copy_max_retry, default 3, declared in
    # full): the entry is written with the block stated - what was given, the rest from the
    # defaults - and read back through the one parser, so a misspelled field is refused here.
    given = payload.get("integrity")
    if given is not None and not isinstance(given, dict):
        raise RegistrationError(f"{restore_id}: integrity must be an object, e.g. "
                                f'{{"copy_max_retry": {restore_integrity.DEFAULT_COPY_MAX_RETRY}}}.')
    # A new entry refuses a file no backup catalogued unless it says otherwise (1.249).
    payload["integrity"] = {**restore_integrity.new_restore_integrity(), **(given or {})}
    # What the entry does (1.216): as given - `copy_only` copies from server_id to the target and
    # restores nothing - else stated as `restore`, what an entry without the field always did.
    payload["action"] = payload.get("action") if payload.get("action") is not None else restore_integrity.STATED_ACTION
    payload.setdefault("restore_from", offload_rules.STATED_RESTORE_FROM)
    # Whether it may replace what its target holds (0.39.0, 1.362): false unless the registration
    # says true - an entry registered here used to carry no word at all, and its first run refused it.
    payload.setdefault("overwrite_existing", False)
    if not isinstance(payload["overwrite_existing"], bool):
        raise RegistrationError(f"{restore_id}: overwrite_existing must be true or false, got "
                                f"{payload['overwrite_existing']!r}.")
    try:
        restore_integrity.parse_restore_integrity(payload, label=restore_id)
        restore_integrity.parse_restore_action(payload, label=restore_id)
        offload_rules.parse_restore_from(payload, label=restore_id)
        if str(payload.get("script") or "").strip():
            # A script-driven SQL Server entry names its databases and the name each lands under
            # (1.362); nothing can be written for it - which databases is the registration's to say.
            engine = str(payload.get("db_type") or "").strip().lower()
            landing = restore_landing.parse_landing(payload, label=restore_id, db_type=engine)
            if engine in restore_landing.BY_DATABASE_ENGINES:
                restore_landing.require_landing(landing, label=restore_id)
    except (restore_integrity.IntegrityConfigError, offload_rules.OffloadConfigError,
            restore_landing.LandingError) as exc:
        raise RegistrationError(str(exc)) from None

    document = _read_document(path)
    section = document["backup_restore"]
    existing = [item for item in section["restores"]
                if isinstance(item, dict) and str(item.get("restore_id")) == restore_id]
    if existing and not replace:
        raise RegistrationError(
            f"{restore_id} is already in {path.name}. Pass replace to overwrite it - a silent "
            "overwrite of a restore somebody else registered is not something to guess at.")

    entry: dict[str, Any] = {name: value for name, value in payload.items() if name != "replace"}
    entry["restore_id"] = restore_id
    entry.setdefault("active", True)

    #: The password fields each block may carry inline, and the ref field each becomes.
    inline = (("source", "password", "password_ref"),
              ("target", "password", "password_ref"),
              ("target", "sql_password", "sql_password_ref"))
    # A ref given under the old spelling (`password_env`, `sql_password_env`) is written under the
    # new one, so a new entry never carries a name this version has retired.
    for block_name, object_name in (("source", "restore_source"), ("target", "restore_target")):
        if isinstance(entry.get(block_name), dict):
            entry[block_name], _renamed, clash = field_names.standardize(entry[block_name], object_name)
            if clash:
                raise RegistrationError(
                    f"{block_name} names one secret ref twice with different values: {clash}")
    stored: list[tuple[str, str]] = []
    for block_name, value_field, ref_field in inline:
        block = dict(entry.get(block_name) or {})
        if value_field not in block:
            continue
        if block.get(ref_field):
            raise RegistrationError(
                f"{block_name}.{value_field} and {block_name}.{ref_field} were both given. Pass "
                "the value to have it encrypted here, or the ref to point at a secret that "
                "already exists - not both.")
        ref = _ref_for("RESTORE", restore_id, f"{block_name}_{value_field}")
        # Popped from the block now: the value must never reach the document, not even the
        # candidate one that only exists for as long as the loader takes to read it.
        stored.append((ref, str(block.pop(value_field))))
        block[ref_field] = ref
        entry[block_name] = block

    # Every field that decides its run (0.39.0, 1.366), written into the entry at the value an entry
    # that says nothing had run on - so the file shows the decision, and the registration may state
    # another. A share-driven entry reads the block above it first, as its loader does.
    if is_script_restore(entry) and str(entry.get("target_backup_dir") or "").strip():
        from dbabrain.backup_restore.restore_script import DEFAULT_STAGING_MARKER

        # A new staging folder is marked with this version's own name. What an older entry ran on
        # is the name its folder carried before 0.29.0 (upgrade-config's earlier-defaults).
        entry.setdefault("staging_marker", DEFAULT_STAGING_MARKER)
    restore_stated.state_record(entry, above=restore_stated.section_above(section))
    section["restores"] = _put_entry(section["restores"], "restore_id", restore_id, entry)
    # Both loaders, because each reads only its own shape: `load_restore_configs` steps over a
    # script-driven entry, so an entry of that shape was checked by nothing. A PostgreSQL restore
    # routed to a notify level no Telegram group defines was written, and from then on
    # `list-restores` and every `restore-workflow` on the node failed on it - for every entry, not
    # only that one (found writing the lab walkthrough, 2026-09-25).
    _validate(path, document, lambda candidate: _load_every_restore(candidate, registering=restore_id))

    written: list[str] = []
    for ref, value in stored:
        _store(root, ref, value, key, overwrite=replace)
    if stored:
        written.append(data_sources.secret_text_path(root).name)
    _write_document(path, document)
    written.append(path.name)

    # Read back by the loader of ITS shape (0.39.0): `load_restore_configs` steps over a script-driven
    # entry, so one registered a moment ago answered "loaded": false, and was told to rehearse with
    # restore-latest - the one command that refuses it.
    scripted = bool(str(entry.get("script") or "").strip())
    if scripted:
        from dbabrain.backup_restore.restore_script import load_script_restores

        loaded = [item for item in load_script_restores(path)
                  if str(getattr(item, "restore_id", "")) == restore_id]
    else:
        loaded = [item for item in load_restore_configs(path)
                  if str(getattr(item, "restore_id", "")) == restore_id]
    return {
        "restore_id": restore_id,
        "database_mappings": len(payload.get("database_mappings") or []),
        # What came from the inventory rather than the request (1.480), so the reader sees it was set.
        "taken_from_inventory": filled,
        "secrets_stored": [ref for ref, _value in stored],
        "loaded": bool(loaded),
        "replaced": bool(existing),
        "files_written": written,
        "next": [
            "dbabrain backup_restore list-restores",
            # A script-driven entry's rehearsal is restore-workflow's dry run: the chain it would copy,
            # the room on the target, where each database lands. restore-latest runs the share-driven kind.
            (f"dbabrain backup_restore restore-workflow --restore-id {restore_id} --dry-run" if scripted else
             f"dbabrain backup_restore restore-latest --restore-id {restore_id} --dry-run"),
        ],
    }


ENTRY_ACTIVE_USAGE = r"""usage: python -m dbabrain.backup_restore.cli entry-active <json>|@<file>|-

Switches backup and restore entries of data/restore_config.json on or off - their active flag,
and nothing else. Every entry named, or none: an id that is not there is refused before anything
is written.

  {"backup_ids": ["ACME_APPDB_FULL", "ACME_APPDB_LOG"],
   "restore_ids": ["ACME_APPDB_TO_LAB"],
   "active": false,
   "note": "the lab VM is switched off (2026-10-22)"}

  backup_ids    backup_id values in backups[] - the whole entry, every job in it
  restore_ids   restore_id values in restores[]. At least one id between the two lists
  active        required. true or false
  note          optional. Appended to the note of each entry that changes, so the file
                says why it is off

An entry switched ON is first held to the loader the scheduled app uses, the way backup-add and
restore-add hold a new one: an entry that could never run is not switched on.

  python -m dbabrain.backup_restore.cli list-backups
  python -m dbabrain.backup_restore.cli list-restores
"""

#: The fields `entry-active` takes. Anything else is refused rather than ignored: a `server_id`
#: here would read as "every entry of that server", which this command does not do.
ENTRY_ACTIVE_FIELDS = frozenset({"backup_ids", "restore_ids", "active", "note"})


def set_entries_active(request: dict[str, Any] | None = None, *,
                       data_dir: str | Path | None = None) -> dict[str, Any]:
    """Switch named ``backups[]`` / ``restores[]`` entries on or off, in one write.

    Asked for on 2026-10-22, when the operator switched off the two lab VMs .251 and .252: seven
    backups ran against the first and four restores into the second - one of them the nightly
    100.250 drill - and each of the eleven would have failed every cycle against a machine that
    was not there. The only way to stop them was ``backup-add`` / ``restore-add`` with ``replace``,
    which restates the whole entry, or a hand-edit. The flag is the one field changed; the entry's
    jobs, windows and notes stay as written, so switching it back on is the same call with true.
    """
    payload = dict(request or {})
    unknown = sorted(set(payload) - ENTRY_ACTIVE_FIELDS)
    if unknown:
        raise RegistrationError(
            f"unknown field(s) {unknown}; entry-active takes {sorted(ENTRY_ACTIVE_FIELDS)}. "
            "Nothing was written.")
    active = payload.get("active")
    if not isinstance(active, bool):
        raise RegistrationError("active is required: true or false. Nothing was written.")
    named: dict[str, list[str]] = {}
    for field in ("backup_ids", "restore_ids"):
        raw = payload.get(field)
        if raw is None:
            raw = []
        if not isinstance(raw, list) or not all(isinstance(item, str) and item.strip() for item in raw):
            raise RegistrationError(f"{field} is a list of ids. Nothing was written.")
        named[field] = [item.strip() for item in raw]
    if not named["backup_ids"] and not named["restore_ids"]:
        raise RegistrationError(
            "name at least one entry, in backup_ids or restore_ids. Nothing was written.")
    note = str(payload.get("note") or "").strip()

    path = _config_path(data_dir)
    document = _read_document(path)
    section = document["backup_restore"]
    results: list[dict[str, Any]] = []
    missing: list[str] = []
    for field, list_name, id_field in (("backup_ids", "backups", "backup_id"),
                                       ("restore_ids", "restores", "restore_id")):
        entries = {str(item.get(id_field)): item for item in section[list_name] if isinstance(item, dict)}
        for entry_id in named[field]:
            entry = entries.get(entry_id)
            if entry is None:
                missing.append(f"{id_field} {entry_id}")
                continue
            # The loaders read an absent flag as on (`active`, default true).
            was = entry.get("active", True) is not False
            changed = was != active
            if changed:
                entry["active"] = active
                if note and note not in str(entry.get("note") or ""):
                    entry["note"] = f"{str(entry.get('note') or '').rstrip()} {note}".strip()
            results.append({id_field: entry_id, "active": active, "changed": changed})
    if missing:
        raise RegistrationError(f"not in {path.name}: {', '.join(missing)}. Nothing was written.")

    changed_any = any(item["changed"] for item in results)
    if changed_any and active:
        from dbabrain.backup_restore.backup import load_backup_jobs

        def load_switched_on(candidate: Path) -> None:
            if named["backup_ids"]:
                load_backup_jobs(candidate)
            for restore_id in named["restore_ids"]:
                _load_every_restore(candidate, registering=restore_id)

        _validate(path, document, load_switched_on)
    if changed_any:
        _write_document(path, document)
    return {
        "ok": True,
        "active": active,
        "changed": changed_any,
        "items": results,
        "files_written": [path.name] if changed_any else [],
        "next": [
            "dbabrain backup_restore list-backups",
            "dbabrain backup_restore list-restores",
        ],
    }
