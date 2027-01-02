"""The web console: login, session cookie, the dashboard, config editing, and running an app.

The web host used to serve files and nothing else. This is the part of it that has state — who is
logged in, what they are allowed to do, and what they change — and it is deliberately kept as a
**pure request -> response function** rather than a set of methods on an ``http.server`` handler:

    :meth:`WebApp.handle` takes a :class:`Request` and returns a :class:`Response`.

That is what lets the whole console be tested offline, with no socket, no browser and no live
store — the same rule the rest of the suite follows. :mod:`dbabrain.webhost.server` is the only
place that knows about sockets, and all it does is translate.

**Sessions are cookies over a store row, three months long.** The cookie carries `Max-Age`, not a
session lifetime, which is the entire reason closing Chrome or Firefox does not log anyone out:
a session cookie (no Max-Age) is discarded on exit by design. The cookie holds a random token;
the store holds only its fingerprint (:mod:`dbabrain.lib.web_auth`), so the table cannot be replayed.

**Authorisation is a level, 1..100**, the same ladder ``telegram_users.user_type`` uses, checked
against the ``min_level_*`` settings in ``data/webhost_config.json``. Viewing needs the lowest;
editing config and running an app need more.

**This module decides nothing about config or about running.** Editing goes through
:mod:`dbabrain.db.config_edit`, which is also what the CLI calls, so a record saved from a browser
is validated by exactly the rules a record saved from a shell is. "Run now" writes a row through
:mod:`dbabrain.db.run_requests` and the **daemon** starts the command — the console never spawns a
process, because the daemon owns the reaper, the log scope and the forwarded key, and a second
executor would have none of them.

Two rules hold for every state-changing request here, and both are checked before the work:

* **the CSRF token** must match the one issued with the session. Combined with ``SameSite=Lax`` on
  the cookie, a cross-site POST cannot both arrive with credentials and carry the token.
* **the level** must reach the gate for that action. Refusals are 403 with the reason, not a
  redirect: an operator who cannot do a thing needs to be told which level it takes.
"""

from __future__ import annotations

from dbabrain.lib import errors
import importlib.util

import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote

from dbabrain.lib import field_names
from dbabrain.lib import web_auth
from dbabrain.lib import web_proxy
from dbabrain.lib.time_window import TimeWindow, window_of
from dbabrain.lib.timezone import format_display
from dbabrain.webhost import pages

#: Where the console lives, under the same server that publishes the reports. A prefix rather than
#: the root so the existing ``/report_dba/`` URLs keep working untouched.
DEFAULT_MOUNT = "dbabrain"

_COOKIE_MAX_BYTES = 4096
#: Bound on a submitted config record. Generous next to the largest real one (a metric definition
#: with every variant, ~6 KB) and small enough that a runaway paste cannot fill the store.
_MAX_PAYLOAD_BYTES = 256 * 1024

#: How many log lines a page holds, and the ceiling a caller may ask for. 100 is what fits on a
#: screen without scrolling past it; the ceiling stops a hand-written request pulling a whole log
#: into memory in one response.
LOG_PAGE_SIZE = 100
LOG_PAGE_MAX = 1000

#: The app whose page carries the log viewer. See ``WebApp._logs_panel``.
LOG_VIEWER_APP = "logging_ops"



def _app_is_installed(block: dict[str, Any]) -> bool:
    """Is the package this block describes actually present in this install?

    The block definitions come from configuration, which describes the whole toolkit; a
    distribution may carry a subset of it. A console that lists an app which is not installed sends
    somebody to a page that cannot work, and the same defect was already found and fixed once in
    the `dbabrain` dispatcher, which advertised twelve apps and could run five.

    A block naming nothing, or naming something that is not a package, is kept: a missing
    `app_code` is a configuration question and hiding the block would hide the question.
    """
    code = str(block.get("app_code") or "").strip()
    if not code:
        return True
    try:
        return importlib.util.find_spec(f"dbabrain.{code}") is not None
    except (ImportError, AttributeError, ValueError):
        # `find_spec` raises rather than returning None when a parent package is missing.
        return False



#: The sign-in form's token as ``web_auth.new_csrf_token`` makes one - what a browser's cookie is read as, or not at all.
_LOGIN_TOKEN = re.compile(r"[A-Za-z0-9_-]{32,128}")


def safe_next(target: str, *, default: str) -> str:
    """Where to send a user after login: a path on this site, or ``default``.

    Never an absolute URL from a form field - that is an open redirect, and a login page is
    exactly where one gets used. "Starts with /" was the whole check, and `//evil.example`
    (protocol-relative) and `/\\evil.example` (browsers read `\\` as `/`) both pass it.
    """
    text = str(target or "")
    if (not text.startswith("/") or text.startswith("//") or "\\" in text
            or any(ord(char) < 0x20 or ord(char) == 0x7F for char in text)):
        return default
    return text


class WebAppError(errors.OperationFailed):
    """The console cannot serve a request as configured."""


class Refused(Exception):
    """A request is refused with a status and a reason the operator can act on."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass
class Request:
    """One HTTP request, reduced to what the console actually reads."""

    method: str
    path: str
    query: dict[str, list[str]] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    client_ip: str = ""

    @property
    def form_all(self) -> dict[str, list[str]]:
        """The urlencoded body as ``parse_qs`` gives it — every value, not just the first.

        The config grid needs this: a checkbox posts a hidden "false" *and* its own "true" when
        ticked, and only the last value is the answer. Flattening to the first would make every
        checkbox permanently false.
        """
        content_type = str(self.headers.get("content-type", "")).lower()
        if "application/x-www-form-urlencoded" not in content_type:
            return {}
        return parse_qs(self.body.decode("utf-8", errors="replace"), keep_blank_values=True)

    @property
    def form(self) -> dict[str, str]:
        """A urlencoded body as a flat mapping. Empty for anything else."""
        return {key: values[0] for key, values in self.form_all.items()}

    @property
    def json_body(self) -> dict[str, Any]:
        try:
            payload = json.loads(self.body.decode("utf-8") or "{}")
        except ValueError:
            return {}
        return payload if isinstance(payload, dict) else {}

    def cookie(self, name: str) -> str:
        """One cookie value, parsed from the raw header.

        Hand-parsed rather than via ``http.cookies``: that module raises on a malformed cookie,
        and a browser carrying some other site's junk in the header must not turn every request
        into a 500.
        """
        raw = str(self.headers.get("cookie", ""))
        for part in raw.split(";"):
            key, _, value = part.strip().partition("=")
            if key.strip() == name:
                return value.strip()
        return ""

    @property
    def first(self) -> dict[str, str]:
        """The query string as a flat mapping."""
        return {key: values[0] for key, values in self.query.items() if values}


@dataclass
class Response:
    status: int = 200
    body: bytes = b""
    content_type: str = "text/html; charset=utf-8"
    headers: list[tuple[str, str]] = field(default_factory=list)

    @classmethod
    def html(cls, markup: str, *, status: int = 200) -> "Response":
        return cls(status=status, body=markup.encode("utf-8"))

    @classmethod
    def json(cls, payload: Any, *, status: int = 200) -> "Response":
        return cls(status=status,
                   body=json.dumps(payload, ensure_ascii=False, default=str, indent=1).encode("utf-8"),
                   content_type="application/json; charset=utf-8")

    @classmethod
    def redirect(cls, location: str, *, status: int = 303) -> "Response":
        # 303 rather than 302: after a POST the browser must follow with GET, which is what stops
        # a refresh on the dashboard re-submitting the form that got there.
        return cls(status=status, body=b"", headers=[("Location", location)])

    def with_cookie(self, name: str, value: str, *, max_age: int | None = None,
                    secure: bool = False, samesite: str = "Lax", path: str = "/") -> "Response":
        parts = [f"{name}={value}", f"Path={path}", "HttpOnly", f"SameSite={samesite}"]
        if max_age is not None:
            # Max-Age, not Expires, and never omitted: a cookie without one is a *session* cookie
            # that the browser throws away when it closes. That single missing attribute is the
            # difference between "log in once a quarter" and "log in every morning".
            parts.append(f"Max-Age={int(max_age)}")
        if secure:
            parts.append("Secure")
        header = "; ".join(parts)
        if len(header.encode("utf-8")) > _COOKIE_MAX_BYTES:
            raise WebAppError("session cookie is too large to set.")
        self.headers.append(("Set-Cookie", header))
        return self


def _stated_level(block: dict[str, Any], name: str) -> int:
    """The level the file states, as it states it. One it does not state is refused by name: a level the code made up
    would open or close the console with nobody having said so."""
    value = block.get(name)
    if isinstance(value, bool) or not isinstance(value, int):
        raise errors.InvalidConfig(
            f"data/webhost_config.json: web.{name} states no level ({value!r}), and none is assumed. `python -m "
            "dbabrain.common.cli upgrade-config '{\"steps\": [\"console-levels\"], \"dry_run\": false}'` writes the one this "
            "console ran on.")
    return value


@dataclass(frozen=True, kw_only=True)
class WebSettings:
    """The ``web`` block of ``data/webhost_config.json``. The five levels are the file's alone; the rest has defaults."""

    mount: str = DEFAULT_MOUNT
    cookie_name: str = "dbabrain_session"
    session_days: int = web_auth.DEFAULT_SESSION_DAYS
    cookie_secure: bool = False
    cookie_samesite: str = "Lax"
    max_failed_logins: int = 8
    lockout_minutes: int = 15
    max_failed_logins_per_ip: int = 5
    min_level_view: int
    min_level_read_config: int
    min_level_edit: int
    min_level_run: int
    min_level_admin: int
    #: The report pages share the console's listener and origin. They carry server names, IPs,
    #: versions and health, and were readable by anyone who could reach the port. On by default;
    #: ``false`` restores the old open behaviour for an estate that puts its own authentication
    #: in front.
    reports_require_login: bool = True
    #: The reverse proxy's own address: the one peer whose word for the client's address is believed
    #: (`lib.web_proxy`). Stated by the node, never by the code - empty means no proxy is in front,
    #: and then no forwarded address is read from anybody.
    proxy_address: str = ""

    @classmethod
    def from_payload(cls, payload: dict[str, Any] | None) -> "WebSettings":
        block = dict((payload or {}).get("web") or {})
        levels = {name: _stated_level(block, name) for name in (
            "min_level_view", "min_level_read_config", "min_level_edit", "min_level_run", "min_level_admin")}
        defaults = cls(**levels)
        return cls(
            **levels,
            mount=str(block.get("mount") or defaults.mount).strip("/") or defaults.mount,
            cookie_name=str(block.get("cookie_name") or defaults.cookie_name),
            session_days=int(block.get("session_days") or defaults.session_days),
            cookie_secure=bool(block.get("cookie_secure", defaults.cookie_secure)),
            cookie_samesite=str(block.get("cookie_samesite") or defaults.cookie_samesite),
            max_failed_logins=int(block.get("max_failed_logins", defaults.max_failed_logins)),
            lockout_minutes=int(block.get("lockout_minutes", defaults.lockout_minutes)),
            max_failed_logins_per_ip=int(block.get("max_failed_logins_per_ip",
                                                   defaults.max_failed_logins_per_ip)),
            reports_require_login=bool(block.get("reports_require_login",
                                                 defaults.reports_require_login)),
            proxy_address=web_proxy.parse_proxy_address(block.get(web_proxy.PROXY_ADDRESS_FIELD),
                                                        source="webhost_config.json"),
        )


class WebApp:
    """The console. Holds the stores it reads and nothing per-request."""

    def __init__(self, *, auth_store, config_store, ops_store=None, request_store=None,
                 ai_store=None, data_dir: str | Path | None = None, log_dir: str | Path | None = None,
                 settings: WebSettings, now: Any = None, scheduler: Any = None,
                 schedules_here: Any = None) -> None:
        self.auth = auth_store
        self.config = config_store
        # Whether this node holds the scheduler lease right now (the proxy step): a callable answering
        # `db.scheduler_commands.schedules_here` - one read of the lease row. It is all the health
        # path asks; `scheduler` below reads the whole status for a page a person opens, and is too
        # much to run for a proxy that asks every few seconds. Without it the health path answers that
        # it does not know, which a proxy reads as "not this node".
        self.schedules_here = schedules_here
        # How this node reads the scheduler lease: a callable answering
        # `db.scheduler_commands.report`. Every node serves its own console, so the page of a node
        # that stands by must say that the schedule below is run by the other one, and which.
        # Optional for the reason the stores below are: without it the page says nothing of it.
        self.scheduler = scheduler
        # The AI assistant's five tables (`AiAssistStore`). Optional: without it the AI page says the
        # assistant is not set up here, which is a state, not a failure.
        self.ai = ai_store
        # The DbaBrainStore that job_runs lives in. Optional so a test can build a console without
        # one; the dashboard then shows the schedule without the run history rather than failing.
        self.ops_store = ops_store
        # The "run now" queue. Optional for the same reason — without it the run buttons are
        # absent rather than broken.
        self.requests = request_store
        self.data_dir = Path(data_dir) if data_dir else None
        # Where this node writes its logs. The console reads them straight off disk rather than
        # out of the store: these are the running logs, written by every app process, and nothing
        # ships them anywhere.
        self.log_dir = Path(log_dir) if log_dir else None
        self.settings = settings
        if self.prefix == web_proxy.HEALTH_PATH:
            # The health path is asked with no login and answered before any page: a console mounted
            # on it would have its own first page answered "holder" or "standby". Checked here, where
            # the mount is final - a `serve --console-mount` replaces the file's.
            raise WebAppError(f"the console's mount {self.settings.mount!r} is the path the console answers its "
                              f"node's state on ({web_proxy.HEALTH_PATH}): mount the console under another name "
                              "(web.mount of webhost_config.json, or serve --console-mount).")
        # Which mount the *same listener* publishes the reports under. Set by `server.serve` from
        # the `--mount` it is actually serving, deliberately not read from a config key: a second
        # copy of "where the reports are" is how the console ends up linking at a path nothing
        # answers on. Empty until the server says, and an empty one shows no report links rather
        # than guessing - not configured is a state, not a failure.
        self.reports_mount = ""
        #: The directory those reports are served from, so the console can offer only the pages
        #: that actually exist. Set by `server.serve` alongside the mount. Without it the sidebar
        #: linked all three stable pages unconditionally, and on a node that had only ever run the
        #: index report that was **three 404s with labels on them** - measured, by the same rule
        #: this file already states two lines up.
        self.reports_root = None
        self._now = now or (lambda: datetime.now(timezone.utc))
        #: How the box's question waits for its answer (2.1) - a test stands its own in, and waits for nothing.
        self._sleep = time.sleep
        self._clock = time.monotonic

    # ------------------------------------------------------------------ #
    # Routing
    # ------------------------------------------------------------------ #
    @property
    def prefix(self) -> str:
        return f"/{self.settings.mount}"

    @property
    def reports_prefix(self) -> str:
        """Root-relative path to the published pages, or "" when this node serves none.

        Root-relative on purpose. The console and the reports are two mounts on one listener, so
        a link between them never needs a host - which is what stops it going stale the way
        `report_base_url` did when the estate moved (see docs/06_reports_app.md).
        """
        mount = str(self.reports_mount or "").strip("/")
        return f"/{mount}" if mount else ""

    @property
    def report_links(self) -> list[tuple[str, str]]:
        """The published pages that exist right now, as (label, root-relative href).

        Checked per request rather than at startup: a page generated an hour after the console
        started should appear, and three `stat` calls are not a cost worth caching against that.
        """
        prefix = self.reports_prefix
        if not prefix:
            return []
        root = Path(self.reports_root) if self.reports_root else None
        return [(label, f"{prefix}/{page}") for label, page in pages.REPORT_PAGES
                if root is None or (root / page).exists()]

    def owns(self, path: str) -> bool:
        """Is this a console URL? Everything else belongs to the static report server."""
        return path == web_proxy.HEALTH_PATH or path == self.prefix or path.startswith(f"{self.prefix}/")

    def handle(self, request: Request) -> Response:
        """Route one request. Never raises: an unexpected failure is a page, not a traceback.

        The catch-all is deliberate. This process also serves the inventory reports, and an
        exception escaping into ``http.server`` closes the connection with no response at all —
        which looks to an operator exactly like the worker being down.
        """
        if request.path == web_proxy.HEALTH_PATH:
            return self.health()
        route = request.path[len(self.prefix):].strip("/")
        segments = [part for part in route.split("/") if part]
        try:
            return self._route(segments, request)
        except Refused as exc:
            if segments[:1] == ["api"]:
                return Response.json({"error": exc.message}, status=exc.status)
            return Response.html(
                pages.error_page("Not allowed", exc.message, prefix=self.prefix),
                status=exc.status)
        except Exception as exc:  # noqa: BLE001 - see docstring.
            return Response.html(pages.error_page(
                "Something went wrong", str(exc), prefix=self.prefix), status=500)

    def health(self) -> Response:
        """Whether this node holds the scheduler lease: one word, and the status a proxy reads it by.

        ``200 holder`` for the node that schedules; ``503 standby`` for one that stands by; ``503
        unknown`` when the lease could not be read - the store did not answer, or this console was
        given no way to ask. A node that does not know is not the node to send people to: the proxy
        in front of two nodes sends them to a ``200`` only, and says so itself when there is none.

        **No login, and nothing in the answer but that word.** It is asked by a proxy, before any
        session exists, and so by anybody who reaches the port: not the node's identity, not a host
        name, not a version, not the reason a store did not answer - an error's text names the store's
        address. Whoever is signed in reads all of that on the console's first page.
        """
        state = web_proxy.UNKNOWN
        if self.schedules_here is not None:
            try:
                state = web_proxy.HOLDER if self.schedules_here() else web_proxy.STANDBY
            except Exception:  # noqa: BLE001 - whatever stopped the read, the answer is the same word.
                state = web_proxy.UNKNOWN
        return Response(status=200 if state == web_proxy.HOLDER else 503, body=f"{state}\n".encode("ascii"),
                        content_type="text/plain; charset=utf-8")

    def _route(self, segments: list[str], request: Request) -> Response:
        head = segments[0] if segments else ""
        if head == "login":
            return self._post_login(request) if request.method == "POST" else self._get_login(request)
        if head == "logout":
            # Only a form posted from this console signs out. A GET did, with no token, so any page
            # - an <img src> on a wiki - could end a user's session.
            if request.method != "POST":
                return Response.redirect(f"{self.prefix}/")
            return self._post_logout(request)

        session = self.current_session(request)
        if session is None:
            # Everything past this point needs an account. An API path answers 401 with JSON so a
            # fetch() sees an error instead of parsing a login page as data.
            if head == "api":
                return Response.json({"error": "not authenticated"}, status=401)
            return Response.redirect(f"{self.prefix}/login?next={quote(request.path)}")

        if head == "password":
            return self._route_password(request, session)
        if session.get("must_change_password"):
            # The first-run admin/admin (or an account an admin reset) does nothing else first.
            if head == "api":
                return Response.json({"error": "change your password first"}, status=403)
            return Response.redirect(f"{self.prefix}/password")

        # Parsed and never checked before: raising it hid nothing.
        self._require_level(session, self.settings.min_level_view, "Viewing the console")
        # The pages decide whether to show the Administration links from the session itself.
        session["can_admin"] = self._can(session, self.settings.min_level_admin)
        # ... and what to call the assistant's page and its link (0.38.0). Read only for the one
        # who is shown them, and on each request: a node renames its assistant by editing the
        # field, with no restart.
        session["assistant_name"] = self.assistant_name() if session["can_admin"] else ""
        if not segments or head == "dashboard":
            return self._get_overview(request, session)
        if head == "users":
            return self._route_users(segments[1:], request, session)
        if head == "ai":
            return self._route_ai(segments[1:], request, session)
        if head == "app":
            return self._get_app(segments[1:], request, session)
        if head == "config":
            return self._route_config(segments[1:], request, session)
        if head == "apps":
            return self._route_apps(segments[1:], request, session)
        if head == "api":
            return self._route_api(segments[1:], request, session)
        return Response.html(
            pages.error_page("Not found", f"No console page at /{'/'.join(segments)}.",
                             prefix=self.prefix),
            status=404)

    def _route_api(self, rest: list[str], request: Request, session: dict[str, Any]) -> Response:
        name = rest[0] if rest else ""
        if name == "session":
            return Response.json({
                "username": session["username"],
                "display_name": session["display_name"],
                "level": session["user_level"],
                "expires_at": session["expires_at"],
            })
        if name == "apps":
            return Response.json({"apps": self.app_blocks()})
        if name == "config":
            return Response.json(self._api_config(request, session))
        if name == "assist":
            return self._route_assist(rest[1:], request, session)
        if name == "logs":
            # Logs carry what every app printed - hosts, errors, at worst a secret an app let slip.
            # Admin only.
            if not self._can(session, self.settings.min_level_admin):
                return Response.json({"error": f"reading logs needs level {self.settings.min_level_admin}"},
                                     status=403)
            return Response.json(self._api_logs(request))
        return Response.json({"error": f"no api endpoint /{'/'.join(rest)}"}, status=404)

    # ------------------------------------------------------------------ #
    # Session
    # ------------------------------------------------------------------ #
    def current_session(self, request: Request) -> dict[str, Any] | None:
        token = request.cookie(self.settings.cookie_name)
        if not token:
            return None
        return self.auth.resolve_session(token)

    @property
    def _login_cookie(self) -> str:
        return f"{self.settings.cookie_name}_login"

    def _login_page(self, request: Request, *, status: int = 200, **shown: Any) -> Response:
        """The sign-in form with its own token - before a session there is none to carry one.

        Without it a page anywhere could post somebody else's username and password here, and whoever had it open went on
        working signed in as them. The same value goes into the form and into a cookie of this browser, and
        :meth:`_post_login` asks for both alike: a foreign page can neither read the one nor send the other. Nothing is
        kept on the node, so either node behind a proxy answers a form the other one gave - and a browser keeps its value,
        so a second tab does not end the first one's form.
        """
        token = request.cookie(self._login_cookie)
        if not _LOGIN_TOKEN.fullmatch(token):
            token = web_auth.new_csrf_token()
        page = pages.login_page(prefix=self.prefix, first_run=not self.auth.has_any_user() or self.auth.bootstrap_pending(), csrf=token, **shown)
        return Response.html(page, status=status).with_cookie(
            self._login_cookie, token, secure=self.settings.cookie_secure,
            samesite=self.settings.cookie_samesite, path=f"{self.prefix}/login")

    def _get_login(self, request: Request) -> Response:
        if self.current_session(request) is not None:
            return Response.redirect(f"{self.prefix}/")
        return self._login_page(request, next_url=request.first.get("next", ""))

    def _route_password(self, request: Request, session: dict[str, Any]) -> Response:
        """Change one's own password - forced at the first sign-in of the bootstrap admin.

        Only the hash is stored, in this store. A recoverable copy in the secret store would now be
        out of date, so the account's ``password_ref`` is cleared rather than left pointing at it.
        """
        forced = bool(session.get("must_change_password"))
        if request.method != "POST":
            return Response.html(pages.password_page(prefix=self.prefix, session=session, forced=forced))
        self._require_csrf(request, session)
        form = request.form
        current, new, again = (form.get("current_password", ""), form.get("new_password", ""),
                               form.get("new_password_again", ""))
        error = ""
        user, _reason = self.auth.authenticate(
            username=session["username"], password=current, client_ip=request.client_ip,
            user_agent=request.headers.get("user-agent", ""),
            max_failed=self.settings.max_failed_logins, lockout_minutes=self.settings.lockout_minutes,
            max_failed_per_ip=self.settings.max_failed_logins_per_ip)
        if user is None:
            error = "The current password is wrong."
        elif new != again:
            error = "The two new passwords are not the same."
        elif new == current:
            error = "The new password must differ from the current one."
        else:
            try:
                web_auth.check_password_quality(new)
            except web_auth.WebAuthError as exc:
                error = str(exc)
        if error:
            return Response.html(pages.password_page(prefix=self.prefix, session=session,
                                                     forced=forced, error=error), status=400)
        self.auth.set_password(username=session["username"], password=new,
                               actor=session["username"], revoke_sessions=True, password_ref="",
                               must_change_password=False)
        # Every session of the account ended with the change; this browser gets a fresh one.
        issued = self.auth.issue_session(
            web_user_id=int(session["web_user_id"]), session_days=self.settings.session_days,
            client_ip=request.client_ip, user_agent=request.headers.get("user-agent", ""))
        return Response.redirect(f"{self.prefix}/?password_changed=1").with_cookie(
            self.settings.cookie_name, issued["token"], max_age=issued["max_age_seconds"],
            secure=self.settings.cookie_secure, samesite=self.settings.cookie_samesite)

    def _post_login(self, request: Request) -> Response:
        from dbabrain.db.web_auth_store import REASON_IP_THROTTLED, REASON_LOCKED, SHIPPED_PASSWORD

        form = request.form
        held = request.cookie(self._login_cookie)
        if not _LOGIN_TOKEN.fullmatch(held) or not web_auth.tokens_match(form.get("csrf", ""), held):
            # Before the password is looked at: a form this console did not give tries nobody's, and is counted
            # against nobody.
            return self._login_page(request, status=403, next_url=form.get("next", ""), username=form.get("username", ""),
                                    error="This sign-in page had expired, or came from somewhere else. Sign in again.")
        user, reason = self.auth.authenticate(
            username=form.get("username", ""),
            password=form.get("password", ""),
            client_ip=request.client_ip,
            user_agent=request.headers.get("user-agent", ""),
            max_failed=self.settings.max_failed_logins,
            lockout_minutes=self.settings.lockout_minutes,
            max_failed_per_ip=self.settings.max_failed_logins_per_ip,
        )
        if user is not None and int(user["must_change_password"] or 0) and form.get("password", "") == SHIPPED_PASSWORD:
            # admin / admin, made by a visit before 2.11 and never signed in to: anybody on the network knows it.
            return self._login_page(request, status=403, next_url=form.get("next", ""), username=form.get("username", ""),
                                    error="This account still has the password it was shipped with, which opens nothing any more. "
                                          "`dbabrain webhost bootstrap-admin`, on the machine that runs dbabrain, gives it another.")
        if user is None:
            # One message for every failure except the lockout. A lockout has to be
            # distinguishable or the user retries forever against a door that will not open for
            # fifteen minutes; the rest stay identical so the form cannot be used to find out who
            # has an account.
            # A throttled address is told the same way, and for the same reason: it is a door
            # that will not open for a while, whoever is asking.
            message = ("Too many failed attempts. This account is locked for "
                       f"{self.settings.lockout_minutes} minutes.") if reason == REASON_LOCKED \
                else ("Too many failed attempts from this address. Try again in "
                      f"{self.settings.lockout_minutes} minutes.") if reason == REASON_IP_THROTTLED \
                else "Wrong username or password."
            # A failed login must not be instant: it is the cheapest possible rate limit against
            # a script, and a person notices nothing.
            time.sleep(0.4)
            return self._login_page(request, status=401, next_url=form.get("next", ""), error=message,
                                    username=form.get("username", ""))

        issued = self.auth.issue_session(
            web_user_id=int(user["web_user_id"]),
            session_days=self.settings.session_days,
            client_ip=request.client_ip,
            user_agent=request.headers.get("user-agent", ""),
        )
        # A sign-in that names no page lands on the reports when this listener serves them (2.1): what people
        # come for; the console is one link away, at the reports' menu foot.
        target = safe_next(form.get("next") or "", default=f"{self.reports_prefix or self.prefix}/")
        return Response.redirect(target).with_cookie(
            self.settings.cookie_name, issued["token"],
            max_age=issued["max_age_seconds"],
            secure=self.settings.cookie_secure,
            samesite=self.settings.cookie_samesite,
        )

    def _post_logout(self, request: Request) -> Response:
        token = request.cookie(self.settings.cookie_name)
        session = self.current_session(request)
        if session is not None:
            # The same token every other form carries. A session already gone has nothing to
            # protect, and its browser still gets the cookie cleared below.
            self._require_csrf(request, session)
        if token:
            self.auth.revoke_session(token, reason="logout")
        # Max-Age=0 clears it. Setting the same attributes it was written with matters: a browser
        # matches a cookie for deletion on name, path and domain, not on value.
        return Response.redirect(f"{self.prefix}/login").with_cookie(
            self.settings.cookie_name, "", max_age=0,
            secure=self.settings.cookie_secure, samesite=self.settings.cookie_samesite)

    # ------------------------------------------------------------------ #
    # Guards
    # ------------------------------------------------------------------ #
    def _require_level(self, session: dict[str, Any], needed: int, action: str) -> None:
        if int(session["user_level"]) < int(needed):
            raise Refused(403, f"{action} needs level {needed}; "
                               f"{session['username']} is level {session['user_level']}.")

    def report_refusal(self, session: dict[str, Any]) -> Response | None:
        """The page a signed-in user below ``min_level_view`` gets in place of a report; ``None`` for one who may read it.

        The reports asked for a session and not for its level: an account kept out of the console by its level read
        every server's name, address and health there."""
        try:
            self._require_level(session, self.settings.min_level_view, "Reading the reports")
        except Refused as exc:
            return Response.html(pages.error_page("Not allowed", exc.message, prefix=self.prefix), status=exc.status)
        return None

    def _require_csrf(self, request: Request, session: dict[str, Any]) -> None:
        """Every state-changing POST carries the session's token.

        The cookie is ``SameSite=Lax``, so a cross-site POST already arrives without credentials
        and fails at the session check. This is the second lock, for the cases SameSite does not
        cover — a same-site page an attacker managed to get content onto.
        """
        supplied = request.form.get("csrf") or request.json_body.get("csrf") or \
            request.headers.get("x-csrf-token", "")
        if not web_auth.tokens_match(str(supplied), str(session.get("csrf_token") or "")):
            raise Refused(403, "This form has expired or came from somewhere else. "
                               "Reload the page and try again.")

    # ------------------------------------------------------------------ #
    # Config: read, edit, retire
    # ------------------------------------------------------------------ #
    def _route_config(self, rest: list[str], request: Request,
                      session: dict[str, Any]) -> Response:
        from dbabrain.db.config_edit import ConfigEditError

        if not rest:
            return Response.redirect(f"{self.prefix}/")
        source_file = rest[0]

        if request.method == "POST":
            self._require_csrf(request, session)
            self._require_level(session, self.settings.min_level_edit, "Editing config")
            try:
                return self._post_config(source_file, rest[1:], request, session)
            except ConfigEditError as exc:
                return Response.html(
                    pages.error_page("That change was refused", str(exc), prefix=self.prefix,
                                     back=f"{self.prefix}/config/{quote(source_file)}"),
                    status=400)

        self._require_config_read(session, source_file)
        if len(rest) == 1:
            return self._get_config_file(source_file, request, session)
        if len(rest) == 3:
            collection, item_key = rest[1], rest[2]
            if item_key == "new":
                return self._get_config_record(source_file, collection, None, session)
            return self._get_config_record(source_file, collection, item_key, session)
        return Response.html(
            pages.error_page("Not found", "No such config page.", prefix=self.prefix), status=404)

    def _config_view(self, source_file: str, *, include_retired: bool = False) -> dict[str, Any]:
        """One config file as the page needs it: its records grouped by collection.

        Shared by the file's own page and by an app page that opens its only file inline, so the
        two cannot drift into showing different things about the same file.
        """
        source = self._source_row(source_file)
        rows = self.config.list_items(source_file=source_file, include_inactive=include_retired)
        if not rows and source is None:
            raise Refused(404, f"{source_file} is not mirrored into the store. "
                               "Run sync-config, or check data/config_catalog.json.")
        groups: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            groups.setdefault(str(row["collection"]), []).append({
                "item_key": str(row["item_key"]),
                "label": str(row["label"] or ""),
                "revision": int(row["revision"]),
                "is_active": int(row["is_active"]),
                "updated_at": str(row["updated_at"]),
                "updated_by": str(row["updated_by"] or ""),
                "payload": json.loads(row["item_json"]),
            })
        return {
            "source_file": source_file,
            "display_name": str(source["display_name"]) if source is not None else source_file,
            "description": str(source["description"]) if source is not None else "",
            "app_code": str(source["app_code"]) if source is not None else "",
            "groups": groups,
            "showing_retired": include_retired,
        }

    def _get_config_file(self, source_file: str, request: Request,
                         session: dict[str, Any]) -> Response:
        from dbabrain.db.config_sync import DOCUMENT_COLLECTION

        view = self._config_view(source_file,
                                 include_retired=request.first.get("retired") == "1")
        return Response.html(pages.config_file_page(
            prefix=self.prefix,
            report_links=self.report_links, session=session, blocks=self.app_blocks(),
            source_file=view["source_file"], display_name=view["display_name"],
            description=view["description"], app_code=view["app_code"],
            groups=view["groups"], document_collection=DOCUMENT_COLLECTION,
            can_edit=self._can(session, self.settings.min_level_edit),
            showing_retired=view["showing_retired"],
        ))

    def _get_config_record(self, source_file: str, collection: str, item_key: str | None,
                           session: dict[str, Any]) -> Response:
        from dbabrain.db.config_edit import record_history
        from dbabrain.db.config_sync import DOCUMENT_COLLECTION, collection_spec, spec_for

        spec = spec_for(source_file, data_dir=self.data_dir)
        column = collection_spec(spec, collection)
        payload: Any = {}
        history: list[dict[str, Any]] = []
        if item_key is not None:
            row = self.config.get_item(source_file=source_file, collection=collection,
                                       item_key=item_key)
            if row is None:
                raise Refused(404, f"No active record '{item_key}' in "
                                   f"{source_file}:{collection}.")
            payload = json.loads(row["item_json"])
            history = record_history(self.config, source_file=source_file, collection=collection,
                                     item_key=item_key)
        elif column is not None:
            # A new record starts from the shape of an existing one: an empty box would make the
            # operator rediscover which fields the collection needs, and getting one wrong is a
            # refusal at save time rather than a hint at edit time.
            payload = self._blank_record(source_file, collection, column)

        source = self._source_row(source_file)
        return Response.html(pages.config_record_page(
            prefix=self.prefix,
            report_links=self.report_links, session=session, blocks=self.app_blocks(),
            app_code=str(source["app_code"]) if source is not None else "",
            source_file=source_file, collection=collection,
            item_key=item_key, payload=payload, history=history,
            key_fields=list(column.key_fields) if column is not None else [],
            is_document=(collection == DOCUMENT_COLLECTION),
            can_edit=int(session["user_level"]) >= self.settings.min_level_edit,
        ))

    def _post_config(self, source_file: str, rest: list[str], request: Request,
                     session: dict[str, Any]) -> Response:
        from dbabrain.db import config_edit

        form = request.form
        collection = rest[0] if rest else form.get("collection", "")
        item_key = rest[1] if len(rest) > 1 else None
        action = rest[2] if len(rest) > 2 else form.get("action", "save")
        back = f"{self.prefix}/config/{quote(source_file)}"

        if action == "delete":
            if item_key is None:
                raise Refused(400, "Which record should be retired?")
            self._require_sensitive_confirmation(source_file, collection, item_key, None, request, session)
            config_edit.delete_record(
                self.config, source_file=source_file, collection=collection, item_key=item_key,
                actor=session["username"], data_dir=self.data_dir,
                note=form.get("note", ""))
            return Response.redirect(f"{back}?retired_ok=1")

        payload = self._submitted_payload(request)
        if payload is None:
            # `null` is no record - and None below means a retirement, which asks less.
            raise Refused(400, "A config record must be a JSON object; got null.")
        self._require_sensitive_confirmation(source_file, collection, item_key, payload,
                                             request, session)

        result = config_edit.save_record(
            self.config, source_file=source_file, collection=collection, payload=payload,
            item_key=item_key if item_key not in (None, "new") else None,
            actor=session["username"], data_dir=self.data_dir, note=form.get("note", ""))
        return Response.redirect(
            f"{back}/{quote(collection)}/{quote(result['item_key'])}?saved={result['action']}")

    def _require_sensitive_confirmation(self, source_file: str, collection: str,
                                        item_key: str | None, payload: Any, request: Request,
                                        session: dict[str, Any]) -> None:
        """A change to what runs, or to who may run it, needs admin level and the password again.
        ``payload`` is the submitted record, ``None`` for a retirement.

        See :mod:`dbabrain.lib.config_exec_fields`. The password is checked against the account
        in this session, so a script running in the operator's browser - the XSS case - cannot
        make the change without knowing it.
        """
        import json as _json

        from dbabrain.lib.config_exec_fields import sensitive_changes

        before = None
        if item_key not in (None, "new"):
            row = self.config.get_item(source_file=source_file, collection=collection,
                                       item_key=item_key)
            if row is not None:
                before = _json.loads(row["item_json"] or "{}")
        changed = sensitive_changes(source_file, before, payload)
        if not changed:
            return
        what = ", ".join(changed)
        self._require_level(session, self.settings.min_level_admin, f"Changing {what}")
        password = request.form.get("confirm_password") or ""
        user, _reason = self.auth.authenticate(
            username=session["username"], password=password, client_ip=request.client_ip,
            user_agent=request.headers.get("user-agent", ""),
            max_failed=self.settings.max_failed_logins,
            lockout_minutes=self.settings.lockout_minutes)
        if user is None:
            raise Refused(403, f"Changing {what} decides what runs on the worker, or who may run it: "
                               "enter your password in the confirmation box and save again.")

    def _require_password_again(self, request: Request, session: dict[str, Any], what: str) -> None:
        """The signed-in user's own password, typed again, before a change to who may do what.

        Checked against the account in this session, so a script running in the operator's browser
        - the XSS case - cannot make the change without knowing it. A wrong password counts as a
        failed sign-in, like any other.
        """
        user, _reason = self.auth.authenticate(
            username=session["username"], password=request.form.get("confirm_password") or "",
            client_ip=request.client_ip, user_agent=request.headers.get("user-agent", ""),
            max_failed=self.settings.max_failed_logins,
            lockout_minutes=self.settings.lockout_minutes)
        if user is None:
            raise Refused(403, f"{what} needs your password in the confirmation box.")

    # ------------------------------------------------------------------ #
    # Users (Administration)
    # ------------------------------------------------------------------ #
    def role_table(self) -> list[tuple[str, int]]:
        return web_auth.roles(view=self.settings.min_level_view, read_config=self.settings.min_level_read_config,
                              run=self.settings.min_level_run, admin=self.settings.min_level_admin)

    def _route_users(self, rest: list[str], request: Request, session: dict[str, Any]) -> Response:
        """Accounts, managed from the console - Grafana's *Users* page, on this console's levels.

        Accounts could once only be managed with ``webhost.cli``; the basic functions - add a user,
        set permissions - are in the console too. Reading the list is an admin's too: who can sign
        in, and when they last did, is not for every viewer.

        The rules every change keeps: admin level and the actor's password again; nobody grants a
        level above their own or touches an account above their own; nobody lowers or disables
        their own account here (another admin does - a slip would lock its owner out); and the last
        active admin is never lowered or disabled. Disabling and a password reset end the account's
        sessions (the store does it); a level change applies at the next request, because a
        session reads its level from the account.
        """
        self._require_level(session, self.settings.min_level_admin, "Managing users")
        if request.method != "POST":
            return self._users_page(request, session)
        self._require_csrf(request, session)
        form = request.form
        try:
            if not rest:
                return self._create_user(form, request, session)
            if len(rest) == 2 and rest[1] in ("level", "password", "signout", "disable"):
                return self._change_user(rest[0], rest[1], form, request, session)
        except web_auth.WebAuthError as exc:
            return self._users_page(request, session, error=str(exc), status=400)
        except Exception as exc:  # noqa: BLE001 - the store's own refusals read as the page's error.
            from dbabrain.db.web_auth_store import WebAuthError as StoreAuthError

            if isinstance(exc, StoreAuthError):
                return self._users_page(request, session, error=str(exc), status=400)
            raise
        return Response.html(pages.error_page("Not found", f"No user action /users/{'/'.join(rest)}.",
                                              prefix=self.prefix), status=404)

    #: How many requests one page of the AI list shows.
    AI_PAGE_ROWS = 50

    def assistant_name(self) -> str:
        """The assistant's name as this node's ``data/ai_assist.json`` states it, or ``""``.

        The same field the Telegram job reads (``assistant_name``), read from the file as the
        console's own settings are - never a name of this module's. No file, an unreadable one or
        one that states no name is the assistant *not configured* here: the page and its link then
        say what they are, without a name.
        """
        if self.data_dir is None:
            return ""
        from dbabrain.lib import ai_assist as ai_assist_rules

        try:
            document = ai_assist_rules.load_document(self.data_dir / ai_assist_rules.FILE_NAME)
        except (OSError, ValueError, errors.InvalidConfig):
            # A file its model refuses (2.2) cannot be read: here that is the assistant not configured.
            return ""
        return ai_assist_rules.stated_name(document)

    # ------------------------------------------------------------------ #
    # The report pages' corner box (2.1)
    # ------------------------------------------------------------------ #
    #: How often a question in the box looks for its answer while it waits.
    ASSIST_POLL_SECONDS = 1.0

    def assist_settings(self) -> Any:
        """The assistant's settings as this node's ``data/ai_assist.json`` states them, or ``None``: no file, one the
        assistant could not run on, or ``enabled`` false - the box is then *not configured*, a state."""
        if self.data_dir is None:
            return None
        from dbabrain.lib import ai_assist as ai_assist_rules

        try:
            document = ai_assist_rules.load_document(self.data_dir / ai_assist_rules.FILE_NAME)
            settings = ai_assist_rules.parse_ai_assist(document)
        except (OSError, ValueError, errors.DbaBrainError):
            return None
        return settings if settings.enabled else None

    def corner_box(self, session: dict[str, Any] | None) -> dict[str, Any] | None:
        """What the web host adds to a report page it serves this reader (``lib.corner_box.with_corner_box``), or
        ``None``: no box for a reader who is not signed in, has a password to change, or is below ``web_min_level`` -
        and none on a node whose assistant is not configured or whose console has no store for it."""
        if session is None or session.get("must_change_password") or self.ai is None:
            return None
        settings = self.assist_settings()
        if settings is None or settings.web_min_level is None:
            return None
        if int(session.get("user_level") or 0) < int(settings.web_min_level):
            return None
        return {"api": f"{self.prefix}/api/assist/", "name": settings.assistant_name,
                "contact": [{"icon": "arrow-up-right", "label": "The web console",
                             "text": "Runs, logs, configuration - and every question asked here, for an admin",
                             "href": f"{self.prefix}/"}]}

    def _route_assist(self, rest: list[str], request: Request, session: dict[str, Any]) -> Response:
        """``POST api/assist/chat`` and ``api/assist/feedback`` - the kit's corner box on the report pages.

        The kit reads ``{text}`` or ``{reason}`` (``client``, ``rate``, ``spent``, ``off``, ``bad``) from the first and
        ``{state}`` (``ok``, ``busy``, ``off``) from the second, so every refusal here answers in those words, with
        ``error`` saying why for a person reading the response."""
        from dbabrain.lib import corner_box as box

        name = rest[0] if len(rest) == 1 else ""
        feedback = name == "feedback"
        refused = "state" if feedback else "reason"
        if name not in ("chat", "feedback"):
            return Response.json({"error": f"no api endpoint /assist/{'/'.join(rest)}"}, status=404)
        if request.method != "POST":
            return Response.json({refused: "bad", "error": "POST only"}, status=405)
        settings = self.assist_settings()
        if self.ai is None or settings is None or settings.web_min_level is None:
            return Response.json({refused: "off", "error": "the assistant's box is not configured on this node"},
                                 status=404)
        if int(session["user_level"]) < int(settings.web_min_level):
            return Response.json({refused: "off", "error": f"the box needs level {settings.web_min_level}; "
                                                         f"{session['username']} is level {session['user_level']}"},
                                 status=403)
        if not box.same_origin(request.headers):
            return Response.json({refused: "bad", "error": "a JSON request from a page of this listener"}, status=403)
        try:
            asked = box.feedback_of(request.json_body) if feedback else box.question_of(request.json_body)
        except box.BoxRequestRefused as exc:
            return Response.json({refused: "bad", "error": str(exc)}, status=400)
        reader = {"web_username": str(session["username"]), "web_user_name": str(session.get("display_name") or ""),
                  "web_user_level": int(session["user_level"]), "client_ip": request.client_ip,
                  "user_agent": str(request.headers.get("user-agent") or "")[:400]}
        if feedback:
            return self._assist_feedback(asked, reader, settings)
        return self._assist_question(asked, reader, settings)

    def _assist_feedback(self, asked: dict[str, Any], reader: dict[str, Any], settings: Any) -> Response:
        import socket

        from dbabrain.lib.version import __version__

        if asked.pop("website"):
            # A field no person sees, filled: a script. Answered as kept, kept nowhere (dbabrain.dev's rule).
            return Response.json({"state": "ok"})
        state = self.ai.leave_feedback(per_hour=int(settings.web_feedback_per_hour), **asked, **reader,
                                       node_host=socket.gethostname(), app_version=__version__)
        if state == "busy":
            return Response.json({"state": "busy", "error": f"{settings.web_feedback_per_hour} messages an hour"},
                                 status=429)
        return Response.json({"state": "ok"})

    def _assist_question(self, asked: dict[str, Any], reader: dict[str, Any], settings: Any) -> Response:
        """Queue the question for the assistant's job and wait for its answer on the row - never run the assistant
        here: the job holds the limits, the key and the tools, and the console never starts a process."""
        name = settings.assistant_name
        if self.ai.open_web_question(reader["web_username"]) is not None:
            return Response.json({"reason": "rate", "error": f"{name} is still answering your last question"},
                                 status=429)
        question_id = self.ai.ask_on_the_web(**asked, **reader)
        deadline = self._clock() + int(settings.web_answer_wait_seconds)
        while True:
            row = self.ai.web_question(question_id) or {}
            if row.get("status") in ("answered", "failed"):
                return Response.json({"text": str(row.get("answer_text") or "") or "(no answer)",
                                      "question_id": question_id})
            if self._clock() >= deadline:
                break
            self._sleep(self.ASSIST_POLL_SECONDS)
        wait = int(settings.web_answer_wait_seconds)
        if self.ai.withdraw_web_question(question_id, reason=f"not taken within {wait} s"):
            return Response.json({"text": (
                f"{name} did not take this question within {wait} s, so it was withdrawn and nothing was spent on "
                "it. The assistant's job (APP-TELEGRAM-AI) may be stopped, or busy with other questions - ask "
                "again in a minute."), "question_id": question_id})
        return Response.json({"text": (
            f"{name} is still working on this question after {wait} s. Its answer is kept (question "
            f"{question_id}): ask again in a minute, or read it on the console's AI page."),
            "question_id": question_id})

    def _route_ai(self, rest: list[str], request: Request, session: dict[str, Any]) -> Response:
        """The AI assistant: what it cost, and every question it was asked (0.35.0).

        The assistant's admin page: usage by day, user and model, then each question with its whole
        transcript - every message, API call and tool run. An admin's page, like *Users*: the
        transcripts are what people asked, in their words, and what the tools read. Read-only;
        nothing here changes the assistant.
        """
        self._require_level(session, self.settings.min_level_admin, "Reading the AI assistant's record")
        if request.method != "GET":
            raise Refused(405, "The AI assistant's page is read-only.")
        common = dict(prefix=self.prefix, session=session, blocks=self.app_blocks(),
                      report_links=self.report_links)
        if self.ai is None:
            return Response.html(pages.ai_page(**common, usage=None, requests=[], days=0, by="day",
                                               page=1, has_more=False))
        if rest:
            if len(rest) != 1 or not rest[0].isdigit():
                return Response.html(pages.error_page("Not found", f"No AI page /ai/{'/'.join(rest)}.",
                                                      prefix=self.prefix), status=404)
            from dbabrain.db.ai_assist_store import AiAssistStoreError

            try:
                transcript = self.ai.transcript(int(rest[0]))
            except AiAssistStoreError as exc:
                return Response.html(pages.error_page("Not found", str(exc), prefix=self.prefix,
                                                      back=f"{self.prefix}/ai"), status=404)
            return Response.html(pages.ai_request_page(**common, transcript=transcript))
        query = request.first
        days = _bounded_int(query.get("days"), default=30, low=1, high=366)
        by = query.get("by") if query.get("by") in ("day", "user", "model") else "day"
        page = _bounded_int(query.get("page"), default=1, low=1, high=100000)
        rows = self.ai.recent_requests(limit=self.AI_PAGE_ROWS + 1, offset=(page - 1) * self.AI_PAGE_ROWS)
        return Response.html(pages.ai_page(
            **common, usage=self.ai.usage_since(days=days, group_by=by, now=self._now()),
            requests=rows[:self.AI_PAGE_ROWS], days=days, by=by, page=page,
            has_more=len(rows) > self.AI_PAGE_ROWS, feedback=self.ai.recent_feedback(limit=self.AI_PAGE_ROWS)))

    def _users_page(self, request: Request, session: dict[str, Any], *, error: str = "",
                    status: int = 200) -> Response:
        users = [dict(row) for row in self.auth.list_users(include_inactive=False)]
        sessions: dict[int, int] = {}
        for row in self.auth.list_sessions(limit=1000):
            sessions[int(row["web_user_id"])] = sessions.get(int(row["web_user_id"]), 0) + 1
        for user in users:
            user["sessions"] = sessions.get(int(user["web_user_id"]), 0)
        return Response.html(pages.users_page(
            prefix=self.prefix, session=session, blocks=self.app_blocks(),
            report_links=self.report_links, users=users,
            attempts=[dict(row) for row in self.auth.recent_attempts(limit=30)],
            roles=self.role_table(), notice=request.first.get("done", ""), error=error,
            now=self._now()), status=status)

    def _requested_level(self, form: dict[str, str]) -> int:
        """The level a form asks for: a named role, or an exact level typed beside it."""
        exact = (form.get("level") or "").strip()
        if exact:
            return web_auth.coerce_level(exact)
        role = (form.get("role") or "").strip()
        for name, at in self.role_table():
            if name.lower() == role.lower():
                return int(at)
        raise web_auth.WebAuthError("Choose a role, or type a level from 1 to 100.")

    def _active_admins(self) -> list[str]:
        return [str(row["username"]) for row in self.auth.list_users(include_inactive=False)
                if int(row["user_level"]) >= int(self.settings.min_level_admin)]

    def _create_user(self, form: dict[str, str], request: Request,
                     session: dict[str, Any]) -> Response:
        level = self._requested_level(form)
        if level > int(session["user_level"]):
            raise Refused(403, f"You are level {session['user_level']}: you cannot create an account "
                               f"at level {level}.")
        self._require_password_again(request, session, "Creating a user")
        username = web_auth.normalize_username(form.get("username"))
        password = form.get("password") or ""
        if password != (form.get("password_again") or ""):
            raise web_auth.WebAuthError("The two passwords are not the same.")
        self.auth.create_user(username=username, password=password, level=level,
                              display_name=form.get("display_name", ""), email=form.get("email", ""),
                              actor=session["username"], note=form.get("note", ""),
                              must_change_password=bool(form.get("must_change")))
        role = web_auth.role_name(level, self.role_table())
        return Response.redirect(
            f"{self.prefix}/users?done={quote(f'Created {username} as {role} (level {level}).')}")

    def _change_user(self, username: str, action: str, form: dict[str, str], request: Request,
                     session: dict[str, Any]) -> Response:
        name = web_auth.normalize_username(username)
        target = self.auth.get_user(name)
        if target is None:
            raise Refused(404, f"No active user {name}.")
        actor = str(session["username"])
        if int(target["user_level"]) > int(session["user_level"]):
            raise Refused(403, f"{name} is level {target['user_level']}, above yours "
                               f"({session['user_level']}): only someone at that level can change it.")
        admins = self._active_admins()
        last_admin = admins == [name]
        if action == "level":
            level = self._requested_level(form)
            if level > int(session["user_level"]):
                raise Refused(403, f"You are level {session['user_level']}: you cannot grant level {level}.")
            if name == actor:
                raise Refused(403, "Change your own level from another admin's account - lowering it "
                                   "here could leave you unable to undo it.")
            if last_admin and level < int(self.settings.min_level_admin):
                raise Refused(403, f"{name} is the only active admin; lowering it would leave nobody "
                                   "able to manage users.")
            self._require_password_again(request, session, f"Changing {name}'s level")
            self.auth.set_level(username=name, level=level, actor=actor)
            done = f"{name} is now {web_auth.role_name(level, self.role_table())} (level {level})."
        elif action == "password":
            password = form.get("password") or ""
            if password != (form.get("password_again") or ""):
                raise web_auth.WebAuthError("The two passwords are not the same.")
            if name == actor:
                raise Refused(403, "Change your own password on the Change password page.")
            self._require_password_again(request, session, f"Resetting {name}'s password")
            self.auth.set_password(username=name, password=password, actor=actor,
                                   revoke_sessions=True, password_ref="",
                                   must_change_password=bool(form.get("must_change")))
            done = f"{name}'s password was reset; every session of {name} was ended."
        elif action == "signout":
            self._require_password_again(request, session, f"Signing {name} out")
            ended = self.auth.revoke_user_sessions(int(target["web_user_id"]),
                                                   reason=f"signed out by {actor}")
            done = f"{name} was signed out of {ended} session(s)."
        else:  # disable
            if name == actor:
                raise Refused(403, "You cannot disable your own account; another admin can.")
            if last_admin:
                raise Refused(403, f"{name} is the only active admin; disabling it would leave nobody "
                                   "able to manage users.")
            self._require_password_again(request, session, f"Disabling {name}")
            self.auth.deactivate_user(username=name, actor=actor,
                                      note=form.get("note") or f"disabled by {actor} in the console")
            done = f"{name} was disabled and signed out. The name can be issued again."
        return Response.redirect(f"{self.prefix}/users?done={quote(done)}")

    def _submitted_payload(self, request: Request) -> Any:
        """The record the operator just edited — from the field grid, or from the JSON box.

        Both forms post to the same URL, and which one was used is read off the submission itself
        rather than from a mode flag: the grid's fields are all named ``f:...``, the JSON box posts
        a single ``payload``. A flag would be a third thing that can disagree with the other two.
        """
        from dbabrain.lib.record_form import RecordFormError, has_form_fields, rebuild

        submitted = request.form_all
        if len(request.body) > _MAX_PAYLOAD_BYTES:
            raise Refused(413, f"That record is larger than {_MAX_PAYLOAD_BYTES // 1024} KB.")

        if has_form_fields(submitted):
            try:
                return rebuild(submitted)
            except RecordFormError as exc:
                raise Refused(400, str(exc)) from exc

        raw = request.form.get("payload", "")
        try:
            return json.loads(raw or "{}")
        except ValueError as exc:
            raise Refused(400, f"That is not valid JSON: {exc}") from exc

    def _blank_record(self, source_file: str, collection: str, column) -> dict[str, Any]:
        """A template for a new record: the fields an existing one has, emptied."""
        rows = self.config.list_items(source_file=source_file, collection=collection)
        if not rows:
            return {field: "" for field in column.key_fields}
        sample = json.loads(rows[0]["item_json"])
        blank: dict[str, Any] = {}
        for key, value in sample.items():
            if isinstance(value, bool):
                blank[key] = value
            elif isinstance(value, (int, float)):
                blank[key] = 0
            elif isinstance(value, list):
                blank[key] = []
            elif isinstance(value, dict):
                blank[key] = value  # a nested policy block is a shape, not a value: keep it
            else:
                blank[key] = ""
        return blank

    def _source_row(self, source_file: str) -> Any | None:
        for row in self.config.list_sources():
            if str(row["source_file"]) == source_file:
                return row
        return None

    def _reads_config(self, session: dict[str, Any], source_file: str) -> bool:
        """May this account read *source_file* here? What the configuration names - every server's address, its logins,
        the refs of their passwords, who may do what - was read by any account that could sign in. It takes
        ``min_level_read_config``, and a permission file the admin's."""
        from dbabrain.lib.config_exec_fields import is_permission_file

        needed = self.settings.min_level_admin if is_permission_file(source_file) else self.settings.min_level_read_config
        return self._can(session, needed)

    def _require_config_read(self, session: dict[str, Any], source_file: str) -> None:
        if not self._reads_config(session, source_file):
            raise Refused(403, f"Reading {source_file} needs a higher level than {session['username']} has "
                               f"({session['user_level']}).")

    def _api_config(self, request: Request, session: dict[str, Any]) -> dict[str, Any]:
        first = request.first
        rows = self.config.list_items(
            app_code=first.get("app_code") or None,
            source_file=first.get("source_file") or None,
            collection=first.get("collection") or None,
            include_inactive=first.get("include_inactive") == "1",
        )
        return {"items": [{
            "config_item_id": row["config_item_id"],
            "app_code": row["app_code"],
            "source_file": row["source_file"],
            "collection": row["collection"],
            "item_key": row["item_key"],
            "label": row["label"],
            "revision": row["revision"],
            "is_active": row["is_active"],
            "updated_at": row["updated_at"],
            "updated_by": row["updated_by"],
            "payload": json.loads(row["item_json"]),
        } for row in rows if self._reads_config(session, str(row["source_file"]))]}

    # ------------------------------------------------------------------ #
    # Running an app
    # ------------------------------------------------------------------ #
    def _route_apps(self, rest: list[str], request: Request,
                    session: dict[str, Any]) -> Response:
        if request.method != "POST" or len(rest) != 2 or rest[1] not in {"run", "cancel"}:
            return Response.html(
                pages.error_page("Not found", "No such app action.", prefix=self.prefix),
                status=404)
        self._require_csrf(request, session)
        self._require_level(session, self.settings.min_level_run, "Running an app")
        if self.requests is None:
            raise Refused(503, "The run queue is not available on this node.")

        app_command_id = rest[0]
        # Back to wherever the button was pressed. Sending every run back to the overview would
        # take the operator off the app they were reading, which is where the result shows up.
        #
        # The target is checked against the apps that exist rather than merely prefix-matched:
        # "app/" is a prefix of "app/../../elsewhere" too, and a field that names where to go next
        # is a redirect however small it looks.
        blocks = self.app_blocks()
        known_apps = {str(item["app_code"]) for item in blocks}
        origin = request.form.get("from", "")
        target_app = origin[4:] if origin.startswith("app/") else ""
        home = (f"{self.prefix}/app/{quote(target_app)}" if target_app in known_apps
                else f"{self.prefix}/")
        if rest[1] == "cancel":
            self.requests.cancel_request(int(request.form.get("request_id") or 0),
                                         actor=session["username"])
            return Response.redirect(f"{home}?cancelled=1")

        known = {str(item["app_command_id"]) for block in blocks
                 for item in block["commands"] if not item.get("missing")}
        if app_command_id not in known:
            raise Refused(404, f"No app command '{app_command_id}' is configured.")
        answer = self.requests.request_run(
            app_command_id=app_command_id, requested_by=session["username"],
            source="console", note=f"Requested from the console by {session['username']}.")
        flag = "queued" if answer["created"] else "already_queued"
        return Response.redirect(f"{home}?{flag}={quote(app_command_id)}")

    # ------------------------------------------------------------------ #
    # Dashboard data
    # ------------------------------------------------------------------ #
    def app_blocks(self) -> list[dict[str, Any]]:
        """One block per dbabrain app, with its schedule and how its last runs went.

        Four sources, joined here: the block definitions (``webhost_config.json``), the schedules
        (``app_commands.json``), the run history (``job_runs``), and any queued run. The first two
        are read through the **store** rather than off disk, so the console shows what the estate
        is configured with rather than what this checkout happens to contain.
        """
        blocks = [block for block in self._blocks_from_store() if _app_is_installed(block)]
        commands = {row["app_command_id"]: row for row in self._app_commands_from_store()}
        status_by_code = self._ops_status_by_code()
        queued = self._open_requests()

        result: list[dict[str, Any]] = []
        for block in blocks:
            entries: list[dict[str, Any]] = []
            for code in block.get("app_command_ids") or []:
                command = commands.get(code)
                if command is None:
                    # Configured to own a command that no longer exists. Shown rather than hidden:
                    # a block quietly losing its schedule is how "why is nothing running" starts.
                    entries.append({"app_command_id": code, "missing": True})
                    continue
                # The scheduler's own reading (rules R20); a window it refuses shows as unset.
                window = window_of(command, context=code) or TimeWindow()
                entries.append({
                    "app_command_id": code,
                    # Which block owns it, so the Run button can send the operator back to the
                    # page they pressed it on rather than to the overview.
                    "app_code": block["app_code"],
                    "display_name": command.get("display_name") or command.get("app_name") or code,
                    "active": bool(command.get("active", True)),
                    "node_role": command.get("node_role") or "",
                    "command_text": command.get("command_text") or "",
                    "repeat_interval": window.repeat_interval,
                    "retry_interval": window.retry_interval,
                    "timeout": window.timeout,
                    "from_hour": window.from_hour,
                    "to_hour": window.to_hour,
                    "schedule_text": _schedule_text(window),
                    "status": status_by_code.get(code, {}),
                    "queued": queued.get(code),
                })
            result.append({
                "app_code": block["app_code"],
                # `sort_order` since 0.22.0; `ord` is still read. The key below is the page's own.
                "ord": field_names.read(block, "webhost_app", "sort_order", 0) or 0,
                "display_name": block.get("display_name") or block["app_code"],
                "summary": block.get("summary") or "",
                "doc": block.get("doc") or "",
                "commands": entries,
                "config": self._config_counts(block["app_code"]),
            })
        result.sort(key=lambda item: (int(item["ord"] or 0), item["app_code"]))
        return result

    def _blocks_from_store(self) -> list[dict[str, Any]]:
        rows = self.config.list_items(source_file="webhost_config.json", collection="apps")
        return [json.loads(row["item_json"]) for row in rows]

    def _app_commands_from_store(self) -> list[dict[str, Any]]:
        rows = self.config.list_items(source_file="app_commands.json", collection="app_commands")
        return [json.loads(row["item_json"]) for row in rows]

    def _config_counts(self, app_code: str) -> list[dict[str, Any]]:
        """What config this app owns, per file — the entry point for editing it."""
        from dbabrain.db.config_store import DOCUMENT_COLLECTION

        counts: dict[str, dict[str, Any]] = {}
        for row in self.config.list_items(app_code=app_code):
            entry = counts.setdefault(str(row["source_file"]), {
                "source_file": row["source_file"],
                "display_name": row["source_display_name"],
                "records": 0,
            })
            # The __document__ row is the file's leftover settings, not a record an operator
            # thinks of as a row; counting it would report "1 record" for a file with none.
            if str(row["collection"]) != DOCUMENT_COLLECTION:
                entry["records"] += 1
        return sorted(counts.values(), key=lambda item: str(item["source_file"]))

    def _ops_status_by_code(self) -> dict[str, dict[str, Any]]:
        if self.ops_store is None or self.data_dir is None:
            return {}
        try:
            from dbabrain.db import ops_status

            status = ops_status.build_ops_status(
                store=self.ops_store, data_dir=self.data_dir, window_hours=24)
        except Exception:  # noqa: BLE001 - the dashboard must render without the run history.
            return {}
        return {item["app"]: item for item in status.get("apps", [])}

    def _open_requests(self) -> dict[str, dict[str, Any]]:
        if self.requests is None:
            return {}
        try:
            return {code: {"request_id": int(row["request_id"]),
                           "status": str(row["status"]),
                           "requested_by": str(row["requested_by"] or ""),
                           "requested_at": str(row["requested_at"])}
                    for code, row in self.requests.open_requests().items()}
        except Exception:  # noqa: BLE001 - a queue that cannot be read costs a badge, not the page.
            return {}

    def scheduler_note(self) -> dict[str, Any] | None:
        """Who schedules, as one sentence for the overview - ``None`` when this console was given no
        way to read it. A lease that cannot be read costs the sentence its content, never the page."""
        if self.scheduler is None:
            return None
        try:
            from dbabrain.db import scheduler_commands

            rep = self.scheduler()
            return {"text": scheduler_commands.say(rep),
                    "schedules_here": bool(rep.get("this_node_holds"))}
        except Exception as exc:  # noqa: BLE001 - see the docstring
            return {"text": f"the scheduler lease could not be read: {type(exc).__name__}: {str(exc)[:200]}",
                    "schedules_here": False}

    # ------------------------------------------------------------------ #
    # Pages
    # ------------------------------------------------------------------ #
    def _get_overview(self, request: Request, session: dict[str, Any]) -> Response:
        return Response.html(pages.overview_page(
            prefix=self.prefix,
            report_links=self.report_links,
            session=session,
            blocks=self.app_blocks(),
            scheduler=self.scheduler_note(),
            can_edit=self._can(session, self.settings.min_level_edit),
            can_run=self._can(session, self.settings.min_level_run) and self.requests is not None,
            notice=_dashboard_notice(request.first),
            generated_at=format_display(self._now()),
        ))

    def _get_app(self, rest: list[str], request: Request, session: dict[str, Any]) -> Response:
        """One app's page. An unknown code is a 404, not a silent fall back to the first app."""
        blocks = self.app_blocks()
        app_code = rest[0] if rest else ""
        block = next((item for item in blocks if item["app_code"] == app_code), None)
        if block is None:
            raise Refused(404, f"No app called '{app_code}'. The console knows: "
                               + ", ".join(item["app_code"] for item in blocks) + ".")
        return Response.html(pages.app_page(
            prefix=self.prefix,
            report_links=self.report_links,
            session=session,
            blocks=blocks,
            block=block,
            can_edit=self._can(session, self.settings.min_level_edit),
            can_run=self._can(session, self.settings.min_level_run) and self.requests is not None,
            notice=_dashboard_notice(request.first),
            logs=(self._logs_panel(app_code, request)
                  if self._can(session, self.settings.min_level_admin) else None),
            config_inline=self._inline_config(block, request, session),
        ))

    def _inline_config(self, block: dict[str, Any], request: Request,
                       session: dict[str, Any]) -> dict[str, Any] | None:
        """The app's config, opened here, when there is only one file to open.

        A table with a single row whose only purpose is to be clicked is a click that tells the
        operator nothing. Where an app owns exactly one config file — the daemon and its
        ``app_commands.json``, the SRE app and its lab databases — the file is what the page is
        *for*, so it is shown rather than linked. Apps with several keep the table, because there
        the choice is real.
        """
        config = block.get("config") or []
        if len(config) != 1 or not self._reads_config(session, str(config[0]["source_file"])):
            return None
        return self._config_view(str(config[0]["source_file"]),
                                 include_retired=request.first.get("retired") == "1")

    def _logs_panel(self, app_code: str, request: Request) -> dict[str, Any] | None:
        """The log viewer, for the app whose subject *is* the logs.

        Only ``logging_ops`` gets it. Every app writes a log, but the logging engine is the one an
        operator opens *to read them* — bolting a viewer onto all fourteen pages would put the same
        panel fourteen times and still leave nothing at the place people look.
        """
        from dbabrain.lib.log_tail import list_logs, read_tail, resolve_log

        if app_code != LOG_VIEWER_APP:
            return None
        available = list_logs(self._log_dir())
        if not available:
            return {"files": [], "selected": "", "lines": [], "next_before": None,
                    "error": f"No log files under {self._log_dir()}."}

        wanted = request.first.get("file", "")
        selected = wanted if any(item["name"] == wanted for item in available) \
            else available[0]["name"]
        page = read_tail(resolve_log(self._log_dir(), selected), limit=LOG_PAGE_SIZE)
        return {
            "files": available,
            "selected": selected,
            "lines": [line.as_dict() for line in page["lines"]],
            "next_before": page["next_before"],
            "error": "",
        }

    def _can(self, session: dict[str, Any], needed: int) -> bool:
        return int(session["user_level"]) >= int(needed)

    # ------------------------------------------------------------------ #
    # Logs
    # ------------------------------------------------------------------ #
    def _api_logs(self, request: Request) -> dict[str, Any]:
        """One page of a log file, newest line first.

        ``before`` is the byte offset the previous page returned, so scrolling asks for the lines
        *before* the oldest one on screen. A byte offset rather than a page number because the file
        is being appended to while it is read: any cursor counted in lines would shift under the
        reader every time an app logged something.
        """
        from dbabrain.lib.log_tail import read_tail, resolve_log

        first = request.first
        limit = max(1, min(int(first.get("limit") or LOG_PAGE_SIZE), LOG_PAGE_MAX))
        before = first.get("before")
        try:
            path = resolve_log(self._log_dir(), first.get("file", ""))
        except FileNotFoundError as exc:
            raise Refused(404, str(exc)) from exc

        page = read_tail(path, limit=limit,
                         before=int(before) if str(before or "").isdigit() else None)
        return {
            "file": path.name,
            "lines": [line.as_dict() for line in page["lines"]],
            "next_before": page["next_before"],
            "exhausted": page["exhausted"],
            "size": page["size"],
        }

    def _log_dir(self) -> Path:
        """Where the logs are. Falls back beside ``data/`` when no config was handed over."""
        if self.log_dir is not None:
            return self.log_dir
        from dbabrain.lib.paths import TOOL_ROOT

        return Path(TOOL_ROOT) / "logs"


def _bounded_int(value: Any, *, default: int, low: int, high: int) -> int:
    """A query-string number, held to a range; anything unreadable is the default, never an error page."""
    try:
        number = int(str(value))
    except (TypeError, ValueError):
        return default
    return min(max(number, low), high)


def _dashboard_notice(query: dict[str, str]) -> str:
    """What just happened, carried back through the redirect after a POST."""
    if query.get("queued"):
        return (f"{query['queued']} is queued. The daemon starts it on its next scan — "
                "the run appears here and in job_runs like any other.")
    if query.get("already_queued"):
        return f"{query['already_queued']} was already queued; it has not been queued twice."
    if query.get("cancelled"):
        return "The queued run was cancelled."
    return ""


def _schedule_text(window: TimeWindow) -> str:
    """A schedule in the words an operator uses: "every 10s", "runs once and stays up".

    ``repeat_interval: 0`` genuinely means run-once-and-stay-up (the web host itself), and
    ``-1`` means manual only. Rendering either as "every 0 seconds" is how a reader concludes the
    scheduler is broken.
    """
    interval = window.repeat_interval
    if interval is None:
        return "no schedule"
    if interval < 0:
        return "manual only"
    if interval == 0:
        base = "runs once and stays up"
    elif interval < 60:
        base = f"every {interval}s"
    elif interval % 3600 == 0:
        base = f"every {interval // 3600}h"
    elif interval % 60 == 0:
        base = f"every {interval // 60}m"
    else:
        base = f"every {interval}s"
    from_hour, to_hour = window.from_hour, window.to_hour
    if from_hour is not None and to_hour is not None and not (from_hour == 0 and to_hour == 23):
        base += f", {from_hour:02d}:00-{to_hour:02d}:59"
    return base
