"""An SSH host is held to the key it was first met with, and nobody has to ask for it.

Until 2.11 a host's key was looked at only where ``DBABRAIN_SSH_KNOWN_HOSTS`` named a file: on every other node a machine put at a
host's address was handed its password. Now each node keeps ``runtime/ssh_known_hosts``: a key is said and kept the first time, and
another one refuses before anything is sent.

The hosts here are real SSH servers on this machine, the client is paramiko's own.
"""

from __future__ import annotations

import socket
import threading

import pytest

paramiko = pytest.importorskip("paramiko")

from dbabrain.common import ssh  # noqa: E402
from dbabrain.lib import errors  # noqa: E402


class _Host(paramiko.ServerInterface):
    def __init__(self, asked):
        self.asked = asked

    def check_auth_password(self, _username, password):
        self.asked.append(password)
        return paramiko.AUTH_SUCCESSFUL

    def get_allowed_auths(self, _username):
        return "password"


@pytest.fixture
def host():
    """``host(key)`` answers on a port of its own until the test ends, with ``.key`` to change and ``.passwords`` it was handed."""
    started = []

    def start(key):
        listener = socket.create_server(("127.0.0.1", 0))
        made = type("Made", (), {"key": key, "passwords": [], "port": listener.getsockname()[1], "listener": listener, "transports": []})()

        def serve():
            while True:
                try:
                    connection, _ = listener.accept()
                except OSError:
                    return
                transport = paramiko.Transport(connection)
                made.transports.append(transport)
                transport.add_server_key(made.key)
                try:
                    transport.start_server(server=_Host(made.passwords))
                except (paramiko.SSHException, EOFError):
                    pass
        threading.Thread(target=serve, daemon=True).start()
        started.append(made)
        return made
    yield start
    for made in started:
        made.listener.close()
        for transport in made.transports:
            transport.close()


@pytest.fixture
def known(monkeypatch, tmp_path):
    monkeypatch.delenv(ssh.KNOWN_HOSTS_ENV, raising=False)
    monkeypatch.setattr(ssh, "TOOL_ROOT", tmp_path)
    return tmp_path / "runtime" / "ssh_known_hosts"


def _key():
    return paramiko.ECDSAKey.generate()


def _open(made):
    ssh.open_ssh_client("127.0.0.1", "dev", port=made.port, password="its-password", timeout=10, announce=False).close()


def test_a_first_key_is_said_and_kept_with_no_setting(host, known, capsys):
    made = host(_key())
    _open(made)
    [line] = known.read_text("ascii").splitlines()
    assert line == f"[127.0.0.1]:{made.port} {made.key.get_name()} {made.key.get_base64()}"
    said = capsys.readouterr()
    assert "met for the first time" in said.err and "SHA256:" in said.err and said.out == "", "stdout is the answer of a command"
    _open(made)
    assert len(known.read_text("ascii").splitlines()) == 1 and capsys.readouterr().err == ""


@pytest.mark.parametrize("other", [_key, lambda: paramiko.RSAKey.generate(2048)], ids=["of the same kind", "of another kind"])
def test_another_key_at_the_same_address_is_refused_and_handed_nothing(host, known, other):
    made = host(_key())
    _open(made)
    made.key = other()
    with pytest.raises(ssh.SshHostKeyChanged) as raised:
        _open(made)
    assert isinstance(raised.value, errors.Refused) and "Nothing was sent" in str(raised.value)
    assert f'ssh-keygen -R "[127.0.0.1]:{made.port}"' in str(raised.value) and str(known) in str(raised.value)
    assert made.passwords == ["its-password"], "the first connection's alone"


def test_a_host_whose_line_was_taken_out_is_met_again(host, known):
    made = host(_key())
    _open(made)
    made.key = _key()
    known.write_text("", "ascii")
    _open(made)
    assert made.key.get_base64() in known.read_text("ascii")


def test_two_hosts_met_at_once_are_both_kept(host, known):
    """paramiko's own policy writes the whole file again from what one process had read: the other's host was gone."""
    hosts = [host(_key()) for _ in range(6)]
    threads = [threading.Thread(target=_open, args=(made,)) for made in hosts]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    kept = known.read_text("ascii")
    assert len(kept.splitlines()) == 6 and all(made.key.get_base64() in kept for made in hosts)


def test_a_key_another_process_kept_meanwhile_is_compared_and_not_taken_over(host, known, monkeypatch):
    made, before = host(_key()), _key()
    known.parent.mkdir(parents=True)
    real = paramiko.SSHClient.load_host_keys

    def load(client, path):
        real(client, path)  # read empty; then another process keeps a key of this address
        known.write_text(f"[127.0.0.1]:{made.port} {before.get_name()} {before.get_base64()}\n", "ascii")
    monkeypatch.setattr(paramiko.SSHClient, "load_host_keys", load)
    with pytest.raises(ssh.SshHostKeyChanged):
        _open(made)
    assert made.passwords == []


def test_the_variable_names_another_file(host, known, monkeypatch, tmp_path):
    elsewhere = tmp_path / "etc" / "known"
    monkeypatch.setenv(ssh.KNOWN_HOSTS_ENV, str(elsewhere))
    _open(host(_key()))
    assert elsewhere.exists() and not known.exists()


def test_a_file_that_cannot_be_written_stops_the_connection(host, known):
    known.mkdir(parents=True)
    made = host(_key())
    with pytest.raises(ssh.SshError, match="cannot be read and written.*nothing was sent"):
        _open(made)
    assert made.passwords == []
