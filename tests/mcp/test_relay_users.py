"""What the relay asks the node of its users - the accounts it routes, the invites, and whether it may start (2.3 A7, A8).

The operator, 2026-12-17: *a user may be tied by an invite* - the person signs in with their own email and the node
ties it; *an unknown email never registers itself*. The relay takes three answers from the node (``mcp.users``): the
accounts dbabrain.dev may route here, the invites still open, and the redemption of one. Each must come from the
users the store holds **as a whole set that holds**: a set that breaks a rule routes nobody (T08), an admin is never
tied by an invite (T21: its invite opens only for the email it is tied to already), an invite ties once, and every tie is said on the operator's Telegram. The
yes to an invite can be lost with the connection, so it is said again to the person who had it. And the relay does not
start while the node's linked account is not an admin of the set (plan 3.1) - say why, never fall back.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone

import pytest

from dbabrain.db import mcp_requests as R
from dbabrain.lib.mcp_users import McpUsersError

from dbabrain.mcp import users as U

from tests.mcp.test_a_relayed_call_runs_as_its_user import INVENTORY, Node, OWNER, grant, user


@pytest.fixture
def node(tmp_path, monkeypatch) -> Node:
    made = Node(tmp_path, monkeypatch)
    made.seed(user("ana", 50, grants=[grant(["read-store"], server_id=["0"])], seconds=259200),
              user("lan", 50, grants=[grant(["read-store"], server_id=["0"])], apps=("claude.ai", "Claude Code")),
              ties={"lan": ""})
    return made


def _invite(node: Node, user_id: str, token: str = "a-token-of-the-test") -> str:
    now = datetime.now(timezone.utc)
    R.invite_created(node.store, user_id=user_id, token_sha256=hashlib.sha256(token.encode()).hexdigest(),
                     created_by="test", expires_at=now + timedelta(hours=1), now=now)
    return hashlib.sha256(token.encode()).hexdigest()


def test_a_frame_of_an_unknown_account_is_refused(node):
    # The server's half (before any tool is looked up) is test_a_relayed_call_runs_as_its_user.py's; here, the relay
    # is never told to route an email that is no user's, nor one of a user tied to none.
    routed = {item["account"] for item in node.node.users().accounts_of()}
    assert routed == {OWNER, "ana@example.org"}
    assert node.node.users().raw_user_of("stranger@example.net") is None


def test_the_linked_account_must_be_an_admin_user(node):
    users = node.node.users()
    users.check_linked_admin(OWNER.upper())
    with pytest.raises(McpUsersError, match="relay does not start"):
        users.check_linked_admin("ana@example.org")
    with pytest.raises(McpUsersError, match="relay does not start"):
        users.check_linked_admin("nobody@example.net")


def test_the_accounts_routed_carry_each_users_lifetime_and_apps(node):
    routed = {item["account"]: item for item in node.node.users().accounts_of()}

    assert routed["ana@example.org"] == {"account": "ana@example.org", "tunnel_key_seconds": 259200,
                                         "allowed_apps": ["claude.ai"]}
    assert routed[OWNER]["tunnel_key_seconds"] == 1209600, "the node's own, from mcp_tools.json"


def test_a_set_that_does_not_hold_routes_nobody(node):
    broken = {**INVENTORY, "dbabrain_node": {**INVENTORY["dbabrain_node"], "store_server_id": "NOWHERE"}}
    (node.data / "db_instances.json").write_text(json.dumps(broken), encoding="utf-8")

    with pytest.raises(McpUsersError):
        node.node.users().accounts_of()
    with pytest.raises(McpUsersError):
        node.node.users().check_linked_admin(OWNER)


def test_an_invite_ties_the_email_its_opener_signed_in_with_once(node):
    users = node.node.users()
    digest = _invite(node, "lan")
    assert [item["token_sha256"] for item in users.pending_invites()] == [digest]

    answer = users.redeem_invite(digest, " Lan.Person@Example.org ", {"user": "lan.person@example.org"})

    assert answer == {"ok": True, "why": "", "user": "lan", "tunnel_key_seconds": 1209600,
                      "allowed_apps": ["claude.ai", "Claude Code"]}
    assert R.live_tie_of_account(node.store, "lan.person@example.org")["user_id"] == "lan"
    assert [(item["token_sha256"], item["taken"]) for item in users.pending_invites()] == [(digest, True)]
    again = users.redeem_invite(digest, "someone.else@example.org", {})
    assert again["ok"] is False and "redeemed already" in again["why"]
    assert any("lan is now tied to lan.person@example.org" in text for text in node.telegram())


def test_whoever_took_an_invite_is_told_yes_again_with_the_terms_of_now_and_telegram_hears_it_once(node, monkeypatch):
    users = node.node.users()
    digest = _invite(node, "lan")
    first = users.redeem_invite(digest, "lan@example.org", {})
    tie, told = R.live_binding(node.store, "lan"), node.telegram()
    R.user_upsert(node.store, user("lan", 50, grants=[grant(["read-store"], server_id=["0"])], seconds=86400), by="test")
    version = R.users_version(node.store)
    # Nothing changes, so nothing has to be said: a chat taken away since then refuses no yes.
    monkeypatch.setattr(U, "_operator_chat", lambda level: ("", "no chat"))

    again = users.redeem_invite(digest, " LAN@example.org", {})

    assert first["ok"] is True and again == {"ok": True, "why": "", "user": "lan", "tunnel_key_seconds": 86400,
                                             "allowed_apps": ["claude.ai"]}
    assert (R.live_binding(node.store, "lan"), R.users_version(node.store), node.telegram()) == (tie, version, told)


def test_an_invite_taken_is_answered_no_more_once_its_user_is_switched_off_or_removed(node):
    users = node.node.users()
    digest = _invite(node, "lan")
    assert users.redeem_invite(digest, "lan@example.org", {})["ok"] is True

    R.user_upsert(node.store, user("lan", 50, active=False), by="test")
    refused = users.redeem_invite(digest, "lan@example.org", {})
    assert refused["ok"] is False and "switched off" in refused["why"] and users.pending_invites() == []
    R.user_remove(node.store, "lan", by="test")
    refused = users.redeem_invite(digest, "lan@example.org", {})
    assert refused["ok"] is False and "no user of this node" in refused["why"] and users.pending_invites() == []


def test_an_admins_invite_opened_by_another_email_is_refused_and_stays_open(node):
    users = node.node.users()
    admin_invite = _invite(node, "boss", "a-token-for-the-admin")
    before, version = R.live_binding(node.store, "boss"), R.users_version(node.store)

    for other in ("intruder@example.net", "ana@example.org"):
        refused = users.redeem_invite(admin_invite, other, {})
        assert refused["ok"] is False and "opens only for the email that admin is tied to" in refused["why"]
        assert OWNER not in refused["why"], "whoever holds the link is not told the admin's email"

    assert R.live_tie_of_account(node.store, "intruder@example.net") is None
    assert R.live_binding(node.store, "boss") == before and R.users_version(node.store) == version
    assert [item["token_sha256"] for item in users.pending_invites()] == [admin_invite], "the admin can still open it"


def test_an_admins_invite_opened_by_its_own_email_keeps_the_tie_and_is_used_once(node):
    users = node.node.users()
    admin_invite = _invite(node, "boss", "a-token-for-the-admin")
    before = R.live_binding(node.store, "boss")

    answer = users.redeem_invite(admin_invite, f" {OWNER.upper()} ", {})

    assert answer["ok"] is True and answer["user"] == "boss" and answer["tunnel_key_seconds"] == 1209600
    assert R.live_binding(node.store, "boss") == before, "the same tie, not one made again: its keys live on"
    assert [item["taken"] for item in users.pending_invites()] == [True], "not open any more"
    assert users.redeem_invite(admin_invite, OWNER, {}) == answer, "said again: dbabrain.dev may not have heard it"
    assert len([text for text in node.telegram() if "admin boss opened invite" in text and "tie is unchanged" in text]) == 1


def test_an_invite_made_for_one_email_is_refused_to_another_and_still_stated(node):
    users, now = node.node.users(), datetime.now(timezone.utc)
    digest = hashlib.sha256(b"for-lan").hexdigest()
    R.invite_created(node.store, user_id="lan", token_sha256=digest, created_by="test", now=now,
                     expires_at=now + timedelta(hours=1), expected_account="lan@example.org")

    refused = users.redeem_invite(digest, "intruder@example.net", {})
    assert refused["ok"] is False and "made for another email" in refused["why"] and "lan@" not in refused["why"]
    assert [item["token_sha256"] for item in users.pending_invites()] == [digest], "the relay goes on stating it"

    assert users.redeem_invite(digest, "Lan@example.org", {})["ok"] is True
    assert R.live_binding(node.store, "lan")["account"] == "lan@example.org"


def test_an_email_ties_one_user(node):
    users = node.node.users()
    taken = users.redeem_invite(_invite(node, "lan", "another-token"), "ana@example.org", {})
    assert taken["ok"] is False and "another user" in taken["why"]
    assert users.redeem_invite("0" * 64, "x@example.org", {})["ok"] is False
