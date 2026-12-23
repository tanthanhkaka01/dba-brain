"""``check-secret`` and ``check-credentials`` told which servers they are about touch those alone (2.7.0.77, ORD 572 R-09).

``check-secret`` proves a login by signing in, and answers the server's address, port and user with it. Asked by a person
whose grants name one server it did that to every server of the estate. So the MCP server states ``server_ids``, and the
command reads the configuration server by server: a list cut from the whole answer afterwards would still have been made
by signing in everywhere.
"""

from __future__ import annotations

import json

import pytest
from conftest import whole

from dbabrain.common import secret_check as sc

BRIDGE = {"method": "api", "bridge_url": "http://192.0.2.99:8765/query", "secret_ref": "OLD_BRIDGE"}


def instance(server_id: str, ip: str, **more) -> dict:
    return whole("db_instance", {"server_id": server_id, "ip": ip, "port": 1433, "db_type": "sqlserver", "active": True,
                                 "default_credential_name": "dba",
                                 "cmd_access": {"method": "winrm", "host": ip, "port": 5985, "credential_name": f"os_{server_id}",
                                                "auth_type": "password"}, **more})


@pytest.fixture
def estate(tmp_path, monkeypatch):
    """Two servers whose database login has the same name and another password, an old Oracle, and a key of no server.
    ``tried`` holds every sign-in: (the ref's password, where)."""
    logins = [("MINE", "sqlserver", "192.0.2.1"), ("THEIRS", "sqlserver", "192.0.2.2"), ("OLD", "oracle", "192.0.2.3")]
    (tmp_path / "db_instances.json").write_text(json.dumps({"db_instances": [
        instance("THEIRS", "192.0.2.2"), instance("MINE", "192.0.2.1"),
        instance("OLD", "192.0.2.3", db_type="oracle", port=1521, service_name="OLD8", sql_access=BRIDGE)]}), encoding="utf-8")
    (tmp_path / "users.json").write_text(json.dumps({
        "database_credentials": [{"server_id": name, "db_type": engine, "credentials": [
            {"credential_name": "dba", "username": f"u_{name}", "password_ref": f"{name}_DBA", "role": "DBA"}]}
            for name, engine, _ip in logins],
        "remote_credentials": [{"server_id": name, "host": ip, "credentials": [
            {"credential_name": f"os_{name}", "username": "admin", "password_ref": f"{name}_OS", "role": "REMOTE"}]}
            for name, _engine, ip in logins]}), encoding="utf-8")
    secrets = {f"{name}_{kind}": f"pw-{name}-{kind}" for name, _engine, _ip in logins for kind in ("DBA", "OS")}
    secrets |= {"OLD_BRIDGE": "sign-me", "NODE_TOKEN": "a-token"}
    monkeypatch.setattr(sc.data_sources, "load_secret_text", lambda *a, **k: dict(secrets))
    monkeypatch.setattr(sc.request_fill, "load_secret_text", lambda *a, **k: dict(secrets))
    tried: list[tuple[str, str]] = []

    def attempt(where):
        def check(result, target, password, _timeout, **_kw):
            tried.append((password if isinstance(password, str) else "the bridge's", str(target.get(where) or target.get("host"))))
            return {**result, "status": "OK"}
        return check

    monkeypatch.setattr(sc, "_check_db", attempt("ip"))
    monkeypatch.setattr(sc, "_check_remote", attempt("host"))
    monkeypatch.setattr(sc, "_check_bridge", attempt("host"))
    return tmp_path, tried


def test_only_the_logins_of_the_servers_asked_for_are_tried_each_where_it_belongs(estate):
    root, tried = estate

    answer = sc.check({"server_ids": ["MINE"]}, data_dir=root)

    assert sorted(tried) == [("pw-MINE-DBA", "192.0.2.1"), ("pw-MINE-OS", "192.0.2.1")]
    assert [item["password_ref"] for item in answer["results"]] == ["MINE_DBA", "MINE_OS"]
    assert "THEIRS" not in json.dumps(answer) and "192.0.2.2" not in json.dumps(answer)


def test_an_old_oracle_is_proven_through_its_bridge(estate):
    root, tried = estate

    assert sorted(item["password_ref"] for item in sc.check({"server_ids": ["OLD"]}, data_dir=root)["results"]) \
        == ["OLD_BRIDGE", "OLD_DBA", "OLD_OS"]
    assert ("the bridge's", "192.0.2.3") in tried


def test_a_ref_of_another_server_answers_as_one_that_does_not_exist(estate):
    root, tried = estate

    results = sc.check({"refs": ["THEIRS_DBA", "NOBODYS", "NODE_TOKEN"], "server_ids": ["MINE"]}, data_dir=root)["results"]

    assert tried == [] and {item["status"] for item in results} == {sc.NOT_OF_THESE_SERVERS}
    assert len({item["detail"] for item in results}) == 1, "asking tells nothing about any of them"


def test_a_match_selects_among_those_servers_alone(estate):
    root, tried = estate

    assert [item["password_ref"] for item in sc.check({"match": "_DBA$", "server_ids": ["MINE"]}, data_dir=root)["results"]] == ["MINE_DBA"]
    assert tried == [("pw-MINE-DBA", "192.0.2.1")]


def test_no_server_is_no_login_never_all_of_them(estate):
    root, tried = estate

    assert sc.check({"server_ids": []}, data_dir=root)["results"] == [] and tried == []
    assert sc.check({"server_ids": ["NOT-THERE"]}, data_dir=root)["results"] == [] and tried == []


@pytest.mark.parametrize("wrong", ["MINE", [1], {"MINE": True}])
def test_a_server_list_that_is_no_list_of_names_is_refused(estate, wrong):
    root, tried = estate

    with pytest.raises(sc.SecretCheckError, match="server_ids"):
        sc.check({"server_ids": wrong}, data_dir=root)
    assert tried == []


def test_a_login_the_inventory_does_not_complete_is_said_with_why(estate, monkeypatch):
    root, tried = estate

    def incomplete(_server_id, **_kw):
        raise sc.request_fill.RequestFillError("MINE: its port is not stated")

    monkeypatch.setattr(sc.request_fill, "sql_connection", incomplete)
    results = {item["password_ref"]: item for item in sc.check({"server_ids": ["MINE"]}, data_dir=root)["results"]}
    assert (results["MINE_DBA"]["status"], results["MINE_DBA"]["detail"]) == ("NO_TARGET", "MINE: its port is not stated")


def test_a_request_that_names_no_servers_checks_every_ref_as_before(estate):
    root, _tried = estate

    assert sc.check({}, data_dir=root)["selected"] == 8


def test_check_credentials_reads_the_targets_of_those_servers_alone(estate):
    root, _tried = estate
    users = json.loads((root / "users.json").read_text(encoding="utf-8"))
    users["database_credentials"] = []
    (root / "users.json").write_text(json.dumps(users), encoding="utf-8")
    (root / "sql_targets.json").write_text(json.dumps({"sql_targets": [
        whole("sql_target", {"sql_id": f"SQL00{n}", "target_no": 1, "server_id": name, "db_type": "sqlserver", "active": True,
                             "credential_name": "dba"}) for n, name in enumerate(("MINE", "THEIRS"), start=1)]}), encoding="utf-8")

    every, mine = sc.check_credentials(str(root)), sc.check_credentials(str(root), server_ids=["MINE"])

    assert any("THEIRS" in problem for problem in every["problems"])
    assert mine["problems"] and not [problem for problem in mine["problems"] if "THEIRS" in problem or "OLD" in problem]
    assert mine["checked"] < every["checked"] and sc.check_credentials(str(root), server_ids=[])["checked"] == 0
