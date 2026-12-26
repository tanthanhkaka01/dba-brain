"""A person ties their own email to a user by redeeming an invite - once - and nothing else touches a live tie
(UC-441, 2.3.0.1).

The operator, 2026-12-17: the admin makes an invite for a user; the person opens its URL and signs in at Cloudflare
Access with their own email, and the node ties that email to the user. The email is then the one the sign-in proved,
never one someone typed. Only the token's SHA-256 is kept, so reading the store redeems nothing; an invite ties once.
And a live tie ends only when a new invite of that user is redeemed, or by an explicit untie: making a second
invite, letting one end, revoking one, or a redemption that is refused leaves the tie exactly as it was - a user
in the middle of a call must not lose their email because somebody else's link went stale.

The node's yes travels to dbabrain.dev, and the connection can close under it. The email is then tied here and routed
nowhere, and until 2.9 the person who opened the link again was refused as if somebody had used it. So the same email is
told yes again - as long as that yes is still true, and nobody else ever.
"""

from __future__ import annotations

import hashlib
import sqlite3

import pytest

from dbabrain.db import mcp_requests as M
from dbabrain.db.store import DbaBrainStore

MADE = "2026-12-17T08:00:00Z"
ENDS = "2026-12-18T08:00:00Z"


def _token(word):
    return hashlib.sha256(word.encode()).hexdigest()


def _user(user_id):
    return {"user_id": user_id, "level": 50, "roles": [], "grants": [], "allowed_apps": ["claude.ai"],
            "tunnel_key_seconds": None, "active": True, "added_by": "owner", "note": f"{user_id} for a test"}


@pytest.fixture
def store(tmp_path):
    store = DbaBrainStore(tmp_path / "store.sqlite")
    store.initialize()
    for user_id in ("lan", "minh"):
        M.user_upsert(store, _user(user_id), by="admin", now=MADE)
    return store


def _invite(store, word, user_id="lan", ends=ENDS):
    return M.invite_created(store, user_id=user_id, token_sha256=_token(word), created_by="admin", expires_at=ends,
                            now=MADE)


def _redeem(store, word, account, now="2026-12-17T09:00:00Z"):
    return M.invite_redeem(store, token_sha256=_token(word), account=account, now=now)


def _tie(store, user_id="lan"):
    tie = M.live_binding(store, user_id)
    return (tie["account"], tie["binding_id"]) if tie else None


def test_an_invite_ties_the_email_the_person_signed_in_with(store):
    invite = _invite(store, "first")
    tied = _redeem(store, "first", " Lan@Example.com ")
    assert tied["invite_id"] == invite and tied["user_id"] == "lan" and tied["previous_account"] is None
    assert M.live_tie_of_account(store, "lan@example.com") == {"user_id": "lan", "binding_id": tied["binding_id"]}
    assert [tie["bound_by"] for tie in M.live_ties(store)] == [f"invite {invite}"]
    with store.connect() as conn:
        row = dict(conn.execute("SELECT * FROM mcp_user_invites").fetchone())
    assert (row["redeemed_account"], row["binding_id"]) == ("lan@example.com", tied["binding_id"])
    assert row["token_sha256"] == _token("first") and "first" not in str(row.values()), "never the token itself"


def test_an_invite_ties_once(store):
    _invite(store, "first")
    _redeem(store, "first", "lan@example.com")
    with pytest.raises(M.McpInviteRefused) as refused:
        _redeem(store, "first", "someone@example.com")
    assert refused.value.reason == "redeemed" and _tie(store)[0] == "lan@example.com"


def _written(store):
    """Everything a redemption could write: the invites, the ties, the changes."""
    with store.connect() as conn:
        return [[dict(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()]
                for table in ("mcp_user_invites", "mcp_user_accounts", "mcp_user_changes")]


def test_whoever_redeemed_an_invite_is_told_the_same_yes_again_and_nothing_is_written(store):
    _invite(store, "first")
    first = _redeem(store, "first", "lan@example.com")
    before = _written(store)

    assert _redeem(store, "first", " LAN@example.com ", now="2026-12-17T10:00:00Z") == first

    assert _written(store) == before


def test_the_yes_is_said_again_to_an_admin_whose_invite_confirmed_their_tie(store):
    M.tie_account(store, "minh", "minh@example.com", by="admin", now=MADE)
    _invite(store, "admins", user_id="minh")
    ask = {"token_sha256": _token("admins"), "account": "minh@example.com", "keep_tie": True}
    first = M.invite_redeem(store, now="2026-12-17T09:00:00Z", **ask)
    before = _written(store)

    assert M.invite_redeem(store, now="2026-12-17T09:05:00Z", **ask) == first
    assert _written(store) == before


def _switched_off(store):
    M.user_upsert(store, {**_user("lan"), "active": False}, by="admin")


def _removed_and_brought_back(store):
    M.user_remove(store, "lan", by="admin")
    M.user_upsert(store, _user("lan"), by="admin")
    M.tie_account(store, "lan", "lan@example.com", by="admin")


def _redeemed_another(store):
    _invite(store, "second")
    _redeem(store, "second", "lan@example.com")


@pytest.mark.parametrize("ended, reason", [
    (lambda store: M.account_untie(store, "lan", by="admin"), "redeemed"),
    (_redeemed_another, "redeemed"),
    (lambda store: M.user_remove(store, "lan", by="admin"), "redeemed"),
    (_removed_and_brought_back, "redeemed"),
    (_switched_off, "user_off"),
], ids=["the tie was ended", "the email was tied again by another invite", "the user was removed",
        "the user was removed, brought back and tied to the same email", "the user was switched off"])
def test_the_yes_is_not_said_again_once_what_it_said_has_ended(store, ended, reason):
    _invite(store, "first")
    _redeem(store, "first", "lan@example.com")
    ended(store)
    before = _written(store)

    with pytest.raises(M.McpInviteRefused) as refused:
        _redeem(store, "first", "lan@example.com", now="2026-12-17T10:00:00Z")

    assert refused.value.reason == reason and _written(store) == before
    assert _token("first") not in [invite["token_sha256"] for invite in M.taken_invites(store)]


def test_the_yes_is_not_said_again_past_the_invites_end(store):
    _invite(store, "first")
    _redeem(store, "first", "lan@example.com")
    with pytest.raises(M.McpInviteRefused) as refused:
        _redeem(store, "first", "lan@example.com", now=ENDS)
    assert refused.value.reason == "expired" and _tie(store)[0] == "lan@example.com"


@pytest.mark.parametrize("make, reason", [
    (lambda store: None, "unknown"),
    (lambda store: M.invite_revoke(store, _invite(store, "word"), by="admin"), "revoked"),
    (lambda store: _invite(store, "word", ends="2026-12-17T08:30:00Z"), "expired"),
    # A removed user's open invites are revoked with it.
    (lambda store: (_invite(store, "word"), M.user_remove(store, "lan", by="admin")), "revoked"),
    (lambda store: (_invite(store, "word"), M.tie_account(store, "minh", "lan@example.com", by="admin")),
     "account_taken"),
])
def test_each_refused_redemption_writes_nothing(store, make, reason):
    make(store)
    ties_before = M.live_ties(store)
    with pytest.raises(M.McpInviteRefused) as refused:
        _redeem(store, "word", "lan@example.com")
    assert refused.value.reason == reason
    assert M.live_ties(store) == ties_before
    with store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM mcp_user_invites WHERE redeemed_at IS NOT NULL"
                            ).fetchone()["n"] == 0


def test_an_invite_made_for_one_email_opens_for_that_email_only_and_stays_open_for_it(store):
    """2.7.0.36 (the operator, 2026-12-22: *knowing the email before is fine too*): the link in another's hands ties
    nobody, says not whom it was made for, and still opens for the person it was made for."""
    M.invite_created(store, user_id="lan", token_sha256=_token("hers"), created_by="admin", expires_at=ENDS,
                     expected_account=" Lan@Example.com ", now=MADE)

    with pytest.raises(M.McpInviteRefused) as refused:
        _redeem(store, "hers", "someone@example.com")
    assert refused.value.reason == "other_email" and "lan@example.com" not in str(refused.value)
    assert _tie(store) is None and M.live_tie_of_account(store, "someone@example.com") is None
    [listed] = M.invites_listed(store, now="2026-12-17T09:00:00Z")
    assert (listed["state"], listed["expected_account"]) == ("open", "lan@example.com")

    _redeem(store, "hers", "LAN@example.com")
    assert _tie(store)[0] == "lan@example.com"


def test_an_invite_stated_for_an_empty_email_is_not_made(store):
    with pytest.raises(ValueError, match="states that email"):
        M.invite_created(store, user_id="lan", token_sha256=_token("x"), created_by="admin", expires_at=ENDS,
                         expected_account=" ", now=MADE)
    assert M.invites_listed(store) == []


def test_making_ending_or_revoking_an_invite_leaves_the_live_tie(store):
    _invite(store, "first")
    _redeem(store, "first", "lan@example.com")
    tie = _tie(store)
    second = _invite(store, "second")
    assert _tie(store) == tie, "a second invite leaves the tie"
    M.invite_revoke(store, second, by="admin")
    assert _tie(store) == tie, "a revoked invite leaves the tie"
    _invite(store, "third", ends="2026-12-17T08:30:00Z")
    with pytest.raises(M.McpInviteRefused):
        _redeem(store, "third", "lan@other.example.com")
    assert _tie(store) == tie, "an invite that ended, refused, leaves the tie"


def test_a_redeemed_invite_ends_the_tie_before_it_and_opens_the_new_one(store):
    _invite(store, "first")
    old = _redeem(store, "first", "lan@example.com")
    invite = _invite(store, "second")
    new = _redeem(store, "second", "lan@work.example.com", now="2026-12-17T10:00:00Z")
    assert new["previous_account"] == "lan@example.com" and new["binding_id"] != old["binding_id"]
    with store.connect() as conn:
        ended = dict(conn.execute("SELECT * FROM mcp_user_accounts WHERE binding_id = ?",
                                  (old["binding_id"],)).fetchone())
    assert ended["unbound_by"] == f"invite {invite}" and ended["unbound_at"].startswith("2026-12-17T10:00")
    assert _tie(store) == ("lan@work.example.com", new["binding_id"])


def test_an_explicit_untie_ends_the_tie_and_says_which_email(store):
    _invite(store, "first")
    _redeem(store, "first", "lan@example.com")
    untied = M.account_untie(store, "lan", by="admin")
    assert (untied["user_id"], untied["account"]) == ("lan", "lan@example.com") and _tie(store) is None
    with pytest.raises(M.McpUsersRefused) as refused:
        M.account_untie(store, "lan", by="admin")
    assert refused.value.reason == "not_tied"


def test_a_redeemed_invite_cannot_be_revoked_and_a_revoked_one_not_twice(store):
    _invite(store, "first")
    redeemed = _redeem(store, "first", "lan@example.com")["invite_id"]
    with pytest.raises(M.McpInviteRefused, match="cannot be revoked"):
        M.invite_revoke(store, redeemed, by="admin")
    other = _invite(store, "second")
    M.invite_revoke(store, other, by="admin")
    with pytest.raises(M.McpInviteRefused, match="already"):
        M.invite_revoke(store, other, by="admin")


def test_an_invite_is_kept_by_its_hash_and_made_only_for_a_user(store):
    with pytest.raises(ValueError, match="SHA-256"):
        M.invite_created(store, user_id="lan", token_sha256="the-token-itself", created_by="admin", expires_at=ENDS,
                         now=MADE)
    with pytest.raises(M.McpInviteRefused):
        _invite(store, "x", user_id="nobody")
    _invite(store, "same")
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        _invite(store, "same", user_id="minh")


def test_the_store_holds_an_invite_to_one_time_by_itself(store):
    invite = _invite(store, "first")
    with store.connect() as conn:
        with pytest.raises(sqlite3.IntegrityError, match="ck_mcp_user_invites_redeemed"):
            conn.execute("UPDATE mcp_user_invites SET redeemed_at = ? WHERE invite_id = ?", (MADE, invite))
    tied = _redeem(store, "first", "lan@example.com")
    with store.connect() as conn:
        with pytest.raises(sqlite3.IntegrityError, match="ck_mcp_user_invites_once"):
            conn.execute("UPDATE mcp_user_invites SET revoked_at = ?, revoked_by = 'x' WHERE invite_id = ?",
                         (MADE, invite))
    assert tied["binding_id"]
    assert [change["action"] for change in M.user_changes(store, object="invite", object_id=invite)] == [
        "redeem", "create"]
