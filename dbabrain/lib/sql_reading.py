"""One statement as the engine that runs it reads it: what is code, what is a string, a quoted name, a comment.

The read-only check took strings and comments out with one set of patterns for every engine, and each engine reads them
its own way. Where the two disagreed, a write stood in what the check took for a string: ``SELECT [a'b] FROM t DELETE
FROM u COMMIT SELECT '1'`` is three statements to SQL Server and one harmless SELECT to the pattern; PostgreSQL's
``E'\\''``, Oracle's ``q'[...]'`` and MySQL's `` `a'b` `` hid the same. A COMMIT hidden so also outlives the rollback
every run ends with. So the text is trimmed, must have SELECT at its head, and whatever may be DML or DDL is caught.

So the text is read here once, by the rules of the engine that will run it, and the checks (``lib.read_only_sql``) are
asked of what is left: strings empty, comments gone, quoted names as plain names. **What could be read two ways is
never guessed**: where a server's own setting decides whether a backslash escapes a quote (PostgreSQL, MySQL), the text
is read both ways and has to pass each; a quote or comment left open, a control character, a character outside quotes
that is no letter of any name, and a number run into a quote are refused.

:func:`one_select` is ``run-select``'s check, :func:`statement` the reading alone (``read-store``'s). Pure: text in, text
out. Still a check of text, not a boundary: a function the login may call can write, and nothing in the statement says
so - a login with read rights only is what holds that.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from dbabrain.lib.read_only_sql import WRITE_WORDS, ReadOnlyRefusal, read_only_sql, refuse_files_elsewhere

SQLSERVER, POSTGRESQL, ORACLE, MYSQL, SQLITE = "sqlserver", "postgresql", "oracle", "mysql", "sqlite"
ENGINES = (SQLSERVER, POSTGRESQL, ORACLE, MYSQL, SQLITE)

#: Which character closes a quoted name, by the one that opens it.
_NAME_QUOTES = {SQLSERVER: {'"': '"', "[": "]"}, POSTGRESQL: {'"': '"'}, ORACLE: {'"': '"'},
                MYSQL: {'"': '"', "`": "`"}, SQLITE: {'"': '"', "`": "`", "[": "]"}}
#: The engines whose block comments nest: ``/* /* */ DELETE ... */`` is all comment there, and a DELETE elsewhere.
_NESTING = (SQLSERVER, POSTGRESQL)
_DOLLAR_TAG = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$")
#: What an unquoted name may hold beside letters and digits. PostgreSQL's ``#`` is an operator: ``x#E'\\''`` holds an
#: E string, and with ``#`` taken for a letter it was a plain one that ends elsewhere.
_NAME_CHARS = {SQLSERVER: "_$#@", POSTGRESQL: "_$", ORACLE: "_$#", MYSQL: "_$", SQLITE: "_$"}
#: PostgreSQL goes on with a string on the next line - an ``E`` one still by its backslashes.
_CONTINUED = re.compile(r"(?:[ \t]|--[^\n]*)*\n(?:\s|--[^\n]*\n)*'")
#: Where a setting of the server says whether a backslash in a plain string escapes the quote after it: PostgreSQL's
#: ``standard_conforming_strings``, MySQL's ``NO_BACKSLASH_ESCAPES``. ``ESCAPE '\\'`` is ordinary, so it is no refusal.
_BACKSLASH_BY_SETTING = (POSTGRESQL, MYSQL)
_ORACLE_CLOSE = {"[": "]", "(": ")", "{": "}", "<": ">"}

#: SQL Server needs no ``;`` between two statements, so every word that opens one is a statement hidden after a SELECT.
#: Each is a reserved word there - a column of that name is written ``[print]``, which is a name here and no refusal.
SQLSERVER_STATEMENTS = ("ADD", "BREAK", "CONTINUE", "DUMP", "GOTO", "IF", "OPEN", "PRINT", "RAISERROR", "READTEXT",
                        "RETURN", "REVERT", "SAVE", "SETUSER", "UPDATETEXT", "WHILE", "WRITETEXT")
#: And those that open with a word that is not reserved: refused with the word after it, which makes it a statement.
_SQLSERVER_PAIRS = re.compile(
    r"(?<![\w$#@])(?:(?:DISABLE|ENABLE)\s+TRIGGER|SEND\s+ON\s+CONVERSATION|(?:END|MOVE|GET)\s+CONVERSATION|"
    r"RECEIVE\s+(?:TOP\b|\*))", re.IGNORECASE)
_SQLSERVER_WORDS = re.compile(r"(?<![\w$#@])(" + "|".join(SQLSERVER_STATEMENTS) + r")(?![\w$#])", re.IGNORECASE)
#: A number ends where a letter that is no part of it begins: ``SELECT 1DELETE FROM t`` is two statements to SQL Server,
#: and one word to a pattern that looks for DELETE standing alone.
_GLUED = re.compile(r"(?<![\w$#@])\$?(?:0x[0-9a-f]*|(?:\d[\d_]*\.?[\d_]*|\.\d[\d_]*)(?:e[+-]?\d*)?)("
                    + "|".join(WRITE_WORDS + SQLSERVER_STATEMENTS) + r")(?![\w$#])", re.IGNORECASE)
#: Taking a sequence's next number changes the sequence, and no rollback gives it back.
_SEQUENCE = re.compile(r"(?<![\w$#@])NEXT\s+VALUE\s+FOR(?![\w$#])|\.\s*\"?NEXTVAL\"?(?![\w$#])", re.IGNORECASE)
#: A WITH query, wherever it stands - a subquery takes one too. Not ``WITH (NOLOCK)``, ``WITH TIES``, ``WITH ROLLUP``.
_WITH_QUERY = re.compile(r'(?<![\w$#@])WITH\s+(?:RECURSIVE\s+)?(?:"[^"]*"|[\w$#]+)\s*(?:\([^()]*\)\s*)?AS(?![\w$#])',
                         re.IGNORECASE)
_HEAD = re.compile(r"SELECT(?![\w$#])", re.IGNORECASE)


@dataclass(frozen=True)
class Statement:
    """``text`` is what runs: trimmed, its lines ended by a line feed, the ``;`` at its end gone. ``codes`` is what the
    checks read, **each of them**: the same with each string empty, each comment a space, each quoted name in plain
    double quotes - once for each way this engine may read it (:data:`_BACKSLASH_BY_SETTING`), the usual one first."""

    text: str
    codes: tuple[str, ...]


def _word_before(text: str, pos: int, engine: str) -> str:
    """The name, or number, that runs up to ``pos`` - empty when none does."""
    start = pos
    while start > 0 and (text[start - 1].isalnum() or text[start - 1] in _NAME_CHARS[engine]):
        start -= 1
    return text[start:pos]


def _is_a_name(word: str) -> bool:
    return bool(word) and (word[0].isalpha() or word[0] == "_")


def _no_letter(char: str) -> bool:
    """A character past ASCII that stands outside quotes and is no plain letter or digit: PostgreSQL takes a euro sign or
    a no-break space for part of a name, SQL Server a no-break space for a blank, and a fullwidth quote becomes a real
    one when the text is folded for the checks."""
    return ord(char) > 127 and not (
        char.isalnum() and all(part.isalnum() for part in unicodedata.normalize("NFKC", char)))


class _StringLeftOpen(ReadOnlyRefusal):
    """A string or quoted name with no end, in one way of reading the text. ``code``: what stood before it."""

    code = ""


def _refused(what: str) -> ReadOnlyRefusal:
    return ReadOnlyRefusal(f"{what} - nothing was run.")


def _string_end(text: str, start: int, *, quote: str, escapes: bool) -> int:
    """Just past the string opened at ``start``. ``escapes``: a backslash takes the next character with it."""
    i, n = start + 1, len(text)
    while i < n:
        if escapes and text[i] == "\\":
            i += 2
            continue
        if text[i] == quote:
            if not text.startswith(quote, i + 1):
                return i + 1
            i += 1
        i += 1
    raise _StringLeftOpen("a string is not closed - nothing was run.")


def _comment_end(text: str, start: int, *, nests: bool) -> int:
    depth, i, n = 1, start + 2, len(text)
    while i < n:
        if text.startswith("*/", i):
            depth, i = depth - 1, i + 2
            if not depth:
                return i
        elif nests and text.startswith("/*", i):
            depth, i = depth + 1, i + 2
        else:
            i += 1
    raise _refused("a comment is not closed")


def _name(inside: str) -> str:
    """A quoted name for the checks: its letters kept, so ``[web_users]`` is still that table; anything else in it -
    a quote, a ``--`` - a plain ``_``, so it opens nothing."""
    return '"' + re.sub(r"[^\w$#@. ]", "_", inside) + '"'


def _apart(code: str) -> str:
    """``code`` with what is left of ``--`` and ``$$`` pulled apart. Neither is a comment or a quote here any more (MySQL's
    ``5--1``, a name ``a$$b``, SQL Server's empty money ``$``), and the shared check would take either for one and read
    past what follows."""
    for pair, apart in (("--", "- -"), ("$$", "$ $")):
        while pair in code:
            code = code.replace(pair, apart)
    return code


def _code(text: str, engine: str, *, escapes: bool = False) -> str:
    """``text`` as the checks read it. ``escapes``: this server's plain strings take a backslash as an escape."""
    out: list[str] = []
    try:
        _read(text, engine, escapes, out)
    except _StringLeftOpen as exc:
        exc.code = _apart("".join(out))
        raise
    return _apart("".join(out))


def _read(text: str, engine: str, escapes: bool, out: list[str]) -> None:
    names = _NAME_QUOTES[engine]
    i, n = 0, len(text)
    while i < n:
        char = text[i]
        # MySQL takes `--` for a comment only before a space: `5--1` is a subtraction there.
        if text.startswith("--", i) and (engine != MYSQL or i + 2 == n or text[i + 2] in " \t\n") or (
                char == "#" and engine == MYSQL):
            end = text.find("\n", i)
            i = n if end < 0 else end
            out.append(" ")
        elif text.startswith("/*", i):
            if engine == MYSQL and re.match(r"/\*\s*M?!", text[i:i + 40]):
                raise ReadOnlyRefusal("a /*! ... */ comment is executed by MySQL - write the statement without it.")
            i = _comment_end(text, i, nests=engine in _NESTING)
            out.append(" ")
        elif char == "'":
            before = _word_before(text, i, engine).lower()
            _refuse_run_into_a_quote(text, i, before, engine)
            if engine == ORACLE and before in ("q", "nq"):
                close = _ORACLE_CLOSE.get(text[i + 1:i + 2], text[i + 1:i + 2]) + "'"
                end = text.find(close, i + 2)
                if len(close) < 2 or end < 0:
                    raise _refused("a string is not closed")
                i = end + 2
            else:
                i = _string_end(text, i, quote="'", escapes=escapes or (engine == POSTGRESQL and before == "e"))
                if engine == POSTGRESQL and _CONTINUED.match(text, i):
                    raise _refused("a string goes on over a line end; write it as one string")
            out.append("''")
        elif char in names:
            close = names[char]
            _refuse_run_into_a_quote(text, i, "", engine)
            if engine == MYSQL and char == '"':
                end = _string_end(text, i, quote='"', escapes=escapes)
                if "\\" in text[i:end]:
                    raise _refused('a backslash stands inside "...", a string or a name by the server\'s settings; use \'...\'')
            else:
                end = i + 1
                while True:
                    end = text.find(close, end)
                    if end < 0:
                        raise _refused("a quoted name is not closed")
                    # SQLite's [name] has no way to hold a ']'; everywhere else a doubled one is one.
                    if text.startswith(close, end + 1) and not (engine == SQLITE and close == "]"):
                        end += 2
                        continue
                    end += 1
                    break
            out.append(_name(text[i + 1:end - 1]))
            i = end
        elif char == "$" and engine == POSTGRESQL and _DOLLAR_TAG.match(text, i):
            word = _word_before(text, i, engine)
            if _is_a_name(word):
                out.append(char)  # a letter of a name: a$b$c
                i += 1
                continue
            if word:
                raise _refused("a number runs into a $ quote; put a space between them")
            tag = _DOLLAR_TAG.match(text, i).group(0)
            end = text.find(tag, i + len(tag))
            if end < 0:
                raise _refused("a string is not closed")
            i = end + len(tag)
            out.append("''")
        elif _no_letter(char) or (char == "$" and engine == POSTGRESQL and i + 1 < n and ord(text[i + 1]) > 127):
            shown = text[i + 1] if char == "$" else char
            raise _refused(f"the character U+{ord(shown):04X} stands outside quotes, where engines read it differently; "
                           "write a plain space or quote the name")
        elif char == "\\":
            # No engine's SQL has one there, and the mysql client reads its own commands from it (\\! is a shell).
            raise _refused("a backslash stands outside a string")
        else:
            out.append(char)
            i += 1


def _refuse_run_into_a_quote(text: str, at: int, word: str, engine: str) -> None:
    """Refuse what the engines cut in different places: ``1E'...'`` (a number, then a string read by its backslashes, or
    one word and a plain string) and PostgreSQL's ``U&"..."``, whose escapes spell a name no check sees."""
    if word and not _is_a_name(word) and any(char.isalpha() for char in word):
        raise _refused("a number runs into a quote; put a space between them")
    if engine == POSTGRESQL and text[max(0, at - 2):at].lower() == "u&":
        raise _refused("a name or string spelled with Unicode escapes (U&) is not read - write it plainly")


def plain_lines(sql: str) -> str:
    """``sql`` with every line ended by a line feed. run-sql cuts a script into lines wherever Python does - at a U+2028
    too - and joins them so: a ``--`` comment holding one ended there, after the check had read past it."""
    return "\n".join(str(sql or "").splitlines())


def statement(sql: str, db_type: str) -> Statement:
    """``sql`` as ``db_type`` reads it, or :class:`ReadOnlyRefusal`: an engine not known, a text that could be read two
    ways, and a ``GO`` line - run-sql cuts the script there, inside a string too, and what follows runs by itself."""
    if db_type not in ENGINES:
        raise ReadOnlyRefusal(f"no way to read SQL of engine {db_type or 'not stated'!r} is known; the ones known: "
                              f"{', '.join(ENGINES)}.")
    text = plain_lines(sql).strip().rstrip(";").strip()
    if not text:
        raise ReadOnlyRefusal("the SQL is empty.")
    if any(unicodedata.category(char) == "Cc" and char not in "\n\t" for char in text):
        raise _refused("the text holds a control character")
    if any(line.strip().upper() == "GO" for line in text.split("\n")):
        raise ReadOnlyRefusal("one statement only - a GO line ends one and starts the next.")
    usual = db_type == MYSQL  # its strings take a backslash as an escape as shipped; PostgreSQL's do not since 9.1
    codes = [_code(text, db_type, escapes=usual)]
    if db_type in _BACKSLASH_BY_SETTING and "\\" in text:
        try:
            codes.append(_code(text, db_type, escapes=not usual))
        except _StringLeftOpen as exc:
            # A server set so refuses the whole text - but a client that cuts it into statements first has sent what
            # stood before the open quote, so that has to pass as well.
            codes.append(exc.code)
    return Statement(text=text, codes=tuple(unicodedata.normalize("NFKC", code).strip() for code in codes))


_COMMIT = re.compile(r"(?<![\w$#@])COMMIT(?![\w$#])", re.IGNORECASE)
#: PostgreSQL's other word for it, where a statement begins - the END of a CASE stands inside one, and that of a
#: function's body closes its BEGIN ATOMIC.
_PG_END = re.compile(r"(?:^|;)\s*END(?![\w$#])", re.IGNORECASE)
_PG_BODY = re.compile(r"(?<![\w$#])BEGIN\s+ATOMIC(?![\w$#]).*?;\s*END(?![\w$#])", re.IGNORECASE | re.DOTALL)
_GO_LINE = re.compile(r"^[ \t]*GO[ \t]*(?:\d+[ \t]*)?$", re.IGNORECASE | re.MULTILINE)


def commits(sql: str, db_type: str) -> bool:
    """Whether ``sql`` ends its transaction by a COMMIT of its own, so that no rollback after it undoes what it did.

    A text that says the word and cannot be read for sure counts as one that commits. A COMMIT inside a procedure it
    calls, or in a string it runs (``EXEC('COMMIT')``), is not in the text and is not seen."""
    for batch in _GO_LINE.split(plain_lines(sql)):
        if "commit" not in batch.lower() and not (db_type == POSTGRESQL and _PG_END.search(batch)):
            continue
        try:
            codes = statement(batch, db_type).codes
        except ReadOnlyRefusal:
            return True
        for code in codes:
            code = re.sub(r'"[^"]*"', '""', code)  # a name in quotes is a name
            if _COMMIT.search(code) or any(found[1].upper() == "COMMIT" for found in _GLUED.finditer(code)):
                return True
            if db_type == POSTGRESQL and _PG_END.search(_PG_BODY.sub(" ", code)):
                return True
    return False


def _refuse_all_but_a_select(code: str, db_type: str) -> None:
    if not _HEAD.match(code):
        first = (code.split(None, 1) or ["nothing"])[0].upper()[:40]
        raise ReadOnlyRefusal(f"the statement starts with SELECT; this starts with {first}. A WITH query is written as a "
                              "subquery in FROM, a DECLAREd value as the value itself.")
    if _WITH_QUERY.search(code):
        raise ReadOnlyRefusal("a WITH query is not allowed, inside a subquery either - write it as a subquery in FROM.")
    read_only_sql(code)
    words = re.sub(r'"[^"]*"', '""', code)  # a column named [print] is a name, not the statement
    glued = _GLUED.search(words)
    if glued:
        raise ReadOnlyRefusal(f"{glued.group(1).upper()} is not allowed - the tools only read.")
    if db_type == SQLSERVER:
        found = _SQLSERVER_WORDS.search(words) or _SQLSERVER_PAIRS.search(words)
        if found:
            raise ReadOnlyRefusal(f"{' '.join(found.group(0).upper().split())} is not allowed - it starts a statement of "
                                  "its own; the tools run one SELECT.")
    if _SEQUENCE.search(code):
        raise ReadOnlyRefusal("a sequence's next value is not allowed - taking it changes the sequence, and no rollback "
                              "gives it back.")


def one_select(sql: str, db_type: str) -> str:
    """The text to run when it is one SELECT and nothing else - else :class:`ReadOnlyRefusal` naming why.

    **SELECT is its first word** (*no DECLARE, no WITH, nothing of the kind - it must run as a select*): not ``WITH``,
    ``DECLARE``, ``VALUES`` or a bracket, which passed until 2.7, and no WITH query further in. A comment before it is
    not a word."""
    read = statement(sql, db_type)
    for code in read.codes:
        _refuse_all_but_a_select(code, db_type)
        refuse_files_elsewhere(code, read.text)     # the path stands in a string, which `code` has emptied
    return read.text


__all__ = ["ENGINES", "SQLSERVER_STATEMENTS", "Statement", "commits", "one_select", "plain_lines", "statement"]
