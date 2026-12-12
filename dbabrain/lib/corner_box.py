"""The report pages' corner box: what a page is given to draw it, and what its two routes take (2.1, 1.569).

The operator, 2026-12-11: *attach petweb's AI Q&A and its feedback box to the dbabrain report pages; keep the
assistant's name; full logs like petweb.* dbabrain.dev's site kit already draws that box (kit 1.19.0, ``k-assist``: ask
the assistant, leave feedback, report a page's bug, get in touch) on a page marked ``<html data-k-assist="<api>/">``
- the report pages carry the kit, so the box is the kit's, never a second one written here.

The box is the serving node's, not the page's: the same page is published on dbabrain.dev/reports/, where no
console answers. So the web host adds it as it serves a report page to a signed-in reader whose level the
assistant's settings allow (:func:`with_corner_box`), and nothing is written into the page on disk:

* ``data-k-assist`` on ``<html>`` - the console's ``api/assist/`` routes;
* the kit's own rules for the box: a report page carries only the rules of the classes it names, and the box's
  are named only in ``kit.js`` (:func:`box_style`);
* the icons it draws, as ``<symbol>``\\ s - a report page fetches nothing (:func:`box_symbols`);
* its settings (``<script id="k-assist">``) and the assistant's name in its title and greeting - the kit says
  *dbabrain assistant* and *I answer from what dbabrain.dev says*; here the node's own assistant answers from the
  node's own data.

Pure apart from reading the vendored kit, once.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from typing import Any

from dbabrain.lib import errors, page_frame
from dbabrain.lib.page_frame import _BODY_OPEN
from dbabrain.lib.page_kit import _CLASS, _split_blocks

#: What a question in the box may be - the kit's own ``maxlength`` on its question box.
QUESTION_MAX_CHARS = 1500
#: The longest talk a question may carry: its turns are counted, the text of the earlier ones is not read - the
#: conversation the model takes is the store's.
MAX_TURNS = 200
#: dbabrain.dev's feedback rules (functions/api/assist/feedback.js): the kinds, the longest message, an email
#: or none, a nonce, a page path.
FEEDBACK_KINDS = ("feedback", "bug", "question")
FEEDBACK_MAX_CHARS = 4000
_AN_EMAIL = re.compile(r"^[^\s@<>]{1,100}@[^\s@<>]{1,100}\.[^\s@<>]{2,30}$")
_A_NONCE = re.compile(r"^[\w-]{8,40}$")
_A_PAGE = re.compile(r"^/[\w\-./?=&%#]{0,400}$")


class BoxRequestRefused(errors.RequestError):
    """A request to the box's routes that is not what the kit sends."""


def _page(value: Any) -> str:
    text = str(value or "")
    return text if _A_PAGE.match(text) else ""


def _lang(value: Any) -> str:
    return "vi" if value == "vi" else "en"


def question_of(body: Any) -> dict[str, Any]:
    """The kit's ``POST <api>chat {messages, lang, page}`` as a question: the last message (the reader's), the turn
    it is (1 = the box's talk started again: a new conversation), the page and the language."""
    if not isinstance(body, dict):
        raise BoxRequestRefused("a JSON object")
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages or len(messages) > 2 * MAX_TURNS:
        raise BoxRequestRefused("messages: the talk, the question last")
    last = messages[-1]
    if not isinstance(last, dict) or last.get("role") != "user":
        raise BoxRequestRefused("messages: the last one is the reader's question")
    question = str(last.get("content") or "").strip()
    if not question:
        raise BoxRequestRefused("messages: the question is empty")
    if len(question) > QUESTION_MAX_CHARS:
        raise BoxRequestRefused(f"messages: a question is {QUESTION_MAX_CHARS} characters at most")
    turn = sum(1 for item in messages if isinstance(item, dict) and item.get("role") == "user")
    return {"question": question, "turn": max(turn, 1), "page": _page(body.get("page")), "lang": _lang(body.get("lang"))}


def feedback_of(body: Any) -> dict[str, Any]:
    """The kit's ``POST <api>feedback {kind, message, email, page, lang, nonce, website}`` as a row, on
    dbabrain.dev's terms. ``website`` - a field no person sees - is returned for the caller to act on."""
    if not isinstance(body, dict):
        raise BoxRequestRefused("a JSON object")
    kind = str(body.get("kind") or "")
    if kind not in FEEDBACK_KINDS:
        raise BoxRequestRefused(f"kind: {', '.join(FEEDBACK_KINDS)}")
    message = str(body.get("message") or "").strip()
    if not message:
        raise BoxRequestRefused("message: the text")
    if len(message) > FEEDBACK_MAX_CHARS:
        raise BoxRequestRefused(f"message: {FEEDBACK_MAX_CHARS} characters at most")
    email = str(body.get("email") or "").strip()
    if email and not _AN_EMAIL.match(email):
        raise BoxRequestRefused("email: an address, or none")
    nonce = str(body.get("nonce") or "")
    if not _A_NONCE.match(nonce):
        raise BoxRequestRefused("nonce: 8 to 40 letters, digits or dashes")
    return {"kind": kind, "message": message, "email": email, "page": _page(body.get("page")),
            "lang": _lang(body.get("lang")), "nonce": nonce, "website": str(body.get("website") or "")}


def same_origin(headers: dict[str, str]) -> bool:
    """Whether a POST to the box came from a page of this listener.

    The kit's ``fetch`` sends JSON and no form token: the console's CSRF token is per session and a report page is a
    file on disk. What holds instead is what a browser sends and a page elsewhere cannot forge: the session cookie
    is ``SameSite=Lax`` (no cookie on a cross-site POST), a JSON body is a request a cross-site form cannot make
    without the browser asking first, and the browser's ``Sec-Fetch-Site`` and ``Origin`` name where it came from."""
    content_type = str(headers.get("content-type") or "").lower()
    if "application/json" not in content_type:
        return False
    site = str(headers.get("sec-fetch-site") or "").lower()
    if site and site not in ("same-origin", "none"):
        return False
    origin = str(headers.get("origin") or "")
    if origin and origin != "null":
        host = origin.split("://", 1)[-1].split("/", 1)[0].lower()
        if host != str(headers.get("host") or "").lower():
            return False
    return True


# --------------------------------------------------------------------------- #
# The page
# --------------------------------------------------------------------------- #
@lru_cache(maxsize=1)
def _assist_source() -> str:
    """The kit's own code of the box (``const assist = ...``): the classes and icons it draws are read from it, so
    a kit that adds one is followed without a list here to keep."""
    script = page_frame.kit_script()
    start = script.find("const assist = () => {")
    end = script.find("if (document.readyState === 'loading')", start)
    return script[start:end] if start >= 0 and end > start else ""


@lru_cache(maxsize=1)
def box_classes() -> frozenset[str]:
    """Every kit class the box's code names, and the one it sets on ``<html>``."""
    return frozenset(re.findall(r"\bk-[a-z0-9_-]*[a-z0-9]", _assist_source())) | {"k-has-assist", "k-icon"}


@lru_cache(maxsize=1)
def box_icons() -> tuple[str, ...]:
    """The icons the box draws (``icon('robot')`` ...), and the one a contact without its own icon takes."""
    return tuple(dict.fromkeys([*re.findall(r"icon\('([a-z0-9-]+)'\)", _assist_source()),
                                *re.findall(r"icon\(c\.icon \|\| '([a-z0-9-]+)'\)", _assist_source())]))


def _rules(css: str, classes: frozenset[str]) -> str:
    kept: list[str] = []
    for prelude, body in _split_blocks(css):
        if prelude.startswith("@"):
            if prelude.startswith(("@media", "@supports", "@container")) and body:
                inner = _rules(body, classes)
                if inner:
                    kept.append(prelude + "{" + inner + "}")
            continue
        if set(_CLASS.findall(prelude)) & classes:
            kept.append(prelude + "{" + body + "}")
    return "".join(kept)


@lru_cache(maxsize=1)
def box_style() -> str:
    """The kit's rules that name a class of the box - its own (``k-assist*``) and the kit's parts it uses
    (``k-btn``, ``k-input``, ``k-icon-btn``, ``k-linkcard``) - in the kit's order. The kit's tokens are on the page."""
    css = (page_frame.SITE_KIT_DIR / "kit.css").read_text(encoding="utf-8")
    return "/* dbabrain.dev site kit - the corner box's rules */" + _rules(css, box_classes())


def box_symbols(page: str) -> str:
    """The box's icons as ``<symbol>``\\ s the page does not carry yet."""
    return "".join(page_frame.symbol(name) for name in box_icons() if f'id="{name}"' not in page)


def _html_attribute(value: str) -> str:
    return (value.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;"))


def _script_json(value: Any) -> str:
    # In a <script>: "</" would end it.
    return json.dumps(value, ensure_ascii=False).replace("</", "<\\/")


def box_texts(name: str) -> dict[str, str]:
    """What the box says in the node's assistant's name - the kit's words are dbabrain.dev's assistant's."""
    return {
        "title": f"{name} - dbabrain's assistant",
        "open": f"Ask {name}, dbabrain's assistant",
        "hello": (f"Hi, I'm {name}. Ask me about this estate - its servers, backups, restores, metrics and jobs, or "
                  "the page you are on. I read this node's data with read-only tools and propose what to do; I "
                  "change nothing."),
        "note": "Every question, answer and tool call is kept in this node's store, with your console account.",
    }


#: Renames the kit's title and greeting once kit.js has drawn the box (on DOMContentLoaded, as kit.js does - this
#: script is after it), and again whenever the box starts a new talk (it draws its greeting again).
_RENAME = ("(function(){var T=%s;function go(){var b=document.querySelector('.k-assist');if(!b)return;"
           "var h=b.querySelector('.k-assist__head strong');if(h)h.textContent=T.title;"
           "var p=b.querySelector('.k-assist__panel');if(p)p.setAttribute('aria-label',T.title);"
           "var l=b.querySelector('.k-assist__launch');if(l)l.setAttribute('aria-label',T.open);"
           "var g=b.querySelector('.k-assist__log');function hi(){var f=g&&g.firstElementChild;"
           "if(f&&f.classList.contains('k-assist__msg--bot')&&f.textContent!==T.hello)f.textContent=T.hello;}"
           "hi();if(g&&window.MutationObserver)new MutationObserver(hi).observe(g,{childList:true});}"
           "if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',go);else go();})();")

_HTML_OPEN = re.compile(r"<html\b[^>]*>", re.IGNORECASE)


def with_corner_box(page: str, *, api: str, name: str, contact: list[dict[str, str]] | None = None) -> str:
    """``page`` with the kit's corner box answered at ``api`` (``/<console>/api/assist/``), in ``name``'s words.

    Only a page that carries the kit's script (``lib.page_frame``): without it nothing would draw the box. A page
    that is marked already is left as it is."""
    opened = _HTML_OPEN.search(page)
    # On <html> itself: kit.js, inlined in the page, names the attribute too.
    if page_frame.SCRIPT_MARK not in page or not opened or "data-k-assist" in opened.group(0):
        return page
    head_end = page.lower().find("</head>")
    body_end = page.lower().rfind("</body>")
    if head_end < 0 or body_end < head_end:
        return page
    texts = box_texts(name)
    config = {"contact": list(contact or []), "note": texts["note"]}
    tail = (f'<script type="application/json" id="k-assist">{_script_json(config)}</script>'
            f"<script>{_RENAME % _script_json(texts)}</script>")
    page = page[:body_end] + tail + page[body_end:]
    symbols = box_symbols(page)
    body_open = _BODY_OPEN.search(page)
    if symbols and body_open:
        page = (page[:body_open.end()] + '<svg aria-hidden="true" style="position:absolute;width:0;height:0;'
                f'overflow:hidden">{symbols}</svg>' + page[body_open.end():])
    head_end = page.lower().find("</head>")
    page = page[:head_end] + f"<style>{box_style()}</style>" + page[head_end:]
    opened = _HTML_OPEN.search(page)
    at = opened.start() + len("<html")
    return page[:at] + f' data-k-assist="{_html_attribute(api)}"' + page[at:]
