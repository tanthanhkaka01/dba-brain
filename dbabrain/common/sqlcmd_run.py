"""Run one script with the engine's own client where the database is: here, on a Linux host over SSH,
or on a Windows host over WinRM - ``sqlcmd`` for SQL Server; ``psql``, ``mysql`` and ``sqlplus`` for
PostgreSQL, MySQL and Oracle (the MCP tool ``run-sql-script``).

The SMB restore - the nightly SQL Server restore from a backup share onto another instance - built
this command in the ``backup_restore`` app and ran it there too. Since 0.23.0 a restore runs
through ``common.cli``. The app still decides everything a restore decides - which files, which
statements, what an interruption means, when to retry - and this runs what it decided, with every
value in the request: the instance, the SQL login, the host login, the timeouts. It reads nothing.

**It builds the command; :mod:`remote_exec` runs it** (0.25.0). Until then this module had three
executors of its own - a local ``Popen``, its own SSH channel, a local PowerShell ``Invoke-Command``
- beside the one every other command uses. The rule: one way to run anything on a host.
The command line is unchanged: the same PATH for the Linux tools, the same ``-C -b`` and timeouts.

**Every stdout line is echoed to stderr as it arrives** (over WinRM, when the batch ends). A restore
runs for an hour, and ``sqlcmd`` reports ``NN percent processed`` as it goes; the caller streams
stderr to whoever is watching, and stdout of this process is the JSON answer.

**A timeout is an answer, not an error.** ``timed_out`` true, with what had been read, because the
caller must tell "the command never started" from "it started and was cut off" - a RESTORE LOG cut
off mid-way leaves a database whose state has to be inspected, not retried blindly.

**The other engines take the script on stdin** and stop at its first error, as ``sqlcmd -b`` does:
``psql -v ON_ERROR_STOP=1 -f -``, ``mysql --batch`` (which stops by itself), ``sqlplus -S -L /nolog``
under ``WHENEVER SQLERROR EXIT FAILURE``. stdin is also how a password travels: ``PGPASSWORD`` and
``MYSQL_PWD`` are read into the environment from its first line over SSH, as ``SQLCMDPASSWORD`` is;
``sqlplus`` reads no password variable, so its ``CONNECT`` is the script's first line - never a word
on a command line.
"""

from __future__ import annotations

from dbabrain.lib import errors
import shlex
import sys
import time
from typing import Any

VIA = ("local", "ssh", "winrm")

#: The engines and each one's client. SQL Server's is :data:`CONTAINER_SQLCMD` in a container.
ENGINES = ("sqlserver", "postgresql", "mysql", "oracle")
CLIENT = {"sqlserver": "sqlcmd", "postgresql": "psql", "mysql": "mysql", "oracle": "sqlplus"}
_ALIASES = {"mssql": "sqlserver", "postgres": "postgresql", "pg": "postgresql", "mariadb": "mysql"}

#: Where each client reads a password from. sqlplus has none: its CONNECT is on stdin.
PASSWORD_ENVS = {"sqlserver": "SQLCMDPASSWORD", "postgresql": "PGPASSWORD", "mysql": "MYSQL_PWD"}

#: Where the Microsoft tools install on Linux. `sqlcmd` is not on a login shell's PATH by default.
_LINUX_TOOL_PATH = "export PATH=$PATH:/opt/mssql-tools/bin:/opt/mssql-tools18/bin; "

#: `sqlcmd` inside Microsoft's SQL Server image, which does not put it on PATH either. A request
#: that names a `container` and leaves `sqlcmd_path` at the bare default means this one.
CONTAINER_SQLCMD = "/opt/mssql-tools18/bin/sqlcmd"


class SqlcmdRunError(errors.RequestError):
    """The request cannot be run as written."""


def _echo(line: str) -> None:
    print(line.rstrip("\n"), file=sys.stderr, flush=True)


#: sqlcmd reads the SQL login's password from this variable when there is no ``-P``. The password
#: was ``-P <password>`` on the command line - readable by every user on the host (``ps``,
#: /proc/<pid>/cmdline), and with ``container`` in ``docker exec``'s argv too.
PASSWORD_ENV = "SQLCMDPASSWORD"


def _password(request: dict[str, Any]) -> str:
    return str(request.get("password") or "")


def engine_of(request: dict[str, Any]) -> str:
    """The request's ``db_type``: SQL Server when it names none, as every request did when this was SQL Server's alone."""
    value = str(request.get("db_type") or "sqlserver").strip().lower()
    value = _ALIASES.get(value, value)
    if value not in ENGINES:
        raise SqlcmdRunError(f"db_type must be one of {', '.join(ENGINES)}; got {value!r}.")
    return value


def _host_port(instance: str) -> tuple[str, str]:
    """``host``, ``host:port`` or ``[v6]:port`` - as the host running the client sees the server."""
    text = instance.strip()
    if text.startswith("["):
        host, _, rest = text[1:].partition("]")
        return host, rest.lstrip(":")
    if text.count(":") == 1:
        host, _, port = text.partition(":")
        return host, port
    return text, ""


def client_words(request: dict[str, Any]) -> list[str]:
    """PostgreSQL's, MySQL's or Oracle's client and its arguments - the script is not among them.

    In a ``container`` the client is the container's own (``docker exec -i``, so stdin reaches it),
    and a password variable is passed by name: its value is in docker's environment, not its argv.
    """
    engine = engine_of(request)
    path = str(request.get("client_path") or "").strip() or CLIENT[engine]
    container = str(request.get("container") or "").strip()
    variable = PASSWORD_ENVS.get(engine)
    head = [path]
    if container:
        passes = ["-e", variable] if variable and _password(request) else []
        head = ["docker", "exec", "-i", *passes, container, path]
    username = str(request.get("username") or "").strip()
    host, port = _host_port(str(request.get("instance") or ""))
    database = str(request.get("database_name") or "").strip()
    if engine == "postgresql":
        # -X: no ~/.psqlrc - a DBA's \timing or AUTOCOMMIT off would change what the script does.
        args = ["-X", "-v", "ON_ERROR_STOP=1"]
        args += ["-h", host] if host else []
        args += ["-p", port] if port else []
        args += ["-U", username] if username else []
        return [*head, *args, "-d", database or "postgres", "-f", "-"]
    if engine == "mysql":
        args = ["--batch"]
        args += ["-h", host] if host else []
        args += ["-P", port, "--protocol=TCP"] if port else []
        args += ["-u", username] if username else []
        return [*head, *args, *([f"--database={database}"] if database else [])]
    return [*head, "-S", "-L", "/nolog"]


def _oracle_connect(request: dict[str, Any]) -> str:
    """sqlplus's CONNECT: a login at ``instance`` (Easy Connect, ``host:port/service``), or the
    operating system's ``/ AS SYSDBA`` when the request gives no login - the container's own."""
    username = str(request.get("username") or "").strip()
    password = _password(request)
    role = str(request.get("role") or "").strip().upper()
    if role and role not in ("SYSDBA", "SYSOPER", "SYSBACKUP", "SYSDG", "SYSKM"):
        raise SqlcmdRunError(f"role must be SYSDBA, SYSOPER, SYSBACKUP, SYSDG or SYSKM; got {role!r}.")
    if not username and not password:
        return f"CONNECT / AS {role or 'SYSDBA'}"
    if not username or not password:
        raise SqlcmdRunError("an Oracle login needs both username and password; give neither for / AS SYSDBA.")
    if '"' in password or "\n" in password:
        raise SqlcmdRunError("an Oracle password with a double quote or a line break cannot be given to sqlplus.")
    instance = str(request.get("instance") or "").strip()
    return (f'CONNECT {username}/"{password}"' + (f"@{instance}" if instance else "")
            + (f" AS {role}" if role else ""))


def client_input(request: dict[str, Any]) -> str:
    """What the client reads on stdin: the script - after sqlplus's settings and CONNECT for Oracle."""
    sql = str(request["sql"]).rstrip() + "\n"
    if engine_of(request) != "oracle":
        return sql
    return ("WHENEVER OSERROR EXIT FAILURE\nWHENEVER SQLERROR EXIT FAILURE\n" + _oracle_connect(request) + "\n"
            + sql + "EXIT\n")


def _auth_args(request: dict[str, Any]) -> list[str]:
    """``-U <user>`` (the password travels in :data:`PASSWORD_ENV`), or ``-E`` for neither."""
    username = str(request.get("username") or "")
    password = _password(request)
    if not username and not password:
        return ["-E"]
    if not username or not password:
        raise SqlcmdRunError("a SQL login needs both username and password; give neither for -E.")
    return ["-U", username]


def sqlcmd_words(request: dict[str, Any]) -> list[str]:
    """The ``sqlcmd`` to start: the path itself, or ``docker exec <container> <path>``.

    A SQL Server in a container on a host with no tools of its own had no way in: this ran
    ``sqlcmd`` on the host, and a lab VM with only Docker on it has none (2026-09-27 - the restore
    of a production server into a lab VM needed a wrapper script on the VM to get past it). The container's own
    ``sqlcmd`` sees the same ``localhost,1433`` and the same bind-mounted backup path, so nothing
    else about the batch changes.
    """
    path = str(request.get("sqlcmd_path") or "").strip()
    container = str(request.get("container") or "").strip()
    if not container:
        return [path or "sqlcmd"]
    # `-e NAME` without a value hands the container the variable from docker's own environment:
    # the password is never a word on this command line.
    passes = ["-e", PASSWORD_ENV] if _password(request) else []
    return ["docker", "exec", *passes, container, CONTAINER_SQLCMD if path in ("", "sqlcmd") else path]


def _timeout_args(request: dict[str, Any]) -> list[str]:
    return ["-l", str(int(request.get("login_timeout_seconds") or 30)),
            "-t", str(int(request.get("query_timeout_seconds") or 0))]


def _answer(via: str, started: float, *, exit_code, stdout: str, stderr: str,
            timed_out: bool = False) -> dict[str, Any]:
    return {"via": via, "exit_code": exit_code, "stdout": stdout, "stderr": stderr,
            "timed_out": timed_out, "duration_ms": int((time.monotonic() - started) * 1000)}


#: The last line of the Windows script: sqlcmd's own exit code. WinRM through pypsrp reports only
#: whether the error stream was written, and a sqlcmd that fails with -b writes its error to
#: stdout - a failed RESTORE would read as a success. Read back and removed from the output.
EXIT_MARKER = "DBABRAIN_SQLCMD_EXIT="


def _run_local(argv: list[str], *, via: str, timeout: int, started: float,
               password: str = "") -> dict[str, Any]:
    """Run ``argv`` here, each line echoed as it arrives; stderr follows stdout in the answer."""
    return _run({"method": "local"}, argv, via=via, timeout=timeout, started=started, merge=True,
                env={PASSWORD_ENV: password} if password else None)


def ssh_command(request: dict[str, Any]) -> str:
    """The command a Linux host runs - character for character what the app's SSH channel ran.

    With a password it first reads it from stdin into :data:`PASSWORD_ENV` - the command string
    is the remote shell's argv, so the value cannot be written into it.
    """
    reads = (f"IFS= read -r {PASSWORD_ENV}; export {PASSWORD_ENV}; "
             if _password(request) else "")
    return (reads + _LINUX_TOOL_PATH
            + " ".join(shlex.quote(word) for word in sqlcmd_words(request)) + " "
            + f"-S {shlex.quote(str(request['instance']))} "
            + "-C " + " ".join(shlex.quote(arg) for arg in _auth_args(request)) + " "
            + " ".join(_timeout_args(request)) + " -b "
            + f"-Q {shlex.quote(str(request['sql']))}")


def ssh_access(host: dict[str, Any]) -> dict[str, Any]:
    """The Linux host's login, as :mod:`remote_exec` opens it."""
    key_file = str(host.get("key_file") or "").strip()
    access: dict[str, Any] = {
        "method": "ssh", "host": str(host.get("host") or "").strip(), "port": host.get("port") or 22,
        "username": str(host.get("username") or ""), "password": str(host.get("password") or ""),
        "auth_type": "key" if key_file else "password", "platform": "linux", "shell": "bash"}
    if key_file:
        access["key_file"] = key_file
        if host.get("key_passphrase"):
            access["key_passphrase"] = str(host["key_passphrase"])
    if host.get("open_timeout_seconds"):
        access["timeout_seconds"] = int(host["open_timeout_seconds"])
    return access


def winrm_script(request: dict[str, Any]) -> str:
    """The PowerShell a Windows host runs: sqlcmd with the request's values, then its exit code.

    The batch is a file in the login's own temp folder, gone when it ends, and no ``-Q`` argument: Windows PowerShell
    starts a program with the double quotes of an argument bare, so ``AS "one"`` lost them, and what followed
    ``"a name"`` became options of ``sqlcmd``'s. No escaping mends it - 5.1 counts those quotes its own way."""
    from dbabrain.lib.powershell import quote_powershell

    def array(values: list[str]) -> str:
        return ", ".join(quote_powershell(value) for value in values)

    return "\n".join([
        f"$SqlcmdPath = {quote_powershell(str(request.get('sqlcmd_path') or 'sqlcmd'))}",
        f"$SqlInstance = {quote_powershell(str(request['instance']))}",
        f"$Sql = {quote_powershell(str(request['sql']))}",
        # In the script body, not an argument: sqlcmd reads it from the environment.
        *([f"$env:{PASSWORD_ENV} = {quote_powershell(_password(request))}"] if _password(request) else []),
        f"$sqlAuthArgs = @({array(_auth_args(request))})",
        f"$timeoutArgs = @({array(_timeout_args(request))})",
        "$SqlFile = [System.IO.Path]::GetTempFileName()",
        "try {",
        "    [System.IO.File]::WriteAllText($SqlFile, $Sql, [System.Text.Encoding]::Unicode)",
        "    & $SqlcmdPath -S $SqlInstance -C @sqlAuthArgs @timeoutArgs -b -i $SqlFile",
        f'    Write-Output "{EXIT_MARKER}$LASTEXITCODE"',
        "} finally { Remove-Item -LiteralPath $SqlFile -Force -ErrorAction SilentlyContinue }",
    ])


def winrm_access(host: dict[str, Any]) -> dict[str, Any]:
    """The Windows host's login. No password means the node's own identity: no username is sent
    either, as the app's ``Invoke-Command`` never sent a credential it could not complete."""
    password = str(host.get("password") or "")
    access: dict[str, Any] = {
        "method": "winrm", "host": str(host.get("host") or "").strip(), "platform": "windows",
        "username": str(host.get("username") or "") if password else "", "password": password}
    if host.get("open_timeout_seconds"):
        access["timeout_seconds"] = int(host["open_timeout_seconds"])
    return access


def _with_exit_code(stdout: str) -> tuple[int | None, str]:
    """``(exit code, stdout without the marker)`` - ``None`` when the script never reached it."""
    kept: list[str] = []
    code: int | None = None
    for line in stdout.splitlines(keepends=True):
        text = line.strip()
        if text.startswith(EXIT_MARKER):
            value = text[len(EXIT_MARKER):].strip()
            code = int(value) if value.lstrip("-").isdigit() else 0
            continue
        kept.append(line)
    return code, "".join(kept)


def _run(access: dict[str, Any], command: Any, *, via: str, timeout: int, started: float,
         merge: bool = False, script: bool = False, env: dict[str, str] | None = None,
         stdin: str | None = None) -> dict[str, Any]:
    """``command`` (or a ``script``) through :mod:`remote_exec`, answered as this module answers.

    Could not run at all is :class:`HostCommandError`; cut off at the deadline is ``timed_out``.
    """
    from dbabrain.common import remote_exec
    from dbabrain.common.hostcmd import HostCommandError

    def answer(exit_code: int | None, out: str, err: str, *, timed_out: bool = False) -> dict[str, Any]:
        if merge:
            out, err = out + err, ""
        return _answer(via, started, exit_code=exit_code, stdout=out, stderr=err, timed_out=timed_out)

    try:
        with remote_exec.open_session(access) as session:
            if script:
                result = session.run_script(command, timeout_seconds=timeout or None)
            else:
                result = session.run(command, timeout_seconds=timeout or None, on_output=_echo,
                                     env=env, stdin=stdin)
    except remote_exec.RemoteCommandTimeoutError as exc:
        return answer(None, exc.stdout or "", exc.stderr or "", timed_out=True)
    except remote_exec.RemoteExecError as exc:
        raise HostCommandError(str(exc)) from exc
    if not script:
        return answer(result.exit_code, result.stdout or "", result.stderr or "")
    code, out = _with_exit_code(result.stdout or "")
    for line in out.splitlines():
        _echo(line)
    return answer(result.exit_code if code is None else code, out, result.stderr or "")


def client_ssh_command(request: dict[str, Any]) -> str:
    """The Linux command for another engine: its password read from stdin's first line, as sqlcmd's."""
    variable = PASSWORD_ENVS.get(engine_of(request))
    reads = (f"IFS= read -r {variable}; export {variable}; "
             if variable and _password(request) else "")
    return reads + " ".join(shlex.quote(word) for word in client_words(request))


def client_winrm_script(request: dict[str, Any]) -> str:
    """The PowerShell for another engine: the script piped in as UTF-8 (5.1 pipes ASCII), then the exit code."""
    from dbabrain.lib.powershell import quote_powershell

    variable = PASSWORD_ENVS.get(engine_of(request))
    words = client_words(request)
    return "\n".join([
        "$OutputEncoding = New-Object System.Text.UTF8Encoding $false",
        *([f"$env:{variable} = {quote_powershell(_password(request))}"] if variable and _password(request) else []),
        f"$Script = {quote_powershell(client_input(request))}",
        f"$Client = {quote_powershell(words[0])}",
        f"$ClientArgs = @({', '.join(quote_powershell(word) for word in words[1:])})",
        "$Script | & $Client @ClientArgs",
        f'Write-Output "{EXIT_MARKER}$LASTEXITCODE"',
    ])


def run_client(request: dict[str, Any], *, via: str, host: dict[str, Any], timeout: int,
               started: float) -> dict[str, Any]:
    """PostgreSQL's, MySQL's or Oracle's script, run as :func:`run_sqlcmd` runs SQL Server's."""
    engine = engine_of(request)
    password = _password(request)
    variable = PASSWORD_ENVS.get(engine)
    script = client_input(request)
    if via == "ssh":
        first = f"{password}\n" if variable and password else ""
        return _run(ssh_access(host), client_ssh_command(request), via=via, timeout=timeout, started=started,
                    stdin=first + script)
    if via == "winrm":
        return _run(winrm_access(host), client_winrm_script(request), via=via, timeout=timeout, started=started,
                    merge=True, script=True)
    return _run({"method": "local"}, client_words(request), via=via, timeout=timeout, started=started, merge=True,
                env={variable: password} if variable and password else None, stdin=script)


def local_argv(request: dict[str, Any]) -> list[str]:
    return [*sqlcmd_words(request), "-S", str(request["instance"]), "-C",
            *_auth_args(request), *_timeout_args(request), "-b", "-Q", str(request["sql"])]


def run_sqlcmd(request: dict[str, Any]) -> dict[str, Any]:
    """Run the batch. Returns ``via``, ``exit_code``, ``stdout``, ``stderr``, ``timed_out``,
    ``duration_ms``. Raises only when it could not run at all - no host to reach, a bad request."""
    if not str(request.get("sql") or "").strip():
        raise SqlcmdRunError("sql is required: the batch to run.")
    engine = engine_of(request)
    if engine == "sqlserver" and not str(request.get("instance") or "").strip():
        raise SqlcmdRunError("instance is required: the -S that sqlcmd connects to, as the host sees it.")
    via = str(request.get("via") or "local").strip().lower()
    if via not in VIA:
        raise SqlcmdRunError(f"via must be one of {', '.join(VIA)}; got {via!r}.")
    host = request.get("host") or {}
    if via != "local" and not (isinstance(host, dict) and str(host.get("host") or "").strip()):
        raise SqlcmdRunError(f'via {via} needs "host": the machine sqlcmd runs on, with its login.')
    if via == "winrm" and str(request.get("container") or "").strip():
        raise SqlcmdRunError(
            "container is for a Linux host (via ssh) or this machine (via local); a Windows host "
            f"runs its own {CLIENT[engine]} - leave container out.")
    timeout = int(request.get("timeout_seconds") or 0)
    started = time.monotonic()
    if engine != "sqlserver":
        return run_client(request, via=via, host=host, timeout=timeout, started=started)
    password = _password(request)
    if via == "ssh":
        return _run(ssh_access(host), ssh_command(request), via=via, timeout=timeout, started=started,
                    stdin=f"{password}\n" if password else None)
    if via == "winrm":
        return _run(winrm_access(host), winrm_script(request), via=via, timeout=timeout, started=started,
                    merge=True, script=True)
    return _run_local(local_argv(request), via=via, timeout=timeout, started=started, password=password)
