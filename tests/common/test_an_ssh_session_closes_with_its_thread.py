"""A closed SSH session leaves nothing running, so the process that stays after it can be asked again.

paramiko reads a connection with a thread of its own, and ``SSHClient.close`` returned while that thread still waited on the
socket - a tenth of a second at most. In a process that ended with its command nobody could see it. A kept ``metric-batch``
process looks for threads its request left running before it says that it may be asked again: it found this one after a
script over SSH, was ended for it and started anew, one kept process in twenty. The rule it was ended by is right and stays: a call
given up on at its limit goes on waiting in a thread, for nobody, and only the end of its process ends it.

A real paramiko on both ends of a real socket: the server is this test's, the client is the real command, kept as a pass keeps it.
"""

from __future__ import annotations

import socket
import sys
import threading
import time

import pytest

from dbabrain.common import cli_standing, remote_exec
from tests.common.test_a_standing_process_remembers_nothing_of_a_request import _Process

paramiko = pytest.importorskip("paramiko")

ASK_THE_COMMAND = """
import sys
from dbabrain.common.cli import main
sys.exit(main(["metric-batch", "-", "--standing"]))
"""


#: The scripts laid down on the machine, by name.
LAID: dict[str, bytes] = {}


class _Handle(paramiko.SFTPHandle):
    def __init__(self, name):
        super().__init__(0)
        self.name = name
        LAID[name] = b""

    def write(self, offset, data):
        LAID[self.name] = LAID[self.name][:offset] + data
        return paramiko.SFTP_OK


class _Files(paramiko.SFTPServerInterface):
    def open(self, path, flags, attr):
        return _Handle(path.rsplit("/", 1)[-1])

    def chattr(self, path, attr):
        return paramiko.SFTP_OK

    def remove(self, path):
        return paramiko.SFTP_OK


class _Door(paramiko.ServerInterface):
    def check_auth_password(self, username, password):
        return paramiko.AUTH_SUCCESSFUL if password == "made-up" else paramiko.AUTH_FAILED

    def get_allowed_auths(self, username):
        return "password"

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED

    def check_channel_exec_request(self, channel, command):
        def answer():
            channel.makefile("rb").read()  # To the end of what the client sends: by then it has its reply to this request.
            script = next((text for name, text in LAID.items() if name.encode() in command), b"")
            if b"runs on" not in script:
                channel.sendall(b"hello\n")
                channel.send_exit_status(0)
                channel.close()
        threading.Thread(target=answer, daemon=True).start()
        return True


@pytest.fixture(scope="module")
def host():
    """A machine that answers SSH on this one; its port."""
    listener = socket.create_server(("127.0.0.1", 0))
    key = paramiko.RSAKey.generate(2048)
    held = []

    def serve():
        while True:
            try:
                connection, _address = listener.accept()
            except OSError:
                return
            transport = paramiko.Transport(connection)
            transport.add_server_key(key)
            transport.set_subsystem_handler("sftp", paramiko.SFTPServer, _Files)
            held.append(transport)
            try:
                transport.start_server(server=_Door(), event=threading.Event())
            except paramiko.SSHException:
                pass

    threading.Thread(target=serve, daemon=True).start()
    yield listener.getsockname()[1]
    listener.close()
    for transport in held:
        transport.close()


@pytest.fixture()
def kept(tmp_path):
    process = _Process(tmp_path, source=ASK_THE_COMMAND)
    yield process
    process.end()


def _script(port: int, *, method: str = "ssh", password: str = "made-up", script: str = "echo hello", timeout: int = 20) -> dict:
    return {"target": {"target_id": "LAB", "db_type": "host"},
            "items": [{"id": "OS_CPU", "kind": "script", "script": script, "shell": "bash" if method == "ssh" else "powershell",
                       "timeout_seconds": timeout,
                       "access": {"method": method, "platform": "linux" if method == "ssh" else "windows", "host": "127.0.0.1",
                                  "port": port, "username": "lab", "auth_type": "password", "password": password}}]}


def test_a_kept_process_answers_script_after_script_over_ssh(kept, host):
    states = []
    for _ in range(6):
        answer, state = kept.ask(_script(host))
        assert answer["data"]["items"][0].get("stdout") == "hello\n", answer
        states.append((state["pid"], state["retire"], state["detail"]))

    assert states == [(kept.hello["pid"], "", "")] * 6


def test_a_refused_login_leaves_no_thread_on_its_connection(kept, host):
    for _ in range(3):
        answer, state = kept.ask(_script(host, password="another"))
        assert "authentication failed" in answer["data"]["items"][0]["error"]["message"].lower(), answer
        assert (state["retire"], state["detail"]) == ("", "")


def test_a_call_given_up_on_that_goes_on_waiting_still_ends_its_process(kept):
    """WinRM: the call cannot be cancelled, so it is left in its thread when its limit passes."""
    pytest.importorskip("pypsrp")
    silent = socket.create_server(("127.0.0.1", 0))
    try:
        answer, state = kept.ask(_script(silent.getsockname()[1], method="winrm", timeout=1))
    finally:
        silent.close()

    assert "timed out after 1 seconds" in answer["data"]["items"][0]["error"]["message"], answer
    assert (state["retire"], state["detail"]) == (cli_standing.RETIRE_THREAD, "winrm-127.0.0.1")


def test_a_script_past_its_limit_over_ssh_is_let_go_with_its_connection(kept, host):
    """The connection is closed, so nothing of it is left in this process: what goes on is the host's, and ending the
    process would not reach it."""
    answer, state = kept.ask(_script(host, script="echo it runs on", timeout=1))

    assert "timed out after 1 seconds" in answer["data"]["items"][0]["error"]["message"], answer
    assert (state["retire"], state["detail"]) == ("", "")


class _Client:
    def __init__(self, transport):
        self.transport, self.closed = transport, False

    def get_transport(self):
        return self.transport

    def close(self):
        self.closed = True
        if self.transport is not None:
            self.transport.closed = True
            self.transport.sock.close()


class _Transport(threading.Thread):
    """A transport whose thread reads as paramiko's does: a wait of ``poll`` seconds at a time, and after each the question
    whether it was closed. ``deaf``: it goes on whatever it is told."""

    def __init__(self, *, poll: float = 0.1, deaf: bool = False):
        super().__init__(daemon=True)
        self.sock, self.other_end = socket.socketpair()
        self.sock.settimeout(poll)
        self.deaf, self.released, self.closed, self.seen_open = deaf, threading.Event(), False, False

    def run(self):
        while True:
            try:
                self.sock.recv(1)
                self.seen_open = not self.closed
            except OSError:
                pass
            if self.closed:
                break
        if self.deaf:
            self.released.wait(30)


def test_a_session_is_closed_when_its_thread_has_ended():
    transport = _Transport()
    transport.start()
    client = _Client(transport)

    remote_exec.close_ssh_client(client)

    assert client.closed and not transport.is_alive()
    assert not transport.seen_open, "woken before the close, it would call the connection failed"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows wakes no wait through a second handle; paramiko's is a tenth of a second")
def test_the_thread_is_woken_instead_of_sat_out():
    transport = _Transport(poll=30)
    transport.start()
    time.sleep(0.05)
    started = time.monotonic()

    remote_exec.close_ssh_client(_Client(transport))

    assert not transport.is_alive() and time.monotonic() - started < 1


def test_a_thread_that_does_not_end_is_left_to_be_found(monkeypatch):
    monkeypatch.setattr(remote_exec, "_THREAD_END_SECONDS", 0.2)
    transport = _Transport(deaf=True)
    transport.start()
    started = time.monotonic()

    remote_exec.close_ssh_client(_Client(transport))

    assert transport.is_alive() and time.monotonic() - started < 5
    transport.released.set()


def test_a_client_that_was_never_connected_is_closed_as_before():
    client = _Client(None)

    remote_exec.close_ssh_client(client)

    assert client.closed


def test_a_login_that_fails_is_closed_the_same_way(monkeypatch):
    """On Windows the plain close wakes the thread by itself, so the kept process above cannot tell the two apart there."""
    handed = {}

    def refused(*_args, **options):
        handed.update(options)
        raise remote_exec.SshAuthError("refused")

    monkeypatch.setattr(remote_exec, "open_ssh_client", refused)
    with pytest.raises(remote_exec.RemoteAuthError):
        remote_exec.run_command({"method": "ssh", "host": "192.0.2.7", "username": "lab", "auth_type": "password",
                                 "password": "made-up"}, "true")

    assert handed["close"] is remote_exec.close_ssh_client
