"""The console answers one question with no login: does its node hold the scheduler lease?

Two nodes each serve a console, and people keep one address: a reverse proxy in front of both sends
them to the node that schedules (2.7.0.20). The proxy knows which node that is by asking each one this
path every few seconds - ``200`` is the lease holder; ``503`` a node that stands by, and a node that
cannot read the store. A proxy that follows it never sends a person to a standby, and answers for
itself while nobody holds the lease.

Three things are held of the answer:

- **it is the lease as the store judges it** - the row names this node and has not ended on the
  store's clock - read at every ask, so the answer moves with the lease and never with a restart;
- **a node that does not know says no.** A store that cannot be read is a 503: the proxy must not
  keep people on a node because that node could not find out it lost the lease;
- **it says nothing else, to anybody.** It is asked with no session, by whatever reaches the port: one
  word - not the node's name, a host, a version, or the error a store raised, which names the store's
  address.

The path runs whole here: a store in a temporary SQLite file whose clock the test moves, the function
the console is wired to, the console, and the listener over a real socket. Nothing is started.
"""

from __future__ import annotations

import http.client
import socket
import socketserver
import threading
from http.server import ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from conftest import console_settings

from dbabrain.db import DbaBrainStore, scheduler_commands
from dbabrain.lib import scheduler_lease as rule
from dbabrain.lib import web_proxy
from dbabrain.lib.config import PostgresStoreConfig, StoreConfig
from dbabrain.webhost.app import Request, WebApp, WebAppError
from dbabrain.webhost.server import make_handler

SETTINGS = rule.LeaseSettings(lease_seconds=60, renew_seconds=10, handover_wait_seconds=1800,
                              service_leave_seconds=120)
STORE_ADDRESS = "store-host.example:5433"


class _NeverAsked:
    """Stands where the console's account store and config store are. The health path has no login and
    reads no configuration: touching either is the failure."""

    def __getattr__(self, name):
        raise AssertionError(f"the health path asked the console's stores for {name}")


def _at(store, moment: str) -> None:
    store.scheduler_now_sql = f"'{moment}'"


@pytest.fixture
def store(tmp_path):
    made = DbaBrainStore(tmp_path / "dbabrain.sqlite")
    _at(made, "2026-12-22T03:00:00Z")
    return made


def _root(tmp_path, node: str | None):
    """One node's tool root: its daemon wrote the identity (``None``: no daemon has run in it)."""
    runtime = tmp_path / f"root-{node}" / "runtime"
    runtime.mkdir(parents=True)
    if node:
        (runtime / "node_identity").write_text(f"{node}\n", encoding="utf-8")
    return SimpleNamespace(runtime_dir=runtime, store=SimpleNamespace(scheduler_lease=SETTINGS))


def _console(store, config, **settings) -> WebApp:
    """The console of one node, wired as `webhost.cli serve` wires it."""
    return WebApp(auth_store=_NeverAsked(), config_store=_NeverAsked(), settings=console_settings(**settings),
                  schedules_here=scheduler_commands.LeaseWatch(store, config).schedules_here)


def _hold(store, node):
    return store.scheduler_lease_take(node=node, host=f"host-of-{node}", version="2.7.0", lease_seconds=60)


@pytest.fixture
def ask(tmp_path):
    """Ask a console over a real socket, through the listener the reports and the console share."""
    served = tmp_path / "served"
    (served / "report_dba").mkdir(parents=True)

    def _ask(console: WebApp | None, path=web_proxy.HEALTH_PATH, method="GET"):
        handler = make_handler(directory=str(served), mount="report_dba", latest="latest.html",
                               latest_glob="*.html", root=served / "report_dba", console=console)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            connection = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=10)
            connection.request(method, path)
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            httpd.shutdown()
            httpd.server_close()

    return _ask


# --------------------------------------------------------------------------- #
# happens
# --------------------------------------------------------------------------- #
def test_the_node_that_holds_the_lease_answers_200(store, tmp_path, ask):
    _hold(store, "node-a")

    status, headers, body = ask(_console(store, _root(tmp_path, "node-a")))

    assert (status, body) == (200, b"holder\n")
    assert headers["Content-Type"] == "text/plain; charset=utf-8"


def test_a_node_that_stands_by_answers_503(store, tmp_path, ask):
    _hold(store, "node-a")

    status, _, body = ask(_console(store, _root(tmp_path, "node-b")))

    assert (status, body) == (503, b"standby\n")


def test_the_answer_moves_with_the_lease_and_needs_no_restart(store, tmp_path):
    """A hand-over, as the store records it: the lease ends, the other node takes it. The same two
    consoles, never rebuilt, answer the other way round at the next ask."""
    first, second = _console(store, _root(tmp_path, "node-a")), _console(store, _root(tmp_path, "node-b"))
    _hold(store, "node-a")
    assert (first.health().status, second.health().status) == (200, 503)

    store.scheduler_lease_release(node="node-a")
    assert _hold(store, "node-b")["held"] is True

    assert (first.health().status, second.health().status) == (503, 200)
    assert (first.health().body, second.health().body) == (b"standby\n", b"holder\n")


def _listener(tmp_path, console):
    served = tmp_path / "listener"
    (served / "report_dba").mkdir(parents=True)
    handler = make_handler(directory=str(served), mount="report_dba", latest="latest.html", latest_glob="*.html",
                           root=served / "report_dba", console=console)
    return ThreadingHTTPServer(("127.0.0.1", 0), handler)


def _get(httpd, path):
    connection = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=10)
    connection.request("GET", path)
    response = connection.getresponse()
    return response.status, response.read()


def test_the_whole_answer_leaves_in_one_write(store, tmp_path, monkeypatch):
    """The proxy closes the connection once it has read the status line. With the head and the body written
    apart it closed between the two, and the console's log got a traceback every other second - found in the
    first minutes of the worker's proxy, 2026-12-22."""
    _hold(store, "node-a")
    written = []
    real = socketserver._SocketWriter.write
    monkeypatch.setattr(socketserver._SocketWriter, "write",
                        lambda self, data: (written.append(bytes(data)), real(self, data))[1])
    httpd = _listener(tmp_path, _console(store, _root(tmp_path, "node-a")))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        assert _get(httpd, web_proxy.HEALTH_PATH)[0] == 200
    finally:
        httpd.shutdown()
        httpd.server_close()

    assert len(written) == 1, [part[:40] for part in written]
    assert written[0].startswith(b"HTTP/1.0 200") and web_proxy.HOLDER.encode() in written[0].split(b"\r\n\r\n", 1)[1]


def test_the_log_gets_a_line_when_the_answer_changes_not_one_every_ask(store, tmp_path, capsys):
    """A proxy asks every other second for ever: 43,000 lines a day that say what the last one said. The
    change of an answer is the line worth reading - and every other request keeps its own."""
    httpd = _listener(tmp_path, _console(store, _root(tmp_path, "node-a")))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        asked = [_get(httpd, web_proxy.HEALTH_PATH)[0] for _ in range(3)]
        _hold(store, "node-a")
        asked += [_get(httpd, web_proxy.HEALTH_PATH)[0] for _ in range(3)]
        for _ in range(2):
            _get(httpd, "/report_dba/no-such-page.html")
    finally:
        httpd.shutdown()
        httpd.server_close()

    lines = [line for line in capsys.readouterr().err.splitlines() if '"GET ' in line]
    assert asked == [503, 503, 503, 200, 200, 200]
    assert [line.rsplit(" ", 2)[1] for line in lines if web_proxy.HEALTH_PATH in line] == ["503", "200"]
    assert sum("no-such-page" in line for line in lines) == 2


def test_the_path_is_the_same_whatever_the_console_is_mounted_as(store, tmp_path, ask):
    """The proxy's check is written on another machine from another file: it cannot follow ``web.mount``."""
    _hold(store, "node-a")

    for mount in ("dbabrain", "ops", "console"):
        console = _console(store, _root(tmp_path / mount, "node-a"), mount=mount)
        assert console.owns("/health") and ask(console)[0] == 200


def test_a_head_and_a_post_get_the_same_status(store, tmp_path, ask):
    """A proxy configured to ask with another method must not read a standby as up."""
    _hold(store, "node-a")
    standby = _console(store, _root(tmp_path, "node-b"))

    assert ask(standby, method="HEAD")[0] == 503
    assert ask(standby, method="POST")[0] == 503


# --------------------------------------------------------------------------- #
# must not happen
# --------------------------------------------------------------------------- #
def test_nobody_holds_the_lease_and_every_node_says_so(store, tmp_path, ask):
    """The holder was killed: its lease ran out and nobody took it yet. Neither node is the holder -
    not the one the row still names, not the other - and the proxy has no node to send anybody to."""
    _hold(store, "node-a")
    _at(store, "2026-12-22T03:01:01Z")

    assert ask(_console(store, _root(tmp_path, "node-a")))[::2] == (503, b"standby\n")
    assert ask(_console(store, _root(tmp_path, "node-b")))[::2] == (503, b"standby\n")


def test_a_lease_one_second_from_its_end_is_still_held_and_at_its_end_is_not(store, tmp_path):
    console = _console(store, _root(tmp_path, "node-a"))
    _hold(store, "node-a")

    _at(store, "2026-12-22T03:00:59Z")
    assert console.health().status == 200
    _at(store, "2026-12-22T03:01:00Z")
    assert console.health().status == 503


def test_a_tool_root_no_daemon_ran_in_holds_nothing(store, tmp_path):
    """No identity is no node. Not even an unheld lease - whose holder is the empty name - is its."""
    console = _console(store, _root(tmp_path, None))
    assert console.health().body == b"standby\n"

    _hold(store, "node-a")
    assert console.health().status == 503


def test_no_login_is_asked_and_no_session_is_made(store, tmp_path, ask):
    """Asked before any session exists - by a proxy that has none to offer. No redirect to the login, no
    cookie, and (``_NeverAsked``) not one read of the account store."""
    _hold(store, "node-a")

    for node in ("node-a", "node-b"):
        _, headers, _ = ask(_console(store, _root(tmp_path, node)))
        assert "Location" not in headers and "Set-Cookie" not in headers
        assert headers["Cache-Control"] == "no-store"


def test_the_answer_names_no_node_no_host_and_no_version(store, tmp_path, ask):
    _hold(store, "node-a")

    for node in ("node-a", "node-b"):
        _, headers, body = ask(_console(store, _root(tmp_path, node)))
        said = body.decode() + "".join(f"{name}{value}" for name, value in headers.items()
                                       if name not in ("Server", "Date"))
        assert body in (b"holder\n", b"standby\n")
        for secret in ("node-a", "node-b", "host-of", "2.7.0", "lease"):
            assert secret not in said


def test_the_rest_of_the_console_still_asks_for_a_login(store, tmp_path):
    """The health path is one exact path. Nothing beside or under it is opened by it."""
    console = _console(store, _root(tmp_path, "node-a"))

    for path in ("/health/", "/health/x", "/healthz", "/dbabrain/health"):
        assert console.owns(path) is (path.startswith("/dbabrain"))
    assert console.health().status in (200, 503)


def test_a_console_cannot_be_mounted_on_the_health_path():
    with pytest.raises(WebAppError) as refused:
        WebApp(auth_store=_NeverAsked(), config_store=_NeverAsked(), settings=console_settings(mount="health"))

    assert "/health" in str(refused.value) and "mount the console under another name" in str(refused.value)


# --------------------------------------------------------------------------- #
# fails: the store cannot be read
# --------------------------------------------------------------------------- #
def test_a_store_that_does_not_answer_is_a_503_that_says_only_unknown(tmp_path, ask):
    """The store is PostgreSQL and nothing listens at its address - a port of this machine the test
    held a moment ago and closed. The real store, the real driver, the real refusal: the node cannot
    know whether it still holds the lease, and says no."""
    pytest.importorskip("pg8000")
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        closed_port = held.getsockname()[1]
    down = DbaBrainStore(StoreConfig(backend="postgresql", postgresql=PostgresStoreConfig(
        host="127.0.0.1", port=closed_port, database="made_up", username="nobody", sslmode="disable",
        connect_timeout_seconds=2)), password="made-up")
    config = _root(tmp_path, "node-a")

    with pytest.raises(Exception) as raised:   # the reader fails - it is the console that must not
        scheduler_commands.schedules_here(down, config)
    status, headers, body = ask(_console(down, config))

    assert (status, body) == (503, b"unknown\n")
    assert str(closed_port) in str(raised.value), "the error names the store's address - which is why it is not shown"
    assert str(closed_port) not in body.decode() + "".join(headers.values())


def test_the_error_a_store_raised_is_not_shown_to_whoever_asked(ask):
    def down():
        raise ConnectionError(f"could not connect to {STORE_ADDRESS} as dbabrain: connection refused")

    console = WebApp(auth_store=_NeverAsked(), config_store=_NeverAsked(), settings=console_settings(), schedules_here=down)

    status, headers, body = ask(console)

    assert (status, body) == (503, b"unknown\n")
    assert STORE_ADDRESS not in body.decode() + "".join(headers.values())
    assert "refused" not in body.decode()


def test_a_console_given_no_way_to_read_the_lease_does_not_know():
    """A caller from before the health path, or a test's console: not knowing is a 503, never a 200."""
    console = WebApp(auth_store=_NeverAsked(), config_store=_NeverAsked(), settings=console_settings())

    response = console.handle(Request(method="GET", path="/health"))

    assert (response.status, response.body) == (503, b"unknown\n")


def test_a_listener_with_no_console_has_no_health_path(ask):
    """`serve` without a store serves the report files only. Its 404 is not a 200 either."""
    assert ask(None)[0] == 404
