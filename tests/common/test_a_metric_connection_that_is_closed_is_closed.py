"""What a batch opens it closes, in a process that stays as in one that ended.

A ``metric-batch`` process used to end after one batch, and the end of a process closes everything it
held: a session nobody closed, a login a driver manager kept "for the next user", a client library
switched into another mode. Since 2.7.0.34 the process stays for the next batch - of another server -
so each of those has to be true of the code and not of the exit:

* every metric connection is closed where it was opened, whether its statement ran or failed;
* pyodbc is told not to pool before it connects - with pooling (its default) ``close()`` hands the
  login back to the driver manager, logged in, and a kept process would hold a session on every
  SQL Server it had asked;
* a batch never asks for Oracle's thick mode, which is a switch for the whole process and cannot be
  taken back: one target's setting would decide how the next target is reached.
"""

from __future__ import annotations

import types

import pytest

from dbabrain.common import db_connect, metric_batch, sql_execution

TARGET = {"target_id": "ACME-192-0-2-9/postgresql/postgres", "db_type": "postgresql", "host": "192.0.2.9",
          "port": 5432, "database": "postgres", "username": "dba_monitor", "password": "x"}


class _Connection:
    def __init__(self, *, fails: bool = False) -> None:
        self.closed = 0
        self._fails = fails

    def cursor(self):
        if self._fails:
            raise RuntimeError("the server dropped the session")
        return object()

    def close(self) -> None:
        self.closed += 1


def test_a_metric_connection_is_closed_when_its_statement_ran(monkeypatch):
    connection = _Connection()
    monkeypatch.setattr(metric_batch.db_connect, "connect_engine", lambda **_kw: connection)
    monkeypatch.setattr(metric_batch.sql_run, "execute_capture", lambda *_a, **_kw: ([], 0, None))

    metric_batch._execute(TARGET, "postgres", "select 1", timeout=5, max_rows=0)

    assert connection.closed == 1


def test_a_metric_connection_is_closed_when_its_statement_failed(monkeypatch):
    connection = _Connection(fails=True)
    monkeypatch.setattr(metric_batch.db_connect, "connect_engine", lambda **_kw: connection)

    with pytest.raises(metric_batch.ItemFailure, match="SQL execution failed"):
        metric_batch._execute(TARGET, "postgres", "select 1", timeout=5, max_rows=0)

    assert connection.closed == 1


def test_the_connection_that_lists_the_databases_is_closed_when_the_listing_failed(monkeypatch):
    connection = _Connection(fails=True)
    monkeypatch.setattr(metric_batch.db_connect, "connect_engine", lambda **_kw: connection)

    with pytest.raises(metric_batch.ItemFailure, match="Could not list databases"):
        metric_batch._list_databases(TARGET, timeout=5)

    assert connection.closed == 1


def test_pyodbc_is_told_not_to_pool_before_it_connects():
    """pyodbc reads ``pooling`` at the first connect of the process, so it is set before every one."""
    seen: list[bool] = []
    pyodbc = types.SimpleNamespace(pooling=True, drivers=lambda: ["ODBC Driver 18 for SQL Server"])
    pyodbc.connect = lambda *_args, **_kwargs: seen.append(pyodbc.pooling) or object()

    sql_execution.open_sqlserver_odbc(pyodbc, server="192.0.2.10,1433", database="master", username="u",
                                      password="p", timeout=5)

    assert seen == [False]


def test_pyodbc_is_told_not_to_pool_even_when_no_driver_can_be_tried():
    pyodbc = types.SimpleNamespace(pooling=True, drivers=lambda: [])
    pyodbc.connect = lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("IM002 no driver"))

    with pytest.raises(Exception):  # noqa: B017, PT011 - whichever way this walk ends, the switch is off
        sql_execution.open_sqlserver_odbc(pyodbc, server="192.0.2.10,1433", database="master", username="u",
                                          password="p", timeout=5)

    assert pyodbc.pooling is False


def test_a_batch_never_asks_for_oracles_thick_mode(monkeypatch):
    """``init_oracle_client`` changes the whole process and cannot be undone. A batch connects with
    neither of the two things that ask for it - a client mode, a profile - whatever its target says."""
    asked: dict = {}
    monkeypatch.setattr(db_connect, "_init_oracle_thick_client",
                        lambda: pytest.fail("a metric batch switched its process into Oracle thick mode"))
    real = db_connect.tool_for

    def connect(**kwargs):
        asked.update(kwargs)
        tool = real(db_connect.TargetProfile().with_(db_type="oracle"),
                    sqlserver_driver=kwargs.get("sqlserver_driver", ""),
                    oracle_client_mode=kwargs.get("oracle_client_mode", ""))
        assert tool.tool != "thick"
        return _Connection()

    monkeypatch.setattr(metric_batch.db_connect, "connect_engine", connect)
    target = {**TARGET, "db_type": "oracle", "service_name": "ORCL", "oracle_client_mode": "thick",
              "major_version": 9}

    metric_batch._connect(target, "", timeout=5).close()

    assert "oracle_client_mode" not in asked and "profile" not in asked
