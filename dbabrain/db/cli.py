"""CLI for the dbabrain runtime store: provision the PostgreSQL store and migrate SQLite into it.

    # 1. inspect what the store declaration resolves to
    python -m dbabrain.db.cli store-info

    # 2. create the database + schema on the PostgreSQL primary (idempotent)
    python -m dbabrain.db.cli create-store-database --key-base64 <K>

    # 3. dry-run the migration: prints the DDL and the row count per table, writes nothing
    python -m dbabrain.db.cli migrate-sqlite-to-postgres --key-base64 <K> --dry-run

    # 4. migrate for real, then verify
    python -m dbabrain.db.cli migrate-sqlite-to-postgres --key-base64 <K>
    python -m dbabrain.db.cli verify-migration --key-base64 <K>

Every command reads the PostgreSQL target from ``data/store_config.json`` even while
``backend`` is still ``sqlite``: the point is to build and check the new store before flipping
the switch. The SQLite source defaults to the store the config resolves to, which on the worker
is the worker's own file — run these inside the worker container so both databases are local:

    python -m dbabrain.control.cli worker-run --key-base64 <K> -- \
        python -m dbabrain.db.cli migrate-sqlite-to-postgres --key-base64 <K>
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys
from pathlib import Path

from dbabrain.lib import json_io, report_settings, response, secret_text
from dbabrain.lib.timezone import display_now
# One request parser for the whole tool. The JSON-object contract is `common`'s to define; this
# module is a caller of it, not a second implementation — two would drift on `@file` and stdin.
from dbabrain.lib import data_sources
from dbabrain.lib.json_io import read_json_request_answered
from dbabrain.lib.config import DEFAULT_CONFIG_PATH, load_config, resolve_config_path
from dbabrain.lib.stdout_lines import line_by_line
from dbabrain.db import declaration
from dbabrain.db import postgres_store
from dbabrain.db import sqlite_to_postgres as migration
from dbabrain.db.store import SCHEMA_ROW
from dbabrain.db.schema_export import export_sqlite_schema


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="dbabrain runtime store: PostgreSQL provisioning and SQLite migration.",
    )
    parser.add_argument("--config", default=None, help="Path to config JSON.")
    subparsers = parser.add_subparsers(dest="command")

    info = subparsers.add_parser(
        "store-info", help="Show the resolved store declaration (backend, connection, paths).")
    info.set_defaults(handler=_handle_store_info)

    use = subparsers.add_parser(
        "use-store",
        help="Point this node at sqlite or postgresql, in data/store_config.json.")
    use.add_argument("backend", choices=list(declaration.SWITCHABLE_BACKENDS),
                     help="Which backend this node writes to from now on.")
    use.add_argument("--sqlite-path", default=None,
                     help="Where the sqlite file lives (default: keep what the file already names).")
    # Re-pointing the postgresql block, so moving a node onto a named store is this command rather
    # than a hand-edit of store_config.json. `--schema` is the one that matters most: it is how a
    # node gets its OWN store on a server that already holds somebody else's.
    use.add_argument("--host", default=None, help="PostgreSQL host to write to.")
    use.add_argument("--port", default=None, type=int, help="PostgreSQL port (default: unchanged).")
    use.add_argument("--database-name", "--database", dest="database_name", default=None,
                     help="Database name on that server (--database is the old spelling).")
    use.add_argument("--schema", default=None,
                     help="Schema inside that database. Its own schema is how a node shares a "
                          "server without sharing a store.")
    use.add_argument("--username", default=None, help="Login for that store.")
    use.add_argument("--password-ref", "--password_ref", dest="password_ref", default=None,
                     help="Name of the secret holding that login's password (never the password).")
    use.add_argument("--dry-run", action="store_true",
                     help="Print the declaration that would be written, and write nothing.")
    use.set_defaults(handler=_handle_use_store)

    init = subparsers.add_parser(
        "init",
        help="Create/upgrade the store schema on the ACTIVE backend (sqlite or postgresql).")
    _add_secret_args(init)
    init.set_defaults(handler=_handle_init)

    check = subparsers.add_parser(
        "check",
        help="Connect to the ACTIVE backend and report tables, schema version and row counts.")
    _add_secret_args(check)
    check.add_argument("--counts", action="store_true", help="Also count rows per table.")
    check.set_defaults(handler=_handle_check)

    build_index = subparsers.add_parser(
        "build-index",
        help="Build one index the code declares, on a live store, without holding its table's writes "
             "(CONCURRENTLY on PostgreSQL). Reports first; --apply builds it and reads its validity back.")
    _add_secret_args(build_index)
    build_index.add_argument("--name", required=True, help="The index, as `check` names it.")
    build_index.add_argument("--apply", action="store_true",
                             help="Build it (an INVALID one is dropped and rebuilt). Without it this only reads.")
    build_index.set_defaults(handler=_handle_build_index)

    retire_index = subparsers.add_parser(
        "retire-index",
        help="Drop one index the code retired (index_check.RETIRED), on a live store, without holding its "
             "table's writes (CONCURRENTLY on PostgreSQL). Reports first; --apply drops it.")
    _add_secret_args(retire_index)
    retire_index.add_argument("--name", required=True, help="The index, as `check` names it under RETIRED.")
    retire_index.add_argument("--apply", action="store_true", help="Drop it. Without it this only reads.")
    retire_index.set_defaults(handler=_handle_retire_index)

    statuses = subparsers.add_parser(
        "metric-statuses",
        help="Rewrite metric_results status words this version does not store (WARN -> WARNING, none -> NO_DATA, "
             "any other word -> ERROR) - what the start refuses before it adds the status CHECK. Reports first "
             "(each word, its rows, what it becomes); --apply rewrites them.")
    _add_secret_args(statuses)
    statuses.add_argument("--apply", action="store_true",
                          help="Rewrite them, one UPDATE per word. Without it this only reads.")
    statuses.set_defaults(handler=_handle_metric_statuses)

    widen = subparsers.add_parser(
        "widen-catalog-check",
        help="Replace one backup catalog CHECK the start refused (a list that grew, or a column CHECK of catalog "
             "version 1) with this version's, or drop a NOT NULL it no longer holds (<table>_<column>_not_null), "
             "on PostgreSQL. Reports first (both texts); --apply drops and adds it in one transaction.")
    _add_secret_args(widen)
    widen.add_argument("--name", required=True, help="The constraint, as the start named it.")
    widen.add_argument("--apply", action="store_true",
                       help="Drop it and add this version's, in one transaction. Without it this only reads.")
    widen.set_defaults(handler=_handle_widen_catalog_check)

    steps = subparsers.add_parser(
        "store-steps",
        help="What this version's start would refuse in the store, each with the command that takes it - read only, for "
             "before a switch. Exit 3 when there is any. --apply takes those a command takes, unless one is for a hand.")
    _add_secret_args(steps)
    steps.add_argument("--apply", action="store_true", help="Take them. Without it this only reads.")
    steps.set_defaults(handler=_handle_store_steps)

    keys = subparsers.add_parser(
        "archive-keys",
        help="Give job_runs_history and metric_results_archive their primary keys on a store made "
             "before 0.24.0. Reports first; --apply adds a key only where the report is clean.")
    _add_secret_args(keys)
    keys.add_argument("--apply", action="store_true",
                      help="Add the keys. Without it this only reads: rows, missing ids, duplicate ids.")
    keys.set_defaults(handler=_handle_archive_keys)

    types = subparsers.add_parser(
        "migrate-types",
        help="Move a PostgreSQL store made before 2.0.0 onto typed columns (timestamptz, boolean, "
             "numeric, varchar, json). Reports first; --apply moves it, every writer stopped.")
    _add_secret_args(types)
    types.add_argument("--apply", action="store_true",
                       help="Move it. Without it this only reads: what changes, and what would not convert.")
    types.add_argument("--into", default="",
                       help="Copy the store into this new schema, made typed, instead of moving it in place; "
                            "the store's own schema is left as it was (the way back). Point the store at it after.")
    types.add_argument("--replace", action="store_true",
                       help="With --into: drop that schema first when it already holds tables.")
    types.set_defaults(handler=_handle_migrate_types)

    create = subparsers.add_parser(
        "create-store-database",
        help="Create the dbabrain store database + schema on the PostgreSQL primary (idempotent).")
    _add_secret_args(create)
    create.add_argument("--dry-run", action="store_true",
                        help="Report what would be created without creating it.")
    create.add_argument("--allow-standby", action="store_true",
                        help="Do not refuse when the target is a read-only standby (not recommended).")
    create.set_defaults(handler=_handle_create_store_database)

    app = subparsers.add_parser(
        "create-app-login",
        help="Give another tool its own login and schema in the store's database (idempotent).")
    _add_secret_args(app)
    app.add_argument("--role", required=True, help="The login to create, e.g. another_app.")
    app.add_argument("--schema", required=True, help="Its own schema (never the store's or public).")
    app.add_argument("--role-password-file", required=True,
                     help="A JSON file holding the login's password - it never goes on a command line.")
    app.add_argument("--role-password-ref", required=True,
                     help="The key in that file whose value is the password.")
    app.add_argument("--reset-password", action="store_true",
                     help="Set the password of a role that already exists (left alone otherwise).")
    app.add_argument("--dry-run", action="store_true",
                     help="Print the statements without running them.")
    app.add_argument("--allow-standby", action="store_true",
                     help="Do not refuse when the target is a read-only standby (not recommended).")
    app.set_defaults(handler=_handle_create_app_login)

    mig = subparsers.add_parser(
        "migrate-sqlite-to-postgres",
        help="Copy the SQLite runtime store into the PostgreSQL store database.")
    _add_secret_args(mig)
    _add_source_args(mig)
    mig.add_argument("--dry-run", action="store_true",
                     help="Print the generated DDL and per-table row counts; write nothing.")
    mig.add_argument("--only-tables", nargs="+", default=(),
                     help="Migrate just these tables (use to resume an interrupted run).")
    mig.add_argument("--exclude-tables", nargs="+", default=(),
                     help="Migrate everything except these tables.")
    mig.add_argument("--batch-rows", type=int, default=migration.DEFAULT_BATCH_ROWS,
                     help=f"Rows per COPY batch (default {migration.DEFAULT_BATCH_ROWS}).")
    mig.add_argument("--delta", action="store_true",
                     help="Bring the target up to date instead of reloading it: small tables are "
                          "reloaded whole, larger ones get rows above the target's max id appended "
                          "plus a re-sync of the recent window. Use after an earlier full migration.")
    mig.add_argument("--reload-under", type=int, default=migration.DEFAULT_RELOAD_UNDER_ROWS,
                     help="Delta mode: reload tables with at most this many rows whole "
                          f"(default {migration.DEFAULT_RELOAD_UNDER_ROWS}).")
    mig.add_argument("--resync-days", type=int, default=migration.DEFAULT_RESYNC_DAYS,
                     help="Delta mode: also re-sync rows newer than this many days on large tables, "
                          f"where UPDATEs land (default {migration.DEFAULT_RESYNC_DAYS}; 0 disables).")
    mig.add_argument("--skip-data", action="store_true",
                     help="Do not copy rows; only create tables and then build indexes, foreign "
                          "keys and identity sequences. Use to resume a run that finished copying "
                          "and then failed during the index phase.")
    mig.add_argument("--skip-indexes", action="store_true",
                     help="Do not build indexes. Use when loading tables in several passes; "
                          "run once more without it at the end.")
    mig.add_argument("--skip-foreign-keys", action="store_true",
                     help="Do not add foreign keys.")
    mig.add_argument("--show-ddl", action="store_true", help="Print the DDL that was executed.")
    mig.set_defaults(handler=_handle_migrate)

    tzc = subparsers.add_parser(
        "timezone",
        help="Which clock each node runs on: record this one, and list the cluster.")
    _add_secret_args(tzc)
    tzc.add_argument("--set", dest="set_timezone", metavar="ZONE",
                     help="Write this zone into config.json - an IANA name (UTC, "
                          "Europe/Berlin) - and report the clock it resolves to.")
    tzc.add_argument("--record", action="store_true",
                     help="Upsert this node's row in runtime_nodes.")
    tzc.add_argument("--list", dest="list_nodes", action="store_true",
                     help="Read back every node that has reported.")
    tzc.add_argument("--format", choices=("json", "txt"), default="json",
                     help="txt prints the chat listing and nothing else; json (default) the envelope.")
    # The request `common.cli timezone` took until 0.24.0 - `{"format": "txt"}` - so a command line
    # `upgrade-config` pointed here from there (moved-commands) runs unchanged.
    # ...and with `--config` after the command, where that line put it. SUPPRESS keeps the top-level
    # --config when this one is not given.
    tzc.add_argument("--config", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    tzc.add_argument("request", nargs="?", default="",
                     help='Optional JSON object: {"format": "txt", "record": true, "list": true, "set": "UTC"}.')
    tzc.set_defaults(handler=_handle_timezone)

    aidx = subparsers.add_parser(
        "archive-index",
        help="Build metric_results_archive's (server_id, metric_code, collected_at) index and the "
             "metric_results_all view on a store made before 2.88.13 - CONCURRENTLY on PostgreSQL, so writes go on. "
             "Reports first; --apply builds.")
    _add_secret_args(aidx)
    aidx.add_argument("--apply", action="store_true", help="Build them. Without it this only reads.")
    aidx.set_defaults(handler=_handle_archive_index)

    vcons = subparsers.add_parser(
        "validate-constraints",
        help="Prove the rows already in a table against the foreign keys and CHECKs the upgrade added NOT VALID "
             "- one at a time, reads and writes go on; it reads the whole table, so in a quiet hour. "
             "Lists first; --apply validates.")
    _add_secret_args(vcons)
    vcons.add_argument("--name", default="",
                       help="Only this constraint - also one added NOT VALID on purpose, which is otherwise left alone.")
    vcons.add_argument("--apply", action="store_true", help="Validate them. Without it this only reads.")
    vcons.set_defaults(handler=_handle_validate_constraints)

    # The two reads of the runtime store MCP has had since 0.38 (store-schema, store-query), on the command
    # line too: an agent working through the CLI is asked history questions, and the CLI had no way to the
    # store's rows but the ready-made reports. Same module, same limits (data/mcp_tools.json).
    sschema = subparsers.add_parser(
        "store-schema", help="The runtime store's tables and columns - or one table's columns with their types.")
    _add_secret_args(sschema)
    sschema.add_argument("request", nargs="?", default="{}",
                         help='Optional JSON object, @file or -: {"table": "metric_results"}.')
    sschema.set_defaults(handler=_handle_store_schema)

    squery = subparsers.add_parser(
        "store-query", help="One read-only SELECT on the runtime store, always rolled back (rows capped, timed out).")
    _add_secret_args(squery)
    squery.add_argument("request", nargs="?", default="",
                        help='JSON object, @file or -: {"sql": "SELECT ...", "max_rows": 200}.')
    squery.set_defaults(handler=_handle_store_query)

    ssessions = subparsers.add_parser(
        "store-sessions",
        help="The store's client sessions, each named by the dbabrain app and process behind it, beside the running "
             "job_runs (PostgreSQL store). Reads only.")
    _add_secret_args(ssessions)
    ssessions.add_argument("--app", default="", help="Only this app's sessions (metrics, reports, ...).")
    ssessions.add_argument("--all", dest="all_sessions", action="store_true",
                           help="Also the sessions that are not dbabrain's (other applications on the same database).")
    ssessions.set_defaults(handler=_handle_store_sessions)

    scancel = subparsers.add_parser(
        "cancel-session",
        help="Cancel one of dbabrain's own store sessions by its backend pid (store-sessions names it): its "
             "statement stops, the process sees an error. --terminate closes the connection instead.")
    _add_secret_args(scancel)
    scancel.add_argument("--backend-pid", dest="backend_pid", type=int, required=True)
    scancel.add_argument("--terminate", action="store_true",
                         help="pg_terminate_backend: for a session a cancel does not stop (idle in transaction).")
    scancel.add_argument("--confirm", default="", help="yes - without it the session is only named.")
    scancel.set_defaults(handler=_handle_cancel_session)

    # 1.0.0: this node's app commands, their last runs and its metric freshness - what the
    # master's `control worker-status` runs in the worker's container (was `jobs.status`, rules R42).
    nst = subparsers.add_parser(
        "node-status", help="This node's app commands, their last runs, and how fresh its metrics are.")
    nst.add_argument("--json", action="store_true", help="Emit JSON instead of a table.")
    nst.add_argument("--no-metrics", action="store_true", help="Skip the metric_results freshness section.")
    nst.set_defaults(handler=_handle_node_status)

    ver = subparsers.add_parser(
        "verify-migration", help="Compare row counts per table between SQLite and PostgreSQL.")
    _add_secret_args(ver)
    _add_source_args(ver)
    ver.set_defaults(handler=_handle_verify)

    snap = subparsers.add_parser(
        "snapshot-sqlite",
        help="Write a transactionally consistent copy of the live SQLite store (VACUUM INTO).")
    snap.add_argument("--sqlite-path", default=None,
                      help="Source store (default: the path the config resolves to).")
    snap.add_argument("--output", required=True, help="Snapshot file to create.")
    snap.set_defaults(handler=_handle_snapshot)

    declared = subparsers.add_parser(
        "report-pages",
        help="The report pages, the first-level blocks of each, in order, and the settings of each block, as the store has them. "
             "Reads only; a build of the pages writes them. Answers JSON.")
    _add_secret_args(declared)
    declared.set_defaults(handler=_handle_report_pages)

    block = subparsers.add_parser(
        "report-block",
        help="Set where a first-level block of a report page stands, or what it is called (report-pages lists them). Yours stands "
             "beside the shipped one: a build and an upgrade leave it. The next build of the pages is drawn by it. Answers JSON.")
    _add_secret_args(block)
    block.add_argument("--page", required=True, help="The page's code: inventory, server_metrics ...")
    block.add_argument("--block", required=True, help="The block's code: refused, incidents ...")
    block.add_argument("--number", type=float, help="Where it stands, the lowest first: 2.5 is between 2 and 3.")
    block.add_argument("--title", help="Its name. The page prints it in the block's heading; of a block without one it is in the store alone.")
    block.add_argument("--shipped", action="store_true", help="Take your number and name back: the shipped ones are in force again.")
    block.set_defaults(handler=_handle_report_block)

    setting = subparsers.add_parser(
        "report-setting",
        help="Set how far back a block of a report page looks, or another of its settings (report-pages lists them). Your value "
             "stands beside the shipped one: a build and an upgrade leave it. The next build of the pages reads it. Answers JSON.")
    _add_secret_args(setting)
    setting.add_argument("--page", required=True, help="The page's code: inventory, server_metrics ...")
    setting.add_argument("--block", required=True, help="The block's code: refused, incidents ...")
    setting.add_argument("--setting", default=report_settings.PERIOD_SECONDS, choices=sorted(report_settings.NAMES),
                         help="; ".join(f"{name}: {meaning}" for name, (meaning, _least) in report_settings.NAMES.items())
                              + f" (default: {report_settings.PERIOD_SECONDS}).")
    setting.add_argument("--for", dest="subject", default="",
                         help="A metric of the block, or what an alert is (state, event, instant), that gets a value of its own; "
                              "without it, the block as a whole.")
    chosen = setting.add_mutually_exclusive_group(required=True)
    chosen.add_argument("--value", type=float, help="The value.")
    chosen.add_argument("--shipped", action="store_true", help="Take your value back: the shipped one is in force again.")
    setting.set_defaults(handler=_handle_report_setting)

    copy = subparsers.add_parser(
        "backup-store",
        help="Copy the ACTIVE store into a folder before an upgrade, and prove the copy: SQLite by VACUUM INTO and "
             "its own check, PostgreSQL by pg_dump, read back by pg_restore. Answers JSON.")
    _add_secret_args(copy)
    copy.add_argument("--folder", required=True,
                      help="Where the copy goes: a folder that exists, on another disk than the store's.")
    copy.add_argument("--pg-dump", dest="pg_dump", default="",
                      help="PostgreSQL store: the pg_dump to run, when it is not on the PATH. Not older than the server.")
    copy.set_defaults(handler=_handle_backup_store)

    fill = subparsers.add_parser(
        "backfill-from-sqlite",
        help="Carry the history a stand-in node recorded into this store, from a SQLite file "
             "(--source) or from another schema on this PostgreSQL server (--source-schema).")
    source = fill.add_mutually_exclusive_group(required=True)
    source.add_argument("--source",
                        help="The stand-in's SQLite store. Read-only; never written.")
    source.add_argument("--source-schema",
                        help="Another schema on the SAME PostgreSQL server and database as this "
                             "store — a stand-in that was given its own schema rather than its "
                             "own file. Read-only; the session is opened READ ONLY.")
    fill.add_argument("--plan-only", action="store_true",
                      help="Say what would cross, per table, and write nothing.")
    _add_secret_args(fill)
    fill.set_defaults(handler=_handle_backfill)

    exp = subparsers.add_parser(
        "export-sqlite-schema", help="Write the SQLite structure JSON snapshot.")
    exp.add_argument("--output-dir", default="runtime")
    exp.set_defaults(handler=_handle_export_schema)

    return parser


def _add_secret_args(parser: argparse.ArgumentParser) -> None:
    secret_text.add_key_argument(parser)
    parser.add_argument(
        "--password", default=None,
        help="Store password, overriding the secret store. Prefer password_ref + --key/--key-base64; "
             "this exists for provisioning from a machine without the passphrase to hand.")


def _add_source_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--sqlite-path", default=None,
        help="SQLite source (default: the store the config resolves to, i.e. this node's own file).")


def _postgres_target(args):
    """The PostgreSQL store block, plus the resolved SQLite source path."""
    config = load_config(resolve_config_path("db", getattr(args, "config", None)))
    postgres = config.store.postgresql
    if not (postgres.host and postgres.database):
        raise SystemExit(
            "The postgresql block in data/store_config.json has no host/database. Fill it in "
            "before provisioning or migrating."
        )
    sqlite_path = Path(getattr(args, "sqlite_path", None) or config.sqlite_path)
    return config, postgres, sqlite_path


def _resolved_key(args) -> str | None:
    return secret_text.resolve_cli_key(getattr(args, "key", None), getattr(args, "key_base64", None))


def _handle_use_store(args) -> int:
    """Switch the store this node writes to — the last hand-edit in moving an estate.

    ``store_config.json`` travels inside a config bundle, so `import-data` faithfully points a
    machine that has never run at the store the bundle came from: in practice the shared
    production one. Every procedure that stands up a node therefore ended with "now edit
    store_config.json and change backend to sqlite", which is a step in prose on the one path
    where forgetting it writes an unproven node's rows into the record every other node shares.

    Prints the resolved connection afterwards rather than only saying "done": the mistake this
    command exists to prevent is *believing* a node is on its own file, so the answer has to be
    the connection string, not an acknowledgement.
    """
    config_path = resolve_config_path("db", args.config)
    config = load_config(config_path)
    declared = config.store.config_file
    if not declared:
        print("ERROR: this config has no data/store_config.json to switch - the store is the "
              "legacy config.json sqlite_path. Create the declaration first (dbabrain init).",
              file=sys.stderr)
        return 2
    path = Path(declared)
    text = path.read_text(encoding="utf-8-sig")
    raw = json.loads(text)
    postgres = {name: getattr(args, name, None)
                for name in declaration.POSTGRES_TARGET_FIELDS
                if getattr(args, name, None) is not None}
    if postgres and args.backend == "sqlite":
        print("ERROR: this call selects sqlite, and "
              + ", ".join(declaration.POSTGRES_TARGET_FIELDS[name] for name in postgres)
              + " describes a postgresql store. Nothing written.", file=sys.stderr)
        return 2
    try:
        updated = declaration.switch_backend(raw, args.backend, sqlite_path=args.sqlite_path,
                                             postgres=postgres)
    except declaration.StoreDeclarationError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    # "switched postgresql -> postgresql" is not what happened when only the target moved, and a
    # node being re-pointed from one schema to another is exactly when the operator needs to read
    # the line and believe it.
    moved = (declaration.redact(raw).get("postgresql")
             != declaration.redact(updated).get("postgresql"))
    switching = raw.get("backend") != updated.get("backend")
    done = (f"switched {raw.get('backend')} -> {updated['backend']}" if switching
            else f"re-pointed the {updated['backend']} store")
    would = (f"switch {raw.get('backend')} -> {updated['backend']}" if switching
             else f"re-point the {updated['backend']} store")
    if raw.get("backend") == updated.get("backend") and raw == updated:
        print(f"already on {updated['backend']}; nothing written.")
    elif args.dry_run:
        print(f"--dry-run: would {would} in {path}")
        if moved:
            print(f"--dry-run: postgresql target would become "
                  f"{declaration.redact(updated)['postgresql'].get('connection_string') or ''}")
        return 0
    else:
        # The file carries long explanatory notes as keys; write it back at its own indent so the
        # diff is the backend line and nothing else.
        indent = 2
        for line in text.splitlines():
            stripped = line.lstrip(" ")
            if stripped.startswith('"') and line != stripped:
                indent = len(line) - len(stripped)
                break
        # Atomic: a half-written store declaration is a node that cannot
        # find its own store on the next start.
        json_io.atomic_write_text(path, json.dumps(updated, ensure_ascii=False, indent=indent) + chr(10))
        print(f"{done} in {path}")

    after = load_config(config_path)
    print(f"backend            : {after.store.backend}")
    print(f"active connection  : {after.store.connection_string}")
    return 0


def _handle_build_index(args) -> int:
    """``build-index`` - one declared index built on a live store (2.1).

    On 2026-12-08 the index whose absence stopped every metric for 15 minutes was built with a Python
    one-liner opening the store with its own login: ``store-query`` is read-only, rightly, and there was
    no tool path for maintenance DDL. Only an index the code declares is built, with the code's own
    statement - never a hand-written one - so the next upgrade's ``IF NOT EXISTS`` finds it and agrees.
    """
    from dbabrain.db import index_check

    _config, target = _active_target(args)
    try:
        table, statement = index_check.declared_statement(args.name)
    except index_check.IndexNotDeclared as exc:
        from dbabrain.db import metric_store

        # The archive's history index is built by its own command, which also puts the view over it.
        also = (" - the archive's history index is built by archive-index"
                if args.name.lower() == metric_store.ARCHIVE_HISTORY_INDEX else "")
        print(f"ERROR: {exc}{also}")
        return 2
    name = args.name.lower()
    with target.connect() as conn:
        state = index_check.index_state(conn, name, sqlite=target.is_sqlite)
        size = ""
        if not target.is_sqlite:
            row = conn.execute("SELECT pg_size_pretty(pg_total_relation_size(to_regclass(?))) AS size",
                               (table,)).fetchone()
            size = str(row["size"] or "") if row else ""
        conn.rollback()
    print(f"index {name} on {table}: {state.upper() if state == 'invalid' else state}")
    print(f"statement: {statement}")
    if size:
        # Disk room: an index needs up to about its columns' share of the table, and PostgreSQL cannot say
        # the host's free space - read it there (df) before --apply; a build that fills the disk stops the store.
        print(f"table {table}: {size} with its indexes - check the store host's free disk (df) before --apply")
    if state == "present":
        return 0
    if not args.apply:
        print("Run again with --apply to build it" + ("" if target.is_sqlite else " (CONCURRENTLY: writes go on)."))
        return 0
    with target.connect() as conn:
        if not target.is_sqlite:
            # CONCURRENTLY cannot run inside a transaction block.
            conn.raw.autocommit = True
        if state == "invalid":
            conn.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
        conn.execute(statement if target.is_sqlite else index_check.concurrently(statement))
        if target.is_sqlite:
            conn.commit()
        after = index_check.index_state(conn, name, sqlite=target.is_sqlite)
    print(f"index {name}: {after if after != 'invalid' else 'INVALID after the build - see the store log'}")
    return 0 if after == "present" else 1


def _handle_retire_index(args) -> int:
    """``retire-index`` - one index the code no longer declares, dropped on a live store (2.2).

    The counterpart of ``build-index``: only a name in ``index_check.RETIRED`` - never a declared index, never one
    a hand made - and on PostgreSQL ``DROP INDEX CONCURRENTLY``, so the writes to its table go on: a plain DROP
    waits for every query on the table and holds every write behind it (``metric_results`` is written every
    minute). A store that never had it, or dropped it already, is told so.
    """
    from dbabrain.db import index_check

    name = str(args.name or "").strip().lower()
    if name not in index_check.RETIRED:
        print(f"ERROR: {name} is not retired by the code - retire-index drops only "
              f"{', '.join(sorted(index_check.RETIRED))}")
        return 2
    table, why = index_check.RETIRED[name]
    _config, target = _active_target(args)
    with target.connect() as conn:
        state = index_check.index_state(conn, name, sqlite=target.is_sqlite)
        conn.rollback()
    print(f"index {name} on {table}: {'not there' if state == 'missing' else state} - retired: {why}")
    if state == "missing":
        return 0
    if not args.apply:
        print("Run again with --apply to drop it" + ("" if target.is_sqlite else " (CONCURRENTLY: writes go on)."))
        return 0
    with target.connect() as conn:
        if target.is_sqlite:
            conn.execute(f"DROP INDEX IF EXISTS {name}")
            conn.commit()
        else:
            # CONCURRENTLY cannot run inside a transaction block.
            conn.raw.autocommit = True
            conn.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
        after = index_check.index_state(conn, name, sqlite=target.is_sqlite)
    print(f"index {name}: {'dropped' if after == 'missing' else after + ' - not dropped, see the store log'}")
    return 0 if after == "missing" else 1


def _handle_metric_statuses(args) -> int:
    """``metric-statuses`` - the old status words of ``metric_results`` rewritten, by the operator (2.3).

    Until 2.3 the start rewrote them itself before it added ``ck_metric_results_status``; now it refuses and names
    this command. The plan reads each word outside this version's vocabulary, how many rows hold it and the word
    it becomes (``metric_store.status_rewrites``); ``--apply`` rewrites them in one transaction and answers how
    many rows each changed. The next start adds the CHECK. The archive is not touched (nothing writes its rows).
    A SQLite store has no status CHECK to make room for, so there is nothing to do there."""
    from dbabrain.db import metric_store
    from dbabrain.lib import response

    _config, target = _active_target(args)
    if target.is_sqlite:
        response.emit(response.ok("metric-statuses", message="sqlite: no status CHECK is added, nothing to rewrite",
                                  data={"backend": "sqlite", "applied": False, "rewrites": []}))
        return 0
    with target.connect() as conn:
        rewrites = metric_store.status_rewrites(conn)
        conn.rollback()
        if args.apply and rewrites:
            try:
                rewrites = metric_store.rewrite_statuses(conn, rewrites)
                conn.commit()
            except Exception as exc:  # noqa: BLE001 - rolled back whole and named; nothing was changed.
                conn.rollback()
                response.emit(response.fail("metric-statuses", f"rolled back, nothing changed: {exc}"))
                return 1
    said = "; ".join(f"{item['from'] if item['from'] is not None else '(no status)'} -> {item['to']}: "
                     f"{item.get('changed', item['rows'])} row(s)" for item in rewrites)
    if not rewrites:
        message = "every metric_results status is one this version stores - nothing to rewrite"
    elif args.apply:
        message = f"rewrote {said}; start again: the start adds {metric_store.STATUS_CHECK}"
    else:
        message = f"would rewrite {said}; run again with --apply to rewrite them"
    response.emit(response.ok("metric-statuses", message=message, data={
        "backend": target.store.backend, "applied": bool(args.apply and rewrites), "rewrites": rewrites}))
    return 0


def _handle_widen_catalog_check(args) -> int:
    """``widen-catalog-check`` - one backup catalog CHECK replaced by this version's, by the operator (2.3).

    Built as ``retire-index`` is: the name the start gave, only a CHECK the catalog declares (or its catalog version
    1 column CHECK) - never another constraint - and a plan first. Since 2.3 the start no longer drops a CHECK whose
    list grew (a new file type, a new run action): it refuses, naming it. This shows the text the store holds and
    this version's; ``--apply`` drops the one and adds the other in ONE transaction, so the table is never without
    its rule, and a row the new CHECK refuses rolls the whole change back. PostgreSQL only: a SQLite table cannot
    change a constraint in place. Catalog schema 21 adds ``catalog_corrections_old_value_not_null``: a NOT
    NULL the version no longer holds, dropped on its column and nothing added (``backup_catalog.RELAXED_COLUMNS``)."""
    from dbabrain.db import backup_catalog
    from dbabrain.lib import response

    name = str(args.name or "").strip().lower()
    _config, target = _active_target(args)
    if target.is_sqlite:
        response.emit(response.fail("widen-catalog-check", "sqlite: a table constraint cannot be changed in place - "
                                    "this command is for a PostgreSQL store"))
        return 2
    with target.connect() as conn:
        try:
            change = backup_catalog.check_change_plan(conn, name)
        except ValueError as exc:
            conn.rollback()
            response.emit(response.fail("widen-catalog-check", str(exc)))
            return 2
        conn.rollback()
        nothing = not change["drops"] and change["add"] is None
        if args.apply and not nothing:
            try:
                change = backup_catalog.change_check(conn, change)
            except Exception as exc:  # noqa: BLE001 - rolled back whole and named; the table keeps its CHECK.
                response.emit(response.fail("widen-catalog-check",
                                            f"rolled back, {change['table']} keeps what it had: {exc}"))
                return 1
    dropped = ", ".join(f"{drop['constraint']} ({drop['definition']})" for drop in change["drops"]) or "nothing"
    added = (f"{change['add']['constraint']} ({change['add']['definition']}"
             f"{' NOT VALID' if change['add']['not_valid'] else ''})") if change["add"] else "nothing"
    if nothing:
        message = f"{change['table']}.{change['catalog_constraint']} is {change['state']} - nothing to change"
    elif args.apply:
        message = f"{change['table']}: dropped {dropped}; added {added} - in one transaction"
    else:
        message = f"{change['table']}: would drop {dropped}; would add {added}. Run again with --apply"
    response.emit(response.ok("widen-catalog-check", message=message,
                              data={"backend": "postgresql", "applied": bool(args.apply and not nothing), **change}))
    return 0


def _handle_store_steps(args) -> int:
    """``store-steps`` - the operator's steps this version's start would stop for, read before anything is stopped.
    Exit 0 when there is none left, 3 when there is, 1 when a step failed (that step rolled back)."""
    from dbabrain.db import store_steps
    from dbabrain.lib import response

    _config, target = _active_target(args)
    backend = target.store.backend
    taken: list[dict] = []
    with target.connect() as conn:
        steps = store_steps.pending(conn, backend=backend)
        conn.rollback()
        if args.apply and steps:
            try:
                taken = store_steps.apply(conn, steps)
            except ValueError as exc:
                response.emit(response.fail("store-steps", str(exc)))
                return 3
            except Exception as exc:  # noqa: BLE001 - the step that failed is rolled back; what is left is read again.
                conn.rollback()
                left = [step["command"] for step in store_steps.pending(conn, backend=backend)]
                conn.rollback()
                response.emit(response.fail("store-steps", f"{exc} - still to take: {'; '.join(left)}"))
                return 1
            steps = store_steps.pending(conn, backend=backend)
            conn.rollback()
    said = [{key: step[key] for key in ("table", "found", "command", "by")} for step in steps]
    message = ("; ".join(f"{step['found']}: {step['command']}" for step in said) if said
               else f"{len(taken)} step(s) taken, none left" if taken else "nothing to do before this version starts")
    response.emit(response.ok("store-steps", message=message, data={
        "backend": backend, "applied": bool(taken), "taken": [step["command"] for step in taken], "steps": said}))
    return 3 if said else 0


def validated_later() -> set[str]:
    """The constraints the upgrade adds NOT VALID to be proven later: every key of ``store_keys`` and the metric
    status CHECK. A rule added NOT VALID on purpose - held for new rows, never over the rows before it (the
    copy size rule, the run durations) - is not among them: validating it would read a whole table to fail."""
    from dbabrain.db import metric_store, store_keys

    return {key.name for key in store_keys.FOREIGN_KEYS} | {metric_store.STATUS_CHECK}


def _handle_validate_constraints(args) -> int:
    """``validate-constraints`` - prove the rows a key or CHECK added ``NOT VALID`` found (2.1).

    The rule: *add the FK / CHECK to the big tables without holding them long - NOT VALID, then VALIDATE
    later.* The upgrade adds them NOT VALID (``store_keys.hold_foreign_keys``, the status CHECK): new rows
    are held at once, the 27 million already in ``metric_results`` are not read - that read would hold the
    upgrade, and every daemon process behind its schema lock, for minutes. This reads them, one constraint at
    a time and each in its own transaction: ``VALIDATE CONSTRAINT`` takes a lock that lets reads and writes
    go on, but it reads the whole child table, so in a quiet hour. One whose rows do not all pass stays NOT
    VALID, named with the database's answer, and the others are still tried.
    """
    from dbabrain.db import store_keys

    _config, target = _active_target(args)
    if target.is_sqlite:
        print("SQLite holds a constraint whole from its CREATE TABLE: nothing is NOT VALID.")
        return 0
    with target.connect() as conn:
        pending = store_keys.not_valid(conn)
        conn.rollback()
    wanted = (args.name or "").strip().lower()
    later = validated_later()
    chosen = [row for row in pending if (row["name"] == wanted if wanted else row["name"] in later)]
    for row in chosen:
        print(f"NOT VALID  {row['name']} on {row['table']} ({row['size']}): {row['definition']}")
    left = [row["name"] for row in pending if row not in chosen and not wanted]
    if left:
        print(f"also NOT VALID, on purpose - left alone unless named with --name: {', '.join(left)}")
    if not chosen:
        print(f"{wanted}: not a NOT VALID constraint here" if wanted else "every constraint the upgrade added is valid")
        return 0
    if not args.apply:
        print("Run again with --apply to validate them, one at a time (reads and writes go on; each reads its "
              "whole table - a quiet hour).")
        return 0
    failed = 0
    for row in chosen:
        with target.connect() as conn:
            try:
                conn.execute(f"ALTER TABLE {row['table']} VALIDATE CONSTRAINT {row['name']}")
                conn.commit()
                print(f"VALID      {row['name']}")
            except Exception as exc:  # noqa: BLE001 - one whose rows fail leaves the rest to be tried
                conn.rollback()
                failed += 1
                print(f"FAILED     {row['name']}: {str(exc).splitlines()[0]}")
    return 1 if failed else 0


def _handle_archive_index(args) -> int:
    """The archive index a history read needs, built without holding the table.

    The schema's own ``CREATE INDEX`` would hold every write to a 50 M-row archive while it builds, with the
    schema lock taken - every daemon process starting meanwhile would wait. Built here first, the upgrade's
    ``IF NOT EXISTS`` finds it and costs nothing."""
    from dbabrain.db import metric_store as M

    _config, target = _active_target(args)
    name = M.ARCHIVE_HISTORY_INDEX
    with target.connect() as conn:
        if target.is_sqlite:
            present = conn.execute("SELECT COUNT(*) AS n FROM sqlite_master WHERE type = 'index' AND name = ?",
                                   (name,)).fetchone()["n"]
        else:
            row = conn.execute("SELECT i.indisvalid AS valid FROM pg_class c JOIN pg_index i ON i.indexrelid = c.oid "
                               "JOIN pg_namespace n ON n.oid = c.relnamespace "
                               "WHERE c.relname = ? AND n.nspname = current_schema()", (name,)).fetchone()
            present = 0 if row is None else (1 if row["valid"] else -1)
        conn.rollback()
    state = {1: "present", 0: "missing", -1: "INVALID (a build that was stopped - --apply drops and rebuilds it)"}[present]
    print(f"index {name}: {state}")
    if not args.apply:
        if present != 1:
            print("Run again with --apply to build it" + ("" if target.is_sqlite else " (CONCURRENTLY: writes go on)."))
        return 0
    with target.connect() as conn:
        if not target.is_sqlite:
            # CONCURRENTLY cannot run inside a transaction block.
            conn.raw.autocommit = True
        if present == -1:
            conn.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
        if present != 1:
            how = "" if target.is_sqlite else "CONCURRENTLY "
            conn.execute(f"CREATE INDEX {how}IF NOT EXISTS {name} "
                         f"ON metric_results_archive({M.ARCHIVE_HISTORY_INDEX_COLUMNS})")
            print(f"index {name}: built")
        conn.execute(M.history_view_sql(sqlite=target.is_sqlite))
        if target.is_sqlite:
            conn.commit()
    print(f"view {M.HISTORY_VIEW}: in place")
    return 0


def _store_read_settings() -> tuple[int, int, tuple[str, ...]]:
    """(max rows, timeout seconds, blocked tables): the node's data/mcp_tools.json, else the shipped one - the
    limits an MCP agent has, so the two ways to the store answer alike."""
    from dbabrain.lib import mcp_tools
    from dbabrain.lib.json_io import load_json_file
    from dbabrain.lib.paths import DEFAULT_DATA_DIR

    path = DEFAULT_DATA_DIR / mcp_tools.FILE_NAME
    if not path.is_file():
        path = Path(__file__).resolve().parents[1] / "mcp" / "catalogue" / mcp_tools.FILE_NAME
    settings = mcp_tools.parse_mcp_tools(load_json_file(path))
    return settings.store_query_max_rows, settings.store_query_timeout_seconds, settings.store_blocked_tables


def _store_read(args, operation: str) -> int:
    from dbabrain.db.read_only_query import StoreReadRefused, store_query, store_schema
    from dbabrain.lib.read_only_sql import ReadOnlyRefusal

    request, code = read_json_request_answered(args.request or "", operation=operation)
    if request is None:
        return code
    try:
        _config, target = _active_target(args)
        max_rows, timeout, blocked = _store_read_settings()
        if operation == "store-schema":
            data = store_schema(target, table=str(request.get("table") or ""), blocked_tables=blocked)
            message = f"{len(data.get('tables') or {})} table(s)" if "tables" in data else f"table {data['table']}"
        else:
            sql = str(request.get("sql") or "").strip()
            if not sql:
                return response.emit(response.fail(operation, '"sql" is required: one SELECT on the store.'))
            asked = request.get("max_rows") or max_rows
            if isinstance(asked, bool) or not isinstance(asked, int) or asked < 1:
                return response.emit(response.fail(operation, f"max_rows is a whole number, 1 or more; got {asked!r}."))
            data = store_query(target, sql, max_rows=min(asked, max_rows), timeout_seconds=timeout,
                               blocked_tables=blocked)
            message = f"{data.get('row_count', 0)} row(s)" + (", cut at max_rows" if data.get("truncated") else "")
    except (StoreReadRefused, ReadOnlyRefusal) as exc:
        return response.emit(response.fail(operation, str(exc)))
    except Exception as exc:  # noqa: BLE001 - an answer, never a traceback (rules R15)
        return response.emit(response.fail(operation, f"{type(exc).__name__}: {exc}"))
    return response.emit(response.ok(operation, message=message, data=data))


def _handle_store_schema(args) -> int:
    return _store_read(args, "store-schema")


def _session_base(target: "StoreTarget") -> str:  # noqa: F821 - typed by name only
    return str(getattr(target.store.postgresql, "application_name", "") or "dbabrain")


def _handle_store_sessions(args) -> int:
    """``store-sessions`` - which backend is which dbabrain process (2.1)."""
    from dbabrain.db import store_sessions as S
    from dbabrain.lib import response

    _config, target = _active_target(args)
    if target.is_sqlite:
        return response.emit(response.fail("store-sessions", "a SQLite store has no sessions to list"))
    with target.connect() as conn:
        jobs = S.running_jobs(conn)
        sessions = S.store_sessions(conn, base=_session_base(target), running_jobs=jobs)
        conn.rollback()
    # The estate's store database is shared (other projects connect to it too): theirs are counted, listed with --all.
    others = sum(1 for item in sessions if not item["ours"])
    if not args.all_sessions:
        sessions = [item for item in sessions if item["ours"]]
    if args.app:
        sessions = [item for item in sessions if item["app"] == args.app]
    longest = max((int(item["query_seconds"] or 0) for item in sessions if item["state"] == "active"), default=0)
    return response.emit(response.ok(
        "store-sessions",
        message=(f"{len(sessions)} session(s), {sum(1 for item in sessions if item['state'] == 'active')} active "
                 f"(longest statement {longest}s); {len(jobs)} job(s) running"
                 + (f"; {others} other application session(s) not shown (--all)" if others and not args.all_sessions
                    else "")),
        data={"sessions": sessions, "running_jobs": jobs}))


def _handle_cancel_session(args) -> int:
    """``cancel-session`` - stop one of dbabrain's own store sessions, with a typed yes (2.1)."""
    from dbabrain.db import store_sessions as S
    from dbabrain.lib import response

    _config, target = _active_target(args)
    if target.is_sqlite:
        return response.emit(response.fail("cancel-session", "a SQLite store has no sessions to cancel"))
    base = _session_base(target)
    with target.connect() as conn:
        row = conn.execute("SELECT application_name, state, left(coalesce(query, ''), 300) AS query "
                           "FROM pg_stat_activity WHERE pid = ? AND datname = current_database()",
                           (int(args.backend_pid),)).fetchone()
        conn.rollback()
    if row is None:
        return response.emit(response.fail("cancel-session", f"no session with backend pid {args.backend_pid}"))
    if str(args.confirm).strip().lower() != "yes":
        return response.emit(response.fail(
            "cancel-session",
            f"backend {args.backend_pid} is {row['application_name']} ({row['state']}): {row['query'][:120]} - "
            "run again with --confirm yes to " + ("terminate" if args.terminate else "cancel") + " it"))
    conn = target.connect()
    try:
        if hasattr(conn, "raw"):
            conn.raw.autocommit = True
        result = S.stop_session(conn, args.backend_pid, base=base, terminate=bool(args.terminate))
    except S.SessionRefused as exc:
        return response.emit(response.fail("cancel-session", str(exc)))
    finally:
        conn.close()
    return response.emit(response.ok(
        "cancel-session",
        message=(f"{result['action']}({result['backend_pid']}) on {result['application_name']}: "
                 + ("signalled" if result["signalled"] else "not signalled - the session had already gone")),
        data=result))


def _handle_store_query(args) -> int:
    return _store_read(args, "store-query")


def _handle_node_status(args) -> int:
    from dbabrain.db import node_status

    report = node_status.build_status(config_path=args.config, with_metrics=not args.no_metrics,
                                      key=secret_text.resolve_cli_key(getattr(args, "key", None),
                                                                      getattr(args, "key_base64", None)))
    print(node_status.render(report, as_json=args.json))
    return 0


def _handle_store_info(args) -> int:
    config = load_config(resolve_config_path("db", args.config))
    store = config.store
    print(f"backend            : {store.backend}")
    print(f"declared in        : {store.config_file or '(none - legacy config.json sqlite_path)'}")
    print(f"active connection  : {store.connection_string}")
    print(f"sqlite path        : {config.sqlite_path}")
    exists = Path(config.sqlite_path).exists()
    if exists:
        size_mb = Path(config.sqlite_path).stat().st_size / 1048576
        print(f"sqlite file        : present, {size_mb:.1f} MB")
    else:
        print("sqlite file        : missing")
    postgres = store.postgresql
    print(f"postgres target    : {postgres.connection_string or '(not configured)'}")
    print(f"postgres schema    : {postgres.schema or 'public'}")
    print(f"postgres password  : ref={postgres.password_ref or '(none)'}")
    return 0


#: The store's schema is created by eight classes, each owning its own tables. ``init``/``check``
#: drive all of them so neither command has a partial view of the store.
STORE_CLASSES = ("DbaBrainStore", "MetricStore", "SlaStore", "BackupRestoreHistory", "ConfigStore",
                 "WebAuthStore", "RunRequestStore", "BackupCatalogStore")


def _store_classes():
    # All four live below this layer now. Until 2026-08-11 two of them were inside their apps, so
    # composing the schema here meant importing *up* into `sla` and `backup_restore` — the standing
    # exception in tests/tree/test_import_boundaries.py. Moving the two stores into `common` retired it,
    # rather than documenting the inversion a third time.
    from dbabrain.db.backup_catalog import BackupCatalogStore
    from dbabrain.db.backup_restore_history import BackupRestoreHistory
    from dbabrain.db.config_store import ConfigStore
    from dbabrain.db.metric_store import MetricStore
    from dbabrain.db.run_requests import RunRequestStore
    from dbabrain.db.sla_store import SlaStore
    from dbabrain.db.web_auth_store import WebAuthStore
    from dbabrain.db import DbaBrainStore

    return (DbaBrainStore, MetricStore, SlaStore, BackupRestoreHistory, ConfigStore, WebAuthStore,
            RunRequestStore, BackupCatalogStore)


def _code_schema_versions() -> dict[str, int]:
    """``{owner: version}`` this code writes to ``schema_meta`` - every ``record_schema_version`` owner
    (held to the source by tests/db/test_db_check_says_a_schema_marker_ahead_of_the_code.py)."""
    from dbabrain.db import (ai_assist_store, backup_catalog, backup_restore_history, certificate_vault,
                             config_store, flow_steps, lockdown_store, metric_store, report_declaration,
                             repository_encryption_store, run_requests, sla_store, store, web_auth_store)

    return {
        "AiAssistStore": ai_assist_store.AI_SCHEMA_VERSION,
        "BackupCatalogStore": backup_catalog.CATALOG_SCHEMA_VERSION,
        "BackupRestoreHistory": backup_restore_history.HISTORY_SCHEMA_VERSION,
        "CertificateVault": certificate_vault.CERTIFICATE_VAULT_SCHEMA_VERSION,
        "ConfigStore": config_store.CONFIG_SCHEMA_VERSION,
        "LockdownStore": lockdown_store.LOCKDOWN_SCHEMA_VERSION,
        "ReportPagesStore": report_declaration.REPORT_PAGES_SCHEMA_VERSION,
        "MetricStore": metric_store.METRIC_SCHEMA_VERSION,
        "RepositoryEncryptionStore": repository_encryption_store.REPOSITORY_ENCRYPTION_SCHEMA_VERSION,
        "RunRequestStore": run_requests.RUN_REQUEST_SCHEMA_VERSION,
        "SlaStore": sla_store.SLA_SCHEMA_VERSION,
        "WebAuthStore": web_auth_store.WEB_AUTH_SCHEMA_VERSION,
        store.SCHEMA_OWNER: store.SCHEMA_VERSION,
        store.SCHEMA_ROW: store.SCHEMA_VERSION,
        # The revision of the step lists' seed the start last wrote: a marker of its own beside the catalog's.
        flow_steps.SEED_OWNER: int(flow_steps.read_seed()["revision"]),
    }


def _every_store_class():
    """Every store that makes tables: ``init``'s and the ones each make on their first use - what a
    type migration compares the live schema against, so none of their tables is left untyped."""
    from dbabrain.db.ai_assist_store import AiAssistStore
    from dbabrain.db.certificate_vault import CertificateVault
    from dbabrain.db.lockdown_store import LockdownStore
    from dbabrain.db.report_declaration import ReportPagesStore
    from dbabrain.db.repository_encryption_store import RepositoryEncryptionStore

    return _store_classes() + (AiAssistStore, CertificateVault, LockdownStore, ReportPagesStore, RepositoryEncryptionStore)


def _active_target(args):
    """A :class:`StoreTarget` for whichever backend ``data/store_config.json`` declares.

    This is what makes ``init``/``check`` work identically on SQLite and PostgreSQL: the commands
    never name a backend, they use the declared one.
    """
    from dbabrain.db.backend import StoreTarget

    config = load_config(resolve_config_path("db", getattr(args, "config", None)))
    return config, StoreTarget.from_config(
        config, key=_resolved_key(args), password=getattr(args, "password", None)
    )


def _handle_init(args) -> int:
    config, target = _active_target(args)
    print(f"backend: {target.store.backend}")
    print(f"target : {target.store.connection_string}")
    from dbabrain.db import store_backup

    said = store_backup.before_a_move(target, _code_schema_versions())
    if said:
        print(said)
    for store_class in _store_classes():
        # force: 'init' is an explicit build/repair request, so the schema-version guard
        # that makes routine initialize() calls cheap must not skip it.
        store_class(target).initialize(force=True)
        print(f"  {store_class.__name__:24} schema ready")
    print("Store initialized.")
    return 0


def _handle_check(args) -> int:
    config, target = _active_target(args)
    print(f"backend: {target.store.backend}")
    print(f"target : {target.store.connection_string}")
    if target.is_sqlite:
        exists = Path(target.sqlite_path).exists()
        print(f"file   : {'present' if exists else 'MISSING'} ({target.sqlite_path})")
        if not exists:
            print("Store file does not exist yet. Run: python -m dbabrain.db.cli init")
            return 1

    tables = _list_tables(target)
    print(f"tables : {len(tables)}")
    if not tables:
        print("No tables found. Run: python -m dbabrain.db.cli init")
        return 1

    with target.connect() as conn:
        row = conn.execute(
            "SELECT schema_version FROM schema_meta WHERE schema_name = ?", (SCHEMA_ROW,)
        ).fetchone()
        print(f"schema_version: {row['schema_version'] if row else '(unset)'}")
        # Since 2.1: every owner's marker beside this code's version - one ahead of the code was taken as
        # "not current" in silence, and its date named the row's first insert, not the version.
        from dbabrain.db import backend as backend_mod

        stored = {str(item["schema_name"]): int(item["schema_version"])
                  for item in conn.execute("SELECT schema_name, schema_version FROM schema_meta").fetchall()}
        for entry in backend_mod.schema_versions_against_code(stored, _code_schema_versions()):
            if entry["state"] != "current":
                print(f"  schema {entry['owner']}: store {entry['stored']}, this code {entry['code']} - "
                      f"{entry['state']}")
        if args.counts:
            for table in tables:
                # Table names come from the catalog, not from user input.
                count = conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]
                print(f"  {table:34} {count:>12}")
        # Since 2.1: the indexes the code declares, against the live ones - a missing or INVALID one was
        # found on 2026-12-08 only by the 15 minutes every metric stopped for.
        from dbabrain.db import index_check

        live, live_tables = index_check.live_indexes(conn, sqlite=target.is_sqlite)
        report = index_check.compare(index_check.declared_indexes(), live, live_tables)
        conn.rollback()
    print(f"indexes: {report['present']} present, {len(report['missing'])} missing, "
          f"{len(report['invalid'])} invalid, {len(report['table_not_made'])} on tables not made yet")
    for entry in report["missing"]:
        print(f"  MISSING  {entry['index']} on {entry['table']}")
    for entry in report["invalid"]:
        print(f"  INVALID  {entry['index']} on {entry['table']} (a stopped CONCURRENTLY build: never used)")
    # Not a fault - the store works with it - but each costs every write to its table.
    for entry in report["retired"]:
        print(f"  RETIRED  {entry['index']} on {entry['table']} still there ({entry['why']}) - "
              f"drop it with retire-index --name {entry['index']} --apply")
    return 1 if report["missing"] or report["invalid"] else 0


def _handle_archive_keys(args) -> int:
    """``archive-keys`` - the archives' primary keys on an older store, run when the store can take it.

    Never run by an app starting: on the estate's store the archive is 14 million rows, and adding
    a key reads all of it and holds the table while the index builds (``dbabrain/db/archive_keys.py``).
    A table with a missing or duplicated id is left alone and named, and the exit code says so.
    Nothing is deleted (2.3): the extra copies of an id held twice by the same row are
    moved into a kept table, and on SQLite the table as it was stays under a dated name - each ``ready`` table
    names them under ``keeps`` in the plan, and ``--apply`` answers ``kept``; the operator removes them by hand.
    """
    from dbabrain.db import archive_keys
    from dbabrain.db.metric_store import SCHEMA_SQL as METRIC_SCHEMA_SQL
    from dbabrain.db.run_requests import APP_COMMAND_REQUESTS_HISTORY_SQL
    from dbabrain.db.store import SCHEMA_SQL as STORE_SCHEMA_SQL
    from dbabrain.lib import response

    _config, target = _active_target(args)
    backend = target.store.backend
    stamp = archive_keys.stamp_now()
    with target.connect() as conn:
        report = (archive_keys.apply(conn, backend=backend, stamp=stamp, schema_sql={
            "job_runs_history": STORE_SCHEMA_SQL, "metric_results_archive": METRIC_SCHEMA_SQL,
            "app_command_requests_history": APP_COMMAND_REQUESTS_HISTORY_SQL})
            if args.apply else archive_keys.plan(conn, backend=backend, stamp=stamp))
    if args.apply and target.is_sqlite and any(entry["state"] == "keyed-now" for entry in report):
        # A SQLite table is rebuilt to take its key, and its indexes went with the old one.
        for store_class in _store_classes():
            store_class(target).initialize(force=True)
    blocked = [entry["table"] for entry in report if entry["state"] == "blocked"]
    summary = ", ".join(f"{entry['table']}: {entry['state']}" for entry in report)
    kept = [name for entry in report for name in (entry.get("kept") or {}).values()
            if isinstance(name, str) and name.startswith(entry["table"] + "_")]
    would_keep = [name for entry in report if not args.apply for name in (entry.get("keeps") or {}).values() if name]
    if kept:
        summary += f"; kept (remove by hand when no longer wanted): {', '.join(kept)}"
    elif would_keep:
        summary += f"; --apply would keep what it takes out in: {', '.join(would_keep)} (named by the moment it runs)"
    response.emit(response.ok("archive-keys", message=summary, data={
        "backend": backend, "applied": bool(args.apply), "tables": report}))
    return 1 if blocked else 0


def _handle_migrate_types(args) -> int:
    """``migrate-types`` - a PostgreSQL store made before 2.0.0 onto typed columns.

    Never run by an app starting: every changed table is rewritten whole (the estate's store is ~80 GB),
    and the store's writers must be stopped (``dbabrain/db/migrate_types.py``). The exit code is 1 when
    something would not convert, a writer is connected, or a table failed.
    """
    from dbabrain.db import migrate_types
    from dbabrain.db.backup_catalog import restore_moments_to_utc
    from dbabrain.lib import response

    _config, target = _active_target(args)
    if getattr(args, "into", ""):
        report = migrate_types.copy_into(target, args.into, _every_store_class(), apply=bool(args.apply),
                                         replace=bool(args.replace), restore_moments=restore_moments_to_utc)
    else:
        report = migrate_types.run(target, _every_store_class(), apply=bool(args.apply),
                                   restore_moments=restore_moments_to_utc)
    tables = report.get("tables", [])
    changes = sum(len(item["changes"]) for item in tables)
    message = report.get("message") or (
        f"{len(tables)} table(s), {changes} column(s) to change"
        + (f"; would not convert: {report['blocked']}" if report.get("blocked") else "")
        + (f"; connected writers: {len(report['writers'])}" if report.get("writers") else ""))
    response.emit(response.ok("migrate-types", message=message, data=report))
    refused = bool(report.get("blocked")) or (args.apply and not report.get("applied"))
    return 1 if refused else 0


def _list_tables(target) -> list[str]:
    """Table names on the active backend, from whichever catalog it has."""
    with target.connect() as conn:
        if target.is_sqlite:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                "ORDER BY name"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT table_name AS name FROM information_schema.tables "
                "WHERE table_schema = current_schema() ORDER BY table_name"
            ).fetchall()
    return [str(row["name"]) for row in rows]


def _handle_create_store_database(args) -> int:
    _, postgres, _ = _postgres_target(args)
    result = postgres_store.create_store_database(
        postgres,
        key=_resolved_key(args),
        password=args.password,
        dry_run=args.dry_run,
        require_primary=not args.allow_standby,
    )
    print(result.summary())
    if result.server_version:
        print(f"  server: {result.server_version.splitlines()[0]}")
    if not args.dry_run:
        print(f"  connect with: {postgres.connection_string}")
        # Not "then edit store_config.json": that hand-edit is what `use-store` was written to
        # remove, and this line went on prescribing it for eleven days after the command existed.
        # It is the step where forgetting it, or doing it wrong, leaves a node writing somewhere
        # nobody believes it is.
        print("  next: migrate-sqlite-to-postgres, then "
              "'dbabrain db use-store postgresql' to point this node at it")
    return 0


def _handle_create_app_login(args) -> int:
    import json

    _, postgres, _ = _postgres_target(args)
    try:
        document = json.loads(Path(args.role_password_file).read_text(encoding="utf-8-sig"))
        role_password = str(document[args.role_password_ref])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        # from None: the chained traceback could carry the parsed document, password and all.
        raise SystemExit(
            f"Cannot read {args.role_password_ref!r} from {args.role_password_file}: "
            f"{type(exc).__name__}") from None
    result = postgres_store.create_app_login(
        postgres,
        role=args.role,
        schema=args.schema,
        role_password=role_password,
        reset_password=args.reset_password,
        key=_resolved_key(args),
        password=args.password,
        dry_run=args.dry_run,
        require_primary=not args.allow_standby,
    )
    print(result.summary())
    for statement in result.statements:
        print(f"  {statement}")
    return 0


def _handle_migrate(args) -> int:
    _, postgres, sqlite_path = _postgres_target(args)
    result = migration.migrate(
        postgres,
        sqlite_path=sqlite_path,
        key=_resolved_key(args),
        password=args.password,
        only_tables=args.only_tables,
        exclude_tables=args.exclude_tables,
        batch_rows=args.batch_rows,
        dry_run=args.dry_run,
        delta=args.delta,
        reload_under=args.reload_under,
        resync_days=args.resync_days,
        skip_data=args.skip_data,
        skip_indexes=args.skip_indexes,
        skip_foreign_keys=args.skip_foreign_keys,
    )
    if args.dry_run or args.show_ddl:
        for phase in ("tables", "indexes", "foreign_keys"):
            for statement in result.ddl.get(phase, []):
                print(f"{statement};")
        print()
    print(f"source: {sqlite_path}")
    print(result.report())
    return 0 if result.ok else 1


def _handle_verify(args) -> int:
    _, postgres, sqlite_path = _postgres_target(args)
    result = migration.verify(
        postgres, sqlite_path=sqlite_path, key=_resolved_key(args), password=args.password
    )
    print(f"source: {sqlite_path}")
    print(result.report())
    return 0 if result.ok else 1


def _handle_snapshot(args) -> int:
    config = load_config(resolve_config_path("db", args.config))
    source = Path(args.sqlite_path or config.sqlite_path)
    target = migration.snapshot_sqlite(source, args.output)
    size_mb = target.stat().st_size / 1048576
    print(f"snapshot written: {target} ({size_mb:.1f} MB) from {source}")
    return 0


def _handle_report_pages(args: argparse.Namespace) -> int:
    from dbabrain.db.report_declaration import ReportPagesStore

    _config, target = _active_target(args)
    pages = ReportPagesStore(target).declared()
    said = f"{len(pages)} page(s), {sum(len(page['blocks']) for page in pages)} block(s)" if pages else (
        "none yet: the next build of the pages writes them (reports inventory-workflow --beauty 1)")
    return response.emit(response.ok("report-pages", message=said, data={"pages": pages}))


def _handle_report_block(args: argparse.Namespace) -> int:
    from dbabrain.db.report_declaration import ReportPagesStore

    if args.shipped == (args.number is not None or args.title is not None):
        return response.emit(response.fail("report-block", "give --number, --title or both, or --shipped alone"))
    _config, target = _active_target(args)
    try:
        done = ReportPagesStore(target).set_block(page=args.page, block=args.block, number=args.number, title=args.title, by=getpass.getuser())
    except ValueError as exc:
        return response.emit(response.fail("report-block", str(exc)))
    before, now = ('{number:.10g} "{title}"'.format(**done[at]) for at in ("before", "now"))
    return response.emit(response.ok("report-block", message=f"{done['page']} {done['block']}: {before} -> {now}; the next build of the pages is drawn by it",
                                     data=done))


def _handle_report_setting(args: argparse.Namespace) -> int:
    from dbabrain.db.report_declaration import ReportPagesStore

    _config, target = _active_target(args)
    metrics = [str(record.get("metric_code") or "") for record in data_sources.load_metric_definition_records()]
    try:
        done = ReportPagesStore(target).set_value(page=args.page, block=args.block, name=args.setting, subject=args.subject,
                                                  value=None if args.shipped else args.value, by=getpass.getuser(), metrics=metrics)
    except ValueError as exc:
        return response.emit(response.fail("report-setting", str(exc)))
    said = f"{done['page']} {done['block']} {done['setting']} for {done['for']}: {int(done['before'])} -> {int(done['value'])}"
    return response.emit(response.ok("report-setting", message=f"{said}; the next build of the pages reads it", data=done))


def _handle_backup_store(args: argparse.Namespace) -> int:
    from dbabrain.db import store_backup

    _config, target = _active_target(args)
    try:
        made = store_backup.backup(target, folder=args.folder, pg_dump=args.pg_dump)
    except (store_backup.StoreBackupError, migration.MigrationError, postgres_store.PostgresStoreError, OSError) as exc:
        return response.emit(response.fail("backup-store", str(exc)))
    said = f"{made['file']} ({made['bytes'] / 1048576:.1f} MB, {made['tables']} tables), proven."
    if made["not_recorded"]:
        said += f" Its run could not be recorded ({made['not_recorded']}): init will say that there is no copy."
    return response.emit(response.ok("backup-store", message=said, data=made))


def _handle_backfill(args: argparse.Namespace) -> int:
    """``backfill-from-sqlite`` — the gap a stand-in node left in the shared store.

    Plan first, always. The plan names the watermark each table starts from, so the reader can see
    that the window is the outage and not the whole of the stand-in's history — and a second run
    against an unchanged source plans zero rows, which is what makes the apply safe to repeat.

    The source is a SQLite file (``--source``) or another schema on this same PostgreSQL server
    (``--source-schema``). One command rather than two: the operation is identical once the rows
    are in hand, and the hard part — dropping identity keys and rewriting every child link through
    its parent's new mapping — is exactly what must not exist in two copies.
    """
    from dbabrain.db import DbaBrainStore
    from dbabrain.db import backfill

    # The declared backend, like every other command here - the destination is whatever
    # data/store_config.json names, never a backend this command chose.
    config, _target = _active_target(args)
    store = DbaBrainStore.from_config(config, key=_resolved_key(args),
                                   password=getattr(args, "password", None))
    source_schema = getattr(args, "source_schema", None)
    try:
        plans = backfill.plan(sqlite_path=args.source, store=store, source_schema=source_schema)
    except backfill.BackfillError as exc:
        print(f"backfill refused: {exc}", file=sys.stderr)
        return 1

    total = sum(item.carried for item in plans)
    print(f"source: {args.source or f'schema {source_schema}'}")
    print(f"{'table':<26} {'in source':>10} {'would carry':>12}  from (destination watermark)")
    for item in plans:
        print(f"{item.table:<26} {item.source_rows:>10} {item.carried:>12}  "
              f"{item.watermark or '(empty table - everything)'}")
    print(f"{'':<26} {'':>10} {total:>12}  rows in total")
    if args.plan_only:
        return 0
    if not total:
        print("nothing to carry: this store already holds everything the source does.")
        return 0

    def progress(table: str, rows: int, unlinked: int) -> None:
        note = f", {unlinked} link(s) dropped" if unlinked else ""
        print(f"  {table:<26} {rows:>10} carried{note}", flush=True)

    print("")
    try:
        outcome = backfill.apply(sqlite_path=args.source, store=store, progress=progress,
                                 source_schema=source_schema)
    except backfill.BackfillError as exc:
        print(f"backfill stopped: {exc}", file=sys.stderr)
        return 1
    print("")
    print(f"carried {outcome['total']} row(s).")
    if outcome.get("left_behind"):
        print("Rows left behind - their parent predates the window and the column will not take "
              "NULL, so carrying them would attach a measurement to the wrong collection:")
        for table, count in sorted(outcome["left_behind"].items()):
            print(f"  {table}: {count}")
    if outcome["unlinked"]:
        # Said out loud, because a dropped link is a real if small loss: the row is there and what
        # it belonged to is not recoverable from it.
        print("Links dropped because the parent predates the window and is already here under an "
              "id this run never saw:")
        for table, count in sorted(outcome["unlinked"].items()):
            print(f"  {table}: {count}")
    return 0


def _handle_export_schema(args) -> int:
    config = load_config(resolve_config_path("db", args.config))
    print(export_sqlite_schema(sqlite_path=config.sqlite_path, output_dir=args.output_dir))
    return 0



# --- Commands that open the runtime store -------------------------------------------------
#
# These three moved here from ``dbabrain.common.cli`` on 2026-08-15. `common` is the API layer and
# the shared library; it writes to no database, because a caller that has the JSON result back
# already has everything it needs to write the row itself. Anything that opens the runtime store
# belongs to ``db``, which owns it.
#
# ``ops-status`` in particular: its whole point is that it still answers when every app is
# failing, so it must depend on no app. Sitting in `db` — below all of them — is what keeps that
# true. The scheduled entry in ``data/app_commands.json`` calls this module now.
#
# They keep the JSON-object contract: one object in on argv/@file/stdin, one JSON object out. The
# request parser is `lib.json_io.read_json_request_answered`, the one `common.cli` uses too, so the
# whole tool has one, not two that drift on `@file` or stdin handling (`common`'s until 0.25.0,
# when `db` stopped importing `common` - R03).

QUEUE_TELEGRAM_USAGE = (
    "usage: python -m dbabrain.db.cli queue-telegram-message <json>|@<file>|- "
    "[--config ...] [--key ... | --key-base64 ...]\n"
    "\n"
    "Queues ONE outgoing Telegram message and prints the queued row as JSON.\n"
    "The request is a JSON object, given inline, as @path/to/request.json, or on stdin (-):\n"
    "\n"
    '  {"chat_id": "-1001234567890",\n'
    '   "text": "RESTORE FAILED on ACME-192-0-2-249",\n'
    '   "message_type": "failed"}\n'
    "\n"
    "Fields:\n"
    "  chat_id       (required) target chat id\n"
    "  text          (required) message body\n"
    "  message_type  what this message is: started|success|failed|warning|running|critical|plain.\n"
    "                Omit it and pass what you do have instead - level/phase/status - and the\n"
    "                type is derived the same way every app derives it.\n"
    "  level         logging|warning|error|critical\n"
    "  phase         START|END|ERROR|RUNNING\n"
    "  status        a run's own outcome (done|error|PASSED|FAILED|AT_RISK|...)\n"
    "  note, source_type, source_id, reply_message_id, metadata\n"
)


def _queue_telegram_message_command(argv: list[str]) -> int:
    """``queue-telegram-message`` — the CLI face of :mod:`dbabrain.db.telegram_queue`.

    Python callers should import :func:`queue_telegram_message` directly; this exists for the
    things that cannot — a shell script, a scheduled command, another language — so they queue a
    message the same way an app does instead of hand-writing an INSERT with no ``message_type``.

    The request is a **JSON object**, matching ``run-sql``: one shape to learn for the shared
    CLI, and a payload that survives a message body containing quotes, newlines or a leading
    dash without any shell quoting games.
    """
    from dbabrain.lib.secret_text import set_key_env
    from dbabrain.db.telegram_queue import queue_from_request, resolved_message_type

    source = ""
    config_path = "config.json"
    key = key_base64 = None
    rest = list(argv)
    while rest:
        token = rest.pop(0)
        if token in {"-h", "--help"}:
            print(QUEUE_TELEGRAM_USAGE)
            return 0
        if token == "--config":
            config_path = rest.pop(0) if rest else config_path
        elif token == "--key":
            key = rest.pop(0) if rest else None
        elif token in {"--key-base64", "--key_base64"}:
            key_base64 = rest.pop(0) if rest else None
        elif not source:
            source = token
        else:
            print(f"Unexpected argument: {token}\n\n{QUEUE_TELEGRAM_USAGE}", file=sys.stderr)
            return 2

    if not source:
        print(QUEUE_TELEGRAM_USAGE, file=sys.stderr)
        return 2

    try:
        set_key_env(key, key_base64)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    request, code = read_json_request_answered(source)
    if request is None:
        return code

    from dbabrain.lib import response

    chat_id = str(request.get("chat_id") or "").strip()
    try:
        # The store travels in the request when the caller states it (backend, host, database,
        # login, the resolved password), which lets a caller name a store that is not this node's
        # own; a bare request falls back to --config's, so a shell with no store to state still
        # queues. The same path an app's message takes (db.telegram_queue.queue_from_request).
        send_tlgmsg_id = queue_from_request(request, config_path=config_path, source_type="common_cli")
    except Exception as exc:  # noqa: BLE001 - report as a response like every other command.
        return response.emit(response.fail("queue-telegram-message", str(exc)))

    # Echo the type that was actually stored: the caller passed a level or a status and needs to
    # see what it resolved to, rather than reading the row back to find out.
    resolved = resolved_message_type(message_type=request.get("message_type"), level=request.get("level"),
                                     phase=request.get("phase"), status=request.get("status"))
    return response.emit(response.ok(
        "queue-telegram-message",
        message=f"queued send_tlgmsg_id {send_tlgmsg_id} to {chat_id} as {resolved or 'plain'}.",
        data={"send_tlgmsg_id": send_tlgmsg_id, "message_type": resolved or None,
              "chat_id": chat_id},
    ))


RESTORE_DRILL_USAGE = (
    "usage: python -m dbabrain.db.cli restore-drill-status <json>|@<file>|- [--config ...]\n"
    "\n"
    "Has a restore actually been PROVEN lately, per database.\n"
    "'There is a backup' and 'we can restore' are different claims and only one can be\n"
    "tested; dbabrain.backup_restore runs the drills and the backup catalog records every\n"
    "one - this answers what the pages and the SLA say of each database a backup is held of.\n"
    "\n"
    "The request is a JSON object, given inline, as @path/to/request.json, or on stdin (-):\n"
    '  {"max_age_hours": 168,      // optional; ask with this age instead of the one stated:\n'
    "                             // restore_drill_policy.json, or the server's tier in\n"
    "                             // sla_policies.json\n"
    '   "database": "APPDB_Prod",   // optional; default = every database a backup is held of\n'
    '   "status": "CRITICAL"}      // optional; only report this verdict\n'
    "\n"
    "Exit 0 when every database is within policy, 1 when any is not.\n"
)


def _restore_drill_command(argv: list[str]) -> int:
    """``restore-drill-status`` — what :mod:`dbabrain.db.restore_drill` says of every database held.

    Lives here rather than in ``backup_restore`` because the question is asked BY reports and
    operators, not by the app that performs the restores: ``backup_restore`` runs drills and
    records them, this reads them, and the two never import each other.
    """
    from dbabrain.db import restore_drill

    source = ""
    config_path = None
    rest = list(argv)
    while rest:
        token = rest.pop(0)
        if token in {"-h", "--help"}:
            print(RESTORE_DRILL_USAGE)
            return 0
        if token == "--config":
            config_path = rest.pop(0) if rest else None
        elif not source:
            source = token
        else:
            print(f"Unexpected argument: {token}\n\n{RESTORE_DRILL_USAGE}", file=sys.stderr)
            return 2

    request, code = read_json_request_answered(source or "{}")
    if request is None:
        return code

    from dbabrain.lib.config import load_config, resolve_config_path
    from dbabrain.db import DbaBrainStore

    try:
        store = DbaBrainStore.from_config(load_config(resolve_config_path("backup_restore", config_path)))
        from dbabrain.lib import data_sources, target_flags

        override = request.get("max_age_hours")
        servers = [str(record.get("server_id") or "") for record in data_sources.load_db_instances()
                   if target_flags.is_target_enabled(record)]
        with store.connect() as conn:
            results = restore_drill.evaluate(
                restore_drill.drill_runs(conn), rule=restore_drill.load_rule(), held=restore_drill.held_databases(conn),
                servers=servers, override_hours=float(override) if override is not None else None)
    except Exception as exc:  # noqa: BLE001 - report as a response like every other command.
        return response.emit(response.fail("restore-drill-status", str(exc)))

    wanted_db = str(request.get("database") or "").strip().lower()
    if wanted_db:
        results = [r for r in results if r["database_name"].lower() == wanted_db]
    wanted_status = str(request.get("status") or "").strip().upper()
    if wanted_status:
        results = [r for r in results if r["status"] == wanted_status]

    summary = restore_drill.summarize(results)
    # `success` is *the check ran*; whether every database has a proven restore is
    # `data.summary.status`. The same split `check-credentials` makes — a database whose drill is
    # overdue is a fact about the estate, not a failed command — and the exit code still says 1 so
    # a runbook reading `$?` is unchanged.
    proven = summary["status"] == "OK"
    response.emit(response.ok(
        "restore-drill-status",
        message=f"{summary['status']}: {len(results)} database(s) checked against the drill policy.",
        data={"ok": proven, "summary": summary, "databases": results},
        metrics={"databases": len(results)},
    ))
    return 0 if proven else 1


SQL_RUN_HISTORY_USAGE = (
    "usage: python -m dbabrain.db.cli sql-run-history <json>|@<file>|- [--config ...]\n"
    "\n"
    "The most recent SQL task runs and how each one ended - the history, not the schedule.\n"
    "`sql_tasks list-tasks` answers what tasks exist; this answers what they did.\n"
    "\n"
    "The request is a JSON object, given inline, as @path/to/request.json, or on stdin (-):\n"
    '  {"limit": 10,          // optional; 0 or absent = 10, capped at 100\n'
    '   "sql_id": 28,         // optional; 0 or absent = every task\n'
    '   "format": "txt"}      // optional; txt for the chat listing, json (default) for the envelope\n'
)


#: What a request means by "no limit given", and the ceiling one may ask for. The ceiling is the
#: chat's, not the store's: `sql_run_history.MAX_LIMIT` (200) still bounds a direct API caller,
#: while a listing rendered into a Telegram message is capped lower so it stays readable.
REQUEST_LISTING_LIMIT = 10
REQUEST_LISTING_MAX = 100


def _sql_run_history_command(argv: list[str]) -> int:
    """``sql-run-history`` - read ``sql_runs`` back for a person.

    Here rather than in ``sql_tasks`` for the reason ``restore-drill-status`` is here: the
    question is asked BY operators and reports, not by the app that performs the work.
    ``sql_tasks`` runs tasks and records them; this reads the record, and the two never import
    each other.
    """
    from dbabrain.db import sql_run_history

    source = ""
    config_path = None
    rest = list(argv)
    while rest:
        token = rest.pop(0)
        if token in {"-h", "--help"}:
            print(SQL_RUN_HISTORY_USAGE)
            return 0
        if token == "--config":
            config_path = rest.pop(0) if rest else None
        elif not source:
            source = token
        else:
            print(f"Unexpected argument: {token}\n\n{SQL_RUN_HISTORY_USAGE}", file=sys.stderr)
            return 2

    request, code = read_json_request_answered(source or "{}")
    if request is None:
        return code

    from dbabrain.lib.config import load_config, resolve_config_path
    from dbabrain.db import DbaBrainStore

    # `0 means "unset"` on both, because the caller that matters cannot express "absent".
    # `/spbot_list_sql_runs` renders its request from a JSON template, so a parameter the operator
    # skipped still arrives - as 0. Reading 0 literally answered the two questions nobody asks:
    # `sql_id: 0` filtered on a task numbered zero and returned an empty listing, and `limit: 0`
    # clamped through `max(1, ...)` to a single row. Both read as "there is no history".
    try:
        limit = int(request.get("limit") or 0) or REQUEST_LISTING_LIMIT
        limit = max(1, min(limit, REQUEST_LISTING_MAX))
        sql_id = int(request.get("sql_id") or 0) or None
    except (TypeError, ValueError) as exc:
        return response.emit(response.fail(
            "sql-run-history", f"limit and sql_id must be whole numbers: {exc}"))
    try:
        store = DbaBrainStore.from_config(load_config(resolve_config_path("sql_tasks", config_path)))
        rows = sql_run_history.collect(store, limit=limit, sql_id=sql_id)
    except (TypeError, ValueError) as exc:
        return response.emit(response.fail(
            "sql-run-history", f"limit and sql_id must be whole numbers: {exc}"))
    except Exception as exc:  # noqa: BLE001 - report as a response like every other command.
        return response.emit(response.fail("sql-run-history", str(exc)))

    listing = sql_run_history.render(rows, sql_id=sql_id)
    if str(request.get("format") or "json").strip().lower() == "txt":
        print(listing)
        return 0
    # `format: txt` prints the listing and nothing else; the default prints the envelope and
    # nothing else, carrying the same listing under `data`. stdout is the answer, never both.
    return response.emit(response.ok(
        "sql-run-history",
        message=f"{len(rows)} SQL task run(s).",
        data={"listing": listing, "runs": [dict(row) for row in rows]},
        metrics={"runs": len(rows)},
    ))


TELEGRAM_COMMAND_HISTORY_USAGE = (
    "usage: python -m dbabrain.db.cli telegram-command-history <json>|@<file>|- [--config ...]\n"
    "\n"
    "One person's own most recent bot commands, each written back as the single line they would\n"
    "type to run it again - including the ones answered one prompt at a time, whose arguments\n"
    "are separate messages in the chat and cannot be copied out of it.\n"
    "\n"
    "The request is a JSON object, given inline, as @path/to/request.json, or on stdin (-):\n"
    '  {"user_id": "123456789",   // required; whose history to read\n'
    '   "limit": 10,              // optional; default 10 distinct commands, capped at 50\n'
    '   "exclude": ["spbot_list_my_commands"],  // optional; command names to leave out\n'
    '   "format": "txt"}      // optional; txt for the chat listing, json (default) for the envelope\n'
)


def _telegram_command_history_command(argv: list[str]) -> int:
    """``telegram-command-history`` - read a person's own commands back to them.

    Here for the reason ``sql-run-history`` is here: it opens the runtime store, and `common`
    writes to no database. The Telegram app reaches it as a subprocess like any other CLI - it
    does not import this, and this does not know what a bot is.
    """
    from dbabrain.db import telegram_command_history

    source = ""
    config_path = None
    rest = list(argv)
    while rest:
        token = rest.pop(0)
        if token in {"-h", "--help"}:
            print(TELEGRAM_COMMAND_HISTORY_USAGE)
            return 0
        if token == "--config":
            config_path = rest.pop(0) if rest else None
        elif not source:
            source = token
        else:
            print(f"Unexpected argument: {token}\n\n{TELEGRAM_COMMAND_HISTORY_USAGE}",
                  file=sys.stderr)
            return 2

    request, code = read_json_request_answered(source or "{}")
    if request is None:
        return code

    from dbabrain.lib.config import load_config, resolve_config_path
    from dbabrain.db import DbaBrainStore

    user_id = str(request.get("user_id") or "").strip()
    exclude = request.get("exclude") or []
    if not isinstance(exclude, list):
        return response.emit(response.fail(
            "telegram-command-history", "exclude must be a list of command names."))
    try:
        store = DbaBrainStore.from_config(load_config(resolve_config_path("telegram", config_path)))
        result = telegram_command_history.collect(
            store,
            user_id=user_id,
            limit=int(request.get("limit", telegram_command_history.DEFAULT_LISTING_LIMIT)),
            exclude=[str(name) for name in exclude],
        )
    except (TypeError, ValueError) as exc:
        return response.emit(response.fail(
            "telegram-command-history", f"limit must be a whole number: {exc}"))
    except Exception as exc:  # noqa: BLE001 - report as a response like every other command.
        return response.emit(response.fail("telegram-command-history", str(exc)))

    listing = telegram_command_history.render(result)
    if str(request.get("format") or "json").strip().lower() == "txt":
        print(listing)
        return 0
    # `format: txt` prints the listing and nothing else; the default prints the envelope and
    # nothing else, carrying the same listing under `data`. stdout is the answer, never both.
    return response.emit(response.ok(
        "telegram-command-history",
        message=f"{len(result['entries'])} distinct command(s) for user {user_id or '(none)'}.",
        data={"listing": listing, **result},
        metrics={"commands": len(result["entries"]), "scanned": result["scanned"]},
    ))


OPS_STATUS_USAGE = (
    "usage: python -m dbabrain.db.cli ops-status <json>|@<file>|- "
    "[--config ...] [--key ... | --key-base64 ...]\n"
    "\n"
    "Reports how dbabrain ITSELF is running: every app command's last run, whether it failed, and\n"
    "whether it is overdue against its own interval. Nothing else in dbabrain watches the watcher.\n"
    "\n"
    "The request is a JSON object, given inline, as @path/to/request.json, or on stdin (-):\n"
    "\n"
    '  {"telegram_chat": "control", "mode": "auto",\n'
    '   "summary_from_hour": 8, "summary_to_hour": 20,\n'
    '   "summary_interval_seconds": 3600, "window_hours": 24}\n'
    "\n"
    "Fields:\n"
    "  mode          auto (default) | summary | failures | report\n"
    "                auto     - what the scheduled app runs: alert immediately on an app that has\n"
    "                           just STARTED failing, and send the periodic summary when it is due\n"
    "                summary  - send the summary now, ignoring the window and the interval\n"
    "                failures - send only the failure alert, if there is one\n"
    "                report   - send nothing; print the JSON snapshot (safe to run any time)\n"
    "  telegram_chat notify level to route to (resolved through data/telegram_groups.json)\n"
    "  chat_id       explicit chat id; wins over telegram_chat\n"
    "  window_hours  how far back the run counts are taken (default 24)\n"
    "  metrics_silent_after_seconds  no metric row for this long is a CRITICAL alert, repeated every\n"
    "                metrics_silent_alert_interval_seconds (default 600 / 1800) at any hour\n"
    "  summary_from_hour / summary_to_hour\n"
    "                LOCAL hours the periodic summary may be sent in (default 8..20, inclusive).\n"
    "                The failure alert ignores them entirely - a broken app at 03:00 is news then.\n"
    "  summary_interval_seconds  minimum gap between summaries (default 3600)\n"
    "  lockdown_alert_interval_seconds  while a lockdown is on, the gap between its CRITICAL\n"
    "                alerts, at any hour (default 1800); the summary also heads with it\n"
    "\n"
    "Prints the snapshot and what was queued, as JSON.\n"
)


def _ops_status_command(argv: list[str]) -> int:
    """``ops-status`` - the CLI face of :mod:`dbabrain.db.ops_status`.

    A separate scheduled app command runs this every minute, and it is deliberately the *only*
    app that reports on the others: it holds no dependency on them, so an estate where every other
    app is failing is exactly the estate this one still reports from.

    Two messages, two rules, one process. The failure alert fires on a **transition** into failure
    and ignores the clock, because an app that breaks at 03:00 is news at 03:00. The summary is
    confined to working hours and to one per interval, because a periodic "everything is fine" at
    04:00 is how a channel becomes something people mute.
    """
    from datetime import datetime, timezone

    from dbabrain.db import ops_status as ops
    from dbabrain.lib.secret_text import set_key_env
    from dbabrain.db.telegram_queue import queue_telegram_message
    from dbabrain.lib.config import chat_id_for_level, load_config
    from dbabrain.db import DbaBrainStore

    source = ""
    config_path = "config.json"
    key = key_base64 = None
    rest = list(argv)
    while rest:
        token = rest.pop(0)
        if token in {"-h", "--help"}:
            print(OPS_STATUS_USAGE)
            return 0
        if token == "--config":
            config_path = rest.pop(0) if rest else config_path
        elif token == "--key":
            key = rest.pop(0) if rest else None
        elif token in {"--key-base64", "--key_base64"}:
            key_base64 = rest.pop(0) if rest else None
        elif not source:
            source = token
        else:
            print(f"Unexpected argument: {token}\n\n{OPS_STATUS_USAGE}", file=sys.stderr)
            return 2

    if not source:
        print(OPS_STATUS_USAGE, file=sys.stderr)
        return 2
    try:
        set_key_env(key, key_base64)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    request, code = read_json_request_answered(source)
    if request is None:
        return code

    mode = str(request.get("mode") or "auto").strip().lower()
    if mode not in {"auto", "summary", "failures", "report"}:
        response.emit(response.fail(
            "ops-status", f"mode must be auto|summary|failures|report, got '{mode}'."))
        return 2

    summary_skipped = ""
    # 1.5.0: with no Telegram group the status is still worked out and answered - AGENTS.md sends a
    # reader here to ask "did every app run on time", and a fresh install got only "nowhere to report to".
    nowhere = ""
    try:
        config = load_config(config_path)
        store = DbaBrainStore.from_config(config)
        # The composition root resolves the folder; ops_status itself takes it as a
        # parameter so the module stays in the library tier (tests/tree/test_common_layers.py).
        data_dir = data_sources.DEFAULT_DATA_DIR
        chat_id = str(request.get("chat_id") or "").strip()
        if not chat_id:
            level = str(request.get("telegram_chat") or "control").strip().lower()
            active_levels = _active_group_levels(data_dir)
            chat_id = chat_id_for_level(active_levels, level)
            if not chat_id:
                # Two different situations, and only one of them is anybody's mistake.
                #
                # **No groups at all** is a fresh tool root: nobody has set Telegram up yet. This
                # command is scheduled by default, so reporting that as a failure meant a new
                # install logged an error every minute with nothing wrong. It is a skip.
                #
                # **Groups exist but none carries this level** was a failure here until 1.5.0:
                # the walk of a new install followed the Telegram guide - warning,
                # critical and sql groups - and APP-CONTROL, whose default request names
                # `control`, then failed every minute. A node whose operator wants no status
                # summary in Telegram is a correct one: the status is answered, nothing is sent,
                # and the answer names the level and the command that routes it.
                if not active_levels:
                    # The command, not the file: every guide adds a group with `group-add`, which checks the id
                    # with Telegram - a hand-edited record is checked by nothing.
                    nowhere = (f"no Telegram group is configured, so nothing was sent - add one with "
                               f"`dbabrain telegram group-add --group-id <chat id> --level {level}`")
                else:
                    nowhere = (f"no Telegram group carries notify_level '{level}', so nothing was sent - "
                               f"route it with `dbabrain telegram group-level --group \"<group title>\" "
                               f"--level {level}`")

        status = ops.build_ops_status(
            store=store, data_dir=data_dir,
            window_hours=int(request.get("window_hours") or 24),
            # "Failures since the last alert" — the alert's own queue row is the watermark, so the
            # answer does not depend on this process happening to run at the instant an app broke.
            # See ops_status: the previous "compare the two newest runs" test never once fired.
            alerted_since=ops.last_failure_alert_at(store=store, chat_id=chat_id) if chat_id else None,
            alert_lookback_seconds=int(request.get("alert_lookback_seconds") or 3600),
            metrics_silent_after_seconds=int(request.get("metrics_silent_after_seconds") or 600),
        )
        queued: list[dict] = []

        if chat_id and mode in {"auto", "failures"} and status["just_failed"]:
            queued.append({
                "kind": "failure_alert",
                "send_tlgmsg_id": queue_telegram_message(
                    store=store, chat_id=chat_id, text=ops.format_failure_alert(status),
                    level="error", note=ops.FAILURE_NOTE, source_type=ops.SOURCE_TYPE,
                ),
                "apps": [item["app"] for item in status["just_failed"]],
            })

        # A lockdown is said on its own, at any hour, until it is turned off.
        if (chat_id and mode in {"auto", "failures"} and status.get("lockdown")
                and ops.lockdown_alert_is_due(
                    last_sent=ops.last_lockdown_alert_at(store=store, chat_id=chat_id),
                    interval_seconds=int(request.get("lockdown_alert_interval_seconds") or 1800))):
            queued.append({
                "kind": "lockdown_alert",
                "send_tlgmsg_id": queue_telegram_message(
                    store=store, chat_id=chat_id, text=ops.format_lockdown_alert(status),
                    level="critical", note=ops.LOCKDOWN_NOTE, source_type=ops.SOURCE_TYPE,
                ),
            })

        # No metric for ten minutes is said on its own, at any hour, while it lasts - repeated as the
        # lockdown is: a stop at 03:00 is the stop nobody reads the store for.
        if (chat_id and mode in {"auto", "failures"} and status.get("metrics_silent")
                and ops.lockdown_alert_is_due(
                    last_sent=ops.last_metrics_silent_alert_at(store=store, chat_id=chat_id),
                    interval_seconds=int(request.get("metrics_silent_alert_interval_seconds") or 1800))):
            queued.append({
                "kind": "metrics_silent_alert",
                "send_tlgmsg_id": queue_telegram_message(
                    store=store, chat_id=chat_id, text=ops.format_metrics_silent_alert(status),
                    level="critical", note=ops.METRICS_SILENT_NOTE, source_type=ops.SOURCE_TYPE,
                ),
            })

        if chat_id and mode in {"auto", "summary"}:
            due = True
            if mode == "auto":
                due, summary_skipped = ops.summary_is_due(
                    last_sent=ops.last_summary_sent_at(store=store, chat_id=chat_id),
                    now_local=display_now(),
                    from_hour=int(request.get("summary_from_hour", 8)),
                    to_hour=int(request.get("summary_to_hour", 20)),
                    interval_seconds=int(request.get("summary_interval_seconds") or 3600),
                )
            if due:
                queued.append({
                    "kind": "summary",
                    "send_tlgmsg_id": queue_telegram_message(
                        store=store, chat_id=chat_id, text=ops.format_summary(status),
                        level=("critical" if status.get("lockdown") or status.get("metrics_silent") else
                               "error" if status["failing"] else "logging"),
                        note=ops.SUMMARY_NOTE, source_type=ops.SOURCE_TYPE,
                    ),
                })
    except Exception as exc:  # noqa: BLE001 - report as a response like every other command.
        return response.emit(response.fail("ops-status", str(exc)))

    failing = [item["app"] for item in status["failing"]]
    overdue = [item["app"] for item in status["overdue"]]
    waiting = [item["app"] for item in status.get("waiting_for_key") or []]
    waiting_said = [item["app"] for item in status.get("waiting_for_key") or []]
    # `success` is *the watcher ran*. An app that is failing is exactly what this command exists
    # to report, and answering `success: false` for it would make "dbabrain noticed a problem" and
    # "dbabrain could not look" the same answer — for the one command whose whole job is the
    # difference.
    not_started = ("the scheduler has not run on this root yet - no app command has a run; start it with "
                   "`dbabrain daemon`" if status.get("scheduler_not_started") else "")
    trouble = ", ".join(filter(None, [
        not_started,
        f"LOCKDOWN ON since {status['lockdown']['started_at']}" if status.get("lockdown") else "",
        (f"NO METRIC since {status['metrics_silent']['newest']}" if status.get("metrics_silent") else ""),
        f"{len(failing)} failing" if failing else "",
        f"{len(overdue)} overdue" if overdue else "",
        # 2.3: a premium app waits for the node's registration certificate; the link (mcp connect) for a dbabrain key.
        f"{len(waiting)} waiting for the node's registration certificate or dbabrain key ({', '.join(waiting_said)})"
        if waiting else "",
    ]))
    return response.emit(response.ok(
        "ops-status",
        message=(f"{len(status['apps'])} app command(s): " + (trouble or "none failing, none overdue")
                 + (f"; {len(queued)} message(s) queued" if queued else "") + (f"; {nowhere}" if nowhere else "")),
        data={"ok": True, "mode": mode, "chat_id": chat_id, "queued": queued,
              **({"skipped": True, "reason": "telegram_not_configured"} if nowhere else {}),
              **({"level_unrouted": str(request.get("telegram_chat") or "control").strip().lower()}
                 if nowhere and "carries notify_level" in nowhere else {}),
              "summary_skipped": summary_skipped,
              "failing": failing, "overdue": overdue, "waiting_for_key": waiting,
              "scheduler_not_started": bool(status.get("scheduler_not_started")),
              "lockdown": status.get("lockdown"),
              "generated_at": status["generated_at"],
              "apps": status["apps"] if mode == "report" else len(status["apps"])},
        metrics={"failing": len(failing), "overdue": len(overdue), "queued": len(queued)},
    ))


def _active_group_levels(data_dir: Path) -> dict[str, str]:
    """``notify_level -> group_id`` for the active Telegram groups.

    Read through ``lib.data_sources`` rather than the Telegram app's ``groups`` subprocess:
    this command has to work when other apps do not, and shelling out to one of them to find out
    where to report their failure is the dependency it exists without. An import is not a
    process, so the constraint holds and the file still has exactly one reader.
    """
    from dbabrain.lib.target_flags import is_record_active

    levels: dict[str, str] = {}
    for group in data_sources.load_telegram_groups(data_dir=data_dir):
        level = str(group.get("notify_level") or "").strip().lower()
        if level and is_record_active(group):
            levels[level] = str(group.get("group_id") or "").strip()
    return levels


SYNC_CONFIG_USAGE = (
    "usage: python -m dbabrain.db.cli sync-config <json>|@<file>|- "
    "[--config ...] [--key ... | --key-base64 ...]\n"
    "\n"
    "Mirrors the config files listed in data/config_catalog.json into the store's config_*\n"
    "tables - one row per record, keyed the way the file already keys it. A record that has\n"
    "left its file is flagged is_active = 0 and keeps its row; nothing is ever deleted.\n"
    "\n"
    "The request is a JSON object, given inline, as @path/to/request.json, or on stdin (-):\n"
    "\n"
    '  {"dry_run": true}\n'
    '  {"files": ["metric_definitions.json"], "actor": "thanh"}\n'
    '  {"apps": ["telegram"], "actor": "webhost"}\n'
    "\n"
    "Fields:\n"
    "  files     only these catalog files (default: every file in the catalog)\n"
    "  apps      only files owned by these app_codes (metrics, telegram, sql_tasks, ...)\n"
    "  data_dir  where the config files are (default: the tool's data/ folder)\n"
    "  actor     who is making the change; recorded on every row and revision\n"
    "  dry_run   report what would change and write no config row\n"
    "  store     the store to write to, stated as a declaration block (see dbabrain.db.declaration).\n"
    "            Omit it and the store named by --config is used.\n"
    "\n"
    "Prints a per-file summary of inserted/updated/unchanged/deactivated as JSON.\n"
)

CONFIG_ITEMS_USAGE = (
    "usage: python -m dbabrain.db.cli config-items <json>|@<file>|- "
    "[--config ...] [--key ... | --key-base64 ...]\n"
    "\n"
    "Reads back what sync-config wrote: the mirrored config records, newest schema first by\n"
    "app, file and position. This is the read side the web UI is built on.\n"
    "\n"
    '  {"app_code": "metrics"}\n'
    '  {"source_file": "telegram_groups.json", "include_inactive": true}\n'
    "\n"
    "Fields:\n"
    "  app_code / source_file / collection   narrow the listing (all optional)\n"
    "  include_inactive  also return retired records (default false)\n"
    "  payloads          include each record's JSON (default true; false lists keys only)\n"
    "  limit             cap the number of records returned (default 500, 0 = no cap)\n"
    "  store             the store to read, as a declaration block\n"
)


def _config_command_args(argv: list[str], usage: str) -> tuple[str, str, str | None, str | None, int]:
    """The argv shape both config commands take: one JSON source plus the shared flags.

    Returns ``(source, config_path, key, key_base64, code)``; a non-zero ``code`` means the
    caller should return it and stop. Written once for the two commands because the daemon
    injects ``--key-base64`` ahead of the command name, so neither may assume ``argv[0]``.
    """
    source = ""
    config_path = "config.json"
    key = key_base64 = None
    rest = list(argv)
    while rest:
        token = rest.pop(0)
        if token in {"-h", "--help"}:
            print(usage)
            return "", config_path, None, None, -1
        if token == "--config":
            config_path = rest.pop(0) if rest else config_path
        elif token == "--key":
            key = rest.pop(0) if rest else None
        elif token in {"--key-base64", "--key_base64"}:
            key_base64 = rest.pop(0) if rest else None
        elif not source:
            source = token
        else:
            print(f"Unexpected argument: {token}\n\n{usage}", file=sys.stderr)
            return "", config_path, None, None, 2
    if not source:
        print(usage, file=sys.stderr)
        return "", config_path, None, None, 2
    return source, config_path, key, key_base64, 0


def _config_store_from(request: dict, config_path: str):
    """The ConfigStore a config command writes to.

    Same rule as ``queue-telegram-message``: the store travels in the request when the caller
    states it, so a test or another node can name a store that is not this node's own; otherwise
    it is the store ``--config`` resolves to.
    """
    from dbabrain.db.config_store import ConfigStore

    if request.get("store"):
        from dbabrain.db.declaration import parse as parse_store

        return ConfigStore(parse_store(request["store"]))
    return ConfigStore.from_config(load_config(config_path))


def _sync_config_command(argv: list[str]) -> int:
    """``sync-config`` — the CLI face of :mod:`dbabrain.db.config_sync`.

    It lives here rather than in ``common`` for the same reason ``queue-telegram-message`` does:
    it opens the runtime store, and ``common`` writes to no database.
    """
    from dbabrain.db import config_sync

    source, config_path, key, key_base64, code = _config_command_args(argv, SYNC_CONFIG_USAGE)
    if code:
        return 0 if code < 0 else code
    try:
        secret_text.set_key_env(key, key_base64)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    request, code = read_json_request_answered(source)
    if request is None:
        return code

    try:
        store = _config_store_from(request, config_path)
        summary = config_sync.sync(
            store,
            data_dir=request.get("data_dir") or None,
            files=tuple(request.get("files") or ()),
            apps=tuple(request.get("apps") or ()),
            actor=str(request.get("actor") or "sync-config"),
            dry_run=bool(request.get("dry_run")),
        )
    except Exception as exc:  # noqa: BLE001 - report as a response like every other command.
        return response.emit(response.fail("sync-config", str(exc)))

    totals = summary["totals"]
    # A file that could not be read is the outcome worth failing on: the rest of the run is
    # still applied (one bad file must not cost the whole estate's config), but the caller has
    # to see a non-zero exit rather than a success line with a quiet "failed: 1" inside it.
    failed = [item for item in summary["files"] if item["status"] == "failed"]
    # A catalogued file that is not on this node was counted into totals['missing'] and printed
    # nowhere, so the only way to see one was to read data.files[] by hand. A node stood up by
    # hand on 2026-09-13 was missing ten of them - backup_policy.json among them, which made the
    # inventory report grade a 168-day-old log backup as compliant - and every sync it ran said
    # "ok". Naming them in the headline is what turns that from an archaeology exercise into a
    # line the operator reads once.
    missing = [item["file"] for item in summary["files"] if item["status"] == "missing"]
    headline = (f"{len(summary['files'])} file(s): "
                f"{totals['inserted']} inserted, {totals['updated']} updated, "
                f"{totals['unchanged']} unchanged, {totals['deactivated']} deactivated"
                + (f", {len(missing)} not on this node ({', '.join(sorted(missing))})" if missing else "")
                + (" (dry run)" if summary["dry_run"] else ""))
    if failed:
        return response.emit(response.fail(
            "sync-config",
            "; ".join(f"{item['file']}: {item['error']}" for item in failed),
            message=headline, data=summary, metrics=totals))
    return response.emit(response.ok(
        "sync-config", message=headline, data=summary, metrics=totals))


FLOW_STEPS_USAGE = (
    "usage: python -m dbabrain.db.cli flow-steps <json>|@<file>|- [--config ...] [--key ... | --key-base64 ...]\n"
    "\n"
    "The step lists every backup and restore runs, one per kind, as rows of the backup catalog.\n"
    "\n"
    '  {"operation": "list"}\n'
    '  {"operation": "show", "kind": "restore.oracle.rman_duplicate"}\n'
    '  {"operation": "set", "new": false, "flow_step": {...}, "reason": "...", "by": "...", "apply": true}\n'
    '  {"operation": "retire", "step": "...", "reason": "...", "by": "...", "apply": true}\n'
    "\n"
    "set writes one step or one kind (its match and its whole list) as a new revision, the live row soft-deleted;\n"
    "retire soft-deletes one step - never while a kind holds it - or one kind. Without apply nothing is written:\n"
    "the answer says what would be. The request is input_flow_steps, the answer output_flow_steps.\n")


def _flow_steps_command(argv: list[str]) -> int:
    """``flow-steps`` - list, show, set or retire the step lists in the store; never by hand in SQL."""
    from dbabrain.db.backup_catalog import BackupCatalogStore
    from dbabrain.db import flow_steps

    source, config_path, key, key_base64, code = _config_command_args(argv, FLOW_STEPS_USAGE)
    if code:
        return 0 if code < 0 else code
    try:
        secret_text.set_key_env(key, key_base64)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    request, code = read_json_request_answered(source)
    if request is None:
        return code
    try:
        catalog = BackupCatalogStore.from_config(load_config(config_path))
        catalog.initialize()
    except Exception as exc:  # noqa: BLE001 - CLI boundary: the store is named in the refusal
        return response.emit(response.fail("flow-steps", f"the backup catalog cannot be opened: {exc}"))
    return response.emit(flow_steps.run_command(request, catalog.connect, command="flow-steps"))


def _config_items_command(argv: list[str]) -> int:
    """``config-items`` — read the mirrored config back out of the store."""
    source, config_path, key, key_base64, code = _config_command_args(argv, CONFIG_ITEMS_USAGE)
    if code:
        return 0 if code < 0 else code
    try:
        secret_text.set_key_env(key, key_base64)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    request, code = read_json_request_answered(source)
    if request is None:
        return code

    want_payloads = request.get("payloads", True)
    limit = int(request.get("limit", 500) or 0)
    try:
        store = _config_store_from(request, config_path)
        rows = store.list_items(
            app_code=str(request.get("app_code") or "") or None,
            source_file=str(request.get("source_file") or "") or None,
            collection=str(request.get("collection") or "") or None,
            include_inactive=bool(request.get("include_inactive")),
        )
    except Exception as exc:  # noqa: BLE001
        return response.emit(response.fail("config-items", str(exc)))

    total = len(rows)
    if limit > 0:
        rows = rows[:limit]
    items = []
    for row in rows:
        item = {
            "config_item_id": row["config_item_id"],
            "app_code": row["app_code"],
            "source_file": row["source_file"],
            "collection": row["collection"],
            "item_key": row["item_key"],
            "item_ord": row["item_ord"],
            "label": row["label"],
            "revision": row["revision"],
            "is_active": row["is_active"],
            "updated_at": row["updated_at"],
            "updated_by": row["updated_by"],
        }
        if want_payloads:
            item["payload"] = json.loads(row["item_json"])
        items.append(item)
    return response.emit(response.ok(
        "config-items",
        message=f"{len(items)} of {total} config record(s).",
        data={"items": items, "total": total},
        metrics={"returned": len(items), "total": total},
    ))


EXPORT_CONFIG_USAGE = (
    "usage: python -m dbabrain.db.cli export-config <json>|@<file>|- "
    "[--config ...] [--key ... | --key-base64 ...]\n"
    "\n"
    "Writes the mirrored config back out to data/*.json - the inverse of sync-config. Each file\n"
    "is rebuilt from its ACTIVE rows, so a record retired in the store disappears from the file\n"
    "while its row and history stay. A file whose rebuilt text already matches is left alone.\n"
    "\n"
    "The console does this automatically on every save; run it by hand after editing rows\n"
    "directly, or to prove the files and the store still agree.\n"
    "\n"
    '  {\"dry_run\": false}\n'
    '  {\"files\": [\"reports_config.json\"]}\n'
    '  {\"apps\": [\"metrics\"]}\n'
    "\n"
    "Fields:\n"
    "  files     only these catalog files (default: every file in the catalog)\n"
    "  apps      only files owned by these app_codes\n"
    "  data_dir  where the config files are (default: the tool's data/ folder)\n"
    "  store     the store to read, stated as a declaration block\n"
)


def _export_config_command(argv: list[str]) -> int:
    """``export-config`` — the store -> ``data/*.json`` direction of :mod:`dbabrain.db.config_sync`.

    Its own command rather than a flag on ``sync-config`` because the two directions have
    opposite failure modes: a bad sync loses nothing (the files are still there), a bad export
    overwrites the files the apps read. Making the caller name the direction means nobody gets it
    by accident.
    """
    from dbabrain.db import config_sync

    source, config_path, key, key_base64, code = _config_command_args(argv, EXPORT_CONFIG_USAGE)
    if code:
        return 0 if code < 0 else code
    try:
        secret_text.set_key_env(key, key_base64)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    request, code = read_json_request_answered(source)
    if request is None:
        return code
    try:
        store = _config_store_from(request, config_path)
        summary = config_sync.export(
            store,
            data_dir=request.get("data_dir") or None,
            files=tuple(request.get("files") or ()),
            apps=tuple(request.get("apps") or ()),
        )
    except Exception as exc:  # noqa: BLE001
        return response.emit(response.fail("export-config", str(exc)))

    totals = summary["totals"]
    skipped = [item for item in summary["files"] if item["status"] == "skipped"]
    headline = (f"{len(summary['files'])} file(s): {totals['written']} written, "
                f"{totals['unchanged']} unchanged, {totals['skipped']} skipped")
    if skipped:
        return response.emit(response.fail(
            "export-config", "; ".join(f"{item['file']}: {item['error']}" for item in skipped),
            message=headline, data=summary, metrics=totals))
    return response.emit(response.ok(
        "export-config", message=headline, data=summary, metrics=totals))


RUN_APP_USAGE = (
    "usage: python -m dbabrain.db.cli run-app <json>|@<file>|- "
    "[--config ...] [--key ... | --key-base64 ...]\n"
    "\n"
    "Queues one app command to be run by the daemon on its next scan - the same request the\n"
    "console's 'Run now' button writes. Nothing is started by this command: the daemon owns the\n"
    "working directory, the log scope, the forwarded key and the timeout reaper, so it is the one\n"
    "process that starts an app.\n"
    "\n"
    '  {\"app_command_id\": \"APP-METRICS\", \"requested_by\": \"thanh\"}\n'
    '  {\"list\": true}\n'
    "\n"
    "Fields:\n"
    "  app_command_id  which command to queue (required unless 'list')\n"
    "  requested_by    who is asking; recorded on the request and on the job_runs row\n"
    "  note            free text kept with the request\n"
    "  list            print the recent requests instead of queueing one\n"
    "  store           the store to write to, as a declaration block\n"
)


def _run_app_command(argv: list[str]) -> int:
    """``run-app`` — ask the daemon to run one app command now."""
    from dbabrain.db.run_requests import RunRequestStore

    source, config_path, key, key_base64, code = _config_command_args(argv, RUN_APP_USAGE)
    if code:
        return 0 if code < 0 else code
    try:
        secret_text.set_key_env(key, key_base64)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    request, code = read_json_request_answered(source)
    if request is None:
        return code
    try:
        if request.get("store"):
            from dbabrain.db.declaration import parse as parse_store

            store = RunRequestStore(parse_store(request["store"]))
        else:
            store = RunRequestStore.from_config(load_config(config_path))

        if request.get("list"):
            rows = store.list_requests(app_command_id=request.get("app_command_id") or None,
                                       limit=int(request.get("limit") or 25))
            data = [{"request_id": row["request_id"], "app_command_id": row["app_command_id"],
                     "status": row["status"], "requested_by": row["requested_by"],
                     "requested_at": row["requested_at"], "job_run_id": row["job_run_id"],
                     "note": row["note"]} for row in rows]
            return response.emit(response.ok(
                "run-app", message=f"{len(data)} request(s).", data={"requests": data}))

        app_command_id = str(request.get("app_command_id") or "").strip()
        if not app_command_id:
            return response.emit(response.fail("run-app", "app_command_id is required."))
        answer = store.request_run(
            app_command_id=app_command_id,
            requested_by=str(request.get("requested_by") or "cli"),
            source="cli", note=str(request.get("note") or ""))
    except Exception as exc:  # noqa: BLE001
        return response.emit(response.fail("run-app", str(exc)))

    message = (f"{app_command_id} queued as request {answer['request_id']}; the daemon starts it "
               "on its next scan.") if answer["created"] else (
        f"{app_command_id} was already queued as request {answer['request_id']} by "
        f"{answer['requested_by'] or 'someone'}; it has not been queued twice.")
    return response.emit(response.ok("run-app", message=message, data=answer))


def _scheduler_command(argv: list[str], *, usage: str, run) -> int:
    """One of the scheduler lease's commands: the shared flags, the JSON request, this node's
    store, and the envelope ``db.scheduler_commands`` answers."""
    from dbabrain.db import DbaBrainStore

    source, config_path, key, key_base64, code = _config_command_args(argv, usage)
    if code:
        return 0 if code < 0 else code
    try:
        secret_text.set_key_env(key, key_base64)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    request, code = read_json_request_answered(source)
    if request is None:
        return code
    operation = usage.split("dbabrain.db.cli ", 1)[1].split(" ", 1)[0]
    try:
        config = load_config(config_path)
        store = DbaBrainStore.from_config(config)
        return response.emit(run(store, config, request))
    except Exception as exc:  # noqa: BLE001 - the envelope says what failed, whatever it was
        return response.emit(response.fail(operation, f"{type(exc).__name__}: {exc}"))


def _scheduler_status_command(argv: list[str]) -> int:
    from dbabrain.db import scheduler_commands

    return _scheduler_command(argv, usage=scheduler_commands.STATUS_USAGE,
                              run=lambda store, config, _request: scheduler_commands.status(store, config))


def _scheduler_handover_command(argv: list[str]) -> int:
    from dbabrain.db import scheduler_commands

    return _scheduler_command(argv, usage=scheduler_commands.HANDOVER_USAGE, run=scheduler_commands.handover)


def _scheduler_node_gone_command(argv: list[str]) -> int:
    from dbabrain.db import scheduler_commands

    return _scheduler_command(argv, usage=scheduler_commands.NODE_GONE_USAGE, run=scheduler_commands.node_gone)


#: The JSON-object commands, and the handler each dispatches to. They are matched before argparse
#: sees the arguments: their payload is an object, not a set of flags, and argparse has no shape
#: for that.
_JSON_COMMANDS = {
    "queue-telegram-message": lambda rest: _queue_telegram_message_command(rest),
    "ops-status": lambda rest: _ops_status_command(rest),
    "restore-drill-status": lambda rest: _restore_drill_command(rest),
    "sql-run-history": lambda rest: _sql_run_history_command(rest),
    "telegram-command-history": lambda rest: _telegram_command_history_command(rest),
    "sync-config": lambda rest: _sync_config_command(rest),
    "config-items": lambda rest: _config_items_command(rest),
    "export-config": lambda rest: _export_config_command(rest),
    "run-app": lambda rest: _run_app_command(rest),
    "flow-steps": lambda rest: _flow_steps_command(rest),
    # Which node schedules, handing that over without a stop, and saying a node is gone.
    "scheduler-status": lambda rest: _scheduler_status_command(rest),
    "scheduler-handover": lambda rest: _scheduler_handover_command(rest),
    "scheduler-node-gone": lambda rest: _scheduler_node_gone_command(rest),
}

#: Options that carry a separate value, so the token after them is not a command name.
_VALUE_OPTIONS = frozenset({"--key", "--key-base64", "--key_base64", "--config"})


def _split_json_command(argv: list[str]) -> tuple[str, list[str]] | None:
    """Find a JSON command anywhere ahead of the flags, or ``None``.

    Not simply ``argv[0]``, and the reason is a production failure on 2026-08-15. The daemon
    forwards the secret passphrase to any child CLI whose source declares ``add_key_argument``,
    and it inserts ``--key-base64 <value>`` **immediately after** ``python -m dbabrain.db.cli`` —
    before the subcommand. ``common/cli.py`` never declared that option, so while these three
    commands lived there the key arrived through the environment and argv[0] was always the
    command. Moving them here made the module key-aware, the daemon started injecting, and
    ``ops-status`` failed every 30 seconds with argparse reporting the *passphrase* as an invalid
    choice of subcommand — 529 times before it was caught.

    So the command is located rather than assumed, and the flags around it are handed to the
    handler untouched (each parses ``--key`` / ``--config`` itself).
    """
    index = 0
    while index < len(argv):
        token = argv[index]
        if token in _VALUE_OPTIONS:
            index += 2
            continue
        if token.startswith("-"):
            index += 1
            continue
        if token in _JSON_COMMANDS:
            return token, argv[:index] + argv[index + 1:]
        return None
    return None


def _write_config_timezone(config_path: Path, zone: str) -> None:
    """Put ``zone`` in ``config.json``, refusing a name no clock answers to.

    Validated here rather than left to the first schedule that reads it: an unknown zone does not
    fail loudly, it falls back, and a node quietly running on a different clock from the estate is
    the one fault a `time_window` cannot distinguish from "never due".
    """
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
        raise SystemExit(
            f"{zone!r} is not an IANA time zone name, so nothing would read it as one: {exc}. "
            'Use "UTC", or a name like "Europe/Berlin".') from exc

    document = json_io.load_json_file(config_path, raw=True)
    document["timezone"] = zone
    json_io.atomic_write_text(
        config_path, json.dumps(document, ensure_ascii=False, indent=2) + chr(10))


def _timezone_request(text: str) -> dict:
    """The JSON object `timezone` may be given, or ``{}``; anything else is refused by name."""
    if not str(text).strip():
        return {}
    try:
        value = json.loads(text)
    except ValueError as exc:
        raise SystemExit(f"timezone takes flags or one JSON object; this is neither: {exc}") from exc
    if not isinstance(value, dict):
        raise SystemExit("timezone's request must be a JSON object.")
    return value


def _handle_timezone(args: argparse.Namespace) -> int:
    """Which clock this node is on - and, asked, put it in the store and read the cluster back.

    The one command for it since 0.24.0 (rules R43; ``common.cli timezone`` reported the same thing
    and went, the operator's choice). Asked nothing more, it reads this node's config and opens no
    store, so it still answers when the store is down - one of the times somebody wants to know
    what clock they are on - and when ``config.json`` cannot be read, which it says.

    Why the table exists: master and worker share one store and each reads its own ``config.json``.
    Nothing else could answer "is the estate on one clock?", and a ``time_window`` firing at the
    wrong hour on one node is indistinguishable from a schedule that was never due.

    With neither flag it still prints the listing — asking is the common case, and a command that
    did nothing without a flag would just be the other command with a worse name.
    """
    import socket

    import dbabrain
    from dbabrain.db import DbaBrainStore
    from dbabrain.lib import timezone as timezone_lib

    config_path = Path(resolve_config_path("db", args.config))
    stated = _timezone_request(getattr(args, "request", "") or "")
    args.format = str(stated.get("format") or args.format or "json").strip().lower()
    args.record = bool(args.record or stated.get("record"))
    args.list_nodes = bool(args.list_nodes or stated.get("list"))
    if stated.get("set") and not getattr(args, "set_timezone", ""):
        args.set_timezone = str(stated["set"])
    # Written before the clock is described, so what is reported is what the node will now run on
    # rather than what it ran on a moment ago. `timezone` in config.json is what every schedule is
    # read against - `time_window.from_hour` is a LOCAL hour - so two nodes on different zones run
    # the same window at different moments, and nothing in either node's config mentions the
    # other. `init` ships "UTC", which makes the zone easy to inherit without ever stating it.
    set_zone = str(getattr(args, "set_timezone", "") or "").strip()
    if set_zone:
        _write_config_timezone(config_path, set_zone)
    config = None
    config_error = ""
    try:
        # Loading the config is what BINDS the display zone (dbabrain.lib.config.parse_config), so it
        # comes before describe(), or this would report UTC for a node on another clock.
        config = load_config(str(config_path))
    except Exception as exc:  # noqa: BLE001 - no config is a fact about the install, not an error.
        config_error = str(exc)
    facts = timezone_lib.describe()
    node_id = timezone_lib.node_id(config)
    hostname = socket.gethostname()
    data = {
        **facts,
        "node_id": node_id,
        "node_role": str(getattr(config, "node_role", "") or "master"),
        "hostname": hostname,
        "source": ("env" if timezone_lib.declaration_from_env()
                   else ("config.json" if config is not None else "default")),
        "set": set_zone or None,
        "app_version": dbabrain.__version__,
        "recorded": False,
    }
    if config_error:
        data["config_error"] = config_error
    if (args.record or args.list_nodes) and config is None:
        raise SystemExit(f"--record and --list need the store config.json names: {config_error}")

    # The store only when it is asked for: reporting this node needs none.
    store = (DbaBrainStore.from_config(config, key=_resolved_key(args),
                                    password=getattr(args, "password", None))
             if args.record or args.list_nodes else None)
    if args.record:
        store.record_runtime_node(
            node_id=node_id, node_role=config.node_role, hostname=hostname,
            timezone_name=str(facts["timezone"]),
            utc_offset_minutes=int(facts["utc_offset_minutes"]),
            tz_abbreviation=str(facts["tz_abbreviation"]),
            app_version=dbabrain.__version__,
        )
        data["recorded"] = True
    # Listed whenever asked, and always after a record, so the operator sees the row they just
    # wrote beside the other node's — which is the comparison the whole table is for.
    if args.list_nodes or args.record:
        data["nodes"] = store.list_runtime_nodes()

    listing = timezone_lib.listing(data)
    if getattr(args, "format", "json") == "txt":
        print(listing)
        return 0
    return response.emit(response.ok(
        "timezone",
        message=f"{data['timezone']} ({data['utc_offset']}) on {node_id}",
        data={"listing": listing, **data},
        metrics={"utc_offset_minutes": int(facts["utc_offset_minutes"]),
                 "node_count": len(data.get("nodes") or [])},
    ))


def main(argv: list[str] | None = None) -> int:
    line_by_line()
    argv = list(argv if argv is not None else sys.argv[1:])
    found = _split_json_command(argv)
    if found is not None:
        command, rest = found
        return _JSON_COMMANDS[command](rest)

    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "handler"):
        parser.print_help()
        return 0
    try:
        # Export the passphrase so nested helpers resolve secrets the same way the daemon's
        # children do.
        secret_text.set_key_env(getattr(args, "key", None), getattr(args, "key_base64", None))
        return int(args.handler(args))
    except (migration.MigrationError, postgres_store.PostgresStoreError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - CLI boundary.
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
