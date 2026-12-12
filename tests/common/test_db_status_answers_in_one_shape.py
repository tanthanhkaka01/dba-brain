"""One command answers "what state is this server in", for every engine and at three depths.

Asked for on 2026-09-16, after a restore reported `done` over a database nobody could open: *the
DB status query must be a common CLI, JSON object in, JSON object out, so it can be reused; and it
should cover instance status, each database, and each schema, for SQL Server, PostgreSQL and
Oracle.*

The question was already being asked in several places — the restore workflow, the SLA grader, the
fleet page, `/spbot_*` commands — and each answered it its own way, which is how three callers grow
three notions of "online" and disagree about the same server on the same afternoon.

Two properties are the whole point and are asserted here rather than left to the engines:

* **The instance is checked at every depth.** A verdict about a database on an instance nobody
  could reach is a guess. When the instance does not answer, nothing deeper is attempted — asking
  anyway produces a second, less useful copy of the same failure.
* **A state column is never the whole answer.** A real statement is run at the depth asked for,
  because a database can read ONLINE and still refuse a query while it finishes an upgrade step.
"""

from __future__ import annotations

import pytest

from dbabrain.common import db_catalog, dbstatus


#: The login a caller states - common.cli reads no configuration (rules R09), so every request here
#: carries one. RFC 5737 address; nothing connects to it.
CONNECTION = {"db_type": "sqlserver", "host": "192.0.2.10", "port": 1433, "username": "u", "password": "p"}


@pytest.fixture
def server(monkeypatch):
    """A fake SQL Server: one reachable instance, three databases, one of them still RESTORING."""
    state = {
        "instance": [{"version": "16.0.1000", "edition": "Developer", "state": "ONLINE"}],
        "databases": {"SALES": "ONLINE", "ORDERS": "ONLINE", "STAGING": "RESTORING"},
        "answers": True,
        "queries": [],
    }

    monkeypatch.setattr(db_catalog, "_resolve",
                        lambda parsed: {"db_type": "sqlserver", "server_id": "ACME-SQL01"})

    def fake_query(parsed, sql, *, database=""):
        state["queries"].append((sql, database))
        if "SERVERPROPERTY" in sql:
            if state["instance"] is None:
                raise db_catalog.DbCatalogError("connect failed: host unreachable")
            return state["instance"]
        if not state["answers"]:
            raise db_catalog.DbCatalogError("Msg 942: database cannot be opened")
        return [{"n": 7}]

    monkeypatch.setattr(db_catalog, "_query", fake_query)
    monkeypatch.setattr(db_catalog, "list_databases", lambda request: {
        "databases": [{"name": n, "state": s} for n, s in state["databases"].items()]})
    monkeypatch.setattr(db_catalog, "list_schemas", lambda request: {
        "schemas": [{"name": "dbo"}, {"name": "sales"}]})
    return state


def test_the_default_depth_is_the_instance(server) -> None:
    answer = dbstatus.status({"target": "ACME-SQL01", "connection": CONNECTION})

    assert answer["depth"] == "instance"
    assert answer["ok"] is True
    assert answer["instance"]["state"] == "ONLINE"
    assert answer["instance"]["version"] == "16.0.1000"
    assert answer["items"] == []


def test_an_unreachable_instance_is_a_result_not_an_error(server) -> None:
    """The caller asked what state the server is in, and "unreachable" is the state. Raising would
    make every caller write the same try/except to learn the same thing."""
    server["instance"] = None

    answer = dbstatus.status({"target": "ACME-SQL01", "connection": CONNECTION})

    assert answer["ok"] is False
    assert answer["instance"]["state"] == "UNREACHABLE"
    assert "unreachable" in answer["instance"]["detail"]


def test_nothing_deeper_is_attempted_when_the_instance_is_down(server) -> None:
    server["instance"] = None

    answer = dbstatus.status({"target": "ACME-SQL01", "connection": CONNECTION, "depth": "database"})

    assert answer["items"] == []
    assert answer["ok"] is False
    assert [sql for sql, _db in server["queries"] if "sys.tables" in sql] == []


def test_a_database_still_restoring_is_not_usable(server) -> None:
    """The state this project keeps meeting: the restore command returned, the chain was never
    recovered, and the database is not there."""
    answer = dbstatus.status({"target": "ACME-SQL01", "connection": CONNECTION, "depth": "database"})

    by_name = {item["name"]: item for item in answer["items"]}
    assert by_name["STAGING"]["ok"] is False
    assert by_name["STAGING"]["state"] == "RESTORING"
    assert by_name["SALES"]["ok"] is True
    assert answer["ok"] is False
    assert answer["failed"] == 1


def test_a_real_query_is_run_and_not_just_the_state_column(server) -> None:
    dbstatus.status({"target": "ACME-SQL01", "connection": CONNECTION, "depth": "database", "databases": ["SALES"]})

    assert ("SELECT COUNT(*) AS n FROM sys.tables", "SALES") in server["queries"]


def test_a_database_that_reads_online_and_refuses_a_query_fails(server) -> None:
    """The reason the state column is not enough. ONLINE and unusable is a real state, and the
    only way to tell is to ask it something."""
    server["answers"] = False

    answer = dbstatus.status({"target": "ACME-SQL01", "connection": CONNECTION, "depth": "database",
                              "databases": ["SALES"]})

    assert answer["items"][0]["ok"] is False
    assert "cannot be opened" in answer["items"][0]["detail"]


def test_a_database_that_is_not_there_is_named_rather_than_skipped(server) -> None:
    """Silence here is how an empty check passes for a database a restore never created."""
    answer = dbstatus.status({"target": "ACME-SQL01", "connection": CONNECTION, "depth": "database",
                              "databases": ["NEVER_RESTORED"]})

    assert answer["items"][0]["state"] == "ABSENT"
    assert answer["items"][0]["ok"] is False
    assert answer["failed"] == 1


def test_asking_for_nothing_in_particular_checks_them_all(server) -> None:
    answer = dbstatus.status({"target": "ACME-SQL01", "connection": CONNECTION, "depth": "database"})

    assert {item["name"] for item in answer["items"]} == {"SALES", "ORDERS", "STAGING"}


def test_a_schema_that_the_login_cannot_see_is_reported(server) -> None:
    answer = dbstatus.status({"target": "ACME-SQL01", "connection": CONNECTION, "depth": "schema",
                              "database": "APPDB", "schemas": ["sales", "hidden"]})

    by_name = {item["name"]: item for item in answer["items"]}
    assert by_name["sales"]["ok"] is True
    assert by_name["hidden"]["ok"] is False
    assert by_name["hidden"]["state"] == "ABSENT"


def test_a_schema_depth_without_a_database_is_refused_on_sqlserver(server) -> None:
    """A schema lives inside a database. Without one, the answer would describe whatever the
    login's default happens to be — a different server's answer to a different question."""
    with pytest.raises(dbstatus.DbStatusError, match="database"):
        dbstatus.status({"target": "ACME-SQL01", "connection": CONNECTION, "depth": "schema"})


def test_an_unknown_depth_is_refused_by_name(server) -> None:
    with pytest.raises(dbstatus.DbStatusError, match="depth must be one of"):
        dbstatus.status({"target": "ACME-SQL01", "connection": CONNECTION, "depth": "table"})


def test_the_answer_has_the_same_shape_whichever_engine_replied(server, monkeypatch) -> None:
    """A caller should not need to know which engine it is talking to. Every engine answers with
    the same keys; only the values differ."""
    shape = set(dbstatus.status({"target": "ACME-SQL01", "connection": CONNECTION}))

    monkeypatch.setattr(db_catalog, "_resolve",
                        lambda parsed: {"db_type": "postgresql", "server_id": "ACME-PG"})
    monkeypatch.setattr(db_catalog, "_query",
                        lambda parsed, sql, *, database="": [{"version": "PostgreSQL 18",
                                                              "state": "ACCEPTING"}])
    postgres = dbstatus.status({"target": "ACME-PG", "connection": CONNECTION})

    assert set(postgres) == shape
    assert postgres["ok"] is True
    assert postgres["db_type"] == "postgresql"


def test_a_postgresql_cluster_still_in_recovery_is_not_usable(server, monkeypatch) -> None:
    """Its version of "restored but not usable": the server is up, accepts a connection, and
    refuses every write."""
    monkeypatch.setattr(db_catalog, "_resolve",
                        lambda parsed: {"db_type": "postgresql", "server_id": "ACME-PG"})
    monkeypatch.setattr(db_catalog, "_query",
                        lambda parsed, sql, *, database="": [{"version": "PostgreSQL 18",
                                                              "state": "IN RECOVERY"}])

    answer = dbstatus.status({"target": "ACME-PG", "connection": CONNECTION})

    assert answer["ok"] is False
    assert answer["instance"]["state"] == "IN RECOVERY"


def test_an_oracle_instance_open_with_the_database_only_mounted_is_not_usable(
        server, monkeypatch) -> None:
    """RMAN finishes, the instance is OPEN, and the database is MOUNTED. Reading the instance
    alone answers "up" about a database nobody can query — so both are read, and the database's
    open_mode is what decides."""
    monkeypatch.setattr(db_catalog, "_resolve",
                        lambda parsed: {"db_type": "oracle", "server_id": "ACME-ORA"})
    monkeypatch.setattr(db_catalog, "_query",
                        lambda parsed, sql, *, database="": [{"version": "19.0.0", "status": "OPEN",
                                                              "state": "MOUNTED"}])

    answer = dbstatus.status({"target": "ACME-ORA", "connection": CONNECTION})

    assert answer["ok"] is False
    assert answer["instance"]["state"] == "MOUNTED"
    assert answer["instance"]["instance_status"] == "OPEN"


def test_an_engine_this_command_cannot_answer_for_is_refused_by_name(server, monkeypatch) -> None:
    monkeypatch.setattr(db_catalog, "_resolve",
                        lambda parsed: {"db_type": "sybase", "server_id": "ACME-SYB"})

    with pytest.raises(dbstatus.DbStatusError, match="sybase"):
        dbstatus.status({"target": "ACME-SYB", "connection": CONNECTION})


# --------------------------------------------------------------------------- #
# MySQL (ORD 516, E1 - 2026-12-08). Until then this command refused it, though list-databases served it and
# MCP's read-instance said "every engine". The statements were proven on a MySQL 8.4.13 lab container on the lab host:
# the probe read ACCEPTING, READ ONLY under `SET GLOBAL read_only = 1` and ACCEPTING again after it; the
# per-schema statement counted 0 tables in an empty schema, 1 after one was created, 101 in `sys`.
# --------------------------------------------------------------------------- #
@pytest.fixture
def mysql(monkeypatch):
    state = {"instance": [{"version": "8.4.13", "state": "ACCEPTING"}], "queries": []}
    monkeypatch.setattr(db_catalog, "_resolve", lambda parsed: {"db_type": "mysql", "server_id": "ACME-MY"})

    def fake_query(parsed, sql, *, database=""):
        state["queries"].append((sql, database))
        return state["instance"] if "VERSION()" in sql else [{"N": 3}]

    monkeypatch.setattr(db_catalog, "_query", fake_query)
    # list-databases' own MySQL shape: every schema ONLINE, a schema having no state of its own there.
    monkeypatch.setattr(db_catalog, "list_databases", lambda request: {
        "databases": [{"name": "shop", "state": "ONLINE"}, {"name": "sys", "state": "ONLINE"}]})
    return state


def test_a_mysql_server_answers_with_its_version_and_whether_it_takes_writes(mysql) -> None:
    answer = dbstatus.status({"target": "ACME-MY", "connection": {**CONNECTION, "db_type": "mysql"}})

    assert answer["ok"] is True and answer["db_type"] == "mysql"
    assert answer["instance"] == {"ok": True, "state": "ACCEPTING", "version": "8.4.13"}
    assert "@@global.read_only" in mysql["queries"][0][0]


def test_a_read_only_mysql_still_answers_and_says_so(mysql) -> None:
    """A replica, or a server set aside, answers every query - as Oracle's READ ONLY does; the state says it."""
    mysql["instance"] = [{"version": "8.4.13", "state": "READ ONLY"}]

    answer = dbstatus.status({"target": "ACME-MY", "connection": {**CONNECTION, "db_type": "mysql"}})

    assert answer["ok"] is True and answer["instance"]["state"] == "READ ONLY"


def test_each_mysql_schema_is_proven_by_a_statement_run_inside_it(mysql) -> None:
    answer = dbstatus.status({"target": "ACME-MY", "connection": {**CONNECTION, "db_type": "mysql"},
                              "depth": "database", "database_names": ["shop", "gone"]})

    assert [(item["name"], item["ok"]) for item in answer["items"]] == [("shop", True), ("gone", False)]
    assert answer["items"][0]["detail"] == "answered; 3 tables visible"
    [(sql, database)] = [query for query in mysql["queries"] if query[1]]
    assert database == "shop" and "table_schema = database()" in sql


def test_a_request_that_is_not_an_object_is_refused() -> None:
    with pytest.raises(dbstatus.DbStatusError, match="JSON object"):
        dbstatus.status(["target"])


def test_an_oracle_instance_is_read_whatever_case_oracle_gives_its_column_names(server, monkeypatch) -> None:
    """Oracle upper-cases every unquoted alias: the probe's `version` / `status` / `state` come back
    VERSION / STATUS / STATE, and read as written every Oracle instance said UNKNOWN - found on
    2026-11-11 on an Oracle 23ai lab through MCP. The table count inside a database is the same."""
    monkeypatch.setattr(db_catalog, "_resolve", lambda parsed: {"db_type": "oracle", "server_id": "ACME-ORA"})
    monkeypatch.setattr(db_catalog, "_query", lambda parsed, sql, *, database="": (
        [{"N": 42}] if "all_tables" in sql else [{"VERSION": "23.0.0.0.0", "STATUS": "OPEN", "STATE": "READ WRITE"}]))

    answer = dbstatus.status({"target": "ACME-ORA", "connection": CONNECTION})

    assert answer["ok"] is True and answer["instance"]["state"] == "READ WRITE"
    assert answer["instance"]["version"] == "23.0.0.0.0" and answer["instance"]["instance_status"] == "OPEN"
    item = dbstatus._answers({}, "oracle", database="FREEPDB1", name="FREEPDB1", kind="database")
    assert item["detail"] == "answered; 42 tables visible"


def test_an_oracle_pdb_is_read_by_its_open_mode(server, monkeypatch) -> None:
    """Oracle names a PDB's state `open_mode`; read as `state`, every PDB said UNKNOWN (2026-11-11)."""
    monkeypatch.setattr(db_catalog, "_resolve", lambda parsed: {"db_type": "oracle", "server_id": "ACME-ORA"})
    monkeypatch.setattr(db_catalog, "_query", lambda parsed, sql, *, database="": (
        [{"N": 7}] if "all_tables" in sql else [{"VERSION": "23", "STATUS": "OPEN", "STATE": "READ WRITE"}]))
    monkeypatch.setattr(db_catalog, "list_databases", lambda request: {
        "databases": [{"name": "FREEPDB1", "kind": "PDB", "open_mode": "READ WRITE"}]})

    answer = dbstatus.status({"target": "ACME-ORA", "connection": CONNECTION, "depth": "database"})

    assert answer["ok"] is True and answer["items"][0]["detail"] == "answered; 7 tables visible"
