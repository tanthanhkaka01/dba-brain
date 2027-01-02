r"""Registering one database to monitor, as one operation instead of four hand-edits.

Standing a node up on 2026-09-10 measured what this replaces: add an object to
`data/db_instances.json`, add a matching group to `data/users.json` keyed on the same `server_id`,
write the password into `secrets/secret_text.json` **in the clear**, then run `encrypt-secret` and
remember to delete the plaintext. Four files for one idea, the identity repeated in two of them and
the credential name in three, with nothing checking that they agree.

The failure mode of getting it wrong is quiet: a target that resolves to no credential, reported
later by `check-credentials`, which is a different command run at a different time.

**The password never reaches the disk unencrypted**, and that is the part a later `rm` cannot undo:
a plaintext secret that existed for ten seconds is in the editor's undo history, the shell's
history, and whatever backed the directory up in between.
"""

from __future__ import annotations

import json

import pytest

from conftest import machine
from dbabrain.common import instance_admin
from dbabrain.lib import secret_text as _secret_text

KEY = "test-passphrase"


def _root(tmp_path):
    (tmp_path / "db_instances.json").write_text(
        json.dumps({"db_instances": []}), encoding="utf-8")
    (tmp_path / "users.json").write_text(
        json.dumps({"database_credentials": []}), encoding="utf-8")
    return tmp_path


def _instances(root):
    return json.loads((root / "db_instances.json").read_text(encoding="utf-8"))["db_instances"]


def _credentials(root):
    return json.loads((root / "users.json").read_text(encoding="utf-8"))["database_credentials"]


def _secrets(root):
    return _secret_text.load_secret_text_file(root / "encrypted_secret_text.json", key=KEY)


def test_one_call_writes_the_inventory_the_credential_and_the_secret(tmp_path):
    root = _root(tmp_path)
    answer = instance_admin.add_instance(
        machine({"server_id": "LAB-1", "db_type": "sqlserver", "ip": "192.0.2.10", "site": "LAB", "environment": "lab",
         "username": "sa", "password": "s3cret"}),
        data_dir=root, key=KEY)

    assert _instances(root)[0]["server_id"] == "LAB-1"
    assert _credentials(root)[0]["credentials"][0]["username"] == "sa"
    assert _secrets(root)[answer["password_ref"]] == "s3cret"


def test_the_next_steps_it_answers_are_commands_that_run(tmp_path):
    # 1.5.0 (1.454): the second step said `dbabrain common.cli run-sql '{"target": ...}'` - `common.cli`
    # is no word dbabrain answers, and run-sql takes a connection, never a server_id (R09). Found by
    # walking a new install of 1.4.0 from PyPI: the first thing it was told to do after adding a server
    # failed twice. The login just stored is proven by check-secret, by its ref.
    from dbabrain import cli as top

    root = _root(tmp_path)
    answer = instance_admin.add_instance(
        machine({"server_id": "LAB-1", "db_type": "sqlserver", "ip": "192.0.2.10", "site": "LAB", "environment": "lab",
         "username": "sa", "password": "s3cret"}),
        data_dir=root, key=KEY)

    words = set(top.APPS) | set(top.ALIASES)
    for line in answer["next"]:
        assert line.split()[0] == "dbabrain" and line.split()[1] in words, line
    # It named the ref until ORD 535 P15 - in quoted JSON PowerShell 5.1 breaks; '{}' signs in with every login.
    assert "dbabrain common check-secret '{}'" in answer["next"]
    assert not any("run-sql" in line for line in answer["next"])


def test_the_password_is_never_written_in_the_clear(tmp_path):
    root = _root(tmp_path)
    instance_admin.add_instance(
        machine({"server_id": "LAB-1", "db_type": "sqlserver", "ip": "192.0.2.10", "site": "LAB", "environment": "lab",
         "username": "sa", "password": "s3cret"}),
        data_dir=root, key=KEY)

    # Not in any file this command touched, and no plaintext store was created on the way.
    for path in root.rglob("*"):
        if path.is_file():
            assert "s3cret" not in path.read_text(encoding="utf-8", errors="replace"), path.name
    assert not (root.parent / "secrets" / "secret_text.json").exists()


def test_the_credential_name_is_derived_so_the_three_files_cannot_disagree(tmp_path):
    root = _root(tmp_path)
    answer = instance_admin.add_instance(
        machine({"server_id": "LAB-1", "db_type": "sqlserver", "ip": "192.0.2.10", "site": "LAB", "environment": "lab",
         "username": "sa", "password": "x"}),
        data_dir=root, key=KEY)

    name = answer["credential_name"]
    assert name == "MSSQL_LAB_1_MONITOR"
    assert _instances(root)[0]["default_credential_name"] == name
    assert _credentials(root)[0]["credentials"][0]["credential_name"] == name
    assert _credentials(root)[0]["credentials"][0]["password_ref"] == name
    assert name in _secrets(root)


def test_the_port_defaults_per_engine_rather_than_to_one_number(tmp_path):
    # A wrong port fails as a timeout, which reads as "the host is down".
    for db_type, port in (("sqlserver", 1433), ("oracle", 1521),
                          ("postgresql", 5432), ("mysql", 3306)):
        (tmp_path / db_type).mkdir(exist_ok=True)
        root = _root(tmp_path / db_type)
        instance_admin.add_instance(
            # db_name only matters to postgresql/mysql, which refuse without one; the other two
            # ignore it, so passing it everywhere keeps this test about the port. Oracle states its
            # service, as it must (rules R50).
            machine({"server_id": f"T-{db_type}", "db_type": db_type, "ip": "192.0.2.10", "site": "LAB",
                     "environment": "lab", "db_name": "postgres",
                     **({"service_name": "FREEPDB1"} if db_type == "oracle" else {})}),
            data_dir=root, key=KEY)
        assert _instances(root)[0]["port"] == port


def test_an_explicit_port_wins(tmp_path):
    root = _root(tmp_path)
    instance_admin.add_instance(
        machine({"server_id": "LAB-1", "db_type": "sqlserver", "ip": "192.0.2.10", "site": "LAB", "environment": "lab", "port": 1453}),
        data_dir=root, key=KEY)
    assert _instances(root)[0]["port"] == 1453


def test_unknown_fields_are_passed_through_rather_than_dropped(tmp_path):
    # The inventory grows faster than any allow-list of keys, and a silently dropped `cmd_access`
    # is a target whose OS metrics never run.
    root = _root(tmp_path)
    instance_admin.add_instance(
        machine({"server_id": "LAB-1", "db_type": "sqlserver", "ip": "192.0.2.10", "site": "LAB", "environment": "lab",
         "major_version": 16, "service_name": "MSSQL", "platform": "linux",
         "cmd_access": {"method": "ssh", "auth_type": "password"}}),
        data_dir=root, key=KEY)
    record = _instances(root)[0]
    assert record["major_version"] == 16
    assert record["cmd_access"] == {"method": "ssh", "auth_type": "password"}


def test_a_duplicate_server_id_is_refused_rather_than_overwritten(tmp_path):
    root = _root(tmp_path)
    payload = machine({"server_id": "LAB-1", "db_type": "sqlserver", "ip": "192.0.2.10", "site": "LAB", "environment": "lab"})
    instance_admin.add_instance(dict(payload), data_dir=root, key=KEY)
    with pytest.raises(instance_admin.InstanceAdminError) as excinfo:
        instance_admin.add_instance(dict(payload), data_dir=root, key=KEY)
    assert "already in" in str(excinfo.value)
    assert len(_instances(root)) == 1


def test_replace_overwrites_exactly_one_record(tmp_path):
    root = _root(tmp_path)
    instance_admin.add_instance(
        machine({"server_id": "LAB-1", "db_type": "sqlserver", "ip": "192.0.2.10", "site": "LAB", "environment": "lab"}),
        data_dir=root, key=KEY)
    instance_admin.add_instance(
        machine({"server_id": "LAB-1", "db_type": "sqlserver", "ip": "192.0.2.99", "site": "LAB", "environment": "lab", "replace": True}),
        data_dir=root, key=KEY)
    assert len(_instances(root)) == 1
    assert _instances(root)[0]["ip"] == "192.0.2.99"


# Re-registered to change its address, a server lost its host login, its lowered alerts and its "switched off", and the answer said nothing.
def _lab_1(root, **more):
    request = machine({"server_id": "LAB-1", "db_type": "sqlserver", "ip": "192.0.2.10", "site": "LAB", "environment": "lab", **more})
    return instance_admin.add_instance(request, data_dir=root, key=KEY)


def test_replace_keeps_what_the_request_does_not_name_and_says_which(tmp_path):
    root = _root(tmp_path)
    access, metrics = {"method": "ssh", "auth_type": "password"}, {"metric_overrides": {"BACKUP_AGE": {"severity_map": {"WARNING": "LOGGING"}}}}
    _lab_1(root, cmd_access=access, metrics=metrics, active=False, port=1444)
    answer = _lab_1(root, ip="192.0.2.99", replace=True)
    [record] = _instances(root)
    assert (record["ip"], record["cmd_access"], record["metrics"], record["active"], record["port"]) == ("192.0.2.99", access, metrics, False, 1444)
    [said] = [line for line in answer["warnings"] if line.startswith("kept from the record")]
    assert "active, cmd_access, metrics, port" in said and "still switched off" in said


def test_replace_writes_what_is_named_and_takes_off_what_is_stated_as_null(tmp_path):
    root = _root(tmp_path)
    _lab_1(root, metrics={"enabled": False}, active=False, note="old")
    answer = _lab_1(root, active=True, metrics=None, note="new", replace=True)
    [record] = _instances(root)
    assert record["active"] is True and record["note"] == "new" and "metrics" not in record
    assert not [line for line in answer["warnings"] if line.startswith("kept from the record")]


def test_an_entry_that_becomes_another_engines_keeps_nothing_and_names_what_went(tmp_path):
    root = _root(tmp_path)
    _lab_1(root, metrics={"enabled": True}, cmd_access={"method": "ssh", "auth_type": "password"})
    answer = _lab_1(root, db_type="postgresql", database_name="postgres", replace=True)
    assert "metrics" not in _instances(root)[0]
    assert any("was a sqlserver server's and is a postgresql one's now" in line and "metrics" in line for line in answer["warnings"])


def test_a_first_registration_says_nothing_of_an_older_one(tmp_path):
    assert not [line for line in _lab_1(_root(tmp_path))["warnings"] if "record that was there" in line]


def test_a_missing_required_field_names_all_of_them(tmp_path):
    root = _root(tmp_path)
    with pytest.raises(instance_admin.InstanceAdminError) as excinfo:
        instance_admin.add_instance({"server_id": "LAB-1"}, data_dir=root, key=KEY)
    assert "db_type" in str(excinfo.value) and "ip" in str(excinfo.value)


def test_a_postgresql_record_without_its_database_is_refused_and_nothing_stands_in(tmp_path):
    """ORD 535 F02 (2026-12-14): the help said `database_name` was REQUIRED and, in the same breath, that without it
    the connection "falls back to service_name, or to the server_id" - a fallback the operator rules out. Neither
    half of the code does that: this command refuses the record, and a hand-written one is refused at connection
    (R50). The help now says so, and this holds both the refusal and the sentence."""
    root = _root(tmp_path)
    with pytest.raises(instance_admin.InstanceAdminError) as excinfo:
        instance_admin.add_instance(
            {"server_id": "LAB-PG", "db_type": "postgresql", "ip": "192.0.2.20", "port": 5432, "site": "LAB",
             "environment": "lab", "username": "monitor", "password": "x"},
            data_dir=root, key=KEY)
    assert "database_name" in str(excinfo.value)
    # P14 (a first-install run): the refusal itself still said "falls back to the server_id" after F02.
    assert "falls back" not in str(excinfo.value) and "nothing is taken in its place" in str(excinfo.value)
    assert _instances(root) == []
    assert "falls back" not in instance_admin.USAGE
    assert "nothing is taken in its place" in " ".join(instance_admin.USAGE.split())


def test_a_username_with_no_secret_at_all_is_refused(tmp_path):
    # The quiet failure this command exists to prevent: a target that resolves to no credential.
    root = _root(tmp_path)
    with pytest.raises(instance_admin.InstanceAdminError) as excinfo:
        instance_admin.add_instance(
            {"server_id": "LAB-1", "db_type": "sqlserver", "ip": "192.0.2.10", "site": "LAB", "environment": "lab", "username": "sa"},
            data_dir=root, key=KEY)
    assert "no credential" in str(excinfo.value)


def test_giving_both_a_password_and_a_ref_is_refused(tmp_path):
    root = _root(tmp_path)
    with pytest.raises(instance_admin.InstanceAdminError) as excinfo:
        instance_admin.add_instance(
            {"server_id": "LAB-1", "db_type": "sqlserver", "ip": "192.0.2.10", "site": "LAB", "environment": "lab",
             "username": "sa", "password": "x", "password_ref": "EXISTING"},
            data_dir=root, key=KEY)
    assert "not both" in str(excinfo.value)


def test_an_existing_ref_is_pointed_at_rather_than_re_stored(tmp_path):
    root = _root(tmp_path)
    answer = instance_admin.add_instance(
        machine({"server_id": "LAB-1", "db_type": "sqlserver", "ip": "192.0.2.10", "site": "LAB", "environment": "lab",
         "username": "sa", "password_ref": "SHARED_MONITOR_PW"}),
        data_dir=root, key=KEY)
    assert answer["password_stored_encrypted"] is False
    assert _credentials(root)[0]["credentials"][0]["password_ref"] == "SHARED_MONITOR_PW"
    assert not (root / "encrypted_secret_text.json").exists()


def test_a_password_with_no_passphrase_writes_nothing(tmp_path):
    # Half-writing here would leave a registered target with no value behind its credential -
    # exactly the state this command exists to prevent, arrived at by the command itself.
    root = _root(tmp_path)
    with pytest.raises(instance_admin.InstanceAdminError) as excinfo:
        instance_admin.add_instance(
            {"server_id": "LAB-1", "db_type": "sqlserver", "ip": "192.0.2.10", "site": "LAB", "environment": "lab",
             "username": "sa", "password": "x"},
            data_dir=root, key=None)
    assert "passphrase" in str(excinfo.value)
    assert _instances(root) == []
    # The refusal says "Nothing was written"; until 0.26.0 users.json already held the login.
    assert _credentials(root) == []


@pytest.mark.parametrize("field", ["note", "username"])
def test_a_value_no_file_can_hold_is_refused_before_the_first_file_is_written(tmp_path, field):
    """Half of a character is valid in a JSON request and in no UTF-8 file. It was found at the write: a half in the note
    left the secret and the login stored and the server not registered, and the answer was the codec's."""
    root = _root(tmp_path)
    before = {path.name: path.read_bytes() for path in root.iterdir()}
    request = machine({"server_id": "LAB-1", "db_type": "sqlserver", "ip": "192.0.2.10", "site": "LAB", "environment": "lab",
                       "username": "sa", "password": "x", field: "half \ud800"})

    with pytest.raises(instance_admin.InstanceAdminError, match="Nothing was written"):
        instance_admin.add_instance(request, data_dir=root, key=KEY)

    assert {path.name: path.read_bytes() for path in root.iterdir()} == before


def test_a_wrong_passphrase_refuses_rather_than_replacing_the_store(tmp_path):
    # Overwriting would lose every secret already in it, and the operator would not find out until
    # the next connection attempt.
    root = _root(tmp_path)
    instance_admin.add_instance(
        machine({"server_id": "LAB-1", "db_type": "sqlserver", "ip": "192.0.2.10", "site": "LAB", "environment": "lab",
         "username": "sa", "password": "first"}), data_dir=root, key=KEY)
    with pytest.raises(instance_admin.InstanceAdminError) as excinfo:
        instance_admin.add_instance(
            machine({"server_id": "LAB-2", "db_type": "sqlserver", "ip": "192.0.2.11", "site": "LAB", "environment": "lab",
             "username": "sa", "password": "second"}), data_dir=root, key="wrong-passphrase")
    assert "could not be opened" in str(excinfo.value)
    assert _secrets(root)["MSSQL_LAB_1_MONITOR"] == "first"
    # The secret is stored before the login is filed, so the refused one left no login behind.
    assert [group["server_id"] for group in _credentials(root)] == ["LAB-1"]


def test_a_second_target_keeps_the_first_one_s_secret(tmp_path):
    root = _root(tmp_path)
    instance_admin.add_instance(
        machine({"server_id": "LAB-1", "db_type": "sqlserver", "ip": "192.0.2.10", "site": "LAB", "environment": "lab",
         "username": "sa", "password": "one"}), data_dir=root, key=KEY)
    instance_admin.add_instance(
        machine({"server_id": "LAB-2", "db_type": "postgresql", "ip": "192.0.2.11", "site": "LAB", "environment": "lab",
         "db_name": "postgres", "username": "postgres", "password": "two"}),
        data_dir=root, key=KEY)
    secrets = _secrets(root)
    assert secrets["MSSQL_LAB_1_MONITOR"] == "one"
    assert secrets["PG_LAB_2_MONITOR"] == "two"
    assert len(_instances(root)) == 2


def test_an_engine_with_no_login_is_refused_and_an_inactive_one_writes_no_credential(tmp_path):
    # Until 2.2 a target with no login was registered, "reached with a credential configured elsewhere" - and
    # every connection to it then failed at the scan, not here. A database is reached with its default login, so
    # an active engine record states one (1.604, rules R59): refused, named, nothing written.
    from dbabrain.lib import instance_fields

    root = _root(tmp_path)
    request = machine({"server_id": "LAB-1", "db_type": "sqlserver", "ip": "192.0.2.10", "site": "LAB",
                       "environment": "lab"})
    del request["default_credential_name"]
    assert instance_fields.term("default_credential_name", request) == instance_fields.REQUIRED
    with pytest.raises(instance_admin.InstanceAdminError, match="default_credential_name"):
        instance_admin.add_instance(dict(request), data_dir=root, key=KEY)
    assert _instances(root) == [] and _credentials(root) == []

    # Switched off, it is kept for later with no login, and held to it when switched on.
    answer = instance_admin.add_instance({**request, "active": False}, data_dir=root, key=KEY)
    assert answer["credential_name"] == ""
    assert _credentials(root) == []
    assert "default_credential_name" not in _instances(root)[0]


def test_the_command_is_registered_and_listed():
    from dbabrain.common import cli, instance_admin

    assert hasattr(cli, "_instance_add_command")
    # Listed in the command index too: a command nobody can discover is a command nobody runs.
    assert "instance-add" in instance_admin.USAGE


# A second database login on a server, its default left alone (0.26.0 sheet §6 C8). Ten such logins
# on the estate - a monitor account beside the DBA's, an application user beside `sys` - had no
# command: registering the server again with the new login moved its default, and the only way
# back was a third call with the old one. `keep_default` files the login and touches nothing else.


def _registered(tmp_path):
    root = _root(tmp_path)
    instance_admin.add_instance(
        machine({"server_id": "LAB-1", "db_type": "sqlserver", "ip": "192.0.2.10", "site": "LAB", "environment": "lab", "port": 1433,
         "username": "monitor", "password": "first"}), data_dir=root, key=KEY)
    return root


def _second_login(**extra):
    request = {"server_id": "LAB-1", "db_type": "sqlserver", "ip": "192.0.2.10",
               "username": "dba", "password": "second", "credential_name": "MSSQL_LAB_1_DBA",
               "role": "dba", "keep_default": True}
    request.update(extra)
    return request


def test_a_second_login_is_filed_beside_the_default_which_stays_the_default(tmp_path):
    root = _registered(tmp_path)
    inventory_before = (root / "db_instances.json").read_bytes()

    answer = instance_admin.add_instance(_second_login(), data_dir=root, key=KEY)

    assert (root / "db_instances.json").read_bytes() == inventory_before
    assert _instances(root)[0]["default_credential_name"] == "MSSQL_LAB_1_MONITOR"
    logins = {item["credential_name"]: item for item in _credentials(root)[0]["credentials"]}
    assert set(logins) == {"MSSQL_LAB_1_MONITOR", "MSSQL_LAB_1_DBA"}
    assert logins["MSSQL_LAB_1_DBA"]["username"] == "dba"
    assert logins["MSSQL_LAB_1_DBA"]["role"] == "dba"
    assert _secrets(root)["MSSQL_LAB_1_DBA"] == "second"
    assert _secrets(root)["MSSQL_LAB_1_MONITOR"] == "first"
    assert answer["credential_name"] == "MSSQL_LAB_1_DBA"
    assert answer["replaced"] is False
    assert "db_instances.json" not in answer["files_written"]


def test_a_second_login_for_a_server_not_registered_is_refused(tmp_path):
    # There is no default to keep, and a login filed under a server_id nobody registered is one
    # nothing resolves to.
    root = _root(tmp_path)
    with pytest.raises(instance_admin.InstanceAdminError, match="Register it first"):
        instance_admin.add_instance(_second_login(), data_dir=root, key=KEY)
    assert _credentials(root) == []


@pytest.mark.parametrize("field, value", [("ip", "192.0.2.99"), ("db_type", "postgresql")])
def test_a_second_login_that_describes_another_server_is_refused(tmp_path, field, value):
    # A wrong server_id beside the right ip would file the login under the wrong machine.
    root = _registered(tmp_path)
    with pytest.raises(instance_admin.InstanceAdminError, match="does not describe LAB-1"):
        instance_admin.add_instance(_second_login(**{field: value}), data_dir=root, key=KEY)
    assert len(_credentials(root)[0]["credentials"]) == 1


def test_a_second_login_must_be_named_since_the_derived_name_is_the_default_s(tmp_path):
    root = _registered(tmp_path)
    request = _second_login()
    del request["credential_name"]
    with pytest.raises(instance_admin.InstanceAdminError, match="needs a credential_name"):
        instance_admin.add_instance(request, data_dir=root, key=KEY)
    assert _secrets(root)["MSSQL_LAB_1_MONITOR"] == "first"


def test_a_second_login_named_as_the_default_is_refused(tmp_path):
    root = _registered(tmp_path)
    with pytest.raises(instance_admin.InstanceAdminError, match="default login"):
        instance_admin.add_instance(
            _second_login(credential_name="MSSQL_LAB_1_MONITOR"), data_dir=root, key=KEY)
    assert _secrets(root)["MSSQL_LAB_1_MONITOR"] == "first"


def test_a_second_login_carrying_an_inventory_field_is_refused(tmp_path):
    # Nothing on the record changes on this path, so a port here would be silently dropped.
    root = _registered(tmp_path)
    with pytest.raises(instance_admin.InstanceAdminError, match="ignored: port"):
        instance_admin.add_instance(_second_login(port=1533), data_dir=root, key=KEY)


def test_a_second_login_with_no_username_is_refused(tmp_path):
    root = _registered(tmp_path)
    request = _second_login()
    del request["username"], request["password"]
    with pytest.raises(instance_admin.InstanceAdminError, match="names none"):
        instance_admin.add_instance(request, data_dir=root, key=KEY)


def test_an_existing_second_login_is_overwritten_only_with_replace(tmp_path):
    root = _registered(tmp_path)
    instance_admin.add_instance(_second_login(), data_dir=root, key=KEY)
    with pytest.raises(instance_admin.InstanceAdminError, match="Pass replace"):
        instance_admin.add_instance(_second_login(password="third"), data_dir=root, key=KEY)
    assert _secrets(root)["MSSQL_LAB_1_DBA"] == "second"

    answer = instance_admin.add_instance(
        _second_login(password="third", replace=True), data_dir=root, key=KEY)
    assert answer["replaced"] is True
    assert _secrets(root)["MSSQL_LAB_1_DBA"] == "third"
    assert len(_credentials(root)[0]["credentials"]) == 2


def test_keep_default_false_is_an_ordinary_registration_and_not_written_on_the_record(tmp_path):
    root = _root(tmp_path)
    instance_admin.add_instance(
        machine({"server_id": "LAB-1", "db_type": "sqlserver", "ip": "192.0.2.10", "site": "LAB", "environment": "lab", "keep_default": False}),
        data_dir=root, key=KEY)
    assert "keep_default" not in _instances(root)[0]


def test_the_command_says_a_login_was_added_not_that_the_server_was_registered(tmp_path, monkeypatch,
                                                                              capsys):
    # "registered LAB-1" for a call that registered nothing reads as the inventory having changed;
    # and with replace, "replaced LAB-1" as the server's record having been overwritten.
    from dbabrain.common import cli
    from dbabrain.lib import data_sources

    root = _registered(tmp_path)
    monkeypatch.setattr(data_sources, "DEFAULT_DATA_DIR", root)
    monkeypatch.delenv("DBABRAIN_SECRET_KEY", raising=False)
    cli._instance_add_command([json.dumps(_second_login()), "--key", KEY])
    message = json.loads(capsys.readouterr().out)["message"]
    assert message.startswith("added login MSSQL_LAB_1_DBA on LAB-1, beside its default")


def test_the_next_steps_read_the_same_on_powershell_and_a_missing_version_is_said(tmp_path):
    """ORD 535 P15 and P17 (a first-install run). `next` named the ref in single-quoted JSON with double quotes
    inside - PowerShell 5.1 drops them, so the first command after adding a server failed. And a record without
    major_version was collected with a guessed variant: the pre-17 checkpoint query on PostgreSQL 18. Now the answer
    says, when the record is written, that the version-split metrics wait for it."""
    root = _root(tmp_path)
    base = {"server_id": "LAB-PG", "db_type": "postgresql", "ip": "192.0.2.20", "port": 5432, "site": "LAB",
            "environment": "lab", "database_name": "postgres", "username": "monitor", "password": "x"}
    # An active record without its version is refused since 2.2 (1.604, rules R59); an inactive one is still
    # written, and the answer still says what waits for the version.
    answer = instance_admin.add_instance({**base, "active": False}, data_dir=root, key=KEY)
    assert not [step for step in answer["next"] if "'" in step and '"' in step]
    assert len(answer["warnings"]) == 1 and "major_version" in answer["warnings"][0]
    answer = instance_admin.add_instance(machine({**base, "major_version": 18, "active": True, "replace": True}), data_dir=root, key=KEY)
    assert answer["warnings"] == []


def test_the_help_reads_in_whole_groups():
    """ORD 535 P13 (a first-install run): the help cut a sentence ("... the same warnings apply here as in the")
    with the database_name block and ended it on the last line, and put the login fields under the host paragraph.
    The fields, the login, the changes and the host now read as groups, each sentence whole."""
    usage = instance_admin.USAGE
    assert "as in the\n" not in usage and "Three fields fail" not in usage
    assert usage.index("database_name  REQUIRED") < usage.index("The login") < usage.index("Changing what is there") \
        < usage.index('db_type "host"')
    assert "its password is asked for, not shown" in usage
