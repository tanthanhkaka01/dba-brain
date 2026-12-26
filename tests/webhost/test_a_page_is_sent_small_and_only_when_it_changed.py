"""A report page leaves the web host compressed, and is not sent again to a browser that holds it.

The largest page of an estate is 22 MB of table rows and one server's data file 5 MB: both went out as they are, each time
they were opened. Compressed they are a tenth. And a sealed node's pages (sealed at rest, opened as they are served) were sent
whole to a browser that asked ``If-Modified-Since``, where a clear file is answered with 304.

What must not change with it: the bytes the reader ends up with, who may read them, a client that takes no compression, and
the page that carries the assistant's box for its one reader, which no browser may keep.
"""

from __future__ import annotations

import email.utils
import gzip
import http.client
import os
import threading
from contextlib import contextmanager
from http.server import ThreadingHTTPServer

import pytest

from conftest import console_settings

from dbabrain.lib import sealed_tree
from dbabrain.webhost import server

PAGE = ("<!doctype html><title>Backups</title>" + "<tr><td>APP.dbo.Orders</td><td>never</td></tr>" * 400).encode()
DATA = b'{"series":[' + b",".join(b"[1766448000,42.5]" for _ in range(900)) + b"]}"
SEALED = b"age-encryption.org/v1\n"


@pytest.fixture()
def root(tmp_path, monkeypatch):
    """A report root of a clear page and data file, and the same two sealed: opened only through ``read_opened``."""
    reports = tmp_path / "report_dba"
    reports.mkdir()
    (reports / "page.html").write_bytes(PAGE)
    (reports / "data.json").write_bytes(DATA)
    (reports / "sealed.html").write_bytes(SEALED + PAGE[::-1])
    (reports / "sealed.json").write_bytes(SEALED + DATA[::-1])
    (reports / "index.html").write_bytes(SEALED + PAGE[::-1])
    (reports / "small.html").write_bytes(b"<p>one line</p>")
    (reports / "logo.png").write_bytes(b"\x89PNG" + b"\0" * 5000)
    opened: list[str] = []

    def read_opened(path):
        opened.append(os.path.basename(str(path)))
        return open(path, "rb").read()[len(SEALED):][::-1]

    monkeypatch.setattr(sealed_tree, "file_is_sealed", lambda path: open(path, "rb").read(len(SEALED)) == SEALED)
    monkeypatch.setattr(sealed_tree, "read_opened", read_opened)
    return reports, opened


@contextmanager
def _listener(reports, console=None):
    handler = server.make_handler(directory=str(reports.parent), mount="report_dba", latest="latest.html",
                                  latest_glob="*_never.html", root=reports, console=console)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        yield httpd.server_address[1]
    finally:
        httpd.shutdown()
        httpd.server_close()


def _ask(port: int, path: str, method: str = "GET", **headers: str):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request(method, path, headers={name.replace("_", "-"): value for name, value in headers.items()})
    answer = connection.getresponse()
    body = answer.read()
    connection.close()
    return answer.status, answer.headers, body


@pytest.mark.parametrize(("name", "whole", "kind"), [("page.html", PAGE, "text/html"), ("sealed.html", PAGE, "text/html"),
                                                    ("data.json", DATA, "application/json"),
                                                    ("sealed.json", DATA, "application/json")])
def test_a_browser_that_takes_it_gets_the_page_compressed_and_whole(root, name, whole, kind):
    with _listener(root[0]) as port:
        status, headers, body = _ask(port, f"/report_dba/{name}", Accept_Encoding="gzip, deflate, br")
    assert status == 200 and headers["Content-Encoding"] == "gzip" and headers["Vary"] == "Accept-Encoding"
    assert int(headers["Content-Length"]) == len(body) < len(whole) / 5
    assert gzip.decompress(body) == whole
    assert headers["Content-Type"] == kind and headers["Last-Modified"] and headers["X-Content-Type-Options"] == "nosniff"


@pytest.mark.parametrize("accepts", [None, "identity", "br, deflate", "gzip;q=0", "gzip; q=0.0, identity"])
@pytest.mark.parametrize("name", ["page.html", "sealed.html"])
def test_a_client_that_takes_no_gzip_gets_the_bytes_as_they_are(root, name, accepts):
    with _listener(root[0]) as port:
        status, headers, body = _ask(port, f"/report_dba/{name}", **({"Accept_Encoding": accepts} if accepts else {}))
    assert status == 200 and headers["Content-Encoding"] is None and body == PAGE


def test_what_compressing_does_not_help_is_sent_as_it_is(root):
    with _listener(root[0]) as port:
        for name in ("small.html", "logo.png"):
            status, headers, body = _ask(port, f"/report_dba/{name}", Accept_Encoding="gzip")
            assert status == 200 and headers["Content-Encoding"] is None and body == (root[0] / name).read_bytes(), name


def test_a_head_says_what_the_page_would_and_sends_none_of_it(root):
    with _listener(root[0]) as port:
        _, said, nothing = _ask(port, "/report_dba/sealed.html", method="HEAD", Accept_Encoding="gzip")
        _, headers, body = _ask(port, "/report_dba/sealed.html", Accept_Encoding="gzip")
    assert nothing == b"" and said["Content-Length"] == headers["Content-Length"] == str(len(body))


@pytest.mark.parametrize("name", ["sealed.json", "data.json", "sealed.html"])
def test_a_page_the_browser_holds_is_answered_without_it_and_without_opening_it(root, name):
    reports, opened = root
    with _listener(reports) as port:
        held = _ask(port, f"/report_dba/{name}", Accept_Encoding="gzip")[1]["Last-Modified"]
        opened.clear()
        status, headers, body = _ask(port, f"/report_dba/{name}", Accept_Encoding="gzip", If_Modified_Since=held)
    assert (status, body, opened) == (304, b"", []) and headers["X-Frame-Options"] == "DENY"


def test_a_page_built_again_is_sent_again(root):
    reports, _ = root
    page = reports / "sealed.html"
    with _listener(reports) as port:
        held = _ask(port, "/report_dba/sealed.html")[1]["Last-Modified"]
        newer = os.stat(page).st_mtime + 1
        os.utime(page, (newer, newer))
        status, headers, body = _ask(port, "/report_dba/sealed.html", If_Modified_Since=held)
    assert status == 200 and body == PAGE and headers["Last-Modified"] != held


@pytest.mark.parametrize("asked", ["yesterday", "", "0", "Wed, 99 Foo 2026 99:99:99 GMT"])
def test_a_date_that_is_none_is_answered_with_the_page(root, asked):
    with _listener(root[0]) as port:
        assert _ask(port, "/report_dba/sealed.html", If_Modified_Since=asked)[0] == 200


class _Console:
    """A console that lets one reader in, and gives them the assistant's box when it has one."""

    prefix = "/dbabrain"

    def __init__(self, session, box=None):
        from dbabrain.webhost.app import WebApp

        self.settings = console_settings(reports_require_login=True)
        self.report_refusal = WebApp(auth_store=None, config_store=None, settings=self.settings).report_refusal
        self._session, self._box = session, box

    def owns(self, path):
        return path.startswith(self.prefix)

    def current_session(self, request):
        return self._session

    def corner_box(self, session):
        return self._box


def test_a_reader_who_is_not_signed_in_is_not_told_that_their_copy_is_good(root):
    with _listener(root[0], _Console(None)) as port:
        status, headers, body = _ask(port, "/report_dba/sealed.html", Accept_Encoding="gzip",
                                     If_Modified_Since=email.utils.formatdate(usegmt=True))
    assert status == 303 and "/login" in headers["Location"] and body == b""


def test_a_page_with_the_readers_box_is_compressed_and_never_kept(root, monkeypatch):
    from dbabrain.lib import corner_box

    monkeypatch.setattr(corner_box, "with_corner_box", lambda page, **box: page + "<!-- the box -->")
    console = _Console({"user_level": 90}, box={"api": "/dbabrain/api/assist/", "name": "Phanes"})
    with _listener(root[0], console) as port:
        status, headers, body = _ask(port, "/report_dba/sealed.html", Accept_Encoding="gzip",
                                     If_Modified_Since=email.utils.formatdate(usegmt=True))
    assert status == 200 and gzip.decompress(body) == PAGE + b"<!-- the box -->"
    assert headers["Cache-Control"] == "no-store" and headers["Last-Modified"] is None


@pytest.mark.parametrize("accepts", ["gzip", "identity"])
def test_the_folder_without_its_slash_is_sent_on_to_it(root, accepts):
    """Served there, the landing page's links - ``backup.html`` - led to ``/backup.html``, a 404 each."""
    with _listener(root[0]) as port:
        status, headers, _ = _ask(port, "/report_dba", Accept_Encoding=accepts)
        assert status == 301 and headers["Location"] == "/report_dba/"
        assert _ask(port, "/report_dba/")[2] == PAGE
