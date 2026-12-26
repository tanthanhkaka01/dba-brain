"""A ``copy-schema`` is minutes of statements, and it stops: the process is killed, a caller's time runs out, the
connection goes, a statement fails. The answer to all of it is one thing, *run it again* - so what a stopped run leaves
must be what the next one can take up, and what was done must be in the answer whenever there is one.

It was not so in three places:

* **a table half loaded was never finished.** The connection commits each statement, PostgreSQL's driver sends a batch a
  row at a time, and a table that has rows is passed over: the run that died after 2,000 of 90,000 rows left those, and
  every run after it said *skipped, already has 2,000 rows*;
* **an object that calls a function of its schema was made by the second run only**, since functions come with the modules,
  after the tables: the first run of every such schema ended in errors that nothing was wrong behind;
* **a connection lost midway lost the answer too**: the comparison at the end failed on the same connection, and its
  error was all that was told of an hour's work.
"""

from __future__ import annotations

import pytest

from dbabrain.common import schema_copy, schema_copy_engines as E
from dbabrain.common.schema_copy import AFTER_MODULES, SchemaCopyRequest, Step


def _request(db_type, **extra):
    login = {"db_type": db_type, "host": "192.0.2.1", "port": 1, "username": "copier", "password": "p"}
    if db_type == "oracle":
        login["service_name"] = "APP"
    return SchemaCopyRequest.from_json({
        "source": {"connection": login, "database_name": "app", "schema": "shop", "target": "A"},
        "destination": {"connection": {**login, "host": "192.0.2.2"}, "database_name": "app", "schema": "shop2",
                        "target": "B"}, "mode": "apply", "create_schema": False, "batch_size": 2, **extra})


class Killed(BaseException):
    """The process is gone: nothing of dbabrain runs after it."""


class Server:
    """The destination's tables, with what a server does with a transaction whose session ends."""

    def __init__(self):
        self.rows: list = []

    def session(self, *, autocommit=True, stops_at=None, stop=Killed):
        return Session(self, autocommit, stops_at, stop)


class Session:
    """A cursor on :class:`Server`. ``stops_at`` rows it ends with ``stop``; killed, it answers nothing more."""

    rowcount = -1

    def __init__(self, server, autocommit, stops_at, stop):
        self.server, self.autocommit, self.stops_at, self.stop = server, autocommit, stops_at, stop
        self.open: list | None = None if autocommit else []
        self.sent: list[str] = []
        self.dead = False
        self.description, self._rows = None, []

    def execute(self, sql, *args):
        if self.dead:
            raise RuntimeError("the connection is closed")
        self.sent.append(sql)
        word = sql.split()[0].upper() if sql.split() else ""
        if word in ("BEGIN", "START") and "DECLARE" not in sql and ";" not in sql:
            self.open = []
        elif word == "COMMIT":
            self.server.rows += self.open or []
            self.open = None if self.autocommit else []
        elif "ROLLBACK" in sql:
            self.open = None if self.autocommit else []
        counts = "count" in sql.lower() and "FROM" in sql
        self._rows = [(len(self.server.rows) + len(self.open or []),)] if counts else []
        self.description = [("n",)] if counts else None

    def executemany(self, sql, rows):
        for row in rows:
            if self.stops_at is not None and len(self.server.rows) + len(self.open or []) == self.stops_at:
                self.dead = self.stop is Killed
                raise self.stop("stopped here")
            (self.server.rows if self.open is None else self.open).append(row)

    def fetchall(self):
        rows, self._rows = self._rows, []
        return rows

    def fetchmany(self, size=0):
        return self.fetchall()

    def nextset(self):
        return False


class Source:
    """The other end: five rows of ``orders``."""

    def execute(self, sql, *args):
        self._rows = [[n] for n in range(5)]

    def fetchmany(self, size):
        rows, self._rows = self._rows[:size], self._rows[size:]
        return rows


LOAD = Step("data", "orders", kind="data", detail={"table": "orders", "columns": ["id"], "source_rows": 5})


def _apply(db_type, session, steps=(LOAD,), say=lambda line: None, **extra):
    plan = {"phases": list(schema_copy.PHASES), "steps": [step.to_json() for step in steps]}
    request = _request(db_type, **extra)
    if db_type == "sqlserver":
        return schema_copy.apply_plan(plan, source_cursor=Source(), dest_cursor=session, request=request, progress=say)
    return E.apply_plan(E.ENGINE[db_type](), plan, source_cursor=Source(), dest_cursor=session, request=request,
                        dest_connection=None, say=say)


ENGINES = [("sqlserver", True), ("postgresql", True), ("mysql", True), ("oracle", False)]


@pytest.mark.parametrize("db_type, autocommit", ENGINES)
def test_a_copy_killed_in_the_middle_of_a_table_leaves_none_of_it_and_the_next_run_loads_it_whole(db_type, autocommit):
    server = Server()
    with pytest.raises(Killed):
        _apply(db_type, server.session(autocommit=autocommit, stops_at=3))
    assert server.rows == [], "rows the next run would take for a table already loaded"
    answer = _apply(db_type, server.session(autocommit=autocommit))
    assert server.rows == [[n] for n in range(5)]
    assert answer["errors"] == [] and answer["rows_copied"] == 5


@pytest.mark.parametrize("db_type, autocommit", ENGINES)
def test_a_table_whose_load_fails_is_left_empty_and_named_and_the_session_goes_on(db_type, autocommit):
    server = Server()
    session = server.session(autocommit=autocommit, stops_at=3, stop=RuntimeError)
    answer = _apply(db_type, session)
    assert server.rows == [] and not session.dead
    [error] = answer["errors"]
    assert error == {"phase": "data", "name": "orders", "error": "stopped here"}
    assert answer["phases"]["data"]["done"] == 0
    assert any("ROLLBACK" in sql for sql in session.sent)


def test_the_connection_of_an_oracle_destination_does_not_commit_by_itself(monkeypatch):
    """Oracle has no word that begins a transaction: with autocommit on, each batch of rows was committed as it went."""
    asked = {}
    monkeypatch.setattr(E.sql_run, "resolve_stated_connection", lambda request, **_: request)
    monkeypatch.setattr(E.sql_run, "connect_target",
                        lambda resolved, *, timeout_seconds, autocommit: asked.setdefault(resolved["connection"]["db_type"], autocommit))
    for db_type in ("oracle", "postgresql", "mysql"):
        request = _request(db_type)
        E._connect(E.ENGINE[db_type](), request.dest, request)  # noqa: SLF001
    assert asked == {"oracle": False, "postgresql": True, "mysql": True}


def test_a_sequence_is_moved_past_the_rows_before_they_are_committed():
    """Committed without it, the rows are there, the next run passes over them, and the next insert collides."""
    step = Step("data", "orders", kind="data", detail={**LOAD.detail, "identity": ["id"]})
    session = Server().session()
    _apply("postgresql", session, [step])
    moved = next(i for i, sql in enumerate(session.sent) if "setval" in sql)
    assert session.sent.index("BEGIN") < moved < session.sent.index("COMMIT")


def test_an_always_identity_is_given_back_when_its_table_is_not_loaded():
    """It is BY DEFAULT while the rows go in, and stayed so when they did not."""
    step = Step("data", "ORDERS", kind="data", detail={**LOAD.detail, "table": "ORDERS", "identity": {"ID": "ALWAYS"}})
    session = Server().session(autocommit=False, stops_at=3, stop=RuntimeError)
    _apply("oracle", session, [step])
    altered = [sql for sql in session.sent if sql.startswith("ALTER TABLE")]
    assert "BY DEFAULT" in altered[0] and "GENERATED ALWAYS" in altered[-1]


# -------------------------------------------------------------------------------- what waits for the modules


class Objects(Session):
    """A destination where a statement runs once what it needs is there: ``needs`` by the statement."""

    def __init__(self, needs, fail=None):
        super().__init__(Server(), True, None, Killed)
        self.needs, self.fail = needs, fail or {}

    def execute(self, sql, *args):
        for made, error in self.fail.items():
            if made in sql:
                self.sent.append(sql)
                raise RuntimeError(error)
        for made, needed in self.needs.items():
            if made in sql and not any(needed in ran for ran in self.sent):
                raise RuntimeError(f"{needed} does not exist")
        super().execute(sql, *args)

    def executemany(self, sql, rows):
        self.sent.append("INSERT")
        super().executemany(sql, rows)


SCHEMA = [Step("tables", "table orders", "MAKE TABLE orders", detail={"table": "orders"}), Step("indexes", "i", "MAKE INDEX i"),
          LOAD, Step("modules", "f", "MAKE FUNCTION f"), Step("modules", "v", "MAKE VIEW v"),
          Step("checks", "ck", "MAKE CHECK ck", detail={AFTER_MODULES: True}), Step("foreign_keys", "fk", "MAKE KEY fk")]
NEEDS = {"TABLE orders": "FUNCTION f", "INDEX i": "TABLE orders", "VIEW v": "TABLE orders", "CHECK ck": "TABLE orders",
         "KEY fk": "TABLE orders", '"shop2"."orders"': "TABLE orders", "[shop2].[orders]": "TABLE orders"}


@pytest.mark.parametrize("db_type", ["sqlserver", "postgresql"])
def test_a_table_that_needs_a_function_is_made_loaded_and_indexed_by_one_run(db_type):
    """Its default calls one: the first run failed at the table and at everything on it, and the second made them all."""
    if db_type == "sqlserver":
        steps = [Step(s.phase, "orders" if s.name == "table orders" else s.name, s.sql, kind=s.kind, detail=s.detail)
                 for s in SCHEMA]
    else:
        steps = SCHEMA
    session = Objects(NEEDS)
    answer = _apply(db_type, session, steps)
    assert answer["errors"] == [] and session.server.rows == [[n] for n in range(5)]
    ran = [sql for sql in session.sent if sql.startswith(("MAKE", "INSERT"))]
    assert ran[:3] == ["MAKE FUNCTION f", "MAKE TABLE orders", "MAKE INDEX i"]
    # The check that is not asked about the rows comes after the rows of this round too.
    assert ran[-3:] == ["MAKE VIEW v", "MAKE CHECK ck", "MAKE KEY fk"] and set(ran[3:-3]) == {"INSERT"}
    assert {phase: (entry["planned"], entry["done"]) for phase, entry in answer["phases"].items() if entry["planned"]} == {
        "tables": (1, 1), "indexes": (1, 1), "checks": (1, 1), "data": (1, 1), "modules": (2, 2), "foreign_keys": (1, 1)}


def test_a_step_that_fails_for_good_is_reported_once_with_its_last_error():
    session = Objects({}, {"INDEX i": "no space left"})
    answer = _apply("postgresql", session, SCHEMA)
    assert answer["errors"] == [{"phase": "indexes", "name": "i", "error": "no space left"}]
    assert answer["phases"]["indexes"] == {"planned": 1, "done": 0, "already_there": 0, "passes": 2}


def test_rows_that_failed_for_their_own_reason_are_not_tried_again_among_the_triggers():
    """By then the first run's own triggers stand on the table, and the refusal would hide what was wrong with a row."""
    class Loads(Objects):
        loads = 0

        def executemany(self, sql, rows):
            Loads.loads += 1
            raise RuntimeError("value too long")
    answer = _apply("postgresql", Loads({"INDEX i": "FUNCTION f"}), SCHEMA)
    assert Loads.loads == 1
    assert answer["errors"] == [{"phase": "data", "name": "orders", "error": "value too long"}]


def test_when_no_module_was_made_nothing_is_tried_twice():
    """A connection that is gone fails every step; a second round would only say each of them again."""
    said: list[str] = []
    session = Server().session()
    session.dead = True
    answer = _apply("sqlserver", session, SCHEMA, say=said.append)
    assert len([line for line in said if "FAILED i:" in line]) == 1
    assert [error["name"] for error in answer["errors"]] == ["table orders", "i", "orders", "f", "v", "ck", "fk"]


def test_what_waits_for_the_modules_is_made_when_the_request_names_no_modules():
    plan = {"phases": ["tables", "checks", "data"], "steps": [step.to_json() for step in SCHEMA
                                                              if step.phase in ("tables", "checks", "data")]}
    session = Objects({})
    schema_copy.apply_plan(plan, source_cursor=Source(), dest_cursor=session, request=_request("sqlserver"))
    ran = [sql for sql in session.sent if sql.startswith(("MAKE", "INSERT"))]
    assert ran[0] == "MAKE TABLE orders" and ran[-1] == "MAKE CHECK ck" and "INSERT" in ran


@pytest.mark.parametrize("error", [
    "('42000', \"[42000] [Microsoft][ODBC Driver 17 for SQL Server][SQL Server]Cannot ALTER 'shop.f' because it is being "
    "referenced by object 'ck'. (3729) (SQLExecDirectW)\")",
    "(3729, b\"Cannot ALTER 'shop.f' because it is being referenced by object 'ck'.\")",
])
def test_a_second_run_leaves_a_function_a_table_names_as_it_is_and_says_so(error):
    """SQL Server alters no function a check names: every run after the first failed at one that was there and right."""
    answer = _apply("sqlserver", Objects({}, {"FUNCTION f": error}), SCHEMA)
    assert answer["errors"] == [] and answer["phases"]["modules"]["done"] == 2
    assert answer["phases"]["modules"]["notes"] == ["f: there already and left as it is - a table's definition names it"]


def test_on_oracle_an_index_whose_function_was_made_again_is_enabled():
    """A second run replaces the function, and Oracle disables the index on it: no row goes into the table after that."""
    class Disabled(Session):
        def execute(self, sql, *args):
            super().execute(sql, *args)
            if "funcidx_status = 'DISABLED'" in sql:
                self._rows, self.description = [("BY_MARK",)], [("NAME",)]
    session = Disabled(Server(), False, None, Killed)
    assert E.Oracle().after_modules(session, "SHOP2") == "invalid objects recompiled; index BY_MARK enabled"
    assert "COMPILE_SCHEMA" in session.sent[0] and session.sent[-1] == 'ALTER INDEX "SHOP2"."BY_MARK" ENABLE'


def test_a_module_whose_error_only_holds_that_number_is_a_failure():
    answer = _apply("sqlserver", Objects({}, {"FUNCTION f": "Invalid object name 'usp_3729'. (208)"}), SCHEMA)
    assert [error["name"] for error in answer["errors"]] == ["f"]


# ------------------------------------------------------------------------------------------- what is told of it


def test_each_table_loaded_is_said_as_it_is_loaded():
    """A process that is killed answers nothing: what it said on the way is all there is."""
    said: list[str] = []
    server = Server()
    _apply("postgresql", server.session(), say=said.append)
    _apply("postgresql", server.session(), say=said.append)
    assert "   orders: 5 rows" in said and "   orders: SKIPPED, already has 5 rows" in said


class _Connection:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor

    def close(self):
        pass


@pytest.mark.parametrize("db_type", ["sqlserver", "postgresql"])
def test_a_connection_lost_midway_still_answers_what_was_done(monkeypatch, db_type):
    module = schema_copy if db_type == "sqlserver" else E
    engine = None if db_type == "sqlserver" else E.PostgreSQL
    session = Server().session()
    plan = {"phases": ["tables"], "steps": [Step("tables", "orders", "MAKE TABLE orders").to_json()], "notes": []}
    monkeypatch.setattr(module, "_connect", lambda *_: _Connection(session))
    monkeypatch.setattr(module, "build_plan", lambda *_: plan)

    def compare(*_):
        raise RuntimeError("Communication link failure")
    monkeypatch.setattr(module, "verify_copy", compare)
    if engine:
        monkeypatch.setattr(engine, "schema_exists", lambda self, cursor, schema: True)
        monkeypatch.setattr(engine, "identity", lambda self, cursor: {"database_name": "app", "server_name": "S"})
        monkeypatch.setattr(E, "_rows", lambda cursor, sql, db_type: [{"got": True}])
    else:
        monkeypatch.setattr(schema_copy.schema_catalog, "schema_exists", lambda cursor, schema: True)
        monkeypatch.setattr(schema_copy.schema_catalog, "server_identity",
                            lambda cursor: {"database_name": "app", "server_name": "S"})
        monkeypatch.setattr(schema_copy.schema_catalog, "scalar", lambda cursor, sql: 0)
    answer = schema_copy.copy_schema(_request(db_type))
    assert answer["applied"]["phases"]["tables"]["done"] == 1
    assert answer["applied"]["errors"] == [{"phase": "verify", "name": "comparison of the two sides",
                                            "error": "Communication link failure"}]
    assert answer["verification"] is None and answer["message"].endswith("1 failed.")


def test_an_oracle_copy_that_holds_no_lock_says_so():
    """Two copies at once are what the lock is for; without the right to it the second was let in with nothing said."""
    class NoLock(Session):
        def execute(self, sql, *args):
            if "DBMS_LOCK" in sql:
                raise RuntimeError("PLS-00201: identifier 'SYS.DBMS_LOCK' must be declared")
            super().execute(sql, *args)
    with E.Oracle().lock(NoLock(Server(), False, None, Killed), "dbabrain:schema_copy:app.SHOP2", 1) as unlocked:
        assert "no lock is held" in unlocked and "PLS-00201" in unlocked
    with E.Oracle().lock(Server().session(autocommit=False), "dbabrain:schema_copy:app.SHOP2", 1) as unlocked:
        assert unlocked == ""
