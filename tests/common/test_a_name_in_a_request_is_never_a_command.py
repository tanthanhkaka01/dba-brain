"""What a request calls a name stays a name: it is never a line of a script, a connection or a path of its own.

The review of 2026-12-22 (ORD 572, round 3b) read the commands nobody had read, and found the same slip in each: a value
the request calls a *name* - a database, a prefix, an installer - was written as it came into a script, a connection
string or a path. Where the next reader took a line break, an ``=`` or a ``..`` as its own syntax, the name became a
command: sqlplus's ``HOST`` on the database's machine from a read-only tool (R-02), the stored password sent to another
server (R-04), T-SQL the next restore ran with the node's own login (R-01, R-07).

- happens: every ordinary name goes on working, an unusual one - a quote, a space, an ``=`` - too where the engine takes it;
- must not happen: a line break, another server's folder, a share, a second connection setting;
- fails: refused before anything is connected to or written, and the message names the field.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dbabrain.common import db_inspect, sql_run, sqlserver_instance, sqlserver_patch
from dbabrain.common import instance_principals as P
from dbabrain.common import sql_on_host as H
from dbabrain.common.sql_run import SqlRunError, SqlRunRequest
from dbabrain.lib import instance_bundle as B
from dbabrain.lib.errors import RequestError

SSH = {"method": "ssh", "host": "192.0.2.5", "username": "osadmin", "password": "os-secret"}


def on_host(engine: str, **stated) -> dict:
    return {"server_id": "LAB", "db_type": engine, "username": "", "password": "", "port": 1, "service_name": "", "database_name": "",
            "sql_access": {"method": "host", "login": "os"}, **stated}


# --------------------------------------------------------------------------- #
# A database's name (R-02, R-04)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("name", ["CDB$ROOT; \nHOST id", "X\nHOST id", "X\rHOST id", "A;B", "A B", "1PDB", 'X"', "X\u2028HOST id"])
def test_sqlplus_is_given_a_containers_name_or_nothing(name):
    with pytest.raises(H.HostSqlError, match="database_name"):
        H.plan(sql="SELECT 1 FROM dual", resolved=on_host("oracle"), access=SSH, database=name)


@pytest.mark.parametrize("name", ["ORCLPDB", "CDB$ROOT", "pdb_1", "HR#PDB"])
def test_a_containers_own_name_is_opened(name):
    run = H.plan(sql="SELECT 1 FROM dual", resolved=on_host("oracle"), access=SSH, database=name)
    assert f"\nALTER SESSION SET CONTAINER = {name};\n" in run.stdin


@pytest.mark.parametrize("name, stated", [
    ("shop", "dbname='shop'"), ("my shop", "dbname='my shop'"), ("a=b", "dbname='a=b'"), ("it's", r"dbname='it\'s'"),
    ("back\\slash", r"dbname='back\\slash'"), ("host=evil.example dbname=x", "dbname='host=evil.example dbname=x'"),
    ("postgresql://evil.example/x", "dbname='postgresql://evil.example/x'"),
    ("x' host='evil.example", r"dbname='x\' host=\'evil.example'")])
def test_psql_is_given_a_database_and_no_other_setting(name, stated):
    words, _env = H._client("postgresql", on_host("postgresql"), H.settings({"login": "os"}, on_host("postgresql")), database=name)
    assert words[words.index("-d") + 1] == stated


@pytest.mark.parametrize("name", ["a\nb", "a\r\nb", "a\x00b", "a\x7fb", "a\u2028b", "a\x0bb"])
def test_no_engine_takes_a_database_name_of_two_lines(name):
    with pytest.raises(SqlRunError, match="database_name"):
        sql_run._database_name(name)


def test_the_request_is_read_so_before_anything_connects():
    connection = {"db_type": "sqlserver", "host": "192.0.2.1", "username": "u", "password": "p"}
    with pytest.raises(SqlRunError, match="database_name"):
        SqlRunRequest.from_json({"connection": connection, "sql_text": "SELECT 1", "database_name": "a\nGO"})
    held = SqlRunRequest.from_json({"connection": connection, "sql_text": "SELECT 1", "database_name": " Tên cơ sở; dữ liệu "})
    assert held.database == "Tên cơ sở; dữ liệu", "a name SQL Server takes is not this check's to refuse"


# --------------------------------------------------------------------------- #
# What a client reads as its own (R-05)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("sql", ["TABLE t\nHOST id", "VALUES (1)\nHOST id", "VALUES(1)"])
def test_a_word_sqlplus_does_not_know_is_refused_since_it_reads_the_next_line_as_its_own(sql):
    with pytest.raises(H.HostSqlError, match="sqlplus"):
        H.check_client_text("oracle", sql)


@pytest.mark.parametrize("sql", [r"SELECT 'a\'" + "\n\\! id\n-- '", r"SELECT 'a\' \! id -- '", "SELECT 'a\\'\nsystem id\n-- '"])
def test_mysql_text_is_read_with_the_backslash_both_ways(sql):
    with pytest.raises(H.HostSqlError, match="mysql client"):
        H.check_client_text("mysql", sql)


@pytest.mark.parametrize("sql", [r"\! id", r"\! printenv PGPASSWORD | rev", " \n\\copy t TO PROGRAM 'id'", r"\i /etc/passwd"])
def test_a_statement_psql_would_take_for_its_own_command_is_refused(sql):
    """A -c that opens with a backslash is psql's: a shell on the server's host for whoever may run SQL there, with the
    stored password in its environment (W-01 of the review of 2026-12-25)."""
    with pytest.raises(H.HostSqlError, match="psql would read"):
        H.check_client_text("postgresql", sql)


@pytest.mark.parametrize("sql", [r"SELECT E'a\nb'", r"SELECT '\! id'", "SELECT 1\n\\! id", "SELECT 'x' -- \\! id"])
def test_a_backslash_further_in_is_the_servers_to_read(sql):
    H.check_client_text("postgresql", sql)


@pytest.mark.parametrize("sql", [r"SELECT 1--\! id > /tmp/x", r"/*! \! id > /tmp/x */ SELECT 1", r"/*+ \! id */ SELECT 1", "SELECT 1 # '\n\\! id '",
                                 "SELECT '--', 'a\\nb'"])
def test_a_backslash_beside_what_may_open_a_comment_is_refused_to_the_mysql_client(sql):
    """The check and the client do not agree on where a comment begins, and what the one blanked the other ran."""
    with pytest.raises(H.HostSqlError, match="not both"):
        H.check_client_text("mysql", sql)


@pytest.mark.parametrize("sql", ["/*!\nsystem id\n*/ SELECT 1", "SELECT 1 --x\nsystem id"])
def test_a_client_word_in_what_the_client_takes_for_no_comment_is_refused(sql):
    with pytest.raises(H.HostSqlError, match="mysql client"):
        H.check_client_text("mysql", sql)


def test_the_mysql_client_is_started_with_its_own_commands_off():
    words, _env = H._client("mysql", {"port": 3306, "username": "u"}, {"login": "database", "client_path": "", "oracle_sid": ""}, database="d")

    assert "--binary-mode" in words


@pytest.mark.parametrize("sql", [r"SELECT 'C:\\data\\x'", "SELECT 'it''s'", r"SELECT 'a\nb', `c`", "SELECT 1 -- system"])
def test_an_ordinary_mysql_statement_still_runs(sql):
    H.check_client_text("mysql", sql)


# --------------------------------------------------------------------------- #
# A metadata bundle (R-01, R-07)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("prefix", ["x\nDROP LOGIN sa", "..\\..\\data", "../OTHER", "C:\\x", "/etc", "..", ".", "a b", "x" * 65])
def test_a_secret_prefix_is_a_name(prefix):
    with pytest.raises(RequestError, match="secret_prefix"):
        B.secret_prefix({"secret_prefix": prefix}, {"server_id": "SQL-A"}, "MSSQL")


def test_a_bundle_goes_to_its_own_servers_folder_whatever_its_prefix():
    resolved = {"server_id": "SQL-A"}
    prefix = B.secret_prefix({"secret_prefix": "SQL-B"}, resolved, "MSSQL")
    assert prefix == "SQL-B"
    assert B.bundle_folder({}, resolved, prefix, root=Path("/node")) == Path("/node/runtime/instance_bundles/SQL-A")
    assert B.bundle_folder({"output_dir": "D:/out"}, resolved, prefix, root=Path("/node")) == Path("D:/out")
    assert B.bundle_folder({}, {}, "MSSQL", root=Path("/node")).name == "MSSQL", "a connection with no server_id"


@pytest.mark.parametrize("told", ["a\nDROP LOGIN sa", "a\r\nGO\r\nDROP", "a\u2028DROP", "a\x0bDROP", "a\x85DROP"])
def test_everything_before_the_first_statement_of_an_artifact_is_a_comment(told):
    info = {"build": told, "edition": told, "collation": told}
    head = sqlserver_instance._render("logins", info, source=told, body=["SELECT 1"]).split("SELECT 1")[0]
    assert all(line.startswith("--") for line in head.splitlines() if line.strip()), head
    text = P.render("roles", "postgresql", told, [])
    assert all(line.startswith("--") for line in text.splitlines() if line.strip()), text


def test_a_name_on_the_source_server_stays_in_its_comment(monkeypatch):
    row = {"name": "ep\nDROP LOGIN sa", "type_desc": "T", "protocol_desc": "TCP", "port": 5022, "state_desc": "STARTED"}
    monkeypatch.setattr(sqlserver_instance.sql_run, "query_rows", lambda *_a, **_k: [row])
    text = sqlserver_instance._export_endpoints(None, {}, {}, "SQL-A")
    first = (text[0] if isinstance(text, tuple) else text).splitlines()
    assert any(line.startswith("-- endpoint ep DROP LOGIN sa:") for line in first), first[:6]
    assert not any(line.startswith("DROP LOGIN sa:") for line in first)


# --------------------------------------------------------------------------- #
# An installer and a registry key (R-08); a plan's statement (R-11)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("path", [r"\\evil.example\s\setup.exe", "//evil.example/s/setup.exe", r"D:\cu\..\x\setup.exe", r"D:\cu\setup.msi",
                                  "setup.exe", "D:\\cu\\a\n.exe", r"C:\Users\a\.ssh\id_rsa"])
def test_an_installer_is_an_exe_on_the_hosts_own_drive(path):
    with pytest.raises(sqlserver_patch.SqlServerPatchError, match="installer"):
        sqlserver_patch.local_installer(path)


def test_an_installer_where_it_belongs_and_none_at_all_are_taken():
    assert sqlserver_patch.local_installer(r" D:\cu\SQLServer2022-KB1-x64.exe ") == r"D:\cu\SQLServer2022-KB1-x64.exe"
    assert sqlserver_patch.local_installer(None) == "" == sqlserver_patch.stated_registry_key(None)


@pytest.mark.parametrize("key", [r"..\..\Policies", r"MSSQL16.X\..\Y", "MSSQL16", "x"])
def test_a_registry_key_is_one_instances_own(key):
    with pytest.raises(sqlserver_patch.SqlServerPatchError, match="registry_key"):
        sqlserver_patch.stated_registry_key(key)
    assert sqlserver_patch.stated_registry_key("MSSQL16.MSSQLSERVER") == "MSSQL16.MSSQLSERVER"


@pytest.mark.parametrize("cut", ["\n", "\r\n", "\u2028", "\u2029", "\x85", "\x0b", "\x0c"])
def test_a_plans_statement_is_cut_nowhere_run_sql_would_cut_it(cut):
    with pytest.raises(db_inspect.DbInspectError):
        db_inspect._statement({"sql_text": f"SELECT 1{cut}GO{cut}DROP TABLE t"}, "sqlserver")
    assert db_inspect._statement({"sql_text": "SELECT 1\nFROM t;"}, "sqlserver") == "SELECT 1\nFROM t"
