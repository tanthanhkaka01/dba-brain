"""What a secret looks like on its way out, and taking it out (0.34.0; moved down in 0.38.0).

Two layers, and both are needed:

* :func:`mask_sensitive_text` - the SHAPES a secret is printed in (``password=x``, ``"password":"x"``, ``PASSWORD 'x'``,
  ``scheme://user:x@host``, ``-P x``, ``--key x``, ``sys/x@tns``, ``IDENTIFIED BY x``, ``DBABRAIN_SECRET_KEY=x``, a private
  key's block). It catches a value nobody told it about.
* :class:`Redactor` - every VALUE of the encrypted secret store, and the node's own passphrase where this process holds
  it, taken out wherever it appears: as itself, as any JSON writer spells it - also JSON inside a string of JSON - and in
  base64 or hex. It catches a password printed in plain prose.

**A net, not a wall**: whoever can run a command on a machine can spell a value in a way no list holds. And on a node with
a secret broker (a worker, 2.0.0) no child process holds the passphrase, so there only its shape is known, not its value.

Moved here from ``telegram`` when a second app needed them: the MCP server (``dbabrain mcp``) hands
every answer to a model, exactly as the Telegram assistant does. Pure.
"""

from __future__ import annotations

import base64
import re
from bisect import bisect_right
from typing import Any

from dbabrain.lib.result_format import compact_json

#: What stands before a value that is masked already: a text is masked more than once on its way (the assistant's), and
#: the second pass took what followed ``password=***`` for the value. In its quotes too, where the shape keeps them.
_NOT_MASKED = r"(?!\\*[\"']?\*\*\*(?:\W|$))"

#: A private key's block, to its end or the end of the text; and an age identity.
_KEY_BLOCK = re.compile(r"(-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----)(?:.*?-----END (?:[A-Z0-9]+ )*PRIVATE KEY"
                        r"(?: BLOCK)?-----|.*)", re.DOTALL)
_AGE_KEY = re.compile(r"(AGE-SECRET-KEY-1)[0-9A-Z]+", re.IGNORECASE)

#: The names a key goes by where ``secret`` and ``password`` do not stand right before the ``=``: the node's own
#: passphrase (``DBABRAIN_SECRET_KEY``, ``DBABRAIN_KEY_BASE64``) left in an environment's listing as it was until 2.9.
#: ``passphrase:`` alone is prose in this product's own messages; it is a name after an underscore, or before ``=``.
#: What stands before these words in the name is not matched: reading it from every letter of a long run - a hex dump, a
#: table's line of dashes - took the square of its length, seconds for 8,000 characters.
_NAMED_KEY = re.compile(
    r"((?:SECRET_KEY|KEY_BASE64|_PASSPHRASE|\bPASSPHRASE(?=[ \t]*=))[\"']?[ \t]*[:=][ \t]*)"
    + _NOT_MASKED + r"(\"[^\"\n]*\"|'[^'\n]*'|[^,\s]+)", re.IGNORECASE)

#: An environment as a table - PowerShell's ``Get-ChildItem env:`` puts no ``=`` between a name and its value. A line of
#: one such name and one value; a word of small letters (``unreadable``) is what a report says of a name.
_NAMED_IN_A_TABLE = re.compile(
    r"^([ \t]*[A-Z][A-Z0-9_]*_(?:SECRET_KEY|KEY_BASE64|PASSPHRASE|PASSWORD|TOKEN|SECRET|PWD)[ \t]+)"
    + _NOT_MASKED + r"(?=\S*[^a-z\s])\S{8,}([ \t]*\r?)$", re.MULTILINE)

#: A name whose value is a secret, by how it ends (``db_password``, ``access_token``) - ``password_policy`` and
#: ``password_ref`` are none. ``on_missing_secret`` says what to do without one, and a field named ``passphrase`` alone is
#: this product's own sentence on where it is read from, as above.
_SECRET_NAME = r"(?:password|token|(?<!missing_)secret|pwd|(?<=\w)passphrase|secret_key|key_base64)"
_IS_SECRET_NAME = re.compile(_SECRET_NAME + r"\Z", re.IGNORECASE)

#: ``"password":`` as JSON writes a name, ``'password':`` as Python prints one, ``"Password"=`` as Windows exports its
#: registry - and what the quote is escaped with: ``\"password\":`` is JSON inside a string of JSON.
_QUOTED_NAME = re.compile(_SECRET_NAME + r"(\\*)([\"'])[ \t]*[:=][ \t]*", re.IGNORECASE)
_OPENING_QUOTE = re.compile(r"(\\*)([\"'])")
_QUOTE_OR_LINE_END = re.compile(r"[\"'\r\n]")
_NUMBER = re.compile(r"-?\d[\d.eE+-]*")
#: What a guide writes where the reader's own value goes. Masked, the reader copies the mask.
_PLACEHOLDER = re.compile(r"<[^<>]*>|\.\.\.|\*\*\*")

#: ``ALTER ROLE x PASSWORD 'y'`` (PostgreSQL): no ``=`` and no ``:``. On one line, and to the end of a statement that was cut
#: before its closing quote - ``pg_stat_activity`` cuts them.
_PASSWORD_LITERAL = re.compile(r"\b(PASSWORD[ \t]+(?:N|E|U&)?)'[^'\n]*(?:''[^'\n]*)*(?:'|\Z)", re.IGNORECASE)

#: ``scheme://user:password@host``, its slashes escaped or not. A port is no password (``http://host:8080?to=a@b``), and an
#: image's digest no host (``docker://name:tag@sha256:...``). The value ends at a slash, which a URL's password never holds
#: as itself - so no two matches read the same text.
_IN_A_URL = re.compile(r"(:\\*/\\*/[^\s/@:\"'\\]*:)(?!\d{1,5}[/?#,;|<>)\]}'\"\\])(?:[^\s/\"\\]|\\[^\s/\"])+@(?!sha\d+:)",
                       re.IGNORECASE)

#: A value after ``password=``: a quoted one whole - it may hold a blank - with what a shell joins to it. A quote that a
#: blank or a mark follows closes one (*the field "password:" and the field "token:"*) and opens none.
_VALUE = (r"((?:(?:N|E|U&)?'(?![\s,:;)}\]])[^'\n]*(?:''[^'\n]*)*'|\"(?![\s,:;)}\]])(?:[^\"\\\n]|\\.)*\")[^,\s]*"
          r"|[^,\s]+)")


def _string_end(text: str, start: int, escapes: int, quote: str) -> int:
    """Where the string that opened right before ``start``, its ``quote`` behind ``escapes`` backslashes, ends.

    Every level of JSON doubles the backslashes, so a quote closes this string when, past those of whole escaped
    backslashes, exactly ``escapes`` stand before it; more is a quote the string holds. No string runs over a line's end:
    one that was cut ends there."""
    for found in _QUOTE_OR_LINE_END.finditer(text, start):
        at = found.start()
        if found.group() in "\r\n":
            return at
        if found.group() != quote:
            continue
        first = at
        while first > start and text[first - 1] == "\\":
            first -= 1
        if (at - first) % (2 * (escapes + 1)) == escapes:
            return at - escapes
    return len(text)


def _mask_quoted_values(text: str) -> str:
    """``"password":"x"`` as ``"password":"***"``: the quotes stay, so what was JSON still is."""
    out, done = [], 0
    for name in _QUOTED_NAME.finditer(text):
        if name.start() < done:
            continue  # inside a value taken out already
        opened = _OPENING_QUOTE.match(text, name.end())
        if opened is not None:
            start, end, mask = opened.end(), _string_end(text, opened.end(), len(opened.group(1)), opened.group(2)), "***"
            if start == end or _PLACEHOLDER.fullmatch(text, start, end):
                continue
        else:
            number = _NUMBER.match(text, name.end())
            if number is None:
                continue  # null, true, an object: no value
            quote = name.group(1) + name.group(2)
            start, end, mask = number.start(), number.end(), f"{quote}***{quote}"
        out += (text[done:start], mask)
        done = end
    return "".join((*out, text[done:])) if out else text


def mask_sensitive_text(text: str) -> str:
    masked = _KEY_BLOCK.sub(r"\1 ***", str(text))
    masked = _AGE_KEY.sub(r"\1***", masked)
    masked = _mask_quoted_values(masked)
    masked = _PASSWORD_LITERAL.sub(r"\1'***'", masked)
    masked = _IN_A_URL.sub(r"\1***@", masked)
    masked = _NAMED_KEY.sub(lambda found: found.group(0) if found.group(2).lower() in _PROSE_WORDS
                            else f"{found.group(1)}***", masked)
    masked = _NAMED_IN_A_TABLE.sub(r"\1***\2", masked)
    # On one line (1.5.0): `\s*` crossed line breaks, so the assistant's "it holds the password:"
    # followed by a blank line and `Remove-Item instance.json` came out "the password=*** instance.json" -
    # the command to delete the file with the password in it was what got masked.
    masked = re.sub(r"(?i)(password|token|secret|pwd)[ \t]*[:=][ \t]*" + _NOT_MASKED + _VALUE,
                    lambda found: found.group(0) if found.group(2).lower() in _PROSE_WORDS else f"{found.group(1)}=***",
                    masked)
    masked = re.sub(r"(?i)(-P\s+)" + _NOT_MASKED + r"(\"[^\"]+\"|'[^']+'|\S+)", r"\1***", masked)
    masked = re.sub(r"(?i)(--key(?:-base64|_base64)?[=\s]+)" + _NOT_MASKED + r"(\"[^\"]+\"|'[^']+'|\S+)", r"\1***", masked)
    # Oracle/SQL shapes a DB tool echoes back on failure, which the key=value rules above
    # do not cover: `sys/secret@TNS` in a connect string, and `IDENTIFIED BY "secret"`.
    # The account's name is bounded: `a$a$a$...` begins a name at every letter.
    masked = re.sub(r"(?i)\b([A-Za-z][\w$#]{0,127})/(\"[^\"]+\"|'[^']+'|[^\s@/]+)(@\S+)", r"\1/***\3", masked)
    masked = re.sub(r"(?i)(identified\s+by\s+)" + _NOT_MASKED + r"(\"[^\"]+\"|'[^']+'|\S+)", r"\1***", masked)
    # MySQL: IDENTIFIED WITH <plugin> BY 'x' | AS '<hash>', MariaDB: IDENTIFIED VIA <plugin> USING 'x' | PASSWORD('x').
    masked = re.sub(r"(?i)(identified\s+(?:with|via)\s+[\w'\"`]{1,80}\s+(?:by|as|using)\s+(?:password\s*\(\s*)?)" + _NOT_MASKED
                    + r"(\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'|0x[0-9a-f]+)", r"\1***", masked)
    return masked


#: Words that follow "password:" in a sentence, never as the password: the assistant's "username and password: the
#: monitoring login" came out "password=*** monitoring login". A secret the store holds is still taken out by its
#: value, whatever word it is.
_PROSE_WORDS = frozenset({"the", "a", "an", "your", "its", "their", "this", "that", "these", "those", "each", "every",
                          "one", "any", "some", "both", "no", "not", "and", "or", "it", "is", "are"})

#: From this length a value is looked for in base64 and hex too: the hex of a shorter one is eight digits or fewer,
#: which ordinary data holds by chance.
ENCODED_FROM = 8


def encodings(value: str) -> tuple[str, ...]:
    """``value`` as base64 (of UTF-8, and of UTF-16 as PowerShell writes it; the ``=`` at its end left off, for some
    writers leave it off) and as hex. None for a short one (:data:`ENCODED_FROM`)."""
    if len(value) < ENCODED_FROM:
        return ()
    plain, wide = value.encode("utf-8"), value.encode("utf-16-le")
    return (*(base64.b64encode(data).decode("ascii").rstrip("=") for data in (plain, wide)),
            plain.hex(), plain.hex().upper())


#: One character as JSON escapes it: a pair of surrogates, a number, or a letter after the backslash. Every writer escapes
#: another set - PowerShell 5.1 ``&`` and ``'``, .NET ``+``, SQL Server ``/``, most of them what is no ASCII - so the text is
#: read back rather than each stored value spelt every way.
_ESCAPED = re.compile(r"\\(?:u([dD][89abAB][0-9a-fA-F]{2})\\u([dD][c-fC-F][0-9a-fA-F]{2})|u([0-9a-fA-F]{4})|([\"\\/bfnrt]))")
_LETTERS = {"b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
#: How many times a string's escapes are read: JSON in a string, that JSON in a string, and once more. A bound, because
#: ``\u005cu005cu005c...`` gives another escape at every reading.
_READINGS = 3

#: Where each escape of a text ended: in the text as read, and in the text itself.
_Ends = tuple[list[int], list[int]]


def _character(found: re.Match[str]) -> str:
    high, low, number, letter = found.groups()
    if high:
        return chr(0x10000 + ((int(high, 16) - 0xD800) << 10) + int(low, 16) - 0xDC00)
    return chr(int(number, 16)) if number else _LETTERS.get(letter, letter)


def _readings(text: str, times: int) -> list[tuple[str, list[_Ends]]]:
    """``text``, and as it reads once its escapes are read, up to ``times`` over - each with the ends that lead back."""
    found: list[tuple[str, list[_Ends]]] = [(text, [])]
    for _ in range(times):
        parts: list[str] = []
        read, was = [], []
        done = length = 0
        for escape in _ESCAPED.finditer(text) if "\\" in text else ():
            parts += (text[done:escape.start()], _character(escape))
            length += escape.start() - done + 1
            done = escape.end()
            read.append(length)
            was.append(done)
        if not read:
            break
        text = "".join((*parts, text[done:]))
        found.append((text, [*found[-1][1], (read, was)]))
    return found


def _place(index: int, ends: list[_Ends]) -> int:
    """Where the character at ``index`` of a reading stands in the text it was read from."""
    for read, was in reversed(ends):
        before = bisect_right(read, index)
        if before:
            index = was[before - 1] + index - read[before - 1]
    return index


def _taken_out(text: str, values: list[str]) -> str:
    """``text`` with ``***`` where one of ``values`` stands, however its characters are escaped - an escape goes whole, so a
    string that was JSON still is."""
    spans = set()
    for plain, ends in _readings(text, _READINGS):
        for value in values:
            at = plain.find(value)
            while at >= 0:
                spans.add((_place(at, ends), _place(at + len(value), ends)))
                at = plain.find(value, at + len(value))
    out, done = [], 0
    for start, end in sorted(spans):
        if start >= done:
            out += (text[done:start], "***")
        done = max(done, end)
    return "".join((*out, text[done:]))


class Redactor:
    """Every value of the encrypted secret store, taken out of a text wherever it appears.

    ``passphrase``: what opens that store. It is no value of it, so nothing took it out until 2.9; '' in a process that
    does not hold it (``lib.secret_text.passphrase_in_process``)."""

    def __init__(self, secrets: dict[str, str] | None = None, *, passphrase: str = "") -> None:
        # The account a node was linked for is no secret of this file since 2.3 (it lives in the runtime store beside
        # the node's token), so it is no longer taken out of `asked_by` - and no ref is let through here.
        values = {str(value) for value in (*(secrets or {}).values(), passphrase) if len(str(value or "").strip()) >= 4}
        self.values = sorted({spelling for value in values for spelling in (value, *encodings(value))}, key=len, reverse=True)

    def __call__(self, text: str) -> str:
        return mask_sensitive_text(_taken_out(str(text), self.values))

    def json_text(self, answer: Any) -> str:
        """``answer`` as one line of JSON, each string of it redacted, and the value of a field named as a secret's -
        **still JSON**.

        Redacted as one text, a line ``DB_PASSWORD=x`` of a command's output took everything up to the next blank with
        it - the lines after it and the quote that closes the string - and the MCP server sent a call that had succeeded
        as an error, for its answer could not be read."""
        text = compact_json(answer)
        # What the answer holds at all, read once: most hold none, and then no string of it is searched. The first reading
        # is of the answer's own escapes - its strings as they are - so it takes one more than a string does.
        readings = [plain for plain, _ends in _readings(text, _READINGS + 1)]
        readings = readings[1:] or readings
        held = [value for value in self.values if any(value in plain for plain in readings)]

        def taken_out(string: str) -> str:
            return _taken_out(string, held) if held else string

        def named(name: Any, value: Any) -> Any:
            """The value of a field: ``***`` where the field's name says it is a secret and there is one."""
            if (isinstance(name, str) and _IS_SECRET_NAME.search(name) and value not in (None, "")
                    and not isinstance(value, (bool, dict, list, tuple)) and not _PLACEHOLDER.fullmatch(str(value))):
                return "***"
            return of(value)

        def of(value: Any) -> Any:
            if isinstance(value, dict):
                return {taken_out(name) if isinstance(name, str) else name: named(name, item) for name, item in value.items()}
            if isinstance(value, (list, tuple)):
                return [of(item) for item in value]
            if value is None or isinstance(value, bool):
                return value
            if isinstance(value, (int, float)):
                return "***" if str(value) in held else value
            return mask_sensitive_text(taken_out(str(value)))

        return compact_json(of(answer))
