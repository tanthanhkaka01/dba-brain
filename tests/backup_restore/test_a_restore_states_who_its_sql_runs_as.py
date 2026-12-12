"""A SQL Server restore states who its SQL runs as - a SQL Server login, or the host's OS account - and which user (1.510).

The operator, 2026-12-08 (translated): *the config must say clearly whether the restore's SQL runs as an OS
user or a SQL Server user, and as which user.* APP-DB has no SQL Server login with the rights to restore,
only its Windows administrator; SALESDB_STG was restored by hand with ``sqlcmd -E`` over WinRM (ORD 504).

What holds it, each test one job:

* ``sql_runs_as`` is required on a SQL Server restore entry; ``upgrade-config`` writes the SQL Server login
  the entry ran as (``env.MSSQL_USER`` / ``env_secrets.MSSQL_PASSWORD``), and an entry stating neither is
  left unstated - refused in its run, never given ``sa``;
* each answer takes its own fields, all of them, and nothing else; a ``sql`` answer that disagrees with
  ``env`` is refused, not reconciled;
* an ``os`` answer names its credential and its user, held to each other;
* the restore's ``target`` then carries the host login (``os_login``) and no SQL Server password; a ``sql``
  answer carries the SQL login and no host login;
* an ``os`` answer on a target reached by anything but WinRM is refused - over SSH the statements would
  reach the host's command line.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import backup, restore_by_id
from dbabrain.lib.restore import sql_runs_as as R
from dbabrain.lib.restore import stated as S

OS = {"login": "os", "username": "Administrator", "credential_name": "remote_winos_tpro_administrator"}
SQL = {"login": "sql", "username": "tanthanh_dba", "password_ref": "MSSQL_TPRO_TANTHANH_DBA"}


# --------------------------------------------------------------------------- #
# Stated, and what upgrade-config writes
# --------------------------------------------------------------------------- #
def _field():
    return next(field for field in S.SCRIPT_RESTORE_FIELDS if field.name == "sql_runs_as")


def test_a_sql_server_restore_entry_must_state_who_its_sql_runs_as():
    record = {"db_type": "sqlserver", "env": {}, "env_secrets": {}}

    assert _field().applies(record) and "sql_runs_as" in S.unstated({**record, "script": "x"}, kind=S.SCRIPT_RESTORE)


def test_the_upgrade_writes_the_sql_server_login_the_entry_ran_as():
    record = {"db_type": "sqlserver", "env": {"MSSQL_USER": "tanthanh_dba"},
              "env_secrets": {"MSSQL_PASSWORD": "MSSQL_TPRO_TANTHANH_DBA"}}

    assert _field().value_for(record) == SQL


def test_an_entry_that_names_no_login_is_given_none_never_sa():
    assert _field().value_for({"db_type": "sqlserver", "env": {}, "env_secrets": {}}) is S._UNKNOWN


def test_an_engine_other_than_sql_server_states_no_sql_login():
    assert not _field().applies({"db_type": "postgresql"})


# --------------------------------------------------------------------------- #
# Read strictly
# --------------------------------------------------------------------------- #
def test_an_os_login_is_read_with_its_user_and_credential():
    runs_as = R.parse(OS, label="TPRO_PIT")

    assert runs_as.is_os and runs_as.username == "Administrator" and runs_as.credential_name == OS["credential_name"]


@pytest.mark.parametrize("raw, words", [
    (None, "is not stated"),
    ({"login": "windows"}, 'must be "sql" or "os"'),
    ({**OS, "password_ref": "X"}, "do not belong"),
    ({"login": "os", "username": "Administrator"}, "credential_name must be stated"),
    ({"login": "sql", "username": "tanthanh_dba"}, "password_ref must be stated"),
])
def test_a_malformed_answer_is_refused_by_name(raw, words):
    with pytest.raises(R.SqlRunsAsError, match=words):
        R.parse(raw, label="TPRO_PIT")


def test_a_sql_login_that_disagrees_with_env_is_refused_not_reconciled():
    with pytest.raises(R.SqlRunsAsError, match="stated twice and differently"):
        R.parse(SQL, label="TPRO_PIT", env={"MSSQL_USER": "sa"})


def test_an_os_login_whose_credential_logs_in_as_another_user_is_refused():
    with pytest.raises(R.SqlRunsAsError, match="logs in as"):
        R.credential_agrees(R.parse(OS, label="TPRO_PIT"), "CORP\\backup_svc", label="TPRO_PIT")


def test_an_os_login_matches_its_credential_with_or_without_the_domain():
    R.credential_agrees(R.parse(OS, label="TPRO_PIT"), "TPRO-DB\\administrator", label="TPRO_PIT")


# --------------------------------------------------------------------------- #
# The restore's target
# --------------------------------------------------------------------------- #
WINRM_HOST = {"runtime": "windows", "access": "winrm", "host": "tpro-db.example.test", "port": 5985,
              "username": "corp\\dba", "password": "pw"}


def _job(runs_as):
    return SimpleNamespace(restore_id="TPRO_PIT", sql_runs_as=runs_as, env={}, env_secrets={},
                           target_server_id="TPRO", label="TPRO_PIT (sqlserver)")


@pytest.fixture
def credential(monkeypatch):
    monkeypatch.setattr(restore_by_id, "_sqlserver_port", lambda job, data_dir: 1433)
    monkeypatch.setattr(backup, "_lookup_remote_credential",
                        lambda name, data_dir=None: ("Administrator", "REMOTE_TPRO_ADMIN"))


def test_an_os_login_makes_a_target_with_the_host_login_and_no_sql_password(credential):
    target = restore_by_id._sqlserver_target(_job(OS), {"REMOTE_TPRO_ADMIN": "os-pw"}, host=WINRM_HOST, data_dir=None)

    assert target["os_login"] == {"runtime": "windows", "access": "winrm", "host": "tpro-db.example.test",
                                  "port": 5985, "username": "Administrator", "password": "os-pw"}
    assert target["port"] == 1433 and "password" not in target and "username" not in target


def test_a_sql_login_makes_a_target_with_the_sql_login_and_no_host_login(credential):
    target = restore_by_id._sqlserver_target(_job(SQL), {"MSSQL_TPRO_TANTHANH_DBA": "sql-pw"}, host=WINRM_HOST,
                                             data_dir=None)

    assert target == {"host": "tpro-db.example.test", "port": 1433, "username": "tanthanh_dba", "password": "sql-pw"}


def test_an_os_login_on_a_target_reached_over_ssh_is_refused(credential):
    with pytest.raises(restore_by_id.RestoreByIdError, match="cmd_access.method is winrm"):
        restore_by_id._sqlserver_target(_job(OS), {}, host={**WINRM_HOST, "access": "ssh", "port": 22}, data_dir=None)


def test_a_credential_with_no_password_is_refused(monkeypatch, credential):
    monkeypatch.setattr(backup, "_lookup_remote_credential", lambda name, data_dir=None: ("Administrator", None))

    with pytest.raises(restore_by_id.RestoreByIdError, match="states no password_ref"):
        restore_by_id._sqlserver_target(_job(OS), {}, host=WINRM_HOST, data_dir=None)


def test_an_entry_whose_sql_runs_as_the_host_s_os_account_has_its_secrets_read():
    """Its SQL runs as the OS account over WinRM and it states no env_secrets: the store is read all the same
    (2026-12-09 - the first dry run of an incident entry met "not in the secret store" for a ref that was there,
    and its live run would have failed at the plan the same way)."""
    from types import SimpleNamespace

    from dbabrain.backup_restore.restore_by_id import names_a_secret

    assert names_a_secret(SimpleNamespace(env_secrets={}, sql_runs_as={"login": "os", "credential_name": "c"}))
    assert names_a_secret(SimpleNamespace(env_secrets={"MSSQL_PASSWORD": "REF"}, sql_runs_as=None))
    assert not names_a_secret(SimpleNamespace(env_secrets={}, sql_runs_as=None))
