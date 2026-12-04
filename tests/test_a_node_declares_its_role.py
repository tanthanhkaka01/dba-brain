"""A node is the master or a worker by ``DBABRAIN_NODE_ROLE``; unset, it is the master (2.0.0).

A master may keep its files clear, for the DBA and DevOps who work on it by hand; a worker keeps
everything sealed (plan ``audits/20261202_plan_worker_sealed_at_rest.md``). Which one a process is
was read from ``DBABRAIN_NODE_ROLE`` in two places with two guesses: ``master`` in the configuration,
``worker`` in the Telegram processor. Now one reader answers for all, and unset means ``master`` -
the operator, 2026-12-02: *if it is not declared, master as before* (it was required for a few hours
that day). A worker declares ``worker`` in its compose file. A word that is not a role is refused:
a typo must not make a worker the master without a word.
"""

from __future__ import annotations

import pytest

from dbabrain.lib import node_role
from dbabrain.lib.errors import ConfigError


@pytest.mark.parametrize("raw, role", [("master", "master"), ("worker", "worker"), (" Worker ", "worker")])
def test_a_declared_role_is_read_as_declared(raw, role):
    assert node_role.declared_node_role({"DBABRAIN_NODE_ROLE": raw}) == role


def test_a_process_with_no_role_is_the_master_as_before():
    assert node_role.declared_node_role({}) == "master"
    assert node_role.declared_node_role({"DBABRAIN_NODE_ROLE": "  "}) == "master"


def test_a_word_that_is_not_a_role_is_refused_not_read_as_master():
    with pytest.raises(node_role.NodeRoleNotDeclared, match="'both'") as caught:
        node_role.declared_node_role({"DBABRAIN_NODE_ROLE": "both"})
    assert isinstance(caught.value, ConfigError), "a configuration fault, answered as one"


def test_reading_the_configuration_with_no_role_declared_is_the_master(monkeypatch, tmp_path):
    from dbabrain.lib.config import load_config

    monkeypatch.delenv("DBABRAIN_NODE_ROLE", raising=False)
    (tmp_path / "config.json").write_text('{"timezone": "UTC"}', encoding="utf-8")

    assert load_config(tmp_path / "config.json").node_role == "master"


def test_the_telegram_processor_no_longer_assumes_a_worker(monkeypatch):
    from dbabrain.telegram.command_permissions import _resolve_node_role

    monkeypatch.delenv("DBABRAIN_NODE_ROLE", raising=False)
    assert _resolve_node_role() == "master"
    monkeypatch.setenv("DBABRAIN_NODE_ROLE", "worker")
    assert _resolve_node_role() == "worker"


def test_a_control_command_given_a_wrong_role_says_so_and_never_that_there_is_no_worker(tmp_path, monkeypatch):
    """`worker-run` answered "no worker node in config.json" when the role failed the
    configuration (2026-12-02): the readers took the refused configuration for a missing one."""
    from dbabrain.control import _support

    monkeypatch.setenv("DBABRAIN_NODE_ROLE", "both")
    config = tmp_path / "config.json"
    config.write_text('{"timezone": "UTC", "worker": [{"host": "192.0.2.10", "user": "dev"}]}', encoding="utf-8")

    for reader in (_support.default_worker_host, _support.default_worker_user,
                   _support.default_worker_password_ref):
        with pytest.raises(SystemExit, match="DBABRAIN_NODE_ROLE must be master or worker"):
            reader(config)
    with pytest.raises(SystemExit, match="DBABRAIN_NODE_ROLE must be master or worker"):
        _support.worker_key_login("192.0.2.10", config)

    monkeypatch.delenv("DBABRAIN_NODE_ROLE")
    assert _support.default_worker_host(config) == "192.0.2.10"
    assert _support.default_worker_host(tmp_path / "absent.json") is None
