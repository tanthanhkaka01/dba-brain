"""An answer that leaves the node carries no key of it, and is still an answer.

The redactor took out the values of the secret store. The passphrase that opens that store is no value of it, and
``DBABRAIN_SECRET_KEY=...`` was no shape it knew - after ``SECRET`` comes ``_KEY``, not ``=`` - so one listing of an
environment on the node's own machine put into a conversation the key to every password the node holds.

And what it did take out it took too much of: redacted as one text, a line ``DB_PASSWORD=x`` of a command's output took
the lines after it and the closing quote with it. The answer was no JSON any more, and a call that had succeeded was sent
as an error.

A password also leaves in the shapes the servers themselves print: a program's log line of JSON, the ``ALTER ROLE`` another
session runs, the URL an application connects with. None of them is ``password=x``, and each went out whole. So did a value
the store does hold, once a program had written it as JSON writes it - ``&`` as ``\\u0026`` is no ``&``.
"""

import base64
import json
import time

import pytest

from dbabrain.lib.redaction import Redactor, encodings, mask_sensitive_text

PASSPHRASE = "made-up Pass&phrase #41"
STORED = "made-up-stored-value-7"


# --------------------------------------------------------------------------- #
# By its shape: what holds on a worker, where no child process knows the passphrase
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("line", [
    "DBABRAIN_SECRET_KEY={}",
    "DBABRAIN_KEY_BASE64={}",
    "export DBABRAIN_SECRET_KEY='{}'",
    '"DBABRAIN_SECRET_KEY": "{}"',
    "      DBABRAIN_SECRET_KEY: {}",
    "BACKUP_PASSPHRASE={}",
    "passphrase={}",
])
def test_a_key_named_by_its_variable_is_taken_out_and_the_name_stays(line):
    said = mask_sensitive_text(line.format("Zm9vYmFy0042xyz"))

    assert "Zm9vYmFy0042xyz" not in said
    assert "***" in said and ("KEY" in said or "assphrase" in said.lower())


def test_an_environment_listed_as_a_table_has_no_equals_sign_and_is_masked_too():
    """PowerShell's ``Get-ChildItem env:``."""
    listed = ("Name                           Value\n"
              "----                           -----\n"
              "COMPUTERNAME                   MADEUP-PC01\r\n"
              "DBABRAIN_SECRET_KEY            Zm9vYmFy0042xyz\r\n"
              "GH_TOKEN                       abc0123456789\n"
              "PROCESSOR_LEVEL                6")

    said = mask_sensitive_text(listed)

    assert "Zm9vYmFy0042xyz" not in said and "abc0123456789" not in said
    assert "MADEUP-PC01" in said and "PROCESSOR_LEVEL                6" in said
    assert said.count("\n") == listed.count("\n")


def test_a_private_keys_block_is_taken_out_whole_and_what_follows_it_is_not():
    begins = "-----BEGIN OPENSSH " + "PRIVATE KEY-----"
    ends = "-----END OPENSSH " + "PRIVATE KEY-----"

    said = mask_sensitive_text(f"$ cat id\n{begins}\nb3BlbnNzaC1r\nZXktdjEAAAA=\n{ends}\ndone")

    assert "b3BlbnNzaC1r" not in said and "ZXktdjEAAAA" not in said
    assert begins in said and said.endswith("\ndone")


def test_a_block_cut_before_its_end_is_taken_out_to_the_end():
    begins = "-----BEGIN RSA " + "PRIVATE KEY-----"

    assert "MIIEow" not in mask_sensitive_text(f"{begins}\nMIIEowIBAAKCAQEA")


@pytest.mark.parametrize("text", [
    "primary_key = 4711",
    "the passphrase: pass --key-file or set it on the node",
    "Set DBABRAIN_SECRET_KEY before the node starts.",
    "MSSQL_MADEUP_PASSWORD      unreadable",
    "index_key=ix_orders, foreign_key: fk_orders_customer",
    "-----BEGIN CERTIFICATE-----\nMIIBmadeup\n-----END CERTIFICATE-----",
])
def test_ordinary_output_stays_as_it_is(text):
    assert mask_sensitive_text(text) == text


def test_a_text_masked_twice_reads_as_masked_once():
    """The assistant's answers pass twice, and the second pass took what followed ``***`` for the value."""
    text = "DB_PASSWORD=abc\nNEXT=1\nDBABRAIN_SECRET_KEY=abc0\nsqlcmd -P abc -Q x --key abc IDENTIFIED BY abc END"

    once = mask_sensitive_text(text)

    assert mask_sensitive_text(once) == once
    assert "NEXT=1" in once and once.endswith("END")


# --------------------------------------------------------------------------- #
# By the shapes a server prints: JSON, a statement, a URL
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("printed, said", [
    ('{"user":"app","password":"made up, 1","port":5432}', '{"user":"app","password":"***","port":5432}'),
    ('{"db_password": "made\\"up", "n": 1}', '{"db_password": "***", "n": 1}'),
    ('{"access_token": "made-up\\\\", "n": 1}', '{"access_token": "***", "n": 1}'),
    ('{"pwd":40917733}', '{"pwd":"***"}'),
    ('{"key_passphrase":"made up"}', '{"key_passphrase":"***"}'),
    ("{'client_secret': 'it\\'s made up', 'n': 1}", "{'client_secret': '***', 'n': 1}"),
    ('"DefaultPassword"="made up"', '"DefaultPassword"="***"'),
    ('{"DBABRAIN_SECRET_KEY": "made up"}', '{"DBABRAIN_SECRET_KEY": "***"}'),
    # Cut before its end: to the end of its line and no further.
    ('{"n":1,"password":"made-up and cu', '{"n":1,"password":"***'),
    ('{"password":"made-up and cu\nthe next line "stays"', '{"password":"***\nthe next line "stays"'),
])
def test_a_password_in_a_line_of_json_is_taken_out_and_the_line_is_still_json(printed, said):
    assert mask_sensitive_text(printed) == said


@pytest.mark.parametrize("times", [1, 2, 3])
def test_a_password_in_json_inside_a_string_of_json_is_taken_out_at_every_depth(times):
    """A log collector writes a program's line of JSON as one string of its own."""
    line = json.dumps({"password": 'made"up\\1', "n": 1})
    for _ in range(times):
        line = json.dumps({"line": line, "after": "stays"})

    said = json.loads(mask_sensitive_text(line))

    for _ in range(times):
        assert said["after"] == "stays"
        said = json.loads(said["line"])
    assert said == {"password": "***", "n": 1}


@pytest.mark.parametrize("printed, said", [
    ("ALTER ROLE app WITH PASSWORD 'made up' VALID UNTIL '2027-01-01'",
     "ALTER ROLE app WITH PASSWORD '***' VALID UNTIL '2027-01-01'"),
    ("CREATE USER app ENCRYPTED PASSWORD E'it''s made up' LOGIN", "CREATE USER app ENCRYPTED PASSWORD E'***' LOGIN"),
    # pg_stat_activity cuts a statement where it likes.
    ("ALTER ROLE app PASSWORD 'made up and cu", "ALTER ROLE app PASSWORD '***'"),
    ("CREATE LOGIN app WITH PASSWORD = N'made up', CHECK_POLICY = ON", "CREATE LOGIN app WITH PASSWORD=***, CHECK_POLICY = ON"),
    ("PGPASSWORD='made'\\''up' psql -h db1", "PGPASSWORD=*** psql -h db1"),
])
def test_a_password_in_a_statement_is_taken_out_whole_and_the_statement_stays(printed, said):
    assert mask_sensitive_text(printed) == said


@pytest.mark.parametrize("printed, said", [
    ("postgresql://app:made-up@db1:5432/sales?sslmode=require", "postgresql://app:***@db1:5432/sales?sslmode=require"),
    ("redis://:made-up@cache1", "redis://:***@cache1"),
    ("amqp://app:made@up#1@mq1/v", "amqp://app:***@mq1/v"),
    ("https://app:made-up@repo.example/x.git,https://ci:other@repo.example/y.git",
     "https://app:***@repo.example/x.git,https://ci:***@repo.example/y.git"),
    (r'{"dsn":"mysql:\/\/app:made-up@db2\/crm"}', r'{"dsn":"mysql:\/\/app:***@db2\/crm"}'),
])
def test_a_password_in_a_url_is_taken_out_and_who_connects_where_stays(printed, said):
    assert mask_sensitive_text(printed) == said


@pytest.mark.parametrize("text", [
    '{"password_policy": "strict", "password_ref": "PG_LAB_MONITOR", "token_count": 41}',
    '{"password": null, "token": true, "secret": {}, "pwd": ""}',
    '"on_missing_secret": "fail"',
    '{"passphrase": "each line reads it from the environment"}',
    # What a guide writes for the reader to fill in: masked, the mask would be copied.
    '{"username": "monitor_user", "password": "<the password>"}',
    "ALTER USER app PASSWORD EXPIRE", "ALTER ROLE app PASSWORD NULL", "SET PASSWORD_LOCK_TIME 1",
    "| password | nvarchar(128) | NULL |", "SELECT name, password, token FROM app.users WHERE id = 1",
    "http://127.0.0.1:8080/dbabrain/login", "http://192.0.2.7:8080?mail=dba@example.com", "ssh://git@repo.example:22/x",
    "docker://nginx:1.25@sha256:0a1b2c", "jdbc:sqlserver://db1:1433;user=app",
])
def test_a_text_that_speaks_of_passwords_and_holds_none_stays_as_it_is(text):
    assert mask_sensitive_text(text) == text


@pytest.mark.parametrize("piece", [
    "0a", "-", "A_", "a.a_", "a$", '"password":"', '\\"password\\":\\"', "password '", "password=' ", "://a:", "://:@", "\\",
    '\\"', "\\u005c", "u005c", '"password":"\\\\', "x/'",
])
def test_a_long_answer_is_read_once_and_not_once_from_each_of_its_letters(piece):
    """A hex dump of 100,000 characters was minutes of a node's one loop: a pattern began at every letter of it and read
    to its end. Each piece here is what some pattern begins with; the bound is wide, for a slow machine."""
    answer = {"stdout": "\\" + piece * (100_000 // len(piece))}
    started = time.monotonic()

    json.loads(Redactor({"REF": STORED}, passphrase=PASSPHRASE).json_text(answer))

    assert time.monotonic() - started < 10


# --------------------------------------------------------------------------- #
# By its value: where the process holds the passphrase
# --------------------------------------------------------------------------- #
def test_the_passphrase_is_taken_out_wherever_it_stands_whatever_is_before_it():
    redact = Redactor({"REF": STORED}, passphrase=PASSPHRASE)

    said = redact(f"it is {PASSPHRASE} and the store holds {STORED}")

    assert PASSPHRASE not in said and STORED not in said
    assert said == "it is *** and the store holds ***"


@pytest.mark.parametrize("value", [PASSPHRASE, STORED])
def test_a_value_in_base64_or_hex_is_taken_out_too(value):
    redact = Redactor({"REF": STORED}, passphrase=PASSPHRASE)
    written = [base64.b64encode(value.encode()).decode(), base64.b64encode(value.encode("utf-16-le")).decode(),
               value.encode().hex(), value.encode().hex().upper()]

    for spelled in written:
        assert spelled.rstrip("=") not in redact(f"value {spelled} end")
        assert spelled.rstrip("=") not in redact.json_text({"cell": spelled})


#: A value of the characters JSON writers escape, each its own set of them.
AWKWARD = "Mậ\"t\\kh&ẩu/9+'\U0001f511"


def _as_dotnet(value):
    """``System.Text.Json``: everything but plain letters and digits by its number, a pair for what is above U+FFFF."""
    units = value.encode("utf-16-be")
    numbers = [int.from_bytes(units[at:at + 2], "big") for at in range(0, len(units), 2)]
    return "".join(chr(number) if chr(number).isascii() and chr(number).isalnum() else f"\\u{number:04X}" for number in numbers)


@pytest.mark.parametrize("spelled", [
    json.dumps(AWKWARD)[1:-1],                                                                 # every letter past ASCII
    json.dumps(AWKWARD, ensure_ascii=False)[1:-1],                                             # the quote and the backslash
    json.dumps(AWKWARD, ensure_ascii=False)[1:-1].replace("/", "\\/"),                         # SQL Server's FOR JSON
    json.dumps(AWKWARD, ensure_ascii=False)[1:-1].replace("&", "\\u0026").replace("'", "\\u0027"),  # PowerShell 5.1
    _as_dotnet(AWKWARD),
])
@pytest.mark.parametrize("times", [0, 1])
def test_a_stored_value_is_found_as_any_program_spells_it_inside_a_string(spelled, times):
    """The name beside it says nothing here (``note``): only the store knows what this is."""
    line = f'{{"note":"before {spelled} after","n":1}}'
    for _ in range(times):
        line = json.dumps({"line": line})
    redact = Redactor({"REF": AWKWARD})

    said = json.loads(redact.json_text({"log": line}))["log"]

    assert said == redact(line), "the answer over MCP and a text of the assistant's are cut alike"
    for _ in range(times):
        said = json.loads(said)["line"]
    assert json.loads(said) == {"note": "before *** after", "n": 1}


def test_a_path_that_only_looks_escaped_is_left_alone():
    path = "D:\\new\\table\\u0041.bak"

    assert json.loads(Redactor({"REF": STORED}).json_text({"path": path})) == {"path": path}


def test_a_short_value_is_not_looked_for_in_hex_where_ordinary_numbers_would_match():
    assert encodings("1234") == ()
    assert Redactor({"PIN": "1234"})("31323334 rows") == "31323334 rows"


def test_a_process_that_holds_no_passphrase_redacts_as_before():
    assert Redactor({"REF": STORED}, passphrase="")(f"a {STORED} b") == "a *** b"


# --------------------------------------------------------------------------- #
# The answer stays an answer
# --------------------------------------------------------------------------- #
def test_a_password_in_a_commands_output_leaves_the_answer_json_and_the_lines_after_it():
    answer = {"success": True, "data": {"stdout": "DB_PASSWORD=abc\nNEXT=1\n", "exit_code": 0}}

    said = json.loads(Redactor({}).json_text(answer))

    assert said == {"success": True, "data": {"stdout": "DB_PASSWORD=***\nNEXT=1\n", "exit_code": 0}}


def test_a_stored_value_goes_from_every_place_of_an_answer():
    quoted = 'made-up"quoted\\value'
    answer = {"rows": [[STORED, 1, None, True], [f"x{quoted}y", 2.5, "", False]], STORED: "a column named so",
              "number": 90210417}

    text = Redactor({"A": STORED, "B": quoted, "PIN": "90210417"}).json_text(answer)

    assert json.loads(text) == {"rows": [["***", 1, None, True], ["x***y", 2.5, "", False]], "***": "a column named so",
                                "number": "***"}


def test_a_field_of_the_answer_named_as_a_secret_loses_its_value_and_no_other_does():
    answer = {"config": {"bot_token": "made-up", "password": 4711, "password_ref": "PG_LAB", "token": None, "pwd": "",
                         "requires_secret_key": True}, "columns": ["password"], "example": {"password": "<the password>"}}

    said = json.loads(Redactor({}).json_text(answer))

    assert said == {"config": {**answer["config"], "bot_token": "***", "password": "***"}, "columns": ["password"],
                    "example": answer["example"]}


def test_an_answer_with_nothing_to_hide_is_the_same_answer():
    from dbabrain.lib.result_format import compact_json

    answer = {"success": True, "rows": [["Đơn hàng", 1, None], ["a\tb", 2.0, "C:\\x"]], "at": "2026-12-25T01:02:03Z"}

    assert Redactor({"REF": STORED}, passphrase=PASSPHRASE).json_text(answer) == compact_json(answer)
