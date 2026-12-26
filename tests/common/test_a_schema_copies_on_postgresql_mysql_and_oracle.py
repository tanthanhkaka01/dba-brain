"""``copy-schema`` on PostgreSQL, MySQL and Oracle: SQL Server's request, plan and answer (ORD 516, E8).

``copy-schema`` was SQL Server only. A schema on another engine was copied by hand, one script per
ticket - the reason ``copy-schema`` exists. These tests hold the readers to what the the lab host labs
showed, 2026-12-08:

* **``pg_get_indexdef`` and ``pg_get_triggerdef`` qualify the table whatever the search_path.**
  Every index and trigger failed on the destination with ``schema "shop" does not exist``.
* **``ON ONLY`` on a partitioned table builds the parent's index and none of its partitions'.**
  The lab had 8 indexes on the source and 6 on the destination.
* **Oracle answers an unquoted alias in upper case** and DBMS_METADATA names a synonym's
  target schema whatever EMIT_SCHEMA says; an ALWAYS identity refuses the copied values.
* **Every name it calls is the server's own** (``test_a_schema_copy_gives_the_source_no_rights_at_either_end``).
* **A plan reads only the source**, and a re-run resumes: an object already there is counted, not
  failed.
"""

from __future__ import annotations

import pytest

from dbabrain.common import schema_copy, schema_copy_engines as E
from dbabrain.common.schema_copy import SchemaCopyError, SchemaCopyRequest, Step

PG = {"db_type": "postgresql", "host": "10.0.0.1", "port": 5432, "username": "u", "password": "p"}


def _request(**extra):
    return SchemaCopyRequest.from_json({
        "source": {"connection": PG, "database_name": "app", "schema": "shop", "target": "a"},
        "destination": {"connection": {**PG, "host": "10.0.0.2"}, "database_name": "app", "schema": "shop_copy",
                        "target": "b"}, **extra})


CATALOG = {
    "quote_ident(": [{"q": "shop"}],
    "pg_enum": [{"name": "order_state", "labels": "'new', 'paid'"}],
    "pg_sequence": [{"name": "customer_id_seq", "type": "integer", "start": 1, "inc": 1, "min": 1, "max": 2147483647,
                     "cache": 1, "cycle": False, "owned_by": "customer|id"}],
    "pg_get_partkeydef": [
        {"oid": 3, "name": "events_2026", "kind": "r", "is_partition": True, "persistence": "p", "partkey": None,
         "bound": "FOR VALUES FROM ('2026-01-01') TO ('2027-01-01')", "parent": "events", "options": None},
        {"oid": 1, "name": "customer", "kind": "r", "is_partition": False, "persistence": "p", "partkey": None,
         "bound": None, "parent": None, "options": None},
        {"oid": 2, "name": "events", "kind": "p", "is_partition": False, "persistence": "p",
         "partkey": "RANGE (at)", "bound": None, "parent": None, "options": None}],
    "pg_constraint c JOIN pg_class t": [
        {"table_name": "customer", "name": "customer_pkey", "kind": "p", "def": "PRIMARY KEY (id)"},
        {"table_name": "customer", "name": "customer_name_check", "kind": "c", "def": "CHECK ((name <> ''))"},
        {"table_name": "customer", "name": "customer_ref_fkey", "kind": "f", "def": "FOREIGN KEY (id) REFERENCES customer(id)"}],
    "pg_get_indexdef": [
        {"table_name": "events_2026", "name": "events_2026_at_idx", "parent_index": "events_at_idx",
         "def": "CREATE INDEX events_2026_at_idx ON shop.events_2026 USING btree (at)"},
        {"table_name": "events", "name": "events_at_idx", "parent_index": None,
         "def": "CREATE INDEX events_at_idx ON ONLY shop.events USING btree (at)"}],
    "pg_get_triggerdef": [{"table_name": "customer", "name": "audit",
                           "def": "CREATE TRIGGER audit AFTER INSERT ON shop.customer FOR EACH ROW EXECUTE FUNCTION f()"}],
    "pg_get_functiondef": [{"def": "CREATE OR REPLACE FUNCTION shop.f()\n RETURNS trigger\nAS $$ BEGIN "
                                   "INSERT INTO shop.log VALUES (1); RETURN NEW; END $$"}],
    "count(*) AS n FROM": [{"n": 7}],
}
COLUMNS = {
    1: [{"name": "id", "type": "integer", "not_null": True, "identity": "", "generated": "",
         "default_expr": "nextval('customer_id_seq'::regclass)", "collation": None},
        {"name": "name", "type": "text", "not_null": True, "identity": "", "generated": "", "default_expr": None,
         "collation": "pg_catalog.\"C\""}],
    2: [{"name": "at", "type": "date", "not_null": True, "identity": "", "generated": "", "default_expr": None,
         "collation": None}],
    3: [{"name": "at", "type": "date", "not_null": True, "identity": "", "generated": "", "default_expr": None,
         "collation": None}],
}


@pytest.fixture
def catalog(monkeypatch):
    def rows(cursor, sql, db_type):
        if "FROM pg_attribute a JOIN pg_type" in sql:
            oid = int(sql.split("a.attrelid = ")[1].split()[0])
            return COLUMNS[oid]
        for marker, answer in CATALOG.items():
            if marker in sql:
                return answer
        return []
    monkeypatch.setattr(E, "_rows", rows)


def _plan(**extra):
    request = _request(**extra)
    modules = [{"name": "f", "kind": "function", "oid": 9}]
    return E.PostgreSQL().plan(None, request, ["customer", "events", "events_2026"], modules, notes := []), notes


def test_a_partitioned_table_comes_before_its_partitions_and_a_partition_names_its_parent(catalog):
    steps, _ = _plan()
    tables = [s for s in steps if s.name.startswith("table ")]
    assert [s.name for s in tables] == ["table customer", "table events", "table events_2026"]
    assert tables[1].sql.endswith("PARTITION BY RANGE (at)")
    assert tables[2].sql == ('CREATE TABLE IF NOT EXISTS "events_2026" PARTITION OF "events" '
                             "FOR VALUES FROM ('2026-01-01') TO ('2027-01-01')")


def test_types_and_sequences_come_first_and_a_serial_sequence_is_owned_by_its_column(catalog):
    steps, _ = _plan()
    assert steps[0].sql == """CREATE TYPE "order_state" AS ENUM ('new', 'paid')"""
    assert steps[1].sql.startswith('CREATE SEQUENCE IF NOT EXISTS "customer_id_seq" AS integer')
    assert any(s.sql == 'ALTER SEQUENCE "customer_id_seq" OWNED BY "customer"."id"' for s in steps)


def test_each_constraint_kind_goes_to_its_phase(catalog):
    steps, _ = _plan()
    phase = {s.name: s.phase for s in steps if s.name.startswith("constraint ")}
    assert phase == {"constraint customer.customer_pkey": "tables", "constraint customer.customer_name_check": "checks",
                     "constraint customer.customer_ref_fkey": "foreign_keys"}


def test_a_partitioned_index_is_built_on_only_the_parent_then_each_partition_then_attached(catalog):
    """ON ONLY alone gave 6 indexes for the source's 8 on the lab."""
    steps, _ = _plan()
    indexes = [s.sql for s in steps if s.phase == "indexes"]
    assert indexes == [
        'CREATE INDEX IF NOT EXISTS events_at_idx ON ONLY "shop_copy".events USING btree (at)',
        'CREATE INDEX IF NOT EXISTS events_2026_at_idx ON "shop_copy".events_2026 USING btree (at)',
        'ALTER INDEX "events_at_idx" ATTACH PARTITION "events_2026_at_idx"']


def test_an_index_or_trigger_lands_on_the_destination_schema_though_the_catalog_qualifies_it(catalog):
    steps, _ = _plan()
    [trigger] = [s for s in steps if s.name.startswith("trigger ")]
    assert trigger.sql == 'CREATE TRIGGER audit AFTER INSERT ON "shop_copy".customer FOR EACH ROW EXECUTE FUNCTION f()'
    assert E.PostgreSQL().on_dest('CREATE INDEX i ON "My S".t USING btree (a)', '"My S"', "x") == \
        'CREATE INDEX i ON "x".t USING btree (a)'


def test_a_functions_own_name_moves_to_the_destination_and_a_schema_in_its_body_is_said(catalog):
    steps, notes = _plan()
    [function] = [s for s in steps if s.name == "function f"]
    assert function.sql.startswith('CREATE OR REPLACE FUNCTION "shop_copy".f()')
    assert "INSERT INTO shop.log" in function.sql
    assert any("its body names schema shop" in note for note in notes)


def test_a_column_keeps_its_default_collation_and_not_null(catalog):
    steps, _ = _plan()
    customer = next(s for s in steps if s.name == "table customer")
    assert "\"id\" integer DEFAULT nextval('customer_id_seq'::regclass) NOT NULL" in customer.sql
    assert '"name" text COLLATE pg_catalog."C" NOT NULL' in customer.sql


def test_identity_and_generated_columns_are_rendered_as_the_engine_has_them():
    pg = E.PostgreSQL()
    assert pg._column_sql({"name": "id", "type": "bigint", "identity": "a", "not_null": True}) == \
        '"id" bigint GENERATED ALWAYS AS IDENTITY NOT NULL'
    assert pg._column_sql({"name": "t", "type": "numeric", "generated": "s", "default_expr": "(q * p)"}) == \
        '"t" numeric GENERATED ALWAYS AS ((q * p)) STORED'


def test_rows_are_copied_for_the_named_tables_and_never_through_a_partitioned_parent(catalog):
    steps, _ = _plan(with_data=["customer", "events*"])
    assert [s.name for s in steps if s.kind == "data"] == ["customer", "events_2026"]
    customer = next(s for s in steps if s.kind == "data" and s.name == "customer")
    assert customer.detail["source_rows"] == 7 and customer.detail["sequences"] == ["id"]


def test_an_always_identity_column_is_loaded_overriding_its_system_value():
    pg = E.PostgreSQL()
    assert pg.insert_sql("s", "t", ["id", "a"], "%s, %s", {"always_identity": True}) == \
        'INSERT INTO "s"."t" ("id", "a") OVERRIDING SYSTEM VALUE VALUES (%s, %s)'
    assert "OVERRIDING" not in pg.insert_sql("s", "t", ["a"], "%s", {})


def test_the_phases_postgresql_has_no_counterpart_for_are_said_in_the_plan(catalog, monkeypatch):
    engine = E.PostgreSQL()
    monkeypatch.setattr(engine, "tables", lambda cursor, schema: ["customer"])
    monkeypatch.setattr(engine, "modules", lambda cursor, schema: [])
    monkeypatch.setattr(engine, "unsupported", lambda cursor, schema: [])
    plan = E.build_plan(engine, None, _request(map_filegroups={"FG": "PRIMARY"}))
    notes = " | ".join(plan["notes"])
    assert "change_tracking_tables: no counterpart on PostgreSQL" in notes
    assert "partitions: a partitioned table and its partitions are tables" in notes
    assert "map_filegroups is SQL Server's and is not read on postgresql" in notes
    phases = [s["phase"] for s in plan["steps"]]
    assert phases == sorted(phases, key=list(schema_copy.PHASES).index)


class _Cursor:
    def __init__(self, fail=()):
        self.ran, self.fail = [], dict(fail)

    def execute(self, sql):
        self.ran.append(sql)
        if sql in self.fail:
            raise RuntimeError(self.fail[sql])


def test_an_object_already_on_the_destination_is_counted_there_not_failed(monkeypatch):
    engine = E.PostgreSQL()
    plan = {"phases": ["tables"], "steps": [Step("tables", "type t", "CREATE TYPE t").to_json(),
                                            Step("tables", "table x", "CREATE TABLE x").to_json()]}
    cursor = _Cursor({"CREATE TYPE t": 'type "t" already exists'})
    out = E.apply_plan(engine, plan, source_cursor=None, dest_cursor=cursor, request=_request(),
                       dest_connection=None, say=lambda m: None)
    assert out["phases"]["tables"] == {"planned": 2, "done": 2, "already_there": 1, "passes": 1}
    assert out["errors"] == []
    assert cursor.ran[0] == 'CREATE SCHEMA IF NOT EXISTS "shop_copy"'
    assert cursor.ran[1] == 'SET search_path = "shop_copy"'


def test_a_module_is_retried_while_each_pass_makes_progress(monkeypatch):
    engine = E.PostgreSQL()
    plan = {"phases": ["modules"], "steps": [Step("modules", "view b", "VIEW b").to_json(),
                                             Step("modules", "view a", "VIEW a").to_json()]}

    class Ordered(_Cursor):
        def execute(self, sql):
            self.ran.append(sql)
            if sql == "VIEW b" and "VIEW a" not in self.ran:
                raise RuntimeError("relation a does not exist")
    out = E.apply_plan(engine, plan, source_cursor=None, dest_cursor=Ordered(), request=_request(),
                       dest_connection=None, say=lambda m: None)
    assert out["phases"]["modules"]["done"] == 2 and out["phases"]["modules"]["passes"] == 2


def test_two_engines_are_refused_and_an_unserved_engine_named():
    with pytest.raises(SchemaCopyError, match="copies within one engine"):
        E.engine_for(_request().__class__.from_json({
            "source": {"connection": PG, "database_name": "a", "schema": "s"},
            "destination": {"connection": {**PG, "db_type": "oracle"}, "database_name": "a", "schema": "s2"}}))
    with pytest.raises(SchemaCopyError, match="db2. is not supported"):
        E.engine_for(SchemaCopyRequest.from_json({
            "source": {"connection": {**PG, "db_type": "db2"}, "database_name": "a", "schema": "s"},
            "destination": {"connection": {**PG, "db_type": "db2"}, "database_name": "a", "schema": "s2"}}))


def test_copy_schema_hands_another_engine_to_its_reader_and_keeps_sql_server_its_own(monkeypatch):
    seen = []
    monkeypatch.setattr(E, "copy_schema", lambda parsed, progress=None: seen.append(parsed) or {"mode": "plan"})
    assert schema_copy.copy_schema({
        "source": {"connection": PG, "database_name": "app", "schema": "shop"},
        "destination": {"connection": PG, "database_name": "app", "schema": "shop_copy"}}) == {"mode": "plan"}
    assert seen and seen[0].dest.schema == "shop_copy"


# --------------------------------------------------------------------------- #
# MySQL (E8b)
# --------------------------------------------------------------------------- #
MY = {"db_type": "mysql", "host": "10.0.0.1", "port": 3306, "username": "u", "password": "p"}
CREATE_ORDERS = ("CREATE TABLE `orders` (\n  `id` bigint NOT NULL AUTO_INCREMENT,\n  `customer_id` int NOT NULL,\n"
                 "  PRIMARY KEY (`id`),\n  KEY `orders_customer_fk` (`customer_id`),\n"
                 "  CONSTRAINT `orders_customer_fk` FOREIGN KEY (`customer_id`) REFERENCES `customer` (`id`),\n"
                 "  CONSTRAINT `orders_qty_check` CHECK ((`id` > 0))\n) ENGINE=InnoDB")


def test_a_mysql_table_is_created_without_its_foreign_keys_which_come_last():
    create, keys = E.MySQL().split_foreign_keys(CREATE_ORDERS)
    assert "FOREIGN KEY" not in create and "CONSTRAINT `orders_qty_check` CHECK" in create
    assert "KEY `orders_customer_fk` (`customer_id`)" in create
    assert keys == [("orders_customer_fk", "CONSTRAINT `orders_customer_fk` FOREIGN KEY (`customer_id`) "
                                           "REFERENCES `customer` (`id`)")]


def test_a_mysql_definer_is_left_to_the_copying_login():
    my = E.MySQL()
    assert my.strip_definer("CREATE DEFINER=`root`@`%` PROCEDURE `p`() SELECT 1") == "CREATE PROCEDURE `p`() SELECT 1"
    assert my.strip_definer("CREATE ALGORITHM=UNDEFINED DEFINER=`app`@`10.%` SQL SECURITY DEFINER VIEW `v` AS select 1") \
        == "CREATE ALGORITHM=UNDEFINED SQL SECURITY DEFINER VIEW `v` AS select 1"


def test_on_mysql_the_schema_is_a_database_and_an_unnamed_one_is_the_database_connected_to():
    request = SchemaCopyRequest.from_json({
        "source": {"connection": MY, "database_name": "shop"},
        "destination": {"connection": {**MY, "host": "10.0.0.2"}, "database_name": "mysql", "schema": "shop_copy"}})
    assert E.MySQL.schema_of(request.source) == "shop" and E.MySQL.schema_of(request.dest) == "shop_copy"


@pytest.fixture
def mysql_catalog(monkeypatch):
    answers = [
        ("default_character_set_name", [{"cs": "utf8mb4", "co": "utf8mb4_0900_ai_ci"}]),
        ("SHOW CREATE TABLE", [{"Table": "orders", "Create Table": CREATE_ORDERS}]),
        ("FROM information_schema.columns", [{"name": "id"}, {"name": "customer_id"}]),
        ("COUNT(*) AS n FROM", [{"n": 4}]),
        ("SHOW CREATE VIEW", [{"View": "v", "Create View": "CREATE ALGORITHM=UNDEFINED DEFINER=`root`@`%` SQL SECURITY "
                                                           "DEFINER VIEW `v` AS select `shop`.`orders`.`id` AS `id` "
                                                           "from `shop`.`orders`"}]),
        ("SHOW CREATE PROCEDURE", [{"Procedure": "p", "sql_mode": "", "Create Procedure":
                                    "CREATE DEFINER=`root`@`%` PROCEDURE `p`() SELECT * FROM `shop`.`orders`"}]),
        ("information_schema.triggers", [{"name": "trg", "table_name": "orders"}]),
        ("SHOW CREATE TRIGGER", [{"Trigger": "trg", "sql_mode": "", "SQL Original Statement":
                                  "CREATE DEFINER=`root`@`%` TRIGGER `trg` AFTER INSERT ON `orders` FOR EACH ROW SET @x = 1"}]),
    ]

    def rows(cursor, sql, db_type):
        for marker, answer in answers:
            if marker in sql:
                return answer
        return []
    monkeypatch.setattr(E, "_rows", rows)


def test_a_mysql_plan_carries_tables_rows_views_routines_triggers_and_foreign_keys_last(mysql_catalog):
    my = E.MySQL()
    request = SchemaCopyRequest.from_json({
        "source": {"connection": MY, "database_name": "mysql", "schema": "shop"},
        "destination": {"connection": MY, "database_name": "mysql", "schema": "shop_copy"}, "with_data": ["orders"],
        "keep_definer_rights": True})
    notes: list[str] = []
    steps = my.plan(None, request, ["orders"], [{"name": "v", "kind": "view"}, {"name": "p", "kind": "procedure"}], notes)
    assert [(s.phase, s.name) for s in steps] == [
        ("tables", "table orders"), ("data", "orders"), ("modules", "view v"), ("modules", "procedure p"),
        ("modules", "trigger orders.trg"), ("foreign_keys", "constraint orders.orders_customer_fk")]
    assert steps[0].sql.startswith("CREATE TABLE IF NOT EXISTS `orders`")
    assert steps[1].detail == {"table": "orders", "columns": ["id", "customer_id"], "source_rows": 4}
    # MySQL's canonical view text names its database on every column: that name is the destination's.
    assert steps[2].sql == ("CREATE OR REPLACE ALGORITHM=UNDEFINED SQL SECURITY DEFINER VIEW `v` AS select "
                            "`shop_copy`.`orders`.`id` AS `id` from `shop_copy`.`orders`")
    assert "`shop`.`orders`" in steps[3].sql and any("its body names database shop" in n for n in notes)
    assert "trigger orders.trg: owner's rights" in notes
    assert my.create_schema("shop_copy") == [
        "CREATE DATABASE IF NOT EXISTS `shop_copy` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci"]


def test_a_mysql_object_already_there_is_known_by_its_error_code():
    assert E.MySQL.already_there(RuntimeError("(1304, 'PROCEDURE p already exists')"))
    assert E.MySQL.already_there(RuntimeError("(1826, \"Duplicate foreign key constraint name 'fk'\")"))
    assert not E.MySQL.already_there(RuntimeError("(1452, 'Cannot add or update a child row')"))


# --------------------------------------------------------------------------- #
# Oracle (E8c)
# --------------------------------------------------------------------------- #
ORA = {"db_type": "oracle", "host": "10.0.0.1", "port": 1521, "username": "system", "password": "p",
       "service_name": "FREEPDB1"}


class _Recorder:
    def __init__(self):
        self.executed: list[str] = []

    def execute(self, sql, *args):
        self.executed.append(sql)


def _ora_request(**extra):
    return SchemaCopyRequest.from_json({
        "source": {"connection": ORA, "database_name": "FREEPDB1", "schema": "SHOP"},
        "destination": {"connection": {**ORA, "service_name": "FREEPDB4"}, "database_name": "FREEPDB4",
                        "schema": "SHOP_COPY"}, **extra})


def test_on_oracle_the_schema_is_a_user_named_in_upper_case_unless_it_is_quoted():
    request = SchemaCopyRequest.from_json({
        "source": {"connection": ORA, "database_name": "FREEPDB1", "schema": "shop"},
        "destination": {"connection": ORA, "database_name": "FREEPDB1", "schema": '"MixedCase"'}})
    assert E.Oracle.schema_of(request.source) == "SHOP" and E.Oracle.schema_of(request.dest) == "MixedCase"


def test_oracle_rows_are_read_with_lower_case_keys_and_other_engines_rows_as_they_come(monkeypatch):
    # Oracle answers an unquoted alias in upper case; MySQL's SHOW CREATE keys are mixed case and stay so.
    monkeypatch.setattr(E.sql_run, "query_rows", lambda cursor, sql, db_type: [{"NAME": "T", "Create Table": "x"}])
    assert E._rows(None, "q", "oracle") == [{"name": "T", "create table": "x"}]
    assert E._rows(None, "q", "mysql") == [{"NAME": "T", "Create Table": "x"}]


def test_a_missing_oracle_destination_is_a_schema_only_user_with_a_quota():
    block = E.Oracle().create_schema("SHOP_COPY")[0]
    assert "WHERE username = 'SHOP_COPY'" in block and "IF n = 0 THEN" in block
    assert 'CREATE USER "SHOP_COPY" NO AUTHENTICATION' in block
    assert "QUOTA UNLIMITED ON" in block and "DEFAULT_PERMANENT_TABLESPACE" in block


@pytest.fixture
def oracle_catalog(monkeypatch):
    ddl = {
        ("SEQUENCE", "ORDER_NO"): 'CREATE SEQUENCE  "ORDER_NO"  START WITH 1000',
        ("TABLE", "ORDERS"): 'CREATE TABLE "ORDERS" ("ID" NUMBER GENERATED ALWAYS AS IDENTITY, "NOTE" CLOB)',
        ("INDEX", "ORDERS_STATE_IDX"): 'CREATE INDEX "ORDERS_STATE_IDX" ON "ORDERS" ("STATE")',
        ("SYNONYM", "ORD"): 'CREATE OR REPLACE EDITIONABLE SYNONYM "ORD" FOR "SHOP"."ORDERS"',
        ("PACKAGE_SPEC", "PKG"): 'CREATE OR REPLACE EDITIONABLE PACKAGE "PKG" as function n return number; end;',
        ("PACKAGE_BODY", "PKG"): 'CREATE OR REPLACE EDITIONABLE PACKAGE BODY "PKG" as function n return number '
                                 'as begin return 1; end; end;',
        ("VIEW", "V"): 'CREATE OR REPLACE FORCE EDITIONABLE VIEW "V" AS select * from "SHOP"."ORDERS"',
        ("TRIGGER", "TRG"): 'CREATE OR REPLACE EDITIONABLE TRIGGER "TRG" after insert on orders for each row '
                            'begin null; end;\nALTER TRIGGER "TRG" DISABLE',
        ("REF_CONSTRAINT", "ORDERS_FK"): 'ALTER TABLE "ORDERS" ADD CONSTRAINT "ORDERS_FK" FOREIGN KEY ("C") '
                                         'REFERENCES "CUSTOMER" ("ID") ENABLE',
    }
    answers = [
        ("FROM SYS.all_sequences", [{"name": "ORDER_NO"}]),
        ("FROM SYS.all_tab_identity_cols", [{"table_name": "ORDERS", "column_name": "ID", "generation_type": "ALWAYS"}]),
        ("FROM SYS.all_tab_cols", [{"name": "ID"}, {"name": "NOTE"}]),
        ("COUNT(*) AS n FROM", [{"n": 7}]),
        ("FROM SYS.all_indexes", [{"name": "ORDERS_STATE_IDX", "table_name": "ORDERS"},
                              {"name": "OTHER_IDX", "table_name": "NOT_COPIED"}]),
        ("FROM SYS.all_triggers", [{"name": "TRG", "table_name": "ORDERS", "status": "DISABLED"}]),
        ("FROM SYS.all_constraints", [{"name": "ORDERS_FK", "table_name": "ORDERS"}]),
    ]

    def rows(cursor, sql, db_type):
        if "DBMS_METADATA.GET_DDL" in sql:
            kind, name = sql.split("GET_DDL(")[1].split(",")[:2]
            return [{"ddl": ddl.get((kind.strip(" '"), name.strip(" '")), "")}]
        for marker, answer in answers:
            if marker in sql:
                return answer
        return []
    monkeypatch.setattr(E, "_rows", rows)


def test_an_oracle_plan_reads_dbms_metadata_without_schema_and_puts_foreign_keys_last(oracle_catalog):
    cursor, notes = _Recorder(), []
    steps = E.Oracle().plan(cursor, _ora_request(with_data=["ORDERS"]), ["ORDERS"],
                            [{"name": "ORD", "kind": "synonym"}, {"name": "PKG", "kind": "package"},
                             {"name": "V", "kind": "view"}], notes)
    # The definitions name no schema and no tablespace: the destination's own default takes them.
    transforms = cursor.executed[0]
    for param in ("EMIT_SCHEMA", "SEGMENT_ATTRIBUTES", "TABLESPACE", "REF_CONSTRAINTS"):
        assert f"'{param}', FALSE" in transforms
    assert [(s.phase, s.name) for s in steps] == [
        ("tables", "sequence ORDER_NO"), ("tables", "table ORDERS"), ("data", "ORDERS"),
        ("indexes", "index ORDERS_STATE_IDX"), ("modules", "synonym ORD"), ("modules", "package PKG"),
        ("modules", "package body PKG"), ("modules", "view V"), ("modules", "trigger ORDERS.TRG"),
        ("modules", "trigger TRG disabled"), ("foreign_keys", "constraint ORDERS.ORDERS_FK")]
    assert steps[2].detail == {"table": "ORDERS", "columns": ["ID", "NOTE"], "source_rows": 7,
                               "identity": {"ID": "ALWAYS"}}


@pytest.mark.parametrize(("written", "copied"), [
    ('CREATE INDEX "I" ON "ORDERS" ("SHOP"."MARK"("ID"))', 'CREATE INDEX "I" ON "ORDERS" ("SHOP_COPY"."MARK"("ID"))'),
    ('"V" NUMBER GENERATED ALWAYS AS ("SHOP"."PKG"."F"("ID")) VIRTUAL', '"V" NUMBER GENERATED ALWAYS AS ("SHOP_COPY"."PKG"."F"("ID")) VIRTUAL'),
    # Not the schema's own: a text, another schema, a package that has its name.
    ("\"N\" VARCHAR2(30) DEFAULT 'it''s \"SHOP\".x'", "\"N\" VARCHAR2(30) DEFAULT 'it''s \"SHOP\".x'"),
    ('("OTHER"."SHOP"."F"("ID"))', '("OTHER"."SHOP"."F"("ID"))')])
def test_an_oracle_definition_calls_the_functions_of_the_schema_it_is_copied_into(written, copied):
    """``EMIT_SCHEMA`` off leaves the schema in an expression: under another name, on a server without the source's schema, the
    index and the virtual column were refused (ORA-00942, ORA-60535 on Oracle 23); beside it, they called the source's."""
    assert E.Oracle().on_dest(written, "SHOP", "SHOP_COPY") == copied


def test_an_oracle_synonym_into_the_source_schema_points_into_the_copy_and_other_text_is_said(oracle_catalog):
    notes: list[str] = []
    steps = E.Oracle().plan(_Recorder(), _ora_request(), ["ORDERS"],
                            [{"name": "ORD", "kind": "synonym"}, {"name": "V", "kind": "view"}], notes)
    named = {s.name: s.sql for s in steps}
    assert named["synonym ORD"].endswith('FOR "SHOP_COPY"."ORDERS"')
    assert '"SHOP"."ORDERS"' in named["view V"] and notes == ["view V: its text names schema SHOP - copied as written"]


def test_an_oracle_trigger_is_created_alone_and_disabled_after_when_the_source_has_it_disabled(oracle_catalog):
    steps = E.Oracle().plan(_Recorder(), _ora_request(), ["ORDERS"], [], [])
    named = {s.name: s.sql for s in steps}
    assert "ALTER TRIGGER" not in named["trigger ORDERS.TRG"]
    assert named["trigger TRG disabled"] == 'ALTER TRIGGER "TRG" DISABLE'


def test_an_always_identity_takes_the_copied_values_and_restarts_past_them():
    oracle, cursor = E.Oracle(), _Recorder()
    detail = {"table": "ORDERS", "identity": {"ID": "ALWAYS"}}
    oracle.before_data(cursor, "SHOP_COPY", detail)
    said = oracle.after_data(cursor, "SHOP_COPY", detail)
    assert cursor.executed == [
        'ALTER TABLE "SHOP_COPY"."ORDERS" MODIFY ("ID" GENERATED BY DEFAULT AS IDENTITY)',
        'ALTER TABLE "SHOP_COPY"."ORDERS" MODIFY ("ID" GENERATED ALWAYS AS IDENTITY (START WITH LIMIT VALUE))']
    assert said == ["ORDERS.ID: identity restarted past the rows copied"]


def test_an_oracle_object_already_there_is_known_by_its_error_code():
    assert E.Oracle.already_there(RuntimeError("ORA-00955: name is already used by an existing object"))
    assert E.Oracle.already_there(RuntimeError("ORA-02275: such a referential constraint already exists"))
    assert not E.Oracle.already_there(RuntimeError("ORA-02291: integrity constraint violated"))
