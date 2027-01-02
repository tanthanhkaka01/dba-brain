"""The kit's app frame around a published report page (2.1).

The report pages follow dbabrain.dev's common template, the whole kit - on a node too, without the site's header.
The pages wore the kit's look but not its frame - a card-shaped banner with tabs, unlike every other page of the
family. Now each page is the kit's app frame (kit README, "App frame"): a side menu with the report pages, a top bar
with the page's title, scope, snapshot and theme switch, and the page as it was under them.

One page, two places. ``<!-- kit:header -->`` opens the body: on a node it stays a comment (no family header - the
operator's choice), on dbabrain.dev the site's build fills it with the family header (kit 1.17.4 sticks the side
menu and the top bar under it). The page scrolls with the window, not inside the frame (charts, sticky table heads,
anchors rely on it) - not the kit's ``body.k-app-fill``.

:func:`wrap` moves the frame parts :func:`dbabrain.lib.page_banner.render` writes - between ``<!--dbo:side-->``,
``<!--dbo:top-->``, ``<!--dbo:alert-->`` and ``<!--dbo:foot-->`` markers, wherever the page placed them - out of the page and wraps the
body's content in the frame; :func:`finish` inlines ``kit.js`` (the theme before paint, the fold and the drawer)
in ``<head>`` and the icons the page names as ``<symbol>``s, so a page fetches nothing. ``lib.page_kit.inline``
calls both, around the stylesheet: the stylesheet is filtered to the words of the page *without* kit.js, whose
text names nearly every class of the kit. Both are idempotent; a page with no banner is left as it is.

Pure apart from reading the vendored kit's files, once.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from dbabrain.lib import page_source

#: dbabrain.dev's site kit, vendored: copied from that repository's ``kit/``, never edited here. Named in this
#: module, which imports nothing of page_kit (page_kit calls it), and read by page_kit from here.
SITE_KIT_DIR = Path(__file__).resolve().parent / "vendor" / "site_kit"

#: The markers :func:`dbabrain.lib.page_banner.render` writes around each frame part.
PARTS = ("side", "top", "alert", "foot")

#: What opens the framed body: the family header's place. dbabrain.dev's build replaces it; a node leaves it.
KIT_HEADER = "<!-- kit:header -->"

#: The line every framed page's kit.js block opens with, so a page carries it once.
SCRIPT_MARK = "/* dbabrain.dev site kit - kit.js, inlined */"

#: The classes kit.js sets at run time (``k-js`` on <html>, the drawer's ``is-open`` and its backdrop, the box a
#: calendar day's text is measured in, kit 1.17.6):
#: no page names them, and the stylesheet keeps only the rules whose classes the page names.
RUNTIME_WORDS = "k-js is-open k-side-backdrop k-cal__tip-measure"

#: Tabler's dark rules follow ``data-bs-theme``; the kit's tokens follow ``data-theme``, which kit.js sets from the
#: reader's choice (``localStorage["theme"]``, the family's one key) or the system. This keeps the two equal, from
#: the first paint and on every switch. Nothing is sent anywhere.
THEME_SYNC = ('<script>(function(){var r=document.documentElement;function s(){'
              'r.setAttribute("data-bs-theme",r.getAttribute("data-theme")==="dark"?"dark":"light")}s();'
              'if(window.MutationObserver)new MutationObserver(s).observe(r,{attributes:true,'
              'attributeFilter:["data-theme"]})})();</script>')

_BODY_OPEN = re.compile(r"<body\b[^>]*>", re.IGNORECASE)
_USE = re.compile(r'<use href="#([a-z0-9-]+)"')
_SVG = re.compile(r"<svg\b([^>]*)>(.*)</svg>", re.DOTALL)
_VIEWBOX = re.compile(r'viewBox="([^"]+)"')


def _part(page: str, name: str) -> tuple[str, str]:
    """``(page without the part, the part)``; the part is ``""`` when the page carries none."""
    start, end = f"<!--dbo:{name}-->", f"<!--/dbo:{name}-->"
    at = page.find(start)
    if at < 0:
        return page, ""
    stop = page.find(end, at)
    if stop < 0:
        return page, ""
    return page[:at] + page[stop + len(end):], page[at + len(start):stop]


def framed(page: str) -> bool:
    return 'class="k-app"' in page


def wrap(page: str) -> str:
    """``page`` with its body in the kit's app frame, built from the parts its banner wrote."""
    if framed(page) or "<!--dbo:side-->" not in page:
        return page
    parts = {}
    for name in PARTS:
        page, parts[name] = _part(page, name)
    opened = _BODY_OPEN.search(page)
    closed = page.lower().rfind("</body>")
    if not opened or closed < opened.end():
        return page
    content = page[opened.end():closed]
    body = (KIT_HEADER + '<div class="k-app">' + parts["side"]
            + '<div class="k-app__main">' + parts["top"]
            + '<main id="main" class="k-app__body">' + parts["alert"] + content + parts["foot"] + "</main></div></div>")
    page = page[:opened.end()] + body + page[closed:]
    head_end = page.lower().find("</head>")
    return page if head_end < 0 else page[:head_end] + THEME_SYNC + page[head_end:]


def kit_script() -> str:
    """The kit's script as the pages carry it: without its source's comments (``lib.page_source``)."""
    return page_source.read(SITE_KIT_DIR / "kit.js")


@lru_cache(maxsize=None)
def symbol(name: str) -> str:
    """The kit's icon ``name`` as a ``<symbol>`` (Phosphor, MIT), or ``""`` when the copy does not carry it."""
    path = SITE_KIT_DIR / "icons" / f"{name}.svg"
    if not path.is_file():
        return ""
    found = _SVG.search(path.read_text(encoding="utf-8"))
    if not found:
        return ""
    box = _VIEWBOX.search(found.group(1))
    return (f'<symbol id="{name}" viewBox="{box.group(1) if box else "0 0 256 256"}" fill="currentColor">'
            f"{found.group(2).strip()}</symbol>")


def finish(page: str) -> str:
    """A framed page with kit.js in its ``<head>`` and the icons it uses as symbols after ``<body>``."""
    if not framed(page) or SCRIPT_MARK in page:
        return page
    names = sorted(set(_USE.findall(page)))
    symbols = "".join(symbol(name) for name in names)
    opened = _BODY_OPEN.search(page)
    if opened and symbols:
        page = (page[:opened.end()] + '<svg aria-hidden="true" style="position:absolute;width:0;height:0;overflow:hidden">'
                + symbols + "</svg>" + page[opened.end():])
    # In <head>, without defer: kit.js sets the theme before the page paints (its own rule). At the head's end, not
    # its start: 24 KB before <meta charset> would push it past the 1024 bytes a browser reads it in. Before the
    # theme sync, which reads the data-theme kit.js sets.
    at = page.find(THEME_SYNC)
    if at < 0:
        at = page.lower().find("</head>")
    if at < 0:
        return page
    script = "<script>" + SCRIPT_MARK + "\n" + kit_script() + "</script>"
    return page[:at] + script + page[at:]
