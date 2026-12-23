"""The runtime store: ``DbaBrainStore``, composed of its table families.

Until 2026-10-03 this was one 3,400-line module. The 0.26.0 refactor (Q11,
``audits/20261002_audit_typed_requests_and_errors.md`` section 5) split it by table family -
``store_job_runs``, ``store_telegram``, ``store_reports``, ``store_sql_runs`` (one mixin each) - with
what they share in ``store_base`` and the schema and migrations in ``store_schema``. ``DbaBrainStore``
keeps its name, its constructor, ``initialize`` and ``connect`` here, and every name the module
used to define is re-exported, so no caller changes an import.
"""

from __future__ import annotations

from pathlib import Path

from dbabrain.lib.config import StoreConfig
from dbabrain.db import backend as backend_mod
from dbabrain.db import store_keys
from dbabrain.db.backend import StoreTarget
from dbabrain.db.store_base import (  # noqa: F401 - re-exported: every name kept its address
    RunAlreadyClaimed,
    SCHEMA_VERSION,
    _APP_COMMAND_REQUEST_ARCHIVE_COLUMNS,
    _JOB_RUN_ARCHIVE_COLUMNS,
    _archive_requests_for_runs,
    _claim_pid,
    _claim_started,
    utc_now_text,
)
from dbabrain.db.store_schema import (  # noqa: F401 - re-exported
    SCHEMA_SQL,
    _close_duplicate_running,
    _redacted_raw_json,
    _table_columns,
    add_invite_columns,
    add_relay_request_columns,
    ensure_metric_results_table,
    ensure_sqlite_column,
    mcp_schema_sql,
    migrate_report_send_state_table,
    migrate_reports_table,
    migrate_telegram_command_messages_table,
    migrate_telegram_send_messages_table,
    prepare_run_claims,
    rebuild_reports_table_if_needed,
    seed_report_types,
    source_expr,
)
from dbabrain.db.store_job_runs import JobRunsMixin
from dbabrain.db.store_telegram import TelegramMixin
from dbabrain.db.store_reports import ReportsMixin
from dbabrain.db.store_sql_runs import SqlRunsMixin
from dbabrain.db.scheduler_lease import SchedulerLeaseMixin

#: The key this store's schema version is kept under in ``schema_meta`` - the class's name before
#: 0.29.0. It is a row in every existing store, not a name in the code: renamed, every store would
#: read as never initialised and rebuild its schema on the first start after the upgrade.
SCHEMA_OWNER = "DbOpsStore"
#: The row ``db.cli check`` reads the store's schema version from, under the same rule.
SCHEMA_ROW = "db_ops"


class DbaBrainStore(JobRunsMixin, TelegramMixin, ReportsMixin, SqlRunsMixin, SchedulerLeaseMixin):
    """The dbabrain runtime store.

    Runs on SQLite or PostgreSQL, decided by ``data/store_config.json``. A bare path still means
    SQLite (every existing caller and test passes one); use :meth:`from_config` to follow the
    declared backend. See :mod:`dbabrain.db.backend` and ``docs/01_runtime_store.md``.
    """

    def __init__(
        self,
        source: "str | Path | StoreTarget | StoreConfig",
        *,
        key: str | None = None,
        password: str | None = None,
    ) -> None:
        self.target = StoreTarget.coerce(source, key=key, password=password)
        # Kept as an attribute because callers, tests and schema_export read it directly.
        self.sqlite_path = self.target.sqlite_path

    @classmethod
    def from_config(cls, config, *, key: str | None = None, password: str | None = None) -> "DbaBrainStore":
        """Open the store the config declares - SQLite or PostgreSQL."""
        return cls(StoreTarget.from_config(config, key=key, password=password))

    @property
    def backend(self) -> str:
        return self.target.store.backend

    def initialize(self, *, force: bool = False) -> None:
        """Create/upgrade this store's schema.

        ``force`` skips both the in-process memo and the recorded schema version, so the DDL and the
        additive migrations run even when everything looks current. That is what
        ``dbabrain.db.cli init`` uses: an explicit "build the schema" request should do the work, and
        it is the only way to re-run a repair (an identity-sequence resync, say) on a store whose
        recorded version has not changed.
        """
        # Called at the top of ~40 methods here. Once per process is enough - see
        # dbabrain.db.backend.schema_is_ready for why that matters on PostgreSQL.
        if not force and backend_mod.schema_is_ready(SCHEMA_OWNER, self.target):
            return
        # Cross-process check: the daemon's app commands are new processes every run, so the
        # in-process memo above never helps them. schema_meta answers "already built?" with one
        # indexed SELECT instead of ~55 DDL statements per process.
        if not force and backend_mod.remote_schema_is_current(self.target, SCHEMA_OWNER, SCHEMA_VERSION):
            backend_mod.mark_schema_ready(SCHEMA_OWNER, self.target)
            return
        self.target.prepare()
        with self.connect() as conn:
            backend_mod.acquire_schema_lock(conn)
            # Before the schema script, because the script creates the claim indexes and they
            # cannot be built over a table that is missing a column or already holds duplicates.
            prepare_run_claims(conn)
            conn.executescript(SCHEMA_SQL)
            migrate_telegram_command_messages_table(conn)
            migrate_telegram_send_messages_table(conn)
            migrate_reports_table(conn)
            migrate_report_send_state_table(conn)
            ensure_metric_results_table(conn)
            ensure_sqlite_column(
                conn,
                table_name="telegram_command_messages",
                column_name="command_status",
                column_sql="command_status INTEGER NOT NULL DEFAULT 0",
            )
            ensure_sqlite_column(
                conn,
                table_name="telegram_command_messages",
                column_name="processed_at",
                column_sql="processed_at TIMESTAMPTZ NULL",
            )
            ensure_sqlite_column(
                conn,
                table_name="telegram_command_messages",
                column_name="process_note",
                column_sql="process_note VARCHAR(4000) NULL",
            )
            ensure_sqlite_column(
                conn,
                table_name="telegram_command_messages",
                column_name="command_id",
                column_sql="command_id INTEGER NULL",
            )
            ensure_sqlite_column(
                conn,
                table_name="telegram_command_messages",
                column_name="reply_message_id",
                column_sql="reply_message_id INTEGER NULL",
            )
            # A command message stays command_status=0 (pending) until its action finishes. The
            # Telegram workflow runs every second, so a command that takes longer than one cycle
            # — or a workflow that is killed mid-action — would be picked up and dispatched
            # again. claimed_at is the ownership marker that makes the pick-up exclusive.
            ensure_sqlite_column(
                conn,
                table_name="telegram_command_messages",
                column_name="claimed_at",
                column_sql="claimed_at TIMESTAMPTZ NULL",
            )
            ensure_sqlite_column(
                conn,
                table_name="telegram_conversation_states",
                column_name="claimed_at",
                column_sql="claimed_at TIMESTAMPTZ NULL",
            )
            # What kind of message this is, so the send layer stops guessing it from the text.
            # Nullable and never backfilled: an existing row says nothing and keeps falling back
            # to the header heuristic, so this migration cannot change what any queued message
            # already looks like.
            ensure_sqlite_column(
                conn,
                table_name="telegram_send_messages",
                column_name="message_type",
                column_sql="message_type VARCHAR(4000) NULL",
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS ix_telegram_command_messages_command_id
                    ON telegram_command_messages (command_id);
                """
            )
            # Schema 8 (2.3.0.1): the MCP users and every MCP request; 9 (2.3): the node's registration. New tables
            # only, so an existing store gets them from the same IF NOT EXISTS script the next time its version is
            # read as older.
            conn.executescript(mcp_schema_sql(self.target.store.backend))
            # 10 (2.3): dbabrain.dev's request id of a relayed call - a column added, never a table rebuilt.
            add_relay_request_columns(conn)
            add_invite_columns(conn)
            # 12 (2.6.0.3): the store's own list CHECKs by a name of ours, held as the catalog's - never dropped here.
            if not self.target.is_sqlite:
                from dbabrain.db.backup_catalog import hold_store_checks

                hold_store_checks(conn)
            # The same marker rule as every owner (G-09): the date moves with the version, never lowered.
            backend_mod.record_schema_version(conn, SCHEMA_ROW, SCHEMA_VERSION)
            # Rows copied in with their ids (the rebuilds before 2.3, a migration tool) do not advance a
            # PostgreSQL identity sequence. Re-base them before anything inserts.
            backend_mod.resync_identity_sequences(conn)
            # 2.0.0: every table has its primary key - a SQLite store's archives held to it here (2.3: read, never rebuilt).
            if self.target.is_sqlite:
                from dbabrain.db.archive_keys import require_keyed_sqlite_archives

                require_keyed_sqlite_archives(conn)
            # 1.531: a key not had in its lock wait leaves the version where it was - the next process tries again.
            if self.target.is_sqlite or store_keys.hold_foreign_keys(conn, store_keys.MAIN_TABLES):
                backend_mod.record_schema_version(conn, SCHEMA_OWNER, SCHEMA_VERSION)
        backend_mod.mark_schema_ready(SCHEMA_OWNER, self.target)
        backend_mod.mark_schema_ready(SCHEMA_OWNER, self.target)

    def connect(self):
        return self.target.connect()
