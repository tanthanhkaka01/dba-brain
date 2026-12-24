"""``control capture-reports`` copies a node's report pages down, signed in, and only those (2.1, 1.523 S8).

The showcase is built from the worker's real pages, which sit behind the console's sign-in: the copy was a scratch
script on 2026-12-09, now this command. What it must hold: a refused sign-in stops it (a folder of login pages is
not a capture), a link outside the report root - the console, another host, a parent folder - is never fetched,
every data file a page names is fetched with it, and an earlier capture is moved aside, never deleted.
"""

from __future__ import annotations

import io
import urllib.parse
from datetime import datetime, timezone

import pytest

from dbabrain.control import capture_reports

BASE = "http://node.example:8080"
PAGES = {
    "/report_dba/": ('<a href="sla.html">SLA</a><a href="../console/">Console</a><a href="https://elsewhere.example/x">x</a>'
                     '<a href="/report_dba/backup.html">B</a><a href="index-usage.html">I</a>'),
    "/report_dba/sla.html": "<script>load('sla_data.json')</script><a href=\"../secret/up.html\">up</a>",
    "/report_dba/backup.html": ('<p>backups</p><a href="${esc(s.reportUrl)}">drawn by its script</a>'
                                '<a href="kit.html">kit</a>'),
    "/report_dba/sla_data.json": '{"ok": true}',
    # The list of index reports, as 2.7 writes it: its links stand in single quotes.
    "/report_dba/index-usage.html": "<table><tr><td><a href='index-usage_one.html'>ONE</a></td></tr></table>",
    "/report_dba/index-usage_one.html": "<p>indexes of one</p>",
    # What kit 1.19's scripts carry, as the 2.1.0 capture met it: links a script builds by joining strings, and a
    # comment showing markup. None is an address; the script's own src is.
    "/report_dba/kit.html": ("<script src=\"kit.js\">const icon = name => '<use href=\"' + SPRITE + '#' + name + '\">';\n"
                             "// <a href=\"big.jpg\" data-lightbox><img></a>\n"
                             "const a = '<a href=\"' + esc(c.href) + '\">';</script><!-- <img src=\"old.png\"> -->"),
    "/report_dba/kit.js": "",
}


class _Response(io.BytesIO):
    def __init__(self, url: str, body: str):
        super().__init__(body.encode("utf-8"))
        self._url = url

    def geturl(self) -> str:
        return self._url


class _Node:
    """The web host: a login form with a CSRF token, then the report root to a signed-in session only."""

    def __init__(self, password: str):
        self.password = password
        self.signed_in = False
        self.fetched: list[str] = []

    def open(self, url, data=None):
        path = urllib.parse.urlparse(url).path
        self.fetched.append(path)
        if path == "/console/login" and data is None:
            return _Response(url, '<input name="csrf" value="T1">')
        if path == "/console/login":
            form = urllib.parse.parse_qs(data.decode("utf-8"))
            if form.get("password") == [self.password] and form.get("csrf") == ["T1"]:
                self.signed_in = True
                return _Response(BASE + form["next"][0], PAGES["/report_dba/"])
            return _Response(BASE + "/console/login?failed=1", "login")
        assert self.signed_in, "nothing under the root before the sign-in"
        return _Response(url, PAGES[path])


def _capture(node, tmp_path, password="right"):
    return capture_reports.capture(base_url=BASE, reports_mount="report_dba", console_mount="console",
                                   username="viewer", password=password, output=tmp_path / "capture", opener=node,
                                   now=lambda: datetime(2026, 12, 9, 23, 0, tzinfo=timezone.utc))


def test_the_report_root_is_copied_with_the_data_its_pages_fetch(tmp_path):
    answer = _capture(_Node("right"), tmp_path)
    assert answer["written"] == ["backup.html", "index-usage.html", "index-usage_one.html", "index.html", "kit.html",
                                 "kit.js", "sla.html", "sla_data.json"]
    assert (tmp_path / "capture" / "sla_data.json").read_text(encoding="utf-8") == '{"ok": true}'
    assert answer["failed"] == [], "a link a script builds is not fetched as an address"
    assert "right" not in str(answer), "the password is never in the answer"


def test_a_page_linked_in_single_quotes_is_copied_too(tmp_path):
    """2.7's list of index reports quotes its links that way: 27 pages were left out, and the answer said none failed."""
    answer = _capture(_Node("right"), tmp_path)
    assert "index-usage_one.html" in answer["written"]


def test_a_link_inside_a_script_or_a_comment_is_not_an_address(tmp_path):
    """2.1.0's capture asked the node for `' + SPRITE + '`, `' + esc(c.href) + '` and `big.jpg` and exited 1."""
    node = _Node("right")
    answer = _capture(node, tmp_path)
    assert answer["failed"] == []
    assert "/report_dba/kit.js" in node.fetched, "the script's own src is fetched"
    assert not [path for path in node.fetched if "SPRITE" in path or "esc(" in path or path.endswith(("big.jpg", "old.png"))]


def test_a_link_outside_the_root_is_named_and_never_fetched(tmp_path):
    node = _Node("right")
    answer = _capture(node, tmp_path)
    assert set(answer["refused"]) == {"../console/", "https://elsewhere.example/x", "../secret/up.html"}
    assert not [path for path in node.fetched if path.startswith("/console/") and path != "/console/login"]
    assert "/secret/up.html" not in node.fetched


def test_a_refused_sign_in_stops_before_anything_is_written(tmp_path):
    with pytest.raises(capture_reports.CaptureError, match="refused"):
        _capture(_Node("right"), tmp_path, password="wrong")
    assert not (tmp_path / "capture").exists()


def test_an_earlier_capture_is_moved_aside_not_deleted(tmp_path):
    (tmp_path / "capture").mkdir()
    (tmp_path / "capture" / "old.html").write_text("old", encoding="utf-8")
    answer = _capture(_Node("right"), tmp_path)
    kept = tmp_path / "archive" / "capture_20261209T230000Z" / "old.html"
    assert answer["set_aside"] and kept.read_text(encoding="utf-8") == "old"
    assert not (tmp_path / "capture" / "old.html").exists()


def test_the_password_is_the_accounts_own_secret():
    assert capture_reports.secret_name("thanh") == "WEB_CONSOLE_THANH"
