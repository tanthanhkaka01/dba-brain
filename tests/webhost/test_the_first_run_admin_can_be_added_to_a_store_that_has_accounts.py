"""``bootstrap-admin`` makes the first account of a console, on the machine itself, with a password nobody has had.

Until 2.11 the first visit of the sign-in page made ``admin`` / ``admin``, and only on an empty ``web_users`` table: whoever came
first was the admin of the node, and a store that outlived its first node - its only account a person's who was not there - let nobody
in. The command makes it in both, prints its password once, and never resets an ``admin`` that has signed in: that password is
somebody's.
"""

from __future__ import annotations

from dbabrain.db.web_auth_store import BOOTSTRAP_USERNAME, WebAuthStore


def _store(tmp_path) -> WebAuthStore:
    store = WebAuthStore(tmp_path / "console.sqlite")
    store.create_user(username="operator", password="a-long-enough-password", level=100,
                      display_name="An operator", actor="test")
    return store


def test_bootstrap_admin_adds_it_and_it_must_change_its_password_first(tmp_path):
    store = _store(tmp_path)

    password = store.first_sign_in(actor="test")

    admin = store.get_user(BOOTSTRAP_USERNAME)
    assert int(admin["user_level"]) == 100
    assert store.bootstrap_pending() is True
    assert store.get_user("operator") is not None, "the existing account is left alone"
    assert len(password) >= 16 and store.authenticate(username=BOOTSTRAP_USERNAME, password=password, client_ip="127.0.0.1")[0] is not None


def test_a_password_lost_before_the_first_sign_in_is_given_anew(tmp_path):
    store = _store(tmp_path)
    lost, given = store.first_sign_in(actor="test"), store.first_sign_in(actor="test")

    assert lost != given
    assert store.authenticate(username=BOOTSTRAP_USERNAME, password=lost, client_ip="127.0.0.1")[0] is None
    assert store.authenticate(username=BOOTSTRAP_USERNAME, password=given, client_ip="127.0.0.1")[0] is not None


def test_an_existing_admin_is_never_reset(tmp_path):
    store = _store(tmp_path)
    store.create_user(username=BOOTSTRAP_USERNAME, password="someone-else-chose-this", level=100,
                      display_name="Administrator", actor="test")

    assert store.first_sign_in(actor="test") == ""
    assert store.bootstrap_pending() is False


def test_the_command_is_offered_by_the_webhost_cli():
    from dbabrain.webhost import cli

    args = cli.parse_args(["bootstrap-admin"])

    assert args.handler is cli._handle_bootstrap_admin
