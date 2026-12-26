"""The admin's commands for the node's MCP users - registered first, the whole set held, said, or nothing written.

The operator, 2026-12-17: users and roles live in the store, *written only by admin CLI commands on the node, each
validating the whole set as it would be after the change before one atomic write, and each said on Telegram*; *a node
must register with dbabrain.dev before anyone's MCP account is added to it* - *first the admin registers the node,
registering the admin email with it; only after that can other emails register to that node*. What would go wrong
without each rule: a half-valid set that runs some users on rules nobody wrote; an email made admin by whoever can run
a command; a user added to a node dbabrain.dev does not know, whose invite can never be redeemed; a change nobody was
told of. Every refusal here is checked to have written nothing (``users_version`` does not move).

2.3 (the operator, 2026-12-17: no exceptions, no fallback): a change and its Telegram message are one store
transaction - no chat for the message refuses the change, naming the setting; the registration an admin command is
held to is the whole one (revoked, superseded, not confirmed by dbabrain.dev within N refuses), not its own term.
dbabrain.dev's address is the node's server record (``dbbu1``): an invite names it, never a default, and a node without
one is told to relink.

N, the contact window, is dbabrain.dev's, signed into the certificate (plan 0b item 16, the operator 2026-12-17: *only
usable, never changed or set*): no admin command states it any more - ``contact-set`` is gone, since an admin who can
set N can set it so large that the contact check means nothing.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json

import pytest

from dbabrain.db import mcp_requests as R
from dbabrain.db import node_certificate
from dbabrain.lib import secret_text
from dbabrain.lib.mcp_users import check_admins
from dbabrain.lib.node_registration import RegistrationInvalid
from dbabrain.mcp import relay as relay_module
from dbabrain.mcp import users as U
from dbabrain.mcp import users_cli as C
from tests.mcp.test_a_relayed_call_runs_as_its_user import OWNER, Node, grant, node_settings

#: The real reading of a level's chat - the shared fixture puts a made-up chat in its place.
REAL_CHAT = U._operator_chat

NODE_ID = "node-of-the-test"
SERVER = "https://connector.example"


class Relay:
    """dbabrain.dev as the relay module answers it: the linked account, the registration (offline and whole),
    ``register_node``, the signed status kept, the server record's address."""

    def __init__(self, node: Node) -> None:
        self.node = node
        self.linked = OWNER
        self.registration: dict | None = None
        #: Why the whole registration does not hold ('' while it does) - revoked, superseded, no contact within N.
        self.holds = ""
        self.registered: list[str] = []
        self.refuse = ""
        self.status_refused = ""
        self.statuses = 0
        self.certificates: list[str] = []

    def register_node(self, node, admin_account):
        if self.refuse:
            raise RuntimeError(self.refuse)
        self.registered.append(admin_account)
        # The payload as dbabrain.dev signs it (connector/worker/src/node-link.ts, `seen`): the admin is
        # `admin_account` - a stub naming it `account` hid that every writing command read the wrong field.
        self.registration = {"admin_account": admin_account, "cert_id": "cert-1", "issued_at": 1765929600,
                             "node": "0" * 64, "node_id": NODE_ID, "registered_at": 1765929600,
                             "tunnel_key_max_seconds": 1209600, "tunnel_key_seconds": 1209600,
                             "valid_until": 1765929600 + 1209600, "contact_seconds": 21600,
                             "build": {"digest": "e" * 64, "version": "2.90.02"},
                             "data_key": {"dkid": "177de92f6ce16a9a", "recipient": "age1...", "wrapped": "..."}}
        return {**self.registration, "certificate": f"dbbr1.cert-{len(self.registered)}.sig",
                "server_record": "dbbu1.record.sig"}

    def registration_of(self, node):
        if not self.registration:
            raise RegistrationInvalid("no registration certificate")
        if self.holds:
            raise RegistrationInvalid(self.holds)
        return self.registration

    def keep_status(self, node):
        if self.status_refused:
            raise RuntimeError(self.status_refused)
        self.statuses += 1
        return {"state": "active", "checked_at": 1765929600, "build": {
            "stated": {"digest": "e" * 64, "version": "2.90.02"}, "recorded": True, "why": "", "new_row": True,
            "answer": {"digest": "e" * 64, "version": "2.90.02", "state": "stated",
                       "why": "recorded as stated - dbabrain.dev's operator compares it with the published release of its "
                              "version, and a later status ask says the verdict"}}}


@pytest.fixture
def node(tmp_path, monkeypatch) -> Node:
    # The node's row of the store is sealed with the store's passphrase (2.3): the test's own.
    monkeypatch.setenv(secret_text.SECRET_KEY_ENV_VAR, "the test store's passphrase")
    return Node(tmp_path, monkeypatch)


@pytest.fixture
def relay(monkeypatch, node) -> Relay:
    made = Relay(node)
    monkeypatch.setattr(C, "_linked_account", lambda node: made.linked)
    monkeypatch.setattr(C, "_registration_of", made.registration_of)
    monkeypatch.setattr(C, "_certificate_of", lambda node: made.registration)
    monkeypatch.setattr(C, "_register_node", made.register_node)
    monkeypatch.setattr(C, "_keep_status", made.keep_status)
    monkeypatch.setattr(C, "_server_of", lambda node: SERVER)
    monkeypatch.setattr(relay_module, "store_registration",
                        lambda node, text, record: made.certificates.append((text, record)))
    return made


def run(node: Node, *argv: str) -> tuple[int, dict]:
    parser = argparse.ArgumentParser(prog="dbabrain mcp")
    C.add_arguments(parser.add_subparsers(dest="command", required=True))
    out = io.StringIO()
    code = C.run(parser.parse_args(list(argv)), node.node, out=out)
    return code, json.loads(out.getvalue())


ADMIN = {"user_id": "boss", "account": OWNER, "allowed_apps": ["claude.ai"], "tunnel_key_seconds": None,
         "note": "the operator"}
ANA = {"user_id": "ana", "level": 50, "roles": [], "grants": [grant(["run-select"], server_id=["SQL-A"])],
       "allowed_apps": ["claude.ai"], "tunnel_key_seconds": 259200, "active": True, "note": "a reader of SQL-A"}


def registered(node: Node, relay: Relay) -> None:
    code, answer = run(node, "register", json.dumps(ADMIN))
    assert code == 0, answer


def nothing_written(node: Node, before: int) -> None:
    assert R.users_version(node.store) == before, "a refused command writes nothing"


# --------------------------------------------------------------------------- #
# register - the admin first
# --------------------------------------------------------------------------- #
def test_register_writes_the_admin_only_after_dbabrain_dev_registered_the_node(node, relay):
    code, answer = run(node, "register", json.dumps(ADMIN))

    assert code == 0 and answer["node_id"] == NODE_ID and relay.registered == [OWNER]
    assert answer["tunnel_key_seconds"] == {"stated": 1209600, "effective": 1209600}
    stored = R.users_and_roles(node.store)["users"]
    assert [(item["user_id"], item["account"], item["level"], item["added_by"]) for item in stored] == [
        ("boss", OWNER, 100, "boss")]
    assert any("registered with dbabrain.dev" in text and "boss" in text for text in node.telegram())


def test_register_says_the_data_key_it_was_handed_and_what_dbabrain_dev_recorded_of_its_build(node, relay):
    """2.4.0.1: the admin sees, at the command, the dkid the certificate handed the node and dbabrain.dev's word on the
    build that registered - recorded only, so a changed build registers like any other."""
    code, answer = run(node, "register", json.dumps(ADMIN))
    again_code, again = run(node, "register", json.dumps(ADMIN))

    for said in (answer, again):
        assert said["data_key"] == "177de92f6ce16a9a"
        assert said["build"]["stated"]["digest"] == "e" * 64 and said["build"]["answer"]["state"] == "stated"
    assert code == again_code == 0


def test_register_again_with_the_same_admin_rotates_the_certificate_and_changes_no_user(node, relay):
    # Running `register` again is how the admin rotates the node's 14-day certificate (the operator, 2026-12-17):
    # dbabrain.dev is asked each time, and the users are left exactly as they were.
    registered(node, relay)
    before = R.users_version(node.store)

    code, answer = run(node, "register", json.dumps(ADMIN))

    assert code == 0 and answer["unchanged"] is True and answer["rotated"] is True
    assert relay.registered == [OWNER, OWNER], "the second run asked dbabrain.dev for a new certificate"
    nothing_written(node, before)


@pytest.mark.parametrize("change, reason", [
    (lambda relay, request: request.update(account="someone@example.org"), "not_linked_account"),
    (lambda relay, request: setattr(relay, "linked", ""), "not_linked"),
    (lambda relay, request: setattr(relay, "refuse", "dbabrain.dev is down"), "registration_refused"),
    (lambda relay, request: request.pop("note"), "invalid"),
    (lambda relay, request: request.update(level=100), "invalid"),
], ids=["another account", "a node not linked", "dbabrain.dev refuses", "a field missing", "a field not taken"])
def test_register_refused_writes_nothing(node, relay, change, reason):
    request = dict(ADMIN)
    change(relay, request)

    code, answer = run(node, "register", json.dumps(request))

    assert (code, answer["refused"], answer["written"]) == (1, reason, False)
    nothing_written(node, 0)


def test_register_keeps_dbabrain_devs_signed_status_before_any_user_is_written(node, relay):
    relay.status_refused = "dbabrain.dev answered 503"

    code, answer = run(node, "register", json.dumps(ADMIN))

    assert (code, answer["refused"], answer["written"]) == (1, "status_not_kept", False)
    assert "503" in answer["error"] and relay.certificates, "registered and the certificate kept - no user on it"
    nothing_written(node, 0)


def test_register_refuses_an_answer_with_no_certificate(node, relay, monkeypatch):
    monkeypatch.setattr(C, "_register_node", lambda node, admin: {"node_id": NODE_ID, "admin_account": OWNER})

    code, answer = run(node, "register", json.dumps(ADMIN))

    assert (code, answer["refused"]) == (1, "registration_refused") and "no certificate" in answer["error"]
    nothing_written(node, 0)


def test_register_refuses_an_answer_with_no_server_record(node, relay, monkeypatch):
    """2.3: a registration is kept whole - its certificate and the server record it came with - or not at all."""
    monkeypatch.setattr(C, "_register_node", lambda node, admin: {"node_id": NODE_ID, "admin_account": OWNER,
                                                                  "certificate": "dbbr1.cert.sig"})

    code, answer = run(node, "register", json.dumps(ADMIN))

    assert (code, answer["refused"]) == (1, "registration_refused") and "no server record" in answer["error"]
    assert relay.certificates == []
    nothing_written(node, 0)


def test_a_node_registered_for_another_account_is_refused(node, relay):
    relay.registration = {"node_id": NODE_ID, "admin_account": "other@example.org"}
    code, answer = run(node, "register", json.dumps(ADMIN))
    assert (code, answer["refused"]) == (1, "registered_for_another")
    nothing_written(node, 0)


# --------------------------------------------------------------------------- #
# Every other writing command needs the registration and its admin
# --------------------------------------------------------------------------- #
def test_no_user_is_added_to_an_unregistered_node(node, relay):
    code, answer = run(node, "user-set", json.dumps(ANA))
    assert (code, answer["refused"]) == (1, "not_registered")

    relay.registration = {"node_id": NODE_ID, "admin_account": OWNER}  # registered, but its admin is in no store row
    code, answer = run(node, "user-set", json.dumps(ANA))
    assert (code, answer["refused"]) == (1, "no_admin")
    nothing_written(node, 0)


def test_a_registration_that_does_not_hold_whole_refuses_every_change(node, relay):
    # Until 2.3 only the certificate's own term was read here: a certificate dbabrain.dev revoked still added users.
    registered(node, relay)
    before = R.users_version(node.store)
    for why in ("the registration certificate was revoked (dbabrain.dev, 2026-12-17T08:00:00Z)",
                "the registration certificate was last confirmed by dbabrain.dev at 2026-12-17T07:00:00Z, 3700 s ago"):
        relay.holds = why

        code, answer = run(node, "user-set", json.dumps(ANA))

        assert (code, answer["refused"]) == (1, "not_registered") and why in answer["error"]
    nothing_written(node, before)


def test_no_chat_for_the_message_refuses_the_change_naming_the_setting(node, relay, monkeypatch):
    registered(node, relay)
    before, told = R.users_version(node.store), len(node.telegram())
    monkeypatch.setattr(U, "_operator_chat", lambda level: ("", f"no Telegram chat is set for the {level} level"))

    code, answer = run(node, "user-set", json.dumps(ANA))

    assert (code, answer["refused"], answer["written"]) == (1, "no_notice_route", False)
    assert U.notice_setting("critical") in answer["error"]
    nothing_written(node, before)
    assert len(node.telegram()) == told


def _chats(monkeypatch, chats: dict[str, str]) -> None:
    """Telegram on, with these levels' chats - and the node reading them as it does in production."""
    from dbabrain.lib import telegram_route

    monkeypatch.setattr(U, "_operator_chat", REAL_CHAT)
    monkeypatch.setattr(telegram_route, "telegram_route", lambda level: {
        "enabled": True, "alert": level in chats, "chat_id": chats.get(level, "")})


def _said_in(node: Node) -> list[str]:
    with node.store.connect() as conn:
        return [str(row["tlgchat_id"]) for row in conn.execute("SELECT tlgchat_id FROM telegram_send_messages ORDER BY 1")]


def test_a_change_is_said_in_the_chat_of_the_level_the_node_states(node, relay, monkeypatch):
    # 2.7.0.84: the level was "critical" in the code - who may call a tool was said among the estate's alarms, and a
    # group made for it could not be named.
    _chats(monkeypatch, {"critical": "chat-critical", "mcp": "chat-mcp"})
    registered(node, relay)
    assert _said_in(node) == ["chat-critical"], "as shipped"
    node_settings(node, notice_level="MCP")

    code, answer = run(node, "user-set", json.dumps(ANA))

    assert code == 0, answer
    assert _said_in(node) == ["chat-critical", "chat-mcp"], "the next change, with no restart"


def test_a_stated_level_without_a_chat_refuses_the_change_and_is_never_said_in_another(node, relay, monkeypatch):
    _chats(monkeypatch, {"critical": "chat-critical"})
    registered(node, relay)
    before = R.users_version(node.store)
    node_settings(node, notice_level="mcp")

    code, answer = run(node, "user-set", json.dumps(ANA))

    assert (code, answer["refused"], answer["written"]) == (1, "no_notice_route", False)
    assert "no Telegram chat is set for the mcp level" in answer["error"] and "notice_level" in answer["error"]
    nothing_written(node, before)
    assert _said_in(node) == ["chat-critical"], "only the registration, said before"


def test_a_message_that_cannot_be_queued_takes_its_change_back(node, relay, monkeypatch):
    from dbabrain.db import store_telegram

    registered(node, relay)
    before = R.users_version(node.store)

    def broken(*_a, **_k):
        raise RuntimeError("the queue table is locked")

    monkeypatch.setattr(store_telegram, "insert_send_message", broken)

    code, answer = run(node, "user-set", json.dumps(ANA))

    # 2.3: a JSON answer naming the failure - until then a traceback.
    assert (code, answer["failed"], answer["error"]) == (1, "error", "RuntimeError: the queue table is locked")
    nothing_written(node, before)
    assert "ana" not in {item["user_id"] for item in R.users_and_roles(node.store)["users"]}


# --------------------------------------------------------------------------- #
# the node handed to another account (2.7.0.64, ORD 577)
# --------------------------------------------------------------------------- #
SECOND = {"user_id": "second", "account": "second@example.com", "allowed_apps": ["claude.ai"], "tunnel_key_seconds": None,
          "note": "the node's new owner"}


def _two_admins(node, relay) -> None:
    """The operator's node as it was: its first admin, and the admins and the reader that one added."""
    registered(node, relay)
    for name in ("second", "third"):
        code, answer = run(node, "user-set", json.dumps({
            "user_id": name, "account": f"{name}@example.com", "level": 100, "roles": [], "grants": [],
            "allowed_apps": ["claude.ai"], "tunnel_key_seconds": None, "active": True, "note": "another admin"}))
        assert code == 0, answer
    code, answer = run(node, "user-set", json.dumps(ANA))
    assert code == 0, answer
    # Linked again with the second one's key: the certificate held is another account's, and holds here no longer.
    relay.linked, relay.registration = SECOND["account"], None


def _users(node) -> dict[str, dict]:
    return {user["user_id"]: user for user in R.users_and_roles(node.store)["users"]}


def test_a_node_handed_to_another_account_names_the_admin_it_replaces(node, relay):
    """The private service of 100.115 is to be the second account's, and the first one is not on its list. Until
    2.7.0.64 no command could do it: the relay's rule holds every other admin to be added by the linked account's,
    and every command holds the whole set to that rule before it writes."""
    _two_admins(node, relay)

    code, answer = run(node, "register", json.dumps({**SECOND, "replaces_admin": "boss"}))

    assert code == 0, answer
    users = _users(node)
    assert "boss" not in users and answer["replaced_admin"]["account_untied"] == OWNER
    assert users["second"]["added_by"] == "second" and users["third"]["added_by"] == "second"
    assert users["ana"]["added_by"] == "second" and users["ana"]["grants"] == ANA["grants"], "given by the new one, and as it was"
    # The relay's own rule, which kept it from starting: the set holds for the new account.
    check_admins(U.NodeUsers(node.node, store_=node.store).current(), SECOND["account"])


def test_without_naming_it_the_registration_is_refused_and_nothing_is_written(node, relay):
    _two_admins(node, relay)
    before, asked = R.users_version(node.store), len(relay.registered)

    code, answer = run(node, "register", json.dumps(SECOND))

    assert code != 0 and "added_by" in answer["error"], answer
    nothing_written(node, before)
    assert len(relay.registered) == asked, "dbabrain.dev was not asked"


@pytest.mark.parametrize("named", ["nobody", "ana", "second"])
def test_what_it_replaces_is_an_admin_the_node_has_and_not_the_new_one(node, relay, named):
    _two_admins(node, relay)
    before = R.users_version(node.store)

    code, answer = run(node, "register", json.dumps({**SECOND, "replaces_admin": named}))

    assert code != 0 and "replaces_admin names the admin the node had before" in answer["error"], answer
    nothing_written(node, before)


def test_a_hand_over_stopped_half_way_goes_on_when_it_is_run_again(node, relay, monkeypatch):
    _two_admins(node, relay)
    real = R.user_remove
    monkeypatch.setattr(R, "user_remove", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("the store went away")))
    code, _answer = run(node, "register", json.dumps({**SECOND, "replaces_admin": "boss"}))
    assert code != 0 and "boss" in _users(node)

    monkeypatch.setattr(R, "user_remove", real)
    code, answer = run(node, "register", json.dumps({**SECOND, "replaces_admin": "boss"}))

    assert code == 0, answer
    assert "boss" not in _users(node) and _users(node)["third"]["added_by"] == "second"


def test_register_with_no_chat_for_its_message_asks_dbabrain_dev_nothing(node, relay, monkeypatch):
    monkeypatch.setattr(U, "_operator_chat", lambda level: ("", "Telegram is not configured on this node"))

    code, answer = run(node, "register", json.dumps(ADMIN))

    assert (code, answer["refused"]) == (1, "no_notice_route") and relay.registered == []
    nothing_written(node, 0)


# --------------------------------------------------------------------------- #
# N is dbabrain.dev's - no command sets it (plan 0b item 16)
# --------------------------------------------------------------------------- #
def test_contact_set_is_not_a_command_any_more(node, relay, capsys):
    assert "contact-set" not in C.COMMANDS and "contact-set" not in C.WRITING
    registered(node, relay)

    with pytest.raises(SystemExit) as refused:
        run(node, "contact-set", json.dumps({"contact_seconds": 999999}))

    assert refused.value.code == 2 and "invalid choice: 'contact-set'" in capsys.readouterr().err
    assert "contact_seconds" not in node_certificate.FIELDS, "nor is there a field of the row for it"


def test_a_store_that_fails_mid_command_is_a_json_answer_not_a_traceback(node, relay, monkeypatch):
    registered(node, relay)
    monkeypatch.setattr(C, "user_list", lambda _users: (_ for _ in ()).throw(ConnectionError("the store went away")))

    code, answer = run(node, "user-list")

    assert code == 1 and answer["success"] is False and answer["failed"] == "error"
    assert answer["error"] == "ConnectionError: the store went away"


def test_user_set_adds_and_changes_a_user_and_says_each_change(node, relay):
    registered(node, relay)

    code, answer = run(node, "user-set", json.dumps(ANA))
    assert (code, answer["action"]) == (0, "added")
    assert answer["tunnel_key_seconds"] == {"stated": 259200, "effective": C.NOT_YET_ANSWERED}
    code, answer = run(node, "user-set", json.dumps({**ANA, "active": False}))
    assert (code, answer["action"]) == (0, "changed")
    said = node.telegram()
    assert any("user ana added" in text for text in said)
    assert any("user ana changed" in text and "active True -> False" in text for text in said)
    stored = {item["user_id"]: item for item in R.users_and_roles(node.store)["users"]}
    assert stored["ana"]["added_by"] == "boss" and stored["ana"]["active"] is False


@pytest.mark.parametrize("request_, says", [
    ({**ANA, "grants": [grant(["run-select"], server_id=["NO-SUCH-SERVER"])]}, "NO-SUCH-SERVER"),
    ({**ANA, "grants": [grant(["run-cmd"], server_id=["WIN-HOST"])]}, "needs level 80"),
    ({**ANA, "roles": ["no_such_role"]}, "no_such_role"),
    ({**ANA, "level": 100}, "missing account"),
    ({**ANA, "account": "ana@example.org"}, "not account"),
    ({k: v for k, v in ANA.items() if k != "note"}, "missing note"),
    ({**ANA, "added_by": "ana"}, "not added_by"),
], ids=["an unknown server", "a grant above the level", "an unknown role", "an admin with no account",
        "an account on a user", "a field missing", "added_by stated"])
def test_a_user_the_whole_set_refuses_writes_nothing(node, relay, request_, says):
    registered(node, relay)
    before, told = R.users_version(node.store), len(node.telegram())

    code, answer = run(node, "user-set", json.dumps(request_))

    assert (code, answer["written"]) == (1, False) and says in answer["error"], answer
    nothing_written(node, before)
    assert len(node.telegram()) == told, "nothing changed, nothing said"


DEPUTY = {"user_id": "deputy", "level": 100, "roles": [], "grants": [], "allowed_apps": ["claude.ai"],
          "tunnel_key_seconds": None, "active": True, "note": "a second admin", "account": "Deputy@Example.org"}


def test_a_second_admin_is_written_with_its_tie_by_the_registrations_admin(node, relay):
    registered(node, relay)

    code, answer = run(node, "user-set", json.dumps(DEPUTY))

    assert (code, answer["action"], answer["tie"]["account"]) == (0, "added", "deputy@example.org"), answer
    stored = {item["user_id"]: item for item in R.users_and_roles(node.store)["users"]}
    assert (stored["deputy"]["account"], stored["deputy"]["added_by"]) == ("deputy@example.org", "boss")
    assert any("admin deputy added" in text and "tied to deputy@example.org" in text for text in node.telegram())
    code, answer = run(node, "user-set", json.dumps({**DEPUTY, "note": "still a second admin"}))
    assert (code, answer["action"], answer["tie"]) == (0, "changed", None), "the tie it holds is kept"


@pytest.mark.parametrize("request_, reason, says", [
    ({**DEPUTY, "account": OWNER}, "invalid", "one email, one user"),
    ({**DEPUTY, "account": "ana@example.org"}, "invalid", "one email, one user"),
    ({**DEPUTY, "grants": [grant(["run-select"], server_id=["SQL-A"])]}, "invalid", "admin"),
    ({**DEPUTY, "user_id": "ana"}, "already_tied", "ana@example.org"),
    ({k: v for k, v in DEPUTY.items() if k != "account"}, "invalid", "missing account"),
], ids=["the registration's email", "an email tied to another user", "an admin with a grant",
        "a user tied to another email made admin", "no account stated"])
def test_a_second_admin_refused_writes_neither_the_record_nor_the_tie(node, relay, request_, reason, says):
    registered(node, relay)
    run(node, "user-set", json.dumps(ANA))
    run(node, "tie", json.dumps({"user_id": "ana", "account": "ana@example.org"}))
    before, told = R.users_version(node.store), len(node.telegram())

    code, answer = run(node, "user-set", json.dumps(request_))

    assert (code, answer["refused"], answer["written"]) == (1, reason, False), answer
    assert says in answer["error"]
    nothing_written(node, before)
    assert len(node.telegram()) == told
    assert {item["user_id"]: item["level"] for item in R.users_and_roles(node.store)["users"]}.get("ana") == 50


def test_only_the_registrations_admin_adds_an_admin(node, relay):
    registered(node, relay)
    run(node, "user-set", json.dumps(DEPUTY))
    run(node, "user-set", json.dumps({**DEPUTY, "active": False}))
    before = R.users_version(node.store)

    relay.registration = {**relay.registration, "admin_account": "deputy@example.org"}
    code, answer = run(node, "user-set", json.dumps({**DEPUTY, "user_id": "third", "account": "third@example.org"}))

    assert (code, answer["refused"]) == (1, "no_admin"), "an inactive admin, or one the registration does not name"
    nothing_written(node, before)


def test_user_remove_takes_a_user_away_but_never_the_registrations_admin(node, relay):
    registered(node, relay)
    run(node, "user-set", json.dumps(ANA))

    assert run(node, "user-remove", "--user", "ana")[0] == 0
    assert [item["user_id"] for item in R.users_and_roles(node.store)["users"]] == ["boss"]
    before = R.users_version(node.store)
    code, answer = run(node, "user-remove", "--user", "boss")
    assert (code, answer["refused"]) == (1, "invalid") and "linked account" in answer["error"]
    nothing_written(node, before)
    assert run(node, "user-remove", "--user", "nobody")[1]["refused"] == "unknown"


def test_roles_are_set_and_removed_as_a_whole_set(node, relay):
    registered(node, relay)
    role = {"role_id": "readers", "note": "read the store", "grants": [grant(["read-store"], server_id=["0"])]}
    assert run(node, "role-set", json.dumps(role))[0] == 0
    assert run(node, "user-set", json.dumps({**ANA, "grants": [], "roles": ["readers"]}))[0] == 0
    before = R.users_version(node.store)

    code, answer = run(node, "role-remove", "--role", "readers")
    assert code == 1 and "readers" in answer["error"], "a role a user still takes"
    code, answer = run(node, "role-set", json.dumps({**role, "grants": [grant(["run-cmd"], server_id=["0"])]}))
    assert code == 1 and answer["refused"] == "invalid"
    nothing_written(node, before)
    assert [item["role_id"] for item in run(node, "role-list")[1]["roles"]] == ["readers"]


def test_tie_and_untie_one_email_one_user(node, relay):
    registered(node, relay)
    run(node, "user-set", json.dumps(ANA))

    code, answer = run(node, "tie", json.dumps({"user_id": "ana", "account": " Ana@Example.org"}))
    assert (code, answer["account"]) == (0, "ana@example.org")
    run(node, "user-set", json.dumps({**ANA, "user_id": "lan"}))
    before = R.users_version(node.store)
    code, answer = run(node, "tie", json.dumps({"user_id": "lan", "account": "ana@example.org"}))
    assert code == 1 and answer["written"] is False
    code, answer = run(node, "untie", "--user", "boss")
    assert code == 1, "the admin is tied to its account; untying it would leave the node without one"
    nothing_written(node, before)
    assert run(node, "untie", "--user", "ana")[1]["account"] == "ana@example.org"
    assert any("untied from ana@example.org" in text for text in node.telegram())


def test_the_admin_allows_and_revokes_an_app_of_a_tie_and_each_change_is_said(node, relay):
    # ORD 568: an app is held by its client_id; a second app of one tie is the admin's to allow.
    registered(node, relay)
    run(node, "user-set", json.dumps(ANA))
    run(node, "tie", json.dumps({"user_id": "ana", "account": "ana@example.org"}))

    code, answer = run(node, "client-allow", "--user", "ana", "--client", "client-code")
    assert (code, answer["was"], answer["telegram"]["sent"]) == (0, "new", True)
    assert [app["oauth_client_id"] for app in run(node, "client-list", "--user", "ana")[1]["apps"]] == ["client-code"]
    code, answer = run(node, "client-revoke", "--user", "ana", "--client", "client-code")
    assert (code, answer["keys_revoked"]) == (0, 0)
    assert any("app client-code allowed for user ana" in text for text in node.telegram())
    assert any("app client-code taken off user ana" in text for text in node.telegram())
    code, answer = run(node, "client-revoke", "--user", "ana", "--client", "client-code")
    assert (code, answer["refused"]) == (1, "unknown")


def test_an_invite_is_a_url_whose_token_only_its_hash_is_kept(node, relay):
    registered(node, relay)
    run(node, "user-set", json.dumps(ANA))

    code, answer = run(node, "invite", "--user", "ana")

    assert code == 0 and answer["url"].startswith(f"{SERVER}/invite/{NODE_ID}/")
    token = answer["url"].rsplit("/", 1)[1]
    pending = node.node.users().pending_invites()
    assert [item["token_sha256"] for item in pending] == [hashlib.sha256(token.encode()).hexdigest()]
    with node.store.connect() as conn:
        stored = json.dumps([dict(row) for row in conn.execute("SELECT * FROM mcp_user_invites")], default=str)
    assert token not in stored and token not in json.dumps(node.telegram())
    listed = run(node, "invite-list")[1]["invites"]
    assert [(item["user_id"], item["state"]) for item in listed] == [("ana", "open")]
    assert "token_sha256" not in listed[0]
    assert run(node, "invite-revoke", "--invite", answer["invite_id"])[0] == 0
    assert node.node.users().pending_invites() == []


def test_an_admin_tied_to_its_email_is_invited_and_one_tied_to_none_is_not(node, relay):
    registered(node, relay)
    code, answer = run(node, "user-set", json.dumps({**ANA, "user_id": "second", "level": 100, "grants": [], "roles": [],
                                                     "account": "Second@Example.org"}))
    assert code == 0, answer

    code, answer = run(node, "invite", "--user", "second")
    assert code == 0 and answer["url"].startswith(f"{SERVER}/invite/{NODE_ID}/")
    assert "opens only for second@example.org" in answer["note"]

    # `untie` refuses an admin; a store that holds one tied to none all the same makes no invite for it.
    R.account_untie(node.store, "second", by="test")
    before = R.users_version(node.store)
    code, answer = run(node, "invite", "--user", "second")
    assert code == 1 and answer["refused"] == "admin_not_tied" and "user-set" in json.dumps(answer)
    nothing_written(node, before)


def test_an_invite_is_made_for_the_email_its_admin_knows(node, relay):
    registered(node, relay)
    run(node, "user-set", json.dumps(ANA))
    run(node, "user-set", json.dumps({**ANA, "user_id": "binh"}))
    run(node, "tie", json.dumps({"user_id": "binh", "account": "binh@example.org"}))

    code, answer = run(node, "invite", "--user", "ana", "--email", " Ana@Example.org ")
    assert code == 0 and answer["email"] == "ana@example.org" and "opens only for ana@example.org" in answer["note"]
    assert any("the email ana@example.org" in text for text in node.telegram())
    assert [item["expected_account"] for item in run(node, "invite-list")[1]["invites"]] == ["ana@example.org"]

    code, answer = run(node, "invite", "--user", "ana")
    assert code == 0 and answer["email"] is None and "Whoever opens it first" in answer["note"]


@pytest.mark.parametrize("user, email", [("ana", "binh@example.org"), ("ana", "not an email"), ("ana", ""),
                                         ("second", "other@example.org")])
def test_an_invite_for_an_email_the_set_refuses_is_not_made(node, relay, user, email):
    """Another user's email, no email at all, an admin's invite for an email that is not its own."""
    registered(node, relay)
    run(node, "user-set", json.dumps(ANA))
    run(node, "user-set", json.dumps({**ANA, "user_id": "binh"}))
    run(node, "tie", json.dumps({"user_id": "binh", "account": "binh@example.org"}))
    run(node, "user-set", json.dumps({**ANA, "user_id": "second", "level": 100, "grants": [], "roles": [],
                                      "account": "second@example.org"}))

    code, answer = run(node, "invite", "--user", user, "--email", email)

    assert code != 0 and answer["success"] is False, answer
    assert run(node, "invite-list")[1]["invites"] == []


def test_the_reads_need_no_registration(node, relay):
    assert run(node, "user-list")[1] == {"success": True, "command": "user-list", "holds": True, "why": "",
                                         "users": [], "roles": []}
    registered(node, relay)
    run(node, "user-set", json.dumps(ANA))
    listed = {item["user_id"]: item for item in run(node, "user-list")[1]["users"]}
    assert listed["ana"]["tunnel_key_seconds"] == {"stated": 259200, "effective": C.NOT_YET_ANSWERED}
    assert listed["boss"]["is_admin"] is True and listed["ana"]["account"] is None
    assert run(node, "requests", "--user", "ana", "--day", "2026-12-17")[1]["requests"] == []
    assert run(node, "requests", "--day", "17/12/2026")[0] == 2


def test_a_request_is_read_inline_from_a_file_or_from_stdin(node, relay, tmp_path, monkeypatch):
    path = tmp_path / "admin.json"
    path.write_text(json.dumps(ADMIN), encoding="utf-8")
    assert C.read_request(f"@{path}") == ADMIN
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(ADMIN)))
    assert C.read_request("-") == ADMIN
    assert run(node, "register", "{not json")[0] == 2
    assert run(node, "register", "[1, 2]")[0] == 2


def _raised(node, tool: str, level: int) -> None:
    """The node's own table of levels, one of them raised - what a new version's table is to a set written before it."""
    from dbabrain.lib import mcp_rights

    document = json.loads(mcp_rights.shipped_path().read_text(encoding="utf-8"))
    document.pop("admin_level")
    document["levels"][tool] = level
    (node.data / mcp_rights.FILE_NAME).write_text(json.dumps(document), encoding="utf-8")


def test_a_level_raised_over_a_user_leaves_the_set_running_and_every_other_change_open(node, relay):
    registered(node, relay)
    assert run(node, "user-set", json.dumps(ANA))[0] == 0
    _raised(node, "run-select", 80)

    code, listed = run(node, "user-list")
    assert (code, listed["holds"]) == (0, True)
    assert "own grant names run-select, which needs level 80; the user's level is 50" in listed["why"]

    cam = {**ANA, "user_id": "cam", "grants": [grant(["read-instance"], server_id=["SQL-A"])]}
    assert run(node, "user-set", json.dumps(cam))[0] == 0, "another user is added"
    assert run(node, "user-set", json.dumps({**ANA, "note": "left as it is"}))[0] == 0, "and she is changed elsewhere"


def test_a_change_adds_nothing_above_the_level_beside_what_was_there(node, relay):
    registered(node, relay)
    assert run(node, "user-set", json.dumps(ANA))[0] == 0
    _raised(node, "run-select", 80)
    before = R.users_version(node.store)

    code, answer = run(node, "user-set", json.dumps({**ANA, "grants": [*ANA["grants"],
                                                                      grant(["run-cmd"], server_id=["WIN-HOST"])]}))

    assert (code, answer["written"]) == (1, False) and "names run-cmd, which needs level 80" in answer["error"]
    nothing_written(node, before)


def _states(node, value: bool) -> None:
    """``store_admin_only`` of the node's own mcp_tools.json."""
    path = node.data / "mcp_tools.json"
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "store_admin_only": value}), encoding="utf-8")


OPENED = {**ANA, "user_id": "opened", "grants": [grant(["run-sql-write"], server_id=["STORE"])]}


def test_a_grant_that_changes_the_nodes_own_servers_is_written_only_where_the_node_states_false(node, relay):
    registered(node, relay)
    before = R.users_version(node.store)

    code, answer = run(node, "user-set", json.dumps(OPENED))
    assert (code, answer["written"]) == (1, False), answer
    assert "run-sql-write does not only read" in answer["error"] and "store_admin_only of mcp_tools.json is true" in answer["error"]
    nothing_written(node, before)

    _states(node, False)
    assert run(node, "user-set", json.dumps(OPENED))[0] == 0


def test_a_node_that_states_true_again_goes_on_with_such_a_grant_named_and_worth_nothing(node, relay):
    """Refused whole, the set would have answered nobody - the admin neither - because of one line in a file."""
    registered(node, relay)
    _states(node, False)
    assert run(node, "user-set", json.dumps(OPENED))[0] == 0
    _states(node, True)

    code, listed = run(node, "user-list")

    assert (code, listed["holds"]) == (0, True)
    assert "run-sql-write does not only read" in listed["why"], "and the admin reads which grant gives nothing"
    assert run(node, "user-set", json.dumps(ANA))[0] == 0, "every other change is open"
