"""``run-select`` asks the engine itself to take no write, where the engine has such a transaction.

Its check reads the text of the statement, and a text says nothing of what a function in it does: ``SELECT
ops.health_check()`` passes, and runs with the rights of the login the node stores. The rollback at the end gives back what
the transaction wrote; a read-only transaction has the engine refuse it (ORD 572, DBB-02). SQL Server has none and Oracle's
holds nothing a query could do, and the answer says so: ``read_only_by``. That PostgreSQL and MySQL refuse a function's write,
and that what a DBA reads every day still runs, was tried on servers in the lab - here is what is sent, and when.
"""

import json

import pytest

from dbabrain.common import sql_on_host, sql_run
from dbabrain.lib import mcp_tools as M
from dbabrain.lib import request_check
from dbabrain.lib.read_only_sql import READ_ONLY_TRANSACTION, read_only_by

ENGINES = {"postgresql": 5432, "mysql": 3306, "oracle": 1521, "sqlserver": 1433}


class _Cursor:
    def __init__(self, sent, fail_on=""):
        self.sent, self.fail_on, self.description, self.rowcount = sent, fail_on, None, 0

    def execute(self, text, *_params):
        self.sent.append(text)
        if self.fail_on and self.fail_on in text:
            raise RuntimeError("syntax error near READ ONLY")
        self.description = [("a",)] if text.upper().startswith("SELECT") else None

    def fetchmany(self, _n):
        rows, self.description = ([(1,)] if self.description else []), self.description
        self.fetchmany = lambda _n: []
        return rows

    def nextset(self):
        return False


class _Connection:
    def __init__(self, fail_on=""):
        self.sent, self.fail_on = [], fail_on

    def cursor(self):
        return _Cursor(self.sent, self.fail_on)

    def commit(self):
        self.sent.append("(commit)")

    def rollback(self):
        self.sent.append("(rollback)")

    def close(self):
        self.sent.append("(close)")


@pytest.fixture
def server(monkeypatch):
    made = _Connection()
    monkeypatch.setattr(sql_run, "connect_target", lambda *_a, **_k: made)
    # One statement by the protocol that takes one is another test's matter.
    monkeypatch.setattr(sql_run, "execute_one_statement", lambda cursor, text: cursor.execute(text))
    return made


def _request(engine, **more):
    return {"connection": {"db_type": engine, "host": "192.0.2.10", "port": ENGINES[engine], "username": "u", "password": "p",
                           "service_name": "ORCLPDB1", "database_name": "app"},
            "target": "MADE-UP", "sql_text": "SELECT ops.health_check()", **more}


@pytest.mark.parametrize("engine", sorted(READ_ONLY_TRANSACTION))
def test_the_engine_is_told_before_the_statement_and_the_run_still_ends_in_a_rollback(server, engine):
    answer = sql_run.run_sql(_request(engine, read_only=True))

    told = [text for text in server.sent if not text.startswith("(")]
    assert told[0] == READ_ONLY_TRANSACTION[engine] and "health_check" in told[1] and len(told) == 2
    assert "(rollback)" in server.sent and "(commit)" not in server.sent
    assert answer["read_only_by"] == "engine" and answer["committed"] is False


@pytest.mark.parametrize("engine", ["sqlserver", "oracle"])
def test_an_engine_with_no_such_transaction_that_holds_is_sent_none_and_the_answer_says_what_it_rests_on(server, engine):
    """Oracle's was tried: a function with an autonomous transaction had written its row, and the answer said *engine*."""
    answer = sql_run.run_sql(_request(engine, read_only=True))

    assert not any("READ ONLY" in text for text in server.sent) and "(rollback)" in server.sent
    assert answer["read_only_by"] == "rollback"


@pytest.mark.parametrize("engine", sorted(ENGINES))
def test_a_run_that_did_not_ask_is_sent_nothing_more_and_says_nothing_of_it(server, engine):
    answer = sql_run.run_sql(_request(engine))

    assert not any("READ ONLY" in text for text in server.sent) and "read_only_by" not in answer


def test_an_engine_that_does_not_take_it_fails_the_run_and_the_statement_is_not_run(monkeypatch):
    old = _Connection(fail_on="READ ONLY")
    monkeypatch.setattr(sql_run, "connect_target", lambda *_a, **_k: old)

    with pytest.raises(sql_run.SqlRunError, match="READ ONLY"):
        sql_run.run_sql(_request("mysql", read_only=True))

    assert not any("health_check" in text for text in old.sent)


@pytest.mark.parametrize("keeps", ["commit", "autocommit"])
def test_a_run_that_changes_nothing_and_keeps_its_changes_is_refused(server, keeps):
    with pytest.raises(sql_run.SqlRunError, match="state one or the other"):
        sql_run.run_sql(_request("postgresql", read_only=True, **{keeps: True}))

    assert server.sent == []


# --------------------------------------------------------------------------- #
# Through the database's own host
# --------------------------------------------------------------------------- #
def test_psql_and_mysql_on_the_host_are_told_too():
    assert sql_on_host._psql_commands(["SELECT 1"], commit=False, autocommit=False, read_only=True)[:4] == [
        "-c", "BEGIN", "-c", "SET TRANSACTION READ ONLY"]

    login = {"username": "u", "password": "p", "service_name": "S", "port": 1521}
    said = {engine: sql_on_host._script(engine, ["SELECT 1"], login, {"login": "database", "role": ""}, database="",
                                        commit=False, autocommit=False, read_only=True) for engine in ("mysql", "oracle")}
    assert said["mysql"].index("START TRANSACTION READ ONLY;") < said["mysql"].index("SELECT 1")
    assert "READ ONLY" not in said["oracle"]


@pytest.mark.parametrize("asked", [True, False])
def test_what_the_request_asks_reaches_the_client_on_the_host(monkeypatch, asked):
    """From ``run_sql`` to psql's own words: the route lost it on the way once, and the run simply failed."""
    ran = []

    class _Stop(Exception):
        pass

    def plan(**given):
        ran.append(given["read_only"])
        raise _Stop

    monkeypatch.setattr(sql_on_host, "plan", plan)
    request = _request("postgresql", read_only=asked, sql_access={"method": "host", "login": "database"},
                       access={"method": "ssh", "host": "192.0.2.10", "username": "u", "password": "p"})
    with pytest.raises(_Stop):
        sql_run.run_sql(request)

    assert ran == [asked]


def test_they_are_told_nothing_by_a_run_that_did_not_ask():
    assert "READ ONLY" not in " ".join(sql_on_host._psql_commands(["SELECT 1"], commit=False, autocommit=False))


# --------------------------------------------------------------------------- #
# Who asks for it
# --------------------------------------------------------------------------- #
def test_run_select_always_asks_and_nobody_can_say_otherwise():
    asked = M.read_only_request({"server_id": "PG-A", "sql_text": "SELECT 1", "read_only": False}, "postgresql")

    assert asked["read_only"] is True


def test_the_field_is_one_run_sql_declares():
    findings = request_check.check("run-sql", _request("postgresql", read_only=True))

    assert "read_only" not in json.dumps(findings, default=str)


def test_what_is_said_of_a_run_by_its_engine():
    assert read_only_by(True, "postgresql") == read_only_by(True, "mysql") == {"read_only_by": "engine"}
    assert read_only_by(True, "") == read_only_by(True, "sqlserver") == read_only_by(True, "oracle") == {"read_only_by": "rollback"}
    assert read_only_by(False, "mysql") == {}
