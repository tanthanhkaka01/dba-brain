"""A metric's SQL runs as dbabrain's login of the server, so what it calls by a bare name must be the server's own.

PostgreSQL takes the function or operator whose types fit a call most closely, whichever schema of the path holds it.
The login's path ends in ``public``, where PostgreSQL 14 and before lets every login create: an operator ``||`` for two
names, made there, was run by the first collector that writes ``current_database() || '...'`` - and made its author a
superuser. The metric connection therefore looks in ``pg_catalog`` and nowhere else, as every connection of dbabrain's own
SQL does (``test_the_tools_own_sql_calls_the_servers_own_names``).
"""

from __future__ import annotations

import re
import sys
import types
from pathlib import Path

import pytest

from dbabrain.common import db_connect, metric_batch

COLLECTORS = Path(metric_batch.__file__).parents[1] / "metrics" / "collectors" / "postgresql"


@pytest.fixture
def server(monkeypatch):
    """A PostgreSQL connection that records what it is sent; the driver is not needed to read it."""
    sent: list[str] = []

    class Cursor:
        def execute(self, sql, *args):
            sent.append(sql)

        def close(self):
            pass

    class Connection:
        autocommit = False

        def cursor(self):
            return Cursor()

        def close(self):
            pass

    driver = types.ModuleType("pg8000")
    driver.dbapi = types.ModuleType("pg8000.dbapi")
    monkeypatch.setitem(sys.modules, "pg8000", driver)
    monkeypatch.setitem(sys.modules, "pg8000.dbapi", driver.dbapi)
    monkeypatch.setattr(db_connect.pg_tls, "connect", lambda *a, **k: Connection())
    monkeypatch.setattr(db_connect, "_widen_pg8000_socket", lambda *a: None)
    return sent


TARGET = {"target_id": "T", "db_type": "postgresql", "host": "192.0.2.1", "port": 5432, "username": "u", "password": "p"}


def test_a_metric_connection_sets_the_path_before_anything_else_is_asked(server):
    metric_batch._connect(TARGET, "app", timeout=5)
    assert server[0] == "SET search_path = pg_catalog"
    assert all("search_path" not in sql for sql in server[1:])


def test_the_statement_collector_names_the_schema_its_extension_lies_in():
    """The one shipped collector that reads outside the catalog: an extension is where its CREATE put it, commonly
    ``public``, and by its bare name it would now answer NOT_INSTALLED on every server that has it."""
    code = re.sub(r"--[^\n]*", "", (COLLECTORS / "070_postgresql_statement_totals.sql").read_text(encoding="utf-8"))
    assert len(re.findall(r"FROM ' \|\| \w+\.ext_schema \|\| '\.pg_stat_statements(?:_info)?'", code)) == 2
    assert not re.search(r"FROM pg_stat_statements", code)
