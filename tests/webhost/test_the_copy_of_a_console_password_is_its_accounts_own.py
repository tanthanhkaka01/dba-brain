"""The readable copy of a console password is the password of the account it is read back for.

``user-password-show`` answers a password so that a person need not reset it. It looked under a name made from the username, and
the copy was written before the account took the password. So it answered the wrong one, and nothing said so:

* a ``user-add`` refused because the account exists had put its password over that account's copy;
* a name given to somebody else, or a password changed without a copy, still answered the one before - another person's;
* ``a.b`` and ``a_b`` had one place for both.

Signing in was never touched by it: that asks the hash alone.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from dbabrain.db.web_auth_store import WebAuthError, WebAuthStore
from dbabrain.lib import paths, secret_text, web_auth
from dbabrain.webhost import cli

FIRST, SECOND = "the-first-password", "the-second-password"


@pytest.fixture
def console(tmp_path, monkeypatch, capfd):
    """The commands on a store, a secret store and a tool root of the test's own."""
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(paths, "DEFAULT_DATA_DIR", data)
    monkeypatch.setattr(paths, "TOOL_ROOT", tmp_path)
    monkeypatch.setenv("DBABRAIN_SECRET_KEY", "a passphrase of the test's own")
    monkeypatch.setattr(web_auth, "PBKDF2_ITERATIONS", 1000)
    secret_text.set_secret_text(data, "EXISTING_REF", "keep-me")
    auth = WebAuthStore(tmp_path / "dbabrain.sqlite")
    monkeypatch.setattr(cli, "_stores", lambda args: (None, auth, None, None))

    def run(handler, username: str, password: str = "", *, remember: bool = True) -> tuple[int, str]:
        args = SimpleNamespace(username=username, password=password, level=10, display_name="", email="", note="",
                               remember=remember, keep_sessions=False)
        capfd.readouterr()
        code = handler(args, None, None)
        said = capfd.readouterr()
        return code, (said.out + said.err).replace("\r\n", "\n")

    return SimpleNamespace(
        auth=auth, data=data,
        add=lambda *a, **k: run(cli._handle_user_add, *a, **k),
        change=lambda *a, **k: run(cli._handle_user_password, *a, **k),
        disable=lambda name: run(cli._handle_user_disable, name),
        show=lambda name: run(cli._handle_user_password_show, name),
        stored=lambda: secret_text.load_secret_text(data))


def test_a_password_that_was_set_is_read_back(console):
    console.add("thanh", FIRST)
    assert console.show("thanh") == (0, FIRST + "\n")
    console.change("thanh", SECOND)
    assert console.show("thanh") == (0, SECOND + "\n")


@pytest.mark.parametrize("handler, username, password", [
    ("add", "thanh", SECOND), ("add", "new", "short"), ("change", "thanh", "short"), ("change", "nobody", SECOND)])
def test_a_password_no_account_took_is_stored_nowhere(console, handler, username, password):
    console.add("thanh", FIRST)
    before = console.stored()
    with pytest.raises((WebAuthError, web_auth.WebAuthError)):
        getattr(console, handler)(username, password)
    assert console.stored() == before and console.show("thanh") == (0, FIRST + "\n")


def test_a_name_given_to_somebody_else_does_not_answer_the_password_of_the_one_before(console):
    console.add("thanh", FIRST)
    console.disable("thanh")
    console.add("thanh", SECOND, remember=False)
    code, said = console.show("thanh")
    assert code == 1 and FIRST not in said and "--no-remember" in said


def test_a_password_changed_without_a_copy_is_not_answered_with_the_one_before(console):
    console.add("thanh", FIRST)
    console.change("thanh", SECOND, remember=False)
    code, said = console.show("thanh")
    assert code == 1 and FIRST not in said and "no copy of this password was kept" in said


def test_two_names_that_read_alike_have_a_copy_each(console):
    console.add("a.b", FIRST)
    console.add("a_b", SECOND)
    assert (console.show("a.b"), console.show("a_b")) == ((0, FIRST + "\n"), (0, SECOND + "\n"))


def test_a_copy_another_account_wrote_over_is_answered_only_for_the_one_it_opens(console):
    """What an earlier version left: one ref on two rows, and under it the password of whichever was set last."""
    for name, password in (("a.b", FIRST), ("a_b", SECOND)):
        console.add(name, password, remember=False)
        console.auth.set_password_ref(username=name, password_ref="WEB_CONSOLE_A_B")
    secret_text.set_secret_text(console.data, "WEB_CONSOLE_A_B", SECOND)

    code, said = console.show("a.b")
    assert code == 1 and SECOND not in said and "is not the one of 'a.b' now" in said
    assert console.show("a_b") == (0, SECOND + "\n")

    console.change("a.b", FIRST)
    assert (console.show("a.b"), console.show("a_b")) == ((0, FIRST + "\n"), (0, SECOND + "\n"))


def test_a_copy_that_cannot_be_written_leaves_the_account_with_no_ref_and_says_so(console, monkeypatch):
    console.add("thanh", FIRST)
    monkeypatch.setattr("dbabrain.db.web_auth_store.remember_password",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("No space left on device")))
    code, said = console.change("thanh", SECOND)
    assert code == 0 and "could not be stored" in said and "No space left" in said
    assert console.auth.authenticate(username="thanh", password=SECOND)[0] is not None
    assert console.auth.get_user("thanh")["password_ref"] == "" and console.show("thanh")[0] == 1


def test_the_other_secrets_are_as_they_were(console):
    console.add("thanh", FIRST)
    assert console.stored() == {"EXISTING_REF": "keep-me", "WEB_CONSOLE_THANH": FIRST}
    assert json.loads((console.data / "encrypted_secret_text.json").read_text(encoding="utf-8"))
