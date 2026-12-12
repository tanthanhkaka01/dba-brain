"""The store's own sessions, each named by the dbabrain process behind it, and a way to stop one (G-11, 2.1).

2026-12-08 04:41-04:56Z four metrics passes hung on the store and every metric stopped. They were stopped by PID
on the worker, by hand: ``store-query`` refuses ``pg_cancel_backend`` (read-only, rightly), and every session
of every process connected as the same ``application_name``, so nothing on the store said which backend was
which pass. Now each connection says ``<application_name>:<app>:<pid>`` - the app it runs and its process -
and ``db.cli store-sessions`` lists them beside the running ``job_runs`` (whose ``metadata_json.pid`` is the
daemon's child), ``db.cli cancel-session`` stops one by its backend pid with a typed ``yes``.

Only a session of dbabrain itself can be stopped here: one whose ``application_name`` begins with this
store's own. Somebody else's connection to the store (a person's psql, a backup tool) is listed and never
touched.
"""

from __future__ import annotations

import os
import sys
from typing import Any

#: PostgreSQL keeps 63 bytes of an application_name and cuts the rest without a word.
_NAME_BYTES = 63


def process_app() -> str:
    """The dbabrain app this process runs - ``metrics`` for ``python -m dbabrain.metrics.cli`` - else the
    script's own name."""
    spec = getattr(sys.modules.get("__main__"), "__spec__", None)
    name = str(getattr(spec, "name", "") or "")
    parts = name.split(".")
    if len(parts) >= 2 and parts[0] == "dbabrain":
        return parts[1]
    script = os.path.basename(str(sys.argv[0] if sys.argv else "") or "python")
    return script.rsplit(".", 1)[0] or "python"


def session_name(base: str, *, app: str | None = None, pid: int | None = None) -> str:
    """``<base>:<app>:<pid>`` within PostgreSQL's 63 bytes - the base kept whole, so a prefix match on it
    (``migrate-types`` finding the store's writers) still finds every session."""
    base = str(base or "dbabrain")
    text = f"{base}:{app or process_app()}:{pid if pid is not None else os.getpid()}"
    return text.encode("utf-8")[:_NAME_BYTES].decode("utf-8", "ignore")


def parse_session_name(name: str, base: str) -> dict[str, Any]:
    """``{ours, app, process_pid}`` read back from an application_name."""
    name, base = str(name or ""), str(base or "dbabrain")
    if not name.startswith(base):
        return {"ours": False, "app": "", "process_pid": None}
    parts = name[len(base):].lstrip(":").split(":")
    pid = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
    return {"ours": True, "app": parts[0] if parts and parts[0] else "", "process_pid": pid}


_SESSIONS_SQL = (
    "SELECT pid, application_name, coalesce(client_addr::text, 'local') AS client, state, "
    "coalesce(wait_event_type, '') AS wait_type, coalesce(wait_event, '') AS wait_event, "
    "to_char(xact_start AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"') AS xact_start, "
    "to_char(query_start AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"') AS query_start, "
    "coalesce(extract(epoch FROM (now() - query_start))::bigint, 0) AS query_seconds, "
    "left(coalesce(query, ''), 300) AS query "
    "FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid() "
    "AND backend_type = 'client backend' ORDER BY query_start NULLS LAST"
)


def store_sessions(conn: Any, *, base: str, running_jobs: list[dict[str, Any]] | None = None
                   ) -> list[dict[str, Any]]:
    """Every client session on the store's database but this one, each with what dbabrain process it is and,
    where its process is a running job's, that job."""
    by_pid = {}
    for job in running_jobs or []:
        pid = job.get("pid")
        if isinstance(pid, int):
            by_pid[pid] = job
    sessions = []
    for row in conn.execute(_SESSIONS_SQL).fetchall():
        item = dict(row)
        item.update(parse_session_name(item.get("application_name"), base))
        job = by_pid.get(item.get("process_pid"))
        item["job"] = ({"log_id": job.get("log_id"), "job_code": job.get("job_code"),
                        "started_at": job.get("started_at")} if job else None)
        sessions.append(item)
    return sessions


def running_jobs(conn: Any) -> list[dict[str, Any]]:
    """The ``job_runs`` rows still running, with the daemon child's pid from their metadata."""
    import json

    jobs = []
    for row in conn.execute("SELECT log_id, job_code, started_at, metadata_json FROM job_runs "
                            "WHERE lower(status) = 'running' ORDER BY log_id").fetchall():
        meta = row["metadata_json"]
        if isinstance(meta, str):
            try:
                meta = json.loads(meta or "{}")
            except ValueError:
                meta = {}
        pid = (meta or {}).get("pid") if isinstance(meta, dict) else None
        jobs.append({"log_id": row["log_id"], "job_code": row["job_code"], "started_at": str(row["started_at"] or ""),
                     "pid": int(pid) if isinstance(pid, (int, str)) and str(pid).isdigit() else None})
    return jobs


class SessionRefused(LookupError):
    """A backend pid that is not one of dbabrain's own sessions on this store."""


def stop_session(conn: Any, backend_pid: int, *, base: str, terminate: bool = False) -> dict[str, Any]:
    """Cancel (or terminate) one of dbabrain's own sessions by its backend pid; refused for any other."""
    row = conn.execute("SELECT pid, application_name, state, left(coalesce(query, ''), 300) AS query "
                       "FROM pg_stat_activity WHERE pid = ? AND datname = current_database()",
                       (int(backend_pid),)).fetchone()
    if row is None:
        raise SessionRefused(f"no session with backend pid {backend_pid} on this store's database")
    named = parse_session_name(row["application_name"], base)
    if not named["ours"]:
        raise SessionRefused(f"backend pid {backend_pid} is {row['application_name']!r}, not a dbabrain session "
                             f"(its name does not begin with {base!r}): not stopped here")
    function = "pg_terminate_backend" if terminate else "pg_cancel_backend"
    done = conn.execute(f"SELECT {function}(?) AS done", (int(backend_pid),)).fetchone()
    return {"backend_pid": int(backend_pid), "application_name": row["application_name"], "app": named["app"],
            "process_pid": named["process_pid"], "query": row["query"], "action": function,
            "signalled": bool(done["done"]) if done is not None else False}


__all__ = ["SessionRefused", "parse_session_name", "process_app", "running_jobs", "session_name", "stop_session",
           "store_sessions"]
