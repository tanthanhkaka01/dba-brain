"""What every part of the runtime store shares: run claims, the archive columns, the clock text.

Split out of ``db/store.py`` on 2026-10-03: the store was one 3,400-line module, and the table families now live beside it -
``store_job_runs``, ``store_telegram``, ``store_reports``, ``store_sql_runs`` - with the schema in
``store_schema``. ``db/store.py`` re-exports every name, so no import changes.
"""

from __future__ import annotations

from dbabrain.lib import errors
import os
from typing import Any
from datetime import datetime, timezone

from dbabrain.lib import process_liveness
from dbabrain.db import backend as backend_mod


#: 2 — added telegram_send_messages.message_type and the job_runs_history archive table.
#: 3 — added runtime_nodes: which clock each node in the cluster is actually running on. A master
#:     and a worker share one store and can hold different config.json timezones, so "what time is
#:     this row in" had no answer the store could give.
#: 4 — added telegram_workflow_steps: what the operator was asked, what came back, and which step
#:     of a conversation is live. The conversation state row says only what a run is waiting for,
#:     and Back needs the history it was throwing away.
def _claim_pid(metadata: dict) -> int:
    """Whose process owns this run.

    ``metadata["pid"]`` when the row already names one — the daemon records the **child** it just
    started, and the child is what is doing the work, so a daemon that is restarted while its child
    survives must not be able to take the claim back and start a second one. Otherwise this
    process, which is the one running the work.
    """
    raw = (metadata or {}).get("pid")
    try:
        return int(raw) if raw is not None else os.getpid()
    except (TypeError, ValueError):
        return os.getpid()


def _claim_started(metadata: dict) -> str:
    """When the claiming process started, or ``""`` when that cannot be read.

    Written beside the pid so that whoever later has to stop this run can tell its process from a
    newer one holding the same number (``run_claim.STARTED_FIELD``). Never a reason to fail a claim.
    """
    try:
        return process_liveness.process_start_marker(_claim_pid(metadata)) or ""
    except Exception:  # noqa: BLE001 - a marker that cannot be read is simply not recorded.
        return ""


class RunAlreadyClaimed(errors.Refused):
    """Someone else already holds the ``running`` row for this key.

    Raised where a claim is refused by ``ux_sql_runs_claim`` / ``ux_job_runs_claim``. It is not a
    failure and must never be reported as one: it is the answer "that task is already running",
    arriving from the only place that can answer it without a race.
    """


#: 7 (2.1.0): the reports' and Telegram tables' foreign keys on PostgreSQL - dbabrain.db.store_keys.
#: 8: the MCP users, their ties to an email, their tunnel keys and every MCP request
#:    (``store_schema.MCP_SCHEMA_SQL``, written through ``dbabrain.db.mcp_requests``).
#: 9 (2.3): ``mcp_node_registration`` - the node token, account, server record, certificate, signed status and
#:    contact window, sealed with the store's passphrase (``dbabrain.db.node_certificate``) - from the secret file.
#: 10 (2.3, oracle/0005): ``relay_request_id`` on ``mcp_requests`` and ``mcp_unknown_account_frames`` - dbabrain.dev's
#:    request id of a relayed call, from its signed pass (``store_schema.add_relay_request_columns``: ADD COLUMN only).
#: 11: ``mcp_node_data_identity``, ``mcp_node_data_keys`` (the node's age identity and the data keys its
#:    certificates handed it - ``dbabrain.db.data_keys``) and ``mcp_node_builds`` (what dbabrain.dev recorded of its
#:    build) - new tables only, made by the same CREATE ... IF NOT EXISTS script: nothing is rebuilt.
#: 12: ``mcp_user_keys.ended_why`` takes ``before_tie``, its CHECK named ``ck_mcp_user_keys_ended_why``
#:    (``store_schema.STORE_WIDENED_CHECKS``). A PostgreSQL store holding the column CHECK stops the start until
#:    ``db widen-catalog-check --name mcp_user_keys_ended_why_check --apply`` - a store step ``deploy-code`` reads first.
#: 13: ``mcp_user_clients`` - the apps (OAuth client_id) each tie may call from - a new table only,
#:    made by the same script.
#: 14: ``mcp_signing_keys`` and ``mcp_request_signatures`` - the public keys people sign their changing calls
#:    with, and what each such call was signed with (``dbabrain.db.mcp_signing``) - new tables only, by the same script.
#:    ``mcp_user_invites.expected_account``: the email an invite was made for
#:    (``store_schema.add_invite_columns``: ADD COLUMN only).
#: 15: ``scheduler_lease`` (one row: which node schedules, until when on the store's clock, and the number
#:    that goes up each time the holder changes) and ``scheduler_nodes`` (one row per node that runs a daemon: when it
#:    last reported) - ``dbabrain.db.scheduler_lease``. New tables only, by the same script; an older version beside
#:    this one reads neither and is not held by the lease (docs/03_app_command_daemon.md, the first upgrade).
#: 16: ``sql_runs_history`` - where a SQL task run older than ``sql_runs_archive_after_seconds`` is moved, whole - a new
#:    table only, by the same script. Nothing moves into it on a node that states no age.
SCHEMA_VERSION = 16

#: Columns copied verbatim when a job_runs row ages into job_runs_history. Listed rather than
#: `SELECT *` so a future column added to job_runs fails loudly here instead of silently
#: dropping out of the archive.
_JOB_RUN_ARCHIVE_COLUMNS = (
    "log_id, created_at, started_at, finished_at, job_code, level, status, message, "
    "duration_ms, error_text, host_name, metadata_json"
)

#: The same, for the console's "run this now" requests. They carry a real foreign key to
#: ``job_runs (log_id)``, so they have to move in the same transaction as the run they name — see
#: :meth:`DbaBrainStore.archive_old_job_runs`.
_APP_COMMAND_REQUEST_ARCHIVE_COLUMNS = (
    "request_id, app_command_id, status, requested_by, request_source, requested_at, "
    "claimed_at, started_at, finished_at, job_run_id, note"
)


def _archive_requests_for_runs(conn: Any, ids: list[int], placeholders: str,
                               archived_at: str) -> int:
    """Move the ``app_command_requests`` rows that point at *ids* into history. Returns how many.

    Called from inside :meth:`DbaBrainStore.archive_old_job_runs`'s transaction, before the runs are
    deleted, because the foreign key is what makes the order matter.

    A store whose console has never been used has neither table — ``RunRequestStore`` creates
    them, not ``DbaBrainStore`` — so their absence is normal and means there is nothing to move. It
    is checked rather than caught: an exception here would be indistinguishable from a real
    failure, and this runs inside the sweep whose failures are deliberately swallowed.
    """
    if not backend_mod.table_exists(conn, "app_command_requests"):
        return 0
    if not backend_mod.table_exists(conn, "app_command_requests_history"):
        return 0
    moved = conn.execute(
        f"SELECT COUNT(*) AS n FROM app_command_requests WHERE job_run_id IN ({placeholders})",
        tuple(ids),
    ).fetchone()
    count = int(moved["n"]) if moved is not None else 0
    if not count:
        return 0
    conn.execute(
        f"INSERT INTO app_command_requests_history "
        f"({_APP_COMMAND_REQUEST_ARCHIVE_COLUMNS}, archived_at) "
        f"SELECT {_APP_COMMAND_REQUEST_ARCHIVE_COLUMNS}, ? FROM app_command_requests "
        # A request already archived is skipped, not refused by the key: NOT EXISTS for a store before
        # 2.0.0, whose table has no key until archive-keys (the table is small), and ON CONFLICT with
        # no target for two sweeps at once on a keyed one.
        f"WHERE job_run_id IN ({placeholders}) AND NOT EXISTS (SELECT 1 FROM app_command_requests_history h "
        f"WHERE h.request_id = app_command_requests.request_id) ON CONFLICT DO NOTHING",
        (archived_at, *ids),
    )
    conn.execute(
        f"DELETE FROM app_command_requests WHERE job_run_id IN ({placeholders})", tuple(ids)
    )
    return count


def latest_row_per_key_sql(*, table: str, key: str, row_id: str, columns: str, row_filter: str = "") -> str:
    """The newest row (largest ``row_id``) of every distinct ``key``, read by walking the key's index.

    ``WHERE id IN (SELECT max(id) ... GROUP BY key)`` reads the whole table every time: on the worker's
    store that was 1.8 M ``sql_runs`` rows (10 GB) for the SQL task scan, every second, and 1.2 M
    ``job_runs`` rows for every daemon cycle (2026-12-16 - the host's 8 CPUs at 94-98%). There
    are only tens of keys (30 run_keys, 57 job_codes), so this steps from one key to the next on the
    ``(key, ...)`` index and takes each key's newest row on the ``(key, row_id)`` index: a few probes per
    key, whatever the table's size. The same text runs on SQLite and PostgreSQL. ``row_filter`` (SQL over
    the alias ``m``) narrows which rows count as the newest, as the old inner ``WHERE`` did.
    """
    narrowed = f" AND {row_filter}" if row_filter else ""
    return (
        f"WITH RECURSIVE keys(k) AS ("
        f" SELECT min({key}) FROM {table}"
        f" UNION ALL"
        f" SELECT (SELECT min(s.{key}) FROM {table} s WHERE s.{key} > keys.k) FROM keys WHERE keys.k IS NOT NULL"
        f") SELECT {columns} FROM keys JOIN {table} r ON r.{row_id} = ("
        f" SELECT max(m.{row_id}) FROM {table} m WHERE m.{key} = keys.k{narrowed})"
    )


def utc_now_text() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch_moment(seconds: Any) -> str | None:
    """A Unix time (Telegram's ``date``) as the store's UTC moment - every moment is one column type
    since 2.0.0, and ``message_date`` held the epoch until then. ``None`` for none."""
    if seconds is None or str(seconds).strip() == "":
        return None
    return datetime.fromtimestamp(int(seconds), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
