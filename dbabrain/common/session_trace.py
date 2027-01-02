"""Who is holding this transaction — the person, not the service account.

On an application-tier estate every SQL Server session looks the same from the database:
`login_name=salesdbadmin, host_name=ACMEAOS04, program_name=salesOnline`. That is the AOS, the shared
service account and the middle tier; it names no user, no workstation and no business process. An
alert saying "SPID 505 has held 2,481 locks for 6 hours" is therefore true and unusable.

Tracing one such session by hand on 2026-08-11 took eleven queries across four sources, and the
answer was in the first one all along: **Dynamics AX writes the caller into
``sys.dm_exec_sessions.context_info``**, as ASCII, in the shape

    <ax_user_id> <ax_session_id> <client_type> - <mode>      e.g. "ACMECEN01.PU 4654 CLIENT - read-only 0"

so `ACMECEN01.PU` -> `USERINFO` -> "ORDER PROCESSING PU&NON". This module makes that one call.
The rule applies literally here: the hand-traced version took its parsing, its joins and
its dead ends with it, and the next person would have rediscovered them.

**What it cannot tell you, and why.** The end-user workstation is not recoverable from the database
on this estate, and this was checked rather than assumed: `SYSCLIENTSESSIONS.CLIENTCOMPUTER` and
`SYSUSERLOG.COMPUTERNAME` both record the *AOS*, the AOS holds no inbound client TCP connections,
and Windows logon auditing is off there. `client_net_address` is returned because on a two-tier
estate it *is* the workstation — it is the AOS on a three-tier one, and the output says which by
naming it `client_net_address` rather than pretending.

Nothing here is AX-specific except the `context_info` convention: the DMV half works on any SQL
Server, and a session whose `context_info` is empty simply reports no application identity.

Read-only by construction: it runs through :func:`dbabrain.common.sql_run.run_sql`, which rolls back.

**PostgreSQL, Oracle and MySQL**: the same question - every open transaction, oldest first, with its age, what it
holds, whom it blocks and its last statement - from each engine's own views (``_OTHER_ENGINES``). What names the
application user there: PostgreSQL's ``application_name``, Oracle's ``CLIENT_IDENTIFIER`` / ``MODULE`` /
``ACTION`` (``DBMS_SESSION`` / ``DBMS_APPLICATION_INFO``); MySQL has no such field. The ``context_info`` reading
is SQL Server's alone.
"""

from __future__ import annotations

from dbabrain.lib import errors, mysql_locks
from typing import Any

from dbabrain.common import sql_run
from dbabrain.lib.sql_access import normalize_db_type


#: The session blocks at least one request.
_BLOCKS = "EXISTS (SELECT 1 FROM sys.dm_exec_requests br WHERE br.blocking_session_id = s.session_id)"


class SessionTraceError(errors.OperationFailed):
    """The trace could not run — an operator message."""


#: Sessions younger than this are ordinary traffic, not something to look at. Overridable per call.
DEFAULT_MIN_TRAN_SECONDS = 60

#: The diagnostic itself. Deliberately one statement over DMVs only, so it runs on any SQL Server
#: and needs no permissions beyond VIEW SERVER STATE.
#:
#: `log_bytes_used` is the field that decides what an old transaction actually *is*: a few thousand
#: bytes and a sleeping session is a client that opened a transaction and walked away, while a
#: growing figure is work in progress. Reporting the age alone cannot tell those apart, and they
#: want opposite responses.
_TRACE_SQL = """
SELECT
    s.session_id,
    s.login_name,
    s.host_name                         AS client_host,
    s.program_name,
    s.host_process_id,
    c.client_net_address,
    s.login_time,
    s.status                            AS session_status,
    r.status                            AS request_status,
    r.command,
    r.wait_type,
    r.blocking_session_id,
    RTRIM(LTRIM(CAST(s.context_info AS varchar(128)))) AS app_context,
    at.transaction_begin_time,
    DATEDIFF(second, at.transaction_begin_time, GETDATE()) AS tran_age_seconds,
    at.transaction_type,
    dt.database_transaction_log_bytes_used   AS log_bytes_used,
    dt.database_transaction_log_record_count AS log_records,
    (SELECT COUNT(*) FROM sys.dm_tran_locks l WHERE l.request_session_id = s.session_id) AS locks_held,
    (SELECT COUNT(*) FROM sys.dm_exec_sessions b WHERE b.session_id IN
        (SELECT br.session_id FROM sys.dm_exec_requests br WHERE br.blocking_session_id = s.session_id)
    ) AS blocked_sessions,
    STUFF((SELECT ',' + CAST(br.session_id AS varchar(12))
           FROM sys.dm_exec_requests br WHERE br.blocking_session_id = s.session_id
           FOR XML PATH('')), 1, 1, '') AS blocked_session_ids,
    SUBSTRING(t.text, 1, 400)           AS last_sql
FROM sys.dm_tran_session_transactions st
JOIN sys.dm_tran_active_transactions at ON at.transaction_id = st.transaction_id
JOIN sys.dm_exec_sessions s ON s.session_id = st.session_id
LEFT JOIN sys.dm_exec_connections c ON c.session_id = s.session_id
LEFT JOIN sys.dm_exec_requests r ON r.session_id = s.session_id
LEFT JOIN sys.dm_tran_database_transactions dt
       ON dt.transaction_id = st.transaction_id AND dt.database_id = DB_ID()
OUTER APPLY sys.dm_exec_sql_text(c.most_recent_sql_handle) t
WHERE s.is_user_process = 1
  {filters}
ORDER BY tran_age_seconds DESC;
"""


#: One statement per engine, in SQL Server's shape where the engine has the same fact. ``{filters}`` takes the
#: request's filters, written with the three expressions of the engine's entry in ``_FILTERS``. Each was run on a lab
#: (PostgreSQL 16, Oracle 23ai Free, MySQL 8.4) with an open transaction blocking a second session, 2026-12-08.
_OTHER_ENGINES = {
    # xact_start is set while a transaction is open, `idle in transaction` included; this session's own is left out.
    "postgresql": """
SELECT a.pid AS session_id, a.usename AS login_name, a.client_hostname AS client_host,
       a.application_name AS program_name, host(a.client_addr) AS client_net_address,
       to_char(a.backend_start, 'YYYY-MM-DD"T"HH24:MI:SSOF') AS login_time, a.state AS session_status,
       a.wait_event_type || ':' || a.wait_event AS wait_type, (pg_blocking_pids(a.pid))[1] AS blocking_session_id,
       a.datname AS database_name, to_char(a.xact_start, 'YYYY-MM-DD"T"HH24:MI:SSOF') AS transaction_begin_time,
       round(extract(epoch FROM now() - a.xact_start))::bigint AS tran_age_seconds,
       (SELECT count(*) FROM pg_locks l WHERE l.pid = a.pid AND l.granted) AS locks_held,
       (SELECT string_agg(b.pid::text, ',' ORDER BY b.pid) FROM pg_stat_activity b
         WHERE a.pid = ANY (pg_blocking_pids(b.pid))) AS blocked_session_ids,
       left(a.query, 400) AS last_sql
FROM pg_stat_activity a
WHERE a.xact_start IS NOT NULL AND a.backend_type = 'client backend' AND a.pid <> pg_backend_pid()
  {filters}
ORDER BY a.xact_start
""",
    # v$transaction has a row only while a transaction holds undo - a SELECT opens none, so this session is not in it.
    "oracle": """
SELECT s.sid AS session_id, s.serial# AS serial, s.username AS login_name, s.machine AS client_host,
       s.program AS program_name, s.osuser AS os_user, TO_CHAR(s.logon_time, 'YYYY-MM-DD"T"HH24:MI:SS') AS login_time,
       s.status AS session_status, s.event AS wait_type, s.blocking_session AS blocking_session_id,
       s.client_identifier AS app_user, s.module AS app_module, s.action AS app_action,
       TO_CHAR(t.start_date, 'YYYY-MM-DD"T"HH24:MI:SS') AS transaction_begin_time,
       ROUND((SYSDATE - t.start_date) * 86400) AS tran_age_seconds, t.used_urec AS undo_records,
       (SELECT COUNT(*) FROM v$lock l WHERE l.sid = s.sid) AS locks_held,
       (SELECT LISTAGG(b.sid, ',') WITHIN GROUP (ORDER BY b.sid) FROM v$session b
         WHERE b.blocking_session = s.sid) AS blocked_session_ids,
       (SELECT SUBSTR(q.sql_text, 1, 400) FROM v$sql q
         WHERE q.sql_id = NVL(s.sql_id, s.prev_sql_id) AND ROWNUM = 1) AS last_sql
FROM v$transaction t JOIN v$session s ON s.taddr = t.addr
WHERE s.type = 'USER'
  {filters}
ORDER BY t.start_date
""",
    # innodb_trx lists a transaction once it has touched InnoDB. Its own query is NULL while the session idles, so
    # the last statement comes from performance_schema (its statements consumer ships ON; empty where it is off).
    # trx_started is in the server's own time zone and NOW() in the session's: the age is taken in the server's.
    "mysql": """
SELECT t.trx_mysql_thread_id AS session_id, p.user AS login_name, p.host AS client_host, p.db AS database_name,
       p.command AS session_status, t.trx_state AS transaction_state,
       DATE_FORMAT(t.trx_started, '%Y-%m-%dT%H:%i:%s') AS transaction_begin_time,
       TIMESTAMPDIFF(SECOND, t.trx_started, CONVERT_TZ(UTC_TIMESTAMP(), '+00:00', 'SYSTEM')) AS tran_age_seconds, t.trx_rows_locked AS rows_locked,
       t.trx_rows_modified AS rows_modified, t.trx_lock_structs AS lock_structs,
       {blocking_session_id} AS blocking_session_id,
       {blocked_session_ids} AS blocked_session_ids,
       LEFT(COALESCE(t.trx_query, e.sql_text), 400) AS last_sql
FROM information_schema.innodb_trx t
LEFT JOIN information_schema.processlist p ON p.id = t.trx_mysql_thread_id
LEFT JOIN performance_schema.threads th ON th.processlist_id = t.trx_mysql_thread_id
LEFT JOIN performance_schema.events_statements_current e ON e.thread_id = th.thread_id
WHERE t.trx_mysql_thread_id <> CONNECTION_ID()
  {filters}
ORDER BY t.trx_started
""",
}
#: Per engine: (its session id, its transaction's age in seconds, "this session blocks another").
_FILTERS = {
    "postgresql": ("a.pid", "extract(epoch FROM now() - a.xact_start)",
                   "EXISTS (SELECT 1 FROM pg_stat_activity b WHERE a.pid = ANY (pg_blocking_pids(b.pid)))"),
    "oracle": ("s.sid", "(SYSDATE - t.start_date) * 86400",
               "EXISTS (SELECT 1 FROM v$session b WHERE b.blocking_session = s.sid)"),
    "mysql": ("t.trx_mysql_thread_id", "TIMESTAMPDIFF(SECOND, t.trx_started, CONVERT_TZ(UTC_TIMESTAMP(), '+00:00', 'SYSTEM'))",
              mysql_locks.SYS_VIEW["blocks"]),
}


def _parse_app_context(text: str) -> dict[str, str]:
    """Split the ``context_info`` convention into fields, without insisting on it.

    Any application may put anything in ``context_info``; only Dynamics AX is known to use this
    shape here. So the raw text is always returned and the parsed fields are best-effort — a
    caller that guessed wrong gets empty strings, not a wrong user id.
    """
    raw = str(text or "").strip()
    if not raw:
        return {"app_user": "", "app_session": "", "app_client_type": "", "app_context_raw": ""}
    parts = raw.split()
    session = parts[1] if len(parts) > 1 and parts[1].isdigit() else ""
    return {
        "app_user": parts[0] if parts and not parts[0].isdigit() else "",
        "app_session": session,
        "app_client_type": parts[2] if len(parts) > 2 else "",
        "app_context_raw": raw,
    }


def _user_names(*, request: dict[str, Any], user_ids: list[str]) -> dict[str, str]:
    """Display names for the application user ids, when the connected database can supply them.

    A separate query rather than a join, because `USERINFO` is a Dynamics AX table: referencing it
    in the main statement would make the whole diagnostic fail to compile on every other database.
    A failure here costs the display name and nothing else.
    """
    if not user_ids:
        return {}
    quoted = ", ".join("'" + uid.replace("'", "''") + "'" for uid in sorted(set(user_ids)))
    lookup = dict(request)
    lookup["sql_text"] = f"SELECT ID, NAME FROM USERINFO WHERE ID IN ({quoted});"
    try:
        result = sql_run.run_sql(lookup)
    except Exception:  # noqa: BLE001 - not an AX database, no such table, or no rights to it.
        return {}
    return {str(row[0]): str(row[1] or "") for row in (result.get("rows") or [])}


def trace_sessions(request: Any) -> dict[str, Any]:
    """Every open transaction on the target, with whoever the application says is behind it.

    Request fields (a JSON object, like every other ``common`` command):

    ``connection``        (required) the login, stated in full - this reads no configuration
    ``target``            what the answer calls the server (a label; nothing is looked up)
    ``database``          which database to report transaction log usage for (default: the login's)
    ``session_id``        trace exactly one SPID instead of scanning
    ``min_tran_seconds``  ignore transactions younger than this (default 60) - unless the session blocks another
    ``blocking_only``     only sessions that are blocking someone
    ``timeout_seconds`` — as ``run-sql``
    """
    if not isinstance(request, dict):
        raise SessionTraceError("The request must be a JSON object.")
    try:
        # Checked here, before any SQL is built: rules R09 - the login is the request's own.
        connection = sql_run.stated_connection(request, what="trace-session")
    except sql_run.SqlRunError as exc:
        raise SessionTraceError(str(exc)) from exc
    # Each engine's own views; one the module does not know is a sentence about the engine, before any SQL (run on
    # PostgreSQL, SQL Server's statement failed with a syntax error at "XML" - found 2026-11-11 through MCP).
    engine = normalize_db_type(str(connection.get("db_type") or "sqlserver"))
    if engine != "sqlserver" and engine not in _OTHER_ENGINES:
        raise SessionTraceError(f"trace-session reads SQL Server, PostgreSQL, Oracle and MySQL; this target is "
                                f"{engine}.")
    session_column, age, blocks = _FILTERS.get(engine, ("s.session_id", "DATEDIFF(second, at.transaction_begin_time, "
                                                                        "GETDATE())", _BLOCKS))

    # How MySQL is asked who waits behind whom depends on what it has: 8.0's view of `sys` holds up the others (lib.mysql_locks).
    waits: dict[str, str] = {}
    if engine == "mysql":
        asked = {key: value for key, value in request.items() if key in {"target", "connection", "database_name", "timeout_seconds"}}
        said = sql_run.run_sql({**asked, "sql_text": mysql_locks.HAS_DATA_LOCK_WAITS}).get("rows") or [[0]]
        waits = mysql_locks.WAITS_BY_KEY if mysql_locks.has_data_lock_waits(said[0][0]) else mysql_locks.SYS_VIEW
        blocks = waits["blocks"]

    filters = []
    session_id = request.get("session_id")
    try:
        # 0 means "no filter", not "SPID 0". Session ids 1-50 are SQL Server's own workers and 0 is
        # never a user session, so it is free as a sentinel — and a caller that has to pass
        # *something* (a Telegram command with one required argument, a shell wrapper) needs one.
        # Without it, `session_id: 0` silently matched nothing and read as "no long transactions".
        session_id = None if session_id in (None, "", 0, "0") else int(session_id)
    except (TypeError, ValueError):
        raise SessionTraceError(f"session_id must be a number, got {session_id!r}.") from None
    if session_id is not None:
        filters.append(f"AND {session_column} = {session_id}")
    else:
        try:
            min_age = int(request.get("min_tran_seconds", DEFAULT_MIN_TRAN_SECONDS))
        except (TypeError, ValueError):
            raise SessionTraceError("min_tran_seconds must be a number.") from None
        # A session that blocks another is listed whatever its age: a question of 2026-12-03 asked who
        # blocked whom 40 seconds after the head's UPDATE, and this answered "no open transaction older than the
        # threshold" with the head holding two sessions - the agent went on to write the DMV queries by hand.
        filters.append(f"AND ({age} >= {min_age} OR {blocks})")
    if request.get("blocking_only"):
        filters.append(f"AND {blocks}")

    run_request = {
        key: value for key, value in request.items()
        if key in {"target", "connection", "database_name", "timeout_seconds"}
    }
    statement = _OTHER_ENGINES.get(engine, _TRACE_SQL)
    run_request["sql_text"] = statement.format(filters="\n  ".join(filters), **{name: text for name, text in waits.items() if name != "blocks"})
    result = sql_run.run_sql(run_request)

    columns = [str(name) for name in (result.get("columns") or [])]
    sessions: list[dict[str, Any]] = []
    for row in result.get("rows") or []:
        # Oracle answers its aliases upper-case.
        record = {columns[i].lower(): row[i] for i in range(min(len(columns), len(row)))}
        if engine == "sqlserver":
            record.update(_parse_app_context(record.pop("app_context", "")))
        sessions.append(record)

    if engine == "sqlserver":
        names = _user_names(request=run_request,
                            user_ids=[str(s["app_user"]) for s in sessions if s.get("app_user")])
        for record in sessions:
            record["app_user_name"] = names.get(str(record.get("app_user") or ""), "")

    # One row per *transaction*, not per session: `sys.dm_tran_session_transactions` returns a row
    # for each, and a session with nested transactions legitimately appears more than once (SPID 135
    # did, live, with two). Counting them as sessions would have reported "2 sessions" for one.
    return {
        "ok": True,
        "db_type": engine,
        "server_id": result.get("server_id", ""),
        "database_name": result.get("database_name", ""),
        "transaction_count": len(sessions),
        "session_count": len({record.get("session_id") for record in sessions}),
        "sessions": [_json_safe(record) for record in sessions],
    }


def _json_safe(record: dict[str, Any]) -> dict[str, Any]:
    """Driver values (datetime, Decimal) rendered as strings, so the response serializes."""
    out: dict[str, Any] = {}
    for key, value in record.items():
        if value is None or isinstance(value, (str, int, float, bool)):
            out[key] = value
        else:
            out[key] = str(value)
    return out


def describe(session: dict[str, Any]) -> str:
    """One operator-readable line per session — what a Telegram message or a log quotes."""
    who = str(session.get("app_user") or "")
    name = str(session.get("app_user_name") or "")
    if who and name:
        who = f"{who} ({name})"
    age = session.get("tran_age_seconds")
    minutes = f"{int(age) // 60}m" if isinstance(age, int) else "?"
    blocked = session.get("blocked_session_ids") or ""
    parts = [
        f"spid={session.get('session_id')}",
        f"app_user={who or 'unknown'}",
        f"app_session={session.get('app_session') or '-'}",
        f"tran_age={minutes}",
        f"began={session.get('transaction_begin_time')}",
        f"log_bytes={session.get('log_bytes_used')}",
        f"locks={session.get('locks_held')}",
        f"status={session.get('session_status')}/{session.get('request_status') or 'no-request'}",
        f"via={session.get('client_host')}@{session.get('client_net_address')}",
    ]
    if blocked:
        parts.append(f"blocking={blocked}")
    return ", ".join(parts)
