"""SQL Server reached as the host's OS account: each statement run on the host, by Windows authentication (1.510).

APP-DB (ORD 504, 2026-12-05) has no SQL Server login with the rights to restore - only its Windows
administrator - and answers WinRM, not SSH. SALESDB_STG was restored by hand with ``sqlcmd -E`` inside
``run-cmd-adhoc``. A restore entry may now say so: ``sql_runs_as: {"login": "os", ...}``
(:mod:`dbabrain.lib.restore.sql_runs_as`), and every SQL Server statement of the restore - the listing,
``RESTORE HEADERONLY``, the certificate, each ``RESTORE``, the check of what landed, ``DBCC CHECKDB`` - runs
through :func:`connect` instead of a driver connection from this node.

**How.** The request's ``target`` carries ``os_login`` - the host login, complete (``runtime: windows``,
``access: winrm``, host, port, username, password) - beside the instance's ``port``. :func:`connect`
then answers a DB-API connection whose cursor sends each statement to the host in one PowerShell script:
.NET's ``SqlClient`` opens ``localhost,<port>`` with ``Integrated Security`` - the account the WinRM session
logged in as - runs the batch and writes every result set back, each value with its type, so a caller
reads ints, datetimes and bytes as a driver would have given them. Without ``os_login`` it is
:func:`dbabrain.common.db_connect.connect_engine`, as before.

**WinRM only.** Over Windows OpenSSH a script reaches PowerShell as ``-EncodedCommand`` - on the host's
command line, where a certificate's password in a ``CREATE CERTIFICATE`` would be readable (rule R56). Over
WinRM the script goes in the remoting pipeline. An ``os_login`` that is not ``winrm`` is refused.

:func:`batches_script` is the same reading for ``run-sql`` on the host (``sql_access.method`` host):
GO-separated batches on one connection, in one transaction, in the database the request names.

What it does not do: bind ``?`` parameters (the restore's callers write escaped literals, for the
pymssql fallback's sake), hold a transaction across statements (each ``execute`` is its own connection on
the host, autocommit), or return before the batch ends.
"""

from __future__ import annotations

import base64
from datetime import datetime
from decimal import Decimal
from typing import Any

from dbabrain.lib import errors


class HostSqlError(errors.OperationFailed):
    """A statement run as the host's OS account failed, or the host could not be asked."""


#: The script's opening: UTF-8, base64 for text, the invariant culture for numbers and dates.
_HEAD = r"""$ErrorActionPreference = 'Stop'
$enc = New-Object System.Text.UTF8Encoding $false
function B([object]$s) { [Convert]::ToBase64String($enc.GetBytes([string]$s)) }
$inv = [System.Globalization.CultureInfo]::InvariantCulture
"""

#: One row, each value with its kind: ``~`` NULL, ``i`` int, ``n`` decimal, ``f`` float, ``t`` bool, ``x`` bytes,
#: ``d`` / ``o`` datetime, ``s`` text (base64). Shared by both scripts below, so they read values alike.
_ROW = r"""          $vals = @()
          for ($i = 0; $i -lt $r.FieldCount; $i++) {
            if ($r.IsDBNull($i)) { $vals += '~' }
            else {
              $v = $r.GetValue($i)
              if ($v -is [byte[]]) { $vals += 'x' + [BitConverter]::ToString($v).Replace('-', '') }
              elseif ($v -is [DateTimeOffset]) { $vals += 'o' + (B $v.ToString('yyyy-MM-ddTHH:mm:ss.ffffffzzz', $inv)) }
              elseif ($v -is [DateTime]) { $vals += 'd' + (B $v.ToString('yyyy-MM-ddTHH:mm:ss.ffffff', $inv)) }
              elseif ($v -is [bool]) { if ($v) { $vals += 't1' } else { $vals += 't0' } }
              elseif ($v -is [byte] -or $v -is [int16] -or $v -is [int32] -or $v -is [int64]) { $vals += 'i' + $v.ToString($inv) }
              elseif ($v -is [decimal]) { $vals += 'n' + $v.ToString($inv) }
              elseif ($v -is [double] -or $v -is [single]) { $vals += 'f' + $v.ToString('R', $inv) }
              else { $vals += 's' + (B $v.ToString()) }
            }
          }
          $out.Add('ROW' + [char]9 + ($vals -join ','))
"""

#: SQL Server's own messages, ``Msg <number>, Level <n>, State <n>: <text>`` - or the exception's.
_ERR = r"""  $e = $_.Exception
  while ($e.InnerException -and -not ($e -is [System.Data.SqlClient.SqlException])) { $e = $e.InnerException }
  if ($e -is [System.Data.SqlClient.SqlException]) {
    foreach ($m in $e.Errors) { $out.Add('ERR' + [char]9 + (B ('Msg ' + $m.Number + ', Level ' + $m.Class + ', State ' + $m.State + ': ' + $m.Message))) }
  } else { $out.Add('ERR' + [char]9 + (B $e.Message)) }
"""

#: No limit on a statement (``statement_timeout_seconds=0``) is still bounded on the remoting side by
#: this - a restore runs for hours at most, and a session that never ends is a hung one.
NO_LIMIT_SECONDS = 86400

_SCRIPT = _HEAD + r"""$sql = $enc.GetString([Convert]::FromBase64String('__SQL__'))
$out = New-Object System.Collections.Generic.List[string]
$cn = New-Object System.Data.SqlClient.SqlConnection('Server=localhost,__PORT__;Database=master;Integrated Security=SSPI;Application Name=dbabrain;Connect Timeout=__CONNECT__')
try {
  $cn.Open()
  $cmd = $cn.CreateCommand()
  $cmd.CommandText = $sql
  $cmd.CommandTimeout = __TIMEOUT__
  $r = $cmd.ExecuteReader()
  try {
    do {
      if ($r.FieldCount -gt 0) {
        $cols = @()
        for ($i = 0; $i -lt $r.FieldCount; $i++) { $cols += (B $r.GetName($i)) }
        $out.Add('SET' + [char]9 + ($cols -join ','))
        while ($r.Read()) {
""" + _ROW + r"""        }
      }
    } while ($r.NextResult())
    $out.Add('AFFECTED' + [char]9 + $r.RecordsAffected)
  } finally { $r.Close() }
  $out.Add('DONE')
} catch {
""" + _ERR + r"""} finally { $cn.Close() }
$out
"""


def script(sql: str, *, port: int, statement_timeout_seconds: int, connect_timeout_seconds: int) -> str:
    """The PowerShell that runs ``sql`` on the host. The SQL travels base64-encoded inside the script -
    never on a command line, never quoted into it."""
    encoded = base64.b64encode(sql.encode("utf-8")).decode("ascii")
    return (_SCRIPT.replace("__SQL__", encoded).replace("__PORT__", str(int(port)))
            .replace("__CONNECT__", str(max(1, int(connect_timeout_seconds))))
            .replace("__TIMEOUT__", str(max(0, int(statement_timeout_seconds)))))


_BATCHES = _HEAD + r"""$batches = New-Object System.Collections.Generic.List[string]
foreach ($b in @(__BATCHES__)) { $batches.Add($enc.GetString([Convert]::FromBase64String($b))) }
$out = New-Object System.Collections.Generic.List[string]
$sb = New-Object System.Data.SqlClient.SqlConnectionStringBuilder
$sb['Data Source'] = 'localhost,__PORT__'
$sb['Initial Catalog'] = $enc.GetString([Convert]::FromBase64String('__DATABASE__'))
$sb['Integrated Security'] = $true
$sb['Application Name'] = 'dbabrain'
$sb['Connect Timeout'] = __CONNECT__
$cn = New-Object System.Data.SqlClient.SqlConnection($sb.ConnectionString)
$tx = $null
try {
  $cn.Open()
  $who = $cn.CreateCommand()
  $who.CommandText = 'SELECT SUSER_SNAME()'
  $out.Add('WHO' + [char]9 + (B $who.ExecuteScalar()))
  if ('__END__' -ne 'none') { $tx = $cn.BeginTransaction() }
  foreach ($sql in $batches) {
    $cmd = $cn.CreateCommand()
    $cmd.CommandText = $sql
    $cmd.CommandTimeout = __TIMEOUT__
    if ($tx) { $cmd.Transaction = $tx }
    $r = $cmd.ExecuteReader()
    try {
      do {
        if ($r.FieldCount -gt 0) {
          $cols = @()
          for ($i = 0; $i -lt $r.FieldCount; $i++) { $cols += (B $r.GetName($i)) }
          $out.Add('SET' + [char]9 + ($cols -join ','))
          $n = 0
          while ($r.Read()) {
            if ($n -ge __MAXROWS__) { $out.Add('CUT'); break }
            $n++
""" + _ROW + r"""          }
        }
      } while ($r.NextResult())
    } finally { $r.Close() }
    $out.Add('AFFECTED' + [char]9 + $r.RecordsAffected)
  }
  if ($tx) {
    if ('__END__' -eq 'commit') { $tx.Commit() } else { $tx.Rollback() }
    $out.Add('ENDED' + [char]9 + '__END__')
  }
  $out.Add('DONE')
} catch {
""" + _ERR + r"""  if ($tx) { try { $tx.Rollback() } catch {} }
} finally { $cn.Close() }
$out
"""

#: How :func:`batches_script` ends its transaction: rolled back, committed, or none at all (each batch commits).
ENDS = ("rollback", "commit", "none")


def batches_script(batches: list[str], *, port: int, database: str = "master", end: str = "rollback",
                   max_rows: int = 50000, statement_timeout_seconds: int = 0,
                   connect_timeout_seconds: int = 30) -> str:
    """The PowerShell that runs ``batches`` in order on **one** connection, as the host's OS account.

    :func:`script` runs one statement on its own autocommit connection - what a restore step needs.
    ``run-sql`` on the host (:mod:`dbabrain.common.sql_on_host`) needs its own promise kept: GO-separated
    batches in one transaction, rolled back unless the request said ``commit``; a database other than
    ``master``; each result set cut at ``max_rows``; and who SQL Server says signed in. Every text - each
    batch, the database name - travels base64, and the database is set through the connection string
    builder, so a ``;`` in it cannot add a key. Read the output with :func:`read_batches`.
    """
    if end not in ENDS:
        raise HostSqlError(f"end must be one of {', '.join(ENDS)}; got {end!r}.")

    def b64(text: str) -> str:
        return base64.b64encode(text.encode("utf-8")).decode("ascii")

    return (_BATCHES.replace("__BATCHES__", ", ".join(f"'{b64(batch)}'" for batch in batches))
            .replace("__DATABASE__", b64(database or "master")).replace("__PORT__", str(int(port)))
            .replace("__END__", end).replace("__MAXROWS__", str(max(0, int(max_rows))))
            .replace("__CONNECT__", str(max(1, int(connect_timeout_seconds))))
            .replace("__TIMEOUT__", str(max(0, int(statement_timeout_seconds)))))


def read_batches(stdout: str) -> dict[str, Any]:
    """:func:`batches_script`'s output: ``{"sets": [{"columns", "rows", "truncated"}], "affected", "login",
    "ended"}`` - or :class:`HostSqlError` with SQL Server's own messages. ``affected`` adds every batch's count."""
    sets: list[dict[str, Any]] = []
    affected, login, ended, done, failed = 0, "", "", False, []
    for line in str(stdout or "").splitlines():
        word, _tab, rest = line.rstrip("\r").partition("\t")
        if word == "SET":
            sets.append({"columns": [_text(name) for name in rest.split(",") if name], "rows": [], "truncated": False})
        elif word == "ROW" and sets:
            sets[-1]["rows"].append(tuple(_value(token) for token in rest.split(",")) if rest else ())
        elif word == "CUT" and sets:
            sets[-1]["truncated"] = True
        elif word == "AFFECTED":
            affected += max(0, int(rest or 0))
        elif word == "WHO":
            login = _text(rest) if rest else ""
        elif word == "ENDED":
            ended = rest.strip()
        elif word == "ERR":
            failed.append(_text(rest))
        elif word == "DONE":
            done = True
    if failed:
        raise HostSqlError("; ".join(failed))
    if not done:
        raise HostSqlError(f"the host did not finish the batches: {str(stdout or '').strip()[-300:] or 'no answer'}")
    return {"sets": sets, "affected": affected, "login": login, "ended": ended}


def _text(token: str) -> str:
    return base64.b64decode(token).decode("utf-8")


def _value(token: str) -> Any:
    if token == "~":
        return None
    kind, body = token[:1], token[1:]
    if kind == "i":
        return int(body)
    if kind == "n":
        return Decimal(body)
    if kind == "f":
        return float(body)
    if kind == "t":
        return body == "1"
    if kind == "x":
        return bytes.fromhex(body)
    if kind in ("d", "o"):
        return datetime.fromisoformat(_text(body))
    if kind == "s":
        return _text(body)
    raise HostSqlError(f"the host answered a value of an unknown kind {kind!r}")


def read_answer(stdout: str) -> tuple[list[dict[str, Any]], int]:
    """``([{"columns", "rows"}, ...], records affected)`` from the script's output - or :class:`HostSqlError`
    with SQL Server's own messages (``Msg <number>, Level <n>, State <n>: <text>``)."""
    sets: list[dict[str, Any]] = []
    affected, done, failed = -1, False, []
    for line in str(stdout or "").splitlines():
        word, _tab, rest = line.rstrip("\r").partition("\t")
        if word == "SET":
            sets.append({"columns": [_text(name) for name in rest.split(",") if name], "rows": []})
        elif word == "ROW" and sets:
            sets[-1]["rows"].append(tuple(_value(token) for token in rest.split(",")) if rest else ())
        elif word == "AFFECTED":
            affected = int(rest or -1)
        elif word == "ERR":
            failed.append(_text(rest))
        elif word == "DONE":
            done = True
    if failed:
        raise HostSqlError("; ".join(failed))
    if not done:
        raise HostSqlError(f"the host did not finish the statement: {str(stdout or '').strip()[-300:] or 'no answer'}")
    return sets, affected


class HostSqlCursor:
    """The DB-API calls ``sql_run`` and the restore make: ``execute``, ``description``, ``fetchmany`` /
    ``fetchall`` / ``fetchone``, ``nextset``, ``rowcount``."""

    def __init__(self, connection: "HostSqlConnection") -> None:
        self._connection = connection
        self._sets: list[dict[str, Any]] = []
        self._at = 0
        self._row = 0
        self.rowcount = -1

    def execute(self, sql: str, params: Any = None) -> "HostSqlCursor":
        if params:
            raise HostSqlError("parameters are not sent to a statement run as the host's OS account - "
                               "write an escaped literal, as the restore's statements do.")
        self._sets, self.rowcount = self._connection.run(sql)
        self._at, self._row = 0, 0
        return self

    @property
    def description(self) -> list[tuple] | None:
        if self._at >= len(self._sets):
            return None
        return [(name, None, None, None, None, None, None) for name in self._sets[self._at]["columns"]]

    def fetchmany(self, size: int = 1) -> list[tuple]:
        if self._at >= len(self._sets):
            return []
        rows = self._sets[self._at]["rows"][self._row:self._row + max(1, int(size))]
        self._row += len(rows)
        return rows

    def fetchall(self) -> list[tuple]:
        if self._at >= len(self._sets):
            return []
        rows = self._sets[self._at]["rows"][self._row:]
        self._row += len(rows)
        return rows

    def fetchone(self) -> tuple | None:
        rows = self.fetchmany(1)
        return rows[0] if rows else None

    def nextset(self) -> bool:
        if self._at + 1 >= len(self._sets):
            self._at = len(self._sets)
            return False
        self._at += 1
        self._row = 0
        return True

    def close(self) -> None:
        self._sets = []


class HostSqlConnection:
    """One instance on one host, reached as the OS account its ``os_login`` logs in with."""

    autocommit = True

    def __init__(self, os_login: dict[str, Any], *, port: int, statement_timeout_seconds: int = 0,
                 connect_timeout_seconds: int = 30, runner: Any = None) -> None:
        from dbabrain.common import hostcmd

        self.host = hostcmd.parse_host(os_login, where="target.os_login")
        if not self.host.is_winrm or not self.host.is_windows:
            raise HostSqlError("target.os_login must be a Windows host reached by winrm (runtime windows, access "
                               "winrm): over SSH the statements - a certificate's password among them - would reach "
                               "PowerShell on the host's command line.")
        self.port = int(port)
        self.statement_timeout_seconds = int(statement_timeout_seconds or 0)
        self.connect_timeout_seconds = int(connect_timeout_seconds or 30)
        self._runner = runner or hostcmd.run

    def run(self, sql: str) -> tuple[list[dict[str, Any]], int]:
        limit = self.statement_timeout_seconds or NO_LIMIT_SECONDS
        try:
            answer = self._runner(self.host, script(sql, port=self.port,
                                                    statement_timeout_seconds=self.statement_timeout_seconds,
                                                    connect_timeout_seconds=self.connect_timeout_seconds),
                                  timeout=limit + self.connect_timeout_seconds + 60)
        except HostSqlError:
            raise
        except Exception as exc:  # noqa: BLE001 - the host could not be asked: said with its own words
            raise HostSqlError(f"SQL Server on {self.host.host} could not be asked as {self.host.username}: "
                               f"{type(exc).__name__}: {exc}") from exc
        return read_answer(str((answer or {}).get("stdout") or ""))

    def cursor(self) -> HostSqlCursor:
        return HostSqlCursor(self)

    def commit(self) -> None:
        return None

    def rollback(self) -> None:
        return None

    def close(self) -> None:
        return None


def connect(target: dict[str, Any], *, statement_timeout_seconds: int | None = 0,
            connect_timeout_seconds: int | None = None) -> Any:
    """The connection a restore step's ``target`` names: as the host's OS account when it carries
    ``os_login``, else a driver connection as its SQL Server login - ``master``, autocommit, as every
    caller here asked of ``connect_engine``."""
    os_login = target.get("os_login")
    if isinstance(os_login, dict) and os_login:
        return HostSqlConnection(os_login, port=int(target.get("port") or 1433),
                                 statement_timeout_seconds=int(statement_timeout_seconds or 0),
                                 connect_timeout_seconds=int(connect_timeout_seconds or 30))
    from dbabrain.common.db_connect import connect_engine

    kwargs: dict[str, Any] = {}
    if connect_timeout_seconds:
        kwargs["connect_timeout_seconds"] = int(connect_timeout_seconds)
    return connect_engine(
        db_type="sqlserver", host=str(target["host"]), port=int(target.get("port") or 1433),
        database="master", username=str(target.get("username") or ""),
        password=str(target.get("password") or ""), autocommit=True,
        statement_timeout_seconds=statement_timeout_seconds, **kwargs)
