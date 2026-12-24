"""A statement of dbabrain's own calls the server's functions, whatever the database holds; a person's is read as they
wrote it.

dbabrain signs in to a database as a login that may be its superuser. PostgreSQL takes the function or operator whose types
fit a call most closely from any schema of the login's path, and the path ends in ``public``, where PostgreSQL 14 and before
lets every login create. An operator ``||`` for two names there was called by ``object-source``, and
made its author a superuser; ``json_build_object`` of the same kind waited for the next restore. On the 8i bridge the
schema a request names was made ``CURRENT_SCHEMA``, where its own ``ALL_TABLES`` answers for the server's.

So a connection looks for bare names in the server's catalog unless it is opened for SQL a person wrote, and who may say so is
written here. That way round, a caller that forgets fails at the first table it names.
"""

from __future__ import annotations

import ast
import re
import sys
import types
from pathlib import Path

import pytest

import dbabrain
from dbabrain.backup_restore import source_clock
from dbabrain.common import cli, db_connect, db_inspect, oracle_bridge, sql_on_host, sql_run
from dbabrain.lib import pg_names, pg_recovery

PACKAGE = Path(dbabrain.__file__).parent
PG = {"db_type": "postgresql", "host": "192.0.2.1", "port": 5432, "username": "u", "password": "p", "server_id": "PG"}
OWN_PATH = "SET search_path = pg_catalog"


@pytest.fixture
def server(monkeypatch):
    """A PostgreSQL connection that records each statement and whether a transaction could take it back."""
    sent: list[tuple[str, bool]] = []

    class Connection:
        autocommit = False

        def cursor(self):
            return types.SimpleNamespace(execute=lambda sql, *_a: sent.append((sql, self.autocommit)), close=lambda: None)

        def close(self):
            pass

    connection = Connection()
    driver = types.ModuleType("pg8000")
    driver.dbapi = types.ModuleType("pg8000.dbapi")
    monkeypatch.setitem(sys.modules, "pg8000", driver)
    monkeypatch.setitem(sys.modules, "pg8000.dbapi", driver.dbapi)
    monkeypatch.setattr(db_connect.pg_tls, "connect", lambda *a, **k: connection)
    monkeypatch.setattr(db_connect, "_widen_pg8000_socket", lambda *a: None)
    return types.SimpleNamespace(sent=sent, connection=connection)


# ------------------------------------------------------------------------------------------------- the connection


@pytest.mark.parametrize("autocommit", [True, False])
def test_a_connection_is_the_tools_own_unless_it_is_opened_for_a_persons_sql(server, autocommit):
    db_connect.connect_engine(db_type="postgresql", host="192.0.2.1", username="u", password="p", autocommit=autocommit)

    # Set outside a transaction, so that a rollback does not give the login's path back.
    assert server.sent[0] == (OWN_PATH, True)
    assert server.connection.autocommit is autocommit


def test_a_persons_connection_keeps_the_path_of_their_login(server):
    db_connect.connect_engine(db_type="postgresql", host="192.0.2.1", username="u", password="p", login_names=True)
    assert not [sql for sql, _ in server.sent if "search_path" in sql]


def _says_login_names(tree: ast.AST) -> list[str]:
    """The functions of a module in which ``login_names=True`` is written."""
    return [function.name for function in ast.walk(tree) if isinstance(function, ast.FunctionDef)
            for call in ast.walk(function) if isinstance(call, ast.Call)
            for keyword in call.keywords
            if keyword.arg == "login_names" and isinstance(keyword.value, ast.Constant) and keyword.value.value is True]


def test_only_a_persons_sql_is_run_by_the_names_of_their_login():
    """``run-sql`` (every ad-hoc statement, SQL task and MCP query) and the statement ``query-plan`` explains are written by
    a person. The other two ask where a person's bare name leads, by names that all say whose they are."""
    said = {(path.relative_to(PACKAGE).as_posix(), name) for path in PACKAGE.rglob("*.py")
            for name in _says_login_names(ast.parse(path.read_text(encoding="utf-8")))}
    assert said == {("common/cli_sql.py", "_run_sql_command"), ("common/db_inspect.py", "query_plan"),
                    ("common/db_inspect.py", "_postgresql_relation"), ("common/db_inspect.py", "_postgresql_schemas")}


# --------------------------------------------------------------------------------------- one statement, three routes


def _run(**request):
    return {"connection": dict(PG), "sql_text": "SELECT 1", **request}


@pytest.mark.parametrize("login_names", [True, False])
def test_the_choice_reaches_the_connection(monkeypatch, login_names):
    asked = []
    monkeypatch.setattr(db_connect, "connect_engine", lambda **kw: asked.append(kw["login_names"]) or 1 / 0)
    with pytest.raises(sql_run.SqlRunError):
        sql_run.run_sql(_run(), login_names=login_names)
    assert asked == [login_names]


def test_run_sql_from_the_command_line_is_a_persons(monkeypatch, capsys):
    asked = []
    monkeypatch.setattr(sql_run, "run_sql", lambda request, **kw: asked.append(kw) or {"ok": True, "rows": [], "columns": []})
    cli.main(["run-sql", '{"target": "PG", "sql_text": "SELECT 1"}'])
    assert asked == [{"login_names": True}]


@pytest.mark.parametrize("login_names, options", [(False, ["PGOPTIONS=-csearch_path=pg_catalog"]), (True, [])])
def test_on_the_databases_host_psql_carries_it(monkeypatch, login_names, options):
    ran = []
    monkeypatch.setattr(sql_on_host, "execute", lambda run, **_kw: ran.append(run) or {
        "timed_out": False, "stdout": "", "stderr": "", "exit_code": 0})
    sql_run.run_sql(_run(sql_access={"method": "host", "login": "os", "container": "pg", "run_as": "postgres"},
                         access={"method": "local"}), login_names=login_names)
    assert [word for word in ran[0].command if word.startswith("PGOPTIONS")] == options


@pytest.mark.parametrize("login_names, prelude", [(True, ["alter session set current_schema = ERP"]), (False, [])])
def test_on_the_8i_bridge_only_a_persons_sql_runs_as_the_schema_named(monkeypatch, login_names, prelude):
    sent = []
    monkeypatch.setattr(oracle_bridge, "_post_bridge", lambda request, *_a, **_kw: sent.append(request) or {
        "ok": True, "columns": ["A"], "rows": [], "db_version": "8.1.7"})
    sql_run.run_sql({"connection": {"db_type": "oracle", "host": "192.0.2.5", "port": 1521, "username": "u", "password": "p",
                                    "service_name": "ORCL", "server_id": "ORA"},
                     "sql_text": "SELECT table_name FROM all_tables", "database_name": "ERP", "secrets": {"B": "x"},
                     "sql_access": {"method": "api", "bridge_url": "http://192.0.2.9/q", "secret_ref": "B"}},
                    login_names=login_names)
    assert sent[0]["prelude"] == prelude


# ------------------------------------------------------------------------------- a bare name a person gives a command


@pytest.fixture
def asked(monkeypatch):
    """What ``db_inspect`` asks: ``(sql, login_names)`` in order, answered by a marker."""
    calls: list[tuple[str, bool]] = []
    answers: dict[str, list[dict]] = {}

    def run_sql(request, *, login_names=False):
        calls.append((request["sql_text"], login_names))
        rows = next((rows for marker, rows in answers.items() if marker in request["sql_text"]), [])
        return {"result_sets": [{"columns": list(rows[0]) if rows else [], "rows": [list(row.values()) for row in rows]}]}

    monkeypatch.setattr(db_inspect.sql_run, "run_sql", run_sql)
    return types.SimpleNamespace(calls=calls, answers=answers)


def _request(**fields):
    return {"target": "PG", "connection": dict(PG), "database_name": "app", **fields}


def _every_name_says_whose_it_is(sql: str) -> bool:
    code = re.sub(r"'(?:[^']|'')*'", "''", sql)
    names = re.findall(r"([\w.]+)\s*\(|::([\w.]+)", code)
    return bool(names) and all((call or cast).startswith("pg_catalog.") for call, cast in names) \
        and not re.search(r"\|\||[=<>~]|\bFROM\b|\bJOIN\b", code)


def test_a_table_named_bare_is_found_where_the_login_looks_and_read_by_the_catalog(asked):
    asked.answers.update({"to_regclass": [{"oid": 16384}], "column_name": [{"schema_name": "shop", "table_name": "orders"}]})
    assert db_inspect.table_info(_request(object="orders"))["object"] == "shop.orders"

    (where, own), (table, theirs) = asked.calls
    assert own is True and _every_name_says_whose_it_is(where)
    assert theirs is False and "a.attrelid = 16384::oid" in table and "to_regclass" not in table


def test_a_table_never_analyzed_is_answered_with_no_number_of_rows(asked):
    """The catalog says -1, which is no number of rows: it broke the answer's own model."""
    asked.answers.update({"to_regclass": [{"oid": 16384}], "column_name": [{"schema_name": "shop", "table_name": "orders"}]})
    assert db_inspect.table_info(_request(object="orders"))["row_count"] is None
    assert "CASE WHEN c.reltuples >= 0 THEN c.reltuples::bigint END AS row_count" in asked.calls[-1][0]


def test_a_table_that_is_not_there_is_said_as_before(asked):
    asked.answers["to_regclass"] = [{"oid": None}]
    with pytest.raises(db_inspect.DbInspectError, match="no table or view 'nothing'"):
        db_inspect.table_info(_request(object="nothing"))


def test_a_routine_named_bare_is_looked_for_in_the_schemas_of_the_logins_path(asked):
    asked.answers.update({"current_schemas": [{"schema_name": "o'brien"}, {"schema_name": "public"}],
                          "pg_get_functiondef": [{"object_name": "public.f", "definition": "x"}]})
    db_inspect.object_source(_request(object="f"))

    (where, own), (source, theirs) = asked.calls
    assert own is True and _every_name_says_whose_it_is(where)
    assert theirs is False and "n.nspname IN ('o''brien', 'public')" in source


def test_a_routine_named_with_its_schema_asks_nothing_first(asked):
    asked.answers["pg_get_functiondef"] = [{"object_name": "shop.f", "definition": "x"}]
    db_inspect.object_source(_request(object="shop.f"))
    assert [own for _sql, own in asked.calls] == [False]


def test_a_plan_is_of_the_statement_as_its_writer_meant_it(asked):
    asked.answers["EXPLAIN"] = [{"plan": "[]"}]
    db_inspect.query_plan(_request(sql_text="SELECT * FROM orders"))
    assert asked.calls == [("EXPLAIN (FORMAT JSON) SELECT * FROM orders", True)]


def test_the_view_of_an_extension_is_named_with_the_schema_it_lies_in(asked):
    asked.answers.update({"pg_extension": [{"schema_name": '"My ext"'}]})
    db_inspect.db_activity(_request(view="top_queries"))
    assert 'FROM "My ext".pg_stat_statements' in asked.calls[-1][0]


def test_without_the_extension_it_is_said_and_nothing_else_is_asked(asked):
    with pytest.raises(db_inspect.DbInspectError, match="CREATE EXTENSION pg_stat_statements"):
        db_inspect.db_activity(_request(view="top_queries"))
    assert len(asked.calls) == 1


# ------------------------------------------------------------------------------------- the statements asked through psql


#: A lab's own first start: its superuser is its only login, and nobody has made anything in it yet.
FIRST_START = {"common/docker_db/templates.py", "common/docker_db/templates/docker/postgres/ha-lab/docker-compose.yml.j2"}


def test_every_psql_of_the_tool_is_told_where_to_look():
    """Commands only: ``psql`` and an option. The scripts are written out whole, so each says it itself."""
    bare = []
    for path in [*PACKAGE.rglob("*.sh"), *PACKAGE.rglob("*.py"), *PACKAGE.rglob("*.j2")]:
        name = path.relative_to(PACKAGE).as_posix()
        if name in FIRST_START or name.startswith("sre/automation/"):
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            code = line.strip()
            if not code.startswith("#") and re.search(r"[\"'( ]psql (?:-(?:U|t|A|d)|\$\{pg_conn)", code) \
                    and "``psql" not in code and f"PGOPTIONS={pg_names.PGOPTIONS} psql" not in code:
                bare.append(f"{name}: {code[:110]}")
    # The person's own command line, shown to them for a lab they made.
    assert [line for line in bare if "connect_template=" not in line] == []


def test_what_is_asked_of_a_restored_cluster_names_the_function_that_takes_any_arguments():
    """``json_build_object`` takes arguments of any type, so one written for these very types fits more closely."""
    assert pg_recovery.SQL.startswith("select pg_catalog.json_build_object(")


def test_the_clock_a_backup_asks_through_run_sql_names_its_functions():
    assert set(re.findall(r"([\w.]+)\(", source_clock._SQL["postgresql"])) == {"pg_catalog.to_char", "pg_catalog.now"}
