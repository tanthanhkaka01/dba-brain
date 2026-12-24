"""`/spbot_create_db_docker` builds a lab from a password of its own, never from one the node holds for something else.

The command writes the password a ref names into the lab's `.env`, on the host it is told. In a chat it is asked by anybody
at its level, for a machine of theirs if they like: with the ref of any stored login that login was on their machine, and
with `DBABRAIN_SECRET_KEY` for a ref - it stands in the environment of every command the daemon starts - the passphrase of
the whole store. With *recreate* a stored login was replaced by what they typed, and a lab of the node taken down with its
volumes: the node's own runtime store is one of them, made by this very command.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from dbabrain.lib import docker_db_registry as registry
from dbabrain.lib import secret_text
from dbabrain.sre import cli
from dbabrain.transport import common_cli

KEY = "a passphrase for this test only"
THEIRS = "203.0.113.66"
HELD = {"PROD_ERP_SA": "a-production-login", "LAB01_PASSWORD": "the-labs-own"}


@pytest.fixture
def node(tmp_path, monkeypatch):
    """A node that holds two passwords, a lab of its own, and its runtime store as another."""
    data = tmp_path / "data"
    data.mkdir()
    (data / "encrypted_secret_text.json").write_text(
        json.dumps(secret_text.encrypt_secret_text(HELD, KEY, iterations=1000)), encoding="utf-8")
    labs = [{"id": "LAB01", "db_type": "postgres", "host": "192.0.2.15", "worker_host": "192.0.2.15", "port": 5436,
             "password_ref": "LAB01_PASSWORD"},
            {"id": "OWN_STORE", "db_type": "postgres", "host": "192.0.2.15", "worker_host": "192.0.2.15", "port": 5433,
             "password_ref": "OWN_STORE_PASSWORD"}]
    (data / registry.REGISTRY_FILENAME).write_text(json.dumps({registry.REGISTRY_ROOT_KEY: labs}), encoding="utf-8")
    monkeypatch.setenv(secret_text.SECRET_KEY_ENV_VAR, KEY)
    monkeypatch.setattr(cli, "_resolve_data_dir", lambda *_a: str(data))
    monkeypatch.setattr(cli.lab_folders, "load", lambda _d: SimpleNamespace(containers_dir="/opt/labs", backup_mount=""))
    store = SimpleNamespace(backend="postgresql", postgresql=SimpleNamespace(host="192.0.2.15", port=5433))
    monkeypatch.setattr("dbabrain.lib.config.load_config", lambda _p: SimpleNamespace(store=store))
    asked: list[dict] = []
    monkeypatch.setattr(common_cli, "run", lambda _command, request, **_kw: asked.append(request) or {
        "status": "created", "worker_host": request.get("worker_host") or THEIRS, "compose_path": "/opt/labs/x"})
    monkeypatch.setattr(cli, "_remote_login", lambda args, **_kw: {"host": args.remote_host})
    node = SimpleNamespace(data=data, asked=asked)
    node.held = lambda: secret_text.load_secret_text(data, key=KEY)
    return node


def _ask(node, *flags, name="lab01", host="", chat=True):
    argv = ["create-db-docker", "--name", name, "--engine", "postgres", "--version", "18", "--host-port", "5436",
            *(["--stored-login-of-its-host"] if chat else []),
            *(["--remote-host", host, "--remote-user", "root"] if host else ["--worker-host", "192.0.2.15"]), *flags]
    return cli._handle_create_db_docker(cli.build_parser().parse_args(argv), None)


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    for name in ("log_function_call", "log_function_error", "log_event"):
        monkeypatch.setattr(cli, name, lambda *_a, **_k: None)


@pytest.mark.parametrize("ref, said", [
    ("PROD_ERP_SA", "already holds, and not mine's own"),
    ("LAB01_PASSWORD", "already holds, and not mine's own"),
    ("DBABRAIN_SECRET_KEY", "one of this node's own keys"),
    ("PATH", "no password is stored under PATH"),
])
def test_a_password_the_node_holds_is_not_sent_to_a_machine_named_in_a_chat(node, capsys, ref, said):
    assert _ask(node, "--password-ref", ref, name="mine", host=THEIRS) == 1

    assert said in capsys.readouterr().err and node.asked == [], "refused before anything is sent"


def test_a_labs_own_password_does_not_follow_its_name_to_another_host(node, capsys):
    assert _ask(node, "--password-ref", "LAB01_PASSWORD", host=THEIRS) == 1

    assert "not lab01's own there" in capsys.readouterr().err and node.asked == []


@pytest.mark.parametrize("name, host, ref, said", [
    ("lab01", "", "PROD_ERP_SA", "neither sent nor replaced"),
    ("mine", THEIRS, "PROD_ERP_SA", "no record of a lab mine"),
    ("mine", THEIRS, "LAB01_PASSWORD", "no record of a lab mine")])
def test_a_stored_password_is_not_replaced_by_one_typed_for_another_lab(node, capsys, monkeypatch, name, host, ref, said):
    monkeypatch.setenv("NEW_PW", "typed-in-the-chat")

    assert _ask(node, "--password-ref", ref, "--password-text-env", "NEW_PW", "--force", "--overwrite-secret",
                name=name, host=host) == 1

    assert said in capsys.readouterr().err
    assert node.asked == [] and node.held() == HELD


@pytest.mark.parametrize("chat", [True, False])
def test_the_nodes_own_store_is_never_recreated_whoever_asks(node, capsys, monkeypatch, chat):
    monkeypatch.setenv("NEW_PW", "typed-in-the-chat")

    assert _ask(node, "--password-ref", "OWN_STORE_PASSWORD", "--password-text-env", "NEW_PW", "--force",
                name="own_store", chat=chat) == 1

    assert "holds this node's own runtime store" in capsys.readouterr().err and node.asked == []


def test_a_lab_is_recreated_where_it_runs_and_not_by_its_name_elsewhere(node, capsys, monkeypatch):
    monkeypatch.setenv("NEW_PW", "typed-in-the-chat")

    assert _ask(node, "--password-ref", "NEW_REF", "--password-text-env", "NEW_PW", "--force", host=THEIRS) == 1

    assert "a lab on another host" in capsys.readouterr().err and node.asked == []


def test_a_lab_is_built_again_with_its_own_password_and_a_new_one_with_what_was_typed(node, monkeypatch):
    assert _ask(node, "--password-ref", "LAB01_PASSWORD", "--force", "--no-register") == 0
    monkeypatch.setenv("NEW_PW", "typed-in-the-chat")
    assert _ask(node, "--password-ref", "MINE_PASSWORD", "--password-text-env", "NEW_PW", "--no-register", name="mine",
                host=THEIRS) == 0

    assert [request["password"] for request in node.asked] == ["the-labs-own", "typed-in-the-chat"]
    assert node.held() == {**HELD, "MINE_PASSWORD": "typed-in-the-chat"}


def test_an_operator_at_a_shell_still_names_any_stored_password(node):
    """Who holds the node's passphrase may read the store: nothing is kept from them. Its own keys are no password at all."""
    assert _ask(node, "--password-ref", "PROD_ERP_SA", "--no-register", name="mine", host=THEIRS, chat=False) == 0
    assert _ask(node, "--password-ref", "DBABRAIN_SECRET_KEY", name="mine", host=THEIRS, chat=False) == 1

    assert [request["password"] for request in node.asked] == ["a-production-login"]
