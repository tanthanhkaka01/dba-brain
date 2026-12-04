"""An agent reads a table, an object and a plan before it writes a query (1.1.0, 1.421).

At least 8 of 22 failed MCP `run-sql` calls on 2026-11-22 were *Invalid column name*: the model wrote
a column it had not read. `table-info`, `object-source`, `db-activity` and `query-plan` answer what it
needed, each with SQL of `common.db_inspect` - so what is held here is what reaches that SQL:

* a name is a name, written as a literal - no quote, comment or separator gets in;
* `query-plan` compiles one statement and never runs it: no GO line, no setting that turns
  SHOWPLAN off, no second statement after an EXPLAIN; Oracle has none (EXPLAIN PLAN writes);
* a view or a row cap the command does not know is refused by name.

That the SQL reads what it should was run on SQL Server 2022, PostgreSQL 18, Oracle 23 and MySQL on
2026-11-23: a WAITFOR of 8 s and a pg_sleep(8) came back from query-plan in 0.2 s.
"""

from __future__ import annotations

import pytest

from dbabrain.common import db_inspect as D


@pytest.mark.parametrize(("raw", "schema", "name"), [
    ("orders", "", "orders"), ("dbo.orders", "dbo", "orders"), ("[dbo].[Order Lines]", "dbo", "Order Lines"),
    ('"Sales"."Order.Lines"', "Sales", "Order.Lines"), ("db.dbo.t", "dbo", "t"), ("`app`.`t`", "app", "t"),
])
def test_a_name_is_read_as_its_parts(raw, schema, name):
    assert D._object({"object": raw})[1:] == (schema, name)


@pytest.mark.parametrize("raw", ["", "t'; DROP TABLE x --", "t; DROP", "t -- x", "a.b.c.d", "t\nGO", "t/*x*/"])
def test_what_is_not_a_name_never_reaches_the_sql(raw):
    with pytest.raises(D.DbInspectError):
        D._object({"object": raw})


@pytest.mark.parametrize("engine", ["sqlserver", "postgresql", "oracle", "mysql"])
def test_every_engine_writes_the_name_as_a_literal(engine):
    sql = D._table_sql(engine, "dbo.Orders", "dbo", "Orders")
    assert "'" in sql and ";" not in sql.replace("';", "")


@pytest.mark.parametrize("text", ["SELECT 1\nGO\nDELETE t", "SET SHOWPLAN_XML OFF", "select 1\n  go  \n",
                                  "SET NOEXEC OFF", "SET PARSEONLY ON", "SET FMTONLY ON"])
def test_a_sql_server_statement_cannot_turn_the_showplan_off(text):
    with pytest.raises(D.DbInspectError, match="SHOWPLAN"):
        D._statement({"sql_text": text}, "sqlserver")


@pytest.mark.parametrize("engine", ["postgresql", "mysql"])
def test_explain_takes_one_statement_and_a_second_is_refused(engine):
    assert D._statement({"sql_text": "SELECT 1;"}, engine) == "SELECT 1"
    with pytest.raises(D.DbInspectError, match="one statement"):
        D._statement({"sql_text": "SELECT 1; DELETE FROM t"}, engine)


def test_a_statement_is_required():
    with pytest.raises(D.DbInspectError, match="sql_text"):
        D._statement({"sql_text": "  "}, "sqlserver")


@pytest.mark.parametrize("value", [0, 1001, "5", True, 2.5])
def test_the_row_cap_is_a_whole_number_from_1_to_1000(value):
    with pytest.raises(D.DbInspectError, match="max_rows"):
        D._limit({"max_rows": value})


def test_every_view_is_answered_on_sql_server_postgresql_and_oracle():
    assert {view for e, view in D._ACTIVITY if e == "sqlserver"} == set(D.VIEWS)
    for engine in ("postgresql", "oracle"):
        assert {view for e, view in D._ACTIVITY if e == engine} == set(D.VIEWS) - set(D.SQLSERVER_ONLY_VIEWS), engine


def test_the_deadlocks_view_counts_deadlocks_and_answers_a_row_per_process(monkeypatch):
    """Claude bench S10 (2026-12-03): every agent wrote the system_health XQuery by hand. max_rows counts
    deadlocks, so the rows asked of the server leave room for each one's two or more processes."""
    asked = {}

    def run(parsed, sql, *, database, max_rows):
        asked.update(sql=sql, max_rows=max_rows)
        return [[{"deadlock_utc": "2026-12-03T00:00:00", "victim": 1, "session_id": 55},
                 {"deadlock_utc": "2026-12-03T00:00:00", "victim": 0, "session_id": 53}]]

    monkeypatch.setattr(D, "_setup", lambda request, command: ({"database": "master"}, {"server_id": "S"}, "sqlserver"))
    monkeypatch.setattr(D, "_run", run)
    answer = D.db_activity({"server_id": "S", "view": "deadlocks", "max_rows": 3})
    assert "xml_deadlock_report" in asked["sql"] and "TOP (3)" in asked["sql"] and asked["max_rows"] == 24
    assert answer["count"] == 2 and answer["rows"][0]["victim"] == 1


def _errorlog(monkeypatch, request, *, fail=None):
    asked = {}

    def run(parsed, sql, *, database, max_rows):
        if fail:
            raise D.DbInspectError(fail)
        asked.update(sql=sql, max_rows=max_rows)
        return [[{"log_time": "2026-10-18T09:11:00", "process_info": "Server", "text": "SQL Server is starting"}]]

    monkeypatch.setattr(D, "_setup", lambda request, command: ({"database": "master"}, {"server_id": "S"}, "sqlserver"))
    monkeypatch.setattr(D, "_run", run)
    return D.db_activity({"server_id": "S", "view": "errorlog", **request}), asked


def test_the_errorlog_view_reads_the_log_asked_newest_line_first(monkeypatch):
    """Claude bench round 2 (2026-12-03): an outage is traced in the error log, and an agent on MCP had no way to it -
    run-sql refuses sp_readerrorlog, an EXEC. The view reads it; log_number picks a log from before a restart."""
    answer, asked = _errorlog(monkeypatch, {"log_number": 2, "search": "starting", "max_rows": 10})
    assert "sp_readerrorlog 2, 1, N'starting';" in asked["sql"] and "TOP (10)" in asked["sql"]
    assert "ORDER BY log_date DESC" in asked["sql"]
    assert answer["log_number"] == 2 and answer["search"] == "starting" and answer["rows"][0]["text"] == "SQL Server is starting"


def test_the_errorlog_view_reads_the_current_log_by_default_and_quotes_a_search(monkeypatch):
    _, asked = _errorlog(monkeypatch, {})
    assert "sp_readerrorlog 0, 1, NULL;" in asked["sql"]
    _, asked = _errorlog(monkeypatch, {"search": "it's down"})
    assert "N'it''s down'" in asked["sql"]


@pytest.mark.parametrize("request_", [{"log_number": -1}, {"log_number": 100}, {"log_number": True},
                                      {"log_number": "1"}, {"search": "x" * 201}, {"search": 5}])
def test_an_errorlog_field_out_of_range_is_refused(monkeypatch, request_):
    with pytest.raises(D.DbInspectError):
        _errorlog(monkeypatch, request_)


def test_errorlog_fields_on_another_view_are_refused_not_ignored(monkeypatch):
    monkeypatch.setattr(D, "_setup", lambda request, command: ({"database": "master"}, {"server_id": "S"}, "sqlserver"))
    with pytest.raises(D.DbInspectError, match="belong to view errorlog"):
        D.db_activity({"server_id": "S", "view": "requests", "search": "x"})


def test_a_login_that_may_not_read_the_log_is_told_the_grant_it_needs(monkeypatch):
    denied = "The EXECUTE permission was denied on the object 'sp_readerrorlog' (229)"
    with pytest.raises(D.DbInspectError, match="VIEW ANY ERROR LOG"):
        _errorlog(monkeypatch, {}, fail=denied)


def test_a_view_another_engine_does_not_have_is_refused_by_name(monkeypatch):
    monkeypatch.setattr(D, "_setup", lambda request, command: ({"database": "app"}, {"server_id": "S"}, "postgresql"))
    with pytest.raises(D.DbInspectError, match="no 'deadlocks' view for postgresql"):
        D.db_activity({"server_id": "S", "view": "deadlocks"})


def test_the_plan_summary_names_the_cost_the_costliest_operator_and_the_missing_index():
    plan = ('<ShowPlanXML xmlns="http://schemas.microsoft.com/sqlserver/2004/07/showplan"><StmtSimple '
            'StatementSubTreeCost="2.5"><MissingIndexGroup Impact="88.1"><MissingIndex Schema="[dbo]" Table="[t]">'
            '<ColumnGroup Usage="EQUALITY"><Column Name="[a]"/><Column Name="[b]"/></ColumnGroup><ColumnGroup '
            'Usage="INCLUDE"><Column Name="[c]"/></ColumnGroup></MissingIndex></MissingIndexGroup>'
            '<RelOp PhysicalOp="Index Scan" LogicalOp="Index Scan" EstimateRows="10" EstimatedTotalSubtreeCost="2.4"/>'
            '<RelOp PhysicalOp="Sort" LogicalOp="Sort" EstimateRows="10" EstimatedTotalSubtreeCost="2.5"/></StmtSimple>'
            '</ShowPlanXML>')
    summary = D._sqlserver_plan_summary(plan)

    assert summary["estimated_cost"] == 2.5 and summary["top_operators"][0]["operator"] == "Sort"
    assert summary["missing_indexes"] == [{"impact_pct": 88.1, "table": "dbo.t", "equality": "a, b",
                                           "inequality": "", "include": "c"}]
