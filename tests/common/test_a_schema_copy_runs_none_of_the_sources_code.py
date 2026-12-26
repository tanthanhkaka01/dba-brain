"""An index, a check, a generated column, a partition key or a row policy may call a function of its schema, and a trigger
is one. The server runs it as a row is written, as an index is built, as a constraint is checked - and for ``copy-schema``
that is with the rights of the login that runs the copy, commonly an administrator. Whoever owned the source's schema
could have a statement of theirs run as that login, on the destination and in a few cases by a plan alone.

**Loading the rows first does not help**: an index over rows that are there calls the function for each of them, and so
does a constraint that is added. So what these tests hold is what the copy *sends*: without ``run_source_code`` nothing
that would run such a function, on either side, and by name what was made another way or left out for it.

Each engine is its own case, because each lets a function in at other places and runs it as somebody else: PostgreSQL as
the writer or the table's owner, SQL Server as the caller, Oracle as the index's owner, MySQL nowhere but in a trigger.
"""

from __future__ import annotations

import json
import re

import pytest

from dbabrain.common import schema_catalog, schema_copy, schema_copy_engines as E
from dbabrain.common.schema_copy import SchemaCopyError, SchemaCopyRequest, Step
from dbabrain.lib import mssql_ddl


def _payload(db_type, **extra):
    login = {"db_type": db_type, "host": "192.0.2.1", "port": 1, "username": "copier", "password": "p"}
    if db_type == "oracle":
        login["service_name"] = "APP"
    sides = {"source": {"connection": login, "database_name": "app", "schema": "shop", "target": "A"},
             "destination": {"connection": {**login, "host": "192.0.2.2"}, "database_name": "app", "schema": "shop2",
                             "target": "B"}}
    return {**sides, **extra}


class _Cursor:
    """Records what it is sent and answers by the first marker the statement holds."""

    rowcount = -1

    def __init__(self, answers=()):
        self.sent: list[str] = []
        self.written: list[tuple[str, list]] = []
        self.answers = list(answers)
        self.description, self._rows = None, []

    def execute(self, sql, *args):
        self.sent.append(sql)
        self._rows = next((rows for marker, rows in self.answers if marker in sql), [])
        self.description = [(name,) for name in self._rows[0]] if self._rows else None
        return self

    def executemany(self, sql, rows):
        self.sent.append(sql)
        self.written.append((sql, rows))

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


@pytest.fixture
def copy(monkeypatch):
    """One whole ``copy-schema`` against two fake ends: the answer, and what each end was sent."""
    def run(db_type, source, dest=(), **extra):
        ends = {"A": _Cursor(source), "B": _Cursor([*dest, *source])}
        monkeypatch.setattr(E, "_connect", lambda engine, endpoint, request: _Connection(ends[endpoint.target]))
        monkeypatch.setattr(schema_copy, "_connect", lambda endpoint, request: _Connection(ends[endpoint.target]))
        return schema_copy.copy_schema(_payload(db_type, **extra)), ends["A"], ends["B"]
    return run


def _steps(answer):
    return {step["name"]: step for step in answer["plan"]["steps"]}


def _notes(answer, label):
    return [note for note in answer["plan"]["notes"] if note.startswith(f"{label}:")]


# ------------------------------------------------------------------------------------------------ the consent itself


@pytest.mark.parametrize("field", ["run_source_code", "keep_definer_rights"])
def test_a_consent_that_is_neither_true_nor_false_is_refused_by_its_name(field):
    """``"false"`` is true to Python: read loosely, the word that refuses gave the source's owner the login."""
    with pytest.raises(SchemaCopyError, match=f"{field} must be true or false; got 'false'"):
        SchemaCopyRequest.from_json(_payload("postgresql", **{field: "false"}))
    assert getattr(SchemaCopyRequest.from_json(_payload("postgresql")), field) is False
    assert getattr(SchemaCopyRequest.from_json(_payload("postgresql", **{field: True})), field) is True


# ------------------------------------------------------------------------------------------------ PostgreSQL

#: Node trees as PostgreSQL stores them, cut to what is read. 501 is a function of the schema, 65 the server's int4eq.
VAR = "{VAR :varno 1 :varattno 2}"
CONST = "{CONST :consttype 23 :constvalue 4 [ 1 0 0 0 ]}"
CALLS_501 = f"{{OPEXPR :opno 96 :opfuncid 65 :args ({{FUNCEXPR :funcid 501 :args ({VAR}) :location 8}} {CONST})}}"
CALLS_501_BARE = f"{{OPEXPR :opno 96 :opfuncid 65 :args ({{FUNCEXPR :funcid 501 :args ({CONST}) :location 8}} {CONST})}}"
PLAIN = f"{{OPEXPR :opno 96 :opfuncid 65 :args ({VAR} {CONST})}}"


@pytest.mark.parametrize("tree, calls", [
    (CALLS_501, {501: False, 65: False}),
    (CALLS_501_BARE, {501: True, 65: True}),
    # Called on a column in one place and on a constant in another: the second is enough.
    (f"({CALLS_501} {CALLS_501_BARE})", {501: True, 65: True}),
    # A name may hold a brace; PostgreSQL writes a backslash before it, and the node it stands in stays open.
    (f"{{FUNCEXPR :funcid 501 :colnames (a\\}}b\\{{VAR) :args ({VAR})}}", {501: False}),
    (f"{{COERCETODOMAIN :arg {VAR} :resulttype 16500}}", {"a domain's own check": False}),
    ("", {}),
])
def test_what_an_expression_calls_is_read_from_the_tree_postgresql_stores(tree, calls):
    assert E.called_in(tree) == calls


def _expression(kind, table, name, tree):
    return {"kind": kind, "table_name": table, "name": name, "tree": tree}


def _relation(oid, name, **facts):
    return {"oid": oid, "name": name, "kind": "r", "is_partition": False, "persistence": "p", "partkey": None, "bound": None,
            "parent": None, "options": None, "policies_apply": False, **facts}


def _pg(expressions=(), relations=(), *, opened=False, triggers=()):
    """A source with a table ``orders``, its function ``mark`` (oid 501) and a definition of each kind that may call it."""
    return [
        ("'partition key'", list(expressions)),
        ("l.lanname = 'sql' AS opened", [{"oid": 501, "name": "shop.mark", "opened": opened}]),
        ("t.tgfoid", list(triggers)),
        ("AS sequences", [{"tables": 0}]),
        ("quote_ident('shop')", [{"q": "shop"}]),
        ("FROM pg_namespace WHERE nspname", [{"x": 1}]),
        ("current_database()", [{"database_name": "app", "server_name": "s", "version": "v"}]),
        ("pg_try_advisory_lock", [{"got": True}]),
        ("c.relkind IN ('v', 'm')", [{"name": "mark", "kind": "function", "oid": 501, "definer": False}]),
        ("pg_get_partkeydef", list(relations) or [_relation(1, "orders")]),
        ("pg_get_functiondef", [{"def": "CREATE OR REPLACE FUNCTION shop.mark(integer)\n RETURNS integer\nAS $$ $$\n",
                                 "args": "integer"}]),
        ("WHERE a.attrelid = 1 ", [_column("id"), _column("total", generated="s", default_expr="mark(id)"),
                             _column("twice", generated="s", default_expr="(id * 2)")]),
        ("WHERE a.attrelid = ", [_column("at")]),
        ("pg_get_constraintdef", [
            {"table_name": "orders", "name": "orders_excl", "kind": "x", "def": "EXCLUDE USING btree (mark(id) WITH =)"},
            {"table_name": "orders", "name": "orders_ck", "kind": "c", "def": "CHECK ((mark(id) = 1))"},
            {"table_name": "orders", "name": "orders_old", "kind": "c", "def": "CHECK ((mark(id) = 2)) NOT VALID"},
            {"table_name": "orders", "name": "orders_plain", "kind": "c", "def": "CHECK ((id = 1))"}]),
        ("pg_get_indexdef", [
            {"table_name": "orders", "name": "by_mark", "def": "CREATE INDEX by_mark ON shop.orders (mark(id))",
             "parent_index": None},
            {"table_name": "orders", "name": "by_id", "def": "CREATE INDEX by_id ON shop.orders (id)",
             "parent_index": None}]),
        ("pg_get_triggerdef", [{"table_name": "orders", "name": "stamp", "def":
                                "CREATE TRIGGER stamp BEFORE INSERT ON shop.orders FOR EACH ROW EXECUTE FUNCTION mark()"}]),
        ('count(*) AS n FROM "shop"."', [{"n": 2}]),
        ("count(*) AS n", [{"n": 0}]),
        ('FROM "shop"."orders"', [{"id": 1, "total": 5}, {"id": 2, "total": 6}]),
    ]


def _column(name, **facts):
    return {"name": name, "type": "integer", "not_null": False, "identity": "", "generated": "", "default_expr": None,
            "collation": None, **facts}


#: The destination on a first run: nothing stands there that calls a function.
PG_NEW = [("'partition key'", []), ("t.tgfoid", [])]
CALLING = [_expression("check", "orders", "orders_ck", CALLS_501), _expression("check", "orders", "orders_old", CALLS_501),
           _expression("check", "orders", "orders_plain", PLAIN),
           _expression("index", "orders", "orders_excl", CALLS_501), _expression("index", "orders", "by_mark", CALLS_501),
           _expression("index", "orders", "by_id", ""), _expression("column", "orders", "total", CALLS_501),
           _expression("column", "orders", "twice", PLAIN)]


def test_on_postgresql_a_check_that_calls_a_function_is_made_after_the_rows_and_not_asked_about_them(copy):
    """Added over rows it would call the function for each, as whoever adds it: NOT VALID, it calls none."""
    answer, _, dest = copy("postgresql", _pg(CALLING), PG_NEW, mode="apply", with_data=["orders"])
    steps, sent = _steps(answer), dest.sent
    made = steps["constraint orders.orders_ck"]["sql"]
    assert made.endswith("CHECK ((mark(id) = 1)) NOT VALID")
    assert steps["constraint orders.orders_old"]["sql"].count("NOT VALID") == 1
    rows, function = next(i for i, sql in enumerate(sent) if sql.startswith("INSERT INTO")), \
        next(i for i, sql in enumerate(sent) if "FUNCTION \"shop2\".mark" in sql)
    assert rows < function < sent.index(made)
    [note] = _notes(answer, "constraint orders.orders_ck")
    assert "NOT VALID" in note and "shop.mark" in note
    # A check of the server's own functions is made in its place, before the rows, and validated.
    assert steps["constraint orders.orders_plain"]["sql"].endswith("CHECK ((id = 1))")
    assert sent.index(steps["constraint orders.orders_plain"]["sql"]) < rows
    assert not _notes(answer, "constraint orders.orders_plain")


def test_on_postgresql_an_index_that_calls_a_function_is_left_out_and_named(copy):
    """Built before the rows or after them, it calls the function as the table's owner: the login of the copy."""
    answer, _, dest = copy("postgresql", _pg(CALLING), PG_NEW, mode="apply")
    assert not [sql for sql in dest.sent if "by_mark" in sql or "orders_excl" in sql]
    assert _steps(answer)["index by_id"]["sql"].startswith("CREATE INDEX IF NOT EXISTS by_id")
    assert schema_copy.left_out_of(answer["plan"]["notes"]) == ["constraint orders.orders_excl", "index by_mark"]
    assert "shop.mark" in _notes(answer, "index by_mark")[0]


def test_on_postgresql_a_generated_column_that_calls_a_function_is_an_ordinary_one_with_the_sources_values(copy):
    answer, source, dest = copy("postgresql", _pg(CALLING), PG_NEW, mode="apply", with_data=["orders"])
    table = _steps(answer)["table orders"]["sql"]
    assert '"total" integer' in table and "mark(id)" not in table
    assert '"twice" integer GENERATED ALWAYS AS ((id * 2)) STORED' in table
    assert 'SELECT "id", "total" FROM "shop"."orders"' in source.sent
    [(insert, rows)] = dest.written
    assert '("id", "total")' in insert and rows == [[1, 5], [2, 6]]
    assert "ordinary column" in _notes(answer, "column orders.total")[0]


PARTITIONED = [_relation(1, "orders"), _relation(2, "events", kind="p", partkey="LIST (mark(at))"),
               _relation(3, "events_1", is_partition=True, parent="events", kind="p", partkey="LIST (at)", bound="DEFAULT"),
               _relation(4, "events_1_a", is_partition=True, parent="events_1", bound="DEFAULT")]


def test_on_postgresql_a_table_partitioned_by_a_function_is_left_out_with_every_partition(copy):
    """The key is worked out for each row, into the table or straight into a partition of a partition."""
    answer, source, dest = copy("postgresql", _pg([_expression("partition key", "events", "", CALLS_501)], PARTITIONED),
                                PG_NEW, mode="apply", with_data=["*"])
    assert answer["plan"]["tables"] == ["orders"]
    assert answer["plan"]["skipped_tables"] == ["events", "events_1", "events_1_a"]
    assert not [sql for sql in dest.sent if '"events' in sql]
    assert not [sql for sql in source.sent if 'FROM "shop"."events' in sql]
    assert schema_copy.left_out_of(answer["plan"]["notes"]) == ["table events, with its partitions"]


@pytest.mark.parametrize("why, answers", [
    ("its row level security policies", _pg(relations=[_relation(1, "orders", policies_apply=True)])),
    ("PostgreSQL runs shop.mark when the table is only read", _pg([_expression("index", "orders", "by_mark", CALLS_501_BARE)])),
    ("PostgreSQL runs shop.mark when the table is only read", _pg([_expression("statistics", "orders", "st", CALLS_501)],
                                                                 opened=True)),
])
def test_on_postgresql_rows_that_are_read_by_running_a_function_are_not_even_counted(copy, why, answers):
    """A plan counts, and a count reads: planning it works out an index's call on a constant, and what stands inside a
    SQL function; a policy runs for each row."""
    answer, source, dest = copy("postgresql", answers, PG_NEW, mode="apply", with_data=["orders"])
    assert not [sql for sql in source.sent if 'FROM "shop"."orders"' in sql]
    assert dest.written == [] and _steps(answer).get("orders") is None
    [note] = _notes(answer, "rows of orders")
    assert why in note and "LEFT OUT" in note


def test_on_postgresql_an_index_that_calls_a_function_on_a_column_does_not_keep_the_rows_back(copy):
    answer, _, dest = copy("postgresql", _pg([_expression("index", "orders", "by_mark", CALLS_501)]), PG_NEW,
                           mode="apply", with_data=["orders"])
    assert dest.written and not _notes(answer, "rows of orders")


def test_on_postgresql_what_is_the_servers_own_is_asked_of_the_catalog_and_never_of_a_name():
    """A function is safe by whose it is and what it is declared to do. The catalog's own can write a file and be
    called by a check; an extension's owner can add a function to it; the XML functions read a table by its name."""
    cursor = _Cursor([("'partition key'", CALLING)])
    assert E.PostgreSQL().source_code(cursor, "shop") == {}, "one the catalog calls the server's own is no code of the source"
    asked = cursor.sent[1]
    assert "p.oid IN (65, 501)" in asked
    for fact in ("n.nspname = 'pg_catalog'", "d.deptype = 'e'", "r.rolsuper", "p.provolatile = 'i'", "p.prorettype <> 'xml'"):
        assert fact in asked


def test_on_postgresql_the_source_is_read_with_its_checks_not_worked_out(copy):
    """A database's owner may have set ``constraint_exclusion``: a check is then worked out to plan a plain read."""
    _, source, _ = copy("postgresql", _pg(), with_data=["orders"])
    count = next(i for i, sql in enumerate(source.sent) if 'count(*) AS n FROM "shop"."orders"' in sql)
    assert "SET constraint_exclusion = off" in source.sent[:count]


def test_a_virtual_column_is_made_as_one_and_its_value_is_not_copied():
    """PostgreSQL 18's: read as neither kind, it was written as a default, and its table refused."""
    sql = E.PostgreSQL()._column_sql(_column("twice", generated="v", default_expr="(id * 2)"))  # noqa: SLF001
    assert sql == '"twice" integer GENERATED ALWAYS AS ((id * 2)) VIRTUAL'


def test_on_postgresql_a_request_that_allows_it_copies_each_as_written_and_is_told_what_runs(copy):
    answer, _, dest = copy("postgresql", _pg(CALLING, triggers=[{"table_name": "orders", "name": "stamp", "kind": "trigger"}]),
                           mode="apply", with_data=["orders"], run_source_code=True)
    steps = _steps(answer)
    assert steps["constraint orders.orders_ck"]["sql"].endswith("CHECK ((mark(id) = 1))")
    assert "GENERATED ALWAYS AS (mark(id)) STORED" in steps["table orders"]["sql"]
    assert "index by_mark" in steps and "constraint orders.orders_excl" in steps
    assert schema_copy.left_out_of(answer["plan"]["notes"]) == [] and dest.written
    notes = answer["plan"]["notes"]
    assert [note for note in notes if note.startswith("run_source_code is true")]
    for label in ("constraint orders.orders_ck", "index by_mark", "column orders.total"):
        assert "runs shop.mark" in _notes(answer, label)[0]


# ------------------------------------------------------------------------------- what stands on the destination


STANDING = [{"table_name": "orders", "name": "stamp", "kind": "trigger"}]


def test_a_table_whose_trigger_stands_already_is_not_loaded_and_says_so(copy):
    """The first run made the triggers after the rows. On the second they stand there, before the rows that failed."""
    answer, _, dest = copy("postgresql", _pg(), [("t.tgfoid", STANDING)], mode="apply", with_data=["orders"])
    assert dest.written == []
    [error] = answer["applied"]["errors"]
    assert error["name"] == "orders" and "trigger stamp" in error["error"] and "run_source_code: true" in error["error"]
    # The rest of the copy goes on.
    assert answer["applied"]["phases"]["modules"]["done"] == 2


def test_a_partition_is_held_to_the_key_of_a_parent_that_calls_a_function():
    pg = E.PostgreSQL()
    cursor = _Cursor([
        ("'partition key'", [_expression("partition key", "events", "", CALLS_501)]),
        ("AS opened", [{"oid": 501, "name": "shop2.mark", "opened": False}]),
        ("t.tgfoid", [{"table_name": "events_1", "name": "events", "kind": "parent"},
                      {"table_name": "events_1", "name": "orders", "kind": "parent"}])])
    standing = pg.code_on_write(cursor, SchemaCopyRequest.from_json(_payload("postgresql")))
    assert standing == {"events": ["partition key"], "events_1": ["partition key of events"]}


def test_what_stands_is_asked_by_the_catalogs_names_and_the_rows_go_in_under_the_schemas(copy):
    _, _, dest = copy("postgresql", _pg(), mode="apply", with_data=["orders"])
    asked = next(i for i, sql in enumerate(dest.sent) if "t.tgfoid" in sql)
    paths = [sql for sql in dest.sent[:asked] if "search_path" in sql]
    assert paths[-1] == "SET search_path = pg_catalog"
    insert = next(i for i, sql in enumerate(dest.sent) if sql.startswith("INSERT INTO"))
    assert [sql for sql in dest.sent[asked:insert] if "search_path" in sql] == ['SET search_path = "shop2"']


def test_when_what_stands_cannot_be_read_no_row_goes_in(copy, monkeypatch):
    def refused(self, cursor, request):
        raise RuntimeError("permission denied for table pg_trigger")
    monkeypatch.setattr(E.PostgreSQL, "code_on_write", refused)
    answer, _, dest = copy("postgresql", _pg(), mode="apply", with_data=["orders"])
    assert dest.written == []
    [error] = answer["applied"]["errors"]
    assert "is not known" in error["error"] and "permission denied" in error["error"]


# ------------------------------------------------------------------------------------------------ SQL Server


@pytest.mark.parametrize("expression, calls", [
    ("([shop].[mark]([id])=(1))", ["[shop].[mark]"]),
    ("([shop].[mark]([id])=(1) AND [shop].[mark]([x])=(2) OR [dbo].[odd ]]name] ([id])>(0))",
     ["[shop].[mark]", "[dbo].[odd ]]name]"]),
    ("(len([name])>(0) AND [a].[b]=(1))", []),
    # Only words inside a string, and inside a name.
    ("([name]<>'[shop].[mark](')", []),
    ("([a [shop]].[mark](]=(1))", []),
    ("(getdate()>[at])", []),
    # A text that cannot be read is taken for one that calls.
    ("([name]<>'not closed)", ["([name]<>'not closed)"]),
    ("", []),
])
def test_a_function_a_constraint_calls_is_found_in_the_text_sql_server_keeps(expression, calls):
    assert mssql_ddl.functions_called(expression) == calls


def _check(name, definition, **facts):
    return {"name": name, "definition": definition, "is_not_trusted": False, "is_disabled": False, **facts}


MS_COLUMN = {"type_name": "int", "type_schema": "sys", "is_user_defined": False, "max_length": 4, "precision": 10, "scale": 0,
             "is_nullable": True, "is_identity": False, "is_rowguidcol": False, "collation_name": None,
             "computed_definition": None, "is_persisted": None, "seed_value": None, "increment_value": None,
             "default_name": None, "default_definition": None}
MS = [
    ("SELECT SCHEMA_ID(", [{"id": 5}]),
    ("SERVERPROPERTY('ServerName')", [{"server_name": "S", "database_name": "app", "edition": "x", "product_version": "16"}]),
    ("sp_getapplock", [{"result": 0}]),
    ("FROM sys.tables t\n", [{"name": "orders"}]),
    ("JOIN sys.types ty", [{"name": "id", **MS_COLUMN},
                           {"name": "mark", **MS_COLUMN, "computed_definition": "([shop].[mark]([id]))"},
                           {"name": "code", **MS_COLUMN, "default_name": "df", "default_definition": "([shop].[mark]((1)))"}]),
    ("FROM sys.check_constraints\n", [_check("ck_mark", "([shop].[mark]([id])=(1))"), _check("ck_id", "([id]>(0))")]),
    ("LEFT JOIN sys.computed_columns cc", [{"name": "id"}, {"name": "code"}]),
    ("FROM sys.sql_modules m", [{"name": "mark", "type": "FN", "type_desc": "x", "run_as_id": None, "run_as_name": None,
                                 "definition": "CREATE FUNCTION [shop].[mark](@i int) RETURNS int AS BEGIN RETURN 1 END"}]),
    ("SELECT COUNT_BIG(*) FROM [shop].[orders]", [{"n": 1}]),
    ("SELECT [id], [code] FROM [shop].[orders]", [{"id": 7, "code": 8}]),
]
#: The destination on a first run: nothing stands there.
MS_NEW = [("COUNT_BIG(*) FROM [shop2]", [{"n": 0}]), ("FROM sys.check_constraints\n", [])]


def test_on_sql_server_a_check_that_calls_a_function_is_made_after_the_rows_with_nocheck(copy):
    """A function of a check runs as its caller; one that calls ``xp_cmdshell`` does it as the copy's sysadmin."""
    answer, _, dest = copy("sqlserver", MS, MS_NEW, mode="apply", with_data=["orders"])
    steps = _steps(answer)
    assert "WITH NOCHECK ADD CONSTRAINT [ck_mark]" in steps["ck_mark"]["sql"]
    assert "WITH CHECK ADD CONSTRAINT [ck_id]" in steps["ck_id"]["sql"]
    at = {word: next(i for i, sql in enumerate(dest.sent) if word in sql)
          for word in ("ADD CONSTRAINT [ck_id]", "INSERT INTO", "CREATE OR ALTER FUNCTION", "ADD CONSTRAINT [ck_mark]")}
    assert list(at) == sorted(at, key=at.get)
    [note] = _notes(answer, "check orders.ck_mark")
    assert "WITH NOCHECK" in note and "[shop].[mark]" in note and not _notes(answer, "check orders.ck_id")
    assert dest.written[0][1] == [[7, 8]] and answer["applied"]["errors"] == []


def test_on_sql_server_a_computed_column_and_a_default_stay_in_the_table_unnamed(copy):
    """The copy reads no computed column and states every default's value, so neither is worked out for it."""
    answer, _, _ = copy("sqlserver", MS, MS_NEW)
    table = _steps(answer)["orders"]["sql"]
    assert "[mark] AS ([shop].[mark]([id]))" in table and "DEFAULT ([shop].[mark]((1)))" in table
    assert not [note for note in answer["plan"]["notes"] if "column" in note or "default" in note]


def test_on_sql_server_a_request_that_allows_it_keeps_the_check_as_the_source_trusts_it(copy):
    answer, _, _ = copy("sqlserver", MS, MS_NEW, run_source_code=True)
    assert "WITH CHECK ADD CONSTRAINT [ck_mark]" in _steps(answer)["ck_mark"]["sql"]
    assert "runs [shop].[mark]" in _notes(answer, "check orders.ck_mark")[0]


def test_on_sql_server_rows_behind_a_security_policy_are_not_even_counted(copy):
    """Its function runs for whoever reads the table, and the rows it hides would be missing with nothing said."""
    policy = [("sys.security_predicates f\n", [{"name": "orders", "policy_name": "only_mine"}])]
    answer, source, dest = copy("sqlserver", [*policy, *MS], MS_NEW, mode="apply", with_data=["orders"])
    assert not [sql for sql in source.sent if "FROM [shop].[orders]" in sql] and dest.written == []
    [note] = _notes(answer, "rows of orders")
    assert "LEFT OUT" in note and "only_mine" in note
    allowed, _, dest = copy("sqlserver", [*policy, *MS], MS_NEW, mode="apply", with_data=["orders"], run_source_code=True)
    assert dest.written and "the rows it hides are not copied" in _notes(allowed, "rows of orders")[0]


def test_on_sql_server_a_policy_that_is_not_carried_is_listed():
    probe = next(item for item in schema_catalog.UNSUPPORTED_PROBES if item["feature"] == "security_policies")
    found = schema_catalog.unsupported_features(_Cursor([("sys.security_predicates", [{"name": "orders"}])]), "shop", [probe])
    assert found[0]["status"] == "present" and found[0]["objects"] == ["orders"]


@pytest.mark.parametrize("standing, loaded", [
    ([_check("ck_mark", "([shop2].[mark]([id])=(1))")], False),
    ([_check("ck_mark", "([shop2].[mark]([id])=(1))", is_disabled=True)], True),
    ([_check("ck_id", "([id]>(0))")], True),
])
def test_on_sql_server_a_table_whose_check_stands_already_is_loaded_only_when_it_runs_nothing(copy, standing, loaded):
    answer, _, dest = copy("sqlserver", MS, [("COUNT_BIG(*) FROM [shop2]", [{"n": 0}]), ("FROM sys.check_constraints\n", standing)],
                           mode="apply", with_data=["orders"])
    assert bool(dest.written) is loaded
    assert loaded or "check ck_mark" in answer["applied"]["errors"][0]["error"]


# ------------------------------------------------------------------------------------------------ MySQL


def test_on_mysql_a_table_whose_trigger_stands_already_is_not_loaded():
    """A trigger is all that runs code there: MySQL takes no stored function in a definition of a table."""
    cursor = _Cursor([("information_schema.triggers", [{"name": "trg", "table_name": "orders"}])])
    standing = E.MySQL().code_on_write(cursor, SchemaCopyRequest.from_json(_payload("mysql")))
    assert standing == {"orders": ["trigger trg"]}
    assert "trigger_schema = 'shop2'" in cursor.sent[0] and "event_manipulation = 'INSERT'" in cursor.sent[0]


def _like(value, pattern):
    return re.fullmatch(pattern.replace("%", ".*"), value, re.IGNORECASE) is not None


@pytest.mark.parametrize("extra, in_the_rows", [
    ("", True), ("auto_increment", True), ("DEFAULT_GENERATED", True),
    ("DEFAULT_GENERATED on update CURRENT_TIMESTAMP", True), ("STORED GENERATED", False), ("VIRTUAL GENERATED", False),
])
def test_on_mysql_a_column_with_an_expression_for_a_default_keeps_the_value_it_has(extra, in_the_rows):
    """``created_at timestamp DEFAULT CURRENT_TIMESTAMP`` is ``DEFAULT_GENERATED``. Taken for a generated column it was
    left out of the rows, and every row copied said it was created the moment it was copied - with nothing said."""
    cursor = _Cursor([("SHOW CREATE TABLE", [{"Table": "orders", "Create Table": "CREATE TABLE `orders` (`id` int)"}])])
    E.MySQL().plan(cursor, SchemaCopyRequest.from_json(_payload("mysql")), ["orders"], [], [])
    [asked] = [sql for sql in cursor.sent if "FROM information_schema.columns" in sql]
    left_out = re.findall(r"extra NOT LIKE '([^']+)'", asked)
    assert left_out and all(not _like(extra, pattern) for pattern in left_out) is in_the_rows


# ------------------------------------------------------------------------------------------------ Oracle


@pytest.mark.parametrize("expression, calls", [
    ('"SHOP"."MARK"("ID")', ['"SHOP"."MARK"']),
    ('UPPER("SHOP"."PKG"."MARK"("ID"))', ['"SHOP"."PKG"."MARK"']),
    ('UPPER("NAME")', []),
    ("'\"SHOP\".\"MARK\"('||\"NAME\"", []),
    ('"O\'F"||"MARK"("ID")||\'x\'', ['"MARK"']),
])
def test_a_function_of_a_user_is_told_from_oracles_own_by_its_quotes(expression, calls):
    assert [call for call in E._ORACLE_CALL.findall(expression) if call] == calls  # noqa: SLF001


def _oracle(callers=("MARK",)):
    return [
        ("FROM SYS.all_procedures", [{"name": name} for name in callers]),
        ("AS expression FROM SYS.all_tab_cols", [{"table_name": "ORDERS", "name": "TOTAL", "expression": '"SHOP"."MARK"("ID")'},
                                                 {"table_name": "ORDERS", "name": "TWICE", "expression": '"ID"*2'}]),
        ("FROM SYS.all_ind_expressions", [{"table_name": "ORDERS", "name": "BY_MARK", "expression": '"SHOP"."MARK"("ID")'},
                                          {"table_name": "ORDERS", "name": "BY_NAME", "expression": 'UPPER("NAME")'}]),
        ("triggering_event", [{"table_name": "ORDERS", "name": "STAMP"}]),
        ("all_users", [{"x": 1}]), ("SERVICE_NAME", [{"database_name": "app", "server_name": "s"}]),
        ("all_tables t\n", [{"name": "ORDERS"}]), ("GET_DDL", [{"ddl": "CREATE x"}]),
        ("FROM SYS.all_indexes\n", [{"name": "BY_MARK", "table_name": "ORDERS"}, {"name": "BY_NAME", "table_name": "ORDERS"}]),
        ("invalid_objects", [{"tables": 1}]), ("COUNT(*) AS n", [{"n": 0}]),
        ("FROM SYS.all_tab_cols", [{"name": "ID"}]),
    ]


def test_on_oracle_an_index_runs_its_function_as_its_owner_so_it_is_copied_into_a_schema_that_is_not_the_logins(copy):
    answer, _, _ = copy("oracle", _oracle(callers=()))
    assert {"index BY_MARK", "index BY_NAME"} <= set(_steps(answer)) and not schema_copy.left_out_of(answer["plan"]["notes"])


def test_on_oracle_a_copy_into_the_logins_own_schema_leaves_that_index_out(copy, monkeypatch):
    """There the index's owner is the login of the copy."""
    payload = _payload("oracle")
    own = {**payload["destination"], "schema": "copier"}
    answer, _, _ = copy("oracle", _oracle(callers=()), destination=own)
    assert "index BY_MARK" not in _steps(answer) and "index BY_NAME" in _steps(answer)
    assert schema_copy.left_out_of(answer["plan"]["notes"]) == ["index BY_MARK"]
    standing = E.Oracle().code_on_write(_Cursor(_oracle(callers=())),
                                        SchemaCopyRequest.from_json({**payload, "destination": {**own, "schema": "COPIER"}}))
    assert standing == {"ORDERS": ["column TOTAL", "index BY_MARK", "trigger STAMP"]}


def test_on_oracle_rows_whose_virtual_column_calls_as_its_caller_are_left_out(copy):
    """``AUTHID CURRENT_USER`` runs as whoever writes the row; a function made with its owner's rights does not."""
    answer, _, dest = copy("oracle", _oracle(), mode="apply", with_data=["orders"])
    assert "ORDERS" not in _steps(answer) and dest.written == []
    [note] = _notes(answer, "rows of ORDERS")
    assert "LEFT OUT" in note and "TOTAL" in note and "TWICE" not in note
    assert "ORDERS" in _steps(copy("oracle", _oracle(callers=()), with_data=["orders"])[0])
    assert "ORDERS" in _steps(copy("oracle", _oracle(callers=("ANOTHER",)), with_data=["orders"])[0])
    assert "ORDERS" in _steps(copy("oracle", _oracle(), with_data=["orders"], run_source_code=True)[0])


# ------------------------------------------------------------------------------------------------ the headline


def test_the_commands_one_line_names_what_was_left_out(monkeypatch, capsys):
    """The answer of an apply is read by its first line; a schema that lacks an index must not read as copied."""
    from dbabrain.common import cli_schema

    plan = {"steps": [Step("tables", "table orders", "x").to_json()], "tables": ["orders"], "counts": {}, "phases": ["tables"],
            "source": "A/app.shop", "destination": "B/app.shop2",
            "notes": ["what follows ...", "index by_mark: LEFT OUT - building it runs shop.mark", "view v: caller's rights"]}
    monkeypatch.setattr(schema_copy, "copy_schema", lambda request, progress: {
        "mode": "apply", "plan": plan, "applied": {"phases": {"tables": {"planned": 1, "done": 1}}, "errors": [], "rows_copied": 0}})
    assert cli_schema.run("copy-schema", ["{}", "--quiet"], lambda text, usage: ({}, 0)) == 0
    message = json.loads(capsys.readouterr().out)["message"]
    assert "LEFT OUT, the plan's notes say why: index by_mark." in message and "view v" not in message
