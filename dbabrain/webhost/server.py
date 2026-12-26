"""Static web host built on the stdlib ``http.server``.

Responsibilities:
* ``build_webroot``     — lay out a web root whose ``<mount>`` entry points at the report
  directory, so the served URL gets the desired path prefix (e.g. ``/report_dba/``).
* ``refresh_latest``    — keep a stable symlink (e.g. ``database-inventory.html``) pointing
  at the newest timestamped report, so a fixed link always serves the latest report.
* ``serve``             — run a threaded HTTP server and refresh the ``latest`` symlink in a
  background thread.

Symlinks are the preferred mechanism and neither one is required. On Linux they always work; on
Windows both need `SeCreateSymbolicLinkPrivilege`, which an ordinary account does not hold, and
the failure was once logged and shrugged off — the note here said the server "still serves the
timestamped files directly", which was wrong twice over:

* the **mount** symlink is what put the report directory under ``/<mount>/``. Without it the
  server served an empty ``webroot`` and *every* report URL was 404, timestamped or not;
* the **latest link** is the fixed URL the reports, the SLA page and `/spbot_self_status` all
  hand out, so it 404'd on every Windows node.

Both now degrade to something that works: the mount is resolved in-process by stripping the URL
prefix, and the latest link falls back to copying the newest report over it.
"""

from __future__ import annotations

import datetime as _dt
import email.utils
import gzip
import io
import re
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

# Report stamps are ``YYYYMMDD_HHMMSS`` (15 chars) prefixing the filename; they sort by time.
_STAMP_LEN = 15

#: What is sent compressed to a browser that takes it. A report page is text that repeats itself: twenty megabytes of
#: rows are one and a half on the wire. A picture and a font are compressed already.
_COMPRESSED = (".html", ".json", ".css", ".js", ".svg", ".txt", ".md")
#: Of the levels, the one that costs least from the click to the page on an office network. On the largest pages: level 6
#: takes a sixth off the answer and half as much CPU again; level 1 sends a fifth more. No answer is kept compressed: a
#: page is written every half hour and read a few times.
_GZIP_LEVEL = 4
#: Under this many bytes the answer is one packet either way.
_GZIP_FROM = 1024


def takes_gzip(accepted: str | None) -> bool:
    """Whether an ``Accept-Encoding`` names gzip and does not refuse it (``gzip;q=0``)."""
    for one in str(accepted or "").split(","):
        name, _, weight = one.partition(";")
        if name.strip().lower() == "gzip":
            return not re.fullmatch(r"q=0(\.0*)?", weight.replace(" ", "").lower())
    return False


def unchanged_since(asked: str | None, modified: float) -> bool:
    """Whether a file written at ``modified`` is the copy a browser holds (``If-Modified-Since``), to the second the
    header carries. A header that is no date is not one."""
    try:
        held = email.utils.parsedate_to_datetime(str(asked or ""))
    except (TypeError, ValueError, IndexError, OverflowError):
        return False
    if held.tzinfo is None:
        held = held.replace(tzinfo=_dt.timezone.utc)
    return int(modified) <= held.timestamp()


def _newest_match(root: Path, pattern: str) -> Path | None:
    """Newest file in ``root`` matching ``pattern`` (timestamp-prefixed name sorts by time)."""
    candidates = [p for p in root.glob(pattern) if p.is_file() and not p.is_symlink()]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.name)


def parse_date_param(value: str) -> str | None:
    """Turn a ``?date=`` query value into a comparable ``YYYYMMDD_HHMMSS`` stamp.

    Accepts a bare date ``2026-06-23`` (treated as the end of that day, so the match
    is the *latest* snapshot of the day) or a datetime ``2026-06-23T18:00:00`` (also
    space-separated, with partial ``HH`` / ``HH:MM`` times). Returns ``None`` when the
    value cannot be parsed, so the caller can fall back to serving the latest report.
    """
    v = value.strip().replace(" ", "T")
    if not v:
        return None
    date_part, _, time_part = v.partition("T")
    try:
        day = _dt.datetime.strptime(date_part, "%Y-%m-%d").date()
    except ValueError:
        return None
    if time_part:
        clock = None
        for fmt in ("%H:%M:%S", "%H:%M", "%H"):
            try:
                clock = _dt.datetime.strptime(time_part, fmt).time()
                break
            except ValueError:
                continue
        if clock is None:
            return None
    else:
        clock = _dt.time(23, 59, 59)  # date-only -> latest snapshot that day
    return f"{day:%Y%m%d}_{clock:%H%M%S}"


def normalize_stamp(stamp: str) -> str:
    """Pad a ``YYYYMMDD`` stamp to a comparable ``YYYYMMDD_HHMMSS``.

    Two stamp widths are in use and they have to sort against each other. The inventory is
    published once per run and keeps the full ``YYYYMMDD_HHMMSS``; the daily archive written by
    :mod:`dbabrain.lib.report_archive` keeps only ``YYYYMMDD``, because a date-only query can
    address just one snapshot per day anyway.

    A day-only stamp reads as the **end** of its day, matching what that archive holds — the last
    build of the day — and matching ``parse_date_param``'s reading of a bare ``?date=``.
    """
    text = str(stamp or "")
    if len(text) == 8 and text.isdigit():
        return f"{text}_235959"
    return text


def _leading_stamp(file_name: str, suffix: str) -> str:
    """The stamp ``file_name`` carries in front of ``_<suffix>``, normalized for comparison."""
    if suffix and file_name.endswith(f"_{suffix}"):
        return normalize_stamp(file_name[: -(len(suffix) + 1)])
    return normalize_stamp(file_name[:_STAMP_LEN])


def snapshot_at_or_before(root: Path, pattern: str, target_stamp: str,
                          *, suffix: str = "") -> Path | None:
    """Newest file matching ``pattern`` whose leading stamp is ``<= target_stamp``.

    ``suffix`` is the stable file name the stamped copies are named after (``server-metrics.html``
    → ``20260801_server-metrics.html``); without it the stamp is read as a fixed-width prefix, which
    is what the inventory's ``<stamp>_database-inventory-report.html`` needs.
    """
    target = normalize_stamp(target_stamp)
    best: tuple[str, Path] | None = None
    for p in root.glob(pattern):
        if not p.is_file() or p.is_symlink():
            continue
        stamp = _leading_stamp(p.name, suffix)
        if stamp <= target and (best is None or stamp > best[0]):
            best = (stamp, p)
    return best[1] if best else None


def make_handler(*, directory: str, mount: str, latest: str, latest_glob: str, root: Path,
                 logger: Any | None = None, console: Any = None,
                 strip_mount: bool = False) -> type:
    """Build a request handler that serves a dated snapshot for any ``?date=`` request.

    A ``?date=`` (or ``?at=``) query is answered with the newest snapshot at or before that
    moment; without one, the newest build is served unchanged. The served snapshot's filename
    comes back in the ``X-Report-Snapshot`` header, so a caller can tell which build it got.

    Two naming schemes are resolved, because the reports are published two different ways:

    * the **latest link** (``database-inventory.html``) is a symlink onto a per-run stamped file
      whose name differs from the link's (``<stamp>_database-inventory-report.html``), so it is
      matched by ``latest_glob``;
    * **everything else** keeps a stable name and is archived once a day under
      ``YYYYMMDD_<name>`` by :mod:`dbabrain.lib.report_archive`, so the snapshot for
      ``server-metrics.html`` or ``index-usage_<slug>.html`` (or a series ``.json`` the page
      fetches) is simply that name with a day stamp in front.

    The latest link is a moving target: it is re-pointed at the newest report on every
    request for it (not only by the background loop, which can lag a request by up to its
    interval), and served with ``Cache-Control: no-cache`` so a browser revalidates instead
    of showing the snapshot it cached under the same URL.

    ``console`` is the optional :class:`dbabrain.webhost.app.WebApp`. When one is given, requests
    under its own prefix are answered by it and everything else falls through to the static
    behaviour above, unchanged. The split is a URL prefix rather than a second port on purpose:
    one listener, one firewall rule, and the reports the console links to are same-origin.
    """

    #: What the health path last answered, for the log: a proxy asks it every other second, for ever.
    health_logged: dict[str, int] = {}

    class _ReportHandler(SimpleHTTPRequestHandler):
        # What each file of the reports is, said here: every answer carries `nosniff`, so a browser goes by the type alone -
        # and the standard library asks the machine's own table for it, where Windows may call a script plain text.
        extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".html": "text/html", ".css": "text/css",
                          ".js": "text/javascript", ".json": "application/json", ".svg": "image/svg+xml",
                          ".png": "image/png", ".ico": "image/x-icon", ".woff2": "font/woff2", ".txt": "text/plain"}

        def __init__(self, *a: Any, **kw: Any) -> None:
            super().__init__(*a, directory=directory, **kw)

        def translate_path(self, path: str) -> str:  # noqa: ANN001 - matches stdlib signature
            """Map ``/<mount>/x`` onto ``x`` when the report directory is served directly.

            With the mount symlink in place the prefix is a real directory and the stdlib maps it.
            Without it — Windows without the privilege — the server is pointed at the report
            directory itself and the prefix is removed here instead, so the same URL answers on
            both. `send_head` rewrites `self.path` to `/<mount>/<snapshot>` for a `?date=` request,
            which passes through this the same way.
            """
            if strip_mount:
                prefix = f"/{mount}"
                if path == prefix:
                    path = "/"
                elif path.startswith(f"{prefix}/") or path.startswith(f"{prefix}?"):
                    path = path[len(prefix):] or "/"
            return super().translate_path(path)

        # -- console ------------------------------------------------------ #
        def _console_path(self) -> str:
            return unquote(urlsplit(self.path).path)

        def _client_ip(self) -> str:
            """The address this request is counted under - by the login limits, the sessions, the log.

            The TCP peer, as it always was - unless the console states a reverse proxy in front of it
            (``web.proxy_address``) **and the peer is that proxy**: then the address the proxy wrote in
            its forwarded header (`lib.web_proxy`). Behind a proxy every peer is the proxy, and one
            person's wrong passwords would refuse the whole office; believed from anybody else, the
            header would let a caller be counted as whoever it names. A listener with no console has no
            login to protect and reads no header.
            """
            peer = self.client_address[0] if self.client_address else ""
            proxy_address = getattr(getattr(console, "settings", None), "proxy_address", "")
            headers = getattr(self, "headers", None)
            if not proxy_address or headers is None:
                return peer
            from dbabrain.lib import web_proxy

            return web_proxy.client_address(peer, headers.get_all(web_proxy.FORWARDED_HEADER), proxy_address)

        def address_string(self) -> str:
            """The address the request log names: the client's, not the proxy's on every line."""
            return self._client_ip()

        def log_request(self, code: Any = "-", size: Any = "-") -> None:
            """One line a request - and one line a **change** of the health path's answer.

            The proxy in front of two nodes asks each of them every ``check_seconds``: 43,000 lines a day on
            each node that say what the one before said (the worker's first hour behind it)."""
            from dbabrain.lib import web_proxy

            if console is not None and self._console_path() == web_proxy.HEALTH_PATH and code != "-":
                if health_logged.get("code") == int(code):
                    return
                health_logged["code"] = int(code)
            super().log_request(code, size)

        def _serve_console(self) -> bool:
            """Answer this request from the console, or return False to fall through."""
            if console is None or not console.owns(self._console_path()):
                return False
            from dbabrain.webhost.app import Request

            split = urlsplit(self.path)
            length = int(self.headers.get("Content-Length") or 0)
            # Bounded read: an unbounded one lets a single request pin the process's memory, and
            # nothing this console accepts is anywhere near a megabyte.
            body = self.rfile.read(min(length, 1_048_576)) if length > 0 else b""
            request = Request(
                method=self.command,
                path=unquote(split.path),
                query=parse_qs(split.query) if split.query else {},
                headers={key.lower(): value for key, value in self.headers.items()},
                body=body,
                client_ip=self._client_ip(),
            )
            response = console.handle(request)
            payload = response.body or b""
            # Head and body leave in one write. Two let a client that stops reading at the status line - the
            # proxy's health check, every other second - close between them, and each time was a traceback in
            # the console's log (the worker).
            whole, wire = io.BytesIO(), self.wfile
            self.wfile = whole
            try:
                self._write_console(response, payload)
            finally:
                self.wfile = wire
            self.wfile.write(whole.getvalue())
            return True

        def _write_console(self, response: Any, payload: bytes) -> None:
            self.send_response(response.status)
            self.send_header("Content-Type", response.content_type)
            self.send_header("Content-Length", str(len(payload)))
            # The console is per-user and session-bound; a cached page is another user's page.
            self.send_header("Cache-Control", "no-store")
            for name, value in response.headers:
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD" and payload:
                self.wfile.write(payload)

        def _report_login_redirect(self) -> bool:
            """Send an anonymous request for a report page to the console's login, and refuse a signed-in one below
            the level the console asks of its viewers.

            Returns True when it was answered here. Only with a console - without one there is no
            login to send anybody to, and the listener is the reports alone, as before.
            """
            if console is None or not getattr(console.settings, "reports_require_login", False):
                return False
            from dbabrain.webhost.app import Request

            request = Request(
                method=self.command, path=self._console_path(), query={},
                headers={key.lower(): value for key, value in self.headers.items()},
                body=b"", client_ip=self._client_ip())
            session = console.current_session(request)
            if session is not None and not session.get("must_change_password"):
                refusal = console.report_refusal(session)
                if refusal is None:
                    return False
                self._write_console(refusal, refusal.body)
                return True
            from urllib.parse import quote

            # Signed in but still on the first-run password: change it first, like the console.
            location = (f"{console.prefix}/password" if session is not None
                        else f"{console.prefix}/login?next={quote(self.path, safe='/?=&')}")
            self.send_response(303)
            self.send_header("Location", location)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return True

        def _root_to_reports(self) -> bool:
            """``/`` opens the reports (2.1): the listener's address alone is what people are given, and its
            root was a 403 (no directory listing). The reports' own login redirect applies there as on any
            page; the console stays at its mount."""
            if self.path.split("?", 1)[0] != "/":
                return False
            self.send_response(302)
            self.send_header("Location", f"/{mount}/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return True

        def list_directory(self, path):  # noqa: ANN001, ANN201 - matches stdlib signature
            """No directory listings: a report is reached by its link, not by browsing."""
            self.send_error(403, "Directory listing is disabled")
            return None

        def do_GET(self) -> None:  # noqa: N802 - stdlib naming
            if not self._root_to_reports() and not self._serve_console() and not self._report_login_redirect():
                super().do_GET()

        def do_HEAD(self) -> None:  # noqa: N802 - stdlib naming
            if not self._root_to_reports() and not self._serve_console() and not self._report_login_redirect():
                super().do_HEAD()

        def do_POST(self) -> None:  # noqa: N802 - stdlib naming
            # The static server has no POST at all, so anything not the console is a 405 rather
            # than the 501 SimpleHTTPRequestHandler would give for an unimplemented verb.
            if not self._serve_console():
                self.send_error(405, "Method Not Allowed")

        def send_head(self):  # noqa: ANN201 - matches stdlib signature
            self._served_snapshot: str | None = None
            self._is_latest_link = False
            split = urlsplit(self.path)
            name = Path(unquote(split.path)).name
            query = parse_qs(split.query) if split.query else {}
            values = query.get("date") or query.get("at")
            if name == latest:
                self._is_latest_link = True
                refresh_latest(root, latest, latest_glob, logger=logger)
            target = parse_date_param(values[0]) if values else None
            if target is not None:
                if self._is_latest_link:
                    match = snapshot_at_or_before(root, latest_glob, target)
                else:
                    # The daily archive of a stable-named file. Nothing matches for a name that
                    # has never been archived (or a date before the archive starts), and then the
                    # request falls through to the live file — the newest build is a better answer
                    # than a 404, and the page still says which snapshot it is.
                    match = snapshot_at_or_before(root, f"*_{name}", target, suffix=name)
                if match is not None:
                    self._served_snapshot = match.name
                    self.path = f"/{mount}/{match.name}"
            opened = self._sealed_head()
            return opened if opened is not None else super().send_head()

        def _corner_box(self) -> dict[str, Any] | None:
            """The assistant's corner box for this reader (2.1), from the console - ``None`` without a console, for
            a reader who is not signed in or below the level, or with the assistant not configured."""
            if console is None or not hasattr(console, "corner_box"):
                return None
            from dbabrain.webhost.app import Request

            request = Request(
                method=self.command, path=self._console_path(), query={},
                headers={key.lower(): value for key, value in self.headers.items()},
                body=b"", client_ip=self._client_ip())
            try:
                return console.corner_box(console.current_session(request))
            except Exception:  # noqa: BLE001 - a page is served without the box rather than not at all
                return None

        def _sealed_head(self):  # noqa: ANN202 - a file object, as send_head returns
            """A page sealed in place (a sealed worker) opened in memory and served whole, a report page given the
            assistant's corner box for its reader (2.1), and any text compressed for a browser that takes it; ``None``
            for anything else - the standard handler serves a clear file, a folder, a missing name."""
            import os

            from dbabrain.lib import corner_box, sealed_tree

            path = self.translate_path(self.path)
            if os.path.isdir(path):
                if not urlsplit(self.path).path.endswith("/"):
                    return None  # sent on to the address with its slash: a page's links are relative to it
                path = os.path.join(path, "index.html")
            box = self._corner_box() if path.lower().endswith(".html") else None
            packed = path.lower().endswith(_COMPRESSED) and takes_gzip(self.headers.get("Accept-Encoding"))
            try:
                if not os.path.isfile(path):
                    return None
                sealed = sealed_tree.file_is_sealed(path)
                if not sealed and box is None and not packed:
                    return None
                modified = os.stat(path).st_mtime
                # As the standard handler answers for a clear file, and before a sealed one is opened. Not a page with
                # the box, which no browser is told to keep.
                if box is None and not self.headers.get("If-None-Match") and unchanged_since(
                        self.headers.get("If-Modified-Since"), modified):
                    self.send_response(304)
                    self.end_headers()
                    return io.BytesIO(b"")
                data = sealed_tree.read_opened(path) if sealed else Path(path).read_bytes()
            except (OSError, sealed_tree.SealedTreeError) as exc:
                self.send_error(500, f"the page is sealed and could not be opened here: {exc}"[:200])
                return io.BytesIO(b"")
            if box is not None:
                page = data.decode("utf-8", errors="replace")
                boxed = corner_box.with_corner_box(page, api=box["api"], name=box["name"],
                                                   contact=box.get("contact"))
                if boxed is not page:
                    data = boxed.encode("utf-8")
                else:
                    box = None
            packed = packed and len(data) >= _GZIP_FROM
            if packed:
                data = gzip.compress(data, _GZIP_LEVEL, mtime=0)
            self.send_response(200)
            self.send_header("Content-type", self.guess_type(path))
            if packed:
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
            self.send_header("Content-Length", str(len(data)))
            if box is not None:
                # The box is this reader's (their level, their console): never a copy cached for the next one.
                self.send_header("Cache-Control", "no-store")
            else:
                self.send_header("Last-Modified", self.date_time_string(modified))
            self.end_headers()
            return io.BytesIO(data)

        def end_headers(self) -> None:
            if getattr(self, "_served_snapshot", None):
                self.send_header("X-Report-Snapshot", self._served_snapshot)
            if getattr(self, "_is_latest_link", False):
                self.send_header("Cache-Control", "no-cache, must-revalidate")
            # On every answer of this listener, a report, a redirect, an error page too: the console's alone had them
            # until 2.7, and a report could be laid under another site's page.
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            super().end_headers()

    return _ReportHandler


def refresh_latest(root: Path, link_name: str, pattern: str, *, logger: Any | None = None) -> Path | None:
    """Point ``root/link_name`` at the newest file matching ``pattern``.

    A relative symlink when the platform allows one, and **a copy when it does not**. The fixed
    URL is what the reports, the SLA page and `/spbot_self_status` all hand out; on Windows the
    symlink needs a privilege an ordinary account lacks, and returning ``None`` there left that
    URL 404 on every node. A copy costs one duplicated file per build and the link works.

    Idempotent either way: the symlink is rewritten only when its target changed, and the copy
    only when the newest report is not already the one sitting there.
    """
    newest = _newest_match(root, pattern)
    if newest is None:
        return None
    link = root / link_name
    if _already_current(link, newest):
        return newest
    try:
        # Only now, with a replacement due: the old code unlinked first and then tried the
        # symlink, so on a platform that refuses one the attempt *destroyed* whatever was there.
        # A hand-placed copy of the newest report survived exactly until the next request for it.
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(newest.name)  # relative target keeps it valid across host/container mounts
        return newest
    except OSError as exc:  # noqa: BLE001 - Windows w/o privilege, read-only fs, etc.
        return _copy_as_latest(link, newest, symlink_error=exc, logger=logger)


def _already_current(link: Path, newest: Path) -> bool:
    """Is ``link`` already the newest report — as a symlink onto it, or as a copy of it?

    Both forms have to be recognised here rather than inside the branch that writes them. This
    function runs on **every request** for the latest URL, and answering "no" for a copy that is
    already correct means re-copying a 1.5 MB report per page view.
    """
    try:
        if link.is_symlink():
            return Path(link.readlink()).name == newest.name
        if link.is_file():
            current, source = link.stat(), newest.stat()
            return current.st_size == source.st_size and current.st_mtime == source.st_mtime
    except OSError:
        return False
    return False


def _copy_as_latest(link: Path, newest: Path, *, symlink_error: OSError,
                    logger: Any | None = None) -> Path | None:
    """Copy ``newest`` over ``link`` — the fallback when a symlink cannot be created.

    ``copy2`` carries the source's mtime across, which is what lets :func:`_already_current`
    recognise the copy next time by comparing timestamps rather than reading 1.5 MB back.
    """
    import shutil

    try:
        shutil.copy2(newest, link)
        return newest
    except OSError as copy_error:  # noqa: BLE001 - report both, the first is the reason for this
        if logger is not None:
            from dbabrain.logging_ops import log_event

            log_event(logger, level="warning",
                      message=(f"webhost: could not publish {link} as the latest report "
                               f"({newest.name}): symlink failed with {symlink_error}, "
                               f"and the copy fallback failed with {copy_error}"))
        return None


def build_webroot(root: Path, mount: str, webroot: Path, *, logger: Any | None = None) -> Path:
    """Ensure ``webroot/<mount>`` is a symlink to ``root`` so URLs are served under ``/<mount>/``.

    Returns the web root directory to hand to the HTTP handler.
    """
    webroot.mkdir(parents=True, exist_ok=True)
    target = webroot / mount
    try:
        if target.is_symlink():
            if Path(target.readlink()).resolve() == root.resolve():
                return webroot
            target.unlink()
        elif target.exists():
            # A real dir/file is in the way — leave it, but warn (URL may not map as expected).
            if logger is not None:
                from dbabrain.logging_ops import log_event

                log_event(logger, level="warning",
                          message=f"webhost: {target} exists and is not a symlink; leaving as-is.")
            return webroot
        target.symlink_to(root.resolve(), target_is_directory=True)
    except OSError as exc:  # noqa: BLE001
        if logger is not None:
            from dbabrain.logging_ops import log_event

            log_event(logger, level="warning",
                      message=f"webhost: could not create mount symlink {target} -> {root}: {exc}")
    return webroot


def _refresh_loop(root: Path, link_name: str, pattern: str, interval: int, *, logger: Any | None) -> None:
    while True:
        time.sleep(max(1, interval))
        try:
            refresh_latest(root, link_name, pattern, logger=logger)
        except Exception:  # noqa: BLE001 - never let the refresher kill the server
            pass


def serve(
    *,
    root: str | Path,
    mount: str,
    port: int,
    bind: str = "0.0.0.0",
    webroot: str | Path,
    latest: str,
    latest_glob: str,
    refresh_seconds: int = 60,
    logger: Any | None = None,
    console: Any = None,
) -> int:
    """Serve ``root`` under ``http://<bind>:<port>/<mount>/`` and keep ``latest`` fresh.

    ``console`` is the optional web console (:class:`dbabrain.webhost.app.WebApp`), served from its
    own URL prefix on this same listener.
    """
    root_path = Path(root).resolve()
    root_path.mkdir(parents=True, exist_ok=True)
    webroot_path = Path(webroot).resolve()

    build_webroot(root_path, mount, webroot_path, logger=logger)
    # Did the mount symlink actually appear? When it did not, serve the report directory itself
    # and take the prefix off in the handler. Without this the server sat on an empty webroot and
    # answered 404 for every report on the node - which is what it did on Windows.
    mount_entry = webroot_path / mount
    strip_mount = not (mount_entry.is_symlink() or mount_entry.exists())
    served_directory = root_path if strip_mount else webroot_path
    if strip_mount and logger is not None:
        from dbabrain.logging_ops import log_event

        log_event(logger, level="logging",
                  message=(f"webhost: no mount symlink at {mount_entry}; serving {root_path} "
                           f"directly and resolving the /{mount}/ prefix in process"))
    refresh_latest(root_path, latest, latest_glob, logger=logger)

    refresher = threading.Thread(
        target=_refresh_loop,
        args=(root_path, latest, latest_glob, refresh_seconds),
        kwargs={"logger": logger},
        daemon=True,
        name="webhost-refresh",
    )
    refresher.start()

    if console is not None:
        # The console learns where the reports are from the server that serves them, so the two
        # cannot disagree. Anything else is a second copy of one deployment fact.
        console.reports_mount = mount
        console.reports_root = root_path

    handler = make_handler(
        directory=str(served_directory),
        strip_mount=strip_mount,
        mount=mount,
        latest=latest,
        latest_glob=latest_glob,
        root=root_path,
        logger=logger,
        console=console,
    )
    try:
        httpd = ThreadingHTTPServer((bind, port), handler)
    except OSError as exc:
        # The system's own words name neither: "only one usage of each socket address is permitted".
        raise OSError(f"the web server cannot listen on {bind}:{port} - {exc}. Another program, or a web server still "
                      "running from before, may hold that port.") from exc
    message = (f"webhost serving {root_path} at http://{bind}:{port}/{mount}/ "
               f"(latest='{latest}' <- '{latest_glob}', refresh={refresh_seconds}s)")
    if console is not None:
        message += f"; console at http://{bind}:{port}{console.prefix}/"
        # Said at every start: who is believed about a client's address is the one setting of this
        # listener that a typo turns into "everybody is the proxy" or "nobody is counted alone".
        proxy_address = getattr(console.settings, "proxy_address", "")
        message += (f"; a forwarded client address is believed from the proxy at {proxy_address} alone"
                    if proxy_address else "; no proxy is stated (web.proxy_address): the client is the TCP peer")
    if logger is not None:
        from dbabrain.logging_ops import log_event

        log_event(logger, level="logging", message=message)
    print(message, flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0
