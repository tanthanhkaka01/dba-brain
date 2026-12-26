"""``run-sql`` on the database's own host: in there over SSH or WinRM (or into its container), the SQL
run by the engine's own client, the rows read back in ``run-sql``'s shape (``sql_access.method``
``"host"``).

**Why it exists.** ``run-sql`` opened a driver from the node, so it always needed a database login
with a password: SQL Server's Windows authentication and Oracle's ``/ AS SYSDBA`` - how a DBA signs
in on the machine itself - could not be used, and a database whose port the node cannot reach could
not be read at all. ``run-sql-script`` (``run-sqlcmd``) could reach both, but it answers with the
client's printed text. This is the third way: the host's login (the request's ``access``, filled
from the instance's ``cmd_access``) and the host's client, with rows.

**What runs, per engine**

- **SQL Server** - on a Windows host over WinRM, ``System.Data.SqlClient`` with Windows authentication -
  the WinRM session's account - at ``localhost,<port>``: :func:`dbabrain.common.hostsql.batches_script`,
  the reading a restore already makes as the host's OS account, with the batches in one
  transaction. Values come back typed, as a driver gives them. ``login: "os"`` only: a SQL login takes
  the direct path.
- **Oracle** - ``sqlplus -S -L /nolog``, ``CONNECT / AS SYSDBA`` (or ``role``) for ``login: "os"``,
  else the login over the host's own listener. ``SET MARKUP CSV ON`` (sqlplus 12.2 and later), dates
  in ISO formats.
- **PostgreSQL** - ``psql --csv`` over the local socket for ``login: "os"`` (peer or trust, as the OS
  user - ``run_as`` names another), else over 127.0.0.1 with the password.
- **MySQL** - ``mysql --xml``: the auth socket for ``login: "os"``, else over 127.0.0.1. XML because
  ``--batch`` prints NULL and the text ``'NULL'`` the same way.

Values from sqlplus, psql and mysql come back as **text** (numbers too) with NULL as null - the
client printed them; SQL Server's are typed.

**The transaction is the same promise as the direct path**: the batch is rolled back unless the
request says ``commit`` (or ``autocommit``); the first error stops the run and nothing is committed.
``affected_rows`` is counted only on SQL Server; it is 0 on the others.

**Not here:** ``params``, ``prelude`` and ``named_params`` - the clients bind nothing, and the request
is refused rather than run with the values missing, as the 8i bridge refuses it.

**The SQL never reaches the client as the client's own commands.** psql runs ``\\!``, sqlplus ``HOST``
(and any line opening with ``#`` inside a statement), mysql ``system`` - a shell on the host, from a
request that asked to run SQL. So psql gets each statement in its own ``-c``, which it sends to the
server whole - unless its first character is a backslash, and such a statement is refused; mysql is
started with ``--binary-mode``, in which it takes no command of its own from a pipe but ``delimiter`` and
``charset``; and sqlplus's and mysql's text is read first, a statement the client would take as its own
command refused (:func:`check_client_text`).
``client_path`` must name the engine's client.

**No password is a word on a command line.** psql's and mysql's travel in ``PGPASSWORD`` /
``MYSQL_PWD`` - read from stdin's first line over SSH, set in the environment here, passed by name
into a container; sqlplus's ``CONNECT`` and SqlClient's connection string are in the script, which
travels on stdin; SQL Server's signs in as Windows and has no password at all.
"""

from __future__ import annotations

import re
import shlex
import time
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field
from typing import Any

from dbabrain.lib import errors, pg_names
from dbabrain.lib.read_only_sql import READ_ONLY_TRANSACTION

#: How the SQL signs in: as the host's operating-system user, or with the connection's database login.
LOGINS = ("os", "database")
#: The engine's client on the host.
CLIENT = {"sqlserver": "SqlClient", "postgresql": "psql", "mysql": "mysql", "oracle": "sqlplus"}
PASSWORD_ENVS = {"postgresql": "PGPASSWORD", "mysql": "MYSQL_PWD"}
ORACLE_ROLES = ("SYSDBA", "SYSOPER", "SYSBACKUP", "SYSDG", "SYSKM")

#: The line printed before each statement, so the client's output splits into one piece per result set.
SET_MARK = "DBABRAIN_SET"
#: What psql prints for NULL - its CSV prints NULL and '' alike otherwise.
NULL_MARK = "<DBABRAIN-NULL>"
#: The line the Windows script prints its client's exit code on (pypsrp reports only the error stream).
EXIT_MARK = "DBABRAIN_EXIT="
#: sqlplus's page: the heading is printed again after this many rows, and a repeat is dropped.
ORACLE_PAGESIZE = 50000
#: psql's statements are words on its command line: the most a Windows command line carries, and a
#: bound that keeps a Linux one well under its own.
PSQL_TEXT_LIMIT = {"winrm": 30000, "ssh": 100000, "local": 100000}

#: The words a statement may open with in sqlplus - SQL and PL/SQL. Anything else is a SQL*Plus command (HOST, @,
#: START, SPOOL, CONNECT, SET ...) and is refused. Only words sqlplus itself knows: at one it does not know it
#: says so, drops that line, and reads the next as a command of its own (TABLE and VALUES were such words until
#: 2026-12-22).
ORACLE_SQL_WORDS = frozenset((
    "SELECT", "WITH", "INSERT", "UPDATE", "DELETE", "MERGE", "CREATE", "ALTER", "DROP", "TRUNCATE",
    "GRANT", "REVOKE", "BEGIN", "DECLARE", "CALL", "COMMENT", "ANALYZE", "EXPLAIN", "LOCK", "SAVEPOINT",
    "RENAME", "FLASHBACK", "PURGE", "AUDIT", "NOAUDIT", "ASSOCIATE", "DISASSOCIATE", "COMMIT", "ROLLBACK",
    "ADMINISTER"))
#: The mysql client's own commands, by their long names - read at the start of a line.
MYSQL_CLIENT_WORDS = frozenset((
    "SYSTEM", "SOURCE", "PAGER", "NOPAGER", "TEE", "NOTEE", "CONNECT", "DELIMITER", "EDIT", "EGO", "GO",
    "HELP", "PRINT", "PROMPT", "QUIT", "EXIT", "REHASH", "STATUS", "WARNINGS", "NOWARNING", "CHARSET",
    "RESETCONNECTION", "QUERY_ATTRIBUTES", "SSL_SESSION_DATA_PRINT", "CLEAR"))


class HostSqlError(errors.RequestError):
    """The request cannot run through the host, or the client there failed - the message says which."""


@dataclass
class HostRun:
    """What one request becomes on the host: how it gets there, and what runs."""

    engine: str
    via: str
    login: str
    access: dict[str, Any]
    #: A command (argv for ``local``, a shell line for ``ssh``) or a PowerShell script (``winrm``).
    command: Any
    stdin: str | None = None
    env: dict[str, str] = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# The request
# --------------------------------------------------------------------------- #
def settings(sql_access: dict[str, Any], resolved: dict[str, Any]) -> dict[str, str]:
    """The ``sql_access`` fields this route reads, checked. ``login`` defaults by the connection: no
    username means the operating system's."""
    login = str(sql_access.get("login") or "").strip().lower() or (
        "database" if str(resolved.get("username") or "").strip() else "os")
    if login not in LOGINS:
        raise HostSqlError(f"sql_access.login must be os or database; got {login!r}.")
    role = str(sql_access.get("role") or "").strip().upper()
    if role and role not in ORACLE_ROLES:
        raise HostSqlError(f"sql_access.role must be one of {', '.join(ORACLE_ROLES)}; got {role!r}.")
    return {
        "login": login,
        "container": str(sql_access.get("container") or "").strip(),
        "run_as": str(sql_access.get("run_as") or "").strip(),
        "client_path": str(sql_access.get("client_path") or "").strip(),
        "oracle_sid": str(sql_access.get("oracle_sid") or "").strip(),
        "role": role,
    }


def via_of(access: dict[str, Any] | None, container: str) -> str:
    """``ssh`` / ``winrm`` from the host login, or ``local`` for a container on this machine."""
    method = str((access or {}).get("method") or "").strip().lower()
    if method in ("ssh", "winrm", "local"):
        return method
    if not method and container:
        return "local"
    raise HostSqlError(
        'sql_access.method "host" needs "access": the login of the host the database runs on (method ssh '
        "or winrm) - a node fills it from the instance's cmd_access - or a container on this machine "
        '(access {"method": "local"}).')


def _leading_comments_out(text: str) -> str:
    """``text`` without the comments and blank space it opens with."""
    rest = text.lstrip()
    while True:
        if rest.startswith("--"):
            rest = rest.partition("\n")[2].lstrip()
        elif rest.startswith("/*"):
            rest = rest.partition("*/")[2].lstrip()
        else:
            return rest


def _outside_quotes(text: str, quotes: str = "'\"`", *, escapes: bool = True, as_the_client: bool = False) -> str:
    """``text`` with every quoted string and comment blanked - what a client reads as its own syntax. ``escapes``: a
    backslash in a string takes the next character with it (MySQL as shipped; not under NO_BACKSLASH_ESCAPES).
    ``as_the_client``: comments as the mysql client knows them - ``--`` only before a blank, and ``/*!`` / ``/*+`` are none."""
    kept: list[str] = []
    i, size = 0, len(text)
    while i < size:
        char = text[i]
        if char in quotes:
            end = i + 1
            while end < size:
                if escapes and text[end] == "\\" and char != "`":
                    end += 2
                    continue
                if text[end] == char:
                    if end + 1 < size and text[end + 1] == char:
                        end += 2
                        continue
                    break
                end += 1
            kept.append(" " * (min(end, size - 1) - i + 1))
            i = end + 1
        elif (text.startswith("--", i) and not (as_the_client and text[i + 2:i + 3].strip())
              or char == "#" and quotes.endswith("`")):
            end = text.find("\n", i)
            end = size if end < 0 else end
            kept.append(" " * (end - i))
            i = end
        elif text.startswith("/*", i) and not (as_the_client and text[i + 2:i + 3] in ("!", "+")):
            end = text.find("*/", i + 2)
            end = size if end < 0 else end + 2
            kept.append(" " * (end - i))
            i = end
        else:
            kept.append(char)
            i += 1
    return "".join(kept)


def check_client_text(engine: str, part: str) -> None:
    """Refuse a statement the engine's client would read, in whole or in part, as its own command."""
    if engine == "oracle":
        first = _leading_comments_out(part).split(None, 1)
        word = first[0].upper().rstrip(";(") if first else ""
        if word not in ORACLE_SQL_WORDS:
            raise HostSqlError(
                f"through the host, sqlplus would read {word or 'this'!r} as its own command, not SQL: a statement "
                "opens with SQL or PL/SQL (SELECT, WITH, BEGIN, DECLARE, INSERT, CREATE ...).")
        for line in part.splitlines()[1:]:
            stripped = line.strip()
            if stripped in ("/", ".") or stripped.startswith("#"):
                raise HostSqlError(
                    f"through the host, sqlplus would read a line {stripped[:20]!r} inside the statement as its own "
                    "(a lone / or . ends it; # runs a SQL*Plus command). Write the statement without it.")
        return
    if engine == "postgresql":
        # psql takes a -c for its own command when the first character is a backslash, and for SQL whatever else is in it:
        # `\\! id` was a shell on the server's host for whoever may run SQL there, the stored password in its environment.
        if part.lstrip().startswith("\\"):
            raise HostSqlError("through the host, psql would read a statement that opens with a backslash as its own command "
                               "(\\! runs a shell), not SQL: write the statement without it.")
        return
    if engine == "mysql":
        if "\\" in part and any(mark in part for mark in ("--", "#", "/*")):
            # Where a comment begins is not one thing: `1--\\! id` and `/*! \\! id */` are comments to one reader and the
            # client's command to the other, and a quote in the one hides a backslash from the other.
            raise HostSqlError("through the host, a statement for the mysql client holds a backslash or what may open a comment "
                               "(--, #, /*), not both: the client may read the backslash as its own command (\\! runs a "
                               "shell). Take the comment out, or the backslash.")
        # Read both ways: the client asks the server how it takes a backslash, and a statement before this one may have
        # changed that (SET sql_mode = 'NO_BACKSLASH_ESCAPES') - what one reading takes for a string the other runs.
        for escapes, as_the_client in ((True, False), (False, False), (True, True), (False, True)):
            bare = _outside_quotes(part, escapes=escapes, as_the_client=as_the_client)
            if "\\" in bare:
                raise HostSqlError("through the host, the mysql client may read a backslash outside a string as its own "
                                   "command (\\! runs a shell): write the statement without it, and a quote inside a "
                                   "string doubled ('') rather than after a backslash.")
            for line in bare.splitlines():
                words = line.split(None, 1)
                if words and words[0].upper().rstrip(";") in MYSQL_CLIENT_WORDS:
                    raise HostSqlError(f"through the host, the mysql client would read {words[0]!r} as its own command, "
                                       "not SQL: write the statement without it.")


#: A pluggable database's (or CDB$ROOT's) name, as ALTER SESSION SET CONTAINER takes it unquoted.
ORACLE_CONTAINER = re.compile(r"[A-Za-z][A-Za-z0-9_$#]{0,127}")


def oracle_container(name: str) -> str:
    """``name`` when it is a container's name and nothing more - it is written into sqlplus's own script, where a line
    break would start a command of the client's (``HOST`` runs the operating system's)."""
    if not ORACLE_CONTAINER.fullmatch(name):
        raise HostSqlError(f"database_name {name[:60]!r} is not an Oracle container's name (a letter, then letters, digits, "
                           "_ $ #, 128 at most).")
    return name


def libpq_database(name: str) -> str:
    """psql's ``-d`` for this database, whatever its name: a connection string that states the name and nothing else.

    psql reads ``-d`` as a connection string when it looks like one, and what one says goes before the other options: a
    name ``host=elsewhere`` took the stored password to another machine."""
    quoted = name.replace("\\", "\\\\").replace("'", "\\'")
    return f"dbname='{quoted}'"


def _client_path(engine: str, path: str) -> str:
    """The client to start: the engine's own, wherever it is installed - never another program."""
    if not path:
        return CLIENT[engine]
    name = path.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if name not in (CLIENT[engine], CLIENT[engine] + ".exe"):
        raise HostSqlError(f"sql_access.client_path must name {CLIENT[engine]} (a full path to it is fine); "
                           f"got {path!r}.")
    return path


def statements(sql: str, engine: str) -> list[str]:
    """The statements to run, one result set each - the same split the direct path makes."""
    from dbabrain.common.sql_run import split_batches_for

    parts = [text for text in (batch.strip() for batch in split_batches_for(sql, engine)) if text]
    if engine == "oracle":
        # A script's closing `/` is sqlplus's, and this adds its own.
        parts = [text[:-1].rstrip() if text.endswith("\n/") else text for text in parts]
    return [text for text in parts if text]


# --------------------------------------------------------------------------- #
# Building the run
# --------------------------------------------------------------------------- #
def plan(*, sql: str, resolved: dict[str, Any], access: dict[str, Any] | None, database: str = "",
         commit: bool = False, autocommit: bool = False, read_only: bool = False, timeout_seconds: int = 30,
         max_rows: int = 50000, login_names: bool = False) -> HostRun:
    """The run for one request: refused here, before anything starts, when it cannot be done."""
    engine = str(resolved.get("db_type") or "").strip().lower()
    if engine not in CLIENT:
        raise HostSqlError(f"sql_access.method host runs sqlserver, oracle, postgresql or mysql; got {engine!r}.")
    options = settings(dict(resolved.get("sql_access") or {}), resolved)
    via = via_of(access, options["container"])
    username = str(resolved.get("username") or "").strip()
    password = str(resolved.get("password") or "")
    if options["login"] == "database" and not (username and password):
        raise HostSqlError('sql_access.login "database" needs the connection\'s username and password; '
                           'login "os" signs in as the host\'s user.')
    if via == "winrm" and (options["container"] or options["run_as"]):
        raise HostSqlError("container and run_as are for a Linux host (via ssh) or this machine; a Windows "
                           "host runs its own client as the WinRM login.")
    if options["run_as"] and not options["container"] and options["login"] == "database" \
            and engine in PASSWORD_ENVS:
        # sudo resets the environment, so the password variable would not reach the client.
        raise HostSqlError(f"run_as goes with login os on {engine} (sudo drops {PASSWORD_ENVS[engine]}); "
                           "with a database login leave run_as out.")
    parts = statements(sql, engine)
    if not parts:
        raise HostSqlError("sql is required.")
    for part in parts:
        check_client_text(engine, part)
    if engine == "sqlserver":
        if via != "winrm":
            raise HostSqlError("SQL Server through its host runs on Windows, over WinRM (SqlClient there); "
                               "for a Linux SQL Server use the direct path or run-sqlcmd.")
        if options["login"] != "os":
            raise HostSqlError("SQL Server through its host signs in as Windows (login os); with a SQL login "
                               "use the direct path.")
        from dbabrain.common import hostsql

        return HostRun(engine, via, options["login"], dict(access or {}), hostsql.batches_script(
            parts, port=int(resolved.get("port") or 1433),
            database=database or str(resolved.get("database_name") or "") or "master",
            end="none" if autocommit else "commit" if commit else "rollback", max_rows=max_rows,
            statement_timeout_seconds=int(timeout_seconds or 0)))
    words, env = _client(engine, resolved, options, database=database)
    if engine == "postgresql" and not login_names:
        # SQL of dbabrain's own: its bare names are the server's (db_connect.connect_engine says why).
        env = {**env, "PGOPTIONS": pg_names.PGOPTIONS}
    if engine == "postgresql":
        commands = _psql_commands(parts, commit=commit, autocommit=autocommit, read_only=read_only)
        if sum(len(item) for item in commands) > PSQL_TEXT_LIMIT[via]:
            raise HostSqlError(
                f"the SQL is longer than psql takes on a command line over {via} ({PSQL_TEXT_LIMIT[via]} "
                "characters); use the direct path, or run-sql-script for a script.")
        words, script = [*words, *commands], ""
    else:
        script = _script(engine, parts, resolved, options, database=database, commit=commit,
                         autocommit=autocommit, read_only=read_only)
    variable = PASSWORD_ENVS.get(engine)
    secret = {variable: password} if variable and options["login"] == "database" else {}
    if via == "winrm":
        return HostRun(engine, via, options["login"], dict(access or {}),
                       _windows_script(words, {**env, **secret}, script))
    if via == "ssh":
        reads = f"IFS= read -r {variable}; export {variable}; " if secret else ""
        line = reads + " ".join(shlex.quote(word) for word in _wrapped(words, env, options, secret))
        return HostRun(engine, via, options["login"], dict(access or {}), line,
                       stdin=((f"{password}\n" if secret else "") + script) or None)
    return HostRun(engine, via, options["login"], {"method": "local"},
                   _wrapped(words, env, options, secret), stdin=script or None, env=secret)


def _wrapped(words: list[str], env: dict[str, str], options: dict[str, str],
             secret: dict[str, str]) -> list[str]:
    """The client as the host starts it: in the container, or as ``run_as``, with its settings.

    ``env`` holds no secret - it is a word here. A password variable passes into a container by name
    (``-e NAME``): its value is in docker's environment, not its argv.
    """
    if options["container"]:
        head = ["docker", "exec", "-i"]
        head += ["-u", options["run_as"]] if options["run_as"] else []
        for name in secret:
            head += ["-e", name]
        for name, value in env.items():
            head += ["-e", f"{name}={value}"]
        return [*head, options["container"], *words]
    settings_words = ["env", *(f"{name}={value}" for name, value in env.items())] if env else []
    if options["run_as"]:
        # -i: the user's login shell, so ORACLE_HOME and PATH are what that user has; -n: never a prompt.
        return ["sudo", "-n", "-i", "-u", options["run_as"], *settings_words, *words]
    return [*settings_words, *words]


def _client(engine: str, resolved: dict[str, Any], options: dict[str, str], *,
            database: str) -> tuple[list[str], dict[str, str]]:
    """The client's words and the settings it needs in its environment (none of them a secret)."""
    path = _client_path(engine, options["client_path"])
    by_password = options["login"] == "database"
    port = str(resolved.get("port") or "").strip()
    username = str(resolved.get("username") or "").strip()
    if engine == "postgresql":
        name = database or str(resolved.get("database_name") or "") or "postgres"
        # -X: no ~/.psqlrc; -q: no command tags among the rows. The statements follow, each its own -c.
        words = [path, "-X", "-q", "-v", "ON_ERROR_STOP=1", "--csv", "-P", f"null={NULL_MARK}"]
        if by_password:
            words += ["-h", "127.0.0.1", *(["-p", port] if port else []), "-U", username]
        return [*words, "-d", libpq_database(name)], {}
    if engine == "mysql":
        name = database or str(resolved.get("database_name") or "")
        # --binary-mode: read from a pipe, the client then takes no command of its own but `delimiter` and `charset`.
        words = [path, "--binary-mode", "--xml", "--default-character-set=utf8mb4"]
        if by_password:
            words += ["-h", "127.0.0.1", *(["-P", port] if port else []), "--protocol=TCP", "-u", username]
        return [*words, *([f"--database={name}"] if name else [])], {}
    env = {"NLS_LANG": "AMERICAN_AMERICA.AL32UTF8"}
    if options["oracle_sid"]:
        env["ORACLE_SID"] = options["oracle_sid"]
    return [path, "-S", "-L", "/nolog"], env


def _oracle_connect(resolved: dict[str, Any], options: dict[str, str]) -> str:
    role = options["role"] or (str(resolved.get("credential_role") or "").strip().upper()
                               if str(resolved.get("credential_role") or "").strip().upper() in ORACLE_ROLES else "")
    if options["login"] == "os":
        return f"CONNECT / AS {role or 'SYSDBA'}"
    password = str(resolved.get("password") or "")
    if '"' in password or "\n" in password:
        raise HostSqlError("an Oracle password with a double quote or a line break cannot be given to sqlplus.")
    service = str(resolved.get("service_name") or resolved.get("database_name") or "").strip()
    if not service:
        raise HostSqlError("an Oracle database login through the host needs the connection's service_name.")
    port = str(resolved.get("port") or "1521").strip()
    return (f'CONNECT {resolved["username"]}/"{password}"@//127.0.0.1:{port}/{service}'
            + (f" AS {role}" if role else ""))


def _psql_commands(parts: list[str], *, commit: bool, autocommit: bool, read_only: bool = False) -> list[str]:
    """psql's ``-c`` words: a marker before each statement, in one transaction.

    A ``-c`` holding SQL is sent to the server as one request - psql reads no meta-command in it,
    which is why the statements travel this way and not on stdin. One that **opens** with a backslash is a
    meta-command, as the marker's is: :func:`check_client_text` refuses a statement that does."""
    words: list[str] = [] if autocommit else ["-c", "BEGIN"]
    if read_only:
        words += ["-c", READ_ONLY_TRANSACTION["postgresql"]]
    for part in parts:
        words += ["-c", f"\\echo {SET_MARK}", "-c", part.rstrip().rstrip(";")]
    return [*words, "-c", "COMMIT" if commit or autocommit else "ROLLBACK"]


def _script(engine: str, parts: list[str], resolved: dict[str, Any], options: dict[str, str], *,
            database: str, commit: bool, autocommit: bool, read_only: bool = False) -> str:
    """What sqlplus or mysql reads on stdin: the statements, in one transaction."""
    end = "COMMIT" if commit or autocommit else "ROLLBACK"
    if engine == "mysql":
        # --xml prints one document per result set, so no marker is needed between them.
        body = "".join(f"{part.rstrip().rstrip(';')};\n" for part in parts)
        opens = f"{READ_ONLY_TRANSACTION[engine]};\n" if read_only else ""
        return ("SET autocommit = 1;\n" if autocommit else "SET autocommit = 0;\n") + opens + body + f"{end};\n"
    lines = [
        "WHENEVER OSERROR EXIT FAILURE",
        "WHENEVER SQLERROR EXIT FAILURE ROLLBACK",
        "SET FEEDBACK OFF",
        _oracle_connect(resolved, options),
    ]
    if options["login"] == "os" and database:
        # / AS SYSDBA lands in the root container; the request's database is the PDB to read.
        lines.append(f"ALTER SESSION SET CONTAINER = {oracle_container(database)};")
    lines += [
        "ALTER SESSION SET NLS_DATE_FORMAT = 'YYYY-MM-DD\"T\"HH24:MI:SS';",
        "ALTER SESSION SET NLS_TIMESTAMP_FORMAT = 'YYYY-MM-DD\"T\"HH24:MI:SS.FF';",
        "ALTER SESSION SET NLS_TIMESTAMP_TZ_FORMAT = 'YYYY-MM-DD\"T\"HH24:MI:SS.FFTZH:TZM';",
        "ALTER SESSION SET NLS_NUMERIC_CHARACTERS = '.,';",
        "SET MARKUP CSV ON QUOTE ON",
        f"SET PAGESIZE {ORACLE_PAGESIZE}",
        "SET LINESIZE 32767",
        "SET LONG 2000000",
        "SET LONGCHUNKSIZE 2000000",
        "SET HEADING ON",
        "SET ECHO OFF",
        "SET VERIFY OFF",
        "SET SERVEROUTPUT OFF",
        "SET DEFINE OFF",
        # A blank line inside a statement must not end it, and a `;` or a lone `.` must not run or end
        # it early: each statement ends at its own `/` below.
        "SET SQLBLANKLINES ON",
        # Kept at '#' - it cannot be switched off - and a statement line opening with it is refused.
        "SET SQLPREFIX #",
        "SET SQLTERMINATOR OFF",
        "SET BLOCKTERMINATOR OFF",
        *(["SET AUTOCOMMIT ON"] if autocommit else []),
    ]
    for part in parts:
        lines += [f"PROMPT {SET_MARK}", part.rstrip(), "/"]
    lines.append(f"EXIT {end}")
    return "\n".join(lines) + "\n"


def _windows_script(words: list[str], env: dict[str, str], script: str) -> str:
    """PowerShell for sqlplus, psql or mysql on a Windows host: the script piped in as UTF-8."""
    from dbabrain.lib.powershell import quote_powershell

    return "\n".join([
        "$OutputEncoding = New-Object System.Text.UTF8Encoding $false",
        "try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch {}",
        *(f"$env:{name} = {quote_powershell(value)}" for name, value in env.items()),
        f"$Script = {quote_powershell(script)}",
        f"$Client = {quote_powershell(words[0])}",
        f"$ClientArgs = @({', '.join(quote_powershell(word) for word in words[1:])})",
        "$Script | & $Client @ClientArgs 2>&1 | ForEach-Object { \"$_\" }",
        f'Write-Output "{EXIT_MARK}$LASTEXITCODE"',
    ])


# --------------------------------------------------------------------------- #
# Running it
# --------------------------------------------------------------------------- #
def execute(run: HostRun, *, timeout_seconds: int) -> dict[str, Any]:
    """``{"exit_code", "stdout", "stderr", "timed_out"}`` from the host. Could not run at all raises."""
    from dbabrain.common import remote_exec

    # The statement budget, plus room to sign in to the host and start the client.
    budget = int(timeout_seconds or 0) + 60 if timeout_seconds else None
    try:
        with remote_exec.open_session(run.access) as session:
            if run.via == "winrm":
                result = session.run_script(run.command, timeout_seconds=budget)
            else:
                result = session.run(run.command, timeout_seconds=budget, env=run.env or None,
                                     stdin=run.stdin)
    except remote_exec.RemoteCommandTimeoutError as exc:
        return {"exit_code": None, "stdout": exc.stdout or "", "stderr": exc.stderr or "", "timed_out": True}
    except remote_exec.RemoteExecError as exc:
        raise HostSqlError(f"could not reach the host ({run.via}): {exc}") from exc
    stdout = result.stdout or ""
    code = result.exit_code
    if run.via == "winrm" and run.engine != "sqlserver":
        code, stdout = _exit_code(stdout, code)
    return {"exit_code": code, "stdout": stdout, "stderr": result.stderr or "", "timed_out": False}


def _exit_code(stdout: str, fallback: Any) -> tuple[Any, str]:
    kept: list[str] = []
    code = fallback
    for line in stdout.splitlines(keepends=True):
        if line.strip().startswith(EXIT_MARK):
            value = line.strip()[len(EXIT_MARK):].strip()
            code = int(value) if value.lstrip("-").isdigit() else code
            continue
        kept.append(line)
    return code, "".join(kept)


def run(*, sql: str, resolved: dict[str, Any], access: dict[str, Any] | None, database: str = "",
        commit: bool = False, autocommit: bool = False, read_only: bool = False, timeout_seconds: int = 30, max_rows: int = 50000,
        capture_all: bool = False, max_result_sets: int = 20, login_names: bool = False) -> dict[str, Any]:
    """Run on the host and answer ``result_sets``, ``affected_rows``, ``committed``, ``via``, ``login``,
    ``client`` and (SQL Server) ``login_name``. A failed run raises with the client's own words."""
    started = time.monotonic()
    host_run = plan(sql=sql, resolved=resolved, access=access, database=database, commit=commit,
                    autocommit=autocommit, read_only=read_only, timeout_seconds=timeout_seconds, max_rows=max_rows,
                    login_names=login_names)
    outcome = execute(host_run, timeout_seconds=timeout_seconds)
    if outcome["timed_out"]:
        raise HostSqlError(
            f"the run on the host passed timeout_seconds={timeout_seconds} and was cut off; the client's "
            "transaction ends with its session, so nothing was committed unless autocommit was asked for.")
    answer = read_answer(host_run.engine, outcome, max_rows=max_rows)
    answer.update(via=host_run.via, login=host_run.login, client=CLIENT[host_run.engine],
                  duration_ms=int((time.monotonic() - started) * 1000))
    sets = answer["result_sets"]
    keep = (None if not max_result_sets else int(max_result_sets)) if capture_all else 1
    answer["result_sets_truncated"] = bool(capture_all and keep is not None and len(sets) > keep)
    answer["result_sets"] = sets if keep is None else sets[:keep]
    return answer


def read_answer(engine: str, outcome: dict[str, Any], *, max_rows: int) -> dict[str, Any]:
    """The client's output as ``result_sets`` - or the client's error, raised."""
    stdout, stderr, code = outcome["stdout"], outcome["stderr"], outcome["exit_code"]
    if engine == "sqlserver":
        return _sqlserver_answer(stdout, stderr)
    if code not in (0, None) or (code is None and stderr.strip()):
        raise HostSqlError(f"{CLIENT[engine]} on the host failed (exit {code}): {_error_text(engine, stdout, stderr)}")
    if engine == "mysql":
        sets = _mysql_sets(stdout)
    else:
        sets = _csv_sets(stdout, null_mark=NULL_MARK if engine == "postgresql" else None,
                         oracle=engine == "oracle")
    for item in sets:
        item["truncated"] = len(item["rows"]) > max_rows
        del item["rows"][max_rows:]
        item["row_count"] = len(item["rows"])
    return {"result_sets": sets, "affected_rows": 0, "committed": None, "login_name": ""}


def _error_text(engine: str, stdout: str, stderr: str) -> str:
    lines = [line.strip() for line in (stderr + "\n" + stdout).splitlines() if line.strip()]
    marks = ("ORA-", "SP2-", "ERROR", "FATAL", "psql:", "sudo:", "Error response from daemon", "OCI-")
    picked = [line for line in lines if any(mark in line for mark in marks)] or lines[-5:]
    return " | ".join(picked[:6])[:1500] or "no message"


def _sqlserver_answer(stdout: str, stderr: str) -> dict[str, Any]:
    from dbabrain.common import hostsql

    try:
        answer = hostsql.read_batches(stdout)
    except hostsql.HostSqlError as exc:
        raise HostSqlError(f"SQL failed on the host: {exc}"
                           + (f" ({_error_text('sqlserver', '', stderr)})" if stderr.strip() else "")) from exc
    sets = [{"columns": item["columns"], "rows": [list(row) for row in item["rows"]], "row_count": len(item["rows"]),
             "truncated": item["truncated"]} for item in answer["sets"]]
    return {"result_sets": sets, "affected_rows": answer["affected"],
            "committed": answer["ended"] == "commit" or not answer["ended"], "login_name": answer["login"]}


def csv_records(text: str) -> list[list[tuple[str, bool]]]:
    """CSV records as ``(value, was_quoted)`` - quoting is how sqlplus tells NULL from text."""
    records: list[list[tuple[str, bool]]] = []
    record: list[tuple[str, bool]] = []
    value: list[str] = []
    quoted = in_quotes = started = False
    i, size = 0, len(text)
    while i < size:
        char = text[i]
        if in_quotes:
            if char == '"':
                if i + 1 < size and text[i + 1] == '"':
                    value.append('"')
                    i += 1
                else:
                    in_quotes = False
            else:
                value.append(char)
        elif char == '"' and not value:
            in_quotes = quoted = started = True
        elif char == ",":
            record.append(("".join(value), quoted))
            value, quoted, started = [], False, True
        elif char in "\r\n":
            if char == "\r" and i + 1 < size and text[i + 1] == "\n":
                i += 1
            record.append(("".join(value), quoted))
            records.append(record)
            record, value, quoted, started = [], [], False, False
        else:
            value.append(char)
            started = True
        i += 1
    if started or value or record:
        record.append(("".join(value), quoted))
        records.append(record)
    return records


def _csv_sets(stdout: str, *, null_mark: str | None, oracle: bool) -> list[dict[str, Any]]:
    """psql's or sqlplus's CSV, split at the marker printed before each statement.

    A statement with no rows to show prints nothing after its marker - DDL, a block, and on sqlplus a
    query that found no rows - and gives no result set.
    """
    sets: list[dict[str, Any]] = []
    current: list[list[tuple[str, bool]]] | None = None
    pieces: list[list[list[tuple[str, bool]]]] = []
    for record in csv_records(stdout):
        if len(record) == 1 and record[0] == (SET_MARK, False):
            current = []
            pieces.append(current)
        elif current is not None:
            current.append(record)
    for piece in pieces:
        while piece and _blank(piece[0]):
            piece.pop(0)
        if not piece:
            continue
        header = piece[0]
        columns = [value for value, _ in header]
        rows = []
        for record in piece[1:]:
            if oracle and record == header:
                continue  # sqlplus prints the heading again after each page
            if _blank(record) and not (oracle and len(columns) == 1):
                # A blank line is noise - except sqlplus's one-column NULL, which is exactly that.
                continue
            rows.append([_value(value, quoted, null_mark=null_mark, oracle=oracle) for value, quoted in record])
        sets.append({"columns": columns, "rows": rows})
    return sets


def _blank(record: list[tuple[str, bool]]) -> bool:
    return len(record) == 1 and record[0] == ("", False)


def _value(value: str, quoted: bool, *, null_mark: str | None, oracle: bool) -> Any:
    if null_mark is not None:
        return None if value == null_mark and not quoted else value
    # sqlplus quotes text and prints NULL as nothing at all; an empty string is NULL in Oracle anyway.
    return None if oracle and not quoted and value == "" else value


def _mysql_sets(stdout: str) -> list[dict[str, Any]]:
    """mysql --xml: one document per result set, NULL marked ``xsi:nil``."""
    nil = "{http://www.w3.org/2001/XMLSchema-instance}nil"
    sets = []
    for chunk in stdout.split("<?xml")[1:]:
        text = "<?xml" + chunk
        end = text.rfind("</resultset>")
        if end < 0:
            if "<resultset" in text and text.rstrip().endswith("/>"):
                sets.append({"columns": [], "rows": []})
            continue
        root = ElementTree.fromstring(text[:end + len("</resultset>")].encode("utf-8"))
        columns: list[str] = []
        rows = []
        for row in root.findall("row"):
            fields = row.findall("field")
            if not columns:
                columns = [str(item.get("name") or "") for item in fields]
            rows.append([None if item.get(nil) == "true" else (item.text or "") for item in fields])
        sets.append({"columns": columns, "rows": rows})
    return sets
