"""The sign-in form carries a token, as every other form of the console does (2.7.0.79, ORD 572 N-14).

Before a session there is no session token, so the one form without a lock was the sign-in: a page anywhere could post its own
author's username and password here, and the person whose browser it was went on working signed in as somebody else. The
token is in the form and in a cookie of that browser, and nothing of it is kept on the node.
"""

from __future__ import annotations

import re
from urllib.parse import urlencode

import pytest

from conftest import console_settings

from dbabrain.db.web_auth_store import WebAuthStore
from dbabrain.lib import web_auth
from dbabrain.webhost import app as app_module
from dbabrain.webhost.app import Request, WebApp

PASSWORD = "correct-horse-battery"
COOKIE = "dbabrain_session_login"


@pytest.fixture
def console(tmp_path, monkeypatch) -> WebApp:
    monkeypatch.setattr(web_auth, "PBKDF2_ITERATIONS", 1000)
    monkeypatch.setattr(app_module.time, "sleep", lambda _seconds: None)
    auth = WebAuthStore(tmp_path / "store.sqlite")
    auth.create_user(username="ana", password=PASSWORD, level=50, actor="test")
    return WebApp(auth_store=auth, config_store=None, settings=console_settings())


def opened(console: WebApp, cookie: str = "") -> tuple[str, str, str]:
    """``(the form's token, the cookie, its whole header)`` of the sign-in page a browser opens."""
    response = console.handle(Request(method="GET", path="/dbabrain/login", headers={"cookie": cookie} if cookie else {}))
    header = next(value for name, value in response.headers if name == "Set-Cookie")
    return re.search(r'name="csrf" value="([^"]*)"', response.body.decode())[1], header.split(";")[0], header


def posted(console: WebApp, fields: dict, cookie: str = "", password: str = PASSWORD):
    return console.handle(Request(
        method="POST", path="/dbabrain/login", body=urlencode({"username": "ana", "password": password, **fields}).encode(),
        headers={"content-type": "application/x-www-form-urlencoded", **({"cookie": cookie} if cookie else {})}, client_ip="10.0.0.5"))


def session_of(response) -> list[str]:
    return [value for name, value in response.headers if name == "Set-Cookie" and value.startswith("dbabrain_session=")]


def test_a_person_who_opened_the_page_signs_in(console):
    token, cookie, header = opened(console)

    response = posted(console, {"csrf": token}, cookie)
    assert response.status == 303 and session_of(response)
    assert "HttpOnly" in header and "SameSite=Lax" in header and "Path=/dbabrain/login" in header


@pytest.mark.parametrize("fields, cookie", [
    ({}, ""), ({"csrf": "x" * 43}, ""), ({}, f"{COOKIE}={'x' * 43}"), ({"csrf": "y" * 43}, f"{COOKIE}={'x' * 43}"),
    ({"csrf": ""}, f"{COOKIE}="), ({"csrf": "short"}, f"{COOKIE}=short"), ({"csrf": "é" * 43}, f"{COOKIE}={'x' * 43}"),
], ids=["neither", "no cookie", "no field", "another's", "both empty", "both too short", "no token at all"])
def test_a_form_this_console_did_not_give_signs_nobody_in(console, fields, cookie):
    response = posted(console, fields, cookie)

    assert response.status == 403 and not session_of(response)
    assert "Sign in again" in response.body.decode()
    assert console.auth.recent_attempts(limit=10) == [], "no password was tried, and nobody is a step nearer to a lock"


def test_the_page_that_refuses_gives_a_form_that_works(console):
    refused = posted(console, {})
    token = re.search(r'name="csrf" value="([^"]*)"', refused.body.decode())[1]
    cookie = next(value for name, value in refused.headers if name == "Set-Cookie").split(";")[0]

    assert 'value="ana"' in refused.body.decode(), "the name typed is kept"
    assert posted(console, {"csrf": token}, cookie).status == 303


def test_a_wrong_password_keeps_the_form_good(console):
    token, cookie, _header = opened(console)

    assert posted(console, {"csrf": token}, cookie, password="wrong").status == 401
    assert posted(console, {"csrf": token}, cookie).status == 303


def test_a_second_tab_does_not_end_the_first_ones_form(console):
    token, cookie, _header = opened(console)

    assert opened(console, cookie)[0] == token
    assert posted(console, {"csrf": token}, cookie).status == 303


def test_a_cookie_that_is_no_token_is_not_written_into_the_page(console):
    token, _cookie, _header = opened(console, f'{COOKIE}="><script>alert(1)</script>')

    assert re.fullmatch(r"[A-Za-z0-9_-]{32,}", token)


def test_either_node_behind_the_proxy_answers_the_others_form(console, tmp_path):
    token, cookie, _header = opened(console)
    other = WebApp(auth_store=WebAuthStore(tmp_path / "store.sqlite"), config_store=None, settings=console_settings())

    assert posted(other, {"csrf": token}, cookie).status == 303
