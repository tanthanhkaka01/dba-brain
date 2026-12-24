"""What a report page is made of, without the comments of its source.

A comment is for whoever edits the source: why a rule is there, what failed before it. Every published page carried them all -
its template's, its script's, the site kit's - to readers who should read none of it, and paid for them in bytes.

**Taken out of the sources, never out of a finished page.** A page's data is put into its template: a name, a path or a statement
that reads ``/* ... */`` is data and stays. So a template, a script and a stylesheet are cleaned as they are read, once a process,
before anything of the estate is in them - which also costs a build nothing.

**A script is read by its own rules.** ``/*`` stands in a string, ``//`` in an address inside a template literal, and
``/[/*]/`` is a regular expression: :func:`script` walks the text token by token and takes out what the language calls a comment,
wherever it stands. A block of several lines leaves a line break, as the language reads it.

**What stays**: a licence's comment (``/*! ... */``), and the marks a program reads - they are written by ``page_kit`` and
``page_frame`` after this, or in :data:`_MARK`.

Pure text.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from dbabrain.lib import errors

#: The HTML comments that are read: the place of the family's header, and the frame parts of ``page_banner``.
_MARK = re.compile(r"<!--\s*(?:kit:|/?dbo:)")

_BLOCK = re.compile(r"(<(script|style)\b[^>]*>)(.*?)(</\2\s*>)", re.DOTALL | re.IGNORECASE)
_HTML_COMMENT = re.compile(r"([ \t]*)<!--.*?-->([ \t]*\n)?", re.DOTALL)

_STRING = r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'"""
_CSS = re.compile(_STRING + r"|(?P<comment>[ \t]*/\*(?!!).*?\*/(?P<end>[ \t]*\n)?)", re.DOTALL)

#: The next thing of a script that is not plain code: a comment, a string, the start of a template literal, a brace, a slash.
_JS = re.compile(r"(?P<comment>//[^\n]*|/\*.*?\*/)|(?P<string>" + _STRING + r")|(?P<other>[`{}/])", re.DOTALL)
#: The text of a template literal, up to its end or to the ``${`` of an expression.
_TEMPLATE = re.compile(r"(?:\\.|\$(?!\{)|[^`\\$])*(?P<end>`|\$\{)", re.DOTALL)
_REGEX = re.compile(r"/(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\[\n])+/[a-z]*")
#: A slash after one of these words begins a regular expression, as it does after an operator or an opening bracket.
_BEFORE_REGEX = re.compile(r"(?:^|[=(,:;!&|?{}\[+\-*%<>~^]|=>|\b(?:return|typeof|case|in|of|delete|void|throw|new|do|else))\s*\Z")


class SourceUnreadable(errors.OperationFailed, ValueError):
    """A script this reader cannot follow to its end: nothing is guessed about where its comments are."""


def _without(comment: str, *, whole_line: bool) -> str:
    """What stands where a comment stood."""
    if comment.startswith("/*!"):
        return comment
    if whole_line:
        return ""
    return "\n" if "\n" in comment else " " if comment.startswith("/*") else ""


@lru_cache(maxsize=64)
def script(text: str) -> str:
    """A script without its comments."""
    out: list[str] = []
    at = copied = 0
    holes: list[int] = []  # the braces open in each ``${`` that is being read
    depth = 0

    def template(position: int) -> int:
        nonlocal depth
        found = _TEMPLATE.match(text, position)
        if not found:
            raise SourceUnreadable(f"a template literal that does not end: {text[max(0, position - 1):position + 60]!r}")
        if found["end"] == "${":
            holes.append(depth)
            depth = 0
        return found.end()

    while True:
        found = _JS.search(text, at)
        if not found:
            break
        at = found.end()
        if found["comment"]:
            start, line = found.start(), text.rfind("\n", 0, found.start()) + 1
            tail = re.compile(r"[ \t]*(\n|\Z)").match(text, at)
            whole_line = not text[line:start].strip() and tail is not None and start >= copied
            if whole_line and not found["comment"].startswith("/*!"):
                start, at = max(line, copied), tail.end()
            out += [text[copied:start], _without(found["comment"], whole_line=whole_line)]
            copied = at
        elif found["other"] == "`":
            at = template(at)
        elif found["other"] == "{":
            depth += 1
        elif found["other"] == "}":
            if depth:
                depth -= 1
            elif holes:
                depth = holes.pop()
                at = template(at)
        elif found["other"] == "/":
            before = text[max(copied, found.start() - 40):found.start()]
            if _BEFORE_REGEX.search(before if before.strip() else "".join(out)[-40:] + before):
                regex = _REGEX.match(text, found.start())
                if not regex:
                    raise SourceUnreadable(f"a regular expression that does not end: {text[found.start():found.start() + 60]!r}")
                at = regex.end()
    if holes or depth:
        raise SourceUnreadable("a script whose braces do not close")
    return "".join(out) + text[copied:]


@lru_cache(maxsize=64)
def style(text: str) -> str:
    """A stylesheet without its comments."""
    return _CSS.sub(lambda m: m[0] if m["comment"] is None
                    else "" if m.start() == 0 or text[m.start() - 1] == "\n" else "\n" if m["end"] else " ", text)


def _markup(text: str) -> str:
    def left(found: re.Match) -> str:
        if _MARK.match(found[0].lstrip()):
            return found[0]
        whole_line = found.start() == 0 or found.string[found.start() - 1] == "\n"
        return "" if whole_line and found[2] else found[1] + (found[2] or "")

    return _HTML_COMMENT.sub(left, text)


@lru_cache(maxsize=32)
def page(text: str) -> str:
    """A page's template without its comments: its markup's, its styles', its scripts'. A block of JSON is a script whose
    every text is a string: nothing of it is a comment."""
    out: list[str] = []
    at = 0
    for block in _BLOCK.finditer(text):
        out.append(_markup(text[at:block.start()]))
        opened, kind, body = block[1], block[2].lower(), block[3]
        out += [opened, style(body) if kind == "style" else script(body), block[4]]
        at = block.end()
    return "".join(out) + _markup(text[at:])


@lru_cache(maxsize=16)
def read(path: Path) -> str:
    """A template or a script of the package, read once a process and without its comments."""
    text = Path(path).read_text(encoding="utf-8")
    return script(text) if Path(path).suffix == ".js" else page(text)
