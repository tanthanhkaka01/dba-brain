"""The report pages carry the assistant's corner box, for a signed-in reader at its level (2.1, 1.569).

The operator, 2026-12-11: *attach the AI Q&A and feedback box to the dbabrain report pages.* The box is
the kit's own (``k-assist``, kit 1.19.0) - the report pages already carry the kit - answered by this node's
console. What has to hold:

* the box is added as a page is served, for its reader - never written into the page: the same page is
  published where no console answers; a reader not signed in, or below ``web_min_level``, gets the page as it
  is on disk, and so does every reader of a node whose assistant is not configured;
* the page gets everything the kit needs to draw it there - the route, its rules, its icons - and the
  assistant's own name, not dbabrain.dev's assistant's;
* a question is queued for the assistant's job and the console waits for its answer on the row; one not taken
  in time is withdrawn and the reader told; a reader has one question open at a time;
* feedback is kept with who left it, once per nonce, at the box's pace; a field no person sees, filled, is
  answered as kept and kept nowhere;
* only a JSON request from a page of this listener, by a reader at the level, reaches either route.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from urllib.parse import urlencode

import pytest

from conftest import console_settings

from dbabrain.db.ai_assist_store import AiAssistStore
from dbabrain.db.config_store import ConfigStore
from dbabrain.db.web_auth_store import WebAuthStore
from dbabrain.lib import ai_assist as A
from dbabrain.lib import corner_box, page_frame, web_auth
from dbabrain.webhost import server
from dbabrain.webhost.app import Request, WebApp

PASSWORD = "console-password-1"
HOST = "worker:8080"


@pytest.fixture(autouse=True)
def cheap_kdf(monkeypatch):
    monkeypatch.setattr(web_auth, "PBKDF2_ITERATIONS", 1000)


def _console(tmp_path: Path, **settings) -> WebApp:
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    (data / A.FILE_NAME).write_text(json.dumps({**A.shipped_document(), "enabled": True, "api_key_ref": "K",
                                                "web_answer_wait_seconds": 10, **settings}), encoding="utf-8")
    store = tmp_path / "store.sqlite"
    auth = WebAuthStore(store)
    if not auth.has_any_user():
        auth.create_user(username="admin", password=PASSWORD, level=90)
        auth.create_user(username="viewer", password=PASSWORD, level=50)
    console = WebApp(auth_store=auth, config_store=ConfigStore(store), ai_store=AiAssistStore(store), data_dir=data,
                     log_dir=tmp_path, settings=console_settings())
    console._sleep = lambda seconds: None
    return console


#: The sign-in form's token as its page gives one, and the cookie that comes with it (2.7.0.79).
LOGIN_TOKEN = "a-token-as-the-sign-in-page-gives-one-000"


def _sign_in(console: WebApp, username: str) -> str:
    response = console.handle(Request(
        method="POST", path="/dbabrain/login",
        body=urlencode({"csrf": LOGIN_TOKEN, "username": username, "password": PASSWORD}).encode(),
        headers={"content-type": "application/x-www-form-urlencoded", "cookie": f"dbabrain_session_login={LOGIN_TOKEN}"},
        client_ip="10.0.0.5"))
    assert response.status == 303
    return next(v for n, v in response.headers if n == "Set-Cookie").split(";")[0]


def _post(console: WebApp, route: str, cookie: str, body: dict, **headers: str):
    response = console.handle(Request(
        method="POST", path=f"/dbabrain/api/assist/{route}", body=json.dumps(body).encode("utf-8"),
        headers={"cookie": cookie, "content-type": "application/json", "host": HOST,
                 "origin": f"http://{HOST}", "sec-fetch-site": "same-origin", "user-agent": "Edge", **headers},
        client_ip="10.0.0.5"))
    return response.status, json.loads(response.body.decode("utf-8"))


def _talk(*questions: str) -> dict:
    messages = []
    for question in questions:
        messages += [{"role": "user", "content": question}, {"role": "assistant", "content": "ok"}]
    return {"messages": messages[:-1], "lang": "en", "page": "/report_dba/backup-restore.html"}


def _feedback(nonce: str = "nonce-0001", **changes) -> dict:
    return {"kind": "bug", "message": "The calendar is cut off.", "email": "", "page": "/report_dba/x.html",
            "lang": "en", "nonce": nonce, "website": "", **changes}


# --------------------------------------------------------------------------- #
# The page
# --------------------------------------------------------------------------- #
def _report_page() -> str:
    """A framed report page, finished as every report is: kit.js in its head."""
    return page_frame.finish('<!doctype html><html lang="en"><head><title>Backups</title></head><body>'
                             '<div class="k-app"><main><p>The backups.</p></main></div></body></html>')


def test_a_report_page_is_given_the_box_the_kit_draws_in_the_assistants_name():
    page = corner_box.with_corner_box(_report_page(), api="/dbabrain/api/assist/", name="Phanes")
    assert 'data-k-assist="/dbabrain/api/assist/"' in page
    assert '<script type="application/json" id="k-assist">' in page
    assert ".k-assist__launch" in page and ".k-assist__panel" in page, "the box's rules, which the page did not name"
    for icon in ("robot", "chat-circle-dots", "x", "paper-plane-right"):
        assert f'id="{icon}"' in page
    assert "Phanes - dbabrain's assistant" in page and "I'm Phanes" in page
    # Once: a page already marked is left as it is, and a page without the kit has nothing to draw it.
    assert corner_box.with_corner_box(page, api="/x/", name="Phanes") == page
    assert corner_box.with_corner_box("<html><body>plain</body></html>", api="/x/", name="Phanes") == (
        "<html><body>plain</body></html>")


def test_the_box_is_for_a_signed_in_reader_at_its_level_on_a_node_whose_assistant_is_configured(tmp_path):
    console = _console(tmp_path)
    admin = console.current_session(Request(method="GET", path="/", headers={"cookie": _sign_in(console, "admin")}))
    viewer = console.current_session(Request(method="GET", path="/", headers={"cookie": _sign_in(console, "viewer")}))
    assert console.corner_box(admin) == {"api": "/dbabrain/api/assist/", "name": A.shipped_document()["assistant_name"],
                                         "contact": console.corner_box(admin)["contact"]}
    assert console.corner_box(viewer) is None, "below web_min_level (90 as shipped)"
    assert console.corner_box(None) is None
    assert _console(tmp_path, web_min_level=50).corner_box(viewer) is not None
    assert _console(tmp_path, web_min_level=None).corner_box(admin) is None
    assert _console(tmp_path, enabled=False).corner_box(admin) is None


class _Handler:
    """Just enough of the report handler to serve one page: the path, the headers and what it wrote."""

    def __init__(self, handler_class, path: str, cookie: str = "") -> None:
        self.handler = handler_class.__new__(handler_class)
        self.handler.path = path
        self.handler.command = "GET"
        self.handler.headers = {"Cookie": cookie} if cookie else {}
        self.handler.client_address = ("10.0.0.5", 1)
        self.handler.directory = None
        self.sent: list[tuple[str, str]] = []
        self.handler.send_response = lambda status, *a: self.sent.append(("status", str(status)))
        self.handler.send_header = lambda name, value: self.sent.append((name, value))
        self.handler.end_headers = lambda: None

    def body(self) -> str:
        opened = self.handler._sealed_head()
        return opened.read().decode("utf-8") if isinstance(opened, io.BytesIO) else ""


def test_the_web_host_adds_the_box_as_it_serves_a_page_and_never_to_the_file(tmp_path):
    console = _console(tmp_path)
    reports = tmp_path / "reports"
    reports.mkdir()
    page = reports / "backup-restore.html"
    page.write_text(_report_page(), encoding="utf-8")
    handler_class = server.make_handler(directory=str(reports), mount="report_dba", latest="x.html",
                                        latest_glob="*_x.html", root=reports, console=console, strip_mount=True)
    handler_class.translate_path = lambda self, path: str(reports / Path(path.split("?")[0]).name)

    signed_in = _Handler(handler_class, "/report_dba/backup-restore.html", _sign_in(console, "admin"))
    served = signed_in.body()
    assert 'data-k-assist="/dbabrain/api/assist/"' in served
    assert ("Cache-Control", "no-store") in signed_in.sent, "the box is this reader's: never cached for another"
    assert "data-k-assist=\"/" not in page.read_text(encoding="utf-8")
    # Below the level, or not signed in: the file as it is, served by the standard handler.
    assert _Handler(handler_class, "/report_dba/backup-restore.html", _sign_in(console, "viewer")).body() == ""
    assert _Handler(handler_class, "/report_dba/backup-restore.html").body() == ""


# --------------------------------------------------------------------------- #
# The question
# --------------------------------------------------------------------------- #
def test_a_question_waits_for_the_jobs_answer_on_its_row(tmp_path):
    console = _console(tmp_path)
    cookie = _sign_in(console, "admin")
    store = console.ai

    def answer(_seconds):
        row = store.queued_web_questions(limit=1)[0]
        assert store.take_web_question(row["ai_web_question_id"])
        store.finish_web_question(row["ai_web_question_id"], status="answered", answer_text="Two failed.",
                                  reason="", ai_request_id=None)

    console._sleep = answer
    status, body = _post(console, "chat", cookie, _talk("Which backups failed?"))
    assert status == 200 and body["text"] == "Two failed."
    row = store.web_question(body["question_id"])
    assert row["web_username"] == "admin" and row["web_user_level"] == 90 and row["turn"] == 1
    assert row["page"] == "/report_dba/backup-restore.html" and row["client_ip"] == "10.0.0.5"
    assert row["user_agent"] == "Edge" and row["question"] == "Which backups failed?"
    # The talk's later question is its second turn: the job continues the conversation.
    console._sleep = answer
    _post(console, "chat", cookie, _talk("Which backups failed?", "And why?"))
    assert store.web_question(body["question_id"] + 1)["turn"] == 2


def test_a_question_nobody_takes_is_withdrawn_and_the_reader_told(tmp_path):
    console = _console(tmp_path)
    moments = iter(range(0, 1000, 5))
    console._clock = lambda: next(moments)
    status, body = _post(console, "chat", _sign_in(console, "admin"), _talk("anyone?"))
    assert status == 200 and "withdrawn" in body["text"] and "APP-TELEGRAM-AI" in body["text"]
    row = console.ai.web_question(body["question_id"])
    assert row["status"] == "expired" and "not taken within 10 s" in row["reason"]


def test_a_reader_has_one_question_open_at_a_time(tmp_path):
    console = _console(tmp_path)
    cookie = _sign_in(console, "admin")
    console.ai.ask_on_the_web(web_username="admin", web_user_level=90, question="first", page="", lang="en")
    status, body = _post(console, "chat", cookie, _talk("second"))
    assert status == 429 and body["reason"] == "rate"


# --------------------------------------------------------------------------- #
# Feedback
# --------------------------------------------------------------------------- #
def test_feedback_is_kept_with_who_left_it_once_and_at_the_boxs_pace(tmp_path):
    console = _console(tmp_path, web_feedback_per_hour=2)
    cookie = _sign_in(console, "admin")
    assert _post(console, "feedback", cookie, _feedback("nonce-0001")) == (200, {"state": "ok"})
    assert _post(console, "feedback", cookie, _feedback("nonce-0001")) == (200, {"state": "ok"}), "a retry, kept once"
    assert _post(console, "feedback", cookie, _feedback("nonce-0002"))[1] == {"state": "ok"}
    status, body = _post(console, "feedback", cookie, _feedback("nonce-0003"))
    assert status == 429 and body["state"] == "busy"
    rows = console.ai.recent_feedback()
    assert len(rows) == 2
    kept = rows[-1]
    assert kept["kind"] == "bug" and kept["message"] == "The calendar is cut off." and kept["web_username"] == "admin"
    assert kept["web_user_level"] == 90 and kept["client_ip"] == "10.0.0.5" and kept["state"] == "new"
    assert kept["app_version"] and kept["node_host"]
    # An admin reads it on the console's AI page, beside every question.
    page = console.handle(Request(method="GET", path="/dbabrain/ai", headers={"cookie": cookie})).body.decode("utf-8")
    assert "Left in the report pages&#x27; box" in page or "Left in the report pages' box" in page
    assert "The calendar is cut off." in page


def test_a_filled_field_no_person_sees_is_answered_as_kept_and_kept_nowhere(tmp_path):
    console = _console(tmp_path)
    assert _post(console, "feedback", _sign_in(console, "admin"), _feedback(website="http://spam")) == (
        200, {"state": "ok"})
    assert console.ai.recent_feedback() == []


# --------------------------------------------------------------------------- #
# Who reaches the routes
# --------------------------------------------------------------------------- #
def test_only_a_json_request_from_this_listener_by_a_reader_at_the_level_reaches_the_box(tmp_path):
    console = _console(tmp_path)
    admin = _sign_in(console, "admin")
    assert _post(console, "feedback", _sign_in(console, "viewer"), _feedback())[0] == 403
    assert _post(console, "feedback", admin, _feedback(), origin="http://elsewhere.example")[0] == 403
    assert _post(console, "feedback", admin, _feedback(), **{"sec-fetch-site": "cross-site"})[0] == 403
    assert _post(console, "feedback", admin, _feedback(), **{"content-type": "text/plain"})[0] == 403
    assert _post(console, "feedback", admin, _feedback(kind="spam"))[0] == 400
    assert _post(console, "chat", admin, {"messages": [{"role": "assistant", "content": "hi"}]})[1]["reason"] == "bad"
    anonymous = console.handle(Request(method="POST", path="/dbabrain/api/assist/chat", body=b"{}",
                                       headers={"content-type": "application/json"}))
    assert anonymous.status == 401
    off = _console(tmp_path, web_min_level=None)
    assert _post(off, "chat", _sign_in(off, "admin"), _talk("x"))[1]["reason"] == "off"
    assert console.ai.recent_feedback() == []
