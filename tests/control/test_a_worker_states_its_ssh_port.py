"""A worker states the SSH port the control app reaches it on (2.2.0).

A worker in WSL on a Windows host listens beside Windows' own OpenSSH, which holds 22: the ORD 535
plan put its sshd on 2222, and with only `--port` (default 22) every control command had to be
given the port by hand - one forgotten flag and the command logs into Windows instead. So
`worker[].port` in config.json is read like `worker[].user`; an explicit `--port` still wins, and a
port that is not one is refused by name rather than read as "no worker".
"""

from __future__ import annotations

import argparse
import json

import pytest


def _config(tmp_path, monkeypatch, *workers):
    monkeypatch.delenv("DBABRAIN_NODE_ROLE", raising=False)
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"timezone": "UTC", "worker": list(workers)}), encoding="utf-8")
    return path


def test_a_worker_that_states_a_port_is_reached_on_it(tmp_path, monkeypatch):
    from dbabrain.control import _support

    config = _config(tmp_path, monkeypatch, {"host": "192.0.2.10", "user": "dev", "port": 2222})
    assert _support.worker_port("192.0.2.10", config) == 2222


def test_a_worker_that_states_none_is_reached_on_22(tmp_path, monkeypatch):
    from dbabrain.control import _support

    config = _config(tmp_path, monkeypatch, {"host": "192.0.2.10", "user": "dev"})
    assert _support.worker_port("192.0.2.10", config) == 22
    assert _support.worker_port("192.0.2.99", config) == 22, "a host that is no configured worker"


def test_the_port_is_the_one_of_the_worker_the_command_reaches(tmp_path, monkeypatch):
    from dbabrain.control import _support

    config = _config(tmp_path, monkeypatch, {"host": "192.0.2.10", "user": "dev"},
                     {"host": "192.0.2.20", "user": "dev", "port": 2222})
    assert _support.worker_port("192.0.2.20", config) == 2222
    assert _support.worker_port("192.0.2.10", config) == 22


@pytest.mark.parametrize("bad", ["ssh", 0, 70000, True, "22x"])
def test_a_port_that_is_not_one_is_refused_by_name_not_read_as_no_worker(tmp_path, monkeypatch, bad):
    from dbabrain.control import _support

    config = _config(tmp_path, monkeypatch, {"node_id": "wsl-worker", "host": "192.0.2.10", "port": bad})
    with pytest.raises(SystemExit, match="'wsl-worker': port must be a number 1-65535"):
        _support.default_worker_host(config)


def test_the_control_cli_takes_the_workers_port_unless_given_one(monkeypatch):
    from dbabrain.control import cli

    monkeypatch.setattr(cli, "default_worker_host", lambda *a, **k: "192.0.2.20")
    monkeypatch.setattr(cli, "worker_port", lambda host, *a, **k: {"192.0.2.20": 2222}.get(host, 22))
    parser = argparse.ArgumentParser()
    cli._add_target(parser, require_user=False)

    unset = parser.parse_args(["--user", "dev"])
    assert unset.port is None
    assert cli._resolve_host(unset) == "192.0.2.20" and unset.port == 2222

    given = parser.parse_args(["--user", "dev", "--port", "2200"])
    cli._resolve_host(given)
    assert given.port == 2200, "an explicit --port wins"
