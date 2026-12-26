"""What the admin's commands and the relay read of the MCP users' tables - and an admin written with its tie, or not at
all (2.3, item 2.3.0.1).

The relay states the open invites to dbabrain.dev by their token's SHA-256 and redeems one by it; the admin lists
invites and the requests a user made on a day. Each is one read of the store, kept beside the writes in
``db.mcp_requests`` so the tables have one reader per question - and never hands back a token's hash in a listing a
person reads. An admin is always tied to its email (nobody becomes admin by an invite), so its record and its tie
are one transaction: a tie that cannot be made leaves no admin record behind with no email.
"""

from __future__ import annotations

import hashlib

import pytest

from dbabrain.db import mcp_requests as M
from dbabrain.db.store import DbaBrainStore

NOW = "2026-12-17T08:00:00Z"


def _user(user_id, level=50, **extra):
    return {"user_id": user_id, "level": level, "roles": [], "grants": [], "allowed_apps": ["claude.ai"],
            "tunnel_key_seconds": None, "active": True, "added_by": "owner", "note": f"{user_id} for a test", **extra}


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@pytest.fixture
def store(tmp_path):
    store = DbaBrainStore(tmp_path / "store.sqlite")
    store.initialize()
    M.user_upsert(store, _user("owner", 100), by="test")
    M.tie_account(store, "owner", "owner@example.com", by="test")
    for user_id in ("lan", "mai"):
        M.user_upsert(store, _user(user_id), by="test")
    return store


def _invite(store, user_id, token, *, hours=1):
    return M.invite_created(store, user_id=user_id, token_sha256=_digest(token), created_by="test",
                            expires_at=f"2026-12-17T{8 + hours:02d}:00:00Z", now=NOW)


def test_open_invites_are_the_ones_nobody_redeemed_or_revoked(store):
    kept = _invite(store, "lan", "token-kept")
    revoked = _invite(store, "mai", "token-revoked")
    M.invite_revoke(store, revoked, by="test", now=NOW)
    _invite(store, "mai", "token-redeemed")
    M.invite_redeem(store, token_sha256=_digest("token-redeemed"), account="mai@example.com",
                    now="2026-12-17T08:30:00Z")

    assert [(item["invite_id"], item["user_id"], item["token_sha256"]) for item in M.open_invites(store)] == [
        (kept, "lan", _digest("token-kept"))]


def test_the_invites_taken_are_apart_from_the_open_ones_and_gone_with_the_tie_they_made(store):
    _invite(store, "lan", "token-kept")
    taken = _invite(store, "mai", "token-redeemed")
    M.invite_redeem(store, token_sha256=_digest("token-redeemed"), account="mai@example.com",
                    now="2026-12-17T08:30:00Z")

    [found] = M.taken_invites(store)
    assert (found["invite_id"], found["user_id"], found["token_sha256"]) == (taken, "mai", _digest("token-redeemed"))
    M.account_untie(store, "mai", by="test")
    assert M.taken_invites(store) == []


def test_an_invite_is_found_by_its_tokens_hash_and_never_by_the_token(store):
    invite_id = _invite(store, "lan", "token-a")

    found = M.invite_by_token(store, _digest("token-a").upper())
    assert (found["invite_id"], found["user_id"], found["redeemed_at"]) == (invite_id, "lan", None)
    assert M.invite_by_token(store, "token-a") is None
    assert M.invite_by_token(store, _digest("another")) is None


def test_a_listing_of_invites_says_each_state_and_no_hash(store):
    _invite(store, "lan", "token-open", hours=3)
    _invite(store, "mai", "token-old", hours=1)

    listed = {item["user_id"]: item for item in M.invites_listed(store, now="2026-12-17T10:00:00Z")}
    assert (listed["lan"]["state"], listed["mai"]["state"]) == ("open", "expired")
    assert all("token_sha256" not in item for item in listed.values())


def test_the_requests_of_a_user_on_a_day(store):
    M.tie_account(store, "lan", "lan@example.com", by="test")
    for moment in ("2026-12-16T23:59:59Z", "2026-12-17T00:00:00Z", "2026-12-17T23:59:59Z", "2026-12-18T00:00:00Z"):
        M.request_received(store, user_id="lan", account="lan@example.com", via="local", security_level="account",
                           tool_sent="read-store", request_json={}, received_at=moment, server_ids=["0"])
    M.request_received(store, user_id="owner", account="owner@example.com", via="local", security_level="account",
                       tool_sent="read-store", request_json={}, received_at="2026-12-17T12:00:00Z")

    day = M.requests_of(store, user_id="lan", day="2026-12-17")
    assert [row["received_at"][:19] for row in day] == ["2026-12-17T23:59:59", "2026-12-17T00:00:00"]
    assert day[0]["server_ids"] == ["0"] and "request_json" not in day[0]
    assert len(M.requests_of(store, day="2026-12-17")) == 3
    assert len(M.requests_of(store, limit=2)) == 2


def test_an_admin_is_written_with_its_tie_in_one_transaction(store):
    written = M.user_upsert_tied(store, _user("deputy", 100), "Deputy@Example.com", by="test")

    assert written["action"] == "added" and written["tie"]["account"] == "deputy@example.com"
    assert M.live_tie_of_account(store, "deputy@example.com")["user_id"] == "deputy"
    again = M.user_upsert_tied(store, _user("deputy", 100, note="changed"), "deputy@example.com", by="test")
    assert (again["action"], again["tie"]) == ("changed", None), "the tie that holds is kept"


@pytest.mark.parametrize("user_id, account, reason", [
    ("lan", "owner@example.com", "account_taken"),
    ("owner", "another@example.com", "already_tied"),
], ids=["an email tied to another user", "a user tied to another email"])
def test_a_tie_that_cannot_be_made_writes_no_record_either(store, user_id, account, reason):
    before = M.users_version(store)

    with pytest.raises(M.McpUsersRefused) as refused:
        M.user_upsert_tied(store, _user(user_id, 100, note="raised"), account, by="test")

    assert refused.value.reason == reason
    assert M.users_version(store) == before
    assert {item["user_id"]: item["level"] for item in M.users_and_roles(store)["users"]}[user_id] == (
        100 if user_id == "owner" else 50)
