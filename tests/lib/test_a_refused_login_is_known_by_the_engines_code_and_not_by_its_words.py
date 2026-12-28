"""A login is left alone only when the server refused its name or password, known by the engine's own code.

The operator, 2026-12-26: *it has to be known exactly that it is a wrong password, and not taken for a server that cannot be reached*.
The words do not tell. The first case below is a real answer: a SQL Server being upgraded, in dbabrain's own store nine times as a
wrong password. A login left alone for that would have stayed out of a server that was up again two minutes later.
"""

from __future__ import annotations

import secrets
import time

import pytest

from dbabrain.lib import event_policy, login_refusal as L

UPGRADING = ("Connection failed: sqlserver connect to 192.0.2.131:1433 failed: SQL Server pymssql connect failed: (18401, b\"Login failed for user "
             "'dbabrain'. Reason: Server is in script upgrade mode. Only administrator can connect at this time.DB-Lib error message 20018, severity "
             "14:\\nGeneral SQL Server error\"). ODBC error: ('42000', \"[42000] [Microsoft][ODBC Driver 18 for SQL Server][SQL Server]Login failed for "
             "user 'dbabrain'. Reason: Server is in script upgrade mode. (18401) (SQLDriverConnect)\")")
ODBC = "('28000', \"[28000] [Microsoft][ODBC Driver 18 for SQL Server][SQL Server]Login failed for user 'x'. ({0}) (SQLDriverConnect)\")"
PYMSSQL = "(18456, b\"Login failed for user 'x'.DB-Lib error message 20018, severity 14:\\nGeneral SQL Server error\")"
REACHED = "Connection failed: sqlserver connect to 192.0.2.10:1433 failed: SQL Server pymssql connect failed: {0}. ODBC error: {1}"


@pytest.mark.parametrize("engine, message, sign_ins", [
    ("sqlserver", REACHED.format(PYMSSQL, ODBC.format(18456)), 2),
    ("sqlserver", "Connection failed: sqlserver connect to h:1433 failed: " + ODBC.format(18456), 1),
    ("sqlserver", REACHED.format(PYMSSQL, "('HYT00', '[HYT00] Login timeout expired (0) (SQLDriverConnect)')"), 1),
    ("postgresql", "Connection failed: postgresql connect to h:5432 failed: {'S': 'FATAL', 'V': 'FATAL', 'C': '28P01', 'M': 'password "
                   "authentication failed for user \"x\"', 'F': 'auth.c'}", 1),
    ("oracle", "Connection failed: oracle connect to h:1521 failed: ORA-01017: invalid credential or not authorized; logon denied", 1),
    ("oracle", "Legacy Oracle run failed: ORA-01017: invalid username/password; logon denied", 1),
    ("mysql", "Connection failed: mysql connect to h:3306 failed: (1045, \"Access denied for user 'x'@'192.0.2.1' (using password: YES)\")", 1),
    ("mysql", "Connection failed: 1045 (28000): Access denied for user 'x'@'192.0.2.1' (using password: YES)", 1),
])
def test_a_name_or_password_the_server_refused_is_one_with_the_sign_ins_it_cost(engine, message, sign_ins):
    assert L.refusal(engine, message) == L.Refusal(sign_ins=sign_ins)


@pytest.mark.parametrize("engine, message", [
    ("sqlserver", UPGRADING),
    *[("sqlserver", REACHED.format(PYMSSQL, ODBC.format(code))) for code in (18451, 18452, 18461, 18470, 18486, 18487, 18488, 17892)],
    ("sqlserver", REACHED.format("(4060, b'Cannot open database \"S\" requested by the login. The login failed.')", ODBC.format(18456))),
    ("sqlserver", REACHED.format("(20009, b'Unable to connect: TDS server is unavailable or does not exist')", "('HYT00', 'Login timeout expired (0)')")),
    ("sqlserver", REACHED.format("(20002, b'TDS server connection failed (192.0.2.10)')", "('08001', 'TCP Provider: Error code 0x68 (104)')")),
    ("postgresql", "{'S': 'FATAL', 'C': '28000', 'M': 'no pg_hba.conf entry for host \"192.0.2.1\", user \"x\", database \"d\", no encryption'}"),
    ("postgresql", "{'S': 'FATAL', 'C': '3D000', 'M': 'database \"d\" does not exist'}"),
    ("postgresql", "{'S': 'FATAL', 'C': '53300', 'M': 'sorry, too many clients already'}"),
    ("postgresql", "{'S': 'FATAL', 'C': '57P03', 'M': 'the database system is starting up'}"),
    ("postgresql", "Can't create a connection to host 192.0.2.10 and port 5432 (timeout is 5)"),
    ("oracle", "ORA-28000: The account is locked."), ("oracle", "ORA-28001: the password has expired"),
    ("oracle", "ORA-01045: user X lacks CREATE SESSION privilege; logon denied"), ("oracle", "ORA-01033: ORACLE initialization or shutdown in progress"),
    ("oracle", "ORA-01017: invalid username/password; logon denied\nORA-02063: preceding line from SALES_LINK"),
    ("oracle", "ORA-12541: Cannot connect. No listener"),
    ("mysql", "(3118, \"Access denied for user 'x'. Account is locked.\")"), ("mysql", "(1130, \"Host '192.0.2.1' is not allowed to connect\")"),
    ("mysql", "(1040, 'Too many connections')"), ("mysql", "(2003, \"Can't connect to MySQL server on 'h' (timed out)\")"),
    ("", "Login failed (18456)"), ("sqlserver", ""), ("sqlserver", None),
])
def test_every_other_failure_is_none(engine, message):
    assert L.refusal(engine, message) is None


def test_a_server_that_is_being_upgraded_is_not_filed_as_a_wrong_password_either():
    assert event_policy.normalize_error_type(UPGRADING) == "CONNECT_FAILED"
    assert event_policy.normalize_error_type(REACHED.format(PYMSSQL, ODBC.format(18456))) == "AUTH_FAILED"
    assert event_policy.normalize_error_type("(1045, \"Access denied for user 'x'@'h' (using password: YES)\")") == "AUTH_FAILED"


def test_what_is_kept_of_a_password_tells_whether_it_is_still_the_same_and_not_what_it_is():
    salt = secrets.token_hex(16)
    mark = L.password_mark("a made-up one", salt)

    assert L.password_check("a made-up one", salt=salt, mark=mark) and not L.password_check("another", salt=salt, mark=mark)
    assert "made" not in mark and L.password_mark("a made-up one", secrets.token_hex(16)) != mark
    assert not L.password_check("a made-up one", salt="not hexadecimal", mark=mark)
    started = time.perf_counter()
    L.password_check("another", salt=salt, mark=mark)
    assert time.perf_counter() - started < 1, "asked once a pass, for a server whose login was refused, and of no other"
