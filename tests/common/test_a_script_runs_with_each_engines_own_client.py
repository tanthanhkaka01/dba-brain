"""``run-sqlcmd`` (MCP ``run-sql-script``) on PostgreSQL, MySQL and Oracle (ORD 516, E9).

A whole script - a migration, a vendor's patch, a DBA's runbook step - is run by the engine's own
client where the database is, because that is the client it was written for: ``psql`` reads its
meta-commands, ``sqlplus`` its ``/`` after a PL/SQL block. Until E9 only SQL Server's ``sqlcmd`` was
served, and a PostgreSQL script went through ``run-cmd`` with its password typed into the command.

What the the lab host labs showed, 2026-12-08, and these tests hold:

* **Each client stops at the script's first error with a non-zero exit**, as ``sqlcmd -b`` does -
  psql only under ``ON_ERROR_STOP`` (exit 3), mysql by itself (1), sqlplus only under ``WHENEVER
  SQLERROR`` (1). Without it psql runs the rest of a broken migration and answers 0.
* **A password is never a word on a command line** - not the client's, not ``docker exec``'s.
  sqlplus reads no password variable, so its ``CONNECT`` travels in the script on stdin.
* **A wrong password at ``CONNECT`` ends sqlplus before the script runs** (ORA-01017, exit 1).
"""

from __future__ import annotations

import json

import pytest

from dbabrain.common import cli_sqlcmd, sqlcmd_run as S
from dbabrain.common.sqlcmd_run import SqlcmdRunError

PG = {"db_type": "postgresql", "sql": "CREATE TABLE t (id int);\nINSERT INTO t VALUES (1);",
      "instance": "10.0.0.5:5432", "database_name": "app", "username": "app", "password": "s3cret-pw"}
MY = {**PG, "db_type": "mysql", "instance": "10.0.0.6:3306"}
ORA = {"db_type": "oracle", "sql": "BEGIN NULL; END;\n/", "instance": "10.0.0.7:1521/FREEPDB1",
       "username": "system", "password": "s3cret-pw"}


@pytest.fixture
def ran(monkeypatch):
    """What reached the executor: the access, the command, and the stdin and environment it had."""
    seen: dict = {}

    def fake_run(access, command, **kwargs):
        seen.update(access=access, command=command, **kwargs)
        return S._answer(kwargs["via"], kwargs["started"], exit_code=0, stdout="ok\n", stderr="")
    monkeypatch.setattr(S, "_run", fake_run)
    return seen


def test_a_request_naming_no_engine_is_sql_server_as_every_request_before_it_was():
    assert S.engine_of({}) == "sqlserver"
    assert S.engine_of({"db_type": "Postgres"}) == "postgresql" and S.engine_of({"db_type": "mariadb"}) == "mysql"
    with pytest.raises(SqlcmdRunError, match="db_type must be one of"):
        S.engine_of({"db_type": "db2"})


def test_sql_server_still_needs_its_instance_and_another_engine_may_take_the_local_socket(ran):
    with pytest.raises(SqlcmdRunError, match="instance is required"):
        S.run_sqlcmd({"sql": "SELECT 1"})
    S.run_sqlcmd({**PG, "instance": "", "username": "postgres", "password": ""})
    assert ran["command"] == ["psql", "-X", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", "app", "-f", "-"]


def test_psql_stops_at_the_first_error_and_reads_no_psqlrc():
    assert S.client_words(PG) == ["psql", "-X", "-v", "ON_ERROR_STOP=1", "-h", "10.0.0.5", "-p", "5432",
                                  "-U", "app", "-d", "app", "-f", "-"]
    assert S.client_words({**PG, "database_name": ""})[-3:] == ["postgres", "-f", "-"]


def test_mysql_runs_in_batch_and_over_tcp_once_a_port_is_named():
    assert S.client_words(MY) == ["mysql", "--batch", "-h", "10.0.0.6", "-P", "3306", "--protocol=TCP",
                                  "-u", "app", "--database=app"]
    assert "--protocol=TCP" not in S.client_words({**MY, "instance": "localhost"})


def test_sqlplus_reads_its_settings_connect_and_script_on_stdin():
    assert S.client_words(ORA) == ["sqlplus", "-S", "-L", "/nolog"]
    assert S.client_input(ORA) == ('WHENEVER OSERROR EXIT FAILURE\nWHENEVER SQLERROR EXIT FAILURE\n'
                                   'CONNECT system/"s3cret-pw"@10.0.0.7:1521/FREEPDB1\nBEGIN NULL; END;\n/\nEXIT\n')


def test_an_oracle_request_with_no_login_is_the_hosts_own_sysdba_and_a_role_is_named():
    assert "CONNECT / AS SYSDBA\n" in S.client_input({"db_type": "oracle", "sql": "x"})
    assert "CONNECT / AS SYSBACKUP\n" in S.client_input({"db_type": "oracle", "sql": "x", "role": "sysbackup"})
    assert S.client_input({**ORA, "role": "SYSDBA"}).splitlines()[2].endswith("@10.0.0.7:1521/FREEPDB1 AS SYSDBA")


@pytest.mark.parametrize("change, message", [
    ({"password": ""}, "needs both username and password"),
    ({"password": 'a"b'}, "double quote or a line break"),
    ({"role": "DBA"}, "role must be SYSDBA"),
])
def test_an_oracle_login_sqlplus_cannot_take_is_refused_before_anything_runs(change, message):
    with pytest.raises(SqlcmdRunError, match=message):
        S.client_input({**ORA, **change})


def test_in_a_container_the_client_is_the_containers_own_reading_stdin_and_the_password_by_name():
    words = S.client_words({**PG, "container": "pg16"})
    assert words[:6] == ["docker", "exec", "-i", "-e", "PGPASSWORD", "pg16"] and words[6] == "psql"
    assert S.client_words({**ORA, "container": "ora23"})[:5] == ["docker", "exec", "-i", "ora23", "sqlplus"]


@pytest.mark.parametrize("request_", [PG, MY, ORA, {**PG, "container": "pg16"}, {**MY, "container": "my84"}])
def test_a_password_is_never_a_word_on_a_command_line(request_):
    assert "s3cret-pw" not in json.dumps(S.client_words(request_))
    assert "s3cret-pw" not in S.client_ssh_command(request_)


def test_over_ssh_the_password_is_stdins_first_line_and_the_script_the_rest(ran):
    S.run_sqlcmd({**PG, "via": "ssh", "host": {"host": "db1", "username": "dba", "password": "h"}})
    assert ran["command"].startswith("IFS= read -r PGPASSWORD; export PGPASSWORD; psql -X ")
    assert ran["stdin"] == "s3cret-pw\n" + PG["sql"] + "\n"
    S.run_sqlcmd({**ORA, "via": "ssh", "host": {"host": "db1", "username": "dba", "password": "h"}})
    assert ran["command"] == "sqlplus -S -L /nolog" and ran["stdin"] == S.client_input(ORA)


def test_here_the_password_is_in_the_environment_and_the_script_on_stdin(ran):
    S.run_sqlcmd(MY)
    assert ran["access"] == {"method": "local"} and ran["env"] == {"MYSQL_PWD": "s3cret-pw"}
    assert ran["stdin"] == MY["sql"] + "\n" and ran["merge"] is True


def test_over_winrm_the_script_is_piped_as_utf8_and_the_exit_code_read_back(ran):
    S.run_sqlcmd({**PG, "via": "winrm", "host": {"host": "win1"}})
    script = ran["command"]
    assert ran["script"] is True
    assert script.splitlines()[0] == "$OutputEncoding = New-Object System.Text.UTF8Encoding $false"
    assert "$env:PGPASSWORD = 's3cret-pw'" in script and "$Script | & $Client @ClientArgs" in script
    assert script.splitlines()[-1] == f'Write-Output "{S.EXIT_MARKER}$LASTEXITCODE"'


def test_a_container_on_a_windows_host_is_refused_for_every_engine():
    with pytest.raises(SqlcmdRunError, match="runs its own psql - leave container out"):
        S.run_sqlcmd({**PG, "via": "winrm", "container": "pg16", "host": {"host": "win1"}})


def test_the_answer_names_the_client_that_ran(ran, capsys):
    code = cli_sqlcmd.run(["-"], read_request=lambda source, usage: (dict(ORA), 0))
    answer = json.loads(capsys.readouterr().out)
    assert code == 0 and answer["message"] == "sqlplus via local: exit 0"


def test_a_request_on_the_command_line_is_refused_for_the_passwords_it_carries(capsys):
    from dbabrain.common import cli

    assert cli.main(["run-sqlcmd", '{"sql": "SELECT 1", "instance": "localhost", "username": "sa", "password": "S3cret-1"}']) != 0

    said = capsys.readouterr()
    assert "must arrive on stdin" in said.out and "S3cret-1" not in said.out + said.err
