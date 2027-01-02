"""An instance's logins, roles and grants carried to another instance - PostgreSQL, Oracle and MySQL (ORD 516, E6).

A logical copy - a schema copied to another instance, a database moved by dump, a lab built from nothing - arrives
without the logins its grants and owners name; SQL Server had a bundle for its server level, the other engines
did not. What these hold:

* **a login travels with its password hash, never its password**, so it logs in on the target as before;
* **the order holds**: a login before what is granted to it, and a grant that names a table after the databases;
* **a login already on the target is left as it is** - none of the bundle's grants or settings land on it, the
  lesson SQL Server's drill of 2026-12-02 taught (1.497);
* **a bundle never crosses engines**, nor onto an older major version.

Each engine's export, replay and verify were run on the lab host labs (PostgreSQL 16, MySQL 8.4, Oracle 23ai Free -
a second PDB as the target), the logins then signing in on the target with the source's passwords.
"""

from __future__ import annotations

import json

import pytest

from dbabrain.common import instance_principals as P
from dbabrain.common import sqlserver_instance
from dbabrain.lib.instance_bundle import MANIFEST_NAME, POST_DATABASE, PRE_DATABASE, SERVER_DIR


def test_a_bundle_file_gives_back_each_statement_with_the_login_it_is_about():
    statements = [("ord516_app", "CREATE ROLE \"ord516_app\" WITH LOGIN"),
                  ("ORD516_U", "CREATE USER \"ORD516_U\" IDENTIFIED BY VALUES 'S:AB;T:CD'\n  DEFAULT TABLESPACE \"USERS\"")]
    assert P.parse(P.render("roles", "postgresql", "lab", statements)) == statements


@pytest.mark.parametrize("engine", sorted(P.ENGINES))
def test_every_login_is_created_before_anything_is_granted_to_it(engine):
    names = [name for name, _phase in P.ENGINES[engine]]
    first_grant = min(i for i, name in enumerate(names) if name not in P._CREATES[engine])
    assert all(names.index(created) < first_grant for created in P._CREATES[engine])


def test_what_names_an_object_waits_for_the_databases():
    phases = {engine: dict(artifacts) for engine, artifacts in P.ENGINES.items()}
    assert phases["oracle"]["object_grants"] == POST_DATABASE and phases["mysql"]["grants"] == POST_DATABASE
    assert phases["postgresql"]["roles"] == PRE_DATABASE and phases["oracle"]["users"] == PRE_DATABASE


def _reading(monkeypatch, answers):
    """_rows answering by the first matching fragment of the SQL."""
    def rows(cursor, sql, engine):
        for fragment, answer in answers.items():
            if fragment in sql:
                return answer
        return []
    monkeypatch.setattr(P, "_rows", rows)


def test_a_postgresql_role_travels_with_its_verifier_and_every_attribute(monkeypatch):
    _reading(monkeypatch, {"FROM pg_roles r": [{
        "rolname": "ord516_app", "rolsuper": False, "rolinherit": True, "rolcreaterole": False, "rolcreatedb": False,
        "rolcanlogin": True, "rolreplication": False, "rolbypassrls": False, "rolconnlimit": 5, "valid_until": None,
        "pw": "SCRAM-SHA-256$4096:c2FsdA==$a:b"}]})
    [(who, sql)] = P._pg_roles(None, [])
    assert who == "ord516_app"
    assert sql == ('CREATE ROLE "ord516_app" WITH NOSUPERUSER INHERIT NOCREATEROLE NOCREATEDB LOGIN NOREPLICATION '
                   "NOBYPASSRLS CONNECTION LIMIT 5 PASSWORD 'SCRAM-SHA-256$4096:c2FsdA==$a:b'")


def test_without_pg_authid_the_roles_travel_and_the_missing_passwords_are_said(monkeypatch):
    calls = []

    def rows(cursor, sql, engine):
        calls.append(sql)
        if "pg_authid" in sql:
            raise RuntimeError("permission denied for table pg_authid")
        return [{"rolname": "r", "rolconnlimit": -1}]
    monkeypatch.setattr(P, "_rows", rows)
    notes = []
    [(_who, sql)] = P._pg_roles(None, notes)
    assert "PASSWORD" not in sql and "travel without passwords" in notes[0] and len(calls) == 2


def test_a_list_setting_is_written_as_a_list_and_any_other_as_a_string(monkeypatch):
    _reading(monkeypatch, {"pg_db_role_setting": [
        {"rolname": "ord516_app", "datname": None, "setconfig": ["statement_timeout=30s", "search_path=app, public"]},
        {"rolname": "ord516_app", "datname": "ord516_app", "setconfig": ["work_mem=64MB"]}]})
    assert [sql for _who, sql in P._pg_role_settings(None, [])] == [
        """ALTER ROLE "ord516_app" SET statement_timeout = '30s'""",
        'ALTER ROLE "ord516_app" SET search_path = app, public',
        """ALTER ROLE "ord516_app" IN DATABASE "ord516_app" SET work_mem = '64MB'"""]


class _Cursor:
    def execute(self, sql):
        self.last = sql


def test_a_mysql_user_is_created_only_where_missing_and_its_default_role_set_after_the_grants(monkeypatch):
    shown = ("CREATE USER `ord516_app`@`%` IDENTIFIED WITH 'caching_sha2_password' AS 0x2441 DEFAULT ROLE "
             "`ord516_reader`@`%` REQUIRE NONE PASSWORD EXPIRE DEFAULT ACCOUNT UNLOCK")
    _reading(monkeypatch, {"FROM mysql.user": [{"user": "ord516_app", "host": "%"}],
                           "SHOW CREATE USER": [{"CREATE USER for ord516_app@%": shown}]})
    cursor = _Cursor()
    [(who, sql)] = P._my_users(cursor, [])
    assert cursor.last == "SET SESSION print_identified_with_as_hex = ON"
    assert who == "'ord516_app'@'%'"
    assert sql == ("CREATE USER IF NOT EXISTS `ord516_app`@`%` IDENTIFIED WITH 'caching_sha2_password' AS 0x2441 "
                   "REQUIRE NONE PASSWORD EXPIRE DEFAULT ACCOUNT UNLOCK")


def test_mysql_grants_leave_out_the_usage_every_account_has(monkeypatch):
    _reading(monkeypatch, {"FROM mysql.user": [{"user": "ord516_app", "host": "%"}],
                           "SHOW GRANTS": [{"g": "GRANT USAGE ON *.* TO `ord516_app`@`%`"},
                                           {"g": "GRANT INSERT ON `ord516_lab`.`proof_e5` TO `ord516_app`@`%`"}]})
    assert [sql for _who, sql in P._my_grants(None, [])] == ["GRANT INSERT ON `ord516_lab`.`proof_e5` TO `ord516_app`@`%`"]


def test_an_oracle_directory_grant_names_the_directory_not_a_table(monkeypatch):
    _reading(monkeypatch, {"dba_tab_privs": [
        {"grantee": "ORD516_U", "owner": "SYS", "table_name": "DUMP_DIR", "privilege": "READ", "grantable": "NO",
         "type": "DIRECTORY"},
        {"grantee": "ORD516_U", "owner": "APP", "table_name": "PROOF_E5", "privilege": "SELECT", "grantable": "YES",
         "type": "TABLE"}]})
    assert [sql for _who, sql in P._ora_object_grants(None, [])] == [
        'GRANT READ ON DIRECTORY "DUMP_DIR" TO "ORD516_U"',
        'GRANT SELECT ON "APP"."PROOF_E5" TO "ORD516_U" WITH GRANT OPTION']


# --------------------------------------------------------------------------- #
# replay and verify, against a fake target
# --------------------------------------------------------------------------- #
class _Target:
    def __init__(self, ran):
        self.ran = ran

    def cursor(self):
        target = self

        class C:
            def execute(self, sql):
                target.ran.append(sql)
        return C()

    def close(self):
        pass


def _bundle(tmp_path, engine="postgresql", version="16.4"):
    root = tmp_path / "bundle"
    (root / SERVER_DIR).mkdir(parents=True)
    (root / SERVER_DIR / "roles.sql").write_text(P.render("roles", engine, "lab", [
        ("ord516_app", 'CREATE ROLE "ord516_app" WITH LOGIN'), ("postgres", 'CREATE ROLE "postgres" WITH SUPERUSER')]))
    (root / SERVER_DIR / "memberships.sql").write_text(P.render("memberships", engine, "lab", [
        ("ord516_app", 'GRANT "ord516_readers" TO "ord516_app"'), ("postgres", 'GRANT "pg_monitor" TO "postgres"')]))
    (root / MANIFEST_NAME).write_text(json.dumps({"engine": engine, "source": {"version": version},
                                                  "principals": ["ord516_app", "postgres"]}))
    return root


def _target(monkeypatch, *, there=("postgres",), version="16.6"):
    ran = []
    monkeypatch.setattr(P, "_connect", lambda request: (_Target(ran), {}))
    monkeypatch.setattr(P, "_version", lambda cursor, engine: version)
    monkeypatch.setattr(P, "_existing", lambda cursor, engine: set(there))
    return ran


def _request(root, **extra):
    return {"target": "lab-b", "connection": {"db_type": "postgresql"}, "bundle_dir": str(root),
            "confirm": "yes", "reason": "test", "evidence": False, **extra}


def test_a_login_already_on_the_target_keeps_what_it_has(monkeypatch, tmp_path):
    ran = _target(monkeypatch)
    answer = P.replay_principals(_request(_bundle(tmp_path)))
    assert ran == ['CREATE ROLE "ord516_app" WITH LOGIN', 'GRANT "ord516_readers" TO "ord516_app"']
    existing = next(g for g in answer["gates"] if g["name"] == "replay.logins.existing")
    assert "postgres" in existing["detail"] and existing["status"] == "WARN"


def test_a_replay_that_is_cut_says_what_landed_and_a_second_one_finishes_it_without_doubling(monkeypatch, tmp_path):
    """UC-279-TC04: the connection went after the role was made. The login is on the target then, and is the bundle's all the same."""
    root, ran = _bundle(tmp_path), []

    class Cut(_Target):
        def cursor(self):
            class C:
                def execute(self, sql):
                    if ran:
                        raise RuntimeError("server closed the connection unexpectedly")
                    ran.append(sql)
            return C()
    _target(monkeypatch)
    monkeypatch.setattr(P, "_connect", lambda request: (Cut([]), {}))
    answer = P.replay_principals(_request(root))
    said = {gate["name"]: gate["detail"] for gate in answer["gates"]}
    assert not answer["ok"] and said["replay.roles"].startswith("1 ok, 0 failed") and said["replay.memberships"].startswith("0 ok, 1 failed")

    again = _target(monkeypatch, there=("postgres", "ord516_app"))
    assert P.replay_principals(_request(root))["ok"]
    assert again == ['GRANT "ord516_readers" TO "ord516_app"'], "the role is not made twice, and gets what it had not"


def test_a_dry_run_counts_what_it_would_run_and_runs_nothing(monkeypatch, tmp_path):
    ran = _target(monkeypatch)
    answer = P.replay_principals(_request(_bundle(tmp_path), dry_run=True))
    assert not ran
    assert any(g["detail"].startswith("would run 1 statement(s) from roles.sql") for g in answer["gates"])


def test_one_phase_replays_only_its_own_artifacts(monkeypatch, tmp_path):
    ran = _target(monkeypatch, there=())
    P.replay_principals(_request(_bundle(tmp_path), phase=POST_DATABASE))
    assert ran == []


def test_a_bundle_is_never_replayed_onto_an_older_major_version(monkeypatch, tmp_path):
    ran = _target(monkeypatch, version="15.8")
    answer = P.replay_principals(_request(_bundle(tmp_path, version="16.4")))
    assert not answer["ok"] and not ran and "older major version" in answer["gates"][-1]["detail"]


def test_a_bundle_never_crosses_engines(monkeypatch, tmp_path):
    _target(monkeypatch)
    with pytest.raises(P.InstancePrincipalsError, match="do not cross engines"):
        P.replay_principals({**_request(_bundle(tmp_path, engine="mysql"))})


def test_verify_names_every_login_of_the_bundle_the_target_lacks(monkeypatch, tmp_path):
    _target(monkeypatch)
    answer = P.verify_principals(_request(_bundle(tmp_path)))
    gate = next(g for g in answer["gates"] if g["name"] == "verify.logins")
    assert gate["status"] == "FAIL" and "ord516_app" in gate["detail"]


@pytest.mark.parametrize(("entry", "handed"), [("export_instance", "export_principals"),
                                               ("replay_instance", "replay_principals"),
                                               ("verify_instance", "verify_principals")])
def test_the_three_commands_hand_another_engine_to_this_module(monkeypatch, entry, handed):
    """The SQL Server commands are the commands; before E6 they answered 'SQL Server only' for any other engine."""
    monkeypatch.setattr(P, handed, lambda request, echo=None: {"handed": request["connection"]["db_type"]})
    assert getattr(sqlserver_instance, entry)({"connection": {"db_type": "oracle"}})["handed"] == "oracle"


def test_an_engine_without_logins_to_carry_is_refused_naming_it():
    with pytest.raises(P.InstancePrincipalsError, match="this target is db2"):
        P.export_principals({"connection": {"db_type": "db2"}})


# --------------------------------------------------------------------------- #
# What the lab proof taught (2026-12-08)
# --------------------------------------------------------------------------- #
def _grants_bundle(tmp_path):
    root = tmp_path / "bundle"
    (root / SERVER_DIR).mkdir(parents=True)
    (root / SERVER_DIR / "users.sql").write_text(P.render("users", "mysql", "lab", [
        ("'ord516_app'@'%'", "CREATE USER IF NOT EXISTS `ord516_app`@`%`"), ("'root'@'%'", "CREATE USER IF NOT EXISTS `root`@`%`")]))
    (root / SERVER_DIR / "grants.sql").write_text(P.render("grants", "mysql", "lab", [
        ("'ord516_app'@'%'", "GRANT INSERT ON `ord516_lab`.`proof_e5` TO `ord516_app`@`%`"),
        ("'root'@'%'", "GRANT ALL ON *.* TO `root`@`%`")]))
    (root / MANIFEST_NAME).write_text(json.dumps({"engine": "mysql", "source": {"version": "8.4.13"},
                                                  "principals": ["'ord516_app'@'%'", "'root'@'%'"]}))
    return root


def _mysql_request(root, **extra):
    return {"target": "lab-c", "connection": {"db_type": "mysql", "host": "10.200.0.6", "port": 3306},
            "bundle_dir": str(root), "confirm": "yes", "reason": "test", "evidence": False, **extra}


def test_the_grants_of_a_later_phase_land_on_the_logins_an_earlier_phase_created(monkeypatch, tmp_path):
    """The MySQL lab: the post-database call read the target's logins again, found the ones the pre-database call
    had just created, took them for the target's own and granted them nothing - the app login was refused SELECT."""
    root = _grants_bundle(tmp_path)
    ran = _target(monkeypatch, there=("'root'@'%'",))
    P.replay_principals(_mysql_request(root, phase=PRE_DATABASE))
    monkeypatch.setattr(P, "_existing", lambda cursor, engine: {"'root'@'%'", "'ord516_app'@'%'"})
    P.replay_principals(_mysql_request(root, phase=POST_DATABASE))
    assert ran == ["CREATE USER IF NOT EXISTS `ord516_app`@`%`",
                   "GRANT INSERT ON `ord516_lab`.`proof_e5` TO `ord516_app`@`%`"]


def test_a_later_phase_with_no_first_replay_recorded_says_what_it_assumes(monkeypatch, tmp_path):
    _target(monkeypatch, there=("'root'@'%'", "'ord516_app'@'%'"))
    answer = P.replay_principals(_mysql_request(_grants_bundle(tmp_path), phase=POST_DATABASE))
    assert any(g["name"] == "replay.target_state" and g["status"] == "WARN" for g in answer["gates"])


def test_the_target_recorded_is_the_one_the_connection_names(monkeypatch, tmp_path):
    root = _grants_bundle(tmp_path)
    _target(monkeypatch, there=("'root'@'%'",))
    P.replay_principals(_mysql_request(root, phase=PRE_DATABASE))
    state = json.loads((root / "replay_state.json").read_text())
    assert state == {"10.200.0.6:3306/": {"existing_before": ["'root'@'%'"], "at": state["10.200.0.6:3306/"]["at"]}}


def test_a_dry_run_records_nothing(monkeypatch, tmp_path):
    root = _grants_bundle(tmp_path)
    _target(monkeypatch, there=())
    P.replay_principals(_mysql_request(root, dry_run=True))
    assert not (root / "replay_state.json").exists()


def test_an_oracle_user_whose_tablespace_the_target_lacks_lands_on_its_default(monkeypatch):
    """A PDB made from the seed has no USERS: on the 23ai lab every user was refused with ORA-00959."""
    statements = [("APP", 'CREATE USER "APP" NO AUTHENTICATION\n  DEFAULT TABLESPACE "USERS"\n  TEMPORARY TABLESPACE "TEMP"')]
    fitted, said = P.fit_to_tablespaces("users", statements, {"SYSTEM", "SYSAUX", "TEMP"})
    assert fitted == [("APP", 'CREATE USER "APP" NO AUTHENTICATION\n  TEMPORARY TABLESPACE "TEMP"')]
    assert said == ["APP: tablespace USERS not on the target - the target's default instead"]
    quotas, said = P.fit_to_tablespaces("user_quotas", [("APP", 'ALTER USER "APP" QUOTA UNLIMITED ON "USERS"')], {"TEMP"})
    assert quotas == [] and "no quota on USERS" in said[0]


def test_an_oracle_user_without_a_readable_verifier_is_created_unable_to_log_in_and_said(monkeypatch):
    """Only SYS reads SYS.USER$: as `system` on the lab GET_DDL gave `CREATE USER "APP"` and no password clause,
    which Oracle refuses. Created NO AUTHENTICATION it exists, owns and is granted; a DBA sets its password."""
    _reading(monkeypatch, {"FROM dba_users": [{"username": "APP"}],
                           "GET_DDL": [{"ddl": '\n   CREATE USER "APP"\n      DEFAULT TABLESPACE "USERS"'}]})
    notes = []
    [(who, sql)] = P._ora_users(None, notes)
    assert sql == 'CREATE USER "APP" NO AUTHENTICATION\n      DEFAULT TABLESPACE "USERS"'
    assert "logs in once a DBA sets its password" in notes[0]


def test_an_oracle_user_with_its_verifier_keeps_it(monkeypatch):
    _reading(monkeypatch, {"FROM dba_users": [{"username": "APP"}],
                           "GET_DDL": [{"ddl": "CREATE USER \"APP\" IDENTIFIED BY VALUES 'S:AB;T:CD'"}]})
    notes = []
    assert P._ora_users(None, notes) == [("APP", "CREATE USER \"APP\" IDENTIFIED BY VALUES 'S:AB;T:CD'")] and not notes
