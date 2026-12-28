"""``restore-full`` / ``restore-diff`` / ``restore-log`` / ``restore-metadata`` / ``verify-restore``.

Plumbing only. The work is in :mod:`dbabrain.common.restorestep`,
:mod:`dbabrain.common.restoremetadata` and :mod:`dbabrain.common.verifyrestore`; the answer shape is
:mod:`dbabrain.lib.response`.
"""

from __future__ import annotations

import json
import sys
import time
from typing import Any

from dbabrain.lib import response

_HOST = """\
   "host": {"runtime": "docker",     // windows | linux | docker | k8s
            "host": "...", "username": "...", "key_file": "...",
            "container": "...", "sudo": true}"""

_TARGET = """\
   "target": {"host": "192.0.2.249", "port": 1433,
              "username": "sa", "password": "..."}"""

STEP_USAGE = f"""\
Usage: python -m dbabrain.common.cli restore-full|restore-diff|restore-log '<json>'|@file|-

Apply ONE named backup. The caller picked the file (with list-backup-files) and asks for exactly
that - so a recovery can watch each step land before deciding the next.

  {{"db_type": "sqlserver",
   "backup_path": "/b/SALESDB_STG_FULL_20260807.bak",   // one file
   "backup_paths": ["/b/l1.trn", "/b/l2.trn"],      // ...or several, in order
   "database": "SALESDB_STG",            // sqlserver
   "with_recovery": false,           // DEFAULT false. true only on the LAST step of a chain -
                                     // a database recovered early cannot take the rest.
   "stopat": "2026-08-07 01:40:00",  // restore-log only
   "move": {{"SALESDB_STG": "/var/opt/mssql/data/SALESDB_STG.mdf"}},   // restore-full only
   "move_files": {{"data": "D:\\DATA\\X.mdf", "log": "D:\\DATA\\X_log.ldf"}},  // or: the two paths;
                                     // the logical names are read on the server (FILELISTONLY)
   "relocate": {{}},                   // or: EVERY file of the backup to the target's default data /
                                     // log folder ({{"data_dir": ..., "log_dir": ...}} to name them),
                                     // as <database>_<file name> - onto another server
   "dry_run": true,                  // show what would run, touch nothing
   "timeout_seconds": 7200,          // oracle / postgresql: REQUIRED, 60 and up - RMAN,
                                     // the rebuild or combine, a copy into the container, the swap
   "recovery_timeout_seconds": 1800, // postgresql into a container with wal_dir: REQUIRED - the
                                     // WAL replay
   "source_jobs_enabled": false,     // postgresql: false holds the source's subscriptions, pg_cron
                                     // jobs and WAL archiving on the copy; left out, it starts as it is
{_TARGET},                            // sqlserver, over a driver from this machine
   "sqlcmd": {{...}},                 // sqlserver, OR run by sqlcmd where the server is: the
                                     // run-sqlcmd request less "sql" - one file per call
{_HOST}}}                             // oracle / postgresql

The three engines do NOT mean the same thing by "restore one file", and the response says which
happened rather than smoothing it over:
  sqlserver   one RESTORE per file. NORECOVERY between, RECOVERY on the last, STOPAT on a log.
              Through sqlcmd the answer is run-sqlcmd's - exit_code, stdout, stderr, timed_out -
              and whether it worked is the caller's to read, as it is for run-sqlcmd.
  oracle      the piece is CATALOGed and RMAN then RESTOREs/RECOVERs - it chooses what to read.
  postgresql  full = a base backup directory becomes the data directory; diff = the WHOLE chain
              combined with pg_combinebackup; log = writes recovery_target_time, replayed by the
              server at startup. Needs "data_dir".

No limit is this command's own: a configured restore hands the entry's restore_timeout_seconds
and recovery_timeout_seconds; an Oracle import (mode "import") its IMP_TIMEOUT_SECONDS, with
length_semantics and default_tablespace, all three required.
"""

METADATA_USAGE = f"""\
Usage: python -m dbabrain.common.cli restore-metadata '<json>'|@file|-

Apply SQL Server instance metadata - logins, roles, permissions, credentials, linked servers,
Agent jobs - from named .sql exports. A backup covers user databases only, so a restored instance
has the data and none of the machinery.

  {{"files": ["/bundle/server/logins.sql", "/bundle/server/permissions.sql"],  // IN ORDER
   "dry_run": false,
{_TARGET},
{_HOST}}}                             // optional: read the files from that host instead of here

Order is the caller's: logins BEFORE the databases are restored so their users are not orphaned,
agent_jobs AFTER, because job steps name databases that must exist. Each file is reported
separately - a linked server that cannot exist on this network must not cost the logins that can.
"""

VERIFY_USAGE = f"""\
Usage: python -m dbabrain.common.cli verify-restore '<json>'|@file|-

Is the restored database actually usable - not merely "did the restore command return". Each
engine has its own way of looking finished and being unusable: SQL Server left RESTORING, Oracle
MOUNTED but never opened, PostgreSQL still in recovery. All three report success at the command
that put them there.

  {{"db_type": "sqlserver",
   "databases": ["SALESDB_STG", "APPDB_Prod"],   // optional; default every user database
   "timeout_seconds": 300,           // oracle / postgresql: REQUIRED - the state query
   "consistency_timeout_seconds": 3600,  // with "consistency": REQUIRED - the check's limit
   "consistency_jobs": 1,            // with "consistency" on postgresql: REQUIRED - pg_amcheck --jobs
{_TARGET},                            // sqlserver
{_HOST}}}                             // oracle / postgresql

A state column is not enough - a real query is run, because a database can read ONLINE and still
refuse one while it finishes an upgrade step.

"consistency": true also runs the engine's own consistency check (0.35.0) - DBCC CHECKDB per SQL
Server database, pg_amcheck --all on PostgreSQL, RMAN VALIDATE CHECK LOGICAL plus
v$database_block_corruption on Oracle - and a database that fails it is not ok.

data: {{"ok", "checked", "failed", "databases": [{{"database", "state", "ok", "detail"}}]}}
"""

KEY_USAGE = """Usage: python -m dbabrain.common.cli restore-key '<json>'|@file|-

Import the certificate an encrypted backup set can only be read with. A backup written WITH
ENCRYPTION is readable ONLY by an instance holding that certificate; the backup job exports the
pair beside the backups for this reason. Without it, restore-full fails with SQL Server naming a
hex thumbprint rather than the file sitting next to the backup.

  {"certificate_name": "dbabrain_backup_cert",
   "cer_path": "/var/opt/mssql/restore_stage/_cert/dbabrain_backup_cert.cer",
   "pvk_path": "/var/opt/mssql/restore_stage/_cert/dbabrain_backup_cert.pvk",
   "password": "...",              // decrypts the private key: the backup's own passphrase
   "dry_run": false,
   "target": {"host": "...", "port": 1433, "username": "sa", "password": "..."}}
                                   // OR "sqlcmd": the run-sqlcmd request without its sql -
                                   // run where the SQL Server is, as restore-full can

Paths are resolved BY THE INSTANCE, so on a container target they are container paths.
The certificate is found by THUMBPRINT (the SHA-1 of the .cer file) and nothing is dropped: one
already there is left alone (its private key added if it had none), and a name that belongs to a
different certificate becomes <name>_<first 8 hex digits of the thumbprint>.
data: {"certificate_name", "thumbprint", "imported"}   // the name that holds it now;
                                                      // imported false = it was already there

Oracle - the source's TDE keystore, placed and opened on the target:

  {"db_type": "oracle",
   "host": {"runtime": "docker", "container": "...", "host": "...", "username": "...", ...},
   "oracle_sid": "FREE",
   "keystore_dir": "/backup/_keystore",   // ewallet.p12 and/or cwallet.sso, ON THE HOST named
   "keystore_password": "...",            // opens a password keystore; optional for auto-login
   "wallet_root": "...",                  // only when the target has none; default
                                          // $ORACLE_BASE/admin/<sid>/wallet
   "restart": false,                      // restart now when WALLET_ROOT had to be set
   "auto_login": false,                   // make cwallet.sso from ewallet.p12 (needs the password)
   "dry_run": false}

The files go to <WALLET_ROOT>/tde. Another ewallet.p12 already there is the target's own: refused.
data: {"db_type", "keystore_dir", "wallet_root", "keystore_location", "copied", "already_there",
       "statements", "pending_restart", "restarted", "status", "wallet_type", "wallets", "key_ids",
       "notes", "ok"}
PostgreSQL and MySQL backups carry no engine key: refused, saying so.
"""

_LEVELS = {"restore-full": "full", "restore-diff": "diff", "restore-log": "log"}


def run(operation: str, argv: list[str], *, read_request: Any) -> int:
    usage = (STEP_USAGE if operation in _LEVELS
             else KEY_USAGE if operation == "restore-key"
             else METADATA_USAGE if operation == "restore-metadata" else VERIFY_USAGE)

    if not argv or argv[0] in {"-h", "--help"}:
        print(usage, file=sys.stderr)
        return 0 if argv else 2
    if len(argv) > 1:
        return response.emit(response.fail(
            operation, f"{operation} takes one JSON payload; got {len(argv)} arguments."))

    request, code = read_request(argv[0], usage)
    if request is None:
        return code

    started = time.monotonic()
    try:
        data, message = _dispatch(operation, request)
    except Exception as exc:  # noqa: BLE001 - reported as JSON, like every command here.
        return response.emit(response.fail(operation, str(exc)))

    builder = response.ok if data.get("ok", True) else response.fail
    metrics = {"duration_ms": int((time.monotonic() - started) * 1000)}
    if builder is response.fail:
        return response.emit(response.fail(operation, message, data=data, metrics=metrics))
    return response.emit(response.ok(operation, message=message, data=data, metrics=metrics))


def _dispatch(operation: str, request: dict) -> tuple[dict, str]:
    if operation in _LEVELS:
        from dbabrain.common.restorestep import restore_step

        level = _LEVELS[operation]
        data = restore_step(level, request)
        if data.get("via"):
            state = "timed out" if data.get("timed_out") else f"exit {data.get('exit_code')}"
            return data, (f"{data['db_type']}: {level} restore of 1 file ran through sqlcmd via "
                          f"{data['via']} ({state}) - the caller reads the answer.")
        applied = data.get("applied") or data.get("cataloged") or []
        what = "would apply" if data.get("dry_run") else "applied"
        # `db_type`, the name every restorestep module answers with since 0.22.0. This line still
        # read `engine` after the rename, so every restore step ran and then failed on its own
        # summary - leaving the database it had just restored WITH NORECOVERY in RESTORING.
        return data, f"{data['db_type']}: {what} {len(applied) or 1} {level} backup(s)."

    if operation == "restore-key":
        from dbabrain.common.restorekey import import_key

        data = import_key(request)
        if data.get("db_type") == "oracle":
            where = data.get("keystore_location")
            if data.get("dry_run"):
                return data, f"Oracle keystore: would place {len(data.get('copied') or [])} file(s) in {where}."
            return data, (f"Oracle keystore in {where}: " + ("in effect from the next start"
                          if data.get("pending_restart") else f"{data.get('status')} ({data.get('wallet_type')}), "
                          f"{len(data.get('key_ids') or [])} key(s) readable") + ".")
        what = ("would import" if data.get("dry_run") else "imported" if data.get("imported")
                else "already present - nothing changed")
        return data, f"Certificate {data['certificate_name']} {what}."

    if operation == "restore-metadata":
        from dbabrain.common.restoremetadata import replay

        data = replay(request)
        return data, f"{len(data.get('applied') or [])} metadata file(s) applied."

    from dbabrain.common.verifyrestore import verify

    data = verify(request)
    if not data["failed"]:
        return data, f"{data['checked']} database(s) usable."
    # Each unusable database says why (2.2): the store's PIT drill of 2026-12-16 failed at step 8 as
    # "1 database(s) checked, 1 not usable." while its row said pg_amcheck was stopped at 3600 s - a limit, not
    # a broken database - and nobody reading the alert could tell the two apart.
    why = "; ".join(f"{row.get('database_name')}: {row.get('detail')}" for row in data.get("databases") or []
                    if not row.get("ok"))
    return data, f"{data['checked']} database(s) checked, {data['failed']} not usable - {why[:700]}."


