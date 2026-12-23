"""``DbaBrainStore``'s methods for the scheduler lease: which node schedules, written where both read (2.7.0.20).

The rules are :mod:`dbabrain.lib.scheduler_lease`; this is the store's half. A mixin, as the other table
families are: ``DbaBrainStore`` composes it, and its methods use the store's own ``connect`` and ``initialize``.

**Every change to the lease row is one conditional statement, committed where it ends.** Two nodes taking at
the same moment are decided by the row itself: the second statement waits for the first and then reads a
holder that is no longer the one its condition named. No statement of this module reads the row, decides in
Python and writes - that would be the read taken before the decision that started a second restore on
2026-09-14. And none holds the row across a second round trip: a node that stops between a statement and its
``COMMIT`` would keep the row locked for as long as its connection lived, and the lease is the one row the
other node must always be able to take. Hence :func:`_each_statement_commits`.

**The store's clock, and only it.** Every moment written or compared here is the store's own
(``strftime(..., 'now')``, which the PostgreSQL backend sends as ``now()``). The one moment computed outside
it is ``expires_at``: the clock is read, the lease's length added in Python, and the sum bound - both backends
take that, and neither takes the other's arithmetic on a moment. The reading is taken *before* the statement
that writes it, so the lease the store keeps is never longer than the one the node counts on.

**A run is started only under the lease.** :func:`lease_names` is what the run tables' INSERT is held to
(``store_job_runs``, ``store_sql_runs``): read in the row's own transaction, so no row is written under a lease
already gone, and read again after the row's commit - the read that closes the window. A lease that still
names the node and number *after* the row is committed was not taken before it, so the node that takes it next
finds the row in every pass it starts; one that moved in between closes the row as not started
(:meth:`SchedulerLeaseMixin.scheduler_run_not_started`). The row is a plain ``INSERT ... VALUES``: an
``INSERT ... SELECT ? ... WHERE EXISTS`` would say it in one statement, and leaves PostgreSQL to guess the type
of every value - a thing this tree could not prove without a PostgreSQL to run it on.
"""

from __future__ import annotations

from typing import Any

from dbabrain.lib import errors
from dbabrain.lib import run_claim
from dbabrain.lib import scheduler_lease as rule
from dbabrain.db.store_base import RunAlreadyClaimed

#: The store's clock, as both backends take it (``backend.SQLITE_UTC_NOW_PATTERN`` -> ``now()``).
STORE_NOW_SQL = "strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"

_LEASE_COLUMNS = ("lease_number, holder_node, holder_host, holder_version, acquired_at, renewed_at, expires_at, "
                  "previous_node, handover_to, handover_asked_at, handover_asked_by, handover_until, updated_at")
_NODE_COLUMNS = ("node_identity, host_name, daemon_pid, daemon_instance, app_version, node_role, state, "
                 "lease_seconds, started_at, seen_at, stopped_at, gone_at, gone_by, gone_reason")


class LeaseNotHeld(RunAlreadyClaimed):
    """A run was not started: the scheduler lease no longer names the node and number it was started under.

    A :class:`RunAlreadyClaimed`, so every caller that already skips a unit another pass holds skips this one
    the same way - the unit belongs to the node that holds the lease now."""


class NodeIdentityShared(errors.Refused):
    """Two daemons report under one node identity: a tool root was copied with its ``runtime/node_identity``,
    or two containers mount one ``runtime/`` folder."""


class NodeHostShared(errors.Refused):
    """Two nodes report under one host name: a run's pid on the one would be looked up on the other."""


def each_statement_commits(conn: Any) -> None:
    """`_each_statement_commits`, for the reader outside this module that keeps a connection."""
    _each_statement_commits(conn)


def _each_statement_commits(conn: Any) -> None:
    """Make the statements of this connection commit where they end, not at the block's end.

    The lease row is locked by whoever is writing it. Sent as *statement, then COMMIT*, a node paused between
    the two keeps the lock until the server notices its connection is dead - hours with default keepalives -
    and the other node cannot take the lease in that time. One statement that commits itself has no such gap.
    """
    raw = getattr(conn, "raw", None)
    if raw is not None:
        raw.autocommit = True      # PostgreSQL (pg8000): no BEGIN is sent, the server commits each statement
    else:
        conn.isolation_level = None  # SQLite: autocommit


def lease_names(conn: Any, token: rule.LeaseToken, *, live: bool, now_sql: str = STORE_NOW_SQL) -> bool:
    """Does the lease name this node and this number, read on ``conn`` in its current transaction?

    ``live`` adds "and has not ended on the store's clock" - what the scheduler itself is held to. A child
    is held to the node and the number only: its daemon renews, and a daemon whose loop stalled past a
    renewal on a single node must not lose its children's claims to a lease nobody else took."""
    row = conn.execute(
        "SELECT lease_number FROM scheduler_lease WHERE one_row = 1 AND holder_node = ? AND lease_number = ?"
        + (f" AND expires_at > {now_sql}" if live else "") + ";", (token.node, int(token.number))).fetchone()
    return row is not None


def _as_dict(row: Any) -> dict[str, Any]:
    return {key: row[key] for key in row.keys()}


def _open_run(table: str, run_id: int, code: str, started_at: Any, row: Any) -> dict[str, Any]:
    """One open run as the lease's readers take it: whose it is, and the process its claim names - what the
    node that owns it needs to say whether that process has ended."""
    metadata = run_claim.row_metadata(row)
    host = run_claim.row_host(row)
    pid, owner_host = run_claim.claim_owner(metadata, host_fallback=host)
    return {"table": table, "run_id": run_id, "code": code, "started_at": started_at,
            "node": run_claim.claim_node(metadata), "host": owner_host or host, "pid": pid,
            "process_started": run_claim.claim_started(metadata),
            "app_command": table == "job_runs" and str(metadata.get("app_command_id") or "") == code,
            # The lease number the run was started under: 0 for a command every node runs, None for a row
            # that says none (a version before the lease, or a run started by hand).
            "lease_number": _lease_number(metadata),
            "status": str(row["status"])}


def _lease_number(metadata: dict[str, Any]) -> int | None:
    try:
        return int(metadata[LEASE_NUMBER_FIELD])
    except (KeyError, TypeError, ValueError):
        return None


class SchedulerLeaseMixin:

    #: The store's clock as SQL. A test moves the store's clock by setting it to a quoted moment; nothing
    #: else sets it.
    scheduler_now_sql: str = STORE_NOW_SQL

    # ------------------------------------------------------------------ #
    # The lease row
    # ------------------------------------------------------------------ #
    def scheduler_lease_read(self) -> dict[str, Any]:
        """The lease row and the store's clock, read together. A store that has no row yet is given one
        that nobody holds - by an INSERT that does nothing when another node wrote it first."""
        self.initialize()
        for _attempt in range(2):
            with self.connect() as conn:
                found = self.scheduler_lease_row(conn)
            if found is not None:
                return found
            with self.connect() as conn:
                _each_statement_commits(conn)
                conn.execute(
                    "INSERT INTO scheduler_lease (one_row, lease_number, holder_node, expires_at, updated_at) "
                    f"VALUES (1, 0, '', ?, {self.scheduler_now_sql}) ON CONFLICT (one_row) DO NOTHING;",
                    (rule.NEVER,))
        raise errors.OperationFailed("the store holds no scheduler_lease row and took none: nothing can be scheduled.")

    def scheduler_lease_row(self, conn: Any) -> dict[str, Any] | None:
        """The lease row and the store's clock as one statement on ``conn``; ``None`` when the store has no
        row yet. For :meth:`scheduler_lease_read`, and for the one reader that keeps its connection
        (``scheduler_commands.LeaseWatch``) - which must have made every statement commit where it ends:
        the store's clock is the transaction's, and inside one left open it stands still."""
        row = conn.execute(
            f"SELECT {_LEASE_COLUMNS}, {self.scheduler_now_sql} AS store_now "
            "FROM scheduler_lease WHERE one_row = 1;").fetchone()
        if row is None:
            return None
        found = _as_dict(row)
        found["lease_number"] = int(found["lease_number"])
        return found

    def scheduler_lease_take(self, *, node: str, host: str, version: str, lease_seconds: int) -> dict[str, Any]:
        """Take the lease, keep it, or be refused it - one conditional UPDATE decides.

        It lands when the lease is this node's already (a renewal, or its own lease taken again after it
        ended), when it has ended on the store's clock, or when it was handed to this node. The number
        goes up only when the holder changes. Answers the row as it stands afterwards with ``held`` and
        ``took_over`` (the holder was another node, or nobody, before this statement)."""
        node = str(node or "").strip()
        if not node:
            raise errors.InvalidRequest("a lease is taken by a node identity; none was given.")
        before = self.scheduler_lease_read()
        expires = rule.expiry(before["store_now"], lease_seconds)
        now = self.scheduler_now_sql
        with self.connect() as conn:
            _each_statement_commits(conn)
            cursor = conn.execute(
                f"""
                UPDATE scheduler_lease
                SET lease_number = lease_number + CASE WHEN holder_node = ? THEN 0 ELSE 1 END,
                    previous_node = CASE WHEN holder_node = ? THEN previous_node ELSE holder_node END,
                    acquired_at = CASE WHEN holder_node = ? THEN acquired_at ELSE {now} END,
                    handover_to = CASE WHEN holder_node = ? THEN handover_to ELSE '' END,
                    handover_asked_at = CASE WHEN holder_node = ? THEN handover_asked_at ELSE NULL END,
                    handover_asked_by = CASE WHEN holder_node = ? THEN handover_asked_by ELSE '' END,
                    handover_until = CASE WHEN holder_node = ? THEN handover_until ELSE NULL END,
                    holder_node = ?,
                    holder_host = ?,
                    holder_version = ?,
                    renewed_at = {now},
                    expires_at = ?,
                    updated_at = {now}
                WHERE one_row = 1
                  AND (holder_node = ?
                       OR expires_at <= {now}
                       OR (handover_to = ? AND handover_until > {now}));
                """,
                (node, node, node, node, node, node, node, node, str(host or ""), str(version or ""), expires,
                 node, node))
            landed = int(cursor.rowcount or 0) > 0
        after = self.scheduler_lease_read()
        held = landed and after["holder_node"] == node
        took_over = held and before["holder_node"] != node
        return {**after, "held": held, "took_over": took_over,
                "held_before_by": before["holder_node"], "held_before_on": before["holder_host"],
                "number_before": before["lease_number"],
                # Taken on an ask, while the node before still held it - not because that node went silent.
                "handed_over": took_over and before["handover_to"] == node
                               and (rule.seconds_between(before["store_now"], before["expires_at"]) or 0) > 0}

    def scheduler_lease_release(self, *, node: str) -> bool:
        """End this node's lease now (a clean stop), so the other node need not wait it out. The holder's
        name stays: started again, this node takes its own lease back under the same number."""
        self.initialize()
        now = self.scheduler_now_sql
        with self.connect() as conn:
            _each_statement_commits(conn)
            cursor = conn.execute(
                f"UPDATE scheduler_lease SET expires_at = {now}, updated_at = {now} "
                f"WHERE one_row = 1 AND holder_node = ? AND expires_at > {now};", (str(node),))
            return int(cursor.rowcount or 0) > 0

    def scheduler_lease_names(self, token: rule.LeaseToken) -> bool:
        """Does the lease name this node and this number right now? The read after a run row's commit."""
        self.initialize()
        with self.connect() as conn:
            return lease_names(conn, token, live=False, now_sql=self.scheduler_now_sql)

    # ------------------------------------------------------------------ #
    # Handing the lease over
    # ------------------------------------------------------------------ #
    def scheduler_handover_ask(self, *, to_node: str, asked_by: str, lease_seconds: int) -> dict[str, Any]:
        """Ask that ``to_node`` take the lease though it has not ended. Nothing stops meanwhile.

        The holder goes on scheduling until the node asked takes the lease - one statement of its own, so
        there is no moment with no scheduler and none with two. The ask stands for one lease: a node that
        has not taken it by then is not reporting, and the holder simply kept the lease. Refused, saying
        why, when the node asked holds the lease already, is not reporting, or another ask stands.
        """
        to_node = str(to_node or "").strip()
        if not to_node:
            raise errors.InvalidRequest("a hand-over names the node that takes the lease; none was given.")
        lease = self.scheduler_lease_read()
        nodes = {item["node_identity"]: item for item in self.scheduler_nodes()}
        target = nodes.get(to_node)
        if lease["holder_node"] == to_node and (rule.seconds_between(lease["store_now"], lease["expires_at"]) or 0) > 0:
            raise errors.Refused(f"node {to_node} holds the scheduler lease already (lease {lease['lease_number']}).")
        if not rule.node_is_live(target, store_now=lease["store_now"], lease_seconds=lease_seconds):
            seen = f"last reported {target['seen_at']}, state {target['state']}" if target else "has never reported"
            raise errors.Refused(
                f"node {to_node} is not reporting to the store ({seen}): it would never take the lease. Start "
                "its daemon and, on a worker, unlock it; `db scheduler-status` shows when it reports.")
        pending = str(lease["handover_to"] or "")
        if pending and pending != to_node and (rule.seconds_between(lease["store_now"], lease["handover_until"]) or 0) > 0:
            raise errors.Refused(
                f"a hand-over to node {pending} was asked by {lease['handover_asked_by'] or 'someone'} at "
                f"{lease['handover_asked_at']} and still stands until {lease['handover_until']}: cancel it first.")
        until = rule.expiry(lease["store_now"], lease_seconds)
        now = self.scheduler_now_sql
        with self.connect() as conn:
            _each_statement_commits(conn)
            cursor = conn.execute(
                f"UPDATE scheduler_lease SET handover_to = ?, handover_asked_at = {now}, handover_asked_by = ?, "
                f"handover_until = ?, updated_at = {now} "
                "WHERE one_row = 1 AND holder_node = ? AND lease_number = ?;",
                (to_node, str(asked_by or ""), until, str(lease["holder_node"]), int(lease["lease_number"])))
            asked = int(cursor.rowcount or 0) > 0
        if not asked:
            raise errors.Refused("the lease changed hands while the hand-over was being asked: read "
                                 "`db scheduler-status` and ask again.")
        return {"asked": True, "from_node": lease["holder_node"], "to_node": to_node, "until": until,
                "lease_number": lease["lease_number"]}

    def scheduler_handover_cancel(self) -> bool:
        """Withdraw an ask that has not been taken. True when one was withdrawn."""
        self.initialize()
        with self.connect() as conn:
            _each_statement_commits(conn)
            cursor = conn.execute(
                "UPDATE scheduler_lease SET handover_to = '', handover_asked_at = NULL, handover_asked_by = '', "
                f"handover_until = NULL, updated_at = {self.scheduler_now_sql} "
                "WHERE one_row = 1 AND handover_to <> '';")
            return int(cursor.rowcount or 0) > 0

    # ------------------------------------------------------------------ #
    # The nodes
    # ------------------------------------------------------------------ #
    def scheduler_nodes(self) -> list[dict[str, Any]]:
        """Every node that ever ran a daemon on this store, with the store's clock beside each."""
        self.initialize()
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT {_NODE_COLUMNS}, {self.scheduler_now_sql} AS store_now "
                "FROM scheduler_nodes ORDER BY node_identity;").fetchall()
        return [_as_dict(row) for row in rows]

    def scheduler_node(self, node: str) -> dict[str, Any] | None:
        for item in self.scheduler_nodes():
            if item["node_identity"] == str(node):
                return item
        return None

    def scheduler_node_register(self, *, node: str, host: str, pid: int, instance: str, version: str,
                                node_role: str, lease_seconds: int) -> None:
        """This daemon process becomes the node's reporter: its row is written, or taken over from the
        process before it. Called once, at the daemon's start, after the row was read for a twin."""
        self.initialize()
        now = self.scheduler_now_sql
        with self.connect() as conn:
            _each_statement_commits(conn)
            conn.execute(
                f"""
                INSERT INTO scheduler_nodes
                    (node_identity, host_name, daemon_pid, daemon_instance, app_version, node_role, state,
                     lease_seconds, started_at, seen_at)
                VALUES (?, ?, ?, ?, ?, ?, 'running', ?, {now}, {now})
                ON CONFLICT (node_identity) DO UPDATE SET
                    host_name = excluded.host_name,
                    daemon_pid = excluded.daemon_pid,
                    daemon_instance = excluded.daemon_instance,
                    app_version = excluded.app_version,
                    node_role = excluded.node_role,
                    state = 'running',
                    lease_seconds = excluded.lease_seconds,
                    started_at = excluded.started_at,
                    seen_at = excluded.seen_at,
                    stopped_at = NULL;
                """,
                (str(node), str(host or ""), int(pid), str(instance), str(version or ""), str(node_role or ""),
                 int(lease_seconds)))

    def scheduler_node_report(self, *, node: str, instance: str) -> None:
        """This daemon is still here: ``seen_at`` moves to the store's clock - only on the row this process
        wrote. A row that is another process's now is two daemons under one identity, and is refused."""
        self.initialize()
        now = self.scheduler_now_sql
        with self.connect() as conn:
            _each_statement_commits(conn)
            cursor = conn.execute(
                f"UPDATE scheduler_nodes SET seen_at = {now}, state = 'running', stopped_at = NULL "
                "WHERE node_identity = ? AND daemon_instance = ?;", (str(node), str(instance)))
            if int(cursor.rowcount or 0) > 0:
                return
        other = self.scheduler_node(node)
        if other is None:
            raise errors.OperationFailed(f"node {node} has no row in scheduler_nodes: it was never registered.")
        raise NodeIdentityShared(
            f"node identity {node} is reported by another daemon now: host {other['host_name']}, pid "
            f"{other['daemon_pid']}, last seen {other['seen_at']}. Two machines share one runtime/node_identity - "
            "one tree was copied with it. Stop this daemon, delete that file on the copy, and start it again.")

    def scheduler_node_stopped(self, *, node: str, instance: str) -> bool:
        """A clean stop, said: the next daemon of this node need not ask whether this one still runs."""
        self.initialize()
        now = self.scheduler_now_sql
        with self.connect() as conn:
            _each_statement_commits(conn)
            cursor = conn.execute(
                f"UPDATE scheduler_nodes SET state = 'stopped', stopped_at = {now}, seen_at = {now} "
                "WHERE node_identity = ? AND daemon_instance = ?;", (str(node), str(instance)))
            return int(cursor.rowcount or 0) > 0

    # ------------------------------------------------------------------ #
    # Runs, by the node that owns them
    # ------------------------------------------------------------------ #
    def scheduler_open_runs(self) -> list[dict[str, Any]]:
        """Every run still open, with the node its claim names (``""`` for a row that names none): the app
        commands and the units in ``job_runs``, the SQL task runs in ``sql_runs``, and the backup catalog's
        restore / copy / offload runs."""
        return self.scheduler_open_runs_read()[0]

    def scheduler_open_runs_read(self) -> tuple[list[dict[str, Any]], str]:
        """:meth:`scheduler_open_runs`, and why the catalog's runs are not among them when they could not
        be read (``""`` when they were)."""
        found: list[dict[str, Any]] = []
        for row in self.fetch_running_job_runs():
            found.append(_open_run("job_runs", int(row["log_id"]), str(row["job_code"]),
                                   row["started_at"] or row["created_at"], row))
        for row in self.fetch_running_sql_runs():
            found.append(_open_run("sql_runs", int(row["sql_run_id"]), str(row["run_key"]), row["started_at"], row))
        catalog_runs, catalog_error = self._scheduler_catalog_open_runs()
        return found + catalog_runs, catalog_error

    def _scheduler_catalog(self) -> Any:
        # Imported here: the catalog's module imports this package's store, which is built from this mixin.
        from dbabrain.db.backup_catalog import BackupCatalogStore

        return BackupCatalogStore(self.target)

    def _scheduler_catalog_open_runs(self) -> tuple[list[dict[str, Any]], str]:
        """The backup catalog's open restore / copy / offload runs, as the lease's readers take a run.

        A catalog run says its node, host and pid in columns of its own; it is no app command and names no
        lease number. **An earlier run of an entry that is still open refuses the next one**
        (``backup_restore.restore_flow``), so a run left open by a node that is gone would hold its entry
        for good: it is closed by its own node while that node stands by, or by ``scheduler-node-gone``.

        The catalog refuses to start on a store with one of its own steps left. That is the backup app's to
        say, at its own scan - who schedules must not stop for it - so the reason comes back as text, and
        every reader that shows runs shows it.
        """
        try:
            rows = self._scheduler_catalog().open_restore_runs()
        except Exception as exc:  # noqa: BLE001 - see the docstring
            return [], f"{type(exc).__name__}: {str(exc)[:300]}"
        return [{"table": CATALOG_RUNS, "run_id": int(row["restore_run_id"]),
                 "code": f"{row.get('action') or 'run'} {row.get('restore_id') or ''}".strip(),
                 "started_at": row.get("started_at"), "node": str(row.get("claim_node") or ""),
                 "host": str(row.get("node_host") or ""),
                 "pid": int(row["claim_pid"]) if row.get("claim_pid") is not None else None,
                 "process_started": str(row.get("claim_started") or ""), "app_command": False,
                 "lease_number": None, "status": str(row.get("phase") or "")} for row in rows], ""

    def scheduler_close_run(self, *, table: str, run_id: int, message: str) -> bool:
        """Close one open run as an error, by UPDATE, only while it is still open - its claim and its metadata
        stay as they were written. True when this call closed it."""
        self.initialize()
        if table == CATALOG_RUNS:
            # Through the catalog's own writer: it ends the run's steps and marks its files interrupted too.
            return bool(self._scheduler_catalog().close_ended_restore_run(int(run_id), error_text=message)["closed"])
        if table == "job_runs":
            # The word the row's own writer uses: the daemon writes 'running', backup / restore 'RUNNING'.
            sql = ("UPDATE job_runs SET status = CASE WHEN status = 'RUNNING' THEN 'TIMEOUT' ELSE 'timeout' END, "
                   f"level = 'error', finished_at = {self.scheduler_now_sql}, message = ?, error_text = ? "
                   "WHERE log_id = ? AND lower(status) = 'running';")
        elif table == "sql_runs":
            sql = (f"UPDATE sql_runs SET status = 'error', level = 'error', finished_at = {self.scheduler_now_sql}, "
                   "message = ?, error_text = ? WHERE sql_run_id = ? AND status = 'running';")
        else:
            raise errors.InvalidRequest(f"{table} is not a table of runs this closes (job_runs, sql_runs, "
                                        f"{CATALOG_RUNS}).")
        with self.connect() as conn:
            cursor = conn.execute(sql, (message, message, int(run_id)))
            return int(cursor.rowcount or 0) > 0

    def scheduler_run_not_started(self, *, table: str, run_id: int, token: rule.LeaseToken) -> None:
        """A run row whose lease moved between its INSERT and its commit: closed at once, saying so. The
        process that wrote it starts nothing; the row stays as the record that it tried."""
        self.scheduler_close_run(
            table=table, run_id=run_id,
            message=(f"Not started: the scheduler lease no longer names node {token.node} under number "
                     f"{token.number} - another node took it while this run was being written. The node that "
                     "holds the lease runs it."))

    def scheduler_node_gone(self, *, node: str, by: str, reason: str) -> dict[str, Any]:
        """The operator's word that a node's processes have ended: its open runs are closed and it is marked
        ``gone``. The one way a run of another node is ever closed - no age and no lost lease is proof that a
        process on a machine this one cannot see has stopped. Nothing is deleted."""
        node = str(node or "").strip()
        closed: list[dict[str, Any]] = []
        not_closed: list[dict[str, Any]] = []
        open_runs, catalog_error = self.scheduler_open_runs_read()
        for run in open_runs:
            if run["node"] != node:
                continue
            message = (f"Closed by {by or 'the operator'}'s word that node {node} is gone"
                       + (f" ({reason})" if reason else "") + ": its process is taken to have ended with its node. "
                       "It is retried by its schedule.")
            said = {"table": run["table"], "run_id": run["run_id"], "code": run["code"],
                    "started_at": run["started_at"]}
            try:
                if self.scheduler_close_run(table=run["table"], run_id=run["run_id"], message=message):
                    closed.append(said)
            except Exception as exc:  # noqa: BLE001 - one run that cannot be closed is named; the rest are closed
                not_closed.append({**said, "error": f"{type(exc).__name__}: {str(exc)[:300]}"})
        now = self.scheduler_now_sql
        with self.connect() as conn:
            _each_statement_commits(conn)
            cursor = conn.execute(
                f"UPDATE scheduler_nodes SET state = 'gone', gone_at = {now}, gone_by = ?, gone_reason = ? "
                "WHERE node_identity = ?;", (str(by or ""), str(reason or "")[:4000], node))
            marked = int(cursor.rowcount or 0) > 0
        return {"node": node, "marked_gone": marked, "closed": closed, "not_closed": not_closed,
                "catalog_error": catalog_error}

    def scheduler_latest_run_of_node(self, job_code: str, node: str) -> Any | None:
        """The newest run of ``job_code`` that ``node`` started - what a command every node runs (the console)
        is scheduled by on each of them, where the newest run of all may be the other node's."""
        self.initialize()
        with self.connect() as conn:
            return conn.execute(
                "SELECT log_id, created_at, started_at, finished_at, job_code, level, status, message, duration_ms, "
                "error_text, host_name, metadata_json FROM job_runs "
                "WHERE job_code = ? AND json_extract(metadata_json, '$.claim_node') = ? "
                "ORDER BY log_id DESC LIMIT 1;", (str(job_code), str(node))).fetchone()

    def scheduler_unleased_daemon_hosts(self, *, since: str, this_node: str) -> list[dict[str, Any]]:
        """Hosts whose daemon started a run at or after ``since`` without a lease - a version from before 2.7.

        Such a daemon does not look at the lease, so a node that took it beside one would start everything a
        second time. Read off what only a daemon writes (a ``job_runs`` row whose metadata names its app
        command and the pid it started) and what every daemon that knows the lease adds to it
        (``lease_number`` - :data:`OUTSIDE_THE_LEASE` on a command every node runs), at the start and again
        when it closes the row. ``since`` is a moment of the store's clock; the rows' ``created_at`` is each
        node's own, so a node whose clock runs ahead is seen a little longer - the safe side. A row still
        claimed by this node itself is its own child's, never another daemon's."""
        self.initialize()
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT host_name, MAX(created_at) AS last_run, COUNT(*) AS runs FROM job_runs "
                "WHERE created_at >= ? "
                "AND json_extract(metadata_json, '$.app_command_id') = job_code "
                "AND json_extract(metadata_json, '$.pid') IS NOT NULL "
                "AND json_extract(metadata_json, '$.lease_number') IS NULL "
                "AND COALESCE(json_extract(metadata_json, '$.claim_node'), '') <> ? "
                "GROUP BY host_name ORDER BY host_name;", (str(since), str(this_node))).fetchall()
        return [{"host": str(row["host_name"] or ""), "last_run": row["last_run"], "runs": int(row["runs"])}
                for row in rows]

    # ------------------------------------------------------------------ #
    # What a person reads
    # ------------------------------------------------------------------ #
    def scheduler_status(self, *, lease_seconds: int | None = None) -> dict[str, Any]:
        """Who schedules, who stands by, and whose runs are open - read, nothing written but a first lease row."""
        lease = self.scheduler_lease_read()
        store_now = lease["store_now"]
        left = rule.seconds_between(store_now, lease["expires_at"])
        nodes = []
        open_runs, catalog_error = self.scheduler_open_runs_read()
        for item in self.scheduler_nodes():
            identity = item["node_identity"]
            window = int(lease_seconds if lease_seconds is not None else (item["lease_seconds"] or 0))
            nodes.append({
                "node": identity, "host": item["host_name"], "version": item["app_version"],
                "role": item["node_role"], "state": item["state"], "seen_at": item["seen_at"],
                "silent_seconds": rule.seconds_between(item["seen_at"], store_now),
                "live": rule.node_is_live(item, store_now=store_now, lease_seconds=window),
                "holds_lease": bool(identity == lease["holder_node"] and left is not None and left > 0),
                "open_runs": sum(1 for run in open_runs if run["node"] == identity),
                "gone_at": item["gone_at"], "gone_by": item["gone_by"], "gone_reason": item["gone_reason"],
            })
        return {
            "store_now": store_now,
            "lease": {"number": lease["lease_number"], "holder_node": lease["holder_node"],
                      "holder_host": lease["holder_host"], "holder_version": lease["holder_version"],
                      "acquired_at": lease["acquired_at"], "renewed_at": lease["renewed_at"],
                      "expires_at": lease["expires_at"], "seconds_left": left,
                      "held": bool(lease["holder_node"] and left is not None and left > 0),
                      "previous_node": lease["previous_node"]},
            "handover": ({"to_node": lease["handover_to"], "asked_at": lease["handover_asked_at"],
                          "asked_by": lease["handover_asked_by"], "until": lease["handover_until"],
                          "stands": (rule.seconds_between(store_now, lease["handover_until"]) or 0) > 0}
                         if lease["handover_to"] else None),
            "nodes": nodes,
            "open_runs": open_runs,
            # Why the backup catalog's runs are not among them, when they could not be read; "" when they are.
            "catalog_error": catalog_error,
        }


#: The catalog's table of restore / copy / offload runs: its open rows are read and ended through the
#: catalog's own store (``db.backup_catalog``), the one writer that knows what an ended run leaves behind.
CATALOG_RUNS = "restore_runs"

#: The key a run's metadata says its lease number under.
LEASE_NUMBER_FIELD = "lease_number"
#: The number of a run a lease-aware daemon started outside the lease - a command every node runs (the
#: console). A lease's own numbers start at 1, so 0 is never one of them.
OUTSIDE_THE_LEASE = 0


def lease_stamp(*, node: str, number: int) -> dict[str, Any]:
    """What a run says of the lease it was started under: the node and the number - on every run a scheduler
    or its child starts, claim or not, so the run's history says which node ran it in which term."""
    return {run_claim.NODE_FIELD: str(node), LEASE_NUMBER_FIELD: int(number)}


def metadata_with_lease(metadata: dict[str, Any], token: rule.LeaseToken) -> dict[str, Any]:
    """A run's metadata with the lease it is written under. The node a claim already names is kept: it is
    the same node, said by the same process."""
    stamped = {**lease_stamp(node=token.node, number=token.number), **metadata}
    stamped[LEASE_NUMBER_FIELD] = int(token.number)
    return stamped


__all__ = ["CATALOG_RUNS", "LEASE_NUMBER_FIELD", "LeaseNotHeld", "NodeHostShared", "NodeIdentityShared",
           "OUTSIDE_THE_LEASE",
           "STORE_NOW_SQL",
           "SchedulerLeaseMixin", "each_statement_commits", "lease_names", "lease_stamp", "metadata_with_lease"]
