"""The MCP users and roles live in the store, each user tied to one email at a time - and nothing of them is ever
deleted (UC-441, 2.3.0.1).

The operator, 2026-12-17: the users and roles are the store's, written only by the admin's commands - so every
change is recorded beside it (who, when, from what to what), and the node re-reads them only when that record
moves. A request row points at its user and at the tie that held when it came, so who asked stays answerable after
the user is removed, changes email or is tied again: a removal is a soft delete, a tie undone keeps its moments,
tying again is a new row. *One user is tied to one email at a time, and the reverse* is held by the store's own
partial UNIQUEs, not only by the code that writes them; *never delete: these requests are much needed* is held
below by a guard over the whole package.
"""

from __future__ import annotations

import ast
import re
import sqlite3
from pathlib import Path

import pytest

from dbabrain.db import mcp_requests as M
from dbabrain.db.store import DbaBrainStore
from dbabrain.db.store_schema import MCP_TABLES

DBABRAIN = Path(__file__).resolve().parents[2] / "dbabrain"


def _user(user_id, level=50, **extra):
    return {"user_id": user_id, "level": level, "roles": [], "grants": [], "allowed_apps": ["claude.ai"],
            "tunnel_key_seconds": None, "active": True, "added_by": "owner", "note": f"{user_id} for a test", **extra}


def _role(role_id, **extra):
    return {"role_id": role_id, "grants": [{"servers": {"db_type": ["sqlserver"]}, "tools": ["run-select"]}],
            "note": f"{role_id} for a test", **extra}


@pytest.fixture
def store(tmp_path):
    store = DbaBrainStore(tmp_path / "store.sqlite")
    store.initialize()
    return store


def _person(store, user_id, account, *, now="2026-12-17T08:00:00Z", **extra):
    M.user_upsert(store, _user(user_id, **extra), by="admin", now=now)
    return M.tie_account(store, user_id, account, by="admin", now=now)


def _ask(store, user_id, account):
    return M.request_received(store, user_id=user_id, account=account, via="local", security_level="account",
                              tool_sent="read-store", request_json={}, host_name="node-a")


def _rows(store, sql, *params):
    with store.connect() as conn:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]


# --------------------------------------------------------------------------- #
# UC-441-TC08 .. TC11
# --------------------------------------------------------------------------- #
def test_a_removed_user_is_soft_deleted_and_keeps_its_requests(store):
    tie = _person(store, "lan", "lan@example.com")
    asked = _ask(store, "lan", "lan@example.com")
    M.invite_created(store, user_id="lan", token_sha256="c" * 64, created_by="admin",
                     expires_at="2026-12-30T00:00:00Z", now="2026-12-17T09:00:00Z")
    removed = M.user_remove(store, "lan", by="admin", now="2026-12-18T08:00:00Z")
    assert removed == {"user_id": "lan", "account_untied": "lan@example.com", "keys_revoked": 0, "invites_revoked": 1,
                       "signing_keys_revoked": 0}
    (user,) = _rows(store, "SELECT * FROM mcp_users WHERE user_id = 'lan'")
    assert user["deleted_at"].startswith("2026-12-18T08:00:00")
    (row,) = _rows(store, "SELECT * FROM mcp_user_accounts WHERE user_id = 'lan'")
    assert row["unbound_at"].startswith("2026-12-18") and row["unbound_by"] == "admin"
    (request,) = _rows(store, "SELECT user_id, binding_id FROM mcp_requests WHERE request_id = ?", asked)
    assert request == {"user_id": "lan", "binding_id": tie["binding_id"]}
    assert M.users_and_roles(store)["users"] == []
    with pytest.raises(M.McpRequestNotStored):
        _ask(store, "lan", "lan@example.com")
    with pytest.raises(M.McpUsersRefused, match="removed"):
        M.tie_account(store, "lan", "lan@example.com", by="admin")


def test_one_account_one_user_in_the_store(store):
    _person(store, "lan", "lan@example.com")
    M.user_upsert(store, _user("minh"), by="admin")
    with pytest.raises(M.McpUsersRefused, match="tied to another user") as refused:
        M.tie_account(store, "minh", " LAN@example.com ", by="admin")
    assert refused.value.reason == "account_taken"
    assert M.live_tie_of_account(store, "lan@example.com")["user_id"] == "lan"
    assert M.live_binding(store, "minh") is None


def test_untying_and_tying_again_keeps_every_past_request_with_its_user(store):
    first = _person(store, "lan", "lan@example.com")["binding_id"]
    before = _ask(store, "lan", "lan@example.com")
    M.account_untie(store, "lan", by="admin", now="2026-12-18T08:00:00Z")
    moved = M.tie_account(store, "lan", "lan@work.example.com", by="admin", now="2026-12-18T08:00:00Z")
    assert moved["previous_account"] is None
    after = _ask(store, "lan", "lan@work.example.com")
    M.account_untie(store, "lan", by="admin", now="2026-12-19T08:00:00Z")
    again = M.tie_account(store, "lan", "lan@example.com", by="admin", now="2026-12-20T08:00:00Z")
    last = _ask(store, "lan", "lan@example.com")
    ties = _rows(store, "SELECT binding_id, account, unbound_by FROM mcp_user_accounts WHERE user_id = 'lan' "
                        "ORDER BY bound_at")
    assert [(tie["account"], tie["unbound_by"]) for tie in ties] == [
        ("lan@example.com", "admin"), ("lan@work.example.com", "admin"), ("lan@example.com", None)]
    bindings = {row["request_id"]: row["binding_id"] for row in _rows(store, "SELECT * FROM mcp_requests")}
    assert bindings == {before: first, after: moved["binding_id"], last: again["binding_id"]}


def test_a_direct_tie_never_ends_a_live_one(store):
    """The operator, 2026-12-17: a live tie ends only by a redeemed invite or the untie command."""
    tie = _person(store, "lan", "lan@example.com")
    for account in ("lan@work.example.com", "lan@example.com"):
        with pytest.raises(M.McpUsersRefused, match="tied to lan@example.com.*untie it first") as refused:
            M.tie_account(store, "lan", account, by="admin")
        assert refused.value.reason == "already_tied"
    assert M.live_binding(store, "lan")["binding_id"] == tie["binding_id"]
    M.account_untie(store, "lan", by="admin")
    assert M.tie_account(store, "lan", "lan@work.example.com", by="admin")["account"] == "lan@work.example.com"


def test_one_live_tie_per_email_and_per_user(store):
    _person(store, "lan", "lan@example.com")
    _person(store, "minh", "minh@example.com")
    insert = ("INSERT INTO mcp_user_accounts (binding_id, user_id, account, bound_at, bound_by) "
              "VALUES (?, ?, ?, '2026-12-17T09:00:00Z', 'test')")
    with store.connect() as conn:
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            conn.execute(insert, ("b-email", "minh", "lan@example.com"))
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            conn.execute(insert, ("b-user", "lan", "lan@other.example.com"))


# --------------------------------------------------------------------------- #
# Users and roles, written one change at a time
# --------------------------------------------------------------------------- #
def test_each_change_says_what_it_changed_and_is_recorded(store):
    version = M.users_version(store)
    assert M.role_upsert(store, _role("sql_every_sqlserver"), by="admin")["action"] == "added"
    assert M.user_upsert(store, _user("lan"), by="admin")["action"] == "added"
    changed = M.user_upsert(store, _user("lan", level=80, roles=["sql_every_sqlserver"], tunnel_key_seconds=259200),
                            by="admin")
    assert changed["action"] == "changed"
    assert sorted((c["field"], c["before"], c["after"]) for c in changed["changes"]) == [
        ("level", 50, 80), ("roles", [], ["sql_every_sqlserver"]), ("tunnel_key_seconds", None, 259200)]
    same = M.user_upsert(store, _user("lan", level=80, roles=["sql_every_sqlserver"], tunnel_key_seconds=259200),
                         by="admin")
    assert same == {"action": "unchanged", "changes": []}
    assert M.users_version(store) == version + 3, "an unchanged write moves nothing"
    (change,) = M.user_changes(store, object="user", object_id="lan", limit=1)
    assert (change["changed_by"], change["action"], change["before"]["level"], change["after"]["level"]) == (
        "admin", "change", 50, 80)


def test_the_node_reads_every_user_and_role_with_its_live_email(store):
    M.role_upsert(store, _role("sql_every_sqlserver"), by="admin")
    _person(store, "lan", "lan@example.com", roles=["sql_every_sqlserver"])
    M.user_upsert(store, _user("minh", active=False), by="admin")
    read = M.users_and_roles(store)
    assert [role["role_id"] for role in read["roles"]] == ["sql_every_sqlserver"]
    lan, minh = read["users"]
    assert (lan["account"], lan["roles"], lan["allowed_apps"], lan["active"]) == (
        "lan@example.com", ["sql_every_sqlserver"], ["claude.ai"], True)
    assert (minh["account"], minh["binding_id"], minh["active"]) == (None, None, False)


def test_a_role_in_use_stays_and_a_user_takes_only_roles_that_are_there(store):
    with pytest.raises(M.McpUsersRefused, match="no role of this node: cmd_every_os"):
        M.user_upsert(store, _user("lan", roles=["cmd_every_os"]), by="admin")
    M.role_upsert(store, _role("cmd_every_os"), by="admin")
    M.user_upsert(store, _user("lan", roles=["cmd_every_os"]), by="admin")
    with pytest.raises(M.McpUsersRefused, match="taken by lan") as refused:
        M.role_remove(store, "cmd_every_os", by="admin")
    assert refused.value.reason == "role_in_use"
    M.user_remove(store, "lan", by="admin")
    M.role_remove(store, "cmd_every_os", by="admin")
    assert M.users_and_roles(store)["roles"] == []
    assert M.role_upsert(store, _role("cmd_every_os"), by="admin")["action"] == "restored"
    assert len(_rows(store, "SELECT * FROM mcp_roles")) == 1, "a role brought back is its own row again"


@pytest.mark.parametrize("user, says", [
    (_user("lan", level="50"), "level"),
    (_user("lan", level=-1), "level"),
    (_user("lan", tunnel_key_seconds=0), "tunnel_key_seconds"),
    (_user("lan", tunnel_key_seconds=1.5), "tunnel_key_seconds"),
    (_user("lan", allowed_apps="claude.ai"), "allowed_apps is a list"),
    (_user("lan", active="yes"), "active"),
    ({"user_id": "lan", "level": 50}, "states no roles"),
    (_user(" lan"), "without spaces"),
])
def test_a_user_the_store_cannot_hold_is_refused_whole(store, user, says):
    with pytest.raises(M.McpUsersRefused, match=says):
        M.user_upsert(store, user, by="admin")
    assert _rows(store, "SELECT * FROM mcp_users") == [] and M.users_version(store) == 0


def test_a_tie_undone_by_a_clock_set_back_ends_no_earlier_than_it_began(store):
    """The worker's clock is set back about a minute every day; a tie made just before must still end."""
    _person(store, "lan", "lan@example.com", now="2026-12-17T12:00:30Z")
    M.account_untie(store, "lan", by="admin", now="2026-12-17T12:00:00Z")
    (tie,) = _rows(store, "SELECT bound_at, unbound_at FROM mcp_user_accounts")
    assert tie["unbound_at"] == tie["bound_at"]


# --------------------------------------------------------------------------- #
# Kept for ever
# --------------------------------------------------------------------------- #
_ERASES = re.compile(r"\b(?:DELETE\s+FROM|TRUNCATE(?:\s+TABLE)?)\s+(?:ONLY\s+)?[\w.\"]*\b(" + "|".join(MCP_TABLES)
                     + r")\b", re.IGNORECASE)


def _erasing_statements(text: str, label: str) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and _ERASES.search(node.value):
            found.append(f"{label}:{node.lineno}")
    return found


def test_nothing_in_dbabrain_deletes_an_mcp_user_a_role_a_tie_a_key_an_invite_or_a_request():
    offenders = []
    for path in sorted(DBABRAIN.rglob("*.py")):
        if "__pycache__" not in path.parts:
            offenders += _erasing_statements(path.read_text(encoding="utf-8"), path.relative_to(DBABRAIN).as_posix())
    assert offenders == [], f"the MCP users and requests are kept for ever (the operator, 2026-12-17): {offenders}"


@pytest.mark.parametrize("statement", ["DELETE FROM mcp_requests WHERE 1 = 1", "truncate table mcp_users",
                                       'DELETE FROM dbabrain."mcp_user_keys"', "TRUNCATE mcp_user_invites",
                                       "DELETE FROM mcp_user_changes", "delete from mcp_roles"])
def test_the_guard_sees_each_way_of_erasing_them(statement):
    assert _erasing_statements(f"SQL = {statement!r}\n", "sample") == ["sample:1"]
