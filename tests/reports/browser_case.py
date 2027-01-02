"""A real browser, headless, that opens the published pages and answers what a reader would see there.

A page's markup says that a menu is on it. Whether the menu is seen, stays marked once the kit's script has run, opens on
a phone, and covers nothing is known by a browser alone - and so is whether a page's script runs to its end: a page that
stops half way has every block its markup promised and *Loading...* in place of the rest.

One browser is started for a list of questions: each is a page, a window size and a script that runs in the page once it is
loaded. The pages are served on this machine's loopback address; the browser has a profile of its own in the test's folder,
and nothing it opens leaves the machine. A machine without a browser skips these tests.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

#: The time a whole list may take: a page that never answers fails its test and holds nobody.
DEADLINE_SECONDS = 60
DESKTOP, WIDE, PHONE = (1366, 900), (1920, 1000), (390, 800)
#: Reduced motion is the kit's own rule for a reader who asks for it: what slides is in its place at once, and nobody waits.
FLAGS = ("--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-background-networking",
         "--disable-component-update", "--disable-sync", "--mute-audio", "--hide-scrollbars",
         "--force-prefers-reduced-motion", *(("--no-sandbox",) if os.name != "nt" else ()))

_WINDOWS = [Path(os.environ.get(root, "C:/none")) / rest for rest in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe")
            for root in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
_KINDS = {".html": "text/html; charset=utf-8", ".json": "application/json"}


def browsers() -> list[str]:
    """The browsers of this machine, in the order they are tried: one may be there and refuse to run without a window."""
    named = map(shutil.which, ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"))
    return [*filter(None, named), *(str(path) for path in _WINDOWS if path.is_file())]


needs_browser = pytest.mark.skipif(not browsers(), reason="the page is opened in Chrome, Chromium or Edge")


@dataclass(frozen=True)
class Look:
    """One question: ``ask`` is the body of an async function run in the page, its answer what it returns."""

    name: str
    page: str                                   # with its query, as a reader's address has it
    ask: str
    size: tuple[int, int] = DESKTOP
    of: str = "open"                            # which of the published folders
    kept: tuple[tuple[str, str], ...] = ()      # in the browser before the page opens (``localStorage``): the theme, the menu
    before: str = ""                            # a script run before anything of the page: what is broken in this look


#: First in each page: what goes wrong while it loads is written down, what would leave the page is held, and the few
#: things the questions share. In one object: a page may give any of these names to something of its own.
TOOLS = """<script>window.__look = (() => {
const wrong = [], asked = [], printed = [], alerts = [], saved = [];
addEventListener("error", e => wrong.push(String(e.message || e.target && e.target.src || e)), true);
addEventListener("unhandledrejection", e => wrong.push(String(e.reason)));
window.print = () => { printed.push(document.documentElement.getAttribute("data-theme")); };
window.alert = said => { alerts.push(String(said)); };
(real => { window.fetch = (...a) => { asked.push(String(a[0])); return real(...a); }; })(window.fetch);
(real => { HTMLAnchorElement.prototype.click = function () {
  if (this.download) saved.push({name: this.download, href: this.href}); else real.call(this); }; })(HTMLAnchorElement.prototype.click);
const pause = ms => new Promise(done => setTimeout(done, ms));
const until = async (holds, ms = 5000) => { for (let at = 0; at < ms; at += 20) { if (holds()) return true; await pause(20); } return false; };
/* What was pressed has come to rest: two frames for what it starts, and the end of every slide and fade of it. */
const frame = () => new Promise(done => requestAnimationFrame(done));
const still = async () => { await frame(); await frame();
  await Promise.all(document.getAnimations().filter(a => a.effect.getComputedTiming().endTime < 5000).map(a => a.finished.catch(() => 0))); await frame(); };
const one = css => document.querySelector(css), all = css => [...document.querySelectorAll(css)];
const words = el => (el ? el.innerText : "").replace(/\\s+/g, " ").trim();
const seen = el => !!el && el.checkVisibility({checkVisibilityCSS: true}) && el.getBoundingClientRect().width > 0;
const box = el => { if (!el) return null; const r = el.getBoundingClientRect(); return {left: r.left, top: r.top, right: r.right, bottom: r.bottom, width: r.width, height: r.height}; };
const pick = (el, value) => { el.value = value; el.dispatchEvent(new Event(el.tagName === "INPUT" ? "input" : "change", {bubbles: true})); };
const root = document.documentElement;
/* The colour a pixel of `value` has: the browser says it as rgb(), oklab() or color(), and a canvas knows them all. */
const pixel = value => { const c = document.createElement("canvas"); c.width = c.height = 1; const g = c.getContext("2d");
  g.fillStyle = value; g.fillRect(0, 0, 1, 1); return [...g.getImageData(0, 0, 1, 1).data]; };
const paper = el => { for (let at = el; at; at = at.parentElement) { const c = pixel(getComputedStyle(at).backgroundColor); if (c[3] > 250) return c; } return [255, 255, 255, 255]; };
const light = c => { const [r, g, b] = c.slice(0, 3).map(v => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; };
const contrast = el => { const a = light(pixel(getComputedStyle(el).color)), b = light(paper(el)); return (Math.max(a, b) + .05) / (Math.min(a, b) + .05); };
const drawn = () => until(() => !/^Loading/.test(words(one("#body"))) || !one("#picker"));
return {NAMES};
})();</script>"""
#: What a question may use by name.
NAMES = ("wrong, asked, printed, alerts, saved, until, frame, still, one, all, words, seen, box, pick, root, pixel, paper, contrast, drawn")
TOOLS = TOOLS.replace("NAMES", NAMES)

RUNNER = """<!doctype html><meta charset="utf-8"><body style="margin:0"><script>
(async () => {
  for (const look of await (await fetch("/looks")).json()){
    let answer;
    try {
      localStorage.clear();
      for (const [key, value] of look.kept) localStorage.setItem(key, value);
      const frame = document.createElement("iframe");
      frame.style.cssText = `border:0;width:${look.size[0]}px;height:${look.size[1]}px`;
      const loaded = new Promise(done => { frame.onload = done; });
      frame.src = `/look/${look.number}/${look.page}`;
      document.body.replaceChildren(frame);
      await loaded;
      answer = await frame.contentWindow.eval("(async () => { const {NAMES} = window.__look; await drawn(); const said = await (async () => {" + look.ask + "})(); return {said, wrong}; })()");
    } catch (error) { answer = {failed: String(error && error.stack || error)}; }
    await fetch("/said/" + look.number, {method: "POST", body: JSON.stringify(answer)});
  }
  await fetch("/done", {method: "POST", body: "{}"});
})();
</script>""".replace("NAMES", NAMES)


def _handler(root: Path, looks: list[Look], said: dict, done: threading.Event) -> type:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, body: bytes, kind: str, status: int = 200) -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parts = unquote(urlsplit(self.path).path).strip("/").split("/")
            if parts == ["run"]:
                self._send(RUNNER.encode(), _KINDS[".html"])
            elif parts == ["looks"]:
                self._send(json.dumps([{**asdict(one), "number": number} for number, one in enumerate(looks)]).encode(), _KINDS[".json"])
            elif parts[0] == "look" and len(parts) == 3 and (path := root / looks[int(parts[1])].of / "report_dba" / parts[2]).is_file():
                body = path.read_bytes()
                if path.suffix == ".html":
                    body = body.replace(b"<head>", ("<head>" + TOOLS + looks[int(parts[1])].before).encode(), 1)
                self._send(body, _KINDS.get(path.suffix, "text/plain"))
            else:
                self._send(b"not here", "text/plain", 404)

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            kind, _, number = self.path.strip("/").partition("/")
            if kind == "said":
                said[looks[int(number)].name] = body
            self._send(b"{}", _KINDS[".json"])
            if kind == "done":
                done.set()

        def log_message(self, *_args) -> None:
            """Quiet: the answers are what a test reads."""

    return Handler


def look_at(root: Path, looks: Iterable[Look], *, profile: Path) -> dict[str, dict]:
    """``{name: {"said": ..., "wrong": [...]}}`` for every look, from one browser, or ``{"failed": why}`` for one that could not be
    asked to its end; a browser that stopped answering is said with the looks it left."""
    looks, said, done = list(looks), {}, threading.Event()
    assert len({one.name for one in looks}) == len(looks), "two looks of one name"
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _handler(root, looks, said, done))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{httpd.server_address[1]}/run"
    size = f"--window-size={max(one.size[0] for one in looks) + 40},{max(one.size[1] for one in looks) + 40}"
    try:
        for number, program in enumerate(browsers()):
            process = subprocess.Popen([program, "--headless=new", f"--user-data-dir={profile / str(number)}", size, *FLAGS, address],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            ends = time.monotonic() + DEADLINE_SECONDS
            try:
                while not done.wait(0.05) and time.monotonic() < ends and (process.poll() is None or said):
                    pass
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait(20)
            if said:
                break
        else:
            pytest.skip("no browser of this machine opens a page without a window")
    finally:
        httpd.shutdown()
        httpd.server_close()
    unanswered = [one.name for one in looks if one.name not in said]
    assert not unanswered, f"the browser gave no answer in {DEADLINE_SECONDS} s to {unanswered}"
    return said


class Answers:
    """The answers to one file's looks, asked for once: at the first test that reads one. A browser that could not answer is
    not asked again for each test after it - every one of them fails, or is skipped, by the first one's word."""

    def __init__(self, looks: Iterable[Look]) -> None:
        self.looks, self._said, self._why = list(looks), None, None

    def ask(self, root: Path, profile: Path) -> Answers:
        if self._why is None and self._said is None:
            try:
                self._said = look_at(root, self.looks, profile=profile)
            except (Exception, pytest.skip.Exception) as why:  # noqa: BLE001 - kept, and raised for every test
                self._why = why
        if self._why is not None:
            raise self._why
        return self

    def _of(self, name: str) -> dict:
        got = self._said[name]
        assert "failed" not in got, f"{name}: the page could not be asked to the end: {got['failed']}"
        return got

    def __call__(self, name: str):
        """What the look answered. One the page broke off fails the tests that read it, and no other."""
        return self._of(name)["said"]

    def wrong(self, name: str) -> list[str]:
        """The errors the page threw while it was looked at."""
        return self._of(name)["wrong"]
