"""An agent reads a table, an object and a plan before it writes a query (1.1.0, 1.421).

At least 8 of 22 failed MCP `run-sql` calls on 2026-11-22 were *Invalid column name*: the model wrote
a column it had not read. `table-info`, `object-source`, `db-activity` and `query-plan` answer what it
needed, each with SQL of `common.db_inspect` - so what is held here is what reaches that SQL:

* a name is a name, written as a literal - no quote, comment or separator gets in;
* `query-plan` compiles one statement and never runs it: no GO line, no setting that turns
  SHOWPLAN off, no second statement after an EXPLAIN (nor a GO line, whose EXPLAIN PLAN rows go to the
  session's PLAN_TABLE and are rolled back - ORD 516, E3);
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


@pytest.mark.parametrize("engine", ["postgresql", "mysql", "oracle"])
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


def test_mysql_answers_who_blocks_whom_what_each_waits_on_and_its_last_deadlock():
    """ORD 516, E2 and E3 (2026-12-08): MySQL answered requests and top_queries only; now every view."""
    assert {view for e, view in D._ACTIVITY if e == "mysql"} == set(D.VIEWS)
    # The consumer of events_waits_current ships OFF - a default server would answer nothing; the process list
    # does, with InnoDB's lock wait named (its state alone reads "updating").
    assert "events_waits_current" not in D._ACTIVITY[("mysql", "waits")]
    assert "'innodb row lock wait'" in D._ACTIVITY[("mysql", "waits")]


#: `SHOW ENGINE INNODB STATUS` after a deadlock staged on a MySQL 8.4.13 lab container (2026-12-08): two sessions
#: updating rows 1 and 2 in opposite order. The record bytes are cut; the rest is as the server printed it.
INNODB_STATUS = """
=====================================
------------------------
LATEST DETECTED DEADLOCK
------------------------
2026-12-08 05:00:55 139393868215872
*** (1) TRANSACTION:
TRANSACTION 2845, ACTIVE 4 sec starting index read
mysql tables in use 1, locked 1
LOCK WAIT 3 lock struct(s), heap size 1128, 2 row lock(s), undo log entries 1
MySQL thread id 16, OS thread handle 139393840924224, query id 60 localhost root updating
UPDATE proof_e2 SET v=v+1 WHERE id=2

*** (1) HOLDS THE LOCK(S):
RECORD LOCKS space id 3 page no 4 n bits 72 index PRIMARY of table `lab`.`proof_e2` trx id 2845 lock_mode X locks rec but not gap
Record lock, heap no 2 PHYSICAL RECORD: n_fields 4; compact format; info bits 0


*** (1) WAITING FOR THIS LOCK TO BE GRANTED:
RECORD LOCKS space id 3 page no 4 n bits 72 index PRIMARY of table `lab`.`proof_e2` trx id 2845 lock_mode X locks rec but not gap waiting
Record lock, heap no 3 PHYSICAL RECORD: n_fields 4; compact format; info bits 0


*** (2) TRANSACTION:
TRANSACTION 2846, ACTIVE 3 sec starting index read
mysql tables in use 1, locked 1
LOCK WAIT 3 lock struct(s), heap size 1128, 2 row lock(s), undo log entries 1
MySQL thread id 17, OS thread handle 139393843037760, query id 61 localhost root updating
UPDATE proof_e2 SET v=v+1 WHERE id=1

*** (2) HOLDS THE LOCK(S):
TABLE LOCK table `lab`.`proof_e2` trx id 2846 lock mode IX
RECORD LOCKS space id 3 page no 4 n bits 72 index PRIMARY of table `lab`.`proof_e2` trx id 2846 lock_mode X locks rec but not gap
Record lock, heap no 3 PHYSICAL RECORD: n_fields 4; compact format; info bits 0


*** (2) WAITING FOR THIS LOCK TO BE GRANTED:
RECORD LOCKS space id 3 page no 4 n bits 72 index PRIMARY of table `lab`.`proof_e2` trx id 2846 lock_mode X locks rec but not gap waiting
Record lock, heap no 2 PHYSICAL RECORD: n_fields 4; compact format; info bits 0

*** WE ROLL BACK TRANSACTION (2)
------------
TRANSACTIONS
------------
Trx id counter 2851
"""


def _mysql_activity(monkeypatch, view, answer=None, fail=""):
    def run(parsed, sql, *, database, max_rows):
        if fail:
            raise D.DbInspectError(fail)
        return [answer if answer is not None else [{"type": "InnoDB", "name": "", "status": INNODB_STATUS}]]

    monkeypatch.setattr(D, "_setup", lambda request, command: ({"database": ""}, {"server_id": "S"}, "mysql"))
    monkeypatch.setattr(D, "_run", run)
    return D.db_activity({"server_id": "S", "view": view})


def test_a_mysql_deadlock_is_read_into_a_row_per_transaction_the_victim_first(monkeypatch):
    answer = _mysql_activity(monkeypatch, "deadlocks")

    assert answer["count"] == 2 and "latest deadlock only" in answer["note"]
    victim, other = answer["rows"]
    assert (victim["transaction"], victim["victim"], victim["session_id"]) == (2, 1, 17)
    assert (victim["login_name"], victim["host_name"]) == ("root", "localhost")
    assert victim["statement"] == "UPDATE proof_e2 SET v=v+1 WHERE id=1"
    assert victim["holds"] == ("TABLE `lab`.`proof_e2` lock mode IX; "
                               "RECORD `lab`.`proof_e2` PRIMARY lock_mode X locks rec but not gap")
    assert victim["waits_for"] == "RECORD `lab`.`proof_e2` PRIMARY lock_mode X locks rec but not gap"
    assert (other["transaction"], other["victim"], other["session_id"]) == (1, 0, 16)
    assert victim["deadlock_time"] == other["deadlock_time"] == "2026-12-08 05:00:55"


def test_a_mysql_server_that_kept_no_deadlock_answers_none(monkeypatch):
    status = "=====\n------------\nTRANSACTIONS\n------------\nTrx id counter 9\n"
    answer = _mysql_activity(monkeypatch, "deadlocks", answer=[{"type": "InnoDB", "name": "", "status": status}])
    assert answer["rows"] == [] and answer["count"] == 0


def test_a_mysql_holds_part_the_server_did_not_print_is_left_empty_not_guessed():
    """MySQL 5.7 prints no HOLDS part for the first transaction."""
    status = INNODB_STATUS.replace(INNODB_STATUS[INNODB_STATUS.index("*** (1) HOLDS"):
                                                 INNODB_STATUS.index("*** (1) WAITING")], "")
    first = next(row for row in D._mysql_deadlocks([{"status": status}]) if row["transaction"] == 1)
    assert first["holds"] == "" and first["waits_for"].startswith("RECORD `lab`.`proof_e2` PRIMARY")


@pytest.mark.parametrize("has_table", [1, 0])
def test_who_blocks_whom_on_mysql_8_is_read_by_key_from_those_that_wait(monkeypatch, has_table):
    """2.10.0.18: ``sys.innodb_lock_waits`` holds up a busy MySQL 8.0 server while it lists all its row locks."""
    asked = []

    def run(_parsed, sql, **_k):
        asked.append(sql)
        return [[{"n": has_table}]] if "information_schema.tables" in sql else [[{"waiting_session_id": 8, "blocking_session_id": 7}]]
    monkeypatch.setattr(D, "_setup", lambda request, command: ({"database": ""}, {"server_id": "S"}, "mysql"))
    monkeypatch.setattr(D, "_run", run)

    answer = D.db_activity({"view": "blocking", "max_rows": 5})

    assert answer["count"] == 1 and len(asked) == 2
    if has_table:
        assert "WHERE r.trx_state = 'LOCK WAIT'" in asked[1] and "sys.innodb_lock_waits" not in asked[1] and asked[1].rstrip().endswith("LIMIT 5")
        assert "STRAIGHT_JOIN" in asked[1], "from the transactions that wait, never from the locks"
    else:
        assert "FROM sys.innodb_lock_waits" in asked[1]


def test_a_mysql_login_without_process_is_told_the_grant(monkeypatch):
    denied = "Access denied; you need (at least one of) the PROCESS privilege(s) for this operation (1227)"
    with pytest.raises(D.DbInspectError, match="GRANT PROCESS"):
        _mysql_activity(monkeypatch, "deadlocks", fail=denied)


def test_the_deadlocks_view_counts_deadlocks_and_answers_a_row_per_process(monkeypatch):
    """Claude bench S10 (2026-12-03): every agent wrote the system_health XQuery by hand. max_rows counts
    deadlocks, so the rows asked of the server leave room for each one's two or more processes."""
    asked = {}

    def run(parsed, sql, *, database="", max_rows):
        if "ProductVersion" in sql:
            return [[{"version": "14.0.1000.169"}]]
        asked.update(sql=sql, max_rows=max_rows)
        return [[{"deadlock_utc": "2026-12-03T00:00:00", "victim": 1, "session_id": 55},
                 {"deadlock_utc": "2026-12-03T00:00:00", "victim": 0, "session_id": 53}]]

    monkeypatch.setattr(D, "_setup", lambda request, command: ({"database": "master"}, {"server_id": "S"}, "sqlserver"))
    monkeypatch.setattr(D, "_run", run)
    answer = D.db_activity({"server_id": "S", "view": "deadlocks", "max_rows": 3})
    assert "xml_deadlock_report" in asked["sql"] and "TOP (3)" in asked["sql"] and asked["max_rows"] == 24
    assert answer["count"] == 2 and answer["rows"][0]["victim"] == 1


def test_a_sql_server_the_deadlocks_view_is_not_written_for_is_told_its_version(monkeypatch):
    """2008 R2 answered "Incorrect syntax near the keyword 'FROM'"."""
    monkeypatch.setattr(D, "_setup", lambda request, command: ({"database": "master"}, {"server_id": "S"}, "sqlserver"))
    monkeypatch.setattr(D, "_run", lambda parsed, sql, **_: [[{"version": "10.50.1600.1"}]])
    with pytest.raises(D.DbInspectError, match=r"SQL Server 2017 \(14\) on; this instance is 10\.50\.1600\.1"):
        D.db_activity({"server_id": "S", "view": "deadlocks"})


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



def test_an_errorlog_answer_is_one_its_command_declares(monkeypatch):
    """The live read-instance errorlog of 2026-12-21 failed its own answer: log_number and search were answered and
    not declared in output_db_activity, so every errorlog read was refused as the command's defect (R49)."""
    from dbabrain.lib import model_rules

    answer, _ = _errorlog(monkeypatch, {"log_number": 1, "search": "starting"})
    assert model_rules.problems("output_db_activity", answer) == []


def test_a_mysql_deadlocks_answer_with_its_note_is_one_its_command_declares(monkeypatch):
    from dbabrain.lib import model_rules

    assert model_rules.problems("output_db_activity", _mysql_activity(monkeypatch, "deadlocks")) == []


def test_a_tables_size_is_answered_as_a_number_not_the_drivers_decimal(monkeypatch):
    """SQL Server's decimal(18, 1) came back from the driver as a Decimal and was answered as its text '13.5'
    (the live read-object table of 2026-12-21): output_table_info.reserved_mb is a number."""
    from decimal import Decimal

    from dbabrain.lib import model_rules

    sets = [[{"schema_name": "dbo", "table_name": "orders", "column_name": "id"}], [],
            [{"row_count": 7, "reserved_mb": Decimal("13.5")}]]
    monkeypatch.setattr(D, "_setup", lambda request, command: ({"database": "app"}, {"server_id": "S"}, "sqlserver"))
    monkeypatch.setattr(D, "_run", lambda parsed, sql, *, database, max_rows: sets)
    answer = D.table_info({"server_id": "S", "object": "dbo.orders"})
    assert answer["reserved_mb"] == 13.5 and isinstance(answer["reserved_mb"], float)
    assert model_rules.problems("output_table_info", answer) == []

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


# --------------------------------------------------------------------------- #
# The error log on PostgreSQL, Oracle and MySQL (ORD 516, E3 - 2026-12-08)
# --------------------------------------------------------------------------- #
# Each statement was run on a lab: PostgreSQL 16 after `SELECT 1/0` (its log file's last lines, newest first, and a
# search finding the one ERROR line), Oracle 23ai Free's alert log, MySQL 8.4's performance_schema.error_log.
def _engine_log(monkeypatch, engine, request, *, collector="on", fail=""):
    asked = []

    def run(parsed, sql, *, database, max_rows=0):
        asked.append(sql)
        if "logging_collector" in sql:
            return [[{"collector": collector, "destination": "stderr"}]]
        if fail:
            raise D.DbInspectError(fail)
        return [[{"log_time": "2026-12-08 08:43:27.747 UTC", "text": "ERROR:  division by zero"}]]

    monkeypatch.setattr(D, "_setup", lambda request, command: ({"database": "app"}, {"server_id": "S"}, engine))
    monkeypatch.setattr(D, "_run", run)
    return D.db_activity({"server_id": "S", "view": "errorlog", **request}), asked


@pytest.mark.parametrize(("engine", "reads"), [("postgresql", "pg_read_file"), ("oracle", "v$diag_alert_ext"),
                                               ("mysql", "performance_schema.error_log")])
def test_each_engine_reads_its_own_log_newest_first_with_a_search_as_its_own_literal(monkeypatch, engine, reads):
    answer, asked = _engine_log(monkeypatch, engine, {"search": "it's", "max_rows": 7})
    sql = asked[-1]
    assert reads in sql and "N'" not in sql and "'it''s'" in sql and "DESC" in sql
    assert answer["rows"][0]["text"] == "ERROR:  division by zero" and answer["search"] == "it's"


def test_a_mysql_search_cannot_end_its_literal_with_a_backslash(monkeypatch):
    """MySQL reads a backslash in a literal as an escape: one left single would make the quote after it part of the
    text, and what follows the next quote SQL."""
    _answer, asked = _engine_log(monkeypatch, "mysql", {"search": "a\\' OR 1=1 -- "})
    assert "'a\\\\'' OR 1=1 -- '" in asked[-1]


def test_postgresql_reads_the_newest_file_but_log_number_and_only_a_files_tail(monkeypatch):
    _answer, asked = _engine_log(monkeypatch, "postgresql", {"log_number": 2})
    assert "OFFSET 2 LIMIT 1" in asked[-1] and str(D.PG_LOG_TAIL_BYTES) in asked[-1]


def test_postgresql_without_the_collector_says_where_its_log_goes_instead(monkeypatch):
    """On the lab, before it was turned on: logging_collector off, log_destination stderr - the container's log."""
    with pytest.raises(D.DbInspectError, match="logging_collector.*off.*stderr"):
        _engine_log(monkeypatch, "postgresql", {}, collector="off")


@pytest.mark.parametrize("engine", ["oracle", "mysql"])
def test_one_log_engines_refuse_an_older_log_number(monkeypatch, engine):
    with pytest.raises(D.DbInspectError, match="log_number is 0 only"):
        _engine_log(monkeypatch, engine, {"log_number": 1})


@pytest.mark.parametrize(("engine", "said", "grant"), [
    ("postgresql", "permission denied for function pg_ls_logdir", "pg_monitor"),
    ("oracle", "ORA-00942: table or view does not exist", "V_\\$DIAG_ALERT_EXT"),
    ("mysql", "Table 'performance_schema.error_log' doesn't exist", "8.0.22"),
])
def test_a_log_this_login_cannot_read_is_told_what_it_needs(monkeypatch, engine, said, grant):
    with pytest.raises(D.DbInspectError, match=grant):
        _engine_log(monkeypatch, engine, {}, fail=said)


# --------------------------------------------------------------------------- #
# Oracle's plan (ORD 516, E3)
# --------------------------------------------------------------------------- #
def test_an_oracle_plan_is_explained_under_its_own_id_read_back_and_summarised(monkeypatch):
    asked = {}

    def run(parsed, sql, *, database):
        asked["sql"] = sql
        return [[], [{"plan_table_output": "Plan hash value: 1"}, {"plan_table_output": "| 0 | SELECT STATEMENT |"}],
                [{"id": 0, "operation": "SELECT STATEMENT", "options": None, "object_name": None, "cost": 1,
                  "cardinality": 1},
                 {"id": 1, "operation": "TABLE ACCESS", "options": "BY INDEX ROWID", "object_name": "PROOF_E2",
                  "cost": 1, "cardinality": 1}]]

    monkeypatch.setattr(D, "_setup", lambda request, command: ({"database": ""}, {"server_id": "S"}, "oracle"))
    monkeypatch.setattr(D, "_run", run)
    answer = D.query_plan({"server_id": "S", "sql_text": "SELECT v FROM proof_e2 WHERE id = 1;"})

    explain, display, rows = asked["sql"].split("\nGO\n")
    statement_id = explain.split("'")[1]
    assert explain == f"EXPLAIN PLAN SET STATEMENT_ID = '{statement_id}' FOR SELECT v FROM proof_e2 WHERE id = 1"
    assert statement_id in display and statement_id in rows and statement_id.startswith("dbabrain_")
    assert answer["format"] == "dbms_xplan" and answer["plan"] == "Plan hash value: 1\n| 0 | SELECT STATEMENT |"
    assert answer["estimated_cost"] == 1 and answer["top_operators"][0]["operator"] == "TABLE ACCESS BY INDEX ROWID"


@pytest.mark.parametrize("text", ["SELECT 1 FROM dual\nGO\nDELETE FROM t", "SELECT 1 FROM dual; DELETE FROM t",
                                  "SELECT 1\n go \nDROP TABLE t\nGO\nCOMMIT", "SELECT 1\u2028GO\u2028DROP TABLE t"])
@pytest.mark.parametrize("engine", ["oracle", "postgresql", "mysql"])
def test_a_statement_with_a_second_one_is_refused_before_anything_runs(text, engine):
    """run-sql cuts a script at a GO line on every engine: until 2.7.0.33 only Oracle's was refused here, and on the
    other two the DROP after ``EXPLAIN SELECT 1`` ran, kept by the COMMIT after it."""
    with pytest.raises(D.DbInspectError, match="one statement"):
        D._statement({"sql_text": text}, engine)


@pytest.mark.parametrize("engine", ["sqlserver", "postgresql", "mysql"])
def test_a_statement_that_does_not_compile_answers_the_compilers_words(monkeypatch, engine):
    def refused(parsed, sql, **_kwargs):
        raise D.DbInspectError("Invalid column name 'nmae'. (207)")

    monkeypatch.setattr(D, "_setup", lambda request, command: ({"database": "app"}, {"server_id": "S"}, engine))
    monkeypatch.setattr(D, "_run", refused)

    with pytest.raises(D.DbInspectError, match="Invalid column name 'nmae'"):
        D.query_plan({"server_id": "S", "sql_text": "SELECT nmae FROM people"})


@pytest.mark.parametrize("view", ["requests", "blocking", "waits"])
@pytest.mark.parametrize("answered", [[], [[]]], ids=["no result set", "an empty one"])
def test_an_idle_server_answers_an_empty_list(monkeypatch, view, answered):
    monkeypatch.setattr(D, "_setup", lambda request, command: ({"database": ""}, {"server_id": "S"}, "sqlserver"))
    monkeypatch.setattr(D, "_run", lambda parsed, sql, **_kwargs: answered)

    answer = D.db_activity({"server_id": "S", "view": view})

    assert (answer["rows"], answer["count"], answer["view"]) == ([], 0, view)
