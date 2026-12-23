"""SQL run as the host's OS account answers like a driver connection - rows, types, errors (1.510).

A restore whose ``sql_runs_as`` is ``os`` runs every statement on the target host through WinRM, by .NET's
SqlClient with Windows authentication (``common.hostsql``). The five modules that read SQL Server for a
restore - the listing and ``RESTORE HEADERONLY``, the certificate, each ``RESTORE``, the check of what
landed, ``DBCC CHECKDB`` - read it through the same DB-API calls as a driver's, so they are not written
twice. What holds that, each test one job:

* the statement travels base64 inside the script, never quoted into it, and the instance is ``localhost``
  at the target's port with Integrated Security - no SQL Server password anywhere;
* each value comes back as the type a driver gives: int, Decimal, float, datetime, bytes, bool, text, NULL;
* every result set is read, in order, through ``sql_run.query_rows`` as from a driver;
* SQL Server's error is raised with its number; a script that did not finish is an error, not no rows;
* a statement with parameters is refused (the restore writes escaped literals);
* a host login that is not WinRM is refused - over SSH the statements would be on the host's command line;
* ``connect`` without ``os_login`` is a driver connection, as before.
"""

from __future__ import annotations

import base64
from datetime import datetime
from decimal import Decimal

import pytest

from dbabrain.common import hostsql, sql_run

LOGIN = {"runtime": "windows", "access": "winrm", "host": "sales-db.example.test", "port": 5985,
         "username": "SALES-DB\\Administrator", "password": "pw"}


def _b(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _answer(*lines: str) -> dict:
    return {"exit_code": 0, "stdout": "\r\n".join(lines) + "\r\n", "stderr": ""}


def _connection(*lines: str, sent: list | None = None, **kwargs):
    def runner(host, script, *, timeout):
        if sent is not None:
            sent.append((host, script, timeout))
        return _answer(*lines)

    return hostsql.HostSqlConnection(LOGIN, port=1433, runner=runner, **kwargs)


def test_the_statement_travels_encoded_to_localhost_by_windows_authentication():
    sent: list = []
    connection = _connection("AFFECTED\t-1", "DONE", sent=sent)

    connection.cursor().execute("RESTORE DATABASE [x] FROM DISK = N'C:\\a.bak' WITH NORECOVERY")

    script = sent[0][1]
    assert _b("RESTORE DATABASE [x] FROM DISK = N'C:\\a.bak' WITH NORECOVERY") in script
    assert "RESTORE DATABASE" not in script
    assert "Server=localhost,1433" in script and "Integrated Security=SSPI" in script and "Password" not in script


def test_each_value_comes_back_as_the_type_a_driver_gives():
    row = ",".join(["i42", "n12.50", "f0.25", "d" + _b("2026-12-04T09:25:00.000000"), "x0A0B", "t1",
                    "s" + _b("SALESDB_STG"), "~"])
    connection = _connection("SET\t" + ",".join(_b(c) for c in "abcdefgh"), "ROW\t" + row, "AFFECTED\t-1", "DONE")

    rows = sql_run.query_rows(connection.cursor(), "SELECT 1")

    assert rows == [{"a": 42, "b": Decimal("12.50"), "c": 0.25, "d": datetime(2026, 12, 4, 9, 25), "e": b"\n\x0b",
                     "f": True, "g": "SALESDB_STG", "h": None}]


def test_every_result_set_is_read_in_order():
    connection = _connection("SET\t" + _b("first"), "ROW\ti1", "SET\t" + _b("second"), "ROW\ti2", "ROW\ti3",
                             "AFFECTED\t-1", "DONE")
    cursor = connection.cursor()
    cursor.execute("SELECT 1; SELECT 2")

    first = cursor.fetchall()
    assert cursor.nextset() and cursor.description[0][0] == "second"
    assert first == [(1,)] and cursor.fetchall() == [(2,), (3,)] and not cursor.nextset()


def test_a_statement_with_no_result_set_has_no_description():
    cursor = _connection("AFFECTED\t3", "DONE").cursor()
    cursor.execute("UPDATE t SET x = 1")

    assert cursor.description is None and cursor.rowcount == 3


def test_sql_servers_error_is_raised_with_its_number():
    connection = _connection("ERR\t" + _b("Msg 3201, Level 16, State 2: Cannot open backup device"))

    with pytest.raises(hostsql.HostSqlError, match="Msg 3201"):
        connection.cursor().execute("RESTORE DATABASE [x] FROM DISK = N'C:\\a.bak'")


def test_a_script_that_did_not_finish_is_an_error_not_no_rows():
    with pytest.raises(hostsql.HostSqlError, match="did not finish"):
        _connection("SET\t" + _b("a")).cursor().execute("SELECT 1")


def test_a_host_that_cannot_be_asked_is_said_with_its_user():
    def runner(host, script, *, timeout):
        raise ConnectionError("WinRM refused")

    connection = hostsql.HostSqlConnection(LOGIN, port=1433, runner=runner)
    with pytest.raises(hostsql.HostSqlError, match="as SALES-DB.Administrator: ConnectionError"):
        connection.cursor().execute("SELECT 1")


def test_a_statement_with_parameters_is_refused():
    with pytest.raises(hostsql.HostSqlError, match="parameters are not sent"):
        _connection("DONE").cursor().execute("SELECT ?", (1,))


def test_a_host_login_over_ssh_is_refused():
    with pytest.raises(hostsql.HostSqlError, match="reached by winrm"):
        hostsql.HostSqlConnection({**LOGIN, "access": "ssh", "port": 22}, port=1433)


def test_a_restore_has_the_whole_statement_time_and_no_more_than_a_day_without_one():
    sent: list = []
    _connection("AFFECTED\t-1", "DONE", sent=sent, statement_timeout_seconds=0).cursor().execute("SELECT 1")
    _connection("AFFECTED\t-1", "DONE", sent=sent, statement_timeout_seconds=600).cursor().execute("SELECT 1")

    assert "$cmd.CommandTimeout = 0" in sent[0][1] and sent[0][2] == hostsql.NO_LIMIT_SECONDS + 30 + 60
    assert "$cmd.CommandTimeout = 600" in sent[1][1] and sent[1][2] == 600 + 30 + 60


def test_connect_without_an_os_login_is_the_driver_connection(monkeypatch):
    import dbabrain.common.db_connect as db_connect

    seen = {}
    monkeypatch.setattr(db_connect, "connect_engine", lambda **kwargs: seen.update(kwargs) or "driver")

    assert hostsql.connect({"host": "sql.example.test", "port": 14330, "username": "u", "password": "p"}) == "driver"
    assert seen["username"] == "u" and seen["port"] == 14330 and seen["database"] == "master" and seen["autocommit"]


def test_connect_with_an_os_login_runs_on_the_host():
    assert isinstance(hostsql.connect({"host": "sales-db.example.test", "port": 1433, "os_login": LOGIN}),
                      hostsql.HostSqlConnection)
