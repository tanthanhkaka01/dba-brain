"""A stored password that will now go to another machine is named by the command that sent it there.

A record names its login by a reference, and the node signs in with what is stored under it wherever the record points. So
a new ``ip`` beside an old reference has the node hand a stored password to another machine at its next metric pass: no
command runs, and nothing on the page looks wrong (ORD 572, DBB-05). One login on many servers is ordinary, so it is not
refused - it is said.
"""

import json

import pytest
from conftest import machine

from dbabrain.common import instance_admin, remote_credential_admin
from dbabrain.lib import login_addresses

KEY = "test-passphrase"
HOME = {"server_id": "SQL-A", "db_type": "sqlserver", "ip": "192.0.2.10", "site": "LAB", "environment": "lab",
        "username": "monitor", "password": "made-up-1"}


@pytest.fixture
def root(tmp_path):
    (tmp_path / "db_instances.json").write_text(json.dumps({"db_instances": []}), encoding="utf-8")
    (tmp_path / "users.json").write_text(json.dumps({"database_credentials": []}), encoding="utf-8")
    first = instance_admin.add_instance(machine(HOME), data_dir=tmp_path, key=KEY)
    assert first["logins_at_new_address"] == [], "a password typed for this address was sent nowhere else"
    return tmp_path


def _add(root, **fields):
    stated = {**HOME, **fields}
    stated.pop("password") if "password" not in fields else None
    return instance_admin.add_instance(machine(stated), data_dir=root, key=KEY)["logins_at_new_address"]


REF = "MSSQL_SQL_A_MONITOR"


def test_a_new_server_given_another_servers_password_is_named(root):
    assert _add(root, server_id="SQL-B", ip="203.0.113.9", password_ref=REF) == [
        {"password_ref": REF, "server_id": "SQL-B", "address": "203.0.113.9:1433", "served_before": "SQL-A (192.0.2.10:1433)"}]


def test_a_server_moved_to_another_address_with_its_old_password_is_named(root):
    assert _add(root, ip="203.0.113.9", password_ref=REF, replace=True) == [
        {"password_ref": REF, "server_id": "SQL-A", "address": "203.0.113.9:1433", "served_before": "SQL-A (192.0.2.10:1433)"}]


@pytest.mark.parametrize("fields, address", [
    ({"port": 14330}, "192.0.2.10:14330"),
    ({"sql_access": {"method": "host", "login": "database"}}, "192.0.2.10:1433 through its host 192.0.2.10"),
])
def test_the_same_machine_by_another_port_or_route_is_another_address(root, fields, address):
    """Another program answers at another port (W-04): the address alone had said nothing of it."""
    assert [row["address"] for row in _add(root, password_ref=REF, replace=True, **fields)] == [address]


def test_a_record_written_over_without_the_check_of_the_certificate_is_named(root):
    _add(root, password="made-up-2", replace=True, sqlserver_tls_verify=True)

    assert _add(root, password_ref=REF, replace=True) == [], "not named in the request, so it is kept (2.10): the check still stands"
    assert _add(root, password_ref=REF, replace=True, sqlserver_tls_verify=False) == [
        {"password_ref": REF, "server_id": "SQL-A", "address": "192.0.2.10:1433",
         "served_before": "SQL-A (192.0.2.10:1433, its certificate checked)"}]


def test_a_server_moved_with_no_login_in_the_request_takes_its_stored_ones_along(root):
    """The logins stand in users.json by the server's name: a new ``ip`` alone moves every one of them."""
    moved = {name: value for name, value in HOME.items() if name not in ("username", "password")}

    answer = instance_admin.add_instance(machine({**moved, "ip": "203.0.113.9", "replace": True,
                                                  "default_credential_name": REF}), data_dir=root, key=KEY)

    assert [row["address"] for row in answer["logins_at_new_address"]] == ["203.0.113.9:1433"]


def test_a_secret_that_served_no_server_is_named_too(root):
    """The bot's token, a key of another service: whatever the store holds can be named as a server's password."""
    assert _add(root, server_id="SQL-B", ip="203.0.113.9", password_ref="TELEGRAM_BOT_TOKEN") == [
        {"password_ref": "TELEGRAM_BOT_TOKEN", "server_id": "SQL-B", "address": "203.0.113.9:1433", "served_before": ""}]


def test_the_same_address_again_is_no_news(root):
    assert _add(root, password_ref=REF, replace=True) == []
    assert _add(root, server_id="SQL-A2", password_ref=REF) == [], "another name for the same server"


def test_a_password_typed_for_the_new_address_is_no_news(root):
    assert _add(root, ip="203.0.113.9", password="made-up-2", replace=True) == []


def test_a_login_added_beside_the_default_is_held_to_it_too(root):
    _add(root, server_id="SQL-B", ip="192.0.2.20", password="made-up-2")

    beside = {"server_id": "SQL-B", "db_type": "sqlserver", "ip": "192.0.2.20", "username": "second", "credential_name": "SECOND",
              "password_ref": REF, "keep_default": True}

    assert instance_admin.add_instance(beside, data_dir=root, key=KEY)["logins_at_new_address"] == [
        {"password_ref": REF, "server_id": "SQL-B", "address": "192.0.2.20:1433", "served_before": "SQL-A (192.0.2.10:1433)"}]


def test_a_host_login_moved_to_another_host_is_named(root):
    host = {"server_id": "SQL-A", "username": "svc", "method": "winrm", "platform": "windows"}
    typed = remote_credential_admin.add_remote_credential({**host, "password": "made-up-3"}, data_dir=root, key=KEY)
    assert typed["logins_at_new_address"] == []

    moved = remote_credential_admin.add_remote_credential(
        {**host, "host": "203.0.113.9", "credential_name": typed["credential_name"], "replace": True}, data_dir=root, key=KEY)

    assert moved["logins_at_new_address"] == [{"password_ref": typed["password_ref"], "server_id": "SQL-A",
                                               "address": "203.0.113.9:5985", "served_before": "SQL-A (192.0.2.10:5985)"}]


def test_an_address_is_the_same_whatever_its_case_and_a_key_login_sends_no_password():
    instances = {"db_instances": [{"server_id": "A", "ip": "DB01.example.org "}]}
    users = {"database_credentials": [{"server_id": "A", "credentials": [{"password_ref": "R"}]}],
             "remote_credentials": [{"server_id": "A", "host": "db01.example.org", "credentials": [
                 {"password_ref": "R"}, {"password_ref": "", "username": "by-key"}]}]}

    assert login_addresses.served(instances, users) == {"R": {"db01.example.org": {"A"}}}
