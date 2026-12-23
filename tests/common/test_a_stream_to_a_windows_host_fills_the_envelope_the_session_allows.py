"""A backup streamed to a Windows host goes in the biggest pieces the open session takes (ORD 531, 2026-12-23).

A 14.9 GB full backup took 80 minutes to reach a WinRM-only host. Each piece of a stream is one round trip, and
its size was read from the connection before the session was open - when it is still 150 KB, the size a host of
PowerShell 2.0 takes. Opening the session raises it to 500 KB on anything newer, and nothing read it again:
3.3 MB/s where 4.3 was there. pypsrp's own ``copy`` reads it inside the open session; so does the stream now.
"""

from __future__ import annotations

import base64
import hashlib
import sys
import types

import pytest

from dbabrain.common import remote_exec

SMALL, LARGE = 113_948, 382_748  # what a real host gave before and after its session was opened
DATA = bytes(range(256)) * 4096  # 1 MB


class _Connection:
    max_payload_size = SMALL


@pytest.fixture
def host(monkeypatch):
    """pypsrp with a host behind it: ``host.raises_to`` is the size opening the session leaves."""
    seen = types.SimpleNamespace(raises_to=LARGE, sent=[], connection=_Connection())

    class RunspacePool:
        def __init__(self, connection):
            self.connection = connection

        def __enter__(self):
            self.connection.max_payload_size = seen.raises_to
            return self

        def __exit__(self, *_):
            return False

    class PowerShell:
        had_errors = False

        def __init__(self, _pool):
            pass

        def add_script(self, _text):
            return self

        def add_argument(self, _value):
            return self

        def invoke(self, *, input):
            seen.sent = [piece for (piece,) in input]
            data = b"".join(base64.b64decode(piece) for piece in seen.sent)
            return [f"WROTE {len(data)} {hashlib.sha256(data).hexdigest()}"]

    module = types.ModuleType("pypsrp.powershell")
    module.PowerShell, module.RunspacePool = PowerShell, RunspacePool
    monkeypatch.setitem(sys.modules, "pypsrp", types.ModuleType("pypsrp"))
    monkeypatch.setitem(sys.modules, "pypsrp.powershell", module)
    monkeypatch.setattr(remote_exec.WinrmSession, "_file_client",
                        lambda self: types.SimpleNamespace(wsman=seen.connection))
    return seen


def _stream(data: bytes = DATA):
    session = object.__new__(remote_exec.WinrmSession)
    session.access = types.SimpleNamespace(host="win.example.test", method="winrm")
    return session.put_stream("D:\\staging\\full.bak", iter([data[:300_000], data[300_000:]]))


def _largest_plain(payload: int) -> int:
    return int((payload - 82) / 4 * 3)


def test_the_pieces_are_as_big_as_the_open_session_takes(host):
    assert _stream() == (len(DATA), hashlib.sha256(DATA).hexdigest())
    sizes = [len(base64.b64decode(piece)) for piece in host.sent]
    assert set(sizes[:-1]) == {_largest_plain(LARGE)}
    assert len(sizes) == -(-len(DATA) // _largest_plain(LARGE))


def test_an_old_host_whose_session_stays_small_gets_small_pieces(host):
    host.raises_to = SMALL
    assert _stream() == (len(DATA), hashlib.sha256(DATA).hexdigest())
    assert {len(base64.b64decode(piece)) for piece in host.sent[:-1]} == {_largest_plain(SMALL)}
