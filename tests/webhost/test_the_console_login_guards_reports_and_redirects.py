"""The login sends a user only to a path on this site, and the reports sit behind it.

Review 0.25.0: B6.1 - `next=//evil.example` passed the "starts with /" check and the login
answered `303 Location: //evil.example`. B6.2 - the report pages (server names, IPs, versions,
health) shared the console's listener and were readable by anyone who reached the port, with
directory listings on.
"""

from __future__ import annotations

import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from dbabrain.webhost.app import WebApp, WebSettings, safe_next
from dbabrain.webhost.server import make_handler


@pytest.mark.parametrize("bad", ["//evil.example/x", "/\\evil.example", "https://evil.example",
                                 "evil.example", "/\nLocation: x", ""])
def test_a_next_that_leaves_the_site_goes_home(bad):
    assert safe_next(bad, default="/dbabrain/") == "/dbabrain/"


@pytest.mark.parametrize("good", ["/dbabrain/config", "/report_dba/database-inventory.html?date=2026-10-01"])
def test_a_path_on_this_site_is_kept(good):
    assert safe_next(good, default="/dbabrain/") == good


def test_reports_require_a_login_by_default_and_it_can_be_switched_off():
    assert WebSettings.from_payload({}).reports_require_login is True
    assert WebSettings.from_payload({"web": {"reports_require_login": False}}).reports_require_login is False


class _Console:
    prefix = "/dbabrain"

    def __init__(self, *, require=True, session=None, needs=1):
        self._app = WebApp(auth_store=None, config_store=None,
                           settings=WebSettings(reports_require_login=require, min_level_view=needs))
        self.settings, self.report_refusal = self._app.settings, self._app.report_refusal
        self._session = session

    def owns(self, path):
        return path.startswith(self.prefix)

    def current_session(self, request):
        return self._session


def _get(tmp_path, console, path):
    (tmp_path / "report_dba").mkdir(exist_ok=True)
    (tmp_path / "report_dba" / "page.html").write_text("<p>report</p>", encoding="utf-8")
    handler = make_handler(directory=str(tmp_path), mount="report_dba", latest="latest.html",
                           latest_glob="*.html", root=tmp_path / "report_dba", console=console)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None

    try:
        opener = urllib.request.build_opener(_NoRedirect)
        try:
            with opener.open(f"http://127.0.0.1:{httpd.server_address[1]}{path}") as response:
                return response.status, dict(response.headers), response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), b""
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_an_anonymous_report_request_is_sent_to_the_login(tmp_path):
    status, headers, _ = _get(tmp_path, _Console(), "/report_dba/page.html")

    assert status == 303
    assert headers["Location"] == "/dbabrain/login?next=/report_dba/page.html"


SIGNED_IN = {"web_user_id": 1, "username": "viewer", "user_level": 1}


def test_a_logged_in_user_gets_the_report(tmp_path):
    status, _, body = _get(tmp_path, _Console(session=SIGNED_IN), "/report_dba/page.html")

    assert status == 200 and b"report" in body


@pytest.mark.parametrize("path", ["/report_dba/page.html", "/report_dba/series.json", "/report_dba/page.html?date=2026-10-01"])
def test_a_report_asks_the_level_the_console_asks_of_its_viewers(tmp_path, path):
    """An account the console refuses by its level read every server's name, address and health in the reports (ORD 572 N-14)."""
    status, _, body = _get(tmp_path, _Console(session=SIGNED_IN, needs=10), path)
    assert status == 403 and b"report" not in body

    console = _Console(session=SIGNED_IN, needs=10)
    said = console.report_refusal(SIGNED_IN).body.decode("utf-8")
    assert "Reading the reports needs level 10; viewer is level 1." in said
    assert _get(tmp_path, _Console(session={**SIGNED_IN, "user_level": 10}, needs=10), "/report_dba/page.html")[0] == 200


@pytest.mark.parametrize("path, console", [
    ("/report_dba/page.html", {"session": SIGNED_IN}), ("/report_dba/nothing.html", {"session": SIGNED_IN}),
    ("/report_dba/", {"session": SIGNED_IN}), ("/report_dba/page.html", {}), ("/", {}),
    ("/report_dba/page.html", {"session": SIGNED_IN, "needs": 10}), ("/report_dba/page.html", None),
], ids=["a report", "no such report", "a folder", "sent to the login", "the root", "below the level", "without a console"])
def test_every_answer_of_the_listener_refuses_a_frame_and_a_guessed_type(tmp_path, path, console):
    _status, headers, _ = _get(tmp_path, None if console is None else _Console(**console), path)

    assert (headers["X-Frame-Options"], headers["X-Content-Type-Options"]) == ("DENY", "nosniff")


@pytest.mark.parametrize("name, said", [("a.js", "text/javascript"), ("a.css", "text/css"), ("a.json", "application/json"),
                                        ("a.svg", "image/svg+xml"), ("a.html", "text/html"), ("a.woff2", "font/woff2")])
def test_a_file_is_what_the_listener_says_not_what_the_machines_table_does(tmp_path, monkeypatch, name, said):
    """`nosniff` makes a browser believe the type: a Windows registry that calls a script plain text would stop every page's."""
    monkeypatch.setattr("mimetypes.guess_type", lambda *_a, **_k: ("text/plain", None))
    monkeypatch.setattr("mimetypes.guess_file_type", lambda *_a, **_k: ("text/plain", None), raising=False)
    (tmp_path / "report_dba").mkdir()
    (tmp_path / "report_dba" / name).write_text("x", encoding="utf-8")

    assert _get(tmp_path, None, f"/report_dba/{name}")[1]["Content-type"].split(";")[0] == said


def test_switched_off_the_reports_are_open_as_before(tmp_path):
    status, _, _ = _get(tmp_path, _Console(require=False), "/report_dba/page.html")

    assert status == 200


def test_the_listeners_root_opens_the_reports(tmp_path):
    """The operator, 2026-12-09 (1.523): *:8080/ opens /report_dba/* - the address alone is what people are
    given, and its root was a 403. With or without a console; the reports' own login guard applies there."""
    for console in (None, _Console()):
        status, headers, _ = _get(tmp_path, console, "/")
        assert status == 302 and headers["Location"] == "/report_dba/"
    assert _get(tmp_path, _Console(), "/?x=1")[1]["Location"] == "/report_dba/"


def test_a_directory_is_never_listed(tmp_path):
    status, _, _ = _get(tmp_path, None, "/report_dba/")

    assert status == 403
