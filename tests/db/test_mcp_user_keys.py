"""A tunnel key lives its user's seconds from its issue, never longer - and is only ever replaced (UC-441, 2.3.0.1).

The operator, 2026-12-17: *the tunnel key lasts 14 days by default, is never renewed, only rotated*, and *its
lifetime must hold both on the running dbabrain node and in Cloudflare*. So the node counts for itself: a key past
its user's lifetime is refused even while the Worker still takes it, and a key the Worker stated longer than that
(set wrong, or taken) does not lengthen anything on the node. One live key per user and app (2.6a): Claude Code
signing in must not end the key claude.ai holds. Every key a request names is a row here, so a refused request
can still say which key it came with.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from dbabrain.db import mcp_requests as M
from dbabrain.db.store import DbaBrainStore

DAYS_14 = 1209600
ISSUED = datetime(2026, 12, 1, 8, 0, 0, tzinfo=timezone.utc)
TIED = ISSUED - timedelta(days=1)
#: The node's pass_clock_slack_seconds as shipped: how far its clock may be from dbabrain.dev's.
SLACK = 300


def _user(user_id, seconds=None):
    return {"user_id": user_id, "level": 50, "roles": [], "grants": [], "allowed_apps": ["claude.ai", "Claude Code"],
            "tunnel_key_seconds": seconds, "active": True, "added_by": "owner", "note": f"{user_id} for a test"}


@pytest.fixture
def store(tmp_path):
    store = DbaBrainStore(tmp_path / "store.sqlite")
    store.initialize()
    for user_id in ("lan", "minh"):
        M.user_upsert(store, _user(user_id), by="admin")
        M.tie_account(store, user_id, f"{user_id}@example.com", by="admin", now=TIED)
    return store


def _seen(store, key_id, *, at, issued=ISSUED, lifetime=DAYS_14, ends=None, app="claude.ai", user_id="lan"):
    return M.key_seen(store, user_id=user_id, account=f"{user_id.upper()}@example.com", key_id=key_id,
                      oauth_client_id=app, issued_at=issued,
                      expires_at=ends or issued + timedelta(seconds=lifetime), lifetime_seconds=lifetime,
                      clock_slack_seconds=SLACK, now=at)


def _key(store, key_id):
    with store.connect() as conn:
        return dict(conn.execute("SELECT * FROM mcp_user_keys WHERE key_id = ?", (key_id,)).fetchone())


def test_a_live_key_runs(store):
    assert _seen(store, "k1", at=ISSUED + timedelta(days=3)) == M.KEY_OK
    request_id = M.request_received(store, user_id="lan", account="lan@example.com", via="relay",
                                    security_level="account", tool_sent="read-store", request_json={}, key_id="k1")
    with store.connect() as conn:
        assert conn.execute("SELECT key_id FROM mcp_requests WHERE request_id = ?",
                            (request_id,)).fetchone()["key_id"] == "k1"
    assert _key(store, "k1")["lifetime_seconds"] == DAYS_14


def test_the_node_refuses_a_key_past_its_lifetime(store):
    assert _seen(store, "k1", at=ISSUED + timedelta(days=1)) == M.KEY_OK
    assert _seen(store, "k1", at=ISSUED + timedelta(seconds=DAYS_14 + 1)) == M.KEY_EXPIRED
    assert (_key(store, "k1")["ended_why"], _seen(store, "k1", at=ISSUED + timedelta(days=2))) == (
        "expired", M.KEY_EXPIRED), "an ended key stays ended, whatever a clock says later"


def test_a_user_may_be_given_another_lifetime_in_seconds(store):
    three_days = 259200
    assert _seen(store, "k3", at=ISSUED, lifetime=three_days) == M.KEY_OK
    assert _seen(store, "k3", at=ISSUED + timedelta(seconds=three_days - 1), lifetime=three_days) == M.KEY_OK
    assert _seen(store, "k3", at=ISSUED + timedelta(seconds=three_days), lifetime=three_days) == M.KEY_EXPIRED
    year = 31536000
    assert _seen(store, "k365", at=ISSUED + timedelta(days=364), lifetime=year, user_id="minh") == M.KEY_OK
    assert _key(store, "k365")["expires_at"].startswith("2027-12-01T08:00:00")


def test_a_lifetime_shortened_later_shortens_a_key_already_seen(store):
    assert _seen(store, "k1", at=ISSUED) == M.KEY_OK
    assert _seen(store, "k1", at=ISSUED + timedelta(days=4), lifetime=259200) == M.KEY_EXPIRED


def test_a_key_stated_longer_than_the_nodes_days_is_refused(store):
    ends = ISSUED + timedelta(days=30)
    assert _seen(store, "long", at=ISSUED + timedelta(hours=1), ends=ends) == M.KEY_TOO_LONG
    key = _key(store, "long")
    assert (key["ended_why"], key["ended_at"] is not None) == ("too_long", True), "recorded, and never live"
    assert _seen(store, "long", at=ISSUED + timedelta(hours=2), ends=ends) == M.KEY_TOO_LONG
    with store.connect() as conn:
        with pytest.raises(sqlite3.IntegrityError, match="ck_mcp_user_keys_lifetime"):
            conn.execute("UPDATE mcp_user_keys SET ended_at = NULL, ended_why = NULL WHERE key_id = 'long'")


def test_a_new_key_ends_the_one_before(store):
    assert _seen(store, "old", at=ISSUED) == M.KEY_OK
    later = ISSUED + timedelta(days=1)
    assert _seen(store, "new", at=later, issued=later) == M.KEY_OK
    assert _key(store, "old")["ended_why"] == "rotated"
    assert _seen(store, "old", at=later + timedelta(minutes=1)) == M.KEY_ENDED


def test_an_older_key_first_seen_after_a_newer_one_is_never_live(store):
    later = ISSUED + timedelta(days=1)
    assert _seen(store, "new", at=later, issued=later) == M.KEY_OK
    assert _seen(store, "old", at=later + timedelta(minutes=1)) == M.KEY_ENDED
    assert _key(store, "new")["ended_at"] is None


def test_one_live_key_per_user_and_app(store):
    assert _seen(store, "web-1", at=ISSUED) == M.KEY_OK
    # A second app of one tie is the admin's to allow (ORD 568, tests/db/test_mcp_user_clients.py).
    M.client_allow(store, "lan", "Claude Code", by="admin")
    assert _seen(store, "code-1", at=ISSUED, app="Claude Code") == M.KEY_OK
    later = ISSUED + timedelta(days=1)
    assert _seen(store, "web-2", at=later, issued=later) == M.KEY_OK
    assert (_key(store, "web-1")["ended_why"], _key(store, "code-1")["ended_at"]) == ("rotated", None)
    with store.connect() as conn:
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            conn.execute("UPDATE mcp_user_keys SET ended_at = NULL, ended_why = NULL WHERE key_id = 'web-1'")


def test_a_key_of_another_user_or_app_is_unknown(store):
    assert _seen(store, "k1", at=ISSUED) == M.KEY_OK
    assert _seen(store, "k1", at=ISSUED, user_id="minh") == M.KEY_UNKNOWN
    assert _seen(store, "k1", at=ISSUED, app="Claude Code") == M.KEY_UNKNOWN
    assert M.key_seen(store, user_id="lan", account="minh@example.com", key_id="k9", oauth_client_id="claude.ai",
                      issued_at=ISSUED, expires_at=ISSUED + timedelta(days=1), lifetime_seconds=DAYS_14,
                      clock_slack_seconds=SLACK, now=ISSUED) == M.KEY_UNKNOWN, "the account the pass names must be the user's tie"


def test_untying_a_user_revokes_its_live_keys(store):
    assert _seen(store, "k1", at=ISSUED) == M.KEY_OK
    assert M.account_untie(store, "lan", by="admin")["keys_revoked"] == 1
    assert _key(store, "k1")["ended_why"] == "revoked"
