"""The three things a DBA needs to do to a SQL Server instance from a phone, at 3 a.m.

Shrink a log that has filled its volume, kill the session holding an estate hostage, start the
job that fixes it. Each one is destructive enough that doing it by hand under pressure — over a
VPN, in SSMS, on the wrong instance — is its own risk, and none of them existed as a remote
action before: the 2026-08-09 log-full outage on 192.0.2.115 ran for ten hours partly because
the only way to act was to reach a workstation.

**Why they live in ``common`` and not in an app.** They are reached from a terminal, from the
Telegram command processor and from a shell script, and the whole point of a safety control is
that it behaves identically on all three. One implementation, one confirmation gate, one evidence
record. See :mod:`dbabrain.common.confirm`.

**Every one of them looks before it asks.** The confirmation banner names what is actually there —
this file, this session's login and transaction, this job's current run state — because a prompt
that says "kill 723?" when 723 is already gone teaches the operator that the prompt is noise. The
pre-checks run first, the confirmation second, the change third.

**Other engines.** ``kill-spid`` reaches PostgreSQL, Oracle and MySQL too (``session_id``: the pid,
the SID, the connection id), with the same look-first banner and gate, and refuses the engine's own
sessions. ``shrink-log`` stays SQL Server's and ``start-job`` SQL Server's and Oracle's (in
``job_control``); each says so naming the engine - before, their T-SQL went to any engine, which
answered with its own syntax error.

**Why the operations take a JSON object.** Same contract as ``run-sql`` and ``host-restart``: one
shape that a config file, a Telegram action and a shell caller all pass through untranslated.
"""

from __future__ import annotations

from dbabrain.lib import errors
import re
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

from dbabrain.common import confirm, job_control, sql_run
from dbabrain.common.evidence import FAIL, OK, WARN, GateReport
from dbabrain.lib.sql_access import normalize_db_type

__all__ = ["EmergencyError", "kill_spid", "shrink_log", "start_job"]

# A SQL Server identifier as it may appear in a request. Deliberately narrow: these values are
# interpolated into T-SQL after quoting, and the cheapest way to be sure quoting is enough is to
# refuse anything that has no business being in a database, file or job name in the first place.
_SAFE_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_ .$#-]{0,127}$")


class EmergencyError(errors.OperationFailed):
    """A user-facing failure: unknown target, missing object, refused confirmation."""


def _quote(name: str) -> str:
    """Bracket-quote an identifier for T-SQL, doubling any closing bracket."""
    return "[" + str(name).replace("]", "]]") + "]"


def _literal(value: str) -> str:
    """Single-quote a string literal for T-SQL, doubling any quote."""
    return "'" + str(value).replace("'", "''") + "'"


def _require_name(value: Any, field: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise EmergencyError(f"{field} is required.")
    if not _SAFE_NAME.match(text):
        raise EmergencyError(
            f"{field}={text!r} is not a plain SQL Server name. Letters, digits, space and "
            "_ . $ # - only, up to 128 characters."
        )
    return text


def _engine(request: dict[str, Any]) -> str:
    """The engine the request's login names - read before anything connects, so a refusal costs no connection."""
    return normalize_db_type(str((request.get("connection") or {}).get("db_type") or "sqlserver"))


#: Why an engine has no counterpart to a SQL Server operation - said instead of sending it T-SQL.
_NO_COUNTERPART = {
    "shrink-log": {
        "postgresql": "PostgreSQL's WAL belongs to the instance, not to a database, and is recycled at checkpoint: a "
                      "full pg_wal is a failing archive_command or a replication slot holding it back",
        "oracle": "Oracle's redo log groups are fixed in size: a full archive destination is freed by backing up "
                  "and deleting archived logs (RMAN)",
        "mysql": "MySQL's redo log has a fixed capacity, and binary logs are purged (PURGE BINARY LOGS), not shrunk",
    },
    "start-job": {
        "postgresql": "pg_cron has no run-now: a job runs on its schedule, or its command is run by hand",
        "mysql": "a MySQL event has no run-now: it runs on its schedule, or its body is run by hand",
    },
}


def _sqlserver_only(request: dict[str, Any], operation: str, what: str, *, served: str = "SQL Server") -> None:
    engine = _engine(request)
    if engine == "sqlserver":
        return
    why = _NO_COUNTERPART[operation].get(engine)
    raise EmergencyError(f"{operation} {what} on {served}; this target is {engine or 'of no known engine'}"
                         + (f" - {why}." if why else ". Nothing was sent to it."))


def _connect(request: dict[str, Any], *, database: str = ""):
    """Open one connection to the database the request states, reusing the ``run-sql`` path.

    The login is the request's ``connection`` block - this process reads no configuration (rules
    R09); ``target`` is only the label the evidence calls it by. The driver rules belong to
    ``sql_run``/``db_connect`` — this module adds an operation, not a second way to reach a
    database.
    """
    try:
        resolved = sql_run.resolve_stated_connection(request, database=database,
                                                     what="this emergency command")
    except sql_run.SqlRunError as exc:
        raise EmergencyError(str(exc)) from exc
    timeout = max(1, int(request.get("timeout_seconds") or 60))
    return resolved, sql_run.connect_target(resolved, timeout_seconds=timeout, autocommit=True)


@contextmanager
def _closing(connection):
    """Close the connection on the way out — the drivers here are not context managers.

    A failure to close is swallowed on purpose: it would otherwise replace whatever the operation
    actually reported, and "the log was shrunk but the socket did not close cleanly" must not
    surface as a failed shrink.
    """
    try:
        yield connection
    finally:
        try:
            connection.close()
        except Exception:  # noqa: BLE001
            pass


def _rows(cursor, sql_text: str) -> list[list[Any]]:
    _columns, rows, _affected, _truncated = sql_run.execute_capture_first(cursor, sql_text)
    return rows


def _read_again(request: dict[str, Any], sql_text: str, *, database: str) -> tuple[list[list[Any]], str]:
    """``(rows, "")`` of a read on a connection of its own, or ``([], why it could not be read)``.

    For a statement that was sent and answered with an error: a connection lost under it says nothing of whether it
    ran, and "failed" about a job that did start has a person start it again.
    """
    try:
        _resolved, connection = _connect(request, database=database)
        with _closing(connection):
            return _rows(connection.cursor(), sql_text), ""
    except Exception as exc:  # noqa: BLE001 - what could not be read is said; the first error is the answer.
        return [], str(exc)


def _authorize(
    report: GateReport,
    request: dict[str, Any],
    *,
    operation: str,
    target_id: str,
    target_label: str,
    extra_effects: list[str],
) -> bool:
    """Thin alias for :func:`dbabrain.common.confirm.authorize_operation`.

    The body moved to ``confirm`` on 2026-08-17 when ``disable-job`` needed the same gate and a
    second copy would have been the third place that decides how hard an operation is to confirm.
    """
    return confirm.authorize_operation(
        report, request, operation=operation, target_id=target_id,
        target_label=target_label, extra_effects=extra_effects)


def _finish(report: GateReport, request: dict[str, Any]) -> dict[str, Any]:
    return report.to_dict(request.get("override") or ())


# --------------------------------------------------------------------------- #
# shrink-log
# --------------------------------------------------------------------------- #
def shrink_log(
    request: dict[str, Any],
    *,
    echo: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """``DBCC SHRINKFILE`` one database's log down to ``size_mb``.

    The size is required and has no default. A shrink is the emergency brake for a log that has
    filled its volume, and "to 0" — the value a forgotten default would most plausibly carry — is
    the one answer that guarantees the file grows straight back, fragmenting VLFs on the way.

    What this deliberately does **not** do is touch the recovery model. Flipping to SIMPLE to
    force truncation is how the 2026-08-09 outage was survived and also why it happened: it breaks
    the log backup chain every time, so the database reports FULL recovery while having no
    point-in-time restore at all. If the log will not shrink because it is waiting on
    ``LOG_BACKUP``, the fix is a log backup, not a smaller file.
    """
    _sqlserver_only(request, "shrink-log", "shrinks a database's transaction log file")
    database = _require_name(request.get("database_name") or request.get("database"), "database_name")
    if request.get("size_mb") in (None, ""):
        raise EmergencyError('size_mb is required (target size of the log file in MB).')
    size_mb = int(request["size_mb"])
    if size_mb < 1:
        raise EmergencyError("size_mb must be at least 1.")

    resolved, connection = _connect(request, database=database)
    target_id = str(resolved.get("server_id") or request.get("target"))
    size_sql = ""  # stated once the shrink is about to be sent
    report = GateReport("shrink-log", target=f"{target_id}/{database}", echo=echo)
    report.note("target", {"server_id": target_id, "ip": resolved.get("ip"),
                           "database": database, "size_mb": size_mb})
    try:
        with _closing(connection):
            cursor = connection.cursor()
            files = _rows(cursor, """
                SELECT f.name, f.size / 128.0,
                       FILEPROPERTY(f.name, 'SpaceUsed') / 128.0, f.physical_name,
                       d.log_reuse_wait_desc, d.recovery_model_desc
                FROM sys.database_files AS f
                CROSS JOIN (SELECT log_reuse_wait_desc, recovery_model_desc
                            FROM sys.databases WHERE name = DB_NAME()) AS d
                WHERE f.type_desc = 'LOG';
            """)
            if not files:
                report.add("log-file", FAIL, f"{database} has no log file visible to this login.")
                return _finish(report, request)

            name, size, used, physical, reuse_wait, recovery = files[0]
            size, used = float(size or 0), float(used or 0)
            report.note("log_file", {"name": name, "physical_name": physical,
                                     "size_mb": round(size, 1), "used_mb": round(used, 1),
                                     "log_reuse_wait": reuse_wait, "recovery_model": recovery})
            report.add("log-file", OK,
                       f"{name} is {size:,.0f} MB, {used:,.0f} MB used "
                       f"({(used / size * 100) if size else 0:.1f}%), "
                       f"recovery={recovery}, log_reuse_wait={reuse_wait}")

            # Not blocking: an operator who has read this and still wants the file smaller is
            # entitled to it. Silence would be worse — this is the single most common reason a
            # shrink appears to do nothing at all.
            if str(reuse_wait or "").upper() == "LOG_BACKUP":
                report.add("log-reuse", WARN,
                           f"{database} is waiting on LOG_BACKUP: the active log cannot be "
                           "released until a log backup runs, so this shrink will free little or "
                           "nothing and the file will grow straight back. Back the log up first.",
                           blocking=False)
            if size <= size_mb:
                report.add("size", OK,
                           f"already {size:,.0f} MB, at or below the requested {size_mb:,} MB — "
                           "nothing to do.")
                return _finish(report, request)

            if request.get("dry_run"):
                report.add("dry-run", OK,
                           f"would run DBCC SHRINKFILE ({name}, {size_mb}) — nothing executed.")
                return _finish(report, request)

            if not _authorize(report, request, operation="shrink-log", target_id=target_id,
                              target_label=f"{target_id} — database {database}, log file {name}",
                              extra_effects=[f"{name}: {size:,.0f} MB -> {size_mb:,} MB"]):
                return _finish(report, request)

            size_sql = f"""
                SELECT f.size / 128.0, FILEPROPERTY(f.name, 'SpaceUsed') / 128.0
                FROM sys.database_files AS f WHERE f.name = {_literal(name)};
            """
            cursor.execute(f"DBCC SHRINKFILE ({_quote(name)}, {size_mb});")
            after = _rows(cursor, size_sql)
            new_size = float(after[0][0] or 0) if after else 0.0
            report.note("after", {"size_mb": round(new_size, 1)})
            report.add("shrink", OK if new_size < size else WARN,
                       f"{name}: {size:,.0f} MB -> {new_size:,.0f} MB"
                       + ("" if new_size < size else " (unchanged — the log is still active)"),
                       blocking=False)
    except EmergencyError:
        raise
    except Exception as exc:  # noqa: BLE001 - an operator message, not a trace.
        report.add("shrink", FAIL, f"failed: {exc}" + (_size_now(request, report, size_sql, database, size) if size_sql else ""))
    return _finish(report, request)


def _size_now(request: dict[str, Any], report: GateReport, size_sql: str, database: str, before: float) -> str:
    """What the log is after a shrink that answered with an error, read on a connection of its own."""
    rows, why = _read_again(request, size_sql, database=database)
    if not rows:
        return f" - and the log's size could not be read again ({why or 'no row'}): whether it shrank is not known."
    now = float(rows[0][0] or 0)
    report.note("after", {"size_mb": round(now, 1)})
    return f" - read again since, the log is {now:,.0f} MB (it was {before:,.0f} MB)."


# --------------------------------------------------------------------------- #
# kill-spid
# --------------------------------------------------------------------------- #
#: Each engine's look at one session, in one column order: login, host, program, status, open transaction (0/1),
#: idle seconds, database, sessions it blocks, transaction age (-1 none), its kind, and Oracle's serial#. Proven on
#: PostgreSQL 16, Oracle 23ai Free and MySQL 8.4 labs. The session asking is never one it finds.
_LOOK = {
    "postgresql": """
SELECT a.usename, coalesce(host(a.client_addr), ''), coalesce(a.application_name, ''), coalesce(a.state, ''),
       CASE WHEN a.xact_start IS NULL THEN 0 ELSE 1 END,
       coalesce(extract(epoch FROM now() - a.state_change)::int, 0), coalesce(a.datname, ''),
       (SELECT count(*) FROM pg_stat_activity w WHERE a.pid = ANY (pg_blocking_pids(w.pid))),
       coalesce(extract(epoch FROM now() - a.xact_start)::int, -1), a.backend_type, 0
FROM pg_stat_activity a WHERE a.pid = {id} AND a.pid <> pg_backend_pid()""",
    "oracle": """
SELECT s.username, s.machine, s.program, s.status, CASE WHEN s.taddr IS NULL THEN 0 ELSE 1 END, s.last_call_et,
       s.schemaname, (SELECT COUNT(*) FROM v$session w WHERE w.blocking_session = s.sid),
       NVL((SELECT ROUND((SYSDATE - t.start_date) * 86400) FROM v$transaction t WHERE t.addr = s.taddr), -1),
       s.type, s.serial#
FROM v$session s WHERE s.sid = {id} AND s.sid <> TO_NUMBER(SYS_CONTEXT('USERENV', 'SID'))""",
    "mysql": """
SELECT p.user, IFNULL(p.host, ''),
       IFNULL((SELECT c.attr_value FROM performance_schema.session_connect_attrs c
               WHERE c.processlist_id = p.id AND c.attr_name = 'program_name' LIMIT 1), ''),
       p.command, IF(t.trx_id IS NULL, 0, 1), p.time, IFNULL(p.db, ''),
       (SELECT COUNT(*) FROM information_schema.innodb_trx w
        JOIN performance_schema.data_lock_waits l ON l.requesting_engine_transaction_id = w.trx_id
        WHERE l.blocking_engine_transaction_id = t.trx_id),
       IFNULL(TIMESTAMPDIFF(SECOND, t.trx_started, CONVERT_TZ(UTC_TIMESTAMP(), '+00:00', 'SYSTEM')), -1), p.user, 0
FROM information_schema.processlist p LEFT JOIN information_schema.innodb_trx t ON t.trx_mysql_thread_id = p.id
WHERE p.id = {id} AND p.id <> CONNECTION_ID()""",
}
#: What each engine calls the id, for the banner.
_ID_NAME = {"sqlserver": "SPID", "postgresql": "pid", "oracle": "SID", "mysql": "connection"}


def _engines_own(engine: str, kind: str) -> bool:
    """A session the engine runs for itself: killing it stops part of the server, not a client."""
    kind = str(kind or "")
    return {"postgresql": kind != "client backend", "oracle": kind.upper() != "USER",
            "mysql": kind in ("system user", "event_scheduler")}.get(engine, False)


def _session_id(request: dict[str, Any]) -> int:
    """``session_id``, or ``spid`` - its former name, still answered. Both, naming two sessions, is refused."""
    given = {name: request.get(name) for name in ("session_id", "spid") if request.get(name) not in (None, "")}
    if not given:
        raise EmergencyError("session_id is required: the session to kill (SQL Server's spid, PostgreSQL's pid, "
                             "Oracle's SID, MySQL's connection id).")
    values = set()
    for name, value in given.items():
        if isinstance(value, bool):
            raise EmergencyError(f"{name} is a whole number; got {value!r}.")
        try:
            values.add(int(value))
        except (TypeError, ValueError):
            raise EmergencyError(f"{name} is a whole number; got {value!r}.") from None
    if len(values) > 1:
        raise EmergencyError(f"session_id and spid (its former name) name two sessions: {sorted(values)}. "
                             "Give one.")
    return values.pop()


def kill_spid(
    request: dict[str, Any],
    *,
    echo: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Kill one session, after showing whose it is and what it is holding.

    The banner carries the login, host, program, transaction age and how many sessions are blocked
    behind it, because "kill 723" is not a decision anyone can make — "kill the RPA connection
    that has held a transaction open for three days and is blocking fourteen sessions" is.

    Rollback is the part that surprises people: killing a session that has written for an hour
    starts an hour of rollback during which nothing is released. The estimate SQL Server offers is
    reported when there is one.

    SQL Server ``KILL``; PostgreSQL ``pg_terminate_backend``; Oracle ``ALTER SYSTEM KILL SESSION 'sid,serial#'
    IMMEDIATE`` with the serial# the look read - a SID is reused, the pair is not, so what is killed is what the
    banner showed; MySQL ``KILL CONNECTION``.
    """
    session = _session_id(request)
    engine = _engine(request)
    if engine not in _ID_NAME:
        raise EmergencyError(f"kill-spid kills a session on SQL Server, PostgreSQL, Oracle and MySQL; this target is "
                             f"{engine or 'of no known engine'}. Nothing was sent to it.")
    if engine == "sqlserver" and session <= 50:
        raise EmergencyError(f"spid={session} is a system session; refusing.")
    if session < 1:
        raise EmergencyError(f"session_id={session} names no session; refusing.")
    label = f"{_ID_NAME[engine]} {session}"

    resolved, connection = _connect(request)
    target_id = str(resolved.get("server_id") or request.get("target"))
    report = GateReport("kill-spid", target=f"{target_id}/{_ID_NAME[engine]}={session}", echo=echo)
    report.note("target", {"server_id": target_id, "ip": resolved.get("ip"), "db_type": engine,
                           "session_id": session})
    try:
        with _closing(connection):
            cursor = connection.cursor()
            if engine == "sqlserver":
                found = _rows(cursor, f"""
                SELECT s.login_name, ISNULL(s.host_name, ''), ISNULL(s.program_name, ''),
                       s.status, s.open_transaction_count,
                       DATEDIFF(SECOND, s.last_request_end_time, GETDATE()),
                       ISNULL(DB_NAME(s.database_id), ''),
                       (SELECT COUNT(*) FROM sys.dm_exec_requests AS r
                        WHERE r.blocking_session_id = s.session_id),
                       ISNULL(DATEDIFF(SECOND,
                            (SELECT MIN(tat.transaction_begin_time)
                             FROM sys.dm_tran_session_transactions AS tst
                             JOIN sys.dm_tran_active_transactions AS tat
                               ON tat.transaction_id = tst.transaction_id
                             WHERE tst.session_id = s.session_id), GETDATE()), -1)
                FROM sys.dm_exec_sessions AS s
                WHERE s.session_id = {session} AND s.is_user_process = 1;
            """)
            else:
                found = _rows(cursor, _LOOK[engine].format(id=session).strip())
            if not found:
                # Not a failure of the operator's intent, but nothing must be killed: session ids
                # are reused, so a stale one now belongs to somebody else.
                report.add("session", FAIL,
                           f"{label} is not an active user session on {target_id}. It has "
                           "already ended, or the id now belongs to a different connection. "
                           "Nothing was killed.")
                return _finish(report, request)

            row = list(found[0]) + [None, None]
            login, host, program, status, open_tran, idle_s, dbname, blocking, tran_age, kind, serial = row[:11]
            if engine != "sqlserver" and _engines_own(engine, kind):
                report.add("session", FAIL, f"{label} is the engine's own ({kind}), not a client's session: "
                                            "killing it stops part of the server. Nothing was killed.")
                return _finish(report, request)
            facts = {"login": login, "host": host, "program": program, "status": status,
                     "open_transactions": int(open_tran or 0), "idle_seconds": int(idle_s or 0),
                     "database": dbname, "blocking_sessions": int(blocking or 0),
                     "transaction_age_seconds": int(-1 if tran_age is None else tran_age)}
            report.note("session", facts)
            report.add("session", OK,
                       f"{label}: {login}@{host} ({program or 'no program'}), {status}, "
                       f"db={dbname or 'n/a'}, open_tran={facts['open_transactions']}, "
                       f"idle={facts['idle_seconds']}s, "
                       f"tran_age={facts['transaction_age_seconds']}s, "
                       f"blocking={facts['blocking_sessions']} session(s)")

            statement = {"sqlserver": f"KILL {session};",
                         "postgresql": f"SELECT pg_terminate_backend({session})",
                         "oracle": f"ALTER SYSTEM KILL SESSION '{session},{int(serial or 0)}' IMMEDIATE",
                         "mysql": f"KILL CONNECTION {session}"}[engine]
            if request.get("dry_run"):
                report.add("dry-run", OK, f"would run {statement} — nothing executed.")
                return _finish(report, request)

            effects = [f"{login}@{host} loses its connection"]
            if facts["open_transactions"]:
                effects.append(
                    f"an open transaction ({facts['transaction_age_seconds']}s old) is rolled "
                    "back; rollback can take longer than the work it undoes"
                )
            if facts["blocking_sessions"]:
                effects.append(f"{facts['blocking_sessions']} blocked session(s) should resume")
            if not _authorize(report, request, operation="kill-spid", target_id=target_id,
                              target_label=f"{target_id} — {label}, {login}@{host}",
                              extra_effects=effects):
                return _finish(report, request)

            if engine == "postgresql":
                # pg_terminate_backend answers false, not an error, when the signal was not sent.
                answer = _rows(cursor, statement)
                if not (answer and answer[0] and answer[0][0] is True):
                    report.add("kill", FAIL, f"{statement} answered false: the session ended first, or this "
                                             "login may not signal it (pg_signal_backend, or a superuser).")
                    return _finish(report, request)
            else:
                cursor.execute(statement)
            report.add("kill", OK, f"{statement} issued.", blocking=False)

            status_rows = _rows(cursor, f"KILL {session} WITH STATUSONLY;") if engine == "sqlserver" and \
                request.get("report_rollback", True) else []
            if status_rows:
                report.note("rollback", [list(map(str, row)) for row in status_rows])
                report.add("rollback", OK, "; ".join(str(cell) for cell in status_rows[0]),
                           blocking=False)
    except EmergencyError:
        raise
    except Exception as exc:  # noqa: BLE001
        # `KILL ... WITH STATUSONLY` raises when there is no rollback to report, which is the
        # ordinary case for a sleeping session. That must not read as a failed kill. Oracle answers
        # ORA-00031 when the session is marked and goes once its call returns: killed, not failed.
        if "STATUSONLY" in str(exc) or "6118" in str(exc):
            report.add("rollback", OK, "no rollback in progress (nothing to estimate).",
                       blocking=False)
        elif "ORA-00031" in str(exc):
            report.add("kill", OK, f"{label} marked for kill: it ends when its current call returns "
                                   "(ORA-00031).", blocking=False)
        else:
            report.add("kill", FAIL, f"failed: {exc}")
    return _finish(report, request)


# --------------------------------------------------------------------------- #
# start-job
# --------------------------------------------------------------------------- #
def start_job(
    request: dict[str, Any],
    *,
    echo: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Start a SQL Server Agent job by name, now.

    ``sp_start_job`` returns as soon as the job is *handed to* the Agent, so success here means
    "started", never "finished". The report says so rather than letting an operator read a green
    result as a completed backup.

    Refuses a job that is already running. Starting a second instance of a maintenance job is not
    possible in Agent anyway, and the error it returns is less clear than saying so up front.
    """
    if _engine(request) == "oracle":
        try:
            return job_control.start_job(request, echo=echo)
        except job_control.JobControlError as exc:
            raise EmergencyError(str(exc)) from exc
    _sqlserver_only(request, "start-job", "starts a job", served="SQL Server (its Agent) and Oracle (its scheduler)")
    job = _require_name(request.get("job_name") or request.get("job"), "job_name")

    resolved, connection = _connect(request, database="msdb")
    target_id = str(resolved.get("server_id") or request.get("target"))
    sent = False
    state_sql = f"""
                SELECT j.enabled,
                       CONVERT(varchar(19), ja.start_execution_date, 120),
                       CASE WHEN ja.start_execution_date IS NOT NULL
                             AND ja.stop_execution_date IS NULL THEN 1 ELSE 0 END,
                       CONVERT(varchar(19), ja.stop_execution_date, 120)
                FROM msdb.dbo.sysjobs AS j
                OUTER APPLY (
                    SELECT TOP 1 a.start_execution_date, a.stop_execution_date
                    FROM msdb.dbo.sysjobactivity AS a
                    WHERE a.job_id = j.job_id
                    ORDER BY a.start_execution_date DESC
                ) AS ja
                WHERE j.name = {_literal(job)};
            """
    report = GateReport("start-job", target=f"{target_id}/{job}", echo=echo)
    report.note("target", {"server_id": target_id, "ip": resolved.get("ip"), "job_name": job})
    try:
        with _closing(connection):
            cursor = connection.cursor()
            found = _rows(cursor, state_sql)
            if not found:
                report.add("job", FAIL,
                           f"no Agent job named {job!r} on {target_id}. Nothing was started.")
                return _finish(report, request)

            enabled, started_at, running, stopped_at = found[0]
            report.note("job", {"enabled": bool(enabled), "running": bool(running),
                                "last_start": started_at, "last_stop": stopped_at})
            if int(running or 0):
                report.add("job", FAIL,
                           f"{job!r} is already running (started {started_at}). Agent will not "
                           "start a second instance. Nothing was started.")
                return _finish(report, request)
            report.add("job", OK,
                       f"{job!r} found, enabled={bool(enabled)}, last run "
                       f"{started_at or 'never'}{' -> ' + stopped_at if stopped_at else ''}")
            if not enabled:
                # sp_start_job runs a disabled job quite happily; the operator should know that is
                # what they are about to do.
                report.add("enabled", WARN,
                           f"{job!r} is disabled. Starting it runs it once now; it stays disabled "
                           "on its schedule.", blocking=False)

            if request.get("dry_run"):
                report.add("dry-run", OK,
                           f"would run msdb.dbo.sp_start_job @job_name = {job!r} — nothing executed.")
                return _finish(report, request)

            if not _authorize(report, request, operation="start-job", target_id=target_id,
                              target_label=f"{target_id} — Agent job {job!r}",
                              extra_effects=[f"{job!r} starts immediately on {target_id}"]):
                return _finish(report, request)

            sent = True
            cursor.execute(f"EXEC msdb.dbo.sp_start_job @job_name = {_literal(job)};")
            report.add("start", OK,
                       f"{job!r} handed to SQL Server Agent. This reports the START only — check "
                       "the job history for its outcome.", blocking=False)
    except EmergencyError:
        raise
    except Exception as exc:  # noqa: BLE001
        if not sent:
            report.add("start", FAIL, f"failed: {exc}")
            return _finish(report, request)
        rows, why = _read_again(request, state_sql, database="msdb")
        if not rows:
            report.add("start", FAIL, f"failed: {exc} - and the job could not be read again ({why or 'no row'}): whether "
                                      "it started is not known. Read its activity before starting it again.")
        elif rows[0][1] and rows[0][1] != started_at:
            report.add("start", OK, f"{job!r} started at {rows[0][1]}, read again after the answer was lost ({exc}). This "
                                    "reports the START only — check the job history for its outcome.", blocking=False)
        else:
            report.add("start", FAIL, f"failed: {exc} - read again since, {job!r} has not started (last run "
                                      f"{rows[0][1] or 'never'}).")
    return _finish(report, request)
