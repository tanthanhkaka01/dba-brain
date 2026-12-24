"""A PostgreSQL connection is encrypted as its sslmode says, and only the first one of a process pays to find out.

``prefer`` - the default - takes TLS where the server offers it. Asked the driver's own way, every connection made a TLS
context and read the machine's whole list of certificate authorities for it, to check no certificate: 20 of the 26 ms of
CPU a connection took, on a worker that opens thirty a second. And ``disable`` asked the same way: a store that said *no
TLS* was connected to over TLS wherever the server had it.
"""

from __future__ import annotations

import ssl
from types import SimpleNamespace

import pytest

from dbabrain.lib import errors, pg_tls


class _Server:
    """What pg8000 does with an ``ssl_context``, against a server that has TLS or has not."""

    def __init__(self, tls: bool):
        self.tls = tls
        self.asked: list[object] = []
        self.down = False

    def connect(self, *, host, port, ssl_context, **given):
        self.asked.append(ssl_context)
        self.given = given
        if self.down:
            raise OSError("no route")
        if ssl_context is False:
            encrypted = False
        elif not self.tls and ssl_context is not None:
            raise OSError("Server refuses SSL")
        else:
            encrypted = self.tls
        return SimpleNamespace(encrypted=encrypted, _usock=ssl.SSLSocket.__new__(ssl.SSLSocket) if encrypted else object())


@pytest.fixture(autouse=True)
def _a_new_process():
    pg_tls.forget()
    yield
    pg_tls.forget()


def _open(server, sslmode="prefer", host="192.0.2.10", port=5432):
    return pg_tls.connect(server, host=host, port=port, sslmode=sslmode, user="u")


@pytest.mark.parametrize("tls", [True, False])
@pytest.mark.parametrize("mode", ["prefer", "allow", "", None])
def test_tls_is_taken_where_the_server_offers_it_by_the_first_connection_and_by_every_one_after(tls, mode):
    server = _Server(tls)

    assert [_open(server, mode).encrypted for _ in range(4)] == [tls] * 4
    assert server.asked[0] is None and None not in server.asked[1:], "asked the driver's way once"
    assert server.given == {"user": "u"}


def test_the_authorities_of_the_machine_are_not_read_for_a_context_that_checks_nothing(monkeypatch):
    monkeypatch.setattr(ssl, "create_default_context", lambda *_a, **_k: pytest.fail("the whole list was read"))
    pg_tls._unchecked.cache_clear()
    server = _Server(True)
    for mode in ("prefer", "prefer", "require", "disable"):
        _open(server, mode)

    context = server.asked[1]
    assert context.verify_mode == ssl.CERT_NONE and context.check_hostname is False
    assert server.asked[2] is context, "one for the process"


@pytest.mark.parametrize("tls", [True, False])
def test_disable_is_a_plain_socket_whatever_the_server_has(tls):
    server = _Server(tls)

    assert _open(server, "disable").encrypted is False and server.asked == [False]


def test_a_mode_that_insists_never_steps_down(monkeypatch):
    server = _Server(False)
    for mode in ("require", "verify-ca", "verify-full"):
        with pytest.raises(OSError, match="refuses SSL"):
            _open(server, mode)
    assert None not in server.asked and False not in server.asked


@pytest.mark.parametrize("before", [True, False])
def test_a_server_that_changed_fails_one_connection_and_the_next_asks_again(before):
    server = _Server(before)
    _open(server)
    server.tls = not before
    server.down = not before      # a server that now insists on TLS refuses the plain socket
    with pytest.raises(OSError):
        _open(server)
    server.down = False

    assert _open(server).encrypted is (not before)


def test_each_server_is_asked_for_itself():
    has, has_not = _Server(True), _Server(False)
    _open(has, host="192.0.2.10")

    assert _open(has_not, host="192.0.2.11").encrypted is False
    assert _open(has_not, host="192.0.2.10", port=5433).encrypted is False
    assert has_not.asked == [None, None]


def test_a_driver_that_does_not_show_its_socket_is_asked_its_own_way_each_time():
    asked = []
    server = SimpleNamespace(connect=lambda **given: asked.append(given["ssl_context"]) or SimpleNamespace())
    _open(server)
    _open(server)

    assert asked == [None, None], "nothing learned, nothing assumed"


def test_an_unknown_mode_is_refused_naming_the_ones_there_are():
    with pytest.raises(errors.InvalidConfig, match="'verify_full' is not one of disable, allow, prefer, require"):
        _open(_Server(True), "verify_full")
