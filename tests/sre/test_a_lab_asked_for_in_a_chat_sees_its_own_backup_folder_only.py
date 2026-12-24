"""Whoever asks for a lab in a chat holds its superuser: they typed the password. What is mounted into it is theirs to read
and write, so it is the lab's own backup folder and never the host's.

Every lab of a host keeps its backups below one folder, and a restore stages another server's there, decrypted and open to
every reader. A lab with that folder mounted whole reads them: `RESTORE ... FROM DISK`, `COPY ... FROM PROGRAM`. And the
name is chosen by whoever asks: one that is the folder of a restore, or of somebody's backups, gives that folder instead.
"""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest
from conftest import whole

from dbabrain.common.docker_db import compose, provisioner
from dbabrain.lib import docker_db_registry as registry
from dbabrain.lib import lab_folders, model_rules, secret_text
from dbabrain.lib.docker_db_spec import DockerDbSpec
from dbabrain.sre import cli
from dbabrain.transport import common_cli

KEY = "a passphrase for this test only"
MOUNT = "/opt/labs/backup"
LABS = [("postgres", "single"), ("postgres", "ha-lab"), ("mssql", "single"), ("mssql", "ha-lab"), ("oracle", "single"),
        ("oracle", "ha-lab"), ("oracle-xe", "single"), ("mysql", "single")]


def _spec(engine="postgres", mode="single", name="mine", own=True, **facts):
    return DockerDbSpec(name=name, engine=engine, version="18", mode=mode, replicas=1, host_port=5499,
                        password_env="MINE_PASSWORD", backup_mount=MOUNT, own_backup_folder=own, **facts)


def _mounted(spec) -> set[str]:
    """Every host path the compose file binds into a container of the database, but for the lab's own files beside it.
    The log shipper of the Oracle pair is a container of its own: it holds the Docker socket, and no database."""
    plan = compose.build_plan(spec, containers_dir="/opt/labs/containers", password="pw", worker_host="", dry_run=False)
    text = next(one.content for one in plan.files if one.relpath == "docker-compose.yml")
    databases = text.split("container_name: mine-shipper")[0]
    return set(re.findall(r'^\s*- "?(/[^":]+):', databases, re.MULTILINE))


@pytest.mark.parametrize("engine, mode", LABS)
def test_the_compose_file_of_every_engine_mounts_the_labs_own_folder_and_nothing_beside_it(engine, mode):
    assert _mounted(_spec(engine, mode)) == {f"{MOUNT}/mine"}


@pytest.mark.parametrize("engine, mode", LABS)
def test_a_lab_built_at_a_shell_keeps_the_whole_mount(engine, mode):
    """A restore into it stages beside its folder, and whoever has the shell has the host."""
    stage = {"/opt/db_ops/mssql_restore_stage"} if (engine, mode) == ("mssql", "ha-lab") else set()
    assert _mounted(_spec(engine, mode, own=False)) == {MOUNT} | stage


# ------------------------------------------------------------------------------------- the host, when it is built


class _Host:
    def __init__(self, held=()):
        self.held, self.made = set(held), []

    def exists(self, path):
        return False

    def holds_anything(self, path):
        return path in self.held

    def mkdirs(self, path):
        self.made.append(path)

    def write_text(self, path, content, *, mode=None):
        pass

    def rmtree(self, path):
        pass


def _provision(host, spec, monkeypatch, **options):
    monkeypatch.setattr(provisioner, "check_image_exists", lambda *a, **k: None)
    stopped = SimpleNamespace(returncode=1, stdout="", stderr="")
    return provisioner.provision(spec, password="pw", containers_dir="/opt/labs/containers", fs=host,
                                 runner=lambda *a, **k: stopped, **options)


def test_a_name_whose_folder_already_holds_something_is_refused_before_anything_is_made(monkeypatch):
    host = _Host(held={f"{MOUNT}/mine"})
    with pytest.raises(provisioner.ProvisionError, match="already holds files that are not this lab's"):
        _provision(host, _spec(), monkeypatch)
    assert host.made == []


def test_the_folder_made_on_the_host_is_the_labs_own(monkeypatch):
    host = _Host()
    with pytest.raises(provisioner.ProvisionError, match="docker compose up"):
        _provision(host, _spec(), monkeypatch)       # the container is not started here: the folder comes before it
    assert f"{MOUNT}/mine" in host.made and MOUNT not in host.made


@pytest.mark.parametrize("held, said", [([], False), (["FULL"], True)])
def test_a_folder_on_a_remote_host_is_looked_into(held, said):
    from dbabrain.common.docker_db.remote_host import RemoteUbuntuHost

    host = RemoteUbuntuHost.__new__(RemoteUbuntuHost)
    host._session = SimpleNamespace(sftp=lambda: SimpleNamespace(listdir=lambda _path: held))
    assert host.holds_anything("/x") is said


@pytest.mark.parametrize("error, said", [(FileNotFoundError(), False), (PermissionError(), True)])
def test_a_folder_that_may_not_be_listed_is_somebodys_and_one_that_is_not_there_is_nobodys(error, said):
    from dbabrain.common.docker_db.remote_host import RemoteUbuntuHost

    def listdir(_path):
        raise error
    host = RemoteUbuntuHost.__new__(RemoteUbuntuHost)
    host._session = SimpleNamespace(sftp=lambda: SimpleNamespace(listdir=listdir))
    assert host.holds_anything("/x") is said


# ----------------------------------------------------------------------------------------- the command of the chat


@pytest.fixture
def node(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (data / "encrypted_secret_text.json").write_text(
        json.dumps(secret_text.encrypt_secret_text({"LAB01_PASSWORD": "the-labs-own"}, KEY, iterations=1000)), encoding="utf-8")
    (data / registry.REGISTRY_FILENAME).write_text(json.dumps({registry.REGISTRY_ROOT_KEY: [
        {"id": "LAB01", "db_type": "postgres", "host": "192.0.2.15", "worker_host": "192.0.2.15", "port": 5436,
         "password_ref": "LAB01_PASSWORD"}]}), encoding="utf-8")
    (data / "restore_config.json").write_text(json.dumps({"backup_restore": {
        "backups": [whole("backup_entry", {"backup_dir": f"{MOUNT}/lab01", "cleanup_retention": {"default": 86400}})],
        "restores": [whole("restore_entry", {"id": 9, "target_backup_dir": f"{MOUNT}/restore_from_erp"}),
                     whole("restore_entry", {"id": 10, "target_backup_dir": f"{MOUNT}/IMPORT/erp"})]}}), encoding="utf-8")
    monkeypatch.setenv(secret_text.SECRET_KEY_ENV_VAR, KEY)
    monkeypatch.setenv("NEW_PW", "typed-in-the-chat")
    monkeypatch.setattr(cli, "_resolve_data_dir", lambda *_a: str(data))
    monkeypatch.setattr(cli.lab_folders, "load", lambda _d: lab_folders.LabFolders("/opt/labs/containers", MOUNT))
    store = SimpleNamespace(backend="sqlite", postgresql=None)
    monkeypatch.setattr("dbabrain.lib.config.load_config", lambda _p: SimpleNamespace(store=store))
    for name in ("log_function_call", "log_function_error", "log_event"):
        monkeypatch.setattr(cli, name, lambda *_a, **_k: None)
    asked: list[dict] = []
    monkeypatch.setattr(common_cli, "run", lambda _command, request, **_kw: asked.append(request) or {
        "status": "created", "worker_host": "192.0.2.15", "compose_path": "/opt/labs/x"})
    return asked


def _ask(*flags, name="mine", chat=True, engine="mssql"):
    argv = ["create-db-docker", "--name", name, "--engine", engine, "--version", "18", "--host-port", "5499", "--worker-host",
            "192.0.2.15", "--no-register", *(["--stored-login-of-its-host"] if chat else []), *flags]
    if "--password-ref" not in flags:
        argv += ["--password-ref", "MINE_PASSWORD", "--password-text-env", "NEW_PW"]
    return cli._handle_create_db_docker(cli.build_parser().parse_args(argv), None)


@pytest.mark.parametrize("chat", [True, False])
def test_a_lab_asked_for_in_a_chat_is_asked_for_with_its_own_folder_and_one_at_a_shell_is_not(node, chat):
    assert _ask(chat=chat) == 0
    assert node[0]["backup_mount"] == MOUNT and node[0]["own_backup_folder"] is chat


@pytest.mark.parametrize("chat, mounted", [(True, f"{MOUNT}/mine"), (False, MOUNT)])
def test_the_request_the_chat_makes_is_the_lab_common_builds(node, chat, mounted):
    """The two halves joined: what sre asks for is read by the command that builds, as its request declares it."""
    from dbabrain.common import cli_docker_db

    assert _ask(chat=chat) == 0
    request = {**node[0], "dry_run": True}
    assert model_rules.problems("input_create_db_docker", request) == []
    assert f'"{mounted}:{mounted}"' in cli_docker_db._create(request)["plan_text"]


@pytest.mark.parametrize("name", ["restore_from_erp", "IMPORT", "lab01"])
def test_a_name_that_is_the_folder_of_a_backup_or_a_restore_is_refused_though_it_is_empty_now(node, capsys, name):
    """It is cleared after a restore and filled by the next one, so what the host shows today does not say."""
    assert _ask(name=name) == 1
    assert "a backup or a restore of this node uses" in capsys.readouterr().err and node == []


def test_a_lab_built_again_keeps_the_folder_its_own_backups_go_to(node):
    assert _ask("--password-ref", "LAB01_PASSWORD", "--force", name="lab01") == 0
    assert node[0]["force"] is True


def test_recreate_needs_this_nodes_own_record_of_the_lab_on_that_host(node, capsys):
    """*Recreate* takes a folder of that name down with its volumes: a stack made by hand has one too."""
    assert _ask("--force", name="handmade") == 1
    assert "this node has no record of a lab handmade on 192.0.2.15" in capsys.readouterr().err and node == []


def test_at_a_shell_a_lab_without_a_record_is_still_built_again(node):
    assert _ask("--force", name="handmade", chat=False) == 0
    assert node[0]["force"] is True
