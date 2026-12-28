"""A host that takes the connection and never says a word is given up within the time given, and named.

The incident of 2026-12-26: a host hung on its own memory. It answered to ping and its ports stayed open - the kernel takes a connection by
itself - but SSH never sent its first line. Such a host is neither down nor a refused login, and whoever waits for it without a limit hangs
with it.
"""

from __future__ import annotations

import socket
import time

import pytest

pytest.importorskip("paramiko")

from dbabrain.common import ssh  # noqa: E402


def test_a_port_that_is_open_and_silent_ends_in_its_connect_timeout_and_names_the_host():
    with socket.socket() as hung:
        hung.bind(("127.0.0.1", 0))
        hung.listen(1)   # taken by the kernel, read by nobody
        port, started = hung.getsockname()[1], time.monotonic()

        with pytest.raises(ssh.SshError) as said:
            ssh.open_ssh_client(host="127.0.0.1", port=port, user="dev", password="x", timeout=1, announce=False)

    assert time.monotonic() - started < 10
    assert not isinstance(said.value, ssh.SshAuthError), "nobody's password was refused: it was never asked"
    assert f"127.0.0.1:{port}" in str(said.value)
