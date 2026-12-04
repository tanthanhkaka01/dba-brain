"""On a worker the passphrase is held by the daemon alone; everything else asks its broker (2.0.0).

The worker's daemon used to write the passphrase into its own environment and so into every
child's: the scheduled apps, the web console, the MCP connector and every ``common.cli`` call they
started - so ``/proc/<pid>/environ`` of any of them, readable by root and through ``docker exec``,
gave it away for as long as the node ran (plan ``audits/20261202_plan_worker_sealed_at_rest.md``,
1.4, E1-E5 and E10). The operator, 2026-12-02: *the environment too - no key exposed on the worker*.

Now ``DBABRAIN_SECRET_SOCKET`` names a Unix socket the unlocked daemon listens on. A child gets a
stand-in from ``resolve_key`` instead of a passphrase, and sealing or opening an envelope with the
stand-in is the daemon's work. The tests here hold each half to that, and the last one holds the
tree to it: nothing but ``lib.secret_text`` reads the passphrase out of the environment, or a node
with a broker would find nothing there and stop.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from dbabrain.jobs import secret_broker as server
from dbabrain.lib import errors, secret_broker, secret_text

PASSPHRASE = "pass phrase with 'quotes' and $dollars #1"
SOCKET = "/run/dbabrain/broker.sock"


@pytest.fixture
def broker(monkeypatch):
    """The broker's client answered by the daemon's own `answer`, without a socket."""
    asked: list[dict] = []

    def ask(request, **_kwargs):
        asked.append(request)
        reply = server.answer(json.loads(json.dumps(request)), PASSPHRASE)
        if not reply["ok"]:
            raise errors.InvalidConfig(reply["error"])
        return reply

    monkeypatch.setenv("DBABRAIN_SECRET_SOCKET", SOCKET)
    monkeypatch.setattr(secret_broker, "ask", ask)
    return asked


# --------------------------------------------------------------------------- #
# A child: the stand-in, never the passphrase
# --------------------------------------------------------------------------- #
def test_a_child_on_a_node_with_a_broker_resolves_the_stand_in_not_a_passphrase(monkeypatch):
    monkeypatch.setenv("DBABRAIN_SECRET_SOCKET", SOCKET)

    assert secret_text.resolve_key() == secret_broker.BROKER_KEY
    assert secret_text.passphrase_in_process() == ""


def test_without_a_broker_nothing_changes(monkeypatch):
    """A master, which may run clear: the environment's passphrase, or nothing."""
    assert secret_text.resolve_key() == ""
    monkeypatch.setenv("DBABRAIN_SECRET_KEY", PASSPHRASE)
    assert secret_text.resolve_key() == PASSPHRASE


def test_the_store_opens_and_is_written_through_the_broker(tmp_path, broker):
    store = tmp_path / secret_text.ENCRYPTED_SECRET_TEXT_FILENAME
    store.write_text(json.dumps(secret_text.encrypt_secret_text({"DB_A": "a-pw"}, PASSPHRASE, iterations=1000)),
                     encoding="utf-8")

    assert secret_text.load_secret_text(tmp_path) == {"DB_A": "a-pw"}
    assert secret_text.set_secret_text(tmp_path, "DB_B", "b-pw") is True

    assert secret_text.decrypt_secret_text(json.loads(store.read_text(encoding="utf-8")), PASSPHRASE) == \
        {"DB_A": "a-pw", "DB_B": "b-pw"}, "sealed with the daemon's passphrase, not the stand-in"
    assert [request["op"] for request in broker] == ["decrypt", "decrypt", "encrypt"]
    assert PASSPHRASE not in json.dumps(broker), "no request carries the passphrase"


def test_a_key_is_never_derived_from_the_stand_in():
    """A store sealed with the stand-in's text would open nowhere - refused at the derivation."""
    with pytest.raises(errors.Refused, match="stand-in"):
        secret_text._derive_fernet_key(secret_broker.BROKER_KEY, b"0" * 16, 1000)


def test_a_cli_given_a_key_on_a_broker_node_holds_it_and_exports_nothing(monkeypatch):
    monkeypatch.setenv("DBABRAIN_SECRET_SOCKET", SOCKET)

    secret_text.set_key_env(PASSPHRASE)

    assert "DBABRAIN_SECRET_KEY" not in __import__("os").environ
    assert secret_text.resolve_key() == PASSPHRASE


def test_holding_the_key_takes_it_out_of_the_environment(monkeypatch):
    monkeypatch.setenv("DBABRAIN_SECRET_KEY", PASSPHRASE)

    secret_text.hold_key(PASSPHRASE)

    assert "DBABRAIN_SECRET_KEY" not in __import__("os").environ
    assert secret_text.passphrase_in_process() == PASSPHRASE


def test_a_broker_that_does_not_answer_says_the_daemon_is_locked(monkeypatch, tmp_path):
    monkeypatch.setenv("DBABRAIN_SECRET_SOCKET", str(tmp_path / "absent.sock"))

    with pytest.raises(errors.NotConfigured, match="locked or not running|no Unix sockets"):
        secret_broker.ask({"op": "ping"})


# --------------------------------------------------------------------------- #
# The daemon: what it answers
# --------------------------------------------------------------------------- #
def test_the_broker_opens_and_seals_and_never_answers_the_passphrase():
    sealed = server.answer({"op": "encrypt", "secrets": {"R": "v"}, "iterations": 1000}, PASSPHRASE)
    opened = server.answer({"op": "decrypt", "envelope": sealed["envelope"]}, PASSPHRASE)

    assert opened == {"ok": True, "secrets": {"R": "v"}}
    for op in ("key", "passphrase", "get", ""):
        reply = server.answer({"op": op}, PASSPHRASE)
        assert reply["ok"] is False and PASSPHRASE not in json.dumps(reply)


def test_an_envelope_sealed_with_another_passphrase_is_refused_as_such():
    other = secret_text.encrypt_secret_text({"R": "v"}, "another", iterations=1000)

    reply = server.answer({"op": "decrypt", "envelope": other}, PASSPHRASE)

    assert reply["ok"] is False and "wrong key" in reply["error"]


@pytest.mark.skipif(sys.platform == "win32", reason="a Unix socket - the worker is Linux, as is ci")
def test_over_a_real_socket_a_child_opens_an_envelope(tmp_path, monkeypatch):
    path = tmp_path / "run" / "broker.sock"
    running = server.SecretBroker(path, PASSPHRASE).start()
    try:
        assert (path.stat().st_mode & 0o777) == 0o600
        monkeypatch.setenv("DBABRAIN_SECRET_SOCKET", str(path))
        envelope = secret_text.encrypt_secret_text({"R": "v"}, secret_text.resolve_key(), iterations=1000)
        assert secret_text.decrypt_secret_text(envelope, PASSPHRASE) == {"R": "v"}
        assert secret_text.decrypt_secret_text(envelope, secret_text.resolve_key()) == {"R": "v"}
    finally:
        running.stop()
    assert not path.exists(), "the socket goes with the daemon"


def test_a_stale_path_that_is_not_a_socket_is_never_removed(tmp_path):
    someone = tmp_path / "broker.sock"
    someone.write_text("a file", encoding="utf-8")

    with pytest.raises(errors.InvalidConfig, match="not a socket"):
        server.remove_stale(someone)
    assert someone.exists()


# --------------------------------------------------------------------------- #
# The tree: one reader of the passphrase variable
# --------------------------------------------------------------------------- #
READS_THE_VARIABLE = re.compile(
    r"""os\.(?:environ\.get|getenv)\(\s*(?:["']DBABRAIN_SECRET_KEY["']|[\w.]*SECRET_KEY_ENV_VAR)"""
    r"""|os\.environ\[\s*(?:["']DBABRAIN_SECRET_KEY["']|[\w.]*SECRET_KEY_ENV_VAR)\s*\](?!\s*=(?!=))""")


def test_only_secret_text_reads_the_passphrase_out_of_the_environment():
    package = Path(__file__).resolve().parents[1] / "dbabrain"
    readers = sorted(
        str(path.relative_to(package.parent)).replace("\\", "/")
        for path in package.rglob("*.py")
        if READS_THE_VARIABLE.search(path.read_text(encoding="utf-8"))
    )

    assert readers == ["dbabrain/lib/secret_text.py"], (
        "read it through secret_text.resolve_key() (or passphrase_in_process() where the passphrase "
        "itself is needed): on a worker the variable is empty and the broker answers instead")
