"""Copy a node's published report pages down over its web host, signed in (2.1).

The showcase (``common.cli build-showcase``, ``data/showcase.json`` ``source``) is built from a node's real pages,
and since the reports sit behind the console's sign-in a plain download gets the login page. This was a
scratch script on 2026-12-09 (sign in, crawl ``/<reports mount>/``, follow every local ``href`` / ``src`` and every
``*.json`` a page fetches); by the house rule it is a command.

* **The password never travels as text.** The console account is named in the request; its password is the secret
  store's ``WEB_CONSOLE_<USERNAME>`` (written by ``webhost user-add``), decrypted here with the passphrase - never
  printed, never on a command line, never in the answer.
* **Only the report root.** A link outside ``/<reports mount>/`` (the console, another host, a parent folder) is
  never fetched; it is named in the answer as refused. A page is written under its own file name in one folder,
  the shape ``build-showcase`` reads.
* **Nothing is deleted.** A capture folder already holding files is moved aside to ``runtime/archive/`` first.
"""

from __future__ import annotations

import re
import shutil
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.cookiejar import CookieJar
from pathlib import Path
from typing import Any, Callable

from dbabrain.lib import errors

#: Where build-showcase reads from (``data/showcase.json`` ``source``).
DEFAULT_OUTPUT = Path("runtime") / "reports_capture"

#: A page's links, and the data files its script fetches by name. HTML quotes an attribute either way: the list of
#: index reports writes ``href='...'``, and a capture that read double quotes alone left out every page it lists and
#: said nothing had failed.
_LINK = re.compile(r"""(?:href|src)=(?:"([^"#?]+)|'([^'#?]+))""")
_DATA_FILE = re.compile(r"""['"]([A-Za-z0-9_.-]+\.json)['"]""")
_CSRF = re.compile(r'name="csrf" value="([^"]*)"')
#: What a browser never follows as a link: a script's body (kit 1.19's corner box builds ``href="' + esc(c.href) + '"``
#: and ``'<use href="' + SPRITE + '#'``; a comment there shows ``<a href="big.jpg">``) and an HTML comment. Only the
#: opening ``<script ...>`` tag stays, so a ``src`` it names is still fetched (2.1.0's capture failed three such "links").
_SCRIPT_BODY = re.compile(r"(<script\b[^>]*>).*?(</script\s*>)", re.S | re.I)
_COMMENT = re.compile(r"<!--.*?-->", re.S)
#: The most files one capture writes: a report root is ~70 today; a crawl past this is following something wrong.
MAX_FILES = 2000


class CaptureError(errors.OperationFailed):
    pass


def secret_name(username: str) -> str:
    # The store's own rule (``db.web_auth_store.secret_ref_for``), not a second spelling of it.
    from dbabrain.db.web_auth_store import secret_ref_for

    return secret_ref_for(username)


def _set_aside(output: Path, now: datetime) -> str:
    if not output.exists() or not any(output.iterdir()):
        return ""
    archive = output.parent / "archive" / f"{output.name}_{now.strftime('%Y%m%dT%H%M%SZ')}"
    archive.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(output), str(archive))
    return str(archive)


def capture(*, base_url: str, reports_mount: str, console_mount: str, username: str, password: str,
            output: Path, opener: Any = None, now: Callable[[], datetime] | None = None) -> dict[str, Any]:
    """Sign in at ``<base_url>/<console_mount>/login``, then copy every page and data file under
    ``<base_url>/<reports_mount>/`` reachable from its index into ``output``."""
    base = str(base_url or "").rstrip("/")
    if not re.match(r"^https?://[^/]+$", base):
        raise CaptureError(f"{base_url!r} is not a web host's address (http://host:port)")
    if not username or not password:
        raise CaptureError("a console account and its password are required")
    root = "/" + str(reports_mount).strip("/") + "/"
    console = "/" + str(console_mount).strip("/")
    opener = opener or urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))

    login_page = opener.open(f"{base}{console}/login?next={urllib.parse.quote(root)}").read().decode("utf-8", "replace")
    form = {"username": username, "password": password, "next": root}
    token = _CSRF.search(login_page)
    if token:
        form["csrf"] = token.group(1)
    try:
        signed = opener.open(f"{base}{console}/login", urllib.parse.urlencode(form).encode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise CaptureError(f"the sign-in as {username!r} was refused ({exc.code})") from None
    if urllib.parse.urlparse(signed.geturl()).path.startswith(f"{console}/login"):
        raise CaptureError(f"the sign-in as {username!r} was refused")

    moment = (now or (lambda: datetime.now(timezone.utc)))()
    set_aside = _set_aside(output, moment)
    output.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()
    queue = [root]
    written: list[str] = []
    refused: list[str] = []
    failed: list[dict[str, str]] = []
    total = 0
    while queue:
        path = queue.pop(0)
        if path in seen:
            continue
        seen.add(path)
        if len(written) >= MAX_FILES:
            raise CaptureError(f"more than {MAX_FILES} files under {root}: stopped")
        try:
            response = opener.open(base + urllib.parse.quote(path, safe="/%._-"))
        except (urllib.error.URLError, OSError) as exc:
            failed.append({"path": path, "error": str(getattr(exc, "reason", exc))})
            continue
        final = urllib.parse.urlparse(response.geturl()).path
        name = final[len(root):] if final.startswith(root) else ""
        name = name or ("index.html" if final == root else "")
        if not name or "/" in name or name.startswith("."):
            refused.append(final)
            continue
        data = response.read()
        (output / name).write_bytes(data)
        written.append(name)
        total += len(data)
        if not name.endswith((".html", ".htm")):
            continue
        text = data.decode("utf-8", "replace")
        markup = _COMMENT.sub("", _SCRIPT_BODY.sub(r"\1\2", text))
        for ref in (double or single for double, single in _LINK.findall(markup)):
            # A link a script builds (``href="${esc(s.reportUrl)}"``) is not an address until the script runs.
            if ref.startswith(("mailto:", "data:", "javascript:")) or "${" in ref:
                continue
            target = urllib.parse.urlparse(urllib.parse.urljoin(base + final, ref))
            if f"{target.scheme}://{target.netloc}" != base or not target.path.startswith(root):
                # Another host, the console, a parent folder: never fetched, named.
                if ref not in refused:
                    refused.append(ref)
                continue
            queue.append(urllib.parse.unquote(target.path))
        for data_file in _DATA_FILE.findall(text):
            queue.append(root + data_file)
    return {"success": True, "operation": "capture-reports", "base_url": base, "reports": root,
            "username": username, "output": str(output), "set_aside": set_aside,
            "files": len(written), "bytes": total, "written": sorted(written),
            "refused": sorted(refused), "failed": failed,
            "message": f"{len(written)} file(s), {total} bytes from {base}{root} into {output}"
                       + (f"; {len(failed)} could not be read" if failed else "")}
