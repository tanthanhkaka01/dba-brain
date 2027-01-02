from __future__ import annotations
from dbabrain.db.store import ensure_sqlite_column  # noqa: F401 - one definition, see that module

import itertools
import json
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from dbabrain.lib import alert_history, event_policy, health_model, login_refusal, metric_status
from dbabrain.lib.coerce import as_text
from dbabrain.lib.config import StoreConfig
from dbabrain.db import backend as backend_mod
from dbabrain.db import history_move, store_keys
from dbabrain.db.backend import StoreTarget, dict_rows
from dbabrain.db.batch_claims import BatchClaims
from dbabrain.db.store import utc_now_text
from dbabrain.db.metric_results import MetricResult


#: Bumped when this store's tables or additive migrations change, so
#: dbabrain.db.backend.remote_schema_is_current can skip the DDL when nothing has.
METRIC_SCHEMA_VERSION = 8
#: Version 5 (2.1.0): metric_results.status held to dbabrain.lib.metric_status.RESULT_STATUSES by a
#: CHECK - see hold_results_to_the_stored_statuses.
#: Version 6 (2.1.0): the metric tables' foreign keys to metric_runs - dbabrain.db.store_keys.
#: Version 7 (2.9): ``target_health_history``, a new table only.
#: Version 8 (2.10): ``refused_logins``, a new table only.
STATUS_CHECK = "ck_metric_results_status"


#: Every server, and every (server, metric) that has a row, each read by one probe of
#: ``ix_metric_results_server_metric_time`` - never by reading the rows behind it.
_SERVERS_CTE = ("servers(server_id) AS (SELECT min(server_id) FROM metric_results "
                "UNION ALL SELECT (SELECT min(m.server_id) FROM metric_results m WHERE m.server_id > servers.server_id) "
                "FROM servers WHERE servers.server_id IS NOT NULL)")
_PAIRS_CTE = (f"{_SERVERS_CTE}, pairs(server_id, metric_code) AS (SELECT s.server_id, "
              "(SELECT min(m.metric_code) FROM metric_results m WHERE m.server_id = s.server_id) "
              "FROM servers s WHERE s.server_id IS NOT NULL AND s.server_id <> '' "
              "UNION ALL SELECT p.server_id, (SELECT min(m.metric_code) FROM metric_results m "
              "WHERE m.server_id = p.server_id AND m.metric_code > p.metric_code) "
              "FROM pairs p WHERE p.metric_code IS NOT NULL)")


def _newest_cte(window: str) -> str:
    """``newest(server_id, metric_code, collected_at)``: the moment of each metric's newest collection in ``window``
    (a condition on ``m.collected_at``) on each server, of ``pairs``."""
    return ("newest(server_id, metric_code, collected_at) AS (SELECT p.server_id, p.metric_code, "
            "(SELECT max(m.collected_at) FROM metric_results m WHERE m.server_id = p.server_id "
            f"AND m.metric_code = p.metric_code AND {window}) FROM pairs p WHERE p.metric_code IS NOT NULL)")


#: How many (server, metric, moment) one statement of :meth:`MetricStore._say_the_newest` asks for: three parameters
#: each, and an OR the planner answers with one probe of the index per term.
_MOMENTS_A_STATEMENT = 200


def _marks(values: Iterable[Any]) -> str:
    return ", ".join("?" for _ in values)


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

    def batch_claims(self) -> BatchClaims:
        """The claims of one metric pass, seen by the passes of every node on this store."""
        return BatchClaims(self.target)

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
            # ix_metric_results_daily_report_created is retired (index_check.RETIRED).
            conn.execute(history_view_sql(sqlite=self.target.is_sqlite))
            # 2.0.0: every table has its primary key - a SQLite store's archives held to it here (2.3: read, never rebuilt).
            if self.target.is_sqlite:
                from dbabrain.db.archive_keys import require_keyed_sqlite_archives

                require_keyed_sqlite_archives(conn)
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
                             as_of: str | None = None, units: Iterable[str] = ()) -> list[dict]:
        """Rows behind the inventory health overlay: selected metric codes over a day window; ``units`` narrows them to those
        of these ``metric_unit``s - a comparison of two reads stores a row each hour to say that nothing changed.

        ``as_of`` closes the window at a past moment, so a report can be rebuilt for the day it
        describes instead of always ending at "now".
        """
        if not codes:
            return []
        placeholders = ",".join("?" for _ in codes)
        ceiling, wanted = as_of_text(as_of), tuple(units)
        with self.connect() as conn:
            return dict_rows(conn.execute(
                "SELECT ip, server_id, db_name, metric_code, metric_item, metric_value, "
                "metric_unit, status, message, collected_at "
                "FROM metric_results "
                f"WHERE metric_code IN ({placeholders}) AND collected_at >= ? "
                + ("AND collected_at <= ? " if ceiling else "")
                + (f"AND metric_unit IN ({_marks(wanted)}) " if wanted else "")
                + "ORDER BY collected_at ASC",
                (*codes, cutoff_text(days, as_of=as_of), *( (ceiling,) if ceiling else () ), *wanted),
            ))

    def fetch_newest_collections(self, *, codes: list[str], days: int, as_of: str | None = None,
                                 summary_only: Iterable[str] = ()) -> list[dict]:
        """The rows of each metric's newest collection on each server inside the window - what is true now.

        A current-state page read the whole window through :meth:`fetch_health_metrics` and kept the newest collection
        in Python: 4.2 million rows and 6 GB of memory for the few thousand drawn. Here the newest moment of every
        (server, metric) is one probe of ``ix_metric_results_server_metric_time``. Rows with no ``server_id`` are
        answered whole, as before: their reader tells them apart by address.

        ``summary_only``: the metrics of ``codes`` whose own aggregate rows (``metric_unit`` ``summary``) are all the
        caller reads, and the rows with no item, which say that a collection was made. The fleet's overlay counts
        indexes from a handful of them, and 253,000 rows of single indexes crossed with them, every build."""
        if not codes:
            return []
        wanted = ", ".join("(CAST(? AS VARCHAR(255)))" for _ in codes)
        ceiling = as_of_text(as_of)
        window = "m.collected_at >= ?" + (" AND m.collected_at <= ?" if ceiling else "")
        bounds = (cutoff_text(days, as_of=as_of), *((ceiling,) if ceiling else ()))
        columns = ("ip", "server_id", "db_name", "metric_code", "metric_item", "metric_value", "metric_unit", "status",
                   "message", "collected_at")
        summed = sorted(set(summary_only) & set(codes))
        only = (f"WHERE (r.metric_code NOT IN ({_marks(summed)}) OR r.metric_item IS NULL "
                "OR lower(COALESCE(r.metric_unit, '')) = 'summary') " if summed else "")
        with self.connect() as conn:
            return dict_rows(conn.execute(
                f"WITH RECURSIVE wanted(metric_code) AS (VALUES {wanted}), {_SERVERS_CTE}, "
                "pairs(server_id, metric_code) AS (SELECT s.server_id, w.metric_code FROM servers s CROSS JOIN wanted w "
                f"WHERE s.server_id IS NOT NULL AND s.server_id <> ''), {_newest_cte(window)} "
                f"SELECT {', '.join('r.' + column for column in columns)} FROM newest n JOIN metric_results r "
                f"ON r.server_id = n.server_id AND r.metric_code = n.metric_code AND r.collected_at = n.collected_at {only}"
                f"UNION ALL SELECT {', '.join(columns)} FROM metric_results m "
                f"WHERE (server_id IS NULL OR server_id = '') AND metric_code IN ({','.join('?' for _ in codes)}) "
                f"AND {window} ORDER BY collected_at ASC",
                (*codes, *bounds, *summed, *codes, *bounds)))

    def fetch_newest_readings(self, *, codes: list[str], days: int, count_items: bool = False) -> list[dict]:
        """Which collection of each metric is the newest on each server inside the window, and how much it holds:
        ``server_id``, ``metric_code``, ``collected_at`` and ``held`` - its rows, or with ``count_items`` its items.

        For a caller that needs to know whether a reading is the one it already has, or how large it is, without
        a quarter of a million rows of it. The rows are counted too, not only dated: a collection is written over some
        seconds, and one read in the middle of them is not the same reading as the whole."""
        if not codes:
            return []
        wanted = ", ".join("(CAST(? AS VARCHAR(255)))" for _ in codes)
        # The items sorted as bytes: by the database's own language it takes three times as long to tell them apart.
        held = ("count(*)" if not count_items else "count(DISTINCT r.metric_item)" if self.target.is_sqlite
                else 'count(DISTINCT r.metric_item COLLATE "C")')
        with self.connect() as conn:
            return dict_rows(conn.execute(
                f"WITH RECURSIVE wanted(metric_code) AS (VALUES {wanted}), {_SERVERS_CTE}, "
                "pairs(server_id, metric_code) AS (SELECT s.server_id, w.metric_code FROM servers s CROSS JOIN wanted w "
                f"WHERE s.server_id IS NOT NULL AND s.server_id <> ''), {_newest_cte('m.collected_at >= ?')} "
                # The row's own moment, the same one: grouped by the one asked for, it is looked up again for each row.
                f"SELECT r.server_id, r.metric_code, r.collected_at, {held} AS held FROM newest n JOIN metric_results r "
                "ON r.server_id = n.server_id AND r.metric_code = n.metric_code AND r.collected_at = n.collected_at "
                "GROUP BY r.server_id, r.metric_code, r.collected_at ORDER BY r.server_id, r.metric_code",
                (*codes, cutoff_text(days))))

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
            return dict_rows(conn.execute(
                "SELECT server_id, target_id, metric_code, status, collected_at, execution_time "
                "FROM metric_results "
                f"WHERE metric_code IN ({placeholders}) AND collected_at >= ? "
                + ("AND collected_at <= ? " if ceiling else "")
                + "ORDER BY collected_at ASC",
                (*codes, cutoff_text(days, as_of=as_of), *((ceiling,) if ceiling else ())),
            ))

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

    def fetch_first_reads(self, *, codes: list[str], saying: str, seconds: float, as_of: str | None = None) -> dict[str, dict[str, dict]]:
        """``{server_id: {metric_code: row}}``: of each metric the oldest collection's own row (``metric_unit`` ``summary``) that says
        ``saying`` and is not older than ``seconds`` - since when a list made of many collections is whole."""
        if not codes:
            return {}
        ceiling, marks = as_of_text(as_of), _marks(codes)
        said = f"metric_code IN ({marks}) AND metric_unit = 'summary' AND message LIKE ? AND collected_at >= ?" + (
            " AND collected_at <= ?" if ceiling else "")
        bounds = (*codes, f"%{saying}%", cutoff_text(seconds / 86400, as_of=as_of), *((ceiling,) if ceiling else ()))
        with self.connect() as conn:
            rows = dict_rows(conn.execute(
                "SELECT r.server_id, r.metric_code, r.collected_at, r.message FROM metric_results r JOIN "
                f"(SELECT server_id, metric_code, MIN(collected_at) AS first_at FROM metric_results WHERE {said} GROUP BY server_id, metric_code) f "
                "ON r.server_id = f.server_id AND r.metric_code = f.metric_code AND r.collected_at = f.first_at "
                "WHERE r.metric_unit = 'summary' AND r.message LIKE ?", (*bounds, f"%{saying}%")))
        found: dict[str, dict[str, dict]] = {}
        for row in rows:
            found.setdefault(str(row["server_id"]), {})[str(row["metric_code"])] = row
        return found

    def fetch_current_problems(self, *, days: int, judged_codes: list[str], as_of: str | None = None) -> dict[str, list[dict]]:
        """Every not-OK row of each metric's newest collection, per server - and never of an older one: the collection
        that cleared a finding may name no item at all (*SQL returned no rows*), so the newest row per item kept a lock
        that was gone CRITICAL for the whole window.

        This is the fleet page's half of "one classifier, two pages". The fleet page used to
        re-derive its own findings from a hand-picked set of signals and then bury the rest in a
        single informational paragraph, so 42 current blocked sessions had no critical card and a
        95 ms latency finding existed only on the server page.

        ``judged_codes`` - the metrics the page grades by value (``page_rules.graded_codes``) - are pulled in whatever
        their status says, because their SQL returns OK on every branch. Everything else is filtered in SQL: not-OK rows are a small fraction of a snapshot,
        and a metric like MAINTENANCE_INDEX_USAGE emits ~29k rows per collection that must never
        be pulled into a report process. Every one of them: the fleet's status is counted from this list, and
        a limit on it would leave the servers at its end green.
        """
        cutoff, ceiling = cutoff_text(days, as_of=as_of), as_of_text(as_of)
        judged = (f" OR r.metric_code IN ({', '.join('?' for _ in judged_codes)})" if judged_codes else "")
        with self.connect() as conn:
            rows = conn.execute(
                f"WITH RECURSIVE {_PAIRS_CTE}, "
                + _newest_cte("m.collected_at >= ?" + (" AND m.collected_at <= ?" if ceiling else "")) +
                " SELECT r.server_id, r.metric_code, r.metric_item, r.metric_value, r.metric_unit, r.status, "
                "       r.message, r.error_type, r.collected_at "
                "FROM newest n JOIN metric_results r ON r.server_id = n.server_id "
                "AND r.metric_code = n.metric_code AND r.collected_at = n.collected_at "
                f"WHERE (upper(COALESCE(r.status, '')) NOT IN ('OK', 'LOGGING'){judged}) "
                "ORDER BY r.server_id, r.metric_code, r.metric_item",
                (cutoff, *((ceiling,) if ceiling else ()), *judged_codes),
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
        # Two probes of ix_metric_results_server_metric_time_status for each metric of each server: the newest
        # attempt, and the newest one that succeeded. Aggregated over the window they were a scan of the whole
        # table - 39.5 s for 10.8 million rows, twice a build of the pages. The newest row's own status and
        # message are fetched beside them: "this metric last succeeded 37 hours ago" is only half an answer
        # without "and what it says now is Login failed for user 'dbabrain'".
        success = ("upper(COALESCE(m.status, '')) <> 'ERROR' "
                   f"AND upper(COALESCE(m.error_type, '')) NOT IN ({failures})")
        window = "m.collected_at >= ?" + (" AND m.collected_at <= ?" if ceiling else "")
        bounds = (cutoff, *((ceiling,) if ceiling else ()))
        with self.connect() as conn:
            rows = conn.execute(
                f"WITH RECURSIVE {_PAIRS_CTE}, {_newest_cte(window)}, "
                "attempts AS (SELECT n.server_id, n.metric_code, n.collected_at AS last_attempt, "
                "(SELECT m.collected_at FROM metric_results m WHERE m.server_id = n.server_id "
                f"AND m.metric_code = n.metric_code AND {window} AND {success} "
                "ORDER BY m.collected_at DESC LIMIT 1) AS last_success "
                "FROM newest n WHERE n.collected_at IS NOT NULL) "
                "SELECT server_id, metric_code, db_type, collector_type, status, message, last_attempt, last_success "
                "FROM ("
                "  SELECT r.server_id, r.metric_code, r.db_type, r.collector_type, r.status, r.message,"
                "         a.last_attempt, a.last_success,"
                "         ROW_NUMBER() OVER (PARTITION BY r.server_id, r.metric_code"
                "                            ORDER BY r.result_id DESC) AS recency"
                "  FROM attempts a JOIN metric_results r ON r.server_id = a.server_id"
                "   AND r.metric_code = a.metric_code AND r.collected_at = a.last_attempt"
                ") latest "
                "WHERE recency = 1",
                (*bounds, *bounds),
            ).fetchall()
        by_server: dict[str, list[dict]] = {}
        for row in rows:
            by_server.setdefault(str(row["server_id"]), []).append(dict(row))
        return by_server

    def fetch_fleet_series(self, *, days: int, summary_only_codes: Iterable[str], message_codes: Iterable[str],
                           as_of: str | None = None) -> dict[str, list[dict]]:
        """Every server's metric history over the window, read once: ``{server_id: [series]}``.

        One series is one ``(metric_code, metric_item)``: ``samples``, JSON text of ``[epoch, value, status]`` for
        each row, oldest first; ``last_at``, the moment of its newest row; and, where that is the metric's newest
        collection, its ``metric_unit``, ``message`` and ``error_type`` - what a page prints is what is said now. The rows of
        ``message_codes``, whose message carries the figures, are ``[epoch, value, status, message]``. Of
        ``summary_only_codes`` only the rows with ``metric_unit = 'summary'`` are read, and those that say something is wrong:
        an index list's 29,000 rows have no line to draw, and a warning among them is a finding like any other.

        Read server by server, 78 statements visited the same blocks again and again - every server's rows lie
        mixed in the same seven days of the table - and every row crossed on its own, message and all: about nine
        minutes of a build. One pass, grouped by the store, is about a minute.

        The messages are statements of their own on purpose. Named in the grouped one, each row's message is
        carried through the store's sort of nine million rows whatever a CASE keeps of it: it had not answered after
        100 s, where the figures alone took 53.

        NULL-item rows are relabelled rather than dropped. The old ``metric_item IS NOT NULL`` filter discarded
        exactly the rows that say a metric is currently failing or currently empty, so the page kept charting the
        last values the metric produced *before* it broke and presented them as the present. **All** of them come
        through, including the OK "SQL returned no rows" ones: they are what makes a metric's newest moment
        correct, and :func:`server_series.load_server_series` drops them once it has used them.
        """
        ceiling = as_of_text(as_of)
        window = "r.collected_at >= ?" + (" AND r.collected_at <= ?" if ceiling else "")
        bounds = (cutoff_text(days, as_of=as_of), *((ceiling,) if ceiling else ()))
        summary_only, with_message = sorted(set(summary_only_codes)), sorted(set(message_codes))
        wrong = sorted(health_model.CRITICAL_STATUSES | health_model.WARNING_STATUSES)
        summary = (f" AND (r.metric_code NOT IN ({_marks(summary_only)}) "
                   f"OR lower(COALESCE(r.metric_unit, '')) = 'summary' OR r.status IN ({_marks(wrong)}))" if summary_only else "")
        summary_values = (*summary_only, *wrong) if summary_only else ()
        fleet: dict[str, list[dict]] = {}
        with self.connect() as conn:
            for series in self._grouped_series(
                    conn, f"{window}{summary}" + (f" AND r.metric_code NOT IN ({_marks(with_message)})"
                                                  if with_message else ""),
                    (*bounds, *summary_values, *with_message), message=False):
                fleet.setdefault(series.pop("server_id"), []).append(series)
            if with_message:
                for series in self._grouped_series(
                        conn, f"{window}{summary} AND r.metric_code IN ({_marks(with_message)})",
                        (*bounds, *summary_values, *with_message), message=True):
                    fleet.setdefault(series.pop("server_id"), []).append(series)
            if summary_only:
                self._end_what_was_read_since(conn, fleet, set(summary_only), window, bounds)
            self._say_the_newest(conn, fleet, summary, summary_values)
        return fleet

    @staticmethod
    def _end_what_was_read_since(conn: Any, fleet: dict[str, list[dict]], lists: set[str], window: str, bounds: tuple) -> None:
        """Give a list's alert its end: the metric's newest collection, as an OK row without an item, where that is later than every
        row read of it.

        Of a list only the aggregate and the alerts are read, and some lists have no aggregate: a sign-in that failed once was
        then the newest thing known of the metric, and 66 pages told it as standing a day after the metric answered again. A list
        whose newest read row is its aggregate is described by that one."""
        wrong = health_model.CRITICAL_STATUSES | health_model.WARNING_STATUSES
        newest = {(row["server_id"], row["metric_code"]): str(row["collected_at"]) for row in conn.execute(
            f"WITH RECURSIVE {_PAIRS_CTE}, {_newest_cte(window.replace('r.', 'm.'))} "
            "SELECT server_id, metric_code, collected_at FROM newest WHERE collected_at IS NOT NULL", bounds).fetchall()}
        for server_id, held in fleet.items():
            last: dict[str, str] = {}
            for series in held:
                if series["metric_code"] in lists:
                    last[series["metric_code"]] = max(last.get(series["metric_code"], ""), str(series["last_at"]))
            for code, seen in last.items():
                at = newest.get((server_id, code), "")
                if at <= seen or not all(json.loads(series["samples"])[-1][2] in wrong for series in held
                                         if series["metric_code"] == code and str(series["last_at"]) == seen):
                    continue
                epoch = int(datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp())
                own = next((one for one in held if one["metric_code"] == code and one["metric_item"] == health_model.COLLECTOR_ITEM), None)
                if own is None:
                    own = {"metric_code": code, "metric_item": health_model.COLLECTOR_ITEM, "samples": "[]"}
                    held.append(own)
                own.update(last_at=at, samples=json.dumps([*json.loads(own["samples"]), [epoch, None, "OK"]], ensure_ascii=False))

    def fetch_alert_samples(self, *, seconds: float, judged_codes: Iterable[str], as_of: str | None = None) -> dict[str, list[dict]]:
        """Every server's not-OK rows of the last ``seconds``: ``{server_id: [series]}``, a series as :meth:`fetch_fleet_series`
        gives one, with its ``metric_unit``. What the fleet page says came and went: its other queries read each metric's
        newest collection, which holds an alert that is over no more. ``judged_codes`` are the metrics a page grades by
        value (``page_rules``): their rows are read whatever their status says.

        Two statements, each by an index of its own. Asked in one, and with the status turned to upper case first, three days
        of the estate were 22 s; the statuses named as they are stored, and the judged metrics apart, are 4.
        """
        judged = sorted(set(judged_codes))
        cutoff, ceiling = cutoff_text(seconds / 86400, as_of=as_of), as_of_text(as_of)
        window = "r.collected_at >= ?" + (" AND r.collected_at <= ?" if ceiling else "")
        bounds = (cutoff, *((ceiling,) if ceiling else ()))
        found = sorted(health_model.CRITICAL_STATUSES | health_model.WARNING_STATUSES)
        asked = [(f"{window} AND r.status IN ({_marks(found)})" + (f" AND r.metric_code NOT IN ({_marks(judged)})" if judged else ""),
                  (*bounds, *found, *judged))]
        if judged:
            asked.append((f"{window} AND r.metric_code IN ({_marks(judged)})", (*bounds, *judged)))
        fleet: dict[str, list[dict]] = {}
        with self.connect() as conn:
            for where, parameters in asked:
                for series in self._grouped_series(conn, where, parameters, message=False, unit=True):
                    fleet.setdefault(series.pop("server_id"), []).append(series)
        return fleet

    def fetch_peaks(self, *, seconds: float, codes: Iterable[str], as_of: str | None = None) -> dict[str, list[dict]]:
        """The rows ``codes`` stored OK whose own sample was not: ``{server_id: [{metric_code, metric_item, metric_value,
        metric_unit, collected_at, level}]}``, oldest first.

        ``codes`` are the metrics that alert only on what lasts (``server_series.metric_alerts``): their message says the
        newest sample's own grade (``sample_level``). The messages are looked through in the store -
        a week of them is a few hundred thousand rows, and those that say a level are a few hundred.
        """
        wanted = sorted(set(codes))
        if not wanted:
            return {}
        cutoff, ceiling = cutoff_text(seconds / 86400, as_of=as_of), as_of_text(as_of)
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT r.server_id, r.metric_code, r.metric_item, r.metric_value, r.metric_unit, r.collected_at, r.message "
                f"FROM metric_results r WHERE r.metric_code IN ({_marks(wanted)}) AND r.collected_at >= ?"
                + (" AND r.collected_at <= ?" if ceiling else "") +
                " AND r.server_id <> '' AND r.metric_item IS NOT NULL AND r.status = 'OK' AND (r.message LIKE ? OR r.message LIKE ?) "
                "ORDER BY r.server_id, r.metric_code, r.metric_item, r.collected_at",
                (*wanted, cutoff, *((ceiling,) if ceiling else ()), f"%{alert_history.SAMPLE_LEVEL}=WARNING%",
                 f"%{alert_history.SAMPLE_LEVEL}=CRITICAL%")).fetchall()
        found: dict[str, list[dict]] = {}
        for row in rows:
            level = alert_history.sample_level(row["message"])
            if level:
                found.setdefault(str(row["server_id"]), []).append({
                    **{name: row[name] for name in ("metric_code", "metric_item", "metric_value", "metric_unit", "collected_at")},
                    "level": level})
        return found

    def _grouped_series(self, conn: Any, where: str, parameters: tuple, *, message: bool, unit: bool = False) -> Iterable[dict]:
        """The rows ``where`` keeps, one dict per (server, metric, item), its samples oldest first."""
        epoch = ("CAST(strftime('%s', r.collected_at) AS INTEGER)" if self.target.is_sqlite
                 else "CAST(floor(extract(epoch FROM r.collected_at)) AS BIGINT)")
        fields = [epoch, "r.metric_value", "r.status", *(["r.message"] if message else [])]
        select = (f"SELECT r.server_id, r.metric_code, COALESCE(r.metric_item, '{health_model.COLLECTOR_ITEM}') "
                  "AS metric_item, ")
        source = f" FROM metric_results r WHERE r.server_id <> '' AND {where} "
        if not self.target.is_sqlite:
            for row in conn.execute(
                    f"{select} max(r.collected_at) AS last_at, {'max(r.metric_unit) AS metric_unit, ' if unit else ''}CAST(json_agg(json_build_array({', '.join(fields)}) "
                    f"ORDER BY r.collected_at, r.result_id) AS text) AS samples{source}"
                    "GROUP BY 1, 2, 3 ORDER BY 1, 2, 3", parameters).fetchall():
                yield {name: row[name] for name in ("server_id", "metric_code", "metric_item", "last_at", "samples",
                                                    *(("metric_unit",) if unit else ()))}
            return
        # An aggregate's own ORDER BY is SQLite 3.44's; the rows come ordered and are grouped here.
        rows = conn.execute(f"{select} r.collected_at, r.metric_unit, " + ", ".join(f"{sql} AS f{at}" for at, sql in enumerate(fields))
                            + f"{source}ORDER BY 1, 2, 3, r.collected_at, r.result_id", parameters).fetchall()
        for (server_id, code, item), group in itertools.groupby(
                rows, key=lambda row: (row["server_id"], row["metric_code"], row["metric_item"])):
            held = list(group)
            yield {"server_id": server_id, "metric_code": code, "metric_item": item,
                   "last_at": held[-1]["collected_at"], **({"metric_unit": held[-1]["metric_unit"]} if unit else {}),
                   "samples": json.dumps([[row[f"f{at}"] for at in range(len(fields))] for row in held],
                                         ensure_ascii=False)}

    @staticmethod
    def _say_the_newest(conn: Any, fleet: dict[str, list[dict]], summary: str, summary_values: tuple) -> None:
        """Put the unit, the message and the error type of each metric's newest collection on its series, by index probes.

        An item that is in the newest collection no more has nothing to say now, but its figures are still listed where it was a
        finding (*Recent incidents*): those get the unit of their own last row, and a restart that is over is so many seconds."""
        newest: dict[tuple[str, str], str] = {}
        said: dict[tuple[str, str, str], dict] = {}
        gone: dict[tuple[str, str, str], dict] = {}
        for server_id, held in fleet.items():
            for series in held:
                series.update(metric_unit=None, message=None, error_type=None)
                pair = (server_id, series["metric_code"])
                newest[pair] = max(newest.get(pair, ""), str(series["last_at"]))
        for server_id, held in fleet.items():
            for series in held:
                if str(series["last_at"]) == newest[server_id, series["metric_code"]]:
                    said[server_id, series["metric_code"], series["metric_item"]] = series
                elif any(f'"{status}"' in series["samples"] for status in health_model.CRITICAL_STATUSES | health_model.WARNING_STATUSES):
                    gone[server_id, series["metric_code"], series["metric_item"]] = series
        moments = sorted({(server_id, code, str(series["last_at"])) for (server_id, code, _item), series in gone.items()})
        for start in range(0, len(moments), _MOMENTS_A_STATEMENT):
            part = moments[start:start + _MOMENTS_A_STATEMENT]
            same = " OR ".join("(r.server_id = ? AND r.metric_code = ? AND r.collected_at = ?)" for _ in part)
            for row in conn.execute(
                    f"SELECT r.server_id, r.metric_code, COALESCE(r.metric_item, '{health_model.COLLECTOR_ITEM}') AS metric_item, "
                    f"r.metric_unit FROM metric_results r WHERE {same}", tuple(value for moment in part for value in moment)).fetchall():
                series = gone.get((row["server_id"], row["metric_code"], row["metric_item"]))
                if series is not None:
                    series["metric_unit"] = row["metric_unit"]
        moments = [(server_id, code, at) for (server_id, code), at in newest.items()]
        for start in range(0, len(moments), _MOMENTS_A_STATEMENT):
            part = moments[start:start + _MOMENTS_A_STATEMENT]
            same = " OR ".join("(r.server_id = ? AND r.metric_code = ? AND r.collected_at = ?)" for _ in part)
            for row in conn.execute(
                    f"SELECT r.server_id, r.metric_code, COALESCE(r.metric_item, '{health_model.COLLECTOR_ITEM}') "
                    f"AS metric_item, r.metric_unit, r.message, r.error_type FROM metric_results r WHERE ({same}){summary} "
                    "ORDER BY r.result_id", (*(value for moment in part for value in moment), *summary_values)).fetchall():
                series = said.get((row["server_id"], row["metric_code"], row["metric_item"]))
                if series is not None:
                    series.update(metric_unit=row["metric_unit"], message=row["message"], error_type=row["error_type"])

    def archive_old_results(self, *, after_seconds: int, batch_size: int = 20000, max_batches: int | None = 1) -> int:
        """Move ``metric_results`` rows older than ``after_seconds`` into ``metric_results_archive`` (kept, not deleted).
        Returns how many moved.

        ``after_seconds`` has no default: it is the node's ``metric_results_archive_after_seconds``
        (data/store_config.json). 0 or less moves nothing. One batch a call: every pass that collects makes one, before
        it collects, and what aged since the last is a few hundred rows - but a node that states a shorter age has months
        to move, and in one transaction that is tens of millions of rows under the table every pass writes to.
        """
        self.initialize()
        if int(after_seconds) <= 0:
            return 0
        cutoff = history_move.cutoff_before(after_seconds)
        return history_move.move_in_batches(
            self.connect, lambda conn, limit: [int(row["result_id"]) for row in conn.execute(
                "SELECT result_id FROM metric_results WHERE collected_at < ? ORDER BY collected_at LIMIT ?", (cutoff, limit))],
            batch_size=batch_size, max_batches=max_batches, table="metric_results", key="result_id",
            columns=_ARCHIVE_COLUMNS)

    def archive_old_target_health(self, *, after_seconds: int, batch_size: int = 5000, max_batches: int | None = None) -> int:
        """Move ``target_health`` rows older than ``after_seconds`` into ``target_health_history``. Returns how many moved.

        ``after_seconds`` has no default: it is the node's ``target_health_archive_after_seconds``, read by the daemon. Only
        the row of the run being written is ever read back here, so any aged row may move.
        """
        self.initialize()
        if int(after_seconds) <= 0:
            return 0
        cutoff = history_move.cutoff_before(after_seconds)
        return history_move.move_in_batches(
            self.connect, lambda conn, limit: [int(row["target_health_id"]) for row in conn.execute(
                "SELECT target_health_id FROM target_health WHERE collected_at < ? ORDER BY collected_at LIMIT ?", (cutoff, limit))],
            batch_size=batch_size, max_batches=max_batches, table="target_health", key="target_health_id",
            columns=_TARGET_HEALTH_COLUMNS)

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

    # ------------------------------------------------------------------ #
    # Logins a server refused (metrics.refused_logins)
    # ------------------------------------------------------------------ #
    def open_refused_logins(self) -> list[dict[str, Any]]:
        """The refusals nothing has ended yet: the one read a pass makes of them, of a table that is mostly empty."""
        self.initialize()
        with self.connect() as conn:
            return dict_rows(conn.execute(
                "SELECT refused_login_id, server_id, login_name, password_salt, password_mark, sign_ins, last_refused_at, answer "
                "FROM refused_logins WHERE ended_at IS NULL ORDER BY refused_login_id"))

    def note_refused_login(self, *, server_id: str, db_type: str, login_name: str, password: str, sign_ins: int, answer: str) -> None:
        """Add ``sign_ins`` to the open refusal of this server and login, or open one. Another password than the one it was
        opened with is another refusal: the earlier one is ended."""
        self.initialize()
        now = utc_now_text()
        with self.connect() as conn:
            row = conn.execute("SELECT refused_login_id, password_salt, password_mark FROM refused_logins "
                               "WHERE server_id = ? AND login_name = ? AND ended_at IS NULL", (server_id, login_name)).fetchone()
            if row is not None and login_refusal.password_check(password, salt=row["password_salt"], mark=row["password_mark"]):
                conn.execute("UPDATE refused_logins SET sign_ins = sign_ins + ?, last_refused_at = ?, answer = ? WHERE refused_login_id = ?",
                             (int(sign_ins), now, answer, int(row["refused_login_id"])))
                return
            if row is not None:
                conn.execute("UPDATE refused_logins SET ended_at = ?, ended_because = ? WHERE refused_login_id = ?",
                             (now, "another password was refused", int(row["refused_login_id"])))
            salt = secrets.token_hex(16)
            # Two processes may refuse the same login at once: the second row is the first's, and its sign-ins are counted at the next pass.
            conn.execute("INSERT INTO refused_logins (server_id, db_type, login_name, password_salt, password_mark, sign_ins, first_refused_at, "
                         "last_refused_at, answer) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                         (server_id, db_type, login_name, salt, login_refusal.password_mark(password, salt), int(sign_ins), now, now, answer))

    def end_refused_login(self, refused_login_id: int, *, because: str) -> None:
        """Nothing holds this login back any more. The row stays, as the record of it."""
        with self.connect() as conn:
            conn.execute("UPDATE refused_logins SET ended_at = ?, ended_because = ? WHERE refused_login_id = ? AND ended_at IS NULL",
                         (utc_now_text(), str(because), int(refused_login_id)))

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

    def fetch_catalog_reads(self, *, server_id: str, levels: list[str] | None, statuses: list[str], reads: int,
                            newer_than: str) -> list[dict[str, Any]]:
        """The backups of one server the estate still holds - what a ``store_reads`` with ``source:
        backup_catalog`` hands a collector (2.2.0; ``db.backup_catalog.held_backup_reads``). The
        catalog lives in this store; a store where it was never created answers no backup."""
        from dbabrain.db.backup_catalog import held_backup_reads

        with self.connect() as conn:
            if not backend_mod.table_exists(conn, "backup_runs"):
                return []
            return held_backup_reads(conn, server_id=server_id, levels=levels, statuses=statuses,
                                     reads=reads, newer_than=newer_than)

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
        by_day: bool = False,
    ) -> list[dict[str, Any]]:
        """The rows of the newest ``reads`` reads of one metric - what a ``store_reads`` declaration hands a
        collector (2.1.0). With ``by_day`` a day (UTC) gives its newest read alone, and ``reads`` counts days (2.11).

        One generic read, no metric named in it: by ``target_id`` (``same``) or by ``server_id``
        (``same_server``), so ``ix_metric_results_target_metric_time`` or
        ``ix_metric_results_server_metric_time`` answers it. A read is one ``collected_at``; only rows of
        ``statuses`` and of ``items`` (``None``: every item) count, collected at ``newer_than`` or later and
        before ``before`` when given. A failed read is never a read, whatever ``statuses`` say: its one row names no
        item, and it carries the ``error_type`` of its failure or, stored before 2.11 at LOGGING, names no value
        either. The live table only: what a collector compares is recent, and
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
        conditions.append("(metric_item IS NOT NULL OR (COALESCE(error_type, '') = '' AND (upper(COALESCE(status, '')) = 'OK' "
                          "OR (upper(COALESCE(status, '')) = 'LOGGING' AND metric_value IS NOT NULL))))")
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
                {"" if by_day else "LIMIT ?"};
                """,
                (*params, *(() if by_day else (int(reads),))),
            ).fetchall()]
            if by_day:
                newest: dict[str, Any] = {}
                for moment in moments:
                    newest.setdefault(as_text(moment)[:10], moment)
                moments = list(newest.values())[:int(reads)]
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

    def reported_events(self, *, target_id: str, metric_code: str) -> list[sqlite3.Row]:
        """The events an earlier report already told for this target and metric: ``metric_item`` and a ``message`` of each.

        An event row names something that happened once - a restart, keyed by when it came back up - and
        its collector reads it again on every pass while it stays in its look-back window, each read stored
        like any read. Telling it once is the report side's: a level report marks the rows it told
        (``daily_report_created``), and an event that a marked row already tells was told. Rows moved
        to ``metric_results_archive`` are older than any look-back the event collectors state, so this table
        alone is asked.
        """
        self.initialize()
        with self.connect() as conn:
            return list(conn.execute(
                """
                SELECT metric_item, MAX(message) AS message
                FROM metric_results
                WHERE target_id = ? AND metric_code = ? AND metric_unit = 'event'
                  AND daily_report_created = TRUE
                GROUP BY metric_item;
                """,
                (target_id, metric_code),
            ).fetchall())

    def cleared_between(self, *, target_id: str, metric_code: str, metric_item: str, after: str, before: str) -> bool:
        """Was there a collection of this metric between the two moments that read it and did not find ``metric_item`` in a
        state other than OK? One that failed says nothing of the item, so it clears nothing."""
        self.initialize()
        with self.connect() as conn:
            return conn.execute(
                """
                SELECT collected_at
                FROM metric_results
                WHERE target_id = ? AND metric_code = ? AND collected_at > ? AND collected_at < ?
                GROUP BY collected_at
                HAVING SUM(CASE WHEN COALESCE(metric_item, '') = ? AND upper(COALESCE(status, '')) NOT IN ('OK', 'LOGGING')
                                THEN 1 ELSE 0 END) = 0
                   AND SUM(CASE WHEN COALESCE(error_type, '') = '' THEN 1 ELSE 0 END) > 0
                LIMIT 1;
                """,
                (target_id, metric_code, after, before, metric_item),
            ).fetchone() is not None

    def restart_event_rows(self, *, since: str, server_id: str | None = None) -> list[sqlite3.Row]:
        """The restart events (``HOST_RESTART`` / ``INSTANCE_RESTART``, unit ``event``) stored since
        ``since``, of one server or all - what a restart message counts as "told before" and what the
        pages' red block lists."""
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
        its message names as part of it."""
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

    def mount_readings(self, *, server_ids: list[str], since: str) -> list[sqlite3.Row]:
        """Every ``OS_DISK_USAGE`` reading of a mount (an item that is a path) of the given hosts since ``since``,
        oldest first: ``server_id``, ``metric_item``, ``message``, ``collected_at``. The backup and restore pages
        read their repositories' size and the filesystem's growth from it (2.1) - only the repository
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


def cutoff_text(days: float, *, as_of: str | None = None) -> str:
    """UTC timestamp ``days`` before now (or before ``as_of``), in the store's text format.

    The store keeps timestamps as ISO-8601 UTC text, so a window can be expressed as a plain string
    comparison that means the same thing on both backends - no ``strftime`` modifier, no
    ``interval`` arithmetic, and nothing for the dialect translator to get wrong.
    """
    end = _parse_as_of(as_of) or datetime.now(timezone.utc)
    return (end - timedelta(days=float(days))).strftime("%Y-%m-%dT%H:%M:%SZ")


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


#: The columns of target_health, which target_health_history has with archived_at.
_TARGET_HEALTH_COLUMNS = (
    "target_health_id, run_id, target_id, server_id, ip, db_type, db_name, status, score, error_count, warning_count, "
    "critical_count, no_data_count, ok_count, message, collected_at"
)

# Columns shared by metric_results and metric_results_archive (archive adds archived_at).
_ARCHIVE_COLUMNS = (
    "result_id, run_id, target_id, server_id, ip, db_type, db_name, metric_code, "
    "metric_item, metric_value, metric_unit, status, importance, message, collected_at, "
    "daily_report_created, raw_stdout, raw_stderr, exit_code, execution_time, "
    "collector_type, category, error_type, normalized_error_signature"
)

#: Every metric sample the store holds, live or archived, as one relation. Rows older than the archive
#: window move to metric_results_archive, so a question about a day months back had to UNION the two tables
#: by hand - every agent asked such a question did. ``archived_at`` is NULL for a live row.
HISTORY_VIEW = "metric_results_all"

#: The archive's index for that read; ``db archive-index`` builds it on an older store.
ARCHIVE_HISTORY_INDEX = "ix_metric_results_archive_server_metric_time"
ARCHIVE_HISTORY_INDEX_COLUMNS = "server_id, metric_code, collected_at"


#: The non-stored statuses the live table held when the CHECK came (4072 WARN), and what each is
#: stored as. UNKNOWN is history from before 2026-07-28 that the readers always took for a warning;
#: NULL never occurred and would be a collection with nothing to say.
LEGACY_STATUS_AS = {"WARN": "WARNING", "UNKNOWN": "WARNING", None: "NO_DATA"}


def status_rewrites(conn: Any) -> list[dict[str, Any]]:
    """Every ``metric_results.status`` outside :data:`metric_status.RESULT_STATUSES`, the word it would be stored
    as, and how many rows hold it - read only, through ``ix_metric_results_status`` one value at a time (a loose
    index scan and one count per old word: a handful of index probes, never the 19 GB table). ``from`` is ``None``
    for rows with no status. The answer of ``db.cli metric-statuses`` and the start's reason to refuse."""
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
    rewrites: list[dict[str, Any]] = []
    for status in statuses:
        if metric_status.is_stored(status):
            continue
        stored = LEGACY_STATUS_AS.get(status)
        if stored is None:
            normalized = metric_status.normalize(status)
            stored = normalized if metric_status.is_stored(normalized) else "ERROR"
        where, params = ("status IS NULL", ()) if status is None else ("status = ?", (status,))
        rows = conn.execute(f"SELECT COUNT(*) AS n FROM metric_results WHERE {where}", params).fetchone()
        rewrites.append({"from": status, "to": stored, "rows": int((rows or {"n": 0})["n"] or 0)})
    return rewrites


def rewrite_statuses(conn: Any, rewrites: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rewrite each old status word as :func:`status_rewrites` planned it - one UPDATE per word, through the
    index - and answer how many rows each changed. The operator's ``db.cli metric-statuses --apply``; nothing at
    start runs it (2.3). The caller commits."""
    done = []
    for rewrite in rewrites:
        if rewrite["from"] is None:
            cursor = conn.execute("UPDATE metric_results SET status = ? WHERE status IS NULL", (rewrite["to"],))
        else:
            cursor = conn.execute("UPDATE metric_results SET status = ? WHERE status = ?",
                                  (rewrite["to"], rewrite["from"]))
        done.append({**rewrite, "changed": int(cursor.rowcount or 0)})
    return done


def hold_results_to_the_stored_statuses(conn: Any) -> bool:
    """Hold a PostgreSQL store's ``metric_results.status`` to one vocabulary by a CHECK.

    ``CREATE TABLE IF NOT EXISTS`` leaves a table made before version 5 without the CHECK, so it is
    added here - run twice, it changes nothing. In order:

    1. Every status the table holds outside :data:`metric_status.RESULT_STATUSES` (:func:`status_rewrites`).
       Any one stops the start with :class:`StoreTableNotAsBuilt`, naming each word, its rows and the word it
       would be, and the operator's command that rewrites them (``db.cli metric-statuses``, then ``--apply``).
       Until 2.3 the start rewrote them itself (``WARN`` -> ``WARNING``, NULL -> ``NO_DATA``, any other word ->
       ``ERROR``); *the code never changes, drops or deletes by itself*.
       The CHECK cannot come first: one added ``NOT VALID`` is still checked on every UPDATE, and the report
       marks old rows (``daily_report_created``), which a single row left ``WARN`` would then fail.
    2. The CHECK added ``NOT VALID``: from then on every insert and update is held to it, and every old row
       already passes. ``VALIDATE CONSTRAINT`` would read the whole table to prove it again, so it is not run
       here; an operator can, in a quiet hour.

    ``ALTER TABLE`` needs the table's strongest lock for an instant, and the table is written all
    the time: behind a long report read, every insert would queue behind the ALTER. So it waits at
    most five seconds, in a savepoint, and gives up rather than stall collection - answering False,
    and the caller leaves the schema version alone so the next process tries again.

    The archive is left as it is: it has no index on ``status`` to read it by, nothing writes to
    its old rows, and every row it gains from now on comes from the live table, already held.
    """
    present = conn.execute(
        "SELECT 1 AS present FROM pg_constraint WHERE conname = ? AND conrelid = 'metric_results'::regclass",
        (STATUS_CHECK,)).fetchone()
    if present:
        return True
    rewrites = status_rewrites(conn)
    if rewrites:
        from dbabrain.db.store_schema import StoreTableNotAsBuilt

        found = "; ".join(f"{rewrite['rows']} row(s) {rewrite['from'] if rewrite['from'] is not None else 'with no status'}"
                          f" -> {rewrite['to']}" for rewrite in rewrites)
        raise StoreTableNotAsBuilt(
            f"store table metric_results holds status words this version does not store: {found}. dbabrain does not "
            "rewrite stored rows at start - read `python -m dbabrain.db.cli metric-statuses`, run it with --apply "
            f"when the operator decides, then start again: the start adds {STATUS_CHECK}")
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
    # archived_at is a timestamptz on PostgreSQL since 2.0.0, and both sides of a UNION are one type.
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
-- metric. A new metric once held all four metrics passes for 13 minutes on it.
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
-- The archive is read by server and metric now - an incident months back is traced in it (one
-- such SELECT took 44 s on 50 M rows with only the collected_at index). On a big archive build
-- it first without stopping writes: `dbabrain db archive-index --apply`.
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

-- target_health older than target_health_archive_after_seconds, moved whole.
CREATE TABLE IF NOT EXISTS target_health_history
(
    target_health_id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL,
    target_id VARCHAR(4000),
    server_id VARCHAR(4000),
    ip VARCHAR(4000),
    db_type VARCHAR(4000),
    db_name VARCHAR(4000),
    status VARCHAR(4000) NOT NULL,
    score INTEGER NOT NULL,
    error_count INTEGER NOT NULL,
    warning_count INTEGER NOT NULL,
    critical_count INTEGER NOT NULL,
    no_data_count INTEGER NOT NULL,
    ok_count INTEGER NOT NULL,
    message TEXT,
    collected_at TIMESTAMPTZ NOT NULL,
    archived_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_target_health_history_collected_at ON target_health_history(collected_at);

-- A login a server refused (2.10, metrics.refused_logins). One open row a server and login; it is ended, never deleted. The
-- password is not in it: a scrypt mark with a salt of its own says whether the stored one is still the refused one.
CREATE TABLE IF NOT EXISTS refused_logins
(
    refused_login_id INTEGER PRIMARY KEY AUTOINCREMENT,
    server_id VARCHAR(4000) NOT NULL,
    db_type VARCHAR(4000) NOT NULL,
    login_name VARCHAR(4000) NOT NULL,
    password_salt VARCHAR(4000) NOT NULL,
    password_mark VARCHAR(4000) NOT NULL,
    sign_ins INTEGER NOT NULL,
    first_refused_at TIMESTAMPTZ NOT NULL,
    last_refused_at TIMESTAMPTZ NOT NULL,
    answer VARCHAR(4000) NOT NULL,
    ended_at TIMESTAMPTZ,
    ended_because VARCHAR(4000)
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_refused_logins_open ON refused_logins(server_id, login_name) WHERE ended_at IS NULL;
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
