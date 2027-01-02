"""A secret or a passphrase is asked for on the terminal, and no answer spells it (2.10.0.32).

``init`` printed ``export DBABRAIN_SECRET_KEY='<passphrase>'``: the shell's history kept it, and pasted as it stood the placeholder became
the passphrase of the node. ``secret-set`` took its value from a pipe alone, ``instance-add`` from a file somebody had to delete. A
passphrase typed wrong sealed the first secret and was found at the next shell. And an error had the value cut out of it, so
``te<value>t`` told a short one.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from dbabrain.common import cli, scaffold
from dbabrain.lib import errors, hidden_input, json_io, secret_text

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def terminal(monkeypatch):
    """A person at the terminal, who types these in turn; what they were asked is kept."""
    def at(*typed):
        asked, answers = [], list(typed)
        monkeypatch.setattr(hidden_input, "stdin_is_a_console", lambda: True)
        monkeypatch.setattr(hidden_input.getpass, "getpass", lambda prompt="": asked.append(prompt) or answers.pop(0))
        return asked
    return at


@pytest.fixture
def node(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr("dbabrain.lib.paths.DEFAULT_DATA_DIR", data)
    monkeypatch.setattr(cli, "DEFAULT_DATA_DIR", data)
    monkeypatch.setattr("dbabrain.lib.paths.TOOL_ROOT", tmp_path)
    monkeypatch.setattr("dbabrain.lib.paths.is_installed_package_root", lambda _root: False)
    monkeypatch.setenv("DBABRAIN_SECRET_KEY", "the passphrase")
    return data


def _answer(capsys):
    said = capsys.readouterr()
    return json.loads(said.out), said.out + said.err


def _held(data):
    return secret_text.load_secret_text(data, key="the passphrase")


def test_a_secret_named_on_a_terminal_is_asked_for_and_the_first_passphrase_once_more(node, terminal, capsys):
    asked = terminal("s3cret-token", "the passphrase")
    assert cli.main(["secret-set", "TELEGRAM_BOT_TOKEN"]) == 0
    answer, said = _answer(capsys)
    assert answer["data"]["written"] is True and "s3cret-token" not in said
    assert "TELEGRAM_BOT_TOKEN" in asked[0] and "first secret of this node" in asked[1]
    assert _held(node) == {"TELEGRAM_BOT_TOKEN": "s3cret-token"}

    asked = terminal("another")
    assert cli.main(["secret-set", "SECOND"]) == 0
    assert len(asked) == 1, "the store is there: its passphrase is proven by opening it"


def test_a_first_passphrase_typed_otherwise_stores_nothing(node, terminal, capsys):
    terminal("s3cret-token", "the pasphrase")
    assert cli.main(["secret-set", "TELEGRAM_BOT_TOKEN"]) != 0
    answer, said = _answer(capsys)
    assert "Nothing was stored" in answer["message"] and "pas" + "phrase\"" not in said and "s3cret" not in said
    assert not (node / secret_text.ENCRYPTED_SECRET_TEXT_FILENAME).exists()


def test_with_nobody_at_the_terminal_nothing_is_asked(node, monkeypatch, capsys):
    monkeypatch.setattr(hidden_input, "stdin_is_a_console", lambda: False)
    monkeypatch.setattr(hidden_input.getpass, "getpass", lambda *_a: pytest.fail("asked with nobody there"))
    assert cli.main(["secret-set", "TELEGRAM_BOT_TOKEN"]) != 0
    assert "on stdin" in _answer(capsys)[0]["message"]
    hidden_input.first_passphrase_again(node, "the passphrase")


@pytest.mark.parametrize("given", ['{"ref": "A", "value": "in the clear"}', "@secret.json"])
def test_a_value_on_the_command_line_or_in_a_file_is_refused_on_a_terminal_too(node, terminal, given, capsys):
    terminal()
    assert cli.main(["secret-set", given]) != 0
    assert not (node / secret_text.ENCRYPTED_SECRET_TEXT_FILENAME).exists()


def test_instance_add_asks_for_the_password_its_request_leaves_out(tmp_path, terminal, monkeypatch, capsys):
    assert scaffold.initialise(tmp_path)
    monkeypatch.setenv("DBABRAIN_SECRET_KEY", "the passphrase")
    monkeypatch.setattr(cli, "DEFAULT_DATA_DIR", tmp_path / "data")
    monkeypatch.setattr("dbabrain.lib.data_sources.DEFAULT_DATA_DIR", tmp_path / "data")
    # The request the guide shows, as it stands there: a reader copies it.
    guide = (ROOT / "dbabrain" / "common" / "agents_guide.md").read_text(encoding="utf-8")
    [request] = [json.loads(block) for block in re.findall(r"```json\n(\{.*?\})\n```", guide, re.S) if '"username": "monitor_user"' in block]
    assert "password" not in request
    asked = terminal("pw-of-monitor", "the passphrase")
    code = cli.main(["instance-add", json.dumps(request)])
    answer, said = _answer(capsys)
    assert code == 0, answer
    assert "monitor_user on ACME-SQL01" in asked[0] and "pw-of-monitor" not in said
    assert "pw-of-monitor" in _held(tmp_path / "data").values()


def test_the_first_databases_request_in_first_run_registers_as_it_stands(tmp_path):
    from dbabrain.common import instance_admin

    text = (ROOT / "docs" / "first_run.md").read_text(encoding="utf-8")
    [request] = [json.loads(block) for block in re.findall(r"```json\n(\{.*?\})\n```", text, re.S) if '"username": "monitor_user"' in block]
    (tmp_path / "db_instances.json").write_text('{"db_instances": []}', "utf-8")
    (tmp_path / "users.json").write_text('{"database_credentials": []}', "utf-8")
    assert instance_admin.add_instance({**request, "password": "typed"}, data_dir=tmp_path, key="k")["server_id"] == request["server_id"]


def test_a_password_that_is_being_made_is_typed_twice(terminal):
    terminal("one", "two")
    with pytest.raises(errors.Refused, match="not the same"):
        hidden_input.hidden("Password of alice", twice=True)
    terminal("one", "one")
    assert hidden_input.hidden("Password of alice", twice=True) == "one"


def test_a_short_value_is_not_cut_out_of_the_words_it_stands_in():
    reason = ValueError("the store does not open with this text")
    assert hidden_input.said_without("ex", reason) == "it failed (ValueError), and the reason is not shown because it has the characters of the value in it"
    assert hidden_input.said_without("nowhere in it", reason) == str(reason)
    assert hidden_input.said_without("a-long-enough-value", ValueError("refused: a-long-enough-value.")) == "refused: <value>."


@pytest.mark.parametrize("arrived", ["{server_id: ACME-1, format: txt}", "'{server_id:"])
def test_a_request_whose_quotes_the_shell_took_says_so(arrived):
    with pytest.raises(ValueError, match="the shell took them") as refused:
        json_io.parse_json_request(arrived)
    assert '"@request.json"' in str(refused.value)


@pytest.mark.parametrize("arrived", ['{"server_id": }', "nonsense", ""])
def test_another_mistake_is_not_blamed_on_the_shell(arrived):
    with pytest.raises(ValueError) as refused:
        json_io.parse_json_request(arrived)
    assert "shell" not in str(refused.value)


@pytest.mark.parametrize("call", [lambda: secret_text.encrypt_secret_text({"a": "b"}, ""), lambda: secret_text.decrypt_secret_text({}, "")])
def test_a_missing_passphrase_names_the_variable_and_no_flag(call):
    with pytest.raises(errors.NotConfigured) as refused:
        call()
    assert "DBABRAIN_SECRET_KEY" in str(refused.value) and "--key" not in str(refused.value)


def test_a_command_on_the_worker_takes_the_passphrase_of_this_shell(monkeypatch):
    from argparse import Namespace

    from dbabrain.control import cli as control_cli
    from dbabrain.lib.secret_broker import BROKER_KEY

    monkeypatch.setenv("DBABRAIN_SECRET_KEY", "of this shell")
    assert control_cli._own_passphrase(Namespace(key=None, key_base64=None)) == "of this shell"
    assert control_cli._own_passphrase(Namespace(key="stated", key_base64=None)) == "stated"
    monkeypatch.setenv("DBABRAIN_SECRET_KEY", BROKER_KEY)
    assert control_cli._own_passphrase(Namespace(key=None, key_base64=None)) == "", "a node's stand-in for its key is sent nowhere"


def test_a_console_accounts_password_is_asked_for_twice_or_the_command_ends(terminal, monkeypatch):
    from argparse import Namespace

    from dbabrain.webhost import cli as webhost_cli

    asked = terminal("one", "one")
    args = Namespace(username="alice", password=None, password_stdin=False)
    assert webhost_cli._read_password(args) == "one" and len(asked) == 2 and "alice" in asked[0]
    monkeypatch.setattr(hidden_input, "stdin_is_a_console", lambda: False)
    with pytest.raises(SystemExit, match="--password-stdin"):
        webhost_cli._read_password(args)


def _shipped_texts():
    for pattern in ("README.md", "docs/*.md", "examples/**/*.md", "dbabrain/**/*.md", "dbabrain/**/*.py"):
        for path in ROOT.glob(pattern):
            if "vendor" not in path.parts and "node_modules" not in path.parts:
                yield path, path.read_text(encoding="utf-8")


def test_no_shipped_line_has_a_passphrase_typed_into_the_shell_or_an_unquoted_file():
    found = []
    for path, text in _shipped_texts():
        for number, line in enumerate(text.splitlines(), 1):
            if re.search(r"DBABRAIN_SECRET_KEY\s*=\s*['\"]?(?:<|\.\.\.)", line):
                found.append(f"{path.relative_to(ROOT)}:{number} {line.strip()[:110]}")
            if re.search(r"(?:cli|dbabrain) [a-z -]*[a-z] +@[\w./<>-]+\.json", line) and "command_text" not in line and "Usage" not in line:
                found.append(f"{path.relative_to(ROOT)}:{number} {line.strip()[:110]}")
    assert not found, "\n".join(found)
