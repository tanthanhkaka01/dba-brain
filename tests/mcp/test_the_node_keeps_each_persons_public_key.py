"""The admin adds, lists and ends the keys people sign their changing calls with - at the node, and nowhere else.

The operator, 2026-12-14 (translated): *the node keeps the public key, the AI's side keeps the private one; Cloudflare
never knows the key*. The signature is worth exactly what the adding of the key was worth: a key that could be added by a
call through dbabrain.dev would let whoever takes dbabrain.dev add its own and sign with it. So the three commands are the
node's own (2.7.0.31, plan 7.3), held to the rules of every change of the users - registered first, the whole set held,
said on Telegram or not made - and the answer shows the fingerprint the admin compares with the person's own machine.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dbabrain.common import cli as common_cli
from dbabrain.db import mcp_requests as R
from dbabrain.db import mcp_signing
from dbabrain.lib import mcp_tools as M
from dbabrain.lib import signed_intent
from dbabrain.mcp import users as U
from dbabrain.mcp import users_cli as C
from tests.mcp.test_the_mcp_users_admin_commands import (  # noqa: F401 - node and relay are its fixtures
    ANA, node, nothing_written, registered, relay, run)

COMMANDS = ("signing-key-add", "signing-key-rotate", "signing-key-revoke", "signing-key-list")
PRIVATE, PUBLIC = signed_intent.new_key_pair()
REQUEST = {"user_id": "ana", "public_key": PUBLIC, "label": "ana's PC", "permission": "full_access",
           "expires_at": None}


@pytest.fixture
def ana(node, relay):  # noqa: F811 - the fixtures imported above
    registered(node, relay)
    assert run(node, "user-set", json.dumps(ANA))[0] == 0
    return node


def test_a_key_is_added_shown_by_its_fingerprint_and_said(ana):
    code, answer = run(ana, "signing-key-add", json.dumps(REQUEST))

    fingerprint = signed_intent.fingerprint(PUBLIC)
    assert code == 0 and answer["telegram"]["sent"] is True, answer
    assert {name: answer[name] for name in (*REQUEST, "fingerprint")} == {
        **REQUEST, "fingerprint": fingerprint}
    assert fingerprint in answer["note"] and "dbabrain mcp signer-show" in answer["note"]
    (said,) = [text for text in ana.telegram() if "signing key" in text]
    assert "ana's PC" in said and fingerprint in said and "added for user ana" in said and "no expiry" in said


def test_the_list_shows_every_key_and_how_it_ended_and_needs_no_registration(ana, relay):  # noqa: F811
    key_id = run(ana, "signing-key-add", json.dumps(REQUEST))[1]["signing_key_id"]
    code, answer = run(ana, "signing-key-revoke", "--key", key_id)
    assert (code, answer["user_id"], answer["label"]) == (0, "ana", "ana's PC")
    assert any(f"({answer['fingerprint']}) of user ana revoked" in text for text in ana.telegram())

    relay.registration = None
    code, answer = run(ana, "signing-key-list")
    assert code == 0
    (listed,) = answer["signing_keys"]
    assert (listed["signing_key_id"], listed["fingerprint"], listed["last_nonce"], listed["last_used_at"]) == (
        key_id, signed_intent.fingerprint(PUBLIC), 0, None)
    assert (listed["status"], listed["expires_at"], listed["replaced_by"]) == ("revoked", None, None)
    assert listed["ended_at"] and listed["ended_by"] and listed["ended_why"]
    assert len(run(ana, "signing-key-list", "--user", "ana")[1]["signing_keys"]) == 1
    assert run(ana, "signing-key-list", "--user", "boss")[1]["signing_keys"] == []


def test_a_key_may_be_kept_to_some_tools_each_one_of_the_catalogue(ana):
    before = R.users_version(ana.store)
    permission = {"function_call": {"method_names": ["run-backup", "run-bakcup", "drop-everything"]}}
    code, answer = run(ana, "signing-key-add", json.dumps({**REQUEST, "permission": permission}))
    assert (code, answer["refused"]) == (1, "invalid")
    assert "run-bakcup" in answer["error"] and "drop-everything" in answer["error"]
    assert "run-backup" not in answer["error"], "the one that is a tool is not blamed"
    nothing_written(ana, before)

    permission = {"function_call": {"method_names": ["run-backup"]}}
    code, answer = run(ana, "signing-key-add", json.dumps({**REQUEST, "permission": permission}))
    assert (code, answer["permission"]) == (0, permission)


@pytest.mark.parametrize("change, reason, says", [
    ({"user_id": "nobody"}, "unknown", "nobody"),
    ({"label": ""}, "invalid", "label"),
    ({"permission": "full"}, "invalid", "permission"),
    ({"public_key": "ed25519:not-base58"}, "invalid", "base58"),
    ({"expires_at": "2020-01-01T00:00:00Z"}, "invalid", "passed already"),
    ({"expires_at": "tomorrow"}, "invalid", "expires_at"),
    ({"note": "x"}, "invalid", "not note"),
])
def test_a_key_that_cannot_be_kept_writes_and_says_nothing(ana, change, reason, says):
    before, told = R.users_version(ana.store), len(ana.telegram())
    code, answer = run(ana, "signing-key-add", json.dumps({**REQUEST, **change}))
    assert (code, answer["refused"], answer["written"]) == (1, reason, False), answer
    assert says in answer["error"]
    nothing_written(ana, before)
    assert len(ana.telegram()) == told


@pytest.mark.parametrize("field", C.SIGNING_KEY_FIELDS)
def test_every_field_is_stated(ana, field):
    # No permission stated is not "full_access", and no expiry stated is not "for ever": both are said, never assumed.
    code, answer = run(ana, "signing-key-add", json.dumps({k: v for k, v in REQUEST.items() if k != field}))
    assert (code, answer["refused"]) == (1, "invalid") and f"missing {field}" in answer["error"]


def test_a_private_key_pasted_as_the_public_one_reaches_no_answer_no_row_and_no_message(ana):
    code, answer = run(ana, "signing-key-add", json.dumps({**REQUEST, "public_key": PRIVATE}))
    secret = PRIVATE.split(":", 1)[1]
    assert (code, answer["refused"]) == (1, "invalid")
    assert secret not in json.dumps(answer) and secret not in json.dumps(ana.telegram())
    assert mcp_signing.signing_keys_listed(ana.store) == []


def test_a_key_is_added_and_ended_only_on_a_registered_node_that_can_say_it(ana, relay, monkeypatch):  # noqa: F811
    key_id = run(ana, "signing-key-add", json.dumps(REQUEST))[1]["signing_key_id"]
    other = json.dumps({**REQUEST, "public_key": signed_intent.new_key_pair()[1]})
    before = R.users_version(ana.store)
    relay.holds = "the registration certificate was revoked"
    for argv in (("signing-key-add", other), ("signing-key-revoke", "--key", key_id)):
        assert run(ana, *argv)[1]["refused"] == "not_registered"
    relay.holds = ""
    monkeypatch.setattr(U, "_operator_chat", lambda level: ("", "no Telegram chat"))
    for argv in (("signing-key-add", other), ("signing-key-revoke", "--key", key_id)):
        assert run(ana, *argv)[1]["refused"] == "no_notice_route"
    nothing_written(ana, before)


def test_a_key_is_rotated_in_one_change_and_said(ana):
    old = run(ana, "signing-key-add", json.dumps(REQUEST))[1]
    before, fresh = R.users_version(ana.store), signed_intent.new_key_pair()[1]
    request = {"signing_key_id": old["signing_key_id"], "public_key": fresh, "expires_at": "2099-01-01T00:00:00Z"}
    for field in C.SIGNING_KEY_ROTATE_FIELDS:
        code, answer = run(ana, "signing-key-rotate", json.dumps({k: v for k, v in request.items() if k != field}))
        assert (code, answer["refused"]) == (1, "invalid") and f"missing {field}" in answer["error"]
    nothing_written(ana, before)

    code, answer = run(ana, "signing-key-rotate", json.dumps(request))

    assert code == 0 and answer["fingerprint"] in answer["note"], answer
    assert (answer["user_id"], answer["label"], answer["replaces"]) == ("ana", "ana's PC", old["signing_key_id"])
    ended, live = run(ana, "signing-key-list")[1]["signing_keys"]
    assert (ended["status"], ended["replaced_by"], live["status"]) == ("rotated", live["signing_key_id"], "live")
    (said,) = [text for text in ana.telegram() if "rotated by" in text]
    assert old["fingerprint"] in said and answer["fingerprint"] in said and "ana's PC" in said and "2099-01-01" in said
    code, answer = run(ana, "signing-key-rotate", json.dumps({**request, "public_key": signed_intent.new_key_pair()[1]}))
    assert (code, answer["refused"]) == (1, "rotated"), "an ended key is not rotated again"


def test_a_key_revoked_twice_or_never_held_is_said_so(ana):
    key_id = run(ana, "signing-key-add", json.dumps(REQUEST))[1]["signing_key_id"]
    assert run(ana, "signing-key-revoke", "--key", key_id)[0] == 0
    assert run(ana, "signing-key-revoke", "--key", key_id)[1]["refused"] == "revoked"
    assert run(ana, "signing-key-revoke", "--key", "no-such-key")[1]["refused"] == "unknown"
    assert run(ana, "signing-key-add", json.dumps(REQUEST))[1]["refused"] == "key_held", "revoked is for good"


def test_removing_a_user_says_the_keys_it_ended(ana):
    run(ana, "signing-key-add", json.dumps(REQUEST))
    code, answer = run(ana, "user-remove", "--user", "ana")
    assert (code, answer["signing_keys_revoked"]) == (0, 1)
    assert any("user ana removed" in text and "1 signing key(s) revoked" in text for text in ana.telegram())


def test_no_mcp_tool_and_no_common_command_adds_or_ends_a_key():
    assert set(COMMANDS) <= set(C.COMMANDS) and C.WRITING >= {"signing-key-add", "signing-key-rotate", "signing-key-revoke"}
    offered = {*M.TOOLS, *(operation.command for tool in M.TOOLS.values() for operation in tool.operations.values())}
    assert not any("signing" in name for name in offered)
    for name in COMMANDS:
        assert name not in M._cli_commands()
    assert "signing-key" not in Path(common_cli.__file__).read_text(encoding="utf-8")
