"""``DbaBrainStore``'s methods for SQL task runs.

Split out of ``db/store.py`` on 2026-10-03 (see ``db/store_base.py``). A mixin, not a store:
``DbaBrainStore`` composes it, and its methods use the store's own ``connect`` and ``initialize``.
"""

from __future__ import annotations

import json
import sqlite3
import socket
from dbabrain.lib import errors, node_identity, run_claim
from dbabrain.lib import scheduler_lease as scheduler_lease_rule
from dbabrain.db import backend as backend_mod
from dbabrain.db import history_move
from dbabrain.db import scheduler_lease as scheduler_lease_store
from dbabrain.db.store_base import RunAlreadyClaimed, _claim_pid, _claim_started, latest_row_per_key_sql


#: What the "newest run per task-and-target" reads answer, from the alias ``r`` of latest_row_per_key_sql: what a task's
#: schedule goes by (``lib.time_window.due_from_row``) - when it ran and how it ended - and not what the run left behind.
#: ``metadata_json`` held a task's whole result until 2.9, and every row written before still does: with it, one scan
#: on the worker read 31 MB for its 62 newest rows, twice, every three seconds.
_SCHEDULE_COLUMNS = "r.sql_run_id, r.run_key, r.status, r.started_at, r.finished_at"

#: What ``result_json`` says instead of a result that was over the node's ``stored_result.max_bytes``: how large it was
#: and where its file is (``sql_tasks.runner_output.result_for_row`` writes it).
RESULT_LEFT_OUT = "left_out"


def row_json(value: dict | list) -> str:
    """A JSON column's text, as the row holds it. One definition: a result's size is measured on this text before the
    row is written (``sql_tasks.runner_output.json_bytes``), and a second spelling would measure another one."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


#: The columns a run takes with it into ``sql_runs_history``: every one, as they are. Listed rather than ``SELECT *``, so a
#: column added to ``sql_runs`` fails loudly here (a test holds the list to the table) instead of silently dropping out.
_SQL_RUN_ARCHIVE_COLUMNS = (
    "sql_run_id, created_at, run_key, sql_id, sql_code, target_no, server_id, db_type, service_name, instance_name, "
    "database_name, credential_name, status, level, message, started_at, finished_at, duration_ms, row_count, "
    "result_json, error_text, host_name, metadata_json"
)


class SqlRunsMixin:

    def insert_sql_run(
        self,
        *,
        run_key: str,
        sql_id: int,
        sql_code: str,
        target_no: int,
        server_id: str,
        db_type: str,
        service_name: str,
        instance_name: str,
        database_name: str | None,
        credential_name: str,
        status: str,
        level: str,
        message: str,
        started_at: str | None = None,
        metadata: dict | None = None,
    ) -> int:
        self.initialize()
        running = str(status or "").strip().lower() == "running"
        metadata = dict(metadata or {})
        host_name = str(metadata.get("host_name") or socket.gethostname())
        if running:
            # The claim is the row: whoever this INSERT accepts owns the run. The pid and host go
            # in beside it so the next scan can ask whether the owner is still alive instead of
            # reaping the row on age and starting a second copy on top of it.
            metadata.update(run_claim.claim_fields(pid=_claim_pid(metadata), host=host_name,
                                                   node=node_identity.current(),
                                                   started=_claim_started(metadata)))
        # A scan its daemon started under the scheduler lease claims a target only while the lease still
        # names that node and number: read in the row's transaction, and read again after the
        # commit - `store_job_runs.insert_job_run` says why. A scan a person started is handed no lease.
        token = scheduler_lease_rule.token_from_env() if running else None
        if token is not None:
            metadata = scheduler_lease_store.metadata_with_lease(metadata, token)
        metadata_json = row_json(metadata)
        values = (
            run_key,
            sql_id,
            sql_code,
            target_no,
            server_id,
            db_type,
            service_name,
            instance_name,
            database_name,
            credential_name,
            status,
            level,
            message,
            started_at,
            host_name,
            metadata_json,
        )
        columns = ("run_key, sql_id, sql_code, target_no, server_id, db_type, service_name, instance_name, "
                   "database_name, credential_name, status, level, message, started_at, host_name, metadata_json")
        still_named = True
        try:
            with self.connect() as conn:
                if token is not None and not scheduler_lease_store.lease_names(
                        conn, token, live=False, now_sql=self.scheduler_now_sql):
                    raise scheduler_lease_store.LeaseNotHeld(
                        f"{run_key} was not started: the scheduler lease does not name node {token.node} "
                        f"under number {token.number} any more.")
                cursor = conn.execute(
                    f"INSERT INTO sql_runs ({columns}) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);", values)
                sql_run_id = int(cursor.lastrowid)
                if token is not None:
                    conn.commit()
                    still_named = scheduler_lease_store.lease_names(
                        conn, token, live=False, now_sql=self.scheduler_now_sql)
        except Exception as exc:  # noqa: BLE001 - re-raised unless the claim index refused it.
            if running and backend_mod.is_unique_violation(exc):
                raise RunAlreadyClaimed(
                    f"{run_key} is already running on {host_name}") from None
            raise
        if not still_named:
            self.scheduler_run_not_started(table="sql_runs", run_id=sql_run_id, token=token)
            raise scheduler_lease_store.LeaseNotHeld(
                f"{run_key} was not started: the scheduler lease moved from node {token.node} "
                f"(number {token.number}) while its row was being written.")
        return sql_run_id


    def update_sql_run(
        self,
        *,
        sql_run_id: int,
        status: str,
        level: str,
        message: str,
        finished_at: str | None = None,
        duration_ms: int | None = None,
        row_count: int | None = None,
        result: dict | list | None = None,
        error_text: str | None = None,
        metadata: dict | None = None,
        only_if_status: str | None = None,
    ) -> bool:
        """Write a run's outcome; True when the row was changed.

        ``only_if_status`` makes the write a claim: it lands only while the row still has that
        status, so of two processes closing the same run exactly one is told it did. The stale-run
        reaper needs that - ``APP-SQL_TASKS`` runs ten scans at once, each reads the same ``running``
        row, and each closed it and sent its alert, so one dead run was reported twice.
        """
        self.initialize()
        result_json = row_json(result if result is not None else {})
        metadata_json = row_json(metadata or {})
        # Never below 0: a wall clock set back under the run is not the run's length.
        duration_ms = None if duration_ms is None else max(0, int(duration_ms))
        values = [status, level, message, finished_at, duration_ms, row_count, result_json,
                  error_text, metadata_json, sql_run_id]
        guard = ""
        if only_if_status is not None:
            guard = " AND status = ?"
            values.append(only_if_status)
        with self.connect() as conn:
            cursor = conn.execute(
                """
                UPDATE sql_runs
                SET
                    status = ?,
                    level = ?,
                    message = ?,
                    finished_at = ?,
                    duration_ms = ?,
                    row_count = ?,
                    result_json = ?,
                    error_text = ?,
                    metadata_json = ?
                WHERE sql_run_id = ?""" + guard + ";",
                tuple(values),
            )
            return int(cursor.rowcount or 0) > 0

    def fetch_latest_done_or_running_sql_runs_by_run_key(self) -> dict[str, sqlite3.Row]:
        """The newest done-or-running row of every run_key, as its schedule reads it - one index walk per key."""
        self.initialize()
        with self.connect() as conn:
            rows = conn.execute(latest_row_per_key_sql(
                table="sql_runs", key="run_key", row_id="sql_run_id", columns=_SCHEDULE_COLUMNS,
                row_filter="m.status IN ('done', 'running')",
            )).fetchall()
        return {str(row["run_key"]): row for row in rows}

    def sql_run_started_since(self, run_key: str, since: str) -> bool:
        """Whether a run of this task-and-target started at or after ``since``.

        The SQL task scan's counterpart of :meth:`job_run_started_since`: one indexed probe
        (``ix_sql_runs_run_key_created_at``) before each due task, so an overlapping async scan's
        finished work is never run a second time.
        """
        self.initialize()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM sql_runs WHERE run_key = ? AND started_at >= ? LIMIT 1",
                (run_key, since),
            ).fetchone()
        return row is not None

    def fetch_latest_sql_runs_by_run_key(self) -> dict[str, sqlite3.Row]:
        """The newest row of every run_key, whatever its status, as its schedule reads it - one index walk per key."""
        self.initialize()
        with self.connect() as conn:
            rows = conn.execute(latest_row_per_key_sql(
                table="sql_runs", key="run_key", row_id="sql_run_id", columns=_SCHEDULE_COLUMNS,
            )).fetchall()
        return {str(row["run_key"]): row for row in rows}

    def fetch_running_sql_runs(self) -> list:
        """**Every** row still marked ``running``, oldest first — not one per run_key.

        The `fetch_latest_*` pair answer "where does each task stand", and the stale-run reaper
        used to read the first of them. That made a run invisible the moment a newer run of the
        same task existed: on 2026-09-04 sql_id 28 was killed twice by a worker restart, a fresh
        run started minutes later while the killed row was still short of its timeout, and the
        two abandoned rows were never latest again — so they sat in ``running`` for the rest of
        the day, past their timeout, with no error row and no alert. An abandoned run is a
        failure whether or not anything ran after it, so the reaper has to see all of them.
        """
        self.initialize()
        with self.connect() as conn:
            return list(conn.execute(
                """
                SELECT
                    sql_run_id,
                    run_key,
                    sql_id,
                    sql_code,
                    target_no,
                    server_id,
                    db_type,
                    service_name,
                    instance_name,
                    database_name,
                    credential_name,
                    status,
                    level,
                    message,
                    started_at,
                    finished_at,
                    duration_ms,
                    row_count,
                    error_text,
                    host_name,
                    metadata_json
                FROM sql_runs
                WHERE status = 'running'
                ORDER BY sql_run_id;
                """
            ).fetchall())

    def fetch_latest_sql_run_for_sql_id(self, *, sql_id: int, status: str = "done") -> sqlite3.Row | None:
        """A task's newest run **with its result** - for a program that goes on with the rows (a bot command's
        ``result_file``), the one reader of ``result_json`` that is not a person.

        A run whose result was left out of its row is refused, saying how large it was, the number it was over and
        where its file is: handed on, that row reads as a result with no rows in it.
        """
        self.initialize()
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT
                    sql_run_id,
                    run_key,
                    sql_id,
                    sql_code,
                    target_no,
                    server_id,
                    db_type,
                    service_name,
                    instance_name,
                    database_name,
                    credential_name,
                    status,
                    level,
                    message,
                    started_at,
                    finished_at,
                    duration_ms,
                    row_count,
                    result_json,
                    error_text,
                    metadata_json
                FROM sql_runs
                WHERE sql_id = ?
                  AND status = ?
                ORDER BY sql_run_id DESC
                LIMIT 1;
                """,
                (sql_id, status),
            ).fetchone()
        left_out = json.loads(str(row["result_json"] or "{}")).get(RESULT_LEFT_OUT) if row is not None else None
        if left_out:
            written = (left_out.get("file") or {}).get("path")
            # The chat shows the first 300 characters of an error: the size, the number and the file come first.
            raise errors.OperationFailed(
                f"SQL run {row['sql_run_id']} kept no result in the store: {left_out['rows']} row(s), "
                f"{left_out['bytes']} bytes, over stored_result.max_bytes ({left_out['max_bytes']}) of sql_targets.json. "
                + (f"Its file: {written}." if written else "It wrote no file.")
                + " Raise the number and run the task again to have it here.")
        return row

    def fetch_recent_sql_runs(self, *, limit: int = 10, sql_id: int | None = None) -> list:
        """The most recent SQL task runs, newest first — the history, not the schedule.

        `fetch_latest_*_by_run_key` answer "where does each task stand"; this answers "what has
        been happening", which is the question someone asks after an alert. Ordered by
        ``sql_run_id`` rather than ``started_at`` because two runs can start in the same second
        and the id is the only total order the table has. A run that has moved to ``sql_runs_history``
        is listed like any other: its id went with it.
        """
        self.initialize()
        columns = ("sql_run_id, sql_id, sql_code, target_no, server_id, service_name, status, level, message, "
                   "started_at, finished_at, duration_ms, row_count, error_text")
        # Both tables in one statement: the sweep moves a run between them in one transaction, so one statement sees
        # it once. Read one after the other, a run on its way would be listed twice or not at all. Each side takes its
        # own newest first, so neither table is read whole.
        side = (f"SELECT {columns} FROM (SELECT {columns} FROM {{table}}"
                + (" WHERE sql_id = ?" if sql_id is not None else "")
                + " ORDER BY sql_run_id DESC LIMIT ?) {table}_newest")
        params = ([int(sql_id)] if sql_id is not None else []) + [int(limit)]
        sql = " UNION ALL ".join(side.format(table=table) for table in ("sql_runs", "sql_runs_history"))
        with self.connect() as conn:
            return list(conn.execute(f"{sql} ORDER BY sql_run_id DESC LIMIT ?;",
                                     (*params, *params, int(limit))).fetchall())

    def archive_old_sql_runs(self, *, after_seconds: int, batch_size: int = 1000, max_batches: int | None = None) -> int:
        """Move ``sql_runs`` rows older than ``after_seconds`` into ``sql_runs_history``. Returns how many moved.

        ``after_seconds`` has no default: it is the node's ``sql_runs_archive_after_seconds`` (data/store_config.json),
        read by the daemon. 0 or less moves nothing. **Rows are kept whole, not deleted**, result and all - the same trade
        ``job_runs`` and ``metric_results`` make.

        Three runs of a task and target never move, whatever their age: one still ``running`` - the row is its claim; the
        newest - the schedule is read off it, and a task that runs once a quarter, its last run moved, would be due at
        once; and the newest ``done`` one - when it last succeeded, and the result a program asks for.

        Found key by key, on the indexes the schedule uses. There are tens of keys; ``WHERE created_at < ?`` over the whole
        table is a read of the whole table once the backlog is gone, every pass, for the rows it does not find.
        """
        self.initialize()
        seconds = max(int(after_seconds), 0)
        if seconds <= 0:
            return 0
        cutoff = history_move.cutoff_before(seconds)
        return history_move.move_in_batches(
            self.connect, lambda conn, limit: _aged_sql_run_ids(conn, cutoff=cutoff, limit=limit), batch_size=batch_size,
            max_batches=max_batches, table="sql_runs", key="sql_run_id",
            columns=_SQL_RUN_ARCHIVE_COLUMNS)


def _aged_sql_run_ids(conn, *, cutoff: str, limit: int) -> list[int]:
    """Up to ``limit`` runs created before ``cutoff`` that may leave ``sql_runs``, oldest first within each key."""
    keys = [str(row["k"]) for row in conn.execute(
        "WITH RECURSIVE keys(k) AS (SELECT min(run_key) FROM sql_runs UNION ALL "
        "SELECT (SELECT min(s.run_key) FROM sql_runs s WHERE s.run_key > keys.k) FROM keys WHERE keys.k IS NOT NULL) "
        "SELECT k FROM keys WHERE k IS NOT NULL").fetchall()]
    found: list[int] = []
    for key in keys:
        if len(found) >= limit:
            break
        newest = [conn.execute(f"SELECT max(sql_run_id) AS id FROM sql_runs WHERE run_key = ?{ended}", (key,)).fetchone()["id"]
                  for ended in ("", " AND status = 'done'")]
        # A task that never succeeded has no newest done run - and NOT IN (..., NULL) is true of no row at all.
        stay = [int(run_id) for run_id in newest if run_id is not None]
        found += [int(row["sql_run_id"]) for row in conn.execute(
            "SELECT sql_run_id FROM sql_runs WHERE run_key = ? AND created_at < ? "
            f"AND sql_run_id NOT IN ({', '.join('?' for _ in stay)}) AND lower(status) <> 'running' "
            "ORDER BY created_at LIMIT ?", (key, cutoff, *stay, limit - len(found))).fetchall()]
    return found
