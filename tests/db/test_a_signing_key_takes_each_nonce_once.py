"""A signing key takes each nonce once, for its own user and its own tools - and a key once held is never taken again.

The operator, 2026-12-14 (translated): *a call gets an increasing nonce and is signed; a nonce below the stored one is
refused, like a blockchain*. A signature alone does not stop a replay: whoever relays a signed call holds a copy that is
valid for ever, so what keeps ``delete-files`` from running twice is the node's own memory of the last nonce. That memory
is held here at its weak points: the same call twice at the same instant, a key added again (its nonce would start over),
a key of somebody else, a user removed whose machines still hold their keys, and a store that fails half way.

And the operator, 2026-12-22 (translated): *these tables are never deleted from, only updated - a key expired or rotated:
update its status and insert the new key*. A deleted row would take the last nonce and the proof of every past call with
it, so an ended key keeps its row, says how it ended, and never goes live again.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from dbabrain.db import backend
from dbabrain.lib.config import ARCHIVED_TABLES
from dbabrain.db import mcp_requests as M
from dbabrain.db import mcp_signing as K
from dbabrain.db.store import DbaBrainStore
from dbabrain.db.store_base import SCHEMA_VERSION
from dbabrain.db.store_schema import mcp_schema_sql
from dbabrain.lib import signed_intent as S

NODE = "node-of-the-test"
NOW = datetime(2026, 12, 22, 3, 0, 0, tzinfo=timezone.utc)
LATER = NOW + timedelta(days=30)
DBABRAIN = Path(__file__).resolve().parents[2] / "dbabrain"
TABLES = ("mcp_signing_keys", "mcp_request_signatures")
ONLY_BACKUPS = {"function_call": {"method_names": ["run-backup", "run-cmd"]}}


def _user(user_id):
    return {"user_id": user_id, "level": 80, "roles": [], "grants": [], "allowed_apps": ["Claude"],
            "tunnel_key_seconds": None, "active": True, "added_by": "owner", "note": f"{user_id} for a test"}


@pytest.fixture
def store(tmp_path):
    store = DbaBrainStore(tmp_path / "store.sqlite")
    store.initialize()
    for user_id in ("lan", "minh"):
        # On the test's clock: at the machine's own, the user's row is newer than the key's once NOW has passed.
        M.user_upsert(store, _user(user_id), by="admin", now=NOW - timedelta(days=2))
        M.tie_account(store, user_id, f"{user_id}@example.com", by="admin", now=NOW - timedelta(days=2))
    return store


@pytest.fixture
def pair():
    return S.new_key_pair()


def _add(store, public_key, *, user_id="lan", permission="full_access", label="the PC", expires_at=None,
         **extra):
    return K.signing_key_add(store, user_id=user_id, public_key=public_key, label=label, permission=permission,
                             expires_at=expires_at, by="admin", **{"now": NOW - timedelta(days=1), **extra})


def _asked(store, user_id="lan", tool="run-cmd"):
    return M.request_received(store, user_id=user_id, account=f"{user_id}@example.com", via="local",
                              security_level="signed", tool_sent=tool, request_json={}, host_name="node-a")


def _call(private_key, nonce, *, user_id="lan", tool="run-cmd"):
    return S.opened(S.sign_call(private_key, signer_id=user_id, node_id=NODE, deadline=NOW + timedelta(seconds=60),
                                nonce=nonce, tool=tool, arguments={"request": {"command": "whoami"}}))


def _take(store, private_key, nonce, *, user_id="lan", tool="run-cmd", request_id=None, now=NOW):
    return K.take_nonce(store, request_id=request_id or _asked(store, user_id, tool), user_id=user_id, tool=tool,
                        call=_call(private_key, nonce, user_id=user_id, tool=tool), now=now)


def _rows(store, sql, *params):
    with store.connect() as conn:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]


# --------------------------------------------------------------------------- #
# The nonce
# --------------------------------------------------------------------------- #
def test_a_taken_nonce_is_kept_with_what_was_signed(store, pair):
    private, public = pair
    key = _add(store, public)
    request_id, call = _asked(store), _call(private, 1766372400000000)

    answer = K.take_nonce(store, request_id=request_id, user_id="lan", tool="run-cmd", call=call, now=NOW)

    assert answer == {"signing_key_id": key["signing_key_id"], "label": "the PC", "nonce": 1766372400000000}
    (row,) = _rows(store, "SELECT * FROM mcp_request_signatures")
    assert (row["request_id"], row["signing_key_id"], row["nonce"]) == (
        request_id, key["signing_key_id"], 1766372400000000)
    assert (row["payload_sha256"], row["signature"]) == (call.payload_sha256, call.signature)
    assert row["deadline"].startswith("2026-12-22T03:01:00")
    (listed,) = K.signing_keys_listed(store)
    assert listed["last_nonce"] == 1766372400000000 and listed["last_used_at"].startswith("2026-12-22T03:00:00")


@pytest.mark.parametrize("again", [100, 99, 1], ids=["the same call again", "one below", "far below"])
def test_a_nonce_not_above_the_last_one_is_refused_and_writes_nothing(store, pair, again):
    private, public = pair
    _add(store, public)
    _take(store, private, 100)

    with pytest.raises(S.SignatureRefused, match="not above the last one taken") as refused:
        _take(store, private, again)

    assert refused.value.verdict == S.NONCE
    assert [row["nonce"] for row in _rows(store, "SELECT nonce FROM mcp_request_signatures")] == [100]
    assert K.signing_keys_listed(store)[0]["last_nonce"] == 100
    assert _take(store, private, 101)["nonce"] == 101, "a refused nonce moves nothing"


def test_the_largest_nonce_is_kept_whole(store, pair):
    private, public = pair
    _add(store, public)
    _take(store, private, S.MAX_NONCE)
    assert K.signing_keys_listed(store)[0]["last_nonce"] == 2**63 - 1


def test_each_key_counts_its_own_nonces(store, pair):
    private, public = pair
    laptop_private, laptop_public = S.new_key_pair()
    _add(store, public)
    _add(store, laptop_public, label="the laptop")
    _take(store, private, 500)
    assert _take(store, laptop_private, 3)["label"] == "the laptop"


def test_of_two_calls_with_one_nonce_at_the_same_moment_one_runs(store, pair):
    """The check is the UPDATE's own row count: a read followed by a write would let both through."""
    private, public = pair
    _add(store, public)
    call, requests = _call(private, 7), [_asked(store) for _ in range(8)]
    start, taken, refused = threading.Barrier(len(requests)), [], []

    def take(request_id):
        start.wait()
        try:
            taken.append(K.take_nonce(store, request_id=request_id, user_id="lan", tool="run-cmd", call=call))
        except Exception as exc:  # noqa: BLE001 - what each thread met is asserted below
            refused.append(exc)

    threads = [threading.Thread(target=take, args=(request_id,)) for request_id in requests]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(taken) == 1 and [getattr(exc, "verdict", repr(exc)) for exc in refused] == [S.NONCE] * 7
    assert len(_rows(store, "SELECT * FROM mcp_request_signatures")) == 1


class _BetweenReadAndWrite:
    """The store, with ``act`` done just before the statement that starts with ``before`` - by default another
    connection's change, after the key is read and before its nonce is moved."""

    def __init__(self, store, act, before="UPDATE mcp_signing_keys SET last_nonce"):
        self.store, self.act, self.before = store, act, before

    def initialize(self):
        self.store.initialize()

    def connect(self):
        conn, act, before = self.store.connect(), self.act, self.before

        class Watched:
            def __enter__(self):
                conn.__enter__()
                return self

            def __exit__(self, *exc):
                return conn.__exit__(*exc)

            def execute(self, sql, params=()):
                if sql.startswith(before):
                    act()
                return conn.execute(sql, params)

        return Watched()


def test_a_key_revoked_or_used_between_the_read_and_the_write_runs_nothing(store, pair):
    private, public = pair
    key = _add(store, public)
    request_id = _asked(store)
    used = _BetweenReadAndWrite(store, lambda: _take(store, private, 9))
    with pytest.raises(S.SignatureRefused) as refused:
        _take(used, private, 9, request_id=request_id)
    assert refused.value.verdict == S.NONCE

    ended = _BetweenReadAndWrite(store, lambda: K.signing_key_revoke(store, key["signing_key_id"], by="admin"))
    with pytest.raises(S.SignatureRefused) as refused:
        _take(ended, private, 10, request_id=request_id)
    assert refused.value.verdict == S.KEY_REVOKED
    assert [row["nonce"] for row in _rows(store, "SELECT nonce FROM mcp_request_signatures")] == [9]


def test_a_store_that_fails_is_not_a_taken_nonce(store, pair):
    """The error goes up, so the caller refuses the call - and the nonce is not half spent."""
    private, public = pair
    _add(store, public)
    with pytest.raises(sqlite3.IntegrityError):
        _take(store, private, 5, request_id=str(uuid.uuid4()))  # a request this node never stored
    (key,) = K.signing_keys_listed(store)
    assert (key["last_nonce"], key["last_used_at"]) == (0, None)


# --------------------------------------------------------------------------- #
# Whose key, and what it may run
# --------------------------------------------------------------------------- #
def test_a_key_of_nobody_and_a_key_of_somebody_else_are_refused_in_the_same_words(store, pair):
    private, public = pair
    with pytest.raises(S.SignatureRefused) as nobody:
        _take(store, private, 1)
    _add(store, public, user_id="minh")
    with pytest.raises(S.SignatureRefused) as another:
        _take(store, private, 1)
    assert nobody.value.verdict == another.value.verdict == S.KEY_UNKNOWN
    assert str(nobody.value) == str(another.value) and "minh" not in str(another.value)
    assert _take(store, private, 1, user_id="minh")["nonce"] == 1, "the refused call spent nothing of minh's key"


def test_a_revoked_key_runs_nothing(store, pair):
    private, public = pair
    key = _add(store, public)
    _take(store, private, 1)
    revoked = K.signing_key_revoke(store, key["signing_key_id"], by="admin", now=NOW)
    assert revoked == {name: key[name] for name in ("signing_key_id", "user_id", "public_key", "fingerprint", "label")}
    with pytest.raises(S.SignatureRefused) as refused:
        _take(store, private, 2)
    assert refused.value.verdict == S.KEY_REVOKED
    (listed,) = K.signing_keys_listed(store, user_id="lan")
    assert (listed["status"], listed["ended_by"], listed["last_nonce"]) == ("revoked", "admin", 1)
    assert listed["ended_at"].startswith("2026-12-22T03:00:00") and listed["ended_why"]
    for key_id, reason in ((key["signing_key_id"], "revoked"), ("no-such-key", "unknown")):
        with pytest.raises(M.McpUsersRefused) as again:
            K.signing_key_revoke(store, key_id, by="admin")
        assert again.value.reason == reason


def test_a_function_call_key_runs_only_the_tools_it_names(store, pair):
    private, public = pair
    _add(store, public, permission=ONLY_BACKUPS)
    assert _take(store, private, 1, tool="run-backup")["nonce"] == 1
    with pytest.raises(S.SignatureRefused, match="delete-files") as refused:
        _take(store, private, 2, tool="delete-files")
    assert refused.value.verdict == S.KEY_PERMISSION
    assert K.signing_keys_listed(store)[0]["last_nonce"] == 1
    assert K.signing_keys_listed(store)[0]["permission"] == ONLY_BACKUPS


# --------------------------------------------------------------------------- #
# Adding a key
# --------------------------------------------------------------------------- #
def test_a_key_is_kept_with_its_fingerprint_and_the_change_is_recorded(store, pair):
    _private, public = pair
    version = M.users_version(store)

    key = _add(store, f"  {public}\n", label=" the PC ", now=None)

    assert {name: key[name] for name in key if name != "signing_key_id"} == {
        "user_id": "lan", "public_key": public, "fingerprint": S.fingerprint(public), "label": "the PC",
        "permission": "full_access", "expires_at": None}
    (listed,) = K.signing_keys_listed(store)
    assert (listed["last_nonce"], listed["last_used_at"], listed["status"], listed["added_by"]) == (
        0, None, "live", "admin")
    assert [listed[name] for name in ("expires_at", "ended_at", "ended_by", "ended_why", "replaced_by")] == [None] * 5
    assert K.signing_keys_listed(store, user_id="minh") == []
    (change,) = M.user_changes(store, object="user", object_id="lan", limit=1)
    assert (change["action"], change["after"]["fingerprint"]) == ("signing-key-add", key["fingerprint"])
    K.signing_key_revoke(store, key["signing_key_id"], by="admin")
    assert M.users_version(store) == version + 2


def test_a_public_key_ever_held_is_never_taken_again(store, pair):
    """Added anew it would start at nonce 0, and every call it ever signed would pass once more."""
    _private, public = pair
    key = _add(store, public)
    for state in ("live", "revoked"):
        for user_id in ("lan", "minh"):
            with pytest.raises(M.McpUsersRefused, match="held this public key before") as refused:
                _add(store, public, user_id=user_id)
            assert refused.value.reason == "key_held", state
        if state == "live":
            K.signing_key_revoke(store, key["signing_key_id"], by="admin")
    assert len(K.signing_keys_listed(store)) == 1


@pytest.mark.parametrize("change, reason, says", [
    ({"user_id": "nobody"}, "unknown", "no user nobody"),
    ({"label": "  "}, "invalid", "label"),
    ({"label": None}, "invalid", "label"),
    ({"public_key": "ed25519:0OIl"}, "invalid", "base58"),
    ({"public_key": None}, "invalid", "the public key"),
    ({"expires_at": "2020-01-01T00:00:00Z"}, "invalid", "passed already"),
    ({"expires_at": "2099-01-01T00:00:00"}, "invalid", "a UTC time"),
    ({"expires_at": "2099-01-01T00:00:00+07:00"}, "invalid", "a UTC time"),
    ({"expires_at": "never"}, "invalid", "a UTC time"),
    ({"expires_at": ""}, "invalid", "a UTC time"),
    ({"expires_at": 4070908800}, "invalid", "a UTC time"),
    ({"expires_at": datetime(2099, 1, 1)}, "invalid", "a UTC time"),
    ({"permission": None}, "invalid", "permission"),
    ({"permission": "FullAccess"}, "invalid", "permission"),
    ({"permission": {"function_call": {"method_names": []}}}, "invalid", "one tool or more"),
    ({"permission": {"function_call": {"method_names": "run-cmd"}}}, "invalid", "permission"),
    ({"permission": {"function_call": {"method_names": [""]}}}, "invalid", "permission"),
    ({"permission": {"function_call": {"method_names": ["run-cmd"], "allowance": 1}}}, "invalid", "permission"),
    ({"permission": {"function_call": {"method_names": ["run-cmd"]}, "full_access": True}}, "invalid", "permission"),
])
def test_a_key_that_cannot_be_kept_is_refused_whole(store, pair, change, reason, says):
    version = M.users_version(store)
    request = {"user_id": "lan", "public_key": pair[1], "label": "the PC", "permission": "full_access",
               "expires_at": None, **change}
    with pytest.raises(M.McpUsersRefused, match=says) as refused:
        K.signing_key_add(store, by="admin", **request)
    assert refused.value.reason == reason
    assert K.signing_keys_listed(store) == [] and M.users_version(store) == version


def test_a_private_key_given_as_the_public_one_is_refused_and_never_repeated(store, pair):
    private, _public = pair
    with pytest.raises(M.McpUsersRefused) as refused:
        _add(store, private)
    assert refused.value.reason == "invalid" and private.split(":", 1)[1] not in str(refused.value)
    assert refused.value.__cause__ is None


def test_a_message_that_cannot_be_queued_takes_the_key_back(store, pair):
    def broken(_answer):
        raise RuntimeError("no text")

    with pytest.raises(RuntimeError):
        _add(store, pair[1], notice=M.Notice(chat_id="c", text_of=broken))
    assert K.signing_keys_listed(store) == []


# --------------------------------------------------------------------------- #
# The user the key is of
# --------------------------------------------------------------------------- #
def test_a_removed_users_keys_are_revoked_with_it_and_stay_so_when_it_comes_back(store, pair):
    """Signature checks ask the key, not the user's row: a key left live would open the node again the day the user is
    added back, from a machine nobody remembers."""
    private, public = pair
    first = _add(store, public)
    K.signing_key_revoke(store, first["signing_key_id"], by="someone earlier")
    laptop_private, laptop_public = S.new_key_pair()
    _add(store, laptop_public, label="the laptop")
    _add(store, S.new_key_pair()[1], user_id="minh")

    removed = M.user_remove(store, "lan", by="admin")

    assert removed["signing_keys_revoked"] == 1, "the one still live"
    assert {(key["user_id"], key["label"]): (key["status"], key["ended_by"]) for key in K.signing_keys_listed(store)} == {
        ("lan", "the PC"): ("revoked", "someone earlier"), ("lan", "the laptop"): ("revoked", "admin"),
        ("minh", "the PC"): ("live", None)}
    with pytest.raises(M.McpUsersRefused) as refused:
        _add(store, S.new_key_pair()[1])
    assert refused.value.reason == "user_deleted"
    M.user_upsert(store, _user("lan"), by="admin")
    M.tie_account(store, "lan", "lan@example.com", by="admin")
    with pytest.raises(S.SignatureRefused) as refused:
        _take(store, laptop_private, 1)
    assert refused.value.verdict == S.KEY_REVOKED


def test_a_user_tied_to_another_email_keeps_its_keys(store, pair):
    private, public = pair
    _add(store, public)
    M.account_untie(store, "lan", by="admin")
    M.tie_account(store, "lan", "lan@work.example.com", by="admin")
    request_id = M.request_received(store, user_id="lan", account="lan@work.example.com", via="local",
                                    security_level="signed", tool_sent="run-cmd", request_json={}, host_name="node-a")
    assert _take(store, private, 1, request_id=request_id)["nonce"] == 1


# --------------------------------------------------------------------------- #
# Expiry and rotation: an UPDATE of the old row, never its end
# --------------------------------------------------------------------------- #
def test_a_key_past_its_expiry_is_refused_and_its_row_says_expired_from_then_on(store, pair):
    """The refusal must not take the row's new status back with it: raised inside the transaction, it would."""
    private, public = pair
    key = _add(store, public, expires_at="2026-12-22T03:00:10Z")
    assert _take(store, private, 1, now=NOW + timedelta(seconds=9))["nonce"] == 1
    assert K.signing_keys_listed(store)[0]["status"] == "live"

    with pytest.raises(S.SignatureRefused) as refused:
        _take(store, private, 2, now=NOW + timedelta(seconds=10))

    assert refused.value.verdict == S.KEY_EXPIRED
    (listed,) = K.signing_keys_listed(store)
    assert (listed["status"], listed["last_nonce"], listed["ended_by"]) == ("expired", 1, K.EXPIRED_BY)
    assert listed["ended_at"].startswith("2026-12-22T03:00:10") and "expires_at" in listed["ended_why"]
    assert M.user_changes(store, object="user", object_id="lan", limit=1)[0]["action"] == "signing-key-expire"
    # The worker's clock steps back a minute a day: an expired key stays expired.
    with pytest.raises(S.SignatureRefused) as refused:
        _take(store, private, 3, now=NOW)
    assert refused.value.verdict == S.KEY_EXPIRED
    with pytest.raises(M.McpUsersRefused) as refused:
        K.signing_key_revoke(store, key["signing_key_id"], by="admin")
    assert refused.value.reason == "expired"


def test_a_rotated_key_gives_its_place_to_the_new_one(store, pair):
    private, public = pair
    old = _add(store, public, permission=ONLY_BACKUPS, label="the laptop")
    _take(store, private, 900)
    new_private, new_public = S.new_key_pair()

    new = K.signing_key_rotate(store, old["signing_key_id"], public_key=new_public, expires_at=LATER, by="admin", now=NOW)

    assert (new["user_id"], new["label"], new["permission"], new["public_key"], new["replaces"],
            new["replaces_fingerprint"]) == ("lan", "the laptop", ONLY_BACKUPS, new_public, old["signing_key_id"],
                                             old["fingerprint"])
    ended, live = K.signing_keys_listed(store)
    assert (ended["status"], ended["replaced_by"], ended["ended_by"], ended["last_nonce"]) == (
        "rotated", new["signing_key_id"], "admin", 900)
    assert (live["status"], live["last_nonce"], live["replaced_by"]) == ("live", 0, None)
    assert live["expires_at"].startswith("2027-01-21T03:00:00")
    assert _take(store, new_private, 1)["signing_key_id"] == new["signing_key_id"]
    with pytest.raises(S.SignatureRefused) as refused:
        _take(store, private, 901)
    assert refused.value.verdict == S.KEY_ROTATED


def test_only_a_live_key_is_rotated_and_never_to_a_key_held_before(store, pair):
    _private, public = pair
    old = _add(store, public)["signing_key_id"]
    fresh = S.new_key_pair()[1]

    def refused(key_id, public_key, now=NOW):
        with pytest.raises(M.McpUsersRefused) as said:
            K.signing_key_rotate(store, key_id, public_key=public_key, expires_at=None, by="admin", now=now)
        return said.value.reason

    assert refused("no-such-key", fresh) == "unknown"
    assert refused(old, public) == "key_held", "its own key is no new one"
    assert K.signing_keys_listed(store)[0]["status"] == "live"
    K.signing_key_revoke(store, old, by="admin")
    assert refused(old, fresh) == "revoked"
    short = _add(store, S.new_key_pair()[1], expires_at=NOW + timedelta(seconds=10))["signing_key_id"]
    assert refused(short, fresh, NOW + timedelta(seconds=10)) == "expired"
    assert {key["signing_key_id"]: key["status"] for key in K.signing_keys_listed(store)} == {
        old: "revoked", short: "expired"}, "and no new key was left behind by a refusal"


@pytest.mark.parametrize("broken", ["UPDATE mcp_signing_keys SET status", "INSERT INTO mcp_user_changes"])
def test_a_rotation_that_fails_after_the_new_key_leaves_the_old_one_live_and_alone(store, pair, broken):
    private, public = pair
    old = _add(store, public)

    def lost():
        raise sqlite3.OperationalError("disk I/O error")

    failing = _BetweenReadAndWrite(store, lost, before=broken)
    with pytest.raises(sqlite3.OperationalError):
        K.signing_key_rotate(failing, old["signing_key_id"], public_key=S.new_key_pair()[1], expires_at=None, by="admin")
    (only,) = K.signing_keys_listed(store)
    assert (only["signing_key_id"], only["status"]) == (old["signing_key_id"], "live")
    assert _take(store, private, 1)["nonce"] == 1


def test_of_two_rotations_of_one_key_at_once_one_is_made(store, pair):
    old = _add(store, pair[1])["signing_key_id"]
    start, made, refused = threading.Barrier(4), [], []

    def rotate():
        public_key = S.new_key_pair()[1]
        start.wait()
        try:
            made.append(K.signing_key_rotate(store, old, public_key=public_key, expires_at=None, by="admin"))
        except Exception as exc:  # noqa: BLE001 - what each thread met is asserted below
            refused.append(exc)

    threads = [threading.Thread(target=rotate) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(made) == 1 and [getattr(exc, "reason", repr(exc)) for exc in refused] == ["rotated"] * 3
    assert sorted(key["status"] for key in K.signing_keys_listed(store)) == ["live", "rotated"]


def test_no_way_a_key_ends_takes_a_row_away(store):
    """Revoked, rotated, expired, its user removed: the rows only grow, and each old one still reads whole."""
    pairs = {name: S.new_key_pair() for name in ("revoked", "rotated", "expired", "removed")}
    keys = {name: _add(store, public, label=name, expires_at=NOW + timedelta(seconds=30) if name == "expired" else None)
            for name, (_private, public) in pairs.items()}
    for private, _public in pairs.values():
        _take(store, private, 7)

    def counted():
        return [_rows(store, f"SELECT COUNT(*) AS n FROM {table}")[0]["n"] for table in TABLES]

    counts = [counted()]
    K.signing_key_revoke(store, keys["revoked"]["signing_key_id"], by="admin", now=NOW)
    counts.append(counted())
    K.signing_key_rotate(store, keys["rotated"]["signing_key_id"], public_key=S.new_key_pair()[1], expires_at=None,
                         by="admin", now=NOW)
    counts.append(counted())
    with pytest.raises(S.SignatureRefused):
        _take(store, pairs["expired"][0], 8, now=NOW + timedelta(seconds=31))
    counts.append(counted())
    M.user_remove(store, "lan", by="admin", now=NOW)
    counts.append(counted())

    assert counts == [[4, 4], [4, 4], [5, 4], [5, 4], [5, 4]]
    listed = {key["public_key"]: key for key in K.signing_keys_listed(store)}
    for name, status in (("revoked", "revoked"), ("rotated", "rotated"), ("expired", "expired"), ("removed", "revoked")):
        row = listed[pairs[name][1]]
        assert (row["label"], row["status"], row["last_nonce"]) == (name, status, 7)
    assert {key["status"] for key in listed.values()} == {"revoked", "rotated", "expired"}, "none is left live"


# --------------------------------------------------------------------------- #
# Kept for ever, in every source file (the operator, 2026-12-22)
# --------------------------------------------------------------------------- #
#: A statement that takes rows or the table away, with the word that names the table: a name, or ``{...}`` / the end of
#: the literal when it is put together as it runs.
_ERASES = re.compile(r"\b(?:DELETE\s+FROM|TRUNCATE(?:\s+TABLE)?|DROP\s+TABLE(?:\s+IF\s+EXISTS)?)\s+(?:ONLY\s+)?"
                     r"(\{|[\w.\"\\]*\w|(?=[\"']))", re.IGNORECASE)
#: The modules that erase a table named as it runs, each read by a person: none ever runs over a live store's kept rows.
#: A new one stops here, to be read the same way.
_NAMED_AS_IT_RUNS = {
    "common/table_load.py",         # load-table: the target the operator names, on a database of the inventory
    "db/archive_keys.py",           # the extra copies of a row held twice in the history tables it lists
    "db/history_move.py",           # old rows, copied into their history first; refuses a table not in ARCHIVED_TABLES
    "db/migrate_types.py",          # migrate-types --into: the new schema it just made, before the copy
    "db/report_declaration.py",     # SQLite: report_blocks made again with its rows, the old copy dropped in the same transaction
    "db/sqlite_to_postgres.py",     # a SQLite store copied into a PostgreSQL one: the copy's own tables, before the load
}


def _source(path):
    # A statement split over two literals reads as one: "DELETE FROM " "mcp_signing_keys".
    return re.sub(r"([\"'])\s*\n?\s*[rbfRBF]{0,2}\1", "", path.read_text(encoding="utf-8"))


def _erased(text):
    return [found.group(1).replace('"', "").replace("\\", "").split(".")[-1] for found in _ERASES.finditer(text)]


def _sources():
    return [path for pattern in ("*.py", "*.sql", "*.sh", "*.ps1") for path in sorted(DBABRAIN.rglob(pattern))
            if "__pycache__" not in path.parts]


def test_no_source_file_erases_a_signing_key_or_a_signature():
    sources = _sources()
    assert len(sources) > 200
    by_name = [path.relative_to(DBABRAIN).as_posix() for path in sources if set(_erased(_source(path))) & set(TABLES)]
    assert by_name == [], "a signing key is ended by an UPDATE of its status, never taken away"
    as_it_runs = {path.relative_to(DBABRAIN).as_posix() for path in sources
                  if {"{", ""} & set(_erased(_source(path))) and path.suffix == ".py"}
    assert as_it_runs <= _NAMED_AS_IT_RUNS, "read what tables it is given: never these two"
    assert not set(ARCHIVED_TABLES) & set(TABLES), "what db/history_move.py may move"
    # Nor is any of them handed the two tables by a list: only their own module and the schema name them.
    naming = {path.relative_to(DBABRAIN).as_posix() for path in sources
              if any(name in path.read_text(encoding="utf-8") for name in (*TABLES, "MCP_TABLES"))}
    assert naming == {"db/mcp_signing.py", "db/store_base.py", "db/store_schema.py"}


@pytest.mark.parametrize("text, names", [
    ('conn.execute("DELETE FROM mcp_signing_keys WHERE 1 = 1")', ["mcp_signing_keys"]),
    ('conn.execute("DELETE FROM "\n             "mcp_signing_keys")', ["mcp_signing_keys"]),
    ("conn.execute(f'truncate table dbabrain.\"mcp_request_signatures\"')", ["mcp_request_signatures"]),
    ('conn.execute("DROP TABLE IF EXISTS mcp_signing_keys")', ["mcp_signing_keys"]),
    ('conn.execute(f"DELETE FROM {table} WHERE x")', ["{"]),
    ('conn.execute("TRUNCATE " + names)', [""]),
])
def test_the_guard_sees_each_way_of_erasing_them(tmp_path, text, names):
    path = tmp_path / "sample.py"
    path.write_text(text, encoding="utf-8")
    assert _erased(_source(path)) == names


def test_every_update_of_a_key_asks_that_it_is_live():
    """One that did not could bring an ended key back, or spend a nonce of one."""
    text = _source(DBABRAIN / "db" / "mcp_signing.py")
    updates = [part.split('"')[0] for part in text.split("UPDATE mcp_signing_keys")[1:]]
    assert len(updates) == 2 and all("status = 'live'" in update.split("WHERE")[1] for update in updates), updates


def test_neither_table_goes_with_another_row():
    for table in TABLES:
        (ddl,) = [part for part in backend.split_statements(mcp_schema_sql("postgresql"))
                  if f"CREATE TABLE IF NOT EXISTS {table}\n" in part]
        assert "REFERENCES" in ddl and "ON DELETE" not in ddl.upper()


# --------------------------------------------------------------------------- #
# What the tables hold by themselves
# --------------------------------------------------------------------------- #
ENDED = {"ended_at": "2026-12-22T03:00:00Z", "ended_by": "t", "ended_why": "t"}


@pytest.mark.parametrize("change, constraint", [
    ({"last_nonce": -1, "last_used_at": "2026-12-22T03:00:00Z"}, "ck_mcp_signing_keys_last_nonce"),
    ({"last_nonce": 5}, "ck_mcp_signing_keys_used"),
    ({"status": "paused"}, "ck_mcp_signing_keys_status"),
    ({"status": "revoked"}, "ck_mcp_signing_keys_ended"),
    ({"status": "revoked", "ended_at": "2026-12-22T03:00:00Z", "ended_by": "t"}, "ck_mcp_signing_keys_ended"),
    ({"ended_at": "2026-12-22T03:00:00Z"}, "ck_mcp_signing_keys_ended"),
    ({**ENDED, "status": "rotated"}, "ck_mcp_signing_keys_replaced"),
    ({**ENDED, "status": "revoked", "replaced_by": "other"}, "ck_mcp_signing_keys_replaced"),
    ({**ENDED, "status": "rotated", "replaced_by": "k"}, "ck_mcp_signing_keys_replaced_by"),
    ({**ENDED, "status": "rotated", "replaced_by": "no-such-key"}, "FOREIGN KEY"),
    ({"expires_at": "2026-12-22T03:00:00Z"}, "ck_mcp_signing_keys_expires"),
    ({"permission_json": "full_access"}, "ck_mcp_signing_keys_permission"),
    ({"label": ""}, "ck_mcp_signing_keys_label"),
    ({"public_key": "secp256k1:abc"}, "ck_mcp_signing_keys_public_key"),
    ({"user_id": "nobody"}, "FOREIGN KEY"),
])
def test_a_key_row_that_breaks_a_rule_is_refused_by_the_table(store, change, constraint):
    row = {"signing_key_id": "k", "user_id": "lan", "public_key": "ed25519:x", "label": "x", "last_nonce": 0,
           "permission_json": '"full_access"', "added_at": "2026-12-22T03:00:00Z", "added_by": "t",
           "status": "live", **change}
    with pytest.raises(sqlite3.IntegrityError, match=constraint):
        with store.connect() as conn:
            conn.execute(f"INSERT INTO mcp_signing_keys ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                         tuple(row.values()))


def test_a_nonce_is_64_bits_on_postgresql_too():
    """A nonce is a time in microseconds: PostgreSQL's INTEGER ends at 2147483647 and would refuse every one."""
    tables = [backend.translate_statement(part) for part in backend.split_statements(mcp_schema_sql("postgresql"))
              if "CREATE TABLE IF NOT EXISTS mcp_signing_keys" in part
              or "CREATE TABLE IF NOT EXISTS mcp_request_signatures" in part]
    assert len(tables) == 2
    assert any("last_nonce BIGINT NOT NULL" in table for table in tables), tables
    assert any(" nonce BIGINT NOT NULL" in table for table in tables), tables


def test_a_store_of_schema_13_gains_the_two_tables_and_keeps_its_rows(tmp_path):
    from dbabrain.db.store import SCHEMA_OWNER, SCHEMA_ROW

    store = DbaBrainStore(tmp_path / "old.sqlite")
    store.initialize()
    M.user_upsert(store, _user("lan"), by="admin")
    with store.connect() as conn:
        conn.execute("DROP TABLE mcp_request_signatures")
        conn.execute("DROP TABLE mcp_signing_keys")
        conn.execute("UPDATE schema_meta SET schema_version = 13 WHERE schema_name IN (?, ?)", (SCHEMA_OWNER, SCHEMA_ROW))
    backend.reset_schema_ready()
    store.initialize()
    assert SCHEMA_VERSION >= 14
    assert [user["user_id"] for user in M.users_and_roles(store)["users"]] == ["lan"]
    assert _add(store, S.new_key_pair()[1])["user_id"] == "lan"
