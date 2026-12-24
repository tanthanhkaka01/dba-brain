"""A full deploy uploads into folders no other login of the host can enter.

The bundle carries the inventory, the console's users, the encrypted secret store and the unencrypted SSH keys of
``data/ssh_keys``. On a host that never had dbabrain the folders were made by the upload itself, with the login's umask -
755 for most - and closed by the deploy's last step, once the image was loaded and the container verified. For those minutes
any login of the host could copy the keys.

So the command that makes the root makes ``data``, ``runtime`` and ``logs`` beside it and closes them, and only then does a
file leave this machine.
"""

import shlex
from pathlib import Path

import pytest

from dbabrain.control import deploy
from dbabrain.control.worker_prune import CLOSED_DIRS

ROOT = "/opt/tool root"


@pytest.fixture()
def host(monkeypatch, tmp_path):
    """What a deploy does to a host, in its order: ('run', command, sudo) and ('upload', folder)."""
    events: list[tuple] = []
    client = type("Client", (), {"close": lambda self: None})()
    sealed = {"is": False}

    def run(_client, command, *, sudo=False, **_kwargs):
        events.append(("run", command, sudo))
        return 0

    monkeypatch.setattr(deploy, "worker_connect", lambda *a, **k: client)
    monkeypatch.setattr(deploy, "ssh_run", run)
    monkeypatch.setattr(deploy, "ssh_capture", lambda *a, **k: (1, "", ""))
    monkeypatch.setattr(deploy, "sftp_put_tree", lambda _client, _local, remote: events.append(("upload", remote)))
    monkeypatch.setattr(deploy.sealed_worker, "is_sealed", lambda _client: sealed["is"])
    monkeypatch.setattr(deploy.sealed_tree, "sealed_compose", lambda text: text)
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / deploy.IMAGE_TAR_NAME).write_bytes(b"")
    (bundle / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")

    def copy() -> list[tuple]:
        deploy.copy_bundle(host="192.0.2.10", user="ops", password="made-up", remote_dir=ROOT, bundle=Path(bundle))
        return events

    return copy, sealed


def _before_the_upload(events: list[tuple]) -> list[list[str]]:
    """The simple commands root ran before the first file left, each as its words."""
    upload = next(number for number, event in enumerate(events) if event[0] == "upload")
    said = [event for event in events[:upload] if event[0] == "run"]
    assert all(sudo for _kind, _command, sudo in said), "a folder another login made is root's to close"
    return [shlex.split(part) for _kind, command, _sudo in said for part in command.split(" && ")]


def test_the_folders_of_a_first_deploy_are_closed_before_a_file_is_uploaded(host):
    copy, _sealed = host
    commands = _before_the_upload(copy())

    for name in ("data", "runtime", "logs"):
        folder = f"{ROOT}/{name}"
        made = [n for n, words in enumerate(commands) if words[0] == "mkdir" and folder in words]
        closed = [n for n, words in enumerate(commands) if words[:2] == ["chmod", "750"] and folder in words]
        assert made and closed and made[0] < closed[0], (name, commands)
    owned = next(n for n, words in enumerate(commands) if words[0] == "find")
    assert owned > max(n for n, words in enumerate(commands) if words[0] == "chmod"), \
        "the login that uploads owns what it uploads into"
    assert set(CLOSED_DIRS) == {"data", "runtime", "logs"}, "one list: what the last step closes is what the first closes"


def test_a_sealed_worker_is_given_no_clear_data_folder(host):
    copy, sealed = host
    sealed["is"] = True
    commands = _before_the_upload(copy())

    made = {word for words in commands if words[0] == "mkdir" for word in words}
    closed = {word for words in commands if words[:2] == ["chmod", "750"] for word in words}
    assert f"{ROOT}/data" not in made | closed, "its data/ is sealed; a clear one is what sealing took off the disk"
    assert {f"{ROOT}/runtime", f"{ROOT}/logs"} <= made & closed
