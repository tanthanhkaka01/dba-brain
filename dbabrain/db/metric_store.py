from __future__ import annotations
from dbabrain.db.store import ensure_sqlite_column  # noqa: F401 - one definition, see that module

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from dbabrain.lib import event_policy, health_model, metric_status
from dbabrain.lib.config import StoreConfig
from dbabrain.db import backend as backend_mod
from dbabrain.db import store_keys
from dbabrain.db.backend import StoreTarget
from dbabrain.db.store import utc_now_text
from dbabrain.db.metric_results import MetricResult


#: Bumped when this store's tables or additive migrations change, so
#: dbabrain.db.backend.remote_schema_is_current can skip the DDL when nothing has.
METRIC_SCHEMA_VERSION = 6
#: Version 5 (2.1.0): metric_results.status held to dbabrain.lib.metric_status.RESULT_STATUSES by a
#: CHECK - see hold_results_to_the_stored_statuses.
#: Version 6 (2.1.0, 1.531): the metric tables' foreign keys to metric_runs - dbabrain.db.store_keys.
STATUS_CHECK = "ck_metric_results_status"


class MetricStore:
    """Metric runs/results/target-health store.

    Runs on SQLite or PostgreSQL per ``data/store_config.json``. A bare path means SQLite;
    :meth:`from_config` follows the declared backend.
    """

    def __init__(
        self,
        source: "str | Path | StoreTarget | StoreConfig",
        *,
        key: str | None = None,
        password: str | None = None,
    ) -> None:
        self.target = StoreTarget.coerce(source, key=key, password=password)
        self.sqlite_path = self.target.sqlite_path

    @classmethod
    def from_config(cls, config, *, key: str | None = None, password: str | None = None) -> "MetricStore":
        return cls(StoreTarget.from_config(config, key=key, password=password))

    @property
    def backend(self) -> str:
        return self.target.store.backend

    def connect(self):
        return self.target.connect()

    def initialize(self, *, force: bool = False) -> None:
        """Create/upgrade this store's schema.

        ``force`` skips both the in-process memo and the recorded schema version, so the DDL and the
        additive migrations run even when everything looks current. That is what
        ``dbabrain.db.cli init`` uses: an explicit "build the schema" request should do the work, and
        it is the only way to re-run a repair (an identity-sequence resync, say) on a store whose
        recorded version has not changed.
        """
        if not force and backend_mod.schema_is_ready("MetricStore", self.target):
            return
        # Cross-process check: the daemon's app commands are new processes every run, so the
        # in-process memo above never helps them. schema_meta answers "already built?" with one
        # indexed SELECT instead of ~55 DDL statements per process.
        if not force and backend_mod.remote_schema_is_current(self.target, "MetricStore", METRIC_SCHEMA_VERSION):
            backend_mod.mark_schema_ready("MetricStore", self.target)
            return
        self.target.prepare()
        with self.connect() as conn:
            backend_mod.acquire_schema_lock(conn)
            conn.executescript(SCHEMA_SQL)
            ensure_sqlite_column(
                conn,
                table_name="metric_results",
                column_name="daily_report_created",
                column_sql="daily_report_created BOOLEAN NOT NULL DEFAULT FALSE",
            )
            ensure_sqlite_column(conn, table_name="metric_results", column_name="raw_stdout", column_sql="raw_stdout TEXT")
            ensure_sqlite_column(conn, table_name="metric_results", column_name="raw_stderr", column_sql="raw_stderr TEXT")
            ensure_sqlite_column(conn, table_name="metric_results", column_name="exit_code", column_sql="exit_code INTEGER")
            ensure_sqlite_column(conn, table_name="metric_results", column_name="execution_time", column_sql="execution_time NUMERIC(18,3)")
            ensure_sqlite_column(conn, table_name="metric_results", column_name="collector_type", column_sql="collector_type VARCHAR(4000)")
            ensure_sqlite_column(conn, table_name="metric_results", column_name="category", column_sql="category VARCHAR(4000)")
            ensure_sqlite_column(conn, table_name="metric_results", column_name="error_type", column_sql="error_type VARCHAR(4000)")
            ensure_sqlite_column(
                conn,
                table_name="metric_results",
                column_name="normalized_error_signature",
                column_sql="normalized_error_signature VARCHAR(4000)",
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS ix_metric_results_daily_report_created
                    ON metric_results(daily_report_created);
                """
            )
            conn.execute(history_view_sql(sqlite=self.target.is_sqlite))
            # 2.0.0: every table has its primary key - a SQLite store's archives keyed here, once.
            if self.target.is_sqlite:
                from dbabrain.db.archive_keys import key_sqlite_archives

                key_sqlite_archives(conn)
                held = True
            else:
                held = hold_results_to_the_stored_statuses(conn)
                held = store_keys.hold_foreign_keys(conn, store_keys.METRIC_TABLES) and held
            # A CHECK or key not yet in place leaves the version where it was, so the next process tries again.
            if held:
                backend_mod.record_schema_version(conn, "MetricStore", METRIC_SCHEMA_VERSION)
        backend_mod.mark_schema_ready("MetricStore", self.target)

    # ------------------------------------------------------------------ #
    # Reads that used to be done by opening SQLite directly
    #
    # jobs/status.py, reports/inventory_health.py and reports/server_report.py each opened the
    # store file themselves with sqlite3.connect(). That worked only because the store happened to
    # be SQLite, and it meant the same "read metric_results" logic existed in four places. They call
    # these methods now, so the backend is decided in exactly one layer.
    #
    # Every window here is bounded by a cutoff computed in Python rather than by SQLite's
    # strftime('...','now','-N days'). The old form was untranslatable in one case anyway - the
    # server-report query passed the '-N days' modifier as a *bound parameter*, so no textual
    # rewrite could have reached it - and a plain timestamp comparison is portable and easier to read.
    # ------------------------------------------------------------------ #
    def fetch_freshness(self) -> dict | None:
        """Metric recency overall and per target, for ``jobs status``.

        Returns ``None`` when the store cannot be read at all, which is what the caller renders as
        "no metric data" - a status command must not fail because the store is missing.
        """
        try:
            with self.connect() as conn:
                overall = conn.execute(
                    "SELECT max(collected_at) AS last, count(*) AS n FROM metric_results"
                ).fetchone()
                per_target = conn.execute(
                    "SELECT ip, server_id, max(collected_at) AS last, count(*) AS n "
                    "FROM metric_results GROUP BY ip, server_id ORDER BY last DESC"
                ).fetchall()
        except Exception:  # noqa: BLE001 - missing/locked store is a valid "unknown" answer.
            return None
        return {
            "overall_last": overall["last"] if overall else None,
            "overall_rows": overall["n"] if overall else 0,
            "per_target": [
                {"ip": row["ip"], "server_id": row["server_id"], "last": row["last"], "rows": row["n"]}
                for row in per_target
            ],
        }

    def fetch_health_metrics(self, *, codes: list[str], days: int,
                             as_of: str | None = None) -> list[dict]:
        """Rows behind the inventory health overlay: selected metric codes over a day window.

        ``as_of`` closes the window at a past moment, so a report can be rebuilt for the day it
        describes instead of always ending at "now".
        """
        if not codes:
            return []
        placeholders = ",".join("?" for _ in codes)
        ceiling = as_of_text(as_of)
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT ip, server_id, db_name, metric_code, metric_item, metric_value, "
                "metric_unit, status, message, collected_at "
                "FROM metric_results "
                f"WHERE metric_code IN ({placeholders}) AND collected_at >= ? "
                + ("AND collected_at <= ? " if ceiling else "")
                + "ORDER BY collected_at ASC",
                (*codes, cutoff_text(days, as_of=as_of), *( (ceiling,) if ceiling else () )),
            ).fetchall()
        return [dict(row) for row in rows]

    def fetch_execution_times(self, *, codes: list[str], days: int,
                              as_of: str | None = None) -> list[dict]:
        """How long each collection of these metrics took, over a day window - five narrow columns.

        For the connection probe on the server page: INSTANCE_STATUS every 30 s is ~2,900 rows a
        target a day, and :meth:`fetch_health_metrics` would carry each row's message with it.
        Rows from before 0.30.0 hold no time (``execution_time`` was written for scripts only).
        """
        if not codes:
            return []
        # The column is one this store adds to an older table (initialize), unlike the ones
        # fetch_health_metrics reads.
        self.initialize()
        placeholders = ",".join("?" for _ in codes)
        ceiling = as_of_text(as_of)
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT server_id, target_id, metric_code, status, collected_at, execution_time "
                "FROM metric_results "
                f"WHERE metric_code IN ({placeholders}) AND collected_at >= ? "
                + ("AND collected_at <= ? " if ceiling else "")
                + "ORDER BY collected_at ASC",
                (*codes, cutoff_text(days, as_of=as_of), *((ceiling,) if ceiling else ())),
            ).fetchall()
        return [dict(row) for row in rows]

    def fetch_results_since(self, *, metric_codes: list[str], since: str,
                            db_type: str = "") -> list[sqlite3.Row]:
        """Full result rows for the given metric codes collected at or after ``since``.

        The whole row, not the summary shape :meth:`fetch_health_metrics` returns: the caller here
        is the backup-health report, which re-derives per-database evidence and needs
        ``importance``, ``run_id`` and ``result_id`` as well. Ordered so one server's databases
        arrive together, newest first within each — the order the report renders in, decided here
        rather than re-sorted by every caller.

        ``since`` is an ISO-8601 UTC string, the same shape ``collected_at`` is stored in.
        """
        if not metric_codes:
            return []
        placeholders = ",".join("?" for _ in metric_codes)
        db_type_filter = "AND db_type = ? " if db_type else ""
        with self.connect() as conn:
            return list(
                conn.execute(
                    "SELECT result_id, run_id, collected_at, target_id, server_id, ip, db_type, "
                    "db_name, metric_code, metric_item, metric_value, metric_unit, status, "
                    "importance, message "
                    "FROM metric_results "
                    f"WHERE metric_code IN ({placeholders}) AND collected_at >= ? "
                    + db_type_filter
                    + "ORDER BY server_id, ip, db_name, collected_at DESC, result_id DESC",
                    (*metric_codes, since, *((db_type,) if db_type else ())),
                )
            )

    def fetch_severity_by_server(self, *, days: int, as_of: str | None = None) -> dict[str, dict]:
        """Worst collector-assigned status per server, with the metric codes responsible.

        The fleet report used to re-derive severity from a hand-picked set of signals, while the
        per-server detail page reports the status **the collector computed**. The two disagreed:
        a server with 1533 stack dumps in ``LOG_RECENT_CRITICAL`` read CRITICAL on its own page and
        healthy on the fleet page, because that metric was not one of the signals the fleet rule
        looked at - and was not even loaded.

        Deliberately not restricted to ``HEALTH_CODES``: the point is to see every metric the
        collectors judged, which is exactly what the detail page sees. One aggregate query.

        ``as_of`` closes the window at a past moment, the same way the two sibling queries take it.
        It was the only one of the three without it, so its callers could ask for "the last seven
        days" and nothing else - which is fine for a live report and is why the tests covering it
        expired on a clock rather than on a defect, twice in one day.
        """
        cutoff = cutoff_text(days, as_of=as_of)
        ceiling = as_of_text(as_of)
        with self.connect() as conn:
            # Only the rows of each metric's newest collection - see
            # dbabrain.lib.health_model for why the newest row *per item* is not current state.
            # Partitioning by item kept a CRITICAL lock row "current" for the whole window,
            # because the collection that cleared it wrote its OK under metric_item = NULL and
            # therefore landed in a different partition. 192.0.2.250 showed 17 critical lock
            # results on the fleet page while its own page showed blocking at zero.
            rows = conn.execute(
                "SELECT server_id, status, metric_code, count(*) AS n, max(collected_at) AS newest "
                "FROM ("
                "  SELECT server_id, metric_code, status, collected_at,"
                "         MAX(collected_at) OVER ("
                "           PARTITION BY server_id, metric_code"
                "         ) AS snapshot_at"
                "  FROM metric_results"
                "  WHERE collected_at >= ? AND server_id IS NOT NULL AND server_id <> ''"
                + (" AND collected_at <= ?" if ceiling else "")
                + ") latest "
                "WHERE collected_at = snapshot_at "
                "GROUP BY server_id, status, metric_code",
                (cutoff, *((ceiling,) if ceiling else ())),
            ).fetchall()

        severity: dict[str, dict] = {}
        for row in rows:
            server_id = str(row["server_id"])
            state = str(row["status"] or "").upper()
            entry = severity.setdefault(
                server_id,
                {"worst": "OK", "critical_codes": [], "warning_codes": [],
                 "critical_rows": 0, "warning_rows": 0, "as_of": ""},
            )
            entry["as_of"] = max(entry["as_of"], str(row["newest"] or ""))
            if state in ("CRITICAL", "ERROR"):
                entry["worst"] = "CRITICAL"
                entry["critical_codes"].append(str(row["metric_code"]))
                entry["critical_rows"] += int(row["n"])
            elif state == "WARNING":
                if entry["worst"] != "CRITICAL":
                    entry["worst"] = "WARNING"
                entry["warning_codes"].append(str(row["metric_code"]))
                entry["warning_rows"] += int(row["n"])
        for entry in severity.values():
            entry["critical_codes"] = sorted(set(entry["critical_codes"]))
            entry["warning_codes"] = sorted(set(entry["warning_codes"]))
        return severity

    def fetch_current_problems(self, *, days: int, limit: int = 4000) -> dict[str, list[dict]]:
        """Every not-OK row of each metric's newest collection, per server.

        This is the fleet page's half of "one classifier, two pages". The fleet page used to
        re-derive its own findings from a hand-picked set of signals and then bury the rest in a
        single informational paragraph, so 42 current blocked sessions had no critical card and a
        95 ms latency finding existed only on the server page.

        The two logging-only metrics are pulled in whatever their status says, because their SQL
        returns OK on every branch and :func:`health_model.report_judged_severity` is what decides
        them. Everything else is filtered in SQL: not-OK rows are a small fraction of a snapshot,
        and a metric like MAINTENANCE_INDEX_USAGE emits ~29k rows per collection that must never
        be pulled into a report process.
        """
        judged = ", ".join("?" for _ in health_model.REPORT_JUDGED_CODES)
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT server_id, metric_code, metric_item, metric_value, metric_unit, status, "
                "       message, collected_at "
                "FROM ("
                "  SELECT server_id, metric_code, metric_item, metric_value, metric_unit, status,"
                "         message, collected_at,"
                "         MAX(collected_at) OVER ("
                "           PARTITION BY server_id, metric_code"
                "         ) AS snapshot_at"
                "  FROM metric_results"
                "  WHERE collected_at >= ? AND server_id IS NOT NULL AND server_id <> ''"
                ") latest "
                "WHERE collected_at = snapshot_at "
                "  AND (upper(COALESCE(status, '')) NOT IN ('OK', 'LOGGING') "
                f"       OR metric_code IN ({judged})) "
                "ORDER BY server_id, metric_code, metric_item "
                "LIMIT ?",
                (cutoff_text(days), *health_model.REPORT_JUDGED_CODES, int(limit)),
            ).fetchall()
        by_server: dict[str, list[dict]] = {}
        for row in rows:
            by_server.setdefault(str(row["server_id"]), []).append(dict(row))
        return by_server

    def fetch_metric_freshness(self, *, days: int,
                               as_of: str | None = None) -> dict[str, list[dict]]:
        """Per ``(server, metric_code)``: when it was last attempted, last succeeded, and what it
        says now — the answer to "is this page describing the present?" for each metric separately.

        A server-wide "data age: 3 minutes" is not that answer. On 192.0.2.250 it read three
        minutes old while ``LOG_RECENT_CRITICAL`` was 48 hours stale and
        ``QUERY_LONG_WAITING_OR_ROLLBACK_REQUESTS`` 37 hours, both against a five-minute cadence:
        the freshest metric hid every late one behind it.

        A success is a row that is not ERROR and whose ``error_type`` is not a collector failure
        (:data:`event_policy.COLLECTOR_FAILURE_ERROR_TYPES`). Status alone cannot decide this: a
        target's severity map downgrades connect and auth failures to WARNING, so on
        192.0.2.250 four metrics had been returning ``AUTH_FAILED`` for a day while reading as
        ordinary warnings — and the report went on showing the values from before the credential
        broke, as current.
        """
        cutoff = cutoff_text(days, as_of=as_of)
        ceiling = as_of_text(as_of)
        failures = ", ".join(f"'{name}'" for name in event_policy.COLLECTOR_FAILURE_ERROR_TYPES)
        # One pass. The aggregates are windowed rather than grouped so the newest row's own
        # status and message can ride along: "this metric last succeeded 37 hours ago" is only
        # half an answer without "and what it says now is Login failed for user 'dbabrain'".
        success = ("upper(COALESCE(status, '')) <> 'ERROR' "
                   f"AND upper(COALESCE(error_type, '')) NOT IN ({failures})")
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT server_id, metric_code, db_type, collector_type, status, message, "
                "       last_attempt, last_success, rows_in_window "
                "FROM ("
                "  SELECT server_id, metric_code, db_type, collector_type, status, message,"
                "         MAX(collected_at) OVER (PARTITION BY server_id, metric_code)"
                "             AS last_attempt,"
                f"         MAX(CASE WHEN {success} THEN collected_at END)"
                "             OVER (PARTITION BY server_id, metric_code) AS last_success,"
                "         COUNT(*) OVER (PARTITION BY server_id, metric_code) AS rows_in_window,"
                "         ROW_NUMBER() OVER ("
                "           PARTITION BY server_id, metric_code"
                "           ORDER BY collected_at DESC, result_id DESC"
                "         ) AS recency"
                "  FROM metric_results"
                "  WHERE collected_at >= ? AND server_id IS NOT NULL AND server_id <> ''"
                + ("  AND collected_at <= ? " if ceiling else "")
                + ") latest "
                "WHERE recency = 1",
                (cutoff, *((ceiling,) if ceiling else ())),
            ).fetchall()
        by_server: dict[str, list[dict]] = {}
        for row in rows:
            by_server.setdefault(str(row["server_id"]), []).append(dict(row))
        return by_server

    def fetch_server_series(self, *, server_id: str, days: int,
                            as_of: str | None = None) -> list[dict]:
        """Chartable metric history for one server, oldest first.

        NULL-item rows are relabelled rather than dropped. The old ``metric_item IS NOT NULL``
        filter discarded exactly the rows that say a metric is currently failing or currently
        empty, so the page kept charting the last values the metric produced *before* it broke and
        presented them as the present.

        **All** of them come through, including the OK "SQL returned no rows" ones, even though
        those are never charted. They are what makes a metric's newest-collection timestamp
        correct, and :func:`server_report.load_server_series` drops them once it has used them.
        Filtering them out here instead looked equivalent and was not: with the OK rows gone, a
        *cleared* collector failure became the newest thing the metric had, so a target that
        recovered hours ago still reported the failure as current.
        """
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT metric_code, "
                "       COALESCE(metric_item, ?) AS metric_item, "
                "       metric_value, metric_unit, status, message, collected_at "
                "FROM metric_results "
                "WHERE server_id = ? AND collected_at >= ? "
                + ("AND collected_at <= ? " if as_of_text(as_of) else "")
                + "ORDER BY collected_at ASC",
                (health_model.COLLECTOR_ITEM, server_id, cutoff_text(days, as_of=as_of),
                 *((as_of_text(as_of),) if as_of_text(as_of) else ())),
            ).fetchall()
        return [dict(row) for row in rows]

    def archive_old_results(self, *, retention_days: int = 30) -> int:
        """Move metric_results rows older than ``retention_days`` into
        ``metric_results_archive`` (kept, not deleted) and remove them from the live
        table. Returns the number of rows archived. The copy + delete run in one
        transaction so a row is never lost or duplicated."""
        self.initialize()
        # The cutoff and the archive stamp are computed in Python and bound as parameters.
        #
        # This used to inline SQLite's three-argument strftime('%Y-...','now','-N days'). PostgreSQL
        # has no such function, and the dialect translator only rewrites the two-argument UTC-now
        # form, so on a PostgreSQL store every metrics run died with
        # "function strftime(unknown, unknown, unknown) does not exist" - which is what broke the
        # metrics and SLA app commands immediately after the cutover. Teaching the translator a
        # second strftime shape would work; not generating engine-specific SQL in the first place is
        # better, and reads more plainly besides.
        days = max(int(retention_days), 0)
        cutoff = cutoff_text(days)
        archived_at = utc_now_text()
        with self.connect() as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM metric_results WHERE collected_at < ?", (cutoff,)
            ).fetchone()[0]
            if count:
                # Two metric batches archive at once: the second's rows are the first's, and the key
                # (2.0.0) would fail its whole collection - skipped instead, as the keyless archive
                # took them twice (9232 ids on the estate). No conflict target: a store whose
                # archive has no key yet inserts as before, on SQLite and PostgreSQL alike.
                conn.execute(
                    f"INSERT INTO metric_results_archive ({_ARCHIVE_COLUMNS}, archived_at) "
                    f"SELECT {_ARCHIVE_COLUMNS}, ? "
                    f"FROM metric_results WHERE collected_at < ? ON CONFLICT DO NOTHING",
                    (archived_at, cutoff),
                )
                conn.execute("DELETE FROM metric_results WHERE collected_at < ?", (cutoff,))
        return int(count)

    def start_run(self, *, started_at: str, status: str = "RUNNING", message: str = "") -> int:
        self.initialize()
        with self.connect() as conn:
            cursor = conn.execute(
                "INSERT INTO metric_runs (started_at, status, message) VALUES (?, ?, ?);",
                (started_at, status, message),
            )
            return int(cursor.lastrowid)

    def finish_run(
        self,
        *,
        run_id: int,
        finished_at: str,
        status: str,
        target_count: int,
        metric_count: int,
        result_count: int,
        error_count: int,
        warning_count: int,
        critical_count: int,
        message: str,
    ) -> None:
        self.initialize()
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE metric_runs
                SET finished_at = ?, status = ?, target_count = ?, metric_count = ?,
                    result_count = ?, error_count = ?, warning_count = ?, critical_count = ?, message = ?
                WHERE run_id = ?;
                """,
                (
                    finished_at,
                    status,
                    target_count,
                    metric_count,
                    result_count,
                    error_count,
                    warning_count,
                    critical_count,
                    message,
                    run_id,
                ),
            )

    def insert_results(self, *, run_id: int, results: list[MetricResult]) -> int:
        self.initialize()
        if not results:
            return 0
        with self.connect() as conn:
            conn.executemany(
                """
                INSERT INTO metric_results
                (
                    run_id, target_id, server_id, ip, db_type, db_name, metric_code,
                    metric_item, metric_value, metric_unit, status, importance, message, collected_at,
                    raw_stdout, raw_stderr, exit_code, execution_time,
                    collector_type, category, error_type, normalized_error_signature
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                [
                    (
                        run_id,
                        item.target_id,
                        item.server_id,
                        item.ip,
                        item.db_type,
                        item.db_name,
                        item.metric_code,
                        # Every free-text column the collected SQL can influence goes through the
                        # NUL scrub, not just `message`: metric_item and metric_value are built
                        # from server-side values too, and one NUL anywhere fails the whole batch.
                        _sqlite_text(item.metric_item),
                        _sqlite_text(item.metric_value),
                        item.metric_unit,
                        item.status,
                        item.importance,
                        _sqlite_text(item.message),
                        item.collected_at,
                        _sqlite_text(item.raw_stdout),
                        _sqlite_text(item.raw_stderr),
                        _sqlite_int(item.exit_code),
                        _sqlite_float(item.execution_time),
                        _sqlite_text(item.collector_type),
                        _sqlite_text(item.category),
                        _sqlite_text(item.error_type),
                        _sqlite_text(item.normalized_error_signature),
                    )
                    for item in results
                ],
            )
        return len(results)

    def mark_daily_report_created(self, *, result_ids: list[int]) -> int:
        self.initialize()
        clean_ids = sorted({int(result_id) for result_id in result_ids if int(result_id) > 0})
        if not clean_ids:
            return 0
        placeholders = ", ".join("?" for _ in clean_ids)
        with self.connect() as conn:
            cursor = conn.execute(
                f"""
                UPDATE metric_results
                SET daily_report_created = TRUE
                WHERE result_id IN ({placeholders});
                """,
                clean_ids,
            )
            return int(cursor.rowcount)

    # `mark_daily_report_created_for_scope` was deleted on 2026-08-16, for the same reason as its
    # twin in `store.py`: byte-identical to `DbaBrainStore.mark_metric_daily_report_created_for_scope`
    # and called by nothing. The reports app holds a `DbaBrainStore`, so that is where the scoped
    # mark stayed.

    def rebuild_target_health(self, *, run_id: int, since: str | None = None) -> int:
        self.initialize()
        # The table holds ~15.2 million rows and has no index on run_id (it has an index on
        # collected_at and on (target_id, metric_code, collected_at DESC)). Without `since`,
        # every pass ended with a full table scan; bounding by collected_at >= ? lets the
        # collected_at index answer the query.
        since_clause = " AND collected_at >= ?" if since else ""
        params = (run_id, since) if since else (run_id,)
        with self.connect() as conn:
            rows = list(
                conn.execute(
                    f"""
                    SELECT run_id, target_id, server_id, ip, db_type, db_name, status, importance, message, collected_at
                    FROM metric_results
                    WHERE run_id = ?{since_clause};
                    """,
                    params,
                )
            )
            conn.execute("DELETE FROM target_health WHERE run_id = ?;", (run_id,))
            if not rows:
                return 0

            grouped: dict[str, list[sqlite3.Row]] = {}
            for row in rows:
                grouped.setdefault(str(row["target_id"] or ""), []).append(row)

            health_rows = []
            for target_id, target_rows in grouped.items():
                status = _target_health_status(target_rows)
                counts = _status_counts(target_rows)
                score = sum(
                    int(row["importance"] or 0)
                    for row in target_rows
                    if str(row["status"] or "").upper() in {"ERROR", "CRITICAL", "WARNING", "NO_DATA"}
                )
                messages = [
                    str(row["message"] or "").strip()
                    for row in target_rows
                    if str(row["message"] or "").strip()
                    and str(row["status"] or "").upper() in {"ERROR", "CRITICAL", "WARNING", "NO_DATA"}
                ]
                first = target_rows[0]
                health_rows.append(
                    (
                        run_id,
                        target_id,
                        first["server_id"],
                        first["ip"],
                        first["db_type"],
                        first["db_name"],
                        status,
                        score,
                        counts["ERROR"],
                        counts["WARNING"],
                        counts["CRITICAL"],
                        counts["NO_DATA"],
                        counts["OK"],
                        "\n".join(messages[:5]),
                        max(str(row["collected_at"] or "") for row in target_rows),
                    )
                )

            conn.executemany(
                """
                INSERT INTO target_health
                (
                    run_id, target_id, server_id, ip, db_type, db_name, status, score,
                    error_count, warning_count, critical_count, no_data_count, ok_count,
                    message, collected_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                health_rows,
            )
            return len(health_rows)

    def latest_result_time(self, *, target_id: str, metric_code: str) -> str | None:
        self.initialize()
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT collected_at
                FROM metric_results
                WHERE target_id = ? AND metric_code = ?
                ORDER BY collected_at DESC, result_id DESC
                LIMIT 1;
                """,
                (target_id, metric_code),
            ).fetchone()
        return str(row["collected_at"]) if row else None

    def fetch_reads(
        self,
        *,
        metric_code: str,
        target_id: str | None = None,
        server_id: str | None = None,
        items: list[str] | None,
        statuses: list[str],
        reads: int,
        newer_than: str,
        before: str | None = None,
    ) -> list[dict[str, Any]]:
        """The rows of the newest ``reads`` reads of one metric - what a ``store_reads`` declaration hands a
        collector (2.1.0, plan 20261211_plan_metrics_read_from_the_store.md).

        One generic read, no metric named in it: by ``target_id`` (``same``) or by ``server_id``
        (``same_server``), so ``ix_metric_results_target_metric_time`` or
        ``ix_metric_results_server_metric_time`` answers it. A read is one ``collected_at``; only rows of
        ``statuses`` and of ``items`` (``None``: every item) count, collected at ``newer_than`` or later and
        before ``before`` when given. A failed read - its one row has no item and is not OK - is never a
        read, whatever ``statuses`` say. The live table only: what a collector compares is recent, and
        ``metric_results_archive`` holds what is older than any declaration may ask for.

        Rows newest read first, each read's rows in the order they were stored:
        ``{result_id, target_id, collected_at, metric_code, metric_item, metric_value, metric_unit, status,
        message}``.
        """
        if bool(target_id) == bool(server_id):
            raise ValueError("fetch_reads takes target_id or server_id, one of them.")
        wanted = sorted({str(status).strip().upper() for status in statuses if str(status).strip()})
        if reads < 1 or not wanted:
            return []
        conditions = ["target_id = ?" if target_id else "server_id = ?", "metric_code = ?", "collected_at >= ?"]
        params: list[Any] = [target_id or server_id, metric_code, newer_than]
        if before:
            conditions.append("collected_at < ?")
            params.append(before)
        conditions.append(f"upper(COALESCE(status, '')) IN ({', '.join('?' for _ in wanted)})")
        params.extend(wanted)
        conditions.append("(metric_item IS NOT NULL OR upper(COALESCE(status, '')) IN ('OK', 'LOGGING'))")
        if items is not None:
            names = sorted({str(item) for item in items})
            if not names:
                return []
            conditions.append(f"metric_item IN ({', '.join('?' for _ in names)})")
            params.extend(names)
        where = " AND ".join(conditions)
        self.initialize()
        with self.connect() as conn:
            moments = [row["collected_at"] for row in conn.execute(
                f"""
                SELECT collected_at
                FROM metric_results
                WHERE {where}
                GROUP BY collected_at
                ORDER BY collected_at DESC
                LIMIT ?;
                """,
                (*params, int(reads)),
            ).fetchall()]
            if not moments:
                return []
            rows = conn.execute(
                f"""
                SELECT result_id, target_id, collected_at, metric_code, metric_item, metric_value,
                       metric_unit, status, message
                FROM metric_results
                WHERE {where} AND collected_at IN ({', '.join('?' for _ in moments)})
                ORDER BY collected_at DESC, result_id;
                """,
                (*params, *moments),
            ).fetchall()
        return [{key: row[key] for key in ("result_id", "target_id", "collected_at", "metric_code", "metric_item",
                                           "metric_value", "metric_unit", "status", "message")} for row in rows]

    def reported_event_items(self, *, target_id: str, metric_code: str, items: list[str]) -> set[str]:
        """The ``event`` items among ``items`` an earlier report already told for this target and metric.

        An event row names something that happened once - a restart, keyed by when it came back up - and
        its collector reads it again on every pass while it stays in its look-back window, each read stored
        like any read. Telling it once is the report side's (the operator, 2026-12-11): a level report marks
        the rows it told (``daily_report_created``), and an event whose item a marked row already holds was
        told. Rows moved to ``metric_results_archive`` are older than any look-back the event collectors
        state, so this table alone is asked.
        """
        wanted = sorted({str(item) for item in items if item})
        if not wanted:
            return set()
        self.initialize()
        marks = ", ".join("?" for _ in wanted)
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT DISTINCT metric_item
                FROM metric_results
                WHERE target_id = ? AND metric_code = ? AND metric_unit = 'event'
                  AND daily_report_created = TRUE AND metric_item IN ({marks});
                """,
                (target_id, metric_code, *wanted),
            ).fetchall()
        return {str(row["metric_item"]) for row in rows}

    def restart_event_rows(self, *, since: str, server_id: str | None = None) -> list[sqlite3.Row]:
        """The restart events (``HOST_RESTART`` / ``INSTANCE_RESTART``, unit ``event``) stored since
        ``since``, of one server or all - what a restart message counts as "told before" and what the
        pages' red block lists (1.557)."""
        self.initialize()
        sql = """
            SELECT result_id, target_id, server_id, ip, db_type, metric_code, metric_item, metric_value,
                   metric_unit, status, message, collected_at
            FROM metric_results
            WHERE metric_code IN ('HOST_RESTART', 'INSTANCE_RESTART') AND metric_unit = 'event'
              AND collected_at >= ?
        """
        params: list[Any] = [since]
        if server_id:
            sql += " AND server_id = ?"
            params.append(server_id)
        with self.connect() as conn:
            return list(conn.execute(sql + " ORDER BY collected_at, result_id;", tuple(params)).fetchall())

    def failed_rows_between(self, *, server_id: str, start: str, end: str, limit: int = 2000) -> list[sqlite3.Row]:
        """One server's reads that were not OK between two moments - the alerts a restart caused, which
        its message names as part of it (1.557)."""
        self.initialize()
        with self.connect() as conn:
            return list(conn.execute(
                """
                SELECT metric_code, metric_unit, metric_item, status, message, collected_at
                FROM metric_results
                WHERE server_id = ? AND collected_at >= ? AND collected_at <= ?
                  AND upper(COALESCE(status, '')) NOT IN ('OK', 'LOGGING')
                ORDER BY collected_at
                LIMIT ?;
                """,
                (server_id, start, end, int(limit)),
            ).fetchall())

    def latest_successful_result_time(self, *, target_id: str, metric_code: str) -> str | None:
        self.initialize()
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT collected_at
                FROM metric_results
                WHERE target_id = ?
                  AND metric_code = ?
                  AND upper(COALESCE(status, '')) <> 'ERROR'
                  AND NOT (
                      upper(COALESCE(status, '')) = 'WARNING'
                      AND lower(COALESCE(message, '')) LIKE 'sql execution failed:%'
                  )
                ORDER BY collected_at DESC, result_id DESC
                LIMIT 1;
                """,
                (target_id, metric_code),
            ).fetchone()
        return str(row["collected_at"]) if row else None

    def latest_result_times(
        self,
        *,
        pairs: Iterable[tuple[str, str]],
    ) -> dict[tuple[str, str], tuple[str | None, str | None]]:
        """Read the newest and newest successful collected_at for multiple (target_id, metric_code) pairs.

        Executed over a single store connection, chunked in batches of 200 pairs. A CTE with a column
        list `WITH p(target_id, metric_code) AS (VALUES (?, ?), ...)` and two correlated scalar
        subqueries lets the `(target_id, metric_code, collected_at DESC)` index answer each pair.
        Pairs with no matching row map to `(None, None)`. An empty `pairs` returns `{}` without connecting.
        """
        clean_pairs = list(dict.fromkeys((str(t), str(m)) for t, m in pairs))
        if not clean_pairs:
            return {}
        self.initialize()
        results: dict[tuple[str, str], tuple[str | None, str | None]] = {
            pair: (None, None) for pair in clean_pairs
        }
        chunk_size = 200
        with self.connect() as conn:
            for i in range(0, len(clean_pairs), chunk_size):
                chunk = clean_pairs[i:i + chunk_size]
                values_clause = ", ".join("(?, ?)" for _ in chunk)
                params: list[str] = []
                for target_id, metric_code in chunk:
                    params.extend([target_id, metric_code])
                stmt = f"""
                WITH p(target_id, metric_code) AS (
                    VALUES {values_clause}
                )
                SELECT p.target_id,
                       p.metric_code,
                       (
                           SELECT m1.collected_at
                           FROM metric_results m1
                           WHERE m1.target_id = p.target_id AND m1.metric_code = p.metric_code
                           ORDER BY m1.collected_at DESC, m1.result_id DESC
                           LIMIT 1
                       ) AS latest_at,
                       (
                           SELECT m2.collected_at
                           FROM metric_results m2
                           WHERE m2.target_id = p.target_id
                             AND m2.metric_code = p.metric_code
                             AND upper(COALESCE(m2.status, '')) <> 'ERROR'
                             AND NOT (
                                 upper(COALESCE(m2.status, '')) = 'WARNING'
                                 AND lower(COALESCE(m2.message, '')) LIKE 'sql execution failed:%'
                             )
                           ORDER BY m2.collected_at DESC, m2.result_id DESC
                           LIMIT 1
                       ) AS latest_success_at
                FROM p;
                """
                for row in conn.execute(stmt, params):
                    t_id = str(row["target_id"])
                    m_code = str(row["metric_code"])
                    lat = str(row["latest_at"]) if row["latest_at"] is not None else None
                    lsuc = str(row["latest_success_at"]) if row["latest_success_at"] is not None else None
                    results[(t_id, m_code)] = (lat, lsuc)
        return results

    def fetch_latest_results(
        self,
        *,
        limit: int,
        status: str | None = None,
        importance_min: int | None = None,
        target_id: str | None = None,
        metric_code: str | None = None,
    ) -> list[sqlite3.Row]:
        self.initialize()
        where, params = _filters(status=status, importance_min=importance_min, target_id=target_id, metric_code=metric_code)
        with self.connect() as conn:
            return list(
                conn.execute(
                    f"""
                    SELECT result_id, run_id, collected_at, target_id, server_id, ip, db_type, db_name,
                           metric_code, metric_item, metric_value, metric_unit, status, importance,
                           message, daily_report_created, collector_type, category,
                           error_type, normalized_error_signature
                    FROM metric_results
                    {where}
                    ORDER BY collected_at DESC, result_id DESC
                    LIMIT ?;
                    """,
                    (*params, limit),
                )
            )

    def latest_values(self, *, metric_code: str, since: str) -> dict[tuple[str, str], str]:
        """``{(server_id, metric_item): metric_value}`` - each item's newest value of ``metric_code``
        collected since ``since`` (UTC text). The backup page's coverage reads each database's
        recovery model from ``DATABASE_CONFIG`` with it (0.41.0, 1.396): a SIMPLE database has no log
        to back up, and was called incomplete for want of one."""
        self.initialize()
        with self.connect() as conn:
            rows = conn.execute(
                # A collection that failed writes its row with no item: it names no database, and
                # str(None) would have been read as one called "None" (1.533).
                "SELECT server_id, metric_item, metric_value FROM metric_results "
                "WHERE metric_code = ? AND collected_at >= ? AND metric_item IS NOT NULL "
                "ORDER BY collected_at, result_id;",
                (metric_code, since)).fetchall()
        return {(str(row["server_id"]), str(row["metric_item"])): str(row["metric_value"] or "") for row in rows}

    def mount_readings(self, *, server_ids: list[str], since: str) -> list[sqlite3.Row]:
        """Every ``OS_DISK_USAGE`` reading of a mount (an item that is a path) of the given hosts since ``since``,
        oldest first: ``server_id``, ``metric_item``, ``message``, ``collected_at``. The backup and restore pages
        read their repositories' size and the filesystem's growth from it (2.1, 1.564) - only the repository
        hosts', never every server's disks."""
        if not server_ids:
            return []
        self.initialize()
        marks = ",".join("?" for _ in server_ids)
        with self.connect() as conn:
            return conn.execute(
                "SELECT server_id, metric_item, message, collected_at FROM metric_results "
                f"WHERE metric_code = 'OS_DISK_USAGE' AND server_id IN ({marks}) AND collected_at >= ? "
                "AND metric_item LIKE '/%' ORDER BY collected_at, result_id;",
                (*server_ids, since)).fetchall()

    def fetch_alert_results(
        self,
        *,
        run_id: int | None,
        importance_min: int,
        include_warning: bool,
        include_ok: bool,
    ) -> list[sqlite3.Row]:
        self.initialize()
        statuses = ["ERROR", "CRITICAL"]
        if include_warning:
            statuses.append("WARNING")
        if include_ok:
            statuses.append("OK")
        params: list[object] = [importance_min, *statuses]
        run_filter = ""
        if run_id is not None:
            run_filter = "AND run_id = ?"
            params.append(run_id)
        placeholders = ", ".join("?" for _ in statuses)
        with self.connect() as conn:
            return list(
                conn.execute(
                    f"""
                    SELECT run_id, collected_at, target_id, server_id, ip, db_name, metric_code,
                           metric_item, metric_value, metric_unit, status, importance, message,
                           daily_report_created
                    FROM metric_results
                    WHERE (importance >= ? OR upper(status) IN ({placeholders}))
                      {run_filter}
                    ORDER BY importance DESC, collected_at DESC, result_id DESC;
                    """,
                    params,
                )
            )

    def latest_run_id(self) -> int | None:
        self.initialize()
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT run_id
                FROM metric_runs
                ORDER BY run_id DESC
                LIMIT 1;
                """
            ).fetchone()
        return int(row["run_id"]) if row else None

    def fetch_run_results(
        self,
        *,
        run_id: int,
        db_type: str | None = None,
        target_id: str | None = None,
    ) -> list[sqlite3.Row]:
        self.initialize()
        clauses = ["run_id = ?"]
        params: list[object] = [run_id]
        if db_type:
            clauses.append("db_type = ?")
            params.append(db_type.lower())
        if target_id:
            clauses.append("target_id = ?")
            params.append(target_id)
        where = " AND ".join(clauses)
        with self.connect() as conn:
            return list(
                conn.execute(
                    f"""
                    SELECT result_id, run_id, collected_at, target_id, server_id, ip, db_type, db_name,
                           metric_code, metric_item, metric_value, metric_unit, status, importance,
                           message, daily_report_created, collector_type, category,
                           error_type, normalized_error_signature
                    FROM metric_results
                    WHERE {where}
                    ORDER BY target_id, metric_code, result_id;
                    """,
                    params,
                )
            )

    def fetch_latest_report_results(
        self,
        *,
        db_type: str | None = None,
        target_id: str | None = None,
        metric_code: str | None = None,
        metric_codes: set[str] | None = None,
    ) -> list[sqlite3.Row]:
        self.initialize()
        clauses: list[str] = []
        params: list[object] = []
        if db_type:
            clauses.append("r.db_type = ?")
            params.append(db_type.lower())
        if target_id:
            clauses.append("r.target_id = ?")
            params.append(target_id)
        if metric_code:
            clauses.append("r.metric_code = ?")
            params.append(metric_code)
        elif metric_codes is not None:
            if not metric_codes:
                return []
            placeholders = ", ".join("?" for _ in metric_codes)
            clauses.append(f"r.metric_code IN ({placeholders})")
            params.extend(sorted(metric_codes))
        extra_where = " AND " + " AND ".join(clauses) if clauses else ""
        with self.connect() as conn:
            return list(
                conn.execute(
                    f"""
                    SELECT r.result_id, r.run_id, r.collected_at, r.target_id, r.server_id, r.ip,
                           r.db_type, r.db_name, r.metric_code, r.metric_item, r.metric_value,
                           r.metric_unit, r.status, r.importance, r.message, r.daily_report_created
                    FROM metric_results AS r
                    WHERE r.collected_at = (
                        SELECT MAX(inner_r.collected_at)
                        FROM metric_results AS inner_r
                        WHERE inner_r.target_id = r.target_id
                          AND inner_r.metric_code = r.metric_code
                    )
                    {extra_where}
                    ORDER BY r.metric_code, r.target_id, r.result_id;
                    """,
                    params,
                )
            )


def _filters(
    *,
    status: str | None,
    importance_min: int | None,
    target_id: str | None,
    metric_code: str | None,
) -> tuple[str, list[object]]:
    clauses: list[str] = []
    params: list[object] = []
    if status:
        clauses.append("upper(status) = ?")
        params.append(status.upper())
    if importance_min is not None:
        clauses.append("importance >= ?")
        params.append(importance_min)
    if target_id:
        clauses.append("target_id = ?")
        params.append(target_id)
    if metric_code:
        clauses.append("metric_code = ?")
        params.append(metric_code)
    return ("WHERE " + " AND ".join(clauses), params) if clauses else ("", params)


def cutoff_text(days: int, *, as_of: str | None = None) -> str:
    """UTC timestamp ``days`` before now (or before ``as_of``), in the store's text format.

    The store keeps timestamps as ISO-8601 UTC text, so a window can be expressed as a plain string
    comparison that means the same thing on both backends - no ``strftime`` modifier, no
    ``interval`` arithmetic, and nothing for the dialect translator to get wrong.
    """
    end = _parse_as_of(as_of) or datetime.now(timezone.utc)
    return (end - timedelta(days=int(days))).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_as_of(as_of: str | None) -> datetime | None:
    """``as_of`` as a UTC datetime, or None for "now"."""
    text = str(as_of or "").strip()
    if not text:
        return None
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def as_of_text(as_of: str | None) -> str | None:
    """The upper bound of a window, in the store's text format, or None for "up to now".

    Every report window is open-ended at the top because the normal question is "what is true
    now". Rebuilding a report for a past date is the same query with a ceiling on it: without
    one, a report built for 1 August would happily read rows collected on the 3rd and claim to
    be the 1st.
    """
    end = _parse_as_of(as_of)
    return end.strftime("%Y-%m-%dT%H:%M:%SZ") if end else None




def _sqlite_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        return _without_nul(value.decode("utf-8", errors="replace"))
    return _without_nul(str(value))


def _without_nul(text: str) -> str:
    """Drop NUL characters, which PostgreSQL refuses in a text column.

    SQL Server's nvarchar happily holds ``0x0000``, and ``sys.dm_exec_sql_text`` hands it straight
    back — so a metric that quotes the running statement can carry one. Postgres then rejects the
    INSERT with ``invalid byte sequence for encoding "UTF8": 0x00`` and, because the whole batch
    is one executemany, **the entire collection run dies** — every metric for every remaining
    target, over one stray byte in one session's SQL text. Found when LOCK_TRANSACTION_HOLDERS
    started succeeding on 192.0.2.115 and immediately killed the run.

    Dropped rather than escaped: NUL carries no meaning in a message a human reads, and the
    alternative (refusing the row) loses a real finding to a formatting artifact.
    """
    return text.replace("\x00", "") if "\x00" in text else text


def _sqlite_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    return int(value)


def _sqlite_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    return float(value)


# Columns shared by metric_results and metric_results_archive (archive adds archived_at).
_ARCHIVE_COLUMNS = (
    "result_id, run_id, target_id, server_id, ip, db_type, db_name, metric_code, "
    "metric_item, metric_value, metric_unit, status, importance, message, collected_at, "
    "daily_report_created, raw_stdout, raw_stderr, exit_code, execution_time, "
    "collector_type, category, error_type, normalized_error_signature"
)

#: Every metric sample the store holds, live or archived, as one relation (2.88.13). Rows older than the
#: archive window move to metric_results_archive, so a question about a day months back had to UNION the two
#: tables by hand - every agent in the Claude bench's round 2 did. ``archived_at`` is NULL for a live row.
HISTORY_VIEW = "metric_results_all"

#: The archive's index for that read; ``db archive-index`` builds it on a store made before 2.88.13.
ARCHIVE_HISTORY_INDEX = "ix_metric_results_archive_server_metric_time"
ARCHIVE_HISTORY_INDEX_COLUMNS = "server_id, metric_code, collected_at"


#: The non-stored statuses the live table held when the CHECK came (2026-12-10: 4072 WARN), and what
#: each is stored as. UNKNOWN is history from before 2026-07-28 that the readers always took for a
#: warning; NULL never occurred and would be a collection with nothing to say.
LEGACY_STATUS_AS = {"WARN": "WARNING", "UNKNOWN": "WARNING", None: "NO_DATA"}


def hold_results_to_the_stored_statuses(conn: Any) -> bool:
    """Bring a PostgreSQL store's ``metric_results.status`` to one vocabulary and hold it there.

    ``CREATE TABLE IF NOT EXISTS`` leaves a table made before version 5 without the CHECK, so it is
    added here - run twice, it changes nothing. In order:

    1. Every status the table holds, read through ``ix_metric_results_status`` one value at a time
       (a loose index scan: a handful of index probes, never the 19 GB table).
    2. Each one outside :data:`metric_status.RESULT_STATUSES` rewritten through the same index
       (:data:`LEGACY_STATUS_AS`; any other word to ``ERROR``). This comes first because a CHECK
       added ``NOT VALID`` is still checked on every UPDATE - and the report marks old rows
       (``daily_report_created``), which a single row left ``WARN`` would then fail.
    3. The CHECK added ``NOT VALID``: from then on every insert and update is held to it, and step 2
       has already made the old rows pass. ``VALIDATE CONSTRAINT`` would read the whole table to
       prove it again, so it is not run here; an operator can, in a quiet hour.

    ``ALTER TABLE`` needs the table's strongest lock for an instant, and the table is written all
    the time: behind a long report read, every insert would queue behind the ALTER. So it waits at
    most five seconds, in a savepoint, and gives up rather than stall collection - answering False,
    and the caller leaves the schema version alone so the next process tries again.

    The archive is left as it is: it has no index on ``status`` to rewrite it by, nothing writes to
    its old rows, and every row it gains from now on comes from the live table, already held.
    """
    present = conn.execute(
        "SELECT 1 AS present FROM pg_constraint WHERE conname = ? AND conrelid = 'metric_results'::regclass",
        (STATUS_CHECK,)).fetchone()
    if present:
        return True
    held_by_index = conn.execute(
        "WITH RECURSIVE seen AS ("
        " SELECT min(status) AS status FROM metric_results"
        " UNION ALL"
        " SELECT (SELECT min(status) FROM metric_results WHERE status > seen.status) FROM seen"
        " WHERE seen.status IS NOT NULL)"
        " SELECT status FROM seen WHERE status IS NOT NULL").fetchall()
    statuses: list[str | None] = [row["status"] for row in held_by_index]
    if conn.execute("SELECT 1 AS present FROM metric_results WHERE status IS NULL LIMIT 1").fetchone():
        statuses.append(None)
    for status in statuses:
        if metric_status.is_stored(status):
            continue
        stored = LEGACY_STATUS_AS.get(status)
        if stored is None:
            normalized = metric_status.normalize(status)
            stored = normalized if metric_status.is_stored(normalized) else "ERROR"
        if status is None:
            conn.execute("UPDATE metric_results SET status = ? WHERE status IS NULL", (stored,))
        else:
            conn.execute("UPDATE metric_results SET status = ? WHERE status = ?", (stored, status))
    conn.execute("SAVEPOINT metric_status_check")
    try:
        conn.execute("SET LOCAL lock_timeout = '5s'")
        conn.execute(f"ALTER TABLE metric_results ADD CONSTRAINT {STATUS_CHECK} "
                     f"CHECK ({metric_status.check_sql()}) NOT VALID")
    except Exception:  # noqa: BLE001 - a lock not had in 5 s; the next process tries again
        conn.execute("ROLLBACK TO SAVEPOINT metric_status_check")
        return False
    conn.execute("RELEASE SAVEPOINT metric_status_check")
    return True


def history_view_sql(*, sqlite: bool) -> str:
    """The view's DDL - SQLite has no ``OR REPLACE`` for a view, PostgreSQL no ``IF NOT EXISTS``."""
    head = f"CREATE VIEW IF NOT EXISTS {HISTORY_VIEW}" if sqlite else f"CREATE OR REPLACE VIEW {HISTORY_VIEW}"
    # archived_at is a timestamptz on PostgreSQL since 1.504, and both sides of a UNION are one type.
    moment = "TEXT" if sqlite else "TIMESTAMPTZ"
    return (f"{head} AS SELECT {_ARCHIVE_COLUMNS}, CAST(NULL AS {moment}) AS archived_at FROM metric_results "
            f"UNION ALL SELECT {_ARCHIVE_COLUMNS}, archived_at FROM metric_results_archive")


SCHEMA_SQL = """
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
    -- One vocabulary, dbabrain.lib.metric_status.RESULT_STATUSES (version 5, 2.1.0).
    status VARCHAR(4000) NOT NULL CONSTRAINT ck_metric_results_status
        CHECK (status IS NOT NULL AND status IN ('OK', 'LOGGING', 'WARNING', 'CRITICAL', 'ERROR', 'NO_DATA')),
    importance INTEGER,
    message TEXT,
    collected_at TIMESTAMPTZ NOT NULL,
    daily_report_created BOOLEAN NOT NULL DEFAULT FALSE,
    raw_stdout TEXT,
    raw_stderr TEXT,
    exit_code INTEGER,
    execution_time NUMERIC(18,3),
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
-- Which metric is due reads the newest row of each (target, metric) (latest_result_times). Without this
-- index PostgreSQL walks ix_metric_results_collected_at backwards for it: instant while every pair
-- has a recent row, a scan of the whole table (~15 million rows) for a pair that has none - a new
-- metric. INSTANCE_CLOCK, 2026-12-05, held all four metrics passes for 13 minutes on it.
CREATE INDEX IF NOT EXISTS ix_metric_results_target_metric_time
    ON metric_results(target_id, metric_code, collected_at);
CREATE INDEX IF NOT EXISTS ix_metric_results_status ON metric_results(status);
CREATE INDEX IF NOT EXISTS ix_metric_results_importance ON metric_results(importance);

CREATE TABLE IF NOT EXISTS metric_results_archive
(
    result_id INTEGER PRIMARY KEY,
    run_id INTEGER,
    target_id VARCHAR(4000),
    server_id VARCHAR(4000),
    ip VARCHAR(4000),
    db_type VARCHAR(4000),
    db_name VARCHAR(4000),
    metric_code VARCHAR(4000),
    metric_item VARCHAR(4000),
    metric_value VARCHAR(4000),
    metric_unit VARCHAR(4000),
    status VARCHAR(4000),
    importance INTEGER,
    message TEXT,
    collected_at TIMESTAMPTZ,
    daily_report_created BOOLEAN,
    raw_stdout TEXT,
    raw_stderr TEXT,
    exit_code INTEGER,
    execution_time NUMERIC(18,3),
    collector_type VARCHAR(4000),
    category VARCHAR(4000),
    error_type VARCHAR(4000),
    normalized_error_signature VARCHAR(4000),
    archived_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS ix_metric_results_archive_collected_at ON metric_results_archive(collected_at);
-- 2.88.13: the archive is read by server and metric now - an incident months back is traced in it
-- (Claude bench round 2: one such SELECT took 44 s on 50 M rows with only the collected_at index).
-- On a big archive build it first without stopping writes: `dbabrain db archive-index --apply`.
CREATE INDEX IF NOT EXISTS ix_metric_results_archive_server_metric_time
    ON metric_results_archive(server_id, metric_code, collected_at);
CREATE TABLE IF NOT EXISTS target_health
(
    target_health_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    target_id VARCHAR(4000),
    server_id VARCHAR(4000),
    ip VARCHAR(4000),
    db_type VARCHAR(4000),
    db_name VARCHAR(4000),
    status VARCHAR(4000) NOT NULL,
    score INTEGER NOT NULL DEFAULT 0,
    error_count INTEGER NOT NULL DEFAULT 0,
    warning_count INTEGER NOT NULL DEFAULT 0,
    critical_count INTEGER NOT NULL DEFAULT 0,
    no_data_count INTEGER NOT NULL DEFAULT 0,
    ok_count INTEGER NOT NULL DEFAULT 0,
    message TEXT,
    collected_at TIMESTAMPTZ NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_target_health_run_target ON target_health(run_id, target_id);
CREATE INDEX IF NOT EXISTS ix_target_health_status ON target_health(status);
CREATE INDEX IF NOT EXISTS ix_target_health_collected_at ON target_health(collected_at);
"""


def _target_health_status(rows: list[sqlite3.Row]) -> str:
    statuses = {str(row["status"] or "").upper() for row in rows}
    if "ERROR" in statuses:
        return "ERROR"
    if "CRITICAL" in statuses:
        return "CRITICAL"
    if "WARNING" in statuses or "WARN" in statuses or "UNKNOWN" in statuses:
        return "WARNING"
    if "NO_DATA" in statuses:
        return "NO_DATA"
    return "OK"


def _status_counts(rows: list[sqlite3.Row]) -> dict[str, int]:
    counts = {"ERROR": 0, "WARNING": 0, "CRITICAL": 0, "NO_DATA": 0, "OK": 0}
    for row in rows:
        status = str(row["status"] or "").upper()
        if status == "LOGGING":
            status = "OK"
        if status in {"WARN", "UNKNOWN"}:
            status = "WARNING"
        if status in counts:
            counts[status] += 1
    return counts
