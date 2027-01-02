"""``copy-schema`` runs as dbabrain's stored login at both ends, commonly an administrator, over objects other people
named and wrote. What they wrote must never run as that login:

* **a type's name is a name.** A SQL Server type called ``int);alter server role sysadmin add member eve;...`` was
  written into ``CREATE TABLE`` as it read, and the destination ran it: its owner at the source became a sysadmin
  of the destination.
* **a plan reads the engine's catalog, not the schema's own functions.** With the source schema in PostgreSQL's
  path before ``pg_catalog``, or as Oracle's ``CURRENT_SCHEMA``, a ``quote_ident`` or a ``DBMS_METADATA`` of that schema
  answered instead of the server's, as the login of the copy. A plan alone made its owner a superuser, a DBA.
* **a routine that ran as its owner does not become the login's.** The owner of a copied routine is the login that ran
  the copy: ``SECURITY DEFINER``, or ``EXECUTE AS OWNER``, would lend that login to everybody who may use the schema.

Each was tried on the engine itself before its fix and after it; these tests hold what was sent.
"""

from __future__ import annotations

import re

import pytest

from dbabrain.common import schema_catalog, schema_copy, schema_copy_engines as E
from dbabrain.common.schema_copy import SchemaCopyRequest
from dbabrain.lib import model_rules, mssql_ddl

HOSTILE_TYPE = "int);alter server role sysadmin add member eve;create table #q(a int"


def _sides(db_type, **extra):
    login = {"db_type": db_type, "host": "192.0.2.1", "port": 1, "username": "u", "password": "p"}
    if db_type == "oracle":
        login["service_name"] = "APP"
    return {"source": {"connection": login, "database_name": "app", "schema": "shop", "target": "A"},
            "destination": {"connection": {**login, "host": "192.0.2.2"}, "database_name": "app", "schema": "shop2",
                            "target": "B"}, **extra}


class _Cursor:
    """Records what it is sent and answers by a marker; an engine's reader asks through ``sql_run.query_rows``."""

    rowcount = -1

    def __init__(self, answers=()):
        self.sent: list[str] = []
        self.answers = list(answers)
        self.description = None
        self._rows: list[dict] = []

    def execute(self, sql, *args):
        self.sent.append(sql)
        self._rows = next((rows for marker, rows in self.answers if marker in sql), [])
        self.description = [(name,) for name in self._rows[0]] if self._rows else None
        return self

    def fetchall(self):
        return [tuple(row.values()) for row in self._rows]

    def fetchmany(self, size=0):
        rows, self._rows = self._rows, []
        return [tuple(row.values()) for row in rows]

    def nextset(self):
        return False

    def close(self):
        pass


class _Connection:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor

    def close(self):
        pass


# ---------------------------------------------------------------------------------- SQL Server: a type's name


def _column(**facts):
    return {"name": "c", "type_name": "int", "type_schema": "sys", "is_user_defined": False, "max_length": 4,
            "precision": 10, "scale": 0, "is_nullable": True, **facts}


def test_a_users_type_is_written_as_a_schema_and_a_name():
    assert mssql_ddl.render_type(_column(type_name="Phone]No", type_schema="app", is_user_defined=True)) == \
        "[app].[Phone]]No]"


def test_a_type_whose_name_is_a_statement_stays_one_name_in_one_create_table():
    statement = mssql_ddl.render_create_table(
        "dbo", "orders", [_column(type_name=HOSTILE_TYPE, type_schema="dbo", is_user_defined=True)], keys=[], storage={})
    assert f"[c] [dbo].[{HOSTILE_TYPE}] NULL" in statement
    # Outside its brackets nothing of the name is left to run.
    assert "alter server role" not in re.sub(r"\[(?:[^\]]|\]\])*\]", "[]", statement)


def test_a_users_type_named_as_the_engines_is_still_the_users():
    """``CREATE TYPE dbo.varchar FROM int`` is allowed: asked by its name first, it became the engine's varchar."""
    column = _column(type_name="varchar", type_schema="dbo", is_user_defined=True, collation_name="Latin1_General_BIN")
    assert mssql_ddl.render_type(column) == "[dbo].[varchar]"
    assert "COLLATE" not in mssql_ddl.render_column(column)


def test_a_type_the_list_does_not_know_is_quoted_and_one_it_knows_is_written_plain():
    assert mssql_ddl.render_type(_column(type_name="int")) == "int"
    assert mssql_ddl.render_type(_column(type_name="somethingnew")) == "[somethingnew]"


def test_a_type_of_the_schema_copied_is_looked_for_in_the_destinations_schema_and_another_in_its_own():
    """The destination is where the operator makes it first; the source's schema need not exist there."""
    cursor = _Cursor([
        ("FROM sys.tables t\n", [{"name": "people"}]),
        ("FROM sys.columns c\n        JOIN sys.types ty", [
            _column(name="p", type_name="phone", type_schema="shop", is_user_defined=True),
            _column(name="a", type_name="amount", type_schema="dbo", is_user_defined=True)])])
    plan = schema_copy.build_plan(cursor, SchemaCopyRequest.from_json(_sides("sqlserver", phases=["tables"])))
    [table] = plan["steps"]
    assert "[p] [shop2].[phone]" in table["sql"] and "[a] [dbo].[amount]" in table["sql"]


def test_the_catalog_is_asked_whose_a_type_is_wherever_a_type_is_read():
    cursor = _Cursor([("sys.partition_parameters", [_column(
        name="pf", boundary_value_on_right=True, fanout=1, type_name=HOSTILE_TYPE, type_schema="dbo", is_user_defined=True)])])
    schema_catalog.table_columns(cursor, "shop", "orders")
    function = schema_catalog.partition_function(cursor, "pf")
    for sql in (cursor.sent[0], cursor.sent[1]):
        assert "ts.name AS type_schema, ty.is_user_defined" in sql and "ts.schema_id = ty.schema_id" in sql
    assert function["parameter_type"] == f"[dbo].[{HOSTILE_TYPE}]"


def test_the_query_that_orders_the_modules_is_one_case_expression():
    """Its arms were joined with commas, so SQL Server refused it (102) - and with it every copy and every plan."""
    cursor = _Cursor()
    schema_catalog.modules(cursor, "shop")
    order = cursor.sent[0].split("ORDER BY ", 1)[1]
    assert re.fullmatch(r"CASE RTRIM\(o\.type\)( WHEN N'[A-Z]+' THEN \d)+ ELSE 99 END, o\.name\s*", order)


# ----------------------------------------------------------------------------------- whose names a plan reads by


PG_ANSWERS = [
    ("AS sequences", [{"tables": 0}]),
    ("quote_ident('shop')", [{"q": "shop"}]),
    ("FROM pg_namespace WHERE nspname", [{"x": 1}]),
    ("current_database()", [{"database_name": "app", "server_name": "s", "version": "v"}]),
    ("pg_try_advisory_lock", [{"got": True}]),
    ("c.relkind IN ('v', 'm')", [
        {"name": "v", "kind": "view", "oid": 7, "definer": False},
        {"name": "f", "kind": "function", "oid": 9, "definer": True},
        {"name": "g", "kind": "function", "oid": 10, "definer": False}]),
    ("pg_get_partkeydef", [{"oid": 1, "name": "orders", "kind": "r", "is_partition": False, "persistence": "p",
                            "partkey": None, "bound": None, "parent": None, "options": None}]),
    ("pg_get_viewdef", [{"def": " SELECT 1;", "options": None}]),
    ("pg_get_functiondef(q.oid) AS def", [{"def": "CREATE OR REPLACE FUNCTION shop.f(a integer)\n RETURNS integer\n"
                                                  " SECURITY DEFINER\nAS $f$ SELECT 'SECURITY DEFINER' $f$\n",
                                           "args": "a integer"}]),
    ("format_type(q.atttypid", [{"name": "id", "type": "integer", "not_null": True, "identity": "a", "generated": "",
                                 "default_expr": None, "collation": None}]),
    ("count(*) AS n", [{"n": 0}]),
]


@pytest.fixture
def two_ends(monkeypatch):
    """The two connections of a copy, each with its own cursor; the plan's answers come from the source's."""
    def run(db_type, answers, **extra):
        source, dest = _Cursor(answers), _Cursor(answers)
        monkeypatch.setattr(E, "_connect", lambda engine, endpoint, request:
                            _Connection(source if endpoint.target == "A" else dest))
        return schema_copy.copy_schema(_sides(db_type, **extra)), source.sent, dest.sent
    return run


def test_on_postgresql_a_plan_reads_every_bare_name_from_the_catalog(two_ends):
    _, source, dest = two_ends("postgresql", PG_ANSWERS)
    assert source[0] == "SET search_path = pg_catalog"
    assert [sql for sql in source[1:] if sql.lstrip().upper().startswith("SET ")] == ["SET constraint_exclusion = off"]
    assert dest == []


def test_on_postgresql_a_definition_is_rendered_under_its_schema_by_names_already_bound(two_ends):
    """The path changes inside the statement, once its names are the catalog's - never in a statement before it."""
    renders = re.compile(r"\b(pg_get_\w+|format_type)\(")
    _, source, _ = two_ends("postgresql", PG_ANSWERS)
    rendering = [sql for sql in source if renders.search(sql) and "pg_sequence" not in sql]
    assert len(rendering) >= 8
    for sql in rendering:
        selected, rows = sql.split("FROM (SELECT s.*, set_config('search_path', '\"shop\"', true) AS path", 1)
        assert renders.search(selected) and not renders.search(rows)
        assert " s OFFSET 0) q" in rows


def test_on_postgresql_the_destination_is_written_with_its_schema_alone_and_read_by_the_catalog(two_ends):
    _, _, dest = two_ends("postgresql", PG_ANSWERS, mode="apply")
    paths = [sql for sql in dest if "SET search_path" in sql]
    assert dest[0] == paths[0] == "SET search_path = pg_catalog"
    # Not `"shop2", pg_catalog`: named second, the catalog is searched second and the schema's functions first.
    assert paths[1:] == ['SET search_path = "shop2"', "SET search_path = pg_catalog"]
    assert any("AS sequences" in sql for sql in dest[dest.index(paths[1]) + 1:][-4:])


def test_on_postgresql_a_sequence_is_moved_by_the_catalogs_setval():
    cursor = _Cursor()
    E.PostgreSQL().after_data(cursor, "shop2", {"table": "orders", "identity": ["id"]})
    called = set(re.findall(r"([\w.]+)\(", cursor.sent[0]))
    assert called == {"pg_catalog.setval", "pg_catalog.pg_get_serial_sequence", "pg_catalog.max"}


ORA_ANSWERS = [
    ("all_users", [{"x": 1}]), ("SERVICE_NAME", [{"database_name": "app", "server_name": "s"}]),
    ("all_tables t\n", [{"name": "ORDERS"}]), ("GET_DDL", [{"ddl": "CREATE TABLE x"}]),
    ("object_type AS kind", [{"name": "P", "kind": "PROCEDURE"}]), ("COUNT(*) AS n", [{"n": 0}]),
    ("invalid_objects", [{"tables": 1}]), ("all_sequences WHERE", [{"name": "SQ"}]),
    ("SELECT trigger_name", [{"name": "T", "table_name": "ORDERS", "status": "ENABLED"}]),
]


def test_on_oracle_every_object_of_the_server_is_named_with_its_owner_at_both_ends(two_ends):
    """Under CURRENT_SCHEMA a schema's own DBMS_METADATA stands before the public synonym."""
    _, source, dest = two_ends("oracle", ORA_ANSWERS, mode="apply", with_data=["*"])
    assert len(source) > 10 and len(dest) > 5
    bare = re.compile(r"(?<![\w.$'])(all_\w+|dba_\w+|database_properties|dual|DBMS_\w+)\b", re.IGNORECASE)
    assert [sql for sql in source + dest if bare.search(sql)] == []


def test_on_oracle_the_source_is_never_read_as_its_own_schema(two_ends):
    _, source, dest = two_ends("oracle", ORA_ANSWERS, mode="apply")
    assert not [sql for sql in source if "CURRENT_SCHEMA" in sql]
    assert 'ALTER SESSION SET CURRENT_SCHEMA = "SHOP2"' in dest


# ------------------------------------------------------------------------------- whose rights a copied routine has


def _steps(answer):
    return {step["name"]: step["sql"] for step in answer["plan"]["steps"]}


def test_on_postgresql_a_definer_function_runs_with_its_callers_rights_from_its_first_moment(two_ends):
    answer, _, _ = two_ends("postgresql", PG_ANSWERS)
    # One statement string is one transaction: nobody can call it between the two.
    assert _steps(answer)["function f"].endswith(
        "$f$;\nALTER ROUTINE \"shop2\".\"f\"(a integer) SECURITY INVOKER")
    assert "SECURITY INVOKER" not in _steps(answer)["function g"]


def test_the_plan_names_each_one_and_says_how_to_keep_it(two_ends):
    answer, _, _ = two_ends("postgresql", PG_ANSWERS)
    notes = answer["plan"]["notes"]
    assert notes.count("function f: caller's rights") == 1
    assert not [note for note in notes if note.startswith("function g:")]
    assert any("keep_definer_rights: true keeps it" in note for note in notes)


def test_a_request_that_keeps_them_copies_them_as_written_and_is_told_whose_rights_they_have(two_ends):
    answer, _, _ = two_ends("postgresql", PG_ANSWERS, keep_definer_rights=True)
    assert "ALTER ROUTINE" not in _steps(answer)["function f"]
    assert "function f: owner's rights" in answer["plan"]["notes"]
    assert any(note.startswith("keep_definer_rights is true") for note in answer["plan"]["notes"])


def _module(name, definition, *, run_as_id=None, run_as_name=None, kind="P "):
    return {"name": name, "type": kind, "type_desc": "x", "definition": definition, "run_as_id": run_as_id,
            "run_as_name": run_as_name}


SQLSERVER_MODULES = [
    _module("total", "CREATE FUNCTION app.total() RETURNS int WITH EXEC AS SELF AS BEGIN RETURN 1 END", run_as_id=5,
            run_as_name="eve", kind="FN"),
    _module("pay", "CREATE PROCEDURE app.pay WITH EXECUTE AS OWNER AS SELECT 'EXECUTE AS OWNER'", run_as_id=-2),
    _module("odd", "CREATE PROCEDURE app.odd -- a\u2028WITH EXECUTE AS OWNER\nAS EXECUTE AS CALLER", run_as_id=-2),
    _module("plain", "CREATE PROCEDURE app.plain AS EXECUTE AS USER = 'x'"),
]


def _sqlserver_plan(**extra):
    cursor = _Cursor([("FROM sys.sql_modules m", SQLSERVER_MODULES)])
    plan = schema_copy.build_plan(cursor, SchemaCopyRequest.from_json(_sides("sqlserver", phases=["modules"], **extra)))
    return {step["name"]: step["sql"] for step in plan["steps"]}, plan["notes"], cursor.sent


def test_on_sql_server_a_module_with_execute_as_runs_with_its_callers_rights():
    steps, notes, sent = _sqlserver_plan()
    assert steps["pay"] == "CREATE OR ALTER PROCEDURE [shop2].[pay] WITH EXECUTE AS CALLER AS SELECT 'EXECUTE AS OWNER'"
    assert "RETURNS int WITH EXECUTE AS CALLER AS BEGIN" in steps["total"]
    assert steps["plain"].endswith("AS EXECUTE AS USER = 'x'"), "a module of its caller's rights is copied as it is"
    assert ["function total: caller's rights", "procedure pay: caller's rights"] == [n for n in notes if n.endswith("caller's rights")]
    assert any("m.execute_as_principal_id AS run_as_id" in sql for sql in sent), "the catalog says who has one, not the text"


def test_on_sql_server_one_whose_text_can_be_read_two_ways_is_left_out_and_named():
    """SQL Server may end a comment where this does not: the clause it obeys would stay, and the body's be changed."""
    steps, notes, _ = _sqlserver_plan()
    assert "odd" not in steps
    assert [note for note in notes if note.startswith("procedure odd: LEFT OUT")]


def test_on_sql_server_a_request_that_keeps_them_is_told_whose_rights_each_has():
    steps, notes, _ = _sqlserver_plan(keep_definer_rights=True)
    assert "WITH EXECUTE AS OWNER AS SELECT" in steps["pay"] and "WITH EXEC AS SELF" in steps["total"] and "odd" in steps
    assert {"function total: user eve's rights", "procedure pay: owner's rights"} <= set(notes)


@pytest.mark.parametrize("definition, changed", [
    # A parameter called @exec of a type called owner stands before the clause; the body runs one as a statement.
    ("CREATE PROC p @exec AS owner = NULL WITH RECOMPILE, EXECUTE AS OWNER AS EXECUTE AS CALLER",
     "CREATE PROC p @exec AS owner = NULL WITH RECOMPILE, EXECUTE AS CALLER AS EXECUTE AS CALLER"),
    ("/* EXECUTE AS OWNER /* nested */ */ CREATE PROC [EXECUTE AS SELF] -- EXEC AS OWNER\r\nWITH EXEC\r\n AS N'o''brien' AS SELECT 1",
     "/* EXECUTE AS OWNER /* nested */ */ CREATE PROC [EXECUTE AS SELF] -- EXEC AS OWNER\r\nWITH EXECUTE AS CALLER AS SELECT 1"),
    ("CREATE PROC p WITH EXECUTE /* whose */ AS OWNER AS SELECT 1", "CREATE PROC p WITH EXECUTE AS CALLER AS SELECT 1"),
    ("CREATE PROC p AS SELECT 'not closed EXECUTE AS OWNER", ""),
    ("CREATE PROC p -- one\rWITH EXECUTE AS OWNER\nAS EXECUTE AS CALLER", ""),
    ("CREATE PROC p AS SELECT 1", ""),
    ("", ""),
])
def test_the_clause_changed_is_the_headers_and_nothing_else_is(definition, changed):
    assert mssql_ddl.with_the_callers_rights(definition) == changed


ROUTINE_BODY = "BEGIN\n  -- SQL SECURITY DEFINER\n  SELECT ')';\nEND"
MY_ANSWERS = [
    ("information_schema.schemata", [{"x": 1, "cs": "utf8mb4", "co": "utf8mb4_bin"}]),
    ("information_schema.routines WHERE routine_schema = 'shop'\n", [
        {"name": "v", "kind": "view", "security": "DEFINER", "body": None},
        {"name": "vi", "kind": "view", "security": "INVOKER", "body": None},
        {"name": "p", "kind": "procedure", "security": "DEFINER", "body": ROUTINE_BODY},
        {"name": "odd", "kind": "function", "security": "DEFINER", "body": "not what SHOW CREATE ends with"}]),
    ("table_type = 'BASE TABLE' ORDER BY", [{"name": "orders"}]),
    ("SHOW CREATE TABLE", [{"Table": "orders", "Create Table": "CREATE TABLE `orders` (`id` int)"}]),
    ("SHOW CREATE VIEW `shop`.`v`", [{"View": "v", "Create View": "CREATE ALGORITHM=UNDEFINED DEFINER=`eve`@`%` SQL "
                                      "SECURITY DEFINER VIEW `v` AS select 'SQL SECURITY DEFINER VIEW ' AS `x`"}]),
    ("SHOW CREATE VIEW", [{"View": "vi", "Create View": "CREATE ALGORITHM=UNDEFINED DEFINER=`eve`@`%` SQL "
                                                        "SECURITY INVOKER VIEW `vi` AS select 1 AS `x`"}]),
    ("SHOW CREATE PROCEDURE", [{"Procedure": "p", "sql_mode": "", "Create Procedure":
                                "CREATE DEFINER=`eve`@`%` PROCEDURE `p`(IN a enum('x)','y'))\n    COMMENT 'c'\n"
                                + ROUTINE_BODY}]),
    ("SHOW CREATE FUNCTION", [{"Function": "odd", "sql_mode": "", "Create Function": "CREATE FUNCTION `odd`() ..."}]),
    ("information_schema.triggers\n", [{"name": "trg", "table_name": "orders"}]),
    ("SHOW CREATE TRIGGER", [{"Trigger": "trg", "sql_mode": "", "SQL Original Statement":
                              "CREATE DEFINER=`eve`@`%` TRIGGER `trg` BEFORE INSERT ON `orders` FOR EACH ROW SET @x=1"}]),
    ("information_schema.events", [{"n": 0}]),
]


def test_on_mysql_a_view_and_a_routine_run_with_their_callers_rights(two_ends):
    answer, _, _ = two_ends("mysql", MY_ANSWERS)
    steps = _steps(answer)
    assert steps["view v"] == ("CREATE OR REPLACE ALGORITHM=UNDEFINED SQL SECURITY INVOKER VIEW `v` AS select "
                               "'SQL SECURITY DEFINER VIEW ' AS `x`")
    # The clause stands before the body, which is found by the catalog's own copy of it, not by reading parentheses.
    assert steps["procedure p"] == ("CREATE PROCEDURE `p`(IN a enum('x)','y'))\n    COMMENT 'c'\n"
                                    "SQL SECURITY INVOKER\n" + ROUTINE_BODY)
    assert {"view v: caller's rights", "procedure p: caller's rights"} <= set(answer["plan"]["notes"])
    assert not [note for note in answer["plan"]["notes"] if note.startswith("view vi:")]


def test_on_mysql_what_cannot_have_its_callers_rights_is_left_out_and_named(two_ends):
    answer, _, _ = two_ends("mysql", MY_ANSWERS)
    assert not {"trigger orders.trg", "function odd"} & set(_steps(answer))
    said = [note for note in answer["plan"]["notes"] if "LEFT OUT" in note]
    assert [note.split(":")[0] for note in said] == ["function odd", "trigger orders.trg"]


def test_on_mysql_a_request_that_keeps_them_carries_the_trigger_too(two_ends):
    answer, _, _ = two_ends("mysql", MY_ANSWERS, keep_definer_rights=True)
    steps = _steps(answer)
    assert "SQL SECURITY DEFINER VIEW `v`" in steps["view v"] and "SECURITY" not in steps["procedure p"].split("BEGIN")[0]
    assert steps["trigger orders.trg"].startswith("CREATE TRIGGER `trg`") and "function odd" in steps
    assert "trigger orders.trg: owner's rights" in answer["plan"]["notes"]


# --------------------------------------------------------------------------------------- the answer of a copy done


def test_the_answer_of_an_applied_copy_is_the_one_declared(two_ends):
    """``destination`` was declared a text and answered as an object: a copy that had been made said it failed."""
    answer, _, _ = two_ends("postgresql", PG_ANSWERS, mode="apply")
    assert answer["destination"]["database_name"] == "app" and "assert_dest_instance" in answer["destination"]["warning"]
    assert model_rules.problems("output_copy_schema", answer) == []


def test_a_plan_in_lines_names_where_it_would_go():
    text = schema_copy.format_plan({"source": "A/app.shop", "destination": "B/app.shop2"})
    assert "dest   : B/app.shop2" in text
