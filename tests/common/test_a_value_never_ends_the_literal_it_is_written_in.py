"""A name read from a server or a request, written into SQL or PowerShell, stays inside its quotes (2.7.0.78, ORD 572 R-10, R-13).

Five modules each doubled the quote and called it the whole escape. In MySQL, and in PostgreSQL where
``standard_conforming_strings`` is off, a backslash is an escape too: an event's definer called ``a\\`` took the closing
quote with it, and what the server had written next was read as SQL, with the node's login. ``lib.sql_text.sql_literal``
writes it once, per engine. ``pack`` had the same slip one layer down: a file's name between double quotes, where
PowerShell runs a ``$(...)``.

Each value here is read back the way the engine reads it, under each setting that changes the reading - so what is held is
that the literal ends where it was meant to, not how it happens to be spelled.
"""

from __future__ import annotations

import re

import pytest

from dbabrain.common import db_inspect, filechecksum, filetransfer, job_control, password_rotation
from dbabrain.common import instance_principals as principals
from dbabrain.common import schema_copy_engines as engines
from dbabrain.common.hostcmd import parse_host
from dbabrain.lib.powershell import quote_powershell
from dbabrain.lib.sql_text import SqlParameterError, sql_literal

NASTY = ["a\\'", "a\\", "\\", "a\\\\'", "it's", "x' OR 1=1 -- ", "a\\' OR 1=1 -- ", "'", "''", "C:\\new\\table", "plain", "", "é\\'"]
#: How each engine reads a string: (its name here, the engine, whether a backslash escapes in '...').
READERS = [("sqlserver", "sqlserver", False), ("oracle", "oracle", False), ("mysql", "mysql", True),
           ("mysql NO_BACKSLASH_ESCAPES", "mysql", False), ("postgresql", "postgresql", False),
           ("postgresql standard_conforming_strings off", "postgresql", True)]


def read(sql: str, *, escapes: bool) -> tuple[str, str]:
    """``(value, rest)`` of the first string of ``sql``, as an engine reads it - a missing end is an error."""
    start = re.search(r"([Ee]?)'", sql)
    escapes = escapes or bool(start.group(1))
    at, value = start.end(), []
    while True:
        assert at < len(sql), f"the literal never ends: {sql!r}"
        if escapes and sql[at] == "\\":
            value.append(sql[at + 1])
            at += 2
        elif sql[at] != "'":
            value.append(sql[at])
            at += 1
        elif sql[at + 1:at + 2] == "'":
            value.append("'")
            at += 2
        else:
            return "".join(value), sql[at + 1:]


@pytest.mark.parametrize("engine, escapes", [item[1:] for item in READERS], ids=[item[0] for item in READERS])
@pytest.mark.parametrize("value", NASTY)
def test_a_literal_ends_where_it_was_meant_to(engine, escapes, value):
    said, rest = read(f"SELECT {sql_literal(value, engine)}|rest", escapes=escapes)

    assert rest == "|rest"
    if not (engine == "mysql" and not escapes):
        assert said == value, "and says the value itself"


@pytest.mark.parametrize("value", ["plain", "it's", "a b"])
def test_a_value_without_a_backslash_is_written_as_before(value):
    for engine in ("sqlserver", "oracle", "mysql", "postgresql"):
        assert sql_literal(value, engine) == "'" + value.replace("'", "''") + "'"


@pytest.mark.parametrize("engine", ["", "sqlite", "PostgreSQL", None])
def test_an_engine_whose_strings_are_not_known_is_refused(engine):
    with pytest.raises(SqlParameterError, match="is not known"):
        sql_literal("a", engine)


def test_a_nul_is_refused():
    with pytest.raises(SqlParameterError, match="NUL"):
        sql_literal("a\x00b", "postgresql")


# --------------------------------------------------------------------------- #
# Each place that writes one
# --------------------------------------------------------------------------- #
def test_an_events_definer_stays_a_name():
    statement = job_control._disable_statement("mysql", "s.e", "event", owner="a\\'@10.0.0.1\\")

    user, rest = read(statement, escapes=True)
    host, end = read(rest, escapes=True)
    assert (user, host, end) == ("a\\'", "10.0.0.1\\", " EVENT `s`.`e` DISABLE") and rest.startswith("@'")


def test_an_accounts_user_and_host_stay_names():
    user, rest = read(principals._mysql_account("a\\'", "%\\"), escapes=True)
    assert (user, read(rest, escapes=True)) == ("a\\'", ("%\\", ""))


def test_a_roles_settings_travel_to_a_server_that_reads_backslashes(monkeypatch):
    monkeypatch.setattr(principals, "_rows", lambda *_a: [{"rolname": "r", "datname": None, "setconfig": ["log_line_prefix=%m \\'"]}])
    [(_who, sql)] = principals._pg_role_settings(None, [])
    for escapes in (True, False):
        assert read(sql, escapes=escapes) == ("%m \\'", "")


@pytest.mark.parametrize("engine, escapes", [(engines.MySQL(), True), (engines.PostgreSQL(), True), (engines.PostgreSQL(), False),
                                             (engines.Oracle(), False)])
def test_a_copied_schemas_name_stays_a_name(monkeypatch, engine, escapes):
    asked = []
    monkeypatch.setattr(engines, "_rows", lambda _cursor, sql, _type: asked.append(sql) or [])

    engine.schema_exists(None, "a\\'")
    assert read(asked[0], escapes=escapes) == ("a\\'", "")


@pytest.mark.parametrize("engine, escapes", [("mysql", True), ("postgresql", True), ("postgresql", False), ("sqlserver", False)])
def test_a_search_of_the_error_log_stays_a_search(engine, escapes):
    literal = db_inspect._search_literal("disk \\'", engine)

    assert read(literal, escapes=escapes) == ("disk \\'", "")
    assert literal.startswith("N'") == (engine == "sqlserver") and db_inspect._search_literal("", engine) == "NULL"


@pytest.mark.parametrize("engine", ["mysql", "postgresql"])
def test_a_new_password_that_holds_a_backslash_is_set_as_it_is(engine):
    statement = password_rotation.build_change_statement(engine, "app", "p\\'w\\", "old")
    assert read(statement.split(" PASSWORD " if engine == "postgresql" else " IDENTIFIED BY ")[1], escapes=True) == ("p\\'w\\", "")


# --------------------------------------------------------------------------- #
# pack on a Windows host (R-13)
# --------------------------------------------------------------------------- #
WINDOWS = parse_host({"runtime": "windows", "host": "vm", "username": "u"})
NAMES = ["$(calc).bak", "a'; calc; '.bak", "b\u2019; calc; \u2019.bak", "c`$x.bak", "one two.bak"]


def powershell_words(command: str) -> tuple[list[str], str]:
    """The single-quoted strings of ``command`` as PowerShell reads them, and what is left outside them."""
    quotes = "'\u2018\u2019\u201a\u201b"
    words, outside, at = [], [], 0
    while at < len(command):
        if command[at] not in quotes:
            outside.append(command[at])
            at += 1
            continue
        at, word = at + 1, []
        while command[at] not in quotes or command[at + 1:at + 2] and command[at + 1] in quotes:
            word.append(command[at])
            at += 2 if command[at] in quotes else 1
        words.append("".join(word))
        at += 1
    return words, "".join(outside)


@pytest.mark.parametrize("fmt", ["tar", "zip"])
def test_a_file_packed_on_windows_is_a_name_whatever_it_is_called(fmt):
    files = [f"D:\\bak\\{name}" for name in NAMES]
    words, outside = powershell_words(filetransfer._pack_command(WINDOWS, archive="D:\\$(calc)\\a'b.zip", folder="", files=files, fmt=fmt))

    assert "D:\\$(calc)\\a'b.zip" in words and "calc" not in outside and "$" not in outside
    assert [word for word in words if word.endswith(".bak")] == (NAMES if fmt == "tar" else files)


@pytest.mark.parametrize("quote", ["'", "\u2018", "\u2019", "\u201a", "\u201b"])
def test_a_file_hashed_on_windows_is_a_name_whatever_it_is_called(quote):
    """The hash step doubled the plain quote alone (2.7.0.81), and PowerShell ends a string at four more: whoever could make
    a file in a folder that is hashed - the offload hashes what it lists - had its name run with dbabrain's login."""
    name = f"C:\\bk\\a{quote};calc;{quote}.bak"
    script = filechecksum.windows_script([name])
    assert quote_powershell(name) in script and f"a{quote};calc" not in script

    asked = []

    def run(_host, text, **_kw):
        asked.append(text)
        return {"stdout": "NOFOLDER", "stderr": "", "exit_code": 0}

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(filechecksum, "run", run)
        assert filechecksum._list_folder(WINDOWS, name, timeout=5) is None
    assert quote_powershell(name) in asked[0], "a folder is a name too"


@pytest.mark.parametrize("fmt", ["tar", "zip"])
def test_a_folder_packed_on_windows_is_a_name_too(fmt):
    words, outside = powershell_words(filetransfer._pack_command(WINDOWS, archive="D:\\a.zip", folder="D:\\it's $(calc)", files=[], fmt=fmt))

    assert ("D:\\it's $(calc)" + ("\\*" if fmt == "zip" else "")) in words and "calc" not in outside


def test_the_size_of_the_archive_is_asked_by_its_name():
    path = "D:\\a'b.zip"
    assert filetransfer._size_command(WINDOWS, path) == f"(Get-Item {quote_powershell(path)}).Length"
