"""The runtime store's schema and its migrations - the SQL that makes a store, and what upgrades one.

Split out of ``db/store.py`` on 2026-10-03 (see ``db/store_base.py``). ``DbaBrainStore.initialize``
runs it; ``db/store.py`` re-exports every name.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from dbabrain.db.store_base import utc_now_text
from dbabrain.lib import errors




SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_meta
(
    schema_name VARCHAR(4000) NOT NULL PRIMARY KEY,
    schema_version INTEGER NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS job_runs
(
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    started_at TIMESTAMPTZ NULL,
    finished_at TIMESTAMPTZ NULL,
    job_code VARCHAR(4000) NOT NULL,
    level VARCHAR(4000) NOT NULL CHECK (level IN ('logging', 'warning', 'error', 'critical')),
    status VARCHAR(4000) NOT NULL,
    message TEXT NOT NULL,
    duration_ms INTEGER NULL CHECK (duration_ms IS NULL OR duration_ms >= 0),
    error_text TEXT NULL,
    host_name VARCHAR(4000) NULL,
    -- The unit of work this row claims exclusively, or NULL for a row that claims nothing.
    -- A backup job, a restore and a `sync` app command set it to their own code; an `async` app
    -- command leaves it NULL, because the daemon is meant to call it while another copy is still
    -- running and the duplicates it must avoid are the *tasks inside it*, not itself.
    claim_key VARCHAR(4000) NULL,
    metadata_json JSON NOT NULL DEFAULT '{}',
    CHECK (json_valid(metadata_json))
);

CREATE INDEX IF NOT EXISTS ix_job_runs_created_at
    ON job_runs (created_at DESC);

CREATE INDEX IF NOT EXISTS ix_job_runs_job_code_created_at
    ON job_runs (job_code, created_at DESC);

-- The same reads for jobs: the newest row of each job_code (every daemon cycle), "did a run start
-- since" before every claim, and every row still running - that one asks lower(status), which no
-- (status, ...) index answers, so each call read all 1.2 M rows (4.2 M sequential scans). The running
-- rows are a handful, so their index is a few entries. Built first on a live store, as above.
CREATE INDEX IF NOT EXISTS ix_job_runs_job_code_log_id
    ON job_runs (job_code, log_id DESC);

CREATE INDEX IF NOT EXISTS ix_job_runs_job_code_started_at
    ON job_runs (job_code, started_at DESC);

CREATE INDEX IF NOT EXISTS ix_job_runs_running
    ON job_runs (log_id) WHERE lower(status) = 'running';

-- The same claim for app commands, backup jobs and restores. A second restore started 47 minutes
-- into the first because the check that should have stopped it was a read taken before the
-- decision rather than the decision itself.
CREATE UNIQUE INDEX IF NOT EXISTS ux_job_runs_claim
    ON job_runs (claim_key, COALESCE(host_name, ''))
    WHERE claim_key IS NOT NULL AND lower(status) = 'running';

CREATE INDEX IF NOT EXISTS ix_job_runs_level_created_at
    ON job_runs (level, created_at DESC);

CREATE INDEX IF NOT EXISTS ix_job_runs_status_created_at
    ON job_runs (status, created_at DESC);

-- Rows aged out of job_runs. Same shape plus archived_at, and deliberately *without* job_runs'
-- indexes: this table is written by the archive sweep and read by hand, so the indexes would
-- cost write time on every sweep and earn nothing. (metric_results_archive was the same trade -
-- 1.1 GB, 27 index scans in its lifetime - once; agents trace a past day in it, so it now has the
-- live table's (server_id, metric_code, collected_at) index; see metric_store.py.)
--
-- job_runs is the busiest table in the store - the daemon appends to it on every app-command
-- start and finish - and nothing pruned it, so it reached ~1M rows / 965 MB with the oldest row
-- 2.5 months back. Rows are moved, never deleted: an incident review needs the run history that
-- is by then well past any live retention window.
CREATE TABLE IF NOT EXISTS job_runs_history
(
    log_id INTEGER PRIMARY KEY,
    created_at TIMESTAMPTZ,
    started_at TIMESTAMPTZ NULL,
    finished_at TIMESTAMPTZ NULL,
    job_code VARCHAR(4000),
    level VARCHAR(4000),
    status VARCHAR(4000),
    message TEXT,
    duration_ms INTEGER NULL,
    error_text TEXT NULL,
    host_name VARCHAR(4000) NULL,
    metadata_json JSON,
    archived_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS ix_job_runs_history_created_at
    ON job_runs_history (created_at DESC);

CREATE TABLE IF NOT EXISTS sql_runs
(
    sql_run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    run_key VARCHAR(4000) NOT NULL,
    sql_id INTEGER NOT NULL,
    sql_code VARCHAR(4000) NOT NULL,
    target_no INTEGER NOT NULL,
    server_id VARCHAR(4000) NOT NULL,
    db_type VARCHAR(4000) NOT NULL,
    service_name VARCHAR(4000) NOT NULL,
    instance_name VARCHAR(4000) NOT NULL DEFAULT '',
    database_name VARCHAR(4000) NULL,
    credential_name VARCHAR(4000) NOT NULL,
    status VARCHAR(4000) NOT NULL,
    level VARCHAR(4000) NOT NULL CHECK (level IN ('logging', 'warning', 'error', 'critical')),
    message TEXT NOT NULL,
    started_at TIMESTAMPTZ NULL,
    finished_at TIMESTAMPTZ NULL,
    duration_ms INTEGER NULL CHECK (duration_ms IS NULL OR duration_ms >= 0),
    row_count INTEGER NULL,
    result_json JSON NOT NULL DEFAULT '{}',
    error_text TEXT NULL,
    -- Which machine is running this. `job_runs` has carried it from the start; `sql_runs` did not,
    -- and a claim cannot be keyed on a value that lives inside metadata_json.
    host_name VARCHAR(4000) NULL,
    metadata_json JSON NOT NULL DEFAULT '{}',
    CHECK (json_valid(result_json)),
    CHECK (json_valid(metadata_json))
);

CREATE INDEX IF NOT EXISTS ix_sql_runs_run_key_created_at
    ON sql_runs (run_key, created_at DESC);

-- The scan's reads by task-and-target: the newest run of each key, walked key by key
-- (store_base.latest_row_per_key_sql), and "did a run start since" (sql_run_started_since). On
-- (run_key, created_at) alone the first read every whole table and the second every row of its key:
-- 1.56 M sequential scans of a 10 GB table by the day the worker's CPUs were found saturated. On a live
-- store build them first with `db.cli build-index --name <index> --apply` (CONCURRENTLY).
CREATE INDEX IF NOT EXISTS ix_sql_runs_run_key_run_id
    ON sql_runs (run_key, sql_run_id DESC);

CREATE INDEX IF NOT EXISTS ix_sql_runs_run_key_started_at
    ON sql_runs (run_key, started_at DESC);

-- **The claim.** At most one running row per (task+target, host). A scheduler takes its turn by
-- INSERTing this row: whoever the index accepts owns the run, and whoever it refuses skips the
-- task. Before this, "is it already running?" was a SELECT followed by an INSERT, which is safe
-- only while exactly one scan process exists - and the moment a scan is allowed to overlap another
-- (a long task, a scan past its app-command timeout), both read "not running" and both start.
-- Eight duplicate production SQL runs are what that costs.
--
-- Keyed WITH the host: two nodes sharing one schema are governed by node_role and R9, not by this
-- index, and a crashed node must not be able to block a healthy one forever. The predicate is
-- lower(status) because this store holds both spellings - the daemon writes 'running' and
-- backup_restore writes 'RUNNING' - and an index that saw only one of them would guard only half
-- the rows while looking complete.
CREATE UNIQUE INDEX IF NOT EXISTS ux_sql_runs_claim
    ON sql_runs (run_key, COALESCE(host_name, '')) WHERE lower(status) = 'running';

CREATE INDEX IF NOT EXISTS ix_sql_runs_sql_code_created_at
    ON sql_runs (sql_code, created_at DESC);

CREATE INDEX IF NOT EXISTS ix_sql_runs_status_created_at
    ON sql_runs (status, created_at DESC);

-- Aged SQL task runs: sql_runs' own columns and archived_at, as job_runs_history is to job_runs. Moved, never dropped.
--
-- Two readers look here beside sql_runs, each on its own index: an SLA graded from a task's runs, whose window must
-- not end where the move age does, and the history of one task (sql-run-history).
CREATE TABLE IF NOT EXISTS sql_runs_history
(
    sql_run_id INTEGER PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL,
    run_key VARCHAR(4000) NOT NULL,
    sql_id INTEGER NOT NULL,
    sql_code VARCHAR(4000) NOT NULL,
    target_no INTEGER NOT NULL,
    server_id VARCHAR(4000) NOT NULL,
    db_type VARCHAR(4000) NOT NULL,
    service_name VARCHAR(4000) NOT NULL,
    instance_name VARCHAR(4000) NOT NULL,
    database_name VARCHAR(4000) NULL,
    credential_name VARCHAR(4000) NOT NULL,
    status VARCHAR(4000) NOT NULL,
    level VARCHAR(4000) NOT NULL,
    message TEXT NOT NULL,
    started_at TIMESTAMPTZ NULL,
    finished_at TIMESTAMPTZ NULL,
    duration_ms INTEGER NULL,
    row_count INTEGER NULL,
    result_json JSON NOT NULL DEFAULT '{}',
    error_text TEXT NULL,
    host_name VARCHAR(4000) NULL,
    metadata_json JSON NOT NULL DEFAULT '{}',
    archived_at TIMESTAMPTZ NOT NULL,
    CHECK (json_valid(result_json)),
    CHECK (json_valid(metadata_json))
);

CREATE INDEX IF NOT EXISTS ix_sql_runs_history_sql_code_started_at
    ON sql_runs_history (sql_code, started_at);

CREATE INDEX IF NOT EXISTS ix_sql_runs_history_sql_id_run_id
    ON sql_runs_history (sql_id, sql_run_id DESC);

CREATE TABLE IF NOT EXISTS telegram_messages
(
    telegram_message_id INTEGER PRIMARY KEY AUTOINCREMENT,
    update_id INTEGER NULL,
    message_id INTEGER NOT NULL,
    message_date TIMESTAMPTZ NULL,
    chat_id VARCHAR(4000) NOT NULL,
    chat_type VARCHAR(4000) NULL,
    user_id VARCHAR(4000) NULL,
    text TEXT NULL,
    raw_json JSON NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    CHECK (json_valid(raw_json)),
    UNIQUE (chat_id, message_id)
);

CREATE INDEX IF NOT EXISTS ix_telegram_messages_update_id
    ON telegram_messages (update_id);

CREATE INDEX IF NOT EXISTS ix_telegram_messages_chat_date
    ON telegram_messages (chat_id, message_date DESC);

CREATE INDEX IF NOT EXISTS ix_telegram_messages_user_date
    ON telegram_messages (user_id, message_date DESC);

CREATE TABLE IF NOT EXISTS telegram_command_messages
(
    telegram_command_message_id INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_message_id INTEGER NULL,
    update_id INTEGER NULL,
    message_id INTEGER NOT NULL,
    message_date TIMESTAMPTZ NULL,
    chat_id VARCHAR(4000) NOT NULL,
    chat_type VARCHAR(4000) NULL,
    user_id VARCHAR(4000) NULL,
    text TEXT NULL,
    command_prefix VARCHAR(4000) NOT NULL,
    command_payload VARCHAR(4000) NULL,
    command_id INTEGER NULL,
    command_status INTEGER NOT NULL DEFAULT 0 CHECK (command_status IN (-2, -1, 0, 1)),
    reply_message_id INTEGER NULL,
    processed_at TIMESTAMPTZ NULL,
    process_note VARCHAR(4000) NULL,
    raw_json JSON NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    CHECK (json_valid(raw_json)),
    FOREIGN KEY (telegram_message_id) REFERENCES telegram_messages (telegram_message_id),
    UNIQUE (chat_id, message_id)
);

CREATE INDEX IF NOT EXISTS ix_telegram_command_messages_update_id
    ON telegram_command_messages (update_id);

CREATE INDEX IF NOT EXISTS ix_telegram_command_messages_chat_date
    ON telegram_command_messages (chat_id, message_date DESC);

CREATE INDEX IF NOT EXISTS ix_telegram_command_messages_user_date
    ON telegram_command_messages (user_id, message_date DESC);

CREATE INDEX IF NOT EXISTS ix_telegram_command_messages_prefix_date
    ON telegram_command_messages (command_prefix, message_date DESC);

CREATE INDEX IF NOT EXISTS ix_telegram_command_messages_status_date
    ON telegram_command_messages (command_status, message_date ASC);

CREATE TABLE IF NOT EXISTS telegram_conversation_states
(
    state_id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id VARCHAR(4000) NOT NULL,
    user_id VARCHAR(4000) NOT NULL,
    command_id INTEGER NOT NULL,
    command_text TEXT NOT NULL,
    state_key VARCHAR(4000) NOT NULL,
    status VARCHAR(4000) NOT NULL DEFAULT 'waiting',
    wait_after_message_id INTEGER NOT NULL,
    source_telegram_command_message_id INTEGER NULL,
    consumed_telegram_message_id INTEGER NULL,
    state_json JSON NOT NULL DEFAULT '{}',
    note TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at TIMESTAMPTZ NULL,
    CHECK (json_valid(state_json))
);

CREATE INDEX IF NOT EXISTS ix_telegram_conversation_states_status_created
    ON telegram_conversation_states (status, created_at ASC);

CREATE INDEX IF NOT EXISTS ix_telegram_conversation_states_chat_user_status
    ON telegram_conversation_states (chat_id, user_id, status);

-- What the operator was asked, what they answered, and which question is live right now.
--
-- `telegram_conversation_states` answers only "what is this run waiting for": the answers live in
-- a positional `args` list inside `state_json`, the prompt that produced each one is not kept, and
-- a row is marked `replaced` as the run moves on. So "which step is the operator on, what were
-- they shown, and what did they say" could not be answered from the store at all -- which is
-- exactly what a workflow with branching and a Back button has to be able to answer.
--
-- One row per *asked* step. A re-ask after Back is a NEW row rather than an update, because it is
-- a new question at a new moment; the old row keeps status='back' and the answer that was undone.
-- Exactly one row per run is 'active', and that is the definition of "the live step".
CREATE TABLE IF NOT EXISTS telegram_workflow_steps
(
    workflow_step_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_key VARCHAR(4000) NOT NULL,
    chat_id VARCHAR(4000) NOT NULL,
    user_id VARCHAR(4000) NOT NULL,
    command_id INTEGER NOT NULL,
    command_text TEXT NOT NULL,
    step_no INTEGER NOT NULL,
    parameter_name VARCHAR(4000) NOT NULL,
    parameter_position INTEGER NOT NULL,
    status VARCHAR(4000) NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'answered', 'rejected', 'skipped', 'back', 'cancelled',
                          'abandoned')),
    prompt_text VARCHAR(4000) NOT NULL DEFAULT '',
    options_json JSON NOT NULL DEFAULT '[]',
    controls_json JSON NOT NULL DEFAULT '[]',
    answer_text TEXT NULL,
    -- 'option' means the answer matched one of the values offered, 'text' that it did not. With a
    -- reply keyboard a tap and the same word typed by hand arrive as the same Telegram message, so
    -- this column does NOT claim to know which one happened -- see the plan's 8a.
    answer_kind VARCHAR(4000) NULL
        CHECK (answer_kind IN ('option', 'text', 'inline', 'skip', 'back', 'cancel',
                              'auto', 'file')),
    is_secret BOOLEAN NOT NULL DEFAULT FALSE,
    state_id INTEGER NULL,
    prompt_send_tlgmsg_id INTEGER NULL,
    answer_telegram_message_id INTEGER NULL,
    asked_at TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    answered_at TIMESTAMPTZ NULL,
    CHECK (json_valid(options_json)),
    CHECK (json_valid(controls_json)),
    FOREIGN KEY (state_id) REFERENCES telegram_conversation_states (state_id),
    UNIQUE (run_key, step_no)
);

CREATE INDEX IF NOT EXISTS ix_telegram_workflow_steps_run
    ON telegram_workflow_steps (run_key, step_no);

CREATE INDEX IF NOT EXISTS ix_telegram_workflow_steps_active
    ON telegram_workflow_steps (status, asked_at DESC);

CREATE TABLE IF NOT EXISTS telegram_send_messages
(
    send_tlgmsg_id INTEGER PRIMARY KEY AUTOINCREMENT,
    row_ins_date TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    tlgchat_id VARCHAR(4000) NULL,
    list_tlguser_id VARCHAR(4000) NULL,
    message_text TEXT NOT NULL,
    entities JSON NULL,
    note TEXT NOT NULL DEFAULT '',
    host VARCHAR(4000) NOT NULL DEFAULT '',
    os_user VARCHAR(4000) NOT NULL DEFAULT '',
    ip_address VARCHAR(4000) NOT NULL DEFAULT '',
    send_status INTEGER NOT NULL DEFAULT 0 CHECK (send_status IN (-1, 0, 1, 2)),
    send_date TIMESTAMPTZ NULL,
    message_id INTEGER NULL,
    reply_message_id INTEGER NULL,
    source_type VARCHAR(4000) NULL,
    source_id VARCHAR(4000) NULL,
    -- What the producer says this message IS: started/success/failed/warning/running/critical,
    -- or 'plain' for a message that carries no status (a command reply, a listing). NULL means
    -- the producer did not say, and the send layer falls back to reading the header. See
    -- dbabrain.telegram.severity.
    message_type VARCHAR(4000) NULL,
    metadata_json JSON NOT NULL DEFAULT '{}',
    CHECK (json_valid(metadata_json))
);

CREATE INDEX IF NOT EXISTS ix_telegram_send_messages_status_created
    ON telegram_send_messages (send_status, row_ins_date ASC);

CREATE INDEX IF NOT EXISTS ix_telegram_send_messages_chat_created
    ON telegram_send_messages (tlgchat_id, row_ins_date DESC);

CREATE TABLE IF NOT EXISTS telegram_background_tasks
(
    task_id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    chat_id VARCHAR(4000) NOT NULL,
    message_id INTEGER NULL,
    user_id VARCHAR(4000) NOT NULL,
    command_id INTEGER NOT NULL,
    command_text TEXT NOT NULL,
    source_id VARCHAR(4000) NOT NULL,
    pid INTEGER NOT NULL,
    stdout_path VARCHAR(4000) NOT NULL,
    stderr_path VARCHAR(4000) NOT NULL,
    status VARCHAR(4000) NOT NULL DEFAULT 'running',
    result_json JSON NULL,
    task_data JSON NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS ix_telegram_background_tasks_status
    ON telegram_background_tasks (status, created_at ASC);

CREATE TABLE IF NOT EXISTS runtime_nodes
(
    node_id VARCHAR(4000) NOT NULL PRIMARY KEY,
    node_role VARCHAR(4000) NOT NULL DEFAULT 'master',
    hostname VARCHAR(4000) NOT NULL DEFAULT '',
    timezone VARCHAR(4000) NOT NULL DEFAULT 'UTC',
    utc_offset_minutes INTEGER NOT NULL DEFAULT 0,
    tz_abbreviation VARCHAR(4000) NOT NULL DEFAULT '',
    app_version VARCHAR(4000) NOT NULL DEFAULT '',
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX IF NOT EXISTS ix_runtime_nodes_updated_at
    ON runtime_nodes (updated_at DESC);

-- Schema 15 (one node down and the other goes on; one node upgraded while the other works). Which node schedules: ONE
-- row, taken and renewed by one conditional UPDATE each (db.scheduler_lease). expires_at is the store's clock,
-- written and compared here by every node - a node's own clock decides nothing (the worker's is set back a minute a
-- day). lease_number goes up when the holder changes and never comes down: a run is written only while the lease
-- still names its node and number, so a pass an earlier holder left can claim nothing. holder_node '' is "nobody
-- yet"; a release keeps the holder and ends expires_at, so the same node takes it again under the same number. The
-- handover_* columns are an ask: the node named takes the lease though it has not ended.
CREATE TABLE IF NOT EXISTS scheduler_lease
(
    one_row INTEGER NOT NULL PRIMARY KEY CHECK (one_row = 1),
    lease_number INTEGER NOT NULL CHECK (lease_number >= 0),
    holder_node VARCHAR(4000) NOT NULL DEFAULT '',
    holder_host VARCHAR(4000) NOT NULL DEFAULT '',
    holder_version VARCHAR(4000) NOT NULL DEFAULT '',
    acquired_at TIMESTAMPTZ NULL,
    renewed_at TIMESTAMPTZ NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    previous_node VARCHAR(4000) NOT NULL DEFAULT '',
    handover_to VARCHAR(4000) NOT NULL DEFAULT '',
    handover_asked_at TIMESTAMPTZ NULL,
    handover_asked_by VARCHAR(4000) NOT NULL DEFAULT '',
    handover_until TIMESTAMPTZ NULL,
    updated_at TIMESTAMPTZ NOT NULL
);

-- One row per node that runs a daemon, keyed by the tool root's identity (lib.node_identity), holder or standby:
-- seen_at is the store's clock at its last report. It is how the holder tells a node still working (its runs of a
-- command are waited for) from one that is silent (its open runs stay open and hold nothing), and how a second
-- machine started on a copy of another's runtime/node_identity is refused (daemon_instance is one process's own).
-- Never deleted: a node that is gone is state 'gone', by the operator's word, with who said so and why.
CREATE TABLE IF NOT EXISTS scheduler_nodes
(
    node_identity VARCHAR(4000) NOT NULL PRIMARY KEY,
    host_name VARCHAR(4000) NOT NULL DEFAULT '',
    daemon_pid INTEGER NULL,
    daemon_instance VARCHAR(4000) NOT NULL DEFAULT '',
    app_version VARCHAR(4000) NOT NULL DEFAULT '',
    node_role VARCHAR(4000) NOT NULL DEFAULT '',
    state VARCHAR(4000) NOT NULL CHECK (state IN ('running', 'stopped', 'gone')),
    lease_seconds INTEGER NULL,
    started_at TIMESTAMPTZ NULL,
    seen_at TIMESTAMPTZ NOT NULL,
    stopped_at TIMESTAMPTZ NULL,
    gone_at TIMESTAMPTZ NULL,
    gone_by VARCHAR(4000) NOT NULL DEFAULT '',
    gone_reason VARCHAR(4000) NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS report_types
(
    report_type VARCHAR(4000) NOT NULL PRIMARY KEY,
    report_type_name VARCHAR(4000) NOT NULL,
    report_level VARCHAR(4000) NOT NULL CHECK (report_level IN ('logging', 'warning', 'critical')),
    description TEXT NOT NULL DEFAULT '',
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at TIMESTAMPTZ NULL
);

CREATE INDEX IF NOT EXISTS ix_report_types_level_active
    ON report_types (report_level, active);

CREATE TABLE IF NOT EXISTS reports
(
    report_id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_code VARCHAR(4000) NOT NULL,
    report_name VARCHAR(4000) NOT NULL,
    report_type VARCHAR(4000) NOT NULL,
    report_level VARCHAR(4000) NOT NULL CHECK (report_level IN ('logging', 'warning', 'critical')),
    status VARCHAR(4000) NOT NULL DEFAULT 'created' CHECK (status IN ('created', 'pushed', 'skipped', 'failed')),
    report_text TEXT NOT NULL,
    source_type VARCHAR(4000) NULL,
    source_id VARCHAR(4000) NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    pushed_at TIMESTAMPTZ NULL,
    telegram_send_message_id INTEGER NULL,
    metadata_json JSON NOT NULL DEFAULT '{}',
    CHECK (json_valid(metadata_json)),
    FOREIGN KEY (report_type) REFERENCES report_types (report_type)
);

CREATE INDEX IF NOT EXISTS ix_reports_status_created
    ON reports (status, created_at ASC);

CREATE INDEX IF NOT EXISTS ix_reports_type_level_created
    ON reports (report_type, report_level, created_at DESC);

CREATE INDEX IF NOT EXISTS ix_reports_code_created
    ON reports (report_code, created_at DESC);
"""


def prepare_run_claims(conn) -> dict[str, int]:
    """Make an existing store fit to carry the claim indexes. Runs **before** the schema script.

    Two things have to be true before ``ux_sql_runs_claim`` and ``ux_job_runs_claim`` can be
    created, and neither is true of a store that has been running:

    * ``sql_runs`` needs its ``host_name`` column. ``CREATE TABLE IF NOT EXISTS`` will not add a
      column to a table that already exists, and the index names it.
    * There must be no key already holding **two** ``running`` rows. Every node that was killed
      mid-run left one behind, and a shared schema can hold several; a unique index over that
      data does not fail loudly at the right person, it fails at whoever next runs ``init``.

    The duplicates are closed, not deleted — the newest row of each key keeps running and the older
    ones become ``timeout``, which is what they always were in fact. Returns what it closed, so the
    upgrade can say so rather than doing it silently.
    """
    closed = {"sql_runs": 0, "job_runs": 0}
    if _table_columns(conn, "sql_runs"):
        ensure_sqlite_column(conn, table_name="sql_runs", column_name="host_name",
                             column_sql="host_name VARCHAR(4000) NULL")
        closed["sql_runs"] = _close_duplicate_running(
            conn, table="sql_runs", id_column="sql_run_id", key_column="run_key")
    if _table_columns(conn, "job_runs"):
        ensure_sqlite_column(conn, table_name="job_runs", column_name="claim_key",
                             column_sql="claim_key VARCHAR(4000) NULL")
        closed["job_runs"] = _close_duplicate_running(
            conn, table="job_runs", id_column="log_id", key_column="claim_key")
    return closed


def _table_columns(conn, table_name: str) -> set[str]:
    """The table's columns, or an empty set when it does not exist yet (a fresh store)."""
    try:
        return {row["name"] for row in conn.execute(f"PRAGMA table_info({table_name});")}
    except Exception:  # noqa: BLE001 - "no such table" differs per backend and means the same here.
        return set()


def _close_duplicate_running(conn, *, table: str, id_column: str, key_column: str) -> int:
    """Leave the newest ``running`` row per (key, host) and close the rest."""
    rows = conn.execute(
        f"""
        SELECT {id_column} AS row_id, {key_column} AS claim_key,
               COALESCE(host_name, '') AS claim_host
          FROM {table}
         WHERE lower(status) = 'running' AND {key_column} IS NOT NULL
         ORDER BY {id_column} DESC;
        """
    ).fetchall()
    seen: set[tuple[str, str]] = set()
    stale: list[int] = []
    for row in rows:
        key = (str(row["claim_key"]), str(row["claim_host"]))
        if key in seen:
            stale.append(int(row["row_id"]))
            continue
        seen.add(key)
    for row_id in stale:
        conn.execute(
            f"""
            UPDATE {table}
               SET status = 'timeout',
                   finished_at = ?,
                   error_text = COALESCE(error_text, '')
                       || 'closed by the schema 5 upgrade: a second running row for the same key'
             WHERE {id_column} = ?;
            """,
            (utc_now_text(), row_id),
        )
    return len(stale)


def ensure_sqlite_column(
    conn: sqlite3.Connection,
    *,
    table_name: str,
    column_name: str,
    column_sql: str,
) -> None:
    columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table_name});")}
    if column_name not in columns:
        conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_sql};")


def ensure_metric_results_table(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS metric_runs
        (
            run_id INTEGER PRIMARY KEY AUTOINCREMENT,
            started_at TIMESTAMPTZ NOT NULL,
            finished_at TIMESTAMPTZ,
            status VARCHAR(4000) NOT NULL,
            target_count INTEGER,
            metric_count INTEGER,
            result_count INTEGER,
            error_count INTEGER,
            warning_count INTEGER,
            critical_count INTEGER,
            message TEXT
        );

        CREATE TABLE IF NOT EXISTS metric_results
        (
            result_id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL,
            target_id VARCHAR(4000),
            server_id VARCHAR(4000),
            ip VARCHAR(4000),
            db_type VARCHAR(4000),
            db_name VARCHAR(4000),
            metric_code VARCHAR(4000) NOT NULL,
            metric_item VARCHAR(4000),
            metric_value VARCHAR(4000),
            metric_unit VARCHAR(4000),
            -- One vocabulary, dbabrain.lib.metric_status.RESULT_STATUSES (2.1.0).
            status VARCHAR(4000) NOT NULL CONSTRAINT ck_metric_results_status
                CHECK (status IS NOT NULL AND status IN ('OK', 'LOGGING', 'WARNING', 'CRITICAL', 'ERROR', 'NO_DATA')),
            importance INTEGER,
            message TEXT,
            collected_at TIMESTAMPTZ NOT NULL,
            daily_report_created BOOLEAN NOT NULL DEFAULT FALSE,
            collector_type VARCHAR(4000),
            category VARCHAR(4000),
            error_type VARCHAR(4000),
            normalized_error_signature VARCHAR(4000)
        );

        CREATE INDEX IF NOT EXISTS ix_metric_results_collected_at ON metric_results(collected_at);
        CREATE INDEX IF NOT EXISTS ix_metric_results_target_id ON metric_results(target_id);
        CREATE INDEX IF NOT EXISTS ix_metric_results_metric_code ON metric_results(metric_code);
        CREATE INDEX IF NOT EXISTS ix_metric_results_server_metric_time
            ON metric_results(server_id, metric_code, collected_at);
        -- The newest row of each (target, metric): without it a metric that has no row yet costs
        -- a scan of the whole table on PostgreSQL (see metric_store.py).
        CREATE INDEX IF NOT EXISTS ix_metric_results_target_metric_time
            ON metric_results(target_id, metric_code, collected_at);
        -- SLA counts each target's minutes over its window from these columns alone (sla_store.minute_counts and
        -- minute_details), so with all of them in the index PostgreSQL reads it without the table: through the
        -- three-column one it fetched every row from the heap - 280 thousand rows over 23 GB for one 30-day policy,
        -- 22.6 s, and SLA ran every five minutes for 211 s on average. Key columns, not INCLUDE: SQLite reads the
        -- same statement.
        CREATE INDEX IF NOT EXISTS ix_metric_results_server_metric_time_status
            ON metric_results(server_id, metric_code, collected_at, target_id, status, error_type);
        CREATE INDEX IF NOT EXISTS ix_metric_results_status ON metric_results(status);
        -- ix_metric_results_importance is retired (index_check.RETIRED).
        -- ix_metric_results_daily_report_created is retired (index_check.RETIRED).
        """
    )
    ensure_sqlite_column(
        conn,
        table_name="metric_results",
        column_name="daily_report_created",
        column_sql="daily_report_created BOOLEAN NOT NULL DEFAULT FALSE",
    )
    ensure_sqlite_column(conn, table_name="metric_results", column_name="collector_type", column_sql="collector_type VARCHAR(4000)")
    ensure_sqlite_column(conn, table_name="metric_results", column_name="category", column_sql="category VARCHAR(4000)")
    ensure_sqlite_column(conn, table_name="metric_results", column_name="error_type", column_sql="error_type VARCHAR(4000)")
    ensure_sqlite_column(
        conn,
        table_name="metric_results",
        column_name="normalized_error_signature",
        column_sql="normalized_error_signature VARCHAR(4000)",
    )


def migrate_reports_table(conn: sqlite3.Connection) -> None:
    seed_report_types(conn)


def migrate_report_send_state_table(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS report_send_state
        (
            report_code VARCHAR(4000) NOT NULL,
            channel VARCHAR(4000) NOT NULL,
            last_sent_at TIMESTAMPTZ NULL,
            last_run_at TIMESTAMPTZ NULL,
            last_status VARCHAR(4000) NOT NULL DEFAULT '',
            last_skipped_reason VARCHAR(4000) NOT NULL DEFAULT '',
            updated_at TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            PRIMARY KEY (report_code, channel)
        );

        CREATE INDEX IF NOT EXISTS ix_report_send_state_updated
            ON report_send_state (updated_at DESC);
        """
    )
    rebuild_reports_table_if_needed(conn)
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS report_types
        (
            report_type VARCHAR(4000) NOT NULL PRIMARY KEY,
            report_type_name VARCHAR(4000) NOT NULL,
            report_level VARCHAR(4000) NOT NULL CHECK (report_level IN ('logging', 'warning', 'critical')),
            description TEXT NOT NULL DEFAULT '',
            active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            updated_at TIMESTAMPTZ NULL
        );

        CREATE TABLE IF NOT EXISTS reports
        (
            report_id INTEGER PRIMARY KEY AUTOINCREMENT,
            report_code VARCHAR(4000) NOT NULL,
            report_name VARCHAR(4000) NOT NULL,
            report_type VARCHAR(4000) NOT NULL,
            report_level VARCHAR(4000) NOT NULL CHECK (report_level IN ('logging', 'warning', 'critical')),
            status VARCHAR(4000) NOT NULL DEFAULT 'created' CHECK (status IN ('created', 'pushed', 'skipped', 'failed')),
            report_text TEXT NOT NULL,
            source_type VARCHAR(4000) NULL,
            source_id VARCHAR(4000) NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            pushed_at TIMESTAMPTZ NULL,
            telegram_send_message_id INTEGER NULL,
            metadata_json JSON NOT NULL DEFAULT '{}',
            CHECK (json_valid(metadata_json)),
            FOREIGN KEY (report_type) REFERENCES report_types (report_type)
        );

        CREATE INDEX IF NOT EXISTS ix_report_types_level_active
            ON report_types (report_level, active);

        CREATE INDEX IF NOT EXISTS ix_reports_status_created
            ON reports (status, created_at ASC);

        CREATE INDEX IF NOT EXISTS ix_reports_type_level_created
            ON reports (report_type, report_level, created_at DESC);

        CREATE INDEX IF NOT EXISTS ix_reports_code_created
            ON reports (report_code, created_at DESC);
        """
    )
    seed_report_types(conn)


def seed_report_types(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS report_types
        (
            report_type VARCHAR(4000) NOT NULL PRIMARY KEY,
            report_type_name VARCHAR(4000) NOT NULL,
            report_level VARCHAR(4000) NOT NULL CHECK (report_level IN ('logging', 'warning', 'critical')),
            description TEXT NOT NULL DEFAULT '',
            active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            updated_at TIMESTAMPTZ NULL
        );
        """
    )
    conn.executemany(
        """
        INSERT INTO report_types
        (
            report_type,
            report_type_name,
            report_level,
            description,
            active
        )
        VALUES (?, ?, ?, ?, TRUE)
        ON CONFLICT(report_type) DO UPDATE SET
            report_type_name = excluded.report_type_name,
            report_level = excluded.report_level,
            description = excluded.description,
            active = excluded.active,
            updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now');
        """,
        [
            ("instancely_logging", "Instance logging metrics report", "logging", "Instance-level normal metrics summary."),
            ("instancely_warning", "Instance warning metrics report", "warning", "Instance-level warning metrics report."),
            ("instancely_critical", "Instance critical metrics report", "critical", "Instance-level critical/error metrics report."),
            ("BACKUP_HEALTH", "Backup health report", "logging", "Daily SQL Server backup health report from SQLite metric history."),
            ("metric_history", "Metric history report", "logging", "On-demand history for one stored metric and server."),
            # Its own type because a per-index listing cannot share a report with alerts: one
            # server can carry tens of thousands of indexes, and the rows are maintenance work
            # rather than incidents. Level 'logging' by default; the report itself is raised to
            # 'critical' for a server with a disabled CLUSTERED index, which makes a table
            # unreadable.
            ("index_usage", "Index usage report", "logging", "Per-server index inventory: disabled indexes, drop candidates and fragmentation, each with a recommended action."),
        ],
    )


class StoreTableNotAsBuilt(errors.Refused):
    """A store table found without what this version builds it with. dbabrain never rebuilds a table itself - a refusal
    (``errors.Refused``, still a ``RuntimeError``): the start stops and names what the operator runs."""


# Until 2.3 these three checks rebuilt their table when they thought it old: a copy into `<table>_new`, then DROP TABLE
# and a rename. On PostgreSQL `PRAGMA foreign_key_list` answered nothing, so every schema bump rebuilt two of them, and
# at one such bump the drop was refused only because another table's foreign key pointed at it - the daemon could not
# start (the worker). The operator, that day: *never drop anything, and the code must never drop or delete on its own.*
# So a table that lacks what it is built with stops the start with what is missing; the operator decides what is done
# to it. Every store since the PostgreSQL cutover is built whole.
def _not_as_built(table: str, missing: str) -> StoreTableNotAsBuilt:
    return StoreTableNotAsBuilt(
        f"store table {table} lacks {missing}; dbabrain does not rebuild or drop a table itself - "
        f"bring {table} to this version's definition (dbabrain.db.store_schema) by hand, then start again")


def rebuild_reports_table_if_needed(conn: sqlite3.Connection) -> None:
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(reports);")}
    if not columns:
        return
    fk_rows = conn.execute("PRAGMA foreign_key_list(reports);").fetchall()
    if not any(row["table"] == "report_types" and row["from"] == "report_type" for row in fk_rows):
        raise _not_as_built("reports", "its foreign key report_type -> report_types")


def migrate_telegram_send_messages_table(conn: sqlite3.Connection) -> None:
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(telegram_send_messages);")}
    missing = sorted({"send_tlgmsg_id", "row_ins_date", "tlgchat_id", "message_text"} - columns)
    if missing:
        raise _not_as_built("telegram_send_messages", "the columns " + ", ".join(missing))


def migrate_telegram_command_messages_table(conn: sqlite3.Connection) -> None:
    fk_rows = conn.execute("PRAGMA foreign_key_list(telegram_command_messages);").fetchall()
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(telegram_command_messages);")}
    required_columns = {
        "telegram_command_message_id", "telegram_message_id", "update_id", "message_id", "message_date", "chat_id",
        "chat_type", "user_id", "text", "command_prefix", "command_payload", "command_id", "command_status",
        "reply_message_id", "processed_at", "process_note", "raw_json", "created_at",
    }
    missing = sorted(required_columns - columns)
    if missing:
        raise _not_as_built("telegram_command_messages", "the columns " + ", ".join(missing))
    if not any(row["table"] == "telegram_messages" for row in fk_rows):
        raise _not_as_built("telegram_command_messages", "its foreign key telegram_message_id -> telegram_messages")


def source_expr(columns: set[str], *candidates: str, default: str = "NULL") -> str:
    for candidate in candidates:
        if candidate in columns:
            return candidate
    return default


def _redacted_raw_json(raw: Any, replacement: str) -> str:
    """``raw_json`` with every ``text``/``caption`` value replaced - the rest (ids, dates) kept."""
    try:
        payload = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return json.dumps({"redacted": True})

    def scrub(node: Any) -> Any:
        if isinstance(node, dict):
            return {key: (replacement if key in ("text", "caption") and isinstance(value, str)
                          else scrub(value)) for key, value in node.items()}
        if isinstance(node, list):
            return [scrub(item) for item in node]
        return node

    return json.dumps(scrub(payload), ensure_ascii=False)


# --------------------------------------------------------------------------- #
# MCP users and every MCP request (schema 8, 2.3); the node's registration with dbabrain.dev
# (schema 9, 2.3)
# --------------------------------------------------------------------------- #
#: The rule: *each time dbabrain receives an MCP request it must store the whole request ... after it runs, store its
#: result too; each request with a primary key entirely its own, a foreign key to the users table* - and *never
#: delete: these requests are much needed*. Nothing in dbabrain deletes from any of these tables (held by
#: tests/db/test_the_mcp_users_table.py); a user or role taken away is a soft delete, a tie undone keeps its row.
#:
#: ``mcp_requests.job_run_id`` has no foreign key on purpose: a ``job_runs`` row ages into ``job_runs_history``
#: (``store_keys`` says why no ``job_run_id`` of the store carries one - the key would stop the archive sweep).
#:
#: A key's stated end may not lie beyond its issue plus its lifetime. PostgreSQL and SQLite say that in different
#: words (a ``timestamptz`` against SQLite's UTC text), so the CHECK is the one place this script differs per backend:
#: :func:`mcp_schema_sql` puts the right one in. SQLite's reads the two moments as Julian days, a float: it holds the
#: line to within a millisecond; ``db.mcp_requests.key_seen`` holds it exactly before any key is written.
MCP_SCHEMA_SQL = """
-- This dbabrain's node_id (*one node_id, shared by the master and the worker*): one row, made once by whichever process
-- asks first; the master and the worker share this store, so they share the id - nothing copies it. dbabrain.dev binds
-- it to the node token at `mcp register`, so a copy of the store impersonates nobody.
CREATE TABLE IF NOT EXISTS mcp_node_identity
(
    one_row INTEGER NOT NULL PRIMARY KEY CHECK (one_row = 1),
    node_id VARCHAR(36) NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL,
    created_on_host VARCHAR(4000) NOT NULL
);

-- What this node holds from dbabrain.dev (schema 9, 2.3 - *one place, not two*): the node token, the linked account,
-- the server record (dbabrain.dev's signed address), the registration certificate, the signed status and the contact
-- window N - until then five refs of the secret FILE while the node_id was here. A table of its own rather than
-- columns of mcp_node_identity: that row is made once and never changes, and these are sealed with the store's
-- passphrase, so a passphrase change copies them into a new row and retires the old one, as it does repository_keys
-- and backup_certificates (db.envelope_generations) - one ACTIVE row per node_id, the retired ones kept. ONE envelope
-- holds all six: one key derivation per read (the gate reads it at every premium call), and state_version - raised by
-- each write, written only over the version it read - keeps two writers (the scheduler's status, the admin's register)
-- from losing one another's change.
CREATE TABLE IF NOT EXISTS mcp_node_registration
(
    registration_id INTEGER PRIMARY KEY AUTOINCREMENT,
    node_id VARCHAR(36) NOT NULL,
    state_envelope JSON NOT NULL,
    state_version INTEGER NOT NULL CHECK (state_version >= 1),
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    retired_at TIMESTAMPTZ NULL,
    replaced_by INTEGER NULL,
    retired_reason VARCHAR(4000) NULL,
    CONSTRAINT fk_mcp_node_registration_node FOREIGN KEY (node_id) REFERENCES mcp_node_identity (node_id),
    CONSTRAINT fk_mcp_node_registration_replaced_by FOREIGN KEY (replaced_by)
        REFERENCES mcp_node_registration (registration_id),
    CHECK (json_valid(state_envelope)),
    CHECK ((retired_at IS NULL) = (retired_reason IS NULL))
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_mcp_node_registration_active
    ON mcp_node_registration (node_id) WHERE retired_at IS NULL;

-- Schema 11 (layer 2 - *every registered node gets its data key*, wrapped with age). The node's data identity: an
-- age X25519 key pair made once by `mcp register`, shared by the master and the worker through this store, kept
-- across a relink. dbabrain.dev wraps each certificate's data key to its recipient; only this identity opens it.
-- Its private half is sealed with the store's passphrase as mcp_node_registration's envelope is, so a passphrase
-- change re-seals it into a new row and retires the old (db.envelope_generations). Tables of their own:
-- db.node_certificate refuses a field it does not know, so a new field in its envelope would stop an older node
-- that shares the store.
CREATE TABLE IF NOT EXISTS mcp_node_data_identity
(
    identity_id INTEGER PRIMARY KEY AUTOINCREMENT,
    node_id VARCHAR(36) NOT NULL,
    recipient VARCHAR(62) NOT NULL CHECK (length(recipient) = 62 AND recipient LIKE 'age1%'),
    identity_envelope JSON NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    retired_at TIMESTAMPTZ NULL,
    replaced_by INTEGER NULL,
    retired_reason VARCHAR(4000) NULL,
    CONSTRAINT fk_mcp_node_data_identity_node FOREIGN KEY (node_id) REFERENCES mcp_node_identity (node_id),
    CONSTRAINT fk_mcp_node_data_identity_replaced_by FOREIGN KEY (replaced_by)
        REFERENCES mcp_node_data_identity (identity_id),
    CHECK (json_valid(identity_envelope)),
    CHECK ((retired_at IS NULL) = (retired_reason IS NULL))
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_mcp_node_data_identity_active
    ON mcp_node_data_identity (node_id) WHERE retired_at IS NULL;

-- The keyring (schema 11): every data key a certificate handed this node, by its dkid, with the certificate as received
-- - its own proof: dbabrain.dev's signature over the dkid, the recipient and the wrapped key. The key itself is only
-- ever in that certificate, wrapped to the identity above; it is opened in a process's memory and never written.
-- Never deleted: a key from before a rotation or a relink still verifies what it signed.
CREATE TABLE IF NOT EXISTS mcp_node_data_keys
(
    dkid VARCHAR(16) NOT NULL PRIMARY KEY CHECK (length(dkid) = 16),
    node_id VARCHAR(36) NOT NULL,
    cert_id VARCHAR(36) NOT NULL UNIQUE,
    certificate TEXT NOT NULL,
    recipient VARCHAR(62) NOT NULL CHECK (length(recipient) = 62 AND recipient LIKE 'age1%'),
    received_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT fk_mcp_node_data_keys_node FOREIGN KEY (node_id) REFERENCES mcp_node_identity (node_id)
);

CREATE INDEX IF NOT EXISTS ix_mcp_node_data_keys_node
    ON mcp_node_data_keys (node_id, received_at);

-- What dbabrain.dev recorded of this node's builds (schema 11: recorded only): its answer to a status ask that stated
-- the build this process runs - release, changed (and the files that differ), unknown_version, or no verdict and why -
-- as received. A row when the answer changes, not one per ask. Nothing is decided by it: `node-status` and `mcp
-- register` say it.
CREATE TABLE IF NOT EXISTS mcp_node_builds
(
    build_record_id INTEGER PRIMARY KEY AUTOINCREMENT,
    node_id VARCHAR(36) NOT NULL,
    cert_id VARCHAR(36) NULL,
    build_digest VARCHAR(64) NOT NULL CHECK (length(build_digest) = 64),
    stated_version VARCHAR(40) NOT NULL,
    state VARCHAR(20) NULL CHECK (state IS NULL OR state IN ('release', 'changed', 'unknown_version')),
    why TEXT NULL,
    answer_json JSON NOT NULL,
    received_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT fk_mcp_node_builds_node FOREIGN KEY (node_id) REFERENCES mcp_node_identity (node_id),
    CHECK (json_valid(answer_json)),
    CHECK (state IS NOT NULL OR why IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS ix_mcp_node_builds_node
    ON mcp_node_builds (node_id, build_digest, received_at);

-- The users and roles live here, not in a file: written only by the admin's commands, each write with its
-- mcp_user_changes row. A role or user taken away is soft-deleted.
CREATE TABLE IF NOT EXISTS mcp_roles
(
    role_id VARCHAR(4000) NOT NULL PRIMARY KEY,
    grants_json JSON NOT NULL,
    note TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    deleted_at TIMESTAMPTZ NULL,
    CHECK (json_valid(grants_json))
);

-- A user's email is not here: it is the user's live tie in mcp_user_accounts.
CREATE TABLE IF NOT EXISTS mcp_users
(
    user_id VARCHAR(4000) NOT NULL PRIMARY KEY,
    level INTEGER NOT NULL CHECK (level >= 0),
    roles_json JSON NOT NULL,
    grants_json JSON NOT NULL,
    allowed_apps_json JSON NOT NULL,
    -- NULL: the node's default lifetime of a tunnel key.
    tunnel_key_seconds INTEGER NULL CHECK (tunnel_key_seconds IS NULL OR tunnel_key_seconds >= 1),
    active BOOLEAN NOT NULL,
    added_by VARCHAR(4000) NOT NULL,
    note TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    deleted_at TIMESTAMPTZ NULL,
    CHECK (json_valid(roles_json)),
    CHECK (json_valid(grants_json)),
    CHECK (json_valid(allowed_apps_json))
);

-- Every change of a user, a role, a tie or an invite, by whom and from what to what - kept for ever. Its row count
-- only grows, so it is the version the node re-reads the users and roles by.
CREATE TABLE IF NOT EXISTS mcp_user_changes
(
    change_id VARCHAR(36) NOT NULL PRIMARY KEY,
    changed_at TIMESTAMPTZ NOT NULL,
    changed_by VARCHAR(4000) NOT NULL,
    object VARCHAR(4000) NOT NULL CHECK (object IN ('user', 'role', 'tie', 'invite')),
    object_id VARCHAR(4000) NOT NULL,
    action VARCHAR(4000) NOT NULL,
    before_json JSON NULL,
    after_json JSON NULL,
    CHECK (json_valid(before_json)),
    CHECK (json_valid(after_json))
);

CREATE INDEX IF NOT EXISTS ix_mcp_user_changes_object
    ON mcp_user_changes (object, object_id, changed_at);

CREATE INDEX IF NOT EXISTS ix_mcp_user_changes_changed_at
    ON mcp_user_changes (changed_at);

CREATE TABLE IF NOT EXISTS mcp_user_accounts
(
    binding_id VARCHAR(36) NOT NULL PRIMARY KEY,
    user_id VARCHAR(4000) NOT NULL,
    account VARCHAR(4000) NOT NULL,
    bound_at TIMESTAMPTZ NOT NULL,
    unbound_at TIMESTAMPTZ NULL,
    bound_by VARCHAR(4000) NOT NULL,
    unbound_by VARCHAR(4000) NULL,
    CONSTRAINT fk_mcp_user_accounts_user FOREIGN KEY (user_id) REFERENCES mcp_users (user_id),
    -- What a request's composite key points at: the tie it names is a tie of the user it names.
    CONSTRAINT uq_mcp_user_accounts_binding_user UNIQUE (binding_id, user_id),
    CHECK ((unbound_at IS NULL) = (unbound_by IS NULL)),
    CHECK (unbound_at IS NULL OR unbound_at >= bound_at)
);

-- One user is tied to one email at a time, and the reverse. Untied and tied again is a new row; the old one keeps
-- its moments.
CREATE UNIQUE INDEX IF NOT EXISTS ux_mcp_user_accounts_live_account
    ON mcp_user_accounts (account) WHERE unbound_at IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ux_mcp_user_accounts_live_user
    ON mcp_user_accounts (user_id) WHERE unbound_at IS NULL;

-- An email tied by an invite instead of the users file: an admin makes one for a user, a person opens its URL and
-- signs in at Access with their own email, and the node ties that email. Only the token's SHA-256 is kept; an
-- invite is redeemed once, and kept for ever.
CREATE TABLE IF NOT EXISTS mcp_user_invites
(
    invite_id VARCHAR(36) NOT NULL PRIMARY KEY,
    user_id VARCHAR(4000) NOT NULL,
    token_sha256 VARCHAR(64) NOT NULL CHECK (length(token_sha256) = 64),
    created_by VARCHAR(4000) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    redeemed_at TIMESTAMPTZ NULL,
    redeemed_account VARCHAR(4000) NULL,
    binding_id VARCHAR(36) NULL,
    revoked_at TIMESTAMPTZ NULL,
    revoked_by VARCHAR(4000) NULL,
    CONSTRAINT uq_mcp_user_invites_token UNIQUE (token_sha256),
    CONSTRAINT fk_mcp_user_invites_user FOREIGN KEY (user_id) REFERENCES mcp_users (user_id),
    -- The tie it made is a tie of the invite's own user.
    CONSTRAINT fk_mcp_user_invites_binding FOREIGN KEY (binding_id, user_id)
        REFERENCES mcp_user_accounts (binding_id, user_id),
    -- One time: redeemed whole or not at all, and never both redeemed and revoked.
    CONSTRAINT ck_mcp_user_invites_redeemed CHECK (
        (redeemed_at IS NULL AND redeemed_account IS NULL AND binding_id IS NULL)
        OR (redeemed_at IS NOT NULL AND redeemed_account IS NOT NULL AND binding_id IS NOT NULL)),
    CONSTRAINT ck_mcp_user_invites_revoked CHECK ((revoked_at IS NULL) = (revoked_by IS NULL)),
    CONSTRAINT ck_mcp_user_invites_once CHECK (redeemed_at IS NULL OR revoked_at IS NULL),
    CHECK (expires_at > created_at)
);

CREATE INDEX IF NOT EXISTS ix_mcp_user_invites_user
    ON mcp_user_invites (user_id, created_at);

-- The apps a tie may call from (*pin the client_id*): a key is taken only from an app (OAuth client_id, which
-- dbabrain.dev's Worker assigns at registration and signs into each pass) listed here for the tie. The first app a
-- tie's keys come from is listed by the node itself; any other app waits for the admin (`dbabrain mcp client-allow`).
-- The app's name is the one it gave itself - kept to be read, never judged.
CREATE TABLE IF NOT EXISTS mcp_user_clients
(
    binding_id VARCHAR(36) NOT NULL,
    oauth_client_id VARCHAR(4000) NOT NULL,
    oauth_client_name VARCHAR(4000) NULL,
    allowed_at TIMESTAMPTZ NOT NULL,
    allowed_by VARCHAR(4000) NOT NULL,
    revoked_at TIMESTAMPTZ NULL,
    revoked_by VARCHAR(4000) NULL,
    CONSTRAINT pk_mcp_user_clients PRIMARY KEY (binding_id, oauth_client_id),
    CONSTRAINT fk_mcp_user_clients_binding FOREIGN KEY (binding_id) REFERENCES mcp_user_accounts (binding_id),
    CONSTRAINT ck_mcp_user_clients_revoked CHECK ((revoked_at IS NULL) = (revoked_by IS NULL))
);

CREATE TABLE IF NOT EXISTS mcp_user_keys
(
    key_id VARCHAR(4000) NOT NULL PRIMARY KEY,
    binding_id VARCHAR(36) NOT NULL,
    oauth_client_id VARCHAR(4000) NOT NULL,
    issued_at TIMESTAMPTZ NOT NULL,
    lifetime_seconds INTEGER NOT NULL CHECK (lifetime_seconds >= 1),
    expires_at TIMESTAMPTZ NOT NULL,
    first_seen_at TIMESTAMPTZ NOT NULL,
    ended_at TIMESTAMPTZ NULL,
    ended_why VARCHAR(4000) NULL,
    -- Named, so its list can grow by the operator's widen-catalog-check: a column CHECK's could not.
    CONSTRAINT ck_mcp_user_keys_ended_why CHECK (__KEY_END_REASONS__),
    CONSTRAINT fk_mcp_user_keys_binding FOREIGN KEY (binding_id) REFERENCES mcp_user_accounts (binding_id),
    CHECK ((ended_at IS NULL) = (ended_why IS NULL)),
    -- A key the Worker stated longer than the user's lifetime is recorded (its requests name it) and never live.
    -- COALESCE: with ended_why NULL a bare `ended_why = ...` is NULL, and a NULL CHECK lets every row pass.
    CONSTRAINT ck_mcp_user_keys_lifetime CHECK (COALESCE(ended_why, '') = 'too_long' OR (__KEY_WITHIN_LIFETIME__))
);

-- One live key per user and app (2.6a): a new sign-in of one app rotates that app's key only.
CREATE UNIQUE INDEX IF NOT EXISTS ux_mcp_user_keys_live
    ON mcp_user_keys (binding_id, oauth_client_id) WHERE ended_at IS NULL;

-- The public halves of the keys people sign their changing calls with (schema 14: *the node keeps the public key, the
-- AI's side the private one*). Added at the node by its admin, never by dbabrain.dev: a key it handed over unseen
-- would be its own. The key is the user's, not the email's - an untie or a new tie leaves it - and it ends with the
-- user (db.mcp_requests.user_remove).
-- No row is ever deleted (*never deleted from, only updated - a key expired or rotated: update its status and insert
-- the new key*): an ended key keeps its row and its last nonce, and never goes live again.
CREATE TABLE IF NOT EXISTS mcp_signing_keys
(
    signing_key_id VARCHAR(36) NOT NULL,
    user_id VARCHAR(4000) NOT NULL,
    public_key VARCHAR(4000) NOT NULL,
    label VARCHAR(4000) NOT NULL,
    -- "full_access", or {"function_call": {"method_names": [tool, ...]}} - a NEAR access key's two permissions.
    permission_json JSON NOT NULL,
    -- INTEGER is 64-bit on both backends (PostgreSQL gets BIGINT, db.backend): a nonce goes up to 2^63 - 1.
    last_nonce INTEGER NOT NULL,
    last_used_at TIMESTAMPTZ NULL,
    added_at TIMESTAMPTZ NOT NULL,
    added_by VARCHAR(4000) NOT NULL,
    -- NULL: it does not expire. One past it stays 'live' until a call meets it (db.mcp_signing.take_nonce).
    expires_at TIMESTAMPTZ NULL,
    status VARCHAR(4000) NOT NULL,
    ended_at TIMESTAMPTZ NULL,
    ended_by VARCHAR(4000) NULL,
    ended_why VARCHAR(4000) NULL,
    -- The key that took this one's place.
    replaced_by VARCHAR(36) NULL,
    CONSTRAINT pk_mcp_signing_keys PRIMARY KEY (signing_key_id),
    CONSTRAINT fk_mcp_signing_keys_user FOREIGN KEY (user_id) REFERENCES mcp_users (user_id),
    -- Over every row, the revoked ones too: a key added again would start at nonce 0 and take its old calls once more.
    CONSTRAINT uq_mcp_signing_keys_public_key UNIQUE (public_key),
    CONSTRAINT ck_mcp_signing_keys_public_key CHECK (public_key LIKE 'ed25519:%'),
    CONSTRAINT ck_mcp_signing_keys_label CHECK (label <> ''),
    CONSTRAINT ck_mcp_signing_keys_last_nonce CHECK (last_nonce >= 0),
    CONSTRAINT ck_mcp_signing_keys_used CHECK ((last_nonce = 0) = (last_used_at IS NULL)),
    CONSTRAINT fk_mcp_signing_keys_replaced_by FOREIGN KEY (replaced_by) REFERENCES mcp_signing_keys (signing_key_id),
    CONSTRAINT ck_mcp_signing_keys_expires CHECK (expires_at IS NULL OR expires_at > added_at),
    CONSTRAINT ck_mcp_signing_keys_status CHECK (status IN ('live', 'expired', 'rotated', 'revoked')),
    CONSTRAINT ck_mcp_signing_keys_ended CHECK (
        (status = 'live' AND ended_at IS NULL AND ended_by IS NULL AND ended_why IS NULL)
        OR (status <> 'live' AND ended_at IS NOT NULL AND ended_by IS NOT NULL AND ended_why IS NOT NULL)),
    CONSTRAINT ck_mcp_signing_keys_replaced CHECK ((status = 'rotated') = (replaced_by IS NOT NULL)),
    CONSTRAINT ck_mcp_signing_keys_replaced_by CHECK (replaced_by <> signing_key_id),
    CONSTRAINT ck_mcp_signing_keys_permission CHECK (json_valid(permission_json))
);

CREATE INDEX IF NOT EXISTS ix_mcp_signing_keys_user
    ON mcp_signing_keys (user_id, added_at);

CREATE TABLE IF NOT EXISTS mcp_requests
(
    request_id VARCHAR(36) NOT NULL PRIMARY KEY,
    user_id VARCHAR(4000) NOT NULL,
    account VARCHAR(4000) NOT NULL,
    binding_id VARCHAR(36) NOT NULL,
    host_name VARCHAR(4000) NOT NULL,
    received_at TIMESTAMPTZ NOT NULL,
    pass_issued_at TIMESTAMPTZ NULL,
    frame_id VARCHAR(4000) NULL,
    oauth_client_id VARCHAR(4000) NULL,
    oauth_client_name VARCHAR(4000) NULL,
    client_ip VARCHAR(4000) NULL,
    client_country VARCHAR(4000) NULL,
    client_user_agent VARCHAR(4000) NULL,
    via VARCHAR(4000) NOT NULL CHECK (via IN ('relay', 'local')),
    security_level VARCHAR(4000) NOT NULL CHECK (security_level IN ('account', 'signed')),
    key_id VARCHAR(4000) NULL,
    tool_sent VARCHAR(4000) NOT NULL,
    tool VARCHAR(4000) NULL,
    operation VARCHAR(4000) NULL,
    command VARCHAR(4000) NULL,
    server_ids JSON NOT NULL,
    request_json JSON NOT NULL,
    verdict VARCHAR(4000) NOT NULL CHECK (verdict IN ('pending', 'allowed') OR verdict LIKE 'refused_%'),
    verdict_detail VARCHAR(4000) NULL,
    started_at TIMESTAMPTZ NULL,
    finished_at TIMESTAMPTZ NULL,
    duration_ms INTEGER NULL CHECK (duration_ms IS NULL OR duration_ms >= 0),
    status VARCHAR(4000) NOT NULL
        CHECK (status IN ('received', 'running', 'done', 'failed', 'refused', 'interrupted')),
    result_json JSON NULL,
    result_chars INTEGER NULL CHECK (result_chars IS NULL OR result_chars >= 0),
    error_text TEXT NULL,
    job_run_id INTEGER NULL,
    CONSTRAINT fk_mcp_requests_user FOREIGN KEY (user_id) REFERENCES mcp_users (user_id),
    CONSTRAINT fk_mcp_requests_binding FOREIGN KEY (binding_id, user_id)
        REFERENCES mcp_user_accounts (binding_id, user_id),
    CONSTRAINT fk_mcp_requests_key FOREIGN KEY (key_id) REFERENCES mcp_user_keys (key_id),
    -- Only the machine's owner over stdio (plan 1.3) comes with no tunnel key.
    CONSTRAINT ck_mcp_requests_key CHECK (key_id IS NOT NULL OR via = 'local'),
    -- A refusal is the row's end; only an allowed call runs.
    CONSTRAINT ck_mcp_requests_refused CHECK ((status = 'refused') = (verdict LIKE 'refused_%')),
    CONSTRAINT ck_mcp_requests_ran CHECK (status NOT IN ('running', 'done', 'failed') OR verdict = 'allowed'),
    CHECK (json_valid(server_ids)),
    CHECK (json_valid(request_json)),
    CHECK (json_valid(result_json))
);

CREATE INDEX IF NOT EXISTS ix_mcp_requests_user_received
    ON mcp_requests (user_id, received_at);

CREATE INDEX IF NOT EXISTS ix_mcp_requests_received
    ON mcp_requests (received_at);

CREATE INDEX IF NOT EXISTS ix_mcp_requests_not_allowed
    ON mcp_requests (verdict) WHERE verdict <> 'allowed';

-- relay_request_id (schema 10, dbabrain.dev's DBB_REQUESTS.request_id of a relayed call) is added by
-- add_relay_request_columns, after this script, to this table and mcp_unknown_account_frames - one definition for a
-- new store and an old one.

-- A frame id seen twice is a replay made visible, never refused by the store: both requests are kept.
CREATE INDEX IF NOT EXISTS ix_mcp_requests_frame
    ON mcp_requests (frame_id);

-- What a restart closes as interrupted: the handful of rows still open.
CREATE INDEX IF NOT EXISTS ix_mcp_requests_open
    ON mcp_requests (host_name) WHERE status IN ('received', 'running');

-- What a call that changes something was signed with (schema 14): one row per call whose signature, key and nonce
-- this node took, written in the transaction that spends the nonce. With the request's own row it proves the person's
-- machine sent that very call, long after.
CREATE TABLE IF NOT EXISTS mcp_request_signatures
(
    request_id VARCHAR(36) NOT NULL,
    signing_key_id VARCHAR(36) NOT NULL,
    nonce INTEGER NOT NULL,
    deadline TIMESTAMPTZ NOT NULL,
    payload_sha256 VARCHAR(64) NOT NULL,
    signature VARCHAR(4000) NOT NULL,
    CONSTRAINT pk_mcp_request_signatures PRIMARY KEY (request_id),
    CONSTRAINT fk_mcp_request_signatures_request FOREIGN KEY (request_id) REFERENCES mcp_requests (request_id),
    CONSTRAINT fk_mcp_request_signatures_key FOREIGN KEY (signing_key_id) REFERENCES mcp_signing_keys (signing_key_id),
    -- last_nonce refuses a replay; this holds the same against anything that would ever set last_nonce back.
    CONSTRAINT uq_mcp_request_signatures_nonce UNIQUE (signing_key_id, nonce),
    CONSTRAINT ck_mcp_request_signatures_nonce CHECK (nonce > 0),
    CONSTRAINT ck_mcp_request_signatures_sha256 CHECK (length(payload_sha256) = 64)
);

-- A frame whose email belongs to no user: refused before a request exists, so no user and no foreign key.
CREATE TABLE IF NOT EXISTS mcp_unknown_account_frames
(
    frame_key VARCHAR(36) NOT NULL PRIMARY KEY,
    account VARCHAR(4000) NOT NULL,
    host_name VARCHAR(4000) NOT NULL,
    received_at TIMESTAMPTZ NOT NULL,
    pass_issued_at TIMESTAMPTZ NULL,
    frame_id VARCHAR(4000) NULL,
    oauth_client_id VARCHAR(4000) NULL,
    oauth_client_name VARCHAR(4000) NULL,
    client_ip VARCHAR(4000) NULL,
    client_country VARCHAR(4000) NULL,
    client_user_agent VARCHAR(4000) NULL,
    request_json JSON NOT NULL,
    verdict VARCHAR(4000) NOT NULL CHECK (verdict LIKE 'refused_%'),
    verdict_detail VARCHAR(4000) NULL,
    CHECK (json_valid(request_json))
);

CREATE INDEX IF NOT EXISTS ix_mcp_unknown_account_frames_received
    ON mcp_unknown_account_frames (received_at);

CREATE INDEX IF NOT EXISTS ix_mcp_unknown_account_frames_account
    ON mcp_unknown_account_frames (account, received_at);
"""

#: Why a tunnel key ended (``mcp_user_keys.ended_why``). ``before_tie``: issued before the tie it would open
#: was made - recorded ended at its first sight, never live (``mcp_requests.key_seen``).
KEY_END_REASONS = ("expired", "rotated", "revoked", "too_long", "before_tie")

#: The store's list CHECKs by a name of ours, ``(table, column, allowed)`` - ``ck_<table>_<column>``, held and widened as
#: the backup catalog's (:data:`dbabrain.db.backup_catalog.WIDENED_CHECKS`): a PostgreSQL store still holding the column
#: CHECK ``<table>_<column>_check`` stops the start, and ``db widen-catalog-check --name <it> --apply`` replaces it in one
#: transaction (``deploy-code`` reads it first as a store step). Since 2.6 ``mcp_user_keys.ended_why`` takes ``before_tie``.
#: A SQLite store made before keeps its column CHECK and refuses such a key by that constraint's name: the call is
#: refused, the key unrecorded.
STORE_WIDENED_CHECKS = (("mcp_user_keys", "ended_why", KEY_END_REASONS),)

#: The tables :data:`MCP_SCHEMA_SQL` makes, parents first.
MCP_TABLES = ("mcp_node_identity", "mcp_node_registration", "mcp_node_data_identity", "mcp_node_data_keys",
              "mcp_node_builds", "mcp_roles", "mcp_users", "mcp_user_changes", "mcp_user_accounts",
              "mcp_user_invites", "mcp_user_clients", "mcp_user_keys", "mcp_signing_keys", "mcp_requests",
              "mcp_request_signatures", "mcp_unknown_account_frames")

#: "The stated end is within issue + lifetime", in each backend's words (see :data:`MCP_SCHEMA_SQL`).
_KEY_WITHIN_LIFETIME = {
    "postgresql": "extract(epoch FROM expires_at) <= extract(epoch FROM issued_at) + lifetime_seconds",
    "sqlite": "(julianday(expires_at) - julianday(issued_at)) * 86400.0 <= lifetime_seconds + 0.001",
}


#: Schema 10 (2.3, oracle/0005 - *store both ids in both places*): dbabrain.dev's request id of a relayed call, from the
#: verified pass (``lib.frame_pass``), on the node's two rows of a frame. Added to a store that has the tables - ALTER
#: TABLE ... ADD COLUMN, nullable, on SQLite and PostgreSQL alike; nothing is rebuilt or copied, every row before keeps
#: NULL - and made the same way on a new store, so the column has one definition. NULL is also a local call's (stdio):
#: it came through no dbabrain.dev request. dbabrain.dev keeps the other way round: the frame's id and the node's
#: ``request_id`` on its ``DBB_REQUESTS`` row.
RELAY_REQUEST_COLUMNS = (
    ("mcp_requests", "relay_request_id",
     "relay_request_id VARCHAR(36) NULL CHECK (relay_request_id IS NULL OR length(relay_request_id) = 36)"),
    ("mcp_unknown_account_frames", "relay_request_id",
     "relay_request_id VARCHAR(36) NULL CHECK (relay_request_id IS NULL OR length(relay_request_id) = 36)"),
)

#: Built after the column, so it is never asked of a store that does not have it yet.
RELAY_REQUEST_INDEXES = (
    "CREATE INDEX IF NOT EXISTS ix_mcp_requests_relay_request ON mcp_requests (relay_request_id);",
    "CREATE INDEX IF NOT EXISTS ix_mcp_unknown_account_frames_relay_request "
    "ON mcp_unknown_account_frames (relay_request_id);",
)


def add_relay_request_columns(conn) -> None:
    """:data:`RELAY_REQUEST_COLUMNS` and their indexes, on a store whose MCP tables are made - only what is missing."""
    for table, column, column_sql in RELAY_REQUEST_COLUMNS:
        ensure_sqlite_column(conn, table_name=table, column_name=column, column_sql=column_sql)
    for statement in RELAY_REQUEST_INDEXES:
        conn.execute(statement)


#: Schema 14: the email an invite was made for, when its admin knew it - only a person signed in with it redeems the
#: invite. NULL: the admin named none, and whoever opens it first is tied. Added as the columns above are: ADD COLUMN on
#: a store that has the table, the same way on a new one.
INVITE_COLUMNS = (
    ("mcp_user_invites", "expected_account",
     "expected_account VARCHAR(4000) NULL CHECK (expected_account IS NULL OR expected_account = lower(expected_account))"),
)


def add_invite_columns(conn) -> None:
    """:data:`INVITE_COLUMNS`, on a store whose MCP tables are made - only what is missing."""
    for table, column, column_sql in INVITE_COLUMNS:
        ensure_sqlite_column(conn, table_name=table, column_name=column, column_sql=column_sql)


def mcp_schema_sql(backend: str) -> str:
    """:data:`MCP_SCHEMA_SQL` for ``backend`` (``postgresql`` or ``sqlite``)."""
    try:
        check = _KEY_WITHIN_LIFETIME[str(backend)]
    except KeyError:
        raise ValueError(f"no MCP schema for the store backend {backend!r}") from None
    from dbabrain.lib.integrity import check_list

    return (MCP_SCHEMA_SQL.replace("__KEY_WITHIN_LIFETIME__", check)
            .replace("__KEY_END_REASONS__", check_list("ended_why", KEY_END_REASONS)))
