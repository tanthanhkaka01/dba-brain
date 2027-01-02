"""`compare-databases`: two databases side by side, rows per table and the tables only one side has (G-06, 2.1).

What ORD 504 had lost was shown by a hand-written row-count comparison of the restored copy against the live
database - the answer an incident restore owes its requester. These hold that comparison: a table whose rows
differ says by how many, a table one side lacks is named on its side, a name differing only in case is one table,
and the requests that cannot be one comparison are refused before anything connects.
"""

from __future__ import annotations

import pytest

from dbabrain.common import database_compare, sql_run
from dbabrain.common.database_compare import CompareError, compare_databases

_LOGIN = {"db_type": "sqlserver", "host": "192.0.2.10", "port": 1433, "username": "u", "password": "p",
          "server_id": "LAB"}

#: rows per database, as the catalog would answer them
_CATALOG = {
    "SALES": [("dbo", "Orders", 1200), ("dbo", "Customers", 50), ("dbo", "AuditTrail", 9)],
    "SALES_restored": [("dbo", "orders", 1150), ("dbo", "Customers", 50), ("dbo", "Staging", 3)],
}


class _Cursor:
    def __init__(self, database: str, counted: list[str]) -> None:
        self.database, self.counted = database, counted


class _Connection:
    def __init__(self, database: str, counted: list[str]) -> None:
        self.database, self.counted = database, counted

    def cursor(self):
        return _Cursor(self.database, self.counted)

    def close(self):
        return None


@pytest.fixture
def catalog(monkeypatch):
    counted: list[str] = []
    monkeypatch.setattr(sql_run, "connect_target",
                        lambda resolved, **_: _Connection(str(resolved.get("database_name") or ""), counted))
    monkeypatch.setattr(sql_run, "query_rows", lambda cursor, sql, **_: [
        {"schema_name": s, "table_name": t, "row_count": n} for s, t, n in _CATALOG[cursor.database]])
    # What a count would run is asked of the catalog first (2.11): nothing, unless a test says so.
    monkeypatch.setattr(database_compare.schema_catalog, "filtered_tables", lambda _cursor, _schema: {})

    def count(cursor, sql, **_):
        counted.append(f"{cursor.database}: {sql}")
        return 7

    monkeypatch.setattr(sql_run, "query_value", count)
    return counted


def _request(**more):
    return {"source": {"connection": _LOGIN, "database_name": "SALES"},
            "destination": {"database_name": "SALES_restored"}, **more}


def test_a_table_whose_count_runs_its_owners_code_is_named_and_not_counted(catalog, monkeypatch):
    monkeypatch.setattr(database_compare.schema_catalog, "filtered_tables", lambda cursor, _schema: {"Customers": "p"} if cursor.database == "SALES" else {})
    answer = compare_databases(_request(exact=True))
    assert answer["not_counted"] == [{"side": "source", "table": "dbo.Customers", "why": "the security policy p filters it"}]
    [customers] = [table for table in answer["tables"] if table["table"] == "dbo.Customers"]
    assert customers == {"table": "dbo.Customers", "source_rows": None, "destination_rows": 7, "difference": None}
    assert not [sql for sql in catalog if sql.startswith("SALES:") and "Customers" in sql]


def test_with_consent_every_table_is_counted(catalog, monkeypatch):
    monkeypatch.setattr(database_compare.schema_catalog, "filtered_tables", lambda _cursor, _schema: {"Customers": "p"})
    assert compare_databases(_request(exact=True, run_source_code=True))["not_counted"] == []
    assert [sql for sql in catalog if "Customers" in sql]


def test_on_postgresql_what_a_partition_runs_its_parent_runs(monkeypatch):
    answers = {"row_security_active": [{"name": "guarded"}], "pg_inherits": [{"child": "p1", "parent": "p"}, {"child": "p", "parent": "top"}]}
    monkeypatch.setattr(sql_run, "query_rows", lambda _cursor, sql, **_: next(rows for word, rows in answers.items() if word in sql))
    monkeypatch.setattr(database_compare.schema_copy_engines.PostgreSQL, "source_code", lambda *_a: {
        ("index", "p1", "ix"): {"calls": "app.f", "on_read": True}, ("check", "other", "ck"): {"calls": "app.g", "on_read": False}})
    found = database_compare._runs_when_counted(object(), "postgresql", "app")
    assert set(found) == {"guarded", "p1", "p", "top"} and "index ix calls app.f" in found["p"]


def test_a_table_whose_rows_differ_says_by_how_many(catalog):
    answer = compare_databases(_request())

    assert answer["tables"] == [
        {"table": "dbo.Customers", "source_rows": 50, "destination_rows": 50, "difference": 0},
        {"table": "dbo.Orders", "source_rows": 1200, "destination_rows": 1150, "difference": -50},
    ]
    assert (answer["same_count"], answer["differing_count"]) == (1, 1)
    assert answer["rows_from"].startswith("sys.partitions")


def test_a_table_one_side_lacks_is_named_on_its_side(catalog):
    answer = compare_databases(_request())

    assert answer["only_in_source"] == [{"table": "dbo.AuditTrail", "rows": 9}]
    assert answer["only_in_destination"] == [{"table": "dbo.Staging", "rows": 3}]


def test_the_tables_asked_for_are_the_only_ones_read(catalog):
    answer = compare_databases(_request(tables=["*order*"]))

    assert [item["table"] for item in answer["tables"]] == ["dbo.Orders"]
    assert answer["only_in_source"] == answer["only_in_destination"] == []


def test_exact_counts_every_table_on_both_sides(catalog):
    answer = compare_databases(_request(exact=True, tables=["dbo.Customers"]))

    assert answer["rows_from"] == "COUNT(*) per table"
    assert catalog == ["SALES: SELECT COUNT(*) FROM [dbo].[Customers]",
                       "SALES_restored: SELECT COUNT(*) FROM [dbo].[Customers]"]


def test_one_database_compared_with_itself_is_refused(catalog):
    with pytest.raises(CompareError, match="same database"):
        compare_databases({"source": {"connection": _LOGIN, "database_name": "SALES"},
                           "destination": {"database_name": "SALES"}})


def test_each_side_names_its_database(catalog):
    with pytest.raises(CompareError, match="database_name"):
        compare_databases({"source": {"connection": _LOGIN, "database_name": "SALES"}, "destination": {}})


def test_a_source_without_its_login_is_refused_before_anything_connects(monkeypatch):
    monkeypatch.setattr(sql_run, "connect_target", lambda *_a, **_k: pytest.fail("connected"))
    with pytest.raises(CompareError):
        compare_databases({"source": {"target": "LAB", "database_name": "SALES"},
                           "destination": {"database_name": "SALES_restored"}})


@pytest.mark.parametrize("engine, quoted", [("sqlserver", "[a]]b]"), ("mysql", "`a``b`"), ("postgresql", '"a""b"'),
                                            ("oracle", '"a""b"')])
def test_a_counted_name_is_quoted_the_engine_s_way(engine, quoted):
    name = {"sqlserver": "a]b", "mysql": "a`b"}.get(engine, 'a"b')
    assert database_compare._quoted(engine, name) == quoted


def test_a_database_that_is_not_there_is_named(monkeypatch):
    def connect(resolved, **_):
        raise sql_run.SqlRunError(f"Cannot open database \"{resolved.get('database_name')}\" requested by the login")

    monkeypatch.setattr(sql_run, "connect_target", connect)

    with pytest.raises(Exception, match="SALES_gone"):
        compare_databases({**_request(), "source": {"connection": _LOGIN, "database_name": "SALES_gone"}})
