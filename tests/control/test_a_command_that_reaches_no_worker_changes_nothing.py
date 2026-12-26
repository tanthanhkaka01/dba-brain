"""What the master's commands say, and leave alone, when the machine they need is not there.

Each of them ends in a change here - the inventory merged, a bundle written - after something elsewhere answered. The
order is what is held: nothing of the master's is touched before the answer is whole.
"""

import json

import pytest

from dbabrain.control import deploy, inventory, worker_exec


def _down(*_args, **_kwargs):
    raise SystemExit("SSH to 192.0.2.115 failed: the host does not answer")


def test_the_inventory_is_as_it_was_when_the_worker_is_down(tmp_path, monkeypatch):
    kept = tmp_path / "database-inventory.json"
    kept.write_text(json.dumps({"servers": [{"server_id": "S1"}]}), encoding="utf-8")
    monkeypatch.setattr(inventory, "resolve_password", lambda *_a, **_k: "p")
    monkeypatch.setattr(inventory, "ssh_connect", _down)

    with pytest.raises(SystemExit, match="does not answer"):
        inventory.run_inventory_health(host="192.0.2.115", user="u", password=None, inventory=kept, snapshot_dir=tmp_path / "s")

    assert json.loads(kept.read_text(encoding="utf-8")) == {"servers": [{"server_id": "S1"}]}


def test_a_build_with_no_docker_here_says_so_before_it_empties_the_last_bundle(tmp_path, monkeypatch):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "image.tar").write_bytes(b"the last build")
    monkeypatch.setattr(deploy, "BUNDLE_DIR", bundle)
    monkeypatch.setattr("dbabrain.control._support.shutil.which", lambda _name: None)

    with pytest.raises(SystemExit, match="docker not found"):
        deploy.build_image()

    assert (bundle / "image.tar").read_bytes() == b"the last build"


def test_a_build_that_fails_a_step_assembles_no_bundle(tmp_path, monkeypatch):
    root = tmp_path / "root"
    (root / "data").mkdir(parents=True)
    (root / "data" / "encrypted_secret_text.json").write_text("{}", encoding="utf-8")
    (root / "docker-compose.runtime.yml").write_text("services: {}", encoding="utf-8")
    monkeypatch.setattr(deploy, "BUNDLE_DIR", tmp_path / "bundle")
    monkeypatch.setattr(deploy, "DBABRAIN_ROOT", root)
    monkeypatch.setattr(deploy, "require_docker", lambda: None)
    ran = []

    def failing(command, **_kwargs):
        ran.append(command[1])
        raise SystemExit("docker build exited 1: failed to solve: process pip install did not complete")

    monkeypatch.setattr(deploy, "run_local", failing)

    with pytest.raises(SystemExit, match="docker build exited 1"):
        deploy.build_image()

    assert ran == ["build"] and list((tmp_path / "bundle").iterdir()) == []


def test_a_command_for_a_worker_that_is_down_ends_with_what_ssh_said(monkeypatch):
    monkeypatch.setattr(worker_exec, "ssh_connect", _down)

    with pytest.raises(SystemExit, match="does not answer"):
        worker_exec.run_worker_command(host="192.0.2.115", user="u", password="p", command="true")
