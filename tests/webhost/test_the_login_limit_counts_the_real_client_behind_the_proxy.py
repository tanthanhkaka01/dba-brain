"""Behind the proxy the console still counts wrong passwords by the person's own address.

The console refuses an address after a few wrong passwords (``max_failed_logins_per_ip``), so that
nobody can lock somebody else's account for the price of a loop. With two nodes behind one reverse
proxy (2.7.0.20) every connection a console sees comes from the proxy - and counted by that, the
whole office is one address: five typos by one person refuse everybody for fifteen minutes, the only
admin included.

So the proxy states the client's address in a header, and the console believes that header **from
the proxy's address alone** - ``web.proxy_address``, which the node states and the code has no value
for. Everything here runs the path a person's request takes: the ``web`` block as the file holds it,
the listener over real sockets, the console's login, the account store in a temporary SQLite file and
the ``web_login_attempts`` rows it keeps. Two loopback addresses stand for two machines: ``127.0.0.2``
is the proxy, ``127.0.0.1`` is anybody who reaches a node's port without going through it.

- **happens** - people behind the proxy are counted apart, by the address the proxy states;
- **must not happen** - a caller who is not the proxy has its header ignored: it can neither be
  counted as a colleague (and have *them* refused) nor change address on every try (and never be
  refused); what a client wrote in the header in front of the proxy's word is ignored too;
- **fails** - a node that states no proxy reads no header from anybody; a ``proxy_address`` that is
  not one address stops the console at its start, by the field's name.
"""

from __future__ import annotations

import http.client
import threading
from http.server import ThreadingHTTPServer
from urllib.parse import urlencode

import pytest

from dbabrain.db.web_auth_store import REASON_BAD_PASSWORD, REASON_IP_THROTTLED, REASON_OK, WebAuthStore
from dbabrain.lib import web_auth, web_proxy
from dbabrain.webhost import app as app_module
from dbabrain.webhost.app import WebApp, WebSettings
from dbabrain.webhost.server import make_handler

PROXY, DIRECT = "127.0.0.2", "127.0.0.1"
#: The sign-in form's token as its page gives one, and the cookie that comes with it (2.7.0.79).
LOGIN_TOKEN = "a-token-as-the-sign-in-page-gives-one-000"
ALICE, BOB = "10.20.30.44", "10.20.30.45"
PASSWORD = "correct-horse-battery"
WRONG_PASSWORD_PAGE = "Wrong username or password."
REFUSED_ADDRESS_PAGE = "Too many failed attempts from this address."


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    """The password hash and the pause after a wrong one are what a person never notices and twenty
    logins in a test do."""
    monkeypatch.setattr(web_auth, "PBKDF2_ITERATIONS", 1000)
    monkeypatch.setattr(app_module.time, "sleep", lambda _seconds: None)


class _Site:
    """One node's listener and console, built from the ``web`` block as ``webhost_config.json`` holds it."""

    def __init__(self, tmp_path, web_block: dict):
        self.auth = WebAuthStore(tmp_path / "dbabrain.sqlite")
        self.auth.create_user(username="admin1", password=PASSWORD, level=100, actor="test")
        self.settings = WebSettings.from_payload({"web": web_block})
        console = WebApp(auth_store=self.auth, config_store=None, settings=self.settings)
        served = tmp_path / "served"
        (served / "report_dba").mkdir(parents=True, exist_ok=True)
        handler = make_handler(directory=str(served), mount="report_dba", latest="latest.html",
                               latest_glob="*.html", root=served / "report_dba", console=console)
        self.httpd = ThreadingHTTPServer((DIRECT, 0), handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def login(self, password: str, *, come_from: str, forwarded: list[str] | None = None) -> tuple[int, str]:
        """One sign-in attempt from the machine ``come_from``; ``forwarded`` is each header line it sends."""
        connection = http.client.HTTPConnection(DIRECT, self.httpd.server_address[1], timeout=10,
                                                source_address=(come_from, 0))
        connection.putrequest("POST", f"/{self.settings.mount}/login")
        body = urlencode({"csrf": LOGIN_TOKEN, "username": "admin1", "password": password}).encode()
        connection.putheader("Content-Type", "application/x-www-form-urlencoded")
        connection.putheader("Content-Length", str(len(body)))
        connection.putheader("Cookie", f"{self.settings.cookie_name}_login={LOGIN_TOKEN}")
        for line in forwarded or ():
            connection.putheader(web_proxy.FORWARDED_HEADER, line)
        connection.endheaders(body)
        response = connection.getresponse()
        page = response.read().decode("utf-8", errors="replace")
        connection.close()
        return response.status, page

    def counted_under(self) -> list[str]:
        """The address each attempt was written under, oldest first - what the limit counts."""
        return [row["client_ip"] for row in reversed(self.auth.recent_attempts(limit=200))]

    def reasons(self) -> list[str]:
        return [row["reason"] for row in reversed(self.auth.recent_attempts(limit=200))]

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def site(tmp_path):
    made: list[_Site] = []

    def build(**web_block) -> _Site:
        made.append(_Site(tmp_path, web_block))
        return made[-1]

    yield build
    for one in made:
        one.close()


# --------------------------------------------------------------------------- #
# happens: the proxy's word is the client
# --------------------------------------------------------------------------- #
def test_an_attempt_through_the_proxy_is_written_under_the_persons_address(site):
    node = site(proxy_address=PROXY)

    status, page = node.login("wrong", come_from=PROXY, forwarded=[ALICE])

    assert status == 401 and WRONG_PASSWORD_PAGE in page
    assert node.counted_under() == [ALICE]


def test_one_persons_wrong_passwords_refuse_that_person_and_not_the_office(site):
    """The reason the header is read at all. Counted by peer, the sixth attempt of *anybody* behind the
    proxy is refused - here Bob signs in while Alice is refused."""
    node = site(proxy_address=PROXY)
    for _ in range(5):
        node.login("wrong", come_from=PROXY, forwarded=[ALICE])

    refused = node.login(PASSWORD, come_from=PROXY, forwarded=[ALICE])
    signed_in = node.login(PASSWORD, come_from=PROXY, forwarded=[BOB])

    assert refused[0] == 401 and REFUSED_ADDRESS_PAGE in refused[1]
    assert signed_in[0] == 303
    assert node.reasons()[-2:] == [REASON_IP_THROTTLED, REASON_OK]
    assert set(node.counted_under()) == {ALICE, BOB} and PROXY not in node.counted_under()


def test_the_session_a_person_gets_is_written_under_their_own_address(site):
    node = site(proxy_address=PROXY)

    assert node.login(PASSWORD, come_from=PROXY, forwarded=[ALICE])[0] == 303

    with node.auth.connect() as conn:
        rows = conn.execute("SELECT client_ip FROM web_sessions;").fetchall()
    assert [row["client_ip"] for row in rows] == [ALICE]


# --------------------------------------------------------------------------- #
# must not happen: a header from anybody else
# --------------------------------------------------------------------------- #
def test_a_caller_who_is_not_the_proxy_cannot_have_a_colleague_refused(site):
    """Somebody reaches a node's own port and says they are Alice, twenty times. Every attempt is
    theirs: Alice, through the proxy, signs in at once."""
    node = site(proxy_address=PROXY)

    for _ in range(20):
        node.login("wrong", come_from=DIRECT, forwarded=[ALICE])

    assert set(node.counted_under()) == {DIRECT}
    assert node.login(PASSWORD, come_from=PROXY, forwarded=[ALICE])[0] == 303


def test_a_caller_who_is_not_the_proxy_cannot_change_address_to_stay_under_the_limit(site):
    """The other half of the same forgery: a new address in the header on every try, and no limit ever
    reached. All of it counts under the address the caller really has - refused from the sixth on."""
    node = site(proxy_address=PROXY)

    pages = [node.login("wrong", come_from=DIRECT, forwarded=[f"10.9.9.{n}"])[1] for n in range(1, 9)]

    assert [WRONG_PASSWORD_PAGE in page for page in pages] == [True] * 5 + [False] * 3
    assert all(REFUSED_ADDRESS_PAGE in page for page in pages[5:])
    assert node.reasons() == [REASON_BAD_PASSWORD] * 5 + [REASON_IP_THROTTLED] * 3
    assert set(node.counted_under()) == {DIRECT}


def test_what_a_client_wrote_in_front_of_the_proxys_word_is_not_believed(site):
    """A person behind the proxy sends the header themselves, naming Bob. The proxy this writes replaces
    it; one that appended would send both, the client's claim first. Either way Alice is counted -
    whether the two arrive in one header line or in two."""
    node = site(proxy_address=PROXY)

    for _ in range(3):
        node.login("wrong", come_from=PROXY, forwarded=[f"{BOB}, {ALICE}"])
        node.login("wrong", come_from=PROXY, forwarded=[BOB, ALICE])

    assert set(node.counted_under()) == {ALICE}
    assert node.login(PASSWORD, come_from=PROXY, forwarded=[BOB])[0] == 303, "Bob was never counted"


def test_a_header_that_names_nobody_is_counted_under_the_proxy_not_under_a_guess(site):
    node = site(proxy_address=PROXY)

    node.login("wrong", come_from=PROXY, forwarded=["unknown"])
    node.login("wrong", come_from=PROXY)

    assert node.counted_under() == [PROXY, PROXY]


# --------------------------------------------------------------------------- #
# fails: the proxy's address is not stated, or is not an address
# --------------------------------------------------------------------------- #
def test_a_node_that_states_no_proxy_reads_no_header_from_anybody(site):
    """No field, no proxy: the install with one node and no proxy in front of it, exactly as before.
    Not even the machine that *would* be the proxy is believed - the code has no address of its own."""
    node = site()

    node.login("wrong", come_from=DIRECT, forwarded=[ALICE])
    node.login("wrong", come_from=PROXY, forwarded=[ALICE])

    assert node.settings.proxy_address == ""
    assert node.counted_under() == [DIRECT, PROXY]


def test_behind_a_proxy_that_nobody_stated_the_whole_office_is_one_address(site):
    """What leaving the field out costs, so that it is known: the node is safe - it believes nothing -
    and five wrong passwords by one person refuse the next person too. `control proxy-compose` writes
    no proxy for a tree whose webhost_config.json states no ``web.proxy_address``, for this reason."""
    node = site()
    for _ in range(5):
        node.login("wrong", come_from=PROXY, forwarded=[ALICE])

    status, page = node.login(PASSWORD, come_from=PROXY, forwarded=[BOB])

    assert status == 401 and REFUSED_ADDRESS_PAGE in page


@pytest.mark.parametrize("stated", ["127.0.0.0/8", "0.0.0.0/0", "proxy", ["127.0.0.2"], True])
def test_a_proxy_address_that_is_not_one_address_stops_the_console_at_its_start(tmp_path, stated):
    with pytest.raises(web_proxy.ProxyAddressInvalid) as refused:
        _Site(tmp_path, {"proxy_address": stated})

    assert "web.proxy_address must be one IP address" in str(refused.value)


@pytest.mark.parametrize("web_block, said", [
    ({"proxy_address": PROXY}, f"a forwarded client address is believed from the proxy at {PROXY} alone"),
    ({}, "no proxy is stated (web.proxy_address): the client is the TCP peer"),
])
def test_the_listener_says_at_its_start_whose_word_it_believes(tmp_path, monkeypatch, capsys, web_block, said):
    """The one setting a typo turns into "nobody is counted alone" is read back, at every start, to
    whoever started the listener - with the address, since a wrong one looks like a right one."""
    from dbabrain.webhost import server

    class _StartsAndStops:
        def __init__(self, *_address_and_handler):
            pass

        def serve_forever(self):
            return None

        def server_close(self):
            return None

    monkeypatch.setattr(server, "ThreadingHTTPServer", _StartsAndStops)
    console = WebApp(auth_store=None, config_store=None, settings=WebSettings.from_payload({"web": web_block}))

    server.serve(root=tmp_path / "reports", mount="report_dba", port=0, bind=DIRECT, webroot=tmp_path / "webroot",
                 latest="latest.html", latest_glob="*.html", refresh_seconds=86400, console=console)

    assert said in capsys.readouterr().out
