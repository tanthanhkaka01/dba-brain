"""What ``copy-schema`` changes, passes over or cannot see on SQL Server is done right or said (2.9.0.7).

A table with a ``rowversion`` column failed in ``with_data``. A check disabled on the source refused rows on the copy. A module's text was
run as it stood, so a copy into another schema wrote the source's schema again - in one database, over the source's own module. And a login
that may not see security policies was given the rows one lets it see, with both counts alike.
"""

from __future__ import annotations

import pytest

from dbabrain.common import schema_copy
from dbabrain.common.schema_copy import SchemaCopyRequest
from dbabrain.lib import mssql_ddl

LOGIN = {"db_type": "sqlserver", "host": "192.0.2.1", "port": 1433, "username": "u", "password": "p"}


class _Cursor:
    """Answers each question of the catalog by a word of it."""

    rowcount = -1

    def __init__(self, answers):
        self.answers, self.sent, self.description, self._rows = answers, [], None, []

    def execute(self, sql, *_args):
        self.sent.append(sql)
        self._rows = next((rows for marker, rows in self.answers if marker in sql), [])
        self.description = [(name,) for name in self._rows[0]] if self._rows else None
        return self

    def fetchall(self):
        return [tuple(row.values()) for row in self._rows]

    def fetchone(self):
        return tuple(self._rows[0].values()) if self._rows else None

    def fetchmany(self, _size=0):
        rows, self._rows = self._rows, []
        return [tuple(row.values()) for row in rows]

    def nextset(self):
        return False


def _plan(answers, dest="shop2", **request):
    cursor = _Cursor(answers)
    return schema_copy.build_plan(cursor, SchemaCopyRequest.from_json({
        "source": {"connection": LOGIN, "database_name": "app", "schema": "shop", "target": "A"},
        "destination": {"connection": LOGIN, "database_name": "app", "schema": dest, "target": "B"}, **request})), cursor


def _module(name, definition, kind="P "):
    return {"name": name, "type": kind, "type_desc": "x", "definition": definition, "run_as_id": None, "run_as_name": None}


@pytest.mark.parametrize("definition, made", [
    ("CREATE PROCEDURE shop.pay AS SELECT 1", "CREATE OR ALTER PROCEDURE [shop2].[pay] AS SELECT 1"),
    ("CREATE   PROC [shop] . [pay] AS SELECT 1", "CREATE OR ALTER PROCEDURE [shop2].[pay] AS SELECT 1"),
    ("-- CREATE PROCEDURE old\nCREATE PROCEDURE pay AS SELECT 1", "-- CREATE PROCEDURE old\nCREATE OR ALTER PROCEDURE [shop2].[pay] AS SELECT 1"),
    ("CREATE PROCEDURE shop.pay_before_a_rename AS SELECT 1", "CREATE OR ALTER PROCEDURE [shop2].[pay] AS SELECT 1")])
def test_a_module_is_made_in_the_destinations_schema_whatever_its_text_calls_it(definition, made):
    plan, _cursor = _plan([("FROM sys.sql_modules m", [_module("pay", definition)])], phases=["modules"])
    [step] = plan["steps"]
    assert step["sql"] == made


def test_a_module_whose_name_cannot_be_found_for_certain_is_left_out_and_named():
    plan, _cursor = _plan([("FROM sys.sql_modules m", [_module("odd", "CREATE PROCEDURE /* not closed shop.odd AS SELECT 1")])], phases=["modules"])
    assert plan["steps"] == [] and [note for note in plan["notes"] if note.startswith("procedure odd: LEFT OUT")]


def test_a_module_that_names_the_sources_schema_in_its_body_is_said_with_how_often():
    text = ("CREATE PROCEDURE shop.pay AS\n-- shop.not_this\nSELECT s.id FROM shop.orders s JOIN [shop].[lines] l ON l.id = s.id\n"
            "WHERE s.note <> 'shop.nor_this' AND EXISTS (SELECT 1 FROM other.shop.third)")
    plan, _cursor = _plan([("FROM sys.sql_modules m", [_module("pay", text), _module("plain", "CREATE PROCEDURE shop.plain AS SELECT 1")])], phases=["modules"])
    said = [note for note in plan["notes"] if "names the schema" in note]
    assert len(said) == 1 and said[0].startswith("procedure pay: its text names the schema shop 2 time(s)") and "not shop2" in said[0]


def test_into_a_schema_of_the_same_name_the_text_is_not_touched():
    text = "CREATE PROCEDURE shop.pay AS SELECT * FROM shop.orders"
    plan, _cursor = _plan([("FROM sys.sql_modules m", [_module("pay", text)])], dest="shop", phases=["modules"])
    assert plan["steps"][0]["sql"] == "CREATE OR ALTER PROCEDURE shop.pay AS SELECT * FROM shop.orders" and plan["notes"] == []


def test_a_constraint_disabled_on_the_source_is_disabled_on_the_copy():
    check = {"name": "ck", "definition": "([n]>(0))", "is_not_trusted": True, "is_disabled": True}
    made = mssql_ddl.guarded(mssql_ddl.guard_object_absent("shop2", "ck"), mssql_ddl.render_check_constraint("shop2", "t", check))
    held = made.split("EXEC(N'", 1)[1]
    assert held.index("ADD CONSTRAINT [ck]") < held.index("ALTER TABLE [shop2].[t] NOCHECK CONSTRAINT [ck]"), "both under one guard"
    key = {"name": "fk", "table": "t", "columns": ["a"], "referenced_schema": "shop2", "referenced_table": "u", "referenced_columns": ["a"],
           "is_not_trusted": True, "is_disabled": True}
    assert "NOCHECK CONSTRAINT [fk];" in mssql_ddl.render_foreign_key("shop2", key)
    for enabled in ({**check, "is_disabled": False}, {key: value for key, value in check.items() if key != "is_disabled"}):
        assert "NOCHECK CONSTRAINT" not in mssql_ddl.render_check_constraint("shop2", "t", enabled)


TABLES = [("FROM sys.security_predicates", []), ("sys.security_policies", [{"sees": 1}]), ("FROM sys.tables t", [{"name": "orders"}]),
          ("SELECT MAX(name)", [{"name": "rv"}]), ("system_type_id <> 189", [{"name": "id"}, {"name": "note"}])]


def test_a_rowversion_is_left_to_the_destination_and_said():
    plan, cursor = _plan(TABLES, phases=["data"], with_data=["orders"])
    [step] = plan["steps"]
    assert step["detail"]["columns"] == ["id", "note"]
    assert [note for note in plan["notes"] if "rv is a rowversion" in note]
    assert not [note for note in plan["notes"] if "security policies" in note]


def test_a_login_that_may_not_see_policies_is_told_what_that_hides():
    answers = [(marker, [{"sees": 0}] if marker == "sys.security_policies" else rows) for marker, rows in TABLES]
    plan, _cursor = _plan(answers, phases=["data"], with_data=["orders"])
    assert [note for note in plan["notes"] if "may not see security policies" in note]
