"""``run-sqlcmd`` — one script, run by the engine's own client where the database is: ``sqlcmd``,
``psql``, ``mysql`` or ``sqlplus`` (MCP: ``run-sql-script``).

Plumbing only: :mod:`dbabrain.common.sqlcmd_run` does the work, :mod:`dbabrain.lib.response` shapes
the answer. The SMB restore's statements run through here since 0.23.0 (1.38); the app decides
what to run and what the answer means.

**stdin only**, like ``secret-set``: the request carries a SQL password and a host password.
"""

from __future__ import annotations

import sys
from typing import Any

from dbabrain.lib import response

OPERATION = "run-sqlcmd"

USAGE = """\
Usage: <request> | python -m dbabrain.common.cli run-sqlcmd -

Run ONE script with the engine's own client where the database is. Reads no config - every
value is resolved. SQL Server (the default) runs sqlcmd -b -Q:

  {"sql": "RESTORE DATABASE [APPDB] FROM DISK = N'/import/APPDB_FULL.bak' WITH NORECOVERY, STATS = 10",
   "instance": "localhost,1433",        // -S, as the host running sqlcmd sees it
   "sqlcmd_path": "sqlcmd",
   "container": "MSSQL_1433",           // optional: run the container's own sqlcmd (docker exec)
                                        // on a host with none; ssh / local only
   "username": "sa", "password": "...", // a SQL login; give neither for -E
   "login_timeout_seconds": 30, "query_timeout_seconds": 0,
   "timeout_seconds": 0,                // the whole run; 0 = none
   "via": "ssh",                        // local | ssh | winrm
   "host": {"host": "192.0.2.249", "port": 22, "username": "labuser", "password": "...",
            "open_timeout_seconds": 30}}   // ssh / winrm only

PostgreSQL, MySQL and Oracle (ORD 516, E9) take the script on stdin and stop at its first error:

  {"db_type": "postgresql",             // postgresql | mysql | oracle
   "sql": "CREATE TABLE t (id int);\nINSERT INTO t VALUES (1);",
   "instance": "127.0.0.1:5432",        // host[:port]; Oracle: host:port/service. Empty = local
   "database_name": "app",              // PostgreSQL, MySQL
   "client_path": "psql",               // default psql | mysql | sqlplus
   "container": "pg16",                 // optional: the container's own client (docker exec -i)
   "username": "app", "password": "...",  // Oracle: neither = / AS SYSDBA
   "role": "SYSDBA",                    // Oracle only
   "timeout_seconds": 0, "via": "ssh", "host": {...}}
  psql -X -v ON_ERROR_STOP=1 -f -; mysql --batch; sqlplus -S -L /nolog under WHENEVER SQLERROR
  EXIT FAILURE, its CONNECT the script's first line. A password is never a word on a command line.

Progress (every stdout line) goes to stderr as it arrives; the answer is
data: {"via", "exit_code", "stdout", "stderr", "timed_out", "duration_ms"}.
A non-zero exit is an answer, not a failure of this command - the caller decides what it means.
"""


def run(argv: list[str], *, read_request: Any) -> int:
    if argv and argv[0] in {"-h", "--help"}:
        print(USAGE)
        return 0
    if not argv or argv[0] != "-":
        print(USAGE, file=sys.stderr)
        return response.emit(response.fail(
            OPERATION, "the request must arrive on stdin (-): it carries a SQL password and a host "
                       "password, which inline are visible on the command line"))
    request, code = read_request("-", USAGE)
    if request is None:
        return code

    from dbabrain.common.hostcmd import HostCommandError
    from dbabrain.common.sqlcmd_run import SqlcmdRunError, run_sqlcmd
    from dbabrain.lib.ssh_errors import SshError

    try:
        data = run_sqlcmd(request)
    except (SqlcmdRunError, HostCommandError, SshError, OSError) as exc:
        return response.emit(response.fail(OPERATION, str(exc)))
    except Exception as exc:  # noqa: BLE001 - the caller parses an answer; a traceback is none
        return response.emit(response.fail(OPERATION, f"{type(exc).__name__}: {exc}"))
    from dbabrain.common.sqlcmd_run import CLIENT, engine_of

    state = ("timed out" if data["timed_out"] else f"exit {data['exit_code']}")
    client = CLIENT[engine_of(request)]
    return response.emit(response.ok(OPERATION, message=f"{client} via {data['via']}: {state}",
                                     data=data, metrics={"duration_ms": data["duration_ms"]}))
