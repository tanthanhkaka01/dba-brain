"""A tie calls only from the apps it lists - by client_id, never by the name an app gives itself (ORD 568, 2.90.07).

The operator, 2026-12-19: an app registers itself at dbabrain.dev's ``/register`` and names itself, so a stranger's app
can call itself "Claude" and pass ``allowed_apps``. Its client_id is dbabrain.dev's, signed into each pass, and cannot
be chosen - so the node holds each tie to the client_ids it allowed: the first app a tie's keys come from is listed by
the node itself, any other waits for the admin (``client-allow``), and a revoked app ends its live keys.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from dbabrain.db import mcp_requests as M
from dbabrain.db.store import DbaBrainStore

DAYS_14 = 1209600
ISSUED = datetime(2026, 12, 1, 8, 0, 0, tzinfo=timezone.utc)
#: The tie is made before the keys are issued: a key issued before its tie never opens it (2.6.0.3).
TIED = ISSUED - timedelta(days=1)


def _user(user_id):
    return {"user_id": user_id, "level": 50, "roles": [], "grants": [], "allowed_apps": ["Claude"],
            "tunnel_key_seconds": None, "active": True, "added_by": "owner", "note": f"{user_id} for a test"}


@pytest.fixture
def store(tmp_path):
    store = DbaBrainStore(tmp_path / "store.sqlite")
    store.initialize()
    M.user_upsert(store, _user("lan"), by="admin")
    M.tie_account(store, "lan", "lan@example.com", by="admin", now=TIED)
    return store


def _seen(store, key_id, *, client, at=ISSUED, issued=ISSUED, name="Claude"):
    return M.key_seen(store, user_id="lan", account="lan@example.com", key_id=key_id, oauth_client_id=client,
                      issued_at=issued, expires_at=issued + timedelta(seconds=DAYS_14), lifetime_seconds=DAYS_14,
                      clock_slack_seconds=300, now=at, oauth_client_name=name)


def _apps(store):
    return {app["oauth_client_id"]: app for app in M.clients_of(store, "lan")["apps"]}


def test_the_first_app_of_a_tie_is_listed_by_the_node(store):
    assert _seen(store, "k1", client="client-claude") == M.KEY_OK
    app = _apps(store)["client-claude"]
    assert (app["allowed_by"], app["oauth_client_name"], app["revoked_at"]) == (M.FIRST_APP_BY, "Claude", None)
    assert _seen(store, "k1", client="client-claude", at=ISSUED + timedelta(days=1)) == M.KEY_OK


def test_another_app_with_the_same_name_is_refused_and_records_no_key(store):
    assert _seen(store, "k1", client="client-claude") == M.KEY_OK
    assert _seen(store, "fake", client="client-stranger", name="Claude") == M.KEY_CLIENT_NOT_ALLOWED
    with store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM mcp_user_keys WHERE key_id = 'fake'").fetchone()["n"] == 0
    assert set(_apps(store)) == {"client-claude"}, "a refused app is never listed by the node"
    assert _seen(store, "k1", client="client-claude", at=ISSUED + timedelta(hours=1)) == M.KEY_OK, \
        "the allowed app's key is not ended by the refused one"


def test_the_admin_allows_a_second_app_and_revokes_it(store):
    assert _seen(store, "k1", client="client-claude") == M.KEY_OK
    allowed = M.client_allow(store, "lan", "client-code", by="admin")
    assert allowed["was"] == "new"
    assert M.client_allow(store, "lan", "client-code", by="admin")["was"] == "allowed"
    assert _seen(store, "code-1", client="client-code", name="Claude Code") == M.KEY_OK
    revoked = M.client_revoke(store, "lan", "client-code", by="admin")
    assert revoked["keys_revoked"] == 1
    assert _seen(store, "code-1", client="client-code", at=ISSUED + timedelta(minutes=1)) == M.KEY_CLIENT_NOT_ALLOWED
    assert _seen(store, "code-2", client="client-code", at=ISSUED + timedelta(minutes=2)) == M.KEY_CLIENT_NOT_ALLOWED
    assert _seen(store, "k1", client="client-claude", at=ISSUED + timedelta(minutes=3)) == M.KEY_OK
    assert M.client_allow(store, "lan", "client-code", by="admin")["was"] == "revoked"
    later = ISSUED + timedelta(hours=1)
    assert _seen(store, "code-3", client="client-code", at=later, issued=later) == M.KEY_OK
    with pytest.raises(M.McpUsersRefused, match="no live app"):
        M.client_revoke(store, "lan", "client-unknown", by="admin")
    with store.connect() as conn:
        actions = [row["action"] for row in conn.execute(
            "SELECT action FROM mcp_user_changes WHERE object = 'tie' AND action LIKE 'client-%' ORDER BY changed_at")]
    assert actions.count("client-allow") == 3 and actions.count("client-revoke") == 1


def test_a_tie_whose_keys_came_before_the_table_keeps_their_apps(store):
    assert _seen(store, "old-web", client="client-web") == M.KEY_OK
    with store.connect() as conn:
        # A store from before 2.90.07: keys, and no app listed for their tie.
        conn.execute("DELETE FROM mcp_user_clients")
        conn.execute("INSERT INTO mcp_user_keys (key_id, binding_id, oauth_client_id, issued_at, lifetime_seconds, "
                     "expires_at, first_seen_at) SELECT 'old-code', binding_id, 'client-code', issued_at, "
                     "lifetime_seconds, expires_at, first_seen_at FROM mcp_user_keys WHERE key_id = 'old-web'")
    assert _seen(store, "stranger", client="client-stranger") == M.KEY_CLIENT_NOT_ALLOWED
    apps = _apps(store)
    assert set(apps) == {"client-web", "client-code"}
    assert {app["allowed_by"] for app in apps.values()} == {M.EARLIER_KEYS_BY}
    assert _seen(store, "old-code", client="client-code") == M.KEY_OK


def test_a_new_tie_starts_with_no_app(store):
    assert _seen(store, "k1", client="client-claude") == M.KEY_OK
    M.account_untie(store, "lan", by="admin")
    tied_again = ISSUED + timedelta(hours=1)
    M.tie_account(store, "lan", "lan@example.com", by="admin", now=tied_again)
    later = tied_again + timedelta(hours=1)
    assert _seen(store, "k2", client="client-readded", at=later, issued=later) == M.KEY_OK, \
        "a connector added again after a new tie"
    assert set(_apps(store)) == {"client-readded"}


def test_client_list_shows_the_client_ids_refused_lately(store):
    M.unknown_account_frame(store, account="lan@example.com", request_json={}, verdict=M.KEY_CLIENT_NOT_ALLOWED,
                            oauth_client_id="client-stranger", oauth_client_name="Claude",
                            detail="lan: read-store refused", host_name="node-a")
    listed = M.clients_of(store, "lan")
    assert [(row["oauth_client_id"], row["oauth_client_name"]) for row in listed["refused_lately"]] == [
        ("client-stranger", "Claude")]


def test_an_app_is_a_ties_and_revoked_whole(store):
    with store.connect() as conn:
        binding = conn.execute("SELECT binding_id FROM mcp_user_accounts").fetchone()["binding_id"]
        with pytest.raises(sqlite3.IntegrityError, match="ck_mcp_user_clients_revoked"):
            conn.execute("INSERT INTO mcp_user_clients (binding_id, oauth_client_id, allowed_at, allowed_by, "
                         "revoked_at) VALUES (?, 'x', ?, 'admin', ?)", (binding, ISSUED.isoformat(), ISSUED.isoformat()))
    with pytest.raises(M.McpUsersRefused, match="tied to no email"):
        M.client_allow(store, "nobody", "client-x", by="admin")
