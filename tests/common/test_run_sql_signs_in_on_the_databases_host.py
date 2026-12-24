"""``run-sql`` on the database's own host, signed in as the operating system's user (``sql_access.method`` host).

A DBA signs in on the machine itself - Windows authentication on SQL Server, ``/ AS SYSDBA`` on Oracle,
peer on PostgreSQL, the auth socket on MySQL - and ``run-sql`` could not: it opened a driver from the
node, which always needs a database login with a password. The host route goes in over SSH or WinRM
(or into the container), runs the engine's own client there, and reads the rows back in ``run-sql``'s
shape. These hold it to four promises:

- the same answer and the same transaction as the direct path: rows per result set, the cap, the
  rollback unless ``commit``;
- no password is a word on a command line;
- the SQL never reaches the client as the client's own commands - psql's ``\\!``, sqlplus's ``HOST``,
  mysql's ``system`` run a shell on the host, from a request that asked for SQL;
- a node fills the route from its inventory: no database credential for an OS login, the host's own
  ``cmd_access`` for the way in.
"""

from __future__ import annotations

import base64
import json
from decimal import Decimal

import pytest
from conftest import whole

from dbabrain.common import sql_on_host as H
from dbabrain.common import sql_run
from dbabrain.lib.connection_spec import ConnectionSpec, ConnectionSpecError
from dbabrain.lib.data_sources.request_fill import fill_request

SECRET = "pa ss'w\"rd$1"


def resolved(engine: str, *, login: str = "os", **sql_access):
    return {"server_id": "LAB", "db_type": engine, "username": "dba" if login == "database" else "",
            "password": SECRET if login == "database" else "", "port": {"oracle": 1521, "postgresql": 5432,
            "mysql": 3306, "sqlserver": 1433}[engine], "service_name": "ORCLPDB", "database_name": "",
            "instance_name": "", "sql_access": {"method": "host", "login": login, **sql_access}}


SSH = {"method": "ssh", "host": "10.0.0.5", "username": "osadmin", "password": "os-secret"}
WINRM = {"method": "winrm", "host": "10.0.0.6", "username": "corp\\dba", "password": "os-secret"}


# --------------------------------------------------------------------------- #
# What runs on the host
# --------------------------------------------------------------------------- #
def test_oracle_signs_in_as_sysdba_on_the_host_and_opens_the_pdb_the_request_names():
    run = H.plan(sql="SELECT 1 FROM dual", resolved=resolved("oracle", run_as="oracle", oracle_sid="ORCL"),
                 access=SSH, database="ORCLPDB")
    assert run.via == "ssh"
    assert run.command.startswith("sudo -n -i -u oracle env NLS_LANG=AMERICAN_AMERICA.AL32UTF8 ORACLE_SID=ORCL sqlplus")
    assert "CONNECT / AS SYSDBA\n" in run.stdin
    assert "ALTER SESSION SET CONTAINER = ORCLPDB;" in run.stdin
    assert run.stdin.rstrip().endswith("EXIT ROLLBACK")


def test_an_oracle_role_other_than_sysdba_is_the_one_asked_for():
    run = H.plan(sql="SELECT 1 FROM dual", resolved=resolved("oracle", role="sysbackup", container="ora"),
                 access=None)
    assert "CONNECT / AS SYSBACKUP" in run.stdin
    with pytest.raises(H.HostSqlError, match="role"):
        H.plan(sql="SELECT 1 FROM dual", resolved=resolved("oracle", role="root", container="ora"), access=None)


def test_an_oracle_database_login_goes_to_the_hosts_own_listener_and_commits_only_when_asked():
    login = {**resolved("oracle", login="database"), "password": "pa ss'w$rd1"}
    run = H.plan(sql="UPDATE t SET x = 1", resolved=login, access=SSH, commit=True)
    assert "CONNECT dba/\"pa ss'w$rd1\"@//127.0.0.1:1521/ORCLPDB\n" in run.stdin
    assert "pa ss'w$rd1" not in run.command
    assert run.stdin.rstrip().endswith("EXIT COMMIT")


def test_an_oracle_password_sqlplus_cannot_take_is_refused_before_anything_runs():
    with pytest.raises(H.HostSqlError, match="double quote"):
        H.plan(sql="SELECT 1 FROM dual", resolved=resolved("oracle", login="database"), access=SSH)


def b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def test_sql_server_runs_the_restores_own_reading_with_its_batches_in_one_transaction():
    run = H.plan(sql="SELECT 1\nGO\nSELECT 2", resolved=resolved("sqlserver"), access=WINRM, database="SALES")
    assert run.via == "winrm"
    assert "$sb['Integrated Security'] = $true" in run.command
    assert "$sb['Data Source'] = 'localhost,1433'" in run.command
    assert f"@('{b64('SELECT 1')}', '{b64('SELECT 2')}')" in run.command
    assert f"FromBase64String('{b64('SALES')}')" in run.command
    assert "if ('rollback' -eq 'commit')" in run.command


def test_sql_server_commits_only_when_asked_and_autocommit_holds_no_transaction():
    assert "if ('commit' -eq 'commit')" in H.plan(sql="SELECT 1", resolved=resolved("sqlserver"), access=WINRM,
                                                    commit=True).command
    assert "if ('none' -ne 'none')" in H.plan(sql="SELECT 1", resolved=resolved("sqlserver"), access=WINRM,
                                                autocommit=True).command


def test_sql_server_through_its_host_is_windows_authentication_only():
    with pytest.raises(H.HostSqlError, match="WinRM"):
        H.plan(sql="SELECT 1", resolved=resolved("sqlserver"), access=SSH)
    with pytest.raises(H.HostSqlError, match="direct path"):
        H.plan(sql="SELECT 1", resolved=resolved("sqlserver", login="database"), access=WINRM)


def test_postgresql_sends_each_statement_in_its_own_c_so_psql_reads_no_meta_command():
    run = H.plan(sql="SELECT 1; SELECT 2", resolved=resolved("postgresql", container="pg", run_as="postgres"),
                 access={"method": "local"})
    assert run.command[:8] == ["docker", "exec", "-i", "-u", "postgres", "-e", "PGOPTIONS=-csearch_path=pg_catalog", "pg"]
    assert run.command[-12:] == ["-c", "BEGIN", "-c", "\\echo DBABRAIN_SET", "-c", "SELECT 1",
                                 "-c", "\\echo DBABRAIN_SET", "-c", "SELECT 2", "-c", "ROLLBACK"]
    assert "-f" not in run.command and run.stdin is None


def test_a_password_travels_on_stdin_or_by_name_never_as_a_word():
    pg = H.plan(sql="SELECT 1", resolved=resolved("postgresql", login="database"), access=SSH)
    assert pg.command.startswith("IFS= read -r PGPASSWORD; export PGPASSWORD; ")
    assert SECRET not in pg.command and pg.stdin.startswith(SECRET + "\n")
    my = H.plan(sql="SELECT 1", resolved=resolved("mysql", login="database", container="my"),
                access={"method": "local"})
    assert my.command[:5] == ["docker", "exec", "-i", "-e", "MYSQL_PWD"]
    assert SECRET not in json.dumps(my.command) and my.env == {"MYSQL_PWD": SECRET}


def test_run_as_with_a_database_password_is_refused_because_sudo_drops_it():
    with pytest.raises(H.HostSqlError, match="sudo"):
        H.plan(sql="SELECT 1", resolved=resolved("postgresql", login="database", run_as="postgres"), access=SSH)


def test_a_windows_host_takes_no_container_and_no_run_as():
    with pytest.raises(H.HostSqlError, match="Windows"):
        H.plan(sql="SELECT 1", resolved=resolved("oracle", container="ora"), access=WINRM)


def test_without_a_host_login_or_a_container_there_is_no_way_in():
    with pytest.raises(H.HostSqlError, match="access"):
        H.plan(sql="SELECT 1", resolved=resolved("oracle"), access=None)


# --------------------------------------------------------------------------- #
# The client's own commands
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("sql", ["HOST id", "!id", "@/tmp/x.sql", "SPOOL /tmp/x", "-- note\nHOST id",
                                 "SELECT 1 FROM dual\n#HOST id", "SELECT 1 FROM dual\n/\nHOST id",
                                 "SELECT 1 FROM dual\n.\nHOST id"])
def test_sqlplus_never_gets_a_command_of_its_own(sql):
    with pytest.raises(H.HostSqlError, match="sqlplus"):
        H.plan(sql=sql, resolved=resolved("oracle", container="ora"), access=None)


def test_sql_and_plsql_reach_sqlplus_and_a_closing_slash_is_taken_as_the_end():
    run = H.plan(sql="-- a note\nBEGIN\n  NULL;\nEND;\n/", resolved=resolved("oracle", container="ora"), access=None)
    assert "PROMPT DBABRAIN_SET\n-- a note\nBEGIN\n  NULL;\nEND;\n/\n" in run.stdin


@pytest.mark.parametrize("sql", ["SELECT 1; \\! id", "system id", "SELECT 1;\nsource /tmp/x.sql", "\\. /tmp/x"])
def test_the_mysql_client_never_gets_a_command_of_its_own(sql):
    with pytest.raises(H.HostSqlError, match="mysql"):
        H.plan(sql=sql, resolved=resolved("mysql", container="my"), access=None)


def test_a_backslash_inside_a_mysql_string_is_the_strings():
    H.plan(sql="SELECT 'a\\\\b', \"c\\\"d\"", resolved=resolved("mysql", container="my"), access=None)


def test_client_path_must_name_the_engines_own_client():
    resolved_ok = resolved("oracle", container="ora", client_path="/u01/app/oracle/bin/sqlplus")
    assert H.plan(sql="SELECT 1 FROM dual", resolved=resolved_ok, access=None).command[-4] == "/u01/app/oracle/bin/sqlplus"
    with pytest.raises(H.HostSqlError, match="client_path"):
        H.plan(sql="SELECT 1 FROM dual", resolved=resolved("oracle", container="ora", client_path="/bin/sh"),
               access=None)


# --------------------------------------------------------------------------- #
# Reading the rows back
# --------------------------------------------------------------------------- #
ORACLE_OUT = ('DBABRAIN_SET\n"N","S","Z"\n1,"a""b,c",\n2,"line1\nline2",""\n'
              'DBABRAIN_SET\nDBABRAIN_SET\n"ONLY_NULL"\n\n"x"\n')


def test_sqlplus_csv_reads_null_text_quotes_and_line_breaks():
    sets = H.read_answer("oracle", {"exit_code": 0, "stdout": ORACLE_OUT, "stderr": ""}, max_rows=10)["result_sets"]
    assert sets[0]["columns"] == ["N", "S", "Z"]
    assert sets[0]["rows"] == [["1", 'a"b,c', None], ["2", "line1\nline2", ""]]
    # The block printed nothing and gives no set; a one-column NULL is the blank line.
    assert sets[1]["rows"] == [[None], ["x"]]


def test_a_repeated_sqlplus_heading_is_not_a_row():
    out = 'DBABRAIN_SET\n"K"\n1\n"K"\n2\n'
    assert H.read_answer("oracle", {"exit_code": 0, "stdout": out, "stderr": ""}, max_rows=10)[
        "result_sets"][0]["rows"] == [["1"], ["2"]]


def test_psql_csv_tells_null_from_an_empty_string():
    out = f"DBABRAIN_SET\nn,z,e\n1,{H.NULL_MARK},\nDBABRAIN_SET\nDBABRAIN_SET\nx\n"
    sets = H.read_answer("postgresql", {"exit_code": 0, "stdout": out, "stderr": ""}, max_rows=10)["result_sets"]
    assert sets == [{"columns": ["n", "z", "e"], "rows": [["1", None, ""]], "truncated": False, "row_count": 1},
                    {"columns": ["x"], "rows": [], "truncated": False, "row_count": 0}]


def test_mysql_xml_tells_null_from_the_text_null():
    doc = ('<?xml version="1.0"?>\n<resultset statement="SELECT" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\n'
           '  <row>\n\t<field name="z" xsi:nil="true" />\n\t<field name="t">NULL</field>\n\t<field name="v">chữ</field>\n'
           '  </row>\n</resultset>\n')
    sets = H.read_answer("mysql", {"exit_code": 0, "stdout": doc + doc, "stderr": ""}, max_rows=10)["result_sets"]
    assert len(sets) == 2 and sets[0]["columns"] == ["z", "t", "v"] and sets[0]["rows"] == [[None, "NULL", "chữ"]]


def test_sql_server_answers_typed_with_who_signed_in_and_what_was_cut():
    who, word = b64("CORP\\dba"), b64("ch\u1eef")
    out = "\r\n".join(["WHO\t" + who, "SET\t" + ",".join(b64(name) for name in "ndv"),
                        "ROW\ti1,n1.50,s" + word, "CUT", "AFFECTED\t-1", "SET\t" + b64("k"), "ROW\t~",
                        "AFFECTED\t3", "ENDED\trollback", "DONE"])
    answer = H.read_answer("sqlserver", {"exit_code": 0, "stdout": out, "stderr": ""}, max_rows=10)
    first, second = answer["result_sets"]
    assert first["columns"] == ["n", "d", "v"] and first["rows"] == [[1, Decimal("1.50"), "ch\u1eef"]]
    assert first["truncated"] is True and second["rows"] == [[None]]
    assert (answer["affected_rows"], answer["login_name"], answer["committed"]) == (3, "CORP\\dba", False)


def test_the_clients_own_error_is_the_answer():
    with pytest.raises(H.HostSqlError, match="ORA-00942"):
        H.read_answer("oracle", {"exit_code": 1, "stdout": "ERROR at line 1:\nORA-00942: table or view does not exist",
                                 "stderr": ""}, max_rows=10)
    failed = "ERR\t" + b64("Msg 18456, Level 14, State 1: Login failed for user 'CORP\\x'.")
    with pytest.raises(H.HostSqlError, match="Msg 18456"):
        H.read_answer("sqlserver", {"exit_code": 0, "stdout": failed, "stderr": ""}, max_rows=10)
    with pytest.raises(H.HostSqlError, match="did not finish"):
        H.read_answer("sqlserver", {"exit_code": 0, "stdout": f"WHO\t{b64('x')}", "stderr": ""}, max_rows=10)


def test_rows_past_max_rows_are_cut_and_said():
    out = "DBABRAIN_SET\nk\n" + "".join(f"{n}\n" for n in range(7))
    item = H.read_answer("postgresql", {"exit_code": 0, "stdout": out, "stderr": ""}, max_rows=5)["result_sets"][0]
    assert (item["row_count"], item["truncated"]) == (5, True)


# --------------------------------------------------------------------------- #
# Through run-sql
# --------------------------------------------------------------------------- #
def request(**extra):
    return {"connection": {"db_type": "oracle", "host": "10.0.0.5", "port": 1521, "server_id": "LAB"},
            "sql_access": {"method": "host", "login": "os"}, "access": SSH, "sql_text": "SELECT 1 FROM dual",
            **extra}


def test_run_sql_needs_no_database_login_when_the_os_signs_in(monkeypatch):
    seen = {}

    def execute(run, *, timeout_seconds):
        seen["run"] = run
        return {"exit_code": 0, "stdout": 'DBABRAIN_SET\n"X"\n1\n', "stderr": "", "timed_out": False}

    monkeypatch.setattr(H, "execute", execute)
    answer = sql_run.run_sql(request())
    assert (answer["columns"], answer["rows"]) == (["X"], [["1"]])
    assert (answer["transport"], answer["via"], answer["login"], answer["client"]) == ("host", "ssh", "os", "sqlplus")
    assert (answer["credential_name"], answer["committed"], answer["tool"]["tool"]) == ("os", False, "host")
    assert seen["run"].access == SSH


def test_without_the_host_route_a_connection_still_needs_its_login():
    with pytest.raises(sql_run.SqlRunError, match="username"):
        sql_run.run_sql({**request(), "sql_access": {}})
    with pytest.raises(ConnectionSpecError):
        ConnectionSpec.from_json({"db_type": "oracle", "host": "10.0.0.5"})


def test_bound_values_are_refused_on_the_host_rather_than_dropped():
    with pytest.raises(sql_run.SqlRunError, match="binds no parameters"):
        sql_run.run_sql(request(named_params={"x": 1}, sql_text="SELECT :x FROM dual"))


def test_capture_all_keeps_every_set_up_to_max_result_sets(monkeypatch):
    out = "".join(f'DBABRAIN_SET\n"K"\n{n}\n' for n in range(3))
    monkeypatch.setattr(H, "execute", lambda run, **_: {"exit_code": 0, "stdout": out, "stderr": "", "timed_out": False})
    answer = sql_run.run_sql(request(capture="all", max_result_sets=2))
    assert len(answer["result_sets"]) == 2 and answer["result_sets_truncated"] is True
    assert len(sql_run.run_sql(request())["result_sets"]) == 1


# --------------------------------------------------------------------------- #
# A node fills the route
# --------------------------------------------------------------------------- #
@pytest.fixture()
def data_dir(tmp_path):
    """An Oracle reachable over SSH with no database login stored, and one with a login."""
    (tmp_path / "db_instances.json").write_text(json.dumps({"db_instances": [
        whole("db_instance", {
            "server_id": "LAB-ORA-OS", "ip": "10.0.0.5", "port": 1521, "db_type": "oracle", "platform": "linux",
            "service_name": "ORCLPDB", "database_name": "ORCLPDB", "active": True,
            "sql_access": {"method": "host", "login": "os", "run_as": "oracle"},
            "cmd_access": {"method": "ssh", "auth_type": "password", "credential_name": "lab_os"}}),
        whole("db_instance", {
            "server_id": "LAB-ORA-DIRECT", "ip": "10.0.0.6", "port": 1521, "db_type": "oracle", "platform": "linux",
            "service_name": "ORCLPDB", "database_name": "ORCLPDB", "default_credential_name": "ora_dba", "active": True,
            "cmd_access": {"method": "ssh", "auth_type": "password", "credential_name": "lab_os2"}}),
    ]}), encoding="utf-8")
    (tmp_path / "users.json").write_text(json.dumps({
        "database_credentials": [{"server_id": "LAB-ORA-DIRECT", "db_type": "oracle", "credentials": [
            {"credential_name": "ora_dba", "username": "dba", "password_ref": "DBA_REF", "role": "DBA"}]}],
        "remote_credentials": [
            {"server_id": "LAB-ORA-OS", "host": "10.0.0.5", "credentials": [
                {"credential_name": "lab_os", "username": "osadmin", "password_ref": "OS_REF"}]},
            {"server_id": "LAB-ORA-DIRECT", "host": "10.0.0.6", "credentials": [
                {"credential_name": "lab_os2", "username": "osadmin", "password_ref": "OS_REF"}]}],
    }), encoding="utf-8")
    return tmp_path


SECRETS = {"DBA_REF": "dba-secret", "OS_REF": "os-secret"}


def test_an_inventory_os_login_fills_no_credential_and_the_hosts_way_in(data_dir):
    filled = fill_request("run-sql", {"target": "LAB-ORA-OS", "sql_text": "SELECT 1 FROM dual"},
                          data_dir=data_dir, secrets=SECRETS)
    assert "username" not in filled["connection"] and "password" not in filled["connection"]
    assert filled["connection"]["sql_access"]["method"] == "host"
    assert (filled["access"]["method"], filled["access"]["password"]) == ("ssh", "os-secret")


def test_a_request_may_take_the_host_route_over_the_inventorys_direct(data_dir):
    filled = fill_request("run-sql", {"target": "LAB-ORA-DIRECT", "sql_access": {"method": "host", "login": "os"}},
                          data_dir=data_dir, secrets=SECRETS)
    assert "password" not in filled["connection"] and filled["access"]["host"] == "10.0.0.6"
    with_login = fill_request("run-sql", {"target": "LAB-ORA-DIRECT", "sql_access": {"method": "host"}},
                              data_dir=data_dir, secrets=SECRETS)
    assert with_login["connection"]["password"] == "dba-secret" and with_login["access"]["host"] == "10.0.0.6"


def test_the_direct_route_is_filled_as_before(data_dir):
    filled = fill_request("run-sql", {"target": "LAB-ORA-DIRECT"}, data_dir=data_dir, secrets=SECRETS)
    assert filled["connection"]["password"] == "dba-secret" and "access" not in filled


def test_a_request_choosing_the_host_keeps_the_inventorys_facts_of_that_host(data_dir):
    """G-19: run-sql-adhoc's login os states the route for one run; the inventory's run_as (a container, a client, a
    SID) is not lost under it, and what the request states itself wins."""
    kept = fill_request("run-sql", {"target": "LAB-ORA-OS", "sql_access": {"method": "host", "login": "os"}},
                        data_dir=data_dir, secrets=SECRETS)
    assert kept["sql_access"] == {"method": "host", "login": "os", "run_as": "oracle"}
    stated = fill_request("run-sql", {"target": "LAB-ORA-OS",
                                      "sql_access": {"method": "host", "login": "os", "run_as": "grid"}},
                          data_dir=data_dir, secrets=SECRETS)
    assert stated["sql_access"]["run_as"] == "grid"
